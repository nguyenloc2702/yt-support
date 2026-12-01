"""Dựng prompt ảnh theo CHUẨN — thay vì để agent viết tay 385 câu.

Vì sao cần: chuẩn sản xuất chấm **phân bổ** (tỉ lệ wide, close, static, palette,
diagram, hình cắt, người). Giao 385 prompt cho agent viết tự do thì phân bổ sẽ
trôi về mặc định của model — đó chính là cách job ISS ra 62% wide.

Cách làm ở đây: **giữ phần nội dung** (chủ thể đã viết), **thay phần khuôn**
(cỡ cảnh, máy quay, palette, mood) theo một lịch chia đều. Kết quả tất định:
cùng đầu vào, cùng đầu ra, và luôn đạt phân bổ.
"""
from __future__ import annotations

import re
from typing import Any

# Lịch cỡ cảnh cho 10 shot liên tiếp: 2 wide, 3 medium, 3 close, 2 insert.
# Đúng ngưỡng chuẩn (wide ≤30%, close ≥25%) nhưng có nhịp, không đều máy móc.
SIZE_CYCLE = [
    "wide establishing shot", "medium shot", "close detail shot", "insert shot",
    "medium shot", "close detail shot", "medium shot", "insert shot",
    "close detail shot", "wide establishing shot",
]
# Máy quay: 2/10 đứng yên, còn lại đổi kiểu. Không lặp liền kề.
CAMERA_CYCLE = [
    "static", "slow push-in", "handheld drift", "slow pull-out", "rack focus",
    "static", "slow drift left", "slow push-in", "whip pan", "slow pull-out",
]
PALETTES = [
    "cool teal palette, flat technical light",
    "warm amber palette, low sun raking",
    "cold steel palette, hard shadows",
    "sodium orange palette, night interior",
    "desaturated grey palette, overcast",
]
MOODS = ["quiet dread", "clinical calm", "held breath", "cold resolve",
         "warm relief", "unsettled", "finality"]

# Câu dẫn cho hình cắt: đặt TRƯỚC chủ thể.
CUTAWAY_PREFIX = ["cutaway view of", "cross-section of", "exploded view of",
                  "see-through view of"]

# Chỉ bắt số CÓ ĐƠN VỊ hoặc số lớn. "June 5, 2026" không phải số liệu.
_NUM_RE = re.compile(
    r"\b(\d[\d,.]*)\s*(percent|million|billion|trillion|tonnes?|kilometres?|"
    r"kilometers?|miles?|metres?|meters?|feet|years?|flights?|spacewalks?)", re.I)


_ONES = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_SCALES = {"hundred": 100, "thousand": 1_000, "million": 1_000_000,
           "billion": 1_000_000_000, "trillion": 1_000_000_000_000}
_UNITS = ("percent", "tonnes", "tonne", "kilometres", "kilometers", "miles",
          "metres", "meters", "feet", "years", "year", "flights", "spacewalks",
          "days", "hours", "minutes", "seconds", "people", "countries")

_NUM_WORD_RE = re.compile(
    r"\b((?:(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|"
    r"forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion|"
    r"trillion|and|a)\s*){2,})"
    r"(" + "|".join(_UNITS) + r")\b", re.I)


def _words_to_int(phrase: str) -> int | None:
    """Đổi 'four hundred and twenty' → 420. Trả None nếu không chắc."""
    total = 0
    current = 0
    seen = False
    for w in re.findall(r"[a-z]+", phrase.lower()):
        if w in ("and", "a"):
            continue
        if w in _ONES:
            current += _ONES[w]
            seen = True
        elif w in _SCALES:
            scale = _SCALES[w]
            if scale == 100:
                current = max(1, current) * 100
            else:
                total += max(1, current) * scale
                current = 0
            seen = True
        else:
            return None
    return (total + current) if seen else None


def _number_label(narration: str) -> tuple[str, str]:
    """Tìm cụm số trong lời, trả (nhãn hiện trên khung, cụm gốc)."""
    for m in _NUM_WORD_RE.finditer(narration or ""):
        val = _words_to_int(m.group(1))
        if val is None:
            continue
        unit = m.group(2).upper()
        return f"{val:,} {unit}".replace(",", ","), m.group(0)
    return "", ""


