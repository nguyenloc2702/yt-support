# QA Report — MPA refactor (video-system)

- Base URL: `http://127.0.0.1:8011`
- Login: PIN `997220` (owner / admin)
- Browser: Chromium (Playwright), desktop 1440x900 + mobile 390x844
- Harness: `video-system/tools/_qa_flows.py` (read-only; no submit/review/upload/assemble/create)
- Raw data: `out/qa_flows/results.json`, `out/qa_flows/summary.md`
- Run date: 2026-11-28

## 1. PASS/FAIL matrix (23 items)

| # | Group | Check | Result | Evidence |
|---|-------|-------|--------|----------|
| 1 | A | `GET /` -> 307 `/todos` | PASS | status=307, `location=/todos`, final `/todos#/todos` |
| 2 | A | Reload `/chat` stays on chat | PASS | before/after `http://127.0.0.1:8011/chat#/chat`; `#pageChat` visible |
| 3 | A | Deep link `#/todos/{id}` | FAIL | Given `item_59c20bbd72ec` -> detail=false, hash resets to `#/todos`; actual id `itm_59c20bbd72ec` -> detail=true, title "Dario Amodei..." |
| 4 | A | Deep link `?tab=shots` | PASS | active tab `shots`, pane `[data-active-pane=shots]` visible, hash `#/todos/itm_...?tab=shots` |
| 5 | A | Bad deep link `khong_ton_tai` | PASS | list visible, detail hidden, hash `#/todos`, pageerrors=0 |
| 6 | A | Topbar nav 6 items (URL + active + content) | FAIL | 5/6: path=True, active=1, body>200; `/library` active=0 (no `data-nav` on that page) |
| 7 | B | Todo list KPI + card + open button | PASS | KPI `1` jobs, `0 / 45` shots, `0.0s / 522.1s`, `+522.1s`; `#card-itm_...` shows `0/45 shot`, CTA visible |
| 8 | B | Detail tabs render (count each) | PASS | 7 tabs (spec says 6): overview/final_video/shots/checklist/images/upload_audio/review_board; text 543-3913 chars; 538-601 ms each; 0 console/pageerror |
| 9 | B | Review Board + blind separation | FAIL | Panel + 2 buttons + identity `owner · admin` render; but blind leak in code (see F-01) |
| 10 | B | Comment box + Send button (not clicked) | PASS | `#cmt-card-itm_...-1` opens, textarea + "Gửi" exist; GET comments only, 0 sends |
| 11 | B | Shot grid + checklist lazy load + video layout | PASS | Shot cards 8 -> 16 on page scroll; 4 columns; no card overflow; 0 `<video>` (0/45 shots). Checklist rows 12 -> 36 by scrolling inside `.checklist-table-wrap`; sentinel present; no table overflow |
| 12 | B | Upload/Assemble exist + handlers (not clicked) | PASS | Assemble button present, `disabled=true`; 2 file inputs; `confirmAssemble`, `uploadVideoForm`, `uploadImageForm`, `triggerQuickSlotUpload` = function |
| 13 | C | Shorts KPI + Inbox + Studio + list | PASS | 4 KPI cards (`0,0,0,0`); `#mpInboxPanel` renders 3 empty groups; `#shortSourceText` + `#shortCreateBtn`; list "Chưa có Short nào" |
| 14 | C | Short detail `#/shorts/{id}` | N/A | `/api/v1/shorts` -> `{"shorts":[]}`; no short to open |
| 15 | C | Proposal/Digest/Script buttons + handlers (not clicked) | PASS | 3 buttons found; `mpTakeReviewJob`, `runDailyDigestNow`, `createShortForm` = function |
| 16 | D | Chat thread list + composer | PASS | `Threads (0)` + empty state, `#chatNewTitle`/`#chatNewBtn`; composer only appears after opening a thread (no thread data) |
| 17 | D | Unread badge on dark | N/A | Badge hidden, text `0`, 0 threads/unread; inline style resolves white 10px on `#EF4444` (~3.76:1) |
| 18 | E | YouTube status/banner + Connect handler | PASS | "Chưa cấu hình YouTube OAuth" banner, 259 chars; no Connect button in unconfigured state; `startYoutubeConnect` = function |
| 19 | E | Publish IG + affiliate + add-product form | PASS | 5 panels; "Instagram Reels" + "Affiliate — Sản phẩm"; modal `#affModalOverlay` 4 inputs, closed via "Hủy" |
| 20 | E | Library list + search + source filter | PASS | 136 docs; search "design" -> 29; clear -> 136; source click -> 10 docs (active "Hướng dẫn & vận hành") |
| 21 | F | 390x844: 6 pages no overflow / nav overlap | FAIL | 5/6: `scrollWidth == innerWidth == 390`; `/library` `scrollWidth=1565`, grid track `1553px`; chat columns 320/38 px |
| 22 | F | 1440x900: 6 pages no overflow | PASS | All 6: `scrollWidth == innerWidth == 1440`, `mainOverlap=false` |
| 23 | F | Console/pageerror/HTTP>=400 on all steps | PASS | 49 steps: console=0, pageerror=0, HTTP>=400=0, requestfailed=0 |

