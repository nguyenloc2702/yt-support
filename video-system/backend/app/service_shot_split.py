"""Shot-split planning & blind-gate materializer (`artifact_kind='shot_split'`).

Solves oversized shots (e.g. 36 × 30s shots causing 12fps Ken Burns loops in I2V)
without losing existing script/research/thumbnail/approved keyframes:
1. A Muse drafts one whole-job `split_plan.json` (4–12s sub-shots, 100% word fidelity).
2. 3 independent Muses (auto-expanding to 5 if >=5 eligible online within 5 min)
   blind-grade the plan via `RUBRIC_SPLIT_100@v1` (avg >= 90 & 0 hard fails).
3. Server deterministically materializes a new v2 item, copies fact_ledger /
   passed thumbnail / hero assets / marked reused keyframes, disables the old
   item in production_queue, and enables v2 immediately.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

from .config import data_dir, resolve_style_profile
from . import service_contract as contract
from .store import new_id

SHOT_SPLIT_ENABLED = True
SPLIT_PASS_THRESHOLD = 90
SPLIT_MIN_JUDGES = 3
SPLIT_MAX_JUDGES = 5
SPLIT_EXPAND_WINDOW_SEC = 300.0
SPLIT_MAX_ROUNDS = 3
SPLIT_LEASE_SEC = 900.0
SPLIT_ONLINE_WINDOW_SEC = 300.0

MIN_SUB_SHOT_SEC = 4.0
MAX_SUB_SHOT_SEC = 12.0
MIN_SUB_SHOT_WORDS = 4
MAX_SUB_SHOT_WORDS = 36

RUBRIC_SPLIT_NAME = "RUBRIC_SPLIT_100@v1"
SPLIT_DIMENSIONS: dict[str, int] = {
    "pacing": 30,
    "boundary_integrity": 25,
    "i2v_visualizability": 25,
    "reuse_accuracy": 20,
}
SPLIT_MEANING: dict[str, str] = {
    "pacing": "Nhịp cắt 6–10s hợp lý, hook 15s đầu nhanh, không chia đều máy móc (30)",
    "boundary_integrity": "Cắt đúng ranh giới câu/ý, không xé đôi con số hay mệnh đề (25)",
    "i2v_visualizability": "Mỗi visual_idea chỉ 1 hành động/vật thể rõ để I2V chuyển động thật (25)",
    "reuse_accuracy": "Đánh dấu reuse_keyframe=true đúng shot con khớp keyframe cũ (20)",
}

_DDL = """
CREATE TABLE IF NOT EXISTS shot_split_plans (
  id TEXT PRIMARY KEY,
  item_id TEXT NOT NULL,
  round INTEGER NOT NULL DEFAULT 1,
  author TEXT,
  status TEXT NOT NULL DEFAULT 'pending_draft',
  plan_json TEXT,
  shot_count INTEGER,
  gate_task_id TEXT,
  target_item_id TEXT,
  fix_instruction TEXT,
  claimed_by TEXT,
  claim_lease_until REAL,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
"""
_IDX = (
    "CREATE INDEX IF NOT EXISTS idx_shot_split_item_status "
    "ON shot_split_plans(item_id, status);"
)

_TOKEN_RE = re.compile(r"[A-Za-z0-9$%]+(?:\.[A-Za-z0-9%]+)*")


class ShotSplitError(Exception):
    def __init__(self, status_code: int, message: str, code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def ensure(store) -> None:
    store.execute(_DDL)
    store.execute(_IDX)


def _norm_tokens(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN_RE.findall(str(text or ""))]


def _source_shots(store, item_id: str) -> list[dict[str, Any]]:
    rows = store.query(
        "SELECT id, index_num, narration, audio_start_sec, audio_end_sec, "
        "shot_type, voice, beat_type, keyframe_status, keyframe_asset_id, keyframe_hash "
        "FROM shots WHERE item_id=? AND status!='superseded' ORDER BY index_num",
        (item_id,),
    )
    out: list[dict[str, Any]] = []
    for r in rows:
        idx = int(r["index_num"])
        dur = max(0.0, float(r.get("audio_end_sec") or 0.0) - float(r.get("audio_start_sec") or 0.0))
        kf_row = store.query_one(
            "SELECT seq_num, filename, sha256, image_asset_id FROM todo_images "
            "WHERE item_id=? AND kind='keyframe' AND (shot_index=? OR seq_num=?) "
            "ORDER BY CASE WHEN shot_index=? THEN 0 ELSE 1 END, seq_num DESC LIMIT 1",
            (item_id, idx, idx, idx),
        )
        kf_ok = bool(kf_row and (r.get("keyframe_status") or "").strip().lower() == "approved")
        out.append({
            "id": r["id"],
            "index_num": idx,
            "narration": str(r.get("narration") or "").strip(),
            "duration_sec": round(dur, 2),
            "shot_type": r.get("shot_type") or "scene",
            "voice": r.get("voice") or "narrator",
            "beat_type": r.get("beat_type"),
            "keyframe_approved": kf_ok,
            "keyframe_seq": int(kf_row["seq_num"]) if kf_ok else None,
            "keyframe_url": (
                f"/api/v1/todos/{item_id}/images/{int(kf_row['seq_num'])}/file?kind=keyframe"
                if kf_ok else None
            ),
            "keyframe_sha256": kf_row.get("sha256") if kf_ok else None,
            "keyframe_asset_id": kf_row.get("image_asset_id") if kf_ok else None,
            "keyframe_filename": kf_row.get("filename") if kf_ok else None,
        })
    return out


def enqueue(store, item_id: str, actor: str = "owner", *, pause_source: bool = True) -> dict[str, Any]:
    ensure(store)
    item = store.query_one("SELECT id, title, status FROM items WHERE id=?", (item_id,))
    if not item:
        raise ShotSplitError(404, f"Không tìm thấy item {item_id}.", "item_not_found")
    src = _source_shots(store, item_id)
    if not src:
        raise ShotSplitError(422, f"Item {item_id} không có shot nào để chia.", "no_shots")

    existing = store.query_one(
        "SELECT * FROM shot_split_plans WHERE item_id=? "
        "AND status IN ('pending_draft','in_review','approved','applied') "
        "ORDER BY created_at DESC LIMIT 1",
        (item_id,),
    )
    if existing:
        return status(store, item_id)

    now_ts = time.time()
    pid = "ssp_" + uuid.uuid4().hex[:12]
    with store.transaction():
        store.execute(
            "INSERT INTO shot_split_plans (id,item_id,round,status,created_at,updated_at) "
            "VALUES (?,?,1,'pending_draft',?,?)",
            (pid, item_id, now_ts, now_ts),
        )
        if pause_source:
            try:
                store.execute(
                    "UPDATE production_queue SET enabled=0 WHERE item_id=? AND finished_at IS NULL",
                    (item_id,),
                )
            except Exception:  # noqa: BLE001 — test DB có thể chưa có production_queue
                pass
        store.execute(
            "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                new_id("evt"),
                item_id,
                None,
                "shot_split.enqueued",
                actor,
                json.dumps({"plan_id": pid, "source_shots": len(src), "pause_source": pause_source}),
                now_ts,
            ),
        )
    return status(store, item_id)


def available_draft_count(store) -> int:
    if not SHOT_SPLIT_ENABLED:
        return 0
    try:
        ensure(store)
        now_ts = time.time()
        row = store.query_one(
            "SELECT COUNT(*) AS n FROM shot_split_plans "
            "WHERE status='pending_draft' "
            "AND (claimed_by IS NULL OR claim_lease_until IS NULL OR claim_lease_until < ?)",
            (now_ts,),
        )
        return int((row or {}).get("n") or 0)
    except Exception:  # noqa: BLE001
        return 0


def next_draft_task(store, caller: str) -> dict[str, Any] | None:
    """CAS-claim one pending `shot_split_draft` task for `caller`."""
    if not SHOT_SPLIT_ENABLED:
        return None
    ensure(store)
    now_ts = time.time()
    cands = store.query(
        "SELECT * FROM shot_split_plans WHERE status='pending_draft' "
        "AND (claimed_by IS NULL OR claim_lease_until IS NULL OR claim_lease_until < ? OR claimed_by=?) "
        "ORDER BY created_at ASC LIMIT 5",
        (now_ts, caller),
    )
    for row in cands:
        lease = now_ts + SPLIT_LEASE_SEC
        ok = store.cas_update(
            "UPDATE shot_split_plans SET claimed_by=?, claim_lease_until=?, updated_at=? "
            "WHERE id=? AND status='pending_draft' "
            "AND (claimed_by IS NULL OR claim_lease_until IS NULL OR claim_lease_until < ? OR claimed_by=?)",
            (caller, lease, now_ts, row["id"], now_ts, caller),
        )
        if not ok:
            continue
        item = store.query_one("SELECT id, title, style_lock_version FROM items WHERE id=?", (row["item_id"],))
        src = _source_shots(store, row["item_id"])
        return {
            "reason": "shot_split_draft",
            "item_id": row["item_id"],
            "claim_lease_until": lease,
            "claim_lease_sec": SPLIT_LEASE_SEC,
            "shot_split": {
                "plan_id": row["id"],
                "item_id": row["item_id"],
                "title": (item or {}).get("title"),
                "style_profile": (item or {}).get("style_lock_version") or "3d_exploded",
                "round": int(row["round"] or 1),
                "max_rounds": SPLIT_MAX_ROUNDS,
                "fix_instruction": row.get("fix_instruction"),
                "submit_endpoint": f"/api/v1/todos/{row['item_id']}/shot-split/plan",
                "source_shots": [
                    {
                        "source_shot_index": s["index_num"],
                        "narration": s["narration"],
                        "duration_sec": s["duration_sec"],
                        "keyframe_approved": s["keyframe_approved"],
                        "keyframe_url": s["keyframe_url"],
                    }
                    for s in src
                ],
                "rules": {
                    "min_sub_shot_sec": MIN_SUB_SHOT_SEC,
                    "max_sub_shot_sec": MAX_SUB_SHOT_SEC,
                    "target_sub_shot_sec": "6-10s",
                    "word_fidelity": "100% — ghép narration mọi shot con theo từng source_shot_index phải khớp nguyên văn narration gốc.",
                    "reuse_keyframe": "Tối đa 1 shot con cho mỗi source_shot_index được đặt reuse_keyframe=true (chỉ khi keyframe_approved=true).",
                    "visual_idea": "Mỗi shot con nêu 1 hành động/vật thể rõ ràng để I2V dễ làm chuyển động thật 24fps.",
                },
                "instruction": (
                    "Đọc toàn bộ `source_shots`, chia mỗi shot dài theo ranh giới câu/ý thành các shot con 4–12s "
                    "(ưu tiên 6–10s), giữ nguyên 100% từng từ/con số của `narration`, đánh dấu tối đa 1 shot con "
                    "`reuse_keyframe=true` nếu khớp ảnh keyframe cũ. Sau đó POST JSON "
                    "`{\"shots\": [{\"source_shot_index\": 1, \"sub_index\": 1, \"narration\": \"...\", "
                    "\"estimated_duration_sec\": 7.0, \"beat_type\": \"hook\", "
                    "\"visual_idea\": \"...\", \"reuse_keyframe\": true}, ...]}` lên `submit_endpoint`."
                ),
            },
        }
    return None


def validate_split_plan(store, item_id: str, raw_plan: dict[str, Any]) -> list[dict[str, Any]]:
    src = _source_shots(store, item_id)
    if not src:
        raise ShotSplitError(404, f"Item {item_id} không có shot gốc.", "no_shots")
    src_by_idx = {s["index_num"]: s for s in src}

    shots_in = raw_plan.get("shots")
    if not isinstance(shots_in, list) or not shots_in:
        raise ShotSplitError(422, "split_plan cần danh sách `shots` không rỗng.", "invalid_split_plan")

    cleaned: list[dict[str, Any]] = []
    by_source: dict[int, list[dict[str, Any]]] = {k: [] for k in src_by_idx}
    reuse_counts: dict[int, int] = {}

    for pos, raw in enumerate(shots_in, start=1):
        if not isinstance(raw, dict):
            raise ShotSplitError(422, f"Shot con #{pos} phải là object.", "invalid_split_plan")
        try:
            sidx = int(raw.get("source_shot_index"))
        except (TypeError, ValueError):
            raise ShotSplitError(422, f"Shot con #{pos} thiếu `source_shot_index`.", "invalid_split_plan")
        if sidx not in src_by_idx:
            raise ShotSplitError(422, f"source_shot_index={sidx} không tồn tại trong {item_id}.", "invalid_source_shot")
        nar = str(raw.get("narration") or "").strip()
        words = _norm_tokens(nar)
        if len(words) < MIN_SUB_SHOT_WORDS:
            raise ShotSplitError(
                422,
                f"Shot con #{pos} (src #{sidx}) narration quá ngắn ({len(words)} từ < {MIN_SUB_SHOT_WORDS}).",
                "sub_shot_too_short",
            )
        if len(words) > MAX_SUB_SHOT_WORDS:
            raise ShotSplitError(
                422,
                f"Shot con #{pos} (src #{sidx}) narration quá dài ({len(words)} từ > {MAX_SUB_SHOT_WORDS}). Hãy tách nhỏ thêm.",
                "sub_shot_too_long",
            )
        try:
            est = float(raw.get("estimated_duration_sec"))
        except (TypeError, ValueError):
            raise ShotSplitError(422, f"Shot con #{pos} (src #{sidx}) thiếu `estimated_duration_sec`.", "invalid_duration")
        if est < MIN_SUB_SHOT_SEC or est > MAX_SUB_SHOT_SEC:
            raise ShotSplitError(
                422,
                f"Shot con #{pos} (src #{sidx}) có estimated_duration_sec={est:.1f}s ngoài khoảng {MIN_SUB_SHOT_SEC:.0f}–{MAX_SUB_SHOT_SEC:.0f}s.",
                "sub_shot_duration_out_of_range",
            )
        visual_idea = str(raw.get("visual_idea") or "").strip()
        if len(visual_idea) < 10:
            raise ShotSplitError(
                422,
                f"Shot con #{pos} (src #{sidx}) cần `visual_idea` >= 10 ký tự mô tả 1 hành động/vật thể rõ.",
                "missing_visual_idea",
            )
        reuse_kf = bool(raw.get("reuse_keyframe"))
        if reuse_kf:
            if not src_by_idx[sidx]["keyframe_approved"]:
                raise ShotSplitError(
                    422,
                    f"source_shot_index={sidx} chưa có keyframe approved để reuse.",
                    "reuse_keyframe_unavailable",
                )
            reuse_counts[sidx] = reuse_counts.get(sidx, 0) + 1
            if reuse_counts[sidx] > 1:
                raise ShotSplitError(
                    422,
                    f"source_shot_index={sidx} chỉ được phép reuse_keyframe=true ở tối đa 1 shot con.",
                    "duplicate_reuse_keyframe",
                )
        entry = {
            "source_shot_index": sidx,
            "sub_index": int(raw.get("sub_index") or (len(by_source[sidx]) + 1)),
            "narration": nar,
            "estimated_duration_sec": round(est, 2),
            "beat_type": str(raw.get("beat_type") or "body").strip()[:40] or "body",
            "visual_idea": visual_idea,
            "reuse_keyframe": reuse_kf,
        }
        cleaned.append(entry)
        by_source[sidx].append(entry)

    # Ensure every source shot is present and concatenated narration matches 100%
    missing = [k for k, v in by_source.items() if not v]
    if missing:
        raise ShotSplitError(
            422,
            f"Thiếu source_shot_index trong split_plan: {missing[:10]}",
            "missing_source_shots",
        )
    for sidx, subs in sorted(by_source.items()):
        orig_tokens = _norm_tokens(src_by_idx[sidx]["narration"])
        joined_tokens = _norm_tokens(" ".join(x["narration"] for x in subs))
        if orig_tokens != joined_tokens:
            raise ShotSplitError(
                422,
                f"Narration của source_shot_index={sidx} bị mất/sai lệch từ hoặc số liệu "
                f"(gốc {len(orig_tokens)} từ, plan {len(joined_tokens)} từ). Phải giữ nguyên 100%.",
                "altered_words",
            )
    return cleaned


def submit_plan(store, item_id: str, author: str, body: dict[str, Any]) -> dict[str, Any]:
    ensure(store)
    row = store.query_one(
        "SELECT * FROM shot_split_plans WHERE item_id=? AND status='pending_draft' "
        "ORDER BY created_at DESC LIMIT 1",
        (item_id,),
    )
    if not row:
        raise ShotSplitError(404, f"Item {item_id} không có shot_split_plan đang chờ draft.", "plan_not_found")
    now_ts = time.time()
    holder = row.get("claimed_by")
    lease = float(row.get("claim_lease_until") or 0.0)
    if holder and holder != author and lease > now_ts:
        raise ShotSplitError(409, f"Plan đang do '{holder}' giữ.", "plan_taken")

    cleaned = validate_split_plan(store, item_id, body)
    plan_payload = {"source_item_id": item_id, "shots": cleaned}
    plan_json = json.dumps(plan_payload, ensure_ascii=False)

    from . import service_blind_gate as blind_gate

    gate_res = blind_gate.create_task(
        store,
        {
            "item_id": item_id,
            "artifact_kind": "shot_split",
            "artifact_seq": int(row["round"] or 1),
            "generator": author,
            "narration": f"Split plan round {int(row['round'] or 1)}: {len(cleaned)} sub-shots (4–12s)",
            "plan_id": row["id"],
        },
        creator=author,
    )
    task_id = gate_res["task_id"]
    with store.transaction():
        store.execute(
            "UPDATE shot_split_plans SET author=?, status='in_review', plan_json=?, "
            "shot_count=?, gate_task_id=?, claimed_by=NULL, claim_lease_until=NULL, updated_at=? "
            "WHERE id=?",
            (author, plan_json, len(cleaned), task_id, now_ts, row["id"]),
        )
        store.execute(
            "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                new_id("evt"),
                item_id,
                None,
                "shot_split.submitted",
                author,
                json.dumps({"plan_id": row["id"], "round": int(row["round"] or 1), "shot_count": len(cleaned), "task_id": task_id}),
                now_ts,
            ),
        )
    return {
        "ok": True,
        "plan_id": row["id"],
        "item_id": item_id,
        "round": int(row["round"] or 1),
        "shot_count": len(cleaned),
        "status": "in_review",
        "blind_gate_task_id": task_id,
    }


def should_wait_for_expanded_quorum(
    store, task_row: dict[str, Any], score_count: int, now_ts: float | None = None
) -> bool:
    """Adaptive 3→5 quorum for `shot_split` blind gate (D2).

    - `< 3` votes: always wait.
    - `>= 5` votes: always settle.
    - `3–4` votes: wait up to 5 min ONLY if >= 5 eligible online judges exist.
    """
    if score_count < SPLIT_MIN_JUDGES:
        return True
    if score_count >= SPLIT_MAX_JUDGES:
        return False
    t = now_ts if now_ts is not None else time.time()
    age = t - float(task_row.get("created_at") or t)
    if age >= SPLIT_EXPAND_WINDOW_SEC:
        return False
    author = str(task_row.get("generator") or "").strip()
    try:
        rows = store.query(
            "SELECT DISTINCT identity FROM muse_presence WHERE last_seen >= ?",
            (t - SPLIT_ONLINE_WINDOW_SEC,),
        )
        eligible = {str(r["identity"]) for r in rows if r.get("identity") and str(r["identity"]) != author}
        return len(eligible) >= SPLIT_MAX_JUDGES
    except Exception:  # noqa: BLE001
        return False


def build_artifact_payload(store, item_id: str, round_num: int) -> dict[str, Any]:
    ensure(store)
    row = store.query_one(
        "SELECT * FROM shot_split_plans WHERE item_id=? AND round=? ORDER BY updated_at DESC LIMIT 1",
        (item_id, int(round_num)),
    )
    if not row or not row.get("plan_json"):
        raise ShotSplitError(404, "Không tìm thấy split_plan artifact.", "plan_not_found")
    plan = json.loads(row["plan_json"])
    src = _source_shots(store, item_id)
    durs = [float(s["estimated_duration_sec"]) for s in plan.get("shots") or []]
    return {
        "round": int(round_num),
        "total_sub_shots": len(durs),
        "total_estimated_sec": round(sum(durs), 2),
        "min_sec": round(min(durs), 2) if durs else 0.0,
        "max_sec": round(max(durs), 2) if durs else 0.0,
        "avg_sec": round(sum(durs) / len(durs), 2) if durs else 0.0,
        "reused_keyframes_count": sum(1 for s in plan.get("shots") or [] if s.get("reuse_keyframe")),
        "plan": plan,
        "source_shots": [
            {
                "source_shot_index": s["index_num"],
                "narration": s["narration"],
                "duration_sec": s["duration_sec"],
                "keyframe_approved": s["keyframe_approved"],
                "keyframe_url": s["keyframe_url"],
            }
            for s in src
        ],
    }


def _copy_file_if_exists(src_path: Path, dest_path: Path) -> bool:
    if not src_path.exists():
        return False
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_path, dest_path)
    try:
        os.chmod(dest_path, 0o644)
    except OSError:
        pass
    return True


def _find_image_file(item_id: str, kind: str, seq_num: int) -> Path | None:
    img_dir = data_dir() / "objects" / item_id / "images"
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        cand = img_dir / f"{kind}_{seq_num:04d}{ext}"
        if cand.exists():
            return cand
    return None


def apply_approved_split_plan(store, plan_id: str) -> dict[str, Any]:
    """Deterministically materialize an approved `shot_split_plan` into a new v2 item."""
    ensure(store)
    row = store.query_one("SELECT * FROM shot_split_plans WHERE id=?", (plan_id,))
    if not row:
        raise ShotSplitError(404, f"Không tìm thấy plan {plan_id}.", "plan_not_found")
    if row.get("target_item_id"):
        return {"ok": True, "already_applied": True, "target_item_id": row["target_item_id"], "plan_id": plan_id}

    src_item_id = row["item_id"]
    src_item = store.query_one("SELECT * FROM items WHERE id=?", (src_item_id,))
    if not src_item:
        raise ShotSplitError(404, f"Không tìm thấy item gốc {src_item_id}.", "item_not_found")

    plan = json.loads(row["plan_json"] or "{}")
    sub_shots = plan.get("shots") or []
    src_list = _source_shots(store, src_item_id)
    src_map = {s["index_num"]: s for s in src_list}

    style_id = src_item.get("style_lock_version") or "3d_exploded"
    style_block = " ".join(resolve_style_profile(style_id)["style_block"].split())
    new_item_id = "itm_" + uuid.uuid4().hex[:12]
    new_title = f"{src_item['title']} (v2 · Split {len(sub_shots)} shots)"
    now_ts = time.time()
    total_est = sum(float(s["estimated_duration_sec"]) for s in sub_shots)

    # Prepare file copies outside transaction
    copied_kfs: dict[int, tuple[Path, str, int, str]] = {}
    for idx, sub in enumerate(sub_shots, start=1):
        if sub.get("reuse_keyframe"):
            s_info = src_map.get(int(sub["source_shot_index"]))
            if s_info and s_info.get("keyframe_approved") and s_info.get("keyframe_seq") is not None:
                src_p = _find_image_file(src_item_id, "keyframe", int(s_info["keyframe_seq"]))
                if src_p is not None:
                    dest_p = data_dir() / "objects" / new_item_id / "images" / f"keyframe_{idx:04d}{src_p.suffix.lower()}"
                    if _copy_file_if_exists(src_p, dest_p):
                        raw = dest_p.read_bytes()
                        copied_kfs[idx] = (dest_p, hashlib.sha256(raw).hexdigest(), len(raw), src_p.suffix.lower())

    thumb_row = store.query_one(
        "SELECT * FROM todo_images WHERE item_id=? AND kind='thumbnail' ORDER BY seq_num DESC LIMIT 1",
        (src_item_id,),
    )
    thumb_copy: tuple[Path, str, int, str] | None = None
    if thumb_row:
        src_tp = _find_image_file(src_item_id, "thumbnail", int(thumb_row["seq_num"]))
        if src_tp is not None:
            dest_tp = data_dir() / "objects" / new_item_id / "images" / f"thumbnail_0001{src_tp.suffix.lower()}"
            if _copy_file_if_exists(src_tp, dest_tp):
                traw = dest_tp.read_bytes()
                thumb_copy = (dest_tp, hashlib.sha256(traw).hexdigest(), len(traw), src_tp.suffix.lower())

    item_cols = {r["name"] for r in store.query("PRAGMA table_info(items)")}
    shot_cols = {r["name"] for r in store.query("PRAGMA table_info(shots)")}

    with store.transaction():
        cols_ins = ["id", "title", "type", "status", "style_lock_version", "created_at", "updated_at"]
        vals_ins: list[Any] = [new_item_id, new_title, src_item.get("type") or "script_en", "todo", style_id, now_ts, now_ts]
        if "pipeline_version" in item_cols:
            cols_ins.append("pipeline_version")
            vals_ins.append(2)
        if "audio_duration_sec" in item_cols:
            cols_ins.append("audio_duration_sec")
            vals_ins.append(round(total_est, 2))
        placeholders = ",".join("?" for _ in cols_ins)
        store.execute(
            f"INSERT INTO items ({','.join(cols_ins)}) VALUES ({placeholders})",
            tuple(vals_ins),
        )

        # Copy passed thumbnail + its blind gate pass record if present
        if thumb_copy and thumb_row:
            dest_tp, t_sha, t_size, t_ext = thumb_copy
            t_ast = new_id("ast")
            store.execute(
                "INSERT INTO assets (id,item_id,kind,storage_key,sha256,size,duration_s,provenance_engine,created_at) "
                "VALUES (?,?,?,?,?,?,NULL,'split_reuse',?)",
                (t_ast, new_item_id, "thumbnail", f"items/{new_item_id}/images/thumbnail_0001{t_ext}", t_sha, t_size, now_ts),
            )
            store.execute(
                "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,image_asset_id,filename,sha256,width,height,note,created_at,updated_at) "
                "VALUES (?,?,'thumbnail',1,NULL,?,?,?,?,?,?,?,?)",
                (
                    new_id("timg"),
                    new_item_id,
                    t_ast,
                    f"thumbnail_0001{t_ext}",
                    t_sha,
                    int(thumb_row.get("width") or 1280),
                    int(thumb_row.get("height") or 720),
                    f"Reused from {src_item_id}",
                    now_ts,
                    now_ts,
                ),
            )
            old_tg = store.query_one(
                "SELECT * FROM blind_gate_tasks WHERE item_id=? AND artifact_kind='thumbnail' AND status='passed' "
                "ORDER BY created_at DESC LIMIT 1",
                (src_item_id,),
            )
            if old_tg:
                store.execute(
                    "INSERT INTO blind_gate_tasks (task_id,item_id,artifact_kind,artifact_seq,generator,"
                    "narration,must_show_json,must_not_show_json,on_screen_text,duration_sec,rubric,"
                    "need_judges,status,final_score,final_verdict,created_by,created_at,threshold,artifact_sha) "
                    "VALUES (?,?,'thumbnail',1,?,?,?,?,?,NULL,?,?,'passed',?,'pass','split_reuse',?,?,?)",
                    (
                        "bgt_" + uuid.uuid4().hex[:12],
                        new_item_id,
                        old_tg.get("generator"),
                        old_tg.get("narration") or new_title,
                        old_tg.get("must_show_json") or "[]",
                        old_tg.get("must_not_show_json") or "[]",
                        old_tg.get("on_screen_text"),
                        old_tg.get("rubric") or "THUMBNAIL_100@v1",
                        int(old_tg.get("need_judges") or 2),
                        int(old_tg.get("final_score") or 90),
                        now_ts,
                        int(old_tg.get("threshold") or 90),
                        t_sha,
                    ),
                )

        # Copy sub-shots + reused keyframes
        cur_t = 0.0
        for idx, sub in enumerate(sub_shots, start=1):
            dur = float(sub["estimated_duration_sec"])
            start_s = round(cur_t, 2)
            end_s = round(cur_t + dur, 2)
            cur_t = end_s
            s_info = src_map.get(int(sub["source_shot_index"]), {})
            vp = f"{style_block} {sub['visual_idea']}".strip()
            s_id = new_id("sht")

            sc_cols = [
                "id", "item_id", "script_version", "index_num", "shot_type", "narration",
                "audio_start_sec", "audio_end_sec", "visual_prompt", "status", "created_at", "updated_at",
            ]
            sc_vals: list[Any] = [
                s_id, new_item_id, 1, idx, s_info.get("shot_type") or "scene",
                sub["narration"], start_s, end_s, vp, "pending", now_ts, now_ts,
            ]
            if "beat_type" in shot_cols:
                sc_cols.append("beat_type")
                sc_vals.append(sub.get("beat_type") or "body")
            if "voice" in shot_cols:
                sc_cols.append("voice")
                sc_vals.append(s_info.get("voice") or "narrator")
            if "board_status" in shot_cols:
                sc_cols.append("board_status")
                sc_vals.append("empty")
            if "prompt_status" in shot_cols:
                sc_cols.append("prompt_status")
                sc_vals.append("needs_revision" if idx in copied_kfs else "needs_draft")
            if "prompt_round" in shot_cols:
                sc_cols.append("prompt_round")
                sc_vals.append(1)

            if idx in copied_kfs:
                dest_p, kf_sha, kf_size, kf_ext = copied_kfs[idx]
                kf_ast = new_id("ast")
                store.execute(
                    "INSERT INTO assets (id,item_id,kind,storage_key,sha256,size,duration_s,provenance_engine,created_at) "
                    "VALUES (?,?,?,?,?,?,NULL,'split_reuse',?)",
                    (kf_ast, new_item_id, "keyframe", f"items/{new_item_id}/images/keyframe_{idx:04d}{kf_ext}", kf_sha, kf_size, now_ts),
                )
                store.execute(
                    "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,image_asset_id,filename,sha256,width,height,note,created_at,updated_at) "
                    "VALUES (?,?,'keyframe',?,?,?,?,?,1280,720,?,?,?)",
                    (
                        new_id("timg"),
                        new_item_id,
                        idx,
                        idx,
                        kf_ast,
                        f"keyframe_{idx:04d}{kf_ext}",
                        kf_sha,
                        f"Reused from {src_item_id} shot #{sub['source_shot_index']}",
                        now_ts,
                        now_ts,
                    ),
                )
                if "keyframe_status" in shot_cols:
                    sc_cols.append("keyframe_status")
                    sc_vals.append("approved")
                if "keyframe_asset_id" in shot_cols:
                    sc_cols.append("keyframe_asset_id")
                    sc_vals.append(kf_ast)
                if "keyframe_hash" in shot_cols:
                    sc_cols.append("keyframe_hash")
                    sc_vals.append(kf_sha)
                if "keyframe_command_hash" in shot_cols:
                    sc_cols.append("keyframe_command_hash")
                    sc_vals.append(contract.command_hash(vp))
                if "pregen_flag_json" in shot_cols:
                    sc_cols.append("pregen_flag_json")
                    sc_vals.append(json.dumps({
                        "flagged_by": "shot_split",
                        "issue_type": "weak_motion_prompt",
                        "scope": "motion_prompt_only",
                        "notes": f"Keyframe tái dùng từ {src_item_id} shot #{sub['source_shot_index']} — giữ nguyên ảnh, viết motion_prompt 3 nhịp chuẩn {dur:.1f}s.",
                        "suggested_addition": f"3 nhịp chuyển động rõ ràng cho thời lượng {dur:.1f}s (24fps, không static/Ken Burns).",
                        "flagged_at": now_ts,
                    }, ensure_ascii=False))
            else:
                if "keyframe_status" in shot_cols:
                    sc_cols.append("keyframe_status")
                    sc_vals.append("missing")

            s_ph = ",".join("?" for _ in sc_cols)
            store.execute(
                f"INSERT INTO shots ({','.join(sc_cols)}) VALUES ({s_ph})",
                tuple(sc_vals),
            )

        # Flip production_queue from old item to new v2 item
        try:
            store.execute(
                "UPDATE production_queue SET enabled=0, finished_at=? WHERE item_id=?",
                (now_ts, src_item_id),
            )
            store.execute(
                "INSERT INTO production_queue (item_id,enabled,enabled_at,enabled_by,finished_at,note) "
                "VALUES (?,1,?,'shot_split',NULL,?)",
                (new_item_id, now_ts, f"Split v2 from {src_item_id} ({len(sub_shots)} shots, {len(copied_kfs)} kf reused)"),
            )
        except Exception:  # noqa: BLE001 — test DB có thể chưa có production_queue
            pass

        store.execute(
            "UPDATE shot_split_plans SET status='applied', target_item_id=?, updated_at=? WHERE id=?",
            (new_item_id, now_ts, plan_id),
        )
        ev_payload = json.dumps({
            "plan_id": plan_id,
            "source_item_id": src_item_id,
            "target_item_id": new_item_id,
            "shot_count": len(sub_shots),
            "reused_keyframes": len(copied_kfs),
            "thumbnail_reused": bool(thumb_copy),
        }, ensure_ascii=False)
        for target in (src_item_id, new_item_id):
            store.execute(
                "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) "
                "VALUES (?,?,?,?,?,?,?)",
                (new_id("evt"), target, None, "shot_split.applied", "shot_split", ev_payload, now_ts),
            )

    return {
        "ok": True,
        "plan_id": plan_id,
        "source_item_id": src_item_id,
        "target_item_id": new_item_id,
        "shot_count": len(sub_shots),
        "reused_keyframes": len(copied_kfs),
        "thumbnail_reused": bool(thumb_copy),
    }


def on_gate_outcome(store, task_row: dict[str, Any], verdict: str) -> None:
    """Called by `service_blind_gate._apply_task_outcome` when a `shot_split` task closes."""
    ensure(store)
    item_id = task_row["item_id"]
    task_id = task_row["task_id"]
    row = store.query_one(
        "SELECT * FROM shot_split_plans WHERE gate_task_id=? OR (item_id=? AND status='in_review') "
        "ORDER BY updated_at DESC LIMIT 1",
        (task_id, item_id),
    )
    if not row:
        return
    if verdict == "pass":
        apply_approved_split_plan(store, row["id"])
        return

    # Fail -> collect fix_instruction from judges & reopen draft up to SPLIT_MAX_ROUNDS
    scores = store.query(
        "SELECT judge, total, hard_fail, hard_fail_reason, fix_instruction "
        "FROM blind_gate_scores WHERE task_id=? ORDER BY hard_fail DESC, total ASC",
        (task_id,),
    )
    fixes = [
        str(s.get("fix_instruction") or s.get("hard_fail_reason") or "").strip()
        for s in scores
        if (s.get("hard_fail") or int(s.get("total") or 0) < SPLIT_PASS_THRESHOLD)
        and str(s.get("fix_instruction") or s.get("hard_fail_reason") or "").strip()
    ]
    merged_fix = " | ".join(fixes)[:1500] or "Cải thiện nhịp cắt 6–10s, ranh giới câu và visual_idea dễ gen I2V."
    cur_round = int(row.get("round") or 1)
    now_ts = time.time()
    if cur_round >= SPLIT_MAX_ROUNDS:
        store.execute(
            "UPDATE shot_split_plans SET status='needs_owner', fix_instruction=?, "
            "claimed_by=NULL, claim_lease_until=NULL, updated_at=? WHERE id=?",
            (merged_fix, now_ts, row["id"]),
        )
    else:
        store.execute(
            "UPDATE shot_split_plans SET status='pending_draft', round=?, fix_instruction=?, "
            "claimed_by=NULL, claim_lease_until=NULL, updated_at=? WHERE id=?",
            (cur_round + 1, merged_fix, now_ts, row["id"]),
        )


def status(store, item_id: str) -> dict[str, Any]:
    ensure(store)
    row = store.query_one(
        "SELECT * FROM shot_split_plans WHERE item_id=? ORDER BY created_at DESC LIMIT 1",
        (item_id,),
    )
    if not row:
        return {"item_id": item_id, "status": "none", "plan": None}
    votes: list[dict[str, Any]] = []
    gate = None
    if row.get("gate_task_id"):
        g = store.query_one(
            "SELECT task_id, status, final_score, final_verdict, need_judges, created_at "
            "FROM blind_gate_tasks WHERE task_id=?",
            (row["gate_task_id"],),
        )
        if g:
            gate = dict(g)
            votes = [
                dict(v)
                for v in store.query(
                    "SELECT judge, total, verdict, hard_fail, hard_fail_reason, fix_instruction, created_at "
                    "FROM blind_gate_scores WHERE task_id=? ORDER BY created_at ASC",
                    (g["task_id"],),
                )
            ]
    return {
        "item_id": item_id,
        "plan_id": row["id"],
        "status": row["status"],
        "round": int(row["round"] or 1),
        "author": row.get("author"),
        "shot_count": row.get("shot_count"),
        "target_item_id": row.get("target_item_id"),
        "fix_instruction": row.get("fix_instruction"),
        "claimed_by": row.get("claimed_by"),
        "gate": gate,
        "votes": votes,
    }
