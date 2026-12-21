"""Blind gate 95: giao task mù, chặn self-judge, lấy trung bình 3 giám khảo."""
from __future__ import annotations

import pytest

from backend.app import service_blind_gate as bg
from backend.app.store import SQLiteStore


@pytest.fixture()
def store(tmp_path):
    return SQLiteStore(tmp_path / "blind_gate.db")


def _task(store, generator="muse-01"):
    return bg.create_task(store, {
        "item_id": "itm_test",
        "artifact_kind": "keyframe",
        "artifact_seq": 1,
        "generator": generator,
        "narration": "This one goes up empty.",
        "must_show": ["empty capsule", "empty seats"],
        "must_not_show": ["astronaut", "text"],
        "duration_sec": None,
    }, "owner")


def _score(total=98, evidence="Capsule has empty seats visible through the window."):
    base = 100 - total
    body = {
        "fidelity": 30 - min(base, 10),
        "specificity": 20,
        "continuity": 20 - max(base - 10, 0),
        "readability": 15,
        "craft": 15 - max(base - 10, 0),
        "evidence": evidence,
        "style_verdict": "matte",
    }
    # Dưới ngưỡng thì `fix_instruction` là bắt buộc (422 nếu thiếu) — helper
    # phải gửi kèm, nếu không mọi test chấm điểm thấp sẽ chết vì lý do khác.
    if total < 92:
        body["fix_instruction"] = (
            "Capsule window shows a helmeted figure; remove the figure and keep "
            "the seat empty so the shot matches the narration."
        )
    return body


def test_next_task_is_blind_and_skips_generator(store):
    task = _task(store)
    tid = task["task_id"]
    assert bg.next_task(store, "muse-01")["task"] is None  # self-judge
    payload = bg.next_task(store, "muse-02")["task"]
    assert payload["task_id"] == tid
    assert set(payload["must_show"]) == {"empty capsule", "empty seats"}
    for leaked in ("item_id", "artifact_seq", "generator", "visual_prompt", "prompt_used"):
        assert leaked not in payload
    assert payload["artifact_url"] == f"/api/v1/blind-gate/tasks/{tid}/artifact"


def test_three_scores_take_average_and_close(store):
    tid = _task(store)["task_id"]
    bg.submit_score(store, tid, "muse-02", _score(98))
    bg.submit_score(store, tid, "muse-03", _score(99))
    out = bg.submit_score(store, tid, "muse-04", _score(97))
    assert out["status"] == "passed"
    assert out["judges_submitted"] == 3
    res = bg.result(store, tid)
    assert res["final_score"] == 98
    assert res["final_verdict"] == "pass"
    assert len(res["scores"]) == 3


def test_self_judge_and_duplicate_rejected(store):
    tid = _task(store)["task_id"]
    with pytest.raises(bg.GateError) as e:
        bg.submit_score(store, tid, "muse-01", _score())
    assert e.value.code == "self_judge_forbidden"
    bg.submit_score(store, tid, "muse-02", _score())
    with pytest.raises(bg.GateError) as e:
        bg.submit_score(store, tid, "muse-02", _score())
    assert e.value.code == "already_scored"


def test_disagreement_stays_at_three_judges_and_uses_average(store):
    tid = _task(store)["task_id"]
    bg.submit_score(store, tid, "muse-02", _score(88))
    bg.submit_score(store, tid, "muse-03", _score(100))
    out = bg.submit_score(store, tid, "muse-04", _score(100))
    assert out["need_judges"] == 3
    assert out["status"] == "passed"
    res = bg.result(store, tid)
    assert res["final_score"] == 95
    assert res["final_verdict"] == "pass"


def test_hard_fail_forces_zero(store):
    tid = _task(store)["task_id"]
    body = _score(99)
    body.update({"hard_fail": True, "hard_fail_reason": "astronaut visible in cockpit"})
    body["fix_instruction"] = (
        "Astronaut visible in cockpit; re-render with an empty cabin and no crew."
    )
    out = bg.submit_score(store, tid, "muse-02", body)
    assert out["received"]["total"] == 0
    assert out["received"]["verdict"] == "fail"


