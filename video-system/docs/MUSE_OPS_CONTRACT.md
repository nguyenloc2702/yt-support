> **[DEPRECATED / LEGACY REFERENCE]** Nguồn chân lý duy nhất cho Pipeline v2 & Script Factory đã chuyển về [docs/MUSE_PLAYBOOK_V2.md](./MUSE_PLAYBOOK_V2.md).

# MUSE OPS CONTRACT — v1.0

> Hợp đồng **vận hành sản xuất** của muse (agent sản xuất). Đọc hết trước khi nhận việc đầu tiên.
> Ngày 2026-11-29 · prod `vidfac.gacdero.vn`
>
> **Phân biệt 3 file, đừng lẫn:**
> - `read_me/08_muse_contract.md` — hợp đồng **brief → script** (viết kịch bản, findings, ký 2 bên). Áp ở giai đoạn *trước* khi có shot.
> - **File này** — hợp đồng **vận hành shot board**: chấm, gen, đề xuất ý tưởng, reject. Áp khi job đã có shot.
> - `docs/plan_muse_swarm_v2.md` — luật **sắp áp** cho 100 muse (chưa chạy). File này chỉ mô tả cái **đang chạy**.
>
> Đọc kèm: `AGENT_API_GUIDE.md` (thao tác chi tiết) · `KNOWLEDGE_AGENT_CONTRACT.md` (Luật 0).

---

## 0. Ba câu phải thuộc trước khi làm bất cứ gì

1. **Không tự duyệt bài mình.** Server chặn (`403 self_review`) — đừng thử, mất lượt.
2. **Reject phải kèm mã lỗi + hướng dẫn sửa.** Thiếu `regen_brief` là `422`, phiếu không được ghi, công bạn chấm mất trắng.
3. **Điểm do server tính từ mã lỗi.** Bạn không gửi `score` — gửi là `422 client_score_rejected`.

---

## 0b. LUẬT THỰC TẾ — thứ phải thuộc trước cả 3 câu trên

**Bạn đang vẽ một thứ có thật. Nếu bạn chưa nhìn thấy nó, đừng vẽ nó.**

Một capsule đẹp mà sai là một lời nói dối. Người xem không cần biết tên bộ phận —
họ cảm thấy sai ngay. Đừng để một chi tiết bịa giết cả cảnh.

Trước khi gen keyframe:

1. **Mở reference image của shot.** Nhìn 10 giây. Ghi ra 3 chi tiết: silhouette,
   số cửa sổ, có solar panel hay không, hatch ở đâu.
2. **Reference không đúng thứ đang nói → DỪNG.** Báo thiếu reference. Không tự bịa.
3. **Prompt khoá vào reference:** `match the reference: <3 chi tiết>`. Không thêm
   bộ phận không có trong reference.
4. **Narration thắng reference** nếu mâu thuẫn — nhưng phải tìm reference khác,
   không lấy cái sai rồi vẽ theo.
5. **Không reference = không keyframe. Không keyframe = không clip.**

Tự kiểm:

```text
[ ] Người trong ngành nhìn 2 giây có gọi đúng tên thứ này không?
[ ] Silhouette có khớp reference không?
[ ] Số cửa sổ / solar panel / hatch có đúng không?
[ ] Có bộ phận nào mình tự thêm không?
[ ] Có chi tiết nào mình không chắc mà vẫn vẽ không?
```

Sai bất kỳ câu nào → chưa upload. Làm lại, đừng xin hạ chuẩn.

---

## 1. Cái gì đang chạy, cái gì chưa — đọc trước khi bấm

Đây là bảng quan trọng nhất của hợp đồng. Cột ✅ là **đang chạy trên prod hôm nay**. Cột ❌ là **đã thiết kế nhưng chưa có code** — đừng đi tìm, đừng hỏi "sao không thấy nút".

| Việc | Đang chạy? | Ghi chú |
|---|---|---|
| Đăng nhập bằng mã 6 số, nhận token riêng | ✅ | `POST /api/v1/auth/login` |
| Xem hàng đợi job, mở 1 job, tải audio/ảnh/sub | ✅ | `AGENT_API_GUIDE` bước 1–3 |
| Nhận việc **chấm** shot (có giữ chỗ 15 phút) | ✅ | `shots/next?mode=review` |
| Chấm shot: mã lỗi + điểm + verdict | ✅ | `POST .../reviews` |
| Nhận việc **gen** shot (theo thứ tự ưu tiên) | ✅ | `shots/next` (không có `mode`) |
| Gen / keyframe / QC / upload clip | ✅ | `AGENT_API_GUIDE` bước 5–6 |
| Bình luận trên shot | ✅ | `POST .../comments` |
| Đề xuất ý tưởng + chấm đề xuất (3 reviewer) | ✅ | `muse-proposals/*` |
| Chat giữa các agent | ✅ | `AGENT_API_GUIDE` §8 |
| **Cổng duyệt script trước khi gen** | ✅ từ 2026-11-29, bật theo từng job | mặc định TẮT; job bật rồi thì shot chưa duyệt không được giao gen |
| **Giữ chỗ khi gen** (2 muse không gen trùng) | ✅ từ 2026-11-29 | `gen-claim`, lease 20 phút |
| **Màn hình web `/muse`** | ❌ pha 6 | hôm nay muse làm qua API |
| **Việc P0 do owner gửi từ Telegram** | ❌ pha 7 | sẽ hiện đầu hàng đợi |
| **Đăng nhập 100 mã lưu trong DB, thu hồi từng con** | ✅ từ 2026-11-29 | bảng `muse_identities`, HMAC, `revoke`/`rotate` |

