"""Clip đỏ phải có fail brief trong `shot_reviews` để upload lại được.

Sự cố 2026-12-21 (itm_58229e3a2151): cổng mù v3 set `board_status='red'` nhưng
không ghi `shot_reviews` fail → `preflight_upload` đòi `addresses_review_id`
(422 brief_required) → muse-50 kẹt, không thể regen 8 clip đỏ.
"""
from __future__ import annotations

import json
import time
import uuid


def _seed_clip_task(store, item_id: str, shot_index: int, task_id: str) -> None:
    from backend.app import service_blind_gate as bg

    bg._ensure(store)
    now = time.time()
    store.execute(
        "INSERT OR REPLACE INTO items (id,title,type,status,language,pipeline_version,"
        "created_at,updated_at) VALUES (?,?,'todo','todo','en',2,?,?)",
        (item_id, "red brief job", now, now),
    )
    store.execute(
        "INSERT OR REPLACE INTO shots (id,item_id,script_version,index_num,status,"
        "keyframe_status,prompt_status,visual_prompt,board_status,video_hash,video_version,"
        "uploaded_by,updated_at,narration) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (f"s_{item_id}_{shot_index}", item_id, 1, shot_index, "pending", "approved",
         "approved", "prompt", "generated", "sha_red", 1, "muse-gen", now,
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


def _vote(hard_fail: bool = True) -> dict:
    if hard_fail:
        return {
            "fidelity": 0, "specificity": 0, "continuity": 0, "readability": 0, "craft": 0,
            "hard_fail": True,
            "hard_fail_reason": "WRONG_SUBJECT: subject replaced by a different object",
            "evidence": "Frames at 0.5/15/29s identical: no subject motion at all.",
            "fix_instruction": "Animate the subject with a real mechanism event across 30s.",
            "style_verdict": "matte",
        }
    return {
        "fidelity": 30, "specificity": 20, "continuity": 20, "readability": 15, "craft": 15,
        "evidence": "Frames show clear matte scene with readable composition.",
        "style_verdict": "matte",
    }


def test_rejected_clip_creates_fail_brief_that_unblocks_reupload(store_fixture):
    from backend.app import service_blind_gate as bg
    from backend.app.service_board import BoardService

    item_id = "itm_redbrief_" + uuid.uuid4().hex[:8]
    task_id = "bgt_redbrief_" + uuid.uuid4().hex[:8]
    _seed_clip_task(store_fixture, item_id, 1, task_id)

    bg.submit_score(store_fixture, task_id, "muse-a", _vote(True))
    bg.submit_score(store_fixture, task_id, "muse-b", _vote(True))
    task = store_fixture.query_one(
        "SELECT status, final_verdict FROM blind_gate_tasks WHERE task_id=?", (task_id,))
    assert (task["status"], task["final_verdict"]) == ("failed", "fail")

    shot = store_fixture.query_one(
        "SELECT board_status, red_open FROM shots WHERE item_id=? AND index_num=1", (item_id,))
    assert shot["board_status"] == "red" and int(shot["red_open"]) == 1

    briefs = store_fixture.query(
        "SELECT * FROM shot_reviews WHERE item_id=? AND shot_index=1 AND verdict='fail' "
        "AND stale=0", (item_id,))
    assert len(briefs) == 1, briefs
    brief = briefs[0]
    assert brief["video_hash"] == "sha_red"
    assert brief["reviewer"] == "blind-gate"
    regen = json.loads(brief["regen_brief_json"])
    assert regen["defect_code"] == "BLIND_GATE_FAIL"
    assert any("Animate the subject" in x for x in regen["fix_instructions"])

    # addresses_review_id của brief phải mở khoá được preflight upload lại.
    from backend.app.service_items import ItemService

    board = BoardService(store_fixture, ItemService(store_fixture))
    board.preflight_upload(item_id, 1, "muse-other", addresses_review_id=brief["id"])
