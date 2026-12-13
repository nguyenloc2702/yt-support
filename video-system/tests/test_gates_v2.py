"""Cổng v2: mã lỗi đóng, phủ sóng shot/beat, prompt-no-names, dialogue-fit, 3-strike.

Bối cảnh: audit `itm_2cae6528d496` — 68/82 clip không có task chấm nào, 5 clip
đã FAIL vẫn vào bản cuối, điểm trung bình 59.2 trên ngưỡng 92, 23 task mồ côi.
Các test dưới khoá lại từng lỗ mà audit đã đo, để cổng không còn là nghi thức.
"""
from __future__ import annotations

import json
import time

import pytest

from backend.app import service_blind_gate as bg
from backend.app import service_prompt_authoring as pa
from backend.app.config import resolve_style_profile
from backend.app.service_assembler import AssemblerService, ClipGateError
from backend.app.service_items import ItemService
from backend.app.service_todos import TodoService
from backend.app.store import SQLiteStore

ITEM = "itm_gates_v2"
STYLE = " ".join(resolve_style_profile(None)["style_block"].split())


@pytest.fixture()
def store(tmp_path):
    s = SQLiteStore(tmp_path / "gates_v2.db")
    pa.ensure(s)
    bg._ensure(s)
    return s


def _svc(store) -> AssemblerService:
    items = ItemService(store)
    return AssemblerService(store, items, TodoService(store, items))


def _seed_item(store, item_id: str = ITEM, pipeline_version: int = 2) -> None:
    store.execute(
        "INSERT INTO items (id,title,type,status,style_lock_version,pipeline_version) "
        "VALUES (?,?,?,?,?,?)",
        (item_id, "Gates v2", "long_video", "todo", "v3", pipeline_version),
    )


def _seed_shot(
    store,
    item_id: str = ITEM,
    index: int = 1,
    *,
    shot_type: str = "scene",
    voice: str | None = None,
    narration: str = "The station drifts above the cloud layer.",
    beat_id: str | None = None,
    card_null: bool = False,
    downgrade: int = 0,
) -> None:
    card = None
    if not card_null:
        card = json.dumps({"beat_id": beat_id} if beat_id else {"subject": "station"})
    store.execute(
        "INSERT INTO shots (id,item_id,script_version,index_num,shot_type,voice,narration,"
        "audio_start_sec,audio_end_sec,status,prompt_status,downgrade_approved,"
        "shot_card_json,keyframe_reject_count,consecutive_gate_fails) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0,0)",
        (
            f"s_{item_id}_{index}", item_id, 1, index, shot_type, voice, narration,
            float(index - 1) * 8.0, float(index) * 8.0, "pending", "approved",
            int(downgrade), card,
        ),
    )


def _seed_video(
    store,
    item_id: str = ITEM,
    seq: int = 1,
    *,
    covered: list[int] | None = None,
    sha: str | None = None,
) -> None:
    store.execute(
        "INSERT INTO todo_videos (id,item_id,seq_num,video_asset_id,duration_sec,"
        "covered_shot_indexes,sha256,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            f"tv_{item_id}_{seq}", item_id, seq, f"ast_{seq}", 8.0,
            json.dumps(covered if covered is not None else [seq]),
            sha if sha is not None else f"sha-{seq}",
            time.time(), time.time(),
        ),
    )


def _seed_task(
    store,
    item_id: str = ITEM,
    *,
    kind: str = "clip",
    seq: int = 1,
    status: str = "passed",
    verdict: str | None = "pass",
    sha: str | None = None,
    score: int | None = 98,
    task_id: str | None = None,
) -> str:
    tid = task_id or f"bgt_{item_id}_{kind}_{seq}"
    store.execute(
        "INSERT INTO blind_gate_tasks (task_id,item_id,artifact_kind,artifact_seq,"
        "narration,must_show_json,must_not_show_json,rubric,need_judges,status,"
        "final_score,final_verdict,created_at,artifact_sha) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            tid, item_id, kind, seq, "The station drifts.", "[]", "[]",
            "RUBRIC_100@v1", 3, status, score, verdict, time.time(),
            sha if sha is not None else (f"sha-{seq}" if kind == "clip" else None),
        ),
    )
    return tid