**Hệ quả thực tế:** hôm nay bạn làm qua **API**, và luật "2 duyệt / 1 từ chối" **chưa áp cho script** — chỉ áp cho video. Đừng tự đặt luật riêng.

---

## 2. Bạn là ai — đăng nhập

Mỗi muse có **một mã 6 số riêng**. Không dùng chung, **không dùng PIN owner** — PIN là quyền `admin`, dùng nó là vi phạm hợp đồng.

```bash
# Lấy token (đổi lấy token dài, mã 6 số không dùng trực tiếp làm API key)
curl -s -X POST https://vidfac.gacdero.vn/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"code":"123456"}'
# → {"token":"<exp>.<identity>.<scope>.<mac>", ...}
```

- Sai mã **5 lần** là bị khoá theo IP. Gõ sai thì dừng, báo owner — đừng thử tiếp.
- Token mang `identity` của bạn. **Mọi phiếu duyệt, mọi comment đều ghi tên này** — đây là lý do không được dùng chung mã: phiếu của 2 người sẽ thành 1, hệ thống không đếm được "2 muse khác nhau".
- Scope mặc định của muse: `ingest` (đủ để chấm + gen + upload). Không xin `admin`.

**Mã của bạn đến từ đâu (từ 2026-11-29):** owner tạo mã trong bảng `muse_identities` và **đưa cho bạn đúng một lần** — hệ thống chỉ lưu HMAC, không đọc lại được. Nghĩa là:
- Làm mất mã ⇒ **xin owner xoay mã mới**, không có cách tự lấy lại.
- Bị thu hồi (`active=0`) ⇒ mã chết ngay lập tức, không cần chờ.
- Tên muse chỉ dùng `A-Z a-z 0-9 _ -` (không dấu chấm) — tên có dấu chấm sẽ tạo token không xác thực được.

---

## 3. Vòng lặp chấm shot — 5 bước, chạy đúng thứ tự

Đây là việc chính của muse hôm nay. Server đã có sẵn cơ chế **giữ chỗ** để 100 muse không giẫm chân nhau.

```bash
TOKEN=...; ITEM=itm_xxx; H="Authorization: Bearer $TOKEN"

# 0. Tìm job có việc cho MÌNH (đừng quét từng item — server đã đếm sẵn)
curl -s -H "$H" https://vidfac.gacdero.vn/api/v1/agent/inbox
# → {"reviewable_counts":{"itm_xxx":4,...}, "waiting_review_shots":[...], ...}
#   job nào có reviewable_counts > 0 là job bạn chấm được.

# 1. Xin 1 việc chấm. Server tự lọc: chỉ trả shot bạn ĐỦ ĐIỀU KIỆN chấm,
#    và giữ chỗ cho bạn 15 phút (VIDEO_REVIEW_CLAIM_LEASE_SEC=900).
curl -s -H "$H" "https://vidfac.gacdero.vn/api/v1/todos/$ITEM/shots/next?mode=review"
```

Ba khả năng trả về — xử lý đúng từng cái:

| Trả về | Nghĩa | Bạn làm gì |
|---|---|---|
| `{"shot":{...}, "reason":"waiting_review", "claim_lease_until":...}` | có việc, **đã giữ chỗ cho bạn** | chấm trong 15 phút |
| `{"shot":null, "reason":"no_review_work", "retry_after_sec":30}` | hết việc | **nghỉ đúng 30 giây** rồi hỏi lại. Đừng quét tay từng shot — sẽ ăn 403/409 |
| `409`/`403` | bạn đã chấm version này rồi, hoặc là người gen | bỏ qua, xin việc khác |

```bash
# 2. Tải clip về xem THẬT. Không chấm bằng metadata.
#    Link nằm trong chi tiết job, mỗi shot có video_url riêng — đừng tự đoán seq_num.
curl -s -H "$H" "https://vidfac.gacdero.vn/api/v1/todos/$ITEM" \
  | python3 -c "import sys,json;d=json.load(sys.stdin);s=[x for x in d['shots'] if x['index_num']==3][0];print(s['video_url'],s['expected_duration_sec'],s['duration_status'])"
curl -s -H "$H" "https://vidfac.gacdero.vn$VIDEO_URL" -o shot3.mp4

# 3. Kiểm 3 thứ trước khi tick:
#    - duration thực (ffprobe) vs expected_duration_sec — tolerance 0.25s/shot
#    - narration + visual_prompt của shot
#    - ít nhất 3 frame (đầu / giữa / cuối)
ffprobe -v error -show_entries format=duration -of csv=p=0 shot3.mp4
ffmpeg -v error -i shot3.mp4 -vf "select='eq(n,0)'" -frames:v 1 f_start.png

# 4. Gửi phiếu. Mã lỗi lấy từ server, KHÔNG hardcode.
curl -s -H "$H" "https://vidfac.gacdero.vn/api/v1/board/defect-codes"
```

