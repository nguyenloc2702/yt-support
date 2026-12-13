"""Công tắc sản xuất theo job + hàng đợi FIFO.

Owner chốt: muse **chỉ** được ùa vào job đã bật. Bật nhiều job thì chạy lần
lượt — job cũ xong mới sang job mới. Không có cơ chế này thì 54 muse chia nhau
21 job, job nào cũng dở dang, không job nào xong.

"Xong" ở đây là **xong việc của muse**: mọi shot có clip và mỗi clip đủ phiếu.
Ráp và xuất bản là việc sau, không giữ chỗ trong hàng đợi.
"""
from __future__ import annotations

from typing import Any

from .store import Store, now

APPROVALS_NEEDED = 2


class QueueError(Exception):
    def __init__(self, status_code: int, message: str, code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def _row(store: Store, item_id: str) -> dict | None:
    r = store.query_one("SELECT * FROM production_queue WHERE item_id=?", (item_id,))
    return dict(r) if r else None


def is_enabled(store: Store, item_id: str) -> bool:
    r = _row(store, item_id)
    return bool(r and int(r.get("enabled") or 0) == 1 and not r.get("finished_at"))


def active_item(store: Store) -> str | None:
    """Job đang được phép chạy: job bật sớm nhất mà chưa xong."""
    # Phải join items: một job đã completed/deleted mà còn nằm trong hàng đợi sẽ
    # chặn TOÀN BỘ hệ (nó là "job đầu", nhưng không eligible ⇒ không ai được
    # việc). Đây là lỗi đã làm sập dispatch trong test.
    r = store.query_one(
        "SELECT q.item_id FROM production_queue q JOIN items i ON i.id = q.item_id "
        "WHERE q.enabled=1 AND q.finished_at IS NULL "
        "AND i.status NOT IN ('completed','deleted') "
        "ORDER BY q.enabled_at ASC, q.item_id ASC LIMIT 1")
    return r["item_id"] if r else None


def may_dispatch(store: Store, item_id: str) -> bool:
    """Có được giao việc cho job này không (đã bật + đang là job đầu hàng đợi)."""
    if not is_enabled(store, item_id):
        return False
    active = active_item(store)
    return active is None or active == item_id


def set_enabled(store: Store, item_id: str, enabled: bool, actor: str,
                note: str | None = None, force: bool = False) -> dict[str, Any]:
    item = store.query_one("SELECT id, status FROM items WHERE id=?", (item_id,))
    if item is None or item.get("status") == "deleted":
        raise QueueError(404, "Không có job này.", "unknown_item")
    t = now()
    existing = _row(store, item_id)
    if enabled:
        if existing and int(existing.get("enabled") or 0) == 1 and not existing.get("finished_at"):
            return snapshot(store, item_id)  # idempotent
        # CHUẨN SẢN XUẤT: chỉ bật được job đã đạt chuẩn. Đây là cửa duy nhất
        # chặn tiền — tạo và sửa job thì tự do, thả muse vào thì phải đạt.
        if not force:
            from . import service_standard as std
            report = std.evaluate(store, item_id)
            if not report.get("pass"):
                raise QueueError(
                    409,
                    "Job chưa đạt chuẩn sản xuất. " + " | ".join(
                        report.get("fixes") or [])[:700],
                    "standard_not_met")
        # CHUẨN SẢN XUẤT: chỉ bật được job đã đạt chuẩn. Đây là cửa duy nhất
        # chặn tiền — tạo và sửa job thì tự do, thả muse vào thì phải đạt.
        if not force:
            from . import service_standard as std
            report = std.evaluate(store, item_id)
            if not report.get("pass"):
                raise QueueError(
                    409,
                    "Job chưa đạt chuẩn sản xuất. " + " | ".join(
                        report.get("fixes") or [])[:700],
                    "standard_not_met")
        store.execute(
            "INSERT INTO production_queue (item_id, enabled, enabled_at, enabled_by, "
            "finished_at, note) VALUES (?,1,?,?,NULL,?) "
            "ON CONFLICT(item_id) DO UPDATE SET enabled=1, enabled_at=?, "
            "enabled_by=?, finished_at=NULL, note=?",
            (item_id, t, actor, note, t, actor, note))
    else:
        store.execute(
            "INSERT INTO production_queue (item_id, enabled, enabled_at, enabled_by, "
            "finished_at, note) VALUES (?,0,NULL,?,NULL,?) "
            "ON CONFLICT(item_id) DO UPDATE SET enabled=0, enabled_at=NULL, note=?",
            (item_id, actor, note, note))
    return snapshot(store, item_id)


def _progress(store: Store, item_id: str) -> dict[str, Any]:
    row = store.query_one(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN video_hash IS NOT NULL THEN 1 ELSE 0 END) AS with_clip "
        "FROM shots WHERE item_id=? AND status != 'superseded'", (item_id,))
    total = int((row or {}).get("total") or 0)
    with_clip = int((row or {}).get("with_clip") or 0)
    # Clip "xanh" = đủ 2 phiếu pass, không có fail.
    # `shot_reviews.verdict` chỉ có hai giá trị `pass` / `fail` (xem
    # `service_board` chỗ ghi phiếu). Bản cũ lọc `'approve'` / `'reject'` —
    # từ vựng của `keyframe_reviews`, không phải bảng này — nên đếm ra 0 mãi.
    # Đo trên prod 2026-12-14: ISS có 81/82 shot đủ 2 phiếu pass, query cũ trả 0,
    # kéo theo `complete` luôn False và `finish_if_done` không bao giờ đóng job.
    green = store.query_one(
        "SELECT COUNT(*) AS n FROM ("
        "  SELECT shot_index FROM shot_reviews WHERE item_id=? AND stale=0 "
        "  GROUP BY shot_index "
        "  HAVING SUM(CASE WHEN verdict='pass' THEN 1 ELSE 0 END) >= ? "
        "     AND SUM(CASE WHEN verdict='fail' THEN 1 ELSE 0 END) = 0"
        ")", (item_id, APPROVALS_NEEDED))
    return {"total_shots": total, "shots_with_clip": with_clip,
            "shots_green": int((green or {}).get("n") or 0)}


