# Khớp nối lệnh gen ↔ artefact — đo trên dữ liệu thật, 2026-12-05

Câu hỏi của owner: *"check lại đoạn mô tả gen shot / gen frame, nó có thật sự hay
và match với nhau không — mọi quy trình sinh ra và mọi quy trình ra lệnh gen đều
phải gắn bó chặt chẽ với nhau."*

Trả lời ngắn: **không, chúng không khớp.** Lệnh gen và thang chấm là hai văn bản
viết tay độc lập. Đã dựng một hợp đồng để buộc chúng là một, và đo lại.

## 1. Chuỗi lệnh — 5 mắt, 4 mắt đứt

| Mắt | Trước | Sau |
|---|---|---|
| Ảnh thật → mô tả vật thật (`note`) | có 11 ảnh, `note` do người thu thập viết | giữ, thêm ràng buộc: `note` phải có từ Latinh |
| Mô tả vật thật → `visual_prompt` | **đứt**: prompt viết tay riêng, không đọc `note` | prompt phải nêu mệnh đề của `note`, nếu không `no_fact_in_command` |
| `visual_prompt` → `must_show` | **đứt**: `must_show` viết tay riêng | `must_show` = giao của hai tập, tự suy ra |
| `must_show` → judge | **đứt**: judge nhận yêu cầu lệnh chưa từng đặt | `create_task` từ chối `must_show` ngoài lệnh |
| Artefact → lệnh đã sinh ra nó | **đứt**: `prompt_used` bị bỏ | prompt thực thi thay lệnh, nếu không làm lệnh yếu đi |

## 2. Đo trên pilot `itm_9e5397e9b4b8` (3 shot)

`GET /api/v1/items/itm_9e5397e9b4b8/contract` trước khi sửa:

```
valid: False   invalid: [3]
shot 1  valid=True   894c   must_show 6   omitted 2
shot 2  valid=True   882c   must_show 6   omitted 2
shot 3  valid=False  932c   must_show 4   omitted 4
        !! command_truncated
        !! reference_uncited
```

Ba lỗi cụ thể, đều là lỗi khớp nối chứ không phải lỗi mỹ thuật:

**a. Lệnh của shot 3 bị cắt giữa câu.** 932 ký tự, kết thúc
`"…with thumb and four fingers correct"`. Không có dấu chấm, không có câu
`"Match the reference exactly"`. Nghĩa là lệnh không hề bảo model bám ảnh thật —
và đó là shot bị chấm 94.

**b. Shot 1 và 2 mỗi shot bỏ 2 mệnh đề của ảnh thật.** Shot 1 bỏ
`"heat shield is a flat disc at the base"` và
`"truncated cone silhouette against black space"`. Không sai — nhưng nghĩa là
hai chi tiết đo được từ ảnh NASA không được đưa vào lệnh, và trước đây vẫn có
thể nằm trong thang chấm.

**c. Thang chấm và lệnh nói hai chuyện.** Task `bgt_7d0b7c2d91a5` (keyframe
shot 1, điểm **0**):

```
lệnh     : "The capsule is sealed: no open hatch, no cutaway"
must_show: ["a Crew Dragon capsule alone in orbit", "two empty seats, no astronaut",
            "truncated cone with flat docking hatch on top", "cylindrical trunk with solar panel"]
```

Ảnh vẽ đúng lệnh — thân kín. Judge chấm đúng thang — không thấy hai ghế trống.
Cả hai bên đều đúng, và kết quả là 0 điểm.

## 3. Hợp đồng làm gì

`must_show = { mệnh đề từ ảnh thật } ∩ { mệnh đề lệnh thật sự nêu }`

Đo lại sau khi viết lại 3 lệnh:

```
ALL VALID: True   invalid: []   violation_codes: []

SHOT 1  1059c   must_show 8   omitted 0
  NOT: open hatch · cutaway · a pointed nose cone ·
       one large rectangular picture window · a riveted oil-drum trunk · a spike on top
SHOT 2   988c   must_show 8   omitted 0
  NOT: an oil drum · a cylinder · astronaut · watermark
SHOT 3  1334c   must_show 8   omitted 0
  NOT: a second person · a second jar · a printed or filled cheque ·
       a wide modern studio · cool blue lighting
```

8/8 mệnh đề, 0 bỏ sót, mỗi lệnh kết thúc bằng dấu chấm, có style block, có
`Match the reference exactly`.

## 4. Chỗ chặn

| Cửa | Trước | Sau |
|---|---|---|
| Tạo task chấm | nhận mọi `must_show` | `422 must_show_not_in_command` nếu lệnh không nhắc |
| Tạo task chấm | không kiểm lệnh | `422 contract_invalid` nếu lệnh cụt/thiếu style/không nhắc ảnh thật |
| Tạo task chấm | artefact không có shot vẫn chấm | `422 shot_missing` |
| Nộp clip | shot có ảnh thật, không keyframe → nhận | `409 keyframe_required` |
| Ghi đè lệnh bằng `prompt_used` | nhận nếu có style block | từ chối nếu ứng viên không qua hợp đồng hoặc làm mất mệnh đề |
| Board | `green` dù keyframe đã bị xoá | hạ `red`, và `work/next` trả việc vẽ lại |

## 5. Review độc lập tìm ra 7 lỗ — đã vá

Một subagent chạy song song, không đọc suy luận của tôi, tìm được:

1. `create_task` vẫn nhận `must_show` khi artefact không có hàng `shots`.
2. `terms()` rỗng với tiếng Việt → `_phrase_covered` trả `True`, tức mệnh đề
   không thể kiểm lại được coi là "đã nêu".
