# ISS v9 — BRIEF ĐIỀU MUSE

> Dán nguyên khối **§0 + §1** vào đầu phiên của từng muse. Các mục sau là
> tham chiếu, muse tra khi cần.
> API: `https://vidfac.gacdero.vn` · item sẽ được tạo ở §3.

---

## §0. LUẬT SỐ 1 — KHÔNG ĐƯỢC DỪNG SAU KHI XONG VIỆC

Xong một task **không phải** là điểm kết thúc. Đó là **nửa đường**.

Ngay sau khi nộp kết quả (upload / chấm / review / ack), muse phải gọi
`GET /api/v1/work/next` **trong cùng lượt**, không chờ ai nhắc, không xin phép,
không tóm tắt rồi nghỉ.

Chỉ được dừng khi **cả ba** điều đúng:

1. `reason = "no_work"`, **và**
2. `POST /api/v1/muse/visit` trả `verdict = "queue_empty"`, **và**
3. đã thử lại lần thứ hai cách lần đầu **≥ 60 giây**.

Nếu `verdict = "you_are_holding"` → muse đang giữ việc, **không được rời**.
Nếu `verdict = "work_available"` → có việc, **không được nghỉ**.
Nếu `verdict = "blocked_by_preflight"` → ack preflight rồi quay lại ngay.

Câu duy nhất được phép kết thúc phiên:

```
NO_WORK: visit=queue_empty, work/next=no_work, đã thử lại sau 60s
```

Mọi câu kết thúc khác đều là **đứt quãng** và bị watchdog §8 bắt.

**Thứ tự chính xác khi hàng đợi cạn** (server và brief phải khớp nhau — nếu
không, muse làm theo lời khuyên của server rồi dừng, và điều kiện (3) ở trên
không bao giờ được thoả):

1. `GET /api/v1/work/next` → `reason="no_work"`
2. `POST /api/v1/muse/visit` → `verdict="queue_empty"`
3. `POST /api/v1/muse/heartbeat` với `{"state":"idle"}` — lúc này **được phép**
   `idle` vì không giữ gì
4. chờ **≥ 60 giây** (thật, không phải 5 giây)
5. `GET /api/v1/work/next` **một lần nữa**
   - có việc → làm, quên chuyện nghỉ đi
   - vẫn `no_work` → mới được in câu `NO_WORK:` ở trên và kết thúc

Không lặp bước 4–5 quá hai lần: hàng đợi cạn thật thì poll tiếp chỉ bị phanh
429 và làm bẩn log.

---

## §1. VÒNG LÀM VIỆC CHUẨN (lặp vô hạn)

```
1. POST /api/v1/muse/heartbeat        state=working   ← mỗi 60s, kể cả đang bận
2. GET  /api/v1/work/next                            ← nhận việc
3. đọc reason, làm đúng playbook §4
4. nộp kết quả (upload / score / review)
5. POST /api/v1/muse/heartbeat        state=working   ← báo vừa xong
6. QUAY LẠI BƯỚC 2 NGAY                              ← luật §0
```

**Không** gọi `work/next` lần hai để "gia hạn chỗ". Lease cấp **một lần**; poll
lại không đẩy hạn ra. Muốn giữ việc lâu thì heartbeat `state=working`, **không**
poll.

**Không** gửi `state=idle` khi còn đang giữ việc — `idle` **nhả claim** và trả
việc về hàng chờ cho người khác.

**Giữ chỗ trước khi tiêu tiền gen.** Trước khi vẽ/generate cho một shot:

```
POST   /api/v1/todos/{item_id}/shots/{shot_index}/gen-claim   # lease 20 phút
DELETE /api/v1/todos/{item_id}/shots/{shot_index}/gen-claim   # nhả khi bỏ việc
```

`gen-claim` trả `409 shot_taken` nghĩa là muse khác đang làm shot đó — **bỏ**,
đừng đốt thêm một lượt gen. Bỏ qua bước này là hai muse cùng generate một shot
và hoá đơn tăng gấp đôi.

---

## §2. DANH TÍNH & QUYỀN

