"""Daily Proposal Supply (Phase 0) — muse tự cào data, nộp proposal theo round ngày.

Luồng một ngày (giờ local, mặc định Asia/Ho_Chi_Minh):
    07:00 mở round (proposal_supply_days.status='open')
      muse gọi GET /api/v1/muse/daily-supply → brief (quota còn lại, cutoff, nguồn gợi ý)
      muse POST /api/v1/muse-proposals kèm `evidence` → tạo/khớp signal muse_scout
      → heat server tự tính (service_heat.refresh_heat) → snapshot heat_score vào proposal
    17:00 cutoff: hết nhận proposal, chốt funnel
    20:00 deliver: gom proposal awaiting_owner chưa giao → digest web (Phase 0 CHƯA gửi Telegram)

File này cố ý KHÔNG import `service_proposals`/`service_script_factory` ở top-level
(tránh vòng import); chỉ import lazy `expire_hours()` trong `deliver_daily_supply`.
Phase 0: mọi thay đổi chỉ ghi DB/web, không gửi Telegram; config mặc định `enabled: false`.
"""
from __future__ import annotations

import html
import ipaddress
import json
import logging
import os
import re
import socket
import threading
import time
import urllib.parse
from datetime import date, datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import yaml

from . import new_id
from . import service_heat
from .config import CONFIG_DIR
from .store import Store

logger = logging.getLogger("video-system.daily_supply")

DEFAULT_TIMEZONE = "Asia/Ho_Chi_Minh"
DEFAULT_OPEN_AT = "07:00"
DEFAULT_CUTOFF_AT = "17:00"
DEFAULT_DELIVER_AT = "20:00"

DEFAULT_BRIEF_MD = (
    "Hôm nay ưu tiên chủ đề đang hot thật trong 48h: HN front page >=300 điểm, "
    ">=25 outlet báo cùng đưa tin, hoặc video YouTube outlier — heat gate yêu cầu "
    ">=55/100 mới tới owner. Nộp kèm evidence: source_url phải là URL GỐC của bài/"
    "video đang hot (không phải bài blog viết lại), source_name, observed "
    "(points/views/upvotes), observed_at, và evidence.title = tiêu đề gốc nếu khác "
    "title proposal. Không trùng title với 72h qua; phải có nghịch lý rõ, hình ảnh "
    "hóa được, >= 2 số liệu có nguồn, >= 2 visual_scenes."
)
DEFAULT_SOURCES_HINT = [
    "Hacker News Best",
    "Reddit r/space + r/science",
    "Smithsonian Magazine",
    "NASA",
    "Ars Technica",
    "Wikipedia Featured",
    "13 kênh YouTube trong config",
]
DEFAULT_EVIDENCE_REQUIRED = [
    "source_url",
    "source_name",
    "observed.{points|views|upvotes}",
    "observed_at",
]
DEFAULT_SCOUTS = ["muse-01", "muse-02", "muse-03"]

_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HHMM_RE = re.compile(r"^(\d{1,2}):(\d{2})$")

_DDL_SUPPLY_DAYS = """
CREATE TABLE IF NOT EXISTS proposal_supply_days (
  day TEXT PRIMARY KEY,
  status TEXT NOT NULL DEFAULT 'open',
  opened_at REAL,
  cutoff_at REAL,
  deliver_at REAL,
  delivered_at REAL,
  target_n INTEGER,
  submitted_n INTEGER DEFAULT 0,
  passed_review_n INTEGER DEFAULT 0,
  hot_n INTEGER DEFAULT 0,
  parked_n INTEGER DEFAULT 0,
  rejected_n INTEGER DEFAULT 0,
  digest_json TEXT,
  updated_at REAL
)
"""


