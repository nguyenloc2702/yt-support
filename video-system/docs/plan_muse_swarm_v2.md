# Kế hoạch: luồng sản xuất cho ~100 muse độc lập (shot-level, 2 duyệt / 1 từ chối)

> Trạng thái: **DRAFT để grill** — chưa code. Ngày 2026-11-29.
> Đọc kèm `production_business_flow.md` (luồng đang chạy) để thấy rõ phần nào thay, phần nào giữ.

---

## 0. Tóm tắt 6 câu

1. Thêm **một tầng duyệt mới ở cấp shot: duyệt script** — trước khi shot được phép gen video.
2. Mỗi shot đi qua **2 cổng**: `script` (2 muse approve) → `video` (2 muse approve). **1 muse reject là reset**, bắt buộc kèm lý do + đề xuất.
3. Muse **bốc việc** (pull), không ai giao việc: claim nguyên tử + lease, chịu được 100 muse cùng lúc.
4. Muse phải có **danh tính riêng** — nếu không, "2 muse khác nhau" không kiểm được (đây là điều kiện tiên quyết, không phải chi tiết).
5. Shorts dùng **cùng state machine**, thêm vòng Telegram: 3 muse scout đẩy ý tưởng (cách 20 phút) → anh duyệt → hệ thống tự làm audio + tạo job + bật cờ sẵn sàng → làm xong gửi video → anh duyệt → **upload YouTube ở chế độ private**, anh tự bật public sau.
6. Muse làm việc **trên web**, không phải bằng script gọi API; toàn bộ chạy sau feature flag, bật theo từng job — không big-bang.

---

## 1. State machine mỗi shot (đề xuất)

```
                    ┌──── reject lỗi script (1 muse, kèm lý do) ────────────────┐
                    │        (lỗi hình ảnh ⇒ về `script_approved`, gen lại)     │
  script_pending_review ──2 approve──▶ script_approved ──claim──▶ generating     │
        ▲                                    │                        │         │
        │                                    │                        ▼         │
        │                                    │              video_pending_review │
        │                                    │                    │      │      │
        │                                    │        2 approve   │      │ 1 reject
        │                                    │                    ▼      ▼      │
        └────────────────────────────────────┴────────── video_approved ────────┘
                                                     (reject video ⇒ reset CẢ script)
```

| Trạng thái | Nghĩa | Ai đổi được | Điều kiện |
|---|---|---|---|
| `script_pending_review` | script + audio window chờ duyệt | muse (review) | — |
| `script_approved` | đủ 2 approve, sẵn sàng gen | hệ thống | ≥2 muse khác nhau, chưa ai reject |
| `generating` | 1 muse đã claim, đang gen | muse (claim) | lease còn hạn |
| `video_pending_review` | đã có clip, chờ chấm | muse (upload) | clip qua QC thời lượng |
| `video_approved` | đủ 2 approve | hệ thống | ≥2 muse khác nhau |
| `rejected` | bị từ chối | muse | **bắt buộc** defect_code + lý do + đề xuất |

**Luật duyệt / reject (đã chốt với owner 2026-11-29):**
- **Đủ 2 phiếu approve là CHỐT.** Cổng đóng, phiếu đến sau không tính, reject đến sau không giật lại được. Muốn làm lại thì owner mở ticket rework.
- Reject chỉ có hiệu lực **khi shot còn trong cổng review** (chưa đủ 2 approve). 1 reject ⇒ huỷ hiệu lực mọi approve cũ của phiên bản đó (`stale=1`) và bỏ video cũ.
- **Phạm vi reset theo mã lỗi**: lỗi thuộc script (`TEXT_MISMATCH`, `AUDIO_MISMATCH`, `MISSING_BEAT`) ⇒ về `script_pending_review`; lỗi hình ảnh (`STYLE`, `HAND`, `TEXT_LEAK`) ⇒ chỉ gen lại video. Không chọn được mã rõ ràng ⇒ reset cả hai (an toàn).
- Reject **bắt buộc**: `defect_code` + `reason` (≥ 40 ký tự) + `suggestion` (≥ 40 ký tự). Thiếu → 422, không ghi nhận.
- Đếm số lần reject để hiện cho owner; **không chặn cứng** (chi phí owner tự lo), nhưng từ lần thứ 4 gửi Telegram nhắc.

