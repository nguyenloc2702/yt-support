"""Tests for server-side clip_gen capability cooldown (Item 3)."""
from __future__ import annotations

import time
import pytest

from backend.app import (
    service_muse_presence as presence,
    service_preflight as pf,
    service_production_queue as pq,
    service_prompt_authoring as pa,
    service_work_dispatch as wd,
)
from backend.app.auth import webauth
from backend.app.main import board as app_board, store as app_store


def _setup_item_and_muse(item_id: str, muse_name: str, *, include_keyframe_shot: bool = False) -> dict[str, str]:
    app_store.execute(
        "DELETE FROM muse_capability_cooldowns WHERE identity=?", (muse_name,)
    ) if _table_exists("muse_capability_cooldowns") else None
    app_store.execute("DELETE FROM shot_gen_skips WHERE caller=?", (muse_name,))
    app_store.execute("DELETE FROM shots WHERE item_id=?", (item_id,))
    app_store.execute("DELETE FROM production_queue WHERE item_id=?", (item_id,))
    app_store.execute("DELETE FROM items WHERE id=?", (item_id,))
    app_store.execute("DELETE FROM muse_presence WHERE identity=?", (muse_name,))
    app_store.execute("DELETE FROM muse_identities WHERE name=?", (muse_name,))

    app_store.execute(
        "INSERT INTO muse_identities (id, name, code_hash, scope, active, created_at) "
        "VALUES (?, ?, ?, 'ingest', 1, 1.0)",
        (f"mus_{muse_name}", muse_name, f"h_{muse_name}"),
    )
    app_store.execute(
        "INSERT INTO items (id, title, type, status, language, style_lock_version, total_shots, pipeline_version, created_at, updated_at) "
        "VALUES (?, ?, 'script_en', 'todo', 'en', '3d_exploded', 4, 2, 1.0, 1.0)",
        (item_id, f"Test {item_id}"),
    )
    pa.ensure(app_store)
    pq.set_enabled(app_store, item_id, True, actor="owner", force=True)

    # Shots 1..3 ready for clip generation (empty_ready), optional shot 4 needs keyframe
    for idx in (1, 2, 3):
        app_store.execute(
            "INSERT INTO shots (id,item_id,script_version,index_num,shot_type,narration,"
            "audio_start_sec,audio_end_sec,visual_prompt,status,prompt_status,keyframe_status) "
            "VALUES (?,?,1,?,'scene','Air escaped fast.',0.0,3.5,'Stylized 3D scene prompt.','pending','approved','approved')",
            (f"sht_{item_id}_{idx}", item_id, idx),
        )
    if include_keyframe_shot:
        app_store.execute(
            "INSERT INTO shots (id,item_id,script_version,index_num,shot_type,narration,"
            "audio_start_sec,audio_end_sec,visual_prompt,status,prompt_status,keyframe_status) "
            "VALUES (?,?,1,4,'scene','Crew checked the hatch.',3.5,7.0,'Stylized 3D crew hatch prompt.','pending','approved','missing')",
            (f"sht_{item_id}_4", item_id),
        )
    tok = webauth.make_token(muse_name, "ingest")
    return {"Authorization": f"Bearer {tok}", "X-Forwarded-For": "203.0.113.55"}


def _table_exists(name: str) -> bool:
    return app_store.query_one(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ) is not None


def _cleanup(item_id: str, muse_name: str) -> None:
    if _table_exists("muse_capability_cooldowns"):
        app_store.execute("DELETE FROM muse_capability_cooldowns WHERE identity=?", (muse_name,))
    app_store.execute("DELETE FROM shot_gen_skips WHERE caller=?", (muse_name,))
    app_store.execute("DELETE FROM shot_comments WHERE item_id=?", (item_id,))
    app_store.execute("DELETE FROM shots WHERE item_id=?", (item_id,))
    app_store.execute("DELETE FROM production_queue WHERE item_id=?", (item_id,))
    app_store.execute("DELETE FROM items WHERE id=?", (item_id,))
    app_store.execute("DELETE FROM muse_presence WHERE identity=?", (muse_name,))
    app_store.execute("DELETE FROM muse_identities WHERE name=?", (muse_name,))


