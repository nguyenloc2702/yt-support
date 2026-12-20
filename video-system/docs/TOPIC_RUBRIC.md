# TOPIC RUBRIC — chấm đề tài trước khi sản xuất

> Version: **TOPIC_RUBRIC@v2** (2026-12-20) · Áp dụng cho `POST /api/v1/muse-proposals/{id}/reviews`
> Bắt buộc đọc trước khi chấm đề xuất. Ack bằng `{"topic_rubric": "TOPIC_RUBRIC@v2"}`
> trong preflight, nếu không endpoint chấm đề xuất trả **428 `topic_rubric_required`**.
> (Ack v1 cũ vẫn được chấp nhận trong chu kỳ chuyển tiếp, có cảnh báo log — hãy ack lại v2.)
>
> **v2 thay đổi gì:** thêm mục 3 "Demand evidence (heat)" — người chấm nhận
> `evidence.heat` do server tính và **bắt buộc gửi `heat_check: "hot" | "not_hot"`**
> trong mỗi phiếu chấm. Thiếu/sai → `422`. `not_hot` là khai báo audit (không ép
> `fail`): cổng chặn nằm ở `_settle` — mode `on`: đủ 2 phiếu pass nhưng heat không
> `hot` → `parked` (thả signal về `new`, admin re-check); mode `shadow`: chỉ log
> `would_park`, vẫn `awaiting_owner` để đo yield.
>
> Guide này **không** áp dụng cho ảnh/clip. Artefact chấm bằng `REVIEW_RUBRIC.md`.

## 0. Vì sao có guide này

Đo **96 phiếu chấm đúng bộ trục** trên prod, snapshot `2026-12-13 09:50`.

> Toàn bộ **162/162** đề xuất hiện có là `mode="long_video"`, nên rubric đang chạy
> thật là bộ long — `paradox_hook / visualizability / data_richness /
> evergreen_appeal`, ngưỡng tổng **9,0**. Bộ short (`hook / topicality /
> freshness / feasibility`, ngưỡng 9,5) có trong code nhưng chưa dùng. Nếu sau
> này có đề xuất short, các mốc ở mục 2 áp dụng y hệt, chỉ đổi tên trục.

| Trục | Thấp nhất | Trung bình | Cao nhất | Số lần đạt trần |
|---|---|---|---|---|
| `paradox_hook` (trần 3) | 2,5 | **2,80** | 3,0 | **1/96** |
| `visualizability` (trần 3) | 1,0 | 2,29 | 2,8 | 0/96 |
| `data_richness` (trần 2) | 0,8 | 1,61 | 2,0 | 1/96 |
| `evergreen_appeal` (trần 2) | 1,6 | 1,82 | 2,0 | 20/96 |

Ba hệ quả:

1. **Điểm bị nén.** `paradox_hook` dồn vào 2,8 (44 phiếu) và 2,9 (27 phiếu) —
   gần như không phân biệt gì, và chỉ 1/96 chạm trần. `visualizability` còn tệ
   hơn: không phiếu nào chạm trần, cao nhất 2,8. Nghĩa là pass/fail thực tế do
   `data_richness` + `evergreen_appeal` quyết, chứ không phải trục nói về sức hút.
2. **Ngưỡng 9,0 bị quyết bởi nhiễu.** Tổng trung bình 8,52, ngưỡng 9,0 — chỉ
   cần lệch 0,5 điểm là đổi kết quả, mà thang đo thì nén.
3. **Comment trống.** Snapshot đầu (100 phiếu) có 54 phiếu để trống hoàn toàn.
   Không có lý do thì không ai kiểm tra được phán quyết, và người chấm sau không
   có gì để phản biện.

Guide này tồn tại để sửa đúng ba chuyện đó. Đọc kỹ mục 2 — mốc điểm là phần
quan trọng nhất.

Phân bố `paradox_hook`: 2,5→1 · 2,6→1 · 2,7→21 · **2,8→44** · **2,9→27** · 3,0→1.
Sàn được đặt tại **2,9** — đúng chỗ phân bố tách đôi, không phải số tuỳ ý. Hệ
quả: **67/96 (70%) phiếu hiện có dưới sàn**. Sàn 2,5 cũ lật 0 phiếu, tức trước
đây luật này không chặn được gì.

