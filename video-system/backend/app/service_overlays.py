"""Programmatic Motion Overlays — Exploded Works style (Pipeline v2 — Component 3).

Render đồ họa số liệu, đồng hồ đo (gauge), thanh tiến độ, timeline badge và
nhãn kỹ thuật sắc nét bằng Pillow (RGBA transparent) rồi ghép vào video bằng
FFmpeg với fade-in/out — giữ 100% ảnh AI sạch không chữ.
"""
from __future__ import annotations

import io
import json
import math
import re
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .pipeline_en.word_timing import align_callout, from_json

ALLOWED_KINDS = frozenset({
    "stat_card", "gauge", "progress_bar", "label_tag", "timeline_badge",
})
ALLOWED_POSITIONS = frozenset({
    "top_left", "top_right", "bottom_left", "bottom_right",
    "center_left", "center_right",
})
MAX_ITEMS_PER_SHOT = 3
DEFAULT_ACCENT = "#F59E0B"
_HEX_RE = re.compile(r"^#?[0-9a-fA-F]{6}$")


class OverlayError(Exception):
    def __init__(self, status_code: int, message: str, code: str = "invalid_callout_spec") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def _hex_to_rgb(color: str | None, fallback: tuple[int, int, int] = (245, 158, 11)) -> tuple[int, int, int]:
    raw = str(color or "").strip()
    if not _HEX_RE.match(raw):
        return fallback
    h = raw.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def validate_callout_spec(raw: Any) -> dict[str, Any]:
    """Chuẩn hóa và kiểm lỗi `callout_spec`. Chấp nhận None/{} -> {'items': []}."""
    if raw is None or raw == "" or raw == {}:
        return {"items": []}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise OverlayError(422, f"callout_spec JSON không hợp lệ: {exc}")
    if isinstance(raw, list):
        items_in = raw
    elif isinstance(raw, dict):
        items_in = raw.get("items")
        if items_in is None:
            return {"items": []}
    else:
        raise OverlayError(422, "callout_spec phải là object có `items` hoặc list.")

    if not isinstance(items_in, list):
        raise OverlayError(422, "callout_spec.items phải là list.")
    if len(items_in) > MAX_ITEMS_PER_SHOT:
        raise OverlayError(
            422, f"Tối đa {MAX_ITEMS_PER_SHOT} callout trên 1 shot (nhận {len(items_in)})."
        )

    out_items: list[dict[str, Any]] = []
    for i, it in enumerate(items_in, start=1):
        if not isinstance(it, dict):
            raise OverlayError(422, f"callout item #{i} phải là object.")
        kind = str(it.get("kind") or "stat_card").strip().lower()
        if kind not in ALLOWED_KINDS:
            raise OverlayError(
                422, f"callout #{i} kind={kind!r} không hợp lệ. Dùng: {sorted(ALLOWED_KINDS)}"
            )
        value = str(it.get("value") or "").strip()
        label = str(it.get("label") or "").strip()
        if not value and not label:
            raise OverlayError(422, f"callout #{i} phải có ít nhất `value` hoặc `label`.")
        position = str(it.get("position") or "top_right").strip().lower()
        if position not in ALLOWED_POSITIONS:
            raise OverlayError(
                422, f"callout #{i} position={position!r} không hợp lệ. Dùng: {sorted(ALLOWED_POSITIONS)}"
            )
        try:
            start_sec = float(it.get("start_sec") if it.get("start_sec") is not None else 0.5)
            end_sec = float(it.get("end_sec") if it.get("end_sec") is not None else max(start_sec + 3.5, 4.0))
        except (TypeError, ValueError):
            raise OverlayError(422, f"callout #{i}: start_sec/end_sec phải là số.")
        if start_sec < 0 or end_sec <= start_sec:
            raise OverlayError(
                422, f"callout #{i}: cần 0 <= start_sec < end_sec (nhận {start_sec}..{end_sec})."
            )
        gauge_pct = it.get("gauge_pct")
        if gauge_pct is not None:
            try:
                gp = float(gauge_pct)
            except (TypeError, ValueError):
                raise OverlayError(422, f"callout #{i}: gauge_pct phải là số 0..1.")
            if not (0.0 <= gp <= 1.0):
                raise OverlayError(422, f"callout #{i}: gauge_pct phải nằm trong [0.0, 1.0].")
        else:
            gp = 0.72 if kind in {"gauge", "progress_bar"} else None

        accent_raw = str(it.get("accent") or DEFAULT_ACCENT).strip()
        if not _HEX_RE.match(accent_raw):
            accent_raw = DEFAULT_ACCENT
        if not accent_raw.startswith("#"):
            accent_raw = "#" + accent_raw

        out_items.append({
            "kind": kind,
            "value": value[:40],
            "unit": str(it.get("unit") or "").strip()[:20],
            "label": label[:64],
            "accent": accent_raw.upper(),
            "position": position,
            "start_sec": round(start_sec, 3),
            "end_sec": round(end_sec, 3),
            "gauge_pct": round(gp, 3) if gp is not None else None,
        })
    return {"items": out_items}


