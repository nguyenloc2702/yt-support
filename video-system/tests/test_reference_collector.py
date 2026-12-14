"""Tests for the real-photo reference collector.

No network access: ``search_source`` and ``_fetch_bytes`` are monkeypatched with
in-memory fixtures.  There is deliberately no synthetic fallback to test.
"""
from __future__ import annotations

import io
import random
from pathlib import Path

import pytest
from PIL import Image

import backend.app.pipeline_en.reference_image_collector as ref_mod
from backend.app.pipeline_en.reference_image_collector import (
    REFS_PER_GROUP,
    SHOTS_PER_GROUP,
    build_groups,
    collect_references_for_shots,
)


# --------------------------------------------------------------------------- #
# Fixtures / helpers
# --------------------------------------------------------------------------- #
def _image_bytes(width: int, height: int, seed: int = 0) -> bytes:
    """Deterministic pseudo-random PNG bytes (unique per seed)."""
    rng = random.Random(seed)
    raw = rng.randbytes(width * height * 3)
    img = Image.frombytes("RGB", (width, height), raw)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _candidate(url: str, *, license: str | None = "CC0", author: str = "Test Author",
               license_url: str = "https://creativecommons.org/publicdomain/zero/1.0/",
               engine: str = "nasa", title: str = "Test Photo") -> dict:
    return {
        "source_url": url,
        "thumb_url": url,
        "license": license,
        "license_url": license_url,
        "author": author,
        "source_engine": engine,
        "title": title,
    }


def _shots(count: int, shot_type: str = "scene", narration: str = "BYD battery factory") -> list[dict]:
    return [
        {"index": i + 1, "shot_type": shot_type, "narration": f"{narration} {i + 1}", "visual_prompt": "photo"}
        for i in range(count)
    ]


def _patch_sources(monkeypatch, candidates_by_query, *, bytes_by_url=None):
    """Patch search_source + _fetch_bytes.

    ``candidates_by_query`` maps query -> list of candidates.  ``bytes_by_url``
    maps url -> raw image bytes.
    """
    bytes_by_url = bytes_by_url or {}
    calls: list[tuple[str, str]] = []

    def fake_search(engine, query, *, limit=6, timeout=12.0):
        calls.append((engine, query))
        return list(candidates_by_query.get(query, []))

    def fake_fetch(url, timeout=12.0):
        return bytes_by_url[url]

    monkeypatch.setattr(ref_mod, "search_source", fake_search)
    monkeypatch.setattr(ref_mod, "_fetch_bytes", fake_fetch)
    return calls


# --------------------------------------------------------------------------- #
# 1. Grouping
# --------------------------------------------------------------------------- #
def test_build_groups_batches_twelve_shots_into_three():
    groups = build_groups(_shots(12))
    assert len(groups) == 3
    assert [len(g["shot_indexes"]) for g in groups] == [5, 5, 2]
    assert all(len(g["shot_indexes"]) <= SHOTS_PER_GROUP for g in groups)
    assert [idx for g in groups for idx in g["shot_indexes"]] == list(range(1, 13))


def test_build_groups_never_crosses_shot_type_change():
    shots = [
        {"index": 1, "shot_type": "scene", "narration": "factory"},
        {"index": 2, "shot_type": "scene", "narration": "factory"},
        {"index": 3, "shot_type": "diagram", "narration": "battery cell"},
        {"index": 4, "shot_type": "diagram", "narration": "battery cell"},
        {"index": 5, "shot_type": "scene", "narration": "factory"},
    ]
    groups = build_groups(shots)
    by_index = {s["index"]: s["shot_type"] for s in shots}
    for group in groups:
        types = {by_index[i] for i in group["shot_indexes"]}
        assert len(types) == 1, group
    assert [g["shot_indexes"] for g in groups] == [[1, 2], [3, 4], [5]]


# --------------------------------------------------------------------------- #
# 2. Coverage
# --------------------------------------------------------------------------- #
def test_group_refs_are_attached_to_every_shot_index(tmp_path: Path, monkeypatch):
    shots = _shots(12)
    blobs: dict[str, bytes] = {}
    # Ba shot/group → ba group. Kết quả tìm kiếm THẬT trả về cùng một danh sách
    # cho cùng một câu hỏi, nên pool ở đây cố định; bộ thu chia pool cho các
    # group (1 ảnh/group với pool 3) chứ không cho group đầu ăn hết.
    pool = []
    for n in range(3):
        url = f"mem://g{n}.png"
        blobs[url] = _image_bytes(1280, 720, seed=n + 1)
        pool.append(_candidate(url))

    def fake_search(engine, query, *, limit=6, timeout=12.0):
        return list(pool)

    monkeypatch.setattr(ref_mod, "search_source", fake_search)
    monkeypatch.setattr(ref_mod, "_fetch_bytes", lambda url, timeout=12.0: blobs[url])
    result = collect_references_for_shots(shots, tmp_path / "refs", engines=["nasa"])

    assert len(result["refs"]) == 3
    covered = [idx for ref in result["refs"] for idx in ref["covered_shot_indexes"]]
    assert sorted(covered) == list(range(1, 13))
    for ref in result["refs"]:
        assert ref["shot_index"] in ref["covered_shot_indexes"]
        assert len(ref["covered_shot_indexes"]) <= SHOTS_PER_GROUP


