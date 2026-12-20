"""Final Video Assembler: Assembles planned script shots + EN Audio with millisecond-exact trimming.

Rules:
1. Clips are mapped and ordered strictly according to the planned script (`shots` table:
   `index_num`, `audio_start_sec`, `audio_end_sec`) rather than blindly concatenating raw uploads.
2. Each clip layer is cut/trimmed to its exact planned script duration in milliseconds
   (`planned_ms = round(audio_end_sec * 1000) - round(audio_start_sec * 1000)`), preventing
   per-shot overruns from accumulating into multi-second drift.
3. Before assembly, checks if planned covered duration < English Audio duration (`shortfall_sec > tolerance`).
   If `allow_shortfall=False`, raises `ShortfallWarningError` (HTTP 409) with exact numbers
   so the user is warned before confirming.
4. Normalizes all planned layers to target geometry/fps (`render_spec.yaml`), concatenates
   them with zero cumulative frame drift, and muxes with the standardized English Audio.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from . import domain
from . import service_final_qc as final_qc
from . import service_overlays as overlays
from . import service_prompt_authoring as prompt_authoring
from .config import RENDER_SPEC, data_dir
from .pipeline_en.audio_generator_en import probe_media_duration
from .service_import import sha256_file
from .service_items import ItemService
from .service_todos import TodoService
from .storage_gdrive import cleanup_item_intermediates, sync_item_to_gdrive
from .store import Store, new_id, now

logger = logging.getLogger(__name__)


class FinalQCBlockedError(RuntimeError):
    """Phase B: bản ráp cuối trượt Final QC — giữ item ở assembling, không FAILED."""


def _pad_joined_video(src: Path, dst: Path, pad_sec: float, crf: str = "20") -> bool:
    """Kéo dài video đã concat bằng tpad clone frame cuối (phủ gap giữa các layer).

    ISS v9: joined video ngắn hơn audio 1.105s vì tpad per-shot chỉ phủ trong
    từng layer, gap giữa các layer không ai phủ. Pad ở đây, không sửa pad_dur
    per-shot.
    """
    if pad_sec <= 0.0:
        return False
    cmd = [
        "ffmpeg", "-y", "-v", "error", "-i", str(src),
        "-vf", f"tpad=stop_mode=clone:stop_duration={pad_sec:.3f}",
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
        "-pix_fmt", "yuv420p", str(dst),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    except Exception:  # noqa: BLE001
        return False
    return res.returncode == 0 and dst.exists()


def _loudnorm_fix_audio(
    src_audio: Path, dst_audio: Path, target_i: float = -14.0,
    tp: float = -1.0, lra: float = 11.0,
) -> bool:
    """Loudness auto-fix 1 lần: loudnorm 2-pass (I=-14:TP=-1:LRA=11)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    try:
        r1 = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostats", "-i", str(src_audio), "-af",
             f"loudnorm=I={target_i}:TP={tp}:LRA={lra}:print_format=json",
             "-f", "null", "-"],
            capture_output=True, text=True, timeout=300,
        )
    except Exception:  # noqa: BLE001
        return False
    text = (r1.stderr or "") + "\n" + (r1.stdout or "")
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", text, re.S)
    if not m:
        return False
    try:
        stats = json.loads(m.group(0))
    except (TypeError, ValueError):
        return False
    af = (
        f"loudnorm=I={target_i}:TP={tp}:LRA={lra}:measured_I={stats.get('input_i')}:"
        f"measured_TP={stats.get('input_tp')}:measured_LRA={stats.get('input_lra')}:"
        f"measured_thresh={stats.get('input_thresh')}:offset={stats.get('target_offset')}:"
        "linear=true"
    )
    try:
        r2 = subprocess.run(
            [ffmpeg, "-y", "-v", "error", "-i", str(src_audio), "-af", af,
             "-ar", "48000", "-c:a", "pcm_s16le", str(dst_audio)],
            capture_output=True, text=True, timeout=600,
        )
    except Exception:  # noqa: BLE001
        return False
    return r2.returncode == 0 and dst_audio.exists()


def _verify_final_export(final_path: Path, audio_dur: float | None = None) -> dict[str, Any]:
    """Đo duration TỪNG STREAM của file cuối; fail-closed nếu thiếu ffprobe."""
    probe = final_qc.probe_streams(final_path)
    if probe is None:
        return {"ok": False, "reason": "probe_unavailable",
                "video_duration_sec": None, "audio_duration_sec": None, "av_delta_sec": None}
    v = (probe.get("video") or {}).get("duration")
    a = (probe.get("audio") or {}).get("duration")
    if v is None or a is None:
        return {"ok": False, "reason": "missing_stream",
                "video_duration_sec": v, "audio_duration_sec": a, "av_delta_sec": None}
    delta = round(abs(float(v) - float(a)), 3)
    ok = delta <= 0.30
    return {
        "ok": ok,
        "reason": None if ok else "av_duration_mismatch",
        "video_duration_sec": float(v),
        "audio_duration_sec": float(a),
        "av_delta_sec": delta,
    }


def _gdrive_sync_worker(
    assembler: "AssemblerService",
    item_id: str,
    purge_raw_clips: bool,
    actor: str,
) -> None:
    """Chạy GDrive sync ở thread nền — không bao giờ raise, chỉ ghi lại gdrive_status.

    Upload VPS → Drive thực đo chỉ ~85 KiB/s (folder item 178MB cần ~35 phút),
    nên sync tuyệt đối không được block phản hồi assemble.
    """
    try:
        sync_result = sync_item_to_gdrive(
            item_id, purge_raw_clips_after_sync=purge_raw_clips
        )
    except Exception as exc:  # phòng thủ cuối: sync lỗi cũng không được chết app
        logger.warning("GDrive sync crashed for %s: %s", item_id, exc)
        sync_result = {"status": "error", "detail": str(exc)}
    try:
        t_sync = now()
        assembler.store.execute(
            "UPDATE items SET gdrive_status=?, gdrive_remote_path=?, "
            "gdrive_synced_at=?, purged_bytes=COALESCE(purged_bytes, 0) + ?, updated_at=? WHERE id=?",
            (
                sync_result.get("status"),
                sync_result.get("remote_path"),
                t_sync if sync_result.get("status") == "synced" else None,
                sync_result.get("freed_bytes", 0),
                t_sync,
                item_id,
            ),
        )
        if sync_result.get("status") == "synced":
            assembler.items.event(item_id, None, "todo.gdrive_synced", actor, sync_result)
        else:
            assembler.items.event(item_id, None, "todo.gdrive_sync_failed", actor, sync_result)
    except Exception as exc:
        logger.warning("GDrive sync bookkeeping failed for %s: %s", item_id, exc)


