"""Unit tests for the keyframe approval gate (`service_keyframe`).

Direct-SQL seeding (no HTTP): this module is pure business logic.
"""
from __future__ import annotations

import uuid

import pytest

from backend.app import service_keyframe as gate

IDX = 1
HASH_1 = "k" * 64
HASH_2 = "j" * 64
LONG_REASON = "The keyframe shows a red car but the shot asks for a blue truck. " * 2
LONG_SUGGESTION = "Redraw the keyframe with the blue truck from the character sheet. " * 2


def _seed(
    store,
    *,
    status: str | None = None,
    round_no: int = 1,
    reject_count: int = 0,
    keyframe_hash: str | None = None,
    uploaded_by: str | None = None,
    declared_generator: str | None = None,
    index: int = IDX,
) -> tuple[str, str]:
    """Minimum rows: one item + one shot, unique ids per call (store is global)."""
    tag = uuid.uuid4().hex[:12]
    item_id = f"itm_kf_{tag}"
    shot_id = f"sht_kf_{tag}"
    store.execute(
        "INSERT INTO items (id,title,type,status,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?)",
        (item_id, "keyframe test", "todo", "draft", 1.0, 1.0),
    )
    store.execute(
        "INSERT INTO shots (id,item_id,index_num,status,script_version,"
        "keyframe_status,keyframe_round,keyframe_reject_count,keyframe_hash,"
        "uploaded_by,declared_generator,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            shot_id, item_id, index, "pending", 1, status, round_no,
            reject_count, keyframe_hash, uploaded_by, declared_generator, 1.0, 1.0,
        ),
    )
    return item_id, shot_id


def _shot_row(store, shot_id: str) -> dict:
    row = store.query_one("SELECT * FROM shots WHERE id=?", (shot_id,))
    assert row is not None
    return row


def _review_count(store, item_id: str, index: int = IDX) -> int:
    row = store.query_one(
        "SELECT COUNT(*) AS c FROM keyframe_reviews WHERE item_id=? AND shot_index=?",
        (item_id, index),
    )
    return int((row or {}).get("c") or 0)


def _upload(store, item_id: str, h: str = HASH_1) -> dict:
    return gate.mark_uploaded(store, item_id, IDX, h)


@pytest.fixture()
def two_votes(monkeypatch):
    """Chạy nhánh 2 phiếu (env override) cho các test kiểm luật đa phiếu.

    Mặc định prod là 1 phiếu; các test dưới đây kiểm luật "cần 2 người khác
    nhau" vẫn phải đúng khi owner nâng lại bằng env.
    """
    monkeypatch.setenv("KEYFRAME_APPROVALS_NEEDED", "2")


def _approve(store, item_id: str, who: str) -> dict:
    return gate.submit_review(store, item_id, IDX, who, {"verdict": "approve"})


def _reject_body(**over) -> dict:
    body = {
        "verdict": "reject",
        "defect_code": "WRONG_SUBJECT",
        "reason": LONG_REASON,
    }
    body.update(over)
    return body


# 1 — NULL status means "no image yet", never approved ----------------------


def test_effective_status_null_is_missing(store_fixture):
    item_id, shot_id = _seed(store_fixture)
    shot = _shot_row(store_fixture, shot_id)

    assert gate.effective_status(shot) == "missing"
    assert gate.is_approved(shot) is False
    assert gate.summary(store_fixture, item_id, IDX)["keyframe_status"] == "missing"

    assert gate.effective_status(dict(shot, keyframe_status="pending_review")) == (
        "pending_review"
    )
    assert gate.effective_status(dict(shot, keyframe_status="rejected")) == "rejected"
    assert gate.effective_status(dict(shot, keyframe_status="approved")) == "approved"
    # an unknown/garbage value is not a pass
    assert gate.effective_status(dict(shot, keyframe_status="wat")) == "missing"


# 2 — the first upload opens round 1 ----------------------------------------