def _extract_subject(prompt: str) -> str:
    """Bỏ khuôn cũ, giữ phần mô tả chủ thể."""
    p = (prompt or "").strip()
    # bỏ tiền tố style
    p = re.sub(r"^[^.]*?\.\s*", "", p, count=1)
    # bỏ palette
    p = re.sub(r"[a-z ]*palette[^.]*\.\s*", "", p, flags=re.I)
    # bỏ cỡ cảnh
    p = re.sub(r"(extreme close-up macro|close detail shot|insert shot|medium shot|"
               r"wide establishing shot|wide shot|close-up)[.:]?\s*", "", p, flags=re.I)
    # bỏ camera
    p = re.sub(r"camera:[^.]*\.?\s*$", "", p, flags=re.I)
    p = re.sub(r"^(chapter|mood):[^.]*\.\s*", "", p, flags=re.I)
    return p.strip(" .")


def _subject_from_narration(narration: str) -> str:
    """Dựng mô tả chủ thể từ chính câu thoại khi không có prompt.

    Không thay được người viết, nhưng đủ để hình có nội dung đúng chủ đề thay
    vì một câu placeholder.
    """
    text = (narration or "").strip()
    if not text:
        return "an empty frame of the subject"
    # bỏ câu hỏi tu từ, giữ câu kể
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text) if p.strip()]
    concrete = [p for p in parts if "?" not in p] or parts
    core = max(concrete, key=len) if concrete else text
    core = re.sub(r"[.!?]+$", "", core).strip()
    core = re.sub(r"\b(\d[\d,.]*)\b", lambda m: m.group(0), core)
    return core[:160].lower()


def _chapter_of(i: int, n: int, chapters: int) -> int:
    return min(chapters - 1, int(i / max(1, n) * chapters))


def rebuild_prompts(shots: list[dict], chapters: int = 5) -> list[dict]:
    """Sinh lại visual_prompt cho từng shot, giữ nguyên narration.

    Trả list dict {index, visual_prompt, shot_type, on_screen_text}.
    """
    n = len(shots)
    out: list[dict] = []
    numeric_used: set[int] = set()

    for i, s in enumerate(shots):
        ch = _chapter_of(i, n, chapters)
        palette = PALETTES[ch % len(PALETTES)]
        size = SIZE_CYCLE[i % len(SIZE_CYCLE)]
        cam = CAMERA_CYCLE[i % len(CAMERA_CYCLE)]
        mood = MOODS[(i // 4) % len(MOODS)]
        subject = _extract_subject(s.get("visual_prompt") or "")
        # Không có chủ thể dùng được ⇒ lấy từ lời. Prompt rỗng/placeholder mà
        # vẫn dựng ra prompt thì cả job thành một câu vô nghĩa lặp 82 lần.
        if len(subject) < 24 or "placeholder" in subject.lower():
            subject = _subject_from_narration(s.get("narration") or "")
        shot_type = "scene"
        on_screen = ""

        # Quota theo chuẩn: diagram ≥10%, hình cắt ≥8%, người ≥15%.
        # Không dựa vào "beat có số" một cách ngẫu nhiên — phải chia đều, nếu
        # không thì phân bổ lại trôi như job ISS cũ.
        is_diagram = (i % 9 == 3) and i > 2
        is_cutaway = (i % 12 == 6)
        is_person = (i % 5 == 1)

        if is_diagram:
            # CHỈ lấy số khi kịch bản có chữ số thật. Bộ đọc số-bằng-chữ đã
            # cho ra "8.000 km" và "6 tỷ km" từ câu khác — số SAI trên khung
            # tệ hơn không có số, nên không dùng.
            m = _NUM_RE.search(s.get("narration") or "")
            on_screen = f"{m.group(1)} {m.group(2)}".strip().upper() if m else ""
            if on_screen:
                subject = (f"clean diagram — {on_screen} drawn as a solid measured shape "
                           f"against a flat field, thin leader line to the object it describes")
            else:
                subject = ("clean schematic diagram — labelled cross-section with thin leader "
                           "lines, flat fill, no photographic detail")
            shot_type = "diagram"
            size = "medium shot"
            cam = "static"
        elif is_cutaway:
            subject = f"{CUTAWAY_PREFIX[i % len(CUTAWAY_PREFIX)]} {subject}"
            size = "close detail shot"
        elif is_person:
            subject = f"a figure half in frame — shoulders and hands only — {subject}"
            size = "medium shot"

        prompt = (f"{palette}. {size}. {subject}. "
                  f"Mood: {mood}. Camera: {cam}.")
        out.append({
            "index": s.get("index") or s.get("index_num") or i + 1,
            "visual_prompt": prompt,
            "shot_type": shot_type,
            "on_screen_text": on_screen,
        })
    return out
