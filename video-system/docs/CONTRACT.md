# Hợp đồng sinh artefact — `CONTRACT@v1`

Một lệnh, một thang chấm, một nguồn. File này giải thích vì sao có
`backend/app/service_contract.py`, nó chặn cái gì, và chỗ nào vẫn còn hở.

## 1. Sự cố nguồn

Ngày 2026-12-05, ba keyframe của pilot được vẽ lại theo lệnh mới và bị chấm
**0 / 87 / 94** — không cái nào qua 95.

Không phải ảnh xấu. Lệnh và thang chấm là hai văn bản viết tay độc lập:

| | Nội dung |
|---|---|
| `shots.visual_prompt` (lệnh) | "The capsule is sealed: no open hatch, no cutaway" |
| `must_show` (thang chấm) | "two empty seats, no astronaut" |
| ảnh ra | thân kín, không cửa sổ lớn — **đúng như lệnh** |
| judge | "không thấy hai ghế trống" → `fidelity` 0 → hard_fail |

Judge chấm đúng thứ nó được giao. Lệnh chưa bao giờ đòi hai ghế trống. Hệ thống
tự đặt một yêu cầu, tự trượt nó, rồi đi sửa ảnh.

## 2. Nguyên tắc

Mọi thứ **ra lệnh gen** (`visual_prompt`, `must_show`, `must_not_show`,
`reference_ids`) và mọi thứ **sinh ra artefact** (keyframe, clip, thumbnail) đọc
từ cùng một bản ghi. Sai lệch bị chặn ở cửa, không bị phát hiện sau khi đã đốt
một lượt gen và ba lượt chấm.

## 3. `must_show` là giao của hai tập

```
must_show = { mệnh đề đo được từ ảnh thật } ∩ { mệnh đề visual_prompt thật sự nêu }
```

- Mệnh đề ảnh thật lấy từ `todo_images.note` của các ảnh `kind='reference'` của
  shot, tách ở `;` `.` và (nếu vế còn dài) ở `, `.
- Lấy **xen kẽ** giữa các ảnh, không tuần tự: ảnh nền thường có `seq_num` nhỏ hơn
  ảnh chủ thể, lấy tuần tự thì hạn mức bị ảnh nền ăn hết và mệnh đề hình khối
  của vật thể bị cắt mất.
- Mệnh đề lệnh không nêu → vào `omitted_facts`, **bị loại khỏi thang chấm**. Judge
  không bao giờ bị giao một yêu cầu lệnh chưa từng đặt ra.

Đánh đổi đã biết: nếu lệnh bỏ qua nhiều mệnh đề, `must_show` co lại và cổng trở
nên dễ hơn. Vì thế có `low_fact_coverage` (chặn khi lệnh nêu dưới 34% mệnh đề,
và có từ 3 mệnh đề trở lên) cùng `omitted_facts` hiển thị công khai.

## 4. Vi phạm chặn và không chặn

| `code` | Chặn | Nghĩa |
|---|---|---|
| `command_missing` | ✅ | shot chưa có `visual_prompt` |
| `command_truncated` | ✅ | lệnh không kết thúc bằng `.` `!` `?` |
| `style_block_missing` | ✅ | thiếu nguyên văn style block |
| `banned_term_in_command` | ✅ | chứa cụm trong `style_lock.banned_terms` |
| `reference_uncited` | ✅ | có ảnh thật mà lệnh không nhắc "reference" |
| `no_fact_in_command` | ✅ | lệnh không nêu mệnh đề nào của ảnh thật |
| `low_fact_coverage` | ✅ | lệnh nêu < 34% mệnh đề (khi có ≥ 3) |
| `no_facts` | ✅ | có ảnh thật nhưng chưa ghi `note`, hoặc `note` không có từ Latinh nào |
| `fact_omitted` | — | lệnh bỏ một mệnh đề; mệnh đề đó ra khỏi thang chấm |
| `fact_conflicts_with_style` | — | mệnh đề nhắc chữ/ký tự, style cấm text |

