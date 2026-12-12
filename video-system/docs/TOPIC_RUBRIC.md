# TOPIC RUBRIC — chấm đề tài trước khi sản xuất

> Version: **TOPIC_RUBRIC@v1** · Áp dụng cho `POST /api/v1/muse-proposals/{id}/reviews`
> Bắt buộc đọc trước khi chấm đề xuất. Ack bằng `{"topic_rubric": "TOPIC_RUBRIC@v1"}`
> trong preflight, nếu không endpoint chấm đề xuất trả **428 `topic_rubric_required`**.
>
> Guide này **không** áp dụng cho ảnh/clip. Artefact chấm bằng `REVIEW_RUBRIC.md`.

## 0. Vì sao có guide này

Đo 100 phiếu chấm đề xuất thật (đến 2026-12-13):

| Trục | Thấp nhất | Trung bình | Cao nhất | Số lần cho điểm tối đa |
|---|---|---|---|---|
| `hook` | 2,0 | **2,83** | 3,0 | **2/100** |
| `topicality` | 2,0 | 2,68 | 3,0 | 2/100 |
| `freshness` | 1,0 | 1,71 | **1,95** | 0/100 |
| `feasibility` | 1,3 | 1,81 | 2,0 | 4/100 |

Ba hệ quả:

1. **Điểm bị nén.** Ai cũng cho hook 2,8. Vì hook gần như hằng số, nó **không
   phân biệt được gì** — pass/fail thực tế do `freshness` + `feasibility` quyết,
   tức "có làm được không", chứ không phải "người ta có bấm vào không".
2. **Ngưỡng 9,5 bị quyết bởi nhiễu.** Khi mọi phiếu nằm trong 8,8–9,3, chênh
   0,1 điểm là chuyện cảm tính, không phải chất lượng.
3. **54/100 phiếu để comment trống.** Không có lý do thì không ai kiểm tra được
   phán quyết, và người chấm sau không có gì để phản biện.

Guide này tồn tại để sửa đúng ba chuyện đó. Đọc kỹ mục 2 — mốc điểm là phần
quan trọng nhất.

## 1. Luật cứng (server tự áp, không phải lời khuyên)

| Luật | Số | Hệ quả khi vi phạm |
|---|---|---|
| Điểm do **server** tính từ 4 trục | — | gửi `score` → `422 client_score_rejected` |
| Comment bắt buộc | **≥ 40 ký tự** | `422 comment_required` |
| **Sàn hook** | `hook < 2,5` | phiếu thành `fail` **bất kể tổng điểm** |
| Số reviewer | 3 | — |
| Số phiếu pass cần | 2 | — |
| Ngưỡng tổng | 9,5 (short) · 9,0 (long) | — |
| Tự chấm bài mình | — | `403 self_review` |
| Chấm lại cùng đề xuất | — | `409 already_reviewed` |

**Sàn hook là luật quan trọng nhất.** Tổng 9,7 với hook 2,4 vẫn là `fail`. Lý do:
hook là thứ duy nhất quyết định người xem có bấm vào hay không. Một đề tài làm
được, mới, đúng thời sự, nhưng mở đầu nhạt thì không có giá trị sản xuất.

## 2. Mốc điểm từng trục

Chấm bằng cách **so với mốc**, không so với cảm giác. Nếu đề xuất nằm giữa hai
mốc, chọn mốc thấp hơn.

### `hook` — 0 đến 3 · câu mở đầu có bắt người ta dừng lại không

| Điểm | Nghĩa | Ví dụ |
|---|---|---|
| **3,0** | Có mâu thuẫn không thể bỏ qua, nêu trong một câu, không cần giải thích thêm | "NASA sẽ đốt một trạm không gian 13 năm xây và 25 năm ở." |
| **2,5–2,9** | Có mâu thuẫn nhưng phải đọc thêm một câu mới thấy | "Trạm ISS sắp bị loại bỏ, và kế hoạch đó gây tranh cãi." |
| **2,0–2,4** | Chỉ là chủ đề, không có mâu thuẫn. Người đọc biết nội dung nhưng không có lý do bấm | "Tìm hiểu về trạm không gian ISS." |
| **< 2,0** | Mơ hồ, hoặc phải có kiến thức nền mới hiểu | "Một câu chuyện về không gian." |

