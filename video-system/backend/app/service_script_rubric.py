"""Rubric kịch bản — chuẩn chung để sửa và chấm, không phải cảm tính.

Nguyên tắc: cái gì máy kiểm được thì máy kiểm và **chặn**; chỉ những gì thật sự
cần phán đoán mới đẩy cho người, và khi đó người phải nêu mã lỗi + bằng chứng.

Mọi ngưỡng lấy từ `config/audio_config.yaml` — nguồn duy nhất của nhịp đọc.
Không hardcode số mới ở đây; nếu config đổi thì rubric đổi theo.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

from .config import AUDIO_CONFIG, STYLE_LOCK

# Mã lỗi MÁY kiểm được — chặn duyệt cho tới khi hết.
HARD_CODES = frozenset({
    "TOO_SHORT", "TOO_LONG", "SENTENCE_TOO_LONG", "WPS_MISMATCH",
    "EMPTY_VISUAL", "ON_SCREEN_RULE", "DUPLICATE_NARRATION",
    "EMPTY_NARRATION",
    # Đo 2026-12-01 trên video chuẩn cùng ngách (Paper Billions, 362k view):
    # câu mở đầu bằng chữ thường sau dấu chấm là lỗi gõ, TTS vẫn đọc nhưng
    # phụ đề sai và người duyệt mất tin. Bắt được trong script thật của mình:
    # "...70 to 85 million. about 3 percent of humanity."
    "LOWERCASE_START",
})

# Mã lỗi NGƯỜI chấm — chủ quan nhưng phải có bằng chứng.
SOFT_CODES = frozenset({
    "FACT_WRONG", "OFF_TOPIC", "TONE_OFF", "REDUNDANT",
    "UNCLEAR_REFERENT", "WEAK_HOOK",
    # Số viết bằng chữ số: TTS đọc được nhưng dễ sai (1998, $5, 3.5%) và không
    # khớp cách kênh chuẩn làm — họ viết "forty trillion", đo được 0,3 chữ số
    # trên 1000 từ so với 26,8 ở script của mình. Cảnh báo, không chặn.
    "DIGITS_IN_NARRATION",
    # BANNED_TERM là CẢNH BÁO, không chặn: `style_lock_v3.yaml` còn là stub
    # (status STUB_NO_GENERATION_ALLOWED) nên danh sách từ cấm chưa phải chuẩn
    # cuối. Chặn bằng một danh sách nháp là chặn oan.
    "BANNED_TERM",
})

MIN_WORDS = 4
MAX_WORDS = 45
MAX_SENTENCE_WORDS = 26
# Lệch nhịp: 35% là quá nhạy vì khoảng nghỉ chiếm tỉ lệ khác nhau ở mỗi shot
# (shot ít câu có ít khoảng nghỉ ⇒ nhịp đo được cao hơn). Chỉ báo khi lệch
# vừa lớn về tỉ lệ VÀ lớn về thời gian tuyệt đối.
WPS_TOLERANCE = 0.60
WPS_MIN_ABS_DIFF_SEC = 2.5
DUR_TOLERANCE_SEC = 0.15


def _cfg() -> dict[str, Any]:
    try:
        return (AUDIO_CONFIG or {}).get("tts_en", {}) or {}
    except Exception:  # noqa: BLE001 — rubric không được làm sập request
        return {}


def words_per_sec() -> float:
    try:
        return float(_cfg().get("words_per_sec_estimate", 2.85))
    except (TypeError, ValueError):
        return 2.85


def brand_safe_phrases() -> tuple[str, ...]:
    """Cụm chứa từ cấm nhưng là tên riêng — miễn trừ trước khi quét."""
    try:
        return tuple(str(t) for t in (STYLE_LOCK or {}).get("brand_safe_phrases") or [])
    except Exception:  # noqa: BLE001
        return ()


def banned_terms() -> tuple[str, ...]:
    """Từ khoá style bị cấm — đọc từ config/style_lock_v3.yaml, không hardcode."""
    try:
        return tuple(str(t) for t in (STYLE_LOCK or {}).get("banned_terms") or [])
    except Exception:  # noqa: BLE001
        return ()


def narration_hash(text: str) -> str:
    norm = re.sub(r"\s+", " ", (text or "").strip().lower())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def word_count(text: str) -> int:
    return len([w for w in re.split(r"\s+", (text or "").strip()) if w])


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s]


def lint_shot(shot: dict, *, planned_dur: float | None = None,
              all_narrations: list[str] | None = None,
              wps: float | None = None) -> list[dict]:
    """Trả danh sách vi phạm. Rỗng = đạt chuẩn máy.

    Mỗi vi phạm: {"code", "severity" ('hard'), "detail"}.
    """
    out: list[dict] = []
    narr = (shot.get("narration") or "").strip()
    visual = (shot.get("visual_prompt") or "").strip()

    if not narr:
        out.append({"code": "EMPTY_NARRATION", "severity": "hard",
                    "detail": "Shot không có câu thoại nào."})
    else:
        n = word_count(narr)
        if n < MIN_WORDS:
            out.append({"code": "TOO_SHORT", "severity": "hard",
                        "detail": f"{n} từ — dưới mức tối thiểu {MIN_WORDS}, TTS sẽ ra tiếng cụt."})
        if n > MAX_WORDS:
            out.append({"code": "TOO_LONG", "severity": "hard",
                        "detail": f"{n} từ — trên {MAX_WORDS}, nên tách thành hai shot."})
        for s in _sentences(narr):
            if word_count(s) > MAX_SENTENCE_WORDS:
                out.append({"code": "SENTENCE_TOO_LONG", "severity": "hard",
                            "detail": f"Câu {word_count(s)} từ (tối đa {MAX_SENTENCE_WORDS}): "
                                      f"'{s[:60]}…'"})
        # Shot ngắn: sai số do khoảng nghỉ cố định chiếm tỉ lệ lớn, đo nhịp
        # không còn ý nghĩa. Dưới 4s thì bỏ qua kiểm nhịp.
        if planned_dur and planned_dur >= 4.0:
            rate = wps or words_per_sec()
            expected = n / rate
            drift = abs(expected - planned_dur) / planned_dur
            if drift > WPS_TOLERANCE and abs(expected - planned_dur) > WPS_MIN_ABS_DIFF_SEC:
                out.append({
                    "code": "WPS_MISMATCH", "severity": "hard",
                    "detail": f"{n} từ ≈ {expected:.1f}s nhưng shot dài {planned_dur:.1f}s "
                              f"(lệch {drift * 100:.0f}%) — hình và tiếng sẽ không khớp.",
                })

    if not visual:
        out.append({"code": "EMPTY_VISUAL", "severity": "hard",
                    "detail": "Shot không có visual_prompt."})
    else:
        low = visual.lower()
        for phrase in brand_safe_phrases():
            low = low.replace(phrase.lower(), " ")
        for term in banned_terms():
            if term and term.lower() in low:
                out.append({"code": "BANNED_TERM", "severity": "soft",
                            "detail": f"visual_prompt chứa từ style bị cấm: '{term}'."})

    # Chuẩn thật nằm ở `beat_type`, KHÔNG phải `shot_type`: prompt sinh kịch bản
    # ghi "on_screen_text is REQUIRED for beat_type number, quote and reveal".
    # Bản đầu tôi kiểm `shot_type` nên bắt oan 684 shot đúng chuẩn.
    ost = (shot.get("on_screen_text") or "").strip()
    beat = (shot.get("beat_type") or "").strip().lower()
    # `beat_type` rỗng ở toàn bộ job cũ (đo 2026-12-01: 0/4795 shot có beat_type).
    # Không có beat thì KHÔNG kết luận được — bỏ qua, đừng bắt oan.
    if ost and beat and beat not in {"number", "quote", "reveal"}:
        out.append({"code": "ON_SCREEN_RULE", "severity": "hard",
                    "detail": f"on_screen_text chỉ dùng cho beat number/quote/reveal, "
                              f"shot này có beat_type='{beat or 'trống'}'."})

    if narr:
        # Câu sau dấu chấm phải viết hoa — lỗi gõ, không phải phong cách.
        # Bỏ "..." ra khỏi mẫu: "…And both times" là văn phong, không phải lỗi gõ.
        cleaned = re.sub(r"\.{3,}|…", " ", narr)
        for m in re.finditer(r"(?<![.])[.!?]\s+([a-z])", cleaned):
            out.append({"code": "LOWERCASE_START", "severity": "hard",
                        "detail": f"Sau dấu chấm là chữ thường: '…{narr[max(0, m.start()-24):m.end()+18]}'"})
            break
        digits = re.findall(r"\b\d[\d,.]*\s*(?:%|percent|million|billion|trillion)?", narr)
        if digits:
            out.append({"code": "DIGITS_IN_NARRATION", "severity": "soft",
                        "detail": f"Có {len(digits)} số viết bằng chữ số (vd '{digits[0]}'). "
                                  "Kênh chuẩn viết thành chữ: 'forty trillion'."})

    if all_narrations:
        same = sum(1 for x in all_narrations if narration_hash(x) == narration_hash(narr))
        if narr and same > 1:
            out.append({"code": "DUPLICATE_NARRATION", "severity": "hard",
                        "detail": "Câu này trùng với một shot khác trong cùng job."})
    return out


def _group_beats(shots: list[dict]) -> list[dict]:
    """Gom shot liên tiếp có CÙNG câu thoại thành một beat.

    Đây là hình dạng dữ liệu thật của pipeline: một beat thoại chạy qua nhiều
    shot hình (đo trên job ISS: 82 beat → 385 shot, mỗi shot một visual_prompt
    riêng). Không gom thì mọi luật đều sai: câu bị coi là "lặp", và nhịp đọc bị
    tính trên 2 giây thay vì trên cả beat 10 giây.
    """
    groups: list[dict] = []
    for s in sorted(shots, key=lambda x: int(x.get("index") or x.get("index_num") or 0)):
        narr = (s.get("narration") or "").strip()
        start = float(s.get("audio_start_sec") or 0.0)
        end = float(s.get("audio_end_sec") or 0.0)
        if groups and groups[-1]["key"] == narr.lower():
            groups[-1]["shots"].append(s)
            groups[-1]["dur"] += max(0.0, end - start)
        else:
            groups.append({"key": narr.lower(), "narration": narr,
                           "shots": [s], "dur": max(0.0, end - start)})
    return groups


def lint_item(shots: list[dict]) -> dict:
    """Chấm toàn job ở mức BEAT, không phải mức shot."""
    groups = _group_beats(shots)

    # Nhịp đọc thực của job: mỗi beat đọc một lần, nên đếm từ theo beat.
    total_words = sum(word_count(g["narration"]) for g in groups)
    total_dur = sum(g["dur"] for g in groups)
    job_wps = (total_words / total_dur) if total_dur > 0 and total_words > 0 else None

    # Câu xuất hiện ở NHIỀU beat khác nhau mới là lặp thật. Cùng một beat chạy
    # qua nhiều shot hình là thiết kế, không phải lỗi.
    beat_count: dict[str, int] = {}
    for g in groups:
        if g["narration"]:
            beat_count[g["key"]] = beat_count.get(g["key"], 0) + 1

    per: dict[int, list[dict]] = {}
    total = 0
    for g in groups:
        first = g["shots"][0]
        idx = int(first.get("index") or first.get("index_num") or 0)
        v = lint_shot(
            {**first, "narration": g["narration"]},
            planned_dur=g["dur"] if g["dur"] > 0 else None,
            wps=job_wps,
        )
        # Bỏ kiểm trùng ở mức shot — kiểm ở mức beat bên dưới.
        v = [x for x in v if x["code"] != "DUPLICATE_NARRATION"]
        if g["narration"] and beat_count.get(g["key"], 0) > 1:
            v.append({"code": "DUPLICATE_NARRATION", "severity": "hard",
                      "detail": f"Câu này được nói ở {beat_count[g['key']]} beat khác "
                                "nhau trong cùng job."})
        # Hình lặp mới là lỗi thật: cùng một ảnh cho nhiều shot liền kề.
        prompts = [(x.get("visual_prompt") or "").strip() for x in g["shots"]]
        if len(prompts) > 1 and len(set(prompts)) == 1 and prompts[0]:
            v.append({"code": "REPEATED_VISUAL", "severity": "hard",
                      "detail": f"{len(prompts)} shot liền kề dùng CÙNG một visual_prompt."})
        if v:
            for x in g["shots"]:
                i = int(x.get("index") or x.get("index_num") or 0)
                per[i] = v
                total += 1
    return {"violations": per, "blocking": sum(
        1 for v in per.values() for x in v if x["severity"] == "hard"),
        "clean": total == 0}


# --- Rubric cho PROMPT ẢNH -------------------------------------------------
# Đo job ISS 2026-12-01: 57% wide establishing, 100% máy quay chậm, 2 mood cho
# 13 phút, 0 diagram. Từng prompt đọc riêng thì ổn — hỏng vì CẢ BỘ giống nhau.
# Nên rubric này chấm phân bổ, không chấm từng câu.

WIDE_MAX_RATIO = 0.30
STATIC_MIN_RATIO = 0.15
MIN_PALETTES = 3
WINDOW = 10
WINDOW_WIDE_MAX = 3

_SIZE_PATTERNS = {
    "wide": r"\bwide\b|\bestablishing\b|\bextreme wide\b|\baerial\b|\boverhead\b",
    "medium": r"\bmedium shot\b|\bmedium\b|\bthree-quarter\b|\bwaist\b",
    "close": r"\bclose[- ]?up\b|\bclose detail\b|\binsert shot\b|\bmacro\b|\bdetail shot\b",
}


def _size_of(prompt: str) -> str:
    low = prompt.lower()
    for name in ("close", "medium", "wide"):   # close trước: "close-up" chứa "up"
        if re.search(_SIZE_PATTERNS[name], low):
            return name
    return "unknown"


def _camera_of(prompt: str) -> str:
    m = re.search(r"camera:\s*([a-z0-9 \-]+)", prompt.lower())
    if not m:
        return "none"
    raw = m.group(1)
    for key in ("static", "push-in", "pull-out", "drift", "handheld", "whip", "zoom", "rack"):
        if key in raw:
            return key
    return raw.strip()[:20] or "none"


def lint_visual(shots: list[dict]) -> dict:
    """Chấm phân bổ prompt ảnh của cả job. Trả vi phạm theo shot index."""
    rows = [s for s in shots if (s.get("visual_prompt") or "").strip()]
    if not rows:
        return {"violations": {}, "blocking": 0, "clean": True, "stats": {}}

    n = len(rows)
    sizes = [_size_of(s["visual_prompt"]) for s in rows]
    cams = [_camera_of(s["visual_prompt"]) for s in rows]
    wide_ratio = sizes.count("wide") / n
    static_ratio = cams.count("static") / n
    palettes = {m.lower() for p in rows
                for m in re.findall(r"([a-z][a-z \-]{3,40}palette)", p["visual_prompt"].lower())}

    per: dict[int, list[dict]] = {}

    def _add(i: int, code: str, detail: str) -> None:
        idx = int(rows[i].get("index") or rows[i].get("index_num") or 0)
        per.setdefault(idx, []).append({"code": code, "severity": "hard", "detail": detail})

    if wide_ratio > WIDE_MAX_RATIO:
        # chỉ đánh dấu các shot wide dư, không đánh cả job
        for i, s in enumerate(sizes):
            if s != "wide":
                continue
            _add(i, "WIDE_OVERUSE",
                 f"{wide_ratio*100:.0f}% shot là wide (tối đa {WIDE_MAX_RATIO*100:.0f}%). "
                 "Wide nhìn từ xa, không thấy gì, không có cảm xúc.")

    for start in range(0, n - WINDOW + 1, WINDOW):
        chunk = sizes[start:start + WINDOW]
        if chunk.count("wide") > WINDOW_WIDE_MAX:
            _add(start, "WIDE_RUN",
                 f"{WINDOW} shot liên tiếp có {chunk.count('wide')} wide "
                 f"(tối đa {WINDOW_WIDE_MAX}). Đổi cỡ cảnh.")

    if static_ratio < STATIC_MIN_RATIO:
        _add(0, "NO_STATIC",
             f"chỉ {static_ratio*100:.0f}% shot đứng yên (tối thiểu "
             f"{STATIC_MIN_RATIO*100:.0f}%). Mọi thứ đều trôi thì không có nhịp.")

    if len(palettes) < MIN_PALETTES and n >= 30:
        _add(0, "PALETTE_MONOTONE",
             f"chỉ {len(palettes)} palette cho {n} shot. Mắt không phân biệt được chương.")

    diagram = sum(1 for s in rows if (s.get("shot_type") or "") == "diagram")
    numeric = sum(1 for s in rows if re.search(r"\b\d|\bpercent|million|billion|trillion",
                                               (s.get("narration") or ""), re.I))
    if numeric >= 20 and diagram == 0:
        _add(0, "NO_DIAGRAM",
             f"{numeric} shot có số nhưng 0 shot diagram. Số phải có hình riêng.")

    prefixes = [p["visual_prompt"][:60].lower() for p in rows]
    top_prefix, top_n = (max(((x, prefixes.count(x)) for x in set(prefixes)),
                             key=lambda t: t[1]) if prefixes else ("", 0))
    if top_n >= max(10, n // 2):
        _add(0, "TEMPLATE_REPEAT",
             f"{top_n}/{n} prompt mở bằng cùng một câu: '{top_prefix[:50]}…'. "
             "Style phải nằm trong style lock, không lặp trong từng prompt.")

    blocking = sum(1 for v in per.values() for x in v)
    return {"violations": per, "blocking": blocking, "clean": blocking == 0,
            "stats": {"shots": n, "wide_ratio": round(wide_ratio, 2),
                      "static_ratio": round(static_ratio, 2),
                      "palettes": sorted(palettes), "diagram": diagram}}


# --- THANG ĐIỂM 100 cho bộ prompt ảnh --------------------------------------
# Học từ "How Electricity Actually Works" (Exploded Works, 307k view / 7 ngày):
# mỗi khung là một DỤNG CỤ hoặc một hình cắt mà lời vừa gọi tên. Đo được:
#   - khung 45s: bản đồ Texas + đồng hồ 59.69 Hz (đúng câu "that number started to slip")
#   - khung 120s: hình cắt stator, thấy thanh đồng trong rãnh (đúng "copper bars laid in slots")
#   - khung 300s: cận cảnh synchroscope có nhãn SLOW/FAST + 2 đèn SYNC
# Tức là: hình MANG THÔNG TIN, không phải hình minh hoạ bầu không khí.

SCORE_WEIGHTS = {
    "co_canh": 20,        # phân bổ cỡ cảnh
    "nhip_may_quay": 15,  # static + đa dạng kiểu
    "mang_thong_tin": 25, # diagram / số trên hình / hình cắt
    "nguoi_trong_khung": 15,
    "palette_chuong": 15,
    "khong_lap_khuon": 10,
}

_CUTAWAY = r"cutaway|cross[- ]?section|exploded|see[- ]through|transparent|inside the|cut open|schematic|blueprint"
_INSTRUMENT = r"gauge|dial|meter|readout|display|panel|label|scale|indicator|screen"


def score_visual(shots: list[dict]) -> dict:
    """Chấm 0-100 cho bộ prompt ảnh. Trả điểm từng mục + việc cần sửa."""
    rows = [s for s in shots if (s.get("visual_prompt") or "").strip()]
    if not rows:
        return {"score": 0, "grade": "F", "breakdown": {}, "fixes": ["Không có prompt nào."]}

    n = len(rows)
    prompts = [s["visual_prompt"].lower() for s in rows]
    sizes = [_size_of(p) for p in prompts]
    cams = [_camera_of(p) for p in prompts]
    fixes: list[str] = []
    bd: dict[str, int] = {}

    # 1. Cỡ cảnh (20)
    wide = sizes.count("wide") / n
    close = sum(sizes.count(k) for k in ("close",)) / n
    pts = 20
    if wide > 0.30:
        pts -= min(12, int((wide - 0.30) * 40))
        fixes.append(f"Giảm wide từ {wide*100:.0f}% xuống ≤30%.")
    if close < 0.25:
        pts -= 6
        fixes.append(f"Tăng close/insert/macro lên ≥25% (đang {close*100:.0f}%).")
    bd["co_canh"] = max(0, pts)

    # 2. Nhịp máy quay (15)
    static = cams.count("static") / n
    kinds = len({c for c in cams if c != "none"})
    pts = 15
    if static < 0.15:
        pts -= 8
        fixes.append(f"Thêm shot đứng yên: static ≥15% (đang {static*100:.0f}%).")
    if kinds < 4:
        pts -= 5
        fixes.append(f"Đa dạng máy quay: cần ≥4 kiểu (đang {kinds}).")
    bd["nhip_may_quay"] = max(0, pts)

    # 3. Mang thông tin (25) — mục nặng nhất
    diagram = sum(1 for s in rows if (s.get("shot_type") or "") == "diagram")
    cutaway = sum(1 for p in prompts if re.search(_CUTAWAY, p))
    instrument = sum(1 for p in prompts if re.search(_INSTRUMENT, p))
    on_screen = sum(1 for s in rows if (s.get("on_screen_text") or "").strip())
    info = (min(diagram / max(1, n * 0.15), 1) * 10
            + min(cutaway / max(1, n * 0.10), 1) * 7
            + min(instrument / max(1, n * 0.15), 1) * 5
            + min(on_screen / max(1, n * 0.10), 1) * 3)
    bd["mang_thong_tin"] = int(round(min(25, info)))
    if diagram == 0:
        fixes.append("Thêm shot diagram: số/khái niệm phải có hình riêng.")
    if cutaway == 0:
        fixes.append("Thêm hình cắt (cutaway/cross-section) cho cơ chế bên trong.")
    if on_screen == 0:
        fixes.append("Đặt số liệu vào on_screen_text để hiện trên khung.")

    # 4. Người trong khung (15)
    people = sum(1 for p in prompts if re.search(r"\b(man|woman|person|astronaut|worker|operator|engineer|hand|face|figure)s?\b", p))
    ratio = people / n
    bd["nguoi_trong_khung"] = int(round(min(15, (ratio / 0.20) * 15)))
    if ratio < 0.15:
        fixes.append(f"Thêm người/bàn tay vào khung: ≥15% shot (đang {ratio*100:.0f}%).")

    # 5. Palette theo chương (15)
    pals = {m.lower() for p in prompts for m in re.findall(r"([a-z][a-z \-]{3,40}palette)", p)}
    need = 4 if n >= 60 else 3
    bd["palette_chuong"] = int(round(min(15, len(pals) / need * 15)))
    if len(pals) < need:
        fixes.append(f"Đổi palette theo chương: cần ≥{need} (đang {len(pals)}).")

    # 6. Không lặp khuôn (10)
    prefixes = [p[:60] for p in prompts]
    top = max((prefixes.count(x) for x in set(prefixes)), default=0)
    repeat = top / n
    bd["khong_lap_khuon"] = 10 if repeat < 0.2 else max(0, int(10 - (repeat - 0.2) * 25))
    if repeat >= 0.5:
        fixes.append(f"{repeat*100:.0f}% prompt mở bằng cùng một câu — bỏ câu style khỏi prompt.")

    total = sum(bd.values())
    grade = ("A" if total >= 85 else "B" if total >= 70 else
             "C" if total >= 55 else "D" if total >= 40 else "F")
    return {"score": total, "grade": grade, "breakdown": bd, "fixes": fixes[:6],
            "stats": {"shots": n, "wide_ratio": round(wide, 2),
                      "close_ratio": round(close, 2),
                      "static_ratio": round(static, 2), "diagram": diagram,
                      "cutaway": cutaway, "on_screen": on_screen,
                      "people_ratio": round(ratio, 2), "palettes": len(pals)}}
