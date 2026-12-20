"""P0-1 — Callout/overlay hardening (2026-12-20).

Hồi quy cho 3 lỗi ISS v9: card cắt chữ mép phải, card value rỗng, overlay quá
dày/chồng nhau. Strict mặc định cho prompt mới; lenient giữ hành vi cũ cho job
cũ render lại.
"""
from __future__ import annotations

import pytest
from PIL import Image, ImageDraw

from backend.app import service_overlays as ov


# --------------------------------------------------------------------------- #
# 1 — _fit_text không bao giờ rộng quá max_w
# --------------------------------------------------------------------------- #
def test_fit_text_never_exceeds_max_width_and_respects_floor():
    img = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    samples = [
        "first piece · last piece",  # 24 ký tự — ca ISS v9 shot 81
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "27,600 KM/H · ORBITAL VELOCITY",
        "",
    ]
    for text in samples:
        shown, font, w = ov._fit_text(draw, text, 45, 300, bold=True)
        assert w <= 300, f"{text!r} rộng {w}px > 300px"
        if text:
            assert shown
        size = getattr(font, "size", 45)
        # Sàn: không co quá 0.85× base (trừ khi base < 8px)
        assert size >= int(round(45 * 0.85)) - 1, f"font {size} dưới sàn"


def test_fit_text_truncates_with_ellipsis_when_floor_not_enough():
    img = Image.new("RGBA", (400, 200), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    shown, font, w = ov._fit_text(draw, "X" * 200, 60, 120, bold=True)
    assert w <= 120
    assert shown.endswith("…") and len(shown) < 200


# --------------------------------------------------------------------------- #
# 2 — pixel-ink: value 16 ký tự ở 1080p không có pixel nào ngoài hộp card
# --------------------------------------------------------------------------- #
def test_draw_card_ink_stays_inside_box_at_1080p():
    item = {
        "kind": "stat_card",
        "value": "1234567890ABCDEF",  # 16 ký tự — sát trần strict
        "unit": "TONNES",
        "label": "TOTAL MASS OF THE STATION CORE",  # 32 ký tự
        "accent": "#F59E0B",
        "position": "top_right",
        "start_sec": 0.5,
        "end_sec": 3.5,
        "gauge_pct": None,
    }
    canvas = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
    ov._draw_card(canvas, item, 1920, 1080)
    scale = max(0.65, 1080 / 720.0)
    box_w = int(310 * scale)
    box_h = int(124 * scale)
    x0, y0 = ov._safe_box_xy("top_right", box_w, box_h, 1920, 1080)
    x1, y1 = x0 + box_w, y0 + box_h
    alpha = canvas.split()[-1]
    bbox = alpha.getbbox()
    assert bbox is not None, "card không vẽ gì"
    assert bbox[0] >= x0 - 1 and bbox[1] >= y0 - 1, f"ink tràn trái/trên: {bbox} vs {(x0, y0, x1, y1)}"
    assert bbox[2] <= x1 + 1 and bbox[3] <= y1 + 1, f"ink tràn phải/dưới: {bbox} vs {(x0, y0, x1, y1)}"


# --------------------------------------------------------------------------- #
# 3 — value rỗng + có label: label thành value chính, hộp vẫn có ink
# --------------------------------------------------------------------------- #
def test_empty_value_with_label_draws_label_as_value():
    item = {
        "kind": "stat_card",
        "value": "",
        "unit": "",
        "label": "2032",
        "accent": "#F59E0B",
        "position": "top_right",
        "start_sec": 0.5,
        "end_sec": 3.5,
        "gauge_pct": None,
    }
    canvas = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    ov._draw_card(canvas, item, 1280, 720)
    assert canvas.split()[-1].getbbox() is not None


# --------------------------------------------------------------------------- #
# 4 — strict validation: bảng 8 mã lỗi + 1 hợp lệ
# --------------------------------------------------------------------------- #
def _card(**over):
    base = {
        "kind": "stat_card", "value": "420", "unit": "TONNES", "label": "TOTAL MASS",
        "start_sec": 0.5, "end_sec": 3.5,
    }
    base.update(over)
    return base


@pytest.mark.parametrize(
    "raw,code",
    [
        ({"items": [_card(), _card(start_sec=3.6, end_sec=6.0), _card(start_sec=6.2, end_sec=8.0)]},
         "too_many_callouts"),
        ({"items": [_card(value="")]}, "callout_value_missing"),
        ({"items": [_card(value="first piece · last piece")]}, "callout_value_too_long"),
        ({"items": [_card(value="ABCDEFGHIJKLMNOPQ")]}, "callout_value_too_long"),
        ({"items": [_card(label="L" * 33)]}, "callout_label_too_long"),
        ({"items": [_card(unit="TENCHARUNIT")]}, "callout_unit_too_long"),
        ({"items": [_card(start_sec=0.5, end_sec=1.2)]}, "callout_too_short"),
        ({"items": [_card(start_sec=0.5, end_sec=5.5)]}, "callout_too_long"),
        ({"items": [_card(start_sec=0.5, end_sec=3.5), _card(start_sec=3.0, end_sec=6.0)]},
         "callout_overlap"),
    ],
)
def test_strict_callout_error_codes(raw, code):
    with pytest.raises(ov.OverlayError) as e:
        ov.validate_callout_spec(raw, strict=True)
    assert e.value.code == code
    assert e.value.status_code == 422


def test_strict_valid_spec_passes_and_preserves_values():
    raw = {"items": [
        _card(value="first · last", label="PIECE ORDER", start_sec=0.5, end_sec=3.0),
        _card(value="27%", unit="STAKE", label="MICROSOFT", start_sec=3.2, end_sec=6.0),
    ]}
    out = ov.validate_callout_spec(raw, strict=True)
    assert [i["value"] for i in out["items"]] == ["first · last", "27%"]
    assert out["items"][0]["label"] == "PIECE ORDER"


# --------------------------------------------------------------------------- #
# 5 — lenient giữ hành vi cũ: 3 card chồng nhau vẫn OK, truncate như cũ
# --------------------------------------------------------------------------- #
def test_lenient_legacy_spec_still_accepted():
    legacy = {"items": [
        {"kind": "stat_card", "value": "A" * 60, "label": "B" * 90, "unit": "C" * 30,
         "start_sec": 0.5, "end_sec": 8.0},
        {"kind": "stat_card", "value": "2", "label": "L2", "start_sec": 0.5, "end_sec": 8.0},
        {"kind": "stat_card", "value": "3", "label": "L3", "start_sec": 0.5, "end_sec": 8.0},
    ]}
    out = ov.validate_callout_spec(legacy)
    assert len(out["items"]) == 3
    assert len(out["items"][0]["value"]) == 40
    assert len(out["items"][0]["label"]) == 64
    assert len(out["items"][0]["unit"]) == 20


def test_render_overlay_assets_uses_lenient_for_legacy_and_stays_in_box(tmp_path):
    spec = {"items": [_card(value="1234567890ABCDEF", start_sec=0.5, end_sec=3.5)]}
    out = ov.render_overlay_assets(spec, 1920, 1080, tmp_path, 5.0)
    assert len(out) == 1 and out[0]["path"].exists()
    img = Image.open(out[0]["path"])
    bbox = img.split()[-1].getbbox()
    scale = 1080 / 720.0
    x0, y0 = ov._safe_box_xy("top_right", int(310 * scale), int(124 * scale), 1920, 1080)
    assert bbox[0] >= x0 - 1 and bbox[2] <= x0 + int(310 * scale) + 1
