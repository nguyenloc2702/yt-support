"""Cổng thumbnail (pipeline v2): upload → tự tạo task chấm 90; ráp phải chờ đạt."""
from __future__ import annotations

import io
import time

from PIL import Image


class _Items:
    """ItemService tối thiểu — BoardService chỉ cần nó cho các test cổng ráp."""

    def __init__(self, store):
        self.store = store


def _png_bytes(width: int = 1280, height: int = 720, color=(10, 30, 60)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def _item_v2(client, ingest, make_item_fn, import_payload_factory, wav_file, title="thumb-gate"):
    item_id = make_item_fn(title)
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201
    return item_id


def test_thumbnail_upload_creates_gate_task_with_90(
    client, ingest, make_item_fn, import_payload_factory, wav_file, store_fixture
):
    item_id = _item_v2(client, ingest, make_item_fn, import_payload_factory, wav_file)
    store_fixture.execute("UPDATE items SET pipeline_version=2 WHERE id=?", (item_id,))
    r = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("thumb.png", _png_bytes(), "image/png")},
        data={"kind": "thumbnail"},
    )
    assert r.status_code == 201, r.text
    gate = r.json().get("blind_gate")
    assert gate and gate.get("task_id"), r.text
    row = store_fixture.query_one(
        "SELECT artifact_kind, threshold, rubric, artifact_sha, status "
        "FROM blind_gate_tasks WHERE task_id=?", (gate["task_id"],))
    assert row["artifact_kind"] == "thumbnail"
    assert int(row["threshold"]) == 90
    assert row["rubric"] == "THUMBNAIL_RUBRIC@v1"
    assert row["status"] == "open"
    assert row["artifact_sha"], "phải gắn sha để nộp lại y nguyên thì dùng lại task"


def test_thumbnail_gate_not_created_for_v1(
    client, ingest, make_item_fn, import_payload_factory, wav_file, store_fixture
):
    item_id = _item_v2(client, ingest, make_item_fn, import_payload_factory, wav_file)
    r = client.post(
        f"/api/v1/todos/{item_id}/images",
        headers=ingest,
        files={"file": ("thumb.png", _png_bytes(), "image/png")},
        data={"kind": "thumbnail"},
    )
    assert r.status_code == 201, r.text
    assert not r.json().get("blind_gate")
    n = store_fixture.query_one(
        "SELECT COUNT(*) n FROM blind_gate_tasks WHERE item_id=? AND artifact_kind='thumbnail'",
        (item_id,))["n"]
    assert n == 0


def test_thumbnail_reupload_same_bytes_reuses_task(
    client, ingest, make_item_fn, import_payload_factory, wav_file, store_fixture
):
    item_id = _item_v2(client, ingest, make_item_fn, import_payload_factory, wav_file)
    store_fixture.execute("UPDATE items SET pipeline_version=2 WHERE id=?", (item_id,))
    data = {"kind": "thumbnail"}
    first = client.post(
        f"/api/v1/todos/{item_id}/images", headers=ingest,
        files={"file": ("thumb.png", _png_bytes(), "image/png")}, data=data)
    second = client.post(
        f"/api/v1/todos/{item_id}/images", headers=ingest,
        files={"file": ("thumb.png", _png_bytes(), "image/png")}, data=data)
    assert first.status_code == 201 and second.status_code == 201
    t1 = first.json()["blind_gate"]["task_id"]
    t2 = second.json()["blind_gate"]["task_id"]
    assert t1 == t2
    n = store_fixture.query_one(
        "SELECT COUNT(*) n FROM blind_gate_tasks WHERE item_id=? AND artifact_kind='thumbnail' "
        "AND status != 'void'", (item_id,))["n"]
    assert n == 1


def test_assemble_blocked_until_thumbnail_gate_passes(
    client, ingest, make_item_fn, import_payload_factory, wav_file, store_fixture
):
    from backend.app import service_board as sb
    from backend.app.service_board import BoardError

    item_id = _item_v2(client, ingest, make_item_fn, import_payload_factory, wav_file)
    store_fixture.execute("UPDATE items SET pipeline_version=2 WHERE id=?", (item_id,))
    # Shot đã xanh để không vướng các cổng khác.
    store_fixture.execute(
        "UPDATE shots SET board_status='green', video_hash='h1', grandfathered=0 "
        "WHERE item_id=?", (item_id,))
    board = sb.BoardService(store_fixture, _Items(store_fixture))

    # chưa có thumbnail -> chặn
    try:
        board.check_assemble_gate(item_id)
        raise AssertionError("phải chặn khi chưa có cổng thumbnail")
    except BoardError as exc:
        assert exc.code == "assemble_blocked_thumbnail_gate"

    r = client.post(
        f"/api/v1/todos/{item_id}/images", headers=ingest,
        files={"file": ("thumb.png", _png_bytes(), "image/png")},
        data={"kind": "thumbnail"})
    task_id = r.json()["blind_gate"]["task_id"]

    # task đang mở -> vẫn chặn
    try:
        board.check_assemble_gate(item_id)
        raise AssertionError("task còn mở thì chưa được ráp")
    except BoardError as exc:
        assert exc.code == "assemble_blocked_thumbnail_gate"

    store_fixture.execute(
        "UPDATE blind_gate_tasks SET status='passed', final_score=93, final_verdict='pass' "
        "WHERE task_id=?", (task_id,))
    board.check_assemble_gate(item_id)


