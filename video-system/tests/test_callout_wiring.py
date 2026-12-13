"""Overlay phải bám lời đọc THẬT, không phải phỏng đoán theo tỉ lệ shot.

Đây là test chống đúng kiểu hỏng khó thấy nhất của repo: code chạy, output
không đổi. `word_timings` được TTS trả về, được lưu vào DB — nhưng nếu
`callout_spec_json` vẫn là bản dựng lúc viết script (chưa có audio) thì bản
render vẫn dùng cửa sổ 20%-85% và toàn bộ WordBoundary thành vô nghĩa.

Số liệu dưới đây lấy từ một shot thật: 7,5 s, số "27 YEARS" hiện ở giây 1,5
theo luật cũ, trong khi người dẫn đọc "twenty-seven" ở giây 5,0.
"""
import json

from backend.app.service_todos import _callout_payload

# "twenty-seven" bị đọc thành HAI boundary; anchor_word của writer là dạng đọc
# ("twenty-seven"), không phải dạng hiển thị ("27 YEARS") — chỉ dạng đọc mới
# khớp được với WordBoundary.
_TIMINGS = [
    {"w": "It", "s": 0.10, "e": 0.20},
    {"w": "has", "s": 0.22, "e": 0.32},
    {"w": "been", "s": 0.34, "e": 0.50},
    {"w": "flying", "s": 0.52, "e": 0.90},
    {"w": "for", "s": 0.92, "e": 1.05},
    {"w": "twenty", "s": 5.00, "e": 5.30},
    {"w": "seven", "s": 5.32, "e": 5.60},
    {"w": "years", "s": 5.62, "e": 6.00},
]


def _shot(**over):
    base = {
        "index": 1,
        "shot_type": "diagram",
        "narration": "It has been flying for twenty-seven years.",
        "on_screen_text": "27 YEARS",
        "on_screen_type": "big_number",
        "audio_start_sec": 0.0,
        "audio_end_sec": 7.5,
        "key_numbers": [{"value": "27", "unit": "YEARS", "anchor_word": "twenty-seven"}],
        # Bản dựng lúc viết script: chưa có TTS nên cửa sổ là 20% / 85%.
        "callout_spec": {
            "items": [
                {"kind": "stat_card", "value": "27", "label": "YEARS",
                 "start_sec": 1.5, "end_sec": 6.375}
            ]
        },
    }
    base.update(over)
    return base


def test_spec_is_rebuilt_from_word_timings():
    """Có timings ⇒ cửa sổ dời về đúng lúc đọc, không giữ 20%/85%."""
    spec_json, _ = _callout_payload(_shot(word_timings=_TIMINGS))
    item = json.loads(spec_json)["items"][0]
    # 5,00 - pad_in 0,12 và 5,60 + pad_out 0,35
    assert item["start_sec"] == 4.88
    assert item["end_sec"] == 5.95
    # Bản cũ hiện ở 1,5 s: lệch 3,4 s so với lời đọc.
    assert item["start_sec"] > 4.0


def test_word_timings_are_persisted_as_json():
    _, wt_json = _callout_payload(_shot(word_timings=_TIMINGS))
    rows = json.loads(wt_json)
    assert len(rows) == len(_TIMINGS)
    assert rows[5]["w"] == "twenty"
    assert rows[6]["w"] == "seven"


def test_without_timings_the_old_spec_is_kept_verbatim():
    """Job cũ / TTS offline: không được đổi hành vi render."""
    spec_json, wt_json = _callout_payload(_shot())
    assert wt_json is None
    item = json.loads(spec_json)["items"][0]
    assert item["start_sec"] == 1.5
    assert item["end_sec"] == 6.375


def test_anchor_that_is_not_spoken_falls_back_to_the_guess():
    """Anchor không có trong lời đọc ⇒ thà về 20%/85% còn hơn hiện sai chỗ."""
    shot = _shot(
        on_screen_text="A DIFFERENT LABEL",
        key_numbers=[{"value": "99", "unit": "X", "anchor_word": "ninety-nine"}],
        word_timings=_TIMINGS,
    )
    spec_json, _ = _callout_payload(shot)
    item = json.loads(spec_json)["items"][0]
    assert item["start_sec"] == 1.5
    assert item["end_sec"] == 6.375
