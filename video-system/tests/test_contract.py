"""Hợp đồng sinh artefact: lệnh gen, thang chấm và ảnh thật phải là một.

Sự cố nguồn: ba keyframe vẽ lại theo lệnh mới bị chấm 0 / 87 / 94. Không phải
ảnh xấu — `visual_prompt` ghi "thân kín, không cutaway" còn `must_show` đòi "hai
ghế trống". Hệ thống tự đặt một yêu cầu rồi tự trượt nó. Bộ test này khoá lại
đúng chỗ đó: không được giao cho judge một yêu cầu mà lệnh gen chưa từng nêu.
"""
from __future__ import annotations

import pytest

from backend.app import service_blind_gate as bg
from backend.app import service_contract as ct
from backend.app.store import SQLiteStore

STYLE = (
    "Stylized 3D animated film still, feature-quality render, soft rounded forms, "
    "matte surfaces, subsurface skin shading, volumetric lighting, shallow depth of "
    "field, cinematic wide 16:9, rich cinematic colour grade, NOT photorealistic, "
    "NOT live action, NOT 2D illustration, NOT anime, NOT stick figure, no text, "
    "no letters, no numbers, no watermark."
)
BODY = (
    " A Crew Dragon capsule alone in low Earth orbit, blunt truncated cone body, "
    "flat circular docking hatch on top, small round portholes low on the side, "
    "cylindrical trunk with dark solar half-panels. Match the reference exactly."
)
DRAGON_NOTES = (
    "blunt truncated cone body; flat circular docking hatch on top; small round "
    "portholes low on the side; cylindrical trunk with solar half-panels"
)
STREET_NOTES = (
    "red dirt road; corrugated iron single-storey buildings; tall Norfolk pine "
    "trees; flat dusty horizon"
)


@pytest.fixture()
def store(tmp_path):
    return SQLiteStore(tmp_path / "contract.db")


def _shot(store, prompt=STYLE + BODY, index=1):
    store.execute(
        "INSERT INTO shots (id,item_id,index_num,status,visual_prompt) "
        "VALUES (?,?,?,'pending',?)",
        (f"s{index}", "itm_c", index, prompt),
    )


def _ref(store, seq, note, shot_index=1):
    store.execute(
        "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,image_asset_id,note) "
        "VALUES (?,?,?,?,?,?,?)",
        (f"r{seq}", "itm_c", "reference", seq, shot_index, f"ast_{seq}", note),
    )


def _keyframe(store, seq=1, shot_index=1):
    store.execute(
        "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,image_asset_id) "
        "VALUES (?,?,?,?,?,?)",
        (f"k{seq}", "itm_c", "keyframe", seq, shot_index, f"ast_k{seq}"),
    )


# --------------------------------------------------------------------------- #
# giao của hai tập
# --------------------------------------------------------------------------- #

def test_must_show_is_the_intersection_of_facts_and_command(store):
    """Mệnh đề lệnh không nêu KHÔNG được vào thang chấm.

    Đây chính là cơ chế đẻ ra điểm 0: thang chấm đòi một thứ lệnh chưa từng đặt.
    """
    _shot(store)
    _ref(store, 1, DRAGON_NOTES)
    _ref(store, 2, "a big rectangular picture window on the side; two empty seats inside")

    c = ct.build(store, "itm_c", 1)
    joined = " ".join(c["must_show"]).lower()
    assert "truncated cone" in joined
    assert "docking hatch" in joined
    # Lệnh không hề nhắc cửa sổ lớn / hai ghế trống → judge cũng không được đòi.
    assert "picture window" not in joined
    assert "empty seats" not in joined
    omitted = " ".join(c["omitted_facts"]).lower()
    assert "picture window" in omitted or "empty seats" in omitted
    assert c["valid"] is True


def test_command_that_ignores_every_fact_is_blocked(store):
    _shot(store, prompt=STYLE + " A grey abstract shape on a black background.")
    _ref(store, 1, DRAGON_NOTES)
    c = ct.build(store, "itm_c", 1)
    assert c["valid"] is False
    assert "no_fact_in_command" in c["blocking_codes"]


def test_facts_are_taken_round_robin_so_background_cannot_crowd_out_subject(store):
    """Ảnh nền có seq nhỏ hơn ảnh chủ thể — lấy tuần tự thì chủ thể bị cắt mất."""
    _shot(store)
    _ref(store, 1, STREET_NOTES)     # nền, seq nhỏ
    _ref(store, 2, DRAGON_NOTES)     # chủ thể, seq lớn
    facts = ct.facts_for_shot(store, "itm_c", 1, limit=4)
    joined = " ".join(facts).lower()
    assert "truncated cone" in joined, facts
    assert "dirt" in joined or "corrugated" in joined, facts


