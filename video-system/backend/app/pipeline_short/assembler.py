"""Assembler dọc 1080x1920 cho Short (Phụ lục G.3/G.5).

Mỗi scene: ảnh → zoompan dọc (1216x2160 → 1080x1920@30, seed theo short_id
để tái lập) → concat → mix voice + BGM bed → burn karaoke ASS → mux + QC
probe (fail-closed, geometry + duration ±0.25s).

Tôn trọng `VIDEO_FAKE_FFMPEG` / thiếu ffmpeg: ghi container fake deterministic
(giống `AssemblerService`) để test không cần ffmpeg thật.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import zlib
from pathlib import Path

from ..config import RENDER_SPEC_SHORT, SHORT_CONFIG, data_dir

logger = logging.getLogger("video_system.pipeline_short.assembler")

_MOTION_PREFIX = ("zoom_in", "zoom_out", "pan_lr", "pan_rl")


def _has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None and not os.environ.get("VIDEO_FAKE_FFMPEG")


def _prepare_scene_image(src: Path, dst_dir: Path, seq: int,
                         width: int = 1080, height: int = 1920) -> Path:
    """Chuẩn bị ảnh scene dọc (G.11): ảnh dọc → giữ nguyên (zoompan tự crop fill);
    ảnh ngang/square (ảnh gốc bài báo thường ngang) → blur-pad: nền phóng to + blur
    lấp đầy khung dọc, ảnh gốc nét contain ở giữa — không cắt mất nội dung tin."""
    from PIL import Image
    with Image.open(src) as im:
        w, h = im.size
    if h >= w:
        return src
    dst = dst_dir / f"composed_{seq:03d}.png"
    cmd = [
        "ffmpeg", "-y", "-v", "error", "-i", str(src),
        "-filter_complex",
        f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},gblur=sigma=28[bg];"
        f"[0:v]scale={width}:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2",
        "-frames:v", "1",
        str(dst),
    ]
    subprocess.run(cmd, check=True, timeout=120)
    return dst


def _kenburns_filter(seed_key: str, duration_sec: float, fps: int) -> str:
    """Zoompan dọc 1 ảnh → clip motion; chọn variant theo seed (tái lập)."""
    variant = _MOTION_PREFIX[zlib.crc32(seed_key.encode("utf-8")) % len(_MOTION_PREFIX)]
    frames = max(1, int(round(duration_sec * fps)))
    # zoompan input phải lớn hơn output để pan không mờ: scale trước 1216x2160
    pre = "scale=1216:2160:force_original_aspect_ratio=increase,crop=1216:2160,setsar=1"
    if variant == "zoom_in":
        z = "min(zoom+0.0010,1.18)"
        x, y = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    elif variant == "zoom_out":
        z = "if(lte(zoom,1.0),1.18,max(1.001,zoom-0.0010))"
        x, y = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    elif variant == "pan_lr":
        z = "1.12"
        x = f"(iw-iw/zoom)*min(on/{frames},1)"
        y = "ih/2-(ih/zoom/2)"
    else:  # pan_rl
        z = "1.12"
        x = f"(iw-iw/zoom)*(1-min(on/{frames},1))"
        y = "ih/2-(ih/zoom/2)"
    return (
        f"{pre},zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s=1080x1920:fps={fps}"
    )


def _pick_bgm_track(bgm_dir: Path, seed: str, mood: str = "ominous") -> Path | None:
    if not bgm_dir.exists():
        return None
    all_tracks = sorted(bgm_dir.glob("*.mp3"))
    if not all_tracks:
        return None
    prefixes = ("energetic__", "ominous__") if mood == "energetic" else ("ominous__", "mysterious__", "tense__")
    mood_tracks = [t for t in all_tracks if t.name.startswith(prefixes)]
    pool = mood_tracks or all_tracks
    return pool[zlib.crc32(seed.encode("utf-8")) % len(pool)]


def _mix_bgm_bed(voice_wav: Path, out_wav: Path, duration: float, seed: str,
                 mood: str = "ominous", whoosh_times: list[float] | None = None,
                 shot_durations: list[float] | None = None) -> bool:
    """Trộn BGM theo QUY ƯỚC hệ thống + Impact/Whoosh SFX dưới giọng đọc.

    Quy ước (docs/audio_reference_profile.md §"Bộ nhạc nền"):
      - cue theo beat role (hook/setup/rising/crisis/breakthrough/payoff),
      - track chọn trong pool `BEAT_ROLE_MOODS[role]` bằng crc32(seed|beat_role_k),
      - gain = clamp(bed_target_lufs - track_lufs, -30, -6) từ LOUDNESS.json,
        KHÔNG dùng volume phẳng: track -12 LUFS và track -25 LUFS phải ra cùng mức.
    `mood` giữ lại cho tương thích chữ ký cũ; pool đi theo beat role.
    """
    here = Path(__file__).resolve()
    bgm_dir = next(
        (p / "assets" / "music" / "bgm" for p in (here.parents[3], here.parents[4])
         if (p / "assets" / "music" / "bgm").exists()),
        here.parents[3] / "assets" / "music" / "bgm",
    )
    from ..pipeline_en import audio_generator_en as _en

    cues = _en._build_narrative_bgm_cues(duration, shot_durations)
    loudness = _en._load_bgm_loudness(bgm_dir)
    db_tracks = _en._load_active_db_bgm_tracks(bgm_dir)
    for t in db_tracks:
        if t.get("lufs") is not None and t["filename"] not in loudness:
            loudness[t["filename"]] = {"lufs": float(t["lufs"])}

    bed_target = float(SHORT_CONFIG.get("bgm", {}).get("bed_target_lufs", -38.0))
    duck_db = float(SHORT_CONFIG.get("bgm", {}).get("duck_db", -20.0))
    master_lufs = float(SHORT_CONFIG.get("master", {}).get("loudness_lufs", -16))
    tp = float(SHORT_CONFIG.get("master", {}).get("true_peak_dbtp", -1.5))
    limit_lin = round(10 ** ((tp - 0.10) / 20.0), 3)

    from . import overlay_renderer
    tmp_sfx = out_wav.parent / "_sfx"
    tmp_sfx.mkdir(parents=True, exist_ok=True)
    impact_wav, whoosh_wav = overlay_renderer.synth_sfx_pair(tmp_sfx)

    inputs = ["-i", str(voice_wav)]
    fc = [
        # Normalize voice TRƯỚC khi mix bed để loudnorm không bơm nhạc trong khoảng lặng.
        f"[0:a]aresample=48000,loudnorm=I={master_lufs}:TP={tp}:LRA=11[v]",
    ]
    mix_labels = ["[v]"]
    idx = 1
    n_cues = len(cues)
    crossfade_half = 0.85
    valid = 0
    for k, (role, start_s, end_s) in enumerate(cues):
        eff_start = max(0.0, round(start_s - (crossfade_half if k > 0 else 0.0), 3))
        eff_end = min(duration, round(end_s + (crossfade_half if k < n_cues - 1 else 0.0), 3))
        cue_dur = round(eff_end - eff_start, 3)
        if cue_dur <= 0.5:
            continue
        pool = _en._select_bgm_pool_for_role(role, bgm_dir, db_tracks=db_tracks)
        if not pool:
            continue
        pick = pool[zlib.crc32(f"{seed}|beat_{role}_{k}".encode("utf-8")) % len(pool)]
        lufs = (loudness.get(pick.name) or {}).get("lufs")
        gain_db = (max(-30.0, min(-6.0, round(bed_target - float(lufs), 1)))
                   if lufs is not None else duck_db)
        fade_in_d = min(1.7, max(0.5, round(cue_dur * 0.12, 2))) if k > 0 else 0.6
        fade_out_d = min(1.7, max(0.5, round(cue_dur * 0.12, 2)))
        fade_out_st = max(0.0, round(cue_dur - fade_out_d, 3))
        delay_ms = max(0, int(round(eff_start * 1000)))
        inputs += ["-stream_loop", "-1", "-i", str(pick)]
        fc.append(
            f"[{idx}:a]aresample=48000,"
            "silenceremove=start_periods=1:start_threshold=-55dB:"
            "stop_periods=-1:stop_duration=0.35:stop_threshold=-55dB,"
            f"volume={gain_db}dB,"
            f"afade=t=in:st=0:d={fade_in_d}:curve=qsin,"
            f"afade=t=out:st={fade_out_st}:d={fade_out_d}:curve=qsin,"
            f"atrim=0:{cue_dur},adelay={delay_ms}|{delay_ms}[bgm{valid}]"
        )
        mix_labels.append(f"[bgm{valid}]")
        idx += 1
        valid += 1

    if not valid:
        shutil.rmtree(tmp_sfx, ignore_errors=True)
        shutil.copy2(voice_wav, out_wav)
        return False

    inputs += ["-i", str(impact_wav)]
    fc.append(f"[{idx}:a]aresample=48000,volume=-11dB[imp]")
    mix_labels.append("[imp]")
    idx += 1
    for wt in (whoosh_times or [])[:3]:
        if 0.4 < wt < duration - 0.4:
            ms = int(round(wt * 1000))
            inputs += ["-i", str(whoosh_wav)]
            fc.append(f"[{idx}:a]aresample=48000,adelay={ms}|{ms},volume=-13dB[w{idx}]")
            mix_labels.append(f"[w{idx}]")
            idx += 1

    fc.append(
        f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:"
        f"dropout_transition=0:normalize=0,aresample=192000,"
        f"alimiter=limit={limit_lin}:level=disabled,aresample=48000[aout]"
    )
    cmd = ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(fc),
           "-map", "[aout]", "-ar", "48000", "-ac", "2", "-t", f"{duration:.3f}", str(out_wav)]
    subprocess.run(cmd, check=True, timeout=180)
    shutil.rmtree(tmp_sfx, ignore_errors=True)
    return True


def assemble_short(short_id: str, scenes: list[dict], audio_path: str,
                   words: list[dict], ass_path: str, out_dir: Path,
                   overlay_spec: dict | None = None) -> dict:
    """Ghép video dọc từ ảnh scene + voice + karaoke. QC fail-closed.

    scenes: [{seq, text, start_sec, end_sec, image_path, clip_path?}]
    Trả: {video_path, duration, burned, probe}
    """
    spec = RENDER_SPEC_SHORT["video"]
    width, height, fps = int(spec["width"]), int(spec["height"]), int(spec["fps"])
    crf = str(spec.get("crf", 20))
    tol = float(RENDER_SPEC_SHORT["qc"]["duration_tolerance_sec"])

    if not scenes:
        raise ValueError("Không có scene nào để ghép video.")
    voice_wav = Path(audio_path)
    if not voice_wav.exists():
        raise FileNotFoundError(f"Không tìm thấy audio đã tổng hợp: {voice_wav}")

    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / "_tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    final_path = out_dir / f"short_{short_id}.mp4"

    audio_dur = _wav_duration(voice_wav)

    if not _has_ffmpeg():
        # Deterministic fake container (pattern AssemblerService) cho test/không ffmpeg
        header = (
            f"SHORT_MP4_CONTAINER|short={short_id}|scenes={len(scenes)}|"
            f"dur={audio_dur:.3f}|geometry={width}x{height}@{fps}|burn_subs=True\n"
        ).encode("utf-8")
        final_path.write_bytes(header + b"MP4_STREAM_DATA" * 200)
        return {"video_path": str(final_path), "duration": round(audio_dur, 3),
                "burned": True, "probe": None}

    # 1) Render từng scene: video b-roll → dùng thẳng (loop nếu ngắn hơn scene);
    #    ảnh → zoompan dọc; thiếu cả hai → nền màu đặc, honest
    norm_clips: list[Path] = []
    for sc in scenes:
        dur = max(0.5, float(sc["end_sec"]) - float(sc["start_sec"]))
        clip = tmp / f"scene_{int(sc['seq']):03d}.mp4"
        img = sc.get("image_path")
        clip_src = sc.get("clip_path")
        if clip_src and Path(clip_src).exists():
            # B-roll clip: scale/crop fill 9:16, chuẩn fps, MUTE audio (voice là chính)
            vf_clip = (f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                       f"crop={width}:{height},setsar=1,fps={fps}")
            cmd = ["ffmpeg", "-y", "-v", "error", "-stream_loop", "-1",
                   "-i", str(clip_src),
                   "-vf", vf_clip, "-an", "-t", f"{dur:.3f}",
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", crf,
                   "-pix_fmt", "yuv420p", str(clip)]
            subprocess.run(cmd, check=True, timeout=300)
        else:
            raw_imgs = [Path(p) for p in (sc.get("image_paths") or []) if p and Path(p).exists()]
            if not raw_imgs and img and Path(img).exists():
                raw_imgs = [Path(img)]
            if len(raw_imgs) > 1 and dur >= 3.0:
                # Chia đều scene cho 2-3 ảnh liên quan của tin (mỗi ảnh 1 kiểu zoompan khác nhau)
                max_cuts = min(len(raw_imgs), max(1, int(dur // 1.8)))
                imgs = raw_imgs[:max_cuts]
                sub_clips: list[Path] = []
                sub_dur_base = dur / len(imgs)
                for si, im_src in enumerate(imgs):
                    sd = round(dur - sub_dur_base * (len(imgs) - 1), 3) if si == len(imgs) - 1 else round(sub_dur_base, 3)
                    sd = max(0.5, sd)
                    sub_p = tmp / f"scene_{int(sc['seq']):03d}_sub_{si}.mp4"
                    vf_sub = _kenburns_filter(f"{short_id}|scene_{int(sc['seq'])}|sub_{si}", sd, fps)
                    try:
                        im_prep = _prepare_scene_image(im_src, tmp, int(sc["seq"]) * 10 + si)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("prepare scene image %s failed: %s", im_src, exc)
                        im_prep = im_src
                    sub_cmd = ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-t", f"{sd:.3f}",
                               "-i", str(im_prep), "-vf", vf_sub, "-frames:v",
                               str(max(1, int(round(sd * fps)))), "-an",
                               "-c:v", "libx264", "-preset", "veryfast", "-crf", crf,
                               "-pix_fmt", "yuv420p", str(sub_p)]
                    subprocess.run(sub_cmd, check=True, timeout=300)
                    sub_clips.append(sub_p)
                sub_list = tmp / f"sub_concat_{int(sc['seq']):03d}.txt"
                sub_list.write_text("\n".join(f"file '{p.resolve().as_posix()}'" for p in sub_clips), encoding="utf-8")
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
                                "-i", str(sub_list), "-c", "copy", str(clip)],
                               check=True, timeout=300)
            elif raw_imgs:
                im_src = raw_imgs[0]
                vf = _kenburns_filter(f"{short_id}|scene_{int(sc['seq'])}", dur, fps)
                # G.11: ảnh ngang (ảnh gốc bài báo) → blur-pad dọc trước khi zoompan
                try:
                    im_prep = _prepare_scene_image(im_src, tmp, int(sc["seq"]))
                except Exception as exc:  # noqa: BLE001
                    logger.warning("prepare scene image %s failed: %s", im_src, exc)
                    im_prep = im_src
                cmd = ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-t", f"{dur:.3f}",
                       "-i", str(im_prep), "-vf", vf, "-frames:v",
                       str(max(1, int(round(dur * fps)))), "-an",
                       "-c:v", "libx264", "-preset", "veryfast", "-crf", crf,
                       "-pix_fmt", "yuv420p", str(clip)]
                subprocess.run(cmd, check=True, timeout=300)
            else:
                # Không có ảnh → thẻ màu đặc (đúng luật: không im lặng, ghi rõ trong meta)
                cmd = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                       "-i", f"color=c=0x1C1917:s={width}x{height}:d={dur:.3f}:r={fps}",
                       "-frames:v", str(max(1, int(round(dur * fps)))), "-an",
                       "-c:v", "libx264", "-preset", "veryfast", "-crf", crf,
                       "-pix_fmt", "yuv420p", str(clip)]
                subprocess.run(cmd, check=True, timeout=300)
        norm_clips.append(clip)

    # 2) Concat
    concat_list = tmp / "concat_list.txt"
    concat_list.write_text(
        "\n".join(f"file '{p.resolve().as_posix()}'" for p in norm_clips), encoding="utf-8")
    joined = tmp / "joined.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
                    "-i", str(concat_list), "-c", "copy", str(joined)],
                   check=True, timeout=300)

    # 3) Mix voice + BGM theo mood + Impact/Whoosh SFX
    mixed = tmp / "mixed.wav"
    spec_ov = overlay_spec or {}
    mood = str(spec_ov.get("mood") or ("energetic" if spec_ov.get("preset") == "split_news_60" else "ominous"))
    whoosh_times = list(spec_ov.get("whoosh_times") or [])
    if not whoosh_times and len(scenes) >= 2:
        whoosh_times = [float(scenes[0]["end_sec"]), max(0.4, float(scenes[-1]["start_sec"]) - 0.1)]
    bgm_used = _mix_bgm_bed(voice_wav, mixed, audio_dur, short_id, mood=mood, whoosh_times=whoosh_times)

    # 4) Burn TikTok Overlay (Pillow RGBA safe-zone) hoặc fallback ASS + mux audio
    used_overlay = False
    if spec_ov:
        from . import overlay_renderer
        try:
            used_overlay = overlay_renderer.render_overlay_and_mux(
                joined, mixed, audio_dur, words, final_path, tmp,
                preset=str(spec_ov.get("preset") or "viral_redpill"),
                hook_headline=str(spec_ov.get("hook_headline") or ""),
                source_note=str(spec_ov.get("source_note") or ""),
                hook_end_sec=float(spec_ov.get("hook_end_sec") or 2.6),
                crf=crf,
                audio_rate=int(RENDER_SPEC_SHORT["audio"]["rate"]),
                digest_spec=spec_ov.get("digest_spec"),
                watermark_spec=spec_ov.get("watermark"),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("overlay_renderer fallback sang ASS (%s): %s", short_id, exc)
            used_overlay = False

    if not used_overlay:
        ass_escaped = Path(ass_path).resolve().as_posix().replace(":", r"\:")
        cmd_final = [
            "ffmpeg", "-y", "-v", "error",
            "-i", str(joined), "-i", str(mixed),
            "-vf", f"ass='{ass_escaped}'",
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", crf,
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", str(RENDER_SPEC_SHORT["audio"]["rate"]),
            "-movflags", "+faststart",
            "-t", f"{audio_dur:.3f}",
            str(final_path),
        ]
        subprocess.run(cmd_final, check=True, timeout=600)

    # 5) QC fail-closed
    probe = _probe_video(final_path)
    problems = []
    if int(probe["width"]) != width or int(probe["height"]) != height:
        problems.append(f"sai độ phân giải {probe['width']}x{probe['height']} (yêu cầu {width}x{height})")
    if abs(probe["fps"] - fps) > 0.5:
        problems.append(f"sai fps {probe['fps']} (yêu cầu {fps})")
    if probe["codec"] != spec["codec"]:
        problems.append(f"sai codec {probe['codec']} (yêu cầu {spec['codec']})")
    if abs(probe["duration"] - audio_dur) > tol:
        problems.append(
            f"thời lượng video {probe['duration']:.2f}s lệch audio {audio_dur:.2f}s quá ±{tol}s")
    if problems:
        raise ValueError("QC Short thất bại: " + "; ".join(problems) +
                         " — không xuất bản video không đạt.")

    shutil.rmtree(tmp, ignore_errors=True)
    return {"video_path": str(final_path), "duration": round(probe["duration"], 3),
            "burned": True, "probe": probe, "bgm_used": bgm_used}


def _wav_duration(path: Path) -> float:
    import wave
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / float(w.getframerate())


def _probe_video(path: Path) -> dict:
    import json
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height,codec_name,avg_frame_rate",
         "-show_entries", "format=duration",
         "-of", "json", str(path)],
        capture_output=True, text=True, timeout=30, check=True,
    )
    data = json.loads(res.stdout)
    stream = (data.get("streams") or [{}])[0]
    rate = str(stream.get("avg_frame_rate") or "30/1")
    num, _, den = rate.partition("/")
    fps = float(num) / float(den or 1) if den else float(num or 0)
    return {
        "width": stream.get("width"), "height": stream.get("height"),
        "codec": stream.get("codec_name"), "fps": round(fps, 2),
        "duration": float(data.get("format", {}).get("duration") or 0.0),
    }


def short_objects_dir(short_id: str) -> Path:
    return data_dir() / "objects" / "shorts" / short_id