def test_below_threshold_without_fix_instruction_is_refused(store):
    """Điểm thấp mà không nói sửa gì thì lượt regen sau vẽ lại y nguyên."""
    tid = _task(store)["task_id"]
    body = _score(88)
    body.pop("fix_instruction", None)
    with pytest.raises(bg.GateError) as e:
        bg.submit_score(store, tid, "muse-02", body)
    assert e.value.code == "fix_instruction_required"
    # Chưa ghi phiếu nào — judge gửi lại được ngay.
    assert bg.result(store, tid)["scores"] == []

    body["fix_instruction"] = "short"
    with pytest.raises(bg.GateError) as e:
        bg.submit_score(store, tid, "muse-02", body)
    assert e.value.code == "fix_instruction_required"

    body["fix_instruction"] = (
        "Seat is occupied by a helmet; clear the cabin so it matches 'goes up empty'."
    )
    assert bg.submit_score(store, tid, "muse-02", body)["received"]["total"] == 86


def test_hard_fail_without_fix_instruction_is_refused(store):
    tid = _task(store)["task_id"]
    body = _score(99)
    body.update({"hard_fail": True, "hard_fail_reason": "astronaut visible in cockpit"})
    with pytest.raises(bg.GateError) as e:
        bg.submit_score(store, tid, "muse-02", body)
    assert e.value.code == "fix_instruction_required"


# --- Ảnh thật: judge phải được nhìn vật thật trước khi chấm fidelity ---------

# Lệnh gen + mô tả vật thật phải khớp nhau thì mới được chấm — đó là hợp đồng
# ở `service_contract`. Fixture vì thế dựng một shot NHẤT QUÁN, không phải một
# shot rỗng: shot rỗng bị chặn ở cửa (xem test_contract_blocks_*).
STYLE = (
    "Stylized 3D animated film still, feature-quality render, soft rounded forms, "
    "matte surfaces, subsurface skin shading, volumetric lighting, shallow depth of "
    "field, cinematic wide 16:9, rich cinematic colour grade, NOT photorealistic, "
    "NOT live action, NOT 2D illustration, NOT anime, NOT stick figure, no text, "
    "no letters, no numbers, no watermark."
)
PROMPT = STYLE + (
    " A Crew Dragon capsule alone in low Earth orbit, blunt truncated cone body, "
    "flat circular docking hatch on top, small round portholes low on the side, "
    "cylindrical trunk with dark solar half-panels, two empty seats behind the "
    "sealed hatch, no astronaut. Match the reference exactly."
)
NOTES = (
    "blunt truncated cone body; flat circular docking hatch on top; small round "
    "portholes low on the side; cylindrical trunk with solar half-panels; two "
    "empty seats inside"
)


def _seed_shot_with_refs(store, ref_seqs=(101, 102)):
    store.execute(
        "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,image_asset_id) "
        "VALUES ('i1','itm_test','keyframe',1,1,'ast_kf1')"
    )
    for n in ref_seqs:
        store.execute(
            "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,image_asset_id,note) "
            "VALUES (?,?,?,?,?,?,?)",
            (f"r{n}", "itm_test", "reference", n, 1, f"ast_r{n}", NOTES),
        )


def _seed_shot_row(store, keyframe_status="pending", video_hash=None,
                   video_asset_id=None):
    store.execute(
        "INSERT INTO shots (id,item_id,index_num,status,keyframe_status,visual_prompt,"
        "video_hash,video_asset_id) VALUES ('s1','itm_test',1,'pending',?,?,?,?)",
        (keyframe_status, PROMPT, video_hash, video_asset_id),
    )


def test_gate_requires_reference_when_shot_has_one(store):
    _seed_shot_with_refs(store)
    with pytest.raises(bg.GateError) as e:
        _task(store)
    assert e.value.code == "reference_required_for_gate"
    assert "101" in e.value.message


