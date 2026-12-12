"""Tests for claim lease timeouts, idle heartbeat claim release, and red_open unlock."""
from __future__ import annotations

import os
import time

import pytest

from backend.app import service_board as sb


@pytest.fixture()
def muses(client, store_fixture):
    from backend.app.main import auth

    extra = {"muse-a": "ingest", "muse-b": "ingest"}
    saved_env = os.environ.get("VIDEO_API_KEYS")
    saved_keys = dict(auth.keys or {})
    os.environ["VIDEO_API_KEYS"] = (
        "test-admin:admin,test-ingest:ingest,test-read:read,"
        + ",".join(f"{k}:{v}" for k, v in extra.items())
    )
    auth.keys = dict(saved_keys, **extra)
    t = time.time()
    for name in extra:
        store_fixture.execute(
            "INSERT OR IGNORE INTO muse_identities (id, name, code_hash, scope, active, created_by, created_at) "
            "VALUES (?, ?, ?, 'ingest', 1, 'test', ?)",
            (f"mus_{name}", name, f"hash_{name}", t),
        )
    try:
        yield {k: {"Authorization": f"Bearer {k}"} for k in extra}
    finally:
        if saved_env is None:
            os.environ.pop("VIDEO_API_KEYS", None)
        else:
            os.environ["VIDEO_API_KEYS"] = saved_env
        auth.keys = saved_keys


@pytest.fixture()
def job(client, ingest, wav_file, make_item_fn, import_payload_factory, approve_keyframes):
    item_id = make_item_fn("claim-unlock")
    payload = import_payload_factory(count=2, duration=16.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(16.0, name=f"{item_id}.wav"))
    r = client.post(f"/api/v1/items/{item_id}/shots/import", headers=ingest, json=payload)
    assert r.status_code == 201, r.text
    approve_keyframes(item_id)
    return item_id


def test_default_lease_timeouts_tightened(monkeypatch):
    for key in (
        "VIDEO_REVIEW_CLAIM_LEASE_SEC",
        "VIDEO_KEYFRAME_CLAIM_LEASE_SEC",
        "VIDEO_GEN_CLAIM_LEASE_SEC",
        "VIDEO_IDLE_CLAIM_TIMEOUT_SEC",
        "VIDEO_GEN_RELEASE_SKIP_SEC",
    ):
        monkeypatch.delenv(key, raising=False)
    assert sb.gen_claim_lease_sec() == 600.0
    assert sb.review_claim_lease_sec() == 600.0
    assert sb.keyframe_claim_lease_sec() == 900.0
    assert sb.idle_claim_timeout_sec() == 600.0
    assert sb.gen_release_skip_sec() == 900.0


def test_release_red_gen_claim_opens_for_other_muse_and_skips_caller(
    client, muses, job, store_fixture
):
    # Shot 1 bi red va do muse-a giu claim.
    t = time.time()
    store_fixture.execute(
        "UPDATE shots SET board_status='red', uploaded_by='muse-a', declared_generator='muse-a', "
        "video_hash='deadbeef', video_version=1, red_open=0 "
        "WHERE item_id=? AND index_num=1",
        (job,),
    )
    first = client.get(f"/api/v1/todos/{job}/shots/next", headers=muses["muse-a"]).json()
    assert first["reason"] == "red_regen"
    assert first["shot"]["index_num"] == 1

    # muse-b luc nay khong duoc lay shot 1.
    other_before = client.get(f"/api/v1/todos/{job}/shots/next", headers=muses["muse-b"]).json()
    assert other_before["shot"]["index_num"] == 2

    # Release shot 2 cua muse-b de test tiep.
    client.delete(f"/api/v1/todos/{job}/shots/2/gen-claim", headers=muses["muse-b"])
    store_fixture.execute("DELETE FROM shot_gen_skips WHERE item_id=?", (job,))

    # muse-a nhả shot 1 (vi du bi 403/khong gen duoc) -> mo red_open=1 + skip shot 1 cho muse-a.
    rel = client.delete(f"/api/v1/todos/{job}/shots/1/gen-claim", headers=muses["muse-a"])
    assert rel.status_code == 200
    assert rel.json()["released"] is True
    assert rel.json()["red_opened"] is True

    # muse-a goi next_shot -> bo qua shot 1, sang shot 2 (khong lap vo han).
    after_a = client.get(f"/api/v1/todos/{job}/shots/next", headers=muses["muse-a"]).json()
    assert after_a["shot"]["index_num"] == 2

    # muse-b goi next_shot -> nhan duoc shot 1 (red_regen, red_unclaimed=True).
    after_b = client.get(f"/api/v1/todos/{job}/shots/next", headers=muses["muse-b"]).json()
    assert after_b["reason"] == "red_regen"
    assert after_b.get("red_unclaimed") is True
    assert after_b["shot"]["index_num"] == 1


