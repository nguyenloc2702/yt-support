# Muse Handoff: Chốt Review ISS (34 Shot) & Danh Sách Job Backlog

> Tài liệu này tổng hợp:
> 1. Prompt / hướng dẫn nhanh để đưa **Muse thứ 3** vào chấm nốt **34 shot `generated`** của job **ISS (`itm_2cae6528d496`)** cho đủ điều kiện ráp thành phẩm (`confirm-assemble`).
> 2. Danh sách chi tiết 34 shot đang chờ phiếu review trên ISS.
> 3. Toàn bộ danh sách job `todo` đang có trong DB + trạng thái hàng đợi sản xuất (`production_queue`) và kho Script Factory.
>
> Hướng dẫn chuẩn tổng quát cho mọi Muse xem thêm tại: `video-system/docs/MUSE_PROMPT_PASTE_V2.md`.

---

## Phần 1 — Prompt Dán Cho Muse Thứ 3 (Vào Chấm Nốt ISS)

Copy nguyên khối dưới đây gửi cho Muse thứ 3 (nhớ thay `<MUSE_ID>` và `<PASSWORD>` nếu cần):

```markdown
Bạn là **Muse Reviewer / Worker** tham gia hệ thống sản xuất video `vidfac.gacdero.vn`.

### Mục tiêu ưu tiên số 1: Chốt nốt 34 shot `generated` của job ISS (`itm_2cae6528d496`)
Hiện tại job `itm_2cae6528d496` (*ISS — The Station With a Death Date (v7 · chuẩn)*) đã gen đủ **82/82 shot** (`48 green`, `34 generated`, `0 empty`, `0 red`). Thumbnail (`iss-v7-thumbnail-final-1280.png`) và audio (`812.2s`) đã sẵn sàng. Chỉ cần hoàn tất vòng chấm review còn thiếu trên **34 shot `generated`** là có thể ráp thành phẩm.

### Quy trình làm việc bắt buộc
1. **Đăng nhập & Preflight:**
   - `POST /api/v1/auth/login` để lấy token.
   - `POST /api/v1/muse/preflight` với body `{"playbook": "MUSE_PLAYBOOK@v2"}`.
   - Gửi `POST /api/v1/muse/heartbeat` định kỳ khi đang xử lý.

2. **Kéo việc theo hàng đợi chuẩn (hoặc pull thẳng review ISS):**
   - Cách chuẩn: gọi `GET /api/v1/work/next` (hiện `production_queue` chỉ bật `enabled=1` duy nhất cho `itm_2cae6528d496`).
   - Hoặc kéo trực tiếp shot cần review của ISS:
     `GET /api/v1/todos/itm_2cae6528d496/shots/next?mode=review`

3. **Tiêu chuẩn chấm gắt gao (không nương tay):**
   - Xem kỹ video thực tế và đối chiếu với kịch bản + keyframe của shot.
   - **Loại bỏ tuyệt đối Ken Burns / 2.5D tĩnh / lia camera trên ảnh tĩnh:** shot phải có **animation / chuyển động vật thể hoặc nhân vật thực sự**, mượt mà, khớp ngữ cảnh.
   - Nếu đạt chuẩn mới chấm đạt; nếu yếu animation, đứng hình lâu, sai nội dung hoặc lỗi hiển thị -> **đánh rớt kèm feedback cụ thể** để hệ thống nhả ra cho Muse khác gen lại.
   - Gửi kết quả chấm qua: `POST /api/v1/todos/itm_2cae6528d496/shots/{index}/reviews`

4. **Lưu ý vận hành:**
   - Lease timeout review/gen hiện là `600s` (10 phút), idle timeout `600s`. Đừng ngâm claim quá lâu nếu không xử lý.
   - Khi hết việc ở `itm_2cae6528d496`, tiếp tục gọi `GET /api/v1/work/next` hoặc báo lại cho coordinator để bật `production_queue` cho job tiếp theo.
```

---

## Phần 2 — Chi Tiết 34 Shot `generated` Đang Chờ Review Trên ISS (`itm_2cae6528d496`)

- **Tổng quan ISS (`itm_2cae6528d496`):** `82` shot | `48` `green` | `34` `generated` | `0` `empty` | `0` `red` | `0` rejected keyframes.
- **Danh sách 34 shot `generated` (theo index):**
  `1, 2, 3, 5, 6, 8, 9, 10, 11, 12, 13, 29, 33, 38, 44, 45, 46, 48, 54, 56, 57, 58, 59, 61, 67, 69, 71, 73, 75, 77, 78, 79, 80, 82`