def test_gate_rejects_reference_from_another_shot(store):
    _seed_shot_with_refs(store)
    with pytest.raises(bg.GateError) as e:
        bg.create_task(store, {
            "item_id": "itm_test", "artifact_kind": "keyframe", "artifact_seq": 1,
            "narration": "x", "reference_ids": [999],
        }, "owner")
    assert e.value.code == "invalid_reference_ids"


def test_blind_payload_carries_reference_urls_not_seqs(store):
    _seed_shot_with_refs(store)
    _seed_shot_row(store)
    task = bg.create_task(store, {
        "item_id": "itm_test", "artifact_kind": "keyframe", "artifact_seq": 1,
        "narration": "The capsule goes up empty.",
        "must_show": ["empty seats"], "reference_ids": [101, 102],
    }, "owner")
    tid = task["task_id"]
    payload = bg.next_task(store, "muse-07")["task"]
    assert payload["reference_urls"] == [
        f"/api/v1/blind-gate/tasks/{tid}/reference/0",
        f"/api/v1/blind-gate/tasks/{tid}/reference/1",
    ]
    assert "101" not in str(payload)
    assert "silhouette" in payload["reality_clause"]
    assert bg.reference_info(store, tid, 0)["seq"] == 101
    with pytest.raises(bg.GateError):
        bg.reference_info(store, tid, 5)


def test_thumbnail_gate_uses_90_not_95(store):
    """Thumbnail có rubric riêng: ngưỡng 90, không phải 95."""
    task = bg.create_task(store, {
        "item_id": "itm_thumb",
        "artifact_kind": "thumbnail",
        "artifact_seq": 1,
        "narration": "EMPTY KILLER - no crew aboard",
        "must_show": ["capsule", "headline text"],
        "must_not_show": ["watermark"],
    }, "owner")
    assert task["rubric"] == bg.THUMBNAIL_RUBRIC
    tid = task["task_id"]

    payload = bg.next_task(store, "muse-11")["task"]
    assert payload["pass_threshold"] == 90
    assert "curiosity" in payload["dimension_meaning"]["specificity"]

    def score(total):
        return {
            "fidelity": 30 - (100 - total), "specificity": 20, "continuity": 20,
            "readability": 15, "craft": 15, "evidence": "capsule centred, headline legible",
        }

    bg.submit_score(store, tid, "muse-11", score(92))
    bg.submit_score(store, tid, "muse-12", score(91))
    out = bg.submit_score(store, tid, "muse-13", score(90))
    assert out["status"] == "passed", out
    assert bg.result(store, tid)["final_score"] == 91


def test_keyframe_gate_requires_92(store):
    tid = _task(store)["task_id"]
    bg.submit_score(store, tid, "muse-02", _score(90))
    bg.submit_score(store, tid, "muse-03", _score(91))
    out = bg.submit_score(store, tid, "muse-04", _score(91))
    assert out["status"] == "failed"

    tid2 = _task(store)["task_id"]
    bg.submit_score(store, tid2, "muse-02", _score(92))
    bg.submit_score(store, tid2, "muse-03", _score(93))
    out2 = bg.submit_score(store, tid2, "muse-04", _score(94))
    assert out2["status"] == "passed"
    assert bg.result(store, tid2)["final_score"] == 93


