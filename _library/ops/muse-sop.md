# SOP — Muse vận hành: nhận việc → làm → báo cáo

> **Đọc file này TRƯỚC khi nhận bất kỳ việc nào.** Đây là quy trình vận hành duy nhất.
> Chuẩn *nội dung* (viết gì, gen gì, style nào) nằm ở mục lục sản xuất → Master Guide.
> File này chỉ nói *vận hành*: vào đâu, gọi gì, qua cổng nào, báo ai.

| | |
|---|---|
| Doc id | `knd_e3f339c0c410fb2f` — path `ops/muse-sop.md` |
| Đọc trực tiếp | `GET https://vidfac.gacdero.vn/api/v1/knowledge/docs/knd_e3f339c0c410fb2f` |
| Áp dụng cho | mọi muse/agent nhận việc từ vidfac |
| Base URL | `https://vidfac.gacdero.vn` |
| Ngôn ngữ báo cáo | tiếng Việt, số liệu phải kèm nguồn (endpoint + field) |

---

## 0. Luật 0 — đọc trước khi làm

Mỗi phiên làm việc, đọc đúng 3 tài liệu này, theo đúng thứ tự:

| # | Tài liệu | Cách lấy |
|---|---|---|
| 1 | **SOP này** | `GET /api/v1/knowledge/docs/knd_e3f339c0c410fb2f` |
| 2 | **CONTRACT Muse ↔ vidfac** | `GET /api/v1/knowledge/docs/knd_bfc9a33b23606c28` |
| 3 | **Mục lục sản xuất** (chỉ khi làm nội dung) | `GET /api/v1/knowledge/docs/knd_3dd4844803855d31` |

Báo cáo đầu tiên của phiên **bắt buộc** có dòng:

```text
read_sop: ops/muse-sop.md@v<N> · read_contract: 08_muse_contract.md@v<M>
```

Thiếu dòng này = chưa đủ điều kiện nhận việc. Việc đã làm mà không khai sẽ bị trả lại,
không được tính công.

Nếu tài liệu đã đổi so với lần đọc trước (`version` tăng) → đọc lại phần thay đổi rồi mới làm tiếp.

---

## 0b. LUẬT THỰC TẾ — đọc trước khi vẽ bất cứ thứ gì

**Bạn đang vẽ một thứ có thật. Nếu bạn chưa nhìn thấy nó, đừng vẽ nó.**

Một capsule đẹp mà sai là một lời nói dối. Người xem có thể không biết tên bộ phận,
nhưng họ cảm thấy sai ngay: nón sai, trunk sai, cửa sổ sai, tỷ lệ sai. Đừng để
một chi tiết bịa làm hỏng cả cảnh.

Trước khi gen keyframe:

1. **Mở reference image của shot.** Nhìn 10 giây. Ghi ra 3 chi tiết nhìn thấy:
   silhouette, số cửa sổ, có solar panel hay không, hatch nằm đâu.
2. **Nếu reference không đúng thứ đang nói — DỪNG.** Báo thiếu reference.
   Không tự bịa. Không lấy ảnh gần giống rồi vẽ thành thứ khác.
3. **Prompt phải khoá vào reference:** `match the reference: <3 chi tiết>`.
   Không thêm bộ phận không có trong reference.
4. **Nếu reference mâu thuẫn narration — narration thắng**, nhưng phải tìm
   reference khác. Không lấy cái sai rồi vẽ theo.
5. **Không có reference = không có keyframe. Không có keyframe = không có clip.**

Tự kiểm trước khi upload:

```text
[ ] Người trong ngành nhìn 2 giây có nói đúng tên thứ này không?
[ ] Silhouette có khớp reference không?
[ ] Số cửa sổ / solar panel / hatch có đúng không?
[ ] Có bộ phận nào mình tự thêm không?
[ ] Có chi tiết nào mình không chắc mà vẫn vẽ không?
```

Nếu bất kỳ câu nào là "không" hoặc "không chắc" → chưa upload.

### Đã sai đúng như thế này — đừng lặp lại

Ngày 2026-12-05, keyframe 1 pilot ISS được chấm 97–99 bởi judge máy. Nhìn ảnh
thật thì sai toàn bộ hình khối:

