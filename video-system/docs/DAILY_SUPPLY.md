# Daily Proposal Supply — Phase 2 (Telegram digest + callback + web tab)

Ngày: 2026-12-20 · Trạng thái: **Phase 2 code xong** — bật trên prod bằng env
`VIDEO_DAILY_SUPPLY=1` (yaml repo vẫn để `enabled: false` để test/CI không đổi hành vi;
tắt nhanh bằng cách bỏ env + restart). Heat gate prod đã bật **`mode: on`** (20/12):
reviewer vẫn bắt buộc gửi `heat_check`; `_settle` chỉ cho proposal `hot` (≥55) vào
`awaiting_owner`, còn lại → `parked` (thả signal về `new`, owner xem ở mục Parked).
**Bảo đảm mỗi ngày có proposal daily:** mỗi scout có suất `daily_scout` ưu tiên số 1 khi
chưa nộp proposal `muse_scout` nào trong ngày — trả trước buffer cap, trước hàng chấm
`long_proposal_review`, và cả khi job sản xuất đang bận; nộp 1 proposal xong mới trở lại
thứ tự thường (chấm trước, quota thứ 2 ở step 4.5). `muse_brief` trả thêm
`submitted_by_caller_today`.
Plan: `plans/2026-12-20-daily-proposal-supply.md` · Liên quan: heat gate `plans/2026-12-20-signal-heat-gate.md`

## Luồng một ngày (giờ local, mặc định `Asia/Ho_Chi_Minh`)

```
07:00  mở round (proposal_supply_days.status='open')
  │  muse GET /api/v1/muse/daily-supply → brief: quota còn lại, cutoff, nguồn gợi ý, checklist evidence
  │  muse tự cào data → POST /api/v1/muse-proposals kèm `evidence`
  │  server: validate evidence (URL http/https + verify 200) → tạo/khớp topic_signals origin=muse_scout
  │          → heat server tự tính (service_heat.refresh_heat) → snapshot heat_score vào proposal
  │          → proposal origin='muse_scout', supply_day=YYYY-MM-DD, status='proposed'
  │          → chấm blind 3 reviewer như cũ (heat gate hot-only là Phase 1/2 của heat gate plan)
17:00  cutoff: hết nhận proposal, chốt funnel (submitted/passed_review/hot/parked/rejected)
20:00  deliver: gom awaiting_owner chưa giao (kể cả backlog ngày trước)
  │  → soạn digest HTML (cắt title 160/hook 120 ký tự, tổng < 4096) + nút ✅ #i / ❌ #i
  │    (pd:ok:{day}:{pid} / pd:no:{day}:{pid} — kèm ngày để item backlog render đúng digest) + 🌐 Mở web
  │  → gửi Telegram (nếu cấu hình token/chat); lỗi Telegram KHÔNG chặn deliver web
  │  item nhận delivered_at=now, expire_at=now + expire_hours (mặc định 12h)
  │  proposal daily chưa được giao digest KHÔNG bị expire_stale
  │  owner bấm ✅/❌ trên digest → duyệt/từ chối → render lại toàn bộ digest từ DB
  │  (item đã xử lý đổi ✅/❌ và mất nút; item còn chờ giữ nút; tin >48h fallback gửi tin mới;
  │   digest_json ghi TRƯỚC khi gửi Telegram; thiếu digest → render ok=false, không ghi đè tin)
```

`notify_mode: daily` tắt tin lẻ của proposal daily trong `_notify_owner()` (proposal radar vẫn gửi
như cũ). Digest lưu `proposal_supply_days.digest_json` (kèm `text`, `telegram_sent`,
`telegram_message_id`, `telegram_error`). Web inbox (`owner_daily`) trả **toàn bộ** item
`awaiting_owner` của ngày; chỉ digest bị cắt `digest_max_items`. Proposal daily settle sau giờ
deliver của ngày cũ sẽ được gom vào lần deliver kế tiếp (backlog `supply_day <= day AND delivered_at IS NULL`).
Frontend Short Studio → panel "Inbox đề xuất Short" có khối **Daily** (funnel + item + nút
Duyệt/Từ chối/Gửi digest ngay) và mục **Parked** kèm nút **Re-check heat**.

## Endpoints

