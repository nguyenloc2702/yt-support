"""Watchdog for shorts stuck in non-terminal states.

Production symptom: shorts sit in `producing`/`queued`/`scripted` for days
because nothing bumps their `updated_at` anymore. This module detects them
deterministically and closes them by setting `status='failed'` plus an
`error_detail` line. It NEVER deletes rows, files or assets — the owner can
read what happened and re-run.

Design: the decision is a pure function (`decide`); DB access lives in
`find_stuck`/`close_stuck`, so unit tests can pin the rules without a store.

Rules (do not widen without changing the tests):

  - non-terminal, therefore potentially stuck: `queued`, `producing`, `scripted`
  - never touched: `draft` (owner may be editing), `ready`, `failed`, `cancelled`
  - age = now - COALESCE(updated_at, created_at); a working short bumps
    `updated_at`, so age is the liveness signal
  - TTL is inclusive: age == TTL is not stuck yet, age > TTL is
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Iterable, Mapping

logger = logging.getLogger("video-system.short_watchdog")

# Statuses that can get stuck. `draft` is deliberately absent.
NON_TERMINAL: tuple[str, ...] = ("queued", "producing", "scripted")

# status -> (env var, default TTL in MINUTES)
# `queued` = 180 chứ không phải 60: short đang xếp hàng chờ worker rảnh KHÔNG
# bump `updated_at`, nên hàng đợi chậm 1-2 tiếng trông y hệt short chết. 60 phút
# sẽ giết short khoẻ trong lúc render đang bận. Hạ xuống được bằng env khi biết
# chắc worker luôn rảnh trong 1 giờ.
TTL_ENV: dict[str, tuple[str, int]] = {
    "queued": ("SHORT_TTL_QUEUED_MIN", 180),
    "producing": ("SHORT_TTL_PRODUCING_MIN", 120),
    "scripted": ("SHORT_TTL_SCRIPTED_MIN", 1440),
}


def ttls_from_env(env: Mapping[str, str] | None = None) -> dict[str, int]:
    """Build {status: ttl_seconds} from the environment.

    Env values are minutes (the `_MIN` suffix); a malformed value falls back to
    the documented default instead of crashing the scheduler.
    """
    src = os.environ if env is None else env
    out: dict[str, int] = {}
    for status, (var, default_min) in TTL_ENV.items():
        raw = src.get(var)
        minutes = default_min
        if raw not in (None, ""):
            try:
                minutes = int(str(raw).strip())
            except ValueError:
                minutes = default_min
        out[status] = max(0, minutes) * 60
    return out


def decide(
    status: str,
    age_sec: float,
    ttls: Mapping[str, int],
    *,
    at: float | None = None,
) -> str | None:
    """Return the `error_detail` reason when `status` is stuck, else None.

    Pure: no DB, no I/O. `at` is an optional epoch used only to stamp the
    reason (defaults to the current time) so one run can share one timestamp.
    """
    ttl = ttls.get(status)
    if ttl is None or age_sec <= ttl:
        return None
    stamp = time.strftime(
        "%Y-%m-%dT%H:%M", time.localtime(time.time() if at is None else at)
    )
    return (
        f"watchdog {stamp}: stuck in '{status}' for {age_sec / 3600:.1f}h "
        f"(TTL {int(round(ttl / 60))}m)"
    )


def find_stuck(
    store: Any,
    *,
    ttls: Mapping[str, int] | None = None,
    only: Iterable[str] | None = None,
    now_ts: float | None = None,
) -> list[dict[str, Any]]:
    """Read-only scan. Returns stuck candidates, oldest first."""
    ttls = ttls_from_env() if ttls is None else ttls
    now_ts = time.time() if now_ts is None else now_ts
    wanted = {s for s in (only if only is not None else NON_TERMINAL)
              if s in NON_TERMINAL}
    statuses = [s for s in NON_TERMINAL if s in wanted]
    if not statuses:
        return []
    marks = ",".join("?" * len(statuses))
    rows = store.query(
        "SELECT id, status, COALESCE(updated_at, created_at) AS last_touch "
        f"FROM shorts WHERE status IN ({marks}) ORDER BY last_touch ASC",
        tuple(statuses),
    )
    stuck: list[dict[str, Any]] = []
    for row in rows:
        last_touch = row["last_touch"]
        if last_touch is None:  # no clock at all — cannot prove it is stuck
            continue
        age_sec = now_ts - float(last_touch)
        reason = decide(row["status"], age_sec, ttls, at=now_ts)
        if reason is None:
            continue
        stuck.append(
            {
                "id": row["id"],
                "status": row["status"],
                "age_sec": age_sec,
                "last_touch": float(last_touch),
                "reason": reason,
            }
        )
    return stuck


def _data_dir() -> Path:
    d = os.environ.get("VIDEO_DATA_DIR")
    if d:
        return Path(d)
    return Path(__file__).resolve().parents[2] / "data"


def default_log_path() -> Path:
    return _data_dir() / "short_watchdog_log.jsonl"


def close_stuck(
    store: Any,
    *,
    apply: bool = False,
    only: Iterable[str] | None = None,
    ttls: Mapping[str, int] | None = None,
    now_ts: float | None = None,
    log_path: str | Path | None = None,
) -> dict[str, Any]:
    """Find stuck shorts and, when `apply`, mark them failed.

    Returns `{apply, now, stuck, closed, skipped, log_path}`. `skipped` holds
    candidates whose row changed between the scan and the update (CAS guard):
    a short that bumped `updated_at` in the meantime is left alone.
    """
    now_ts = time.time() if now_ts is None else now_ts
    stuck = find_stuck(store, ttls=ttls, only=only, now_ts=now_ts)
    result: dict[str, Any] = {
        "apply": bool(apply),
        "now": now_ts,
        "stuck": stuck,
        "closed": [],
        "skipped": [],
        "log_path": None,
    }
    if not apply:
        return result

    path = Path(log_path) if log_path is not None else default_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    result["log_path"] = str(path)

    for item in stuck:
        changed = store.execute(
            "UPDATE shorts SET status='failed', error_detail=?, updated_at=? "
            "WHERE id=? AND status=? "
            "AND COALESCE(updated_at, created_at) IS ?",
            (
                item["reason"],
                now_ts,
                item["id"],
                item["status"],
                item["last_touch"],
            ),
        )
        if changed <= 0:
            result["skipped"].append(item)
            continue
        rec = {
            "ts": now_ts,
            "short_id": item["id"],
            "from_status": item["status"],
            "to_status": "failed",
            "age_sec": round(item["age_sec"], 3),
            "reason": item["reason"],
        }
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        result["closed"].append(rec)
    return result


def start_watchdog_scheduler(
    store: Any, interval_sec: int | None = None
) -> threading.Thread | None:
    """Quét short treo định kỳ trong app (không cần cron).

    Gate `SHORT_WATCHDOG_ENABLED` (mặc định bật; '0'/'false' để tắt) — cùng quy
    ước với các scheduler khác trong repo. Mặc định quét mỗi 30 phút: đủ nhanh
    để owner thấy short chết trong ngày, đủ thưa để không đánh thức DB vô ích.

    Chạy `apply=True` (đóng thật) chứ không chỉ log: watchdog chỉ có giá trị khi
    nó dọn được rác trạng thái. An toàn nằm ở TTL, không nằm ở chế độ dry-run —
    và mọi lần đóng đều để lại `error_detail` + 1 dòng JSONL.
    """
    gate = os.environ.get("SHORT_WATCHDOG_ENABLED", "1").strip().lower()
    if gate in {"0", "false", "no", "off"}:
        logger.info("short watchdog disabled (SHORT_WATCHDOG_ENABLED=%s)", gate)
        return None
    try:
        period = int(os.environ.get("SHORT_WATCHDOG_INTERVAL_SEC") or (interval_sec or 1800))
    except (TypeError, ValueError):
        period = interval_sec or 1800
    period = max(60, period)

    def _loop() -> None:
        # Chờ 1 nhịp trước lần quét đầu: lúc startup DB còn bận migrate/index.
        time.sleep(min(period, 120))
        while True:
            try:
                res = close_stuck(store, apply=True)
                if res["closed"] or res["skipped"]:
                    logger.info(
                        "short watchdog: closed=%s skipped=%s",
                        len(res["closed"]), len(res["skipped"]),
                    )
            except Exception:  # noqa: BLE001 — một lần quét lỗi không được giết loop
                logger.warning("short watchdog sweep failed", exc_info=True)
            time.sleep(period)

    th = threading.Thread(target=_loop, name="short-watchdog", daemon=True)
    th.start()
    return th
