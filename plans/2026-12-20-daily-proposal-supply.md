# Đề xuất: Nguồn cung proposal hằng ngày (Daily Proposal Supply) — muse tự cào data, nộp proposal daily cho owner

Ngày: 2026-12-20 (10:35) · Trạng thái: **plan, CHƯA apply code** · Người yêu cầu: owner
Liên quan: `plans/2026-12-20-signal-heat-gate.md` (heat gate D1–D5 đã chốt) — mọi proposal daily đều phải qua heat gate `hot`-only.

## 1. Mục tiêu

Hiện tại muse chỉ pitch được từ signal do server quét sẵn (13 kênh YouTube + 9 RSS, `scan_sources` mỗi 6h; 133/135 proposal đang chờ có signal `primary_feed` không metrics). Owner muốn:

- Giao **mỗi muse tự đi cào data** (web/news/HN/Reddit/YouTube…) mỗi ngày, tự nộp **proposal kèm bằng chứng** — không phụ thuộc radar server.
- Hệ thống gom proposal trong ngày → chấm blind + heat gate như cũ → **chốt thành một bản tin daily gửi owner** (Telegram + web) để duyệt/từ chối.
- Có **hạn mức (quota) mỗi muse/ngày**, chống trùng, chống khai khống metrics.

## 2. Luồng tổng thể (một ngày)

```
07:00  mở round (proposal_supply_days: open)
  │  muse gọi GET /api/v1/muse/daily-supply → nhận brief: quota còn lại, cutoff, nguồn gợi ý, checklist bằng chứng
  │  muse tự crawl → POST /api/v1/muse-proposals  (kèm `evidence`: source_url, source_name, observed metrics)
  │  server tạo/khớp topic_signals (origin=muse_scout) → tính heat server-side (HN/Reddit/GDELT/YT outlier/freshness)
  │  → proposal vào vòng chấm blind 3 reviewer (như cũ) + heat_check (D1) → _settle: passes≥2 & hot → awaiting_owner; không hot → parked (D2)
17:00  cutoff: hết nhận proposal cho round hôm nay (submitted_n chốt)
20:00  deliver: gom toàn bộ awaiting_owner của round chưa gửi → Telegram digest + web "Daily" (GET /api/v1/owner/daily-proposals)
  │  owner bấm Duyệt/Từ chối ngay trên digest (callback pd:ok:{pid} / pd:no:{pid}) hoặc trên web
  │  proposal chưa xử lý: hạn chờ tính từ lúc deliver (delivered_at + 12h) — không bị expire trước khi owner kịp đọc
```

## 3. Nộp proposal kèm bằng chứng (muse tự cào)

### 3.1 Mở rộng `POST /api/v1/muse-proposals` (tương thích ngược)
- Body hiện tại (title, hook, angle, paradox, key_numbers, visual_scenes, source_url, source_note, mode=long_video, target_seconds, …) **giữ nguyên**.
- Thêm khối `evidence` (bắt buộc khi không có `signal_id`):
  ```json
  "evidence": {
    "source_url": "https://...",
    "source_name": "Hacker News / Smithsonian / Reddit r/space / YouTube …",
    "observed": {"points": 412, "comments": 148, "views": 1200000, "upvotes": 900},
    "observed_at": "2026-12-20T08:10:00+07:00",
    "extra_sources": [{"source_url": "...", "source_name": "...", "observed": {...}}]
  }
  ```
- Server:
  1. Kiểm tra `source_url` hợp lệ (http/https, host không rỗng; GET/HEAD 200 — timeout 6s; fail → `422 evidence_unverifiable`).
  2. Dedupe theo `source_url` / `title_norm` trong `topic_signals` (cùng window 72h như proposal): có rồi → gắn vào signal cũ + `signals+1`; chưa có → tạo `topic_signals` mới: `source_kind='muse_scout'`, `source_name='muse-01'`, `url=source_url`, `metrics_json={"muse_claimed":{...},"claimed_by":"muse-01","observed_at":...}`, `priority_score=0` (chờ heat server tính), `origin='muse_scout'`.
  3. `signal_id` (nếu có) hoặc signal vừa tạo được gán vào proposal như hiện tại.
