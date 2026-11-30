# Chấm `iss-deorbit-script.md` (v5) so với reference GoDocs

**Ngày chấm:** 2026-11-26
**Bản chấm:** v5 do 2 agent Muse viết, tự chấm 9,0/10
**Reference:** https://www.youtube.com/watch?v=fRQL6LEjwFg — GoDocs "How a Country With Zero Rivers Drinks Water"
**Barem dùng:** `video-system/docs/reference_godocs_saudi_water.md` §7 (audio) + §8 (vibe shot)

---

## 0. Kết luận trước, giải thích sau

| Lăng kính | Điểm | Nghĩa |
|---|---|---|
| **Là tài liệu sản xuất** (fact-check, prompt, motion map, reuse) | **9,0 / 10** | Đúng như Muse chấm. Đây là spec tốt hơn 95% script cùng loại. |
| **Là audio script so với reference** | **62 / 100** | Giọng văn đúng, nhưng mất 3 đặc trưng tu từ cốt lõi của ref. |
| **Là prompt sinh shot so với vibe ref** | **33 / 100** | Sai hệ thống: chậm hơn ref 5,4×, chữ trên hình nhiều hơn ref 87 điểm %. |
| **Tổng vibe match** | **≈ 48 / 100** | |

Muse chấm **craft**. Mình chấm **fingerprint**. Hai câu hỏi khác nhau. Script này viết rất kỹ nhưng
kỹ về *thứ không phải thứ tạo ra vibe của clip mẫu*.

---

## 1. Ba con số script tự khai — đo lại

| Script khai | Đo thật | Ghi chú |
|---|---|---|
| 76 shot | **76** | ✓ |
| 1.956 từ | **1.935** | lệch 21 từ do đếm từ ghép; không đáng kể |
| 13:04 @ 150 WPM | **12:54 @ 150 WPM, 0% lặng** | thiếu hẳn ngân sách lặng |
| Shot 5–15 s | ✓ | nhưng cộng lại **909 s = 15:09** |
| "audio dẫn, shot theo audio" | ✓ đúng workflow | nên 909 s chỉ là số trang trí |

### Bài toán thời lượng — script đúng đích, sai giả định

```
1.935 từ @ 150 WPM (số script khai)  = 774 s nói  →  +8% lặng = 841 s = 14:01   ✗ hụt 57 s
1.935 từ @ 160,8 WPM (ref đo được)   = 722 s nói  →  +8% lặng = 785 s = 13:05   ✓ khớp 13:04
```

Tức là: **từ và đích thời lượng của script khớp nhau hoàn hảo — nhưng chỉ khi đọc ở 160,8 WPM,
không phải 150 WPM như nó ghi.** Con số 150 là nhãn sai. Hậu quả thực tế: nếu ai đó lấy 150 WPM
đi cắt narration cho vừa 13:04 thì sẽ cắt mất ~120 từ (≈45 s nội dung), trong khi bản render thật
đã đúng 13:05 rồi.

### WPM ngầm trong từng shot

| Chỉ số | Giá trị |
|---|---|
| WPM ngầm (số từ ÷ thời lượng ghi) | **trung bình 126,4** · median 128,4 |
| Shot < 100 WPM (bị kéo lê) | **10 / 76** |
| Shot > 200 WPM (bất khả thi) | 0 |
| Nhanh nhất | Shot 18 = 180 WPM · Shot 03 = 172 |
| Chậm nhất | Shot 06 = 48 WPM · Shot 40 = 55 · Shot 42 = 70 |

Shot 06–07 là menu beat 2 shot static cố ý → 48 WPM là hợp lý. Nhưng Shot 40/42/58/55/75 ở
55–88 WPM là dấu hiệu thời lượng được viết bằng *cảm giác*, không suy ra từ số từ.

---

## 2. Ba lỗi trong "STYLE VERDICT" — sai ở chỗ nguy hiểm nhất

Script mở đầu bằng một mục tự tin rằng đã "browser đọc kỹ từng khung hình" clip mẫu. Ba khẳng định
trong đó đo lại đều lệch, và cả ba đều là khẳng định *định hướng sản xuất*:

### 2.1 "Narration chạy liên tục không nghỉ — nhịp này KHÔNG copy"

