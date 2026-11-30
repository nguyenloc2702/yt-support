"""Auto-assembly: a finished job assembles itself after a 15-minute grace window.

Owner rule (Vietnamese): "tự động ráp sau 15 phút nếu đã đổi trạng thái sang
done" — the clock starts when the job **first becomes ready**, not when the last
shot was uploaded. Without this, finished jobs sit in `todo` forever waiting for
someone to press Confirm & Assemble.

Lifecycle of `items.auto_assemble_after` / `items.auto_assemble_state`:

  NULL / NULL                 -> not ready yet (nothing scheduled)
  now+900 / 'waiting'         -> ready; owner has 15 minutes to intervene
  now+900 / 'waiting' (due)   -> assemble now
  kept   / 'done'             -> assembled; never fires again for this job
  NULL   / 'blocked:<reason>' -> lost readiness; deadline revoked
  NULL   / 'failed:<code>'    -> assembly broke; never retried automatically

`failed:*` is treated as terminal for this scheduler: a broken job (missing
thumbnail, ffmpeg error) must not be re-queued every 5 minutes for the rest of
the day. `blocked:*` is *not* terminal — a blocked job may become ready again
and get a fresh window.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any

from .config import data_dir
from .service_assembler import (
    AssembleBusyError,
    AssembleLayerError,
    ShortfallWarningError,
    ThumbnailMissingError,
)
from .service_board import BoardError
from .service_flags import freeze_state

logger = logging.getLogger("video_system.auto_assemble")

DEFAULT_DELAY_SEC = 900
MAX_PER_RUN = 2  # ráp tối đa 2 job mỗi lượt: ráp là ffmpeg nặng, 21 job
# cùng lúc sẽ đè CPU/đĩa và làm hỏng chính nó

ELIGIBLE_STATUSES = ("todo", "ready", "assembling")


class AutoAssembleError(Exception):
    def __init__(self, status_code: int, message: str, code: str) -> None:
        self.status_code = status_code
        self.message = message
        self.code = code
        super().__init__(message)


def _error_code(exc: Exception) -> str:
    if isinstance(exc, AssembleLayerError):
        return "assemble_layer"
    if isinstance(exc, ThumbnailMissingError):
        return "thumbnail_missing"
    if isinstance(exc, ShortfallWarningError):
        return "shortfall"
    return type(exc).__name__


def _not_ready_reason(progress: dict[str, Any], board, item_id: str) -> str | None:
    """Return a short reason when the job is not ready, else None.

    Order matters: no clips is the root cause of a shortfall, so report it
    first; a thumbnail can only be judged once there is enough footage.
    """
    if int(progress.get("uploaded_count") or 0) <= 0:
        return "no_videos"
    if not progress.get("is_duration_sufficient") or not progress.get("ready_to_assemble"):
        return "shortfall"
    if not progress.get("has_thumbnail"):
        return "no_thumbnail"
    try:
        board.check_assemble_gate(item_id)
    except BoardError as exc:
        return f"gate:{exc.code}"
    return None


def _mark_failed(store, item_id: str, code: str, now_ts: float) -> None:
    store.execute(
        "UPDATE items SET auto_assemble_after=NULL, auto_assemble_state=?, "
        "updated_at=? WHERE id=?",
        (f"failed:{code}", now_ts, item_id),
    )


def _assemble_one(store, assembler, item_id: str, now_ts: float, actor: str,
                  result: dict[str, Any]) -> None:
    try:
        assembler.confirm_and_assemble(item_id, actor=actor)
    except AssembleBusyError:
        # Another pass is running ffmpeg for this job — try again next scan.
        # Keep the deadline and the 'waiting' state untouched.
        result["failed"].append({"item_id": item_id, "error": "busy"})
        return
    except (AssembleLayerError, ThumbnailMissingError, ShortfallWarningError) as exc:
        code = _error_code(exc)
        _mark_failed(store, item_id, code, now_ts)
        result["failed"].append({"item_id": item_id, "error": code})
        return
    except Exception as exc:  # noqa: BLE001 — one broken job must not stop the scan
        code = _error_code(exc)
        _mark_failed(store, item_id, code, now_ts)
        result["failed"].append({"item_id": item_id, "error": code})
        return

    # Do not trust a silent return: the assembler must have produced the file.
    final_path = data_dir() / "objects" / item_id / "exports" / "final_en.mp4"
    if not final_path.exists():
        _mark_failed(store, item_id, "no_output", now_ts)
        result["failed"].append({"item_id": item_id, "error": "no_output"})
        return

    # Leave auto_assemble_after set: the deadline is what prevents a re-fire.
    store.execute(
        "UPDATE items SET auto_assemble_state='done', updated_at=? WHERE id=?",
        (now_ts, item_id),
    )
    result["assembled"].append(item_id)


def scan(
    store,
    assembler,
    board,
    *,
    now_ts: float | None = None,
    delay_sec: int | None = None,
    dry_run: bool = False,
    actor: str = "auto-assemble",
) -> dict:
    """One sweep: schedule newly-ready jobs, assemble jobs whose window elapsed."""
    now_ts = time.time() if now_ts is None else float(now_ts)
    delay = DEFAULT_DELAY_SEC if delay_sec is None else max(0, int(delay_sec))
    result: dict[str, Any] = {
        "checked": 0,
        "scheduled": [],
        "assembled": [],
        "failed": [],
        "skipped": None,
        "delay_sec": delay,
    }

    if freeze_state(store).get("frozen"):
        result["skipped"] = "frozen"
        return result

    todos = assembler.todos
    rows = store.query(
        "SELECT * FROM items WHERE status IN ('todo','ready','assembling') "
        "AND (auto_assemble_state IS NULL "
        "     OR (auto_assemble_state != 'done' "
        "         AND auto_assemble_state NOT LIKE 'failed:%')) "
        "ORDER BY created_at ASC, id ASC"
    )

    attempts = 0
    for row in rows:
        result["checked"] += 1
        item_id = row["id"]
        videos = todos.list_videos(item_id)
        progress = todos.compute_video_progress(row, videos)
        reason = _not_ready_reason(progress, board, item_id)
        after = row.get("auto_assemble_after")

        if reason is not None:
            # Lost readiness: revoke a stale deadline so it cannot fire later.
            if after is not None and not dry_run:
                store.execute(
                    "UPDATE items SET auto_assemble_after=NULL, "
                    "auto_assemble_state=?, updated_at=? WHERE id=?",
                    (f"blocked:{reason}", now_ts, item_id),
                )
            continue

        if after is None:
            # First time ready: open the grace window, do NOT assemble yet.
            if not dry_run:
                store.execute(
                    "UPDATE items SET auto_assemble_after=?, "
                    "auto_assemble_state='waiting', updated_at=? WHERE id=?",
                    (now_ts + delay, now_ts, item_id),
                )
            result["scheduled"].append(item_id)
            continue

        if now_ts < float(after):
            continue  # still inside the 15-minute window

        if dry_run:
            continue
        if attempts >= MAX_PER_RUN:
            continue  # heavy ffmpeg: leave the deadline for the next sweep
        if row["status"] == "assembling":
            # Never start a second ffmpeg on a job that is already assembling.
            result["failed"].append({"item_id": item_id, "error": "busy"})
            continue

        attempts += 1
        _assemble_one(store, assembler, item_id, now_ts, actor, result)

    return result


def start_auto_assemble_scheduler(
    store,
    assembler,
    board,
    interval_sec: int | None = None,
):
    """Sweep auto-assembly on a daemon thread (env-gated, like the other schedulers)."""
    gate = os.environ.get("AUTO_ASSEMBLE_ENABLED", "1").strip().lower()
    if gate in {"0", "false", "no", "off"}:
        logger.info("auto-assemble disabled (AUTO_ASSEMBLE_ENABLED=%s)", gate)
        return None
    try:
        period = int(
            os.environ.get("AUTO_ASSEMBLE_INTERVAL_SEC") or (interval_sec or 300)
        )
    except (TypeError, ValueError):
        period = interval_sec or 300
    period = max(60, period)

    def _loop() -> None:
        # Wait one beat before the first sweep: startup is busy migrating/indexing.
        time.sleep(min(period, 120))
        while True:
            try:
                res = scan(store, assembler, board)
                if res["scheduled"] or res["assembled"] or res["failed"]:
                    logger.info(
                        "auto-assemble: checked=%s scheduled=%s assembled=%s failed=%s",
                        res["checked"],
                        len(res["scheduled"]),
                        len(res["assembled"]),
                        len(res["failed"]),
                    )
            except Exception:  # noqa: BLE001 — one bad sweep must not kill the loop
                logger.warning("auto-assemble sweep failed", exc_info=True)
            time.sleep(period)

    th = threading.Thread(target=_loop, name="auto-assemble", daemon=True)
    th.start()
    return th
