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
