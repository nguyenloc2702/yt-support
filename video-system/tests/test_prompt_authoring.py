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
                {"kind": "stat_card", "value": "420", "unit": "TONNES", "label": "TOTAL MASS", "start_sec": 0.5, "end_sec": 5.0},
                {"kind": "stat_card", "value": "27,600", "unit": "KM/H", "label": "ORBITAL VELOCITY", "start_sec": 5.0, "end_sec": 9.0},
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
                {"kind": "stat_card", "value": "27,600", "unit": "KM/H", "label": "ORBITAL VELOCITY"},
                {"kind": "stat_card", "value": "420", "unit": "TONNES", "label": "TOTAL MASS"},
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
