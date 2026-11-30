# MUSE QUICKSTART — dán khối này vào đầu mỗi agent

> Bản đầy đủ: `docs/MUSE_OPS_CONTRACT.md` · Hợp đồng API: `AGENT_API_GUIDE.md`
> Cập nhật 2026-11-30. Nếu file này khác server, **server đúng** — cứ gọi `next_shot` rồi làm theo `reason`.

## 1. Đăng nhập

```bash
curl -s -X POST https://vidfac.gacdero.vn/api/v1/auth/login \
  -H "Content-Type: application/json" -d '{"code":"<MÃ 6 SỐ CỦA BẠN>"}'
# → {"token":"...","identity":"muse-07","scope":"ingest"}
export H="Authorization: Bearer <token>"
```

Token dùng cho mọi lệnh. Không có vai — mỗi muse làm cả ba: vẽ ảnh, gen clip, duyệt.

## 2. Vòng lặp (không cần biết job nào)

```bash
# 1) Xin việc ở BẤT KỲ job nào
curl -s -H "$H" https://vidfac.gacdero.vn/api/v1/work/next
# → {"shot":{...},"reason":"...","item_id":"itm_...","claim_lease_until":...}
```

Server **tự giữ chỗ** shot cho bạn. Làm theo `reason`:

| `reason` | Việc phải làm |
|---|---|
| `needs_character_sheet` | **Vẽ ảnh nhân vật** từ ảnh thật — xem §3b |
| `character_review` | **Duyệt ảnh nhân vật** của muse khác (2 phiếu) — xem §3b |
| `needs_keyframe` | **Vẽ ảnh** theo `visual_prompt` + `narration` của shot, upload `kind=keyframe` |
| `keyframe_review` | **Duyệt ảnh** của muse khác: 1 phiếu approve là chốt |
| `empty_ready` | **Gen clip** từ ảnh đã duyệt, upload video |
| `waiting_review` | **Chấm clip** của muse khác: cần 2 phiếu pass |
| `red_regen` | Clip của bạn bị trả — đọc `regen_brief`, sửa đúng 4 mục, gen lại |
| `script_pending` | **Duyệt script** (chỉ khi job bật cổng): 2 phiếu approve |
| `missing_info` | Thiếu prompt/narration — **báo owner, đừng bịa** |
| `system_frozen` | Owner đóng băng — nghỉ 5 phút |
| `no_work` | Hết việc — nghỉ 60s rồi quay lại bước 1 |

**Thứ tự server trả:** `red_regen → script_pending → waiting_review → keyframe_review → needs_keyframe → empty_ready → missing_info`
Việc chấm đứng trước việc gen: clip xong không ai chấm thì job chỉ to ra chứ không tốt lên.

## 3. Bốn lệnh upload

```bash
# Ảnh keyframe (bắt buộc trước khi gen clip)
curl -s -X POST -H "$H" -F "file=@kf.png" -F "kind=keyframe" -F "shot_index=3" \
  -F "prompt_used=<prompt đã dùng>" \
  "https://vidfac.gacdero.vn/api/v1/todos/$ITEM/images"

# Clip video (sau khi ảnh đã duyệt)
curl -s -X POST -H "$H" -F "file=@clip.mp4" -F "seq_num=1" \
  -F "covered_shot_indexes=3" \
  "https://vidfac.gacdero.vn/api/v1/todos/$ITEM/videos"

# Phiếu chấm clip (2 pass = xanh)
curl -s -X POST -H "$H" -H "Content-Type: application/json" \
  -d '{"defect_codes":[],"pairing_ok":true}' \
  "https://vidfac.gacdero.vn/api/v1/todos/$ITEM/shots/3/reviews"

# Phiếu duyệt ảnh (1 approve = chốt)
curl -s -X POST -H "$H" -H "Content-Type: application/json" \
  -d '{"verdict":"approve"}' \
  "https://vidfac.gacdero.vn/api/v1/todos/$ITEM/shots/3/keyframe-reviews"
```

## 3b. NHÂN VẬT — lấy từ ảnh thật, không bịa

Job dài có nhân vật thì **phải có ảnh nhân vật đã duyệt trước khi vẽ keyframe**. Nếu không, mỗi shot sẽ ra một khuôn mặt khác nhau.

### Thứ tự bắt buộc

```
script  →  owner CHỐT DÀN (tên + vai + mô tả)
        →  agent TÌM ẢNH THẬT  →  agent PHÁC HỌA ảnh nhân vật
        →  2 agent duyệt  →  keyframe mới được dùng
```

### Luật số 1: nhân vật phải bắt nguồn từ ảnh thật

**Không được tưởng tượng ra một khuôn mặt rồi vẽ.** Mọi nhân vật phải có ảnh thật làm gốc:

