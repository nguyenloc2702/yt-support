# RUBRIC 100 — chấm mù artefact vs narration

> Mục tiêu: 92/100 = 9,2/10 mới pass.
> Chấm nội dung là chính; style chấm theo `style_profile` của show — lệch chất liệu rõ
> (photoreal/NASA/raw footage thay vì matte stylized) → `continuity ≤ 12`, ghi rõ evidence.

---

## Đầu vào được phép xem

- `narration` của shot
- `must_show` / `must_not_show` (nếu có)
- ảnh/clip artefact
- `style_profile` của show (palette/chất liệu/ánh sáng — để chấm `continuity` và gửi `style_verdict`; KHÔNG phải `visual_prompt`)

## Bị cấm xem

- `visual_prompt`, `prompt_used`
- tên file, model, metadata
- điểm của giám khảo khác
- bất kỳ file hướng dẫn gen ảnh

---

## 5 chiều, tổng 100

### 1. Narrative fidelity — 30 điểm

Ảnh có thể hiện đúng điều câu thoại nói?

| Điểm | Mô tả |
|---:|---|
| 30 | Đủ mọi `must_show`; không có `must_not_show`; không mâu thuẫn. |
| 26–29 | Đủ ý chính; thiếu một chi tiết phụ rất nhỏ. |
| 20–25 | Đúng chủ đề nhưng thiếu một `must_show` quan trọng. |
| 10–19 | Chỉ đúng từ khóa chung; ý chính sai hoặc bị thay bằng ẩn dụ. |
| 0–9 | Sai chủ thể / sai sự kiện / mâu thuẫn trực tiếp. |

### 2. Specificity — 20 điểm

Có ít nhất 2 chi tiết neo cụ thể: con số, tên riêng, vật thể, hành động.

| Điểm | Mô tả |
|---:|---|
| 20 | Có ≥2 neo rõ, đúng. |
| 16–19 | Có 2 neo, một neo mờ. |
| 10–15 | Chỉ có 1 neo. |
| 1–9 | Không có neo cụ thể, chỉ là không khí chung. |
| 0 | Không có gì để bám. |

### 3. Continuity — 20 điểm

Đúng nhân vật, đúng thế giới, đúng palette, đúng tỷ lệ, đúng thời kỳ.

| Điểm | Mô tả |
|---:|---|
| 20 | Không lệch gì. |
| 16–19 | Lệch nhẹ về ánh sáng/tỷ lệ, không ảnh hưởng hiểu. |
| 10–15 | Lệch rõ một yếu tố (sai module, sai thời kỳ, sai trang phục). |
| 1–9 | Sai nhân vật / sai bối cảnh / sai phim. |
| 0 | Không cùng thế giới. |

### 4. Readability — 15 điểm

Nhìn 1,5 giây có hiểu ảnh đang nói gì không?

| Điểm | Mô tả |
|---:|---|
| 15 | Hiểu ngay, không cần giải thích. |
| 12–14 | Hiểu sau 1–2 giây. |
| 8–11 | Phải nhìn lâu, chủ thể mờ/nhỏ. |
| 1–7 | Không hiểu, phải đọc prompt mới hiểu. |
| 0 | Rối, không có chủ thể. |

### 5. Craft / physics — 15 điểm

Tay, mặt, chữ, vật thể, ánh sáng, vật lý.

| Điểm | Mô tả |
|---:|---|
| 15 | Sạch, không lỗi. |
| 12–14 | Lỗi nhỏ không ảnh hưởng. |
| 8–11 | Lỗi thấy được (tay, chữ, vật thể lơ lửng). |
| 1–7 | Lỗi nặng, phá hình. |
| 0 | Không dùng được. |

---

## Keyframe vs clip

`must_show` của **keyframe** chỉ chứa thứ một ảnh tĩnh có thể thể hiện.
Chuyển động (ví dụ “22 động cơ cùng phun”) thuộc `must_show` của **clip**, không
được dùng để hard-fail keyframe.

### Clip Animation Gate (BẮT BUỘC — CẤM KEN BURNS)

Clip gửi qua gate **phải có animation thật** của chủ thể, cơ chế hoặc vật lý
giữa đầu – giữa – cuối clip (nhân vật cử động, tàu/vật thể xoay/trôi/tách lớp,
cắt lớp mở rộng, khói/lửa/sóng/ánh sáng động, parallax 3D thật).

- **CẤM tuyệt đối Ken Burns:** lấy ảnh tĩnh (keyframe) rồi chỉ lia máy, zoom,
  pan/tilt mà chủ thể và bối cảnh đứng yên như ảnh chết → **`hard_fail = true`,
  `craft = 0`, tổng 0 điểm ngay lập tức**.
- `evidence` của clip bắt buộc ghi rõ **chủ thể đã dịch chuyển/biến đổi gì**
  từ đầu tới cuối clip.