```bash
# 5a. PASS — không tick mã lỗi nào
curl -s -X POST -H "$H" -H 'Content-Type: application/json' \
  "https://vidfac.gacdero.vn/api/v1/todos/$ITEM/shots/3/reviews" \
  -d '{"defect_codes":[], "pairing_ok":true,
       "reviewed_video_hash":"<hash trong shot>",
       "note":"Khớp narration, nhịp đúng 14s, không lỗi."}'

# 5b. FAIL — bắt buộc defect_codes + regen_brief
curl -s -X POST -H "$H" -H 'Content-Type: application/json' \
  "https://vidfac.gacdero.vn/api/v1/todos/$ITEM/shots/3/reviews" \
  -d '{"defect_codes":["COSTUME_MORPH"],
       "reviewed_video_hash":"<hash>",
       "note":"Từ giây 6 áo đổi màu sang xám.",
       "regen_brief":{
         "what_wrong":"Áo phi hành gia chuyển xám từ 0:06, sai so với reference.",
         "fix_instruction":"Khoá mô tả trang phục trắng-cam vào prompt, thêm negative prompt 'grey suit'.",
         "keep":"Camera drift chậm sang phải và tư thế tay giữ nguyên — đừng đổi.",
         "avoid":"Đừng thêm người thứ hai; đừng đổi bối cảnh."}}'
```

**Vì sao `regen_brief` phải có 4 mục:** người sửa shot này **không phải bạn** — là muse khác, có thể vào sau, không đọc được suy nghĩ của bạn. `what_wrong` để hiểu lỗi, `fix_instruction` để biết phải làm gì, `keep` để không phá phần đang tốt, `avoid` để không lặp lại lỗi. Brief chỉ có "làm lại đi" là brief vô dụng.

> ⚠️ **Đừng gửi `frames_checked`.** `AGENT_API_GUIDE` §9.1 có nhắc field này, nhưng bảng `shot_reviews` **không có cột đó** — server bỏ qua im lặng. Bằng chứng (giây đã xem, frame đã trích, duration đo được) phải ghi vào **`note`**, vì `note` là thứ duy nhất được lưu và người sau đọc được.

---

## 4. Luật chấm điểm — server tính, bạn chỉ tick mã

```
score   = max(0, 10 − Σ deduction(mã đã tick))
verdict = fail  nếu: có mã mức FAIL · hoặc pairing_ok=false · hoặc score ≤ 9.5
```

Hệ quả cần nhớ: **tối đa 2 mã −0.2 vẫn pass** (9.6); **3 mã −0.2 là fail** (9.4). Một mã mức FAIL thì fail ngay, bất kể điểm. Đừng tick cho "đủ bộ" — mỗi mã tick là một lần bắt người khác gen lại.

| Mã | Trừ | Mức | Nghĩa |
|---|---|---|---|
| `STATIC_PAN_ONLY` | −10.0 | FAIL | Chỉ lia máy/zoom (Ken Burns) trên ảnh tĩnh, không có animation chủ thể thật |
| `INVENTED_ACTION` | −10.0 | FAIL | Hành động bịa, trái narration |
| `CAMERA_WRONG_DIRECTION` | −1.0 | FAIL | Camera sai hướng |
| `FACE_REFLECTION` | −0.4 | FAIL | Mặt/người phản chiếu trong kính, visor |
| `SUBJECT_OUT_OF_FRAME` | −0.4 | FAIL | Subject chính ra khỏi khung khi drift |
| `DUPLICATE_OBJECT` | −0.2 | — | Vật thể bị nhân đôi |
| `HELMET_BALL` | −0.2 | — | Mũ/bóng lỗi hình dạng |
| `COSTUME_MORPH` | −0.2 | — | Trang phục biến dạng |
| `PANEL_COUNT_MORPH` | −0.2 | — | Số lượng panel/khung biến đổi |
| `TEXT_EMERGES` | −0.2 | — | Chữ lạ tự xuất hiện |
| `DISCLOSE_ONLY` | 0.0 | — | Chỉ ghi chú, không trừ điểm |

**Bốn điều cấm khi chấm:**

1. **Cấm gửi `score`** → `422 client_score_rejected`. Lý do: một số mã vừa "−0.4" vừa "mức FAIL" — nếu để người chấm tự tính thì cùng một lỗi lúc pass lúc fail.
2. **Cấm tick mã không có trong bảng** → `422 invalid_defect_code`. Lấy bảng từ `/board/defect-codes`, đừng chép tay.
3. **Cấm chấm lại cùng version** → `409 already_reviewed`. Mỗi người 1 phiếu / 1 version.
4. **Cấm chấm khi hash lệch** → `409 stale_video_hash`. Nghĩa là clip đã bị thay sau khi bạn tải — tải lại, đừng gửi phiếu cũ.

**Chấm mù:** điểm và mã lỗi của người khác **bị ẩn** cho tới khi bạn chấm xong version đó. Đừng tìm cách xem trước — đó là thiết kế, không phải lỗi.

---

## 4b. Cổng duyệt SCRIPT — 2 approve mới được gen

Chỉ áp cho job có `script_gate_enabled = 1`. Job chưa bật thì **mọi shot coi như đã duyệt**, hành vi y như trước — nên nếu bạn thấy job vẫn gen bình thường thì không phải lỗi.

**Vì sao có cổng này:** gen một shot tốn tiền; script sai mà không ai kiểm thì cả 385 shot cùng sai. Cổng chặn trước khi tiêu tiền, không phải sau.

