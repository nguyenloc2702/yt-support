"""Chuỗi đầy đủ: script → chốt dàn → ảnh nhân vật → keyframe → được phép gen.

Đây là test duy nhất chứng minh các cổng *nối đúng thứ tự*. Từng cổng đã có
test riêng; nếu chỉ có test riêng thì một cổng có thể đúng mà vẫn không chặn
được gì, vì thứ tự trong dispatch sai.
"""
from __future__ import annotations

from PIL import Image

REVIEWER = {"Authorization": "Bearer test-reviewer"}
ADMIN_REVIEWER = {"Authorization": "Bearer test-admin"}


def _png(path, size=(1280, 720), color=(30, 40, 60)):
    Image.new("RGB", size, color).save(path)
    return path


def test_full_gate_chain(client, admin, ingest, tmp_path, store_fixture):
    # 1. Job từ script, một shot có nhân vật "A".
    #    Chỉ một shot: job nhiều shot sẽ phát việc keyframe của shot không có
    #    nhân vật trước, và test sẽ đo nhầm thứ tự ưu tiên.
    r = client.post("/api/v1/todos/from-script", headers=ingest, json={
        "title": "Chuỗi cổng nhân vật",
        "shots": [
            {"index": 1, "narration": "The engineer looks at the reactor core.",
             "shot_type": "scene", "character_ids": ["A"]},

        ],
        "bgm_enabled": False,
        "collect_references": False,
    })
    assert r.status_code == 201, r.text
    item = r.json()["item_id"]

    # 2. Chưa chốt dàn ⇒ shot 1 vẫn đi tiếp như bình thường (cổng nhân vật
    #    chỉ áp khi dàn đã khoá; chưa khoá là việc của owner).
    body = client.get(f"/api/v1/todos/{item}/shots/next", headers=admin).json()
    assert body["reason"] == "needs_keyframe", body

    # 3. Chốt dàn.
    assert client.put(f"/api/v1/todos/{item}/cast", headers=admin, json={
        "characters": [{"name": "A", "role": "main",
                        "brief": "Kỹ sư trưởng 45 tuổi, tóc bạc, sẹo trán trái"}],
    }).status_code == 200
    assert client.post(f"/api/v1/todos/{item}/cast/lock",
                       headers=admin).status_code == 200

    # 4. Dàn khoá, chưa có ảnh ⇒ dispatch phải trả việc vẽ nhân vật.
    body = client.get(f"/api/v1/todos/{item}/shots/next", headers=admin).json()
    assert body["reason"] == "needs_character_sheet", body
    assert body["claim_lease_until"], "việc vẽ nhân vật phải được giữ chỗ"

    # 5. Nộp ảnh nhân vật → 2 phiếu.
    sheet_png = _png(tmp_path / "a.png", size=(768, 1024))
    with open(sheet_png, "rb") as fh:
        up = client.post(f"/api/v1/todos/{item}/characters/A/sheet", headers=ingest,
                         files={"file": ("a.png", fh, "image/png")})
    assert up.status_code == 200, up.text
    assert up.json()["status"] == "pending_review"

    # chưa đủ phiếu ⇒ vẫn là việc duyệt nhân vật
    body = client.get(f"/api/v1/todos/{item}/shots/next", headers=admin).json()
    assert body["reason"] == "character_review", body

    assert client.post(f"/api/v1/todos/{item}/characters/A/reviews",
                       headers=REVIEWER, json={"verdict": "approve"}).status_code == 200
    assert client.post(f"/api/v1/todos/{item}/characters/A/reviews",
                       headers=ADMIN_REVIEWER,
                       json={"verdict": "approve"}).status_code == 200

    # 6. Nhân vật xong ⇒ quay lại việc keyframe.
    body = client.get(f"/api/v1/todos/{item}/shots/next", headers=admin).json()
    assert body["reason"] == "needs_keyframe", body

    # 7. Keyframe của shot 1 phải khai báo nhân vật, thiếu thì bị chặn.
    kf = _png(tmp_path / "kf1.png")
    with open(kf, "rb") as fh:
        bad = client.post(f"/api/v1/todos/{item}/images", headers=ingest,
                          files={"file": ("kf1.png", fh, "image/png")},
                          data={"kind": "keyframe", "shot_index": "1"})
    assert bad.status_code == 422
    assert bad.json()["code"] == "character_declaration_mismatch"

    with open(kf, "rb") as fh:
        ok = client.post(f"/api/v1/todos/{item}/images", headers=ingest,
                         files={"file": ("kf1.png", fh, "image/png")},
                         data={"kind": "keyframe", "shot_index": "1",
                               "character_ids": '["A"]'})
    assert ok.status_code == 201, ok.text

    # 8. Keyframe phải được duyệt bởi người khác.
    rv = client.post(f"/api/v1/todos/{item}/shots/1/keyframe-reviews",
                     headers=REVIEWER, json={"verdict": "approve"})
    assert rv.status_code == 200, rv.text

    # 9. Giờ mới được phép gen.
    body = client.get(f"/api/v1/todos/{item}/shots/next", headers=admin).json()
    assert body["reason"] == "empty_ready", body
    assert body["claim_lease_until"]


