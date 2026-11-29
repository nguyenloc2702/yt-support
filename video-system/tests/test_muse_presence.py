"""Unit test cho service_muse_presence (plan_muse_ops_v1 mục A).

Gọi thẳng service trên `store_fixture` — không qua HTTP, đây là test hợp đồng
của module. Mỗi test dọn sạch `muse_presence` + `muse_identities` trước/sau để
store process-global không rò row sang test khác.
"""
from __future__ import annotations

import pytest

from backend.app import service_muse_presence as presence
from backend.app.service_muse_presence import (
    DEFAULT_STALE_SEC,
    PresenceError,
    heartbeat,
    live_muses,
)

BASE_TS = 10_000.0


def _add_identity(store, name, scope="ingest", active=1, last_login_at=None):
    store.execute(
        "INSERT INTO muse_identities"
        " (id, name, code_hash, scope, active, created_at, last_login_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (f"mus_{name}", name, f"hash_{name}", scope, active, 0.0, last_login_at),
    )


def _add_presence(store, name, state="idle", last_seen=BASE_TS,
                  item_id=None, shot_index=None, note=None):
    store.execute(
        "INSERT INTO muse_presence"
        " (identity, state, item_id, shot_index, note, last_seen)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (name, state, item_id, shot_index, note, last_seen),
    )


def _count_presence(store, name=None):
    if name is None:
        return len(store.query("SELECT identity FROM muse_presence"))
    return len(store.query(
        "SELECT identity FROM muse_presence WHERE identity=?", (name,)))


@pytest.fixture()
def muse_store(store_fixture):
    def wipe():
        store_fixture.execute("DELETE FROM muse_presence")
        store_fixture.execute("DELETE FROM muse_identities")

    wipe()
    yield store_fixture
    wipe()


# 1. UPSERT idempotent + last_seen cập nhật.
def test_heartbeat_upsert_is_idempotent(muse_store, monkeypatch):
    store = muse_store
    _add_identity(store, "muse-a")
    ticks = iter([1000.0, 1010.0, 1020.0])
    monkeypatch.setattr(presence, "now", lambda: next(ticks))

    out = None
    for _ in range(3):
        out = heartbeat(store, "muse-a", {
            "state": "working", "item_id": "itm_1",
            "shot_index": 2, "note": "gen clip",
        })

    assert _count_presence(store, "muse-a") == 1
    row = store.query_one(
        "SELECT * FROM muse_presence WHERE identity=?", ("muse-a",))
    assert row["state"] == "working"
    assert row["item_id"] == "itm_1"
    assert row["shot_index"] == 2
    assert row["last_seen"] == 1020.0
    assert out["last_seen"] == 1020.0
    assert out["identity"] == "muse-a"


# 1b. item_id / shot_index không kiểm tra FK — job vừa xoá vẫn báo danh được.
def test_heartbeat_accepts_unknown_item(muse_store, monkeypatch):
    store = muse_store
    _add_identity(store, "muse-a")
    monkeypatch.setattr(presence, "now", lambda: BASE_TS)

    out = heartbeat(store, "muse-a", {
        "state": "working", "item_id": "itm_deleted", "shot_index": 99,
    })

    assert out["item_id"] == "itm_deleted"
    assert out["shot_index"] == 99
    assert _count_presence(store, "muse-a") == 1


# 2. state sai → 422 invalid_state và KHÔNG ghi gì.
def test_invalid_state_rejected_without_write(muse_store, monkeypatch):
    store = muse_store
    _add_identity(store, "muse-a")
    monkeypatch.setattr(presence, "now", lambda: BASE_TS)

    with pytest.raises(PresenceError) as exc:
        heartbeat(store, "muse-a", {"state": "sleeping"})

    assert exc.value.status_code == 422
    assert exc.value.code == "invalid_state"
    assert _count_presence(store) == 0


# 3. note dài bị cắt còn 200 ký tự.
def test_note_truncated_to_200_chars(muse_store, monkeypatch):
    store = muse_store
    _add_identity(store, "muse-a")
    monkeypatch.setattr(presence, "now", lambda: BASE_TS)

    out = heartbeat(store, "muse-a", {"note": "x" * 500})

    assert len(out["note"]) == 200
    row = store.query_one(
        "SELECT note FROM muse_presence WHERE identity=?", ("muse-a",))
    assert row["note"] == "x" * 200


