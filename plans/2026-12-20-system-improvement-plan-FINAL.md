# PLAN FINAL — Cải thiện hệ thống vidfac cho các job sau ISS v9

- Ngày: 2026-12-20 02:05 (GMT+7). **Bản FINAL — thay thế** bản draft v3 (`2026-12-20-system-improvement-plan.md`) và tiếp thu toàn bộ phản biện (`2026-12-20-plan-review.md`).
- Trạng thái: **SẴN SÀNG APPLY — owner đã ủy quyền toàn bộ quyết định (02:02), không còn câu hỏi mở.**
- Phạm vi: áp cho **job mới**; ISS v9 (`itm_0904dad63976`) đã chốt, không làm lại. Job cũ vẫn re-render/re-assemble được (backward-compatible, nhánh lenient).
- Căn cứ: QC ISS v9 80/100 (5 lỗi) + **586 phiếu gate từ DB prod** (subagent truy vấn read-only) + xác minh code từng dòng (subagent kỹ thuật, đo PIL + pytest) + dry-run DB prod + research yt-scout/gh-scout.
- **Mục tiêu chính thức: ổn định 93–95/100, pass 92 ngay lần chấm đầu.** Không bảo đảm 97+ mọi job (guardrail không thay được chất lượng nội dung từng job).

## 0. Vấn đề cần xử lý (bằng chứng đã xác minh)

| # | Lỗi | Bằng chứng | Nguyên nhân gốc (file:line đã xác minh) |
|---|---|---|---|
| 1 | Card cắt chữ mép phải | shot 81 `first piece · last piece` (24 ký tự = 600px, tràn 162px) | `service_overlays.py:353` box_w=310×scale cố định; 11 lệnh draw.text (386–428) không clamp. Scale=frame_h/720 → 1080p: value 45px, box 465px chỉ chứa **~17 ký tự mono** |
| 2 | Card value rỗng | shot 33–34: 2027/2029/2031/2032 thành hộp trống | `validate_callout_spec` cho value="" khi có label (82–85); gauge/progress vẽ chuỗi gộp, stat_card có fallback "DATA" (400/416/425) |
| 3 | Overlay quá dày | 116 card/59 shot, 14 cặp chồng, max 3/shot | `MAX_ITEMS_PER_SHOT=3` (27); không luật overlap/duration |
| 4 | Video ngắn hơn audio 1.105s | 783.125s vs 784.230s | tpad per-shot (876–897) chỉ pad trong span từng layer; **gap giữa các layer không được phủ**; mux `-c:v copy -t audio_dur` (1109–1121) không kéo dài; `_verify_final_export` (249–300) không kiểm duration stream, fail-open khi thiếu ffprobe; `final_dur` đọc container duration che lỗi. Nghi vấn gate shortfall 0.5s (777–793) bị `allow_shortfall=True` bỏ qua — check payload prod |
| 5 | Style drift photoreal | shot 35/43/64 (t≈320/400/600) | **Drift vào từ KEYFRAME, cả 2 gate mù**: kf pass 94×3 (continuity 18–19), clip pass 94/92/92, 0 mention photoreal/12 phiếu. Clip so keyframe đã drift → "khớp hoàn hảo". RUBRIC_100 dòng 4 "không chấm style" + photoreal không có trong must_not_show → không có cơ sở phạt. 82 prompt đã ghi "NOT photoreal" sẵn, model phớt lờ → regex ROI thấp |
| 6 | Specificity hụt có hệ thống | 52 phiếu ≤16: 24 cue đo lường không hình hóa, 19 thiếu chi tiết hero | **must_show trống 81/133 kf (61%) + 69/119 clip (58%)**; tự sinh từ reference facts (`service_blind_gate.py:845–852`), không refs → trống; luật ≥2 neo chỉ ở rubric phía judge, authoring không enforce (`service_prompt_authoring.py:863–919`) |
| 7 | Giám khảo lệch | spread mean 10.16 (249 task đa phiếu); muse-02 avg 91.05 vs muse-06 82.18; vụ 96/85/82 và 91/0/74 | Calibration hỏng: 20 anchor **toàn hard_fail=0** từ item khác; ANCHOR_MIN=5 (code) vs rubric đòi 10; muse-03 chấm 213 phiếu không refresh; `_effective_totals:1584` bỏ phiếu hf lẻ |
| 8 | Hook/packaging chưa chuẩn | 13 phút chưa title/thumb/chapter/AI disclosure/SRT rời | Không checklist (lưu ý: **không ảnh hưởng điểm rubric**, phục vụ retention/view) |

## 1. Nguyên tắc thiết kế

1. Không đụng dữ liệu job đã xong — chỉ sửa code + test + docs + data anchor.
2. Strict cho nội dung mới, lenient cho job cũ (cờ `strict=True` ở authoring; renderer/assembler nhận spec cũ).
3. **Mọi lệnh chặn phải có remediation loop trước** (pad video, loudnorm, fix_instruction regen) — tối đa 3 vòng, quá 3 → `needs_owner`, không để job kẹt vô hạn.
4. Luật phải đến tai agent: mã lỗi 422 rõ + gợi ý sửa + docs sync cùng đợt + hiển thị board/scoreboard. **Sửa cả tài liệu mâu thuẫn cũ** (RETENTION_SPEC_V1, MUSE_TASK gốc) và instruction giám khảo.
5. Đo được: mỗi gói có test hồi quy + KPI sau 1 job; KPI gồm cả **điểm 5 chiều**, không chỉ thông số kỹ thuật.
6. Không dependency nặng mới (ffmpeg/ffprobe/PIL sẵn có; tái dùng parser ebur128 của `service_bgm.py:71–84` và mastering chain `audio_generator_en.py:642–701`).
7. Mỗi gói 1 commit riêng, rollback bằng hằng số, không sửa logic khi rollback.