---

## 2. Chống đua khi có 100 muse

Đây là phần dễ hỏng nhất, nên làm trước khi làm UI.

| Vấn đề | Cách xử lý |
|---|---|
| 2 muse cùng bốc 1 shot | `UPDATE shots SET claimed_by=?, claim_lease_until=? WHERE id=? AND (claimed_by IS NULL OR claim_lease_until < now)` — `rowcount=0` ⇒ 409 `shot_taken`, muse bốc shot khác |
| Muse bốc rồi biến mất | lease 20 phút + endpoint `POST /shots/{id}/heartbeat` để gia hạn; hết lease tự nhả |
| 2 muse cùng chấm 1 shot | claim riêng cho review (`review_claimed_by`, đã có sẵn cột) — 1 thời điểm 1 người chấm, tránh 100 muse chấm trùng |
| Đếm phiếu sai khi 2 request đồng thời | insert review + đếm + đổi trạng thái **trong 1 transaction** (code hiện tại đã làm đúng cho `shot_reviews`) |
| 1 muse tự duyệt bài mình | chặn `reviewer ∈ {uploaded_by, declared_generator}` (đã có) + mở rộng cho script (`script_author`) |
| Muse spam reject để phá job | rate limit theo identity + đếm tỉ lệ reject; >30% reject/50 việc ⇒ tạm khoá |
| 100 muse polling 10s = 10 req/s | SQLite WAL chịu được **nếu** mỗi write < 5ms; đo bằng load test trước khi mở cho 100. Ngưỡng chuyển Postgres: > 50 write/s |
| Trùng clip (retry mạng) | `sha256` clip đã có ⇒ trả 200 no-op, không tạo version mới |

**Danh tính (bắt buộc):** mỗi muse 1 mã 6 số riêng (`VIDEO_AGENT_CODES`) hoặc 1 API key riêng → token mang `identity=<tên muse>`. Hiện mã 6 số đã sinh token có identity (`auth.login_with_code`), nhưng đang lưu trong `.env` — 100 muse thì phải chuyển sang **bảng DB có bật/tắt/thu hồi**.

---

## 2b. Muse làm việc trên GIAO DIỆN, không phải qua API

Đây là thay đổi lớn so với kế hoạch đầu: 100 muse là **100 phiên web**, không phải 100 script gọi API.

**Đăng nhập:** mỗi muse vào `https://vidfac.gacdero.vn`, chuyển tab **"Mã agent"**, nhập **mã 6 số riêng** → cookie session mang `identity=<tên muse>`, scope `ingest`. Không dùng chung PIN của owner (PIN = `admin`).

**Đã có sẵn, không phải làm:** màn đăng nhập đã có 2 tab owner/agent (`frontend/js/core.js:345`), endpoint `POST /auth/login` nhận `{code}` và set cookie (`main.py:196`). Nghĩa là muse đăng nhập web được **ngay hôm nay** — chỉ còn thiếu màn hình làm việc và bảng mã trong DB.

**Ba màn hình, đúng ba trạng thái việc:**

| Màn | Muse thấy gì | Nút |
|---|---|---|
| **Duyệt script** | audio player phát đúng cửa sổ `start–end` của shot, text narration, visual prompt, on-screen text | ✅ Duyệt · ❌ Từ chối (mở form: mã lỗi + lý do + đề xuất) |
| **Gen video** | script đã duyệt + prompt + ảnh/keyframe tham chiếu, ô upload clip | Nhận việc · Gia hạn · Gửi clip |
| **Duyệt video** | player clip, so với script, đối chiếu thời lượng | ✅ Duyệt · ❌ Từ chối (form bắt buộc) |

