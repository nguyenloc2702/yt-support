# Luồng nghiệp vụ thật trên prod

> Đọc từ **code + config + DB prod** lúc 09:55 ngày 29/11/2026, không chép lại tài liệu cũ — vì tài liệu cũ đang sai ở 43 chỗ (xem `ops/library-audit-2026-11-29.md`).  
> Mục đích: anh đối chiếu với kỳ vọng. Chỗ nào lệch, xem mục 7.

---

## 1. Bốn vai

| Vai                    | Đăng nhập                      | Quyền    | Được làm gì                                                           |
| ---------------------- | ------------------------------ | -------- | --------------------------------------------------------------------- |
| **Owner** (anh)        | PIN 6 số → cookie `vs_session` | `admin`  | duyệt proposal, duyệt brief, publish YouTube/Instagram, xoá, cấu hình |
| **Muse** (agent video) | API key                        | `ingest` | nhận việc, submit keyframe/clip, chấm chéo board, ráp video           |
| **Critic / Reviewer**  | API key                        | `ingest` | chấm proposal (3 lượt), chấm shot (2 pass), ký script                 |
|                        |                                |          |                                                                       |
|                        |                                |          |                                                                       |
|                        |                                |          |                                                                       |
| **Hệ thống**           | —                              | —        | assembler + ffmpeg, uploader YouTube, prune thư viện, xoá mềm         |

Điểm quan trọng: **muse không tự đăng YouTube được** — `POST /youtube/publish` yêu cầu scope `admin`. Người đăng luôn là owner.

---

## 2. Sơ đồ

```
Ý TƯỞNG
  │  POST /muse-proposals            (muse đề xuất)
  ▼
3 reviewer chấm  ──2 pass & ≥9.5──▶  awaiting_owner ──owner duyệt──▶ convert-to-brief
  │  (hết 12h → expired)                    │
  │  2 fail → rejected                      ▼
  │                                    BRIEF (approval_mode: calendar / objection / hard)
  │                                         │  objection: 30 phút để phản đối
  │                                         ▼
  │                                    SCRIPT DUEL — author + critic ký cùng content_hash ⇒ agreed
  │                                         ▼
  │                                    ITEM + SHOTS (shot-checklist)
  │                                         ▼
  │                                    KEYFRAME → VIDEO → BOARD 2 PASS → GREEN
  │                                         ▼
  └──────────────────────────────────▶ CONFIRM-ASSEMBLE (3 cổng 409)
                                            ▼
                                       ASSEMBLE (audio + BGM + limiter)
                                            ▼
                                       OWNER PUBLISH (YouTube / Instagram)
```

---

## 3. Dây A — video dài EN (8–13 phút)

| #  | Bước                 | Endpoint                                     | Trạng thái                               | Ai làm                   | Cổng chặn                                                                                                      |
| -- | -------------------- | -------------------------------------------- | ---------------------------------------- | ------------------------ | -------------------------------------------------------------------------------------------------------------- |
| 0  | Đề xuất ý tưởng      | `POST /api/v1/muse-proposals`                | `proposed`                               | muse                     | —                                                                                                              |
| 1  | Chấm đề xuất         | `POST /muse-proposals/{id}/reviews`          | `under_review`                           | 3 reviewer               | **2/3 pass**, điểm **≥ 9.5**, hết **12 giờ** → `expired`                                                       |
| 2  | Owner duyệt          | `POST /muse-proposals/{id}/approve`          | `awaiting_owner` → `needs_script`        | owner                    | —                                                                                                              |
| 3  | Ra brief             | `POST /muse-proposals/{id}/convert-to-brief` | —                                        | owner                    | `target_duration` mặc định **780s (13 phút)**, deadline **8h**, chỉ trong **8h–18h**                           |
| 4  | Duyệt brief          | `POST /briefs/{id}/approve`                  | `draft` → `approved`                     | owner                    | `objection` mode: chờ **1800s** cho phản đối; `hard` = duyệt ngay; `calendar` = theo lịch                      |
| 5  | Viết & ký script     | `POST /script-proposals` + `/sign`           | —                                        | author + critic          | đủ **2 chữ ký cùng `content_hash`** (có author) ⇒ `agreed`                                                     |
| 6  | Tạo item + shot list | `POST /todos/from-script`                    | `draft` → `analyzing` → `todo`           | muse                     | —                                                                                                              |
| 7  | Keyframe             | `POST /todos/{id}/keyframes`                 | `keyframe_pending` → `keyframe_approved` | muse                     | ảnh sai style/size → `held` + `KEYFRAME_*_FAIL`                                                                |
| 8  | Gửi clip             | `POST /todos/{id}/videos`                    | `generating` → `generated`               | muse                     | lệch thời lượng > **0.25s/shot** → `held` + `DURATION_MISMATCH`                                                |
| 9  | Chấm board           | `POST /todos/{id}/shots/{n}/reviews`         | `generated` → `green`/`red`              | 2 reviewer **khác nhau** | **chấm mù**: chưa chấm thì không thấy điểm người trước; người upload không được chấm bài mình; 1 fail ⇒ **đỏ** |
| 10 | Ráp                  | `POST /todos/{id}/confirm-assemble`          | `assembling` → `ready`                   | owner hoặc muse          | 3 cổng dưới                                                                                                    |
| 11 | Đăng                 | `POST /todos/{id}/youtube/publish`           | `completed`/`exported`                   | **owner only**           | —                                                                                                              |

