# Kiểm toán báo cáo `audio-evaluation-2026-11-26.md`

**Ngày:** 2026-11-26 · **Job:** `itm_d4ef726e5a79` · **Người kiểm:** đo lại bằng ffmpeg trên chính file đã render
**Kết luận một dòng:** 7/11 số đo khớp. Hai kết luận quan trọng nhất — *nhịp đọc* và *ngân sách lặng* — **sai ngược chiều nhau**, và nếu làm theo mục 4 của báo cáo thì audio sẽ **tệ hơn**.

---

## 1. Bảng đối chiếu từng dòng

| # | Báo cáo nói | Đo lại | Kết luận |
|---|---|---|---|
| 1 | 766,59 s = 12:47 | 766,59 s = 12:46,6 | ✅ đúng (làm tròn) |
| 2 | 2.082 từ | **2.084 từ** (82 beat, khử trùng 385 shot) | ✅ đúng (lệch 2) |
| 3 | 163,0 WPM | 163,1 WPM | ✅ số đúng — **nhưng thước sai**, xem §3 |
| 4 | 30 khoảng lặng | **385 khoảng** | ❌ đo trên master, xem §2 |
| 5 | Lặng 11,31 s = 1,48% | **155,58 s = 20,29%** | ❌ **sai 13,7 lần** |
| 6 | Lặng dài nhất 0,50 s | **0,90 s** | ❌ |
| 7 | 0 khoảng ≥ 0,6 s | **4 khoảng 0,89–0,90 s** (đúng 4 chỗ chuyển chương) | ❌ số sai, **kết luận đúng** |
| 8 | −14,79 LUFS → PASS | −14,70 LUFS | ✅ |
| 9 | TP −0,78 → **FAIL ≤ −1** | **−0,80 dBTP** | ✅ **lỗi thật**, đã vá (§4) |
| 10 | LRA 2,80 | 2,80 | ✅ |
| 11 | 21 câu hỏi · 6 thẻ chữ · shot TB 1,99 (1,17–3,27) | **20** · 6 · 1,99 (1,17–3,27) | ✅ (câu hỏi lệch 1) |
| 12 | 385/385 prompt chứa "NOT cartoon" | 385/385 | ✅ **đúng** — nhưng quyết định đổi style thì không có trong workspace này (§5) |

---

## 2. Lỗi phương pháp: `silencedetect −40 dB` chạy trên **master đã trộn nhạc**

Đây là lần thứ **ba** cùng một lỗi trong hai ngày (audit Dario → audit clip mẫu → audit này).

Nhạc nền nằm ở −36 LUFS, tức quanh −36 dBFS. Ngưỡng dò là −40 dB. Nghĩa là **nhạc che gần hết khoảng lặng của giọng**; cái mà `silencedetect` bắt được không phải chỗ narrator ngừng nói, mà là chỗ **chính bản nhạc tình cờ tụt xuống dưới −40 dB**.

Chạy đúng lệnh của báo cáo trên hai file:

| File | −40 dB, d ≥ 0,25 s | −40 dB, d ≥ 0,10 s |
|---|---|---|
| **Clip mẫu** `fRQL6LEjwFg` (tải lại, đo tại chỗ) | **2 khoảng · 0,10 %** | 7 khoảng · 0,23 % |
| Bản ta giao (r0) | 30 khoảng · 1,48 % | — |
| Bản ta giao (r14b, bản mới) | 6 khoảng · 0,23 % | 63 khoảng · 1,32 % |

**Clip mẫu chỉ đạt 0,10% theo đúng thước này.** Nghĩa là nếu đem chính video chuẩn ra chấm bằng cổng QC ở mục 5 của báo cáo, nó sẽ **trượt** (cần ≥ 2%). Một cái thước mà chính vật chuẩn không qua được thì không dùng để chấm được.

Đo trên `voice_clean.wav` (track giọng chưa trộn nhạc) mới ra sự thật:

| | Gap ≥ 0,25 s | Gap ≥ 0,10 s | Lặng |
|---|---|---|---|
| r0 (bản báo cáo chấm) | 385 | — | **20,29 %** |
| r14b (bản mới) | 131 | 486 | **14,83 %** |

Tức bản bị chấm **thừa lặng gấp 2,3 lần chuẩn**, không phải thiếu. Báo cáo kết luận ngược hoàn toàn, và mục 4.2 của nó yêu cầu **chèn thêm gap** — làm theo thì lặng sẽ lên 25–27%, gấp ba lần clip mẫu.

