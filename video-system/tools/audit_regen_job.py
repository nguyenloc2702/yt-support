"""Rà soát job đang chạy: chỗ nào kẹt/lỗi thì đẩy về fail để gen lại.

Usage (dry-run mặc định, chỉ in ra; thêm --apply mới ghi DB):
  /opt/video-system/.venv/bin/python tools/audit_regen_job.py [--item itm_...] [--apply]

Các ca xử lý:
  1. Keyframe `pending_review` nhưng KHÔNG có task blind-gate nào cho đúng
     bytes hiện tại (task cũ failed trên ảnh cũ, hoặc chưa từng tạo task) →
     đẩy `keyframe_status='rejected'` để muse vẽ lại.
  2. Shot đỏ (`board_status='red'`) thiếu `shot_reviews` fail brief đúng
     `video_hash` → tạo brief từ task cổng mù đã fail để mở khoá upload lại
     (`addresses_review_id`).
  3. Clip đã `passed` nhưng có giám khảo bỏ phiếu `hard_fail` (vd STATIC/KEN
     BURNS) → hạ task về `failed` + áp outcome fail → shot đỏ, gen lại.
  4. Keyframe đã `passed` nhưng có giám khảo bỏ phiếu `hard_fail` → hạ task về
     `failed` + áp outcome fail → `keyframe_status='rejected'`, vẽ lại.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app import service_blind_gate as bg  # noqa: E402
from backend.app.config import db_path  # noqa: E402
from backend.app.store import SQLiteStore  # noqa: E402


def _event(store: SQLiteStore, item_id: str, shot_index: int | None, payload: dict[str, Any]) -> None:
    try:
        store.execute(
            "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) "
            "VALUES (?,?,?,?,?,?,?)",
            ("evt_" + uuid.uuid4().hex[:12], item_id, None, "owner.audit_reset",
             "owner-audit", json.dumps(payload, ensure_ascii=False), time.time()),
        )
    except Exception:  # noqa: BLE001
        pass


def _clip_shot_indexes(store: SQLiteStore, task: dict[str, Any]) -> list[int]:
    try:
        return [int(x) for x in bg._clip_shot_indexes(store, task)]
    except Exception:  # noqa: BLE001
        return []


def _current_image_sha(store: SQLiteStore, item_id: str, shot_index: int) -> str | None:
    row = store.query_one(
        "SELECT sha256 FROM todo_images WHERE item_id=? AND kind='keyframe' "
        "AND shot_index=? ORDER BY created_at DESC LIMIT 1",
        (item_id, int(shot_index)),
    )
    return str(row.get("sha256") or "") if row else None


def _video_sha(store: SQLiteStore, item_id: str, seq_num: int) -> str | None:
    row = store.query_one(
        "SELECT sha256 FROM todo_videos WHERE item_id=? AND seq_num=?",
        (item_id, int(seq_num)),
    )
    return str(row.get("sha256") or "") if row else None


def _has_current_task(store: SQLiteStore, item_id: str, kind: str, shot_index: int,
                      current_sha: str | None) -> bool:
    if not current_sha:
        return False
    rows = store.query(
        "SELECT artifact_sha FROM blind_gate_tasks WHERE item_id=? AND artifact_kind=? "
        "AND artifact_seq=? AND status != 'void'",
        (item_id, kind, int(shot_index)),
    )
    return any(str(r.get("artifact_sha") or "") == current_sha for r in rows)


def audit_item(store: SQLiteStore, item_id: str, apply: bool) -> list[str]:
    bg._ensure(store)
    log: list[str] = []
    now = time.time()
    shots = store.query(
        "SELECT * FROM shots WHERE item_id=? AND status != 'superseded' ORDER BY index_num",
        (item_id,),
    )
    shot_by_idx = {int(s["index_num"]): s for s in shots}

    # 1. Keyframe pending_review không có task cho bytes hiện tại.
    for s in shots:
        idx = int(s["index_num"])
        if (s.get("keyframe_status") or "") != "pending_review":
            continue
        sha = _current_image_sha(store, item_id, idx)
        if _has_current_task(store, item_id, "keyframe", idx, sha):
            continue
        log.append(
            f"[KF-STUCK] shot {idx}: pending_review nhưng không có task cổng mù cho "
            f"sha={(sha or '-')[:12]} → rejected (gen lại)"
        )
        if apply:
            store.execute(
                "UPDATE shots SET keyframe_status='rejected', keyframe_claimed_by=NULL, "
                "keyframe_claim_lease_until=NULL, updated_at=? WHERE id=?",
                (now, s["id"]),
            )
            try:
                store.execute(
                    "UPDATE keyframe_reviews SET stale=1 WHERE item_id=? AND shot_index=? AND stale=0",
                    (item_id, idx),
                )
            except Exception:  # noqa: BLE001
                pass
            _event(store, item_id, idx, {
                "kind": "keyframe", "shot_index": idx,
                "reason": "pending_review_no_gate_task",
                "old_status": "pending_review", "new_status": "rejected",
                "image_sha": sha,
            })

    # 2. Shot đỏ thiếu fail brief đúng video_hash.
    failed_clip_tasks = store.query(
        "SELECT * FROM blind_gate_tasks WHERE item_id=? AND artifact_kind='clip' "
        "AND status='failed' ORDER BY created_at DESC",
        (item_id,),
    )
    for s in shots:
        idx = int(s["index_num"])
        if (s.get("board_status") or "") != "red" or not s.get("video_hash"):
            continue
        vhash = str(s["video_hash"])
        has_brief = store.query_one(
            "SELECT id FROM shot_reviews WHERE item_id=? AND shot_index=? AND video_hash=? "
            "AND verdict='fail' AND stale=0 LIMIT 1",
            (item_id, idx, vhash),
        )
        if has_brief:
            continue
        task = next(
            (t for t in failed_clip_tasks if idx in _clip_shot_indexes(store, dict(t))),
            None,
        )
        if not task:
            log.append(f"[RED-NOBRIEF] shot {idx}: red, thiếu brief, không tìm thấy task clip fail → bỏ qua")
            continue
        log.append(
            f"[RED-NOBRIEF] shot {idx}: red, thiếu fail brief đúng hash → tạo brief từ "
            f"task {task['task_id']} (score {task.get('final_score')})"
        )
        if apply:
            rv = bg.ensure_red_review_brief(store, dict(task), idx)
            _event(store, item_id, idx, {
                "kind": "clip_brief", "shot_index": idx,
                "reason": "red_missing_fail_brief",
                "gate_task_id": task["task_id"], "review_id": rv,
            })

    # 3. Clip passed nhưng có phiếu hard_fail (và task còn khớp bytes hiện tại).
    passed_clips = store.query(
        "SELECT * FROM blind_gate_tasks WHERE item_id=? AND artifact_kind='clip' "
        "AND status='passed' ORDER BY created_at DESC",
        (item_id,),
    )
    for task in passed_clips:
        td = dict(task)
        hf = store.query(
            "SELECT hard_fail_reason FROM blind_gate_scores WHERE task_id=? AND hard_fail=1",
            (td["task_id"],),
        )
        if not hf:
            continue
        vsha = _video_sha(store, item_id, int(td["artifact_seq"]))
        if not vsha or str(td.get("artifact_sha") or "") != vsha:
            continue
        covered = [i for i in _clip_shot_indexes(store, td) if i in shot_by_idx]
        if not covered:
            continue
        reasons = [str(r.get("hard_fail_reason") or "") for r in hf]
        log.append(
            f"[CLIP-OVERRIDE] task {td['task_id']} (seq {td['artifact_seq']}, "
            f"shot {covered}) passed nhưng có hard_fail: {reasons[:2]} → failed, đỏ, gen lại"
        )
        if apply:
            store.execute(
                "UPDATE blind_gate_tasks SET status='failed', final_score=0, final_verdict='fail' "
                "WHERE task_id=? AND status='passed'",
                (td["task_id"],),
            )
            bg._apply_task_outcome(store, td, "fail")
            _event(store, item_id, covered[0], {
                "kind": "clip", "task_id": td["task_id"], "shots": covered,
                "reason": "passed_with_hard_fail_vote",
                "hard_fail_reasons": reasons[:3],
                "old_status": "passed", "new_status": "failed",
            })

    # 4. Keyframe passed nhưng có phiếu hard_fail (và task còn khớp ảnh hiện tại).
    passed_kfs = store.query(
        "SELECT * FROM blind_gate_tasks WHERE item_id=? AND artifact_kind='keyframe' "
        "AND status='passed' ORDER BY created_at DESC",
        (item_id,),
    )
    for task in passed_kfs:
        td = dict(task)
        hf = store.query(
            "SELECT hard_fail_reason FROM blind_gate_scores WHERE task_id=? AND hard_fail=1",
            (td["task_id"],),
        )
        if not hf:
            continue
        idx = bg._keyframe_shot_index(store, td)
        if idx is None or idx not in shot_by_idx:
            continue
        if (shot_by_idx[idx].get("keyframe_status") or "") != "approved":
            continue
        img_sha = _current_image_sha(store, item_id, idx)
        if not img_sha or str(td.get("artifact_sha") or "") != img_sha:
            continue
        reasons = [str(r.get("hard_fail_reason") or "") for r in hf]
        log.append(
            f"[KF-OVERRIDE] task {td['task_id']} (shot {idx}) passed nhưng có hard_fail: "
            f"{reasons[:2]} → failed, rejected, vẽ lại"
        )
        if apply:
            store.execute(
                "UPDATE blind_gate_tasks SET status='failed', final_score=0, final_verdict='fail' "
                "WHERE task_id=? AND status='passed'",
                (td["task_id"],),
            )
            bg._apply_task_outcome(store, td, "fail")
            _event(store, item_id, idx, {
                "kind": "keyframe", "task_id": td["task_id"], "shot_index": idx,
                "reason": "passed_with_hard_fail_vote",
                "hard_fail_reasons": reasons[:3],
                "old_status": "passed", "new_status": "failed",
            })

    return log


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--item", default=None)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    store = SQLiteStore(db_path())
    if args.item:
        items = [args.item]
    else:
        items = [
            str(r["id"]) for r in store.query(
                "SELECT id FROM items WHERE status NOT IN ('completed','deleted','failed') "
                "ORDER BY created_at DESC"
            )
        ]
    print(f"{'APPLY' if args.apply else 'DRY-RUN'} items={items}")
    total = 0
    for item_id in items:
        log = audit_item(store, item_id, args.apply)
        total += len(log)
        print(f"== {item_id}: {len(log)} findings ==")
        for line in log:
            print("  " + line)
    print(f"TOTAL findings: {total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
