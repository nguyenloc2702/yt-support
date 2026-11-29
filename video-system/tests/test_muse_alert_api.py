"""Cảnh báo muse treo — kiểm ở tầng HTTP (wiring).

Logic (một message/đợt, ngưỡng, escape, chống spam) đã khoá ở
`test_muse_alert.py`. Ở đây chỉ kiểm những thứ chỉ sai khi nối dây: quyền,
mã lỗi, và việc gọi API không bao giờ làm chết request vì Telegram.
"""
from __future__ import annotations

import uuid

import pytest


@pytest.fixture()
def stale_muse(store_fixture):
    """Một muse đã báo danh rồi im 900s — đủ điều kiện cảnh báo."""
    name = f"muse-al-{uuid.uuid4().hex[:6]}"
    store_fixture.execute(
        "INSERT INTO muse_identities (id,name,code_hash,scope,active,created_at) "
        "VALUES (?,?,?,?,1,1.0)",
        (f"mus_{uuid.uuid4().hex[:8]}", name, uuid.uuid4().hex, "ingest"))
    store_fixture.execute(
        "INSERT INTO muse_presence (identity,state,item_id,shot_index,note,last_seen) "
        "VALUES (?,?,?,?,?,?)", (name, "working", "itm_x", 2, "gen", 1_000_000.0 - 900))
    return name


def test_scan_requires_manager(client, ingest):
    assert client.post("/api/v1/muse/alerts/scan", headers=ingest).status_code == 403


def test_scan_records_alert_even_without_telegram(client, admin, stale_muse,
                                                  monkeypatch):
    """Không cấu hình Telegram ⇒ vẫn ghi row, `sent=false`, HTTP vẫn 200."""
    monkeypatch.delenv("VIDEO_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("VIDEO_TELEGRAM_CHAT_ID", raising=False)

    r = client.post("/api/v1/muse/alerts/scan", headers=admin, json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sent"] is False
    assert body["skipped"] == "telegram_not_configured"
    assert any(a["identity"] == stale_muse for a in body["alerted"]), body

    listed = client.get("/api/v1/muse/alerts", headers=admin).json()["alerts"]
    assert any(a["identity"] == stale_muse for a in listed)


def test_scan_is_idempotent_over_http(client, admin, stale_muse, monkeypatch):
    monkeypatch.delenv("VIDEO_TELEGRAM_BOT_TOKEN", raising=False)
    first = client.post("/api/v1/muse/alerts/scan", headers=admin, json={}).json()
    second = client.post("/api/v1/muse/alerts/scan", headers=admin, json={}).json()
    assert first["alerted"]
    assert second["alerted"] == []
    assert second["skipped"] == "no_new_alerts"


def test_scan_rejects_bad_threshold(client, admin):
    r = client.post("/api/v1/muse/alerts/scan", headers=admin,
                    json={"threshold_sec": "abc"})
    assert r.status_code == 422
    assert r.json()["code"] == "validation_error"


def test_ack_is_idempotent_and_404s(client, admin, stale_muse, monkeypatch):
    monkeypatch.delenv("VIDEO_TELEGRAM_BOT_TOKEN", raising=False)
    client.post("/api/v1/muse/alerts/scan", headers=admin, json={})
    alerts = client.get("/api/v1/muse/alerts", headers=admin).json()["alerts"]
    target = next(a for a in alerts if a["identity"] == stale_muse)

    first = client.post(f"/api/v1/muse/alerts/{target['id']}/ack", headers=admin)
    assert first.status_code == 200, first.text
    assert first.json()["alert"]["is_acked"] is True
    acked_at = first.json()["alert"]["acked_at"]

    again = client.post(f"/api/v1/muse/alerts/{target['id']}/ack", headers=admin)
    assert again.status_code == 200
    assert again.json()["alert"]["acked_at"] == acked_at, "ack lần 2 không được đổi mốc"

    missing = client.post("/api/v1/muse/alerts/mal_khongco/ack", headers=admin)
    assert missing.status_code == 404
    assert missing.json()["code"] == "alert_not_found"


def test_alerts_list_clamps_limit(client, admin):
    assert client.get("/api/v1/muse/alerts?limit=9999", headers=admin).status_code == 200
    assert client.get("/api/v1/muse/alerts?limit=0", headers=admin).status_code == 200


def test_never_seen_muse_is_not_alerted_over_http(client, admin, store_fixture,
                                                  monkeypatch):
    """54 muse chưa từng báo danh không được tạo cảnh báo nào."""
    monkeypatch.delenv("VIDEO_TELEGRAM_BOT_TOKEN", raising=False)
    never = f"muse-never-{uuid.uuid4().hex[:6]}"
    store_fixture.execute(
        "INSERT INTO muse_identities (id,name,code_hash,scope,active,created_at) "
        "VALUES (?,?,?,?,1,1.0)",
        (f"mus_{uuid.uuid4().hex[:8]}", never, uuid.uuid4().hex, "ingest"))
    body = client.post("/api/v1/muse/alerts/scan", headers=admin, json={}).json()
    assert all(a["identity"] != never for a in body["alerted"])
