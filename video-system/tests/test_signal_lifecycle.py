"""Vòng đời topic_signals: propose → proposed, reject → rejected, expire → new.

Kiểm tra đúng lỗ hổng đã thấy trên prod: 389 signal status='new', 0 in_production,
0 có proposal_id — nghĩa là signal không bao giờ được đóng khi proposal chết.
"""
from __future__ import annotations

import pytest

from backend.app import service_proposals as prop_mod
from backend.app import service_script_factory as sf
from backend.app.store import SQLiteStore, new_id


@pytest.fixture()
def store(tmp_path):
    st = SQLiteStore(tmp_path / "signals.db")
    sf.ensure(st)
    return st


def _signal(store, title="Why NASA Must Destroy a $150B Station", **over):
    body = {
        "source_kind": "primary_feed",
        "source_name": "NASA",
        "title": title,
        "url": f"https://nasa.gov/{new_id('u')}",
        "style_profile": "3d_exploded",
    }
    body.update(over)
    return sf.ingest_signals(store, [body])["signals"][0]


def _proposal_body(title, signal_id):
    return {
        "title": title,
        "hook": "In 2030 humanity crashes its greatest machine into the ocean.",
        "mode": "news",
        "lang": "en",
        "target_seconds": 60,
        "signal_id": signal_id,
    }


def _sig(store, sig_id):
    return store.query_one("SELECT * FROM topic_signals WHERE id=?", (sig_id,))


def test_propose_closes_signal(store):
    sig = _signal(store)
    svc = prop_mod.ProposalService(store)
    out = svc.create_proposal("muse-01", _proposal_body("ISS Death", sig["id"]))
    assert out["deduped"] is False
    pid = out["proposal"]["id"]
    row = _sig(store, sig["id"])
    assert row["status"] == "proposed"
    assert row["proposal_id"] == pid
    assert row["claimed_by"] is None
    assert row["claim_lease_until"] is None


def test_second_propose_on_same_signal_is_refused(store):
    sig = _signal(store)
    svc = prop_mod.ProposalService(store)
    first = svc.create_proposal("muse-01", _proposal_body("ISS Death", sig["id"]))
    pid = first["proposal"]["id"]

    with pytest.raises(prop_mod.ProposalError) as e:
        svc.create_proposal("muse-02", _proposal_body("Completely different title", sig["id"]))
    assert e.value.status_code == 409
    assert e.value.code == "signal_taken"

    # Rollback: chỉ có 1 proposal, signal vẫn trỏ proposal đầu.
    assert store.query_one("SELECT COUNT(*) c FROM muse_proposals")["c"] == 1
    assert _sig(store, sig["id"])["proposal_id"] == pid


def test_reject_closes_signal_and_is_idempotent(store):
    sig = _signal(store)
    svc = prop_mod.ProposalService(store)
    pid = svc.create_proposal("muse-01", _proposal_body("ISS Death", sig["id"]))["proposal"]["id"]

    svc.reject_proposal(pid, reason="not good enough")
    row = _sig(store, sig["id"])
    assert row["status"] == "rejected"
    assert row["proposal_id"] == pid  # giữ để audit
    assert row["claimed_by"] is None

    # Gọi lại không raise, signal vẫn rejected.
    again = svc.reject_proposal(pid, reason="again")
    assert again["status"] == "rejected"
    assert _sig(store, sig["id"])["status"] == "rejected"


def test_expired_releases_signal_back_to_new(store):
    sig = _signal(store)
    svc = prop_mod.ProposalService(store)
    pid = svc.create_proposal("muse-01", _proposal_body("ISS Death", sig["id"]))["proposal"]["id"]

    # Ép proposal sang awaiting_owner đã quá hạn chờ (mặc định 12h).
    store.execute(
        "UPDATE muse_proposals SET status='awaiting_owner', decided_at=? WHERE id=?",
        (prop_mod.now() - 48 * 3600, pid),
    )
    res = svc.expire_stale()
    assert res["expired"] == 1
    assert svc.get_proposal(pid)["status"] == "expired"
    row = _sig(store, sig["id"])
    assert row["status"] == "new"
    assert row["proposal_id"] is None
    assert row["claimed_by"] is None


def test_next_signal_never_returns_rejected_or_proposed(store):
    rejected = _signal(store, title="Rejected topic")
    proposed = _signal(store, title="Proposed topic")
    fresh = _signal(store, title="Fresh topic")

    svc = prop_mod.ProposalService(store)
    pid = svc.create_proposal("muse-01", _proposal_body("Proposed topic", proposed["id"]))["proposal"]["id"]
    svc.create_proposal("muse-02", _proposal_body("Rejected topic", rejected["id"]))
    rid = store.query_one(
        "SELECT id FROM muse_proposals WHERE title_norm=?", (prop_mod._normalize_title("Rejected topic"),)
    )["id"]
    svc.reject_proposal(rid)

    assert _sig(store, rejected["id"])["status"] == "rejected"
    assert _sig(store, proposed["id"])["status"] == "proposed"
    assert _sig(store, proposed["id"])["proposal_id"] == pid

    seen = []
    for who in ("muse-a", "muse-b", "muse-c"):
        task = sf.next_factory_task(store, who)
        if task and task["reason"] == "signal_pitch":
            seen.append(task["script_factory"]["signal"]["id"])
    assert fresh["id"] in seen
    assert rejected["id"] not in seen
    assert proposed["id"] not in seen
