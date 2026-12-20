"""Tests — Daily Proposal Supply Phase 0 (không gọi mạng thật).

Mọi HTTP được inject/mock: `verify_url` monkeypatch, `service_heat.refresh_heat`
thay bằng fake set heat_score cố định. DB là SQLiteStore tạm trong tmp_path.
"""
from __future__ import annotations

import json
import time

import pytest

from backend.app import service_daily_supply as ds
from backend.app import service_heat
from backend.app import service_proposals as prop_mod
from backend.app import service_script_factory as sf
from backend.app.store import SQLiteStore


@pytest.fixture()
def store(tmp_path):
    st = SQLiteStore(tmp_path / "daily.db")
    sf.ensure(st)
    return st


@pytest.fixture()
def svc(store):
    return prop_mod.ProposalService(store)


@pytest.fixture(autouse=True)
def _fast_daily(monkeypatch):
    """Tắt cooldown scout và xoá env daily để test tự bật khi cần."""
    monkeypatch.setenv("VIDEO_PROPOSAL_SCOUT_COOLDOWN_SEC", "0")
    for name in (
        "VIDEO_DAILY_SUPPLY",
        "VIDEO_DAILY_SUPPLY_QUOTA",
        "VIDEO_DAILY_SUPPLY_TARGET",
        "VIDEO_DAILY_SUPPLY_VERIFY_URL",
        "VIDEO_DAILY_SUPPLY_SCHEDULER",
        "VIDEO_PROPOSAL_EXPIRE_HOURS",
    ):
        monkeypatch.delenv(name, raising=False)


def _enable(monkeypatch, *, quota: int | None = None, target: int | None = None) -> None:
    monkeypatch.setenv("VIDEO_DAILY_SUPPLY", "1")
    if quota is not None:
        monkeypatch.setenv("VIDEO_DAILY_SUPPLY_QUOTA", str(quota))
    if target is not None:
        monkeypatch.setenv("VIDEO_DAILY_SUPPLY_TARGET", str(target))


def _fake_heat(monkeypatch, score: float = 60.0, breakdown: dict | None = None) -> list[str]:
    """Thay refresh_heat: ghi heat_score/heat_json vào signal, không gọi mạng."""
    bd = breakdown or {
        "yt_outlier": {"points": 40},
        "hn": {"points": 20},
        "news": {"points": 0},
        "freshness": {"points": 0},
        "errors": {},
    }
    calls: list[str] = []

    def fake_refresh(store, signal_id, *, force=False, cfg=None, fetchers=None, now=None):
        calls.append(signal_id)
        heat = {
            "score": float(score),
            "tier": service_heat.heat_tier(float(score)),
            "breakdown": bd,
            "checked_at": time.time(),
            "sources": ["hn_algolia"],
        }
        store.execute(
            "UPDATE topic_signals SET heat_score=?, heat_json=?, heat_checked_at=? WHERE id=?",
            (float(score), json.dumps(heat), heat["checked_at"], signal_id),
        )
        return heat

    monkeypatch.setattr(service_heat, "refresh_heat", fake_refresh)
    return calls


def _evidence_body(
    title: str = "NASA ISS Deorbit Story",
    *,
    url: str = "https://example.com/news",
    source_name: str = "Hacker News",
    observed: dict | None = None,
    **over,
) -> dict:
    body = {
        "title": title,
        "hook": "A hook about the paradox.",
        "mode": "news",
        "lang": "en",
        "target_seconds": 60,
        "source_note": "note",
        "evidence": {
            "source_url": url,
            "source_name": source_name,
            "observed": observed if observed is not None else {"points": 412, "comments": 148},
            "observed_at": "2026-12-20T08:10:00+07:00",
        },
    }
    body.update(over)
    return body


# --------------------------------------------------------------------------- #
# 1. Evidence hợp lệ → signal muse_scout + proposal + heat snapshot
# --------------------------------------------------------------------------- #

def test_evidence_creates_muse_signal_and_proposal(store, svc, monkeypatch):
    _enable(monkeypatch)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    day = ds.local_day()

    out = svc.create_proposal("muse-01", _evidence_body())
    assert out["deduped"] is False
    p = out["proposal"]
    assert p["origin"] == "muse_scout"
    assert p["supply_day"] == day
    assert p["heat_score"] == 60.0
    assert p["status"] == "proposed"
    assert p["expire_at"] is None and p["delivered_at"] is None

    sig = store.query_one("SELECT * FROM topic_signals WHERE id=?", (p["signal_id"],))
    assert sig["origin"] == "muse_scout" and sig["submitted_by"] == "muse-01"
    assert sig["source_kind"] == "muse_scout" and sig["source_name"] == "muse-01"
    assert sig["status"] == "proposed" and sig["proposal_id"] == p["id"]
    assert sig["heat_score"] == 60.0
    metrics = json.loads(sig["metrics_json"])
    assert metrics["muse_claimed"] == {"points": 412, "comments": 148}
    assert metrics["claimed_by"] == "muse-01"
    assert metrics["observed_at"] == "2026-12-20T08:10:00+07:00"

    # Proposal radar (không evidence) giữ origin mặc định và không bị gắn supply_day.
    radar = svc.create_proposal("muse-02", {
        "title": "Radar topic", "hook": "Hook radar", "mode": "news",
        "lang": "en", "target_seconds": 60,
    })
    assert radar["proposal"]["origin"] == "radar"
    assert radar["proposal"]["supply_day"] is None
    assert radar["proposal"]["heat_score"] == 0.0


def test_create_muse_signal_reuses_existing_new_signal(store, monkeypatch):
    _enable(monkeypatch)
    _fake_heat(monkeypatch, 70.0)
    sig = sf.ingest_signals(store, [{
        "source_kind": "primary_feed",
        "source_name": "NASA",
        "title": "Reusable Signal Title",
        "url": "https://nasa.gov/reuse",
        "style_profile": "3d_exploded",
    }])["signals"][0]
    res = ds.create_muse_signal(
        store, caller="muse-01", title="Reusable Signal Title",
        source_url="https://nasa.gov/reuse", source_name="NASA",
    )
    assert res["reused"] is True
    assert res["signal"]["id"] == sig["id"]
    assert res["heat"]["score"] == 70.0
    assert store.query_one("SELECT COUNT(*) c FROM topic_signals")["c"] == 1


def test_create_muse_signal_heat_failure_is_best_effort(store, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("heat down")

    monkeypatch.setattr(service_heat, "refresh_heat", boom)
    res = ds.create_muse_signal(
        store, caller="muse-01", title="Heat fail topic",
        source_url="https://example.com/hf", source_name="HN",
    )
    assert res["reused"] is False and res["heat"] is None
    assert res["signal"]["status"] == "new"
    assert res["signal"]["origin"] == "muse_scout"


# --------------------------------------------------------------------------- #
# 2. Quota
# --------------------------------------------------------------------------- #

def test_quota_per_muse_and_429(store, svc, monkeypatch):
    _enable(monkeypatch, quota=2)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)

    svc.create_proposal("muse-01", _evidence_body("Quota topic one", url="https://example.com/q1"))
    svc.create_proposal("muse-01", _evidence_body("Quota topic two", url="https://example.com/q2"))
    assert ds.quota_used(store, "muse-01") == 2
    assert ds.quota_used(store, "muse-02") == 0

    with pytest.raises(prop_mod.ProposalError) as e:
        svc.create_proposal("muse-01", _evidence_body("Quota topic three", url="https://example.com/q3"))
    assert e.value.status_code == 429
    assert e.value.code == "daily_quota_exceeded"

    # Muse khác có quota riêng, không bị tính chung.
    ok = svc.create_proposal("muse-02", _evidence_body("Quota topic four", url="https://example.com/q4"))
    assert ok["deduped"] is False
    assert ds.quota_used(store, "muse-02") == 1
    # Ngày khác không tính vào hôm nay.
    assert ds.quota_used(store, "muse-01", day="2020-01-01") == 0


# --------------------------------------------------------------------------- #
# 3. Scout allow-list
# --------------------------------------------------------------------------- #

