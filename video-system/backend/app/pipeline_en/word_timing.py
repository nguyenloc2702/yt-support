"""Mốc thời gian TỪNG TỪ của TTS → cửa sổ hiển thị overlay.

Vì sao có file này: overlay (`service_overlays.py`) trước đây đoán cửa sổ hiển thị
theo tỉ lệ độ dài shot (vào 20%, ra 85%). Với shot 7,5 s, số "27 YEARS" hiện ra ở
giây 1,5 trong khi người dẫn đọc "twenty-seven" ở giây 5,2 — lệch 3,7 s, và đây là
lỗi đồng bộ nhìn thấy rõ nhất của output. edge-tts đã trả về `WordBoundary` với
offset chính xác; file này biến chúng thành cửa sổ bám đúng lúc từ được đọc.

Module thuần: không DB, không ffmpeg, không network — unit-test được bằng list
thường. Ngoại lệ duy nhất là `persist_word_timings()`: nó nhận một connection
sqlite ĐÃ MỞ và chạy đúng một câu UPDATE, để chỗ gọi chỉ cần một dòng.
"""
from __future__ import annotations

import json
import math
import re
from typing import Any

# edge-tts trả `offset`/`duration` của WordBoundary bằng đơn vị 100 nano-giây.
# Xác nhận trên edge-tts 7.3.1 đã cài: `edge_tts/constants.py` có
# TICKS_PER_SECOND = 10_000_000 kèm ghi chú "Microsoft's offset/duration metadata
# uses 100-nanosecond ticks", và `edge_tts/submaker.py` đổi tick -> micro-giây
# bằng `timedelta(microseconds=msg["offset"] / 10)`, tức 1 s = 1e7 tick.
TICKS_PER_SEC = 10_000_000

DEFAULT_PAD_IN = 0.12
DEFAULT_PAD_OUT = 0.35
# Overlay nháy 200 ms còn tệ hơn overlay hiện sớm một chút: luôn giữ tối thiểu
# 0,6 s để mắt kịp đọc số.
MIN_DISPLAY_SEC = 0.6

_ARTICLES = frozenset({"the", "a", "an"})
_NON_WORD = re.compile(r"[^a-z0-9]+")


def normalize_word(text: Any) -> str:
    """Chuẩn hoá một từ để so khớp: bỏ hoa, bỏ dấu câu, nối từ ghép.

    "Twenty-seven" -> "twentyseven" — trùng với phép nối boundary
    ["twenty", "seven"] -> "twentyseven", nên gạch nối không còn là rào cản.
    """
    return _NON_WORD.sub("", str(text or "").lower())


def _clean(timings: Any) -> list[dict[str, Any]]:
    """Lọc về đúng dạng [{"w": str, "s": float, "e": float}], bỏ entry hỏng."""
    if not isinstance(timings, (list, tuple)):
        return []
    out: list[dict[str, Any]] = []
    for item in timings:
        if not isinstance(item, dict):
            continue
        try:
            start = float(item.get("s"))
            end = float(item.get("e"))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(start) or not math.isfinite(end):
            continue
        start = max(0.0, start)
        end = max(start, end)
        out.append({"w": str(item.get("w") or ""), "s": round(start, 3), "e": round(end, 3)})
    return out


def boundaries_from_chunks(chunks: Any) -> list[dict[str, Any]]:
    """Đổi chunk `WordBoundary` thô của edge-tts thành giây, tương đối trong shot.

    Offset của edge-tts đã tính từ đầu luồng audio của chính câu đó: `communicate.py`
    cộng `offset_compensation` (tính từ số byte MP3 CBR đã nhận) khi phải gửi text
    thành nhiều request, nên offset liên tục từ 0 của audio. Vì vậy KHÔNG trừ offset
    của boundary đầu: offset đầu (~0,05-0,1 s) là khoảng lặng thật có trong file,
    trừ đi sẽ đẩy mọi từ sớm hơn thực tế đúng bằng khoảng lặng đó.
    """
    if not isinstance(chunks, (list, tuple)):
        return []
    out: list[dict[str, Any]] = []
    for chunk in chunks:
        if not isinstance(chunk, dict) or chunk.get("type") != "WordBoundary":
            continue
        try:
            offset = float(chunk.get("offset"))
            duration = float(chunk.get("duration") or 0.0)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(offset) or not math.isfinite(duration):
            continue
        start = max(0.0, offset / TICKS_PER_SEC)
        end = max(start, start + max(0.0, duration) / TICKS_PER_SEC)
        out.append({"w": str(chunk.get("text") or ""), "s": round(start, 3), "e": round(end, 3)})
    return out


def to_json(timings: Any) -> str | None:
    """Serialize để ghi vào `shots.word_timings_json`. Rỗng -> None (NULL)."""
    items = _clean(timings)
    if not items:
        return None
    return json.dumps(items, ensure_ascii=False, separators=(",", ":"))


def from_json(raw: Any) -> list[dict[str, Any]]:
    """Đọc lại từ DB/JSON. Chấp nhận None, list sẵn, JSON hỏng -> []."""
    if raw is None or raw == "" or raw == b"":
        return []
    if isinstance(raw, (list, tuple)):
        return _clean(raw)
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = bytes(raw).decode("utf-8", "replace")
        except Exception:
            return []
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return []
        return _clean(parsed)
    return []