# on_screen_type (script generator / import vocab) -> overlay item kind.
_ON_SCREEN_KIND = {
    "big_number": "stat_card",
    "handwritten_label": "label_tag",
    "stamp": "label_tag",
    "speech_bubble": "label_tag",
    "thought_bubble": "label_tag",
    "caption": "label_tag",
    "label": "label_tag",
    "diagram_text": "label_tag",
    "none": "stat_card",
}
_CALLOUT_POSITIONS = ("top_right", "bottom_left", "top_left", "bottom_right")


def build_callout_spec(
    shot: dict[str, Any] | None,
    word_timings: list[dict[str, Any]] | str | None = None,
) -> dict[str, Any]:
    """Dựng `callout_spec` tất định từ một shot — để ảnh AI luôn sạch chữ.

    Ba nhánh, đúng thứ tự ưu tiên:
    1. `on_screen_text` có giá trị  -> một item, kind suy từ `on_screen_type`.
    2. `key_numbers` không rỗng     -> mỗi số một item, nhãn qua `_number_label`.
    3. Không có gì                  -> `{"items": []}` (hợp lệ, không vẽ gì).

    Cửa sổ hiển thị (`start_sec`/`end_sec`, offset TƯƠNG ĐỐI trong clip, không phải
    mốc tuyệt đối trên timeline audio) có hai chế độ:

    - CÓ word-timings (`WordBoundary` của TTS, cột `shots.word_timings_json` hoặc
      key `word_timings` trong shot): bám đúng lúc từ khoá được đọc, qua
      `word_timing.align_callout`. Anchor ưu tiên chính `on_screen_text`, rồi tới
      `key_numbers[].anchor_word` — dạng ĐỌC của con số ("twenty-seven"), thứ duy
      nhất khớp được với boundary; "27 YEARS" thì không bao giờ khớp.
    - KHÔNG có timings (job cũ, hoặc TTS offline): giữ nguyên luật cũ — vào ở 20%,
      ra ở 85% độ dài shot. Nhánh này phải byte-identical với bản trước để job cũ
      render y hệt.
    """
    if not isinstance(shot, dict):
        return {"items": []}

    try:
        start = float(shot.get("audio_start_sec") or 0.0)
        end = float(shot.get("audio_end_sec") or 0.0)
    except (TypeError, ValueError):
        start, end = 0.0, 0.0
    dur = end - start
    if dur <= 0:
        dur = 4.0
    win_start = round(dur * 0.20, 3)
    win_end = round(dur * 0.85, 3)
    if win_end <= win_start:
        win_end = win_start + 0.5

    timings = from_json(
        word_timings if word_timings is not None else shot.get("word_timings_json")
    )
    if not timings:
        timings = from_json(shot.get("word_timings"))

    items: list[dict[str, Any]] = []
    ost = str(shot.get("on_screen_text") or "").strip()
    if ost:
        kind = _ON_SCREEN_KIND.get(
            str(shot.get("on_screen_type") or "").strip().lower(), "stat_card"
        )
        items.append({
            "kind": kind,
            "value": ost,
            "label": "",
            "position": _CALLOUT_POSITIONS[0],
            "start_sec": win_start,
            "end_sec": win_end,
        })
        return {"items": _with_word_window(items, [ost], shot, timings, dur)}

    anchors: list[str] = []
    for i, kn in enumerate(shot.get("key_numbers") or []):
        if not isinstance(kn, dict):
            continue
        value = str(kn.get("value") or "").strip()
        unit = str(kn.get("unit") or "").strip().upper()
        # `anchor_word` ("thirteen") cho phép dựng lại "13" ngay cả khi writer
        # quên ghi `value`. Đọc thẳng bằng `_words_to_int` thay vì đi vòng qua
        # regex tìm cụm số trong câu — regex đó đòi từ 2 từ trở lên nên
        # "thirteen" một mình sẽ trả rỗng.
        if not value:
            anchor = str(kn.get("anchor_word") or "").strip()
            if anchor:
                from .service_shot_direction import _words_to_int

                num = _words_to_int(anchor)
                if num is not None:
                    value = f"{num:,}"
        if not value:
            continue
        anchor_word = str(kn.get("anchor_word") or "").strip()
        if anchor_word:
            anchors.append(anchor_word)
        items.append({
            "kind": "stat_card",
            "value": value,
            "unit": unit,
            "label": str(kn.get("label") or "").strip(),
            "position": _CALLOUT_POSITIONS[i % len(_CALLOUT_POSITIONS)],
            "start_sec": win_start,
            "end_sec": win_end,
        })
        if len(items) >= MAX_ITEMS_PER_SHOT:
            break
    return {"items": _with_word_window(items, anchors, shot, timings, dur)}


