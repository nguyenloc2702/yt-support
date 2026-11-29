"""Cảnh báo khi muse im lặng quá lâu (plan_muse_ops_v1, mục A mở rộng).

Vì sao cần: một muse chết giữa lúc gen không để lại tín hiệu nào — owner chỉ
biết khi job đứng. Module này quét `live_muses()` theo lịch, ghi một row vào
`muse_alerts` cho mỗi *đợt im lặng*, và gửi đúng một message Telegram cho đợt
đó.

Chống spam nằm ở DB, không ở bộ nhớ: UNIQUE(identity, episode_started) +
`INSERT OR IGNORE` ⇒ quét 5 phút/lần suốt nhiều giờ vẫn đúng 1 row/đợt, và
process restart không gửi lại (row đã có sẵn).

Nguyên tắc quan trọng nhất — *không* báo:
- Muse chưa từng báo danh (`last_seen is None`) không phải "im lặng", nó là
  "vắng mặt". Deploy mới cả 54 con đều chưa báo danh; báo chúng là bắn 54 tin
  về một hệ thống chưa khởi động.
- Chỉ báo khi `age_sec >= threshold` (không phụ thuộc `MUSE_STALE_SEC` của
  dashboard), và threshold luôn bị nâng
  lên tối thiểu `MIN_AGE_BEFORE_ALERT_SEC` để jitter vài giây không page owner.
"""
from __future__ import annotations

import html
import logging
import threading
import time
import os
from typing import Callable

import httpx

from .service_muse_presence import live_muses
from .store import new_id, now

log = logging.getLogger("video_system.muse_alert")

DEFAULT_THRESHOLD_SEC = 600          # 10 phút im lặng
MIN_AGE_BEFORE_ALERT_SEC = 120       # chống báo nhầm khi muse vừa mới khởi động

# Một đợt outage 54 con không được biến thành message 54 dòng.
MAX_MESSAGE_LINES = 10
MUSE_PAGE_URL = "https://vidfac.gacdero.vn/muse"

_SELECT_COLS = ("id, identity, episode_started, age_sec, item_id, shot_index,"
                " created_at, acked_at")


