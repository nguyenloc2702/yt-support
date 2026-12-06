"""Cổng keyframe + tự ráp + giữ chỗ duyệt script — kiểm ở tầng HTTP (wiring)."""
from __future__ import annotations

import hashlib
import io

import pytest

from PIL import Image


@pytest.fixture()
def job_with_keyframe(client, ingest, admin, make_item_fn, import_payload_factory,
                      wav_file, tmp_path):
    """Job 1 shot + 1 ảnh keyframe đã upload (đang chờ duyệt)."""
    from PIL import Image

    item_id = make_item_fn("keyframe-api")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201

    img = tmp_path / "kf.png"
    Image.new("RGB", (640, 360), (10, 30, 60)).save(img)
    with open(img, "rb") as fh:
        r = client.post(f"/api/v1/todos/{item_id}/images", headers=ingest,
                        files={"file": ("kf.png", fh, "image/png")},
                        data={"kind": "keyframe", "shot_index": "1"})
    assert r.status_code == 201, r.text
    return item_id


def test_keyframe_upload_opens_review_round(client, ingest, job_with_keyframe):
    s = client.get(f"/api/v1/todos/{job_with_keyframe}/shots/1/keyframe",
                   headers=ingest).json()
    assert s["keyframe_status"] == "pending_review"
    assert s["approvals"] == 0


def test_keyframe_single_approve_closes_gate(client, ingest, job_with_keyframe):
    """Mặc định 1 phiếu: duyệt xong là ảnh chốt, muse được phép gen.

    Duyệt bằng identity KHÁC người vẽ — luật cấm tự duyệt ảnh mình vẽ.
    """
    reviewer = {"Authorization": "Bearer test-reviewer"}
    url = f"/api/v1/todos/{job_with_keyframe}/shots/1/keyframe-reviews"
    r = client.post(url, headers=reviewer, json={"verdict": "approve"})
    assert r.status_code == 200, r.text
    assert r.json()["shot"]["keyframe_status"] == "approved"
    assert r.json()["gate_closed"] is True

    s = client.get(f"/api/v1/todos/{job_with_keyframe}/shots/1/keyframe",
                   headers=reviewer).json()
    assert s["keyframe_status"] == "approved"
    assert s["approvals"] == 1


def test_keyframe_reject_requires_reason(client, ingest, job_with_keyframe):
    url = f"/api/v1/todos/{job_with_keyframe}/shots/1/keyframe-reviews"
    r = client.post(url, headers=ingest,
                    json={"verdict": "reject", "defect_code": "STYLE",
                          "reason": "ngan"})
    assert r.status_code == 422
    assert r.json()["code"] == "reject_detail_required"