`command_truncated` không phải lo xa: một prompt bị công cụ gen cắt ở 932 ký tự
giữa câu ("…with thumb and four fingers correct") đã được ghi đè thành lệnh của
bản ghi, và lần gen sau sẽ nhận đúng câu cụt đó.

## 5. Chặn ở đâu

| Điểm | Hành vi |
|---|---|
| `POST /blind-gate/tasks` | `422 shot_missing` nếu artefact khai `shot_index` mà không có hàng `shots`; `422 contract_invalid` nếu hợp đồng hỏng; `422 must_show_not_in_command` nếu `must_show` viết tay không có trong lệnh |
| `GET /shots/next`, `work/next` | mỗi shot kèm khối `contract` để muse thấy trước khi vẽ |
| `POST /todos/{id}/videos` | `409 keyframe_required` nếu shot có ảnh thật mà chưa có keyframe; `409 keyframe_stale` nếu keyframe được vẽ bằng lệnh khác lệnh đang lưu |
| `POST /todos/{id}/images` | `prompt_used` chỉ thay `visual_prompt` nếu ứng viên qua đúng bộ kiểm hợp đồng và không làm mất mệnh đề (`adoptable`); upload keyframe mới xoá clip phủ đúng shot đó |
| `PATCH /todos/{id}/shots/{n}/prompt` | sửa lệnh, trả hợp đồng mới + `keyframe_stale` ngay trong phản hồi |
| `GET /items/{id}/contract` | soi cả item: `invalid_shots`, `violation_codes`, `warning_codes`, `omitted_facts` |
| Board | `green` mà không còn keyframe đứng sau, hoặc keyframe được vẽ bằng lệnh khác → hạ `red` |

## 5b. Dấu vết lệnh — `keyframe_command_hash`

Lưu sha256 của `visual_prompt` tại lúc upload keyframe. Sửa lệnh mà ảnh cũ vẫn
nằm đó nghĩa là artefact đang được bảo chứng bằng một câu chữ khác với câu chữ
đã sinh ra nó — không ai thấy, board vẫn xanh, clip vẫn được gen tiếp.

`NULL` = ảnh cũ chưa có dấu vết → **không** kết luận là stale (không chặn oan
các job đang chạy).

## 6. `must_not_show` đọc từ chính lệnh

Không viết tay lần hai. Tách phần lệnh sau style block ở `,` `.` `;`, nhận các
vế mở đầu bằng `NOT ` (viết hoa). Chữ "no" thường nằm giữa câu ("no point",
"no astronaut") nên không dùng làm dấu hiệu.

Style block chứa sẵn năm `NOT …` (photorealistic, live action, 2D illustration,
anime, stick figure); `_tail_after_style` cắt chúng đi, có fallback cắt tại
"no watermark." khi khoảng trắng đã bị chuẩn hoá khác.

## 7. Còn hở

- `must_show` là so khớp từ, không phải ngữ nghĩa. Lệnh nêu "blunt cone" còn ảnh
  thật ghi "truncated cone" thì vẫn có thể trượt — đó là việc của judge, không
  phải của bộ so khớp.
- `_phrase_covered` ngưỡng 34% từ nội dung thiếu: lệnh được diễn đạt lại, nhưng
  không được bỏ một phần ba mệnh đề.
- Mệnh đề không có từ Latinh nào (`terms()` = []) bị loại — không đối chiếu được
  thì không được cho qua. Nghĩa là `note` phải viết bằng tiếng Anh.
- Thumbnail không gắn shot nên không đi qua hợp đồng; nó có rubric riêng
  (`THUMBNAIL_RUBRIC@v1`, ngưỡng 90). `must_show` của thumbnail vẫn do người
  viết tay — không có lệnh gen nào để đối chiếu.
- Shot không có ảnh thật (vật hư cấu) trả `must_show: []`. Judge nhận thêm
  `must_show_empty` + câu nhắc chấm theo lời thoại, để danh sách rỗng không
  thành "không có gì để trượt".
