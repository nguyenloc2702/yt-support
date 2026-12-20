# Đề xuất: Bộ lọc "bằng chứng nhu cầu" (heat gate) — chốt tại cổng chấm proposal

Ngày: 2026-12-20 (v2, 10:25) · Trạng thái: **plan đã chốt quyết định, CHƯA apply code** · Người yêu cầu: owner
Bổ sung (10:35): nguồn cung proposal daily từ muse tự cào data — xem `plans/2026-12-20-daily-proposal-supply.md` (mọi proposal daily đều qua heat gate này).

## 0. Quyết định owner đã chốt (2026-12-20 10:23)

| # | Câu hỏi | Chốt |
|---|---|---|
| D1 | Gate ở đâu | **Ngay lúc chấm điểm proposal, trước khi đưa owner duyệt** — reviewer muse phải check heat trong phiếu chấm; server enforce ở `_settle` (cổng `awaiting_owner`). Không đặt gate ở `signal_pitch`. |
| D2 | Chế độ | **Khắt khe: `hot`-only** — không fallback `warm`. Proposal không đạt `hot` không bao giờ tới `awaiting_owner`. |
| D3 | YouTube Data API key | **Không có** → bỏ thành phần "YouTube search demand"; heat score chỉ dùng nguồn keyless. |
| D4 | 135 proposal đang chờ | **Giữ duyệt tay**, không hồi tố, không đổi hàng chờ hiện tại. |
| D5 | Bước tiếp | **Chỉ làm plan trước**, chưa code. |

## 1. Bối cảnh & số liệu prod (đo 20/12 09:30–10:15)

| Dữ liệu hiện có trên prod | Số |
|---|---|
| Tổng `topic_signals` | 712 |
| `primary_feed` (RSS báo) — priority phẳng 1.5, **không có metrics** | 576 |
| `youtube_channel` (có views, median kênh, outlier_ratio) | 136 |
| YouTube outlier (`is_outlier=true`, ratio ≥ 1.8, views ≥ 100k) | 26 (hầu hết từ scan 09/12, đa số đã rejected) |
| YouTube signal mới 7 ngày qua | 8 (6 còn `new`) |
| 135 proposal `awaiting_owner`: signal là `primary_feed` | 133 |
| 135 proposal `awaiting_owner`: signal là `youtube_channel` | 4 (chỉ 1 outlier thật: Veritasium 24.5M views, ratio 2.53×) |

Hệ quả: phần lớn tín hiệu hiện tại **không có metrics** → heat phải được **tính thêm (enrich)** từ nguồn ngoài keyless, và vì D2 chọn `hot`-only nên phải chạy **shadow + backfill đo yield** trước khi bật chặn thật.

## 2. Định nghĩa heat — nguồn keyless (D3)

- **Tier A — Outlier đã kiểm chứng:** video kênh cùng ngách (13 kênh trong `config/script_factory.yaml`) vượt outlier: `views ≥ 100k` và `views / median_kênh ≥ 1.8`. Nguồn: RSS YouTube đã có sẵn trong `scan_sources()`.
- **Tier B — Đa nguồn đang lên:** HN (Algolia API), Reddit (search JSON), báo chí (GDELT DOC API) — cả ba đều free, không cần key.
- **Tier C — 1 nguồn, không metrics:** 133/135 proposal hiện tại → mặc định `cold` (0 điểm heat cho tới khi enrich ra số).

## 3. Heat score 0–100 (khởi điểm, hiệu chỉnh sau shadow)

Tổng đúng 100 sau khi bỏ YouTube search (D3):

| Thành phần | Nguồn (keyless) | Điểm tối đa | Cách tính khởi điểm |
|---|---|---|---|
| YouTube outlier | RSS YouTube (đã có) | 40 | `is_outlier` & views ≥ 100k: `min(40, 20 × outlier_ratio)` |
| Hacker News | HN Algolia API (`hn.algolia.com/api/v1/search`) | 20 | points ≥ 300 → 20; 100–299 → 12; 30–99 → 6 |
| Reddit | Reddit search JSON (cần User-Agent, backoff) | 15 | upvotes ≥ 1000 → 15; 300–999 → 10; 100–299 → 5 |
| Báo chí (velocity) | GDELT DOC API (`api.gdeltproject.org/api/v2/doc/doc`) | 15 | số outlet đưa tin 48h: ≥ 40 → 15; 15–39 → 10; 5–14 → 5 |
| Độ tươi của peg | `created_at` của signal | 10 | ≤ 48h → 10; ≤ 7 ngày → 6; ≤ 14 ngày → 3 |

