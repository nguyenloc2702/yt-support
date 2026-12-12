# PILOT ISS v8 — 3 shot, Quality Gate 9,5

> Job: `itm_9e5397e9b4b8` — “ISS v8 — Pilot 3 (Quality Gate 9.5)”
> 3 shot, audio ~20 giây. Production đã bật (force) để agent nhận việc.

---

## 0. Preflight bắt buộc

Đọc trước khi nhận việc:

- `docs/QUALITY_GATE_V2.md`
- `docs/RUBRIC_100.md`
- `docs/MUSE_SCRIPT_FULL.md`

Báo cáo đầu phiên phải có:

```text
read_sop: ops/muse-sop.md@v2 · read_contract: 08_muse_contract.md@v4
gate: QUALITY_GATE_V2 · pass >= 92/100 · 3 blind judges · average
```

Sau khi đọc, **phải xác nhận với server**:

```http
POST /api/v1/muse/preflight
{
  "read_sop": "ops/muse-sop.md@v2",
  "read_contract": "08_muse_contract.md@v4",
  "gate": "QUALITY_GATE_V2",
  "rubric": "RUBRIC_100@v1"
}
```

Thiếu xác nhận này:
- `GET /api/v1/work/next` trả `reason=preflight_required`, không giao việc.
- Upload keyframe/video/character sheet bị chặn `428 preflight_required`.

---

## 1. Việc phải làm

Mỗi lần gọi: `GET /api/v1/work/next` → `reason=needs_keyframe`.

Với mỗi shot:

1. **Không dùng `visual_prompt` trong payload** làm nguồn sáng tác. Dùng contract dưới đây.
2. **Bắt buộc mở reference ảnh thật của shot trước khi vẽ.** Job đã có
   `kind=reference` cho từng shot (NASA/Wikimedia). Nếu reference không đúng
   thứ đang nói → **dừng, báo thiếu**, không tự bịa.
3. Prompt phải khoá vào reference: `match the reference: <3 chi tiết>`.
   Không thêm cửa sổ, solar panel, hatch, cánh, ống không có trong reference.
4. Sinh **3 candidate** ảnh, khác camera hoặc cách diễn đạt.
5. Đưa 3 candidate vào gate mù, kèm reference để giám khảo đối chiếu.
6. Chỉ upload candidate đạt **trung bình 3 giám khảo ≥ 92**.
7. Không candidate nào đạt → không upload, báo lỗi theo chiều yếu.

---

## 2. Contract 3 shot

### Shot 1 — “This one goes up empty”

**Narration**
> So they built a killer. A Dragon capsule. The same kind of ship that carries astronauts up. This one goes up empty.

**must_show**
- Dragon Crew capsule silhouette (mũi cone + trunk), nhận ra được.
- Khoang lái trống, ghế trống nhìn thấy qua cửa sổ.
- Capsule đơn độc trên quỹ đạo.

**must_not_show**
- Bất kỳ phi hành gia/người trong khoang.
- Schematic/diagram.
- Chữ, số, nhãn, watermark.

**on_screen_text:** none

**Reference bắt buộc** (job `itm_9e5397e9b4b8`, `kind=reference`):
`seq 101` Crew Dragon capsule · `seq 102` Dragon in orbit with trunk · `seq 103`
Dragon approaching ISS. Phải khớp silhouette, số cửa sổ, trunk; **không tự thêm
solar panel cánh lớn nếu reference không có**.

---

### Shot 2 — “Esperance fined NASA four hundred dollars”

**Narration**
> But the town of Esperance fined NASA four hundred dollars. For littering.

**must_show**
- Mảnh vỡ Skylab **nằm trên mặt đất/đường phố**, không đặt trên bàn.
- Một người dân hoặc viên chức địa phương đứng/ngồi bên mảnh vỡ.
- Tờ phiếu phạt trên tay.
- Bối cảnh thị trấn nhỏ outback Úc (nhà tôn, đất đỏ).

