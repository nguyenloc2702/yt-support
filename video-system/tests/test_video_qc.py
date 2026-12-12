"""Tests for Component 4: Hard Upload QC & Anti-Ken-Burns Gate."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from backend.app import service_video_qc as vqc

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(not FFMPEG, reason="ffmpeg binary required for real clip QC tests")


def _make_clip(path: Path, vf: str, dur: float = 3.0, size: str = "1280x720", with_audio: bool = False) -> None:
    if vf == "frozen":
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"color=c=navy:s={size}:d={dur}:r=24",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
        ]
    elif vf == "moving":
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc=s={size}:d={dur}:r=24",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
        ]
    else:
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"{vf}:s={size}:d={dur}:r=24",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
        ]
    if with_audio:
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc=s={size}:d={dur}:r=24",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path),
        ]
    subprocess.run(cmd, check=True, timeout=30)


def test_frozen_clip_rejected_422(tmp_path):
    p = tmp_path / "frozen.mp4"
    _make_clip(p, "frozen", dur=3.0)
    with pytest.raises(vqc.VideoQCError) as e:
        vqc.inspect_clip(p, expected_duration_sec=3.0)
    assert e.value.status_code == 422
    assert e.value.code == "clip_static_or_frozen"


def test_duration_and_resolution_enforced(tmp_path):
    p = tmp_path / "moving.mp4"
    _make_clip(p, "moving", dur=4.5)
    with pytest.raises(vqc.VideoQCError) as e_dur:
        vqc.inspect_clip(p, expected_duration_sec=3.0)
    assert e_dur.value.code == "clip_duration_out_of_range"

    low = tmp_path / "lowres.mp4"
    _make_clip(low, "moving", dur=3.0, size="640x360")
    with pytest.raises(vqc.VideoQCError) as e_res:
        vqc.inspect_clip(low, expected_duration_sec=3.0)
    assert e_res.value.code == "clip_resolution_too_low"


def test_real_animated_clip_passes_and_detects_audio_warning(tmp_path):
    p = tmp_path / "ok_anim.mp4"
    _make_clip(p, "moving", dur=3.0, with_audio=True)
    meta = vqc.inspect_clip(p, expected_duration_sec=3.0)
    assert meta["diff_start_end"] > 12.0
    assert meta["median_halfsec_diff"] >= 2.2
    assert meta["comp_median_halfsec_diff"] >= 2.2
    assert meta["max_frozen_run_sec"] < 2.0
    assert meta["motion_warning"] is None
    assert meta["audio_warning"] is not None


def test_half_frozen_clip_rejected_422(tmp_path):
    """Clip chuyển động ở 1s đầu rồi đóng băng >= 2.5s sau phải bị chặn 422."""
    p = tmp_path / "half_frozen.mp4"
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", "testsrc=s=1280x720:d=1.0:r=24",
        "-f", "lavfi", "-i", "color=c=navy:s=1280x720:d=3.0:r=24",
        "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
        "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(p),
    ]
    subprocess.run(cmd, check=True, timeout=30)
    with pytest.raises(vqc.VideoQCError) as e:
        vqc.inspect_clip(p, expected_duration_sec=4.0)
    assert e.value.status_code == 422
    assert e.value.code == "clip_static_or_frozen"
    assert e.value.metrics["max_frozen_run_sec"] >= 2.0