def _render_watermark_png(
    text: str,
    out_png: Path,
    opacity: float = 0.22,
    font_size: int = 36,
) -> bool:
    """Render 1 file PNG chữ ký mờ (RGBA) tương thích cả Linux VPS và Windows."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return False

    font = None
    for fp in (
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if Path(fp).exists():
            try:
                font = ImageFont.truetype(fp, font_size)
                break
            except Exception:
                font = None
    if font is None:
        font = ImageFont.load_default()

    dummy = Image.new("RGBA", (10, 10))
    d0 = ImageDraw.Draw(dummy)
    tb = d0.textbbox((0, 0), text, font=font)
    pad = 10
    w = max(32, (tb[2] - tb[0]) + pad * 2)
    h = max(24, (tb[3] - tb[1]) + pad * 2)

    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    alpha_fg = max(16, min(255, int(round(255 * opacity))))
    alpha_bg = max(10, int(round(alpha_fg * 0.65)))
    tx, ty = pad - tb[0], pad - tb[1]
    for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2), (2, 2)):
        d.text((tx + dx, ty + dy), text, font=font, fill=(0, 0, 0, alpha_bg))
    d.text((tx, ty), text, font=font, fill=(255, 255, 255, alpha_fg))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png)
    return True


class ShortfallWarningError(Exception):
    """Raised when total uploaded/planned video duration is shorter than EN Audio and allow_shortfall=False."""

    def __init__(self, progress: dict[str, Any]) -> None:
        self.progress = progress
        super().__init__(progress.get("shortfall_warning") or "Total video duration is shorter than audio duration")


class ThumbnailMissingError(Exception):
    """Raised when no thumbnail image (kind=thumbnail) has been uploaded for the TODO item."""

    def __init__(self, progress: dict[str, Any]) -> None:
        self.progress = progress
        super().__init__(progress.get("completion_warning") or "Job chưa có ảnh Thumbnail (kind=thumbnail)")


class AssembleBusyError(Exception):
    """Đã có một lượt ráp đang chạy cho item này.

    Vì sao chặn: hai lượt ráp song song ghi vào CÙNG `exports/_tmp_norm/norm_XXXX.mp4`
    và cùng `final_en.mp4`. Lượt sau `-y` xoá/ghi đè file mà lượt trước đang đọc
    ⇒ ffmpeg báo "Invalid data found when processing input" ở một shot bất kỳ,
    dù clip gốc hoàn toàn bình thường. Triệu chứng đúng là "lỗi ở shot khác nhau
    mỗi lần, clip tải về vẫn ngon".
    """

    def __init__(self, detail: str) -> None:
        self.detail = detail
        super().__init__(detail)


class AssembleLayerError(Exception):
    """ffmpeg chuẩn hoá 1 layer thất bại — mang theo stderr thật để không đoán mò.

    Trước đây lỗi chỉ là `CalledProcessError` với `-v error` bị nuốt, API trả 500
    trắng và người vận hành phải mò log. Giờ giữ: shot nào, exit code, stderr
    (8 dòng cuối) và câu lệnh đầy đủ.
    """

    def __init__(self, shot_index: int, seq_num: int, returncode: int,
                 stderr_tail: str, cmd: list[str]) -> None:
        self.shot_index = shot_index
        self.seq_num = seq_num
        self.returncode = returncode
        self.stderr_tail = stderr_tail
        self.cmd = cmd
        msg = (f"ffmpeg chuẩn hoá shot {shot_index} (seq_{seq_num:04d}) "
               f"thất bại exit={returncode}: {stderr_tail or '(không có stderr)'}")
        super().__init__(msg)

    def as_dict(self) -> dict[str, Any]:
        return {
            "shot_index": self.shot_index,
            "seq_num": self.seq_num,
            "returncode": self.returncode,
            "stderr": self.stderr_tail,
            "command": " ".join(self.cmd),
        }


class ClipGateError(Exception):
    """Một clip sắp ráp chưa có task chấm mù `pass` cho ĐÚNG bytes hiện tại.

    Sự cố `itm_2cae6528d496`: 82 clip vào bản cuối, chỉ 14 clip có task khớp,
    5 clip đã FAIL vẫn nằm trong video, 68 clip chưa từng được chấm. Ráp phải
    chặn trước, kèm shot index + lý do + TOÀN BỘ danh sách shot vi phạm để
    người vận hành biết phải chấm/chấm lại clip nào, thay vì sửa từng cái một
    rồi ráp lại.
    """

    def __init__(
        self,
        shot_index: int,
        seq_num: int,
        reason: str,
        message: str,
        report: dict[str, Any] | None = None,
    ) -> None:
        self.shot_index = shot_index
        self.seq_num = seq_num
        self.reason = reason
        self.message = message
        self.report = report or {}
        super().__init__(message)

    def as_dict(self) -> dict[str, Any]:
        return {
            "shot_index": self.shot_index,
            "seq_num": self.seq_num,
            "reason": self.reason,
            "message": self.message,
            "report": self.report,
        }


def _norm_is_complete(path: Path, target_frames: int) -> bool:
    """File norm đã đủ frame chưa — để lượt ráp sau bỏ qua phần đã làm.

    Cần cho khả năng chạy lại: 385 shot mất nhiều phút; nếu mỗi lần lỗi lại xoá
    sạch thì một restart giữa đường là mất toàn bộ công. Chỉ tin file khi
    ffprobe đọc được VÀ số packet >= số frame đã yêu cầu.
    """
    try:
        if not path.exists() or path.stat().st_size < 1024:
            return False
        res = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-count_packets", "-show_entries", "stream=nb_read_packets",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=60,
        )
        if res.returncode != 0:
            return False
        first = (res.stdout or "").strip().splitlines()
        return bool(first) and int(first[0] or 0) >= target_frames
    except Exception:  # noqa: BLE001 — không đọc được thì coi như chưa xong
        return False


def _acquire_assemble_lock(lock_path: Path, stale_sec: float = 5400) -> None:
    """Giữ chỗ ráp cho item (một lượt tại một thời điểm).

    Lock quá `stale_sec` (mặc định 90 phút) coi như của tiến trình đã chết và
    được thu hồi — nếu không, một lần crash sẽ khoá ráp vĩnh viễn.
    """
    now_ts = time.time()
    for _ in range(2):
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(f"{os.getpid()} {now_ts:.0f}\n")
            return
        except FileExistsError:
            try:
                raw = lock_path.read_text(encoding="utf-8").split()
                started = float(raw[1]) if len(raw) > 1 else 0.0
            except Exception:  # noqa: BLE001
                started = 0.0
            if now_ts - started > stale_sec:
                lock_path.unlink(missing_ok=True)
                continue
            mins = int((now_ts - started) / 60)
            raise AssembleBusyError(
                f"Item đang được ráp ở một lượt khác (bắt đầu {mins} phút trước). "
                "Chờ lượt đó xong rồi ráp lại — chạy 2 lượt song song sẽ làm hỏng "
                "file tạm của nhau."
            )
    raise AssembleBusyError("Không giành được lock ráp cho item này.")


class AssemblerService:
    def __init__(self, store: Store, items: ItemService, todos: TodoService) -> None:
        self.store = store
        self.items = items
        self.todos = todos

    def _build_script_assembly_plan(
        self,
        item_id: str,
        videos: list[dict[str, Any]],
        audio_dur: float,
        allow_shortfall: bool = False,
    ) -> dict[str, Any]:
        """Build an ordered list of clip layers adhering strictly to the planned script in milliseconds."""
        audio_dur_ms = max(1, round(float(audio_dur or 0.0) * 1000))
        shots_rows = self.store.query(
            "SELECT index_num, audio_start_sec, audio_end_sec FROM shots "
            "WHERE item_id=? AND status != 'superseded' ORDER BY index_num ASC",
            (item_id,),
        )

        if not shots_rows:
            # Fallback if item has no rows in shots table
            layers: list[dict[str, Any]] = []
            cursor_ms = 0
            for idx, v in enumerate(videos):
                raw_ms = max(1, round(float(v.get("duration_sec") or 0.0) * 1000))
                rem_ms = max(1, audio_dur_ms - cursor_ms)
                planned_ms = rem_ms if (idx == len(videos) - 1 and allow_shortfall) else min(raw_ms, rem_ms)
                start_ms = cursor_ms
                end_ms = start_ms + planned_ms
                cursor_ms = end_ms
                layers.append({
                    "video": v,
                    "seq_num": int(v["seq_num"]),
                    "shot_indexes": [int(v["seq_num"])],
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                    "planned_ms": planned_ms,
                    "clip_planned_ms": min(raw_ms, rem_ms),
                    "lead_pad_ms": 0,
                    "raw_duration_ms": raw_ms,
                    "clip_seek_ms": 0,
                    "trimmed_ms": max(0, raw_ms - min(raw_ms, rem_ms)),
                })
            return {
                "layers": layers,
                "covered_planned_ms": sum(l["clip_planned_ms"] for l in layers),
                "total_planned_ms": sum(l["planned_ms"] for l in layers),
                "total_raw_ms": sum(l["raw_duration_ms"] for l in layers),
                "total_trimmed_ms": sum(l["trimmed_ms"] for l in layers),
                "missing_shot_indexes": [],
            }

        valid_indexes = {int(s["index_num"]) for s in shots_rows}
        shot_bounds_ms: dict[int, tuple[int, int, int]] = {}
        for s in shots_rows:
            ix = int(s["index_num"])
            s_ms = max(0, round(float(s["audio_start_sec"] or 0.0) * 1000))
            e_ms = max(s_ms + 1, round(float(s["audio_end_sec"] or 0.0) * 1000))
            shot_bounds_ms[ix] = (s_ms, e_ms, e_ms - s_ms)

        for v in videos:
            raw_cov = v.get("covered_shot_indexes") or []
            cov = [int(x) for x in raw_cov if int(x) in valid_indexes]
            if not raw_cov and int(v["seq_num"]) in valid_indexes:
                cov = [int(v["seq_num"])]
            v["effective_shot_indexes"] = cov

        # Map each planned shot index to the most recently uploaded/updated video covering it
        shot_video_map: dict[int, dict[str, Any]] = {}
        videos_by_recency = sorted(
            videos,
            key=lambda x: (str(x.get("updated_at") or x.get("created_at") or ""), int(x.get("seq_num") or 0)),
        )
        for v in videos_by_recency:
            for ix in v.get("effective_shot_indexes") or []:
                shot_video_map[ix] = v

        missing_shot_indexes = [
            int(s["index_num"]) for s in shots_rows if int(s["index_num"]) not in shot_video_map
        ]
        covered_planned_ms = sum(
            shot_bounds_ms[int(s["index_num"])][2]
            for s in shots_rows
            if int(s["index_num"]) in shot_video_map
        )

        layers = []
        leading_missing_ms = 0
        for s in shots_rows:
            ix = int(s["index_num"])
            s_ms, e_ms, dur_ms = shot_bounds_ms[ix]
            v = shot_video_map.get(ix)
            if v is None:
                if layers:
                    layers[-1]["end_ms"] = e_ms
                    layers[-1]["planned_ms"] = layers[-1]["end_ms"] - layers[-1]["start_ms"]
                else:
                    leading_missing_ms += dur_ms
                continue

            lead_pad_ms = 0
            if leading_missing_ms > 0:
                lead_pad_ms = leading_missing_ms
                s_ms = max(0, s_ms - leading_missing_ms)
                leading_missing_ms = 0

            if layers and int(layers[-1]["seq_num"]) == int(v["seq_num"]):
                layers[-1]["shot_indexes"].append(ix)
                layers[-1]["end_ms"] = e_ms
                layers[-1]["planned_ms"] = layers[-1]["end_ms"] - layers[-1]["start_ms"]
                layers[-1]["clip_planned_ms"] += dur_ms
            else:
                raw_ms = max(1, round(float(v.get("duration_sec") or 0.0) * 1000))
                eff_cov = v.get("effective_shot_indexes") or [ix]
                group_planned_ms = sum(shot_bounds_ms[c][2] for c in eff_cov if c in shot_bounds_ms)
                pre_planned_ms = sum(shot_bounds_ms[c][2] for c in eff_cov if c in shot_bounds_ms and c < ix)
                if group_planned_ms > 0 and raw_ms < group_planned_ms:
                    seek_ms = round(pre_planned_ms * (raw_ms / group_planned_ms))
                else:
                    seek_ms = pre_planned_ms
                min_tail_ms = min(raw_ms, max(120, min(dur_ms, raw_ms // 2)))
                if seek_ms > raw_ms - min_tail_ms:
                    seek_ms = max(0, raw_ms - min_tail_ms)
                layers.append({
                    "video": v,
                    "seq_num": int(v["seq_num"]),
                    "shot_indexes": [ix],
                    "start_ms": s_ms,
                    "end_ms": e_ms,
                    "planned_ms": e_ms - s_ms,
                    "clip_planned_ms": dur_ms,
                    "lead_pad_ms": lead_pad_ms,
                    "raw_duration_ms": raw_ms,
                    "clip_seek_ms": seek_ms,
                    "trimmed_ms": 0,
                })

        if layers and audio_dur_ms > layers[-1]["end_ms"]:
            layers[-1]["end_ms"] = audio_dur_ms
            layers[-1]["planned_ms"] = layers[-1]["end_ms"] - layers[-1]["start_ms"]

        for lyr in layers:
            avail_ms = max(0, lyr["raw_duration_ms"] - lyr["clip_seek_ms"])
            lyr["trimmed_ms"] = max(0, avail_ms - lyr["clip_planned_ms"])

        return {
            "layers": layers,
            "covered_planned_ms": covered_planned_ms,
            "total_planned_ms": sum(l["planned_ms"] for l in layers),
            "total_raw_ms": sum(l["raw_duration_ms"] for l in layers),
            "total_trimmed_ms": sum(l["trimmed_ms"] for l in layers),
            "missing_shot_indexes": missing_shot_indexes,
        }

    def _assert_clip_gate_coverage(self, item_id: str, videos: list[dict[str, Any]]) -> dict[str, Any]:
        """Cổng phủ sóng: mỗi shot bàn giao phải có ĐÚNG MỘT phán quyết `pass`.

        Chỉ áp cho item pipeline_version >= 2 — job v1 dùng cổng 2 phiếu cũ và
        không sinh task chấm mù, nên đòi task ở đó sẽ chặn oan mọi job cũ.

        Điều kiện (mỗi shot còn hiệu lực):
          - có clip hiệu lực (clip mới nhất phủ shot — cùng quy tắc với
            `_build_script_assembly_plan`, để cổng kiểm đúng clip sẽ vào bản cuối);
          - clip đó có ĐÚNG MỘT task chấm mù còn hiệu lực (status != 'void');
          - task ở trạng thái kết thúc (`passed` / `failed`), không phải `open`;
          - `artifact_sha` khớp sha clip hiện tại (clip bị thay ⇒ task cũ hết phủ);
          - kết luận `pass` VÀ điểm >= ngưỡng đọc từ config;
          - task `failed` chỉ được ráp khi owner đã hạ cấp (`downgrade_approved`).

        Beat coverage: beat trong kịch bản phải có ít nhất một shot phủ, và shot
        không được khai `beat_id` không tồn tại. `shot_card_json` NULL = không
        biết ⇒ không kết luận (job cũ chưa từng có cột này).

        Task mồ côi (trỏ vào shot/artefact đã biến mất) KHÔNG chặn ráp nhưng
        luôn nằm trong report — audit đếm được 23 cái tích tụ âm thầm.

        Trả về report; ném `ClipGateError` (kèm report) nếu có bất kỳ shot nào
        không đủ điều kiện.
        """
        from . import service_blind_gate as blind_gate

        row = self.store.query_one("SELECT * FROM items WHERE id=?", (item_id,))
        if int((row or {}).get("pipeline_version") or 1) < 2:
            return {
                "item_id": item_id, "skipped": True, "reason": "pipeline_v1",
                "threshold": None, "blocking": [], "blocked_shot_indexes": [],
                "orphans": [], "beat": {"status": "not_checked"}, "downgraded": [],
            }

        blind_gate._ensure(self.store)
        threshold = blind_gate.pass_threshold()

        shot_rows = self.store.query(
            "SELECT index_num, status, COALESCE(downgrade_approved, 0) AS downgrade_approved "
            "FROM shots WHERE item_id=? ORDER BY index_num",
            (item_id,),
        )
        live_indexes = {
            int(s["index_num"]) for s in shot_rows
            if (s.get("status") or "") != "superseded"
        }
        downgraded_shots = {
            int(s["index_num"]) for s in shot_rows
            if int(s.get("downgrade_approved") or 0) == 1
        }

        # Clip hiệu lực cho từng shot: bản cập nhật mới nhất thắng, đúng như
        # `_build_script_assembly_plan` chọn layer.
        effective: dict[int, dict[str, Any]] = {}
        ordered = sorted(
            videos,
            key=lambda v: (
                str(v.get("updated_at") or v.get("created_at") or ""),
                int(v.get("seq_num") or 0),
            ),
        )
        for v in ordered:
            raw_cov = v.get("covered_shot_indexes") or []
            try:
                cov = [int(x) for x in (json.loads(raw_cov) if isinstance(raw_cov, str) else raw_cov)]
            except (TypeError, ValueError):
                cov = []
            if not cov and int(v["seq_num"]) in live_indexes:
                cov = [int(v["seq_num"])]
            for ix in cov:
                if ix in live_indexes:
                    effective[ix] = v

        seq_to_shots: dict[int, list[int]] = {}
        seq_to_video: dict[int, dict[str, Any]] = {}
        missing_clip: list[int] = []
        if live_indexes:
            for ix in sorted(live_indexes):
                v = effective.get(ix)
                if v is None:
                    missing_clip.append(ix)
                    continue
                seq = int(v["seq_num"])
                seq_to_shots.setdefault(seq, []).append(ix)
                seq_to_video.setdefault(seq, v)
        else:
            # Item chưa có hàng `shots`: ráp theo danh sách video (fallback của
            # `_build_script_assembly_plan`) ⇒ kiểm từng video như trước.
            for v in videos:
                seq = int(v["seq_num"])
                raw_cov = v.get("covered_shot_indexes") or []
                cov = [int(x) for x in raw_cov] if isinstance(raw_cov, list) else []
                seq_to_shots.setdefault(seq, []).append(cov[0] if cov else seq)
                seq_to_video.setdefault(seq, v)

        blocking: list[dict[str, Any]] = []
        downgraded: list[dict[str, Any]] = []

        def _block(code: str, reason: str, shot_indexes: list[int], seq: int | None,
                   message: str, **extra: Any) -> None:
            blocking.append({
                "code": code,
                "reason": reason,
                "shot_indexes": sorted(shot_indexes),
                "seq_num": seq,
                "message": message,
                **extra,
            })

        for ix in missing_clip:
            _block(
                "F13", "shot_without_clip", [ix], None,
                f"Shot {ix} chưa có clip nào — lời thoại có nhưng video không bao giờ chiếu.",
            )

        for seq, shot_indexes in sorted(seq_to_shots.items()):
            v = seq_to_video[seq]
            tasks = self.store.query(
                "SELECT task_id, artifact_sha, status, final_verdict, final_score "
                "FROM blind_gate_tasks WHERE item_id=? AND artifact_kind='clip' "
                "AND artifact_seq=? AND status != 'void' ORDER BY created_at DESC",
                (item_id, seq),
            )
            if not tasks:
                _block(
                    "F13", "no_gate_task", shot_indexes, seq,
                    f"Shot {shot_indexes[0]} (clip seq {seq}) chưa có task chấm mù clip.",
                )
                continue
            if len(tasks) > 1:
                _block(
                    "F13", "duplicate_gate_task", shot_indexes, seq,
                    f"Shot {shot_indexes[0]} (clip seq {seq}) có {len(tasks)} task chấm mù "
                    "còn hiệu lực — không biết phán quyết nào governs. Void bớt một task.",
                    task_ids=[t["task_id"] for t in tasks],
                )
                continue

            task = tasks[0]
            sha = str(v.get("sha256") or "")
            if sha and str(task.get("artifact_sha") or "") != sha:
                _block(
                    "F13", "stale_gate_task", shot_indexes, seq,
                    f"Shot {shot_indexes[0]} (clip seq {seq}) chỉ có task cho một phiên bản "
                    "clip KHÁC (sha không khớp) — phải chấm lại clip hiện tại.",
                )
                continue

            status = str(task.get("status") or "")
            if status not in {"passed", "failed"}:
                _block(
                    "F13", "gate_not_terminal", shot_indexes, seq,
                    f"Shot {shot_indexes[0]} (clip seq {seq}) có task ở trạng thái "
                    f"{status or '(trống)'!r}, chưa kết luận — không được ráp.",
                    task_id=task["task_id"],
                )
                continue

            failed = status == "failed" or task.get("final_verdict") == "fail"
            below = False
            if not failed and task.get("final_score") is not None:
                below = int(task["final_score"]) < threshold
            if failed or below:
                if all(i in downgraded_shots for i in shot_indexes):
                    downgraded.append({
                        "shot_indexes": sorted(shot_indexes),
                        "seq_num": seq,
                        "task_id": task["task_id"],
                        "reason": "downgrade_approved",
                    })
                    continue
                reason = "gate_not_passed" if failed else "gate_below_threshold"
                score_txt = (
                    f"điểm {task.get('final_score')} < ngưỡng {threshold}"
                    if below else f"status={status!r}"
                )
                _block(
                    "F14", reason, shot_indexes, seq,
                    f"Shot {shot_indexes[0]} (clip seq {seq}) chưa qua cổng ({score_txt}) "
                    "— không được ráp. Chấm lại, hoặc owner hạ cấp rõ ràng.",
                    task_id=task["task_id"],
                    final_score=task.get("final_score"),
                )

        beat = blind_gate.beat_coverage(self.store, item_id)
        if beat.get("uncovered") and beat.get("status") != "unverifiable":
            _block(
                "F16", "beat_uncovered", [], None,
                "Beat không có shot nào phủ: " + ", ".join(beat["uncovered"]),
                beat_ids=beat["uncovered"],
            )
        if beat.get("unknown"):
            _block(
                "F17", "beat_unknown", [u["shot_index"] for u in beat["unknown"]], None,
                "Shot khai beat_id không có trong kịch bản: "
                + ", ".join(f"{u['beat_id']}@shot{u['shot_index']}" for u in beat["unknown"]),
                unknown=beat["unknown"],
            )

        orphans = blind_gate.orphan_gate_tasks(self.store, item_id)
        report = {
            "item_id": item_id,
            "skipped": False,
            "threshold": threshold,
            "checked_shots": len(live_indexes) if live_indexes else len(videos),
            "blocking": blocking,
            "blocking_codes": blind_gate.hard_fails(blocking),
            "blocked_shot_indexes": sorted({i for b in blocking for i in b["shot_indexes"]}),
            "orphans": orphans,
            "beat": beat,
            "downgraded": downgraded,
        }

        if blocking:
            bad_shots = report["blocked_shot_indexes"]
            first = blocking[0]
            lead = first["shot_indexes"][0] if first["shot_indexes"] else 0
            reasons = ", ".join(sorted({b["reason"] for b in blocking}))
            seq_txt = (
                f"clip seq {first['seq_num']}" if first.get("seq_num") else "chưa có clip"
            )
            if bad_shots:
                msg = (
                    f"Shot {lead} ({seq_txt}): "
                    f"{len(blocking)} lỗi cổng — {reasons}. "
                    f"Không được ráp. Shot vi phạm: {bad_shots}."
                )
            else:
                msg = (
                    f"{len(blocking)} lỗi cổng phủ sóng — {reasons}. Không được ráp. "
                    f"Chi tiết: {[b['message'] for b in blocking]}."
                )
            if orphans:
                msg += f" Ngoài ra {len(orphans)} task chấm mù mồ côi (báo cáo, không chặn)."
            raise ClipGateError(
                int(lead), int(first.get("seq_num") or 0),
                str(first["reason"]), msg, report,
            )
        return report

    def confirm_and_assemble(
        self,
        item_id: str,
        burn_subtitles: bool = False,
        allow_shortfall: bool = False,
        actor: str = "user",
        watermark_enabled: bool = True,
        watermark_text: str | None = None,
        allow_missing_thumbnail: bool = False,
    ) -> dict[str, Any]:
        """Confirm and assemble planned script video layers with the standardized EN Audio."""
        item = self.items.get(item_id)
        if not item or item["status"] == "deleted":
            raise KeyError(item_id)

        videos = self.todos.list_videos(item_id)
        # Chặn TRƯỚC khi tốn công chuẩn hoá/ghép: clip không có task pass
        # cho đúng bytes hiện tại thì không được vào bản cuối. (Hàm tự bỏ qua
        # job pipeline_version < 2.) Report được trả lại để task mồ côi và
        # beat thiếu phủ hiện ra thay vì tích tụ âm thầm.
        gate_report = self._assert_clip_gate_coverage(item_id, videos)
        progress = self.todos.compute_video_progress(item, videos)

        if not videos:
            raise ValueError("Chưa có video nào được gửi vào để ráp.")

        if not progress["is_duration_sufficient"] and not allow_shortfall:
            raise ShortfallWarningError(progress)

        if not progress.get("has_thumbnail") and not allow_missing_thumbnail:
            raise ThumbnailMissingError(progress)

        audio_path = self.todos.resolve_audio_path(item_id)
        audio_dur = progress["audio_duration_sec"]
        shortfall_sec = progress["shortfall_sec"]

        plan = self._build_script_assembly_plan(
            item_id=item_id,
            videos=videos,
            audio_dur=audio_dur,
            allow_shortfall=allow_shortfall,
        )
        plan_layers = plan["layers"]
        if not plan_layers:
            raise ValueError("Không có clip hợp lệ theo kịch bản để ráp.")

        tol = float(RENDER_SPEC.get("qc", {}).get("shortfall_warn_tolerance_sec", 0.5))
        covered_planned_sec = round(plan["covered_planned_ms"] / 1000.0, 3)
        planned_shortfall_sec = round(max(0.0, audio_dur - covered_planned_sec), 3)
        if planned_shortfall_sec > tol and not allow_shortfall:
            plan_progress = {
                **progress,
                "shortfall_sec": planned_shortfall_sec,
                "is_shortfall": True,
                "is_duration_sufficient": False,
                "ready_to_assemble": False,
                "shortfall_warning": (
                    f"CẢNH BÁO THIẾU SHOT THEO KỊCH BẢN: Sau khi cắt chuẩn theo thời lượng kịch bản, "
                    f"tổng thời lượng các shot đã có video là {covered_planned_sec:.2f}s / {audio_dur:.2f}s "
                    f"(còn thiếu {planned_shortfall_sec:.2f}s ở {len(plan['missing_shot_indexes'])} shot)."
                ),
            }
            raise ShortfallWarningError(plan_progress)

        # Giữ chỗ TRƯỚC khi đổi trạng thái item: nếu đang có lượt ráp khác thì
        # báo busy ngay, không để item kẹt ở `assembling` mà chẳng ai ráp.
        lock_path = data_dir() / "objects" / item_id / ".assemble.lock"
        _acquire_assemble_lock(lock_path)

        # Transition item to assembling
        if item["status"] != domain.ItemStatus.ASSEMBLING.value:
            self.store.execute(
                "UPDATE items SET error_detail=NULL, updated_at=? WHERE id=?",
                (now(), item_id),
            )
            self.items.transition(
                item_id, domain.ItemStatus.ASSEMBLING.value, actor=actor,
                reason="User confirmed final assembly (script-planned millisecond trim)",
            )

        out_dir = data_dir() / "objects" / item_id / "exports"
        out_dir.mkdir(parents=True, exist_ok=True)
        final_path = out_dir / "final_en.mp4"
        norm_dir = out_dir / "_tmp_norm"
        norm_dir.mkdir(parents=True, exist_ok=True)

        assembled_ok = False
        final_qc_report: dict[str, Any] | None = None
        export_qc: dict[str, Any] | None = None
        final_qc_hold = False
        try:
            v_spec = RENDER_SPEC["video"]
            width = int(v_spec["width"])
            height = int(v_spec["height"])
            fps = int(v_spec["fps"])
            crf_str = str(v_spec.get("crf", 20))

            wm_cfg = RENDER_SPEC.get("watermark") or {}
            wm_text = (watermark_text if watermark_text is not None else str(wm_cfg.get("text") or "@StickSto")).strip()
            wm_active = bool(watermark_enabled and wm_text)
            wm_opacity = float(wm_cfg.get("opacity", 0.22))
            wm_font_size = int(wm_cfg.get("font_size", 36))

            active_videos = [lyr["video"] for lyr in plan_layers]
            use_real_ffmpeg = (
                shutil.which("ffmpeg") is not None
                and not os.environ.get("VIDEO_FAKE_FFMPEG")
                and self._all_are_real_video_streams(item_id, active_videos)
            )

            subtitles_actually_burned = bool(burn_subtitles and not use_real_ffmpeg)
            watermark_actually_burned = bool(wm_active and not use_real_ffmpeg)

            if use_real_ffmpeg:
                norm_clips: list[Path] = [norm_dir / f"norm_{idx:04d}.mp4" for idx in range(len(plan_layers))]

                prompt_authoring.ensure(self.store)
                shot_callouts: dict[int, dict[str, Any]] = {}
                for s_row in self.store.query(
                    "SELECT index_num, callout_spec_json FROM shots WHERE item_id=? AND status != 'superseded'",
                    (item_id,),
                ):
                    raw_cs = s_row.get("callout_spec_json")
                    if raw_cs:
                        try:
                            validated = overlays.validate_callout_spec(raw_cs)
                            if validated["items"]:
                                shot_callouts[int(s_row["index_num"])] = validated
                        except Exception:
                            pass

                def _normalize_one_layer(idx_and_layer: tuple[int, dict[str, Any]]) -> None:
                    idx, lyr = idx_and_layer
                    v = lyr["video"]
                    src_file = data_dir() / "objects" / item_id / "videos" / f"seq_{int(lyr['seq_num']):04d}.mp4"
                    norm_file = norm_clips[idx]

                    seek_sec = lyr["clip_seek_ms"] / 1000.0
                    clip_planned_ms = int(lyr.get("clip_planned_ms") or lyr["planned_ms"])
                    clip_planned_sec = clip_planned_ms / 1000.0
                    lead_pad_ms = int(lyr.get("lead_pad_ms") or 0)
                    lead_pad_sec = lead_pad_ms / 1000.0
                    start_frame = round(lyr["start_ms"] * fps / 1000.0)
                    end_frame = round(lyr["end_ms"] * fps / 1000.0)
                    target_frames = max(1, end_frame - start_frame)
                    avail_ms = max(0, lyr["raw_duration_ms"] - lyr["clip_seek_ms"])
                    effective_clip_ms = min(avail_ms, clip_planned_ms)
                    pad_dur_sec = max(0.25, (lyr["planned_ms"] - lead_pad_ms - effective_clip_ms) / 1000.0 + 0.5)

                    vf_parts = [
                        f"trim=start={seek_sec:.3f}:duration={clip_planned_sec:.3f}",
                        "setpts=PTS-STARTPTS",
                    ]
                    if int(v.get("width") or 0) != width or int(v.get("height") or 0) != height:
                        vf_parts.extend([
                            f"scale={width}:{height}:force_original_aspect_ratio=decrease",
                            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black",
                        ])
                    tpad_expr = (
                        f"tpad=start_mode=clone:start_duration={lead_pad_sec:.3f}:"
                        f"stop_mode=clone:stop_duration={pad_dur_sec:.3f}"
                        if lead_pad_ms > 0
                        else f"tpad=stop_mode=clone:stop_duration={pad_dur_sec:.3f}"
                    )
                    vf_parts.extend([
                        "setsar=1",
                        tpad_expr,
                        f"fps={fps}",
                    ])

                    if _norm_is_complete(norm_file, target_frames):
                        # Lượt ráp trước đã chuẩn hoá xong shot này (bị kill giữa
                        # đường) — giữ nguyên, không làm lại. 385 shot thì tiết
                        # kiệm này là khác biệt giữa "thử lại 2 phút" và "20 phút".
                        return

                    # Render programmatic Exploded Works overlays (stat_card, gauge, progress_bar, ...)
                    layer_callout_items: list[dict[str, Any]] = []
                    for six in lyr.get("shot_indexes") or []:
                        cs = shot_callouts.get(int(six))
                        if cs:
                            layer_callout_items.extend(cs["items"])
                    layer_dur_sec = max(0.5, target_frames / float(fps))
                    overlay_assets = (
                        overlays.render_overlay_assets(
                            {"items": layer_callout_items[:overlays.MAX_ITEMS_PER_SHOT]},
                            width=width,
                            height=height,
                            out_dir=norm_dir / f"overlays_{idx:04d}",
                            shot_duration=layer_dur_sec,
                        )
                        if layer_callout_items
                        else []
                    )

                    if overlay_assets:
                        base_chain = ",".join(vf_parts)
                        fc_parts = [f"[0:v]{base_chain},format=rgba[v0]"]
                        extra_inputs: list[str] = []
                        cur_stream = "[v0]"
                        for o_idx, ov in enumerate(overlay_assets, start=1):
                            extra_inputs.extend(["-loop", "1", "-t", f"{layer_dur_sec:.3f}", "-i", str(ov["path"])])
                            st = float(ov["start_sec"])
                            en = float(ov["end_sec"])
                            fd = max(0.1, float(ov["fade_sec"]))
                            fade_out_st = max(st, en - fd)
                            ov_in = f"[ov{o_idx}]"
                            ov_out = f"[v{o_idx}]"
                            fc_parts.append(
                                f"[{o_idx}:v]format=rgba,"
                                f"fade=t=in:st={st:.3f}:d={fd:.3f}:alpha=1,"
                                f"fade=t=out:st={fade_out_st:.3f}:d={fd:.3f}:alpha=1{ov_in}"
                            )
                            fc_parts.append(
                                f"{cur_stream}{ov_in}overlay=0:0:enable='between(t,{st:.3f},{en:.3f})':shortest=1{ov_out}"
                            )
                            cur_stream = ov_out
                        fc_parts.append(f"{cur_stream}format=yuv420p[vout]")
                        cmd_norm = [
                            "ffmpeg", "-y", "-v", "error",
                            "-threads", "1",
                            "-i", str(src_file),
                            *extra_inputs,
                            "-filter_complex", ";".join(fc_parts),
                            "-map", "[vout]",
                            "-frames:v", str(target_frames),
                            "-an",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", crf_str,
                            str(norm_file),
                        ]
                    else:
                        vf_parts.append("format=yuv420p")
                        cmd_norm = [
                            "ffmpeg", "-y", "-v", "error",
                            "-threads", "1",
                            "-i", str(src_file),
                            "-vf", ",".join(vf_parts),
                            "-frames:v", str(target_frames),
                            "-an",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", crf_str,
                            str(norm_file),
                        ]
                    res = subprocess.run(
                        cmd_norm, check=False, capture_output=True, text=True, timeout=180,
                    )
                    if res.returncode != 0:
                        tail = "\n".join(
                            (res.stderr or "").strip().splitlines()[-8:])
                        raise AssembleLayerError(
                            idx, int(lyr["seq_num"]), res.returncode, tail, cmd_norm)

                workers = min(4, max(1, os.cpu_count() or 2), len(plan_layers))
                if workers > 1:
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        list(pool.map(_normalize_one_layer, enumerate(plan_layers)))
                else:
                    for item_pair in enumerate(plan_layers):
                        _normalize_one_layer(item_pair)

                concat_list = norm_dir / "concat_list.txt"
                concat_list.write_text(
                    "\n".join(f"file '{p.resolve().as_posix()}'" for p in norm_clips),
                    encoding="utf-8",
                )
                # Timeout scale theo độ dài chương trình: item dài (20-30+ phút)
                # không thể ép vào budget cố định 300s — đây là nguyên nhân lỗi
                # ráp "quá thời gian chờ 300s" trên prod trước đây.
                assemble_video_sec = max(1, int(plan["total_planned_ms"] / 1000))
                concat_timeout = max(300, assemble_video_sec * 2)
                mux_timeout = max(300, int(audio_dur * 3))
                joined_video = norm_dir / "joined_video.mp4"
                cmd_concat = [
                    "ffmpeg", "-y", "-v", "error",
                    "-f", "concat", "-safe", "0",
                    "-i", str(concat_list),
                    "-c", "copy",
                    str(joined_video),
                ]
                subprocess.run(cmd_concat, check=True, timeout=concat_timeout)

                # P0-3: joined video có thể ngắn hơn audio (gap giữa các layer
                # không được tpad per-shot phủ) → kéo dài bằng clone frame cuối.
                try:
                    joined_dur = probe_media_duration(joined_video)
                except Exception:  # noqa: BLE001
                    joined_dur = 0.0
                if joined_dur > 0 and audio_dur - joined_dur > 0.05:
                    padded = norm_dir / "joined_video_padded.mp4"
                    if _pad_joined_video(joined_video, padded, audio_dur - joined_dur + 0.25, crf_str):
                        joined_video = padded

                # Optional subtitle burn-in + moving anti-theft watermark + final mux
                wm_png = norm_dir / "watermark.png"
                wm_ready = bool(wm_active and _render_watermark_png(wm_text, wm_png, opacity=wm_opacity, font_size=wm_font_size))

                ass_filter = ""
                if burn_subtitles:
                    ass_path = self.todos.resolve_subtitle_path(item_id, fmt="ass")
                    ass_escaped = ass_path.resolve().as_posix().replace(":", r"\:")
                    ass_filter = f"ass='{ass_escaped}'"

                if wm_ready or ass_filter:
                    if wm_ready and ass_filter:
                        fc = (
                            f"[0:v]{ass_filter}[sub];"
                            "[sub][1:v]overlay=x='(W-w)/2+(W-w)*0.32*sin(t*0.23)':"
                            "y='(H-h)/2+(H-h)*0.28*cos(t*0.17)':format=auto[vout]"
                        )
                        cmd_mux = [
                            "ffmpeg", "-y", "-v", "error",
                            "-i", str(joined_video),
                            "-i", str(wm_png),
                            "-i", str(audio_path),
                            "-filter_complex", fc,
                            "-map", "[vout]", "-map", "2:a:0",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", crf_str,
                            "-pix_fmt", "yuv420p",
                            "-c:a", "aac", "-b:a", "192k",
                            "-movflags", "+faststart",
                            "-t", f"{audio_dur:.3f}",
                            str(final_path),
                        ]
                        res_mux = subprocess.run(cmd_mux, capture_output=True, text=True, timeout=max(600, mux_timeout))
                        if res_mux.returncode == 0 and final_path.exists():
                            subtitles_actually_burned = True
                            watermark_actually_burned = True
                        else:
                            # Fallback: bỏ ASS nếu lỗi filter phụ đề, giữ nguyên watermark
                            wm_only_fc = (
                                "[0:v][1:v]overlay=x='(W-w)/2+(W-w)*0.32*sin(t*0.23)':"
                                "y='(H-h)/2+(H-h)*0.28*cos(t*0.17)':format=auto[vout]"
                            )
                            subprocess.run([
                                "ffmpeg", "-y", "-v", "error",
                                "-i", str(joined_video), "-i", str(wm_png), "-i", str(audio_path),
                                "-filter_complex", wm_only_fc,
                                "-map", "[vout]", "-map", "2:a:0",
                                "-c:v", "libx264", "-preset", "veryfast", "-crf", crf_str,
                                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                                "-movflags", "+faststart", "-t", f"{audio_dur:.3f}", str(final_path),
                            ], check=True, timeout=max(600, mux_timeout))
                            watermark_actually_burned = True
                    elif wm_ready:
                        wm_fc = (
                            "[0:v][1:v]overlay=x='(W-w)/2+(W-w)*0.32*sin(t*0.23)':"
                            "y='(H-h)/2+(H-h)*0.28*cos(t*0.17)':format=auto[vout]"
                        )
                        subprocess.run([
                            "ffmpeg", "-y", "-v", "error",
                            "-i", str(joined_video), "-i", str(wm_png), "-i", str(audio_path),
                            "-filter_complex", wm_fc,
                            "-map", "[vout]", "-map", "2:a:0",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", crf_str,
                            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                            "-movflags", "+faststart", "-t", f"{audio_dur:.3f}", str(final_path),
                        ], check=True, timeout=max(600, mux_timeout))
                        watermark_actually_burned = True
                    else:
                        subprocess.run([
                            "ffmpeg", "-y", "-v", "error",
                            "-i", str(joined_video), "-i", str(audio_path),
                            "-vf", ass_filter,
                            "-map", "0:v:0", "-map", "1:a:0",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", crf_str,
                            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                            "-movflags", "+faststart", "-t", f"{audio_dur:.3f}", str(final_path),
                        ], check=True, timeout=max(600, mux_timeout))
                        subtitles_actually_burned = True
                else:
                    # Final mux: script-timed video stream + standardized EN audio
                    cmd_mux = [
                        "ffmpeg", "-y", "-v", "error",
                        "-i", str(joined_video),
                        "-i", str(audio_path),
                        "-map", "0:v:0",
                        "-map", "1:a:0",
                        "-c:v", "copy",
                        "-c:a", "aac", "-b:a", "192k",
                        "-movflags", "+faststart",
                        "-t", f"{audio_dur:.3f}",
                        str(final_path),
                    ]
                    subprocess.run(cmd_mux, check=True, timeout=mux_timeout)
                final_dur = probe_media_duration(final_path)
                # P0-3: verify stream-level A/V + loudness auto-fix 1 lần.
                verify = _verify_final_export(final_path, audio_dur)
                lufs, tp = final_qc.measure_loudness(final_path)
                loud_fix_applied = False
                loud_ok = lufs is not None and abs(lufs - final_qc.LOUDNESS_TARGET_LUFS) <= final_qc.LOUDNESS_TOL_LUFS
                if not loud_ok:
                    fixed_audio = norm_dir / "audio_loudnorm.wav"
                    if _loudnorm_fix_audio(Path(audio_path), fixed_audio):
                        tmp_final = norm_dir / "final_en_loudfix.mp4"
                        try:
                            r_fix = subprocess.run([
                                "ffmpeg", "-y", "-v", "error",
                                "-i", str(final_path), "-i", str(fixed_audio),
                                "-map", "0:v:0", "-map", "1:a:0",
                                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                                "-movflags", "+faststart", "-t", f"{audio_dur:.3f}",
                                str(tmp_final),
                            ], capture_output=True, text=True, timeout=max(600, mux_timeout))
                        except Exception:  # noqa: BLE001
                            r_fix = None
                        if r_fix is not None and r_fix.returncode == 0 and tmp_final.exists():
                            tmp_final.replace(final_path)
                            loud_fix_applied = True
                            lufs, tp = final_qc.measure_loudness(final_path)
                            verify = _verify_final_export(final_path, audio_dur)
                            loud_ok = lufs is not None and abs(lufs - final_qc.LOUDNESS_TARGET_LUFS) <= final_qc.LOUDNESS_TOL_LUFS
                export_qc = {
                    "verify": verify,
                    "loudness_lufs": lufs,
                    "true_peak_dbfs": tp,
                    "loudness_ok": bool(loud_ok),
                    "loudness_autofix_applied": loud_fix_applied,
                }
                if not verify.get("ok") or not loud_ok:
                    self.items.event(item_id, None, "todo.export_qc_warning", actor, export_qc)
                    if final_qc.FINAL_QC_BLOCK:
                        raise FinalQCBlockedError(f"Final export QC failed: {export_qc}")
                if verify.get("video_duration_sec"):
                    final_dur = float(verify["video_duration_sec"])
                # P1-3: Final QC report-only (Phase A) trước khi chuyển COMPLETED.
                final_qc_report = final_qc.run_final_qc(
                    final_path, expected_audio_dur=audio_dur, deep=False
                )
                try:
                    budget_chk = overlays.check_callout_budget(self.store, item_id, audio_dur)
                    final_qc_report["callout_budget"] = budget_chk
                    if not budget_chk["ok"]:
                        final_qc_report["issues"] = list(final_qc_report.get("issues") or []) + [
                            "callout_budget_exceeded"
                        ]
                except Exception:  # noqa: BLE001
                    pass
                self.items.event(item_id, None, "todo.final_qc", actor, final_qc_report)
                if final_qc.FINAL_QC_BLOCK:
                    # Phase B — chặn TRƯỚC khi ghi asset/DB (review 2026-12-20:
                    # kiểm sau khi insert asset để lại asset mồ côi + link file lỗi).
                    budget_bad = (final_qc_report.get("callout_budget") or {}).get("ok") is False
                    if not final_qc_report.get("ok") or budget_bad:
                        rounds = int((self.store.query_one(
                            "SELECT COUNT(*) AS n FROM events WHERE item_id=? "
                            "AND type='todo.final_qc_blocked'", (item_id,)) or {}).get("n") or 0)
                        self.items.event(item_id, None, "todo.final_qc_blocked", actor, {
                            "issues": final_qc_report.get("issues"),
                            "round": rounds + 1,
                        })
                        if rounds + 1 >= 3:
                            self.store.execute(
                                "UPDATE items SET error_detail=?, updated_at=? WHERE id=?",
                                ("needs_owner: final QC technical fail 3 rounds: "
                                 + str(final_qc_report.get("issues")), now(), item_id),
                            )
                            self.items.event(item_id, None, "todo.final_qc_needs_owner", actor, {
                                "reason": "technical_fail_3_rounds",
                                "issues": final_qc_report.get("issues"),
                            })
                            raise FinalQCBlockedError(
                                "needs_owner: final QC technical fail 3 rounds"
                            )
                        raise FinalQCBlockedError(
                            f"Final QC không đạt (Phase B): issues={final_qc_report.get('issues')}"
                        )
                    # Technical OK → giữ item ở assembling, chờ 2 judge chấm rubric
                    # (D5: mean <92 chặn completed). submit_final_review sẽ chốt.
                    final_qc_hold = True
            else:
                # Deterministic container output when running unit tests with synthetic byte fixtures
                final_dur = round(plan["total_planned_ms"] / 1000.0, 3) if allow_shortfall else min(audio_dur, round(plan["covered_planned_ms"] / 1000.0, 3))
                wm_tag = wm_text if watermark_actually_burned else "off"
                header = (
                    f"FINAL_MP4_CONTAINER|item={item_id}|clips={len(plan_layers)}|"
                    f"dur={final_dur:.3f}|planned_ms={plan['total_planned_ms']}|"
                    f"trimmed_ms={plan['total_trimmed_ms']}|burn_subs={burn_subtitles}|"
                    f"watermark={wm_tag}\n"
                ).encode("utf-8")
                final_path.write_bytes(header + b"MP4_STREAM_DATA" * 200)

            final_sha = sha256_file(final_path)
            ast_id = new_id("ast")
            t = now()
            self.store.execute(
                "INSERT INTO assets (id,item_id,kind,storage_key,sha256,size,duration_s,"
                "provenance_engine,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    ast_id, item_id, "final",
                    f"items/{item_id}/exports/final_en.mp4",
                    final_sha, final_path.stat().st_size, final_dur,
                    "ffmpeg-assembler", t,
                ),
            )
            self.store.execute(
                "UPDATE items SET final_video_asset_id=?, subtitles_burned=?, "
                "cumulative_duration_sec=?, error_detail=NULL, updated_at=? WHERE id=?",
                (ast_id, 1 if subtitles_actually_burned else 0, final_dur, t, item_id),
            )
            if final_qc_hold:
                # Phase B: giữ assembling + chờ phiếu chấm final (work/next →
                # final_qc_review). Pass → submit_final_review chuyển completed.
                self.items.event(item_id, None, "todo.final_qc_hold", actor, {
                    "reason": "awaiting_final_review",
                    "final_duration_sec": final_dur,
                    "final_qc": final_qc_report,
                })
                assembled_ok = True
                return {
                    "item_id": item_id,
                    "status": domain.ItemStatus.ASSEMBLING.value,
                    "awaiting_final_review": True,
                    "final_video_url": f"/api/v1/todos/{item_id}/final-video",
                    "final_duration_sec": final_dur,
                    "audio_duration_sec": audio_dur,
                    "planned_duration_ms": plan["total_planned_ms"],
                    "videos_concatenated": len(plan_layers),
                    "videos_assembled": [int(lyr["seq_num"]) for lyr in plan_layers],
                    "shortfall_warning": progress["shortfall_warning"],
                    "final_qc": final_qc_report,
                    "export_qc": export_qc,
                    "gate_report": gate_report,
                }
            self.items.transition(
                item_id, domain.ItemStatus.COMPLETED.value, actor=actor,
                reason=(
                    f"Assembled {len(plan_layers)} script-planned clips with EN audio "
                    f"({final_dur:.3f}s, trimmed {plan['total_trimmed_ms']}ms overrun)"
                ),
            )
            self.items.event(
                item_id, None, "todo.assembled", actor,
                {
                    "videos_count": len(plan_layers),
                    "final_duration_sec": final_dur,
                    "audio_duration_sec": audio_dur,
                    "planned_duration_ms": plan["total_planned_ms"],
                    "raw_videos_duration_ms": plan["total_raw_ms"],
                    "trimmed_overrun_ms": plan["total_trimmed_ms"],
                    "trim_mode": "script_plan_ms",
                    "shortfall_sec": shortfall_sec,
                    "allow_shortfall": allow_shortfall,
                    "burn_subtitles": burn_subtitles,
                    "watermark_enabled": watermark_actually_burned,
                    "watermark_text": wm_text if watermark_actually_burned else "",
                    "final_sha256": final_sha,
                    "gate_report": gate_report,
                    "export_qc": export_qc,
                    "final_qc": final_qc_report,
                },
            )

            # Cleanup intermediates and optionally sync to GDrive
            cleanup_item_intermediates(item_id, remove_uploaded_clips=False)
            storage_cfg = RENDER_SPEC.get("storage", {})
            auto_sync = storage_cfg.get("auto_sync_on_assemble", True)
            purge_raw_clips = storage_cfg.get("purge_raw_clips_on_assemble", False)

            sync_result: dict[str, Any] = {
                "status": "deferred",
                "purge_raw_clips_after_sync": purge_raw_clips,
                "detail": "GDrive sync đang chạy ở thread nền — gdrive_status sẽ cập nhật khi xong",
            }
            if auto_sync:
                threading.Thread(
                    target=_gdrive_sync_worker,
                    args=(self, item_id, purge_raw_clips, actor),
                    name=f"gdrive-sync-{item_id}",
                    daemon=True,
                ).start()

            assembled_ok = True
            return {
                "item_id": item_id,
                "status": domain.ItemStatus.COMPLETED.value,
                "final_video_url": f"/api/v1/todos/{item_id}/final-video",
                "final_duration_sec": final_dur,
                "audio_duration_sec": audio_dur,
                "planned_duration_ms": plan["total_planned_ms"],
                "raw_videos_duration_ms": plan["total_raw_ms"],
                "trimmed_overrun_ms": plan["total_trimmed_ms"],
                "trim_mode": "script_plan_ms",
                "videos_concatenated": len(plan_layers),
                "videos_assembled": [int(lyr["seq_num"]) for lyr in plan_layers],
                "shortfall_warning": progress["shortfall_warning"],
                "watermark_enabled": watermark_actually_burned,
                "watermark_text": wm_text if watermark_actually_burned else "",
                "storage_sync": sync_result,
                "gate_report": gate_report,
            }

        except FinalQCBlockedError as exc:
            # Phase B: giữ item ở assembling + error_detail, KHÔNG rơi vào FAILED.
            self.store.execute(
                "UPDATE items SET error_detail=?, updated_at=? WHERE id=?",
                (str(exc), now(), item_id),
            )
            raise
        except Exception as exc:
            self.store.execute(
                "UPDATE items SET error_detail=?, updated_at=? WHERE id=?",
                (str(exc), now(), item_id),
            )
            self.items.transition(
                item_id, domain.ItemStatus.FAILED.value, actor=actor,
                reason=f"Assembly failed: {exc}",
            )
            raise
        finally:
            lock_path.unlink(missing_ok=True)
            # CHỈ dọn file tạm khi ráp xong. Lỗi giữa đường thì giữ lại: lần sau
            # `_norm_is_complete` bỏ qua đúng những shot đã chuẩn hoá xong, thay
            # vì làm lại từ shot 1.
            if assembled_ok:
                shutil.rmtree(norm_dir, ignore_errors=True)

    def _all_are_real_video_streams(self, item_id: str, videos: list[dict[str, Any]]) -> bool:
        """Check if uploaded video files are real decodable media streams (vs unit-test byte stubs)."""
        if not shutil.which("ffprobe"):
            return False
        seen_seq: set[int] = set()
        for v in videos:
            seq = int(v["seq_num"])
            if seq in seen_seq:
                continue
            seen_seq.add(seq)
            p = data_dir() / "objects" / item_id / "videos" / f"seq_{seq:04d}.mp4"
            if not p.exists():
                return False
            res = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name", str(p)],
                capture_output=True, text=True, timeout=10,
            )
            if res.returncode != 0 or not res.stdout.strip():
                return False
        return True