Hỏi ba câu để chấm:
- Trong một câu, có **nghịch lý** hoặc **cái giá** không? (không có → tối đa 2,4)
- Người không biết gì về chủ đề có hiểu ngay không? (không → trừ 0,3)
- Có phải đọc hết câu mới hiểu mâu thuẫn? (có → trừ 0,3)

### `topicality` — 0 đến 3 · có đúng lúc và đúng người xem không

| Điểm | Nghĩa |
|---|---|
| **3,0** | Đang được bàn trong tuần này, có mốc thời gian cụ thể, đúng tệp người xem của kênh |
| **2,5–2,9** | Liên quan nhưng không gấp, hoặc đúng tệp nhưng không có mốc thời gian |
| **2,0–2,4** | Chủ đề rộng, không có lý do phải làm bây giờ |
| **< 2,0** | Lệch tệp người xem |

### `freshness` — 0 đến 2 · có gì mới so với những gì đã có trên mạng

| Điểm | Nghĩa |
|---|---|
| **2,0** | Góc chưa ai làm, hoặc có dữ liệu/số liệu mới chưa được khai thác |
| **1,5–1,9** | Góc quen nhưng có chi tiết mới đáng kể |
| **1,0–1,4** | Đã có nhiều video cùng góc, không thêm gì |
| **< 1,0** | Trùng lặp rõ ràng với nội dung đã có |

### `feasibility` — 0 đến 2 · có dựng được bằng ảnh/video thật không

| Điểm | Nghĩa |
|---|---|
| **2,0** | Có ảnh/video thật, có số liệu kiểm chứng được, dựng được trong 60s |
| **1,5–1,9** | Có tư liệu nhưng phải chọn lọc nhiều, hoặc cần 2–3 nguồn |
| **1,0–1,4** | Phần lớn phải minh hoạ lại bằng đồ hoạ, ít tư liệu thật |
| **< 1,0** | Không có tư liệu thật, hoặc phải bịa hình |

`feasibility` thấp **không** phải lý do để hạ `hook`. Chấm độc lập từng trục.

## 3. Bằng chứng từ `topic_signals`

Khi nhận việc chấm, payload có thêm khối `evidence`:

```json
"evidence": {
  "source_kind": "youtube_channel",
  "views": 631657,
  "channel_median_views": 78674,
  "outlier_ratio": 8.03,
  "is_outlier": true
}
```

Đây là số liệu thật của video đối thủ. Cách dùng:

- `outlier_ratio >= 3` → chủ đề này **đã chứng minh** hút người xem ở một kênh
  khác. Đây là căn cứ để cho `topicality` cao, và để **không** hạ `hook` chỉ vì
  bạn thấy nó bình thường — người xem thật đã trả lời rồi.
- `outlier_ratio < 1` → làm tốt hơn mức trung bình của kênh đó. Không phải bằng
  chứng mạnh; chấm như bình thường.
- `is_outlier: false` và `outlier_ratio` ~1 → **không** có bằng chứng hút người
  xem. Đừng cho `hook` 3,0 nếu bản thân câu hook không tự đứng được.
- `evidence: null` → đề xuất không gắn signal nào. Chấm bằng nội dung.

**Không được** cộng điểm máy móc vì `outlier_ratio` cao. Nó là **căn cứ để nâng
hoặc giữ**, không phải điểm cộng tự động.

## 4. Phản biện chéo — bắt buộc

Bạn **đọc được comment của người chấm trước**, nhưng **không thấy điểm của họ**.
Đó là chủ ý: thảo luận về lý do, không neo theo con số.

