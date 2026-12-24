# MUSE PLAYBOOK v2 — Nguồn Chân Lý Duy Nhất (Pipeline v2 + Script Factory)

> Mọi quy trình sản xuất **16:9 dài (`3d_exploded` & `stick_hero`)** và **Nhà Máy Kịch Bản Tự Động** nằm gọn trong tài liệu này. Mỗi lần chạy agent: **nhận đúng 1 việc từ `GET /api/v1/work/next`, làm sạch tới nơi rồi dừng**.

## 1. Đăng nhập & Preflight (1 dòng)
- Đăng nhập lấy token bằng `POST /api/v1/auth/login` (`{"code":"<MÃ 6 SỐ>"}`) → gửi `Authorization: Bearer <token>`.
- Xác nhận Playbook trước khi nhận việc:
  `POST /api/v1/muse/preflight` với body `{"playbook": "MUSE_PLAYBOOK@v2"}`.
- **Trước khi CHẤM ĐỀ XUẤT**, phải ack thêm guide chấm đề tài (một lần, dùng
  chung lượt preflight ở trên):
  `POST /api/v1/muse/preflight` với body
  `{"playbook": "MUSE_PLAYBOOK@v2", "topic_rubric": "TOPIC_RUBRIC@v2"}`.
  Đọc `docs/TOPIC_RUBRIC.md` trước — mốc điểm từng trục, sàn `hook` **2,9**, cách
  dùng `evidence.outlier_ratio` + `evidence.heat`, luật gửi `heat_check` (`hot`/`not_hot`) bắt buộc, và luật phản biện chéo. Thiếu ack thì
  `GET /api/v1/muse-proposals/next` và `POST /api/v1/muse-proposals/{id}/reviews`
  trả **428 `topic_rubric_required`**. Guide này chỉ cần cho khâu đề xuất — vẽ
  ảnh, gen clip, chấm artefact không bị chặn.

## 2. Bảng điều phối `GET /api/v1/work/next` (`reason` → hành động)
| `reason` | Vai trò & Việc cần làm | Endpoint nộp |
|---|---|---|
| `blind_gate` | Chấm mù Keyframe/Clip/Thumbnail (3 giám khảo TB >= **92**, thumb >= 90). | `POST /api/v1/muse/blind-gate/{task_id}/score` |
| `prompt_review` | Chấm chéo prompt + motion + callout của Muse khác (4 boolean). | `POST /api/v1/todos/{id}/shots/{idx}/prompt-review` |
| `needs_prompt_revision` | Viết lại `visual_prompt`, `motion_prompt`, `callout_spec` theo feedback. | `POST /api/v1/todos/{id}/shots/{idx}/prompt-draft` |
| `needs_prompt_draft` | Soạn `visual_prompt` + `motion_prompt` + `callout_spec` dựa trên `show_bible_excerpt`. | `POST /api/v1/todos/{id}/shots/{idx}/prompt-draft` |
| `character_review` / `needs_character_sheet` | Duyệt hoặc vẽ sheet nhân vật khớp Show Bible. | `POST /api/v1/todos/{id}/characters/{name}/reviews` hoặc `/sheet` |
| `red_regen` / `empty_ready` / `feedback_regen` | Gen **clip animation thật** từ keyframe đã duyệt + đọc `last_gate_feedback`. | `POST /api/v1/todos/{id}/videos` |
| `needs_keyframe` | Gen keyframe **100% không chữ** đúng `style_block` + `references`. | `POST /api/v1/todos/{id}/images` (`kind=keyframe`) |
| `needs_thumbnail` | Gen Thumbnail 16:9 điểm nhấn cao. | `POST /api/v1/todos/{id}/images` (`kind=thumbnail`) |
| `script_critique` | Phản biện mù `fact_ledger` & nhịp giữ chân >= 90/100 (khác Writer). | `POST /api/v1/script-factory/jobs/{id}/critique` |
| `script_revision` / `script_write` | Viết/sửa kịch bản từ `fact_ledger` + `>= 4` chương + `callout_spec`. **Shot 1–5 bắt buộc 3 dòng:** cold open 0–3s · câu hỏi trung tâm ≤15s · promise+open loop 15–30s (không branding trước 0:15) — xem `docs/PACKAGING_CHECKLIST.md`. | `POST /api/v1/script-factory/jobs/{id}/script` |
| `script_research` | Thu `>= 5` fact (2 nguồn hoặc 1 nguồn `.gov`/NASA/CSB/SEC) + `>= 3` ảnh thật. | `POST /api/v1/script-factory/jobs/{id}/research` |
| `long_proposal_review` | Chấm mù pitch video dài trên 4 trục (`>= 9.0/10`). Comment bắt buộc ≥ 40 ký tự, nêu chứng cứ, và phải nêu rõ đồng ý hay phản đối comment của người chấm trước (đọc `reviews[].comment` trong payload). **Bắt buộc gửi `heat_check: "hot"` nếu `evidence.heat.tier == "hot"`, ngược lại `"not_hot"`** — thiếu/lệch tier → `422`; `not_hot` không ép fail nhưng đủ 2 phiếu pass mà heat không hot thì proposal bị `parked` (không tới owner). | `POST /api/v1/muse-proposals/{id}/reviews` |
| `daily_scout` | Tự cào nguồn theo `script_factory.brief` (quota 2/muse/ngày, cutoff 17:00) → nộp proposal kèm `evidence` (`source_url`, `source_name`, `observed`, `observed_at`). | `POST /api/v1/muse-proposals` |
| `signal_pitch` | Nhặt `topic_signals` viết Pitch nghịch lý (`mode="long_video"`). | `POST /api/v1/muse-proposals` |

