"""Tests for Component 1: Show Bible & Dual-Style Job Lock."""
from __future__ import annotations

import pytest

from backend.app import service_script_duel as duel
from backend.app import service_show_bible as sb
from backend.app.store import SQLiteStore


@pytest.fixture()
def store(tmp_path):
    return SQLiteStore(tmp_path / "show_bible.db")


def _seed_item(store, item_id="itm_bible", total_shots=25):
    store.execute(
        "INSERT INTO items (id,title,type,status,total_shots) VALUES (?,'Test','long_video','draft',?)",
        (item_id, total_shots),
    )


def _sample_chapters(n=4):
    return [
        {
            "chapter_id": f"ch_{i}",
            "title": f"Chapter {i}",
            "shot_from": (i - 1) * 5 + 1,
            "shot_to": i * 5,
            "palette": f"cool slate & amber #{i}",
            "lighting_mood": "dramatic rim light",
        }
        for i in range(1, n + 1)
    ]


def test_upsert_lock_and_excerpt_per_shot(store):
    _seed_item(store, total_shots=20)
    bible = sb.upsert(store, "itm_bible", {
        "style_profile": "stick_man",  # alias -> stick_hero
        "era_anchor": "1979 rural Western Australia",
        "chapters": _sample_chapters(4),
        "cast_archetypes": [{"role": "protagonist", "visual_rule": "peach round head, glasses"}],
        "shot_overrides": {"12": {"era_anchor": "1979 Esperance wheatbelt dust road"}},
    }, actor="owner")
    assert bible["style_profile"] == "stick_hero"
    assert bible["locked"] is False

    locked = sb.lock(store, "itm_bible", actor="owner")
    assert locked["locked"] is True

    # Locked Bible rejects mutation without force=True
    with pytest.raises(sb.ShowBibleError) as err:
        sb.upsert(store, "itm_bible", {"style_profile": "3d_exploded"}, actor="owner")
    assert err.value.code == "show_bible_locked"

    ex12 = sb.excerpt_for_shot(store, "itm_bible", 12)
    assert ex12["style_profile"] == "stick_hero"
    assert ex12["era_anchor"] == "1979 Esperance wheatbelt dust road"
    assert ex12["chapter"]["chapter_id"] == "ch_3"


def test_lock_requires_4_chapters_for_long_jobs_and_valid_profile(store):
    _seed_item(store, total_shots=25)
    with pytest.raises(sb.ShowBibleError) as e1:
        sb.upsert(store, "itm_bible", {"style_profile": "pixel_art_8bit"})
    assert e1.value.code == "invalid_style_profile"

    sb.upsert(store, "itm_bible", {
        "style_profile": "3d_exploded",
        "era_anchor": "2024 orbital laboratory",
        "chapters": _sample_chapters(2),
        "cast_archetypes": ["matte 3D astronauts"],
    })
    with pytest.raises(sb.ShowBibleError) as e2:
        sb.lock(store, "itm_bible")
    assert e2.value.code == "show_bible_chapters_too_few"


def test_script_duel_accepts_dual_style_profiles():
    shots = [
        {
            "index": i,
            "narration": f"Engineers inspected forty valves in section {i} before ignition.",
            "visual_prompt": f"3D cutaway view of valve bank {i} opening smoothly.",
        }
        for i in range(1, 5)
    ]
    for slv in ("v3", "3d_exploded", "stick_hero", "stick_man"):
        res = duel.validate({"target_duration_sec": 60, "language": "en", "style_lock_version": slv}, shots)
        assert not [e for e in res["errors"] if e["code"] == "bad_style_lock"]

    bad = duel.validate({"target_duration_sec": 60, "language": "en", "style_lock_version": "bad_style"}, shots)
    assert any(e["code"] == "bad_style_lock" for e in bad["errors"])
