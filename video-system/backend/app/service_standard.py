"""Chuẩn sản xuất — một bộ ngưỡng áp cho MỌI nội dung.

Mọi ngưỡng đọc từ `config/production_standard.yaml`. Không hardcode số ở đây.

Điểm chốt: chuẩn này **chặn ở cửa bật sản xuất**, không chặn lúc tạo job. Anh
được tạo và sửa bao nhiêu lần cũng được; chỉ khi bật công tắc để muse vào thì
mới phải đạt. Đó là lúc tiền bắt đầu cháy.
"""
from __future__ import annotations

import re
from typing import Any

from . import service_script_rubric as rubric
from .config import CONFIG_DIR
from .store import Store

_STD: dict[str, Any] | None = None


def standard() -> dict[str, Any]:
    global _STD
    if _STD is None:
        import yaml
        with open(CONFIG_DIR / "production_standard.yaml", encoding="utf-8") as f:
            _STD = yaml.safe_load(f) or {}
    return _STD


def _v(section: str, key: str) -> Any:
    return ((standard().get(section) or {}).get(key) or {}).get("value")


def _req(section: str, key: str) -> bool:
    return bool(((standard().get(section) or {}).get(key) or {}).get("required"))


def _why(section: str, key: str) -> str:
    return str(((standard().get(section) or {}).get(key) or {}).get("why") or "")


def _check(cid: str, label: str, actual: float, need: float, *, kind: str,
           section: str, key: str) -> dict[str, Any]:
    if kind == "max":
        ok = actual <= need
        target = f"≤ {need:g}"
    elif kind == "min":
        ok = actual >= need
        target = f"≥ {need:g}"
    else:  # eq
        ok = actual == need
        target = f"= {need:g}"
    return {
        "id": cid, "label": label, "ok": ok, "actual": actual, "target": target,
        "required": _req(section, key), "why": _why(section, key),
    }


def _named_entities(text: str) -> int:
    """Đếm tên riêng thô: chữ hoa không đứng đầu câu, không phải 'I'."""
    names: set[str] = set()
    for sent in re.split(r"(?<=[.!?])\s+", text):
        words = sent.split()
        for w in words[1:]:
            clean = re.sub(r"[^A-Za-z'\-]", "", w)
            if len(clean) >= 2 and clean[0].isupper() and clean != "I":
                names.add(clean.lower())
    return len(names)


