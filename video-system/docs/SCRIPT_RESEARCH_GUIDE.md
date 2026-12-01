# SCRIPT RESEARCH GUIDE — tìm thông tin để viết kịch bản

> Dành cho agent viết kịch bản. Cấu trúc kịch bản đã có ở
> `skills/video_production/UNIVERSAL_VIDEO_ALGORITHM.md` (8 bước, open loop, nhịp 54/46).
> File này chỉ nói về **research**: tìm gì, ở đâu, kiểm thế nào, ghi ra sao.
> Cập nhật 2026-12-01, dựa trên đo thật 3 kênh cùng ngách (xem `docs/audio_reference_profile.md`).

## Nguyên tắc gốc

**Một con số không có nguồn là một lời nói dối chưa bị phát hiện.** Kênh này nói về tiền,
nợ, chính sách — sai một con số là mất uy tín vĩnh viễn, và người xem ngách này biết đủ
để bắt lỗi.

Ngược lại, **kịch bản không có dữ kiện thì không thú vị**. "Chính phủ Mỹ nợ nhiều lắm"
không ai xem. "Mỹ trả 1,2 nghìn tỷ đô chỉ riêng tiền lãi — nhiều hơn toàn bộ ngân sách
quân đội" thì có 362.000 view trong 2 ngày.

## Giai đoạn R — Research (làm TRƯỚC khi viết một chữ nào)

### R1. Tìm nghịch lý, không tìm chủ đề

Đừng bắt đầu bằng "video về nợ công Mỹ". Bắt đầu bằng **một điều trông vô lý mà đúng**:

- Nợ 40 nghìn tỷ nhưng vẫn vay tiếp được, lãi suất vẫn thấp
- Công ty lỗ 10 năm vẫn được định giá 90 tỷ
- Một người bị sa thải lại thành tỷ phú

Nghịch lý là thứ giữ người xem. Không có nghịch lý thì không có video.

### R2. Ba loại nguồn — phải có cả ba

| Loại | Dùng để | Ví dụ nguồn |
|---|---|---|
| **Số liệu gốc** (primary) | mọi con số trong kịch bản | Bộ Tài chính Mỹ (Treasury), CBO, BLS, FRED, IMF, World Bank, báo cáo thường niên/SEC 10-K, bản án toà, hồ sơ công bố |
| **Tường thuật** (secondary) | bối cảnh, nhân quả, trích dẫn | báo lớn, sách, phỏng vấn, hồi ký |
| **Tư liệu hình ảnh** | ảnh thật để vẽ keyframe | Wikimedia Commons, NASA, Smithsonian, Internet Archive |

**Chỉ dùng số liệu gốc cho con số.** Báo lớn hay sai khi trích lại, và cái sai được nhân
bản khắp nơi nên trông như đúng.

### R3. Luật hai nguồn

Mỗi con số phải xuất hiện ở **hai nguồn độc lập**. Nếu chỉ một:

- hoặc ghi rõ **"ước tính"** / **"theo X"** trong câu thoại
- hoặc **bỏ con số đó**, đổi sang cách nói định tính

Không có ngoại lệ cho con số nằm trong hook. Hook sai thì cả video sai.

### R4. Năm câu hỏi cho mỗi con số

Trước khi đưa một con số vào kịch bản, trả lời được:

1. **Ai công bố?** (cơ quan, không phải "theo báo chí")
2. **Công bố khi nào?** — số 2023 không dùng cho video 2026 nếu có số mới hơn
3. **Định nghĩa gì?** — "nợ công" là nợ liên bang hay tổng nợ? gồm nợ nội bộ chính phủ không?
4. **Có nguồn khác nói khác không?** — nếu có, nêu khoảng, đừng chọn số đẹp nhất
5. **Nếu sai thì thiệt hại bao nhiêu?** — con số trung tâm của hook thì phải chắc gấp đôi

### R5. Tìm một cảnh cụ thể, không chỉ con số

Video cần **hình**. Một con số không vẽ được. Phải tìm được ít nhất một cảnh:

- có người, có hành động, có địa điểm
- ví dụ: "tháng 8/2025, nợ vượt 40 nghìn tỷ, Bộ Tài chính phải mở phiên đấu giá trái phiếu
  bổ sung giữa kỳ" — vẽ được: phòng đấu giá, màn hình, người bấm nút

Nếu research không ra được cảnh nào, chủ đề đó chưa làm được — dừng lại, đổi góc.

### R6. Ghi sổ nguồn (fact ledger)

Xuất ra một file markdown cạnh outline, theo đúng kiểu các outline cũ đã làm
(`docs/script_outlines/*.md` có mục "Nhật ký fact-check"):

```markdown
| # | Câu sẽ nói trong kịch bản | Dữ kiện | Nguồn | Ngày | Tin cậy |
|---|---|---|---|---|---|
| 1 | "trả hơn một nghìn tỷ đô tiền lãi" | $1.13T FY2025 | Treasury MTS | 2026-11 | cao |
| 2 | "nhiều hơn ngân sách quốc phòng" | $916B FY2025 | CBO | 2026-11 | cao |
| 3 | "40 nghìn tỷ" | $40.1T | Treasury Debt to the Penny | 2026-08 | cao |
```

