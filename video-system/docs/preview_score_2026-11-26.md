# CHẤM BẢN PREVIEW 76 GIÂY — ISS v6
**Ngày:** 2026-11-26 · **Item:** `itm_d4ef726e5a79` · **Phạm vi:** shot 1–34 (0,0 → 75,9 s)

---

> **ĐÍNH CHÍNH (22:40 cùng ngày):** Phần 1 dưới đây chấm trên **34 ảnh tôi tự gen**, vì tôi chỉ
> kiểm tra bảng `shots` và thấy 0 keyframe. Sai. Job **có 54 clip video thật** nằm ở bảng
> `todo_videos` (`items/itm_d4ef726e5a79/videos/seq_0001..0056.mp4`, thiếu shot 38 và 44).
> Bản chấm đúng là **Phần 2** ở cuối tài liệu này — 120,5 giây, 56 shot, điểm **89**.

## 0. Một chuyện phải nói trước

Trên bảng `shots` **không có ảnh nào để "pull" về**. Kiểm tra DB production:

```
SELECT status, COUNT(*), SUM(keyframe_asset_id IS NOT NULL)
FROM shots WHERE item_id='itm_d4ef726e5a79' GROUP BY status;
→ pending: 385 shot, 0 keyframe
```

Đúng như Phụ lục D của tài liệu v6 đã ghi: *"0 shot đã gen. Toàn bộ tài liệu này là trên giấy."*
Nên tôi **tự gen 34 keyframe** (shot 1–34, model `openai/gpt-image-2.5` — đúng model pipeline
dùng) rồi ghép với **audio master thật đang nằm trên production** (`audio_en.wav`, 820,88 s).
Không sửa một chữ nào trong prompt, không sửa timing.

---

## 1. Số đo được (không phải cảm nhận)

| Chỉ số | Bản preview | Chuẩn tham chiếu | Kết luận |
|---|---|---|---|
| Số shot / thời lượng | 34 shot / 75,9 s | 281 shot / 9:34 | — |
| **Cut rate** | **26,9 cuts/phút** | 20–30 | ✅ đúng band |
| **Shot trung bình** | **2,23 s** (median 2,22) | 1,8–2,4 s | ✅ đúng band |
| Phân bố độ dài | 5 shot 1,5–2 s · 23 shot 2–2,5 s · 6 shot 2,5–3 s | — | ✅ không có shot nào >3 s |
| Loudness | −14,7 LUFS | −14 / ref −15,07 | ✅ |
| LRA | 3,0 LU | ref 4,30 | ⚠️ kém "nở" hơn ref |
| Độ sáng trung bình khung | 0,287 (0,109–0,470) | hook sáng nhất | ✅ |
| Bão hoà trung bình | 0,73 | "high saturation" | ✅ |

So với v5 (76 shot / 11,1 s / **5,4 cuts/phút**), đây là chỗ sửa được nhiều nhất — và nó đã sửa xong.

---

## 2. Chấm theo barem §8 (vibe match, thang 100)

| # | Tiêu chí | Trọng số | Điểm | Ghi chú |
|---|---|---|---|---|
| 1 | Cut rate | 25 | **25** | 26,9 cuts/phút |
| 2 | Shot trung bình | 20 | **20** | 2,23 s |
| 3 | Nhân vật nhất quán | 15 | **4** | ❌ shot nào cũng một người khác |
| 4 | Bảng màu theo chương | 10 | **8** | ch.1 ấm/đỏ rất đều, nhưng sunset tràn cả cảnh không gian |
| 5 | Ẩn dụ hình ảnh | 10 | **8** | thuyền ngoài biển, bảng chiều cao, clipboard — đọc được |
| 6 | Không HUD / text đồ hoạ | 10 | **7** | 2 thẻ chữ / 76 s, chữ sạch, ref là 0 |
| 7 | Độ sáng theo hành trình | 10 | **8** | hook sáng nhất ✅, nhưng 2 shot tối bết (014, 016) |
| | **TỔNG** | 100 | **80** | |

