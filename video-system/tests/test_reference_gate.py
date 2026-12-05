"""Keyframe phải khai reference thật nếu shot đã có ảnh reference."""
from __future__ import annotations

import io

import shutil
import subprocess

import pytest
from PIL import Image


def _mp4(tmp_path, name="clip.mp4") -> bytes:
    """Clip thật, 0.4s — upload video phải probe được file, byte rác thì không."""
    if not shutil.which("ffmpeg"):
        pytest.skip("cần ffmpeg để tạo clip thật")
    out = tmp_path / name
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
         "-i", "color=c=black:s=64x36:d=0.4:r=12", "-pix_fmt", "yuv420p",
         str(out)],
        check=True,
    )
    return out.read_bytes()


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


def test_shot_payload_hands_references_to_the_muse(
        client, ingest, make_item_fn, import_payload_factory, wav_file):
    """Muse phải thấy ảnh thật NGAY khi nhận việc, không phải sau khi bị 422."""
    item_id = make_item_fn("ref-in-shot-payload")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    imp = client.post(f"/api/v1/items/{item_id}/shots/import", headers=ingest, json=payload)
    assert imp.status_code == 201, imp.text

    client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("dragon_crew_view.png", _png((10, 20, 30)), "image/png")},
        data={
            "kind": "reference", "shot_index": "1", "seq_num": "101",
            "license": "public-domain", "author": "NASA",
        },
    )
    res = client.get(f"/api/v1/todos/{item_id}/shots/next", headers=ingest)
    assert res.status_code == 200, res.text
    shot = res.json()["shot"]
    assert shot is not None
    assert shot["reference_required"] is True
    refs = shot["references"]
    assert len(refs) == 1
    assert refs[0]["seq_num"] == 101
    assert refs[0]["label"] == "dragon crew view"
    assert refs[0]["url"] == f"/api/v1/todos/{item_id}/images/101/file?kind=reference"
    assert refs[0]["author"] == "NASA"


def test_reupload_with_new_extension_replaces_old_file(client, ingest, make_item_fn):
    """Su co 2026-12-05: up lai .webp nhung .png cu van thang -> doc ra anh cu."""
    item_id = make_item_fn("ext-shadow")
    first = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", _png((200, 0, 0)), "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1"},
    )
    assert first.status_code == 201, first.text

    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 36), (0, 0, 200)).save(buf, format="WEBP")
    second = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.webp", buf.getvalue(), "image/webp")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1"},
    )
    assert second.status_code == 201, second.text

    served = client.get(f"/api/v1/todos/{item_id}/images/1/file?kind=keyframe", headers=ingest)
    assert served.status_code == 200, served.text
    got = Image.open(io.BytesIO(served.content)).convert("RGB")
    r, g, b = got.getpixel((10, 10))
    assert b > r, f"van tra anh cu (r={r}, b={b})"


def test_reupload_with_new_extension_replaces_old_file(client, ingest, make_item_fn):
    """Su co 2026-12-05: up lai .webp nhung .png cu van thang -> doc ra anh cu."""
    item_id = make_item_fn("ext-shadow")
    first = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", _png((200, 0, 0)), "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1"},
    )
    assert first.status_code == 201, first.text

    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 36), (0, 0, 200)).save(buf, format="WEBP")
    second = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.webp", buf.getvalue(), "image/webp")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1"},
    )
    assert second.status_code == 201, second.text

    served = client.get(f"/api/v1/todos/{item_id}/images/1/file?kind=keyframe", headers=ingest)
    assert served.status_code == 200, served.text
    got = Image.open(io.BytesIO(served.content)).convert("RGB")
    r, g, b = got.getpixel((10, 10))
    assert b > r, f"van tra anh cu (r={r}, b={b})"


def test_reuploading_discarded_keyframe_is_rejected(client, ingest, make_item_fn):
    """Su co 2026-12-05: xoa keyframe sai, muse nop lai y nguyen bytes cu."""
    item_id = make_item_fn("stale-reupload")
    png = _png((120, 30, 30))
    first = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", png, "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1"},
    )
    assert first.status_code == 201, first.text

    gone = client.delete(
        f"/api/v1/todos/{item_id}/images/1?kind=keyframe", headers=ingest)
    assert gone.status_code == 200, gone.text

    again = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", png, "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1"},
    )
    assert again.status_code == 422, again.text
    assert "sha256" in again.json()["detail"]

    fresh = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", _png((30, 120, 30)), "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1"},
    )
    assert fresh.status_code == 201, fresh.text


