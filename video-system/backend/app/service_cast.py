"""Cast lock + character sheet approval gate.

Two separate decisions, deliberately not merged:

1. The CAST (which characters exist, their role and brief) is the owner's
   call. `set_cast` writes it, `lock_cast` freezes it. No agent votes on the
   list itself.
2. The SHEET IMAGE is what two distinct muses approve. A sheet stays `draft`
   until an image is uploaded (that opens `pending_review`); two approves
   close it, one reject kills the round and forces a redraw.

Without both, 50+ agents each invent a slightly different face for the same
person and every shot drifts. A shot may only use an `approved` sheet as its
generation reference.

State lives in two tables:
- `item_cast`      one row per job: locked_at / locked_by. Presence of a
  non-NULL `locked_at` is the lock.
- `character_sheets` one row per drawn VERSION. `version` bumps on every new
  image; `sheet_round` is the review round (a reject bumps it); `status` is
  per-row (draft | pending_review | approved | rejected).
- `character_reviews` one vote per (character, sheet, reviewer); bound to the
  exact `sheet_hash` the reviewer saw.
"""
from __future__ import annotations

import hashlib

from typing import Any

from . import new_id
from .store import Store, now

CAST_ROLES = ("main", "supporting", "crowd")
CHARACTER_CODES = frozenset(
    {
        "IDENTITY_DRIFT",
        "MISSING_SIGNATURE",
        "COSTUME_WRONG",
        "STYLE_DRIFT",
        "EXTRA_SUBJECT",
        "TEXT_LEAK",
        "CROP_WRONG",
    }
)
APPROVALS_NEEDED = 2
MIN_REASON = 40

_DRAFT = "draft"
_PENDING = "pending_review"
_APPROVED = "approved"
_REJECTED = "rejected"

_LATEST_SQL = (
    "SELECT * FROM character_sheets WHERE item_id=? AND name=? "
    "ORDER BY version DESC LIMIT 1"
)

_APPROVAL_SQL = (
    "SELECT COUNT(DISTINCT reviewer) AS c FROM character_reviews "
    "WHERE item_id=? AND character_name=? AND sheet_id=? "
    "AND verdict='approve' AND stale=0"
)

_INSERT_REVIEW_SQL = (
    "INSERT INTO character_reviews "
    "(id,item_id,character_name,sheet_id,sheet_hash,reviewer,verdict,"
    "defect_code,reason,stale,created_at) "
    "VALUES (?,?,?,?,?,?,?,?,?,?,?)"
)