Cột "Tin cậy": `cao` (2 nguồn gốc), `trung bình` (1 nguồn gốc), `thấp` (chỉ báo chí — **không
được dùng trong hook**).

## Giai đoạn W — Viết

### W1. Hook: bốn câu, mỗi câu ngắn hơn câu trước

Đo từ video 362k view cùng ngách:

> America owes more than forty trillion dollars, and everyone in Washington knows the
> government is never paying it back. *(khẳng định + đặt cược)*
> This year, Uncle Sam spent over one trillion dollars on interest alone. *(con số)*
> That is more than the entire budget for the American military. *(so sánh cụ thể)*
> More than every aircraft carrier, fighter jet, and soldier combined. *(leo thang)*

Công thức: **khẳng định → đặt cược → so sánh cụ thể → leo thang**. Bốn câu, không câu nào
dài hơn 25 từ, câu cuối là câu mạnh nhất.

### W2. Số viết bằng chữ, không viết bằng chữ số

Kênh chuẩn: **0,3 chữ số / 1000 từ**. Script nội bộ đang có: **26,8**.

| Sai | Đúng |
|---|---|
| `$40 trillion` | `forty trillion dollars` |
| `1939 to 1945` | `nineteen thirty-nine to nineteen forty-five` |
| `70-85 million` | `seventy to eighty-five million` |
| `3%` | `three percent` |

Lý do: TTS đọc số dễ sai, và người nghe không "thấy" được chữ số — họ chỉ nghe.

### W3. Câu 10–14 từ

Kênh chuẩn: trung bình **11,2 từ/câu**. Một ý một câu. Câu quá 26 từ thì TTS mất hơi và
phụ đề tràn màn hình.

### W4. Mật độ đo được

| Chỉ số | Khoảng tốt | Kênh chuẩn |
|---|---|---|
| Câu hỏi / 1000 từ | 6–9 | 8,8 |
| "you" / 1000 từ | 5–15 | 5,4 (Paper Billions) · 18,6 (Graham) |
| Số / 1000 từ | 0–5 | 0,3 |

### W5. Độ dài

| Mục tiêu | Từ | Phút |
|---|---|---|
| Ngắn | 1.800–2.200 | 12–14 |
| **Chuẩn** | **3.000–3.500** | **18–24** |
| Dài | 4.000+ | 25+ |

Script 1.900 từ chỉ có 1 mid-roll ad. 3.500 từ có 2–3. Cùng công sản xuất, khác doanh thu.

## Giai đoạn N — Nộp

1. Chấm kịch bản nháp **trước khi tạo job** (không cần item):

```bash
curl -s -X POST -H "$H" -H "Content-Type: application/json" \
  -d '{"shots":[{"index":1,"narration":"...","visual_prompt":"...","shot_type":"scene"}]}' \
  https://vidfac.gacdero.vn/api/v1/script/rubric/check
```

Trả `{"violations":{"2":[{code,severity,detail}]},"blocking":N,"clean":bool}`. Sửa hết `hard`
rồi mới tạo job. Job đã có thì chấm bằng `GET /api/v1/todos/{item}/script/rubric`.
2. Nộp shots kèm `narration`, `visual_prompt`, `shot_type`, và `character_ids` nếu có nhân vật.
3. Nộp kèm fact ledger (file markdown).
4. Sửa script sau khi đã nộp: `PATCH /todos/{item}/shots/{i}/script` → cần 2 phiếu duyệt →
   `POST /todos/{item}/audio/rebuild`.

## Cấm

1. **Bịa số.** Không có nguồn thì không có con số. Nói định tính.
2. **Dùng số không rõ định nghĩa.** "Nợ 40 nghìn tỷ" mà không biết gồm những gì là vô nghĩa.
3. **Copy tiêu đề kênh khác.** Đo được: 4 kênh đăng y nguyên tiêu đề "How America Plans to
   Erase $40 Trillion in Debt" nhận 0, 1, 4 và 9 view. Tiêu đề không tạo ra view.
4. **Nhồi sự kiện không phục vụ nghịch lý.** Mỗi đoạn phải trả lời "cái này chứng minh gì".
5. **Filler mở bài.** "In this video we will explore…", "Let's dive in…" — cắt hết.
6. **Viết hoa sai / chữ thường sau dấu chấm.** Rubric chặn (`LOWERCASE_START`).

## Checklist trước khi nộp

- [ ] Có một nghịch lý phát biểu được trong một câu
- [ ] Mọi con số có 2 nguồn gốc, hoặc đã ghi "ước tính"
- [ ] Có ít nhất một cảnh cụ thể vẽ được
- [ ] Số viết bằng chữ, không bằng chữ số
- [ ] Câu trung bình 10–14 từ, không câu nào > 26 từ
- [ ] Không câu nào bắt đầu bằng chữ thường
- [ ] Độ dài 3.000–3.500 từ (nếu nhắm 18–24 phút)
- [ ] Fact ledger đã ghi
- [ ] `GET /script/rubric` trả `blocking: 0`