- **Tầng:** `hot` ≥ **55** · `warm` 35–54 · `cold` < 35. **Chỉ `hot` đi tiếp** (D2); `warm`/`cold` không tới owner.
- Nguồn nào lỗi/không tìm thấy → thành phần đó = 0, không chặn oan, có log `heat_json` để soi.
- Chống "bẫy outlier": outlier của đối thủ = đã có người làm → reviewer vẫn phải đối chiếu **góc khác video gốc** (ghi vào `TOPIC_RUBRIC.md`, dùng `evidence.heat` + `evidence.source_name`).

## 4. Luồng chấm mới (D1) — reviewer muse check heat, server enforce

### 4.1 Reviewer nhận gì khi chấm
- `GET /api/v1/muse-proposals/next` và `GET /api/v1/work/next` (nhánh `long_proposal_review`): khối `evidence` trả thêm
  `heat: {score, tier, breakdown, checked_at, sources:[...]}` (tính lazy, cache TTL 2h trên `topic_signals.heat_*`).
- `_signal_evidence()` (`service_proposals.py` ~L518–550) gộp heat vào evidence hiện có (`views/median/outlier_ratio/is_outlier`).

### 4.2 Phiếu chấm bắt buộc khai báo heat check
- `POST /api/v1/muse-proposals/{id}/reviews` thêm field **bắt buộc** `heat_check: "hot" | "not_hot"` (validate ở route + service).
- Server đối chiếu với tier nó tự tính tại thời điểm nhận phiếu:
  - Lệch → `422 heat_check_mismatch` (reviewer phải xem evidence thật, không đoán).
  - `heat_check = "not_hot"` → phiếu tính **fail** bất kể 4 trục (comment vẫn bắt buộc ≥ 40 ký tự, nêu rõ bằng chứng thiếu).
  - `heat_check = "hot"` → phiếu chấm bình thường theo 4 trục + sàn hook 2.9 + sàn 600s.
- Cập nhật `docs/TOPIC_RUBRIC.md` lên `TOPIC_RUBRIC@v2`: thêm mục "Demand evidence (heat)" — mô tả 5 thành phần, ngưỡng 55, luật fail khi `not_hot`; preflight ack đổi sang `TOPIC_RUBRIC@v2` (giữ nhận cả v1 trong 1 chu kỳ chuyển tiếp, log cảnh báo).

### 4.3 `_settle()` — cổng chặn cuối (server tự tính lại, không tin phiếu)
- Trước khi set `awaiting_owner`: recompute heat nếu cache quá 2h.
- `passes ≥ 2` **và** `tier == "hot"` → `awaiting_owner` + Telegram notify như hiện tại (kèm heat score trong tin).
- `passes ≥ 2` **nhưng** `tier != "hot"` → status mới **`parked`**: không vào hàng chờ owner, không gửi Telegram, đóng signal về `new` (để pitch lại khi chủ đề nóng lên) — hoặc giữ signal `proposed`? → chọn: thả signal về `new`, xoá back-link, `proposal_id=NULL` (giống nhánh expired), ghi `park_reason='heat_gate'`, `heat_score` snapshot vào proposal.
- `fails` đủ → `rejected` như hiện tại (không đổi).
- `parked` không tính vào hàng chờ duyệt; owner xem được ở mục riêng "Parked — thiếu bằng chứng nhu cầu" (read-only, có nút "re-check heat" cho admin).
- Thêm `parked` vào `PROPOSAL_STATUSES`; list API `?status=parked`; mọi chỗ đang check `status in (...)` rà lại (đặc biệt dedupe window: `parked` có được tính là proposal đang mở để gộp trùng không → **không**, chỉ `proposed/under_review/awaiting_owner/needs_script` như hiện tại).

### 4.4 Không đổi
- `next_factory_task()` step 5 `signal_pitch`: vẫn phát signal `new` như cũ (D1 — gate ở cổng chấm, không phải cổng phát). *Tuỳ chọn mềm:* đổi `ORDER BY priority_score DESC` → `ORDER BY heat_score DESC, priority_score DESC` (chỉ đổi thứ tự, không chặn) — bật kèm Phase 2.
- `create_proposal()`: không bắt buộc `signal_id` mới, không chặn `cold` tại đây (giữ nguyên luồng pitch).
- 135 proposal `awaiting_owner` hiện có: **giữ nguyên, duyệt tay** (D4). Backfill heat chỉ để đo, không đổi trạng thái/hàng chờ.

## 5. Điểm chèn code (chính xác)

