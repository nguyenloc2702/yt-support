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