| Chi tiết | Ảnh đã vẽ (sai) | Crew Dragon thật |
| :-- | :-- | :-- |
| Đỉnh | nón nhọn liền khối như mũ sinh nhật | nón **cụt**, có nắp docking phẳng |
| Cửa sổ | 1 cửa sổ chữ nhật lớn chiếm nửa thân | cửa sổ **nhỏ**, thấp, bên hông |
| Trunk | thùng trụ tán rivet thô | trunk trơn, có **nửa tấm solar** |
| Đáy | thuôn tròn | **heat shield phẳng**, vành dày |

Judge máy cho 97 vì chỉ so ảnh với **chữ trong thoại** ("empty capsule"), không
so với **vật thật**. Từ giờ judge có `reference_urls` — lỗi này không qua được nữa.
Đừng vẽ một thứ trông "na ná spacecraft". Vẽ **đúng con tàu đó**.

---

## 1. Danh tính — bạn gọi API bằng gì

Hai cách, chọn một:

```http
# Cách A — mã 6 số của muse, đổi lấy token dài
POST /api/v1/auth/login
{"code": "<mã 6 số owner cấp>"}

# Cách B — key dài có sẵn (owner cấp), dùng trực tiếp
Authorization: Bearer <key>
```

Sau khi có token: gửi `Authorization: Bearer <token>` cho mọi request.
Tự kiểm danh tính: `GET /api/v1/auth/whoami`.

**Ba điều bắt buộc:**

1. **Mỗi muse một mã riêng.** Hai muse dùng chung identity sẽ vi phạm luật "author ≠ critic" và bị chặn vĩnh viễn ở bước duyệt.
2. **Không đưa mã/token vào prompt, log, hay file kết quả.** Không commit.
3. **Không dùng mã 6 số làm Bearer.** Nó chỉ để đổi token.

Quyền: `read` < `ingest` < `manager` < `admin`. Muse làm việc cần `ingest`.
Việc owner-only (xoá/publish tài liệu, duyệt brief) → **nhờ owner**, đừng tìm cách lách.

---

## 2. Chọn việc — ba cửa vào, đúng thứ tự

### Cửa 0 — Quality Gate 95 (ưu tiên cao nhất, 2026-12-04)

Trước mọi việc gen/chấm cũ, phải xác nhận đã đọc guide:

```http
POST /api/v1/muse/preflight
{"read_sop":"ops/muse-sop.md@v2","read_contract":"08_muse_contract.md@v4",
 "gate":"QUALITY_GATE_V2","rubric":"RUBRIC_100@v1"}
```

Thiếu ACK → `work/next` trả `reason="preflight_required"`, mọi upload bị chặn 428.

Sau đó vẫn gọi chỗ quen thuộc:

```http
GET /api/v1/work/next
```

Nếu trả `reason="blind_gate"` + `blind_gate:{...}` → **đây là việc ưu tiên**:

1. Tải `blind_gate.artifact_url` (chỉ thấy narration + contract, không thấy prompt).
2. **Nếu có `reference_urls`: mở HẾT trước khi chấm.** Đó là ảnh chụp thật của
   vật thể. Không mở mà vẫn chấm là bịa phiếu.
3. Chấm 5 chiều theo `docs/RUBRIC_100.md`, tổng 100. Hard fail = 0.
4. `POST blind_gate.score_endpoint` kèm điểm + 1 câu evidence.
5. Server chặn self-judge, lấy `min(3)`, lệch > 10 thì gọi thêm 2 judge.
6. Không tự đọc prompt/visual_prompt, không chấm artefact do chính mình tạo.

**Chấm `fidelity` khi có ảnh thật — 30 điểm chia 2 lớp:**

| Lớp | Câu hỏi | Điểm |
| :-- | :-- | :-- |
| Khớp lời thoại | Ảnh có đúng thứ thoại đang nói? | 10 |
| Khớp vật thật | Hình khối có giống `reference_urls`? | 20 |

Artefact vẽ một vật **có thật** mà sai silhouette / sai tỉ lệ / thêm bộ phận
không có trong ảnh thật → `hard_fail` + `fidelity=0`. Kể cả ảnh rất đẹp.
Một capsule bịa đẹp vẫn là sai. Đúng vật thật > đẹp.

