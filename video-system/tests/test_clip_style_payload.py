"""Payload mô tả shot phải mang style (và motion) — kể cả khi gen CLIP.

Keyframe được style-lock (visual_prompt bắt đầu bằng style_block), nhưng clip
lại do agent gen từ payload shot. Nếu payload thiếu `style_block`, clip trôi
sang phong cách của model — sự cố `itm_2cae6528d496` ra 4 style trong 1 video.
"""
from __future__ import annotations


def _one_shot_item(client, ingest):
    r = client.post("/api/v1/todos/from-script", headers=ingest, json={
        "title": "Style payload",
        "shots": [{"index": 1, "narration": "The engineer watches the reactor core.",
                   "shot_type": "scene"}],
        "bgm_enabled": False,
        "collect_references": False,
    })
    assert r.status_code == 201, r.text
    return r.json()["item_id"]


def test_shot_payload_carries_style_and_motion(client, ingest, admin, store_fixture):
    item = _one_shot_item(client, ingest)
    store_fixture.execute(
        "UPDATE shots SET motion_prompt=? WHERE item_id=? AND index_num=1",
        ("Camera pushes in slowly as the reactor core pulses with light.", item),
    )

    body = client.get(f"/api/v1/todos/{item}/shots/1", headers=admin).json()

    style = body.get("style_block") or ""
    assert style, f"payload shot thiếu style_block — clip sẽ trôi style: {sorted(body)}"
    assert "NOT 2D illustration" in style
    assert body.get("style_profile")
    assert body.get("motion_prompt") == (
        "Camera pushes in slowly as the reactor core pulses with light."
    )