## 2. QUYẾT ĐỊNH ĐÃ CHỐT (owner ủy quyền 02:02 — không hỏi lại)

| # | Vấn đề | Quyết định |
|---|---|---|
| D1 | Ngưỡng strict callout | ≤2 card/shot (mặc định 1); **value ≤4 từ VÀ ≤16 ký tự** (hạ từ 24 — hộp chỉ chứa ~17 ký tự ở font đầy đủ; card shot 81 viết lại `first · last`); label ≤32; unit ≤8; mỗi card 1.5–4.0s; không chồng thời gian |
| D2 | Sàn font | `_fit_text min_ratio=0.85` (≈3.5% chiều cao khung, ~38px@1080p); không co dưới sàn — hết chỗ thì truncate `…`. **Không nới box_w.** Value mới ≤16 ký tự nên gần như không phải co; legacy dài bị co tối đa 15% rồi cắt, không tràn |
| D3 | Ngân sách card | `max(4, ceil(audio_duration_sec/20))` → 13 phút = **40 card**, là **chuẩn mới chính thức**. Sửa RETENTION_SPEC_V1 §3 (8–10 card/phim → công thức), MUSE_TASK.md gốc §10 (dòng 283), brief job sau + instruction giám khảo final QC (không trừ điểm theo brief 8–10 cũ) |
| D4 | Rollout | 2 pha: Phase A quan sát trên **1 job full-length kế tiếp** (không phải pilot) → Phase B cưỡng chế khi đạt tiêu chí §5 |
| D5 | Phase B chặn gì | Chặn `completed` khi: av_duration_match=False (sau auto-pad) / loudness_ok=False (sau auto-fix) / black/freeze/silence fail / **rubric final <92** / insufficient_anchors / missing_visual_cue / vượt budget card. true_peak chỉ warn. Remediation ≤3 vòng → needs_owner |
| D6 | Loudness auto-fix | **CÓ** — tái dùng mastering chain sẵn có (loudnorm 2-pass I=-14:TP=-1:LRA=11), tối đa 1 lần, đo lại; chỉ chặn khi vẫn fail. `_verify_final_export` fail-closed khi thiếu ffprobe, đọc duration từng stream |
| D7 | Docs sync | Bắt buộc cùng đợt, **danh sách file đã sửa đúng**: MUSE_PLAYBOOK_V2, MUSE_TASK_V9, MUSE_TASK.md gốc, RETENTION_SPEC_V1, MUSE_GUIDE_V3 (instruction judge), RUBRIC_100 (dòng 4 + calibration 10), prompt template, muse-sop (chỉ verify) |
| D8 | Git/deploy | Bước 0: commit 36 file dirty (tracked) sang nhánh `wip/pre-hardening-20261220` (giữ local, không push) → main sạch → branch `feat/system-hardening-20261220`. Commit theo gói. PR vào main, CI xanh → **owner chỉ bấm merge** (push main tự deploy prod — đây là chốt an toàn duy nhất, không phải câu hỏi mở). File thực tế ~14–18 |
| D9 | Style drift | **P0-7 nâng cấp là gói chính** (style_profile vào mọi payload + style_verdict bắt buộc + clamp continuity + clip so style show + sửa rubric). P0-4 regex là lớp phụ, scope phủ định **theo câu** (không theo comma), giới hạn 30 phút; motion_prompt style check → P2 |
| D10 | Calibration | **Rebuild bộ anchor: 12 cái** (8 pass 92–96 + 2 photoreal-leaning fail continuity 10–12 + 2 hard_fail: Ken Burns, thiếu must_show), lấy từ artefact ISS v9/stick_hero sẵn trên prod. **ANCHOR_MIN=10** (rubric thắng code). Định kỳ 40 phiếu → chấm lại 3 anchor (≥1 fail/hf). Bias correction áp vào điểm final. Điểm chuẩn anchor do agent chính chốt theo rubric + bằng chứng đo, ghi rationale trong `docs/CALIBRATION_2026-12-20.md` |
| D11 | Giao thức chấm final | **2 giám khảo đã calibrate, smart quorum**: lệch ≤8 chốt; >8 hoặc trái kết luận → phiếu 3; điểm = trung bình đã trừ bias. Sampling chuẩn: contact sheet + mọi cửa sổ overlay + 30s đầu/cuối + 10 frame ngẫu nhiên. Ghi 5 chiều + evidence vào event `todo.final_qc` |
| D12 | Neo authoring | **≥2 neo cụ thể** trong visual_prompt (con số/tên riêng/vật thể/hành động); tự seed must_show từ neo khi không có reference; checklist cue đo lường ở script/pre-gen. Phase A warn + telemetry, Phase B block 422 |
| D13 | Mục tiêu điểm | Ổn định 93–95, pass 92 first-pass. Sàn chiều: **fidelity ≥28, specificity ≥18, continuity ≥18, readability ≥14, craft ≥14** |
| D14 | Giãn/bớt | P1-2 gom JSON schema → P2; PySceneDetect optional P2; packaging_check.py tool → P2 nếu thiếu giờ (docs checklist giữ P1); hard cap 8s/shot, LoRA, Remotion, character DNA, multi-engine, CLIP: không làm đợt này |
| D15 | Baseline test | Sửa fixture trước tiên: FakeProbe 1280×720 (`conftest.py:80`) → 1920×1080 khớp render_spec (`service_qc.py:51`). 5 fail là fixture drift, không phải thiếu OCR (plan cũ chẩn đoán sai) |
| D16 | Backward compat | Job cũ render/assemble lại qua nhánh lenient; ISS v9 không đụng. Check payload `todo.assembled` prod của ISS v9: gate shortfall có bị allow_shortfall vô hiệu không → ghi kết luận vào docs, bịt lỗ nếu có |