def test_clip_on_rejected_keyframe_is_blocked(client, ingest, make_item_fn,
                                              import_payload_factory, wav_file):
    """Gate bỏ keyframe mà vẫn up clip được thì tiền gen đổ xuống cống."""
    item_id = make_item_fn("clip-after-reject")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201

    import sqlite3  # noqa: F401  (store is the app's; patch via API below)
    from backend.app.main import store as app_store
    app_store.execute("UPDATE shots SET keyframe_status='rejected' WHERE item_id=?", (item_id,))

    res = client.post(
        f"/api/v1/todos/{item_id}/videos",
        headers=ingest,
        files={"file": ("c.mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 400, "video/mp4")},
        data={"covered_shot_indexes": "[1]"},
    )
    assert res.status_code == 409, res.text
    assert res.json()["code"] == "keyframe_rejected"


def test_executed_prompt_becomes_the_recorded_command(client, ingest, make_item_fn,
                                                     import_payload_factory, wav_file):
    """Su co 2026-12-05: visual_prompt ghi 'nose cone', muse phai tu viet lai
    thanh 'truncated cone'. Ban ghi van giu cau sai -> lan sau ve sai lai."""
    item_id = make_item_fn("prompt-converge")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201

    from backend.app.config import STYLE_LOCK
    block = str(STYLE_LOCK.get("style_block") or "").strip()
    better = (f"{block} A blunt truncated cone with a flat docking hatch on top "
              "and small round side windows low on the body, NOT a pointed nose cone.")

    res = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", _png((40, 80, 120)), "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1",
              "prompt_used": better},
    )
    assert res.status_code == 201, res.text
    assert res.json().get("prompt_adopted", {}).get("adopted") is True

    from backend.app.main import store as app_store
    row = app_store.query_one(
        "SELECT visual_prompt FROM shots WHERE item_id=? AND index_num=1", (item_id,))
    assert "truncated cone" in row["visual_prompt"]
    assert "pointed nose cone" not in row["visual_prompt"].replace("NOT a pointed nose cone", "")


def test_prompt_without_style_block_does_not_overwrite_command(client, ingest,
                                                              make_item_fn,
                                                              import_payload_factory,
                                                              wav_file):
    item_id = make_item_fn("prompt-no-overwrite")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201

    from backend.app.main import store as app_store
    before = app_store.query_one(
        "SELECT visual_prompt FROM shots WHERE item_id=? AND index_num=1",
        (item_id,))["visual_prompt"]

    client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", _png((9, 9, 9)), "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1",
              "prompt_used": "a random unrelated photo of a cat sitting on a mat"},
    )
    after = app_store.query_one(
        "SELECT visual_prompt FROM shots WHERE item_id=? AND index_num=1",
        (item_id,))["visual_prompt"]
    assert after == before


def test_clip_without_keyframe_on_a_real_object_is_blocked(
        client, ingest, make_item_fn, import_payload_factory, wav_file):
    """Vật có thật mà không có keyframe: clip sinh từ trí nhớ, không từ ảnh thật.

    Su co 2026-12-05: keyframe shot 1/2 bị xoá nhưng clip vẫn nằm trên board và
    board vẫn báo xanh. Clip không có keyframe đứng sau thì không có gì để đối
    chiếu — và cũng không ai biết phải vẽ lại cái gì.
    """
    item_id = make_item_fn("clip-without-keyframe")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201

    ref = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("ref.png", _png((10, 20, 30)), "image/png")},
        data={"kind": "reference", "shot_index": "1", "seq_num": "101"},
    )
    assert ref.status_code == 201, ref.text

    res = client.post(
        f"/api/v1/todos/{item_id}/videos",
        headers=ingest,
        files={"file": ("c.mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 400, "video/mp4")},
        data={"covered_shot_indexes": "[1]"},
    )
    assert res.status_code == 409, res.text
    assert res.json()["code"] == "keyframe_required"


def test_new_keyframe_drops_the_clip_drawn_from_the_old_one(
        client, ingest, make_item_fn, import_payload_factory, wav_file, tmp_path):
    """Keyframe mới ⇒ clip cũ mất giá trị: nó được vẽ từ ảnh trước.

    Su co 2026-12-05: clip shot 1/2 sống sót sau khi keyframe bị xoá, board vẫn
    báo xanh bằng một clip không còn khớp ảnh neo.
    """
    item_id = make_item_fn("new-keyframe-drops-clip")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201

    kf = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", _png(), "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1"},
    )
    assert kf.status_code == 201, kf.text

    clip = client.post(
        f"/api/v1/todos/{item_id}/videos",
        headers=ingest,
        files={"file": ("c.mp4", _mp4(tmp_path), "video/mp4")},
        data={"covered_shot_indexes": "[1]"},
    )
    assert clip.status_code == 201, clip.text

    # Vẽ lại keyframe cho shot 1 → clip cũ phải biến mất.
    again = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf2.png", _png((90, 20, 20)), "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "2"},
    )
    assert again.status_code == 201, again.text

    summary = client.get(f"/api/v1/todos/{item_id}/board/summary",
                         headers=ingest).json()
    assert summary["green"] == 0, summary
    # Không còn clip nào phủ shot 1.
    from backend.app.main import store as app_store
    left = app_store.query(
        "SELECT covered_shot_indexes FROM todo_videos WHERE item_id=?", (item_id,))
    assert all("[1]" not in str(r["covered_shot_indexes"]) for r in left), left


