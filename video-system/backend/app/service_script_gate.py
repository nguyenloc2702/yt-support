"""Script approval gate — 2 distinct approves before a shot may be generated.

Tach khoi `service_board` (phieu duyet VIDEO) vi hai cong co luat khac nhau:
phieu script reject bat buoc `defect_code` + `reason` + `suggestion` (moi thu
>= 40 ky tu), con phieu video reject bat buoc `defect_codes` + `regen_brief`.

Trang thai nam tren `shots`:
- `script_status`  NULL | pending_review | approved | rejected
- `script_review_round` vong duyet hien tai (reject bump +1). KHONG dung
  `shots.script_version` — do la phien ban kich ban cua job va nam trong UNIQUE.
- `script_reject_count` dem luy ke so lan bi tra

Cong la THEO ITEM: `items.script_gate_enabled = 0` thi moi shot duoc coi la
`approved` (7725 shot cu + job dang chay khong bi chan).
"""
from __future__ import annotations

from typing import Any

from . import new_id
from .store import Store, now

SCRIPT_CODES = frozenset({"TEXT_MISMATCH", "AUDIO_MISMATCH", "MISSING_BEAT"})
IMAGE_CODES = frozenset({"STYLE", "HAND", "TEXT_LEAK"})
APPROVALS_NEEDED = 2
MIN_REASON = 40
MIN_SUGGESTION = 40

_KNOWN_STATUSES = ("pending_review", "approved", "rejected")

_APPROVAL_SQL = (
    "SELECT COUNT(DISTINCT reviewer) AS c FROM shot_script_reviews "
    "WHERE item_id=? AND shot_index=? AND script_round=? "
    "AND verdict='approve' AND stale=0"
)

_SHOT_SQL = (
    "SELECT * FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'"
)

_INSERT_REVIEW_SQL = (
    "INSERT INTO shot_script_reviews "
    "(id,item_id,shot_id,shot_index,script_round,reviewer,verdict,"
    "defect_code,reason,suggestion,score,stale,created_at) "
    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
)