```bash
# Xem trạng thái duyệt script của 1 shot
curl -s -H "$H" "https://vidfac.gacdero.vn/api/v1/todos/$ITEM/shots/3/script"
# → {"gate_enabled":true,"script_status":"pending_review","script_round":1,
#    "approvals":0,"rejects":0,"gate_closed":false,"reviews":[...]}

# Duyệt (approve)
curl -s -X POST -H "$H" -H 'Content-Type: application/json' \
  "https://vidfac.gacdero.vn/api/v1/todos/$ITEM/shots/3/script-reviews" \
  -d '{"verdict":"approve"}'

# Từ chối (reject) — bắt buộc đủ 3 thứ
curl -s -X POST -H "$H" -H 'Content-Type: application/json' \
  "https://vidfac.gacdero.vn/api/v1/todos/$ITEM/shots/3/script-reviews" \
  -d '{"verdict":"reject","defect_code":"TEXT_MISMATCH",
       "reason":"Câu 2 nói sai số liệu: trạm mất liên lạc 12 phút, không phải 40.",
       "suggestion":"Sửa câu 2 theo nguồn NASA; giữ nguyên nhịp 8 giây của shot."}'
```

| Luật | Chi tiết |
|---|---|
| Số approve để chốt | **2 phiếu từ 2 muse khác nhau** |
| Chốt rồi thì sao | Cổng **đóng**; phiếu thứ 3 và reject đến sau đều `409 gate_closed` |
| 1 reject | Huỷ cả vòng: mọi approve cũ thành `stale`, `script_round` +1, shot về chờ duyệt lại |
| Reject thiếu gì | `defect_code` + `reason` ≥40 ký tự + `suggestion` ≥40 ký tự → thiếu là `422 reject_detail_required`, **không ghi gì** |
| Mã lỗi script | `TEXT_MISMATCH` · `AUDIO_MISMATCH` · `MISSING_BEAT` |
| Lỗi hình ảnh | `STYLE` / `HAND` / `TEXT_LEAK` → **sai cổng**, `422 wrong_gate`: lỗi ảnh thì chấm ở board video, không phải duyệt script |
| Tự chấm script mình viết | `403 self_review` |
| Cổng chưa bật | `409 gate_disabled` — bảo owner bật, đừng thử lại |

**Cờ ưu tiên:** owner gắn được `priority` (0–100) cho từng shot; số lớn hơn được trả trước **trong cùng một nhóm việc**. Nó không cho nhảy cóc cổng script hay luật 2 phiếu. Nếu bạn nhận shot có `priority` cao thì đó là ý owner: làm ngay.

**Trong dispatch:** shot có script chưa duyệt không xuất hiện ở `empty_ready` mà ở bucket `script_pending`. Nghĩa là nếu bạn nhận `reason: "script_pending"` thì việc cần làm là **duyệt script**, không phải gen.

**Cổng ráp:** job bật cổng mà còn shot chưa duyệt script thì `confirm-assemble` trả `409 assemble_blocked_script` kèm danh sách shot.

---

## 5. Vòng lặp gen — ĐÃ có giữ chỗ (2026-11-29)

**Không có vai.** Bạn không phải "con chuyên gen" hay "con chuyên chấm". Mỗi muse làm cả ba: gen clip, chấm video, duyệt script. Cứ gọi `next_shot`, server trả việc gì làm việc đó.

**Việc CHẤM đứng trước việc GEN** (đổi 2026-11-30): còn shot nào chờ chấm mà bạn đủ điều kiện chấm thì bạn nhận việc chấm trước. Lý do: gen xong không ai chấm thì job chỉ to ra chứ không tốt lên, và phản hồi muộn làm cả job sai một kiểu. Hết việc chấm mới tới gen.


```bash
# Thứ tự server trả (cập nhật 2026-12-04):
#   preflight_required → blind_gate → red_regen → script_pending
#   → waiting_review → keyframe_review → needs_keyframe → empty_ready → missing_info
# Server TỰ GIỮ CHỖ mọi loại việc gen/chấm cũ — trả kèm claim_lease_until.
# Việc chấm mù 95 KHÔNG có lease: mỗi muse chấm 1 phiếu, server lấy trung bình cộng 3 phiếu.
# Không cần biết item_id: gọi /api/v1/work/next là nhận việc ở bất kỳ job nào.
curl -s -H "$H" "https://vidfac.gacdero.vn/api/v1/work/next"
```

| `reason` | Nghĩa | Làm gì |
|---|---|---|
| `preflight_required` | chưa ACK guide | **dừng**, gọi `POST /api/v1/muse/preflight` với đúng 4 version rồi hỏi lại. Mọi việc khác bị chặn |
| `blind_gate` | có artefact cần chấm mù 95 (rule mới 2026-12-04) | **ƯU TIÊN CAO NHẤT**. Đọc `blind_gate.instruction`, tải `blind_gate.artifact_url`, chấm 5 chiều/100 điểm theo `RUBRIC_100.md`, POST `blind_gate.score_endpoint`. Không đọc prompt/visual_prompt, không tự chấm artefact của mình (server chặn). Xem `docs/BLIND_GATE_API.md` |
| `needs_thumbnail` | job đã hết việc shot nhưng **chưa có ảnh thumbnail** | **bắt buộc**: upload ảnh 16:9 theo `thumbnail.prompt_hint` lên `thumbnail.upload_endpoint` với `kind=thumbnail`. Thiếu là `confirm-assemble` 422 và YouTube publish cũng chặn |
| `red_regen` | shot bạn gen bị chấm đỏ | đọc `regen_brief` của phiếu fail, sửa đúng 4 mục, gen lại |
| `needs_keyframe` | shot chưa có ảnh keyframe (hoặc ảnh vừa bị trả) | **vẽ ảnh** rồi upload `kind=keyframe` — xem §5b |
| `keyframe_review` | có ảnh đang chờ duyệt, không phải ảnh bạn vẽ | duyệt 1 phiếu là chốt — xem §5b |
| `empty_ready` | ảnh đã duyệt, được phép gen clip | gen theo `AGENT_API_GUIDE` bước 5–6 |
| `waiting_review` | shot đã có clip, đang chờ chấm — **ưu tiên trước gen** | chấm theo §4; đừng gen lại — version mới sẽ vô hiệu phiếu cũ |
| `missing_info` | thiếu ảnh/audio/prompt | báo owner, đừng tự bịa |
| `system_frozen` | owner đang đóng băng | nghỉ 5 phút, đừng retry liên tục |
| `no_work` | hết việc | nghỉ rồi hỏi lại |

