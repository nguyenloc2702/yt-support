"""P1-5 — Giao thức chấm bản ráp cuối: 2 giám khảo + smart quorum (D11).

- 2 giám khảo chấm RUBRIC_100 (5 chiều) trên bản final + contact sheet.
- Lệch ≤ 8 điểm và cùng kết luận → chốt ngay (mean đã trừ bias anchor).
- Lệch > 8 hoặc trái kết luận → cần phiếu thứ 3; xong 3 phiếu thì chốt mean.
- Phase A report-only; Phase B (FINAL_QC_BLOCK) mới chặn completed khi mean < 92.
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any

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


def _bias(store: Store, reviewer: str) -> float:
    try:
        from . import service_blind_gate as bg

        bias = bg.anchor_bias(store, reviewer)
        return float(bias) if bias is not None else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def _adjusted(store: Store, reviewer: str, total: int) -> int:
    return max(0, min(100, int(round(total - _bias(store, reviewer)))))


def submit_final_review(
    store: Store, item_id: str, reviewer: str, body: dict[str, Any]
) -> dict[str, Any]:
    ensure(store)
    if not store.query_one("SELECT 1 FROM items WHERE id=?", (item_id,)):
        raise FinalReviewError(404, f"Không tìm thấy item {item_id}.", "item_not_found")
    if store.query_one(
        "SELECT 1 FROM final_qc_reviews WHERE item_id=? AND reviewer=?", (item_id, reviewer)
    ):
        raise FinalReviewError(409, "Giám khảo này đã chấm bản final của item.", "already_reviewed")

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
    return {"ok": True, "review": {"total": total, "verdict": verdict, **dims},
            "summary": summary(store, item_id)}


def summary(store: Store, item_id: str) -> dict[str, Any]:
    ensure(store)
    rows = store.query(
        "SELECT * FROM final_qc_reviews WHERE item_id=? ORDER BY created_at ASC", (item_id,)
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
    """Task `final_qc_review` cho caller: item completed có event todo.final_qc
    nhưng phiếu chấm final chưa chốt (và caller chưa chấm)."""
    try:
        ensure(store)
        rows = store.query(
            "SELECT DISTINCT e.item_id FROM events e JOIN items i ON i.id = e.item_id "
            "WHERE e.type='todo.final_qc' AND i.status='completed' "
            "AND i.final_video_asset_id IS NOT NULL "
            "ORDER BY e.item_id ASC"
        )
    except Exception:  # noqa: BLE001
        return None
    for row in rows:
        item_id = str(row.get("item_id") or "")
        if not item_id:
            continue
        if store.query_one(
            "SELECT 1 FROM final_qc_reviews WHERE item_id=? AND reviewer=?", (item_id, caller)
        ):
            continue
        summ = summary(store, item_id)
        if summ["status"] == "settled":
            continue
        if summ["judges"] >= 3:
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