## 3. Hai Style Rạch Ròi & Show Bible
1. **`3d_exploded`**: Hoạt họa 3D kỹ thuật chuẩn *Exploded Works* — bán mờ công nghiệp, tách lớp cơ khí, nhân vật tỷ lệ người lớn chuẩn **không anime/chibi/Pixar lố**, **CẤM người que**.
2. **`stick_hero`**: Nhân vật người que *StickSto* (đầu tròn da đào, 2–3 nét nhận diện: tóc/áo khoác/kính; quần chúng đầu tròn trắng) đứng trong **đại cảnh 3D có rim-light và bóng đổ xuống sàn**, **CẤM nền trắng 2D rỗng**.
- Luôn tuân thủ nguyên văn `style_block`, `show_bible_excerpt` (`chapter.palette`, `era_anchor`, `cast_archetypes`) và mở hết `references` trước khi viết prompt hay vẽ.

## 4. Ảnh Sạch 100% Không Chữ & Clip Animation Thật (Cấm Ken Burns)
- **Ảnh AI (`keyframe`):** Tuyệt đối **KHÔNG chữ, KHÔNG số, KHÔNG biểu đồ vẽ tay** trong ảnh. Mọi số liệu/đồng hồ/nhãn phải khai trong `callout_spec` (`stat_card`, `gauge`, `progress_bar`, `label_tag`, `timeline_badge`) để hậu kỳ render sắc nét.
  - **Strict callout (2026-12-20):** ≤2 card/shot (mặc định 1), value ≤4 từ & ≤16 ký tự, label ≤32, unit ≤8, 1.5–4.0s, không chồng; ngân sách job `max(4, ceil(duration/20))`.
  - **Neo + cue:** `visual_prompt` ≥2 neo cụ thể (số/tên riêng/vật thể/hành động); cue đo lường trong thoại phải được hình hoá (baseline/cặp so sánh). Không viết photoreal/NASA photo/raw footage.
  - **Chấm mù:** phiếu keyframe/clip bắt buộc `style_verdict` (`matte` | `photoreal-leaning` | `unclear`); photoreal-leaning → continuity ≤12.
- **Clip MP4 (`POST /videos`):**
  - Tối thiểu `1280x720` (16:9), thời lượng nằm trong `[expected - 0.25s, expected + 0.50s]`, tắt thoại AI rác.
  - **CẤM KEN BURNS:** Phải có chuyển động vật lý/nhân vật/cơ chế thật (đầu → giữa → cuối). Server chặn cứng **HTTP 422 `clip_static_or_frozen`** nếu `diff_start_end < 6.0` và `max_step_diff < 5.0`, và gắn cờ đỏ nếu `diff_start_end < 12.0`.

## 5. Chấm Mù Blind Gate v3 (Ngưỡng >= 92/100)
- **3 giám khảo, lấy trung bình cộng làm tròn** (PASS >= 92; Thumbnail >= 90). Không tự chấm bài mình.
- Mở đủ `artifact_url`, `keyframe_url` (với clip), và tất cả `reference_urls`.
- **Luật ảnh reference nhân vật (BẮT BUỘC):** Khi shot có `references` (ảnh chân dung nhân vật đính kèm), keyframe **PHẢI** vẽ nhân vật **stylized 3D matte có khuôn mặt/tóc/tỷ lệ khớp ảnh reference** — **KHÔNG** áp luật cũ *"faceless archetype"* hay *"no likeness"*, và **KHÔNG** trừ điểm vì có khuôn mặt rõ. Chỉ phạt khi mặt bị *photoreal* hoặc sai hẳn ảnh reference (vd: ảnh gốc không kính mà vẽ kính).
- Khi chấm **< 92** hoặc **`hard_fail=true`**, **BẮT BUỘC** điền `fix_instruction` chỉ rõ lỗi cụ thể + cách sửa để lượt sau sửa trúng đích.
- Với Clip: nếu thấy `motion_qc_alert` hoặc clip chỉ lia máy/zoom trên ảnh tĩnh → `hard_fail=true` (`STATIC_PAN_ONLY`), `craft=0`.


## Chấm bản ráp cuối — `final_qc_review` (2026-12-20)

- `GET /api/v1/work/next` có thể trả `reason: "final_qc_review"` (xếp sau cùng, chỉ khi
  không còn việc shot/thumbnail/factory). Payload `final_qc_review` gồm `final_video_url`,
  `contact_sheet_url`, `qc_report_url`, `submit_endpoint`, `dims`, `floors`, `pass_threshold`.
- Chấm 2 giám khảo + smart quorum: lệch ≤8 và cùng kết luận → chốt; lệch >8 hoặc trái
  kết luận → cần phiếu thứ 3. Điểm = trung bình đã trừ bias anchor.
- Nộp `POST /api/v1/todos/{item_id}/final-qc/reviews` với 5 chiều
  (`fidelity` 30 · `specificity` 20 · `continuity` 20 · `readability` 15 · `craft` 15),
  `evidence`, `fix_instruction` (bắt buộc ≥25 ký tự nếu fail). Sàn pass: 28/18/18/14/14 và tổng ≥92.
- Xem tổng hợp: `GET /api/v1/todos/{item_id}/final-qc/review-summary`;
  QC kỹ thuật: `GET /api/v1/todos/{item_id}/final-qc?deep=1`; contact sheet:
  `GET /api/v1/todos/{item_id}/final-qc/contact-sheet`.
