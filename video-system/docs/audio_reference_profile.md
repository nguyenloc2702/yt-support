# Audio reference profile — "Why China Doesn't Want NVIDIA's AI Chips Anymore"

Hồ sơ đo thật của **một video chuẩn cùng thể loại**, dùng làm mốc cho pipeline TTS tiếng Anh
(`pipeline_en/audio_generator_en.py`). Mọi thay đổi config ngày 2026-11-25 đều bám vào file này.

## Nguồn

| | |
|---|---|
| URL | https://www.youtube.com/watch?v=GA9AbDpGY60 |
| Kênh | Found Valuable |
| Thời lượng | 597,31 s (9:57) |
| Từ (auto-caption) | 1.601 |
| Đo ngày | 2026-11-25 |

## Số đo

| Chỉ số | Giá trị | Cách đo |
|---|---|---|
| Overall WPM | **160,8** | 1601 từ ÷ 597,31 s |
| Articulation WPM (ước tính) | **~176** | suy ra từ tỉ lệ lặng |
| Tỉ lệ lặng | **~8,4%** (5,7–13,5% tuỳ ngưỡng) | RMS envelope 100 ms, ngưỡng −28 dBFS |
| Số khoảng lặng | **~136** (13,6/phút) | run ≥ 0,25 s |
| Khoảng lặng trung vị | **0,36 s** | |
| Khoảng lặng dài nhất | **0,79 s** | rơi đúng vào chỗ đổi cảnh |
| Loudness tích hợp | **−14,16 LUFS** | `loudnorm` |
| True peak | **−0,49 dBTP** | `loudnorm` |
| LRA | **2,80 LU** | `loudnorm` |
| Speech ratio | **91,6%** | 100% − lặng |

## Cảnh báo phương pháp — đọc trước khi đo lại

**Không đo khoảng lặng bằng `silencedetect` trên file master đã mix BGM.** Bed nhạc nằm quanh
−40 dBFS, tức là **cao hơn ngưỡng `noise=-40dB`**, nên mọi khoảng lặng đều bị nhạc che:

```
silencedetect -40dB d=0.25  ->   9 gaps, 3,3s, 0,6%   (SAI, thiếu 15x)
silencedetect -30dB d=0.25  ->  98 gaps, 34,2s, 5,7%
RMS envelope, ngưỡng tương đối −28 dBFS -> 136 gaps, 8,4%   (dùng cái này)
```

Đo trên `voice_clean.wav` (pipeline đã ghi sẵn) là cách đúng nhất. Nếu chỉ có file master thì
phải dùng **ngưỡng tương đối** so với trung vị năng lượng, không dùng ngưỡng tuyệt đối −40 dB.

Word-level timing lấy từ inline timestamp của auto-caption (`<00:00:00.500><c>word</c>`) —
chính xác cho **tổng số từ** và **tổng thời lượng**, nhưng **không dùng để đếm khoảng lặng**:
khoảng 18% từ không có timestamp riêng nên mỗi từ thiếu tạo ra một "gap giả".

## Đối chiếu với file của mình (`itm_da5451430474`, 733,34 s / 2.067 từ)

| Chỉ số | Reference | File của mình | Kết luận |
|---|---|---|---|
| Overall WPM | 160,8 | 169,1 | mình dày hơn **5%** |
| Tỉ lệ lặng | ~8,4% | ~1,3% (bị BGM che, thật còn thấp hơn) | thiếu **~6x** |
| Khoảng lặng dài nhất | 0,79 s | 0,39 s | thiếu beat đổi cảnh |
| Loudness | −14,16 | −16,23 | mình **nhỏ hơn 2 dB** |
| True peak | −0,49 | −1,12 | mình dư headroom |
| LRA | 2,80 | 2,80 | **giống hệt — không cần sửa** |

Điểm quan trọng: hai bên đọc **cùng tốc độ từ** (171–176 articulation), khác nhau ở **ngân sách
khoảng lặng**. Vì vậy cách sửa là **thêm gap**, không phải hạ tốc độ đọc.

## Đã áp vào hệ thống (2026-11-25)

`video-system/config/audio_config.yaml`

| Key | Trước | Sau | Lý do |
|---|---|---|---|
| `master.loudness_lufs` | −16 | **−14** | YouTube normalize về −14; ref đo −14,16 |
| `master.true_peak_dbtp` | −1,5 | **−1,0** | 2026-11-26: limit suy ra từ key này, limiter chạy 192 kHz — hằng số 0.891 cũ chỉ đạt −0,80 dBTP |
| `tts_en.intra_sentence_pause_sec` | 0,20 (dead code) | **0,20** | 2026-11-26: 0,50 làm lặng lên 20,3% (chuẩn 8,9%) |
| `tts_en.inter_chapter_pause_sec` | — | **2,20** | 2026-11-26: 0,80 quá ngắn, không thành nhịp thở |
| `pace_reference.*` | — | mới | khoá số đo làm ngưỡng cho QC sau này |

`pipeline_en/audio_generator_en.py`

- `_trim_and_smooth_voice_pcm`: bỏ hardcode `0.36 / 0.32`, đọc từ config (`target`, `target + 0.10`).
  Trước đây hàm này bóp **mọi** khoảng lặng > 0,36 s xuống 0,32 s — đây là nguyên nhân gốc của
  "audio gần như không có khoảng thở".
