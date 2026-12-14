"""Shadow Prompt Pilot — non-blocking blind A/B test of Muse-authored prompts vs original prompts.

Runs in two isolated tables (`shadow_prompt_tasks`, `shadow_prompt_reviews`) and
NEVER mutates `shots`. Throttled by `MAX_ACTIVE_GLOBAL = 1` and
`CALLER_COOLDOWN_SEC = 600` so live production continues uninterrupted.
"""
from __future__ import annotations

import hashlib
import time
import uuid
from typing import Any

from . import service_contract as contract
from .config import resolve_style_profile

LEASE_SEC = 600
CALLER_COOLDOWN_SEC = 600
MAX_ACTIVE_GLOBAL = 1
DEFAULT_NEED_REVIEWS = 2

_DDL_TASKS = """
CREATE TABLE IF NOT EXISTS shadow_prompt_tasks (
  task_id TEXT PRIMARY KEY,
  item_id TEXT NOT NULL,
  shot_index INTEGER NOT NULL,
  status TEXT NOT NULL,
  author TEXT,
  visual_prompt TEXT,
  motion_prompt TEXT,
  claimed_by TEXT,
  claim_lease_until REAL,
  need_reviews INTEGER NOT NULL DEFAULT 2,
  avg_muse_score REAL,
  avg_orig_score REAL,
  winner TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL,
  UNIQUE(item_id, shot_index)
)
"""

_DDL_REVIEWS = """
CREATE TABLE IF NOT EXISTS shadow_prompt_reviews (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  reviewer TEXT NOT NULL,
  a_is_muse INTEGER NOT NULL,
  muse_score INTEGER NOT NULL,
  orig_score INTEGER NOT NULL,
  preferred TEXT NOT NULL,
  reason TEXT NOT NULL,
  created_at REAL NOT NULL,
  UNIQUE(task_id, reviewer)
)
"""


class ShadowPromptError(Exception):
    def __init__(self, status_code: int, message: str, code: str = "shadow_prompt_error"):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def _ensure(store) -> None:
    store.execute(_DDL_TASKS)
    store.execute(_DDL_REVIEWS)


def _a_is_muse(task_id: str, caller: str) -> bool:
    digest = hashlib.sha256(f"{task_id}:{caller}".encode("utf-8")).digest()
    return (digest[0] % 2) == 0


def _shot_context(store, item_id: str, shot_index: int) -> dict[str, Any]:
    item = store.query_one(
        "SELECT style_lock_version FROM items WHERE id=?", (item_id,)
    ) or {}
    profile = resolve_style_profile(item.get("style_lock_version"))
    shot = store.query_one(
        "SELECT index_num, shot_type, narration, visual_prompt, audio_start_sec, audio_end_sec "
        "FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
        (item_id, int(shot_index)),
    ) or {}
    prev_row = store.query_one(
        "SELECT narration FROM shots WHERE item_id=? AND index_num<? AND status != 'superseded' "
        "ORDER BY index_num DESC LIMIT 1",
        (item_id, int(shot_index)),
    )
    next_row = store.query_one(
        "SELECT narration FROM shots WHERE item_id=? AND index_num>? AND status != 'superseded' "
        "ORDER BY index_num ASC LIMIT 1",
        (item_id, int(shot_index)),
    )
    refs_rows = store.query(
        "SELECT seq_num, note FROM todo_images WHERE item_id=? AND kind='reference' AND shot_index=? "
        "ORDER BY seq_num",
        (item_id, int(shot_index)),
    )
    refs = []
    for r in refs_rows:
        note = str(r.get("note") or "").strip() or None
        unverified = contract.is_unverified(note)
        refs.append({
            "seq_num": int(r["seq_num"]),
            # Tiêu đề tìm kiếm không phải mô tả vật thật — xem
            # service_contract.is_unverified. Đưa nó vào `note` thì người viết
            # tưởng phải nhắc "iss071e581990" trong lệnh gen.
            "note": None if unverified else note,
            "unverified_title": (note or "").split("]", 1)[-1].strip() if unverified else None,
            "url": f"/api/v1/todos/{item_id}/images/{int(r['seq_num'])}/file?kind=reference",
        })
    start_s = float(shot.get("audio_start_sec") or 0.0)
    end_s = float(shot.get("audio_end_sec") or 0.0)
    duration_sec = round(max(0.0, end_s - start_s), 2) if end_s > start_s else None
    return {
        "shot_type": shot.get("shot_type") or "scene",
        "duration_sec": duration_sec,
        "narration": shot.get("narration") or "",
        "prev_narration": (prev_row or {}).get("narration"),
        "next_narration": (next_row or {}).get("narration"),
        "original_visual_prompt": shot.get("visual_prompt") or "",
        "style_profile": profile["id"],
        "style_block": profile["style_block"],
        "references": refs,
    }


