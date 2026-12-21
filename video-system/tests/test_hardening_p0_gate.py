"""P0-4 / P0-7 / P0-8 / P0-6 — hardening gate & authoring (2026-12-20)."""
from __future__ import annotations

import time

import pytest

from backend.app import service_blind_gate as bg
from backend.app import service_prompt_authoring as pa
from backend.app import service_show_bible as sb
from backend.app.config import resolve_style_profile
from backend.app.store import SQLiteStore


@pytest.fixture()
def store(tmp_path):
    st = SQLiteStore(tmp_path / "hardening_p0.db")
    pa.ensure(st)
    sb.ensure(st)
    return st


def _seed_item(store, item_id="itm_h", style="3d_exploded", visual_prompt=None, narration=None):
    store.execute(
        "INSERT INTO items (id,title,type,status,style_lock_version,pipeline_version) "
        "VALUES (?,'Hardening Job','long_video','todo',?,2)",
        (item_id, style),
    )
    store.execute(
        "INSERT INTO shots (id,item_id,script_version,index_num,shot_type,narration,"
        "audio_start_sec,audio_end_sec,status,prompt_status,visual_prompt) "
        "VALUES ('s1',?,1,1,'scene',?,0.0,10.0,'pending','needs_draft',?)",
        (item_id, narration or "The station weighs 420 tonnes and orbits Earth at 27,600 km/h.",
         visual_prompt),
    )
    sb.upsert(store, item_id, {
        "style_profile": style,
        "era_anchor": "2024 Low Earth Orbit",
        "chapters": [{"chapter_id": "c1", "title": "Intro", "shot_from": 1, "shot_to": 5,
                      "palette": "deep orbital blue + amber"}],
        "cast_archetypes": ["semi-matte 3D astronauts"],
    })


def _style_prefix(style="3d_exploded"):
    return " ".join(resolve_style_profile(style)["style_block"].split())


# --------------------------------------------------------------------------- #
# P0-4 — photoreal guard (scope theo CÂU, không bắt oan câu phủ định)
# --------------------------------------------------------------------------- #
def test_photoreal_guard_catches_positive_sentence_and_ignores_negated():
    assert pa.photoreal_guard_violation(
        "A wide shot of the station. A photorealistic NASA photo of the docking port."
    )
    # Câu phủ định: "no ... photorealistic" — KHÔNG bắt oan
    assert pa.photoreal_guard_violation(
        "No distorted hands, photorealistic human anatomy on stick characters is forbidden."
    ) is None
    assert pa.photoreal_guard_violation(
        "Avoid raw footage look; keep a matte stylized 3D station."
    ) is None


def test_photoreal_request_is_rejected_422(store):
    _seed_item(store)
    prefix = _style_prefix()
    with pytest.raises(pa.PromptAuthoringError) as e:
        pa.submit_prompt_draft(store, "itm_h", 1, "muse-01", {
            "visual_prompt": prefix + " A photorealistic NASA photo of the orbital station above Earth.",
            "motion_prompt": "Solar arrays rotate while the station drifts over the cloud layer.",
            "callout_spec": {"items": [{"kind": "stat_card", "value": "420", "unit": "TONNES",
                                        "label": "MASS", "start_sec": 0.5, "end_sec": 3.0}]},
            "no_callout_reason": "x",
        })
    assert (e.value.status_code, e.value.code) == (422, "photoreal_requested")


# --------------------------------------------------------------------------- #
# P0-8 — neo cụ thể + cue đo lường
# --------------------------------------------------------------------------- #
def test_extract_concrete_anchors_counts_numbers_and_proper_names():
    a0 = pa.extract_concrete_anchors("A big station floating in space.")
    assert len(a0) < 2
    a2 = pa.extract_concrete_anchors(
        "Two towers in a boardroom: Microsoft holds 27% while Sam Altman owns 0 shares."
    )
    assert len(a2) >= 2
    joined = " ".join(a2)
    assert "microsoft" in joined or "sam altman" in joined
    assert "27" in joined or "0" in joined


def test_missing_visual_cues_flags_twice_without_baseline():
    missing = pa.missing_visual_cues("The jet is twice as fast as the old one.", "A jet flies over the ocean.")
    assert missing == ["twice"]
    ok = pa.missing_visual_cues(
        "The jet is twice as fast as the old one.",
        "Side-by-side comparison: baseline jet and a jet twice as long in the frame.",
    )
    assert ok == []


