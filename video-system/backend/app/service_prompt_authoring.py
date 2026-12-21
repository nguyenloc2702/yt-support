"""Muse Prompt & Motion Authoring + 2-Judge Cross-Review (Pipeline v2 — Component 2).

Quy trình chính thức hóa từ Shadow Prompt Pilot (thắng 9/10 shot):
  needs_draft / needs_revision
    → Muse nộp (visual_prompt, motion_prompt, callout_spec)
    → 2 Muse khác chấm mù trên 4 trục boolean
    → 2 approve → prompt_status = 'approved' (mở khóa keyframe)
"""
from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any

from . import service_contract as contract
from . import service_overlays as overlays
from . import service_show_bible as show_bible
from .config import resolve_style_profile
from .store import Store, new_id

PROMPT_STATUSES = frozenset({
    "needs_draft", "needs_review", "approved", "needs_revision", "needs_owner",
})
REQUIRED_CHECKS = (
    "matches_narration",
    "matches_reference",
    "real_animation_not_ken_burns",
    "fits_style_and_era",
)
PROMPT_APPROVALS_NEEDED = 2
DEFAULT_PROMPT_LEASE_SEC = 900

# Động từ chuyển động vật lý / chủ thể hợp lệ cho clip animation thật
_MOTION_VERBS = (
    "move", "moves", "moving", "walk", "walks", "walking", "run", "runs", "running",
    "rotate", "rotates", "rotating", "spin", "spins", "spinning",
    "open", "opens", "opening", "close", "closes", "closing",
    "rise", "rises", "rising", "fall", "falls", "falling",
    "flow", "flows", "flowing", "expand", "expands", "expanding",
    "explode", "explodes", "exploding", "detach", "detaches", "detaching",
    "ignite", "ignites", "igniting", "pulse", "pulses", "pulsing",
    "illuminate", "illuminates", "slide", "slides", "sliding",
    "shift", "shifts", "bend", "bends", "crack", "cracks", "glow", "glows",
    "turn", "turns", "extend", "extends", "retract", "retracts",
    "lift", "lifts", "drop", "drops", "accelerate", "accelerates",
    "separate", "separates", "compress", "compresses", "orbit", "orbits",
    "drift", "drifts", "swing", "swings", "tilt", "tilts", "pump", "pumps",
    "spray", "sprays", "flash", "flashes", "glide", "glides", "ripple", "ripples",
    "vibrate", "vibrates", "march", "marches", "reach", "reaches",
    "point", "points", "nod", "nods", "write", "writes", "type", "types",
    "launch", "launches", "dock", "docks", "undock", "undocks",
    "unfold", "unfolds", "fold", "folds", "disassemble", "disassembles",
    "assemble", "assembles", "fly", "flies", "flying", "float", "floats",
    "assemble", "burst", "bursts", "rush", "rushes", "pour", "pours",
    "cutaway", "animate", "animates", "animated",
    # Tiếng Việt (nếu muse viết song ngữ)
    "di chuyển", "xoay", "mở ra", "đóng lại", "trôi", "tách rời", "phóng", "chảy",
    "bật sáng", "rung", "nhấp nháy", "gật", "chỉ tay", "bước", "bay", "lắp ghép",
)

_KEN_BURNS_ONLY_RE = re.compile(
    r"\b(?:only\s+(?:pan|zoom|tilt)|static\s+(?:image|frame|camera\s+pan)|ken\s*burns|no\s+movement|frozen)\b",
    re.IGNORECASE,
)
# Pre-gen lint chuyển động (2026-12-21): motion_prompt toàn động từ đúng ngữ
# pháp nhưng mơ hồ ("almost imperceptibly", "barely moving", "subtle motion")
# hoặc chỉ tả camera vẫn đẻ ra clip tĩnh/Ken Burns. Chặn ngay lúc soạn prompt.
_WEAK_MOTION_RE = re.compile(
    r"(?:almost\s+imperceptibl[ey]|imperceptibl[ey]|barely\s+(?:moving|moves?|changes?|moved)"
    r"|hardly\s+(?:moving|moves?|changes?)|very\s+subtle|subtle\s+(?:motion|movement|drift|change)"
    r"|minimal\s+(?:motion|movement)|almost\s+(?:still|static|frozen))",
    re.IGNORECASE,
)
_CAMERA_WORD_RE = re.compile(
    r"(?:camera\s+(?:drift|pan|push|pull|tilt|orbit|zoom|move|dolly)"
    r"|push[- ]in|pull[- ]out|slow\s+zoom|ken\s*burns|dolly\s+(?:in|out))",
    re.IGNORECASE,
)
# Động từ chủ thể có dịch chuyển/biến đổi thấy được (không phải camera).
_STRONG_SUBJECT_VERBS = (
    "rotate", "rotates", "rotating", "spin", "spins", "spinning", "slide", "slides", "sliding",
    "open", "opens", "opening", "close", "closes", "closing", "unfold", "unfolds", "fold", "folds",
    "rise", "rises", "rising", "fall", "falls", "falling", "drop", "drops", "lift", "lifts",
    "grow", "grows", "growing", "shrink", "shrinks", "expand", "expands", "compress", "compresses",
    "swing", "swings", "turn", "turns", "tilt", "tilts", "bend", "bends", "crack", "cracks",
    "extend", "extends", "retract", "retracts", "reach", "reaches", "walk", "walks", "run", "runs",
    "move", "moves", "moving", "flow", "flows", "pour", "pours", "stream", "streams", "pass", "passes",
    "arrive", "arrives", "ignite", "ignites", "glow", "glows", "brighten", "brightens", "pulse", "pulses",
    "explode", "explodes", "separate", "separates", "assemble", "assembles", "disassemble", "disassembles",
    "lock", "locks", "unlock", "unlocks", "align", "aligns", "track", "tracks", "slew", "slews",
    "fire", "fires", "unroll", "unrolls", "sway", "sways", "orbit", "orbits", "glide", "glides",
    "drift", "drifts", "float", "floats", "fly", "flies", "flying", "launch", "launches",
    "dock", "docks", "undock", "undocks", "pump", "pumps", "spray", "sprays", "flash", "flashes",
    "ripple", "ripples", "vibrate", "vibrates", "march", "marches", "point", "points", "nod", "nods",
    "write", "writes", "type", "types", "burst", "bursts", "rush", "rushes",
)