def test_non_scout_rejected(store, svc, monkeypatch):
    _enable(monkeypatch)
    _fake_heat(monkeypatch)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    with pytest.raises(prop_mod.ProposalError) as e:
        svc.create_proposal("muse-99", _evidence_body("Not scout topic"))
    assert e.value.status_code == 403
    assert e.value.code == "not_a_scout"


# --------------------------------------------------------------------------- #
# 4. Evidence thiếu/sai
# --------------------------------------------------------------------------- #

def test_evidence_validation_errors(store, svc, monkeypatch):
    _enable(monkeypatch)
    _fake_heat(monkeypatch)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)

    b = _evidence_body("Missing url topic")
    del b["evidence"]["source_url"]
    with pytest.raises(prop_mod.ProposalError) as e:
        svc.create_proposal("muse-01", b)
    assert e.value.status_code == 422 and e.value.code == "evidence_invalid"

    with pytest.raises(prop_mod.ProposalError) as e:
        svc.create_proposal("muse-01", _evidence_body("Ftp topic", url="ftp://example.com/x"))
    assert e.value.status_code == 422 and e.value.code == "evidence_invalid"

    b2 = _evidence_body("Missing name topic")
    b2["evidence"]["source_name"] = "  "
    with pytest.raises(prop_mod.ProposalError) as e:
        svc.create_proposal("muse-01", b2)
    assert e.value.status_code == 422 and e.value.code == "evidence_invalid"

    b3 = _evidence_body("Bad observed topic")
    b3["evidence"]["observed"] = [1, 2]
    with pytest.raises(prop_mod.ProposalError) as e:
        svc.create_proposal("muse-01", b3)
    assert e.value.code == "evidence_invalid"

    b4 = _evidence_body("Bad extra topic")
    b4["evidence"]["extra_sources"] = [{"source_url": "notaurl", "source_name": "X"}]
    with pytest.raises(prop_mod.ProposalError) as e:
        svc.create_proposal("muse-01", b4)
    assert e.value.code == "evidence_invalid"

    with pytest.raises(prop_mod.ProposalError) as e:
        svc.create_proposal("muse-01", _evidence_body("Bad evidence type", evidence=["x"]))
    assert e.value.status_code == 422 and e.value.code == "evidence_invalid"

    # verify_url False → evidence_unverifiable
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: False)
    with pytest.raises(prop_mod.ProposalError) as e:
        svc.create_proposal("muse-01", _evidence_body("Unverifiable topic"))
    assert e.value.status_code == 422 and e.value.code == "evidence_unverifiable"


# --------------------------------------------------------------------------- #
# 5. Tắt tính năng
# --------------------------------------------------------------------------- #

def test_disabled_feature(store, svc):
    with pytest.raises(prop_mod.ProposalError) as e:
        svc.create_proposal("muse-01", _evidence_body("Disabled topic"))
    assert e.value.status_code == 409 and e.value.code == "daily_supply_disabled"

    with pytest.raises(ds.DailySupplyError) as e2:
        ds.muse_brief(store, "muse-01")
    assert e2.value.status_code == 409 and e2.value.code == "daily_supply_disabled"

    # Proposal radar không evidence vẫn chạy như cũ khi tắt.
    out = svc.create_proposal("muse-01", {
        "title": "Radar still works", "hook": "Hook", "mode": "news",
        "lang": "en", "target_seconds": 60,
    })
    assert out["deduped"] is False


# --------------------------------------------------------------------------- #
# 6. Dedupe 72h không tiêu quota
# --------------------------------------------------------------------------- #

def test_dedupe_does_not_consume_quota(store, svc, monkeypatch):
    _enable(monkeypatch, quota=2)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)

    first = svc.create_proposal(
        "muse-01", _evidence_body("Duplicate Daily Topic", url="https://example.com/dup1")
    )
    pid = first["proposal"]["id"]
    sig_count_before = store.query_one("SELECT COUNT(*) c FROM topic_signals")["c"]

    again = svc.create_proposal(
        "muse-02", _evidence_body("Duplicate Daily Topic", url="https://example.com/dup2")
    )
    assert again["deduped"] is True and again["proposal_id"] == pid
    assert again["signals"] == 2
    assert store.query_one("SELECT COUNT(*) c FROM muse_proposals")["c"] == 1
    assert store.query_one("SELECT COUNT(*) c FROM topic_signals")["c"] == sig_count_before
    assert ds.quota_used(store, "muse-01") == 1
    assert ds.quota_used(store, "muse-02") == 0


# --------------------------------------------------------------------------- #
# 7. Muse brief
# --------------------------------------------------------------------------- #

def test_muse_brief_fields_and_cutoff(store, svc, monkeypatch):
    _enable(monkeypatch, quota=2, target=6)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    svc.create_proposal("muse-01", _evidence_body("Brief topic one", url="https://example.com/b1"))

    day = ds.local_day()
    tz = ds.load_daily_config()["timezone"]
    open_now = ds._at_time(day, "09:00", tz)
    brief = ds.muse_brief(store, "muse-01", now=open_now)
    assert brief["enabled"] is True
    assert brief["day"] == day
    assert brief["status"] == "open"
    assert brief["quota_per_muse"] == 2
    assert brief["quota_used_today"] == 1
    assert brief["quota_left"] == 1
    assert brief["cutoff_at"] == "17:00" and brief["deliver_at"] == "20:00"
    assert brief["cutoff_ts"] == ds._at_time(day, "17:00", tz)
    assert brief["deliver_ts"] == ds._at_time(day, "20:00", tz)
    assert brief["hot_so_far"] == 1
    assert brief["target_per_day"] == 6
    assert brief["submitted_today"] == 1
    assert brief["is_scout"] is True
    assert brief["brief_md"]
    assert isinstance(brief["sources_hint"], list) and brief["sources_hint"]
    assert brief["evidence_required"] == ds.DEFAULT_EVIDENCE_REQUIRED
    assert ds.muse_brief(store, "muse-99", now=open_now)["is_scout"] is False

    cutoff_now = ds._at_time(day, "18:00", tz)
    brief_cut = ds.muse_brief(store, "muse-01", now=cutoff_now)
    assert brief_cut["status"] == "cutoff"
    assert brief_cut["quota_left"] == 0


# --------------------------------------------------------------------------- #
# 8. Owner daily
# --------------------------------------------------------------------------- #

def test_owner_daily_funnel_items_sort_and_truncate(store, svc, monkeypatch):
    _enable(monkeypatch, quota=10)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    day = ds.local_day()
    pids = []
    for i in range(4):
        r = svc.create_proposal(
            "muse-01", _evidence_body(f"Owner daily topic {i}", url=f"https://example.com/o{i}")
        )
        pids.append(r["proposal"]["id"])

    now_t = time.time()
    store.execute(
        "UPDATE muse_proposals SET status='awaiting_owner', heat_score=80, avg_score=9.5, decided_at=? WHERE id=?",
        (now_t, pids[0]),
    )
    store.execute(
        "UPDATE muse_proposals SET status='awaiting_owner', heat_score=60, avg_score=9.2, decided_at=? WHERE id=?",
        (now_t, pids[1]),
    )
    store.execute(
        "UPDATE muse_proposals SET status='rejected', heat_score=10, avg_score=4.0, decided_at=? WHERE id=?",
        (now_t, pids[2]),
    )
    store.execute(
        "UPDATE muse_proposals SET status='needs_script', heat_score=70, avg_score=9.1, decided_at=? WHERE id=?",
        (now_t, pids[3]),
    )
    sig0 = store.query_one("SELECT signal_id FROM muse_proposals WHERE id=?", (pids[0],))["signal_id"]
    heat_payload = {
        "score": 80.0,
        "tier": "hot",
        "breakdown": {"yt_outlier": {"points": 40}, "hn": {"points": 20}, "errors": {}},
    }
    store.execute("UPDATE topic_signals SET heat_json=? WHERE id=?", (json.dumps(heat_payload), sig0))

    out = ds.owner_daily(store, day)
    assert out["day"] == day
    assert out["funnel"] == {
        "submitted": 4, "passed_review": 3, "hot": 3,
        "parked": 0, "rejected": 1, "approved": 1,
    }
    items = out["items"]
    assert [it["id"] for it in items] == [pids[0], pids[1]]
    assert items[0]["heat_score"] == 80.0 and items[0]["heat_tier"] == "hot"
    assert items[0]["heat_breakdown"] == heat_payload["breakdown"]
    assert items[0]["origin"] == "muse_scout" and items[0]["proposer"] == "muse-01"
    assert items[0]["decided_at"] is not None and items[0]["delivered_at"] is None

    out1 = ds.owner_daily(store, day, cfg={"enabled": True, "digest_max_items": 1})
    # Web inbox KHÔNG bị cắt theo digest_max_items (phần còn lại nằm web).
    assert len(out1["items"]) == 2 and out1["items"][0]["id"] == pids[0]
    assert "summary" in out1["items"][0]
    # Digest thì bị cắt theo digest_max_items.
    deliv = ds.deliver_daily_supply(store, day, cfg={"enabled": True, "digest_max_items": 1})
    assert len(deliv["items"]) == 1 and deliv["items"][0]["id"] == pids[0]

    for bad in ("2026-13-99", "not-a-date", ""):
        with pytest.raises(ds.DailySupplyError) as e:
            ds.owner_daily(store, bad)
        assert e.value.status_code == 422 and e.value.code == "invalid_date"


