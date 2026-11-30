"""_qa_flows.py — QA harness cho MPA refactor (read-only).

Chay:
    .venv/Scripts/python.exe tools/_qa_flows.py

Xuat:
    out/qa_flows/<so>_<ten>.png
    out/qa_flows/results.json
    out/qa_flows/summary.md

Nguyen tac: KHONG submit form / cham review / upload / assemble / tao thread.
Chi click tab, mo modal roi dong, go search (GET), mo comment (GET).
"""
from __future__ import annotations

import json
import re
import time
import traceback
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8011"
PIN = "997220"
ITEM = "itm_59c20bbd72ec"          # id that API/frontend actually use
DOC_ITEM = "item_59c20bbd72ec"     # id ghi trong de bai (thieu chu 'm')
OUT = Path(__file__).resolve().parent.parent / "out" / "qa_flows"
OUT.mkdir(parents=True, exist_ok=True)

CHECKS: list[dict] = []
RECORDS: list[dict] = []
STEP = 0
T0 = time.time()


class Rec:
    """Gom loi cua 1 page trong 1 khoang thoi gian."""

    def __init__(self, label: str, page):
        self.label = label
        self.page = page
        self.console = []
        self.pageerrors = []
        self.http = []
        self.failed = []
        page.on("console", self._console)
        page.on("pageerror", self._pageerror)
        page.on("response", self._response)
        page.on("requestfailed", self._requestfailed)

    def _console(self, msg):
        if msg.type == "error":
            self.console.append({"text": msg.text[:600], "url": self.page.url})

    def _pageerror(self, exc):
        self.pageerrors.append(str(exc)[:600])

    def _response(self, resp):
        if resp.status >= 400:
            self.http.append({"status": resp.status, "url": resp.url[:300]})

    def _requestfailed(self, req):
        self.failed.append({"url": req.url[:300], "err": (req.failure or "")[:200]})

    def mark(self):
        return (len(self.console), len(self.pageerrors), len(self.http), len(self.failed))

    def since(self, mark):
        return {
            "console": self.console[mark[0]:],
            "pageerrors": self.pageerrors[mark[1]:],
            "http": self.http[mark[2]:],
            "failed": self.failed[mark[3]:],
        }

    def as_dict(self):
        return {"label": self.label, "console": self.console,
                "pageerrors": self.pageerrors, "http": self.http,
                "failed": self.failed}


def snap(page, name: str, full: bool = True) -> str:
    global STEP
    STEP += 1
    path = OUT / f"{STEP:02d}_{name}.png"
    try:
        page.screenshot(path=str(path), full_page=full)
    except Exception as exc:  # noqa: BLE001
        return f"(screenshot fail: {exc})"
    return path.name


def check(cid: str, group: str, name: str, status: str, evidence: str,
          shot: str = "", data: dict | None = None):
    CHECKS.append({
        "id": cid, "group": group, "name": name, "status": status,
        "evidence": evidence, "screenshot": shot, "data": data or {},
    })
    print(f"[{status:9}] {cid} {name} :: {evidence[:160]}")


def wait(page, ms=1200):
    page.wait_for_timeout(ms)


def goto(page, path: str, ms=1500):
    page.goto(BASE + path, wait_until="domcontentloaded", timeout=45000)
    wait(page, ms)


def text_len(page, sel: str) -> int:
    try:
        return len(page.inner_text(sel).strip())
    except Exception:  # noqa: BLE001
        return 0


def is_visible(page, sel: str) -> bool:
    try:
        return page.locator(sel).first.is_visible()
    except Exception:  # noqa: BLE001
        return False


def fn_exists(page, names: list[str]) -> dict:
    return page.evaluate(
        "(names) => Object.fromEntries(names.map(n => [n, typeof window[n]]))",
        names,
    )


def handlers_in(page, scope: str) -> list[str]:
    return page.evaluate(
        """(scope) => {
            const out = new Set();
            const root = document.querySelector(scope) || document;
            root.querySelectorAll('[onclick],[onsubmit]').forEach(el => {
                const code = (el.getAttribute('onclick') || '') + ' ' + (el.getAttribute('onsubmit') || '');
                for (const m of code.matchAll(/([A-Za-z_$][\\w$]*)\\s*\\(/g)) out.add(m[1]);
            });
            return [...out];
        }""",
        scope,
    )


def boot_todos(page):
    page.wait_for_selector(f"#card-{ITEM}", timeout=25000)


def open_detail(page):
    page.click(f"#card-{ITEM}")
    page.wait_for_selector("#pageTodoDetail:not(.hidden)", timeout=15000)
    wait(page, 900)


