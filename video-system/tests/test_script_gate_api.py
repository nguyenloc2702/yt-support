"""Cổng duyệt script — kiểm ở tầng HTTP (wiring), không phải logic thuần.

Logic đã được khoá ở `test_script_gate.py` (service) và
`test_script_gate_dispatch.py` (dispatch/assemble gate). Ở đây chỉ kiểm những
thứ chỉ sai khi nối dây: quyền, mã lỗi HTTP, idempotency, và việc bật cờ theo
job không làm đổi hành vi job khác.
"""
from __future__ import annotations

import pytest


@pytest.fixture()
def gated_job(client, ingest, admin, make_item_fn, import_payload_factory, wav_file):
    """Job 2 shot, cổng script BẬT, chưa ai duyệt."""
    item_id = make_item_fn("script-gate-api")
    payload = import_payload_factory(count=2, duration=16.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(16.0))
    r = client.post(f"/api/v1/items/{item_id}/shots/import", headers=ingest, json=payload)
    assert r.status_code == 201, r.text

    r = client.post(f"/api/v1/todos/{item_id}/script-gate",
                    headers=admin, json={"enabled": True})
    assert r.status_code == 200, r.text
    assert r.json()["script_gate_enabled"] is True
    return item_id


def _summary(client, item_id, index, hdrs):
    return client.get(f"/api/v1/todos/{item_id}/shots/{index}/script", headers=hdrs)


def _vote(client, item_id, index, hdrs, body):
    return client.post(f"/api/v1/todos/{item_id}/shots/{index}/script-reviews",
                       headers=hdrs, json=body)


def test_gate_toggle_requires_manager(client, ingest, make_item_fn):
    item_id = make_item_fn("gate-perm")
    r = client.post(f"/api/v1/todos/{item_id}/script-gate",
                    headers=ingest, json={"enabled": True})
    assert r.status_code == 403, r.text


def test_gate_off_means_no_reviews_and_no_blocking(client, ingest, admin, make_item_fn,
                                                   import_payload_factory, wav_file):
    """Job không bật cổng: shot coi như đã duyệt, và không nhận phiếu."""
    item_id = make_item_fn("gate-off")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201

    s = _summary(client, item_id, 1, ingest)
    assert s.status_code == 200, s.text
    body = s.json()
    assert body["gate_enabled"] is False
    assert body["script_status"] == "approved"

    r = _vote(client, item_id, 1, ingest, {"verdict": "approve"})
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "gate_disabled"


def test_two_distinct_approves_close_the_gate(client, gated_job, ingest, read_key, admin):
    s = _summary(client, gated_job, 1, ingest).json()
    assert s["gate_enabled"] is True
    assert s["script_status"] == "pending_review"
    assert s["gate_closed"] is False

    r1 = _vote(client, gated_job, 1, ingest, {"verdict": "approve"})
    assert r1.status_code == 201, r1.text
    assert r1.json()["shot"]["script_status"] == "pending_review"
    assert r1.json()["gate_closed"] is False

    r2 = _vote(client, gated_job, 1,
               {"Authorization": "Bearer test-reviewer"}, {"verdict": "approve"})
    assert r2.status_code == 201, r2.text
    assert r2.json()["shot"]["script_status"] == "approved"
    assert r2.json()["gate_closed"] is True

    # phiếu thứ ba (người thứ ba) bị từ chối vì cổng đã chốt
    r3 = _vote(client, gated_job, 1, admin, {"verdict": "approve"})
    assert r3.status_code == 409, r3.text
    assert r3.json()["code"] == "gate_closed"


def test_reject_requires_detail_and_writes_nothing(client, gated_job, ingest):
    r = _vote(client, gated_job, 1, ingest, {
        "verdict": "reject", "defect_code": "TEXT_MISMATCH",
        "reason": "qua ngan", "suggestion": "cung qua ngan",
    })
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "reject_detail_required"

    s = _summary(client, gated_job, 1, ingest).json()
    assert s["reviews"] == [], "phiếu lỗi không được ghi"
    assert s["script_status"] == "pending_review"


def test_reject_with_image_code_is_wrong_gate(client, gated_job, ingest):
    r = _vote(client, gated_job, 1, ingest, {
        "verdict": "reject", "defect_code": "STYLE",
        "reason": "x" * 60, "suggestion": "y" * 60,
    })
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "wrong_gate"


def test_valid_reject_resets_round_and_keeps_reason(client, gated_job, ingest):
    assert _vote(client, gated_job, 1, ingest, {"verdict": "approve"}).status_code == 201

    r = _vote(client, gated_job, 1,
              {"Authorization": "Bearer test-reviewer"},
              {"verdict": "reject", "defect_code": "TEXT_MISMATCH",
               "reason": "Câu 2 nói sai số liệu so với nguồn NASA.", "suggestion":
               "Sửa câu 2 theo nguồn: trạm mất liên lạc 12 phút, không phải 40."})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["shot"]["script_status"] == "rejected"
    assert body["shot"]["script_round"] == 2
    assert body["shot"]["reject_count"] == 1

    s = _summary(client, gated_job, 1, ingest).json()
    assert s["script_status"] == "rejected"
    assert s["approvals"] == 0, "approve của vòng chết phải bị loại"
    assert s["reviews"], "lý do reject phải còn đọc được"


def test_gate_is_per_item(client, gated_job, ingest, admin, make_item_fn,
                          import_payload_factory, wav_file):
    """Bật cổng cho 1 job không được ảnh hưởng job khác."""
    other = make_item_fn("gate-other")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{other}/shots/import",
                       headers=ingest, json=payload).status_code == 201

    assert _summary(client, other, 1, ingest).json()["gate_enabled"] is False
    assert _summary(client, gated_job, 1, ingest).json()["gate_enabled"] is True
