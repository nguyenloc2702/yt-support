"""Shot card 14 trường — nguồn duy nhất của prompt, và luật nhân vật.

Ba lỗi thật của job ISS (`itm_2cae6528d496`) khoá lại ở đây:

1. **Hình không đỡ lời**: 22 shot có số nhưng chỉ 2 prompt nhắc tới con số, vì
   prompt được ghép từ `shot.get(...)` rải rác chứ không từ một bản ghi.
   Từ đây `build_visual_prompt` / `build_motion_prompt` chỉ đọc `shot_card`.
2. **Nhân vật chiếm hook**: shot 1-3 là những shot nhân vật duy nhất và phủ 32
   giây đầu. Owner chốt: "không nên đặt nặng quá vào yếu tố nhân vật".
3. **Beat không đối chiếu được**: cổng beat của agent khác cần một sổ beat ổn
   định và mỗi shot mang đúng một `beat_id` nằm trong sổ đó.
"""
from __future__ import annotations

import pytest

from backend.app.pipeline_en import script_generator_en as gen

CARD_FIELDS = {
    "subject", "action", "mechanism", "setting", "scale", "camera", "light",
    "palette", "key_numbers", "on_screen_text", "shot_type", "beat_id",
    "continuity", "duration_target_sec",
}


def _shot(**kw):
    base = {
        "narration": "The radiators were built for fifteen years.",
        "shot_type": "scene",
        "beat_type": "story",
        "visual_brief": "a grey radiator panel over the cloud deck",
    }
    base.update(kw)
    return base


# -- 1. chuẩn hoá: điền mặc định, không raise trên rác ------------------------


@pytest.mark.parametrize("raw", [None, {}, "garbage", [], 42, {"mechanism": 7}, {"scale": None}])
def test_normalize_shot_card_never_raises(raw):
    card = gen._normalize_shot_card(raw, _shot(), 4)
    assert isinstance(card, dict)
    assert set(card) == CARD_FIELDS


def test_normalize_shot_card_fills_sensible_defaults():
    card = gen._normalize_shot_card({}, _shot(), 4)
    # subject lấy từ visual_brief, không để trống
    assert card["subject"] == "a grey radiator panel over the cloud deck"
    assert card["scale"]  # cỡ cảnh luôn có
    assert card["camera"]  # cú máy luôn có
    assert card["light"]  # trạng thái sáng luôn có
    assert card["palette"]  # bảng màu lấy từ profile
    assert card["shot_type"] == "scene"
    assert card["mechanism"] == []
    assert card["key_numbers"] == []
    assert card["on_screen_text"] is None
    assert card["continuity"] == ""


def test_card_palette_comes_from_the_style_profile():
    """Palette là thuộc tính của phong cách, không phải của từng shot."""
    from backend.app.service_contract import style_palette

    a = gen._normalize_shot_card({}, _shot(narration="a hatch opens"), 1)
    b = gen._normalize_shot_card({}, _shot(narration="a truss turns"), 7)
    assert a["palette"] == b["palette"] == style_palette()


# -- 2. đủ 14 trường ---------------------------------------------------------


def test_card_has_exactly_the_fourteen_fields():
    card = gen._normalize_shot_card({}, _shot(), 1)
    assert set(card) == CARD_FIELDS
    assert len(card) == 14
    assert set(gen.SHOT_CARD_FIELDS) == CARD_FIELDS


def test_card_keeps_what_the_writer_supplied():
    card = gen._normalize_shot_card(
        {
            "subject": "the radiator manifold",
            "action": "the manifold cracks open",
            "setting": "the truss, night side",
            "scale": "macro, the seam fills the frame",
            "camera": "slow tilt down",
            "light": "hard sunlight, cold shadow",
            "continuity": "same truss as the previous shot",
        },
        _shot(),
        3,
    )
    assert card["subject"] == "the radiator manifold"
    assert card["action"] == "the manifold cracks open"
    assert card["setting"] == "the truss, night side"
    assert card["camera"] == "slow tilt down"
    assert card["continuity"] == "same truss as the previous shot"


# -- 3. prompt đọc từ card ---------------------------------------------------


