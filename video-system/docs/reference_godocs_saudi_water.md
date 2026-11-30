# Reference profile — GoDocs "How a Country With Zero Rivers Drinks Water"

Hồ sơ đo thật của video tham chiếu, dùng làm **barem chấm** cho kịch bản audio + prompt sinh shot.
Đo ngày 2026-11-26 bằng ffmpeg (scene detect, ebur128, signalstats, RMS envelope).

## 1. Nhận diện

| Trường | Giá trị |
|---|---|
| URL | https://www.youtube.com/watch?v=fRQL6LEjwFg |
| Kênh | GoDocs |
| Thời lượng | 573,0 s (9:33) |
| Lượt xem / like / comment | 8.090.000 · 15.619 · 883 |
| Ngày đăng | 2026-10-11 |
| Ngôn ngữ | en · **không có phụ đề tải được** (YouTube trả 429) → WPM của video này **chưa đo**, xem §6 |

### Cấu trúc chương (lấy từ chapter marker của YouTube)

| # | Tên | Thời gian | Dài | Vai trò |
|---|---|---|---|---|
| 1 | A desert without water | 0:00–1:04 | 64 s | Hook |
| 2 | The ancient water experiment | 1:04–2:52 | 108 s | Setup / twist |
| 3 | Engineering the ocean | 2:52–5:28 | 156 s | Escalation (dài nhất) |
| 4 | Pumping water uphill | 5:28–7:07 | 99 s | Villain (hidden cost) |
| 5 | A fragile future | 7:07–9:33 | 146 s | Payoff + CTA |

## 2. Âm thanh

| Chỉ số | Đo được | Ghi chú |
|---|---|---|
| Loudness tích hợp | **−15,07 LUFS** | YouTube normalize −14, đây là mức "master đúng" |
| True peak | **+0,04 dBTP** | master rất hot, gần như không headroom |
| LRA | **4,30 LU** | rộng hơn narration thường (2,8) — có nhạc lên xuống |
| Tỉ lệ lặng | **8,9%** (median-12 dBFS) | 83 khoảng ≥0,25 s |
| Khoảng lặng trung vị | **0,53 s** | |
| Khoảng lặng ≥0,6 s | **26** = 2,7 lần/phút | |
| Khoảng lặng dài nhất | **10,17 s** | đúng chỗ chuyển chương — có nhạc, không có tiếng |

Loudness gần như **phẳng tuyệt đối** giữa 5 chương: −15,1 / −15,2 / −15,0 / −14,2 / −15,6.
Chênh 1,4 dB trên 9,5 phút. Đây là chủ ý, không phải ngẫu nhiên.

## 3. Nhịp hình

| Chỉ số | Đo được |
|---|---|
| Tổng shot | **281** |
| Cut rate | **29,4 cuts/phút** |
| Shot trung bình | **2,04 s** |
| Shot trung vị | **1,54 s** |
| P10 / P90 | 0,93 s / 3,77 s |
| Shot < 2 s | **73%** (204/281) |
| Shot > 8 s | 1% (4 shot, dài nhất 10,7 s ở 7:27 — khúc kết) |

### Nhịp theo chương

| Chương | cuts/phút | shot TB | LUFS | Độ sáng Y | Bão hoà | Hue |
|---|---|---|---|---|---|---|
| 1 Hook — desert | 30,9 | 1,94 | −15,1 | **154** | **25,3** | 157 (hổ phách) |
| 2 Ancient experiment | 31,1 | 1,93 | −15,2 | 114 | 17,0 | 139 |
| 3 Engineering ocean | **33,5** | **1,79** | −15,0 | 96 | **11,0** | **215 (xanh biển)** |
| 4 Pumping uphill | 27,9 | 2,15 | −14,2 | 114 | 16,5 | 164 |
| 5 Fragile future | 25,5 | 2,35 | −15,6 | 113 | 14,9 | 190 |

Ba quy luật đọc ra được:

1. **Hook sáng và bão hoà nhất toàn video** (Y 154 / SAT 25,3) — cát vàng cháy nắng, tương phản mạnh để giữ mắt trong 60 giây đầu.
2. **Chương kỹ thuật tối và lạnh nhất** (Y 96 / SAT 11 / hue 215) — cắt sang xanh biển khi nói về desalination. Bảng màu **đổi theo chương**, không đổi ngẫu nhiên.
3. **Nhịp gần như không đổi**: 25,5–33,5 cuts/phút. Không có chương nào "thở". Nhanh nhất lại là chương kỹ thuật, không phải hook.

## 4. Ngôn ngữ hình ảnh

- **Ảnh minh hoạ AI bán tả thực**, không phải stock footage, không phải motion graphic dựng sẵn.
- **Một nhân vật người lặp lại** (người đàn ông thobe + keffiyeh) — dùng làm mỏ neo cảm xúc, không phải stick figure.
- **Ẩn dụ là đơn vị hình ảnh chính**: cây tiền mọc giữa sa mạc, vòi nước nhỏ giọt vào cốc, sân cung điện ngập nước, đất nứt, giàn khoan phun nước, bóng pumpjack lúc hoàng hôn.
- Không có người dẫn chương trình trên hình. Không HUD, không lower-third, không text overlay dạng đồ hoạ — chỉ có chữ **nằm trong cảnh** (biển "No Fishing").
- Composition: wide/cinematic, chủ thể giữa khung, hậu cảnh có chiều sâu, ánh sáng khối.

## 5. Cấu trúc kịch bản (đọc từ description — chính chủ viết)