def seed_item(store, item_id: str, shot_indexes: list[int], *, need_reviews: int = DEFAULT_NEED_REVIEWS) -> dict[str, Any]:
    """Seed isolated shadow prompt tasks for selected shots of `item_id`."""
    _ensure(store)
    item = store.query_one("SELECT id FROM items WHERE id=?", (item_id,))
    if not item:
        raise ShadowPromptError(404, f"Không tìm thấy item {item_id}", "item_not_found")
    now = time.time()
    created: list[dict[str, Any]] = []
    skipped: list[int] = []
    for raw_idx in shot_indexes:
        idx = int(raw_idx)
        shot = store.query_one(
            "SELECT index_num FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (item_id, idx),
        )
        if not shot:
            skipped.append(idx)
            continue
        existing = store.query_one(
            "SELECT task_id FROM shadow_prompt_tasks WHERE item_id=? AND shot_index=?",
            (item_id, idx),
        )
        if existing:
            skipped.append(idx)
            continue
        tid = "spt_" + uuid.uuid4().hex[:12]
        store.execute(
            "INSERT INTO shadow_prompt_tasks "
            "(task_id,item_id,shot_index,status,need_reviews,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (tid, item_id, idx, "needs_draft", int(need_reviews), now, now),
        )
        created.append({"task_id": tid, "shot_index": idx})
    return {"ok": True, "item_id": item_id, "created": created, "skipped": skipped}


def _caller_on_cooldown(store, caller: str, now: float) -> bool:
    cutoff = now - CALLER_COOLDOWN_SEC
    recent_draft = store.query_one(
        "SELECT 1 FROM shadow_prompt_tasks WHERE author=? AND updated_at > ? LIMIT 1",
        (caller, cutoff),
    )
    if recent_draft:
        return True
    recent_rev = store.query_one(
        "SELECT 1 FROM shadow_prompt_reviews WHERE reviewer=? AND created_at > ? LIMIT 1",
        (caller, cutoff),
    )
    return bool(recent_rev)