class CastError(Exception):
    def __init__(self, status_code: int, message: str, code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _sheet_hash(item_id: str, name: str, version: int, ref: str) -> str:
    """Deterministic hash binding a review to the exact image it saw.

    Derived from (item, character, version, reference asset) so it changes
    whenever any of those change — a re-upload can never inherit old votes.
    """
    raw = f"{item_id}:{name}:v{version}:{ref}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _latest_by_name(rows: list[dict]) -> dict[str, dict]:
    """First row per name from a (name ASC, version DESC) ordered list."""
    out: dict[str, dict] = {}
    for row in rows:
        name = row.get("name")
        if name and name not in out:
            out[name] = row
    return out


def _approvals_conn(conn: Any, item_id: str, name: str, sheet_id: str) -> int:
    row = conn.execute(_APPROVAL_SQL, (item_id, name, sheet_id)).fetchone()
    return int(row[0] or 0) if row else 0


def _approvals(store: Store, item_id: str, name: str, sheet_id: str) -> int:
    row = store.query_one(_APPROVAL_SQL, (item_id, name, sheet_id))
    return int((row or {}).get("c") or 0)


def _sheet_public(row: dict, approvals: int = 0) -> dict[str, Any]:
    return {
        "id": row["id"],
        "item_id": row["item_id"],
        "name": row["name"],
        "role": row.get("role"),
        "brief": row.get("brief"),
        "version": int(row.get("version") or 1),
        "sheet_round": int(row.get("sheet_round") or 1),
        "reject_count": int(row.get("reject_count") or 0),
        "status": row.get("status") or _DRAFT,
        "hash": row.get("hash"),
        "reference_asset_id": row.get("reference_asset_id"),
        "drawn_by": row.get("drawn_by"),
        "approved_by": row.get("approved_by"),
        "approved_at": row.get("approved_at"),
        "approvals": approvals,
    }


def _review_public(row: dict) -> dict[str, Any]:
    return {
        "id": row["id"],
        "item_id": row["item_id"],
        "character_name": row["character_name"],
        "sheet_id": row["sheet_id"],
        "sheet_hash": row["sheet_hash"],
        "reviewer": row["reviewer"],
        "verdict": row["verdict"],
        "defect_code": row.get("defect_code"),
        "reason": row.get("reason"),
        "stale": bool(row.get("stale")),
        "created_at": row["created_at"],
    }


def _reject_payload(body: dict) -> tuple[str, str]:
    """Validate the mandatory-detail reject body. Returns (defect_code, reason).

    Raises before any write so a bad reject can never leave a half-written
    round (no `stale=1`, no round bump, no reject_count bump).
    """
    raw_code = body.get("defect_code")
    code = raw_code.strip().upper() if isinstance(raw_code, str) else ""
    if code not in CHARACTER_CODES:
        raise CastError(
            422,
            f"Unknown character defect_code: {code or '(missing)'}. "
            f"Use one of {sorted(CHARACTER_CODES)}.",
            "invalid_defect_code",
        )

    reason = _text(body.get("reason"))
    if len(reason) < MIN_REASON:
        raise CastError(
            422,
            "A character reject needs defect_code + reason; reason too short "
            f"(>={MIN_REASON} chars, got {len(reason)}).",
            "reject_detail_required",
        )
    return code, reason


def is_locked(store: Store, item_id: str) -> bool:
    row = store.query_one(
        "SELECT locked_at FROM item_cast WHERE item_id=?", (item_id,)
    )
    return bool(row and row.get("locked_at") is not None)


def cast_state(store: Store, item_id: str) -> dict:
    """Owner-facing snapshot of the cast list (names, roles, briefs)."""
    lock = store.query_one(
        "SELECT * FROM item_cast WHERE item_id=?", (item_id,)
    ) or {}
    rows = store.query(
        "SELECT * FROM character_sheets WHERE item_id=? "
        "ORDER BY name ASC, version DESC",
        (item_id,),
    )
    latest = _latest_by_name(rows)
    characters = [
        {
            "name": name,
            "role": row.get("role"),
            "brief": row.get("brief"),
        }
        for name, row in sorted(latest.items())
    ]
    return {
        "locked": lock.get("locked_at") is not None,
        "locked_at": lock.get("locked_at"),
        "locked_by": lock.get("locked_by"),
        "characters": characters,
    }


def set_cast(store: Store, item_id: str, characters: list[dict], actor: str) -> dict:
    """Owner writes the cast list. Only allowed BEFORE the lock.

    A long video with two "main" characters has no main character, so more
    than one `main` is rejected outright.
    """
    if is_locked(store, item_id):
        raise CastError(
            409,
            "Cast is locked; unlock/redraw a new item instead of rewriting the list.",
            "cast_locked",
        )

    parsed: list[dict[str, Any]] = []
    seen: set[str] = set()
    main_count = 0
    for raw in characters or []:
        if not isinstance(raw, dict):
            raise CastError(
                422, "Each character must be an object.", "invalid_character"
            )
        name = _text(raw.get("name"))
        if not name:
            raise CastError(422, "Character name is required.", "invalid_name")
        if name in seen:
            raise CastError(
                422, f"Duplicate character name: {name}.", "duplicate_character"
            )
        seen.add(name)

        role = _text(raw.get("role")).lower() or "supporting"
        if role not in CAST_ROLES:
            raise CastError(
                422,
                f"Unknown role: {role}. Use one of {list(CAST_ROLES)}.",
                "invalid_role",
            )
        if role == "main":
            main_count += 1

        brief = raw.get("brief")
        parsed.append(
            {"name": name, "role": role, "brief": brief if isinstance(brief, str) else None}
        )

    if main_count > 1:
        raise CastError(
            422,
            f"At most one character may be 'main'; got {main_count}.",
            "multiple_main",
        )

    t = now()
    with store.transaction() as conn:
        locked = conn.execute(
            "SELECT locked_at FROM item_cast WHERE item_id=?", (item_id,)
        ).fetchone()
        if locked is not None and locked[0] is not None:
            raise CastError(
                409, "Cast is locked; the list can no longer change.", "cast_locked"
            )
        # Pre-lock the cast list is the only content; replace it wholesale.
        conn.execute("DELETE FROM character_sheets WHERE item_id=?", (item_id,))
        for ch in parsed:
            conn.execute(
                "INSERT INTO character_sheets "
                "(id,item_id,version,name,role,brief,status,sheet_round,"
                "reject_count,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    new_id("chr"), item_id, 1, ch["name"], ch["role"],
                    ch["brief"], _DRAFT, 1, 0, t,
                ),
            )
    return cast_state(store, item_id)