- `_concat_wav_segments`: nhận `shot_chapters`, chèn 0,80 s ở ranh giới chapter thay vì 0,25 s
  cho mọi boundary. Công thức chia window giữ nguyên luật "cắt ở giữa khoảng lặng", đã kiểm tra
  liên tục không chồng lấn.

## Cách đo lại

```bash
# 1. Lấy audio tham chiếu
yt-dlp -f bestaudio -x --audio-format wav -o ref.%(ext)s "https://www.youtube.com/watch?v=GA9AbDpGY60"

# 2. Loudness
ffmpeg -v info -i ref.wav -af loudnorm=print_format=json -f null - 2>&1 | grep -A6 input_i

# 3. Khoảng lặng — ĐO TRÊN voice_clean.wav, không đo trên audio_en.wav
ffmpeg -v info -i voice_clean.wav -af silencedetect=noise=-40dB:d=0.25 -f null - 2>&1 | grep silence_duration

# 4. WPM
python -c "print(2067/733.34*60)"
```

Ngưỡng pass cho mọi audio EN giao đi: overall **155–166 WPM**, lặng **7–10%** thời lượng,
gap dài nhất **≤1,2 s** và **≥0,8 s** ở mỗi ranh giới chapter, loudness **−14 ± 1 LUFS**,
TP **≤ −1,0 dBTP**.

---

# Bộ nhạc nền — rà soát 2026-11-25

## Cách phân loại "ồn ào"

Không dựa vào cảm tính. Mỗi track được chấm điểm 0–100 từ 3 nguồn đo được:

| Thành phần | Trọng số | Nguồn |
|---|---|---|
| Độ sáng (spectral centroid, Hz) | 35% | `aspectralstats`, cửa sổ 25 s từ giây 20 |
| Nhịp (BPM) | 35% | `MANIFEST.json` |
| Thẻ cảm xúc (Aggressive / Driving / Intense / Bouncy / Bright…) | 30% | `MANIFEST.json:feel` |

Thẻ `Calming / Relaxed / Somber / Mellow` được trừ điểm. Số đo thô lưu ở
`assets/music/bgm/_intensity.json`, script `_measure_intensity.py` + `_cull.py`.

**Lưu ý:** loudness nguồn (LUFS) **không** dùng để phân loại — pipeline đã normalize
mọi track về `bed_target_lufs` trước khi mix, nên track master to không có nghĩa là ồn.

## Kết quả

Thư viện 90 bài tách rất rõ thành 2 nhóm, không có vùng xám (điểm 47 → 60 → 66 là 3 mốc trống).
Cắt tại **60**, đồng thời không để mood nào xuống dưới 4 bài:

| Mood | Giữ | Bỏ | Ghi chú |
|---|---|---|---|
| gentle | 10 | 0 | vốn đã nhẹ |
| nostalgic | 10 | 0 | |
| reflective | 10 | 0 | |
| ominous | 10 | 0 | |
| mysterious | 9 | 1 | bỏ Secret of Tiki Island (62,3) |
| quirky | 4 | 6 | bỏ Run Amok 178 BPM, Call to Adventure, Adventures in Adventureland… |
| energetic | 4 | 6 | bỏ Club Diver 140 BPM, Robo-Western, Latin Industries… |
| celebratory | 4 | 6 | bỏ Lagoa v2, Pookatori, Disco con Tutti… |
| triumphant | 4 | 6 | bỏ Pinball Spring, Funky Chunk, Newer Wave… |

**25 bài** chuyển sang `assets/music/bgm/_unlisted/` (không xoá), metadata giữ nguyên
trong `MANIFEST.json` → key `unlisted` kèm `reason`. Đảo ngược bằng cách chuyển file về lại.

Sau khi cắt, mọi role vẫn đủ pool: hook 9 · setup 20 · rising 8 · crisis 10 ·
breakthrough 4 · payoff 4.

## Volume — kết luận

Trong code (`_mix_bgm_bed`), `gain_db = bed_target_lufs - track_lufs`, tức là **mỗi cue nhạc
được đưa về đúng `bed_target_lufs`**, không phụ thuộc track to nhỏ. Khoảng cách thực tế:

| | Voice | Bed | Cách nhau |
|---|---|---|---|
| Trước 2026-11-25 | −16 LUFS | −38 LUFS | 22 dB |
| Video tham chiếu | −14,16 | ~−30 (sàn gap ~−33,5 dBFS) | ~17 dB |
| Sau khi nâng master lên −14, nếu giữ bed −38 | −14 | −38 | **24 dB (nhạc tự nhiên nhỏ đi 2 dB)** |

Vì vậy bed được nâng **−38 → −36**, giữ đúng 22 dB mà user đã duyệt ngày 2026-11-06
("nhạc nền nhẹ xuống 1 xíu"). **Không** kéo lên ~17 dB như video tham chiếu — bản tham chiếu
là mix thiên về nhạc, còn kênh này đã chọn hướng nhạc chìm.

Muốn nghe thử mức ~17 dB: đặt `bed_target_lufs: -31`.