def _seed_script(store, item_id: str = ITEM, beats: list[str] | None = None) -> None:
    store.execute(
        "INSERT INTO scripts (id,item_id,version,language,text,scenes_json,status,created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (
            f"scr_{item_id}", item_id, 1, "en", "text",
            json.dumps({"beats": [{"beat_id": b} for b in (beats or [])]}),
            "active", time.time(),
        ),
    )


# ---------------------------------------------------------------------------
# 1. Thiếu task chấm ⇒ chặn, và lỗi phải nêu đúng shot index
# ---------------------------------------------------------------------------

def test_missing_gate_task_blocks_and_names_the_shot(store):
    _seed_item(store)
    _seed_shot(store, index=1)
    _seed_shot(store, index=2)
    _seed_video(store, seq=1, covered=[1])
    _seed_video(store, seq=2, covered=[2])
    _seed_task(store, seq=1, status="passed", verdict="pass")

    svc = _svc(store)
    with pytest.raises(ClipGateError) as e:
        svc._assert_clip_gate_coverage(ITEM, svc.todos.list_videos(ITEM))
    assert e.value.reason == "no_gate_task"
    assert e.value.shot_index == 2
    assert "Shot 2" in e.value.message
    assert e.value.report["blocked_shot_indexes"] == [2]
    assert any(b["code"] == "F13" for b in e.value.report["blocking"])


def test_shot_without_clip_is_also_a_coverage_failure(store):
    """Lời thoại có shot nhưng không có clip ⇒ cũng là 'video không bao giờ chiếu'."""
    _seed_item(store)
    _seed_shot(store, index=1)
    _seed_shot(store, index=2)
    _seed_video(store, seq=1, covered=[1])
    _seed_task(store, seq=1)

    svc = _svc(store)
    with pytest.raises(ClipGateError) as e:
        svc._assert_clip_gate_coverage(ITEM, svc.todos.list_videos(ITEM))
    assert e.value.report["blocking"][0]["reason"] == "shot_without_clip"
    assert e.value.report["blocked_shot_indexes"] == [2]


# ---------------------------------------------------------------------------
# 2. Task failed ⇒ chặn; có downgrade_approved ⇒ cho qua
# ---------------------------------------------------------------------------

def test_failed_gate_blocks_unless_downgrade_approved(store):
    _seed_item(store)
    _seed_shot(store, index=1)
    _seed_video(store, seq=1, covered=[1])
    _seed_task(store, seq=1, status="failed", verdict="fail", score=59)

    svc = _svc(store)
    with pytest.raises(ClipGateError) as e:
        svc._assert_clip_gate_coverage(ITEM, svc.todos.list_videos(ITEM))
    assert e.value.reason == "gate_not_passed"
    assert e.value.report["blocking_codes"] == ["F14"]

    store.execute("UPDATE shots SET downgrade_approved=1 WHERE item_id=? AND index_num=1", (ITEM,))
    report = svc._assert_clip_gate_coverage(ITEM, svc.todos.list_videos(ITEM))
    assert report["blocking"] == []
    assert report["downgraded"][0]["shot_indexes"] == [1]


