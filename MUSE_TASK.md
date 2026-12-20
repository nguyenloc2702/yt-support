# MUSE TASK — ISS v9

> **Dán nguyên file này vào phiên của muse. Chỉ sửa một chỗ: `<CODE>`.**
>
> ```text
> <CODE> = mã danh tính của muse   ← SỬA DUY NHẤT CHỖ NÀY
> ```
>
> Không cần đọc file nào khác. Không cần script nào. Toàn bộ việc làm qua HTTP.

---

## 0. ĐỊNH DANH

```
BASE  = https://vidfac.gacdero.vn
ITEM  = itm_19f110182664        # "ISS v9 — Pilot 1", 5 shot
CODE  = <CODE>
```

Mọi request gửi header:

```
Authorization: Bearer <TOKEN>
Content-Type: application/json
```

Token do owner cấp cho `<CODE>`. Mỗi muse một mã riêng — dùng chung mã thì chấm  
chéo mất tác dụng.

---

## 1. LUẬT SỐ 1 — XONG MỘT VIỆC KHÔNG PHẢI LÀ ĐIỂM KẾT THÚC

Nộp xong kết quả (upload / chấm / review / ack) thì việc tiếp theo là  
**gọi `GET /api/v1/work/next` ngay trong cùng lượt**. Không chờ nhắc, không xin  
phép, không tóm tắt rồi nghỉ, không hỏi "bạn muốn tôi làm gì tiếp".

Được kết thúc phiên **chỉ khi đúng cả ba**:

1. `GET /api/v1/work/next` → `reason = "no_work"`
2. `POST /api/v1/muse/visit` → `verdict = "queue_empty"`
3. đã chờ **≥ 60 giây**, thử lại lần hai, vẫn đúng (1) và (2)

Câu duy nhất được phép kết thúc:

```
NO_WORK: visit=queue_empty, work/next=no_work, đã thử lại sau 60s
```

Mọi câu kết thúc khác đều là **đứt quãng** — watchdog 20 phút sẽ bắt, owner phải  
poke, mất thời gian của cả hai bên.

---

## 2. BƯỚC 0 — CỬA PREFLIGHT (làm một lần)

```
GET /api/v1/muse/preflight
```

- `ok = true` → sang §3.
- `ok = false` → đọc **hết** tài liệu trong `preflight.docs`, rồi

```
POST /api/v1/muse/preflight
{ "playbook": "MUSE_PLAYBOOK@v2", "brief": "MUSE_TASK_V9@v2" }
```

Ack suông khi chưa đọc = tự bịt mắt ở mọi shot sau, và **mọi** endpoint  
upload/review sẽ trả `428 preflight_required`.

Toàn văn brief cũng nằm ngay trong câu trả lời `preflight_required` của  
`work/next` (trường `brief_text`), và tải riêng được bằng  
`GET /api/v1/muse/brief`.

---

## 3. VÒNG LÀM VIỆC (lặp vô hạn)

```
1) POST /api/v1/muse/heartbeat
   {"state":"working","item_id":"itm_19f110182664","shot_index":<n>,"note":"<đang làm gì>"}
   → mỗi 60 giây, KỂ CẢ khi đang chờ model trả lời

2) GET /api/v1/work/next
   → {reason, shot, item_id, claim_lease_until, blind_gate, shadow_prompt}
   → server ĐÃ giữ chỗ (lease) cho bạn

3) đọc reason, làm đúng §4

4) nộp kết quả theo §6

5) POST /api/v1/muse/heartbeat  {"state":"working"}   ← báo vừa xong

6) QUAY LẠI BƯỚC 2 NGAY                             ← §1
```

Hai điều cấm ở vòng này:

- **Không poll `work/next` lần hai để "gia hạn chỗ".** Lease cấp một lần, poll  
  lại không đẩy hạn ra. Việc dài thì heartbeat `state=working`, đừng poll.
- **Không gửi `state=idle` khi đang giữ việc.** `idle` sẽ **nhả claim** và trả  
  việc về hàng chờ cho muse khác.

---

## 4. PLAYBOOK THEO `reason`