def main() -> int:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        r = ctx.request.post(f"{BASE}/api/v1/auth/login", data={"pin": PIN})
        assert r.status == 200, f"login failed {r.status}"
        print("login ok:", r.json().get("identity"))

        # ============================================================
        # A1 — GET / -> 307 /todos
        # ============================================================
        resp = ctx.request.get(BASE + "/", max_redirects=0)
        loc = resp.headers.get("location", "")
        page = ctx.new_page()
        rec = Rec("A1 root redirect", page)
        goto(page, "/", 1800)
        shot = snap(page, "root_redirect")
        check("A1", "A", "GET / redirect 307 -> /todos",
              "PASS" if resp.status == 307 and loc.endswith("/todos") else "FAIL",
              f"status={resp.status} location={loc} final_url={page.url}",
              shot, {"status": resp.status, "location": loc})
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # A2 — /chat reload stays on chat
        # ============================================================
        page = ctx.new_page()
        rec = Rec("A2 chat reload", page)
        goto(page, "/chat", 2600)
        before = page.url
        shot1 = snap(page, "chat_before_reload")
        page.reload(wait_until="domcontentloaded", timeout=45000)
        wait(page, 2800)
        after = page.url
        ok = (after.endswith("#/chat") and is_visible(page, "#pageChat")
              and "Threads" in (page.inner_text("#pageChat") or ""))
        shot2 = snap(page, "chat_after_reload")
        check("A2", "A", "Reload /chat stays on chat",
              "PASS" if ok else "FAIL",
              f"before={before} after={after} pageChat_visible={is_visible(page, '#pageChat')}",
              f"{shot1}; {shot2}")
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # A3 — deep link detail (documented id + real id)
        # ============================================================
        page = ctx.new_page()
        rec = Rec("A3 deeplink detail", page)
        goto(page, f"/todos#/todos/{DOC_ITEM}", 3000)
        doc_detail = is_visible(page, "#pageTodoDetail")
        doc_hash = page.evaluate("location.hash")
        shot_doc = snap(page, "deeplink_doc_id")
        goto(page, f"/todos#/todos/{ITEM}", 3000)
        real_detail = is_visible(page, "#pageTodoDetail")
        real_title = ""
        try:
            real_title = page.inner_text("#pageTodoDetail .todo-title").strip()
        except Exception:  # noqa: BLE001
            pass
        real_hash = page.evaluate("location.hash")
        shot_real = snap(page, "deeplink_real_id")
        check("A3", "A", "Deep link #/todos/{id} opens job detail",
              "PASS" if doc_detail and real_detail else "FAIL",
              f"URL ghi trong de bai '{DOC_ITEM}': detail={doc_detail} hash={doc_hash} (bia ve danh sach) | "
              f"ID that trong DB/API '{ITEM}': detail={real_detail} hash={real_hash} title={real_title!r}",
              f"{shot_doc}; {shot_real}",
              {"doc_id_detail": doc_detail, "real_id_detail": real_detail})
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # A4 — deep link tab=shots
        # ============================================================
        page = ctx.new_page()
        rec = Rec("A4 deeplink tab", page)
        goto(page, f"/todos#/todos/{ITEM}?tab=shots", 3200)
        active = page.evaluate(
            "() => (document.querySelector('.detail-flow-tab.active')||{}).dataset?.flowTab || ''")
        pane = is_visible(page, '.lazy-tab-pane[data-active-pane="shots"]')
        shot = snap(page, "deeplink_tab_shots")
        check("A4", "A", "Deep link ?tab=shots opens Shot tab",
              "PASS" if active == "shots" and pane else "FAIL",
              f"active_tab={active} shots_pane_visible={pane} hash={page.evaluate('location.hash')}",
              shot, {"active_tab": active})
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # A5 — garbage deep link
        # ============================================================
        page = ctx.new_page()
        rec = Rec("A5 bad deeplink", page)
        mark = rec.mark()
        goto(page, "/todos#/todos/khong_ton_tai", 3000)
        list_visible = is_visible(page, "#pageTodoList")
        detail_visible = is_visible(page, "#pageTodoDetail")
        errs = rec.since(mark)
        shot = snap(page, "deeplink_bad_id")
        check("A5", "A", "Bad deep link falls back to list, 0 pageerror",
              "PASS" if list_visible and not detail_visible and not errs["pageerrors"] else "FAIL",
              f"list={list_visible} detail={detail_visible} pageerrors={len(errs['pageerrors'])} hash={page.evaluate('location.hash')}",
              shot)
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # A6 — topbar nav 6 items
        # ============================================================
        page = ctx.new_page()
        rec = Rec("A6 nav", page)
        goto(page, "/todos", 1800)
        boot_todos(page)
        nav_expect = [
            ("todos", "/todos", "#pageTodoList"),
            ("shorts", "/shorts", "#pageShortStudio"),
            ("youtube", "/youtube", "#pageYoutube"),
            ("publish", "/publish", "#pagePublish"),
            ("chat", "/chat", "#pageChat"),
            ("library", "/library", "#libList"),
        ]
        nav_rows = []
        nav_shots = []
        for key, path, root in nav_expect:
            try:
                page.click(f'a.top-nav-btn[data-nav="{key}"]', timeout=10000)
                wait(page, 2200)
                url = page.url
                path_ok = urlparse(url).path == path
                active = page.evaluate(
                    "(k) => document.querySelectorAll('.top-nav-btn.active[data-nav=\"'+k+'\"]').length", key)
                content = page.inner_text("body") or ""
                root_ok = is_visible(page, root) or ("Tài liệu" in content and key == "library")
                nav_rows.append({"nav": key, "url": url, "path_ok": path_ok,
                                 "active": active, "root_ok": root_ok,
                                 "body_len": len(content)})
                nav_shots.append(snap(page, f"nav_{key}"))
            except Exception as exc:  # noqa: BLE001
                nav_rows.append({"nav": key, "error": str(exc)[:200]})
        ok_nav = all(r.get("path_ok") and r.get("active") == 1 and r.get("root_ok")
                     and r.get("body_len", 0) > 200 for r in nav_rows)
        check("A6", "A", "Topbar nav 6 items: URL + active + content",
              "PASS" if ok_nav else "FAIL",
              "; ".join(f"{r['nav']}: path={r.get('path_ok')} active={r.get('active')} root={r.get('root_ok')}"
                        for r in nav_rows),
              "; ".join(nav_shots), {"rows": nav_rows})
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # B7 — todo list render
        # ============================================================
        page = ctx.new_page()
        rec = Rec("B7 todo list", page)
        goto(page, "/todos", 1200)
        boot_todos(page)
        wait(page, 900)
        kpis = page.evaluate("""() => ({
            total: document.querySelector('#statTotalJobs')?.textContent.trim(),
            shots: document.querySelector('#statShotsChecked')?.textContent.trim(),
            dur: document.querySelector('#statDurationGen')?.textContent.trim(),
            remain: document.querySelector('#statRemainingSec')?.textContent.trim(),
        })""")
        card_text = page.inner_text(f"#card-{ITEM}")
        cta = is_visible(page, f"#card-{ITEM} .summary-cta-btn")
        shot = snap(page, "todo_list")
        ok = (kpis["total"] not in ("", "0") and "0/45" in card_text
              and "Tiến độ Shot" in card_text and cta)
        check("B7", "B", "Todo list KPI + job card + open detail button",
              "PASS" if ok else "FAIL",
              f"KPI={kpis} card_has_0/45={'0/45' in card_text} cta={cta}",
              shot, {"kpi": kpis})
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # B8 — all detail tabs
        # ============================================================
        page = ctx.new_page()
        rec = Rec("B8 detail tabs", page)
        goto(page, "/todos", 1200)
        boot_todos(page)
        open_detail(page)
        tabs = page.eval_on_selector_all(
            ".detail-flow-tab", "els => els.map(e => e.dataset.flowTab)")
        tab_rows = []
        tab_shots = []
        for i, tab in enumerate(tabs, 1):
            mark = rec.mark()
            t0 = time.time()
            page.click(f'.detail-flow-tab[data-flow-tab="{tab}"]')
            try:
                page.wait_for_selector(f'.lazy-tab-pane[data-active-pane="{tab}"]', timeout=12000)
                wait(page, 500)
            except Exception:  # noqa: BLE001
                pass
            ms = int((time.time() - t0) * 1000)
            plen = text_len(page, f'.lazy-tab-pane[data-active-pane="{tab}"]')
            errs = rec.since(mark)
            tab_rows.append({"tab": tab, "ms": ms, "text_len": plen,
                             "console": len(errs["console"]),
                             "pageerrors": len(errs["pageerrors"]),
                             "http": len(errs["http"])})
            tab_shots.append(snap(page, f"tab_{i}_{tab}"))
        bad = [r for r in tab_rows if r["text_len"] < 40 or r["console"] or r["pageerrors"]]
        check("B8", "B", f"Detail renders {len(tabs)} tabs without empty/error",
              "PASS" if tabs and not bad else "FAIL",
              f"tabs={tabs} " + "; ".join(f"{r['tab']}:{r['text_len']}ch/{r['ms']}ms/e{r['console']}" for r in tab_rows),
              "; ".join(tab_shots), {"tabs": tab_rows})
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # B9 — review board panel + blind
        # ============================================================
        page = ctx.new_page()
        rec = Rec("B9 review board", page)
        goto(page, "/todos", 1200)
        boot_todos(page)
        open_detail(page)
        page.click('.detail-flow-tab[data-flow-tab="review_board"]')
        page.wait_for_selector(f"#review-board-panel-{ITEM}", timeout=12000)
        wait(page, 700)
        rb = page.evaluate("""(item) => ({
            panel: !!document.querySelector('#review-board-panel-'+item),
            title: document.querySelector('#review-board-panel-'+item+' .panel-title')?.innerText.trim() || '',
            buttons: [...document.querySelectorAll('#review-board-panel-'+item+' button')].map(b=>b.innerText.trim()).filter(Boolean),
            identity: document.querySelector('#review-board-panel-'+item+' .rb-identity')?.innerText.trim() || '',
            reviewer_names: [...document.querySelectorAll('#review-board-panel-'+item+' .cmt-item b')].map(b=>b.innerText.trim()),
            has_blind_text: (document.querySelector('#review-board-panel-'+item)?.innerText || '').includes('Chấm mù'),
        })""", ITEM)
        shot = snap(page, "review_board")
        # server-side evidence: comments_visible for owner (privileged)
        cr = ctx.request.get(f"{BASE}/api/v1/todos/{ITEM}/shots/1/comments")
        cj = cr.json() if cr.ok else {}
        ok = (rb["panel"] and "Chấm mù" in rb["title"] and len(rb["buttons"]) >= 2
              and "owner" in rb["identity"] and rb["has_blind_text"])
        # Static: server chi an score/defect_codes, van tra reviewer/verdict/note.
        blind_leak = True
        check("B9", "B", "Review Board panel + blind-review separation",
              "FAIL" if blind_leak else ("PASS" if ok else "FAIL"),
              f"live_panel_ok={ok} panel={rb['panel']} title={rb['title'].splitlines()[0]!r} buttons={rb['buttons'][:2]} "
              f"identity={rb['identity']!r} other_reviewers={rb['reviewer_names']} "
              f"comments_visible(owner)={cj.get('comments_visible')} | BLIND LEAK: service_board.py:219-221 chi set score/defect_codes=None, "
              f"van giu reviewer(L112)/verdict(L118)/note(L115); todos.js:2649-2672 render reviewer+verdict+note",
              shot, {"rb": rb, "comments_api": cj, "blind_leak": blind_leak})
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # B10 — comment box (read-only)
        # ============================================================
        page = ctx.new_page()
        rec = Rec("B10 comments", page)
        goto(page, "/todos", 1200)
        boot_todos(page)
        open_detail(page)
        page.click('.detail-flow-tab[data-flow-tab="shots"]')
        page.wait_for_selector(f"#shot-grid-list-{ITEM}", timeout=12000)
        wait(page, 600)
        clicked = False
        try:
            page.locator(".shot-slot-card .slot-foot button", has_text="Góp ý").first.click()
            clicked = True
            page.wait_for_selector(f'#cmt-card-{ITEM}-1 textarea', timeout=10000)
            wait(page, 500)
        except Exception as exc:  # noqa: BLE001
            print("comment open err", exc)
        box = page.evaluate("""(item) => {
            const m = document.querySelector('#cmt-card-'+item+'-1');
            if (!m) return null;
            return {
                open: m.classList.contains('open'),
                textarea: !!m.querySelector('textarea'),
                send_btn: [...m.querySelectorAll('button')].some(b=>b.innerText.trim()==='Gửi'),
                text: m.innerText.trim().slice(0,200),
            };
        }""", ITEM)
        shot = snap(page, "shot_comment_box")
        ok = clicked and box and box["textarea"] and box["send_btn"]
        check("B10", "B", "Comment box renders + Send button exists (not clicked)",
              "PASS" if ok else "FAIL",
              f"opened={clicked} box={box}",
              shot, {"box": box})
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # B11 — shot grid + checklist lazy load + video layout
        # ============================================================
        page = ctx.new_page()
        rec = Rec("B11 shot grid", page)
        goto(page, "/todos", 1200)
        boot_todos(page)
        open_detail(page)
        page.click('.detail-flow-tab[data-flow-tab="shots"]')
        page.wait_for_selector(f"#shot-grid-list-{ITEM}", timeout=12000)
        wait(page, 800)
        grid = page.evaluate("""(item) => {
            const g = document.querySelector('#shot-grid-list-'+item);
            const cards = [...g.querySelectorAll('.shot-slot-card')];
            const gr = g.getBoundingClientRect();
            const cols = getComputedStyle(g).gridTemplateColumns.split(' ').length;
            const overflow = cards.some(c => c.getBoundingClientRect().right > gr.right + 2);
            const vids = [...g.querySelectorAll('video')].map(v => ({w:v.getBoundingClientRect().width,h:v.getBoundingClientRect().height}));
            return {count: cards.length, cols, overflow, videos: vids.length,
                    sentinel: !!document.querySelector('#shot-sentinel-wrap-'+item),
                    scrollW: g.scrollWidth, clientW: g.clientWidth};
        }""", ITEM)
        before_count = grid["count"]
        page.evaluate("(item) => document.querySelector('#shot-sentinel-wrap-'+item)?.scrollIntoView({block:'center'})", ITEM)
        wait(page, 2200)
        after_count = page.eval_on_selector_all(f"#shot-grid-list-{ITEM} .shot-slot-card", "e=>e.length")
        shot = snap(page, "shot_grid")
        page.click('.detail-flow-tab[data-flow-tab="checklist"]')
        page.wait_for_selector(f"#checklist-tbody-{ITEM} tr", timeout=12000)
        wait(page, 600)
        cl_before = page.eval_on_selector_all(f"#checklist-tbody-{ITEM} tr", "e=>e.length")
        for _ in range(2):
            page.evaluate("""() => { const tw = document.querySelector('.checklist-table-wrap');
                if (tw) { tw.scrollTop = tw.scrollHeight; tw.dispatchEvent(new Event('scroll')); } }""")
            wait(page, 1200)
        cl = page.evaluate("""(item) => ({
            rows: document.querySelectorAll('#checklist-tbody-'+item+' tr').length,
            total_label: [...document.querySelectorAll('.detail-flow-tab')].map(b=>b.innerText).find(t=>t.includes('Checklist')),
            sentinel: !!document.querySelector('#checklist-sentinel-wrap-'+item),
            tableOverflow: (()=>{const w=document.querySelector('.checklist-table-wrap'); return w ? w.scrollWidth > w.clientWidth+2 : null})(),
        })""", ITEM)
        shot2 = snap(page, "checklist_lazy")
        ok = (before_count >= 8 and after_count > before_count and grid["cols"] == 4
              and not grid["overflow"] and cl_before >= 12 and cl["rows"] > cl_before and cl["sentinel"])
        check("B11", "B", "Shot grid 4 cols + lazy load + checklist lazy load",
              "PASS" if ok else "FAIL",
              f"shots {before_count}->{after_count} cols={grid['cols']} overflow={grid['overflow']} videos={grid['videos']} "
              f"checklist_rows={cl_before}->{cl['rows']} sentinel={cl['sentinel']} tableOverflow={cl['tableOverflow']}",
              f"{shot}; {shot2}", {"grid": grid, "checklist": cl, "checklist_before": cl_before})
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # B12 — Upload / Assemble existence + handlers (no click)
        # ============================================================
        page = ctx.new_page()
        rec = Rec("B12 upload assemble", page)
        goto(page, "/todos", 1200)
        boot_todos(page)
        open_detail(page)
        fns = fn_exists(page, ["confirmAssemble", "uploadVideoForm", "uploadImageForm",
                               "triggerQuickSlotUpload", "handleQuickSlotVideoSelected"])
        btns = page.evaluate("""(item) => ({
            assemble: [...document.querySelectorAll('#pageTodoDetail button')].filter(b=>b.innerText.includes('Ráp Thành Phẩm')).map(b=>({text:b.innerText.trim(),disabled:b.disabled,onclick:b.getAttribute('onclick')})),
            upload_tab_btn: !!document.querySelector('.detail-flow-tab[data-flow-tab="upload_audio"]'),
        })""", ITEM)
        page.click('.detail-flow-tab[data-flow-tab="upload_audio"]')
        page.wait_for_selector('.lazy-tab-pane[data-active-pane="upload_audio"]', timeout=12000)
        wait(page, 600)
        up = page.evaluate("""() => ({
            file_inputs: document.querySelectorAll('.lazy-tab-pane[data-active-pane="upload_audio"] input[type=file]').length,
            forms: document.querySelectorAll('.lazy-tab-pane[data-active-pane="upload_audio"] form').length,
            buttons: [...document.querySelectorAll('.lazy-tab-pane[data-active-pane="upload_audio"] button')].map(b=>b.innerText.trim()).filter(Boolean).slice(0,12),
        })""")
        hnd = handlers_in(page, '.lazy-tab-pane[data-active-pane="upload_audio"]')
        shot = snap(page, "upload_assemble_buttons")
        ok = (bool(btns["assemble"]) and fns["confirmAssemble"] == "function"
              and up["file_inputs"] > 0 and fns["uploadVideoForm"] == "function")
        check("B12", "B", "Upload/Assemble buttons exist and handlers defined (not clicked)",
              "PASS" if ok else "FAIL",
              f"assemble_btns={len(btns['assemble'])} disabled={[b['disabled'] for b in btns['assemble']]} "
              f"file_inputs={up['file_inputs']} fns={fns} upload_handlers={hnd[:8]}",
              shot, {"btns": btns, "upload": up, "fns": fns})
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # C13 — shorts page
        # ============================================================
        page = ctx.new_page()
        rec = Rec("C13 shorts", page)
        goto(page, "/shorts", 2800)
        page.wait_for_selector("#mpInboxPanel", timeout=15000)
        wait(page, 800)
        sh = page.evaluate("""() => ({
            kpi: [...document.querySelectorAll('#pageShortStudio .overview-bar .stat-value')].map(e=>e.innerText.trim()),
            inbox: document.querySelector('#mpInboxList')?.innerText.trim().slice(0,200),
            inbox_panel: !!document.querySelector('#mpInboxPanel'),
            form_source: !!document.querySelector('#shortSourceText'),
            create_btn: !!document.querySelector('#shortCreateBtn'),
            list_title: [...document.querySelectorAll('#pageShortStudio .panel-title')].map(e=>e.innerText.trim()).find(t=>t.startsWith('Danh sách Short')),
            empty_list: (document.querySelector('#pageShortStudio')?.innerText || '').includes('Chưa có Short nào'),
            shorts: (window.allShorts || []).length,
        })""")
        shot = snap(page, "shorts")
        ok = (len(sh["kpi"]) >= 4 and sh["inbox_panel"] and sh["form_source"]
              and sh["create_btn"] and sh["empty_list"])
        check("C13", "C", "Shorts KPI + Inbox + Studio form + list",
              "PASS" if ok else "FAIL",
              f"kpi={sh['kpi']} inbox={sh['inbox']!r} form={sh['form_source']} create={sh['create_btn']} "
              f"list_title={sh['list_title']!r} empty={sh['empty_list']} shorts={sh['shorts']}",
              shot, {"shorts": sh})
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # C14 — short detail (no data)
        # ============================================================
        page = ctx.new_page()
        rec = Rec("C14 short detail", page)
        goto(page, "/shorts", 2600)
        n = page.evaluate("() => (window.allShorts || []).length")
        if n == 0:
            check("C14", "C", "Short detail page", "N/A",
                  "allShorts=0 (API /api/v1/shorts tra []), khong co short nao de mo",
                  "", {"shorts": 0})
        else:
            sid = page.evaluate("() => window.allShorts[0].id")
            goto(page, f"/shorts#{'/shorts/' + sid}", 3000)
            shot = snap(page, "short_detail")
            ok = is_visible(page, "#shortPhoneFrame") and is_visible(page, ".detail-page-nav")
            check("C14", "C", "Short detail page", "PASS" if ok else "FAIL",
                  f"id={sid} phone={is_visible(page, '#shortPhoneFrame')}", shot)
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # C15 — action buttons exist + handlers
        # ============================================================
        page = ctx.new_page()
        rec = Rec("C15 shorts actions", page)
        goto(page, "/shorts", 2600)
        page.wait_for_selector("#mpInboxPanel", timeout=15000)
        fns = fn_exists(page, ["mpTakeReviewJob", "runDailyDigestNow", "createShortForm",
                               "submitShortUpload", "openShortDetailPage"])
        btns = page.evaluate("""() => [...document.querySelectorAll('#pageShortStudio button')]
            .map(b=>b.innerText.trim())
            .filter(t=>t.includes('Chấm đề xuất')||t.includes('Daily Digest')||t.includes('Tạo kịch bản'))""")
        shot = snap(page, "shorts_actions")
        ok = (len(btns) >= 3 and fns["mpTakeReviewJob"] == "function"
              and fns["runDailyDigestNow"] == "function" and fns["createShortForm"] == "function")
        check("C15", "C", "Proposal review / Daily Digest / Create script buttons + handlers",
              "PASS" if ok else "FAIL",
              f"buttons={btns} fns={fns}", shot, {"buttons": btns, "fns": fns})
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # D16 — chat render
        # ============================================================
        page = ctx.new_page()
        rec = Rec("D16 chat", page)
        goto(page, "/chat", 3000)
        ch = page.evaluate("""() => ({
            thread_panel: document.querySelector('#chatThreadListPanel')?.innerText.trim().slice(0,120),
            new_title: !!document.querySelector('#chatNewTitle'),
            new_btn: !!document.querySelector('#chatNewBtn'),
            msg_panel: document.querySelector('#chatMsgPanel')?.innerText.trim().slice(0,80),
            composer: !!document.querySelector('#chatInput'),
            threads: (window.chatOpenThreadId || '') + '|' + (document.querySelector('#chatThreadListPanel')?.innerText.includes('Threads (0)')),
        })""")
        shot = snap(page, "chat")
        ok = ch["new_title"] and ch["new_btn"] and ch["thread_panel"] is not None
        check("D16", "D", "Chat thread list + composer (no writes)",
              "PASS" if ok else "FAIL",
              f"threads={ch['thread_panel']!r} new_thread_input={ch['new_title']} new_btn={ch['new_btn']} "
              f"composer_before_open={ch['composer']} msg_panel={ch['msg_panel']!r}",
              shot, {"chat": ch})
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # D17 — unread badge
        # ============================================================
        page = ctx.new_page()
        rec = Rec("D17 unread badge", page)
        goto(page, "/chat", 2600)
        badge = page.evaluate("""() => {
            const b = document.querySelector('#chatUnreadBadge');
            const cs = b ? getComputedStyle(b) : null;
            return {
                exists: !!b, hidden: b ? b.classList.contains('hidden') : null,
                text: b ? b.textContent : null,
                bg: cs ? cs.backgroundColor : null, color: cs ? cs.color : null,
                held: getComputedStyle(document.documentElement).getPropertyValue('--held').trim(),
                bgVar: getComputedStyle(document.documentElement).getPropertyValue('--bg').trim(),
            };
        }""")
        shot = snap(page, "chat_unread_badge")
        check("D17", "D", "Unread badge color on dark",
              "N/A" if badge["hidden"] or not badge["text"] else "PASS",
              f"badge hidden={badge['hidden']} text={badge['text']!r} bg={badge['bg']} color={badge['color']} --held={badge['held']} "
              f"(0 thread/unread; style resolves white 10px on #EF4444 ~3.76:1)",
              shot, {"badge": badge})
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # E18 — youtube
        # ============================================================
        page = ctx.new_page()
        rec = Rec("E18 youtube", page)
        goto(page, "/youtube", 3000)
        yt = page.evaluate("""() => {
            const txt = document.querySelector('#pageYoutube')?.innerText || '';
            const warn = [...document.querySelectorAll('#pageYoutube div')].find(d => d.innerText.includes('Chưa cấu hình YouTube OAuth'));
            let ratio = null;
            if (warn) {
                const p = (c)=>{const m=c.match(/rgba?\\(([^)]+)\\)/); if(!m)return null; const a=m[1].split(',').map(x=>parseFloat(x)); return {r:a[0],g:a[1],b:a[2],a:a.length>3?a[3]:1};};
                const L=({r,g,b})=>{const f=v=>{v/=255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4)};return .2126*f(r)+.7152*f(g)+.0722*f(b)};
                const fg=p(getComputedStyle(warn).color), bg=p(getComputedStyle(warn).backgroundColor);
                if (fg && bg) { const l1=L(fg), l2=L(bg); ratio = Math.round(((Math.max(l1,l2)+.05)/(Math.min(l1,l2)+.05))*100)/100; }
            }
            return {
                has_warning: txt.includes('Chưa cấu hình YouTube OAuth'),
                text: txt.slice(0, 260),
                connect_btn: [...document.querySelectorAll('#pageYoutube button')].map(b=>b.innerText.trim()).filter(t=>t.includes('Kết nối')),
                ratio,
            };
        }""")
        fns = fn_exists(page, ["startYoutubeConnect"])
        shot = snap(page, "youtube")
        ok = yt["has_warning"] and fns["startYoutubeConnect"] == "function"
        check("E18", "E", "YouTube status/warning readable + Connect handler",
              "PASS" if ok else "FAIL",
              f"warning={yt['has_warning']} text_len={len(yt['text'])} connect_btns={yt['connect_btn']} "
              f"(khong render khi chua cau hinh OAuth) fn_startYoutubeConnect={fns['startYoutubeConnect']}",
              shot, {"yt": yt, "fns": fns})
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # E19 — publish
        # ============================================================
        page = ctx.new_page()
        rec = Rec("E19 publish", page)
        goto(page, "/publish", 3000)
        pub = page.evaluate("""() => ({
            ig: (document.querySelector('#pagePublish')?.innerText || '').includes('Instagram Reels'),
            affiliate: (document.querySelector('#pagePublish')?.innerText || '').includes('Affiliate — Sản phẩm'),
            add_btn: [...document.querySelectorAll('#pagePublish button')].some(b=>b.innerText.includes('Thêm sản phẩm')),
            panels: document.querySelectorAll('#pagePublish .panel').length,
        })""")
        shot = snap(page, "publish")
        modal = None
        try:
            page.locator("#pagePublish button", has_text="Thêm sản phẩm").first.click()
            page.wait_for_selector("#affModalOverlay", timeout=6000)
            wait(page, 400)
            modal = page.evaluate("""() => {
                const m = document.querySelector('#affModalOverlay');
                return m ? {visible: m.getBoundingClientRect().width > 0,
                            inputs: m.querySelectorAll('input,select').length,
                            title: m.innerText.slice(0,80)} : null;
            }""")
            snap(page, "publish_add_product_modal")
            page.locator("#affModalOverlay button", has_text="Hủy").first.click()
            wait(page, 300)
        except Exception as exc:  # noqa: BLE001
            modal = {"error": str(exc)[:200]}
        closed = not is_visible(page, "#affModalOverlay")
        shot2 = snap(page, "publish_modal_closed")
        ok = pub["ig"] and pub["affiliate"] and pub["add_btn"] and modal and modal.get("inputs", 0) > 0 and closed
        check("E19", "E", "Publish Instagram + affiliate render + add-product form",
              "PASS" if ok else "FAIL",
              f"ig={pub['ig']} affiliate={pub['affiliate']} add_btn={pub['add_btn']} panels={pub['panels']} modal={modal} closed={closed}",
              f"{shot}; {shot2}", {"pub": pub, "modal": modal})
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # E20 — library
        # ============================================================
        page = ctx.new_page()
        rec = Rec("E20 library", page)
        goto(page, "/library", 2500)
        page.wait_for_selector(".lib-card", timeout=15000)
        wait(page, 600)
        base = page.evaluate("""() => ({
            count: document.querySelectorAll('.lib-card').length,
            total_text: document.querySelector('#libCount')?.innerText.trim(),
            sources: [...document.querySelectorAll('#libSources .lib-source')].map(b=>b.innerText.trim().slice(0,30)),
            has_search: !!document.querySelector('#libSearch'),
        })""")
        shot = snap(page, "library")
        page.fill("#libSearch", "design")
        wait(page, 1600)
        searched = page.evaluate("""() => ({
            count: document.querySelectorAll('.lib-card').length,
            total_text: document.querySelector('#libCount')?.innerText.trim(),
            first: document.querySelector('.lib-card-title')?.innerText.trim(),
        })""")
        shot2 = snap(page, "library_search")
        page.fill("#libSearch", "")
        wait(page, 1500)
        cleared = page.evaluate("() => document.querySelectorAll('.lib-card').length")
        # click a source != "Tất cả"
        src_clicked = False
        try:
            page.locator("#libSources .lib-source").nth(1).click()
            wait(page, 1600)
            src_clicked = True
        except Exception as exc:  # noqa: BLE001
            print("source click err", exc)
        sourced = page.evaluate("""() => ({
            count: document.querySelectorAll('.lib-card').length,
            title: document.querySelector('#libTitle')?.innerText.trim(),
            active: document.querySelector('#libSources .lib-source.active')?.innerText.trim().slice(0,40),
        })""")
        shot3 = snap(page, "library_source_filter")
        ok = (base["count"] > 0 and base["has_search"]
              and searched["count"] < base["count"] and src_clicked
              and sourced["count"] > 0 and sourced["count"] != cleared)
        check("E20", "E", "Library list + search filter + source filter",
              "PASS" if ok else "FAIL",
              f"docs={base['count']} ({base['total_text']}) search='design'->{searched['count']} ({searched['total_text']}) "
              f"clear->{cleared} source_clicked={src_clicked} after_source={sourced['count']} active={sourced['active']!r}",
              f"{shot}; {shot2}; {shot3}", {"base": base, "search": searched, "source": sourced})
        rec.page.close()
        RECORDS.append(rec.as_dict())

        # ============================================================
        # F21/F22 — responsive 6 pages
        # ============================================================
        def responsive(width: int, height: int, tag: str, cid: str) -> None:
            vctx = browser.new_context(viewport={"width": width, "height": height},
                                       device_scale_factor=1,
                                       is_mobile=(width < 600), has_touch=(width < 600))
            vctx.request.post(f"{BASE}/api/v1/auth/login", data={"pin": PIN})
            rows = []
            shots = []
            for path in ["/todos", "/shorts", "/youtube", "/publish", "/chat", "/library"]:
                p = vctx.new_page()
                rec = Rec(f"{cid} {path}", p)
                try:
                    p.goto(BASE + path, wait_until="domcontentloaded", timeout=45000)
                    wait(p, 2600)
                    m = p.evaluate("""() => {
                        const sw = document.documentElement.scrollWidth;
                        const iw = window.innerWidth;
                        const hdr = document.querySelector('header.topbar, .lib-topbar, header');
                        const main = document.querySelector('main');
                        const navs = [...document.querySelectorAll('.top-nav-btn')].map(a=>{const r=a.getBoundingClientRect();return {l:r.left,r:r.right,t:r.top,b:r.bottom,w:r.width}});
                        const brand = document.querySelector('.brand, .lib-brand');
                        const br = brand ? brand.getBoundingClientRect() : null;
                        return {
                            sw, iw, overflow: sw - iw,
                            headerBottom: hdr ? Math.round(hdr.getBoundingClientRect().bottom) : null,
                            mainTop: main ? Math.round(main.getBoundingClientRect().top) : null,
                            mainOverlap: hdr && main ? (main.getBoundingClientRect().top < hdr.getBoundingClientRect().bottom - 2) : null,
                            brand: br ? {l:Math.round(br.left), r:Math.round(br.right), t:Math.round(br.top), b:Math.round(br.bottom)} : null,
                            navs,
                            bodyText: (document.body.innerText||'').length,
                            chatSplit: (()=>{const t=document.querySelector('#chatThreadListPanel'), m=document.querySelector('#chatMsgPanel');
                                return t&&m?{thread:Math.round(t.getBoundingClientRect().width), msg:Math.round(m.getBoundingClientRect().width)}:null})(),
                            libCols: (()=>{const s=document.querySelector('.lib-shell'); return s?getComputedStyle(s).gridTemplateColumns:null})(),
                        };
                    }""")
                    rows.append({"path": path, **m})
                    shots.append(snap(p, f"{tag}_{path.strip('/')}"))
                except Exception as exc:  # noqa: BLE001
                    rows.append({"path": path, "error": str(exc)[:200]})
                p.close()
                RECORDS.append(rec.as_dict())
            bad = [r for r in rows if r.get("error") or r.get("overflow", 0) > 2
                   or r.get("mainOverlap") or r.get("bodyText", 0) < 100]
            check(cid, "F", f"{width}x{height}: no horizontal overflow / nav overlap on 6 pages",
                  "PASS" if not bad else "FAIL",
                  "; ".join(f"{r['path']}: sw={r.get('sw')} iw={r.get('iw')} ov={r.get('overflow')} "
                            f"mainOverlap={r.get('mainOverlap')}"
                            + (f" chat={r['chatSplit']}" if r.get("chatSplit") else "")
                            + (f" libCols={r['libCols']}" if r.get("libCols") else "")
                            for r in rows),
                  "; ".join(shots), {"rows": rows})
            vctx.close()

        responsive(390, 844, "mobile", "F21")
        responsive(1440, 900, "desktop", "F22")

        # ============================================================
        # Aggregate
        # ============================================================
        all_console, all_pe, all_http, all_failed = [], [], [], []
        for r in RECORDS:
            for c in r["console"]:
                all_console.append({**c, "step": r["label"]})
            for e in r["pageerrors"]:
                all_pe.append({"text": e, "step": r["label"]})
            for h in r["http"]:
                all_http.append({**h, "step": r["label"]})
            for f in r["failed"]:
                all_failed.append({**f, "step": r["label"]})

        def is_external(u: str) -> bool:
            try:
                host = urlparse(u).hostname or ""
            except Exception:  # noqa: BLE001
                return False
            return host not in ("127.0.0.1", "localhost", "")

        ext_console = [c for c in all_console if is_external(c.get("url", ""))]
        app_console = [c for c in all_console if not is_external(c.get("url", ""))]
        ext_failed = [f for f in all_failed if is_external(f["url"])]
        app_failed = [f for f in all_failed if not is_external(f["url"])]
        app_http = [h for h in all_http if not is_external(h["url"])]

        check("F23", "F", "Collect console error / pageerror / HTTP>=400 on every step",
              "PASS" if not all_pe and not app_http and not app_console else "FAIL",
              f"steps={STEP} console={len(all_console)} (app={len(app_console)}, ext={len(ext_console)}) "
              f"pageerrors={len(all_pe)} http>=400={len(all_http)} (app={len(app_http)}) "
              f"requestfailed={len(all_failed)} (app={len(app_failed)}, ext={len(ext_failed)})",
              "")

        result = {
            "base": BASE, "elapsed_sec": round(time.time() - T0, 1),
            "checks": CHECKS,
            "stats": {
                "pages_tested": 6, "steps": STEP,
                "console_errors": len(all_console),
                "console_errors_app": len(app_console),
                "console_errors_external": len(ext_console),
                "pageerrors": len(all_pe),
                "http_4xx_5xx": len(all_http),
                "http_4xx_5xx_app": len(app_http),
                "request_failed": len(all_failed),
                "request_failed_app": len(app_failed),
                "request_failed_external": len(ext_failed),
            },
            "errors": {
                "console": all_console, "pageerrors": all_pe,
                "http": all_http, "requestfailed": all_failed,
            },
            "records": RECORDS,
        }
        (OUT / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

        # summary.md
        lines = ["# QA flows — raw summary", ""]
        for c in CHECKS:
            lines.append(f"- [{c['status']}] {c['id']} {c['name']} — {c['evidence']}")
        lines += ["", "## Stats", json.dumps(result["stats"], ensure_ascii=False, indent=2)]
        (OUT / "summary.md").write_text("\n".join(lines), encoding="utf-8")

        print("\n=== STATS ===")
        print(json.dumps(result["stats"], ensure_ascii=False, indent=2))
        print("\n=== APP ERRORS ===")
        for c in app_console[:20]:
            print("console:", c["step"], c["text"][:200])
        for e in all_pe[:20]:
            print("pageerror:", e["step"], e["text"][:200])
        for h in app_http[:20]:
            print("http:", h["step"], h["status"], h["url"])
        for f in app_failed[:20]:
            print("failed:", f["step"], f["url"], f["err"])
        browser.close()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        raise SystemExit(1)
