"""Giới hạn nhịp theo từng muse — cái phanh cho ~50 agent độc lập.

Vì sao: mỗi lần upload clip tốn tiền gen video và đĩa thật; mỗi phiếu chấm tốn
thời gian người duyệt. Một muse kẹt trong vòng lặp lỗi có thể bắn hàng trăm
clip/giờ. Module này đếm event trong cửa sổ trượt và chặn khi vượt hạn mức.

Hai nguyên tắc:

  - **`check` không ghi.** Nó chỉ đếm. Nhờ vậy caller quyết định ghi *trước*
    hay *sau* việc đắt tiền: `check` → làm việc → `record` (đếm lần đã xong),
    hoặc `check` → `record` → làm việc (đếm lần đã nhận).
  - **Hạn mức đọc từ env mỗi lần gọi**, không cache: sửa `.env` là có hiệu lực
    ngay, và một giá trị sai không thể làm phanh biến mất vĩnh viễn.

Bảng `muse_rate_events` do supervisor tạo (store.py), module này chỉ đọc/ghi.
"""
from __future__ import annotations

import math
import os
import random
from typing import Any, Mapping

from . import new_id, now

# action -> (limit, window_sec). 60 upload/giờ/con = 3000/giờ toàn hệ ở 50 con:
# rộng cho muse khoẻ, chỉ chặn vòng lặp lỗi.
DEFAULT_LIMITS: dict[str, tuple[int, int]] = {
    "upload": (60, 3600),
    "review": (300, 3600),
    "claim": (600, 3600),
    "heartbeat": (600, 3600),
}

_ENV_KEYS: dict[str, str] = {
    action: f"MUSE_RATE_{action.upper()}_PER_HOUR" for action in DEFAULT_LIMITS
}

# Dọn event cũ hơn 24h mỗi lần ghi với xác suất ~1/50 — không cần cron, bảng
# không phình mãi. 24h > mọi cửa sổ (3600s) nên không bao giờ xoá event đang đếm.
PRUNE_AFTER_SEC = 24 * 3600
_PRUNE_PROBABILITY = 0.02


class RateLimitError(Exception):
    """Vượt hạn mức — route đổi thành 429 kèm `Retry-After`."""

    status_code = 429

    def __init__(self, retry_after: int, limit: int, window_sec: int,
                 action: str) -> None:
        self.retry_after = retry_after
        self.limit = limit
        self.window_sec = window_sec
        self.action = action
        super().__init__(
            f"Vượt hạn mức {action}: {limit} lần/{window_sec}s. "
            f"Thử lại sau {retry_after}s."
        )


def limits_from_env(env: Mapping[str, str] | None = None
                    ) -> dict[str, tuple[int, int]]:
    """Hạn mức hiệu lực, env ghi đè từng action.

    Giá trị hỏng (không phải số, âm, hoặc 0) **rơi về mặc định**: một lỗi gõ
    trong `.env` không được phép tắt phanh, cũng không được khoá mọi người ra
    ngoài (limit 0 = chặn tất cả). Cửa sổ luôn 3600s.
    """
    source = os.environ if env is None else env
    out = dict(DEFAULT_LIMITS)
    for action, (default_limit, window_sec) in DEFAULT_LIMITS.items():
        raw = source.get(_ENV_KEYS[action])
        if raw is None:
            continue
        try:
            value = int(str(raw).strip())
        except (TypeError, ValueError):
            continue
        if value <= 0:
            continue
        out[action] = (value, window_sec)
    return out


def _limit_for(action: str, limits: dict[str, tuple[int, int]] | None
               ) -> tuple[int, int]:
    """(limit, window_sec) cho action. Action lạ là lỗi lập trình → KeyError."""
    if action not in DEFAULT_LIMITS:
        raise KeyError(action)
    table = limits_from_env() if limits is None else limits
    pair = table.get(action)
    if pair is None:
        # Dict tự truyền thiếu action: dùng mặc định thay vì cho qua vô hạn.
        pair = DEFAULT_LIMITS[action]
    limit, window_sec = pair
    return int(limit), int(window_sec)


def check(store, identity: str, action: str, *, now_ts: float | None = None,
          limits: dict[str, tuple[int, int]] | None = None) -> int:
    """Đếm event trong cửa sổ; trả count, hoặc raise `RateLimitError`.

    Không ghi gì. Cửa sổ trượt, biên dùng `at > now - window_sec` (strict):
    event đúng `window_sec` tuổi đã ra khỏi cửa sổ.
    """
    limit, window_sec = _limit_for(action, limits)
    ts = now() if now_ts is None else now_ts
    rows = store.query(
        "SELECT at FROM muse_rate_events "
        "WHERE identity=? AND action=? AND at>? ORDER BY at",
        (identity, action, ts - window_sec),
    )
    count = len(rows)
    if count >= limit:
        oldest = rows[0]["at"]
        # Event cũ nhất rơi khỏi cửa sổ khi nào → chờ tới lúc đó là có slot.
        retry_after = max(1, math.ceil(oldest + window_sec - ts))
        raise RateLimitError(retry_after, limit, window_sec, action)
    return count


def record(store, identity: str, action: str, *,
           now_ts: float | None = None) -> None:
    """Ghi một event. Thỉnh thoảng dọn event cũ của chính identity này."""
    if action not in DEFAULT_LIMITS:
        raise KeyError(action)
    ts = now() if now_ts is None else now_ts
    store.execute(
        "INSERT INTO muse_rate_events(id, identity, action, at) VALUES (?,?,?,?)",
        (new_id("mre"), identity, action, ts),
    )
    if random.random() < _PRUNE_PROBABILITY:
        _prune(store, identity, ts)


def _prune(store, identity: str, now_ts: float | None = None) -> int:
    """Xoá event của `identity` cũ hơn 24h. Trả số row đã xoá.

    Tách riêng để test gọi thẳng, không phụ thuộc `random`.
    """
    ts = now() if now_ts is None else now_ts
    return store.execute(
        "DELETE FROM muse_rate_events WHERE identity=? AND at<?",
        (identity, ts - PRUNE_AFTER_SEC),
    )


def usage(store, identity: str, action: str, *, now_ts: float | None = None,
          limits: dict[str, tuple[int, int]] | None = None) -> dict[str, Any]:
    """Ảnh chụp cho log/metrics — count hiện tại và hạn mức, không raise."""
    limit, window_sec = _limit_for(action, limits)
    ts = now() if now_ts is None else now_ts
    row = store.query_one(
        "SELECT COUNT(*) AS n FROM muse_rate_events "
        "WHERE identity=? AND action=? AND at>?",
        (identity, action, ts - window_sec),
    )
    count = int(row["n"]) if row else 0
    return {"identity": identity, "action": action, "count": count,
            "limit": limit, "window_sec": window_sec,
            "remaining": max(0, limit - count)}
