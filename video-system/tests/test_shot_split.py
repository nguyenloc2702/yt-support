"""Tests for `service_shot_split` (blind-gate `shot_split` + adaptive 3->5 quorum + 23fps gate)."""
from __future__ import annotations

import json
import time
import pytest

from backend.app import (
    service_blind_gate as bg,
    service_prompt_authoring as pa,
    service_shot_split as ss,
    service_todos,
    service_video_qc,
)
from backend.app.service_items import ItemService
from backend.app.store import SQLiteStore


def _seed_oversized_item(tmp_path, *, item_id: str = "itm_big", with_kf: bool = True, with_thumb: bool = True):
    db_path = tmp_path / "split_test.db"
    store = SQLiteStore(db_path)
    pa.ensure(store)
    bg._ensure(store)
    ss.ensure(store)
    t = time.time()

    store.execute(
        "INSERT INTO items (id, title, type, status, style_lock_version, pipeline_version, audio_duration_sec, created_at, updated_at) "
        "VALUES (?, 'OpenAI Big Test', 'script_en', 'todo', '3d_exploded', 2, 60.0, ?, ?)",
        (item_id, t, t),
    )
    try:
        store.execute(
            "INSERT INTO production_queue (item_id, enabled, enabled_at, enabled_by, finished_at, note) "
            "VALUES (?, 1, ?, 'owner', NULL, 'test')",
            (item_id, t),
        )
    except Exception:
        pass

    obj_img_dir = tmp_path / "objects" / item_id / "images"
    obj_img_dir.mkdir(parents=True, exist_ok=True)

    narrs = [
        "In November 2026 reporting valued OpenAI at $1.25 trillion overall. "
        "That number was reported rather than announced directly by the company. "
        "The last official valuation stood at $852 billion post-money in March.",
        "So who actually owns this massive artificial intelligence company today? "
        "At close the nonprofit foundation held 26 percent worth $130 billion. "
        "Microsoft held roughly 27 percent while employees held the remaining 47 percent.",
    ]
    for idx, nar in enumerate(narrs, start=1):
        kf_ast = f"ast_kf_{idx}" if with_kf else None
        kf_sha = f"sha_kf_{idx}" if with_kf else None
        if with_kf:
            (obj_img_dir / f"keyframe_{idx:04d}.jpg").write_bytes(f"fake-kf-{idx}".encode())
            store.execute(
                "INSERT INTO assets (id, item_id, kind, storage_key, sha256, size, created_at) "
                "VALUES (?, ?, 'keyframe', ?, ?, 10, ?)",
                (kf_ast, item_id, f"items/{item_id}/images/keyframe_{idx:04d}.jpg", kf_sha, t),
            )
            store.execute(
                "INSERT INTO todo_images (id, item_id, kind, seq_num, shot_index, image_asset_id, filename, sha256, width, height, created_at, updated_at) "
                "VALUES (?, ?, 'keyframe', ?, ?, ?, ?, ?, 1280, 720, ?, ?)",
                (f"timg_kf_{idx}", item_id, idx, idx, kf_ast, f"kf{idx}.jpg", kf_sha, t, t),
            )
        store.execute(
            "INSERT INTO shots (id, item_id, script_version, index_num, shot_type, narration, "
            "audio_start_sec, audio_end_sec, visual_prompt, status, prompt_status, keyframe_status, "
            "keyframe_asset_id, keyframe_hash, board_status, created_at, updated_at) "
            "VALUES (?, ?, 1, ?, 'scene', ?, ?, ?, 'Prompt', 'pending', 'approved', ?, ?, ?, 'empty', ?, ?)",
            (
                f"sht_{idx}", item_id, idx, nar,
                float((idx - 1) * 30), float(idx * 30),
                "approved" if with_kf else "missing", kf_ast, kf_sha, t, t,
            ),
        )

    if with_thumb:
        (obj_img_dir / "thumbnail_0001.jpg").write_bytes(b"fake-thumb")
        store.execute(
            "INSERT INTO assets (id, item_id, kind, storage_key, sha256, size, created_at) "
            "VALUES ('ast_th_1', ?, 'thumbnail', ?, 'sha_th_1', 10, ?)",
            (item_id, f"items/{item_id}/images/thumbnail_0001.jpg", t),
        )
        store.execute(
            "INSERT INTO todo_images (id, item_id, kind, seq_num, shot_index, image_asset_id, filename, sha256, width, height, created_at, updated_at) "
            "VALUES ('timg_th_1', ?, 'thumbnail', 1, NULL, 'ast_th_1', 'thumb.jpg', 'sha_th_1', 1280, 720, ?, ?)",
            (item_id, t, t),
        )
        store.execute(
            "INSERT INTO blind_gate_tasks (task_id, item_id, artifact_kind, artifact_seq, generator, narration, "
            "must_show_json, must_not_show_json, rubric, need_judges, status, final_score, final_verdict, created_by, created_at, threshold, artifact_sha) "
            "VALUES ('bgt_th_old', ?, 'thumbnail', 1, 'muse-01', 'Thumb', '[]', '[]', 'THUMBNAIL_100@v1', 2, 'passed', 91, 'pass', 'auto', ?, 90, 'sha_th_1')",
            (item_id, t),
        )
    return store


