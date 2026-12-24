"""Công tắc vận hành toàn hệ — bảng `system_flags`.

Hiện chỉ có một cờ: `freeze` (mục 3c.3 của `docs/plan_muse_swarm_v2.md`).

Vì sao cần: với ~100 muse độc lập, khi phát hiện gen sai hàng loạt (prompt sai,
reference sai, model đổi) thì phải **ngừng giao việc trong một lệnh**, không đi
tắt từng job. Freeze **không xoá gì** và **không chặn đọc/sửa** — owner vẫn xem
được, vẫn sửa được, vẫn ráp được. Nó chỉ chặn 2 cửa tiêu tiền:

  - `next_shot` không giao việc mới (trả `system_frozen` thay vì shot);
  - `preflight_upload` từ chối upload (409) **trước khi đọc media**, để không
    tốn vài chục MB rồi mới bị chặn.

Ghi/đọc bằng text để không phải migration khi thêm cờ mới. Không cache: đọc
1 row theo PRIMARY KEY, SQLite trả trong micro-giây, mà cache sai một cờ thì
hậu quả đắt hơn nhiều.
"""
from __future__ import annotations

import time
from typing import Any

FREEZE = "freeze"
WORK_PRIORITY = "work_priority"

VALID_WORK_PRIORITIES: tuple[str, ...] = (
    "default",
    "blind_gate",
    "shadow_prompt",
    "shot_split",
    "prompt_review",
    "needs_prompt_revision",
    "needs_prompt_draft",
    "feedback_regen",
    "needs_keyframe",
    "red_regen",
    "empty_ready",
    "script_pending",
    "character_review",
    "needs_character_sheet",
)

DISPATCHER_PRIORITIES: frozenset[str] = frozenset({
    "prompt_review",
    "needs_prompt_revision",
    "needs_prompt_draft",
    "feedback_regen",
    "needs_keyframe",
    "red_regen",
    "empty_ready",
    "script_pending",
    "character_review",
    "needs_character_sheet",
})


def get_work_priority(store) -> str | None:
    """Trả tên bucket ưu tiên toàn cục hiện tại, hoặc None nếu chạy thứ tự mặc định."""
    val = (get_flag(store, WORK_PRIORITY, "") or "").strip().lower()
    if not val or val in {"default", "none", "0", "off"}:
        return None
    return val if val in VALID_WORK_PRIORITIES else None


def work_priority_state(store) -> dict[str, Any]:
    """Trạng thái đầy đủ của cờ ưu tiên điều phối /api/v1/work/next."""
    row = store.query_one("SELECT * FROM system_flags WHERE key=?", (WORK_PRIORITY,))
    if not row:
        return {
            "priority": None,
            "reason": None,
            "updated_by": None,
            "updated_at": None,
            "valid_values": list(VALID_WORK_PRIORITIES),
        }
    raw = (row["value"] or "").strip().lower()
    prio = None if (not raw or raw in {"default", "none", "0", "off"}) else raw
    return {
        "priority": prio,
        "reason": row.get("reason"),
        "updated_by": row.get("updated_by"),
        "updated_at": row.get("updated_at"),
        "valid_values": list(VALID_WORK_PRIORITIES),
    }


def set_work_priority(
    store, priority: str | None, actor: str, reason: str | None = None
) -> dict[str, Any]:
    val = (priority or "default").strip().lower()
    if val in {"", "none", "0", "off"}:
        val = "default"
    if val not in VALID_WORK_PRIORITIES:
        raise ValueError(
            f"priority không hợp lệ: {priority!r}. Hợp lệ: {', '.join(VALID_WORK_PRIORITIES)}"
        )
    set_flag(store, WORK_PRIORITY, val, actor, None if val == "default" else reason)
    return work_priority_state(store)


def get_flag(store, key: str, default: str | None = None) -> str | None:
    row = store.query_one("SELECT value FROM system_flags WHERE key=?", (key,))
    return row["value"] if row else default


def set_flag(store, key: str, value: str, actor: str, reason: str | None = None) -> dict[str, Any]:
    t = time.time()
    store.execute(
        "INSERT INTO system_flags(key, value, reason, updated_by, updated_at) "
        "VALUES(?,?,?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, reason=excluded.reason, "
        "updated_by=excluded.updated_by, updated_at=excluded.updated_at",
        (key, str(value), reason, actor, t),
    )
    return {"key": key, "value": str(value), "reason": reason,
            "updated_by": actor, "updated_at": t}


def is_frozen(store) -> bool:
    return (get_flag(store, FREEZE, "0") or "0") not in {"0", "", "false", "off"}


def freeze_state(store) -> dict[str, Any]:
    """Trạng thái đầy đủ để trả về UI/bot — gồm lý do và ai bật."""
    row = store.query_one("SELECT * FROM system_flags WHERE key=?", (FREEZE,))
    if not row:
        return {"frozen": False, "reason": None, "updated_by": None, "updated_at": None}
    return {
        "frozen": (row["value"] or "0") not in {"0", "", "false", "off"},
        "reason": row.get("reason"),
        "updated_by": row.get("updated_by"),
        "updated_at": row.get("updated_at"),
    }


def set_freeze(store, frozen: bool, actor: str, reason: str | None = None) -> dict[str, Any]:
    """Bật/tắt freeze. Không xoá row — giữ lịch sử ai bật và vì sao."""
    return set_flag(store, FREEZE, "1" if frozen else "0", actor,
                    reason if frozen else None)


def frozen_error(store) -> str | None:
    """Chuỗi lý do nếu đang freeze, None nếu không — dùng trực tiếp trong message."""
    st = freeze_state(store)
    if not st["frozen"]:
        return None
    return st["reason"] or "owner đã đóng băng nhận việc (/dung)"