def test_fact_mentioning_text_is_dropped_because_style_forbids_text(store):
    _shot(store)
    _ref(store, 1, DRAGON_NOTES + "; red UNITED STATES lettering on the side")
    c = ct.build(store, "itm_c", 1)
    assert not any("lettering" in f.lower() for f in c["must_show"])
    assert any(v["code"] == "fact_conflicts_with_style" for v in c["violations"])
    # Bỏ mệnh đề đó không phải lỗi khớp nối → không chặn.
    assert c["valid"] is True


# --------------------------------------------------------------------------- #
# lệnh hỏng bị chặn ở cửa
# --------------------------------------------------------------------------- #

def test_truncated_command_blocks_the_gate(store):
    """Prompt bị công cụ gen cắt giữa câu đã từng thành lệnh của bản ghi."""
    cut = (STYLE + BODY)[:520].rstrip()
    _shot(store, prompt=cut)
    _ref(store, 1, DRAGON_NOTES)
    c = ct.build(store, "itm_c", 1)
    assert c["valid"] is False
    assert "command_truncated" in c["blocking_codes"]


def test_command_without_style_block_is_blocked(store):
    _shot(store, prompt="A Crew Dragon capsule, blunt truncated cone body, "
                        "flat circular docking hatch on top. Match the reference exactly.")
    _ref(store, 1, DRAGON_NOTES)
    c = ct.build(store, "itm_c", 1)
    assert "style_block_missing" in c["blocking_codes"]


def test_shot_without_references_is_valid(store):
    """Shot không có ảnh thật (vật hư cấu) không được bị chặn oan."""
    _shot(store)
    c = ct.build(store, "itm_c", 1)
    assert c["valid"] is True
    assert c["must_show"] == []
    assert c["reference_ids"] == []


def test_missing_shot_row_does_not_block(store):
    c = ct.build(store, "itm_c", 9)
    assert c["shot_exists"] is False
    assert c["valid"] is True


def test_references_without_facts_are_blocked(store):
    _shot(store)
    _ref(store, 1, "")
    c = ct.build(store, "itm_c", 1)
    assert "no_facts" in c["blocking_codes"]


# --------------------------------------------------------------------------- #
# cụm bị cấm: đòi thì chặn, cấm thì không
# --------------------------------------------------------------------------- #

def test_banned_term_asked_for_blocks_the_gate(store):
    _shot(store, prompt=STYLE + BODY + " Soft crayon outlines on the hull.")
    c = ct.build(store, "itm_c", 1)
    assert "banned_term_in_command" in c["blocking_codes"]


def test_banned_term_inside_a_negation_is_not_a_violation(store):
    """775 shot thật ghi "Absolutely NOT flat vector cartoon/3D/crayon texture".

    Đó là câu CẤM crayon — đúng ý style lock. Phép kiểm cũ chỉ hỏi "chuỗi con có
    mặt không" nên biến câu đúng thành lỗi chặn, và 6 job bị xếp sai là hỏng.
    """
    _shot(store, prompt=STYLE + BODY +
          " Absolutely NOT flat vector cartoon/3D/crayon texture.")
    c = ct.build(store, "itm_c", 1)
    assert "banned_term_in_command" not in c["blocking_codes"]


def test_banned_term_negated_in_one_clause_but_asked_in_another(store):
    """Một mệnh đề cấm không xoá được một mệnh đề khác đòi."""
    _shot(store, prompt=STYLE + BODY +
          " Not a crayon sketch. Render the watercolor wash across the sky.")
    c = ct.build(store, "itm_c", 1)
    assert "banned_term_in_command" in c["blocking_codes"]


# --------------------------------------------------------------------------- #
# cổng chấm từ chối thang chấm lệch lệnh
# --------------------------------------------------------------------------- #

def test_gate_refuses_must_show_the_command_never_asked_for(store):
    """Đúng ca 2026-12-05: lệnh ghi 'thân kín', thang chấm đòi 'hai ghế trống'."""
    _shot(store, prompt=STYLE + BODY + " The capsule is sealed: no open hatch, "
                                       "no cutaway.")
    _ref(store, 1, DRAGON_NOTES)
    _keyframe(store)
    with pytest.raises(bg.GateError) as e:
        bg.create_task(store, {
            "item_id": "itm_c", "artifact_kind": "keyframe", "artifact_seq": 1,
            "narration": "This one goes up empty.",
            "must_show": ["two empty seats", "blunt truncated cone"],
            "reference_ids": [1],
        }, "owner")
    assert e.value.code == "must_show_not_in_command"
    assert "two empty seats" in e.value.message


