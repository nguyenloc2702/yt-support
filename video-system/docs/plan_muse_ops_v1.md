# Plan: vận hành 50 muse — nhìn thấy + không tự bắn chân

**Ngày**: 2026-11-30 · **Trạng thái**: đang làm · **Người chốt**: owner

## Vì sao

Hai cổng duyệt (script + video) đã chạy, 54 identity đã cấp, dispatch đã đúng thứ tự. Nhưng vận hành 50 con cùng lúc còn thiếu ba thứ:

1. **Không biết con nào còn sống.** Muse chết giữa lúc gen → shot bị giữ chỗ tới khi lease hết hạn, owner không thấy gì.
2. **Không có phanh.** Một muse lỗi vòng lặp có thể upload hàng trăm clip/giờ, đốt tiền và rác đĩa.
3. **Không có màn hình.** Owner phải gọi API để biết chuyện gì đang xảy ra.

## Phạm vi (3 việc, làm song song)

| # | Việc | Ai làm | File sở hữu |
|---|---|---|---|
| A | Heartbeat + trạng thái hiện diện | subagent 1 | `service_muse_presence.py` + test |
| B | Giới hạn nhịp theo từng muse | subagent 2 | `service_rate_limit.py` + test |
| C | Trang `/muse` | subagent 3 | `frontend/muse.html`, `frontend/js/muse.js` |
| — | Schema, route, nối dây, review, deploy | supervisor | `store.py`, `main.py` |

**Luật chia file**: mỗi subagent chỉ chạm file của mình. `store.py` và `main.py` do supervisor giữ — bài học từ pha 0/1: hai agent cùng sửa `main.py` là mất việc của nhau.

## Dữ liệu (supervisor đã tạo)

```sql
muse_presence(identity PK, state, item_id, shot_index, note, last_seen)
  state ∈ idle | working | blocked
muse_rate_events(id PK, identity, action, at)  -- ghi event, count trong cửa sổ trượt
```

`muse_presence` **một row / identity**, không xoá khi muse im — `last_seen` cũ chính là tín hiệu treo. Không có row = chưa từng báo danh.

## Hợp đồng API

### A. Heartbeat
```
POST /api/v1/muse/heartbeat        (ingest)
  {"state":"working","item_id":"itm_…","shot_index":12,"note":"gen clip"}
  → 200 {"ok":true,"identity":"muse-07","last_seen":1795…}

GET  /api/v1/muse/live             (manager)
  → {"muses":[{name, scope, active, state, item_id, shot_index, note,
               last_seen, stale_sec, is_stale, last_login_at}],
     "stale_sec":300, "total":54, "stale":2, "working":40}
```
- `stale_sec` mặc định **300** (5 phút), env `MUSE_STALE_SEC`.
- `is_stale` = chưa có row, hoặc `now - last_seen > stale_sec`.
- Muse **không** báo danh vẫn phải xuất hiện trong `/muse/live` (lấy từ `muse_identities` LEFT JOIN presence) — nếu chỉ list presence thì con chết ngay từ đầu sẽ vô hình, đúng thứ ta cần thấy nhất.

### B. Rate limit
```
check(store, identity, action, limit, window_sec) -> None | raise RateLimitError(429, retry_after)
```
Hạn mức mặc định (env ghi đè được):

| action | limit | window |
|---|---|---|
| `upload` | 60 | 1 giờ |
| `review` | 300 | 1 giờ |
| `claim` | 600 | 1 giờ |
| `heartbeat` | 600 | 1 giờ |

Áp ở route: upload video, nộp phiếu chấm video, nộp phiếu duyệt script, claim shot. Heartbeat **không** chặn cứng (nếu chặn thì mất tín hiệu sống) — chỉ ghi nhận.

### C. Trang `/muse`
- Bảng 54 dòng: tên, scope, trạng thái (màu), đang làm gì (job + shot), lần cuối báo danh, số upload/phiếu nếu có.
- Tự làm mới 10s. Lọc theo `is_stale`. Không có nút ghi (chỉ đọc) — thao tác vẫn qua API.
- Dùng `apiFetch` trong `frontend/js/core.js`, CSS biến của `frontend/css/theme.css`, **dark theme**.

## Tiêu chí nghiệm thu

- [ ] `POST /muse/heartbeat` cập nhật đúng row, gọi 2 lần không tạo 2 row
- [ ] `/muse/live` trả **đủ 54** identity, kể cả con chưa từng báo danh (`is_stale=true`)
- [ ] Vượt hạn mức → `429` kèm `retry_after`, và **không** ghi dữ liệu nghiệp vụ
- [ ] Hạn mức đọc từ env, test đổi được
- [ ] Trang `/muse` mở được sau PIN, hiện đúng số liệu, không lỗi console
- [ ] Full suite xanh, ruff sạch, deploy xong health 200

## Rủi ro đã biết