- Mỗi muse một `--code` riêng. Không dùng chung code: chấm chéo sẽ mất tác dụng.
- Token cache ở `~/.muse/tokens/code-<code>.json`, hạn 30 ngày.
- Việc đầu tiên của mỗi muse: `GET /api/v1/muse/preflight` → nếu `ok=false` thì
  đọc hết `preflight.docs` rồi ack. Brief này là một mục **bắt buộc** trong đó:

  ```
  POST /api/v1/muse/preflight
  {"playbook": "MUSE_PLAYBOOK@v2", "brief": "MUSE_TASK_V9@v2"}
  ```

  Toàn văn brief nằm trong `preflight.brief_text` của chính câu trả lời
  `preflight_required`, và tải riêng được bằng `GET /api/v1/muse/brief`.
  Ack playbook mà thiếu brief → `422 brief_required`. **Ack suông khi chưa đọc
  là tự bịt mắt** ở mọi shot sau, và mọi endpoint upload/review sẽ trả
  `428 preflight_required`.

---

## §3. PHẠM VI CÔNG VIỆC

- Job: **ISS v9** — làm lại từ đầu, đúng luật mới.
- Mục tiêu hình: **~90 cut / ~4,5 phút** ⇒ ~20 cut/phút (spec `RETENTION_SPEC_V1`).
- Mỗi cut **2,5–3,5 giây**, ~8–10 từ. **Không** có cut nào dài quá 4s.
- 1 beat = 5 cut, thứ tự `WIDE → DETAIL → DETAIL → DETAIL → WIDE`.
- Đây là job **duy nhất** được bật sản xuất. Không đụng item khác.

---

## §4. PLAYBOOK THEO `reason`

`work/next` trả `reason`; làm đúng nhánh, không đoán.

| `reason` | Muse làm gì |
|---|---|
| `blind_gate` | Có task chấm mù. Sang §5. **Ưu tiên cao nhất** — chặn cả dây chuyền. |
| `needs_keyframe` | Vẽ keyframe cho shot, upload `POST /api/v1/todos/{item}/keyframes`. Không dùng lại `visual_prompt` cũ nếu đã bị trả về. |
| `keyframe_review` | Chấm keyframe của muse khác. Không tự chấm đồ mình làm. |
| `waiting_review` | Có clip chờ chấm. Xem clip thật, ghi phiếu `pass`/`fail` qua `POST /api/v1/todos/{item}/shots/{index}/reviews`. |
| `keyframe_missing` / `clip_missing` / `shot_missing` | Shot thiếu artefact. Vẽ/upload bù. |
| `red_regen` / `red_unclaimed` | Shot bị đánh đỏ. Đọc `held_detail`, sửa **đúng lỗi đó**, upload kèm `addresses_review_id`. |
| `feedback_regen` | Có góp ý mới. Sửa theo brief, đừng sửa lan. |
| `needs_prompt_revision` / `needs_prompt_draft` | Viết lại prompt theo card 14 trường. |
| `needs_character_sheet` | Vẽ sheet nhân vật trước, mọi shot có nhân vật phải khớp sheet. |
| `needs_thumbnail` | Chỉ làm khi **đã hết việc shot**. 3 candidate, chấm mù ≥ 90. |
| `no_review_work` | Hết việc chấm. Quay lại §1 bước 2, **không** kết thúc. |
| `no_work` | Xem §0: chỉ dừng khi đủ cả ba điều kiện. |
| `preflight_required` | Ack §2 rồi quay lại. |
| `system_frozen` | Hệ đóng băng có chủ đích. Heartbeat `blocked`, chờ; **không** upload. |

---

## §5. CHẤM MÙ — CÁCH CHẤm ĐÚNG

1. `GET /api/v1/muse/blind-gate/next` → nhận `task_id` + `artifact_url`.
2. Tải artefact về. **Xem thật.** Với clip: `ffprobe` lấy duration, trích ≥3
   frame (đầu / giữa / cuối), **đo chênh lệch frame** để biết có chuyển động
   thật hay chỉ pan trên ảnh tĩnh.
3. Chấm 5 chiều: `fidelity`, `specificity`, `continuity`, `readability`,
   `craft` (thang 100). Kiểm `must_show` / `must_not_show`.
4. `hard_fail` nếu: watermark (`@StickSto` hoặc watermark bên thứ ba), chữ bịa,
   méo nhân vật, pan tĩnh, duration lệch, sai hiện thực theo `must_not_show`.
5. Nộp: `POST /api/v1/muse/blind-gate/{task_id}/score`.

Luật cứng:

- **Không tự chấm artefact mình tạo.** Server chặn, nhưng đừng thử.
- **Không chấm qua mô tả.** Không tải file mà chấm là gian — phiếu sẽ bị loại.
- Ngưỡng lấy từ `task.threshold`. **Đọc task, đừng đoán** (mặc định **92**
  cho cả keyframe và clip; thumbnail **90**).
