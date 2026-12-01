"""Tests — global work dispatch (`service_work_dispatch.next_work`).

The property that matters most is **no claim leak**: `board.next_shot` claims
the shot it returns, so a dispatcher that probes several jobs and then picks one
would leave every other probed shot locked for a full lease (20 min). Test 2
proves a successful call creates exactly one claim and leaves the losing jobs
untouched.

Setup uses the real HTTP API (items → shots/import) and the module-level
`board` singleton from `main.py`, so the real dispatch path is exercised. The
store is process-global; a fixture resets every item this file creates to
`completed` so tests cannot bleed into each other or into other files.
"""
from __future__ import annotations

import pytest

from backend.app import service_flags
from backend.app.main import board
from backend.app.service_work_dispatch import MAX_PROBE, next_work

CALLER = "muse-1"


def _claimed_count(store) -> int:
    row = store.query_one("SELECT COUNT(*) AS c FROM shots WHERE claimed_by IS NOT NULL")
    return int(row["c"])


@pytest.fixture()
def make_job(
    client, ingest, wav_file, make_item_fn, import_payload_factory, store_fixture
):
    """Create an item (+ `count` imported shots) and pin its status/updated_at."""
    created: list[str] = []

    def _make(
        count: int = 2,
        title: str = "dispatch",
        status: str = "todo",
        updated_at: float | None = None,
        enabled: bool = True,
    ) -> str:
        item_id = make_item_fn(title)
        created.append(item_id)
        if count:
            payload = import_payload_factory(count=count, duration=8.0 * count, seg=8.0)
            payload["audio"]["file_path"] = str(
                wav_file(8.0 * count, name=f"{item_id}.wav")
            )
            r = client.post(
                f"/api/v1/items/{item_id}/shots/import", headers=ingest, json=payload
            )
            assert r.status_code == 201, r.text
        if updated_at is None:
            updated_at = 1000.0 + len(created)
        # Bật sản xuất TRƯỚC khi đổi status: set_enabled từ chối item đã deleted.
        # Mặc định bật vì các test dưới đây kiểm logic dispatch, không kiểm công
        # tắc. Test công tắc nằm ở test_production_queue.py.
        if enabled:
            from backend.app import service_production_queue as _q
            _q.set_enabled(store_fixture, item_id, True, "test", force=True)
        store_fixture.execute(
            "UPDATE items SET status=?, updated_at=? WHERE id=?",
            (status, updated_at, item_id),
        )
        return item_id

    yield _make
    # Never let this file's jobs leak into later tests (shared store).
    for item_id in created:
        store_fixture.execute(
            "UPDATE items SET status='completed' WHERE id=?", (item_id,)
        )


@pytest.fixture()
def enable_prod(store_fixture):
    """Bật sản xuất cho job — mặc định TẮT, muse chỉ nhận job đã bật."""
    from backend.app import service_production_queue as q

    def _enable(*item_ids: str) -> None:
        for i in item_ids:
            q.set_enabled(store_fixture, i, True, "test")
    return _enable


@pytest.fixture()
def enable_prod(store_fixture):
    """Bật sản xuất cho job — mặc định TẮT, muse chỉ nhận job đã bật."""
    from backend.app import service_production_queue as q

    def _enable(*item_ids: str) -> None:
        for i in item_ids:
            q.set_enabled(store_fixture, i, True, "test")
    return _enable


@pytest.fixture()
def frozen(store_fixture):
    service_flags.set_freeze(store_fixture, True, "test", "unit-test freeze")
    yield
    service_flags.set_freeze(store_fixture, False, "test")


# --------------------------------------------------------------------------
# 1 — one job with empty shots: returns work, claimed, item_id set
# --------------------------------------------------------------------------
def test_single_empty_job_returns_shot(make_job, store_fixture, approve_keyframes,
                                       enable_prod):
    job = make_job(count=2, title="solo", updated_at=0.0)
    approve_keyframes(job)

    out = next_work(store_fixture, board, CALLER)

    assert out["shot"] is not None
    assert out["reason"] == "empty_ready"
    assert out["item_id"] == job
    assert out["claim_lease_until"] is not None
    assert out["candidates"] >= 1