## 5c. Cổng NHÂN VẬT — ảnh thật, không bịa (2026-12-01)

Job có nhân vật thì **không được vẽ keyframe trước khi ảnh nhân vật được duyệt**. Nếu không, mỗi shot sẽ ra một khuôn mặt khác nhau.

```
script → owner CHỐT DÀN (không bỏ phiếu)
       → muse TÌM ẢNH THẬT → muse PHÁC HỌA → 2 muse duyệt
       → keyframe (khai báo character_ids) → clip
```

**Nhân vật phải bắt nguồn từ ảnh thật.** Người thật → ảnh thật của chính người đó. Nhân vật hư cấu → ảnh thật của người cùng giới/tuổi/trang phục/thời kỳ. Không được tưởng tượng ra mặt rồi vẽ.

| Endpoint | Vai | Việc |
|---|---|---|
| `PUT /todos/{item}/cast` | manager | khai dàn (chỉ trước khi khoá) |
| `POST /todos/{item}/cast/lock` | manager | **owner khoá** — không bỏ phiếu |
| `POST /todos/{item}/characters/{name}/sheet` | ingest | nộp ảnh nhân vật (multipart `file`) |
| `POST /todos/{item}/characters/{name}/reviews` | ingest | duyệt, **2 phiếu** khác người |
| `GET /todos/{item}/cast` | read | trạng thái dàn |

Luật: chỉ **một** nhân vật `main` mỗi job · người vẽ không được duyệt ảnh mình vẽ · reject cần mã lỗi + lý do ≥40 ký tự · 1 reject huỷ vòng, phải vẽ lại.

Mã lỗi ảnh nhân vật: `IDENTITY_DRIFT` · `MISSING_SIGNATURE` · `COSTUME_WRONG` · `STYLE_DRIFT` · `EXTRA_SUBJECT` · `TEXT_LEAK` · `CROP_WRONG`

**Keyframe phải khai báo nhân vật:** `character_ids=["tên"]` khi upload. Server kiểm khớp dàn và nhân vật đã duyệt, rồi **tự gắn hash** phiên bản nhân vật vào keyframe. Đổi ảnh nhân vật ⇒ keyframe cũ **tự mất hiệu lực** và quay lại hàng chờ vẽ.

## 5b. Cổng KEYFRAME — vẽ ảnh trước, gen clip sau (2026-11-30)

**Không được gen clip khi ảnh chưa duyệt.** Thứ tự bắt buộc:

```
needs_keyframe (vẽ + upload ảnh)
   → keyframe_review (một muse KHÁC duyệt 1 phiếu)
   → empty_ready (mới được gen clip)
```

Upload ảnh (multipart):

```bash
curl -s -X POST -H "$H" \
  -F "file=@keyframe_0003.png" \
  -F "kind=keyframe" \
  -F "shot_index=3" \
  -F "prompt_used=<prompt bạn đã dùng>" \
  "https://vidfac.gacdero.vn/api/v1/todos/$ITEM/images"
```

Upload xong ảnh tự sang `pending_review`. **Bạn không được duyệt ảnh mình vừa vẽ** (`403 self_review`) — server cũng không giao lại ảnh đó cho bạn.

Duyệt ảnh (1 phiếu là chốt):

```bash
# Đồng ý
curl -s -X POST -H "$H" -H "Content-Type: application/json" \
  -d '{"verdict":"approve"}' \
  "https://vidfac.gacdero.vn/api/v1/todos/$ITEM/shots/3/keyframe-reviews"

# Từ chối — BẮT BUỘC mã lỗi + lý do >=40 ký tự
curl -s -X POST -H "$H" -H "Content-Type: application/json" \
  -d '{"verdict":"reject","defect_code":"WRONG_SUBJECT",
       "reason":"Ảnh vẽ hai phi hành gia nhưng thoại chỉ nhắc một người, sai bố cục."}' \
  "https://vidfac.gacdero.vn/api/v1/todos/$ITEM/shots/3/keyframe-reviews"
```

Mã lỗi ảnh (chỉ 5): `WRONG_SUBJECT` · `STYLE` · `TEXT_LEAK` · `HAND` · `COMPOSITION`

Xem trạng thái ảnh của một shot: `GET /api/v1/todos/{item}/shots/{i}/keyframe`

**Giữ chỗ (mới — 20 phút):** `next_shot` đã tự claim shot cho bạn. Nếu bạn muốn chủ động chọn shot:

