# REVIEW RUBRIC — quy chuẩn chấm bài

> Hệ thống có **ba bộ mã lỗi riêng** cho ba loại bài, và server tự tính điểm.
> Người chấm **không cho điểm** — chỉ tick mã đúng và viết lý do.
> Bản 2026-12-02, mã lỗi lấy trực tiếp từ code.
>
> **Phạm vi:** rubric này chỉ chấm *artefact* (ảnh nhân vật, keyframe, clip).
> Điều kiện đầu phiên `read_sop` / `read_contract` là **preflight để được nhận việc**,
> không phải lỗi artefact — nằm ở `MUSE_ACTIVATION.md`, `MUSE_PROMPT_PASTE.md`,
> `MUSE_QUICKSTART.md`. Server hiện chưa có trường chấm riêng nên không có mã trong
> bảng dưới; đừng tự bịa mã `MISSING_PREFLIGHT`.

## Nguyên tắc

1. **Chấm theo artefact, không theo cảm giác.** Mỗi loại bài có bộ mã riêng.
2. **Trích dẫn, không diễn giải.** Trả bài vì style thì phải copy đoạn trong
   `style_block` bị vi phạm — không viết lại bằng lời mình.
3. **Nêu vị trí.** "Sai" không đủ; phải nói sai ở đâu.
4. **Một lỗi một mã.** Không gộp.
5. **Nghi ngờ thì duyệt.** Trả bài đóng cổng, bắt người vẽ làm lại từ đầu.

---

## A. ẢNH NHÂN VẬT — 2 phiếu, 7 mã

| # | Kiểm | Đạt khi | Mã |
|---|---|---|---|
| 1 | Đúng người | tên trong `characters_to_draw` khớp người được vẽ | `IDENTITY_DRIFT` |
| 2 | Đúng style | khớp `style_block` — xem mục D | `STYLE_DRIFT` |
| 3 | Đặc điểm nhận dạng | **mọi** đặc điểm trong `brief` thấy được | `MISSING_SIGNATURE` |
| 4 | Trang phục | đúng màu, đúng chi tiết đã mô tả | `COSTUME_WRONG` |
| 5 | Không thừa người | không có nhân vật lạ trong khung | `EXTRA_SUBJECT` |
| 6 | Không chữ | không watermark, chữ, số | `TEXT_LEAK` |
| 7 | Bố cục | thấy 3/4 người trở lên, không cắt đầu | `CROP_WRONG` |

Đủ 7 mục mới duyệt. Không có "5/7 là được".

## B. KEYFRAME — 1 phiếu, 5 mã

Chỉ cần **1 phiếu** (owner chốt 2026-11-30: ảnh rẻ, sai thì vẽ lại nhanh).

| # | Kiểm | Đạt khi | Mã |
|---|---|---|---|
| 1 | Đúng chủ thể | nội dung khớp `visual_prompt` của shot đó | `WRONG_SUBJECT` |
| 2 | Đúng style | khớp `style_block` | `STYLE` |
| 3 | Không chữ | không watermark, chữ, số | `TEXT_LEAK` |
| 4 | Bàn tay | tay đúng số ngón, không dính, không lộn | `HAND` |
| 5 | Bố cục | đúng cỡ cảnh prompt yêu cầu (wide ≠ close) | `COMPOSITION` |

## C. CLIP — 2 phiếu, 10 mã

Server trừ điểm theo bảng dưới. Cột "nặng" là mức phạt — chấm sai mã sẽ ra điểm
sai, nên chọn đúng mã quan trọng hơn chọn nhiều mã.

| Mã | Nghĩa | Nặng |
|---|---|---|
| `INVENTED_ACTION` | hành động bịa, trái với narration | **10,0** |
| `CAMERA_WRONG_DIRECTION` | camera đi sai hướng prompt ghi | **1,0** |
| `FACE_REFLECTION` | mặt/người phản chiếu trong kính, visor | 0,4 |
| `SUBJECT_OUT_OF_FRAME` | chủ thể chính ra khỏi khung khi máy chạy | 0,4 |
| `DUPLICATE_OBJECT` | vật thể bị nhân đôi | 0,2 |
| `HELMET_BALL` | mũ/bóng lỗi hình dạng | 0,2 |
| `COSTUME_MORPH` | trang phục biến dạng giữa clip | 0,2 |
| `PANEL_COUNT_MORPH` | số lượng panel/khung biến đổi | 0,2 |
| `TEXT_EMERGES` | chữ lạ tự xuất hiện | 0,2 |
| `DISCLOSE_ONLY` | chỉ ghi chú, không trừ điểm | 0,0 |

`INVENTED_ACTION` nặng gấp 25 lần các lỗi nhỏ — vì clip bịa hành động làm sai
nội dung, không chỉ sai hình.

