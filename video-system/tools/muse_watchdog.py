#!/usr/bin/env python3
"""Watchdog đội muse — chạy mỗi 20 phút bằng systemd timer.

Vì sao ở server chứ không ở client: muse là client gọi vào từ bên ngoài. Nếu
watchdog sống trong phiên chat của owner thì đúng lúc owner đóng máy — lúc cần
nhất — nó chết. Timer systemd không phụ thuộc phiên nào.

Vì sao cần: lease cấp MỘT lần và không tự gia hạn. Muse nhận việc rồi im lặng
là việc nằm chết trong tay nó tới khi lease hết hạn — hàng chờ tưởng có người
làm, thực ra không ai làm. Đây là kiểu đứt quãng khó thấy nhất vì dashboard vẫn
hiện `state=working`.

Việc watchdog làm:
  1. Phân loại từng identity theo độ tươi của heartbeat.
  2. Identity `working` mà im > SILENT_RELEASE_SEC ⇒ NHẢ claim của nó, trả việc
     về hàng chờ. Dùng đúng `muse_visit.release_held` — cùng một luật với
     heartbeat `blocked`, không phải một đường SQL riêng.
  3. In một dòng cho journal.

Chỉ đọc + nhả claim của chính identity đã im. Không upload, không sửa artefact,
không tạo item, không đụng hàng đợi sản xuất.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

APP_ROOT = Path("/opt/video-system")
sys.path.insert(0, str(APP_ROOT))

from backend.app.store import SQLiteStore                      # noqa: E402
from backend.app import service_muse_visit as muse_visit       # noqa: E402

DB = APP_ROOT / "data" / "video_system.sqlite3"

ALIVE_SEC = 5 * 60          # còn sống
SILENT_SEC = 15 * 60        # im đáng ngờ
RELEASE_SEC = 20 * 60       # im quá lâu ⇒ nhả việc


def main() -> int:
    now = time.time()
    store = SQLiteStore(DB)

    rows = store.query(
        "SELECT identity, state, note, last_seen FROM muse_presence "
        "ORDER BY last_seen DESC")

    alive: list[str] = []
    silent: list[str] = []
    stuck: list[tuple[str, int]] = []
    released_total = 0

    for r in rows:
        ident = str(r.get("identity") or "?")
        state = str(r.get("state") or "")
        age = now - float(r.get("last_seen") or 0)
        if age <= ALIVE_SEC:
            alive.append(ident)
        elif age <= SILENT_SEC:
            silent.append(ident)
        elif state == "working":
            # Đang giữ việc mà đã im quá lâu: nhả để người khác làm.
            stuck.append((ident, int(age / 60)))
            if age > RELEASE_SEC:
                try:
                    out = muse_visit.release_held(store, ident)
                    released_total += int(out.get("total") or 0)
                except Exception as exc:  # noqa: BLE001 — watchdog không được chết
                    print(f"WATCHDOG release lỗi cho {ident}: {exc}", file=sys.stderr)

    head = (f"WATCHDOG alive={len(alive)} silent={len(silent)} "
            f"stuck={len(stuck)} released={released_total}")
    if alive:
        head += " | alive: " + ",".join(alive[:8])
    if stuck:
        head += " | STUCK: " + ",".join(f"{i}({m}m)" for i, m in stuck[:8])
        head += " | CẦN POKE"
    print(head)

    # Mã thoát khác 0 khi có người treo để `systemctl status` thấy màu vàng.
    return 2 if stuck else 0


if __name__ == "__main__":
    raise SystemExit(main())
