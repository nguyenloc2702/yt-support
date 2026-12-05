"""Keyframe approval gate — 2 distinct approves before a shot may be animated.

Mot keyframe (anh tinh) duoc ve xong, upload, roi phai qua 2 muse duyet truoc
khi duoc phep tieu tien gen video. Khac phieu SCRIPT: `suggestion` o day la tuy
chon (chi bat buoc >= 40 ky tu NEU co gui), va cong nay LUON BAT cho moi shot
co y dinh gen video — khong co co theo item.

Trang thai nam tren `shots`:
- `keyframe_status`  NULL | pending_review | approved | rejected
- `keyframe_round`   vong duyet hien tai; mot reject bump +1
- `keyframe_reject_count` dem luy ke so lan bi tra
- `keyframe_hash`    hash cua anh dang duoc duyet (declared luc import co the
  da cu so voi anh that — mark_uploaded ghi de bang hash that)

Phieu nam o bang rieng `keyframe_reviews`, khoa theo `keyframe_round` +
`keyframe_hash` (khong phai `video_hash` nhu shot_reviews).
"""
from __future__ import annotations

import os

from typing import Any

from . import new_id
from .store import Store, now

KEYFRAME_CODES = frozenset(
    {"WRONG_SUBJECT", "STYLE", "TEXT_LEAK", "HAND", "COMPOSITION"}
)
# Số phiếu approve để chốt ảnh. Owner chốt 1 (2026-11-30): ảnh rẻ, sai thì vẽ
# lại nhanh; bắt 2 phiếu cho 4788 ảnh là 9576 lượt duyệt, không ai làm nổi.
# Vẫn để env để nâng lại nếu thấy lọt ảnh xấu.
DEFAULT_APPROVALS_NEEDED = 1
MIN_REASON = 40
MIN_SUGGESTION = 40

_KNOWN_STATUSES = ("pending_review", "approved", "rejected")

_APPROVAL_SQL = (
    "SELECT COUNT(DISTINCT reviewer) AS c FROM keyframe_reviews "
    "WHERE item_id=? AND shot_index=? AND keyframe_round=? "
    "AND verdict='approve' AND stale=0"
)

_SHOT_SQL = (
    "SELECT * FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'"
)

_INSERT_REVIEW_SQL = (
    "INSERT INTO keyframe_reviews "
    "(id,item_id,shot_index,keyframe_round,keyframe_hash,reviewer,verdict,"
    "defect_code,reason,stale,created_at) "
    "VALUES (?,?,?,?,?,?,?,?,?,?,?)"
)