def test_first_upload_is_pending_round_one(store_fixture):
    item_id, shot_id = _seed(store_fixture)

    res = _upload(store_fixture, item_id)

    assert res["keyframe_status"] == "pending_review"
    assert res["keyframe_round"] == 1
    assert res["approvals"] == 0

    shot = _shot_row(store_fixture, shot_id)
    assert shot["keyframe_status"] == "pending_review"
    assert int(shot["keyframe_round"]) == 1
    assert shot["keyframe_hash"] == HASH_1
    assert int(shot["keyframe_reject_count"]) == 0
    assert _review_count(store_fixture, item_id) == 0


def test_upload_requires_a_hash(store_fixture):
    item_id, _ = _seed(store_fixture)

    with pytest.raises(gate.KeyframeGateError) as err:
        _upload(store_fixture, item_id, "   ")

    assert err.value.status_code == 422
    assert err.value.code == "invalid_keyframe_hash"


# 3 — two distinct approves close the gate ----------------------------------


def test_single_approve_closes_gate_by_default(store_fixture):
    """Mặc định 1 phiếu (owner chốt 2026-11-30): ảnh rẻ, sai thì vẽ lại."""
    item_id, shot_id = _seed(store_fixture)
    _upload(store_fixture, item_id)

    first = _approve(store_fixture, item_id, "muse-a")
    assert first["shot"]["approvals"] == 1
    assert first["shot"]["keyframe_status"] == "approved"
    assert first["gate_closed"] is True
    assert first["review"]["keyframe_hash"] == HASH_1
    assert first["review"]["defect_code"] is None

    shot = _shot_row(store_fixture, shot_id)
    assert gate.effective_status(shot) == "approved"
    assert gate.is_approved(shot) is True

    summary = gate.summary(store_fixture, item_id, IDX)
    assert summary["keyframe_status"] == "approved"
    assert summary["approvals"] == 1
    assert summary["rejects"] == 0
    assert summary["gate_closed"] is True
    assert [r["verdict"] for r in summary["reviews"]] == ["approve"]


# 4 — one vote per reviewer per round --------------------------------------


def test_two_votes_mode_needs_both(store_fixture, two_votes):
    """Env=2 thì một phiếu chưa đủ — nhánh này còn nguyên, chỉ đổi mặc định."""
    item_id, _ = _seed(store_fixture)
    _upload(store_fixture, item_id)

    first = _approve(store_fixture, item_id, "muse-a")
    assert first["shot"]["keyframe_status"] == "pending_review"
    assert first["gate_closed"] is False

    second = _approve(store_fixture, item_id, "muse-b")
    assert second["shot"]["keyframe_status"] == "approved"
    assert second["gate_closed"] is True


def test_same_reviewer_twice_is_already_reviewed(store_fixture, two_votes):
    item_id, _ = _seed(store_fixture)
    _upload(store_fixture, item_id)
    _approve(store_fixture, item_id, "muse-a")

    with pytest.raises(gate.KeyframeGateError) as err:
        _approve(store_fixture, item_id, "muse-a")

    assert err.value.status_code == 409
    assert err.value.code == "already_reviewed"
    assert _review_count(store_fixture, item_id) == 1


def test_same_reviewer_cannot_double_approve_into_a_pass(store_fixture, two_votes):
    item_id, shot_id = _seed(store_fixture)
    _upload(store_fixture, item_id)
    _approve(store_fixture, item_id, "muse-a")

    with pytest.raises(gate.KeyframeGateError):
        _approve(store_fixture, item_id, "muse-a")

    assert gate.effective_status(_shot_row(store_fixture, shot_id)) == "pending_review"


# 5 — later votes after closing are rejected --------------------------------


def test_approve_after_closed_is_gate_closed(store_fixture):
    """Mặc định 1 phiếu ⇒ phiếu thứ hai đã là sau-khi-chốt."""
    item_id, _ = _seed(store_fixture)
    _upload(store_fixture, item_id)
    _approve(store_fixture, item_id, "muse-a")

    with pytest.raises(gate.KeyframeGateError) as err:
        _approve(store_fixture, item_id, "muse-b")

    assert err.value.status_code == 409
    assert err.value.code == "gate_closed"
    assert _review_count(store_fixture, item_id) == 1


# 6 — mandatory reject detail, no partial write -----------------------------


