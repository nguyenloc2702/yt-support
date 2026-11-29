# Kế hoạch: luồng sản xuất cho ~100 muse độc lập (shot-level, 2 duyệt / 1 từ chối)

> Trạng thái: **DRAFT để grill** — chưa code. Ngày 2026-11-29.
> Đọc kèm `production_business_flow.md` (luồng đang chạy) để thấy rõ phần nào thay, phần nào giữ.

---

## 0. Tóm tắt 7 câu

1. Thêm **một tầng duyệt mới ở cấp shot: duyệt script** — trước khi shot được phép gen video.
2. Mỗi shot đi qua **2 cổng**: `script` (2 muse approve) → `video` (2 muse approve). **1 muse reject là reset**, bắt buộc kèm lý do + đề xuất.
3. Muse **bốc việc** (pull), không ai giao việc: claim nguyên tử + lease, chịu được 100 muse cùng lúc.
4. Muse phải có **danh tính riêng** — nếu không, "2 muse khác nhau" không kiểm được (đây là điều kiện tiên quyết, không phải chi tiết).
5. Shorts dùng **cùng state machine**, thêm vòng Telegram: 3 muse scout đẩy ý tưởng (cách 20 phút) → anh duyệt → hệ thống tự làm audio + tạo job + bật cờ sẵn sàng → làm xong gửi video → anh duyệt → **upload YouTube ở chế độ private**, anh tự bật public sau.
6. Muse làm việc **trên web**, không phải bằng script gọi API; toàn bộ chạy sau feature flag, bật theo từng job — không big-bang.
7. Owner **gõ tin trong Telegram → thành việc P0** (`owner_directives`) hiện đầu hàng đợi của mọi muse, 4 loại `idea / fix / note / ask` (mục 3b).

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
1. **Bấm "Nhận việc" mới giữ shot** (claim 20 phút, có đồng hồ đếm ngược + nút gia hạn). Mở xem không giữ. **Claim phải đổi trạng thái shot** (`script_reviewing` / `generating` / `video_reviewing`) — trạng thái là nguồn sự thật để 100 muse nhìn thấy "đang có người làm", không chỉ dựa vào lease.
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

**Chốt với owner (2026-11-29): script do MUSE viết, không để LLM viết hộ.** Sau khi ý tưởng được duyệt, một muse nhận việc "viết script", đọc lại ý tưởng + audio (nếu có) rồi mới lên kịch bản; 2 muse khác duyệt script đó. LLM `story-architect-v2.1` chỉ là công cụ phụ muse có thể gọi, không phải người quyết.

Nghĩa là chuỗi tự động là: **duyệt ý tưởng → muse viết script → 2 muse duyệt script → máy tự TTS audio → tạo job shot**. Ba chỗ máy làm một mình (audio, timeline, tạo job), hai chỗ cần muse (viết script, duyệt script), một chỗ cần owner (duyệt ý tưởng).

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

**Chuỗi ý tưởng (chốt 2026-11-29):** 3 muse scout đẩy ý tưởng, cách nhau 20 phút (A :00 · B :20 · C :40 → 3 ý tưởng/giờ) → **2 muse khác duyệt** (giữ nguyên cơ chế proposal hiện tại) → Telegram cho owner duyệt lần cuối → máy tự chạy tiếp. Không mở cho cả 100 muse, nếu không Telegram của anh sẽ ngập.

Phần **đã có** trong code: Telegram inline ✅/❌ cho proposal (`service_telegram_bot.py` xử lý `callback_query`), proposal 3 reviewer 2 pass, `shorts.publish_job`, YouTube upload + đổi `privacyStatus`.
Phần **phải làm**: callback ❌ mở hộp thoại nhập lý do (`force_reply`), nối approve → tự audio → tự tạo short, `ready_for_work`, gửi video qua Telegram, upload **private** sau khi duyệt.

### Đăng bài

- Duyệt xong ⇒ upload YouTube `privacyStatus=private`, **không** hẹn giờ, **không** public.
- Owner vào YouTube Studio (hoặc UI hệ thống) tự đổi public / hẹn giờ khi cần.
- **Muốn sửa video đã đăng: xoá trên YouTube rồi đẩy bản mới** (không sửa tại chỗ, không để 2 bản song song).
- Bỏ hẳn `publish_queue` khỏi phạm vi đợt này — không cần tranh slot 30 phút nữa.

---

## 3b. Owner ra lệnh từ Telegram → việc P0 cho mọi muse

Yêu cầu: anh gõ một câu trong Telegram, câu đó **vào hệ thống thành việc ưu tiên cao nhất**, muse nào online cũng đọc được và làm.

**Hiện trạng (đã kiểm tra code):** bot chỉ nhận tin bắt đầu bằng `/`. Tin thường bị bỏ ngay ở `service_telegram_bot.py:33-34`:

```python
if not text.startswith("/"):
    return None          # ← tin nhắn thường của owner đang bị vứt
```

Nghĩa là chỗ cắm đã có sẵn, chỉ thiếu nhánh xử lý + bảng lưu. Không phải làm lại bot.

### Ba cách nhận tin — chọn 1