def test_clip_gate_hands_judge_the_keyframe_to_compare(store):
    """Su co 2026-12-05: note muse dung nhung clip ve mot tau khac."""
    store.execute(
        "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,image_asset_id) "
        "VALUES ('kf1','itm_clip','keyframe',1,1,'ast_kf1')"
    )
    store.execute(
        "INSERT INTO shots (id,item_id,index_num,status,visual_prompt) "
        "VALUES ('s1','itm_clip',1,'pending',?)", (PROMPT,)
    )
    store.execute(
        "INSERT INTO todo_videos (id,item_id,seq_num,video_asset_id,duration_sec,"
        "covered_shot_indexes) VALUES ('v1','itm_clip',5,'ast_v1',7.0,'[1]')"
    )
    task = bg.create_task(store, {
        "item_id": "itm_clip", "artifact_kind": "clip", "artifact_seq": 5,
        "narration": "This one goes up empty.",
        "must_show": ["empty capsule"], "must_not_show": ["crew"],
    }, "owner")
    tid = task["task_id"]
    payload = bg.next_task(store, "muse-21")["task"]
    assert payload["keyframe_url"] == f"/api/v1/blind-gate/tasks/{tid}/keyframe"
    assert "TIẾP NỐI" in payload["continuity_clause"]
    assert "animation_clause" in payload
    assert "KEN BURNS" in payload["animation_clause"]
    assert bg.keyframe_info(store, tid)["seq"] == 1


def test_keyframe_task_has_no_anchor(store):
    tid = _task(store)["task_id"]
    payload = bg.next_task(store, "muse-02")["task"]
    assert "keyframe_url" not in payload
    with pytest.raises(bg.GateError):
        bg.keyframe_info(store, tid)


def test_failed_gate_rejects_the_keyframe(store):
    """Gate 0 điểm mà keyframe vẫn 'approved' thì cổng 95 không có răng.

    2026-12-17: một phiếu hard_fail lẻ KHÔNG đủ loại (bộ hiệu chuẩn cho thấy
    6/6 phiếu hard_fail cũ đều sai) — cần 2 phiếu.
    """
    _seed_shot_with_refs(store)
    _seed_shot_row(store, "approved")
    task = bg.create_task(store, {
        "item_id": "itm_test", "artifact_kind": "keyframe", "artifact_seq": 1,
        "narration": "The capsule goes up empty.", "reference_ids": [101],
    }, "owner")
    tid = task["task_id"]
    body = _score(99)
    body.update({"hard_fail": True, "hard_fail_reason": "invented capsule"})
    body["fix_instruction"] = "Capsule silhouette is invented; match the reference hull shape."
    bg.submit_score(store, tid, "muse-31", body)

    row = store.query_one(
        "SELECT keyframe_status FROM shots WHERE item_id='itm_test' AND index_num=1")
    assert row["keyframe_status"] == "approved", "1 phiếu hard_fail lẻ chưa đủ loại"

    bg.submit_score(store, tid, "muse-32", body)
    row = store.query_one(
        "SELECT keyframe_status FROM shots WHERE item_id='itm_test' AND index_num=1")
    assert row["keyframe_status"] == "rejected", "2 phiếu hard_fail phải loại ngay"


def test_passing_gate_auto_approves_keyframe(store):
    _seed_shot_with_refs(store)
    _seed_shot_row(store, "pending_review")
    task = bg.create_task(store, {
        "item_id": "itm_test", "artifact_kind": "keyframe", "artifact_seq": 1,
        "narration": "The capsule goes up empty.", "reference_ids": [101],
    }, "owner")
    tid = task["task_id"]
    for i, who in enumerate(("muse-41", "muse-42", "muse-43")):
        bg.submit_score(store, tid, who, _score(98))
    row = store.query_one(
        "SELECT keyframe_status FROM shots WHERE item_id='itm_test' AND index_num=1")
    assert row["keyframe_status"] == "approved"


