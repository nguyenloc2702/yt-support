# RETENTION SPEC V1 — mật độ hình, thoại, âm thanh, thumbnail

> Sinh ra từ teardown 2 video tham chiếu ngày 2026-12-05.
> Mục tiêu: video không còn "tĩnh" dù kịch bản đúng. Đây là spec **đo được**,
> không phải cảm tính.

---

## 1. Cut density — luật cứng

```text
1 beat  = 4–6 cut (mặc định 5)
1 cut   = 2,5–3,5 s
Target  = 18–22 cut/phút
```

Thứ tự trong beat:

```text
WIDE → DETAIL → DETAIL → DETAIL → WIDE
```

- WIDE mở: định vị không gian.
- 3 DETAIL: mắt có việc, mỗi cut một thông tin mới.
- WIDE đóng: chuyển beat không bị nhảy.

**Cấm:** 2 cut liền nhau cùng cỡ cảnh + cùng hướng motion.

### Cách đo

```bash
ffmpeg -i final.mp4 -filter:v "select='gt(scene,0.15)',showinfo" -f null - 2>&1 \
  | grep -c 'pts_time:'
```

- `cuts / (duration_sec / 60)` phải nằm trong **18–22**.
- Nếu dưới 18: thiếu cut expansion.
- Nếu trên 24: cắt vụn, khán giả mỏi.

---

## 2. Dialogue pass — luật cứng

- Mỗi **60–90 giây** có một exchange **2–4 dòng**.
- Một giọng hỏi (`voice=character_2`) + một giọng trả lời (`voice=narrator`).
- Giọng hỏi phải hỏi đúng câu khán giả đang nghĩ.
- Giọng trả lời phải mang **thông tin mới**, không nhắc lại narration.

Ví dụ:

```text
Q: Why not just leave it up there?
A: Because it's already falling. About two kilometres a year.
Q: That's slow.
A: Slow enough to ignore for twenty-five years.
```

Không dùng dialogue cho cả phim. Tỷ lệ: **10–20% tổng thời lượng**.

---

## 3. Text card + in-scene lettering

- **Ngân sách card theo độ dài phim (chuẩn mới 2026-12-20):** `max(4, ceil(duration_sec / 20))`
  — 13 phút = **40 card**, pilot 17s = 4 card. (Thay hoàn toàn con số 8–10 card/phim cũ.)
- Mỗi shot tối đa **2 card** (mặc định **1**); mỗi card hiển thị **1.5–4.0s**, **không chồng thời gian**.
- `value` **≤ 4 từ VÀ ≤ 16 ký tự** (vd `first · last`), `label` ≤ 32, `unit` ≤ 8; value không rỗng.
- Mỗi card **≤ 4 chữ** ở dòng value.
- Chỉ dùng cho: mốc thời gian, con số không thể nói bằng hình, địa danh.
- Chữ nằm trong cảnh (giấy tờ, biển hiệu, nhãn) phải khai:
  `in-scene lettering: "FORM S-1"`.
- Keyframe vẫn **không được** có chữ rác do model tự bịa.
- Chữ chủ đích được thêm ở **overlay layer** sau, không hard-fail keyframe.

### Gate

- Mỗi card phải đọc được ở 120 px chiều rộng. (Callout strict 2026-12-20: value ≤16 ký tự,
  font sàn 0.85× ≈ 3.5% chiều cao khung, không nới box — card mới tự đạt ngưỡng này;
  card cũ dài bị co tối đa 15% rồi truncate `…`, không tràn.)
- Không quá 2 font/trim.
- Không đặt chữ lên vùng rối.

---

## 4. Visual props / diagram

- Mỗi **60–90 giây** có ít nhất một vật thể giải thích:
  tờ giấy, sơ đồ, bản đồ, thước đo, mô hình.
- 3–5 nhãn trên hình, không nhồi.
- Mỗi chương có 1 phép so sánh cụ thể.

---

## 5. Audio

| Thông số | Target | Đo bằng |
|---|---:|---|
| Integrated | −14,0 ± 0,5 LUFS | `loudnorm` |
| True peak | ≤ −1,0 dBTP | `loudnorm` |
| LRA | ≤ 2,5 LU | `loudnorm` |
| BGM bed | −28 đến −30 LUFS | `_mix_bgm_bed` |
| SFX | 6–12/phút, −15 dB | đếm cue |
| WPM | 165–180 | words / phút |
| Voice role | narrator + character_2 | field `voice` |

---

## 6. Thumbnail

- 16:9, 1280×720.
- 3–5 chữ, đọc được ở 120 px.
- 1 khuôn mặt/nhân vật nhận ra được.
- 1 hành động hoặc xung đột phi lý.
- Tương phản cao, nền tối, chủ thể sáng.
- 3 candidate, blind gate **≥ 90/100**.

---

## 7. Hook 30 giây đầu

Phải có đủ 3 thứ:

1. **Một con số cụ thể** (ngày, tiền, thời gian, kích thước).
2. **Một mâu thuẫn** (5 năm vs 1 tháng; 1 tỷ đô bị từ chối).
3. **Một câu hỏi hoặc một câu thoại** mở loop.

Không mở bằng bối cảnh chung, thời tiết, hoặc "từ lâu rồi".

---

## 8. Gate tự động (đề xuất)

| Kiểm tra | Fail nếu |
|---|---|
| cut/phút | < 18 hoặc > 24 |
| shot TB | > 3,5 s |
| dialogue | 0 exchange trong 3 phút |
| text card | > 10 hoặc card > 4 chữ |
| loudness | ngoài −14 ± 1 LUFS |
| LRA | > 3,0 LU |
| thumbnail | thiếu hoặc < 90 |
| hook 30s | thiếu số / mâu thuẫn / câu hỏi |

Không đạt → không assemble.