| Cách | Anh làm gì | Ưu | Nhược |
|---|---|---|---|
| **A. Lệnh rõ ràng** `/yeucau <nội dung>` | gõ thêm 8 ký tự | không bao giờ tạo rác; parse chắc; dễ test | phải nhớ lệnh; forward link/tin dài phải copy tay |
| **B. Mọi tin thường = yêu cầu** | gõ thẳng, không nhớ gì | nhanh nhất, giống nhắn cho trợ lý | mọi câu ("ok", "ừ để mai", "sốt ruột quá") đều thành việc P0 → hàng đợi 100 muse bị rác |
| **C. Nút "📌 Yêu cầu" trên tin của bot** | bấm nút → bot hỏi → gõ | có ngữ cảnh, rõ ràng | thêm 1 tap; không dùng được khi anh *chủ động* muốn ra lệnh trước |

### Đề xuất: **B + xác nhận 1 tap** (giữ A làm đường tắt)

Mọi tin text / forward / caption ảnh từ chat owner → bot dựng **bản nháp** và trả về 2 nút:

```
📌 Đưa lên hệ thống   🗑 Bỏ

Nháp việc P0:
"sửa shot 12 của ISS, tay bị 6 ngón"
→ loại: fix · đích: shot 12 · item ISS
```

Bấm 📌 → tạo directive, bot trả mã `dir_7f3a91c2` + link. Không bấm → **30 phút tự huỷ**, không tạo gì.

Vì sao cần 1 tap: hàng đợi P0 là thứ **100 muse đọc trước tiên**, rác ở đây đắt hơn 1 tap rất nhiều. Nhưng vẫn để cửa tắt: `DIRECTIVE_CONFIRM=0` trong `.env` ⇒ mọi tin thành directive ngay (dùng khi anh đã quen). Lệnh `/yeucau ...` luôn bỏ qua bước xác nhận.

### Directive gồm gì

```sql
CREATE TABLE IF NOT EXISTS owner_directives (
  id TEXT PRIMARY KEY,               -- dir_<8hex>
  tg_update_id INTEGER UNIQUE,       -- chống trùng khi Telegram retry
  tg_message_id INTEGER,
  raw_text TEXT NOT NULL,            -- nguyên văn, không cắt
  text_norm TEXT NOT NULL,           -- lower + bỏ dấu + gộp space → dedupe
  kind TEXT NOT NULL,                -- idea | fix | note | ask
  priority INTEGER NOT NULL DEFAULT 0,   -- 0 = P0, đứng trên proposal priority 1
  target_type TEXT, target_id TEXT,  -- fix: shot | short | item
  status TEXT NOT NULL DEFAULT 'open',   -- open | claimed | done | cancelled
  claimed_by TEXT, claim_lease_until REAL,
  result_note TEXT,                  -- muse báo cáo khi xong
  attach_json TEXT,                  -- file/ảnh đã tải về (xem "Giới hạn")
  created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_directives_queue
  ON owner_directives(status, priority, created_at);

CREATE TABLE IF NOT EXISTS directive_acks (   -- cho kind='note'
  directive_id TEXT NOT NULL, identity TEXT NOT NULL,
  created_at REAL NOT NULL, PRIMARY KEY (directive_id, identity)
);
```

### Phân loại — bằng luật, không cần LLM

| Dấu hiệu trong tin | `kind` | Vì sao |
|---|---|---|
| có `shot #12` / `shot_ab12` / `short_xxx` / `itm_xxx` | `fix` | trỏ đúng một chỗ hỏng |
| bắt đầu bằng "sửa / làm lại / đổi / thiếu / lỗi / sai / xoá" | `fix` | mệnh lệnh sửa |
| chỉ có 1 URL, không có động từ mệnh lệnh | `idea` | gửi link để muse khai thác |
| có "ghi nhớ / từ giờ / luật mới / đừng" | `note` | đổi cách làm, không phải sửa 1 shot |
| có "?" ở cuối | `ask` | hỏi, cần trả lời chứ không cần làm |
| còn lại | `idea` | mặc định an toàn nhất |

Sai thì sửa được: `/kind dir_7f3a91c2 fix` hoặc bấm nút đổi loại trên tin xác nhận.

### Bốn loại việc, bốn đích đến

| `kind` | Muse thấy ở đâu | Phải làm gì | Xong khi |
|---|---|---|---|
| `idea` | banner P0 đầu `/muse`, và `GET /work/next` trả **đầu tiên** | 1 muse nhận → viết proposal (script) từ ý tưởng; **bỏ qua 3 reviewer** vì owner đã duyệt rồi | proposal ở `needs_script` |
| `fix` | banner P0 + badge đỏ trên đúng shot/short | mở shot, đọc lỗi, sửa; lỗi script ⇒ reset `script_pending_review`, lỗi hình ⇒ chỉ gen lại | shot về `video_pending_review` |
| `note` | banner P0 "phải đọc" | đọc + bấm **Đã đọc** (ghi theo identity) | đủ muse đang online ack, hoặc owner đóng |
| `ask` | banner P0 | trả lời vào `result_note` | owner đọc câu trả lời trên Telegram |

### Vì sao bảng riêng, không nhồi vào `muse_proposals`

`muse_proposals` có quorum **3 reviewer / 2 pass / ≥9.5 / hết hạn 12h** — đúng cho ý tưởng do muse đề xuất (cần lọc), **sai** cho mệnh lệnh của owner: bắt owner tự duyệt lại việc mình vừa ra lệnh là vô nghĩa, và `fix`/`note`/`ask` không phải proposal.