**Giấy: 95. Thực tế: 80.** Khoảng cách 15 điểm nằm gần hết ở mục 3 — thứ mà bảng tính không
nhìn thấy, chỉ nhìn ảnh mới thấy.

### Điểm mù của barem (tôi chấm thêm, ngoài thang)

| Tiêu chí | Điểm | Bằng chứng |
|---|---|---|
| **Prompt adherence** | **5/10** | 7/34 shot (21%) có chi tiết sai hoặc tự bịa |

---

## 3. Cái gì tốt

- **Nhịp đã đúng chuẩn.** 2,23 s/shot, cắt cứng, không shot nào lố 3 s. Xem liền 76 s thấy
  "chạy" đúng kiểu clip mẫu, không còn cảm giác slideshow.
- **Chất 3D nhất quán.** 34/34 shot cùng một ngôn ngữ: khối mềm, bề mặt mờ, viền sáng thể tích.
  Không lẫn 2D, không lẫn photoreal.
- **Ánh sáng kể chuyện.** Đỏ báo động ở mạch đầu, vàng ấm ở cảnh người, xanh đen ở cảnh biển đêm.
  Shot 006 (module Nga nứt) và shot 019b (thuyền nhìn trạm cháy) là 2 khung mạnh nhất.
- **Chữ trên hình sạch.** "JUNE 5, 2026" và "2031" đặt giữa, giãn chữ, không viền — không giống HUD.

## 4. Cái gì hỏng

**a) Nhân vật không phải một người (nặng nhất).**
"THE FIGURE" xuất hiện ở ~6 shot và là 6 người khác nhau: đàn ông trưởng thành nhìn từ sau (001),
ông già râu trắng + cô gái + cậu bé (004), hai người đàn ông cưa kim loại (008), người phụ nữ
(023), đứa trẻ (032), ba đứa trẻ trên thuyền (019 gốc). Prompt có mô tả nhân vật nhưng **không
có ảnh tham chiếu** — character sheet chưa được gen, nên model tự chế mỗi lần.

**b) 3 shot bịa hẳn chủ đề (9%).**

| Shot | Prompt | Model ra cái gì |
|---|---|---|
| 019 | "a small boat below, three tiny figures standing, one pointing up" | **thuyền rồng thần thoại Ấn Độ, khỉ Hanuman, cả một khung trời fantasy** |
| 021 | "the station at dawn, solar arrays spread" | **trang trại điện mặt trời trên mặt đất, có nhà, có tuyết** |
| 032 | "a cupola window, a coffee pouch drifting past" | cảnh đúng, nhưng **thêm một đứa trẻ** không có trong prompt |

Nguyên nhân không phải model dở — mà **prompt thiếu neo**. Câu "a small boat below" không nói
"below" là below cái gì, model tự điền bằng thứ nó thấy hợp lý nhất.

**c) Lặp hình.** 020, 025, 028, 029 = 4 shot biển hoàng hôn gần giống nhau trong 76 s.

---

## 5. Sửa được không — thử rồi, được

Thêm đúng **một câu neo** vào cuối prompt:

> *"ANCHOR: this is the International Space Station in low Earth orbit, 400 km up, year 2026.
> Only astronauts in grey-blue jumpsuits may appear. No mythological figures, no fantasy vessels,
> no buildings on the ground, no children."*

Kết quả: 021 và 032 ra đúng ngay lần đầu. 019 vẫn sai (vì prompt gốc vẫn nói "a small boat below"
— model đặt cái thuyền trong không gian). Viết lại 019 rõ mặt đất:

> *"medium shot, camera at water level. night Pacific ocean, black water, a small wooden fishing
> boat with three tiny figures standing in it, one pointing up at a burning fireball streaking
> across the sky, the station breaking apart high above."*

→ ra đúng hệt ý (ảnh `kf_fix/019b.png`). **Tỉ lệ đúng: 31/34 → 34/34.**

Với 3 shot đã sửa, điểm vibe lên **83/100**, adherence **8/10**.

---

## 6. Kết luận