def test_passed_task_below_configured_threshold_blocks(store, monkeypatch):
    """Ngưỡng đọc từ config, không hardcode 92 trong đường ráp."""
    _seed_item(store)
    _seed_shot(store, index=1)
    _seed_video(store, seq=1, covered=[1])
    _seed_task(store, seq=1, status="passed", verdict="pass", score=93)

    svc = _svc(store)
    svc._assert_clip_gate_coverage(ITEM, svc.todos.list_videos(ITEM))  # 93 >= 92

    monkeypatch.setenv("VIDEO_GATE_PASS_THRESHOLD", "95")
    with pytest.raises(ClipGateError) as e:
        svc._assert_clip_gate_coverage(ITEM, svc.todos.list_videos(ITEM))
    assert e.value.reason == "gate_below_threshold"
    assert e.value.report["threshold"] == 95


def test_open_gate_task_is_not_terminal(store):
    _seed_item(store)
    _seed_shot(store, index=1)
    _seed_video(store, seq=1, covered=[1])
    _seed_task(store, seq=1, status="open", verdict=None, score=None)

    svc = _svc(store)
    with pytest.raises(ClipGateError) as e:
        svc._assert_clip_gate_coverage(ITEM, svc.todos.list_videos(ITEM))
    assert e.value.reason == "gate_not_terminal"


# ---------------------------------------------------------------------------
# 3. Task mồ côi: báo cáo, KHÔNG chặn
# ---------------------------------------------------------------------------

def test_orphan_gate_tasks_are_reported_but_do_not_block(store):
    _seed_item(store)
    _seed_shot(store, index=1)
    _seed_video(store, seq=1, covered=[1])
    _seed_task(store, seq=1, status="passed")
    # Task cho clip không còn tồn tại
    _seed_task(store, kind="clip", seq=99, task_id="bgt_orphan_clip")
    # Task keyframe cho shot không còn tồn tại
    _seed_task(store, kind="keyframe", seq=42, task_id="bgt_orphan_kf")

    svc = _svc(store)
    report = svc._assert_clip_gate_coverage(ITEM, svc.todos.list_videos(ITEM))
    assert report["blocking"] == []
    ids = {o["task_id"] for o in report["orphans"]}
    assert ids == {"bgt_orphan_clip", "bgt_orphan_kf"}


# ---------------------------------------------------------------------------
# 4. Beat coverage — hợp đồng shot_card_json.beat_id
# ---------------------------------------------------------------------------

def test_beat_with_zero_shots_fails(store):
    _seed_item(store)
    _seed_script(store, beats=["b1", "b2"])
    _seed_shot(store, index=1, beat_id="b1")
    _seed_shot(store, index=2, beat_id="b1")
    _seed_video(store, seq=1, covered=[1])
    _seed_video(store, seq=2, covered=[2])
    _seed_task(store, seq=1)
    _seed_task(store, seq=2)

    svc = _svc(store)
    with pytest.raises(ClipGateError) as e:
        svc._assert_clip_gate_coverage(ITEM, svc.todos.list_videos(ITEM))
    assert e.value.report["beat"]["uncovered"] == ["b2"]
    assert any(b["code"] == "F16" for b in e.value.report["blocking"])


def test_shot_claiming_unknown_beat_fails(store):
    _seed_item(store)
    _seed_script(store, beats=["b1"])
    _seed_shot(store, index=1, beat_id="b9")
    _seed_video(store, seq=1, covered=[1])
    _seed_task(store, seq=1)

    svc = _svc(store)
    with pytest.raises(ClipGateError) as e:
        svc._assert_clip_gate_coverage(ITEM, svc.todos.list_videos(ITEM))
    assert e.value.report["beat"]["status"] == "unknown_beat"
    assert any(b["code"] == "F17" for b in e.value.report["blocking"])


def test_null_shot_card_does_not_fail_the_job(store):
    """Job cũ: 7810 shot chưa từng có shot_card_json. NULL = KHÔNG BIẾT."""
    _seed_item(store)
    _seed_script(store, beats=["b1", "b2"])
    _seed_shot(store, index=1, card_null=True)
    _seed_shot(store, index=2, card_null=True)
    _seed_video(store, seq=1, covered=[1])
    _seed_video(store, seq=2, covered=[2])
    _seed_task(store, seq=1)
    _seed_task(store, seq=2)

    svc = _svc(store)
    report = svc._assert_clip_gate_coverage(ITEM, svc.todos.list_videos(ITEM))
    assert report["beat"]["status"] == "unverifiable"
    assert report["blocking"] == []