def _valid_plan_body() -> dict:
    return {
        "shots": [
            {
                "source_shot_index": 1,
                "sub_index": 1,
                "narration": "In November 2026 reporting valued OpenAI at $1.25 trillion overall.",
                "estimated_duration_sec": 7.0,
                "beat_type": "hook",
                "visual_idea": "Stylized matte-gold valuation tower rising smoothly behind glass.",
                "reuse_keyframe": True,
            },
            {
                "source_shot_index": 1,
                "sub_index": 2,
                "narration": "That number was reported rather than announced directly by the company.",
                "estimated_duration_sec": 6.5,
                "beat_type": "body",
                "visual_idea": "Press headline sheets fluttering across a dark cobalt desk.",
                "reuse_keyframe": False,
            },
            {
                "source_shot_index": 1,
                "sub_index": 3,
                "narration": "The last official valuation stood at $852 billion post-money in March.",
                "estimated_duration_sec": 6.5,
                "beat_type": "body",
                "visual_idea": "Single crisp amber pedestal locking at lower height beside glass tower.",
                "reuse_keyframe": False,
            },
            {
                "source_shot_index": 2,
                "sub_index": 1,
                "narration": "So who actually owns this massive artificial intelligence company today?",
                "estimated_duration_sec": 6.0,
                "beat_type": "question",
                "visual_idea": "Executive silhouetted before three glowing empty boardroom pedestals.",
                "reuse_keyframe": True,
            },
            {
                "source_shot_index": 2,
                "sub_index": 2,
                "narration": "At close the nonprofit foundation held 26 percent worth $130 billion.",
                "estimated_duration_sec": 7.0,
                "beat_type": "data",
                "visual_idea": "Matte-gold quarter slice lifting cleanly off a round vault table.",
                "reuse_keyframe": False,
            },
            {
                "source_shot_index": 2,
                "sub_index": 3,
                "narration": "Microsoft held roughly 27 percent while employees held the remaining 47 percent.",
                "estimated_duration_sec": 7.5,
                "beat_type": "data",
                "visual_idea": "Blue and steel pie slices sliding outward in smooth separation.",
                "reuse_keyframe": False,
            },
        ]
    }


def _split_score(p=28, b=24, v=23, r=19, *, hf=False, fix=None):
    return {
        "pacing": p,
        "boundary_integrity": b,
        "i2v_visualizability": v,
        "reuse_accuracy": r,
        "evidence": "Checked all 6 sub-shots against source narration and reused keyframes.",
        "hard_fail": hf,
        "hard_fail_reason": "Dropped number in split" if hf else None,
        "fix_instruction": fix,
    }


def test_validate_split_plan_catches_altered_words_duration_and_dup_reuse(tmp_path):
    store = _seed_oversized_item(tmp_path)

    bad_words = _valid_plan_body()
    bad_words["shots"][0]["narration"] = "In November 2026 reporting valued OpenAI at $9.99 trillion overall."
    with pytest.raises(ss.ShotSplitError) as e1:
        ss.validate_split_plan(store, "itm_big", bad_words)
    assert e1.value.code == "altered_words"

    bad_dur = _valid_plan_body()
    bad_dur["shots"][0]["estimated_duration_sec"] = 15.0
    with pytest.raises(ss.ShotSplitError) as e2:
        ss.validate_split_plan(store, "itm_big", bad_dur)
    assert e2.value.code == "sub_shot_duration_out_of_range"

    bad_reuse = _valid_plan_body()
    bad_reuse["shots"][1]["reuse_keyframe"] = True
    with pytest.raises(ss.ShotSplitError) as e3:
        ss.validate_split_plan(store, "itm_big", bad_reuse)
    assert e3.value.code == "duplicate_reuse_keyframe"


