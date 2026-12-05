# VISUAL PROMPT GUIDE — viết prompt ảnh cho shot

> Đúc kết từ việc đo job ISS (385 shot, 13,7 phút) — video **đúng kỹ thuật nhưng nhìn đơn điệu**.
> Nguyên nhân không phải prompt nào dở, mà là **cả 385 prompt giống nhau về cấu trúc**.
> Cập nhật 2026-12-01.

> **Chuẩn nhìn đã được owner chốt bằng hai clip mẫu** — xem `ops/muse-sop.md` §0c
> (*How WiFi Actually Works* và *How Electricity Works*, Exploded Works). Sáu điều
> phải copy, hai điều không được copy, và checklist tự kiểm nằm ở đó. Guide này chỉ
> nói **cách viết prompt**; §0c nói **ảnh phải trông thế nào**.

## Vì sao video "nhìn ngu" — số đo thật

Job ISS, 385 prompt:

| Chỉ số | Đo được | Nên là |
|---|---|---|
| Cỡ cảnh **wide establishing** | **218 / 385 (57%)** | ≤ 25% |
| Cỡ cảnh medium | 52 (13%) | 30–35% |
| Cỡ cảnh close/insert/macro | 92 (24%) | 40–45% |
| Số kiểu máy quay | 5, và **100% là chuyển động chậm** | ≥ 6 kiểu, có static và cắt nhanh |
| Số "mood" chương | **2** (brightest / darkest) | 4–6 |
| Kiểu shot | **100% scene** | có diagram/quote khi có số |
| Khuôn mặt lộ | **0** | có, ở beat cảm xúc |

Ba con số quyết định cảm giác: **57% wide**, **100% máy quay chậm**, **2 mood**.
Wide shot = nhìn từ xa = không thấy gì = không có cảm xúc. Máy quay chậm ở mọi shot =
không có nhịp. Hai mood cho 13 phút = âm nhạc một điệu.

## Luật 1 — Phân bổ cỡ cảnh (bắt buộc)

Trong mỗi **10 shot liên tiếp**, phải có:

| Cỡ cảnh | Tỉ lệ | Dùng khi |
|---|---|---|
| `wide establishing` | **≤ 2** | mở chương, đổi địa điểm |
| `medium` | 3–4 | có người, có hành động |
| `close detail` | 2–3 | chi tiết quyết định (bàn tay, chốt cửa, màn hình) |
| `insert` / `macro` | 1–2 | nhấn một vật thể nhỏ |
| `overhead` hoặc `low angle` | 0–1 | phá thế bằng phẳng |

**Không có chương nào mở bằng 5 wide liên tiếp.** Đó là lỗi phổ biến nhất.

## Luật 2 — Máy quay phải có nhịp

Xoay vòng, không dùng một kiểu quá 2 lần liên tiếp:

- `static` — đứng yên, dùng cho câu chốt
- `slow push-in` — tăng căng thẳng
- `slow pull-out` — kết thúc một ý
- `handheld drift` — bất an
- `whip pan` / `snap zoom` — sốc, dùng **tối đa 3 lần/video**
- `rack focus` — chuyển từ vật này sang vật kia trong cùng khung

**Ít nhất 20% shot phải `static`.** Nếu mọi thứ đều trôi, không có gì đứng lại để người xem bám vào.

## Luật 3 — Palette theo chương, không theo toàn video

Mỗi chương một palette, và **phải đổi**. Job ISS dùng 2 palette cho 13 phút ⇒ mắt không
phân biệt được chương nào.

| Loại chương | Palette gợi ý |
|---|---|
| Mở / bình thường | trung tính, sáng vừa |
| Nguy hiểm / khủng hoảng | đỏ-cam, tương phản mạnh |
| Giải thích kỹ thuật | xanh lạnh, phẳng, ít bóng |
| Cao trào | tối, một nguồn sáng |
| Kết | ấm, mờ, giảm bão hoà |

Tối thiểu **4 palette** cho video 13 phút.

## Luật 4 — Có người, có mặt

Job ISS: 26/385 shot có người, **0 shot lộ mặt**. Cách này né được lỗi trôi mặt nhưng
đổi lại **13 phút không có ai để nhìn**.

Luật:

- Mỗi chương phải có **ít nhất 2 shot lộ mặt rõ** (khi đã có ảnh nhân vật duyệt)
- Beat cảm xúc (sợ, nhẹ nhõm, tiếc) **bắt buộc** có mặt người
- Beat số liệu/kỹ thuật thì không cần người
- Nếu chưa có ảnh nhân vật duyệt: **không được** vẽ mặt — dùng bóng lưng, bàn tay, phản chiếu