| File | Vị trí | Thay đổi |
|---|---|---|
| `service_heat.py` (mới) | — | `compute_heat(store, signal)` → `{score, tier, breakdown, checked_at, sources}`; adapters HN Algolia / Reddit / GDELT (httpx, timeout 6s, retry 1, cache TTL 2h); `ensure_heat_columns(store)`; `refresh_heat(store, signal_id, force=False)` |
| `service_script_factory.py` | `ensure()` ~L108–123 | ALTER `topic_signals` thêm `heat_score REAL DEFAULT 0`, `heat_json TEXT`, `heat_checked_at REAL` (cùng pattern `priority_score` đang có) |
| `service_script_factory.py` | `scan_sources()` ~L317–372 | sau `ingest_signals()`: gọi `refresh_heat()` cho signal mới thêm (chỉ khi `VIDEO_HEAT_ENRICH=1`, mặc định bật ở Phase 1; lỗi mạng không làm hỏng scan) |
| `service_script_factory.py` | `list_signals()` ~L375–394 | trả thêm `heat_score/tier/heat_json`; `?tier=` filter |
| `service_script_factory.py` | `next_factory_task()` step 5 ~L1105–1146 | (Phase 2, tuỳ chọn mềm) `ORDER BY heat_score DESC, priority_score DESC` |
| `service_proposals.py` | `PROPOSAL_STATUSES` ~L35 | thêm `parked` |
| `service_proposals.py` | `next_review_proposal()` ~L470–516 | evidence kèm `heat` (gọi `refresh_heat` nếu cache > 2h) |
| `service_proposals.py` | `submit_proposal_review()` / route `POST .../reviews` (`main.py` ~L4407–4441) | bắt buộc `heat_check`; validate khớp tier server; `not_hot` → verdict fail |
| `service_proposals.py` | `_settle()` ~L685–735 | gate `tier == "hot"` trước khi `awaiting_owner`; không đạt → `parked` + thả signal về `new` + ghi `park_reason='heat_gate'` |
| `service_proposals.py` | `_format_proposal()` / `get_proposal()` | trả `heat_score`, `heat_tier`, `park_reason` |
| `main.py` | routes `muse-proposals` | `GET ?status=parked`; `POST /api/v1/muse-proposals/{id}/heat-refresh` (admin); `GET /api/v1/signals?tier=hot` |
| `config/script_factory.yaml` | khối mới `heat_gate:` | `mode: shadow|on|off`, `hot_threshold: 55`, `warm_threshold: 35`, `cache_ttl_sec: 7200`, `weights: {yt_outlier: 40, hn: 20, reddit: 15, gdelt: 15, freshness: 10}` |
| `docs/TOPIC_RUBRIC.md` | lên `TOPIC_RUBRIC@v2` | mục Demand evidence + luật `heat_check`; preflight nhận v2 (v1 cảnh báo 1 chu kỳ) |
| `tests/test_heat_gate.py` (mới) | — | score/tier; `heat_check` mismatch 422; `not_hot` → fail; `_settle` hot→awaiting_owner, warm/cold→parked + signal về `new`; `parked` không vào dedupe; adapter lỗi → 0 điểm không crash |
| `tests/test_muse_proposals.py`, `test_signal_lifecycle.py` | cập nhật | payload review thêm `heat_check`; status list mới |

Env điều khiển: `VIDEO_HEAT_GATE` = `off | shadow | on` (mặc định `shadow` khi deploy Phase 1), `VIDEO_HEAT_ENRICH` (mặc định `1`), `VIDEO_HEAT_HOT_THRESHOLD` (mặc định 55, override được không cần sửa yaml).

## 6. Rủi ro & xử lý (D2 khắt khe nên càng phải đo trước)

1. **Đói proposal tới owner:** `hot`-only + nguồn hiện tại (chỉ 1 outlier thật/135) → có thể gần như không còn proposal nào đủ chuẩn. Bắt buộc **Phase 0–1 shadow** đo yield thật (backfill 7 ngày + theo dõi 7 ngày) trước khi bật `on`. Nếu yield quá thấp, các đòn xử lý theo thứ tự: (a) mở rộng danh sách kênh YouTube (đề xuất +15–20 kênh/ngách, verify RSS như đợt 09/12) → tăng Tier A; (b) thêm nguồn keyless khác (Wikipedia pageviews API, Google News RSS count); (c) owner quyết định hạ ngưỡng 55 → 50/45; **không tự động nới**.
2. **Reviewer "chấm cho có":** chặn bằng `heat_check` bắt buộc + server đối chiếu tier; phiếu `not_hot` auto-fail; comment vẫn ≥ 40 ký tự.
3. **Heat trễ so với lúc chấm:** cache 2h; `_settle` recompute nếu quá TTL — chủ đề nóng lên giữa chừng vẫn được ghi nhận; nguồn lỗi tạm thời → giữ điểm cũ trong cache, không tụt oan.
4. **Rate limit / API ngoài:** HN Algolia & GDELT free không key; Reddit cần User-Agent + backoff, giới hạn ~1 req/2s; tất cả chạy trong thread scan 6h/lần nên tải thấp; timeout 6s, lỗi bỏ qua nguồn đó.
5. **Nhiễu:** GDELT đếm cả báo lá cải; breakdown lưu trong `heat_json` để soi từng ca; hiệu chỉnh trọng số sau shadow.
6. **Repo đang 387 file dirty trên `main`** → trước khi code phải tách nhánh sạch (bước 0 giống plan hardening: commit wip riêng → branch `feat/signal-heat-gate-20261220`), không đụng đè file đang sửa.

