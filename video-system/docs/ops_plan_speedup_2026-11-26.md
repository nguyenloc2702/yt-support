# KẾ HOẠCH VẬN HÀNH — ISS v6: 310 CUT CÒN LẠI TRONG 1 NGÀY

**Ban hành:** 2026-11-26 23:15 · **Áp dụng cho:** agent gen shot + critic · **Mục tiêu:** 385/385 cut xong trong ≤6 giờ máy chạy

---

## 0. SỐ CHỐT (không bàn lại)

| Hạng mục                  | Số                                 |
| ------------------------- | ---------------------------------- |
| Tổng shot                 | 385                                |
| Đã upload                 | 75 (162,2 s)                       |
| **Còn lại**               | **310**                            |
| Keyframe critic chưa chấm | 327 (shot 59–385)                  |
| Cut chưa animate          | ~304                               |
| Dự phòng re-animate       | 45–75 (15–25%)                     |
| Năng lực animate          | 1 cut ≈ 2,4 phút                   |
| Năng lực critic           | 25 verdict/10 phút (chấm từng ảnh) |

**Chẩn đoán gốc:** không phải "critic chậm". Là **ba khâu chạy nối đuôi** (critic → animate → re-animate) cộng thêm **một vòng lặp vô ích** (gen lại keyframe đã pass). Cắt tính tuần tự đi thì tổng thời gian = khâu chậm nhất, không phải tổng các khâu.

---

## 1. NĂM LUẬT VẬN HÀNH

1. **Không animate shot chưa có verdict.** (giữ nguyên — đây là luật chất lượng, không phải luật tốc độ)
2. **Không đợi verdict hết mới animate.** Verdict về đến đâu, animate đến đó.
3. **Critic không bao giờ chấm 1 ảnh một lần.** Luôn chấm lô 6 ảnh/contact sheet.
4. **Mỗi cut chỉ được retry 1 lần với prompt cũ.** Fail lần 2 → đổi cách dàn dựng, hoặc đánh dấu `BLOCKED` và đi tiếp.
5. **Upload ngay khi cut pass.** Không gom cuối job.

---

## 2. DÒNG CHẢY

```
T0   ┌─ Dọn hàng đợi (dedupe + auto-QC) ── 20'
     │
T0   ├─ CRITIC LÔ 6 × 4 luồng ─────────────────────── 35'
     │        │ verdict về theo lô 40
     │        ▼
T0+10├─ ANIMATE 4 luồng (sóng 40 cut) ───────────────────── 3h
     │        │ cut pass
     │        ▼
     ├─ UPLOAD liên tục (nền) ─────────────────── 18' tổng
     │
     └─ RE-ANIMATE (xen kẽ, ngân sách 1 lần/cut) ── ~1h

T0+3h30 → đủ 385 cut · T0+5h30 → assemble xong · chờ duyệt
```

---

## 3. CHẶNG 1 — DỌN HÀNG ĐỢI (T0 → T0+20 phút)

Chạy **trước** khi critic bắt đầu, vì nó làm giảm số việc của mọi chặng sau.

**1a. Dedupe shot trùng.** Nhóm keyframe theo `(chapter, shot_type, subject)`, so ảnh bằng tương quan luma 32×32. Cặp nào >0,80 và cùng chủ đề → đề xuất cắt 1. Kinh nghiệm từ 76 giây đầu: 4 shot biển hoàng hôn gần như một (020/025/028/029). Ước bỏ được **25–35 shot** = giảm 8% khối lượng, không giảm chất lượng.

**1b. Auto-QC lọc trước.** Trước khi đưa cho critic, chạy 3 phép kiểm tự động trên keyframe:

- OCR: có chữ/số burn trong ảnh → FAIL ngay (`TEXT`)
- Độ tương phản + độ nét (Laplacian variance): dưới ngưỡng → FAIL (`BLUR`)
- Lệch palette so với chương: hue ngoài dải → FAIL (`PALETTE`)

Ba phép này bắt được ~15–20% keyframe hỏng mà không cần critic. **327 → ~270 verdict thật.**

**Đầu ra chặng 1:** danh sách shot cắt được + danh sách keyframe auto-FAIL (kèm lý do).

---

## 4. CHẶNG 2 — CRITIC THEO LÔ (T0 → T0+35 phút)

**Cách giao việc:**