def test_rejecting_keyframe_also_drops_its_clip(store):
    """3 keyframe rejected mà board báo green=3 và trả no_work — đã xảy ra."""
    _seed_shot_with_refs(store)
    _seed_shot_row(store, "approved", video_hash="abc", video_asset_id="ast_v1")
    store.execute("INSERT INTO todo_videos (id,item_id,seq_num,video_asset_id,"
                  "duration_sec,covered_shot_indexes) VALUES "
                  "('v1','itm_test',1,'ast_v1',7.0,'[1]')")

    task = bg.create_task(store, {
        "item_id": "itm_test", "artifact_kind": "keyframe", "artifact_seq": 1,
        "narration": "The capsule goes up empty.", "reference_ids": [101],
    }, "owner")
    body = _score(99)
    body.update({"hard_fail": True, "hard_fail_reason": "invented capsule"})
    body["fix_instruction"] = "Capsule silhouette is invented; match the reference hull shape."
    bg.submit_score(store, task["task_id"], "muse-51", body)
    bg.submit_score(store, task["task_id"], "muse-52", body)

    shot = store.query_one(
        "SELECT keyframe_status, video_hash FROM shots WHERE id='s1'")
    assert shot["keyframe_status"] == "rejected"
    assert shot["video_hash"] is None
    left = store.query_one("SELECT COUNT(*) AS n FROM todo_videos WHERE item_id='itm_test'")
    assert left["n"] == 0


def test_gate_inherits_must_show_from_reference_facts(store):
    """must_show viết tay tách rời prompt thì lệnh gen và thang chấm nói khác nhau."""
    _seed_shot_with_refs(store)
    _seed_shot_row(store)
    store.execute(
        "UPDATE todo_images SET note=? WHERE id='r101'",
        ("Crew Dragon: blunt truncated cone; flat circular docking hatch on top; "
         "small round portholes low on the side",))
    task = bg.create_task(store, {
        "item_id": "itm_test", "artifact_kind": "keyframe", "artifact_seq": 1,
        "narration": "The capsule goes up empty.", "reference_ids": [101],
    }, "owner")
    assert any("truncated cone" in m for m in task["must_show"]), task["must_show"]
    assert any("docking hatch" in m for m in task["must_show"])


def test_board_defect_table_bans_static_pan_only():
    from backend.app import service_board as sb

    assert "STATIC_PAN_ONLY" in sb.DEFECT_TABLE
    deduction, fail_level, _ = sb.DEFECT_TABLE["STATIC_PAN_ONLY"]
    assert deduction == 10.0
    assert fail_level is True
    score, verdict = sb.compute_score_and_verdict(["STATIC_PAN_ONLY"], pairing_ok=True)
    assert score == 0.0
    assert verdict == "fail"


