"""Shot Board service (C-1, C-2, C-3, C-5) — dispatch, blind review & server scoring."""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any

from . import new_id, now, service_flags
from . import service_contract as contract
from . import service_lease
from .service_items import ItemService
from . import service_cast as cast
from . import service_blind_gate as blind_gate
from . import service_keyframe as keyframe_gate
from . import service_prompt_authoring as prompt_authoring
from . import service_muse_presence as presence
from . import service_script_claim as script_claim
from .store import Store

# Bảng trừ điểm §4.2 — nguồn chân lý duy nhất trên server (C-1).
DEFECT_TABLE: dict[str, tuple[float, bool, str]] = {
    "WATERMARK": (10.0, True, "Watermark/logo cháy sẵn trong khung (logo kênh, chữ ký ©/@handle, nhãn hiệu mờ ở góc) — asset không dùng được"),
    "STATIC_PAN_ONLY": (10.0, True, "Chỉ lia máy/zoom (Ken Burns) trên ảnh tĩnh, không có animation chủ thể thật"),
    "FACE_REFLECTION": (0.4, True, "Mặt/người phản chiếu trong kính/visor"),
    "SUBJECT_OUT_OF_FRAME": (0.4, True, "Subject chính ra khỏi khung khi drift"),
    "CAMERA_WRONG_DIRECTION": (1.0, True, "Camera sai hướng"),
    "INVENTED_ACTION": (10.0, True, "Hành động bịa, trái narration"),
    "DUPLICATE_OBJECT": (0.2, False, "Vật thể bị nhân đôi"),
    "HELMET_BALL": (0.2, False, "Mũ/bóng lỗi hình dạng"),
    "COSTUME_MORPH": (0.2, False, "Trang phục biến dạng"),
    "PANEL_COUNT_MORPH": (0.2, False, "Số lượng panel/khung biến đổi"),
    "TEXT_EMERGES": (0.2, False, "Chữ lạ tự xuất hiện"),
    "DISCLOSE_ONLY": (0.0, False, "Chỉ ghi chú, không trừ điểm"),
}

# Khoảng nghỉ gợi ý cho vòng lặp reviewer khi mode=review hết việc.
REVIEW_RETRY_AFTER_SEC = 30

# -- C-7 (phạm vi thu hẹp): tier rủi ro, CHỈ để xếp thứ tự chấm ----------------
#
# Owner chốt 2026-11-27: cờ xanh luôn cần **2 phiếu pass từ 2 danh tính khác
# nhau**, tier không được hạ số phiếu ở bất kỳ mức nào. Vì thế tier không còn là
# công cụ giảm tải — nó chỉ trả lời "chấm shot nào trước". Hệ quả thiết kế:
#
# - Tier là **read-only, suy ra**, không có cột DB, không có endpoint sửa. Cho
#   sửa thì agent sẽ hạ tier để né bị soi.
# - Không đụng `_board_status`: xanh vẫn là ">= 2 pass, 0 fail".
#
# Suy camera_move: prompt thật (`service_shot_direction`) ghi rõ "static",
# "slow push-in", "slow pull-out", "handheld drift"... nên đọc chữ trong prompt
# là nguồn chính xác nhất. Prompt không nói gì về máy quay thì lấy rotation
# `index mod 5` của spec §6.1. Không suy được cả hai ⇒ None ⇒ tier **B**, tuyệt
# đối không đoán A.

# Rotation của spec §6.1: index mod len -> hướng máy quay.
# KHÔNG có "STATIC": một shot sinh ra phải có chuyển động thật. Shot cũ đã
# ghi "Camera: static" trong visual_prompt vẫn được đọc đúng là STATIC (nhánh
# `_STATIC_RE` bên dưới) — chỉ các shot sinh MỚI mới không rơi vào static nữa.
CAMERA_ROTATION = ("push-in", "drift-left", "drift-right", "pull-out")

TIER_RANK = {"A": 0, "B": 1, "C": 2}

_MOVING_RE = re.compile(
    r"\b(push[- ]?in|pull[- ]?out|push[- ]?out|pull[- ]?in|zoom(?:ing)?|dolly|"
    r"truck(?:ing)?|pan(?:ning)?|tilt(?:ing)?|orbit(?:ing)?|tracking|track|"
    r"crane|handheld|drift(?:ing)?|rack focus|whip)\b",
    re.I,
)
_STATIC_RE = re.compile(
    r"\b(static|locked[- ]off|fixed camera|no camera movement|still frame)\b", re.I
)
_PERSON_RE = re.compile(
    r"\b(man|men|woman|women|person|people|human|astronaut|cosmonaut|cosmonauts|"
    r"commander|engineer|pilot|scientist|technician|face|faces|hand|hands|"
    r"arm|arms|finger|fingers|silhouette|crew)\b",
    re.I,
)
_GLASS_RE = re.compile(
    r"\b(reflect|reflects|reflection|reflections|reflective|glass|mirror|visor|"
    r"window|windowpane)\b",
    re.I,
)
_TEXT_RE = re.compile(
    r"\b(text|letters?|words?|numbers?|digits?|label|labels|readout|readable|"
    r"signage|sign|inscription|gauge|dial|caption|ticker)\b",
    re.I,
)
_MECHANICAL_RE = re.compile(
    r"\b(panel|panels|module|modules|truss|solar array|antenna|radiator|"
    r"engine|engines|thruster|thrusters|bolt|bolts|pipe|pipes|valve|valves|"
    r"gear|gears|piston|turbine|cable|cables|hatch|airlock|docking port|grid|"
    r"strut|beam|bracket|hose|nozzle|tank)\b",
    re.I,
)
_DIGIT_RE = re.compile(r"\d")
# "no person in frame", "without a face", "no readable label": prompt nói KHÔNG
# có thứ đó thì không phải là rủi ro có thứ đó. Bản cũ khớp chuỗi con nên một
# prompt đúng ("object-only, no hands") vẫn bị xếp tier A vì chữ "hands".
_NEGATED_RE = re.compile(
    r"\b(?:no|not|none|without|never|zero|free of|absent)\b[^.;:]{0,22}$", re.I
)


def _mentions(text: str, pattern: re.Pattern) -> bool:
    """Có nhắc tới mẫu này mà không bị phủ định ngay trước không."""
    for m in pattern.finditer(text):
        before = text[max(0, m.start() - 28):m.start()]
        if _NEGATED_RE.search(before):
            continue
        return True
    return False


def camera_move_for(shot: dict) -> str | None:
    """Hướng máy quay của shot (read-only, suy ra — không phải field lưu trữ).

    Trả `"STATIC"`, một nhãn chuyển động (vd `"push-in"`, `"drift"`), hoặc
    `None` khi không suy được gì (thiếu cả prompt lẫn index).

    Đọc phần THÂN prompt (`contract.shot_body`), không đọc style block: style
    block là hằng số của cả video, nó không nói gì về máy quay của shot này.
    """
    prompt = contract.shot_body(str(shot.get("visual_prompt") or ""))
    if _STATIC_RE.search(prompt):
        return "STATIC"
    moving = _MOVING_RE.search(prompt)
    if moving:
        return re.sub(r"\s+", "-", moving.group(1).lower())
    try:
        idx = int(shot.get("index_num"))
    except (TypeError, ValueError):
        return None
    if not CAMERA_ROTATION:  # pragma: no cover — bảng rỗng là lỗi cấu hình
        return None
    return CAMERA_ROTATION[idx % len(CAMERA_ROTATION)]


def derive_tier(shot: dict) -> str:
    """Tier A/B/C — mức rủi ro lỗi nặng, CHỈ dùng để xếp thứ tự chấm.

    | Tier | Điều kiện |
    |---|---|
    | A | có mặt người / kính phản chiếu / chữ hoặc số trên hình |
    | B | không có các thứ trên: chi tiết máy móc, hoặc máy quay động, hoặc không suy được gì |
    | C | STATIC, vật thể đơn, không chữ, < 3s |

    Lý do xếp A trước: theo bảng 4.2, lỗi nặng (mặt phản chiếu, sai hướng camera,
    subject ra khung) tập trung ở tier A. 385 shot không chấm cùng lúc, nên chấm
    A trước là cách duy nhất để rủi ro giảm sớm.

    Phân loại trên phần THÂN prompt (`contract.shot_body`), tuyệt đối không trên
    các khối dùng chung. Su co đo được: style block có "16:9", luật bố cục có
    "20%", khối negative có "fingers"/"text" — nên `_DIGIT_RE`/`_PERSON_RE`/
    `_TEXT_RE` khớp MỌI prompt và shot nào cũng thành tier A. Thứ tự chấm khi đó
    chỉ còn là thứ tự index, tức là mất hẳn tác dụng.
    """
    prompt = contract.shot_body(str(shot.get("visual_prompt") or ""))
    move = camera_move_for(shot)
    # Rủi ro là NỘI DUNG, không phải máy quay.
    #
    # Bản trước xếp "máy quay động ⇒ A". Điều đó đúng khi prompt còn tuỳ ý
    # "Camera: static"; từ khi `motion_prompt` được sinh bắt buộc ở khâu viết
    # script (và STATIC_PAN_ONLY là hard-fail), MỌI shot đều động ⇒ mọi shot
    # thành A và thứ tự chấm lại quay về thứ tự index. Đo trên narration ISS
    # thật: 128/128 shot tier A, cả ba tier còn lại rỗng.
    #
    # Nội dung mới là thứ cần mắt người: mặt người (trôi danh tính), kính phản
    # chiếu (lỗi gương), chữ (khung phải sạch chữ), số (phải khớp lời đọc).
    if (
        _mentions(prompt, _PERSON_RE)
        or _mentions(prompt, _GLASS_RE)
        or _mentions(prompt, _TEXT_RE)
        or _DIGIT_RE.search(prompt)
    ):
        return "A"
    if move is None:
        return "B"  # không suy được thì mặc định B — không đoán A
    if _MECHANICAL_RE.search(prompt):
        return "B"
    try:
        dur = float(shot.get("audio_end_sec") or 0.0) - float(
            shot.get("audio_start_sec") or 0.0
        )
    except (TypeError, ValueError):
        dur = 0.0
    # C chỉ dành cho shot TĨNH, vật thể đơn, ngắn: không có gì để trôi.
    if move == "STATIC" and 0.0 < dur < 3.0:
        return "C"
    return "B"


def review_sort_key(shot: dict) -> tuple[int, int, int]:
    """Khoá xếp hàng chờ chấm: priority tay > tier rủi ro > index.

    Priority đứng trước tier vì đó là ý chí của người điều phối; tier chỉ phá
    hoà giữa các shot cùng priority (mặc định 0).
    """
    return (
        -int(shot.get("priority") or 0),
        TIER_RANK[derive_tier(shot)],
        int(shot["index_num"]),
    )


def review_claim_lease_sec() -> float:
    """B1: thời hạn giữ chỗ khi dispatch nhả việc chấm. Hết lease tự trả lại hàng chờ."""
    try:
        return float(os.environ.get("VIDEO_REVIEW_CLAIM_LEASE_SEC") or 600)
    except (TypeError, ValueError):
        return 600.0


def keyframe_claim_lease_sec() -> float:
    """Thời hạn giữ chỗ khi giao việc vẽ / duyệt keyframe (mặc định 15 phút)."""
    try:
        return float(os.environ.get("VIDEO_KEYFRAME_CLAIM_LEASE_SEC") or 900)
    except (TypeError, ValueError):
        return 900.0


def gen_claim_lease_sec() -> float:
    """3c.1: thời hạn giữ chỗ khi nhận việc gen/upload (mặc định 10 phút)."""
    try:
        return float(os.environ.get("VIDEO_GEN_CLAIM_LEASE_SEC") or 600)
    except (TypeError, ValueError):
        return 600.0


def idle_claim_timeout_sec() -> float:
    """Thời gian im lặng tối đa của một muse đang giữ claim trước khi bị thu hồi."""
    try:
        return float(os.environ.get("VIDEO_IDLE_CLAIM_TIMEOUT_SEC") or 600)
    except (TypeError, ValueError):
        return 600.0


def gen_release_skip_sec() -> float:
    """Cooldown bỏ qua shot vừa tự tay nhả (DELETE /gen-claim) để tránh lặp vô hạn."""
    try:
        return float(os.environ.get("VIDEO_GEN_RELEASE_SKIP_SEC") or 900)
    except (TypeError, ValueError):
        return 900.0


def safe_identity(identity: str | None) -> str:
    """Che danh tính trước khi echo cho NGƯỜI KHÁC xem.

    Vì sao cần: `VIDEO_API_KEYS` dùng chính key làm identity (`key:scope`), nên
    một key dài `sk-...` sẽ bị in nguyên văn trong message `shot_taken` gửi cho
    muse khác — tức là lộ khoá qua thông báo lỗi. Đây là lỗi bảo mật, không phải
    lỗi thẩm mỹ: che phần giữa, vẫn đủ để người đọc biết "không phải tôi".
    """
    s = (identity or "").strip()
    if not s:
        return "(không rõ)"
    if s.startswith("sk-") or len(s) > 32:
        return f"{s[:8]}…{s[-4:]}" if len(s) > 16 else f"{s[:4]}…"
    return s