- Chia 327 (sau lọc còn ~270) thành **4 dải rời nhau**, mỗi critic 1 dải. Không critic nào chấm trùng shot của critic khác.
- Mỗi lượt gửi **1 contact sheet 6 ảnh**, mỗi tile có số thứ tự shot in ở góc.
- Critic trả **1 dòng/tile**, không viết văn xuôi.

**Định dạng verdict bắt buộc:**

```
idx | PASS/FAIL | điểm 0–10 | mã lý do
177  | PASS      | 9.8       | -
178  | FAIL      | 6.1       | CHAR
```

Mã lý do: `TEXT` `STYLE` `SUBJECT` `CHAR` `FRAMING` `DUP` `BLUR` `PALETTE`.

**Luật chấm (3 cứng + 2 mềm):**

|    | Luật                                                             | Fail nếu            |
| -- | ---------------------------------------------------------------- | ------------------- |
| H1 | Không chữ/số burn trong ảnh (trừ shot có `on_screen_text`)       | có bất kỳ ký tự nào |
| H2 | Chất 3D hoạt hình: khối mềm, bề mặt mờ, không photoreal/2D/anime | lệch chất           |
| H3 | Đúng chủ đề prompt: đúng người/vật/nơi, không thêm nhân vật lạ   | sai hoặc bịa thêm   |
| S1 | Bố cục + ánh sáng (0–10)                                         | —                   |
| S2 | Liên tục nhân vật: đồng phục, tóc, không lộ mặt khi prompt cấm   | —                   |

**Điều kiện PASS:** H1+H2+H3 đều đạt **và** điểm ≥ 9,0.  
Ba luật cứng fail bất kỳ → FAIL ngay, không cần chấm điểm (tiết kiệm thời gian).

**Báo cáo mẫu mỗi 50 verdict:** đếm theo mã lý do, lấy top 3. Producer sửa **template prompt một lần** theo mã đó, thay vì sửa từng shot. Đây là chỗ tiết kiệm lớn thứ hai.

---

## 5. CHẶNG 3 — ANIMATE THEO SÓNG (T0+10 phút → T0+3 giờ)

**Luật sóng:**

- Cứ **đủ 40 cut PASS** trong hàng đợi → phát 1 sóng.
- Sóng chạy **4 luồng song song**, mỗi luồng nhận 10 cut.
- Critic vẫn chấm tiếp trong lúc animate. Không có thời điểm nào hệ thống ngồi chờ.

**Thông lượng:** 4 luồng × 2,4 phút = **100 cut/giờ** → 304 cut = **3,04 giờ**.

**Prompt animate — bắt buộc có khối âm bản (negative), không chỉ trong prompt keyframe:**

```
NEGATIVE: no text, no watermark, no faces reflected in glass or visors,
no additional characters, no costume changes, no logos or patches.
```

Đây chính là lỗi ở 177/218: keyframe sạch, animate tự bịa mặt trong kính. Âm bản phải nằm ở **câu lệnh animate**.

---

## 6. CHẶNG 4 — RE-ANIMATE CÓ NGÂN SÁCH (xen kẽ)

- Ngân sách: **1 lần retry/cut**. Hết ngân sách → `BLOCKED`, đi tiếp, ghi vào danh sách cuối ngày.
- Re-animate chạy **xen** với animate thường, cùng 4 luồng, ưu tiên cut đã có keyframe PASS.
- Dự phòng 45–75 cut → **~1 giờ**, chạy chồng nên gần như miễn phí về thời gian.

---

## 7. CHẶNG 5 — UPLOAD LIÊN TỤC

- Cut nào animate xong + pass → đẩy lên ngay, không chờ.
- 310 cut × 3,4 s = **18 phút** tổng, rải suốt 3 giờ nên không thành chặng riêng.
- Kiểm tra: sau mỗi 50 cut, đối chiếu `COUNT(todo_videos)` với số cut đã pass. Lệch → dừng, báo.

---

## 8. CHẶNG 6 — ASSEMBLE + PUBLISH

- Assemble 385 shot theo `audio_start_sec` (đã có script chạy được: `_preview/assemble_real.py`).
- Thumbnail + publish: **2 giờ**, cần người duyệt.
- Điều kiện vào chặng này: **385/385 cut đã upload**, không phải "gần đủ".

---

## 9. BA VIỆC DỪNG NGAY

1. **Dừng gen lại keyframe 177/218.** Keyframe v3 đã pass 9.8 ở cả hai critic, hai bên khớp điểm. Lỗi xảy ra **sau** keyframe, nên gen lại keyframe không thể sửa được. Đốt thời gian vô ích.
2. **Dừng chấm keyframe từng ảnh một.** Đổi sang lô 6.
3. **Dừng retry lần thứ 3 với cùng prompt.** Nếu 2 lần fail cùng một mã lý do → đổi dàn dựng.