def lock_cast(store: Store, item_id: str, actor: str) -> dict:
    """Freeze the cast. Idempotent: locking twice is a no-op, not an error."""
    if is_locked(store, item_id):
        return cast_state(store, item_id)

    rows = store.query(
        "SELECT * FROM character_sheets WHERE item_id=? "
        "ORDER BY name ASC, version DESC",
        (item_id,),
    )
    latest = _latest_by_name(rows)
    if not latest:
        raise CastError(
            422, "Cannot lock an empty cast; add characters first.", "cast_empty"
        )
    if not any((row.get("role") or "") == "main" for row in latest.values()):
        raise CastError(
            422,
            "A cast needs exactly one 'main' character before it can be locked.",
            "no_main_character",
        )

    t = now()
    with store.transaction() as conn:
        existing = conn.execute(
            "SELECT locked_at FROM item_cast WHERE item_id=?", (item_id,)
        ).fetchone()
        if existing is not None and existing[0] is not None:
            return cast_state(store, item_id)
        conn.execute(
            "INSERT OR REPLACE INTO item_cast (item_id, locked_at, locked_by) "
            "VALUES (?,?,?)",
            (item_id, t, _text(actor) or None),
        )
    return cast_state(store, item_id)


def upsert_sheet(
    store: Store,
    item_id: str,
    name: str,
    *,
    role: str | None = None,
    brief: str | None = None,
    reference_asset_id: str | None = None,
    drawn_by: str | None = None,
) -> dict:
    """Upload (or update) a character's sheet. Locked cast only.

    Uploading a reference opens `pending_review`, records the drawer, and —
    when the previous round was rejected — starts the next round by creating a
    new version. A new image clears any claim and any stale approval.
    """
    if not is_locked(store, item_id):
        raise CastError(
            409,
            "Cast must be locked before sheets can be drawn/uploaded.",
            "cast_not_locked",
        )

    nm = _text(name)
    if not nm:
        raise CastError(422, "Character name is required.", "invalid_name")

    role_v = _text(role).lower() if isinstance(role, str) else None
    if role_v and role_v not in CAST_ROLES:
        raise CastError(
            422,
            f"Unknown role: {role_v}. Use one of {list(CAST_ROLES)}.",
            "invalid_role",
        )

    latest = store.query_one(_LATEST_SQL, (item_id, nm))
    if not latest:
        raise CastError(
            404,
            f"Character '{nm}' is not in the locked cast of {item_id}.",
            "unknown_character",
        )

    ref = _text(reference_asset_id)
    brief_v = brief if isinstance(brief, str) else None
    drawer = _text(drawn_by) or None
    t = now()

    with store.transaction() as conn:
        row = conn.execute(_LATEST_SQL, (item_id, nm)).fetchone()
        if row is None:
            raise CastError(
                404, f"Character '{nm}' is not in the cast.", "unknown_character"
            )
        cur = dict(row)
        new_role = role_v or cur.get("role") or "supporting"
        new_brief = brief_v if brief_v is not None else cur.get("brief")

        if not ref:
            conn.execute(
                "UPDATE character_sheets SET role=?, brief=? WHERE id=?",
                (new_role, new_brief, cur["id"]),
            )
            sheet_id = cur["id"]
        elif cur.get("status") == _DRAFT and not _text(cur.get("reference_asset_id")):
            # First image fills the placeholder created by set_cast.
            version = int(cur.get("version") or 1)
            sheet_id = cur["id"]
            h = _sheet_hash(item_id, nm, version, ref)
            conn.execute(
                "UPDATE character_sheets SET role=?, brief=?, reference_asset_id=?, "
                "hash=?, status=?, drawn_by=?, approved_by=NULL, approved_at=NULL, "
                "claimed_by=NULL, claim_lease_until=NULL WHERE id=?",
                (new_role, new_brief, ref, h, _PENDING, drawer, sheet_id),
            )
        else:
            # A new image is a new version; it inherits the round/reject count
            # (a reject already bumped the round) and reopens review.
            version = int(cur.get("version") or 1) + 1
            sheet_id = new_id("chr")
            h = _sheet_hash(item_id, nm, version, ref)
            conn.execute(
                "INSERT INTO character_sheets "
                "(id,item_id,version,name,role,brief,reference_asset_id,hash,"
                "status,sheet_round,reject_count,drawn_by,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    sheet_id, item_id, version, nm, new_role, new_brief, ref, h,
                    _PENDING, int(cur.get("sheet_round") or 1),
                    int(cur.get("reject_count") or 0), drawer, t,
                ),
            )

    sheet = store.query_one("SELECT * FROM character_sheets WHERE id=?", (sheet_id,))
    return _sheet_public(sheet, _approvals(store, item_id, nm, sheet_id))


