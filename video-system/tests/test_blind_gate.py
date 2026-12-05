"""Blind gate 95: giao task mù, chặn self-judge, lấy min, xử lý bất đồng."""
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
    return {
        "fidelity": 30 - min(base, 10),
        "specificity": 20,
        "continuity": 20 - max(base - 10, 0),
        "readability": 15,
        "craft": 15 - max(base - 10, 0),
        "evidence": evidence,
    }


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


def test_three_scores_take_min_and_close(store):
    tid = _task(store)["task_id"]
    bg.submit_score(store, tid, "muse-02", _score(98))
    bg.submit_score(store, tid, "muse-03", _score(99))
    out = bg.submit_score(store, tid, "muse-04", _score(97))
    assert out["status"] == "passed"
    assert out["judges_submitted"] == 3
    res = bg.result(store, tid)
    assert res["final_score"] == 97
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


def test_disagreement_adds_two_judges(store):
    tid = _task(store)["task_id"]
    bg.submit_score(store, tid, "muse-02", _score(88))
    bg.submit_score(store, tid, "muse-03", _score(100))
    out = bg.submit_score(store, tid, "muse-04", _score(100))
    assert out["need_judges"] == 5
    assert out["status"] == "open"


def test_hard_fail_forces_zero(store):
    tid = _task(store)["task_id"]
    body = _score(99)
    body.update({"hard_fail": True, "hard_fail_reason": "astronaut visible in cockpit"})
    out = bg.submit_score(store, tid, "muse-02", body)
    assert out["received"]["total"] == 0
    assert out["received"]["verdict"] == "fail"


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
    assert bg.result(store, tid)["final_score"] == 90


def test_keyframe_gate_still_requires_95(store):
    tid = _task(store)["task_id"]
    bg.submit_score(store, tid, "muse-02", _score(92))
    bg.submit_score(store, tid, "muse-03", _score(93))
    out = bg.submit_score(store, tid, "muse-04", _score(94))
    assert out["status"] == "failed"


def test_clip_gate_hands_judge_the_keyframe_to_compare(store):
    """Su co 2026-12-05: note muse dung nhung clip ve mot tau khac."""
    store.execute(
        "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,image_asset_id) "
        "VALUES ('kf1','itm_clip','keyframe',1,1,'ast_kf1')"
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
    assert bg.keyframe_info(store, tid)["seq"] == 1


def test_keyframe_task_has_no_anchor(store):
    tid = _task(store)["task_id"]
    payload = bg.next_task(store, "muse-02")["task"]
    assert "keyframe_url" not in payload
    with pytest.raises(bg.GateError):
        bg.keyframe_info(store, tid)


def test_clip_gate_hands_judge_the_keyframe_to_compare(store):
    """Su co 2026-12-05: note muse dung nhung clip ve mot tau khac."""
    store.execute(
        "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,image_asset_id) "
        "VALUES ('kf1','itm_clip','keyframe',1,1,'ast_kf1')"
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
    assert bg.keyframe_info(store, tid)["seq"] == 1


def test_keyframe_task_has_no_anchor(store):
    tid = _task(store)["task_id"]
    payload = bg.next_task(store, "muse-02")["task"]
    assert "keyframe_url" not in payload
    with pytest.raises(bg.GateError):
        bg.keyframe_info(store, tid)


def test_failed_gate_rejects_the_keyframe(store):
    """Gate 0 điểm mà keyframe vẫn 'approved' thì cổng 95 không có răng."""
    _seed_shot_with_refs(store)
    _seed_shot_row(store, "approved")
    task = bg.create_task(store, {
        "item_id": "itm_test", "artifact_kind": "keyframe", "artifact_seq": 1,
        "narration": "The capsule goes up empty.", "reference_ids": [101],
    }, "owner")
    tid = task["task_id"]
    body = _score(99)
    body.update({"hard_fail": True, "hard_fail_reason": "invented capsule"})
    bg.submit_score(store, tid, "muse-31", body)

    row = store.query_one(
        "SELECT keyframe_status FROM shots WHERE item_id='itm_test' AND index_num=1")
    assert row["keyframe_status"] == "rejected"


def test_passing_gate_does_not_auto_approve(store):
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
    assert row["keyframe_status"] == "pending_review"


def test_failed_gate_rejects_the_keyframe(store):
    """Gate 0 điểm mà keyframe vẫn 'approved' thì cổng 95 không có răng."""
    _seed_shot_with_refs(store)
    _seed_shot_row(store, "approved")
    task = bg.create_task(store, {
        "item_id": "itm_test", "artifact_kind": "keyframe", "artifact_seq": 1,
        "narration": "The capsule goes up empty.", "reference_ids": [101],
    }, "owner")
    tid = task["task_id"]
    body = _score(99)
    body.update({"hard_fail": True, "hard_fail_reason": "invented capsule"})
    bg.submit_score(store, tid, "muse-31", body)

    row = store.query_one(
        "SELECT keyframe_status FROM shots WHERE item_id='itm_test' AND index_num=1")
    assert row["keyframe_status"] == "rejected"


def test_passing_gate_does_not_auto_approve(store):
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
    assert row["keyframe_status"] == "pending_review"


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
    bg.submit_score(store, task["task_id"], "muse-51", body)

    shot = store.query_one(
        "SELECT keyframe_status, video_hash FROM shots WHERE id='s1'")
    assert shot["keyframe_status"] == "rejected"
    assert shot["video_hash"] is None
    left = store.query_one("SELECT COUNT(*) AS n FROM todo_videos WHERE item_id='itm_test'")
    assert left["n"] == 0


def test_gate_inherits_must_show_from_reference_facts(store):
    """must_show viết tay tách rời prompt thì lệnh gen và thang chấm nói khác nhau."""
    _seed_shot_with_refs(store)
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