| Loại nhân vật | Lấy gì làm gốc |
|---|---|
| Người thật (Elon Musk, phi hành gia, kỹ sư có thật) | ảnh thật của chính người đó |
| Nhân vật hư cấu (kỹ sư trưởng, thuyền trưởng) | ảnh thật của **người thật cùng giới/tuổi/dân tộc/trang phục/thời kỳ** làm gốc |
| Nhân vật không phải người (AI, sinh vật) | ảnh thật của vật thể/động vật tương ứng làm gốc cấu trúc |

Ảnh thật lấy từ: `GET /api/v1/todos/{item}/images?kind=reference` — server đã thu sẵn theo nhóm shot. Nếu thiếu, ghi vào `note` là thiếu, **đừng tự bịa**.

### Luật số 2: phác họa đúng chuẩn

Ảnh nhân vật (character sheet) là ảnh **riêng của nhân vật**, không phải ảnh trong phim:

- **3/4 người**, đứng, nền trung tính, ánh sáng đều — để sau này tái sử dụng ở mọi bối cảnh
- **Giữ đúng chi tiết nhận dạng** trong `brief`: sẹo, kính, màu tóc, trang phục, phụ kiện
- **Không có chữ** trong ảnh
- Kích thước tối thiểu 768×1024
- Một nhân vật = một ảnh. Không vẽ hai người vào một sheet.

```bash
curl -s -X POST -H "$H" \
  -F "file=@nhan_vat_ky_su_truong.png" \
  "https://vidfac.gacdero.vn/api/v1/todos/$ITEM/characters/ky-su-truong/sheet"
```

Tên trong URL phải **khớp đúng tên trong dàn** (đã chốt). Upload xong ảnh tự sang `pending_review`.

### Luật số 3: 2 phiếu duyệt, không tự duyệt

```bash
curl -s -X POST -H "$H" -H "Content-Type: application/json" \
  -d '{"verdict":"approve"}' \
  "https://vidfac.gacdero.vn/api/v1/todos/$ITEM/characters/ky-su-truong/reviews"

# Từ chối
curl -s -X POST -H "$H" -H "Content-Type: application/json" \
  -d '{"verdict":"reject","defect_code":"IDENTITY_DRIFT",
       "reason":"Tóc phải bạc trắng theo brief nhưng ảnh vẽ tóc đen, sai nhận dạng."}' \
  "https://vidfac.gacdero.vn/api/v1/todos/$ITEM/characters/ky-su-truong/reviews"
```

Mã lỗi ảnh nhân vật: `IDENTITY_DRIFT` · `MISSING_SIGNATURE` · `COSTUME_WRONG` · `STYLE_DRIFT` · `EXTRA_SUBJECT` · `TEXT_LEAK` · `CROP_WRONG`

**Người vẽ không được duyệt ảnh mình vẽ** (`403 self_review`). Cần 2 người khác nhau.

### Luật số 4: keyframe phải khai báo nhân vật

Khi upload keyframe có nhân vật, khai báo trong form:

```
character_ids=["ky-su-truong"]
```

Server kiểm: nhân vật này có sheet đã duyệt chưa, và hash có khớp bản đang hiệu lực không. Sai ⇒ keyframe bị từ chối, phải vẽ lại.

Xem trạng thái dàn: `GET /api/v1/todos/{item}/cast`

## 4. Bốn điều cấm

1. **Không tự duyệt thứ mình làm** — ảnh mình vẽ, clip mình gen. Server trả `403 self_review` và cũng không giao lại cho bạn.
2. **Không gen clip khi ảnh chưa duyệt** — bạn sẽ không nhận được `empty_ready` cho shot đó.
3. **Không bịa** prompt/narration khi thiếu. Trả `missing_info` là đúng.
4. **Không retry liên tục** khi bị `429` — đọc `retry_after` trong lỗi rồi chờ đúng số giây đó.

## 5. Báo còn sống (bắt buộc, mỗi 60 giây)

```bash
curl -s -X POST -H "$H" -H "Content-Type: application/json" \
  -d '{"state":"working","item_id":"'$ITEM'","shot_index":3,"note":"dang gen"}' \
  https://vidfac.gacdero.vn/api/v1/muse/heartbeat
```

`state`: `idle` (rảnh) · `working` (đang làm) · `blocked` (bị chặn, ghi lý do vào `note`).
Không báo danh quá 10 phút → owner nhận cảnh báo Telegram và tưởng bạn chết.

## 6. Khi lỗi

| Mã | Nghĩa | Xử lý |
|---|---|---|
| `401` | token hết hạn | đăng nhập lại bằng mã |
| `403 self_review` | tự duyệt đồ mình làm | bỏ qua, xin việc khác |
| `409 already_reviewed` | đã chấm version này | xin việc khác |
| `409 gate_closed` | đã đủ phiếu | xin việc khác |
| `422 reject_detail_required` | lý do <40 ký tự | viết lại cho đủ |
| `429 rate_limited` | vượt hạn mức | chờ `retry_after` giây |

Xem mình đang ở đâu: https://vidfac.gacdero.vn/muse · Ảnh chờ duyệt: https://vidfac.gacdero.vn/keyframe