def submit_review(
    store: Store, item_id: str, name: str, reviewer: str, body: dict
) -> dict:
    """Record one character-sheet vote and recompute the sheet's gate.

    Atomic: every state check + write runs in one `store.transaction()`
    (BEGIN IMMEDIATE), and the reject body is validated BEFORE the transaction
    opens — so a short/invalid reject can never leave `stale=1` written
    without the matching round bump.
    """
    if not is_locked(store, item_id):
        raise CastError(
            409, "Cast must be locked before its sheets can be reviewed.",
            "cast_not_locked",
        )

    who = _text(reviewer)
    if not who:
        raise CastError(422, "reviewer is required.", "invalid_reviewer")

    nm = _text(name)
    verdict = _text(body.get("verdict")).lower()
    if verdict not in ("approve", "reject"):
        raise CastError(
            422, "verdict must be 'approve' or 'reject'.", "invalid_verdict"
        )

    defect_code: str | None = None
    reason: str | None = None
    if verdict == "reject":
        defect_code, reason = _reject_payload(body)

    latest = store.query_one(_LATEST_SQL, (item_id, nm))
    if not latest:
        raise CastError(
            404,
            f"Character '{nm}' is not in the cast of {item_id}.",
            "unknown_character",
        )
    if _text(latest.get("drawn_by")) == who:
        raise CastError(
            403, "The drawer cannot review their own character sheet.", "self_review"
        )

    review_id = new_id("crv")
    t = now()

    with store.transaction() as conn:
        row = conn.execute(_LATEST_SQL, (item_id, nm)).fetchone()
        if row is None:
            raise CastError(
                404, f"Character '{nm}' is not in the cast.", "unknown_character"
            )
        cur = dict(row)
        sheet_id = cur["id"]
        status = cur.get("status") or _DRAFT
        sheet_hash = _text(cur.get("hash"))

        if _text(cur.get("drawn_by")) == who:
            raise CastError(
                403, "The drawer cannot review their own character sheet.",
                "self_review",
            )
        if status in (_APPROVED, _REJECTED):
            raise CastError(
                409,
                f"Character sheet gate for '{nm}' is already closed "
                f"({status}, round {int(cur.get('sheet_round') or 1)}); upload a "
                "new image to reopen it.",
                "gate_closed",
            )
        if status != _PENDING:
            raise CastError(
                409,
                f"Character '{nm}' has no image to review yet; upload a reference "
                "first.",
                "sheet_not_submitted",
            )

        approvals = _approvals_conn(conn, item_id, nm, sheet_id)
        dup = conn.execute(
            "SELECT 1 FROM character_reviews WHERE item_id=? AND character_name=? "
            "AND sheet_id=? AND reviewer=? LIMIT 1",
            (item_id, nm, sheet_id, who),
        ).fetchone()
        if dup:
            raise CastError(
                409,
                f"'{who}' already reviewed sheet v{cur.get('version')} of '{nm}'.",
                "already_reviewed",
            )

        sheet_round = int(cur.get("sheet_round") or 1)
        reject_count = int(cur.get("reject_count") or 0)

        if verdict == "approve":
            conn.execute(
                _INSERT_REVIEW_SQL,
                (
                    review_id, item_id, nm, sheet_id, sheet_hash, who, "approve",
                    None, None, 0, t,
                ),
            )
            approvals += 1
            if approvals >= APPROVALS_NEEDED:
                new_status = _APPROVED
                conn.execute(
                    "UPDATE character_sheets SET status=?, approved_by=?, "
                    "approved_at=? WHERE id=?",
                    (new_status, who, t, sheet_id),
                )
            else:
                new_status = _PENDING
                conn.execute(
                    "UPDATE character_sheets SET status=? WHERE id=?",
                    (new_status, sheet_id),
                )
        else:
            # One reject kills the round: every vote of the dead version goes
            # stale, the round bumps, and the sheet reopens for a redraw.
            conn.execute(
                "UPDATE character_reviews SET stale=1 WHERE item_id=? "
                "AND character_name=? AND sheet_id=? AND stale=0",
                (item_id, nm, sheet_id),
            )
            conn.execute(
                _INSERT_REVIEW_SQL,
                (
                    review_id, item_id, nm, sheet_id, sheet_hash, who, "reject",
                    defect_code, reason, 0, t,
                ),
            )
            sheet_round += 1
            reject_count += 1
            new_status = _REJECTED
            conn.execute(
                "UPDATE character_sheets SET status=?, sheet_round=?, "
                "reject_count=?, approved_by=NULL, approved_at=NULL WHERE id=?",
                (new_status, sheet_round, reject_count, sheet_id),
            )
            approvals = 0

    review = store.query_one(
        "SELECT * FROM character_reviews WHERE id=?", (review_id,)
    )
    sheet = store.query_one("SELECT * FROM character_sheets WHERE id=?", (sheet_id,))
    return {
        "review": _review_public(review),
        "sheet": _sheet_public(sheet, approvals),
        "gate_closed": new_status == _APPROVED,
    }


