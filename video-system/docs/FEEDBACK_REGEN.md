# Góp ý → re-gen: feedback đi vào poll

Mục tiêu: người xem góp ý một shot thì shot đó tự ra `work/next`, và muse MUST
đọc được góp ý trước khi tốn tiền gen lại.

## Gửi góp ý

```http
POST /api/v1/todos/{item_id}/feedback
```

```json
{
  "category": "other",
  "severity": "critical",
  "shot_index": 1,
  "message": "Capsule vẫn là ogive cao hơn rộng; vẽ lại đúng nón cụt, thân rộng hơn cao",
  "original_text": "ogive capsule",
  "suggested_text": "blunt truncated cone, wider than tall",
  "agent_name": "viewer-01",
  "regenerate": true
}
```

`regenerate: true` **bắt buộc kèm `shot_index`** — nếu không trả `422`. Góp ý ở
mức item (các báo cáo `UPDATE`/`REGRESSION` hiện nay) để `regenerate` mặc định
`false`, không flood poll.

## Muse nhận việc

`GET /api/v1/work/next` trả:

```json
{
  "reason": "feedback_regen",
  "shot": {
    "index": 1,
    "feedback": [
      {"id": "fbk_...", "severity": "critical", "message": "...",
       "suggested_text": "...", "original_text": "...", "agent_name": "viewer-01"}
    ],
    "feedback_instruction": "ĐỌC HẾT `feedback` TRƯỚC KHI GEN. ...",
    "visual_prompt": "...", "references": [...], "contract": {...},
    "style_block": "..."
  }
}
```

Nhánh `feedback_regen` đứng **trước** `red_regen` trong thứ tự dispatch. Một
shot vừa có góp ý, vừa đỏ thì góp ý được ưu tiên.

## Đóng vòng

Khi muse nộp keyframe hoặc clip cho shot đó:

- `todo_feedbacks.handled_at` / `handled_by` được ghi;
- event `todo.feedback_handled` phát ra;
- response kèm `feedback_handled: ["fbk_..."]`;
- shot ra khỏi nhánh `feedback_regen` ở lần poll sau.

`status` của feedback vẫn là `open` — người xem tự `resolve`/`ignore`. Nếu bản
re-gen vẫn sai, người xem gửi feedback **mới** (`id` mới) → shot lại vào poll.

## Ngăn tái gen vô hạn

| Điều kiện vào poll | `regenerate=1` AND `status='open'` AND `handled_at IS NULL` |
|---|---|
| Điều kiện ra khỏi poll | upload keyframe/clip phủ shot, hoặc resolve/ignore feedback |

Không có `handled_at` thì một góp ý chưa được sửa vẫn treo trong poll và mỗi
muse kế tiếp lại đốt tiền gen cùng một lỗi.
