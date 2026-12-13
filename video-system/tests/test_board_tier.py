"""C-7 (phạm vi thu hẹp): tier rủi ro là READ-ONLY và chỉ dùng để xếp thứ tự chấm.

Luật phải khoá ở đây:
- tier suy ra từ dữ liệu đã có, không có endpoint sửa;
- tier KHÔNG hạ số phiếu (xanh vẫn cần 2 pass) — test này không chạm luật đó,
  nhưng cũng không được tạo đường nào để tier làm đổi `_board_status`;
- thứ tự: 1 phiếu trước 0 phiếu -> priority tay -> tier A/B/C -> index.
"""
from __future__ import annotations


def _shot(**kw):
    base = {
        "index_num": 1,
        "visual_prompt": "",
        "priority": 0,
        "audio_start_sec": 0.0,
        "audio_end_sec": 8.0,
    }
    base.update(kw)
    return base


def test_camera_move_falls_back_to_spec_rotation():
    from backend.app.service_board import camera_move_for

    # spec §6.1 rotation, STATIC removed: index mod 4 ->
    # 0 push-in, 1 drift-left, 2 drift-right, 3 pull-out
    assert camera_move_for(_shot(index_num=2)) == "drift-right"
    assert camera_move_for(_shot(index_num=7)) == "pull-out"
    assert camera_move_for(_shot(index_num=1)) == "drift-left"
    assert camera_move_for(_shot(index_num=4)) == "push-in"
    assert camera_move_for(_shot(index_num=5)) == "drift-left"


def test_camera_move_reads_prompt_before_rotation():
    from backend.app.service_board import camera_move_for

    # index 2 sẽ là drift-right theo rotation, nhưng prompt nói push-in -> prompt thắng
    assert camera_move_for(
        _shot(index_num=2, visual_prompt="slow push-in on a docking port")
    ) == "push-in"
    assert camera_move_for(
        _shot(index_num=1, visual_prompt="static wide shot of the truss")
    ) == "STATIC"


def test_camera_motion_alone_does_not_make_a_shot_tier_a():
    """Máy quay động là mặc định bắt buộc ⇒ nó không còn phân biệt được shot.

    Trước đây "động ⇒ A". Từ khi `motion_prompt` được sinh ở khâu viết script,
    mọi shot đều động, nên luật đó biến 128/128 shot thành A và thứ tự chấm
    quay về thứ tự index. Tier phải theo NỘI DUNG: mặt người / kính / chữ / số.
    """
    from backend.app.service_board import derive_tier

    # Động nhưng rỗng nội dung rủi ro -> không phải A.
    assert derive_tier(
        _shot(index_num=1, visual_prompt="slow pull-out, empty corridor")
    ) == "B"
    # Cùng chuyển động đó, thêm nội dung rủi ro -> A.
    assert derive_tier(
        _shot(index_num=1, visual_prompt="slow pull-out, empty corridor, a cosmonaut")
    ) == "A"


def test_tier_a_when_static_but_has_person_glass_text_or_number():
    from backend.app.service_board import derive_tier

    assert derive_tier(
        _shot(index_num=2, visual_prompt="static shot, a cosmonaut floating")
    ) == "A"
    assert derive_tier(
        _shot(index_num=2, visual_prompt="static shot, reflection in the visor")
    ) == "A"
    assert derive_tier(
        _shot(index_num=2, visual_prompt="static shot, a label on the hatch")
    ) == "A"
    assert derive_tier(
        _shot(index_num=2, visual_prompt="static shot, gauge reads 59")
    ) == "A"


def test_tier_b_when_static_mechanical_detail():
    from backend.app.service_board import derive_tier

    assert derive_tier(
        _shot(index_num=2, visual_prompt="static shot of a radiator panel")
    ) == "B"


def test_tier_c_when_static_simple_object_under_3s():
    from backend.app.service_board import derive_tier

    assert derive_tier(
        _shot(
            index_num=2,
            visual_prompt="static shot of a lone cup",
            audio_start_sec=10.0,
            audio_end_sec=11.5,
        )
    ) == "C"
    # cùng prompt nhưng >= 3s -> B, không phải C
    assert derive_tier(
        _shot(
            index_num=2,
            visual_prompt="static shot of a lone cup",
            audio_start_sec=10.0,
            audio_end_sec=14.0,
        )
    ) == "B"


