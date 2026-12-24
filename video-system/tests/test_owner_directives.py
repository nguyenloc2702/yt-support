"""Owner directive — hàng ưu tiên số 1 của work/next, chỉ đúng muse được giao thấy."""
from __future__ import annotations

import pytest

from backend.app import service_directives as directives

TARGET = {"Authorization": "Bearer test-ingest"}     # muse-02 giả lập
OTHER = {"Authorization": "Bearer test-reviewer"}    # muse khác


@pytest.fixture(autouse=True)
def _clean_directives(store_fixture):
    directives._ensure(store_fixture)
    store_fixture.execute("DELETE FROM muse_direct_tasks")
    yield
    store_fixture.execute("DELETE FROM muse_direct_tasks")


def test_only_target_sees_directive_and_acks_it(client, admin, store_fixture):
    r = client.post("/api/v1/system/directives", headers=admin,
                    json={"target": "test-ingest", "message": "Kiểm tra shot 4 rồi báo lại"})
    assert r.status_code == 200, r.text
    did = r.json()["directive"]["id"]

    # Muse khác gọi work/next: không bao giờ thấy directive
    other = client.get("/api/v1/work/next", headers=OTHER).json()
    assert other["reason"] != "owner_directive"

    # Đúng target: nhận ở ưu tiên số 1
    got = client.get("/api/v1/work/next", headers=TARGET).json()
    assert got["reason"] == "owner_directive"
    assert got["message"] == "Kiểm tra shot 4 rồi báo lại"
    assert got["directive"]["id"] == did
    assert got["ack_endpoint"] == f"/api/v1/muse/directives/{did}/done"

    # Đã phát (claimed) → gọi lại không phát nữa
    again = client.get("/api/v1/work/next", headers=TARGET).json()
    assert again["reason"] != "owner_directive"

    # Sai muse nộp → 403; đúng target nộp → done + reply
    bad = client.post(f"/api/v1/muse/directives/{did}/done", headers=OTHER,
                      json={"reply": "không phải việc của tôi"})
    assert bad.status_code == 403
    ok = client.post(f"/api/v1/muse/directives/{did}/done", headers=TARGET,
                     json={"reply": "Đã kiểm tra xong"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["directive"]["status"] == "done"

    rows = client.get("/api/v1/system/directives", headers=admin).json()["directives"]
    assert len(rows) == 1
    assert rows[0]["id"] == did
    assert rows[0]["status"] == "done"
    assert rows[0]["reply"] == "Đã kiểm tra xong"
    assert rows[0]["claimed_at"] and rows[0]["done_at"]


def test_directive_beats_blind_gate_and_work_priority(client, admin, store_fixture, ingest):
    from backend.app import service_blind_gate as bg

    task = bg.create_task(store_fixture, {
        "item_id": "itm_test", "artifact_kind": "keyframe", "artifact_seq": 1,
        "generator": "muse-generator", "narration": "x", "must_show": ["a"],
    }, "owner")
    try:
        client.post("/api/v1/system/directives", headers=admin,
                    json={"target": "test-ingest", "message": "Làm việc này trước"})
        got = client.get("/api/v1/work/next", headers=ingest).json()
        assert got["reason"] == "owner_directive"
    finally:
        store_fixture.execute("DELETE FROM blind_gate_scores WHERE task_id=?", (task["task_id"],))
        store_fixture.execute("DELETE FROM blind_gate_tasks WHERE task_id=?", (task["task_id"],))


def test_default_target_and_validation(client, admin, ingest):
    r = client.post("/api/v1/system/directives", headers=admin, json={"message": "chào muse-02"})
    assert r.status_code == 200
    assert r.json()["directive"]["target"] == "muse-02"
    assert client.post("/api/v1/system/directives", headers=admin,
                       json={"message": "   "}).status_code == 422
    assert client.post("/api/v1/system/directives", headers=ingest,
                       json={"message": "hack"}).status_code == 403
    assert client.get("/api/v1/system/directives", headers=ingest).status_code == 403
    assert client.post("/api/v1/muse/directives/drc_khongco/done", headers=ingest,
                       json={"reply": "x"}).status_code == 404


def test_next_for_is_claimed_once(store_fixture):
    row = directives.create(store_fixture, "một lần thôi", "muse-02")
    assert directives.next_for(store_fixture, "muse-02")["id"] == row["id"]
    assert directives.next_for(store_fixture, "muse-02") is None
