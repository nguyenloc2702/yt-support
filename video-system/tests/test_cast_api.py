"""Cổng nhân vật ở tầng HTTP: chốt dàn, nộp ảnh, duyệt 2 phiếu."""
from __future__ import annotations

import pytest
from PIL import Image


@pytest.fixture()
def job(client, ingest, make_item_fn, import_payload_factory, wav_file):
    item_id = make_item_fn("cast-api")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201
    return item_id


def _sheet(client, item_id, name, tmp_path, headers, color=(40, 60, 90)):
    img = tmp_path / f"{name}.png"
    Image.new("RGB", (768, 1024), color).save(img)
    with open(img, "rb") as fh:
        return client.post(f"/api/v1/todos/{item_id}/characters/{name}/sheet",
                           headers=headers,
                           files={"file": (f"{name}.png", fh, "image/png")})


def test_cast_flow_end_to_end(client, admin, ingest, job, tmp_path):
    reviewer = {"Authorization": "Bearer test-reviewer"}

    r = client.put(f"/api/v1/todos/{job}/cast", headers=admin,
                   json={"characters": [
                       {"name": "Kỹ sư trưởng", "role": "main",
                        "brief": "45 tuổi, tóc bạc, sẹo trán trái"},
                   ]})
    assert r.status_code == 200, r.text

    assert client.post(f"/api/v1/todos/{job}/cast/lock",
                       headers=admin).status_code == 200

    # chưa có ảnh ⇒ chưa duyệt được
    r = client.post(f"/api/v1/todos/{job}/characters/Kỹ sư trưởng/reviews",
                    headers=ingest, json={"verdict": "approve"})
    assert r.status_code in {404, 409}, r.text

    up = _sheet(client, job, "Kỹ sư trưởng", tmp_path, ingest)
    assert up.status_code == 200, up.text
    assert up.json()["status"] == "pending_review"

    # người vẽ không được tự duyệt
    r = client.post(f"/api/v1/todos/{job}/characters/Kỹ sư trưởng/reviews",
                    headers=ingest, json={"verdict": "approve"})
    assert r.status_code == 403
    assert r.json()["code"] == "self_review"

    r = client.post(f"/api/v1/todos/{job}/characters/Kỹ sư trưởng/reviews",
                    headers=reviewer, json={"verdict": "approve"})
    assert r.status_code == 200, r.text
    s = client.get(f"/api/v1/todos/{job}/cast", headers=admin).json()
    ch = s["characters"][0]
    assert ch["sheet_status"] == "pending_review"
    assert ch["approvals"] == 1

    r = client.post(f"/api/v1/todos/{job}/characters/Kỹ sư trưởng/reviews",
                    headers={"Authorization": "Bearer test-admin"},
                    json={"verdict": "approve"})
    assert r.status_code == 200, r.text
    s = client.get(f"/api/v1/todos/{job}/cast", headers=admin).json()
    assert s["characters"][0]["sheet_status"] == "approved"
    assert s["all_approved"] is True


def test_lock_requires_main(client, admin, job):
    client.put(f"/api/v1/todos/{job}/cast", headers=admin,
               json={"characters": [{"name": "A", "role": "supporting"}]})
    r = client.post(f"/api/v1/todos/{job}/cast/lock", headers=admin)
    assert r.status_code == 422
    assert r.json()["code"] == "no_main_character"


def test_muse_may_propose_cast_but_not_lock(client, ingest, job):
    """Muse đề xuất dàn được; khoá dàn vẫn là quyết định của owner."""
    r = client.put(f"/api/v1/todos/{job}/cast", headers=ingest,
                   json={"characters": [{"name": "A", "role": "main",
                                         "brief": "do muse de xuat"}]})
    assert r.status_code == 200, r.text
    assert r.json()["locked"] is False

    assert client.post(f"/api/v1/todos/{job}/cast/lock",
                       headers=ingest).status_code == 403


def test_shot_declaring_character_waits_for_sheet(client, admin, ingest, job,
                                                  store_fixture, approve_keyframes):
    """Shot khai báo nhân vật chưa có ảnh duyệt ⇒ không được vào empty_ready."""
    import json as _json

    client.put(f"/api/v1/todos/{job}/cast", headers=admin,
               json={"characters": [{"name": "A", "role": "main"}]})
    client.post(f"/api/v1/todos/{job}/cast/lock", headers=admin)
    approve_keyframes(job)
    store_fixture.execute(
        "UPDATE shots SET character_ids=? WHERE item_id=?",
        (_json.dumps(["A"]), job))

    body = client.get(f"/api/v1/todos/{job}/shots/next", headers=admin).json()
    assert body["reason"] == "needs_character_sheet", body


