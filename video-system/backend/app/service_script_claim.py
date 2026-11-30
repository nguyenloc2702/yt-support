"""Reservation (lease) primitive for SCRIPT-REVIEW work.

A muse asks the board for "a script to review"; without a reservation two
muses get the same shot, both read it, and the loser eats a 409 from the
gate. This module is only the reservation — it never touches
`script_status` / `script_review_round`; approving/rejecting stays in
`service_script_gate`.

Columns (already migrated on `shots`):
- `script_claimed_by`        TEXT  — who currently holds the shot
- `script_claim_lease_until` REAL  — wall-clock second the hold expires

The CAS pattern mirrors `BoardService._try_review_claim` / `_try_gen_claim`:
one guarded `UPDATE`, return the new lease on success, `None` when another
caller won the race.
"""
from __future__ import annotations

import os

from .store import Store, now

DEFAULT_SCRIPT_LEASE_SEC = 900
MIN_SCRIPT_LEASE_SEC = 60
MAX_SCRIPT_LEASE_SEC = 7200

# Statuses that mean "a muse still has something to judge". NULL is excluded
# on purpose: the board turns NULL into `pending_review` before calling here,
# so a raw NULL reaching this predicate means the gate is off / not our work.
_REVIEWABLE_STATUSES = frozenset({"pending_review", "rejected"})


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def script_lease_sec() -> int:
    """Lease length in seconds: env `SCRIPT_CLAIM_LEASE_SEC`, clamped 60..7200.

    Malformed or empty values fall back to the default rather than raising —
    a bad env var must not take the whole dispatch loop down.
    """
    raw = os.environ.get("SCRIPT_CLAIM_LEASE_SEC")
    if raw is None or not str(raw).strip():
        return DEFAULT_SCRIPT_LEASE_SEC
    try:
        value = int(float(raw))
    except (TypeError, ValueError):
        return DEFAULT_SCRIPT_LEASE_SEC
    return max(MIN_SCRIPT_LEASE_SEC, min(MAX_SCRIPT_LEASE_SEC, value))


def is_script_reviewable(shot: dict) -> bool:
    """Pure predicate: does this shot represent script-review work?

    No DB access. True only when all hold:
    - `script_status` is `pending_review` or `rejected` (NULL means "nobody has
      looked yet" and is the caller's job to normalise, not ours);
    - the shot is not `superseded`;
    - it has text to review: non-empty `narration` OR non-empty `visual_prompt`.
    """
    if _text(shot.get("status")) == "superseded":
        return False
    if _text(shot.get("script_status")) not in _REVIEWABLE_STATUSES:
        return False
    return bool(_text(shot.get("narration"))) or bool(_text(shot.get("visual_prompt")))


def try_claim(
    store: Store,
    shot: dict,
    caller: str,
    *,
    now_ts: float | None = None,
) -> float | None:
    """Atomically reserve the shot for `caller`; return the new lease or None.

    A single CAS `UPDATE` wins only when the lease is free, already expired,
    or already held by `caller` (re-claiming extends the hold, so a long
    review never loses the shot mid-way). Returns `now + script_lease_sec()`
    on success, `None` when someone else holds a live lease.
    """
    t = now() if now_ts is None else float(now_ts)
    lease_until = t + script_lease_sec()
    claimed = store.cas_update(
        "UPDATE shots SET script_claimed_by=?, script_claim_lease_until=? "
        "WHERE id=? AND status != 'superseded' "
        "AND (script_claim_lease_until IS NULL OR script_claim_lease_until < ? "
        "OR script_claimed_by = ?)",
        (caller, lease_until, shot["id"], t, caller),
    )
    return lease_until if claimed else None


def release(store: Store, shot_id: str, caller: str) -> bool:
    """Drop the reservation, but only if `caller` is the current holder.

    Returns True if a row was cleared, False if the caller held nothing (or
    someone else does) — a muse must never release another muse's claim.
    """
    released = store.cas_update(
        "UPDATE shots SET script_claimed_by=NULL, script_claim_lease_until=NULL "
        "WHERE id=? AND script_claimed_by=?",
        (shot_id, caller),
    )
    return bool(released)
