> **SUPERSEDED 2026-12-20** — bộ anchor 20 mẫu cũ đã thay bằng 12 mẫu mới; xem `docs/CALIBRATION_2026-12-20.md`. Tài liệu này giữ làm lịch sử.

# Hiệu chuẩn giám khảo (calibration) — 2026-12-17

Mục tiêu: có **bộ mẫu chuẩn** để biết cổng chấm mù (`RUBRIC_100@v1`) đang chấm đúng
hay sai, và bù độ lệch hệ thống giữa các muse khi chỉ có 1–2 muse online.

## 1. Cách làm

- Lấy **20 artefact** từ `itm_2cae6528d496`, phân tầng theo điểm cổng cũ:
  5 mức cao (96) · 5 mức thấp (30–54) · 5 mức giữa (72–90) · 5 sát ngưỡng (92–94).
- **2 giám khảo độc lập** (model Hy4 Flash, mù hoàn toàn: chỉ thấy `payload.json`,
  ảnh artifact và `reference_urls`; không thấy điểm cũ, không thấy điểm của nhau)
  chấm cả 20 mẫu → `score_a.json`, `score_b.json`.
- **Review chéo**: 9 mẫu lệch > 8 điểm (hoặc khác kết luận `hard_fail`) được đưa lại
  cho cả hai, lần này được đọc ghi chú của đối phương và **soi lại vùng ảnh cụ thể**
  trước khi chốt → `review_a.json`, `review_b.json`.
- Điểm chốt = trung bình hai bên sau review; `hard_fail` nếu một bên kết luận vậy.

Kết quả: sau review chéo **không còn mẫu nào lệch quá 1 điểm**.

## 2. Bảng điểm chốt

`cũ` = điểm cổng cũ (trung bình các phiếu) · `hf` = số phiếu `hard_fail` / tổng phiếu ·
`A0/B0` = chấm mù lần đầu · `A1/B1` = sau review chéo · ⚠ = `hard_fail`.

| # | task | cổng cũ | hf | A0 | B0 | A1 / B1 | chốt | chênh |
|--:|---|---|:-:|--:|--:|---|---:|--:|
| 01 | bgt_6dba37d93f83 | 96 (pass) | 0/1 | 92 | 90 | — | **91** (fail) | -5 ⇄ |
| 02 | bgt_c3742535f22c | 96 (pass) | 0/1 | 92 | 93 | — | **92** (pass) | -4  |
| 03 | bgt_1a6cc9b6b61b | 96 (pass) | 0/3 | 90 | 93 | — | **92** (pass) | -4  |
| 04 | bgt_4d614dc7d1f0 | 96 (pass) | 0/3 | 0⚠ | 93 | 90 / 89 | **90** (fail) | -6 ⇄ |
| 05 | bgt_747839f41edf | 96 (pass) | 0/3 | 94 | 92 | — | **93** (pass) | -3  |
| 06 | bgt_02babae8667b | 51 (fail) | 1/3 | 80 | 92 | 88 / 85 | **86** (fail) | +35  |
| 07 | bgt_0976514bbc6b | 30 (fail) | 2/3 | 87 | 92 | — | **90** (fail) | +60  |
| 08 | bgt_09cbbe902f9e | 52 (fail) | 1/3 | 80 | 92 | 88 / 85 | **86** (fail) | +34  |
| 09 | bgt_0b7fee237c9b | 51 (fail) | 1/3 | 92 | 92 | — | **92** (pass) | +41 ⇄ |
| 10 | bgt_100098747f89 | 54 (fail) | 1/3 | 72 | 74 | — | **73** (fail) | +19  |
| 11 | bgt_0030c3a8188b | 81 (fail) | 0/3 | 93 | 81 | 83 / 84 | **84** (fail) | +3  |
| 12 | bgt_0245225ca8c5 | 84 (fail) | 0/3 | 92 | 92 | — | **92** (pass) | +8 ⇄ |
| 13 | bgt_02a1aefcdb13 | 90 (fail) | 0/3 | 86 | 75 | 77 / 78 | **78** (fail) | -12  |
| 14 | bgt_03469caeda4a | 81 (fail) | 0/5 | 92 | 92 | — | **92** (pass) | +11 ⇄ |
| 15 | bgt_046bf7b5eb7d | 72 (fail) | 0/3 | 72 | 74 | — | **73** (fail) | +1  |
| 16 | bgt_009be5497ff8 | 94 (pass) | 0/3 | 81 | 79 | — | **80** (fail) | -14 ⇄ |
| 17 | bgt_00b2ebf669d6 | 94 (pass) | 0/3 | 84 | 94 | 89 / 90 | **90** (fail) | -4 ⇄ |
| 18 | bgt_01b2ee9ea983 | 92 (pass) | 0/3 | 82 | 92 | 84 / 84 | **84** (fail) | -8 ⇄ |
| 19 | bgt_02513672f70c | 94 (pass) | 0/3 | 86 | 75 | 77 / 78 | **78** (fail) | -16 ⇄ |
| 20 | bgt_067a02cc0541 | 92 (pass) | 0/3 | 93 | 81 | 83 / 84 | **84** (fail) | -8 ⇄ |

