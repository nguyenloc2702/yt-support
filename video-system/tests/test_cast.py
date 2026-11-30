"""Unit tests for the cast lock + character sheet gate (`service_cast`).

Direct-SQL seeding (no HTTP): this module is pure business logic. Every test
gets its own item so the process-global store never bleeds between tests.
"""
from __future__ import annotations

import uuid

import pytest

from backend.app import service_cast as gate

LONG_REASON = (
    "The face drifts from the locked cast: jawline, hairline and eye spacing "
    "are all wrong. " * 2
)


# -- helpers -----------------------------------------------------------------
def _item(store) -> str:
    item_id = f"itm_cast_{uuid.uuid4().hex[:12]}"
    store.execute(
        "INSERT INTO items (id,title,type,status,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?)",
        (item_id, "cast test", "todo", "draft", 1.0, 1.0),
    )
    return item_id


def _default_cast() -> list[dict]:
    return [
        {"name": "Alice", "role": "main", "brief": "lead detective"},
        {"name": "Bob", "role": "supporting"},
    ]


def _set(store, item_id: str, chars: list[dict] | None = None) -> dict:
    return gate.set_cast(
        store, item_id, _default_cast() if chars is None else chars, "owner"
    )


def _locked(store) -> str:
    item_id = _item(store)
    _set(store, item_id)
    gate.lock_cast(store, item_id, "owner")
    return item_id


def _upload(
    store, item_id: str, name: str = "Alice", ref: str = "ast_1",
    drawn_by: str | None = "drawer",
) -> dict:
    return gate.upsert_sheet(
        store, item_id, name, reference_asset_id=ref, drawn_by=drawn_by
    )


def _approve(store, item_id: str, who: str, name: str = "Alice") -> dict:
    return gate.submit_review(
        store, item_id, name, who, {"verdict": "approve"}
    )


def _reject_body(**over) -> dict:
    body = {
        "verdict": "reject",
        "defect_code": "IDENTITY_DRIFT",
        "reason": LONG_REASON,
    }
    body.update(over)
    return body


def _sheet(store, item_id: str, name: str = "Alice") -> dict:
    row = store.query_one(
        "SELECT * FROM character_sheets WHERE item_id=? AND name=? "
        "ORDER BY version DESC LIMIT 1",
        (item_id, name),
    )
    assert row is not None
    return row


def _review_count(store, item_id: str, name: str = "Alice") -> int:
    row = store.query_one(
        "SELECT COUNT(*) AS c FROM character_reviews "
        "WHERE item_id=? AND character_name=?",
        (item_id, name),
    )
    return int((row or {}).get("c") or 0)


# -- 1. set_cast / lock ------------------------------------------------------
def test_set_cast_before_lock_and_rejected_after(store_fixture):
    store = store_fixture
    item_id = _item(store)

    state = _set(store, item_id)
    assert state["locked"] is False
    assert [c["name"] for c in state["characters"]] == ["Alice", "Bob"]
    assert state["characters"][0]["role"] == "main"

    gate.lock_cast(store, item_id, "owner")

    with pytest.raises(gate.CastError) as err:
        _set(store, item_id)
    assert err.value.status_code == 409
    assert err.value.code == "cast_locked"


def test_set_cast_validation(store_fixture):
    store = store_fixture

    item = _item(store)
    with pytest.raises(gate.CastError) as dup:
        _set(store, item, [{"name": "Ann"}, {"name": "Ann"}])
    assert dup.value.status_code == 422
    assert dup.value.code == "duplicate_character"

    item = _item(store)
    with pytest.raises(gate.CastError) as role:
        _set(store, item, [{"name": "Ann", "role": "wizard"}])
    assert role.value.status_code == 422
    assert role.value.code == "invalid_role"

    item = _item(store)
    with pytest.raises(gate.CastError) as two_main:
        _set(
            store,
            item,
            [{"name": "Ann", "role": "main"}, {"name": "Ben", "role": "main"}],
        )
    assert two_main.value.status_code == 422
    assert two_main.value.code == "multiple_main"


def test_lock_cast_rules_and_idempotent(store_fixture):
    store = store_fixture

    item = _item(store)
    _set(store, item, [])
    with pytest.raises(gate.CastError) as empty:
        gate.lock_cast(store, item, "owner")
    assert empty.value.status_code == 422
    assert empty.value.code == "cast_empty"

    item = _item(store)
    _set(store, item, [{"name": "Ann", "role": "supporting"}])
    with pytest.raises(gate.CastError) as no_main:
        gate.lock_cast(store, item, "owner")
    assert no_main.value.status_code == 422
    assert no_main.value.code == "no_main_character"

    item = _item(store)
    _set(store, item)
    first = gate.lock_cast(store, item, "owner")
    second = gate.lock_cast(store, item, "someone-else")
    assert first["locked"] is True
    assert second["locked"] is True
    assert first["locked_at"] == second["locked_at"]
    assert second["locked_by"] == "owner"


# -- 2. upsert_sheet ---------------------------------------------------------
def test_upsert_requires_lock_and_known_name(store_fixture):
    store = store_fixture

    item = _item(store)
    _set(store, item)
    with pytest.raises(gate.CastError) as unlocked:
        _upload(store, item)
    assert unlocked.value.status_code == 409
    assert unlocked.value.code == "cast_not_locked"

    item = _locked(store)
    with pytest.raises(gate.CastError) as unknown:
        _upload(store, item, name="Ghost")
    assert unknown.value.status_code == 404
    assert unknown.value.code == "unknown_character"


def test_upload_opens_pending_with_zero_approvals(store_fixture):
    store = store_fixture
    item_id = _locked(store)

    sheet = _upload(store, item_id, ref="ast_hero", drawn_by="drawer")

    assert sheet["status"] == "pending_review"
    assert sheet["drawn_by"] == "drawer"
    assert sheet["reference_asset_id"] == "ast_hero"
    assert sheet["hash"]
    assert sheet["approvals"] == 0
    assert sheet["sheet_round"] == 1