```
Hook      : nghịch lý "nghìn tỷ đô dầu, 0 con sông" + câu hỏi
            "làm sao nền văn minh này sống nổi ở 50°C?"
Body      : 5 beat leo thang, mỗi beat = 1 chương
            1. aquifer thời băng hà bị hút cạn
            2. cú lừa lúa mì 1980s → cạn nước
            3. Ras Al-Khair + desalination
            4. cái giá ẩn: đốt núi dầu, bơm nước lên dốc hàng trăm dặm
            5. đánh cược: cloud seeding, Neom, lưới điện mặt trời
Payoff    : câu hỏi tu từ đóng vòng
            "có tiền và công nghệ có thắng được quy luật tự nhiên?"
CTA       : "Would you trust your survival to a machine in the middle of the dunes?"
```

Đặc điểm tu từ: **mọi con số đều được quy đổi sang quy mô con người** (dặm → "hàng trăm dặm lên dốc",
tiền → "núi dầu mỗi ngày"), **mỗi chương là một câu hỏi cần trả lời** (chapter title nào cũng là
câu hỏi hoặc mệnh đề gây tò mò), và **kết bằng câu hỏi trực diện người xem**, không phải tóm tắt.

## 6. Phần chưa đo được

WPM / độ dài câu / mật độ số liệu của video này **chưa đo được** vì YouTube chặn tải phụ đề
(HTTP 429 sau 4 lần thử, cả vtt/srt/json3). Các chỉ số đó sẽ đo được ngay khi có transcript.
Ước lượng từ thời gian nói (91,1% × 573 s = 522 s) và mật độ thông tin: **150–170 WPM**.
Không dùng con số này để chấm điểm — chỉ để tham khảo.

## 7. Barem chấm kịch bản audio (dùng khi nhận script)

Thang 100. Mỗi mục có ngưỡng pass riêng; fail 1 mục trọng số ≥20 thì tổng không được tính là đạt.

| # | Tiêu chí | Trọng số | Pass | Căn cứ |
|---|---|---|---|---|
| 1 | Hook: nghịch lý + câu hỏi trong 60 s đầu | 15 | có cả 2, không mở bằng "Today we…" | ch.1 = 64 s |
| 2 | Tỉ lệ câu ≤6 từ | 10 | ≥50% | luật nội bộ + nhịp ref |
| 3 | Quy đổi số liệu sang quy mô người | 10 | 100% số lớn có quy đổi cùng shot | ref làm đúng 100% |
| 4 | Cấu trúc chương | 10 | 4–5 chương, mỗi title là câu hỏi, chương cuối trả lời hook | ref: 5 chương |
| 5 | Open loop + payoff | 10 | ≥2 loop, mỗi loop có payoff đúng chương | ref: aquifer + wheat |
| 6 | Ẩn dụ hình ảnh hoá được | 10 | ≥1 ẩn dụ/chương, và **vẽ ra được** (vật thể đời thường) | money tree, faucet |
| 7 | Nhịp đọc | 10 | 150–170 WPM tổng, effective 170–195 | ref ước 150–170 |
| 8 | Ngân sách lặng | 10 | 7–10% thời lượng, ≥0,8 s ở mỗi chuyển chương | ref 8,9% |
| 9 | Kết bài | 10 | câu hỏi trực diện người xem, không tóm tắt | ref CTA |
| 10 | Không sáo rỗng | 5 | 0 câu đệm kiểu "in this video we will explore" | ref không có |

## 8. Barem chấm prompt sinh shot (vibe match)

| # | Tiêu chí | Trọng số | Pass | Hiện trạng pipeline |
|---|---|---|---|---|
| 1 | Cut rate | **25** | 20–30 cuts/phút | ❌ 12–18 s/shot → **3,3–5 cuts/phút** |
| 2 | Shot trung bình | **20** | 1,8–2,4 s | ❌ 12–18 s |
| 3 | Nhân vật nhất quán | 15 | 1 nhân vật lặp lại có nhận diện | ✅ có character sheet |
| 4 | Bảng màu theo chương | 10 | đổi hue theo chủ đề chương | ⚠️ chỉ có 3 accent cố định |
| 5 | Ẩn dụ hình ảnh | 10 | mỗi chương ≥1 cảnh ẩn dụ | ✅ có trường metaphor |
| 6 | Không HUD / text đồ hoạ | 10 | chỉ chữ nằm trong cảnh | ❌ on_screen_text 4 từ burn vào frame |
| 7 | Độ sáng/bão hoà theo hành trình | 10 | hook sáng nhất, chương kỹ thuật lạnh nhất | ❌ không điều khiển |

## 9. Kết luận vibe

**Âm thanh: gần đúng.** Sau khi chỉnh 2026-11-25 (master −14, gap 0,5 s, beat 0,8 s), pipeline ra
−13,98 LUFS / lặng ~8% → trùng khớp ref (−15,07 / 8,9%). Lệch còn lại: ref TP +0,04 và LRA 4,30;
pipeline TP −1,0 / LRA ~2,8 → ta an toàn hơn nhưng kém "nở" hơn.

**Hình: lệch hệ thống, không phải lệch tham số.** Ba khác biệt gốc:

1. **Nhịp**: 2,04 s/shot so với 12–18 s/shot → video ta có ~7× ít sự kiện thị giác hơn.
2. **Nhân vật**: stick figure da đào so với người minh hoạ có giải phẫu → khác sắc thái cảm xúc
   (explainer vs documentary).
3. **Chữ**: ta burn `on_screen_text` 4 từ vào frame; ref **không có** text đồ hoạ, chỉ chữ trong cảnh.

Muốn ra vibe ref thì phải đổi **luật độ dài shot** trong `script_generator_en.py` (LENGTH LAW
30–45 từ = 12–18 s) — đây là thay đổi kiến trúc, không phải chỉnh config.
