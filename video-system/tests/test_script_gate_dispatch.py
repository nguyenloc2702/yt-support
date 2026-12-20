"""Tests — cổng duyệt script ở tầng dispatch & assembly gate.

Phạm vi (chỉ hai file được sở hữu):
- `next_shot` thêm bucket `script_pending` (sau `red_regen`, trước `empty_ready`).
- `agent_inbox` phơi `script_pending_shots` / `script_pending_counts`.
- `check_assemble_gate` chặn `assemble_blocked_script` khi job bật gate.

Nguyên tắc:
- Setup bằng API thật (items → shots/import → videos) như test board khác.
- Lật cờ `script_gate_enabled` / `script_status` bằng `store_fixture.execute`.
- Store dùng chung cả session nên mọi assert phải scope theo item của test.
"""
from __future__ import annotations

import pytest


# --------------------------------------------------------------------------
# fixtures / helpers
# --------------------------------------------------------------------------
@pytest.fixture()
def make_job(client, ingest, wav_file, make_item_fn, import_payload_factory):
    """Tạo item + import `count` shot đủ info (prompt + narration + audio)."""
    def _make(count: int = 2, title: str = "script-gate") -> str:
        item_id = make_item_fn(title)
        payload = import_payload_factory(count=count, duration=8.0 * count, seg=8.0)
        payload["audio"]["file_path"] = str(wav_file(8.0 * count))
        r = client.post(
            f"/api/v1/items/{item_id}/shots/import", headers=ingest, json=payload
        )
        assert r.status_code == 201, r.text
        return item_id
    return _make


def _set_gate(store, item_id: str, enabled: bool) -> None:
    store.execute(
        "UPDATE items SET script_gate_enabled=? WHERE id=?",
        (1 if enabled else 0, item_id),
    )


def _set_script_status(store, item_id: str, status: str | None, index: int | None = None) -> None:
    if index is None:
        store.execute(
            "UPDATE shots SET script_status=? WHERE item_id=?", (status, item_id)
        )
    else:
        store.execute(
            "UPDATE shots SET script_status=? WHERE item_id=? AND index_num=?",
            (status, item_id, index),
        )


def _next(client, admin, item_id: str) -> dict:
    r = client.get(f"/api/v1/todos/{item_id}/shots/next", headers=admin)
    assert r.status_code == 200, r.text
    return r.json()


# --------------------------------------------------------------------------
# 1 — gate tắt: hành vi cũ y nguyên (regression guard)
# --------------------------------------------------------------------------
def test_gate_off_script_null_still_empty_ready(client, admin, store_fixture,
                                                make_job, approve_keyframes):
    item = make_job(count=2)
    approve_keyframes(item)  # cổng keyframe: ảnh phải duyệt trước khi gen
    # mặc định script_gate_enabled=0, script_status=NULL
    body = _next(client, admin, item)
    assert body["reason"] == "empty_ready"
    assert body["shot"] is not None
    assert body["shot"]["index"] == 1


# --------------------------------------------------------------------------
# 2 — gate bật, script NULL ⇒ script_pending, không phải empty_ready
# --------------------------------------------------------------------------
def test_gate_on_script_null_is_script_pending(client, admin, store_fixture, make_job):
    item = make_job(count=2)
    _set_gate(store_fixture, item, True)

    first = _next(client, admin, item)
    assert first["reason"] == "script_pending"
    assert first["shot"]["index"] == 1

    # Gọi lại: vẫn là việc duyệt script, KHÔNG rơi xuống empty_ready.
    second = _next(client, admin, item)
    assert second["reason"] == "script_pending"
    assert second["reason"] != "empty_ready"
    assert second["shot"]["index"] == 1


# --------------------------------------------------------------------------
# 3 — gate bật, script approved ⇒ empty_ready
# --------------------------------------------------------------------------
def test_gate_on_script_approved_is_empty_ready(client, admin, store_fixture,
                                                make_job, approve_keyframes):
    item = make_job(count=2)
    approve_keyframes(item)
    _set_gate(store_fixture, item, True)
    _set_script_status(store_fixture, item, "approved")

    body = _next(client, admin, item)
    assert body["reason"] == "empty_ready"
    assert body["shot"]["index"] == 1


