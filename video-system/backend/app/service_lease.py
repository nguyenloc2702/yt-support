"""Lease claim: cấp MỘT lần, poll lại KHÔNG gia hạn.

Vì sao phải có module này: cả sáu chỗ cấp claim trong hệ (gen, review, keyframe,
prompt, script, factory job, signal) đều dùng CAS với điều kiện
`OR <x>_claimed_by = ?` — nghĩa là **chính người đang giữ luôn thắng lại**, và
mỗi lần thắng lại ghi `<x>_claim_lease_until = now + lease`. Agent poll 20
giây/lần thì lease bị đẩy ra vô hạn.

Đo trên prod 2026-12-13: `muse-01` giữ `sig_6d3816cd4e5a`, `muse-05` giữ
`sig_0075a1d4cd53`; mỗi lần gọi `GET /api/v1/work/next` lại +30 phút. Hai việc
đó bị ghim vĩnh viễn và hai con đó không bao giờ nhận được việc mới — chúng
lặp lại đúng một việc mãi, tưởng là "vừa nhận việc mới".

Hợp đồng: lease để chống hai con giẫm chân nhau, **không** phải để gia hạn bằng
cách hỏi lại. Muốn giữ lâu hơn thì phải có endpoint gia hạn tường minh (chưa
có), không lợi dụng vòng poll.
"""
from __future__ import annotations

# Bảng + cặp cột được phép. Danh sách trắng vì tên bảng/cột đi thẳng vào SQL —
# nhận chuỗi từ ngoài là mở đường injection, dù hiện tại mọi call site đều là
# hằng số trong code.
_ALLOWED: set[tuple[str, str, str]] = {
    ("shots", "claimed_by", "claim_lease_until"),
    ("shots", "review_claimed_by", "review_claim_lease_until"),
    ("shots", "keyframe_claimed_by", "keyframe_claim_lease_until"),
    ("shots", "prompt_claimed_by", "prompt_claim_lease_until"),
    ("shots", "script_claimed_by", "script_claim_lease_until"),
    ("script_factory_jobs", "claimed_by", "claim_lease_until"),
    ("topic_signals", "claimed_by", "claim_lease_until"),
    ("shadow_prompt_tasks", "claimed_by", "claim_lease_until"),
}


def held_lease(store, table: str, row_id, by_col: str, until_col: str,
               caller: str, now_ts: float) -> float | None:
    """Lease `caller` đang giữ còn sống trên row này — hoặc None.

    Trả về con số lease CŨ, không phải lease mới: call site dùng nó để trả lại
    y nguyên hạn cũ, nhờ vậy agent vẫn resume được việc đang làm mà đồng hồ
    không chạy lại từ đầu.

    Đọc rồi mới quyết (hai bước, không nguyên tử) là chấp nhận được: cùng một
    identity chỉ được chạy một worker — hai process cùng mã đã bị cấm từ trước
    vì chúng tự chấm bài nhau (403 self_judge) và cùng giữ claim của nhau
    (xem `deploy/muse-fleet.sh`).
    """
    key = (table, by_col, until_col)
    if key not in _ALLOWED:
        raise ValueError(f"claim không nằm trong danh sách trắng: {key}")
    row = store.query_one(
        f"SELECT {by_col} AS holder, {until_col} AS until FROM {table} WHERE id=?",
        (row_id,),
    )
    if not row or row["holder"] != caller:
        return None
    until = row["until"]
    if until is None or float(until) <= now_ts:
        return None
    return float(until)