@pytest.mark.parametrize(
    "over, field",
    [
        ({"reason": "too short"}, "reason"),
        ({"reason": "   "}, "reason"),
        ({"reason": "x" * (gate.MIN_REASON - 1)}, "reason"),
        ({"suggestion": "too short"}, "suggestion"),
    ],
)
def test_reject_with_short_detail_writes_nothing(store_fixture, over, field):
    item_id, shot_id = _seed(store_fixture)
    _upload(store_fixture, item_id)

    with pytest.raises(gate.KeyframeGateError) as err:
        gate.submit_review(store_fixture, item_id, IDX, "muse-a", _reject_body(**over))

    assert err.value.status_code == 422
    assert err.value.code == "reject_detail_required"
    assert field in err.value.message
    assert _review_count(store_fixture, item_id) == 0
    shot = _shot_row(store_fixture, shot_id)
    assert shot["keyframe_status"] == "pending_review"
    assert int(shot["keyframe_round"]) == 1
    assert int(shot["keyframe_reject_count"]) == 0


def test_reject_suggestion_is_optional(store_fixture):
    item_id, shot_id = _seed(store_fixture)
    _upload(store_fixture, item_id)

    res = gate.submit_review(store_fixture, item_id, IDX, "muse-a", _reject_body())

    assert res["shot"]["keyframe_status"] == "rejected"
    assert res["review"]["reason"] == LONG_REASON.strip()

    item_id2, _ = _seed(store_fixture)
    _upload(store_fixture, item_id2)
    res2 = gate.submit_review(
        store_fixture, item_id2, IDX, "muse-a",
        _reject_body(suggestion=LONG_SUGGESTION),
    )
    assert res2["shot"]["keyframe_status"] == "rejected"


# 7 — only the five keyframe codes are accepted ----------------------------


@pytest.mark.parametrize("code", ["", "TEXT_MISMATCH", "FACE_REFLECTION", "nope"])
def test_reject_with_unknown_code_is_invalid(store_fixture, code):
    item_id, _ = _seed(store_fixture)
    _upload(store_fixture, item_id)

    with pytest.raises(gate.KeyframeGateError) as err:
        gate.submit_review(
            store_fixture, item_id, IDX, "muse-a", _reject_body(defect_code=code)
        )

    assert err.value.status_code == 422
    assert err.value.code == "invalid_defect_code"
    assert _review_count(store_fixture, item_id) == 0


def test_lowercase_code_is_normalized(store_fixture):
    item_id, _ = _seed(store_fixture)
    _upload(store_fixture, item_id)

    res = gate.submit_review(
        store_fixture, item_id, IDX, "muse-a", _reject_body(defect_code="hand")
    )

    assert res["review"]["defect_code"] == "HAND"


# 8 — a valid reject kills the round ---------------------------------------


def test_valid_reject_stales_approvals_and_bumps_round(store_fixture, two_votes):
    item_id, shot_id = _seed(store_fixture)
    _upload(store_fixture, item_id)
    _approve(store_fixture, item_id, "muse-a")

    res = gate.submit_review(store_fixture, item_id, IDX, "muse-b", _reject_body())

    assert res["shot"]["keyframe_status"] == "rejected"
    assert res["shot"]["keyframe_round"] == 2
    assert res["shot"]["approvals"] == 0
    assert res["shot"]["reject_count"] == 1
    assert res["gate_closed"] is False
    assert res["review"]["verdict"] == "reject"
    assert res["review"]["defect_code"] == "WRONG_SUBJECT"

    shot = _shot_row(store_fixture, shot_id)
    assert shot["keyframe_status"] == "rejected"
    assert int(shot["keyframe_round"]) == 2
    assert int(shot["keyframe_reject_count"]) == 1

    # the approve of the dead round is stale; the reject stays live so the
    # drawer can still read why the round died
    dead = {
        (r["reviewer"], r["verdict"]): r["stale"]
        for r in store_fixture.query(
            "SELECT reviewer, verdict, stale FROM keyframe_reviews "
            "WHERE item_id=? AND shot_index=? AND keyframe_round=1",
            (item_id, IDX),
        )
    }
    assert dead == {("muse-a", "approve"): 1, ("muse-b", "reject"): 0}