def test_latest_failed_feedback_filters_below_threshold_for_keyframe_and_clip(store):
    # Keyframe failed task: 1 pass judge (95), 2 below-threshold judges (80, 0 hard_fail)
    tid_kf = _task(store)["task_id"]
    bg.submit_score(store, tid_kf, "muse-02", _score(95))
    b1 = _score(80, evidence="Glovebox ring missing on right port.")
    b1["fix_instruction"] = "Draw two clear round glove ports and route gloved arm through the right ring."
    bg.submit_score(store, tid_kf, "muse-03", b1)
    b2 = _score(90, evidence="Visible text PORT on blue panel.")
    b2.update({
        "hard_fail": True,
        "hard_fail_reason": "TEXT_LEAK: PORT on panel",
        "fix_instruction": "Remove all lettering on the rack panel.",
    })
    bg.submit_score(store, tid_kf, "muse-04", b2)

    fb_kf = bg.latest_failed_feedback(store, "itm_test", 1, artifact_kind="keyframe")
    assert fb_kf is not None
    assert fb_kf["task_id"] == tid_kf
    assert fb_kf["artifact_kind"] == "keyframe"
    assert len(fb_kf["critiques"]) == 2
    assert all(c["total"] < 92 or c["hard_fail"] for c in fb_kf["critiques"])
    assert "judge" not in str(fb_kf["critiques"])
    assert any("glove ports" in (c.get("fix_instruction") or "") for c in fb_kf["critiques"])
    assert len(fb_kf["weak_dimensions"]) > 0

    # Clip failed task (e.g. STATIC_PAN_ONLY hard_fail)
    store.execute(
        "INSERT INTO shots (id,item_id,index_num,status,keyframe_status,visual_prompt) "
        "VALUES ('s1','itm_test',1,'pending','approved',?)",
        (STYLE + " An empty capsule undocking in orbit, smooth 3D drift.",),
    )
    store.execute(
        "INSERT INTO todo_videos (id,item_id,seq_num,video_asset_id,duration_sec,covered_shot_indexes) "
        "VALUES ('v1','itm_test',5,'ast_v1',7.0,'[1]')"
    )
    tid_clip = bg.create_task(store, {
        "item_id": "itm_test",
        "artifact_kind": "clip",
        "artifact_seq": 5,
        "narration": "Capsule undocks cleanly.",
        "must_show": ["empty capsule"],
        "must_not_show": ["text"],
    }, "owner")["task_id"]
    bg.submit_score(store, tid_clip, "muse-02", _score(95))
    c1 = _score(85, evidence="Only slow camera zoom, capsule is frozen.")
    c1.update({
        "hard_fail": True,
        "hard_fail_reason": "INVENTED_ACTION: capsule does not undock, frame stays still",
        "fix_instruction": "Animate capsule undocking drift + thruster pulse, not still pan.",
    })
    bg.submit_score(store, tid_clip, "muse-03", c1)
    c2 = _score(88, evidence="No subject movement between start and end.")
    c2["fix_instruction"] = "Add real 3D drift separation from docking ring."
    bg.submit_score(store, tid_clip, "muse-04", c2)

    fb_clip = bg.latest_failed_feedback(store, "itm_test", 1, artifact_kind="clip")
    assert fb_clip is not None
    assert fb_clip["task_id"] == tid_clip
    assert fb_clip["artifact_kind"] == "clip"
    assert len(fb_clip["critiques"]) == 2
    assert any("INVENTED_ACTION" in (c.get("hard_fail_reason") or "") for c in fb_clip["critiques"])
    assert any("undocking drift" in (c.get("fix_instruction") or "") for c in fb_clip["critiques"])


def _seed_v2_item_and_shot(store, item_id="itm_v2_bg"):
    from backend.app import service_prompt_authoring as pa
    from backend.app import service_video_qc as vqc
    import time

    pa.ensure(store)
    vqc.ensure(store)
    store.execute(
        "INSERT INTO items (id,title,type,status,style_lock_version,pipeline_version) "
        "VALUES (?,'V2 BG','long_video','todo','3d_exploded',2)",
        (item_id,),
    )
    store.execute(
        "INSERT INTO shots (id,item_id,script_version,index_num,status,keyframe_status,"
        "prompt_status,visual_prompt,motion_prompt,board_status,updated_at) "
        "VALUES ('s_v2',?,1,1,'pending','pending_review','approved',?,'Solar wing rotates smoothly.',"
        "'empty',?)",
        (item_id, PROMPT, time.time()),
    )
    store.execute(
        "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,image_asset_id) "
        "VALUES ('kf_v2',?,'keyframe',1,1,'ast_kf_v2')",
        (item_id,),
    )