def next_task(store, caller: str) -> dict[str, Any] | None:
    """Return at most 1 throttled shadow prompt task (review first, then draft), or None."""
    _ensure(store)
    now = time.time()
    active_leases = store.query_one(
        "SELECT COUNT(*) AS n FROM shadow_prompt_tasks "
        "WHERE status != 'done' AND claim_lease_until IS NOT NULL AND claim_lease_until > ?",
        (now,),
    )
    if active_leases and int(active_leases["n"]) >= MAX_ACTIVE_GLOBAL:
        return None
    if _caller_on_cooldown(store, caller, now):
        return None

    # 1. Cross-review pending drafts first (author != caller, not already reviewed).
    review_rows = store.query(
        "SELECT * FROM shadow_prompt_tasks "
        "WHERE status='needs_review' AND (claimed_by IS NULL OR claim_lease_until IS NULL OR claim_lease_until <= ?) "
        "ORDER BY created_at ASC",
        (now,),
    )
    for row in review_rows:
        if row.get("author") == caller:
            continue
        already = store.query_one(
            "SELECT 1 FROM shadow_prompt_reviews WHERE task_id=? AND reviewer=?",
            (row["task_id"], caller),
        )
        if already:
            continue
        lease_until = now + LEASE_SEC
        changed = store.execute(
            "UPDATE shadow_prompt_tasks SET claimed_by=?, claim_lease_until=?, updated_at=? "
            "WHERE task_id=? AND status='needs_review' "
            "AND (claimed_by IS NULL OR claim_lease_until IS NULL OR claim_lease_until <= ?)",
            (caller, lease_until, now, row["task_id"], now),
        )
        if not changed:
            continue
        ctx = _shot_context(store, row["item_id"], row["shot_index"])
        muse_prompt = f"{row.get('visual_prompt') or ''}\nAnimation: {row.get('motion_prompt') or ''}".strip()
        orig_prompt = ctx["original_visual_prompt"]
        a_is_muse = _a_is_muse(row["task_id"], caller)
        prompt_a = muse_prompt if a_is_muse else orig_prompt
        prompt_b = orig_prompt if a_is_muse else muse_prompt
        return {
            "reason": "shadow_prompt_review",
            "item_id": row["item_id"],
            "claim_lease_until": lease_until,
            "payload": {
                "task_id": row["task_id"],
                "mode": "review",
                "submit_endpoint": f"/api/v1/muse/shadow-prompts/{row['task_id']}/review",
                "shot_type": ctx["shot_type"],
                "duration_sec": ctx["duration_sec"],
                "narration": ctx["narration"],
                "prev_narration": ctx["prev_narration"],
                "next_narration": ctx["next_narration"],
                "style_profile": ctx["style_profile"],
                "references": ctx["references"],
                "prompt_a": prompt_a,
                "prompt_b": prompt_b,
                "instruction": (
                    "NHIỆM VỤ THỬ NGHIỆM CHẤM CHÉO MÙ (không ảnh hưởng job chính): "
                    "Đọc `narration` (+ ngữ cảnh trước/sau) và `references`, rồi chấm điểm 0–100 "
                    "cho `prompt_a` và `prompt_b` theo 4 tiêu chí: (1) Đúng ý câu thoại, "
                    "(2) Bám sát hình khối thật trong references, (3) Có animation chủ thể thật "
                    "(CẤM Ken Burns / ảnh tĩnh lia máy), (4) Gọn sạch, dễ gen không lỗi tay/chữ. "
                    "Nộp JSON {\"score_a\": int, \"score_b\": int, \"preferred\": \"A\"|\"B\"|\"tie\", "
                    "\"reason\": \"...\"} về `submit_endpoint`."
                ),
            },
        }

    # 2. Draft tasks for shots needing a Muse-authored prompt.
    draft_rows = store.query(
        "SELECT * FROM shadow_prompt_tasks "
        "WHERE status='needs_draft' AND (claimed_by IS NULL OR claim_lease_until IS NULL OR claim_lease_until <= ?) "
        "ORDER BY created_at ASC",
        (now,),
    )
    for row in draft_rows:
        lease_until = now + LEASE_SEC
        changed = store.execute(
            "UPDATE shadow_prompt_tasks SET claimed_by=?, claim_lease_until=?, updated_at=? "
            "WHERE task_id=? AND status='needs_draft' "
            "AND (claimed_by IS NULL OR claim_lease_until IS NULL OR claim_lease_until <= ?)",
            (caller, lease_until, now, row["task_id"], now),
        )
        if not changed:
            continue
        ctx = _shot_context(store, row["item_id"], row["shot_index"])
        return {
            "reason": "shadow_prompt_draft",
            "item_id": row["item_id"],
            "claim_lease_until": lease_until,
            "payload": {
                "task_id": row["task_id"],
                "mode": "draft",
                "submit_endpoint": f"/api/v1/muse/shadow-prompts/{row['task_id']}/draft",
                "shot_type": ctx["shot_type"],
                "duration_sec": ctx["duration_sec"],
                "narration": ctx["narration"],
                "prev_narration": ctx["prev_narration"],
                "next_narration": ctx["next_narration"],
                "style_profile": ctx["style_profile"],
                "style_block": ctx["style_block"],
                "references": ctx["references"],
                "instruction": (
                    "NHIỆM VỤ THỬ NGHIỆM VIẾT PROMPT (shadow, không gen ảnh thật): "
                    "Đọc `narration`, ngữ cảnh `prev_narration`/`next_narration` và mở hết `references` "
                    "(nếu có). Viết 1 cặp prompt chuẩn để gen ảnh + clip: "
                    "`visual_prompt` PHẢI bắt đầu bằng nguyên văn `style_block`, tả rõ chủ thể chính, "
                    "chi tiết vật thật trong `references`, không chứa text/chữ; "
                    "`motion_prompt` PHẢI tả animation chủ thể thật từ đầu đến cuối clip (CẤM Ken Burns / "
                    "lia máy ảnh tĩnh). Nộp JSON {\"visual_prompt\": \"...\", \"motion_prompt\": \"...\"} "
                    "về `submit_endpoint`."
                ),
            },
        }
    return None