Nhưng khi `kind='idea'` thì directive **sinh ra** 1 proposal với `priority=1` (mức cao nhất đang có), `status='needs_script'` — để dùng lại toàn bộ pipeline cũ (script → TTS → job → shot). Không viết pipeline thứ hai.

Hai cờ để đổi luật mà không sửa code: `DIRECTIVE_CONFIRM=0` (mọi tin thành việc ngay) và `DIRECTIVE_SKIP_QUORUM=0` (bắt ý tưởng của owner qua lại 3 reviewer như ý tưởng của muse).

### Chống 4 kiểu hỏng

| Hỏng | Cách chặn |
|---|---|
| Telegram retry ⇒ 1 tin thành 3 việc | `tg_update_id UNIQUE` + `INSERT OR IGNORE`; trùng thì trả lại directive cũ |
| Anh gõ 5 tin liền cho 1 ý | dedupe `text_norm` trong **10 phút**: gộp vào directive cũ, tăng `+1 tin`, không tạo việc mới |
| Directive P0 nằm mãi không ai làm | >2h chưa claim ⇒ nhắc Telegram 1 lần; >24h ⇒ nhắc lại kèm **danh sách muse đang online** |
| Muse nhận rồi biến mất | lease **20 phút** như shot; hết lease tự về `open` (không khoá việc của cả hệ vì 1 người) |

### Bot nói lại với anh

| Lệnh | Việc |
|---|---|
| `/yeucau <nội dung>` | tạo directive, bỏ qua bước xác nhận |
| `/viec` | 10 directive gần nhất + trạng thái + ai đang giữ |
| `/xong <dir_id> <kết quả>` | đóng việc, ghi `result_note` |
| `/huy <dir_id>` | huỷ |
| `/kind <dir_id> <idea\|fix\|note\|ask>` | đổi loại |

Bot **tự** gửi tin khi trạng thái đổi: *đã có muse nhận* (kèm tên muse), *đã xong* (kèm kết quả), *quá hạn*. Không cần anh vào web kiểm.

### Giới hạn phải nói trước

1. **Telegram không phải kho lưu.** Ảnh/file/voice gửi kèm phải tải về ngay bằng `getFile` → `data/directives/<dir_id>/`, nếu không link sẽ hỏng. Tin quá 48h không sửa được (đã gặp ở `_edit_or_fallback`).
2. **Voice/ảnh: không tự đọc.** Đợt này lưu file + ghi chú "cần người xem"; **không** thêm STT (thêm 1 dịch vụ, thêm tiền, thêm chỗ hỏng).
3. **P0 không có nghĩa là tức thì.** Nếu không muse nào online thì việc vẫn nằm đó — P0 chỉ đảm bảo **thứ tự**, không đảm bảo **có người**. Trần thực tế là số muse đang mở web.
4. **Directive không thay được quyết định nội dung.** `idea` vẫn phải qua 2 muse duyệt script; anh ra lệnh không miễn cho script khỏi bị chấm.

---

## 3c. Bốn việc rẻ, chặn tiền ngay — làm trước pha 1

Xếp theo "rẻ nhất mà chặn được thiệt hại lớn nhất". Cả 4 không phụ thuộc pha 0, không cần chờ UI.

| # | Việc | Thiệt hại nếu không làm | Code phải sửa |
|---|---|---|---|
| 1 | **Giữ chỗ khi upload clip** | 2 muse cùng gen 1 shot ⇒ **trả tiền 2 lần**, clip thứ hai đè clip thứ nhất | 1 hàm CAS + 1 guard trong `preflight_upload` |
| 2 | `allow_shortfall` / `allow_missing_thumbnail` → chỉ `manager` | scope `ingest` gọi được ⇒ muse tự ráp khi thiếu thời lượng, ra video câm/hụt mà không ai duyệt | 2 dòng ở route |
| 3 | **`/dung` — đóng băng nhận việc** ✅ đã chạy | 100 muse, phát hiện gen sai hàng loạt mà phải đi tắt từng job | bảng `system_flags` + 1 guard + 2 lệnh bot |
| 4 | **Đếm chi phí theo muse** | không biết ai đốt tiền, không làm được trọng số uy tín (§7.2) | 1 endpoint đọc, không ghi |

### 3c.1 Giữ chỗ khi upload — không phải khi "gen"

Sửa một hiểu nhầm quan trọng: **`POST /items/{id}/shots/{shot_id}/generate` không phải luồng thật trên prod.** Nó đòi `keyframe_approved`, mà cả **7725 shot đang ở `pending`** — tức là không muse nào đi qua đó. Luồng thật là: muse gen ngoài hệ thống → **upload clip** qua `POST /todos/{item}/videos`. Tiền được tiêu ở bước **gen ngoài**, nhưng chỗ chặn trùng chỉ có một: **lúc upload**.

```
next_shot (không mode) ──▶ CAS claim: claimed_by + claim_lease_until (20 phút)
                                    │
                                    ▼
                     muse gen ngoài (tiền đã tiêu)
                                    │
                                    ▼
              preflight_upload: nếu claimed_by khác người gọi và lease còn sống
                                 ⇒ 409 shot_taken (chặn TRƯỚC khi đọc vài chục MB)
```

