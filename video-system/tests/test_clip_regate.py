"""Upload clip mới cho cùng shot phải VOID task chấm mù cũ.

Sự cố `itm_2cae6528d496`: 23 task chấm mù trỏ vào `artifact_seq`/sha không còn
tồn tại. Task cũ (đã `passed`) vẫn nằm đó khiến board tưởng clip hiện tại đã
qua cổng. Test khoá lại: sau khi thay clip, chỉ còn MỘT task còn hiệu lực.
"""
from __future__ import annotations

import time
import uuid

from backend.app import service_prompt_authoring as pa
from backend.app.config import resolve_style_profile


def _valid_prompt() -> str:
    return resolve_style_profile(None)["style_block"] + " A capsule drifts in orbit."


def test_reupload_clip_voids_previous_gate_task(store_fixture):
    from backend.app.main import _auto_gate_clip

    pa.ensure(store_fixture)
    item = "itm_reup_" + uuid.uuid4().hex[:8]
    store_fixture.execute(
        "INSERT INTO items (id,title,type,status,style_lock_version,pipeline_version) "
        "VALUES (?,?,?,?,?,?)", (item, "reup", "long_video", "todo", "3d_exploded", 2))
    store_fixture.execute(
        "INSERT INTO shots (id,item_id,script_version,index_num,status,keyframe_status,"
        "prompt_status,visual_prompt,board_status,updated_at,narration) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (f"s_{item}", item, 1, 1, "pending", "approved", "approved",
         _valid_prompt(), "empty", time.time(), "The capsule drifts."))
    store_fixture.execute(
        "INSERT INTO todo_videos (id,item_id,seq_num,video_asset_id,duration_sec,"
        "covered_shot_indexes,sha256) VALUES (?,?,?,?,?,?,?)",
        (f"v_{item}", item, 1, "ast1", 8.0, "[1]", "sha-one"))

    first = _auto_gate_clip(item, [1], 1, generator="muse-1")
    assert first and first.get("task_id"), first
    t1 = first["task_id"]
    row = store_fixture.query_one(
        "SELECT status, artifact_sha FROM blind_gate_tasks WHERE task_id=?", (t1,))
    assert row["status"] == "open"
    assert row["artifact_sha"] == "sha-one"

    # Giả lập clip cũ đã chấm xong và PASS — đây mới là ca sinh task mồ côi:
    # code cũ chỉ void task `open`, nên một task `passed` của clip cũ nằm lại.
    store_fixture.execute(
        "UPDATE blind_gate_tasks SET status='passed', final_score=98, final_verdict='pass' "
        "WHERE task_id=?", (t1,))

    # Clip bị THAY: cùng seq, bytes khác (sha đổi).
    store_fixture.execute(
        "UPDATE todo_videos SET sha256='sha-two' WHERE item_id=? AND seq_num=1", (item,))
    second = _auto_gate_clip(item, [1], 1, generator="muse-1")
    assert second and second.get("task_id") != t1, second

    old = store_fixture.query_one(
        "SELECT status FROM blind_gate_tasks WHERE task_id=?", (t1,))
    assert old["status"] == "void", "task của clip cũ phải bị void, không được phủ clip mới"

    coverage = store_fixture.query_one(
        "SELECT COUNT(*) AS n FROM blind_gate_tasks WHERE item_id=? AND artifact_kind='clip' "
        "AND artifact_seq=1 AND status != 'void'", (item,))
    assert coverage["n"] == 1, "coverage không được nhân đôi sau khi thay clip"

    new = store_fixture.query_one(
        "SELECT status, artifact_sha FROM blind_gate_tasks WHERE task_id=?",
        (second["task_id"],))
    assert new["status"] == "open"
    assert new["artifact_sha"] == "sha-two"


def test_reupload_identical_clip_reuses_task(store_fixture):
    """Nộp lại Y NGUYÊN bytes (muse retry mạng) thì dùng lại task, không chấm lại."""
    from backend.app.main import _auto_gate_clip

    pa.ensure(store_fixture)
    item = "itm_same_" + uuid.uuid4().hex[:8]
    store_fixture.execute(
        "INSERT INTO items (id,title,type,status,style_lock_version,pipeline_version) "
        "VALUES (?,?,?,?,?,?)", (item, "same", "long_video", "todo", "3d_exploded", 2))
    store_fixture.execute(
        "INSERT INTO shots (id,item_id,script_version,index_num,status,keyframe_status,"
        "prompt_status,visual_prompt,board_status,updated_at,narration) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (f"s_{item}", item, 1, 1, "pending", "approved", "approved",
         _valid_prompt(), "empty", time.time(), "The capsule drifts."))
    store_fixture.execute(
        "INSERT INTO todo_videos (id,item_id,seq_num,video_asset_id,duration_sec,"
        "covered_shot_indexes,sha256) VALUES (?,?,?,?,?,?,?)",
        (f"v_{item}", item, 1, "ast1", 8.0, "[1]", "sha-same"))

    first = _auto_gate_clip(item, [1], 1, generator="muse-1")
    second = _auto_gate_clip(item, [1], 1, generator="muse-1")
    assert second.get("reused") is True
    assert second["task_id"] == first["task_id"]