def test_prompt_draft_warns_on_few_anchors_and_missing_cue_in_phase_a(store):
    _seed_item(store)
    prefix = _style_prefix()
    draft = pa.submit_prompt_draft(store, "itm_h", 1, "muse-01", {
        "visual_prompt": prefix + " A big station floating in space.",
        "motion_prompt": "Solar arrays rotate while the station drifts over the cloud layer.",
        "callout_spec": {"items": [{"kind": "stat_card", "value": "420", "unit": "TONNES",
                                    "label": "MASS", "start_sec": 0.5, "end_sec": 3.0}]},
        "no_callout_reason": "x",
    })
    assert draft["anchors_count"] < 2
    assert draft["anchor_warnings"], "Phase A phải warn khi thiếu neo"


# --------------------------------------------------------------------------- #
# P0-7 — style gate: payload style_profile + bắt buộc style_verdict + clamp
# --------------------------------------------------------------------------- #
def _gate_task(store, item_id="itm_h"):
    return bg.create_task(store, {
        "item_id": item_id,
        "artifact_kind": "keyframe",
        "artifact_seq": 1,
        "generator": "muse-gen",
        "narration": "The station weighs 420 tonnes.",
        "must_show": ["tower"],
        "must_not_show": ["text"],
    }, "owner")


def _vote(total=95, **over):
    base = {
        "fidelity": 30, "specificity": 20, "continuity": 20, "readability": 15, "craft": 15,
        "evidence": "Tower geometry matches the brief and matte texture is consistent.",
        "style_verdict": "matte",
    }
    base.update(over)
    return base


def test_payload_carries_style_profile_and_style_clause(store):
    _seed_item(store)
    task = _gate_task(store)
    payload = bg.next_task(store, "muse-judge")["task"]
    assert payload["style_profile"]["id"] == "3d_exploded"
    assert payload["style_profile"]["style_block"]
    assert payload.get("style_verdict_required") is True
    assert "style_verdict" in payload.get("style_gate_clause", "")


def test_missing_style_verdict_is_422(store):
    _seed_item(store)
    tid = _gate_task(store)["task_id"]
    body = _vote()
    body.pop("style_verdict")
    with pytest.raises(bg.GateError) as e:
        bg.submit_score(store, tid, "muse-judge", body)
    assert (e.value.status_code, e.value.code) == (422, "style_verdict_required")


def test_photoreal_leaning_clamps_continuity_to_12(store):
    _seed_item(store)
    tid = _gate_task(store)["task_id"]
    out = bg.submit_score(store, tid, "muse-judge", _vote(
        total=95, style_verdict="photoreal-leaning", continuity=19, craft=15, fidelity=30,
        specificity=20, readability=15,
        fix_instruction="Thay chất liệu photoreal bằng matte stylized 3D cho đúng style show.",
    ))
    # 30+20+12+15+15 = 92 nhưng photoreal-leaning bị chặn trần 91 → không bao giờ pass xanh
    assert out["received"]["total"] == 91
    assert out["received"]["verdict"] == "weak"
    row = store.query_one(
        "SELECT continuity, style_verdict, total FROM blind_gate_scores WHERE task_id=? AND judge=?",
        (tid, "muse-judge"),
    )
    assert row["continuity"] == 12 and row["style_verdict"] == "photoreal-leaning"


# --------------------------------------------------------------------------- #
# P0-8 — auto-seed must_show từ neo khi không có reference
# --------------------------------------------------------------------------- #
def test_create_task_seeds_must_show_from_visual_prompt_anchors(store):
    prefix = _style_prefix()
    _seed_item(
        store,
        visual_prompt=prefix + " Microsoft tower beside Sam Altman holding 27% stake, matte gold.",
    )
    task = bg.create_task(store, {
        "item_id": "itm_h", "artifact_kind": "keyframe", "artifact_seq": 1,
        "generator": "muse-gen", "narration": "Microsoft holds 27% while Altman holds none.",
    }, "owner")
    row = store.query_one("SELECT must_show_json FROM blind_gate_tasks WHERE task_id=?", (task["task_id"],))
    seeded = __import__("json").loads(row["must_show_json"] or "[]")
    assert seeded, "must_show rỗng → phải auto-seed từ neo visual_prompt"