- Cột `claimed_by` / `claim_lease_until` **đã có sẵn** trong bảng `shots` (dùng cho review từ trước) → không cần migration.
- `agent_inbox` đã đọc `claimed_by` để tách `red_unclaimed` — nghĩa là ý định có từ trước, chỉ thiếu người ghi.
- **Tương thích ngược:** ai không claim thì không giữ gì ⇒ guard không chặn. Job ISS đang chạy (370/385) không bị ảnh hưởng.
- Lease mặc định **20 phút** (`VIDEO_GEN_CLAIM_LEASE_SEC`), gia hạn bằng cách claim lại; hết lease tự nhả.
- Upload xong ⇒ nhả claim ngay (shot đã có clip, tự rời khỏi hàng chờ).

### 3c.2 `allow_shortfall` không được để `ingest`

`POST /todos/{id}/confirm-assemble` đang `auth.require(request, "ingest")` và nhận `allow_shortfall` từ body. Nghĩa là **muse tự bỏ qua cảnh báo thiếu thời lượng** và ráp ra bản ngắn hơn audio — không ai duyệt. Cùng lỗ với `allow_missing_thumbnail` (bỏ qua yêu cầu thumbnail).

Sửa: vẫn cho `ingest` ráp bình thường, nhưng **2 cờ "bỏ qua kiểm tra" chỉ `manager`/`admin`** dùng được. Không đổi hành vi của ai không dùng cờ.

### 3c.3 `/dung` — công tắc đóng băng

Bảng `system_flags(key TEXT PRIMARY KEY, value TEXT, updated_by TEXT, updated_at REAL)`.

| Lệnh Telegram | Việc |
|---|---|
| `/dung [lý do]` | đặt `freeze=1` + lý do; bot xác nhận kèm số shot đang bị giữ |
| `/chay` | `freeze=0` |
| `/trangthai` | freeze? bao nhiêu muse online, bao nhiêu shot chờ |

Chặn ở **2 chỗ**, không chặn ở tầng auth (để owner vẫn xem/sửa được):
- `next_shot` trả `{"shot": null, "reason": "system_frozen", "frozen_reason": ...}` thay vì giao việc.
- `preflight_upload` trả `409 system_frozen` — chặn trước khi đọc media.

Mặc định **không** freeze. Freeze không xoá gì, chỉ ngừng giao việc mới.

### 3c.4 Đếm chi phí theo muse

`GET /api/v1/muse/scoreboard?days=7` (đọc, `manager`) trả theo từng identity: số clip upload, số shot bị chấm đỏ, số lần gen lại, tỉ lệ reject, số phiếu chấm, số phiếu bị owner bác.

Nguồn dữ liệu **đã có**, không thêm bảng: `shots.uploaded_by` + `shots.declared_generator` + `shot_reviews.reviewer/verdict` + `shots.attempts`.

Dùng để: (a) biết ai đốt tiền, (b) làm trọng số uy tín ở §7.2 khi đã đủ dữ liệu.

---

## 3d. Phát hiện khi soi prod (2026-11-29 12:20) — cần lưu ý

| Phát hiện | Số liệu | Nghĩa là |
|---|---|---|
| **3 short treo** | `producing` **228h** và **257h**, `queued` 15h, `scripted` 195h | không có watchdog cho `producing` — treo 10 ngày không ai biết. Cần TTL + quét định kỳ, nếu không 100 short/tháng sẽ thành bãi rác trạng thái |
| **`shots.status` là trang trí** | **7725/7725 = `pending`** | state machine `ShotStatus` trong `domain.py` không phản ánh thực tế; nguồn sự thật thật là `board_status` + `video_hash` + `uploaded_by`. Đừng thiết kế tiếp dựa trên `ShotStatus` |
| Job ISS | **370/385 có clip** (96%) | còn 15 shot; luật mới phải không chặn job này |
| Review claim chết | 1 claim `muse-gen-2`, lease hết **1412 phút** trước | lease hoạt động đúng (CAS tự nhả) — không cần can thiệp tay |
| GDrive | 13 `synced` vẫn `purged_bytes=0`; 2 `auth_expired`; 5 `error` | purge sau sync vẫn chưa chạy; janitor là lưới an toàn hiện tại |
| Webhooks | **0 row** | thông báo cho owner chỉ có Telegram; đừng thiết kế luồng nào phụ thuộc webhook |
| Đĩa | 30.1 GB, dùng 22.2 GB, **còn 7.8 GB (73.9%)** | ổn sau lần dọn 758 MB; cron janitor 03:30 + guard mỗi giờ đã bật |
| **Ráp bị kill giữa đường** | 2 lần ráp ISS fail ở shot 105 rồi shot 7, cùng exit 255, clip gốc ffprobe vẫn tốt | **deploy `systemctl restart` giết uvicorn khi ffmpeg đang chạy** — thời điểm lỗi trùng tới giây với thời điểm service stop. Đã sửa 4 thứ: (1) deploy chờ/abort nếu có `.assemble.lock` <90 phút; (2) một item chỉ 1 lượt ráp (lock, chặn 2 lượt song song ghi đè `_tmp_norm` của nhau — đây cũng là nguồn "Invalid data found" trên clip lành); (3) giữ `_tmp_norm` khi lỗi + bỏ qua shot đã chuẩn hoá xong ⇒ chạy lại rẻ; (4) trả `stderr` ffmpeg thật ra API thay vì 500 trắng |

