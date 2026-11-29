"""Unit test `service_rate_limit` — không HTTP, gọi thẳng module.

Bảng `muse_rate_events` là của store toàn cục nên fixture autouse dọn sạch
trước/sau mỗi test: row của test trước sẽ làm count sai.
"""
from __future__ import annotations

import uuid

import pytest

from backend.app import service_rate_limit as rl
from backend.app.service_rate_limit import (
    DEFAULT_LIMITS,
    RateLimitError,
    _prune,
    check,
    limits_from_env,
    record,
)

WINDOW = 3600


def _ident(prefix: str = "muse-test") -> str:
    """Identity riêng từng test — tránh dính budget giữa các test."""
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@pytest.fixture(autouse=True)
def _clean_events(store_fixture):
    store_fixture.execute("DELETE FROM muse_rate_events")
    yield
    store_fixture.execute("DELETE FROM muse_rate_events")


def _count(store, identity=None, action=None) -> int:
    sql = "SELECT COUNT(*) AS n FROM muse_rate_events"
    where, params = [], ()
    if identity is not None:
        where.append("identity=?")
        params += (identity,)
    if action is not None:
        where.append("action=?")
        params += (action,)
    if where:
        sql += " WHERE " + " AND ".join(where)
    return int(store.query_one(sql, params)["n"])


def test_under_limit_returns_count(store_fixture):
    who = _ident()
    for i in range(3):
        record(store_fixture, who, "upload", now_ts=1000.0 + i)
    assert check(store_fixture, who, "upload", now_ts=1005.0) == 3


def test_at_limit_raises_with_retry_after(store_fixture):
    who = _ident()
    limits = {"upload": (2, WINDOW)}
    record(store_fixture, who, "upload", now_ts=1000.0)
    record(store_fixture, who, "upload", now_ts=2000.0)
    with pytest.raises(RateLimitError) as exc:
        check(store_fixture, who, "upload", now_ts=2000.0, limits=limits)
    err = exc.value
    assert err.status_code == 429
    assert err.action == "upload"
    assert err.limit == 2
    assert err.window_sec == WINDOW
    # event cũ nhất (1000) ra khỏi cửa sổ tại 1000+3600 → chờ 2600s
    assert err.retry_after == 2600
    assert "upload" in str(err)
    assert "Thử lại sau 2600s" in str(err)


def test_retry_after_rounds_up_and_is_at_least_one(store_fixture):
    who = _ident()
    limits = {"upload": (1, WINDOW)}
    record(store_fixture, who, "upload", now_ts=1000.0)
    with pytest.raises(RateLimitError) as exc:
        check(store_fixture, who, "upload", now_ts=1000.2, limits=limits)
    # 1000+3600-1000.2 = 3599.8 → ceil = 3600
    assert exc.value.retry_after == 3600


def test_events_older_than_window_not_counted(store_fixture):
    who = _ident()
    record(store_fixture, who, "review", now_ts=100.0)
    record(store_fixture, who, "review", now_ts=5000.0)
    assert check(store_fixture, who, "review", now_ts=5000.0) == 1


def test_boundary_exactly_window_old_is_excluded(store_fixture):
    who = _ident()
    record(store_fixture, who, "claim", now_ts=1000.0)
    # đúng window_sec tuổi → ngoài cửa sổ (strict `>`)
    assert check(store_fixture, who, "claim", now_ts=1000.0 + WINDOW) == 0
    # nhỏ hơn 1 giây vẫn còn trong cửa sổ
    assert check(store_fixture, who, "claim", now_ts=1000.0 + WINDOW - 1) == 1


def test_check_writes_nothing(store_fixture):
    who = _ident()
    record(store_fixture, who, "heartbeat", now_ts=1000.0)
    before = _count(store_fixture)
    for _ in range(5):
        check(store_fixture, who, "heartbeat", now_ts=1010.0)
    assert _count(store_fixture) == before


def test_env_override_changes_limit(store_fixture, monkeypatch):
    who = _ident()
    monkeypatch.setenv("MUSE_RATE_UPLOAD_PER_HOUR", "1")
    assert limits_from_env()["upload"] == (1, WINDOW)
    record(store_fixture, who, "upload", now_ts=1000.0)
    with pytest.raises(RateLimitError):
        check(store_fixture, who, "upload", now_ts=1001.0)


def test_malformed_env_falls_back_to_default(monkeypatch):
    for bad in ("abc", "", "  ", "-5", "0", "12.5", None):
        env = {} if bad is None else {"MUSE_RATE_UPLOAD_PER_HOUR": bad}
        assert limits_from_env(env)["upload"] == DEFAULT_LIMITS["upload"], bad
    # env tốt vẫn ăn, các action khác giữ mặc định
    good = limits_from_env({"MUSE_RATE_REVIEW_PER_HOUR": "7"})
    assert good["review"] == (7, WINDOW)
    assert good["upload"] == DEFAULT_LIMITS["upload"]


def test_unknown_action_raises_key_error(store_fixture):
    who = _ident()
    with pytest.raises(KeyError):
        check(store_fixture, who, "delete_everything")
    with pytest.raises(KeyError):
        record(store_fixture, who, "delete_everything")


def test_prune_removes_only_older_than_24h(store_fixture):
    who = _ident()
    now_ts = 200_000.0
    old = now_ts - 24 * 3600 - 10
    edge = now_ts - 24 * 3600  # đúng 24h → giữ (strict `<`)
    fresh = now_ts - 60
    for ts in (old, edge, fresh):
        record(store_fixture, who, "upload", now_ts=ts)
    other = _ident()
    record(store_fixture, other, "upload", now_ts=old)  # identity khác: không đụng

    removed = _prune(store_fixture, who, now_ts)

    assert removed == 1
    assert _count(store_fixture, who) == 2
    assert _count(store_fixture, other) == 1


def test_identities_do_not_share_budget(store_fixture):
    a, b = _ident("muse-01"), _ident("muse-02")
    limits = {"upload": (2, WINDOW)}
    record(store_fixture, a, "upload", now_ts=1000.0)
    record(store_fixture, a, "upload", now_ts=1001.0)
    with pytest.raises(RateLimitError):
        check(store_fixture, a, "upload", now_ts=1002.0, limits=limits)
    assert check(store_fixture, b, "upload", now_ts=1002.0, limits=limits) == 0
    record(store_fixture, b, "upload", now_ts=1003.0)
    assert check(store_fixture, b, "upload", now_ts=1004.0, limits=limits) == 1


def test_actions_have_separate_budgets(store_fixture):
    who = _ident()
    limits = {"upload": (1, WINDOW), "review": (1, WINDOW)}
    record(store_fixture, who, "upload", now_ts=1000.0)
    # upload đã cạn nhưng review của cùng muse vẫn còn
    assert check(store_fixture, who, "review", now_ts=1001.0, limits=limits) == 0


def test_default_limits_shape():
    assert set(DEFAULT_LIMITS) == {"upload", "review", "claim", "heartbeat"}
    assert DEFAULT_LIMITS["upload"] == (60, 3600)
    assert DEFAULT_LIMITS["review"] == (300, 3600)
    assert DEFAULT_LIMITS["claim"] == (600, 3600)
    assert DEFAULT_LIMITS["heartbeat"] == (600, 3600)
    assert rl.PRUNE_AFTER_SEC == 24 * 3600
