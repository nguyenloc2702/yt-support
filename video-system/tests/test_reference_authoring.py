"""Ảnh thật chỉ có giá trị khi nó có MÔ TẢ HÌNH KHỐI.

Ba lỗ hổng được khoá ở đây:

1. Bộ thu ảnh chỉ biết tiêu đề kết quả tìm kiếm ("Five Air Russian
   Twenty-five"). Ghi thẳng tiêu đề vào `note` thì `_split_facts` biến nó
   thành mệnh đề bắt buộc, lệnh gen không bao giờ nhắc tới, và shot vướng
   `no_fact_in_command` — task chấm KHÔNG được tạo, im lặng. Nên tiêu đề phải
   mang dấu `[unverified]` và KHÔNG sinh mệnh đề.
2. Không có đường sửa `note` sau khi nộp: cách duy nhất để sửa một mệnh đề sai
   là xoá ảnh rồi thu lại, tức là vứt đi đúng tấm ảnh đúng chủ thể.
3. Đổi `note` là đổi thang chấm, nhưng `_auto_gate_keyframe` dùng lại task
   đang mở khi bytes ảnh không đổi — nếu không void, judge chấm theo thang cũ.
4. Câu tìm dùng chung cho mọi group: group sau search lại đúng chuỗi đó, nhận
   lại đúng ứng viên cũ, tất cả `rejected_dup` theo phash — chỉ group đầu có ảnh.
"""
from __future__ import annotations

import io
import time

import pytest

from backend.app import service_blind_gate as bg
from backend.app import service_contract as contract
from backend.app import service_todos as todos_mod
from backend.app.pipeline_en import reference_image_collector as ric
from backend.app.store import SQLiteStore

PIL = pytest.importorskip("PIL.Image")


# --------------------------------------------------------------------------- #
# note = tiêu đề tìm kiếm KHÔNG phải sự thật
# --------------------------------------------------------------------------- #

def test_unverified_note_yields_no_facts():
    """Tiêu đề kết quả tìm kiếm không được thành `must_show`."""
    assert contract._split_facts(
        "[unverified] Five Air Russian Twenty-five (via wikimedia)") == []


def test_unverified_marker_is_case_insensitive():
    assert contract._split_facts("[UNVERIFIED] Su-25 close-up") == []


def test_authored_note_still_splits():
    """Bỏ dấu thì mô tả hình khối phải quay lại bình thường."""
    facts = contract._split_facts(
        "Crew Dragon docked at ISS: blunt truncated cone capsule; "
        "four petal-shaped solar panels; matte white thermal blanket")
    assert len(facts) >= 3
    assert any("truncated cone" in f for f in facts)


# --------------------------------------------------------------------------- #
# hợp đồng: ảnh chưa viết mô tả thì CHẶN, và chặn có lý do đọc được
# --------------------------------------------------------------------------- #

@pytest.fixture()
def store(tmp_path):
    return SQLiteStore(tmp_path / "refauth.db")


def _seed_item(store, prompt: str, notes: list[str]) -> None:
    now = time.time()
    store.execute(
        "INSERT INTO items (id,title,type,status,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?)",
        ("itm_ref", "ISS", "video", "active", now, now),
    )
    store.execute(
        "INSERT INTO shots (id,item_id,index_num,shot_type,narration,visual_prompt,"
        "status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        ("sh_1", "itm_ref", 1, "wide", "Five astronauts look out.",
         prompt, "active", now, now),
    )
    for seq, note in enumerate(notes, start=1):
        store.execute(
            "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,name,"
            "image_asset_id,filename,sha256,covered_shot_indexes,note,"
            "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (f"img_{seq}", "itm_ref", "reference", seq, 1, f"ref{seq}.png",
             f"asset_{seq}", f"ref{seq}.png", f"sha_{seq}", "[1]", note, now, now),
        )


def test_unverified_reference_blocks_contract_with_actionable_code(store):
    """Ảnh có thật nhưng note là tiêu đề → `no_facts`, và nói rõ phải làm gì."""
    _seed_item(store, "reference photo, cupola window, wide shot",
               ["[unverified] Five Air Russian Twenty-five (via wikimedia)"])
    ct = contract.build(store, "itm_ref", 1)

    assert ct["valid"] is False
    assert "no_facts" in ct["blocking_codes"]
    detail = " ".join(v["detail"] for v in ct["violations"] if v["blocking"])
    assert "[unverified]" in detail
    assert "PATCH" in detail


def test_authored_note_clears_no_facts(store):
    """Viết lại note thành mô tả hình khối thì chặn phải biến mất."""
    _seed_item(store, "reference photo, cupola window, wide shot",
               ["cupola window frame; circular glass panes; matte white walls"])
    ct = contract.build(store, "itm_ref", 1)

    assert "no_facts" not in ct["blocking_codes"]
    assert ct["must_show"], "note đã viết lại thì phải có mệnh đề để chấm"


# --------------------------------------------------------------------------- #
# PATCH note: sửa được, và void phiếu cũ
# --------------------------------------------------------------------------- #

class _StubItems:
    def __init__(self):
        self.events = []

    def get(self, item_id):
        return {"id": item_id, "status": "active"}

    def event(self, item_id, shot_id, kind, actor, payload):
        self.events.append((kind, payload))


def _service(store):
    svc = todos_mod.TodoService.__new__(todos_mod.TodoService)
    svc.store = store
    svc.items = _StubItems()
    return svc