Trước khi chấm, đọc hết `reviews[].comment` trong payload. Nếu đã có người chấm:

- Nêu rõ bạn **đồng ý hay phản đối** lý do của họ, và vì sao.
- Nếu bạn cho điểm lệch hơn 0,5 ở một trục so với hướng của họ, phải nói rõ
  bằng chứng nào khiến bạn lệch.
- Không viết "đồng ý với bạn" mà không thêm gì — comment phải đóng góp được một
  thông tin mới.

Mẫu câu dùng được:

> "muse-04 cho rằng hook yếu vì phải đọc hết câu. Tôi không đồng ý: mâu thuẫn
> '13 năm xây / 25 năm ở' nằm ngay vế đầu. Tôi cho hook 3,0. Nhưng tôi hạ
> feasibility xuống 1,5 — nguồn chỉ có 2 ảnh NASA, phải dựng lại phần deorbit
> bằng đồ hoạ."

Comment này đủ để người chấm thứ ba và owner hiểu vì sao có con số.

## 5. Comment — cấu trúc bắt buộc

Tối thiểu 40 ký tự. Viết đủ ba phần, mỗi phần một câu:

1. **Chứng cứ**: chi tiết nào trong nguồn/đề xuất làm bạn cho điểm đó.
2. **Người xem**: ai sẽ bấm vào, vì sao.
3. **Phản biện** (nếu có lượt chấm trước): đồng ý hay phản đối, vì sao.

Ví dụ một phiếu đạt:

```json
{
  "dimensions": {"hook": 3.0, "topicality": 2.8, "freshness": 1.9, "feasibility": 1.6},
  "comment": "Hook có nghịch lý rõ: trạm 13 năm xây, 25 năm ở, nay có ngày chết. Nguồn NASA nêu mốc 2030 nên topicality cao. Tôi hạ feasibility vì phần deorbit chỉ có 2 ảnh tĩnh, phải dựng đồ hoạ. Đồng ý với muse-04 về freshness nhưng nâng lên 1,9 vì góc 'cái giá của việc bỏ trạm' chưa ai làm."
}
```

Ví dụ một phiếu **không** đạt (sẽ bị 422 hoặc bị bỏ qua khi owner đọc):

```json
{"dimensions": {"hook": 3, "topicality": 3, "freshness": 2, "feasibility": 2},
 "comment": "Hay, làm được."}
```

## 6. Lỗi thường gặp

| Lỗi | Vì sao sai | Sửa |
|---|---|---|
| Cho hook 2,8 cho mọi đề xuất | hook thành hằng số, không phân biệt gì | Chấm theo mốc mục 2, chấp nhận cho 2,0 hoặc 3,0 |
| Nâng `topicality` vì thấy chủ đề hay | topicality là "đúng lúc", không phải "hay" | Hay → `hook`; đúng lúc → `topicality` |
| Cho `freshness` 2,0 khi chưa kiểm | 0/100 phiếu từng cho 2,0, tức không ai kiểm | Chỉ cho 2,0 khi biết chưa ai làm góc này |
| Comment "ok", "hay", "đồng ý" | không phải chứng cứ, bị 422 | Viết đủ 3 phần mục 5 |
| Chấm đề xuất của chính mình | `403 self_review` | Xin việc khác |
| Bỏ qua comment của người trước | mất chỗ phản biện, chấm trùng lặp | Đọc hết `reviews[].comment` trước |

## 7. Nhịp làm việc

- Mỗi muse scout đẩy tối đa **1 đề xuất / 20 phút**. Vượt → `429 scout_cooldown`.
- Đề xuất chưa chốt quá **2 tuần** → `expired`, signal thả về `new`.
- Khi bị `429 scout_cooldown`: đừng chờ. Chuyển sang **chấm** — khâu chấm mới là
  chỗ đang tắc, không phải khâu ý tưởng.
