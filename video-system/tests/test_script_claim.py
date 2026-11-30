"""Unit tests for the script-review reservation primitive.

Direct-SQL seeding (no HTTP): `service_script_claim` is pure business logic
over the `shots` table. The store is process-global, so every seed uses unique
ids to avoid colliding with rows left by other tests.
"""
from __future__ import annotations

import uuid

from backend.app import service_script_claim as claim


def _seed(
    store,
    *,
    script_status: str | None = "pending_review",
    status: str = "pending",
    narration: str | None = "the rocket lifts off",
    visual_prompt: str | None = "a rocket on a pad",
    script_review_round: int = 1,
) -> tuple[str, str]:
    """One item + one shot, unique ids per call."""
    tag = uuid.uuid4().hex[:12]
    item_id = f"itm_claim_{tag}"
    shot_id = f"sht_claim_{tag}"
    store.execute(
        "INSERT INTO items (id,title,type,status,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?)",
        (item_id, "claim test", "todo", "draft", 1.0, 1.0),
    )
    store.execute(
        "INSERT INTO shots (id,item_id,index_num,status,script_version,"
        "script_status,script_review_round,narration,visual_prompt,"
        "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            shot_id, item_id, 1, status, 1,
            script_status, script_review_round, narration, visual_prompt,
            1.0, 1.0,
        ),
    )
    return item_id, shot_id


def _row(store, shot_id: str) -> dict:
    row = store.query_one("SELECT * FROM shots WHERE id=?", (shot_id,))
    assert row is not None
    return row


def _shot(store, shot_id: str) -> dict:
    return _row(store, shot_id)


# -- is_script_reviewable (pure predicate) -----------------------------------


def test_reviewable_pending_review(store_fixture):
    _, shot_id = _seed(store_fixture, script_status="pending_review")
    assert claim.is_script_reviewable(_shot(store_fixture, shot_id)) is True


def test_reviewable_rejected(store_fixture):
    _, shot_id = _seed(store_fixture, script_status="rejected")
    assert claim.is_script_reviewable(_shot(store_fixture, shot_id)) is True


def test_not_reviewable_approved(store_fixture):
    _, shot_id = _seed(store_fixture, script_status="approved")
    assert claim.is_script_reviewable(_shot(store_fixture, shot_id)) is False


def test_not_reviewable_null_status(store_fixture):
    _, shot_id = _seed(store_fixture, script_status=None)
    assert claim.is_script_reviewable(_shot(store_fixture, shot_id)) is False


def test_not_reviewable_superseded(store_fixture):
    _, shot_id = _seed(store_fixture, status="superseded")
    assert claim.is_script_reviewable(_shot(store_fixture, shot_id)) is False


def test_not_reviewable_without_text(store_fixture):
    _, shot_id = _seed(store_fixture, narration="", visual_prompt="")
    assert claim.is_script_reviewable(_shot(store_fixture, shot_id)) is False


def test_reviewable_with_only_narration(store_fixture):
    _, shot_id = _seed(store_fixture, narration="only words", visual_prompt="")
    assert claim.is_script_reviewable(_shot(store_fixture, shot_id)) is True


def test_reviewable_with_only_visual_prompt(store_fixture):
    _, shot_id = _seed(store_fixture, narration="", visual_prompt="only image")
    assert claim.is_script_reviewable(_shot(store_fixture, shot_id)) is True


# -- try_claim / release -----------------------------------------------------


def test_first_claim_wins(store_fixture):
    _, shot_id = _seed(store_fixture)
    shot = _shot(store_fixture, shot_id)
    lease = claim.try_claim(store_fixture, shot, "muse-a", now_ts=1000.0)
    assert lease == 1000.0 + 900
    row = _row(store_fixture, shot_id)
    assert row["script_claimed_by"] == "muse-a"
    assert row["script_claim_lease_until"] == lease