def test_script_without_beat_ids_is_not_enforced(store):
    _seed_item(store)
    _seed_shot(store, index=1, beat_id="whatever")
    _seed_video(store, seq=1, covered=[1])
    _seed_task(store, seq=1)

    svc = _svc(store)
    report = svc._assert_clip_gate_coverage(ITEM, svc.todos.list_videos(ITEM))
    assert report["beat"]["status"] == "not_declared"


# ---------------------------------------------------------------------------
# 5. prompt-no-names
# ---------------------------------------------------------------------------

def _seed_character(store, name: str, item_id: str = ITEM) -> None:
    store.execute(
        "INSERT INTO character_sheets (id,item_id,version,name,role,hash,status,created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (f"cs_{name}", item_id, 1, name, "engineer", f"h_{name}", "approved", time.time()),
    )


def test_prompt_no_names_catches_person_not_role_and_ignores_style_block(store):
    _seed_character(store, "Elon Musk")
    _seed_character(store, "The Engineer")

    bad = pa.check_prompt_no_names(
        store, ITEM, STYLE + " Elon Musk stands beside the rocket.", STYLE)
    assert [d["code"] for d in bad] == ["F18"]
    assert "Elon Musk" in bad[0]["detail"]

    ok = pa.check_prompt_no_names(
        store, ITEM, STYLE + " The engineer stands beside the rocket.", STYLE)
    assert ok == []

    # Tên chỉ nằm trong style block: không tính (style block không phải lệnh chủ thể).
    style_with_name = STYLE + " Elon Musk reference tone."
    only_style = pa.check_prompt_no_names(store, ITEM, style_with_name, style_with_name)
    assert only_style == []


def test_prompt_no_names_does_not_match_substring_of_a_word(store):
    _seed_character(store, "Ann")
    assert pa.check_prompt_no_names(store, ITEM, STYLE + " The announcement board.", STYLE) == []
    assert pa.check_prompt_no_names(store, ITEM, STYLE + " Ann waits at the gate.", STYLE)


def test_submit_prompt_draft_rejects_person_name(store):
    _seed_item(store)
    _seed_character(store, "Elon Musk")
    _seed_shot(store, index=1, narration="A rocket waits on the pad.")

    with pytest.raises(pa.PromptAuthoringError) as e:
        pa.submit_prompt_draft(store, ITEM, 1, "muse-1", {
            "visual_prompt": STYLE + " Elon Musk stands beside the rocket.",
            "motion_prompt": "The rocket rises slowly as vapour pours off the hull.",
        })
    assert e.value.code == "prompt_names_person"


# ---------------------------------------------------------------------------
# 6. dialogue-fit
# ---------------------------------------------------------------------------

def test_dialogue_fit_catches_quote_typed_with_plain_narration():
    defects = pa.check_dialogue_fit({
        "shot_type": "quote", "voice": "narrator",
        "narration": "The engineer said the station would last forever.",
    })
    assert [d["code"] for d in defects] == ["F19", "F19"]
    assert any("character_2" in d["detail"] for d in defects)
    assert any("trích dẫn" in d["detail"] for d in defects)


def test_dialogue_fit_catches_quoted_speech_on_scene_shot():
    defects = pa.check_dialogue_fit({
        "shot_type": "scene", "voice": "narrator",
        "narration": 'The engineer said "we will be back by spring".',
    })
    assert [d["code"] for d in defects] == ["F19"]
    assert "quote" in defects[0]["detail"]