**Bốn luật UI để 100 người không giẫm chân nhau:**
1. **Bấm "Nhận việc" mới giữ shot** (claim 20 phút, có đồng hồ đếm ngược + nút gia hạn). Mở xem không giữ.
2. **Không hiện shot người khác đang giữ** — hàng đợi chỉ trả shot tự do; shot đang giữ hiện mờ "đang có người làm".
3. **Form từ chối không cho gửi** nếu thiếu mã lỗi / lý do < 40 ký tự / đề xuất < 40 ký tự.
4. **Không tự chấm bài mình**: nút duyệt bị ẩn nếu muse là người viết script hoặc người upload clip.

**Kỹ thuật:** hàng đợi cập nhật bằng polling 5 giây (`GET /work/next`) — 100 muse = 20 req/s đọc, không ghi, SQLite chịu được. Không dùng WebSocket ở pha đầu để tránh phức tạp.

---

## 2c. TTS ra audio — tự động, KHÔNG cần LLM giám sát

Trả lời câu hỏi trực tiếp: **audio thì máy làm được một mình**, phần "nghĩ ra chữ" mới cần nguồn.

| Việc | Ai làm | Có cần AI/LLM không |
|---|---|---|
| Chữ → audio + mốc thời gian từng từ | `pipeline_short/tts_vi.py` dùng **edge-tts** (Microsoft, miễn phí), trả cả `WordBoundary` để làm karaoke | **Không** — thuần gọi dịch vụ, retry 3 lần/cue, có fallback WAV khi offline |
| Cắt timeline scene theo audio | `_validate_audio_shots` + `_ensure_voice_timeline` | Không |
| Ráp video + BGM + limiter | `produce` / `assemble_job` (ffmpeg), timeout 900s | Không |
| **Viết script từ ý tưởng** | muse viết, hoặc engine `story-architect-v2.1` qua `llm_gateway` (đã cấu hình, key có sẵn) | **Có** — nếu muốn 0 người can thiệp |

Nghĩa là chuỗi "anh duyệt ý tưởng → có audio → có job short" chạy **tự động hoàn toàn** nếu script đã có sẵn trong ý tưởng (muse scout viết luôn), hoặc **bán tự động** nếu để LLM viết script rồi 2 muse duyệt.

Đề xuất: để **muse scout viết script trong lúc đẩy ý tưởng** (nó đằng nào cũng phải mô tả ý tưởng), rồi cổng duyệt script của 2 muse khác chính là lớp giám sát — không cần thêm AI supervisor nào.

---

## 3. Shorts — cùng state machine + vòng Telegram

```
muse scout đẩy ý tưởng (liên tục)
   │  POST /muse-proposals
   ▼
3 reviewer chấm (2 pass, ≥9.5)  ──▶  Telegram ✅/❌ cho owner
                                        │
                     ❌ (nhập lý do) ────┤
                     ✅ ────────────────┴──▶ hệ thống tự: script → TTS audio → tạo short
                                                    → validate timeline → bật `ready_for_work`
                                                    ▼
                                        muse làm full luồng shot-level (mục 1)
                                                    ▼
                                        ráp xong → Telegram gửi video cho owner
                                                    │
                              ❌ lý do ──▶ comment vào short + quay lại bước hỏng
                              ✅ ──────▶ upload YouTube ở chế độ **private** (owner tự bật public sau)
```

**Chỉ 3 muse scout đẩy ý tưởng, cách nhau 20 phút** (A :00, B :20, C :40 → 3 ý tưởng/giờ). Không mở cho cả 100 muse, nếu không Telegram của anh sẽ ngập.

Phần **đã có** trong code: Telegram inline ✅/❌ cho proposal (`service_telegram_bot.py` xử lý `callback_query`), proposal 3 reviewer 2 pass, `shorts.publish_job`, YouTube upload + đổi `privacyStatus`.
Phần **phải làm**: callback ❌ mở hộp thoại nhập lý do (`force_reply`), nối approve → tự audio → tự tạo short, `ready_for_work`, gửi video qua Telegram, upload **private** sau khi duyệt.

### Đăng bài