class ScriptGateError(Exception):
    def __init__(self, status_code: int, message: str, code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def effective_status(shot: dict, gate_enabled: bool) -> str:
    """'approved' | 'pending_review' | 'rejected'. NULL + gate off => 'approved'.

    Gate off nghia la cong khong ap dung: moi shot duoc coi la da duyet, ke ca
    shot con giu `script_status='rejected'` tu mot lan bat cong truoc do.
    """
    if not gate_enabled:
        return "approved"
    raw = shot.get("script_status")
    if raw in _KNOWN_STATUSES:
        return str(raw)
    return "pending_review"


def _version(shot: dict) -> int:
    return int(shot.get("script_review_round") or 1)


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _gate_closed(
    shot: dict, gate_enabled: bool, approvals: int, required: int = APPROVALS_NEEDED
) -> bool:
    return (
        effective_status(shot, gate_enabled) == "approved"
        or approvals >= max(1, int(required or APPROVALS_NEEDED))
    )


def _approvals(store: Store, item_id: str, shot_index: int, version: int) -> int:
    row = store.query_one(_APPROVAL_SQL, (item_id, shot_index, version))
    return int((row or {}).get("c") or 0)


def _approvals_conn(conn: Any, item_id: str, shot_index: int, version: int) -> int:
    row = conn.execute(_APPROVAL_SQL, (item_id, shot_index, version)).fetchone()
    return int(row[0] or 0) if row else 0


def _reject_payload(body: dict) -> tuple[str, str, str]:
    """Validate the mandatory-detail reject body. Returns (code, reason, suggestion).

    Raises before any write: image-level codes are a wrong-gate signal (fix the
    clip on the video board, do not re-approve the script).
    """
    raw_code = body.get("defect_code")
    code = raw_code.strip().upper() if isinstance(raw_code, str) else ""
    if code in IMAGE_CODES:
        raise ScriptGateError(
            422,
            f"{code} is an image-level defect: regenerate the clip and use the "
            "video board (POST /api/v1/todos/{item_id}/shots/{shot_index}/reviews). "
            f"The script gate only accepts {sorted(SCRIPT_CODES)}.",
            "wrong_gate",
        )
    if code not in SCRIPT_CODES:
        raise ScriptGateError(
            422,
            f"Unknown script defect_code: {code or '(missing)'}. "
            f"Use one of {sorted(SCRIPT_CODES)}.",
            "invalid_defect_code",
        )

    reason = _text(body.get("reason"))
    suggestion = _text(body.get("suggestion"))
    short: list[str] = []
    if len(reason) < MIN_REASON:
        short.append(f"reason (>={MIN_REASON} chars, got {len(reason)})")
    if len(suggestion) < MIN_SUGGESTION:
        short.append(f"suggestion (>={MIN_SUGGESTION} chars, got {len(suggestion)})")
    if short:
        raise ScriptGateError(
            422,
            "A reject needs defect_code + reason + suggestion; invalid or too "
            "short: " + ", ".join(short) + ".",
            "reject_detail_required",
        )
    return code, reason, suggestion


def _review_public(row: dict) -> dict[str, Any]:
    return {
        "id": row["id"],
        "item_id": row["item_id"],
        "shot_index": row["shot_index"],
        "script_round": int(row["script_round"]),
        "reviewer": row["reviewer"],
        "verdict": row["verdict"],
        "defect_code": row.get("defect_code"),
        "reason": row.get("reason"),
        "suggestion": row.get("suggestion"),
        "score": row.get("score"),
        "stale": bool(row.get("stale")),
        "created_at": row["created_at"],
    }


def _review_brief(row: dict) -> dict[str, Any]:
    return {
        "reviewer": row["reviewer"],
        "verdict": row["verdict"],
        "defect_code": row.get("defect_code"),
        "reason": row.get("reason"),
        "suggestion": row.get("suggestion"),
        "score": row.get("score"),
        "created_at": row["created_at"],
    }


def _shot_public(
    shot_index: int, status: str, version: int, approvals: int, reject_count: int,
    required: int = APPROVALS_NEEDED,
) -> dict[str, Any]:
    return {
        "index_num": shot_index,
        "script_status": status,
        "script_round": version,
        "approvals": approvals,
        "approvals_required": required,
        "reject_count": reject_count,
    }


def _require_shot(store: Store, item_id: str, shot_index: int) -> dict:
    shot = store.query_one(_SHOT_SQL, (item_id, shot_index))
    if not shot:
        raise ScriptGateError(
            404, f"Shot {shot_index} not found in item {item_id}.", "shot_not_found"
        )
    return shot


def submit_script_review(
    store: Store,
    item_id: str,
    shot_index: int,
    reviewer: str,
    body: dict,
    gate_enabled: bool,
) -> dict:
    """Write one script review and recompute the gate state for that shot.

    Atomic: all state checks + writes run inside one `store.transaction()`
    (BEGIN IMMEDIATE), so the reject path can never leave `stale=1` written
    without the matching `script_review_round` bump.
    """
    shot = _require_shot(store, item_id, shot_index)

    verdict = _text(body.get("verdict")).lower()
    if verdict not in ("approve", "reject"):
        raise ScriptGateError(
            422, "verdict must be 'approve' or 'reject'.", "invalid_verdict"
        )

    defect_code: str | None = None
    reason: str | None = None
    suggestion: str | None = None
    feedback_score: float | None = None
    if verdict == "reject":
        defect_code, reason, suggestion = _reject_payload(body)
    else:
        raw_score = body.get("score")
        if raw_score is not None:
            try:
                feedback_score = float(raw_score)
            except (TypeError, ValueError):
                raise ScriptGateError(422, "score phải là số trong 0..100.", "invalid_score")
            if not (0.0 <= feedback_score <= 100.0):
                raise ScriptGateError(422, "score phải nằm trong 0..100.", "invalid_score")
        suggestion = (
            _text(body.get("suggestion") or body.get("feedback") or body.get("comment"))
            or None
        )

    author = _text(shot.get("script_author"))
    if author and author == _text(reviewer):
        raise ScriptGateError(
            403, "A muse cannot review the script it authored.", "self_review"
        )

    review_id = new_id("ssr")
    t = now()

    with store.transaction() as conn:
        row = conn.execute("SELECT * FROM shots WHERE id=?", (shot["id"],)).fetchone()
        current = dict(row)
        version = _version(current)
        approvals = _approvals_conn(conn, item_id, shot_index, version)
        item_row = conn.execute(
            "SELECT COALESCE(script_approvals_required,2), "
            "COALESCE(script_feedback_required,0) FROM items WHERE id=?",
            (item_id,),
        ).fetchone()
        required = max(1, min(10, int((item_row[0] if item_row else APPROVALS_NEEDED) or APPROVALS_NEEDED)))
        feedback_required = bool(item_row[1]) if item_row else False

        # Cổng KHÔNG áp dụng (item chưa bật) khác với cổng ĐÃ ĐÓNG (đủ 2 duyệt).
        # Gộp hai thứ này vào cùng `gate_closed` làm người gọi tưởng phải xin
        # rework ticket, trong khi việc thật là "job này chưa bật cổng".
        if not gate_enabled:
            raise ScriptGateError(
                409,
                f"Job chưa bật cổng duyệt script nên không nhận phiếu cho shot "
                f"{shot_index}. Bật `script_gate_enabled` cho item trước.",
                "gate_disabled",
            )
        if _gate_closed(current, gate_enabled, approvals, required):
            raise ScriptGateError(
                409,
                f"Script gate is already closed for shot {shot_index} "
                f"(v{version}, {approvals}/{required} approve(s)); later votes are ignored. "
                "Open a rework ticket to reopen it.",
                "gate_closed",
            )
        if verdict == "approve" and feedback_required:
            missing: list[str] = []
            if feedback_score is None:
                missing.append("score (0..100)")
            if not suggestion or len(suggestion) < 20:
                missing.append("suggestion (>=20 ký tự góp ý nội dung)")
            if missing:
                raise ScriptGateError(
                    422,
                    "Job này yêu cầu reviewer chấm điểm + góp ý nội dung khi approve: "
                    "thiếu " + ", ".join(missing) + ".",
                    "feedback_required",
                )

        dup = conn.execute(
            "SELECT 1 FROM shot_script_reviews WHERE item_id=? AND shot_index=? "
            "AND script_round=? AND reviewer=?",
            (item_id, shot_index, version, reviewer),
        ).fetchone()
        if dup:
            raise ScriptGateError(
                409,
                f"'{reviewer}' already reviewed script v{version} of shot {shot_index}.",
                "already_reviewed",
            )

        reject_count = int(current.get("script_reject_count") or 0)

        if verdict == "approve":
            conn.execute(
                _INSERT_REVIEW_SQL,
                (
                    review_id, item_id, shot["id"], shot_index, version,
                    reviewer, "approve", None, None, suggestion, feedback_score, 0, t,
                ),
            )
            approvals += 1
            status = "approved" if approvals >= required else "pending_review"
            conn.execute(
                "UPDATE shots SET script_status=?, updated_at=?, "
                "script_claimed_by=NULL, script_claim_lease_until=NULL WHERE id=?",
                (status, t, shot["id"]),
            )
            new_version = version
        else:
            # 1 reject kills the round: every vote of the dead version goes
            # stale, the version bumps, and the shot reopens for a new script.
            conn.execute(
                "UPDATE shot_script_reviews SET stale=1 "
                "WHERE item_id=? AND shot_index=? AND script_round=? AND stale=0",
                (item_id, shot_index, version),
            )
            conn.execute(
                _INSERT_REVIEW_SQL,
                (
                    review_id, item_id, shot["id"], shot_index, version,
                    reviewer, "reject", defect_code, reason, suggestion, None, 0, t,
                ),
            )
            new_version = version + 1
            reject_count += 1
            conn.execute(
                "UPDATE shots SET script_status='rejected', script_review_round=?, "
                "script_reject_count=?, updated_at=?, "
                "script_claimed_by=NULL, script_claim_lease_until=NULL WHERE id=?",
                (new_version, reject_count, t, shot["id"]),
            )
            status = "rejected"
            approvals = 0

    review = store.query_one("SELECT * FROM shot_script_reviews WHERE id=?", (review_id,))
    return {
        "review": _review_public(review),
        "shot": _shot_public(
            shot_index, status, new_version, approvals, reject_count, required
        ),
        "gate_closed": status == "approved",
        "approvals_required": required,
        "feedback_required": feedback_required,
    }


def script_summary(
    store: Store, item_id: str, shot_index: int, gate_enabled: bool
) -> dict:
    """Read-only snapshot of the gate. No mutation, no staling logic.

    `reviews` is the live audit trail (`stale=0`): approvals of the current
    version plus the reject that opened it. Votes from dead versions are
    stale and therefore hidden; the row shape has no version field on purpose.
    """
    shot = _require_shot(store, item_id, shot_index)
    version = _version(shot)
    approvals = _approvals(store, item_id, shot_index, version)
    item_row = store.query_one(
        "SELECT COALESCE(script_approvals_required,2), "
        "COALESCE(script_feedback_required,0) FROM items WHERE id=?",
        (item_id,),
    ) or {}
    required = max(1, min(10, int(item_row.get("COALESCE(script_approvals_required,2)") or APPROVALS_NEEDED)))
    feedback_required = bool(item_row.get("COALESCE(script_feedback_required,0)"))
    rows = store.query(
        "SELECT * FROM shot_script_reviews "
        "WHERE item_id=? AND shot_index=? AND stale=0 ORDER BY created_at ASC",
        (item_id, shot_index),
    )
    return {
        # `gate_enabled` phải nằm trong response: nếu không, client thấy
        # `gate_closed: true` mà không hiểu là "cổng không áp dụng" hay "đã đủ 2 duyệt".
        "gate_enabled": bool(gate_enabled),
        "script_status": effective_status(shot, gate_enabled),
        "script_round": version,
        "approvals": approvals,
        "approvals_required": required,
        "feedback_required": feedback_required,
        "rejects": int(shot.get("script_reject_count") or 0),
        "gate_closed": _gate_closed(shot, gate_enabled, approvals, required),
        "reviews": [_review_brief(r) for r in rows],
    }
