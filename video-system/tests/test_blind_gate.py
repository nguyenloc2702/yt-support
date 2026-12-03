"""Blind gate 95: giao task mù, chặn self-judge, lấy min, xử lý bất đồng."""
from __future__ import annotations

import pytest

from backend.app import service_blind_gate as bg
from backend.app.store import SQLiteStore


@pytest.fixture()
def store(tmp_path):
    return SQLiteStore(tmp_path / "blind_gate.db")


def _task(store, generator="muse-01"):
    return bg.create_task(store, {
        "item_id": "itm_test",
        "artifact_kind": "keyframe",
        "artifact_seq": 1,
        "generator": generator,
        "narration": "This one goes up empty.",
        "must_show": ["empty capsule", "empty seats"],
        "must_not_show": ["astronaut", "text"],
        "duration_sec": None,
    }, "owner")


def _score(total=98, evidence="Capsule has empty seats visible through the window."):
    base = 100 - total
    return {
        "fidelity": 30 - min(base, 10),
        "specificity": 20,
        "continuity": 20 - max(base - 10, 0),
        "readability": 15,
        "craft": 15 - max(base - 10, 0),
        "evidence": evidence,
    }


def test_next_task_is_blind_and_skips_generator(store):
    task = _task(store)
    tid = task["task_id"]
    assert bg.next_task(store, "muse-01")["task"] is None  # self-judge
    payload = bg.next_task(store, "muse-02")["task"]
    assert payload["task_id"] == tid
    assert set(payload["must_show"]) == {"empty capsule", "empty seats"}
    for leaked in ("item_id", "artifact_seq", "generator", "visual_prompt", "prompt_used"):
        assert leaked not in payload
    assert payload["artifact_url"] == f"/api/v1/blind-gate/tasks/{tid}/artifact"


def test_three_scores_take_min_and_close(store):
    tid = _task(store)["task_id"]
    bg.submit_score(store, tid, "muse-02", _score(98))
    bg.submit_score(store, tid, "muse-03", _score(99))
    out = bg.submit_score(store, tid, "muse-04", _score(97))
    assert out["status"] == "passed"
    assert out["judges_submitted"] == 3
    res = bg.result(store, tid)
    assert res["final_score"] == 97
    assert res["final_verdict"] == "pass"
    assert len(res["scores"]) == 3


def test_self_judge_and_duplicate_rejected(store):
    tid = _task(store)["task_id"]
    with pytest.raises(bg.GateError) as e:
        bg.submit_score(store, tid, "muse-01", _score())
    assert e.value.code == "self_judge_forbidden"
    bg.submit_score(store, tid, "muse-02", _score())
    with pytest.raises(bg.GateError) as e:
        bg.submit_score(store, tid, "muse-02", _score())
    assert e.value.code == "already_scored"


def test_disagreement_adds_two_judges(store):
    tid = _task(store)["task_id"]
    bg.submit_score(store, tid, "muse-02", _score(88))
    bg.submit_score(store, tid, "muse-03", _score(100))
    out = bg.submit_score(store, tid, "muse-04", _score(100))
    assert out["need_judges"] == 5
    assert out["status"] == "open"


def test_hard_fail_forces_zero(store):
    tid = _task(store)["task_id"]
    body = _score(99)
    body.update({"hard_fail": True, "hard_fail_reason": "astronaut visible in cockpit"})
    out = bg.submit_score(store, tid, "muse-02", body)
    assert out["received"]["total"] == 0
    assert out["received"]["verdict"] == "fail"