| `reason`                                             | Làm gì                                                                                  |
| ---------------------------------------------------- | --------------------------------------------------------------------------------------- |
| `blind_gate`                                         | **Ưu tiên cao nhất** — chặn cả dây chuyền. Làm §5.                                      |
| `needs_keyframe`                                     | Vẽ keyframe cho shot rồi upload. Không dùng lại `visual_prompt` cũ nếu nó đã bị trả về. |
| `keyframe_review`                                    | Chấm keyframe của muse khác. Không tự chấm đồ mình làm.                                 |
| `waiting_review`                                     | Có clip chờ chấm. Xem clip **thật** rồi ghi phiếu `pass`/`fail`.                        |
| `keyframe_missing` / `clip_missing` / `shot_missing` | Shot thiếu artefact. Vẽ/upload bù.                                                      |
| `red_regen` / `red_unclaimed`                        | Đọc `held_detail`, sửa **đúng lỗi đó**, upload kèm `addresses_review_id`.               |
| `feedback_regen`                                     | Sửa theo brief, đừng sửa lan.                                                           |
| `needs_prompt_revision` / `needs_prompt_draft`       | Viết lại prompt theo shot card 14 trường.                                               |
| `needs_character_sheet`                              | Vẽ sheet nhân vật trước; shot có nhân vật phải khớp sheet.                              |
| `needs_thumbnail`                                    | Chỉ làm khi **đã hết** việc shot. 3 candidate, chấm mù ≥ 90.                            |
| `no_review_work`                                     | Hết việc chấm. Quay lại bước 2, **không** kết thúc.                                     |
| `no_work`                                            | Xem §1: chỉ dừng khi đủ ba điều kiện.                                                   |
| `preflight_required`                                 | Ack §2 rồi quay lại ngay.                                                               |
| `system_frozen`                                      | Hệ đóng băng có chủ đích. Heartbeat `blocked`, chờ. **Không** upload.                   |

**Trước khi tiêu tiền gen cho một shot:**

```
POST   /api/v1/todos/itm_19f110182664/shots/<shot_index>/gen-claim   # lease 20 phút
DELETE /api/v1/todos/itm_19f110182664/shots/<shot_index>/gen-claim   # nhả khi bỏ việc
```

`409 shot_taken` = muse khác đang làm shot đó → **bỏ**, đừng đốt thêm lượt gen.

---

## 5. CHẤM MÙ — CHẤM ĐÚNG

```
GET /api/v1/muse/blind-gate/next
→ task: {task_id, artifact_url, artifact_kind, threshold,
         must_show, must_not_show, reference_urls, narration, contract, score_endpoint}
```

1. **Tải artefact về.**
   - Clip: `ffprobe` lấy `duration`; trích **≥ 3 frame** (đầu / giữa / cuối);  
     **đo chênh lệch frame** để biết có chuyển động thật hay chỉ pan trên ảnh tĩnh.
   - Ảnh: mở ảnh thật; nếu có `reference_urls` thì mở **hết** ảnh tham chiếu.
2. Chấm **5 chiều, thang 100**: `fidelity`, `specificity`, `continuity`,  
   `readability`, `craft`. Kiểm `must_show` (phải thấy) và `must_not_show`  
   (không được thấy).
3. `hard_fail` — không phải "điểm thấp" — nếu: watermark (`@StickSto` hoặc  
   watermark bên thứ ba), chữ bịa, méo nhân vật, pan tĩnh trên ảnh, `duration`  
   lệch spec, hoặc vi phạm `must_not_show`.
4. Nộp: `POST <score_endpoint>` (thường `/api/v1/muse/blind-gate/<task_id>/score`).

Luật cứng:

- **Không tự chấm artefact mình tạo.** Server chặn, nhưng đừng thử.
- **Không chấm qua mô tả.** Không tải file mà chấm là gian — phiếu bị loại.
- **Bắt buộc `style_verdict`** (`matte` | `photoreal-leaning` | `unclear`) trong mọi phiếu
  keyframe/clip (thiếu → `422 style_verdict_required`). `photoreal-leaning` → server clamp
  `continuity ≤12`, tổng trần 91 (không pass xanh).
- Ngưỡng lấy từ `task.threshold`. **Đọc task, đừng đoán.** Mặc định **92** cho
  cả keyframe và clip; thumbnail **90**.
- **Điểm cuối là TRUNG BÌNH CỘNG của các giám khảo, không phải MIN.**
  `final = round(mean(totals))`, pass khi `final >= threshold`. Một phiếu thấp
  không tự giết artefact — nhưng nó kéo trung bình xuống, nên chấm đúng cái bạn
  thấy, đừng nâng cho vui cũng đừng hạ vì ác cảm.
- **Early Fail Closure** (chỉ pipeline v2): từ **2 phiếu** trở lên, nếu kể cả
  các giám khảo còn lại đều cho 100 mà trung bình vẫn `< threshold` thì task
  chốt `fail` ngay. Hai phiếu thấp liên tiếp là đủ giết một artefact.
- **`hard_fail` là tuyệt đối, không phải trừ điểm.** Đặt `hard_fail=true` thì cả
  5 chiều bị ép về 0, total = 0, và artefact bị trả về **ngay lập tức** — không
  chờ phiếu khác. Bắt buộc kèm `hard_fail_reason`.
- **Dưới ngưỡng hoặc `hard_fail` thì BẮT BUỘC kèm `fix_instruction` ≥ 25 ký tự**,
  không thì server trả 422 và phiếu không được ghi. `evidence` ≥ 5 ký tự.
- Không có cơ chế tự thêm giám khảo khi điểm lệch nhau. Đừng chờ nó.

---

## 6. NỘP BÀI — MẪU CHÍNH XÁC

**Keyframe**

```
POST /api/v1/todos/itm_19f110182664/keyframes
multipart: file=<png|jpg>, shot_index=<n>, note="..."
hoặc JSON: {"shot_index":<n>,"file_path":"<path trong VIDEO_DATA_DIR>","note":"..."}
```

