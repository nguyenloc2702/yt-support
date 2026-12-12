"""TTL cho job kẹt: needs_owner / needs_revision quá hạn → abandoned."""
from __future__ import annotations

import time

import pytest

from backend.app import service_script_factory as sf
from backend.app.store import SQLiteStore


@pytest.fixture()
def store(tmp_path):
    st = SQLiteStore(tmp_path / "ttl.db")
    sf.ensure(st)
    return st


def _job(store, jid, stage, age_days, item_id=None):
    t = time.time() - age_days * 86400
    store.execute(
        "INSERT INTO script_factory_jobs "
        "(id,proposal_id,title,style_profile,language,target_seconds,stage,item_id,"
        "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (jid, f"prop_{jid}", f"Job {jid}", "3d_exploded", "en", 720, stage, item_id, t, t),
    )


def test_stale_needs_owner_and_needs_revision_abandoned(store):
    _job(store, "j_owner_old", "needs_owner", 10)
    _job(store, "j_rev_old", "needs_revision", 9)
    _job(store, "j_owner_fresh", "needs_owner", 1)
    _job(store, "j_ready", "ready_for_production", 30)

    n = sf.abandon_stale_jobs(store, max_age_days=7)
    assert n == 2

    stages = {
        r["id"]: r["stage"]
        for r in store.query("SELECT id, stage FROM script_factory_jobs")
    }
    assert stages["j_owner_old"] == "abandoned"
    assert stages["j_rev_old"] == "abandoned"
    assert stages["j_owner_fresh"] == "needs_owner"
    assert stages["j_ready"] == "ready_for_production"

    events = store.query(
        "SELECT * FROM events WHERE type='script_job.abandoned' AND actor='janitor'"
    )
    assert len(events) == 2
    import json
    payload = json.loads(events[0]["payload_json"])
    assert payload["previous_stage"] in {"needs_owner", "needs_revision"}
    assert payload["age_days"] > 7

    # Idempotent: chạy lại không còn gì để đóng.
    assert sf.abandon_stale_jobs(store, max_age_days=7) == 0


def test_abandoned_job_does_not_affect_ready_buffer(store):
    _job(store, "j_owner_old", "needs_owner", 10)
    _job(store, "j_ready", "ready_for_production", 1)
    assert sf._ready_buffer_count(store) == 1
    sf.abandon_stale_jobs(store, max_age_days=7)
    # ready vẫn còn, abandoned không bị đếm.
    assert sf._ready_buffer_count(store) == 1