# --------------------------------------------------------------------------
# 4 — gate bật nhưng thiếu prompt/narration ⇒ missing_info thắng script_pending
# --------------------------------------------------------------------------
def test_gate_on_missing_info_wins_over_script_pending(
        client, admin, store_fixture, make_job):
    item = make_job(count=1)
    _set_gate(store_fixture, item, True)
    store_fixture.execute(
        "UPDATE shots SET visual_prompt='' WHERE item_id=? AND index_num=1", (item,)
    )

    body = _next(client, admin, item)
    assert body["reason"] == "missing_info"
    assert body["reason"] != "script_pending"


# --------------------------------------------------------------------------
# 5 — inbox phơi script_pending_* và giữ nguyên key cũ
# --------------------------------------------------------------------------
def test_inbox_exposes_script_pending_and_keeps_old_keys(
        client, admin, store_fixture, make_job):
    item = make_job(count=2)
    _set_gate(store_fixture, item, True)

    inbox = client.get("/api/v1/agent/inbox", headers=admin).json()
    for key in ("caller", "red_regen_shots", "red_unclaimed",
                "waiting_review_shots", "empty_ready_shots", "reviewable_counts"):
        assert key in inbox, f"inbox làm rơi key cũ: {key}"
    assert "script_pending_shots" in inbox
    assert "script_pending_counts" in inbox

    scoped = [s for s in inbox["script_pending_shots"] if s["item_id"] == item]
    assert len(scoped) == 2
    assert {s["index"] for s in scoped} == {1, 2}
    assert inbox["script_pending_counts"].get(item) == 2

    # Shot chưa duyệt không được lọt vào empty_ready của item này.
    assert [s for s in inbox["empty_ready_shots"] if s["item_id"] == item] == []


# --------------------------------------------------------------------------
# 6 — assembly gate: gate bật + shot chưa duyệt ⇒ 409 assemble_blocked_script
# --------------------------------------------------------------------------
def test_assemble_gate_blocks_script_pending(client, admin, store_fixture, make_job):
    from backend.app.main import board
    from backend.app.service_board import BoardError

    item = make_job(count=2)
    _set_gate(store_fixture, item, True)

    with pytest.raises(BoardError) as ei:
        board.check_assemble_gate(item)
    err = ei.value
    assert err.status_code == 409
    assert err.code == "assemble_blocked_script"
    assert "1" in err.message and "2" in err.message

    # Gate tắt ⇒ không còn lỗi script (job không có video nên qua các cổng khác).
    _set_gate(store_fixture, item, False)
    board.check_assemble_gate(item)


# --------------------------------------------------------------------------
# 7 — assembly gate: gate bật + mọi shot approved ⇒ qua cổng script
# --------------------------------------------------------------------------
def test_assemble_gate_passes_when_all_scripts_approved(
        client, admin, store_fixture, make_job):
    from backend.app.main import board

    item = make_job(count=3)
    _set_gate(store_fixture, item, True)
    _set_script_status(store_fixture, item, "approved")

    # Không raise = qua cổng script (và các cổng cũ vì chưa có video).
    board.check_assemble_gate(item)


# --------------------------------------------------------------------------
# 5b — inbox + GET shot phải kèm endpoint/policy chấm script (muse đọc inbox
#      như muse-02 20/12 mới biết POST vào đâu và phải gửi score + góp ý)
# --------------------------------------------------------------------------
def test_inbox_and_get_shot_carry_script_review_endpoint_and_policy(
        client, admin, store_fixture, make_job):
    item = make_job(count=2)
    _set_gate(store_fixture, item, True)
    store_fixture.execute(
        "UPDATE items SET script_approvals_required=5, script_feedback_required=1 WHERE id=?",
        (item,),
    )

    inbox = client.get("/api/v1/agent/inbox", headers=admin).json()
    scoped = [s for s in inbox["script_pending_shots"] if s["item_id"] == item]
    assert len(scoped) == 2
    for s in scoped:
        assert s["script_review_endpoint"] == (
            f"/api/v1/todos/{item}/shots/{s['index']}/script-reviews"
        )
        assert s["script_edit_endpoint"] == f"/api/v1/todos/{item}/shots/{s['index']}/script"
        assert s["script_review_policy"] == {
            "approvals_required": 5, "feedback_required": True,
        }
        assert "score" in s["script_review_instruction"]
        assert "5 phiếu" in s["script_review_instruction"]

    one = client.get(f"/api/v1/todos/{item}/shots/1", headers=admin)
    assert one.status_code == 200, one.text
    body = one.json()
    assert body["script_review_endpoint"] == f"/api/v1/todos/{item}/shots/1/script-reviews"
    assert body["script_review_policy"]["approvals_required"] == 5