def submit_draft(store, task_id: str, caller: str, body: dict[str, Any]) -> dict[str, Any]:
    _ensure(store)
    row = store.query_one("SELECT * FROM shadow_prompt_tasks WHERE task_id=?", (task_id,))
    if not row:
        raise ShadowPromptError(404, "Không tìm thấy shadow task", "task_not_found")
    if row["status"] != "needs_draft":
        raise ShadowPromptError(409, "Task đã có bản draft", "already_drafted")

    visual_prompt = str(body.get("visual_prompt") or "").strip()
    motion_prompt = str(body.get("motion_prompt") or "").strip()
    if len(visual_prompt) < 40:
        raise ShadowPromptError(422, "visual_prompt quá ngắn (tối thiểu 40 ký tự)", "invalid_draft")
    if len(motion_prompt) < 15:
        raise ShadowPromptError(422, "motion_prompt quá ngắn (tối thiểu 15 ký tự)", "invalid_draft")

    now = time.time()
    store.execute(
        "UPDATE shadow_prompt_tasks SET status='needs_review', author=?, visual_prompt=?, "
        "motion_prompt=?, claimed_by=NULL, claim_lease_until=NULL, updated_at=? WHERE task_id=?",
        (caller, visual_prompt, motion_prompt, now, task_id),
    )
    return {"ok": True, "task_id": task_id, "status": "needs_review", "author": caller}


def submit_review(store, task_id: str, caller: str, body: dict[str, Any]) -> dict[str, Any]:
    _ensure(store)
    row = store.query_one("SELECT * FROM shadow_prompt_tasks WHERE task_id=?", (task_id,))
    if not row:
        raise ShadowPromptError(404, "Không tìm thấy shadow task", "task_not_found")
    if row["status"] != "needs_review":
        raise ShadowPromptError(409, "Task không ở trạng thái chờ chấm", "task_not_reviewable")
    if row.get("author") == caller:
        raise ShadowPromptError(403, "Không được tự chấm prompt của chính mình", "self_review")

    exists = store.query_one(
        "SELECT 1 FROM shadow_prompt_reviews WHERE task_id=? AND reviewer=?",
        (task_id, caller),
    )
    if exists:
        raise ShadowPromptError(409, "Bạn đã chấm task này rồi", "already_reviewed")

    raw_a = body.get("score_a")
    raw_b = body.get("score_b")
    if isinstance(raw_a, bool) or not isinstance(raw_a, (int, float)):
        raise ShadowPromptError(422, "Thiếu score_a (0..100)", "invalid_review")
    if isinstance(raw_b, bool) or not isinstance(raw_b, (int, float)):
        raise ShadowPromptError(422, "Thiếu score_b (0..100)", "invalid_review")
    score_a = int(raw_a)
    score_b = int(raw_b)
    if not (0 <= score_a <= 100 and 0 <= score_b <= 100):
        raise ShadowPromptError(422, "score_a và score_b phải trong 0..100", "invalid_review")

    pref_raw = str(body.get("preferred") or "").strip()
    if pref_raw not in {"A", "B", "tie"}:
        raise ShadowPromptError(422, "preferred phải là A|B|tie", "invalid_review")
    reason = str(body.get("reason") or "").strip()
    if len(reason) < 10:
        raise ShadowPromptError(422, "Cần reason cụ thể (>=10 ký tự)", "invalid_review")

    a_is_muse = _a_is_muse(task_id, caller)
    muse_score = score_a if a_is_muse else score_b
    orig_score = score_b if a_is_muse else score_a
    if pref_raw == "tie":
        preferred = "tie"
    elif (pref_raw == "A" and a_is_muse) or (pref_raw == "B" and not a_is_muse):
        preferred = "muse"
    else:
        preferred = "original"

    now = time.time()
    store.execute(
        "INSERT INTO shadow_prompt_reviews "
        "(id,task_id,reviewer,a_is_muse,muse_score,orig_score,preferred,reason,created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (
            "spr_" + uuid.uuid4().hex[:12], task_id, caller,
            1 if a_is_muse else 0, muse_score, orig_score, preferred, reason, now,
        ),
    )

    revs = store.query(
        "SELECT muse_score, orig_score FROM shadow_prompt_reviews WHERE task_id=?",
        (task_id,),
    )
    need = int(row.get("need_reviews") or DEFAULT_NEED_REVIEWS)
    if len(revs) >= need:
        avg_muse = round(sum(int(r["muse_score"]) for r in revs) / len(revs), 1)
        avg_orig = round(sum(int(r["orig_score"]) for r in revs) / len(revs), 1)
        if avg_muse > avg_orig + 0.5:
            winner = "muse"
        elif avg_orig > avg_muse + 0.5:
            winner = "original"
        else:
            winner = "tie"
        store.execute(
            "UPDATE shadow_prompt_tasks SET status='done', avg_muse_score=?, avg_orig_score=?, "
            "winner=?, claimed_by=NULL, claim_lease_until=NULL, updated_at=? WHERE task_id=?",
            (avg_muse, avg_orig, winner, now, task_id),
        )
        status = "done"
    else:
        store.execute(
            "UPDATE shadow_prompt_tasks SET claimed_by=NULL, claim_lease_until=NULL, updated_at=? "
            "WHERE task_id=?",
            (now, task_id),
        )
        status = "needs_review"

    return {
        "ok": True,
        "task_id": task_id,
        "status": status,
        "reviews_submitted": len(revs),
        "need_reviews": need,
    }


