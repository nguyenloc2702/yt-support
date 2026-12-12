"""Automated Video Clip Upload QC & Anti-Ken-Burns Gate (Pipeline v2 — Component 4).

Chặn clip lỗi kỹ thuật hoặc đứng im/Ken Burns giả animation ngay tại cửa
`POST /api/v1/todos/{item_id}/videos` trước khi tốn 3 lượt giám khảo Blind Gate:
  1. Hình học & chuẩn stream: decode được, 16:9 (±0.03), độ phân giải >= 1280x720.
  2. Thời lượng: nằm trong [expected_dur - 0.25s, expected_dur + 0.50s].
  3. Đo chuyển động cả 2 tầng trên mẫu 0.5s (fps=2, 160x90) + đầu-cuối:
     - `diff_start_end < 6.0 AND max_step_diff < 5.0` → hard 422 `clip_static_or_frozen`.
     - `median_halfsec_diff < 2.2` hoặc `comp_median_halfsec_diff < 2.2` (bù lia máy/pan)
       hoặc `max_frozen_run_sec >= 2.0` (đứng hình >= 2s liên tiếp) → hard 422 `clip_static_or_frozen`.
     - `diff_start_end < 12.0` hoặc `median_halfsec_diff < 3.0` hoặc `comp_median_halfsec_diff < 3.4`
       hoặc `max_frozen_run_sec >= 1.5` → cờ cảnh báo `SUSPECTED_LOW_MOTION_OR_KEN_BURNS`.
  4. Kiểm âm thanh lạ: phát hiện clip có baked audio lớn (> -40 dB).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import statistics
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageStat

from .store import Store

MIN_WIDTH = 1280
MIN_HEIGHT = 720
ASPECT_TARGET = 16.0 / 9.0
ASPECT_TOL = 0.03
DUR_UNDER_TOL = 0.25
DUR_OVER_TOL = 0.50
HARD_FROZEN_DIFF = 6.0
HARD_STEP_DIFF = 5.0
HARD_MEDIAN_HALFSEC_DIFF = 2.2
HARD_COMP_MEDIAN_DIFF = 2.2
HARD_MAX_FROZEN_RUN_SEC = 2.0
WARN_LOW_MOTION_DIFF = 12.0
WARN_MEDIAN_HALFSEC_DIFF = 3.0
WARN_COMP_MEDIAN_DIFF = 3.4
WARN_FROZEN_RUN_SEC = 1.5

_MEAN_VOL_RE = re.compile(r"mean_volume:\s*([-\d.]+)\s*dB")


class VideoQCError(Exception):
    def __init__(
        self,
        status_code: int,
        message: str,
        code: str = "video_qc_failed",
        metrics: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code
        self.metrics = metrics or {}


def _table_columns(store: Store, table: str) -> set[str]:
    rows = store.query(f"PRAGMA table_info({table})")
    return {str(r["name"]) for r in rows}


def ensure(store: Store) -> None:
    if "qc_meta_json" not in _table_columns(store, "todo_videos"):
        store.execute("ALTER TABLE todo_videos ADD COLUMN qc_meta_json TEXT")


def is_real_video_file(path: Path) -> bool:
    """Kiểm nhanh file có stream video đọc được bằng ffprobe không."""
    if os.environ.get("VIDEO_FAKE_FFMPEG"):
        return False
    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        return False
    try:
        res = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
        return res.returncode == 0 and "video" in (res.stdout or "")
    except Exception:
        return False


def _probe_streams(path: Path) -> dict[str, Any]:
    res = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration:stream=codec_type,width,height,r_frame_rate,avg_frame_rate",
            "-of", "json", str(path),
        ],
        stdin=subprocess.DEVNULL,
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    if res.returncode != 0:
        raise VideoQCError(422, f"Không decode được video clip: {res.stderr.strip()}", "clip_unreadable")
    try:
        data = json.loads(res.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise VideoQCError(422, f"ffprobe metadata lỗi: {exc}", "clip_unreadable")

    streams = data.get("streams") or []
    vstream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not vstream:
        raise VideoQCError(422, "File không chứa video stream.", "clip_no_video_stream")
    astream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    w = int(vstream.get("width") or 0)
    h = int(vstream.get("height") or 0)
    dur = float((data.get("format") or {}).get("duration") or 0.0)
    fps_raw = str(vstream.get("avg_frame_rate") or vstream.get("r_frame_rate") or "24/1")
    fps = 24.0
    if "/" in fps_raw:
        num, _, den = fps_raw.partition("/")
        try:
            d = float(den)
            fps = float(num) / d if d > 0 else 24.0
        except ValueError:
            fps = 24.0
    else:
        try:
            fps = float(fps_raw)
        except ValueError:
            fps = 24.0
    return {
        "width": w,
        "height": h,
        "duration_sec": round(dur, 3),
        "fps": round(fps, 3),
        "has_audio": astream is not None,
    }


def _extract_motion_metrics(path: Path, duration_sec: float) -> dict[str, float]:
    dur = max(0.3, float(duration_sec))
    w, h = 160, 90
    frame_bytes = w * h * 3
    res = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-y", "-v", "error", "-threads", "1",
            "-i", str(path),
            "-vf", f"fps=2,scale={w}:{h},format=rgb24",
            "-f", "rawvideo", "-",
        ],
        stdin=subprocess.DEVNULL,
        check=False,
        capture_output=True,
        timeout=30,
    )
    raw = res.stdout or b""
    n_frames = len(raw) // frame_bytes
    rgb_frames: list[Image.Image] = []
    if n_frames >= 2:
        rgb_frames = [
            Image.frombytes("RGB", (w, h), raw[i * frame_bytes:(i + 1) * frame_bytes])
            for i in range(n_frames)
        ]
    else:
        # Fallback cho clip rất ngắn (< 1s): lấy tối thiểu 2 frame ở đầu và cuối.
        fracs = (0.10, 0.30, 0.50, 0.70, 0.90)
        with tempfile.TemporaryDirectory(prefix="vqc_") as tmp:
            tmp_dir = Path(tmp)
            for idx, frac in enumerate(fracs):
                ts = max(0.0, min(dur - 0.04, dur * frac))
                out_png = tmp_dir / f"f_{idx}.png"
                subprocess.run(
                    [
                        "ffmpeg", "-nostdin", "-y", "-v", "error", "-threads", "1",
                        "-ss", f"{ts:.3f}", "-i", str(path),
                        "-frames:v", "1", "-vf", f"scale={w}:{h}",
                        str(out_png),
                    ],
                    stdin=subprocess.DEVNULL,
                    check=False,
                    capture_output=True,
                    timeout=15,
                )
                if out_png.exists():
                    rgb_frames.append(Image.open(out_png).convert("RGB"))

    if len(rgb_frames) < 2:
        return {
            "diff_start_end": 0.0,
            "max_step_diff": 0.0,
            "avg_step_diff": 0.0,
            "median_halfsec_diff": 0.0,
            "comp_median_halfsec_diff": 0.0,
            "max_frozen_run_sec": round(dur, 2),
        }

    def _mean_diff_rgb(a: Image.Image, b: Image.Image) -> float:
        stat = ImageStat.Stat(ImageChops.difference(a, b))
        return sum(stat.mean) / float(len(stat.mean))

    diff_start_end = _mean_diff_rgb(rgb_frames[0], rgb_frames[-1])
    # Lấy mẫu tối đa 5 mốc đều nhau để giữ tương thích thang đo diff_start_end/step cũ.
    sample_idx = sorted({
        round(p * (len(rgb_frames) - 1))
        for p in (0.0, 0.25, 0.5, 0.75, 1.0)
    })
    coarse_steps = [
        _mean_diff_rgb(rgb_frames[sample_idx[i]], rgb_frames[sample_idx[i + 1]])
        for i in range(len(sample_idx) - 1)
    ]

    # Đo chi tiết mỗi 0.5s trên kênh luma + bù dịch chuyển 2D chống Ken Burns / pan nhẹ.
    gray_frames = [im.convert("L") for im in rgb_frames]
    half_mads: list[float] = []
    comp_mads: list[float] = []
    frozen_steps = 0
    max_frozen_steps = 0
    cur_frozen = 0
    crop_box = (12, 8, w - 12, h - 8)
    shifts = [(dx, dy) for dy in (-3, -1, 0, 1, 3) for dx in (-4, -2, 0, 2, 4)]

    for i in range(len(gray_frames) - 1):
        g0, g1 = gray_frames[i], gray_frames[i + 1]
        d_img = ImageChops.difference(g0, g1)
        mad = float(ImageStat.Stat(d_img).mean[0])
        hist = d_img.histogram()
        total_px = sum(hist) or 1
        pct5 = (sum(hist[6:]) / float(total_px)) * 100.0
        half_mads.append(mad)

        if mad < 1.5 or pct5 < 3.5:
            frozen_steps += 1
            cur_frozen += 1
            if cur_frozen > max_frozen_steps:
                max_frozen_steps = cur_frozen
        else:
            cur_frozen = 0

        ref = g0.crop(crop_box)
        best_comp = float(ImageStat.Stat(ImageChops.difference(g1.crop(crop_box), ref)).mean[0])
        for dx, dy in shifts:
            if dx == 0 and dy == 0:
                continue
            shifted = g1.crop((12 + dx, 8 + dy, w - 12 + dx, h - 8 + dy))
            cm = float(ImageStat.Stat(ImageChops.difference(shifted, ref)).mean[0])
            if cm < best_comp:
                best_comp = cm
        comp_mads.append(best_comp)

    return {
        "diff_start_end": round(diff_start_end, 2),
        "max_step_diff": round(max(coarse_steps), 2) if coarse_steps else 0.0,
        "avg_step_diff": round(sum(coarse_steps) / len(coarse_steps), 2) if coarse_steps else 0.0,
        "median_halfsec_diff": round(statistics.median(half_mads), 2) if half_mads else 0.0,
        "comp_median_halfsec_diff": round(statistics.median(comp_mads), 2) if comp_mads else 0.0,
        "max_frozen_run_sec": round(max_frozen_steps * 0.5, 2),
        "frozen_steps": int(frozen_steps),
    }


def _check_audio_warning(path: Path) -> str | None:
    try:
        res = subprocess.run(
            ["ffmpeg", "-nostdin", "-y", "-i", str(path), "-af", "volumedetect", "-f", "null", os.devnull],
            stdin=subprocess.DEVNULL,
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
        m = _MEAN_VOL_RE.search(res.stderr or "")
        if m:
            mean_db = float(m.group(1))
            if mean_db > -40.0:
                return f"CLIP_CONTAINS_BAKED_AUDIO (mean_volume={mean_db:.1f} dB)"
    except Exception:
        pass
    return None


def inspect_clip(
    path: Path,
    expected_duration_sec: float | None = None,
    enforce_motion: bool = True,
    enforce_duration: bool = True,
    min_width: int = MIN_WIDTH,
    min_height: int = MIN_HEIGHT,
) -> dict[str, Any]:
    """Kiểm tra kỹ thuật & mức chuyển động của clip thật bằng ffprobe + ffmpeg + Pillow."""
    meta = _probe_streams(path)
    w, h, dur = meta["width"], meta["height"], meta["duration_sec"]
    if w <= 0 or h <= 0 or dur <= 0:
        raise VideoQCError(422, "Clip thiếu thông số width/height/duration hợp lệ.", "clip_unreadable", meta)

    ratio = w / float(h)
    if abs(ratio - ASPECT_TARGET) > ASPECT_TOL:
        raise VideoQCError(
            422,
            f"Sai tỷ lệ khung hình 16:9 ({w}x{h}, ratio={ratio:.3f}).",
            "clip_aspect_ratio_invalid",
            meta,
        )

    if enforce_motion and (w < min_width or h < min_height):
        raise VideoQCError(
            422,
            f"Độ phân giải quá thấp ({w}x{h}). Yêu cầu tối thiểu {min_width}x{min_height}.",
            "clip_resolution_too_low",
            meta,
        )

    if enforce_duration and expected_duration_sec is not None and expected_duration_sec > 0:
        min_d = max(0.3, expected_duration_sec - DUR_UNDER_TOL)
        max_d = expected_duration_sec + DUR_OVER_TOL
        if not (min_d <= dur <= max_d):
            raise VideoQCError(
                422,
                f"Thời lượng clip {dur:.2f}s ngoài ngưỡng chuẩn [{min_d:.2f}s, {max_d:.2f}s] (kịch bản {expected_duration_sec:.2f}s).",
                "clip_duration_out_of_range",
                {**meta, "expected_duration_sec": round(expected_duration_sec, 3)},
            )

    motion = _extract_motion_metrics(path, dur)
    med_hs = float(motion.get("median_halfsec_diff") or 0.0)
    comp_hs = float(motion.get("comp_median_halfsec_diff") or 0.0)
    frz_sec = float(motion.get("max_frozen_run_sec") or 0.0)
    low_dense = (
        med_hs < HARD_MEDIAN_HALFSEC_DIFF
        or comp_hs < HARD_COMP_MEDIAN_DIFF
        or frz_sec >= HARD_MAX_FROZEN_RUN_SEC
    )
    if enforce_motion and (
        (motion["diff_start_end"] < HARD_FROZEN_DIFF and motion["max_step_diff"] < HARD_STEP_DIFF)
        or low_dense
    ):
        raise VideoQCError(
            422,
            f"Clip bị đứng hình / quá ít animation (diff_start_end={motion['diff_start_end']}, "
            f"median_halfsec={med_hs}, comp_median={comp_hs}, max_frozen_run={frz_sec}s). "
            "Yêu cầu chuyển động chủ thể thật liên tục, không đóng băng >= 2s hoặc Ken Burns yếu.",
            "clip_static_or_frozen",
            {**meta, **motion},
        )

    motion_warning = None
    if (
        motion["diff_start_end"] < WARN_LOW_MOTION_DIFF
        or med_hs < WARN_MEDIAN_HALFSEC_DIFF
        or comp_hs < WARN_COMP_MEDIAN_DIFF
        or frz_sec >= WARN_FROZEN_RUN_SEC
    ):
        motion_warning = (
            f"SUSPECTED_LOW_MOTION_OR_KEN_BURNS "
            f"(diff_start_end={motion['diff_start_end']}, median_halfsec={med_hs}, "
            f"comp_median={comp_hs}, max_frozen_run={frz_sec}s)"
        )

    audio_warning = _check_audio_warning(path) if meta["has_audio"] else None

    return {
        **meta,
        **motion,
        "expected_duration_sec": round(float(expected_duration_sec), 3) if expected_duration_sec else None,
        "motion_warning": motion_warning,
        "audio_warning": audio_warning,
        "inspected_at": time.time(),
    }