Ví dụ đã đo: ảnh "Dragon Crew capsule" ra hình nón nhọn liền khối + cửa sổ chữ
nhật lớn. Ảnh thật (NASA, `reference_0101`) là nón **cụt**, cửa sổ nhỏ bên hông,
đáy là heat shield phẳng. Đó là hard fail, không phải 97 điểm.

Chi tiết: `GET /api/v1/knowledge/docs/knd_f22d3a61da94a6e0` (`BLIND_GATE_API.md`).
Review 10 điểm kiểu cũ (`score=10, verdict=pass`) **không** được coi là đã qua gate 95.

Sau khi hết task chấm, `work/next` có thể trả `reason="needs_thumbnail"`: upload
ảnh **16:9** theo `thumbnail.prompt_hint` qua `thumbnail.upload_endpoint` với
`kind=thumbnail`. Thiếu thumbnail là `confirm-assemble` trả 422
`thumbnail_missing` và publish YouTube cũng bị chặn — không được bỏ qua,
không tự gắn `allow_missing_thumbnail=true` khi là muse.

### Cửa A — Board inbox (việc theo từng shot)

```http
GET /api/v1/agent/inbox
```

Trả về 4 nhóm, **ưu tiên đúng thứ tự này**:

| Nhóm | Nghĩa | Làm gì |
|---|---|---|
| `red_regen_shots` | shot bị chấm đỏ **và là của bạn** | sửa trước tiên |
| `red_unclaimed` | shot đỏ chưa ai nhận | nhận nếu rảnh |
| `empty_ready_shots` | shot trống, đã đủ thông tin | gen mới |
| `waiting_review_shots` | shot bạn **đủ điều kiện chấm** | chấm, xếp sau |

`reviewable_counts` cho biết job nào còn chỗ chấm — dùng để không phải quét cả danh sách.

### Cửa B — Job nguyên gói (video dài)

```http
GET /api/v1/todos?status=todo
```

Mỗi job có `item_id`, `title`, `audio_duration_sec`, `total_shots`.
**Trước khi nhận, kiểm `claimed_by`** — đã có người nhận thì bỏ qua, không làm trùng.

Xem tiến độ một job: `GET /api/v1/todos/{item_id}/board/summary`.

---

## 3. Quy trình 7 bước (job video dài)

```text
1. Lấy job      → 2. Lấy gói    → 3. Tải audio/script/ref
                                        ↓
7. Ráp         ← 6. Nộp clip   ← 5. Ảnh keyframe   ← 4. Nghe & feedback
```

| Bước | Gọi gì | Qua bước khi |
|---|---|---|
| 1 | `GET /api/v1/todos?status=todo` | có `item_id` chưa ai nhận |
| 2 | `GET /api/v1/todos/{item_id}` | có `shots[]`, `audio_duration_sec`, `reference_images`, `skill_bundle` |
| 2b | `GET /api/v1/todos/{item_id}/shot-checklist` | biết còn thiếu bao nhiêu giây / shot nào |
| 3 | `GET .../audio`, `.../script`, `.../subtitles.srt`, `.../references` | file tải về mở được, không 0 byte |
| 4 | `POST .../feedback` (nếu audio sai) | đã báo hết lỗi phát hiện được |
| 5 | `POST .../images` | có keyframe từng shot **+ 1 thumbnail** |
| 6 | `POST .../videos` (multipart) | đã phủ đủ shot, tổng giây ≥ audio |
| 7 | `POST .../confirm-assemble` | `shortfall_sec == 0` và board gate pass |

### Bước 4 — feedback khi audio sai

`POST /api/v1/todos/{item_id}/feedback`

- `category`: `pronunciation` | `proper_noun` | `year_number` | `pacing` | `script_mismatch` | `audio_quality` | `bgm` | `other`
- `severity`: `info` | `warning` | `critical`

Báo **cụ thể**: shot nào, đọc sai thành gì, đúng phải là gì. Không báo "audio hơi lạ".

### Bước 5 — ảnh

`POST /api/v1/todos/{item_id}/images`

