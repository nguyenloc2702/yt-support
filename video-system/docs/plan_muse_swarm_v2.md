# Kế hoạch: luồng sản xuất cho ~100 muse độc lập (shot-level, 2 duyệt / 1 từ chối)

> Trạng thái: **DRAFT để grill** — chưa code. Ngày 2026-11-29.
> Đọc kèm `production_business_flow.md` (luồng đang chạy) để thấy rõ phần nào thay, phần nào giữ.

---

## 0. Tóm tắt 6 câu

1. Thêm **một tầng duyệt mới ở cấp shot: duyệt script** — trước khi shot được phép gen video.
2. Mỗi shot đi qua **2 cổng**: `script` (2 muse approve) → `video` (2 muse approve). **1 muse reject là reset**, bắt buộc kèm lý do + đề xuất.
3. Muse **bốc việc** (pull), không ai giao việc: claim nguyên tử + lease, chịu được 100 muse cùng lúc.
4. Muse phải có **danh tính riêng** — nếu không, "2 muse khác nhau" không kiểm được (đây là điều kiện tiên quyết, không phải chi tiết).
5. Shorts dùng **cùng state machine**, thêm vòng Telegram: muse đẩy ý tưởng → anh duyệt → hệ thống tự làm audio + tạo job + bật cờ sẵn sàng → làm xong gửi video → anh duyệt → **tự đăng YouTube, hẹn giờ cách nhau 30 phút**.
6. Toàn bộ chạy sau feature flag, bật theo từng job — không big-bang.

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

**Luật reject (theo yêu cầu):**
- 1 reject ⇒ **huỷ hiệu lực mọi approve cũ** của phiên bản đó (đánh `stale=1`) và **bỏ video cũ** (không tái sử dụng).
- **Phạm vi reset theo mã lỗi** (chốt tạm, xem mục 8): lỗi thuộc script ⇒ shot về `script_pending_review`; lỗi thuộc hình ảnh ⇒ về `script_approved` + `generating` lại. Mặc định an toàn: nếu muse không chọn được mã lỗi rõ ràng thì reset cả hai.
- Reject **bắt buộc**: `defect_code` (danh mục có sẵn `/board/defect-codes`) + `reason` (≥ 40 ký tự) + `suggestion` (≥ 40 ký tự). Thiếu → 422, không ghi nhận.
- Sau **3 lần reject** liên tiếp cùng shot ⇒ escalate Telegram cho owner (tránh 100 muse đốt tiền vào 1 shot hỏng).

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
                              ✅ ──────▶ đăng YouTube, publish_at = slot kế tiếp (cách 30 phút)
