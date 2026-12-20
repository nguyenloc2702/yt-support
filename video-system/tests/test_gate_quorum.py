"""Quorum cho hard_fail (>= 2 phiếu) và chốt sớm task cổng bằng 2 phiếu."""
from __future__ import annotations

import time


def _task(store, task_id="bgt_q_1", need=3, threshold=92, age_sec=0.0, item_id="itm_q"):
    store.execute(
        "INSERT OR REPLACE INTO blind_gate_tasks (task_id,item_id,artifact_kind,artifact_seq,"
        "narration,must_show_json,must_not_show_json,rubric,need_judges,status,created_by,"
        "created_at,threshold) VALUES (?,?,'keyframe',1,'n','[]','[]',"
        "'RUBRIC_100@v1',?,'open','t',?,?)",
        (task_id, item_id, need, time.time() - age_sec, threshold))


def _v2_item(store, item_id):
    now = time.time()
    store.execute(
        "INSERT OR REPLACE INTO items (id,title,type,status,language,created_at,updated_at) "
        "VALUES (?,?,'todo','todo','en',?,?)", (item_id, "quorum job", now, now))
    store.execute("UPDATE items SET pipeline_version=2 WHERE id=?", (item_id,))


def _body(total=95, hard_fail=False):
    over = 100 - total
    fidelity = max(0, 30 - over)
    specificity = 20 if fidelity > 0 else 20 + fidelity
    body = {
        "fidelity": fidelity, "specificity": min(20, specificity),
        "continuity": 20, "readability": 15, "craft": 15,
        "evidence": "nhin thay vat the trong khung hinh ro rang",
        "fix_instruction": "Thieu chi tiet neo chinh trong khung hinh, can ve ro vat the chinh.",
        "style_verdict": "matte",
    }
    if hard_fail:
        body.update({"hard_fail": True, "hard_fail_reason": "WRONG_SUBJECT: sai vat the"})
    return body


def test_single_hard_fail_is_outvoted_by_two_clean_votes(store_fixture):
    from backend.app import service_blind_gate as bg

    bg._ensure(store_fixture)
    _task(store_fixture, "bgt_q_outvoted")
    bg.submit_score(store_fixture, "bgt_q_outvoted", "muse-a", _body(hard_fail=True))
    row = store_fixture.query_one(
        "SELECT status FROM blind_gate_tasks WHERE task_id='bgt_q_outvoted'")
    assert row["status"] == "open", "1 phiếu hard_fail lẻ không được chốt task"

    bg.submit_score(store_fixture, "bgt_q_outvoted", "muse-b", _body(90))
    bg.submit_score(store_fixture, "bgt_q_outvoted", "muse-c", _body(94))
    row = store_fixture.query_one(
        "SELECT status, final_score FROM blind_gate_tasks WHERE task_id='bgt_q_outvoted'")
    assert row["status"] == "passed", row
    assert row["final_score"] == 92, "trung bình chỉ tính 2 phiếu sạch: (90+94)/2"


def test_two_hard_fails_close_task_immediately(store_fixture):
    from backend.app import service_blind_gate as bg

    bg._ensure(store_fixture)
    _task(store_fixture, "bgt_q_two_hf")
    bg.submit_score(store_fixture, "bgt_q_two_hf", "muse-a", _body(hard_fail=True))
    bg.submit_score(store_fixture, "bgt_q_two_hf", "muse-b", _body(hard_fail=True))
    row = store_fixture.query_one(
        "SELECT status, final_score, final_verdict FROM blind_gate_tasks WHERE task_id='bgt_q_two_hf'")
    assert row["status"] == "failed"
    assert row["final_score"] == 0
    assert row["final_verdict"] == "fail"


def test_early_fail_ignores_lone_hard_fail_vote(store_fixture):
    """hard_fail lẻ bị bỏ, chỉ còn phiếu sạch: 80 + tối đa 100 = 90 < 92 → fail sớm."""
    from backend.app import service_blind_gate as bg

    bg._ensure(store_fixture)
    _v2_item(store_fixture, "itm_q_early")
    _task(store_fixture, "bgt_q_early", item_id="itm_q_early")
    bg.submit_score(store_fixture, "bgt_q_early", "muse-a", _body(hard_fail=True))
    bg.submit_score(store_fixture, "bgt_q_early", "muse-b", _body(80))
    row = store_fixture.query_one(
        "SELECT status, final_score FROM blind_gate_tasks WHERE task_id='bgt_q_early'")
    assert row["status"] == "failed"
    assert row["final_score"] == 80


def _online(store, *identities):
    for who in identities:
        store.execute(
            "INSERT OR REPLACE INTO muse_presence (identity,state,item_id,shot_index,note,last_seen) "
            "VALUES (?,'working',NULL,NULL,NULL,?)", (who, time.time()))


def test_two_votes_settle_after_timeout_even_when_judges_online(store_fixture):
    from backend.app import service_blind_gate as bg

    bg._ensure(store_fixture)
    _online(store_fixture, "muse-a", "muse-b", "muse-c", "muse-d")
    _task(store_fixture, "bgt_q_slow", age_sec=700)
    bg.submit_score(store_fixture, "bgt_q_slow", "muse-a", _body(93))
    bg.submit_score(store_fixture, "bgt_q_slow", "muse-b", _body(93))
    assert bg.settle_stale_open_tasks(store_fixture) >= 1
    row = store_fixture.query_one(
        "SELECT status, final_score FROM blind_gate_tasks WHERE task_id='bgt_q_slow'")
    assert row["status"] == "passed"
    assert row["final_score"] == 93


def test_two_votes_do_not_settle_fresh_task(store_fixture):
    from backend.app import service_blind_gate as bg

    bg._ensure(store_fixture)
    _online(store_fixture, "muse-a", "muse-b", "muse-c", "muse-d")
    _task(store_fixture, "bgt_q_fresh", age_sec=5)
    bg.submit_score(store_fixture, "bgt_q_fresh", "muse-a", _body(93))
    bg.submit_score(store_fixture, "bgt_q_fresh", "muse-b", _body(93))
    bg.settle_stale_open_tasks(store_fixture)
    row = store_fixture.query_one(
        "SELECT status FROM blind_gate_tasks WHERE task_id='bgt_q_fresh'")
    assert row["status"] == "open", "task còn mới thì vẫn chờ phiếu thứ ba"
