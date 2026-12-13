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
import time
import uuid
from typing import Any

from . import service_contract as contract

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
THUMBNAIL_MEANING = {
    "fidelity": "tiêu điểm rõ + vật thể đúng thật (25)",
    "specificity": "curiosity/conflict — có lý do bấm vào (25)",
    "continuity": "chữ đọc được ở cỡ 320px (20)",
    "readability": "tương phản chủ thể/nền (15)",
    "craft": "brand mark + không lỗi mỹ thuật (15)",
}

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
  created_at REAL NOT NULL,
  UNIQUE(task_id, judge)
)
"""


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


def _loads(value: str | None) -> list[str]:
    try:
        data = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return data if isinstance(data, list) else []


def create_task(store, body: dict[str, Any], creator: str) -> dict[str, Any]:
    _ensure(store)
    item_id = str(body.get("item_id") or "").strip()
    kind = str(body.get("artifact_kind") or "").strip()
    narration = str(body.get("narration") or "").strip()
    if not item_id or kind not in {"keyframe", "clip", "thumbnail"}:
        raise GateError(
            422, "Cần item_id và artifact_kind = keyframe|clip|thumbnail", "invalid_task")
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
    available = _available_reference_seqs(store, item_id, kind, seq)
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
    shot_index = contract.shot_index_for_artifact(store, item_id, kind, seq)
    ct = contract.build(store, item_id, shot_index) if shot_index is not None else None
    if ct is not None and kind != "thumbnail":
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
    rubric_name = THUMBNAIL_RUBRIC if is_thumb else RUBRIC
    threshold = THUMBNAIL_PASS if is_thumb else PASS_THRESHOLD
    task_id = "bgt_" + uuid.uuid4().hex[:12]
    now = time.time()
    artifact_sha = None
    if kind == "keyframe":
        row = store.query_one(
            "SELECT sha256 FROM todo_images WHERE item_id=? AND kind='keyframe' "
            "AND seq_num=?", (item_id, seq))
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
            rubric_name, DEFAULT_JUDGES, "open", None, None, creator, now,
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
    """Ảnh reference thật đang có cho shot của artefact này (hỗ trợ cả keyframe và clip)."""
    shot_index = contract.shot_index_for_artifact(store, item_id, kind, int(seq))
    if shot_index is None:
        return set()
    refs = store.query(
        "SELECT seq_num FROM todo_images WHERE item_id=? AND kind='reference' AND shot_index=?",
        (item_id, int(shot_index)),
    )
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
            "một vật khác. Đổi hình khối (mũi, cửa sổ, trunk, solar), đổi bố cục "
            "hoặc đổi ánh sáng chủ đạo → `continuity` = 0 và hard_fail. "
            "Mở cả hai rồi mới chấm."
        )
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
    """3-Fail Circuit Breaker (Component 5): đếm tối đa 1 lần / task_id cho job v2."""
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

    try:
        cols = {r["name"] for r in store.query("PRAGMA table_info(shots)")}
        if "consecutive_gate_fails" not in cols or "prompt_status" not in cols:
            return
    except Exception:
        return

    t = time.time()
    for idx in shot_indexes:
        srow = store.query_one(
            "SELECT id, consecutive_gate_fails, prompt_revision_count, prompt_round "
            "FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (item_id, int(idx)),
        )
        if not srow:
            continue
        fails = int(srow.get("consecutive_gate_fails") or 0) + 1
        rev_count = int(srow.get("prompt_revision_count") or 0)
        if fails >= 3:
            if rev_count < 1:
                next_round = int(srow.get("prompt_round") or 1) + 1
                store.execute(
                    "UPDATE shots SET prompt_status='needs_revision', prompt_revision_count=1, "
                    "consecutive_gate_fails=0, prompt_round=?, updated_at=? WHERE id=?",
                    (next_round, t, srow["id"]),
                )
            else:
                store.execute(
                    "UPDATE shots SET prompt_status='needs_owner', consecutive_gate_fails=?, updated_at=? WHERE id=?",
                    (fails, t, srow["id"]),
                )
        else:
            store.execute(
                "UPDATE shots SET consecutive_gate_fails=?, updated_at=? WHERE id=?",
                (fails, t, srow["id"]),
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
                        "UPDATE shots SET board_status='red', red_open=0, updated_at=? "
                        "WHERE item_id=? AND index_num=? AND status != 'superseded'",
                        (t, row["item_id"], int(idx)),
                    )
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
    elif verdict == "pass":
        if kind == "keyframe":
            _approve_keyframe(store, row)
        elif kind == "clip":
            _approve_clip(store, row)


def _recompute(store, task_id: str) -> None:
    row = store.query_one("SELECT * FROM blind_gate_tasks WHERE task_id=?", (task_id,))
    if not row or row["status"] != "open":
        return
    scores = store.query(
        "SELECT total, hard_fail FROM blind_gate_scores WHERE task_id=?", (task_id,)
    )
    need = int(row["need_judges"])
    totals = [int(s["total"]) for s in scores]
    need_score = int(row["threshold"] or PASS_THRESHOLD)

    if len(scores) < need:
        # Early Fail Closure (Component 5 — bật cho Pipeline v2):
        # Từ 2 phiếu trở lên, nếu kể cả phiếu còn lại đều cho 100 mà trung bình
        # vẫn < threshold → chốt fail ngay lập tức.
        if len(scores) >= 2 and _item_pipeline_version(store, row["item_id"]) >= 2:
            remaining = need - len(scores)
            max_possible = round((sum(totals) + 100 * remaining) / need)
            if max_possible < need_score:
                early_avg = round(sum(totals) / len(totals))
                store.execute(
                    "UPDATE blind_gate_tasks SET status='failed', final_score=?, final_verdict='fail' "
                    "WHERE task_id=? AND status='open'",
                    (early_avg, task_id),
                )
                _apply_task_outcome(store, row, "fail")
        return

    final = round(sum(totals) / len(totals))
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
    """Dynamic Quorum Fallback: sau 30 phút chờ mà số muse online đủ điều kiện < 3
    và task đã có >= 2 phiếu thì tự chốt bằng trung bình 2 phiếu để không deadlock."""
    _ensure(store)
    wait_sec = (
        float(max_wait_sec)
        if max_wait_sec is not None
        else float(os.environ.get("VIDEO_BLIND_GATE_QUORUM_FALLBACK_SEC", "1800") or 1800)
    )
    now_ts = time.time()
    cutoff_task = now_ts - wait_sec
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

    open_rows = store.query(
        "SELECT * FROM blind_gate_tasks WHERE status='open' AND created_at <= ?",
        (cutoff_task,),
    )
    settled = 0
    for row in open_rows:
        need = int(row.get("need_judges") or DEFAULT_JUDGES)
        gen = (_artifact_author(store, row) or "").strip()
        eligible_online = [m for m in online_identities if m != gen]
        if len(eligible_online) >= need:
            continue
        scores = store.query(
            "SELECT total FROM blind_gate_scores WHERE task_id=?", (row["task_id"],)
        )
        min_votes = 1 if len(eligible_online) <= 1 else 2
        if len(scores) < min_votes:
            continue
        totals = [int(s["total"]) for s in scores]
        final = round(sum(totals) / len(totals))
        need_score = int(row.get("threshold") or PASS_THRESHOLD)
        verdict = "pass" if final >= need_score else "fail"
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

    dims: dict[str, int] = {}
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
    if hard_fail and not reason:
        raise GateError(422, "Hard fail phải kèm hard_fail_reason", "invalid_score")
    if hard_fail:
        dims = {k: 0 for k in DIMENSIONS}

    total = sum(dims.values())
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
        "readability,craft,hard_fail,hard_fail_reason,total,verdict,evidence,fix_instruction,created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "bgs_" + uuid.uuid4().hex[:12], task_id, judge,
            dims["fidelity"], dims["specificity"], dims["continuity"],
            dims["readability"], dims["craft"],
            1 if hard_fail else 0, reason or None, total, verdict, evidence,
            fix_instruction, time.time(),
        ),
    )
    # Hard fail là tuyệt đối, không phải chuyện trung bình cộng: một judge nói
    # "vẽ sai vật thật" là đủ để keyframe/clip mất trạng thái đã duyệt, không cần chờ
    # đủ 3 phiếu. Chờ đủ phiếu thì pipeline đã kịp ráp bằng ảnh/clip sai.
    if hard_fail:
        if row.get("artifact_kind") == "keyframe":
            _reject_keyframe(store, row)
        elif row.get("artifact_kind") == "clip":
            _reject_clip(store, row)
    _recompute(store, task_id)
    task = store.query_one("SELECT * FROM blind_gate_tasks WHERE task_id=?", (task_id,))
    count = store.query_one(
        "SELECT COUNT(*) AS n FROM blind_gate_scores WHERE task_id=?", (task_id,)
    )["n"]
    # Không trả điểm judge khác cho judge hiện tại — giữ mù.
    return {
        "ok": True,
        "task_id": task_id,
        "received": {"total": total, "verdict": verdict},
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

    if not critiques and not kf_reject:
        return None

    return {
        "task_id": task["task_id"] if task else None,
        "artifact_kind": task["artifact_kind"] if task else (artifact_kind or "keyframe"),
        "final_score": task.get("final_score") if task else None,
        "threshold": threshold,
        "weak_dimensions": weak_dimensions,
        "critiques": critiques,
        "keyframe_review_reject": kf_reject,
    }


def judge_stats(store, days: int = 7) -> dict[str, Any]:
    """Telemetry đo độ lệch (peer_bias) và hiệu chỉnh giữa các giám khảo."""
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
        judges_out.append({
            "judge": judge,
            "votes": n,
            "avg_score": round(avg_score, 2),
            "peer_bias": peer_bias,
            "hard_fail_rate": round(hard_fails / n, 3),
            "pass_rate_92": round(passes_92 / n, 3),
            "compared_tasks": len(biases),
            "flag": flag,
        })
    judges_out.sort(key=lambda j: (-j["votes"], j["judge"]))
    return {"days": days, "total_votes": len(rows), "judges": judges_out}
