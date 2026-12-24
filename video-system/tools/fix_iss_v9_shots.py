"""Fix Shot 3 & Shot 41 (needs_owner), un-wedge Shots 1,2,4,5 keyframes, and seed cooldowns.

Idempotent operations on ISS v9 (`itm_0904dad63976`) on VPS:
  1. Shots 1, 2, 4, 5: embed exact NASA reference facts into `visual_prompt` so
     `service_contract.build` is valid, then open Blind Gate keyframe tasks for
     any pending_review keyframe missing an open/passed task.
  2. Shot 3 (`needs_owner` -> `needs_keyframe`): rewrite prompt around ONE
     dominant pressurized translucent shimmer jet on the identifiable Zvezda
     Russian module + all 8 ISS solar wings in 4 symmetric pairs, and clear
     rejection/held state so Muses draw a fresh keyframe.
  3. Shot 41 (`needs_owner` -> `needs_keyframe`): rewrite prompt locking the
     short stubby blunt truncated-cone Crew Dragon nose matching Shot 40 +
     4 cutaway spherical fuel tanks + smaller normal Dragon comparison +
     all 8 ISS solar wings, split corner callouts, and clear rejection/held state.
  4. Seed active `clip_gen` cooldowns for `muse-06` (`budget_exhausted`, 6h)
     and `muse-03` (`region_blocked`, 24h) so they stop claim-release loops
     and focus on keyframe / prompt / Blind Gate grading.

Usage (on VPS):
    /opt/video-system/.venv/bin/python /opt/video-system/tools/fix_iss_v9_shots.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app import (  # noqa: E402
    service_blind_gate as blind_gate,
    service_contract as contract,
    service_muse_presence as presence,
    service_overlays as overlays,
    service_prompt_authoring as prompt_authoring,
)
from backend.app.config import db_path  # noqa: E402
from backend.app.store import SQLiteStore, now  # noqa: E402

ITEM_ID = "itm_0904dad63976"
STYLE_BLOCK = prompt_authoring.resolve_style_profile("3d_exploded")["style_block"]

REF_FACT_SUFFIXES: dict[int, str] = {
    1: (
        " Grounding from NASA reference photos: the module is a cylinder lined with square "
        "equipment racks on every side, loose cable bundles looped and tied between the racks, "
        "and one end of the module narrowing to a cone with a round hatch."
    ),
    2: (
        " Grounding from NASA reference photos: white multilayer insulation quilted in a grid "
        "of square patches, a hairline crack running beside a bracket, and yellow handrails "
        "bolted along the surface."
    ),
    4: (
        " Grounding from NASA reference photos: eight solar wings in four pairs on one straight "
        "horizontal truss, the pressurised modules clustered at the centre of the truss, white "
        "and cylindrical, with the wings dark navy blue with thin pale frames."
    ),
    5: (
        " Grounding from NASA reference photos: long narrow panels divided by thin white tension "
        "lines, the backing between the panels amber gold, the cells reading as a fine dark "
        "grid, and a white truss bulkhead and one small equipment box along the edge."
    ),
}

SHOT3_VISUAL = (
    f"{STYLE_BLOCK} "
    "Cinematic exterior orbital view matching the attached ISS_Station and Zvezda_Russian_Module hero "
    "reference sheets over the curved blue Earth limb: a straight horizontal white lattice truss carrying "
    "all eight rectangular amber-gold and dark-navy solar wings in four clearly separated symmetric pairs, "
    "normal-proportion cylindrical white central modules clustered neatly at mid-truss, and the Zvezda "
    "Russian service module prominently framed at center-right. Zvezda matches the hero turnaround sheet "
    "precisely: stepped tapered white quilted multilayer insulation cylinder widening toward an aft "
    "spherical docking transfer compartment with narrow silver collar ring, conical forward adapter, its "
    "own pair of shorter trapezoidal solar wings flanking the aft body, bolted yellow EVA handrails, and "
    "a single crimson warning beacon glowing near the aft flange. From ONE visible hairline seam crack on "
    "the Zvezda Russian module shoots ONE dominant, concentrated, fast translucent pressurized air shimmer "
    "jet streaming straight outward into black vacuum toward frame right; no competing leak plume on the "
    "opposite side, no oversized blank cylinder, no billowing smoke chimney, no water droplets, no splash, "
    "no explosion. Cold cobalt and brushed steel graphite palette with crisp orbital key light from upper "
    "left and warm amber alarm bounce; bottom 20% kept clean dark space for subtitles; zero people, no "
    "text, no letters, no numbers, no watermark."
)

SHOT3_MOTION = (
    "Over 4.47 seconds the exact keyframe ISS_Station truss, all eight symmetric solar wings, normal central "
    "modules, and Zvezda Russian module hold their exact silhouettes with slow smooth orbital drift parallax. "
    "ONE dominant pressurized translucent air shimmer jet shoots fast and continuously straight outward "
    "from the single hairline seam crack on Zvezda toward frame right, visibly streaking and lengthening "
    "into vacuum; crimson warning beacon pulses rhythmically beside the seam, Earth clouds glide slowly "
    "below. Slow subtle camera push-in toward the Zvezda seam crack; zero droplets, zero billowing smoke, "
    "zero extra plumes, no morphing geometry, no text appears."
)

SHOT3_CARD: dict[str, Any] = {
    "subject": "Air escaped the Russian side twice as fast as before.",
    "shot_type": "scene",
    "scale": "medium-wide orbital shot focused on the Zvezda Russian segment attached to the full truss",
    "camera": "slow continuous push-in toward Zvezda hairline seam",
    "physics_spec": {
        "primary_mechanism": "single dominant high-velocity translucent depressurization jet escaping Zvezda hull crack",
        "flow_direction": "straight rapid outward stream from single visible Zvezda seam crack into vacuum toward frame right",
        "invariant_state": "exact 8-wing ISS truss + Zvezda hero silhouette preserved; single leak source only; zero smoke chimney, zero droplets, zero explosion",
    },
}

SHOT41_VISUAL = (
    f"{STYLE_BLOCK} "
    "Technical cutaway orbital comparison matching the ISS_Station hero reference sheet and Shot 40 Dragon "
    "silhouette: in the foreground, an uncrewed modified white Dragon US Deorbit Vehicle glides gently "
    "toward upper-right. CRITICAL NOSE SHAPE LOCK matching Shot 40 Crew Dragon reference: a short, stubby, "
    "blunt truncated-cone nose capsule wider at its circular base than its top, tapering steeply to a wide "
    "flat circular nose cap — nose height shorter than its base width, tiny dark recessed windows, dark "
    "underside thermal panels — strictly NOT elongated, NOT pointed, NOT rocket-cone shaped. Joined behind "
    "the blunt capsule is a far bulkier elongated cylindrical service trunk with a clean open side cutaway "
    "revealing exactly four large spherical propellant tanks in a neat single row plumbed by glowing cobalt "
    "feed lines carrying massive fuel mass, flanked by oversized glowing amber-cobalt solar arrays and a dense "
    "cluster of aft thruster bells. Lower-left in clear relative comparison sits a much smaller (~1/3 scale) "
    "normal crew Dragon (matching blunt flat-topped truncated cone, short slim trunk, small dim dark solar "
    "panels) so the 3-4x power and propellant leap reads instantly. Upper-right background shows the intact "
    "ISS_Station hero silhouette above a curved blue Earth limb: straight horizontal white lattice truss with "
    "all eight rectangular amber-gold and dark-navy solar wings cleanly visible in four symmetric pairs and "
    "white central modules. Neutral brushed titanium, matte NASA slate blue and crisp diagnostic cobalt "
    "palette; bottom 20% clean dark space for subtitles; zero people, no text, no letters, no numbers, no watermark."
)

SHOT41_MOTION = (
    "Over 7.2 seconds the blunt truncated-cone Deorbit Vehicle and smaller comparison Dragon maintain their "
    "exact proportions while gliding smoothly toward the distant 8-wing ISS over curved Earth clouds. Inside "
    "the cutaway service trunk, luminous cobalt propellant pulses steadily through the four spherical tanks "
    "and feed lines toward the clustered aft thruster array while the huge flanking solar wings catch warm "
    "orbital key light. Gentle parallel camera tracking shot; no nose stretching, no morphing solar wings, "
    "no text appears."
)

SHOT41_CALLOUT = {
    "items": [
        {
            "kind": "stat_card",
            "value": "16,000",
            "unit": "KG",
            "label": "PROPELLANT FUEL",
            "accent": "#29B6F6",
            "position": "top_left",
            "start_sec": 0.4,
            "end_sec": 3.6,
            "gauge_pct": None,
        },
        {
            "kind": "stat_card",
            "value": "3-4x",
            "unit": "",
            "label": "NORMAL DRAGON POWER",
            "accent": "#F59E0B",
            "position": "top_right",
            "start_sec": 3.4,
            "end_sec": 7.0,
            "gauge_pct": None,
        },
    ]
}

SHOT41_CARD: dict[str, Any] = {
    "subject": "US Deorbit Vehicle fuel load and power vs normal Dragon",
    "shot_type": "diagram",
    "scale": "medium cutaway comparison shot with foreground Deorbit Vehicle, small normal Dragon lower-left, 8-wing ISS upper-right",
    "camera": "gentle parallel tracking shot",
    "physics_spec": {
        "primary_mechanism": "cutaway trunk propellant feed from 4 spherical tanks toward aft thruster cluster",
        "flow_direction": "propellant feed pulses aft toward clustered engine nozzles while spacecraft tracks steadily",
        "invariant_state": "Dragon nose strictly short stubby blunt truncated cone (never pointed/elongated); exact 4 tanks; exact 8 ISS solar wings in 4 symmetric pairs",
    },
}


def _open_keyframe_gate_if_missing(store: SQLiteStore, item_id: str, shot_index: int) -> dict[str, Any]:
    shot = store.query_one(
        "SELECT * FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
        (item_id, shot_index),
    )
    if not shot:
        return {"shot": shot_index, "action": "missing_shot"}
    if shot.get("keyframe_status") != "pending_review":
        return {"shot": shot_index, "action": f"skip_kf_status={shot.get('keyframe_status')}"}
    kf_hash = str(shot.get("keyframe_hash") or "")
    existing = store.query_one(
        "SELECT task_id, status FROM blind_gate_tasks "
        "WHERE item_id=? AND artifact_kind='keyframe' AND artifact_sha=? "
        "AND status IN ('open', 'passed') ORDER BY created_at DESC LIMIT 1",
        (item_id, kf_hash),
    )
    if existing:
        return {"shot": shot_index, "action": "already_has_task", "task_id": existing["task_id"]}

    img = store.query_one(
        "SELECT seq_num, sha256 FROM todo_images "
        "WHERE item_id=? AND kind='keyframe' AND (shot_index=? OR sha256=?) "
        "ORDER BY seq_num ASC LIMIT 1",
        (item_id, shot_index, kf_hash),
    )
    seq_num = int((img or {}).get("seq_num") or shot_index)
    # Void stale open tasks on different sha if any
    for old in store.query(
        "SELECT task_id, artifact_sha FROM blind_gate_tasks "
        "WHERE item_id=? AND artifact_kind='keyframe' AND artifact_seq=? AND status='open'",
        (item_id, seq_num),
    ):
        if str(old.get("artifact_sha") or "") != kf_hash:
            store.execute("UPDATE blind_gate_tasks SET status='void' WHERE task_id=?", (old["task_id"],))

    ct = contract.build(store, item_id, shot_index)
    if not ct.get("valid"):
        raise RuntimeError(
            f"Contract still invalid for shot {shot_index}: {ct.get('blocking_codes')}"
        )
    body = {
        "item_id": item_id,
        "artifact_kind": "keyframe",
        "artifact_seq": seq_num,
        "generator": shot.get("keyframe_uploaded_by") or None,
        "narration": shot["narration"],
        "on_screen_text": shot.get("on_screen_text"),
        "reference_ids": ct["reference_ids"],
        "must_not_show": ct.get("must_not_show") or [],
        "duration_sec": round(
            max(
                0.0,
                float(shot.get("audio_end_sec") or 0.0)
                - float(shot.get("audio_start_sec") or 0.0),
            ),
            3,
        ),
    }
    task = blind_gate.create_task(store, body, "auto")
    return {"shot": shot_index, "action": "created_task", "task_id": task["task_id"]}


def main() -> int:
    store = SQLiteStore(db_path())
    blind_gate._ensure(store)
    presence.ensure_cooldowns(store)
    t_now = now()

    # 1. Inject exact NASA reference facts into Pilot 1 Shots 1, 2, 4, 5 & open blind gate
    hook_results: list[dict[str, Any]] = []
    for idx, suffix in REF_FACT_SUFFIXES.items():
        shot = store.query_one(
            "SELECT id, visual_prompt FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (ITEM_ID, idx),
        )
        if not shot:
            raise RuntimeError(f"Missing shot {idx} on {ITEM_ID}")
        vp = str(shot.get("visual_prompt") or "").strip()
        if suffix.strip()[:45] not in vp:
            if not vp.endswith((".", "!", "?")):
                vp += "."
            vp = f"{vp}{suffix}"
            store.execute(
                "UPDATE shots SET visual_prompt=?, updated_at=? WHERE id=?",
                (vp, t_now, shot["id"]),
            )
        ct = contract.build(store, ITEM_ID, idx)
        if not ct.get("valid"):
            raise RuntimeError(f"Contract invalid for shot {idx}: {ct.get('blocking_codes')}")
        hook_results.append(_open_keyframe_gate_if_missing(store, ITEM_ID, idx))

    # 2. Fix & reopen Shot 3 and Shot 41 (needs_owner -> needs_keyframe)
    shot_updates = [
        (3, SHOT3_VISUAL, SHOT3_MOTION, None, SHOT3_CARD),
        (41, SHOT41_VISUAL, SHOT41_MOTION, overlays.validate_callout_spec(SHOT41_CALLOUT), SHOT41_CARD),
    ]
    reopened: list[int] = []
    for idx, vp, mp, callout_obj, card_obj in shot_updates:
        row = store.query_one(
            "SELECT id, callout_spec_json FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (ITEM_ID, idx),
        )
        if not row:
            raise RuntimeError(f"Missing shot {idx} on {ITEM_ID}")
        cs_json = (
            json.dumps(callout_obj, ensure_ascii=False)
            if callout_obj is not None
            else row.get("callout_spec_json")
        )
        with store.transaction() as conn:
            conn.execute(
                "UPDATE shots SET visual_prompt=?, motion_prompt=?, callout_spec_json=?, shot_card_json=?, "
                "prompt_status='approved', keyframe_status=NULL, keyframe_asset_id=NULL, keyframe_hash=NULL, "
                "keyframe_reject_count=0, consecutive_gate_fails=0, held_reason=NULL, held_detail=NULL, "
                "board_status=NULL, video_hash=NULL, video_asset_id=NULL, red_open=0, "
                "keyframe_claimed_by=NULL, keyframe_claim_lease_until=NULL, "
                "claimed_by=NULL, claim_lease_until=NULL, updated_at=? "
                "WHERE id=?",
                (
                    vp,
                    mp,
                    cs_json,
                    json.dumps(card_obj, ensure_ascii=False),
                    t_now,
                    row["id"],
                ),
            )
            conn.execute(
                "UPDATE blind_gate_tasks SET status='void' "
                "WHERE item_id=? AND artifact_seq=? AND status='open'",
                (ITEM_ID, idx),
            )
            conn.execute(
                "DELETE FROM shot_gen_skips WHERE item_id=? AND shot_index=?",
                (ITEM_ID, idx),
            )
        ct = contract.build(store, ITEM_ID, idx)
        if not ct.get("valid"):
            raise RuntimeError(f"Contract invalid for reopened shot {idx}: {ct.get('blocking_codes')}")
        reopened.append(idx)

    # 3. Seed active clip_gen cooldowns for muse-06 & muse-03 + release any stuck claims
    cd6 = presence.set_capability_cooldown(
        store,
        "muse-06",
        "clip_gen",
        "budget_exhausted",
        presence.clip_gen_budget_cooldown_sec(),
    )
    cd3 = presence.set_capability_cooldown(
        store,
        "muse-03",
        "clip_gen",
        "region_blocked",
        presence.clip_gen_region_cooldown_sec(),
    )
    for mname in ("muse-06", "muse-03"):
        store.execute(
            "UPDATE shots SET claimed_by=NULL, claim_lease_until=NULL WHERE claimed_by=?",
            (mname,),
        )

    print(
        "[SUCCESS]",
        json.dumps(
            {
                "item_id": ITEM_ID,
                "hook_gates": hook_results,
                "reopened_shots": reopened,
                "cooldowns": {"muse-06": cd6, "muse-03": cd3},
            },
            ensure_ascii=False,
            indent=2,
        ),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