def test_dialogue_fit_accepts_correct_pairs():
    assert pa.check_dialogue_fit({
        "shot_type": "quote", "voice": "character_2",
        "narration": '"We will be back by spring," the engineer said.',
    }) == []
    assert pa.check_dialogue_fit({
        "shot_type": "scene", "voice": "narrator",
        "narration": "The engineer walked back to the airlock.",
    }) == []


def test_submit_prompt_draft_rejects_quote_shot_with_plain_narration(store):
    _seed_item(store)
    _seed_shot(store, index=1, shot_type="quote", voice="narrator",
               narration="The engineer said the station would last forever.")

    with pytest.raises(pa.PromptAuthoringError) as e:
        pa.submit_prompt_draft(store, ITEM, 1, "muse-1", {
            "visual_prompt": STYLE + " The engineer inside the station corridor.",
            "motion_prompt": "The engineer walks along the corridor as panels glow.",
        })
    assert e.value.code == "dialogue_fit"


# ---------------------------------------------------------------------------
# 7. Ba lần là ngưỡng: giữ đúng ở 3, không phải 2, không phải 4
# ---------------------------------------------------------------------------

def _fake_task(store, task_id: str, item_id: str = ITEM, kind: str = "keyframe", seq: int = 1) -> dict:
    store.execute(
        "INSERT INTO blind_gate_tasks (task_id,item_id,artifact_kind,artifact_seq,"
        "narration,must_show_json,must_not_show_json,rubric,need_judges,status,created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (task_id, item_id, kind, seq, "n", "[]", "[]", "RUBRIC_100@v1", 3, "failed", time.time()),
    )
    return {"task_id": task_id, "item_id": item_id, "artifact_kind": kind, "artifact_seq": seq}


def _strike_row(store, item_id: str = ITEM, index: int = 1) -> dict:
    return store.query_one(
        "SELECT prompt_status, keyframe_reject_count, consecutive_gate_fails, "
        "held_reason, held_detail FROM shots WHERE item_id=? AND index_num=?",
        (item_id, index),
    )


def test_three_strike_holds_at_exactly_three(store):
    _seed_item(store)
    _seed_shot(store, index=1)
    store.execute(
        "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,image_asset_id) "
        "VALUES ('kf1',?,'keyframe',1,1,'ast_kf1')", (ITEM,))

    bg._record_shot_fail_once(store, _fake_task(store, "t1"))
    row = _strike_row(store)
    assert row["keyframe_reject_count"] == 1
    assert row["prompt_status"] != "needs_owner"

    bg._record_shot_fail_once(store, _fake_task(store, "t2"))
    row = _strike_row(store)
    assert row["keyframe_reject_count"] == 2
    assert row["prompt_status"] != "needs_owner"

    bg._record_shot_fail_once(store, _fake_task(store, "t3"))
    row = _strike_row(store)
    assert row["keyframe_reject_count"] == 3
    assert row["prompt_status"] == "needs_owner"
    assert row["held_reason"] == "HUMAN_REJECT"
    assert "3 lần" in row["held_detail"]

    # Cùng task chấm lại không đếm thêm (circuit_counted).
    bg._record_shot_fail_once(store, {"task_id": "t3", "item_id": ITEM,
                                      "artifact_kind": "keyframe", "artifact_seq": 1})
    assert _strike_row(store)["keyframe_reject_count"] == 3


def test_three_strike_limit_is_configurable(store, monkeypatch):
    assert bg.three_strike_limit() == 3
    monkeypatch.setenv("VIDEO_GATE_STRIKE_LIMIT", "2")
    assert bg.three_strike_limit() == 2

    _seed_item(store)
    _seed_shot(store, index=1)
    store.execute(
        "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,image_asset_id) "
        "VALUES ('kf1',?,'keyframe',1,1,'ast_kf1')", (ITEM,))
    bg._record_shot_fail_once(store, _fake_task(store, "c1"))
    assert _strike_row(store)["prompt_status"] != "needs_owner"
    bg._record_shot_fail_once(store, _fake_task(store, "c2"))
    assert _strike_row(store)["prompt_status"] == "needs_owner"


