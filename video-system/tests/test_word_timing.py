"""Tests for word-level timing: TTS WordBoundary -> overlay window."""
from __future__ import annotations

import json

import pytest

from backend.app.pipeline_en import word_timing as wt

TICKS = 10_000_000  # edge-tts: 1 second = 1e7 ticks (100-ns units)


def _b(text: str, start: float, dur: float = 0.3) -> dict:
    """One raw edge-tts WordBoundary chunk, offsets in ticks."""
    return {
        "type": "WordBoundary",
        "offset": int(round(start * TICKS)),
        "duration": int(round(dur * TICKS)),
        "text": text,
    }


# 1. Boundary offsets convert to the right seconds -----------------------------


def test_boundary_offsets_convert_to_seconds():
    chunks = [
        _b("Twenty", 0.25, 0.32),
        _b("seven", 0.57, 0.28),
        {"type": "audio", "data": b"\xff\xfb"},
    ]
    timings = wt.boundaries_from_chunks(chunks)
    assert timings == [
        {"w": "Twenty", "s": 0.25, "e": 0.57},
        {"w": "seven", "s": 0.57, "e": 0.85},
    ]


def test_boundary_offsets_are_not_shifted_by_the_first_word():
    """offset is measured from the start of the audio, so the lead-in is real time.

    Subtracting the first offset would slide every word earlier by the length of
    the leading silence, which is exactly the sync error we are fixing.
    """
    timings = wt.boundaries_from_chunks([_b("Hello", 0.42, 0.5), _b("world", 0.92, 0.4)])
    assert timings[0]["s"] == 0.42
    assert timings[1]["s"] == 0.92


def test_boundaries_ignore_junk_chunks():
    assert wt.boundaries_from_chunks(None) == []
    assert wt.boundaries_from_chunks([{"type": "SentenceBoundary", "offset": 0}]) == []
    assert wt.boundaries_from_chunks([{"type": "WordBoundary"}]) == []
    assert wt.boundaries_from_chunks(["not a chunk"]) == []


# 2. Two-word anchor ----------------------------------------------------------


def test_anchor_window_matches_two_word_anchor():
    timings = [
        {"w": "It", "s": 0.10, "e": 0.30},
        {"w": "was", "s": 0.30, "e": 0.55},
        {"w": "Twenty", "s": 5.10, "e": 5.40},
        {"w": "seven", "s": 5.40, "e": 5.90},
        {"w": "years", "s": 5.90, "e": 6.30},
    ]
    win = wt.anchor_window(timings, "twenty-seven")
    assert win == (5.10, 5.90), "span must run from the first to the last word"


def test_anchor_window_handles_hyphen_on_either_side():
    timings = [
        {"w": "twenty", "s": 2.00, "e": 2.30},
        {"w": "seven", "s": 2.30, "e": 2.70},
    ]
    assert wt.anchor_window(timings, "Twenty-seven") == (2.00, 2.70)
    assert wt.anchor_window(timings, "twenty seven") == (2.00, 2.70)


def test_anchor_window_tolerates_leading_article():
    timings = [
        {"w": "the", "s": 1.00, "e": 1.15},
        {"w": "twenty", "s": 1.15, "e": 1.45},
        {"w": "seven", "s": 1.45, "e": 1.80},
    ]
    win = wt.anchor_window(timings, "twenty-seven years")
    assert win is None, "anchor longer than the utterance must not match"

    win = wt.anchor_window(timings, "twenty-seven")
    # the article is spoken too, so it is part of the span (150 ms earlier)
    assert win == (1.00, 1.80)


def test_anchor_window_respects_max_span():
    timings = [
        {"w": "eighty", "s": 0.0, "e": 0.4},
        {"w": "billion", "s": 9.0, "e": 9.4},
    ]
    assert wt.anchor_window(timings, "eighty billion") is None
    assert wt.anchor_window(timings, "eighty billion", max_span=10.0) == (0.0, 9.4)