def test_tier_defaults_to_b_when_camera_move_unknown():
    from backend.app.service_board import derive_tier

    # không prompt, không index -> không suy được gì -> B, tuyệt đối không đoán A
    assert derive_tier({"visual_prompt": None, "index_num": None}) == "B"


# -- hồi quy: tier KHÔNG được phụ thuộc vào các khối dùng chung ---------------
#
# Su co đo trên job ISS thật: 385/385 shot rơi vào tier A. Nguyên nhân không
# phải shot nào cũng rủi ro, mà là `derive_tier` đọc cả prompt — trong đó có
# style block ("16:9"), luật bố cục ("20%") và khối negative ("fingers", "text",
# "human anatomy"). Ba khối đó giống nhau ở MỌI shot, nên phép kiểm
# person/glass/text/digit luôn khớp và thứ tự chấm chỉ còn là thứ tự index.


def _shared_prompt(body: str) -> str:
    """Prompt đúng hình dạng prompt thật: khối dùng chung + phần thân shot."""
    from backend.app.service_contract import (
        COMPOSITION_LAW,
        NEGATIVE,
        TEXT_LAW,
        style_block,
    )

    return f"{style_block()} {COMPOSITION_LAW} {body} {TEXT_LAW}\n{NEGATIVE}"


def test_same_style_block_different_bodies_get_different_tiers():
    from backend.app.service_board import derive_tier

    person = _shared_prompt("Static shot of a cosmonaut floating in the hatch.")
    radiator = _shared_prompt("Static shot of a radiator panel over the cloud deck.")
    cup = _shared_prompt("Static shot of a lone cup on the sill.")

    a = derive_tier(_shot(index_num=2, visual_prompt=person))
    b = derive_tier(_shot(index_num=2, visual_prompt=radiator))
    c = derive_tier(
        _shot(index_num=2, visual_prompt=cup, audio_start_sec=10.0, audio_end_sec=11.5)
    )

    assert a == "A", "shot có người phải là A"
    assert b == "B", "shot máy móc, không người/chữ/số phải là B"
    assert c == "C", "shot vật thể đơn < 3s phải là C"
    assert len({a, b, c}) == 3

    # cả ba prompt đều mang cùng một style block — nếu tier đọc nó thì đã
    # không thể khác nhau
    assert "16:9" in person and "16:9" in radiator and "16:9" in cup
    assert "20%" in radiator


def test_boilerplate_digits_do_not_promote_a_shot_to_tier_a():
    """'16:9' trong style block và '20%' trong luật bố cục không phải nội dung."""
    from backend.app.service_board import derive_tier

    prompt = _shared_prompt("Static shot of a lone cup on the sill.")
    assert derive_tier(
        _shot(index_num=2, visual_prompt=prompt, audio_start_sec=0.0, audio_end_sec=1.5)
    ) == "C"


def test_negative_block_words_do_not_promote_a_shot_to_tier_a():
    """Khối negative nhắc 'fingers', 'text', 'human anatomy' — không phải shot."""
    from backend.app.service_board import derive_tier

    prompt = _shared_prompt("Static shot of a radiator panel.")
    assert "fingers" in prompt.lower() and "text" in prompt.lower()
    assert derive_tier(_shot(index_num=2, visual_prompt=prompt)) == "B"


def test_shot_body_strips_the_shared_blocks():
    from backend.app.service_contract import shot_body

    body = shot_body(_shared_prompt("Static shot of a radiator panel."))
    assert body == "Static shot of a radiator panel."
    # lệnh cũ không có các khối này vẫn đọc được
    assert shot_body("slow push-in on a docking port") == "slow push-in on a docking port"