## Luật 5 — Số phải có hình riêng

Với beat có con số lớn (nợ, trọng lượng, tốc độ), dùng `shot_type: diagram` và đặt số vào
`on_screen_text`. Vẽ số thành hình khối, không nhồi vào cảnh hành động.

Job ISS: 0 diagram cho 82 beat toàn số (420 tấn, 28.000 km/h, 161 lần đi bộ ngoài không gian).
Đó là lý do video nghe như sách đọc.

## Luật 6 — Không lặp khuôn

**Cấm** dùng cùng một câu mở đầu cho mọi prompt. Job ISS: 385/385 prompt mở bằng
`"Stylized 3D animated film still, feature-quality render, soft..."`.

Thay vào đó, style đặt **một lần trong style lock**, prompt chỉ tả nội dung:

```
[style lock đã có sẵn]
Chapter palette: cool teal, flat technical light
Shot: close detail — a gloved hand pressing a hatch seal, condensation beading
Camera: static, then rack focus to the pressure gauge behind
Mood: quiet dread
```

## Luật 7 — Mỗi prompt phải trả lời 4 câu

1. **Ai/cái gì** trong khung? (một chủ thể, không phải ba)
2. **Cỡ cảnh** gì?
3. **Máy quay** làm gì?
4. **Cảm xúc** gì? (một từ: căng, tĩnh, lạnh, ấm, ngột)

Thiếu câu 4 là prompt máy móc — đó là lỗi của cả job ISS: 385 prompt đều tả đúng vật thể
nhưng **không prompt nào nói khung hình này làm người xem cảm thấy gì**.

## Mẫu xấu và mẫu tốt

**Xấu** (đúng nhưng chết):
> wide establishing shot. the whole station, calm, sunlit, the leak too small to see from here. Camera: slow pull-out.

**Tốt** (cùng nội dung, có cảm xúc):
> close detail — a hairline crack in a painted panel, sun raking across it so the gap throws a shadow.
> Camera: static, then a slow 3cm push until the crack fills the frame.
> Mood: the thing you cannot unsee.

## Checklist trước khi nộp ảnh

- [ ] Trong 10 shot gần nhất, wide ≤ 2
- [ ] Có ít nhất 1 static trong 10 shot
- [ ] Palette khớp chương hiện tại
- [ ] Beat cảm xúc có mặt người (hoặc bóng người rõ)
- [ ] Beat số liệu có diagram + `on_screen_text`
- [ ] Prompt không mở bằng câu style giống hệt shot trước
- [ ] Mỗi prompt có đủ 4 câu: chủ thể / cỡ cảnh / máy quay / cảm xúc

---

# Chuẩn "hình mang thông tin" — học từ Exploded Works

Đo video **"How Electricity Actually Works"** (Exploded Works · 307.740 view / 7 ngày · 30,4 phút):

| Chỉ số | Exploded Works | Job ISS của mình |
|---|---|---|
| LUFS | −14,18 | −16,16 |
| WPM | 163 | 154 |
| Câu TB | 11,7 từ | ~11 |
| Câu hỏi / 1000 từ | **2,6** | ~24% beat có câu hỏi |
| Shot diagram | **rất nhiều** | **0** |

Nhưng khác biệt thật không nằm ở mấy số đó. Nó nằm ở **mỗi khung hình chứa một thông tin
mà lời không nói lại**:

| Mốc | Lời nói | Hình cho thấy |
|---|---|---|
| 0:45 | *"when that number started to slip"* | bản đồ Texas + **đồng hồ 59.69 Hz** |
| 2:00 | *"the stator, packed with copper bars laid in slots"* | **hình cắt** stator, thấy từng thanh đồng trong rãnh |
| 5:00 | *"two lamps beside it show when the two are swinging together"* | **cận cảnh synchroscope**, nhãn SLOW/FAST, 2 đèn SYNC |

Ba khung đó dạy người xem một thứ họ **không thể nghe ra**. Đó là lý do video "dễ hình dung".

## Ba luật mới (bắt buộc)

### Luật 8 — Dụng cụ thay cho phong cảnh

Khi lời nói đến **một con số, một ngưỡng, một trạng thái**, khung hình phải là **dụng cụ đo
được**: đồng hồ, đèn báo, bảng điều khiển, màn hình đọc số.

