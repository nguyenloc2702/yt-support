"""Muse identities — danh tính từng muse nằm trong DB, mỗi muse một mã 6 số riêng.

Vì sao: `VIDEO_AGENT_CODES` là env var, nên thêm muse thứ 10 phải sửa file rồi
restart server, và không thu hồi được một muse mà không ảnh hưởng muse khác.
Bảng `muse_identities` cho mỗi muse một row: bật/tắt (`active`), xoay mã
(`rotate`), và biết ai tạo/lần đăng nhập cuối.

Điểm bảo mật quan trọng: **không lưu `sha256(code)`**. Mã 6 số chỉ có 10^6 giá
trị nên hash trần bị rainbow table đảo ngược trong vài giây. Ta lưu
`HMAC-SHA256(session_secret(), code)`: tất định (tra được bằng hash) nhưng vô
dụng với kẻ chỉ có file DB.

Mã thô chỉ trả về đúng một lần, lúc tạo/xoay — không endpoint nào đọc lại được,
không dòng log nào chứa nó.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from typing import Any

from .config import agent_codes, session_secret

ALLOWED_SCOPES = frozenset({"read", "ingest", "manager"})
CODE_DIGITS = 6
MAX_CODE_ATTEMPTS = 500
MAX_ID_ATTEMPTS = 100

# Trùng với _IDENTITY_RE của auth: identity đi vào token dạng `exp.id.scope.mac`,
# nên tên chứa '.' hay ký tự lạ sẽ tạo ra token không verify được.
_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# Không bao giờ select *: `code_hash` không được rời khỏi module này.
_COLUMNS = ("id, name, scope, active, note, created_by, created_at, "
            "revoked_at, last_login_at")


class MuseIdentityError(Exception):
    """Lỗi nghiệp vụ — route đổi thành ApiError(status, message, code)."""

    def __init__(self, status_code: int, message: str, code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def code_hash(code: str) -> str:
    """HMAC-SHA256(session_secret(), code) hex — keyed nên DB lộ cũng vô dụng."""
    key = session_secret().encode()
    return hmac.new(key, (code or "").encode(), hashlib.sha256).hexdigest()


def _public(row: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in row.items() if k != "code_hash"}
    out["active"] = bool(out.get("active"))
    return out


def _get(store, identity_id: str) -> dict[str, Any]:
    row = store.query_one(
        f"SELECT {_COLUMNS} FROM muse_identities WHERE id=?", (identity_id,))
    if not row:
        raise MuseIdentityError(404, f"Không có muse identity: {identity_id}", "not_found")
    return row


def _new_id(store) -> str:
    for _ in range(MAX_ID_ATTEMPTS):
        ident_id = "mus_" + secrets.token_hex(4)
        if not store.query_one("SELECT 1 FROM muse_identities WHERE id=?", (ident_id,)):
            return ident_id
    raise MuseIdentityError(503, "Không sinh được id muse — thử lại.", "id_exhausted")


def _allocate_code(store) -> str:
    """Sinh mã 6 số không trùng muse khác và không trùng VIDEO_AGENT_CODES."""
    env_codes = agent_codes()
    for _ in range(MAX_CODE_ATTEMPTS):
        code = f"{secrets.randbelow(10 ** CODE_DIGITS):0{CODE_DIGITS}d}"
        if code in env_codes:
            continue
        if store.query_one(
                "SELECT 1 FROM muse_identities WHERE code_hash=?", (code_hash(code),)):
            continue
        return code
    raise MuseIdentityError(503, "Không sinh được mã không trùng — thử lại.",
                            "code_exhausted")


def create_identity(store, name: str, scope: str = "ingest",
                    note: str | None = None, actor: str = "owner"
                    ) -> tuple[dict[str, Any], str]:
    """Tạo muse mới. Trả (identity, code) — `code` chỉ thấy được đúng lần này."""
    if not isinstance(name, str) or not _NAME_RE.match(name.strip()):
        raise MuseIdentityError(
            422, "Tên muse phải khớp ^[A-Za-z0-9_-]{1,64}$ (không dấu chấm).",
            "invalid_name")
    name = name.strip()
    if scope not in ALLOWED_SCOPES:
        raise MuseIdentityError(
            422,
            f"scope phải là một trong {sorted(ALLOWED_SCOPES)} "
            "(admin chỉ vào được bằng PIN owner).",
            "invalid_scope")
    if store.query_one("SELECT 1 FROM muse_identities WHERE name=?", (name,)):
        raise MuseIdentityError(409, f"Tên muse đã tồn tại: {name}", "name_taken")

    code = _allocate_code(store)
    ident_id = _new_id(store)
    now_ts = time.time()
    try:
        store.execute(
            "INSERT INTO muse_identities "
            "(id, name, code_hash, scope, active, note, created_by, created_at) "
            "VALUES (?,?,?,?,1,?,?,?)",
            (ident_id, name, code_hash(code), scope, note, actor, now_ts),
        )
    except sqlite3.IntegrityError:
        # Đua nhau giữa hai request: ai tới sau nhận 409, không ghi đè.
        if store.query_one("SELECT 1 FROM muse_identities WHERE name=?", (name,)):
            raise MuseIdentityError(409, f"Tên muse đã tồn tại: {name}", "name_taken")
        raise MuseIdentityError(409, "Mã muse vừa bị trùng — thử lại.", "code_taken")
    return _public(_get(store, ident_id)), code


def revoke_identity(store, identity_id: str, actor: str = "owner") -> dict[str, Any]:
    """Tắt muse: `active=0`, ghi `revoked_at` một lần. Lần đăng nhập kế tiếp fail."""
    _get(store, identity_id)
    now_ts = time.time()
    store.execute(
        "UPDATE muse_identities SET active=0, revoked_at=COALESCE(revoked_at, ?) "
        "WHERE id=?", (now_ts, identity_id))
    return _public(_get(store, identity_id))


def rotate_code(store, identity_id: str, actor: str = "owner"
                ) -> tuple[dict[str, Any], str]:
    """Đổi mã: mã cũ chết ngay. Không đụng `active` — muse đã bị thu hồi vẫn
    ở trạng thái thu hồi, xoay mã không âm thầm bật lại."""
    _get(store, identity_id)
    code = _allocate_code(store)
    store.execute("UPDATE muse_identities SET code_hash=? WHERE id=?",
                  (code_hash(code), identity_id))
    return _public(_get(store, identity_id)), code


def list_identities(store) -> list[dict[str, Any]]:
    rows = store.query(f"SELECT {_COLUMNS} FROM muse_identities ORDER BY name")
    return [_public(r) for r in rows]


def find_active_by_code(store, code: str) -> dict[str, Any] | None:
    """Tra mã đang hoạt động. Row trả về không có `code_hash`."""
    code = (code or "").strip()
    if not code:
        return None
    return store.query_one(
        f"SELECT {_COLUMNS} FROM muse_identities WHERE code_hash=? AND active=1",
        (code_hash(code),))


def touch_login(store, identity_id: str, ts: float | None = None) -> None:
    store.execute("UPDATE muse_identities SET last_login_at=? WHERE id=?",
                  (ts if ts is not None else time.time(), identity_id))
