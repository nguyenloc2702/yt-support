"""Blind scoring queue — giao chấm mù 95 cho muse, không cho self-judge.

Luồng:
  owner tạo task từ artefact (item_id/seq/kind) + narration + must_show/must_not_show
  → muse gọi `GET /api/v1/muse/blind-gate/next` nhận payload MÙ
  → muse chấm `POST /api/v1/muse/blind-gate/{task_id}/score`
  → server lấy trung bình cộng (làm tròn) của 3 judge, hard-fail = 0.

Muse chỉ thấy: task_id, narration, must_show/must_not_show, on_screen_text,
duration, kind và URL artefact trung tính. Không thấy prompt, filename, model,
người upload, item_id, seq, hay điểm của judge khác.
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any

import yaml

from . import service_contract as contract
from .config import CONFIG_DIR

RUBRIC = "RUBRIC_100@v1"
THUMBNAIL_RUBRIC = "THUMBNAIL_RUBRIC@v1"
PASS_THRESHOLD = 92
THUMBNAIL_PASS = 90
DEFAULT_JUDGES = 3
EXTRA_JUDGES = 0
DISAGREEMENT_LIMIT = 10
MAX_JUDGES = DEFAULT_JUDGES

DIMENSIONS = {
    "fidelity": 30,
    "specificity": 20,
    "continuity": 20,
    "readability": 15,
    "craft": 15,
}

# Thumbnail dùng đúng 5 ô điểm đó nhưng nghĩa khác — xem THUMBNAIL_RUBRIC.md.
# Giữ nguyên cột để không phải migrate bảng điểm; chỉ đổi cách đọc.
# Trần từng ô phải khớp DIMENSIONS (30/20/20/15/15): bản trước ghi 25/25 nên
# một judge chấm đúng nghĩa chỉ đạt tối đa 95, ngưỡng 90 thành 95% thang.
THUMBNAIL_MEANING = {
    "fidelity": "tiêu điểm rõ + vật thể đúng thật (30)",
    "specificity": "curiosity/conflict — có lý do bấm vào (20)",
    "continuity": "chữ đọc được ở cỡ 320px (20)",
    "readability": "tương phản chủ thể/nền (15)",
    "craft": "brand mark + không lỗi mỹ thuật (15)",
}

# ---------------------------------------------------------------------------
# Task 1 — từ vựng lỗi F1–F19 (ĐÓNG, không đoán thêm mã khi chưa có trong bảng)
# ---------------------------------------------------------------------------
#
# Vì sao có bảng này: audit `itm_2cae6528d496` cho thấy mỗi lần một clip hỏng,
# người chấm lại mô tả lỗi bằng một câu văn khác nhau ("Ken Burns", "chỉ pan",
# "ảnh tĩnh lia máy", "không có chuyển động chủ thể"). Bốn câu, cùng một lỗi —
# không đếm được, không so được giữa các job, không biết lỗi nào đang nhiều.
# Mã cố định + `detail` tự do: đếm bằng mã, đọc hiểu bằng detail.
#
# `severity`:
#   hard_fail — artefact KHÔNG dùng được, không phải chuyện trừ điểm.
#   soft      — lỗi thật nhưng là phán đoán mỹ thuật; báo, không chặn.
# `fix_by` — ai/khâu nào phải sửa: writer (kịch bản/lệnh gen), keyframe, clip.
# `hint`   — một câu chỉ đúng chỗ sai, để `fix_instruction` không phải viết lại
#            từ đầu mỗi lượt.
#
# Đây là bảng của cổng; `service_board.DEFECT_TABLE` là bảng điểm của board
# (trọng số + fail_level). Hai bảng sẽ được hợp nhất ở merge — KHÔNG sửa bảng
# bên kia từ file này.
DEFECT_CODES: dict[str, dict] = {
    "F1": {
        "name": "TEXT_IN_FRAME",
        "severity": "hard_fail",
        "fix_by": "keyframe",
        "hint": "Khung hình phải sạch chữ: không chữ, không số, không nhãn, không "
                "biển hiệu. Chữ do overlay vẽ sau — vẽ vào ảnh là bỏ cảnh.",
    },
    "F2": {
        "name": "BRAND_VISIBLE",
        "severity": "hard_fail",
        "fix_by": "keyframe",
        "hint": "Logo/nhãn hiệu của bên thứ ba lọt vào khung. Logo của CHÍNH chủ "
                "thể (NASA trên tên lửa, biển hiệu công ty được kể) là chi tiết "
                "thật, phải giữ — chỉ bỏ nhãn hiệu không thuộc chủ thể.",
    },
    "F3": {
        "name": "STATIC_PAN_ONLY",
        "severity": "hard_fail",
        "fix_by": "clip",
        "hint": "Chỉ lia máy/zoom trên ảnh tĩnh (Ken Burns), không có chuyển động "
                "chủ thể thật giữa đầu–giữa–cuối. Prompt ghi 'Camera: static' là "
                "nguyên nhân, không phải lý do hợp lệ.",
    },
    "F4": {
        "name": "SUBJECT_MORPH",
        "severity": "hard_fail",
        "fix_by": "clip",
        "hint": "Chủ thể trôi/biến dạng giữa các khung (hình khối, số bộ phận, "
                "tỉ lệ đổi) — clip phải giữ đúng chủ thể của keyframe.",
    },
    "F5": {
        "name": "NO_SUBTITLE_SAFE_ZONE",
        "severity": "hard_fail",
        "fix_by": "keyframe",
        "hint": "Bố cục chừa 20% đáy làm vùng an toàn cho phụ đề; chủ thể/chi "
                "tiết quan trọng không được nằm trong dải đó.",
    },
    "F6": {
        "name": "NUMBER_NOT_ON_SCREEN",
        "severity": "hard_fail",
        "fix_by": "writer",
        "hint": "Số đọc lên trong lời thoại không xuất hiện trên khung. Thêm vào "
                "`on_screen_text`/`key_numbers`/`callout_spec` (overlay vẽ), không "
                "bắt model vẽ số vào ảnh.",
    },
    "F7": {
        "name": "NARRATION_MISMATCH",
        "severity": "hard_fail",
        "fix_by": "writer",
        "hint": "Shot không diễn tả điều lời thoại nói. Sửa lệnh gen hoặc tách "
                "shot — không chấm điểm cao cho một cảnh khác nghĩa.",
    },
    "F8": {
        "name": "DUPLICATE_VISUAL",
        "severity": "soft",
        "fix_by": "writer",
        "hint": "Hình trùng với shot liền kề (cùng bố cục, cùng chủ thể, cùng "
                "góc). Đổi hướng nhìn hoặc gộp hai shot.",
    },
    "F9": {
        "name": "CHARACTER_DRIFT",
        "severity": "hard_fail",
        "fix_by": "keyframe",
        "hint": "Nhân vật lệch so với character sheet (mặt, tóc, trang phục, tỉ "
                "lệ). Vẽ lại theo sheet đã duyệt, không 'gần giống'.",
    },
    "F10": {
        "name": "GEOMETRY_WRONG",
        "severity": "hard_fail",
        "fix_by": "keyframe",
        "hint": "Sai tỉ lệ khung/độ phân giải so với render spec (16:9, đúng "
                "width×height). Ảnh dọc hoặc vuông không ráp được.",
    },
    "F11": {
        "name": "CLIP_TOO_SHORT",
        "severity": "hard_fail",
        "fix_by": "clip",
        "hint": "Clip ngắn hơn cửa sổ audio của shot — phần thiếu sẽ bị đệm bằng "
                "khung đứng yên. Xuất clip dài hơn cửa sổ rồi cắt.",
    },
    "F12": {
        "name": "PROVIDER_WATERMARK",
        "severity": "hard_fail",
        "fix_by": "clip",
        "hint": "Watermark của nhà cung cấp ảnh/clip (kho stock, công cụ AI, chữ "
                "ký ©) cháy sẵn trong asset. Watermark @StickSto của kênh mình "
                "KHÔNG phải lỗi — assembler đóng nó vào bản cuối.",
    },
    "F13": {
        "name": "GATE_MISSING",
        "severity": "hard_fail",
        "fix_by": "clip",
        "hint": "Shot/clip chưa có task chấm mù nào (hoặc có nhiều hơn một task "
                "còn hiệu lực). Không có phán quyết thì không được ráp.",
    },
    "F14": {
        "name": "GATE_FAILED",
        "severity": "hard_fail",
        "fix_by": "clip",
        "hint": "Task chấm mù đã kết luận fail, hoặc điểm dưới ngưỡng cấu hình. "
                "Chỉ owner được hạ cấp bằng `downgrade_approved` có ghi lý do.",
    },
    "F15": {
        "name": "GATE_ORPHAN",
        "severity": "soft",
        "fix_by": "clip",
        "hint": "Task chấm mù trỏ vào shot/artefact không còn tồn tại. Không chặn "
                "ráp nhưng phải hiện trong báo cáo để không tích tụ âm thầm.",
    },
    "F16": {
        "name": "BEAT_UNCOVERED",
        "severity": "hard_fail",
        "fix_by": "writer",
        "hint": "Beat trong kịch bản không có shot nào phủ — lời thoại nói một "
                "điều mà video không bao giờ chiếu.",
    },
    "F17": {
        "name": "BEAT_UNKNOWN",
        "severity": "hard_fail",
        "fix_by": "writer",
        "hint": "Shot khai `beat_id` không tồn tại trong kịch bản. Beat bịa nghĩa "
                "là shot không thuộc câu chuyện nào.",
    },
    "F18": {
        "name": "PROMPT_NAME_LEAK",
        "severity": "hard_fail",
        "fix_by": "writer",
        "hint": "`visual_prompt` chứa tên riêng của nhân vật thật. Model sẽ vẽ "
                "một khuôn mặt nhận ra được thay vì chủ thể cách điệu — dùng vai "
                "trò ('the engineer'), không dùng tên.",
    },
    "F19": {
        "name": "DIALOGUE_FIT",
        "severity": "hard_fail",
        "fix_by": "writer",
        "hint": "Shot `quote` phải có `voice='character_2'` và lời thoại là câu "
                "trích dẫn; shot `scene` không được mang câu trích dẫn. Sai loại "
                "shot là lỗi người viết, không phải lỗi lúc render.",
    },
}

DEFECT_CODE_ORDER: tuple[str, ...] = tuple(DEFECT_CODES)

# Watermark của kênh mình — do `service_assembler` đóng vào bản cuối, KHÔNG nằm
# trong asset nguồn. Bất kỳ báo cáo nào chỉ nhắc tới nó đều không phải lỗi.
CHANNEL_WATERMARK = "@StickSto"

# Dấu hiệu watermark của BÊN BÁN ảnh/clip. Chỉ những thứ này (hoặc chữ
# "watermark" nói chung khi không có handle của kênh mình) mới là F12.
_THIRD_PARTY_WM = (
    "shutterstock", "getty", "istock", "alamy", "adobe stock", "dreamstime",
    "depositphotos", "pond5", "envato", "vecteezy", "123rf", "©", "(c)",
)


class UnknownDefectCode(ValueError):
    """Mã lỗi không nằm trong `DEFECT_CODES` — gõ sai thì phải nổ, không lọt."""


def defect(code: str, detail: str = "") -> dict[str, Any]:
    """Bản ghi lỗi chuẩn hoá. Mã ngoài bảng ⇒ raise (tập mã đóng)."""
    key = str(code or "").strip().upper()
    if key not in DEFECT_CODES:
        raise UnknownDefectCode(f"unknown defect code: {code!r}")
    meta = DEFECT_CODES[key]
    return {
        "code": key,
        "name": meta["name"],
        "severity": meta["severity"],
        "fix_by": meta["fix_by"],
        "hint": meta["hint"],
        "detail": " ".join(str(detail or "").split()),
    }


def is_hard_fail(record: Any) -> bool:
    """Một bản ghi (hoặc mã) có phải hard fail không. Mã lạ ⇒ raise."""
    code = record.get("code") if isinstance(record, dict) else record
    key = str(code or "").strip().upper()
    if key not in DEFECT_CODES:
        raise UnknownDefectCode(f"unknown defect code: {code!r}")
    return DEFECT_CODES[key]["severity"] == "hard_fail"


def hard_fails(records: list[Any]) -> list[str]:
    """Mã của các bản ghi hard-fail, giữ thứ tự, bỏ trùng."""
    out: list[str] = []
    for rec in records or []:
        if not is_hard_fail(rec):
            continue
        code = str(rec.get("code") if isinstance(rec, dict) else rec).upper()
        if code not in out:
            out.append(code)
    return out


def watermark_defect(text: str) -> dict[str, Any] | None:
    """Phân loại một câu mô tả watermark thành F12 hoặc None.

    `@StickSto` KHÔNG BAO GIỜ là lỗi: nó được assembler đóng vào bản cuối
    (`service_assembler.py`, khối watermark). Đã có lần nó bị báo nhầm là
    blocker và tốn một lượt sửa vô ích — hàm này là chốt chặn cho lỗi đó.
    """
    raw = " ".join(str(text or "").split())
    if not raw:
        return None
    low = raw.lower()
    if CHANNEL_WATERMARK.lower() in low and not any(k in low for k in _THIRD_PARTY_WM):
        return None
    if not any(k in low for k in ("watermark",) + _THIRD_PARTY_WM):
        return None
    return defect("F12", raw)


# ---------------------------------------------------------------------------
# Ngưỡng & số lần — đọc từ config, không hardcode trong đường ráp
# ---------------------------------------------------------------------------

_QG_CACHE: dict[str, Any] | None = None


def _quality_gate_config() -> dict[str, Any]:
    """`config/quality_gate_v2.yaml` (nguồn số của cổng). Thiếu file ⇒ {}."""
    global _QG_CACHE
    if _QG_CACHE is not None:
        return _QG_CACHE
    data: dict[str, Any] = {}
    try:
        path = Path(CONFIG_DIR) / "quality_gate_v2.yaml"
        if path.exists():
            loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            if isinstance(loaded, dict):
                data = loaded
    except Exception:  # noqa: BLE001 — config hỏng không được làm sập cổng
        data = {}
    _QG_CACHE = data
    return data


def pass_threshold() -> int:
    """Ngưỡng điểm của cổng. Env > config > hằng số lịch sử."""
    env = os.environ.get("VIDEO_GATE_PASS_THRESHOLD")
    if env not in (None, ""):
        try:
            return int(env)
        except ValueError:
            pass
    cfg = _quality_gate_config().get("pass_threshold")
    try:
        return int(cfg)
    except (TypeError, ValueError):
        return PASS_THRESHOLD


def three_strike_limit() -> int:
    """Số lần bị trả LIÊN TIẾP thì giữ shot lại cho owner (mặc định 3).

    Env `VIDEO_GATE_STRIKE_LIMIT` > `quality_gate_v2.yaml:strikes.limit` > 3.
    """
    env = os.environ.get("VIDEO_GATE_STRIKE_LIMIT")
    if env not in (None, ""):
        try:
            return max(1, int(env))
        except ValueError:
            pass
    cfg = _quality_gate_config().get("strikes")
    if isinstance(cfg, dict):
        try:
            return max(1, int(cfg.get("limit")))
        except (TypeError, ValueError):
            pass
    return 3


def strike_counter_column(kind: str) -> str:
    """Cột đếm số lần artefact bị trả — dùng cột ĐÃ CÓ, không thêm cột.

    keyframe → `keyframe_reject_count` (luỹ kế, service_keyframe cũng tăng).
    clip     → `consecutive_gate_fails` (liên tiếp; PASS đặt lại 0). Đây là bộ
               đếm clip duy nhất đang tồn tại; `clip_reject_count` không có
               trong schema và người sửa sau KHÔNG được thêm cột ở đây.
    """
    return "keyframe_reject_count" if kind == "keyframe" else "consecutive_gate_fails"


# ---------------------------------------------------------------------------
# Task 6 — thang chi phí L1–L7 (phân loại, CHƯA nối vào pipeline)
# ---------------------------------------------------------------------------
COST_LADDER: dict[int, dict[str, str]] = {
    1: {"path": "still image + motion prompt",
        "note": "một ảnh tĩnh + chuyển động máy/overlay; rẻ nhất"},
    2: {"path": "still image + 2-layer parallax",
        "note": "ảnh tĩnh tách 2 lớp (tiền cảnh/nền) trượt nhẹ"},
    3: {"path": "still image + multi-layer 2.5D parallax",
        "note": "tách 3+ lớp theo chiều sâu, có parallax thật"},
    4: {"path": "generated clip",
        "note": "image-to-video cho chuyển động vật thể đơn giản"},
    5: {"path": "generated clip + character lock",
        "note": "clip có nhân vật, khoá danh tính theo character sheet"},
    6: {"path": "generated clip + physics/VFX",
        "note": "cơ chế vật lý (nổ, cháy, phóng, va chạm), nhiều phần tử"},
    7: {"path": "full bespoke render",
        "note": "nhiều nhân vật tương tác / đám đông / hành động phức tạp"},
}

_LADDER_DATA_RE = re.compile(
    r"\b(chart|graph|bar chart|line chart|pie|percentage|percent|table|diagram|"
    r"infographic|timeline|map|blueprint|schematic|document|letter|contract|"
    r"headline|newspaper|poster|logo|numbers?|figures?|statistics?|data)\b",
    re.IGNORECASE,
)
_LADDER_MECHANISM_RE = re.compile(
    r"\b(explode|explodes|exploding|ignite|ignites|ignition|blast|detonate|"
    r"launch|launches|liftoff|lift off|collide|collides|crash|shatter|shatters|"
    r"melt|melts|burn|burns|fire|smoke|explosion|turbine|engine|thruster|"
    r"compress|pressure|shockwave|debris|avalanche|erupt|erupts)\b",
    re.IGNORECASE,
)
_LADDER_CROWD_RE = re.compile(
    r"\b(crowd|crowds|thousands|hundreds of people|audience|protest|battle|"
    r"army|soldiers|team of|crew of|dozens of|interact|interacts|handshake|"
    r"fight|fights|chase|chases)\b",
    re.IGNORECASE,
)
_LADDER_PERSON_RE = re.compile(
    r"\b(man|men|woman|women|person|people|human|astronaut|cosmonaut|engineer|"
    r"pilot|scientist|technician|commander|captain|worker|child|girl|boy|"
    r"character|face|hands?|crew|team)\b",
    re.IGNORECASE,
)
_LADDER_ACTION_RE = re.compile(
    r"\b(walk|walks|walking|run|runs|running|turn|turns|reach|reaches|point|"
    r"points|write|writes|type|types|open|opens|close|closes|lift|lifts|carry|"
    r"carries|climb|climbs|jump|jumps|drives|driving|speaks|speaking|talks|"
    r"works|working|builds|building|assembles|inspects|studies|"
    r"drift|drifts|drifting|glide|glides|float|floats|orbit|orbits|"
    r"rotate|rotates|rotating|spin|spins|spinning|rise|rises|rising|"
    r"fall|falls|falling|flow|flows|expand|expands|contract|contracts|"
    r"pulse|pulses|slide|slides|swing|swings|tilt|tilts|accelerate|accelerates)\b",
    re.IGNORECASE,
)
_LADDER_DEPTH_RE = re.compile(
    r"\b(foreground|background|depth|layers?|parallax|horizon|skyline|valley|"
    r"corridor|hall|street|landscape|cityscape|interior|exterior|wide shot)\b",
    re.IGNORECASE,
)


def classify_cost_ladder(shot: dict[str, Any]) -> dict[str, Any]:
    """Đường sản xuất RẺ NHẤT còn thoả lời thoại — không phải đường đẹp nhất.

    Ví dụ: "a bar chart rising" là L1 (một ảnh + overlay/motion prompt), không
    được đốt ngân sách video-generation. Chỉ phân loại; nơi áp dụng do owner
    quyết định (hàm này không được gọi từ pipeline).
    """
    card: dict[str, Any] = {}
    raw_card = shot.get("shot_card_json")
    if isinstance(raw_card, dict):
        card = raw_card
    elif isinstance(raw_card, str) and raw_card.strip():
        try:
            parsed = json.loads(raw_card)
            if isinstance(parsed, dict):
                card = parsed
        except (TypeError, ValueError):
            card = {}

    parts = [
        str(shot.get("narration") or ""),
        str(shot.get("shot_type") or ""),
        str(shot.get("beat_type") or ""),
        str(card.get("subject") or ""),
        str(card.get("action") or ""),
        str(card.get("mechanism") or ""),
        str(card.get("setting") or ""),
        " ".join(str(x) for x in (card.get("elements") or []) if x),
    ]
    text = " ".join(p for p in parts if p)
    shot_type = str(shot.get("shot_type") or "").strip().lower()

    def out(level: int, reason: str) -> dict[str, Any]:
        return {
            "level": level,
            "path": COST_LADDER[level]["path"],
            "reason": reason,
        }

    if _LADDER_CROWD_RE.search(text):
        return out(7, "nhiều người/đám đông tương tác — cần render riêng")
    if _LADDER_MECHANISM_RE.search(text):
        return out(6, "cơ chế vật lý/VFX (nổ, cháy, va chạm) — clip + VFX")
    if shot_type == "quote":
        return out(5, "câu trích dẫn của nhân vật — clip khoá danh tính")
    if _LADDER_PERSON_RE.search(text) and _LADDER_ACTION_RE.search(text):
        return out(5, "nhân vật hành động — clip khoá danh tính theo sheet")
    if _LADDER_DATA_RE.search(text):
        return out(1, "dữ liệu/đồ thị/chữ đọc được bằng ảnh tĩnh + overlay")
    if _LADDER_ACTION_RE.search(text):
        return out(4, "chuyển động vật thể đơn giản — clip image-to-video")
    if _LADDER_DEPTH_RE.search(text):
        return out(3, "bối cảnh có chiều sâu, không có hành động — parallax nhiều lớp")
    return out(2, "cảnh tĩnh thật — ảnh + parallax 2 lớp")


# ---------------------------------------------------------------------------
# Beat coverage — hợp đồng `shot_card_json.beat_id`
# ---------------------------------------------------------------------------
#
# Hợp đồng (chốt với agent sinh script):
#   - `scripts.scenes_json` của job là object `{"beats": [{"beat_id": "b1", ...}]}`
#     hoặc list các object có `beat_id` (chấp nhận cả khoá `id`).
#   - `shots.shot_card_json` là object có `beat_id` (chuỗi).
#   - NULL/không parse được = KHÔNG BIẾT. Không biết thì không được kết luận,
#     vì job cũ (7810 shot) chưa từng có cột này.

def script_beat_ids(store, item_id: str) -> set[str] | None:
    """Tập beat_id khai trong kịch bản. None = kịch bản không khai ⇒ bỏ qua."""
    try:
        row = store.query_one(
            "SELECT scenes_json FROM scripts WHERE item_id=? ORDER BY version DESC LIMIT 1",
            (item_id,),
        )
    except Exception:  # noqa: BLE001 — bảng scripts có thể chưa có ở DB cũ
        return None
    if not row:
        return None
    try:
        data = json.loads(row.get("scenes_json") or "null")
    except (TypeError, ValueError):
        return None
    beats: Any = None
    if isinstance(data, dict):
        beats = data.get("beats") or data.get("scenes") or data.get("script_beats")
    elif isinstance(data, list):
        # Cột này từng là LIST SHOT trần. Đọc list đó làm sổ beat thì mỗi shot
        # tự khai beat của chính nó, nên "mọi beat đều có shot" đúng theo định
        # nghĩa và cổng báo xanh mà không kiểm gì — nói dối còn tệ hơn im lặng.
        # Shot có `narration`; beat thì không. Gặp list shot ⇒ KHÔNG BIẾT.
        if any(isinstance(it, dict) and "narration" in it for it in data):
            return None
        beats = data
    if not isinstance(beats, list):
        return None
    ids: set[str] = set()
    for beat in beats:
        if not isinstance(beat, dict):
            continue
        raw = beat.get("beat_id") or beat.get("id")
        if raw is not None and str(raw).strip():
            ids.add(str(raw).strip())
    return ids or None


def shot_beat_id(shot_card_json: Any) -> str | None:
    """`beat_id` khai trong shot card. None = không khai/không đọc được."""
    data: Any = shot_card_json
    if isinstance(data, str):
        if not data.strip():
            return None
        try:
            data = json.loads(data)
        except (TypeError, ValueError):
            return None
    if not isinstance(data, dict):
        return None
    raw = data.get("beat_id")
    return str(raw).strip() if raw is not None and str(raw).strip() else None


def beat_coverage(store, item_id: str) -> dict[str, Any]:
    """Đối chiếu beat kịch bản ↔ beat shot khai.

    Trạng thái:
      not_declared  — kịch bản không có beat_id ⇒ không kiểm (job cũ).
      unverifiable  — có shot chưa khai beat (NULL) ⇒ không kết luận được.
      ok            — mọi beat có ít nhất một shot, không shot nào bịa beat.
      uncovered     — beat không shot nào phủ (F16).
      unknown_beat  — shot khai beat không có trong kịch bản (F17).
    """
    declared = script_beat_ids(store, item_id)
    if not declared:
        return {"status": "not_declared", "declared": [], "claimed": [],
                "uncovered": [], "unknown": [], "unclaimed_shots": []}

    shots = store.query(
        "SELECT index_num, shot_card_json FROM shots "
        "WHERE item_id=? AND status != 'superseded' ORDER BY index_num",
        (item_id,),
    )
    claimed: dict[str, list[int]] = {}
    unclaimed: list[int] = []
    unknown: list[dict[str, Any]] = []
    for row in shots:
        idx = int(row["index_num"])
        bid = shot_beat_id(row.get("shot_card_json"))
        if bid is None:
            unclaimed.append(idx)
            continue
        claimed.setdefault(bid, []).append(idx)
        if bid not in declared:
            unknown.append({"shot_index": idx, "beat_id": bid})

    uncovered = sorted(declared - set(claimed))
    # Thứ tự ưu tiên: beat bịa (chắc chắn sai) > không kết luận được (NULL) >
    # beat không shot nào phủ (chỉ khi MỌI shot đều khai beat).
    if unknown:
        status = "unknown_beat"
    elif uncovered and unclaimed:
        status = "unverifiable"
    elif uncovered:
        status = "uncovered"
    elif unclaimed:
        status = "unverifiable"
    else:
        status = "ok"
    return {
        "status": status,
        "declared": sorted(declared),
        "claimed": [{"beat_id": b, "shot_indexes": sorted(v)} for b, v in sorted(claimed.items())],
        "uncovered": uncovered,
        "unknown": unknown,
        "unclaimed_shots": unclaimed,
    }


def orphan_gate_tasks(store, item_id: str) -> list[dict[str, Any]]:
    """Task chấm mù trỏ vào shot/artefact không còn tồn tại.

    Audit: 23 task mồ côi tích tụ âm thầm. Không chặn ráp (F15 soft) nhưng phải
    hiện ra trong báo cáo — nếu không chúng lại tích tụ tiếp.
    """
    shot_rows = store.query("SELECT index_num FROM shots WHERE item_id=?", (item_id,))
    live_indexes = {int(r["index_num"]) for r in shot_rows}
    clip_rows = store.query(
        "SELECT seq_num, covered_shot_indexes FROM todo_videos WHERE item_id=?", (item_id,)
    )
    video_by_seq: dict[int, list[int]] = {}
    for v in clip_rows:
        try:
            cov = [int(x) for x in json.loads(v.get("covered_shot_indexes") or "[]")]
        except (TypeError, ValueError):
            cov = []
        video_by_seq[int(v["seq_num"])] = cov or [int(v["seq_num"])]

    tasks = store.query(
        "SELECT task_id, artifact_kind, artifact_seq FROM blind_gate_tasks "
        "WHERE item_id=? AND status != 'void'", (item_id,),
    )
    orphans: list[dict[str, Any]] = []
    for t in tasks:
        kind = t.get("artifact_kind")
        seq = int(t.get("artifact_seq") or 0)
        if kind == "clip":
            indexes = video_by_seq.get(seq)
            if indexes is None:
                orphans.append({"task_id": t["task_id"], "artifact_kind": kind,
                                "artifact_seq": seq, "reason": "clip_missing"})
                continue
        elif kind == "keyframe":
            img = store.query_one(
                "SELECT shot_index FROM todo_images WHERE item_id=? AND kind='keyframe' AND seq_num=?",
                (item_id, seq),
            )
            if not img:
                orphans.append({"task_id": t["task_id"], "artifact_kind": kind,
                                "artifact_seq": seq, "reason": "keyframe_missing"})
                continue
            indexes = [int(img.get("shot_index") or seq)]
        else:
            continue
        if not any(i in live_indexes for i in indexes):
            orphans.append({"task_id": t["task_id"], "artifact_kind": kind,
                            "artifact_seq": seq, "reason": "shot_missing",
                            "shot_indexes": indexes})
    return orphans


_DDL = """
CREATE TABLE IF NOT EXISTS blind_gate_tasks (
  task_id TEXT PRIMARY KEY,
  item_id TEXT NOT NULL,
  artifact_kind TEXT NOT NULL,
  artifact_seq INTEGER NOT NULL,
  generator TEXT,
  narration TEXT NOT NULL,
  must_show_json TEXT NOT NULL,
  must_not_show_json TEXT NOT NULL,
  on_screen_text TEXT,
  duration_sec REAL,
  rubric TEXT NOT NULL,
  need_judges INTEGER NOT NULL,
  status TEXT NOT NULL,
  final_score INTEGER,
  final_verdict TEXT,
  created_by TEXT,
  created_at REAL NOT NULL,
  reference_ids_json TEXT,
  threshold INTEGER,
  anchor_seq INTEGER
)
"""

# Câu luật gửi kèm mọi task CÓ ảnh thật. Judge phải đối chiếu trước khi cho điểm.
REALITY_CLAUSE = (
    "Ảnh thật của vật thể này nằm trong `reference_urls` (mở hết trước khi chấm). "
    "Nhiệm vụ: đối chiếu hình khối thật với artefact. "
    "Sai silhouette, sai tỉ lệ, thêm/bớt bộ phận không có trong ảnh thật "
    "→ hard_fail, fidelity 0, tổng 0. "
    "Vẽ một vật CÓ THẬT mà không giống vật thật là lỗi nặng nhất, nặng hơn cả xấu."
)
ANIMATION_CLAUSE = (
    "BẮT BUỘC ANIMATION THẬT (CẤM KEN BURNS): Clip phải có chuyển động chủ thể, "
    "cơ chế hoặc vật lý thực sự giữa đầu–giữa–cuối (nhân vật cử động, vật thể xoay/trôi/tách lớp, "
    "khói/lửa/sóng/ánh sáng động, parallax 3D thật). Nếu clip chỉ là ảnh tĩnh lia máy/zoom "
    "(Ken Burns) hoặc chủ thể đứng yên hoàn toàn → hard_fail = true, craft = 0, tổng 0. "
    "Evidence bắt buộc nêu rõ chủ thể đã dịch chuyển/biến đổi gì từ đầu tới cuối clip."
)
# Watermark lạ là lỗi TUYỆT ĐỐI: asset có watermark cháy sẵn thì không dùng được,
# không phải chuyện trừ điểm.
#
# LƯU Ý cho người sửa sau: watermark "@StickSto" trên bản cuối là CỐ Ý — nó do
# `service_assembler` đóng vào lúc ráp (moving anti-theft watermark, xem
# RENDER_SPEC.watermark). Nó KHÔNG nằm trong clip nguồn. Luật dưới đây chỉ để bắt
# watermark do nhà cung cấp sinh ảnh/clip đóng vào asset, không phải để bắt
# watermark của kênh mình.
#
# Cấm "logo" nói chung là SAI: video về NASA thì tên lửa có logo NASA, video về
# WeWork thì mặt tiền có biển hiệu — đó là chi tiết thật của chủ thể, cấm là bỏ
# mất tư liệu đúng. Chỉ cấm nhãn hiệu của BÊN BÁN ẢNH/CLIP.
WATERMARK_CLAUSE = (
    "SOI WATERMARK CỦA NHÀ CUNG CẤP ẢNH/CLIP (không phải logo của chủ thể): "
    "nếu khung hình có watermark mờ ở góc, chữ ký ©, @handle, tên kênh, hoặc "
    "dấu của kho ảnh/stock/công cụ AI cháy sẵn trong asset → hard_fail = true, "
    "và ghi rõ nó ở đâu. KHÔNG tính là lỗi: logo/tên của chủ thể thật trong "
    "khung (logo NASA trên tên lửa, biển hiệu công ty, nhãn trên thiết bị) — "
    "đó là chi tiết thật, phải giữ. Cũng không tính watermark của kênh mình "
    "(@StickSto) vì nó được đóng vào bản cuối lúc ráp, không nằm trong asset. "
    "`hard_fail_reason` PHẢI bắt đầu bằng `WATERMARK:`. Asset có watermark là "
    "KHÔNG dùng được, bất kể các chiều điểm khác cao đến đâu."
)
_DDL_SCORES = """
CREATE TABLE IF NOT EXISTS blind_gate_scores (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  judge TEXT NOT NULL,
  fidelity INTEGER NOT NULL,
  specificity INTEGER NOT NULL,
  continuity INTEGER NOT NULL,
  readability INTEGER NOT NULL,
  craft INTEGER NOT NULL,
  hard_fail INTEGER NOT NULL,
  hard_fail_reason TEXT,
  total INTEGER NOT NULL,
  verdict TEXT NOT NULL,
  evidence TEXT NOT NULL,
  fix_instruction TEXT,
  style_verdict TEXT,
  created_at REAL NOT NULL,
  UNIQUE(task_id, judge)
)
"""

# Bộ mẫu chuẩn (calibration). `score` là điểm chốt của owner (đã review chéo),
# `task_id` trỏ tới task gốc để dùng lại đúng route tải artefact.
_DDL_ANCHORS = """
CREATE TABLE IF NOT EXISTS gate_anchors (
  anchor_id TEXT PRIMARY KEY,
  n INTEGER NOT NULL,
  task_id TEXT NOT NULL,
  score INTEGER NOT NULL,
  hard_fail INTEGER NOT NULL DEFAULT 0,
  note TEXT,
  created_at REAL NOT NULL
)
"""

# Mỗi muse chấm cùng bộ mẫu một lần. Lệch giữa `total` và `anchors.score` chính
# là độ lệch hệ thống của muse đó; `anchor_bias()` lấy trung bình các lần chấm.
_DDL_ANCHOR_SCORES = """
CREATE TABLE IF NOT EXISTS gate_anchor_scores (
  judge TEXT NOT NULL,
  anchor_id TEXT NOT NULL,
  total INTEGER NOT NULL,
  hard_fail INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL,
  PRIMARY KEY (judge, anchor_id)
)
"""

# Trạng thái chu kỳ calibration định kỳ của từng judge: mốc bắt đầu refresh +
# lần hiệu chuẩn gần nhất. Thiếu bảng này thì sau khi chấm lại anchor đầu tiên,
# mốc "lần chấm gần nhất" bị đẩy lên và 2 anchor còn lại không bao giờ được hỏi.
_DDL_ANCHOR_META = """
CREATE TABLE IF NOT EXISTS gate_anchor_meta (
  judge TEXT PRIMARY KEY,
  calibrated_at REAL,
  refresh_started_at REAL
)
"""

# Số mẫu tối thiểu một judge phải chấm trước khi hệ thống tin con số lệch của
# họ (rubric 2026-12-20 đòi 10 mẫu — thay mức 5 cũ).
ANCHOR_MIN = 10
# Định kỳ chấm lại đủ 3 anchor sau mỗi 40 phiếu (D10) — không phải 1 anchor.
CALIBRATION_REFRESH_ANCHORS = 3
# Veto chuyển động: STATIC/KEN BURNS là lỗi khách quan, 1 phiếu hard_fail là
# đủ loại (không cần 2 phiếu như WRONG_SUBJECT/CONTINUITY). Đêm 2026-12-21:
# clip tĩnh lọt 1 phiếu hard_fail rồi bị 2 phiếu 90–94 át → pass oan.
_MOTION_VETO_RE = re.compile(
    r"(^\s*STATIC|STATIC_PAN_ONLY|KEN\s*BURNS|completely\s+static"
    r"|subjects?\s+(?:completely\s+)?static|frozen\s+for\s+\d+\s*s)",
    re.IGNORECASE,
)


def is_motion_veto_reason(reason: Any) -> bool:
    return bool(_MOTION_VETO_RE.search(str(reason or "")))


def _task_has_motion_veto(store, task_id: str) -> bool:
    try:
        rows = store.query(
            "SELECT hard_fail_reason FROM blind_gate_scores WHERE task_id=? AND hard_fail=1",
            (task_id,),
        )
    except Exception:  # noqa: BLE001
        return False
    return any(is_motion_veto_reason(r.get("hard_fail_reason")) for r in rows)


# P0-7 — style gate: vote bắt buộc style_verdict + clamp continuity khi photoreal-leaning
STYLE_GATE_V2 = True
STYLE_VERDICTS = frozenset({"matte", "photoreal-leaning", "unclear"})
PHOTOREAL_CONTINUITY_CAP = 12
# P0-6 — định kỳ chấm lại anchor sau mỗi 40 phiếu
CALIBRATION_REFRESH_EVERY = 40


class GateError(Exception):
    def __init__(self, status_code: int, message: str, code: str = "blind_gate_error"):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def _ensure(store) -> None:
    store.execute(_DDL)
    store.execute(_DDL_SCORES)
    # Migration: bảng cũ (tạo trước 2026-12-05) chưa có cột ảnh thật.
    cols = {r["name"] for r in store.query("PRAGMA table_info(blind_gate_tasks)")}
    if "reference_ids_json" not in cols:
        store.execute("ALTER TABLE blind_gate_tasks ADD COLUMN reference_ids_json TEXT")
    if "threshold" not in cols:
        store.execute("ALTER TABLE blind_gate_tasks ADD COLUMN threshold INTEGER")
        store.execute("UPDATE blind_gate_tasks SET threshold=? WHERE threshold IS NULL",
                      (PASS_THRESHOLD,))
    if "anchor_seq" not in cols:
        store.execute("ALTER TABLE blind_gate_tasks ADD COLUMN anchor_seq INTEGER")
    # Dấu vân tay của artefact lúc mở task. Có nó mới biết một task `open` đang
    # giữ phiếu cho CHÍNH tấm ảnh hiện tại hay cho tấm trước đó: nộp lại y nguyên
    # bytes thì dùng lại task (đỡ 3 lượt judge), vẽ lại thì task cũ phải void.
    if "artifact_sha" not in cols:
        store.execute("ALTER TABLE blind_gate_tasks ADD COLUMN artifact_sha TEXT")
    if "circuit_counted" not in cols:
        store.execute("ALTER TABLE blind_gate_tasks ADD COLUMN circuit_counted INTEGER NOT NULL DEFAULT 0")
    scols = {r["name"] for r in store.query("PRAGMA table_info(blind_gate_scores)")}
    if "fix_instruction" not in scols:
        store.execute("ALTER TABLE blind_gate_scores ADD COLUMN fix_instruction TEXT")
    if "style_verdict" not in scols:
        store.execute("ALTER TABLE blind_gate_scores ADD COLUMN style_verdict TEXT")
    store.execute(_DDL_ANCHORS)
    store.execute(_DDL_ANCHOR_SCORES)
    store.execute(_DDL_ANCHOR_META)


def _loads(value: str | None) -> list[str]:
    try:
        data = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _seed_must_show_from_anchors(store, item_id: str, kind: str, seq: int) -> list[str]:
    """Auto-seed must_show từ 2–3 neo mạnh nhất của visual_prompt khi shot không có reference.

    Bịt lỗ must_show rỗng 61% (keyframe) / 58% (clip) ở ISS v9 — thiếu must_show
    là judge không có gì để chấm specificity/fidelity.
    """
    try:
        shot_index = contract.shot_index_for_artifact(store, item_id, kind, int(seq))
        if shot_index is None and kind == "keyframe":
            # Chưa có todo_images (seed sớm) — thử shot cùng số thứ tự nếu tồn tại.
            probe = store.query_one(
                "SELECT 1 AS x FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
                (item_id, int(seq)),
            )
            if probe:
                shot_index = int(seq)
        if shot_index is None:
            return []
        row = store.query_one(
            "SELECT visual_prompt FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (item_id, shot_index),
        )
        vp = str((row or {}).get("visual_prompt") or "")
        if not vp:
            return []
        from .config import resolve_style_profile
        from .service_prompt_authoring import extract_concrete_anchors

        item = store.query_one("SELECT style_lock_version FROM items WHERE id=?", (item_id,))
        prof = resolve_style_profile((item or {}).get("style_lock_version"))
        block = " ".join(str(prof.get("style_block") or "").split())
        body = vp[len(block):].strip() if block and vp.startswith(block) else vp
        return extract_concrete_anchors(body)[:3]
    except Exception:  # noqa: BLE001 — seed lỗi không được chặn tạo task
        return []


def create_task(store, body: dict[str, Any], creator: str) -> dict[str, Any]:
    _ensure(store)
    item_id = str(body.get("item_id") or "").strip()
    kind = str(body.get("artifact_kind") or "").strip()
    narration = str(body.get("narration") or "").strip()
    if not item_id or kind not in {"keyframe", "clip", "thumbnail", "shot_split"}:
        raise GateError(
            422, "Cần item_id và artifact_kind = keyframe|clip|thumbnail|shot_split", "invalid_task")
    if not narration:
        raise GateError(422, "Cần narration — không được gửi prompt", "invalid_task")
    try:
        seq = int(body.get("artifact_seq"))
    except (TypeError, ValueError):
        raise GateError(422, "Cần artifact_seq", "invalid_task")
    must_show = body.get("must_show") or []
    must_not_show = body.get("must_not_show") or []
    # Không khai must_show thì lấy từ mô tả vật thật của reference — cùng nguồn
    # với prompt. Trước đây must_show do người tạo task viết tay, tách rời
    # `visual_prompt`; lệnh gen và thang chấm có thể nói hai chuyện khác nhau
    # mà không ai thấy.
    if not must_show:
        must_show = _facts_from_references(store, item_id, kind, seq)
    if not must_show and kind not in {"thumbnail", "shot_split"}:
        # Không có reference → seed từ neo cụ thể trong visual_prompt (P0-8).
        must_show = _seed_must_show_from_anchors(store, item_id, kind, seq)
    if not isinstance(must_show, list) or not isinstance(must_not_show, list):
        raise GateError(422, "must_show/must_not_show phải là list", "invalid_task")

    # Ảnh thật: nếu shot có reference thì BẮT BUỘC khai — không có ảnh thật thì
    # judge không thể chấm fidelity, và vật có thật sẽ được chấm như tưởng tượng.
    raw_refs = body.get("reference_ids")
    ref_ids: list[int] = []
    if isinstance(raw_refs, (list, tuple)):
        try:
            ref_ids = [int(x) for x in raw_refs]
        except (TypeError, ValueError):
            raise GateError(422, "reference_ids phải là list số nguyên", "invalid_task")
    elif isinstance(raw_refs, str):
        try:
            ref_ids = [int(x) for x in raw_refs.replace("[", "").replace("]", "").split(",") if x.strip()]
        except ValueError:
            raise GateError(422, "reference_ids phải là list số nguyên", "invalid_task")
    available = (
        set() if kind == "shot_split"
        else _available_reference_seqs(store, item_id, kind, seq)
    )
    if available and not ref_ids:
        raise GateError(
            422,
            f"Artefact này có ảnh thật (seq {sorted(available)}). Gửi `reference_ids` "
            "để judge đối chiếu hình khối thật. Không chấm mù một vật có thật.",
            "reference_required_for_gate",
        )
    if ref_ids and not set(ref_ids).issubset(available):
        raise GateError(
            422,
            f"reference_ids không thuộc artefact này (hợp lệ: {sorted(available)})",
            "invalid_reference_ids",
        )

    # Hợp đồng: lệnh gen và thang chấm phải là một. Chặn ở cửa, không phát hiện
    # sau khi đã đốt một lượt gen + ba lượt chấm.
    shot_index = None if kind == "shot_split" else contract.shot_index_for_artifact(store, item_id, kind, seq)
    ct = contract.build(store, item_id, shot_index) if shot_index is not None else None
    if ct is not None and kind not in {"thumbnail", "shot_split"}:
        if not ct["shot_exists"]:
            # Artefact có shot_index nhưng không có hàng `shots`: không có lệnh
            # gen nào để đối chiếu. Nhận nó nghĩa là nhận một thang chấm không
            # kiểm chứng được — đúng lỗ mà hợp đồng này sinh ra để bịt.
            raise GateError(
                422,
                f"Không tìm thấy shot {shot_index} của item {item_id}. Artefact "
                "phải thuộc một shot có lệnh gen thì mới chấm được.",
                "shot_missing",
            )
        if not ct["valid"]:
            codes = ", ".join(ct["blocking_codes"])
            raise GateError(
                422,
                f"Lệnh gen của shot {shot_index} không đạt hợp đồng ({codes}). "
                "Sửa lệnh trước khi chấm — chấm một artefact do lệnh hỏng sinh ra "
                "chỉ tốn ba lượt judge.",
                "contract_invalid",
            )
        if body.get("must_show"):
            bad = contract.must_show_violations(ct["command"], must_show)
            if bad:
                detail = " | ".join(f'"{b["item"]}"' for b in bad[:4])
                raise GateError(
                    422,
                    f"Thang chấm kiểm {detail} nhưng lệnh gen không nhắc tới. "
                    "Hoặc thêm vào `visual_prompt`, hoặc bỏ khỏi `must_show` — "
                    "judge không được giao một yêu cầu lệnh chưa từng đặt ra.",
                    "must_show_not_in_command",
                )

    # Clip phải tiếp nối keyframe. Su co 2026-12-05: note cua muse ghi "non cut,
    # cua so nho, solar phang" nhung clip lai la tau co suon nose va 1 cua so to.
    # Judge khong co keyframe trong tay thi khong the thay dieu do.
    anchor_seq = None
    if kind == "clip" and shot_index is not None:
        kf = store.query_one(
            "SELECT seq_num FROM todo_images WHERE item_id=? AND kind='keyframe' "
            "AND (shot_index=? OR seq_num=?) LIMIT 1",
            (item_id, shot_index, shot_index),
        )
        anchor_seq = int(kf["seq_num"]) if kf else None

    is_thumb = kind == "thumbnail"
    is_split = kind == "shot_split"
    if is_split:
        from . import service_shot_split as shot_split

        rubric_name = shot_split.RUBRIC_SPLIT_NAME
        threshold = shot_split.SPLIT_PASS_THRESHOLD
        need_judges = shot_split.SPLIT_MIN_JUDGES
    else:
        rubric_name = THUMBNAIL_RUBRIC if is_thumb else RUBRIC
        threshold = THUMBNAIL_PASS if is_thumb else PASS_THRESHOLD
        need_judges = DEFAULT_JUDGES
    task_id = "bgt_" + uuid.uuid4().hex[:12]
    now = time.time()
    artifact_sha = None
    if kind in ("keyframe", "thumbnail"):
        row = store.query_one(
            "SELECT sha256 FROM todo_images WHERE item_id=? AND kind=? "
            "AND seq_num=?", (item_id, kind, seq))
        artifact_sha = (row or {}).get("sha256")
    store.execute(
        "INSERT INTO blind_gate_tasks (task_id,item_id,artifact_kind,artifact_seq,generator,"
        "narration,must_show_json,must_not_show_json,on_screen_text,duration_sec,rubric,"
        "need_judges,status,final_score,final_verdict,created_by,created_at,reference_ids_json,"
        "threshold,anchor_seq,artifact_sha) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            task_id, item_id, kind, seq,
            str(body.get("generator") or "").strip() or None,
            narration,
            json.dumps(must_show, ensure_ascii=False),
            json.dumps(must_not_show, ensure_ascii=False),
            str(body.get("on_screen_text") or "").strip() or None,
            float(body.get("duration_sec") or 0) or None,
            rubric_name, need_judges, "open", None, None, creator, now,
            json.dumps(ref_ids) if ref_ids else None, threshold, anchor_seq,
            artifact_sha,
        ),
    )
    return result(store, task_id)


def _facts_from_references(store, item_id: str, kind: str, seq: int) -> list[str]:
    """Mệnh đề của vật thật — cùng nguồn với lệnh gen.

    Chuyển sang `service_contract`: nếu file này tự tách chữ theo cách riêng thì
    lại có hai định nghĩa "mệnh đề" trong cùng hệ thống, và chúng sẽ trôi khỏi
    nhau đúng như `visual_prompt` đã trôi khỏi `must_show` hồi 2026-12-05.
    """
    shot_index = contract.shot_index_for_artifact(store, item_id, kind, seq)
    if shot_index is None:
        return []
    ct = contract.build(store, item_id, shot_index)
    # Chưa có lệnh gen thì giao của hai tập là rỗng — lúc đó dùng thẳng mệnh đề
    # của ảnh thật, đừng để judge nhận một danh sách rỗng (chấm gì cũng đạt).
    return ct["must_show"] if ct["command"] else ct["facts"]


def _available_reference_seqs(store, item_id: str, kind: str, seq: int) -> set[int]:
    """Ảnh reference thật đang có cho shot của artefact này (hỗ trợ cả keyframe và clip).

    Đi qua `contract.references_for_shot` chứ không tự lọc `shot_index = ?`:
    bộ thu ảnh gom 5 shot thành một nhóm và chỉ ghi ảnh vào shot ĐẦU nhóm,
    đánh dấu cả nhóm trong `covered_shot_indexes`. Tự viết SQL riêng ở đây sẽ
    lặp lại đúng lỗi đã sửa trong `service_contract` — hai định nghĩa trôi
    khỏi nhau, và 4/5 số shot không thấy ảnh của chính nhóm mình.
    """
    shot_index = contract.shot_index_for_artifact(store, item_id, kind, int(seq))
    if shot_index is None:
        return set()
    refs = contract.references_for_shot(store, item_id, int(shot_index))
    return {int(r["seq_num"]) for r in refs}


def _blind_payload(row: dict[str, Any], store: Any = None) -> dict[str, Any]:
    """Chỉ trả field được phép thấy — không item_id/seq/generator/score."""
    ref_ids = _loads(row.get("reference_ids_json"))
    payload = {
        "task_id": row["task_id"],
        "kind": row["artifact_kind"],
        "narration": row["narration"],
        "must_show": _loads(row["must_show_json"]),
        "must_not_show": _loads(row["must_not_show_json"]),
        "on_screen_text": row["on_screen_text"],
        "duration_sec": row["duration_sec"],
        "rubric": row["rubric"],
        "artifact_url": f"/api/v1/blind-gate/tasks/{row['task_id']}/artifact",
        "score_endpoint": f"/api/v1/muse/blind-gate/{row['task_id']}/score",
        "score_fields_hint": (
            "BẮT BUỘC: nếu total < ngưỡng hoặc hard_fail=true mà thiếu "
            "`fix_instruction` (>= 25 ký tự), server trả 422 "
            "`fix_instruction_required`. Nêu lỗi cụ thể ở đâu và sửa thế nào."
        ),
    }
    if row.get("anchor_seq") is not None:
        payload["keyframe_url"] = f"/api/v1/blind-gate/tasks/{row['task_id']}/keyframe"
        payload["continuity_clause"] = (
            "Clip phải TIẾP NỐI keyframe trong `keyframe_url`, không phải vẽ lại "
            "một vật khác: đổi hình khối (mũi, cửa sổ, trunk, solar) hoặc bố cục → "
            "`continuity` = 0 và hard_fail. Về CHẤT LIỆU: so `style_profile` của show "
            "TRƯỚC (keyframe chỉ là tham chiếu thứ cấp) — lệch chất liệu rõ "
            "(photoreal/NASA/raw footage thay vì matte stylized) → gửi "
            "`style_verdict='photoreal-leaning'`; server clamp continuity ≤12, KHÔNG hard_fail. "
            "Mở cả hai rồi mới chấm."
        )
    if store is not None and row["artifact_kind"] in {"keyframe", "clip"}:
        try:
            from .config import resolve_style_profile

            irow = store.query_one(
                "SELECT style_lock_version FROM items WHERE id=?", (row["item_id"],)
            )
            prof = resolve_style_profile((irow or {}).get("style_lock_version"))
            payload["style_profile"] = {
                "id": prof["id"],
                "label": prof["label"],
                "style_block": prof["style_block"],
            }
            if STYLE_GATE_V2:
                payload["style_gate_clause"] = (
                    "BẮT BUỘC gửi `style_verdict` = matte | photoreal-leaning | unclear. "
                    "Đối chiếu chất liệu ảnh với `style_profile.style_block` của show — "
                    "ảnh/clip trông như ảnh thật/NASA photo/raw footage thay vì matte stylized → "
                    "`style_verdict` = photoreal-leaning (server clamp continuity ≤12). "
                    "Với clip: so style_profile TRƯỚC, keyframe chỉ là tham chiếu thứ cấp."
                )
                payload["style_verdict_required"] = True
        except Exception:  # noqa: BLE001 — payload không được vỡ vì style profile
            pass
    if row["artifact_kind"] == "keyframe":
        payload["watermark_clause"] = WATERMARK_CLAUSE
        mn = list(payload["must_not_show"])
        if not any("watermark" in str(x).lower() for x in mn):
            mn.extend(["watermark"])
            payload["must_not_show"] = mn
    if row["artifact_kind"] == "clip":
        payload["animation_clause"] = ANIMATION_CLAUSE
        payload["watermark_clause"] = WATERMARK_CLAUSE
        # Watermark phải nằm trong danh sách BẮT BUỘC kiểm, không phải tuỳ
        # chọn. Task do pipeline tạo không truyền must_not_show nên danh sách
        # rỗng; thêm mặc định để judge nào cũng được nhắc soi watermark.
        mn = list(payload["must_not_show"])
        if not any("watermark" in str(x).lower() for x in mn):
            mn.extend(["watermark"])
            payload["must_not_show"] = mn
        if store is not None:
            try:
                vrow = store.query_one(
                    "SELECT qc_meta_json FROM todo_videos WHERE item_id=? AND seq_num=?",
                    (row["item_id"], int(row["artifact_seq"])),
                )
                if vrow and vrow.get("qc_meta_json"):
                    qc_meta = json.loads(vrow["qc_meta_json"])
                    if qc_meta.get("motion_warning"):
                        payload["motion_qc_alert"] = {
                            "warning": qc_meta["motion_warning"],
                            "diff_start_end": qc_meta.get("diff_start_end"),
                            "max_step_diff": qc_meta.get("max_step_diff"),
                            "instruction": (
                                "CẢNH BÁO TỰ ĐỘNG: Máy đo chuyển động rất thấp. "
                                "Soi thật kỹ — nếu chỉ là Ken Burns/ảnh tĩnh lia máy → BẮT BUỘC hard_fail=true."
                            ),
                        }
            except Exception:
                pass
    if row["artifact_kind"] == "thumbnail":
        payload["dimension_meaning"] = THUMBNAIL_MEANING
        payload["pass_threshold"] = THUMBNAIL_PASS
    if row["artifact_kind"] == "shot_split":
        from . import service_shot_split as shot_split

        payload["dimension_meaning"] = shot_split.SPLIT_MEANING
        payload["pass_threshold"] = shot_split.SPLIT_PASS_THRESHOLD
        payload["split_clause"] = (
            "Tải JSON split_plan từ `artifact_url`, đối chiếu với `source_shots` (và mở `keyframe_url` "
            "nếu shot con đặt reuse_keyframe=true). Chấm 4 chiều: pacing (0..30), boundary_integrity (0..25), "
            "i2v_visualizability (0..25), reuse_accuracy (0..20). Hard fail nếu mất/bóp méo nội dung hoặc "
            "shot con >12s. Nếu điểm < 90 hoặc hard_fail=true phải kèm `fix_instruction` >= 25 ký tự."
        )
        payload["must_show_empty"] = False
        payload.pop("must_show_empty_clause", None)
    if not payload["must_show"]:
        # Danh sách rỗng không phải "không có gì để kiểm" — nó là "không ai nêu
        # được điều gì". Nói thẳng ra để judge chấm theo lời thoại thay vì cho
        # điểm tuyệt đối vì không có gì trượt.
        payload["must_show_empty"] = True
        payload["must_show_empty_clause"] = (
            "`must_show` rỗng: shot này không có ảnh thật kèm mệnh đề đo được. "
            "Chấm `fidelity` theo lời thoại và hình khối nhìn thấy, không cho "
            "điểm tuyệt đối chỉ vì danh sách trống."
        )
    if ref_ids:
        payload["reference_urls"] = [
            f"/api/v1/blind-gate/tasks/{row['task_id']}/reference/{i}"
            for i in range(len(ref_ids))
        ]
        payload["reality_clause"] = REALITY_CLAUSE
    return payload


def _artifact_author(store, row: dict[str, Any]) -> str | None:
    """Resolve the true author of a blind-gate task (falling back to shots table when generator is NULL)."""
    gen = str(row.get("generator") or "").strip()
    if gen:
        return gen
    kind = row.get("artifact_kind")
    item_id = row.get("item_id")
    if not item_id:
        return None
    if kind == "keyframe":
        sidx = _keyframe_shot_index(store, row)
        if sidx is not None:
            srow = store.query_one(
                "SELECT keyframe_uploaded_by, uploaded_by FROM shots "
                "WHERE item_id=? AND index_num=? AND status != 'superseded'",
                (item_id, int(sidx)),
            )
            if srow:
                return str(srow.get("keyframe_uploaded_by") or srow.get("uploaded_by") or "").strip() or None
    elif kind == "clip":
        sidxs = _clip_shot_indexes(store, row)
        if sidxs:
            srow = store.query_one(
                "SELECT uploaded_by, declared_generator FROM shots "
                "WHERE item_id=? AND index_num=? AND status != 'superseded'",
                (item_id, int(sidxs[0])),
            )
            if srow:
                return str(srow.get("uploaded_by") or srow.get("declared_generator") or "").strip() or None
    return None


def next_task(store, judge: str) -> dict[str, Any]:
    _ensure(store)
    settle_stale_open_tasks(store)
    rows = store.query("SELECT * FROM blind_gate_tasks WHERE status='open' ORDER BY created_at")
    for row in rows:
        if _artifact_author(store, row) == judge:
            continue
        done = store.query_one(
            "SELECT 1 FROM blind_gate_scores WHERE task_id=? AND judge=?",
            (row["task_id"], judge),
        )
        if done:
            continue
        return {"task": _blind_payload(row, store=store), "reason": None}
    return {"task": None, "reason": "no_judge_task"}


def artifact_info(store, task_id: str) -> dict[str, Any]:
    _ensure(store)
    row = store.query_one("SELECT * FROM blind_gate_tasks WHERE task_id=?", (task_id,))
    if not row:
        raise GateError(404, "Không tìm thấy task", "task_not_found")
    return {
        "item_id": row["item_id"],
        "kind": row["artifact_kind"],
        "seq": row["artifact_seq"],
    }


def keyframe_info(store, task_id: str) -> dict[str, Any]:
    """Keyframe mà clip này phải tiếp nối."""
    _ensure(store)
    row = store.query_one("SELECT * FROM blind_gate_tasks WHERE task_id=?", (task_id,))
    if not row:
        raise GateError(404, "Không tìm thấy task", "task_not_found")
    if row.get("anchor_seq") is None:
        raise GateError(404, "Task này không có keyframe neo", "keyframe_not_found")
    return {"item_id": row["item_id"], "seq": int(row["anchor_seq"])}


def reference_info(store, task_id: str, index: int) -> dict[str, Any]:
    """Ảnh thật thứ `index` của task — chỉ trả vị trí file, không lộ seq gốc."""
    _ensure(store)
    row = store.query_one("SELECT * FROM blind_gate_tasks WHERE task_id=?", (task_id,))
    if not row:
        raise GateError(404, "Không tìm thấy task", "task_not_found")
    ref_ids = _loads(row.get("reference_ids_json"))
    if index < 0 or index >= len(ref_ids):
        raise GateError(404, "Không có ảnh thật ở vị trí này", "reference_not_found")
    return {"item_id": row["item_id"], "seq": int(ref_ids[index])}


def _keyframe_shot_index(store, row: dict[str, Any]) -> int | None:
    if row.get("artifact_kind") != "keyframe":
        return None
    img = store.query_one(
        "SELECT shot_index FROM todo_images WHERE item_id=? AND kind='keyframe' AND seq_num=?",
        (row["item_id"], int(row["artifact_seq"])),
    )
    shot_index = img["shot_index"] if img else int(row["artifact_seq"])
    return int(shot_index) if shot_index is not None else None


def _clip_shot_indexes(store, row: dict[str, Any]) -> list[int]:
    if row.get("artifact_kind") != "clip":
        return []
    vid = store.query_one(
        "SELECT covered_shot_indexes FROM todo_videos WHERE item_id=? AND seq_num=?",
        (row["item_id"], int(row["artifact_seq"])),
    )
    if vid and vid.get("covered_shot_indexes"):
        try:
            cov = [int(x) for x in json.loads(vid["covered_shot_indexes"]) if int(x) >= 1]
            if cov:
                return cov
        except (TypeError, ValueError):
            pass
    return [int(row["artifact_seq"])]


def _item_pipeline_version(store, item_id: str) -> int:
    try:
        r = store.query_one("SELECT pipeline_version FROM items WHERE id=?", (item_id,))
        return int((r or {}).get("pipeline_version") or 1)
    except Exception:
        return 1


def _reset_shot_fail(store, item_id: str, shot_indexes: list[int]) -> None:
    if _item_pipeline_version(store, item_id) < 2 or not shot_indexes:
        return
    try:
        cols = {r["name"] for r in store.query("PRAGMA table_info(shots)")}
        if "consecutive_gate_fails" not in cols:
            return
        t = time.time()
        for idx in shot_indexes:
            store.execute(
                "UPDATE shots SET consecutive_gate_fails=0, updated_at=? "
                "WHERE item_id=? AND index_num=? AND status != 'superseded'",
                (t, item_id, int(idx)),
            )
    except Exception:
        pass


def _record_shot_fail_once(store, row: dict[str, Any]) -> None:
    """Đếm 1 lần / task_id; đủ 3 lần thì GIỮ shot cho owner, không tự xếp lại.

    Trước đây shot bị trả bao nhiêu lần cũng quay lại hàng đợi: muse vẽ lại
    y nguyên, cổng lại fail, vòng lặp không có điểm dừng. Ba lần là ngưỡng
    (config `VIDEO_GATE_STRIKE_LIMIT`, mặc định 3): lần thứ 3 đặt
    `prompt_status='needs_owner'` + `held_reason/held_detail` để shot hiện ra ở
    danh sách chờ owner thay vì lặng lẽ vào lại queue.

    Bộ đếm dùng cột ĐÃ CÓ (xem `strike_counter_column`), không thêm cột.
    """
    task_id = row["task_id"]
    item_id = row["item_id"]
    if _item_pipeline_version(store, item_id) < 2:
        return
    kind = row.get("artifact_kind")
    if kind == "keyframe":
        si = _keyframe_shot_index(store, row)
        shot_indexes = [si] if si is not None else []
    elif kind == "clip":
        shot_indexes = _clip_shot_indexes(store, row)
    else:
        return
    if not shot_indexes:
        return

    claimed = store.cas_update(
        "UPDATE blind_gate_tasks SET circuit_counted=1 WHERE task_id=? AND COALESCE(circuit_counted,0)=0",
        (task_id,),
    )
    if not claimed:
        return

    column = strike_counter_column(kind)
    try:
        cols = {r["name"] for r in store.query("PRAGMA table_info(shots)")}
        if column not in cols or "prompt_status" not in cols:
            return
    except Exception:
        return

    limit = three_strike_limit()
    t = time.time()
    for idx in shot_indexes:
        srow = store.query_one(
            f"SELECT id, {column} AS strikes FROM shots "
            "WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (item_id, int(idx)),
        )
        if not srow:
            continue
        strikes = int(srow.get("strikes") or 0) + 1
        if strikes >= limit:
            detail = (
                f"{kind} bị trả {strikes} lần (ngưỡng {limit}) — dừng retry, "
                "cần owner quyết định: sửa lệnh/kịch bản hay hạ cấp artefact."
            )
            store.execute(
                f"UPDATE shots SET {column}=?, prompt_status='needs_owner', "
                "held_reason=?, held_detail=?, updated_at=? WHERE id=?",
                (strikes, "HUMAN_REJECT", detail, t, srow["id"]),
            )
        else:
            store.execute(
                f"UPDATE shots SET {column}=?, updated_at=? WHERE id=?",
                (strikes, t, srow["id"]),
            )


def _approve_keyframe(store, row: dict[str, Any]) -> None:
    """Blind Gate 3 giám khảo đã PASS thì tự chốt keyframe_status='approved'."""
    shot_index = _keyframe_shot_index(store, row)
    if shot_index is None:
        return
    store.execute(
        "UPDATE shots SET keyframe_status='approved', updated_at=? "
        "WHERE item_id=? AND index_num=? AND status != 'superseded'",
        (time.time(), row["item_id"], shot_index),
    )
    _reset_shot_fail(store, row["item_id"], [shot_index])


def _approve_clip(store, row: dict[str, Any]) -> None:
    """Unified Blind Gate v3 (Component 5): clip PASS tự chốt board_status='green'."""
    if row.get("artifact_kind") != "clip":
        return
    shot_indexes = _clip_shot_indexes(store, row)
    if not shot_indexes:
        return
    is_audit = (row.get("created_by") or "") == "owner-audit"
    if _item_pipeline_version(store, row["item_id"]) < 2 and not is_audit:
        return
    try:
        cols = {r["name"] for r in store.query("PRAGMA table_info(shots)")}
        if "board_status" not in cols:
            return
    except Exception:
        return
    t = time.time()
    for idx in shot_indexes:
        store.execute(
            "UPDATE shots SET board_status='green', updated_at=? "
            "WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (t, row["item_id"], int(idx)),
        )
    _reset_shot_fail(store, row["item_id"], shot_indexes)


def _red_defect_code(reasons: list[str]) -> str:
    blob = " ".join(reasons).upper()
    if any(k in blob for k in ("STATIC", "KEN BURNS", "FROZEN", "ANIMATION")):
        return "STATIC_OR_FROZEN"
    if any(k in blob for k in ("MUST_NOT_SHOW", "TEXT", "WRITING", "LETTER")):
        return "TEXT_IN_IMAGE"
    if "CONTINUITY" in blob:
        return "CONTINUITY"
    return "BLIND_GATE_FAIL"


def ensure_red_review_brief(
    store, row: dict[str, Any], shot_index: int | None = None
) -> str | None:
    """Ghi `shot_reviews` fail brief cho shot vừa bị cổng mù loại (clip).

    Vì sao: `preflight_upload` của shot đỏ đòi `addresses_review_id` trỏ vào
    một phiếu `shot_reviews.verdict='fail'` còn hiệu lực đúng `video_hash`.
    Cổng mù v3 chỉ set `board_status='red'` mà không ghi phiếu đó → shot đỏ
    không thể upload lại (422 brief_required) dù `last_gate_feedback` đã có
    hướng dẫn sửa. Hàm này ghi brief tất định từ phiếu chấm mù (idempotent
    theo item + shot + video_hash) để mở khoá upload lại.
    """
    if not shot_index:
        return None
    idx = int(shot_index)
    shot = store.query_one(
        "SELECT id, video_hash, video_version FROM shots "
        "WHERE item_id=? AND index_num=? AND status != 'superseded'",
        (row["item_id"], idx),
    )
    if not shot or not shot.get("video_hash"):
        return None
    v_hash = str(shot["video_hash"])
    exists = store.query_one(
        "SELECT id FROM shot_reviews WHERE item_id=? AND shot_index=? "
        "AND video_hash=? AND verdict='fail' AND stale=0 LIMIT 1",
        (row["item_id"], idx, v_hash),
    )
    if exists:
        return str(exists["id"])
    scores = store.query(
        "SELECT hard_fail, hard_fail_reason, fix_instruction, total "
        "FROM blind_gate_scores WHERE task_id=? ORDER BY hard_fail DESC, created_at DESC",
        (row["task_id"],),
    )
    reasons = [
        str(s.get("hard_fail_reason") or "").strip()
        for s in scores if s.get("hard_fail_reason")
    ]
    # Ưu tiên hướng dẫn của giám khảo đã chấm trượt/hard_fail; fix của phiếu
    # pass chỉ là "optional polish", không dùng làm brief regen.
    failing_fixes = [
        str(s.get("fix_instruction") or "").strip()
        for s in scores
        if (s.get("hard_fail") or int(s.get("total") or 0) < PASS_THRESHOLD)
        and (s.get("fix_instruction") or "").strip()
    ]
    fixes = failing_fixes or [
        str(s.get("fix_instruction") or "").strip()
        for s in scores if (s.get("fix_instruction") or "").strip()
    ]
    code = _red_defect_code(reasons)
    brief = {
        "source": "blind_gate",
        "gate_task_id": row.get("task_id"),
        "final_score": int(row.get("final_score") or 0),
        "defect_code": code,
        "hard_fail_reasons": reasons[:3],
        "fix_instructions": fixes[:3],
    }
    note = (
        f"Cổng mù loại clip (score {row.get('final_score')}): "
        + ("; ".join(reasons)[:300] if reasons else "dưới ngưỡng/không đạt")
    )
    rv_id = "rv_" + uuid.uuid4().hex[:12]
    try:
        store.execute(
            "INSERT INTO shot_reviews (id,item_id,shot_id,shot_index,video_hash,"
            "video_version,reviewer,defect_codes_json,disclose_notes_json,note,"
            "pairing_ok,score,verdict,regen_brief_json,recurring_defect,stale,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                rv_id, row["item_id"], shot["id"], idx, v_hash,
                int(shot.get("video_version") or 1), "blind-gate",
                json.dumps([code], ensure_ascii=False), "[]", note, 0,
                int(row.get("final_score") or 0), "fail",
                json.dumps(brief, ensure_ascii=False), 0, 0, time.time(),
            ),
        )
    except Exception:  # noqa: BLE001 — thiếu bảng thì để board xử lý như cũ
        return None
    return rv_id


def _reject_clip(store, row: dict[str, Any]) -> None:
    """Unified Blind Gate v3 (Component 5): clip FAIL trả shot về làm lại."""
    if row.get("artifact_kind") != "clip":
        return
    shot_indexes = _clip_shot_indexes(store, row)
    if not shot_indexes:
        return
    is_v2 = _item_pipeline_version(store, row["item_id"]) >= 2
    is_audit = (row.get("created_by") or "") == "owner-audit"
    if not is_v2 and not is_audit:
        return
    try:
        cols = {r["name"] for r in store.query("PRAGMA table_info(shots)")}
        if "board_status" in cols:
            t = time.time()
            if is_v2:
                for idx in shot_indexes:
                    store.execute(
                        # `red_open=0` nghĩa là "chỉ chủ shot mới nhận lại việc".
                        # Nhưng khi clip bị loại thì claim đã nhả (`claimed_by`
                        # NULL), và `_owner_unavailable` trả False nếu chủ shot
                        # không có mặt trong `muse_presence` — shot kẹt vĩnh viễn:
                        # không ai giữ claim để nhả, không ai khác được nhận.
                        # Không có chủ đang giữ thì mở luôn cho mọi muse.
                        "UPDATE shots SET board_status='red', "
                        "red_open=CASE WHEN claimed_by IS NULL THEN 1 ELSE 0 END, updated_at=? "
                        "WHERE item_id=? AND index_num=? AND status != 'superseded'",
                        (t, row["item_id"], int(idx)),
                    )
                    # Mở khoá upload lại: thiếu brief thì preflight trả 422
                    # brief_required/stale_brief dù cổng đã cho fix_instruction.
                    try:
                        ensure_red_review_brief(store, row, idx)
                    except Exception:  # noqa: BLE001
                        pass
            elif is_audit:
                for idx in shot_indexes:
                    store.execute(
                        "UPDATE shot_reviews SET stale=1 WHERE item_id=? AND shot_index=? AND stale=0",
                        (row["item_id"], int(idx)),
                    )
                    store.execute(
                        "UPDATE shots SET video_hash=NULL, video_asset_id=NULL, board_status='pending', "
                        "generated_duration_sec=NULL, claimed_by=NULL, claim_lease_until=NULL, updated_at=? "
                        "WHERE item_id=? AND index_num=? AND status != 'superseded'",
                        (t, row["item_id"], int(idx)),
                    )
                if len(shot_indexes) == 1:
                    store.execute(
                        "DELETE FROM todo_videos WHERE item_id=? AND seq_num=?",
                        (row["item_id"], int(row["artifact_seq"])),
                    )
    except Exception:
        pass
    _record_shot_fail_once(store, row)
    try:
        if _task_has_motion_veto(store, row["task_id"]):
            from . import service_muse_presence as presence

            gen = str(row.get("generator") or "").strip()
            if gen:
                presence.note_static_clip_fail(store, gen)
    except Exception:  # noqa: BLE001 — cooldown không được làm hỏng xử lý fail
        pass


def _reject_keyframe(store, row: dict[str, Any]) -> None:
    """Gate mù FAIL thì keyframe không còn là "đã duyệt"."""
    shot_index = _keyframe_shot_index(store, row)
    if shot_index is None:
        return
    t = time.time()
    is_audit = (row.get("created_by") or "") == "owner-audit"
    if is_audit:
        store.execute(
            "UPDATE shots SET keyframe_status='rejected', keyframe_claimed_by=NULL, "
            "keyframe_claim_lease_until=NULL, claimed_by=NULL, claim_lease_until=NULL, updated_at=? "
            "WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (t, row["item_id"], int(shot_index)),
        )
    else:
        store.execute(
            "UPDATE shots SET keyframe_status='rejected', updated_at=? "
            "WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (t, row["item_id"], int(shot_index)),
        )
    store.execute(
        "UPDATE keyframe_reviews SET stale=1 WHERE item_id=? AND shot_index=? AND stale=0",
        (row["item_id"], int(shot_index)),
    )
    # Clip dựng trên keyframe bị bỏ cũng mất giá trị. Không dọn thì board vẫn
    # thấy "xanh" (2 phiếu clip cũ) và không giao lại việc — đúng cái đã xảy ra
    # 2026-12-05: 3 keyframe rejected mà summary báo green=3, work/next trả
    # no_work. Chỉ xoá clip phủ ĐÚNG shot này; clip gộp nhiều shot thì để người
    # quyết, chỉ đánh dấu phiếu cũ là stale.
    clips = store.query(
        "SELECT seq_num, covered_shot_indexes FROM todo_videos WHERE item_id=?",
        (row["item_id"],),
    )
    for clip in clips:
        try:
            cov = [int(x) for x in json.loads(clip.get("covered_shot_indexes") or "[]")]
        except (TypeError, ValueError):
            cov = []
        if cov and cov != [int(shot_index)]:
            store.execute(
                "UPDATE shot_reviews SET stale=1 WHERE item_id=? AND shot_index=? AND stale=0",
                (row["item_id"], int(shot_index)),
            )
            continue
        store.execute(
            "DELETE FROM todo_videos WHERE item_id=? AND seq_num=?",
            (row["item_id"], int(clip["seq_num"])),
        )
        store.execute(
            "UPDATE blind_gate_tasks SET status='void' "
            "WHERE item_id=? AND artifact_kind='clip' AND artifact_seq=? AND status='open'",
            (row["item_id"], int(clip["seq_num"])),
        )
    store.execute(
        "UPDATE shots SET video_hash=NULL, video_asset_id=NULL, board_status='pending', "
        "generated_duration_sec=NULL, updated_at=? "
        "WHERE item_id=? AND index_num=? AND status != 'superseded'",
        (t, row["item_id"], int(shot_index)),
    )
    _record_shot_fail_once(store, row)


def _apply_task_outcome(store, row: dict[str, Any], verdict: str) -> None:
    kind = row.get("artifact_kind")
    if verdict == "fail":
        if kind == "keyframe":
            _reject_keyframe(store, row)
        elif kind == "clip":
            _reject_clip(store, row)
        elif kind == "shot_split":
            from . import service_shot_split as shot_split

            shot_split.on_gate_outcome(store, row, "fail")
    elif verdict == "pass":
        if kind == "keyframe":
            _approve_keyframe(store, row)
        elif kind == "clip":
            _approve_clip(store, row)
        elif kind == "shot_split":
            from . import service_shot_split as shot_split

            shot_split.on_gate_outcome(store, row, "pass")


def anchor_bias(store, judge: str) -> float | None:
    """Độ lệch hệ thống của `judge` so với bộ mẫu chuẩn (dương = rộng tay).

    Trả None nếu judge chưa chấm đủ `ANCHOR_MIN` mẫu — chưa đủ tin cậy để hiệu
    chỉnh. Với 1–2 muse online, đây là thứ duy nhất bù được việc không có đủ
    ba judge độc lập: muse-01 TB 75 còn muse-04 TB 92, lệch 17 điểm.
    """
    try:
        rows = store.query(
            "SELECT a.score, s.total, s.hard_fail FROM gate_anchor_scores s "
            "JOIN gate_anchors a ON a.anchor_id = s.anchor_id WHERE s.judge=?",
            (judge,),
        )
    except Exception:  # noqa: BLE001 — bảng chưa có thì coi như chưa hiệu chỉnh
        return None
    if len(rows) < ANCHOR_MIN:
        return None
    diffs = [int(r["total"]) - int(r["score"]) for r in rows]
    return sum(diffs) / len(diffs)


def _calibrated_total(store, score_row: dict[str, Any]) -> int:
    """Điểm của một phiếu sau khi trừ độ lệch hệ thống của judge."""
    total = int(score_row["total"])
    if int(score_row["hard_fail"]):
        return 0
    bias = anchor_bias(store, str(score_row["judge"]))
    if bias is None:
        return total
    return max(0, min(100, int(round(total - bias))))


# Một phiếu `hard_fail` đơn lẻ KHÔNG đủ để cho 0 điểm. Bộ hiệu chuẩn 2026-12-17
# (docs/CALIBRATION_2026-12-17.md): cả 5 mẫu "thấp" đều chết vì 1–2 phiếu
# hard_fail trong khi phiếu còn lại cho 68–89, soi lại thì không mẫu nào
# hard_fail thật. Cần >= 2 phiếu cùng kết luận mới loại artefact; phiếu lẻ bị
# bỏ khỏi phép trung bình (điểm các chiều của nó là 0, không dùng được).
HARD_FAIL_QUORUM = 2


def _effective_totals(store, scores: list[dict[str, Any]]) -> tuple[list[int], bool]:
    """(điểm các phiếu sau hiệu chỉnh, hard_fail đã đủ phiếu chưa)."""
    hf = [s for s in scores if int(s.get("hard_fail") or 0)]
    if len(hf) >= HARD_FAIL_QUORUM:
        return [0] * len(scores), True
    clean = [s for s in scores if not int(s.get("hard_fail") or 0)]
    return [_calibrated_total(store, s) for s in clean], False


def _anchor_meta(store, judge: str) -> dict[str, Any]:
    try:
        return dict(store.query_one(
            "SELECT * FROM gate_anchor_meta WHERE judge=?", (judge,)) or {})
    except Exception:  # noqa: BLE001
        return {}


def _refresh_scored_count(store, judge: str, started_at: float) -> int:
    row = store.query_one(
        "SELECT COUNT(*) AS n FROM gate_anchor_scores WHERE judge=? AND created_at >= ?",
        (judge, float(started_at)),
    ) or {}
    return int(row.get("n") or 0)


def needs_calibration(store, judge: str) -> bool:
    """Judge cần chấm (lại) anchor: chưa đủ ANCHOR_MIN mẫu, hoặc đã quá 40 phiếu
    kể từ lần chấm anchor gần nhất (P0-6 — định kỳ 40 phiếu / 3 anchor).

    Chu kỳ refresh được ghi vào `gate_anchor_meta.refresh_started_at` để đủ 3
    anchor mới tắt cờ — nếu chỉ so mốc thời gian anchor gần nhất, chấm xong 1
    anchor là 2 anchor còn lại biến mất khỏi hàng đợi (review 2026-12-20).
    """
    try:
        row = store.query_one(
            "SELECT COUNT(*) AS n, MAX(created_at) AS t FROM gate_anchor_scores WHERE judge=?",
            (judge,),
        ) or {}
        n_anchor = int(row.get("n") or 0)
        if n_anchor < ANCHOR_MIN:
            return True
        meta = _anchor_meta(store, judge)
        started = float(meta.get("refresh_started_at") or 0.0)
        if started > 0:
            return _refresh_scored_count(store, judge, started) < CALIBRATION_REFRESH_ANCHORS
        t_last = float(row.get("t") or 0.0)
        n_scores = store.query_one(
            "SELECT COUNT(*) AS n FROM blind_gate_scores WHERE judge=? AND created_at > ?",
            (judge, t_last),
        )["n"]
        if int(n_scores or 0) >= CALIBRATION_REFRESH_EVERY:
            store.execute(
                "INSERT INTO gate_anchor_meta (judge, refresh_started_at) VALUES (?,?) "
                "ON CONFLICT(judge) DO UPDATE SET refresh_started_at=excluded.refresh_started_at",
                (judge, time.time()),
            )
            return True
        return False
    except Exception:  # noqa: BLE001
        return True


def next_anchors(store, judge: str) -> list[dict[str, Any]]:
    """Các mẫu chuẩn judge này chưa chấm; nếu đã chấm hết mà đến kỳ refresh →
    trả đúng số anchor còn thiếu của chu kỳ (3 mẫu, ưu tiên anchor fail/hard_fail)."""
    _ensure(store)
    rows = store.query(
        "SELECT a.anchor_id, a.n, a.task_id, a.note FROM gate_anchors a "
        "WHERE NOT EXISTS (SELECT 1 FROM gate_anchor_scores s "
        "WHERE s.judge=? AND s.anchor_id=a.anchor_id) ORDER BY a.n", (judge,))
    if rows:
        return [dict(r) for r in rows]
    if not needs_calibration(store, judge):
        return []
    meta = _anchor_meta(store, judge)
    started = float(meta.get("refresh_started_at") or 0.0)
    recent: set[str] = set()
    if started > 0:
        recent = {
            str(r["anchor_id"]) for r in store.query(
                "SELECT anchor_id FROM gate_anchor_scores WHERE judge=? AND created_at >= ?",
                (judge, started),
            )
        }
    remaining = CALIBRATION_REFRESH_ANCHORS - len(recent)
    if remaining <= 0:
        return []
    all_rows = store.query(
        "SELECT a.anchor_id, a.n, a.task_id, a.note FROM gate_anchors a "
        "ORDER BY a.hard_fail DESC, a.score ASC, a.n ASC"
    )
    out: list[dict[str, Any]] = []
    for r in all_rows:
        if str(r["anchor_id"]) in recent:
            continue
        out.append(dict(r))
        if len(out) >= remaining:
            break
    return out


def submit_anchor_score(store, judge: str, anchor_id: str,
                        body: dict[str, Any]) -> dict[str, Any]:
    """Judge chấm một mẫu chuẩn. Chỉ lưu điểm — không đụng task/board."""
    _ensure(store)
    anchor = store.query_one(
        "SELECT * FROM gate_anchors WHERE anchor_id=?", (anchor_id,))
    if not anchor:
        raise GateError(404, "Không có mẫu chuẩn này", "anchor_not_found")
    dims: dict[str, int] = {}
    for key, cap in DIMENSIONS.items():
        raw = body.get(key)
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise GateError(422, f"Thiếu điểm {key}", "invalid_score")
        value = int(raw)
        if value < 0 or value > cap:
            raise GateError(422, f"{key} phải nằm trong 0..{cap}", "invalid_score")
        dims[key] = value
    hard_fail = bool(body.get("hard_fail"))
    total = 0 if hard_fail else sum(dims.values())
    store.execute(
        "INSERT INTO gate_anchor_scores (judge,anchor_id,total,hard_fail,created_at) "
        "VALUES (?,?,?,?,?) ON CONFLICT(judge,anchor_id) DO UPDATE SET "
        "total=excluded.total, hard_fail=excluded.hard_fail, created_at=excluded.created_at",
        (judge, anchor_id, total, 1 if hard_fail else 0, time.time()))
    meta = _anchor_meta(store, judge)
    started = float(meta.get("refresh_started_at") or 0.0)
    if started > 0 and _refresh_scored_count(store, judge, started) >= CALIBRATION_REFRESH_ANCHORS:
        store.execute(
            "INSERT INTO gate_anchor_meta (judge, calibrated_at, refresh_started_at) "
            "VALUES (?,?,NULL) ON CONFLICT(judge) DO UPDATE SET "
            "calibrated_at=excluded.calibrated_at, refresh_started_at=NULL",
            (judge, time.time()),
        )
    bias = anchor_bias(store, judge)
    done = store.query_one(
        "SELECT COUNT(*) n FROM gate_anchor_scores WHERE judge=?", (judge,))["n"]
    return {"ok": True, "anchor_id": anchor_id, "total": total,
            "scored": int(done), "bias": round(bias, 2) if bias is not None else None}


def anchor_summary(store) -> list[dict[str, Any]]:
    """Bảng hiệu chỉnh: mỗi judge chấm được mấy mẫu, lệch bao nhiêu."""
    _ensure(store)
    judges = [r["judge"] for r in store.query(
        "SELECT DISTINCT judge FROM gate_anchor_scores ORDER BY judge")]
    total_anchors = store.query_one("SELECT COUNT(*) n FROM gate_anchors")["n"]
    out = []
    for j in judges:
        rows = store.query(
            "SELECT a.score, s.total, s.created_at FROM gate_anchor_scores s "
            "JOIN gate_anchors a ON a.anchor_id=s.anchor_id WHERE s.judge=?", (j,))
        bias = anchor_bias(store, j)
        last_at = max((float(r.get("created_at") or 0) for r in rows), default=0.0)
        out.append({
            "judge": j,
            "anchors_scored": len(rows),
            "anchors_total": int(total_anchors),
            "bias": round(bias, 2) if bias is not None else None,
            "calibrated": bias is not None,
            "last_calibrated_at": last_at or None,
            "needs_calibration": needs_calibration(store, j),
        })
    return out


def override_stats(store, days: int = 30) -> dict[str, Any]:
    """Đếm số lần owner phải chốt tay task cổng (thay vì để judge quyết).

    Tỉ lệ cao = cổng đang sai (hoặc thiếu judge), không phải muse sai.
    """
    _ensure(store)
    days = max(1, min(365, int(days)))
    cutoff = time.time() - days * 86400
    try:
        overrides = store.query_one(
            "SELECT COUNT(*) n FROM events WHERE type='gate.override' AND at >= ?",
            (cutoff,))["n"]
        recent = store.query(
            "SELECT actor, at, payload_json FROM events WHERE type='gate.override' "
            "AND at >= ? ORDER BY at DESC LIMIT 20", (cutoff,))
    except Exception:  # noqa: BLE001 — bảng events có thể chưa có
        overrides, recent = 0, []
    closed = store.query_one(
        "SELECT COUNT(*) n FROM blind_gate_tasks WHERE status IN ('passed','failed') "
        "AND created_at >= ?", (cutoff,))["n"]
    return {
        "days": days,
        "overrides": int(overrides),
        "tasks_closed": int(closed),
        "rate": round(overrides / closed, 3) if closed else 0.0,
        "recent": [dict(r) for r in recent],
    }


def _recompute(store, task_id: str) -> None:
    row = store.query_one("SELECT * FROM blind_gate_tasks WHERE task_id=?", (task_id,))
    if not row or row["status"] != "open":
        return
    scores = store.query(
        "SELECT judge, total, hard_fail, hard_fail_reason FROM blind_gate_scores WHERE task_id=?",
        (task_id,),
    )
    need = int(row["need_judges"])
    hf_count = sum(1 for s in scores if int(s.get("hard_fail") or 0))
    totals, hf_confirmed = _effective_totals(store, scores)
    need_score = int(row["threshold"] or PASS_THRESHOLD)

    # Veto chuyển động: 1 phiếu STATIC/KEN BURNS là loại ngay, không chờ quorum.
    if row.get("artifact_kind") != "shot_split" and any(
        int(s.get("hard_fail") or 0) and is_motion_veto_reason(s.get("hard_fail_reason"))
        for s in scores
    ):
        store.execute(
            "UPDATE blind_gate_tasks SET status='failed', final_score=0, final_verdict='fail' "
            "WHERE task_id=? AND status='open'",
            (task_id,),
        )
        _apply_task_outcome(store, row, "fail")
        return

    if hf_confirmed:
        # 2 phiếu hard_fail là đủ để loại ngay, khỏi chờ phiếu thứ ba.
        store.execute(
            "UPDATE blind_gate_tasks SET status='failed', final_score=0, final_verdict='fail' "
            "WHERE task_id=? AND status='open'",
            (task_id,),
        )
        _apply_task_outcome(store, row, "fail")
        return

    if row.get("artifact_kind") == "shot_split":
        from . import service_shot_split as shot_split

        if shot_split.should_wait_for_expanded_quorum(store, row, len(scores)):
            return
    elif len(scores) < need:
        # Early Fail Closure (Component 5 — bật cho Pipeline v2):
        # Từ 2 phiếu trở lên, nếu kể cả các phiếu còn lại đều cho 100 mà trung
        # bình vẫn < threshold → chốt fail ngay lập tức.
        if len(scores) >= 2 and _item_pipeline_version(store, row["item_id"]) >= 2:
            clean_expected = max(1, need - hf_count)
            remaining = max(0, clean_expected - len(totals))
            max_possible = round((sum(totals) + 100 * remaining) / clean_expected)
            if max_possible < need_score:
                early_avg = round(sum(totals) / len(totals)) if totals else 0
                store.execute(
                    "UPDATE blind_gate_tasks SET status='failed', final_score=?, final_verdict='fail' "
                    "WHERE task_id=? AND status='open'",
                    (early_avg, task_id),
                )
                _apply_task_outcome(store, row, "fail")
        return

    final = round(sum(totals) / len(totals)) if totals else 0
    verdict = "pass" if final >= need_score else "fail"
    status = "passed" if verdict == "pass" else "failed"
    store.execute(
        "UPDATE blind_gate_tasks SET status=?, final_score=?, final_verdict=? "
        "WHERE task_id=? AND status='open'",
        (status, final, verdict, task_id),
    )
    _apply_task_outcome(store, row, verdict)


def settle_stale_open_tasks(
    store, max_wait_sec: float | None = None, online_window_sec: float = 900.0
) -> int:
    """Dynamic Quorum Fallback + chốt sớm bằng 2 phiếu.

    - Fallback cổ điển: sau 30 phút chờ mà số muse online đủ điều kiện < 3 và
      task đã có >= 2 phiếu thì tự chốt bằng trung bình 2 phiếu.
    - Chốt sớm (mặc định 10 phút, `VIDEO_BLIND_GATE_TWO_VOTE_SETTLE_SEC`): dù
      đủ 3 muse online, task đã có >= 2 phiếu và chờ quá lâu thì chốt luôn bằng
      2 phiếu — muse bận việc khác không được làm cả dây chuyền kẹt theo.
    """
    _ensure(store)
    wait_sec = (
        float(max_wait_sec)
        if max_wait_sec is not None
        else float(os.environ.get("VIDEO_BLIND_GATE_QUORUM_FALLBACK_SEC", "1800") or 1800)
    )
    two_vote_sec = float(
        os.environ.get("VIDEO_BLIND_GATE_TWO_VOTE_SETTLE_SEC", "600") or 0)
    now_ts = time.time()
    cutoff_task = now_ts - min(wait_sec, two_vote_sec if two_vote_sec > 0 else wait_sec)
    cutoff_presence = now_ts - online_window_sec

    try:
        pres_rows = store.query(
            "SELECT DISTINCT identity FROM muse_presence WHERE last_seen >= ?",
            (cutoff_presence,),
        )
    except Exception:
        return 0

    online_identities = {str(r["identity"]) for r in pres_rows if r.get("identity")}
    if not online_identities:
        return 0

    from . import service_shot_split as _ss

    cutoff_split = now_ts - _ss.SPLIT_EXPAND_WINDOW_SEC
    open_rows = store.query(
        "SELECT * FROM blind_gate_tasks WHERE status='open' "
        "AND (created_at <= ? OR (artifact_kind='shot_split' AND created_at <= ?))",
        (cutoff_task, cutoff_split),
    )
    settled = 0
    for row in open_rows:
        need = int(row.get("need_judges") or DEFAULT_JUDGES)
        gen = (_artifact_author(store, row) or "").strip()
        eligible_online = [m for m in online_identities if m != gen]
        scores = store.query(
            "SELECT judge, total, hard_fail FROM blind_gate_scores WHERE task_id=?",
            (row["task_id"],)
        )
        age = now_ts - float(row["created_at"])
        if row.get("artifact_kind") == "shot_split":
            from . import service_shot_split as shot_split

            if shot_split.should_wait_for_expanded_quorum(store, row, len(scores), now_ts=now_ts):
                continue
        else:
            enough_online = len(eligible_online) >= need
            if enough_online and not (
                two_vote_sec > 0 and age >= two_vote_sec and len(scores) >= 2
            ):
                continue
            min_votes = 1 if len(eligible_online) <= 1 else 2
            if len(scores) < min_votes:
                continue
        totals, _hf_confirmed = _effective_totals(store, scores)
        final = round(sum(totals) / len(totals)) if totals else 0
        need_score = int(row.get("threshold") or PASS_THRESHOLD)
        verdict = "pass" if final >= need_score else "fail"
        # 1 phiếu không bao giờ đủ chốt PASS: quorum fallback chỉ để gỡ kẹt
        # (đóng fail khi hết judge), không phải cửa sau cho artefact chỉ có
        # một người chấm. Sự cố itm_19f110182664: KF3 94 / KF4 93 / KF5 92,93 /
        # clip 3 94 đều pass bằng 1 phiếu duy nhất.
        if len(totals) < 2 and verdict == "pass":
            continue
        status = "passed" if verdict == "pass" else "failed"
        ok = store.cas_update(
            "UPDATE blind_gate_tasks SET status=?, final_score=?, final_verdict=? "
            "WHERE task_id=? AND status='open'",
            (status, final, verdict, row["task_id"]),
        )
        if ok:
            _apply_task_outcome(store, row, verdict)
            settled += 1
    return settled


def submit_score(store, task_id: str, judge: str, body: dict[str, Any]) -> dict[str, Any]:
    _ensure(store)
    row = store.query_one("SELECT * FROM blind_gate_tasks WHERE task_id=?", (task_id,))
    if not row:
        raise GateError(404, "Không tìm thấy task", "task_not_found")
    if row["status"] != "open":
        raise GateError(409, "Task đã đóng", "task_closed")
    if _artifact_author(store, row) == judge:
        raise GateError(403, "Không được chấm artefact do chính mình tạo", "self_judge_forbidden")
    exists = store.query_one(
        "SELECT 1 FROM blind_gate_scores WHERE task_id=? AND judge=?", (task_id, judge)
    )
    if exists:
        raise GateError(409, "Judge này đã chấm task", "already_scored")

    kind = str(row.get("artifact_kind") or "")
    dims: dict[str, int] = {}
    if kind == "shot_split":
        from . import service_shot_split as shot_split

        split_vals: dict[str, int] = {}
        for key, cap in shot_split.SPLIT_DIMENSIONS.items():
            raw = body.get(key)
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                raise GateError(422, f"Thiếu điểm {key}", "invalid_score")
            value = int(raw)
            if value < 0 or value > cap:
                raise GateError(422, f"{key} phải nằm trong 0..{cap}", "invalid_score")
            split_vals[key] = value
        # Map 4 split dimensions onto existing integer columns (zero DDL migration).
        dims = {
            "fidelity": split_vals["pacing"],
            "specificity": split_vals["boundary_integrity"],
            "continuity": split_vals["i2v_visualizability"],
            "readability": split_vals["reuse_accuracy"],
            "craft": 0,
        }
    else:
        for key, cap in DIMENSIONS.items():
            raw = body.get(key)
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                raise GateError(422, f"Thiếu điểm {key}", "invalid_score")
            value = int(raw)
            if value < 0 or value > cap:
                raise GateError(422, f"{key} phải nằm trong 0..{cap}", "invalid_score")
            dims[key] = value

    evidence = str(body.get("evidence") or "").strip()
    if len(evidence) < 5:
        raise GateError(422, "Cần evidence cụ thể (cái nhìn thấy vs cụm từ trong thoại)", "invalid_score")

    hard_fail = bool(body.get("hard_fail"))
    reason = str(body.get("hard_fail_reason") or "").strip()
    fix_instruction = str(body.get("fix_instruction") or "").strip() or None
    style_verdict = str(body.get("style_verdict") or "").strip().lower() or None
    if STYLE_GATE_V2 and kind in {"keyframe", "clip"}:
        if style_verdict not in STYLE_VERDICTS:
            raise GateError(
                422,
                "Thiếu/sai `style_verdict` — gửi 'matte' | 'photoreal-leaning' | 'unclear' "
                "khi chấm keyframe/clip (so với style_profile của show).",
                "style_verdict_required",
            )
    if hard_fail and not reason:
        raise GateError(422, "Hard fail phải kèm hard_fail_reason", "invalid_score")
    if hard_fail:
        dims = {k: 0 for k in DIMENSIONS}
    elif style_verdict == "photoreal-leaning":
        dims["continuity"] = min(int(dims["continuity"]), PHOTOREAL_CONTINUITY_CAP)

    total = sum(dims.values())
    if (not hard_fail) and style_verdict == "photoreal-leaning":
        # D9 acceptance: 0 shot photoreal-leaning lọt green. Với cap continuity=12
        # các chiều khác tối đa 80 → tổng tối đa 92 = ngưỡng pass; chặn trần 91
        # để artefact lệch chất liệu rõ không bao giờ pass (vẫn không hard_fail).
        total = min(total, PASS_THRESHOLD - 1)
    need_score = int(row["threshold"] or PASS_THRESHOLD)
    verdict = "pass" if total >= need_score else ("weak" if total >= need_score - 15 else "fail")
    if hard_fail:
        verdict = "fail"

    # Không có fix_instruction thì lượt regen sau không biết sửa gì — đúng lỗi
    # đã thấy trên prod: 336/784 task fail không kèm một dòng chỉ dẫn nào, muse
    # chỉ còn "last_gate_feedback" rỗng và vẽ lại y nguyên. Chặn ở cửa nộp.
    if (hard_fail or total < need_score) and (not fix_instruction or len(fix_instruction) < 25):
        raise GateError(
            422,
            "Điểm dưới ngưỡng (hoặc hard_fail) phải kèm `fix_instruction` >= 25 ký tự: "
            "lỗi cụ thể ở đâu và sửa thế nào cho lượt sau.",
            "fix_instruction_required",
        )

    store.execute(
        "INSERT INTO blind_gate_scores (id,task_id,judge,fidelity,specificity,continuity,"
        "readability,craft,hard_fail,hard_fail_reason,total,verdict,evidence,fix_instruction,"
        "style_verdict,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "bgs_" + uuid.uuid4().hex[:12], task_id, judge,
            dims["fidelity"], dims["specificity"], dims["continuity"],
            dims["readability"], dims["craft"],
            1 if hard_fail else 0, reason or None, total, verdict, evidence,
            fix_instruction, style_verdict, time.time(),
        ),
    )
    # Hard fail cần >= HARD_FAIL_QUORUM phiếu: một phiếu lẻ chỉ là ý kiến, không
    # phải phán quyết (bộ hiệu chuẩn 2026-12-17: 6/6 phiếu hard_fail cũ đều sai).
    # `_recompute` lo việc loại artefact khi đủ phiếu — một đường duy nhất.
    _recompute(store, task_id)
    task = store.query_one("SELECT * FROM blind_gate_tasks WHERE task_id=?", (task_id,))
    count = store.query_one(
        "SELECT COUNT(*) AS n FROM blind_gate_scores WHERE task_id=?", (task_id,)
    )["n"]
    # Không trả điểm judge khác cho judge hiện tại — giữ mù.
    return {
        "ok": True,
        "task_id": task_id,
        "received": {"total": total, "verdict": verdict, "style_verdict": style_verdict},
        "judges_submitted": count,
        "need_judges": task["need_judges"],
        "status": task["status"],
    }


def result(store, task_id: str) -> dict[str, Any]:
    _ensure(store)
    row = store.query_one("SELECT * FROM blind_gate_tasks WHERE task_id=?", (task_id,))
    if not row:
        raise GateError(404, "Không tìm thấy task", "task_not_found")
    scores = store.query(
        "SELECT judge,fidelity,specificity,continuity,readability,craft,hard_fail,"
        "hard_fail_reason,total,verdict,evidence,fix_instruction,created_at "
        "FROM blind_gate_scores WHERE task_id=? ORDER BY created_at",
        (task_id,),
    )
    return {
        "task_id": task_id,
        "item_id": row["item_id"],
        "artifact_kind": row["artifact_kind"],
        "artifact_seq": row["artifact_seq"],
        "generator": row["generator"],
        "narration": row["narration"],
        "must_show": _loads(row["must_show_json"]),
        "must_not_show": _loads(row["must_not_show_json"]),
        "reference_ids": _loads(row.get("reference_ids_json")),
        "rubric": row["rubric"],
        "threshold": int(row.get("threshold") or PASS_THRESHOLD),
        "status": row["status"],
        "need_judges": row["need_judges"],
        "final_score": row["final_score"],
        "final_verdict": row["final_verdict"],
        "scores": scores,
    }


def list_tasks(store) -> list[dict[str, Any]]:
    _ensure(store)
    rows = store.query("SELECT task_id FROM blind_gate_tasks ORDER BY created_at DESC")
    return [result(store, r["task_id"]) for r in rows]


def close_task(store, task_id: str, verdict: str, actor: str) -> dict[str, Any]:
    """Owner chốt tay khi đã đủ phiếu nhưng judge không chạy tiếp.

    Không cho phép đổi verdict pass nếu trung bình thực tế < ngưỡng — tránh owner lách luật.
    """
    _ensure(store)
    if verdict not in {"pass", "fail"}:
        raise GateError(422, "verdict phải là pass|fail", "invalid_verdict")
    row = store.query_one("SELECT * FROM blind_gate_tasks WHERE task_id=?", (task_id,))
    if not row:
        raise GateError(404, "Không tìm thấy task", "task_not_found")
    scores = store.query("SELECT total FROM blind_gate_scores WHERE task_id=?", (task_id,))
    if not scores:
        raise GateError(409, "Chưa có phiếu nào để chốt", "no_scores")
    actual_avg = round(sum(int(s["total"]) for s in scores) / len(scores))
    need_score = int(row["threshold"] or PASS_THRESHOLD)
    if verdict == "pass" and actual_avg < need_score:
        raise GateError(422, f"trung bình thực tế {actual_avg} < {need_score} — không thể chốt pass",
                        "verdict_conflict")
    final = actual_avg if verdict == "pass" else (row["final_score"] if row["final_score"] is not None else actual_avg)
    store.execute(
        "UPDATE blind_gate_tasks SET status=?, final_score=?, final_verdict=? WHERE task_id=?",
        ("passed" if verdict == "pass" else "failed", final, verdict, task_id),
    )
    # Ghi lại việc owner chốt tay: đây là thước đo "cổng có đang đúng không".
    # Tỉ lệ override cao = cổng sai (hoặc thiếu judge), không phải muse sai.
    try:
        store.execute(
            "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) "
            "VALUES (?,?,?,?,?,?,?)",
            ("evt_" + uuid.uuid4().hex[:12], row.get("item_id"), None, "gate.override",
             actor,
             json.dumps({"task_id": task_id, "verdict": verdict,
                         "actual_avg": actual_avg, "threshold": need_score,
                         "prior_status": row.get("status"),
                         "artifact_kind": row.get("artifact_kind")}),
             time.time()))
    except Exception:  # noqa: BLE001 — ghi log không được làm hỏng việc chốt
        pass
    _apply_task_outcome(store, row, verdict)
    res = result(store, task_id)
    res["closed_by"] = actor
    return res


def _seqs_for_shot(store, item_id: str, shot_index: int, kind: str) -> set[int]:
    """Resolve artifact_seq values associated with `shot_index` for `keyframe` or `clip`."""
    idx = int(shot_index)
    seqs: set[int] = {idx}
    if kind == "keyframe":
        rows = store.query(
            "SELECT seq_num FROM todo_images WHERE item_id=? AND kind='keyframe' AND shot_index=?",
            (item_id, idx),
        )
        for r in rows:
            if r.get("seq_num") is not None:
                seqs.add(int(r["seq_num"]))
    elif kind == "clip":
        rows = store.query(
            "SELECT seq_num, covered_shot_indexes FROM todo_videos WHERE item_id=?",
            (item_id,),
        )
        for r in rows:
            if r.get("seq_num") is None:
                continue
            try:
                cov = [int(x) for x in json.loads(r.get("covered_shot_indexes") or "[]")]
            except (TypeError, ValueError):
                cov = []
            if idx in cov:
                seqs.add(int(r["seq_num"]))
    return seqs


def latest_failed_feedback(
    store,
    item_id: str,
    shot_index: int,
    artifact_kind: str | None = None,
) -> dict[str, Any] | None:
    """Return anonymized feedback from judges below threshold on the latest failed gate task.

    Covers both `keyframe` and `clip` tasks, plus the latest `keyframe_reviews` reject if any.
    """
    _ensure(store)
    idx = int(shot_index)
    kinds = [artifact_kind] if artifact_kind in {"keyframe", "clip"} else ["keyframe", "clip"]

    candidates: list[dict[str, Any]] = []
    for k in kinds:
        seqs = sorted(_seqs_for_shot(store, item_id, idx, k))
        if not seqs:
            continue
        ph = ",".join("?" for _ in seqs)
        row = store.query_one(
            f"SELECT * FROM blind_gate_tasks WHERE item_id=? AND artifact_kind=? "
            f"AND status='failed' AND artifact_seq IN ({ph}) "
            f"ORDER BY created_at DESC LIMIT 1",
            (item_id, k, *seqs),
        )
        if row:
            candidates.append(row)

    candidates.sort(key=lambda r: float(r.get("created_at") or 0), reverse=True)
    task = candidates[0] if candidates else None

    kf_reject = None
    if artifact_kind in (None, "keyframe"):
        rev = store.query_one(
            "SELECT defect_code, reason FROM keyframe_reviews "
            "WHERE item_id=? AND shot_index=? AND verdict='reject' "
            "ORDER BY created_at DESC LIMIT 1",
            (item_id, idx),
        )
        if rev:
            kf_reject = {
                "defect_code": rev.get("defect_code"),
                "reason": rev.get("reason"),
            }

    critiques: list[dict[str, Any]] = []
    minor_notes: list[dict[str, Any]] = []
    weak_dimensions: list[dict[str, Any]] = []
    threshold = PASS_THRESHOLD
    if task:
        threshold = int(task.get("threshold") or PASS_THRESHOLD)
        scores = store.query(
            "SELECT fidelity,specificity,continuity,readability,craft,"
            "hard_fail,hard_fail_reason,total,verdict,evidence,fix_instruction "
            "FROM blind_gate_scores WHERE task_id=? ORDER BY total ASC, created_at ASC",
            (task["task_id"],),
        )
        below = [
            s for s in scores
            if int(s["total"]) < threshold or int(s["hard_fail"]) == 1
        ]
        for s in below:
            critiques.append({
                "total": int(s["total"]),
                "hard_fail": bool(s["hard_fail"]),
                "hard_fail_reason": s.get("hard_fail_reason"),
                "evidence": s.get("evidence"),
                "fix_instruction": s.get("fix_instruction"),
                "dims": {dim: int(s[dim]) for dim in DIMENSIONS},
            })
        if below:
            for dim, cap in DIMENSIONS.items():
                avg_dim = sum(int(s[dim]) for s in below) / len(below)
                ratio = avg_dim / cap
                if ratio < 0.90:
                    weak_dimensions.append({
                        "dimension": dim,
                        "avg": round(avg_dim, 1),
                        "max": cap,
                        "ratio": round(ratio, 2),
                    })
            weak_dimensions.sort(key=lambda d: d["ratio"])
        # Góp ý của phiếu ĐẠT (total >= ngưỡng, không hard_fail) trước đây bị
        # bỏ: hàm chỉ trả phiếu dưới chuẩn, nên các góp ý nhỏ ("đừng để mặt
        # cười", "giữ tay bám ray lâu hơn") không bao giờ tới lượt gen sau.
        # Trả riêng ở `minor_notes` để muse thấy mà không làm nhiễu critiques.
        for s in scores:
            if (int(s["hard_fail"]) == 0 and int(s["total"]) >= threshold
                    and (s.get("fix_instruction") or "").strip()):
                minor_notes.append({
                    "total": int(s["total"]),
                    "fix_instruction": s.get("fix_instruction"),
                })

    if not critiques and not kf_reject:
        return None

    return {
        "task_id": task["task_id"] if task else None,
        "artifact_kind": task["artifact_kind"] if task else (artifact_kind or "keyframe"),
        "final_score": task.get("final_score") if task else None,
        "threshold": threshold,
        "weak_dimensions": weak_dimensions,
        "critiques": critiques,
        "minor_notes": minor_notes,
        "keyframe_review_reject": kf_reject,
    }


def judge_stats(store, days: int = 7) -> dict[str, Any]:
    """Telemetry đo độ lệch (peer_bias) và hiệu chỉnh giữa các giám khảo.

    Kèm `weeks`: điểm trung bình từng tuần của mỗi judge + cờ `drift`. Cửa sổ
    `days` cho biết hôm nay ai lệch; `weeks` cho biết có ai đang TRÔI — thứ mà
    một ảnh chụp không thấy được. Gộp theo tuần chứ không theo ngày vì 3 muse
    chạy ~100 phiếu/ngày chia cho 10 judge thì ô ngày quá mỏng, toàn nhiễu.
    """
    _ensure(store)
    days = max(1, min(365, int(days)))
    cutoff = time.time() - days * 86400
    rows = store.query(
        "SELECT task_id, judge, total, hard_fail, created_at "
        "FROM blind_gate_scores WHERE created_at >= ? ORDER BY created_at ASC",
        (cutoff,),
    )
    by_task: dict[str, list[dict[str, Any]]] = {}
    by_judge: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_task.setdefault(r["task_id"], []).append(r)
        by_judge.setdefault(r["judge"], []).append(r)

    judges_out: list[dict[str, Any]] = []
    for judge, votes in sorted(by_judge.items()):
        n = len(votes)
        avg_score = sum(int(v["total"]) for v in votes) / n
        hard_fails = sum(1 for v in votes if int(v["hard_fail"]) == 1)
        passes_92 = sum(1 for v in votes if int(v["total"]) >= PASS_THRESHOLD)
        biases: list[float] = []
        for v in votes:
            peers = [int(p["total"]) for p in by_task.get(v["task_id"], []) if p["judge"] != judge]
            if peers:
                peer_mean = sum(peers) / len(peers)
                biases.append(int(v["total"]) - peer_mean)
        peer_bias = round(sum(biases) / len(biases), 2) if biases else 0.0
        flag = "ok"
        if len(biases) >= 3 and peer_bias < -8.0:
            flag = "outlier_strict"
        elif len(biases) >= 3 and peer_bias > 8.0:
            flag = "outlier_lenient"

        weeks: dict[str, list[int]] = {}
        for v in votes:
            key = time.strftime("%G-W%V", time.localtime(float(v["created_at"])))
            weeks.setdefault(key, []).append(int(v["total"]))
        week_out = [
            {
                "week": k,
                "votes": len(vs),
                "avg_score": round(sum(vs) / len(vs), 2),
                "pass_rate_92": round(sum(1 for x in vs if x >= PASS_THRESHOLD) / len(vs), 3),
            }
            for k, vs in sorted(weeks.items())
        ]
        drift_flag = "ok"
        drift_delta = 0.0
        solid = [w for w in week_out if w["votes"] >= 5]
        if len(solid) >= 3:
            last = solid[-1]["avg_score"]
            base = sum(w["avg_score"] for w in solid[:-1]) / len(solid[:-1])
            drift_delta = round(last - base, 2)
            if drift_delta <= -5.0:
                drift_flag = "drift_strict"
            elif drift_delta >= 5.0:
                drift_flag = "drift_lenient"

        judges_out.append({
            "judge": judge,
            "votes": n,
            "avg_score": round(avg_score, 2),
            "peer_bias": peer_bias,
            "hard_fail_rate": round(hard_fails / n, 3),
            "pass_rate_92": round(passes_92 / n, 3),
            "compared_tasks": len(biases),
            "flag": flag,
            "weeks": week_out,
            "drift_delta": drift_delta,
            "drift_flag": drift_flag,
        })
    judges_out.sort(key=lambda j: (-j["votes"], j["judge"]))
    return {"days": days, "total_votes": len(rows), "judges": judges_out}
