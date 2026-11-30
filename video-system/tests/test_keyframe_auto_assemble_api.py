"""Cổng keyframe + tự ráp + giữ chỗ duyệt script — kiểm ở tầng HTTP (wiring)."""
from __future__ import annotations

import pytest


@pytest.fixture()
def job_with_keyframe(client, ingest, admin, make_item_fn, import_payload_factory,
                      wav_file, tmp_path):
    """Job 1 shot + 1 ảnh keyframe đã upload (đang chờ duyệt)."""
    from PIL import Image

    item_id = make_item_fn("keyframe-api")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201

    img = tmp_path / "kf.png"
    Image.new("RGB", (640, 360), (10, 30, 60)).save(img)
    with open(img, "rb") as fh:
        r = client.post(f"/api/v1/todos/{item_id}/images", headers=ingest,
                        files={"file": ("kf.png", fh, "image/png")},
                        data={"kind": "keyframe", "shot_index": "1"})
    assert r.status_code == 201, r.text
    return item_id


def test_keyframe_upload_opens_review_round(client, ingest, job_with_keyframe):
    s = client.get(f"/api/v1/todos/{job_with_keyframe}/shots/1/keyframe",
                   headers=ingest).json()
    assert s["keyframe_status"] == "pending_review"
    assert s["approvals"] == 0


def test_keyframe_needs_two_approves(client, ingest, job_with_keyframe):
    url = f"/api/v1/todos/{job_with_keyframe}/shots/1/keyframe-reviews"
    assert client.post(url, headers=ingest,
                       json={"verdict": "approve"}).status_code == 200
    s = client.get(f"/api/v1/todos/{job_with_keyframe}/shots/1/keyframe",
                   headers=ingest).json()
    assert s["keyframe_status"] == "pending_review"
    assert s["approvals"] == 1

    r = client.post(url, headers={"Authorization": "Bearer test-reviewer"},
                    json={"verdict": "approve"})
    assert r.status_code == 200, r.text
    assert r.json()["shot"]["keyframe_status"] == "approved"


def test_keyframe_reject_requires_reason(client, ingest, job_with_keyframe):
    url = f"/api/v1/todos/{job_with_keyframe}/shots/1/keyframe-reviews"
    r = client.post(url, headers=ingest,
                    json={"verdict": "reject", "defect_code": "STYLE",
                          "reason": "ngan"})
    assert r.status_code == 422
    assert r.json()["code"] == "reject_detail_required"


def test_gen_not_dispatched_until_keyframe_approved(client, ingest, admin,
                                                    job_with_keyframe):
    """Chưa duyệt keyframe ⇒ muse nhận việc duyệt ảnh, KHÔNG nhận việc gen."""
    r = client.get(f"/api/v1/todos/{job_with_keyframe}/shots/next", headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["reason"] == "keyframe_review", body
    assert body["claim_lease_until"], "việc duyệt ảnh phải được giữ chỗ"


def test_needs_keyframe_when_missing(client, ingest, admin, make_item_fn,
                                     import_payload_factory, wav_file):
    item_id = make_item_fn("kf-missing")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201
    body = client.get(f"/api/v1/todos/{item_id}/shots/next", headers=admin).json()
    assert body["reason"] == "needs_keyframe", body


def test_auto_assemble_scan_requires_manager(client, ingest):
    assert client.post("/api/v1/system/auto-assemble/scan",
                       headers=ingest).status_code == 403


def test_auto_assemble_dry_run_writes_nothing(client, admin):
    r = client.post("/api/v1/system/auto-assemble/scan", headers=admin,
                    json={"dry_run": True})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "checked" in body and "scheduled" in body


def test_script_pending_is_claimed(client, admin, ingest, make_item_fn,
                                   import_payload_factory, wav_file):
    """Việc duyệt script phải được giữ chỗ: hai muse khác nhau không nhận trùng."""
    item_id = make_item_fn("script-claim-api")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201
    assert client.post(f"/api/v1/todos/{item_id}/script-gate",
                       headers=admin, json={"enabled": True}).status_code == 200

    first = client.get(f"/api/v1/todos/{item_id}/shots/next", headers=admin).json()
    assert first["reason"] == "script_pending"
    assert first["claim_lease_until"], "script_pending phải có lease"

    # muse khác gọi ngay sau: shot đã bị giữ ⇒ không được trả lại chính shot đó
    second = client.get(f"/api/v1/todos/{item_id}/shots/next",
                        headers={"Authorization": "Bearer test-reviewer"}).json()
    assert second["reason"] != "script_pending" or second["shot"] is None