def test_early_fail_closure_and_3fail_holds_the_shot_on_v2(store):
    """3 lần bị trả ⇒ GIỮ shot cho owner, không tự xếp lại hàng đợi.

    Trước đây lần thứ 3 chỉ đẩy `needs_revision` rồi đặt lại bộ đếm: muse sửa
    một vòng, fail tiếp 3 lần nữa mới tới `needs_owner` — tức 6 lượt vẽ lại cho
    cùng một artefact. Ba lần là ngưỡng (config), và lần thứ 3 phải dừng.
    """
    _seed_v2_item_and_shot(store, "itm_v2_cb")

    for fail_num in range(1, 4):
        tid = bg.create_task(store, {
            "item_id": "itm_v2_cb",
            "artifact_kind": "keyframe",
            "artifact_seq": 1,
            "generator": "muse-01",
            "narration": "This one goes up empty.",
            "must_show": ["empty seats"],
            "must_not_show": ["astronaut"],
        }, "auto")["task_id"]
        # 2 scores of 70 & 75 -> (70+75+100)/3 = 82 < 92 -> Early Fail Closure at 2/3!
        bg.submit_score(store, tid, "muse-02", _score(80))
        out = bg.submit_score(store, tid, "muse-03", _score(85))
        assert out["status"] == "failed"

        srow = store.query_one(
            "SELECT prompt_status, keyframe_reject_count, held_reason, held_detail "
            "FROM shots WHERE item_id='itm_v2_cb' AND index_num=1"
        )
        if fail_num < 3:
            # Chưa đủ 3 lần: không được giữ, và bộ đếm phải là số lần THẬT.
            assert srow["prompt_status"] != "needs_owner"
            assert int(srow["keyframe_reject_count"] or 0) == fail_num
        else:
            assert srow["prompt_status"] == "needs_owner"
            assert int(srow["keyframe_reject_count"] or 0) == 3
            assert srow["held_reason"] == "HUMAN_REJECT"
            assert "3 lần" in (srow["held_detail"] or "")


def test_clip_pass_fail_dynamic_quorum_and_judge_stats(store):
    import json
    import time
    _seed_v2_item_and_shot(store, "itm_v2_clip")
    store.execute("UPDATE shots SET keyframe_status='approved' WHERE item_id='itm_v2_clip' AND index_num=1")
    store.execute(
        "INSERT INTO todo_videos (id,item_id,seq_num,video_asset_id,duration_sec,covered_shot_indexes,qc_meta_json) "
        "VALUES ('v_v2','itm_v2_clip',1,'ast_v_v2',7.0,'[1]',?)",
        (json.dumps({"diff_start_end": 8.4, "max_step_diff": 5.2, "motion_warning": "SUSPECTED_LOW_MOTION_OR_KEN_BURNS"}),),
    )

    tid = bg.create_task(store, {
        "item_id": "itm_v2_clip",
        "artifact_kind": "clip",
        "artifact_seq": 1,
        "generator": "muse-01",
        "narration": "This one goes up empty.",
        "must_show": ["empty seats"],
    }, "auto")["task_id"]

    payload = bg.next_task(store, "muse-02")["task"]
    assert "motion_qc_alert" in payload
    assert payload["motion_qc_alert"]["diff_start_end"] == 8.4

    # 2 online judges (muse-02, muse-03) submit passing scores, age task > 30m -> Dynamic Quorum closes as passed -> board_status='green'!
    bg.submit_score(store, tid, "muse-02", _score(98))
    bg.submit_score(store, tid, "muse-03", _score(96))
    now_ts = time.time()
    store.execute("UPDATE blind_gate_tasks SET created_at=? WHERE task_id=?", (now_ts - 2400, tid))
    store.execute(
        "CREATE TABLE IF NOT EXISTS muse_presence (identity TEXT PRIMARY KEY, state TEXT, item_id TEXT, shot_index INTEGER, note TEXT, last_seen REAL)"
    )
    store.execute("INSERT OR REPLACE INTO muse_presence VALUES ('muse-02','working',NULL,NULL,NULL,?)", (now_ts,))
    store.execute("INSERT OR REPLACE INTO muse_presence VALUES ('muse-03','working',NULL,NULL,NULL,?)", (now_ts,))

    settled = bg.settle_stale_open_tasks(store)
    assert settled == 1
    assert store.query_one("SELECT board_status FROM shots WHERE item_id='itm_v2_clip' AND index_num=1")["board_status"] == "green"

    # Judge stats telemetry detects bias
    for i in range(3):
        t_b = _task(store, generator="muse-99")["task_id"]
        bg.submit_score(store, t_b, "muse-strict", _score(78))  # strict outlier
        bg.submit_score(store, t_b, "muse-fair1", _score(98))
        bg.submit_score(store, t_b, "muse-fair2", _score(99))
    stats = bg.judge_stats(store, days=7)
    strict_row = next(j for j in stats["judges"] if j["judge"] == "muse-strict")
    assert strict_row["flag"] == "outlier_strict"
    assert strict_row["peer_bias"] < -8.0