def test_budget_comment_sets_cooldown_skips_clips_but_keeps_keyframe_work():
    iid = "itm_cd_budget"
    muse = "muse-cd-budget"
    _setup_item_and_muse(iid, muse, include_keyframe_shot=True)
    try:
        # Budget-exhausted comment triggers cooldown
        app_board.add_comment(
            iid,
            1,
            muse,
            "my video generation budget for the last 7 days is exhausted (403 video_daily_budget_exhausted)",
        )
        cd = presence.active_capability_cooldown(app_store, muse, "clip_gen")
        assert cd is not None
        assert cd["reason"] == "budget_exhausted"
        assert cd["remaining_sec"] > 20000

        # Shot 4 (needs_keyframe) is still dispatched, NOT empty_ready shots 1..3
        res1 = app_board.next_shot(iid, muse)
        assert res1["reason"] == "needs_keyframe"
        assert res1["shot"]["index"] == 4

        # Once shot 4 is also waiting in review, next_shot and next_work return no_work + clip_gen_cooldown
        app_store.execute(
            "UPDATE shots SET keyframe_status='pending_review', keyframe_claimed_by=NULL WHERE item_id=? AND index_num=4",
            (iid,),
        )
        res2 = app_board.next_shot(iid, muse)
        assert res2["shot"] is None
        assert res2["reason"] == "no_work"
        assert res2["clip_gen_cooldown"]["reason"] == "budget_exhausted"
        assert res2["retry_after_sec"] == 300

        # Release shot 4? Wait: shot 1..3 have empty_ready in queue; next_work returns no_work + cooldown
        res_wd = wd.next_work(app_store, app_board, muse, item_ids=[iid])
        assert res_wd["shot"] is None
        assert res_wd["reason"] == "no_work"
        assert res_wd["clip_gen_cooldown"]["reason"] == "budget_exhausted"
        assert res_wd["retry_after_sec"] == 300

        # Uploading a clip clears cooldown cleanly
        app_board.record_board_upload(iid, 1, muse, "sha_new_clip_1")
        assert presence.active_capability_cooldown(app_store, muse, "clip_gen") is None
        res3 = app_board.next_shot(iid, muse)
        assert res3["reason"] == "empty_ready"
        assert res3["shot"]["index"] in (2, 3)
    finally:
        _cleanup(iid, muse)


def test_region_blocked_heartbeat_and_manager_clear_endpoint(client, admin):
    iid = "itm_cd_region"
    muse = "muse-cd-region"
    hdr = _setup_item_and_muse(iid, muse)
    try:
        r_hb = client.post(
            "/api/v1/muse/heartbeat",
            headers=hdr,
            json={
                "state": "blocked",
                "item_id": iid,
                "shot_index": 1,
                "note": "clip gen video blocked in account region; releasing",
            },
        )
        assert r_hb.status_code == 200, r_hb.text
        cd = r_hb.json().get("clip_gen_cooldown")
        assert cd is not None
        assert cd["reason"] == "region_blocked"
        assert cd["remaining_sec"] > 80000

        # Check live_muses attaches cooldown
        live = presence.live_muses(app_store)
        row = next(m for m in live["muses"] if m["name"] == muse)
        assert row["clip_gen_cooldown"]["reason"] == "region_blocked"

        # Manager endpoint clears cooldown
        r_clr = client.delete(f"/api/v1/muse/{muse}/cooldowns?capability=clip_gen", headers=admin)
        assert r_clr.status_code == 200, r_clr.text
        assert r_clr.json()["cleared"] is True
        assert presence.active_capability_cooldown(app_store, muse, "clip_gen") is None
    finally:
        _cleanup(iid, muse)


def test_release_streak_triggers_cooldown_and_delete_gen_claim_reason(client):
    iid = "itm_cd_streak"
    muse = "muse-cd-streak"
    hdr = _setup_item_and_muse(iid, muse)
    try:
        # 3 rapid claim -> release without upload triggers release_streak
        for idx in (1, 2, 3):
            r_c = client.post(f"/api/v1/todos/{iid}/shots/{idx}/gen-claim", headers=hdr)
            assert r_c.status_code == 200, r_c.text
            r_d = client.delete(f"/api/v1/todos/{iid}/shots/{idx}/gen-claim", headers=hdr)
            assert r_d.status_code == 200, r_d.text
            if idx < 3:
                assert r_d.json().get("clip_gen_cooldown") is None
            else:
                cd = r_d.json().get("clip_gen_cooldown")
                assert cd is not None
                assert cd["reason"] == "release_streak"

        # Even if release has explicit budget reason in body/query, sets immediately
        presence.clear_capability_cooldown(app_store, muse, "clip_gen")
        app_store.execute("DELETE FROM shot_gen_skips WHERE caller=?", (muse,))
        assert client.post(f"/api/v1/todos/{iid}/shots/1/gen-claim", headers=hdr).status_code == 200
        r_d_reason = client.delete(
            f"/api/v1/todos/{iid}/shots/1/gen-claim?reason=budget+exhausted+for+video",
            headers=hdr,
        )
        assert r_d_reason.status_code == 200, r_d_reason.text
        assert r_d_reason.json()["clip_gen_cooldown"]["reason"] == "budget_exhausted"
    finally:
        _cleanup(iid, muse)