# --------------------------------------------------------------------------- #
# 3. Missing licence
# --------------------------------------------------------------------------- #
def test_image_without_license_is_rejected(tmp_path: Path, monkeypatch):
    shots = _shots(3)
    query = build_groups(shots)[0]["query"]
    url = "mem://nolicense.png"
    _patch_sources(
        monkeypatch,
        {query: [_candidate(url, license=None)]},
        bytes_by_url={url: _image_bytes(1280, 720, seed=3)},
    )
    out_dir = tmp_path / "refs"
    result = collect_references_for_shots(shots, out_dir, engines=["nasa"])

    assert result["refs"] == []
    assert result["stats"]["rejected_license"] == 1
    assert result["stats"]["found"] == 0
    assert not out_dir.exists()


# --------------------------------------------------------------------------- #
# 4. Too small
# --------------------------------------------------------------------------- #
def test_image_narrower_than_minimum_is_rejected(tmp_path: Path, monkeypatch):
    shots = _shots(3)
    query = build_groups(shots)[0]["query"]
    url = "mem://small.png"
    _patch_sources(
        monkeypatch,
        {query: [_candidate(url)]},
        bytes_by_url={url: _image_bytes(800, 600, seed=4)},
    )
    out_dir = tmp_path / "refs"
    result = collect_references_for_shots(shots, out_dir, engines=["nasa"])

    assert result["refs"] == []
    assert result["stats"]["rejected_size"] == 1
    assert not out_dir.exists()


# --------------------------------------------------------------------------- #
# 5. Duplicate by phash
# --------------------------------------------------------------------------- #
def test_near_identical_image_is_rejected_as_duplicate(tmp_path: Path, monkeypatch):
    shots = _shots(3)
    query = build_groups(shots)[0]["query"]
    same = _image_bytes(1280, 720, seed=42)
    _patch_sources(
        monkeypatch,
        {query: [_candidate("mem://a.png"), _candidate("mem://b.png")]},
        bytes_by_url={"mem://a.png": same, "mem://b.png": same},
    )
    out_dir = tmp_path / "refs"
    result = collect_references_for_shots(shots, out_dir, engines=["nasa"])

    assert len(result["refs"]) == 1
    assert result["stats"]["rejected_dup"] == 1
    assert len(list(out_dir.iterdir())) == 1


# --------------------------------------------------------------------------- #
# 6. No synthetic fallback
# --------------------------------------------------------------------------- #
def test_no_synthetic_fallback_when_every_source_is_empty(tmp_path: Path, monkeypatch):
    shots = _shots(4)
    _patch_sources(monkeypatch, {}, bytes_by_url={})
    out_dir = tmp_path / "refs"
    result = collect_references_for_shots(shots, out_dir, engines=["nasa"])

    assert result["refs"] == []
    assert len(result["misses"]) == 1
    assert result["misses"][0]["shot_indexes"] == [1, 2, 3, 4]
    assert not out_dir.exists() or not any(out_dir.iterdir())