# --------------------------------------------------------------------------- #
# 9. Deliver digest + expire_at
# --------------------------------------------------------------------------- #

def test_deliver_daily_supply_sets_expire_and_is_idempotent(store, svc, monkeypatch):
    _enable(monkeypatch)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    day = ds.local_day()
    p1 = svc.create_proposal(
        "muse-01", _evidence_body("Deliver topic one", url="https://example.com/d1")
    )["proposal"]["id"]
    p2 = svc.create_proposal(
        "muse-01", _evidence_body("Deliver topic two", url="https://example.com/d2")
    )["proposal"]["id"]
    # p3 nộp trước cutoff nhưng chưa settle (còn 'proposed') tại lúc deliver đầu.
    p3 = svc.create_proposal(
        "muse-02", _evidence_body("Deliver topic three", url="https://example.com/d3")
    )["proposal"]["id"]
    now_t = time.time()
    store.execute(
        "UPDATE muse_proposals SET status='awaiting_owner', heat_score=70, avg_score=9.4, decided_at=? WHERE id=?",
        (now_t, p1),
    )
    store.execute(
        "UPDATE muse_proposals SET status='awaiting_owner', heat_score=50, avg_score=9.1, decided_at=? WHERE id=?",
        (now_t, p2),
    )

    T = time.time()
    res = ds.deliver_daily_supply(store, day, now=T)
    assert res["already_delivered"] is False
    assert res["delivered_at"] == T
    assert [it["id"] for it in res["items"]] == [p1, p2]  # sort heat desc
    assert res["digest"]["day"] == day and res["digest"]["empty"] is False
    assert res["digest"]["funnel"]["submitted"] == 3
    expire_expected = T + 12 * 3600.0
    for pid in (p1, p2):
        row = store.query_one(
            "SELECT delivered_at, expire_at FROM muse_proposals WHERE id=?", (pid,)
        )
        assert row["delivered_at"] == T
        assert row["expire_at"] == pytest.approx(expire_expected)

    day_row = store.query_one("SELECT * FROM proposal_supply_days WHERE day=?", (day,))
    assert day_row["status"] == "delivered"
    assert day_row["delivered_at"] == T
    assert day_row["submitted_n"] == 3 and day_row["passed_review_n"] == 2
    assert day_row["hot_n"] == 2 and day_row["parked_n"] == 0 and day_row["rejected_n"] == 0
    saved = json.loads(day_row["digest_json"])
    assert saved["day"] == day and len(saved["items"]) == 2

    # Gọi lại (force=False) → already_delivered, không đổi gì.
    res2 = ds.deliver_daily_supply(store, day, now=T + 500)
    assert res2["already_delivered"] is True
    assert res2["delivered_at"] == T
    row_after = store.query_one(
        "SELECT delivered_at, expire_at FROM muse_proposals WHERE id=?", (p1,)
    )
    assert row_after["delivered_at"] == T
    assert row_after["expire_at"] == pytest.approx(expire_expected)

    # p3 settle sau deliver đầu → force soạn lại digest; item cũ giữ hạn cũ.
    store.execute(
        "UPDATE muse_proposals SET status='awaiting_owner', heat_score=65, avg_score=9.0, decided_at=? WHERE id=?",
        (time.time(), p3),
    )
    T2 = T + 1000
    res3 = ds.deliver_daily_supply(store, day, now=T2, force=True)
    assert res3["already_delivered"] is False
    assert res3["delivered_at"] == T2
    assert {it["id"] for it in res3["items"]} == {p1, p2, p3}
    old_row = store.query_one(
        "SELECT delivered_at, expire_at FROM muse_proposals WHERE id=?", (p1,)
    )
    assert old_row["delivered_at"] == T
    assert old_row["expire_at"] == pytest.approx(expire_expected)
    new_row = store.query_one(
        "SELECT delivered_at, expire_at FROM muse_proposals WHERE id=?", (p3,)
    )
    assert new_row["delivered_at"] == T2
    assert new_row["expire_at"] == pytest.approx(T2 + 12 * 3600.0)

    # Ngày không có item nào → vẫn delivered với digest empty.
    empty_res = ds.deliver_daily_supply(store, "2020-01-01", now=T)
    assert empty_res["digest"]["empty"] is True and empty_res["items"] == []


# --------------------------------------------------------------------------- #
# 10. expire_stale
# --------------------------------------------------------------------------- #

def test_expire_stale_respects_daily_expire_rules(store, svc, monkeypatch):
    _enable(monkeypatch, quota=10)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    t = time.time()

    # (a) radar awaiting_owner quá 13h → expired như cũ
    radar = svc.create_proposal("muse-01", {
        "title": "Radar expire topic", "hook": "Hook", "mode": "news",
        "lang": "en", "target_seconds": 60,
    })["proposal"]["id"]
    store.execute(
        "UPDATE muse_proposals SET status='awaiting_owner', decided_at=?, "
        "supply_day=NULL, expire_at=NULL, delivered_at=NULL WHERE id=?",
        (t - 13 * 3600, radar),
    )

    # (b) daily chưa giao (expire_at NULL) decided_at -20h → KHÔNG expire
    daily_undelivered = svc.create_proposal(
        "muse-01", _evidence_body("Daily undelivered topic", url="https://example.com/e1")
    )["proposal"]["id"]
    store.execute(
        "UPDATE muse_proposals SET status='awaiting_owner', decided_at=?, "
        "expire_at=NULL, delivered_at=NULL WHERE id=?",
        (t - 20 * 3600, daily_undelivered),
    )

    # (c) daily đã giao, expire_at tương lai → không expire
    daily_future = svc.create_proposal(
        "muse-01", _evidence_body("Daily future topic", url="https://example.com/e2")
    )["proposal"]["id"]
    store.execute(
        "UPDATE muse_proposals SET status='awaiting_owner', decided_at=?, "
        "delivered_at=?, expire_at=? WHERE id=?",
        (t - 20 * 3600, t - 3600, t + 12 * 3600, daily_future),
    )

    # (d) daily expire_at quá khứ → expire
    daily_expired = svc.create_proposal(
        "muse-01", _evidence_body("Daily expired topic", url="https://example.com/e3")
    )["proposal"]["id"]
    store.execute(
        "UPDATE muse_proposals SET status='awaiting_owner', decided_at=?, "
        "delivered_at=?, expire_at=? WHERE id=?",
        (t - 30 * 3600, t - 20 * 3600, t - 1, daily_expired),
    )

    res = svc.expire_stale()
    assert res["expired"] >= 2
    assert svc.get_proposal(radar)["status"] == "expired"
    assert svc.get_proposal(daily_undelivered)["status"] == "awaiting_owner"
    assert svc.get_proposal(daily_future)["status"] == "awaiting_owner"
    assert svc.get_proposal(daily_expired)["status"] == "expired"


# --------------------------------------------------------------------------- #
# 11. _notify_owner tôn trọng notify_mode
# --------------------------------------------------------------------------- #