> **Một lỗi đã sửa, ghi lại để không tái diễn:** 136 phiếu trước 03:02 hôm nay
> được chấm bằng bộ trục SHORT trên đề xuất LONG, nên sàn rơi vào `hook` do
> người chấm tự đặt thay vì `paradox_hook`. Từ bản này server chọn rubric theo
> `mode`, và gửi sai bộ trục trả `422`. Đừng chấm đề xuất long bằng bộ short.

## 1. Luật cứng (server tự áp, không phải lời khuyên)

| Luật | Số | Hệ quả khi vi phạm |
|---|---|---|
| Điểm do **server** tính từ 4 trục | — | gửi `score` → `422 client_score_rejected` |
| Comment bắt buộc | **≥ 40 ký tự** | `422 comment_required` |
| **Sàn hook** | `hook < 2,9` | phiếu thành `fail` **bất kể tổng điểm** |
| **Sàn thời lượng** | `target_seconds < 600` (10 phút) | phiếu thành `fail` **bất kể tổng điểm**; đề xuất mới dưới 600s bị `422` ngay lúc tạo |
| Số reviewer | 3 | — |
| Số phiếu pass cần | 2 | — |
| Ngưỡng tổng | **9,0 (long — đang dùng)** · 9,5 (short — chưa dùng) | — |
| Tự chấm bài mình | — | `403 self_review` |
| Chấm lại cùng đề xuất | — | `409 already_reviewed` |
| **Khai heat check** (mode `shadow`/`on`) | gửi `heat_check: "hot"` hoặc `"not_hot"` khớp `evidence.heat.tier` server tính | thiếu/sai → `422 heat_check_required`; lệch tier → `422 heat_check_mismatch`; `not_hot` không ép fail — cổng chặn ở `_settle` (`on` → `parked`, `shadow` → log `would_park`) |

**Sàn hook là luật quan trọng nhất.** Tổng 9,7 với hook 2,8 vẫn là `fail`. Lý do:
hook là thứ duy nhất quyết định người xem có bấm vào hay không. Một đề tài làm
được, mới, đúng thời sự, nhưng mở đầu nhạt thì không có giá trị sản xuất.

**Sàn thời lượng** đứng ngang hàng: đề xuất `long_video` dưới 10 phút (600s) thì
`fail`, dù điểm bao nhiêu. 480s (8 phút) không đủ chỗ cho một nghịch lý, dẫn
chứng và kết — đó là lý do phần lớn đề xuất cũ bị loại khi áp luật này.

## 2. Mốc điểm từng trục

Chấm bằng cách **so với mốc**, không so với cảm giác. Nếu đề xuất nằm giữa hai
mốc, chọn mốc thấp hơn.

### `paradox_hook` (long) — 0 đến 3 · câu mở đầu có bắt người ta dừng lại không

Đề xuất short dùng tên `hook` với mốc y hệt. Toàn bộ đề xuất hiện tại là long,
nên trục cần chấm là `paradox_hook`; gửi `hook` cho đề xuất long sẽ bị `422`.

| Điểm | Nghĩa | Ví dụ |
|---|---|---|
| **3,0** | Nghịch lý nằm ngay trong câu đầu, không cần giải thích thêm → **đạt** | "NASA sẽ đốt một trạm không gian 13 năm xây và 25 năm ở." |
| **2,9 – 2,99** | Mâu thuẫn hiện rõ ngay câu đầu, chỉ cần đọc đúng một câu → **đạt (2,9 là ngưỡng)** | "Trạm ISS 13 năm xây, 25 năm ở, nay có ngày bị đốt." |
| **dưới 2,9** (kể cả 2,8) | Phải đọc thêm một hai câu mới thấy mâu thuẫn, hoặc chỉ là chủ đề → **trượt, bất kể tổng điểm** | "Trạm ISS sắp bị loại bỏ, và kế hoạch đó gây tranh cãi." |
| **< 2,0** | Mơ hồ, hoặc phải có kiến thức nền mới hiểu → **trượt** | "Một câu chuyện về không gian." |