## 3. Các gói thay đổi

### P0-1 — Overlay/callout hardening + sàn font
**File:** `service_overlays.py`, `service_prompt_authoring.py`, `tests/test_callout_hardening.py` (mới), `tests/test_prompt_authoring.py`.
- `_fit_text(draw, text, base_size, max_w, bold, mono, min_ratio=0.85)`: co từng bước tới sàn; vẫn rộng → truncate `…`. `_text_width` fallback an toàn; `_load_font` thêm `@lru_cache(256)`.
- `_draw_card`: mọi dòng (value, unit, label, gauge/progress value, label_tag, timeline_badge, chuỗi gộp `f"{val} {unit}"`, fallback "DATA") qua `_fit_text`, max_w = box_w − pad trái − pad phải (gauge chừa 78×scale). Không còn đường vẽ ra ngoài hộp.
- Value rỗng + có label → label thành value chính; phủ cả gauge/progress/label_tag.
- `_safe_box_xy`: margin_x = max(24, 5% frame_w), margin_top = max(24, 6% frame_h), subtitle_safe_bottom = 80% frame_h.
- `validate_callout_spec(raw, *, strict=False)`: strict = D1 (≤2 card, value ≤4 từ & ≤16 ký tự, label ≤32, unit ≤8, 1.5–4.0s, không overlap). Mã lỗi: `too_many_callouts`, `callout_value_missing`, `callout_value_too_long`, `callout_label_too_long`, `callout_unit_too_long`, `callout_too_short`, `callout_too_long`, `callout_overlap`. Lenient giữ luật cũ (3 card, truncate 40/64/20) + shrink có sàn.
- Hằng số `STRICT_CALLOUT_RULES=True`; `_validate_callout_and_numbers` gọi strict=True (một dòng, `service_prompt_authoring.py:927`).
- Test: _fit_text width ≤ max_w (3 chuỗi); pixel-ink 1920×1080 không pixel nào ngoài box với value 16 ký tự; value rỗng có ink; bảng 8 lỗi strict + 1 hợp lệ; legacy 3 card chồng vẫn OK; **font sau fit ≥ 0.85×base**; sửa test cũ cửa sổ 4.5s (`test_prompt_authoring.py:68`) → ≤4.0s không chồng.
- Acceptance: 0 tràn/cắt, 0 rỗng, ≤2 card/shot mới, font ≥3.5% chiều cao, job cũ render lại không vỡ.

### P0-8 — Enforce neo cụ thể + cue đo lường lúc authoring (GÓI MỚI)
**File:** `service_prompt_authoring.py`, `service_contract.py`/`service_script_factory.py`, `service_blind_gate.py` (seed must_show 845–852), tests.
- Đếm neo trong visual_prompt body: biểu thức số (digits + unit), tên riêng (capitalized/entity list), thuật ngữ reference-facts (tái dùng `terms()`), vật thể/hành động từ shot contract. **≥2 neo khác loại hoặc cùng loại nhưng khác đối tượng**; thiếu → `insufficient_anchors` (Phase A: warning; Phase B: 422 + gợi ý "thêm con số/tên/vật thể cụ thể").
- Auto-seed `must_show` từ 2–3 neo mạnh nhất khi shot không có reference (bịt lỗ trống 61%/58%); giữ nguyên khi có refs. Xóa phụ thuộc `must_show_empty_clause` cho task mới.
- Checklist cue: trích con số/phép so sánh từ narration ("twice", "2×", "faster", "%", đơn vị) → mỗi cue phải map tới một cụm hình trong visual_prompt/must_show ("2× faster" → baseline + jet dài gấp 2). Thiếu → `missing_visual_cue` (warn A / block B trước khi gen clip).
- Hằng số `STRICT_ANCHOR_RULES` (A: warn, B: block).
- Test: prompt 0/1/2 neo; so sánh "twice as fast" thiếu baseline → flag; seed must_show khi không refs; legacy không vỡ.
- Acceptance: 100% prompt mới ≥2 neo; ≥95% task mới có must_show khác rỗng; kỳ vọng specificity 17→18–19, fidelity +1.

### P0-7 — Style enforcement thật ở gate (NÂNG CẤP, gói chính chữa drift)
**File:** `service_blind_gate.py` (payload `_blind_payload` ~1019–1024 + instruction + vote schema), `RUBRIC_100.md`, data anchor, docs.
- Mọi gate payload (keyframe + clip) kèm `style_profile` của show (palette/chất liệu/ánh sáng).
- Vote bắt buộc `style_verdict ∈ {matte, photoreal-leaning, unclear}` khi `STYLE_GATE_V2=True`; evidence phải nêu phán quyết texture. Server **clamp continuity ≤12** nếu verdict=photoreal-leaning (không hard_fail — giữ nguyên tắc contract); total <92 → fix_instruction → regen.
- Clip gate: instruction so với **style_profile của show trước**, keyframe trước chỉ là tham chiếu thứ cấp (phá drift normalization).
- RUBRIC_100 dòng 4 sửa: "Chấm nội dung là chính; style chấm theo style_profile của show — lệch chất liệu rõ (photoreal/NASA thay vì matte stylized) → continuity ≤12, ghi rõ evidence."
- Anchor photoreal-leaning: 2 cái fail (continuity 10–12, total 84–88) + nằm trong bộ 12 của D10.
- Test: payload có style_profile; verdict thiếu → 422; clamp hoạt động; anchor mới nạp được.
- Acceptance: 0 shot photoreal-leaning lọt green; kỳ vọng continuity 15→18–19, fidelity 26→28–29.