**Sai.** Đo trên chính clip đó: **8,9% lặng**, 83 khoảng ≥0,25 s, **26 khoảng ≥0,6 s**, khoảng lặng
dài nhất **10,17 s** đúng chỗ chuyển chương. Clip mẫu *có* thở, và thở nhiều hơn luật L5 của
script (≥2%) gấp **4,5 lần**.

Nguy hiểm ở chỗ: script ra quyết định đúng ("không copy kiểu chạy liên tục") từ **tiền đề sai**
("ref chạy liên tục"). Nên ngân sách lặng nó tự đặt chỉ 2% — trong khi ref là 8,9%. Nếu không có
thay đổi config hôm 2026-11-25 (gap 0,5 s / beat 0,8 s / master −14), bản render này sẽ khô hơn ref
4 lần. Hiện pipeline đã cứu được — nhưng script không biết điều đó.

### 2.2 "Chuyển động gần như chỉ slow zoom/pan trên ảnh tĩnh (Ken Burns)"

**Sai, và đây là lỗi đắt nhất.** Đo scene-cut trên clip mẫu:

| Chỉ số | Reference | Script này | Lệch |
|---|---|---|---|
| Số shot | **281** | 76 | **3,7×** |
| Cut rate | **29,4 / phút** | **5,4 / phút** | **5,4×** |
| Shot trung bình | **2,04 s** | **11,1 s** | **5,4×** |
| Shot trung vị | **1,54 s** | — | |
| Shot < 2 s | **73%** | 0% | |

Ở shot trung vị 1,54 s thì "slow zoom" **không kịp nhìn thấy**. Ken Burns là mô tả đúng cho *cách
máy ảnh di chuyển trong shot*, không phải cho *nhịp cắt*. Script đọc đúng một nửa rồi kết luận
sai cả hai: nó giữ Ken Burns (đúng) và kéo shot dài 11 s (sai gấp 5,4 lần).

Kể cả trừ hao 30% false-positive của scene detect, ref vẫn ~20 cut/phút — vẫn gấp 3,7 lần script.

### 2.3 "Người gần như biến mất sau đoạn mở"

Đây là khẳng định mình **không đo được bằng số**, nên chỉ nêu ở mức nghi vấn: sampling khung hình
cho thấy clip mẫu neo vào **một nhân vật người lặp lại** (thobe + keffiyeh) ở các beat cảm xúc
(mở đầu, người nông dân lúa mì, payoff). Nhưng dù đúng hay sai, kết luận script rút ra từ nó —
bỏ người, đi Ken Burns 11 s/shot — vẫn bị dữ liệu cut-rate bác bỏ.

### 2.4 Một khẳng định thứ tư: "KHÔNG có chữ/diagram nào trên màn hình"

**Đúng** — và script **tự vi phạm ngay trong chính nó**:

```
Shot có Text hậu kỳ:  66 / 76  = 87%
Reference:             0 / 281 =  0%
```

Ví dụ Shot 03: `"27 YEARS" / "NEVER EVACUATED" / "CLOSED FOR GOOD"` + lật trang lịch + đóng dấu
+ khoanh đỏ "JUNE 5, 2026". Đó đúng là ngôn ngữ **graphic overlay** mà ref tránh. 66 thẻ chữ hậu kỳ
cũng là 66 việc dựng phim mà ref không phải trả.

---

## 3. Barem audio (§7) — 62/100

