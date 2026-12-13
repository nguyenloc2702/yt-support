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
_UNITS = ("percent", "tonnes", "tonne", "tons", "ton", "kg",
          "km/h", "kph", "mph", "km", "kilometres", "kilometers", "miles",
          "metres", "meters", "feet", "years", "year", "flights", "spacewalks",
          "days", "hours", "minutes", "seconds", "people", "countries",
          "degrees", "times")

# "twenty-seven" (có gạch nối) là cách viết chuẩn của số từ 21-99; `\s*` cũ
# không khớp nên "Twenty-seven years" trả về nhãn RỖNG và con số không bao giờ
# lên khung. Cho phép cả khoảng trắng, gạch nối và gạch ngang.
_WORD_SEP = r"[\s\-\u2013\u2014]*"

_NUM_WORD_RE = re.compile(
    r"\b((?:(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|"
    r"forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion|"
    r"trillion|and|a)" + _WORD_SEP + r"){2,})"
    r"(" + "|".join(_UNITS) + r")\b", re.I)

# Chữ số Ả Rập đi kèm đơn vị: "27 years", "27,600 km/h". Cùng bộ đơn vị với
# dạng chữ, để `_number_label` đọc được cả hai cách viết số.
_NUM_DIGIT_RE = re.compile(
    r"\b(\d[\d,]*(?:\.\d+)?)\s*(" + "|".join(_UNITS) + r")\b", re.I)

# Người chỉ được đưa vào khung khi lờithoại/chủ thể CÓ người thật. Ép cổng 15%
# vào shot nói về bình nhiên liệu hay bóng đêm đường phố là tạo ảnh vô lý.
# Không dùng đại từ (he/she/they/them) — "two stacks of them", "they call it"
# là những chỗ từng bị hiểu nhầm là có người.
_PERSON_RE = re.compile(
    r"\b(astronauts?|cosmonauts?|crew|peoples?|persons?|men|man|women|woman|"
    r"twins?|children|child|someone|engineers?|commanders?|figures?|humans?|"
    r"bodies|body)\b", re.I)
# Bàn tay/găng chỉ coi là có người khi KHÔNG phải đồ vật trưng bày.
_HAND_RE = re.compile(r"\b(hands?|gloves?|fingertip)\b", re.I)
_OBJECT_RE = re.compile(r"\b(museum|case|stand|exhibit|display|coin|coins|photo|"
                        r"drawing|statue)\b", re.I)

# CHỈ những môi trường này mới bắt buộc mũ kín.
# - vacuum / spacewalk / EVA: chân không.
# - exterior / hull / truss / airlock: ngoài thân tàu.
# - "outside the station/hull/module", "cut through a bracket": thoát ra ngoài.
# Không đưa "orbit", "floating", "drifting" vào đây: người ĐANG TRONG trạm cũng
# "in orbit" và cũng "floating" trong trọng lực vi mô — đội mũ trong cabin là sai.
_EVA_RE = re.compile(
    r"\b(vacuum|spacewalks?|eva|exterior|hull|truss|airlock|"
    r"outside the (?:station|hull|module|spacecraft|vehicle|ship)|"
    r"on the outside|cut through a bracket)\b", re.I)
# Trường hợp "một người ở trên quỹ đạo, một người trên mặt đất" thì chỉ người
# trên quỹ đạo cần mũ — tách riêng để chèn mô tả đúng chỗ.
_ORBIT_FIGURE_RE = re.compile(
    r"\b(astronauts?|cosmonauts?|crew|people|persons?|twins?|figures?|humans?)\b"
    r"[^.]{0,70}\bin orbit\b|\bin orbit\b[^.]{0,70}\b"
    r"(astronauts?|cosmonauts?|crew|people|persons?|twins?|figures?|humans?)\b", re.I)