Tally: **17 PASS, 4 FAIL, 2 N/A**. No blocker.

## 2. Findings

### F-01 (MAJOR) — Blind review leaks reviewer identity, verdict and note

- Where: `backend/app/service_board.py:218-221` (only `score` and `defect_codes` are nulled for non-privileged callers), `_parse_review` still returns `reviewer` (`:112`), `verdict` (`:118`), `note` (`:115`); UI renders them at `frontend/js/todos.js:2658-2663` (`rbReviewsListHtml`).
- Repro: as an agent who has not reviewed a shot version that already has >=1 review, open Review Board (or `GET /api/v1/todos/{id}/shots/{idx}`). Score/defect codes are hidden, but each review still shows reviewer name, PASS/FAIL pill and free-text note.
- Expected: until the caller submits their own review (or is owner/admin), hide reviewer identity, verdict and note — or show anonymous labels ("reviewer #2") with verdict masked.
- Actual: `scores_summary` is withheld, but `reviewer` / `verdict` / `note` are returned and rendered. This defeats the "chấm mù 2 lượt/shot" rule and lets a reviewer be biased by who else passed/failed.
- Evidence: static (API shape + code). Live data has 0 reviews and the harness is read-only, so the leak was not visually reproduced. Screenshot `22_review_board.png` shows the panel; `comments_visible=true` for owner confirms the server-side masking branch exists but is partial.
- Note: owner/admin is privileged by design (`privileged=True`), so the owner sees everything. The defect applies to non-owner reviewers.

### F-02 (MAJOR) — `/library` is outside the MPA shell: no top nav, no active state

- Where: `frontend/library.html:14-29` (own `lib-topbar` with only "← Điều phối Shot" / "Đồng bộ index" / "+ Tài liệu mới"), `frontend/library.css:56-105` (separate layout). The other 5 pages use `header.topbar` with `a[data-nav]`.
- Repro: on `/todos`, click nav "Thư viện" -> `/library`. Observe: full page reload into a different header; no `[data-nav]` element, so `setActiveNav` cannot mark anything active; other 5 nav links are gone.
- Expected: 6-page MPA shares one topbar; "Thư viện" stays highlighted like the other pages.
- Actual: `active=0` on `/library`; navigation model is inconsistent (5 MPA pages + 1 standalone page).
- Evidence: `13_nav_library.png`, `49_desktop_library.png`, results A6 row.

### F-03 (MAJOR) — `/library` overflows horizontally on mobile (1565 px wide at 390 px viewport)

