"""Hiện diện của muse — "con nào còn sống, đang làm gì" (plan_muse_ops_v1 mục A).

Vì sao cần: 50 muse chạy song song; một con chết giữa lúc gen chỉ để lại một
claim lease lặng lẽ hết hạn. Owner không có cách nào thấy con đó. Module này
giữ *heartbeat* (một row / identity, UPSERT) và *danh sách sống* (LEFT JOIN
`muse_identities` với `muse_presence`).

Nguyên tắc dữ liệu:
- `muse_identities` là nguồn chân lý về *ai tồn tại*; `muse_presence` chỉ là
  heartbeat gần nhất. Không xoá row presence khi muse im — `last_seen` cũ chính
  là tín hiệu treo.
- Muse chưa từng báo danh vẫn phải hiện trong `live_muses` (`state="idle"`,
  `last_seen=None`, `is_stale=True`). Đó là con chết ngay từ đầu — thứ cần thấy
  nhất.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any

from .store import now

STATES = ("idle", "working", "blocked")
DEFAULT_STALE_SEC = 300

# -- Capability cooldown (hết hạn mức / kẹt vùng / nhả việc liên tục) ---------
# Khi một muse hết budget video (403 video_daily_budget_exhausted), bị chặn
# vùng, hoặc claim→nhả liên tục không upload, server đánh dấu cooldown cho
# `clip_gen` của muse đó. Dispatch vẫn giao keyframe/prompt/script/review cho
# nó nhưng KHÔNG giao clip nữa — clip tự chuyển sang muse khác còn quota.
CAPABILITY_CLIP_GEN = "clip_gen"
COOLDOWN_REASONS = ("budget_exhausted", "region_blocked", "release_streak", "static_clips")
BUDGET_COOLDOWN_SEC = 6 * 3600
REGION_COOLDOWN_SEC = 24 * 3600
RELEASE_STREAK_COOLDOWN_SEC = 6 * 3600
RELEASE_STREAK_THRESHOLD = 3
CLIP_GEN_RETRY_AFTER_SEC = 300
# Clip bị cổng mù loại vì chủ thể tĩnh/Ken Burns liên tiếp → tạm dừng giao clip
# cho muse đó để không đốt lượt gen (đã có 32 lượt bị đốt đêm 2026-12-21).
STATIC_CLIP_FAIL_THRESHOLD = 2
STATIC_CLIP_FAIL_WINDOW_SEC = 2 * 3600
STATIC_CLIP_COOLDOWN_SEC = 3 * 3600
_STATIC_REASON_RE = re.compile(
    r"(^\s*STATIC|KEN\s*BURNS|STATIC_PAN_ONLY|completely\s+static|frozen)",
    re.IGNORECASE,
)

_COOLDOWN_DDL = """
CREATE TABLE IF NOT EXISTS muse_capability_cooldowns (
  identity TEXT NOT NULL,
  capability TEXT NOT NULL,
  reason TEXT NOT NULL,
  cooldown_until REAL NOT NULL,
  updated_at REAL,
  PRIMARY KEY (identity, capability)
)
"""

# Lưu ý: heartbeat có nhắc "video budget exhausted" (daemon lặp lại mỗi vòng)
# KHÔNG được tự đặt lại cooldown — xem test_noextend. Chỉ comment, release
# reason và region_blocked mới kích hoạt.
_BUDGET_RE = re.compile(
    r"(video_daily_budget_exhausted|budget[^.\n]{0,60}(exhaust|ran out|used up|hit)"
    r"|hết hạn mức|het han muc|quota[^.\n]{0,40}(exhaust|hết|het))",
    re.IGNORECASE,
)
_REGION_RE = re.compile(
    r"(blocked in (the )?account region|region[_\s-]?blocked|account region"
    r"|không khả dụng ở khu vực|khong kha dung o khu vuc)",
    re.IGNORECASE,
)

# Free text từ agent hiển thị trên dashboard 50 dòng — cắt để một note dài
# không phình bảng / phá layout.
NOTE_MAX_CHARS = 200

# Thứ tự ưu tiên khi owner quét danh sách: việc đang chạy lên đầu.
_STATE_ORDER = {"working": 0, "blocked": 1, "idle": 2}
_NEVER_SEEN_ORDER = 3

_UPSERT_SQL = """
INSERT INTO muse_presence
  (identity, state, item_id, shot_index, note, last_seen)
VALUES (?, ?, ?, ?, ?, ?)
ON CONFLICT(identity) DO UPDATE SET
  state=excluded.state,
  item_id=excluded.item_id,
  shot_index=excluded.shot_index,
  note=excluded.note,
  last_seen=excluded.last_seen