## Không hard-fail vì thứ không có trong contract

Chỉ hard-fail theo `must_show` / `must_not_show` đã ghi. Không tự thêm yêu cầu
ngoài contract. Ví dụ: headphones không bắt buộc nếu `must_show` không ghi;
“Dragon” phải có silhouette Dragon nếu contract ghi rõ.

## Reference gate — nếu shot có ảnh thật

Khi shot có `kind=reference`, payload chấm mù trả thêm `reference_urls` +
`reality_clause`. **Mở hết ảnh thật TRƯỚC khi cho điểm.** Không mở mà vẫn chấm
là bịa phiếu.

Candidate phải:

- Khớp **silhouette** và tỷ lệ với reference.
- Không thêm bộ phận không có trong reference (cửa sổ, solar panel, hatch, cánh).
- Không đổi chất liệu/vật thể (panel kim loại thành bình gas, capsule thành tên lửa).

Sai silhouette hoặc thêm bộ phận bịa → **hard fail 0**, kể cả ảnh đẹp.

Không có reference mà shot cần vật thể có thật → **không được chấm pass**; trả
`missing_reference`.

### Điểm fidelity (30) giờ chấm theo 2 lớp

| Lớp | Câu hỏi | Điểm |
| :-- | :-- | :-- |
| Khớp lời thoại | Ảnh có đúng thứ thoại đang nói? | 10 |
| Khớp vật thật | Hình khối có giống ảnh trong `reference_urls`? | 20 |

Một capsule bịa đẹp nhưng sai hình khối thật: tối đa **10/30** fidelity →
không thể đạt 95. Đây là chủ ý: **đúng vật thật quan trọng hơn đẹp**.

Ví dụ đã đo (2026-12-05, keyframe 1 pilot ISS): prompt ghi "Dragon Crew
capsule" nhưng ảnh ra là nón nhọn liền khối + cửa sổ chữ nhật lớn + thùng
tán rivet. Crew Dragon thật có nón cụt, cửa sổ nhỏ bên hông, trunk có nửa tấm
solar. Judge cũ cho 97–99 vì chỉ so với chữ trong thoại. Đúng phải là hard fail.

---

## Hard fail — 0 điểm ngay

- Thiếu bất kỳ `must_show`.
- Có bất kỳ `must_not_show`.
- Mâu thuẫn trực tiếp (thoại “empty” mà có người; “higher” mà mũi tên xuống).
- Chữ/watermark ngoài `on_screen_text`.
- Sai nhân vật / sai nhận dạng.
- Nội dung không an toàn.
- **Clip chỉ lia máy/zoom (Ken Burns) trên ảnh tĩnh, không có animation chủ thể thật.**

---

## Cách ghi điểm

Mỗi dòng:

```csv
shot,fidelity,specificity,continuity,readability,craft,total,verdict,evidence
```

`total = fidelity + specificity + continuity + readability + craft`

`verdict`:
- `pass` nếu total ≥ 92
- `weak` nếu 77–91
- `fail` nếu < 77

`evidence`: 1 câu nêu **cái nhìn thấy** đối chiếu với **cụm từ trong thoại**. Không viết “đẹp”, “ổn”, “không khớp” chung chung.

`fix_instruction` (**bắt buộc khi `total < 92` hoặc `hard_fail = true`**): 1 câu chỉ rõ lỗi cần sửa và hướng sửa cho muse gen lại (áp dụng cho cả **keyframe** lẫn **clip**). Server tự gửi các phiếu dưới chuẩn này vào `shot.last_gate_feedback` ở lượt `work/next` kế tiếp.

---

## Style gate v2 (2026-12-20)

- Mỗi phiếu keyframe/clip **bắt buộc** gửi `style_verdict` ∈ `{matte, photoreal-leaning, unclear}`.
- `style_verdict = photoreal-leaning` → server tự clamp `continuity ≤ 12` và chặn trần
  tổng ≤ 91 (không hard_fail, không bao giờ pass xanh). Tổng < 92 → phải kèm
  `fix_instruction` để regen.
- Clip: so `style_profile` của show TRƯỚC, keyframe chỉ là tham chiếu thứ cấp.

## Calibration (2026-12-20)

- Bộ chuẩn: **12 anchor** (8 pass 92–96 + 2 photoreal-leaning 86–88 + 2 hard_fail 0).
- Judge cần chấm đủ **10 mẫu** (`ANCHOR_MIN = 10`) mới được tính bias.
- Định kỳ: quá **40 phiếu** kể từ lần chấm anchor gần nhất → chấm lại 3 anchor (≥1 fail/hard_fail).
- Bias (trung bình điểm bạn − điểm chuẩn) được trừ vào điểm final (blind gate + final QC).
- Sai lệch cho phép: **≤ 5 điểm/ảnh** so với điểm chuẩn; không có ảnh nào lệch > 10 điểm.
- Không đạt → không được chấm job thật.
