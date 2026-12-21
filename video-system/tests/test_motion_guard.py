"""Chống Ken Burns: QC chuyển động chủ thể, veto 1 phiếu STATIC, cooldown clip_gen."""
from __future__ import annotations

import time
import uuid

import pytest
from PIL import Image, ImageDraw

from backend.app import service_blind_gate as bg
from backend.app import service_muse_presence as presence
from backend.app import service_video_qc as vq

W, H = 160, 90


def _base_frame() -> Image.Image:
    arr = Image.new("RGB", (W, H), (30, 40, 80))
    d = ImageDraw.Draw(arr)
    d.rectangle([40, 20, 120, 70], fill=(180, 120, 40))
    d.ellipse([60, 30, 100, 65], fill=(40, 80, 200))
    d.line([20, 80, 140, 10], fill=(240, 240, 240), width=3)
    return arr


def _static_pan_frames(n=20):
    b = _base_frame()
    return [
        b.transform((W, H), Image.AFFINE, (1, 0, -(i * 0.5), 0, 1, 0), resample=Image.BILINEAR)
        for i in range(n)
    ]


def _animated_frames(n=20):
    b = _base_frame()
    out = []
    for i in range(n):
        im = b.copy()
        d = ImageDraw.Draw(im)
        cx = 30 + i * 5
        d.rectangle([cx, 35, cx + 25, 65], fill=(250, 250, 50))
        out.append(im)
    return out


def test_subject_motion_metric_separates_static_pan_from_animation():
    static = vq._subject_motion_metrics(_static_pan_frames())
    anim = vq._subject_motion_metrics(_animated_frames())
    assert static["subject_residual"] < vq.HARD_SUBJECT_RESIDUAL_MAX
    assert (
        static["subject_grad_ratio"] < vq.HARD_SUBJECT_GRAD_RATIO
        or static["subject_std_ratio"] < vq.HARD_SUBJECT_STD_RATIO
    )
    assert anim["subject_residual"] >= vq.HARD_SUBJECT_RESIDUAL_MAX
    assert anim["subject_grad_ratio"] >= vq.HARD_SUBJECT_GRAD_RATIO


def _probe_meta():
    return {"width": 1280, "height": 720, "duration_sec": 30.0, "fps": 24.0, "has_audio": False}


def test_inspect_clip_blocks_ken_burns_but_allows_real_animation(tmp_path, monkeypatch):
    p = tmp_path / "clip.mp4"
    p.write_bytes(b"x")
    base_motion = {
        "diff_start_end": 16.0, "max_step_diff": 10.0, "avg_step_diff": 8.0,
        "median_halfsec_diff": 6.6, "comp_median_halfsec_diff": 6.4,
        "max_frozen_run_sec": 0.0, "frozen_steps": 0,
    }
    monkeypatch.setattr(vq, "_probe_streams", lambda _p: dict(_probe_meta()))
    monkeypatch.setattr(vq, "_extract_motion_metrics", lambda _p, _d: {
        **base_motion, "subject_residual": 3.7, "subject_std_ratio": 0.10,
        "subject_grad_ratio": 0.42,
    })
    with pytest.raises(vq.VideoQCError) as e:
        vq.inspect_clip(p, expected_duration_sec=30.0)
    assert e.value.code == "clip_ken_burns"

    monkeypatch.setattr(vq, "_extract_motion_metrics", lambda _p, _d: {
        **base_motion, "subject_residual": 10.0, "subject_std_ratio": 0.22,
        "subject_grad_ratio": 1.10,
    })
    out = vq.inspect_clip(p, expected_duration_sec=30.0)
    assert out["motion_warning"] is None


def _seed_clip(store, item_id: str, shot_index: int, task_id: str) -> None:
    bg._ensure(store)
    now = time.time()
    store.execute(
        "INSERT OR REPLACE INTO items (id,title,type,status,language,pipeline_version,"
        "created_at,updated_at) VALUES (?,?,'todo','todo','en',2,?,?)",
        (item_id, "motion guard job", now, now),
    )
    store.execute(
        "INSERT OR REPLACE INTO shots (id,item_id,script_version,index_num,status,"
        "keyframe_status,prompt_status,visual_prompt,board_status,video_hash,video_version,"
        "uploaded_by,updated_at,narration) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (f"s_{item_id}_{shot_index}", item_id, 1, shot_index, "pending", "approved",
         "approved", "prompt", "generated", f"sha_{shot_index}", 1, "muse-gen", now,
         "Air escaped fast."),
    )
    store.execute(
        "INSERT OR REPLACE INTO blind_gate_tasks (task_id,item_id,artifact_kind,"
        "artifact_seq,generator,narration,must_show_json,must_not_show_json,rubric,"
        "need_judges,status,created_by,created_at,threshold) "
        "VALUES (?,?,'clip',?,?,'Air escaped fast.','[]','[]','RUBRIC_100@v1',"
        "3,'open','auto',?,92)",
        (task_id, item_id, shot_index, "muse-gen", now),
    )


def _static_vote():
    return {
        "fidelity": 0, "specificity": 0, "continuity": 0, "readability": 0, "craft": 0,
        "hard_fail": True,
        "hard_fail_reason": "STATIC/KEN BURNS: subjects frozen for 30s, only camera drift",
        "evidence": "Frames 0.5/15/29s identical; only light flicker and dust move.",
        "fix_instruction": "Animate a real subject event with visible displacement across 30s.",
        "style_verdict": "matte",
    }


def test_single_static_hard_fail_vetoes_and_two_fails_cool_down_generator(store_fixture):
    item_id = "itm_motion_" + uuid.uuid4().hex[:8]
    t1 = "bgt_motion_" + uuid.uuid4().hex[:8]
    t2 = "bgt_motion_" + uuid.uuid4().hex[:8]
    _seed_clip(store_fixture, item_id, 1, t1)
    _seed_clip(store_fixture, item_id, 2, t2)

    # 1 phiếu STATIC/KEN BURNS là loại ngay (không cần quorum 2).
    bg.submit_score(store_fixture, t1, "muse-a", _static_vote())
    row = store_fixture.query_one(
        "SELECT status, final_score FROM blind_gate_tasks WHERE task_id=?", (t1,))
    assert (row["status"], row["final_score"]) == ("failed", 0)
    shot1 = store_fixture.query_one(
        "SELECT board_status FROM shots WHERE item_id=? AND index_num=1", (item_id,))
    assert shot1["board_status"] == "red"
    # 1 lần fail chưa đủ ngưỡng cooldown
    assert presence.active_capability_cooldown(store_fixture, "muse-gen") is None

    bg.submit_score(store_fixture, t2, "muse-a", _static_vote())
    cd = presence.active_capability_cooldown(store_fixture, "muse-gen")
    assert cd is not None and cd["reason"] == "static_clips"
    assert cd["remaining_sec"] > 3000