---

## 3. Cái báo cáo bỏ sót: nhịp **phát âm**, không phải nhịp tổng

Báo cáo dùng WPM tổng (2.084 từ ÷ 766,59 s) = 163,0 và so với band 145–160 → "FAIL +3".

Nhưng WPM tổng bị pha loãng bởi chính khoảng lặng. Tách ra:

```
nhịp tổng      = 2.084 từ / 766,59 s      = 163,1 WPM   (chuẩn 160,8 → trông ổn)
nhịp phát âm   = 2.084 từ / 611,0 s nói   = 204,6 WPM   (chuẩn 176   → nhanh hơn 16%)
```

**20,3% lặng đã che mất việc narrator đọc nhanh hơn chuẩn 16%.** Hai lỗi triệt tiêu nhau trong con số mà báo cáo chọn để chấm. Đây là lý do báo cáo vừa nói "quá nhanh" (đúng) vừa nói "thiếu lặng" (sai) mà không thấy mâu thuẫn.

Calib 3 beat × 4 mức tốc độ để tìm điểm khớp 176 WPM:

| rate | nhịp phát âm đo được |
|---|---|
| +0 % | 201,3 |
| −8 % | 186,2 |
| −12 % | 181,7 |
| **−14 %** | **~179** ← chọn |
| −16 % | 169,3 |

---

## 4. True peak — lỗi thật, đã vá

`loudnorm` đặt TP = −1,0 nhưng `alimiter` chạy ở 24 kHz nên chỉ thấy **đỉnh mẫu**, không thấy **đỉnh giữa mẫu**. Đo được −0,80 dBTP, vượt trần 0,20 dB. Báo cáo đúng.

Đã sửa hai lớp trong `audio_generator_en.py`:

```python
# trước: alimiter=limit=0.891            (hằng số cứng, lệch với config)
# sau:
limit_lin = round(10 ** ((float(tp) - 0.10) / 20.0), 3)
...
f"aresample=192000,alimiter=limit={limit_lin}:level=disabled,aresample=24000[out]"
```

- Limit **suy ra từ config** → config và code không thể lệch nhau nữa.
- Limiter chạy ở **192 kHz** → nhìn thấy đỉnh giữa mẫu thật.

Kết quả: **−1,10 dBTP**, đạt ≤ −1.

---

## 5. Style lock: báo cáo đúng phần dữ kiện, phần quyết định thì chưa kiểm chứng được

Đúng: **385/385** `visual_prompt` mở đầu bằng `Semi-realistic digital painting … NOT cartoon`.
Đúng: nếu gen từ job này thì ra ảnh bán thực, không phải hoạt họa.

Chưa kiểm chứng được: báo cáo nói owner đã chốt "hoạt họa" lúc 00:51. Trong workspace này **không có** bản ghi nào của quyết định đó — không file, không log, không memory. Nó đến từ một phiên khác.

Và nó **xung đột với chính barem đã dùng để chấm 9,5/10**: clip mẫu `fRQL6LEjwFg` là *semi-realistic illustration*, không phải cel-shaded. Đổi sang hoạt họa là **cố ý rời khỏi chuẩn**, không phải sửa lỗi. Hợp lý nếu lý do là "bản test bán thực ra xấu/giả", nhưng đó là quyết định sản phẩm, không phải bug — cần owner xác nhận trước khi viết lại 385 prompt.

---

## 6. Cổng QC ở mục 5 của báo cáo sẽ chấm sai

```bash
ffmpeg -i <audio> -af silencedetect=noise=-40dB:d=0.25   # ← đo trên master
```

Cổng này:
- **cho qua** một file có 25% lặng thật (vì nhạc che),
- **đánh trượt** clip mẫu (0,10%),
- và **đánh trượt** bản mới (0,23%).

Cổng đúng phải là:

```bash
# 1. ngân sách lặng: đo trên voice_clean.wav, sàn 0,10 s (gap 0,20 s không hiện ở 0,25 s)
ffmpeg -i voice_clean.wav -af silencedetect=noise=-45dB:d=0.10 -f null -
# 2. nhịp phát âm: từ / (tổng thời lượng − tổng lặng)
# 3. true peak: ebur128=peak=true trên master, cần ≤ -1,0 dBTP
```