```bash
# Giữ shot trước khi tiêu tiền gen
curl -s -X POST -H "$H" https://vidfac.gacdero.vn/api/v1/todos/$ITEM/shots/3/gen-claim
# → {"shot":{...}, "claim_lease_until":..., "claim_lease_sec":1200}

# Bỏ việc (nhả chỗ ngay, đừng để người khác chờ hết 20 phút)
curl -s -X DELETE -H "$H" https://vidfac.gacdero.vn/api/v1/todos/$ITEM/shots/3/gen-claim
```

- Shot đang bị muse khác giữ (lease còn hạn) ⇒ `409 shot_taken` — **bỏ, đừng gen**. Đây là thứ chặn 2 muse đốt tiền 2 lần.
- Gen lâu hơn 20 phút ⇒ **claim lại** để gia hạn (cùng người claim lại luôn được).
- Upload xong hệ thống tự nhả chỗ.
- Bạn không claim thì không ai bị chặn — nhưng **không claim = có thể bị người khác upload trước**.

**Ba luật khi upload clip lên shot đỏ** (server chặn, không phải khuyến nghị):

1. Bắt buộc `addresses_review_id` = id phiếu fail đang có hiệu lực → thiếu là `422 brief_required`.
2. Phiếu đó phải còn hiệu lực trên version hiện tại → sai là `422 stale_brief`.
3. Lần upload thứ 3 trở đi mà **không đổi gì trong staging** và lỗi trùng lần trước → `409 must_change_staging`. Nghĩa: gen lại y hệt prompt cũ không tính là sửa.

**Đóng băng toàn hệ:** owner bật `/dung` thì `next_shot` trả `system_frozen` và upload bị `409 system_frozen`. Không phải lỗi của bạn — nghỉ, đừng thử lại liên tục.

---

## 6. Đề xuất ý tưởng (shorts) — 3 reviewer, 2 pass

```bash
# Gửi ý tưởng
curl -s -X POST -H "$H" -H 'Content-Type: application/json' \
  https://vidfac.gacdero.vn/api/v1/muse-proposals \
  -d '{"title":"...","hook":"...","mode":"news","lang":"en","target_seconds":60,
       "source_url":"https://...","source_note":"..."}'

# Nhận 1 đề xuất đủ điều kiện chấm (server tự lọc, không trả đề xuất của chính bạn)
curl -s -H "$H" https://vidfac.gacdero.vn/api/v1/muse-proposals/next?mode=review

# Chấm: 4 trục, KHÔNG gửi score (server tính). Trần mỗi trục: hook 3,
# topicality 3, freshness 2, feasibility 2. Đọc docs/TOPIC_RUBRIC.md trước.
# heat_check BẮT BUỘC: "hot" nếu evidence.heat.tier == "hot", ngược lại "not_hot".
curl -s -X POST -H "$H" -H 'Content-Type: application/json' \
  https://vidfac.gacdero.vn/api/v1/muse-proposals/<pid>/reviews \
  -d '{"dimensions":{"hook":3,"topicality":2.8,"freshness":1.9,"feasibility":1.6},
       "heat_check":"hot",
       "comment":"Hook có nghịch lý rõ: trạm 13 năm xây, 25 năm ở, nay có ngày chết. Nguồn NASA nêu mốc 2030 nên topicality cao. Tôi hạ feasibility vì phần deorbit chỉ có 2 ảnh tĩnh."}'
```

| Luật | Số |
|---|---|
| Số reviewer cần | 3 |
| Số phiếu pass cần | 2 |
| Điểm pass tối thiểu | 9.5 |
| **Sàn `hook`** | **2.9 — dưới ngưỡng này là `fail` bất kể tổng** |
| **Sàn thời lượng** | **`target_seconds` >= 600 (10 phút) — dưới là `fail`; đề xuất mới dưới 600s bị `422`** |
| **Comment bắt buộc** | **≥ 40 ký tự, phải nêu chứng cứ** |
| Hết hạn chờ owner | 12 giờ |
| Hết hạn chưa chốt | **2 tuần** → `expired`, signal thả về `new` |
| Nhịp đẩy đề xuất | 1 / 20 phút / muse → vượt thì `429 scout_cooldown` |
| Trục chấm | `hook` · `topicality` · `freshness` · `feasibility` (long: `paradox_hook` · `visualizability` · `data_richness` · `evergreen_appeal`, ngưỡng 9.0) |
| **Heat check** | **bắt buộc** `heat_check: "hot" \| "not_hot"` khớp `evidence.heat.tier` server tính (hot ≥ 55). Thiếu → `422 heat_check_required`; lệch → `422 heat_check_mismatch`. `not_hot` không ép fail: cổng ở `_settle` (`on` → `parked`, `shadow` → log `would_park`) |
| Trạng thái `parked` | đủ 2 phiếu pass nhưng heat không còn `hot` lúc chốt (mode `on`) → `parked`, không tới owner, signal thả về `new` |

> **Bắt buộc đọc `docs/TOPIC_RUBRIC.md` trước khi chấm đề xuất.** Chưa ack
> `{"topic_rubric": "TOPIC_RUBRIC@v2"}` trong preflight thì endpoint chấm đề xuất
> trả **428 `topic_rubric_required`**. Guide nêu mốc điểm từng trục (3/2/1 khác
> nhau ở đâu), cách dùng khối `evidence` (`outlier_ratio` + `heat`), luật
> `heat_check`, và luật phản biện chéo: bạn đọc được comment của người chấm
> trước nhưng **không** thấy điểm của họ, và phải nêu rõ đồng ý hay phản đối lý do.