# --------------------------------------------------------------------------- #
# 7. Smithsonian skipped without key
# --------------------------------------------------------------------------- #
def test_smithsonian_skipped_without_api_key(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("SMITHSONIAN_API_KEY", raising=False)
    shots = _shots(3)
    calls = _patch_sources(monkeypatch, {}, bytes_by_url={})

    collect_references_for_shots(shots, tmp_path / "refs")  # engines=None -> defaults

    called_engines = {engine for engine, _ in calls}
    assert "smithsonian" not in called_engines
    assert called_engines == {"nasa", "wikimedia_commons", "openverse"}


# --------------------------------------------------------------------------- #
# 8. Circuit breaker
# --------------------------------------------------------------------------- #
def test_circuit_breaker_trips_after_five_failures(tmp_path: Path, monkeypatch):
    shots = _shots(30)  # 6 groups of 5
    assert len(build_groups(shots)) == 6
    calls = {"count": 0}

    def always_raises(engine, query, *, limit=6, timeout=12.0):
        calls["count"] += 1
        raise RuntimeError("source down")

    monkeypatch.setattr(ref_mod, "search_source", always_raises)
    monkeypatch.setattr(ref_mod, "_fetch_bytes", lambda url, timeout=12.0: b"")

    result = collect_references_for_shots(shots, tmp_path / "refs", engines=["nasa"])

    assert calls["count"] == 5
    assert result["refs"] == []


# --------------------------------------------------------------------------- #
# 9. Deadline
# --------------------------------------------------------------------------- #
def test_deadline_returns_partial_instead_of_raising(tmp_path: Path, monkeypatch):
    shots = _shots(12)
    _patch_sources(monkeypatch, {}, bytes_by_url={})
    result = collect_references_for_shots(
        shots, tmp_path / "refs", deadline_sec=0, engines=["nasa"]
    )
    assert isinstance(result, dict)
    assert result["refs"] == []
    assert result["stats"]["groups"] == 3


# --------------------------------------------------------------------------- #
# 10. Provenance
# --------------------------------------------------------------------------- #
def test_every_ref_has_complete_provenance(tmp_path: Path, monkeypatch):
    shots = _shots(3)
    query = build_groups(shots)[0]["query"]
    url = "mem://prov.png"
    _patch_sources(
        monkeypatch,
        {query: [_candidate(url, license="CC BY-SA 4.0")]},
        bytes_by_url={url: _image_bytes(1280, 720, seed=10)},
    )
    result = collect_references_for_shots(shots, tmp_path / "refs", engines=["nasa"])

    assert len(result["refs"]) == 1
    ref = result["refs"][0]
    for field in (
        "source_url",
        "source_engine",
        "source_title",
        "license",
        "license_url",
        "author",
        "phash",
        "query",
        "file_path",
    ):
        assert ref[field], f"missing {field}"
    assert ref["retrieved_at"] > 0
    assert len(ref["phash"]) == 16
    assert Path(ref["file_path"]).exists()


# --------------------------------------------------------------------------- #
# 9. Query phải bám subject thật, không bám style lock
# --------------------------------------------------------------------------- #
def test_query_ignores_style_lock_words():
    shots = [{
        "index": 1,
        "shot_type": "scene",
        "narration": "A Dragon capsule approaches the International Space Station.",
        "visual_prompt": (
            "Stylized 3D animated film still, soft rounded forms, cinematic 16:9, "
            "NOT photorealistic, no text, no letters, no numbers. A Dragon capsule "
            "approaches the International Space Station."
        ),
    }]
    query = build_groups(shots)[0]["query"]
    assert "Dragon" in query
    assert "International" in query
    assert "Stylized" not in query
    assert "Cinematic" not in query


def test_explicit_reference_query_wins():
    shots = [{
        "index": 1,
        "shot_type": "scene",
        "reference_query": "SpaceX Crew Dragon capsule NASA photo",
        "narration": "A ship goes up empty.",
        "visual_prompt": "Stylized 3D, no text.",
    }]
    assert build_groups(shots)[0]["query"] == "SpaceX Crew Dragon capsule NASA photo"


def test_query_prefers_narration_over_prompt():
    shots = [{
        "index": 1,
        "shot_type": "scene",
        "narration": "The town of Esperance fined NASA four hundred dollars.",
        "visual_prompt": "Stylized 3D animated film still, cinematic, no text. A dusty street.",
    }]
    query = build_groups(shots)[0]["query"]
    assert "Esperance" in query
    assert "NASA" in query


# --------------------------------------------------------------------------- #
# 9. Query phải bám subject thật, không bám style lock
# --------------------------------------------------------------------------- #
def test_query_ignores_style_lock_words():
    shots = [{
        "index": 1,
        "shot_type": "scene",
        "narration": "A Dragon capsule approaches the International Space Station.",
        "visual_prompt": (
            "Stylized 3D animated film still, soft rounded forms, cinematic 16:9, "
            "NOT photorealistic, no text, no letters, no numbers. A Dragon capsule "
            "approaches the International Space Station."
        ),
    }]
    query = build_groups(shots)[0]["query"]
    assert "Dragon" in query
    assert "International" in query
    assert "Stylized" not in query
    assert "Cinematic" not in query


def test_explicit_reference_query_wins():
    shots = [{
        "index": 1,
        "shot_type": "scene",
        "reference_query": "SpaceX Crew Dragon capsule NASA photo",
        "narration": "A ship goes up empty.",
        "visual_prompt": "Stylized 3D, no text.",
    }]
    assert build_groups(shots)[0]["query"] == "SpaceX Crew Dragon capsule NASA photo"


def test_query_prefers_narration_over_prompt():
    shots = [{
        "index": 1,
        "shot_type": "scene",
        "narration": "The town of Esperance fined NASA four hundred dollars.",
        "visual_prompt": "Stylized 3D animated film still, cinematic, no text. A dusty street.",
    }]
    query = build_groups(shots)[0]["query"]
    assert "Esperance" in query
    assert "NASA" in query