def test_notify_owner_respects_daily_notify_mode(store, svc, monkeypatch):
    _enable(monkeypatch)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    sent: list[str] = []
    monkeypatch.setattr(svc, "_telegram_configured", lambda: True)
    monkeypatch.setattr(
        svc, "_send_telegram", lambda text, reply_markup=None: sent.append(text)
    )
    daily_pid = svc.create_proposal(
        "muse-01", _evidence_body("Notify daily topic", url="https://example.com/n1")
    )["proposal"]["id"]
    radar_pid = svc.create_proposal("muse-01", {
        "title": "Notify radar topic", "hook": "Hook", "mode": "news",
        "lang": "en", "target_seconds": 60,
    })["proposal"]["id"]

    svc._notify_owner(daily_pid)
    assert sent == []
    svc._notify_owner(radar_pid)
    assert len(sent) == 1 and "CHỜ DUYỆT" in sent[0]

    # notify_mode instant → daily gửi tin lẻ như cũ.
    monkeypatch.setattr(
        ds, "load_daily_config", lambda *a, **k: {"enabled": True, "notify_mode": "instant"}
    )
    svc._notify_owner(daily_pid)
    assert len(sent) == 2
    # notify_mode both → vẫn gửi tin lẻ (digest gửi riêng khi deliver).
    monkeypatch.setattr(
        ds, "load_daily_config", lambda *a, **k: {"enabled": True, "notify_mode": "both"}
    )
    svc._notify_owner(daily_pid)
    assert len(sent) == 3


# --------------------------------------------------------------------------- #
# 12. next_factory_task step 4.5 daily_scout
# --------------------------------------------------------------------------- #

def test_next_factory_task_daily_scout(store, monkeypatch):
    assert sf.next_factory_task(store, "muse-01") is None  # disabled → flow cũ

    _enable(monkeypatch)
    task = sf.next_factory_task(store, "muse-01")
    assert task is not None and task["reason"] == "daily_scout"
    assert task["script_factory"]["submit_endpoint"] == "/api/v1/muse-proposals"
    assert task["script_factory"]["brief"]["is_scout"] is True

    # Không phải scout → không daily_scout
    assert sf.next_factory_task(store, "muse-99") is None

    # Hết quota → không daily_scout
    monkeypatch.setenv("VIDEO_DAILY_SUPPLY_QUOTA", "0")
    assert sf.next_factory_task(store, "muse-01") is None


def test_next_factory_task_daily_scout_stops_at_target(store, svc, monkeypatch):
    _enable(monkeypatch, target=1)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    svc.create_proposal(
        "muse-01", _evidence_body("Target filled topic", url="https://example.com/t1")
    )
    assert sf.next_factory_task(store, "muse-01") is None


# --------------------------------------------------------------------------- #
# 13. Round helpers + scheduler tick
# --------------------------------------------------------------------------- #

def test_round_helpers_and_tick(store, svc, monkeypatch):
    _enable(monkeypatch)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    day = ds.local_day()
    tz = ds.load_daily_config()["timezone"]

    row1 = ds.ensure_day(store, day)
    row2 = ds.ensure_day(store, day)
    assert row1["day"] == day and row2["day"] == day
    assert row1["status"] == "open"
    assert row1["cutoff_at"] == ds._at_time(day, "17:00", tz)
    assert row1["deliver_at"] == ds._at_time(day, "20:00", tz)
    assert row1["target_n"] == 6
    assert store.query_one(
        "SELECT COUNT(*) c FROM proposal_supply_days WHERE day=?", (day,)
    )["c"] == 1

    before = ds._tick(store, now=ds._at_time(day, "09:00", tz))
    assert before["cutoff"] is False and before["delivered"] is False
    assert before["status"] == "open"

    pid = svc.create_proposal(
        "muse-01", _evidence_body("Tick topic one", url="https://example.com/tick1")
    )["proposal"]["id"]
    store.execute(
        "UPDATE muse_proposals SET status='awaiting_owner', heat_score=60 WHERE id=?", (pid,)
    )

    after_cut = ds._tick(store, now=ds._at_time(day, "18:00", tz))
    assert after_cut["cutoff"] is True and after_cut["delivered"] is False
    assert after_cut["status"] == "cutoff"
    crow = store.query_one("SELECT * FROM proposal_supply_days WHERE day=?", (day,))
    assert crow["status"] == "cutoff"
    assert crow["submitted_n"] == 1 and crow["passed_review_n"] == 1 and crow["hot_n"] == 1

    again = ds.cutoff_day(store, day, now=ds._at_time(day, "18:30", tz))
    assert again["status"] == "cutoff"  # idempotent

    after_del = ds._tick(store, now=ds._at_time(day, "20:05", tz))
    assert after_del["delivered"] is True and after_del["status"] == "delivered"
    drow = store.query_one("SELECT * FROM proposal_supply_days WHERE day=?", (day,))
    assert drow["status"] == "delivered" and drow["digest_json"]

    again2 = ds._tick(store, now=ds._at_time(day, "21:00", tz))
    assert again2["cutoff"] is False and again2["delivered"] is False

    # Scheduler: disabled → None; enabled nhưng env tắt → None.
    monkeypatch.delenv("VIDEO_DAILY_SUPPLY", raising=False)
    assert ds.start_daily_supply_scheduler(store) is None
    monkeypatch.setenv("VIDEO_DAILY_SUPPLY", "1")
    monkeypatch.setenv("VIDEO_DAILY_SUPPLY_SCHEDULER", "0")
    assert ds.start_daily_supply_scheduler(store) is None


# --------------------------------------------------------------------------- #
# Config / time / verify_url helpers
# --------------------------------------------------------------------------- #

def test_load_daily_config_defaults_env_and_bad_env(monkeypatch):
    cfg = ds.load_daily_config(cfg={})
    assert cfg["enabled"] is False
    assert cfg["timezone"] == "Asia/Ho_Chi_Minh"
    assert cfg["open_at"] == "07:00" and cfg["cutoff_at"] == "17:00" and cfg["deliver_at"] == "20:00"
    assert cfg["quota_per_muse"] == 2 and cfg["target_per_day"] == 6
    assert cfg["digest_max_items"] == 10
    assert cfg["notify_mode"] == "daily" and cfg["notify_empty"] is True and cfg["verify_url"] is True
    assert cfg["scouts"] == ["muse-01", "muse-02", "muse-03"]
    assert cfg["evidence_required"] == ds.DEFAULT_EVIDENCE_REQUIRED

    monkeypatch.setenv("VIDEO_DAILY_SUPPLY", "true")
    monkeypatch.setenv("VIDEO_DAILY_SUPPLY_QUOTA", "3")
    monkeypatch.setenv("VIDEO_DAILY_SUPPLY_TARGET", "9")
    monkeypatch.setenv("VIDEO_DAILY_SUPPLY_VERIFY_URL", "0")
    c2 = ds.load_daily_config(cfg={})
    assert c2["enabled"] is True
    assert c2["quota_per_muse"] == 3 and c2["target_per_day"] == 9
    assert c2["verify_url"] is False

    monkeypatch.setenv("VIDEO_DAILY_SUPPLY", "maybe")
    monkeypatch.setenv("VIDEO_DAILY_SUPPLY_QUOTA", "abc")
    c3 = ds.load_daily_config(cfg={"enabled": False, "quota_per_muse": 4})
    assert c3["enabled"] is False and c3["quota_per_muse"] == 4
    assert ds.load_daily_config()["enabled"] is False  # yaml repo mặc định tắt


def test_time_helpers_timezone():
    day = "2026-12-20"
    start, end = ds.day_bounds(day, "Asia/Ho_Chi_Minh")
    assert ds.local_day(now=start, tz="Asia/Ho_Chi_Minh") == day
    assert ds.local_day(now=end - 1, tz="Asia/Ho_Chi_Minh") == day
    assert ds.local_day(now=end, tz="Asia/Ho_Chi_Minh") == "2026-12-21"
    assert end - start == 86400
    assert ds._at_time(day, "17:00", "Asia/Ho_Chi_Minh") == start + 17 * 3600
    assert ds._at_time(day, "25:99", "Asia/Ho_Chi_Minh", "07:00") == start + 7 * 3600
    with pytest.raises(ds.DailySupplyError):
        ds.day_bounds("bad-day")