def test_cooldown_not_extended_by_polling_or_repeated_daemon_heartbeat(client, monkeypatch):
    iid = "itm_cd_noext"
    muse = "muse-cd-noext"
    hdr = _setup_item_and_muse(iid, muse)
    try:
        # Thumbnail present so /work/next reaches no_work + clip_gen_cooldown branch
        app_store.execute(
            "INSERT INTO todo_images (id, item_id, kind, seq_num, image_asset_id, filename, sha256, width, height, created_at, updated_at) "
            "VALUES ('timg_cd_thumb', ?, 'thumbnail', 1, 'ast_cd_thumb', 'thumb.jpg', 'sha_cd_thumb', 1280, 720, 1.0, 1.0)",
            (iid,),
        )
        # 1. Seed an active budget_exhausted cooldown with 120s left
        cd0 = presence.set_capability_cooldown(app_store, muse, "clip_gen", "budget_exhausted", 120.0)
        orig_until = cd0["cooldown_until"]

        # Satisfy preflight + calibration so GET /work/next runs _note_work_presence
        r_pf = client.post(
            "/api/v1/muse/preflight",
            headers=hdr,
            json={"playbook": pf.PLAYBOOK_V2, "brief": pf.BRIEF},
        )
        assert r_pf.status_code == 200, r_pf.text
        monkeypatch.setattr("backend.app.main.blind_gate.needs_calibration", lambda *_a, **_kw: False)
        monkeypatch.setattr("backend.app.main._backfill_thumbnail_gate", lambda *_a, **_kw: None)
        monkeypatch.setattr("backend.app.main.blind_gate.next_task", lambda *_a, **_kw: {"task": None})

        # 2. Poll work/next -> must NOT extend cooldown_until
        r_wn = client.get("/api/v1/work/next", headers=hdr)
        assert r_wn.status_code == 200, r_wn.text
        assert r_wn.json()["reason"] == "no_work"
        assert r_wn.json()["clip_gen_cooldown"]["reason"] == "budget_exhausted"
        cd_after_wn = presence.active_capability_cooldown(app_store, muse, "clip_gen")
        assert cd_after_wn is not None
        assert cd_after_wn["cooldown_until"] <= orig_until + 1.0

        # 3. Repeated daemon heartbeats with incrementing timestamps must NOT extend cooldown
        r_hb1 = client.post(
            "/api/v1/muse/heartbeat",
            headers=hdr,
            json={"state": "working", "note": "daemon PID1673 vault updated 1797614196 video budget exhausted"},
        )
        assert r_hb1.status_code == 200, r_hb1.text
        assert r_hb1.json()["clip_gen_cooldown"]["cooldown_until"] <= orig_until + 1.0

        r_hb2 = client.post(
            "/api/v1/muse/heartbeat",
            headers=hdr,
            json={"state": "working", "note": "daemon PID1673 vault updated 1797614250 video budget exhausted"},
        )
        assert r_hb2.status_code == 200, r_hb2.text
        assert r_hb2.json()["clip_gen_cooldown"]["cooldown_until"] <= orig_until + 1.0

        # 4. Expire cooldown in DB, send repeated daemon heartbeat -> must NOT self-re-lock
        app_store.execute(
            "UPDATE muse_capability_cooldowns SET cooldown_until=? WHERE identity=? AND capability='clip_gen'",
            (time.time() - 10.0, muse),
        )
        r_hb3 = client.post(
            "/api/v1/muse/heartbeat",
            headers=hdr,
            json={"state": "working", "note": "daemon PID1673 vault updated 1797614310 video budget exhausted"},
        )
        assert r_hb3.status_code == 200, r_hb3.text
        assert presence.active_capability_cooldown(app_store, muse, "clip_gen") is None

        # 5. Explicit claim release with budget_exhausted reason DOES set a fresh cooldown
        assert client.post(f"/api/v1/todos/{iid}/shots/1/gen-claim", headers=hdr).status_code == 200
        r_del = client.delete(
            f"/api/v1/todos/{iid}/shots/1/gen-claim?reason=budget_exhausted",
            headers=hdr,
        )
        assert r_del.status_code == 200, r_del.text
        cd_fresh = presence.active_capability_cooldown(app_store, muse, "clip_gen")
        assert cd_fresh is not None
        assert cd_fresh["reason"] == "budget_exhausted"
        assert cd_fresh["remaining_sec"] > 20000
    finally:
        app_store.execute("DELETE FROM todo_images WHERE item_id=?", (iid,))
        app_store.execute("DELETE FROM muse_preflight WHERE identity=?", (muse,))
        _cleanup(iid, muse)
