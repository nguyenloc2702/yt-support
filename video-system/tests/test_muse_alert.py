"""Unit test cho service_muse_alert — "muse im lặng thì báo owner".

Gọi thẳng service trên `store_fixture` (store process-global) và luôn truyền
`now_ts` để không phụ thuộc đồng hồ. Mỗi test dọn `muse_alerts` +
`muse_presence` + `muse_identities` trước/sau để không rò row sang test khác.

Điểm khó của module là *không* báo: muse chưa từng báo danh phải im lặng tuyệt
đối, và quét lại cùng một đợt không được gửi thêm.
"""
from __future__ import annotations

import pytest

from backend.app.service_muse_alert import (
    DEFAULT_THRESHOLD_SEC,
    MIN_AGE_BEFORE_ALERT_SEC,
    MuseAlertError,
    _reset_recovery_memory,
    ack_alert,
    format_message,
    format_recovery_message,
    recent_alerts,
    scan_and_alert,
)

BASE_TS = 1_000_000.0


def _add_identity(store, name, scope="ingest", active=1):
    store.execute(
        "INSERT INTO muse_identities"
        " (id, name, code_hash, scope, active, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (f"mus_{name}", name, f"hash_{name}", scope, active, 0.0),
    )


def _add_presence(store, name, last_seen, state="working",
                  item_id=None, shot_index=None, note=None):
    store.execute(
        "INSERT INTO muse_presence"
        " (identity, state, item_id, shot_index, note, last_seen)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (name, state, item_id, shot_index, note, last_seen),
    )


def _alert_rows(store):
    return store.query("SELECT * FROM muse_alerts ORDER BY created_at, rowid")


def _alert_then_recover(store, sent):
    """Alert một đợt ở BASE_TS, rồi cho muse báo danh lại ở BASE_TS + 10.

    Trả về kết quả lượt quét thứ hai (lượt phải phát hiện hồi phục).
    """
    _add_identity(store, "muse-07")
    _add_presence(store, "muse-07", last_seen=BASE_TS - 900)
    scan_and_alert(store, send=sent.append, threshold_sec=600, now_ts=BASE_TS)
    store.execute("UPDATE muse_presence SET last_seen=? WHERE identity=?",
                  (BASE_TS + 10, "muse-07"))
    return scan_and_alert(store, send=sent.append, threshold_sec=600,
                          now_ts=BASE_TS + 10)