def test_expired_red_claim_sweeps_and_opens_shot(client, muses, job, store_fixture):
    store_fixture.execute(
        "UPDATE shots SET board_status='red', uploaded_by='muse-a', declared_generator='muse-a', "
        "video_hash='deadbeef', video_version=1, red_open=0, claimed_by='muse-a', claim_lease_until=? "
        "WHERE item_id=? AND index_num=1",
        (time.time() - 30, job),
    )
    nxt = client.get(f"/api/v1/todos/{job}/shots/next", headers=muses["muse-b"]).json()
    assert nxt["reason"] == "red_regen"
    assert nxt.get("red_unclaimed") is True
    assert nxt["shot"]["index_num"] == 1


def test_keyframe_review_checks_keyframe_uploaded_by_not_old_clip_uploader(
    client, muses, store_fixture, make_item_fn, import_payload_factory, wav_file, ingest
):
    from backend.app import service_keyframe as kf_gate

    item_id = make_item_fn("kf-author-split")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0, name=f"{item_id}.wav"))
    assert client.post(f"/api/v1/items/{item_id}/shots/import", headers=ingest, json=payload).status_code == 201

    store_fixture.execute(
        "UPDATE shots SET uploaded_by='muse-a', declared_generator='muse-a', "
        "keyframe_status='pending_review', keyframe_round=2, keyframe_hash='kfhash77', "
        "keyframe_uploaded_by='muse-b', keyframe_asset_id='ast_kf77' "
        "WHERE item_id=? AND index_num=1",
        (item_id,),
    )
    # muse-a (chi upload clip cu, khong ve keyframe) phai duoc phep duyet keyframe cua muse-b!
    out = kf_gate.submit_review(store_fixture, item_id, 1, "muse-a", {"verdict": "approve"})
    assert out["shot"]["approvals"] == 1

    # muse-b (nguoi ve keyframe) van bi chan 403 self_review.
    with pytest.raises(kf_gate.KeyframeGateError) as err:
        kf_gate.submit_review(store_fixture, item_id, 1, "muse-b", {"verdict": "approve"})
    assert err.value.code == "self_review"


def test_blind_gate_excludes_keyframe_author_when_generator_null_and_settles_single_judge(
    store_fixture, client, make_item_fn, import_payload_factory, wav_file, ingest
):
    from backend.app import service_blind_gate as bg

    item_id = make_item_fn("bg-author-null")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0, name=f"{item_id}.wav"))
    assert client.post(f"/api/v1/items/{item_id}/shots/import", headers=ingest, json=payload).status_code == 201
    valid_prompt = (
        sb._style_block("3d_exploded")
        + " Wide 16:9 shot of an orbital space station drifting above a sunlit blue Earth horizon "
        + "with clean solar arrays and crisp structural panels, no text or labels anywhere."
    )
    store_fixture.execute(
        "UPDATE shots SET visual_prompt=?, keyframe_status='pending_review', keyframe_hash='sha_kf_null', "
        "keyframe_uploaded_by='muse-05', keyframe_asset_id='ast_kf_null' "
        "WHERE item_id=? AND index_num=1",
        (valid_prompt, item_id),
    )
    store_fixture.execute(
        "INSERT INTO todo_images (id, item_id, kind, seq_num, shot_index, image_asset_id, sha256) "
        "VALUES ('timg_n', ?, 'keyframe', 1, 1, 'ast_kf_null', 'sha_kf_null')",
        (item_id,),
    )
    t = bg.create_task(store_fixture, {
        "item_id": item_id,
        "artifact_kind": "keyframe",
        "artifact_seq": 1,
        "narration": "Test shot.",
        "must_show": ["station"],
    }, "auto")
    tid = t["task_id"]

    # generator=None nhung keyframe_uploaded_by='muse-05' -> muse-05 khong duoc nhan hay tu cham
    assert bg.next_task(store_fixture, "muse-05")["task"] is None
    with pytest.raises(bg.GateError) as err:
        bg.submit_score(store_fixture, tid, "muse-05", {
            "fidelity": 25, "specificity": 25, "continuity": 20, "readability": 15, "craft": 15,
            "evidence": "self test blocked",
        })
    assert err.value.code == "self_judge_forbidden"

    # muse-01 (duy nhat 1 judge hop le online) cham pass va task da gia > 30m -> tu chot voi 1 phieu
    bg.submit_score(store_fixture, tid, "muse-01", {
        "fidelity": 24, "specificity": 19, "continuity": 19, "readability": 15, "craft": 15,
        "evidence": "station verified clearly",
    })
    now_ts = time.time()
    store_fixture.execute("UPDATE blind_gate_tasks SET created_at=? WHERE task_id=?", (now_ts - 2400, tid))
    store_fixture.execute("INSERT OR REPLACE INTO muse_presence VALUES ('muse-05','idle',NULL,NULL,NULL,?)", (now_ts,))
    store_fixture.execute("INSERT OR REPLACE INTO muse_presence VALUES ('muse-01','idle',NULL,NULL,NULL,?)", (now_ts,))
    settled = bg.settle_stale_open_tasks(store_fixture)
    assert settled == 1
    assert store_fixture.query_one("SELECT status, final_verdict FROM blind_gate_tasks WHERE task_id=?", (tid,))["final_verdict"] == "pass"
    row = store_fixture.query_one(
        "SELECT red_open, claimed_by FROM shots WHERE item_id=? AND index_num=1",
        (job,),
    )
    assert row["red_open"] == 1
    assert row["claimed_by"] == "muse-b"