| Method | Path | Scope | Mô tả |
|---|---|---|---|
| GET | `/api/v1/muse/daily-supply` | read | Brief cho muse: `day, status, quota_per_muse, quota_used_today, quota_left, cutoff_at, deliver_at, cutoff_ts, deliver_ts, hot_so_far, target_per_day, submitted_today, brief_md, sources_hint, evidence_required, is_scout`. Tắt tính năng → 409 `daily_supply_disabled`. |
| GET | `/api/v1/owner/daily-proposals?date=YYYY-MM-DD` | admin | `{day, status, enabled, opened_at, cutoff_at, deliver_at, delivered_at, funnel:{submitted,passed_review,hot,parked,rejected,approved}, items:[...], digest}`. `date` trống = hôm nay; sai định dạng → 422 `invalid_date`. |
| POST | `/api/v1/owner/daily-proposals/{date}/deliver?force=0|1` | admin | Chốt digest + gửi Telegram (idempotent theo `delivered_at`; `force=1` soạn lại digest và gửi lại, không reset `delivered_at/expire_at` của item đã giao). Trả `telegram_sent, telegram_message_id, telegram_error, text, reply_markup`. |
| GET | `/api/v1/muse/supply-stats?days=14` | admin | Hiệu suất từng muse scout: `submitted, hot, approved, rejected, parked, pending, avg_heat, hot_rate, approval_rate` (chỉ proposal `origin='muse_scout'`). |

Task dispatch: `GET /api/v1/work/next` (via `service_script_factory.next_factory_task`) có step 4.5
`daily_scout` giữa `long_proposal_review` và `signal_pitch`, chỉ khi `daily_supply.enabled=true`,
round `open`, caller là scout, còn quota và `submitted_today < target_per_day`:
`{"reason":"daily_scout","script_factory":{"brief":{...},"submit_endpoint":"/api/v1/muse-proposals"}}`.

## Evidence format (gửi kèm `POST /api/v1/muse-proposals`)

```json
{
  "title": "...", "hook": "...", "mode": "news|long_video", "lang": "en",
  "evidence": {
    "source_url": "https://...",
    "source_name": "Hacker News / Smithsonian / Google News / YouTube …",
    "title": "Tiêu đề GỐC của bài/video nguồn (tuỳ chọn, nên gửi nếu khác title proposal)",
    "observed": {"points": 412, "comments": 148, "views": 1200000, "upvotes": 900},
    "observed_at": "2026-12-20T08:10:00+07:00",
    "extra_sources": [{"source_url": "https://...", "source_name": "..."}]
  }
}
```

- `observed` / `observed_at` / `extra_sources` / `title` không bắt buộc; `source_url` + `source_name` bắt buộc.
- `evidence.title` (tiêu đề gốc) được lưu vào `metrics_json.original_title`; heat dùng tiêu đề này
  để truy vấn HN/Google News thay cho title hook sáng tạo của proposal (tránh đếm thiếu heat).
- `source_url` nên là **URL gốc** của bài/video đang hot (không phải bài blog viết lại) — heat gate
  yêu cầu `hot` ≥ 55 mới tới owner: HN front page ≥300 điểm, ≥25 outlet báo trong 48h, hoặc video
  YouTube outlier.
- `verify_url` chỉ cho `http/https` và chặn SSRF: IP private/loopback/link-local/reserved (kể cả
  `localhost`, `10.x`, `169.254.169.254`, `::1`) và redirect sang các đích đó.
- `muse_claimed` chỉ lưu audit trong `topic_signals.metrics_json`, **không cộng điểm** — heat do server
  tự tính từ nguồn của server (`service_heat`).
- Signal tạo mới: `source_kind='muse_scout'`, `source_name=<caller>`, `origin='muse_scout'`,
  `submitted_by=<caller>`, `priority_score=0`; `metrics_json.muse_claimed` giữ `observed`,
  `source_name` gốc của evidence, `observed_at`, `extra_sources`. Nếu có signal `status='new'`
  trùng `url` hoặc `title_norm` **và không bị muse khác giữ lease** → tái dùng signal đó.
- Dedupe 72h của proposal chạy trước quota: trùng title/source_url → `deduped=true`, không tiêu quota.
- Kill-switch: tắt `daily_supply` giữa chừng → proposal daily cũ quay về hành vi thường
  (gửi tin lẻ Telegram trở lại, `expire_stale` dùng hạn `decided_at + 12h`) — không bị kẹt.

## Quota & error codes

