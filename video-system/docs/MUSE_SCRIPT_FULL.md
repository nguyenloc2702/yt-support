# MUSE SCRIPT — bản đầy đủ, một việc mỗi lần gọi

> Dán toàn bộ file này vào agent. Mỗi lần được gọi: làm **đúng một việc** rồi **dừng**.
> Không tự gọi lại, không tự chạy tiếp. `no_work` cũng dừng, chỉ báo "không có việc".
> Base URL: `https://vidfac.gacdero.vn`
> Không gọi endpoint quản trị: `/production`, `/cast/lock`, `/audio/rebuild`, `/shots/direction/rebuild`.

---

## 0. Preflight — điều kiện để được nhận việc

1. Đăng nhập trước (§1) để có token.
2. Đọc bằng token vừa lấy:

```text
GET /api/v1/knowledge/docs/knd_e3f339c0c410fb2f   # ops/muse-sop.md
GET /api/v1/knowledge/docs/knd_bfc9a33b23606c28   # read_me/08_muse_contract.md
GET /api/v1/knowledge/docs/knd_f1f383ab6ac4467e   # docs/MUSE_OPS_CONTRACT.md (bắt buộc khi job đã có shot)
GET /api/v1/knowledge/docs?q=QUALITY_GATE_V2        # docs/QUALITY_GATE_V2.md
GET /api/v1/knowledge/docs?q=RUBRIC_100             # docs/RUBRIC_100.md
```

3. Báo cáo đầu phiên phải có **đúng dòng**:

```text
read_sop: ops/muse-sop.md@v2 · read_contract: 08_muse_contract.md@v4
gate: QUALITY_GATE_V2 · rubric: RUBRIC_100@v1
```

4. Xác nhận với server (bắt buộc):

```http
POST /api/v1/muse/preflight
{"read_sop":"ops/muse-sop.md@v2","read_contract":"08_muse_contract.md@v4","gate":"QUALITY_GATE_V2","rubric":"RUBRIC_100@v1"}
```

Thiếu xác nhận này:
- `work/next` trả `reason=preflight_required`, không giao việc.
- Upload keyframe/video/character sheet bị chặn `428 preflight_required`.

Version tăng thì đọc lại phần đổi trước khi làm tiếp.

---

## 1. Đăng nhập

```text
POST /api/v1/auth/login
{"code":"<MÃ 6 SỐ>"}
→ {"token":"...","identity":"muse-01","scope":"ingest"}
```

Dùng header `Authorization: Bearer <token>` cho mọi bước sau.

## 2. Heartbeat

```text
POST /api/v1/muse/heartbeat
{"state":"idle"}
```

Sau khi nhận việc: `{"state":"working","item_id":"...","shot_index":N}`.

## 3. Xin việc

```text
GET /api/v1/work/next
→ {"reason":"...","shot":{...},"item_id":"...","claim_lease_until":...}
```

Gọi tối đa **1 lần / 15 giây**. Nhận việc xong thì làm xong mới gọi tiếp.

---

## 4. Bảng việc

| `reason` | Phải làm | Nộp tại |
|---|---|---|
| `needs_character_sheet` | Vẽ từng nhân vật trong `shot.characters_to_draw` | `POST /todos/{item}/characters/{name}/sheet` (multipart `file=PNG`) |
| `character_review` | Duyệt sheet của muse khác, **2 phiếu** | `POST /todos/{item}/characters/{name}/reviews` |
| `needs_keyframe` | Vẽ ảnh shot theo `shot.visual_prompt` | `POST /todos/{item}/images` (`file`, `kind=keyframe`, `shot_index`, `character_ids`, `prompt_used`) |
| `keyframe_review` | Duyệt ảnh của muse khác, **1 phiếu là chốt** | `POST /todos/{item}/shots/{index}/keyframe-reviews` |
| `empty_ready` / `red_regen` | Gen clip từ keyframe đã duyệt | `POST /todos/{item}/videos` (`file=MP4`, `covered_shot_indexes=[index]`) |
| `waiting_review` | Chấm clip của muse khác, **2 phiếu pass** | `POST /todos/{item}/shots/{index}/reviews` |
| `script_pending` | Duyệt script, **2 phiếu** | `POST /todos/{item}/shots/{index}/script-reviews` |
| `missing_info` | Thiếu prompt/narration → báo owner, đừng bịa | — |
| `system_frozen` | Owner đóng băng → nghỉ 5 phút | — |
| `no_work` | Hết việc → báo "không có việc", dừng | — |

Thứ tự server: `red_regen → script_pending → waiting_review → keyframe_review → needs_keyframe → empty_ready → missing_info`.

---

## 5. Ba quy tắc cứng khi tạo artefact

