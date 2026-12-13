"""Text law: generated frames stay text-free; text is an overlay concern.

These tests pin the contract that used to be violated in three places at once:

* `build_visual_prompt` asked the image model to DRAW the quote/number,
* `skill_bundle` prompt templates asked for "exact text",
* `run_keyframe_qc` then demanded OCR of that text, and `run_video_qc` demanded
  quote/diagram clips to contain it.

A correct keyframe is a CLEAN keyframe, so the only surviving rule is: no text
anywhere in the frame, ever; the overlay layer draws all of it.
"""
from __future__ import annotations

import pytest

from backend.app import service_overlays as ov
from backend.app.pipeline_en import script_generator_en as gen
from backend.app.service_shot_direction import _number_label


# Phrases that instructed the model to render lettering into the image.
_DRAW_TEXT_PHRASES = (
    'handwritten "',
    "appears as a large white cloud",
    'with large on-screen text',
    "exact text",
    "numbers count up",
)

_SHOT_TYPES = ("scene", "diagram", "quote", "crowd")


@pytest.mark.parametrize("shot_type", _SHOT_TYPES)
def test_visual_prompt_never_asks_the_model_to_draw_text(shot_type):
    shot = {
        "shot_type": shot_type,
        "beat_type": "hook",
        "narration": "Twenty-seven years later the station is still up there.",
        "visual_brief": "a station gliding above a cloud layer",
        "on_screen_text": "27 YEARS",
    }
    prompt = gen.build_visual_prompt(shot, 1, 12)
    low = prompt.lower()
    for phrase in _DRAW_TEXT_PHRASES:
        assert phrase.lower() not in low, f"{shot_type} prompt still asks for text: {phrase!r}"
    # and it must say so explicitly
    assert "no text" in low
    assert "overlay layer" in low


@pytest.mark.parametrize("shot_type", _SHOT_TYPES)
def test_visual_prompt_never_orders_a_static_camera(shot_type):
    """`STATIC_PAN_ONLY` was the top hard-fail while prompts asked for static."""
    shot = {
        "shot_type": shot_type,
        "beat_type": "reveal",
        "narration": "The truss rotates.",
        "visual_brief": "a rotating truss",
    }
    prompt = gen.build_visual_prompt(shot, 3, 12).lower()
    assert "static camera" not in prompt
    assert "still frame" not in prompt
    assert "camera:" in prompt  # every shot type still declares a move


def test_negative_prompt_bans_text_outright():
    neg = gen._NEGATIVE.lower()
    assert "any text" in neg
    assert "garbled or unreadable text" not in neg


def test_callout_spec_builder_survives_its_own_validator():
    """A spec the builder produces must not be swallowed by the validator."""
    shot = {
        "on_screen_text": "27,600 KM/H",
        "on_screen_type": "big_number",
        "audio_start_sec": 10.0,
        "audio_end_sec": 22.0,
    }
    built = ov.build_callout_spec(shot)
    assert built["items"], "builder produced nothing for on_screen_text"
    validated = ov.validate_callout_spec(built)  # raises OverlayError if the shape drifts
    assert validated["items"][0]["value"] == "27,600 KM/H"
    # window is relative to the clip, inside the clip
    it = validated["items"][0]
    assert 0.0 <= it["start_sec"] < it["end_sec"] <= 12.0


def test_callout_spec_builder_uses_key_numbers_when_no_on_screen_text():
    shot = {
        "on_screen_text": None,
        "audio_start_sec": 0.0,
        "audio_end_sec": 10.0,
        "key_numbers": [
            {"value": "420", "unit": "TONNES", "label": "MASS"},
            {"anchor_word": "thirteen", "unit": "YEARS"},
        ],
    }
    built = ov.build_callout_spec(shot)
    validated = ov.validate_callout_spec(built)
    values = [i["value"] for i in validated["items"]]
    assert values[0] == "420"
    assert values[1] == "13", f"anchor_word not normalised: {values[1]!r}"


def test_callout_spec_builder_is_empty_and_valid_without_numbers():
    assert ov.build_callout_spec({"on_screen_text": None}) == {"items": []}
    assert ov.validate_callout_spec({"items": []})["items"] == []
    assert ov.build_callout_spec(None) == {"items": []}


def test_number_label_reads_digits_as_well_as_words():
    assert _number_label("Twenty-seven years later")[0] == "27 YEARS"
    assert _number_label("it moves at 27,600 km/h")[0] == "27,600 KM/H"
    # no number -> no label, never a stray empty string with a unit
    assert _number_label("nothing numeric here") == ("", "")


def _mech_shot():
    return {
        "shot_type": "diagram",
        "beat_type": "number",
        "narration": "The wings unfold.",
        "visual_brief": "a solar array over Earth",
        "mechanism": [
            "solar wings unfold out of the truss",
            "the panels rotate until they face the sun",
            "radiators slide out and glow orange",
        ],
    }


def test_mechanism_reaches_the_image_prompt_in_order():
    prompt = gen.build_visual_prompt(_mech_shot(), 1, 10)
    assert "Causal mechanism" in prompt
    for step in _mech_shot()["mechanism"]:
        assert step in prompt
    # order preserved: cause before effect
    assert prompt.index("wings unfold") < prompt.index("panels rotate") < prompt.index("radiators slide")


def test_mechanism_drives_the_motion_prompt():
    motion = gen.build_motion_prompt(_mech_shot(), 1)
    assert "wings unfold" in motion and "radiators slide" in motion
    from backend.app.service_prompt_authoring import _has_motion_verb

    assert _has_motion_verb(motion)


def test_mechanism_accepts_arrow_strings_and_drops_thin_steps():
    steps = gen._normalize_mechanism(
        "wings unfold from the truss -> panels rotate to face the sun -> it moves"
    )
    assert len(steps) == 2, steps  # "it moves" is too thin to draw
    assert gen._normalize_mechanism(None) == []
    assert gen._normalize_mechanism(["x"]) == []


def test_mechanism_is_capped_at_three_steps():
    steps = gen._normalize_mechanism([f"step number {i} happens here" for i in range(6)])
    assert len(steps) == 3


@pytest.mark.parametrize("shot_type", _SHOT_TYPES)
def test_prompt_starts_with_the_profile_style_block(shot_type):
    """`submit_prompt_draft` rejects any visual_prompt not starting with it.

    The generator used to hardcode "STYLE LOCKED: Hybrid cinematic editorial
    illustration (Stick-Hero ...)" while the profile's style_block says
    "Stylized 3D animated film still ... NOT stick figure". A muse could only
    submit by rewriting the head of every prompt — that is how one video ended
    up with four visual styles.
    """
    from backend.app.config import resolve_style_profile

    shot = {"shot_type": shot_type, "beat_type": "hook", "narration": "x",
            "visual_brief": "a hatch opens"}
    prompt = gen.build_visual_prompt(shot, 1, 10)
    prefix = " ".join(resolve_style_profile(None)["style_block"].split())
    assert prompt.startswith(prefix), prompt[:120]


def test_prompt_does_not_contradict_the_style_block():
    shot = {"shot_type": "scene", "beat_type": "hook", "narration": "x",
            "visual_brief": "a hatch opens"}
    low = gen.build_visual_prompt(shot, 1, 10).lower()
    # the profile forbids stick figures; the prompt must not ask for them
    assert "stick figure" in low  # only inside "NOT stick figure"
    assert "stick figures (" not in low and "stick characters" not in low