- **Chống khai khống:** `muse_claimed` chỉ lưu để đối chiếu/audit, **không cộng điểm**. Heat do server tự tính lại từ nguồn của server (HN Algolia / Reddit / GDELT / YT outlier / freshness) theo `source_url` + title — đúng thiết kế heat gate. Lệch claimed vs actual ghi log `heat_mismatch` để soi muse nào hay khai khống.

### 3.2 Quota & cooldown
- Quota mặc định **2 proposal `muse_scout`/muse/ngày** (config `quota_per_muse`, env `VIDEO_DAILY_SUPPLY_QUOTA`). Vượt → `429 daily_quota_exceeded` (kèm giờ reset = open_at ngày kế).
- Giữ cooldown 20 phút/proposal như hiện tại; quota tính theo ngày local `Asia/Ho_Chi_Minh` (config `timezone`).
- Chỉ muse trong danh sách `scouts` (config, mặc định 3 muse đang scout) được nộp `muse_scout`; muse khác vẫn chỉ chấm như cũ.

## 4. Brief cho muse: `GET /api/v1/muse/daily-supply`

Trả về cho muse biết hôm nay làm gì:
```json
{
  "day": "2026-12-20", "status": "open",
  "quota_per_muse": 2, "quota_used_today": 1, "quota_left": 1,
  "cutoff_at": "17:00", "deliver_at": "20:00",
  "hot_so_far": 1, "target_per_day": 6,
  "brief_md": "Hôm nay ưu tiên: khoa học/không gian có bài báo lớn trong 48h; bằng chứng phải có source_url + số liệu quan sát được (points/views/upvotes) + thời điểm; không trùng title với 72h qua…",
  "sources_hint": ["Hacker News Best", "Reddit r/space + r/science", "Smithsonian", "NASA", "Ars Technica", "YouTube (13 kênh trong config)"],
  "evidence_required": ["source_url", "source_name", "observed.{points|views|upvotes}", "observed_at"]
}
```
- `brief_md` cấu hình được trong yaml (owner sửa được hằng ngày nếu muốn đổi hướng).
- Muse cũng thấy `daily_scout` như một task trong `GET /api/v1/work/next` (chèn giữa step 4 `long_proposal_review` và step 5 `signal_pitch`): khi round đang mở + muse còn quota + chưa đủ `target_per_day` → trả `{reason:"daily_scout", brief:{...}, submit_endpoint:"/api/v1/muse-proposals"}`. Không thay đổi thứ tự ưu tiên các task sản xuất/chấm hiện có.

## 5. Chốt sổ ngày & bản tin daily cho owner

### 5.1 Bảng `proposal_supply_days`
`day TEXT PRIMARY KEY, status TEXT (open|cutoff|delivered), opened_at REAL, cutoff_at REAL, delivered_at REAL, target_n INTEGER, submitted_n INTEGER, passed_review_n INTEGER, hot_n INTEGER, parked_n INTEGER, rejected_n INTEGER, digest_json TEXT, updated_at REAL`

### 5.2 Scheduler (`start_daily_supply_scheduler`, thread 60s, idempotent theo `day`)
- `open_at`: tạo row `open` nếu chưa có.
- `cutoff_at`: chốt số liệu `submitted_n`, `status='cutoff'`.
- `deliver_at`: `deliver_daily_supply(day)`:
  - Lấy proposal `supply_day = day`, `status='awaiting_owner'`, `delivered_at IS NULL` → sort `heat_score DESC, avg_score DESC`, cắt `digest_max_items` (mặc định 10).
  - Soạn digest Telegram: tiêu đề "📋 Proposal hôm nay — DD/MM · N đạt chuẩn / M nộp", funnel 1 dòng (nộp / qua chấm / hot / parked / rejected), từng item: `#i · title · heat xx (hot) · điểm 9.x · hết hạn HH:MM · hook 1 câu`.
  - Nút inline từng item: `✅ #i` (`pd:ok:{pid}`) · `❌ #i` (`pd:no:{pid}`) — mở rộng `service_telegram_bot._handle_proposal_callback` nhận prefix `pd:`: gọi `approve_proposal`/`reject_proposal`, rồi **render lại toàn bộ digest từ DB** (item đã xử lý đánh dấu ✅/❌, nút biến mất); message >48h không sửa được → fallback gửi tin mới (pattern đã có).
  - Nút phụ `🌐 Mở web` (URL button tới Short Studio → tab Daily, lọc ngày).
  - Ghi `delivered_at` cho từng proposal + `digest_json`, `status='delivered'`.
  - Không có item nào đạt chuẩn → gửi 1 dòng "Hôm nay không có proposal nào đạt chuẩn (nộp M, qua chấm K, parked P)" để owner biết hệ thống vẫn chạy (config `notify_empty: true`).