| Bản | Vibe (§8) | Adherence | Nhận xét |
|---|---|---|---|
| v5 (giấy) | 33 | — | 76 shot, 11,1 s/shot |
| v6 (giấy) | 95 | — | đúng trên giấy, chưa có ảnh nào |
| **v6 preview (prompt gốc)** | **80** | 5/10 | nhịp đúng, nhân vật loạn |
| **v6 preview (3 shot sửa)** | **83** | 8/10 | xem được, gần mức giao hàng |

**Xem 76 s này thì thấy ổn — nhưng chưa phải "hay".** Cái làm nó chưa hay không phải nhịp (nhịp
đã đúng), mà là **mỗi lần cắt sang người mới thì người đó lại là người khác**. Đó là thứ duy nhất
còn chặn giữa 83 và 92.

### Việc phải làm trước khi chạy 385

1. **Gen character sheet cho THE FIGURE** (1 ảnh, dùng image-to-image cho mọi shot có nhân vật) —
   ăn 15 điểm mục 3, là việc đắt giá nhất.
2. **Thêm câu ANCHOR vào đầu mọi prompt** — sửa 1 dòng trong `expand.py`, hết bịa chủ đề.
3. **Rà 34 prompt có "below / above / it / them"** không có chủ ngữ rõ — viết lại cho rõ mặt đất.
4. Cân nhắc bỏ 2 thẻ chữ còn lại (ref = 0 thẻ).

---

## 7. File

| File | Nội dung |
|---|---|
| `_preview/preview_v6.mp4` | 76 s, prompt gốc (có 3 shot sai) — bản để so |
| `_preview/preview_v6_fixed.mp4` | 76 s, 3 shot đã sửa — bản để xem |
| `_preview/kf/001–034.png` | 34 keyframe gốc, 1536×1024 |
| `_preview/kf_fix/` | 019b, 021, 032 bản sửa |
| `_preview/gen.py`, `gen_gpt.py`, `reroll.py`, `assemble.py` | script tái lập được |

---

# PHẦN 2 — BẢN THẬT: 54 CLIP VIDEO TRÊN JOB
**22:45 · 2026-11-26** · `todo_videos` · 56 shot · 120,5 s

## 2.0 Tôi đã sai ở đâu

Tôi query bảng `shots` (nơi pipeline mới ghi `keyframe_asset_id`), thấy 385 `pending` / 0 keyframe
rồi kết luận "không có gì để pull". Nhưng job này đi đường **import-package**: clip nằm ở bảng
`todo_videos`, không phải `shots`. Thực tế:

```
SELECT COUNT(*) FROM todo_videos WHERE item_id='itm_d4ef726e5a79';  → 54
tổng thời lượng clip: 117,44 s · dung lượng: 29 MB · 1248×704 và 1152×768 · 24 fps
thiếu: shot 38 và shot 44
```

Đã tải hết 54 clip về, đặt đúng mốc thời gian của từng shot theo DB, ghép với audio master.
2 shot thiếu được điền bằng still gen thêm (đánh dấu rõ, không giả làm clip).

## 2.1 Số đo

| Chỉ số | Bản thật | Chuẩn ref | |
|---|---|---|---|
| Shot / thời lượng | 56 / 120,5 s | 281 / 9:34 | |
| **Cut rate** | **27,8 cuts/phút** | 20–30 | ✅ |
| **Shot trung bình** | **2,16 s** | 1,8–2,4 s | ✅ |
| Lệch nhịp clip vs slot | trung bình **0,7%**, không clip nào lệch >10% | | ✅ |
| Loudness / LRA | −14,7 LUFS / 3,0 LU | −15,07 / 4,30 | ✅ / ⚠️ |
| Độ sáng khung | 0,327 (0,128–0,628), σ 0,097 | hook sáng nhất | ✅ |
| Bão hoà | 0,60 (0,33–0,88) | high saturation | ✅ |
| Khung ám ấm | 50/54 (93%) | palette ch.1 ấm | ✅ |