def detect_weak_motion_phrases(text: Any) -> list[str]:
    """Cụm mô tả chuyển động mơ hồ / chỉ camera → dễ sinh clip tĩnh, Ken Burns."""
    raw = " ".join(str(text or "").split())
    if not raw:
        return []
    issues: list[str] = []
    if _WEAK_MOTION_RE.search(raw):
        issues.append(
            "có cụm từ mơ hồ (almost imperceptibly/barely moving/subtle motion...) — "
            "model sẽ giữ khung tĩnh"
        )
    camera_only = _CAMERA_WORD_RE.findall(raw)
    stripped = _CAMERA_WORD_RE.sub(" ", raw).lower()
    strong_hits = [
        v for v in _STRONG_SUBJECT_VERBS
        if re.search(rf"\b{re.escape(v)}\b", stripped)
    ]
    if camera_only and not strong_hits:
        issues.append("chỉ tả chuyển động camera (drift/push-in/zoom), không có hành động chủ thể")
    if not strong_hits:
        issues.append(
            "thiếu động từ chuyển động chủ thể cụ thể (vd rotates/slides/opens/rises/swings/unfolds...)"
        )
    return issues

# Số liệu đo lường đáng kể cần callout overlay
_SIGNIFICANT_NUMBER_RE = re.compile(
    r"(?:"
    r"[$€£]\s?\d+(?:[.,]\d+)?"
    r"|\d+(?:[.,]\d+)?\s?%"
    r"|\b\d+(?:[.,]\d+)?\s?(?:million|billion|trillion|thousand|tonnes?|tons?|kg|km/h|mph|km|meters?|watts?|mw|gw|kw|volts?|db|bar|psi|years?|months?|days?|hours?|minutes?)\b"
    r"|\b\d{1,3}(?:,\d{3})+\b"
    r")",
    re.IGNORECASE,
)

_TEXT_REQUEST_RE = re.compile(
    r"\b(?:add\s+text|render\s+text|on[- ]screen\s+text|with\s+subtitles?|with\s+watermark|readable\s+label|floating\s+words)\b",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# P0-4 — Photoreal guard (lớp phụ) + P0-8 — neo cụ thể & cue đo lường
# ---------------------------------------------------------------------------
PHOTOREAL_GUARD = True
# "warn" (Phase A) | "block" (Phase B) | "off" — đổi Phase B không cần deploy:
# set env VIDEO_ANCHOR_RULES=block rồi restart.
import os as _os

STRICT_ANCHOR_RULES = _os.environ.get("VIDEO_ANCHOR_RULES", "warn").strip().lower() or "warn"

_PHOTOREAL_RE = re.compile(
    r"\b(?:photorealistic|photoreal|hyper-?realistic|photo-real|raw\s+footage|"
    r"stock\s+footage|nasa\s+photo(?:graph)?s?)\b",
    re.IGNORECASE,
)
_NEGATION_RE = re.compile(r"\b(?:no|not|never|avoid|without|non-?)\b", re.IGNORECASE)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?;])\s+|\n+")
# Số có đơn vị/ký hiệu (giữ % × $) hoặc số trần; lọc nhiễu aspect ratio/fps ở dưới.
_NUM_ANCHOR_RE = re.compile(
    r"[$€£]\s?\d[\d.,]*"
    r"|\b\d[\d.,]*\s?(?:%|×)"
    r"|\b\d[\d.,]*\s?(?:percent|million|billion|trillion|thousand|tonnes?|tons?|"
    r"kg|km/h|mph|km|metres?|meters?|watts?|mw|gw|kw|years?|months?|days?|hours?|"
    r"minutes?|seconds?)\b"
    r"|\b\d[\d.,]*\b",
    re.IGNORECASE,
)
_NOISE_ANCHOR_RE = re.compile(
    r"(?:\b\d{3,4}\s*[x×]\s*\d{3,4}\b|\b\d+\s*:\s*\d+\b|\b\d+\s*fps\b)",
    re.IGNORECASE,
)
_PROPER_ANCHOR_RE = re.compile(r"\b([A-Z][A-Za-z0-9'\-]+(?:\s+[A-Z][A-Za-z0-9'\-]+)*)\b")
_ACTION_ANCHOR_RE = re.compile(
    r"\b(lands?|takes?\s+off|rises?|falls?|opens?|closes?|rotates?|spins?|moves?|"
    r"walks?|turns?|lifts?|drops?|explodes?|assembles?|disassembles?|floats?|"
    r"flies|flying|drifts?|glows?|flashes?|pours?|extends?|folds?|unfolds?|"
    r"cracks?|breaks?|points?|reaches?|signs?|writes?|stamps?|swings?|tilts?|"
    r"slides?|shrinks?|expands?|hovers?|orbits?|docks?|launches?|pulses?)\b",
    re.IGNORECASE,
)
_ANCHOR_STOP = frozenset({
    "the", "a", "an", "this", "that", "these", "those", "in", "on", "at", "but",
    "and", "or", "no", "not", "every", "one", "two", "three", "four", "five",
    "its", "his", "her", "their", "our", "when", "while", "after", "before",
    "if", "from", "for", "with", "as", "by", "to", "of", "up", "out", "so",
    "then", "now", "here", "look", "keep", "show", "add", "use", "style",
    "camera", "shot", "scene", "close", "wide", "medium", "low", "high", "left",
    "right", "top", "bottom", "background", "foreground", "color", "colour",
    "light", "lighting", "material", "texture", "palette", "frame", "image",
    "keyframe", "clip", "narration", "visual", "prompt", "must", "avoid",
    "include", "render", "create", "make", "place", "position", "composition",
    "motion", "animation", "duration", "aspect", "ratio", "cinema", "cinematic",
    "photorealistic", "stylized", "exploded", "works", "clean", "bold",
    "flat", "vector", "editorial", "illustration", "soft", "rich", "warm",
    "cool", "dark", "bright", "shallow", "depth", "field", "feature", "quality",
    "view", "angle", "side", "front", "back", "full", "overall", "static",
    "stylised", "surface", "form", "rounded", "matte", "subtle", "strong",
    "soft", "red", "blue", "green", "gold", "golden", "white", "black", "grey",
    "gray", "glass", "glassy", "translucent", "solid", "transparent", "huge",
    "giant", "small", "tiny", "large", "tall", "short", "round", "circular",
})
_ANCHOR_ADJ = frozenset({
    "red", "blue", "green", "gold", "golden", "white", "black", "grey", "gray",
    "glass", "glassy", "translucent", "solid", "transparent", "huge", "giant",
    "small", "tiny", "large", "tall", "short", "round", "circular", "matte",
    "dark", "bright", "warm", "cool", "soft", "bold", "clean", "stylized",
    "cinematic", "wide", "close", "medium", "low", "high",
})
# Cue so sánh/đo lường trong thoại: số + % / × / times / đơn vị, hoặc từ so sánh.
_COMPARATIVE_CUE_RE = re.compile(
    r"\b(?:twice|double|triple|half|quarter|two\s+times|three\s+times|"
    r"faster|slower|cheaper|more\s+than|less\s+than|larger\s+than|smaller\s+than)\b"
    r"|\b\d+(?:[.,]\d+)?\s?(?:%|percent|×|x\b|times\b)"
    r"|\b\d+(?:[.,]\d+)?\s?(?:million|billion|trillion|thousand)\b",
    re.IGNORECASE,
)
_COMPARISON_VISUAL_WORDS = (
    "baseline", "comparison", "compare", "compared", "side-by-side", "side by side",
    "versus", " vs ", "split", "two panels", "before", "after", "paired",
    "next to", "longer", "shorter", "bigger", "smaller", "twice as", "half as",
)


