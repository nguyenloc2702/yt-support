"""Đặt `pipeline_version=2` phải chạy được — đây là cửa vào LUẬT MỚI.

`set_item_pipeline_version(store, item_id, 2)` là bước bắt buộc để một job rời
luật cũ: `_approve_clip` chỉ tự chốt `board_status='green'` khi
`pipeline_version >= 2`, và prompt authoring chỉ khởi tạo `needs_draft` khi
cũng điều kiện đó.

Bug gốc: hàm này đọc `cur.rowcount` trong khi `Store.execute` trả về `int`
(rowcount) chứ không phải cursor ⇒ `AttributeError: 'int' object has no
attribute 'rowcount'` ⇒ endpoint `POST /todos/{id}/pipeline-version` trả 500
với **mọi** lần gọi. Trên prod 2026-12-14 job ISS v9 pilot dính đúng lỗi này.

Vì không có test nào cho hàm, lỗi sống sót qua nhiều lần deploy. Test dưới đây
gọi thẳng hàm và kiểm cả tác dụng phụ lên `shots.prompt_status`.
"""
from __future__ import annotations

import time
import uuid

import pytest

from backend.app import service_prompt_authoring as pa


def _shot(store, item_id, index):
    store.execute(
        "INSERT INTO shots (id, item_id, index_num, narration, status,"
        " created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
        (f"sh_{uuid.uuid4().hex[:8]}", item_id, index, "n",
         "pending", time.time(), time.time()),
    )


@pytest.fixture()
def item(make_item_fn, store_fixture):
    item_id = make_item_fn("pipeline-v2")
    yield item_id
    store_fixture.execute("DELETE FROM shots WHERE item_id=?", (item_id,))


def test_setting_v2_does_not_raise_and_updates_the_item(item, store_fixture):
    _shot(store_fixture, item, 1)
    _shot(store_fixture, item, 2)

    out = pa.set_item_pipeline_version(store_fixture, item, 2)

    assert out["pipeline_version"] == 2
    assert isinstance(out["initialized_shots"], int), (
        "`initialized_shots` phải là int — bản cũ trả về cursor rồi nổ ở .rowcount"
    )
    assert out["initialized_shots"] == 2

    row = store_fixture.query_one(
        "SELECT pipeline_version FROM items WHERE id=?", (item,))
    assert int(row["pipeline_version"]) == 2


def test_setting_v2_puts_shots_into_needs_draft(item, store_fixture):
    _shot(store_fixture, item, 1)

    pa.set_item_pipeline_version(store_fixture, item, 2)

    row = store_fixture.query_one(
        "SELECT prompt_status FROM shots WHERE item_id=?", (item,))
    assert row["prompt_status"] == "needs_draft", (
        "shot phải vào hàng chờ viết prompt, nếu không prompt authoring "
        "không bao giờ phát việc"
    )


def test_setting_v1_is_allowed_and_initialises_nothing(item, store_fixture):
    _shot(store_fixture, item, 1)

    out = pa.set_item_pipeline_version(store_fixture, item, 1)

    assert out["pipeline_version"] == 1
    assert out["initialized_shots"] == 0
    row = store_fixture.query_one(
        "SELECT prompt_status FROM shots WHERE item_id=?", (item,))
    assert row["prompt_status"] in (None, "")


def test_invalid_version_is_rejected(item, store_fixture):
    with pytest.raises(pa.PromptAuthoringError) as e:
        pa.set_item_pipeline_version(store_fixture, item, 3)
    assert e.value.code == "invalid_pipeline_version"