**must_not_show**
- Phi hành gia trong nhà kho ngập nước.
- Cờ Mỹ.
- Chữ, số, nhãn, watermark.

**on_screen_text:** `$400` (overlay sau, không render trong ảnh)

**Reference bắt buộc**: `seq 201` mảnh Skylab thật (panel/wreckage) · `seq 202`
O2 tank fragment · `seq 203` đường phố Esperance. Mảnh vỡ phải là **panel/tank
kim loại cháy**, không phải động cơ/bình gas tự bịa.

---

### Shot 3 — “A radio DJ collected the money and paid it himself”

**Narration**
> NASA never paid. Thirty years later, a radio DJ collected the money from his listeners, and paid it himself.

**must_show**
- Phòng thu radio: micro, bàn mixer.
- DJ **đang nói vào micro** (miệng mở, hướng về mic).
- Hũ/lọ tiền hoặc phong bì quyên góp.
- Tờ cheque đặt trên bàn.

**must_not_show**
- Blueprint nhãn trống.
- Tàu vũ trụ/capsule.
- Chữ, số, nhãn, watermark.

**on_screen_text:** `$400` (overlay sau, không render trong ảnh)

**Reference bắt buộc**: `seq 301` DJ thật tại mic · `seq 302` booth/mixer thật.
Giữ đúng tỷ lệ người, tay, mic; không tự thêm thiết bị lạ.

---

## 3. Gate mù

Mỗi candidate được 3 giám khảo độc lập chấm 100 điểm.

Giám khảo chỉ thấy:
- narration
- must_show / must_not_show
- ảnh candidate

Không thấy:
- prompt, filename, model
- điểm của giám khảo khác
- visual_prompt trong job

Hard fail = 0:
- thiếu bất kỳ must_show
- có bất kỳ must_not_show
- chữ/số/watermark
- mâu thuẫn trực tiếp

Pass:
```text
round((score_1 + score_2 + score_3) / 3) >= 92
```

---

## 4. Upload winner

```http
POST /api/v1/todos/itm_9e5397e9b4b8/images
Authorization: Bearer <token>
Content-Type: multipart/form-data

file           = <candidate.png>
kind           = keyframe
shot_index     = 1 | 2 | 3
character_ids  = []
prompt_used    = "contract v2 — shot <n>"
```

Chỉ upload sau khi gate pass. Không upload candidate weak/fail để “chạy trước”.

---

## 5. Báo cáo

```text
read_sop: ops/muse-sop.md@v2 · read_contract: 08_muse_contract.md@v4
gate: QUALITY_GATE_V2
shot: <1|2|3> · candidate: <id> · scores: <j1/j2/j3> · min: <n>
uploaded: <yes/no> · http: <status>
```

---

## 6. Dừng khi

- `no_work` → báo và dừng.
- Không candidate nào ≥ 92 → báo lỗi, không upload.
- Gate không đủ 3 giám khảo → không upload.

Không tự hạ chuẩn. Không tự chấm bài mình làm.

---

## 7. Giao chấm cho muse qua server (không dùng lời nói)

Xem `docs/BLIND_GATE_API.md`. Tóm tắt:

1. Owner tạo task: `POST /api/v1/blind-gate/tasks` kèm `item_id`, `artifact_kind`,
   `artifact_seq`, `generator`, `narration`, `must_show`, `must_not_show`.
2. Muse (đã preflight) gọi `GET /api/v1/muse/blind-gate/next` — chỉ nhận narration
   + contract + URL artefact trung tính, **không** thấy prompt hay người upload.
3. Muse tải artefact từ `artifact_url`, chấm 100 điểm rồi gọi
   `POST /api/v1/muse/blind-gate/{task_id}/score`.
4. Server chặn self-judge, chốt theo **trung bình 3 judge**, hard-fail = 0.
   Owner đọc `GET /api/v1/blind-gate/tasks/{task_id}` để biết pass/fail.

Không dùng review 10 điểm cũ (`score=10, verdict=pass`) để coi là đã qua gate.