- Where: `frontend/library.css:97-104` (`.lib-shell` grid) + `:271-275` (`@media max-width:820px` sets `grid-template-columns: 1fr`, and `.lib-source-list` becomes a 10-item horizontal row with `min-width:150px` each). The grid item's automatic minimum grows the 1fr track to 1553 px.
- Repro: 390x844, open `/library`. `document.documentElement.scrollWidth=1565`, `innerWidth=1560` with mobile emulation (Chrome zooms out); without `is_mobile`, `innerWidth=390` but `scrollWidth=1565` -> 1175 px horizontal scroll. Computed `gridTemplateColumns=1553px` (single track).
- Expected: `scrollWidth <= innerWidth + 2`; sidebar source list scrolls inside its own box, not the whole page.
- Actual: whole page is 4x viewport wide; desktop-emulated mobile screenshot is zoomed out and text is tiny.
- Evidence: `43_mobile_library.png` (zoomed-out 3-column page), results F21 `/library` row.

### F-04 (MAJOR) — Chat two-column layout does not stack on mobile; composer squeezed to 38 px

- Where: `frontend/js/chat.js:40-42` — inline `display:flex` with `#chatThreadListPanel { width:320px; min-width:260px }` and `#chatMsgPanel { flex:1 }`; no media query or class to stack.
- Repro: 390x844, open `/chat`. Thread list is 320 px, message panel is 38 px (visible sliver). With a thread open, `#chatInput` and "Gửi" would be ~38 px wide.
- Expected: stack vertically on mobile (thread list full width, message panel below).
- Actual: side-by-side squeeze; message panel unusable.
- Evidence: `42_mobile_chat.png`; F21 row `chat={'thread': 320, 'msg': 38}`.

### F-05 (MINOR) — Documented job id does not exist (`item_` vs `itm_`)

- Where: data/API, not router code. `/api/v1/todos` returns `item_id="itm_59c20bbd72ec"`; `/api/v1/todos/item_59c20bbd72ec` -> 404 `todo item not found`.
- Repro: open `/todos#/todos/item_59c20bbd72ec` -> router falls back to `#/todos` (list). Open `/todos#/todos/itm_59c20bbd72ec` -> detail opens.
- Expected: the documented acceptance URL opens the job.
- Actual: the documented id is invalid; only `itm_...` works. Router behavior itself is correct (graceful fallback).
- Evidence: `04_deeplink_doc_id.png` vs `05_deeplink_real_id.png`.

### F-06 (MINOR) — Duplicate element IDs in page HTML

- Where: `frontend/todos.html:142-143`, `frontend/shorts.html:76-77`, `frontend/youtube.html:76-77`, `frontend/publish.html:76-77` — `id="mobileFabTop"` twice; `frontend/chat.html:73` and `:82` — `id="toastContainer"` twice, plus `mobileFabTop` at `:76`, `:85`, `:86` (3x).
- Impact: invalid HTML, duplicate-ID accessibility issue; `getElementById` only reaches the first node, the duplicates are dead DOM.
- Expected: one instance per page (copy/paste artifact from the monolith split).

### F-07 (MINOR) — Every MPA page loads all 5 feature bundles

- Where: `frontend/todos.html:171-178` and the same block on all 6 pages: `core.js`, `todos.js`, `shorts.js`, `youtube.js`, `publish.js`, `chat.js`, then `router.js`.
- Impact: `/youtube`, `/publish`, `/chat`, `/library` download/parse ~6,000 lines of unrelated feature code; contradicts "core.js + module từng feature + router.js" and increases collision risk.
- Expected: each page loads only its own feature module (plus core + router).

### F-08 (MINOR) — Long redirect URI is clipped in mobile warning cards

- Where: `/youtube` and `/publish` unconfigured-state cards render a long `<code>` URL without `overflow-wrap`/`word-break`; at 390 px the text is cut at the card edge (`.../auth/cal`).
- Evidence: `40_mobile_youtube.png`, `41_mobile_publish.png`.
- Expected: wrap or ellipsize the URI.

### F-09 (MINOR) — Unread badge contrast below AA when shown

- Where: inline badge style in every topbar, e.g. `frontend/todos.html:56`: `background:var(--held)` (`#EF4444`), `color:#fff`, `font-size:10px`.
- Contrast: white on `#EF4444` = ~3.76:1 (AA requires 4.5:1 for small text).
- Status: N/A live (0 unread); style inspected via computed CSS.
- Expected: darker red or larger/bolder text.