# --------------------------------------------------------------------------
# 2 — no claim leak: exactly one claim, losing job's shots stay free
# --------------------------------------------------------------------------
def test_successful_call_claims_exactly_one_shot(make_job, store_fixture,
                                                approve_keyframes):
    older = make_job(count=2, title="leak-older", updated_at=100.0)
    newer = make_job(count=2, title="leak-newer", updated_at=200.0)
    approve_keyframes(older)
    approve_keyframes(newer)

    before = _claimed_count(store_fixture)
    out = next_work(store_fixture, board, CALLER, item_ids=[older, newer])

    assert out["shot"] is not None
    assert out["item_id"] == older
    # Exactly one new claim in the whole DB — the winning shot only.
    assert _claimed_count(store_fixture) == before + 1

    won = store_fixture.query(
        "SELECT claimed_by FROM shots WHERE item_id=?", (older,)
    )
    assert sum(1 for r in won if r["claimed_by"]) == 1

    # The job we never got to must be completely untouched.
    lost = store_fixture.query(
        "SELECT claimed_by FROM shots WHERE item_id=?", (newer,)
    )
    assert lost
    assert all(r["claimed_by"] is None for r in lost)


# --------------------------------------------------------------------------
# 3 — fairness: oldest updated_at wins, regardless of creation order
# --------------------------------------------------------------------------
def test_first_enabled_job_wins_fifo(make_job, store_fixture):
    """Bật nhiều job thì chạy FIFO theo thứ tự bật, không theo updated_at."""
    created_first = make_job(count=1, title="created-first", updated_at=900.0)
    created_second = make_job(count=1, title="created-second", updated_at=50.0)

    out = next_work(
        store_fixture, board, CALLER,
        item_ids=[created_first, created_second],
    )

    assert out["shot"] is not None
    assert out["item_id"] == created_first, "job bật trước phải được chạy trước"


# --------------------------------------------------------------------------
# 4 — every eligible job exhausted → no_work, candidates counts them
# --------------------------------------------------------------------------
def test_all_jobs_exhausted_returns_no_work(make_job, store_fixture):
    a = make_job(count=2, title="exhausted-a", updated_at=100.0)
    b = make_job(count=1, title="exhausted-b", updated_at=200.0)
    for item_id in (a, b):
        store_fixture.execute(
            "UPDATE shots SET status='superseded' WHERE item_id=?", (item_id,)
        )

    out = next_work(store_fixture, board, CALLER, item_ids=[a, b])

    assert out["shot"] is None
    assert out["reason"] == "no_work"
    assert out["item_id"] is None
    assert out["claim_lease_until"] is None
    assert out["candidates"] >= 1


# --------------------------------------------------------------------------
# 5 — frozen: return immediately, claim nothing anywhere
# --------------------------------------------------------------------------
def test_frozen_system_claims_nothing(make_job, store_fixture, frozen):
    job = make_job(count=2, title="frozen-job", updated_at=0.0)

    before = _claimed_count(store_fixture)
    out = next_work(store_fixture, board, CALLER)

    assert out["reason"] == "system_frozen"
    assert out["shot"] is None
    assert _claimed_count(store_fixture) == before


# --------------------------------------------------------------------------
# 6 — item_ids narrowing: only job B considered even though A is older
# --------------------------------------------------------------------------
def test_item_ids_narrowing_returns_requested_job(make_job, store_fixture):
    # a không bật ⇒ chỉ b nằm trong hàng đợi, nên narrowing trỏ b là hợp lệ.
    a = make_job(count=1, title="narrow-a", updated_at=10.0, enabled=False)
    b = make_job(count=1, title="narrow-b", updated_at=20.0)

    out = next_work(store_fixture, board, CALLER, item_ids=[b])

    assert out["shot"] is not None
    assert out["item_id"] == b
    untouched = store_fixture.query(
        "SELECT claimed_by FROM shots WHERE item_id=?", (a,)
    )
    assert all(r["claimed_by"] is None for r in untouched)


# --------------------------------------------------------------------------
# 7 — deleted/completed/unknown ids are never probed
# --------------------------------------------------------------------------
def test_ineligible_and_unknown_items_are_not_probed(make_job, store_fixture):
    live = make_job(count=1, title="live", updated_at=30.0)
    dead = make_job(count=1, title="dead", status="deleted", updated_at=10.0)
    done = make_job(count=1, title="done", status="completed", updated_at=20.0)

    out = next_work(
        store_fixture, board, CALLER,
        item_ids=[dead, done, live, "itm_does_not_exist"],
    )

    assert out["candidates"] == 1, "only the live job is eligible"
    assert out["item_id"] == live
    assert out["shot"] is not None
