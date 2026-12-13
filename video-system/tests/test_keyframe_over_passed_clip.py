"""Keyframe mới không được âm thầm xoá một clip đã ĐẠT.

Bug 2026-12-13 (shot 5, ISS v7): clip được muse-03 pass lúc 00:54, tới 01:17
một keyframe mới vào. `submit_image` chạy cascade vô điều kiện: xoá clip,
`video_hash=NULL`, keyframe về `pending_review`. Không cảnh báo, không event —
người vừa chấm pass không biết bài của mình đã bị bỏ. Shot 5 bị vậy 6 lần
(`video_version=6`) và không bao giờ xong.

Cascade vẫn đúng về logic (clip vẽ từ ảnh neo cũ thì mất căn cứ), nên cách sửa
là chặn ở cửa: muốn ghi đè phải gửi `force=true`, và lần ghi đè phải để lại
event.

Kèm theo: luật chống nộp lại ảnh trùng sha256 trước đây chỉ chạy ở lần upload
ĐẦU (khi chưa có row `todo_images`). Shot đã có keyframe thì nộp lại y nguyên
bytes cũ vẫn được nhận — tức upload lại một tấm ảnh y hệt vẫn phá được clip.
"""
from __future__ import annotations

import io

from PIL import Image


def _png_bytes(width: int = 640, height: int = 360, colour=(10, 30, 60)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), colour).save(buf, format="PNG")
    return buf.getvalue()


def _job(client, ingest, make_item_fn, import_payload_factory, wav_file) -> str:
    item_id = make_item_fn("keyframe-guard")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    r = client.post(
        f"/api/v1/items/{item_id}/shots/import", headers=ingest, json=payload)
    assert r.status_code == 201, r.text
    return item_id


def _upload(client, ingest, item_id: str, data: bytes, **extra):
    form = {"kind": "keyframe", "shot_index": "1", "seq_num": "1"}
    form.update({k: str(v).lower() if isinstance(v, bool) else str(v)
                 for k, v in extra.items()})
    return client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", data, "image/png")},
        data=form,
    )


def test_keyframe_blocked_when_shot_already_has_passed_clip(
    client, ingest, make_item_fn, import_payload_factory, wav_file, store_fixture
):
    item_id = _job(client, ingest, make_item_fn, import_payload_factory, wav_file)
    assert _upload(client, ingest, item_id, _png_bytes()).status_code == 201

    # Clip đã đạt ⇒ shot mang video_hash.
    store_fixture.execute(
        "UPDATE shots SET video_hash='deadbeef', board_status='green' "
        "WHERE item_id=? AND index_num=1", (item_id,))

    r = _upload(client, ingest, item_id, _png_bytes(colour=(200, 10, 10)))
    assert r.status_code == 422, r.text
    body = r.text.lower()
    assert "clip" in body and "đạt" in body
    assert "force" in body

    # Ảnh cũ phải còn nguyên — bị chặn trước khi ghi đĩa.
    row = store_fixture.query_one(
        "SELECT image_asset_id, sha256 FROM todo_images "
        "WHERE item_id=? AND kind='keyframe' AND seq_num=1", (item_id,))
    assert row and row["sha256"]
    assert store_fixture.query_one(
        "SELECT video_hash FROM shots WHERE item_id=? AND index_num=1",
        (item_id,))["video_hash"] == "deadbeef"


