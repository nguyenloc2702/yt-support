"""Xoa anh/video phai tra shot ve hang cho, khong de trang thai cu.

Bug 2026-12-03: `delete_image` / `delete_video` chi xoa hang trong
`todo_images` / `todo_videos`, khong reset `shots.keyframe_status` /
`shots.video_hash`. Board vi the van coi shot da co bai va khong giao lai viec.
"""
from __future__ import annotations

import uuid

from backend.app.service_items import ItemService
from backend.app.service_todos import TodoService
from backend.app.store import SQLiteStore


def _env(tmp_path):
    store = SQLiteStore(tmp_path / "delete.db")
    items = ItemService(store)
    return store, items, TodoService(store, items)


def _item(store) -> str:
    item_id = f"itm_del_{uuid.uuid4().hex[:10]}"
    store.execute(
        "INSERT INTO items (id,title,type,status,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?)",
        (item_id, "delete test", "todo", "todo", 1.0, 1.0),
    )
    return item_id


def _shot(store, item_id: str, **over) -> str:
    shot_id = f"sht_del_{uuid.uuid4().hex[:10]}"
    cols = {
        "id": shot_id,
        "item_id": item_id,
        "index_num": 1,
        "status": "pending",
        "script_version": 1,
        "created_at": 1.0,
        "updated_at": 1.0,
    }
    cols.update(over)
    keys = ",".join(cols)
    marks = ",".join("?" for _ in cols)
    store.execute(f"INSERT INTO shots ({keys}) VALUES ({marks})", tuple(cols.values()))
    return shot_id


def test_delete_keyframe_resets_shot_and_reviews(tmp_path):
    store, _items, todos = _env(tmp_path)
    item_id = _item(store)
    _shot(
        store, item_id,
        keyframe_status="approved",
        keyframe_asset_id="ast_kf",
        keyframe_hash="k" * 64,
        keyframe_round=1,
        keyframe_reject_count=0,
        keyframe_uploaded_by="muse-01",
        keyframe_character_hashes='{"commander":"h"}',
    )
    store.execute(
        "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,"
        "image_asset_id,sha256,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        ("img_kf", item_id, "keyframe", 1, 1, "ast_kf", "k" * 64, 1.0, 1.0),
    )
    store.execute(
        "INSERT INTO keyframe_reviews (id,item_id,shot_index,keyframe_round,"
        "keyframe_hash,reviewer,verdict,stale,created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        ("kfr_old", item_id, 1, 1, "k" * 64, "muse-02", "approve", 0, 1.0),
    )

    todos.delete_image(item_id, 1, kind="keyframe")

    shot = store.query_one(
        "SELECT * FROM shots WHERE item_id=? AND index_num=1", (item_id,))
    assert shot["keyframe_status"] is None
    assert shot["keyframe_asset_id"] is None
    assert shot["keyframe_hash"] is None
    assert shot["keyframe_round"] == 0
    assert shot["keyframe_uploaded_by"] is None
    review = store.query_one(
        "SELECT stale FROM keyframe_reviews WHERE id='kfr_old'")
    assert review["stale"] == 1


def test_delete_video_resets_shot_and_reviews(tmp_path):
    store, _items, todos = _env(tmp_path)
    item_id = _item(store)
    _shot(
        store, item_id,
        video_hash="v" * 64,
        video_asset_id="ast_v",
        board_status="generated",
        agent_checked=1,
        video_version=1,
        uploaded_by="muse-01",
        declared_generator="muse-01",
        review_claimed_by="muse-02",
        review_claim_lease_until=999999.0,
    )
    store.execute(
        "INSERT INTO todo_videos (id,item_id,seq_num,video_asset_id,sha256,"
        "duration_sec,covered_shot_indexes,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        ("vid_1", item_id, 1, "ast_v", "v" * 64, 5.0, "[1]", 1.0, 1.0),
    )
    store.execute(
        "INSERT INTO shot_reviews (id,item_id,shot_id,shot_index,video_hash,"
        "video_version,reviewer,defect_codes_json,score,verdict,stale,created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "rv_old", item_id, "sht_x", 1, "v" * 64, 1, "muse-03",
            "[]", 100.0, "pass", 0, 1.0,
        ),
    )

    todos.delete_video(item_id, 1)

    shot = store.query_one(
        "SELECT * FROM shots WHERE item_id=? AND index_num=1", (item_id,))
    assert shot["video_hash"] is None
    assert shot["video_asset_id"] is None
    assert shot["board_status"] is None
    assert shot["agent_checked"] == 0
    assert shot["uploaded_by"] is None
    assert shot["declared_generator"] is None
    assert shot["review_claimed_by"] is None
    assert shot["review_claim_lease_until"] is None
    review = store.query_one("SELECT stale FROM shot_reviews WHERE id='rv_old'")
    assert review["stale"] == 1
    assert todos.get_shot_checklist(item_id)["missing_shot_indexes"] == [1]


