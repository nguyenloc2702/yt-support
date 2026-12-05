"""Blind scoring queue — giao chấm mù 95 cho muse, không cho self-judge.

Luồng:
  owner tạo task từ artefact (item_id/seq/kind) + narration + must_show/must_not_show
  → muse gọi `GET /api/v1/muse/blind-gate/next` nhận payload MÙ
  → muse chấm `POST /api/v1/muse/blind-gate/{task_id}/score`
  → server lấy min(3 judge), hard-fail = 0, lệch > 10 thì gọi thêm 2 judge.

Muse chỉ thấy: task_id, narration, must_show/must_not_show, on_screen_text,
duration, kind và URL artefact trung tính. Không thấy prompt, filename, model,
người upload, item_id, seq, hay điểm của judge khác.
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any

from . import service_contract as contract

RUBRIC = "RUBRIC_100@v1"
THUMBNAIL_RUBRIC = "THUMBNAIL_RUBRIC@v1"
PASS_THRESHOLD = 95
THUMBNAIL_PASS = 90
DEFAULT_JUDGES = 3
EXTRA_JUDGES = 2
DISAGREEMENT_LIMIT = 10
MAX_JUDGES = DEFAULT_JUDGES + EXTRA_JUDGES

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
    """Ảnh reference thật đang có cho shot của artefact này."""
    row = store.query_one(
        "SELECT shot_index FROM todo_images WHERE item_id=? AND kind=? AND seq_num=?",
        (item_id, kind, int(seq)),
    )
    if not row or row["shot_index"] is None:
        return set()
    refs = store.query(
        "SELECT seq_num FROM todo_images WHERE item_id=? AND kind='reference' AND shot_index=?",
        (item_id, int(row["shot_index"])),
    )
    return {int(r["seq_num"]) for r in refs}


def _blind_payload(row: dict[str, Any]) -> dict[str, Any]:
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
    }
    if row.get("anchor_seq") is not None:
        payload["keyframe_url"] = f"/api/v1/blind-gate/tasks/{row['task_id']}/keyframe"
        payload["continuity_clause"] = (
            "Clip phải TIẾP NỐI keyframe trong `keyframe_url`, không phải vẽ lại "
            "một vật khác. Đổi hình khối (mũi, cửa sổ, trunk, solar), đổi bố cục "
            "hoặc đổi ánh sáng chủ đạo → `continuity` = 0 và hard_fail. "
            "Mở cả hai rồi mới chấm."
        )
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


def next_task(store, judge: str) -> dict[str, Any]:
    _ensure(store)
    rows = store.query("SELECT * FROM blind_gate_tasks WHERE status='open' ORDER BY created_at")
    for row in rows:
        if row.get("generator") == judge:
            continue
        done = store.query_one(
            "SELECT 1 FROM blind_gate_scores WHERE task_id=? AND judge=?",
            (row["task_id"], judge),
        )
        if done:
            continue
        return {"task": _blind_payload(row), "reason": None}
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


def _reject_keyframe(store, row: dict[str, Any]) -> None:
    """Gate mù FAIL thì keyframe không còn là "đã duyệt".

    Su co 2026-12-05: gate cho keyframe shot 1 **0 điểm**, nhưng
    `shots.keyframe_status` vẫn là `approved` vì duyệt keyframe chạy bằng một
    đường phiếu cũ (2 approve) tách rời gate mù. Kết quả: cổng 95 không có
    răng — nó chỉ tạo ra báo cáo, còn pipeline vẫn đi tiếp.

    Chỉ hạ, không bao giờ nâng. Gate pass không tự duyệt; duyệt vẫn là việc
    của người.
    """
    if row.get("artifact_kind") != "keyframe":
        return
    img = store.query_one(
        "SELECT shot_index FROM todo_images WHERE item_id=? AND kind='keyframe' AND seq_num=?",
        (row["item_id"], int(row["artifact_seq"])),
    )
    shot_index = img["shot_index"] if img else int(row["artifact_seq"])
    if shot_index is None:
        return
    t = time.time()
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
        "UPDATE shots SET video_hash=NULL, video_asset_id=NULL, board_status='pending', "
        "generated_duration_sec=NULL, updated_at=? "
        "WHERE item_id=? AND index_num=? AND status != 'superseded'",
        (t, row["item_id"], int(shot_index)),
    )


def _recompute(store, task_id: str) -> None:
    row = store.query_one("SELECT * FROM blind_gate_tasks WHERE task_id=?", (task_id,))
    if not row or row["status"] != "open":
        return
    scores = store.query(
        "SELECT total FROM blind_gate_scores WHERE task_id=?", (task_id,)
    )
    need = int(row["need_judges"])
    if len(scores) < need:
        return
    totals = [int(s["total"]) for s in scores]
    spread = max(totals) - min(totals)
    if spread > DISAGREEMENT_LIMIT and need < MAX_JUDGES:
        store.execute(
            "UPDATE blind_gate_tasks SET need_judges=? WHERE task_id=? AND status='open'",
            (MAX_JUDGES, task_id),
        )
        return
    final = min(totals)
    need_score = int(row["threshold"] or PASS_THRESHOLD)
    verdict = "pass" if final >= need_score and spread <= DISAGREEMENT_LIMIT else "fail"
    status = "passed" if verdict == "pass" else "failed"
    store.execute(
        "UPDATE blind_gate_tasks SET status=?, final_score=?, final_verdict=? "
        "WHERE task_id=? AND status='open'",
        (status, final, verdict, task_id),
    )
    if verdict == "fail":
        _reject_keyframe(store, row)


def submit_score(store, task_id: str, judge: str, body: dict[str, Any]) -> dict[str, Any]:
    _ensure(store)
    row = store.query_one("SELECT * FROM blind_gate_tasks WHERE task_id=?", (task_id,))
    if not row:
        raise GateError(404, "Không tìm thấy task", "task_not_found")
    if row["status"] != "open":
        raise GateError(409, "Task đã đóng", "task_closed")
    if row.get("generator") == judge:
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
    if hard_fail and not reason:
        raise GateError(422, "Hard fail phải kèm hard_fail_reason", "invalid_score")
    if hard_fail:
        dims = {k: 0 for k in DIMENSIONS}

    total = sum(dims.values())
    need_score = int(row["threshold"] or PASS_THRESHOLD)
    verdict = "pass" if total >= need_score else ("weak" if total >= need_score - 15 else "fail")
    if hard_fail:
        verdict = "fail"

    store.execute(
        "INSERT INTO blind_gate_scores (id,task_id,judge,fidelity,specificity,continuity,"
        "readability,craft,hard_fail,hard_fail_reason,total,verdict,evidence,created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "bgs_" + uuid.uuid4().hex[:12], task_id, judge,
            dims["fidelity"], dims["specificity"], dims["continuity"],
            dims["readability"], dims["craft"],
            1 if hard_fail else 0, reason or None, total, verdict, evidence, time.time(),
        ),
    )
    # Hard fail là tuyệt đối, không phải chuyện trung bình cộng: một judge nói
    # "vẽ sai vật thật" là đủ để keyframe mất trạng thái đã duyệt, không cần chờ
    # đủ 3 phiếu. Chờ đủ phiếu thì pipeline đã kịp ráp bằng ảnh sai.
    if hard_fail:
        _reject_keyframe(store, row)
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
        "hard_fail_reason,total,verdict,evidence,created_at "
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

    Không cho phép đổi verdict pass nếu min thực tế < 95 — tránh owner lách luật.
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
    actual_min = min(int(s["total"]) for s in scores)
    need_score = int(row["threshold"] or PASS_THRESHOLD)
    if verdict == "pass" and actual_min < need_score:
        raise GateError(422, f"min thực tế {actual_min} < {need_score} — không thể chốt pass",
                        "verdict_conflict")
    final = actual_min if verdict == "pass" else (row["final_score"] if row["final_score"] is not None else actual_min)
    store.execute(
        "UPDATE blind_gate_tasks SET status=?, final_score=?, final_verdict=? WHERE task_id=?",
        ("passed" if verdict == "pass" else "failed", final, verdict, task_id),
    )
    if verdict == "fail":
        _reject_keyframe(store, row)
    res = result(store, task_id)
    res["closed_by"] = actor
    return res
