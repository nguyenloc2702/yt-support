"""Lease claim: cấp MỘT lần, poll lại không gia hạn.

Bug gốc: cả sáu chỗ cấp claim đều CAS với `OR <x>_claimed_by = ?`, nên chính
người đang giữ luôn thắng lại và mỗi lần thắng lại ghi `lease_until = now +
lease`. Agent poll 20 giây/lần ⇒ lease bị đẩy ra vô hạn, việc bị ghim vĩnh viễn.

Đo trên prod 2026-12-13: `muse-01` giữ `sig_6d3816cd4e5a`, `muse-05` giữ
`sig_0075a1d4cd53`, mỗi lần `GET /api/v1/work/next` lại +30 phút.

Test ở đây phải ĐỎ nếu bỏ bản sửa: đó là tiêu chí duy nhất đáng tin, vì bản sửa
này không làm thay đổi hành vi nào khác ngoài con số `claim_lease_until`.
"""
from __future__ import annotations

import time
import uuid

import pytest

from backend.app import service_lease
from backend.app import service_script_factory as factory
from backend.app.main import board


def _job(store, *, stage="needs_script", claimed_by=None, lease=None):
    job_id = f"sfj_{uuid.uuid4().hex[:8]}"
    store.execute(
        "INSERT INTO script_factory_jobs (id, proposal_id, title, style_profile,"
        " language, target_seconds, stage, claimed_by, claim_lease_until,"
        " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (job_id, f"prop_{uuid.uuid4().hex[:8]}", "Lease test", "3d_exploded", "en",
         900.0, stage, claimed_by, lease, time.time(), time.time()),
    )
    return job_id


def _signal(store, *, claimed_by=None, lease=None, priority=9.0):
    sig_id = f"sig_{uuid.uuid4().hex[:8]}"
    store.execute(
        "INSERT INTO topic_signals (id, source_kind, source_name, title, title_norm,"
        " url, style_profile, status, claimed_by, claim_lease_until, created_at,"
        " updated_at, priority_score) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (sig_id, "rss", "test", "Signal lease", "signal lease",
         "https://example.test/l", "3d_exploded", "new", claimed_by, lease,
         time.time(), time.time(), priority),
    )
    return sig_id


def _lease_of(store, table, row_id):
    return store.query_one(
        f"SELECT claim_lease_until AS lu FROM {table} WHERE id=?", (row_id,))["lu"]


@pytest.fixture()
def clean(store_fixture):
    factory.ensure(store_fixture)

    def wipe():
        for sql in ("DELETE FROM script_factory_jobs", "DELETE FROM topic_signals"):
            store_fixture.execute(sql)
    wipe()
    yield store_fixture
    wipe()


# --------------------------------------------------------------------------- #
# factory job
# --------------------------------------------------------------------------- #
def test_factory_job_lease_does_not_extend_on_poll(clean):
    """Cắm sẵn lease +100s rồi poll: lease phải Y NGUYÊN +100s.

    Không được so hai lần gọi liên tiếp với nhau — chúng cách nhau vài ms nên
    `now+1800` của lần hai vẫn "xấp xỉ" lần đầu, test sẽ xanh dù bug còn nguyên.
    Phải cắm một mốc xa, vì bản sửa cũ ghi đè thành now+1800.
    """
    planted = time.time() + 100
    job_id = _job(clean, claimed_by="muse-1", lease=planted)

    lease = factory._try_claim_job(clean, job_id, "muse-1")

    assert lease == pytest.approx(planted, abs=1.0), f"lease bị ghi đè: {lease} != {planted}"
    assert _lease_of(clean, "script_factory_jobs", job_id) == pytest.approx(planted, abs=1.0)


def test_factory_job_lease_reissued_after_expiry(clean):
    now = time.time()
    job_id = _job(clean, claimed_by="muse-1", lease=now - 1)

    lease = factory._try_claim_job(clean, job_id, "muse-1")

    assert lease is not None and lease > now
    assert _lease_of(clean, "script_factory_jobs", job_id) == pytest.approx(lease, abs=1.0)


def test_factory_job_other_caller_still_blocked(clean):
    now = time.time()
    job_id = _job(clean, claimed_by="muse-1", lease=now + 600)

    assert factory._try_claim_job(clean, job_id, "muse-2") is None


# --------------------------------------------------------------------------- #
# signal (đường work/next → signal_pitch)
# --------------------------------------------------------------------------- #
def test_signal_pitch_lease_does_not_extend_on_poll(clean):
    """Cùng lý do với test factory job: phải cắm mốc xa mới bắt được bug."""
    planted = time.time() + 100
    sig_id = _signal(clean, claimed_by="muse-1", lease=planted)

    task = factory.next_factory_task(clean, "muse-1")

    assert task and task["reason"] == "signal_pitch"
    assert task["script_factory"]["signal"]["id"] == sig_id
    assert task["claim_lease_until"] == pytest.approx(planted, abs=1.0), \
        "poll lại đã đẩy hạn ra — signal bị ghim vĩnh viễn"
    assert _lease_of(clean, "topic_signals", sig_id) == pytest.approx(planted, abs=1.0)


def test_signal_pitch_lease_reissued_after_expiry(clean):
    now = time.time()
    sig_id = _signal(clean, claimed_by="muse-1", lease=now - 1)

    task = factory.next_factory_task(clean, "muse-1")

    assert task["reason"] == "signal_pitch"
    assert task["claim_lease_until"] > now
    assert _lease_of(clean, "topic_signals", sig_id) == pytest.approx(
        task["claim_lease_until"])


def test_signal_held_by_other_muse_is_not_handed_out(clean):
    now = time.time()
    _signal(clean, claimed_by="muse-1", lease=now + 600)

    assert factory.next_factory_task(clean, "muse-2") is None


# --------------------------------------------------------------------------- #
# shot
# --------------------------------------------------------------------------- #
def test_shot_gen_claim_does_not_extend_on_poll(clean, make_item_fn):
    item_id = make_item_fn("lease-shot")
    clean.execute(
        "INSERT INTO shots (id, item_id, index_num, narration, status, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (f"sh_{uuid.uuid4().hex[:8]}", item_id, 1, "narration", "todo",
         time.time(), time.time()),
    )
    shot = clean.query_one(
        "SELECT * FROM shots WHERE item_id=? ORDER BY index_num LIMIT 1", (item_id,))
    planted = time.time() + 100
    clean.execute("UPDATE shots SET claimed_by='muse-1', claim_lease_until=? WHERE id=?",
                  (planted, shot["id"]))
    shot = clean.query_one("SELECT * FROM shots WHERE id=?", (shot["id"],))

    lease = board._try_gen_claim(shot, "muse-1")

    assert lease == pytest.approx(planted, abs=1.0), "poll lại đã gia hạn lease của shot"
    assert _lease_of(clean, "shots", shot["id"]) == pytest.approx(planted, abs=1.0)


# --------------------------------------------------------------------------- #
# danh sách trắng
# --------------------------------------------------------------------------- #
def test_held_lease_rejects_unknown_table(clean):
    """Tên bảng đi thẳng vào SQL — chỉ nhận danh sách trắng."""
    with pytest.raises(ValueError):
        service_lease.held_lease(clean, "items; DROP TABLE shots", "x",
                                 "claimed_by", "claim_lease_until", "muse-1", 0.0)
