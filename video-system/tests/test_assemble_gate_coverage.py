"""Ráp video phải chặn clip chưa qua cổng chấm mù.

Sự cố `itm_2cae6528d496`: 82 clip vào bản cuối, chỉ 14 clip có task chấm mù
khớp bytes, 5 clip đã FAIL vẫn nằm trong video. Ba test dưới khoá lại điều
kiện eligibility: có task `clip`, đúng sha hiện tại, và đã PASS.
"""
from __future__ import annotations

import time

import pytest

from backend.app import service_blind_gate as bg
from backend.app import service_prompt_authoring as pa
from backend.app.service_assembler import AssemblerService, ClipGateError
from backend.app.service_items import ItemService
from backend.app.service_todos import TodoService
from backend.app.store import SQLiteStore

ITEM = "itm_asm"


@pytest.fixture()
def store(tmp_path):
    s = SQLiteStore(tmp_path / "assemble_gate.db")
    pa.ensure(s)          # thêm items.pipeline_version + cột shots của pipeline v2
    bg._ensure(s)         # bảng blind_gate_tasks / blind_gate_scores
    return s


def _svc(store) -> AssemblerService:
    items = ItemService(store)
    return AssemblerService(store, items, TodoService(store, items))


def _seed_v2_item(store, item_id: str = ITEM) -> None:
    store.execute(
        "INSERT INTO items (id,title,type,status,style_lock_version,pipeline_version) "
        "VALUES (?,?,?,?,?,?)",
        (item_id, "Assemble gate", "long_video", "todo", "v3", 2),
    )


def _seed_video(store, item_id: str = ITEM, seq: int = 1, sha: str = "sha-current") -> None:
    store.execute(
        "INSERT INTO todo_videos (id,item_id,seq_num,video_asset_id,duration_sec,"
        "covered_shot_indexes,sha256,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (f"tv_{seq}", item_id, seq, f"ast_{seq}", 8.0, "[1]", sha, time.time(), time.time()),
    )


def _seed_clip_task(store, item_id: str = ITEM, seq: int = 1, sha: str = "sha-current",
                    status: str = "passed", verdict: str = "pass") -> str:
    tid = f"bgt_asm_{seq}"
    store.execute(
        "INSERT INTO blind_gate_tasks (task_id,item_id,artifact_kind,artifact_seq,"
        "narration,must_show_json,must_not_show_json,rubric,need_judges,status,"
        "final_score,final_verdict,created_at,artifact_sha) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (tid, item_id, "clip", seq, "The capsule drifts.", "[]", "[]",
         "RUBRIC_100@v1", 3, status, 98, verdict, time.time(), sha),
    )
    return tid


def test_assembler_refuses_clip_without_gate_task(store):
    _seed_v2_item(store)
    _seed_video(store)  # clip tồn tại nhưng chưa từng được chấm mù

    svc = _svc(store)
    with pytest.raises(ClipGateError) as e:
        svc.confirm_and_assemble(ITEM)
    assert e.value.reason == "no_gate_task"
    assert e.value.shot_index == 1
    assert "Shot 1" in e.value.message


def test_assembler_refuses_clip_whose_gate_failed(store):
    _seed_v2_item(store)
    _seed_video(store)
    _seed_clip_task(store, status="failed", verdict="fail")

    with pytest.raises(ClipGateError) as e:
        _svc(store).confirm_and_assemble(ITEM)
    assert e.value.reason == "gate_not_passed"


def test_assembler_refuses_clip_whose_task_is_for_other_bytes(store):
    _seed_v2_item(store)
    _seed_video(store, sha="sha-new")
    # task đã pass nhưng cho một bản clip cũ (sha khác) ⇒ không còn phủ clip mới
    _seed_clip_task(store, sha="sha-old", status="passed", verdict="pass")

    with pytest.raises(ClipGateError) as e:
        _svc(store).confirm_and_assemble(ITEM)
    assert e.value.reason == "stale_gate_task"


def test_assembler_accepts_clip_with_passed_gate_task(store):
    _seed_v2_item(store)
    _seed_video(store, sha="sha-current")
    _seed_clip_task(store, sha="sha-current", status="passed", verdict="pass")

    svc = _svc(store)
    videos = svc.todos.list_videos(ITEM)
    # Không ném lỗi ⇒ clip đủ điều kiện ráp.
    svc._assert_clip_gate_coverage(ITEM, videos)


def test_legacy_v1_item_is_not_forced_through_blind_gate(store):
    """Job v1 dùng cổng 2 phiếu cũ, không sinh task chấm mù — không được chặn oan."""
    store.execute(
        "INSERT INTO items (id,title,type,status,style_lock_version,pipeline_version) "
        "VALUES (?,?,?,?,?,?)", (ITEM, "legacy", "long_video", "todo", "v3", 1))
    _seed_video(store)
    svc = _svc(store)
    svc._assert_clip_gate_coverage(ITEM, svc.todos.list_videos(ITEM))  # không ném lỗi