def test_gen_not_dispatched_until_keyframe_approved(client, ingest, admin,
                                                    job_with_keyframe):
    """Chưa duyệt keyframe ⇒ muse nhận việc duyệt ảnh, KHÔNG nhận việc gen."""
    r = client.get(f"/api/v1/todos/{job_with_keyframe}/shots/next", headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["reason"] == "keyframe_review", body
    assert body["claim_lease_until"], "việc duyệt ảnh phải được giữ chỗ"


def test_needs_keyframe_when_missing(client, ingest, admin, make_item_fn,
                                     import_payload_factory, wav_file):
    item_id = make_item_fn("kf-missing")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201
    body = client.get(f"/api/v1/todos/{item_id}/shots/next", headers=admin).json()
    assert body["reason"] == "needs_keyframe", body


def test_empty_ready_wins_over_lower_index_needs_keyframe(
        client, ingest, store_fixture, make_item_fn, import_payload_factory,
        wav_file):
    """Shot đã có keyframe duyệt phải được phát TRƯỚC shot index nhỏ hơn.

    Ca thật (ISS v7): shot 3 `rejected` (needs_keyframe) đứng đầu job, nên
    `needs_keyframe` luôn thắng và 3 clip của shot 4/5/7 — keyframe đã duyệt
    xong — không bao giờ được gen. Artefact đã qua cổng không được xếp sau
    việc còn phải vẽ lại.
    """
    from backend.app import service_production_queue as q

    item_id = make_item_fn("bucket-order")
    payload = import_payload_factory(count=2, duration=16.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(16.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201

    # shot 1: chưa có keyframe ⇒ needs_keyframe (index nhỏ, đứng trước)
    # shot 2: keyframe đã duyệt ⇒ empty_ready (index lớn)
    store_fixture.execute(
        "UPDATE shots SET keyframe_status='approved' "
        "WHERE item_id=? AND index_num=2", (item_id,))
    q.set_enabled(store_fixture, item_id, True, "test", force=True)
    try:
        r = client.get("/api/v1/work/next", headers=ingest)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["reason"] == "empty_ready", body
        assert body["shot"]["index_num"] == 2, body
    finally:
        q.set_enabled(store_fixture, item_id, False, "test")


def test_auto_assemble_scan_requires_manager(client, ingest):
    assert client.post("/api/v1/system/auto-assemble/scan",
                       headers=ingest).status_code == 403


def test_auto_assemble_dry_run_writes_nothing(client, admin):
    r = client.post("/api/v1/system/auto-assemble/scan", headers=admin,
                    json={"dry_run": True})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "checked" in body and "scheduled" in body


def test_script_pending_is_claimed(client, admin, ingest, make_item_fn,
                                   import_payload_factory, wav_file):
    """Việc duyệt script phải được giữ chỗ: hai muse khác nhau không nhận trùng."""
    item_id = make_item_fn("script-claim-api")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201
    assert client.post(f"/api/v1/todos/{item_id}/script-gate",
                       headers=admin, json={"enabled": True}).status_code == 200

    first = client.get(f"/api/v1/todos/{item_id}/shots/next", headers=admin).json()
    assert first["reason"] == "script_pending"
    assert first["claim_lease_until"], "script_pending phải có lease"

    # muse khác gọi ngay sau: shot đã bị giữ ⇒ không được trả lại chính shot đó
    second = client.get(f"/api/v1/todos/{item_id}/shots/next",
                        headers={"Authorization": "Bearer test-reviewer"}).json()
    assert second["reason"] != "script_pending" or second["shot"] is None


def test_keyframes_pending_lists_uploaded_image(client, admin, ingest,
                                                job_with_keyframe):
    body = client.get("/api/v1/keyframes/pending", headers=admin).json()
    row = next(s for s in body["shots"] if s["item_id"] == job_with_keyframe)
    assert row["keyframe_status"] == "pending_review"
    assert row["approvals"] == 0
    assert row["keyframe_url"], "phải có URL ảnh để trang duyệt hiển thị"


def test_keyframes_pending_drops_after_approve(client, admin, ingest,
                                               job_with_keyframe):
    client.post(f"/api/v1/todos/{job_with_keyframe}/shots/1/keyframe-reviews",
                headers={"Authorization": "Bearer test-reviewer"},
                json={"verdict": "approve"})
    body = client.get("/api/v1/keyframes/pending", headers=admin).json()
    assert all(s["item_id"] != job_with_keyframe for s in body["shots"])


def test_keyframes_pending_requires_manager(client, ingest):
    assert client.get("/api/v1/keyframes/pending", headers=ingest).status_code == 403


def test_keyframe_page_is_served(client):
    r = client.get("/keyframe")
    assert r.status_code == 200
    assert "keyframe.js" in r.text


def test_keyframes_pending_total_is_global_not_page_size(client, admin, ingest,
                                                        job_with_keyframe):
    """`total` = tổng đang chờ toàn hệ, `shown` = số dòng trả về.

    Regression: bản đầu trả `len(shots)` nên trang chỉ hiện được 60 trong khi
    hàng đợi thật là hàng nghìn ảnh.
    """
    body = client.get("/api/v1/keyframes/pending?limit=1", headers=admin).json()
    assert body["shown"] <= 1
    assert body["total"] >= 1
    assert body["total"] >= body["shown"]


def test_drawer_cannot_approve_own_keyframe(client, ingest, admin,
                                            job_with_keyframe):
    """Người vẽ ảnh không được duyệt ảnh đó — trước đây luật so sai người."""
    url = f"/api/v1/todos/{job_with_keyframe}/shots/1/keyframe-reviews"
    r = client.post(url, headers=ingest, json={"verdict": "approve"})
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "self_review"

    # người khác vẫn duyệt được
    r2 = client.post(url, headers={"Authorization": "Bearer test-reviewer"},
                     json={"verdict": "approve"})
    assert r2.status_code == 200, r2.text


def test_dispatch_does_not_hand_back_own_keyframe(client, ingest, admin,
                                                  job_with_keyframe):
    """Muse vừa vẽ ảnh không được dispatch chính ảnh đó để chấm."""
    body = client.get(f"/api/v1/todos/{job_with_keyframe}/shots/next",
                      headers=ingest).json()
    assert not (body["reason"] == "keyframe_review"
                and (body.get("shot") or {}).get("index") == 1), body

    other = client.get(f"/api/v1/todos/{job_with_keyframe}/shots/next",
                       headers=admin).json()
    assert other["reason"] == "keyframe_review"
    assert other["shot"]["index"] == 1


def test_drawer_cannot_approve_own_keyframe(client, ingest, admin,
                                            job_with_keyframe):
    """Người vẽ ảnh không được duyệt ảnh đó — trước đây luật so sai người."""
    url = f"/api/v1/todos/{job_with_keyframe}/shots/1/keyframe-reviews"
    r = client.post(url, headers=ingest, json={"verdict": "approve"})
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "self_review"

    # người khác vẫn duyệt được
    r2 = client.post(url, headers={"Authorization": "Bearer test-reviewer"},
                     json={"verdict": "approve"})
    assert r2.status_code == 200, r2.text


def test_dispatch_does_not_hand_back_own_keyframe(client, ingest, admin,
                                                  job_with_keyframe):
    """Muse vừa vẽ ảnh không được dispatch chính ảnh đó để chấm."""
    body = client.get(f"/api/v1/todos/{job_with_keyframe}/shots/next",
                      headers=ingest).json()
    assert not (body["reason"] == "keyframe_review"
                and (body.get("shot") or {}).get("index") == 1), body

    other = client.get(f"/api/v1/todos/{job_with_keyframe}/shots/next",
                       headers=admin).json()
    assert other["reason"] == "keyframe_review"
    assert other["shot"]["index"] == 1


def test_dispatch_stops_offering_a_keyframe_the_caller_already_voted_on(
    client, ingest, job_with_keyframe, monkeypatch
):
    """Su cố 2026-12-05: muse-01 bỏ phiếu xong vẫn được giao lại chính ảnh đó.

    Cổng cần 2 người khác nhau. Người đã bỏ phiếu mà còn nằm trong hàng chờ
    thì vừa ăn 409, vừa giữ `keyframe_claim` khiến người thứ hai không nhận được
    việc — pilot treo ở `pending_review` hàng giờ dù 8 muse đang rảnh.
    """
    monkeypatch.setenv("KEYFRAME_APPROVALS_NEEDED", "2")
    reviewer = {"Authorization": "Bearer test-reviewer"}
    url = f"/api/v1/todos/{job_with_keyframe}/shots/1/keyframe-reviews"
    assert client.post(url, headers=reviewer,
                       json={"verdict": "approve"}).status_code == 200

    body = client.get(f"/api/v1/todos/{job_with_keyframe}/shots/next",
                      headers=reviewer).json()
    assert not (body["reason"] == "keyframe_review"
                and (body.get("shot") or {}).get("index") == 1), body

    # người thứ ba (không vẽ, chưa bỏ phiếu) vẫn nhận được việc chấm
    other = client.get(f"/api/v1/todos/{job_with_keyframe}/shots/next",
                       headers={"Authorization": "Bearer test-admin"}).json()
    assert other["reason"] == "keyframe_review", other


def test_dispatch_stops_offering_a_keyframe_the_caller_already_voted_on(
    client, ingest, job_with_keyframe, monkeypatch
):
    """Su cố 2026-12-05: muse-01 bỏ phiếu xong vẫn được giao lại chính ảnh đó.

    Cổng cần 2 người khác nhau. Người đã bỏ phiếu mà còn nằm trong hàng chờ
    thì vừa ăn 409, vừa giữ `keyframe_claim` khiến người thứ hai không nhận được
    việc — pilot treo ở `pending_review` hàng giờ dù 8 muse đang rảnh.
    """
    monkeypatch.setenv("KEYFRAME_APPROVALS_NEEDED", "2")
    reviewer = {"Authorization": "Bearer test-reviewer"}
    url = f"/api/v1/todos/{job_with_keyframe}/shots/1/keyframe-reviews"
    assert client.post(url, headers=reviewer,
                       json={"verdict": "approve"}).status_code == 200

    body = client.get(f"/api/v1/todos/{job_with_keyframe}/shots/next",
                      headers=reviewer).json()
    assert not (body["reason"] == "keyframe_review"
                and (body.get("shot") or {}).get("index") == 1), body

    # người thứ ba (không vẽ, chưa bỏ phiếu) vẫn nhận được việc chấm
    other = client.get(f"/api/v1/todos/{job_with_keyframe}/shots/next",
                       headers={"Authorization": "Bearer test-admin"}).json()
    assert other["reason"] == "keyframe_review", other


def _valid_prompt(client, item_id, admin):
    """Shot phải có lệnh gen hợp lệ thì cổng mù mới chịu mở task."""
    from backend.app.config import STYLE_LOCK
    r = client.patch(f"/api/v1/todos/{item_id}/shots/1/prompt", headers=admin,
                     json={"visual_prompt": f"{STYLE_LOCK['style_block']} "
                                            "Medium shot of a round hatch."})
    assert r.status_code == 200, r.text


def _upload_kf(client, ingest, item_id, path):
    with open(path, "rb") as fh:
        return client.post(f"/api/v1/todos/{item_id}/images", headers=ingest,
                           files={"file": (path.name, fh, "image/png")},
                           data={"kind": "keyframe", "shot_index": "1"})


def _open_tasks(store, item_id):
    return store.query(
        "SELECT task_id FROM blind_gate_tasks WHERE item_id=? "
        "AND artifact_kind='keyframe' AND status='open' ORDER BY created_at",
        (item_id,))


def _valid_prompt(client, item_id, admin):
    """Shot phải có lệnh gen hợp lệ thì cổng mù mới chịu mở task."""
    from backend.app.config import STYLE_LOCK
    r = client.patch(f"/api/v1/todos/{item_id}/shots/1/prompt", headers=admin,
                     json={"visual_prompt": f"{STYLE_LOCK['style_block']} "
                                            "Medium shot of a round hatch."})
    assert r.status_code == 200, r.text


def _upload_kf(client, ingest, item_id, path):
    with open(path, "rb") as fh:
        return client.post(f"/api/v1/todos/{item_id}/images", headers=ingest,
                           files={"file": (path.name, fh, "image/png")},
                           data={"kind": "keyframe", "shot_index": "1"})


def _open_tasks(store, item_id):
    return store.query(
        "SELECT task_id FROM blind_gate_tasks WHERE item_id=? "
        "AND artifact_kind='keyframe' AND status='open' ORDER BY created_at",
        (item_id,))


def test_reuploading_the_same_keyframe_reuses_the_open_gate_task(
        client, ingest, admin, job_with_keyframe, store_fixture, tmp_path):
    """Nộp lại Y NGUYÊN bytes không được mở task chấm thứ hai.

    Judge thật đã bắt được: "Same artifact bytes as bgt_…, already viewed and
    judged in this run". Mỗi lần muse retry sau lỗi mạng là một lượt 3 judge
    chấm lại một tấm ảnh đã có phiếu.
    """
    from backend.app import service_blind_gate as bg

    item_id = job_with_keyframe
    _valid_prompt(client, item_id, admin)
    img = tmp_path / "same.png"
    from PIL import Image
    Image.new("RGB", (640, 360), (10, 30, 60)).save(img)
    assert _upload_kf(client, ingest, item_id, img).status_code == 201
    before = _open_tasks(store_fixture, item_id)
    assert len(before) == 1, before

    assert _upload_kf(client, ingest, item_id, img).status_code == 201

    after = _open_tasks(store_fixture, item_id)
    assert len(after) == 1, (before, after)
    assert after[0]["task_id"] == before[0]["task_id"]
    assert bg.next_task(store_fixture, "muse-02")["task"]["task_id"] == before[0]["task_id"]


def test_a_redrawn_keyframe_voids_the_old_gate_task(
        client, ingest, admin, job_with_keyframe, store_fixture, tmp_path):
    """Vẽ lại (bytes khác) thì task cũ phải chết — phiếu của nó là phiếu cho ảnh cũ."""
    from PIL import Image

    item_id = job_with_keyframe
    _valid_prompt(client, item_id, admin)
    a = tmp_path / "a.png"
    Image.new("RGB", (640, 360), (10, 30, 60)).save(a)
    assert _upload_kf(client, ingest, item_id, a).status_code == 201
    old = _open_tasks(store_fixture, item_id)
    assert len(old) == 1, old

    b = tmp_path / "b.png"
    Image.new("RGB", (640, 360), (200, 40, 10)).save(b)
    assert _upload_kf(client, ingest, item_id, b).status_code == 201

    rows = store_fixture.query(
        "SELECT task_id, status FROM blind_gate_tasks WHERE item_id=? "
        "AND artifact_kind='keyframe'", (item_id,))
    status = {r["task_id"]: r["status"] for r in rows}
    assert status[old[0]["task_id"]] == "void"
    still_open = [t for t, s in status.items() if s == "open"]
    assert len(still_open) == 1, status
    assert still_open[0] != old[0]["task_id"]


# ---------------------------------------------------------------------------
# 16:9 gate — keyframe 3:2 phải bị chặn TRƯỚC khi ghi đè artefact cũ.
# ---------------------------------------------------------------------------
def _png_bytes(width: int, height: int, color=(10, 30, 60)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def _aspect_job(client, ingest, make_item_fn, import_payload_factory, wav_file,
                title="aspect-keyframe"):
    item_id = make_item_fn(title)
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201
    return item_id


def _upload_image(client, ingest, item_id, data: bytes, kind="keyframe",
                  seq=1, shot=1):
    data_fields = {"kind": kind, "seq_num": str(seq)}
    if shot is not None:
        data_fields["shot_index"] = str(shot)
    return client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("img.png", data, "image/png")},
        data=data_fields,
    )


def test_keyframe_16x9_is_accepted(client, ingest, make_item_fn,
                                   import_payload_factory, wav_file):
    item_id = _aspect_job(client, ingest, make_item_fn, import_payload_factory,
                          wav_file, "kf-16x9")
    r = _upload_image(client, ingest, item_id, _png_bytes(640, 360))
    assert r.status_code == 201, r.text
    img = r.json()["image"]
    assert (img["width"], img["height"]) == (640, 360)


def test_keyframe_3x2_is_rejected(client, ingest, make_item_fn,
                                  import_payload_factory, wav_file):
    item_id = _aspect_job(client, ingest, make_item_fn, import_payload_factory,
                          wav_file, "kf-3x2")
    r = _upload_image(client, ingest, item_id, _png_bytes(1920, 1280))
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert "16:9" in detail
    assert "1920x1280" in detail

    from backend.app.main import store as app_store
    assert app_store.query_one(
        "SELECT 1 FROM todo_images WHERE item_id=? AND kind='keyframe'",
        (item_id,)) is None


def test_bad_keyframe_does_not_destroy_the_existing_one(
        client, ingest, make_item_fn, import_payload_factory, wav_file):
    """Upload 3:2 lên shot đã có keyframe 16:9 → 422, artefact cũ còn nguyên.

    Đây là test chống mất artefact: code cũ xoá file khác đuôi + ghi đè
    `dest_path` rồi mới probe, nên ảnh 3:2 xoá mất ảnh 16:9 hợp lệ.
    """
    from backend.app.config import data_dir
    from backend.app.main import store as app_store

    item_id = _aspect_job(client, ingest, make_item_fn, import_payload_factory,
                          wav_file, "kf-overwrite-guard")
    good = _upload_image(client, ingest, item_id, _png_bytes(640, 360))
    assert good.status_code == 201, good.text

    row_before = app_store.query_one(
        "SELECT sha256, image_asset_id FROM todo_images "
        "WHERE item_id=? AND kind='keyframe' AND seq_num=1", (item_id,))
    old_sha = row_before["sha256"]
    old_asset = row_before["image_asset_id"]
    path = data_dir() / "objects" / item_id / "images" / "keyframe_0001.png"
    assert path.exists()
    old_bytes = path.read_bytes()
    assert hashlib.sha256(old_bytes).hexdigest() == old_sha

    bad = _upload_image(client, ingest, item_id, _png_bytes(1920, 1280))
    assert bad.status_code == 422, bad.text
    assert "16:9" in bad.json()["detail"]

    row_after = app_store.query_one(
        "SELECT sha256, image_asset_id FROM todo_images "
        "WHERE item_id=? AND kind='keyframe' AND seq_num=1", (item_id,))
    assert row_after["sha256"] == old_sha
    assert row_after["image_asset_id"] == old_asset
    assert path.exists(), "file keyframe 16:9 cũ bị xoá"
    assert path.read_bytes() == old_bytes
    # Không được tạo asset mới cho upload sai.
    img_assets = app_store.query_one(
        "SELECT COUNT(*) c FROM assets WHERE item_id=? AND kind='image'",
        (item_id,))["c"]
    assert img_assets == 1


def test_reference_3x2_is_still_accepted(client, ingest, make_item_fn,
                                         import_payload_factory, wav_file):
    """Ảnh tham chiếu được phép khác 16:9 — chỉ keyframe mới bị siết."""
    item_id = _aspect_job(client, ingest, make_item_fn, import_payload_factory,
                          wav_file, "ref-3x2")
    r = _upload_image(client, ingest, item_id, _png_bytes(1920, 1280),
                      kind="reference", seq=101, shot=1)
    assert r.status_code == 201, r.text
    img = r.json()["image"]
    assert (img["width"], img["height"]) == (1920, 1280)