# --- Watermark: defect code cứng + payload bắt buộc soi ----------------------

def test_watermark_defect_code_is_hard_fail_and_public():
    """Watermark là lỗi TUYỆT ĐỐI — không phải trừ điểm.

    Sự cố `itm_2cae6528d496`: 82 clip mang "© StickSto" vào bản cuối vì thang
    chấm không có mã nào để judge gắn cờ.
    """
    from backend.app import service_board as sb

    assert "WATERMARK" in sb.DEFECT_TABLE
    deduction, fail_level, desc = sb.DEFECT_TABLE["WATERMARK"]
    assert deduction == 10.0, "watermark phải kéo điểm về 0"
    assert fail_level is True, "watermark phải là hard-fail, không phải trừ điểm thường"
    assert "watermark" in desc.lower() or "logo" in desc.lower()

    # Không có lỗi nào khác, chỉ watermark → vẫn fail, điểm 0.
    score, verdict = sb.compute_score_and_verdict(["WATERMARK"], pairing_ok=True)
    assert score == 0.0
    assert verdict == "fail"

    codes = {c["code"]: c for c in sb.defect_codes_public()}
    assert "WATERMARK" in codes
    assert codes["WATERMARK"]["fail_level"] is True


def test_defect_codes_endpoint_lists_watermark(client, admin):
    r = client.get("/api/v1/board/defect-codes", headers=admin)
    assert r.status_code == 200, r.text
    codes = {c["code"]: c for c in r.json()["codes"]}
    assert "WATERMARK" in codes, sorted(codes)
    assert codes["WATERMARK"]["fail_level"] is True


def test_clip_gate_payload_requires_watermark_and_watermark_hard_fails(store):
    """Clip payload phải nhắc soi watermark; chấm dính watermark thì hard-fail
    kể cả khi các chiều khác cho điểm cao."""
    store.execute(
        "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,image_asset_id) "
        "VALUES ('kf1','itm_wm','keyframe',1,1,'ast_kf1')"
    )
    store.execute(
        "INSERT INTO shots (id,item_id,index_num,status,visual_prompt) "
        "VALUES ('s1','itm_wm',1,'pending',?)", (PROMPT,)
    )
    store.execute(
        "INSERT INTO todo_videos (id,item_id,seq_num,video_asset_id,duration_sec,"
        "covered_shot_indexes) VALUES ('v1','itm_wm',5,'ast_v1',7.0,'[1]')"
    )
    task = bg.create_task(store, {
        "item_id": "itm_wm", "artifact_kind": "clip", "artifact_seq": 5,
        "narration": "This one goes up empty.",
        "must_show": ["empty capsule"], "must_not_show": ["crew"],
    }, "owner")
    payload = bg.next_task(store, "muse-77")["task"]
    assert "watermark_clause" in payload
    assert any("watermark" in str(x).lower() for x in payload["must_not_show"])
    assert any("watermark" in str(x).lower() for x in payload["must_not_show"])
    # KHÔNG được cấm "logo" nói chung: video về NASA thì tên lửa có logo NASA,
    # đó là chi tiết thật của chủ thể. Chỉ cấm watermark của bên bán asset.
    assert not any(str(x).strip().lower() == "logo" for x in payload["must_not_show"])

    body = _score(99)  # tổng 99 — nếu không hard-fail thì đã pass
    body.update({
        "hard_fail": True,
        "hard_fail_reason": "WATERMARK: © StickSto burned into bottom-right corner",
    })
    body["fix_instruction"] = (
        "Remove the baked-in watermark/logo and regenerate a clean clip with no branding."
    )
    out = bg.submit_score(store, task["task_id"], "muse-78", body)
    assert out["received"]["total"] == 0
    assert out["received"]["verdict"] == "fail"