| # | Tiêu chí | Trọng số | Điểm | Căn cứ đo |
|---|---|---|---|---|
| 1 | Hook: nghịch lý + câu hỏi trong 60 s | 15 | **10** | Nghịch lý ✓ (suýt phải bỏ trạm, 27 năm chưa từng sơ tán). Câu hỏi ✗ — 3 shot đầu (94 từ ≈ 35 s) toàn câu kể. Câu hỏi đầu tiên ở **Shot 17**, tức ~2:30. |
| 2 | Tỉ lệ câu ≤6 từ | 10 | **6** | **32%** (57/179). Chuẩn ≥50%. Câu TB 10,8 từ, median 9, p90 **20**. |
| 3 | Quy đổi số liệu | 10 | **8** | 54/76 shot **không có** chữ số nào — đúng hướng tự sự. Số lớn đều quy đổi ("161 spacewalks", "1.500 mảnh Mir", "vé phạt $400"). Trừ điểm vì ch.4 kỹ thuật còn dồn số thô. |
| 4 | Cấu trúc chương | 10 | **4** | **11 chương** cho 13 phút (71 s/chương). Ref: 5 chương / 9,5 phút (114 s/chương). Chỉ **1/11** tiêu đề là câu hỏi ("Why Kill a Station That Could Still Fly?"). Chương cuối "Home" không trả lời hook mà đóng bằng hình ảnh. |
| 5 | Open loop + payoff | 10 | **9** | Tự khai 4 vòng, đã kiểm: chính (S22→23-30), "last crew" (06-07→43), "rơi sai" (47→ch.7), "khoảng trống" (64→67). Vòng phụ hơi nhiều so với 13 phút. |
| 6 | Ẩn dụ vẽ được | 10 | **9** | Lifeboat, death date, con dấu "CLOSED FOR GOOD", lật trang lịch, vệt lửa, ngôi sao callback. Toàn vật thể đời thường — đúng chuẩn ref (cây tiền, vòi nước). |
| 7 | Nhịp đọc | 10 | **6** | Khai 150 WPM; thời lượng từng shot ngầm **126,4**; render thật sẽ ra ~160,8. Rơi vào band 150–170 **do may**, không do thiết kế. |
| 8 | Ngân sách lặng | 10 | **5** | Không có kế hoạch lặng. Sàn tự đặt 2% (L5) so với ref 8,9%. 11 chương × 0,8 s = 8,8 s = **1,1%** — ref có *một* khoảng lặng 10,17 s. |
| 9 | Kết bài | 10 | **0** | **Fail tuyệt đối.** Shot 76 kết bằng "that stays up here, with us" — trữ tình, khai báo. Script ghi rõ "no CTA (per Guide)". Ref kết bằng câu hỏi trực diện: *"Would you trust your survival to a machine in the middle of the dunes?"* |
| 10 | Không sáo rỗng | 5 | **5** | 0 câu đệm. ✓ |
| | **Tổng** | **100** | **62** | |

### Điểm đáng chú ý: 76 shot, chỉ 3 câu hỏi

```
Shot 17: "How do you build a house in the sky?"
Shot 22: "So why kill a station that could still fly?"
Shot 30: "So why not just push it higher, and park it as a museum?"
```

Ref xây toàn bộ khung bằng câu hỏi — mỗi tiêu đề chương là một câu hỏi cần trả lời. Script này
**3 câu hỏi / 13 phút**, và cả 3 đều nằm gọn trong chương 3–4. Đây là lý do lớn nhất khiến nó
đọc như *bài giảng hay* chứ không như *clip GoDocs*.

---

## 4. Barem vibe shot (§8) — 33/100

| # | Tiêu chí | Trọng số | Điểm | Đo được |
|---|---|---|---|---|
| 1 | Cut rate 20–30/phút | **25** | **3** | **5,4/phút**. Có 76 shot (nhiều hơn mặc định pipeline 53) nên cho 3 điểm công. |
| 2 | Shot TB 1,8–2,4 s | **20** | **2** | **11,1 s**. |
| 3 | Nhân vật nhất quán | 15 | **7** | `[STYLE LOCK]` có ở 72/76 shot ✓, nhưng nhân vật là phi hành gia **vô danh, quay lưng, "no visible face"** — không phải mỏ neo nhận diện như nhân vật thobe của ref. |
| 4 | Palette theo chương | 10 | **7** | Có thật: đỏ báo động ch.0, vàng nắng ch.2–3, teal/đen ch.4–5, xanh biển ch.7, vàng ấm ch.9. Nhưng không có target Y/SAT như ref (hook Y154/SAT25,3 → ch.kỹ thuật Y96/SAT11). |
| 5 | Ẩn dụ mỗi chương | 10 | **9** | Mạnh, và vẽ được. |
| 6 | Không HUD / text đồ hoạ | 10 | **1** | **66/76 shot có text hậu kỳ (87%)**. Ref = 0%. |
| 7 | Sáng/bão hoà theo hành trình | 10 | **4** | Có "alarm red chapter only", "warm home" — nhưng không có đường cong sáng/tối có kiểm soát. |
| | **Tổng** | **100** | **33** | |

**Mục 1 + 2 chiếm 45 điểm và cả hai đều fail.** Đây không phải lỗi của script — đây là
**LENGTH LAW 30–45 từ = 12–18 s/shot trong `script_generator_en.py`**. Script tuân thủ luật nhà
rất đúng, và chính vì tuân thủ đúng nên không thể ra vibe ref.

