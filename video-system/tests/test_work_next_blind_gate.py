"""Muse gọi chỗ quen thuộc work/next nhưng nhận việc chấm mù theo rule mới."""
from __future__ import annotations

from backend.app import service_blind_gate as bg


def test_work_next_surfaces_blind_gate_task(client, ingest, store_fixture):
    task = bg.create_task(store_fixture, {
        "item_id": "itm_test",
        "artifact_kind": "keyframe",
        "artifact_seq": 1,
        "generator": "muse-generator",
        "narration": "This one goes up empty.",
        "must_show": ["empty capsule"],
        "must_not_show": ["astronaut"],
    }, "owner")
    tid = task["task_id"]
    try:
        r = client.get("/api/v1/work/next", headers=ingest)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["reason"] == "blind_gate"
        assert body["shot"] is None
        gate = body["blind_gate"]
        assert gate["task_id"] == tid
        assert gate["artifact_url"] == f"/api/v1/blind-gate/tasks/{tid}/artifact"
        assert gate["score_endpoint"] == f"/api/v1/muse/blind-gate/{tid}/score"
        assert "RUBRIC_100" in gate["instruction"]
        for leaked in ("item_id", "artifact_seq", "generator", "prompt_used"):
            assert leaked not in gate
    finally:
        store_fixture.execute("DELETE FROM blind_gate_scores WHERE task_id=?", (tid,))
        store_fixture.execute("DELETE FROM blind_gate_tasks WHERE task_id=?", (tid,))


def test_work_next_offers_thumbnail_when_no_shot_work(
        client, ingest, store_fixture, make_item_fn):
    from backend.app import service_production_queue as q

    item_id = make_item_fn("thumb-next")
    q.set_enabled(store_fixture, item_id, True, "test", force=True)
    try:
        r = client.get("/api/v1/work/next", headers=ingest)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["reason"] == "needs_thumbnail"
        assert body["item_id"] == item_id
        t = body["thumbnail"]
        assert t["kind"] == "thumbnail"
        assert "assemble" in t["blocks"]
        assert t["upload_endpoint"] == f"/api/v1/todos/{item_id}/images"
    finally:
        q.set_enabled(store_fixture, item_id, False, "test")