def approved_sheets(store: Store, item_id: str) -> dict[str, dict]:
    """Only `approved` rows, newest version per name. The reference whitelist."""
    rows = store.query(
        "SELECT * FROM character_sheets WHERE item_id=? AND status=? "
        "ORDER BY name ASC, version DESC",
        (item_id, _APPROVED),
    )
    out: dict[str, dict] = {}
    for row in rows:
        name = row["name"]
        if name in out:
            continue
        out[name] = _sheet_public(
            row, _approvals(store, item_id, name, row["id"])
        )
    return out


def summary(store: Store, item_id: str) -> dict:
    """Read-only snapshot: cast lock + per-character sheet gate."""
    locked = is_locked(store, item_id)
    rows = store.query(
        "SELECT * FROM character_sheets WHERE item_id=? "
        "ORDER BY name ASC, version DESC",
        (item_id,),
    )
    latest = _latest_by_name(rows)
    approved = approved_sheets(store, item_id)

    characters: list[dict[str, Any]] = []
    main_count = 0
    for name in sorted(latest):
        row = latest[name]
        if (row.get("role") or "") == "main":
            main_count += 1
        characters.append(
            {
                "name": name,
                "role": row.get("role"),
                "brief": row.get("brief"),
                "sheet_status": row.get("status") or _DRAFT,
                "sheet_round": int(row.get("sheet_round") or 1),
                "approvals": _approvals(store, item_id, name, row["id"]),
                "rejects": int(row.get("reject_count") or 0),
                "hash": row.get("hash"),
                "reference_asset_id": row.get("reference_asset_id"),
                "drawn_by": row.get("drawn_by"),
            }
        )

    all_approved = bool(latest) and all(name in approved for name in latest)
    return {
        "locked": locked,
        "characters": characters,
        "main_count": main_count,
        "all_approved": all_approved,
    }