---

## 5. Vì sao Muse chấm 9,0 và mình chấm 4,8

Muse chấm những thứ **đo được trên giấy** và script này làm xuất sắc:

- nhật ký fact-check có đối chiếu nguồn (Reuters / GAO / ESA / KeepTrack), kể cả chỗ mâu thuẫn 2029 vs 2030
- `[STYLE LOCK]` + negative prompt dán vào 72/76 prompt
- bảng MOTION MAP xen kẽ hướng (chỉ **1** cặp trùng hướng: shot 06→07, và đó là cố ý)
- bảng REUSE 7 keyframe thay vì gen lại
- prop trống (blank calendar / blank ticket / blank dial) để model không vẽ chữ rác
- ghi rõ "3 figures, not 5 — model cannot count"

Đó là **kỹ thuật prompt**, và ở đó 9/10 là xứng đáng.

Nhưng vibe của clip mẫu **không nằm ở prompt kỹ thuật**. Nó nằm ở 3 thứ, và script mất cả 3:

| Đặc trưng ref | Ref | Script | Điểm mất |
|---|---|---|---|
| Nhịp cắt dồn dập (2,04 s/shot) | 29,4 cut/ph | 5,4 cut/ph | **−40** (barem §8 mục 1+2) |
| Không chữ đồ hoạ trên hình | 0% | 87% | **−9** |
| Tu từ bằng câu hỏi, kết bằng câu hỏi | mỗi chương 1 câu hỏi + CTA | 3 câu / 76 shot, 0 CTA | **−10** (mục 9 = 0) |

Cộng lại đúng 59 điểm — gần khớp mức 48–62 mình chấm.

**Nói gọn:** Muse chấm "kịch bản này có sản xuất được không" → 9/10. Mình chấm "sản phẩm ra có
giống clip mẫu không" → 4,8/10. Cả hai đúng, nhưng câu của owner là câu thứ hai.

---

## 6. Sửa gì để lên 8/10 vibe — 5 việc, theo thứ tự ROI

1. **Chia shot (đắt nhất, +40 điểm).** Mỗi shot 11 s → 4–5 sub-shot 2,2 s, ghi rõ trong prompt:
   `wide → detail → detail → wide`. 76 → ~340 shot. Không cần viết lại narration một chữ nào.
   Đây là thay đổi *prompt*, không phải thay đổi script.
2. **Thêm câu hỏi (+10).** Đổi 5 tiêu đề chương thành câu hỏi; thêm 1 câu hỏi mở mỗi chương
   ở shot đầu chương; **thay Shot 76 bằng CTA trực diện** kiểu "Would you ride a station you knew
   was scheduled to die?"
3. **Bỏ 60/66 thẻ chữ (+9).** Giữ 6 thẻ có mang *thông tin* (ngày, con dấu), bỏ hết nhãn trang trí
   ("27 YEARS", "2× FASTER", "COUNTDOWN").
4. **Cắt câu dài (+4).** Shot 03 dài 43 từ / 1 câu ghép 5 mệnh đề. Tách thành 4 câu ≤8 từ là đạt
   mục 2 mà không đổi nội dung.
5. **Sửa nhãn WPM (+3).** Ghi 160,8 WPM thay 150. Khi đó 1.935 từ + 8% lặng = 13:05, đúng đích,
   không phải cắt từ nào.

Riêng việc (1) không phụ thuộc script — nó là sửa `LENGTH LAW` trong `script_generator_en.py`,
và nó là điều kiện cần cho *mọi* script về sau, không chỉ bản này.

---

## 7. Điều mình không đo được

- **WPM / độ dài câu / mật độ số liệu của reference** vẫn chưa đo được (YouTube 429 trên
  vtt/srt/json3, 4 lần thử + 2 site transcript bên thứ ba trả rỗng). Mọi so sánh ở mục 3 dựa trên
  barem nội bộ + ước lượng 150–170 WPM, không dựa trên transcript thật.
- **"Người biến mất sau đoạn mở"** — chỉ nêu nghi vấn, không kết luận, vì mình không có bộ khung
  hình lưu lại để đếm.
- **Nhãn "AI-generated" của YouTube** trên clip mẫu: đúng như script ghi, nhưng không nói được
  model nào / tỉ lệ retry bao nhiêu — nên không so được chi phí sản xuất.