def evaluate(store: Store, item_id: str) -> dict[str, Any]:
    """Chấm job theo chuẩn. Trả pass/fail + từng mục + việc phải sửa."""
    shots = [dict(r) for r in store.query(
        "SELECT index_num, shot_type, narration, visual_prompt, on_screen_text, "
        "audio_start_sec, audio_end_sec FROM shots WHERE item_id=? "
        "AND status != 'superseded' ORDER BY index_num", (item_id,))]
    if not shots:
        return {"item_id": item_id, "pass": False, "score": 0,
                "checks": [], "fixes": ["Job chưa có shot nào."]}

    beats = rubric._group_beats(shots)
    text = " ".join(g["narration"] for g in beats)
    words = len(re.findall(r"[A-Za-z']+", text))
    dur = sum(g["dur"] for g in beats) or 1.0
    wpm = words / dur * 60
    longest_beat = max((len(g["narration"].split()) for g in beats), default=0)
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text) if len(s.split()) > 2]
    longest_sentence = max((len(s.split()) for s in sentences), default=0)
    questions = text.count("?") / max(1, words) * 1000
    digits = len(re.findall(r"\b\d", text)) / max(1, words) * 1000

    checks = [
        _check("script_length", "Độ dài kịch bản", words, _v("script", "min_words"),
               kind="min", section="script", key="min_words"),
        _check("script_wpm_min", "Nhịp đọc (chậm nhất)", round(wpm, 1),
               _v("script", "min_wpm"), kind="min", section="script", key="min_wpm"),
        _check("script_wpm_max", "Nhịp đọc (nhanh nhất)", round(wpm, 1),
               _v("script", "max_wpm"), kind="max", section="script", key="max_wpm"),
        _check("beat_length", "Beat dài nhất (từ)", longest_beat,
               _v("script", "max_words_per_beat"), kind="max",
               section="script", key="max_words_per_beat"),
        _check("sentence_length", "Câu dài nhất (từ)", longest_sentence,
               _v("script", "max_words_per_sentence"), kind="max",
               section="script", key="max_words_per_sentence"),
        _check("question_ratio", "Câu hỏi / 1000 từ", round(questions, 1),
               _v("script", "max_questions_per_1000"), kind="max",
               section="script", key="max_questions_per_1000"),
        _check("named_entities", "Tên riêng trong kịch bản", _named_entities(text),
               _v("script", "min_named_entities"), kind="min",
               section="script", key="min_named_entities"),
        _check("digits_ratio", "Chữ số / 1000 từ", round(digits, 1),
               _v("script", "max_digits_per_1000"), kind="max",
               section="script", key="max_digits_per_1000"),
    ]

    low = text.lower()
    bad = [p for p in (_v("script", "banned_openers") or []) if p and p in low]
    checks.append({
        "id": "banned_openers", "label": "Câu mở bài rỗng", "ok": not bad,
        "actual": len(bad), "target": "0", "required": _req("script", "banned_openers"),
        "why": _why("script", "banned_openers"),
        "detail": ", ".join(bad[:3]) if bad else "",
    })

    vis = rubric.score_visual(shots)
    st = vis.get("stats") or {}
    n = max(1, int(st.get("shots") or 1))

    def _ratio(field: str) -> float:
        return float(st.get(field) or 0) / n if field in {"diagram", "cutaway", "on_screen"} else float(st.get(field) or 0)

    checks += [
        _check("visual_wide", "Tỉ lệ wide", _ratio("wide_ratio"),
               _v("visual", "max_wide_ratio"), kind="max", section="visual",
               key="max_wide_ratio"),
        _check("visual_close", "Tỉ lệ close/insert", 1 - _ratio("wide_ratio") - 0.4,
               _v("visual", "min_close_ratio"), kind="min", section="visual",
               key="min_close_ratio"),
        _check("visual_static", "Tỉ lệ shot đứng yên", _ratio("static_ratio"),
               _v("visual", "min_static_ratio"), kind="min", section="visual",
               key="min_static_ratio"),
        _check("visual_palettes", "Số palette", int(st.get("palettes") or 0),
               _v("visual", "min_palettes"), kind="min", section="visual",
               key="min_palettes"),
        _check("visual_diagram", "Tỉ lệ shot diagram", _ratio("diagram"),
               _v("visual", "min_diagram_ratio"), kind="min", section="visual",
               key="min_diagram_ratio"),
        _check("visual_cutaway", "Tỉ lệ hình cắt", _ratio("cutaway"),
               _v("visual", "min_cutaway_ratio"), kind="min", section="visual",
               key="min_cutaway_ratio"),
        _check("visual_people", "Tỉ lệ shot có người", _ratio("people_ratio"),
               _v("visual", "min_people_ratio"), kind="min", section="visual",
               key="min_people_ratio"),
        _check("visual_on_screen", "Tỉ lệ số hiện trên khung", _ratio("on_screen"),
               _v("visual", "min_on_screen_ratio"), kind="min", section="visual",
               key="min_on_screen_ratio"),
    ]

    failed_required = [c for c in checks if c["required"] and not c["ok"]]
    score = int(vis.get("score") or 0)
    pass_score = _v("scoring", "pass_score")
    passed = (not failed_required) and score >= pass_score

    fixes = [f"{c['label']}: {c['actual']} (cần {c['target']}) — {c['why']}"
             for c in failed_required][:8]
    if score < pass_score:
        fixes.append(f"Điểm hình {score}/100, cần ≥{pass_score}.")
    return {
        "item_id": item_id,
        "pass": passed,
        "score": score,
        "grade": vis.get("grade"),
        "required_failed": [c["id"] for c in failed_required],
        "checks": checks,
        "fixes": fixes,
        "stats": {"beats": len(beats), "words": words,
                  "duration_sec": round(dur, 1), "wpm": round(wpm, 1)},
    }
