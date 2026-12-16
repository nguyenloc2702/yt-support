# GATE AUDIT — hệ thống chấm điểm đã hoàn chỉnh chưa

> Số liệu lấy trực tiếp từ prod `2026-12-13 01:00`, sau khi chốt ngưỡng 92 và
> bắt buộc `fix_instruction`. Đọc kèm `QUALITY_GATE_V2.md`, `BLIND_GATE_API.md`.

## 1. Cái đang chạy đúng

| Cơ chế | Trạng thái | Bằng chứng |
|---|---|---|
| Chấm mù (không thấy điểm người trước) | ✅ | `_blind_payload` không trả `blind_gate_scores` |
| Cấm tự chấm bài mình | ✅ | `403 self_judge_forbidden`, so `_artifact_author` |
| 1 phiếu / judge / task | ✅ | `UNIQUE(task_id, judge)` + `409 already_scored` |
| hard_fail tuyệt đối | ✅ | `dims = {k:0}`, tổng 0, reject ngay không chờ đủ phiếu |
| Buộc `fix_instruction` khi fail | ✅ (từ 2026-12-13) | `422 fix_instruction_required` |
| Early-fail khi không thể đạt ngưỡng | ✅ | `_recompute` nhánh `max_possible < need_score` |
| Quorum fallback chống deadlock | ✅ | `settle_stale_open_tasks`, chờ 30 phút |
| Circuit breaker 3 lần fail | ✅ | `_record_shot_fail_once` → `needs_revision` → `needs_owner` |
| Telemetry lệch judge | ✅ | `judge_stats` trả `peer_bias`, `flag` |
| Cảnh báo muse treo | ✅ | `muse_alerts` (`episode_started`, `recovered_at`) |

Phân bố điểm cho thấy thang điểm **có phân biệt thật**, không phải dấu rubber
stamp: 321 phiếu <60, 319 phiếu 60–79, 1166 phiếu 80–91, 942 phiếu 92–95,
378 phiếu 96–100. Tỉ lệ đạt tổng = 142/926 = **15,3%**.

## 2. Cái còn hở — 11 điểm, xếp theo mức thiệt hại

### N1. Judge lệch nhau 16,7 điểm mà không ai chặn

| judge | phiếu | điểm TB | peer_bias | pass@92 |
|---|---|---|---|---|
| muse-01 | 762 | 75,39 | −5,92 | 14,6% |
| muse-05 | 704 | 75,30 | −5,36 | 14,6% |
| muse-09 | 590 | 83,48 | +4,19 | 66,4% |
| muse-08 | 303 | 86,16 | +4,56 | 62,7% |
| muse-07 | 275 | 80,05 | −1,55 | 72,0% |
| muse-04 | 233 | 92,09 | **+11,20** | 66,1% |
| muse-06 | 224 | 91,26 | **+11,06** | 74,1% |

Cùng một hồ artefact, muse-01 cho đạt 14,6% còn muse-07 cho đạt 72% — **gấp 5
lần**. Với ngưỡng 92 và trung bình 3 phiếu, việc một clip đạt hay không phụ
thuộc vào *ba muse nào rơi vào task đó*, không phụ thuộc chất lượng clip. Chỉ
2/10 judge bị gắn cờ `outlier_lenient`, và cờ đó **không dẫn tới hành động gì**.

→ Cần: bộ mẫu chuẩn (calibration set) + cấm chấm khi lệch.

### N2. `DISAGREEMENT_LIMIT` / `EXTRA_JUDGES` là code chết

`service_blind_gate.py:28-29` khai báo `EXTRA_JUDGES = 0`,
`DISAGREEMENT_LIMIT = 10`, `MAX_JUDGES = DEFAULT_JUDGES = 3`. Không chỗ nào
đọc. Nghĩa là ý định "3 judge lệch >10 điểm thì thêm judge thứ 4" **chưa được
nối**. Với mức lệch ở N1, đây đúng là trường hợp cần nhất.

### N3. Không có sàn theo từng chiều

`fidelity` nặng 30 điểm và là chiều "có đúng vật thật không". Hiện một clip
`fidelity=22, specificity=20, continuity=20, readability=15, craft=15` = 92 vẫn
**đạt**, dù sai vật thật 8 điểm. Không có luật `fidelity >= 24`.