**Đã xử lý (2026-11-29 16:29):** watchdog `service_short_watchdog.py` quét mỗi 30 phút, đóng short kẹt bằng `status='failed'` + `error_detail` (không xoá row/file). Đã đóng đúng 4 short treo, 0 bắt nhầm: `producing` 261.5h và 232.7h (TTL 120m), `scripted` 199.2h (TTL 1440m), `queued` 19.1h (TTL 180m).

Vì sao `queued` = **180 phút** chứ không phải 60: short xếp hàng chờ worker rảnh không bump `updated_at`, nên hàng đợi chậm 2 tiếng trông y hệt short chết — TTL 60 sẽ giết short khoẻ trong lúc render đang bận.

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
| `owner_directives` (mới) | `id, tg_update_id, tg_message_id, raw_text, text_norm, kind, priority, target_type, target_id, status, claimed_by, claim_lease_until, result_note, attach_json, created_at, updated_at` | lệnh của owner từ Telegram thành việc P0 (mục 3b) |
| `directive_acks` (mới) | `directive_id, identity, created_at` | `kind='note'` phải đọc, biết ai đã đọc |
| `system_flags` (mới) | `key, value, updated_by, updated_at` | công tắc `/dung` đóng băng nhận việc (mục 3c.3) |

Migration: thêm cột `NULL`-able + backfill `script_status='approved'` cho job đang chạy (không được chặn job cũ).

---

## 5. Màn hình + API mới

**Màn hình (đường chính của muse):**

| Route | Vai | Nội dung |
|---|---|---|
| `/muse` | muse | **banner P0** (directive của owner, luôn trên cùng) + 3 tab: Duyệt script · Gen video · Duyệt video; mỗi tab là danh sách thẻ shot tự do |
| `/muse/shot/<id>` | muse | audio player (phát đúng cửa sổ shot), script, prompt, form duyệt/từ chối |
| `/owner/inbox` | owner | việc cần anh: video chờ duyệt, shot bị reject nhiều, lỗi audio, **directive P0 quá hạn chưa ai nhận** |

**API (UI gọi, cũng mở cho script tự động):**

| Endpoint | Việc |
|---|---|
| `GET /api/v1/work/next?stage=script_review\|gen\|video_review` | hàng đợi chung, trả shot + script + audio window, **không** trả shot người khác đang giữ; **directive P0 luôn trả trước** |
| `POST /api/v1/shots/{id}/script-claim` | giữ shot để chấm script (lease) |
| `POST /api/v1/shots/{id}/script-reviews` | approve/reject script (reject bắt buộc lý do + đề xuất) |
| `POST /api/v1/shots/{id}/gen-claim` | giữ shot để gen video |
| `POST /api/v1/shots/{id}/heartbeat` | gia hạn lease |
| `POST /api/v1/shots/{id}/reviews` | đã có, thêm ràng buộc reject |
| `GET /api/v1/owner/inbox` | việc cần owner: shot reject ≥3 lần, video chờ đăng, lỗi audio |
| `POST /api/v1/todos/{item}/shots/{index}/gen-claim` · `DELETE` | **đã có (3c.1)**: giữ/nhả shot để gen, lease 20 phút, `409 shot_taken` |
| `GET /api/v1/system/flags` · `POST /system/freeze` · `POST /system/unfreeze` | **đã có (3c.3)**: trạng thái + bật/tắt đóng băng (manager) |
| `GET /api/v1/muse/scoreboard?days=7` | **đã có (3c.4)**: upload / gen lại / bị chấm đỏ / phiếu đã chấm theo identity |
| `GET /api/v1/directives?status=open` | hàng đợi P0 cho muse (kèm `kind`, `target`, người đang giữ) |
| `POST /api/v1/directives/{id}/claim` | nhận việc P0 (lease 20 phút, `rowcount=0` ⇒ 409) |
| `POST /api/v1/directives/{id}/ack` | `kind='note'`: đã đọc |
| `POST /api/v1/directives/{id}/done` | báo xong + `result_note` |

---

## 6. Triển khai theo giai đoạn (mỗi giai đoạn bật được rồi tắt)

| Pha | Nội dung | Xong khi |
|---|---|---|
| **0.5** | **4 việc rẻ (mục 3c)**: giữ chỗ khi upload · siết `allow_shortfall` · `/dung` · scoreboard | 2 muse cùng upload 1 shot ⇒ 1 người ăn 409; `/dung` chặn giao việc ngay |
| 0 | ~~`muse_identities` + token identity~~ — **đã xong 2026-11-29** (còn `GET /work/next`) | 5 muse giả lập bốc việc không trùng |
| 1 | ~~Tầng script (long-form), flag theo item~~ — **đã xong 2026-11-29** | 1 job chạy 2 cổng, reject reset đúng |
| 2 | Claim + lease + heartbeat + rate limit (nối tiếp pha 0.5) | load test 100 muse/10 phút, 0 shot trùng, 0 phiếu lệch |
| 3 | Shorts cùng luật + **watchdog `producing`/`queued`** (mục 3d) | 1 short chạy full 2 cổng; không short nào treo quá 2h |
| 4 | Telegram: ý tưởng → tự audio → tự tạo job → `ready_for_work` | 1 vòng tự động không tay người |
| 5 | Telegram: video → duyệt → upload **private** | 1 video lên YouTube ở chế độ private, owner tự bật public |
| 6 | UI `/muse` + `/owner/inbox` + đếm reject | 5 muse thật làm việc trên web, không cần API |
| 7 | Telegram → directive P0: nhận tin thường + xác nhận 1 tap + 4 kind + banner | anh gõ "sửa shot 12", 1 muse nhận và sửa, bot báo lại khi xong |