# --------------------------------------------------------------------------- #
# P0-6 — ANCHOR_MIN=10 + định kỳ 40 phiếu + scoreboard field
# --------------------------------------------------------------------------- #
def test_needs_calibration_and_next_anchors_refresh(store):
    bg._ensure(store)
    store.execute("DELETE FROM gate_anchor_scores")
    store.execute("DELETE FROM gate_anchors")
    for i in range(1, 13):
        store.execute(
            "INSERT INTO gate_anchors (anchor_id,n,task_id,score,hard_fail,note,created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (f"anc_{i}", i, f"bgt_anchor_{i}", 92 if i <= 10 else 86, 0 if i <= 10 else 1,
             "anchor", time.time()),
        )
    assert bg.needs_calibration(store, "muse-x") is True
    # chấm 10 anchor (đủ ANCHOR_MIN)
    for i in range(1, 11):
        store.execute(
            "INSERT OR REPLACE INTO gate_anchor_scores (judge,anchor_id,total,hard_fail,created_at) "
            "VALUES ('muse-x',?,?,0,?)", (f"anc_{i}", 92, time.time() - 100),
        )
    assert bg.needs_calibration(store, "muse-x") is False
    # next_anchors trả 2 anchor chưa chấm (anc_11, anc_12)
    nxt = bg.next_anchors(store, "muse-x")
    assert {a["anchor_id"] for a in nxt} == {"anc_11", "anc_12"}
    for i in (11, 12):
        store.execute(
            "INSERT OR REPLACE INTO gate_anchor_scores (judge,anchor_id,total,hard_fail,created_at) "
            "VALUES ('muse-x',?,?,0,?)", (f"anc_{i}", 92, time.time() - 100),
        )
    # sau >40 phiếu → cần calibration lại, next_anchors trả 3 anchor (ưu tiên fail/hard_fail)
    for i in range(41):
        store.execute(
            "INSERT INTO blind_gate_scores (id,task_id,judge,fidelity,specificity,continuity,"
            "readability,craft,hard_fail,total,verdict,evidence,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,0,90,'pass','ev',?)",
            (f"bgs_{i}", f"bgt_x_{i}", "muse-x", 28, 18, 18, 14, 12, time.time()),
        )
    assert bg.needs_calibration(store, "muse-x") is True
    nxt2 = bg.next_anchors(store, "muse-x")
    assert len(nxt2) == 3
    assert any("11" in a["anchor_id"] or "12" in a["anchor_id"] for a in nxt2)
    # Chu kỳ refresh phải đủ 3 anchor mới tắt cờ — chấm 1 anchor xong vẫn còn 2.
    body_ok = {"fidelity": 30, "specificity": 20, "continuity": 20, "readability": 15, "craft": 15}
    bg.submit_anchor_score(store, "muse-x", nxt2[0]["anchor_id"], body_ok)
    assert bg.needs_calibration(store, "muse-x") is True
    nxt3 = bg.next_anchors(store, "muse-x")
    assert len(nxt3) == 2
    for a in nxt3:
        bg.submit_anchor_score(store, "muse-x", a["anchor_id"], body_ok)
    assert bg.needs_calibration(store, "muse-x") is False
    assert bg.next_anchors(store, "muse-x") == []


def test_anchor_summary_exposes_last_calibrated_and_needs_calibration(store):
    bg._ensure(store)
    store.execute("DELETE FROM gate_anchor_scores")
    store.execute("DELETE FROM gate_anchors")
    for i in range(1, 11):
        store.execute(
            "INSERT INTO gate_anchors (anchor_id,n,task_id,score,hard_fail,note,created_at) "
            "VALUES (?,?,?,?,0,'anchor',?)", (f"a_{i}", i, f"t_{i}", 92, time.time()),
        )
        store.execute(
            "INSERT OR REPLACE INTO gate_anchor_scores (judge,anchor_id,total,hard_fail,created_at) "
            "VALUES ('muse-y',?,?,0,?)", (f"a_{i}", 92, time.time()),
        )
    summ = {r["judge"]: r for r in bg.anchor_summary(store)}
    assert summ["muse-y"]["calibrated"] is True
    assert summ["muse-y"]["last_calibrated_at"]
    assert summ["muse-y"]["needs_calibration"] is False