def snapshot(store: Store, item_id: str) -> dict[str, Any]:
    r = _row(store, item_id) or {}
    prog = _progress(store, item_id)
    return {
        "item_id": item_id,
        "enabled": bool(int(r.get("enabled") or 0)),
        "is_active": may_dispatch(store, item_id),
        "enabled_at": r.get("enabled_at"),
        "finished_at": r.get("finished_at"),
        **prog,
        "complete": prog["total_shots"] > 0 and prog["shots_green"] >= prog["total_shots"],
    }


def queue(store: Store) -> dict[str, Any]:
    rows = store.query(
        "SELECT q.item_id, i.title FROM production_queue q "
        "JOIN items i ON i.id = q.item_id "
        "WHERE q.enabled=1 AND q.finished_at IS NULL "
        "AND i.status NOT IN ('completed','deleted') "
        "ORDER BY q.enabled_at ASC, q.item_id ASC")
    active = active_item(store)
    items = []
    for r in rows:
        snap = snapshot(store, r["item_id"])
        snap["title"] = r["title"]
        items.append(snap)
    return {"active": active, "waiting": max(0, len(items) - 1), "items": items}


def finish_if_done(store: Store, item_id: str) -> bool:
    """Đánh dấu xong khi mọi shot đã xanh — mở đường cho job kế tiếp."""
    snap = snapshot(store, item_id)
    if not snap["enabled"] or not snap["complete"]:
        return False
    store.execute(
        "UPDATE production_queue SET finished_at=? WHERE item_id=? AND finished_at IS NULL",
        (now(), item_id))
    return True
