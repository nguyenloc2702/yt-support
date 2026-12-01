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


def lint_item(shots: list[dict]) -> dict:
    """Chấm toàn job. Trả {"violations": {...}, "blocking": int, "clean": bool}."""
    narrs = [(s.get("narration") or "") for s in shots]
    # Nhịp đọc THỰC của chính job này: tổng từ / tổng thời lượng thoại. Dùng
    # hằng số 2.85 cho mọi shot thì mọi shot ngắn đều bị báo lệch như nhau —
    # đó là sai số hệ thống, không phải lỗi kịch bản.
    total_words = sum(word_count(x) for x in narrs)
    total_dur = sum(max(0.0, float(s.get("audio_end_sec") or 0)
                        - float(s.get("audio_start_sec") or 0)) for s in shots)
    job_wps = (total_words / total_dur) if total_dur > 0 and total_words > 0 else None
    per: dict[int, list[dict]] = {}
    total = 0
    for s in shots:
        idx = int(s.get("index") or s.get("index_num") or 0)
        start = float(s.get("audio_start_sec") or 0.0)
        end = float(s.get("audio_end_sec") or 0.0)
        dur = end - start if end > start else None
        v = lint_shot(s, planned_dur=dur, all_narrations=narrs, wps=job_wps)
        if v:
            per[idx] = v
            total += len(v)
    return {"violations": per, "blocking": total, "clean": total == 0}