def test_keyframe_invalidated_when_character_sheet_changes(client, admin, ingest,
                                                           tmp_path, store_fixture):
    """Đổi ảnh nhân vật ⇒ keyframe cũ tự mất hiệu lực, phải vẽ lại.

    Đây là mắt xích cuối của cơ chế chống trôi: nếu không có nó, duyệt lại ảnh
    nhân vật xong thì keyframe cũ (vẽ từ ảnh cũ) vẫn được đem đi gen.
    """
    import json as _json

    r = client.post("/api/v1/todos/from-script", headers=ingest, json={
        "title": "Đổi nhân vật",
        "shots": [{"index": 1, "narration": "The engineer waits.",
                   "shot_type": "scene", "character_ids": ["A"]}],
        "bgm_enabled": False, "collect_references": False})
    item = r.json()["item_id"]

    client.put(f"/api/v1/todos/{item}/cast", headers=admin, json={
        "characters": [{"name": "A", "role": "main", "brief": "tóc bạc"}]})
    client.post(f"/api/v1/todos/{item}/cast/lock", headers=admin)

    # ảnh nhân vật v1 + 2 duyệt
    sheet = _png(tmp_path / "a1.png", size=(768, 1024), color=(10, 10, 10))
    with open(sheet, "rb") as fh:
        client.post(f"/api/v1/todos/{item}/characters/A/sheet", headers=ingest,
                    files={"file": ("a1.png", fh, "image/png")})
    for hdr in (REVIEWER, ADMIN_REVIEWER):
        client.post(f"/api/v1/todos/{item}/characters/A/reviews", headers=hdr,
                    json={"verdict": "approve"})

    # keyframe + duyệt
    kf = _png(tmp_path / "kf.png")
    with open(kf, "rb") as fh:
        assert client.post(f"/api/v1/todos/{item}/images", headers=ingest,
                           files={"file": ("kf.png", fh, "image/png")},
                           data={"kind": "keyframe", "shot_index": "1",
                                 "character_ids": '["A"]'}).status_code == 201
    client.post(f"/api/v1/todos/{item}/shots/1/keyframe-reviews",
                headers=REVIEWER, json={"verdict": "approve"})

    body = client.get(f"/api/v1/todos/{item}/shots/next", headers=admin).json()
    assert body["reason"] == "empty_ready", body

    # hash đã được server gắn vào keyframe
    shot = store_fixture.query_one(
        "SELECT keyframe_character_hashes FROM shots WHERE item_id=?", (item,))
    assert shot["keyframe_character_hashes"], "server phải tự gắn hash nhân vật"

    # ảnh nhân vật v2 (khác nội dung ⇒ khác hash) + 2 duyệt
    sheet2 = _png(tmp_path / "a2.png", size=(768, 1024), color=(200, 10, 10))
    with open(sheet2, "rb") as fh:
        client.post(f"/api/v1/todos/{item}/characters/A/sheet", headers=ingest,
                    files={"file": ("a2.png", fh, "image/png")})
    for hdr in (REVIEWER, ADMIN_REVIEWER):
        client.post(f"/api/v1/todos/{item}/characters/A/reviews", headers=hdr,
                    json={"verdict": "approve"})

    # keyframe cũ phải hết hiệu lực ⇒ quay lại vẽ keyframe
    body = client.get(f"/api/v1/todos/{item}/shots/next", headers=admin).json()
    assert body["reason"] == "needs_keyframe", body
    assert _json.loads(shot["keyframe_character_hashes"])
