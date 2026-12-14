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

    raw = random.Random(seed).randbytes(width * height * 3)
    img = PIL.frombytes("RGB", (width, height), raw)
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


def _pool(n: int, prefix: str) -> list[dict]:
    return [
        {"license": "CC0", "source_url": f"http://x/{prefix}_{i}.png",
         "title": f"{prefix} {i}", "source_engine": "e", "author": "NASA"}
        for i in range(n)
    ]


def test_a_second_engine_is_still_asked_when_the_first_fills_its_share(monkeypatch):
    """Engine đầu lấy đủ phần của nó KHÔNG được cắt ngang engine sau.

    `take_cap` từng là cả hạn mức của group lẫn phần của từng engine: group lấy
    đủ từ engine 1 rồi `break` khỏi vòng engine, nên kho ảnh thứ hai, thứ ba
    không bao giờ được hỏi và ảnh chỉ còn từ một nguồn.
    """
    pools = {"e1": _pool(2, "a"), "e2": _pool(6, "b")}
    called: list[str] = []

    def fake_search(engine, query, limit=6, timeout=12.0):
        called.append(engine)
        return list(pools[engine])

    monkeypatch.setattr(ric, "search_source", fake_search)
    monkeypatch.setattr(ric, "_fetch_bytes",
                        lambda url, timeout=12.0: _png(hash(url) % 9973))
    monkeypatch.setattr(ric, "_is_allowed_license", lambda _t: True)
    monkeypatch.setattr(ric, "_normalise_engines", lambda _e: ["e1", "e2"])

    shots = [{"index": i, "shot_type": "wide", "narration": "ISS cupola",
              "visual_prompt": "wide"} for i in range(1, 11)]
    out = ric.collect_references_for_shots(
        shots=shots, out_dir=__import__("pathlib").Path("."),
        target_count=8, engines=["e1", "e2"], query="International Space Station")

    assert "e2" in called, f"engine thứ hai không được hỏi: {called}"
    assert out["stats"]["sources"].get("e2", 0) > 0


def test_share_is_counted_per_query_not_across_unrelated_groups(monkeypatch):
    """Chia phần theo số group DÙNG CÙNG câu tìm, không theo tổng số group.

    `groups_left` đếm cả những group có câu tìm khác, nên một câu tìm chỉ dùng
    cho 2 group vẫn bị chia cho 4 — kho ảnh còn thừa mà không ai lấy.
    """
    def fake_search(engine, query, limit=6, timeout=12.0):
        return _pool(6, query.replace(" ", "_")[:18])

    monkeypatch.setattr(ric, "search_source", fake_search)
    monkeypatch.setattr(ric, "_fetch_bytes",
                        lambda url, timeout=12.0: _png(hash(url) % 9973))
    monkeypatch.setattr(ric, "_is_allowed_license", lambda _t: True)
    monkeypatch.setattr(ric, "_normalise_engines", lambda _e: ["e1"])

    shots = []
    for i in range(1, 6):
        shots.append({"index": i, "shot_type": "wide", "narration": "BYD battery factory",
                      "visual_prompt": "wide"})
    for i in range(6, 11):
        shots.append({"index": i, "shot_type": "wide", "narration": "BYD battery factory",
                      "visual_prompt": "wide"})
    for i in range(11, 13):
        shots.append({"index": i, "shot_type": "detail", "narration": "Zephyr turbine blade",
                      "visual_prompt": "detail"})
    for i in range(13, 15):
        shots.append({"index": i, "shot_type": "closeup", "narration": "Quantum reactor core",
                      "visual_prompt": "closeup"})

    out = ric.collect_references_for_shots(
        shots=shots, out_dir=__import__("pathlib").Path("."),
        target_count=16, engines=["e1"])

    per_group: dict[int, int] = {}
    for r in out["refs"]:
        key = r["covered_shot_indexes"][0]
        per_group[key] = per_group.get(key, 0) + 1
    # Group 1 và 2 dùng chung câu tìm, pool 6 → mỗi group được 3, không phải 1.
    assert per_group.get(1, 0) >= 2 and per_group.get(6, 0) >= 2, per_group
    # Group có câu tìm riêng (pool 6) phải lấy được gần hết hạn mức 4.
    assert per_group.get(11, 0) >= 3, per_group


# --------------------------------------------------------------------------- #
# audit follow-ups: keyframe mồ côi, kind bị lạc, người viết nhận tiêu đề
# --------------------------------------------------------------------------- #

def test_keyframe_task_without_image_row_is_still_voided(store):
    """Task chấm của keyframe mồ côi vẫn phải chết khi thang chấm đổi."""
    _seed_item(store, "p", ["[unverified] x"])
    store.execute(
        "UPDATE todo_images SET covered_shot_indexes='[3]', shot_index=3 "
        "WHERE item_id='itm_ref' AND kind='reference'")
    _open_task(store, "bgt_orphan", "keyframe", 3)  # không có hàng todo_images

    out = _service(store).update_image_meta(
        "itm_ref", 1, kind="reference", note="circular glass panes; white walls")

    assert out["voided_gate_tasks"] == 1
    row = store.query_one(
        "SELECT status FROM blind_gate_tasks WHERE task_id='bgt_orphan'")
    assert row["status"] == "void"


