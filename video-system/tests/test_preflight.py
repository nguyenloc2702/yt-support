"""Preflight gate: thieu ack dung version thi khong duoc nhan viec/upload."""
from __future__ import annotations

import time

import pytest

from backend.app import service_preflight as pf
from backend.app.store import SQLiteStore


@pytest.fixture()
def store(tmp_path):
    return SQLiteStore(tmp_path / "preflight.db")


def test_missing_ack_blocks(store):
    st = pf.status(store, "muse-01")
    assert st["ok"] is False
    assert set(st["missing"]) == set(pf.REQUIRED)
    with pytest.raises(pf.PreflightError) as e:
        pf.require(store, "muse-01")
    assert e.value.status_code == 428
    assert e.value.code == "preflight_required"


def test_wrong_version_rejected(store):
    body = dict(pf.REQUIRED)
    body["read_sop"] = "ops/muse-sop.md@v1"
    with pytest.raises(pf.PreflightError) as e:
        pf.ack(store, "muse-01", body)
    assert e.value.status_code == 422
    assert e.value.code == "invalid_preflight"
    assert pf.status(store, "muse-01")["ok"] is False


def test_correct_ack_passes_and_expires(store):
    st = pf.ack(store, "muse-01", dict(pf.REQUIRED))
    assert st["ok"] is True
    assert st["missing"] == []
    assert pf.require(store, "muse-01")["ok"] is True

    # Het han -> phai ack lai.
    store.execute(
        "UPDATE muse_preflight SET expires_at=? WHERE identity=?",
        (time.time() - 1, "muse-01"),
    )
    st2 = pf.status(store, "muse-01")
    assert st2["ok"] is False
    assert set(st2["missing"]) == set(pf.REQUIRED)


def test_playbook_v2_single_line_ack(store):
    st = pf.ack(store, "muse-02", {"playbook": pf.PLAYBOOK_V2})
    assert st["ok"] is True
    assert st["playbook"] == pf.PLAYBOOK_V2
    assert st["missing"] == []
