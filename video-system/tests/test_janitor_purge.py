"""Janitor: dọn file artefact chết nhưng giữ row audit; dry-run không đụng đĩa."""
from __future__ import annotations

import time

import pytest

from backend.app import service_blind_gate as blind_gate
from backend.app import service_janitor as janitor
from backend.app.store import SQLiteStore

OLD = time.time() - 30 * 86400


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDEO_DATA_DIR", str(tmp_path))
    st = SQLiteStore(tmp_path / "janitor.db")
    blind_gate._ensure(st)
    return st


def _item(store, item_id, status="deleted", updated_at=OLD):
    store.execute(
        "INSERT INTO items (id,title,type,status,created_at,updated_at) VALUES (?,?,?,?,?,?)",
        (item_id, f"Item {item_id}", "long_video", status, updated_at, updated_at),
    )


def _write(path, nbytes=1024):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"X" * nbytes)
    return path


def _objects(tmp_path):
    return tmp_path / "objects"


def test_dry_run_touches_nothing(store, tmp_path):
    _item(store, "itm_dry")
    f = _write(_objects(tmp_path) / "itm_dry" / "videos" / "seq_0001.mp4", 2048)

    report = janitor.purge_rejected_artefacts(store, older_than_days=7, dry_run=True)
    assert report["dry_run"] is True
    assert f.exists()
    assert report["bytes_freed"] >= 2048
    assert any(i["item_id"] == "itm_dry" for i in report["items"])
    assert store.query_one("SELECT COUNT(*) c FROM events WHERE type='janitor.purged'")["c"] == 0


def test_real_run_removes_file_keeps_row(store, tmp_path):
    _item(store, "itm_real")
    f = _write(_objects(tmp_path) / "itm_real" / "videos" / "seq_0001.mp4", 4096)

    report = janitor.purge_rejected_artefacts(store, older_than_days=7, dry_run=False)
    assert report["dry_run"] is False
    assert not f.exists()
    assert not (_objects(tmp_path) / "itm_real").exists()
    # Row audit vẫn còn.
    assert store.query_one("SELECT status FROM items WHERE id='itm_real'")["status"] == "deleted"
    events = store.query("SELECT * FROM events WHERE type='janitor.purged'")
    assert len(events) == 1
    assert events[0]["actor"] == "janitor"


def test_item_with_enabled_production_queue_is_never_touched(store, tmp_path):
    _item(store, "itm_live")
    f = _write(_objects(tmp_path) / "itm_live" / "videos" / "seq_0001.mp4", 512)
    store.execute(
        "INSERT INTO production_queue (item_id,enabled,enabled_at) VALUES (?,1,?)",
        ("itm_live", time.time()),
    )

    report = janitor.purge_rejected_artefacts(store, older_than_days=7, dry_run=False)
    assert f.exists()
    assert any(
        s["kind"] == "item" and s["id"] == "itm_live" and s["reason"] == "production_queue_enabled"
        for s in report["skipped"]
    )


def _rejected_keyframe(store, tmp_path, item_id="itm_kf", filename="shot1-upload-name.png"):
    """`filename` là tên GỐC lúc upload — cố ý khác tên file trên đĩa.

    Nơi lưu thật là `keyframe_<seq:04d>.png` (cùng quy ước với
    `service_todos.get_uploaded_image_path`). Test dùng tên khác để bắt được
    lỗi "dựng đường dẫn từ filename" — lỗi đó làm janitor bỏ qua mọi ảnh.
    """
    _item(store, item_id, status="draft", updated_at=time.time())
    store.execute(
        "INSERT INTO shots (id,item_id,script_version,index_num,shot_type,narration,"
        "status,keyframe_status,created_at,updated_at) "
        "VALUES (?,?,1,1,'scene','line','pending','rejected',?,?)",
        (f"sht_{item_id}", item_id, OLD, OLD),
    )
    store.execute(
        "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,name,image_asset_id,"
        "filename,created_at,updated_at) VALUES (?,?, 'keyframe',1,1,'kf',?,?,?,?)",
        (f"timg_{item_id}", item_id, f"ast_{item_id}", filename, OLD, OLD),
    )
    return _write(_objects(tmp_path) / item_id / "images" / "keyframe_0001.png", 777)


def test_keyframe_with_open_gate_task_is_skipped(store, tmp_path):
    f = _rejected_keyframe(store, tmp_path, "itm_kf_open")
    store.execute(
        "INSERT INTO blind_gate_tasks (task_id,item_id,artifact_kind,artifact_seq,narration,"
        "must_show_json,must_not_show_json,rubric,need_judges,status,created_at) "
        "VALUES (?,?, 'keyframe',1,'n','[]','[]','RUBRIC_100@v1',3,'open',?)",
        ("bgt_open", "itm_kf_open", OLD),
    )

    report = janitor.purge_rejected_artefacts(store, older_than_days=7, dry_run=False)
    assert f.exists()
    assert any(
        s["kind"] == "keyframe" and s["reason"] == "open_gate_task" for s in report["skipped"]
    )


def test_rejected_keyframe_without_open_task_is_purged(store, tmp_path):
    f = _rejected_keyframe(store, tmp_path, "itm_kf_ok")
    report = janitor.purge_rejected_artefacts(store, older_than_days=7, dry_run=False)
    assert not f.exists()
    assert any(k["image_id"] == "timg_itm_kf_ok" for k in report["keyframes"])
    # Row vẫn còn để audit.
    assert store.query_one("SELECT id FROM todo_images WHERE id='timg_itm_kf_ok'") is not None


def test_filename_cannot_redirect_deletion(store, tmp_path):
    """`todo_images.filename` không được dùng để dựng đường dẫn xoá.

    Tên đó là tên gốc lúc upload; nếu tin nó thì (a) mọi ảnh thật đều "không
    tìm thấy" nên janitor không dọn được gì, (b) một filename kiểu ../ có thể
    trỏ ra ngoài. File thật phải bị dọn, file ngoài kia phải còn nguyên.
    """
    outside = _write(tmp_path / "outside.txt", 100)
    f = _rejected_keyframe(store, tmp_path, "itm_escape", filename="../../../../outside.txt")

    report = janitor.purge_rejected_artefacts(store, older_than_days=7, dry_run=False)
    assert outside.exists()
    assert not f.exists()
    assert any(k["image_id"] == "timg_itm_escape" for k in report["keyframes"])


def test_symlinked_keyframe_is_refused(store, tmp_path):
    outside = _write(tmp_path / "target.txt", 100)
    f = _rejected_keyframe(store, tmp_path, "itm_link", filename="keyframe_0001.png")
    try:
        f.unlink()
        f.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlink không được phép trên nền tảng này")

    report = janitor.purge_rejected_artefacts(store, older_than_days=7, dry_run=False)
    assert outside.exists()
    assert any(s["kind"] == "keyframe" for s in report["skipped"])
