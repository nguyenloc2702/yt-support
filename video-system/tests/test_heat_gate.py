"""Tests cho Phase 0 heat gate: chấm điểm, cache, cột DB, lọc tier, enrich scan.

Không gọi mạng thật: mọi fetcher được inject giả; scan_sources dùng httpx giả.
"""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from backend.app import service_heat as heat
from backend.app import service_script_factory as sf
from backend.app.store import SQLiteStore


@pytest.fixture()
def store(tmp_path):
    st = SQLiteStore(tmp_path / "heat.db")
    sf.ensure(st)
    return st


def _signal(
    *,
    title: str = "Why NASA Must Destroy a $150B Station",
    source_kind: str = "primary_feed",
    url: str | None = "https://nasa.gov/iss",
    metrics: dict | None = None,
    created_at: float | None = None,
) -> dict:
    return {
        "id": "sig_test",
        "source_kind": source_kind,
        "source_name": "NASA",
        "title": title,
        "url": url,
        "metrics_json": json.dumps(metrics if metrics is not None else {"source_kind": source_kind}),
        "created_at": time.time() if created_at is None else created_at,
        "status": "new",
    }


def _offline_fetchers(**overrides) -> dict:
    """Fetcher giả mặc định trả None; override từng nguồn khi cần."""
    base = {
        "hn_points": lambda s: None,
        "news_outlets": lambda s: None,
    }
    base.update(overrides)
    return base


def test_heat_tier_boundaries():
    """Biên tier: 54.99 warm, 55 hot, 35 warm, 34.99 cold (ngưỡng mặc định)."""
    assert heat.heat_tier(54.99) == "warm"
    assert heat.heat_tier(55) == "hot"
    assert heat.heat_tier(55.0) == "hot"
    assert heat.heat_tier(35) == "warm"
    assert heat.heat_tier(35.0) == "warm"
    assert heat.heat_tier(34.99) == "cold"
    assert heat.heat_tier(0) == "cold"
    assert heat.heat_tier(100) == "hot"


def test_load_heat_config_reads_yaml_block_and_env(monkeypatch):
    """Config đọc khối heat_gate từ yaml; env override được các ngưỡng/TTL."""
    cfg = heat.load_heat_config()
    assert cfg["hot_threshold"] == 55.0
    assert cfg["warm_threshold"] == 35.0
    assert cfg["cache_ttl_sec"] == 7200.0
    assert cfg["weights"] == heat.HEAT_WEIGHTS
    # Phase 0: enrich lúc scan TẮT mặc định (QA finding M1 — tránh scan kéo dài ~34 phút).
    assert cfg["enrich_on_scan"] is False
    monkeypatch.setenv("VIDEO_HEAT_HOT_THRESHOLD", "60")
    monkeypatch.setenv("VIDEO_HEAT_ENRICH", "0")
    cfg2 = heat.load_heat_config()
    assert cfg2["hot_threshold"] == 60.0
    assert cfg2["enrich_on_scan"] is False


def test_compute_heat_component_thresholds():
    """Từng thành phần đúng mốc điểm theo plan §3."""
    now = 1_800_000_000.0
    fresh_sig = _signal(created_at=now - 3600)

    # HN: 300→20, 299→12, 99→6, 29→0
    for raw, expected in ((300, 20), (299, 12), (99, 6), (29, 0)):
        out = heat.compute_heat(
            fresh_sig,
            fetchers=_offline_fetchers(hn_points=lambda s, v=raw: v),
            now=now,
        )
        assert out["breakdown"]["hn"]["points"] == expected, raw

    # News (Google News outlets 48h): 25→25, 24→15, 9→8, 2→0
    for raw, expected in ((25, 25), (24, 15), (9, 8), (2, 0)):
        out = heat.compute_heat(
            fresh_sig,
            fetchers=_offline_fetchers(news_outlets=lambda s, v=raw: v),
            now=now,
        )
        assert out["breakdown"]["news"]["points"] == expected, raw

    # yt_outlier: is_outlier True, ratio 2.5, views 200000 → 40
    yt = _signal(
        source_kind="youtube_channel",
        metrics={"is_outlier": True, "outlier_ratio": 2.5, "views": 200000},
        created_at=now,
    )
    out = heat.compute_heat(yt, fetchers=_offline_fetchers(), now=now)
    assert out["breakdown"]["yt_outlier"]["points"] == 40

    # Chuỗi "false" không phải outlier (so sánh `is True`, không truthy).
    yt_false = _signal(
        source_kind="youtube_channel",
        metrics={"is_outlier": "false", "outlier_ratio": 2.5, "views": 200000},
        created_at=now,
    )
    out = heat.compute_heat(yt_false, fetchers=_offline_fetchers(), now=now)
    assert out["breakdown"]["yt_outlier"]["points"] == 0

    # views < 100000 → 0 dù is_outlier true.
    yt_low = _signal(
        source_kind="youtube_channel",
        metrics={"is_outlier": True, "outlier_ratio": 5.0, "views": 99999},
        created_at=now,
    )
    out = heat.compute_heat(yt_low, fetchers=_offline_fetchers(), now=now)
    assert out["breakdown"]["yt_outlier"]["points"] == 0

    # Thiếu outlier_ratio nhưng có views + channel_median_views → tự tính ratio.
    yt_calc = _signal(
        source_kind="youtube_channel",
        metrics={"is_outlier": True, "views": 200000, "channel_median_views": 100000},
        created_at=now,
    )
    out = heat.compute_heat(yt_calc, fetchers=_offline_fetchers(), now=now)
    assert out["breakdown"]["yt_outlier"]["points"] == 40

    # freshness: 48h→10, 3 ngày→6, 10 ngày→3, 20 ngày→0
    for age_hours, expected in ((48, 10), (72, 6), (240, 3), (480, 0)):
        sig = _signal(created_at=now - age_hours * 3600)
        out = heat.compute_heat(sig, fetchers=_offline_fetchers(), now=now)
        assert out["breakdown"]["freshness"]["points"] == expected, age_hours