def test_assemble_not_blocked_for_v1_item(
    client, ingest, make_item_fn, import_payload_factory, wav_file, store_fixture
):
    from backend.app import service_board as sb

    item_id = _item_v2(client, ingest, make_item_fn, import_payload_factory, wav_file)
    store_fixture.execute(
        "UPDATE shots SET board_status='green', video_hash='h1', grandfathered=0 "
        "WHERE item_id=?", (item_id,))
    sb.BoardService(store_fixture, _Items(store_fixture)).check_assemble_gate(item_id)


def test_judge_stats_reports_weekly_drift(store_fixture):
    from backend.app import service_blind_gate as bg

    bg._ensure(store_fixture)
    judge = "muse-drift"
    base = time.time()
    # 3 tuần: 95, 95, rồi rơi xuống 82 -> drift_strict
    for week_idx, score in ((3, 95), (2, 95), (1, 82)):
        for i in range(5):
            tid = f"bgt_drift_{week_idx}_{i}"
            store_fixture.execute(
                "INSERT OR REPLACE INTO blind_gate_tasks (task_id,item_id,artifact_kind,"
                "artifact_seq,narration,must_show_json,must_not_show_json,rubric,need_judges,"
                "status,created_by,created_at,threshold) VALUES "
                "(?,'itm_x','keyframe',?,'n','[]','[]','RUBRIC_100@v1',3,'failed','t',?,92)",
                (tid, i + 1, base - week_idx * 7 * 86400 + i))
            store_fixture.execute(
                "INSERT OR REPLACE INTO blind_gate_scores (id,task_id,judge,fidelity,"
                "specificity,continuity,readability,craft,hard_fail,total,verdict,evidence,"
                "created_at) VALUES (?,?,?,?,?,?,?,?,0,?,?,?,?)",
                (f"bgs_drift_{week_idx}_{i}", tid, judge, 28, 19, 19, 15, 14, score,
                 "fail", "evidence text", base - week_idx * 7 * 86400 + i))

    stats = bg.judge_stats(store_fixture, days=40)
    row = next(j for j in stats["judges"] if j["judge"] == judge)
    assert len(row["weeks"]) == 3
    assert row["drift_flag"] == "drift_strict"
    assert row["drift_delta"] <= -5.0


def test_work_next_reissues_thumbnail_when_gate_failed(
    client, ingest, make_item_fn, store_fixture
):
    from backend.app import service_production_queue as q

    item_id = make_item_fn("thumb-regen")
    store_fixture.execute("UPDATE items SET pipeline_version=2 WHERE id=?", (item_id,))
    q.set_enabled(store_fixture, item_id, True, "test", force=True)
    try:
        r = client.post(
            f"/api/v1/todos/{item_id}/images", headers=ingest,
            files={"file": ("thumb.png", _png_bytes(), "image/png")},
            data={"kind": "thumbnail"})
        assert r.status_code == 201, r.text
        tid = r.json()["blind_gate"]["task_id"]
        store_fixture.execute(
            "UPDATE blind_gate_tasks SET status='failed', final_score=81, final_verdict='fail' "
            "WHERE task_id=?", (tid,))
        store_fixture.execute(
            "INSERT OR REPLACE INTO blind_gate_scores (id,task_id,judge,fidelity,specificity,"
            "continuity,readability,craft,hard_fail,total,verdict,evidence,fix_instruction,"
            "created_at) VALUES ('bgs_thumb_1',?,'muse-01',24,16,15,12,14,0,81,'fail',"
            "'chu qua nho','Chữ tiêu đề quá nhỏ, tăng lên 1/4 khung và đổi nền tương phản',?)",
            (tid, time.time()))

        body = client.get("/api/v1/work/next", headers=ingest).json()
        assert body["reason"] == "needs_thumbnail"
        t = body["thumbnail"]
        assert t.get("regenerate") is True
        fb = t["gate_feedback"]
        assert fb["previous_score"] == 81
        assert fb["attempt"] == 1
        assert any("Chữ tiêu đề" in x for x in fb["fix_instructions"])
    finally:
        q.set_enabled(store_fixture, item_id, False, "test")