"""

_LIVE_SQL = """
SELECT i.name AS name,
       i.scope AS scope,
       i.active AS active,
       i.last_login_at AS last_login_at,
       p.state AS state,
       p.item_id AS item_id,
       p.shot_index AS shot_index,
       p.note AS note,
       p.last_seen AS last_seen
FROM muse_identities i
LEFT JOIN muse_presence p ON p.identity = i.name
"""


class PresenceError(Exception):
    """Lỗi nghiệp vụ — route đổi thành ApiError(status, message, code)."""

    def __init__(self, status_code: int, message: str, code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def _clean_note(note: Any) -> str | None:
    if note is None:
        return None
    return str(note)[:NOTE_MAX_CHARS]


def heartbeat(store, identity: str, body: dict) -> dict:
    """UPSERT heartbeat cho `identity`. Idempotent: gọi N lần vẫn 1 row.

    `item_id` / `shot_index` đi thẳng vào DB, không kiểm tra FK — muse có thể
    báo việc trên job vừa bị xoá, và heartbeat không bao giờ được phép fail vì
    lý do đó (mất tín hiệu sống).
    """
    # Row presence của một identity không tồn tại sẽ KHÔNG bao giờ hiện trên
    # dashboard (live_muses LEFT JOIN từ muse_identities) — tức là ghi rác vô
    # hình. Báo lỗi để caller biết mình đang dùng sai tên, thay vì im lặng.
    if not store.query_one("SELECT 1 FROM muse_identities WHERE name=?", (identity,)):
        raise PresenceError(
            404,
            f"Không có muse identity tên {identity!r}. Kiểm tra lại mã/token đang dùng.",
            "unknown_identity",
        )

    state = body.get("state")
    if state is None:
        state = "idle"
    if state not in STATES:
        raise PresenceError(
            422, f"state không hợp lệ: {state!r} (chỉ {STATES})", "invalid_state")

    item_id = body.get("item_id")
    shot_index = body.get("shot_index")
    if shot_index is not None:
        try:
            shot_index = int(shot_index)
        except (TypeError, ValueError):
            shot_index = None  # rác từ agent không được làm hỏng cột số
    note = _clean_note(body.get("note"))
    last_seen = now()

    store.execute(
        _UPSERT_SQL,
        (identity, state, item_id, shot_index, note, last_seen),
    )
    # Bị chặn vùng: đặt cooldown 24h (nếu chưa có). KHÔNG đặt/giãn theo note
    # "budget exhausted" lặp lại từ daemon — tránh tự khoá vĩnh viễn.
    if note and _REGION_RE.search(note):
        if active_capability_cooldown(store, identity) is None:
            set_capability_cooldown(
                store, identity, CAPABILITY_CLIP_GEN, "region_blocked", REGION_COOLDOWN_SEC
            )
    return {
        "identity": identity,
        "state": state,
        "item_id": item_id,
        "shot_index": shot_index,
        "note": note,
        "last_seen": last_seen,
        "clip_gen_cooldown": active_capability_cooldown(store, identity),
    }


# -- Capability cooldown helpers ---------------------------------------------

def _ensure_cooldown_table(store) -> None:
    try:
        store.execute(_COOLDOWN_DDL)
    except Exception:  # noqa: BLE001
        pass


def _cooldown_payload(row: dict[str, Any] | None, now_ts: float | None = None) -> dict[str, Any] | None:
    if not row:
        return None
    t = time.time() if now_ts is None else float(now_ts)
    try:
        until = float(row.get("cooldown_until") or 0.0)
    except (TypeError, ValueError):
        return None
    if until <= t:
        return None
    return {
        "identity": row.get("identity"),
        "capability": row.get("capability"),
        "reason": row.get("reason"),
        "cooldown_until": until,
        "remaining_sec": round(until - t, 1),
        "retry_after_sec": CLIP_GEN_RETRY_AFTER_SEC,
    }


def set_capability_cooldown(
    store, identity: str, capability: str, reason: str, duration_sec: float
) -> dict[str, Any]:
    """Đặt (hoặc thay) cooldown cho capability của một muse. Luôn ghi đè hạn mới."""
    _ensure_cooldown_table(store)
    t = time.time()
    until = t + max(1.0, float(duration_sec))
    store.execute(
        "INSERT INTO muse_capability_cooldowns "
        "(identity, capability, reason, cooldown_until, updated_at) VALUES (?,?,?,?,?) "
        "ON CONFLICT(identity, capability) DO UPDATE SET reason=excluded.reason, "
        "cooldown_until=excluded.cooldown_until, updated_at=excluded.updated_at",
        (identity, capability, reason, until, t),
    )
    return {
        "identity": identity,
        "capability": capability,
        "reason": reason,
        "cooldown_until": until,
        "remaining_sec": round(until - t, 1),
        "retry_after_sec": CLIP_GEN_RETRY_AFTER_SEC,
    }


def clear_capability_cooldown(store, identity: str, capability: str = CAPABILITY_CLIP_GEN) -> bool:
    _ensure_cooldown_table(store)
    try:
        return store.execute(
            "DELETE FROM muse_capability_cooldowns WHERE identity=? AND capability=?",
            (identity, capability),
        ) > 0
    except Exception:  # noqa: BLE001
        return False


def active_capability_cooldown(
    store, identity: str, capability: str = CAPABILITY_CLIP_GEN
) -> dict[str, Any] | None:
    try:
        _ensure_cooldown_table(store)
        row = store.query_one(
            "SELECT * FROM muse_capability_cooldowns WHERE identity=? AND capability=?",
            (identity, capability),
        )
    except Exception:  # noqa: BLE001
        return None
    return _cooldown_payload(dict(row) if row else None)


def cooldown_reason_for_text(text: Any) -> str | None:
    raw = str(text or "")
    if _BUDGET_RE.search(raw):
        return "budget_exhausted"
    if _REGION_RE.search(raw):
        return "region_blocked"
    return None


def note_clip_gen_issue(store, identity: str, text: Any) -> dict[str, Any] | None:
    """Muse báo hết budget / kẹt vùng qua comment hoặc release reason → cooldown."""
    reason = cooldown_reason_for_text(text)
    if not reason:
        return None
    duration = REGION_COOLDOWN_SEC if reason == "region_blocked" else BUDGET_COOLDOWN_SEC
    return set_capability_cooldown(store, identity, CAPABILITY_CLIP_GEN, reason, duration)


def is_static_clip_reason(text: Any) -> bool:
    return bool(_STATIC_REASON_RE.search(str(text or "")))


def note_static_clip_fail(store, identity: str) -> dict[str, Any] | None:
    """Muse gen clip bị loại vì chủ thể tĩnh/Ken Burns nhiều lần → cooldown clip_gen.

    Đếm số task clip failed có phiếu hard_fail static của chính generator trong
    cửa sổ gần đây; đủ ngưỡng thì tạm dừng giao clip cho muse đó (vẫn làm
    keyframe/prompt/script/review). Clip sẽ chuyển sang muse khác còn quota.
    """
    if not identity:
        return None
    try:
        _ensure_cooldown_table(store)
        if active_capability_cooldown(store, identity) is not None:
            return active_capability_cooldown(store, identity)
        rows = store.query(
            "SELECT DISTINCT t.task_id, s.hard_fail_reason FROM blind_gate_tasks t "
            "JOIN blind_gate_scores s ON s.task_id=t.task_id "
            "WHERE t.artifact_kind='clip' AND t.status='failed' AND t.generator=? "
            "AND t.created_at >= ? AND s.hard_fail=1",
            (identity, time.time() - STATIC_CLIP_FAIL_WINDOW_SEC),
        )
    except Exception:  # noqa: BLE001
        return None
    tasks = {
        str(r.get("task_id"))
        for r in rows
        if is_static_clip_reason(r.get("hard_fail_reason"))
    }
    # Clip bị QC chặn ngay lúc upload (422 clip_ken_burns / clip_static_or_frozen)
    # cũng tính là một lần đốt lượt gen — không có task cổng mù nên phải đếm event.
    qc_static = 0
    try:
        ev_rows = store.query(
            "SELECT payload_json FROM events WHERE type='clip.qc_rejected' AND actor=? AND at >= ?",
            (identity, time.time() - STATIC_CLIP_FAIL_WINDOW_SEC),
        )
        for r in ev_rows:
            try:
                payload = json.loads(r.get("payload_json") or "{}")
            except (TypeError, ValueError):
                payload = {}
            if str(payload.get("code") or "") in {"clip_static_or_frozen", "clip_ken_burns"}:
                qc_static += 1
    except Exception:  # noqa: BLE001
        qc_static = 0
    if len(tasks) + qc_static >= STATIC_CLIP_FAIL_THRESHOLD:
        return set_capability_cooldown(
            store, identity, CAPABILITY_CLIP_GEN, "static_clips", STATIC_CLIP_COOLDOWN_SEC
        )
    return None


def note_clip_release(store, identity: str, reason_text: Any = None) -> dict[str, Any] | None:
    """Sau khi muse nhả claim gen: budget/region reason → cooldown ngay; còn lại
    đếm số shot đang bị skip (claim→nhả liên tục không upload) → release_streak."""
    explicit = note_clip_gen_issue(store, identity, reason_text)
    if explicit:
        return explicit
    try:
        row = store.query_one(
            "SELECT COUNT(*) AS n FROM shot_gen_skips WHERE caller=? AND skip_until > ?",
            (identity, time.time()),
        ) or {}
        n = int(row.get("n") or 0)
    except Exception:  # noqa: BLE001
        n = 0
    if n >= RELEASE_STREAK_THRESHOLD:
        return set_capability_cooldown(
            store, identity, CAPABILITY_CLIP_GEN, "release_streak", RELEASE_STREAK_COOLDOWN_SEC
        )
    return None


def _resolve_stale_sec(stale_sec: int | None) -> int:
    """Explicit arg → env MUSE_STALE_SEC → DEFAULT_STALE_SEC.

    Env hỏng (`abc`, rỗng) rơi về mặc định chứ không ném — một lỗi gõ trong
    `.env` không được làm sập dashboard.
    """
    if stale_sec is not None:
        return stale_sec if stale_sec > 0 else DEFAULT_STALE_SEC
    raw = os.environ.get("MUSE_STALE_SEC")
    if raw is None or not raw.strip():
        return DEFAULT_STALE_SEC
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_STALE_SEC
    # 0 hoặc âm sẽ biến mọi muse thành treo — vô nghĩa, rơi về mặc định.
    return value if value > 0 else DEFAULT_STALE_SEC


def _sort_key(muse: dict) -> tuple[int, str]:
    if muse["last_seen"] is None:
        group = _NEVER_SEEN_ORDER
    else:
        group = _STATE_ORDER.get(muse["state"], _STATE_ORDER["idle"])
    return (group, muse["name"])


def live_muses(store, stale_sec: int | None = None,
               now_ts: float | None = None) -> dict:
    """Mọi identity (kể cả inactive / chưa từng báo danh) + trạng thái hiện diện.

    `is_stale` = chưa có row presence, hoặc `now - last_seen > stale_sec`
    (đúng bằng `stale_sec` KHÔNG coi là treo).

    Các nhóm rời nhau: `working + blocked + idle + never_seen = total`, còn
    `stale` là tập con của ba nhóm đầu (đã báo danh rồi im).
    """
    stale_sec = _resolve_stale_sec(stale_sec)
    if now_ts is None:
        now_ts = now()

    try:
        _ensure_cooldown_table(store)
        cooldown_rows = {
            str(r["identity"]): dict(r)
            for r in store.query(
                "SELECT * FROM muse_capability_cooldowns WHERE capability=?",
                (CAPABILITY_CLIP_GEN,),
            )
        }
    except Exception:  # noqa: BLE001
        cooldown_rows = {}

    muses: list[dict[str, Any]] = []
    for row in store.query(_LIVE_SQL):
        last_seen = row["last_seen"]
        if last_seen is None:
            state = "idle"
            age_sec = None
            is_stale = True
        else:
            state = row["state"]
            age_sec = now_ts - last_seen
            is_stale = age_sec > stale_sec
        muses.append({
            "name": row["name"],
            "scope": row["scope"],
            "active": bool(row["active"]),
            "state": state,
            "item_id": row["item_id"],
            "shot_index": row["shot_index"],
            "note": row["note"],
            "last_seen": last_seen,
            "age_sec": age_sec,
            "is_stale": is_stale,
            "last_login_at": row["last_login_at"],
            "clip_gen_cooldown": _cooldown_payload(
                cooldown_rows.get(str(row["name"])), now_ts
            ),
        })

    muses.sort(key=_sort_key)

    return {
        "muses": muses,
        "stale_sec": stale_sec,
        "total": len(muses),
        # `stale` chỉ tính con ĐÃ từng báo danh rồi im. Con chưa từng báo danh
        # nằm riêng ở `never_seen`; nếu gộp vào đây thì các con số trên header
        # cộng lại vượt `total` và owner không đọc được gì.
        "stale": sum(1 for m in muses
                     if m["is_stale"] and m["last_seen"] is not None),
        "working": sum(1 for m in muses if m["state"] == "working"),
        "idle": sum(1 for m in muses if m["state"] == "idle"
                    and m["last_seen"] is not None),
        "blocked": sum(1 for m in muses if m["state"] == "blocked"),
        "never_seen": sum(1 for m in muses if m["last_seen"] is None),
    }