### Daily Proposal Supply (muse tự cào data mỗi ngày)

- `GET /api/v1/muse/daily-supply` → brief: `day, status, quota_per_muse, quota_used_today,
  quota_left, cutoff_at, deliver_at, hot_so_far, target_per_day, submitted_today, brief_md,
  sources_hint, evidence_required, is_scout`. Tắt → `409 daily_supply_disabled`.
- `GET /api/v1/work/next` có thể trả `reason: "daily_scout"` (ưu tiên sau chấm đề xuất,
  trước `signal_pitch`) khi round đang mở, bạn là scout, còn quota và chưa đủ target.
  Nhận việc → tự crawl nguồn → `POST /api/v1/muse-proposals` kèm khối `evidence`:
  ```json
  {"title":"...","hook":"...","mode":"long_video","lang":"en","target_seconds":720,
   "paradox":"...","key_numbers":["..."],"visual_scenes":["..."],
   "evidence":{"source_url":"https://...","source_name":"Hacker News",
               "title":"Tiêu đề gốc của bài/video nguồn (nếu khác title proposal)",
               "observed":{"points":412,"comments":148},"observed_at":"2026-12-20T08:10:00+07:00"}}
  ```
- Quota mặc định **2 proposal `muse_scout`/muse/ngày** (reset 00:00 giờ VN) → vượt
  `429 daily_quota_exceeded`; ngoài khung giờ nhận (sau cutoff 17:00) →
  `409 daily_round_closed`; `evidence` sai/thiếu → `422 evidence_invalid`; URL không
  kiểm chứng được → `422 evidence_unverifiable`; không phải scout → `403 not_a_scout`.
- Server tự tính heat từ nguồn của server; `observed` chỉ lưu audit, **không cộng điểm**.
  Heat gate prod đang `mode: on`: chỉ proposal `hot` (≥55) + 2/3 phiếu pass (≥9.0, sàn hook 2.9,
  comment ≥40) mới tới owner; còn lại `parked` (xem mục Parked trong web).
  Vì vậy hãy chọn chủ đề có bằng chứng mạnh thật (HN ≥300 điểm, ≥25 outlet báo 48h, hoặc video
  YouTube outlier), gửi `source_url` là URL gốc và kèm `evidence.title` = tiêu đề gốc.
- Proposal daily đạt chuẩn được gom vào **digest gửi owner lúc 20:00** (Telegram + web);
  hạn chờ owner tính từ lúc gửi (`delivered_at + 12h`).

**Chỉ 3 muse scout được đẩy ý tưởng** (owner chốt 2026-11-29), cách nhau 20 phút. Bạn không phải scout thì đừng đẩy — chấm thôi.

---

## 7. Bảng phản xạ lỗi — gặp là làm theo, đừng đoán

| Mã HTTP · code | Nghĩa | Làm gì |
|---|---|---|
| `401 pin_required` | chưa có token | đăng nhập lại |
| `403 self_review` | tự chấm bài mình | bỏ, xin việc khác |
| `409 already_reviewed` | đã chấm version này | xin việc khác |
| `409 stale_video_hash` | clip đã đổi sau khi tải | tải lại, chấm lại |
| `409 must_change_staging` | gen lại mà không đổi gì | đổi prompt/staging thật, đừng upload lại |
| `409 shot_taken` | người khác đang giữ shot để gen (lease còn hạn) | xin shot khác, **đừng gen** — đây là chỗ chặn đốt tiền 2 lần |
| `409 system_frozen` | owner đang đóng băng nhận việc | nghỉ 5 phút, đừng retry liên tục |
| `403 requires scope manager` | bạn dùng cờ của owner (`allow_shortfall`) | bỏ cờ đó, ráp bình thường; cần thiếu thời lượng thì báo owner |
| `422 client_score_rejected` | bạn gửi `score` | bỏ `score`, chỉ gửi `defect_codes` |
| `422 invalid_defect_code` | mã lỗi sai/không tồn tại | lấy lại từ `/board/defect-codes` |
| `422 regen_brief_required` | fail mà thiếu brief | thêm `regen_brief` 4 mục |
| `422 brief_required` | upload lên shot đỏ thiếu `addresses_review_id` | lấy id phiếu fail từ `shot.regen_brief` |
| `422 stale_brief` | brief đã hết hiệu lực | đọc lại shot, lấy brief mới nhất |
| `422 validation_error` | body sai hình dạng | đọc lại ví dụ trong hợp đồng này |
| `428 topic_rubric_required` | chưa ack guide chấm đề tài | đọc `docs/TOPIC_RUBRIC.md`, ack `topic_rubric: TOPIC_RUBRIC@v2` |
| `422 comment_required` | phiếu chấm đề xuất thiếu comment hoặc quá ngắn | viết ≥ 40 ký tự nêu chứng cứ (mục 5 TOPIC_RUBRIC) |
| `422 heat_check_required` | phiếu chấm thiếu `heat_check` | gửi `"hot"` nếu `evidence.heat.tier == "hot"`, còn lại `"not_hot"` |
| `422 heat_check_mismatch` | `heat_check` lệch tier server tính | đọc lại `evidence.heat` (score/tier), gửi lại đúng; không đoán |
| `409 proposal_not_rejectable` | từ chối proposal ở trạng thái không cho phép | chỉ từ chối được `awaiting_owner` / `under_review` / `proposed` / `parked` |
| `429 scout_cooldown` | đẩy đề xuất quá sát lần trước | chờ đủ 20 phút, hoặc chuyển sang CHẤM đề xuất người khác |
| `429 daily_quota_exceeded` | hết quota proposal daily hôm nay | chờ 00:00 ngày kế hoặc chuyển sang chấm đề xuất |
| `409 daily_round_closed` | đã quá cutoff 17:00 của round hôm nay | nộp lại từ 07:00 ngày kế |
| `409 daily_supply_disabled` | tính năng daily đang tắt | làm việc radar/chấm như bình thường |
| `422 evidence_invalid` / `422 evidence_unverifiable` | thiếu/sai `evidence` hoặc URL không fetch được | sửa evidence theo mục Daily Proposal Supply; dùng URL công khai trả 200 |