### P0-2 — Final-cut QC module
**File mới:** `service_final_qc.py`; route `main.py`; tests.
- `probe_streams` (duration từng stream, w/h/fps/pix_fmt, sr/ch, size, bit_rate); `measure_loudness` (ebur128 peak=true — **tái dùng parser `service_bgm.py:71–84`**); `detect_segments` (blackdetect d=0.5 pix_th=0.10; freezedetect n=0.003 d=1.5; silencedetect n=-45dB d=2.0); `count_scene_cuts` chỉ khi deep=True.
- `run_final_qc(path, *, expected_audio_dur=None, deep=False)`: av_duration_match |v−a| ≤0.25s; audio_matches_item ≤0.25s; loudness_ok −14±0.5 LUFS; true_peak ≤−1 dBFS **warn**; no_black/freeze/long_silence. **Thiếu ffprobe → ok=False, issue `probe_unavailable` (fail-closed).**
- Route GET `/api/v1/todos/{item_id}/final-qc?deep=0|1` (auth read, threadpool) + CLI `python -m backend.app.service_final_qc <file> [--deep]`.
- Test: clip 3s/3s pass; 2s video + 3.2s audio → av_duration_mismatch; file thiếu → missing_file; thiếu ffprobe giả lập → probe_unavailable.
- Acceptance: chạy trên file ISS v9 (VPS) phải báo av_duration_mismatch 1.105s + true_peak_too_hot −0.8.

### P0-3 — Assembler: cân bằng A/V + loudness auto-fix
**File:** `service_assembler.py`, tests.
- Sau concat (~1014, nhánh use_real_ffmpeg): probe joined; audio_dur − joined_dur > 0.05s → `_pad_joined_video` (tpad=stop_mode=clone:stop_duration={pad+0.25}, libx264 veryfast crf hiện hành, yuv420p) → mux dùng file padded. Đây là chỗ hỏng thật (gap giữa layers); không sửa pad_dur_sec per-shot.
- `_verify_final_export`: đọc duration v_stream/a_stream; |v−a| > 0.30s → Phase A event `todo.export_qc_warning`, Phase B RuntimeError. **Fail-closed khi thiếu ffprobe.** Trả video_duration_sec/audio_duration_sec; bỏ container duration làm nguồn chân lý.
- Loudness: QC fail → gọi lại mastering chain (`_master_voice_only`/loudnorm 2-pass, tối đa 1 lần) → đo lại → vẫn fail mới chặn (D5/D6).
- Check prod payload `todo.assembled` ISS v9: allow_shortfall có bật không → ghi kết luận + bịt lỗ nếu cần (D16).
- Test: 2 file lệch duration → Phase B raise; pad 2s+3s ≥3s; video ≥ audio không đổi; loudness mock fail → gọi autofix 1 lần.
- Acceptance: final |v−a| ≤0.3s; loudness trong ngưỡng hoặc đã auto-fix; chi phí re-encode chỉ khi lệch >0.05s (~1–2 phút/13 phút).

### P0-4 — Photoreal guard (lớp phụ, giới hạn 30 phút)
**File:** `service_prompt_authoring.py` (sau style_block, ~881–897), tests.
- Regex `photorealistic|photoreal|hyper-?realistic|photo-real|raw footage|stock footage|nasa photo|nasa photograph`; **scope phủ định theo CÂU** (tách bằng `. ; ! ?` và newline, KHÔNG theo comma) — câu chứa `no/not/never/avoid/without/non-` trước match thì bỏ qua.
- Test bắt buộc: bắt "a photorealistic NASA photo"; **không bắt** "no distorted hands, photorealistic human anatomy on stick characters" (câu plan cũ tự mâu thuẫn — comma-split sẽ bắt oan câu này).
- motion_prompt: KHÔNG đụng đợt này (P2). Hằng số `PHOTOREAL_GUARD`.
- Thừa nhận ROI thấp (0 hit ISS v9, prompt đã lock sẵn) — không đầu tư quá 30 phút.

### P0-5 — Docs sync (danh sách file ĐÃ SỬA ĐÚNG)
**File:** `docs/MUSE_PLAYBOOK_V2.md`, `docs/MUSE_TASK_V9.md`, **`MUSE_TASK.md` gốc (§10 dòng 283)**, **`docs/RETENTION_SPEC_V1.md` (§3 dòng 64 + gate 120px)**, `docs/MUSE_GUIDE_V3.md` (§5 judge instruction + §5b calibration), `docs/RUBRIC_100.md` (dòng 4 + mục Calibration 10 mẫu), prompt template trong `service_prompt_authoring.py`, `_library/ops/muse-sop.md` (verify, hiện không nhắc card).
- Callout: mặc định 1 card/shot, tối đa 2; value ≤4 từ & ≤16 ký tự (vd `first · last`); label ≤32; unit ≤8; 1.5–4.0s; nối tiếp không chồng; value không rỗng.
- Budget: công thức D3 thay mọi con số 8–10 cũ; nêu rõ chuẩn mới cho cả judge final QC.
- Style: không mô tả chất liệu ảnh thật/NASA/raw footage; style_verdict bắt buộc khi chấm; photoreal → continuity ≤12.
- Neo: ≥2 neo cụ thể + cue đo lường phải hình hóa; bảng mã lỗi 422 mới + cách sửa.
- Acceptance: docs phủ 100% mã lỗi mới; không còn mâu thuẫn 8–10 vs 40 ở bất kỳ file nào agent/judge đọc.