def test_new_keyframe_drops_the_clip_drawn_from_the_old_one(
        client, ingest, make_item_fn, import_payload_factory, wav_file, tmp_path):
    """Keyframe mới ⇒ clip cũ mất giá trị: nó được vẽ từ ảnh trước.

    Su co 2026-12-05: clip shot 1/2 sống sót sau khi keyframe bị xoá, board vẫn
    báo xanh bằng một clip không còn khớp ảnh neo.
    """
    item_id = make_item_fn("new-keyframe-drops-clip")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201

    kf = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", _png(), "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1"},
    )
    assert kf.status_code == 201, kf.text

    clip = client.post(
        f"/api/v1/todos/{item_id}/videos",
        headers=ingest,
        files={"file": ("c.mp4", _mp4(tmp_path), "video/mp4")},
        data={"covered_shot_indexes": "[1]"},
    )
    assert clip.status_code == 201, clip.text

    # Vẽ lại keyframe cho shot 1 → clip cũ phải biến mất.
    again = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf2.png", _png((90, 20, 20)), "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "2"},
    )
    assert again.status_code == 201, again.text

    summary = client.get(f"/api/v1/todos/{item_id}/board/summary",
                         headers=ingest).json()
    assert summary["green"] == 0, summary
    # Không còn clip nào phủ shot 1.
    from backend.app.main import store as app_store
    left = app_store.query(
        "SELECT covered_shot_indexes FROM todo_videos WHERE item_id=?", (item_id,))
    assert all("[1]" not in str(r["covered_shot_indexes"]) for r in left), left


def test_deleting_the_keyframe_drops_the_clip_that_depended_on_it(
        client, ingest, make_item_fn, import_payload_factory, wav_file, tmp_path):
    """Xoá keyframe ⇒ clip hết căn cứ. Trước đây clip sống sót, board báo xanh."""
    item_id = make_item_fn("delete-keyframe-drops-clip")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201

    assert client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", _png(), "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1"},
    ).status_code == 201
    assert client.post(
        f"/api/v1/todos/{item_id}/videos",
        headers=ingest,
        files={"file": ("c.mp4", _mp4(tmp_path), "video/mp4")},
        data={"covered_shot_indexes": "[1]"},
    ).status_code == 201

    res = client.delete(f"/api/v1/todos/{item_id}/images/1?kind=keyframe", headers=ingest)
    assert res.status_code == 200, res.text

    from backend.app.main import store as app_store
    left = app_store.query("SELECT seq_num FROM todo_videos WHERE item_id=?", (item_id,))
    assert left == [], left


def test_keyframe_drawn_from_a_shortened_prompt_is_refused(
        client, ingest, make_item_fn, import_payload_factory, wav_file):
    """Ảnh vẽ bằng bản rút gọn thì không được chấm bằng lệnh đầy đủ.

    Su co 2026-12-05 lần hai: muse-08 nộp `prompt_used` 692 ký tự trong khi lệnh
    của bản ghi 1.059 ký tự. `adoptable` từ chối ghi đè (đúng), nhưng ảnh vẫn
    được nhận — rồi bị chấm bằng thang 8 mệnh đề mà bản rút gọn không hề nêu.
    """
    from backend.app.main import store as app_store
    item_id = make_item_fn("short-prompt-keyframe")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201

    full = ("Stylized 3D animated film still, feature-quality render, soft rounded "
            "forms, matte surfaces, subsurface skin shading, volumetric lighting, "
            "shallow depth of field, cinematic wide 16:9, rich cinematic colour "
            "grade, NOT photorealistic, NOT live action, NOT 2D illustration, NOT "
            "anime, NOT stick figure, no text, no letters, no numbers, no watermark. "
            "A capsule with a blunt truncated cone body and a flat circular docking "
            "hatch on top, small round portholes low on the side. Match the reference "
            "exactly.")
    app_store.execute("UPDATE shots SET visual_prompt=? WHERE item_id=?",
                      (full, item_id))
    assert client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("ref.png", _png(), "image/png")},
        data={"kind": "reference", "shot_index": "1", "seq_num": "101",
              "note": "blunt truncated cone body; flat circular docking hatch on top; "
                      "small round portholes low on the side"},
    ).status_code == 201

    # Bản rút gọn: thiếu hẳn phần lớn lệnh.
    short = "Stylized 3D animated film still, a white capsule in orbit, cinematic."
    bad = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", _png(), "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1",
              "reference_ids": "101", "prompt_used": short},
    )
    assert bad.status_code == 422, bad.text
    assert bad.json()["code"] == "prompt_not_contract"

    # Đúng lệnh thì nhận.
    good = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf2.png", _png(), "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1",
              "reference_ids": "101", "prompt_used": full},
    )
    assert good.status_code == 201, good.text


