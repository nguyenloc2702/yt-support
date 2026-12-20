"""P1-5 — Giao thức chấm bản ráp cuối: 2 giám khảo + smart quorum (D11).

- 2 giám khảo ĐÃ CALIBRATE (có bias anchor) chấm RUBRIC_100 (5 chiều) trên bản
  final + contact sheet; không tự chấm bản do chính mình ráp/đạo diễn.
- Lệch ≤ 8 điểm và cùng kết luận → chốt ngay (mean đã trừ bias anchor).
- Lệch > 8 hoặc trái kết luận → cần phiếu thứ 3; xong 3 phiếu thì chốt mean.
- Phase A report-only. Phase B (`VIDEO_FINAL_QC_BLOCK=1`): assembler giữ item ở
  `assembling` chờ phiếu; pass → tự chuyển `completed`; fail → ghi fix_instruction,
  tối đa 3 vòng rồi `needs_owner` (event todo.final_qc_needs_owner).
- Mỗi lượt ráp lại (event todo.final_qc mới) mở vòng chấm mới — phiếu cũ trước
  mốc đó không tính.
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any

from . import service_final_qc as final_qc
from .store import Store

DIMS_CAPS = {
    "fidelity": 30, "specificity": 20, "continuity": 20, "readability": 15, "craft": 15,
}
# D13 — sàn từng chiều để pass (dù tổng ≥92)
DIMS_FLOORS = {
    "fidelity": 28, "specificity": 18, "continuity": 18, "readability": 14, "craft": 14,
}
PASS_THRESHOLD = 92
SMART_QUORUM_SPREAD = 8
NEED_JUDGES = 2
MAX_JUDGES = 3
MAX_REMEDIATION_ROUNDS = 3

_DDL = """
CREATE TABLE IF NOT EXISTS final_qc_reviews (
  id TEXT PRIMARY KEY,
  item_id TEXT NOT NULL,
  reviewer TEXT NOT NULL,
  fidelity INTEGER NOT NULL,
  specificity INTEGER NOT NULL,
  continuity INTEGER NOT NULL,
  readability INTEGER NOT NULL,
  craft INTEGER NOT NULL,
  total INTEGER NOT NULL,
  verdict TEXT NOT NULL,
  evidence TEXT NOT NULL,
  fix_instruction TEXT,
  created_at REAL NOT NULL,
  UNIQUE(item_id, reviewer)
)
"""


class FinalReviewError(Exception):
    def __init__(self, status_code: int, message: str, code: str = "final_review_error") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def ensure(store: Store) -> None:
    store.execute(_DDL)


def _latest_qc_event_at(store: Store, item_id: str) -> float:
    try:
        row = store.query_one(
            "SELECT MAX(at) AS t FROM events WHERE item_id=? AND type='todo.final_qc'",
            (item_id,),
        ) or {}
        return float(row.get("t") or 0.0)
    except Exception:  # noqa: BLE001
        return 0.0


def _bias(store: Store, reviewer: str) -> float | None:
    try:
        from . import service_blind_gate as bg

        bias = bg.anchor_bias(store, reviewer)
        return float(bias) if bias is not None else None
    except Exception:  # noqa: BLE001
        return None


def _adjusted(store: Store, reviewer: str, total: int) -> int:
    bias = _bias(store, reviewer)
    if bias is None:
        return int(total)
    return max(0, min(100, int(round(total - bias))))


def _emit(store: Store, item_id: str, event_type: str, actor: str, payload: dict[str, Any]) -> None:
    try:
        store.execute(
            "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) "
            "VALUES (?,?,?,?,?,?,?)",
            ("evt_" + uuid.uuid4().hex[:12], item_id, None, event_type, actor,
             json.dumps(payload, ensure_ascii=False), time.time()),
        )
    except Exception:  # noqa: BLE001 — log lỗi không được làm hỏng phiếu
        pass


def submit_final_review(
    store: Store, item_id: str, reviewer: str, body: dict[str, Any]
) -> dict[str, Any]:
    ensure(store)
    item = store.query_one("SELECT * FROM items WHERE id=?", (item_id,))
    if not item:
        raise FinalReviewError(404, f"Không tìm thấy item {item_id}.", "item_not_found")
    if (item.get("status") or "") not in {"completed", "assembling"}:
        raise FinalReviewError(
            409,
            f"Item đang ở trạng thái {item.get('status')!r} — chỉ chấm bản final khi "
            "đã ráp xong (completed/assembling).",
            "item_not_reviewable",
        )
    before = summary(store, item_id)
    if before["status"] == "settled":
        raise FinalReviewError(409, "Vòng chấm bản final đã chốt.", "already_settled")
    if before["judges"] >= MAX_JUDGES:
        raise FinalReviewError(409, "Đã đủ 3 phiếu cho vòng này.", "round_complete")
    if store.query_one(
        "SELECT 1 FROM final_qc_reviews WHERE item_id=? AND reviewer=?", (item_id, reviewer)
    ):
        raise FinalReviewError(409, "Giám khảo này đã chấm bản final của item.", "already_reviewed")

    # Không tự chấm bản do chính mình ráp/đạo diễn (todo.final_qc actor).
    try:
        actors = {
            str(r.get("actor") or "")
            for r in store.query(
                "SELECT actor FROM events WHERE item_id=? AND type IN ('todo.final_qc','todo.assembled')",
                (item_id,),
            )
        }
        if reviewer in actors:
            raise FinalReviewError(
                403, "Không được chấm bản final do chính mình ráp.", "self_review_forbidden"
            )
    except FinalReviewError:
        raise
    except Exception:  # noqa: BLE001
        pass

    # D11: chỉ giám khảo đã calibrate (chấm đủ ANCHOR_MIN anchor) mới chấm final.
    if _bias(store, reviewer) is None:
        raise FinalReviewError(
            422,
            "Giám khảo chưa calibrate: chấm đủ anchor (GET /api/v1/gate/anchors/next) "
            "trước khi chấm bản ráp cuối.",
            "judge_not_calibrated",
        )

    dims: dict[str, int] = {}
    for key, cap in DIMS_CAPS.items():
        raw = body.get(key)
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise FinalReviewError(422, f"Thiếu điểm `{key}`.", "invalid_score")
        val = int(raw)
        if val < 0 or val > cap:
            raise FinalReviewError(422, f"`{key}` phải nằm trong 0..{cap}.", "invalid_score")
        dims[key] = val
    evidence = str(body.get("evidence") or "").strip()
    if len(evidence) < 5:
        raise FinalReviewError(422, "Cần `evidence` cụ thể cho từng chiều.", "invalid_score")

    total = sum(dims.values())
    floors_ok = all(dims[k] >= DIMS_FLOORS[k] for k in DIMS_CAPS)
    verdict = "pass" if (total >= PASS_THRESHOLD and floors_ok) else "fail"
    fix_instruction = str(body.get("fix_instruction") or "").strip() or None
    if verdict == "fail" and (not fix_instruction or len(fix_instruction) < 25):
        raise FinalReviewError(
            422,
            "Phiếu fail cần `fix_instruction` >= 25 ký tự: chiều yếu nào, sửa gì.",
            "fix_instruction_required",
        )

    t = time.time()
    store.execute(
        "INSERT INTO final_qc_reviews (id,item_id,reviewer,fidelity,specificity,continuity,"
        "readability,craft,total,verdict,evidence,fix_instruction,created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "fqr_" + uuid.uuid4().hex[:12], item_id, reviewer,
            dims["fidelity"], dims["specificity"], dims["continuity"],
            dims["readability"], dims["craft"], total, verdict, evidence,
            fix_instruction, t,
        ),
    )
    summ = summary(store, item_id)
    if summ["status"] == "settled":
        _on_settled(store, item_id, reviewer, summ)
    return {"ok": True, "review": {"total": total, "verdict": verdict, **dims},
            "summary": summ}


def _on_settled(store: Store, item_id: str, reviewer: str, summ: dict[str, Any]) -> None:
    """Ghi event kết quả; Phase B: chuyển completed (pass) hoặc remediation (fail)."""
    payload = {
        "final_score": summ["final_score"],
        "final_verdict": summ["final_verdict"],
        "judges": summ["judges"],
        "bias_adjusted": True,
        "spread": summ.get("spread"),
        "rubric": [
            {"reviewer": r["reviewer"], "dims": r["dims"], "total": r["total"],
             "adjusted_total": r["adjusted_total"], "verdict": r["verdict"],
             "evidence": r["evidence"], "fix_instruction": r.get("fix_instruction")}
            for r in summ["reviews"]
        ],
    }
    _emit(store, item_id, "todo.final_qc_review", reviewer, payload)
    if not final_qc.FINAL_QC_BLOCK:
        return
    item = store.query_one("SELECT status FROM items WHERE id=?", (item_id,)) or {}
    if (item.get("status") or "") != "assembling":
        return
    if summ["final_verdict"] == "pass":
        t = time.time()
        changed = store.cas_update(
            "UPDATE items SET status='completed', error_detail=NULL, updated_at=? "
            "WHERE id=? AND status='assembling'",
            (t, item_id),
        )
        if changed:
            _emit(store, item_id, "item.status", reviewer,
                  {"from": "assembling", "to": "completed", "reason": "final_qc_review_pass"})
        return
    # Fail: đếm TẤT CẢ vòng rubric fail của item (không reset khi ráp lại — nếu
    # reset theo todo.final_qc mới thì mỗi lần ráp lại lại được 3 vòng mới và
    # job có thể lặp vô hạn, trái D5 "tối đa 3 vòng rồi needs_owner").
    rounds = 1
    try:
        rounds = int((store.query_one(
            "SELECT COUNT(*) AS n FROM events WHERE item_id=? "
            "AND type='todo.final_qc_review_failed'",
            (item_id,),
        ) or {}).get("n") or 0) + 1
    except Exception:  # noqa: BLE001
        pass
    fixes = [r["fix_instruction"] for r in summ["reviews"] if r.get("fix_instruction")]
    _emit(store, item_id, "todo.final_qc_review_failed", reviewer, {
        "round": rounds,
        "final_score": summ["final_score"],
        "fix_instructions": fixes,
    })
    if rounds >= MAX_REMEDIATION_ROUNDS:
        store.execute(
            "UPDATE items SET error_detail=?, updated_at=? WHERE id=?",
            ("needs_owner: final QC rubric fail 3 rounds: " + " | ".join(fixes)[:400],
             time.time(), item_id),
        )
        _emit(store, item_id, "todo.final_qc_needs_owner", reviewer,
              {"reason": "rubric_fail_3_rounds", "fix_instructions": fixes})
    else:
        store.execute(
            "UPDATE items SET error_detail=?, updated_at=? WHERE id=?",
            (f"Final QC rubric fail round {rounds}/{MAX_REMEDIATION_ROUNDS} "
             f"(score {summ['final_score']}): " + " | ".join(fixes)[:400],
             time.time(), item_id),
        )


def summary(store: Store, item_id: str) -> dict[str, Any]:
    ensure(store)
    since = _latest_qc_event_at(store, item_id)
    rows = store.query(
        "SELECT * FROM final_qc_reviews WHERE item_id=? AND created_at >= ? "
        "ORDER BY created_at ASC",
        (item_id, since),
    )
    reviews = []
    adjusted_totals = []
    for r in rows:
        adj = _adjusted(store, r["reviewer"], int(r["total"]))
        adjusted_totals.append(adj)
        reviews.append({
            "reviewer": r["reviewer"],
            "dims": {k: int(r[k]) for k in DIMS_CAPS},
            "total": int(r["total"]),
            "adjusted_total": adj,
            "verdict": r["verdict"],
            "evidence": r["evidence"],
            "fix_instruction": r.get("fix_instruction"),
            "created_at": r["created_at"],
        })
    n = len(reviews)
    out: dict[str, Any] = {
        "item_id": item_id,
        "reviews": reviews,
        "judges": n,
        "needs_judges": NEED_JUDGES,
        "status": "open",
        "final_score": None,
        "final_verdict": None,
        "need_third_judge": False,
    }
    if n < NEED_JUDGES:
        return out
    if n == 2:
        a, b = reviews
        spread = abs(adjusted_totals[0] - adjusted_totals[1])
        if spread <= SMART_QUORUM_SPREAD and a["verdict"] == b["verdict"]:
            score = int(round(sum(adjusted_totals) / 2))
            verdict = "pass" if (a["verdict"] == "pass" and score >= PASS_THRESHOLD) else "fail"
            out.update({"status": "settled", "final_score": score, "final_verdict": verdict,
                        "spread": spread})
            return out
        out["need_third_judge"] = True
        out["spread"] = spread
        return out
    # >= 3 phiếu: chốt mean, cần đa số pass và mean >= 92
    passes = sum(1 for r in reviews if r["verdict"] == "pass")
    score = int(round(sum(adjusted_totals) / n))
    verdict = "pass" if (score >= PASS_THRESHOLD and passes > n / 2) else "fail"
    out.update({"status": "settled", "final_score": score, "final_verdict": verdict})
    return out


def next_final_review_task(store: Store, caller: str) -> dict[str, Any] | None:
    """Task `final_qc_review` cho caller: item đã ráp (completed hoặc đang giữ ở
    assembling chờ chấm Phase B) có event todo.final_qc, vòng chấm chưa chốt và
    caller chưa chấm / chưa calibrate / chưa bị needs_owner."""
    try:
        ensure(store)
        rows = store.query(
            "SELECT DISTINCT e.item_id FROM events e JOIN items i ON i.id = e.item_id "
            "WHERE e.type='todo.final_qc' AND i.status IN ('completed','assembling') "
            "AND i.final_video_asset_id IS NOT NULL "
            "ORDER BY e.item_id ASC"
        )
    except Exception:  # noqa: BLE001
        return None
    for row in rows:
        item_id = str(row.get("item_id") or "")
        if not item_id:
            continue
        since = _latest_qc_event_at(store, item_id)
        try:
            # Chỉ chặn nếu needs_owner thuộc lượt ráp hiện tại; owner ráp lại
            # (todo.final_qc mới) thì mở lại vòng chấm cho item.
            if store.query_one(
                "SELECT 1 FROM events WHERE item_id=? AND type='todo.final_qc_needs_owner' "
                "AND at >= ? LIMIT 1",
                (item_id, since),
            ):
                continue
        except Exception:  # noqa: BLE001
            pass
        if store.query_one(
            # UNIQUE(item_id, reviewer): một giám khảo chỉ chấm item 1 lần duy
            # nhất (kể cả vòng ráp sau) — đồng bộ với submit_final_review.
            "SELECT 1 FROM final_qc_reviews WHERE item_id=? AND reviewer=?",
            (item_id, caller),
        ):
            continue
        if _bias(store, caller) is None:
            # Chưa calibrate thì không giao chấm final — trả None để muse đi chấm anchor.
            continue
        summ = summary(store, item_id)
        if summ["status"] == "settled" or summ["judges"] >= MAX_JUDGES:
            continue
        return {
            "item_id": item_id,
            "reason": "final_qc_review",
            "final_video_url": f"/api/v1/todos/{item_id}/final-video",
            "contact_sheet_url": f"/api/v1/todos/{item_id}/final-qc/contact-sheet",
            "qc_report_url": f"/api/v1/todos/{item_id}/final-qc",
            "submit_endpoint": f"/api/v1/todos/{item_id}/final-qc/reviews",
            "rubric": "RUBRIC_100@v1",
            "dims": DIMS_CAPS,
            "floors": DIMS_FLOORS,
            "pass_threshold": PASS_THRESHOLD,
            "instruction": (
                "Chấm bản ráp cuối (2 giám khảo đã calibrate, smart quorum lệch ≤8). "
                "Sampling bắt buộc: contact sheet + mọi cửa sổ overlay + 30s đầu/cuối + "
                "10 frame ngẫu nhiên. Gửi 5 chiều (fidelity/specificity/continuity/"
                "readability/craft) + evidence từng chiều + verdict; fail phải kèm "
                "fix_instruction ≥25 ký tự."
            ),
        }
    return None
