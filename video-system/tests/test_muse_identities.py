"""Phase 0 — muse identities trong DB, mỗi muse một mã 6 số thu hồi được.

Khoá những thứ dễ hỏng khi chuyển từ `VIDEO_AGENT_CODES` (env) sang DB:
mã chỉ trả một lần, thu hồi có hiệu lực ngay, xoay mã không âm thầm bật lại
muse đã thu hồi, và đường env cũ vẫn chạy vì muse-gen-1..4 đang sản xuất.
"""
from __future__ import annotations

import re
import uuid

import pytest

from backend.app.auth import webauth


@pytest.fixture(autouse=True)
def _clear_lockout():
    """Khoá đăng nhập là state toàn cục theo IP — rò giữa test sẽ làm test sau đỏ oan."""
    webauth._fails.clear()
    yield
    webauth._fails.clear()


def _uname(prefix: str = "muse-test") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _create(client, admin, name, scope=None, note=None):
    body = {"name": name}
    if scope is not None:
        body["scope"] = scope
    if note is not None:
        body["note"] = note
    return client.post("/api/v1/muse/identities", headers=admin, json=body)


def _login(client, code):
    r = client.post("/api/v1/auth/login", json={"code": code})
    # Login set session cookie mang identity muse (ingest); `identity_for` ưu tiên
    # cookie hơn Bearer, nên không xoá thì request admin sau đó bị 403 oan.
    client.cookies.clear()
    return r


def _make_muse(client, admin):
    name = _uname()
    r = _create(client, admin, name)
    assert r.status_code == 200, r.text
    body = r.json()
    return body["identity"], body["code"]


def test_created_muse_logs_in_with_its_code(client, admin):
    name = _uname()
    r = _create(client, admin, name)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["identity"]["name"] == name
    assert body["identity"]["scope"] == "ingest"
    assert body["identity"]["active"] is True
    assert "code_hash" not in body["identity"]

    code = body["code"]
    assert re.fullmatch(r"\d{6}", code), f"mã phải 6 số: {code!r}"

    login = _login(client, code)
    assert login.status_code == 200, login.text
    assert login.json()["identity"] == name
    assert login.json()["scope"] == "ingest"
    assert login.json()["token"]

    # Login phải ghi last_login_at — nếu không, không biết muse nào còn sống.
    listed = client.get("/api/v1/muse/identities", headers=admin).json()["identities"]
    row = next(i for i in listed if i["id"] == body["identity"]["id"])
    assert row["last_login_at"] is not None


def test_revoke_kills_code_immediately(client, admin):
    identity, code = _make_muse(client, admin)
    assert _login(client, code).status_code == 200

    r = client.post(f"/api/v1/muse/identities/{identity['id']}/revoke", headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["identity"]["active"] is False
    assert r.json()["identity"]["revoked_at"] is not None

    dead = _login(client, code)
    assert dead.status_code == 401, dead.text


def test_rotate_replaces_code(client, admin):
    identity, old = _make_muse(client, admin)
    r = client.post(f"/api/v1/muse/identities/{identity['id']}/rotate", headers=admin)
    assert r.status_code == 200, r.text
    new = r.json()["code"]
    assert re.fullmatch(r"\d{6}", new)
    assert new != old

    assert _login(client, old).status_code == 401
    assert _login(client, new).status_code == 200


def test_rotate_revoked_muse_does_not_reactivate(client, admin):
    identity, _ = _make_muse(client, admin)
    client.post(f"/api/v1/muse/identities/{identity['id']}/revoke", headers=admin)

    r = client.post(f"/api/v1/muse/identities/{identity['id']}/rotate", headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["identity"]["active"] is False
    assert _login(client, r.json()["code"]).status_code == 401


def test_env_code_still_works(client, monkeypatch):
    """Backward compat: muse-gen-1..4 production vẫn dùng VIDEO_AGENT_CODES."""
    monkeypatch.setenv("VIDEO_AGENT_CODES", "997333:muse-env-1:ingest")
    r = _login(client, "997333")
    assert r.status_code == 200, r.text
    assert r.json()["identity"] == "muse-env-1"
    assert r.json()["scope"] == "ingest"


def test_five_wrong_codes_still_lock_out(client):
    for i in range(4):
        r = _login(client, "000000")
        assert r.status_code == 401, f"lần {i + 1}: {r.text}"
    assert _login(client, "000000").status_code == 429
    # Đang khoá thì mã đúng cũng không vào — nếu không, khoá vô nghĩa.
    assert _login(client, "997333").status_code == 429


def test_non_manager_cannot_manage_identities(client, admin):
    identity, _ = _make_muse(client, admin)
    ingest = {"Authorization": "Bearer test-ingest"}
    assert client.get("/api/v1/muse/identities", headers=ingest).status_code == 403
    assert _create(client, ingest, _uname()).status_code == 403
    assert client.post(f"/api/v1/muse/identities/{identity['id']}/revoke",
                       headers=ingest).status_code == 403
    assert client.post(f"/api/v1/muse/identities/{identity['id']}/rotate",
                       headers=ingest).status_code == 403


def test_admin_scope_is_rejected(client, admin):
    r = _create(client, admin, _uname(), scope="admin")
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "invalid_scope"


def test_manager_scope_allowed_but_admin_is_not(client, admin):
    """`manager` phải tạo được: khi bỏ hết mã trong `.env`, muse điều phối
    (`muse-boss`) cần manager để dùng board privileged / freeze / quản mã.
    `admin` thì tuyệt đối không — chỉ PIN owner mới vào được admin."""
    r = _create(client, admin, _uname(), scope="manager")
    assert r.status_code == 200, r.text
    assert r.json()["identity"]["scope"] == "manager"
    assert _create(client, admin, _uname(), scope="admin").status_code == 422


def test_list_never_leaks_code_or_hash(client, admin):
    _make_muse(client, admin)
    r = client.get("/api/v1/muse/identities", headers=admin)
    assert r.status_code == 200, r.text
    raw = r.text
    assert "code_hash" not in raw
    assert '"code"' not in raw
    for row in r.json()["identities"]:
        assert "code_hash" not in row
        assert "code" not in row


def test_duplicate_name_is_409(client, admin):
    name = _uname()
    assert _create(client, admin, name).status_code == 200
    r = _create(client, admin, name)
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "name_taken"


def test_token_works_after_static_api_keys_removed(client, admin, monkeypatch):
    """Bỏ VIDEO_API_KEYS là mục tiêu thật của pha 0 — nhưng token phải còn dùng được.

    Regression: nhánh `Authorization: Bearer <token>` từng nằm trong `if keys:`,
    nên khi không còn key tĩnh thì muse đăng nhập OK mà gọi API nào cũng 401
    "API keys unconfigured". Test này khoá lại: không key tĩnh ⇒ token vẫn vào.
    """
    from backend.app.main import auth

    _, code = _make_muse(client, admin)
    token = _login(client, code).json()["token"]

    monkeypatch.delenv("VIDEO_API_KEYS", raising=False)
    monkeypatch.setattr(auth, "keys", {}, raising=False)

    ok = client.get("/api/v1/todos", headers={"Authorization": f"Bearer {token}"})
    assert ok.status_code == 200, ok.text

    bad = client.get("/api/v1/todos", headers={"Authorization": "Bearer khong-phai-token"})
    assert bad.status_code == 401, bad.text