- Keyframe cho từng shot: khai `seq_num` tương ứng.
- **Bắt buộc 1 ảnh `kind=thumbnail`.** Thiếu thumbnail → assemble trả `ThumbnailMissingError`
  (chỉ bỏ qua được nếu gọi `confirm-assemble` với `allow_missing_thumbnail=true`, và đó là quyết định của owner, không phải của muse).

#### `contract` — lệnh gen của shot có tự nhất quán không

Mỗi shot trong `work/next` / `shots/next` có thêm khối:

```json
{
  "contract": {
    "version": "CONTRACT@v1",
    "valid": true,
    "command_chars": 1059,
    "must_show": ["blunt truncated cone body", "flat circular docking hatch on top"],
    "must_not_show": ["a pointed nose cone", "one large rectangular picture window"],
    "violations": []
  }
}
```

`must_show` ở đây **không phải** danh sách owner viết tay — nó là giao của hai
tập: mệnh đề đo được từ ảnh thật ∩ mệnh đề `visual_prompt` thật sự nêu. Judge
chấm đúng danh sách này. Nghĩa là: **cái bạn được yêu cầu vẽ và cái bạn bị chấm
là một**.

`valid: false` thì đừng vẽ. Đọc `violations`, báo owner, chờ lệnh sửa. Các mã:

| `code` | Nghĩa | Ai sửa |
|---|---|---|
| `command_missing` | shot chưa có `visual_prompt` | owner |
| `command_truncated` | lệnh kết thúc giữa câu — đã từng xảy ra, prompt bị công cụ gen cắt ở 932 ký tự | owner |
| `style_block_missing` | lệnh không chứa nguyên văn khối style | owner |
| `reference_uncited` | shot có ảnh thật mà lệnh không nhắc "reference" | owner |
| `no_fact_in_command` / `low_fact_coverage` | lệnh bỏ qua ảnh thật | owner |
| `no_facts` | ảnh thật chưa có `note` mô tả | người thu thập ảnh |
| `fact_omitted` (không chặn) | lệnh bỏ một mệnh đề; mệnh đề đó bị loại khỏi thang chấm | owner, nếu muốn chặt hơn |

Soi cả item trước khi nhận việc:

```bash
curl -H "Authorization: Bearer $TOKEN" \
  "$BASE/api/v1/items/$ITEM/contract" | jq '.invalid_shots, .violation_codes'
```

#### `references` — ảnh thật, đọc TRƯỚC khi vẽ
Mỗi shot trong `work/next` / `shots/next` có:

```json
{
  "references": [
    {"seq_num": 101, "label": "dragon crew view",
     "url": "/api/v1/todos/itm_x/images/101/file?kind=reference",
     "facts": "blunt truncated cone body; flat circular docking hatch on top; ...",
     "license": "public-domain", "author": "NASA", "source_url": "..."}
  ],
  "reference_required": true
}
```

`facts` là mô tả vật thật do người thu thập ảnh ghi, đo từ chính bức ảnh đó.
Đây là nguồn của `must_show` và của phần "Match the reference exactly" trong
`visual_prompt`. Prompt của bạn phải nêu các mệnh đề này — không nêu thì judge
không được giao chúng, và artefact của bạn sẽ được chấm bằng một thang dễ hơn
thực tế. Đừng vẽ theo trí nhớ khi đã có `facts`.

`reference_required: true` nghĩa là: **mở hết `url` trước khi gen**, ghi ra 3 chi
tiết nhìn thấy, rồi upload keyframe kèm:

| Field | Bắt buộc | Nghĩa |
|---|---|---|
| `reference_ids` | ✅ khi `reference_required` | `"101,102"` — seq_num ảnh thật đã dùng |

Thiếu `reference_ids` → `422 reference_required`, keyframe không được nhận.
Gửi seq không thuộc shot → `422`, cũng không nhận. Đây không phải thủ tục giấy tờ:
judge sẽ mở đúng ảnh đó và so hình khối với bài của bạn.

Tự thu thập reference mới thì khai luôn nguồn: `license`, `author`, `source_url`.

#### `prompt_used` — khối style phải giữ nguyên

