#!/usr/bin/env python3
"""Rebuild bộ anchor hiệu chuẩn 12 mẫu (D10 — 2026-12-20).

Chọn từ blind_gate_tasks/scores thật trên DB:
  - 8 anchor PASS (4 keyframe + 4 clip, final_score 92–96, item pipeline v2)
  - 2 anchor photoreal-leaning (judge evidence nhắc photoreal, total 84–90, không hard_fail)
  - 2 anchor HARD_FAIL (1 clip STATIC/KEN BURNS, 1 keyframe hard_fail thiếu must_show/text)

Ghi lại gate_anchors (12 dòng) và xoá gate_anchor_scores để judge chấm lại bộ mới.
Chạy: python tools/seed_calibration_20261220.py --db /opt/video-system/data/video_system.sqlite3 [--dry-run]
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time


def _rows(conn, sql, params=()):
    conn.row_factory = sqlite3.Row
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def pick_anchors(conn):
    anchors = []

    # 8 pass: 4 keyframe + 4 clip
    for kind in ("keyframe", "clip"):
        rows = _rows(
            conn,
            "SELECT t.task_id, t.artifact_kind, t.artifact_seq, t.final_score, t.item_id "
            "FROM blind_gate_tasks t JOIN items i ON i.id=t.item_id "
            "WHERE t.status='passed' AND t.artifact_kind=? AND t.final_score BETWEEN 92 AND 96 "
            "AND COALESCE(i.pipeline_version,1)=2 "
            "ORDER BY t.created_at DESC LIMIT 4",
            (kind,),
        )
        for r in rows:
            anchors.append({
                "task_id": r["task_id"],
                "score": int(r["final_score"]),
                "hard_fail": 0,
                "note": f"PASS {r['artifact_kind']} seq {r['artifact_seq']} · chuẩn {r['final_score']}",
            })

    # 2 photoreal-leaning: failed task, judge evidence mentions photoreal, total 84–90
    # (phải là 2 task_id KHÁC nhau — một ảnh chỉ là một anchor)
    used = {a["task_id"] for a in anchors}
    rows = _rows(
        conn,
        "SELECT t.task_id, t.artifact_kind, t.artifact_seq, s.judge, s.total, s.evidence "
        "FROM blind_gate_tasks t JOIN blind_gate_scores s ON s.task_id=t.task_id "
        "WHERE t.status='failed' AND s.hard_fail=0 AND s.total BETWEEN 84 AND 90 "
        "AND lower(s.evidence) LIKE '%photoreal%' "
        "ORDER BY t.created_at DESC LIMIT 30",
    )
    added = 0
    for r in rows:
        if added >= 2:
            break
        if r["task_id"] in used:
            continue
        used.add(r["task_id"])
        added += 1
        anchors.append({
            "task_id": r["task_id"],
            "score": int(r["total"]),
            "hard_fail": 0,
            "note": f"PHOTOREAL-LEANING {r['artifact_kind']} seq {r['artifact_seq']} · {r['judge']} {r['total']}",
        })

    # 2 hard_fail: 1 clip STATIC/KEN BURNS + 1 keyframe hard_fail khác
    rows = _rows(
        conn,
        "SELECT t.task_id, t.artifact_kind, t.artifact_seq, s.judge, s.hard_fail_reason "
        "FROM blind_gate_tasks t JOIN blind_gate_scores s ON s.task_id=t.task_id "
        "WHERE t.status='failed' AND s.hard_fail=1 AND t.artifact_kind='clip' "
        "AND (upper(s.hard_fail_reason) LIKE '%STATIC%' OR upper(s.hard_fail_reason) LIKE '%KEN BURNS%') "
        "ORDER BY t.created_at DESC LIMIT 1",
    )
    for r in rows:
        anchors.append({
            "task_id": r["task_id"], "score": 0, "hard_fail": 1,
            "note": f"HARD_FAIL clip seq {r['artifact_seq']} · {r['judge']} · {(r['hard_fail_reason'] or '')[:60]}",
        })
    # D10: anchor hard_fail keyframe phải là "thiếu must_show" (ưu tiên), fallback
    # bất kỳ keyframe hard_fail nào nếu DB không có mẫu đúng loại.
    rows = _rows(
        conn,
        "SELECT t.task_id, t.artifact_kind, t.artifact_seq, s.judge, s.hard_fail_reason "
        "FROM blind_gate_tasks t JOIN blind_gate_scores s ON s.task_id=t.task_id "
        "WHERE t.status='failed' AND s.hard_fail=1 AND t.artifact_kind='keyframe' "
        "AND lower(s.hard_fail_reason) LIKE '%must_show%' "
        "ORDER BY t.created_at DESC LIMIT 1",
    )
    if not rows:
        rows = _rows(
            conn,
            "SELECT t.task_id, t.artifact_kind, t.artifact_seq, s.judge, s.hard_fail_reason "
            "FROM blind_gate_tasks t JOIN blind_gate_scores s ON s.task_id=t.task_id "
            "WHERE t.status='failed' AND s.hard_fail=1 AND t.artifact_kind='keyframe' "
            "ORDER BY t.created_at DESC LIMIT 1",
        )
    for r in rows:
        anchors.append({
            "task_id": r["task_id"], "score": 0, "hard_fail": 1,
            "note": f"HARD_FAIL keyframe seq {r['artifact_seq']} · {r['judge']} · {(r['hard_fail_reason'] or '')[:60]}",
        })
    return anchors


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    conn = sqlite3.connect(args.db, timeout=30)
    anchors = pick_anchors(conn)
    print(f"picked {len(anchors)} anchors:")
    for i, a in enumerate(anchors, 1):
        print(f"  {i:2d}. {a['task_id']} score={a['score']} hf={a['hard_fail']} | {a['note']}")
    if len(anchors) < 12:
        print("KHÔNG đủ 12 anchor — dừng, không ghi DB.", file=sys.stderr)
        return 2
    anchors = anchors[:12]
    if args.dry_run:
        return 0
    now = time.time()
    with conn:
        conn.execute("DELETE FROM gate_anchors")
        conn.execute("DELETE FROM gate_anchor_scores")
        for i, a in enumerate(anchors, 1):
            conn.execute(
                "INSERT INTO gate_anchors (anchor_id,n,task_id,score,hard_fail,note,created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (f"anc_20261220_{i:02d}", i, a["task_id"], a["score"], a["hard_fail"], a["note"], now),
            )
    print("gate_anchors rebuilt (12), gate_anchor_scores cleared — judges will recalibrate.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
