"""Unit tests for the script approval gate (`service_script_gate`).

Direct-SQL seeding (no HTTP): this module is pure business logic.
"""
from __future__ import annotations

import uuid

import pytest

from backend.app import service_script_gate as gate

IDX = 1
LONG_REASON = "The narration says the rocket lifts off, the script says it lands. " * 2
LONG_SUGGESTION = "Rewrite the beat so the rocket lifts off and add the countdown. " * 2


def _seed(
    store,
    *,
    gate_on: bool = True,
    author: str | None = None,
    script_status: str | None = None,
    version: int = 1,
    index: int = IDX,
) -> tuple[str, str]:
    """Minimum rows: one item + one shot, unique ids per call (store is global)."""
    tag = uuid.uuid4().hex[:12]
    item_id = f"itm_gate_{tag}"
    shot_id = f"sht_gate_{tag}"
    store.execute(
        "INSERT INTO items (id,title,type,status,script_gate_enabled,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (item_id, "gate test", "todo", "draft", 1 if gate_on else 0, 1.0, 1.0),
    )
    store.execute(
        "INSERT INTO shots (id,item_id,index_num,status,script_version,script_status,"
        "script_author,script_reject_count,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (shot_id, item_id, index, "pending", version, script_status, author, 0, 1.0, 1.0),
    )
    return item_id, shot_id


def _shot_row(store, shot_id: str) -> dict:
    row = store.query_one("SELECT * FROM shots WHERE id=?", (shot_id,))
    assert row is not None
    return row


def _review_count(store, item_id: str, index: int = IDX) -> int:
    row = store.query_one(
        "SELECT COUNT(*) AS c FROM shot_script_reviews WHERE item_id=? AND shot_index=?",
        (item_id, index),
    )
    return int((row or {}).get("c") or 0)


def _approve(store, item_id: str, who: str, gate_on: bool = True) -> dict:
    return gate.submit_script_review(
        store, item_id, IDX, who, {"verdict": "approve"}, gate_on
    )


def _reject_body(**over) -> dict:
    body = {
        "verdict": "reject",
        "defect_code": "TEXT_MISMATCH",
        "reason": LONG_REASON,
        "suggestion": LONG_SUGGESTION,
    }
    body.update(over)
    return body


# 1 — gate off / on with a NULL script_status --------------------------------


def test_gate_off_treats_null_as_approved_and_gate_on_as_pending(store_fixture):
    off_item, off_shot = _seed(store_fixture, gate_on=False)
    on_item, on_shot = _seed(store_fixture, gate_on=True)

    off = _shot_row(store_fixture, off_shot)
    on = _shot_row(store_fixture, on_shot)

    assert gate.effective_status(off, False) == "approved"
    assert gate.effective_status(on, True) == "pending_review"
    # gate off ignores even a leftover 'rejected' from an earlier round
    rejected = dict(on, script_status="rejected")
    assert gate.effective_status(rejected, False) == "approved"
    assert gate.effective_status(rejected, True) == "rejected"


# 2 — first approve keeps the gate open --------------------------------------


def test_first_approve_still_pending(store_fixture):
    item_id, _ = _seed(store_fixture)

    res = _approve(store_fixture, item_id, "muse-a")

    assert res["shot"]["approvals"] == 1
    assert res["shot"]["script_status"] == "pending_review"
    assert res["gate_closed"] is False
    assert res["review"]["verdict"] == "approve"
    assert res["review"]["defect_code"] is None


# 3 — second distinct approve closes ----------------------------------------


def test_second_distinct_approve_closes_gate(store_fixture):
    item_id, shot_id = _seed(store_fixture)

    _approve(store_fixture, item_id, "muse-a")
    res = _approve(store_fixture, item_id, "muse-b")

    assert res["shot"]["approvals"] == 2
    assert res["shot"]["script_status"] == "approved"
    assert res["gate_closed"] is True
    assert _shot_row(store_fixture, shot_id)["script_status"] == "approved"


# 4 — one vote per reviewer per version -------------------------------------


def test_same_reviewer_twice_is_already_reviewed(store_fixture):
    item_id, _ = _seed(store_fixture)
    _approve(store_fixture, item_id, "muse-a")

    with pytest.raises(gate.ScriptGateError) as err:
        _approve(store_fixture, item_id, "muse-a")

    assert err.value.status_code == 409
    assert err.value.code == "already_reviewed"
    assert _review_count(store_fixture, item_id) == 1


# 5 — later approves after closing are ignored ------------------------------