def test_verify_url_head_get_fallback_without_network(monkeypatch):
    assert ds.verify_url("ftp://example.com/x") is False
    assert ds.verify_url("") is False
    assert ds.verify_url("http://") is False
    # Không gọi DNS thật trong test: coi example.com là IP công cộng.
    monkeypatch.setattr(ds, "_resolve_host_ips", lambda host, port: ["93.184.216.34"])

    calls: list[tuple[str, str]] = []

    class _Resp:
        def __init__(self, code: int, headers: dict | None = None):
            self.status_code = code
            self.headers = headers or {}

    class _Client:
        def __init__(self, *_a, **_k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def head(self, url):
            calls.append(("HEAD", url))
            return _Resp(405)

        def get(self, url):
            calls.append(("GET", url))
            return _Resp(200)

    monkeypatch.setattr(ds.httpx, "Client", lambda *a, **k: _Client())
    assert ds.verify_url("https://example.com/ok") is True
    assert calls == [
        ("HEAD", "https://example.com/ok"),
        ("GET", "https://example.com/ok"),
    ]

    calls.clear()

    class _Client2(_Client):
        def head(self, url):
            calls.append(("HEAD", url))
            return _Resp(200)

    monkeypatch.setattr(ds.httpx, "Client", lambda *a, **k: _Client2())
    assert ds.verify_url("https://example.com/ok") is True
    assert calls == [("HEAD", "https://example.com/ok")]


def test_verify_url_blocks_ssrf_and_unsafe_redirect(monkeypatch):
    """verify_url chặn localhost/IP nội bộ/metadata và redirect sang IP nội bộ."""
    for bad in (
        "http://127.0.0.1/x",
        "http://localhost:8000/",
        "http://10.0.0.5/",
        "http://192.168.1.10/",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "file:///etc/passwd",
    ):
        assert ds.verify_url(bad) is False, bad

    # Hostname phân giải ra IP nội bộ → chặn.
    monkeypatch.setattr(ds, "_resolve_host_ips", lambda host, port: ["10.1.2.3"])
    assert ds.verify_url("https://internal.example.com/") is False

    # Public IP nhưng redirect sang metadata → chặn, không fetch tiếp.
    monkeypatch.setattr(ds, "_resolve_host_ips", lambda host, port: ["93.184.216.34"])
    calls: list[str] = []

    class _Resp:
        def __init__(self, code: int, headers: dict | None = None):
            self.status_code = code
            self.headers = headers or {}

    class _Client:
        def __init__(self, *_a, **_k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def head(self, url):
            calls.append(url)
            return _Resp(302, {"location": "http://169.254.169.254/latest/meta-data"})

        def get(self, url):
            calls.append(url)
            return _Resp(200)

    monkeypatch.setattr(ds.httpx, "Client", lambda *a, **k: _Client())
    assert ds.verify_url("https://example.com/redirect") is False
    assert calls == ["https://example.com/redirect"]


def test_daily_evidence_rejected_when_round_closed(store, svc, monkeypatch):
    """Round cutoff/delivered → POST evidence mới bị từ chối 409 daily_round_closed."""
    _enable(monkeypatch)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    day = ds.local_day()
    ds.ensure_day(store, day)
    ds.cutoff_day(store, day)
    sig_before = store.query_one("SELECT COUNT(*) c FROM topic_signals")["c"]
    with pytest.raises(prop_mod.ProposalError) as e:
        svc.create_proposal(
            "muse-01", _evidence_body("Closed round topic", url="https://example.com/closed")
        )
    assert e.value.status_code == 409 and e.value.code == "daily_round_closed"
    assert store.query_one("SELECT COUNT(*) c FROM topic_signals")["c"] == sig_before
    assert store.query_one("SELECT COUNT(*) c FROM muse_proposals")["c"] == 0

    # Sau deliver cũng vậy.
    ds.deliver_daily_supply(store, day, force=True)
    with pytest.raises(prop_mod.ProposalError) as e2:
        svc.create_proposal(
            "muse-01", _evidence_body("After deliver topic", url="https://example.com/closed2")
        )
    assert e2.value.status_code == 409 and e2.value.code == "daily_round_closed"


def test_deliver_backfills_undelivered_daily_proposals(store, svc, monkeypatch):
    """Proposal daily settle sau giờ deliver ngày cũ được gom vào lần deliver kế tiếp."""
    _enable(monkeypatch)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    today = ds.local_day()
    pid = svc.create_proposal(
        "muse-01", _evidence_body("Late settled topic", url="https://example.com/late")
    )["proposal"]["id"]
    store.execute(
        "UPDATE muse_proposals SET status='awaiting_owner', supply_day='2026-12-19', "
        "decided_at=?, heat_score=70, avg_score=9.3, delivered_at=NULL, expire_at=NULL WHERE id=?",
        (time.time(), pid),
    )
    # Chưa giao thì expire_stale không đụng tới.
    svc.expire_stale()
    assert svc.get_proposal(pid)["status"] == "awaiting_owner"

    T = time.time()
    res = ds.deliver_daily_supply(store, today, now=T)
    assert [it["id"] for it in res["items"]] == [pid]
    row = store.query_one(
        "SELECT delivered_at, expire_at FROM muse_proposals WHERE id=?", (pid,)
    )
    assert row["delivered_at"] == T
    assert row["expire_at"] == pytest.approx(T + 12 * 3600.0)


def test_create_proposal_cleans_up_new_signal_on_claim_failure(store, svc, monkeypatch):
    """_claim_signal fail sau khi tạo signal mới → signal không bị mồ côi."""
    _enable(monkeypatch)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)

    def boom_claim(*_a, **_k):
        raise prop_mod.ProposalError(409, "signal taken race", "signal_taken")

    monkeypatch.setattr(svc, "_claim_signal", boom_claim)
    with pytest.raises(prop_mod.ProposalError) as e:
        svc.create_proposal(
            "muse-01", _evidence_body("Orphan topic", url="https://example.com/orphan")
        )
    assert e.value.code == "signal_taken"
    assert store.query_one("SELECT COUNT(*) c FROM topic_signals")["c"] == 0
    assert store.query_one("SELECT COUNT(*) c FROM muse_proposals")["c"] == 0


# --------------------------------------------------------------------------- #
# 14. Route smoke test (fixture client/admin/ingest của conftest)
# --------------------------------------------------------------------------- #

def test_daily_supply_routes(client, admin, ingest, monkeypatch):
    monkeypatch.delenv("VIDEO_DAILY_SUPPLY", raising=False)
    r = client.get("/api/v1/muse/daily-supply", headers=ingest)
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "daily_supply_disabled"

    monkeypatch.setenv("VIDEO_DAILY_SUPPLY", "1")
    r2 = client.get("/api/v1/muse/daily-supply", headers=ingest)
    assert r2.status_code == 200, r2.text
    body = r2.json()
    assert body["enabled"] is True
    assert body["day"] and body["status"] in {"open", "cutoff", "delivered"}

    r3 = client.get("/api/v1/owner/daily-proposals?date=2026-12-20", headers=admin)
    assert r3.status_code == 200, r3.text
    assert r3.json()["day"] == "2026-12-20"
    r4 = client.get("/api/v1/owner/daily-proposals?date=bad-date", headers=admin)
    assert r4.status_code == 422 and r4.json()["code"] == "invalid_date"
    r5 = client.get("/api/v1/owner/daily-proposals?date=2026-12-20", headers=ingest)
    assert r5.status_code == 403

    r6 = client.post("/api/v1/owner/daily-proposals/2020-01-01/deliver", headers=admin)
    assert r6.status_code == 200, r6.text
    assert r6.json()["already_delivered"] is False
    assert r6.json()["digest"]["empty"] is True
    r7 = client.post("/api/v1/owner/daily-proposals/2020-01-01/deliver", headers=admin)
    assert r7.status_code == 200 and r7.json()["already_delivered"] is True
    r7b = client.post(
        "/api/v1/owner/daily-proposals/2020-01-01/deliver?force=1", headers=admin
    )
    assert r7b.status_code == 200 and r7b.json()["already_delivered"] is False
    r8 = client.post("/api/v1/owner/daily-proposals/bad/deliver", headers=admin)
    assert r8.status_code == 422 and r8.json()["code"] == "invalid_date"


# --------------------------------------------------------------------------- #
# 15. Lead-fix regression (QA findings M2 + minor)
# --------------------------------------------------------------------------- #

def test_kill_switch_restores_notify_and_expire_for_daily_rows(store, svc, monkeypatch):
    """Tắt daily supply giữa chừng → proposal daily cũ không bị kẹt im lặng:
    gửi tin lẻ trở lại + expire theo decided_at + 12h như radar."""
    _enable(monkeypatch)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    pid = svc.create_proposal(
        "muse-01", _evidence_body("Kill switch topic", url="https://example.com/ks")
    )["proposal"]["id"]
    store.execute(
        "UPDATE muse_proposals SET status='awaiting_owner', decided_at=?, "
        "delivered_at=NULL, expire_at=NULL WHERE id=?",
        (time.time() - 13 * 3600, pid),
    )
    sent: list[str] = []
    monkeypatch.setattr(svc, "_telegram_configured", lambda: True)
    monkeypatch.setattr(
        svc, "_send_telegram", lambda text, reply_markup=None: sent.append(text)
    )
    # Đang bật: bỏ tin lẻ + miễn expire (chờ digest).
    svc._notify_owner(pid)
    assert sent == []
    svc.expire_stale()
    assert svc.get_proposal(pid)["status"] == "awaiting_owner"

    # Tắt tính năng (kill-switch): gửi tin lẻ trở lại + expire theo hạn radar.
    monkeypatch.setenv("VIDEO_DAILY_SUPPLY", "0")
    svc._notify_owner(pid)
    assert len(sent) == 1 and "CHỜ DUYỆT" in sent[0]
    svc.expire_stale()
    assert svc.get_proposal(pid)["status"] == "expired"


def test_deliver_rejects_future_day_and_scouts_empty_is_open(store, monkeypatch):
    """Không giao digest cho ngày tương lai; scouts rỗng = mọi muse ingest là scout."""
    _enable(monkeypatch)
    with pytest.raises(ds.DailySupplyError) as exc:
        ds.deliver_daily_supply(store, "2999-01-01")
    assert exc.value.status_code == 422 and exc.value.code == "future_day"

    brief = ds.muse_brief(store, "muse-99", cfg={"enabled": True, "scouts": []})
    assert brief["is_scout"] is True


def test_evidence_source_name_persisted_and_leased_signal_not_stolen(store, svc, monkeypatch):
    """source_name của evidence được lưu vào metrics_json; signal đang bị muse khác
    giữ lease không bị tái dùng (tránh giật signal)."""
    _enable(monkeypatch)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    pid = svc.create_proposal(
        "muse-01",
        _evidence_body("Lease guard topic", url="https://example.com/lease", source_name="Smithsonian"),
    )["proposal"]["id"]
    row = store.query_one(
        "SELECT s.metrics_json FROM muse_proposals p JOIN topic_signals s ON s.id=p.signal_id WHERE p.id=?",
        (pid,),
    )
    assert json.loads(row["metrics_json"])["source_name"] == "Smithsonian"

    # Signal new đang bị muse-02 giữ lease → muse-03 nộp cùng URL không được tái dùng nó.
    monkeypatch.setenv("VIDEO_DAILY_SUPPLY_QUOTA", "5")
    res = ds.create_muse_signal(
        store, caller="muse-03", title="Another angle on lease topic",
        source_url="https://example.com/leased", source_name="HN",
    )
    sid = res["signal"]["id"]
    store.execute(
        "UPDATE topic_signals SET claimed_by='muse-02', claim_lease_until=? WHERE id=?",
        (time.time() + 600, sid),
    )
    res2 = ds.create_muse_signal(
        store, caller="muse-03", title="Another angle on lease topic",
        source_url="https://example.com/leased", source_name="HN",
    )
    assert res2["reused"] is False and res2["signal"]["id"] != sid


# --------------------------------------------------------------------------- #
# Phase 2 — Telegram digest, callback pd:, supply-stats
# --------------------------------------------------------------------------- #

def _two_awaiting(store, svc, monkeypatch, day: str, T: float) -> tuple[str, str]:
    _enable(monkeypatch, quota=10)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    p1 = svc.create_proposal(
        "muse-01", _evidence_body("Digest topic one", url="https://example.com/tg1")
    )["proposal"]["id"]
    p2 = svc.create_proposal(
        "muse-02", _evidence_body("Digest topic two", url="https://example.com/tg2")
    )["proposal"]["id"]
    for pid, hs in ((p1, 70.0), (p2, 60.0)):
        store.execute(
            "UPDATE muse_proposals SET status='awaiting_owner', heat_score=?, "
            "avg_score=9.3, decided_at=?, supply_day=? WHERE id=?",
            (hs, T, day, pid),
        )
    return p1, p2


def test_deliver_sends_telegram_digest_with_pd_buttons(store, svc, monkeypatch):
    monkeypatch.setenv("VIDEO_TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("VIDEO_TELEGRAM_CHAT_ID", "999")
    day = ds.local_day()
    T = time.time()
    p1, p2 = _two_awaiting(store, svc, monkeypatch, day, T)
    sent: dict = {}

    def fake_send(text, reply_markup=None):
        sent["text"] = text
        sent["markup"] = reply_markup
        return {"message_id": 777}

    monkeypatch.setattr(ds, "_send_telegram_digest", fake_send)
    res = ds.deliver_daily_supply(store, day, now=T)

    assert res["telegram_sent"] is True
    assert res["telegram_message_id"] == 777
    assert res["telegram_error"] is None
    text = sent["text"]
    assert "Proposal hôm nay" in text
    assert "Digest topic one" in text and "Digest topic two" in text
    assert "🔥 heat 70 (hot)" in text
    assert "hết hạn" in text
    flat = [b for row in sent["markup"]["inline_keyboard"] for b in row]
    datas = [b["callback_data"] for b in flat if "callback_data" in b]
    assert f"pd:ok:{day}:{p1}" in datas and f"pd:no:{day}:{p1}" in datas
    assert f"pd:ok:{day}:{p2}" in datas and f"pd:no:{day}:{p2}" in datas
    assert any(str(b.get("url", "")).endswith("/shorts.html#mpInboxPanel") for b in flat)

    saved = json.loads(
        store.query_one("SELECT digest_json FROM proposal_supply_days WHERE day=?", (day,))["digest_json"]
    )
    assert saved["telegram_sent"] is True and saved["telegram_message_id"] == 777
    assert saved["text"] == text


def test_deliver_telegram_failure_does_not_block_web_digest(store, svc, monkeypatch):
    monkeypatch.setenv("VIDEO_TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("VIDEO_TELEGRAM_CHAT_ID", "999")
    day = ds.local_day()
    T = time.time()
    p1, _p2 = _two_awaiting(store, svc, monkeypatch, day, T)

    def boom(*_a, **_k):
        raise RuntimeError("telegram down")

    monkeypatch.setattr(ds, "_send_telegram_digest", boom)
    res = ds.deliver_daily_supply(store, day, now=T)
    assert res["telegram_sent"] is False
    assert "telegram down" in (res["telegram_error"] or "")
    assert [it["id"] for it in res["items"]] == [p1, _p2]
    row = store.query_one("SELECT status, delivered_at FROM proposal_supply_days WHERE day=?", (day,))
    assert row["status"] == "delivered" and row["delivered_at"] == T


def test_deliver_empty_day_respects_notify_empty(store, monkeypatch):
    monkeypatch.setenv("VIDEO_TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("VIDEO_TELEGRAM_CHAT_ID", "999")
    calls: list = []
    monkeypatch.setattr(ds, "_send_telegram_digest", lambda text, reply_markup=None: calls.append(text) or {"message_id": 1})
    res = ds.deliver_daily_supply(store, "2020-01-02", cfg={"enabled": True, "notify_empty": False}, now=time.time())
    assert res["items"] == [] and res["telegram_sent"] is False and calls == []
    res2 = ds.deliver_daily_supply(store, "2020-01-03", cfg={"enabled": True, "notify_empty": True}, now=time.time())
    assert res2["items"] == [] and res2["telegram_sent"] is True and len(calls) == 1
    assert "không có proposal nào đạt chuẩn" in calls[0]


def test_render_digest_after_approve_drops_processed_buttons(store, svc, monkeypatch):
    day = ds.local_day()
    T = time.time()
    p1, p2 = _two_awaiting(store, svc, monkeypatch, day, T)
    monkeypatch.setattr(ds, "_send_telegram_digest", lambda text, reply_markup=None: {"message_id": 1})
    # Không cấu hình Telegram → không gửi, vẫn lưu digest.
    monkeypatch.delenv("VIDEO_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("VIDEO_TELEGRAM_CHAT_ID", raising=False)
    ds.deliver_daily_supply(store, day, now=T)

    before = ds.render_digest_message(store, day)
    assert before["pending_ids"] == [p1, p2]

    svc.approve_proposal(p1)
    after = ds.render_digest_message(store, day)
    assert after["pending_ids"] == [p2]
    assert "✅ <b>Digest topic one</b> — đã duyệt" in after["text"]
    flat = [b for row in after["reply_markup"]["inline_keyboard"] for b in row]
    datas = [b["callback_data"] for b in flat if "callback_data" in b]
    assert datas == [f"pd:ok:{day}:{p2}", f"pd:no:{day}:{p2}"]


def test_telegram_callback_pd_ok_rerenders_digest_from_db(store, svc, monkeypatch):
    from types import SimpleNamespace

    from backend.app import service_telegram_bot as tb

    day = ds.local_day()
    T = time.time()
    p1, p2 = _two_awaiting(store, svc, monkeypatch, day, T)
    monkeypatch.delenv("VIDEO_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("VIDEO_TELEGRAM_CHAT_ID", raising=False)
    ds.deliver_daily_supply(store, day, now=T)

    calls: list[tuple[str, dict]] = []

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"ok": True, "result": {}}

    class _Client:
        def __init__(self, *_a, **_k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def post(self, url, json=None):
            calls.append((url, json or {}))
            return _Resp()

    monkeypatch.setattr(tb, "httpx", SimpleNamespace(Client=_Client))
    cb = {
        "id": "cb-1",
        "data": f"pd:ok:{day}:{p1}",
        "message": {"chat": {"id": 999}, "message_id": 55, "text": "old digest"},
    }
    tb._handle_proposal_callback("https://api.telegram.test/botX", cb, svc, lambda _t: None)

    kinds = [u.rsplit("/", 1)[-1] for u, _ in calls]
    assert "answerCallbackQuery" in kinds
    edits = [payload for u, payload in calls if u.endswith("/editMessageText")]
    assert len(edits) == 1
    edit = edits[0]
    assert edit["message_id"] == 55
    assert "Digest topic one" in edit["text"] and "đã duyệt" in edit["text"]
    flat = [b for row in edit["reply_markup"]["inline_keyboard"] for b in row]
    datas = [b["callback_data"] for b in flat if "callback_data" in b]
    assert datas == [f"pd:ok:{day}:{p2}", f"pd:no:{day}:{p2}"]
    assert svc.get_proposal(p1)["status"] == "needs_script"


def test_telegram_callback_pd_no_rejects_and_rerenders(store, svc, monkeypatch):
    from types import SimpleNamespace

    from backend.app import service_telegram_bot as tb

    day = ds.local_day()
    T = time.time()
    p1, p2 = _two_awaiting(store, svc, monkeypatch, day, T)
    monkeypatch.delenv("VIDEO_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("VIDEO_TELEGRAM_CHAT_ID", raising=False)
    ds.deliver_daily_supply(store, day, now=T)

    edits: list[dict] = []

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"ok": True, "result": {}}

    class _Client:
        def __init__(self, *_a, **_k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def post(self, url, json=None):
            if url.endswith("/editMessageText"):
                edits.append(json or {})
            return _Resp()

    monkeypatch.setattr(tb, "httpx", SimpleNamespace(Client=_Client))
    cb = {"id": "cb-2", "data": f"pd:no:{day}:{p1}",
          "message": {"chat": {"id": 999}, "message_id": 56, "text": "old"}}
    tb._handle_proposal_callback("https://api.telegram.test/botX", cb, svc, lambda _t: None)
    assert svc.get_proposal(p1)["status"] == "rejected"
    assert len(edits) == 1
    assert "đã từ chối" in edits[0]["text"]
    datas = [b["callback_data"] for row in edits[0]["reply_markup"]["inline_keyboard"] for b in row if "callback_data" in b]
    assert datas == [f"pd:ok:{day}:{p2}", f"pd:no:{day}:{p2}"]


def test_supply_stats_aggregates_by_muse(store, svc, monkeypatch):
    _enable(monkeypatch, quota=10)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    day = ds.local_day()
    ids = []
    for i, who in enumerate(("muse-01", "muse-01", "muse-02")):
        pid = svc.create_proposal(
            who, _evidence_body(f"Stats topic {i}", url=f"https://example.com/st{i}")
        )["proposal"]["id"]
        ids.append((who, pid))
    store.execute("UPDATE muse_proposals SET status='needs_script', heat_score=70 WHERE id=?", (ids[0][1],))
    store.execute("UPDATE muse_proposals SET status='rejected', heat_score=20 WHERE id=?", (ids[1][1],))
    store.execute("UPDATE muse_proposals SET status='awaiting_owner', heat_score=60 WHERE id=?", (ids[2][1],))

    stats = ds.supply_stats(store, days=7)
    assert stats["total_submitted"] == 3
    by = {m["proposer"]: m for m in stats["muses"]}
    m1 = by["muse-01"]
    assert m1["submitted"] == 2 and m1["hot"] == 1 and m1["approved"] == 1 and m1["rejected"] == 1
    assert m1["avg_heat"] == 45.0 and m1["approval_rate"] == 0.5 and m1["hot_rate"] == 0.5
    m2 = by["muse-02"]
    assert m2["submitted"] == 1 and m2["pending"] == 1 and m2["hot"] == 1


def test_daily_config_telegram_and_web_url(monkeypatch):
    monkeypatch.setenv("VIDEO_PUBLIC_BASE_URL", "https://example.test/")
    cfg = ds.load_daily_config({})
    assert cfg["telegram"] is True
    assert cfg["web_url"] == "https://example.test"
    cfg2 = ds.load_daily_config({"telegram": False, "web_url": "https://a.test"})
    assert cfg2["telegram"] is False


def test_render_digest_without_digest_json_is_not_ok(store):
    """Chưa có digest_json (hoặc hỏng) → ok=False, text=None để callback không
    ghi đè tin đang có bằng 'không có proposal nào'."""
    out = ds.render_digest_message(store, "2020-05-05")
    assert out["ok"] is False and out["text"] is None and out["reply_markup"] is None
    store.execute(
        "INSERT INTO proposal_supply_days (day, status, digest_json) VALUES (?,?,?)",
        ("2020-05-06", "delivered", "{broken"),
    )
    out2 = ds.render_digest_message(store, "2020-05-06")
    assert out2["ok"] is False and out2["text"] is None


def test_digest_escapes_html_and_caps_telegram_length(store, svc, monkeypatch):
    """Title/hook chứa HTML phải escape; 10 item title/hook dài vẫn < 4096 ký tự."""
    _enable(monkeypatch, quota=20)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    day = ds.local_day()
    ids = []
    for i in range(10):
        body = _evidence_body(
            f"<script>alert({i})</script> " + ("Long title word " * 14) + f" #{i}",
            url=f"https://example.com/long{i}",
            hook="Hook with <b>html</b> & ampersand " + ("more words " * 40),
        )
        ids.append(svc.create_proposal("muse-01", body)["proposal"]["id"])
    T = time.time()
    for pid in ids:
        store.execute(
            "UPDATE muse_proposals SET status='awaiting_owner', heat_score=60, "
            "avg_score=9.2, decided_at=? WHERE id=?",
            (T, pid),
        )
    monkeypatch.delenv("VIDEO_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("VIDEO_TELEGRAM_CHAT_ID", raising=False)
    res = ds.deliver_daily_supply(store, day, now=T)
    text = res["text"]
    assert len(text) < 4096
    assert "<script>" not in text and "&lt;script&gt;" in text
    assert "<b>html</b>" not in text and "&lt;b&gt;html&lt;/b&gt;" in text
    # Đủ 10 item nhưng phải cắt bớt hook/title; có thể kèm dòng "… (+N mục nữa".
    assert "Proposal hôm nay" in text
    flat = [b for row in res["reply_markup"]["inline_keyboard"] for b in row]
    datas = [b["callback_data"] for b in flat if "callback_data" in b]
    assert all(len(d.encode("utf-8")) <= 64 for d in datas)
    assert len(datas) % 2 == 0 and len(datas) >= 2


def test_backlog_delivered_on_later_day_renders_under_later_digest(store, svc, monkeypatch):
    """Item backlog (supply_day hôm trước) giao trong digest hôm sau → callback
    dùng ngày của digest (cb_day), không phải supply_day của item."""
    _enable(monkeypatch, quota=10)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    monkeypatch.delenv("VIDEO_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("VIDEO_TELEGRAM_CHAT_ID", raising=False)
    today = ds.local_day()
    yesterday = ds.local_day(now=time.time() - 86400)
    p_old = svc.create_proposal(
        "muse-01", _evidence_body("Backlog topic old", url="https://example.com/backlog1")
    )["proposal"]["id"]
    p_new = svc.create_proposal(
        "muse-02", _evidence_body("Backlog topic new", url="https://example.com/backlog2")
    )["proposal"]["id"]
    T = time.time()
    store.execute(
        "UPDATE muse_proposals SET status='awaiting_owner', heat_score=70, avg_score=9.2, "
        "decided_at=?, supply_day=?, delivered_at=NULL, expire_at=NULL WHERE id=?",
        (T - 86400, yesterday, p_old),
    )
    store.execute(
        "UPDATE muse_proposals SET status='awaiting_owner', heat_score=60, avg_score=9.1, "
        "decided_at=?, supply_day=? WHERE id=?",
        (T, today, p_new),
    )
    res = ds.deliver_daily_supply(store, today, now=T)
    assert {it["id"] for it in res["items"]} == {p_old, p_new}
    # Duyệt item backlog → render digest hôm nay: item mới vẫn còn nút.
    svc.approve_proposal(p_old)
    rendered = ds.render_digest_message(store, today)
    assert rendered["ok"] is True
    assert rendered["pending_ids"] == [p_new]
    assert "Backlog topic old" in rendered["text"] and "Backlog topic new" in rendered["text"]
    # Digest của ngày hôm qua không tồn tại → ok=False (không bị coi là digest rỗng).
    assert ds.render_digest_message(store, yesterday)["ok"] is False


def test_first_daily_scout_guaranteed_before_buffer_and_review(store, svc, monkeypatch):
    """Mỗi scout có ít nhất 1 suất daily_scout/ngày: ưu tiên trước buffer cap và
    trước hàng chấm; nộp 1 proposal daily xong thì hết suất bảo đảm."""
    _enable(monkeypatch)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    # Buffer đầy giả lập → nếu không có bảo đảm thì next_factory_task trả None.
    monkeypatch.setattr(sf, "_ready_buffer_count", lambda _st: 99)

    brief = ds.muse_brief(store, "muse-01")
    assert brief["submitted_by_caller_today"] == 0
    task = sf.next_factory_task(store, "muse-01")
    assert task is not None and task["reason"] == "daily_scout"
    assert task["script_factory"]["brief"]["submitted_by_caller_today"] == 0

    # Nộp 1 proposal daily → hết suất bảo đảm; buffer đầy nên không scout tiếp.
    svc.create_proposal(
        "muse-01", _evidence_body("Guaranteed daily topic", url="https://example.com/guar1")
    )
    assert ds.muse_brief(store, "muse-01")["submitted_by_caller_today"] == 1
    assert sf.first_daily_scout_task(store, "muse-01") is None
    assert sf.next_factory_task(store, "muse-01") is None

    # Scout khác chưa nộp hôm nay vẫn có suất; không phải scout thì không.
    assert sf.first_daily_scout_task(store, "muse-02")["reason"] == "daily_scout"
    assert sf.first_daily_scout_task(store, "muse-99") is None


def test_first_daily_scout_guaranteed_before_buffer_and_review(store, svc, monkeypatch):
    """Mỗi scout có ít nhất 1 suất daily_scout/ngày: ưu tiên trước buffer cap và
    trước hàng chấm; nộp 1 proposal daily xong thì hết suất bảo đảm."""
    _enable(monkeypatch)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    # Buffer đầy giả lập → nếu không có bảo đảm thì next_factory_task trả None.
    monkeypatch.setattr(sf, "_ready_buffer_count", lambda _st: 99)

    brief = ds.muse_brief(store, "muse-01")
    assert brief["submitted_by_caller_today"] == 0
    task = sf.next_factory_task(store, "muse-01")
    assert task is not None and task["reason"] == "daily_scout"
    assert task["script_factory"]["brief"]["submitted_by_caller_today"] == 0

    # Nộp 1 proposal daily → hết suất bảo đảm; buffer đầy nên không scout tiếp.
    svc.create_proposal(
        "muse-01", _evidence_body("Guaranteed daily topic", url="https://example.com/guar1")
    )
    assert ds.muse_brief(store, "muse-01")["submitted_by_caller_today"] == 1
    assert sf.first_daily_scout_task(store, "muse-01") is None
    assert sf.next_factory_task(store, "muse-01") is None

    # Scout khác chưa nộp hôm nay vẫn có suất; không phải scout thì không.
    assert sf.first_daily_scout_task(store, "muse-02")["reason"] == "daily_scout"
    assert sf.first_daily_scout_task(store, "muse-99") is None


def test_evidence_original_title_saved_for_heat(store, svc, monkeypatch):
    """evidence.title (tiêu đề gốc) được lưu vào metrics_json.original_title để
    heat truy vấn HN/Google News đúng bài; sai kiểu → 422 evidence_invalid."""
    _enable(monkeypatch)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    body = _evidence_body("Creative hook title here", url="https://example.com/orig-title")
    body["evidence"]["title"] = "Original page title about the event"
    out = svc.create_proposal("muse-01", body)
    sig = store.query_one(
        "SELECT metrics_json FROM topic_signals WHERE id=?", (out["proposal"]["signal_id"],)
    )
    metrics = json.loads(sig["metrics_json"])
    assert metrics["original_title"] == "Original page title about the event"

    bad = _evidence_body("Another topic", url="https://example.com/bad-title")
    bad["evidence"]["title"] = ["not", "a", "string"]
    with pytest.raises(prop_mod.ProposalError) as err:
        svc.create_proposal("muse-01", bad)
    assert (err.value.status_code, err.value.code) == (422, "evidence_invalid")


def test_evidence_original_title_saved_for_heat(store, svc, monkeypatch):
    """evidence.title (tiêu đề gốc) được lưu vào metrics_json.original_title để
    heat truy vấn HN/Google News đúng bài; sai kiểu → 422 evidence_invalid."""
    _enable(monkeypatch)
    _fake_heat(monkeypatch, 60.0)
    monkeypatch.setattr(ds, "verify_url", lambda *a, **k: True)
    body = _evidence_body("Creative hook title here", url="https://example.com/orig-title")
    body["evidence"]["title"] = "Original page title about the event"
    out = svc.create_proposal("muse-01", body)
    sig = store.query_one(
        "SELECT metrics_json FROM topic_signals WHERE id=?", (out["proposal"]["signal_id"],)
    )
    metrics = json.loads(sig["metrics_json"])
    assert metrics["original_title"] == "Original page title about the event"

    bad = _evidence_body("Another topic", url="https://example.com/bad-title")
    bad["evidence"]["title"] = ["not", "a", "string"]
    with pytest.raises(prop_mod.ProposalError) as err:
        svc.create_proposal("muse-01", bad)
    assert (err.value.status_code, err.value.code) == (422, "evidence_invalid")