Mọi keyframe nên gửi `prompt_used`, mở đầu bằng đúng khối `style_block` của job
(`GET /api/v1/style`).

Vì sao: ngày 2026-12-05 cùng một job pilot ra shot 1–2 **tả thực**, shot 3 **Pixar**.
Ba muse, ba prompt tự viết, ba phong cách. Ráp lại thành video không liền mạch.

Lưu ý quan trọng: cả 3 prompt đó **đều đã có** khối style ở đầu, mà ảnh vẫn lệch.
Nghĩa là dán đúng chữ chưa đủ — phải thật sự vẽ theo nó. Server không kiểm được
điều này bằng chuỗi; judge chấm `continuity` sẽ thấy. Đừng coi việc dán khối style
là đã xong nghĩa vụ.

Cách làm đúng:

```text
prompt_used = <style_block nguyên văn> + " " + <mô tả cảnh> + " " + "match the reference: <3 chi tiết>"
```

Không tự đổi "stylized 3D" thành "photorealistic", "cinematic photo", "35mm".
Muốn đổi phong cách thì đó là quyết định của owner, không phải của muse.

### Bước 6 — nộp clip

`POST /api/v1/todos/{item_id}/videos` · `multipart/form-data`

| Field | Bắt buộc | Ghi chú |
|---|---|---|
| `file` | ✅ | MP4 |
| `seq_num` | nên có | 1, 2, 3… tăng dần; bỏ trống thì tự tăng |
| `covered_shot_indexes` | ✅ nên khai | `"1,2,3"` hoặc `[1,2,3]` — shot nào được clip này phủ |
| `shot_index` | tuỳ | khi clip ứng đúng 1 shot |
| `declared_generator` | tuỳ | tên công cụ/model bạn dùng |
| `addresses_review_id` | khi sửa shot đỏ | id review bạn đang xử lý |
| `staging_changed` | khi có | cảnh báo bố cục đổi so với keyframe |
| `note` | tuỳ | ghi chú ngắn |

Nộp lại một `seq_num` đã có: `DELETE /api/v1/todos/{item_id}/videos/{seq_num}` rồi up lại.
Không up đè mù.

### Bước 7 — ráp

`POST /api/v1/todos/{item_id}/confirm-assemble`

Body (đều tuỳ chọn): `burn_subtitles`, `allow_shortfall`, `watermark_enabled`, `watermark_text`, `allow_missing_thumbnail`.

**Chỉ gọi khi checklist sạch.** Nếu gate chặn, đọc `code` và sửa nguyên nhân —
**không** bật `allow_shortfall=true` để "cho xong". Đó là quyết định của owner.

---

## 4. Năm luật cứng khi nộp clip

1. **Phủ đủ shot.** Thiếu shot nào là `shortfall_sec > 0` và không ráp được. Kiểm bằng `shot-checklist` trước khi báo xong.
2. **Tổng thời lượng ≥ `audio_duration_sec`.** Dung sai tổng: **0,5s**.
3. **Lệch thời lượng mỗi shot: tối đa 0,25s** so với `duration_sec` của shot đó. Lệch hơn → bị đánh dấu sai nhịp.
4. **Khai `covered_shot_indexes`.** Không khai thì hệ thống không biết shot nào đã có, dù file đã nằm trên server.
5. **Tuần tự, không nhảy cóc.** `seq_num` phản ánh thứ tự phát; nhảy số làm timeline lệch.

---

## 5. Checklist trước khi báo "xong"

Chạy đúng 4 lệnh này, dán kết quả vào báo cáo:

```text
1) GET /api/v1/todos/{item_id}/shot-checklist
   → mọi shot có video, remaining_sec = 0
2) GET /api/v1/todos/{item_id}/board/summary
   → không còn shot đỏ chưa xử lý
3) GET /api/v1/todos/{item_id}
   → uploaded_videos_count, cumulative_duration_sec ≥ audio_duration_sec - 0.5
4) GET /api/v1/todos/{item_id}/images?kind=thumbnail
   → count ≥ 1
```

Thiếu bất kỳ mục nào → **chưa xong**, không báo hoàn thành.

---

## 6. Báo cáo — mẫu cố định