def test_compute_heat_sum_tier_and_fetcher_error_isolated():
    """Cộng tổng/tier đúng; fetcher raise → thành phần 0 + errors, không crash."""
    now = 1_800_000_000.0
    sig = _signal(
        source_kind="youtube_channel",
        metrics={"is_outlier": True, "outlier_ratio": 2.0, "views": 150000},
        created_at=now - 48 * 3600,
    )
    out = heat.compute_heat(
        sig,
        fetchers={
            "hn_points": lambda s: 300,       # 20
            "news_outlets": lambda s: 10,     # 15
        },
        now=now,
    )
    # 40 + 20 + 15 + 10 = 85 → hot
    assert out["score"] == 85.0
    assert out["tier"] == "hot"
    assert out["checked_at"] == now
    assert set(out["breakdown"]["errors"].keys()) == set()
    assert "youtube_channel" in out["sources"]
    assert "hn_algolia" in out["sources"]
    assert "google_news" in out["sources"]

    def _boom(_sig):
        raise RuntimeError("upstream down")

    out2 = heat.compute_heat(
        sig,
        fetchers={
            "hn_points": _boom,
            "news_outlets": lambda s: 0,
        },
        now=now,
    )
    assert out2["breakdown"]["hn"]["points"] == 0
    assert "hn" in out2["breakdown"]["errors"]
    assert "upstream down" in out2["breakdown"]["errors"]["hn"]
    # 40 yt + 0 + 0 + 0 + 10 fresh = 50 → warm
    assert out2["score"] == 50.0
    assert out2["tier"] == "warm"


def test_refresh_heat_persists_and_uses_cache(store):
    """refresh_heat lưu DB; lần 2 trong TTL không gọi fetcher lại; force gọi lại."""
    sig = sf.ingest_signals(store, [{
        "source_kind": "primary_feed",
        "source_name": "NASA",
        "title": "Why NASA Must Destroy a $150B Station",
        "url": "https://nasa.gov/iss-deorbit",
        "style_profile": "3d_exploded",
    }])["signals"][0]

    calls = {"hn": 0, "news": 0}

    def hn(_s):
        calls["hn"] += 1
        return 120

    def news(_s):
        calls["news"] += 1
        return 20

    fetchers = {"hn_points": hn, "news_outlets": news}
    t0 = time.time()
    first = heat.refresh_heat(store, sig["id"], fetchers=fetchers, now=t0)
    assert first is not None
    # 0 yt + 12 hn + 15 news + 10 fresh = 37 → warm
    assert first["score"] == 37.0
    assert first["tier"] == "warm"
    assert calls == {"hn": 1, "news": 1}

    row = store.query_one(
        "SELECT heat_score, heat_json, heat_checked_at FROM topic_signals WHERE id=?",
        (sig["id"],),
    )
    assert row["heat_score"] == 37.0
    assert json.loads(row["heat_json"])["score"] == 37.0
    assert row["heat_checked_at"] == t0

    # Trong TTL (now + 100 < 7200) → trả cache, không gọi fetcher.
    second = heat.refresh_heat(store, sig["id"], fetchers=fetchers, now=t0 + 100)
    assert second is not None
    assert second["score"] == 37.0
    assert second["tier"] == "warm"
    assert calls == {"hn": 1, "news": 1}

    # force=True → gọi lại fetcher.
    heat.refresh_heat(store, sig["id"], force=True, fetchers=fetchers, now=t0 + 101)
    assert calls == {"hn": 2, "news": 2}

    # Quá TTL tính từ lần force (t0+101) → tự tính lại.
    heat.refresh_heat(store, sig["id"], fetchers=fetchers, now=t0 + 101 + 7201)
    assert calls == {"hn": 3, "news": 3}

    # id không tồn tại → None.
    assert heat.refresh_heat(store, "sig_missing", fetchers=fetchers) is None


def test_ensure_heat_columns_idempotent_and_migrates_old_db(store):
    """ensure_heat_columns: đủ 3 cột, gọi 2 lần không lỗi, DB cũ tự ALTER."""
    cols = {r["name"] for r in store.query("PRAGMA table_info(topic_signals)")}
    assert {"heat_score", "heat_json", "heat_checked_at"} <= cols
    heat.ensure_heat_columns(store)
    heat.ensure_heat_columns(store)
    cols_again = {r["name"] for r in store.query("PRAGMA table_info(topic_signals)")}
    assert {"heat_score", "heat_json", "heat_checked_at"} <= cols_again

    # DB cũ: bảng topic_signals chưa có cột heat.
    old = SQLiteStore(store.path.parent / "old.db")
    old.execute(
        "CREATE TABLE topic_signals ("
        "id TEXT PRIMARY KEY, source_kind TEXT NOT NULL, source_name TEXT NOT NULL, "
        "title TEXT NOT NULL, title_norm TEXT NOT NULL, url TEXT, summary TEXT, "
        "metrics_json TEXT, style_profile TEXT NOT NULL, "
        "priority_score REAL NOT NULL DEFAULT 0.0, status TEXT NOT NULL DEFAULT 'new', "
        "created_at REAL NOT NULL, updated_at REAL NOT NULL)"
    )
    before = {r["name"] for r in old.query("PRAGMA table_info(topic_signals)")}
    assert "heat_score" not in before
    heat.ensure_heat_columns(old)
    after = {r["name"] for r in old.query("PRAGMA table_info(topic_signals)")}
    assert {"heat_score", "heat_json", "heat_checked_at"} <= after
    heat.ensure_heat_columns(old)  # idempotent


def test_list_signals_filters_by_tier_and_attaches_fields(store):
    """list_signals(tier=...) lọc hot/warm/cold; không tier trả đủ kèm heat_tier."""
    rows = sf.ingest_signals(store, [
        {"source_kind": "primary_feed", "source_name": "A", "title": "Hot topic signal", "url": "https://a.test/1", "style_profile": "3d_exploded"},
        {"source_kind": "primary_feed", "source_name": "B", "title": "Warm topic signal", "url": "https://b.test/2", "style_profile": "3d_exploded"},
        {"source_kind": "primary_feed", "source_name": "C", "title": "Cold topic signal", "url": "https://c.test/3", "style_profile": "3d_exploded"},
    ])["signals"]
    by_title = {r["title"]: r["id"] for r in rows}
    hot_id = by_title["Hot topic signal"]
    warm_id = by_title["Warm topic signal"]
    cold_id = by_title["Cold topic signal"]
    store.execute("UPDATE topic_signals SET heat_score=? WHERE id=?", (60.0, hot_id))
    store.execute("UPDATE topic_signals SET heat_score=? WHERE id=?", (40.0, warm_id))
    store.execute("UPDATE topic_signals SET heat_score=? WHERE id=?", (10.0, cold_id))

    hot_rows = sf.list_signals(store, tier="hot")
    assert [r["id"] for r in hot_rows] == [hot_id]
    warm_rows = sf.list_signals(store, tier="warm")
    assert [r["id"] for r in warm_rows] == [warm_id]
    cold_rows = sf.list_signals(store, tier="cold")
    assert [r["id"] for r in cold_rows] == [cold_id]

    all_rows = sf.list_signals(store)
    assert {r["id"] for r in all_rows} == {hot_id, warm_id, cold_id}
    tiers = {r["id"]: r["heat_tier"] for r in all_rows}
    assert tiers[hot_id] == "hot"
    assert tiers[warm_id] == "warm"
    assert tiers[cold_id] == "cold"
    for r in all_rows:
        assert "heat_score" in r and "heat_json" in r and "heat" in r

    # Kết hợp status + tier; tier sai ở tầng service raise ValueError.
    store.execute("UPDATE topic_signals SET status='proposed' WHERE id=?", (warm_id,))
    assert [r["id"] for r in sf.list_signals(store, status="new", tier="warm")] == []
    assert [r["id"] for r in sf.list_signals(store, status="proposed", tier="warm")] == [warm_id]
    with pytest.raises(ValueError):
        sf.list_signals(store, tier="bogus")