---

## 7. Rủi ro phải nói trước

1. **Tiền.** 100 muse gen video = chi phí tuyến tính theo số shot × số lần reject. Cần trần: `max_attempts/shot`, ngân sách ngày, và cảnh báo khi reject rate > 20%.
2. **Nhiễu do đồng thuận.** 2/100 muse duyệt là ngưỡng rất thấp — 2 muse yếu có thể duyệt script rác. Đề xuất: cộng **trọng số uy tín** (muse bị owner bác nhiều thì phiếu nhẹ đi) — hoặc ít nhất ghi lại để sau này tính.
3. **Đĩa, không phải DB.** Đo thật: SQLite ghi 1461 commit/s, 100 muse cần < 1 write/s. Nhưng đĩa chỉ còn **6.6 GB** — xem mục 7b. Đây là rủi ro số 1.
4. **Job treo vì thiếu người chấm.** Nếu chỉ 3 muse online thì "2 approve" vẫn đạt, nhưng nếu 1 muse giữ lease chấm rồi offline → shot kẹt 20 phút. Cần owner force-approve.
5. **100 phiên web.** Mỗi muse là 1 tab trình duyệt thật; nếu 100 muse mở cùng lúc và cùng polling 5 giây thì đó là 20 req/s đọc + upload clip chen vào. Phải đo trước khi mời muse thứ 20.
6. **Pass là chốt** nghĩa là shot đã pass thì không ai giật lại được — nếu 2 muse duyệt ẩu, lỗi chỉ lộ ra ở bước ráp. Bù bằng: chấm mù + trọng số uy tín + owner xem ở vòng cuối.
7. **P0 bị lạm dụng.** Nếu mọi việc đều P0 thì không còn gì là ưu tiên. Chặn: tối đa **5 directive `open`** cùng lúc — quá thì bot từ chối và bắt anh đóng bớt; mỗi directive chỉ 1 muse giữ, không broadcast cho cả 100.

---

## 7b. Năng lực máy chủ — số đo thật (2026-11-29 11:00)

| Thứ | Số đo | Nghĩa là |
|---|---|---|
| CPU / RAM | **4 core / 5.9 GB** (còn 3.9 GB trống) | ffmpeg lúc ráp video là thứ ăn CPU, không phải request |
| SQLite (WAL) | **1461 commit/s** một luồng (đo trên máy prod) | 100 muse ghi < 1 write/s ⇒ **không nghẽn DB** |
| 100 muse polling 5s | 20 req/s **đọc** | muỗi so với năng lực; đọc không chặn ghi trong WAL |
| **Đĩa** | 29 GB, **dùng 22 GB, còn 6.6 GB (77%)** | **đây mới là chỗ sập trước** |
| Docker | 12 image, 9.0 GB, **thu hồi được 0 B** | image đều đang chạy (entre-tb) — **không dọn được**, đừng tính vào |
| `data/objects` | **3.0 GB** (clip + keyframe) | đây là phần lớn lên theo từng shot |
| `data/exports` | 268 MB | bản ráp cuối |
| `data/*.sqlite3` | 54 MB (+ 53 MB bản backup trùng) | bỏ bản backup là xong |

**Kết luận trả lời câu "sợ server sập hả":** request của 100 muse **không** làm sập (20 req/s đọc, < 1 write/s, DB chịu 1461 write/s). Thứ làm sập là **đĩa**: còn 6.6 GB, trong khi **một** job 385 shot đã chiếm ~10 GB object. Nói cách khác: thêm một job nữa là đầy đĩa, chưa cần tới 100 muse.

### Google Drive — đo thật (2026-11-29 11:05)

| Thứ | Số đo | Dùng được cho |
|---|---|---|
| Remote | `gdrive:video_system_assets` (rclone, OAuth còn sống) | — |
| Dung lượng | **5 TiB, đã dùng 6.6 GiB** | archive dài hạn |
| Upload VPS → Drive | **3.5 MB/s** (~12.6 GB/giờ) | **archive được** |
| Download Drive → VPS | **0.36 MB/s** | **restore rất chậm** — 10 GB mất ~7,7 giờ |

⇒ **Chỉ dùng GDrive làm kho lạnh một chiều.** Không đặt clip "nóng" lên đó, không tính chuyện ráp lại video cũ từ Drive (sẽ chờ cả buổi). Ráp lại thì phải giữ clip local hoặc chấp nhận tải đêm.

### Chỗ đang phình thật (đo trên prod)

| Nhóm | Dung lượng | Xử lý được |
|---|---|---|
| 28 short `ready` — `article_images/` (ảnh bài báo cào về để viết prompt) | **611 MB** | xoá sau khi render xong — **vô dụng sau đó** |
| 13 thư mục short mồ côi (không còn row trong DB) | **105 MB** | xoá thẳng |
| 9 item long-form (`itm_*`) | ~1.2 GB | giữ clip của job đang chạy, xoá `videos/` của job đã export |
| `exports/` các short | 520 MB | giữ 1 MP4/short, xoá bản cũ |