def test_visual_prompt_reads_the_card_not_the_shot():
    """Đổi `camera` trong card là prompt đổi — bằng chứng nó đọc card."""
    shot = _shot()
    shot["shot_card"] = gen._normalize_shot_card({}, shot, 2)
    first = gen.build_visual_prompt(shot, 2, 10)
    shot["shot_card"]["camera"] = "whip pan left then settle"
    second = gen.build_visual_prompt(shot, 2, 10)
    assert first != second
    assert "whip pan left then settle" in second
    assert "whip pan left then settle" not in first


def test_visual_prompt_carries_subject_action_setting_scale():
    shot = _shot()
    shot["shot_card"] = gen._normalize_shot_card(
        {
            "subject": "the radiator manifold",
            "action": "the manifold cracks open",
            "setting": "the truss, night side",
            "scale": "macro, the seam fills the frame",
        },
        shot,
        2,
    )
    prompt = gen.build_visual_prompt(shot, 2, 10)
    for fragment in (
        "the radiator manifold",
        "the manifold cracks open",
        "the truss, night side",
        "macro, the seam fills the frame",
    ):
        assert fragment in prompt


def test_motion_prompt_reads_the_card():
    shot = _shot()
    shot["shot_card"] = gen._normalize_shot_card({}, shot, 2)
    first = gen.build_motion_prompt(shot, 2)
    shot["shot_card"]["camera"] = "slow crane up"
    second = gen.build_motion_prompt(shot, 2)
    assert first != second
    assert "slow crane up" in second


# -- 4. duration_target_sec --------------------------------------------------


@pytest.mark.parametrize("words", [8, 16, 20, 27])
def test_duration_target_follows_the_word_count(words):
    narration = " ".join(["word"] * words)
    card = gen._normalize_shot_card({}, _shot(narration=narration), 1)
    assert card["duration_target_sec"] == pytest.approx(
        words / gen.WORDS_PER_SEC, abs=0.05
    )


def test_duration_target_is_recomputed_after_a_merge():
    """Gộp hai shot thì độ dài dự kiến phải theo lời bình mới."""
    card = gen._normalize_shot_card(
        {"duration_target_sec": 99.0}, _shot(narration="one two three four"), 1
    )
    assert card["duration_target_sec"] == pytest.approx(4 / gen.WORDS_PER_SEC, abs=0.05)


# -- 5. beat_id --------------------------------------------------------------


def test_every_shot_carries_one_beat_id_from_the_ledger():
    shots = [
        _shot(narration=f"line number {i} keeps the story moving", continues_previous=(i % 2 == 0))
        for i in range(1, 9)
    ]
    beats = gen.assign_beat_ids(shots)
    ledger = {b["id"] for b in beats}
    assert ledger, "sổ beat rỗng"
    for s in shots:
        assert s["beat_id"] in ledger
    # mọi beat đều có ít nhất một shot
    assert {s["beat_id"] for s in shots} == ledger


def test_beats_group_several_shots_instead_of_one_to_one():
    shots = [
        _shot(narration="first clause of the sentence runs on", continues_previous=False),
        _shot(narration="second clause keeps the same beat", continues_previous=True),
        _shot(narration="third clause closes the beat", continues_previous=True),
        _shot(narration="a new sentence opens a new beat", continues_previous=False),
    ]
    beats = gen.enumerate_beats(shots)
    assert len(beats) == 2, beats
    assert beats[0]["text"].startswith("first clause")
    assert "third clause" in beats[0]["text"]
    assert beats[1]["text"].startswith("a new sentence")


def test_beat_ledger_is_deterministic():
    shots = [
        _shot(narration=f"shot {i} narration line", continues_previous=(i % 3 == 0))
        for i in range(1, 7)
    ]
    assert gen.enumerate_beats(shots) == gen.enumerate_beats(shots)


def test_positional_assignment_covers_every_beat():
    beats = [{"id": "b1", "text": "a"}, {"id": "b2", "text": "b"}, {"id": "b3", "text": "c"}]
    ids = gen._positional_beat_ids(7, beats)
    assert len(ids) == 7
    assert set(ids) == {"b1", "b2", "b3"}, ids
    assert ids == sorted(ids), "beat phải đi theo thứ tự shot"