class KeyframeGateError(Exception):
    def __init__(self, status_code: int, message: str, code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def approvals_needed() -> int:
    """Số phiếu cần để chốt ảnh. Env `KEYFRAME_APPROVALS_NEEDED`, kẹp 1..3.

    Kẹp vì 0 phiếu = mọi ảnh tự duyệt (cổng vô nghĩa), và >3 thì không ai chờ.
    """
    raw = os.environ.get("KEYFRAME_APPROVALS_NEEDED")
    if raw is None:
        return DEFAULT_APPROVALS_NEEDED
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_APPROVALS_NEEDED
    return min(3, max(1, value))


def effective_status(shot: dict) -> str:
    """'missing' | 'pending_review' | 'approved' | 'rejected'.

    NULL = chua ai upload anh nao. Khac script gate (gate tat ⇒ NULL la
    `approved`), cong keyframe luon bat nen NULL nghia la "chua co gi de gen".
    """
    raw = shot.get("keyframe_status")
    if raw in _KNOWN_STATUSES:
        return str(raw)
    return "missing"


def is_approved(shot: dict) -> bool:
    """True chi khi shot da du 2 duyet — NULL/pending/rejected deu la False."""
    return effective_status(shot) == "approved"


def _round(shot: dict) -> int:
    return int(shot.get("keyframe_round") or 1)


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _approvals(store: Store, item_id: str, shot_index: int, version: int) -> int:
    row = store.query_one(_APPROVAL_SQL, (item_id, shot_index, version))
    return int((row or {}).get("c") or 0)


def _approvals_conn(conn: Any, item_id: str, shot_index: int, version: int) -> int:
    row = conn.execute(_APPROVAL_SQL, (item_id, shot_index, version)).fetchone()
    return int(row[0] or 0) if row else 0


def _reject_payload(body: dict) -> tuple[str, str]:
    """Validate the mandatory-detail reject body. Returns (defect_code, reason).

    Raises before any write, so a bad reject can never leave a half-written
    round (no `stale=1`, no round bump, no reject_count bump).
    """
    raw_code = body.get("defect_code")
    code = raw_code.strip().upper() if isinstance(raw_code, str) else ""
    if code not in KEYFRAME_CODES:
        raise KeyframeGateError(
            422,
            f"Unknown keyframe defect_code: {code or '(missing)'}. "
            f"Use one of {sorted(KEYFRAME_CODES)}.",
            "invalid_defect_code",
        )

    reason = _text(body.get("reason"))
    if len(reason) < MIN_REASON:
        raise KeyframeGateError(
            422,
            "A keyframe reject needs defect_code + reason; reason too short "
            f"(>={MIN_REASON} chars, got {len(reason)}).",
            "reject_detail_required",
        )

    # `suggestion` la tuy chon o cong nay: vang mat thi bo qua, nhung da gui
    # thi phai du dai — mot goi y cut lun khong giup nguoi ve lai.
    raw_suggestion = body.get("suggestion")
    if raw_suggestion is not None and not isinstance(raw_suggestion, str):
        raise KeyframeGateError(
            422, "suggestion must be a string when provided.", "reject_detail_required"
        )
    suggestion = _text(raw_suggestion)
    if suggestion and len(suggestion) < MIN_SUGGESTION:
        raise KeyframeGateError(
            422,
            "suggestion too short when provided "
            f"(>={MIN_SUGGESTION} chars, got {len(suggestion)}).",
            "reject_detail_required",
        )
    return code, reason


def _review_public(row: dict) -> dict[str, Any]:
    return {
        "id": row["id"],
        "item_id": row["item_id"],
        "shot_index": row["shot_index"],
        "keyframe_round": int(row["keyframe_round"]),
        "keyframe_hash": row["keyframe_hash"],
        "reviewer": row["reviewer"],
        "verdict": row["verdict"],
        "defect_code": row.get("defect_code"),
        "reason": row.get("reason"),
        "stale": bool(row.get("stale")),
        "created_at": row["created_at"],
    }


def _review_brief(row: dict) -> dict[str, Any]:
    return {
        "reviewer": row["reviewer"],
        "verdict": row["verdict"],
        "defect_code": row.get("defect_code"),
        "reason": row.get("reason"),
        "keyframe_round": int(row["keyframe_round"]),
        "created_at": row["created_at"],
    }


def _shot_public(
    shot_index: int, status: str, version: int, approvals: int, reject_count: int
) -> dict[str, Any]:
    return {
        "index_num": shot_index,
        "keyframe_status": status,
        "keyframe_round": version,
        "approvals": approvals,
        "reject_count": reject_count,
    }


def _require_shot(store: Store, item_id: str, shot_index: int) -> dict:
    shot = store.query_one(_SHOT_SQL, (item_id, shot_index))
    if not shot:
        raise KeyframeGateError(
            404, f"Shot {shot_index} not found in item {item_id}.", "shot_not_found"
        )
    return shot


def _reject_row_exists(
    conn: Any, item_id: str, shot_index: int, version: int
) -> bool:
    row = conn.execute(
        "SELECT 1 FROM keyframe_reviews WHERE item_id=? AND shot_index=? "
        "AND keyframe_round=? AND verdict='reject' LIMIT 1",
        (item_id, shot_index, version),
    ).fetchone()
    return row is not None


def mark_uploaded(
    store: Store, item_id: str, shot_index: int, keyframe_hash: str
) -> dict:
    """Mot anh moi duoc upload ⇒ mo (lai) vong duyet o trang thai pending_review.

    Round chi tang khi vong truoc da bi REJECT: mot reject da tu bump round luc
    ghi phieu (xem `submit_review`), nen lan upload tra loi reject do chi MO
    vong da bump ay — mot reject + mot upload = dung mot vong. Neu status
    'rejected' ma khong co phieu reject nao o round truoc (du lieu nhap tay),
    round duoc bump tai day de giu dung luat "reject ⇒ round +1".

    Phieu cua vong cu (va phieu cua mot anh KHAC trong cung vong) bi danh dau
    stale: mot phieu duyet chi co nghia voi dung anh no da xem.
    """
    h = _text(keyframe_hash)
    if not h:
        raise KeyframeGateError(
            422, "keyframe_hash is required to open a review round.",
            "invalid_keyframe_hash",
        )
    shot = _require_shot(store, item_id, shot_index)
    t = now()

    with store.transaction() as conn:
        row = conn.execute("SELECT * FROM shots WHERE id=?", (shot["id"],)).fetchone()
        current = dict(row)
        version = _round(current)
        if _text(current.get("keyframe_status")).lower() == "rejected" and not (
            _reject_row_exists(conn, item_id, shot_index, version - 1)
        ):
            version += 1

        conn.execute(
            "UPDATE keyframe_reviews SET stale=1 "
            "WHERE item_id=? AND shot_index=? AND stale=0 "
            "AND (keyframe_round < ? OR keyframe_hash != ?)",
            (item_id, shot_index, version, h),
        )
        conn.execute(
            "UPDATE shots SET keyframe_status='pending_review', keyframe_hash=?, "
            "keyframe_round=?, updated_at=? WHERE id=?",
            (h, version, t, shot["id"]),
        )
        approvals = _approvals_conn(conn, item_id, shot_index, version)
        reject_count = int(current.get("keyframe_reject_count") or 0)

    out = _shot_public(shot_index, "pending_review", version, approvals, reject_count)
    out["keyframe_hash"] = h
    return out


def submit_review(
    store: Store, item_id: str, shot_index: int, reviewer: str, body: dict
) -> dict:
    """Ghi mot phieu keyframe va tinh lai cong cho shot do.

    Atomic: moi phep kiem tra trang thai + moi write chay trong MOT
    `store.transaction()` (BEGIN IMMEDIATE), nen nhanh reject khong the ghi
    `stale=1` ma thieu bump round / reject_count, va hai reviewer bam cung luc
    khong the cung "duyet lan 2" tren mot vong.
    """
    who = _text(reviewer)
    if not who:
        raise KeyframeGateError(422, "reviewer is required.", "invalid_reviewer")

    shot = _require_shot(store, item_id, shot_index)

    verdict = _text(body.get("verdict")).lower()
    if verdict not in ("approve", "reject"):
        raise KeyframeGateError(
            422, "verdict must be 'approve' or 'reject'.", "invalid_verdict"
        )

    defect_code: str | None = None
    reason: str | None = None
    if verdict == "reject":
        defect_code, reason = _reject_payload(body)

    # Nguoi ve ra anh khong duoc tu duyet anh minh (ca hai cot deu la "nguoi
    # ve": declared_generator khai luc import, uploaded_by nguoi bam upload).
    # `keyframe_uploaded_by` là người VẼ ảnh — đúng đối tượng cần chặn.
    # `uploaded_by`/`declared_generator` là của CLIP, giữ lại để chặn luôn
    # người sắp gen clip đó (không thể vừa đặt prompt vừa duyệt ảnh).
    for column in ("keyframe_uploaded_by", "uploaded_by", "declared_generator"):
        owner = _text(shot.get(column))
        if owner and owner == who:
            raise KeyframeGateError(
                403,
                "A muse cannot review the keyframe it drew/uploaded.",
                "self_review",
            )

    review_id = new_id("kfr")
    t = now()

    with store.transaction() as conn:
        row = conn.execute("SELECT * FROM shots WHERE id=?", (shot["id"],)).fetchone()
        current = dict(row)
        status = effective_status(current)
        version = _round(current)
        approvals = _approvals_conn(conn, item_id, shot_index, version)
        reject_count = int(current.get("keyframe_reject_count") or 0)

        if status == "missing":
            raise KeyframeGateError(
                409,
                f"Shot {shot_index} has no keyframe to review; upload an image "
                "first (mark_uploaded opens the round).",
                "no_keyframe",
            )
        if status == "rejected":
            raise KeyframeGateError(
                409,
                f"Keyframe round {version} of shot {shot_index} was rejected; a "
                "new image is required before review resumes.",
                "keyframe_rejected",
            )
        if status == "approved" or approvals >= approvals_needed():
            raise KeyframeGateError(
                409,
                f"Keyframe gate is already closed for shot {shot_index} "
                f"(round {version}, {approvals} approve(s)); later votes are "
                "ignored. Open a rework ticket to reopen it.",
                "gate_closed",
            )

        kf_hash = _text(current.get("keyframe_hash"))
        if not kf_hash:
            raise KeyframeGateError(
                409,
                f"Shot {shot_index} has no keyframe_hash to bind a review to.",
                "no_keyframe",
            )

        # Phiếu cũ chỉ chặn được CHÍNH ảnh nó đã chấm. Sự cố 2026-12-05 (muse-01
        # báo qua fbk_c8689e04e3ae): shot 1 vẽ lại, `keyframe_round` bị đưa về
        # 0/1 trong khi hàng `keyframe_reviews` của vòng 1 vẫn còn, nên mọi muse
        # từng bỏ phiếu vòng 1 đều ăn 409 `already_reviewed` — ảnh mới không ai
        # chấm được, board treo ở `pending_review` vĩnh viễn.
        # Khoá đúng phải là (vòng, người chấm, ẢNH), không phải (vòng, người chấm).
        dup = conn.execute(
            "SELECT 1 FROM keyframe_reviews WHERE item_id=? AND shot_index=? "
            "AND keyframe_round=? AND reviewer=? AND keyframe_hash=?",
            (item_id, shot_index, version, who, kf_hash),
        ).fetchone()
        if dup:
            raise KeyframeGateError(
                409,
                f"'{who}' already reviewed this exact keyframe of shot "
                f"{shot_index} (round {version}).",
                "already_reviewed",
            )

        if verdict == "approve":
            conn.execute(
                _INSERT_REVIEW_SQL,
                (
                    review_id, item_id, shot_index, version, kf_hash,
                    who, "approve", None, None, 0, t,
                ),
            )
            approvals += 1
            status = "approved" if approvals >= approvals_needed() else "pending_review"
            conn.execute(
                "UPDATE shots SET keyframe_status=?, updated_at=? WHERE id=?",
                (status, t, shot["id"]),
            )
            new_version = version
        else:
            # 1 reject kills the round: moi phieu cua vong chet thanh stale,
            # round bump de lan upload sau mo vong moi, va reject_count +1.
            conn.execute(
                "UPDATE keyframe_reviews SET stale=1 "
                "WHERE item_id=? AND shot_index=? AND keyframe_round=? AND stale=0",
                (item_id, shot_index, version),
            )
            conn.execute(
                _INSERT_REVIEW_SQL,
                (
                    review_id, item_id, shot_index, version, kf_hash,
                    who, "reject", defect_code, reason, 0, t,
                ),
            )
            new_version = version + 1
            reject_count += 1
            conn.execute(
                "UPDATE shots SET keyframe_status='rejected', keyframe_round=?, "
                "keyframe_reject_count=?, updated_at=? WHERE id=?",
                (new_version, reject_count, t, shot["id"]),
            )
            status = "rejected"
            approvals = 0

    review = store.query_one("SELECT * FROM keyframe_reviews WHERE id=?", (review_id,))
    return {
        "review": _review_public(review),
        "shot": _shot_public(
            shot_index, status, new_version, approvals, reject_count
        ),
        "gate_closed": status == "approved",
    }


def summary(store: Store, item_id: str, shot_index: int) -> dict:
    """Read-only snapshot of the gate. No mutation, no staling logic.

    `reviews` la audit trail song (`stale=0`): phieu duyet cua vong hien tai
    cong voi phieu reject vua giet vong truoc — de nguoi ve lai con doc duoc
    ly do. Phieu cua vong chet / cua anh khac da bi mark_uploaded danh stale.
    """
    shot = _require_shot(store, item_id, shot_index)
    version = _round(shot)
    approvals = _approvals(store, item_id, shot_index, version)
    status = effective_status(shot)
    rows = store.query(
        "SELECT * FROM keyframe_reviews "
        "WHERE item_id=? AND shot_index=? AND stale=0 ORDER BY created_at ASC",
        (item_id, shot_index),
    )
    return {
        "keyframe_status": status,
        "keyframe_round": version,
        "approvals": approvals,
        "rejects": int(shot.get("keyframe_reject_count") or 0),
        "gate_closed": status == "approved" or approvals >= approvals_needed(),
        "reviews": [_review_brief(r) for r in rows],
    }