def test_gate_refuses_when_the_command_is_broken(store):
    _shot(store, prompt=(STYLE + BODY)[:520].rstrip())
    _ref(store, 1, DRAGON_NOTES)
    _keyframe(store)
    with pytest.raises(bg.GateError) as e:
        bg.create_task(store, {
            "item_id": "itm_c", "artifact_kind": "keyframe", "artifact_seq": 1,
            "narration": "x", "reference_ids": [1],
        }, "owner")
    assert e.value.code == "contract_invalid"
    assert "command_truncated" in e.value.message


def test_gate_derives_must_show_from_the_contract(store):
    _shot(store)
    _ref(store, 1, DRAGON_NOTES)
    _keyframe(store)
    task = bg.create_task(store, {
        "item_id": "itm_c", "artifact_kind": "keyframe", "artifact_seq": 1,
        "narration": "This one goes up empty.", "reference_ids": [1],
    }, "owner")
    joined = " ".join(task["must_show"]).lower()
    assert "truncated cone" in joined
    assert "docking hatch" in joined


# --------------------------------------------------------------------------- #
# prompt thực thi chỉ được thay lệnh khi nó không làm lệnh yếu đi
# --------------------------------------------------------------------------- #

def test_adoption_refused_when_prompt_is_truncated(store):
    _shot(store)
    _ref(store, 1, DRAGON_NOTES)
    cut = (STYLE + BODY + " Right hand on the console with thumb and four fingers correct")[:600]
    ok, why = ct.adoptable(store, "itm_c", 1, cut)
    assert ok is False
    assert why[0]["code"] in {"candidate_fails_contract", "candidate_loses_facts"}
    assert "command_truncated" in str(why[0].get("codes"))


def test_adoption_refused_when_prompt_drops_a_covered_fact(store):
    _shot(store)
    _ref(store, 1, DRAGON_NOTES)
    weak = STYLE + " A capsule in orbit. Match the reference exactly."
    ok, why = ct.adoptable(store, "itm_c", 1, weak)
    assert ok is False
    assert why[0]["code"] in {"candidate_loses_facts", "candidate_fails_contract"}


def test_adoption_allowed_when_prompt_keeps_everything(store):
    _shot(store)
    _ref(store, 1, DRAGON_NOTES)
    better = STYLE + BODY + " Cold steel key light from the left."
    ok, why = ct.adoptable(store, "itm_c", 1, better)
    assert ok is True, why


# --------------------------------------------------------------------------- #
# must_not_show đọc từ chính lệnh
# --------------------------------------------------------------------------- #

def test_not_clauses_come_from_the_shot_not_the_style_block(store):
    _shot(store, prompt=STYLE + BODY + " NOT a pointed nose cone, NOT an oil drum.")
    _ref(store, 1, DRAGON_NOTES)
    c = ct.build(store, "itm_c", 1)
    joined = " ".join(c["must_not_show"]).lower()
    assert "pointed nose cone" in joined
    assert "oil drum" in joined
    # NOT của style block không được lẫn vào.
    assert "photorealistic" not in joined
    assert "anime" not in joined


# --------------------------------------------------------------------------- #
# audit
# --------------------------------------------------------------------------- #

def test_audit_lists_the_broken_shot(store):
    _shot(store, index=1)
    _shot(store, index=2, prompt=(STYLE + BODY)[:400].rstrip())
    _ref(store, 1, DRAGON_NOTES)
    out = ct.audit(store, "itm_c")
    assert out["valid"] is False
    assert out["invalid_shots"] == [2]
    assert "command_truncated" in out["violation_codes"]


def test_stem_keeps_singular_and_plural_matched():
    assert ct._stem("portholes") == ct._stem("porthole")
    assert ct._stem("panels") == ct._stem("panel")
    # Không được cắt cụt những từ mà 's' là gốc.
    assert ct._stem("glass") == "glass"


# --------------------------------------------------------------------------- #
# các lỗ do review độc lập tìm ra — khoá lại để không tái phát
# --------------------------------------------------------------------------- #