def test_a_prompt_that_forbids_people_is_not_tier_a_for_saying_so():
    """Prompt đúng phải nói "no person in frame" — câu đó không phải rủi ro."""
    from backend.app.pipeline_en import script_generator_en as gen
    from backend.app.service_board import derive_tier

    shot = {
        "shot_type": "scene",
        "beat_type": "story",
        "needs_character": False,
        "narration": "The radiators were built for fifteen years.",
        "visual_brief": "a grey radiator panel over the cloud deck",
        "shot_card": {"camera": "static"},
    }
    prompt = gen.build_visual_prompt(shot, 4, 20)
    assert "NO person" in prompt and "NO hands" in prompt
    # static + không người/chữ/số thật + chi tiết máy móc -> B, không phải A
    assert derive_tier(_shot(index_num=4, visual_prompt=prompt)) == "B"


def test_review_order_puts_one_pass_first_then_tier():
    from backend.app.service_board import review_sort_key

    close_c = _shot(index_num=2, visual_prompt="static shot of a lone cup",
                    audio_start_sec=0.0, audio_end_sec=1.0)
    open_a = _shot(index_num=1, visual_prompt="slow push-in on a face")
    assert review_sort_key(close_c)[1] == 2  # tier C
    assert review_sort_key(open_a)[1] == 0  # tier A
    # khoá chỉ so trong cùng nhóm; nhóm 1 phiếu được nối trước ở _review_bucket


def test_review_order_priority_beats_tier():
    from backend.app.service_board import review_sort_key

    tier_a = _shot(index_num=1, visual_prompt="slow push-in on a face")
    tier_c = _shot(index_num=2, visual_prompt="static shot of a lone cup",
                   audio_start_sec=0.0, audio_end_sec=1.0, priority=50)
    assert review_sort_key(tier_c) < review_sort_key(tier_a)


def test_review_order_tier_beats_index_within_same_priority():
    from backend.app.service_board import review_sort_key

    tier_c = _shot(index_num=2, visual_prompt="static shot of a lone cup",
                   audio_start_sec=0.0, audio_end_sec=1.0)
    tier_a = _shot(index_num=3, visual_prompt="slow push-in on a face")
    assert review_sort_key(tier_a) < review_sort_key(tier_c)


# -- qua API: tier phải có trong payload shot và trong board summary ----------


def test_tier_exposed_in_shot_payload_and_summary(
    client, make_item_fn, import_payload_factory, wav_file
):
    import os

    from backend.app.main import auth

    extra = {"boss": "manager", "muse-1": "ingest"}
    saved_env = os.environ.get("VIDEO_API_KEYS")
    saved_keys = dict(auth.keys or {})
    os.environ["VIDEO_API_KEYS"] = "test-admin:admin,test-ingest:ingest,test-read:read," + (
        ",".join(f"{k}:{v}" for k, v in extra.items())
    )
    auth.keys = dict(saved_keys, **extra)
    hdr = {k: {"Authorization": f"Bearer {k}"} for k in extra}
    try:
        item_id = make_item_fn("tier")
        payload = import_payload_factory(count=3, duration=24.0, seg=8.0)
        payload["audio"]["file_path"] = str(wav_file(24.0))
        r = client.post(
            f"/api/v1/items/{item_id}/shots/import", headers=hdr["muse-1"], json=payload
        )
        assert r.status_code == 201, r.text

        d = client.get(f"/api/v1/todos/{item_id}/shots/1", headers=hdr["muse-1"])
        assert d.status_code == 200, d.text
        body = d.json()
        assert body["tier"] in {"A", "B", "C"}
        assert body["camera_move"]

        # board summary là việc của manager (thấy được toàn cảnh job)
        s = client.get(f"/api/v1/todos/{item_id}/board/summary", headers=hdr["boss"])
        assert s.status_code == 200, s.text
        summary = s.json()
        assert set(summary["by_tier"]) == {"A", "B", "C"}
        assert sum(summary["by_tier"].values()) == summary["total_shots"]
    finally:
        if saved_env is None:
            os.environ.pop("VIDEO_API_KEYS", None)
        else:
            os.environ["VIDEO_API_KEYS"] = saved_env
        auth.keys = saved_keys