def photoreal_guard_violation(visual_body: str) -> str | None:
    """Câu trong visual_prompt yêu cầu chất liệu ảnh thật/photoreal (scope theo CÂU).

    Câu chứa `no/not/never/avoid/without/non-` TRƯỚC match thì bỏ qua — vd
    "no distorted hands, photorealistic human anatomy on stick characters" là
    câu phủ định, không bắt oan. Trả câu vi phạm hoặc None.
    """
    for sentence in _SENTENCE_SPLIT_RE.split(str(visual_body or "")):
        for m in _PHOTOREAL_RE.finditer(sentence):
            prefix = sentence[: m.start()]
            if _NEGATION_RE.search(prefix):
                continue
            return sentence.strip()
    return None


def _clean_anchor_text(visual_body: str) -> str:
    """Bỏ nhiễu aspect ratio / resolution / fps trước khi đếm neo."""
    return _NOISE_ANCHOR_RE.sub(" ", str(visual_body or ""))


def extract_concrete_anchors(visual_body: str) -> list[str]:
    """Neo cụ thể trong visual_prompt, xếp theo độ mạnh:

    1. con số kèm đơn vị/%/$/× (giữ nguyên `27%`, `$1.25T`, `2032`)
    2. tên riêng (kể cả đứng đầu câu nếu không phải từ dừng)
    3. hành động vật lý rõ (lands/rotates/opens...)
    4. cụm danh từ sau mạo từ (a red helicopter → helicopter)

    Trả danh sách đã dedupe, ưu tiên neo mạnh trước để seed must_show.
    """
    body = _clean_anchor_text(visual_body)
    strong: list[str] = []
    medium: list[str] = []
    weak: list[str] = []
    seen: set[str] = set()

    def _add(bucket: list[str], raw: str) -> None:
        key = " ".join(str(raw).strip().lower().split())
        if key and key not in seen and len(key) >= 2:
            seen.add(key)
            bucket.append(key)

    for m in _NUM_ANCHOR_RE.finditer(body):
        tok = m.group(0).strip()
        if any(ch.isdigit() for ch in tok):
            _add(strong, tok)

    for sentence in _SENTENCE_SPLIT_RE.split(body):
        sent = sentence.strip()
        if not sent:
            continue
        for m in _PROPER_ANCHOR_RE.finditer(sent):
            phrase = m.group(1).strip()
            if m.start() == 0:
                # Chữ hoa đầu câu vẫn có thể là tên riêng (Microsoft/OpenAI);
                # chỉ bỏ từ dừng/đầu câu thông thường.
                words0 = [w.lower() for w in re.split(r"[\s\-]+", phrase) if w]
                if not words0 or all(w in _ANCHOR_STOP for w in words0):
                    if len(words0) < 2:
                        continue
                    phrase = " ".join(phrase.split()[1:])
                    if len(phrase) < 2:
                        continue
            words = [w.lower() for w in re.split(r"[\s\-]+", phrase) if w]
            if not words or all(w in _ANCHOR_STOP for w in words):
                continue
            if len(words) == 1 and words[0] in _ANCHOR_STOP:
                continue
            _add(medium, phrase)

    for m in _ACTION_ANCHOR_RE.finditer(body):
        _add(weak, m.group(0).strip())

    # Cụm danh từ sau mạo từ: "a red helicopter" → "helicopter"
    for m in re.finditer(r"\b(?:a|an|the|its|his|her|their)\s+([a-z][a-z\-]{3,}(?:\s+[a-z][a-z\-]{3,}){0,2})", body):
        chunk = [w for w in m.group(1).split() if w.lower() not in _ANCHOR_STOP and w.lower() not in _ANCHOR_ADJ]
        if chunk:
            _add(weak, chunk[-1])

    return strong + medium + weak


def missing_visual_cues(narration: str, visual_body: str, must_show_terms: list[str] | None = None) -> list[str]:
    """Cue đo lường trong lời thoại chưa được hình hoá trong visual_prompt/must_show.

    - Cue có số (%, ×, times, million...): số đó phải xuất hiện như một token số
      trong prompt/must_show (so token, không so substring: "2" ≠ "2025").
    - Cue so sánh bằng chữ (twice/faster/half...): hình phải có baseline/cặp so sánh.
    """
    narr = str(narration or "")
    vis = " ".join(str(visual_body or "").lower().split())
    extra = " ".join(str(x).lower() for x in (must_show_terms or []))
    hay = vis + " " + extra
    hay_nums = {x.replace(",", "") for x in re.findall(r"\d+(?:[.,]\d+)?", hay)}
    missing: list[str] = []
    for m in _COMPARATIVE_CUE_RE.finditer(narr):
        cue = m.group(0).strip()
        low = cue.lower()
        m_num = re.search(r"\d+(?:[.,]\d+)?", cue)
        if m_num:
            num = m_num.group(0).replace(",", "")
            if num not in hay_nums:
                missing.append(cue)
            continue
        if not any(w in hay for w in _COMPARISON_VISUAL_WORDS):
            missing.append(cue)
    return missing


# ---------------------------------------------------------------------------
# prompt-no-names — tên riêng trong lệnh gen kéo theo khuôn mặt nhận ra được
# ---------------------------------------------------------------------------
#
# Model ảnh gặp tên người thật ("Elon Musk") thì vẽ một khuôn mặt giống người
# đó thay vì chủ thể cách điệu của style. Tên trong lệnh gen là lỗi người viết,
# không phải lỗi của model. Vai trò ("the engineer", "the pilot") thì hợp lệ.
#
# Chống dương tính giả:
#   - khớp theo word-boundary, không khớp substring ("Ann" ≠ "announcement");
#   - tên chỉ gồm các từ vai trò chung ("The Engineer") bị bỏ qua;
#   - chỉ soi phần SAU style_block — tên nằm trong style block không tính.

# Từ chỉ vai trò/nghề — xuất hiện trong character sheet nhưng KHÔNG phải tên riêng.
_ROLE_WORDS = frozenset({
    "the", "a", "an", "engineer", "pilot", "scientist", "technician",
    "commander", "captain", "doctor", "nurse", "soldier", "guard", "worker",
    "astronaut", "cosmonaut", "narrator", "character", "hero", "villain",
    "woman", "man", "girl", "boy", "child", "mother", "father", "crowd",
    "operator", "mechanic", "officer", "agent", "analyst", "manager", "ceo",
})

