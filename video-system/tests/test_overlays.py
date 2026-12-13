"""Tests for Component 3: Programmatic Motion Overlays (Exploded Works Style)."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from backend.app import service_overlays as ov

FFMPEG = shutil.which("ffmpeg")


def test_callout_validation_and_preview_png(tmp_path):
    spec = {
        "items": [
            {"kind": "stat_card", "value": "420", "unit": "TONNES", "label": "ISS MASS", "position": "top_right", "start_sec": 0.2, "end_sec": 2.5},
            {"kind": "gauge", "value": "94%", "label": "HEAT SHIELD", "position": "bottom_left", "gauge_pct": 0.94, "start_sec": 0.5, "end_sec": 2.8},
            {"kind": "timeline_badge", "value": "1979", "label": "ESPERANCE WA", "position": "top_left", "start_sec": 0.0, "end_sec": 2.0},
        ]
    }
    validated = ov.validate_callout_spec(spec)
    assert len(validated["items"]) == 3

    # Bottom safe zone must keep y <= 80% of frame height (720 * 0.80 = 576)
    x, y = ov._safe_box_xy("bottom_left", 310, 142, 1280, 720, slot_offset=0)
    assert y + 142 <= int(720 * 0.80)

    png_bytes = ov.render_preview_png(validated)
    assert png_bytes.startswith(b"\x89PNG")

    assets = ov.render_overlay_assets(validated, 1280, 720, tmp_path / "ov", shot_duration=3.0)
    assert len(assets) == 3
    for a in assets:
        assert Path(a["path"]).exists()


def test_callout_limits_rejected():
    with pytest.raises(ov.OverlayError):
        ov.validate_callout_spec({"items": [{"kind": "stat_card", "value": str(i)} for i in range(4)]})


# --- Word-timing alignment: the overlay must follow the spoken word ----------

_SPOKEN_27_YEARS = [
    {"w": "It", "s": 0.10, "e": 0.30},
    {"w": "was", "s": 0.30, "e": 0.55},
    {"w": "not", "s": 0.55, "e": 0.80},
    {"w": "until", "s": 0.80, "e": 1.05},
    {"w": "Twenty", "s": 5.10, "e": 5.40},
    {"w": "seven", "s": 5.40, "e": 5.90},
    {"w": "years", "s": 5.90, "e": 6.30},
    {"w": "later", "s": 6.30, "e": 6.70},
]


def _shot_27_years(**extra):
    shot = {
        "on_screen_text": "27 YEARS",
        "on_screen_type": "big_number",
        "audio_start_sec": 100.0,
        "audio_end_sec": 107.5,  # 7.5 s shot
        "key_numbers": [
            {"value": "27", "unit": "YEARS", "anchor_word": "twenty-seven"},
        ],
    }
    shot.update(extra)
    return shot


def test_window_follows_the_anchor_when_timings_present():
    built = ov.build_callout_spec(_shot_27_years(word_timings=_SPOKEN_27_YEARS))
    item = built["items"][0]
    # "twenty-seven" is spoken at 5.10-5.90 -> 4.98 .. 6.25 after padding
    assert item["start_sec"] == pytest.approx(5.10 - 0.12, abs=1e-3)
    assert item["end_sec"] == pytest.approx(5.90 + 0.35, abs=1e-3)
    # the old rule would have shown it at 1.5 s, i.e. 3.6 s too early
    assert item["start_sec"] > 1.5 + 3.0
    # still a spec its own validator accepts
    assert ov.validate_callout_spec(built)["items"][0]["value"] == "27 YEARS"


def test_window_accepts_timings_as_json_string():
    import json

    built = ov.build_callout_spec(
        _shot_27_years(word_timings_json=json.dumps(_SPOKEN_27_YEARS))
    )
    assert built["items"][0]["start_sec"] == pytest.approx(4.98, abs=1e-3)


def test_window_equals_20_85_without_timings():
    """Old jobs (no WordBoundary metadata) must render byte-identically."""
    built = ov.build_callout_spec(_shot_27_years())
    item = built["items"][0]
    assert item["start_sec"] == round(7.5 * 0.20, 3) == 1.5
    assert item["end_sec"] == round(7.5 * 0.85, 3) == 6.375


def test_window_falls_back_when_timings_do_not_contain_the_anchor():
    timings = [{"w": "engine", "s": 0.4, "e": 0.9}]
    built = ov.build_callout_spec(_shot_27_years(word_timings=timings))
    item = built["items"][0]
    assert item["start_sec"] == 1.5
    assert item["end_sec"] == 6.375


def test_window_follows_key_number_anchor_without_on_screen_text():
    shot = {
        "on_screen_text": None,
        "audio_start_sec": 0.0,
        "audio_end_sec": 8.0,
        "key_numbers": [{"value": "13", "unit": "YEARS", "anchor_word": "thirteen"}],
        "word_timings": [
            {"w": "Then", "s": 0.0, "e": 0.3},
            {"w": "thirteen", "s": 4.00, "e": 4.60},
            {"w": "years", "s": 4.60, "e": 4.90},
        ],
    }
    item = ov.build_callout_spec(shot)["items"][0]
    assert item["start_sec"] == pytest.approx(3.88, abs=1e-3)
    assert item["end_sec"] == pytest.approx(4.95, abs=1e-3)


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg binary required")
def test_ffmpeg_overlay_compositing_strips_audio(tmp_path):
    src = tmp_path / "src.mp4"
    out = tmp_path / "out.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", "testsrc=s=1280x720:d=2.0:r=24",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=2.0",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(src),
    ], check=True, timeout=30)

    assets = ov.render_overlay_assets(
        {"items": [{"kind": "progress_bar", "value": "78%", "label": "THRUST", "gauge_pct": 0.78, "start_sec": 0.2, "end_sec": 1.8}]},
        1280, 720, tmp_path / "ov", shot_duration=2.0,
    )
    a0 = assets[0]
    fc = (
        f"[0:v]setsar=1,format=rgba[v0];"
        f"[1:v]format=rgba,fade=t=in:st=0.2:d=0.35:alpha=1,fade=t=out:st=1.45:d=0.35:alpha=1[ov1];"
        f"[v0][ov1]overlay=0:0:enable='between(t,0.2,1.8)':shortest=1,format=yuv420p[vout]"
    )
    subprocess.run([
        "ffmpeg", "-y", "-v", "error",
        "-i", str(src), "-loop", "1", "-t", "2.0", "-i", str(a0["path"]),
        "-filter_complex", fc, "-map", "[vout]", "-frames:v", "48", "-an",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out),
    ], check=True, timeout=30)
    assert out.exists() and out.stat().st_size > 1000
    probe = subprocess.run([
        "ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_type",
        "-of", "csv=p=0", str(out),
    ], capture_output=True, text=True)
    assert "audio" not in probe.stdout
