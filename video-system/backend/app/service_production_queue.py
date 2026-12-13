"""Công tắc sản xuất theo job + hàng đợi FIFO.

Owner chốt: muse **chỉ** được ùa vào job đã bật. Bật nhiều job thì chạy lần
lượt — job cũ xong mới sang job mới. Không có cơ chế này thì 54 muse chia nhau
21 job, job nào cũng dở dang, không job nào xong.

"Xong" ở đây là **xong việc của muse**: mọi shot có clip và mỗi clip được một
cửa duyệt chốt — hoặc 2 phiếu `pass` của muse, hoặc blind gate `passed` trên
đúng hash đó. Ráp và xuất bản là việc sau, không giữ chỗ trong hàng đợi.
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


def _has_table(store: Store, name: str) -> bool:
    """Bảng đã tồn tại chưa.

    `blind_gate_tasks` do `service_blind_gate._ensure` tạo LƯỜI — DB mới, DB cũ
    chưa chấm mù lần nào, và cả fixture test đều không có bảng này. Tham chiếu
    thẳng vào một bảng không tồn tại là `OperationalError`, mà `_progress` ném
    thì `snapshot` ném, `queue` ném, `finish_if_done` ném — sập cả hàng đợi chỉ
    vì một tính năng chưa dùng tới. Thiếu bảng thì bỏ qua cửa đó.
    """
    try:
        return store.query_one(
            "SELECT 1 AS ok FROM sqlite_master WHERE type='table' AND name=?",
            (name,)) is not None
    except Exception:  # noqa: BLE001 — không bao giờ để việc dò bảng làm sập
        return False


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
    # Clip "xanh" = có một cửa duyệt THẬT đã cho ĐÚNG cái hash đang nằm trên shot.
    #
    # Hệ thống này có HAI cửa duyệt, và cả hai đều là "hai giám khảo độc lập nói
    # pass trên cùng một artefact":
    #   1. hai phiếu `pass` của muse trong `shot_reviews`, không có `fail` nào;
    #   2. Unified Blind Gate: `blind_gate_tasks.status='passed'` cho clip đó.
    #
    # Bản cũ chỉ biết cửa 1. Nhưng `service_blind_gate._approve_clip` đặt
    # `board_status='green'` mà **không ghi một dòng nào** vào `shot_reviews`
    # — nên clip nào do cửa 2 chốt thì board xanh, bộ đếm vẫn 0, và vì
    # `board_status='green'` nên bucket `waiting_review` cũng không bao giờ
    # giao shot đó cho ai duyệt lại. Shot kẹt vĩnh viễn: xanh trên board, 0 phiếu
    # trong sổ, `complete` luôn False.
    #
    # Đo trên prod 2026-12-14: ISS 81/82 — shot#5 (clip seq 164, sha 3ab75803…)
    # qua blind gate 92/92 với 2 judge pass, `shot_reviews` trống trơn. Đó là
    # lý do duy nhất job không đóng được; 81 shot kia đều có phiếu thật.
    #
    # Cả hai cửa đều phải khớp `s.video_hash`, không phải chỉ khớp `shot_index`:
    # phiếu cho bản cũ không được tính cho bản mới. Đo trên prod lúc sửa:
    # 537/537 phiếu `pass` còn hiệu lực đều khớp hash hiện tại (0 lệch, 0 NULL),
    # nên điều kiện này không đổi con số nào hôm nay — nó chỉ khoá lại để phiếu
    # cũ không lọt vào sau này.
    gate_branch = ""
    if _has_table(store, "blind_gate_tasks"):
        gate_branch = (
            "    OR EXISTS ( "
            "      SELECT 1 FROM blind_gate_tasks b "
            "      WHERE b.item_id=s.item_id AND b.artifact_kind='clip' "
            "        AND b.artifact_sha=s.video_hash AND b.status='passed' "
            "    ) "
        )
    green = store.query_one(
        "SELECT COUNT(*) AS n FROM shots s "
        "WHERE s.item_id=? AND s.status != 'superseded' "
        "  AND s.video_hash IS NOT NULL "
        "  AND ( "
        "    s.video_hash IN ( "
        "      SELECT r.video_hash FROM shot_reviews r "
        "      WHERE r.item_id=s.item_id AND r.shot_index=s.index_num AND r.stale=0 "
        "      GROUP BY r.video_hash "
        "      HAVING SUM(CASE WHEN r.verdict='pass' THEN 1 ELSE 0 END) >= ? "
        "         AND SUM(CASE WHEN r.verdict='fail' THEN 1 ELSE 0 END) = 0 "
        "    ) "
        + gate_branch +
        "  )", (item_id, APPROVALS_NEEDED))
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
