"""Góp ý yêu cầu re-gen phải đẩy shot vào poll và muse phải đọc được góp ý.

Nguyên tắc: feedback ở mức item (các báo cáo UPDATE/REGRESSION) KHÔNG được flood
poll. Chỉ `regenerate=true` + `shot_index` mới tạo việc, và việc đó phải mang
theo nội dung góp ý. Sau khi nộp artefact mới thì góp ý được đánh dấu đã xử lý
để không tái gen vô hạn.
"""
from __future__ import annotations

import io

import pytest
from PIL import Image

from backend.app import service_board as board_svc
from backend.app.store import SQLiteStore


def _png(color=(30, 60, 90)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 36), color).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def store(tmp_path):
    return SQLiteStore(tmp_path / "fb.db")


class _Items:
    """BoardService chỉ cần `items.get()` ở đây."""
    def __init__(self, store):
        self.store = store

    def get(self, item_id):
        return self.store.query_one("SELECT * FROM items WHERE id=?", (item_id,))

    def event(self, *args, **kwargs):
        return None


def _item(store, item_id="itm_fb"):
    store.execute(
        "INSERT INTO items (id,title,type,status,language) "
        "VALUES (?,?,?,'ready','en')", (item_id, "fb", "video"))
    for i in (1, 2):
        store.execute(
            "INSERT INTO shots (id,item_id,index_num,status,visual_prompt,narration,"
            "audio_start_sec,audio_end_sec) VALUES (?,?,?,'pending',?,?,?,?)",
            (f"s{i}", item_id, i, "a prompt", f"line {i}", 0.0, 7.0))


def _regen_feedback(shot_index=1, message="ve lai nón cụt", **over):
    row = {
        "item_id": "itm_fb", "shot_index": shot_index,
        "category": "other", "severity": "critical", "message": message,
        "original_text": "nose cone", "suggested_text": "blunt truncated cone",
        "agent_name": "viewer-01", "regenerate": True,
    }
    row.update(over)
    return row


def test_feedback_regen_shot_goes_to_the_poll_with_the_message(store):
    from backend.app import service_todos

    _item(store)
    todos = service_todos.TodoService(store, _Items(store))
    todos.submit_feedback("itm_fb", _regen_feedback(), actor="viewer-01")

    board = board_svc.BoardService(store, _Items(store))
    out = board.next_shot("itm_fb", "muse-99")
    assert out["reason"] == "feedback_regen", out
    shot = out["shot"]
    assert shot["index_num"] == 1
    assert len(shot["feedback"]) == 1
    assert shot["feedback"][0]["message"] == "ve lai nón cụt"
    assert shot["feedback"][0]["suggested_text"] == "blunt truncated cone"
    assert "ĐỌC HẾT" in shot["feedback_instruction"]
    assert "CRITICAL" in shot["feedback_instruction"]


def test_info_feedback_does_not_flood_the_poll(store):
    from backend.app import service_todos

    _item(store)
    todos = service_todos.TodoService(store, _Items(store))
    # Ba report kieu cu: khong co regenerate, khong shot_index.
    todos.submit_feedback("itm_fb", [
        {"category": "other", "severity": "warning", "message": "UPDATE run 1"},
        {"category": "other", "severity": "warning", "message": "UPDATE run 2"},
        {"category": "other", "severity": "critical", "message": "REGRESSION"},
    ], actor="external_video_agent")

    board = board_svc.BoardService(store, _Items(store))
    out = board.next_shot("itm_fb", "muse-99")
    assert out["reason"] != "feedback_regen", out


def test_regen_feedback_requires_a_shot_index(store):
    from backend.app import service_todos

    _item(store)
    todos = service_todos.TodoService(store, _Items(store))
    with pytest.raises(ValueError) as e:
        todos.submit_feedback("itm_fb", {
            "category": "other", "message": "sửa audio", "regenerate": True})
    assert "shot_index" in str(e.value)


def test_handling_feedback_removes_it_from_the_poll(store):
    from backend.app import service_todos

    _item(store)
    todos = service_todos.TodoService(store, _Items(store))
    res = todos.submit_feedback("itm_fb", _regen_feedback(), actor="viewer-01")
    fid = res["created_feedbacks"][0]["id"]
    board = board_svc.BoardService(store, _Items(store))
    assert board.next_shot("itm_fb", "muse-99")["reason"] == "feedback_regen"

    handled = todos.mark_feedback_handled("itm_fb", 1, "muse-99")
    assert handled == [fid]
    out = board.next_shot("itm_fb", "muse-98")
    assert out["reason"] != "feedback_regen", out
    row = store.query_one("SELECT handled_by,status FROM todo_feedbacks WHERE id=?", (fid,))
    assert row["handled_by"] == "muse-99"
    assert row["status"] == "open"  # vẫn open để người xem biết chưa resolve


def test_feedback_shows_on_the_board_shot_payload(store):
    from backend.app import service_todos

    _item(store)
    todos = service_todos.TodoService(store, _Items(store))
    todos.submit_feedback("itm_fb", _regen_feedback(message="vây tam giác bịa"),
                          actor="viewer-01")
    board = board_svc.BoardService(store, _Items(store))
    shot = board.get_shot("itm_fb", 1)
    assert shot["feedback"][0]["message"] == "vây tam giác bịa"
