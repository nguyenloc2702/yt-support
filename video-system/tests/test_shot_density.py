"""Cut density and animation instructions — the two measured retention gaps.

Measured on 4 reference videos (yt-dlp + ffmpeg scene detect): 11,9-12,3 cuts
per minute, i.e. a new image every ~5s. This system produced 5,9 cuts/min
because a shot was 38 words (~14s) and shots were split only on sentence ends.

Separately, `shots.motion_prompt` was empty on every shot: the video model got
an image and a camera note, so clips came out as stills with a pan — the
STATIC_PAN_ONLY hard-fail that dominated the real job.
"""
from __future__ import annotations

import pytest

from backend.app.pipeline_en import script_generator_en as gen
from backend.app.service_prompt_authoring import (
    _KEN_BURNS_ONLY_RE,
    _has_motion_verb,
)

_LONG = (
    "The station was designed to last fifteen years. It has now been flying for "
    "twenty-seven years, which means every module currently in orbit is running on "
    "borrowed time, and the engineers who built it are long retired; nobody expected "
    "the radiators to survive this long. "
)


def _words(shots):
    return [len(s["narration"].split()) for s in shots]


def test_shots_are_short_enough_to_cut_at_reference_rate():
    shots = gen.split_script_text_into_shots(_LONG * 4)
    avg = sum(_words(shots)) / len(shots)
    cuts_per_min = gen.WORDS_PER_SEC * 60 / avg
    assert cuts_per_min >= 9.0, f"only {cuts_per_min:.1f} cuts/min (avg {avg:.1f} words/shot)"
    assert max(_words(shots)) <= gen.WORDS_PER_SHOT + 6


def test_a_single_long_sentence_is_still_split():
    """One sentence per paragraph used to bypass the chunker entirely."""
    sentence = (
        "It has now been flying for twenty-seven years, which means every module "
        "currently in orbit is running on borrowed time, and the engineers who built "
        "it are long retired."
    )
    shots = gen.split_script_text_into_shots(sentence)
    assert len(shots) >= 2, "a 30-word sentence must not become one static 11s shot"


def test_no_shot_ends_with_a_dangling_comma():
    """`normalize_english_text` appended '.' to a comma -> ',.' broke TTS."""
    for shot in gen.split_script_text_into_shots(_LONG * 2):
        text = shot["narration"]
        assert text[-1] in ".!?", text
        assert ",." not in text and ";." not in text


def test_clause_splitter_never_emits_a_tiny_fragment():
    sentence = (
        "One short bit, then a much longer clause that carries most of the meaning "
        "and should be kept together as one shot, ok."
    )
    pieces = gen._split_sentence_at_clauses(sentence, 10)
    assert len(pieces) >= 2
    assert all(len(p.split()) >= 3 for p in pieces), pieces
    # no words invented, none dropped, order preserved
    assert " ".join(pieces).split() == sentence.split()


@pytest.mark.parametrize("shot_type", gen.SHOT_TYPES)
def test_every_shot_gets_a_motion_prompt_that_passes_the_gate(shot_type):
    shot = {
        "shot_type": shot_type,
        "visual_brief": "a rotating truss over a cloud layer",
        "narration": "The truss turns.",
        "index": 2,
    }
    prompt = gen.build_motion_prompt(shot, 2)
    assert len(prompt) >= 25
    assert _has_motion_verb(prompt), prompt
    # not Ken-Burns-only: after removing pan/zoom words a real motion verb remains
    assert not (
        _KEN_BURNS_ONLY_RE.search(prompt)
        and not _has_motion_verb(_KEN_BURNS_ONLY_RE.sub("", prompt))
    )


def test_motion_prompt_is_specific_to_the_shot_not_a_constant():
    a = gen.build_motion_prompt({"shot_type": "scene", "visual_brief": "a hatch opening"}, 1)
    b = gen.build_motion_prompt({"shot_type": "scene", "visual_brief": "a crowd in a hall"}, 1)
    assert a != b
    assert "a hatch opening" in a and "a crowd in a hall" in b


def test_deterministic_path_attaches_motion_and_callout():
    shots = gen.split_script_text_into_shots(_LONG)
    for shot in shots:
        assert shot.get("motion_prompt")
        assert "callout_spec" in shot


def test_mid_sentence_shots_are_marked_as_continuations():
    """A shot that is the tail of a sentence must not be read as a new sentence."""
    shots = gen.split_script_text_into_shots(_LONG)
    assert shots[0]["continues_previous"] is False
    assert any(s["continues_previous"] for s in shots[1:]), "clause splits not marked"


def test_continuation_boundaries_get_the_shortest_pause():
    """0.25s at a mid-sentence cut would sound like a full stop."""
    from backend.app.pipeline_en.audio_generator_en import _inter_shot_pauses

    pauses = _inter_shot_pauses(
        n=4, pause_sec=0.25, chapter_pause_sec=0.80, continuation_pause_sec=0.08,
        shot_chapters=[1, 1, 2, 2], shot_continues=[False, True, False, False],
    )
    assert pauses == [0.08, 0.80, 0.25]
    # chapter change always wins, even if the shot continues a sentence
    assert _inter_shot_pauses(
        n=2, pause_sec=0.25, chapter_pause_sec=0.80, continuation_pause_sec=0.08,
        shot_chapters=[1, 2], shot_continues=[False, True],
    ) == [0.80]


def test_pause_defaults_when_no_metadata_is_given():
    from backend.app.pipeline_en.audio_generator_en import _inter_shot_pauses

    assert _inter_shot_pauses(3, 0.25, 0.8, 0.08) == [0.25, 0.25]
