"""Global work dispatch — "give me any work, anywhere" for the muse swarm.

`BoardService.next_shot` is per-job and it **claims** the shot it returns (CAS
lease). A dispatcher that fans out over jobs must therefore stop at the first
non-empty result: probing item A, then item B, then picking one would leave A's
shot locked for a whole lease (20 min) with nobody working it. Every rule here
exists to preserve that property.

Candidates are ordered oldest-`updated_at` first so work spreads across jobs
instead of 50 muses piling onto one. Ordering is deterministic — no random
jitter, so tests and incident forensics stay reproducible.
"""
from __future__ import annotations

from .service_board import BoardError

# A muse call must never turn into a 200-query scan across every job.
MAX_PROBE = 25

# Item statuses that can still carry work. Everything else (deleted, completed,
# exported, paused, failed, draft, ...) is deliberately absent.
_ELIGIBLE_STATUSES: tuple[str, ...] = (
    "todo",
    "awaiting_review",
    "generating",
    "ready",
)


class WorkDispatchError(Exception):
    def __init__(self, status_code: int, message: str, code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def _candidate_item_ids(store, item_ids: list[str] | None) -> list[str]:
    """Eligible jobs, oldest first. `item_ids` narrows; unknown ids are ignored.

    Chỉ job đã BẬT sản xuất mới được phát việc, và chỉ job đứng đầu hàng đợi
    FIFO. Không có điều kiện này thì 54 muse chia nhau 21 job và không job nào
    xong; owner bật job nào thì muse mới ùa vào job đó.
    """
    from . import service_production_queue as queue

    active = queue.active_item(store)
    if active is None:
        return []
    # Job đang chạy đã xong thì đóng lại và mở job kế tiếp.
    if queue.finish_if_done(store, active):
        active = queue.active_item(store)
        if active is None:
            return []

    placeholders = ",".join("?" for _ in _ELIGIBLE_STATUSES)
    sql = f"SELECT id FROM items WHERE status IN ({placeholders}) AND id = ?"
    params: list = list(_ELIGIBLE_STATUSES) + [active]
    if item_ids is not None:
        wanted = list(dict.fromkeys(i for i in item_ids if i))
        if not wanted:
            return []
        sql += " AND id IN (" + ",".join("?" for _ in wanted) + ")"
        params.extend(wanted)
    sql += " ORDER BY updated_at ASC, id ASC"
    return [row["id"] for row in store.query(sql, tuple(params))]


def next_work(
    store,
    board,
    caller: str,
    privileged: bool = False,
    *,
    item_ids: list[str] | None = None,
) -> dict:
    """Return the first unit of work found anywhere, already claimed.

    Stops at the first item that yields a shot (or at `system_frozen`), so at
    most one claim is ever created per call. Returns `reason="no_work"` when no
    probed job has anything to hand out.
    """
    candidates = _candidate_item_ids(store, item_ids)[:MAX_PROBE]
    probed = 0
    cooldown_info: dict | None = None
    for item_id in candidates:
        probed += 1
        try:
            result = board.next_shot(item_id, caller, privileged=privileged)
        except (KeyError, BoardError):
            # Job vanished / became unreadable mid-loop — skip it, don't abort.
            # Programming errors (TypeError, AttributeError, ...) still escape.
            continue
        reason = result.get("reason") or "no_work"
        if result.get("shot") is not None:
            return {
                "shot": result["shot"],
                "reason": reason,
                "item_id": item_id,
                "claim_lease_until": result.get("claim_lease_until"),
                "candidates": probed,
            }
        if reason == "system_frozen":
            # Freeze is global: no point probing the other 20+ jobs.
            return {
                "shot": None,
                "reason": "system_frozen",
                "item_id": None,
                "claim_lease_until": None,
                "candidates": probed,
            }
        if result.get("clip_gen_cooldown") and cooldown_info is None:
            cooldown_info = {
                "clip_gen_cooldown": result["clip_gen_cooldown"],
                "retry_after_sec": result.get("retry_after_sec") or 300,
            }
        # "no_work" / "no_review_work" — keep looking.
    out = {
        "shot": None,
        "reason": "no_work",
        "item_id": None,
        "claim_lease_until": None,
        "candidates": probed,
    }
    if cooldown_info:
        out.update(cooldown_info)
    return out
