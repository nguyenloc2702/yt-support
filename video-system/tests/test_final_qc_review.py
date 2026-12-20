"""P1-5 — Final QC review: 2 judge + smart quorum + floors + calibration + Phase B."""
from __future__ import annotations

import time

import pytest

from backend.app import service_blind_gate as bg
from backend.app import service_final_qc as final_qc
from backend.app import service_final_qc_review as fr
from backend.app import service_prompt_authoring as pa
from backend.app.store import SQLiteStore


def _calibrate(st: SQLiteStore, *judges: str) -> None:
    """Cấp 10 anchor + điểm khớp chuẩn (bias 0) để judge đủ điều kiện chấm final."""
    bg._ensure(st)
    now = time.time()
    for i in range(1, 11):
        st.execute(
            "INSERT OR IGNORE INTO gate_anchors (anchor_id,n,task_id,score,hard_fail,note,created_at) "
            "VALUES (?,?,?,?,0,'anchor',?)",
            (f"a_{i}", i, f"t_{i}", 92, now),
        )
        for j in judges:
            st.execute(
                "INSERT OR REPLACE INTO gate_anchor_scores (judge,anchor_id,total,hard_fail,created_at) "
                "VALUES (?,?,?,0,?)",
                (j, f"a_{i}", 92, now),
            )


@pytest.fixture()
def store(tmp_path):
    st = SQLiteStore(tmp_path / "final_review.db")
    pa.ensure(st)
    fr.ensure(st)
    now = time.time()
    st.execute(
        "INSERT INTO items (id,title,type,status,style_lock_version,pipeline_version,"
        "final_video_asset_id,created_at,updated_at) "
        "VALUES ('itm_fr','Final Job','long_video','completed','3d_exploded',2,'ast_final',?,?)",
        (now, now),
    )
    st.execute(
        "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) VALUES (?,?,?,?,?,?,?)",
        ("evt_fq_1", "itm_fr", None, "todo.final_qc", "owner", "{}", now),
    )
    _calibrate(st, "muse-a", "muse-b", "muse-c", "muse-d")
    return st


def _body(total=95, **over):
    """Dựng body hợp lệ: floors (92) rồi cộng thêm lên `total`; <92 thì trừ bớt."""
    dims = dict(fr.DIMS_FLOORS)
    rem = int(total) - sum(dims.values())
    caps = fr.DIMS_CAPS
    order = ("fidelity", "specificity", "continuity", "readability", "craft")
    if rem > 0:
        for k in order:
            add = min(caps[k] - dims[k], rem)
            dims[k] += add
            rem -= add
            if rem <= 0:
                break
    elif rem < 0:
        need = -rem
        for k in reversed(order):
            take = min(need, dims[k])
            dims[k] -= take
            need -= take
            if need <= 0:
                break
    body = {**dims, "evidence": "Contact sheet + 10 frames: overlays fit, A/V sync, style matte."}
    body.update(over)
    if total < 92 and "fix_instruction" not in body:
        body["fix_instruction"] = "Sửa overlay lệch và âm lượng chưa đạt -14 LUFS cho bản cuối."
    return body


def test_two_judges_agree_settles(store):
    r1 = fr.submit_final_review(store, "itm_fr", "muse-a", _body(95))
    assert r1["summary"]["status"] == "open"
    r2 = fr.submit_final_review(store, "itm_fr", "muse-b", _body(93))
    s = r2["summary"]
    assert s["status"] == "settled"
    assert s["final_score"] == 94 and s["final_verdict"] == "pass"
    assert s["need_third_judge"] is False
    ev = store.query_one(
        "SELECT payload_json FROM events WHERE item_id='itm_fr' AND type='todo.final_qc_review'"
    )
    assert ev and "rubric" in (ev["payload_json"] or "")


def test_large_spread_or_disagree_needs_third_judge(store):
    fr.submit_final_review(store, "itm_fr", "muse-a", _body(96))
    r2 = fr.submit_final_review(store, "itm_fr", "muse-b", _body(85, fix_instruction="Sửa overlay bị lệch và tiếng nhỏ hơn chuẩn."))
    s = r2["summary"]
    assert s["status"] == "open" and s["need_third_judge"] is True
    r3 = fr.submit_final_review(store, "itm_fr", "muse-c", _body(92))
    s3 = r3["summary"]
    assert s3["status"] == "settled"
    assert s3["final_score"] == 91  # mean(96,85,92)=91 → fail
    assert s3["final_verdict"] == "fail"


