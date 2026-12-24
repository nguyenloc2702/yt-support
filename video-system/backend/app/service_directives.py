"""Owner directives — lời nhắn trực tiếp từ owner cho ĐÚNG MỘT muse.

Là hàng ưu tiên số 1 của `GET /api/v1/work/next`: chỉ `caller == target` mới
nhận `reason="owner_directive"`; muse khác không bao giờ thấy dòng này và vẫn
nhận việc bình thường. Bảng riêng `muse_direct_tasks`, tự tạo khi cần — không
đụng bảng cũ. Vòng đời: `open` → (work/next phát) `claimed` → (muse nộp) `done`.
"""
from __future__ import annotations

from typing import Any

from .store import new_id, now

DEFAULT_TARGET = "muse-02"

_DDL = """
CREATE TABLE IF NOT EXISTS muse_direct_tasks (
  id TEXT PRIMARY KEY,
  target TEXT NOT NULL DEFAULT 'muse-02',
  message TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open',   -- open | claimed | done
  reply TEXT,
  created_at REAL NOT NULL,
  claimed_at REAL,
  done_at REAL
)
"""
_COLS = "id, target, message, status, reply, created_at, claimed_at, done_at"


def _ensure(store) -> None:
    store.execute(_DDL)


def create(store, message: str, target: str | None = None) -> dict[str, Any]:
    _ensure(store)
    msg = (message or "").strip()
    if not msg:
        raise ValueError("message không được rỗng")
    row = {
        "id": new_id("drc"),
        "target": (target or "").strip() or DEFAULT_TARGET,
        "message": msg,
        "status": "open",
        "reply": None,
        "created_at": now(),
    }
    store.execute(
        "INSERT INTO muse_direct_tasks (id, target, message, status, created_at) VALUES (?,?,?,?,?)",
        (row["id"], row["target"], row["message"], row["status"], row["created_at"]),
    )
    return row


def next_for(store, caller: str) -> dict[str, Any] | None:
    """Directive `open` đầu tiên của đúng `caller`; phát xong đánh dấu `claimed`."""
    _ensure(store)
    for _ in range(3):  # hiếm: 2 request cùng muse đua nhau — thử dòng kế
        row = store.query_one(
            f"SELECT {_COLS} FROM muse_direct_tasks "
            "WHERE target=? AND status='open' ORDER BY created_at, id LIMIT 1",
            (caller,),
        )
        if not row:
            return None
        if store.cas_update(
            "UPDATE muse_direct_tasks SET status='claimed', claimed_at=? "
            "WHERE id=? AND status='open'",
            (now(), row["id"]),
        ):
            return store.query_one(
                f"SELECT {_COLS} FROM muse_direct_tasks WHERE id=?", (row["id"],))
    return None


def done(store, directive_id: str, caller: str, reply: str = "") -> dict[str, Any]:
    """Muse `target` báo cáo xong. Sai người → PermissionError; không có → LookupError."""
    _ensure(store)
    row = store.query_one(f"SELECT {_COLS} FROM muse_direct_tasks WHERE id=?", (directive_id,))
    if not row:
        raise LookupError(directive_id)
    if row["target"] != caller:
        raise PermissionError(f"directive {directive_id} thuộc {row['target']}, không phải {caller}")
    text = (reply or "").strip()
    ts = now()
    store.execute(
        "UPDATE muse_direct_tasks SET status='done', reply=?, done_at=? WHERE id=?",
        (text, ts, directive_id),
    )
    return {**row, "status": "done", "reply": text, "done_at": ts}


def list_all(store, limit: int = 100) -> list[dict[str, Any]]:
    _ensure(store)
    return store.query(
        f"SELECT {_COLS} FROM muse_direct_tasks ORDER BY created_at DESC, id DESC LIMIT ?",
        (max(1, min(int(limit or 100), 500)),),
    )
