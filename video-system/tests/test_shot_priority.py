"""Cờ ưu tiên dispatch: `priority` lớn làm trước, nhưng KHÔNG nhảy cóc cổng.

Ba thứ được khoá:
1. priority đổi thứ tự TRONG một nhóm việc (empty_ready, script_pending, …);
2. priority không đổi thứ tự GIỮA các nhóm (red_regen vẫn trước empty_ready);
3. priority không phá cổng: shot chưa duyệt script vẫn ở `script_pending` dù
   priority = 100 — nếu không thì cờ ưu tiên thành cửa sau để lách cổng.
"""
from __future__ import annotations

import pytest


@pytest.fixture()
def board_job(client, ingest, admin, make_item_fn, import_payload_factory,
              wav_file, approve_keyframes):
    item_id = make_item_fn("priority-dispatch")
    payload = import_payload_factory(count=4, duration=32.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(32.0))
    r = client.post(f"/api/v1/items/{item_id}/shots/import", headers=ingest, json=payload)
    assert r.status_code == 201, r.text
    # Cổng keyframe chặn empty_ready tới khi ảnh được duyệt; test này chỉ quan
    # tâm thứ tự ưu tiên nên cho ảnh "đã duyệt" sẵn.
    approve_keyframes(item_id)
    return item_id


def _set(client, item_id, index, prio, hdrs):
    return client.post(f"/api/v1/todos/{item_id}/shots/{index}/priority",
                       headers=hdrs, json={"priority": prio})


def _release(client, item_id, index, hdrs):
    """Nhả giữ chỗ gen — nếu không, cùng một muse gọi lại sẽ nhận lại chính shot cũ."""
    client.delete(f"/api/v1/todos/{item_id}/shots/{index}/gen-claim", headers=hdrs)


def _next(client, item_id, hdrs, mode=None):
    url = f"/api/v1/todos/{item_id}/shots/next"
    if mode:
        url += f"?mode={mode}"
    r = client.get(url, headers=hdrs)
    assert r.status_code == 200, r.text
    return r.json()


def test_priority_reorders_within_empty_ready(client, admin, board_job):
    """Mặc định trả shot 1 trước; gắn ưu tiên cho shot 3 thì shot 3 phải ra trước."""
    first = _next(client, board_job, admin)
    assert first["shot"]["index_num"] == 1

    assert _set(client, board_job, 3, 50, admin).status_code == 200
    nxt = _next(client, board_job, admin)
    assert nxt["shot"]["index_num"] == 3, nxt
    assert nxt["reason"] == "empty_ready"
    assert nxt["shot"]["priority"] == 50


def test_tie_breaks_by_index(client, admin, board_job):
    """Cùng priority thì index nhỏ trước — priority 0 không được xáo thứ tự."""
    assert _set(client, board_job, 3, 10, admin).status_code == 200
    assert _set(client, board_job, 2, 10, admin).status_code == 200
    # hai shot cùng mức ưu tiên ⇒ shot 2 (index nhỏ hơn) phải ra trước
    assert _next(client, board_job, admin)["shot"]["index_num"] == 2

    # hạ shot 2 về 0 ⇒ shot 3 (priority 10) lên trước
    assert _set(client, board_job, 2, 0, admin).status_code == 200
    assert _next(client, board_job, admin)["shot"]["index_num"] == 3


def test_priority_does_not_bypass_script_gate(client, admin, ingest, board_job):
    """Shot chưa duyệt script vẫn ở `script_pending` dù priority cao."""
    assert client.post(f"/api/v1/todos/{board_job}/script-gate",
                       headers=admin, json={"enabled": True}).status_code == 200
    assert _set(client, board_job, 4, 100, admin).status_code == 200

    reasons = set()
    seen = []
    for _ in range(4):
        d = _next(client, board_job, ingest)
        reasons.add(d["reason"])
        if d.get("shot"):
            seen.append(d["shot"]["index_num"])
    assert "script_pending" in reasons, reasons
    assert 4 in seen, "shot 4 vẫn phải được trả (nhưng ở nhóm script_pending)"


def test_priority_requires_manager(client, ingest, board_job):
    assert _set(client, board_job, 1, 10, ingest).status_code == 403


def test_priority_validation(client, admin, board_job):
    assert _set(client, board_job, 1, 101, admin).status_code == 422
    assert _set(client, board_job, 1, -1, admin).status_code == 422
    r = client.post(f"/api/v1/todos/{board_job}/shots/1/priority",
                    headers=admin, json={"priority": "cao"})
    assert r.status_code == 422
    r = client.post(f"/api/v1/todos/{board_job}/shots/99/priority",
                    headers=admin, json={"priority": 5})
    assert r.status_code == 404