_QUOTED_SPEECH_RE = re.compile(
    r'"[^"\n]{2,}"'                      # "straight double quotes"
    r"|“[^”\n]{2,}”"                     # “curly double quotes”
    r"|‘[^’\n]{2,}’"                     # ‘curly single quotes’
    r"|(?:^|[\s(\[])'[^'\n]{3,}'(?=[\s.,!?;:)\]]|$)"  # 'single' có khoảng trắng
    r"|^[-—–]\s+\S"                      # — dòng thoại kiểu kịch bản
)


def character_names(store: Store, item_id: str) -> list[str]:
    """Tên riêng của nhân vật trong job (character sheet, bản mới nhất mỗi tên).

    Đọc `character_sheets.name` — `role` là vai trò, không phải tên. Tên chỉ
    gồm từ vai trò chung bị loại (xem `_ROLE_WORDS`).
    """
    try:
        rows = store.query(
            "SELECT name FROM character_sheets WHERE item_id=? ORDER BY name ASC, version DESC",
            (item_id,),
        )
    except Exception:  # noqa: BLE001 — bảng có thể chưa tồn tại ở DB cũ
        return []
    seen: list[str] = []
    for row in rows:
        name = " ".join(str(row.get("name") or "").split())
        if len(name) < 3 or name in seen:
            continue
        tokens = [t for t in re.findall(r"[a-z0-9']+", name.lower())]
        if tokens and all(t in _ROLE_WORDS for t in tokens):
            continue
        seen.append(name)
    return seen


def _name_pattern(name: str) -> re.Pattern[str]:
    """Regex word-boundary cho tên nhiều từ, cho phép khoảng trắng/gạch nối."""
    words = [w for w in re.split(r"[\s\-]+", name.strip()) if w]
    body = r"[\s\-]+".join(re.escape(w) for w in words)
    return re.compile(rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])", re.IGNORECASE)


def check_prompt_no_names(
    store: Store, item_id: str, visual_prompt: str, style_block: str | None = None
) -> list[dict[str, Any]]:
    """Trả bản ghi lỗi F18 cho mỗi tên nhân vật lọt vào lệnh gen (rỗng = sạch)."""
    from . import service_blind_gate as blind_gate

    text = " ".join(str(visual_prompt or "").split())
    if not text:
        return []
    if style_block:
        block = " ".join(str(style_block).split())
        if block and text.startswith(block):
            text = text[len(block):]
        if block:
            text = text.replace(block, " ")
    records: list[dict[str, Any]] = []
    for name in character_names(store, item_id):
        match = _name_pattern(name).search(text)
        if match:
            records.append(blind_gate.defect(
                "F18", f'tên nhân vật "{match.group(0)}" nằm trong visual_prompt'))
    return records


def narration_has_quoted_speech(narration: str) -> bool:
    return bool(_QUOTED_SPEECH_RE.search(str(narration or "")))


def check_dialogue_fit(shot: dict[str, Any]) -> list[dict[str, Any]]:
    """`quote` phải là lời trích dẫn + voice character_2; `scene` thì ngược lại."""
    from . import service_blind_gate as blind_gate

    shot_type = str(shot.get("shot_type") or "").strip().lower()
    voice = str(shot.get("voice") or "").strip().lower()
    narration = str(shot.get("narration") or "")
    quoted = narration_has_quoted_speech(narration)
    records: list[dict[str, Any]] = []
    if shot_type == "quote":
        if voice != "character_2":
            records.append(blind_gate.defect(
                "F19", f'shot_type=quote nhưng voice={voice or "(trống)"}, phải là character_2'))
        if not quoted:
            records.append(blind_gate.defect(
                "F19", "shot_type=quote nhưng lời thoại không có câu trích dẫn nào"))
    elif shot_type == "scene" and quoted:
        records.append(blind_gate.defect(
            "F19", "shot_type=scene nhưng lời thoại có câu trích dẫn — phải khai là quote"))
    return records


_DDL_REVIEWS = """
CREATE TABLE IF NOT EXISTS shot_prompt_reviews (
  id TEXT PRIMARY KEY,
  item_id TEXT NOT NULL,
  shot_index INTEGER NOT NULL,
  prompt_round INTEGER NOT NULL,
  reviewer TEXT NOT NULL,
  verdict TEXT NOT NULL,
  checks_json TEXT,
  reason TEXT,
  stale INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL
)
"""

_INDEX_REVIEWS = """
CREATE INDEX IF NOT EXISTS idx_shot_prompt_reviews_lookup
  ON shot_prompt_reviews(item_id, shot_index, prompt_round, stale)
"""


class PromptAuthoringError(Exception):
    def __init__(self, status_code: int, message: str, code: str = "prompt_authoring_error") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def _table_columns(store: Store, table: str) -> set[str]:
    rows = store.query(f"PRAGMA table_info({table})")
    return {str(r["name"]) for r in rows}


def _add_column_if_missing(store: Store, table: str, column: str, col_def: str) -> None:
    if column not in _table_columns(store, table):
        store.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")


def ensure(store: Store) -> None:
    _add_column_if_missing(store, "items", "pipeline_version", "INTEGER NOT NULL DEFAULT 1")
    for col, cdef in (
        ("motion_prompt", "TEXT"),
        ("callout_spec_json", "TEXT"),
        ("prompt_status", "TEXT"),
        ("prompt_author", "TEXT"),
        ("prompt_round", "INTEGER NOT NULL DEFAULT 1"),
        ("prompt_revision_count", "INTEGER NOT NULL DEFAULT 0"),
        ("consecutive_gate_fails", "INTEGER NOT NULL DEFAULT 0"),
        ("prompt_claimed_by", "TEXT"),
        ("prompt_claim_lease_until", "REAL"),
    ):
        _add_column_if_missing(store, "shots", col, cdef)
    store.execute(_DDL_REVIEWS)
    store.execute(_INDEX_REVIEWS)


def _has_motion_verb(text: str) -> bool:
    low = f" {text.lower()} "
    for v in _MOTION_VERBS:
        if " " in v:
            if v in low:
                return True
        else:
            if re.search(rf"\b{re.escape(v)}\b", low):
                return True
    return False


def narration_needs_callout(narration: str) -> bool:
    return bool(_SIGNIFICANT_NUMBER_RE.search(narration or ""))


_NUMERAL_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _numerals(text: Any) -> set[str]:
    """Digit numerals in a string, commas stripped ("27,600" -> "27600")."""
    out: set[str] = set()
    for raw in _NUMERAL_RE.findall(str(text or "")):
        tok = raw.replace(",", "").rstrip(".")
        if tok:
            out.add(tok)
    return out