> **2,8 và 2,9 khác nhau ở đâu?** Đây là chỗ phân bố tách đôi (44 phiếu ở 2,8,
> 27 phiếu ở 2,9), nên nó là quyết định thật của mỗi phiếu. 2,9 = mâu thuẫn **tự
> đứng được trong một câu**, người không biết gì về chủ đề vẫn thấy lạ. 2,8 = câu
> đó vẫn cần thêm một câu nữa mới thành mâu thuẫn. Nếu phải cân, đọc to câu hook
> lên: người nghe có hỏi "sao lại thế?" ngay không? Có → 2,9. Không → 2,8.

Hỏi ba câu để chấm:
- Trong MỘT câu, có **nghịch lý** hoặc **cái giá** không? (không có → tối đa 2,8, tức trượt)
- Người không biết gì về chủ đề có hiểu ngay không? (không → trừ 0,3)
- Có phải đọc hết câu mới hiểu mâu thuẫn? (có → trừ 0,3)

### `visualizability` (long) — 0 đến 3 · có dựng được bằng hình thật không

Đo thật: tb **2,29**, cao nhất 2,8, **0/96 chạm trần** — trục này đang bị cho thấp
một cách máy móc. Chấm theo mốc:

| Điểm | Nghĩa |
|---|---|
| **3,0** | Mỗi luận điểm chính có một hình cụ thể, có tư liệu thật, dựng được trong 60s |
| **2,5–2,9** | Phần lớn dựng được bằng tư liệu thật, 1–2 chỗ phải dùng đồ hoạ |
| **2,0–2,4** | Nửa số cảnh phải minh hoạ lại; tư liệu thật chỉ để trang trí |
| **< 2,0** | Phải bịa hình, hoặc không có tư liệu nào dùng được |

### `data_richness` (long) — 0 đến 2 · có số liệu kiểm chứng được không

Đo thật: tb **1,61**, thấp nhất 0,8, **1/96 chạm trần**. Đây là trục kéo tổng
xuống nhiều nhất — chấm đúng nó là cách giảm tỉ lệ đạt mà không cần hạ hook.

| Điểm | Nghĩa |
|---|---|
| **2,0** | ≥ 2 số liệu có nguồn kiểm chứng được, và mỗi số gắn với một mốc/so sánh |
| **1,5–1,9** | 1–2 số liệu, có nguồn nhưng chưa đối chiếu được |
| **1,0–1,4** | Chỉ có số liệu tự khai trong đề xuất, không nguồn |
| **< 1,0** | Không có số liệu nào, hoặc số liệu vô nghĩa với câu chuyện |

### `evergreen_appeal` (long) — 0 đến 2 · còn đáng xem sau 6 tháng không

Đo thật: tb **1,82**, **20/96 chạm trần** — trục duy nhất được cho trần tương đối
rộng rãi. Đừng cho 2,0 chỉ vì chủ đề "không lỗi thời".

| Điểm | Nghĩa |
|---|---|
| **2,0** | Câu chuyện vẫn đúng và vẫn lạ sau 6 tháng; không phụ thuộc tin nóng |
| **1,5–1,9** | Còn xem được, nhưng mất một phần lý do nếu tin cũ đi |
| **1,0–1,4** | Chỉ có giá trị trong tuần này |
| **< 1,0** | Chết cùng bản tin |

### Bộ short (chưa dùng, giữ để tham chiếu)

Nếu sau này có đề xuất `mode="news"`, bốn trục là `hook` (mốc y hệt
`paradox_hook` ở trên), `topicality` 3, `freshness` 2, `feasibility` 2 — ngưỡng
tổng 9,5.

`topicality` — 0 đến 3 · có đúng lúc và đúng người xem không

| Điểm | Nghĩa |
|---|---|
| **3,0** | Đang được bàn trong tuần này, có mốc thời gian cụ thể, đúng tệp người xem của kênh |
| **2,5–2,9** | Liên quan nhưng không gấp, hoặc đúng tệp nhưng không có mốc thời gian |
| **2,0–2,4** | Chủ đề rộng, không có lý do phải làm bây giờ |
| **< 2,0** | Lệch tệp người xem |