def test_work_next_stops_reissuing_after_three_thumbnail_fails(
    client, ingest, make_item_fn, store_fixture
):
    from backend.app import service_production_queue as q

    item_id = make_item_fn("thumb-3strike")
    store_fixture.execute("UPDATE items SET pipeline_version=2 WHERE id=?", (item_id,))
    q.set_enabled(store_fixture, item_id, True, "test", force=True)
    try:
        r = client.post(
            f"/api/v1/todos/{item_id}/images", headers=ingest,
            files={"file": ("thumb.png", _png_bytes(), "image/png")},
            data={"kind": "thumbnail"})
        tid = r.json()["blind_gate"]["task_id"]
        store_fixture.execute(
            "UPDATE blind_gate_tasks SET status='failed', final_score=81 WHERE task_id=?", (tid,))
        now = time.time()
        for i in (1, 2):
            store_fixture.execute(
                "INSERT INTO blind_gate_tasks (task_id,item_id,artifact_kind,artifact_seq,"
                "narration,must_show_json,must_not_show_json,rubric,need_judges,status,"
                "final_score,created_by,created_at,threshold) VALUES "
                "(?,?,'thumbnail',1,'n','[]','[]','THUMBNAIL_RUBRIC@v1',3,'failed',80,'t',?,90)",
                (f"bgt_old_thumb_{i}", item_id, now - i * 60))
        body = client.get("/api/v1/work/next", headers=ingest).json()
        assert body["reason"] != "needs_thumbnail"
    finally:
        q.set_enabled(store_fixture, item_id, False, "test")


def test_backfill_creates_gate_for_existing_thumbnail(
    client, ingest, make_item_fn, store_fixture
):
    """Item v2 đã có thumbnail từ trước khi cổng tồn tại: work/next phải tự bù task."""
    from backend.app import service_production_queue as q

    item_id = make_item_fn("thumb-backfill")
    store_fixture.execute("UPDATE items SET pipeline_version=1 WHERE id=?", (item_id,))
    q.set_enabled(store_fixture, item_id, True, "test", force=True)
    try:
        # Upload lúc item còn v1 -> không sinh task
        r = client.post(
            f"/api/v1/todos/{item_id}/images", headers=ingest,
            files={"file": ("thumb.png", _png_bytes(), "image/png")},
            data={"kind": "thumbnail"})
        assert r.status_code == 201 and not r.json().get("blind_gate")
        store_fixture.execute("UPDATE items SET pipeline_version=2 WHERE id=?", (item_id,))
        n0 = store_fixture.query_one(
            "SELECT COUNT(*) n FROM blind_gate_tasks WHERE item_id=? AND artifact_kind='thumbnail'",
            (item_id,))["n"]
        assert n0 == 0

        body = client.get("/api/v1/work/next", headers=ingest).json()
        assert body["reason"] == "blind_gate"
        assert body["blind_gate"]["kind"] == "thumbnail"
        n1 = store_fixture.query_one(
            "SELECT COUNT(*) n FROM blind_gate_tasks WHERE item_id=? AND artifact_kind='thumbnail'",
            (item_id,))["n"]
        assert n1 == 1
    finally:
        q.set_enabled(store_fixture, item_id, False, "test")


def test_backfill_creates_gate_for_existing_thumbnail(
    client, ingest, make_item_fn, store_fixture
):
    """Item v2 đã có thumbnail từ trước khi cổng tồn tại: work/next phải tự bù task."""
    from backend.app import service_production_queue as q

    item_id = make_item_fn("thumb-backfill")
    store_fixture.execute("UPDATE items SET pipeline_version=1 WHERE id=?", (item_id,))
    q.set_enabled(store_fixture, item_id, True, "test", force=True)
    try:
        # Upload lúc item còn v1 -> không sinh task
        r = client.post(
            f"/api/v1/todos/{item_id}/images", headers=ingest,
            files={"file": ("thumb.png", _png_bytes(), "image/png")},
            data={"kind": "thumbnail"})
        assert r.status_code == 201 and not r.json().get("blind_gate")
        store_fixture.execute("UPDATE items SET pipeline_version=2 WHERE id=?", (item_id,))
        n0 = store_fixture.query_one(
            "SELECT COUNT(*) n FROM blind_gate_tasks WHERE item_id=? AND artifact_kind='thumbnail'",
            (item_id,))["n"]
        assert n0 == 0

        body = client.get("/api/v1/work/next", headers=ingest).json()
        assert body["reason"] == "blind_gate"
        assert body["blind_gate"]["kind"] == "thumbnail"
        n1 = store_fixture.query_one(
            "SELECT COUNT(*) n FROM blind_gate_tasks WHERE item_id=? AND artifact_kind='thumbnail'",
            (item_id,))["n"]
        assert n1 == 1
    finally:
        q.set_enabled(store_fixture, item_id, False, "test")