def test_board_references_show_unverified_title_separately(store):
    """Người viết nhận `facts=None` + tiêu đề riêng, không nhận tiêu đề làm sự thật."""
    from backend.app.service_board import BoardService

    _seed_item(store, "p", ["[unverified] iss071e581990 (via nasa)"])
    board = BoardService(store, items=None)

    refs = board._references_for_shot("itm_ref", 1)

    assert len(refs) == 1
    assert refs[0]["facts"] is None
    assert "iss071e581990" in refs[0]["unverified_title"]


def test_board_references_follow_the_group(store):
    """Ảnh gắn vào shot ĐẦU nhóm phải hiện cho cả shot 3 trong nhóm."""
    from backend.app.service_board import BoardService

    _seed_item(store, "p", ["cupola window frame; circular glass panes"])
    store.execute(
        "UPDATE todo_images SET covered_shot_indexes='[1,2,3,4,5]' "
        "WHERE item_id='itm_ref' AND kind='reference'")
    board = BoardService(store, items=None)

    assert len(board._references_for_shot("itm_ref", 3)) == 1
    assert board._references_for_shot("itm_ref", 3)[0]["facts"]


def test_patch_route_refuses_non_reference_kind(client, admin):
    """`kind=keyframe` không được mượn đường này để sửa `shot_index` của keyframe."""
    r = client.patch(
        "/api/v1/todos/itm_any/images/1?kind=keyframe",
        headers=admin,
        json={"note": "x"},
    )
    assert r.status_code == 422


def test_collecting_a_second_batch_does_not_overwrite_the_first(store, monkeypatch):
    """Thu đợt hai phải đánh số tiếp — seq 1..N cũ sẽ bị ghi đè và mất ảnh."""
    _seed_item(store, "p", ["[unverified] x"])
    # Đợt một đã có 2 ảnh (seq 1, 2).
    store.execute(
        "INSERT INTO todo_images (id,item_id,kind,seq_num,shot_index,name,"
        "image_asset_id,filename,sha256,covered_shot_indexes,note,"
        "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("img_2", "itm_ref", "reference", 2, 1, "old2.png", "a2", "old2.png",
         "s2", "[1]", "old", time.time(), time.time()),
    )
    captured: dict = {}

    def fake_collect(**kwargs):
        captured.update(kwargs)
        return {"refs": [], "misses": [], "stats": {}}

    from backend.app.pipeline_en import reference_image_collector as ric2
    monkeypatch.setenv("VIDEO_REFERENCE_COLLECT_ENABLED", "1")
    monkeypatch.setattr(ric2, "collect_references_for_shots", fake_collect)

    _service(store).collect_script_references(
        "itm_ref", count=5, force=True, query="ISS interior")

    assert captured["start_seq"] == 3


def test_red_shot_without_holder_is_open_to_everyone(store):
    """Clip bị loại khi không ai giữ claim → mở cho mọi muse, không kẹt chờ chủ."""
    from backend.app import service_blind_gate as bg2

    try:
        store.execute("ALTER TABLE items ADD COLUMN pipeline_version INTEGER DEFAULT 1")
    except Exception:
        pass
    bg2._ensure(store)
    now = time.time()
    store.execute(
        "INSERT INTO items (id,title,type,status,pipeline_version,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?)",
        ("itm_red", "ISS", "video", "active", 2, now, now))
    store.execute(
        "INSERT INTO shots (id,item_id,index_num,shot_type,narration,visual_prompt,"
        "status,board_status,claimed_by,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        ("sh_red", "itm_red", 1, "wide", "n", "p", "active", "generated", None, now, now))

    store.execute(
        "INSERT INTO todo_videos (id,item_id,seq_num,video_asset_id,duration_sec,"
        "covered_shot_indexes,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
        ("v_red", "itm_red", 1, "a1", 3.0, "[1]", now, now))
    row = {"task_id": "bgt_red", "item_id": "itm_red", "artifact_kind": "clip",
           "artifact_seq": 1, "final_verdict": "fail"}
    bg2._reject_clip(store, row)

    shot = store.query_one("SELECT board_status, red_open FROM shots WHERE id='sh_red'")
    assert shot["board_status"] == "red"
    assert int(shot["red_open"]) == 1


def test_red_shot_with_holder_keeps_owner_priority(store):
    """Còn người giữ claim thì vẫn ưu tiên chủ shot, không mở ào cho mọi người."""
    from backend.app import service_blind_gate as bg2

    try:
        store.execute("ALTER TABLE items ADD COLUMN pipeline_version INTEGER DEFAULT 1")
    except Exception:
        pass
    bg2._ensure(store)
    now = time.time()
    store.execute(
        "INSERT INTO items (id,title,type,status,pipeline_version,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?)",
        ("itm_red2", "ISS", "video", "active", 2, now, now))
    store.execute(
        "INSERT INTO shots (id,item_id,index_num,shot_type,narration,visual_prompt,"
        "status,board_status,claimed_by,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        ("sh_red2", "itm_red2", 1, "wide", "n", "p", "active", "generated", "muse-01", now, now))

    store.execute(
        "INSERT INTO todo_videos (id,item_id,seq_num,video_asset_id,duration_sec,"
        "covered_shot_indexes,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
        ("v_red2", "itm_red2", 1, "a1", 3.0, "[1]", now, now))
    row = {"task_id": "bgt_red2", "item_id": "itm_red2", "artifact_kind": "clip",
           "artifact_seq": 1, "final_verdict": "fail"}
    bg2._reject_clip(store, row)

    shot = store.query_one("SELECT board_status, red_open FROM shots WHERE id='sh_red2'")
    assert shot["board_status"] == "red"
    assert int(shot["red_open"]) == 0