`freshness` — 0 đến 2 · có gì mới so với những gì đã có trên mạng

| Điểm | Nghĩa |
|---|---|
| **2,0** | Góc chưa ai làm, hoặc có dữ liệu/số liệu mới chưa được khai thác |
| **1,5–1,9** | Góc quen nhưng có chi tiết mới đáng kể |
| **1,0–1,4** | Đã có nhiều video cùng góc, không thêm gì |
| **< 1,0** | Trùng lặp rõ ràng với nội dung đã có |

`feasibility` — 0 đến 2 · có dựng được bằng ảnh/video thật không

| Điểm | Nghĩa |
|---|---|
| **2,0** | Có ảnh/video thật, có số liệu kiểm chứng được, dựng được trong 60s |
| **1,5–1,9** | Có tư liệu nhưng phải chọn lọc nhiều, hoặc cần 2–3 nguồn |
| **1,0–1,4** | Phần lớn phải minh hoạ lại bằng đồ hoạ, ít tư liệu thật |
| **< 1,0** | Không có tư liệu thật, hoặc phải bịa hình |

`feasibility` thấp **không** phải lý do để hạ hook. Chấm độc lập từng trục.

## 3. Bằng chứng từ `topic_signals` + Demand evidence (heat)

Khi nhận việc chấm, payload có thêm khối `evidence`:

```json
"evidence": {
  "source_kind": "youtube_channel",
  "views": 631657,
  "channel_median_views": 78674,
  "outlier_ratio": 8.03,
  "is_outlier": true,
  "heat": {
    "score": 55.0,
    "tier": "hot",
    "breakdown": {
      "yt_outlier": {"points": 40, "raw": {"is_outlier": true, "views": 631657, "outlier_ratio": 8.03}},
      "hn": {"points": 20, "raw": {"points": 412}},
      "news": {"points": 25, "raw": {"outlets": 34}},
      "freshness": {"points": 10, "raw": {"age_hours": 18.4}},
      "errors": {}
    },
    "sources": ["youtube_channel", "hn_algolia", "google_news"],
    "checked_at": 1797742082.4
  }
}
```

### 3.1 Cách dùng số liệu outlier (giữ nguyên)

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

### 3.2 Heat score 0–100 — bằng chứng nhu cầu (v2)

Server tự tính heat cho signal của đề tài (cache 2h, lưu trong `evidence.heat`).
Từ 2026-12-20 nguồn gồm **4 thành phần keyless** (Reddit bị chặn 403 và GDELT
timeout/429 từ VPS nên đã thay bằng Google News RSS):

| Thành phần | Điểm tối đa | Cách tính |
|---|---|---|
| `yt_outlier` | 40 | Video kênh cùng ngách `is_outlier=true`, views ≥ 100k: `min(40, 20 × outlier_ratio)` |
| `hn` | 20 | Điểm Hacker News cao nhất (Algolia): ≥300 → 20; 100–299 → 12; 30–99 → 6 |
| `news` | 25 | Số outlet báo khác nhau đưa tin trong 48h (Google News RSS, title trùng ≥2 token): ≥25 → 25; 10–24 → 15; 3–9 → 8. Với proposal `muse_scout`, server ưu tiên `metrics_json.original_title` (`evidence.title` muse gửi) thay cho title hook |
| `freshness` | 10 | Tuổi signal: ≤48h → 10; ≤7 ngày → 6; ≤14 ngày → 3 |

Ngưỡng: **`hot` ≥ 55** · `warm` 35–54 · `cold` < 35. Nguồn lỗi → thành phần đó 0
điểm, có ghi trong `breakdown.errors` (không chặn oan).

### 3.3 Luật `heat_check` (bắt buộc khi mode `shadow`/`on`)

Mỗi phiếu chấm gửi kèm:

```json
{
  "dimensions": {"paradox_hook": 3.0, "visualizability": 2.8, "data_richness": 1.8, "evergreen_appeal": 1.8},
  "heat_check": "hot",
  "comment": "..."
}
```