| Rủi ro | Xử lý |
|---|---|
| Rate limit chặn nhầm muse khoẻ khi 50 con chạy | mặc định rộng (60 upload/giờ/con = 3000/giờ toàn hệ), chỉ chặn vòng lặp lỗi |
| `muse_rate_events` phình | dọn event cũ hơn 24h mỗi lần ghi (xác suất 1/50) |
| Heartbeat ghi DB mỗi 30s × 50 con = 100 write/phút | UPSERT 1 row/con, SQLite WAL chịu được; nếu nghẽn thì gộp theo phút |
| Trang `/muse` lộ thông tin | sau PIN gate như mọi trang khác, không endpoint public |

## Ngoài phạm vi

- Không tự kill muse treo (chỉ báo). Tự kill cần biết muse chạy ở đâu — chưa có.
- Không gửi Telegram cảnh báo (làm sau, dùng lại `notify` có sẵn).
- Không phân quyền theo vai — owner đã chốt một pool.

---

## Vòng 2 (2026-11-30 01:10) — đã giao

| Việc | Kết quả |
|---|---|
| Trang `/script` | Duyệt/từ chối script trên web, chặn submit khi lý do <40 ký tự, tạm dừng tự làm mới khi form đang gõ dở |
| `GET /api/v1/work/next` | Muse xin việc ở **bất kỳ job nào**, không cần biết `item_id`; trả kèm `item_id` + lease |
| Cảnh báo hồi phục | Muse báo danh lại sau khi bị cảnh báo → gửi 1 tin "đã sống lại" mỗi đợt |

### Nợ kỹ thuật đã biết (chưa sửa, ghi để không quên)

1. **`script_pending` và `missing_info` không giữ chỗ.** `next_shot` trả shot ở hai bucket này mà không có lease, nên hai muse gọi cùng lúc có thể nhận cùng một shot duyệt script. Chỉ hoạt động đúng khi cổng script TẮT (hiện tại: cả 78 job đều tắt). Muốn bật cổng cho job thật thì phải làm trước: thêm cột claim riêng cho duyệt script, hoặc dùng chung `review_claimed_by` với điều kiện bỏ ràng buộc `video_hash IS NOT NULL`.
2. **Trạng thái hồi phục không bền qua restart.** Dedupe "đã báo sống lại" nằm trong RAM (`_recovered_episodes`), vì bảng `muse_alerts` không có cột `recovered_at` và agent bị giới hạn file. Hệ quả: restart đúng lúc một muse vừa hồi phục → có thể gửi lại 1 tin. Muốn bền: thêm cột `recovered_at` + migration.

---

## Vòng 4 (2026-11-30 15:20) — đóng hai nợ

1. **Keyframe còn 1 phiếu duyệt** (owner chốt). Lý do: 4788 ảnh × 2 phiếu = 9576 lượt
   duyệt, không ai làm nổi; ảnh rẻ, sai thì vẽ lại. Vẫn đổi được bằng env
   `KEYFRAME_APPROVALS_NEEDED` (kẹp 1..3) nếu thấy lọt ảnh xấu.
2. **Trạng thái "đã báo sống lại" đã bền.** Thêm cột `muse_alerts.recovered_at`
   + migration, bỏ set trong RAM. Restart không còn gửi lặp.

Thêm trang `/keyframe` (duyệt ảnh: grid ảnh lớn, lightbox, reject có mã lỗi).

### Nợ còn lại

- `missing_info` trả shot mà không giữ chỗ — **đúng thiết kế** (đó là thông báo cho
  owner, không phải việc để làm), không cần sửa.
- Chưa có rate limit riêng cho hành động `keyframe` (dùng chung `upload`/`review`).

---

## Vòng 6 (2026-11-30 23:59) — nhân vật + ảnh thật + dọn máy

**Dọn máy**: xoá `agent-talk` + `support-image-edit` (backup 80.691.177 bytes lên
`gdrive:backups/retired.tgz` trước khi xoá). Đĩa 6.9G → **8.5G trống**.
8.5G còn lại là 8 image `entre-tb` đang chạy, không đụng.

**Cổng nhân vật** (mới): `item_cast` (owner khoá, không bỏ phiếu) →
`character_sheets` (2 phiếu duyệt ảnh) → keyframe. Dispatch thêm
`needs_character_sheet` và `character_review`, đứng TRƯỚC cổng keyframe.
Chưa khoá dàn thì bỏ qua (đó là việc của owner, không phải của muse).

**Ảnh thật**: collector viết lại, 4 nguồn free (NASA · Wikimedia · Smithsonian ·
Openverse), gom theo nhóm 5 shot, bắt buộc license + provenance, dedupe bằng
dHash. **Xoá hoàn toàn fallback sinh thẻ giả** — 118 ảnh `system_concept_card`
trong dữ liệu cũ là rác, không được tái sinh.

### Hai lỗi tự gây ra trong vòng này (đã sửa)

1. `submit_image` INSERT thêm 7 cột nhưng thiếu 1 placeholder ⇒ 500
   `database_error` ở mọi lần upload ảnh. Sửa bằng cách sinh placeholder từ
   danh sách cột thay vì đếm tay.
2. Collector mới gọi mạng thật với deadline 900s, mà `from-script` mặc định
   `collect_references=True` ⇒ **request treo tới 15 phút**, và cả suite test treo.
   Sửa: gate `VIDEO_REFERENCE_COLLECT_ENABLED` + deadline mặc định 45s.
   Conftest tắt collector để test không gọi mạng.