# 3. Absent anchor must give up, never guess ----------------------------------


def test_anchor_window_returns_none_when_anchor_absent():
    timings = [
        {"w": "the", "s": 0.0, "e": 0.2},
        {"w": "engine", "s": 0.2, "e": 0.6},
    ]
    assert wt.anchor_window(timings, "twenty-seven") is None
    assert wt.anchor_window(timings, "27") is None, "digits never match spoken words"
    assert wt.anchor_window(timings, "") is None
    assert wt.anchor_window([], "engine") is None


def test_anchor_window_returns_none_when_words_are_a_prefix_only():
    timings = [
        {"w": "twenty", "s": 0.0, "e": 0.4},
        {"w": "eight", "s": 0.4, "e": 0.8},
    ]
    assert wt.anchor_window(timings, "twenty seven") is None


# 4. Fallback window ----------------------------------------------------------


@pytest.mark.parametrize("dur", [1.0, 4.0, 7.5, 12.25])
def test_fallback_window_is_twenty_eightyfive(dur):
    assert wt.fallback_window(dur) == (round(dur * 0.20, 3), round(dur * 0.85, 3))


def test_fallback_window_never_raises():
    assert wt.fallback_window(None) == (0.0, 0.5)
    assert wt.fallback_window("bad") == (0.0, 0.5)
    assert wt.fallback_window(-3.0) == (0.0, 0.5)


# 5. align_callout clamps and enforces the minimum display --------------------


def test_align_callout_clamps_to_shot_duration():
    timings = [{"w": "engine", "s": 1.90, "e": 2.10}]
    aligned = wt.align_callout({"anchor": "engine"}, timings, 2.0)
    assert 0.0 <= aligned["in_sec"]
    assert aligned["out_sec"] <= 2.0
    assert aligned["out_sec"] - aligned["in_sec"] >= wt.MIN_DISPLAY_SEC - 1e-9


def test_align_callout_clamps_negative_start_to_zero():
    timings = [{"w": "engine", "s": 0.02, "e": 0.20}]
    aligned = wt.align_callout({"anchor": "engine"}, timings, 6.0, pad_in=0.5)
    assert aligned["in_sec"] == 0.0


def test_align_callout_enforces_minimum_display():
    timings = [{"w": "engine", "s": 0.50, "e": 0.60}]
    aligned = wt.align_callout({"anchor": "engine"}, timings, 10.0)
    assert aligned["out_sec"] - aligned["in_sec"] >= 0.6
    # padding still applied on both sides before the minimum kicks in
    assert aligned["in_sec"] == pytest.approx(0.38)
    assert aligned["out_sec"] == pytest.approx(0.98)


def test_align_callout_follows_the_anchor_not_a_fraction_of_the_shot():
    timings = [
        {"w": "It", "s": 0.0, "e": 0.2},
        {"w": "took", "s": 0.2, "e": 0.5},
        {"w": "twenty", "s": 5.10, "e": 5.40},
        {"w": "seven", "s": 5.40, "e": 5.90},
        {"w": "years", "s": 5.90, "e": 6.20},
    ]
    aligned = wt.align_callout({"anchor": "twenty-seven"}, timings, 7.5)
    assert aligned["in_sec"] == pytest.approx(5.10 - 0.12, abs=1e-3)
    assert aligned["out_sec"] == pytest.approx(5.90 + 0.35, abs=1e-3)
    # the old rule would have put it at 1.5 s — 3.5 s early
    assert aligned["in_sec"] > 7.5 * 0.20 + 3.0


def test_align_callout_falls_back_when_anchor_missing():
    timings = [{"w": "engine", "s": 0.0, "e": 0.3}]
    aligned = wt.align_callout({"anchor": "twenty-seven"}, timings, 8.0)
    assert (aligned["in_sec"], aligned["out_sec"]) == wt.fallback_window(8.0)


