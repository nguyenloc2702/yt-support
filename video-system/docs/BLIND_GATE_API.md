# BLIND GATE API — giao muse chấm mù 92/100

> Mục tiêu: không còn cảnh "bảo agent chấm mù" bằng lời rồi agent tự chấm 10/10.
> Server phát task, giấu prompt/người upload/điểm của judge khác, chấm xong lấy **min**.

---

## 1. Ai làm gì

| Vai trò | Việc |
|---|---|
| Owner / manager | Tạo task từ artefact đã upload (`POST /api/v1/blind-gate/tasks`) |
| Muse (ingest, đã preflight) | `GET /api/v1/muse/blind-gate/next` → xem artefact → `POST score` |
| Server | Chặn self-judge, chặn judge trùng, chốt theo trung bình 3 judge, hard-fail = 0 |

Muse **không** được chấm artefact do chính mình tạo (`generator`).

---

## 2. Muse nhận task

Muse vẫn gọi **chỗ quen thuộc** mỗi phiên:

```http
GET /api/v1/work/next
Authorization: Bearer <muse_token>
```

Khi còn task chấm mù, server trả `reason="blind_gate"` kèm `blind_gate`
(payload bên dưới). Vẫn phải **preflight ACK** như mọi việc khác; rule mới không
bị bỏ qua chỉ vì gọi endpoint cũ. Hết task thì `work/next` mới xin việc gen.

Endpoint trực tiếp vẫn dùng được:

```http
GET /api/v1/muse/blind-gate/next
Authorization: Bearer <muse_token>
```

Payload trả về **chỉ** có:

```json
{
  "task": {
    "task_id": "bgt_xxxxxxxxxxxx",
    "kind": "clip",
    "narration": "...",
    "must_show": ["..."],
    "must_not_show": ["..."],
    "on_screen_text": "$400",
    "duration_sec": 4.96,
    "rubric": "RUBRIC_100@v1",
    "artifact_url": "/api/v1/blind-gate/tasks/bgt_xxxxxxxxxxxx/artifact",
    "reference_urls": [
      "/api/v1/blind-gate/tasks/bgt_xxxxxxxxxxxx/reference/0",
      "/api/v1/blind-gate/tasks/bgt_xxxxxxxxxxxx/reference/1"
    ],
    "reality_clause": "Ảnh thật của vật thể này nằm trong `reference_urls` ...",
    "score_endpoint": "/api/v1/muse/blind-gate/bgt_xxxxxxxxxxxx/score"
  }
}
```

Không có: `item_id`, `artifact_seq`, `generator`, `prompt_used`, `visual_prompt`,
tên file, model, điểm của judge khác. Hết task thì `{"task": null, "reason": "no_judge_task"}`.

### `reference_urls` — ảnh thật, bắt buộc mở

Task nào mà shot có `kind=reference` thì payload **luôn** kèm `reference_urls`
và `reality_clause`. Đây là ảnh chụp thật của vật thể (NASA/Wikimedia).

Luật: **mở hết ảnh thật trước khi cho điểm.** `fidelity` (30 điểm) chấm 2 lớp:
10 điểm khớp lời thoại + 20 điểm khớp hình khối thật. Sai silhouette so với
reference → `hard_fail` + `fidelity=0`, kể cả ảnh rất đẹp.

Tạo task mà shot có reference nhưng **không** gửi `reference_ids` → server trả
`422 reference_required_for_gate`. Không được chấm mù một vật có thật.

### `422 contract_invalid` / `422 must_show_not_in_command`

Trước khi tạo task, server dựng hợp đồng của shot (`CONTRACT@v1`, xem
[`CONTRACT.md`](CONTRACT.md)): lệnh gen có chứa style block, có kết thúc bằng
dấu chấm, có nhắc ảnh thật, có nêu mệnh đề của vật thật.

- Lệnh hỏng → `422 contract_invalid`, message liệt kê mã vi phạm.
- Gửi `must_show` viết tay mà lệnh gen không nhắc tới → `422
  must_show_not_in_command`. Hoặc thêm vào `visual_prompt`, hoặc bỏ khỏi
  `must_show`. Judge không được giao một yêu cầu lệnh chưa từng đặt ra.