# 4. Chưa từng heartbeat vẫn hiện, idle + stale, đếm vào never_seen.
def test_live_muses_includes_never_seen_identity(muse_store):
    store = muse_store
    _add_identity(store, "muse-ghost", scope="ingest")

    result = live_muses(store, stale_sec=300, now_ts=BASE_TS)

    assert result["total"] == 1
    ghost = result["muses"][0]
    assert ghost["name"] == "muse-ghost"
    assert ghost["state"] == "idle"
    assert ghost["last_seen"] is None
    assert ghost["age_sec"] is None
    assert ghost["is_stale"] is True
    assert result["never_seen"] == 1
    # `stale` KHÔNG gộp con chưa từng báo danh: nếu gộp, header dashboard sẽ
    # hiện "treo 1" và "chưa báo danh 1" cho cùng một con, cộng lại vượt total.
    assert result["stale"] == 0


# 5. Biên is_stale: age == stale_sec không treo, age == stale_sec + 1 treo.
def test_is_stale_boundary(muse_store):
    store = muse_store
    _add_identity(store, "muse-a")
    _add_presence(store, "muse-a", state="working", last_seen=1000.0)

    at_boundary = live_muses(store, stale_sec=300, now_ts=1300.0)
    assert at_boundary["muses"][0]["age_sec"] == 300
    assert at_boundary["muses"][0]["is_stale"] is False

    past_boundary = live_muses(store, stale_sec=300, now_ts=1301.0)
    assert past_boundary["muses"][0]["age_sec"] == 301
    assert past_boundary["muses"][0]["is_stale"] is True


# 6. stale_sec: env được tôn trọng; env hỏng → 300; arg thắng env.
def test_stale_sec_env_resolution(muse_store, monkeypatch):
    store = muse_store
    monkeypatch.setenv("MUSE_STALE_SEC", "42")
    assert live_muses(store)["stale_sec"] == 42
    assert live_muses(store, stale_sec=7)["stale_sec"] == 7

    monkeypatch.setenv("MUSE_STALE_SEC", "abc")
    assert live_muses(store)["stale_sec"] == DEFAULT_STALE_SEC == 300

    monkeypatch.setenv("MUSE_STALE_SEC", "")
    assert live_muses(store)["stale_sec"] == DEFAULT_STALE_SEC

    monkeypatch.delenv("MUSE_STALE_SEC", raising=False)
    assert live_muses(store)["stale_sec"] == DEFAULT_STALE_SEC


# 7. Số liệu tổng hợp khớp bộ fixture.
def test_summary_counts(muse_store):
    store = muse_store
    _add_identity(store, "muse-work")
    _add_identity(store, "muse-block")
    _add_identity(store, "muse-idle")
    _add_identity(store, "muse-never")
    _add_identity(store, "muse-old")

    _add_presence(store, "muse-work", state="working", last_seen=BASE_TS)
    _add_presence(store, "muse-block", state="blocked", last_seen=BASE_TS)
    _add_presence(store, "muse-idle", state="idle", last_seen=BASE_TS)
    _add_presence(store, "muse-old", state="working", last_seen=BASE_TS - 400)

    result = live_muses(store, stale_sec=300, now_ts=BASE_TS)

    assert result["total"] == 5
    assert result["working"] == 2
    assert result["blocked"] == 1
    assert result["idle"] == 1
    assert result["never_seen"] == 1
    # Chỉ muse-old (age 400 > 300). muse-never thuộc `never_seen`, không phải
    # `stale` — hai nhóm rời nhau để header cộng đúng bằng total.
    assert result["stale"] == 1
    assert result["working"] + result["blocked"] + result["idle"] \
        + result["never_seen"] == result["total"]
    assert result["stale_sec"] == 300


# 8. Identity bị thu hồi vẫn hiện, active=False.
def test_inactive_identity_listed_with_flag(muse_store):
    store = muse_store
    _add_identity(store, "muse-retired", active=0)

    result = live_muses(store, stale_sec=300, now_ts=BASE_TS)

    assert result["total"] == 1
    assert result["muses"][0]["active"] is False
    assert result["muses"][0]["name"] == "muse-retired"


# 9. Thứ tự: working → blocked → idle → never-seen; trong nhóm theo name.
def test_ordering_working_blocked_idle_never_seen(muse_store):
    store = muse_store
    for name in ("z-never", "b-idle", "a-block", "c-work", "d-work"):
        _add_identity(store, name)

    _add_presence(store, "d-work", state="working", last_seen=BASE_TS)
    _add_presence(store, "c-work", state="working", last_seen=BASE_TS)
    _add_presence(store, "a-block", state="blocked", last_seen=BASE_TS)
    _add_presence(store, "b-idle", state="idle", last_seen=BASE_TS)

    result = live_muses(store, stale_sec=300, now_ts=BASE_TS)

    assert [m["name"] for m in result["muses"]] == [
        "c-work", "d-work", "a-block", "b-idle", "z-never"]