def test_idle_heartbeat_releases_lingering_claims_and_opens_red(
    client, muses, job, store_fixture
):
    future = time.time() + 500
    store_fixture.execute(
        "UPDATE shots SET board_status='red', uploaded_by='muse-a', claimed_by='muse-a', "
        "claim_lease_until=?, red_open=0 WHERE item_id=? AND index_num=1",
        (future, job),
    )
    store_fixture.execute(
        "UPDATE shots SET keyframe_claimed_by='muse-a', keyframe_claim_lease_until=? "
        "WHERE item_id=? AND index_num=2",
        (future, job),
    )
    hb = client.post(
        "/api/v1/muse/heartbeat",
        headers=muses["muse-a"],
        json={"state": "idle"},
    )
    assert hb.status_code == 200, hb.text
    rc = hb.json()["released_claims"]
    assert rc["gen"] >= 1
    assert rc["keyframe"] >= 1
    assert rc["red_opened"] >= 1

    row1 = store_fixture.query_one(
        "SELECT claimed_by, red_open FROM shots WHERE item_id=? AND index_num=1", (job,)
    )
    row2 = store_fixture.query_one(
        "SELECT keyframe_claimed_by FROM shots WHERE item_id=? AND index_num=2", (job,)
    )
    assert row1["claimed_by"] is None
    assert row1["red_open"] == 1
    assert row2["keyframe_claimed_by"] is None


def test_silent_muse_presence_timeout_releases_claim_before_lease_expiry(
    client, muses, job, store_fixture
):
    t = time.time()
    store_fixture.execute(
        "INSERT OR REPLACE INTO muse_presence (identity, state, item_id, shot_index, note, last_seen) "
        "VALUES ('muse-a', 'working', ?, 1, 'stalled', ?)",
        (job, t - 700),  # > default 600s idle_claim_timeout_sec
    )
    store_fixture.execute(
        "UPDATE shots SET board_status='red', uploaded_by='muse-a', claimed_by='muse-a', "
        "claim_lease_until=?, red_open=0 WHERE item_id=? AND index_num=1",
        (t + 500, job),  # lease chua het han nhung muse-a da im lang qua lau
    )
    nxt = client.get(f"/api/v1/todos/{job}/shots/next", headers=muses["muse-b"]).json()
    assert nxt["reason"] == "red_regen"
    assert nxt.get("red_unclaimed") is True
    assert nxt["shot"]["index_num"] == 1