def test_force_overwrites_and_records_killed_clip(
    client, ingest, make_item_fn, import_payload_factory, wav_file, store_fixture
):
    item_id = _job(client, ingest, make_item_fn, import_payload_factory, wav_file)
    assert _upload(client, ingest, item_id, _png_bytes()).status_code == 201

    # Clip phủ đúng shot 1 + shot mang video_hash.
    store_fixture.execute(
        "INSERT INTO todo_videos (id,item_id,seq_num,video_asset_id,filename,"
        "covered_shot_indexes,duration_sec,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        ("tvid_guard", item_id, 1, "ast_x", "seq_0001.mp4", "[1]", 8.0, 1.0, 1.0))
    store_fixture.execute(
        "UPDATE shots SET video_hash='deadbeef', board_status='green' "
        "WHERE item_id=? AND index_num=1", (item_id,))

    r = _upload(client, ingest, item_id, _png_bytes(colour=(0, 120, 200)),
                force=True)
    assert r.status_code == 201, r.text

    shot = store_fixture.query_one(
        "SELECT video_hash, keyframe_status FROM shots "
        "WHERE item_id=? AND index_num=1", (item_id,))
    assert shot["video_hash"] is None
    assert shot["keyframe_status"] == "pending_review"
    assert store_fixture.query_one(
        "SELECT COUNT(*) c FROM todo_videos WHERE item_id=?", (item_id,))["c"] == 0

    ev = store_fixture.query_one(
        "SELECT payload_json FROM events WHERE item_id=? AND type=?",
        (item_id, "shot.clip_killed_by_keyframe"))
    assert ev is not None
    assert "deadbeef" in (ev["payload_json"] or "")


def test_identical_bytes_are_idempotent_and_do_not_kill_the_clip(
    client, ingest, make_item_fn, import_payload_factory, wav_file, store_fixture
):
    """Nộp lại Y NGUYÊN ảnh đang dùng: không đổi gì, nên không được phá gì.

    Bản đầu của luật này TỪ CHỐI mọi ảnh trùng sha, kể cả ảnh đang dùng — muse
    retry sau lỗi mạng bị 422 oan, và task chấm đang mở không được tái dùng.
    Đúng phải là: trùng ảnh ĐANG DÙNG ⇒ idempotent; trùng bản CŨ đã bỏ ⇒ từ chối.
    """
    item_id = _job(client, ingest, make_item_fn, import_payload_factory, wav_file)
    same = _png_bytes()
    assert _upload(client, ingest, item_id, same).status_code == 201

    before = store_fixture.query_one(
        "SELECT sha256 FROM todo_images WHERE item_id=? AND kind='keyframe' "
        "AND seq_num=1", (item_id,))["sha256"]
    # Giả lập shot đã có clip đạt: nộp lại y nguyên KHÔNG được xoá nó.
    store_fixture.execute(
        "UPDATE shots SET video_hash='keepme', board_status='green' "
        "WHERE item_id=? AND index_num=1", (item_id,))
    tasks_before = store_fixture.query(
        "SELECT task_id FROM blind_gate_tasks WHERE item_id=? "
        "AND artifact_kind='keyframe'", (item_id,))

    r = _upload(client, ingest, item_id, same)
    assert r.status_code == 201, r.text

    after = store_fixture.query_one(
        "SELECT sha256 FROM todo_images WHERE item_id=? AND kind='keyframe' "
        "AND seq_num=1", (item_id,))["sha256"]
    assert after == before
    shot = store_fixture.query_one(
        "SELECT video_hash, board_status FROM shots WHERE item_id=? AND index_num=1",
        (item_id,))
    assert shot["video_hash"] == "keepme", "ảnh không đổi thì clip không được mất"
    tasks_after = store_fixture.query(
        "SELECT task_id FROM blind_gate_tasks WHERE item_id=? "
        "AND artifact_kind='keyframe'", (item_id,))
    assert len(tasks_after) == len(tasks_before), "không được mở thêm vòng chấm"


def test_new_keyframe_still_allowed_when_no_clip(
    client, ingest, make_item_fn, import_payload_factory, wav_file
):
    """Không có clip đạt thì upload keyframe mới vẫn bình thường."""
    item_id = _job(client, ingest, make_item_fn, import_payload_factory, wav_file)
    assert _upload(client, ingest, item_id, _png_bytes()).status_code == 201
    r = _upload(client, ingest, item_id, _png_bytes(colour=(5, 200, 5)))
    assert r.status_code == 201, r.text