# Đã mô tả mũ/visor thì không chèn lại.
_SUIT_RE = re.compile(r"\b(helmet|visor|faceplate|eva suit|pressurized)\b", re.I)
# Ngược lại: trong cabin có áp suất thì cấm đội mũ — ghi rõ để muse không
# "bảo đảm an toàn" bằng cách chèn mũ vào ảnh nội thất.
_CABIN_RE = re.compile(r"\b(module|cabin|capsule|cupola|corridor|interior|"
                       r"inside the station|pressurized)\b", re.I)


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
    """Tìm cụm số trong lời, trả (nhãn hiện trên khung, cụm gốc).

    Nhận cả số viết bằng chữ ("twenty-seven years") lẫn chữ số ("27 years").
    Nhãn chuẩn hoá thành "27 YEARS" — dấu phẩy chỉ dùng để phân cách hàng nghìn,
    không có phép thay dấu phẩy rỗng nào.
    """
    text = narration or ""
    for m in _NUM_WORD_RE.finditer(text):
        val = _words_to_int(m.group(1))
        if val is None:
            continue
        return f"{val:,} {m.group(2).upper()}", m.group(0)
    for m in _NUM_DIGIT_RE.finditer(text):
        raw = m.group(1).replace(",", "")
        try:
            num = float(raw)
        except ValueError:
            continue
        label = f"{int(num):,}" if num.is_integer() else f"{num:,.2f}".rstrip("0").rstrip(".")
        return f"{label} {m.group(2).upper()}", m.group(0)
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
    # bỏ camera/mood/chapter ở BẤT KỲ đâu — compiler cũ từng nhét "Mood:..."
    # vào giữa chủ thể, rebuild mà không dọn thì ra "Mood: x. Mood: x."
    p = re.sub(r"\b(camera|mood|chapter):[^.]*\.?", "", p, flags=re.I)
    p = re.sub(r"\s{2,}", " ", p)
    # bỏ cụm "người lộ nửa người" do bản compiler cũ chèn — chính nó làm
    # shot bình nhiên liệu, số tiền, bóng đêm cũng có một cái vai người vô nghĩa.
    p = re.sub(r"a figure half in frame\s*—\s*shoulders and hands only\s*—\s*",
               "", p, flags=re.I)
    # Rác từ bản prompt cũ: "exploded view of very , subject small in frame."
    p = re.sub(r"(?:exploded view of\s*)?very\s*,\s*subject small in frame\.?",
               "", p, flags=re.I)
    # Idempotent: rebuild chạy lại lần 2 không được nhân đôi prefix/clause
    # do chính compiler này sinh ra ở lần trước.
    p = re.sub(r"a suited figure visible chest-up, helmet and visor clearly closed\s*—\s*",
               "", p, flags=re.I)
    p = re.sub(r"a person visible chest-up, face readable\s*—\s*", "", p, flags=re.I)
    p = re.sub(r"The (?:figure in orbit wears|human figure wears|person is inside)"
               r"[^.]*\.?", "", p, flags=re.I)
    # Bỏ mọi tiền tố cắt ngang ở đầu để is_cutaway chỉ thêm đúng một cái.
    for _ in range(4):
        stripped = re.sub(
            r"^(?:cutaway view of|cross-section of|exploded view of|see-through view of)\s*",
            "", p, flags=re.I)
        if stripped == p:
            break
        p = stripped
    return p.strip(" .")


def _has_person(narration: str, subject: str) -> bool:
    """Chỉ đưa người vào khung khi có người thật trong lời hoặc chủ thể."""
    text = (narration or "") + " " + (subject or "")
    if _PERSON_RE.search(text):
        return True
    # "A glove. A patch. A tool." trong tủ bảo tàng là đồ vật, không phải người.
    return bool(_HAND_RE.search(text) and not _OBJECT_RE.search(text))


def _needs_eva(narration: str, subject: str) -> bool:
    """Có người + chân không/ngoài thân tàu MỚI bắt buộc mũ kín."""
    text = (narration or "") + " " + (subject or "")
    return bool(_EVA_RE.search(text)) or bool(_ORBIT_FIGURE_RE.search(text))


def _suit_clause(narration: str, subject: str) -> str:
    """Chèn mô tả bộ đồ kín đúng chỗ; cabin có áp suất thì KHÔNG chèn."""
    if not _needs_eva(narration, subject) or not _has_person(narration, subject):
        return ""
    if _SUIT_RE.search(subject or ""):
        return ""
    if _ORBIT_FIGURE_RE.search((narration or "") + " " + (subject or "")):
        return (" The figure in orbit wears a sealed EVA suit with helmet and "
                "visor fully closed; the figure on the ground does not")
    return (" The human figure wears a sealed EVA suit with the helmet and "
            "visor fully closed; no bare face in vacuum")


def _cabin_clause(narration: str, subject: str) -> str:
    """Trong cabin có áp suất: nói rõ KHÔNG đội mũ để muse khỏi đoán sai."""
    text = (narration or "") + " " + (subject or "")
    if _needs_eva(text, "") or not _has_person(text, ""):
        return ""
    if not _CABIN_RE.search(text):
        return ""
    if _SUIT_RE.search(text):
        return ""
    return " The person is inside a pressurized cabin and is not wearing a helmet"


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
        elif is_person and _has_person(s.get("narration") or "", subject):
            # Có người thật thì mới đặt người vào khung, và phải đúng môi trường.
            narr_now = s.get("narration") or ""
            if (_needs_eva(narr_now, subject)
                    and not _ORBIT_FIGURE_RE.search(narr_now + " " + subject)):
                subject = (f"a suited figure visible chest-up, helmet and visor "
                           f"clearly closed — {subject}")
            else:
                # Trường hợp một người trên quỹ đạo / một người trên mặt đất:
                # để _suit_clause ghi rõ chỉ người trên quỹ đạo mới có mũ.
                subject = f"a person visible chest-up, face readable — {subject}"
            size = "medium shot"

        narr = s.get("narration") or ""
        suit = _suit_clause(narr, subject)
        if suit:
            subject = subject.rstrip(" .") + ". " + suit.strip()
        cabin = _cabin_clause(narr, subject)
        if cabin:
            subject = subject.rstrip(" .") + ". " + cabin.strip()
        prompt = (f"{palette}. {size}. {subject}. "
                  f"Mood: {mood}. Camera: {cam}.")
        out.append({
            "index": s.get("index") or s.get("index_num") or i + 1,
            "visual_prompt": prompt,
            "shot_type": shot_type,
            "on_screen_text": on_screen,
        })
    return out