Bỏ trống `must_show` là cách đúng: server tự suy ra từ mệnh đề ảnh thật ∩ mệnh
đề lệnh nêu.

```json
{"detail": "Thang chấm kiểm \"two empty seats\" nhưng lệnh gen không nhắc tới. ...",
 "code": "must_show_not_in_command"}
```

Soi trước cả item:

```http
GET /api/v1/items/{item_id}/contract
Authorization: Bearer <read_token>
```

Tải artefact:

```http
GET /api/v1/blind-gate/tasks/{task_id}/artifact
Authorization: Bearer <muse_token>
```

---

## 3. Muse nộp điểm

```http
POST /api/v1/muse/blind-gate/{task_id}/score
Authorization: Bearer <muse_token>
Content-Type: application/json

{
  "fidelity": 30,
  "specificity": 20,
  "continuity": 19,
  "readability": 15,
  "craft": 14,
  "evidence": "Debris lies on red dirt beside a corrugated-iron shed and an official holds a blank paper fine, matching 'fined NASA four hundred dollars'.",
  "hard_fail": false,
  "hard_fail_reason": null
}
```

- 5 chiều theo `docs/RUBRIC_100.md` (30/20/20/15/15). Tổng = 100.
- `evidence`: 1 câu, **cái nhìn thấy** đối chiếu **cụm từ trong thoại**. Không viết "đẹp/ổn".
- Hard fail (thiếu must_show, có must_not_show, chữ/số/watermark, mâu thuẫn, sai nhận dạng)
  → `hard_fail: true` + `hard_fail_reason`, điểm bị ép về **0**.
- Phản hồi chỉ có `received` của chính judge + số judge đã nộp. **Không lộ điểm người khác**.

---

## 4. Chốt kết quả

- Đủ 3 judge: `final_score = round(trung bình cộng 3 tổng)`.
- `final_score >= 92` → `status=passed`, ngược lại `failed`.
- Hard fail của bất kỳ judge nào → tổng 0 → kéo min xuống 0.
- Số judge cố định 3 (`need_judges=3`); không gọi thêm.
- Lệch điểm lớn giữa các judge không đổi ngưỡng — xem `final_score` là chốt.

Xem kết quả (manager only):

```http
GET /api/v1/blind-gate/tasks/{task_id}
GET /api/v1/blind-gate/tasks
```

---

## 5. Owner tạo task

```http
POST /api/v1/blind-gate/tasks
Authorization: Bearer <owner_token>
Content-Type: application/json

{
  "item_id": "itm_9e5397e9b4b8",
  "artifact_kind": "keyframe",
  "artifact_seq": 1,
  "generator": "muse-01",
  "narration": "So they built a killer. A Dragon capsule. ... This one goes up empty.",
  "must_show": ["Dragon Crew capsule silhouette", "empty cockpit / empty seats", "capsule alone in orbit"],
  "must_not_show": ["any astronaut inside", "schematic/diagram", "letters, numbers, labels, watermark"],
  "on_screen_text": null,
  "duration_sec": null
}
```

`artifact_kind`: `keyframe` hoặc `clip`. `artifact_seq` là `seq_num` của ảnh/video đã upload.
`generator` là identity đã upload artefact — bắt buộc để chặn self-judge.

---

## 6. Chốt tay khi judge không chạy tiếp (manager)

```http
POST /api/v1/blind-gate/tasks/{task_id}/close
{"verdict": "fail"}
```

Dùng khi đã có phiếu nhưng judge không nộp đủ. Server **không** cho chốt `pass`
nếu trung bình thực tế < 92 — không có đường lách luật.

## 7. Báo cáo của muse sau khi chấm

```text
read_sop: ops/muse-sop.md@v2 · read_contract: 08_muse_contract.md@v4
gate: QUALITY_GATE_V2 · rubric: RUBRIC_100@v1
task: bgt_xxxxxxxxxxxx · total: <n> · verdict: <pass|weak|fail>
```

Không tự sửa điểm của judge khác, không tự đóng task.
