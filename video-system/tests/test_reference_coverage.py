"""A shot must see the reference images of the group that covers it.

`reference_image_collector` groups ~5 shots and writes the images on the FIRST
shot of the group only, flagging the rest via `covered_shot_indexes`. Filtering
purely on `shot_index = ?` made 4 of every 5 shots blind — 45/82 shots of a real
item — and produced 41 "Missing must_show" hard-fails.
"""
from __future__ import annotations

import time

import pytest

from backend.app import service_contract as contract


def _img(store, item_id, seq, shot_index, covered=None):
    with store.transaction() as conn:
        conn.execute(
            "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,name,"
            "image_asset_id,filename,covered_shot_indexes,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (f"img_{item_id}_{seq}", item_id, "reference", seq, shot_index,
             f"ref_{seq}.jpg", f"ast_{seq}", f"ref_{seq}.jpg", covered,
             time.time(), time.time()),
        )


@pytest.fixture()
def ref_item(store_fixture, make_item_fn):
    item = make_item_fn(title="ref coverage")
    # group of shots 1..5, image recorded on shot 1 only
    _img(store_fixture, item, 1, 1, covered="[1,2,3,4,5]")
    # a second, single-shot reference on shot 11
    _img(store_fixture, item, 2, 11)
    return store_fixture, item


@pytest.mark.parametrize("shot", [1, 2, 3, 4, 5])
def test_every_covered_shot_sees_the_group_reference(ref_item, shot):
    store, item = ref_item
    refs = contract.references_for_shot(store, item, shot)
    assert [r["seq_num"] for r in refs] == [1], f"shot {shot} is blind to its group"


def test_coverage_does_not_leak_across_groups(ref_item):
    """`LIKE '%1%'` would make shot 1 match 10/11/21 — membership must be exact."""
    store, item = ref_item
    assert [r["seq_num"] for r in contract.references_for_shot(store, item, 10)] == []
    assert [r["seq_num"] for r in contract.references_for_shot(store, item, 11)] == [2]
    assert [r["seq_num"] for r in contract.references_for_shot(store, item, 21)] == []


def test_reference_metadata_survives_the_filter(ref_item):
    store, item = ref_item
    ref = contract.references_for_shot(store, item, 3)[0]
    assert ref["label"] == "ref 1"
    assert ref["seq_num"] == 1