```

Phần **đã có** trong code: Telegram inline ✅/❌ cho proposal (`service_telegram_bot.py` xử lý `callback_query`), proposal 3 reviewer 2 pass, `shorts.publish_job`, YouTube `publish_at` (đã validate ISO-8601).
Phần **phải làm**: callback ❌ mở hộp thoại nhập lý do (`force_reply`), nối approve → tự audio → tự tạo short, `ready_for_work`, gửi video qua Telegram, hàng đợi slot 30 phút.

### Hàng đợi giờ đăng

```
slot = max(now + 5 phút, slot cuối + 30 phút)
```
- Bảng `publish_queue(id, target_type, target_id, scheduled_at, status, youtube_video_id)`.
- Chọn slot trong **1 transaction** để 2 video không giành cùng giờ.
- Múi giờ cố định `Asia/Ho_Chi_Minh`; `privacy=public`, `publish_at` ISO-8601 có offset.
- Nếu YouTube từ chối giờ (quá khứ / quá xa) ⇒ fallback `private` + báo Telegram.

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
| `publish_queue` (mới) | như mục 3 | hẹn giờ 30 phút |

Migration: thêm cột `NULL`-able + backfill `script_status='approved'` cho job đang chạy (không được chặn job cũ).

---

## 5. API mới (muse dùng)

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
| 5 | Telegram: video → duyệt → `publish_queue` 30 phút | 3 video ra lịch cách nhau đúng 30' |
| 6 | Escalate + owner inbox + dashboard | 3 lần reject tự báo |

---

## 7. Rủi ro phải nói trước

1. **Tiền.** 100 muse gen video = chi phí tuyến tính theo số shot × số lần reject. Cần trần: `max_attempts/shot`, ngân sách ngày, và cảnh báo khi reject rate > 20%.
2. **Nhiễu do đồng thuận.** 2/100 muse duyệt là ngưỡng rất thấp — 2 muse yếu có thể duyệt script rác. Đề xuất: cộng **trọng số uy tín** (muse bị owner bác nhiều thì phiếu nhẹ đi) — hoặc ít nhất ghi lại để sau này tính.
3. **SQLite 1 writer.** 100 muse ổn nếu write ngắn; nếu mở 100 muse *thật* cùng lúc với upload clip (file lớn) thì nghẽn I/O trước khi nghẽn DB.
4. **Job treo vì thiếu người chấm.** Nếu chỉ 3 muse online thì "2 approve" vẫn đạt, nhưng nếu 1 muse giữ lease chấm rồi offline → shot kẹt 20 phút. Cần owner force-approve.
5. **Reject reset cả script** (theo yêu cầu) rất tốn: một lỗi hình ảnh cũng làm mất duyệt script. Đây là điểm tôi muốn grill nhất (mục 8, câu 3).

---

## 8. Chốt tạm — tôi chọn thế này, anh chỉ cần nói "đổi" nếu sai

| # | Vấn đề | Chốt tạm | Vì sao |
|---|---|---|---|
| 1 | Ngưỡng duyệt | **2 phiếu, 2 muse khác nhau** | đúng câu "chỉ cần 2 muse approve"; bù rủi ro bằng trọng số uy tín ở pha 6 |
| 2 | Reject có reset script? | **Theo mã lỗi**: lỗi script (`TEXT_MISMATCH`, `AUDIO_MISMATCH`, `MISSING_BEAT`) reset cả script; lỗi hình ảnh (`STYLE`, `HAND`, `TEXT_LEAK`) chỉ reset video | giữ đúng ý "1 reject là gen lại" nhưng không bắt duyệt lại script vì một lỗi bóng đổ |
| 3 | Danh tính muse | **mỗi muse 1 mã 6 số, lưu bảng `muse_identities`** (bật/tắt/thu hồi, không sửa `.env`) | đã có sẵn `login_with_code` sinh token mang identity; 100 dòng trong `.env` là không quản nổi |
| 4 | Video dài sau khi ráp | **giống short**: Telegram → anh duyệt → vào `publish_queue` (30 phút) | một luật cho cả hai loại; video dài gửi link tải, không preview |
| 5 | Keyframe | **gộp vào bước gen**: muse tự lo ảnh/keyframe trong 1 lần claim, không còn cổng duyệt keyframe riêng | anh không nhắc tới keyframe; giữ cổng đó là thêm 1 vòng chờ vô ích |
| 6 | Muse tự chấm script mình viết | **không** (chặn như video) | cùng lý do với video: tự duyệt bài mình là vô nghĩa |
| 7 | Ai đẩy ý tưởng | **mọi muse**, nhưng rate limit 5 ý tưởng/ngày/muse, trùng URL thì gộp | anh nói "muse đẩy job liên tục" — cần trần để không ngập Telegram |
| 8 | Job đang chạy (ISS 353/385) | **không áp luật mới**, backfill `script_status='approved'` | đang 353/385, đổi luật giữa đường là mất tiến độ |
| 9 | Trần gen lại | **3 lần/shot**, lần thứ 4 bắt buộc owner xem | chặn 100 muse đốt tiền vào 1 shot hỏng |

## 9. Còn phải anh trả lời (không chặn code pha 0–2)

1. Audio TTS lỗi giữa luồng tự động: thử lại mấy lần, báo ai?
2. Giờ đăng 30 phút: tính từ lúc duyệt, hay nối tiếp slot cuối? Giới hạn bao nhiêu video/ngày?
3. Short đã đăng mà anh muốn sửa: xoá trên YouTube hay để đó đăng bản mới?
4. 100 muse là chạy trên máy của anh hay nhiều máy? (ảnh hưởng rate limit theo IP)
5. Có cần dashboard xem muse nào đang làm shot nào, ai reject nhiều nhất không?
6. Ngưỡng chất lượng: có giữ điểm ≥9.5 cho proposal không, hay hạ xuống cho nhanh?