- Duyệt xong ⇒ upload YouTube `privacyStatus=private`, **không** hẹn giờ, **không** public.
- Owner vào YouTube Studio (hoặc UI hệ thống) tự đổi public / hẹn giờ khi cần.
- Bỏ hẳn `publish_queue` khỏi phạm vi đợt này — không cần tranh slot 30 phút nữa.

---

## 4. Thay đổi dữ liệu

| Bảng | Thêm | Vì sao |
|---|---|---|
| `shots` | `script_status`, `script_version`, `script_author`, `script_claimed_by`, `script_claim_lease_until` | tầng duyệt script + chống đua |
| `shot_script_reviews` (mới) | `id, shot_id, script_version, reviewer, verdict, defect_codes_json, reason, suggestion, stale, created_at` | phiếu duyệt script, tách khỏi phiếu video |
| `shot_reviews` | `suggestion` (nếu chưa có trong `regen_brief_json`) | bắt buộc đề xuất khi reject |
| `short_scenes` | `script_status`, `script_version` | cùng luật |
| `short_script_reviews`, `short_clip_reviews` (mới) | như trên | shorts |
| `shorts` | `ready_for_work_at` | cờ "sẵn sàng cho muse vào làm" |
| `muse_identities` (mới) | `id, name, code_hash, scope, active, created_at` | 100 muse, thu hồi từng con |

Migration: thêm cột `NULL`-able + backfill `script_status='approved'` cho job đang chạy (không được chặn job cũ).

---

## 5. Màn hình + API mới

**Màn hình (đường chính của muse):**

| Route | Vai | Nội dung |
|---|---|---|
| `/muse` | muse | 3 tab: Duyệt script · Gen video · Duyệt video; mỗi tab là danh sách thẻ shot tự do |
| `/muse/shot/<id>` | muse | audio player (phát đúng cửa sổ shot), script, prompt, form duyệt/từ chối |
| `/owner/inbox` | owner | việc cần anh: video chờ duyệt, shot bị reject nhiều, lỗi audio |

**API (UI gọi, cũng mở cho script tự động):**

| Endpoint | Việc |
|---|---|
| `GET /api/v1/work/next?stage=script_review\|gen\|video_review` | hàng đợi chung, trả shot + script + audio window, **không** trả shot người khác đang giữ |
| `POST /api/v1/shots/{id}/script-claim` | giữ shot để chấm script (lease) |
| `POST /api/v1/shots/{id}/script-reviews` | approve/reject script (reject bắt buộc lý do + đề xuất) |
| `POST /api/v1/shots/{id}/gen-claim` | giữ shot để gen video |
| `POST /api/v1/shots/{id}/heartbeat` | gia hạn lease |
| `POST /api/v1/shots/{id}/reviews` | đã có, thêm ràng buộc reject |
| `GET /api/v1/owner/inbox` | việc cần owner: shot reject ≥3 lần, video chờ đăng, lỗi audio |

---

## 6. Triển khai theo giai đoạn (mỗi giai đoạn bật được rồi tắt)

| Pha | Nội dung | Xong khi |
|---|---|---|
| 0 | `muse_identities` + token identity + `GET /work/next` | 5 muse giả lập bốc việc không trùng |
| 1 | Tầng script (long-form), flag theo item | 1 job chạy 2 cổng, reject reset đúng |
| 2 | Claim + lease + heartbeat + rate limit | load test 100 muse/10 phút, 0 shot trùng, 0 phiếu lệch |
| 3 | Shorts cùng luật | 1 short chạy full 2 cổng |
| 4 | Telegram: ý tưởng → tự audio → tự tạo job → `ready_for_work` | 1 vòng tự động không tay người |
| 5 | Telegram: video → duyệt → upload **private** | 1 video lên YouTube ở chế độ private, owner tự bật public |
| 6 | UI `/muse` + `/owner/inbox` + đếm reject | 5 muse thật làm việc trên web, không cần API |

---

## 7. Rủi ro phải nói trước

