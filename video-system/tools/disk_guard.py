#!/usr/bin/env python3
"""Cảnh báo Telegram khi đĩa vượt ngưỡng (mặc định 85%).

Chạy bằng cron mỗi giờ. Không bao giờ xoá gì — chỉ báo.

  DISK_ALERT_PERCENT        ngưỡng %, mặc định 85
  DISK_ALERT_COOLDOWN_HOURS không nhắc lại trong bao lâu, mặc định 6
  VIDEO_TELEGRAM_BOT_TOKEN  token bot (bắt buộc để gửi)
  VIDEO_TELEGRAM_CHAT_ID    chat nhận
  VIDEO_DATA_DIR            mặc định /opt/video-system/data

Trạng thái lần báo trước lưu ở `<data>/disk_guard_state.json` để cron chạy
mỗi giờ mà không spam.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path


def data_dir() -> Path:
    d = os.environ.get("VIDEO_DATA_DIR")
    if d:
        return Path(d)
    p = Path("/opt/video-system/data")
    return p if p.exists() else Path(__file__).resolve().parents[1] / "data"


def decide(percent: float, threshold: float, last_alert: float,
           last_state: str, now: float, cooldown_sec: float) -> str:
    """Trả về 'alert' | 'recover' | 'quiet'.

    Tách khỏi I/O để test được: đây là toàn bộ luật chống spam.
    """
    if percent >= threshold:
        if last_state == "alerting" and now - last_alert < cooldown_sec:
            return "quiet"
        return "alert"
    if last_state == "alerting":
        return "recover"
    return "quiet"


def send_telegram(text: str) -> tuple[bool, str]:
    token = os.environ.get("VIDEO_TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("VIDEO_TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return False, "thiếu VIDEO_TELEGRAM_BOT_TOKEN / VIDEO_TELEGRAM_CHAT_ID"
    payload = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage", data=payload)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode() or "{}")
        if not body.get("ok"):
            return False, str(body)[:200]
        return True, "sent"
    except Exception as exc:  # noqa: BLE001 — cron không được chết vì mạng
        return False, str(exc)[:200]


def main() -> int:
    if "--test" in sys.argv:
        ok, detail = send_telegram("🔔 Test kênh cảnh báo đĩa — nếu anh thấy tin này thì cron sẽ báo được.")
        print(f"telegram test: {detail}")
        return 0 if ok else 1
    threshold = float(os.environ.get("DISK_ALERT_PERCENT", "85"))
    cooldown = float(os.environ.get("DISK_ALERT_COOLDOWN_HOURS", "6")) * 3600
    d = data_dir()
    usage = shutil.disk_usage(d)
    percent = usage.used / usage.total * 100
    free_gb = usage.free / 1e9
    total_gb = usage.total / 1e9

    state_path = d / "disk_guard_state.json"
    state = {}
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            state = {}

    now = time.time()
    action = decide(percent, threshold, float(state.get("last_alert", 0)),
                    str(state.get("state", "ok")), now, cooldown)

    objects = d / "objects"
    obj_gb = 0.0
    if objects.exists():
        for root, _dirs, files in os.walk(objects):
            for f in files:
                try:
                    obj_gb += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
        obj_gb /= 1e9

    if action == "quiet":
        print(f"disk {percent:.1f}% (ngưỡng {threshold:.0f}%) — không báo lại")
        return 0

    if action == "alert":
        text = (
            f"⚠️ <b>ĐĨA SẮP ĐẦY</b>\n"
            f"Đã dùng <b>{percent:.1f}%</b> ({usage.used/1e9:.1f}/{total_gb:.1f} GB)\n"
            f"Còn trống: <b>{free_gb:.2f} GB</b>\n"
            f"objects (clip/ảnh): {obj_gb:.2f} GB\n\n"
            f"Chạy dọn tay: <code>python /opt/video-system/tools/disk_janitor.py --apply --archive</code>\n"
            f"(cron 03:30 vẫn chạy — tin này là báo sớm)"
        )
    else:
        text = (
            f"✅ <b>Đĩa đã hạ nhiệt</b>\n"
            f"Còn <b>{percent:.1f}%</b> đã dùng, trống {free_gb:.2f} GB"
        )

    ok, detail = send_telegram(text)
    print(f"disk {percent:.1f}% — {action} — telegram: {detail}")
    if ok:
        state.update({
            "state": "alerting" if action == "alert" else "ok",
            "last_alert": now if action == "alert" else float(state.get("last_alert", 0)),
            "last_percent": round(percent, 2),
            "updated_at": now,
        })
        try:
            state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            print(f"không ghi được state: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