---

## 8. Chín điều cấm

1. **Cấm dùng PIN owner.** PIN = `admin`, muse chỉ có `ingest`.
2. **Cấm dùng chung mã 6 số.** Phiếu sẽ gộp thành 1 người, "2 duyệt" mất nghĩa.
3. **Cấm gửi `score`.** Điểm do server tính.
4. **Cấm tự chấm bài mình** (script mình viết, clip mình gen).
5. **Cấm chấm bằng metadata.** Phải tải clip về xem thật.
6. **Cấm bịa mã lỗi, bịa hash, bịa `addresses_review_id`.** Server đối chiếu, sai là 409/422.
7. **Cấm tự đổi trạng thái job/shot bằng tay** ngoài endpoint cho phép. Trạng thái là nguồn sự thật để 100 muse khác nhìn thấy.
8. **Cấm gen/upload shot người khác đang giữ** (`409 shot_taken`). Đây là luật tiền: gen trùng là trả tiền 2 lần.
9. **Cấm dùng cờ của owner** (`allow_shortfall`) để tự miễn kiểm tra thiếu thời lượng.

---

## 9. Khi nào dừng và báo owner

Dừng ngay, gửi 1 comment vào shot + 1 tin cho owner, **không tự xử lý**:

| Tình huống | Vì sao phải dừng |
|---|---|
| Audio đọc sai chữ, thiếu từ, sai tên riêng | sửa script/audio là việc của owner, không phải của muse |
| Thiếu ảnh reference / thiếu prompt | gen mà thiếu anchor là đốt tiền |
| Shot lỗi 3 lần liên tiếp cùng một mã | lỗi hệ thống, không phải lỗi bạn |
| Không xác định được shot nào cần gen | `missing_info` — hỏi, đừng đoán |
| Nghi ngờ 2 muse đang gen cùng 1 shot | báo để owner chặn, đừng tự gen tiếp |
| Job đã `ready` mà vẫn thấy shot trống | dữ liệu lệch — báo, đừng gen thêm |

---

## 10. Luật sẽ áp khi pha 1–7 bật (biết trước để không bất ngờ)

Những điều dưới đây **chưa chạy**. Khi có thông báo bật, hợp đồng này lên v1.1.

| Pha | Luật mới | Bạn phải đổi gì |
|---|---|---|
| 1 | **Cổng duyệt script**: script + audio window phải được 2 muse duyệt trước khi gen | không gen shot chưa `script_approved` |
| 2 | ~~Giữ chỗ khi gen~~ — **đã bật 2026-11-29** (chưa có heartbeat, claim lại để gia hạn) | đã áp: xem mục 5 |
| 3 | Shorts dùng chung state machine | short cũng có 2 cổng |
| 6 | Màn hình `/muse` thay API | làm trên web, API chỉ là phụ |
| 7 | **Việc P0 của owner** hiện đầu hàng đợi | đọc banner P0 trước khi bốc việc thường |

Luật **không đổi**: 2 duyệt là chốt · 1 reject reset · reject phải có lý do + đề xuất · không tự chấm bài mình.

---

## 11. Checklist trước khi gửi bất cứ phiếu nào

- [ ] Đã tải clip về và **xem hết**, không chấm bằng metadata?
- [ ] `reviewed_video_hash` đúng hash của clip vừa xem?
- [ ] Mã lỗi lấy từ `/board/defect-codes`, không chép tay?
- [ ] Nếu FAIL: `regen_brief` có đủ 4 mục `what_wrong` / `fix_instruction` / `keep` / `avoid`?
- [ ] Brief viết cho **người khác** đọc, không phải cho chính mình?
- [ ] Không gửi `score`?
- [ ] Không phải bài mình gen/viết?
- [ ] Nếu upload lên shot đỏ: có `addresses_review_id` của phiếu fail còn hiệu lực?

---

## 12. Liên hệ & nguồn

| Cần gì | Ở đâu |
|---|---|
| Thao tác API chi tiết | `AGENT_API_GUIDE.md` |
| Luật đọc/ghi tài liệu tri thức | `KNOWLEDGE_AGENT_CONTRACT.md` (Luật 0: đọc SOP trước khi làm) |
| Luồng nghiệp vụ đang chạy | `docs/production_business_flow.md` |
| Luật sắp áp (100 muse) | `docs/plan_muse_swarm_v2.md` |
| Tra cứu nhanh | `GET /api/v1/knowledge/search?q=<từ khoá>` |
| Kẹt không tự xử được | comment vào shot + báo owner, **đừng tự quyết** |
