"""P0-2 / P0-3 — Final-cut QC + assembler pad/verify helpers (2026-12-20)."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from backend.app import service_assembler as asm
from backend.app import service_final_qc as fq

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(not FFMPEG, reason="ffmpeg không có trên máy chạy test")


def _make_av(tmp_path: Path, v_dur: float, a_dur: float, name: str = "clip.mp4",
             loud_tp: float = -1.0, video_src: str = "testsrc2") -> Path:
    wav = tmp_path / f"a_{name}.wav"
    out = tmp_path / name
    subprocess.run([
        FFMPEG, "-y", "-v", "error", "-f", "lavfi",
        "-i", f"sine=frequency=440:duration={a_dur}",
        "-af", f"loudnorm=I=-14:TP={loud_tp}:LRA=11", "-ar", "48000", "-ac", "2", str(wav),
    ], check=True, timeout=120)
    subprocess.run([
        FFMPEG, "-y", "-v", "error", "-f", "lavfi",
        "-i", f"{video_src}=size=320x180:rate=24:duration={v_dur}",
        "-i", str(wav),
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", str(out),
    ], check=True, timeout=120)
    return out


def test_clean_clip_passes_all_checks(tmp_path):
    p = _make_av(tmp_path, 3.0, 3.0)
    res = fq.run_final_qc(p, expected_audio_dur=3.0)
    assert res["ok"] is True, res
    assert res["issues"] == []
    assert res["checks"]["av_duration_match"] is True
    assert res["checks"]["loudness_ok"] is True
    assert res["av_delta_sec"] <= 0.25


def test_short_video_audio_mismatch_is_flagged(tmp_path):
    # 2s video + 3.2s audio → video ngắn hơn audio (lỗi ISS v9 rút gọn)
    p = _make_av(tmp_path, 2.0, 3.2, name="short.mp4")
    res = fq.run_final_qc(p)
    assert res["ok"] is False
    assert "av_duration_mismatch" in res["issues"]
    assert res["av_delta_sec"] > 0.25


def test_expected_audio_duration_mismatch(tmp_path):
    p = _make_av(tmp_path, 3.0, 3.0)
    res = fq.run_final_qc(p, expected_audio_dur=5.0)
    assert res["ok"] is False
    assert "audio_duration_mismatch" in res["issues"]


def test_missing_file_and_missing_probe_fail_closed(tmp_path, monkeypatch):
    res = fq.run_final_qc(tmp_path / "nope.mp4")
    assert res["ok"] is False and "missing_file" in res["issues"]
    p = _make_av(tmp_path, 2.0, 2.0)
    monkeypatch.setattr(fq, "_ffprobe", lambda: None)
    res2 = fq.run_final_qc(p)
    assert res2["ok"] is False and "probe_unavailable" in res2["issues"]


def test_true_peak_warn_only(tmp_path):
    p = _make_av(tmp_path, 3.0, 3.0, name="hot.mp4", loud_tp=0.0)
    res = fq.run_final_qc(p)
    # true peak > -1 → warn, không phải blocking
    if res["true_peak_dbfs"] is not None and res["true_peak_dbfs"] > -1.0:
        assert "true_peak_too_hot" in res["issues"]
        assert "true_peak_too_hot" not in res["blocking_issues"]


def test_contact_sheet_created(tmp_path):
    p = _make_av(tmp_path, 3.0, 3.0)
    out = tmp_path / "sheet.jpg"
    assert fq.contact_sheet(p, out, fps="1/2", tile="2x1", scale=160) is True
    assert out.exists() and out.stat().st_size > 0


# --------------------------------------------------------------------------- #
# P0-3 helpers: pad joined video + verify stream durations
# --------------------------------------------------------------------------- #
def test_pad_joined_video_extends_duration(tmp_path):
    src = _make_av(tmp_path, 2.0, 2.0, name="joined.mp4")
    dst = tmp_path / "joined_padded.mp4"
    assert asm._pad_joined_video(src, dst, 1.5) is True
    probe = fq.probe_streams(dst)
    assert probe["video"]["duration"] >= 3.3


def test_verify_final_export_detects_mismatch_and_handles_missing_probe(tmp_path, monkeypatch):
    bad = _make_av(tmp_path, 2.0, 3.2, name="bad.mp4")
    res = asm._verify_final_export(bad, 3.2)
    assert res["ok"] is False and res["reason"] == "av_duration_mismatch"
    assert res["av_delta_sec"] > 0.3

    good = _make_av(tmp_path, 3.0, 3.0, name="good.mp4")
    ok = asm._verify_final_export(good, 3.0)
    assert ok["ok"] is True

    monkeypatch.setattr(fq, "probe_streams", lambda _p: None)
    miss = asm._verify_final_export(good, 3.0)
    assert miss["ok"] is False and miss["reason"] == "probe_unavailable"


def test_loudnorm_autofix_brings_hot_audio_to_target(tmp_path):
    # audio quá to (không loudnorm) → lufs lệch -14; autofix 1 lần phải kéo về ±1 LUFS
    hot = tmp_path / "hot.wav"
    subprocess.run([
        FFMPEG, "-y", "-v", "error", "-f", "lavfi",
        "-i", "sine=frequency=440:duration=3", "-af", "volume=12dB",
        "-ar", "48000", "-ac", "2", str(hot),
    ], check=True, timeout=120)
    before, _ = fq.measure_loudness(hot)
    assert before is not None and abs(before - (-14.0)) > 0.5
    fixed = tmp_path / "fixed.wav"
    assert asm._loudnorm_fix_audio(hot, fixed) is True
    after, _ = fq.measure_loudness(fixed)
    assert after is not None and abs(after - (-14.0)) <= 1.0