### Ba cổng của `confirm-assemble`

| Cổng             | Điều kiện                                            | Mã lỗi 409                    | Cách vá                                    |
| ---------------- | ---------------------------------------------------- | ----------------------------- | ------------------------------------------ |
| Shot đỏ          | không còn shot `board_status='red'`                  | `assemble_blocked_red`        | làm lại shot đỏ                            |
| Chưa review      | mọi video **mới** (không grandfathered) phải `green` | `assemble_blocked_unreviewed` | chấm đủ 2 pass                             |
| Thiếu thời lượng | tổng clip ≥ audio − **0.5s**                         | `video_duration_shortfall`    | gửi thêm clip, hoặc `allow_shortfall=true` |
| Thiếu thumbnail  | phải có ảnh `kind=thumbnail`                         | `thumbnail_missing`           | upload thumbnail                           |

---

## 4. Dây B — shorts (30–60 giây)

```
draft ──▶ scripted ──┬──▶ queued ──▶ rendering ──▶ ready
                     │      (phát job cho agent ngoài)
                     ├──▶ producing ──▶ ready        (máy tự tổng hợp)
                     └──▶ ready                      (upload thẳng MP4)
```

| Bước           | Endpoint                            | Ghi chú                                                                                   |
| -------------- | ----------------------------------- | ----------------------------------------------------------------------------------------- |
| Tạo short      | `POST /api/v1/shorts`               | mode + source_text                                                                        |
| Sửa script     | `PATCH /shorts/{id}/script`         | —                                                                                         |
| Nạp audio      | `POST /shorts/{id}/audio`           | timeline shot phải **liên tục**, shot đầu ≈ 0s (±0.5s), tổng lệch audio ≤ `max(0.6s, 2%)` |
| Phát job       | `POST /shorts/{id}/publish-job`     | → `queued`; **agent ngoài tự poll** `GET /shorts/{id}/job`                                |
| Agent gửi clip | `POST /shorts/{id}/clips`           | dung sai cộng dồn **0.25s × số scene**                                                    |
| Ráp            | `POST /shorts/{id}/assemble`        | thiếu thời lượng → 409 `video_duration_shortfall`                                         |
| Tự tổng hợp    | `POST /shorts/{id}/produce`         | TTS + clip, timeout **900s**                                                              |
| Đăng           | `POST /shorts/{id}/youtube/publish` | **owner only**                                                                            |

---

## 5. Âm thanh — hai chuẩn khác nhau, đừng lẫn

|                   | Video dài EN                                                                | Short                            |
| ----------------- | --------------------------------------------------------------------------- | -------------------------------- |
| Master            | **−14 LUFS**, TP **−1.0 dBTP**                                              | **−16 LUFS**, TP **−1.5 dBTP**   |
| BGM bed           | **−34 LUFS** (~20 dB dưới giọng)                                            | **−26 LUFS** (~12 dB dưới giọng) |
| Duck khi có thoại | −20 dB                                                                      | −20 dB                           |
| SFX               | −15 dB                                                                      | −15 dB                           |
| Limiter           | 192 kHz                                                                     | 192 kHz                          |
| Gain BGM          | `bed_target − track_lufs`, clamp [−30, −6] dB — **không dùng volume phẳng** | như trái                         |