class DailySupplyError(Exception):
    """Lỗi nghiệp vụ daily supply — route map sang ApiError cùng status/code."""

    def __init__(self, status_code: int, message: str, code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #

def _parse_bool(value: Any) -> bool | None:
    """Trả True/False nếu hiểu được, None nếu không (để env sai bị bỏ qua)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    raw = str(value).strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return None


def _as_bool(value: Any, fallback: bool) -> bool:
    parsed = _parse_bool(value)
    return fallback if parsed is None else parsed


def _as_int(value: Any, fallback: int, *, min_value: int | None = None) -> int:
    try:
        out = int(float(value))
    except (TypeError, ValueError):
        return fallback
    if min_value is not None and out < min_value:
        return fallback
    return out


def _parse_hhmm(value: Any, default: str) -> str:
    raw = str(value or "").strip()
    m = _HHMM_RE.match(raw)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return f"{hh:02d}:{mm:02d}"
    return default


def _str_list(value: Any, fallback: list[str]) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return list(fallback)
    return [str(x).strip() for x in value if str(x).strip()]


def _valid_timezone(name: str) -> bool:
    try:
        ZoneInfo(name)
        return True
    except Exception:
        return False


def load_daily_config(
    cfg: dict | None = None, config_path: str | Path | None = None
) -> dict[str, Any]:
    """Đọc khối `daily_supply` trong script_factory.yaml + override env.

    Env: VIDEO_DAILY_SUPPLY (1/0 → enabled), VIDEO_DAILY_SUPPLY_QUOTA (int),
    VIDEO_DAILY_SUPPLY_VERIFY_URL (1/0), VIDEO_DAILY_SUPPLY_TARGET (int).
    Giá trị env sai định dạng → bỏ qua, giữ nguyên default/config.
    """
    block: dict[str, Any] = {}
    if cfg is not None:
        if isinstance(cfg, dict):
            nested = cfg.get("daily_supply")
            block = nested if isinstance(nested, dict) else cfg
    else:
        path = Path(config_path) if config_path else (CONFIG_DIR / "script_factory.yaml")
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}
                if isinstance(data, dict) and isinstance(data.get("daily_supply"), dict):
                    block = data["daily_supply"]
            except Exception:  # noqa: BLE001 — config hỏng → dùng default an toàn
                block = {}

    tz_raw = str(block.get("timezone") or DEFAULT_TIMEZONE).strip() or DEFAULT_TIMEZONE
    timezone_name = tz_raw if _valid_timezone(tz_raw) else DEFAULT_TIMEZONE

    notify_mode = str(block.get("notify_mode") or "daily").strip().lower()
    if notify_mode not in {"daily", "instant", "both"}:
        notify_mode = "daily"

    brief_md = block.get("brief_md")
    if brief_md is None:
        brief_md = DEFAULT_BRIEF_MD

    out: dict[str, Any] = {
        "enabled": _as_bool(block.get("enabled"), False),
        "timezone": timezone_name,
        "open_at": _parse_hhmm(block.get("open_at"), DEFAULT_OPEN_AT),
        "cutoff_at": _parse_hhmm(block.get("cutoff_at"), DEFAULT_CUTOFF_AT),
        "deliver_at": _parse_hhmm(block.get("deliver_at"), DEFAULT_DELIVER_AT),
        "quota_per_muse": _as_int(block.get("quota_per_muse"), 2, min_value=0),
        "target_per_day": _as_int(block.get("target_per_day"), 6, min_value=0),
        "digest_max_items": _as_int(block.get("digest_max_items"), 10, min_value=1),
        "notify_mode": notify_mode,
        "notify_empty": _as_bool(block.get("notify_empty"), True),
        "telegram": _as_bool(block.get("telegram"), True),
        "web_url": str(
            block.get("web_url")
            or os.environ.get("VIDEO_PUBLIC_BASE_URL")
            or "https://vidfac.gacdero.vn"
        ).rstrip("/"),
        "verify_url": _as_bool(block.get("verify_url"), True),
        "scouts": _str_list(block.get("scouts"), DEFAULT_SCOUTS),
        "brief_md": str(brief_md),
        "sources_hint": _str_list(block.get("sources_hint"), DEFAULT_SOURCES_HINT),
        "evidence_required": _str_list(
            block.get("evidence_required"), DEFAULT_EVIDENCE_REQUIRED
        ),
    }

    env = os.environ
    if env.get("VIDEO_DAILY_SUPPLY", "").strip():
        parsed = _parse_bool(env["VIDEO_DAILY_SUPPLY"])
        if parsed is not None:
            out["enabled"] = parsed
    if env.get("VIDEO_DAILY_SUPPLY_QUOTA", "").strip():
        out["quota_per_muse"] = _as_int(
            env["VIDEO_DAILY_SUPPLY_QUOTA"], out["quota_per_muse"], min_value=0
        )
    if env.get("VIDEO_DAILY_SUPPLY_TARGET", "").strip():
        out["target_per_day"] = _as_int(
            env["VIDEO_DAILY_SUPPLY_TARGET"], out["target_per_day"], min_value=0
        )
    if env.get("VIDEO_DAILY_SUPPLY_VERIFY_URL", "").strip():
        parsed = _parse_bool(env["VIDEO_DAILY_SUPPLY_VERIFY_URL"])
        if parsed is not None:
            out["verify_url"] = parsed
    env_base = env.get("VIDEO_PUBLIC_BASE_URL", "").strip()
    if env_base:
        out["web_url"] = env_base.rstrip("/")
    return out


# --------------------------------------------------------------------------- #
# Time helpers (theo timezone cấu hình)
# --------------------------------------------------------------------------- #

def _resolve_tz(tz: str | tzinfo | None = None) -> tzinfo:
    if isinstance(tz, tzinfo):
        return tz
    if isinstance(tz, str) and tz.strip():
        try:
            return ZoneInfo(tz.strip())
        except Exception:  # noqa: BLE001 — tên tz hỏng → rơi về default
            pass
    if tz is None:
        try:
            name = load_daily_config()["timezone"]
            return ZoneInfo(name)
        except Exception:  # noqa: BLE001
            pass
    try:
        return ZoneInfo(DEFAULT_TIMEZONE)
    except Exception:  # noqa: BLE001 — thiếu tzdata → UTC thay vì crash
        return timezone.utc


def local_now(now: float | None = None, tz: str | tzinfo | None = None) -> datetime:
    ts = float(time.time() if now is None else now)
    return datetime.fromtimestamp(ts, tz=_resolve_tz(tz))


def local_day(now: float | None = None, tz: str | tzinfo | None = None) -> str:
    return local_now(now=now, tz=tz).strftime("%Y-%m-%d")


def _validate_day(day: str) -> str:
    d = str(day or "").strip()
    if not _DAY_RE.match(d):
        raise DailySupplyError(422, "date phải có dạng YYYY-MM-DD.", "invalid_date")
    try:
        datetime.strptime(d, "%Y-%m-%d")
    except ValueError:
        raise DailySupplyError(422, f"date không hợp lệ: {d}.", "invalid_date")
    return d


def day_bounds(day: str, tz: str | tzinfo | None = None) -> tuple[float, float]:
    """(timestamp đầu ngày, timestamp đầu ngày kế tiếp) theo giờ local."""
    d = _validate_day(day)
    y, m, dd = (int(x) for x in d.split("-"))
    zone = _resolve_tz(tz)
    start = datetime(y, m, dd, 0, 0, tzinfo=zone)
    next_d: date = date(y, m, dd) + timedelta(days=1)
    end = datetime(next_d.year, next_d.month, next_d.day, 0, 0, tzinfo=zone)
    return start.timestamp(), end.timestamp()


def _at_time(
    day: str, hhmm: str, tz: str | tzinfo | None = None, default: str = DEFAULT_OPEN_AT
) -> float:
    """Timestamp của HH:MM trong ngày local; hhmm hỏng → default."""
    d = _validate_day(day)
    norm = _parse_hhmm(hhmm, default)
    hh, mm = (int(x) for x in norm.split(":"))
    y, m, dd = (int(x) for x in d.split("-"))
    zone = _resolve_tz(tz)
    return datetime(y, m, dd, hh, mm, tzinfo=zone).timestamp()


# --------------------------------------------------------------------------- #
# Schema / ensure
# --------------------------------------------------------------------------- #

def _add_columns(store: Store, table: str, defs: tuple[tuple[str, str], ...]) -> None:
    try:
        cols = {r["name"] for r in store.query(f"PRAGMA table_info({table})")}
    except Exception:  # noqa: BLE001 — bảng chưa có / store lỗi → bỏ qua như _ensure_long_columns
        return
    if not cols:
        return
    for col, col_def in defs:
        if col in cols:
            continue
        try:
            store.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")
        except Exception:  # noqa: BLE001 — ALTER đồng thời có thể đụng cột vừa thêm
            try:
                cols2 = {r["name"] for r in store.query(f"PRAGMA table_info({table})")}
            except Exception:  # noqa: BLE001
                cols2 = set()
            if col not in cols2:
                raise
        cols.add(col)


def ensure(store: Store) -> None:
    """Idempotent: thêm cột daily cho muse_proposals/topic_signals + bảng round ngày."""
    _add_columns(store, "muse_proposals", (
        ("origin", "TEXT NOT NULL DEFAULT 'radar'"),
        ("supply_day", "TEXT"),
        ("expire_at", "REAL"),
        ("heat_score", "REAL"),
        ("delivered_at", "REAL"),
    ))
    _add_columns(store, "topic_signals", (
        ("origin", "TEXT NOT NULL DEFAULT 'radar'"),
        ("submitted_by", "TEXT"),
    ))
    store.execute(_DDL_SUPPLY_DAYS)
    store.execute(
        "CREATE INDEX IF NOT EXISTS idx_supply_days_status "
        "ON proposal_supply_days(status, day)"
    )
    try:
        cols = {r["name"] for r in store.query("PRAGMA table_info(muse_proposals)")}
        if "supply_day" in cols:
            store.execute(
                "CREATE INDEX IF NOT EXISTS idx_muse_proposals_supply_day "
                "ON muse_proposals(supply_day, status)"
            )
    except Exception:  # noqa: BLE001 — index là tối ưu, không bắt buộc
        pass


# --------------------------------------------------------------------------- #
# Round ngày: ensure_day / quota / funnel
# --------------------------------------------------------------------------- #

def ensure_day(
    store: Store,
    day: str | None = None,
    *,
    cfg: dict | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Tạo row proposal_supply_days nếu chưa có (idempotent); không ghi đè row cũ."""
    ensure(store)
    cfg_n = load_daily_config(cfg)
    t_now = float(time.time() if now is None else now)
    day_s = _validate_day(day) if day else local_day(now=t_now, tz=cfg_n["timezone"])
    row = store.query_one("SELECT * FROM proposal_supply_days WHERE day=?", (day_s,))
    if row:
        return row
    zone = cfg_n["timezone"]
    opened_at = _at_time(day_s, cfg_n["open_at"], zone, DEFAULT_OPEN_AT)
    cutoff_at = _at_time(day_s, cfg_n["cutoff_at"], zone, DEFAULT_CUTOFF_AT)
    deliver_at = _at_time(day_s, cfg_n["deliver_at"], zone, DEFAULT_DELIVER_AT)
    store.execute(
        "INSERT OR IGNORE INTO proposal_supply_days "
        "(day,status,opened_at,cutoff_at,deliver_at,target_n,submitted_n,"
        "passed_review_n,hot_n,parked_n,rejected_n,updated_at) "
        "VALUES (?,?,?,?,?,?,0,0,0,0,0,?)",
        (day_s, "open", opened_at, cutoff_at, deliver_at, int(cfg_n["target_per_day"]), t_now),
    )
    return store.query_one("SELECT * FROM proposal_supply_days WHERE day=?", (day_s,)) or {}


def quota_used(
    store: Store,
    caller: str,
    day: str | None = None,
    *,
    cfg: dict | None = None,
    now: float | None = None,
) -> int:
    """Số proposal muse_scout của caller đã tạo trong ngày local `day`."""
    ensure(store)
    cfg_n = load_daily_config(cfg)
    t_now = float(time.time() if now is None else now)
    day_s = _validate_day(day) if day else local_day(now=t_now, tz=cfg_n["timezone"])
    start, end = day_bounds(day_s, cfg_n["timezone"])
    row = store.query_one(
        "SELECT COUNT(*) AS c FROM muse_proposals "
        "WHERE proposer=? AND origin='muse_scout' AND created_at >= ? AND created_at < ?",
        (caller, start, end),
    )
    return int((row or {}).get("c") or 0)


def _heat_thresholds() -> tuple[float, float]:
    try:
        hc = service_heat.load_heat_config()
        return (
            float(hc.get("hot_threshold", service_heat.HOT_THRESHOLD)),
            float(hc.get("warm_threshold", service_heat.WARM_THRESHOLD)),
        )
    except Exception:  # noqa: BLE001 — config heat hỏng → dùng default
        return float(service_heat.HOT_THRESHOLD), float(service_heat.WARM_THRESHOLD)


def _to_float(value: Any, fallback: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def _funnel(store: Store, day: str) -> dict[str, int]:
    rows = store.query(
        "SELECT status, heat_score FROM muse_proposals WHERE supply_day=?", (day,)
    )
    hot_t, _warm_t = _heat_thresholds()
    funnel = {
        "submitted": len(rows),
        "passed_review": 0,
        "hot": 0,
        "parked": 0,
        "rejected": 0,
        "approved": 0,
    }
    for r in rows:
        status = r.get("status")
        if status in {"awaiting_owner", "needs_script", "in_production"}:
            funnel["passed_review"] += 1
        if _to_float(r.get("heat_score")) >= hot_t:
            funnel["hot"] += 1
        if status == "parked":
            funnel["parked"] += 1
        if status == "rejected":
            funnel["rejected"] += 1
        if status in {"needs_script", "in_production"}:
            funnel["approved"] += 1
    return funnel


def _signal_heat_breakdown(store: Store, signal_id: str | None) -> dict | None:
    """Parse `heat_json` của signal; trả phần `breakdown` (fallback cả dict)."""
    if not signal_id:
        return None
    try:
        row = store.query_one(
            "SELECT heat_json FROM topic_signals WHERE id=?", (signal_id,)
        )
    except Exception:  # noqa: BLE001 — DB cũ thiếu cột heat_json
        return None
    raw = (row or {}).get("heat_json")
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    bd = parsed.get("breakdown")
    return bd if isinstance(bd, dict) else parsed


def _awaiting_items(
    store: Store, day: str, cfg_n: dict[str, Any]
) -> list[dict[str, Any]]:
    """Toàn bộ proposal awaiting_owner của ngày (web inbox không cắt).

    Digest Telegram mới bị cắt `digest_max_items`; phần còn lại vẫn nằm trên
    web (plan §7 risk 4), nên hàm này KHÔNG giới hạn số item.
    """
    rows = store.query(
        "SELECT * FROM muse_proposals WHERE supply_day=? AND status='awaiting_owner' "
        "ORDER BY COALESCE(heat_score,0) DESC, COALESCE(avg_score,0) DESC, created_at ASC",
        (day,),
    )
    hot_t, warm_t = _heat_thresholds()
    items: list[dict[str, Any]] = []
    for r in rows:
        score = _to_float(r.get("heat_score"))
        items.append({
            "id": r["id"],
            "title": r["title"],
            "hook": r.get("hook"),
            "source_url": r.get("source_url"),
            "summary": r.get("source_note") or r.get("angle") or "",
            "heat_score": score,
            "heat_tier": service_heat.heat_tier(score, hot=hot_t, warm=warm_t),
            "heat_breakdown": _signal_heat_breakdown(store, r.get("signal_id")),
            "avg_score": r.get("avg_score"),
            "expire_at": r.get("expire_at"),
            "delivered_at": r.get("delivered_at"),
            "status": r.get("status"),
            "origin": r.get("origin") or "radar",
            "proposer": r.get("proposer"),
            "decided_at": r.get("decided_at"),
        })
    return items


# --------------------------------------------------------------------------- #
# Brief cho muse
# --------------------------------------------------------------------------- #

def muse_brief(
    store: Store,
    caller: str,
    *,
    cfg: dict | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Brief cho muse: quota, cutoff, nguồn gợi ý, checklist bằng chứng."""
    cfg_n = load_daily_config(cfg)
    if not cfg_n.get("enabled"):
        raise DailySupplyError(409, "Tính năng daily supply đang tắt.", "daily_supply_disabled")
    t_now = float(time.time() if now is None else now)
    zone = cfg_n["timezone"]
    day = local_day(now=t_now, tz=zone)
    row = ensure_day(store, day, cfg=cfg_n, now=t_now)
    cutoff_ts = _to_float(
        row.get("cutoff_at"),
        _at_time(day, cfg_n["cutoff_at"], zone, DEFAULT_CUTOFF_AT),
    )
    deliver_ts = _to_float(
        row.get("deliver_at"),
        _at_time(day, cfg_n["deliver_at"], zone, DEFAULT_DELIVER_AT),
    )
    status = str(row.get("status") or "open")
    if status == "open" and t_now >= cutoff_ts:
        status = "cutoff"

    used = quota_used(store, caller, day=day, cfg=cfg_n, now=t_now)
    quota = int(cfg_n["quota_per_muse"])
    quota_left = max(0, quota - used) if status == "open" else 0

    hot_t, _warm_t = _heat_thresholds()
    hot_row = store.query_one(
        "SELECT COUNT(*) AS c FROM muse_proposals "
        "WHERE supply_day=? AND origin='muse_scout' AND heat_score IS NOT NULL AND heat_score >= ?",
        (day, hot_t),
    )
    submitted_row = store.query_one(
        "SELECT COUNT(*) AS c FROM muse_proposals WHERE supply_day=?", (day,)
    )
    day_start, day_end = day_bounds(day, cfg_n["timezone"])
    mine_row = store.query_one(
        "SELECT COUNT(*) AS c FROM muse_proposals "
        "WHERE proposer=? AND origin='muse_scout' AND created_at >= ? AND created_at < ?",
        (caller, day_start, day_end),
    )
    scouts = cfg_n.get("scouts") or []
    # Nhất quán với create_proposal: scouts rỗng = mở cho mọi muse ingest.
    is_scout = (not scouts) or (caller in scouts)
    return {
        "enabled": True,
        "day": day,
        "status": status,
        "quota_per_muse": quota,
        "quota_used_today": used,
        "quota_left": quota_left,
        "cutoff_at": cfg_n["cutoff_at"],
        "deliver_at": cfg_n["deliver_at"],
        "cutoff_ts": cutoff_ts,
        "deliver_ts": deliver_ts,
        "hot_so_far": int((hot_row or {}).get("c") or 0),
        "target_per_day": int(cfg_n["target_per_day"]),
        "submitted_today": int((submitted_row or {}).get("c") or 0),
        "submitted_by_caller_today": int((mine_row or {}).get("c") or 0),
        "brief_md": cfg_n["brief_md"],
        "sources_hint": cfg_n["sources_hint"],
        "evidence_required": cfg_n["evidence_required"],
        "is_scout": is_scout,
    }


# --------------------------------------------------------------------------- #
# Web/API cho owner
# --------------------------------------------------------------------------- #

def owner_daily(
    store: Store,
    day: str,
    *,
    cfg: dict | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Bảng daily cho owner: funnel + item awaiting_owner (sort heat desc)."""
    cfg_n = load_daily_config(cfg)
    t_now = float(time.time() if now is None else now)
    day_s = _validate_day(day)
    row = ensure_day(store, day_s, cfg=cfg_n, now=t_now)
    funnel = _funnel(store, day_s)
    items = _awaiting_items(store, day_s, cfg_n)
    digest: Any = None
    raw_digest = row.get("digest_json")
    if raw_digest:
        try:
            digest = json.loads(raw_digest)
        except (TypeError, ValueError):
            digest = None
    return {
        "day": day_s,
        "status": row.get("status") or "open",
        "enabled": bool(cfg_n.get("enabled")),
        "opened_at": row.get("opened_at"),
        "cutoff_at": row.get("cutoff_at"),
        "deliver_at": row.get("deliver_at"),
        "delivered_at": row.get("delivered_at"),
        "funnel": funnel,
        "items": items,
        "digest": digest,
    }


def supply_stats(
    store: Store,
    days: int = 14,
    *,
    cfg: dict | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Bảng hiệu suất từng muse scout trong `days` ngày (để phân quota xứng đáng).

    Chỉ tính proposal `origin='muse_scout'` có `supply_day` trong khoảng
    [hôm nay - days + 1, hôm nay] theo timezone cấu hình.
    """
    ensure(store)
    cfg_n = load_daily_config(cfg)
    t_now = float(time.time() if now is None else now)
    try:
        days_n = max(1, min(90, int(days)))
    except (TypeError, ValueError):
        days_n = 14
    zone = cfg_n["timezone"]
    today = local_now(now=t_now, tz=zone).date()
    start_day = (today - timedelta(days=days_n - 1)).isoformat()
    end_day = today.isoformat()
    rows = store.query(
        "SELECT proposer, status, heat_score FROM muse_proposals "
        "WHERE origin='muse_scout' AND supply_day IS NOT NULL "
        "AND supply_day >= ? AND supply_day <= ?",
        (start_day, end_day),
    )
    hot_t, _warm_t = _heat_thresholds()
    by: dict[str, dict[str, Any]] = {}
    for r in rows:
        proposer = str(r.get("proposer") or "?")
        m = by.setdefault(proposer, {
            "proposer": proposer, "submitted": 0, "hot": 0, "approved": 0,
            "rejected": 0, "parked": 0, "pending": 0, "heat_sum": 0.0,
        })
        m["submitted"] += 1
        hs = _to_float(r.get("heat_score"))
        m["heat_sum"] += hs
        if hs >= hot_t:
            m["hot"] += 1
        status = str(r.get("status") or "")
        if status in {"needs_script", "in_production"}:
            m["approved"] += 1
        elif status == "rejected":
            m["rejected"] += 1
        elif status == "parked":
            m["parked"] += 1
        elif status in {"awaiting_owner", "proposed", "under_review"}:
            m["pending"] += 1
    muses: list[dict[str, Any]] = []
    for m in by.values():
        submitted = int(m["submitted"])
        heat_sum = float(m.pop("heat_sum"))
        m["avg_heat"] = round(heat_sum / submitted, 1) if submitted else 0.0
        m["hot_rate"] = round(m["hot"] / submitted, 3) if submitted else 0.0
        m["approval_rate"] = round(m["approved"] / submitted, 3) if submitted else 0.0
        muses.append(m)
    muses.sort(key=lambda x: (-int(x["submitted"]), str(x["proposer"])))
    return {
        "days": days_n,
        "from_day": start_day,
        "to_day": end_day,
        "total_submitted": sum(int(m["submitted"]) for m in muses),
        "muses": muses,
    }


# --------------------------------------------------------------------------- #
# Evidence: verify URL + tạo/khớp signal muse_scout
# --------------------------------------------------------------------------- #

def is_valid_http_url(url: Any) -> bool:
    """URL http/https có host không rỗng (không gọi mạng)."""
    if not isinstance(url, str):
        return False
    raw = url.strip()
    if not raw:
        return False
    try:
        parsed = urllib.parse.urlparse(raw)
    except Exception:  # noqa: BLE001
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.hostname)


def _is_public_ip(ip_str: str) -> bool:
    """True nếu IP là địa chỉ công cộng (chặn private/loopback/link-local/...)."""
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    # IPv4-mapped IPv6 (::ffff:127.0.0.1) phải soi theo IPv4 bên trong.
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    return ip.is_global


def _resolve_host_ips(host: str, port: int) -> list[str]:
    """Phân giải hostname → danh sách IP (tách riêng để test monkeypatch được)."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4] if len(info) > 4 else None
        if sockaddr and str(sockaddr[0]) not in ips:
            ips.append(str(sockaddr[0]))
    return ips


def _is_safe_public_url(url: Any) -> bool:
    """URL http/https trỏ ra IP công cộng — chặn SSRF vào mạng nội bộ/metadata.

    Muse là agent nội bộ nhưng vẫn không được để nó mượn server fetch
    localhost / 10.x / 169.254.169.254 / file://... (kể cả qua redirect).
    """
    if not is_valid_http_url(url):
        return False
    raw = str(url).strip()
    try:
        parsed = urllib.parse.urlparse(raw)
        host = (parsed.hostname or "").rstrip(".").lower()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        return False
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return False
    # IP literal (kể cả IPv6 trong ngoặc vuông — urlparse đã bỏ ngoặc).
    try:
        ipaddress.ip_address(host)
        return _is_public_ip(host)
    except ValueError:
        pass
    try:
        ips = _resolve_host_ips(host, port)
    except Exception:  # noqa: BLE001 — không phân giải được → coi như không an toàn
        return False
    if not ips:
        return False
    return all(_is_public_ip(ip) for ip in ips)


def verify_url(url: str, *, timeout_sec: float = 6.0) -> bool:
    """Kiểm chứng URL tồn tại: HEAD, fallback GET khi 405/501; 200–399 → True.

    Chặn SSRF (chỉ http/https + IP công cộng) ở URL gốc và từng redirect.
    """
    current = str(url or "").strip()
    if not _is_safe_public_url(current):
        return False
    headers = {"User-Agent": "VideoSystemScout/1.0"}
    try:
        with httpx.Client(
            timeout=timeout_sec, follow_redirects=False, headers=headers
        ) as client:
            for _hop in range(4):  # tối đa 3 redirect
                resp = client.head(current)
                if resp.status_code in (405, 501):
                    resp = client.get(current)
                if 300 <= resp.status_code < 400:
                    resp_headers = getattr(resp, "headers", None) or {}
                    loc = None
                    if hasattr(resp_headers, "get"):
                        loc = resp_headers.get("location") or resp_headers.get("Location")
                    if not loc:
                        return 200 <= resp.status_code < 400
                    nxt = urllib.parse.urljoin(current, str(loc))
                    if not _is_safe_public_url(nxt):
                        return False
                    current = nxt
                    continue
                return 200 <= resp.status_code < 400
            return False
    except Exception:  # noqa: BLE001 — lỗi mạng/timeout → không kiểm chứng được
        return False


def _normalize_title(title: str) -> str:
    """Giống `service_proposals._normalize_title` (không import để tránh vòng)."""
    t = (title or "").lower()
    t = re.sub(r"[^\w\s]", " ", t, flags=re.UNICODE)
    return re.sub(r"\s+", " ", t).strip()


def create_muse_signal(
    store: Store,
    *,
    caller: str,
    title: str,
    source_url: str,
    source_name: str,
    observed: dict | None = None,
    observed_at: Any = None,
    extra_sources: list | None = None,
    style_profile: str = "stick_hero",
    summary: str | None = None,
    original_title: str | None = None,
    cfg: dict | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Tạo hoặc tái dùng signal `status='new'` cho proposal muse_scout.

    `muse_claimed` chỉ lưu audit — heat do server tự tính, không cộng điểm khai báo.
    Trả `{signal, reused, heat}`; refresh_heat lỗi → best-effort, heat=None.
    """
    ensure(store)
    t_now = float(time.time() if now is None else now)
    title_s = str(title or "").strip()
    title_norm = _normalize_title(title_s)
    url_s = (source_url or "").strip() or None

    # Bỏ qua signal `new` đang bị muse khác giữ lease (tránh giật signal của
    # người khác khi hai muse cùng cào một chủ đề).
    existing = store.query_one(
        "SELECT * FROM topic_signals WHERE status='new' AND ("
        "  (url IS NOT NULL AND url=?) OR title_norm=?) "
        "AND (claim_lease_until IS NULL OR claim_lease_until < ? "
        "     OR claimed_by IS NULL OR claimed_by = ?) "
        "ORDER BY created_at DESC LIMIT 1",
        (url_s or "\0none", title_norm, t_now, caller),
    )
    if existing:
        row = existing
        reused = True
    else:
        sid = new_id("sig")
        metrics = {
            "muse_claimed": observed if isinstance(observed, dict) else {},
            "source_name": (source_name or "").strip() or None,
            "claimed_by": caller,
            "observed_at": observed_at,
            "extra_sources": extra_sources if isinstance(extra_sources, list) else [],
            # Tiêu đề GỐC của bài/video nguồn (nếu muse gửi) — heat dùng tiêu đề
            # này để truy vấn HN/Google News thay vì title sáng tạo của proposal.
            "original_title": (original_title or "").strip()[:300] or None,
        }
        store.execute(
            "INSERT INTO topic_signals "
            "(id,source_kind,source_name,title,title_norm,url,summary,metrics_json,"
            "style_profile,priority_score,status,origin,submitted_by,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                sid,
                "muse_scout",
                caller,
                title_s,
                title_norm,
                url_s,
                (summary or "")[:1200] or None,
                json.dumps(metrics, ensure_ascii=False),
                style_profile or "stick_hero",
                0.0,
                "new",
                "muse_scout",
                caller,
                t_now,
                t_now,
            ),
        )
        row = store.query_one("SELECT * FROM topic_signals WHERE id=?", (sid,)) or {}
        reused = False

    heat_out: dict[str, Any] | None = None
    try:
        heat_out = service_heat.refresh_heat(store, row["id"])
    except Exception as exc:  # noqa: BLE001 — heat lỗi không được làm hỏng việc nộp
        logger.warning("heat refresh failed for muse signal %s: %s", row.get("id"), exc)
        heat_out = None
    if heat_out is not None:
        try:
            fresh = store.query_one("SELECT * FROM topic_signals WHERE id=?", (row["id"],))
            if fresh:
                row = fresh
        except Exception:  # noqa: BLE001
            pass
    return {"signal": row, "reused": reused, "heat": heat_out}


# --------------------------------------------------------------------------- #
# Cutoff / deliver / scheduler
# --------------------------------------------------------------------------- #

def _expire_hours() -> float:
    """Lazy import để tránh vòng import với service_proposals."""
    try:
        from .service_proposals import expire_hours
        return float(expire_hours())
    except Exception:  # noqa: BLE001 — fallback mặc định 12h
        return 12.0


def cutoff_day(
    store: Store,
    day: str | None = None,
    *,
    cfg: dict | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Chốt funnel ngày; status open → cutoff (idempotent với cutoff/delivered)."""
    ensure(store)
    cfg_n = load_daily_config(cfg)
    t_now = float(time.time() if now is None else now)
    day_s = _validate_day(day) if day else local_day(now=t_now, tz=cfg_n["timezone"])
    row = ensure_day(store, day_s, cfg=cfg_n, now=t_now)
    funnel = _funnel(store, day_s)
    cur_status = str(row.get("status") or "open")
    new_status = "cutoff" if cur_status == "open" else cur_status
    store.execute(
        "UPDATE proposal_supply_days SET status=?, submitted_n=?, passed_review_n=?, "
        "hot_n=?, parked_n=?, rejected_n=?, updated_at=? WHERE day=?",
        (
            new_status,
            funnel["submitted"],
            funnel["passed_review"],
            funnel["hot"],
            funnel["parked"],
            funnel["rejected"],
            t_now,
            day_s,
        ),
    )
    return store.query_one("SELECT * FROM proposal_supply_days WHERE day=?", (day_s,)) or {}


# --------------------------------------------------------------------------- #
# Digest Telegram (Phase 2) — soạn text từ DB, gửi lúc deliver, render lại khi callback
# --------------------------------------------------------------------------- #

_DIGEST_STATUS = {
    "awaiting_owner": ("⏳", "chờ duyệt"),
    "needs_script": ("✅", "đã duyệt"),
    "in_production": ("✅", "đã duyệt"),
    "rejected": ("❌", "đã từ chối"),
    "expired": ("⌛", "hết hạn"),
    "parked": ("🅿️", "parked"),
}


def _telegram_configured() -> bool:
    return bool(
        os.environ.get("VIDEO_TELEGRAM_BOT_TOKEN", "").strip()
        and os.environ.get("VIDEO_TELEGRAM_CHAT_ID", "").strip()
    )


def _send_telegram_digest(
    text: str, reply_markup: dict | None = None
) -> dict[str, Any] | None:
    token = os.environ["VIDEO_TELEGRAM_BOT_TOKEN"].strip()
    chat_id = os.environ["VIDEO_TELEGRAM_CHAT_ID"].strip()
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    body: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        body["reply_markup"] = reply_markup
    with httpx.Client(timeout=20.0) as client:
        resp = client.post(url, json=body)
    resp.raise_for_status()
    data = resp.json()
    return (data.get("result") or {}) if isinstance(data, dict) else {}


def _fmt_expire(exp: Any, tz_name: str) -> str:
    try:
        ts = float(exp)
    except (TypeError, ValueError):
        return "chưa tính"
    try:
        return datetime.fromtimestamp(ts, tz=_resolve_tz(tz_name)).strftime("%H:%M")
    except Exception:  # noqa: BLE001
        return "?"


def _digest_day_label(day: str) -> str:
    try:
        return date.fromisoformat(day).strftime("%d/%m")
    except ValueError:
        return day


def _format_digest(
    day: str,
    items: list[dict[str, Any]],
    funnel: dict[str, int],
    cfg_n: dict[str, Any],
) -> tuple[str, dict[str, Any] | None]:
    """Soạn text HTML + inline keyboard (giới hạn an toàn < 4096 ký tự Telegram).

    `items` mỗi phần tử: id, index, status, title, hook, heat_score, heat_tier,
    avg_score, expire_at. Item còn `awaiting_owner` có nút ✅/❌
    (`pd:ok:{day}:{id}` / `pd:no:{day}:{id}` — kèm ngày để callback render đúng
    digest kể cả item backlog); item đã xử lý chỉ còn dấu trạng thái, nút biến mất.
    """
    e = html.escape
    passed = int(funnel.get("passed_review", 0))
    submitted = int(funnel.get("submitted", 0))
    lines = [
        f"📋 <b>Proposal hôm nay — {e(_digest_day_label(day))}</b> · "
        f"{passed} đạt chuẩn / {submitted} nộp",
        (
            f"📊 Nộp {submitted} · Qua chấm {passed} · Hot {int(funnel.get('hot', 0))} · "
            f"Parked {int(funnel.get('parked', 0))} · Loại {int(funnel.get('rejected', 0))}"
        ),
    ]
    budget = 3400  # Telegram hard limit 4096 — chừa đệm cho header/footer/nút
    used_items: list[dict[str, Any]] = []
    skipped = 0
    if not items:
        lines.append("\nHôm nay không có proposal nào đạt chuẩn.")
    else:
        lines.append("")
        total_len = sum(len(l) + 1 for l in lines)
        for it in items:
            idx = int(it.get("index") or 0)
            status = str(it.get("status") or "awaiting_owner")
            mark, label = _DIGEST_STATUS.get(status, ("•", status))
            title = e(str(it.get("title") or "").strip()[:160])
            score = _to_float(it.get("heat_score"))
            tier = it.get("heat_tier") or service_heat.heat_tier(score)
            avg = it.get("avg_score")
            avg_part = f" · điểm {avg}" if avg is not None else ""
            block: list[str] = []
            if status == "awaiting_owner":
                exp_txt = _fmt_expire(it.get("expire_at"), cfg_n["timezone"])
                block.append(f"{idx}. <b>{title}</b>")
                block.append(
                    f"   🔥 heat {score:g} ({e(str(tier))}){avg_part} · ⏳ hết hạn {exp_txt}"
                )
            else:
                block.append(f"{idx}. {mark} <b>{title}</b> — {e(label)}{avg_part}")
            hook = str(it.get("hook") or "").strip()
            if hook:
                block.append(f"   🎣 {e(hook[:120])}")
            block_len = sum(len(l) + 1 for l in block)
            if total_len + block_len > budget:
                skipped += 1
                continue
            total_len += block_len
            lines.extend(block)
            used_items.append(it)
        if skipped:
            lines.append(f"… (+{skipped} mục nữa — mở web để xem và duyệt)")
    pending = [
        it for it in used_items
        if str(it.get("status") or "awaiting_owner") == "awaiting_owner"
    ]
    rows: list[list[dict[str, str]]] = []
    for i in range(0, len(pending), 2):
        row: list[dict[str, str]] = []
        for it in pending[i:i + 2]:
            idx = int(it.get("index") or 0)
            pid = str(it.get("id"))
            row.append({"text": f"✅ #{idx}", "callback_data": f"pd:ok:{day}:{pid}"})
            row.append({"text": f"❌ #{idx}", "callback_data": f"pd:no:{day}:{pid}"})
        rows.append(row)
    web_url = str(cfg_n.get("web_url") or "").rstrip("/")
    if web_url:
        rows.append([{"text": "🌐 Mở web", "url": f"{web_url}/shorts.html#mpInboxPanel"}])
    markup = {"inline_keyboard": rows} if rows else None
    return "\n".join(lines), markup


def render_digest_message(
    store: Store,
    day: str,
    *,
    cfg: dict | None = None,
) -> dict[str, Any]:
    """Dựng lại digest từ DB (trạng thái proposal hiện tại) — dùng khi owner bấm
    `pd:ok:{pid}` / `pd:no:{pid}` để cập nhật đúng tin đã gửi."""
    ensure(store)
    cfg_n = load_daily_config(cfg)
    day_s = _validate_day(day)
    row = store.query_one("SELECT * FROM proposal_supply_days WHERE day=?", (day_s,)) or {}
    digest: dict[str, Any] = {}
    raw = row.get("digest_json")
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                digest = parsed
        except (TypeError, ValueError):
            digest = {}
    raw_items = digest.get("items") if isinstance(digest, dict) else None
    if not isinstance(raw_items, list):
        # Chưa có digest (hoặc digest_json hỏng) → KHÔNG được coi là digest rỗng
        # rồi ghi đè tin đang có bằng "không có proposal nào" (cross-review).
        return {
            "day": day_s, "ok": False, "text": None, "reply_markup": None,
            "items": [], "pending_ids": [],
        }
    funnel = _funnel(store, day_s)
    hot_t, warm_t = _heat_thresholds()
    items: list[dict[str, Any]] = []
    for idx, d in enumerate(raw_items, start=1):
        pid = d.get("id") if isinstance(d, dict) else None
        if not pid:
            continue
        pr = store.query_one("SELECT * FROM muse_proposals WHERE id=?", (pid,))
        if not pr:
            continue
        score = _to_float(pr.get("heat_score"))
        items.append({
            "id": pr["id"],
            "index": idx,
            "title": pr["title"],
            "hook": pr.get("hook"),
            "heat_score": score,
            "heat_tier": service_heat.heat_tier(score, hot=hot_t, warm=warm_t),
            "avg_score": pr.get("avg_score"),
            "expire_at": pr.get("expire_at"),
            "status": pr.get("status"),
        })
    text, markup = _format_digest(day_s, items, funnel, cfg_n)
    pending = [it["id"] for it in items if it["status"] == "awaiting_owner"]
    return {
        "day": day_s,
        "ok": True,
        "text": text,
        "reply_markup": markup,
        "items": items,
        "pending_ids": pending,
    }


def deliver_daily_supply(
    store: Store,
    day: str | None = None,
    *,
    cfg: dict | None = None,
    now: float | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Gom proposal awaiting_owner chưa giao thành digest web (Phase 0 KHÔNG gửi Telegram).

    - Lần đầu: item chưa giao được set `delivered_at=now`, `expire_at=now+expire_hours`;
      ngày chuyển `status='delivered'`, lưu `digest_json` + funnel.
    - Gọi lại khi đã giao (force=False): trả `already_delivered=True`, không đổi DB.
    - `force=True`: soạn lại digest từ toàn bộ awaiting_owner của ngày; item đã giao
      giữ nguyên `delivered_at/expire_at` cũ, chỉ item chưa giao mới được set hạn;
      `proposal_supply_days.delivered_at` cập nhật theo lần giao mới.
    """
    ensure(store)
    cfg_n = load_daily_config(cfg)
    t_now = float(time.time() if now is None else now)
    day_s = _validate_day(day) if day else local_day(now=t_now, tz=cfg_n["timezone"])
    if day_s > local_day(now=t_now, tz=cfg_n["timezone"]):
        raise DailySupplyError(
            422, "Không thể giao digest cho ngày tương lai.", "future_day"
        )
    row = ensure_day(store, day_s, cfg=cfg_n, now=t_now)

    if row.get("delivered_at") is not None and not force:
        return {
            "day": day_s,
            "already_delivered": True,
            "delivered_at": row.get("delivered_at"),
            "items": _awaiting_items(store, day_s, cfg_n),
        }

    expire_at = t_now + _expire_hours() * 3600.0
    # Backlog: proposal daily chưa giao từ ngày trước (settle sau giờ deliver)
    # phải được gom vào lần deliver kế tiếp (plan §5.3), nếu không sẽ kẹt
    # awaiting_owner vĩnh viễn vì expire_stale miễn trừ daily chưa deliver.
    where = "supply_day IS NOT NULL AND supply_day <= ? AND status='awaiting_owner'"
    params: list[Any] = [day_s]
    if force:
        where += " AND (supply_day = ? OR delivered_at IS NULL)"
        params.append(day_s)
    else:
        where += " AND delivered_at IS NULL"
    candidates = store.query(
        f"SELECT * FROM muse_proposals WHERE {where} "
        "ORDER BY COALESCE(heat_score,0) DESC, COALESCE(avg_score,0) DESC, created_at ASC",
        tuple(params),
    )
    limit = max(0, int(cfg_n.get("digest_max_items", 10)))
    candidates = candidates[:limit]

    hot_t, warm_t = _heat_thresholds()
    items: list[dict[str, Any]] = []
    for r in candidates:
        if r.get("delivered_at") is None:
            # Guard trạng thái để không đè quyết định owner xảy ra đồng thời.
            changed = store.execute(
                "UPDATE muse_proposals SET delivered_at=?, expire_at=? "
                "WHERE id=? AND status='awaiting_owner' AND delivered_at IS NULL",
                (t_now, expire_at, r["id"]),
            )
            if not changed:
                continue
            item_expire_at: Any = expire_at
        else:
            item_expire_at = r.get("expire_at")
        score = _to_float(r.get("heat_score"))
        items.append({
            "id": r["id"],
            "title": r["title"],
            "hook": r.get("hook"),
            "heat_score": score,
            "heat_tier": service_heat.heat_tier(score, hot=hot_t, warm=warm_t),
            "avg_score": r.get("avg_score"),
            "expire_at": item_expire_at,
        })

    funnel = _funnel(store, day_s)
    fmt_items = [
        {**it, "index": i, "status": "awaiting_owner"}
        for i, it in enumerate(items, start=1)
    ]
    text, markup = _format_digest(day_s, fmt_items, funnel, cfg_n)
    digest = {
        "day": day_s,
        "generated_at": t_now,
        "items": items,
        "funnel": funnel,
        "empty": len(items) == 0,
        "text": text,
        "telegram_sent": False,
        "telegram_message_id": None,
        "telegram_error": None,
    }
    # Ghi digest TRƯỚC khi gửi Telegram: callback có thể tới ngay khi tin vừa
    # hiện, nếu chưa có digest_json thì render sẽ rỗng và xoá mất tin (cross-review).
    store.execute(
        "UPDATE proposal_supply_days SET status='delivered', delivered_at=?, "
        "digest_json=?, submitted_n=?, passed_review_n=?, hot_n=?, parked_n=?, "
        "rejected_n=?, updated_at=? WHERE day=?",
        (
            t_now,
            json.dumps(digest, ensure_ascii=False),
            funnel["submitted"],
            funnel["passed_review"],
            funnel["hot"],
            funnel["parked"],
            funnel["rejected"],
            t_now,
            day_s,
        ),
    )
    telegram_sent = False
    telegram_message_id: Any = None
    telegram_error: str | None = None
    if (
        cfg_n.get("telegram", True)
        and _telegram_configured()
        and (items or cfg_n.get("notify_empty", True))
    ):
        try:
            sent = _send_telegram_digest(text, markup)
            telegram_sent = True
            telegram_message_id = (sent or {}).get("message_id")
        except Exception as exc:  # noqa: BLE001 — gửi Telegram lỗi không chặn deliver web
            telegram_error = f"{type(exc).__name__}: {str(exc)[:160]}"
            logger.warning("daily digest telegram failed: %s", telegram_error)
        digest["telegram_sent"] = telegram_sent
        digest["telegram_message_id"] = telegram_message_id
        digest["telegram_error"] = telegram_error
        store.execute(
            "UPDATE proposal_supply_days SET digest_json=? WHERE day=?",
            (json.dumps(digest, ensure_ascii=False), day_s),
        )
    return {
        "day": day_s,
        "already_delivered": False,
        "delivered_at": t_now,
        "items": items,
        "digest": digest,
        "text": text,
        "reply_markup": markup,
        "telegram_sent": telegram_sent,
        "telegram_message_id": telegram_message_id,
        "telegram_error": telegram_error,
    }


def _tick(
    store: Store, *, now: float | None = None, cfg: dict | None = None
) -> dict[str, Any]:
    """Một nhịp scheduler: mở ngày nếu chưa có, cutoff đúng giờ, deliver đúng giờ."""
    cfg_n = load_daily_config(cfg)
    t_now = float(time.time() if now is None else now)
    zone = cfg_n["timezone"]
    day = local_day(now=t_now, tz=zone)
    row = ensure_day(store, day, cfg=cfg_n, now=t_now)
    cutoff_ts = _to_float(
        row.get("cutoff_at"), _at_time(day, cfg_n["cutoff_at"], zone, DEFAULT_CUTOFF_AT)
    )
    deliver_ts = _to_float(
        row.get("deliver_at"), _at_time(day, cfg_n["deliver_at"], zone, DEFAULT_DELIVER_AT)
    )
    status = str(row.get("status") or "open")
    did_cutoff = False
    did_deliver = False
    if status == "open" and t_now >= cutoff_ts:
        row = cutoff_day(store, day, cfg=cfg_n, now=t_now)
        status = str(row.get("status") or "cutoff")
        did_cutoff = True
    if status in {"open", "cutoff"} and t_now >= deliver_ts:
        deliver_daily_supply(store, day, cfg=cfg_n, now=t_now)
        status = "delivered"
        did_deliver = True
    return {"day": day, "cutoff": did_cutoff, "delivered": did_deliver, "status": status}


def start_daily_supply_scheduler(store: Store) -> threading.Thread | None:
    """Daemon thread tick 60s. Chỉ chạy khi enabled; env ..._SCHEDULER=0 để tắt."""
    try:
        cfg = load_daily_config()
    except Exception:  # noqa: BLE001 — config lỗi không được làm sập startup
        return None
    if not cfg.get("enabled"):
        return None
    gate = os.environ.get("VIDEO_DAILY_SUPPLY_SCHEDULER", "1").strip().lower()
    if gate in {"0", "false", "no", "off"}:
        logger.info("daily supply scheduler disabled (VIDEO_DAILY_SUPPLY_SCHEDULER=%s)", gate)
        return None

    def _loop() -> None:
        while True:
            try:
                _tick(store)
            except Exception as exc:  # noqa: BLE001 — scheduler không được chết
                logger.exception("daily supply scheduler error: %s", exc)
            time.sleep(60)

    th = threading.Thread(target=_loop, name="daily-supply", daemon=True)
    th.start()
    return th
