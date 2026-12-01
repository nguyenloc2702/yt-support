# VISUAL PROMPT GUIDE — viết prompt ảnh cho shot

> Đúc kết từ việc đo job ISS (385 shot, 13,7 phút) — video **đúng kỹ thuật nhưng nhìn đơn điệu**.
> Nguyên nhân không phải prompt nào dở, mà là **cả 385 prompt giống nhau về cấu trúc**.
> Cập nhật 2026-12-01.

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