def test_review_before_upload_is_no_keyframe(store_fixture):
    item_id, _ = _seed(store_fixture)

    with pytest.raises(gate.KeyframeGateError) as err:
        _approve(store_fixture, item_id, "muse-a")

    assert err.value.status_code == 409
    assert err.value.code == "no_keyframe"
    assert _review_count(store_fixture, item_id) == 0


def test_review_after_reject_needs_a_new_image(store_fixture):
    item_id, _ = _seed(store_fixture)
    _upload(store_fixture, item_id)
    gate.submit_review(store_fixture, item_id, IDX, "muse-a", _reject_body())

    with pytest.raises(gate.KeyframeGateError) as err:
        _approve(store_fixture, item_id, "muse-b")

    assert err.value.status_code == 409
    assert err.value.code == "keyframe_rejected"


# 9 — reject cannot undo a closed gate -------------------------------------


def test_reject_after_closed_is_gate_closed(store_fixture):
    """1 phiếu đã chốt ⇒ reject đến sau bị chặn, không kéo ảnh về rejected."""
    item_id, shot_id = _seed(store_fixture)
    _upload(store_fixture, item_id)
    _approve(store_fixture, item_id, "muse-a")

    with pytest.raises(gate.KeyframeGateError) as err:
        gate.submit_review(store_fixture, item_id, IDX, "muse-b", _reject_body())

    assert err.value.status_code == 409
    assert err.value.code == "gate_closed"
    assert _review_count(store_fixture, item_id) == 1

    shot = _shot_row(store_fixture, shot_id)
    assert shot["keyframe_status"] == "approved"
    assert int(shot["keyframe_round"]) == 1
    assert int(shot["keyframe_reject_count"]) == 0
    assert gate.is_approved(shot) is True


# 10 — a muse cannot review the keyframe it drew ---------------------------


@pytest.mark.parametrize("column", ["uploaded_by", "declared_generator"])
def test_self_review_is_forbidden(store_fixture, column):
    item_id, _ = _seed(store_fixture, **{column: "muse-a"})
    _upload(store_fixture, item_id)

    for body in ({"verdict": "approve"}, _reject_body()):
        with pytest.raises(gate.KeyframeGateError) as err:
            gate.submit_review(store_fixture, item_id, IDX, "muse-a", body)
        assert err.value.status_code == 403
        assert err.value.code == "self_review"

    assert _review_count(store_fixture, item_id) == 0
    # somebody else is still allowed
    assert _approve(store_fixture, item_id, "muse-b")["shot"]["approvals"] == 1


def test_null_uploader_allows_anyone(store_fixture):
    item_id, _ = _seed(store_fixture)
    _upload(store_fixture, item_id)

    assert _approve(store_fixture, item_id, "muse-a")["shot"]["approvals"] == 1


# 11 — a new image after a reject opens round 2 with a clean slate ----------


def test_new_upload_after_reject_starts_round_two(store_fixture, two_votes):
    item_id, shot_id = _seed(store_fixture)
    _upload(store_fixture, item_id)
    _approve(store_fixture, item_id, "muse-a")
    gate.submit_review(store_fixture, item_id, IDX, "muse-b", _reject_body())

    res = _upload(store_fixture, item_id, HASH_2)

    assert res["keyframe_status"] == "pending_review"
    assert res["keyframe_round"] == 2
    assert res["approvals"] == 0
    assert res["reject_count"] == 1

    shot = _shot_row(store_fixture, shot_id)
    assert shot["keyframe_hash"] == HASH_2
    assert int(shot["keyframe_round"]) == 2

    # every vote of the dead round is stale — including the reject
    rounds = {
        (r["keyframe_round"], r["verdict"]): r["stale"]
        for r in store_fixture.query(
            "SELECT keyframe_round, verdict, stale FROM keyframe_reviews "
            "WHERE item_id=? AND shot_index=?",
            (item_id, IDX),
        )
    }
    assert rounds == {(1, "approve"): 1, (1, "reject"): 1}

    # fresh approvals count from 0 and close on the new image
    first = _approve(store_fixture, item_id, "muse-c")
    assert first["shot"]["approvals"] == 1
    assert first["shot"]["keyframe_status"] == "pending_review"
    assert first["review"]["keyframe_hash"] == HASH_2

    # the muse that approved the dead round may vote again on round 2
    second = _approve(store_fixture, item_id, "muse-a")
    assert second["shot"]["approvals"] == 2
    assert second["gate_closed"] is True
    assert gate.is_approved(_shot_row(store_fixture, shot_id)) is True