### 5.3 Xử lý trùng thông báo & hạn chờ
- `notify_mode` trong config: `daily` (mặc định) → `_notify_owner()` **không gửi tin lẻ** cho proposal thuộc round daily (chỉ gửi khi `deliver`); `instant` → giữ tin lẻ như cũ; `both` → cả hai. Proposal không thuộc round (radar) vẫn theo hành vi cũ.
- **Hạn chờ owner (quan trọng):** hiện expire = `decided_at + 12h`. Với daily, proposal chốt lúc 23:00 mà 20:00 hôm sau mới gửi digest thì đã hết hạn trước khi owner đọc. Sửa: với proposal `supply_day IS NOT NULL`, hạn chờ tính **`expire_at = delivered_at + 12h`** (cột `expire_at REAL` trên `muse_proposals`; `expire_stale()` dùng `COALESCE(expire_at, decided_at + expire_hours*3600)`). Proposal chưa kịp vào digest ngày nào thì `deliver` ngày kế tiếp gom lại, `expire_at` tính từ lúc gửi. Backlog 135 cũ không đổi (D4).

### 5.4 Web/API cho owner
- `GET /api/v1/owner/daily-proposals?date=YYYY-MM-DD` (admin): `{day, funnel:{submitted, passed_review, hot, parked, rejected, approved}, items:[{id,title,hook,summary,heat_score,heat_tier,heat_breakdown,avg_score,expire_at,status,origin,proposer}], delivered_at}`.
- `POST /api/v1/owner/daily-proposals/{date}/deliver` (admin): gửi lại/preview digest (idempotent theo `delivered_at` trừ khi `force=1`).
- `GET /api/v1/muse/supply-stats?days=14` (admin): bảng muse nào nộp nhiều/đạt hot/được owner duyệt — để giao quota cho xứng.

## 6. Điểm chèn code

| File | Vị trí | Thay đổi |
|---|---|---|
| `service_daily_supply.py` (mới) | — | config round, `open_round/cutoff/deliver_daily_supply`, `muse_brief()`, `owner_daily(date)`, `record_supply_event`, scheduler thread |
| `service_proposals.py` | `create_proposal()` ~L384–468 | nhánh `evidence` (không `signal_id`): validate URL → tạo/khớp signal `muse_scout`; quota check `429 daily_quota_exceeded`; gán `supply_day`, `origin`; cooldown giữ nguyên |
| `service_proposals.py` | `_settle()` ~L685–735 | (theo heat gate plan) + set `expire_at = NULL` cho tới khi deliver; ghi `heat_score` snapshot |
| `service_proposals.py` | `expire_stale()` ~L827–903 | dùng `expire_at` nếu có (daily) thay vì `decided_at + 12h` |
| `service_proposals.py` | `_notify_owner()` ~L1017+ | tôn trọng `notify_mode` (daily → bỏ qua tin lẻ cho round daily) |
| `service_proposals.py` | `PROPOSAL_STATUSES`, `_format_proposal`, `get_proposal`, `list_proposals` | thêm `origin`, `supply_day`, `expire_at`, `heat_score` |
| `service_heat.py` (mới, từ heat gate plan) | — | thêm adapter nhận `source_url` của muse (cùng HN/Reddit/GDELT), bỏ qua `muse_claimed` khi tính điểm |
| `service_script_factory.py` | `next_factory_task()` ~L1006–1146 | chèn step 4.5 `daily_scout` (sau long_proposal_review, trước signal_pitch) khi round mở + còn quota + chưa đủ target |
| `service_telegram_bot.py` | `_handle_proposal_callback` ~L129–205 | nhận `pd:ok:{pid}` / `pd:no:{pid}`: duyệt/từ chối rồi render lại digest từ DB |
| `main.py` | startup ~L184–192 | `start_daily_supply_scheduler(store, proposals, ...)`; routes mục 4 + 5.4; mở rộng `POST /api/v1/muse-proposals` schema |
| `store.py` / migrations | — | cột `muse_proposals.origin`, `supply_day`, `expire_at`, `heat_score`, `delivered_at`; `topic_signals.origin`, `submitted_by`; bảng `proposal_supply_days` |
| `config/script_factory.yaml` (hoặc `config/daily_supply.yaml`) | khối `daily_supply:` | `enabled, timezone, open_at, cutoff_at, deliver_at, quota_per_muse: 2, target_per_day: 6, digest_max_items: 10, notify_mode: daily, notify_empty: true, scouts: [...], brief_md, sources_hint` |
| `docs/MUSE_OPS_CONTRACT.md`, `docs/TOPIC_RUBRIC.md`, `AGENT_API_GUIDE.md` | — | mục "Daily supply": brief, evidence bắt buộc, quota, lỗi 429/422 mới, callback `pd:` |
| `tests/test_daily_supply.py` (mới) | — | round mở/cutoff/deliver; quota 429; evidence thiếu/URL hỏng 422; dedupe signal muse_scout; digest gom đúng item + expire_at = delivered+12h; callback `pd:` duyệt/từ chối; notify_mode daily không gửi tin lẻ; scheduler idempotent |
| `frontend` (tuỳ chọn P1) | Short Studio → Inbox đề xuất | tab "Daily" gọi `GET /api/v1/owner/daily-proposals` |

