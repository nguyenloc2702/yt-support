"""P1-5 — Final QC review: 2 judge + smart quorum + floors + work/next dispatch."""
from __future__ import annotations

import time

import pytest

from backend.app import service_final_qc_review as fr
from backend.app import service_prompt_authoring as pa
from backend.app.store import SQLiteStore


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
    if body.get("total", total) < 92 and "fix_instruction" not in body:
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
    # tổng 93 nhưng fidelity 26 < sàn 28 → verdict fail, cần fix_instruction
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


def test_next_final_review_task_assigns_distinct_judges_until_settled(store):
    t1 = fr.next_final_review_task(store, "muse-a")
    assert t1 and t1["reason"] == "final_qc_review" and t1["item_id"] == "itm_fr"
    fr.submit_final_review(store, "itm_fr", "muse-a", _body(95))
    # muse-a đã chấm → không nhận lại
    assert fr.next_final_review_task(store, "muse-a") is None
    # muse-b vẫn nhận (cần judge thứ 2)
    t2 = fr.next_final_review_task(store, "muse-b")
    assert t2 and t2["item_id"] == "itm_fr"
    fr.submit_final_review(store, "itm_fr", "muse-b", _body(94))
    # đã settled → không ai nhận nữa
    assert fr.next_final_review_task(store, "muse-c") is None