def test_repair_orphans_dry_run_then_reset(tmp_path):
    store, _items, todos = _env(tmp_path)
    item_id = _item(store)
    _shot(
        store, item_id, index_num=1,
        video_hash="v" * 64, video_asset_id="ast_v",
        board_status="generated", agent_checked=1,
    )
    _shot(
        store, item_id, index_num=2,
        keyframe_status="approved", keyframe_asset_id="ast_kf",
        keyframe_hash="k" * 64, keyframe_round=1,
    )

    dry = todos.repair_orphan_board_state(item_id, dry_run=True)
    assert dry["reset_videos"] == 0
    assert dry["reset_keyframes"] == 0
    assert [o["index"] for o in dry["video_orphans"]] == [1]
    assert [o["index"] for o in dry["keyframe_orphans"]] == [2]
    assert store.query_one(
        "SELECT video_hash FROM shots WHERE item_id=? AND index_num=1",
        (item_id,))["video_hash"] == "v" * 64

    done = todos.repair_orphan_board_state(item_id, dry_run=False)
    assert done["reset_videos"] == 1
    assert done["reset_keyframes"] == 1
    s1 = store.query_one(
        "SELECT * FROM shots WHERE item_id=? AND index_num=1", (item_id,))
    s2 = store.query_one(
        "SELECT * FROM shots WHERE item_id=? AND index_num=2", (item_id,))
    assert s1["video_hash"] is None
    assert s1["board_status"] is None
    assert s2["keyframe_status"] is None
    assert s2["keyframe_asset_id"] is None


def test_deleting_the_keyframe_voids_its_blind_gate_task(tmp_path):
    """Xoá keyframe thì task chấm mù của nó phải chết theo.

    Su co 2026-12-06: shot 1 được nộp keyframe, cổng mù tự mở task, rồi keyframe
    bị xoá vì vẽ sai. Task vẫn `status='open'`, nên `work/next` phát nó cho từng
    muse — và vì việc chấm được ưu tiên trước việc gen, cả dàn đứng im chấm một
    tấm ảnh không còn trên đĩa.
    """
    from backend.app import service_blind_gate as bg
    from backend.app.config import STYLE_LOCK

    store, _items, todos = _env(tmp_path)
    item_id = _item(store)
    _shot(
        store, item_id,
        keyframe_asset_id="ast_kf",
        keyframe_hash="k" * 64,
        # Cổng mù từ chối mở task cho shot có lệnh gen hỏng — dựng lệnh hợp lệ.
        visual_prompt=f"{STYLE_LOCK['style_block']} Medium shot of a round hatch.",
    )
    store.execute(
        "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,"
        "image_asset_id,sha256,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        ("img_kf", item_id, "keyframe", 1, 1, "ast_kf", "k" * 64, 1.0, 1.0),
    )
    task = bg.create_task(store, {
        "item_id": item_id,
        "artifact_kind": "keyframe",
        "artifact_seq": 1,
        "generator": "muse-01",
        "narration": "Get in the lifeboat.",
        "must_show": ["a round hatch"],
    }, "owner")
    assert bg.next_task(store, "muse-02")["task"]["task_id"] == task["task_id"]

    todos.delete_image(item_id, 1, kind="keyframe")

    assert bg.next_task(store, "muse-02")["task"] is None
    row = store.query_one(
        "SELECT status FROM blind_gate_tasks WHERE task_id=?", (task["task_id"],))
    assert row["status"] == "void"