def test_align_callout_returns_a_copy_not_the_same_object():
    spec = {"anchor": "engine", "items": [{"kind": "stat_card"}]}
    aligned = wt.align_callout(spec, [{"w": "engine", "s": 1.0, "e": 1.4}], 4.0)
    assert aligned is not spec
    assert "in_sec" not in spec
    assert aligned["items"] == spec["items"]


# 6. align_callout never raises on malformed input ---------------------------


@pytest.mark.parametrize(
    "spec,timings,shot_dur",
    [
        ({}, [], 0),
        (None, None, None),
        ({"anchor": "engine"}, [], 4.0),
        ({"anchor": "engine"}, [{"w": "engine", "s": 1.0, "e": 1.4}], 0),
        ({"anchor": "engine"}, [{"w": "engine", "s": 1.0, "e": 1.4}], "bad"),
        ({"items": []}, [{"w": "engine", "s": 1.0, "e": 1.4}], 4.0),
        ({"items": [None, 3, "x"]}, [{"w": "engine", "s": 1.0, "e": 1.4}], 4.0),
        ([None, {"anchor": "engine"}], [{"w": "engine", "s": 1.0, "e": 1.4}], 4.0),
        ({"anchor": "engine"}, [None, 7, {"w": "engine"}], 4.0),
        ({"anchor": None}, [{"w": "engine", "s": 1.0, "e": 1.4}], 4.0),
    ],
)
def test_align_callout_never_raises(spec, timings, shot_dur):
    aligned = wt.align_callout(spec, timings, shot_dur)
    assert isinstance(aligned, dict)
    assert isinstance(aligned["in_sec"], float)
    assert isinstance(aligned["out_sec"], float)
    assert aligned["out_sec"] >= aligned["in_sec"]


# JSON round-trip / persistence ------------------------------------------------


def test_json_round_trip():
    timings = [{"w": "engine", "s": 0.5, "e": 0.9}]
    raw = wt.to_json(timings)
    assert json.loads(raw) == timings
    assert wt.from_json(raw) == timings


def test_to_json_empty_is_none_so_the_column_stays_null():
    assert wt.to_json([]) is None
    assert wt.to_json(None) is None
    assert wt.from_json(None) == []
    assert wt.from_json("not json") == []
    assert wt.from_json("") == []


def test_from_json_drops_malformed_entries():
    raw = '[{"w":"a","s":1,"e":2}, {"w":"b"}, 5, {"w":"c","s":"x","e":2}]'
    assert wt.from_json(raw) == [{"w": "a", "s": 1.0, "e": 2.0}]


def test_normalize_word_joins_hyphens_and_strips_punctuation():
    assert wt.normalize_word("Twenty-seven") == "twentyseven"
    assert wt.normalize_word("  years. ") == "years"
    assert wt.normalize_word('"Engine,"') == "engine"
    assert wt.normalize_word(None) == ""


def test_persist_word_timings_writes_the_column():
    calls = []

    class _Conn:
        def execute(self, sql, params):
            calls.append((sql, params))

        def commit(self):
            calls.append(("commit", None))

    wt.persist_word_timings(_Conn(), "shot_1", [{"w": "engine", "s": 0.5, "e": 0.9}])
    sql, params = calls[0]
    assert "word_timings_json" in sql
    assert params[0] == wt.to_json([{"w": "engine", "s": 0.5, "e": 0.9}])
    assert params[1] == "shot_1"
    assert calls[1][0] == "commit"


# Task 1 contract: the synthesizer returns (duration, timings) -----------------


def test_offline_synthesis_returns_empty_timings(tmp_path, monkeypatch):
    """A fallback tone has no words: [] makes the caller estimate instead."""
    monkeypatch.setenv("VIDEO_OFFLINE_TTS", "1")
    from backend.app.pipeline_en import audio_generator_en as ag

    dur, timings = ag._synthesize_shot_wav(
        "Twenty-seven years later.", tmp_path / "shot.wav", voice="en-US-X", rate="+0%"
    )
    assert dur > 0
    assert timings == []
