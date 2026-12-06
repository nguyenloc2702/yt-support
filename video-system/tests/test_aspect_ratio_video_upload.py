"""Cổng 16:9 cho clip nộp qua POST /api/v1/todos/{item_id}/videos.

Dùng FakeProbe (`adapters`) để điều khiển width/height mà không cần ffmpeg —
nội dung file không quan trọng, thứ được kiểm là hình học do probe trả về.
"""
from __future__ import annotations

import io

from PIL import Image


def _png_bytes(width: int = 640, height: int = 360) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (10, 30, 60)).save(buf, format="PNG")
    return buf.getvalue()


def _job_with_approved_keyframe(client, ingest, make_item_fn,
                                import_payload_factory, wav_file):
    item_id = make_item_fn("aspect-video")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201
    r = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", _png_bytes(), "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1"},
    )
    assert r.status_code == 201, r.text
    r = client.post(
        f"/api/v1/todos/{item_id}/shots/1/keyframe-reviews",
        headers={"Authorization": "Bearer test-reviewer"},
        json={"verdict": "approve"},
    )
    assert r.status_code == 200, r.text
    return item_id


def _upload_video(client, ingest, item_id, data: bytes, seq: int = 1,
                  shot: int = 1):
    return client.post(
        f"/api/v1/todos/{item_id}/videos",
        headers=ingest,
        files={"file": ("clip.mp4", data, "video/mp4")},
        data={"shot_index": str(shot), "seq_num": str(seq),
              "covered_shot_indexes": str(shot)},
    )


def _probe(width: int, height: int) -> dict:
    return {"width": width, "height": height, "fps": 24.0, "codec": "h264",
            "pix_fmt": "yuv420p", "duration": 8.0, "has_audio": True}


def test_video_16x9_is_accepted(client, ingest, adapters, make_item_fn,
                                import_payload_factory, wav_file):
    item_id = _job_with_approved_keyframe(
        client, ingest, make_item_fn, import_payload_factory, wav_file)
    adapters["probe"].video = _probe(1280, 720)
    r = _upload_video(client, ingest, item_id, b"CLIP_16x9" * 100)
    assert r.status_code == 201, r.text
    video = r.json()["video"]
    assert (video["width"], video["height"]) == (1280, 720)


def test_video_3x2_is_rejected_and_old_clip_survives(
        client, ingest, adapters, make_item_fn, import_payload_factory,
        wav_file):
    """Upload 3:2 đè cùng seq_num → 422, clip 16:9 cũ còn nguyên."""
    from backend.app.config import data_dir
    from backend.app.main import store as app_store

    item_id = _job_with_approved_keyframe(
        client, ingest, make_item_fn, import_payload_factory, wav_file)

    adapters["probe"].video = _probe(1280, 720)
    good = _upload_video(client, ingest, item_id, b"OLD_CLIP" * 100)
    assert good.status_code == 201, good.text
    old_sha = good.json()["video"]["sha256"]

    path = data_dir() / "objects" / item_id / "videos" / "seq_0001.mp4"
    assert path.exists()
    old_bytes = path.read_bytes()

    adapters["probe"].video = _probe(1920, 1280)
    bad = _upload_video(client, ingest, item_id, b"BAD_CLIP" * 100)
    assert bad.status_code == 422, bad.text
    assert "16:9" in bad.json()["detail"]

    row = app_store.query_one(
        "SELECT sha256 FROM todo_videos WHERE item_id=? AND seq_num=1",
        (item_id,))
    assert row["sha256"] == old_sha
    assert path.exists(), "clip 16:9 cũ bị xoá"
    assert path.read_bytes() == old_bytes
    # Không tạo asset video thứ hai cho upload sai.
    vid_assets = app_store.query_one(
        "SELECT COUNT(*) c FROM assets WHERE item_id=? AND kind='video'",
        (item_id,))["c"]
    assert vid_assets == 1
