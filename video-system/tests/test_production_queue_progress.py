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

from backend.app import service_blind_gate as bg
from backend.app import service_production_queue as queue


def _shot(store, item_id, index, *, video=True, video_hash=None):
    shot_id = f"sh_{uuid.uuid4().hex[:8]}"
    store.execute(
        "INSERT INTO shots (id, item_id, index_num, narration, status, video_hash,"
        " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
        (shot_id, item_id, index, "narration", "generated",
         video_hash or ("hash" if video else None), time.time(), time.time()),
    )
    return shot_id


def _review(store, item_id, index, verdict, reviewer="judge-1", stale=0,
            video_hash=None):
    shot = store.query_one(
        "SELECT id, video_hash FROM shots WHERE item_id=? AND index_num=?",
        (item_id, index))
    store.execute(
        "INSERT INTO shot_reviews (id, item_id, shot_id, shot_index, video_hash,"
        " video_version, reviewer, defect_codes_json, verdict, score, stale,"
        " created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (f"rev_{uuid.uuid4().hex[:8]}", item_id, shot["id"], index,
         video_hash or shot["video_hash"] or "hash", 1, reviewer, "[]", verdict,
         95.0, stale, time.time()),
    )


def _gate(store, item_id, seq, sha, status="passed", verdict="pass", score=95):
    """Một dòng Unified Blind Gate cho clip `sha`."""
    bg._ensure(store)  # bảng được tạo lười, y như trên prod
    tid = f"bgt_{uuid.uuid4().hex[:8]}"
    store.execute(
        "INSERT INTO blind_gate_tasks (task_id,item_id,artifact_kind,artifact_seq,"
        "narration,must_show_json,must_not_show_json,rubric,need_judges,status,"
        "final_score,final_verdict,created_at,artifact_sha) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (tid, item_id, "clip", seq, "n", "[]", "[]", "RUBRIC_100@v1", 2,
         status, score, verdict, time.time(), sha),
    )
    return tid


@pytest.fixture()
def job(store_fixture, make_item_fn):
    item_id = make_item_fn("queue-progress")
    queue.set_enabled(store_fixture, item_id, True, "test", force=True)
    yield item_id
    store_fixture.execute("DELETE FROM shot_reviews WHERE item_id=?", (item_id,))
    # Bảng có thể chưa được `_ensure` tạo (test không đụng tới blind gate).
    try:
        store_fixture.execute("DELETE FROM blind_gate_tasks WHERE item_id=?", (item_id,))
    except Exception:  # noqa: BLE001
        pass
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


# ---------------------------------------------------------------------------
# Cửa duyệt thứ HAI: Unified Blind Gate.
#
# `service_blind_gate._approve_clip` đặt `board_status='green'` mà không ghi
# phiếu nào vào `shot_reviews`. Bộ đếm cũ chỉ đọc `shot_reviews`, nên clip do
# blind gate chốt là "xanh trên board, 0 phiếu trong sổ" — và vì board xanh nên
# bucket `waiting_review` cũng không giao lại cho ai. Shot kẹt vĩnh viễn.
#
# Đây đúng hình dạng của ISS shot#5 trên prod: clip seq 164 sha 3ab75803…,
# gate `passed` 92/92 với 2 judge, `shot_reviews` trống.
# ---------------------------------------------------------------------------


def test_blind_gate_pass_makes_a_shot_green_without_any_vote(job, store_fixture):
    """Cửa 2 phải được tính. Không có test này thì ISS không bao giờ đóng."""
    _shot(store_fixture, job, 1, video_hash="sha-gate")
    _gate(store_fixture, job, seq=164, sha="sha-gate", status="passed")

    assert queue._progress(store_fixture, job)["shots_green"] == 1


def test_blind_gate_failed_does_not_make_a_shot_green(job, store_fixture):
    _shot(store_fixture, job, 1, video_hash="sha-gate")
    _gate(store_fixture, job, seq=1, sha="sha-gate", status="failed", verdict="fail")

    assert queue._progress(store_fixture, job)["shots_green"] == 0


def test_blind_gate_void_does_not_make_a_shot_green(job, store_fixture):
    """`void` = gate đã bị huỷ, không phải phán quyết."""
    _shot(store_fixture, job, 1, video_hash="sha-gate")
    _gate(store_fixture, job, seq=1, sha="sha-gate", status="void", verdict=None)

    assert queue._progress(store_fixture, job)["shots_green"] == 0


def test_blind_gate_pass_on_ANOTHER_hash_does_not_count(job, store_fixture):
    """Gate pass cho bản cũ không được chốt bản mới.

    Shot đã upload lại (hash đổi) — phán quyết cũ không còn nói gì về clip mới.
    """
    _shot(store_fixture, job, 1, video_hash="sha-new")
    _gate(store_fixture, job, seq=1, sha="sha-old", status="passed")

    assert queue._progress(store_fixture, job)["shots_green"] == 0