# --------------------------------------------------------------------------- #
# P1-4 — ngân sách callout theo job: max(4, ceil(dur/20))
# --------------------------------------------------------------------------- #
def test_callout_budget_formula():
    from backend.app import service_overlays as ov
    assert ov.max_cards_per_job(17) == 4        # pilot 17s → 4
    assert ov.max_cards_per_job(784) == 40      # 13 phút → 40
    assert ov.max_cards_per_job(60) == 4
    assert ov.max_cards_per_job(0) == 4


def test_prompt_context_shows_budget_and_draft_warns_when_exceeded(store):
    from backend.app import service_overlays as ov
    prefix = _style_prefix()
    _seed_item(store)
    # thêm 4 shot, mỗi shot 2 card → tổng 8 card; duration 10s → budget 4
    card = {"items": [
        {"kind": "stat_card", "value": "1", "unit": "", "label": "A", "start_sec": 0.5, "end_sec": 2.0},
        {"kind": "stat_card", "value": "2", "unit": "", "label": "B", "start_sec": 2.2, "end_sec": 3.7},
    ]}
    for i in range(2, 5):
        store.execute(
            "INSERT INTO shots (id,item_id,script_version,index_num,shot_type,narration,"
            "audio_start_sec,audio_end_sec,status,prompt_status,callout_spec_json) "
            "VALUES (?,?,1,?,'scene','More numbers 420 tonnes here.',0.0,10.0,'pending','needs_draft',?)",
            (f"s{i}", "itm_h", i, __import__("json").dumps(card)),
        )
    for i in range(1, 5):
        store.execute(
            "UPDATE shots SET callout_spec_json=? WHERE item_id=? AND index_num=?",
            (__import__("json").dumps(card), "itm_h", i),
        )
    ctx = pa.get_prompt_context(store, "itm_h", 1)
    assert ctx["callout_budget"]["budget"] == 4
    assert ctx["callout_budget"]["used"] == 8
    assert ctx["callout_budget"]["remaining"] == 0
    draft = pa.submit_prompt_draft(store, "itm_h", 1, "muse-01", {
        "visual_prompt": prefix + " Microsoft tower with 27% stake and Sam Altman at 0 shares.",
        "motion_prompt": "Solar arrays rotate while the station drifts over the cloud layer.",
        "callout_spec": {"items": [{"kind": "stat_card", "value": "420", "unit": "TONNES",
                                    "label": "MASS", "start_sec": 0.5, "end_sec": 3.0}]},
        "no_callout_reason": "x",
    })
    assert draft["budget_warnings"], "vượt ngân sách card → phải warn ở Phase A"


# --------------------------------------------------------------------------- #
# Bổ sung theo review chéo 2026-12-20: cue %/×, neo vật thể/hành động, block mode
# --------------------------------------------------------------------------- #
def test_cue_detects_percent_and_times_with_token_compare():
    assert pa.missing_visual_cues("Growth was 50% this year.", "A chart on the wall.") == ["50%"]
    assert pa.missing_visual_cues("Growth was 50% this year.", "A gauge reads 50% in gold.") == []
    # "2×" không được pass oan vì prompt có "2025"
    cues = pa.missing_visual_cues("The new jet is 2× faster.", "In 2025 a jet flies.")
    assert "2×" in cues and "faster" in cues, cues
    assert pa.missing_visual_cues("The new jet is 2× faster.", "Baseline jet next to a 2× longer jet.") == []
    # đơn vị million cũng là cue số
    assert pa.missing_visual_cues("It cost 5 million dollars.", "A gold tower in the room.") == ["5 million"]


def test_extract_anchors_counts_objects_actions_and_keeps_percent():
    a = pa.extract_concrete_anchors("A red helicopter lands on a glass rooftop.")
    assert len(a) >= 2, a
    b = pa.extract_concrete_anchors("Microsoft dominates the boardroom.")
    assert any("microsoft" in x for x in b), b
    c = pa.extract_concrete_anchors("Microsoft holds 27% while Sam Altman owns 0 shares.")
    assert "27%" in c, c
    # nhiễu aspect ratio / resolution không được thành neo
    d = pa.extract_concrete_anchors("16:9 frame at 1920x1080 24fps with a gold tower.")
    assert all(x not in {"16", "9", "16:9", "1920", "1080"} for x in d), d
    assert any("tower" in x for x in d), d