### N4. Trung bình cộng, không phải trung vị

`final = round(sum(totals)/len(totals))`. Một judge rộng tay 100 kéo được
(100+88+88)/3 = 92. Trung vị của cùng bộ là 88. Với lệch hệ thống 16 điểm,
trung bình cộng là công thức dễ bị một phiếu chi phối nhất.

### N5. Số phiếu thay đổi → ngưỡng thay đổi ngầm

- 41 task chốt bằng **1 phiếu**, 21 task bằng **2 phiếu** (quorum fallback),
  703 task bằng 3, **161 task bằng 5** (thời `need_judges=5`).
- `_recompute` lấy trung bình **tất cả** phiếu có mặt, nên "92 điểm" của task
  5 phiếu không cùng nghĩa với "92 điểm" của task 3 phiếu.
- 337/926 task có `final_score` lệch >1 so với trung bình 3 phiếu đầu.

→ Cần: chốt trên **N cố định** (đúng 3 phiếu, hoặc trung vị 3), và ghi rõ
`policy_version` lên task.

### N6. Ba ngưỡng cùng tồn tại

`threshold`: 90 × 2 task, 92 × 639, 95 × 368. Task cũ giữ 95 vĩnh viễn. Không
sai về kỹ thuật (task chốt ngưỡng lúc tạo), nhưng báo cáo trộn ba chuẩn vào
một tỉ lệ đạt duy nhất là số vô nghĩa.

### N7. 746/1806 phiếu dưới ngưỡng không có `fix_instruction`

Lịch sử để lại. Đã chặn ở cửa nộp từ 2026-12-13, nhưng 746 phiếu cũ vẫn là
"fail mà không nói sửa gì" — muse regen bằng `last_gate_feedback` rỗng.

### N8. Thumbnail gần như không được chấm

5 phiếu tổng cộng cho toàn bộ thumbnail, 1 hard_fail. `THUMBNAIL_PASS = 90`
tồn tại nhưng thumbnail không nằm trong chuỗi cổng của pipeline v2. Đây là
trường duy nhất ảnh hưởng CTR mà lại không có cổng.

### N9. Clip gần như không có dữ liệu

57 phiếu clip (26 hard_fail, điểm TB 49,9) so với 3064 phiếu keyframe. Điều
khoản "cấm Ken Burns" trong `ANIMATION_CLAUSE` chưa từng được kiểm ở quy mô.
8 task clip mở lúc 01:00 hôm nay là lần đầu cổng clip chạy thật.

### N10. Không có calibration / anchor set

`anchor_seq` trong schema là để neo clip vào keyframe, **không** phải mẫu
chuẩn. `QUALITY_GATE_V2.md:80` viết "không đạt calibration → đổi giám khảo"
nhưng không có bảng mẫu, không có code so sánh, không có ngưỡng.

### N11. Không có đường khiếu nại và không đo drift theo thời gian

- `close_task` cho owner đè kết quả, nhưng không đếm tỉ lệ đè → không biết
  cổng đang sai bao nhiêu.
- `judge_stats` chỉ có một cửa sổ `days`, không có chuỗi thời gian → không
  thấy muse-01 đang chấm chặt dần hay lỏng dần.

## 3. Đề xuất, theo thứ tự nên làm

