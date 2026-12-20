"""Calibration (bộ mẫu chuẩn + hiệu chỉnh lệch) và đếm owner override."""
from __future__ import annotations

import time


def _anchor(store, i, score=92):
    store.execute(
        "INSERT OR REPLACE INTO gate_anchors (anchor_id,n,task_id,score,hard_fail,created_at) "
        "VALUES (?,?,?,?,0,?)", (f"anc_{i}", i, f"bgt_anc_{i}", score, time.time()))


def _task(store, task_id="bgt_cal_1", need=1, threshold=92):
    store.execute(
        "INSERT OR REPLACE INTO blind_gate_tasks (task_id,item_id,artifact_kind,artifact_seq,"
        "narration,must_show_json,must_not_show_json,rubric,need_judges,status,created_by,"
        "created_at,threshold) VALUES (?,'itm_cal','keyframe',1,'n','[]','[]',"
        "'RUBRIC_100@v1',?,'open','t',?,?)",
        (task_id, need, time.time(), threshold))


def _score(store, task_id, judge, total):
    from backend.app import service_blind_gate as bg
    body = {
        "fidelity": min(30, total), "specificity": 20, "continuity": 20,
        "readability": 15, "craft": 15, "evidence": "nhin thay vat the trong khung hinh",
        "style_verdict": "matte",
        "fix_instruction": "Thieu chi tiet neo chinh trong khung hinh, can ve ro vat the chinh.",
    }
    # dua tong ve dung `total` mong muon bang cach ha fidelity
    over = 100 - total
    body["fidelity"] = 30 - over
    if body["fidelity"] < 0:
        body["specificity"] = 20 + body["fidelity"]
        body["fidelity"] = 0
    bg.submit_score(store, task_id, judge, body)


def test_anchor_bias_needs_min_anchors(store_fixture):
    from backend.app import service_blind_gate as bg

    bg._ensure(store_fixture)
    store_fixture.execute("DELETE FROM gate_anchor_scores")
    store_fixture.execute("DELETE FROM gate_anchors")
    for i in range(1, 10):
        _anchor(store_fixture, i, 92)
    for i in range(1, 10):
        store_fixture.execute(
            "INSERT OR REPLACE INTO gate_anchor_scores (judge,anchor_id,total,hard_fail,created_at) "
            "VALUES ('muse-cal',?,?,0,?)", (f"anc_{i}", 82, time.time()))
    assert bg.anchor_bias(store_fixture, "muse-cal") is None, "9 mẫu < ANCHOR_MIN=10 chưa đủ tin cậy"

    _anchor(store_fixture, 10, 92)
    store_fixture.execute(
        "INSERT OR REPLACE INTO gate_anchor_scores (judge,anchor_id,total,hard_fail,created_at) "
        "VALUES ('muse-cal','anc_10',82,0,?)", (time.time(),))
    assert bg.anchor_bias(store_fixture, "muse-cal") == -10.0


def test_calibrated_total_lifts_strict_judge(store_fixture):
    from backend.app import service_blind_gate as bg

    bg._ensure(store_fixture)
    store_fixture.execute("DELETE FROM gate_anchor_scores")
    store_fixture.execute("DELETE FROM gate_anchors")
    for i in range(1, 11):
        _anchor(store_fixture, i, 92)
        store_fixture.execute(
            "INSERT OR REPLACE INTO gate_anchor_scores (judge,anchor_id,total,hard_fail,created_at) "
            "VALUES ('muse-strict',?,?,0,?)", (f"anc_{i}", 82, time.time()))
    _task(store_fixture, "bgt_cal_strict")
    _score(store_fixture, "bgt_cal_strict", "muse-strict", 88)
    row = store_fixture.query_one(
        "SELECT status, final_score FROM blind_gate_tasks WHERE task_id='bgt_cal_strict'")
    # 88 - (-10) = 98 >= 92
    assert row["status"] == "passed", row
    assert row["final_score"] == 98


def test_uncalibrated_judge_keeps_raw_score(store_fixture):
    from backend.app import service_blind_gate as bg

    bg._ensure(store_fixture)
    _task(store_fixture, "bgt_cal_raw")
    _score(store_fixture, "bgt_cal_raw", "muse-nocal", 88)
    row = store_fixture.query_one(
        "SELECT status, final_score FROM blind_gate_tasks WHERE task_id='bgt_cal_raw'")
    assert row["status"] == "failed"
    assert row["final_score"] == 88


def test_override_event_and_stats(store_fixture):
    from backend.app import service_blind_gate as bg

    bg._ensure(store_fixture)
    _task(store_fixture, "bgt_ovr_1", need=1)
    _score(store_fixture, "bgt_ovr_1", "muse-nocal", 60)
    # task da fail; owner chot lai bang close_task -> phai ghi event gate.override
    bg.close_task(store_fixture, "bgt_ovr_1", "fail", "owner")
    st = bg.override_stats(store_fixture, days=30)
    assert st["overrides"] >= 1
    assert st["rate"] > 0
    assert any(r["actor"] == "owner" for r in st["recent"])