def test_seed_must_show_prefers_strong_anchors_and_drops_aspect_noise(store):
    prefix = _style_prefix()
    _seed_item(
        store,
        visual_prompt=prefix + " 16:9 frame, Microsoft tower with 27% stake beside Sam Altman at 0 shares.",
    )
    task = bg.create_task(store, {
        "item_id": "itm_h", "artifact_kind": "keyframe", "artifact_seq": 1,
        "generator": "muse-gen", "narration": "Microsoft holds 27% while Altman holds none.",
    }, "owner")
    row = store.query_one("SELECT must_show_json FROM blind_gate_tasks WHERE task_id=?", (task["task_id"],))
    seeded = __import__("json").loads(row["must_show_json"] or "[]")
    assert seeded, seeded
    assert all("16:9" not in x and "1920" not in x for x in seeded), seeded
    assert any("microsoft" in x or "27%" in x or "altman" in x for x in seeded), seeded


def test_anchor_rules_block_mode_returns_422(store, monkeypatch):
    _seed_item(store)
    prefix = _style_prefix()
    monkeypatch.setattr(pa, "STRICT_ANCHOR_RULES", "block")
    with pytest.raises(pa.PromptAuthoringError) as e:
        pa.submit_prompt_draft(store, "itm_h", 1, "muse-01", {
            "visual_prompt": prefix + " A big station floating in space.",
            "motion_prompt": "Solar arrays rotate while the station drifts over the cloud layer.",
            "callout_spec": {"items": [{"kind": "stat_card", "value": "420", "unit": "TONNES",
                                        "label": "MASS", "start_sec": 0.5, "end_sec": 3.0}]},
            "no_callout_reason": "x",
        })
    assert (e.value.status_code, e.value.code) == (422, "insufficient_anchors")


def test_missing_visual_cue_block_mode_returns_422(store, monkeypatch):
    _seed_item(store, narration="The jet is twice as fast as the old one.")
    prefix = _style_prefix()
    monkeypatch.setattr(pa, "STRICT_ANCHOR_RULES", "block")
    with pytest.raises(pa.PromptAuthoringError) as e:
        pa.submit_prompt_draft(store, "itm_h", 1, "muse-01", {
            "visual_prompt": prefix + " Microsoft tower with 27% stake beside Sam Altman at 0 shares.",
            "motion_prompt": "Solar arrays rotate while the station drifts over the cloud layer.",
            "callout_spec": {"items": [{"kind": "stat_card", "value": "420", "unit": "TONNES",
                                        "label": "MASS", "start_sec": 0.5, "end_sec": 3.0}]},
            "no_callout_reason": "x",
        })
    assert (e.value.status_code, e.value.code) == (422, "missing_visual_cue")


def test_callout_budget_boundary_40_vs_41_cards():
    import json as _json
    from backend.app import service_overlays as ov

    class _Stub:
        def __init__(self, n):
            self.n = n

        def query(self, *_a, **_k):
            items = [{"kind": "stat_card", "value": "1"} for _ in range(self.n)]
            return [{"callout_spec_json": _json.dumps({"items": items})}]

    assert ov.check_callout_budget(_Stub(40), "itm", 784)["ok"] is True
    bad = ov.check_callout_budget(_Stub(41), "itm", 784)
    assert bad["ok"] is False and bad["budget"] == 40 and bad["used"] == 41


def test_weak_motion_prompt_rejected_before_generation(store):
    """Pre-gen lint: motion_prompt mơ hồ / chỉ camera bị chặn 422 trước khi gen."""
    assert pa.detect_weak_motion_phrases(
        "Camera drifts slowly while the scene barely moves."
    )
    assert pa.detect_weak_motion_phrases(
        "Over 30 seconds the gold slice slides out while the vault doors swing open."
    ) == []
    _seed_item(store)
    prefix = _style_prefix()
    with pytest.raises(pa.PromptAuthoringError) as e:
        pa.submit_prompt_draft(store, "itm_h", 1, "muse-01", {
            "visual_prompt": prefix + " Microsoft tower with 27% stake beside Sam Altman at 0 shares.",
            "motion_prompt": "The capsule drifts almost imperceptibly while lights glow softly.",
            "callout_spec": {"items": [{"kind": "stat_card", "value": "420", "unit": "TONNES",
                                        "label": "MASS", "start_sec": 0.5, "end_sec": 3.0}]},
            "no_callout_reason": "x",
        })
    assert (e.value.status_code, e.value.code) == (422, "motion_prompt_weak")