def test_scan_sources_enriches_and_survives_refresh_failure(tmp_path, monkeypatch):
    """scan_sources gọi refresh_heat cho signal mới; refresh lỗi không làm hỏng scan."""
    cfg_path = tmp_path / "script_factory.yaml"
    cfg_path.write_text(
        "buffer: {max_ready_scripts: 2}\n"
        "heat_gate:\n"
        "  enrich_on_scan: true\n"
        "primary_feeds:\n"
        "  - name: Test Feed\n"
        "    url: https://feed.test/rss\n"
        "    style_profile: 3d_exploded\n",
        encoding="utf-8",
    )
    holder = {"xml": (
        "<rss><channel><item>"
        "<title>Why NASA Must Destroy a Station</title>"
        "<link>https://nasa.gov/one</link>"
        "<description>desc</description>"
        "</item></channel></rss>"
    )}

    class _Resp:
        def __init__(self, text: str):
            self.text = text

        def raise_for_status(self) -> None:
            return None

    class _Client:
        def __init__(self, *_a, **_k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def get(self, _url, params=None):
            return _Resp(holder["xml"])

    monkeypatch.setattr(sf, "httpx", SimpleNamespace(Client=lambda *a, **k: _Client(*a, **k)))

    st1 = SQLiteStore(tmp_path / "scan1.db")
    seen_ids: list[str] = []

    def fake_refresh(_store, signal_id, **_kwargs):
        seen_ids.append(signal_id)
        return {"score": 0.0, "tier": "cold"}

    monkeypatch.setattr(sf.service_heat, "refresh_heat", fake_refresh)
    res1 = sf.scan_sources(st1, config_path=cfg_path)
    assert res1["added"] == 1
    assert res1["heat_enriched"] == 1
    assert res1["heat_failed"] == 0
    assert len(seen_ids) == 1

    # refresh_heat raise → scan vẫn trả bình thường, heat_failed >= 1.
    holder["xml"] = (
        "<rss><channel><item>"
        "<title>Different Failure Topic</title>"
        "<link>https://nasa.gov/two</link>"
        "<description>desc</description>"
        "</item></channel></rss>"
    )

    def boom_refresh(_store, _signal_id, **_kwargs):
        raise RuntimeError("heat network down")

    monkeypatch.setattr(sf.service_heat, "refresh_heat", boom_refresh)
    st2 = SQLiteStore(tmp_path / "scan2.db")
    res2 = sf.scan_sources(st2, config_path=cfg_path)
    assert res2["added"] == 1
    assert res2["heat_enriched"] == 0
    assert res2["heat_failed"] >= 1
    assert "sources" in res2


def test_signals_route_rejects_invalid_tier(client, admin):
    """GET /script-factory/signals?tier=bad → 422 invalid_tier."""
    r = client.get("/api/v1/script-factory/signals?tier=bad", headers=admin)
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "invalid_tier"

    r_ok = client.get("/api/v1/script-factory/signals?tier=hot", headers=admin)
    assert r_ok.status_code == 200, r_ok.text
    assert "signals" in r_ok.json()


def test_signals_route_empty_tier_is_no_filter(client, admin):
    """`?tier=` rỗng phải coi như không lọc (giống `?status=`), không được 500."""
    r = client.get("/api/v1/script-factory/signals?tier=", headers=admin)
    assert r.status_code == 200, r.text
    assert "signals" in r.json()


def test_load_heat_config_fallbacks_and_gate_env(monkeypatch, tmp_path):
    """Thiếu file / YAML hỏng → default; VIDEO_HEAT_GATE override; mode lạ bị bỏ qua."""
    cfg = heat.load_heat_config(config_path=tmp_path / "missing.yaml")
    assert cfg["hot_threshold"] == 55.0
    assert cfg["warm_threshold"] == 35.0
    assert cfg["weights"] == heat.HEAT_WEIGHTS
    assert cfg["mode"] == "shadow"

    broken = tmp_path / "broken.yaml"
    broken.write_text("heat_gate: [unclosed", encoding="utf-8")
    assert heat.load_heat_config(config_path=broken)["hot_threshold"] == 55.0

    good = tmp_path / "good.yaml"
    good.write_text(
        "heat_gate:\n"
        "  mode: shadow\n"
        "  hot_threshold: 50\n"
        "  weights:\n"
        "    hn: 30\n",
        encoding="utf-8",
    )
    cfg2 = heat.load_heat_config(config_path=good)
    assert cfg2["hot_threshold"] == 50.0
    assert cfg2["weights"]["hn"] == 30
    assert cfg2["weights"]["yt_outlier"] == 40

    monkeypatch.setenv("VIDEO_HEAT_GATE", "off")
    assert heat.load_heat_config(config_path=good)["mode"] == "off"
    monkeypatch.setenv("VIDEO_HEAT_GATE", "bogus")
    assert heat.load_heat_config(config_path=good)["mode"] == "shadow"


def test_compute_heat_handles_missing_or_corrupt_metrics():
    """metrics_json None/hỏng/không phải dict → không crash, yt_outlier = 0."""
    now = 1_800_000_000.0
    for raw in (None, "", "{not-json", "[1,2]", "123"):
        sig = {
            "id": "sig_x",
            "source_kind": "youtube_channel",
            "title": "Topic",
            "url": None,
            "metrics_json": raw,
            "created_at": now,
        }
        out = heat.compute_heat(sig, fetchers=_offline_fetchers(), now=now)
        assert out["breakdown"]["yt_outlier"]["points"] == 0, raw
        assert out["score"] == 10.0, raw
        assert out["tier"] == "cold", raw


def test_compute_heat_default_fetchers_error_never_raises(monkeypatch):
    """Adapter mặc định raise → nuốt an toàn, ghi errors, không raise khỏi compute_heat."""
    def boom(*_a, **_k):
        raise RuntimeError("network down")

    monkeypatch.setattr(heat, "fetch_hn_points", boom)
    monkeypatch.setattr(heat, "fetch_news_outlets", boom)
    now = 1_800_000_000.0
    out = heat.compute_heat(_signal(created_at=now), fetchers={}, now=now)
    assert out["score"] == 10.0
    assert out["tier"] == "cold"
    assert set(out["breakdown"]["errors"]) == {"hn", "news"}
    assert out["breakdown"]["hn"]["points"] == 0


def test_refresh_heat_recomputes_when_cache_json_corrupt(store):
    """heat_json hỏng dù còn TTL → phải tính lại, không trả cache rác."""
    sig = sf.ingest_signals(store, [{
        "source_kind": "primary_feed",
        "source_name": "NASA",
        "title": "Cache corruption topic",
        "url": "https://nasa.gov/corrupt",
        "style_profile": "3d_exploded",
    }])["signals"][0]
    now = time.time()
    store.execute(
        "UPDATE topic_signals SET heat_score=99.0, heat_json=?, heat_checked_at=? WHERE id=?",
        ("{broken", now, sig["id"]),
    )
    calls = {"n": 0}

    def hn(_s):
        calls["n"] += 1
        return 100

    out = heat.refresh_heat(
        store,
        sig["id"],
        fetchers={
            "hn_points": hn,
            "news_outlets": lambda s: None,
        },
        now=now,
    )
    assert calls["n"] == 1
    assert out["score"] == 22.0  # 12 hn + 10 fresh
    assert out["tier"] == "cold"


def test_fetch_adapters_parse_without_network(monkeypatch):
    """Adapter HN + Google News lọc kết quả đúng; mọi HTTP đều bị mock."""
    sig = {
        "title": "Why NASA Must Destroy a $150B Station",
        "url": "https://nasa.gov/iss",
    }

    def fake_hn(url, **_k):
        assert "hn.algolia.com" in url
        return {"hits": [
            {"title": "Completely unrelated story about cooking", "url": "https://other.test/x", "points": 900},
            {"title": "Why NASA Must Destroy a $150B Station", "url": "https://mirror.test/iss", "points": 120},
            {"title": "Why NASA Must Destroy a $150B Station (update)", "url": "https://nasa.gov/iss", "points": 340},
        ]}

    monkeypatch.setattr(heat, "_http_get_json", fake_hn)
    assert heat.fetch_hn_points(sig, timeout_sec=1.0) == 340

    rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>NASA</title>
      <item><title>Completely unrelated cooking story</title><source url="https://x.test">Food Daily</source></item>
      <item><title>Why NASA Must Destroy a $150B Station - Reuters</title><source url="https://reuters.com">Reuters</source></item>
      <item><title>NASA must destroy the $150B station, experts say - Reuters</title><source url="https://reuters.com">Reuters</source></item>
      <item><title>NASA's $150B station: why it must be destroyed - AP News</title><source url="https://apnews.com">AP News</source></item>
      <item><title>NASA launches new mission - BBC</title><source url="https://bbc.co.uk">BBC</source></item>
      <item><title>Station update - CNN</title><source url="https://cnn.com">CNN</source></item>
      <item><title>No source tag item about NASA station</title></item>
    </channel></rss>"""

    def fake_news_get(url, **_k):
        assert "news.google.com" in url
        return SimpleNamespace(text=rss)

    monkeypatch.setattr(heat, "_http_get", fake_news_get)
    # Reuters (2 bài, đếm 1 nguồn) + AP News = 2; BBC/CNN chỉ trùng 1 token → loại.
    assert heat.fetch_news_outlets(sig, timeout_sec=1.0) == 2

    def fake_news_broken(url, **_k):
        return SimpleNamespace(text="<rss><channel><item>")

    monkeypatch.setattr(heat, "_http_get", fake_news_broken)
    with pytest.raises(RuntimeError):
        heat.fetch_news_outlets(sig, timeout_sec=1.0)


def test_scan_sources_respects_heat_gate_config(tmp_path, monkeypatch):
    """heat_gate.enrich_on_scan=false trong config_path truyền vào → không enrich."""
    cfg_path = tmp_path / "script_factory.yaml"
    cfg_path.write_text(
        "primary_feeds:\n"
        "  - name: Test Feed\n"
        "    url: https://feed.test/rss\n"
        "    style_profile: 3d_exploded\n"
        "heat_gate:\n"
        "  enrich_on_scan: false\n",
        encoding="utf-8",
    )

    class _Resp:
        text = (
            "<rss><channel><item>"
            "<title>Config Disabled Heat Topic</title>"
            "<link>https://nasa.gov/disabled</link>"
            "</item></channel></rss>"
        )

        def raise_for_status(self) -> None:
            return None

    class _Client:
        def __init__(self, *_a, **_k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def get(self, _url, params=None):
            return _Resp()

    monkeypatch.setattr(sf, "httpx", SimpleNamespace(Client=lambda *a, **k: _Client(*a, **k)))
    called: list[str] = []
    monkeypatch.setattr(sf.service_heat, "refresh_heat", lambda _st, sid, **_k: called.append(sid))
    st = SQLiteStore(tmp_path / "scan_off.db")
    res = sf.scan_sources(st, config_path=cfg_path)
    assert res["added"] == 1
    assert res["heat_enriched"] == 0
    assert res["heat_failed"] == 0
    assert called == []


def test_heat_score_clamped_and_bad_inputs_sanitized():
    """QA: trọng số âm/khổng lồ, ratio NaN/inf không tạo điểm âm hoặc vượt 100."""
    now = 1_800_000_000.0
    sig = _signal(
        created_at=now - 3600,
        source_kind="youtube_channel",
        metrics={
            "is_outlier": True, "views": 500000,
            "outlier_ratio": float("nan"), "channel_median_views": 0,
        },
    )
    # Ratio NaN + median 0 → không được cộng 40; trọng số âm bị clamp về 0.
    out = heat.compute_heat(
        sig,
        cfg={"weights": {"yt_outlier": -50, "hn": 0, "news": 0, "freshness": 0}},
        fetchers=_offline_fetchers(),
        now=now,
    )
    assert out["score"] == 0.0
    assert out["tier"] == "cold"

    # Trọng số khổng lồ + nguồn khổng lồ → điểm từng thành phần vẫn bị cap theo
    # base (HN 20 + news 25 + freshness 10 = 55), không vượt 100.
    hot_sig = _signal(created_at=now - 3600)
    out2 = heat.compute_heat(
        hot_sig,
        cfg={"weights": {"yt_outlier": 999, "hn": 999, "news": 999, "freshness": 999}},
        fetchers=_offline_fetchers(
            hn_points=lambda s: 10**9,
            news_outlets=lambda s: 10**9,
        ),
        now=now,
    )
    assert out2["score"] == 55.0 and out2["tier"] == "hot"
    assert 0.0 <= out2["score"] <= 100.0

    # Config trọng số/ngưỡng bị kẹp: âm → 0, >100 → 100, NaN → default.
    cfg_w = heat.load_heat_config({"weights": {"hn": 999, "yt_outlier": -5}})
    assert cfg_w["weights"]["hn"] == 100 and cfg_w["weights"]["yt_outlier"] == 0
    cfg_n = heat.load_heat_config({"hot_threshold": float("nan"), "warm_threshold": -5})
    assert cfg_n["hot_threshold"] == heat.HOT_THRESHOLD
    assert cfg_n["warm_threshold"] == 0.0


# ===========================================================================
# Phase 1 — heat gate trong luồng chấm (heat_check, mismatch, parked, recheck)
# ===========================================================================
from backend.app import service_preflight as preflight  # noqa: E402
from backend.app import service_proposals as prop_mod  # noqa: E402
from backend.app.service_proposals import ProposalError  # noqa: E402

_DIMS_PASS = {"paradox_hook": 3.0, "visualizability": 3.0, "data_richness": 2.0, "evergreen_appeal": 2.0}
_COMMENT = (
    "Nghịch lý đứng được trong một câu, số liệu có nguồn và dựng được bằng hình thật; "
    "người xem tò mò vì sao lại như vậy."
)


def _install_fake_heat(monkeypatch, state: dict) -> None:
    """Giả lập refresh_heat theo state: {'score': float} hoặc {'sequence': [...]}."""

    def fake_refresh(store, signal_id, *, force=False, cfg=None, fetchers=None, now=None):
        calls = int(state.get("calls", 0))
        seq = state.get("sequence")
        score = float(seq[min(calls, len(seq) - 1)]) if seq else float(state.get("score", 0.0))
        state["calls"] = calls + 1
        heat_data = {
            "score": score,
            "tier": heat.heat_tier(score),
            "breakdown": {
                "yt_outlier": {"points": 0}, "hn": {"points": 0},
                "news": {"points": 0}, "freshness": {"points": 10}, "errors": {},
            },
            "checked_at": time.time(),
            "sources": ["hn_algolia", "google_news"],
        }
        store.execute(
            "UPDATE topic_signals SET heat_score=?, heat_json=?, heat_checked_at=? WHERE id=?",
            (score, json.dumps(heat_data), heat_data["checked_at"], signal_id),
        )
        return heat_data

    monkeypatch.setattr(heat, "refresh_heat", fake_refresh)


def _make_proposal(store, psvc, suffix: str):
    sig = sf.ingest_signals(store, [{
        "source_kind": "primary_feed",
        "source_name": "Test Feed",
        "title": f"Heat gate topic {suffix}",
        "url": f"https://example.test/heat/{suffix}",
        "style_profile": "3d_exploded",
    }])["signals"][0]
    created = psvc.create_proposal("muse-01", {
        "title": f"Heat gate proposal {suffix}",
        "hook": "A paradox hook that stands on its own in a single sentence.",
        "mode": "long_video", "lang": "en", "target_seconds": 780,
        "paradox": "Too valuable to keep, too dangerous to drop",
        "key_numbers": ["420 tonnes", "$843 million"],
        "visual_scenes": ["Exploded view", "Re-entry"],
        "signal_id": sig["id"],
    })
    return sig, created["proposal"]["id"]


def test_review_heat_check_required_and_mismatch_422(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDEO_HEAT_GATE", "shadow")
    st = SQLiteStore(tmp_path / "hg_req.db")
    sf.ensure(st)
    _install_fake_heat(monkeypatch, {"score": 60.0})
    psvc = prop_mod.ProposalService(st)
    _sig, pid = _make_proposal(st, psvc, "req")

    with pytest.raises(ProposalError) as e1:
        psvc.submit_proposal_review("muse-02", pid, _DIMS_PASS, _COMMENT)
    assert (e1.value.status_code, e1.value.code) == (422, "heat_check_required")

    with pytest.raises(ProposalError) as e2:
        psvc.submit_proposal_review("muse-02", pid, _DIMS_PASS, _COMMENT, heat_check="not_hot")
    assert (e2.value.status_code, e2.value.code) == (422, "heat_check_mismatch")
    # Phiếu lỗi không được giữ claim của reviewer.
    assert st.query_one("SELECT claimed_by FROM muse_proposals WHERE id=?", (pid,))["claimed_by"] is None

    out = psvc.submit_proposal_review("muse-02", pid, _DIMS_PASS, _COMMENT, heat_check="hot")
    assert out["status"] == "under_review"
    assert out["reviews"][0]["verdict"] == "pass"
    assert out["reviews"][0]["heat_check"] == "hot"
    assert out["heat_score"] == 60.0 and out["heat_tier"] == "hot"

    out2 = psvc.submit_proposal_review("muse-03", pid, _DIMS_PASS, _COMMENT, heat_check="hot")
    assert out2["status"] == "awaiting_owner"
    assert out2["pass_count"] == 2
    assert out2["heat_score"] == 60.0 and out2["heat_tier"] == "hot"


def test_review_not_hot_keeps_rubric_verdict_and_shadow_logs_would_park(tmp_path, monkeypatch, caplog):
    """`not_hot` là khai báo audit, KHÔNG ép fail: verdict theo 4 trục; cổng chặn
    nằm ở _settle (shadow chỉ log would_park, vẫn awaiting_owner)."""
    monkeypatch.setenv("VIDEO_HEAT_GATE", "shadow")
    st = SQLiteStore(tmp_path / "hg_not.db")
    sf.ensure(st)
    _install_fake_heat(monkeypatch, {"score": 20.0})
    psvc = prop_mod.ProposalService(st)
    _sig, pid = _make_proposal(st, psvc, "not")

    out = psvc.submit_proposal_review("muse-02", pid, _DIMS_PASS, _COMMENT, heat_check="not_hot")
    assert out["status"] == "under_review"
    assert out["reviews"][0]["verdict"] == "pass"
    assert out["reviews"][0]["heat_check"] == "not_hot"

    with caplog.at_level("WARNING"):
        out2 = psvc.submit_proposal_review("muse-03", pid, _DIMS_PASS, _COMMENT, heat_check="not_hot")
    assert out2["status"] == "awaiting_owner"
    assert out2["pass_count"] == 2
    assert out2["heat_score"] == 20.0 and out2["heat_tier"] == "cold"
    assert any("would_park" in r.getMessage() and pid in r.getMessage() for r in caplog.records)

    # Rubric fail + not_hot vẫn rejected như bình thường (không bị heat cứu).
    st2 = SQLiteStore(tmp_path / "hg_not2.db")
    sf.ensure(st2)
    _install_fake_heat(monkeypatch, {"score": 20.0})
    psvc2 = prop_mod.ProposalService(st2)
    _sig2, pid2 = _make_proposal(st2, psvc2, "not2")
    low = {"paradox_hook": 2.0, "visualizability": 1.5, "data_richness": 1.0, "evergreen_appeal": 1.0}
    psvc2.submit_proposal_review("muse-02", pid2, low, _COMMENT, heat_check="not_hot")
    out3 = psvc2.submit_proposal_review("muse-03", pid2, low, _COMMENT, heat_check="not_hot")
    assert out3["status"] == "rejected"


def test_settle_on_parks_non_hot_releases_signal_and_recheck_promotes(tmp_path, monkeypatch):
    """mode on: đủ 2 phiếu pass nhưng heat chưa hot → parked (không rejected),
    signal thả về new, có trong list ?status=parked; recheck khi hot → về awaiting_owner."""
    monkeypatch.setenv("VIDEO_HEAT_GATE", "on")
    st = SQLiteStore(tmp_path / "hg_on.db")
    sf.ensure(st)
    _install_fake_heat(monkeypatch, {"score": 40.0})
    psvc = prop_mod.ProposalService(st)
    sig, pid = _make_proposal(st, psvc, "park")

    psvc.submit_proposal_review("muse-02", pid, _DIMS_PASS, _COMMENT, heat_check="not_hot")
    out = psvc.submit_proposal_review("muse-03", pid, _DIMS_PASS, _COMMENT, heat_check="not_hot")
    assert out["status"] == "parked"
    assert out["park_reason"] == "heat_gate"
    assert out["heat_score"] == 40.0 and out["heat_tier"] == "warm"
    assert out["pass_count"] == 2
    # Signal được thả về 'new' để pitch lại khi chủ đề nóng lên.
    srow = st.query_one("SELECT status, proposal_id FROM topic_signals WHERE id=?", (sig["id"],))
    assert srow["status"] == "new" and srow["proposal_id"] is None
    # Parked hiện trong list ?status=parked.
    parked_ids = [p["id"] for p in psvc.list_proposals(status="parked")["proposals"]]
    assert pid in parked_ids

    # Admin re-check khi heat đã hot → promoted về awaiting_owner + relink signal.
    _install_fake_heat(monkeypatch, {"score": 60.0})
    res = psvc.recheck_heat(pid)
    assert res["promoted"] is True
    assert res["proposal"]["status"] == "awaiting_owner"
    assert res["proposal"]["park_reason"] is None
    assert res["proposal"]["heat_score"] == 60.0
    srow2 = st.query_one("SELECT status, proposal_id FROM topic_signals WHERE id=?", (sig["id"],))
    assert srow2["status"] == "proposed" and srow2["proposal_id"] == pid


def test_settle_on_hot_goes_awaiting_owner_and_shadow_logs_would_park(tmp_path, monkeypatch, caplog):
    # on + hot → awaiting_owner
    monkeypatch.setenv("VIDEO_HEAT_GATE", "on")
    st = SQLiteStore(tmp_path / "hg_hot.db")
    sf.ensure(st)
    _install_fake_heat(monkeypatch, {"score": 60.0})
    psvc = prop_mod.ProposalService(st)
    _sig, pid = _make_proposal(st, psvc, "hot")
    psvc.submit_proposal_review("muse-02", pid, _DIMS_PASS, _COMMENT, heat_check="hot")
    out = psvc.submit_proposal_review("muse-03", pid, _DIMS_PASS, _COMMENT, heat_check="hot")
    assert out["status"] == "awaiting_owner"

    # shadow + không hot → KHÔNG park, chỉ log would_park, vẫn awaiting_owner.
    monkeypatch.setenv("VIDEO_HEAT_GATE", "shadow")
    st2 = SQLiteStore(tmp_path / "hg_shadow.db")
    sf.ensure(st2)
    _install_fake_heat(monkeypatch, {"score": 40.0})
    psvc2 = prop_mod.ProposalService(st2)
    _sig2, pid2 = _make_proposal(st2, psvc2, "shadow")
    psvc2.submit_proposal_review("muse-02", pid2, _DIMS_PASS, _COMMENT, heat_check="not_hot")
    with caplog.at_level("WARNING"):
        out2 = psvc2.submit_proposal_review("muse-03", pid2, _DIMS_PASS, _COMMENT, heat_check="not_hot")
    assert out2["status"] == "awaiting_owner"
    assert out2["heat_score"] == 40.0
    assert any("would_park" in r.getMessage() and pid2 in r.getMessage() for r in caplog.records)


def test_next_review_proposal_exposes_heat_evidence_and_gate_info(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDEO_HEAT_GATE", "shadow")
    st = SQLiteStore(tmp_path / "hg_ev.db")
    sf.ensure(st)
    _install_fake_heat(monkeypatch, {"score": 60.0})
    psvc = prop_mod.ProposalService(st)
    _sig, _pid = _make_proposal(st, psvc, "ev")
    res = psvc.next_review_proposal("muse-02")
    assert res["reason"] == "awaiting_review"
    assert res["evidence"]["heat"]["tier"] == "hot"
    assert res["evidence"]["heat"]["score"] == 60.0
    assert res["evidence"]["heat"]["breakdown"]["freshness"]["points"] == 10
    assert res["heat_gate"] == {"mode": "shadow", "heat_check_required": True}


def test_preflight_topic_rubric_v2_accepts_legacy_v1(tmp_path, monkeypatch):
    st = SQLiteStore(tmp_path / "pf.db")
    body = {"playbook": preflight.PLAYBOOK_V2, "brief": preflight.BRIEF}
    preflight.ack(st, "muse-legacy", {**body, "topic_rubric": "TOPIC_RUBRIC@v1"})
    preflight.require_topic_rubric(st, "muse-legacy")  # legacy v1 vẫn qua trong chu kỳ chuyển tiếp

    with pytest.raises(preflight.PreflightError) as e_bad:
        preflight.ack(st, "muse-bad", {**body, "topic_rubric": "TOPIC_RUBRIC@v9"})
    assert (e_bad.value.status_code, e_bad.value.code) == (422, "invalid_preflight")

    preflight.ack(st, "muse-v2", {**body, "topic_rubric": preflight.TOPIC_RUBRIC})
    preflight.require_topic_rubric(st, "muse-v2")
    assert preflight.TOPIC_RUBRIC == "TOPIC_RUBRIC@v2"

    monkeypatch.setenv("VIDEO_TOPIC_RUBRIC_ACCEPT_V1", "0")
    with pytest.raises(preflight.PreflightError) as e_off:
        preflight.require_topic_rubric(st, "muse-legacy")
    assert e_off.value.code == "topic_rubric_required"


def test_heat_refresh_and_supply_stats_routes(client, admin, store_fixture, monkeypatch):
    """Route admin: heat-refresh (parked + hot → awaiting_owner) và supply-stats."""
    st = store_fixture
    sf.ensure(st)
    monkeypatch.setenv("VIDEO_HEAT_GATE", "on")
    _install_fake_heat(monkeypatch, {"score": 60.0})
    psvc = prop_mod.ProposalService(st)
    suffix = f"route-{time.time_ns()}"
    _sig, pid = _make_proposal(st, psvc, suffix)
    st.execute(
        "UPDATE muse_proposals SET status='parked', park_reason='heat_gate', "
        "heat_score=40, decided_at=? WHERE id=?",
        (time.time(), pid),
    )

    r = client.post(f"/api/v1/muse-proposals/{pid}/heat-refresh", headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["promoted"] is True
    assert body["proposal"]["status"] == "awaiting_owner"
    assert body["heat"]["score"] == 60.0

    r2 = client.get("/api/v1/muse/supply-stats?days=7", headers=admin)
    assert r2.status_code == 200, r2.text
    data = r2.json()
    assert data["days"] == 7 and "muses" in data and "total_submitted" in data

    # Ngày tương lai vẫn 422 future_day qua route deliver.
    r3 = client.post("/api/v1/owner/daily-proposals/2999-01-01/deliver", headers=admin)
    assert r3.status_code == 422 and r3.json()["code"] == "future_day"


def test_refresh_heat_keeps_old_cache_when_network_errors(store, monkeypatch):
    """Blip mạng (HN + news cùng lỗi) không được ghi đè heat cũ → không tụt oan."""
    sig = sf.ingest_signals(store, [{
        "source_kind": "primary_feed", "source_name": "NASA",
        "title": "Cache keep topic", "url": "https://nasa.gov/cache-keep",
        "style_profile": "3d_exploded",
    }])["signals"][0]
    t0 = time.time()
    good = heat.refresh_heat(
        store, sig["id"], now=t0,
        fetchers={"hn_points": lambda s: 400, "news_outlets": lambda s: 30},
    )
    assert good["score"] == 55.0 and good["tier"] == "hot"
    row0 = store.query_one("SELECT heat_score, heat_checked_at FROM topic_signals WHERE id=?", (sig["id"],))
    assert row0["heat_score"] == 55.0

    def boom(_s):
        raise RuntimeError("network down")

    # Quá TTL + cả 2 nguồn mạng lỗi → trả heat cũ, không ghi đè DB.
    later = heat.refresh_heat(
        store, sig["id"], now=t0 + 7201,
        fetchers={"hn_points": boom, "news_outlets": boom},
    )
    assert later["score"] == 55.0 and later["tier"] == "hot"
    assert "stale_due_to_error" in later and set(later["stale_due_to_error"]) == {"hn", "news"}
    row1 = store.query_one("SELECT heat_score, heat_checked_at FROM topic_signals WHERE id=?", (sig["id"],))
    assert row1["heat_score"] == 55.0 and row1["heat_checked_at"] == row0["heat_checked_at"]


def test_parked_proposal_can_be_rejected_by_owner(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDEO_HEAT_GATE", "on")
    st = SQLiteStore(tmp_path / "hg_rej.db")
    sf.ensure(st)
    _install_fake_heat(monkeypatch, {"score": 40.0})
    psvc = prop_mod.ProposalService(st)
    _sig, pid = _make_proposal(st, psvc, "rejpark")
    psvc.submit_proposal_review("muse-02", pid, _DIMS_PASS, _COMMENT, heat_check="not_hot")
    out = psvc.submit_proposal_review("muse-03", pid, _DIMS_PASS, _COMMENT, heat_check="not_hot")
    assert out["status"] == "parked"
    rejected = psvc.reject_proposal(pid, reason="không còn phù hợp")
    assert rejected["status"] == "rejected"


def test_signal_titles_prefer_original_title_for_heat_queries(monkeypatch):
    """Muse gửi evidence.title (tiêu đề gốc) → heat truy vấn bằng tiêu đề đó,
    không phải title hook sáng tạo của proposal."""
    sig = {
        "title": "The Copy Protection Held. The Keys Were in the Download.",
        "url": "https://dev.to/x",
        "metrics_json": json.dumps({"original_title": "AI agent cracks HDMI encryption with 303 monitors"}),
    }
    assert heat._signal_titles(sig)[0] == "AI agent cracks HDMI encryption with 303 monitors"

    seen: dict = {}
    rss = (
        "<rss><channel><item>"
        "<title>AI agent cracks HDMI encryption with 303 monitors - Reuters</title>"
        "<source>Reuters</source></item></channel></rss>"
    )

    def fake_get(_url, **k):
        seen["params"] = k.get("params") or {}
        return SimpleNamespace(text=rss)

    monkeypatch.setattr(heat, "_http_get", fake_get)
    assert heat.fetch_news_outlets(sig, timeout_sec=1.0) == 1
    assert "hdmi" in str(seen["params"].get("q", "")).lower()

    hn_queries: list[str] = []

    def fake_hn(_url, **k):
        hn_queries.append(str((k.get("params") or {}).get("query") or ""))
        return {"hits": [{
            "title": "AI agent cracks HDMI encryption with 303 monitors",
            "url": "https://mirror.test/1", "points": 420,
        }]}

    monkeypatch.setattr(heat, "_http_get_json", fake_hn)
    assert heat.fetch_hn_points(sig, timeout_sec=1.0) == 420
    assert hn_queries and "hdmi" in hn_queries[0].lower()


def test_signal_titles_prefer_original_title_for_heat_queries(monkeypatch):
    """Muse gửi evidence.title (tiêu đề gốc) → heat truy vấn bằng tiêu đề đó,
    không phải title hook sáng tạo của proposal."""
    sig = {
        "title": "The Copy Protection Held. The Keys Were in the Download.",
        "url": "https://dev.to/x",
        "metrics_json": json.dumps({"original_title": "AI agent cracks HDMI encryption with 303 monitors"}),
    }
    assert heat._signal_titles(sig)[0] == "AI agent cracks HDMI encryption with 303 monitors"

    seen: dict = {}
    rss = (
        "<rss><channel><item>"
        "<title>AI agent cracks HDMI encryption with 303 monitors - Reuters</title>"
        "<source>Reuters</source></item></channel></rss>"
    )

    def fake_get(_url, **k):
        seen["params"] = k.get("params") or {}
        return SimpleNamespace(text=rss)

    monkeypatch.setattr(heat, "_http_get", fake_get)
    assert heat.fetch_news_outlets(sig, timeout_sec=1.0) == 1
    assert "hdmi" in str(seen["params"].get("q", "")).lower()

    hn_queries: list[str] = []

    def fake_hn(_url, **k):
        hn_queries.append(str((k.get("params") or {}).get("query") or ""))
        return {"hits": [{
            "title": "AI agent cracks HDMI encryption with 303 monitors",
            "url": "https://mirror.test/1", "points": 420,
        }]}

    monkeypatch.setattr(heat, "_http_get_json", fake_hn)
    assert heat.fetch_hn_points(sig, timeout_sec=1.0) == 420
    assert hn_queries and "hdmi" in hn_queries[0].lower()


def test_owner_request_validation_and_auto_approve_to_script_job(tmp_path, monkeypatch):
    """Owner trigger: bắt buộc >15 phút; vẫn qua blind review 2/3 pass; bỏ qua
    heat gate (mode on, heat cold) → tự duyệt needs_script + tạo script job;
    trượt chấm thì rejected, không tạo job."""
    monkeypatch.setenv("VIDEO_HEAT_GATE", "on")
    st = SQLiteStore(tmp_path / "owner_req.db")
    sf.ensure(st)
    _install_fake_heat(monkeypatch, {"score": 10.0})
    psvc = prop_mod.ProposalService(st)
    base = {
        "title": "Owner request topic",
        "hook": "A $1.25 trillion company whose CEO owns zero shares.",
        "mode": "long_video", "lang": "en",
        "paradox": "Ownership is not control",
        "key_numbers": ["$1.25T valuation", "0 shares for the CEO"],
        "visual_scenes": ["Board room", "Cap table"],
        "angle": "3d_exploded five acts",
        "source_url": "https://example.test/owner-src",
        "source_note": "Hints: 0:26 fired; 1:02 770 staff letter",
        "style_profile": "3d_exploded",
    }
    with pytest.raises(ProposalError) as e900:
        psvc.create_owner_request({**base, "target_seconds": 900})
    assert (e900.value.status_code, e900.value.code) == (422, "validation_error")
    with pytest.raises(ProposalError):
        psvc.create_owner_request({**base, "target_seconds": 1080, "mode": "news"})

    out = psvc.create_owner_request({**base, "target_seconds": 1080}, caller="owner")
    p = out["proposal"]
    assert p["origin"] == "owner_request" and p["priority"] == 1 and p["status"] == "proposed"
    assert p["target_seconds"] == 1080.0
    pid = p["id"]

    o1 = psvc.submit_proposal_review("muse-02", pid, _DIMS_PASS, _COMMENT, heat_check="not_hot")
    assert o1["status"] == "under_review"
    o2 = psvc.submit_proposal_review("muse-03", pid, _DIMS_PASS, _COMMENT, heat_check="not_hot")
    assert o2["status"] == "needs_script"
    assert o2["origin"] == "owner_request"
    job = o2.get("script_factory_job")
    assert job and job["stage"] == "needs_research"
    row = st.query_one(
        "SELECT stage, target_seconds FROM script_factory_jobs WHERE proposal_id=?", (pid,)
    )
    assert row["stage"] == "needs_research" and row["target_seconds"] == 1080.0

    # Chấm trượt (dù owner trigger) → rejected, không tạo job.
    out2 = psvc.create_owner_request(
        {**base, "title": "Owner request topic fail",
         "source_url": "https://example.test/owner-src-2", "target_seconds": 1080},
        caller="owner",
    )
    pid2 = out2["proposal"]["id"]
    low = {"paradox_hook": 2.0, "visualizability": 1.5, "data_richness": 1.0, "evergreen_appeal": 1.0}
    psvc.submit_proposal_review("muse-02", pid2, low, _COMMENT, heat_check="not_hot")
    o3 = psvc.submit_proposal_review("muse-03", pid2, low, _COMMENT, heat_check="not_hot")
    assert o3["status"] == "rejected"
    assert st.query_one(
        "SELECT 1 AS x FROM script_factory_jobs WHERE proposal_id=?", (pid2,)
    ) is None


def test_owner_request_route_validation_and_create(client, admin, store_fixture):
    suffix = f"owner-route-{time.time_ns()}"
    body = {
        "title": f"Owner route topic {suffix}",
        "hook": "A paradox hook that stands on its own in one sentence.",
        "mode": "long_video", "lang": "en", "target_seconds": 900,
        "paradox": "Ownership is not control",
        "key_numbers": ["$1.25T", "0 shares"],
        "visual_scenes": ["Board room", "Cap table"],
        "source_url": f"https://example.test/{suffix}",
        "style_profile": "3d_exploded",
    }
    r = client.post("/api/v1/owner/request-proposal", headers=admin, json=body)
    assert r.status_code == 422, r.text
    body["target_seconds"] = 1080
    r2 = client.post("/api/v1/owner/request-proposal", headers=admin, json=body)
    assert r2.status_code == 200, r2.text
    j = r2.json()
    assert j["proposal"]["origin"] == "owner_request"
    assert j["proposal"]["target_seconds"] == 1080.0
    # Dọn để không ảnh hưởng các test khác dùng chung store toàn cục.
    store_fixture.execute("UPDATE muse_proposals SET status='rejected' WHERE id=?", (j["proposal"]["id"],))