def _covered_numerals(on_screen_text: Any, key_numbers: Any,
                      callout_items: list[dict[str, Any]]) -> set[str]:
    covered = _numerals(on_screen_text)
    for kn in key_numbers or []:
        if isinstance(kn, dict):
            covered |= _numerals(kn.get("value"))
    for it in callout_items or []:
        if isinstance(it, dict):
            covered |= _numerals(it.get("value"))
    return covered


def set_item_pipeline_version(store: Store, item_id: str, pipeline_version: int) -> dict[str, Any]:
    ensure(store)
    if pipeline_version not in (1, 2):
        raise PromptAuthoringError(422, "pipeline_version phải là 1 hoặc 2.", "invalid_pipeline_version")
    row = store.query_one("SELECT id, style_lock_version FROM items WHERE id=?", (item_id,))
    if not row:
        raise PromptAuthoringError(404, f"Không tìm thấy item {item_id}.", "item_not_found")
    now_ts = time.time()
    store.execute(
        "UPDATE items SET pipeline_version=?, updated_at=? WHERE id=?",
        (pipeline_version, now_ts, item_id),
    )
    initialized = 0
    if pipeline_version == 2:
        # `Store.execute` trả `int` (rowcount), KHÔNG phải cursor. Bản cũ viết
        # `cur.rowcount` nên ném `AttributeError: 'int' object has no attribute
        # 'rowcount'` — endpoint 500 với MỌI lần đặt v2. Nghĩa là không job nào
        # vào được luật mới: cổng mù không tự chốt xanh (`_approve_clip` đòi
        # `pipeline_version >= 2`) và prompt authoring không khởi tạo
        # `needs_draft`. Sửa bằng cách dùng thẳng giá trị trả về.
        initialized = store.execute(
            "UPDATE shots SET prompt_status='needs_draft', updated_at=? "
            "WHERE item_id=? AND status != 'superseded' "
            "AND (prompt_status IS NULL OR prompt_status='') "
            "AND COALESCE(board_status, 'empty') != 'green'",
            (now_ts, item_id),
        ) or 0
    return {
        "item_id": item_id,
        "pipeline_version": pipeline_version,
        "initialized_shots": initialized,
    }


def try_prompt_claim(
    store: Store, shot: dict[str, Any], caller: str, lease_sec: int = DEFAULT_PROMPT_LEASE_SEC
) -> float | None:
    ensure(store)
    t_now = time.time()
    lease_until = t_now + max(60, int(lease_sec))
    ok = store.cas_update(
        "UPDATE shots SET prompt_claimed_by=?, prompt_claim_lease_until=? "
        "WHERE id=? AND (prompt_claim_lease_until IS NULL OR prompt_claim_lease_until < ? OR prompt_claimed_by=?)",
        (caller, lease_until, shot["id"], t_now, caller),
    )
    return lease_until if ok else None


def latest_prompt_rejection(store: Store, item_id: str, shot_index: int) -> dict[str, Any] | None:
    ensure(store)
    row = store.query_one(
        "SELECT prompt_round, reason, checks_json, created_at FROM shot_prompt_reviews "
        "WHERE item_id=? AND shot_index=? AND verdict='reject' ORDER BY created_at DESC LIMIT 1",
        (item_id, int(shot_index)),
    )
    if not row:
        return None
    try:
        checks = json.loads(row.get("checks_json") or "{}")
    except (TypeError, ValueError):
        checks = {}
    return {
        "prompt_round": row["prompt_round"],
        "reason": row.get("reason"),
        "checks": checks,
        "created_at": row.get("created_at"),
    }


def _job_duration(store: Store, item_id: str) -> float:
    """Độ dài job (giây): ưu tiên items.target_seconds, fallback audio_end_sec cuối."""
    try:
        row = store.query_one("SELECT target_seconds FROM items WHERE id=?", (item_id,)) or {}
        dur = float(row.get("target_seconds") or 0.0)
    except Exception:  # noqa: BLE001
        dur = 0.0
    if dur > 0:
        return dur
    try:
        last = store.query_one(
            "SELECT MAX(audio_end_sec) AS t FROM shots WHERE item_id=? AND status != 'superseded'",
            (item_id,),
        ) or {}
        return float(last.get("t") or 0.0)
    except Exception:  # noqa: BLE001
        return 0.0


def get_prompt_context(store: Store, item_id: str, shot_index: int) -> dict[str, Any]:
    ensure(store)
    idx = int(shot_index)
    item = store.query_one(
        "SELECT id, title, style_lock_version, pipeline_version FROM items WHERE id=?",
        (item_id,),
    )
    if not item:
        raise PromptAuthoringError(404, f"Không tìm thấy item {item_id}.", "item_not_found")
    shot = store.query_one(
        "SELECT * FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
        (item_id, idx),
    )
    if not shot:
        raise PromptAuthoringError(404, f"Không tìm thấy shot {idx}.", "shot_not_found")

    prev_row = store.query_one(
        "SELECT narration FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
        (item_id, idx - 1),
    )
    next_row = store.query_one(
        "SELECT narration FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
        (item_id, idx + 1),
    )

    from . import service_blind_gate as blind_gate

    profile = resolve_style_profile(item.get("style_lock_version"))
    bible_excerpt = show_bible.excerpt_for_shot(store, item_id, idx)
    refs = contract.references_for_shot(store, item_id, idx)
    last_rej = latest_prompt_rejection(store, item_id, idx)
    gate_fb = blind_gate.latest_failed_feedback(store, item_id, idx)

    callout_spec = None
    if shot.get("callout_spec_json"):
        try:
            callout_spec = json.loads(shot["callout_spec_json"])
        except (TypeError, ValueError):
            callout_spec = None

    try:
        dur_total = _job_duration(store, item_id)
        budget_used = overlays.count_job_callouts(store, item_id)
        budget_max = overlays.max_cards_per_job(dur_total)
    except Exception:  # noqa: BLE001
        budget_used, budget_max = 0, 0

    return {
        "item_id": item_id,
        "shot_index": idx,
        "narration": shot.get("narration") or "",
        "callout_budget": {
            "used": budget_used,
            "budget": budget_max,
            "remaining": max(0, budget_max - budget_used),
        },
        "prev_narration": (prev_row or {}).get("narration"),
        "next_narration": (next_row or {}).get("narration"),
        "style_profile": profile["id"],
        "style_block": profile["style_block"],
        "show_bible_excerpt": bible_excerpt,
        "references": refs,
        "visual_prompt": shot.get("visual_prompt"),
        "motion_prompt": shot.get("motion_prompt"),
        "callout_spec": callout_spec,
        "prompt_status": shot.get("prompt_status"),
        "prompt_author": shot.get("prompt_author"),
        "prompt_round": int(shot.get("prompt_round") or 1),
        "last_prompt_rejection": last_rej,
        "last_gate_feedback": gate_fb,
    }