## 3. Totals

| Metric | Value |
|---|---|
| MPA pages tested | 6 (`/todos`, `/shorts`, `/youtube`, `/publish`, `/chat`, `/library`) |
| Steps executed | 49 |
| Screenshots | 49 (`out/qa_flows/*.png`) |
| Console errors | 0 (0 app, 0 external) |
| `pageerror` | 0 |
| HTTP >= 400 | 0 (0 app) |
| Failed requests | 0 |
| Deep links tested | 4 (`item_`, `itm_`, `?tab=shots`, bad id) |
| Tabs exercised | 7/7 detail tabs, each rendered, 0 errors |

No console error, no pageerror, no 4xx/5xx was emitted on any tested step. The three functional FAILs are layout/permission-logic defects, not runtime crashes.

## 4. Screenshot evidence map

| Screenshot | Proves |
|---|---|
| `01_root_redirect.png` | `/` -> `/todos` |
| `02_chat_before_reload.png`, `03_chat_after_reload.png` | Chat survives F5 (old monolith bug dead) |
| `04_deeplink_doc_id.png` | Given `item_...` id falls back to list (F-05) |
| `05_deeplink_real_id.png` | Actual `itm_...` id opens detail |
| `06_deeplink_tab_shots.png` | `?tab=shots` opens Shot tab |
| `07_deeplink_bad_id.png` | Bad id -> list, no crash |
| `08_nav_todos.png` ... `13_nav_library.png` | Nav URL/active per page; `13` shows library shell with no top nav (F-02) |
| `14_todo_list.png` | KPI + job card + CTA |
| `15_tab_1_overview.png` ... `21_tab_7_review_board.png` | All 7 tabs render |
| `22_review_board.png` | Review panel, identity, 2 action buttons (F-01 context) |
| `23_shot_comment_box.png` | Comment textarea + "Gửi" (not clicked) |
| `24_shot_grid.png` | 4-column grid, empty slots, no video layout break |
| `25_checklist_lazy.png` | 12 checklist rows + lazy sentinel |
| `26_upload_assemble_buttons.png` | Upload forms + disabled Assemble |
| `27_shorts.png`, `28_shorts_actions.png` | Shorts KPI/Inbox/Studio + 3 action buttons |
| `29_chat.png`, `30_chat_unread_badge.png` | Chat empty state; badge hidden |
| `31_youtube.png` | OAuth-unconfigured warning |
| `32_publish.png`, `33_publish_add_product_modal.png`, `34_publish_modal_closed.png` | Publish panels + add-product modal (opened/closed) |
| `35_library.png`, `36_library_search.png`, `37_library_source_filter.png` | 136 docs -> 29 "design" -> 10 by source |
| `38_mobile_todos.png` ... `43_mobile_library.png` | 390x844; `42` chat squeeze (F-04), `43` library zoom-out/overflow (F-03), `40`/`41` clipped URL (F-08) |
| `44_desktop_todos.png` ... `49_desktop_library.png` | 1440x900 no overflow; `49` library standalone header (F-02) |

## 5. Not tested (data / read-only limits)

- **C14** — no short exists (`/api/v1/shorts` = `[]`), so `#/shorts/{id}` detail/player was not exercised.
- **D17** — no thread/unread, badge hidden; only the resolved style was inspected (F-09).
- **B9 live scoring form** — claiming a review job (`/shots/next?mode=review`) writes a lease, so it was not clicked. The panel/empty state was verified; F-01 is from code/API inspection.
- **B10** — comment thread had 0 existing comments (shot 1); only the empty thread + composer were verified.
- **C13 Inbox expansion** — 0 proposals; only the empty grouped inbox was rendered.
- **D16 open thread** — 0 threads; the message composer only exists after opening a thread, so it was not rendered.
- **E18 Connect button** — YouTube OAuth is not configured, so the UI intentionally shows setup instructions instead of the Connect button; only `startYoutubeConnect` existence was verified.
- **Write flows** — review submit, comment send, upload, assemble, create thread/job, affiliate save were deliberately not executed.