class BoardError(Exception):
    def __init__(self, status_code: int, message: str, code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def compute_score_and_verdict(
    defect_codes: list[str], pairing_ok: bool = True
) -> tuple[float, str]:
    """Server-computed score & verdict from defect_codes (§4.2 + C-1)."""
    for code in defect_codes:
        if code not in DEFECT_TABLE:
            raise BoardError(422, f"Unknown defect code: {code}", "invalid_defect_code")
    deduction = sum(DEFECT_TABLE[c][0] for c in defect_codes)
    score = round(max(0.0, min(10.0, 10.0 - deduction)), 2)
    has_fail_level = any(DEFECT_TABLE[c][1] for c in defect_codes)
    verdict = "fail" if (not pairing_ok or has_fail_level or score <= 9.5) else "pass"
    return score, verdict


def defect_codes_public() -> list[dict[str, Any]]:
    """Bảng §4.2 cho UI render checkbox — UI không được hardcode số trừ."""
    return [
        {
            "code": code,
            "deduction": deduction,
            "fail_level": fail_level,
            "description": description,
        }
        for code, (deduction, fail_level, description) in DEFECT_TABLE.items()
    ]


def _style_profile_id(style_lock_version: str | None = None) -> str:
    try:
        from .config import resolve_style_profile
        return str(resolve_style_profile(style_lock_version).get("id") or "3d_exploded")
    except Exception:  # noqa: BLE001
        return "3d_exploded"


def _style_block(style_lock_version: str | None = None) -> str:
    """Khối style đã verified — nguồn duy nhất cho mọi bước vẽ."""
    try:
        from .config import resolve_style_profile
        return str(resolve_style_profile(style_lock_version).get("style_block") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


class BoardService:
    def __init__(self, store: Store, items: ItemService) -> None:
        self.store = store
        self.items = items

    def _require_item(self, item_id: str) -> dict:
        item = self.items.get(item_id)
        if not item or item.get("status") == "deleted":
            raise KeyError(item_id)
        return item

    def _board_status(self, shot: dict) -> str:
        bs = shot.get("board_status")
        if bs:
            bs = str(bs)
        else:
            bs = "generated" if shot.get("video_hash") else "empty"
        # "green" nghĩa là "có clip đã được duyệt". Không còn clip thì không
        # thể xanh — cột `board_status` là bản ghi cũ và không tự cập nhật khi
        # clip bị xoá. Su co 2026-12-05: xoá 3 clip xong board vẫn 'green', nên
        # dispatcher trả `no_work` và không ai làm lại.
        if bs in {"green", "generated"} and not shot.get("video_hash"):
            return "empty"
        # 'pending' (do `_reject_keyframe` và cascade đặt) không nằm trong bất kỳ
        # bucket nào của dispatcher ⇒ shot vô hình, muse gọi work/next nhận
        # `no_work` trong khi vẫn còn 3 shot cần vẽ. Chuẩn hoá về 'empty'.
        if bs not in {"green", "red", "generated", "empty"}:
            return "empty"
        # "Xong" chỉ có nghĩa nếu artefact mà nó dựa vào còn tồn tại. Su co
        # 2026-12-05: keyframe shot 1/2 bị xoá, clip vẫn còn, `board_status`
        # vẫn 'green' — nên board báo xanh và không ai vẽ lại keyframe. Cổng
        # 95 không có răng không phải vì thiếu luật, mà vì board nói dối.
        item_id = shot.get("item_id")
        index_num = shot.get("index_num", shot.get("index"))
        if (item_id is not None and index_num is not None
                and bs in {"green", "generated", "approved"}
                and self._keyframe_gate_active(item_id)
                and not self._has_keyframe(item_id, index_num)):
            return "red"
        # Lệnh gen đã đổi kể từ khi keyframe được vẽ ⇒ ảnh đó không còn là
        # ảnh của lệnh hiện tại. Không hạ thì sửa prompt xong board vẫn xanh
        # bằng một artefact do câu chữ cũ sinh ra.
        if bs in {"green", "generated", "approved"} and self._keyframe_stale(shot):
            return "red"
        return bs

    @staticmethod
    def _keyframe_stale(shot: dict) -> bool:
        stored = str(shot.get("keyframe_command_hash") or "").strip()
        prompt = shot.get("visual_prompt")
        if not stored or prompt is None:
            return False
        return stored != contract.command_hash(str(prompt))

    def _keyframe_gate_active(self, item_id: str) -> bool:
        """Item này có dùng luồng keyframe không.

        Job cũ (82 shot) up clip thẳng, không có keyframe nào — không được biến
        chúng thành đỏ chỉ vì thiếu một bước chúng chưa từng đi qua.

        Cache TTL ngắn: board vẽ 82 shot thì không nên hỏi 82 lần, nhưng keyframe
        đầu tiên vừa upload phải thấy được gần như ngay.
        """
        cache = getattr(self, "_kf_active", None)
        if cache is None:
            cache = self._kf_active = {}
        hit = cache.get(item_id)
        if hit and (time.monotonic() - hit[0]) < 2.0:
            return hit[1]
        row = self.store.query_one(
            "SELECT COUNT(*) AS n FROM todo_images WHERE item_id=? AND kind='keyframe'",
            (item_id,),
        )
        val = int((row or {}).get("n") or 0) > 0
        cache[item_id] = (time.monotonic(), val)
        return val

    def _has_keyframe(self, item_id: str, shot_index: int) -> bool:
        row = self.store.query_one(
            "SELECT 1 FROM todo_images WHERE item_id=? AND kind='keyframe' "
            "AND (shot_index=? OR seq_num=?) LIMIT 1",
            (item_id, int(shot_index), int(shot_index)),
        )
        return bool(row)

    def _parse_review(self, row: dict) -> dict[str, Any]:
        codes = json.loads(row["defect_codes_json"]) if row.get("defect_codes_json") else []
        disclose = (
            json.loads(row["disclose_notes_json"])
            if row.get("disclose_notes_json")
            else []
        )
        regen_brief = (
            json.loads(row["regen_brief_json"])
            if row.get("regen_brief_json")
            else None
        )
        return {
            "id": row["id"],
            "item_id": row["item_id"],
            "shot_index": row["shot_index"],
            "video_hash": row["video_hash"],
            "video_version": row["video_version"],
            "reviewer": row["reviewer"],
            "defect_codes": codes,
            "disclose_notes": disclose,
            "note": row.get("note"),
            "pairing_ok": bool(row["pairing_ok"]),
            "score": float(row["score"]),
            "verdict": row["verdict"],
            "regen_brief": regen_brief,
            "recurring_defect": bool(row.get("recurring_defect")),
            "stale": bool(row.get("stale")),
            "created_at": row["created_at"],
        }

    def _actionable_feedback(self, item_id: str, shot_index: int) -> list[dict[str, Any]]:
        """Góp ý yêu cầu re-gen CHƯA được xử lý cho shot này.

        Chỉ các feedback có `regenerate=1`, `status='open'` và `handled_at IS NULL`
        mới đẩy vào poll. Các báo cáo UPDATE/REGRESSION ở mức item không làm
        flood dispatcher.
        """
        rows = self.store.query(
            "SELECT id,category,severity,message,original_text,suggested_text,"
            "pronunciation_hint,timestamp_sec,agent_name,created_at "
            "FROM todo_feedbacks WHERE item_id=? AND shot_index=? AND regenerate=1 "
            "AND status='open' AND handled_at IS NULL ORDER BY created_at ASC",
            (item_id, int(shot_index)),
        )
        return [dict(r) for r in rows]

    def _latest_regen_brief(self, item_id: str, shot_index: int) -> dict | None:
        row = self.store.query_one(
            "SELECT regen_brief_json FROM shot_reviews "
            "WHERE item_id=? AND shot_index=? AND verdict='fail' AND regen_brief_json IS NOT NULL "
            "ORDER BY created_at DESC LIMIT 1",
            (item_id, shot_index),
        )
        if not row or not row.get("regen_brief_json"):
            return None
        return json.loads(row["regen_brief_json"])

    def _parse_comment(self, row: dict) -> dict[str, Any]:
        return {
            "id": row["id"],
            "item_id": row["item_id"],
            "shot_index": row["shot_index"],
            "video_version": int(row.get("video_version") or 0),
            "author": row["author"],
            "body": row["body"],
            "created_at": row["created_at"],
        }

    def _comments_block(
        self,
        shot: dict,
        caller: str | None,
        privileged: bool,
        reviews: list[dict],
    ) -> dict[str, Any]:
        """Comment per-shot với visibility theo luật chấm mù C-4.

        Thread đầy đủ chỉ cho: manager/admin, người gen/upload/claimed_by
        (chính là agent quay lại gen sửa shot — đọc comment để sửa chuẩn),
        và caller đã chấm version hiện tại. Worker chưa chấm chỉ thấy số
        lượng: nội dung comment có thể hé lộ lỗi trước khi chấm, phá chấm
        mù y như scores_summary.
        """
        rows = self.store.query(
            "SELECT * FROM shot_comments WHERE item_id=? AND shot_index=? ORDER BY created_at ASC",
            (shot["item_id"], shot["index_num"]),
        )
        visible = bool(privileged) or (
            caller is not None
            and (
                caller
                in {shot.get("uploaded_by"), shot.get("declared_generator"), shot.get("claimed_by")}
                or any(r["reviewer"] == caller for r in reviews)
            )
        )
        return {
            "comments": [self._parse_comment(r) for r in rows] if visible else [],
            "comments_visible": visible,
            "comment_count": len(rows),
        }

    def _format_shot(
        self,
        shot: dict,
        include_reviews: bool = True,
        caller: str | None = None,
        privileged: bool = False,
    ) -> dict[str, Any]:
        bs = self._board_status(shot)
        exp_dur = round(
            max(0.0, float(shot.get("audio_end_sec") or 0.0) - float(shot.get("audio_start_sec") or 0.0)),
            3,
        )
        reviews: list[dict[str, Any]] = []
        scores_summary: dict[str, Any] | None = None
        comments_info: dict[str, Any] = {
            "comments": [],
            "comments_visible": False,
            "comment_count": 0,
        }
        if include_reviews and shot.get("video_hash"):
            rows = self.store.query(
                "SELECT * FROM shot_reviews "
                "WHERE item_id=? AND shot_index=? AND video_hash=? AND stale=0 "
                "ORDER BY created_at ASC",
                (shot["item_id"], shot["index_num"], shot["video_hash"]),
            )
            reviews = [self._parse_review(r) for r in rows]
            caller_reviewed = privileged or (
                caller is not None and any(r["reviewer"] == caller for r in reviews)
            )
            if caller_reviewed:
                scores_summary = {
                    "count": len(reviews),
                    "distinct_reviewers": len({r["reviewer"] for r in reviews}),
                    "pass_count": sum(1 for r in reviews if r["verdict"] == "pass"),
                    "fail_count": sum(1 for r in reviews if r["verdict"] == "fail"),
                    "scores": [r["score"] for r in reviews],
                }
            else:
                for rv in reviews:
                    rv["score"] = None
                    rv["defect_codes"] = None
                    # Danh tính người chấm cũng là thông tin chấm mù: thấy "ai
                    # chấm trước, chấm lúc nào" là đủ để a dua hoặc né người
                    # khó tính. `note` có thể hé lộ kết quả nên ẩn cùng.
                    # `verdict`/`regen_brief` vẫn để nguyên (quyết định C-4);
                    # `created_at` giữ vì không định danh được ai.
                    rv["reviewer"] = None
                    rv["note"] = None
        if include_reviews:
            comments_info = self._comments_block(shot, caller, privileged, reviews)

        regen_brief = (
            self._latest_regen_brief(shot["item_id"], shot["index_num"])
            if bs == "red"
            else None
        )
        last_gate_feedback = None
        if bs == "red":
            last_gate_feedback = blind_gate.latest_failed_feedback(
                self.store, shot["item_id"], shot["index_num"], artifact_kind="clip"
            )
        elif shot.get("keyframe_status") == "rejected":
            last_gate_feedback = blind_gate.latest_failed_feedback(
                self.store, shot["item_id"], shot["index_num"], artifact_kind="keyframe"
            )
        shot_refs = self._references_for_shot(shot["item_id"], shot["index_num"])
        # Clip phải TIẾP NỐI keyframe đã duyệt. Payload trước đây chỉ có
        # visual_prompt + references, không có URL keyframe hiện tại — muse gen
        # clip theo prompt/trí nhớ nên lệch bố cục (sự cố clip 10 shot 2
        # itm_19f110182664: keyframe panel nghiêng, clip ra panel vuông chính
        # diện + bịa số 0-60/PSI → hard_fail continuity). Trả kèm ảnh keyframe
        # để lần gen sau bám đúng khung hình.
        keyframe_block = None
        if shot.get("keyframe_asset_id"):
            kf_row = self.store.query_one(
                "SELECT seq_num, filename, sha256 FROM todo_images "
                "WHERE item_id=? AND kind='keyframe' "
                "AND (image_asset_id=? OR shot_index=?) "
                "ORDER BY CASE WHEN image_asset_id=? THEN 0 ELSE 1 END, seq_num DESC LIMIT 1",
                (shot["item_id"], shot["keyframe_asset_id"], shot["index_num"],
                 shot["keyframe_asset_id"]),
            )
            if kf_row:
                keyframe_block = {
                    "seq_num": int(kf_row["seq_num"]),
                    "url": (f"/api/v1/todos/{shot['item_id']}/images/"
                            f"{int(kf_row['seq_num'])}/file?kind=keyframe"),
                    "sha256": kf_row.get("sha256"),
                }
        # Hợp đồng: lệnh gen này có tự nhất quán không (style block, câu không
        # cụt, mệnh đề ảnh thật có được nêu). Muse thấy trước khi vẽ, không phải
        # sau khi bị 422.
        ct = contract.build(self.store, shot["item_id"], shot["index_num"])
        # Style phải đi kèm MỌI payload mô tả shot, không chỉ nhánh dispatch
        # `next_shot`. Board inbox (`empty_ready_shots`/`red_regen_shots`) và
        # endpoint xem 1 shot cũng là chỗ agent đọc để gen CLIP; thiếu style ở
        # đây thì clip trôi khỏi style đã khoá dù keyframe đúng.
        slv_row = self.store.query_one(
            "SELECT style_lock_version FROM items WHERE id=?", (shot["item_id"],)
        )
        slv = (slv_row or {}).get("style_lock_version")
        return {
            "id": shot["id"],
            "item_id": shot["item_id"],
            "index": shot["index_num"],
            "index_num": shot["index_num"],
            "style_profile": _style_profile_id(slv),
            "style_block": _style_block(slv),
            "motion_prompt": shot.get("motion_prompt"),
            "priority": int(shot.get("priority") or 0),
            # C-7: cả hai đều SUY RA, read-only — client không được gửi lên.
            "tier": derive_tier(shot),
            "camera_move": camera_move_for(shot),
            "status": bs,
            "pipeline_status": shot["status"],
            "grandfathered": bool(shot.get("grandfathered")),
            "video_hash": shot.get("video_hash"),
            "video_version": int(shot.get("video_version") or 0),
            "uploaded_by": shot.get("uploaded_by"),
            "declared_generator": shot.get("declared_generator"),
            "claimed_by": safe_identity(shot.get("claimed_by")),
            "claimed_by_me": bool(
                caller and (shot.get("claimed_by") or "") == caller
            ),
            "claim_lease_until": shot.get("claim_lease_until"),
            "visual_prompt": shot.get("visual_prompt"),
            "narration": shot.get("narration"),
            # Text is an OVERLAY concern, never drawn into the image: the
            # generator must know the intended on-screen text/spec so it can
            # keep the frame text-free and let the overlay layer add it later.
            "on_screen_text": shot.get("on_screen_text"),
            "on_screen_type": shot.get("on_screen_type"),
            "callout_spec_json": shot.get("callout_spec_json"),
            "expected_duration_sec": exp_dur,
            # Ảnh thật của vật thể trong shot. Mở hết trước khi vẽ; upload keyframe
            # phải kèm `reference_ids` = seq_num đã dùng, nếu không bị 422.
            "references": shot_refs,
            "reference_required": bool(shot_refs),
            "keyframe": keyframe_block,
            "keyframe_instruction": (
                "Clip PHẢI TIẾP NỐI keyframe trong `keyframe.url`: mở ảnh, giữ "
                "nguyên bố cục, hướng panel, vị trí gauge/đèn, ánh sáng, chất "
                "liệu; chỉ thêm chuyển động. Không vẽ lại bố cục khác, không "
                "bịa số/chữ lên vật thể (on_screen_text để lớp overlay lo)."
                if keyframe_block else None
            ),
            "contract": {
                "version": ct["version"],
                "valid": ct["valid"],
                "command_chars": ct["command_chars"],
                "must_show": ct["must_show"],
                "must_not_show": ct["must_not_show"],
                "violations": ct["violations"],
            },
            "regen_brief": regen_brief,
            "last_gate_feedback": last_gate_feedback,
            "feedback": self._actionable_feedback(shot["item_id"], shot["index_num"]),
            "scores_summary": scores_summary,
            "reviews": reviews,
            "comments": comments_info["comments"],
            "comments_visible": comments_info["comments_visible"],
            "comment_count": comments_info["comment_count"],
        }

    def _references_for_shot(self, item_id: str, shot_index: int) -> list[dict[str, Any]]:
        """Ảnh THẬT của shot, kèm credit — để muse mở trước khi vẽ.

        Không có block này thì muse chỉ biết có reference khi bị upload trả 422,
        tức là sau khi đã vẽ xong một thứ bịa. Trả upfront để nó nhìn trước.

        Đọc qua `contract.references_for_shot` chứ không lọc `shot_index = ?`:
        bộ thu ảnh ghi ảnh vào shot ĐẦU của nhóm và phủ cả nhóm bằng
        `covered_shot_indexes`, nên lọc thuần cột đó thì 4/5 số shot không thấy
        ảnh của chính mình.
        """
        from . import service_contract as contract

        rows = contract.references_for_shot(self.store, item_id, int(shot_index))
        out: list[dict[str, Any]] = []
        for r in rows:
            seq = int(r["seq_num"])
            out.append({
                "seq_num": seq,
                "label": r.get("label") or f"reference {seq}",
                "url": f"/api/v1/todos/{item_id}/images/{seq}/file?kind=reference",
                # Mô tả vật thật: đây là thứ prompt PHẢI nhắc và gate PHẢI chấm.
                # `[unverified]` là tiêu đề kết quả tìm kiếm, không phải mô tả —
                # đưa nó cho người viết dưới nhãn `facts` thì họ đi chép
                # "iss071e581990" vào lệnh gen.
                "facts": None if contract.is_unverified(r.get("facts")) else r.get("facts"),
                "unverified_title": (
                    str(r.get("facts") or "").split("]", 1)[-1].strip()
                    if contract.is_unverified(r.get("facts")) else None
                ),
                "license": r.get("license"),
                "author": r.get("author"),
                "source_url": r.get("source_url"),
            })
        return out

    def _script_review_fields(self, item_id: str, shot: dict[str, Any]) -> dict[str, Any]:
        """Endpoint + policy + instruction để muse chấm/góp ý script shot này.

        Dùng chung cho dispatch payload (`next_shot`), `agent_inbox` và `get_shot`.
        Thiếu ở inbox là muse đọc inbox (muse-02 20/12) thấy shot nhưng không
        biết POST vào đâu → đứng im dù board vẫn còn việc.
        """
        item = self.store.query_one(
            "SELECT COALESCE(script_gate_enabled,0) AS ge, "
            "COALESCE(script_approvals_required,2) AS req, "
            "COALESCE(script_feedback_required,0) AS fb FROM items WHERE id=?",
            (item_id,),
        ) or {}
        if not int(item.get("ge") or 0):
            return {}
        idx = shot.get("index_num")
        req_n = max(1, min(10, int(item.get("req") or 2)))
        fb_req = bool(int(item.get("fb") or 0))
        out: dict[str, Any] = {
            "script_review_endpoint": f"/api/v1/todos/{item_id}/shots/{idx}/script-reviews",
            "script_edit_endpoint": f"/api/v1/todos/{item_id}/shots/{idx}/script",
            "script_review_policy": {
                "approvals_required": req_n,
                "feedback_required": fb_req,
            },
        }
        if fb_req:
            out["script_review_instruction"] = (
                "Chấm nội dung shot này (5 muse khác nhau chấm chéo): gửi "
                "`verdict: \"approve\"` kèm `score` (0..100) và `suggestion` "
                "(>=20 ký tự góp ý chỉnh nội dung), hoặc `verdict: \"reject\"` kèm "
                "`defect_code` (TEXT_MISMATCH|AUDIO_MISMATCH|MISSING_BEAT) + "
                "`reason` >=40 + `suggestion` >=40. Cần "
                f"{req_n} phiếu approve khác nhau để chốt script."
            )
        else:
            out["script_review_instruction"] = (
                "Duyệt script shot này: gửi `verdict: \"approve\"` hoặc reject kèm "
                "defect_code + reason >=40 + suggestion >=40."
            )
        return out

    def get_shot(
        self,
        item_id: str,
        shot_index: int,
        caller: str | None = None,
        privileged: bool = False,
    ) -> dict[str, Any]:
        self._require_item(item_id)
        shot = self.store.query_one(
            "SELECT * FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (item_id, shot_index),
        )
        if not shot:
            raise BoardError(404, f"Shot {shot_index} not found.", "shot_not_found")
        out = self._format_shot(shot, caller=caller, privileged=privileged)
        # Kèm endpoint/policy chấm script để muse đọc GET shot cũng biết POST vào đâu.
        out.update(self._script_review_fields(item_id, shot))
        return out

    def _is_owner_of_red(self, shot: dict, caller: str) -> bool:
        return caller in {
            shot.get("declared_generator"),
            shot.get("uploaded_by"),
            shot.get("claimed_by"),
        }

    def _presence_map(self) -> dict[str, dict[str, Any]]:
        try:
            rows = self.store.query(
                "SELECT identity, state, last_seen FROM muse_presence"
            )
            return {str(r["identity"]): r for r in rows if r.get("identity")}
        except Exception:  # noqa: BLE001
            return {}

    def _owner_unavailable(
        self, shot: dict, presence_map: dict[str, dict[str, Any]], t_now: float
    ) -> bool:
        """True nếu chủ shot đỏ từng báo danh và hiện đang idle/blocked hoặc im lặng quá hạn."""
        owners = [
            x
            for x in (shot.get("uploaded_by"), shot.get("declared_generator"))
            if isinstance(x, str) and x.strip()
        ]
        # Chỉ kết luận unavailable nếu ít nhất một owner có mặt trong muse_presence
        # (giữ nguyên behavior cho unit test không gọi heartbeat).
        tracked = [presence_map[o] for o in owners if o in presence_map]
        if not tracked:
            return False
        idle_cutoff = t_now - idle_claim_timeout_sec()
        for p in tracked:
            st = (p.get("state") or "").strip().lower()
            last_seen = float(p.get("last_seen") or 0.0)
            if st == "working" and last_seen >= idle_cutoff:
                return False
        return True

    def _skipped_gen_shots(self, item_id: str, caller: str, t_now: float) -> set[int]:
        if not caller:
            return set()
        try:
            rows = self.store.query(
                "SELECT shot_index FROM shot_gen_skips "
                "WHERE item_id=? AND caller=? AND skip_until > ?",
                (item_id, caller, t_now),
            )
            return {int(r["shot_index"]) for r in rows}
        except Exception:  # noqa: BLE001
            return set()

    def sweep_expired_claims(self, item_id: str | None = None) -> dict[str, int]:
        """Tự động nhả claim đã quá hạn timeout hoặc đang bị muse idle/treo giữ."""
        t = now()
        idle_cutoff = t - idle_claim_timeout_sec()
        scope_sql = " AND item_id=?" if item_id else ""
        scope_args = (item_id,) if item_id else ()
        counts = {"gen": 0, "review": 0, "keyframe": 0, "red_opened": 0}
        stale_holder_sub = (
            "SELECT identity FROM muse_presence "
            "WHERE state IN ('idle', 'blocked') OR last_seen < ?"
        )
        with self.store.transaction() as conn:
            cur_red = conn.execute(
                "UPDATE shots SET red_open=1, updated_at=? "
                "WHERE status != 'superseded' AND COALESCE(board_status,'')='red' "
                "AND claimed_by IS NOT NULL "
                "AND ((claim_lease_until IS NOT NULL AND claim_lease_until < ?) "
                f"OR claimed_by IN ({stale_holder_sub}))" + scope_sql,
                (t, t, idle_cutoff, *scope_args),
            )
            counts["red_opened"] = int(cur_red.rowcount or 0)
            cur_gen = conn.execute(
                "UPDATE shots SET claimed_by=NULL, claim_lease_until=NULL "
                "WHERE claimed_by IS NOT NULL "
                "AND ((claim_lease_until IS NOT NULL AND claim_lease_until < ?) "
                f"OR claimed_by IN ({stale_holder_sub}))" + scope_sql,
                (t, idle_cutoff, *scope_args),
            )
            counts["gen"] = int(cur_gen.rowcount or 0)
            cur_rev = conn.execute(
                "UPDATE shots SET review_claimed_by=NULL, review_claim_lease_until=NULL "
                "WHERE review_claimed_by IS NOT NULL "
                "AND ((review_claim_lease_until IS NOT NULL AND review_claim_lease_until < ?) "
                f"OR review_claimed_by IN ({stale_holder_sub}))" + scope_sql,
                (t, idle_cutoff, *scope_args),
            )
            counts["review"] = int(cur_rev.rowcount or 0)
            cur_kf = conn.execute(
                "UPDATE shots SET keyframe_claimed_by=NULL, keyframe_claim_lease_until=NULL "
                "WHERE keyframe_claimed_by IS NOT NULL "
                "AND ((keyframe_claim_lease_until IS NOT NULL AND keyframe_claim_lease_until < ?) "
                f"OR keyframe_claimed_by IN ({stale_holder_sub}))" + scope_sql,
                (t, idle_cutoff, *scope_args),
            )
            counts["keyframe"] = int(cur_kf.rowcount or 0)
            try:
                conn.execute(
                    "UPDATE shots SET prompt_claimed_by=NULL, prompt_claim_lease_until=NULL "
                    "WHERE prompt_claimed_by IS NOT NULL AND prompt_claim_lease_until IS NOT NULL "
                    "AND prompt_claim_lease_until < ?" + scope_sql,
                    (t, *scope_args),
                )
                conn.execute(
                    "UPDATE shots SET script_claimed_by=NULL, script_claim_lease_until=NULL "
                    "WHERE script_claimed_by IS NOT NULL AND script_claim_lease_until IS NOT NULL "
                    "AND script_claim_lease_until < ?" + scope_sql,
                    (t, *scope_args),
                )
                conn.execute("DELETE FROM shot_gen_skips WHERE skip_until <= ?", (t,))
            except Exception:  # noqa: BLE001
                pass
        return counts

    def release_claims_for_actor(self, caller: str) -> dict[str, int]:
        """Giải phóng toàn bộ claim đang treo của `caller` (khi heartbeat báo idle/blocked)."""
        if not caller:
            return {"gen": 0, "review": 0, "keyframe": 0, "red_opened": 0}
        t = now()
        counts = {"gen": 0, "review": 0, "keyframe": 0, "red_opened": 0}
        with self.store.transaction() as conn:
            cur_red = conn.execute(
                "UPDATE shots SET red_open=1, updated_at=? "
                "WHERE status != 'superseded' AND COALESCE(board_status,'')='red' "
                "AND claimed_by=?",
                (t, caller),
            )
            counts["red_opened"] = int(cur_red.rowcount or 0)
            cur_gen = conn.execute(
                "UPDATE shots SET claimed_by=NULL, claim_lease_until=NULL WHERE claimed_by=?",
                (caller,),
            )
            counts["gen"] = int(cur_gen.rowcount or 0)
            cur_rev = conn.execute(
                "UPDATE shots SET review_claimed_by=NULL, review_claim_lease_until=NULL "
                "WHERE review_claimed_by=?",
                (caller,),
            )
            counts["review"] = int(cur_rev.rowcount or 0)
            cur_kf = conn.execute(
                "UPDATE shots SET keyframe_claimed_by=NULL, keyframe_claim_lease_until=NULL "
                "WHERE keyframe_claimed_by=?",
                (caller,),
            )
            counts["keyframe"] = int(cur_kf.rowcount or 0)
            try:
                conn.execute(
                    "UPDATE shots SET prompt_claimed_by=NULL, prompt_claim_lease_until=NULL "
                    "WHERE prompt_claimed_by=?",
                    (caller,),
                )
                conn.execute(
                    "UPDATE shots SET script_claimed_by=NULL, script_claim_lease_until=NULL "
                    "WHERE script_claimed_by=?",
                    (caller,),
                )
            except Exception:  # noqa: BLE001
                pass
        return counts

    def _has_info(self, shot: dict) -> bool:
        has_prompt = bool((shot.get("visual_prompt") or "").strip())
        exp_dur = float(shot.get("audio_end_sec") or 0.0) - float(shot.get("audio_start_sec") or 0.0)
        has_narr = bool((shot.get("narration") or "").strip())
        return has_prompt and (exp_dur > 0 or has_narr)

    def _script_ready(self, shot: dict, gate_enabled: bool) -> bool:
        """Cổng duyệt script — gate tắt thì mọi shot đều sẵn sàng.

        Gate bật: chỉ `script_status='approved'` mới được gen. NULL nghĩa là
        "chưa ai duyệt" nên KHÔNG sẵn sàng (khác với gate tắt, nơi NULL là
        trạng thái mặc định hợp lệ của 7725 shot cũ).
        """
        if not gate_enabled:
            return True
        return (shot.get("script_status") or "") == "approved"

    def _script_reviewed_by(
        self, item_id: str, shot_index: int, round_no: int, caller: str
    ) -> bool:
        row = self.store.query_one(
            "SELECT 1 FROM shot_script_reviews WHERE item_id=? AND shot_index=? "
            "AND script_round=? AND reviewer=? LIMIT 1",
            (item_id, shot_index, round_no, caller),
        )
        return row is not None

    def _reviewed_by(self, item_id: str, shot_index: int, video_hash: str, caller: str) -> bool:
        row = self.store.query_one(
            "SELECT 1 AS ok FROM shot_reviews "
            "WHERE item_id=? AND shot_index=? AND video_hash=? AND reviewer=? AND stale=0",
            (item_id, shot_index, video_hash, caller),
        )
        return row is not None

    def _group_active_reviews(
        self, item_id: str | None = None
    ) -> dict[tuple[str, int, str], list[dict]]:
        """Active reviews nhóm theo (item, shot, video_hash) — 1 query thay vì N."""
        if item_id is None:
            rows = self.store.query(
                "SELECT * FROM shot_reviews WHERE stale=0 ORDER BY created_at ASC"
            )
        else:
            rows = self.store.query(
                "SELECT * FROM shot_reviews WHERE item_id=? AND stale=0 ORDER BY created_at ASC",
                (item_id,),
            )
        by_shot: dict[tuple[str, int, str], list[dict]] = {}
        for r in rows:
            key = (r["item_id"], r["shot_index"], r["video_hash"])
            by_shot.setdefault(key, []).append(self._parse_review(r))
        return by_shot

    def _review_bucket(
        self,
        caller: str,
        shots: list[dict],
        by_shot: dict[tuple[str, int, str], list[dict]],
    ) -> list[dict]:
        """Shot đang chờ chấm mà caller đủ điều kiện chấm, theo thứ tự ưu tiên.

        Loại trước khi trả (từng caller):
        - người gen/upload version hiện tại (nếu để lọt sẽ ăn 403 self_review);
        - đã chấm version hiện tại (nếu để lọt sẽ ăn 409 already_reviewed);
        - `grandfathered` (C-6): video trước ngày bật board không cần chấm —
          dispatch nó là phí một lượt review của người thật.

        Thứ tự (C-7 thu hẹp còn "thứ tự ưu tiên", không hạ số review):
          1. version đã có 1 pass — thêm đúng 1 lượt là xanh, mỗi lượt review
             sinh giá trị cao nhất;
          2. version chưa ai chấm — cần đủ 2 lượt.
        Trong mỗi nhóm: priority tay (lớn trước) -> tier A/B/C -> index_num ASC.
        Tier đứng sau priority vì owner đã chốt tier không được hạ số phiếu, nó
        chỉ là khoá phá hoà để shot rủi ro cao được soi trước.
        """
        tier_close: list[dict] = []
        tier_open: list[dict] = []
        t_now = now()
        for s in shots:
            if not s.get("video_hash") or bool(s.get("grandfathered")):
                continue
            if self._board_status(s) != "generated":
                continue
            if caller in {s.get("uploaded_by"), s.get("declared_generator")}:
                continue
            reviews = by_shot.get((s["item_id"], s["index_num"], s["video_hash"]), [])
            if any(r["reviewer"] == caller for r in reviews):
                continue
            passes = sum(1 for r in reviews if r["verdict"] == "pass")
            if passes >= 2:
                continue  # đã xanh — phòng hờ cho trường hợp board_status lệch
            # B1: shot đang bị reviewer khác giữ lease còn hiệu lực → nhảy qua
            # (caller giữ lease của chính mình thì vẫn thấy — re-dispatch tăng gia hạn)
            lease_until = s.get("review_claim_lease_until")
            if lease_until and float(lease_until) > t_now and s.get("review_claimed_by") != caller:
                continue
            (tier_close if passes == 1 else tier_open).append(s)
        # Tier chỉ phá hoà TRONG từng nhóm: trộn rồi sort sẽ làm shot 0 phiếu
        # tier A nhảy lên trước shot 1 phiếu tier C, phá đúng cái luật "1 phiếu
        # trước" ở trên. Vì vậy sort riêng rồi mới nối.
        tier_close.sort(key=review_sort_key)
        tier_open.sort(key=review_sort_key)
        return tier_close + tier_open

    def next_shot(
        self, item_id: str, caller: str, privileged: bool = False, mode: str | None = None
    ) -> dict[str, Any]:
        """Dispatch priority (C-3): red_regen -> script_pending -> waiting_review
        -> empty_ready -> missing_info.

        Việc CHẤM đứng trước việc GEN (chốt với owner 2026-11-30): gen xong
        không ai chấm thì job chỉ to ra chứ không tốt lên, và phản hồi muộn
        khiến 385 shot cùng sai một kiểu. Gen chỉ được trả khi không còn shot
        nào chờ chấm mà caller đủ điều kiện chấm.

        `script_pending` chỉ xuất hiện khi job bật `script_gate_enabled`: shot
        chưa có script được duyệt (NULL/pending_review/rejected) không phải việc
        gen — nó là việc duyệt script, nên không được nằm trong `empty_ready`
        hay `red_regen`. Gate tắt (mặc định mọi row cũ) thì bucket này luôn
        rỗng và hành vi giữ nguyên từng byte.

        Never returns red_unreviewed.

        mode="review" (C-7): chỉ trả việc chấm cho caller — reviewer gọi liên
        tục không bị nhét việc gen xen vào, vì job chấm vốn nằm dưới đáy thứ tự
        mặc định. Hết việc trả `no_review_work` + `retry_after_sec` để vòng lặp
        agent biết nghỉ, thay vì quét tay từng shot rồi ăn 403/409.
        """
        if mode and mode != "review":
            raise BoardError(422, f"Unknown dispatch mode: {mode}", "invalid_mode")
        item = self._require_item(item_id)
        pipeline_version = int(item.get("pipeline_version") or 1)
        if pipeline_version >= 2:
            prompt_authoring.ensure(self.store)
        # Đọc cờ MỘT lần cho cả lượt dispatch (không query theo từng shot).
        gate_enabled = bool(int(item.get("script_gate_enabled") or 0))
        # 3c.3: freeze chặn GIAO VIỆC MỚI, không chặn đọc/sửa. Trả lý do để vòng
        # lặp agent biết đường nghỉ thay vì quay 409 rồi retry liên tục.
        frozen = service_flags.frozen_error(self.store)
        if frozen:
            return {"shot": None, "reason": "system_frozen",
                    "frozen_reason": frozen, "retry_after_sec": 300}
        # Hết budget video / kẹt vùng / nhả việc liên tục: muse này vẫn nhận
        # keyframe/prompt/script/review nhưng KHÔNG nhận clip nữa — clip tự
        # chuyển sang muse khác còn quota.
        clip_cd = presence.active_capability_cooldown(self.store, caller)
        self.sweep_expired_claims(item_id)
        shots = self.store.query(
            "SELECT * FROM shots WHERE item_id=? AND status != 'superseded' ORDER BY index_num ASC",
            (item_id,),
        )
        if mode == "review":
            if pipeline_version >= 2:
                return {
                    "shot": None,
                    "reason": "no_review_work",
                    "retry_after_sec": REVIEW_RETRY_AFTER_SEC,
                }
            reviewable = self._review_bucket(
                caller, shots, self._group_active_reviews(item_id)
            )
            # B1: CAS giữ chỗ cho shot sắp trả — reviewer khác gọi cùng lúc sẽ
            # nhận shot kế, không ai nhận trùng việc (hết lease tự trả hàng chờ).
            t_now = now()
            lease_until = t_now + review_claim_lease_sec()
            for s in reviewable:
                # Xem service_lease: lease cấp một lần, poll lại không đẩy hạn ra.
                held = service_lease.held_lease(
                    self.store, "shots", s["id"],
                    "review_claimed_by", "review_claim_lease_until", caller, t_now)
                if held is not None:
                    return {
                        "shot": self._format_shot(
                            s, caller=caller, privileged=privileged
                        ),
                        "reason": "waiting_review",
                        "claim_lease_until": held,
                    }
                claimed = self.store.cas_update(
                    "UPDATE shots SET review_claimed_by=?, review_claim_lease_until=? "
                    "WHERE id=? AND video_hash IS NOT NULL "
                    "AND COALESCE(grandfathered,0)=0 "
                    "AND COALESCE(board_status,'generated')='generated' "
                    "AND (review_claim_lease_until IS NULL OR review_claim_lease_until < ? "
                    "OR review_claimed_by = ?)",
                    (caller, lease_until, s["id"], t_now, caller),
                )
                if claimed:
                    return {
                        "shot": self._format_shot(
                            s, caller=caller, privileged=privileged
                        ),
                        "reason": "waiting_review",
                        "claim_lease_until": lease_until,
                    }
            return {
                "shot": None,
                "reason": "no_review_work",
                "retry_after_sec": REVIEW_RETRY_AFTER_SEC,
            }

        buckets: dict[str, list[dict]] = {
            # Góp ý đã yêu cầu re-gen đứng đầu: đây là phản hồi mới nhất từ
            # người xem, để lâu thì gen tiếp vẫn lặp lỗi cũ.
            "feedback_regen": [],
            "prompt_review": [],
            "needs_prompt_revision": [],
            "needs_prompt_draft": [],
            "red_regen": [],
            "red_unclaimed": [],
            "script_pending": [],
            "waiting_review": [],
            "keyframe_review": [],
            "needs_keyframe": [],
            "character_review": [],
            "needs_character_sheet": [],
            "empty_ready": [],
            "missing_info": [],
        }
        # Nhân vật: tính MỘT lần cho cả job, không phải mỗi shot một query.
        # Dùng `summary` chứ KHÔNG dùng `approved_sheets`: hàm kia chỉ trả sheet
        # đã duyệt, nên sheet đang chờ duyệt sẽ bị coi là "chưa có" và muse bị
        # sai sang việc vẽ lại thay vì đi duyệt.
        cast_locked = cast.is_locked(self.store, item_id)
        cast_status: dict[str, str] = {}
        if cast_locked:
            try:
                for c in cast.summary(self.store, item_id).get("characters") or []:
                    cast_status[c["name"]] = c.get("sheet_status") or "draft"
            except Exception:  # noqa: BLE001 — cổng nhân vật không được làm sập dispatch
                cast_status = {}
        cast_hashes: dict[str, str] = {}
        if cast_locked:
            try:
                for _name, _row in cast.approved_sheets(self.store, item_id).items():
                    cast_hashes[_name] = _row.get("hash") or ""
            except Exception:  # noqa: BLE001
                cast_hashes = {}

        t_now = now()
        skipped_gen = self._skipped_gen_shots(item_id, caller, t_now)
        presence_map = self._presence_map()

        def _add_script_pending(shot: dict) -> None:
            """Chỉ thêm shot vào script_pending nếu caller CHƯA chấm vòng này.

            Thiếu luật này, sau khi muse chấm shot index nhỏ nhất, board vẫn trả
            lại đúng shot đó (claim của chính nó) → 409 already_reviewed và muse
            kẹt không sang được shot kế tiếp (5-reviewer round đứng im).
            """
            rnd = int(shot.get("script_review_round") or 1)
            if not self._script_reviewed_by(item_id, shot["index_num"], rnd, caller):
                buckets["script_pending"].append(shot)

        for s in shots:
            bs = self._board_status(s)
            ready = self._script_ready(s, gate_enabled)
            # Góp ý re-gen là một nhánh RIÊNG, không cần sửa board_status —
            # feedback có thể đến khi shot đang xanh hoặc đang chờ duyệt.
            if self._actionable_feedback(item_id, s["index_num"]):
                buckets["feedback_regen"].append(s)

            if pipeline_version >= 2:
                if bs == "green":
                    continue
                # Chính sách "N reviewer chấm điểm + góp ý nội dung" (script_feedback_required):
                # ưu tiên script_pending TRƯỚC prompt_review để các muse chấm/góp ý
                # kịch bản ngay, không phải đợi duyệt xong toàn bộ prompt.
                if (
                    gate_enabled
                    and int(item.get("script_feedback_required") or 0)
                    and not ready
                    and (s.get("script_status") or "") != "approved"
                ):
                    _add_script_pending(s)
                    continue
                pstat = (s.get("prompt_status") or "").strip()
                if pstat == "needs_owner":
                    continue
                if pstat in {"", "needs_draft"}:
                    buckets["needs_prompt_draft"].append(s)
                    continue
                if pstat == "needs_revision":
                    buckets["needs_prompt_revision"].append(s)
                    continue
                if pstat == "needs_review":
                    if ((s.get("prompt_author") or "") != caller
                            and not prompt_authoring.has_reviewed_round(
                                self.store, item_id, s["index_num"],
                                int(s.get("prompt_round") or 1), caller)):
                        buckets["prompt_review"].append(s)
                    continue

                # pstat == "approved": kiểm nhân vật -> keyframe -> clip (Blind Gate v3 là cổng duy nhất)
                if not self._has_info(s):
                    buckets["missing_info"].append(s)
                    continue
                if not ready:
                    _add_script_pending(s)
                    continue
                char_state = self._character_state(
                    s, item_id, approved=cast_status, locked=cast_locked)
                if char_state == "needs_sheet":
                    buckets["needs_character_sheet"].append(s)
                    continue
                if char_state == "review":
                    buckets["character_review"].append(s)
                    continue
                kf = self._keyframe_status(s, cast_hashes)
                if kf != "approved":
                    if kf != "pending_review":
                        buckets["needs_keyframe"].append(s)
                    # kf == "pending_review": chờ ở Blind Gate v3
                    continue
                if bs == "red":
                    if s["index_num"] not in skipped_gen:
                        buckets["red_regen"].append(s)
                elif bs == "empty":
                    if s["index_num"] not in skipped_gen:
                        buckets["empty_ready"].append(s)
                # bs == "generated": chờ clip ở Blind Gate v3
                continue

            if bs == "red":
                if not ready:
                    # Gate bật + script chưa duyệt: không được là việc gen lại.
                    # Thiếu prompt/narration thì vẫn ưu tiên missing_info.
                    if self._has_info(s):
                        _add_script_pending(s)
                    else:
                        buckets["missing_info"].append(s)
                elif s["index_num"] in skipped_gen:
                    pass
                elif self._is_owner_of_red(s, caller) and not int(s.get("red_open") or 0):
                    buckets["red_regen"].append(s)
                elif int(s.get("red_open") or 0) or self._owner_unavailable(s, presence_map, t_now):
                    buckets["red_unclaimed"].append(s)
            elif bs == "empty":
                if not self._has_info(s):
                    buckets["missing_info"].append(s)
                elif not ready:
                    _add_script_pending(s)
                else:
                    # Cổng NHÂN VẬT đứng TRƯỚC cổng keyframe: không có ảnh nhân
                    # vật đã duyệt thì keyframe vẽ ra sẽ là một khuôn mặt khác.
                    char_state = self._character_state(
                        s, item_id, approved=cast_status, locked=cast_locked)

                    if char_state == "needs_sheet":
                        buckets["needs_character_sheet"].append(s)
                        continue
                    if char_state == "review":
                        buckets["character_review"].append(s)
                        continue
                    # Cổng KEYFRAME: ảnh phải được vẽ VÀ duyệt xong mới được gen
                    # clip. Trước đây server không kiểm, nên muse có thể gen
                    # thẳng từ prompt — tiền gen tiêu trước khi ai nhìn ảnh.
                    kf = self._keyframe_status(s, cast_hashes)
                    gate_closed = self._keyframe_gate_closed(item_id, s)
                    if kf == "approved" or (kf == "pending_review" and gate_closed):
                        # Đủ phiếu rồi thì coi như đã duyệt, dù cột status chưa
                        # kịp đổi — nếu không, shot đã xong vẫn chiếm hàng chấm.
                        if s["index_num"] not in skipped_gen:
                            buckets["empty_ready"].append(s)
                    elif kf == "pending_review":
                        # Không giao lại chính ảnh mình vừa vẽ: chấm sẽ ăn 403
                        # self_review, phí một lượt gọi của muse.
                        #
                        # Cũng không giao lại ảnh mình ĐÃ bỏ phiếu. Su cố
                        # 2026-12-05: muse-01 giữ `keyframe_claim` cả 3 shot của
                        # pilot, bỏ phiếu shot 1 xong vẫn được giao lại chính
                        # shot đó (ăn 409), trong khi 8 muse khác nhận `no_work`
                        # vì lease chưa nhả. Cổng cần HAI người khác nhau, nên
                        # người đã bỏ phiếu phải rời khỏi hàng chờ ngay.
                        kf_author = (
                            (s.get("keyframe_uploaded_by") or "").strip()
                            or (s.get("uploaded_by") or "").strip()
                            or (s.get("declared_generator") or "").strip()
                        )
                        if (kf_author != caller
                                and not self._keyframe_voted_by(
                                    item_id, s["index_num"],
                                    s.get("keyframe_hash"), caller)):
                            buckets["keyframe_review"].append(s)
                    else:  # missing | rejected ⇒ phải vẽ (lại)
                        buckets["needs_keyframe"].append(s)

        if pipeline_version == 1:
            buckets["waiting_review"] = self._review_bucket(
                caller, shots, self._group_active_reviews(item_id)
            )

        # Uu tien trong TUNG nhom: priority lon truoc, cung priority thi index
        # nho truoc. Khong doi thu tu cac nhom (red_regen van truoc empty_ready)
        # — priority chi pha trong nhom, de khong the dung no de nhay coc
        # cong script hay luat 2 phieu.
        #
        # `waiting_review` KHONG sort lai o day: `_review_bucket` da xep theo
        # (1 phieu truoc -> priority -> tier -> index). Sort lai bang khoa tren
        # se xoa mat ca luat "1 phieu truoc" lan thu tu tier (C-7).
        for _key, _items in buckets.items():
            if _key == "waiting_review":
                continue
            _items.sort(key=lambda s: (-int(s.get("priority") or 0),
                                       int(s["index_num"])))

        # 3c.1: việc gen phải GIỮ CHỖ trước khi trả, nếu không 2 muse cùng nhận
        # 1 shot và cùng tiêu tiền gen. Việc chấm đã tự giữ chỗ trong
        # _review_bucket (mode=review + nhánh waiting_review bên dưới).
        reason_order = (
            (
                "feedback_regen",
                "prompt_review",
                "needs_prompt_revision",
                "needs_prompt_draft",
                "character_review",
                "needs_character_sheet",
                "red_regen",
                "empty_ready",
                "needs_keyframe",
                "script_pending",
                "missing_info",
            )
            if pipeline_version >= 2
            else (
                "feedback_regen",
                "red_regen",
                "script_pending",
                "waiting_review",
                "character_review",
                "needs_character_sheet",
                "keyframe_review",
                "red_unclaimed",
                "empty_ready",
                "needs_keyframe",
                "missing_info",
            )
        )
        if pipeline_version >= 2 and int(item.get("script_feedback_required") or 0):
            # Vòng chấm/góp ý nội dung là ưu tiên số 1 của job này.
            reason_order = ("script_pending",) + tuple(
                r for r in reason_order if r != "script_pending"
            )
        from . import service_flags as _flags

        prio = _flags.get_work_priority(self.store)
        if prio and prio in buckets and prio in reason_order:
            reason_order = (prio,) + tuple(r for r in reason_order if r != prio)
        for reason in reason_order:
            if not buckets[reason]:
                continue
            if clip_cd and reason in {"feedback_regen", "red_regen", "red_unclaimed", "empty_ready"}:
                continue
            if reason in {"feedback_regen", "prompt_review", "needs_prompt_revision",
                          "needs_prompt_draft", "red_regen", "red_unclaimed",
                          "empty_ready", "waiting_review",
                          "keyframe_review", "needs_keyframe", "script_pending",
                          "character_review", "needs_character_sheet"}:
                shot = None
                lease = None
                for cand in buckets[reason]:
                    if reason == "waiting_review":
                        lease = self._try_review_claim(cand, caller)
                    elif reason == "script_pending":
                        lease = script_claim.try_claim(self.store, cand, caller)
                    elif reason in {"needs_prompt_draft", "needs_prompt_revision", "prompt_review"}:
                        lease = prompt_authoring.try_prompt_claim(self.store, cand, caller)
                    elif reason in {"keyframe_review", "needs_keyframe"}:
                        lease = self._try_keyframe_claim(cand, caller)
                    else:
                        lease = self._try_gen_claim(cand, caller)
                    if lease is not None:
                        shot = cand
                        break
                if shot is None:
                    # Cả bucket đang bị người khác giữ — thử bucket tiếp theo
                    # thay vì trả về "không có việc" trong khi vẫn còn việc khác.
                    continue
                payload = self._format_shot(shot, caller=caller, privileged=privileged)
                if reason == "feedback_regen":
                    fb = self._actionable_feedback(item_id, shot["index_num"])
                    payload["feedback"] = fb
                    payload["feedback_instruction"] = (
                        "ĐỌC HẾT `feedback` TRƯỚC KHI GEN. Đây là góp ý yêu cầu "
                        "làm lại từ người xem: `message` là lỗi cần sửa, "
                        "`suggested_text` là cách sửa, `original_text` là chỗ cần sửa. "
                        "Nộp artefact mới thì góp ý tự động được đánh dấu đã xử lý."
                    )
                    if any(str(x.get("severity")) == "critical" for x in fb):
                        payload["feedback_instruction"] += " CÓ GÓP Ý CRITICAL — ưu tiên sửa trước."
                if reason == "needs_character_sheet":
                    # Không kèm tên + mô tả thì 54 muse cùng vẽ "nhân vật đầu
                    # tiên" và không ai vẽ nhân vật thứ hai, thứ ba.
                    payload["characters_to_draw"] = self._characters_to_draw(
                        item_id, shot, cast_status)
                if reason in {"feedback_regen", "needs_character_sheet", "needs_keyframe",
                              "empty_ready", "red_regen", "red_unclaimed",
                              "needs_prompt_draft", "needs_prompt_revision", "prompt_review"}:
                    # Style phải đi kèm việc vẽ. Không có nó, muse vẽ theo phong
                    # cách của model — đo 2026-12-02: ra hoạt hình 2D trong khi
                    # chuẩn là 3D render, và 2 phiếu vẫn duyệt vì không ai có
                    # tiêu chí style để chấm.
                    slv = item.get("style_lock_version")
                    payload["style_profile"] = _style_profile_id(slv)
                    payload["style_block"] = _style_block(slv)
                if pipeline_version >= 2:
                    pctx = prompt_authoring.get_prompt_context(
                        self.store, item_id, shot["index_num"]
                    )
                    payload["show_bible_excerpt"] = pctx["show_bible_excerpt"]
                    payload["motion_prompt"] = pctx["motion_prompt"]
                    payload["callout_spec"] = pctx["callout_spec"]
                    if pctx.get("callout_budget"):
                        # P1-4: author thấy đã dùng / ngân sách card ngay trong
                        # payload work/next (trước đây chỉ tính ở context nội bộ).
                        payload["callout_budget"] = pctx["callout_budget"]
                    payload["references"] = pctx["references"]
                    payload["prev_narration"] = pctx["prev_narration"]
                    payload["next_narration"] = pctx["next_narration"]
                    payload["prompt_draft_endpoint"] = (
                        f"/api/v1/todos/{item_id}/shots/{shot['index_num']}/prompt-draft"
                    )
                    payload["prompt_review_endpoint"] = (
                        f"/api/v1/todos/{item_id}/shots/{shot['index_num']}/prompt-review"
                    )
                    if pctx.get("last_prompt_rejection"):
                        payload["last_prompt_rejection"] = pctx["last_prompt_rejection"]
                    if reason == "script_pending":
                        payload.update(self._script_review_fields(item_id, shot))
                if reason in {"needs_keyframe", "empty_ready", "red_regen", "red_unclaimed",
                              "feedback_regen", "needs_prompt_revision"}:
                    fb_kind = (
                        "keyframe" if reason == "needs_keyframe"
                        else ("clip" if reason in {"empty_ready", "red_regen", "red_unclaimed"} else None)
                    )
                    gate_fb = blind_gate.latest_failed_feedback(
                        self.store, item_id, shot["index_num"], artifact_kind=fb_kind
                    )
                    if gate_fb:
                        payload["last_gate_feedback"] = gate_fb
                        payload["gate_feedback_instruction"] = (
                            "LẦN TRƯỚC SHOT NÀY BỊ FAIL Ở BLIND GATE — BẮT BUỘC đọc kỹ "
                            "`last_gate_feedback` (weak_dimensions, hard_fail_reason, evidence, "
                            "fix_instruction của các phiếu dưới chuẩn) và sửa triệt để mọi lỗi đó "
                            "trước khi gen lại."
                        )
                out_reason = "red_regen" if reason == "red_unclaimed" else reason
                resp = {
                    "shot": payload,
                    "reason": out_reason,
                    "claim_lease_until": lease,
                    "claim_lease_sec": (
                        script_claim.script_lease_sec() if reason == "script_pending"
                        else prompt_authoring.DEFAULT_PROMPT_LEASE_SEC
                        if reason in {"needs_prompt_draft", "needs_prompt_revision", "prompt_review"}
                        else review_claim_lease_sec() if reason == "waiting_review"
                        else keyframe_claim_lease_sec()
                        if reason in {"keyframe_review", "needs_keyframe"}
                        else gen_claim_lease_sec()),
                }
                if reason == "red_unclaimed":
                    resp["red_unclaimed"] = True
                return resp
            return {
                "shot": self._format_shot(
                    buckets[reason][0], caller=caller, privileged=privileged
                ),
                "reason": reason,
            }
        out_no: dict[str, Any] = {"shot": None, "reason": "no_work"}
        if clip_cd:
            out_no["clip_gen_cooldown"] = clip_cd
            out_no["retry_after_sec"] = presence.CLIP_GEN_RETRY_AFTER_SEC
        return out_no

    def agent_inbox(self, caller: str, privileged: bool = False) -> dict[str, Any]:
        """Inbox for caller (C-3): splits red_regen_shots (mine) and red_unclaimed (open).

        `waiting_review_shots` là những shot caller ĐỦ ĐIỀU KIỆN chấm (khác
        người gen/upload, chưa chấm version này, không grandfathered), xếp
        1-pass trước. `reviewable_counts` nhóm theo item để reviewer thấy job
        nào còn chỗ chấm mà không phải quét hết danh sách shot.

        `script_pending_shots` / `script_pending_counts` song song với
        `empty_ready_shots`: chỉ có nội dung khi job bật `script_gate_enabled`,
        liệt kê shot đủ text nhưng script chưa được duyệt để muse duyệt script
        nhận việc. Gate tắt ⇒ hai key này luôn rỗng, các key cũ không đổi.
        """
        self.sweep_expired_claims()
        rows = self.store.query(
            "SELECT s.*, i.script_gate_enabled AS item_script_gate_enabled "
            "FROM shots s JOIN items i ON s.item_id = i.id "
            "WHERE i.status != 'deleted' AND s.status != 'superseded' "
            "ORDER BY s.item_id ASC, s.index_num ASC",
        )
        red_regen_shots: list[dict[str, Any]] = []
        red_unclaimed: list[dict[str, Any]] = []
        empty_ready_shots: list[dict[str, Any]] = []
        script_pending_shots: list[dict[str, Any]] = []

        for s in rows:
            bs = self._board_status(s)
            gate_enabled = bool(int(s.get("item_script_gate_enabled") or 0))
            ready = self._script_ready(s, gate_enabled)
            if bs == "red":
                if not ready:
                    # Không phải việc gen lại khi script chưa duyệt; đủ text
                    # thì đây là việc duyệt script, thiếu text thì bỏ qua.
                    if self._has_info(s):
                        item = self._format_shot(s, include_reviews=False)
                        item.update(self._script_review_fields(s["item_id"], s))
                        script_pending_shots.append(item)
                elif self._is_owner_of_red(s, caller) and not int(s.get("red_open") or 0):
                    red_regen_shots.append(self._format_shot(s, include_reviews=False))
                elif not s.get("claimed_by"):
                    red_unclaimed.append(self._format_shot(s, include_reviews=False))
            elif bs == "empty" and self._has_info(s):
                if ready:
                    empty_ready_shots.append(self._format_shot(s, include_reviews=False))
                else:
                    item = self._format_shot(s, include_reviews=False)
                    item.update(self._script_review_fields(s["item_id"], s))
                    script_pending_shots.append(item)

        waiting_review_shots = [
            self._format_shot(s, include_reviews=False)
            for s in self._review_bucket(caller, rows, self._group_active_reviews())
        ]

        reviewable_counts: dict[str, int] = {}
        for s in waiting_review_shots:
            reviewable_counts[s["item_id"]] = reviewable_counts.get(s["item_id"], 0) + 1

        script_pending_counts: dict[str, int] = {}
        for s in script_pending_shots:
            script_pending_counts[s["item_id"]] = (
                script_pending_counts.get(s["item_id"], 0) + 1
            )

        return {
            "caller": caller,
            "red_regen_shots": red_regen_shots,
            "red_unclaimed": red_unclaimed,
            "waiting_review_shots": waiting_review_shots,
            "empty_ready_shots": empty_ready_shots,
            "reviewable_counts": reviewable_counts,
            "script_pending_shots": script_pending_shots,
            "script_pending_counts": script_pending_counts,
        }

    # -- 3c.1: giữ chỗ khi gen/upload (claim theo shot, lease 20 phút) -----

    def _gen_claim_conflict(self, shot: dict, caller: str) -> str | None:
        """Tên người đang giữ shot nếu caller KHÔNG được đụng vào — None nếu được.

        Chỉ tính claim còn hạn: lease hết thì coi như không có ai giữ (muse bỏ
        ngang không khoá việc của cả hệ). Tương thích ngược: ai không claim thì
        `claimed_by` rỗng ⇒ không chặn ai, kể cả agent cũ chưa biết tính năng.
        """
        holder = (shot.get("claimed_by") or "").strip()
        if not holder or holder == caller:
            return None
        try:
            lease = float(shot.get("claim_lease_until") or 0.0)
        except (TypeError, ValueError):
            lease = 0.0
        return holder if lease > now() else None

    def _character_state(self, shot: dict, item_id: str,
                         approved: dict | None = None,
                         locked: bool | None = None) -> str:
        """'ok' | 'needs_sheet' | 'review' cho các nhân vật shot này khai báo.

        `approved` là map name -> sheet_status ('draft'|'pending_review'|
        'approved'|'rejected'), không phải map sheet đã duyệt.
        """
        import json as _json
        raw = shot.get("character_ids")
        if not raw:
            return "ok"
        try:
            names = _json.loads(raw) if isinstance(raw, str) else list(raw)
        except Exception:
            return "ok"
        if not names:
            return "ok"
        if locked is None:
            locked = cast.is_locked(self.store, item_id)
        if not locked:
            # Chưa chốt dàn thì không thể vẽ: đây là việc của owner, không phải
            # của muse. Trả 'ok' để muse không bị chặn bởi việc không phải của nó.
            return "ok"
        if approved is None:
            approved = {}
        for name in names:
            status = approved.get(name)
            if status is None or status in {"draft", "rejected"}:
                return "needs_sheet"
            if status == "pending_review":
                return "review"
        return "ok"

    def _characters_to_draw(self, item_id: str, shot: dict,
                            cast_status: dict | None) -> list[dict]:
        """Nhân vật mà shot này cần, kèm mô tả để muse vẽ đúng người."""
        try:
            import json as _json
            from . import service_cast as cast
            raw = shot.get("character_ids")
            needed = _json.loads(raw) if isinstance(raw, str) and raw else (raw or [])
        except Exception:  # noqa: BLE001
            needed = []
        try:
            sheets = cast.approved_sheets(self.store, item_id) or {}
        except Exception:  # noqa: BLE001
            sheets = {}
        status = cast_status or {}
        out: list[dict] = []
        for name in needed:
            if name in sheets:
                continue  # đã có ảnh duyệt rồi
            row = self.store.query_one(
                "SELECT name, role, brief FROM character_sheets "
                "WHERE item_id=? AND name=? ORDER BY version DESC LIMIT 1",
                (item_id, name))
            out.append({
                "name": name,
                "role": (row or {}).get("role") or "supporting",
                "brief": (row or {}).get("brief") or "",
                "sheet_status": status.get(name) or "draft",
            })
        return out

    @staticmethod
    def _keyframe_status(shot: dict, approved_hashes: dict | None = None) -> str:
        """'missing' | 'pending_review' | 'approved' | 'rejected'.

        Keyframe đã duyệt vẫn có thể coi là "missing" nếu ảnh nhân vật đã đổi
        sau khi keyframe đó được vẽ: ảnh cũ không còn khớp nhân vật hiện hành,
        nên phải vẽ lại. Không kiểm bước này thì đổi ảnh nhân vật xong vẫn có
        keyframe cũ lọt vào gen.
        """
        import json as _json
        status = (shot.get("keyframe_status") or "").strip()
        if status == "approved" and approved_hashes:
            stored_raw = shot.get("keyframe_character_hashes")
            if stored_raw:
                try:
                    stored = _json.loads(stored_raw) if isinstance(stored_raw, str) else dict(stored_raw)
                except Exception:
                    stored = {}
                for name, old_hash in (stored or {}).items():
                    current = approved_hashes.get(name)
                    if current and old_hash and current != old_hash:
                        return "missing"  # nhân vật đã đổi ⇒ ảnh này vô hiệu
        if status in {"pending_review", "approved", "rejected"}:
            return status
        # Có ảnh nhưng chưa có trạng thái (dữ liệu cũ) ⇒ coi như đã duyệt để
        # 21 job đang chạy không bị chặn giữa đường bởi cổng mới.
        return "approved" if shot.get("keyframe_asset_id") else "missing"

    def _keyframe_gate_closed(self, item_id: str, shot: dict) -> bool:
        """Cổng đã đủ phiếu thì KHÔNG được giao review nữa.

        Bug 2026-12-02: shot 1 và 13 có 1 approve (đủ `approvals_needed()`),
        `gate_closed=true`, nhưng cột `keyframe_status` vẫn là `pending_review`
        nên Board cứ xếp chúng vào `keyframe_review` mãi — muse nhận cùng một
        việc, bấm duyệt thì ăn 409, không bao giờ tới shot khác.
        """
        status = (shot.get("keyframe_status") or "").strip().lower()
        if status in {"approved", "rejected"}:
            return True
        idx = shot.get("index_num") or shot.get("index")
        if idx is None:
            return False
        sql = ("SELECT COUNT(DISTINCT reviewer) AS c FROM keyframe_reviews "
               "WHERE item_id=? AND shot_index=? AND keyframe_round=? "
               "AND verdict='approve' AND stale=0")
        params: tuple = (item_id, int(idx), int(shot.get("keyframe_round") or 1))
        # Phiếu phải thuộc về CHÍNH ảnh đang đứng trên shot. `mark_uploaded` đã
        # đánh stale phiếu của ảnh khác, nhưng cột hash là ràng buộc cứng: một
        # vòng bị reset số mà không stale hết thì phiếu cũ không được tính.
        if shot.get("keyframe_hash"):
            sql += " AND keyframe_hash=?"
            params += (str(shot["keyframe_hash"]),)
        row = self.store.query_one(sql, params)
        return int((row or {}).get("c") or 0) >= keyframe_gate.approvals_needed()

    def _keyframe_voted_by(self, item_id: str, shot_index: int,
                           kf_hash: str | None, caller: str) -> bool:
        """Người này đã bỏ phiếu cho CHÍNH ảnh đang chờ chưa.

        Cổng keyframe cần `approvals_needed()` người khác nhau. Một người đã bỏ
        phiếu rồi mà vẫn được giao lại thì chỉ tạo vòng lặp 409 và — tệ hơn —
        giữ `keyframe_claim` khiến người thứ hai không bao giờ nhận được việc.
        """
        if not caller:
            return False
        sql = ("SELECT 1 FROM keyframe_reviews WHERE item_id=? AND shot_index=? "
               "AND reviewer=? AND stale=0")
        params: tuple = (item_id, int(shot_index), caller)
        if kf_hash:
            sql += " AND keyframe_hash=?"
            params += (str(kf_hash),)
        return self.store.query_one(sql + " LIMIT 1", params) is not None

    def _try_keyframe_claim(self, shot: dict, caller: str) -> float | None:
        """CAS giữ chỗ việc VẼ / DUYỆT keyframe."""
        t = now()
        # Đang giữ lease sống thì trả lại y nguyên hạn cũ, không gia hạn: poll
        # không phải là gia hạn (xem service_lease).
        held = service_lease.held_lease(
            self.store, "shots", shot["id"],
            "keyframe_claimed_by", "keyframe_claim_lease_until", caller, t)
        if held is not None:
            return held
        lease = t + keyframe_claim_lease_sec()
        claimed = self.store.cas_update(
            "UPDATE shots SET keyframe_claimed_by=?, keyframe_claim_lease_until=? "
            "WHERE id=? AND status != 'superseded' "
            "AND (keyframe_claim_lease_until IS NULL OR keyframe_claim_lease_until < ? "
            "OR keyframe_claimed_by = ?)",
            (caller, lease, shot["id"], t, caller),
        )
        return lease if claimed else None

    def _try_review_claim(self, shot: dict, caller: str) -> float | None:
        """CAS giữ chỗ việc CHẤM. Trả lease mới, hoặc None nếu người khác vừa thắng.

        Cần cả ở nhánh dispatch mặc định, không chỉ `mode=review`: khi việc chấm
        được ưu tiên trước việc gen, 50 muse gọi cùng lúc mà không giữ chỗ thì
        cả 50 nhận đúng một shot — 49 đứa ăn 409 và phí một lượt gọi.
        """
        t = now()
        # Xem service_lease: lease cấp một lần, poll lại không đẩy hạn ra.
        held = service_lease.held_lease(
            self.store, "shots", shot["id"],
            "review_claimed_by", "review_claim_lease_until", caller, t)
        if held is not None:
            return held
        lease = t + review_claim_lease_sec()
        claimed = self.store.cas_update(
            "UPDATE shots SET review_claimed_by=?, review_claim_lease_until=? "
            "WHERE id=? AND video_hash IS NOT NULL "
            "AND COALESCE(grandfathered,0)=0 "
            "AND COALESCE(board_status,'generated')='generated' "
            "AND (review_claim_lease_until IS NULL OR review_claim_lease_until < ? "
            "OR review_claimed_by = ?)",
            (caller, lease, shot["id"], t, caller),
        )
        return lease if claimed else None

    def _try_gen_claim(self, shot: dict, caller: str) -> float | None:
        """CAS giữ chỗ. Trả lease mới, hoặc None nếu người khác vừa thắng."""
        t = now()
        # Xem service_lease: lease cấp một lần, poll lại không đẩy hạn ra.
        held = service_lease.held_lease(
            self.store, "shots", shot["id"],
            "claimed_by", "claim_lease_until", caller, t)
        if held is not None:
            return held
        lease = t + gen_claim_lease_sec()
        claimed = self.store.cas_update(
            "UPDATE shots SET claimed_by=?, claim_lease_until=?, updated_at=? "
            "WHERE id=? AND status != 'superseded' "
            "AND (claimed_by IS NULL OR claimed_by=? "
            "OR claim_lease_until IS NULL OR claim_lease_until < ?)",
            (caller, lease, t, shot["id"], caller, t),
        )
        return lease if claimed else None

    def claim_for_generation(self, item_id: str, shot_index: int, caller: str) -> dict[str, Any]:
        """Giữ shot để gen/upload (muse gọi trước khi tiêu tiền gen).

        Vì sao phải có: tiền được tiêu ở bước gen NGOÀI hệ thống, còn chỗ chặn
        trùng duy nhất là lúc upload — quá muộn. Claim trước để muse thứ hai
        biết mà bỏ, không đốt thêm một lượt gen nữa.
        """
        self._require_item(item_id)
        frozen = service_flags.frozen_error(self.store)
        if frozen:
            raise BoardError(409, f"Hệ thống đang đóng băng nhận việc: {frozen}", "system_frozen")
        self.sweep_expired_claims(item_id)
        shot = self.store.query_one(
            "SELECT * FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (item_id, shot_index),
        )
        if not shot:
            raise BoardError(404, f"Shot {shot_index} not found in item {item_id}.", "shot_not_found")
        holder = self._gen_claim_conflict(shot, caller)
        if holder:
            raise BoardError(
                409,
                f"Shot {shot_index} đang do '{safe_identity(holder)}' giữ để gen.",
                "shot_taken",
            )
        lease = self._try_gen_claim(shot, caller)
        if lease is None:
            raise BoardError(
                409, f"Shot {shot_index} vừa bị người khác giữ (đua).", "shot_taken"
            )
        return {
            "shot": self.get_shot(item_id, shot_index, caller=caller),
            "claim_lease_until": lease,
            "claim_lease_sec": gen_claim_lease_sec(),
        }

    def release_gen_claim(
        self, item_id: str, shot_index: int, caller: str, reason: str | None = None
    ) -> dict[str, Any]:
        """Nhả chỗ sớm (muse bỏ việc). Nếu là shot đỏ do chủ cũ nhả, tự mở cho muse khác.

        `reason` (budget/region) hoặc chuỗi claim→nhả liên tục không upload sẽ
        đặt cooldown `clip_gen` cho caller để clip chuyển sang muse khác.
        """
        t = now()
        shot = self.store.query_one(
            "SELECT id, board_status, uploaded_by, declared_generator, claimed_by "
            "FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (item_id, shot_index),
        )
        released = self.store.cas_update(
            "UPDATE shots SET claimed_by=NULL, claim_lease_until=NULL, updated_at=? "
            "WHERE item_id=? AND index_num=? AND claimed_by=?",
            (t, item_id, shot_index, caller),
        )
        red_opened = False
        skip_until = None
        if released:
            if shot and (shot.get("board_status") or "") == "red" and self._is_owner_of_red(shot, caller):
                self.store.execute(
                    "UPDATE shots SET red_open=1, updated_at=? WHERE id=?",
                    (t, shot["id"]),
                )
                red_opened = True
            skip_until = t + gen_release_skip_sec()
            try:
                self.store.execute(
                    "INSERT INTO shot_gen_skips (item_id, shot_index, caller, skip_until) "
                    "VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(item_id, shot_index, caller) DO UPDATE SET skip_until=excluded.skip_until",
                    (item_id, int(shot_index), caller, skip_until),
                )
            except Exception:  # noqa: BLE001
                pass
        cd = None
        if released:
            try:
                cd = presence.note_clip_release(self.store, caller, reason)
            except Exception:  # noqa: BLE001 — cooldown không được làm hỏng nhả việc
                cd = None
        if cd is None:
            cd = presence.active_capability_cooldown(self.store, caller)
        return {
            "released": bool(released),
            "shot_index": shot_index,
            "red_opened": red_opened,
            "skip_until": skip_until,
            "clip_gen_cooldown": cd,
        }

    def preflight_upload(
        self,
        item_id: str,
        shot_index: int,
        caller: str,
        addresses_review_id: str | None = None,
        staging_changed: bool | None = None,
    ) -> None:
        """Validate board upload constraints BEFORE reading/saving media (C-2)."""
        self._require_item(item_id)
        frozen = service_flags.frozen_error(self.store)
        if frozen:
            raise BoardError(
                409, f"Hệ thống đang đóng băng nhận việc: {frozen}", "system_frozen"
            )
        shot = self.store.query_one(
            "SELECT * FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (item_id, shot_index),
        )
        if not shot:
            raise BoardError(404, f"Shot {shot_index} not found in item {item_id}.", "shot_not_found")

        holder = self._gen_claim_conflict(shot, caller)
        if holder:
            raise BoardError(
                409,
                f"Shot {shot_index} đang do '{safe_identity(holder)}' giữ để gen (lease còn hạn). "
                "Xin shot khác hoặc chờ hết lease.",
                "shot_taken",
            )

        bs = self._board_status(shot)
        next_ver = int(shot.get("video_version") or 0) + 1

        if next_ver >= 3 and staging_changed is False:
            prior_reviews = self.store.query(
                "SELECT id, verdict, defect_codes_json FROM shot_reviews "
                "WHERE item_id=? AND shot_index=? ORDER BY created_at DESC",
                (item_id, shot_index),
            )
            prior_fails = [r for r in prior_reviews if r["verdict"] == "fail"]
            if len(prior_fails) >= 2:
                codes_list = [set(json.loads(r["defect_codes_json"] or "[]")) for r in prior_fails]
                if codes_list[0] & codes_list[1]:
                    raise BoardError(
                        409,
                        "Upload lần >= 3 cùng lỗi mà staging_changed=false.",
                        "must_change_staging",
                    )
            if addresses_review_id and any(
                r["id"] == addresses_review_id
                and (r["verdict"] == "fail" or json.loads(r["defect_codes_json"] or "[]"))
                for r in prior_reviews
            ):
                raise BoardError(
                    409,
                    "Upload lần >= 3 sau review có lỗi bắt buộc phải đổi staging (staging_changed=true).",
                    "must_change_staging",
                )

        if bs == "red":
            if not addresses_review_id:
                raise BoardError(
                    422,
                    "Shot đang red — upload bắt buộc kèm addresses_review_id.",
                    "brief_required",
                )
            rv = self.store.query_one(
                "SELECT * FROM shot_reviews "
                "WHERE id=? AND item_id=? AND shot_index=? AND verdict='fail' AND stale=0",
                (addresses_review_id, item_id, shot_index),
            )
            if not rv or rv.get("video_hash") != shot.get("video_hash"):
                raise BoardError(
                    422,
                    "addresses_review_id không phải fail review còn hiệu lực trên version hiện tại.",
                    "stale_brief",
                )

    def record_board_upload(
        self,
        item_id: str,
        shot_index: int,
        caller: str,
        video_hash: str,
        declared_generator: str | None = None,
    ) -> dict[str, Any]:
        """Attach uploaded video metadata to shot board state."""
        shot = self.store.query_one(
            "SELECT * FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (item_id, shot_index),
        )
        if not shot:
            raise BoardError(404, f"Shot {shot_index} not found in item {item_id}.", "shot_not_found")
        t = now()
        gen = (declared_generator or "").strip() or caller
        new_ver = int(shot.get("video_version") or 0) + 1
        with self.store.transaction() as conn:
            conn.execute(
                "UPDATE shot_reviews SET stale=1 WHERE item_id=? AND shot_index=? AND stale=0",
                (item_id, shot_index),
            )
            conn.execute(
                "UPDATE shots SET board_status='generated', grandfathered=0, red_open=0, "
                "video_hash=?, video_version=?, "
                "uploaded_by=?, declared_generator=?, claimed_by=NULL, claim_lease_until=NULL, "
                "updated_at=? WHERE id=?",
                (video_hash, new_ver, caller, gen, t, shot["id"]),
            )
            try:
                conn.execute(
                    "DELETE FROM shot_gen_skips WHERE item_id=? AND shot_index=?",
                    (item_id, int(shot_index)),
                )
            except Exception:  # noqa: BLE001
                pass
        # Nộp được clip = đã có quota trở lại → gỡ cooldown clip_gen.
        try:
            presence.clear_capability_cooldown(self.store, caller, presence.CAPABILITY_CLIP_GEN)
        except Exception:  # noqa: BLE001
            pass
        return self.get_shot(item_id, shot_index, caller=caller)

    def preflight_upload_covered(self, item_id: str, covered_indexes: list[int], caller: str) -> None:
        """B2: preflight cho upload gộp (covered_shot_indexes) — mỗi shot TỒN
        TẠI được phủ đều phải qua luật board (shot đỏ chấm fail → cả cụm bị từ
        chối nếu không kèm addresses_review_id phù hợp). Orphan index (shot
        không tồn tại, clip #99 ngoài kịch bản) bỏ qua — video đó sẽ rơi vào
        bucket 'ngoài board' của summary, không âm thầm vào board."""
        existing = {
            s["index_num"] for s in self.store.query(
                "SELECT index_num FROM shots WHERE item_id=? AND status != 'superseded'",
                (item_id,),
            )
        }
        for idx in covered_indexes:
            if idx in existing:
                self.preflight_upload(item_id, idx, caller)

    def record_board_upload_covered(
        self,
        item_id: str,
        covered_indexes: list[int],
        caller: str,
        video_hash: str,
        declared_generator: str | None = None,
    ) -> list[dict[str, Any]]:
        """B2: upload gộp (covered_shot_indexes, không shot_index) — board áp
        cho TỪNG shot TỒN TẠI được phủ (cùng video_hash, video_version tăng
        riêng từng shot) — merge flow sống mà board vẫn khép kín. Orphan index
        bỏ qua (không 404) — rơi vào outside_board."""
        existing = {
            s["index_num"] for s in self.store.query(
                "SELECT index_num FROM shots WHERE item_id=? AND status != 'superseded'",
                (item_id,),
            )
        }
        out = []
        for idx in covered_indexes:
            if idx not in existing:
                continue
            out.append(self.record_board_upload(
                item_id, idx, caller, video_hash,
                declared_generator=declared_generator,
            ))
        return out

    def migrate_legacy_videos(self) -> dict[str, Any]:
        """B2: map todo_videos chưa gắn board vào shots (covered trước, heuristic
        theo thứ tự seq ↔ index sau) + grandfathered — assemble được, không tính
        xanh, không bắt chấm lại (mở rộng tinh thần C-6 cho nhóm 'không ánh xạ').
        Idempotent: video có sha256 đã được shot nào tham chiếu bị bỏ qua."""
        items = self.store.query("SELECT id FROM items WHERE status != 'deleted'")
        mapped = 0
        unmapped: list[dict[str, Any]] = []
        t = now()
        for it in items:
            iid = it["id"]
            shots_rows = self.store.query(
                "SELECT * FROM shots WHERE item_id=? AND status != 'superseded' "
                "ORDER BY index_num ASC", (iid,),
            )
            videos = self.store.query(
                "SELECT * FROM todo_videos WHERE item_id=? ORDER BY seq_num ASC", (iid,),
            )
            referenced = {s["video_hash"] for s in shots_rows if s.get("video_hash")}
            free_shots = [s for s in shots_rows if not s.get("video_hash")]
            mapped_ids: set[str] = set()
            for v in videos:
                sha = v.get("sha256")
                if not sha or sha in referenced:
                    continue
                covered = json.loads(v["covered_shot_indexes"]) if v.get("covered_shot_indexes") else None
                target_ids: list[str] = []
                if covered:
                    want = {int(i) for i in covered}
                    for s in shots_rows:
                        if s["index_num"] in want and not s.get("video_hash"):
                            target_ids.append(s["id"])
                if not target_ids and free_shots:
                    # heuristic: 1 video trôi nổi gắn 1 shot trống, theo thứ tự
                    s0 = free_shots.pop(0)
                    target_ids = [s0["id"]]
                if not target_ids:
                    unmapped.append({
                        "item_id": iid, "video_id": v["id"], "seq_num": v.get("seq_num"),
                        "sha256": sha[:16], "covered": covered,
                    })
                    continue
                for sid in target_ids:
                    if sid in mapped_ids:
                        continue
                    mapped_ids.add(sid)
                    self.store.execute(
                        "UPDATE shots SET video_hash=?, video_version=1, "
                        "uploaded_by='legacy-mapping', declared_generator='legacy-mapping', "
                        "board_status='generated', grandfathered=1, updated_at=? "
                        "WHERE id=? AND (video_hash IS NULL OR video_hash='')",
                        (sha, t, sid),
                    )
                    s_row = next(s for s in shots_rows if s["id"] == sid)
                    self.store.execute(
                        "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) "
                        "VALUES (?,?,?,?,?,?,?)",
                        (new_id("evt"), iid, sid, "shot.legacy_mapped", "migration",
                         json.dumps({"video_id": v["id"], "sha256": sha[:16],
                                     "shot_index": s_row["index_num"]}), t),
                    )
                    mapped += 1
            free_shots = [s for s in free_shots if s["id"] not in mapped_ids]
        return {"mapped_shots": mapped, "videos_outside_board": len(unmapped),
                "unmapped": unmapped[:50]}

    def submit_review(
        self,
        item_id: str,
        shot_index: int,
        caller: str,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        """Submit a blind review; server computes score & verdict from defect_codes (C-1)."""
        if "score" in body:
            raise BoardError(
                422,
                "Client cannot submit score; server computes score from defect_codes.",
                "client_score_rejected",
            )
        self._require_item(item_id)
        shot = self.store.query_one(
            "SELECT * FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (item_id, shot_index),
        )
        if not shot:
            raise BoardError(404, f"Shot {shot_index} not found.", "shot_not_found")
        # pv >= 2: phiếu shot_review không được đổi board_status (xem chú thích
        # ở khối cập nhật trạng thái bên dưới).
        try:
            pv_row = self.store.query_one(
                "SELECT pipeline_version FROM items WHERE id=?", (item_id,))
            pv = int((pv_row or {}).get("pipeline_version") or 1)
        except Exception:  # noqa: BLE001 — schema rút gọn ⇒ coi như v1
            pv = 1
        v_hash = shot.get("video_hash")
        if not v_hash:
            raise BoardError(422, "Shot has no uploaded video to review.", "no_video")

        reviewed_hash = body.get("reviewed_video_hash")
        if reviewed_hash and reviewed_hash != v_hash:
            raise BoardError(
                409,
                "reviewed_video_hash does not match current video_hash.",
                "stale_video_hash",
            )

        if caller in {shot.get("uploaded_by"), shot.get("declared_generator")}:
            raise BoardError(
                403,
                "Generator/uploader cannot review their own shot.",
                "self_review",
            )

        if self._reviewed_by(item_id, shot_index, v_hash, caller):
            raise BoardError(
                409,
                "Caller already reviewed this video version.",
                "already_reviewed",
            )

        defect_codes = body.get("defect_codes")
        if defect_codes is None:
            defect_codes = []
        if not isinstance(defect_codes, list) or not all(isinstance(c, str) for c in defect_codes):
            raise BoardError(422, "defect_codes must be a list of strings.", "validation_error")

        pairing_ok = bool(body.get("pairing_ok", True))
        score, verdict = compute_score_and_verdict(defect_codes, pairing_ok=pairing_ok)

        disclose_notes = body.get("disclose_notes") or []
        note = body.get("note")
        regen_brief = body.get("regen_brief")
        if verdict == "fail" and (not isinstance(regen_brief, dict) or not regen_brief):
            raise BoardError(
                422,
                "regen_brief là bắt buộc khi verdict=fail.",
                "regen_brief_required",
            )

        rv_id = new_id("rv")
        t = now()
        v_ver = int(shot.get("video_version") or 1)

        recurring = 0
        if defect_codes:
            prev_fails = self.store.query(
                "SELECT defect_codes_json FROM shot_reviews "
                "WHERE item_id=? AND shot_index=? AND verdict='fail' AND video_version < ?",
                (item_id, shot_index, v_ver),
            )
            prev_codes: set[str] = set()
            for pf in prev_fails:
                prev_codes.update(json.loads(pf["defect_codes_json"] or "[]"))
            if set(defect_codes) & prev_codes:
                recurring = 1

        with self.store.transaction() as conn:
            # B1: chấm xong thì nhả lease giữ chỗ (nếu có)
            conn.execute(
                "UPDATE shots SET review_claimed_by=NULL, review_claim_lease_until=NULL "
                "WHERE id=?",
                (shot["id"],),
            )
            conn.execute(
                "INSERT INTO shot_reviews (id,item_id,shot_id,shot_index,video_hash,"
                "video_version,reviewer,defect_codes_json,disclose_notes_json,note,"
                "pairing_ok,score,verdict,regen_brief_json,recurring_defect,stale,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    rv_id,
                    item_id,
                    shot["id"],
                    shot_index,
                    v_hash,
                    v_ver,
                    caller,
                    json.dumps(defect_codes, ensure_ascii=False),
                    json.dumps(disclose_notes, ensure_ascii=False),
                    note,
                    1 if pairing_ok else 0,
                    score,
                    verdict,
                    json.dumps(regen_brief, ensure_ascii=False) if regen_brief is not None else None,
                    recurring,
                    0,
                    t,
                ),
            )
            active = conn.execute(
                "SELECT verdict FROM shot_reviews "
                "WHERE item_id=? AND shot_index=? AND video_hash=? AND stale=0",
                (item_id, shot_index, v_hash),
            ).fetchall()
            verdicts = [r[0] for r in active]
            if "fail" in verdicts:
                new_status = "red"
            elif verdicts.count("pass") >= 2:
                new_status = "green"
            else:
                new_status = "generated"
            # Pipeline v2: cổng mù là cổng DUY NHẤT quyết định board_status.
            # Phiếu shot_review kiểu cũ chỉ còn giá trị làm "brief" mở khoá
            # upload lại cho shot đỏ (addresses_review_id) — không được đổi
            # trạng thái shot. Sự cố 2026-12-17 (itm_19f110182664): shot 4
            # (clip 7 bị cổng loại 0 điểm, 2 phiếu hard_fail) được 2 phiếu
            # shot_review pass kéo xanh trở lại; shot 2 (clip 11 trượt cổng 86)
            # bị 1 phiếu pass đổi 'red' → 'generated' nên dispatcher bỏ qua,
            # kẹt vĩnh viễn vì không còn task cổng nào mở.
            if pv < 2:
                if new_status == "generated" and shot.get("board_status") == "green":
                    new_status = "green"
                conn.execute(
                    "UPDATE shots SET board_status=?, red_open=0, updated_at=? WHERE id=?",
                    (new_status, t, shot["id"]),
                )

        rv_row = self.store.query_one("SELECT * FROM shot_reviews WHERE id=?", (rv_id,))
        return {
            "review": self._parse_review(rv_row),
            "shot": self.get_shot(item_id, shot_index, caller=caller),
        }

    # -- comment per-shot (web Review Board) -----------------------------------

    def _get_board_shot(self, item_id: str, shot_index: int) -> dict:
        shot = self.store.query_one(
            "SELECT * FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (item_id, shot_index),
        )
        if not shot:
            raise BoardError(404, f"Shot {shot_index} not found.", "shot_not_found")
        return shot

    def add_comment(
        self, item_id: str, shot_index: int, caller: str, body: str
    ) -> dict[str, Any]:
        """Ghi comment của agent vào shot. Author = danh tính caller."""
        self._require_item(item_id)
        text = (body or "").strip()
        if not text:
            raise BoardError(422, "Nội dung comment không được rỗng.", "validation_error")
        if len(text) > 2000:
            raise BoardError(422, "Comment quá 2000 ký tự.", "comment_too_long")
        shot = self._get_board_shot(item_id, shot_index)
        cmt_id = new_id("cmt")
        t = now()
        with self.store.transaction() as conn:
            conn.execute(
                "INSERT INTO shot_comments (id,item_id,shot_id,shot_index,video_version,"
                "author,body,created_at) VALUES (?,?,?,?,?,?,?,?)",
                (
                    cmt_id,
                    item_id,
                    shot["id"],
                    shot_index,
                    int(shot.get("video_version") or 0),
                    caller,
                    text,
                    t,
                ),
            )
        row = self.store.query_one("SELECT * FROM shot_comments WHERE id=?", (cmt_id,))
        cd = None
        try:
            cd = presence.note_clip_gen_issue(self.store, caller, text)
        except Exception:  # noqa: BLE001
            cd = None
        out = {
            "comment": self._parse_comment(row),
            "shot": self.get_shot(item_id, shot_index, caller=caller),
        }
        if cd:
            out["clip_gen_cooldown"] = cd
        return out

    def list_comments(
        self,
        item_id: str,
        shot_index: int,
        caller: str | None = None,
        privileged: bool = False,
    ) -> dict[str, Any]:
        """Thread comment của 1 shot, áp cùng luật visibility như _format_shot."""
        self._require_item(item_id)
        shot = self._get_board_shot(item_id, shot_index)
        v_hash = shot.get("video_hash")
        reviews: list[dict] = []
        if v_hash:
            rows = self.store.query(
                "SELECT * FROM shot_reviews "
                "WHERE item_id=? AND shot_index=? AND video_hash=? AND stale=0 "
                "ORDER BY created_at ASC",
                (item_id, shot_index, v_hash),
            )
            reviews = [self._parse_review(r) for r in rows]
        info = self._comments_block(shot, caller, privileged, reviews)
        info.update({"item_id": item_id, "shot_index": shot_index})
        return info

    # -- C-6: grandfathered migration, summary & assemble gate ----------------

    def migrate_grandfathered(self, board_enabled_at: float | None = None) -> dict[str, Any]:
        """Idempotent C-6 migration: mark pre-board shots with existing video as grandfathered=1."""
        cutoff = (
            float(board_enabled_at)
            if board_enabled_at is not None
            else float(os.environ.get("VIDEO_BOARD_ENABLED_AT") or 0.0)
        )
        already = self.store.query_one(
            "SELECT COUNT(*) AS c FROM shots WHERE COALESCE(grandfathered, 0) = 1"
        )
        already_count = int((already or {}).get("c") or 0)
        if cutoff <= 0:
            return {"migrated": 0, "already_grandfathered": already_count, "cutoff": cutoff}

        candidates = self.store.query(
            "SELECT id, item_id, index_num FROM shots "
            "WHERE COALESCE(grandfathered, 0) = 0 "
            "AND status != 'superseded' "
            "AND created_at IS NOT NULL AND created_at < ? "
            "AND ("
            "  video_hash IS NOT NULL "
            "  OR COALESCE(agent_checked, 0) = 1 "
            "  OR COALESCE(generated_duration_sec, 0) > 0"
            ")",
            (cutoff,),
        )
        t = now()
        if candidates:
            with self.store.transaction() as conn:
                for row in candidates:
                    conn.execute(
                        "UPDATE shots SET grandfathered=1, "
                        "board_status=COALESCE(board_status, 'generated'), "
                        "updated_at=? WHERE id=? AND COALESCE(grandfathered, 0) = 0",
                        (t, row["id"]),
                    )
                    conn.execute(
                        "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) "
                        "VALUES (?,?,?,?,?,?,?)",
                        (
                            new_id("evt"),
                            row["item_id"],
                            row["id"],
                            "shot.grandfathered",
                            "migration",
                            json.dumps({"shot_index": row["index_num"], "cutoff": cutoff}),
                            t,
                        ),
                    )
        return {
            "migrated": len(candidates),
            "already_grandfathered": already_count,
            "total_grandfathered": already_count + len(candidates),
            "cutoff": cutoff,
        }

    def board_summary(self, item_id: str) -> dict[str, Any]:
        """Header counts for C-6: green vs grandfathered vs red.

        `by_tier` (C-7): đếm shot theo tier rủi ro để người điều phối biết còn
        bao nhiêu việc nặng, không phải quét cả 385 thẻ.
        """
        self._require_item(item_id)
        shots = self.store.query(
            "SELECT item_id, board_status, video_hash, grandfathered, index_num, "
            "visual_prompt, keyframe_command_hash, priority, audio_start_sec, "
            "audio_end_sec FROM shots "
            "WHERE item_id=? AND status != 'superseded'",
            (item_id,),
        )
        green = 0
        grandfathered = 0
        red = 0
        generated = 0
        empty = 0
        by_tier = {"A": 0, "B": 0, "C": 0}
        for s in shots:
            by_tier[derive_tier(s)] += 1
            bs = self._board_status(s)
            gf = bool(s.get("grandfathered"))
            if bs == "green":
                green += 1
            elif bs == "red":
                red += 1
            elif gf:
                grandfathered += 1
            elif bs == "generated":
                generated += 1
            else:
                empty += 1
        # B2: video tồn tại nhưng không ánh xạ vào shot nào — "không đo được
        # thì không quản được"
        video_hashes = {s["video_hash"] for s in shots if s.get("video_hash")}
        vids = self.store.query("SELECT sha256 FROM todo_videos WHERE item_id=?", (item_id,))
        outside_board = sum(
            1 for v in vids if v.get("sha256") and v["sha256"] not in video_hashes
        )
        return {
            "item_id": item_id,
            "total_shots": len(shots),
            "green": green,
            "grandfathered": grandfathered,
            "red": red,
            "generated": generated,
            "empty": empty,
            "outside_board": outside_board,
            "by_tier": by_tier,
            "header_text": f"Xanh {green} · Cũ (chưa chấm) {grandfathered} · Đỏ {red}"
                           + (f" · Ngoài board {outside_board}" if outside_board else ""),
        }

    def check_assemble_gate(self, item_id: str) -> None:
        """C-6 assemble gate: grandfathered=true passes; new board videos must be green.

        Thêm cổng duyệt script: khi job bật `script_gate_enabled`, mọi shot phải
        có `script_status='approved'` (NULL tính là chưa duyệt) mới ráp được.
        """
        gate_row = self.store.query_one(
            "SELECT script_gate_enabled FROM items WHERE id=?", (item_id,)
        )
        gate_enabled = bool(int((gate_row or {}).get("script_gate_enabled") or 0))
        shots = self.store.query(
            "SELECT index_num, board_status, video_hash, grandfathered, script_status "
            "FROM shots WHERE item_id=? AND status != 'superseded'",
            (item_id,),
        )
        red_shots = [s["index_num"] for s in shots if self._board_status(s) == "red"]
        if red_shots:
            raise BoardError(
                409,
                f"Job còn shot đỏ chưa xử lý: {red_shots}",
                "assemble_blocked_red",
            )
        unreviewed_new = [
            s["index_num"]
            for s in shots
            if s.get("video_hash")
            and not bool(s.get("grandfathered"))
            and self._board_status(s) != "green"
        ]
        if unreviewed_new:
            raise BoardError(
                409,
                f"Video mới sau khi bật board phải qua 2 review pass (xanh) trước khi assemble: {unreviewed_new}",
                "assemble_blocked_unreviewed",
            )
        if gate_enabled:
            unapproved = [
                s["index_num"]
                for s in shots
                if (s.get("script_status") or "") != "approved"
            ]
            if unapproved:
                shown = unapproved[:20]
                more = f" … +{len(unapproved) - 20} more" if len(unapproved) > 20 else ""
                raise BoardError(
                    409,
                    f"Script chưa được 2 muse duyệt trước khi assemble: {shown}{more}",
                    "assemble_blocked_script",
                )
        # Thumbnail phải qua cổng (THUMBNAIL_PASS=90). Trước đây điều kiện chỉ là
        # "có ảnh thumbnail": 21 ảnh đã lên bản cuối mà chỉ 1 ảnh từng được chấm.
        # Chỉ áp cho pipeline v2 — job v1 đã ráp xong không bị luật mới chặn lại.
        # Đọc pipeline_version kiểu phòng thủ: một số test dựng schema `items`
        # rút gọn không có cột này, và cổng cũ vẫn phải chạy được ở đó.
        try:
            pv_row = self.store.query_one(
                "SELECT pipeline_version FROM items WHERE id=?", (item_id,))
            pv = int((pv_row or {}).get("pipeline_version") or 1)
        except Exception:  # noqa: BLE001 — schema rút gọn ⇒ coi như v1
            pv = 1
        if pv >= 2:
            thumb_gate = self.store.query_one(
                "SELECT task_id, status FROM blind_gate_tasks WHERE item_id=? "
                "AND artifact_kind='thumbnail' AND status != 'void' "
                "ORDER BY created_at DESC LIMIT 1", (item_id,))
            if not thumb_gate or thumb_gate["status"] != "passed":
                state = thumb_gate["status"] if thumb_gate else "missing"
                raise BoardError(
                    409,
                    f"Thumbnail chưa qua cổng chấm mù (đang: {state}). "
                    "Cần 1 task thumbnail đạt >= 90 trước khi ráp.",
                    "assemble_blocked_thumbnail_gate",
                )