def report(store, item_id: str | None = None) -> dict[str, Any]:
    _ensure(store)
    if item_id:
        tasks = store.query(
            "SELECT * FROM shadow_prompt_tasks WHERE item_id=? ORDER BY shot_index ASC",
            (item_id,),
        )
    else:
        tasks = store.query(
            "SELECT * FROM shadow_prompt_tasks ORDER BY item_id ASC, shot_index ASC"
        )

    items_out: list[dict[str, Any]] = []
    muse_scores: list[float] = []
    orig_scores: list[float] = []
    counts = {
        "total": len(tasks),
        "needs_draft": 0,
        "needs_review": 0,
        "done": 0,
        "muse_wins": 0,
        "orig_wins": 0,
        "ties": 0,
    }
    for t in tasks:
        st = t["status"]
        if st in counts:
            counts[st] += 1
        w = t.get("winner")
        if w == "muse":
            counts["muse_wins"] += 1
        elif w == "original":
            counts["orig_wins"] += 1
        elif w == "tie":
            counts["ties"] += 1
        if t.get("avg_muse_score") is not None:
            muse_scores.append(float(t["avg_muse_score"]))
        if t.get("avg_orig_score") is not None:
            orig_scores.append(float(t["avg_orig_score"]))

        shot_row = store.query_one(
            "SELECT narration, visual_prompt FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (t["item_id"], int(t["shot_index"])),
        ) or {}
        revs = store.query(
            "SELECT reviewer, muse_score, orig_score, preferred, reason, created_at "
            "FROM shadow_prompt_reviews WHERE task_id=? ORDER BY created_at ASC",
            (t["task_id"],),
        )
        items_out.append({
            "task_id": t["task_id"],
            "item_id": t["item_id"],
            "shot_index": int(t["shot_index"]),
            "status": st,
            "author": t.get("author"),
            "avg_muse_score": t.get("avg_muse_score"),
            "avg_orig_score": t.get("avg_orig_score"),
            "winner": w,
            "narration": shot_row.get("narration"),
            "muse_visual_prompt": t.get("visual_prompt"),
            "muse_motion_prompt": t.get("motion_prompt"),
            "original_visual_prompt": shot_row.get("visual_prompt"),
            "reviews": revs,
        })

    return {
        "summary": {
            **counts,
            "avg_muse_score": round(sum(muse_scores) / len(muse_scores), 1) if muse_scores else None,
            "avg_orig_score": round(sum(orig_scores) / len(orig_scores), 1) if orig_scores else None,
        },
        "tasks": items_out,
    }
