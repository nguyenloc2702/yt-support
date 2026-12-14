"""Nối dây reference/must_not_show giữa contract và blind gate.

Hai lỗi độc lập được khoá ở đây:

1. `must_not_show` của contract bị vứt bỏ trên đường vào task: `create_task`
   chỉ có fallback cho `must_show`, và hai hàm auto-gate dựng `body` không gửi
   `must_not_show`. Giám khảo không bao giờ biết "không được thấy chữ/số/
   watermark" dù contract đã tính ra.
2. `_available_reference_seqs` tự lọc `shot_index = ?` trong khi bộ thu ảnh chỉ
   ghi `shot_index` của shot ĐẦU nhóm và đánh dấu cả nhóm trong
   `covered_shot_indexes`. Shot 2..5 trong nhóm không thấy ảnh của chính mình →
   422 `invalid_reference_ids` chặn oan.
"""
from __future__ import annotations

import json
import time

import pytest

from backend.app import service_blind_gate as bg
from backend.app import service_contract as contract
from backend.app.store import SQLiteStore


@pytest.fixture()
def store(tmp_path):
    return SQLiteStore(tmp_path / "gate_wiring.db")


def _insert_image(store, *, seq: int, kind: str, shot_index: int | None,
                  covered: str | None = None) -> None:
    now = time.time()
    store.execute(
        "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,name,"
        "image_asset_id,filename,sha256,covered_shot_indexes,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (f"img_{kind}_{seq}", "itm_wire", kind, seq, shot_index, f"{kind}_{seq}.png",
         f"asset_{seq}", f"{kind}_{seq}.png", f"sha_{seq}", covered, now, now),
    )


def test_create_task_persists_must_not_show(store):
    """`must_not_show` gửi vào body phải nằm nguyên trong DB."""
    mn = ["no letters", "no numerals", "no watermark"]
    task = bg.create_task(store, {
        "item_id": "itm_wire",
        "artifact_kind": "keyframe",
        "artifact_seq": 1,
        "generator": "muse-01",
        "narration": "This one goes up empty.",
        "must_show": ["empty capsule"],
        "must_not_show": mn,
    }, "owner")
    row = store.query_one(
        "SELECT must_not_show_json FROM blind_gate_tasks WHERE task_id=?",
        (task["task_id"],),
    )
    assert json.loads(row["must_not_show_json"]) == mn
    # Không bị nới lỏng trên đường ra payload mù.
    assert set(task["must_not_show"]) == set(mn)


def test_available_reference_seqs_sees_grouped_shot(store):
    """Ảnh gắn vào shot ĐẦU nhóm vẫn phải thấy được khi hỏi shot 3."""
    # Keyframe của shot 3 để `shot_index_for_artifact` trả 3.
    _insert_image(store, seq=3, kind="keyframe", shot_index=3)
    # Ảnh thật ghi vào shot 1 nhưng phủ cả nhóm 1..5.
    _insert_image(store, seq=10, kind="reference", shot_index=1,
                  covered="[1,2,3,4,5]")

    assert bg._available_reference_seqs(store, "itm_wire", "keyframe", 3) == {10}


def test_available_reference_seqs_matches_contract(store):
    """Hai định nghĩa "ảnh thật của shot" phải trả CÙNG một tập seq_num."""
    _insert_image(store, seq=3, kind="keyframe", shot_index=3)
    _insert_image(store, seq=10, kind="reference", shot_index=1,
                  covered="[1,2,3,4,5]")
    _insert_image(store, seq=11, kind="reference", shot_index=3)

    refs = contract.references_for_shot(store, "itm_wire", 3)
    from_contract = {int(r["seq_num"]) for r in refs}
    from_gate = bg._available_reference_seqs(store, "itm_wire", "keyframe", 3)

    assert from_contract == from_gate == {10, 11}


def test_available_reference_seqs_empty_when_no_references(store):
    """Không có ảnh reference nào → set() rỗng, không ném lỗi."""
    _insert_image(store, seq=3, kind="keyframe", shot_index=3)

    assert bg._available_reference_seqs(store, "itm_wire", "keyframe", 3) == set()
