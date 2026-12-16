"""Khoá các lỗ audit ISS v9 pilot (itm_19f110182664, 2026-12-17).

1. Một phiếu `shot_review` pass lẻ hạ shot đang `green` (đã pass Blind Gate)
   về `generated` → v2 không dispatch review nên shot kẹt vĩnh viễn (shot 3).
2. `settle_stale_open_tasks` chốt PASS bằng 1 phiếu duy nhất (KF3/4/5, clip 3).
3. `latest_failed_feedback` bỏ góp ý của phiếu đạt → lần gen sau không thấy.
4. Payload không có URL keyframe hiện tại → clip regen lệch bố cục keyframe
   (clip 10: panel vuông chính diện + bịa số PSI thay vì panel nghiêng).
"""
from __future__ import annotations

import time

from backend.app import service_blind_gate as bg
from backend.app import service_board as board_svc
from backend.app import service_prompt_authoring as pa
from backend.app.store import SQLiteStore


class _Items:
    def __init__(self, store):
        self.store = store

    def get(self, item_id):
        return self.store.query_one("SELECT * FROM items WHERE id=?", (item_id,))

    def event(self, *args, **kwargs):
        return None


def _seed(store: SQLiteStore, item_id: str = "itm_fix") -> None:
    pa.ensure(store)
    store.execute(
        "INSERT INTO items (id,title,type,status,pipeline_version) VALUES (?,?,?,?,?)",
        (item_id, "fix", "long_video", "todo", 2),
    )
    store.execute(
        "INSERT INTO shots (id,item_id,index_num,status,visual_prompt,narration,"
        "audio_start_sec,audio_end_sec,board_status,video_hash,video_version,"
        "uploaded_by,declared_generator) "
        "VALUES (?,?,1,'pending',?,?,0.0,3.0,'green','vh1',1,'muse-a','muse-a')",
        ("shot_fix_1", item_id, "a prompt", "line 1"),
    )


def _task(store: SQLiteStore, task_id: str, item_id: str = "itm_fix") -> None:
    store.execute(
        "INSERT INTO blind_gate_tasks (task_id,item_id,artifact_kind,artifact_seq,"
        "generator,narration,must_show_json,must_not_show_json,rubric,need_judges,"
        "status,created_by,created_at,threshold) "
        "VALUES (?,?, 'clip', 1, 'muse-a', 'line 1', '[]', '[]', 'RUBRIC_100@v1', 3, "
        "'failed', 'auto', ?, 92)",
        (task_id, item_id, time.time()),
    )


def _dims(total: int) -> list[int]:
    caps = [30, 20, 20, 15, 15]
    out: list[int] = []
    rem = total
    for cap in caps:
        v = min(cap, max(0, rem))
        out.append(v)
        rem -= v
    return out


def _score(store: SQLiteStore, task_id: str, judge: str, total: int,
           fix: str | None = None, hard_fail: int = 0) -> None:
    dims = _dims(total) if not hard_fail else [0, 0, 0, 0, 0]
    store.execute(
        "INSERT INTO blind_gate_scores (id,task_id,judge,fidelity,specificity,"
        "continuity,readability,craft,hard_fail,hard_fail_reason,total,verdict,"
        "evidence,fix_instruction,created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (f"bgs_{task_id}_{judge}", task_id, judge, *dims, hard_fail,
         "HF" if hard_fail else None, total,
         "pass" if total >= 92 else ("weak" if total >= 77 else "fail"),
         "evidence text", fix, time.time()),
    )


def test_shot_review_pass_does_not_downgrade_green(tmp_path):
    store = SQLiteStore(tmp_path / "a.db")
    _seed(store)
    board = board_svc.BoardService(store, _Items(store))
    board.submit_review("itm_fix", 1, "muse-b", {
        "defect_codes": [], "pairing_ok": True, "note": "ok",
    })
    row = store.query_one(
        "SELECT board_status FROM shots WHERE item_id='itm_fix' AND index_num=1")
    assert row["board_status"] == "green", "1 phiếu review pass không được hạ shot đã xanh"


def test_latest_failed_feedback_keeps_pass_minor_notes(tmp_path):
    store = SQLiteStore(tmp_path / "b.db")
    bg._ensure(store)
    _seed(store)
    _task(store, "bgt_fix")
    _score(store, "bgt_fix", "muse-b", 85, fix="thay mây khói bằng tia khí mảnh")
    _score(store, "bgt_fix", "muse-c", 94, fix="giữ tay bám ray lâu hơn")
    _score(store, "bgt_fix", "muse-d", 96, fix=None)
    fb = bg.latest_failed_feedback(store, "itm_fix", 1, artifact_kind="clip")
    assert fb is not None
    assert len(fb["critiques"]) == 1
    assert fb["critiques"][0]["total"] == 85
    assert [n["fix_instruction"] for n in fb["minor_notes"]] == ["giữ tay bám ray lâu hơn"]


def test_payload_carries_keyframe_anchor_for_clip_regen(tmp_path):
    store = SQLiteStore(tmp_path / "c.db")
    _seed(store)
    store.execute(
        "UPDATE shots SET keyframe_asset_id='ast_kf1', visual_prompt=? WHERE id='shot_fix_1'",
        ("Wide 16:9 shot of an orbital space station drifting above Earth, no text.",),
    )
    store.execute(
        "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,image_asset_id,sha256) "
        "VALUES ('timg_fix_kf','itm_fix','keyframe',1,1,'ast_kf1','sha_kf1')")
    board = board_svc.BoardService(store, _Items(store))
    shot = store.query_one("SELECT * FROM shots WHERE id='shot_fix_1'")
    payload = board._format_shot(shot, include_reviews=False)
    assert payload["keyframe"] is not None
    assert payload["keyframe"]["seq_num"] == 1
    assert payload["keyframe"]["url"] == "/api/v1/todos/itm_fix/images/1/file?kind=keyframe"
    assert "TIẾP NỐI" in (payload["keyframe_instruction"] or "")


def test_v2_legacy_review_cannot_revive_gate_failed_shot(tmp_path):
    """Phiếu shot_review kiểu cũ không được đổi board_status ở pipeline v2.

    Sự cố thật 2026-12-17: shot 4 (clip 7 bị cổng loại 0 điểm vì 2 phiếu
    hard_fail) được 2 phiếu shot_review pass kéo về 'green'; shot 2 (clip 11
    trượt cổng 86) bị 1 phiếu pass đổi 'red' → 'generated' rồi dispatcher bỏ
    qua, kẹt vì không còn task cổng nào mở.
    """
    store = SQLiteStore(tmp_path / "d.db")
    _seed(store)
    store.execute(
        "UPDATE shots SET board_status='red', red_open=1 WHERE id='shot_fix_1'")
    board = board_svc.BoardService(store, _Items(store))

    board.submit_review("itm_fix", 1, "muse-b", {
        "defect_codes": [], "pairing_ok": True, "note": "ok",
    })
    row = store.query_one("SELECT board_status FROM shots WHERE id='shot_fix_1'")
    assert row["board_status"] == "red", "1 phiếu pass không được đổi 'red' → 'generated'"

    board.submit_review("itm_fix", 1, "muse-c", {
        "defect_codes": [], "pairing_ok": True, "note": "ok",
    })
    row = store.query_one("SELECT board_status FROM shots WHERE id='shot_fix_1'")
    assert row["board_status"] == "red", "2 phiếu pass cũng không được kéo 'green'"