## 7. Rủi ro & kiểm soát

1. **Spam / chất lượng thấp khi muse tự cào:** quota 2/ngày/muse + cooldown 20 phút + blind review 3 phiếu + heat gate `hot`-only (D2) + dedupe 72h. Proposal không hot → `parked`, không tới owner.
2. **Khai khống metrics:** server chỉ tin heat tự tính; `muse_claimed` lưu audit, log `heat_mismatch`; URL phải fetch được (200).
3. **Trùng với radar server:** dedupe `source_url`/`title_norm` toàn cục giữa `radar` và `muse_scout`; trùng thì gộp `signals+1` vào signal/proposal cũ, không tạo mới.
4. **Owner ngập / trễ hạn:** digest cắt tối đa 10 item/ngày (phần còn lại nằm web inbox); `expire_at = delivered_at + 12h` để không chết trước khi owner đọc; digest rỗng vẫn báo 1 dòng.
5. **Đói hàng ngày:** `hot`-only + nguồn keyless có thể ra 0–1 proposal/ngày lúc đầu → chấp nhận (owner đã chọn khắt khe); đo yield 7 ngày đầu, nếu < 2/ngày thì xử lý theo thứ tự: mở rộng danh sách kênh YouTube → thêm nguồn keyless → owner quyết định hạ ngưỡng (không tự nới).
6. **Muse không có công cụ crawl:** muse là agent gọi API; brief phải ghi rõ nguồn gợi ý + format bằng chứng; nếu muse không nộp được, round vẫn chạy với radar như cũ (daily_scout chỉ là task thêm, không chặn).
7. **Repo 387 file dirty:** làm sau khi dọn nhánh, cùng nhánh `feat/signal-heat-gate-20261220` hoặc nhánh nối tiếp `feat/daily-supply-20261220` (sau khi heat gate Phase 0 xong, vì daily phụ thuộc heat).

## 8. Lộ trình

- **Phase 0 (0.5–1 ngày):** schema + `service_daily_supply.py` + nhánh `evidence` trong `create_proposal` + quota + brief + `GET /api/v1/owner/daily-proposals`; chưa gửi Telegram.
- **Phase 1 (3–5 ngày, pilot):** bật round cho 2 scout (quota 1/ngày), `notify_mode: instant` (giữ tin lẻ), digest chỉ ghi web/log — đo: số nộp, tỷ lệ qua chấm, tỷ lệ hot, lỗi evidence.
- **Phase 2:** bật deliver Telegram + `notify_mode: daily` + `expire_at`; mở 3 scout, quota 2/ngày, target 6/ngày; bật callback `pd:`.
- **Phase 3 (sau 2 tuần):** xem `supply-stats` để phân quota theo muse; tinh chỉnh `brief_md`, target, ngưỡng (chỉ khi owner chốt).

## 9. Cần owner chốt (mặc định đề xuất trong ngoặc)