def test_floor_violation_forces_fail_even_with_high_total(store):
    with pytest.raises(fr.FinalReviewError) as e:
        fr.submit_final_review(store, "itm_fr", "muse-a", {
            "fidelity": 26, "specificity": 20, "continuity": 19, "readability": 14, "craft": 14,
            "evidence": "Tổng 93 nhưng fidelity thiếu chi tiết neo.",
        })
    assert e.value.code == "fix_instruction_required"
    out = fr.submit_final_review(store, "itm_fr", "muse-a", {
        "fidelity": 26, "specificity": 20, "continuity": 19, "readability": 14, "craft": 14,
        "evidence": "Tổng 93 nhưng fidelity thiếu chi tiết neo.",
        "fix_instruction": "Thêm chi tiết vật thể neo cho shot 3 và 7 để fidelity đạt sàn 28.",
    })
    assert out["review"]["verdict"] == "fail"


def test_duplicate_reviewer_rejected(store):
    fr.submit_final_review(store, "itm_fr", "muse-a", _body(95))
    with pytest.raises(fr.FinalReviewError) as e:
        fr.submit_final_review(store, "itm_fr", "muse-a", _body(95))
    assert (e.value.status_code, e.value.code) == (409, "already_reviewed")


def test_uncalibrated_judge_and_self_review_and_fourth_vote_rejected(tmp_path):
    st = SQLiteStore(tmp_path / "fr_gates.db")
    pa.ensure(st)
    fr.ensure(st)
    now = time.time()
    st.execute(
        "INSERT INTO items (id,title,type,status,style_lock_version,pipeline_version,"
        "final_video_asset_id,created_at,updated_at) "
        "VALUES ('itm_g','Job','long_video','completed','3d_exploded',2,'ast_f',?,?)",
        (now, now),
    )
    st.execute(
        "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) VALUES (?,?,?,?,?,?,?)",
        ("evt_g1", "itm_g", None, "todo.final_qc", "owner", "{}", now),
    )
    # chưa calibrate → 422
    with pytest.raises(fr.FinalReviewError) as e_cal:
        fr.submit_final_review(st, "itm_g", "muse-x", _body(95))
    assert (e_cal.value.status_code, e_cal.value.code) == (422, "judge_not_calibrated")
    # tự chấm bản mình ráp (actor owner) → 403
    _calibrate(st, "owner", "muse-a", "muse-b", "muse-c")
    with pytest.raises(fr.FinalReviewError) as e_self:
        fr.submit_final_review(st, "itm_g", "owner", _body(95))
    assert (e_self.value.status_code, e_self.value.code) == (403, "self_review_forbidden")
    # 2 phiếu pass chốt → phiếu thứ 3 bị từ chối
    fr.submit_final_review(st, "itm_g", "muse-a", _body(95))
    fr.submit_final_review(st, "itm_g", "muse-b", _body(94))
    with pytest.raises(fr.FinalReviewError) as e_set:
        fr.submit_final_review(st, "itm_g", "muse-c", _body(95))
    assert e_set.value.code == "already_settled"


def test_next_final_review_task_assigns_distinct_calibrated_judges_until_settled(store):
    t1 = fr.next_final_review_task(store, "muse-a")
    assert t1 and t1["reason"] == "final_qc_review" and t1["item_id"] == "itm_fr"
    fr.submit_final_review(store, "itm_fr", "muse-a", _body(95))
    assert fr.next_final_review_task(store, "muse-a") is None
    t2 = fr.next_final_review_task(store, "muse-b")
    assert t2 and t2["item_id"] == "itm_fr"
    fr.submit_final_review(store, "itm_fr", "muse-b", _body(94))
    assert fr.next_final_review_task(store, "muse-c") is None
    # judge chưa calibrate không được giao chấm final
    assert fr.next_final_review_task(store, "muse-uncal") is None


def test_phase_b_completes_item_when_two_judges_pass(store, monkeypatch):
    monkeypatch.setattr(final_qc, "FINAL_QC_BLOCK", True)
    store.execute("UPDATE items SET status='assembling' WHERE id='itm_fr'")
    fr.submit_final_review(store, "itm_fr", "muse-a", _body(95))
    assert (store.query_one("SELECT status FROM items WHERE id='itm_fr'"))["status"] == "assembling"
    fr.submit_final_review(store, "itm_fr", "muse-b", _body(94))
    assert (store.query_one("SELECT status FROM items WHERE id='itm_fr'"))["status"] == "completed"
    ev = store.query_one(
        "SELECT 1 AS x FROM events WHERE item_id='itm_fr' AND type='item.status' "
        "AND payload_json LIKE '%final_qc_review_pass%'"
    )
    assert ev is not None


