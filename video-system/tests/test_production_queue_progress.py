"""Hàng đợi sản xuất: "xong" phải đếm được phiếu THẬT.

Bug gốc: `_progress` lọc `verdict='approve'/'reject'`, trong khi `shot_reviews`
chỉ ghi `'pass'/'fail'` (xem `service_board` chỗ tạo phiếu). Hai từ vựng đó là
của `keyframe_reviews`, không phải `shot_reviews`.

Hệ quả trên prod 2026-12-14: ISS có **81/82 shot đủ 2 phiếu pass**, query cũ trả
**0** ⇒ `snapshot.complete` luôn False ⇒ `finish_if_done` không bao giờ đóng job
⇒ hàng đợi FIFO không tự mở job kế tiếp, và dòng `production_queue` của ISS vẫn
`enabled=1, finished_at=None` dù item đã `completed`.

Đây đúng loại lỗi "code chạy nhưng output không đổi": không ném, không log, chỉ
trả 0. Test ở đây phải đỏ nếu ai đó đổi từ vựng ngược lại.
"""
from __future__ import annotations

import time
import uuid

import pytest

from backend.app import service_production_queue as queue


def _shot(store, item_id, index, *, video=True):
    shot_id = f"sh_{uuid.uuid4().hex[:8]}"
    store.execute(
        "INSERT INTO shots (id, item_id, index_num, narration, status, video_hash,"
        " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
        (shot_id, item_id, index, "narration", "generated",
         "hash" if video else None, time.time(), time.time()),
    )
    return shot_id


def _review(store, item_id, index, verdict, reviewer="judge-1", stale=0):
    shot = store.query_one(
        "SELECT id, video_hash FROM shots WHERE item_id=? AND index_num=?",
        (item_id, index))
    store.execute(
        "INSERT INTO shot_reviews (id, item_id, shot_id, shot_index, video_hash,"
        " video_version, reviewer, defect_codes_json, verdict, score, stale,"
        " created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (f"rev_{uuid.uuid4().hex[:8]}", item_id, shot["id"], index,
         shot["video_hash"] or "hash", 1, reviewer, "[]", verdict, 95.0, stale,
         time.time()),
    )


@pytest.fixture()
def job(store_fixture, make_item_fn):
    item_id = make_item_fn("queue-progress")
    queue.set_enabled(store_fixture, item_id, True, "test", force=True)
    yield item_id
    store_fixture.execute("DELETE FROM shot_reviews WHERE item_id=?", (item_id,))
    store_fixture.execute("DELETE FROM shots WHERE item_id=?", (item_id,))


def test_two_pass_votes_make_a_shot_green(job, store_fixture):
    _shot(store_fixture, job, 1)
    _review(store_fixture, job, 1, "pass", "judge-1")
    _review(store_fixture, job, 1, "pass", "judge-2")

    prog = queue._progress(store_fixture, job)

    assert prog["shots_green"] == 1, "đếm sai phiếu — sai từ vựng verdict"


def test_single_pass_is_not_green(job, store_fixture):
    _shot(store_fixture, job, 1)
    _review(store_fixture, job, 1, "pass", "judge-1")

    assert queue._progress(store_fixture, job)["shots_green"] == 0


def test_one_fail_blocks_green_even_with_two_passes(job, store_fixture):
    _shot(store_fixture, job, 1)
    _review(store_fixture, job, 1, "pass", "judge-1")
    _review(store_fixture, job, 1, "pass", "judge-2")
    _review(store_fixture, job, 1, "fail", "judge-3")

    assert queue._progress(store_fixture, job)["shots_green"] == 0


def test_stale_votes_do_not_count(job, store_fixture):
    _shot(store_fixture, job, 1)
    _review(store_fixture, job, 1, "pass", "judge-1", stale=1)
    _review(store_fixture, job, 1, "pass", "judge-2", stale=1)

    assert queue._progress(store_fixture, job)["shots_green"] == 0


def test_job_completes_and_queue_row_closes(job, store_fixture):
    """Đích cuối: job xong thì `finish_if_done` phải đóng dòng hàng đợi.

    Đây là thứ đã không bao giờ xảy ra trên prod: dòng của ISS vẫn
    `enabled=1, finished_at=None` dù item đã completed.
    """
    _shot(store_fixture, job, 1)
    _shot(store_fixture, job, 2)
    for idx in (1, 2):
        _review(store_fixture, job, idx, "pass", "judge-1")
        _review(store_fixture, job, idx, "pass", "judge-2")

    snap = queue.snapshot(store_fixture, job)
    assert snap["shots_green"] == 2
    assert snap["complete"] is True

    assert queue.finish_if_done(store_fixture, job) is True
    row = store_fixture.query_one(
        "SELECT finished_at FROM production_queue WHERE item_id=?", (job,))
    assert row["finished_at"] is not None
