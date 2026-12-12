# THUMBNAIL RUBRIC — 100 điểm, gate 90

> Thumbnail không phải ảnh minh hoạ. Nó là **một câu hỏi thị giác** buộc người
> ta bấm. Đo bằng 5 chiều, không chấm "đẹp".

---

## 5 chiều

### 1. Focal clarity — 25

| Điểm | Mô tả |
|---:|---|
| 25 | Một chủ thể duy nhất, nhận ra trong 0,5 giây |
| 18–24 | Chủ thể rõ, có 1 chi tiết phụ |
| 10–17 | Hai chủ thể tranh nhau |
| 1–9 | Không rõ đang nhìn cái gì |
| 0 | Rối, không có chủ thể |

### 2. Curiosity / conflict — 25

| Điểm | Mô tả |
|---:|---|
| 25 | Có mâu thuẫn hoặc hành động phi lý, buộc phải xem để hiểu |
| 18–24 | Có câu hỏi ngầm, nhưng yếu |
| 10–17 | Chỉ mô tả nội dung, không tạo tò mò |
| 1–9 | Nhàm, đã thấy nhiều |
| 0 | Không có gì để bấm |

### 3. Text legibility — 20

| Điểm | Mô tả |
|---:|---|
| 20 | 3–5 chữ, đọc được ở 120 px, tương phản cao |
| 15–19 | Đọc được, hơi nhỏ hoặc 6 chữ |
| 8–14 | Phải phóng to mới đọc |
| 1–7 | Chữ nhỏ, rối, sai chính tả |
| 0 | Quá 7 chữ hoặc không có chữ |

### 4. Contrast / color — 15

| Điểm | Mô tả |
|---:|---|
| 15 | Chủ thể sáng trên nền tối, 2–3 màu, tương phản mạnh |
| 12–14 | Tốt, hơi loè |
| 8–11 | Chìm, thiếu tách nền |
| 1–7 | Bết màu, khó nhìn |
| 0 | Không đọc được ở size nhỏ |

### 5. Brand / consistency — 15

| Điểm | Mô tả |
|---:|---|
| 15 | Cùng thế giới với video, cùng nhân vật/palette |
| 12–14 | Lệch nhẹ |
| 8–11 | Lệch rõ |
| 1–7 | Như video khác |
| 0 | Sai nhân vật / sai chủ đề |

---

## Hard fail = 0

- Quá 5 chữ.
- Chữ không đọc được ở 120 px.
- Không có chủ thể rõ.
- Nhồi > 3 cảnh.
- Sai nhân vật / sai chủ đề.
- Nội dung không an toàn.

---

## Quy trình

1. Sinh **3 candidate** từ keyframe mạnh nhất + overlay text.
2. Chấm mù 3 giám khảo, mỗi người 100 điểm.
3. Trung bình 3 judge ≥ 90 mới upload `kind=thumbnail`.
4. Không đạt → sửa text hoặc đổi keyframe, không hạ chuẩn.

### Cách giao chấm (đã có API)

```http
POST /api/v1/blind-gate/tasks
{
  "item_id": "itm_...",
  "artifact_kind": "thumbnail",
  "artifact_seq": 1,
  "narration": "EMPTY KILLER - no crew aboard",
  "must_show": ["capsule", "headline text"],
  "must_not_show": ["watermark"]
}
```

Server tự gán `rubric = THUMBNAIL_RUBRIC@v1` và **ngưỡng 90** (không phải 95).
Payload chấm mù trả thêm `dimension_meaning` + `pass_threshold` để judge biết
5 ô điểm mang nghĩa gì với thumbnail:

| Ô trong DB | Nghĩa với thumbnail | Điểm |
| :-- | :-- | --: |
| `fidelity` | tiêu điểm rõ + vật thể đúng thật | 30 |
| `specificity` | curiosity / conflict | 20 |
| `continuity` | chữ đọc được ở 320 px | 20 |
| `readability` | tương phản chủ thể/nền | 15 |
| `craft` | brand mark + không lỗi mỹ thuật | 15 |

Giữ nguyên 5 cột của bảng điểm (không migrate) — chỉ đổi cách đọc theo rubric.

---

## Checklist trước khi upload

```text
[ ] 1280×720, 16:9
[ ] 3–5 chữ, đọc được ở 120 px
[ ] 1 khuôn mặt hoặc 1 nhân vật nhận ra được
[ ] 1 hành động/xung đột
[ ] nền tối, chủ thể sáng
[ ] không quá 3 cảnh
[ ] đúng nhân vật, đúng palette phim
```
