"""_qa_mobile.py — kiem tra tran ngang (horizontal overflow) tren mobile/desktop.

Chay:
    .venv/Scripts/python.exe tools/_qa_mobile.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BASE = "http://127.0.0.1:8011"
PIN = "997220"
PAGES = ["/todos", "/shorts", "/youtube", "/publish", "/chat", "/library"]
VIEWPORTS = [(390, 844), (1440, 900)]
OUT = Path(__file__).resolve().parent.parent / "out" / "qa_mobile"

_OVERFLOW_JS = r"""
() => {
  const iw = window.innerWidth;
  const offenders = [];
  for (const el of document.querySelectorAll('body *')) {
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) continue;
    if (r.right > iw + 2 || r.left < -2) {
      offenders.push({
        tag: el.tagName.toLowerCase(),
        id: el.id || '',
        cls: (el.className || '').toString().slice(0, 70),
        w: Math.round(r.width),
        left: Math.round(r.left),
        right: Math.round(r.right),
        scrollW: el.scrollWidth,
      });
    }
  }
  return {
    innerWidth: iw,
    docScrollWidth: document.documentElement.scrollWidth,
    bodyScrollWidth: document.body.scrollWidth,
    offenders: offenders.slice(0, 15),
  };
}
"""


def main() -> int:
    from playwright.sync_api import sync_playwright

    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        r = ctx.request.post(f"{BASE}/api/v1/auth/login", data={"pin": PIN})
        if r.status != 200:
            print(f"LOGIN FAILED {r.status}: {r.text()[:200]}", file=sys.stderr)
            return 2
        for w, h in VIEWPORTS:
            page = ctx.new_page()
            page.set_viewport_size({"width": w, "height": h})
            for path in PAGES:
                page.goto(f"{BASE}{path}", wait_until="networkidle", timeout=45000)
                page.wait_for_timeout(900)
                data = page.evaluate(_OVERFLOW_JS)
                shot = OUT / f"{w}_{path.strip('/')}.png"
                page.screenshot(path=str(shot))
                extra = {}
                if path == "/chat":
                    # render message panel client-side (no server write) to check its mobile width
                    extra = page.evaluate("""() => {
                      renderChatMessagesShell('demo-thread');
                      const t = document.getElementById('chatThreadListPanel').getBoundingClientRect();
                      const m = document.getElementById('chatMsgPanel').getBoundingClientRect();
                      const p = document.getElementById('chatMsgPanel');
                      return {threadW: Math.round(t.width), mainW: Math.round(m.width),
                              stacked: m.top >= t.bottom - 1,
                              docW: document.documentElement.scrollWidth,
                              mainScrollW: p.scrollWidth, mainClientW: p.clientWidth};
                    }""")
                    page.screenshot(path=str(OUT / f"{w}_chat_thread.png"))
                ok = data["docScrollWidth"] <= data["innerWidth"] + 2
                rows.append({
                    "viewport": f"{w}x{h}",
                    "page": path,
                    "innerWidth": data["innerWidth"],
                    "scrollWidth": data["docScrollWidth"],
                    "ok": ok,
                    "shot": str(shot),
                    "extra": extra,
                    "offenders": data["offenders"] if not ok else [],
                })
                print(f"{w}x{h} {path:9s} scrollWidth={data['docScrollWidth']:5d} "
                      f"innerWidth={data['innerWidth']:5d} {'OK' if ok else 'OVERFLOW'}"
                      + (f"  chat={extra}" if extra else ""))
            page.close()
        browser.close()

    (OUT / "report.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    bad = [r for r in rows if not r["ok"]]
    print(f"\n{len(rows) - len(bad)}/{len(rows)} OK")
    for b in bad:
        print(f"\nOVERFLOW {b['viewport']} {b['page']}")
        for o in b["offenders"][:8]:
            print("   ", o)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