# ---------------------------------------------------------------------------
# 8. Mã lỗi là tập ĐÓNG
# ---------------------------------------------------------------------------

def test_unknown_defect_code_raises():
    with pytest.raises(bg.UnknownDefectCode):
        bg.defect("F99")
    with pytest.raises(bg.UnknownDefectCode):
        bg.defect("static_pan_only")  # tên cũ không phải mã
    with pytest.raises(bg.UnknownDefectCode):
        bg.hard_fails([{"code": "F00"}])


def test_defect_table_covers_f1_to_f19_with_required_fields():
    assert list(bg.DEFECT_CODES) == [f"F{i}" for i in range(1, 20)]
    for code, meta in bg.DEFECT_CODES.items():
        assert set(meta) == {"name", "severity", "fix_by", "hint"}, code
        assert meta["severity"] in {"hard_fail", "soft"}, code
        assert meta["fix_by"] in {"writer", "keyframe", "clip"}, code
        assert meta["hint"].strip(), code

    rec = bg.defect("F3", "  Ken Burns zoom  ")
    assert rec == {
        "code": "F3", "name": "STATIC_PAN_ONLY", "severity": "hard_fail",
        "fix_by": "clip", "hint": bg.DEFECT_CODES["F3"]["hint"],
        "detail": "Ken Burns zoom",
    }
    assert bg.hard_fails([rec, bg.defect("F15", "orphan")]) == ["F3"]


# ---------------------------------------------------------------------------
# 9. Watermark @StickSto KHÔNG BAO GIỜ là lỗi (đã từng bị báo nhầm)
# ---------------------------------------------------------------------------

def test_channel_watermark_is_never_a_defect():
    assert bg.watermark_defect("@StickSto") is None
    assert bg.watermark_defect("WATERMARK: @StickSto burned into bottom-right") is None
    assert bg.watermark_defect("the @StickSto watermark is intentional") is None


def test_provider_watermark_is_a_defect():
    rec = bg.watermark_defect("WATERMARK: © Getty Images in the corner")
    assert rec is not None and rec["code"] == "F12"
    assert bg.watermark_defect("Shutterstock watermark across the frame")["code"] == "F12"
    # Chỉ nhắc chữ "logo" của chủ thể thì không phải watermark.
    assert bg.watermark_defect("NASA logo on the rocket body") is None


# ---------------------------------------------------------------------------
# Task 6 — thang chi phí L1–L7
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "shot,level",
    [
        ({"narration": "The bar chart rises past 40 percent.", "shot_type": "diagram"}, 1),
        ({"narration": "A wide landscape of the valley at dusk.", "shot_type": "scene"}, 3),
        ({"narration": "A satellite drifts slowly above the clouds.", "shot_type": "scene"}, 4),
        ({"narration": "The engineer walks along the corridor.", "shot_type": "scene"}, 5),
        ({"narration": "The booster ignites and the plume explodes outward.",
          "shot_type": "scene"}, 6),
        ({"narration": "A crowd of workers floods the square.", "shot_type": "scene"}, 7),
    ],
)
def test_cost_ladder_picks_the_cheapest_path(shot, level):
    out = bg.classify_cost_ladder(shot)
    assert out["level"] == level, out
    assert out["path"] == bg.COST_LADDER[level]["path"]
    assert out["reason"]


def test_cost_ladder_reads_shot_card_without_crashing_on_null():
    out = bg.classify_cost_ladder({
        "narration": "The document lies on the desk.",
        "shot_card_json": None,
    })
    assert out["level"] == 1
    out2 = bg.classify_cost_ladder({
        "narration": "A turbine spins up.",
        "shot_card_json": json.dumps({"mechanism": "steam drives the turbine blades"}),
    })
    assert out2["level"] == 6