def _with_word_window(
    items: list[dict[str, Any]],
    anchors: list[str],
    shot: dict[str, Any],
    timings: list[dict[str, Any]],
    dur: float,
) -> list[dict[str, Any]]:
    """Ghi đè cửa sổ 20%/85% bằng cửa sổ bám lời đọc, nếu tìm được anchor.

    Không có timings / không khớp anchor -> trả `items` nguyên vẹn, tức là giữ
    đúng cửa sổ cũ. `anchor_word` của `key_numbers` được thêm vào sau anchor
    chính, vì đó là dạng ĐỌC của con số và là thứ duy nhất khớp với boundary.
    """
    if not items or not timings:
        return items
    candidates = [a for a in anchors if a]
    for kn in shot.get("key_numbers") or []:
        if isinstance(kn, dict):
            aw = str(kn.get("anchor_word") or "").strip()
            if aw and aw not in candidates:
                candidates.append(aw)
    if not candidates:
        return items
    aligned = align_callout({"items": items, "anchor": candidates}, timings, dur)
    for it in items:
        it["start_sec"] = aligned["in_sec"]
        it["end_sec"] = aligned["out_sec"]
    return items


def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "DejaVuSans.ttf",
        ]
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except Exception:
            continue
    return ImageFont.load_default()


def _safe_box_xy(
    position: str, box_w: int, box_h: int, frame_w: int, frame_h: int, slot_offset: int = 0
) -> tuple[int, int]:
    """Tính tọa độ góc trên-trái an toàn: luôn né 18% đáy khung hình (vùng phụ đề)."""
    margin_x = max(24, int(frame_w * 0.032))
    margin_top = max(24, int(frame_h * 0.045))
    subtitle_safe_bottom = int(frame_h * 0.80)

    if position.endswith("left"):
        x = margin_x
    else:
        x = max(margin_x, frame_w - margin_x - box_w)

    if position.startswith("top"):
        y = margin_top + slot_offset * (box_h + 14)
    elif position.startswith("center"):
        y = int((frame_h - box_h) * 0.44) + slot_offset * (box_h + 14)
    else:  # bottom_* → đặt ngay phía trên vùng phụ đề 18%
        y = subtitle_safe_bottom - box_h - slot_offset * (box_h + 14)

    y = max(margin_top, min(y, subtitle_safe_bottom - box_h))
    return x, y


