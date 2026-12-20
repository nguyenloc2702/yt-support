# CALIBRATION — bộ anchor 2026-12-20 (12 mẫu)

Thay bộ 20 anchor cũ (toàn `hard_fail=0`, lấy từ item khác → judge lệch nhau tới 10 điểm
mà không có mẫu fail nào để hiệu chỉnh). Bộ mới lấy từ artefact thật trên prod, đủ 3 loại:
pass, photoreal-leaning (fail continuity), hard_fail (clip STATIC/KEN BURNS + keyframe thiếu must_show).

## Bộ 12 anchor (đã ghi vào `gate_anchors`, xoá `gate_anchor_scores` để judge chấm lại)

| # | anchor_id | task_id | Loại | Điểm chuẩn | hard_fail | Lý do |
|---:|---|---|---|---:|---:|---|
| 1 | anc_20261220_01 | bgt_12051cff2aeb | PASS keyframe seq 20 | 92 | 0 | PASS keyframe seq 20 · chuẩn 92 |
| 2 | anc_20261220_02 | bgt_091500c04446 | PASS keyframe seq 18 | 92 | 0 | PASS keyframe seq 18 · chuẩn 92 |
| 3 | anc_20261220_03 | bgt_b8f08186e51c | PASS keyframe seq 15 | 94 | 0 | PASS keyframe seq 15 · chuẩn 94 |
| 4 | anc_20261220_04 | bgt_5b9b17167ae1 | PASS keyframe seq 10 | 94 | 0 | PASS keyframe seq 10 · chuẩn 94 |
| 5 | anc_20261220_05 | bgt_ac40f4f2f541 | PASS clip seq 6 | 93 | 0 | PASS clip seq 6 · chuẩn 93 |
| 6 | anc_20261220_06 | bgt_05f05d365273 | PASS clip seq 5 | 92 | 0 | PASS clip seq 5 · chuẩn 92 |
| 7 | anc_20261220_07 | bgt_f836b1ef054a | PASS clip seq 4 | 93 | 0 | PASS clip seq 4 · chuẩn 93 |
| 8 | anc_20261220_08 | bgt_5760022f5f85 | PASS clip seq 3 | 92 | 0 | PASS clip seq 3 · chuẩn 92 |
| 9 | anc_20261220_09 | bgt_66ed8a7d5fa7 | PHOTOREAL-LEANING keyframe seq 3 | 88 | 0 | PHOTOREAL-LEANING keyframe seq 3 · muse-02 88 |
| 10 | anc_20261220_10 | bgt_a7ebe0e04289 | PHOTOREAL-LEANING keyframe seq 3 | 86 | 0 | PHOTOREAL-LEANING keyframe seq 3 · muse-03 86 |
| 11 | anc_20261220_11 | bgt_791ae539aeda | HARD_FAIL clip seq 14 | 0 | 1 | HARD_FAIL clip seq 14 · muse-02 · STATIC/KEN BURNS: key ring, gates, paths, blue platform keys |
| 12 | anc_20261220_12 | bgt_8fdca79b517e | HARD_FAIL keyframe seq 52 | 0 | 1 | HARD_FAIL keyframe seq 52 · muse-05 · Missing must_show slender arm: panel mounts directly on whit |

## Luật hiệu chuẩn (P0-6)

- `ANCHOR_MIN = 10`: judge phải chấm ≥10 anchor mới có bias.
- Định kỳ: quá **40 phiếu** kể từ lần chấm anchor gần nhất → `needs_calibration=True`,
  `next_anchors` trả 3 anchor (ưu tiên hard_fail/fail) để chấm lại.
- Bias = trung bình(`total_judge − score_anchor`), trừ vào điểm từng phiếu trong
  `_calibrated_total` (blind gate) và `_adjusted` (final QC).
- Anchor scoring: `GET /api/v1/gate/anchors/next` → `POST /api/v1/gate/anchors/{id}/score`.
- Tool tái tạo: `python tools/seed_calibration_20261220.py --db <path> [--dry-run]`.
- Điểm chuẩn do agent chính chốt theo rubric + bằng chứng (ủy quyền D10), rationale ở bảng trên.

## Trạng thái sau khi dựng lại

- `gate_anchors`: 12 dòng (anc_20261220_01..12).
- `gate_anchor_scores`: 0 dòng — mọi judge phải chấm bộ mới trước khi bias được áp.
- Backup DB trước khi ghi: `_backup/video_system_pre_anchors_20261220.sqlite3` (prod).