### P0-6 — Kỷ luật giám khảo (rebuild calibration + telemetry)
**File:** `service_blind_gate.py`, `main.py` scoreboard, data anchor, `docs/CALIBRATION_2026-12-20.md` (mới), tests.
- **Bộ anchor mới 12 cái** (D10): 8 pass + 2 photoreal fail + 2 hard_fail (Ken Burns clip seq35, thiếu must_show), nguồn artefact prod sẵn có; điểm chuẩn + rationale từng chiều ghi trong CALIBRATION doc (agent chính chốt theo ủy quyền).
- `ANCHOR_MIN` 5→**10**; `needs_calibration` thêm định kỳ: >40 phiếu kể từ lần gần nhất → chấm lại 3 anchor (≥1 fail/hf); `next_anchors` ưu tiên anchor chưa chấm + anchor fail.
- Scoreboard: thêm `last_calibrated_at` (bias/anchors_scored đã có sẵn tại `anchor_summary:1672–1691`, peer_bias tại `judge_stats:2181–2261` — không làm lại).
- **Bias correction áp vào điểm final QC** (dùng `adjusted_total` sẵn có).
- Telemetry 422 đếm theo code → event/scoreboard.
- Test: judge 40 phiếu → needs_calibration True; anchor fail nạp được; bias trừ đúng; scoreboard field mới.

### P1-3 — Final QC vào vòng đời job (ĐÚNG ĐIỂM MÓC)
**File:** `service_assembler.py` (confirm_and_assemble ~1127–1166), `main.py` board/event, tests.
- Hook **trước transition COMPLETED** (sau verify ~1127), phủ cả đường tay lẫn auto; KHÔNG hook ở auto_assemble (chạy sau completed).
- Phase A: chạy run_final_qc + chấm rubric 2 judge (D11) → event `todo.final_qc` {ok, issues, av_delta, loudness, checks, rubric: 5 chiều, judges, bias_adjusted} + board summary; không chặn.
- Phase B: chặn completed theo D5; giữ `assembling` + error_detail; **xử lý riêng để không rơi vào except generic → FAILED (1227–1236)**; remediation ≤3 vòng (pad/loudnorm/fix_instruction) → needs_owner.
- Contact sheet: GET `/api/v1/todos/{item_id}/final-qc/contact-sheet` (tile 6×5, fps=1/10, scale 480), chạy tay; deep=True chỉ chạy tay.
- Test: mock ok=False → event + board; Phase A không đổi status; Phase B không completed và không FAILED oan.

### P1-5 — Giao thức chấm bản ráp cuối (GÓI MỚI)
**File:** `service_blind_gate.py`/`service_muse_visit.py` (work/next reason mới `final_qc_review`), `main.py`, docs.
- 2 giám khảo đã calibrate (không self-judge), smart quorum lệch ≤8; >8/trái kết luận → phiếu 3; điểm = mean đã trừ bias.
- Sampling bắt buộc: contact sheet + mọi cửa sổ overlay + 30s đầu/cuối + 10 frame ngẫu nhiên; ghi 5 chiều + evidence từng chiều.
- Phase A report-only; Phase B: mean <92 → chặn completed + fix_instruction theo chiều yếu.
- Acceptance: mọi job có điểm final đo được, tái lập được, không phụ thuộc 1 judge.

### P1-4 — Ngân sách callout theo job
**File:** `service_overlays.py`/`service_qc.py`/`service_prompt_authoring.py`, board.
- `MAX_CARDS_PER_JOB(dur)=max(4, ceil(dur/20))`; prompt-review hiển thị đã dùng/ngân sách; draft warn khi vượt; final QC check `callout_budget` (warn A / block B).
- Test: 784s 41 card fail, 40 pass; pilot 17s 4 pass.

### P1-1 — Hook + packaging (phục vụ retention, KHÔNG tính vào điểm rubric)
- `docs/PACKAGING_CHECKLIST.md`: cold open 0–3s, câu hỏi trung tâm ≤15s, promise+open loop 15–30s, không branding trước 0:15; title ≤55 ký tự 2–3 phương án; thumbnail 1280×720 ≤3 từ đọc được ở 120px; chapters 6–9 (1.5–2.5 phút, 00:00, chương đầu ≤2:30); SRT rời + AI disclosure + description khớp title/thumb.
- Script generator prompt: 3 dòng bắt buộc shot 1–5. Tool `packaging_check.py` → P2 nếu thiếu giờ.

### P2 — Để sau
Gom JSON schema 1 lần trả lỗi; PySceneDetect đối chiếu scene cut; motion_prompt style check; packaging_check tool; character DNA/LoRA/Remotion/multi-engine/CLIP drift; hard cap 8s/shot (không làm — chỉ soft-warn + punch-in crop).

## 4. Thứ tự thực hiện & ước lượng (~12–14h)