Con số "lệch nhịp 0,7%" là điểm quan trọng: **clip đã được gen đúng độ dài từng shot**, không
phải cắt bừa rồi kéo giãn. Nên bản ghép gần như 1:1 với timeline audio.

## 2.2 Chấm lại barem §8

| # | Tiêu chí | Trọng số | Điểm | Ghi chú |
|---|---|---|---|---|
| 1 | Cut rate | 25 | **25** | 27,8 |
| 2 | Shot trung bình | 20 | **20** | 2,16 s |
| 3 | Nhân vật nhất quán | 15 | **10** | đồng phục xám-xanh + sọc cam rất nhất quán (shot 1, 12, 23, 37, 50); nhưng shot 49 lạc hẳn |
| 4 | Bảng màu theo chương | 10 | **8** | 93% khung ám ấm; 4 shot trôi sang cam hoàng hôn |
| 5 | Ẩn dụ hình ảnh | 10 | **9** | thuyền ngư dân, bảng chiều cao, sổ tay, trạm "bay sát đường cao tốc" |
| 6 | Không HUD / text đồ hoạ | 10 | **8** | 2 thẻ chữ / 120 s, không chữ nào burn vào cảnh |
| 7 | Sáng/tối theo hành trình | 10 | **9** | mở bằng đỏ bão hoà, xuống tối dần |
| | **TỔNG** | 100 | **89** | |

**Prompt adherence (ngoài thang): 8/10 — 52/54 shot đúng chủ đề.**

## 2.3 Hai shot hỏng (3,7%)

| Shot | Prompt | Clip ra |
|---|---|---|
| **49** | "three figures floating through a hatch, bags on their shoulders" | **ba đứa trẻ**, một đứa **da xanh**, áo phao — như phim khác |
| **52** | "the station skimming low over a lit highway at dusk" | **tàu bay steampunk** trên đường cao tốc có ô tô — đúng chữ nhưng sai thế giới |

Shot 52 là lỗi đọc chữ theo nghĩa đen: prompt viết "trạm bay sát đường cao tốc" như một phép so
sánh, model vẽ ra một con tàu thật. Shot 49 thì model tự đổi ba phi hành gia thành ba đứa trẻ.

## 2.4 So sánh 3 bản

| Bản | Vibe (§8) | Adherence | Nhận xét |
|---|---|---|---|
| 34 ảnh tôi gen (Phần 1) | 80 | 5/10 | nhịp đúng, nhân vật loạn, 3 shot bịa |
| **54 clip thật trên job** | **89** | **8/10** | nhịp đúng, đồng phục nhất quán, 2 shot lạc |
| Trần lý thuyết | 95 | 10/10 | |

## 2.5 Còn 11 điểm nằm ở đâu

1. **Shot 49 + 52 phải gen lại** (2 clip) — ăn ngay ~4 điểm adherence.
2. **THE FIGURE chưa có face sheet.** Đồng phục đúng nhưng mặt/máu tóc đổi giữa các shot. Gen 1
   ảnh tham chiếu rồi image-to-image là ăn 5 điểm mục 3.
3. **4 shot trôi palette** (hoàng hôn cam ở cảnh không gian) — thêm 1 câu chặn "no sunset gradient
   in space shots" là ăn 2 điểm mục 4.
4. **LRA 3,0 vs ref 4,30** — master của ta nén hơn, nghe "phẳng" hơn ref một chút.

## 2.6 Kết luận

**Bản thật 89/100, xem 2 phút thấy được.** Nhịp đúng chuẩn, đồng phục và palette giữ được, ẩn dụ
đọc ra được. Hai clip lỗi (49, 52) là lỗi prompt chứ không phải lỗi hệ thống — sửa 2 dòng là xong.
Khác biệt lớn nhất so với bản ảnh tôi gen: **có chuyển động thật trong khung** (tay với, người
trôi, camera drift), thứ mà ảnh tĩnh không giả được.

Việc còn lại trước khi chạy 329 shot tiếp (385 − 56): gen lại 49 + 52, và làm face sheet cho THE FIGURE.
