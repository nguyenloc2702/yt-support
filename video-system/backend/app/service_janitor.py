"""Janitor — dọn FILE của artefact đã chết nhưng KHÔNG xoá row audit.

Ba nguồn rác:
  (a) item `deleted` quá TTL — cả thư mục objects/<item_id> còn nguyên;
  (b) blind_gate_tasks `void`/`failed` quá TTL — clip không ai dùng nữa;
  (c) keyframe bị shot đánh `rejected` và không còn task chấm nào mở.

Nguyên tắc an toàn:
  • chỉ unlink file nằm trong VIDEO_DATA_DIR/objects;
  • không theo symlink, không rmtree thứ không phải con trực tiếp của objects;
  • trước khi xoá phải đọc lại DB: row vẫn ở trạng thái candidate, item không
    có production_queue đang bật, clip không còn được todo_videos tham chiếu;
  • mặc định dry-run — phải xin `dry_run=False` mới thật sự đụng đĩa;
  • giữ mọi row DB, ghi 1 event `janitor.purged` / artefact đã dọn.
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from . import new_id
from .service_todos import data_dir
from .store import Store

logger = logging.getLogger("video_system.janitor")


def _objects_root() -> Path:
    return (data_dir() / "objects").resolve()


def _table_exists(store: Store, name: str) -> bool:
    try:
        return store.query_one(
            "SELECT 1 AS ok FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ) is not None
    except Exception:  # noqa: BLE001 — DB chưa migrate xong
        return False


def _safe_file(path: Path) -> Path | None:
    """Trả path đã resolve nếu là file thường nằm TRONG objects và không symlink."""
    try:
        p = Path(path)
        if p.is_symlink():
            return None
        rp = p.resolve()
    except OSError:
        return None
    if _objects_root() not in rp.parents:
        return None
    return rp


# Ảnh trên đĩa KHÔNG mang tên gốc lúc upload. `todo_images.filename` chỉ là tên
# file người dùng gửi lên; nơi lưu thật là `<kind>_<seq:04d>.<ext>` — cùng quy
# ước với `service_todos.get_uploaded_image_path()`. Dùng `filename` để dựng
# đường dẫn thì mọi ảnh đều "không tìm thấy" và janitor im lặng bỏ qua hết.
_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")


def _keyframe_file(item_id: str, seq: int) -> Path | None:
    images_dir = _objects_root() / item_id / "images"
    for ext in _IMAGE_EXTS:
        fp = _safe_file(images_dir / f"keyframe_{int(seq):04d}{ext}")
        if fp is not None and fp.exists():
            return fp
    return None


def _safe_item_dir(path: Path) -> Path | None:
    """Chỉ chấp nhận thư mục là CON TRỰC TIẾP của objects (objects/<item_id>)."""
    try:
        p = Path(path)
        if p.is_symlink():
            return None
        rp = p.resolve()
    except OSError:
        return None
    if rp.parent != _objects_root() or not rp.is_dir():
        return None
    return rp


def _file_size(path: Path) -> int:
    try:
        return int(path.lstat().st_size)
    except OSError:
        return 0


def _collect_files(root: Path) -> list[Path]:
    """Liệt kê file thường dưới root; bỏ qua symlink và không đi vào symlink."""
    out: list[Path] = []
    for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
        for fn in filenames:
            fp = Path(dirpath) / fn
            if fp.is_symlink():
                continue
            out.append(fp)
    return out


def _purge_dir(root: Path) -> int:
    """Xoá file thường + thư mục rỗng dưới root, trả số byte đã giải phóng."""
    freed = 0
    for dirpath, dirnames, filenames in os.walk(root, topdown=False, followlinks=False):
        for fn in filenames:
            fp = Path(dirpath) / fn
            if fp.is_symlink():
                # Không đi xuyên symlink; bỏ nguyên link cho người dọn tay.
                continue
            try:
                sz = fp.lstat().st_size
                fp.unlink()
                freed += sz
            except OSError as exc:  # noqa: BLE001
                logger.warning("janitor: không xoá được %s: %s", fp, exc)
        for dn in dirnames:
            dp = Path(dirpath) / dn
            if dp.is_symlink():
                continue
            try:
                dp.rmdir()
            except OSError:
                pass
    try:
        root.rmdir()
    except OSError:
        pass
    return freed


def _event(store: Store, item_id: str | None, payload: dict[str, Any]) -> None:
    store.execute(
        "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) "
        "VALUES (?,?,?,?,?,?,?)",
        (
            new_id("evt"),
            item_id,
            None,
            "janitor.purged",
            "janitor",
            json.dumps(payload, ensure_ascii=False),
            time.time(),
        ),
    )


def purge_rejected_artefacts(
    store: Store, older_than_days: int = 7, dry_run: bool = True
) -> dict[str, Any]:
    """Dọn file của artefact đã chết. Trả report; dry_run không đụng đĩa/DB."""
    cutoff = time.time() - max(0, int(older_than_days)) * 86400.0
    report: dict[str, Any] = {
        "dry_run": bool(dry_run),
        "items": [],
        "tasks": [],
        "keyframes": [],
        "bytes_freed": 0,
        "skipped": [],
    }
    skipped: list[dict[str, Any]] = report["skipped"]
    purged_items: set[str] = set()

    # -- (a) item đã soft-delete quá TTL -------------------------------------
    if _table_exists(store, "items"):
        for r in store.query(
            "SELECT id FROM items WHERE status='deleted' AND updated_at < ? ORDER BY updated_at",
            (cutoff,),
        ):
            iid = r["id"]
            fresh = store.query_one("SELECT status, updated_at FROM items WHERE id=?", (iid,))
            if (
                not fresh
                or fresh["status"] != "deleted"
                or float(fresh.get("updated_at") or 0) >= cutoff
            ):
                skipped.append({"kind": "item", "id": iid, "reason": "no_longer_candidate"})
                continue
            if _table_exists(store, "production_queue"):
                pq = store.query_one(
                    "SELECT enabled FROM production_queue WHERE item_id=?", (iid,)
                )
                if pq and int(pq.get("enabled") or 0) == 1:
                    skipped.append(
                        {"kind": "item", "id": iid, "reason": "production_queue_enabled"}
                    )
                    continue
            dir_path = _safe_item_dir(_objects_root() / iid)
            if dir_path is None:
                skipped.append(
                    {"kind": "item", "id": iid, "reason": "unsafe_or_missing_dir"}
                )
                continue
            files = _collect_files(dir_path)
            size = sum(_file_size(f) for f in files)
            if dry_run:
                report["bytes_freed"] += size
                purged_items.add(iid)
                report["items"].append(
                    {"item_id": iid, "files": len(files), "bytes": size}
                )
            else:
                freed = _purge_dir(dir_path)
                report["bytes_freed"] += freed
                purged_items.add(iid)
                _event(store, iid, {"kind": "item", "item_id": iid, "bytes": freed})
                report["items"].append(
                    {"item_id": iid, "files": len(files), "bytes": freed}
                )

    # -- (b) blind_gate_task void/failed quá TTL -----------------------------
    if _table_exists(store, "blind_gate_tasks"):
        for r in store.query(
            "SELECT task_id FROM blind_gate_tasks "
            "WHERE status IN ('void','failed') AND created_at < ?",
            (cutoff,),
        ):
            tid = r["task_id"]
            fresh = store.query_one(
                "SELECT status, item_id, artifact_kind, artifact_seq "
                "FROM blind_gate_tasks WHERE task_id=?",
                (tid,),
            )
            if not fresh or fresh["status"] not in ("void", "failed"):
                skipped.append({"kind": "task", "id": tid, "reason": "no_longer_candidate"})
                continue
            iid = fresh["item_id"]
            if iid in purged_items:
                skipped.append({"kind": "task", "id": tid, "reason": "covered_by_item_purge"})
                continue
            kind = fresh["artifact_kind"]
            seq = int(fresh["artifact_seq"])
            if kind != "clip":
                # keyframe do nhánh (c) lo (có re-check shot); thumbnail chưa có
                # quy ước đường dẫn chắc chắn → để người quyết.
                skipped.append(
                    {"kind": "task", "id": tid, "reason": f"artifact_kind_{kind}_deferred"}
                )
                continue
            if _table_exists(store, "todo_videos") and store.query_one(
                "SELECT 1 AS ok FROM todo_videos WHERE item_id=? AND seq_num=?", (iid, seq)
            ):
                skipped.append({"kind": "task", "id": tid, "reason": "clip_still_live"})
                continue
            fp = _safe_file(_objects_root() / iid / "videos" / f"seq_{seq:04d}.mp4")
            if fp is None or not fp.exists():
                skipped.append(
                    {"kind": "task", "id": tid, "reason": "unsafe_or_missing_file"}
                )
                continue
            size = _file_size(fp)
            if dry_run:
                report["bytes_freed"] += size
                report["tasks"].append({"task_id": tid, "file": str(fp), "bytes": size})
            else:
                try:
                    fp.unlink()
                except OSError as exc:  # noqa: BLE001
                    skipped.append({"kind": "task", "id": tid, "reason": f"unlink_failed:{exc}"})
                    continue
                report["bytes_freed"] += size
                _event(
                    store,
                    iid,
                    {
                        "kind": "gate_task",
                        "task_id": tid,
                        "artifact_kind": kind,
                        "artifact_seq": seq,
                        "bytes": size,
                    },
                )
                report["tasks"].append({"task_id": tid, "file": str(fp), "bytes": size})

    # -- (c) keyframe của shot rejected, không còn task mở --------------------
    if _table_exists(store, "todo_images") and _table_exists(store, "shots"):
        has_tasks = _table_exists(store, "blind_gate_tasks")
        # Cố ý KHÔNG lọc task đang mở ở SQL: lọc ở đây thì ảnh bị bỏ qua mà
        # không xuất hiện trong `skipped`, owner không biết vì sao nó còn nằm
        # lại. Điều kiện thật nằm ở nhánh `open_gate_task` bên dưới.
        rows = store.query(
            "SELECT ti.id, ti.item_id, ti.seq_num, ti.shot_index, ti.filename "
            "FROM todo_images ti WHERE ti.kind='keyframe' "
            "AND EXISTS (SELECT 1 FROM shots s WHERE s.item_id=ti.item_id "
            "  AND s.index_num=COALESCE(ti.shot_index, ti.seq_num) "
            "  AND s.status != 'superseded' AND s.keyframe_status='rejected' "
            "  AND s.updated_at < ?)",
            (cutoff,),
        )
        for r in rows:
            iid = r["item_id"]
            seq = int(r["seq_num"])
            if iid in purged_items:
                skipped.append(
                    {"kind": "keyframe", "id": r["id"], "reason": "covered_by_item_purge"}
                )
                continue
            shot_index = int(r["shot_index"]) if r.get("shot_index") is not None else seq
            shot = store.query_one(
                "SELECT keyframe_status, updated_at FROM shots "
                "WHERE item_id=? AND index_num=? AND status != 'superseded' LIMIT 1",
                (iid, shot_index),
            )
            if (
                not shot
                or shot["keyframe_status"] != "rejected"
                or float(shot.get("updated_at") or 0) >= cutoff
            ):
                skipped.append(
                    {"kind": "keyframe", "id": r["id"], "reason": "no_longer_candidate"}
                )
                continue
            if has_tasks and store.query_one(
                "SELECT 1 AS ok FROM blind_gate_tasks WHERE item_id=? "
                "AND artifact_kind='keyframe' AND artifact_seq=? AND status='open'",
                (iid, seq),
            ):
                skipped.append(
                    {"kind": "keyframe", "id": r["id"], "reason": "open_gate_task"}
                )
                continue
            # Tên file trên đĩa là keyframe_<seq:04d>.<ext>, KHÔNG phải
            # `filename` (tên gốc lúc upload) — xem `_keyframe_file`.
            fp = _keyframe_file(iid, seq)
            if fp is None:
                skipped.append(
                    {"kind": "keyframe", "id": r["id"], "reason": "unsafe_or_missing_file"}
                )
                continue
            size = _file_size(fp)
            if dry_run:
                report["bytes_freed"] += size
                report["keyframes"].append(
                    {"image_id": r["id"], "file": str(fp), "bytes": size}
                )
            else:
                try:
                    fp.unlink()
                except OSError as exc:  # noqa: BLE001
                    skipped.append(
                        {"kind": "keyframe", "id": r["id"], "reason": f"unlink_failed:{exc}"}
                    )
                    continue
                report["bytes_freed"] += size
                _event(
                    store,
                    iid,
                    {"kind": "keyframe", "image_id": r["id"], "artifact_seq": seq, "bytes": size},
                )
                report["keyframes"].append(
                    {"image_id": r["id"], "file": str(fp), "bytes": size}
                )

    return report