| Bước | Nội dung | Ước lượng |
|---|---|---|
| 0 | Git hygiene: nhánh wip/pre-hardening-20261220 commit 36 file dirty tracked (không push) → main sạch → branch feat/system-hardening-20261220. Sửa fixture FakeProbe 720→1080, baseline pytest xanh | 45m |
| 1 | P0-1 overlays + strict callout + sàn font + tests | 1.5h |
| 2 | P0-8 anchor validator + seed must_show + cue checklist (warn) + tests | 1.5h |
| 3 | P0-5 docs sync (8 file, kể cả RETENTION_SPEC + MUSE_TASK gốc + rubric dòng 4) | 45m |
| 4 | P0-2 final_qc module + route + CLI + tests | 1h |
| 5 | P0-3 assembler probe/pad + verify fail-closed + loudness autofix + tests | 1.5h |
| 6 | P0-4 photoreal guard sentence-level + tests (cap 30m) | 30m |
| 7 | P0-7 style gate: payload + verdict + clamp + rubric/docs + anchors data | 1h |
| 8 | P0-6 rebuild 12 anchor + ANCHOR_MIN=10 + định kỳ 40/3 + bias correction + telemetry + CALIBRATION doc + tests | 1.5h |
| 9 | P1-3 hook trước COMPLETED + event/board + contact-sheet + Phase B status handling | 1h |
| 10 | P1-5 giao thức final 2 judge + work/next reason + docs | 45m |
| 11 | P1-4 budget + P1-1 packaging docs | 45m |
| 12 | pytest subset toàn bộ + smoke VPS: final-qc trên file ISS v9 phải báo av_duration_mismatch + true_peak_too_hot; check allow_shortfall payload; ghi kết luận | 45m |
| 13 | PR → CI xanh → owner bấm merge (chốt an toàn duy nhất) → Phase A job full-length kế tiếp | — |

## 5. Rollout 2 pha

**Phase A — Quan sát (1 job full-length kế tiếp):**
- Bật: strict callout (P0-1), style gate verdict+clamp (P0-7), calibration mới (P0-6), docs mới (P0-5), final_qc endpoint + event (P0-2/P1-3 report-only), chấm final 2 judge (P1-5 report-only), anchor/cue/budget **warn + telemetry**.
- Theo dõi: 422 theo mã, card/job, must_show coverage, av_delta, loudness, final_qc_ok, rubric 5 chiều, spread judge, bias.

**Phase B — Cưỡng chế** khi Phase A đạt: 0 lỗi lặp lại của ISS v9 (cắt chữ/rỗng/overlap/av/loudness), tỷ lệ 422 mới giảm ≥80% so với job đầu bật luật, final rubric ≥92:
- Bật: P0-3 raise, P1-3 chặn completed theo D5 (kể cả rubric <92), P0-8/P1-4 block, remediation ≤3 vòng → needs_owner.

**Rollback:** mỗi gói 1 commit revert độc lập; hằng số `STRICT_CALLOUT_RULES`, `STRICT_ANCHOR_RULES`, `PHOTOREAL_GUARD`, `STYLE_GATE_V2`, `FINAL_QC_BLOCK`, `CALIBRATION_V2`, `LOUDNESS_AUTOFIX` — tắt không cần sửa logic.

## 6. Rủi ro & xử lý

| Rủi ro | Mức | Xử lý |
|---|---|---|
| 36 file dirty trùng file đích | Cao | Bước 0 tách nhánh wip trước, tuyệt đối không commit lẫn |
| Phase B chặn không remediation → job kẹt | Cao | D5/D6: auto-pad + loudnorm + fix_instruction ≤3 vòng → needs_owner |
| Font shrink làm chữ nhỏ | Trung bình | D2 sàn 0.85 + value ≤16 (không phải co) |
| Regex bắt oan 66 prompt stick_hero | Trung bình | Scope theo câu + test đúng câu mâu thuẫn; cap 30m |
| Anchor mới vẫn lệch nếu thiếu ảnh fail | Trung bình | D10 bắt buộc 4 anchor fail/hf |
| Judge trừ readability theo brief 8–10 cũ | Trung bình | D3/D7 sửa RETENTION_SPEC + MUSE_TASK gốc + instruction judge |
| Clamp continuity ≤12 gây regen vòng lặp tốn credit | Trung bình | fix_instruction nêu rõ style sửa gì; ≤3 vòng escalate; theo dõi credit Phase A |
| Estimate thấp hơn thực tế | Thấp | ~14–18 file, ~12–14h đã tính cả gói mới |

## 7. KPI / Định nghĩa hoàn thành (đo sau job Phase A/B đầu tiên)

| Chỉ số | Mục tiêu |
|---|---|
| **Điểm final rubric (north-star)** | **≥92 ngay lần chấm đầu; kỳ vọng 93–95** |
| fidelity / specificity / continuity / readability / craft | ≥28 / ≥18 / ≥18 / ≥14 / ≥14 |
| Card cắt chữ / tràn hộp / value rỗng | 0 / 0 / 0 |
| Card/shot tối đa; tổng card 13 phút; cặp chồng | ≤2 (mặc định 1); ≤40; 0 |
| Font value sau fit | ≥3.5% chiều cao khung |
| Prompt mới ≥2 neo; task mới must_show khác rỗng | 100%; ≥95% |
| Cue đo lường trong thoại có hình hóa | 100% (Phase B) |
| av_delta_sec; loudness; true peak | ≤0.25s; −14±0.5 LUFS (auto-fix trước chặn); ≤−1 dBFS (warn) |
| Black ≥0.5s / freeze ≥1.5s / silence >2s | 0 / 0 / 0 |
| Shot photoreal-leaning lọt green; style_verdict có trong phiếu | 0; 100% |
| Spread judge sau calibration; \|bias\| | ≤8 (quorum xử lý phần còn lại); ≤3 |
| Tỷ lệ 422 mới job 2 vs job 1 bật luật | giảm ≥80% |
| Job kẹt không remediation | 0 (mọi chặn ≤3 vòng rồi needs_owner) |

