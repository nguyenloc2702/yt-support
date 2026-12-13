# MUSE_FLEET — quản lý nhiều muse mà không cần mỗi muse một Chrome profile

> Viết 2026-12-13, đối chiếu code: `auth.py` (`SESSION_TTL_SEC`, `make_token`),
> `service_muse_identity.py`, `main.py` (`/api/v1/auth/login`,
> `/api/v1/muse/identities`), `tools/muse_admin.py`.

## 1. Vì sao mô hình "1 Chrome profile = 1 muse" là sai

Mã 6 số **không phải** API key. Nó chỉ là giấy vào cửa:

```
POST /api/v1/auth/login  {"code":"<6 số>"}
  → {"identity":"muse-03","scope":"ingest","token":"<exp>.<identity>.<scope>.<mac>",
     "expires_in_sec": 2592000}
```

Token đó mang sẵn identity + scope, ký HMAC, sống **30 ngày**. Mọi request sau
chỉ cần header `Authorization: Bearer <token>` — không cookie, không phiên
trình duyệt, không profile.

Chrome profile chỉ cần thiết vì cookie phiên là **per-profile**: muốn 8 muse
trong 1 trình duyệt thì phải 8 profile. Nhưng khi dùng Bearer token thì một
profile có thể gọi 8 danh tính khác nhau, và một con agent không có trình duyệt
cũng gọi được. Giữ 54 profile chỉ để chứa 54 cookie là đang trả giá bằng thao
tác tay cho một thứ server đã cấp sẵn bằng token.

## 2. Hiện trạng (số thật trên prod, 2026-12-13)

| Chỉ số | Giá trị |
|---|---|
| Danh tính đã tạo | **54** (batch 2026-11-29) |
| Đã từng đăng nhập | 17 |
| **Chưa từng đăng nhập lần nào** | **37** |
| Đăng nhập trong 24h | 3 (muse-03, muse-05, muse-04) |
| Có token cache trên máy | 0 (tất cả đang đi đường cookie) |
| Judge thực sự tham gia chấm | 10 |

54 mã, 3 muse còn sống. Phần lớn "rối" là do số danh tính nhiều hơn số muse
thật gấp 18 lần.

## 3. Ba cách quản lý — chọn A

### A. Token per agent (khuyến nghị)

Mỗi muse = một token 30 ngày, dán một lần vào prompt/hệ thống của agent đó.
Không trình duyệt, không đăng nhập lại, không profile.

```bash
# 1. đổi mã lấy token (mã đọc từ /etc/muse/muse-01.env hoặc hỏi)
python3 tools/muse_admin.py login muse-01

# 2. in token để dán vào agent
python3 tools/muse_admin.py token muse-01
# 6b4518ba.muse-01.ingest.08e8c0080dbdd55e9b190b871996bd

# 3. kiểm tra token đang mang danh tính nào
python3 tools/muse_admin.py whoami muse-01
```

Trong prompt của agent chỉ cần thay dòng "Mã đăng nhập của bạn: `<MÃ 6 SỐ>`"
bằng:

```
Token của bạn (hạn 30 ngày): <token>
Mọi request: Authorization: Bearer <token>
```

Hết hạn thì `muse_admin.py token` tự đăng nhập lại bằng mã trong
`/etc/muse/muse-01.env` và in token mới. Không cần đụng tới trình duyệt.

**Ưu điểm:** 0 profile, 0 cookie, đăng nhập 1 lần/30 ngày/muse.
**Nhược:** token lộ = mạo danh được tới khi hết hạn → phải `rotate` (mục 6).

### B. Worker tự chạy trên VPS (cho muse chỉ chấm điểm)

Với muse chỉ làm việc chấm mù (không cần vẽ), không cần agent người: một
process systemd tự xin việc và tự nộp. Đã có sẵn unit + script điều khiển:

```bash
sudo install -m 644 deploy/muse@.service /etc/systemd/system/
sudo install -m 755 deploy/muse-fleet.sh /usr/local/bin/muse-fleet
sudo muse-fleet init 01 02 03      # tạo /etc/muse/muse-01.env (nhập mã 6 số)
sudo muse-fleet start 3            # bật muse-01..03
sudo muse-fleet status
```

Mỗi instance: `MemoryMax=1500M`, `CPUQuota=150%`, `Restart=always`,
`ProtectSystem=strict`, log riêng `journalctl -t muse-01`.
`EnvironmentFile=/etc/muse/muse-%i.env` chứa `MUSE_CODE=`; token do
`muse_admin.py` cache lại, worker không giữ mã trong RAM.

> Lưu ý: `muse@.service` đang trỏ tới `/opt/video-system/tools/muse_agent.py`,
> file này **chưa có**. Muốn dùng B thì phải viết worker trước (xem mục 8).

### C. Nhiều Chrome profile (bỏ)

Chỉ còn dùng khi cần **owner** mở UI. Muse không cần UI.

## 4. Lệnh thường dùng