def test_third_approve_after_closed_is_gate_closed(store_fixture):
    item_id, _ = _seed(store_fixture)
    _approve(store_fixture, item_id, "muse-a")
    _approve(store_fixture, item_id, "muse-b")

    with pytest.raises(gate.ScriptGateError) as err:
        _approve(store_fixture, item_id, "muse-c")

    assert err.value.status_code == 409
    assert err.value.code == "gate_closed"
    assert _review_count(store_fixture, item_id) == 2


# 6 — mandatory reject detail, no partial write -----------------------------


@pytest.mark.parametrize(
    "over, field",
    [
        ({"reason": "too short"}, "reason"),
        ({"suggestion": "too short"}, "suggestion"),
        ({"reason": "   "}, "reason"),
    ],
)
def test_reject_with_short_detail_writes_nothing(store_fixture, over, field):
    item_id, shot_id = _seed(store_fixture)

    with pytest.raises(gate.ScriptGateError) as err:
        gate.submit_script_review(
            store_fixture, item_id, IDX, "muse-a", _reject_body(**over), True
        )

    assert err.value.status_code == 422
    assert err.value.code == "reject_detail_required"
    assert field in err.value.message
    assert _review_count(store_fixture, item_id) == 0
    shot = _shot_row(store_fixture, shot_id)
    assert shot["script_status"] is None
    assert int(shot["script_review_round"]) == 1
    assert int(shot["script_reject_count"]) == 0


def test_reject_without_defect_code_is_detail_required(store_fixture):
    item_id, _ = _seed(store_fixture)

    with pytest.raises(gate.ScriptGateError) as err:
        gate.submit_script_review(
            store_fixture, item_id, IDX, "muse-a", _reject_body(defect_code=""), True
        )

    assert err.value.code == "invalid_defect_code"
    assert _review_count(store_fixture, item_id) == 0


# 7 — image-level code goes to the video board ------------------------------


@pytest.mark.parametrize("code", ["STYLE", "HAND", "TEXT_LEAK"])
def test_reject_with_image_code_is_wrong_gate(store_fixture, code):
    item_id, _ = _seed(store_fixture)

    with pytest.raises(gate.ScriptGateError) as err:
        gate.submit_script_review(
            store_fixture, item_id, IDX, "muse-a", _reject_body(defect_code=code), True
        )

    assert err.value.status_code == 422
    assert err.value.code == "wrong_gate"
    assert "reviews" in err.value.message
    assert _review_count(store_fixture, item_id) == 0


# 8 — a valid reject kills the round ----------------------------------------


def test_valid_reject_bumps_version_and_stales_approvals(store_fixture):
    item_id, shot_id = _seed(store_fixture)
    _approve(store_fixture, item_id, "muse-a")

    res = gate.submit_script_review(
        store_fixture, item_id, IDX, "muse-b", _reject_body(), True
    )

    assert res["shot"]["script_status"] == "rejected"
    assert res["shot"]["script_round"] == 2
    assert res["shot"]["approvals"] == 0
    assert res["shot"]["reject_count"] == 1
    assert res["gate_closed"] is False
    assert res["review"]["verdict"] == "reject"
    assert res["review"]["defect_code"] == "TEXT_MISMATCH"

    shot = _shot_row(store_fixture, shot_id)
    assert shot["script_status"] == "rejected"
    assert int(shot["script_review_round"]) == 2
    assert int(shot["script_reject_count"]) == 1

    # the approve of the dead version is stale; the reject stays live so the
    # author can still read why the round died
    dead = {
        (r["reviewer"], r["verdict"]): r["stale"]
        for r in store_fixture.query(
            "SELECT reviewer, verdict, stale FROM shot_script_reviews "
            "WHERE item_id=? AND shot_index=? AND script_round=1",
            (item_id, IDX),
        )
    }
    assert dead == {("muse-a", "approve"): 1, ("muse-b", "reject"): 0}

    # fresh approvals on the new version start from 0
    first = _approve(store_fixture, item_id, "muse-c")
    assert first["shot"]["approvals"] == 1
    assert first["shot"]["script_status"] == "pending_review"
    assert first["gate_closed"] is False

    # the muse that approved the dead version may vote again on v2
    second = _approve(store_fixture, item_id, "muse-a")
    assert second["shot"]["approvals"] == 2
    assert second["shot"]["script_status"] == "approved"
    assert second["gate_closed"] is True

    # the reject reason survives in the live audit trail
    summary = gate.script_summary(store_fixture, item_id, IDX, True)
    assert summary["script_round"] == 2
    assert summary["approvals"] == 2
    assert summary["rejects"] == 1
    assert summary["gate_closed"] is True
    assert any(r["verdict"] == "reject" for r in summary["reviews"])
    assert all(r["verdict"] != "approve" or r["reviewer"] in {"muse-a", "muse-c"}
               for r in summary["reviews"])