1. **Tiền.** 100 muse gen video = chi phí tuyến tính theo số shot × số lần reject. Cần trần: `max_attempts/shot`, ngân sách ngày, và cảnh báo khi reject rate > 20%.
2. **Nhiễu do đồng thuận.** 2/100 muse duyệt là ngưỡng rất thấp — 2 muse yếu có thể duyệt script rác. Đề xuất: cộng **trọng số uy tín** (muse bị owner bác nhiều thì phiếu nhẹ đi) — hoặc ít nhất ghi lại để sau này tính.
3. **SQLite 1 writer.** 100 muse ổn nếu write ngắn; nếu mở 100 muse *thật* cùng lúc với upload clip (file lớn) thì nghẽn I/O trước khi nghẽn DB.
4. **Job treo vì thiếu người chấm.** Nếu chỉ 3 muse online thì "2 approve" vẫn đạt, nhưng nếu 1 muse giữ lease chấm rồi offline → shot kẹt 20 phút. Cần owner force-approve.
5. **100 phiên web.** Mỗi muse là 1 tab trình duyệt thật; nếu 100 muse mở cùng lúc và cùng polling 5 giây thì đó là 20 req/s đọc + upload clip chen vào. Phải đo trước khi mời muse thứ 20.
6. **Pass là chốt** nghĩa là shot đã pass thì không ai giật lại được — nếu 2 muse duyệt ẩu, lỗi chỉ lộ ra ở bước ráp. Bù bằng: chấm mù + trọng số uy tín + owner xem ở vòng cuối.

---

## 8. Chốt tạm — tôi chọn thế này, anh chỉ cần nói "đổi" nếu sai

| # | Vấn đề | Chốt tạm | Vì sao |
|---|---|---|---|
| 1 | Ngưỡng duyệt | **2 phiếu, 2 muse khác nhau; đủ 2 là CHỐT** (phiếu/reject đến sau không tính) | anh chốt 2026-11-29 |
| 2 | Reject có reset script? | **Theo mã lỗi**: lỗi script reset cả script; lỗi hình ảnh chỉ reset video | anh chốt 2026-11-29 |
| 3 | Danh tính + nơi làm việc | **mỗi muse 1 mã 6 số, lưu `muse_identities`; làm việc trên web** (API chỉ là phụ) | anh chốt 2026-11-29 |
| 4 | Đăng bài | **chỉ upload private**; owner tự bật public / hẹn giờ sau | anh chốt 2026-11-29 — bỏ hẳn `publish_queue` |
| 5 | Keyframe | **gộp vào bước gen**: muse tự lo ảnh/keyframe trong 1 lần claim, không còn cổng duyệt keyframe riêng | anh không nhắc tới keyframe; giữ cổng đó là thêm 1 vòng chờ vô ích |
| 6 | Muse tự chấm script mình viết | **không** (chặn như video) | cùng lý do với video: tự duyệt bài mình là vô nghĩa |
| 7 | Ai đẩy ý tưởng | **đúng 3 muse scout**, cách nhau 20 phút (A :00 · B :20 · C :40 → 3 ý tưởng/giờ) | anh chốt 2026-11-29 |
| 8 | Job đang chạy (ISS 353/385) | **không áp luật mới**, backfill `script_status='approved'` | đang 353/385, đổi luật giữa đường là mất tiến độ |
| 9 | Trần gen lại | **không chặn cứng**; đếm số lần, từ lần thứ 4 gửi Telegram nhắc | anh nói chi phí để anh lo |

## 9. Còn phải anh trả lời (không chặn code pha 0–2)

1. Audio TTS lỗi giữa luồng tự động (edge-tts chết mạng): thử lại 3 lần rồi báo Telegram — đúng ý chưa?
2. Short đã đăng private mà anh muốn sửa: xoá trên YouTube hay để đó đẩy bản mới?
3. 100 muse chạy trên 1 máy hay nhiều máy? (ảnh hưởng rate limit và tải upload)
4. Có cần dashboard xem muse nào đang giữ shot nào, ai reject nhiều nhất không?
5. Ngưỡng proposal: giữ 3 reviewer / 2 pass / ≥9.5, hay hạ xuống cho nhanh vì chỉ còn 3 muse scout?
6. Video dài có đi Telegram như short không, hay owner tự vào `/owner/inbox` xem rồi upload?