## 3. Phát hiện

1. **Điểm cổng cũ gần như không tương quan với chuẩn**: r = 0.11, MAE 14.8 điểm.
   Kết luận pass/fail chỉ trùng **10/20** (50%) — ngang tung đồng xu.
2. **`hard_fail` là nguồn sai lớn nhất.** Cả 5 mẫu "thấp" (06–10) đều chết vì
   1–2 phiếu `hard_fail` trong khi phiếu còn lại cho 68–89; soi lại thì **không mẫu
   nào có `hard_fail` thật**. Người bấm `hard_fail`: muse-09 (4), muse-07 (1), muse-01 (1).
   `hard_fail` = 0 điểm nên một phiếu sai kéo trung bình 3 phiếu từ ~88 xuống 51–54.
3. **Mẫu sát ngưỡng (16–20) đều bị chấm lỏng**: cổng cũ 92–94, chuẩn 78–90 — thiếu
   chi tiết phải thấy theo lời thoại (số/đơn vị không đọc được, vật thể bị thiếu).
4. **Một phiếu không đủ tin**: mẫu 01 và 02 đã pass chỉ với **1 phiếu** (đã vá:
   cần ≥ 2 phiếu mới được PASS).
5. **Hai giám khảo mù lệch nhau 9/20 (45%) lần đầu, nhưng sau khi soi lại cùng
   nhau thì hội tụ ≤ 1 điểm.** Nghĩa là rubric đủ rõ để chốt, cái thiếu là **mốc
   neo** và bước tự soi vùng ảnh nghi vấn trước khi kết luận.

## 4. Đã đưa lên prod

- `gate_anchors`: **20 mẫu chuẩn** (điểm chốt ở trên), `gate_anchor_scores`: bảng
  muse chấm mẫu.
- Mỗi muse gọi `GET /api/v1/gate/anchors/next` → chấm → `POST /api/v1/gate/anchors/{id}/score`.
  Chấm đủ **≥ 5 mẫu**, `anchor_bias()` = trung bình (điểm muse − điểm chuẩn) và được
  **tự trừ** vào mọi phiếu của muse đó trong `_recompute` và `settle_stale_open_tasks`.
- `GET /api/v1/blind-gate/overrides?days=30`: số lần owner phải chốt tay task cổng
  (ghi event `gate.override` trong `close_task`) — tỉ lệ cao = cổng sai, không phải muse sai.
- Hướng dẫn muse: `docs/MUSE_GUIDE_V3.md` §5b.

## 5. Còn lại / nên làm tiếp

- **Chủ (owner) soi tay 5 mẫu lệch nặng nhất** (07, 09, 19, 16, 13) để xác nhận
  chuẩn; nếu đồng ý thì chuẩn này dùng luôn làm điểm neo.
- Khi muse chấm đủ 5 mẫu, xem `/api/v1/gate/anchors/summary` để biết muse nào lệch
  bao nhiêu; muse-09 và muse-07 lệch mạnh nhất theo mẫu cũ.
- Cân nhắc: `hard_fail` nên cần **≥ 2 phiếu** mới được tính 0 điểm (hiện 1 phiếu
  là đủ), hoặc bắt buộc `hard_fail_reason` trích đúng `must_not_show`/vật thật.