```bash
python3 tools/muse_admin.py fleet                # bảng toàn bộ danh tính
python3 tools/muse_admin.py fleet --used-only    # chỉ ai từng đăng nhập
python3 tools/muse_admin.py next muse-03         # xin việc bằng token của muse
python3 tools/muse_admin.py score muse-03 bgt_xx --file score.json
python3 tools/muse_admin.py prune --days 14      # dry-run thu hồi mã chết
python3 tools/muse_admin.py prune --days 14 --apply
```

`fleet` đọc `last_login_at` + `muse_presence` + token cache, nên nhìn một bảng
là biết: ai còn sống, ai im bao lâu, ai đang `working` mà `stale`.

## 5. Cấu trúc đội hình đề xuất

Đừng giữ 54. Chia theo **vai**, không chia theo số:

| Vai | Số lượng | Danh tính | Scope | Ghi chú |
|---|---|---|---|---|
| Judge (chấm mù) | 4–5 | `judge-01..05` | `ingest` | chỉ chấm, không vẽ — tránh tự chấm bài mình |
| Generator (vẽ) | 3–4 | `gen-01..04` | `ingest` | chỉ vẽ keyframe/clip/thumbnail |
| Owner | 1 | `owner` | `admin` | PIN, không dùng mã muse |
| Audit | 1 | `owner-audit` | `admin` | chấm lại mẫu, đo drift |

Tên vai giúp `judge_stats` đọc được ngay: nhìn `judge=gen-02` là biết ngay
một máy vẽ đang đi chấm bài, thứ mà rubric cấm về tinh thần (peer review phải
là người không vẽ ra nó).

Thu hồi phần dư:

```bash
python3 tools/muse_admin.py prune --days 14 --apply   # 37 mã chưa từng dùng sẽ bị thu hồi
```

## 6. Xoay mã / thu hồi

```bash
python3 tools/muse_admin.py rotate muse-03     # mã cũ chết ngay, mã mới in ra 1 lần
```

- `rotate` → mã cũ **chết ngay**; token cũ vẫn sống tới hết hạn (30 ngày) vì
  token ký HMAC không tra DB. Muốn cắt token ngay thì phải `revoke`.
- `revoke` → chặn cả mã lẫn token (middleware kiểm `muse_identities` trước khi
  nhận token), nhưng muse đó không bật lại được — phải tạo danh tính mới.

Quy tắc: **lộ token → rotate; mất muse → revoke.**

## 7. Vì sao không dùng chung một mã cho nhiều worker

Hai process cùng identity sẽ:
- bị `403 self_judge_forbidden` khi chấm bài của nhau (server so
  `_artifact_author` với `judge`),
- cùng giữ `claim_lease` của một shot → tranh việc, một bên treo tới hết lease,
- làm `judge_stats` gộp hai hành vi khác nhau vào một dòng, mất khả năng phát
  hiện judge lệch.

## 8. Việc còn thiếu nếu muốn chạy hoàn toàn tự động

1. `tools/muse_agent.py` — worker thật (login → preflight → heartbeat →
   `work/next` → làm → nộp → dừng). Hiện chỉ có unit, chưa có file.
2. Model có vision để chấm ảnh/clip. Gateway `api.xkiro.com` đang dùng cho
   text; chấm mù cần gửi ảnh, phải xác nhận model nào nhận `image_url`.
3. Chấm clip cần lấy frame giữa (đầu–giữa–cuối) chứ không chỉ 1 ảnh — nếu
   không thì điều khoản "cấm Ken Burns" trong `ANIMATION_CLAUSE` không kiểm được.

Cho tới khi có (1)(2)(3), cách A là cách rẻ nhất: agent người/LLM vẫn làm việc,
nhưng đăng nhập bằng token chứ không bằng profile.

> **Cập nhật 2026-12-13 (tối):** mục (1) đã có — `tools/muse_agent.py` viết lại
> thành worker thật, và có thêm cửa `POST /api/v1/muse/visit`. Xem §9–§11.
> (2) và (3) vẫn còn thiếu, nên **chấm mù vẫn chưa tự động được**.

## 9. Hai cửa, đừng lẫn: `visit` và `work/next`

Đo trên prod 2026-12-13 22:5x: **55 danh tính, 0 con gửi heartbeat trong 5
phút.** Nhưng hàng đợi không trống — 177 signal `new` đang chờ viết đề xuất.
Nghĩa là muse *không tới*, chứ không phải *không có việc*. Hai bệnh đó chữa
khác nhau, và trước đây không có cửa nào phân biệt được.

| | `POST /api/v1/muse/visit` | `GET /api/v1/work/next` |
|---|---|---|
| Mục đích | "tôi còn sống, có gì cho tôi?" | "đưa tôi một việc" |
| Claim | **không** | **có** (lease 15 phút) |
| Ghi DB | 1 dòng heartbeat | claim + attempts |
| Ai gọi | mọi agent, mỗi 1–5 phút | chỉ khi sẵn sàng làm xong |

Vì sao phải tách: `work/next` claim ngay khi trả. Một agent chỉ muốn *xem* mà
gọi nó sẽ giữ một signal 15 phút rồi bỏ đi — đúng vết tích còn trên prod: 2
signal bị `muse-01` / `muse-05` giữ rồi biến mất, và 53 con còn lại không thấy
hai signal đó nữa.

