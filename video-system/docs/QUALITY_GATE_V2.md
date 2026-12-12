# QUALITY GATE V2 — chuẩn 9,5/10, chấm mù

> Mục tiêu: **mọi artefact phải đạt ≥ 9,5/10 mới được qua cổng.**
> Không có “trung bình 9,5”. Không có “8,5 nhưng tổng ổn”.
> Một shot dưới 9,5 là cả job chưa xong.

---

## 1. Ba nguyên tắc không thương lượng

1. **Mỗi shot là một cổng tuyệt đối.** Job chỉ pass khi **tất cả** shot pass. Không bù trừ giữa shot tốt và shot xấu.
2. **Chấm mù thật.** Giám khảo chỉ thấy: narration + `must_show`/`must_not_show` + artefact. Không thấy prompt, tên file, model, điểm cũ, điểm người khác.
3. **Hard fail thắng điểm số.** Có `must_not_show`, có mâu thuẫn trực tiếp, có chữ/watermark, sai nhân vật → 0, không cần bàn điểm.

---

## 2. Thang điểm 100, quy về 10

Mỗi artefact chấm 5 chiều, tổng 100:

| Chiều | Điểm | Câu hỏi |
|---|---:|---|
| Narrative fidelity | 30 | Có đúng toàn bộ `must_show`, không có `must_not_show`, không mâu thuẫn? |
| Specificity | 20 | Có ít nhất 2 chi tiết neo: con số, tên, vật thể, hành động? |
| Continuity | 20 | Đúng nhân vật, đúng thế giới, đúng palette, đúng tỷ lệ? |
| Readability | 15 | Nhìn 1,5 giây có hiểu không? |
| Craft / physics | 15 | Tay, mặt, chữ, vật thể, ánh sáng, vật lý có sạch không? |

**Pass = 92/100 trở lên** (trung bình cộng 3 giám khảo, hard-fail = 0).

### Hard fail — bất kể điểm

- Thiếu bất kỳ `must_show` nào.
- Có bất kỳ `must_not_show` nào.
- Có chi tiết trái nghĩa rõ ràng (ví dụ thoại “empty” mà có người).
- Có chữ, số, watermark ngoài `on_screen_text`.
- Sai nhân vật / sai nhận dạng.
- Nội dung không an toàn.

Hard fail = 0. Không chấm tiếp.

---

## 3. Chấm mù: 3 giám khảo, lấy điểm thấp nhất

### Cấu hình

- **3 giám khảo độc lập** cho mỗi artefact.
- Mỗi người nhận một gói riêng: narration, `must_show`, `must_not_show`, ảnh/clip.
- Không thấy prompt, filename, metadata, model, điểm cũ, danh tính giám khảo khác.
- Thứ tự shot được xáo ngẫu nhiên cho từng giám khảo.
- Mỗi người ghi CSV riêng, không đọc file của nhau.

### Luật qua cổng

```text
pass = round((score_1 + score_2 + score_3) / 3) >= 92
```

Nghĩa là **cả 3 phải cho ≥ 9,5**. Một người cho 9,0 là trượt. Đây là cách duy nhất để 9,5 không bị kéo xuống bởi một giám khảo dễ tính.

### Bất đồng

- Nếu chênh lệch giữa cao nhất và thấp nhất **> 1,0 điểm**:
  - thêm 2 giám khảo mù,
  - điểm cuối = **min của cả 5**.
- Nếu vẫn lệch: owner/adjudicator chấm mù lần cuối, nhưng vẫn phải ≥ 9,5.

---

## 4. Calibration trước khi chấm thật

Trước mỗi job:

1. Owner chọn **10 artefact mẫu** và chốt điểm chuẩn (có giải thích từng chiều).
2. Mỗi giám khảo chấm 10 mẫu đó **mù**.
3. Giám khảo chỉ được vào chấm job nếu:
   - lệch ≤ 0,5 điểm/mẫu so với điểm chuẩn,
   - không có mẫu nào lệch > 1,0.
4. Không đạt calibration → đổi giám khảo hoặc chỉnh rubric, không chấm tiếp.

Không có bước này, “9,5” chỉ là cảm tính được số hóa.

---

## 5. Pipeline sản xuất

```text
Script
  → Script gate
  → Beat sheet
  → Contract gate
  → Visual bible
  → Reference gate
  → 3 candidates/shot
  → Blind gate 9,5
  → Keyframe lock
  → Clip contract
  → 3 candidates/clip
  → Blind gate 9,5
  → Assembly gate
  → Publish
```

### 5.1. Script gate

Chấm mù bởi 3 người đọc độc lập, cùng rubric:

- Hook 30s đầu
- Cấu trúc / mạch
- Độ cụ thể (số, tên, ví dụ)
- Nhịp (words/sentence, câu hỏi, khoảng thở)
- Payoff / câu kết

Script cũng phải ≥ 9,5. Nếu script chưa đạt, không đổ tiền làm hình.

### 5.2. Beat sheet

Mỗi beat có:

```yaml
beat_id: b040
narration: "..."
must_show:
  - "Dragon capsule alone"
  - "empty cockpit"
must_not_show:
  - "astronaut inside"
  - "diagram"
location: "..."
recurring_prop: "..."
transition: "..."
```

**Contract gate:** 2 người chấm mù beat sheet so với narration. Thiếu `must_show`, thừa `must_not_show`, hoặc beat không có hành động thị giác → trả lại sửa.

### 5.3. Visual bible

Một file cho cả phim:

- thế giới / địa điểm tái sử dụng
- palette theo chương
- ngữ pháp camera
- anchor tỷ lệ
- quy tắc diagram
- điều cấm

Owner duyệt. Không có visual bible thì không gen.

### 5.4. Reference gate