def test_beat_id_never_escapes_the_ledger_on_normalized_llm_shots():
    raw = [
        {
            "index": i,
            "narration": f"The panel number {i} turns toward the sun.",
            "beat_type": "explain",
            "shot_type": "scene",
            "beat_id": 1 if i < 3 else 2,
        }
        for i in range(1, 6)
    ]
    shots = gen.normalize_llm_shots(raw)
    beats = gen.enumerate_beats(shots)
    ledger = {b["id"] for b in beats}
    assert all(s["beat_id"] in ledger for s in shots)
    assert {s["beat_id"] for s in shots} == ledger


def test_normalized_llm_shots_carry_a_full_card():
    raw = [
        {
            "index": 1,
            "narration": "The radiators were built for fifteen years.",
            "beat_type": "story",
            "shot_type": "scene",
            "subject": "a grey radiator panel",
            "camera": "slow push-in",
            "beat_id": 1,
        }
    ]
    shots = gen.normalize_llm_shots(raw)
    assert len(shots) == 1
    card = shots[0]["shot_card"]
    assert set(card) == CARD_FIELDS
    assert card["subject"] == "a grey radiator panel"
    assert card["camera"] == "slow push-in"
    assert shots[0]["beat_id"] == "b1"


# -- 6. luật nhân vật --------------------------------------------------------


def test_a_radiator_shot_gets_no_character():
    policy = gen._character_policy(
        "The radiators were built for fifteen years.", "scene", 9
    )
    assert policy["needs_character"] is False
    assert policy["reason"]


def test_narration_that_names_a_person_gets_a_character():
    assert gen._character_policy(
        "The engineer who built it is long retired.", "scene", 9
    )["needs_character"] is True
    assert gen._character_policy(
        "Musk said the station would last.", "scene", 9
    )["needs_character"] is True
    # câu thoại trích dẫn: có lời nói thì có người nói
    assert gen._character_policy(
        '"Get in the lifeboat," the controller said.', "quote", 9
    )["needs_character"] is True


def test_negated_or_collective_person_reference_does_not_add_a_character():
    # "Nobody left. Not one person." — phủ định thì khung phải trống
    assert gen._character_policy(
        "Nobody left. Not one person.", "scene", 9
    )["needs_character"] is False
    # "the largest thing humans ever built" là cách nói tập thể trừu tượng
    assert gen._character_policy(
        "The largest thing humans ever built will burn.", "scene", 9
    )["needs_character"] is False


def test_a_shot_with_no_character_never_mentions_a_figure():
    for shot_type in gen.SHOT_TYPES:
        shot = _shot(shot_type=shot_type, needs_character=False, character_ids=[])
        prompt = gen.build_visual_prompt(shot, 6, 20).lower()
        assert "main character" not in prompt
        assert "one figure midground" not in prompt
        assert "the speaker" not in prompt
        motion = gen.build_motion_prompt(shot, 6).lower()
        assert "main character" not in motion


def test_crowd_and_diagram_templates_do_not_force_a_character():
    crowd = gen.build_visual_prompt(_shot(shot_type="crowd", needs_character=False), 6, 20)
    assert "no individual person is the subject" in crowd.lower()
    diagram = gen.build_visual_prompt(_shot(shot_type="diagram", needs_character=False), 6, 20)
    assert "main character" not in diagram.lower()


# -- 7. hook: ba shot đầu không có nhân vật ----------------------------------


@pytest.mark.parametrize("index", [1, 2, 3])
def test_first_three_shots_get_no_character_for_object_narration(index):
    policy = gen._character_policy(
        "The radiators were built for fifteen years. They still work.", "scene", index
    )
    assert policy["needs_character"] is False
    # kể cả shot thoại / đám đông ở hook cũng không mặc định có người
    assert gen._character_policy(
        "The truss turns slowly.", "crowd", index
    )["needs_character"] is False


def test_first_three_shots_still_get_a_character_when_a_person_is_named():
    policy = gen._character_policy(
        "The engineer who built it is long retired.", "scene", 2
    )
    assert policy["needs_character"] is True


def test_deterministic_splitter_marks_the_hook_character_free():
    shots = gen.split_script_text_into_shots(
        "The station was designed to last fifteen years. It has now been flying "
        "for twenty-seven years, which means every module in orbit is running on "
        "borrowed time, and nobody expected the radiators to survive this long."
    )
    assert len(shots) >= 3
    for shot in shots[:3]:
        assert shot["needs_character"] is False
        assert shot["character_ids"] == []
        assert shot["character_reason"]
