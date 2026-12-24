"""Launch the full 82-shot ISS v9 Pipeline v2 job on VPS (100% Pure-Muse).

Combines Pilot 1's proven 5-shot hook (`itm_19f110182664`, shots 1-5) with the
remaining 77 shots from ISS v7 (`itm_2cae6528d496`, shots 6-82) into a new
Pipeline v2 `script_en` item:
  - Synthesizes broadcast-mastered 48kHz stereo / -14 LUFS English audio +
    chapter mood BGM + SFX pack + SRT/ASS subtitles + WordBoundary timings.
  - Registers all 37 NASA Wikimedia public-domain reference images from v7.
  - Sets & locks the 4-chapter Show Bible (`3d_exploded`), 3 approved Cast
    character sheets (`commander`, `flight_engineer`, `cosmonaut`), and 3 Hero
    Assets (`ISS_Station`, `Zvezda_Russian_Module`, `Soyuz_Lifeboat_Capsule`).
  - Seeds Pilot 1's approved visual/motion prompts + `physics_spec` +
    `callout_spec_json` on shots 1-5, and sets shots 6-82 to `needs_draft`
    so Muses author fresh Phase-1 prompts with Hero Assets & prev keyframe.
  - Evaluates production standards and enables the job in `production_queue`.

Usage (on VPS):
    /opt/video-system/.venv/bin/python /opt/video-system/tools/launch_iss_v9_full.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app import (  # noqa: E402
    service_cast as cast,
    service_hero_assets as hero_assets,
    service_overlays as overlays,
    service_production_queue as prod_queue,
    service_prompt_authoring as prompt_authoring,
    service_script_rubric as rubric,
    service_show_bible as show_bible,
    service_standard as std,
)
from backend.app.config import data_dir, db_path  # noqa: E402
from backend.app.pipeline_en.audio_generator_en import synthesize_en_todo_package  # noqa: E402
from backend.app.service_import import sha256_file  # noqa: E402
from backend.app.store import SQLiteStore, new_id, now  # noqa: E402

JOB_TITLE = "ISS v9 — The Station With a Death Date (Full · Pipeline v2)"
PILOT1_ID = "itm_19f110182664"
V7_ID = "itm_2cae6528d496"

CHAPTERS = [
    {
        "chapter_id": "ch1",
        "title": "Orbital Fracture — The Lifeboat Order",
        "shot_from": 1,
        "shot_to": 18,
        "palette": "cold cobalt & steel graphite with crisp white hull highlights and crimson warning beacon",
        "lighting_mood": "stark orbital rim light with deep shadowed module interior and selective amber/crimson alarm glow",
    },
    {
        "chapter_id": "ch2",
        "title": "25 Years in Orbit — Building the Impossible House",
        "shot_from": 19,
        "shot_to": 42,
        "palette": "neutral brushed titanium, matte NASA slate blue, warm incandescent lab key light, clean cobalt accents",
        "lighting_mood": "clear studio archival key light, crisp daylight orbital bounce off Earth limb",
    },
    {
        "chapter_id": "ch3",
        "title": "The Deorbit Physics — Fatigue & The Decision",
        "shot_from": 43,
        "shot_to": 66,
        "palette": "cooled desaturated slate grey, hairline brass & amber stress indicators, clinical blueprint cyan",
        "lighting_mood": "high-contrast technical inspection lighting with diagnostic highlights",
    },
    {
        "chapter_id": "ch4",
        "title": "Point Nemo Descent — The Final Burn",
        "shot_from": 67,
        "shot_to": 82,
        "palette": "deep oceanic navy fading into glowing reentry amber-orange and crimson plasma streaks",
        "lighting_mood": "dramatic sunset horizon backlight shifting to fiery atmospheric ionization glow",
    },
]

HERO_ASSETS = [
    {
        "name": "ISS_Station",
        "kind": "vehicle",
        "brief": (
            "Full International Space Station complex in stylized 3D documentary look: "
            "long straight horizontal integrated white lattice truss spine (~109m span) with four pairs "
            "of double-wing amber-gold and dark-navy solar arrays symmetrically flanking port and starboard; "
            "central cluster of white cylindrical pressurized modules oriented perpendicular at the middle; "
            "white thermal radiator arrays projecting aft. "
            "Palette: matte thermal white, titanium steel grey, amber-gold Kapton backing, deep navy solar grid."
        ),
        "silhouette_invariants": (
            "Straight horizontal integrated truss spine with 8 rectangular solar wings in 4 symmetric pairs; "
            "Clustered cylindrical pressurized modules intersecting the truss strictly at center; "
            "Perpendicular white thermal radiator panels along the aft truss; "
            "Matte quilted thermal white modules with brass/amber Kapton solar backing"
        ),
    },
    {
        "name": "Zvezda_Russian_Module",
        "kind": "location",
        "brief": (
            "Zvezda Russian orbital service module: stepped tapered cylindrical pressurized hull widening "
            "toward an aft spherical docking transfer chamber, conical forward adapter, narrow silver docking "
            "collar rings, dual opposing trapezoidal solar wings, external yellow EVA handrails, and fine thermal tubing. "
            "Palette: warm off-white thermal blanket, brushed steel collar rings, dull olive-grey Russian hardware accents."
        ),
        "silhouette_invariants": (
            "Stepped tapered cylinder widening at aft transfer compartment; "
            "Spherical end node with narrow circular docking ring collar; "
            "Pair of shorter flanking solar wings mounted asymmetrically toward aft body; "
            "External EVA handrails and plumbing loops visible along white thermal blanket panels"
        ),
    },
    {
        "name": "Soyuz_Lifeboat_Capsule",
        "kind": "vehicle",
        "brief": (
            "Soyuz MS crew lifeboat spacecraft docked or in free flight: distinct 3-module inline fuselage — "
            "spherical orbital module at the bow with narrow docking probe, rounded bell-shaped descent module "
            "in the center with dark thermal shield base, and cylindrical service module aft with twin gull-wing "
            "bent solar arrays. "
            "Palette: charcoal olive-grey thermal blankets, matte white orbital shell segments, dark metallic shield, deep blue solar cells."
        ),
        "silhouette_invariants": (
            "Strict 3-module stack: spherical bow, bell-shaped center, cylindrical aft; "
            "Dark ablative heatshield skirt on the base of the bell descent module; "
            "Twin opposing gull-wing slightly cranked solar panels on aft service module; "
            "Compact clustered vernier thruster nozzles around the aft skirt"
        ),
    },
]

PILOT1_PHYSICS_SPECS: dict[int, dict[str, Any]] = {
    2: {
        "primary_mechanism": "pressurized air jet escaping through static hairline crack",
        "flow_direction": "outward directed thin jet away from wall crack into cabin, dust motes pulled toward crack",
        "invariant_state": "white metal panel remains intact; crack stays hairline and never widens or shatters; zero fire or smoke",
        "instrument_motion": "blank round pressure dial needle sweeps smoothly downward toward red low-pressure zone",
    },
    3: {
        "primary_mechanism": "differential leak rate comparison between left plain module and right Russian Zvezda module",
        "flow_direction": "left emits tiny faint thin wisp; right Russian module emits fast, dense, 2x longer & 2x wider dry pale air-dust stream",
        "invariant_state": "dry cold depressurization stream only — zero water droplets, zero splash, zero explosion",
        "camera_support": "slow vertical tilt keeping both plumes side-by-side for direct visual comparison",
    },
}


def _resolve_object_path(storage_key: str) -> Path:
    obj_root = data_dir() / "objects"
    cand = obj_root / storage_key.removeprefix("items/")
    if cand.exists():
        return cand
    alt = data_dir() / storage_key
    return alt


def _chapter_for_shot(index_num: int) -> str:
    for ch in CHAPTERS:
        if ch["shot_from"] <= index_num <= ch["shot_to"]:
            return ch["chapter_id"]
    return CHAPTERS[-1]["chapter_id"]


def _beat_for_shot(index_num: int, total: int, existing_beat: str | None) -> str:
    if existing_beat:
        return existing_beat
    if index_num <= 5:
        return "hook" if index_num == 1 else "story"
    if index_num >= total:
        return "cta"
    if index_num >= total - 8:
        return "resolution"
    if index_num >= 55:
        return "climax"
    return "story"


def _clamp_callout_to_duration(callout_json: str | None, dur_sec: float) -> str | None:
    if not callout_json:
        return None
    try:
        raw = json.loads(callout_json)
    except Exception:
        return None
    items = raw.get("items") or []
    if not items:
        return json.dumps({"items": []}, ensure_ascii=False)
    adjusted: list[dict[str, Any]] = []
    safe_dur = max(0.8, float(dur_sec))
    for it in items:
        copy_it = dict(it)
        st = min(safe_dur - 0.5, max(0.0, float(copy_it.get("start_sec") or 0.2)))
        en = min(safe_dur - 0.05, max(st + 0.4, float(copy_it.get("end_sec") or safe_dur * 0.85)))
        copy_it["start_sec"] = round(st, 3)
        copy_it["end_sec"] = round(en, 3)
        adjusted.append(copy_it)
    validated = overlays.validate_callout_spec({"items": adjusted})
    return json.dumps(validated, ensure_ascii=False)


def main() -> int:
    parser = argparse.ArgumentParser(description="Create and enable full 82-shot ISS v9 Pipeline v2 job")
    parser.add_argument("--recreate", action="store_true", help="Soft-delete existing ISS v9 item before creating a fresh one")
    parser.add_argument("--item-id", default="", help="Optional existing item_id whose todo/ audio was already synthesized")
    args = parser.parse_args()

    store = SQLiteStore(db_path())
    prompt_authoring.ensure(store)
    show_bible.ensure(store)
    hero_assets.ensure(store)

    existing = store.query_one(
        "SELECT id, status FROM items WHERE title=? AND status != 'deleted' ORDER BY created_at DESC LIMIT 1",
        (JOB_TITLE,),
    )
    if existing:
        if not args.recreate:
            print(f"[SKIP] Existing active/non-deleted item found: {existing['id']} (status={existing['status']}). Pass --recreate to replace.")
            return 0
        t_del = now()
        store.execute("UPDATE items SET status='deleted', updated_at=? WHERE id=?", (t_del, existing["id"]))
        store.execute("UPDATE production_queue SET enabled=0, note='replaced by recreate' WHERE item_id=?", (existing["id"],))
        print(f"[CLEAN] Soft-deleted previous item {existing['id']}")

    pilot_rows = [
        dict(r)
        for r in store.query(
            "SELECT * FROM shots WHERE item_id=? AND status != 'superseded' ORDER BY index_num ASC",
            (PILOT1_ID,),
        )
    ]
    v7_rows = [
        dict(r)
        for r in store.query(
            "SELECT * FROM shots WHERE item_id=? AND status != 'superseded' ORDER BY index_num ASC",
            (V7_ID,),
        )
    ]
    if len(pilot_rows) != 5:
        raise RuntimeError(f"Expected 5 shots in Pilot 1 ({PILOT1_ID}), found {len(pilot_rows)}")
    if len(v7_rows) != 82:
        raise RuntimeError(f"Expected 82 shots in v7 ({V7_ID}), found {len(v7_rows)}")

    v7_by_idx = {int(r["index_num"]): r for r in v7_rows}
    merged_inputs: list[dict[str, Any]] = []
    for p in pilot_rows:
        idx = int(p["index_num"])
        card: dict[str, Any] = {}
        if p.get("shot_card_json"):
            try:
                card = json.loads(p["shot_card_json"])
            except Exception:
                card = {}
        if idx in PILOT1_PHYSICS_SPECS:
            card["physics_spec"] = PILOT1_PHYSICS_SPECS[idx]
        merged_inputs.append({
            "index": idx,
            "shot_type": p.get("shot_type") or "scene",
            "beat_type": _beat_for_shot(idx, 82, p.get("beat_type")),
            "narration": str(p["narration"]).strip(),
            "chapter": _chapter_for_shot(idx),
            "visual_prompt": p.get("visual_prompt"),
            "motion_prompt": p.get("motion_prompt"),
            "callout_spec_json": p.get("callout_spec_json"),
            "shot_card_json": json.dumps(card, ensure_ascii=False) if card else p.get("shot_card_json"),
            "prompt_status": "approved",
        })

    for idx in range(6, 83):
        v = v7_by_idx[idx]
        merged_inputs.append({
            "index": idx,
            "shot_type": v.get("shot_type") or "scene",
            "beat_type": _beat_for_shot(idx, 82, v.get("beat_type")),
            "narration": str(v["narration"]).strip(),
            "chapter": _chapter_for_shot(idx),
            "visual_prompt": None,
            "motion_prompt": None,
            "callout_spec_json": None,
            "shot_card_json": None,
            "prompt_status": "needs_draft",
        })

    item_id = args.item_id.strip() or new_id("itm")
    item_obj_dir = data_dir() / "objects" / item_id
    todo_dir = item_obj_dir / "todo"
    images_dir = item_obj_dir / "images"
    todo_dir.mkdir(parents=True, exist_ok=True)
    images_dir.mkdir(parents=True, exist_ok=True)

    audio_path = todo_dir / "audio_en.wav"
    script_path = todo_dir / "script_en.json"
    srt_path = todo_dir / "subtitles_en.srt"
    ass_path = todo_dir / "subtitles_en.ass"

    if (
        args.item_id.strip()
        and audio_path.exists()
        and script_path.exists()
        and srt_path.exists()
        and ass_path.exists()
    ):
        print(f"[TTS] Reusing verified synthesized package in {todo_dir}...")
        pkg = json.loads(script_path.read_text("utf-8"))
    else:
        print(f"[TTS] Synthesizing 82-shot English audio + chapter BGM + SFX for {item_id}...")
        tts_payload = [
            {
                "index": s["index"],
                "shot_type": s["shot_type"],
                "narration": s["narration"],
                "chapter": s["chapter"],
                "visual_prompt": s["visual_prompt"] or "",
            }
            for s in merged_inputs
        ]
        pkg = synthesize_en_todo_package(tts_payload, todo_dir, bgm_enabled=True)

    for req_file in (audio_path, script_path, srt_path, ass_path):
        if not req_file.exists() or req_file.stat().st_size == 0:
            raise RuntimeError(f"Missing or empty synthesized deliverable: {req_file}")

    total_dur = float(pkg["audio_duration_sec"])
    timed_by_idx = {int(ts["index"]): ts for ts in pkg["shots"]}
    short_shots = [idx for idx, ts in timed_by_idx.items() if (float(ts["audio_end_sec"]) - float(ts["audio_start_sec"])) < 1.5]
    print(f"[TTS] Verified: audio_duration_sec={total_dur:.2f}s across {len(timed_by_idx)} shots (short<1.5s: {len(short_shots)})")
    if total_dur < 600.0 or len(timed_by_idx) != len(merged_inputs) or short_shots:
        raise RuntimeError(f"Synthesized audio looks incomplete/fallback: dur={total_dur:.2f}s, shots={len(timed_by_idx)}, short={short_shots[:5]}")

    t_now = now()
    audio_ast_id = new_id("ast")
    script_ast_id = new_id("ast")
    srt_ast_id = new_id("ast")
    ass_ast_id = new_id("ast")

    full_text = "\n\n".join(s["narration"] for s in merged_inputs)
    text_hash = hashlib.sha256(full_text.encode("utf-8")).hexdigest()
    shots_hash = hashlib.sha256(
        json.dumps([{"index": s["index"], "narration": s["narration"]} for s in merged_inputs], sort_keys=True).encode("utf-8")
    ).hexdigest()

    v7_refs = [
        dict(r)
        for r in store.query(
            "SELECT t.*, a.storage_key, a.provenance_engine FROM todo_images t "
            "JOIN assets a ON a.id=t.image_asset_id "
            "WHERE t.item_id=? AND t.kind='reference' ORDER BY t.seq_num ASC",
            (V7_ID,),
        )
    ]

    raw_cast = [
        dict(r)
        for r in store.query(
            "SELECT cs.*, a.storage_key FROM character_sheets cs "
            "LEFT JOIN assets a ON a.id=cs.reference_asset_id "
            "WHERE cs.item_id=? AND cs.status='approved' ORDER BY cs.version DESC, cs.id DESC",
            (V7_ID,),
        )
    ]
    seen_cast_names: set[str] = set()
    v7_cast: list[dict[str, Any]] = []
    for c in raw_cast:
        if c["name"] not in seen_cast_names:
            seen_cast_names.add(c["name"])
            v7_cast.append(c)

    # Pre-verify source files on disk before writing DB rows
    missing_refs = [r["storage_key"] for r in v7_refs if not _resolve_object_path(r["storage_key"]).exists()]
    if missing_refs:
        raise RuntimeError(f"Missing {len(missing_refs)} reference images from v7 on disk: {missing_refs[:3]}")

    with store.transaction() as conn:
        # 1. Item row (type='script_en', pipeline_version=2, bgm_enabled=1, style_lock_version='3d_exploded')
        conn.execute(
            "INSERT INTO items (id,title,type,status,language,style_lock_version,total_shots,"
            "bgm_enabled,subtitles_burned,audio_duration_sec,audio_asset_id,script_asset_id,"
            "subtitle_srt_asset_id,subtitle_ass_asset_id,pipeline_version,script_gate_enabled,"
            "uploaded_images_count,created_at,updated_at) "
            "VALUES (?,?,'script_en','todo','en','3d_exploded',?,1,0,?,?,?,?,?,2,0,?,?,?)",
            (
                item_id, JOB_TITLE, len(merged_inputs), round(total_dur, 3),
                audio_ast_id, script_ast_id, srt_ast_id, ass_ast_id,
                len(v7_refs), t_now, t_now,
            ),
        )

        # 2. Deliverable assets
        deliverable_specs = [
            (audio_ast_id, "audio", f"items/{item_id}/todo/audio_en.wav", audio_path, total_dur, "edge_tts_ffmpeg_master_v2"),
            (script_ast_id, "script", f"items/{item_id}/todo/script_en.json", script_path, None, "launch_iss_v9_full"),
            (srt_ast_id, "subtitle", f"items/{item_id}/todo/subtitles_en.srt", srt_path, None, "edge_tts_wordboundary"),
            (ass_ast_id, "subtitle", f"items/{item_id}/todo/subtitles_en.ass", ass_path, None, "edge_tts_wordboundary"),
        ]
        for aid, kind, skey, p, dur, eng in deliverable_specs:
            conn.execute(
                "INSERT INTO assets (id,item_id,kind,storage_key,sha256,size,duration_s,provenance_engine,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (aid, item_id, kind, skey, sha256_file(p), p.stat().st_size, dur, eng, t_now),
            )

        # 3. Active script row
        conn.execute(
            "INSERT INTO scripts (id,item_id,version,language,text,scenes_json,hash,shots_hash,status,created_at) "
            "VALUES (?,?,1,'en',?,?,?,?, 'active', ?)",
            (new_id("scr"), item_id, full_text, script_path.read_text("utf-8"), text_hash, shots_hash, t_now),
        )

        # 4. All 82 shots (Pilot 1 hook 1..5 approved; 6..82 needs_draft for Phase-1 Muse prompts)
        for s in merged_inputs:
            idx = s["index"]
            ts = timed_by_idx[idx]
            a_st = float(ts["audio_start_sec"])
            a_en = float(ts["audio_end_sec"])
            dur_sec = max(0.5, a_en - a_st)
            wt_json = json.dumps(ts.get("word_timings") or [], ensure_ascii=False)
            cs_json = _clamp_callout_to_duration(s["callout_spec_json"], dur_sec)
            conn.execute(
                "INSERT INTO shots (id,item_id,script_version,index_num,shot_type,beat_type,narration,"
                "narration_hash,audio_start_sec,audio_end_sec,visual_prompt,motion_prompt,"
                "callout_spec_json,shot_card_json,word_timings_json,status,prompt_status,"
                "prompt_author,created_at,updated_at) "
                "VALUES (?,?,1,?,?,?,?,?,?,?,?,?,?,?,?,'pending',?,?,?,?)",
                (
                    new_id("sht"),
                    item_id,
                    idx,
                    s["shot_type"],
                    s["beat_type"],
                    s["narration"],
                    rubric.narration_hash(s["narration"]),
                    round(a_st, 3),
                    round(a_en, 3),
                    s["visual_prompt"],
                    s["motion_prompt"],
                    cs_json,
                    s["shot_card_json"],
                    wt_json,
                    s["prompt_status"],
                    "pilot1_seed" if s["prompt_status"] == "approved" else None,
                    t_now,
                    t_now,
                ),
            )

        # 5. Copy 37 NASA Wikimedia reference images cleanly
        for r in v7_refs:
            src_path = _resolve_object_path(r["storage_key"])
            new_fname = Path(r["storage_key"]).name
            dst_path = images_dir / new_fname
            shutil.copy2(src_path, dst_path)
            new_ast_id = new_id("ast")
            new_skey = f"items/{item_id}/images/{new_fname}"
            fhash = sha256_file(dst_path)
            conn.execute(
                "INSERT INTO assets (id,item_id,kind,storage_key,sha256,size,provenance_engine,created_at) "
                "VALUES (?,?,'image',?,?,?,?,?)",
                (new_ast_id, item_id, new_skey, fhash, dst_path.stat().st_size, r.get("provenance_engine") or "external_image_agent", t_now),
            )
            conn.execute(
                "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,name,image_asset_id,filename,"
                "sha256,width,height,prompt_used,covered_shot_indexes,note,created_at,updated_at,"
                "license,license_url,author,source_url,source_engine,phash,retrieved_at) "
                "VALUES (?,?,'reference',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    new_id("img"), item_id, r["seq_num"], r["shot_index"], r["name"], new_ast_id,
                    r["filename"], fhash, r["width"], r["height"], r["prompt_used"], r["covered_shot_indexes"],
                    r["note"], t_now, t_now, r["license"], r["license_url"], r["author"],
                    r["source_url"], r["source_engine"], r["phash"], r["retrieved_at"],
                ),
            )

    # 6. Show Bible (4 chapters + 3d_exploded + locked)
    cast_archetypes = [
        {"role": "commander", "visual_rule": "Man in 50s, short grey hair, trimmed beard, blue NASA flight suit with US flag arm patch and thin scar over right eyebrow."},
        {"role": "flight_engineer", "visual_rule": "Woman in 30s, dark ponytail, rolled-sleeve blue NASA flight suit with wide orange shoulder-to-belt stripe, silver wrist watch."},
        {"role": "cosmonaut", "visual_rule": "Man in 40s, close-cropped dark hair, white Orlan EVA suit with red collar/cuff trim, gold-mirrored visor, white backpack."},
    ]
    show_bible.upsert(
        store,
        item_id,
        {
            "style_profile": "3d_exploded",
            "era_anchor": "Late-2020s International Space Station orbital documentary interior/exterior (2026-2031 decommissioning window)",
            "chapters": CHAPTERS,
            "cast_archetypes": cast_archetypes,
            "visual_rules": {
                "zero_text_in_ai_frames": True,
                "bottom_20pct_clean_for_subtitles": True,
                "hero_assets_required": ["ISS_Station", "Zvezda_Russian_Module", "Soyuz_Lifeboat_Capsule"],
                "max_wide_ratio": 0.30,
                "min_close_insert_ratio": 0.25,
                "reference_images_count": len(v7_refs),
            },
        },
        actor="owner",
    )
    show_bible.lock(store, item_id, actor="owner", allow_short=False)

    # 7. Cast sheets (copy v7's 3 approved 3D character sheets if files exist, and lock cast)
    cast_payload = [
        {"name": c["name"], "role": c["role"], "brief": c["brief"]}
        for c in v7_cast
    ]
    cast.set_cast(store, item_id, cast_payload, actor="owner")
    with store.transaction() as conn:
        for c in v7_cast:
            if not c.get("storage_key"):
                continue
            src_c = _resolve_object_path(c["storage_key"])
            if not src_c.exists():
                continue
            dst_fname = src_c.name
            dst_c = images_dir / dst_fname
            shutil.copy2(src_c, dst_c)
            new_c_ast = new_id("ast")
            c_sha = sha256_file(dst_c)
            conn.execute(
                "INSERT INTO assets (id,item_id,kind,storage_key,sha256,size,provenance_engine,created_at) "
                "VALUES (?,?,'image',?,?,?,'seeded_from_v7_approved',?)",
                (new_c_ast, item_id, f"items/{item_id}/images/{dst_fname}", c_sha, dst_c.stat().st_size, t_now),
            )
            conn.execute(
                "UPDATE character_sheets SET reference_asset_id=?, hash=?, status='approved', "
                "approved_by='owner', approved_at=?, drawn_by='v7_approved' "
                "WHERE item_id=? AND name=?",
                (new_c_ast, c_sha, t_now, item_id, c["name"]),
            )
    cast.lock_cast(store, item_id, actor="owner")

    # 8. Hero Assets (set + lock -> Muses draw 4-view turntables immediately on poll)
    hero_assets.set_hero_assets(store, item_id, HERO_ASSETS, actor="owner")
    hero_assets.lock_hero_assets(
        store, item_id, actor="owner", note="Locked 3 core ISS Hero Assets for v9 Closed-Loop Pipeline v2"
    )

    # 9. Evaluate standard & report script checks (pipeline_v2 shots 6..82 start at needs_draft, so enable with force=True)
    eval_report = std.evaluate(store, item_id)
    script_checks = [c for c in eval_report.get("checks") or [] if str(c.get("id", "")).startswith("script_") or c.get("id") in {"beat_length", "sentence_length", "question_ratio", "named_entities", "digits_ratio", "banned_openers"}]
    failed_script = [c["id"] for c in script_checks if c.get("required") and not c.get("ok")]
    if failed_script:
        raise RuntimeError(f"Required script quality checks failed: {failed_script}")

    q_state = prod_queue.set_enabled(
        store,
        item_id,
        True,
        actor="owner",
        note="ISS v9 Full 82-shot Pipeline v2 (Pilot 1 Hook + 3 Hero Assets + Adaptive Quorum)",
        force=True,
    )

    summary = {
        "item_id": item_id,
        "title": JOB_TITLE,
        "total_shots": len(merged_inputs),
        "audio_duration_sec": round(total_dur, 2),
        "reference_images": len(v7_refs),
        "cast_locked": cast.is_locked(store, item_id),
        "hero_assets_locked": hero_assets.is_locked(store, item_id),
        "hero_assets_needing_sheet": [h["name"] for h in hero_assets.assets_needing_sheet(store, item_id)],
        "script_checks_ok": True,
        "active_item": prod_queue.active_item(store),
        "queue_enabled": q_state.get("enabled"),
    }
    print("[SUCCESS]", json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