def test_second_caller_blocked_while_lease_alive(store_fixture):
    _, shot_id = _seed(store_fixture)
    shot = _shot(store_fixture, shot_id)
    assert claim.try_claim(store_fixture, shot, "muse-a", now_ts=1000.0) is not None
    assert claim.try_claim(store_fixture, shot, "muse-b", now_ts=1100.0) is None
    assert _row(store_fixture, shot_id)["script_claimed_by"] == "muse-a"


def test_second_caller_wins_after_expiry(store_fixture):
    _, shot_id = _seed(store_fixture)
    shot = _shot(store_fixture, shot_id)
    assert claim.try_claim(store_fixture, shot, "muse-a", now_ts=1000.0) is not None
    # lease ran out at 1900; 2000 is past it
    lease = claim.try_claim(store_fixture, shot, "muse-b", now_ts=2000.0)
    assert lease == 2000.0 + 900
    assert _row(store_fixture, shot_id)["script_claimed_by"] == "muse-b"


def test_same_caller_reclaim_extends_lease(store_fixture):
    _, shot_id = _seed(store_fixture)
    shot = _shot(store_fixture, shot_id)
    first = claim.try_claim(store_fixture, shot, "muse-a", now_ts=1000.0)
    second = claim.try_claim(store_fixture, shot, "muse-a", now_ts=1500.0)
    assert first is not None and second is not None
    assert second > first
    assert _row(store_fixture, shot_id)["script_claim_lease_until"] == second


def test_release_by_holder_clears_columns(store_fixture):
    _, shot_id = _seed(store_fixture)
    shot = _shot(store_fixture, shot_id)
    assert claim.try_claim(store_fixture, shot, "muse-a", now_ts=1000.0) is not None
    assert claim.release(store_fixture, shot_id, "muse-a") is True
    row = _row(store_fixture, shot_id)
    assert row["script_claimed_by"] is None
    assert row["script_claim_lease_until"] is None


def test_release_by_non_holder_changes_nothing(store_fixture):
    _, shot_id = _seed(store_fixture)
    shot = _shot(store_fixture, shot_id)
    lease = claim.try_claim(store_fixture, shot, "muse-a", now_ts=1000.0)
    assert claim.release(store_fixture, shot_id, "muse-b") is False
    row = _row(store_fixture, shot_id)
    assert row["script_claimed_by"] == "muse-a"
    assert row["script_claim_lease_until"] == lease


def test_claim_does_not_touch_gate_state(store_fixture):
    _, shot_id = _seed(
        store_fixture, script_status="pending_review", script_review_round=3
    )
    shot = _shot(store_fixture, shot_id)
    assert claim.try_claim(store_fixture, shot, "muse-a", now_ts=1000.0) is not None
    row = _row(store_fixture, shot_id)
    assert row["script_status"] == "pending_review"
    assert row["script_review_round"] == 3


# -- script_lease_sec (env) --------------------------------------------------


def test_lease_default(monkeypatch):
    monkeypatch.delenv("SCRIPT_CLAIM_LEASE_SEC", raising=False)
    assert claim.script_lease_sec() == 900


def test_lease_env_override(monkeypatch):
    monkeypatch.setenv("SCRIPT_CLAIM_LEASE_SEC", "1200")
    assert claim.script_lease_sec() == 1200


def test_lease_env_malformed_falls_back(monkeypatch):
    monkeypatch.setenv("SCRIPT_CLAIM_LEASE_SEC", "not-a-number")
    assert claim.script_lease_sec() == 900


def test_lease_env_clamped_low(monkeypatch):
    monkeypatch.setenv("SCRIPT_CLAIM_LEASE_SEC", "10")
    assert claim.script_lease_sec() == 60


def test_lease_env_clamped_high(monkeypatch):
    monkeypatch.setenv("SCRIPT_CLAIM_LEASE_SEC", "99999")
    assert claim.script_lease_sec() == 7200