| Người upload clip | Số lượng | Các shot index |
| --- | ---: | --- |
| `muse-01` | 14 | `2, 3, 11, 12, 13, 29, 33, 38, 44, 48, 54, 56, 78, 80` |
| `muse-05` | 20 | `1, 5, 6, 8, 9, 10, 45, 46, 57, 58, 59, 61, 67, 69, 71, 73, 75, 77, 79, 82` |

*(Ghi chú: Muse thứ 3 khi vào chấm sẽ tránh được xung đột `self_review` trên toàn bộ 34 shot do `muse-01` và `muse-05` upload.)*

---

## Phần 3 — Danh Sách Toàn Bộ Job `todo` Trong DB (22 Job)

Hiện tại trong `production_queue`, **chỉ có `itm_2cae6528d496` đang bật `enabled=1`**. Các job còn lại ở trạng thái `todo` để chọn bật tiếp sau khi chốt xong ISS:

| # | Item ID | Tên Job | Trạng thái | Số Shot | Queue |
| ---: | --- | --- | --- | ---: | --- |
| 1 | `itm_2cae6528d496` | ISS — The Station With a Death Date (v7 · chuẩn) | `todo` | 82 | `enabled=1` |
| 2 | `itm_84c352685b0b` | Dario Amodei: The Careful Man Who Outgrew the Hype Machine | `todo` | 67 | — |
| 3 | `itm_ce4e07df37fb` | Why SpaceX Launched 11,000 Satellites When 3 Could Cover Earth | `todo` | 32 | — |
| 4 | `itm_cae9405955d5` | Inside a US Nuclear Supercarrier: A Floating City That Never Stops | `todo` | 79 | — |
| 5 | `itm_ef34b2f06fe3` | What If Earth's Oxygen Doubled Overnight? | `todo` | 75 | — |
| 6 | `itm_815963b46679` | What If the Moon Suddenly Disappeared? | `todo` | 73 | — |
| 7 | `itm_b5a1a6cf5d16` | How North Korea Rehearsed the Binance Heist — The $1.5 Billion Bybit Robbery | `todo` | 74 | — |
| 8 | `itm_6e9db3c6275a` | How One Man Stole $4.5 Billion From a Whole Country — The 1MDB Heist | `todo` | 80 | — |
| 9 | `itm_2c926689c2b0` | How Drug Cartels Wash Billions — And Why Banks Let Them | `todo` | 81 | — |
| 10 | `itm_05409a34a9ab` | How Money Laundering Actually Works — The $2 Trillion Machine | `todo` | 83 | — |
| 11 | `itm_b08991295e30` | How One Man Stole $4.5 Billion From a Whole Country — The 1MDB Heist | `todo` | 84 | — |
| 12 | `itm_7d0851aea68f` | How Drug Cartels Wash Billions — And Why Banks Let Them | `todo` | 89 | — |
| 13 | `itm_16360b55877c` | How Money Laundering Actually Works — The $2 Trillion Machine | `todo` | 86 | — |
| 14 | `itm_c87806159973` | How Drug Cartels Wash Billions — And Why Banks Let Them | `todo` | 78 | — |
| 15 | `itm_01193b64c5ed` | How Money Laundering Actually Works — The $2 Trillion Machine | `todo` | 86 | — |
| 16 | `itm_920892f20d12` | What If World War II Never Happened? | `todo` | 141 | — |
| 17 | `itm_5379e0765229` | What If Money Disappeared Overnight? | `todo` | 146 | — |
| 18 | `itm_b521dc3cb487` | Waymo vs Tesla — How Waymo Won the Robotaxi War, and Tesla Is 15 Cars Behind (120 Shots) | `todo` | 120 | — |
| 19 | `itm_86bc6e7975ad` | Gold Crash — The $5,595 Gold Crash: Why Central Banks Are Secretly Buying Gold (110 Shots) | `todo` | 110 | — |
| 20 | `itm_3a06d630861d` | Tesla + SpaceX Merger — How Elon Musk Plans to Merge Tesla and SpaceX Into a $3.5 Trillion Empire (126 Shots) | `todo` | 126 | — |
| 21 | `itm_058b4e398dad` | Anthropic IPO — How Anthropic Became the Most Dangerous IPO of the Decade (132 Shots) | `todo` | 132 | — |
| 22 | `itm_84578a0ea49b` | BlackRock (v0.3) — How Aladdin & Larry Fink Built BlackRock (130 Shots) | `todo` | 130 | — |

---

## Phần 4 — Trạng Thái Kho Tín Hiệu Script Factory

- `topic_signals` (`status='new'`): **385** tín hiệu đang chờ.
- `script_factory_jobs`: **0** job đang chạy.