def release_owner_hold(
    store: Store, item_id: str, shot_index: int, actor: str,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Gỡ một shot khỏi `needs_owner` để muse làm lại.

    Circuit Breaker đẩy shot sang `needs_owner` sau 3 strike, nhưng trước bản này
    **không có đường nào ra**: `submit_prompt_draft` chặn thẳng (409
    `shot_needs_owner`) và `set_item_pipeline_version` chỉ chạm dòng NULL/rỗng.
    Đo trên prod 2026-12-14: pilot ISS kẹt 3/5 shot, owner muốn sửa lệnh gen mà
    chỉ còn cách UPDATE thẳng vào SQLite — không audit, không ai biết ai gỡ.

    Gỡ = mở lại đường, KHÔNG phải hạ chuẩn:
      · `prompt_status` → `needs_draft` (đi lại từ đầu vòng prompt)
      · xoá `held_reason` / `held_detail`
      · đưa bộ đếm strike về 0 — nếu không, một lần fail nữa là kẹt lại ngay,
        và owner vừa can thiệp thì chuỗi "liên tiếp" đã đứt về mặt logic.
    """
    body = body or {}
    idx = int(shot_index)
    shot = store.query_one(
        "SELECT * FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
        (item_id, idx))
    if not shot:
        raise PromptAuthoringError(404, f"Không tìm thấy shot {idx}.", "shot_not_found")
    if (shot.get("prompt_status") or "") != "needs_owner":
        raise PromptAuthoringError(
            409,
            f"Shot {idx} không bị giữ (`prompt_status`="
            f"{(shot.get('prompt_status') or 'trống')!r}). Chỉ gỡ được shot đang "
            "`needs_owner`.",
            "shot_not_held",
        )

    reset_strikes = body.get("reset_strikes", True)
    note = str(body.get("note") or "").strip() or None
    cols = {r["name"] for r in store.query("PRAGMA table_info(shots)")}
    sets = ["prompt_status='needs_draft'", "updated_at=?"]
    params: list[Any] = [time.time()]
    if "held_reason" in cols:
        sets.append("held_reason=NULL")
    if "held_detail" in cols:
        sets.append("held_detail=NULL")
    if reset_strikes:
        if "keyframe_reject_count" in cols:
            sets.append("keyframe_reject_count=0")
        if "consecutive_gate_fails" in cols:
            sets.append("consecutive_gate_fails=0")
    params.append(shot["id"])
    store.execute(
        f"UPDATE shots SET {', '.join(sets)} WHERE id=?", tuple(params))

    try:
        store.execute(
            "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) "
            "VALUES (?,?,?,?,?,?,?)",
            (new_id("evt"), item_id, shot["id"], "shot.owner_hold_released", actor,
             json.dumps({"shot_index": idx,
                         "held_reason": shot.get("held_reason"),
                         "keyframe_reject_count": shot.get("keyframe_reject_count"),
                         "reset_strikes": bool(reset_strikes),
                         "note": note}, ensure_ascii=False),
             time.time()),
        )
    except Exception:  # noqa: BLE001 — gỡ kẹt không được fail vì log
        pass

    after = store.query_one(
        "SELECT index_num,prompt_status,held_reason,keyframe_reject_count "
        "FROM shots WHERE id=?", (shot["id"],))
    return {
        "item_id": item_id,
        "released": True,
        "shot": dict(after) if after else None,
        "reset_strikes": bool(reset_strikes),
        "next": "Shot đã về `needs_draft` — muse sẽ nhận `needs_prompt_draft`.",
    }


def submit_prompt_draft(
    store: Store, item_id: str, shot_index: int, author: str, body: dict[str, Any]
) -> dict[str, Any]:
    ensure(store)
    idx = int(shot_index)
    item = store.query_one("SELECT * FROM items WHERE id=?", (item_id,))
    if not item:
        raise PromptAuthoringError(404, f"Không tìm thấy item {item_id}.", "item_not_found")
    shot = store.query_one(
        "SELECT * FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
        (item_id, idx),
    )
    if not shot:
        raise PromptAuthoringError(404, f"Không tìm thấy shot {idx}.", "shot_not_found")
    if shot.get("prompt_status") == "needs_owner":
        raise PromptAuthoringError(
            409, "Shot đang ở trạng thái `needs_owner` sau Circuit Breaker — cần owner xử lý.", "shot_needs_owner"
        )

    # Loại shot và lời thoại phải khớp nhau TRƯỚC khi nộp lệnh gen. Phát hiện ở
    # bước render thì đã đốt một lượt vẽ + một lượt chấm.
    dialogue_defects = check_dialogue_fit(shot)
    if dialogue_defects:
        raise PromptAuthoringError(
            422,
            "Loại shot không khớp lời thoại: "
            + " | ".join(d["detail"] for d in dialogue_defects)
            + " Sửa `shot_type`/`voice`/lời thoại ở bước viết kịch bản.",
            "dialogue_fit",
        )

    profile = resolve_style_profile(item.get("style_lock_version"))
    style_prefix = " ".join(profile["style_block"].split())
    visual_raw = " ".join(str(body.get("visual_prompt") or "").split())
    if not visual_raw:
        raise PromptAuthoringError(422, "Thiếu `visual_prompt`.", "invalid_visual_prompt")
    if not visual_raw.startswith(style_prefix):
        raise PromptAuthoringError(
            422,
            f"`visual_prompt` PHẢI bắt đầu nguyên văn bằng style_block của job ({profile['id']}).",
            "style_block_missing",
        )
    if _TEXT_REQUEST_RE.search(visual_raw[len(style_prefix):]):
        raise PromptAuthoringError(
            422,
            "`visual_prompt` không được yêu cầu AI vẽ chữ/logo/watermark. Hãy chuyển chữ/số sang `callout_spec`.",
            "text_request_in_visual_prompt",
        )

    # Kiểm tra từ cấm của profile
    tail = visual_raw[len(style_prefix):].lower()
    for term in profile.get("banned_terms") or []:
        t_low = str(term).strip().lower()
        if t_low and re.search(rf"\b{re.escape(t_low)}\b", tail):
            # Ngoại trừ ngữ cảnh phủ định rõ ràng "NOT <term>"
            if f"not {t_low}" not in tail and f"no {t_low}" not in tail:
                raise PromptAuthoringError(
                    422,
                    f"`visual_prompt` chứa từ cấm của style `{profile['id']}`: {term!r}.",
                    "banned_style_term",
                )

    # Tên riêng nhân vật trong lệnh gen ⇒ model vẽ khuôn mặt nhận ra được thay
    # vì chủ thể cách điệu. Vai trò ("the engineer") hợp lệ; "Elon Musk" thì không.
    visual_body = visual_raw[len(style_prefix):].strip()
    if PHOTOREAL_GUARD:
        bad_sentence = photoreal_guard_violation(visual_body)
        if bad_sentence:
            raise PromptAuthoringError(
                422,
                "`visual_prompt` yêu cầu chất liệu ảnh thật/photoreal ("
                + bad_sentence[:120]
                + "). Style của job là 3D stylized — tả chất liệu matte/stylized, "
                  "không viết photoreal/NASA photo/raw footage.",
                "photoreal_requested",
            )

    anchor_warnings: list[str] = []
    cue_warnings: list[str] = []
    anchors_found = extract_concrete_anchors(visual_body)
    anchor_mode = str(STRICT_ANCHOR_RULES or "warn").strip().lower()
    if anchor_mode != "off" and len(anchors_found) < 2:
        msg = (
            f"`visual_prompt` chỉ có {len(anchors_found)} neo cụ thể (cần ≥2: con số kèm đơn vị, "
            "tên riêng, vật thể/hành động cụ thể)."
        )
        if anchor_mode == "block":
            raise PromptAuthoringError(422, msg, "insufficient_anchors")
        anchor_warnings.append(msg)
    if anchor_mode != "off":
        try:
            ref_terms = [str(f.get("item") or "") for f in contract.facts_for_shot(store, item_id, idx)]
        except Exception:  # noqa: BLE001 — facts lỗi không chặn draft
            ref_terms = []
        cues_missing = missing_visual_cues(shot.get("narration") or "", visual_body, ref_terms)
        if cues_missing:
            msg = "Cue đo lường trong thoại chưa được hình hoá: " + ", ".join(cues_missing)
            if anchor_mode == "block":
                raise PromptAuthoringError(422, msg, "missing_visual_cue")
            cue_warnings = cues_missing
    if anchor_warnings or cue_warnings:
        import logging
        logging.getLogger(__name__).warning(
            "prompt draft %s shot %s warnings: anchors=%s cues=%s",
            item_id, idx, anchor_warnings, cue_warnings,
        )

    name_defects = check_prompt_no_names(store, item_id, visual_raw, profile["style_block"])
    if name_defects:
        raise PromptAuthoringError(
            422,
            "`visual_prompt` chứa tên riêng của nhân vật ("
            + ", ".join(d["detail"] for d in name_defects)
            + "). Dùng vai trò (\"the engineer\") thay cho tên — tên thật khiến model "
              "vẽ một khuôn mặt nhận ra được thay vì chủ thể cách điệu.",
            "prompt_names_person",
        )

    motion_raw = " ".join(str(body.get("motion_prompt") or "").split())
    if len(motion_raw) < 25:
        raise PromptAuthoringError(
            422,
            "`motion_prompt` phải tối thiểu 25 ký tự, mô tả rõ chuyển động đầu → giữa → cuối clip.",
            "motion_prompt_too_short",
        )
    if not _has_motion_verb(motion_raw) or (_KEN_BURNS_ONLY_RE.search(motion_raw) and not _has_motion_verb(
        _KEN_BURNS_ONLY_RE.sub("", motion_raw)
    )):
        raise PromptAuthoringError(
            422,
            "`motion_prompt` phải có động từ chuyển động vật lý/chủ thể thật (không chấp nhận chỉ pan/zoom kiểu Ken Burns).",
            "motion_prompt_static_or_ken_burns",
        )
    weak_motion = detect_weak_motion_phrases(motion_raw)
    if weak_motion:
        raise PromptAuthoringError(
            422,
            "`motion_prompt` quá yếu để model tạo chuyển động thật: "
            + "; ".join(weak_motion)
            + ". Viết rõ chủ thể làm gì ở đầu → giữa → cuối (dịch chuyển/biến đổi thấy được), "
            "không chỉ tả camera hay từ mơ hồ.",
            "motion_prompt_weak",
        )

    try:
        validated_callout = overlays.validate_callout_spec(
            body.get("callout_spec"), strict=overlays.STRICT_CALLOUT_RULES
        )
    except overlays.OverlayError as exc:
        raise PromptAuthoringError(exc.status_code, exc.message, exc.code)

    narration = shot.get("narration") or ""
    if narration_needs_callout(narration) and not validated_callout["items"]:
        if not str(body.get("no_callout_reason") or "").strip():
            raise PromptAuthoringError(
                422,
                "Lời thoại shot có số liệu/đơn vị cụ thể — hãy khai `callout_spec` (hoặc giải thích `no_callout_reason`).",
                "callout_spec_required_for_numbers",
            )

    # Mọi con số ĐỌC LÊN phải xuất hiện trên khung: trong `on_screen_text`,
    # `key_numbers[].value`, hoặc `callout_spec.items[].value`. Nếu không, khán
    # giả nghe một con số mà không thấy nó — đúng lỗi "chỉ 2/22 shot có số".
    # `no_callout_reason` là lối thoát có chủ đích cho số không đáng vẽ.
    if not str(body.get("no_callout_reason") or "").strip():
        spoken = _numerals(narration)
        if spoken:
            covered = _covered_numerals(
                shot.get("on_screen_text"), body.get("key_numbers"),
                validated_callout["items"],
            )
            missing = sorted(spoken - covered)
            if missing:
                raise PromptAuthoringError(
                    422,
                    "Số trong lời thoại không xuất hiện trên khung: "
                    + ", ".join(missing)
                    + ". Thêm vào `on_screen_text`, `key_numbers` hoặc `callout_spec`, "
                      "hoặc nêu `no_callout_reason`.",
                    "number_not_on_screen",
                )

    # Kiểm tra hợp đồng với ảnh reference nếu shot có ảnh thật
    refs = contract.references_for_shot(store, item_id, idx)
    facts = contract.facts_for_shot(store, item_id, idx)
    if refs and facts:
        bad = contract.must_show_violations(visual_raw, facts)
        # Chấp nhận nếu nhắc được ít nhất 1 mệnh đề vật thật, chặn khi bỏ sót toàn bộ
        if len(bad) == len(facts):
            raise PromptAuthoringError(
                422,
                f"Shot có ảnh thật nhưng `visual_prompt` không nhắc tới chi tiết hình khối nào từ reference ({bad[0]['item']}).",
                "reference_facts_missing",
            )

    t_now = time.time()
    prev_status = shot.get("prompt_status")
    cur_round = int(shot.get("prompt_round") or 1)
    next_round = cur_round + 1 if prev_status in {"needs_revision", "needs_review"} and shot.get("visual_prompt") else cur_round

    with store.transaction() as conn:
        conn.execute(
            "UPDATE shot_prompt_reviews SET stale=1 WHERE item_id=? AND shot_index=? AND stale=0",
            (item_id, idx),
        )
        conn.execute(
            "UPDATE shots SET visual_prompt=?, motion_prompt=?, callout_spec_json=?, "
            "prompt_status='needs_review', prompt_author=?, prompt_round=?, "
            "prompt_claimed_by=NULL, prompt_claim_lease_until=NULL, updated_at=? "
            "WHERE id=?",
            (
                visual_raw,
                motion_raw,
                json.dumps(validated_callout, ensure_ascii=False),
                author,
                next_round,
                t_now,
                shot["id"],
            ),
        )

    budget_warnings: list[str] = []
    try:
        dur_total = _job_duration(store, item_id)
        if dur_total > 0:
            chk = overlays.check_callout_budget(store, item_id, dur_total)
            if not chk["ok"]:
                budget_warnings.append(
                    f"Job đã dùng {chk['used']}/{chk['budget']} card callout (ngân sách "
                    f"max(4, ceil(duration/20))). Cắt bớt card ở các shot khác."
                )
    except Exception:  # noqa: BLE001
        pass

    if anchor_warnings or cue_warnings or budget_warnings:
        # Phase A telemetry: đếm được qua events (không chỉ log/response).
        try:
            store.execute(
                "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    new_id("evt"), item_id, shot["id"], "prompt.authoring_warnings",
                    author,
                    json.dumps({
                        "shot_index": idx,
                        "anchors_count": len(anchors_found),
                        "anchor_warnings": anchor_warnings,
                        "cue_warnings": cue_warnings,
                        "budget_warnings": budget_warnings,
                    }, ensure_ascii=False),
                    time.time(),
                ),
            )
        except Exception:  # noqa: BLE001 — telemetry không được chặn draft
            pass

    return {
        "ok": True,
        "item_id": item_id,
        "shot_index": idx,
        "prompt_status": "needs_review",
        "prompt_round": next_round,
        "prompt_author": author,
        "callout_count": len(validated_callout["items"]),
        "anchors_count": len(anchors_found),
        "anchor_warnings": anchor_warnings,
        "cue_warnings": cue_warnings,
        "budget_warnings": budget_warnings,
    }


def submit_prompt_review(
    store: Store, item_id: str, shot_index: int, reviewer: str, body: dict[str, Any]
) -> dict[str, Any]:
    ensure(store)
    idx = int(shot_index)
    shot = store.query_one(
        "SELECT * FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
        (item_id, idx),
    )
    if not shot:
        raise PromptAuthoringError(404, f"Không tìm thấy shot {idx}.", "shot_not_found")
    if shot.get("prompt_status") != "needs_review":
        raise PromptAuthoringError(
            409,
            f"Shot {idx} không ở trạng thái `needs_review` (hiện: {shot.get('prompt_status')}).",
            "prompt_not_in_review",
        )
    if (shot.get("prompt_author") or "") == reviewer:
        raise PromptAuthoringError(403, "Không được tự chấm prompt của chính mình.", "self_review_forbidden")

    p_round = int(shot.get("prompt_round") or 1)
    dup = store.query_one(
        "SELECT 1 FROM shot_prompt_reviews "
        "WHERE item_id=? AND shot_index=? AND prompt_round=? AND reviewer=? AND stale=0",
        (item_id, idx, p_round, reviewer),
    )
    if dup:
        raise PromptAuthoringError(409, "Bạn đã chấm prompt vòng này rồi.", "already_reviewed")

    verdict = str(body.get("verdict") or "").strip().lower()
    if verdict not in {"approve", "reject"}:
        raise PromptAuthoringError(422, "verdict phải là `approve` hoặc `reject`.", "invalid_verdict")

    raw_checks = body.get("checks")
    if not isinstance(raw_checks, dict):
        raise PromptAuthoringError(
            422, f"Thiếu `checks` gồm 4 boolean: {list(REQUIRED_CHECKS)}", "missing_checks"
        )
    checks: dict[str, bool] = {}
    for k in REQUIRED_CHECKS:
        if k not in raw_checks or not isinstance(raw_checks[k], bool):
            raise PromptAuthoringError(422, f"Thiếu boolean `checks.{k}`.", "missing_checks")
        checks[k] = raw_checks[k]

    if verdict == "approve" and not all(checks.values()):
        raise PromptAuthoringError(
            422, "Không thể `approve` khi còn tiêu chí trong `checks` là False.", "approve_with_failed_checks"
        )

    reason = str(body.get("reason") or "").strip()
    if verdict == "reject" and len(reason) < 25:
        raise PromptAuthoringError(
            422, "Phiếu `reject` phải kèm `reason` >= 25 ký tự để người viết sửa.", "reason_too_short"
        )

    t_now = time.time()
    rid = "spr_" + uuid.uuid4().hex[:12]
    with store.transaction() as conn:
        conn.execute(
            "INSERT INTO shot_prompt_reviews "
            "(id,item_id,shot_index,prompt_round,reviewer,verdict,checks_json,reason,stale,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,0,?)",
            (rid, item_id, idx, p_round, reviewer, verdict,
             json.dumps(checks, ensure_ascii=False), reason or None, t_now),
        )
        if verdict == "reject":
            conn.execute(
                "UPDATE shot_prompt_reviews SET stale=1 "
                "WHERE item_id=? AND shot_index=? AND prompt_round=? AND verdict='approve' AND stale=0",
                (item_id, idx, p_round),
            )
            conn.execute(
                "UPDATE shots SET prompt_status='needs_revision', prompt_round=?, "
                "prompt_claimed_by=NULL, prompt_claim_lease_until=NULL, updated_at=? WHERE id=?",
                (p_round + 1, t_now, shot["id"]),
            )
            new_status = "needs_revision"
            approvals = 0
        else:
            row_cnt = conn.execute(
                "SELECT COUNT(DISTINCT reviewer) AS c FROM shot_prompt_reviews "
                "WHERE item_id=? AND shot_index=? AND prompt_round=? AND verdict='approve' AND stale=0",
                (item_id, idx, p_round),
            ).fetchone()
            approvals = int(row_cnt[0] if row_cnt else 0)
            if approvals >= PROMPT_APPROVALS_NEEDED:
                conn.execute(
                    "UPDATE shots SET prompt_status='approved', prompt_claimed_by=NULL, "
                    "prompt_claim_lease_until=NULL, updated_at=? WHERE id=?",
                    (t_now, shot["id"]),
                )
                new_status = "approved"
            else:
                new_status = "needs_review"

    return {
        "ok": True,
        "item_id": item_id,
        "shot_index": idx,
        "verdict": verdict,
        "prompt_status": new_status,
        "approvals": approvals,
        "approvals_needed": PROMPT_APPROVALS_NEEDED,
    }


def has_reviewed_round(store: Store, item_id: str, shot_index: int, prompt_round: int, reviewer: str) -> bool:
    ensure(store)
    row = store.query_one(
        "SELECT 1 FROM shot_prompt_reviews "
        "WHERE item_id=? AND shot_index=? AND prompt_round=? AND reviewer=? AND stale=0",
        (item_id, int(shot_index), int(prompt_round), reviewer),
    )
    return row is not None