# -- 3. approvals ------------------------------------------------------------
def test_two_approvals_close_sheet(store_fixture):
    store = store_fixture
    item_id = _locked(store)
    _upload(store, item_id)

    first = _approve(store, item_id, "rev1")
    assert first["sheet"]["status"] == "pending_review"
    assert first["sheet"]["approvals"] == 1
    assert first["gate_closed"] is False

    second = _approve(store, item_id, "rev2")
    assert second["sheet"]["status"] == "approved"
    assert second["sheet"]["approvals"] == 2
    assert second["gate_closed"] is True

    row = _sheet(store, item_id)
    assert row["status"] == "approved"
    assert row["approved_by"] == "rev2"
    assert row["approved_at"] is not None


def test_duplicate_review_and_vote_after_close(store_fixture):
    store = store_fixture

    item = _locked(store)
    _upload(store, item)
    _approve(store, item, "rev1")
    with pytest.raises(gate.CastError) as dup:
        _approve(store, item, "rev1")
    assert dup.value.status_code == 409
    assert dup.value.code == "already_reviewed"

    item = _locked(store)
    _upload(store, item)
    _approve(store, item, "rev1")
    _approve(store, item, "rev2")
    with pytest.raises(gate.CastError) as closed:
        _approve(store, item, "rev3")
    assert closed.value.status_code == 409
    assert closed.value.code == "gate_closed"


# -- 4. reject path ----------------------------------------------------------
def test_short_reject_is_atomic(store_fixture):
    store = store_fixture
    item_id = _locked(store)
    _upload(store, item_id)
    _approve(store, item_id, "rev1")

    before = _sheet(store, item_id)
    before_reviews = _review_count(store, item_id)

    with pytest.raises(gate.CastError) as err:
        gate.submit_review(
            store, item_id, "Alice", "rev2", _reject_body(reason="too short")
        )
    assert err.value.status_code == 422
    assert err.value.code == "reject_detail_required"

    after = _sheet(store, item_id)
    assert after["sheet_round"] == before["sheet_round"]
    assert after["status"] == before["status"] == "pending_review"
    assert after["reject_count"] == before["reject_count"]
    assert _review_count(store, item_id) == before_reviews


def test_valid_reject_kills_round(store_fixture):
    store = store_fixture
    item_id = _locked(store)
    _upload(store, item_id)
    _approve(store, item_id, "rev1")

    # Pretend a previous close left an approval stamp, to prove reject clears it.
    sheet_id = _sheet(store, item_id)["id"]
    store.execute(
        "UPDATE character_sheets SET approved_by='stale', approved_at=1.0 WHERE id=?",
        (sheet_id,),
    )

    result = gate.submit_review(
        store, item_id, "Alice", "rev2", _reject_body()
    )
    assert result["sheet"]["status"] == "rejected"
    assert result["gate_closed"] is False

    row = _sheet(store, item_id)
    assert row["status"] == "rejected"
    assert row["sheet_round"] == 2
    assert row["reject_count"] == 1
    assert row["approved_by"] is None
    assert row["approved_at"] is None

    stale = store.query_one(
        "SELECT stale FROM character_reviews WHERE item_id=? AND reviewer='rev1'",
        (item_id,),
    )
    assert stale is not None and bool(stale["stale"]) is True
    assert _review_count(store, item_id) == 2


def test_drawer_cannot_self_review(store_fixture):
    store = store_fixture
    item_id = _locked(store)
    _upload(store, item_id, drawn_by="drawer")

    with pytest.raises(gate.CastError) as err:
        _approve(store, item_id, "drawer")
    assert err.value.status_code == 403
    assert err.value.code == "self_review"


# -- 5. approved_sheets / summary -------------------------------------------
def test_approved_sheets_only_approved_newest(store_fixture):
    store = store_fixture
    item_id = _locked(store)

    _upload(store, item_id, ref="ast_v1")
    _approve(store, item_id, "rev1")
    _approve(store, item_id, "rev2")

    approved = gate.approved_sheets(store, item_id)
    assert "Alice" in approved
    assert approved["Alice"]["version"] == 1
    assert "Bob" not in approved  # still a draft placeholder

    # New image → new version, pending: the old approved v1 is still the one.
    _upload(store, item_id, ref="ast_v2")
    approved = gate.approved_sheets(store, item_id)
    assert approved["Alice"]["version"] == 1

    # Approve the new image → newest version wins.
    _approve(store, item_id, "rev3")
    _approve(store, item_id, "rev4")
    approved = gate.approved_sheets(store, item_id)
    assert approved["Alice"]["version"] == 2
    assert approved["Alice"]["reference_asset_id"] == "ast_v2"


def test_summary_all_approved(store_fixture):
    store = store_fixture
    item_id = _locked(store)

    assert gate.summary(store, item_id)["all_approved"] is False

    _upload(store, item_id, name="Alice", ref="ast_a")
    _upload(store, item_id, name="Bob", ref="ast_b")
    for who in ("rev1", "rev2"):
        _approve(store, item_id, who, name="Alice")
    # Bob still pending → not all approved.
    partial = gate.summary(store, item_id)
    assert partial["all_approved"] is False
    assert partial["main_count"] == 1
    assert partial["locked"] is True

    for who in ("rev3", "rev4"):
        _approve(store, item_id, who, name="Bob")

    done = gate.summary(store, item_id)
    assert done["all_approved"] is True
    statuses = {c["name"]: c["sheet_status"] for c in done["characters"]}
    assert statuses == {"Alice": "approved", "Bob": "approved"}