## 8. Ghi chú môi trường

- Baseline: 19 test overlays/callout/prompt pass; 5 fail `test_qc_and_batches.py` là **fixture drift** (FakeProbe 720p vs render_spec 1080p) — sửa bước 0, không phải lỗi OCR.
- DB local không có ISS v9; dữ liệu chấm nằm prod (`/opt/video-system/data/video_system.sqlite3`, VPS) — smoke test cuối chạy VPS.
- Working tree: 36 file tracked dirty (3141 insertions/771 deletions) + untracked artifacts; bước 0 chỉ commit tracked sang nhánh wip, untracked giữ nguyên.
- PIL 13.0.0 sẵn có (pixel-ink test khả thi); không thêm dependency.
- Tài liệu liên quan: review `plans/2026-12-20-plan-review.md` (bằng chứng đầy đủ), research `_muse_run/research/JOINT_REPORT_2026-12-20.md`, QC `_muse_run/final_qc/ISS_v9_final_QC_2026-12-19.md`.
## 9. Kết quả thực thi (2026-12-20 23:45 – 2026-12-21 00:20)

Đã làm đủ 12 gói P0/P1 + docs; 2 pha rollout giữ nguyên (Phase A mặc định, Phase B bật bằng env/const).

| Gói | Trạng thái | Commit / file chính |
|---|---|---|
| P0-1 callout strict + fit_text + margin | Xong, test 16 pass | `service_overlays.py`, `tests/test_callout_hardening.py` |
| P0-4 photoreal guard theo câu | Xong | `service_prompt_authoring.py` |
| P0-8 neo + cue + seed must_show | Xong (Phase A warn; env `VIDEO_ANCHOR_RULES=block` cho Phase B) | `service_prompt_authoring.py`, `service_blind_gate.py` |
| P0-7 style gate | Xong: payload `style_profile` + bắt buộc `style_verdict` + clamp continuity ≤12 | `service_blind_gate.py` |
| P0-2 final_qc module + route + CLI | Xong; smoke trên file ISS v9 thật: `av_duration_mismatch 1.105s` (783.125 vs 784.23), `true_peak_too_hot -0.8`, loudness -14.0 | `service_final_qc.py`, `main.py` |
| P0-3 assembler pad/verify/loudness | Xong: pad joined video khi thiếu >0.05s; `_verify_final_export` fail-closed; loudnorm 2-pass auto-fix 1 lần; Phase A warn / Phase B block (`VIDEO_FINAL_QC_BLOCK=1`) | `service_assembler.py` |
| P0-5 docs sync | Xong 8 file (MUSE_PLAYBOOK_V2, MUSE_TASK_V9, MUSE_TASK.md gốc, RETENTION_SPEC_V1, MUSE_GUIDE_V3, RUBRIC_100, prompt authoring docstring/errors, CALIBRATION doc) | docs/* |
| P0-6 calibration | Xong code (`ANCHOR_MIN=10`, định kỳ 40 phiếu/3 anchor, scoreboard `last_calibrated_at`/`needs_calibration`) + **rebuild 12 anchor trên prod** (8 pass 92–96, 2 photoreal 86–88, 2 hard_fail 0); clear `gate_anchor_scores` để judge chấm lại; backup `_backup/video_system_pre_anchors_20261220.sqlite3` | `service_blind_gate.py`, `tools/seed_calibration_20261220.py`, `docs/CALIBRATION_2026-12-20.md` |
| P1-3 final QC vào vòng đời job | Xong: event `todo.final_qc` + `todo.export_qc_warning` trước COMPLETED; contact-sheet route; Phase B giữ `assembling` (FinalQCBlockedError), không rơi FAILED | `service_assembler.py`, `main.py` |
| P1-5 final 2-judge | Xong: `final_qc_reviews` + smart quorum (lệch ≤8 chốt; >8/trái → phiếu 3) + bias + floors; `work/next` reason `final_qc_review` (xếp SAU CÙNG: sau shot/thumbnail/factory) | `service_final_qc_review.py`, `main.py` |
| P1-4 ngân sách callout | Xong: `max(4, ceil(dur/20))`; context hiển thị used/budget; draft warn; final QC check (Phase B block) | `service_overlays.py`, `service_prompt_authoring.py`, `service_assembler.py` |
| P1-1 packaging | Xong checklist `docs/PACKAGING_CHECKLIST.md` (tool `packaging_check.py` để P2 theo D14) | docs |

**D16 — kiểm payload `todo.assembled` ISS v9:** `allow_shortfall=False`, `shortfall_sec=0.0`,
`final_duration_sec=784.23` (= container duration, che video stream 783.125). Kết luận: cổng
shortfall KHÔNG bị vô hiệu; lỗi 1.105s nằm ở gap giữa các layer + container duration che
stream duration → đã bịt bằng `_pad_joined_video` + `_verify_final_export` (đọc duration từng
stream, fail-closed khi thiếu ffprobe).

**Lưu ý Phase A→B:** bật Phase B chỉ cần set env + restart: `VIDEO_FINAL_QC_BLOCK=1`,
`VIDEO_ANCHOR_RULES=block` (không cần deploy code mới).

## 10. Vòng review chéo 2 subagent + tự review (2026-12-21)

Hai reviewer độc lập (Hy4 Flash) đọc plan + diff, chạy test; phát hiện 12 lỗi thực, đã sửa hết kèm test hồi quy:

| Reviewer | Phát hiện | Sửa |
|---|---|---|
| A | Regex cue `%`/`×` chết vì `\b` cuối | `_NUM_ANCHOR_RE` / `_COMPARATIVE_CUE_RE` tách nhánh; test `50%`, `2×` + token compare |
| A | `extract_concrete_anchors` yếu/nhiễu (`16:9`, `1920x1080`, `fps`) | Ưu tiên số+tên riêng+hành động+vật thể; lọc noise; test |
| A | `photoreal-leaning` vẫn pass 92 | Chặn trần tổng `PASS_THRESHOLD-1 = 91` (không hard_fail); test |
| A | `continuity_clause` mâu thuẫn `style_gate_clause` | Clause ưu tiên `style_profile`, photoreal clamp không hard_fail |
| A | `callout_budget` không có trong payload `work/next` | Copy vào payload prompt-review |
| A | Docs còn "5 mẫu", thiếu mã lỗi strict | Cập nhật RUBRIC_100, MUSE_GUIDE_V3, MUSE_TASK.md, prompt paste |
| B | `needs_calibration` refresh chỉ hỏi lại 1 anchor | Bảng `gate_anchor_meta.refresh_started_at`; đủ 3 anchor mới tắt cờ; test |
| B | Final QC fail-open: `probe_streams` fallback container duration | Bỏ fallback; thiếu stream duration → `av_duration_unavailable` block; test |
| B | `detect_segments` lỗi ffmpeg bị nuốt | Trả `error`, block `segment_detection_unavailable`; test |
| B | Phase B chặn SAU khi insert asset | Chuyển block TRƯỚC insert; giữ `assembling` + hold; 3 vòng → `needs_owner` |
| B | Judge final QC chưa calibration/self-review/phiếu 4 | Bắt buộc `_bias != None`, chặn tự chấm (actor `todo.final_qc`/`todo.assembled`), tối đa 3 phiếu |
| Tự review | `next_final_review_task` giao lại judge đã chấm (lệch UNIQUE) | Skip judge đã có phiếu cho item (all-time) |
| Tự review | Ráp lại reset bộ đếm vòng fail rubric → lặp vô hạn | Đếm `todo.final_qc_review_failed` all-time; `needs_owner` cũ chỉ chặn nếu sau `todo.final_qc` mới nhất |
| Tự review | Script gate còn validate callout lenient | `service_script_factory` dùng `strict=STRICT_CALLOUT_RULES`; test 3 mã lỗi |
| Tự review | Docs thiếu trần 91 | Bổ sung RUBRIC_100 + MUSE_GUIDE_V3 |

**Kiểm chứng:** `ruff check backend tests tools` pass; suite tracked `1289 passed, 90 skipped` (24 fail còn lại thuộc 4 file test **untracked** của nhánh WIP khác — thiếu `active_capability_cooldown`, `detect_weak_motion_phrases`, hero-assets route — không nằm trong repo/CI).

**Tồn đọng nhỏ (không chặn deploy):** `build_callout_spec` cố ý giữ cửa sổ 20–85% cho job cũ (strict đã ép ở script gate + prompt draft); P1-1 hook 3 dòng mới ở docs, chưa có lint tự động trong script factory; chưa có integration test assembler Phase B đầy đủ với ffmpeg (đã có unit test + smoke file ISS v9 thật); `next_anchors` ưu tiên fail/hard_fail ở chu kỳ refresh, lần chấm đầu vẫn theo thứ tự `n`.

## 11. Rà soát job 21/12 + tự chuyển quota khi hết hạn mức

**Rà soát `itm_58229e3a2151` (tool `video-system/tools/audit_regen_job.py`, backup DB `_backup/video_system_pre_audit_20261221_0215.sqlite3`):**
- 4 keyframe `pending_review` không có task cổng mù cho bytes hiện tại (shot 3, 7, 8, 9) → `rejected`, gen lại.
- 8 clip đỏ thiếu `shot_reviews` fail brief đúng `video_hash` → tạo brief từ task cổng mù (mở khoá `addresses_review_id`).
- 5 clip đã pass nhưng có phiếu hard_fail STATIC/KEN BURNS (shot 2, 4, 5, 6, 11) → hạ failed + đỏ, gen lại.
- 1 keyframe đã pass nhưng có phiếu hard_fail MUST_NOT_SHOW (shot 27) → failed + rejected, vẽ lại.
- Kết quả: keyframe 20 approved / 16 rejected; clip 1 passed / 13 failed; 13 shot đỏ có brief; 0 shot kẹt pending_review.

**Fix gốc:** `service_blind_gate._reject_clip` tự ghi `shot_reviews` fail brief (idempotent) khi clip fail — trước đây chỉ set `board_status='red'` nên upload lại luôn 422 `brief_required`/`stale_brief` (muse-50 kẹt). Test `tests/test_red_regen_brief.py`.

**Quota failover (`clip_gen` cooldown):** khi muse hết budget video / kẹt vùng / claim→nhả liên tục không upload → server đặt cooldown `muse_capability_cooldowns` (budget 6h, region 24h, release_streak 6h); `work/next` không giao clip cho muse đó nữa (vẫn giao keyframe/prompt/script/review) → clip tự chuyển sang muse khác còn quota; trả `clip_gen_cooldown` + `retry_after_sec: 300`; upload clip mới tự gỡ; manager gỡ tay `DELETE /api/v1/muse/{muse}/cooldowns?capability=clip_gen`. Nguồn kích hoạt: comment, `DELETE gen-claim?reason=...`, heartbeat region_blocked. Test `tests/test_clip_gen_cooldown.py` (4 pass).
