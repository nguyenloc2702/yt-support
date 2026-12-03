"""Heartbeat / live / phanh nhịp — kiểm ở tầng HTTP (wiring).

Logic đã khoá ở `test_muse_presence.py` và `test_rate_limit.py`. Ở đây chỉ kiểm
những thứ chỉ sai khi nối dây: quyền, mã lỗi, và việc phanh có thật sự chặn
đúng đối tượng (muse) mà không chặn owner.
"""
from __future__ import annotations

import pytest


def _muse_headers(name: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {name}"}


@pytest.fixture()
def muse_identity(store_fixture, monkeypatch):
    """Identity thật trong `muse_identities` + key tương ứng để gọi API.

    Phải có cả hai: heartbeat từ chối identity không tồn tại (404), còn tầng
    auth chỉ nhận bearer nằm trong `VIDEO_API_KEYS` hoặc token.
    """
    import os
    import uuid

    from backend.app.main import auth

    # Tên duy nhất mỗi test: `store_fixture` dùng chung DB trong cả file.
    name = f"muse-hb-{uuid.uuid4().hex[:6]}"
    store_fixture.execute(
        "INSERT INTO muse_identities (id,name,code_hash,scope,active,created_at) "
        "VALUES (?,?,?,?,1,?)",
        (f"mus_{uuid.uuid4().hex[:8]}", name, uuid.uuid4().hex, "ingest", 1.0),
    )
    # Cần CẢ HAI: middleware PIN gate đọc `api_keys()` từ env (nếu thiếu thì
    # request bị 401 pin_required trước khi vào route), còn `identity_for` đọc
    # `auth.keys` đã cache lúc khởi tạo.
    monkeypatch.setenv("VIDEO_API_KEYS",
                       f"{os.environ.get('VIDEO_API_KEYS', '')},{name}:ingest")
    monkeypatch.setitem(auth.keys, name, "ingest")
    from backend.app import service_preflight as pf
    pf.ack(store_fixture, name, dict(pf.REQUIRED))
    return name


def test_heartbeat_then_live(client, admin, store_fixture, muse_identity):
    h = _muse_headers(muse_identity)
    r = client.post("/api/v1/muse/heartbeat", headers=h, json={
        "state": "working", "item_id": "itm_x", "shot_index": 3, "note": "gen clip"})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    assert r.json()["identity"] == muse_identity

    live = client.get("/api/v1/muse/live", headers=admin)
    assert live.status_code == 200, live.text
    body = live.json()
    row = next(m for m in body["muses"] if m["name"] == muse_identity)
    assert row["state"] == "working"
    assert row["item_id"] == "itm_x"
    assert row["shot_index"] == 3
    assert row["is_stale"] is False


def test_heartbeat_unknown_identity_is_404(client, monkeypatch):
    """Identity có key hợp lệ nhưng KHÔNG có trong muse_identities → 404.

    Nếu cho ghi, row presence thành mồ côi và không bao giờ hiện trên dashboard.
    """
    import os

    from backend.app.main import auth

    monkeypatch.setenv("VIDEO_API_KEYS",
                       f"{os.environ.get('VIDEO_API_KEYS', '')},muse-ma:ingest")
    monkeypatch.setitem(auth.keys, "muse-ma", "ingest")
    r = client.post("/api/v1/muse/heartbeat",
                    headers={"Authorization": "Bearer muse-ma"},
                    json={"state": "idle"})
    assert r.status_code == 404, r.text
    assert r.json()["code"] == "unknown_identity"


def test_heartbeat_rejects_bad_state(client, muse_identity):
    r = client.post("/api/v1/muse/heartbeat", headers=_muse_headers(muse_identity),
                    json={"state": "ngu"})
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "invalid_state"


def test_live_requires_manager(client, ingest, muse_identity):
    assert client.get("/api/v1/muse/live", headers=ingest).status_code == 403


def test_live_lists_never_seen_muse(client, admin, store_fixture, muse_identity):
    """Con chưa từng báo danh vẫn phải hiện — đó là con cần thấy nhất."""
    body = client.get("/api/v1/muse/live", headers=admin).json()
    row = next(m for m in body["muses"] if m["name"] == muse_identity)
    assert row["last_seen"] is None
    assert row["is_stale"] is True
    assert body["never_seen"] >= 1


def test_upload_rate_limit_blocks_muse_but_not_owner(client, admin, store_fixture,
                                                     muse_identity, monkeypatch,
                                                     make_item_fn, wav_file,
                                                     import_payload_factory):
    """Vượt hạn mức upload → 429 với muse; owner không bị phanh."""
    monkeypatch.setenv("MUSE_RATE_UPLOAD_PER_HOUR", "1")

    item_id = make_item_fn("rate-limit")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers={"Authorization": "Bearer test-ingest"},
                       json=payload).status_code == 201

    # giả lập đã dùng hết 1 lượt
    store_fixture.execute(
        "INSERT INTO muse_rate_events (id,identity,action,at) VALUES ('mre_1',?,'upload',?)",
        (muse_identity, 9e9),
    )
    r = client.post(f"/api/v1/todos/{item_id}/videos", headers=_muse_headers(muse_identity),
                    json={"file_path": "/khong/co.mp4", "seq_num": 1})
    assert r.status_code == 429, r.text
    assert r.json()["code"] == "rate_limited"

    # owner (không nằm trong muse_identities) không bị chặn
    r2 = client.post(f"/api/v1/todos/{item_id}/videos", headers=admin,
                     json={"file_path": "/khong/co.mp4", "seq_num": 1})
    assert r2.status_code != 429, r2.text


def test_muse_page_is_served(client):
    r = client.get("/muse")
    assert r.status_code == 200
    assert "muse.js" in r.text
