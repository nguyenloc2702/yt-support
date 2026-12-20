"""P0-2 — Final-cut QC cho bản ráp cuối (video/audio/loudness/black/freeze/silence).

Vì sao có module này: ISS v9 ráp ra video ngắn hơn audio 1.105s, true peak
−0.8 dBFS mà không ai thấy vì `final_dur` đọc container duration và không có
bước đo stream thật. Module này đo bằng ffprobe/ffmpeg, fail-closed khi thiếu
công cụ, và là nguồn cho route `/api/v1/todos/{id}/final-qc`.

CLI:
    python -m backend.app.service_final_qc <file> [--deep] [--expected-audio 784.23]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

# Phase A: report-only. Bật cưỡng chế bằng env VIDEO_FINAL_QC_BLOCK=1 (Phase B).
FINAL_QC_BLOCK = os.environ.get("VIDEO_FINAL_QC_BLOCK", "0").strip() == "1"

LOUDNESS_TARGET_LUFS = -14.0
LOUDNESS_TOL_LUFS = 0.5
TRUE_PEAK_MAX_DBFS = -1.0
AV_DURATION_TOL_SEC = 0.25
AUDIO_ITEM_TOL_SEC = 0.25
BLACK_DUR_SEC = 0.5
BLACK_PIX_TH = 0.10
FREEZE_DUR_SEC = 1.5
FREEZE_NOISE = 0.003
SILENCE_DUR_SEC = 2.0
SILENCE_NOISE_DB = -45.0


def _ffprobe() -> str | None:
    return shutil.which("ffprobe")


def _ffmpeg() -> str | None:
    return shutil.which("ffmpeg")


def probe_streams(path: str | Path) -> dict[str, Any] | None:
    """Đọc duration từng stream + thông số cơ bản. None nếu thiếu/lỗi ffprobe."""
    exe = _ffprobe()
    if not exe:
        return None
    try:
        res = subprocess.run(
            [exe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
            capture_output=True, text=True, timeout=60, check=False,
        )
    except Exception:  # noqa: BLE001
        return None
    if res.returncode != 0:
        return None
    try:
        data = json.loads(res.stdout or "{}")
    except (TypeError, ValueError):
        return None
    fmt = data.get("format") or {}
    out: dict[str, Any] = {
        "format": {
            "duration": _to_float(fmt.get("duration")),
            "size": fmt.get("size"),
            "bit_rate": fmt.get("bit_rate"),
            "format_name": fmt.get("format_name"),
        },
        "video": None,
        "audio": None,
    }
    for s in data.get("streams") or []:
        kind = s.get("codec_type")
        # CHỈ đọc duration của stream — không fallback về container duration
        # (chính container duration đã che lỗi video ngắn hơn audio 1.105s ở ISS v9).
        dur = _to_float(s.get("duration"))
        info = {
            "codec": s.get("codec_name"),
            "duration": dur,
            "width": s.get("width"),
            "height": s.get("height"),
            "fps": s.get("r_frame_rate"),
            "pix_fmt": s.get("pix_fmt"),
            "sample_rate": s.get("sample_rate"),
            "channels": s.get("channels"),
            "bit_rate": s.get("bit_rate"),
        }
        if kind == "video" and out["video"] is None:
            out["video"] = info
        elif kind == "audio" and out["audio"] is None:
            out["audio"] = info
    return out


def _to_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def measure_loudness(path: str | Path) -> tuple[float | None, float | None]:
    """(integrated LUFS, true peak dBFS) qua ffmpeg ebur128 — tái dùng cách parse của service_bgm."""
    exe = _ffmpeg()
    if not exe:
        return None, None
    try:
        res = subprocess.run(
            [exe, "-hide_banner", "-nostats", "-i", str(path),
             "-af", "ebur128=peak=true", "-f", "null", "-"],
            capture_output=True, text=True, timeout=120, check=False,
        )
    except Exception:  # noqa: BLE001
        return None, None
    text = (res.stderr or "") + "\n" + (res.stdout or "")
    lufs_matches = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", text)
    tp_matches = re.findall(r"Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", text)
    lufs = round(float(lufs_matches[-1]), 2) if lufs_matches else None
    tp = round(float(tp_matches[-1]), 2) if tp_matches else None
    return lufs, tp


def detect_segments(path: str | Path) -> dict[str, Any]:
    """Mốc black/freeze/silence (giây) qua ffmpeg detect filters.

    Trả kèm `error` (str|None): ffmpeg lỗi/timeout/thiếu binary → error khác None
    để run_final_qc chặn (fail-closed), không im lặng cho qua như trước.
    """
    exe = _ffmpeg()
    out: dict[str, Any] = {"black": [], "freeze": [], "silence": [], "error": None}
    if not exe:
        out["error"] = "ffmpeg_unavailable"
        return out
    try:
        res = subprocess.run(
            [exe, "-hide_banner", "-nostats", "-i", str(path),
             "-vf", f"blackdetect=d={BLACK_DUR_SEC}:pix_th={BLACK_PIX_TH},"
                    f"freezedetect=n={FREEZE_NOISE}:d={FREEZE_DUR_SEC}",
             "-af", f"silencedetect=n={SILENCE_NOISE_DB}dB:d={SILENCE_DUR_SEC}",
             "-f", "null", "-"],
            capture_output=True, text=True, timeout=300, check=False,
        )
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
        return out
    if res.returncode != 0:
        out["error"] = f"ffmpeg_exit_{res.returncode}"
        return out
    text = (res.stderr or "") + "\n" + (res.stdout or "")
    out["black"] = [round(float(x), 3) for x in re.findall(r"black_start:\s*([0-9.]+)", text)]
    out["freeze"] = [round(float(x), 3) for x in re.findall(r"freeze_start:\s*([0-9.]+)", text)]
    out["silence"] = [round(float(x), 3) for x in re.findall(r"silence_start:\s*([0-9.]+)", text)]
    return out


def count_scene_cuts(path: str | Path) -> int | None:
    """Đếm scene cut (deep mode). None nếu không chạy được ffmpeg."""
    exe = _ffmpeg()
    if not exe:
        return None
    try:
        res = subprocess.run(
            [exe, "-hide_banner", "-nostats", "-i", str(path),
             "-vf", "select='gt(scene,0.35)',showinfo", "-an", "-f", "null", "-"],
            capture_output=True, text=True, timeout=600, check=False,
        )
    except Exception:  # noqa: BLE001
        return None
    text = (res.stderr or "") + "\n" + (res.stdout or "")
    return len(re.findall(r"pts_time:\s*[0-9.]+", text))


def run_final_qc(
    path: str | Path,
    *,
    expected_audio_dur: float | None = None,
    deep: bool = False,
) -> dict[str, Any]:
    """Chạy QC bản ráp cuối. Trả dict {ok, issues, checks, ...}.

    `ok=False` khi có bất kỳ issue blocking nào; `true_peak_too_hot` chỉ là warn.
    Thiếu file / thiếu ffprobe → fail-closed (`missing_file` / `probe_unavailable`).
    """
    p = Path(path)
    result: dict[str, Any] = {
        "path": str(p),
        "ok": False,
        "issues": [],
        "blocking_issues": [],
        "checks": {},
        "video_duration_sec": None,
        "audio_duration_sec": None,
        "av_delta_sec": None,
        "loudness_lufs": None,
        "true_peak_dbfs": None,
        "segments": {"black": [], "freeze": [], "silence": []},
        "deep": bool(deep),
    }
    if not p.exists():
        result["issues"] = ["missing_file"]
        result["blocking_issues"] = ["missing_file"]
        return result
    probe = probe_streams(p)
    if probe is None:
        result["issues"] = ["probe_unavailable"]
        result["blocking_issues"] = ["probe_unavailable"]
        return result

    issues: list[str] = []
    blocking: list[str] = []
    checks: dict[str, Any] = {}

    video = probe.get("video")
    audio = probe.get("audio")
    v_dur = _to_float((video or {}).get("duration"))
    a_dur = _to_float((audio or {}).get("duration"))
    result["video_duration_sec"] = v_dur
    result["audio_duration_sec"] = a_dur

    if video is None:
        issues.append("no_video_stream")
        blocking.append("no_video_stream")
    if audio is None:
        issues.append("no_audio_stream")
        blocking.append("no_audio_stream")
    if v_dur is not None and a_dur is not None:
        delta = round(abs(v_dur - a_dur), 3)
        result["av_delta_sec"] = delta
        av_ok = delta <= AV_DURATION_TOL_SEC
        checks["av_duration_match"] = av_ok
        if not av_ok:
            issues.append("av_duration_mismatch")
            blocking.append("av_duration_mismatch")
    else:
        checks["av_duration_match"] = False
        if video is not None and audio is not None:
            # Có cả 2 stream nhưng thiếu duration stream → không thể xác minh A/V.
            issues.append("av_duration_unavailable")
            blocking.append("av_duration_unavailable")

    if expected_audio_dur is not None and a_dur is not None:
        audio_ok = abs(a_dur - float(expected_audio_dur)) <= AUDIO_ITEM_TOL_SEC
        checks["audio_matches_item"] = audio_ok
        if not audio_ok:
            issues.append("audio_duration_mismatch")
            blocking.append("audio_duration_mismatch")

    lufs, tp = measure_loudness(p)
    result["loudness_lufs"] = lufs
    result["true_peak_dbfs"] = tp
    if lufs is None:
        checks["loudness_ok"] = False
        issues.append("loudness_unavailable")
        blocking.append("loudness_unavailable")
    else:
        loud_ok = abs(lufs - LOUDNESS_TARGET_LUFS) <= LOUDNESS_TOL_LUFS
        checks["loudness_ok"] = loud_ok
        if not loud_ok:
            issues.append("loudness_out_of_range")
            blocking.append("loudness_out_of_range")
    if tp is not None:
        tp_ok = tp <= TRUE_PEAK_MAX_DBFS
        checks["true_peak_ok"] = tp_ok
        if not tp_ok:
            issues.append("true_peak_too_hot")  # warn only — không chặn
    else:
        checks["true_peak_ok"] = None

    segs = detect_segments(p)
    seg_err = segs.get("error")
    result["segments"] = {
        "black": segs.get("black") or [],
        "freeze": segs.get("freeze") or [],
        "silence": segs.get("silence") or [],
    }
    checks["no_black"] = not result["segments"]["black"] and not seg_err
    checks["no_freeze"] = not result["segments"]["freeze"] and not seg_err
    checks["no_long_silence"] = not result["segments"]["silence"] and not seg_err
    if seg_err:
        issues.append("segment_detection_unavailable")
        blocking.append("segment_detection_unavailable")
        result["segment_error"] = seg_err
    if result["segments"]["black"]:
        issues.append("black_detected")
        blocking.append("black_detected")
    if result["segments"]["freeze"]:
        issues.append("freeze_detected")
        blocking.append("freeze_detected")
    if result["segments"]["silence"]:
        issues.append("long_silence")
        blocking.append("long_silence")

    if deep:
        cuts = count_scene_cuts(p)
        checks["scene_cuts"] = cuts
        result["scene_cuts"] = cuts

    result["issues"] = issues
    result["blocking_issues"] = blocking
    result["checks"] = checks
    result["ok"] = len(blocking) == 0
    return result


def contact_sheet(path: str | Path, out_path: str | Path, *, fps: str = "1/10",
                  tile: str = "6x5", scale: int = 480) -> bool:
    """Tạo contact sheet (tile 6×5, 1 frame/10s) cho người/judge xem nhanh cả phim."""
    exe = _ffmpeg()
    if not exe:
        return False
    try:
        res = subprocess.run(
            [exe, "-y", "-v", "error", "-i", str(path),
             "-vf", f"fps={fps},scale={scale}:-1,tile={tile}",
             "-frames:v", "1", str(out_path)],
            capture_output=True, text=True, timeout=600, check=False,
        )
    except Exception:  # noqa: BLE001
        return False
    return res.returncode == 0 and Path(out_path).exists()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Final-cut QC (A/V, loudness, black/freeze/silence)")
    ap.add_argument("path", help="Đường dẫn file final mp4")
    ap.add_argument("--deep", action="store_true", help="Đếm thêm scene cuts")
    ap.add_argument("--expected-audio", type=float, default=None,
                    help="Thời lượng audio chuẩn của item (giây) để đối chiếu")
    ap.add_argument("--json", action="store_true", help="In JSON đầy đủ")
    args = ap.parse_args(argv)
    res = run_final_qc(args.path, expected_audio_dur=args.expected_audio, deep=args.deep)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print(f"ok={res['ok']} issues={res['issues']} "
              f"av_delta={res['av_delta_sec']} lufs={res['loudness_lufs']} tp={res['true_peak_dbfs']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