# 9 — reject cannot undo a closed gate --------------------------------------


def test_reject_after_closed_is_gate_closed(store_fixture):
    item_id, shot_id = _seed(store_fixture)
    _approve(store_fixture, item_id, "muse-a")
    _approve(store_fixture, item_id, "muse-b")

    with pytest.raises(gate.ScriptGateError) as err:
        gate.submit_script_review(
            store_fixture, item_id, IDX, "muse-c", _reject_body(), True
        )

    assert err.value.status_code == 409
    assert err.value.code == "gate_closed"
    assert _review_count(store_fixture, item_id) == 2

    shot = _shot_row(store_fixture, shot_id)
    assert shot["script_status"] == "approved"
    assert int(shot["script_review_round"]) == 1
    assert int(shot["script_reject_count"]) == 0


# 10 — a muse cannot review its own script ----------------------------------


def test_author_cannot_review_own_script(store_fixture):
    item_id, _ = _seed(store_fixture, author="muse-a")

    for body in ({"verdict": "approve"}, _reject_body()):
        with pytest.raises(gate.ScriptGateError) as err:
            gate.submit_script_review(store_fixture, item_id, IDX, "muse-a", body, True)
        assert err.value.status_code == 403
        assert err.value.code == "self_review"

    assert _review_count(store_fixture, item_id) == 0
    # somebody else is still allowed
    assert _approve(store_fixture, item_id, "muse-b")["shot"]["approvals"] == 1


def test_null_author_allows_anyone(store_fixture):
    item_id, _ = _seed(store_fixture, author=None)

    assert _approve(store_fixture, item_id, "muse-a")["shot"]["approvals"] == 1


def test_item_policy_five_reviewers_with_score_and_suggestion(store_fixture):
    """Job bật policy 5 phiếu + bắt buộc góp ý: approve phải kèm score 0..100 và
    suggestion >= 20 ký tự; cổng chỉ đóng ở phiếu thứ 5 (5 muse khác nhau)."""
    item_id, _shot_id = _seed(store_fixture)
    store_fixture.execute(
        "UPDATE items SET script_approvals_required=5, script_feedback_required=1 WHERE id=?",
        (item_id,),
    )
    with pytest.raises(gate.ScriptGateError) as e:
        gate.submit_script_review(
            store_fixture, item_id, IDX, "muse-a", {"verdict": "approve"}, True
        )
    assert e.value.code == "feedback_required"

    reviewers = ["muse-a", "muse-b", "muse-c", "muse-d"]
    for i, who in enumerate(reviewers, start=1):
        res = gate.submit_script_review(
            store_fixture, item_id, IDX, who,
            {"verdict": "approve", "score": 90 + i,
             "suggestion": f"Góp ý nội dung {i}: thêm số liệu ngày tháng và nhịp rõ hơn."},
            True,
        )
        assert res["shot"]["script_status"] == "pending_review"
        assert res["shot"]["approvals"] == i
        assert res["gate_closed"] is False

    res5 = gate.submit_script_review(
        store_fixture, item_id, IDX, "muse-e",
        {"verdict": "approve", "score": 95,
         "suggestion": "Góp ý nội dung 5: chốt lại mốc 28/10/2025 cho rõ ràng."},
        True,
    )
    assert res5["shot"]["script_status"] == "approved"
    assert res5["gate_closed"] is True
    assert res5["review"]["score"] == 95
    summ = gate.script_summary(store_fixture, item_id, IDX, True)
    assert summ["approvals"] == 5 and summ["approvals_required"] == 5
    assert summ["feedback_required"] is True and summ["gate_closed"] is True
    assert len(summ["reviews"]) == 5


def test_review_releases_script_claim_so_next_muse_can_claim(store_fixture):
    """Sau khi 1 muse chấm xong (approve hoặc reject), claim script của shot phải
    được nhả để muse kế tiếp nhận được shot đó trong vòng 5 phiếu."""
    item_id, shot_id = _seed(store_fixture)
    store_fixture.execute(
        "UPDATE shots SET script_claimed_by='muse-a', script_claim_lease_until=9999999999.0 "
        "WHERE id=?", (shot_id,),
    )
    gate.submit_script_review(
        store_fixture, item_id, IDX, "muse-a", {"verdict": "approve"}, True
    )
    row = _shot_row(store_fixture, shot_id)
    assert row.get("script_claimed_by") is None
    assert row.get("script_claim_lease_until") is None
