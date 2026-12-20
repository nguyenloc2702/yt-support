"""Tests for Component 2: Muse Prompt & Motion Authoring + 2-Judge Cross-Review."""
from __future__ import annotations

import pytest

from backend.app import service_prompt_authoring as pa
from backend.app import service_show_bible as sb
from backend.app.config import resolve_style_profile
from backend.app.store import SQLiteStore


@pytest.fixture()
def store(tmp_path):
    st = SQLiteStore(tmp_path / "prompt_auth.db")
    pa.ensure(st)
    sb.ensure(st)
    return st


def _seed_v2_item(store, item_id="itm_v2", style="3d_exploded"):
    store.execute(
        "INSERT INTO items (id,title,type,status,style_lock_version,pipeline_version) "
        "VALUES (?,'V2 Job','long_video','todo',?,2)",
        (item_id, style),
    )
    store.execute(
        "INSERT INTO shots (id,item_id,script_version,index_num,shot_type,narration,"
        "audio_start_sec,audio_end_sec,status,prompt_status) "
        "VALUES ('s1',?,1,1,'scene','The station weighs 420 tonnes and orbits Earth at 27,600 km/h.',"
        "0.0,10.0,'pending','needs_draft')",
        (item_id,),
    )
    sb.upsert(store, item_id, {
        "style_profile": style,
        "era_anchor": "2024 Low Earth Orbit",
        "chapters": [{"chapter_id": "c1", "title": "Intro", "shot_from": 1, "shot_to": 5, "palette": "deep orbital blue + amber"}],
        "cast_archetypes": ["semi-matte 3D astronauts"],
    })


def test_prompt_draft_validation_and_2judge_cross_review(store):
    _seed_v2_item(store)
    style_prefix = " ".join(resolve_style_profile("3d_exploded")["style_block"].split())

    # 1. Reject missing motion verb / Ken Burns only
    with pytest.raises(pa.PromptAuthoringError) as e_kb:
        pa.submit_prompt_draft(store, "itm_v2", 1, "muse-01", {
            "visual_prompt": style_prefix + " Exterior view of the orbital station in sunlight.",
            "motion_prompt": "Slow Ken Burns zoom only across a completely static frame.",
            "callout_spec": {"items": [{"kind": "stat_card", "value": "420", "unit": "TONNES", "label": "MASS"}]},
        })
    assert e_kb.value.code == "motion_prompt_static_or_ken_burns"

    # 2. Reject narration with numbers & empty callout_spec
    with pytest.raises(pa.PromptAuthoringError) as e_cs:
        pa.submit_prompt_draft(store, "itm_v2", 1, "muse-01", {
            "visual_prompt": style_prefix + " Exterior view of the orbital station rotating above Earth.",
            "motion_prompt": "Solar arrays slowly rotate while radiator panels glow and station drifts.",
        })
    assert e_cs.value.code == "callout_spec_required_for_numbers"

    # 3. Valid draft enters needs_review
    draft = pa.submit_prompt_draft(store, "itm_v2", 1, "muse-01", {
        "visual_prompt": style_prefix + " Cutaway view of the truss spinning slowly above Earth.",
        "motion_prompt": "Main truss rotates smoothly while thermal radiators expand and solar wings track sunlight.",
        "callout_spec": {
            "items": [
                {"kind": "stat_card", "value": "420", "unit": "TONNES", "label": "TOTAL MASS", "start_sec": 0.5, "end_sec": 3.5},
                {"kind": "stat_card", "value": "27,600", "unit": "KM/H", "label": "ORBITAL VELOCITY", "start_sec": 3.8, "end_sec": 7.2},
            ]
        },
    })
    assert draft["prompt_status"] == "needs_review"

    # 4. Self-review forbidden
    with pytest.raises(pa.PromptAuthoringError) as e_self:
        pa.submit_prompt_review(store, "itm_v2", 1, "muse-01", {
            "verdict": "approve",
            "checks": {k: True for k in pa.REQUIRED_CHECKS},
        })
    assert e_self.value.code == "self_review_forbidden"

    # 5. Reject pushes back to needs_revision & logs reason
    rej = pa.submit_prompt_review(store, "itm_v2", 1, "muse-02", {
        "verdict": "reject",
        "checks": {
            "matches_narration": True,
            "matches_reference": True,
            "real_animation_not_ken_burns": False,
            "fits_style_and_era": True,
        },
        "reason": "Truss shouldn't spin rapidly; animate docked Dragon thrusters firing smoothly instead.",
    })
    assert rej["prompt_status"] == "needs_revision"
    ctx = pa.get_prompt_context(store, "itm_v2", 1)
    assert "thrusters" in ctx["last_prompt_rejection"]["reason"]

    # 6. Revised draft approved by 2 distinct reviewers -> approved
    pa.submit_prompt_draft(store, "itm_v2", 1, "muse-03", {
        "visual_prompt": style_prefix + " Clean orbital profile of the station moving steadily over curved horizon.",
        "motion_prompt": "RCS thruster plumes pulse gently as solar wings tilt and station glides over cloud layer.",
        "callout_spec": {
            "items": [
                {"kind": "stat_card", "value": "27,600", "unit": "KM/H", "label": "ORBITAL VELOCITY", "start_sec": 0.5, "end_sec": 3.5},
                {"kind": "stat_card", "value": "420", "unit": "TONNES", "label": "TOTAL MASS", "start_sec": 3.8, "end_sec": 7.0},
            ]
        },
    })
    r1 = pa.submit_prompt_review(store, "itm_v2", 1, "muse-04", {
        "verdict": "approve",
        "checks": {k: True for k in pa.REQUIRED_CHECKS},
    })
    assert r1["prompt_status"] == "needs_review"
    r2 = pa.submit_prompt_review(store, "itm_v2", 1, "muse-05", {
        "verdict": "approve",
        "checks": {k: True for k in pa.REQUIRED_CHECKS},
    })
    assert r2["prompt_status"] == "approved"