def test_keyframe_review_checks_keyframe_uploaded_by_not_old_clip_uploader(
    client, muses, store_fixture, make_item_fn, import_payload_factory, wav_file, ingest
):
    from backend.app import service_keyframe as kf_gate

    item_id = make_item_fn("kf-author-split")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0, name=f"{item_id}.wav"))
    assert client.post(f"/api/v1/items/{item_id}/shots/import", headers=ingest, json=payload).status_code == 201

    store_fixture.execute(
        "UPDATE shots SET uploaded_by='muse-a', declared_generator='muse-a', "
        "keyframe_status='pending_review', keyframe_round=2, keyframe_hash='kfhash77', "
        "keyframe_uploaded_by='muse-b', keyframe_asset_id='ast_kf77' "
        "WHERE item_id=? AND index_num=1",
        (item_id,),
    )
    # muse-a (chi upload clip cu, khong ve keyframe) phai duoc phep duyet keyframe cua muse-b!
    out = kf_gate.submit_review(store_fixture, item_id, 1, "muse-a", {"verdict": "approve"})
    assert out["shot"]["approvals"] == 1

    # muse-b (nguoi ve keyframe) van bi chan 403 self_review.
    with pytest.raises(kf_gate.KeyframeGateError) as err:
        kf_gate.submit_review(store_fixture, item_id, 1, "muse-b", {"verdict": "approve"})
    assert err.value.code == "self_review"


def test_blind_gate_excludes_keyframe_author_when_generator_null_and_settles_single_judge(
    store_fixture, client, make_item_fn, import_payload_factory, wav_file, ingest
):
    from backend.app import service_blind_gate as bg

    item_id = make_item_fn("bg-author-null")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0, name=f"{item_id}.wav"))
    assert client.post(f"/api/v1/items/{item_id}/shots/import", headers=ingest, json=payload).status_code == 201
    valid_prompt = (
        sb._style_block("3d_exploded")
        + " Wide 16:9 shot of an orbital space station drifting above a sunlit blue Earth horizon "
        + "with clean solar arrays and crisp structural panels, no text or labels anywhere."
    )
    store_fixture.execute(
        "UPDATE shots SET visual_prompt=?, keyframe_status='pending_review', keyframe_hash='sha_kf_null', "
        "keyframe_uploaded_by='muse-05', keyframe_asset_id='ast_kf_null' "
        "WHERE item_id=? AND index_num=1",
        (valid_prompt, item_id),
    )
    store_fixture.execute(
        "INSERT INTO todo_images (id, item_id, kind, seq_num, shot_index, image_asset_id, sha256) "
        "VALUES ('timg_n', ?, 'keyframe', 1, 1, 'ast_kf_null', 'sha_kf_null')",
        (item_id,),
    )
    t = bg.create_task(store_fixture, {
        "item_id": item_id,
        "artifact_kind": "keyframe",
        "artifact_seq": 1,
        "narration": "Test shot.",
        "must_show": ["station"],
    }, "auto")
    tid = t["task_id"]

    # generator=None nhung keyframe_uploaded_by='muse-05' -> muse-05 khong duoc nhan hay tu cham
    assert bg.next_task(store_fixture, "muse-05")["task"] is None
    with pytest.raises(bg.GateError) as err:
        bg.submit_score(store_fixture, tid, "muse-05", {
            "fidelity": 25, "specificity": 25, "continuity": 20, "readability": 15, "craft": 15,
            "evidence": "self test blocked",
        })
    assert err.value.code == "self_judge_forbidden"

    # muse-01 (duy nhat 1 judge hop le online) cham pass va task da gia > 30m -> tu chot voi 1 phieu
    bg.submit_score(store_fixture, tid, "muse-01", {
        "fidelity": 24, "specificity": 19, "continuity": 19, "readability": 15, "craft": 15,
        "evidence": "station verified clearly",
    })
    now_ts = time.time()
    store_fixture.execute("UPDATE blind_gate_tasks SET created_at=? WHERE task_id=?", (now_ts - 2400, tid))
    store_fixture.execute("INSERT OR REPLACE INTO muse_presence VALUES ('muse-05','idle',NULL,NULL,NULL,?)", (now_ts,))
    store_fixture.execute("INSERT OR REPLACE INTO muse_presence VALUES ('muse-01','idle',NULL,NULL,NULL,?)", (now_ts,))
    settled = bg.settle_stale_open_tasks(store_fixture)
    assert settled == 1
    assert store_fixture.query_one("SELECT status, final_verdict FROM blind_gate_tasks WHERE task_id=?", (tid,))["final_verdict"] == "pass"