@pytest.fixture()
def muse_store(store_fixture, monkeypatch):
    monkeypatch.delenv("MUSE_ALERT_THRESHOLD_SEC", raising=False)
    monkeypatch.delenv("VIDEO_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("VIDEO_TELEGRAM_CHAT_ID", raising=False)

    def wipe():
        for table in ("muse_alerts", "muse_presence", "muse_identities"):
            store_fixture.execute(f"DELETE FROM {table}")
        _reset_recovery_memory()

    wipe()
    yield store_fixture
    wipe()


# 1. Chưa từng báo danh = vắng mặt, không phải im lặng.
def test_never_seen_muse_is_not_alerted(muse_store):
    store = muse_store
    _add_identity(store, "muse-new")

    out = scan_and_alert(store, send=lambda _text: None, now_ts=BASE_TS)

    assert out["alerted"] == []
    assert out["skipped"] == "no_new_alerts"
    assert out["sent"] is False
    assert _alert_rows(store) == []


# 2. Im 900s, threshold 600 → đúng 1 alert, 1 row.
def test_silent_muse_alerts_once(muse_store):
    store = muse_store
    _add_identity(store, "muse-07")
    _add_presence(store, "muse-07", last_seen=BASE_TS - 900,
                  item_id="itm_84c352ab12cd", shot_index=3)
    sent: list[str] = []

    out = scan_and_alert(store, send=sent.append, threshold_sec=600,
                         now_ts=BASE_TS)

    assert out["checked"] == 1
    assert out["stale"] == 1
    assert len(out["alerted"]) == 1
    assert out["alerted"][0]["identity"] == "muse-07"
    assert out["alerted"][0]["episode_started"] == BASE_TS - 900
    assert out["sent"] is True
    assert out["skipped"] is None
    assert out["threshold_sec"] == 600

    rows = _alert_rows(store)
    assert len(rows) == 1
    assert rows[0]["identity"] == "muse-07"
    assert rows[0]["episode_started"] == BASE_TS - 900
    assert rows[0]["age_sec"] == 900
    assert rows[0]["acked_at"] is None
    assert len(sent) == 1


# 2b. Ngưỡng cảnh báo KHÔNG được phụ thuộc MUSE_STALE_SEC của dashboard.
# Regression: bản đầu dùng `muse["is_stale"]` của live_muses(), nên khi owner
# nâng MUSE_STALE_SEC lên 3600 thì muse im 900s không bao giờ cảnh báo dù đã
# vượt ngưỡng alert 600s.
def test_alert_threshold_is_independent_of_dashboard_stale_env(
        muse_store, monkeypatch):
    monkeypatch.setenv("MUSE_STALE_SEC", "3600")
    store = muse_store
    _add_identity(store, "muse-07")
    _add_presence(store, "muse-07", last_seen=BASE_TS - 900)
    sent: list[str] = []

    out = scan_and_alert(store, send=sent.append, threshold_sec=600,
                         now_ts=BASE_TS)

    assert out["alerted"], "im 900s > ngưỡng 600s phải cảnh báo, bất kể MUSE_STALE_SEC"
    assert len(sent) == 1


# 3. Quét lần hai cùng đợt → không alert mới, không gửi thêm, vẫn 1 row.
def test_second_scan_is_a_no_op(muse_store):
    store = muse_store
    _add_identity(store, "muse-07")
    _add_presence(store, "muse-07", last_seen=BASE_TS - 900)
    sent: list[str] = []

    first = scan_and_alert(store, send=sent.append, now_ts=BASE_TS)
    second = scan_and_alert(store, send=sent.append, now_ts=BASE_TS + 300)

    assert len(first["alerted"]) == 1
    assert second["alerted"] == []
    assert second["skipped"] == "no_new_alerts"
    assert second["sent"] is False
    assert len(sent) == 1
    assert len(_alert_rows(store)) == 1


# 4. Heartbeat lại rồi im tiếp → đợt mới, row mới.
def test_new_heartbeat_starts_a_new_episode(muse_store):
    store = muse_store
    _add_identity(store, "muse-07")
    _add_presence(store, "muse-07", last_seen=BASE_TS - 900)

    scan_and_alert(store, send=lambda _text: None, now_ts=BASE_TS)

    # Muse báo danh lại tại BASE_TS + 50, rồi im tới BASE_TS + 1000.
    store.execute("UPDATE muse_presence SET last_seen=? WHERE identity=?",
                  (BASE_TS + 50, "muse-07"))
    out = scan_and_alert(store, send=lambda _text: None, now_ts=BASE_TS + 1000)

    assert len(out["alerted"]) == 1
    assert out["alerted"][0]["episode_started"] == BASE_TS + 50
    rows = _alert_rows(store)
    assert len(rows) == 2
    assert {row["episode_started"] for row in rows} == {BASE_TS - 900,
                                                        BASE_TS + 50}


# 5. Threshold: env hợp lệ được dùng; env hỏng rơi về mặc định; sàn 120s.
def test_threshold_from_env(muse_store, monkeypatch):
    store = muse_store
    _add_identity(store, "muse-07")
    _add_presence(store, "muse-07", last_seen=BASE_TS - 400)

    monkeypatch.setenv("MUSE_ALERT_THRESHOLD_SEC", "300")
    out = scan_and_alert(store, send=lambda _text: None, now_ts=BASE_TS)
    assert out["threshold_sec"] == 300
    assert len(out["alerted"]) == 1  # 400s >= 300s


@pytest.mark.parametrize("raw", ["abc", "0", "-5", "", "  "])
def test_malformed_threshold_env_falls_back(muse_store, monkeypatch, raw):
    store = muse_store
    monkeypatch.setenv("MUSE_ALERT_THRESHOLD_SEC", raw)

    out = scan_and_alert(store, send=lambda _text: None, now_ts=BASE_TS)

    assert out["threshold_sec"] == DEFAULT_THRESHOLD_SEC


def test_tiny_threshold_is_raised_to_minimum(muse_store):
    store = muse_store

    out = scan_and_alert(store, send=lambda _text: None, threshold_sec=30,
                         now_ts=BASE_TS)

    assert out["threshold_sec"] == MIN_AGE_BEFORE_ALERT_SEC
    assert MIN_AGE_BEFORE_ALERT_SEC == 120


# 6. Không cấu hình Telegram → không gửi, nhưng vẫn ghi row.
def test_missing_telegram_config_still_records(muse_store):
    store = muse_store
    _add_identity(store, "muse-07")
    _add_presence(store, "muse-07", last_seen=BASE_TS - 900)

    out = scan_and_alert(store, now_ts=BASE_TS)

    assert out["sent"] is False
    assert out["skipped"] == "telegram_not_configured"
    assert len(out["alerted"]) == 1
    assert len(_alert_rows(store)) == 1


# 7. Sender ném lỗi → scan không ném, trả send_failed, row vẫn còn.
def test_send_failure_is_swallowed(muse_store):
    store = muse_store
    _add_identity(store, "muse-07")
    _add_presence(store, "muse-07", last_seen=BASE_TS - 900)

    def boom(_text):
        raise RuntimeError("telegram down")

    out = scan_and_alert(store, send=boom, now_ts=BASE_TS)

    assert out["sent"] is False
    assert out["skipped"] == "send_failed"
    assert len(_alert_rows(store)) == 1


# 8. format_message: escape HTML, cap 10 dòng, bỏ phần job khi item_id null.
def test_format_message_escapes_and_caps():
    alerts = []
    for i in range(12):
        alerts.append({
            "identity": f"muse-{i:02d}",
            "age_sec": 840,
            "item_id": "itm_84c352ab12cd",
            "shot_index": i,
        })

    text = format_message(alerts)
    bullet_lines = [ln for ln in text.splitlines() if ln.startswith("•")]

    assert text.startswith("⚠️ 12 muse im lặng quá 10 phút")
    assert len(bullet_lines) == 10
    assert "… và 2 con khác" in text
    assert text.endswith("Xem: https://vidfac.gacdero.vn/muse")
    assert "<b>muse-00</b>" in text
    assert "itm_84c352…#0" in text
    assert "im 14 phút" in text


def test_format_message_escapes_agent_controlled_name():
    text = format_message([{
        "identity": "<script>alert(1)</script>",
        "age_sec": 600,
        "item_id": None,
        "shot_index": None,
    }])

    assert "<script>" not in text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in text


def test_format_message_omits_job_when_item_is_null():
    text = format_message([{
        "identity": "muse-x",
        "age_sec": 600,
        "item_id": None,
        "shot_index": 4,
    }])

    line = next(ln for ln in text.splitlines() if ln.startswith("•"))
    assert line == "• <b>muse-x</b> — im 10 phút"
    assert "#" not in line


# 9. ack_alert: set một lần, idempotent, 404 khi không có.
def test_ack_alert_sets_once_and_is_idempotent(muse_store):
    store = muse_store
    _add_identity(store, "muse-07")
    _add_presence(store, "muse-07", last_seen=BASE_TS - 900)
    out = scan_and_alert(store, send=lambda _text: None, now_ts=BASE_TS)
    alert_id = out["alerted"][0]["id"]

    first = ack_alert(store, alert_id, "owner", now_ts=BASE_TS + 10)
    second = ack_alert(store, alert_id, "owner", now_ts=BASE_TS + 999)

    assert first["is_acked"] is True
    assert first["acked_at"] == BASE_TS + 10
    assert second["acked_at"] == BASE_TS + 10  # không ghi đè
    assert len(_alert_rows(store)) == 1


def test_ack_alert_unknown_id_raises_404(muse_store):
    with pytest.raises(MuseAlertError) as exc:
        ack_alert(muse_store, "mal_does_not_exist", "owner", now_ts=BASE_TS)

    assert exc.value.status_code == 404
    assert exc.value.code == "alert_not_found"


# 10. recent_alerts: mới nhất trước, kẹp limit.
def test_recent_alerts_newest_first_and_clamped(muse_store):
    store = muse_store
    for i in range(3):
        store.execute(
            "INSERT INTO muse_alerts"
            " (id, identity, episode_started, age_sec, item_id, shot_index,"
            "  created_at, acked_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
            (f"mal_{i}", "muse-07", BASE_TS + i, 900, None, None, BASE_TS + i),
        )

    rows = recent_alerts(store, limit=50)
    assert [row["id"] for row in rows] == ["mal_2", "mal_1", "mal_0"]
    assert rows[0]["is_acked"] is False

    assert len(recent_alerts(store, limit=0)) == 1
    assert len(recent_alerts(store, limit=-5)) == 1
    assert len(recent_alerts(store, limit=500)) == 3


# ---------------------------------------------------------------------------
# Recovery: "muse đã sống lại". Schema không có cột recovered_at nên dedupe
# nằm trong bộ nhớ process — xem test restart ở cuối.
# ---------------------------------------------------------------------------

# R1. Alert → muse báo danh lại → lượt quét sau trả về `recovered` và gửi
# đúng một message hồi phục.
def test_recovery_is_detected_and_sent_once(muse_store):
    store = muse_store
    sent: list[str] = []

    out = _alert_then_recover(store, sent)

    assert len(out["recovered"]) == 1
    assert out["recovered"][0]["identity"] == "muse-07"
    assert out["recovered"][0]["episode_started"] == BASE_TS - 900
    assert out["alerted"] == []
    assert out["sent"] is True
    assert len(sent) == 2  # 1 alert + 1 recovery
    assert sent[1].startswith("✅ 1 muse đã báo danh lại")
    assert "im 15 phút, đã sống lại" in sent[1]


# R2. Quét lại sau khi đã báo hồi phục → không gửi thêm message thứ hai.
def test_second_scan_after_recovery_sends_nothing(muse_store):
    store = muse_store
    sent: list[str] = []
    _alert_then_recover(store, sent)

    again = scan_and_alert(store, send=sent.append, threshold_sec=600,
                           now_ts=BASE_TS + 20)

    assert again["recovered"] == []
    assert again["alerted"] == []
    assert again["sent"] is False
    assert again["skipped"] == "no_new_alerts"
    assert len(sent) == 2


# R3. Muse chưa từng bị alert (chỉ heartbeat bình thường) không bao giờ vào
# `recovered`.
def test_healthy_muse_never_reports_recovery(muse_store):
    store = muse_store
    _add_identity(store, "muse-ok")
    _add_presence(store, "muse-ok", last_seen=BASE_TS)

    out = scan_and_alert(store, send=lambda _text: None, now_ts=BASE_TS)

    assert out["recovered"] == []
    assert out["alerted"] == []
    assert out["skipped"] == "no_new_alerts"


# R4. Hồi phục rồi im tiếp → đợt MỚI, alert lại với episode_started mới.
def test_new_silence_after_recovery_alerts_again(muse_store):
    store = muse_store
    sent: list[str] = []
    _alert_then_recover(store, sent)

    out = scan_and_alert(store, send=sent.append, threshold_sec=600,
                         now_ts=BASE_TS + 10 + 900)

    assert len(out["alerted"]) == 1
    assert out["alerted"][0]["episode_started"] == BASE_TS + 10
    assert out["recovered"] == []
    rows = _alert_rows(store)
    assert len(rows) == 2
    assert {row["episode_started"] for row in rows} == {BASE_TS - 900,
                                                        BASE_TS + 10}


# R5. Message hồi phục escape identity do agent kiểm soát.
def test_recovery_message_escapes_identity():
    text = format_recovery_message([{
        "identity": "<script>alert(1)</script>",
        "age_sec": 600,
    }])

    assert "<script>" not in text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in text


# R6. `sent` True khi chỉ có hồi phục được gửi (không có alert mới).
def test_sent_true_when_only_recovery_was_sent(muse_store):
    store = muse_store
    sent: list[str] = []
    out = _alert_then_recover(store, sent)

    assert out["alerted"] == []
    assert len(out["recovered"]) == 1
    assert out["sent"] is True


# R7. Không cấu hình Telegram → vẫn xử lý hồi phục, skipped báo rõ.
def test_recovery_handled_when_telegram_not_configured(muse_store):
    store = muse_store
    _add_identity(store, "muse-07")
    _add_presence(store, "muse-07", last_seen=BASE_TS - 900)
    first = scan_and_alert(store, threshold_sec=600, now_ts=BASE_TS)
    assert first["skipped"] == "telegram_not_configured"

    store.execute("UPDATE muse_presence SET last_seen=? WHERE identity=?",
                  (BASE_TS + 10, "muse-07"))
    out = scan_and_alert(store, threshold_sec=600, now_ts=BASE_TS + 10)

    assert len(out["recovered"]) == 1
    assert out["sent"] is False
    assert out["skipped"] == "telegram_not_configured"


# R8. Hệ quả restart đã document: dedupe nằm trong bộ nhớ nên restart làm mất
# trí nhớ ⇒ một đợt đã báo hồi phục CÓ THỂ bị báo lại đúng một lần, miễn là
# muse vẫn sống và chưa có đợt im lặng mới. Đây là hành vi cố ý, không phải bug.
def test_recovery_survives_restart(muse_store):
    """Restart KHÔNG được gửi lại tin "đã sống lại".

    Bản đầu dedupe bằng set trong RAM nên restart làm mất trí nhớ và gửi lại
    đúng một lần. Từ 2026-11-30 mốc nằm ở cột `muse_alerts.recovered_at`, nên
    test này khoá lại: sau restart, lượt quét thấy 0 đợt mới.
    """
    store = muse_store
    sent: list[str] = []
    first = _alert_then_recover(store, sent)
    assert len(first["recovered"]) == 1
    assert len(sent) == 2

    _reset_recovery_memory()  # no-op, giữ cho test cũ khỏi vỡ tên

    after = scan_and_alert(store, send=sent.append, threshold_sec=600,
                           now_ts=BASE_TS + 20)

    assert after["recovered"] == []
    assert after["sent"] is False
    assert len(sent) == 2, "restart không được sinh thêm tin"

    row = store.query_one("SELECT recovered_at FROM muse_alerts")
    assert row["recovered_at"] is not None