### "Giữ 30 ngày" nghĩa là gì — KHÔNG phải xoá job

Job (row trong DB, kịch bản, lịch sử duyệt, audio, phụ đề) **giữ vĩnh viễn**. Chỉ **file nặng** bị dọn, và chỉ sau khi đã có bản trên Drive.

| Loại | Giữ local | Sau đó |
|---|---|---|
| Row DB: job, script, phiếu duyệt, comment | **vĩnh viễn** | — |
| `script`, phụ đề, `audio` (vài MB) | **vĩnh viễn** | — |
| `final.mp4` short (~**27 MB**/cái, đo 19 file = 520 MB) | **30 ngày** | archive Drive → xoá local |
| `final_en.mp4` video dài (~200–400 MB) | **30 ngày** | archive Drive → xoá local |
| Clip thô `videos/` của job đã export (đo 358 MB) | **7 ngày** sau export | archive Drive → xoá local |
| `article_images/` (ảnh bài báo) | **0 ngày** — xoá ngay sau render | không cần archive, cào lại được |
| Bản export cũ / clip `superseded` | **0 ngày** | xoá |
| Thư mục mồ côi (không còn row DB) | xoá ngay | — |

**Job đang chạy** (`todo`, `generating`, `assembling`) — **không đụng gì**, vì ráp video cần clip nằm local.

Với 100 short/tháng: 100 × 27 MB ≈ **2,7 GB/tháng** tồn local nếu giữ final 30 ngày — vừa với 6,6 GB hiện có, miễn là clip thô và `article_images` bị dọn đúng hạn. Nếu giữ final vĩnh viễn thì mỗi tháng cộng 2,7 GB và sẽ đầy trong ~2 tháng.

### Đã triển khai (2026-11-29 11:50)

`tools/disk_janitor.py` — chạy hằng đêm 03:30 qua `/etc/cron.d/video-janitor`:

```
python tools/disk_janitor.py                          # xem sẽ dọn gì (dry-run)
python tools/disk_janitor.py --apply --archive        # dọn thật: copy Drive → verify → xoá
```

| Nhóm | Hành vi |
|---|---|
| `orphans` | thư mục không còn row DB → archive Drive rồi xoá |
| `article_images` | xoá thẳng (cào lại được), chỉ với short đã `ready`/`failed`/`cancelled` |
| `raw_clips` | `itm_*/videos` của job đã export, quá `RETENTION_RAW_CLIP_DAYS` (7) |
| `finals` | `exports/` quá `RETENTION_FINAL_DAYS` (30) |

An toàn: mặc định dry-run; `--apply` mới xoá; archive phải khớp **số file + tổng byte** trên Drive mới xoá local; không đụng job đang chạy; không xoá row DB/script/audio/phụ đề; trần 5 GB/lần; log JSONL ở `data/janitor_log.jsonl`.

**Kết quả lần đầu:** giải phóng **758,7 MB** (16 thư mục), đĩa **6,55 GB → 7,84 GB** trống; Drive nhận 90 file / 236 MB (phần orphan + raw_clips; `article_images` cố ý không archive).

**Đường đi đúng:** `article_images` + clip thô **archive lên Drive rồi xoá local** (không xoá trần), giữ lại `final.mp4` + `audio` + `script` để còn đăng lại/sửa sub.

**Lỗi đang có:** 13 item báo `gdrive_status='synced'` nhưng `purged_bytes` tổng = **0** — tức là sync xong **không xoá gì**. Thêm 2 item `auth_expired`, 5 `error`. Cơ chế có nhưng chưa chạy đúng, phải sửa trước khi tin vào nó.

Trước khi mời muse thứ 20, phải làm 3 việc:
1. **Chính sách lưu trữ**: clip `superseded`/bị reject quá 7 ngày → xoá file, giữ `sha256` + metadata.
2. **Đẩy `data/objects` sang GDrive** (đã có `storage_gdrive.py`) hoặc gắn volume mới — **bắt buộc** nếu chạy 100 muse thật.
3. Xoá bản backup sqlite trùng trong `data/` (53 MB) — nhỏ nhưng miễn phí.

---

### Pha 1 đã triển khai (2026-11-29 17:40)

- Bảng `shot_script_reviews` + `shots.script_status` / `script_review_round` / `script_author` / `script_reject_count`, cờ `items.script_gate_enabled` (**mặc định 0**).
- **Không backfill, không sửa import**: `script_status NULL` đọc là `approved` khi cờ tắt, `pending_review` khi cờ bật ⇒ 7725 shot cũ và job đang chạy không đổi hành vi.
- API: `GET .../shots/{i}/script`, `POST .../shots/{i}/script-reviews`, `POST .../script-gate` (manager).
- Dispatch: bucket mới `script_pending` đứng trước `empty_ready`. Ráp: `assemble_blocked_script`.
- **Lỗi thiết kế đã sửa trong lúc làm**: định dùng `shots.script_version` làm số vòng duyệt, nhưng cột đó là *phiên bản kịch bản của job* và nằm trong `UNIQUE(item_id, script_version, index_num)` ⇒ bump sẽ ném `IntegrityError` (500). Tách cột riêng `script_review_round`.
- Tests: `test_script_gate.py` (16), `test_script_gate_dispatch.py` (7), `test_script_gate_api.py` (7). Full suite 497 passed.