- `heat_check` phải khớp `evidence.heat.tier`: tier `hot` → `"hot"`, còn lại
  (`warm`/`cold`, hoặc đề xuất không có signal) → `"not_hot"`.
- Thiếu hoặc giá trị khác → `422 heat_check_required`.
- Lệch với tier server tính tại thời điểm nhận phiếu → `422 heat_check_mismatch`
  (kèm tier/score server) — đọc lại `evidence.heat` rồi gửi lại, **không đoán**.
- `"not_hot"` → phiếu vẫn chấm theo 4 trục + sàn hook + sàn thời lượng như bình
  thường; `heat_check` được lưu vào phiếu để audit. **Không** tự ép `fail` —
  nếu 4 trục đạt thì proposal đi tới `_settle`, nơi cổng heat quyết định:
  - mode `on`: đủ 2 phiếu pass nhưng tier không `hot` → proposal sang **`parked`**
    (thả signal về `new`, không tới owner, hiện trong mục Parked của web; admin
    bấm **Re-check heat** — nếu lúc đó `hot` thì proposal về lại `awaiting_owner`).
  - mode `shadow`: vẫn `awaiting_owner` nhưng ghi log `would_park` để đo yield
    (chưa chặn gì — đây là chế độ đo trước khi bật `on`).
- `"hot"` → như trên; `_settle` vẫn tự tính lại heat (không tin phiếu): tier `hot`
  → `awaiting_owner` + Telegram (kèm heat score).
- `heat_check` lệch tier server tại thời điểm nhận phiếu → `422 heat_check_mismatch`
  (kể cả khi bạn cố gửi `"hot"` cho đề tài `warm`/`cold`).

### 3.4 Bẫy outlier

Outlier của đối thủ = đã có người làm → reviewer vẫn phải đối chiếu **góc khác
video gốc** (ghi vào comment). Heat cao là điều kiện cần để đề tài được xét,
không thay thế việc chấm 4 trục.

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
| Cho hook 2,8 cho mọi đề xuất | 2,8 nay là **trượt** (dưới sàn 2,9); hook thành hằng số và mọi đề xuất đều rớt | Phải chọn giữa 2,9 và 3,0; nếu chọn 2,9 thì câu mở đầu phải tự đứng được |
| Nâng `topicality` vì thấy chủ đề hay | topicality là "đúng lúc", không phải "hay" | Hay → `hook`; đúng lúc → `topicality` |
| Cho `freshness` 2,0 khi chưa kiểm | 0/100 phiếu từng cho 2,0, tức không ai kiểm | Chỉ cho 2,0 khi biết chưa ai làm góc này |
| Comment "ok", "hay", "đồng ý" | không phải chứng cứ, bị 422 | Viết đủ 3 phần mục 5 |
| Chấm đề xuất của chính mình | `403 self_review` | Xin việc khác |
| Quên `heat_check` hoặc gửi lệch tier | `422 heat_check_required` / `422 heat_check_mismatch` | Đọc `evidence.heat` trong payload, gửi `heat_check` đúng (`hot` chỉ khi tier `hot`) |
| Thấy đề tài hay nhưng heat `warm`/`cold` | gửi `not_hot` (phiếu vẫn có thể pass) | Đề xuất sẽ bị `parked` ở `_settle` (mode `on`) — ghi rõ trong comment vì sao 4 trục đạt nhưng thiếu bằng chứng nhu cầu |
| Bỏ qua comment của người trước | mất chỗ phản biện, chấm trùng lặp | Đọc hết `reviews[].comment` trước |

## 7. Nhịp làm việc

- Mỗi muse scout đẩy tối đa **1 đề xuất / 20 phút**. Vượt → `429 scout_cooldown`.
- Đề xuất chưa chốt quá **2 tuần** → `expired`, signal thả về `new`.
- Khi bị `429 scout_cooldown`: đừng chờ. Chuyển sang **chấm** — khâu chấm mới là
  chỗ đang tắc, không phải khâu ý tưởng.