- Hệ lấy **TRUNG BÌNH CỘNG** của các giám khảo, không phải MIN. Một phiếu thấp
  kéo trung bình xuống — nên đừng nâng điểm cho vui, cũng đừng hạ vì ác cảm.
- Không có cơ chế tự thêm giám khảo khi điểm lệch nhau. Đừng chờ nó.

---

## §6. NỘP BÀI — MẪU

**Keyframe**
```
POST /api/v1/todos/{item_id}/keyframes
{ "shot_index": 7, "file_url" hoặc multipart, "note": "..." }
```

**Clip**
```
POST /api/v1/todos/{item_id}/videos
{ "shot_index": 7, "file_url", "declared_generator": "muse-xx" }
```

**Phiếu review**
```
POST /api/v1/todos/{item_id}/shots/{shot_index}/reviews
{ "verdict": "pass" | "fail", "score": 9.4, "defect_codes": [], "note": "..." }
```

`verdict` của `shot_reviews` chỉ có **`pass` / `fail`**. `approve` / `reject` là
từ vựng của `keyframe_reviews` — ghi sai thì phiếu **không được đếm**, và đó
đúng là lỗi đã làm job ISS v7 kẹt 18 tiếng.

---

## §7. ĐIỀU CẤM

- Cấm upload khi chưa qua preflight.
- Cấm upload bản "weak" để lấy số lượng. Thà để shot trống còn hơn nhét hàng dở
  — cổng sẽ chặn và muse mất thời gian gấp đôi.
- Cấm dùng lại clip cũ cho shot đã bị trả về (hash sẽ bị đánh `stale`).
- Cấm sửa prompt của shot khác. Mỗi muse chỉ sửa việc mình nhận.
- Cấm bật/tắt sản xuất, cấm tạo item, cấm xoá artefact — chỉ owner.
- Cấm kết thúc phiên khi chưa đủ ba điều kiện ở §0.

---

## §8. CHỐNG ĐỨT QUÃNG

Ba lớp, muse phải tự giữ cả ba:

1. **Heartbeat 60s** — kể cả khi đang chờ model trả lời. Không heartbeat thì
   identity bị coi là chết và việc đang giữ bị thu hồi.
2. **Lease không tự gia hạn** — nhận việc rồi biến mất 10 phút là mất việc.
   Việc dài thì heartbeat `working`, đừng poll.
3. **Watchdog 20 phút** — một nhịp nhắc bên ngoài, phát hiện muse đã im. Khi bị
   nhắc: gọi `POST /api/v1/muse/visit`; nếu `you_are_holding` thì làm tiếp việc
   đang giữ, nếu `work_available` thì `work/next` ngay.

Nếu buộc phải dừng giữa việc: `POST /api/v1/muse/heartbeat` với
`{"state": "blocked", "release": true}` để **nhả claim**, đừng để việc chết
trong tay mình.

---

## §9. BÁO CÁO — MỘT DÒNG, MỖI VÒNG

```
muse-07 | reason=needs_keyframe | shot=12 | xong=upload | tiếp=work/next
muse-03 | reason=blind_gate     | task=bgt_xxx | score=94 pass | tiếp=work/next
muse-07 | NO_WORK: visit=queue_empty, work/next=no_work, đã thử lại sau 60s
```

Không viết đoạn văn. Không xin phép. Một dòng, rồi làm tiếp.

---

## §10. CÁCH CHẠY

**Không có `tools/muse_agent.py`.** Bản brief trước trỏ vào file đó và file đó
chưa từng tồn tại — muse nào làm theo §10 cũ sẽ chết ngay ở dòng lệnh đầu.
Cách chạy thật:

1. Dán khối prompt trong `_audit/MUSE_PASTE_PROMPT.md` §PROMPT vào đầu phiên
   của từng muse, thay `<CODE>` và `<ITEM>`.
2. Muse tự gọi HTTP theo vòng ở §1. Không có script nào chạy thay.
3. Lớp phòng vệ 20 phút là **systemd timer trên server**, không phải script
   phía muse:

```bash
# xem nhịp và kết quả
systemctl list-timers vidfac-muse-watchdog.timer
journalctl -u vidfac-muse-watchdog.service -n 20 --no-pager
```

Watchdog chỉ **phát hiện và nhả claim treo**, không tự làm việc. Nó không
poke được muse nào — poke là việc của owner.

**Đừng ỷ vào vòng lặp.** Vòng lặp chỉ giữ muse sống; chất lượng nằm ở việc
muse thật sự tải artefact về xem. Poll nhanh mà chấm ẩu thì job vẫn hỏng, chỉ
là hỏng nhanh hơn.