def test_upload_while_pending_keeps_round_but_invalidates_old_votes(store_fixture):
    item_id, shot_id = _seed(store_fixture)
    _upload(store_fixture, item_id)
    _approve(store_fixture, item_id, "muse-a")

    res = _upload(store_fixture, item_id, HASH_2)

    assert res["keyframe_round"] == 1
    assert res["approvals"] == 0
    # the vote was cast on a different image — it must not carry over
    assert gate.summary(store_fixture, item_id, IDX)["approvals"] == 0
    assert gate.is_approved(_shot_row(store_fixture, shot_id)) is False


# 12 — is_approved is true only for 'approved' -----------------------------


@pytest.mark.parametrize(
    "status, expected",
    [
        (None, False),
        ("pending_review", False),
        ("rejected", False),
        ("approved", True),
    ],
)
def test_is_approved_only_for_approved(store_fixture, status, expected):
    _, shot_id = _seed(store_fixture, status=status, keyframe_hash=HASH_1)
    shot = _shot_row(store_fixture, shot_id)

    assert gate.is_approved(shot) is expected
    assert gate.effective_status(shot) == (status or "missing")


def test_unknown_shot_is_404(store_fixture):
    with pytest.raises(gate.KeyframeGateError) as err:
        _upload(store_fixture, "itm_missing", HASH_1)

    assert err.value.status_code == 404
    assert err.value.code == "shot_not_found"


# 13 — phiếu cũ không được chặn ảnh mới, và không được tính cho ảnh mới ----


def test_redrawn_keyframe_at_same_round_can_be_reviewed_again(
    store_fixture, two_votes
):
    """Sự cố 2026-12-05 (fbk_c8689e04e3ae): vẽ lại ảnh nhưng vòng giữ nguyên.

    `mark_uploaded` đánh stale phiếu của ảnh cũ, nhưng phép kiểm trùng cũ chỉ
    so (vòng, người chấm) nên muse từng bỏ phiếu vòng đó ăn 409
    `already_reviewed` — ảnh mới không ai chấm được, shot treo vĩnh viễn.
    """
    item_id, _ = _seed(store_fixture, status="pending_review", keyframe_hash=HASH_1)
    _approve(store_fixture, item_id, "muse-a")          # phiếu cho ảnh 1
    _upload(store_fixture, item_id, HASH_2)            # vẽ lại, cùng vòng 1

    out = _approve(store_fixture, item_id, "muse-a")    # phải bỏ phiếu được
    assert out["shot"]["keyframe_status"] in {"pending_review", "approved"}
    assert _review_count(store_fixture, item_id) == 2


def test_same_reviewer_cannot_vote_twice_on_the_same_image(
    store_fixture, two_votes
):
    item_id, _ = _seed(store_fixture, status="pending_review", keyframe_hash=HASH_1)
    _approve(store_fixture, item_id, "muse-a")

    with pytest.raises(gate.KeyframeGateError) as err:
        _approve(store_fixture, item_id, "muse-a")
    assert err.value.status_code == 409
    assert err.value.code == "already_reviewed"


def test_old_vote_for_a_previous_image_does_not_close_the_gate(
    store_fixture, two_votes
):
    """Phiếu của ảnh cũ không được tính cho ảnh mới, dù cùng vòng."""
    item_id, _ = _seed(store_fixture, status="pending_review", keyframe_hash=HASH_1)
    _approve(store_fixture, item_id, "muse-a")
    _upload(store_fixture, item_id, HASH_2)

    assert gate.summary(store_fixture, item_id, IDX)["approvals"] == 0