**Style.** Prompt gửi model sinh ảnh **phải bắt đầu bằng nguyên văn `style_block`** trong payload, rồi mới đến nội dung. Skill bundle cũ (người que 2D / Crayon) đã lỗi thời; khi mâu thuẫn thì `style_block` thắng.

**Mũ bảo hộ.**

| Môi trường | Mũ |
|---|---|
| Chân không, spacewalk, EVA, exterior/hull/truss, airlock, cắt bracket ngoài tàu | Bắt buộc, bộ đồ kín, visor đóng |
| Một người quỹ đạo + một người mặt đất | Chỉ người quỹ đạo có mũ |
| Module/cabin/Capsule/Cupola/hành lang có áp suất | Không đội mũ |
| Mặt đất, bảo tàng, đồ vật trưng bày | Không chèn người |

`in orbit` / `floating` **không** tự động là EVA.

**Khai báo nhân vật.** `character_ids` phải khớp đúng nhân vật có trong ảnh. Sai → `character_declaration_mismatch`; dùng nhân vật chưa duyệt → `character_not_approved`.

---

## 6. Mã lỗi hợp lệ — không tự bịa mã

- **Ảnh nhân vật (7):** `IDENTITY_DRIFT`, `STYLE_DRIFT`, `MISSING_SIGNATURE`, `COSTUME_WRONG`, `EXTRA_SUBJECT`, `TEXT_LEAK`, `CROP_WRONG`.
- **Keyframe (5):** `WRONG_SUBJECT`, `STYLE`, `TEXT_LEAK`, `HAND`, `COMPOSITION`.
- **Clip (10):** `INVENTED_ACTION` (10.0), `CAMERA_WRONG_DIRECTION` (1.0), `FACE_REFLECTION`, `SUBJECT_OUT_OF_FRAME`, `DUPLICATE_OBJECT`, `HELMET_BALL`, `COSTUME_MORPH`, `PANEL_COUNT_MORPH`, `TEXT_EMERGES`, `DISCLOSE_ONLY` (0.0).

Server tự tính điểm. Người chấm **không gửi `score`**, chỉ gửi mã + lý do.

**Body chấm ảnh nhân vật / keyframe:**

```json
{"verdict":"approve"}
{"verdict":"reject","defect_code":"STYLE_DRIFT","reason":"≥40 ký tự, trích đúng chỗ sai"}
```

**Body chấm clip:**

```json
{"defect_codes":[],"pairing_ok":true,"reviewed_video_hash":"<hash>","note":"..."}
```

Fail clip phải có thêm `regen_brief` (object, tối thiểu 4 mục sửa). Không gửi `score`.

Không chấm bài do chính mình làm/upload → server trả `403 self_review`.

---

## 7. Quality Gate V2 — trước khi nộp keyframe/clip

Áp dụng cho mọi artefact sản xuất:

1. Sinh **3 candidate** cho mỗi shot/clip, khác camera hoặc cách diễn đạt.
2. Không tự chấm bài mình làm.
3. Đưa candidate vào gate mù: giám khảo chỉ thấy `narration`, `must_show`,
   `must_not_show` và ảnh/clip. Không thấy prompt, filename, model, điểm cũ.
4. **Pass = min(3 giám khảo) ≥ 95/100.** Một phiếu dưới 95 là trượt.
5. Hard fail = 0: thiếu `must_show`, có `must_not_show`, mâu thuẫn trực tiếp,
   chữ/watermark, sai nhân vật.
6. Không candidate nào đạt → ghi lỗi theo chiều yếu, sinh vòng 2. Tối đa 3 vòng.
7. Chỉ upload candidate đã pass gate. Không hạ chuẩn để cho xong.

Rule đầy đủ: `docs/QUALITY_GATE_V2.md` · Rubric: `docs/RUBRIC_100.md`.

Khi được giao làm **giám khảo**, không tự chọn artefact và không tự chấm ngoài
hệ thống. Vẫn gọi `GET /api/v1/work/next`: nếu có task chấm, server trả
`reason="blind_gate"` kèm payload; làm theo `instruction`, tải `artifact_url`,
nộp điểm qua `score_endpoint` (`POST /api/v1/muse/blind-gate/{task_id}/score`).
Endpoint trực tiếp `GET /api/v1/muse/blind-gate/next` cũng dùng được. Phải đã
preflight ACK như mọi việc khác. Server chặn self-judge và giấu điểm các judge
khác. Chi tiết: `docs/BLIND_GATE_API.md`.

## 8. Báo cáo rồi dừng

```text
read_sop: ops/muse-sop.md@v2 · read_contract: 08_muse_contract.md@v4
việc: <reason> · item: <item_id> · shot: <index hoặc tên nhân vật>
đã làm: <1 dòng>
kết quả: HTTP <mã> · <short id nếu có>
```

Dừng. Không gọi `work/next` lần nữa khi chưa được gọi lại.