def test_adopted_prompt_does_not_immediately_mark_its_own_keyframe_stale(
        client, ingest, make_item_fn, import_payload_factory, wav_file):
    """Upload ghi hash lệnh CŨ, rồi adopt đổi lệnh → keyframe tự thành stale.

    Ảnh vừa vẽ bằng đúng prompt đó, nên hash phải là hash của lệnh MỚI.
    """
    from backend.app.main import store as app_store
    item_id = make_item_fn("adopt-not-stale")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201

    base = ("Stylized 3D animated film still, feature-quality render, soft rounded "
            "forms, matte surfaces, subsurface skin shading, volumetric lighting, "
            "shallow depth of field, cinematic wide 16:9, rich cinematic colour "
            "grade, NOT photorealistic, NOT live action, NOT 2D illustration, NOT "
            "anime, NOT stick figure, no text, no letters, no numbers, no watermark. "
            "A capsule with a blunt truncated cone body and a flat circular docking "
            "hatch on top, small round portholes low on the side. Match the reference "
            "exactly.")
    app_store.execute("UPDATE shots SET visual_prompt=? WHERE item_id=?", (base, item_id))
    assert client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("ref.png", _png(), "image/png")},
        data={"kind": "reference", "shot_index": "1", "seq_num": "101",
              "note": "blunt truncated cone body; flat circular docking hatch on top; "
                      "small round portholes low on the side"},
    ).status_code == 201

    longer = base + " Cold steel key light from the left, Earth limb far below."
    res = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", _png(), "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1",
              "reference_ids": "101", "prompt_used": longer},
    )
    assert res.status_code == 201, res.text
    assert res.json().get("prompt_adopted", {}).get("adopted") is True, res.json()

    row = app_store.query_one(
        "SELECT visual_prompt, keyframe_command_hash FROM shots WHERE item_id=?", (item_id,))
    from backend.app import service_contract as ct
    assert row["keyframe_command_hash"] == ct.command_hash(row["visual_prompt"])
    assert ct.keyframe_is_stale(app_store, item_id, 1) is False


def test_uploading_a_keyframe_creates_the_blind_gate_task_automatically(
        client, ingest, make_item_fn, import_payload_factory, wav_file):
    """Cổng 95 không được là thủ tục tuỳ chọn.

    Trước đây task chấm chỉ có khi owner nhớ tạo — keyframe được 2 phiếu duyệt,
    sinh clip, ráp video, mà chưa từng qua thang 100.
    """
    from backend.app.main import store as app_store
    item_id = make_item_fn("auto-gate")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201

    prompt = ("Stylized 3D animated film still, feature-quality render, soft rounded "
              "forms, matte surfaces, subsurface skin shading, volumetric lighting, "
              "shallow depth of field, cinematic wide 16:9, rich cinematic colour "
              "grade, NOT photorealistic, NOT live action, NOT 2D illustration, NOT "
              "anime, NOT stick figure, no text, no letters, no numbers, no watermark. "
              "A capsule with a blunt truncated cone body and a flat circular docking "
              "hatch on top, small round portholes low on the side. Match the reference "
              "exactly.")
    app_store.execute("UPDATE shots SET visual_prompt=? WHERE item_id=?", (prompt, item_id))
    assert client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("ref.png", _png(), "image/png")},
        data={"kind": "reference", "shot_index": "1", "seq_num": "101",
              "note": "blunt truncated cone body; flat circular docking hatch on top; "
                      "small round portholes low on the side"},
    ).status_code == 201

    res = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("kf.png", _png(), "image/png")},
        data={"kind": "keyframe", "shot_index": "1", "seq_num": "1",
              "reference_ids": "101", "prompt_used": prompt},
    )
    assert res.status_code == 201, res.text
    gate = res.json().get("blind_gate")
    assert gate and gate["threshold"] == 95, res.json()
    assert gate["must_show"] >= 1
    assert gate["reference_ids"] == [101]