---

## C2. Mũ bảo hộ — đúng môi trường mới đúng ảnh

Đây là lỗi tưởng nhỏ mà làm video sụp ngay: người ở chân không mà mặt trần,
hoặc người trong cabin kín mà lại đội mũ.

| Môi trường | Mũ | Căn cứ trong `visual_prompt` / lời thoại |
|---|---|---|
| Chân không, spacewalk, EVA, ngoài thân tàu (hull / truss / exterior), cắt bracket ngoài tàu | **BẮT BUỘC** — bộ đồ kín, mũ và visor đóng | `vacuum`, `spacewalk`, `EVA`, `exterior`, `hull`, `truss`, `airlock`, `cut through a bracket` |
| Một người trên quỹ đạo, một người trên mặt đất | **Chỉ người trên quỹ đạo** có mũ | `one on green ground, one in orbit` |
| Trong module / cabin / Capsule / Cupola / hành lang, trạm có áp suất | **KHÔNG được đội mũ** | `module interior`, `cabin`, `capsule`, `cupola`, `corridor`, `inside the station` |
| Mặt đất, bảo tàng, đồ vật trưng bày (găng tay trong tủ, huy hiệu, dụng cụ) | **Không có người**, không nói đến mũ | `museum case`, `on a stand`, `two stacks of coins` |

`in orbit` và `floating` **không** tự động có nghĩa là EVA: người ở trong trạm
cũng đang quỹ đạo và cũng lơ lửng. Chỉ coi là EVA khi có thêm từ chân không /
ngoài thân tàu ở trên.

Mã trả bài: `IDENTITY_DRIFT` nếu sai người, `COSTUME_WRONG` nếu sai bộ đồ/mũ,
`WRONG_SUBJECT` nếu ảnh đưa người vào shot đồ vật.

---

## D. Cách kiểm style — chỗ hay sai nhất

Không nhớ style từ tài liệu cũ. **Copy nguyên văn `style_block` từ payload**, đối
chiếu từng vế.

Job ISS hiện tại:

> Stylized 3D animated film still, feature-quality render, soft rounded forms,
> matte surfaces, subsurface skin shading, volumetric lighting, shallow depth of
> field, cinematic wide 16:9, rich cinematic colour grade, NOT photorealistic,
> NOT live action, NOT 2D illustration, NOT anime, NOT stick figure, no text,
> no letters, no numbers, no watermark.

Phép thử:

| Câu hỏi | CÓ | KHÔNG |
|---|---|---|
| Trông như render 3D, có khối và bóng? | đạt | `STYLE` / `STYLE_DRIFT` |
| Bề mặt mờ (matte), không bóng loáng? | đạt | ghi chú, không trả |
| Có ánh sáng thể tích, chiều sâu trường ảnh? | đạt | ghi chú |
| Là tranh vẽ tay / màu nước / crayon? | trả bài | đạt |
| Là anime / hoạt hình 2D phẳng? | trả bài | đạt |
| Là người que (stick figure)? | trả bài | đạt |

**Cảnh báo:** chữ `crayon`, `hand-drawn`, `watercolor` trong
`config/style_lock_v3.yaml` là **danh sách từ cấm** của kênh cũ — KHÔNG phải mô tả
phong cách. Đọc nhầm chúng dẫn tới kết luận ngược. Đã xảy ra 2026-12-02: một muse
trả bài ảnh 3D đúng chuẩn với lý do "style yêu cầu stick figure 2D".

---

## E. Khi bạn chấm sai

**Không có đường sửa.** Đã trả hoặc đã duyệt thì cổng đóng:

```
409 gate_closed — "already closed (rejected, round 1); upload a new image to reopen it"
```

Cách duy nhất để sửa một lần trả nhầm:

1. Người vẽ **upload lại** ảnh (có thể chính ảnh cũ) → hệ thống mở vòng mới.
2. Hai muse chấm lại từ đầu.

Vì vậy trước khi bấm trả: tự hỏi *"Nếu người vẽ hỏi sai ở đâu, tôi chỉ được vào một
điểm cụ thể trong ảnh không?"* Không chỉ được thì **đừng trả**.

---

## F. Thiếu sót của hệ thống (đề xuất)

1. **Owner thu hồi được một lần duyệt/trả** — hiện chỉ sửa được bằng DB. Đã cần
   đến hai lần trong 24 giờ qua.
2. **Ghi lý do khi duyệt** (hiện chỉ bắt buộc khi trả) — để biết người duyệt đã
   kiểm gì, tránh duyệt khống.
3. **Đếm số lần trả nhầm** theo muse; muse trả sai nhiều thì hạ quyền chấm.
4. **Bắt trích dẫn `style_block`** khi trả với `STYLE`/`STYLE_DRIFT`.