1. Quota mỗi muse/ngày (đề xuất **2**), số scout tham gia (đề xuất **3 muse đang scout**), target/ngày (đề xuất **6**).
2. Giờ mở / cutoff / gửi digest theo giờ VN (đề xuất **07:00 / 17:00 / 20:00**).
3. Thông báo: chỉ digest daily hay giữ cả tin lẻ (đề xuất **chỉ digest daily**; proposal radar ngoài round vẫn tin lẻ).
4. Gia hạn chờ owner cho proposal daily: `delivered_at + 12h` (đề xuất **có** — bắt buộc nếu gửi daily 20:00).
5. Muse tự cào có được nộp cho cả topic không nằm trong nguồn gợi ý không (đề xuất **có**, miễn có evidence + heat server đạt hot).
6. Làm ngay sau heat gate Phase 0, hay gộp chung một nhánh code?

## 10. Thực thi 2026-12-20 — Phase 2

- Code xong: digest Telegram (HTML, cắt title 160/hook 120 ký tự, tổng < 4096 + nút `✅ #i` / `❌ #i` → `pd:ok:{day}:{pid}` / `pd:no:{day}:{pid}` — kèm ngày để item backlog render đúng digest + `🌐 Mở web`),
  callback `pd:` duyệt/từ chối rồi render lại digest từ DB (item đã xử lý đổi dấu, mất nút; tin >48h fallback
  gửi tin mới), lỗi Telegram không chặn deliver web; `GET /api/v1/muse/supply-stats?days=14`;
  frontend Short Studio có khối Daily + mục Parked + nút Re-check heat; `expire_at = delivered_at + 12h`.
- Bật trên prod bằng env `VIDEO_DAILY_SUPPLY=1` (yaml repo giữ `enabled: false` để test/CI không đổi hành vi);
  tắt nhanh bằng cách bỏ env + restart. Chạy cùng heat gate `mode: shadow` — reviewer phải gửi `heat_check`.
- Phase 3 còn lại: log `heat_mismatch` claimed-vs-actual theo muse, tự phân quota theo `supply-stats`,
  đối chiếu view/retention sau 30 ngày.

## 11. Chốt 20/12 14:20 — bảo đảm daily + enforce khắt khe

- Heat gate prod chuyển `VIDEO_HEAT_GATE=on`: chỉ proposal `hot` (≥55) + 2/3 phiếu pass (≥9.0, sàn hook 2.9,
  comment ≥40) mới tới `awaiting_owner`; còn lại `parked`. 9 proposal đã vào awaiting_owner trong cửa sổ shadow
  (8 radar + 1 daily, heat 10–51) được park hồi tố; 126 backlog cũ giữ nguyên (D4).
- Bảo đảm mỗi scout có 1 proposal daily/ngày: `first_daily_scout_task()` ưu tiên trước buffer cap / hàng chấm /
  khoá sản xuất cho tới khi scout nộp proposal `muse_scout` đầu tiên trong ngày; `muse_brief` thêm
  `submitted_by_caller_today`.

## 12. Thực thi tiếp 20/12 14:20–14:45

- Bật `VIDEO_HEAT_GATE=on` trên prod: 3 proposal daily đầu tiên (heat 10–30) + 8 radar vào awaiting_owner
  trong cửa sổ shadow (heat 10–51) đã được **park hồi tố** (11 cái) — không tới owner; 126 backlog cũ giữ nguyên (D4).
  Sau bật `on`, proposal daily heat 10 có 2 phiếu pass (9.6/10) đã tự động `parked` — cổng strict chạy đúng.
- Thêm `evidence.title` (tiêu đề gốc) → lưu `metrics_json.original_title`; `service_heat` ưu tiên tiêu đề này
  khi truy vấn HN/Google News (title proposal là hook sáng tạo nên trước đây đếm thiếu heat, vd. tin 556 điểm
  trên HN chỉ ra 10 điểm). Cập nhật `brief_md` + `sources_hint` yaml: chọn chủ đề HN ≥300 điểm / ≥25 outlet /
  YouTube outlier, gửi URL gốc + tiêu đề gốc.

## 13. Chốt 20/12 17:17 — tăng quota daily

- Owner yêu cầu 3 scout nộp nhiều hơn 2/muse → `daily_supply.quota_per_muse: 4`, `target_per_day: 12`
  (3 scout × 4 = 12/ngày). Cooldown 20 phút/proposal giữ nguyên (mỗi muse nộp 4 cái trong ~1h10m).
  Áp dụng từ ngày kế (round 20/12 đã cutoff 17:00).
