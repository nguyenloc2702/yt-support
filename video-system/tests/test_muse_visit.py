"""`/muse/visit` — cửa "tôi tới rồi, có gì cho tôi không?".

Hai tính chất phải khoá, vì cả hai đều là lỗi đã xảy ra thật trên prod:

1. **Visit không claim.** Nếu nó claim, một agent ghé xem rồi đi sẽ giữ một
   signal 15 phút và làm nó biến khỏi hàng đợi của 53 con còn lại.
2. **Visit không nhả claim.** Nếu nó nhả (vì mặc định `idle`), một con đang làm
   dở mà gọi visit sẽ mất việc giữa tay.

Test ở đây gọi cả tầng service (hợp đồng dữ liệu) và tầng HTTP (nối dây).
"""
from __future__ import annotations

import time
import uuid

import pytest

from backend.app import service_muse_visit as visit


def _signal(store, sig_id=None, *, status="new", claimed_by=None, lease=None,
            priority=1.5, title="Signal test"):
    sig_id = sig_id or f"sig_{uuid.uuid4().hex[:8]}"
    store.execute(
        "INSERT INTO topic_signals (id, source_kind, source_name, title, title_norm,"
        " url, style_profile, status, claimed_by, claim_lease_until, created_at,"
        " updated_at, priority_score) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (sig_id, "rss", "test", title, title.lower(), "https://example.test/x",
         "3d_exploded", status, claimed_by, lease, time.time(), time.time(), priority),
    )
    return sig_id


@pytest.fixture()
def clean_work(store_fixture):
    """Xoá mọi nguồn việc trước/sau — store dùng chung cả file test."""
    def wipe():
        for sql in ("DELETE FROM topic_signals", "DELETE FROM script_factory_jobs"):
            try:
                store_fixture.execute(sql)
            except Exception:  # noqa: BLE001 — bảng chưa có ở lần đầu
                pass
    wipe()
    yield store_fixture
    wipe()


def _muse(store_fixture, monkeypatch, *, ack=True):
    """Identity thật + key gọi được API, giống `test_muse_ops_api`."""
    import os

    from backend.app.main import auth

    name = f"muse-visit-{uuid.uuid4().hex[:6]}"
    store_fixture.execute(
        "INSERT INTO muse_identities (id,name,code_hash,scope,active,created_at) "
        "VALUES (?,?,?,?,1,?)",
        (f"mus_{uuid.uuid4().hex[:8]}", name, uuid.uuid4().hex, "ingest", 1.0),
    )
    monkeypatch.setenv("VIDEO_API_KEYS",
                       f"{os.environ.get('VIDEO_API_KEYS', '')},{name}:ingest")
    monkeypatch.setitem(auth.keys, name, "ingest")
    if ack:
        from backend.app import service_preflight as pf
        pf.ack(store_fixture, name, dict(pf.REQUIRED))
    return name


# --------------------------------------------------------------------------- #
# service
# --------------------------------------------------------------------------- #
def test_signal_work_shows_up_and_is_not_claimed(clean_work, store_fixture):
    ids = [_signal(clean_work, title=f"Signal {i}") for i in range(3)]

    snap = visit.snapshot(store_fixture, "muse-x")

    assert snap["verdict"] == "work_available"
    assert snap["next_action"]["kind"] == "signal_pitch"
    assert snap["next_action"]["take"] == "GET /api/v1/work/next"
    assert snap["available_total"] >= 3
    # Không claim: signal vẫn không có chủ sau khi visit.
    for sig_id in ids:
        row = store_fixture.query_one(
            "SELECT claimed_by, claim_lease_until FROM topic_signals WHERE id=?", (sig_id,))
        assert row["claimed_by"] is None
        assert row["claim_lease_until"] is None


def test_holding_live_lease_wins_over_available_work(clean_work, store_fixture):
    """Đang ôm việc thì lời khuyên phải là "nộp đi", không phải "xin thêm"."""
    now = time.time()
    held = _signal(clean_work, claimed_by="muse-y", lease=now + 600)
    _signal(clean_work, title="Còn trống")

    snap = visit.snapshot(store_fixture, "muse-y", t=now)

    assert snap["verdict"] == "you_are_holding"
    assert snap["holdings"]["signals"] == 1
    assert "nộp" in snap["advice"]
    # Lease còn nguyên — visit không được đụng vào.
    row = store_fixture.query_one(
        "SELECT claimed_by, claim_lease_until FROM topic_signals WHERE id=?", (held,))
    assert row["claimed_by"] == "muse-y"
    assert row["claim_lease_until"] == pytest.approx(now + 600)