def test_shot_split_end_to_end_pass_materializes_v2_and_reuses_assets(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "data_dir", lambda: tmp_path)
    store = _seed_oversized_item(tmp_path)

    enq = ss.enqueue(store, "itm_big", actor="owner")
    assert enq["status"] == "pending_draft"
    assert ss.available_draft_count(store) == 1

    draft = ss.next_draft_task(store, "muse-01")
    assert draft is not None and draft["reason"] == "shot_split_draft"

    sub = ss.submit_plan(store, "itm_big", "muse-01", _valid_plan_body())
    assert sub["status"] == "in_review"
    tid = sub["blind_gate_task_id"]

    # Artifact JSON accessible
    art = ss.build_artifact_payload(store, "itm_big", 1)
    assert art["total_sub_shots"] == 6
    assert art["reused_keyframes_count"] == 2

    # Self-judge forbidden
    with pytest.raises(bg.GateError) as e_self:
        bg.submit_score(store, tid, "muse-01", _split_score())
    assert e_self.value.code == "self_judge_forbidden"

    # 3 online eligible judges -> closes immediately at 3 votes (94 avg >= 90)
    bg.submit_score(store, tid, "muse-02", _split_score(28, 24, 23, 19))  # 94
    bg.submit_score(store, tid, "muse-03", _split_score(27, 23, 22, 19))  # 91
    res = bg.submit_score(store, tid, "muse-04", _split_score(28, 24, 23, 18))  # 93
    assert res["status"] == "passed"

    st = ss.status(store, "itm_big")
    assert st["status"] == "applied"
    new_id = st["target_item_id"]
    assert new_id and new_id != "itm_big"

    # Verify new v2 item has 6 shots, 2 reused approved keyframes, and passed thumbnail
    new_shots = store.query("SELECT index_num, keyframe_status, prompt_status FROM shots WHERE item_id=? ORDER BY index_num", (new_id,))
    assert len(new_shots) == 6
    assert new_shots[0]["keyframe_status"] == "approved"
    assert new_shots[0]["prompt_status"] == "needs_revision"
    assert new_shots[1]["keyframe_status"] == "missing"
    assert new_shots[1]["prompt_status"] == "needs_draft"
    assert new_shots[3]["keyframe_status"] == "approved"

    th = store.query_one("SELECT status, final_score FROM blind_gate_tasks WHERE item_id=? AND artifact_kind='thumbnail'", (new_id,))
    assert th["status"] == "passed" and th["final_score"] == 91

    # Idempotent materialization
    idem = ss.apply_approved_split_plan(store, st["plan_id"])
    assert idem["already_applied"] is True and idem["target_item_id"] == new_id


def test_shot_split_adaptive_quorum_3_to_5_and_fail_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "data_dir", lambda: tmp_path)
    store = _seed_oversized_item(tmp_path)
    now_ts = time.time()
    # Mark 5 eligible online judges (excluding muse-01 author)
    for m in ("muse-02", "muse-03", "muse-04", "muse-05", "muse-06"):
        store.execute(
            "INSERT INTO muse_presence (identity, state, last_seen) VALUES (?, 'idle', ?)",
            (m, now_ts),
        )

    ss.enqueue(store, "itm_big", actor="owner")
    sub = ss.submit_plan(store, "itm_big", "muse-01", _valid_plan_body())
    tid = sub["blind_gate_task_id"]

    # 3 low votes inside 5-min window with 5 online judges -> stays OPEN waiting up to 5
    fix_msg = "Rebalance pacing in shot 1 and clarify visual action for shot 2."
    bg.submit_score(store, tid, "muse-02", _split_score(20, 20, 20, 15, fix=fix_msg))
    bg.submit_score(store, tid, "muse-03", _split_score(20, 20, 20, 15, fix=fix_msg))
    r3 = bg.submit_score(store, tid, "muse-04", _split_score(20, 20, 20, 15, fix=fix_msg))
    assert r3["status"] == "open"

    # Once 5-min window expires -> settle_stale_open_tasks closes it with 3 votes -> round 2 pending_draft
    store.execute("UPDATE blind_gate_tasks SET created_at=? WHERE task_id=?", (now_ts - 360.0, tid))
    settled = bg.settle_stale_open_tasks(store)
    assert settled == 1
    st = ss.status(store, "itm_big")
    assert st["status"] == "pending_draft"
    assert st["round"] == 2
    assert "Rebalance pacing" in (st["fix_instruction"] or "")


def test_submit_video_rejects_low_fps_on_v2(tmp_path, monkeypatch):
    store = SQLiteStore(tmp_path / "fps_test.db")
    pa.ensure(store)
    t = time.time()
    store.execute(
        "INSERT INTO items (id, title, type, status, style_lock_version, pipeline_version, created_at, updated_at) "
        "VALUES ('itm_fps', 'FPS Test', 'script_en', 'todo', '3d_exploded', 2, ?, ?)",
        (t, t),
    )
    store.execute(
        "INSERT INTO shots (id, item_id, script_version, index_num, shot_type, narration, "
        "audio_start_sec, audio_end_sec, visual_prompt, status, created_at, updated_at) "
        "VALUES ('s_1', 'itm_fps', 1, 1, 'scene', 'Line.', 0.0, 6.0, 'Prompt', 'pending', ?, ?)",
        (t, t),
    )
    monkeypatch.setattr(service_todos, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(service_video_qc, "is_real_video_file", lambda _p: False)
    todos = service_todos.TodoService(store, ItemService(store))

    monkeypatch.setattr(todos, "_probe_submitted_video", lambda _p: {"width": 1280, "height": 720, "duration_sec": 6.0, "fps": 12.0})
    with pytest.raises(service_video_qc.VideoQCError) as e_low:
        todos.submit_video("itm_fps", seq_num=1, raw_bytes=b"fake12", covered_shot_indexes=[1], actor="muse-50")
    assert e_low.value.status_code == 422
    assert e_low.value.code == "video_fps_too_low"

    monkeypatch.setattr(todos, "_probe_submitted_video", lambda _p: {"width": 1280, "height": 720, "duration_sec": 6.0, "fps": 24.0})
    out = todos.submit_video("itm_fps", seq_num=1, raw_bytes=b"fake24", covered_shot_indexes=[1], actor="muse-15")
    assert out["seq_num"] == 1
