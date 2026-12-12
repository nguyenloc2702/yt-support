"""promote_to_pipeline_v2 phải idempotent: hỏng giữa đường thì retry là RESUME.

Kịch bản lỗi thật: bible/lock raise SAU khi item+shots đã tạo, khiến job.item_id
vẫn NULL và lần promote sau tạo item thứ hai trùng nội dung.
"""
from __future__ import annotations

import json
import time

import pytest

from backend.app import service_script_factory as sf
from backend.app import service_show_bible as show_bible
from backend.app.store import SQLiteStore


@pytest.fixture()
def store(tmp_path):
    st = SQLiteStore(tmp_path / "promote.db")
    sf.ensure(st)
    show_bible.ensure(st)
    return st


N_SHOTS = 6


def _script(n=N_SHOTS):
    shots = [
        {
            "index": i,
            "chapter_id": "ch_1" if i <= 3 else "ch_2",
            "shot_type": "scene",
            "narration": f"Narration line number {i} about the ISS.",
            "duration_sec": 12.0,
        }
        for i in range(1, n + 1)
    ]
    return {
        "title": "ISS Death Date",
        "era_anchor": "2024-2030 Low Earth Orbit",
        "cast_archetypes": ["matte 3D astronauts"],
        "chapters": [
            {"chapter_id": "ch_1", "title": "The Paradox", "shot_from": 1, "shot_to": 3,
             "palette": "deep void blue + amber"},
            {"chapter_id": "ch_2", "title": "Re-entry Physics", "shot_from": 4, "shot_to": n,
             "palette": "plasma orange"},
        ],
        "visual_rules": {},
        "shots": shots,
    }


def _ready_job(store, jid="sfj_test"):
    t = time.time()
    store.execute(
        "INSERT INTO script_factory_jobs "
        "(id,proposal_id,title,style_profile,language,target_seconds,stage,"
        "script_json,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (jid, "prop_test", "ISS Death Date", "3d_exploded", "en", 720,
         "ready_for_production", json.dumps(_script()), t, t),
    )
    return jid


def test_promote_heals_after_lock_failure(store, monkeypatch):
    jid = _ready_job(store)

    calls = {"n": 0}
    orig_lock = show_bible.lock

    def flaky_lock(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("lock boom")
        return orig_lock(*args, **kwargs)

    monkeypatch.setattr(show_bible, "lock", flaky_lock)

    with pytest.raises(RuntimeError):
        sf.promote_to_pipeline_v2(store, jid)

    row = store.query_one("SELECT item_id, stage FROM script_factory_jobs WHERE id=?", (jid,))
    assert row["item_id"], "item_id phải được giữ chỗ trước khi tạo item"
    assert row["stage"] == "ready_for_production"
    assert store.query_one("SELECT COUNT(*) c FROM items")["c"] == 1
    assert store.query_one("SELECT COUNT(*) c FROM shots")["c"] == N_SHOTS

    first_item = row["item_id"]

    out = sf.promote_to_pipeline_v2(store, jid)
    assert out["item_id"] == first_item
    assert out["stage"] == "promoted"
    assert store.query_one("SELECT COUNT(*) c FROM items")["c"] == 1
    assert store.query_one("SELECT COUNT(*) c FROM shots")["c"] == N_SHOTS
    assert show_bible.get(store, first_item)["locked"] is True

    # Gọi lần 3 trên job đã promote: trả đúng item cũ, không tạo gì.
    again = sf.promote_to_pipeline_v2(store, jid)
    assert again["item_id"] == first_item
    assert store.query_one("SELECT COUNT(*) c FROM items")["c"] == 1
    assert store.query_one("SELECT COUNT(*) c FROM shots")["c"] == N_SHOTS


def test_promote_leaves_job_dispatchable_but_not_enabled(store):
    """Item phải ở 'todo' (dispatcher bỏ qua 'draft') và hàng đợi phải TẮT.

    Thiếu 'todo' thì job promote xong vẫn không bao giờ được giao việc; bật
    sẵn thì nó chen vào FIFO và giành muse với job đang chạy.
    """
    jid = _ready_job(store, "sfj_queue")
    out = sf.promote_to_pipeline_v2(store, jid)
    item_id = out["item_id"]

    item = store.query_one("SELECT status FROM items WHERE id=?", (item_id,))
    assert item["status"] == "todo"

    q = store.query_one(
        "SELECT enabled, finished_at FROM production_queue WHERE item_id=?", (item_id,)
    )
    assert q is not None, "phải có chỗ trong hàng đợi để owner bật"
    assert int(q["enabled"]) == 0
    assert q["finished_at"] is None