class MuseAlertError(Exception):
    """Lỗi nghiệp vụ — route đổi thành ApiError(status, message, code)."""

    def __init__(self, status_code: int, message: str, code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


# -- threshold ---------------------------------------------------------------

def _resolve_threshold(threshold_sec: int | None) -> int:
    """Arg → env MUSE_ALERT_THRESHOLD_SEC → DEFAULT_THRESHOLD_SEC.

    Env hỏng (`abc`, `0`, `-5`) rơi về mặc định chứ không ném — một lỗi gõ
    trong `.env` không được làm chết job quét nền. Sau đó nâng sàn lên
    `MIN_AGE_BEFORE_ALERT_SEC`: threshold 30s sẽ page owner mỗi lần jitter.
    """
    value = threshold_sec
    if value is None:
        value = DEFAULT_THRESHOLD_SEC
        raw = os.environ.get("MUSE_ALERT_THRESHOLD_SEC")
        if raw is not None and raw.strip():
            try:
                value = int(raw)
            except (TypeError, ValueError):
                value = DEFAULT_THRESHOLD_SEC
    if not isinstance(value, int) or value <= 0:
        value = DEFAULT_THRESHOLD_SEC
    return max(value, MIN_AGE_BEFORE_ALERT_SEC)


# -- transport ---------------------------------------------------------------

def _telegram_configured() -> bool:
    return bool(os.environ.get("VIDEO_TELEGRAM_BOT_TOKEN", "").strip()
                and os.environ.get("VIDEO_TELEGRAM_CHAT_ID", "").strip())


def _send_telegram(text: str) -> None:
    """Sender mặc định. Chỉ được gọi sau khi `_telegram_configured()` đã True."""
    token = os.environ["VIDEO_TELEGRAM_BOT_TOKEN"].strip()
    chat_id = os.environ["VIDEO_TELEGRAM_CHAT_ID"].strip()
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    with httpx.Client(timeout=15.0) as client:
        resp = client.post(url, json={
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        })
    resp.raise_for_status()


# -- format ------------------------------------------------------------------

def _format_duration(sec: float) -> str:
    total = int(sec)
    if total < 60:
        return f"{total} giây"
    minutes = total // 60
    if minutes < 60:
        return f"{minutes} phút"
    hours, mins = divmod(minutes, 60)
    return f"{hours} giờ {mins} phút" if mins else f"{hours} giờ"


def _short_item(item_id: str) -> str:
    # id đầy đủ 16 ký tự làm dòng tràn trên mobile; 10 ký tự đủ phân biệt.
    return item_id if len(item_id) <= 10 else item_id[:10] + "…"


def format_message(alerts: list[dict], threshold_sec: int | None = None) -> str:
    """Telegram HTML. Mọi giá trị động đều escape — tên muse / note do agent gửi."""
    # Dùng ngưỡng ĐÃ chốt của lượt quét này; nếu không truyền mới tự suy ra.
    # Trước đây luôn tự suy ⇒ khi ngưỡng bị nâng lên sàn 120s, tin nhắn vẫn
    # ghi "quá 10 phút" — sai số so với thứ vừa kích hoạt cảnh báo.
    minutes = max(1, _resolve_threshold(threshold_sec) // 60)
    lines = [f"⚠️ {len(alerts)} muse im lặng quá {minutes} phút", ""]
    for alert in alerts[:MAX_MESSAGE_LINES]:
        name = html.escape(str(alert.get("identity") or "?"))
        age = alert.get("age_sec") or 0
        line = f"• <b>{name}</b> — im {_format_duration(float(age))}"
        item_id = alert.get("item_id")
        if item_id:
            line += f" · {html.escape(_short_item(str(item_id)))}"
            shot_index = alert.get("shot_index")
            if shot_index is not None:
                line += f"#{int(shot_index)}"
        note = alert.get("note")
        if note:
            line += f" · <i>{html.escape(str(note))}</i>"
        lines.append(line)
    overflow = len(alerts) - MAX_MESSAGE_LINES
    if overflow > 0:
        lines.append(f"… và {overflow} con khác")
    lines += ["", f"Xem: {MUSE_PAGE_URL}"]
    return "\n".join(lines)


# -- scan --------------------------------------------------------------------

def _alert_row(row: dict) -> dict:
    return {
        "id": row["id"],
        "identity": row["identity"],
        "episode_started": row["episode_started"],
        "age_sec": row["age_sec"],
        "item_id": row["item_id"],
        "shot_index": row["shot_index"],
        "created_at": row["created_at"],
        "acked_at": row["acked_at"],
        "is_acked": row["acked_at"] is not None,
    }


def scan_and_alert(store, *, send: Callable[[str], None] | None = None,
                   threshold_sec: int | None = None,
                   now_ts: float | None = None) -> dict:
    """Quét muse treo, ghi row cho đợt mới, gửi 1 message cho các row mới.

    `alerted` chỉ chứa row vừa được chèn (`rowcount > 0`), nên quét lại cùng
    một đợt không bao giờ gửi thêm. Không bao giờ ném vì lỗi gửi — đây là job
    nền, một exception sẽ giết vòng scheduler.
    """
    threshold = _resolve_threshold(threshold_sec)
    if now_ts is None:
        now_ts = now()

    live = live_muses(store, now_ts=now_ts)
    muses = live["muses"]
    alerted: list[dict] = []

    for muse in muses:
        last_seen = muse["last_seen"]
        if last_seen is None:
            # Chưa từng báo danh = vắng mặt, không phải im lặng. Bỏ qua.
            continue
        age = muse["age_sec"]
        # KHÔNG dùng `is_stale`: nó do env MUSE_STALE_SEC của dashboard quyết
        # định (mặc định 300s). Nếu owner nâng ngưỡng dashboard lên 3600s thì
        # muse im 900s sẽ không bao giờ cảnh báo dù vượt ngưỡng alert 600s —
        # cảnh báo phải tự quyết theo ngưỡng của chính nó.
        if age is None or age < threshold:
            continue
        row_id = new_id("mal")
        inserted = store.execute(
            "INSERT OR IGNORE INTO muse_alerts"
            " (id, identity, episode_started, age_sec, item_id, shot_index,"
            "  created_at, acked_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
            (row_id, muse["name"], last_seen, age, muse["item_id"],
             muse["shot_index"], now_ts),
        )
        if inserted > 0:
            alerted.append({
                "id": row_id,
                "identity": muse["name"],
                "episode_started": last_seen,
                "age_sec": age,
                "item_id": muse["item_id"],
                "shot_index": muse["shot_index"],
                "created_at": now_ts,
                "acked_at": None,
                "is_acked": False,
            })

    result = {
        "checked": len(muses),
        "stale": live["stale"],
        "alerted": alerted,
        "sent": False,
        "skipped": None,
        "threshold_sec": threshold,
    }

    if not alerted:
        result["skipped"] = "no_new_alerts"
        return result

    sender = send
    if sender is None:
        if not _telegram_configured():
            # Lịch sử alert vẫn có ích khi transport tắt — row đã ghi ở trên.
            result["skipped"] = "telegram_not_configured"
            return result
        sender = _send_telegram

    try:
        sender(format_message(alerted, threshold))
    except Exception:  # noqa: BLE001 — job nền không được chết vì 1 lần gửi
        log.exception("gửi cảnh báo muse thất bại (%d alert mới)", len(alerted))
        result["skipped"] = "send_failed"
        return result

    result["sent"] = True
    return result


# -- read / ack --------------------------------------------------------------

def recent_alerts(store, limit: int = 50) -> list[dict]:
    """Mới nhất trước. `limit` kẹp trong 1..200."""
    limit = max(1, min(int(limit), 200))
    rows = store.query(
        f"SELECT {_SELECT_COLS} FROM muse_alerts"
        " ORDER BY created_at DESC, rowid DESC LIMIT ?",
        (limit,),
    )
    return [_alert_row(row) for row in rows]


def ack_alert(store, alert_id: str, actor: str,
              *, now_ts: float | None = None) -> dict:
    """Đánh dấu owner đã xem. Idempotent: double-click trên dashboard không lỗi."""
    row = store.query_one(
        f"SELECT {_SELECT_COLS} FROM muse_alerts WHERE id=?", (alert_id,))
    if row is None:
        raise MuseAlertError(
            404, f"Không có cảnh báo {alert_id!r}.", "alert_not_found")
    if row["acked_at"] is not None:
        return _alert_row(row)

    ts = now() if now_ts is None else now_ts
    # Guard `acked_at IS NULL` giữ mốc thời gian của lần ack đầu tiên khi hai
    # request tới cùng lúc.
    store.execute(
        "UPDATE muse_alerts SET acked_at=? WHERE id=? AND acked_at IS NULL",
        (ts, alert_id),
    )
    row = store.query_one(
        f"SELECT {_SELECT_COLS} FROM muse_alerts WHERE id=?", (alert_id,))
    return _alert_row(row)


def start_alert_scheduler(store, interval_sec: int | None = None):
    """Quét muse treo định kỳ trong app (không cần cron).

    Gate `MUSE_ALERT_ENABLED` (mặc định bật; '0'/'false' để tắt) — cùng quy ước
    với các scheduler khác trong repo. Mặc định 5 phút: ngưỡng cảnh báo là 10
    phút, nên sai số phát hiện tối đa là 5 phút, đủ nhanh để owner còn kịp can
    thiệp trước khi một job đứng im cả buổi.

    Không bao giờ để exception thoát ra: một lượt quét hỏng (DB bận, Telegram
    sập) không được giết vòng lặp — nếu chết thì cảnh báo tắt im lặng, đúng kiểu
    hỏng khó phát hiện nhất.
    """
    gate = os.environ.get("MUSE_ALERT_ENABLED", "1").strip().lower()
    if gate in {"0", "false", "no", "off"}:
        log.info("muse alert scheduler disabled (MUSE_ALERT_ENABLED=%s)", gate)
        return None
    try:
        period = int(os.environ.get("MUSE_ALERT_INTERVAL_SEC") or (interval_sec or 300))
    except ValueError:
        period = interval_sec or 300
    period = max(60, period)

    def loop() -> None:
        while True:
            try:
                out = scan_and_alert(store)
                if out["alerted"]:
                    log.warning("muse alert: %d muse treo moi (sent=%s)",
                                   len(out["alerted"]), out["sent"])
            except Exception:  # noqa: BLE001 — vòng lặp phải sống
                log.exception("muse alert scan failed")
            time.sleep(period)

    thread = threading.Thread(target=loop, name="muse-alert", daemon=True)
    thread.start()
    log.info("muse alert scheduler started (every %ss)", period)
    return thread
