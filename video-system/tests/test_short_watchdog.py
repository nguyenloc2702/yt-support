"""Unit tests for the stuck-short watchdog.

The store is the app-global one from conftest; each test wipes `shorts` first so
rows cannot leak between cases.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from backend.app import service_short_watchdog as wd


@pytest.fixture(autouse=True)
def _clean_shorts(store_fixture):
    store_fixture.execute("DELETE FROM shorts")
    yield
    store_fixture.execute("DELETE FROM shorts")


def _insert(store, sid: str, status: str, age_h: float, *,
            updated: bool = True) -> None:
    """Insert a short whose liveness timestamp is `age_h` hours in the past."""
    created = time.time() - age_h * 3600
    updated_at = created if updated else None
    store.execute(
        "INSERT INTO shorts (id, mode, lang, title, status, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (sid, "news", "vi", "t", status, created, updated_at),
    )


def _row(store, sid: str) -> dict:
    return store.query_one(
        "SELECT status, error_detail, updated_at FROM shorts WHERE id=?", (sid,)
    )


# 1. queued past TTL -> failed with a reason carrying the old status and age.
def test_queued_past_ttl_is_closed(store_fixture):
    # TTL `queued` = 180 phút, không phải 60: short xếp hàng chờ worker rảnh
    # không bump `updated_at`, nên hàng đợi chậm 2h trông y hệt short chết.
    _insert(store_fixture, "sho_q_old", "queued", 4.0)  # 4h > 180m
    res = wd.close_stuck(store_fixture, apply=True)

    assert [c["short_id"] for c in res["closed"]] == ["sho_q_old"]
    row = _row(store_fixture, "sho_q_old")
    assert row["status"] == "failed"
    assert "queued" in row["error_detail"]
    assert "4.0h" in row["error_detail"]
    assert "(TTL 180m)" in row["error_detail"]
    # one JSON line per closed short
    recs = [
        json.loads(x)
        for x in Path(res["log_path"]).read_text(encoding="utf-8").splitlines()
    ]
    assert recs[-1]["short_id"] == "sho_q_old"


def test_queued_two_hours_is_not_stuck(store_fixture):
    """Hàng đợi chậm 2h là bình thường — không được giết short khoẻ."""
    _insert(store_fixture, "sho_q_waiting", "queued", 2.0)
    res = wd.close_stuck(store_fixture, apply=True)
    assert res["closed"] == []
    assert _row(store_fixture, "sho_q_waiting")["status"] == "queued"


# 2. producing inside TTL -> untouched (dry-run changes nothing either).
def test_producing_within_ttl_untouched(store_fixture):
    _insert(store_fixture, "sho_p_live", "producing", 1.0)  # 1h < 120m

    dry = wd.close_stuck(store_fixture)  # dry-run is the default
    assert dry["stuck"] == [] and dry["closed"] == []
    assert _row(store_fixture, "sho_p_live")["status"] == "producing"

    wd.close_stuck(store_fixture, apply=True)
    row = _row(store_fixture, "sho_p_live")
    assert row["status"] == "producing"
    assert row["error_detail"] is None


# 3. scripted past 24h -> closed.
def test_scripted_past_24h_closed(store_fixture):
    _insert(store_fixture, "sho_s_old", "scripted", 25.0)
    res = wd.close_stuck(store_fixture, apply=True)

    assert [c["short_id"] for c in res["closed"]] == ["sho_s_old"]
    row = _row(store_fixture, "sho_s_old")
    assert row["status"] == "failed"
    assert "scripted" in row["error_detail"]
    assert "(TTL 1440m)" in row["error_detail"]


# 4. draft/ready/failed/cancelled are never touched, however old.
def test_terminal_and_draft_never_touched(store_fixture):
    for sid, status in (
        ("sho_draft", "draft"),
        ("sho_ready", "ready"),
        ("sho_failed", "failed"),
        ("sho_cancelled", "cancelled"),
    ):
        _insert(store_fixture, sid, status, 5000.0)

    res = wd.close_stuck(store_fixture, apply=True)
    assert res["stuck"] == [] and res["closed"] == []
    for sid, status in (
        ("sho_draft", "draft"),
        ("sho_ready", "ready"),
        ("sho_failed", "failed"),
        ("sho_cancelled", "cancelled"),
    ):
        assert _row(store_fixture, sid)["status"] == status

    # decide() itself refuses anything outside the non-terminal set
    ttls = wd.ttls_from_env()
    for status in ("draft", "ready", "failed", "cancelled"):
        assert wd.decide(status, 10 ** 9, ttls) is None


# 5. idempotent: the second apply has nothing left to close.
def test_second_run_closes_nothing(store_fixture):
    _insert(store_fixture, "sho_once", "queued", 3.0)

    first = wd.close_stuck(store_fixture, apply=True)
    assert [c["short_id"] for c in first["closed"]] == ["sho_once"]
    detail = _row(store_fixture, "sho_once")["error_detail"]

    second = wd.close_stuck(store_fixture, apply=True)
    assert second["stuck"] == []
    assert second["closed"] == []
    assert _row(store_fixture, "sho_once")["error_detail"] == detail


# 6. env override is honoured.
def test_env_ttl_override(store_fixture, monkeypatch):
    monkeypatch.setenv("SHORT_TTL_QUEUED_MIN", "1")
    ttls = wd.ttls_from_env()
    assert ttls["queued"] == 60

    _insert(store_fixture, "sho_q_over", "queued", 2 / 60)   # 2 minutes
    _insert(store_fixture, "sho_q_fresh", "queued", 30 / 3600)  # 30 seconds

    res = wd.close_stuck(store_fixture, apply=True)
    assert [c["short_id"] for c in res["closed"]] == ["sho_q_over"]
    assert _row(store_fixture, "sho_q_over")["status"] == "failed"
    assert "(TTL 1m)" in _row(store_fixture, "sho_q_over")["error_detail"]
    assert _row(store_fixture, "sho_q_fresh")["status"] == "queued"


# 7. decide() boundary: TTL is inclusive.
def test_decide_boundary():
    ttls = {"queued": 3600}
    assert wd.decide("queued", 3600 - 1, ttls) is None
    assert wd.decide("queued", 3600, ttls) is None  # exactly at TTL: not yet
    reason = wd.decide("queued", 3600 + 1, ttls)
    assert reason is not None
    assert "queued" in reason and "(TTL 60m)" in reason