def test_expired_lease_counts_as_available_not_held(clean_work, store_fixture):
    """Lease chết là việc của cả đội, không phải "đang giữ" của một con."""
    now = time.time()
    _signal(clean_work, claimed_by="muse-z", lease=now - 60)

    snap = visit.snapshot(store_fixture, "muse-z", t=now)

    assert snap["holdings"]["signals"] == 0
    assert snap["verdict"] == "work_available"
    assert snap["next_action"]["kind"] == "signal_pitch"


def test_empty_queue_says_so_instead_of_spinning(clean_work, store_fixture):
    snap = visit.snapshot(store_fixture, "muse-x")

    assert snap["verdict"] == "queue_empty"
    assert snap["next_action"] is None
    assert snap["available_total"] == 0
    assert "idle" in snap["advice"]


def test_sources_keep_dispatch_order(clean_work, store_fixture):
    """Thứ tự phải khớp `/work/next`; lệch là visit hứa sai loại việc."""
    kinds = [s["kind"] for s in visit.snapshot(store_fixture, "muse-x")["sources"]]
    assert kinds == [
        "blind_gate", "shadow_prompt_review", "shot_draw", "shot_review",
        "script_critique", "script_revision", "script_write", "script_research",
        "signal_pitch",
    ]


def test_shot_draw_reports_its_own_reason_not_no_work(
        clean_work, store_fixture, monkeypatch):
    """`shot_draw` có việc thì reason KHÔNG được là `no_work`.

    Bản cũ viết `"no_work" if not draw else "no_work"` — hai nhánh cùng một
    chuỗi. Hệ quả thật: pilot ISS có 5 shot chờ prompt, `available=5`, mà
    `reason=no_work` nằm ngay cạnh; muse đọc xong kết luận "hết việc" và dừng.
    """
    monkeypatch.setattr(visit, "_shot_work", lambda store: ("itm_x", 5, 0))
    monkeypatch.setattr(visit, "_thumbnail_missing", lambda store, item_id: False)
    monkeypatch.setattr(visit, "_active_item", lambda store: "itm_x")

    snap = visit.snapshot(store_fixture, "muse-x")
    draw = next(s for s in snap["sources"] if s["kind"] == "shot_draw")

    assert draw["available"] == 5
    assert draw["reason"] == "shot_draw"
    assert snap["verdict"] == "work_available"


def test_shot_draw_says_no_work_when_there_is_none(clean_work, store_fixture):
    draw = next(s for s in visit.snapshot(store_fixture, "muse-x")["sources"]
                if s["kind"] == "shot_draw")
    assert draw["available"] == 0
    assert draw["reason"] == "no_work"


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
def test_post_visit_writes_presence_and_infers_working(
        client, clean_work, store_fixture, monkeypatch):
    now = time.time()
    name = _muse(store_fixture, monkeypatch)
    _signal(clean_work, claimed_by=name, lease=now + 600)

    r = client.post("/api/v1/muse/visit", json={}, headers={"Authorization": f"Bearer {name}"})

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["presence"]["state"] == "working", body["presence"]
    assert body["presence"]["identity"] == name
    assert body["holdings"]["signals"] == 1
    row = store_fixture.query_one(
        "SELECT state FROM muse_presence WHERE identity=?", (name,))
    assert row["state"] == "working"


def test_post_visit_does_not_release_claims(
        client, clean_work, store_fixture, monkeypatch):
    """Lỗi cũ: visit mặc định `idle` → heartbeat nhả claim → mất việc giữa tay."""
    now = time.time()
    name = _muse(store_fixture, monkeypatch)
    held = _signal(clean_work, claimed_by=name, lease=now + 600)

    r = client.post("/api/v1/muse/visit", json={}, headers={"Authorization": f"Bearer {name}"})
    assert r.status_code == 200, r.text

    row = store_fixture.query_one(
        "SELECT claimed_by, claim_lease_until FROM topic_signals WHERE id=?", (held,))
    assert row["claimed_by"] == name
    assert row["claim_lease_until"] == pytest.approx(now + 600)


