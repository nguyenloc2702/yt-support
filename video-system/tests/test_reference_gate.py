"""Keyframe phải khai reference thật nếu shot đã có ảnh reference."""
from __future__ import annotations

import io

from PIL import Image


def _png(color=(30, 60, 90)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 36), color).save(buf, format="PNG")
    return buf.getvalue()


def test_keyframe_requires_reference_ids_when_reference_exists(
        client, ingest, make_item_fn):
    item_id = make_item_fn("reference-gate")
    ref = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("ref.png", _png((10, 20, 30)), "image/png")},
        data={"kind": "reference", "shot_index": "1", "seq_num": "101"},
    )
    assert ref.status_code == 201, ref.text

    missing = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", _png(), "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1"},
    )
    assert missing.status_code == 422, missing.text
    assert missing.json()["code"] == "reference_required"

    ok = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", _png(), "image/png")},
        data={
            "kind": "keyframe", "shot_index": "1", "seq_num": "1",
            "reference_ids": "101",
        },
    )
    assert ok.status_code == 201, ok.text


def test_keyframe_without_reference_is_unaffected(client, ingest, make_item_fn):
    item_id = make_item_fn("no-reference")
    r = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", _png(), "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1"},
    )
    assert r.status_code == 201, r.text
