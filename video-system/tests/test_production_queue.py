"""Công tắc sản xuất + FIFO: muse chỉ vào job đã bật, và đi lần lượt."""
from __future__ import annotations

import pytest

from backend.app import service_production_queue as queue


@pytest.fixture()
def make_job(client, ingest, wav_file, make_item_fn, import_payload_factory,
             store_fixture):
    created: list[str] = []

    def _make(title: str, count: int = 1) -> str:
        item_id = make_item_fn(title)
        created.append(item_id)
        payload = import_payload_factory(count=count, duration=8.0 * count, seg=8.0)
        payload["audio"]["file_path"] = str(wav_file(8.0 * count, name=f"{item_id}.wav"))
        assert client.post(f"/api/v1/items/{item_id}/shots/import",
                           headers=ingest, json=payload).status_code == 201
        return item_id

    yield _make
    for item_id in created:
        store_fixture.execute("UPDATE items SET status='completed' WHERE id=?", (item_id,))


def test_disabled_by_default(store_fixture, make_job):
    job = make_job("chua-bat")
    assert queue.is_enabled(store_fixture, job) is False
    assert queue.may_dispatch(store_fixture, job) is False
    assert queue.active_item(store_fixture) is None


def test_enable_makes_job_active(store_fixture, make_job):
    job = make_job("bat-roi")
    queue.set_enabled(store_fixture, job, True, "owner", force=True)
    assert queue.active_item(store_fixture) == job
    assert queue.may_dispatch(store_fixture, job) is True


def test_two_enabled_jobs_run_one_at_a_time(store_fixture, make_job):
    a = make_job("job-a")
    b = make_job("job-b")
    queue.set_enabled(store_fixture, a, True, "owner", force=True)
    queue.set_enabled(store_fixture, b, True, "owner", force=True)

    assert queue.active_item(store_fixture) == a, "job bật trước phải chạy trước"
    assert queue.may_dispatch(store_fixture, b) is False, "job sau không được chen"
    snap = queue.queue(store_fixture)
    assert snap["active"] == a
    assert snap["waiting"] == 1


def test_finished_job_lets_next_run(store_fixture, make_job):
    a = make_job("xong-a")
    b = make_job("xong-b")
    queue.set_enabled(store_fixture, a, True, "owner", force=True)
    queue.set_enabled(store_fixture, b, True, "owner", force=True)

    # giả lập job a xong: mọi shot có clip + 2 phiếu pass
    # `shot_reviews.verdict` chỉ có `pass`/`fail`. Bản cũ ghi `'approve'` —
    # từ vựng của `keyframe_reviews` — nên test này đỏ từ 5e7ffa2 mà không ai
    # thấy: nó đang khẳng định đúng cái bug (phiếu không bao giờ được đếm).
    store_fixture.execute(
        "UPDATE shots SET video_hash='h' WHERE item_id=?", (a,))
    for i in (1,):
        for who in ("m1", "m2"):
            store_fixture.execute(
                "INSERT INTO shot_reviews (id,item_id,shot_id,shot_index,video_hash,"
                "video_version,reviewer,defect_codes_json,pairing_ok,score,verdict,"
                "stale,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"rv_{a}_{who}", a, f"shot_{who}", i, "h", 1, who, "[]", 1,
                 9.0, "pass", 0, 1.0))

    assert queue.finish_if_done(store_fixture, a) is True
    assert queue.active_item(store_fixture) == b, "a xong thì b mới được chạy"


def test_disable_removes_from_queue(store_fixture, make_job):
    job = make_job("tat-lai")
    queue.set_enabled(store_fixture, job, True, "owner", force=True)
    queue.set_enabled(store_fixture, job, False, "owner")
    assert queue.active_item(store_fixture) is None
    assert queue.may_dispatch(store_fixture, job) is False


def test_completed_item_does_not_block_queue(store_fixture, make_job):
    """Job đã completed mà còn trong hàng đợi không được chặn job khác."""
    done = make_job("da-xong")
    live = make_job("dang-chay")
    queue.set_enabled(store_fixture, done, True, "owner", force=True)
    queue.set_enabled(store_fixture, live, True, "owner", force=True)
    store_fixture.execute("UPDATE items SET status='completed' WHERE id=?", (done,))

    assert queue.active_item(store_fixture) == live


def test_enable_blocked_when_standard_not_met(store_fixture, make_job):
    """Job không đạt chuẩn thì KHÔNG bật được — đây là cửa chặn tiền."""
    job = make_job("chua-dat-chuan")
    with pytest.raises(queue.QueueError) as e:
        queue.set_enabled(store_fixture, job, True, "owner")
    assert e.value.code == "standard_not_met"
    assert e.value.status_code == 409
    assert "Độ dài kịch bản" in e.value.message


def test_force_bypasses_standard(store_fixture, make_job):
    job = make_job("ep-bat")
    queue.set_enabled(store_fixture, job, True, "owner", force=True)
    assert queue.active_item(store_fixture) == job