---

## 10. XỬ LÝ 177/218 — TEST SONG SONG, KHÔNG ĐOÁN

Chạy **3 biến thể cùng lúc** (3 × 2,4 phút ≈ 7 phút có kết quả):

|   | Biến thể                                                    | Kỳ vọng                         |
| - | ----------------------------------------------------------- | ------------------------------- |
| A | Âm bản "no faces reflected in glass" trong câu lệnh animate | ăn nếu lỗi do prompt            |
| B | Đổi góc máy: nhìn ngang 3/4, kính nằm ngoài khung           | ăn nếu lỗi do phản chiếu        |
| C | Làm tối kính / kéo blinds che một nửa                       | ăn nếu lỗi do bề mặt phản chiếu |

Biến thể nào pass → áp cho cut còn lại. Cả 3 fail → **đổi dàn dựng shot** (bỏ cảnh nhìn qua kính), việc này cần người duyệt, không tự quyết.

---

## 11. SHOT 38/44 — KHÔNG CHẶN GÌ CẢ

Đã có still dàn dựng sẵn (`_preview/kf_gap/038.png`, `044.png`). Image-to-video từ still đó ra clip 1,8 s và 2,25 s, không cần vòng critic mới. Làm **cuối cùng**, sau khi 383 shot kia xong. Nếu still không được duyệt thì mới cần bàn dàn dựng mới.

---

## 12. BÁO CÁO & ESCALATION

**Chu kỳ 30 phút, một dòng duy nhất:**

```
[T+2h00] pass 210/385 · animate 168 · queue 42 · fail 12 (CHAR 7, SUBJECT 3, TEXT 2) · blocked 2
```

**Escalation ngay lập tức (không chờ chu kỳ) khi:**

- Một mã lý do chiếm >30% số fail trong 50 verdict gần nhất → dừng animate, sửa template prompt.
- Upload lệch quá 5 cut so với số pass.
- Cùng một cut fail 2 lần cùng mã → đánh `BLOCKED`, báo tên shot.

---

## 13. BẢNG THỜI GIAN

| Chặng                 | Bắt đầu  | Xong         |                     |
| --------------------- | -------- | ------------ | ------------------- |
| Dọn hàng đợi          | T0       | T0+20'       | dedupe + auto-QC    |
| Critic lô 6 × 4 luồng | T0       | T0+35'       | 270 verdict         |
| Animate 4 luồng       | T0+10'   | T0+3h05'     | 304 cut             |
| Re-animate            | xen kẽ   | T0+3h30'     | 45–75 cut           |
| Upload                | T0+15'   | T0+3h20'     | 310 cut             |
| Assemble              | T0+3h30' | T0+4h30'     | 385 shot            |
| Thumbnail + publish   | T0+4h30' | T0+5h30'     | chờ duyệt           |
| **TỔNG**              |          | **~5,5 giờ** | (hiện tại: 18–24 h) |

**Điều kiện thành công:** critic nhận chấm lô + 4 dải song song. Nếu critic không đổi cách làm, xem Plan B.

---

## 14. PLAN B — NẾU CRITIC KHÔNG CHỊU CHẤM LÔ

Giữ nguyên luật "không animate shot chưa có verdict", nhưng đổi **ai** chấm:

- Auto-QC (chặng 1) làm cổng cứng → loại 15–20%.
- Critic chỉ chấm: **20% mẫu ngẫu nhiên** của phần còn lại + **100% shot có FIGURE** + **100% shot bị auto-QC nghi ngờ**.
- Số verdict critic phải làm: ~90 → **36 phút** thay vì 2,2 giờ.
- Rủi ro: chất lượng trôi mà không biết. Bù bằng cách critic chấm **mù** 10 ảnh đã auto-PASS mỗi 100 shot; nếu phát hiện ≥2 ảnh sai → quay lại chấm đủ.

---

## 15. TÓM TẮT MỘT CÂU ĐỂ GỬI AGENT

> Đổi critic sang chấm lô 6 ảnh × 4 dải song song (35 phút thay vì 2,2 giờ), animate 4 luồng chạy ngay khi có lô verdict đầu (3 giờ thay vì 12), dừng gen lại keyframe 177/218 vì keyframe đã pass 9.8, và upload ngay khi cut pass. Tổng 5,5 giờ thay vì 18–24.