Gửi vào chat thread của job (`POST /api/v1/chat/threads/{thread_id}/messages`) hoặc trả lời owner.
Đúng 6 dòng, không viết dài:

```text
read_sop: ops/muse-sop.md@v1 · read_contract: 08_muse_contract.md@v3
item: itm_xxx — <title>
đã làm: <số shot> shot, <tổng giây>s, clip seq <a>..<b>
bằng chứng: shot-checklist remaining=0 · summary đỏ=0 · thumb=1
vướng: <không có | mô tả + endpoint trả gì>
cần owner: <không có | việc cụ thể>
```

**Không** báo "đã xong" khi chưa chạy mục 5. **Không** báo "gần xong".

---

## 7. Kẹt thì làm gì

| Tình huống | Làm đúng |
|---|---|
| `401` | token hết hạn → `POST /auth/login` lại bằng mã của bạn |
| `403` | thiếu scope, hoặc việc owner-only → **dừng, nhờ owner** |
| `404` trên job | `item_id` sai hoặc job đã xoá → `GET /todos?status=todo` lấy lại |
| `409` | sai thứ tự trạng thái → đọc lại object, không retry mù |
| `412` (tài liệu) | đọc lại, hợp nhất, ghi lại — **không** retry y nguyên |
| `422` | body sai schema → đọc lại mục 3, sửa field |
| Gate ráp chặn | đọc `code`, sửa nguyên nhân; không lách bằng cờ `allow_*` |
| Audio sai nhiều, không tự sửa được | `POST /feedback` severity `critical` + báo owner |
| Không chắc quy trình | **dừng và hỏi**; không tự chế bước mới |

Nguyên tắc: **không sửa DB, không gọi endpoint ngoài danh sách trên, không tự publish/deploy.**

---

## 8. Được làm / không được làm

| ✅ Được | ❌ Không |
|---|---|
| Đọc mọi tài liệu thư viện | Sửa tài liệu `read_only=true` (phải `fork`) |
| `PATCH append` ghi bài học vào doc của mình | Tạo doc mới cho mỗi lần ghi chú |
| Nộp clip, nộp ảnh, gửi feedback | Tự assemble khi gate chặn |
| Nhờ owner qua chat | Đổi status job, xoá asset |
| Báo "chưa xong" kèm lý do | Báo "xong" không bằng chứng |

---

## 9. Ghi bài học vào thư viện

Bài học mới (prompt hay hơn, lỗi hay gặp, mẹo canh nhịp) → ghi vào **đúng doc chủ đề**:

```http
PATCH /api/v1/knowledge/docs/{doc_id}
{"mode": "append", "content": "\n## <ngày> — <tiêu đề ngắn>\n<3–5 dòng, kèm số liệu>"}
```

- Không cần `If-Match` với `mode=append`.
- Sửa nội dung cũ: `GET` lấy `ETag` → `PUT` + `If-Match`.
- Gặp `412`: đọc lại → hợp nhất → ghi lại.
- **Không ghi secret thật** (dùng `sk-REPLACE_ME`).

---

## 10. Bản đồ nhanh

| Việc | Endpoint |
|---|---|
| Tôi là ai | `GET /api/v1/auth/whoami` |
| Việc theo shot | `GET /api/v1/agent/inbox` |
| Danh sách job | `GET /api/v1/todos?status=todo` |
| Gói job | `GET /api/v1/todos/{item_id}` |
| Tiến độ shot | `GET /api/v1/todos/{item_id}/shot-checklist` |
| Trạng thái board | `GET /api/v1/todos/{item_id}/board/summary` |
| Audio / script / sub | `GET .../audio`, `.../script`, `.../subtitles.srt` |
| Ảnh reference | `GET .../references` |
| Báo lỗi audio | `POST .../feedback` |
| Nộp ảnh | `POST .../images` |
| Nộp clip | `POST .../videos` |
| Ráp | `POST .../confirm-assemble` |
| Chấm shot | `POST /api/v1/items/{item_id}/shots/{shot_id}/qc` |
| Đọc tài liệu | `GET /api/v1/knowledge/docs/{id}` |
| Ghi bài học | `PATCH /api/v1/knowledge/docs/{id}` `mode=append` |