def _keyframe(store, seq: int, shot_index: int) -> None:
    """Task chấm keyframe luôn ứng với một ảnh keyframe có thật trên đĩa."""
    now = time.time()
    store.execute(
        "INSERT OR IGNORE INTO todo_images (id,item_id,kind,seq_num,shot_index,name,"
        "image_asset_id,filename,sha256,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (f"kf_{seq}", "itm_ref", "keyframe", seq, shot_index, f"kf{seq}.png",
         f"kfa_{seq}", f"kf{seq}.png", f"kfsha_{seq}", now, now),
    )


def _open_task(store, task_id: str, kind: str, seq: int) -> None:
    bg._ensure(store)
    store.execute(
        "INSERT INTO blind_gate_tasks (task_id,item_id,artifact_kind,artifact_seq,"
        "narration,must_show_json,must_not_show_json,rubric,need_judges,status,"
        "created_at,threshold) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (task_id, "itm_ref", kind, seq, "n", "[]", "[]", "r", 3, "open",
         time.time(), 92),
    )


def test_patch_note_rewrites_must_show_and_voids_open_tasks(store):
    _seed_item(store, "reference photo, cupola window, wide shot",
               ["[unverified] Five Air Russian Twenty-five (via wikimedia)"])
    store.execute("INSERT INTO todo_videos (id,item_id,seq_num,video_asset_id,"
                  "duration_sec,covered_shot_indexes,created_at,updated_at) "
                  "VALUES (?,?,?,?,?,?,?,?)",
                  ("v1", "itm_ref", 7, "a7", 3.0, "[1]",
                   time.time(), time.time()))
    _keyframe(store, 1, 1)
    _open_task(store, "bgt_kf", "keyframe", 1)
    _open_task(store, "bgt_clip", "clip", 7)

    out = _service(store).update_image_meta(
        "itm_ref", 1, kind="reference",
        note="cupola window frame; circular glass panes; matte white walls",
    )

    assert out["voided_gate_tasks"] == 2
    row = store.query_one(
        "SELECT note FROM todo_images WHERE item_id=? AND kind='reference' "
        "AND seq_num=1", ("itm_ref",))
    assert "cupola" in row["note"]
    ct = contract.build(store, "itm_ref", 1)
    assert "no_facts" not in ct["blocking_codes"]
    assert ct["must_show"]


def test_patch_note_does_not_void_unrelated_shots(store):
    """Task của shot khác không được chết oan vì một ảnh của shot này."""
    _seed_item(store, "reference photo, cupola window", ["[unverified] x"])
    store.execute(
        "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,name,"
        "image_asset_id,filename,sha256,covered_shot_indexes,note,"
        "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("img_other", "itm_ref", "reference", 9, 4, "o.png", "a9", "o.png",
         "s9", "[4]", "unrelated", time.time(), time.time()),
    )
    _keyframe(store, 1, 1)
    _keyframe(store, 4, 4)
    _open_task(store, "bgt_shot1", "keyframe", 1)
    _open_task(store, "bgt_shot4", "keyframe", 4)

    out = _service(store).update_image_meta(
        "itm_ref", 1, kind="reference", note="circular glass panes; white walls")

    assert out["voided_gate_tasks"] == 1
    left = store.query_one(
        "SELECT status FROM blind_gate_tasks WHERE task_id='bgt_shot4'")
    assert left["status"] == "open"


def test_patch_rejects_empty_body(store):
    _seed_item(store, "p", ["[unverified] x"])
    with pytest.raises(ValueError):
        _service(store).update_image_meta("itm_ref", 1, kind="reference")


# --------------------------------------------------------------------------- #
# câu tìm dùng chung: mỗi group vẫn phải nhận ảnh KHÁC nhau
# --------------------------------------------------------------------------- #

def _png(seed: int, width: int = 1100, height: int = 700) -> bytes:
    import random

    rnd = random.Random(seed)
    img = PIL.new("RGB", (width, height))
    img.putdata([(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256))
                 for _ in range(width * height)])
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_shared_query_distributes_distinct_photos_across_groups(monkeypatch):
    """Một câu tìm cho 2 group → 2 ảnh khác nhau, không phải 1 ảnh + 1 miss."""
    pool = [
        {"license": "CC0", "source_url": f"http://x/{i}.png", "title": f"ISS {i}",
         "source_engine": "wikimedia", "author": "NASA"}
        for i in range(6)
    ]
    calls: list[tuple[str, str]] = []

    def fake_search(engine, query, limit=6, timeout=12.0):
        calls.append((engine, query))
        return pool

    monkeypatch.setattr(ric, "search_source", fake_search)
    monkeypatch.setattr(ric, "_fetch_bytes",
                        lambda url, timeout=12.0: _png(int(url.rsplit("/", 1)[1][:-4])))
    monkeypatch.setattr(ric, "_is_allowed_license", lambda _t: True)
    monkeypatch.setattr(ric, "_normalise_engines", lambda _e: ["wikimedia"])

    shots = [{"index": i, "shot_type": "wide", "narration": f"shot {i}",
              "visual_prompt": "a wide shot"} for i in range(1, 6)]
    shots += [{"index": i, "shot_type": "detail", "narration": f"shot {i}",
               "visual_prompt": "a detail"} for i in range(6, 11)]

    out = ric.collect_references_for_shots(
        shots=shots, out_dir=__import__("pathlib").Path("."),
        target_count=8, engines=["wikimedia"], query="International Space Station",
    )

    assert len(calls) == 1, f"câu tìm chung chỉ được search MỘT lần, thực tế: {calls}"
    assert calls[0][1] == "International Space Station"
    covered = {tuple(r["covered_shot_indexes"]) for r in out["refs"]}
    assert len(out["refs"]) >= 2
    assert len(covered) >= 2, "cả hai group phải có ảnh riêng"
    # Không group nào bị đói vì phash trùng.
    assert out["stats"]["rejected_dup"] == 0