def test_fact_without_ascii_terms_is_not_silently_covered(store):
    """Mệnh đề tiếng Việt cho terms() = [] — trước đây được coi là "đã nêu"."""
    _shot(store, prompt=STYLE + BODY)
    _ref(store, 1, "thân tàu kín, không có cửa sổ lớn")
    c = ct.build(store, "itm_c", 1)
    assert c["must_show"] == []
    assert c["facts"] == []
    # Không đối chiếu được thì không được cho qua, nhưng cũng không chặn oan:
    # không có mệnh đề nào dùng được là chuyện của dữ liệu, báo qua no_facts.
    assert "no_facts" in c["blocking_codes"]


def test_stem_handles_se_plurals(store):
    assert ct._stem("cases") == ct._stem("case")
    assert ct._stem("horses") == ct._stem("horse")
    assert ct._stem("boxes") == ct._stem("box")
    assert ct._phrase_covered("small nose", "small noses")


def test_adoption_refused_when_truncation_is_papered_over_with_a_period(store):
    """Công cụ gen cắt prompt rồi tự thêm dấu chấm — kiểm mỗi ký tự cuối là hời."""
    _shot(store)
    _ref(store, 1, DRAGON_NOTES)
    cut = (STYLE + BODY + " Right hand on the console with thumb and four fingers")[:560]
    ok, why = ct.adoptable(store, "itm_c", 1, cut.rstrip() + ".")
    assert ok is False
    assert why[0]["code"] in {"candidate_fails_contract", "candidate_loses_facts"}


def test_not_clauses_reads_lowercase_no_as_well(store):
    _shot(store, prompt=STYLE + BODY +
          " The capsule is sealed: no open hatch, no cutaway, no crew aboard.")
    _ref(store, 1, DRAGON_NOTES)
    c = ct.build(store, "itm_c", 1)
    joined = " ".join(c["must_not_show"]).lower()
    assert "open hatch" in joined
    assert "cutaway" in joined


def test_shot_without_a_row_blocks_an_artefact_that_claims_it(store):
    """Artefact có shot_index mà không có hàng shots: không có lệnh để đối chiếu."""
    _ref(store, 1, DRAGON_NOTES)
    _keyframe(store)
    with pytest.raises(bg.GateError) as e:
        bg.create_task(store, {
            "item_id": "itm_c", "artifact_kind": "keyframe", "artifact_seq": 1,
            "narration": "x", "reference_ids": [1],
            "must_show": ["a dragon doing a handstand"],
        }, "owner")
    assert e.value.code == "shot_missing"


# --------------------------------------------------------------------------- #
# sửa lệnh thì artefact cũ mất hiệu lực
# --------------------------------------------------------------------------- #

def test_editing_the_command_makes_the_keyframe_stale(store):
    """Sửa prompt mà ảnh cũ vẫn được tính: artefact bảo chứng bằng câu chữ cũ."""
    _shot(store)
    _ref(store, 1, DRAGON_NOTES)
    _keyframe(store)
    store.execute(
        "UPDATE shots SET keyframe_asset_id='ast_k1', keyframe_status='approved', "
        "keyframe_command_hash=? WHERE item_id='itm_c' AND index_num=1",
        (ct.command_hash(STYLE + BODY),),
    )
    assert ct.keyframe_is_stale(store, "itm_c", 1) is False

    store.execute("UPDATE shots SET visual_prompt=? WHERE item_id='itm_c'",
                  (STYLE + BODY + " Cold steel key light from the left.",))
    assert ct.keyframe_is_stale(store, "itm_c", 1) is True


def test_unknown_provenance_is_not_called_stale(store):
    """Ảnh cũ chưa có dấu vết lệnh — không kết luận, đừng chặn oan."""
    _shot(store)
    _ref(store, 1, DRAGON_NOTES)
    _keyframe(store)
    store.execute(
        "UPDATE shots SET keyframe_asset_id='ast_k1', keyframe_status='approved' "
        "WHERE item_id='itm_c' AND index_num=1")
    assert ct.keyframe_is_stale(store, "itm_c", 1) is False


def test_context_label_does_not_drag_the_whole_fact_into_the_rubric(store):
    """'Crew Dragon docked at ISS: blunt truncated cone' — phần nhãn bối cảnh
    không được đi cùng phần hình khối, nếu không judge đòi cả ISS trong khi lệnh
    ghi 'capsule alone in orbit'."""
    _shot(store)
    _ref(store, 1, "Crew Dragon docked at ISS: blunt truncated cone; "
                   "flat circular docking hatch on top")
    c = ct.build(store, "itm_c", 1)
    joined = " ".join(c["must_show"]).lower()
    assert "truncated cone" in joined
    assert "docked at iss" not in joined
    assert any("docked at iss" in f.lower() for f in c["omitted_facts"])