> Không dùng: *"the control room, tense"*
> Dùng: *"close-up of a frequency gauge, needle falling past 59.7, red arc marked 59.5"*

### Luật 9 — Hình cắt cho cơ chế

Khi lời nói đến **cách một thứ hoạt động bên trong**, khung hình phải là hình cắt:
`cutaway`, `cross-section`, `exploded view`, `see-through`, `blueprint`.

Job ISS: 0 hình cắt trong 385 shot. Vì thế 13 phút chỉ thấy vỏ ngoài module — người xem
không hiểu cơ chế nào cả, chỉ thấy đồ vật.

### Luật 10 — Số phải nằm trên khung

Số liệu đặt vào `on_screen_text`, hiện như **một phần của thế giới** (nhãn trên máy, số trên
đồng hồ), không phải chữ overlay.

## Thang điểm 100

`GET /api/v1/todos/{item}/visual/rubric` trả `score` + `breakdown`:

| Mục | Điểm | Đạt khi |
|---|---|---|
| **Mang thông tin** | **25** | có diagram, hình cắt, dụng cụ, số trên khung |
| Cỡ cảnh | 20 | wide ≤30%, close/insert ≥25% |
| Nhịp máy quay | 15 | static ≥15%, ≥4 kiểu |
| Người trong khung | 15 | ≥15% shot có người/bàn tay/mặt |
| Palette theo chương | 15 | ≥4 palette (video dài) |
| Không lặp khuôn | 10 | <20% prompt mở giống nhau |

Xếp loại: **A ≥85** · B ≥70 · C ≥55 · D ≥40 · F <40.

Mục "mang thông tin" nặng nhất (25 điểm) vì đó chính là thứ làm video dễ hiểu — và là thứ
job ISS thiếu hoàn toàn.

---

# CHUẨN SẢN XUẤT — áp cho mọi nội dung

Một bộ ngưỡng duy nhất, nằm ở `config/production_standard.yaml`. Mọi video, mọi chủ đề,
phải đạt mới được bật sản xuất.

## Cửa chặn

```
GET  /api/v1/todos/{item}/standard     → chấm job, trả pass + điểm + việc phải sửa
GET  /api/v1/production/standard       → xem chính các ngưỡng đang áp
POST /api/v1/todos/{item}/production   → bật; 409 standard_not_met nếu chưa đạt
```

Tạo job và sửa kịch bản thì **tự do**. Chỉ lúc bật công tắc cho muse vào mới phải đạt —
đó là lúc tiền bắt đầu cháy.

## 16 mục kiểm

| Nhóm | Mục | Ngưỡng | Bắt buộc |
|---|---|---|---|
| Kịch bản | Độ dài | ≥ 1.500 từ | ✅ |
| | Nhịp đọc | 135–190 WPM | |
| | Beat dài nhất | ≤ 70 từ | ✅ |
| | Câu dài nhất | ≤ 26 từ | ✅ |
| | Câu hỏi / 1000 từ | ≤ 7 | ✅ |
| | Tên riêng | ≥ 1 | ✅ |
| | Chữ số / 1000 từ | ≤ 40 | |
| | Câu mở bài rỗng | 0 | ✅ |
| Hình | Tỉ lệ wide | ≤ 30% | ✅ |
| | Tỉ lệ close/insert | ≥ 25% | ✅ |
| | Tỉ lệ đứng yên | ≥ 15% | ✅ |
| | Số palette | ≥ 4 | ✅ |
| | Tỉ lệ diagram | ≥ 10% | ✅ |
| | Tỉ lệ hình cắt | ≥ 8% | ✅ |
| | Tỉ lệ có người | ≥ 15% | ✅ |
| | Số trên khung | ≥ 8% | |
| Điểm | Thang 100 | ≥ 70 | ✅ |

## Job ISS chấm theo chuẩn này

```
pass: False · 36/100 · hạng F
trượt 7 mục bắt buộc:
  câu hỏi/1000 từ   10,0  (cần ≤7)
  tỉ lệ wide        62%   (cần ≤30%)
  tỉ lệ close       2%    (cần ≥25%)
  tỉ lệ đứng yên    10%   (cần ≥15%)
  số palette        2     (cần ≥4)
  tỉ lệ diagram     0%    (cần ≥10%)
  tỉ lệ hình cắt    0%    (cần ≥8%)

Bật job này → 409 standard_not_met
```

Đó là chuẩn. Không phải ý kiến — là 16 con số, và job nào cũng phải qua.