def test_keyframe_must_declare_characters(client, admin, ingest, job, tmp_path,
                                          store_fixture):
    """Shot có nhân vật ⇒ keyframe không khai báo thì bị chặn."""
    import json as _json
    from PIL import Image

    store_fixture.execute("UPDATE shots SET character_ids=? WHERE item_id=?",
                          (_json.dumps(["A"]), job))
    img = tmp_path / "kf.png"
    Image.new("RGB", (1280, 720), (20, 30, 40)).save(img)
    with open(img, "rb") as fh:
        r = client.post(f"/api/v1/todos/{job}/images", headers=ingest,
                        files={"file": ("kf.png", fh, "image/png")},
                        data={"kind": "keyframe", "shot_index": "1"})
    assert r.status_code == 422
    assert r.json()["code"] == "character_declaration_mismatch"


def test_keyframe_blocked_when_character_not_approved(client, admin, ingest, job,
                                                      tmp_path, store_fixture):
    import json as _json
    from PIL import Image

    store_fixture.execute("UPDATE shots SET character_ids=? WHERE item_id=?",
                          (_json.dumps(["A"]), job))
    img = tmp_path / "kf2.png"
    Image.new("RGB", (1280, 720), (20, 30, 40)).save(img)
    with open(img, "rb") as fh:
        r = client.post(f"/api/v1/todos/{job}/images", headers=ingest,
                        files={"file": ("kf2.png", fh, "image/png")},
                        data={"kind": "keyframe", "shot_index": "1",
                              "character_ids": '["A"]'})
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "character_not_approved"


def test_keyframe_without_characters_is_unaffected(client, admin, ingest, job,
                                                   tmp_path):
    from PIL import Image

    img = tmp_path / "kf3.png"
    Image.new("RGB", (1280, 720), (20, 30, 40)).save(img)
    with open(img, "rb") as fh:
        r = client.post(f"/api/v1/todos/{job}/images", headers=ingest,
                        files={"file": ("kf3.png", fh, "image/png")},
                        data={"kind": "keyframe", "shot_index": "1"})
    assert r.status_code == 201, r.text


def test_keyframe_must_declare_characters(client, admin, ingest, job, tmp_path,
                                          store_fixture):
    """Shot có nhân vật ⇒ keyframe không khai báo thì bị chặn."""
    import json as _json
    from PIL import Image

    store_fixture.execute("UPDATE shots SET character_ids=? WHERE item_id=?",
                          (_json.dumps(["A"]), job))
    img = tmp_path / "kf.png"
    Image.new("RGB", (1280, 720), (20, 30, 40)).save(img)
    with open(img, "rb") as fh:
        r = client.post(f"/api/v1/todos/{job}/images", headers=ingest,
                        files={"file": ("kf.png", fh, "image/png")},
                        data={"kind": "keyframe", "shot_index": "1"})
    assert r.status_code == 422
    assert r.json()["code"] == "character_declaration_mismatch"


def test_keyframe_blocked_when_character_not_approved(client, admin, ingest, job,
                                                      tmp_path, store_fixture):
    import json as _json
    from PIL import Image

    store_fixture.execute("UPDATE shots SET character_ids=? WHERE item_id=?",
                          (_json.dumps(["A"]), job))
    img = tmp_path / "kf2.png"
    Image.new("RGB", (1280, 720), (20, 30, 40)).save(img)
    with open(img, "rb") as fh:
        r = client.post(f"/api/v1/todos/{job}/images", headers=ingest,
                        files={"file": ("kf2.png", fh, "image/png")},
                        data={"kind": "keyframe", "shot_index": "1",
                              "character_ids": '["A"]'})
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "character_not_approved"


def test_keyframe_without_characters_is_unaffected(client, admin, ingest, job,
                                                   tmp_path):
    from PIL import Image

    img = tmp_path / "kf3.png"
    Image.new("RGB", (1280, 720), (20, 30, 40)).save(img)
    with open(img, "rb") as fh:
        r = client.post(f"/api/v1/todos/{job}/images", headers=ingest,
                        files={"file": ("kf3.png", fh, "image/png")},
                        data={"kind": "keyframe", "shot_index": "1"})
    assert r.status_code == 201, r.text