Mỗi ảnh tham chiếu phải đạt ≥ 9,5 về:

- đúng chủ thể
- đúng góc
- đúng thời kỳ / phiên bản
- đúng ánh sáng / môi trường
- có license và nguồn

Không có ảnh khớp → dùng 3D blockout hoặc concept frame, **không** lấy ảnh gần đúng.

### 5.5. Sinh candidate

- Mỗi shot sinh **3 candidate** từ cùng shot contract.
- Ít nhất 2 candidate phải khác camera hoặc khác cách diễn đạt, không phải biến thể màu.
- Không candidate nào đạt 9,5 → ghi feedback theo chiều yếu, sinh vòng 2 (tối đa 3 vòng).
- Hết 3 vòng vẫn fail → escalate owner/director, không tự hạ chuẩn.

### 5.6. Blind gate cho keyframe

3 giám khảo, min ≥ 9,5. Hard fail chặn trước.

### 5.7. Clip gate

Clip có thêm 3 chiều:

- Motion đúng `camera_move`
- Không bịa hành động (`INVENTED_ACTION` = hard fail)
- Không morph nhân vật/vật thể

Vẫn 3 giám khảo, min ≥ 9,5.

### 5.8. Assembly gate

- Audio khớp hình
- Không lặp frame
- Continuity giữa shot
- Không có chữ lạ
- Câu kết đúng payoff

Cũng chấm mù 3 người, min ≥ 9,5.

---

## 6. Vai trò

| Vai | Làm gì | Không được làm |
|---|---|---|
| Owner | Chốt script, visual bible, calibration, veto cuối | Không tự chấm thay 3 giám khảo |
| Director | Viết beat sheet + shot contract | Không chấm artefact mình viết contract |
| Generator | Gen candidate từ contract | Không chấm bài mình gen |
| Judge | Chấm mù theo rubric | Không xem prompt, không xem điểm người khác |
| Adjudicator | Chấm lại khi bất đồng > 1,0 | Không biết điểm trước đó |

Một người/agent không được kiêm Generator + Judge cho cùng artefact.

---

## 7. Chống cảm tính

1. **Rubric có neo điểm.** Mỗi mức 9,5 / 9,0 / 8,0 phải có mô tả quan sát được, không dùng từ “đẹp”, “hay”, “ổn”.
2. **Evidence bắt buộc.** Mỗi điểm phải kèm 1 câu: thấy gì, đối chiếu với cụm từ nào.
3. **Calibration trước job.** Không calibration = không chấm.
4. **Ẩn prompt.** Giám khảo không biết ảnh được gen bằng gì.
5. **Ẩn điểm cũ.** Không neo theo lần chấm trước.
6. **Xáo thứ tự.** Không chấm theo mạch phim để tránh bị cuốn.
7. **Audit trail.** Lưu CSV, evidence, danh tính giám khảo, thời điểm.

---

## 8. Làm lại ISS: lộ trình

### Bước 0 — Archive v7

Không xóa. Đánh dấu `archived`, giữ nguyên để so sánh.

### Bước 1 — Calibration

- Chọn 10 ảnh từ v7: 5 tốt, 5 tệ.
- Owner chốt điểm chuẩn.
- 3 giám khảo chấm mù, phải lệch ≤ 0,5.

Nếu calibration fail, dừng. Chưa sửa rubric thì chưa làm lại.

### Bước 2 — Pilot 10 shot

Chọn: **5, 7, 15, 25, 40, 54, 57, 58, 65, 80**.

Với mỗi shot:

1. Viết beat sheet.
2. Contract gate 2 người.
3. 3 candidate.
4. 3 giám khảo chấm mù, min ≥ 9,5.
5. Nếu fail, ghi lỗi theo chiều, sinh lại.

Pilot đạt 10/10 shot ≥ 9,5 mới scale.

### Bước 3 — Scale 82 shot

Chia batch 10 shot. Batch nào xong, gate batch đó. Không chạy hết rồi mới chấm.

### Bước 4 — Clip + assembly

Chỉ bắt đầu clip khi **toàn bộ keyframe** đã lock 9,5.

### Bước 5 — So sánh v7 vs v8

Cùng 3 giám khảo, chấm mù cả hai. Báo cáo chênh lệch.

---

## 9. Chi phí thực tế

- 82 shot × 3 candidate = 246 keyframe.
- 246 × 3 giám khảo = 738 lượt chấm.
- Clip cũng tương tự.

Đây là cái giá của 9,5. Nếu muốn rẻ hơn, hạ xuống 9,0 và chấp nhận “đôi chỗ chưa khớp”. Nhưng mục tiêu bạn chốt là 9,5, nên pipeline phải chịu chi phí này.

---

## 10. Việc cần làm ngay

1. Owner duyệt rubric 100 điểm + luật `min 3 giám khảo ≥ 9,5`.
2. Chốt 10 ảnh calibration và điểm chuẩn.
3. Chạy calibration với 3 giám khảo.
4. Viết beat sheet + contract cho 10 shot pilot.
5. Sinh candidate, chấm mù, so với v7.
6. Chỉ khi pilot đạt mới đụng đến 72 shot còn lại.

---

## 11. Kết luận

9,5 không đạt được bằng cách “viết prompt hay hơn”. Nó đạt được bằng:

- một **hợp đồng hình ảnh** rõ trước khi gen,
- **nhiều candidate** để chọn,
- **chấm mù 3 người**, lấy điểm thấp nhất,
- **hard fail** cho mọi mâu thuẫn,
- **calibration** để giám khảo không chấm cảm tính.

Nếu giữ pipeline hiện tại và chỉ tăng điểm threshold, hệ thống sẽ fail gần hết. Phải đổi cách sản xuất trước, rồi mới áp 9,5.