def _draw_card(
    canvas: Image.Image,
    item: dict[str, Any],
    frame_w: int,
    frame_h: int,
    slot_offset: int = 0,
) -> None:
    draw = ImageDraw.Draw(canvas, "RGBA")
    scale = max(0.65, frame_h / 720.0)
    kind = item["kind"]
    accent = _hex_to_rgb(item.get("accent"))

    box_w = int((260 if kind == "label_tag" else 310) * scale)
    box_h = int((76 if kind in {"label_tag", "timeline_badge"} else 124 if kind in {"stat_card", "progress_bar"} else 142) * scale)
    x0, y0 = _safe_box_xy(item["position"], box_w, box_h, frame_w, frame_h, slot_offset)
    x1, y1 = x0 + box_w, y0 + box_h
    radius = int(12 * scale)

    # Nền kính mờ tối chuẩn Exploded Works + viền sáng sắc nét
    bg_alpha = 218
    draw.rounded_rectangle(
        [x0, y0, x1, y1],
        radius=radius,
        fill=(12, 18, 30, bg_alpha),
        outline=(*accent, 210),
        width=max(2, int(2 * scale)),
    )
    # Dải nhấn dọc bên trái
    stripe_w = max(5, int(6 * scale))
    draw.rounded_rectangle(
        [x0 + 2, y0 + 2, x0 + stripe_w + 4, y1 - 2],
        radius=max(3, radius // 2),
        fill=(*accent, 255),
    )

    f_val = _load_font(int((30 if kind != "label_tag" else 22) * scale), bold=True)
    f_unit = _load_font(int(14 * scale), bold=True)
    f_lbl = _load_font(int(13 * scale), bold=False)

    pad_x = x0 + int(18 * scale)
    label_txt = (item.get("label") or "").upper()
    val_txt = item.get("value") or ""
    unit_txt = (item.get("unit") or "").upper()

    if kind == "timeline_badge":
        draw.text((pad_x, y0 + int(12 * scale)), val_txt or label_txt, font=f_val, fill=(*accent, 255))
        if val_txt and label_txt:
            draw.text((pad_x, y0 + int(46 * scale)), label_txt, font=f_lbl, fill=(226, 232, 240, 240))
    elif kind == "label_tag":
        draw.ellipse(
            [pad_x, y0 + int(24 * scale), pad_x + int(10 * scale), y0 + int(34 * scale)],
            fill=(*accent, 255),
        )
        draw.text((pad_x + int(18 * scale), y0 + int(16 * scale)), val_txt or label_txt, font=f_val, fill=(248, 250, 252, 255))
        if val_txt and label_txt:
            draw.text((pad_x + int(18 * scale), y0 + int(46 * scale)), label_txt, font=f_lbl, fill=(148, 163, 184, 245))
    elif kind == "gauge":
        pct = float(item.get("gauge_pct") if item.get("gauge_pct") is not None else 0.72)
        draw.text((pad_x, y0 + int(12 * scale)), label_txt, font=f_lbl, fill=(148, 163, 184, 245))
        draw.text((pad_x, y0 + int(34 * scale)), f"{val_txt} {unit_txt}".strip(), font=f_val, fill=(248, 250, 252, 255))
        # Vẽ cung đo góc bán nguyệt ở bên phải / đáy
        cx = x1 - int(58 * scale)
        cy = y1 - int(24 * scale)
        r = int(34 * scale)
        bbox = [cx - r, cy - r, cx + r, cy + r]
        draw.arc(bbox, start=180, end=360, fill=(51, 65, 85, 230), width=max(6, int(7 * scale)))
        end_deg = 180 + int(180 * max(0.0, min(1.0, pct)))
        draw.arc(bbox, start=180, end=end_deg, fill=(*accent, 255), width=max(6, int(7 * scale)))
        ang = math.radians(end_deg)
        nx = cx + int((r - 4) * math.cos(ang))
        ny = cy + int((r - 4) * math.sin(ang))
        draw.line([(cx, cy), (nx, ny)], fill=(248, 250, 252, 255), width=max(2, int(2 * scale)))
    elif kind == "progress_bar":
        pct = float(item.get("gauge_pct") if item.get("gauge_pct") is not None else 0.72)
        draw.text((pad_x, y0 + int(12 * scale)), label_txt, font=f_lbl, fill=(148, 163, 184, 245))
        draw.text((pad_x, y0 + int(34 * scale)), f"{val_txt} {unit_txt}".strip(), font=f_val, fill=(248, 250, 252, 255))
        bar_x0 = pad_x
        bar_x1 = x1 - int(16 * scale)
        bar_y0 = y1 - int(26 * scale)
        bar_y1 = y1 - int(14 * scale)
        draw.rounded_rectangle([bar_x0, bar_y0, bar_x1, bar_y1], radius=4, fill=(51, 65, 85, 220))
        fill_x1 = bar_x0 + int((bar_x1 - bar_x0) * max(0.04, min(1.0, pct)))
        draw.rounded_rectangle([bar_x0, bar_y0, fill_x1, bar_y1], radius=4, fill=(*accent, 255))
    else:  # stat_card
        draw.text((pad_x, y0 + int(14 * scale)), label_txt or "DATA", font=f_lbl, fill=(148, 163, 184, 245))
        draw.text((pad_x, y0 + int(38 * scale)), val_txt, font=f_val, fill=(248, 250, 252, 255))
        if unit_txt:
            draw.text((pad_x, y0 + int(80 * scale)), unit_txt, font=f_unit, fill=(*accent, 255))


def render_overlay_assets(
    callout_spec: dict[str, Any] | str | None,
    width: int,
    height: int,
    out_dir: Path,
    shot_duration: float,
) -> list[dict[str, Any]]:
    """Tạo các PNG RGBA trong suốt khớp kích thước khung hình cho bước FFmpeg overlay."""
    validated = validate_callout_spec(callout_spec)
    items = validated["items"]
    if not items:
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    dur = max(0.5, float(shot_duration or 1.0))

    pos_counts: dict[str, int] = {}
    rendered: list[dict[str, Any]] = []
    for idx, it in enumerate(items, start=1):
        pos = it["position"]
        slot = pos_counts.get(pos, 0)
        pos_counts[pos] = slot + 1

        canvas = Image.new("RGBA", (int(width), int(height)), (0, 0, 0, 0))
        _draw_card(canvas, it, int(width), int(height), slot_offset=slot)
        out_path = out_dir / f"overlay_{idx:02d}.png"
        canvas.save(out_path, format="PNG")

        start_s = min(dur - 0.3, max(0.0, float(it["start_sec"])))
        end_s = min(dur, max(start_s + 0.4, float(it["end_sec"])))
        rendered.append({
            "path": out_path,
            "start_sec": round(start_s, 3),
            "end_sec": round(end_s, 3),
            "fade_sec": round(min(0.35, (end_s - start_s) / 4.0), 3),
            "item": it,
        })
    return rendered


def render_preview_png(
    callout_spec: dict[str, Any] | str | None,
    width: int = 1280,
    height: int = 720,
    bg_image_path: Path | None = None,
) -> bytes:
    """Ghép toàn bộ callout lên keyframe (hoặc nền lưới tối) để xem trước qua HTTP."""
    validated = validate_callout_spec(callout_spec)
    if bg_image_path and Path(bg_image_path).exists():
        base = Image.open(bg_image_path).convert("RGBA").resize((width, height))
    else:
        base = Image.new("RGBA", (width, height), (18, 24, 38, 255))
        draw = ImageDraw.Draw(base)
        for gx in range(0, width, 64):
            draw.line([(gx, 0), (gx, height)], fill=(30, 41, 59, 120), width=1)
        for gy in range(0, height, 64):
            draw.line([(0, gy), (width, gy)], fill=(30, 41, 59, 120), width=1)

    pos_counts: dict[str, int] = {}
    for it in validated["items"]:
        pos = it["position"]
        slot = pos_counts.get(pos, 0)
        pos_counts[pos] = slot + 1
        _draw_card(base, it, width, height, slot_offset=slot)

    buf = io.BytesIO()
    base.convert("RGB").save(buf, format="PNG")
    return buf.getvalue()
