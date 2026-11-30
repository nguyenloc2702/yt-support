# Checklist sáng mai — chạy muse thật

Cập nhật 2026-12-01 01:20. Prod: `8a42f3f` (kiểm lại bằng `curl -s https://vidfac.gacdero.vn/api/v1/health`).

## 0. Ba thứ kiểm trước khi thả (2 phút)

```bash
curl -s https://vidfac.gacdero.vn/api/v1/health
ssh root@talk.gacdero.vn "df -h / | tail -1"
```

| Kiểm | Đạt khi | Không đạt thì |
|---|---|---|
| health | `200` | xem `journalctl -u video-system -n 50` |
| đĩa | còn **> 5G** | chạy mục 5 bên dưới |
| trang | `/muse`, `/cast`, `/keyframe` đều mở được | báo tôi |

## 1. Giao việc cho 10 muse

Mã ở `_secrets/MUSE_50_CODES_2026-11-29.md` (muse-01…10). Dán khối này vào đầu mỗi agent, thay mã:

```
Bạn là muse trong hệ sản xuất video. Đọc kỹ:
https://vidfac.gacdero.vn/static/docs/MUSE_QUICKSTART.md

Mã đăng nhập: <MÃ>

Ba điều bắt buộc:
1. Mỗi 60 giây gọi heartbeat (working / idle / blocked).
2. Làm đúng theo `reason` server trả. needs_character_sheet = vẽ ảnh NHÂN VẬT
   từ ảnh thật, không phải gen clip. needs_keyframe = vẽ ảnh shot.
3. Không tự duyệt ảnh/clip mình làm. Không bịa prompt khi thiếu thông tin.
```

## 2. Chạy thử 1 con trước (15 phút)

Chỉ giao **muse-01**. Kiểm 4 điểm:

| Kiểm | Ở đâu | Đạt khi |
|---|---|---|
| đăng nhập | log agent | `identity: muse-01` |
| nhận việc | log agent | có `reason` |
| báo danh | `/muse` | muse-01 không còn `TREO` |
| có sản phẩm | `/keyframe` | số ảnh chờ duyệt tăng |

Đủ 4 điểm mới thả 9 con còn lại.

## 3. Job có nhân vật — trình tự bắt buộc

Chỉ áp cho job anh **muốn** có nhân vật nhất quán. Job không khai báo nhân vật thì chạy bình thường.

```
1. Tạo job có khai báo nhân vật trong shots[].character_ids
2. Mở /cast → chọn job → sửa dàn (tên + vai + mô tả) → KHOÁ DÀN
3. Muse nhận needs_character_sheet → tìm ảnh thật → nộp ảnh nhân vật
4. 2 muse khác duyệt (người vẽ không được duyệt)
5. Muse nhận needs_keyframe → vẽ keyframe, khai báo character_ids
6. 1 muse duyệt keyframe → muse được phép gen clip
```

**Chỉ được một nhân vật `main` mỗi job.** Nhiều hơn thì server chặn — vì hai nhân vật chính nghĩa là không có nhân vật chính.

## 4. Dấu hiệu bất thường

| Hiện tượng | Nghĩa | Xử lý |
|---|---|---|
| `/keyframe` đứng yên 30 phút | muse không vẽ được ảnh (tài khoản không có image model?) | kiểm log 1 con |
| `/muse` toàn `TREO` | agent không gọi heartbeat | dặn lại, hoặc xem Telegram |
| "đang giữ chỗ" cao mà ảnh không tăng | nhận việc rồi bỏ ngang | chờ lease hết (30 phút) |
| Telegram báo muse chết | agent dừng | mở lại agent đó |
| `429` trong log agent | vượt hạn mức | bình thường, agent tự chờ |

## 5. Dọn đĩa khi cần

```bash
# Đẩy objects cũ lên GDrive rồi xoá local (GDrive còn 4.99 TiB)
rclone copy /opt/video-system/data/exports gdrive:video_system_assets/exports
```

Không xoá `objects/` khi còn job đang chạy — clip chưa ráp nằm ở đó.

## 6. Khẩn cấp

```bash
# Dừng toàn bộ giao việc (muse vẫn sống, chỉ không nhận việc mới)
curl -X POST -H "Authorization: Bearer <token>" https://vidfac.gacdero.vn/api/v1/system/freeze

# hoặc từ Telegram
/dung
```

Đóng băng **không** chặn đọc/sửa, chỉ chặn giao việc mới. Dùng khi thấy muse làm sai hàng loạt.

## 7. Ba trang để nhìn

| Trang | Xem gì |
|---|---|
| `/muse` | con nào sống, đang làm gì, con nào treo |
| `/cast` | job nào đã chốt dàn, nhân vật nào đủ ảnh |
| `/keyframe` | ảnh đang chờ duyệt, tổng toàn hệ |

## Đã đóng (2026-12-01 01:45)

- Keyframe **bị vô hiệu tự động** khi ảnh nhân vật đổi: server gắn hash nhân vật vào keyframe lúc upload, dispatch so lại, lệch thì trả về hàng chờ vẽ.
- Ảnh tham chiếu giả (`system_concept_card`) đã xoá khỏi dữ liệu: 118 dòng, backup ở `data/retired_fake_refs_*.json`. Còn 1007 ảnh thật.
- Trang `/cast` đã kiểm bằng Chromium thật: danh sách job, thẻ nhân vật, trạng thái 0/2–1/2–2/2, banner chặn keyframe, `<script>` trong tên render thành chữ.

## Giới hạn còn lại — biết trước để không bất ngờ

1. **Không có tin nhắn riêng khi ảnh nhân vật bị trả** — trạng thái hiện trên `/cast`, và muse tự nhận lại việc `needs_character_sheet`. Không có thông báo đẩy.
2. **Ảnh thật thu theo nhóm 5 shot** — nếu thấy ảnh không khớp, đó là việc của khâu reference, không phải của muse.
3. **Chưa có nút xoá job** trên giao diện — job tạo sai phải xoá bằng API.
4. **Keyframe phải khai báo `character_ids` bằng tay** — không có gì nhắc muse nếu nó quên; server trả 422 nhưng muse phải đọc lỗi.