3. `_stem` cắt `es` mọi nơi: `portholes→porthol`, `cases→cas`.
4. `adoptable` chỉ kiểm ký tự cuối — prompt bị cắt rồi tự thêm dấu chấm vẫn lọt.
5. Giao của hai tập không chặt: `"grey mesh radiator surface"` được coi là đã nêu
   bởi `"grey mesh radiator"` (thiếu 25% < ngưỡng 40%).
6. `must_show` rỗng thì judge cho điểm tuyệt đối vì không có gì trượt.
7. `must_not_show` gần như luôn rỗng vì lệnh viết `"no open hatch"` chứ không
   phải `"NOT open hatch"` — điều cấm không bao giờ tới tay judge.

Ngoài ra: `test_blind_gate.py` có 4 `def` trùng tên, bản sau nuốt bản trước —
20 def nhưng chỉ 16 test được chạy.

Tất cả đã vá, mỗi lỗ có một test khoá lại. `804 passed, 79 skipped`.

## 6. Còn hở, biết trước

- `must_show` là so khớp từ, không phải ngữ nghĩa.
- `note` phải viết tiếng Anh, nếu không sẽ bị loại vì không đối chiếu được.
- Thumbnail không gắn shot nên không đi qua hợp đồng; `must_show` của nó vẫn
  viết tay.
- Shot không có ảnh thật trả `must_show: []`; judge nhận cờ `must_show_empty`
  để chấm theo lời thoại thay vì cho điểm tuyệt đối.

## 7. Tôi đã xoá nhầm ba clip — ghi lại

Trong lúc dọn "clip mồ côi" của shot 1/2, tôi dựa vào một bản chụp trạng thái
đọc lúc 16:5x (3 clip, 1 keyframe). Đến 17:07–17:08 muse đã vẽ lại keyframe cho
shot 1/2 và up clip mới. Tôi xoá clip theo bản chụp cũ, nên xoá mất 3 clip đang
có keyframe đứng sau — không phải clip mồ côi.

Thiệt hại: 3 clip 5–8 giây. Keyframe (phần đắt hơn) còn nguyên. Bài học: đọc
lại trạng thái NGAY trước thao tác xoá, không dùng bản chụp từ vài phút trước —
trong hệ này muse upload liên tục.

Sự cố này cũng lộ ra ba lỗ thật, đã vá:

1. `delete_image` xoá keyframe nhưng không dọn clip phụ thuộc → clip sống sót,
   board xanh, không ai vẽ lại.
2. `delete_video` xoá clip nhưng `board_status` có thể còn `green` → dispatcher
   trả `no_work` dù không còn clip nào.
3. `_board_status` tin cột `board_status` kể cả khi `video_hash` đã NULL →
   "xanh" mà không có clip nào. Giờ `green` bắt buộc phải có `video_hash`.

## 8. Bất biến sau hôm nay

Một artefact chỉ được coi là hợp lệ khi **tất cả** những điều sau đúng:

| Artefact | Bất biến |
|---|---|
| keyframe | shot có lệnh gen hợp đồng; ảnh được vẽ bằng đúng lệnh đang lưu (`keyframe_command_hash`) |
| clip | có keyframe đứng sau; keyframe đó không bị `rejected` và không `stale` |
| board `green` | có `video_hash`, có keyframe, keyframe không stale |
| thang chấm | mọi mục `must_show` đều được lệnh gen nhắc tới |

## 9. Chấm lại 3 keyframe bằng thang chấm suy ra từ hợp đồng

Ba task tạo bằng `POST /blind-gate/tasks` **không gửi `must_show`** — server tự
suy ra 8 mục/shot từ ảnh thật ∩ lệnh gen. Kết quả:

| Shot | 5 phiếu | min | Kết luận |
|---|---|---|---|
| 1 | 96 · **0 HF** · 87 · **0 HF** · 96 | **0** | trượt |
| 2 | 83 · 92 · 97 · 96 · 97 | **83** | trượt |
| 3 | 79 · 89 · 99 · 96 · 96 | **79** | trượt |

Điểm quan trọng: lời chê của judge **trùng khớp từng chữ** với điều lệnh đã đòi.

- shot 1, hard fail: *"its ogive silhouette is taller than wide — the opposite of
  the truncated cone"* ↔ lệnh: `blunt TRUNCATED cone body … wider than tall`.
- shot 3, hai phiếu yếu: *"the broadcast mic floats disconnected"* ↔ lệnh:
  `broadcast microphone on a black boom arm at his side`.
- shot 2, phiếu 83: *"the hatch is a black dish instead of a round hatch disc"* ↔
  lệnh: `a round hatch disc set into the panel`.

Đây là lần đầu lệnh và thang chấm nói **cùng một câu**. Ảnh vẫn trượt — nhưng
trượt vì vẽ sai điều đã được yêu cầu, không vì bị chấm bằng một yêu cầu chưa
từng đặt ra.

Một yêu cầu ma còn sót đã truy ra và vá: judge `muse-05` hard-fail shot 1 vì
*"not docked at ISS"*. Lệnh ghi `capsule alone in low Earth orbit` — đúng chủ ý.
Nguyên nhân: mệnh đề `"Crew Dragon docked at ISS: blunt truncated cone"` được coi
là "đã nêu" chỉ vì phần hình khối khớp. Tách ở `:` xong, nhãn bối cảnh thành mệnh
đề riêng, không khớp thì vào `omitted_facts` và ra khỏi thang chấm.