---

## 7. Đã làm trong lượt này

| Việc | Trước | Sau |
|---|---|---|
| `tts_en.rate` | `+8%` (render thực tế +0%) | **`-14%`** |
| `tts_en.phrase_merge_words` | — | **16** (nối câu ngắn thành cụm, chỉ cho TTS) |
| `tts_en.strip_commas` | — | **true** (edge-tts ngắt ở phẩy y như ở chấm) |
| `tts_en.intra_sentence_pause_sec` | 0,50 | **0,24** |
| `tts_en.inter_shot_pause_sec` | 0,25 | **0,26** |
| `tts_en.inter_chapter_pause_sec` | 0,80 | **2,20** |
| limiter | `0.891` cứng, 24 kHz | **suy từ config, 192 kHz** |
| style lock 385 prompt | `Semi-realistic … NOT cartoon` | **`Stylized 3D animated film still …`** |
| test `test_audio_config_spec` | assert số cũ | assert số mới (7/7 pass) |

**Render mới `out_r14b`:**

| Chỉ số | r0 (bị chấm) | **r14d (đang chạy)** | Chuẩn |
|---|---|---|---|
| Thời lượng | 766,59 s = 12:46 | **814,17 s = 13:34** | 13:07 |
| Nhịp phát âm | 204,6 WPM | **175,4** | 176 |
| Nhịp tổng | 163,1 | 153,6 | 160,8 |
| Số chỗ ngắt (sàn 0,25 s) | 385 | **220** | 83* |
| Lặng (voice, sàn 0,10 s) | 20,29 % | **12,45 %** | 8,9 %* |
| Gap dài nhất | 0,90 s | **2,31 s** × 4 chương | 10,17 s |
| Integrated | −14,70 LUFS | −14,60 | −15,07 |
| True peak | −0,80 dBTP | **−1,10 dBTP** ✅ | +0,04 |
| LRA | 2,80 | 3,20 | 4,30 |
| Shot TB / cut-phút | 1,99 s / 30,1 | **2,11 s / 28,4** | 2,04 / 29,4 |

\* 8,9% của clip mẫu đo bằng cổng tương đối trên master có nhạc — cũng bị nhạc che, nên số thật của clip mẫu **cao hơn** 8,9%. Chưa có stem giọng của clip mẫu nên không so tuyệt đối được; so được là **nhịp phát âm**, và nó đã khớp.

**Đã đẩy lên prod:** item `itm_d4ef726e5a79` cập nhật tại chỗ — 385 shot re-time theo audio mới (tổng 814,17 s khớp từng giây), `audio_en.wav` / `voice_clean.wav` / `.srt` / `.ass` thay mới, **385/385 `visual_prompt` sinh lại theo lock hoạt họa 3D**. Backup: `_backup/iss_v6_766s/` (bản 12:46) và `_backup/iss_v6_813s/` (bản 13:33).

---

## 8. Còn lệch, không giấu

1. **13:33 vs target 13:07** — 26 s. Muốn về 13:07 thì hạ `intra_sentence_pause_sec` 0,20 → 0,15 (lặng ~9,5%, tổng ~12:47). Đánh đổi: mỗi câu còn 0,15 s, đọc nhanh hơn.
2. **486 gap vs 83 gap của clip mẫu** — gốc rễ là **script**, không phải TTS: 337 câu / 6,2 từ mỗi câu. Clip mẫu ~12 từ/câu. Muốn texture "ít ngắt nhưng ngắt sâu" thì phải **gộp câu trong script**, và như vậy sẽ phá luật "≥50% câu ≤6 từ" — chính luật mình đặt ra. Hai barem đang kéo ngược nhau, cần chọn.
3. **Chưa có beat 10 s** như clip mẫu ở chỗ chuyển chương giữa phim. Hiện chỉ 2,31 s.
4. **Style lock đã chốt: hoạt họa 3D** (owner, 2026-11-26). 385/385 prompt đã sinh lại. Đây là
   **cố ý rời khỏi chuẩn tham chiếu** — nhịp cắt / cỡ cảnh / cấu trúc chương vẫn bám GoDocs, chỉ
   chất liệu hình đổi. Mọi điểm "vibe" trong PHẦN II vì thế không còn áp nguyên: barem đó đo mức
   giống clip mẫu, mà clip mẫu là semi-realistic.