## 7. Lộ trình (chưa chạy — chờ owner duyệt plan)

- **Phase 0 — Nền (0.5 ngày):** `service_heat.py` + cột DB + config; backfill heat cho signal 7 ngày qua và 135 proposal đang chờ (**chỉ đo, không đổi trạng thái** — D4); báo cáo phân bố hot/warm/cold + yield ước tính/ngày.
- **Phase 1 — Shadow (≥ 7 ngày):** enrich heat mọi signal mới; reviewer nhận evidence heat và gửi `heat_check` (bắt buộc); `_settle` **chưa chặn** — chỉ ghi log `would_park` khi passes ≥ 2 nhưng không hot. Đo: yield hot/ngày, số proposal passes bị park, chất lượng nhóm hot so với nhóm thường (owner đối chiếu tay).
- **Phase 2 — Bật gate (`VIDEO_HEAT_GATE=on`):** `_settle` hot-only → `parked`; `parked` có tab riêng + nút re-check; (tuỳ chọn) sort `signal_pitch` theo heat. Kill-switch về `shadow`/`off` không cần deploy lại.
- **Phase 3 — Hiệu chỉnh:** sau 30 ngày đối chiếu nhóm proposal qua gate vs view/retention thực tế (khi nối YouTube) để chỉnh trọng số/ngưỡng; báo cáo owner.

## 8. Việc cần làm ngay khi owner duyệt plan

1. Dọn nhánh (tách khỏi 387 file dirty) → `feat/signal-heat-gate-20261220`.
2. Làm Phase 0 + báo cáo yield backfill trước khi viết tiếp Phase 1.
3. Chỉ sau khi owner xem số yield mới chốt ngưỡng 55 và thời điểm bật Phase 2.

## 9. Thực thi 2026-12-20 (sau Phase 0) — đổi nguồn heat + Phase 1 shadow

- **Đổi nguồn (12:45):** đo từ cả VPS lẫn máy local: Reddit `search.json` trả 403 "Blocked"
  mọi request; GDELT HTTPS timeout TLS handshake, HTTP trả 429 "one request every 5 seconds".
  Google News RSS (`news.google.com/rss/search?q=... when:2d`) trả 200 ~0.5s ổn định.
  → `service_heat.py` thay `reddit (15)` + `gdelt (15)` bằng `news (25)` = số outlet báo khác nhau
  đưa tin 48h (title trùng ≥ 2 token); trọng số còn `yt_outlier 40 · hn 20 · news 25 · freshness 10 = 100`,
  ngưỡng giữ `hot ≥ 55 · warm 35–54 · cold < 35`.
- **Backfill lại trên DB prod (12:59, read-only, 332 signal):** hot=4, warm=19, cold=309
  (trước đó 0/1/327 vì thiếu nguồn). 135 proposal `awaiting_owner`: would_be_hot=3, would_be_parked=132.
  Báo cáo: `_muse_run/heat_backfill_2026-12-20_v2.txt` / `.json`. → ngưỡng 55 đạt được, không cần hạ.
- **Phase 1 (code xong, deploy `mode: shadow`):** `heat_check` bắt buộc trong phiếu chấm
  (`422 heat_check_required` / `422 heat_check_mismatch`); `not_hot` là khai báo audit **không ép fail**
  (review chéo 20/12: ép fail thì shadow thành enforce, `parked`/`would_park` gần như không bao giờ xảy ra);
  cổng chặn nằm ở `_settle`: mode `on` → `parked` khi tier != hot, mode `shadow` → chỉ log `would_park`; `_settle`
  mode `shadow` ghi log `would_park`, mode `on` → `parked` (thả signal về `new`, `park_reason='heat_gate'`);
  `evidence.heat` + `heat_gate` trong payload chấm (cả `/muse-proposals/next` lẫn `/work/next`);
  `POST /api/v1/muse-proposals/{id}/heat-refresh` (admin) tính lại heat, parked + hot → về `awaiting_owner`;
  `TOPIC_RUBRIC@v2` (preflight vẫn nhận ack v1 trong chu kỳ chuyển tiếp, env `VIDEO_TOPIC_RUBRIC_ACCEPT_V1=0` để tắt).
  Bật `mode: on` sau khi đo yield shadow đủ (env `VIDEO_HEAT_GATE=on`, không cần deploy lại).
- **Phase 2/3 chưa làm:** đổi sort `signal_pitch` theo heat; log `heat_mismatch`; hiệu chỉnh trọng số sau 30 ngày.