| HTTP | code | Khi nào |
|---|---|---|
| 409 | `daily_supply_disabled` | Gửi `evidence` hoặc gọi brief khi `enabled=false`. |
| 403 | `not_a_scout` | Caller không nằm trong `scouts` (khi danh sách không rỗng). |
| 422 | `evidence_invalid` | `evidence` không phải object; thiếu/sai `source_url` (không phải http/https có host), thiếu `source_name`, `observed` không phải object, `extra_sources` sai dạng. |
| 422 | `evidence_unverifiable` | `verify_url=true` và HEAD/GET không trả 200–399 (timeout 6s). |
| 429 | `daily_quota_exceeded` | `quota_used(caller, hôm nay) >= quota_per_muse` (chỉ đếm proposal `origin='muse_scout'`). Quota reset lúc 00:00 ngày kế (giờ local). |
| 409 | `daily_round_closed` | Round hôm nay đã `cutoff`/`delivered` (scheduler chốt sau 17:00) — không nhận proposal daily mới. |
| 429 | `scout_cooldown` | Giữ nguyên cooldown 20 phút/proposal như cũ (kiểm sau quota). |
| 422 | `invalid_date` | Route owner nhận `date` sai `YYYY-MM-DD`. |
| 422 | `future_day` | `deliver` cho ngày tương lai (so với ngày local hiện tại). |

## Schema thêm (idempotent qua `service_daily_supply.ensure`)

- `muse_proposals`: `origin TEXT NOT NULL DEFAULT 'radar'`, `supply_day TEXT`, `expire_at REAL`,
  `heat_score REAL`, `delivered_at REAL`.
- `topic_signals`: `origin TEXT NOT NULL DEFAULT 'radar'`, `submitted_by TEXT`.
- Bảng `proposal_supply_days(day PK, status open|cutoff|delivered, opened_at, cutoff_at, deliver_at,
  delivered_at, target_n, submitted_n, passed_review_n, hot_n, parked_n, rejected_n, digest_json, updated_at)`.

## Config (`config/script_factory.yaml` → `daily_supply:`)

```yaml
daily_supply:
  enabled: false            # Phase 1 pilot mới bật (env VIDEO_DAILY_SUPPLY=1 override)
  timezone: "Asia/Ho_Chi_Minh"
  open_at: "07:00"
  cutoff_at: "17:00"
  deliver_at: "20:00"
  quota_per_muse: 4        # 3 scout × 4 = 12/ngày (owner chốt 20/12 17:17)
  target_per_day: 12
  digest_max_items: 10
  notify_mode: daily        # daily | instant | both
  notify_empty: true
  telegram: true            # gửi digest qua Telegram khi có VIDEO_TELEGRAM_BOT_TOKEN/CHAT_ID
  web_url: "https://vidfac.gacdero.vn"   # nút "Mở web" trong digest (env VIDEO_PUBLIC_BASE_URL override)
  verify_url: true
  scouts: ["muse-01", "muse-02", "muse-03"]
  brief_md: "..."
  sources_hint: [...]
```

Env override: `VIDEO_DAILY_SUPPLY` (1/0 → `enabled`), `VIDEO_DAILY_SUPPLY_QUOTA` (int),
`VIDEO_DAILY_SUPPLY_TARGET` (int), `VIDEO_DAILY_SUPPLY_VERIFY_URL` (1/0),
`VIDEO_DAILY_SUPPLY_SCHEDULER` (0 để tắt thread scheduler). Giá trị env sai định dạng bị bỏ qua.

## Trạng thái Phase 2

- Đã có: schema, config, evidence branch + quota, brief, `owner_daily`, `deliver_daily_supply`
  (web + Telegram digest + nút `pd:ok`/`pd:no` + `🌐 Mở web`), callback render lại digest từ DB,
  `expire_at`/`notify_mode: daily`, scheduler thread, step 4.5 `daily_scout`,
  `GET /api/v1/muse/supply-stats`, frontend khối Daily + mục Parked + nút Re-check heat,
  heat gate `mode: shadow|on` (`heat_check` bắt buộc, `422 heat_check_mismatch`, `not_hot` → fail,
  `_settle` mode `on` → `parked`), `POST /api/v1/muse-proposals/{id}/heat-refresh`.
- Chưa có (Phase 3): log `heat_mismatch` claimed-vs-actual theo muse, phân quota tự động theo
  `supply-stats`, báo cáo đối chiếu view/retention thật sau 30 ngày.
