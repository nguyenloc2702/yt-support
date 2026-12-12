"""Tests for non-blocking blind A/B shadow prompt pilot."""
from __future__ import annotations

import pytest

from backend.app import service_shadow_prompt as sp
from backend.app.store import SQLiteStore


@pytest.fixture()
def store(tmp_path):
    s = SQLiteStore(tmp_path / "shadow.db")
    s.execute(
        "INSERT INTO items (id,title,type,status,style_lock_version) "
        "VALUES ('itm_s','ISS Shadow','long_video','todo','3d_exploded')"
    )
    s.execute(
        "INSERT INTO shots (id,item_id,index_num,status,shot_type,narration,visual_prompt,"
        "audio_start_sec,audio_end_sec) VALUES "
        "('s1','itm_s',1,'pending','scene','Previous line.','Orig prompt 1.',0.0,5.0),"
        "('s2','itm_s',2,'pending','scene','Capsule undocks from ISS.',"
        "'SECRET_ORIGINAL_PROMPT_SHOULD_NOT_LEAK',5.0,15.0),"
        "('s3','itm_s',3,'pending','scene','Next line.','Orig prompt 3.',15.0,22.0)"
    )
    return s


def test_shadow_prompt_blind_draft_review_cooldown_and_isolation(store):
    seeded = sp.seed_item(store, "itm_s", [2, 99])
    assert len(seeded["created"]) == 1
    assert seeded["skipped"] == [99]
    tid = seeded["created"][0]["task_id"]

    # 1. Dispatch draft to muse-01 (does NOT leak original visual_prompt)
    d = sp.next_task(store, "muse-01")
    assert d is not None
    assert d["reason"] == "shadow_prompt_draft"
    p = d["payload"]
    assert p["mode"] == "draft"
    assert p["prev_narration"] == "Previous line."
    assert p["next_narration"] == "Next line."
    assert "SECRET_ORIGINAL_PROMPT_SHOULD_NOT_LEAK" not in str(p)

    # 2. MAX_ACTIVE_GLOBAL = 1 blocks muse-02 while muse-01 holds lease
    assert sp.next_task(store, "muse-02") is None

    # 3. muse-01 submits draft -> transitions to needs_review, clears lease
    out = sp.submit_draft(store, tid, "muse-01", {
        "visual_prompt": "Stylized 3D animated film still... Dragon capsule undocking from ISS.",
        "motion_prompt": "Capsule drifts smoothly backward firing cold gas thrusters.",
    })
    assert out["status"] == "needs_review"

    # 4. Author cooldown + self-review forbidden
    assert sp.next_task(store, "muse-01") is None
    with pytest.raises(sp.ShadowPromptError) as exc:
        sp.submit_review(store, tid, "muse-01", {
            "score_a": 95, "score_b": 80, "preferred": "A", "reason": "self test",
        })
    assert exc.value.code == "self_review"

    # 5. muse-02 gets blind review (cannot tell which is muse vs original except A/B)
    r1 = sp.next_task(store, "muse-02")
    assert r1 is not None
    assert r1["reason"] == "shadow_prompt_review"
    rp1 = r1["payload"]
    assert rp1["mode"] == "review"
    assert {rp1["prompt_a"], rp1["prompt_b"]} == {
        "Stylized 3D animated film still... Dragon capsule undocking from ISS.\n"
        "Animation: Capsule drifts smoothly backward firing cold gas thrusters.",
        "SECRET_ORIGINAL_PROMPT_SHOULD_NOT_LEAK",
    }

    # Global concurrency cap blocks muse-03 while muse-02 holds review lease
    assert sp.next_task(store, "muse-03") is None

    # Submit review 1 favoring muse's prompt
    a_is_muse_2 = sp._a_is_muse(tid, "muse-02")
    res1 = sp.submit_review(store, tid, "muse-02", {
        "score_a": 94 if a_is_muse_2 else 82,
        "score_b": 82 if a_is_muse_2 else 94,
        "preferred": "A" if a_is_muse_2 else "B",
        "reason": "Muse prompt includes explicit thruster motion and matches narration.",
    })
    assert res1["status"] == "needs_review"

    # Cooldown prevents muse-02 from immediately reviewing again
    assert sp.next_task(store, "muse-02") is None

    # 6. muse-03 gets 2nd blind review and closes task
    r2 = sp.next_task(store, "muse-03")
    assert r2 is not None
    a_is_muse_3 = sp._a_is_muse(tid, "muse-03")
    res2 = sp.submit_review(store, tid, "muse-03", {
        "score_a": 92 if a_is_muse_3 else 84,
        "score_b": 84 if a_is_muse_3 else 92,
        "preferred": "A" if a_is_muse_3 else "B",
        "reason": "Clear subject action and zero Ken Burns.",
    })
    assert res2["status"] == "done"

    # 7. Report shows Muse win and real shots.visual_prompt remained untouched
    rep = sp.report(store, "itm_s")
    assert rep["summary"]["done"] == 1
    assert rep["summary"]["muse_wins"] == 1
    assert rep["summary"]["avg_muse_score"] == 93.0
    assert rep["summary"]["avg_orig_score"] == 83.0
    shot_row = store.query_one("SELECT visual_prompt FROM shots WHERE item_id='itm_s' AND index_num=2")
    assert shot_row["visual_prompt"] == "SECRET_ORIGINAL_PROMPT_SHOULD_NOT_LEAK"