def test_votes_for_an_OLD_hash_do_not_count_even_when_not_marked_stale(job, store_fixture):
    """Hai phiếu pass nhưng cho hash cũ ⇒ không xanh.

    `record_board_upload` có đánh `stale=1`, nhưng đừng phụ thuộc vào việc đó:
    một đường ghi nào quên đánh dấu thì bộ đếm vẫn phải đúng.
    """
    _shot(store_fixture, job, 1, video_hash="sha-new")
    _review(store_fixture, job, 1, "pass", "judge-1", stale=0, video_hash="sha-old")
    _review(store_fixture, job, 1, "pass", "judge-2", stale=0, video_hash="sha-old")

    assert queue._progress(store_fixture, job)["shots_green"] == 0


def test_job_closes_when_the_LAST_shot_was_closed_by_the_gate(job, store_fixture):
    """Đúng hình dạng ISS: 81 shot có phiếu, shot cuối chỉ có gate pass.

    Trước khi sửa: `shots_green=81`, `total=82`, `complete=False` ⇒
    `finish_if_done` không bao giờ đóng dòng hàng đợi.
    """
    _shot(store_fixture, job, 1, video_hash="sha-1")
    _shot(store_fixture, job, 2, video_hash="sha-2")
    _review(store_fixture, job, 1, "pass", "judge-1")
    _review(store_fixture, job, 1, "pass", "judge-2")
    _review(store_fixture, job, 2, "pass", "judge-1")
    _review(store_fixture, job, 2, "pass", "judge-2")
    # Shot 3: không ai bỏ phiếu, chỉ có blind gate chốt.
    _shot(store_fixture, job, 3, video_hash="sha-3")
    _gate(store_fixture, job, seq=164, sha="sha-3", status="passed")

    snap = queue.snapshot(store_fixture, job)
    assert snap["shots_green"] == 3
    assert snap["complete"] is True
    assert queue.finish_if_done(store_fixture, job) is True
    row = store_fixture.query_one(
        "SELECT finished_at FROM production_queue WHERE item_id=?", (job,))
    assert row["finished_at"] is not None


def test_gate_and_votes_do_not_double_count_one_shot(job, store_fixture):
    """Một shot có cả phiếu lẫn gate pass vẫn là MỘT shot xanh."""
    _shot(store_fixture, job, 1, video_hash="sha-1")
    _review(store_fixture, job, 1, "pass", "judge-1")
    _review(store_fixture, job, 1, "pass", "judge-2")
    _gate(store_fixture, job, seq=1, sha="sha-1", status="passed")

    assert queue._progress(store_fixture, job)["shots_green"] == 1


def test_shot_without_a_clip_is_never_green(job, store_fixture):
    """Chưa có clip thì không cửa nào chốt được — kể cả có gate pass mồ côi."""
    _shot(store_fixture, job, 1, video=False)
    _gate(store_fixture, job, seq=1, sha="hash", status="passed")

    prog = queue._progress(store_fixture, job)
    assert prog["shots_green"] == 0
    assert prog["total_shots"] == 1


def test_progress_survives_a_db_without_the_gate_table(tmp_path):
    """DB chưa từng chấm mù ⇒ KHÔNG có bảng `blind_gate_tasks`.

    `_SCHEMA` không tạo bảng đó; `_ensure` mới tạo. Nếu `_progress` tham chiếu
    thẳng thì mọi lời gọi `snapshot`/`queue`/`finish_if_done` trên một DB như
    vậy sẽ ném `OperationalError` — hàng đợi sập vì một tính năng chưa dùng.
    """
    from pathlib import Path

    from backend.app.store import SQLiteStore

    fresh = SQLiteStore(Path(tmp_path) / "no_gate.db")
    assert queue._has_table(fresh, "blind_gate_tasks") is False

    fresh.execute(
        "INSERT INTO shots (id, item_id, index_num, narration, status, video_hash,"
        " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
        ("sh_x", "itm_x", 1, "n", "generated", "h", time.time(), time.time()))
    fresh.execute(
        "INSERT INTO shot_reviews (id, item_id, shot_id, shot_index, video_hash,"
        " video_version, reviewer, defect_codes_json, verdict, score, stale,"
        " created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        ("rv_x1", "itm_x", "sh_x", 1, "h", 1, "j1", "[]", "pass", 95.0, 0,
         time.time()))
    fresh.execute(
        "INSERT INTO shot_reviews (id, item_id, shot_id, shot_index, video_hash,"
        " video_version, reviewer, defect_codes_json, verdict, score, stale,"
        " created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        ("rv_x2", "itm_x", "sh_x", 1, "h", 1, "j2", "[]", "pass", 95.0, 0,
         time.time()))

    # Không ném, và vẫn đếm đúng bằng cửa phiếu.
    assert queue._progress(fresh, "itm_x")["shots_green"] == 1