def anchor_window(
    timings: Any, anchor_text: Any, max_span: float = 6.0
) -> tuple[float, float] | None:
    """Tìm cửa sổ (giây) của cụm từ `anchor_text` trong `timings`.

    Ghép chuỗi đã chuẩn hoá của các từ liên tiếp rồi so với anchor đã chuẩn hoá,
    nên "twenty-seven" khớp 2 boundary ["twenty", "seven"] và trả span từ từ ĐẦU
    đến từ CUỐI. Chấp nhận mạo từ đứng trước ("the twenty-seven years"): mạo từ
    được tính vào span vì nó cũng được đọc.

    Không tìm thấy -> None. Thà không có cửa sổ (chỗ gọi rơi về 20%/85%) còn hơn
    trả một cửa sổ sai — overlay sai chỗ tệ hơn overlay hiện muộn.
    """
    words = _clean(timings)
    target = normalize_word(anchor_text)
    if not words or not target:
        return None
    try:
        span_limit = float(max_span)
    except (TypeError, ValueError):
        span_limit = 6.0
    norm = [normalize_word(w["w"]) for w in words]
    n = len(words)

    for i in range(n):
        # skip=0: khớp đúng vị trí; skip=1: bỏ qua mạo từ đứng ngay trước cụm.
        for skip in (0, 1):
            if skip and norm[i] not in _ARTICLES:
                continue
            acc = ""
            k = i + skip
            while k < n:
                piece = norm[k]
                if not piece:
                    k += 1
                    continue
                acc += piece
                if not target.startswith(acc):
                    break
                if acc == target:
                    start = words[i]["s"]
                    end = words[k]["e"]
                    if end - start <= span_limit:
                        return (round(start, 3), round(end, 3))
                    break
                k += 1
    return None


def fallback_window(shot_dur: Any) -> tuple[float, float]:
    """Cửa sổ dự phòng y như luật cũ: vào ở 20%, ra ở 85% độ dài shot."""
    try:
        dur = float(shot_dur)
    except (TypeError, ValueError):
        dur = 0.0
    if not math.isfinite(dur) or dur < 0:
        dur = 0.0
    win_start = round(dur * 0.20, 3)
    win_end = round(dur * 0.85, 3)
    if win_end <= win_start:
        win_end = win_start + 0.5
    return (win_start, win_end)


def _clamp_window(in_sec: float, out_sec: float, shot_dur: float) -> tuple[float, float]:
    """Kẹp vào [0, shot_dur] và bảo đảm hiển thị >= MIN_DISPLAY_SEC khi đủ chỗ."""
    hi = shot_dur if shot_dur > 0 else 0.0
    start = min(max(in_sec, 0.0), hi)
    end = min(max(out_sec, 0.0), hi)
    if end - start < MIN_DISPLAY_SEC:
        end = start + MIN_DISPLAY_SEC
        if end > hi:
            end = hi
            start = max(0.0, hi - MIN_DISPLAY_SEC)
    return (start, end)


def _spec_anchors(spec: Any) -> list[str]:
    """Lấy (các) chuỗi anchor của spec, theo thứ tự ưu tiên."""
    out: list[str] = []
    candidates: list[Any] = []
    if isinstance(spec, dict):
        candidates.extend([spec.get("anchor"), spec.get("anchor_text")])
        items = spec.get("items")
        if isinstance(items, list):
            for it in items:
                if isinstance(it, dict):
                    candidates.extend([it.get("anchor_word"), it.get("anchor")])
    elif isinstance(spec, list):
        for it in spec:
            if isinstance(it, dict):
                candidates.extend([it.get("anchor_word"), it.get("anchor")])
    for c in candidates:
        if isinstance(c, (list, tuple)):
            out.extend(str(x).strip() for x in c if str(x or "").strip())
        elif str(c or "").strip():
            out.append(str(c).strip())
    return out


def align_callout(
    spec: Any,
    timings: Any,
    shot_dur: Any,
    pad_in: float = DEFAULT_PAD_IN,
    pad_out: float = DEFAULT_PAD_OUT,
) -> dict[str, Any]:
    """Trả bản copy của `spec` với `in_sec`/`out_sec` bám lúc từ được đọc.

    Ưu tiên `anchor_window` trên anchor của spec; không khớp được thì rơi về
    `fallback_window` (20%/85%) — tức là xấu nhất cũng bằng hành vi cũ.
    Không bao giờ raise: hàm này chạy trong vòng lặp render từng frame, một
    exception ở đây giết cả bản render.
    """
    try:
        dur = float(shot_dur)
    except (TypeError, ValueError):
        dur = 0.0
    if not math.isfinite(dur) or dur < 0:
        dur = 0.0
    try:
        pin = max(0.0, float(pad_in))
        pout = max(0.0, float(pad_out))
    except (TypeError, ValueError):
        pin, pout = DEFAULT_PAD_IN, DEFAULT_PAD_OUT

    out: dict[str, Any] = dict(spec) if isinstance(spec, dict) else {}

    window: tuple[float, float] | None = None
    max_span = min(6.0, dur) if dur > 0 else 6.0
    max_span = max(max_span, MIN_DISPLAY_SEC)
    for anchor in _spec_anchors(spec):
        window = anchor_window(timings, anchor, max_span=max_span)
        if window is not None:
            break

    if window is not None:
        start, end = window[0] - pin, window[1] + pout
    else:
        start, end = fallback_window(dur)
    start, end = _clamp_window(start, end, dur)
    out["in_sec"] = round(start, 3)
    out["out_sec"] = round(end, 3)
    return out


def persist_word_timings(conn: Any, shot_id: Any, timings: Any) -> None:
    """Ghi mốc từ vào `shots.word_timings_json` — chỗ gọi chỉ cần một dòng."""
    raw = to_json(timings)
    conn.execute("UPDATE shots SET word_timings_json=? WHERE id=?", (raw, shot_id))
    conn.commit()