def test_post_visit_blocks_before_preflight(
        client, clean_work, store_fixture, monkeypatch):
    name = _muse(store_fixture, monkeypatch, ack=False)
    _signal(clean_work)

    r = client.post("/api/v1/muse/visit", json={}, headers={"Authorization": f"Bearer {name}"})

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["verdict"] == "blocked_by_preflight"
    assert body["blockers"] == ["preflight_required"]
    assert body["next_action"]["kind"] == "preflight"
    assert body["next_action"]["take"] == "POST /api/v1/muse/preflight"


def test_get_visit_is_read_only(client, clean_work, store_fixture, monkeypatch):
    """GET không ghi presence — dùng cho dashboard, không được tạo tín hiệu sống giả."""
    name = _muse(store_fixture, monkeypatch)
    _signal(clean_work)

    r = client.get("/api/v1/muse/visit", headers={"Authorization": f"Bearer {name}"})

    assert r.status_code == 200, r.text
    assert r.json()["next_action"]["kind"] == "signal_pitch"
    assert store_fixture.query_one(
        "SELECT 1 FROM muse_presence WHERE identity=?", (name,)) is None


# --------------------------------------------------------------------------- #
# Nhận việc cũng là báo danh
# --------------------------------------------------------------------------- #
def test_work_next_records_presence_when_it_hands_out_work(
        client, clean_work, store_fixture, monkeypatch):
    """Lỗi đo được trên prod: 9 request `work/next`/10 phút mà bảng báo 0 con sống.

    `work/next` là cửa muse thật sự đi qua; không ghi presence ở đó thì
    dashboard chỉ đúng với ai tự nguyện gọi heartbeat — tức là gần như không ai.
    """
    name = _muse(store_fixture, monkeypatch)
    _signal(clean_work, title="Signal cho presence")

    r = client.get("/api/v1/work/next", headers={"Authorization": f"Bearer {name}"})

    assert r.status_code == 200, r.text
    assert r.json()["reason"] == "signal_pitch"
    row = store_fixture.query_one(
        "SELECT state, note FROM muse_presence WHERE identity=?", (name,))
    assert row is not None, "nhận việc mà không có dòng presence"
    assert row["state"] == "working"
    assert "signal_pitch" in row["note"]


def test_work_next_marks_idle_when_queue_is_empty(
        client, clean_work, store_fixture, monkeypatch):
    name = _muse(store_fixture, monkeypatch)

    r = client.get("/api/v1/work/next", headers={"Authorization": f"Bearer {name}"})

    assert r.status_code == 200, r.text
    assert r.json()["reason"] == "no_work"
    row = store_fixture.query_one(
        "SELECT state FROM muse_presence WHERE identity=?", (name,))
    assert row["state"] == "idle"


def test_work_next_leaves_non_muse_callers_alone(
        client, clean_work, store_fixture, ingest):
    """Key owner/legacy không có dòng trong `muse_identities` → không ghi rác."""
    _signal(clean_work)

    r = client.get("/api/v1/work/next", headers=ingest)

    assert r.status_code == 200, r.text
    assert store_fixture.query_one(
        "SELECT 1 FROM muse_presence WHERE identity='test-ingest'") is None


# --------------------------------------------------------------------------- #
# Khoá Nhà Máy Kịch Bản khi job đang bật còn shot chưa xong
# --------------------------------------------------------------------------- #
def _prod_item_with_red_shot(store, make_item_fn, *, title="prod-first",
                             board_status="red", video_hash="vh1"):
    from backend.app import service_production_queue as q

    item_id = make_item_fn(title)
    now = time.time()
    store.execute(
        "INSERT OR REPLACE INTO shots (id,item_id,index_num,status,board_status,"
        "video_hash,prompt_status,keyframe_status,held_reason,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (f"sh_{item_id}_1", item_id, 1, "pending", board_status, video_hash,
         "needs_owner", "approved", "HUMAN_REJECT", now),
    )
    q.set_enabled(store, item_id, True, "test", force=True)
    return item_id, q