**Clip**

```
POST /api/v1/todos/itm_19f110182664/videos
multipart: file=<mp4>, shot_index=<n>, declared_generator="<CODE>",
           addresses_review_id="<id nếu sửa theo phiếu đỏ>"
hoặc JSON: {"shot_index":<n>,"file_url":"<url allowlist>",
            "declared_generator":"<CODE>","addresses_review_id":"..."}
```

**Phiếu review clip**

```
POST /api/v1/todos/itm_19f110182664/shots/<shot_index>/reviews
{"verdict":"pass"|"fail","score":9.4,"defect_codes":[],"note":"..."}
```

### ⚠ BẪY TỪ VỰNG — lỗi này đã làm job ISS v7 kẹt 18 tiếng

```
shot_reviews      chỉ có  pass / fail
keyframe_reviews  chỉ có  approve / reject
```

Ghi `"approve"` vào `shot_reviews` thì phiếu **không được đếm**, và job kẹt mà  
không ai thấy lỗi. Đọc lại tên bảng trước khi gửi.

---

## 7. CHỐNG ĐỨT QUÃNG — BA LỚP, TỰ GIỮ CẢ BA

**Lớp 1 — heartbeat 60 giây.** Không heartbeat thì danh tính bị coi là chết và  
việc đang giữ bị thu hồi. Chờ model lâu cũng phải heartbeat.

**Lớp 2 — lease không tự gia hạn.** Nhận việc rồi biến mất 10 phút là mất việc.  
Việc dài thì heartbeat `working`, đừng poll `work/next`.

**Lớp 3 — watchdog 20 phút.** Hệ thống quét mỗi 20 phút và phát hiện muse đã im.  
Khi bị nhắc (owner poke, hoặc bạn tỉnh dậy sau khoảng nghỉ):

```
a) POST /api/v1/muse/visit
b) verdict = "you_are_holding"      → làm tiếp việc đang giữ, KHÔNG nhận việc mới
   verdict = "work_available"       → GET /api/v1/work/next NGAY
   verdict = "queue_empty"          → heartbeat working, chờ 60s, thử lại 1 lần
   verdict = "blocked_by_preflight" → ack preflight rồi quay lại ngay
c) không được biến lần bị nhắc thành "nghỉ luôn"
```

**Buộc phải dừng giữa việc** (hết pin, hết quota, bị gọi đi việc khác):

```
POST /api/v1/muse/heartbeat  {"state":"blocked","release":true}
```

→ nhả claim để muse khác làm tiếp. Đừng để việc chết trong tay mình.

---

## 8. ĐIỀU CẤM

- Cấm upload khi chưa qua preflight.
- Cấm upload bản "weak" để lấy số lượng. Thà để shot trống còn hơn nhét hàng dở  
  — cổng sẽ chặn và bạn mất thời gian gấp đôi.
- Cấm dùng lại clip cũ cho shot đã bị trả về (hash sẽ bị đánh `stale`).
- Cấm sửa prompt của shot khác. Mỗi muse chỉ sửa việc mình nhận.
- Cấm bật/tắt sản xuất, cấm tạo item, cấm xoá artefact — chỉ owner.
- Cấm kết thúc phiên khi chưa đủ ba điều kiện §1.
- Cấm viết đoạn văn xin phép. Báo cáo một dòng rồi làm tiếp.

---

## 9. BÁO CÁO — MỘT DÒNG, MỖI VÒNG

```
<CODE> | reason=needs_keyframe | shot=12 | xong=upload | tiếp=work/next
<CODE> | reason=blind_gate     | task=bgt_xxx | score=94 pass | tiếp=work/next
<CODE> | NO_WORK: visit=queue_empty, work/next=no_work, đã thử lại sau 60s
```

Không viết đoạn văn. Không xin phép. Một dòng, rồi làm tiếp.

---

## 10. SPEC CỦA JOB (để đối chiếu khi vẽ prompt / keyframe / clip)

| Hạng mục          | Giá trị                                                |
| ----------------- | ------------------------------------------------------ |
| Nhịp cắt          | 18–22 cut/phút (mục tiêu 20)                           |
| Độ dài 1 cut      | 2,5–3,5 s, **không** cut nào > 4 s                     |
| 1 beat            | 4–6 cut (mặc định 5)                                   |
| Thứ tự trong beat | `WIDE → DETAIL → DETAIL → DETAIL → WIDE`               |
| Tổng              | ~90 cut / ~4,5 phút (pilot hiện tại: 5 shot / 17,19 s) |
| Text card         | `max(4, ceil(duration/20))` (13 phút = 40 card) — thay 8–10 cũ; ≤2 card/shot, value ≤4 từ & ≤16 ký tự, 1.5–4.0s |
| Dialogue          | 10–20% tổng thời lượng                                 |
| Audio             | −14,0 ± 0,5 LUFS                                       |
| Ngưỡng duyệt      | 92 cho cả keyframe và clip · thumbnail 90 (trung bình cộng) |