`visit` trả về, trong một request:

```json
{
  "verdict": "work_available",
  "advice": "Có 177 việc loại `signal_pitch` đang mở. Gọi GET /api/v1/work/next ...",
  "next_action": {"kind": "signal_pitch", "available": 177,
                  "take": "GET /api/v1/work/next", "how": "Viết đề xuất long_video ..."},
  "available_total": 177,
  "sources": [ {"kind": "blind_gate", "available": 0}, ... ],
  "holdings": {"signals": 0, "shots_to_draw": 0, "total": 0},
  "buffer_full": false
}
```

Bốn `verdict` có thể gặp:

| verdict | nghĩa | phải làm |
|---|---|---|
| `work_available` | có việc, `next_action` chỉ đúng loại | gọi `work/next` |
| `you_are_holding` | đang giữ việc chưa nộp | nộp xong mới xin tiếp |
| `queue_empty` | mọi nguồn đều 0 | báo `idle` rồi nghỉ, đừng quay vòng |
| `blocked_by_preflight` | chưa ack SOP/contract/gate/rubric | đọc tài liệu rồi ack |

`visit` **không nhả claim**. Nhả là quyết định của `heartbeat` với `state=idle`,
không phải của một lần ghé xem — nếu không, con đang làm dở mà gọi visit sẽ mất
việc giữa tay. Khi không truyền `state`, worker tự suy: đang giữ việc →
`working`, không giữ → `idle`.

## 9b. Trả việc: `blocked` hoặc `release=true` — KHÔNG phải `idle`

`visit` không nhả claim. Muốn trả việc sớm thay vì đợi hết lease:

```bash
POST /api/v1/muse/heartbeat   {"state":"blocked","note":"kẹt chỗ nào"}
POST /api/v1/muse/heartbeat   {"state":"idle","release":true}
```

Response có `released_work: {signals, factory_jobs, shadow_tasks, total}`.
Claim trong bảng `shots` vẫn do `released_claims` lo như trước.

**Vì sao `idle` không nhả signal**: đo trên prod 2026-12-13, `muse-05` gửi
heartbeat `idle` **4 giây sau khi vừa nhận việc**. Với agent đó `idle` là
keepalive, không phải "tôi đã xong". Nhả ở `idle` là giật việc khỏi tay con
đang làm — đúng thứ tệ hơn cái nó định sửa. Có test chống hồi quy riêng cho
chuyện này (`tests/test_muse_release.py::test_idle_does_NOT_release_signal`).

## 10. Đội hình: số muse theo HÀNG ĐỢI, không theo số mã đã tạo

Lỗi cũ là tạo 54 mã rồi đi tìm 54 việc. Đúng ra phải ngược lại.

Số thật 2026-12-13 23:00:

| Nguồn việc | Đang mở | Vai cần |
|---|---:|---|
| `signal_pitch` (signal `new`) | **177** | pitcher (viết đề xuất) |
| `blind_gate` (task `open`) | 0 | judge — **không cần ai** |
| shot cần vẽ (job đang bật) | 0 | generator — **không cần ai** |
| `script_*` (factory) | 0 | writer — **không cần ai** |

Nên đội hình hôm nay là **3 pitcher, 0 judge, 0 generator**. Con số 3 đến từ
nhịp: một đề xuất `long_video` mất ~8–12 phút (paradox + ≥2 key_numbers có
nguồn + ≥2 visual_scenes), nên 3 con giữ được ~1 đề xuất/3 phút, đủ nhanh hơn
tốc độ owner duyệt.

Khi bật một job sản xuất thì bảng đổi ngay: generator lên (1 con/job đang bật),
judge lên (task `open` xuất hiện sau mỗi lần upload keyframe). Không cần đổi
cấu hình — chỉ cần cho đúng số con gọi `visit` và nhìn `next_action`.

**Đừng** bật 54 con: 54 heartbeat mỗi 20 giây là 2.7 request/giây vào một API
đang chạy trên máy 4 core (load 4.6), và 51 con sẽ nhận `queue_empty` liên tục
rồi bị phanh 429. Số con = số việc, không hơn.

## 11. Chạy worker

```bash
# ghé thăm, in bảng, một vòng rồi thoát
python3 tools/muse_agent.py --base https://vidfac.gacdero.vn --code <mã 6 số>

# ghé thăm mỗi 60 giây (giữ presence sống)
python3 tools/muse_agent.py --base https://vidfac.gacdero.vn --code <mã> --interval 60

# nhận đúng MỘT việc rồi in JSON cho agent làm (claim + lease)
python3 tools/muse_agent.py --base https://vidfac.gacdero.vn --code <mã> --take --json
```

`--take` **từ chối chạy** nếu preflight chưa ack (exit 3) và in ra cần đọc gì.
Đây là cố ý: ack nghĩa là "tôi đã đọc SOP", tự ack hộ là dạy agent bỏ qua đúng
thứ cổng đó canh.

Token cache ở `~/.muse/tokens/code-<mã>.json` (mode 0600), sống 30 ngày — chạy
lại không phải đăng nhập. Đổi server thì cache tự bỏ (`base` không khớp).