def test_visit_locks_factory_sources_while_active_job_has_open_shot(
        clean_work, store_fixture, make_item_fn):
    """Job đang bật còn shot đỏ ⇒ visit không được mời muse đi viết đề xuất.

    Đo trên prod 2026-12-17: shot 2 kẹt HUMAN_REJECT, muse-04 ngồi
    `long_proposal_review`, muse-06 giữ `signal_pitch` — visit vẫn báo có
    signal_pitch trong khi job đang chờ gỡ.
    """
    item_id, q = _prod_item_with_red_shot(clean_work, make_item_fn)
    _signal(clean_work, title="Signal bị khoá")
    try:
        snap = visit.snapshot(store_fixture, "muse-z")
        src = {s["kind"]: s for s in snap["sources"]}
        assert src["signal_pitch"]["available"] == 0
        assert src["signal_pitch"]["gated_by"] == "production_first"
        assert snap["production_first"] is True

        clean_work.execute(
            "UPDATE shots SET board_status='green', video_hash='vh1' WHERE item_id=?",
            (item_id,))
        snap2 = visit.snapshot(store_fixture, "muse-z")
        src2 = {s["kind"]: s for s in snap2["sources"]}
        assert src2["signal_pitch"]["available"] == 1
        assert src2["signal_pitch"]["gated_by"] is None
        assert snap2["production_first"] is False
    finally:
        q.set_enabled(store_fixture, item_id, False, "test")


def test_work_next_does_not_hand_out_proposals_while_active_job_has_open_shot(
        client, clean_work, store_fixture, make_item_fn, monkeypatch):
    """`work/next` cũng phải khoá: muse đi cửa này chứ không đi /muse-proposals/next."""
    from backend.app import main as main_mod

    name = _muse(store_fixture, monkeypatch)
    item_id, q = _prod_item_with_red_shot(clean_work, make_item_fn, title="work-next-lock")
    clean_work.execute(
        "INSERT OR REPLACE INTO todo_images (id,item_id,kind,seq_num,image_asset_id) "
        "VALUES (?,?,'thumbnail',1,'ast_thumb')", (f"img_{item_id}", item_id))
    _signal(clean_work, title="Signal bị khoá")
    headers = {"Authorization": f"Bearer {name}"}
    try:
        r = client.get("/api/v1/work/next", headers=headers)
        assert r.status_code == 200, r.text
        assert r.json()["reason"] != "signal_pitch"

        # Gỡ khoá (giả lập job đã xanh hết) ⇒ signal_pitch lộ ra như cũ.
        monkeypatch.setattr(main_mod, "_active_item_has_shot_work", lambda: False)
        r2 = client.get("/api/v1/work/next", headers=headers)
        assert r2.status_code == 200, r2.text
        assert r2.json()["reason"] == "signal_pitch"
    finally:
        q.set_enabled(store_fixture, item_id, False, "test")


def test_proposal_endpoints_return_409_while_active_job_has_open_shot(
        client, clean_work, store_fixture, make_item_fn, monkeypatch):
    """Khoá cả đường ghi: POST /muse-proposals và POST .../reviews trả 409.

    Sau khi chỉ khoá phát việc, muse-06 vẫn gọi thẳng POST /muse-proposals rồi
    tự liệt kê đề xuất under_review để chấm (đo prod 2026-12-17 08:05).
    """
    name = _muse(store_fixture, monkeypatch)
    item_id, q = _prod_item_with_red_shot(clean_work, make_item_fn, title="prop-lock")
    headers = {"Authorization": f"Bearer {name}"}
    try:
        r = client.post("/api/v1/muse-proposals", headers=headers, json={})
        assert r.status_code == 409, r.text
        assert r.json()["code"] == "production_first"

        r2 = client.post("/api/v1/muse-proposals/prop_x/reviews", headers=headers, json={})
        assert r2.status_code == 409, r2.text
        assert r2.json()["code"] == "production_first"

        # Không còn job mở ⇒ hết khoá (rơi xuống validate body như bình thường).
        store_fixture.execute(
            "UPDATE shots SET board_status='green', video_hash='vh1' WHERE item_id=?",
            (item_id,))
        r3 = client.post("/api/v1/muse-proposals", headers=headers, json={})
        assert r3.status_code != 409, r3.text
    finally:
        q.set_enabled(store_fixture, item_id, False, "test")