| # | Việc | Vì sao trước | Công |
|---|---|---|---|
| 1 | **Calibration set**: 20 artefact owner đã chấm tay, lưu `gate_anchors`. Muse mới phải chấm đủ 20; lệch >8 điểm hoặc xếp hạng Spearman <0,8 → chỉ được vẽ, không được chấm | Sửa gốc của N1, làm mọi số khác có nghĩa | 1 ngày |
| 2 | **Nối `EXTRA_JUDGES`**: 3 phiếu lệch max−min >10 → mở phiếu thứ 4 mù, chốt bằng **trung vị** | N2+N4, sửa ngay bằng 20 dòng | 2 giờ |
| 3 | **Sàn `fidelity >= 24`** khi tổng >= ngưỡng | N3, chặn "đúng điểm nhưng sai vật thật" | 1 giờ |
| 4 | **Cố định N=3 + `policy_version`** trên task; task 5 phiếu cũ đánh dấu `legacy` | N5+N6, để tỉ lệ đạt có nghĩa | 3 giờ |
| 5 | **Bịt thumbnail**: thêm `needs_thumbnail` vào cuối chuỗi v2 với `THUMBNAIL_PASS=90` | N8, trường ảnh hưởng CTR lớn nhất | 4 giờ |
| 6 | **Đo drift**: bảng `judge_daily` (ngày, judge, phiếu, TB, pass_rate) + cảnh báo khi lệch 7 ngày >5 điểm | N11, phát hiện trước khi lệch thành hệ thống | 3 giờ |
| 7 | **Đếm owner override**: `gate_overrides` + báo cáo tỉ lệ đè theo tuần | N11, thước đo cổng đang đúng hay sai | 2 giờ |
| 8 | **Chấm clip bằng 3 frame** (đầu/giữa/cuối) thay vì 1 ảnh | N9, không có nó thì `ANIMATION_CLAUSE` không kiểm được | 1 ngày |

## 4. Kết luận

Hệ thống **đủ chắc để không cho artefact rác đi qua** (chấm mù, hard_fail
tuyệt đối, cấm tự chấm, circuit breaker, chống deadlock đều có thật và đã chạy).
Nhưng nó **chưa đủ chắc để nói "92 điểm" là một đại lượng ổn định**: cùng một
clip, đổi ba judge là đổi kết quả, và ba ngưỡng khác nhau đang cùng tồn tại.

Nói cách khác: cổng đã kín, nhưng **thước đo chưa được hiệu chuẩn**. Việc 1 và
2 ở bảng trên là hai việc rẻ nhất đổi được nhiều nhất — làm xong thì con số 92
mới thật sự là 92.

---

## 5. Cập nhật 2026-12-17 — đã thực thi

Ràng buộc thực tế: chỉ 1–3 muse online, không sắp được nhiều muse cùng lúc. Nên
nhóm đề xuất "cần ≥3 judge đồng thời" (gọi judge thứ 4, trung vị 3 phiếu, cố
định N=3) **bỏ**; ba việc không cần đồng thời thì làm:

| Việc | Trạng thái | Bằng chứng |
|---|---|---|
| **1 phiếu không được chốt PASS** | ✅ `settle_stale_open_tasks`: 1 phiếu + verdict pass ⇒ `continue`, task ở lại `open` | `test_blind_gate_excludes_keyframe_author_...` (settled == 0) |
| **Cổng thumbnail (≥ 90)** | ✅ upload thumbnail trên item v2 tự tạo task `THUMBNAIL_RUBRIC@v1`, threshold 90; `check_assemble_gate` chặn ráp tới khi `passed`; trượt ⇒ dispatcher phát lại `needs_thumbnail` kèm `gate_feedback`, tối đa 3 lần | `tests/test_thumbnail_gate.py` (8 test) |
| **Drift theo tuần** | ✅ `judge_stats` trả `weeks[]` mỗi judge + `drift_delta`, `drift_flag` (`drift_strict`/`drift_lenient` khi lệch ≥5 điểm so với các tuần trước, cần ≥3 tuần có ≥5 phiếu) | `test_judge_stats_reports_weekly_drift` |

**Rút lại:** sàn `fidelity >= 24`. Đo trên prod: 0/1088 phiếu đạt có
`fidelity < 24` (1063 phiếu ở 27–30, 25 phiếu ở 24–26). `hard_fail` cho
silhouette sai đã bắt đúng — thêm sàn chỉ là luật không bao giờ chạy.

**Sửa kèm:** `THUMBNAIL_MEANING` ghi trần 25/25 trong khi `DIMENSIONS` cho
30/20 ⇒ một judge chấm đúng nghĩa chỉ đạt tối đa 95, ngưỡng 90 hoá 95% thang.
Đã đồng bộ về 30/20.

**Chưa làm:** calibration set + hiệu chỉnh lệch (cần owner chấm tay 20 ảnh);
`gate_overrides` (chưa có event override nào để đếm).
