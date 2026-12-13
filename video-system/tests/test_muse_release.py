"""Nhả claim tường minh: `blocked` hoặc `release=true`, KHÔNG phải `idle`.

Bug gốc: heartbeat `idle/blocked` chỉ nhả claim trong bảng `shots`
(`board.release_claims_for_actor`). Claim trên `topic_signals`,
`script_factory_jobs`, `shadow_prompt_tasks` không bao giờ được nhả — một con
bỏ việc vẫn ghim signal tới hết lease.

Cái bẫy phải khoá bằng test: đừng "sửa" bằng cách nhả ở `idle`. Đo trên prod
2026-12-13, `muse-05` gửi `idle` **4 giây sau khi vừa nhận việc** — `idle` là
keepalive với agent đó. Nhả ở `idle` là giật việc khỏi tay con đang làm.
"""
from __future__ import annotations

import time
import uuid

import pytest

from backend.app import service_muse_visit as visit


def _signal(store, *, claimed_by=None, lease=None, status="new"):
    sig_id = f"sig_{uuid.uuid4().hex[:8]}"
    store.execute(
        "INSERT INTO topic_signals (id, source_kind, source_name, title, title_norm,"
        " url, style_profile, status, claimed_by, claim_lease_until, created_at,"
        " updated_at, priority_score) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (sig_id, "rss", "test", "Release test", "release test",
         "https://example.test/r", "3d_exploded", status, claimed_by, lease,
         time.time(), time.time(), 1.5),
    )
    return sig_id


def _job(store, *, claimed_by=None, lease=None, stage="needs_critique"):
    from backend.app import service_script_factory as factory

    factory.ensure(store)
    job_id = f"sfj_{uuid.uuid4().hex[:8]}"
    store.execute(
        "INSERT INTO script_factory_jobs (id, proposal_id, title, style_profile,"
        " language, target_seconds, stage, claimed_by, claim_lease_until,"
        " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (job_id, f"prop_{uuid.uuid4().hex[:8]}", "Release", "3d_exploded", "en",
         900.0, stage, claimed_by, lease, time.time(), time.time()),
    )
    return job_id


def _muse(store, monkeypatch, name=None):
    import os

    from backend.app.main import auth

    name = name or f"muse-rel-{uuid.uuid4().hex[:6]}"
    store.execute(
        "INSERT INTO muse_identities (id,name,code_hash,scope,active,created_at) "
        "VALUES (?,?,?,?,1,?)",
        (f"mus_{uuid.uuid4().hex[:8]}", name, uuid.uuid4().hex, "ingest", 1.0),
    )
    monkeypatch.setenv("VIDEO_API_KEYS",
                       f"{os.environ.get('VIDEO_API_KEYS', '')},{name}:ingest")
    monkeypatch.setitem(auth.keys, name, "ingest")
    from backend.app import service_preflight as pf
    pf.ack(store, name, dict(pf.REQUIRED))
    return name


def _holder(store, table, row_id):
    return store.query_one(
        f"SELECT claimed_by, claim_lease_until FROM {table} WHERE id=?", (row_id,))


@pytest.fixture()
def clean(store_fixture):
    from backend.app import service_script_factory as factory

    factory.ensure(store_fixture)

    def wipe():
        for sql in ("DELETE FROM topic_signals", "DELETE FROM script_factory_jobs"):
            try:
                store_fixture.execute(sql)
            except Exception:  # noqa: BLE001
                pass
    wipe()
    yield store_fixture
    wipe()


def _hb(client, name, body):
    return client.post("/api/v1/muse/heartbeat", json=body,
                       headers={"Authorization": f"Bearer {name}"})


def test_blocked_releases_signal(client, clean, monkeypatch):
    name = _muse(clean, monkeypatch)
    sig_id = _signal(clean, claimed_by=name, lease=time.time() + 600)

    r = _hb(client, name, {"state": "blocked", "note": "kẹt"})

    assert r.status_code == 200, r.text
    assert r.json()["released_work"]["signals"] == 1
    assert _holder(clean, "topic_signals", sig_id)["claimed_by"] is None


def test_idle_does_NOT_release_signal(client, clean, monkeypatch):
    """Chống hồi quy quan trọng nhất: `idle` là keepalive, không phải "đã xong"."""
    name = _muse(clean, monkeypatch)
    lease = time.time() + 600
    sig_id = _signal(clean, claimed_by=name, lease=lease)

    r = _hb(client, name, {"state": "idle"})

    assert r.status_code == 200, r.text
    row = _holder(clean, "topic_signals", sig_id)
    assert row["claimed_by"] == name, "idle đã giật mất việc đang làm"
    assert row["claim_lease_until"] == pytest.approx(lease, abs=1.0)


def test_explicit_release_flag_works_with_idle(client, clean, monkeypatch):
    name = _muse(clean, monkeypatch)
    sig_id = _signal(clean, claimed_by=name, lease=time.time() + 600)

    r = _hb(client, name, {"state": "idle", "release": True})

    assert r.status_code == 200, r.text
    assert r.json()["released_work"]["signals"] == 1
    assert _holder(clean, "topic_signals", sig_id)["claimed_by"] is None


def test_other_muse_claims_untouched(client, clean, monkeypatch):
    me = _muse(clean, monkeypatch)
    other = _muse(clean, monkeypatch)
    mine = _signal(clean, claimed_by=me, lease=time.time() + 600)
    theirs = _signal(clean, claimed_by=other, lease=time.time() + 600)

    r = _hb(client, me, {"state": "blocked"})

    assert r.status_code == 200, r.text
    assert _holder(clean, "topic_signals", mine)["claimed_by"] is None
    assert _holder(clean, "topic_signals", theirs)["claimed_by"] == other


def test_factory_job_released_too(client, clean, monkeypatch):
    """Không chỉ signal — factory job cũng là việc bị ghim."""
    name = _muse(clean, monkeypatch)
    job_id = _job(clean, claimed_by=name, lease=time.time() + 600)

    r = _hb(client, name, {"state": "blocked"})

    assert r.status_code == 200, r.text
    assert r.json()["released_work"]["factory_jobs"] == 1
    assert _holder(clean, "script_factory_jobs", job_id)["claimed_by"] is None


def test_release_held_counts_only_own_rows(client, clean, monkeypatch):
    name = _muse(clean, monkeypatch)
    _signal(clean, claimed_by=name, lease=time.time() + 600)
    _signal(clean, claimed_by=name, lease=time.time() + 600)
    # Signal đã 'proposed' không phải việc đang giữ — không được đếm.
    _signal(clean, claimed_by=name, lease=time.time() + 600, status="proposed")

    counts = visit.release_held(clean, name)

    assert counts["signals"] == 2
    assert counts["total"] == 2