Nguồn: `config/audio_config.yaml`, `config/short_config.yaml`.

---

## 6. Luật 0 — điều kiện nhận việc

Muse phải đọc 3 tài liệu trước khi làm bất cứ việc gì, và khai trong báo cáo đầu phiên:

```
read_sop: ops/muse-sop.md@v2 · read_contract: 08_muse_contract.md@v4
```

| id                     | đường dẫn                                               |
| ---------------------- | ------------------------------------------------------- |
| `knd_e3f339c0c410fb2f` | `ops/muse-sop.md` — SOP vận hành                        |
| `knd_bfc9a33b23606c28` | `read_me/08_muse_contract.md` — hợp đồng muse ↔ vidfac  |
| `knd_3dd4844803855d31` | `notes/00-start-here-lam-video-theo-chuan.md` — mục lục |

Thiếu dòng `read_sop` = chưa đủ điều kiện nhận việc. Test `tests/test_knowledge_contract.py` khoá điều này.

---

## 7. Chỗ luồng đang lệch kỳ vọng — anh quyết

Đây là những điểm tôi thấy **code đang chạy khác với một luồng sản xuất chặt**, không phải lỗi cú pháp:

1. **Short `queued` không có hạn chót.** Phát job xong, nếu không agent nào poll thì job nằm `queued` vĩnh viễn — đúng như `sho_e82b0996baa8` đang treo. Đề xuất: TTL 24h → tự `failed` + báo Telegram.
2. **Item không có "nhận việc" (claim) cho muse.** Hai muse cùng mở một job là cùng submit clip được; chỉ *shot đỏ* và *review* mới có lease (`claimed_by`). Audit cũng ghi `work_claims` chưa làm. Đề xuất: claim theo item, lease 30 phút.
3. **Proposal cần 3 reviewer.** Nếu thực tế chỉ có 1–2 critic thì mọi đề xuất sẽ `rejected` sau 3 lượt (2 fail là chốt sớm), không bao giờ tới tay anh. Cần xác nhận: hiện có mấy agent chấm?
4. **`allow_shortfall=true` cho phép ráp thiếu thời lượng.** Đây là cửa duy nhất để "vẫn ráp cho xong" — nếu anh không muốn muse tự dùng, phải chặn ở scope (hiện `ingest` gọi được).
5. **Brief `objection` tự duyệt sau 30 phút, nhưng prod không có kênh báo.** Cơ chế có đủ (scheduler `start_objection_scheduler` + `AgreementNotifier` phát `agreement.next_action_changed`), nhưng bảng `webhooks` trên prod đang **0 dòng** → không ai nhận được gì. Telegram chỉ được dùng trực tiếp cho *proposal chờ duyệt*, không dùng cho brief. Nếu anh muốn biết "brief nào sắp tự duyệt" thì phải cấu hình webhook.
6. **Không có bước "duyệt cuối" trước khi đăng.** `confirm-assemble` ráp xong là `ready`; publish chỉ kiểm scope `admin`, không kiểm chất lượng. Nếu muốn "ráp xong phải owner xem rồi mới cho đăng" thì phải thêm trạng thái.

---

## 8. Checklist một vòng việc của muse (bản rút gọn)

1. Đọc SOP + contract, khai `read_sop` / `read_contract`.
2. `GET /api/v1/agent/inbox` → xem `red_regen_shots` (của mình), `red_unclaimed`, `empty_ready_shots`, `waiting_review_shots`.
3. Làm shot: keyframe → video → submit kèm `covered_shot_indexes`.
4. Chấm chéo: chỉ chấm shot **không phải của mình** và **chưa chấm version này**.
5. Shot đỏ → đọc `regen_brief` (mã lỗi + hướng dẫn) rồi làm lại.
6. Đủ xanh → báo owner ráp; **không tự publish**.