### Bài học vận hành (2026-11-29 17:00)

Ráp ISS 385 shot: chuẩn hoá **385/385 trong ~8 phút** (4 worker), ráp nối + mux ~6 phút, final **206.6 MB / 820.880s** — khớp đúng audio 820.880s, không lệch frame.

**Quy tắc từ nay:** không deploy khi đang ráp. Guard trong `deploy.yml` đã tự chặn (chờ tối đa 15 phút rồi abort), nhưng guard chỉ đọc lock của đường ráp API — nếu ai chạy ffmpeg tay thì vẫn phải tự canh.

---

## 8. Đã chốt với owner (2026-11-29)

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
| 10 | Ai viết script | **muse viết**, sau khi đọc ý tưởng; LLM chỉ là công cụ phụ | "muse đọc qua rồi mới lên kịch bản" |
| 11 | Chuỗi ý tưởng | 3 scout đẩy → **2 muse khác duyệt** (như cũ) → Telegram owner → máy tự audio | "vẫn như cũ 2 muse khác dô review" |
| 12 | Video dài | **không gửi Telegram**; owner xem trong UI hiện có rồi upload | "video dài thì ko gửi qua telegram" |
| 13 | Sửa video đã đăng | **xoá YouTube rồi đẩy bản mới** | "xóa rồi đẩy bản mới" |
| 14 | Dashboard muse | **không làm**; trạng thái shot + claim là đủ để biết ai đang giữ | "ko cần... nhớ chuyển trạng thái để giữ chân" |
| 15 | TTS lỗi mạng | thử 3 lần/cue rồi báo Telegram | "1: ok" |
| 16 | Kênh ra lệnh của owner | **tin nhắn thường trong Telegram**, có xác nhận 1 tap; `/yeucau` là đường tắt; tắt xác nhận bằng `DIRECTIVE_CONFIRM=0` | chốt tạm theo đề xuất (owner bỏ qua câu hỏi 2026-11-29) — đổi được bằng biến môi trường, không phải sửa code |
| 17 | Directive có phải proposal không | **bảng riêng** `owner_directives`; `kind='idea'` thì sinh proposal `priority=1` `status='needs_script'`, **bỏ qua 3 reviewer** | owner đã duyệt rồi, bắt tự duyệt lại là vô nghĩa; muốn bật lại quorum thì đặt `DIRECTIVE_SKIP_QUORUM=0` |
| 18 | Ưu tiên | directive `priority=0` đứng trên cả proposal `priority=1`; luôn trả trước trong `GET /work/next` | "hàng ưu tiên hàng đầu" |
| 19 | Voice/ảnh gửi kèm | **tải file về ngay, không tự STT/OCR** đợt này | thêm dịch vụ = thêm tiền + thêm chỗ hỏng |
| 20 | Chỗ chặn trùng khi gen | **ở lúc upload clip**, không phải ở `generate` (luồng đó không ai dùng: 7725/7725 shot `pending`) | đo trên prod 2026-11-29 |
| 21 | Cờ "bỏ qua kiểm tra" | `allow_shortfall` / `allow_missing_thumbnail` **chỉ `manager`** | muse không được tự miễn kiểm tra |
| 22 | Công tắc dừng | `/dung` đặt `system_flags.freeze=1`, chặn ở dispatch + preflight upload, **không** chặn đọc/sửa | owner phải ngừng được trong 1 lệnh |
| 23 | Bỏ hẳn API key tĩnh | **2026-11-29**: xoá `VIDEO_API_KEYS` + `VIDEO_AGENT_CODES` khỏi `.env`; muse đăng nhập bằng **mã 6 số trong DB**, owner bằng **PIN**. `admin` không cấp qua API. | anh chốt: "bỏ cái api key đó đi, chuyển sang mã pin 6 số hết" |
| 24 | Token phải sống độc lập với key tĩnh | sửa `identity_for`: nhánh `Bearer <token>` **không** nằm trong `if keys:` nữa | bỏ key xong token hợp lệ vẫn bị 401 — lỗi thật gặp khi triển khai |
| 25 | PIN owner bị xoay 2026-11-29 | PIN cũ từng nằm trong `docs/shot_board_v1_report_2026-11-28.md` (thư viện cho muse đọc) → coi như đã lộ, xoay ngay | tài liệu công khai chứa credential admin là lỗ hổng, không phải chuyện nhỏ |

## 9. Không còn câu chặn

Mọi điểm mở đã chốt ở mục 8 (kể cả #16/#17 — chốt theo đề xuất, đổi được bằng biến môi trường). Việc duy nhất phải làm **trước khi mời muse thật**: dọn đĩa (mục 7b) — nếu không, muse thứ 20 sẽ làm đầy 6.6 GB còn lại.

Bắt đầu code theo mục 6: pha 0 (bảng `muse_identities` + `GET /work/next`) → pha 1 (cổng script) → pha 2 (claim/lease/heartbeat). Pha 7 (Telegram directive) làm **sau pha 0**, không phụ thuộc pha 2 — có thể chen lên nếu anh cần dùng sớm.

