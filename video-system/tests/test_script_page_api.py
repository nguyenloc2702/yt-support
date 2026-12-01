"""Trang /script + dispatch toàn hệ — kiểm ở tầng HTTP (wiring)."""
from __future__ import annotations

import pytest


@pytest.fixture()
def gated_job(client, ingest, admin, make_item_fn, import_payload_factory, wav_file):
    item_id = make_item_fn("script-page")
    payload = import_payload_factory(count=2, duration=16.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(16.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201
    assert client.post(f"/api/v1/todos/{item_id}/script-gate",
                       headers=admin, json={"enabled": True}).status_code == 200
    return item_id


def test_pending_only_lists_gated_jobs(client, admin, ingest, gated_job,
                                       make_item_fn, import_payload_factory, wav_file):
    other = make_item_fn("script-page-off")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{other}/shots/import",
                       headers=ingest, json=payload).status_code == 201

    body = client.get("/api/v1/script/pending", headers=admin).json()
    items = {s["item_id"] for s in body["shots"]}
    assert gated_job in items
    assert other not in items, "job chưa bật cổng không được vào danh sách chờ duyệt"
    assert body["total"] == len(body["shots"])


def test_pending_shows_approval_progress(client, admin, ingest, gated_job):
    rows = client.get("/api/v1/script/pending", headers=admin).json()["shots"]
    first = next(s for s in rows if s["item_id"] == gated_job)
    assert first["approvals"] == 0

    assert client.post(
        f"/api/v1/todos/{gated_job}/shots/{first['index']}/script-reviews",
        headers=ingest, json={"verdict": "approve"}).status_code == 201

    rows = client.get("/api/v1/script/pending", headers=admin).json()["shots"]
    row = next(s for s in rows
               if s["item_id"] == gated_job and s["index"] == first["index"])
    assert row["approvals"] == 1, "đã có 1 phiếu nhưng trang vẫn hiện 0"


def test_pending_drops_after_two_approvals(client, admin, ingest, gated_job):
    rows = client.get("/api/v1/script/pending", headers=admin).json()["shots"]
    target = next(s for s in rows if s["item_id"] == gated_job)
    for hdr in (ingest, {"Authorization": "Bearer test-reviewer"}):
        assert client.post(
            f"/api/v1/todos/{gated_job}/shots/{target['index']}/script-reviews",
            headers=hdr, json={"verdict": "approve"}).status_code == 201

    rows = client.get("/api/v1/script/pending", headers=admin).json()["shots"]
    assert all(not (s["item_id"] == gated_job and s["index"] == target["index"])
               for s in rows)


def test_pending_requires_manager(client, ingest):
    assert client.get("/api/v1/script/pending", headers=ingest).status_code == 403


def test_script_page_is_served(client):
    r = client.get("/script")
    assert r.status_code == 200
    assert "script.js" in r.text


def test_work_next_returns_job_id(client, ingest, make_item_fn,
                                  import_payload_factory, wav_file,
                                  approve_keyframes, store_fixture):
    """Job KHÔNG bật cổng: shot là empty_ready nên được giữ chỗ như bình thường."""
    item_id = make_item_fn("work-next")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201
    approve_keyframes(item_id)
    # Job phải được BẬT sản xuất thì mới phát việc (công tắc owner).
    from backend.app import service_production_queue as _q
    _q.set_enabled(store_fixture, item_id, True, "test", force=True)

    r = client.get("/api/v1/work/next", headers=ingest)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["item_id"], "phải cho muse biết đang làm ở job nào"
    assert body["shot"] is not None
    # Việc gen/chấm phải được giữ chỗ. Riêng `script_pending` và `missing_info`
    # thì KHÔNG — hai bucket đó trả shot mà không có lease (nợ kỹ thuật đã ghi
    # trong plan: cần cột claim riêng cho duyệt script). Test ghi lại đúng
    # ranh giới đó thay vì giả vờ nó không tồn tại.
    # Mọi loại việc THẬT (gen, chấm, duyệt ảnh, duyệt script) đều phải giữ chỗ.
    # Chỉ `missing_info` là thông báo cho owner, không phải việc — không lease.
    if body["reason"] in {"empty_ready", "red_regen", "waiting_review",
                          "keyframe_review", "needs_keyframe", "script_pending"}:
        assert body["claim_lease_until"], f"{body['reason']} phải có lease"
    else:
        assert body["claim_lease_until"] is None


def test_work_next_requires_ingest(client, read_key):
    assert client.get("/api/v1/work/next", headers=read_key).status_code == 403