# --------------------------------------------------------------------------- #
# Gỡ shot khỏi `needs_owner`
# --------------------------------------------------------------------------- #
def _hold_shot(store, item_id="itm_v2", idx=1, strikes=3):
    store.execute(
        "UPDATE shots SET prompt_status='needs_owner', held_reason='HUMAN_REJECT', "
        "held_detail='keyframe bị trả 3 lần', keyframe_reject_count=?, "
        "consecutive_gate_fails=2 WHERE item_id=? AND index_num=?",
        (strikes, item_id, idx),
    )


def test_release_owner_hold_puts_the_shot_back_in_the_loop(store):
    """Circuit Breaker đẩy shot sang `needs_owner`; phải có đường ra.

    Trước bản này không có: `submit_prompt_draft` chặn 409 `shot_needs_owner`
    và `set_item_pipeline_version` chỉ chạm dòng NULL/rỗng. Owner kẹt 3/5 shot
    trên prod 2026-12-14 chỉ còn cách UPDATE thẳng SQLite.
    """
    _seed_v2_item(store)
    _hold_shot(store)

    # Đang bị giữ thì nộp prompt bị chặn — đây là lý do cần endpoint gỡ.
    with pytest.raises(pa.PromptAuthoringError) as e_blocked:
        pa.submit_prompt_draft(store, "itm_v2", 1, "muse-01", {
            "visual_prompt": "x", "motion_prompt": "y"})
    assert e_blocked.value.code == "shot_needs_owner"

    out = pa.release_owner_hold(store, "itm_v2", 1, "owner", {"note": "viết lại lệnh"})
    assert out["released"] is True
    assert out["shot"]["prompt_status"] == "needs_draft"
    assert out["shot"]["held_reason"] is None

    row = store.query_one(
        "SELECT prompt_status,held_detail,keyframe_reject_count,consecutive_gate_fails "
        "FROM shots WHERE item_id='itm_v2' AND index_num=1")
    assert row["prompt_status"] == "needs_draft"
    assert row["held_detail"] is None
    # Đếm strike phải về 0, nếu không lần fail tới là kẹt lại ngay.
    assert row["keyframe_reject_count"] == 0
    assert row["consecutive_gate_fails"] == 0


def test_release_owner_hold_refuses_a_shot_that_is_not_held(store):
    _seed_v2_item(store)
    with pytest.raises(pa.PromptAuthoringError) as e:
        pa.release_owner_hold(store, "itm_v2", 1, "owner")
    assert e.value.status_code == 409
    assert e.value.code == "shot_not_held"


def test_release_owner_hold_can_keep_the_strike_count(store):
    """Owner can thiệp mà muốn giữ nguyên bộ đếm (vd chỉ sửa lỗi chính tả)."""
    _seed_v2_item(store)
    _hold_shot(store, strikes=3)
    pa.release_owner_hold(store, "itm_v2", 1, "owner", {"reset_strikes": False})
    row = store.query_one(
        "SELECT keyframe_reject_count FROM shots WHERE item_id='itm_v2' AND index_num=1")
    assert row["keyframe_reject_count"] == 3


def test_release_owner_hold_writes_an_audit_event(store):
    _seed_v2_item(store)
    _hold_shot(store)
    pa.release_owner_hold(store, "itm_v2", 1, "owner", {"note": "lệnh gen mới"})
    ev = store.query_one(
        "SELECT type,actor,payload_json FROM events WHERE item_id='itm_v2' "
        "AND type='shot.owner_hold_released'")
    assert ev is not None
    assert ev["actor"] == "owner"
    assert "lệnh gen mới" in (ev["payload_json"] or "")


def test_release_owner_hold_unknown_shot_is_404(store):
    _seed_v2_item(store)
    with pytest.raises(pa.PromptAuthoringError) as e:
        pa.release_owner_hold(store, "itm_v2", 99, "owner")
    assert e.value.status_code == 404