def test_phase_b_three_failed_rounds_goes_needs_owner(store, monkeypatch):
    monkeypatch.setattr(final_qc, "FINAL_QC_BLOCK", True)
    store.execute("UPDATE items SET status='assembling' WHERE id='itm_fr'")
    now = time.time()
    # 2 vòng fail trước đó trong cùng lượt ráp
    for i in range(2):
        store.execute(
            "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) VALUES (?,?,?,?,?,?,?)",
            (f"evt_fail_{i}", "itm_fr", None, "todo.final_qc_review_failed", "muse-a",
             '{"round": %d}' % (i + 1), now + 0.01 * (i + 1)),
        )
    fr.submit_final_review(store, "itm_fr", "muse-a", _body(85))
    out = fr.submit_final_review(store, "itm_fr", "muse-b", _body(85))
    assert out["summary"]["final_verdict"] == "fail"
    # item vẫn assembling (không completed) + error_detail needs_owner + event
    row = store.query_one("SELECT status, error_detail FROM items WHERE id='itm_fr'")
    assert row["status"] == "assembling"
    assert "needs_owner" in (row["error_detail"] or "")
    ev = store.query_one(
        "SELECT 1 AS x FROM events WHERE item_id='itm_fr' AND type='todo.final_qc_needs_owner'"
    )
    assert ev is not None


def test_reassembly_does_not_reset_failed_rounds_or_reassign_same_judge(store, monkeypatch):
    monkeypatch.setattr(final_qc, "FINAL_QC_BLOCK", True)
    store.execute("UPDATE items SET status='assembling' WHERE id='itm_fr'")
    base = time.time() - 100  # mốc quá khứ để review mới (time.time()) luôn sau since
    store.execute("UPDATE events SET at=? WHERE id='evt_fq_1'", (base - 1,))
    # Vòng ráp 1: 2 vòng fail + needs_owner đã xảy ra trước đó.
    for i in range(2):
        store.execute(
            "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) VALUES (?,?,?,?,?,?,?)",
            (f"evt_old_fail_{i}", "itm_fr", None, "todo.final_qc_review_failed", "muse-a",
             '{"round": %d}' % (i + 1), base + 0.01 * (i + 1)),
        )
    store.execute(
        "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) VALUES (?,?,?,?,?,?,?)",
        ("evt_old_no", "itm_fr", None, "todo.final_qc_needs_owner", "muse-a",
         '{"reason":"rubric_fail_3_rounds"}', base + 0.05),
    )
    # muse-a đã có phiếu chấm ở vòng ráp 1 (trước mốc todo.final_qc mới).
    store.execute(
        "INSERT INTO final_qc_reviews (id,item_id,reviewer,fidelity,specificity,continuity,"
        "readability,craft,total,verdict,evidence,fix_instruction,created_at) "
        "VALUES ('fqr_old_a','itm_fr','muse-a',28,18,18,14,14,92,'fail','old round evidence',"
        "'Sửa overlay và âm lượng cho đạt chuẩn.',?)",
        (base + 0.02,),
    )
    # Owner ráp lại → todo.final_qc mới mở vòng chấm mới.
    store.execute(
        "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) VALUES (?,?,?,?,?,?,?)",
        ("evt_fq_2", "itm_fr", None, "todo.final_qc", "owner", "{}", base + 0.10),
    )
    # muse-a đã chấm item này ở vòng trước → không được giao lại (UNIQUE item,reviewer).
    assert fr.next_final_review_task(store, "muse-a") is None
    t = fr.next_final_review_task(store, "muse-b")
    assert t and t["item_id"] == "itm_fr"
    fr.submit_final_review(store, "itm_fr", "muse-b", _body(85))
    fr.submit_final_review(store, "itm_fr", "muse-c", _body(85))
    row = store.query_one("SELECT status, error_detail FROM items WHERE id='itm_fr'")
    # 2 vòng fail cũ + vòng mới = 3 → needs_owner ngay, không reset vì ráp lại.
    assert row["status"] == "assembling"
    assert "needs_owner" in (row["error_detail"] or "")
