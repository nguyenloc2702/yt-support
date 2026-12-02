"""Sửa kịch bản: rubric, vô hiệu ảnh/clip cũ, giữ lịch sử, dựng lại audio."""
from __future__ import annotations

import json

import pytest
from PIL import Image


@pytest.fixture()
def fast_offline_tts(monkeypatch):
    """TTS offline: dựng audio thật nhưng không gọi mạng."""
    monkeypatch.setenv("VIDEO_OFFLINE_TTS", "1")
    monkeypatch.setenv("VIDEO_OFFLINE_SEARCH", "1")


def _png(path, color=(30, 40, 60), size=(1280, 720)):
    Image.new("RGB", size, color).save(path)
    return path


def _job(client, ingest, make_item_fn, import_payload_factory, wav_file, n=2):
    item_id = make_item_fn("rev")
    payload = import_payload_factory(count=n, duration=8.0 * n, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0 * n))
    assert client.post(f"/api/v1/items/{item_id}/shots/import",
                       headers=ingest, json=payload).status_code == 201
    return item_id


def test_rubric_flags_short_and_mismatch(client, ingest, admin, make_item_fn,
                                        import_payload_factory, wav_file):
    item = _job(client, ingest, make_item_fn, import_payload_factory, wav_file)
    r = client.get(f"/api/v1/todos/{item}/script/rubric", headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert "violations" in body and "blocking" in body


def test_edit_invalidates_keyframe_and_keeps_history(client, ingest, admin,
                                                     make_item_fn, tmp_path,
                                                     import_payload_factory,
                                                     wav_file, store_fixture,
                                                     approve_keyframes):
    item = _job(client, ingest, make_item_fn, import_payload_factory, wav_file)
    approve_keyframes(item)

    # keyframe + clip cũ
    kf = _png(tmp_path / "kf.png")
    with open(kf, "rb") as fh:
        assert client.post(f"/api/v1/todos/{item}/images", headers=ingest,
                           files={"file": ("kf.png", fh, "image/png")},
                           data={"kind": "keyframe", "shot_index": "1"}).status_code == 201
    store_fixture.execute(
        "UPDATE shots SET video_hash='OLDHASH', video_asset_id='ast_old' "
        "WHERE item_id=? AND index_num=1", (item,))

    r = client.patch(f"/api/v1/todos/{item}/shots/1/script", headers=ingest,
                     json={"narration": "A completely rewritten sentence for shot one."})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "keyframe" in body["invalidated"]
    assert body["script_status"] == "pending_review"

    shot = store_fixture.query_one(
        "SELECT keyframe_asset_id, video_hash, superseded_video_hash, script_dirty, "
        "script_status FROM shots WHERE item_id=? AND index_num=1", (item,))
    assert shot["keyframe_asset_id"] is None, "ảnh cũ phải bị vô hiệu"
    assert shot["video_hash"] is None, "clip cũ phải rời khỏi vị trí hiện hành"
    assert shot["superseded_video_hash"] == "OLDHASH", "phải giữ 1 bản lịch sử"
    assert int(shot["script_dirty"]) == 1
    assert shot["script_status"] == "pending_review"


def test_history_keeps_only_latest(client, ingest, admin, make_item_fn,
                                   import_payload_factory, wav_file, store_fixture):
    item = _job(client, ingest, make_item_fn, import_payload_factory, wav_file)
    for old in ("H1", "H2"):
        store_fixture.execute(
            "UPDATE shots SET video_hash=? WHERE item_id=? AND index_num=1", (old, item))
        client.patch(f"/api/v1/todos/{item}/shots/1/script", headers=ingest,
                     json={"narration": f"Rewrite number {old} of this shot."})
    shot = store_fixture.query_one(
        "SELECT superseded_video_hash FROM shots WHERE item_id=? AND index_num=1", (item,))
    assert shot["superseded_video_hash"] == "H2", "chỉ giữ bản gần nhất"


def test_rebuild_refused_while_script_pending(client, ingest, admin, make_item_fn,
                                              import_payload_factory, wav_file):
    item = _job(client, ingest, make_item_fn, import_payload_factory, wav_file)
    client.patch(f"/api/v1/todos/{item}/shots/1/script", headers=ingest,
                 json={"narration": "A rewritten line that is long enough."})
    r = client.post(f"/api/v1/todos/{item}/audio/rebuild", headers=admin, json={})
    assert r.status_code == 409
    assert r.json()["code"] == "script_not_approved"


def test_rebuild_requires_manager(client, ingest, make_item_fn,
                                  import_payload_factory, wav_file):
    item = _job(client, ingest, make_item_fn, import_payload_factory, wav_file)
    r = client.post(f"/api/v1/todos/{item}/audio/rebuild", headers=ingest, json={})
    assert r.status_code == 403


def test_edit_rejects_empty_narration(client, ingest, make_item_fn,
                                      import_payload_factory, wav_file):
    item = _job(client, ingest, make_item_fn, import_payload_factory, wav_file)
    r = client.patch(f"/api/v1/todos/{item}/shots/1/script", headers=ingest,
                     json={"narration": "   "})
    assert r.status_code == 422
    assert r.json()["code"] == "empty_narration"


def test_edit_unknown_shot(client, ingest, make_item_fn, import_payload_factory,
                           wav_file):
    item = _job(client, ingest, make_item_fn, import_payload_factory, wav_file)
    r = client.patch(f"/api/v1/todos/{item}/shots/99/script", headers=ingest,
                     json={"narration": "Nope."})
    assert r.status_code == 404
    assert r.json()["code"] == "unknown_shot"


def test_rebuild_audio_after_approval(client, ingest, admin, make_item_fn,
                                      import_payload_factory, wav_file,
                                      fast_offline_tts, store_fixture):
    """Sửa → duyệt → dựng lại audio: version mới, mốc mới, dirty sạch."""
    item = _job(client, ingest, make_item_fn, import_payload_factory, wav_file)
    before = store_fixture.query_one(
        "SELECT audio_start_sec, audio_end_sec FROM shots WHERE item_id=? AND index_num=1",
        (item,))

    client.patch(f"/api/v1/todos/{item}/shots/1/script", headers=ingest,
                 json={"narration": "This sentence is deliberately much longer than "
                                    "the original one so the rebuilt shot timing changes."})

    # chưa duyệt ⇒ chặn
    assert client.post(f"/api/v1/todos/{item}/audio/rebuild",
                       headers=admin, json={}).status_code == 409

    # duyệt 2 phiếu bằng 2 identity khác nhau
    for hdr in ({"Authorization": "Bearer test-reviewer"},
                {"Authorization": "Bearer test-admin"}):
        r = client.post(f"/api/v1/todos/{item}/shots/1/script-reviews",
                        headers=hdr, json={"verdict": "approve"})
        assert r.status_code in {200, 201}, r.text

    r = client.post(f"/api/v1/todos/{item}/audio/rebuild", headers=admin,
                    json={"force": True})
    assert r.status_code == 202, r.text
    assert r.json()["state"] == "running"

    # chạy nền ⇒ phải hỏi trạng thái cho tới khi xong
    body = {}
    for _ in range(60):
        st = client.get(f"/api/v1/todos/{item}/audio/rebuild/status",
                        headers=admin).json()
        if st.get("state") in {"done", "failed"}:
            body = st
            break
        import time as _t
        _t.sleep(0.2)
    assert body.get("state") == "done", body
    assert body["result"]["audio_version"] >= 2, body
    assert body["result"]["shots_retimed"] >= 1

    after = store_fixture.query_one(
        "SELECT audio_start_sec, audio_end_sec, script_dirty FROM shots "
        "WHERE item_id=? AND index_num=1", (item,))
    assert int(after["script_dirty"]) == 0, "dựng lại xong phải sạch cờ dirty"
    dur_before = before["audio_end_sec"] - before["audio_start_sec"]
    dur_after = after["audio_end_sec"] - after["audio_start_sec"]
    assert abs(dur_after - dur_before) > 0.05, "câu dài hơn phải làm shot dài hơn"


def test_rebuild_audio_after_approval(client, ingest, admin, make_item_fn,
                                      import_payload_factory, wav_file,
                                      fast_offline_tts, store_fixture):
    """Sửa → duyệt → dựng lại audio: version mới, mốc mới, dirty sạch."""
    item = _job(client, ingest, make_item_fn, import_payload_factory, wav_file)
    before = store_fixture.query_one(
        "SELECT audio_start_sec, audio_end_sec FROM shots WHERE item_id=? AND index_num=1",
        (item,))

    client.patch(f"/api/v1/todos/{item}/shots/1/script", headers=ingest,
                 json={"narration": "This sentence is deliberately much longer than "
                                    "the original one so the rebuilt shot timing changes."})

    # chưa duyệt ⇒ chặn
    assert client.post(f"/api/v1/todos/{item}/audio/rebuild",
                       headers=admin, json={}).status_code == 409

    # duyệt 2 phiếu bằng 2 identity khác nhau
    for hdr in ({"Authorization": "Bearer test-reviewer"},
                {"Authorization": "Bearer test-admin"}):
        r = client.post(f"/api/v1/todos/{item}/shots/1/script-reviews",
                        headers=hdr, json={"verdict": "approve"})
        assert r.status_code in {200, 201}, r.text

    r = client.post(f"/api/v1/todos/{item}/audio/rebuild", headers=admin,
                    json={"force": True})
    assert r.status_code == 202, r.text
    assert r.json()["state"] == "running"

    # chạy nền ⇒ phải hỏi trạng thái cho tới khi xong
    body = {}
    for _ in range(60):
        st = client.get(f"/api/v1/todos/{item}/audio/rebuild/status",
                        headers=admin).json()
        if st.get("state") in {"done", "failed"}:
            body = st
            break
        import time as _t
        _t.sleep(0.2)
    assert body.get("state") == "done", body
    assert body["result"]["audio_version"] >= 2, body
    assert body["result"]["shots_retimed"] >= 1

    after = store_fixture.query_one(
        "SELECT audio_start_sec, audio_end_sec, script_dirty FROM shots "
        "WHERE item_id=? AND index_num=1", (item,))
    assert int(after["script_dirty"]) == 0, "dựng lại xong phải sạch cờ dirty"
    dur_before = before["audio_end_sec"] - before["audio_start_sec"]
    dur_after = after["audio_end_sec"] - after["audio_start_sec"]
    assert abs(dur_after - dur_before) > 0.05, "câu dài hơn phải làm shot dài hơn"


def test_rebuild_refused_when_already_running(client, ingest, admin, make_item_fn,
                                              import_payload_factory, wav_file,
                                              fast_offline_tts):
    """Hai lần dựng lại cùng lúc trên một job phải bị chặn."""
    item = _job(client, ingest, make_item_fn, import_payload_factory, wav_file, n=6)
    first = client.post(f"/api/v1/todos/{item}/audio/rebuild", headers=admin,
                        json={"force": True})
    assert first.status_code == 202, first.text
    second = client.post(f"/api/v1/todos/{item}/audio/rebuild", headers=admin,
                         json={"force": True})
    assert second.status_code == 409
    assert second.json()["code"] == "rebuild_in_progress"


def test_rebuild_refused_when_already_running(client, ingest, admin, make_item_fn,
                                              import_payload_factory, wav_file,
                                              fast_offline_tts):
    """Hai lần dựng lại cùng lúc trên một job phải bị chặn."""
    item = _job(client, ingest, make_item_fn, import_payload_factory, wav_file, n=6)
    first = client.post(f"/api/v1/todos/{item}/audio/rebuild", headers=admin,
                        json={"force": True})
    assert first.status_code == 202, first.text
    second = client.post(f"/api/v1/todos/{item}/audio/rebuild", headers=admin,
                         json={"force": True})
    assert second.status_code == 409
    assert second.json()["code"] == "rebuild_in_progress"


def test_banned_term_is_advisory_and_brand_exempt():
    """Tên thương hiệu không bị bắt oan; từ cấm thật chỉ cảnh báo, không chặn."""
    from backend.app import service_script_rubric as rubric

    shot = {"narration": "A perfectly ordinary sentence for this shot.",
            "visual_prompt": "Crayon Capital editorial, 16:9, bold strokes"}
    codes = [v["code"] for v in rubric.lint_shot(shot, planned_dur=2.0)]
    assert "BANNED_TERM" not in codes, "tên thương hiệu không được coi là vi phạm"

    bad = {"narration": "A perfectly ordinary sentence for this shot.",
           "visual_prompt": "soft watercolor look, hand-drawn feel"}
    hits = [v for v in rubric.lint_shot(bad, planned_dur=2.0)
            if v["code"] == "BANNED_TERM"]
    assert hits, "phải bắt được từ cấm thật"
    assert all(h["severity"] == "soft" for h in hits), "chỉ cảnh báo, không chặn"
    assert "BANNED_TERM" not in rubric.HARD_CODES


def test_lowercase_after_period_is_blocking():
    from backend.app import service_script_rubric as rubric
    v = rubric.lint_shot(
        {"narration": "It killed 70 million. about 3 percent of humanity.",
         "visual_prompt": "ok"}, planned_dur=4.0)
    codes = {x["code"]: x["severity"] for x in v}
    assert codes.get("LOWERCASE_START") == "hard"
    assert codes.get("DIGITS_IN_NARRATION") == "soft"


def test_clean_sentence_has_no_new_flags():
    from backend.app import service_script_rubric as rubric
    v = rubric.lint_shot(
        {"narration": "America owes more than forty trillion dollars to its creditors.",
         "visual_prompt": "ok"}, planned_dur=3.0)
    assert [x["code"] for x in v] == []


def test_lowercase_after_period_is_blocking():
    from backend.app import service_script_rubric as rubric
    v = rubric.lint_shot(
        {"narration": "It killed 70 million. about 3 percent of humanity.",
         "visual_prompt": "ok"}, planned_dur=4.0)
    codes = {x["code"]: x["severity"] for x in v}
    assert codes.get("LOWERCASE_START") == "hard"
    assert codes.get("DIGITS_IN_NARRATION") == "soft"


def test_clean_sentence_has_no_new_flags():
    from backend.app import service_script_rubric as rubric
    v = rubric.lint_shot(
        {"narration": "America owes more than forty trillion dollars to its creditors.",
         "visual_prompt": "ok"}, planned_dur=3.0)
    assert [x["code"] for x in v] == []


def test_draft_rubric_check_without_item(client, ingest):
    """Chấm kịch bản nháp trước khi tạo job."""
    r = client.post("/api/v1/script/rubric/check", headers=ingest, json={
        "shots": [
            {"index": 1, "narration": "America owes forty trillion dollars to its creditors.",
             "visual_prompt": "wide shot, cold light", "shot_type": "scene"},
            {"index": 2, "narration": "Too short.",
             "visual_prompt": "x", "shot_type": "scene"},
        ]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["clean"] is False
    # JSON đổi key int thành chuỗi — kiểm theo chuỗi.
    assert "2" in body["violations"]
    codes = [v["code"] for v in body["violations"]["2"]]
    assert "TOO_SHORT" in codes, codes


def test_draft_rubric_check_rejects_empty(client, ingest):
    r = client.post("/api/v1/script/rubric/check", headers=ingest,
                    json={"shots": []})
    assert r.status_code == 422


def test_draft_rubric_clean_script(client, ingest):
    r = client.post("/api/v1/script/rubric/check", headers=ingest, json={
        "shots": [
            {"index": 1,
             "narration": "America owes more than forty trillion dollars to its creditors today.",
             "visual_prompt": "wide shot of the Treasury building at dusk",
             "shot_type": "scene"},
            {"index": 2,
             "narration": "The interest alone costs more than the entire defence budget.",
             "visual_prompt": "stacked coins beside a fighter jet silhouette",
             "shot_type": "scene"},
        ]})
    assert r.status_code == 200
    assert r.json()["blocking"] == 0, r.json()


def test_on_screen_rule_uses_beat_type_not_shot_type():
    """Chuẩn thật: on_screen_text cho beat number/quote/reveal, không theo shot_type."""
    from backend.app import service_script_rubric as rubric
    ok = {"narration": "The figure reached forty trillion dollars last year.",
          "visual_prompt": "ok", "shot_type": "scene", "beat_type": "number",
          "on_screen_text": "$40 TRILLION"}
    assert "ON_SCREEN_RULE" not in [v["code"] for v in rubric.lint_shot(ok, planned_dur=4.0)]

    bad = {"narration": "The figure reached forty trillion dollars last year.",
           "visual_prompt": "ok", "shot_type": "quote", "beat_type": "explain",
           "on_screen_text": "$40 TRILLION"}
    assert "ON_SCREEN_RULE" in [v["code"] for v in rubric.lint_shot(bad, planned_dur=4.0)]


def test_ellipsis_is_not_lowercase_error():
    from backend.app import service_script_rubric as rubric
    shot = {"narration": "Both times... nobody cared at all.",
            "visual_prompt": "ok"}
    assert "LOWERCASE_START" not in [v["code"] for v in rubric.lint_shot(shot, planned_dur=4.0)]


def test_short_shots_skip_wps_check():
    """Shot ngắn bị sai số hệ thống — không được báo lệch nhịp."""
    from backend.app import service_script_rubric as rubric
    shot = {"narration": "It makes tires today.", "visual_prompt": "ok"}
    assert "WPS_MISMATCH" not in [v["code"] for v in rubric.lint_shot(shot, planned_dur=2.3)]


def test_on_screen_rule_skips_when_beat_missing():
    """Job cũ không có beat_type — không đủ dữ kiện để kết luận, phải bỏ qua."""
    from backend.app import service_script_rubric as rubric
    shot = {"narration": "The figure reached forty trillion dollars last year.",
            "visual_prompt": "ok", "shot_type": "scene", "beat_type": None,
            "on_screen_text": "$40 TRILLION"}
    assert "ON_SCREEN_RULE" not in [v["code"] for v in rubric.lint_shot(shot, planned_dur=4.0)]


def test_beat_grouping_does_not_flag_shared_narration():
    """Một beat thoại chạy qua nhiều shot hình khác nhau là thiết kế, không lỗi."""
    from backend.app import service_script_rubric as rubric
    shots = [{"index": i, "narration": "Air was leaking from the Russian side.",
              "visual_prompt": f"visual {i}", "shot_type": "scene",
              "audio_start_sec": i * 2.0, "audio_end_sec": (i + 1) * 2.0}
             for i in range(1, 5)]
    assert rubric.lint_item(shots)["blocking"] == 0


def test_repeated_visual_is_blocking():
    """Cùng một ảnh cho nhiều shot liền kề mới là lỗi."""
    from backend.app import service_script_rubric as rubric
    shots = [{"index": i, "narration": "Air was leaking from the Russian side.",
              "visual_prompt": "identical frame", "shot_type": "scene",
              "audio_start_sec": i * 2.0, "audio_end_sec": (i + 1) * 2.0}
             for i in range(1, 5)]
    r = rubric.lint_item(shots)
    codes = {x["code"] for v in r["violations"].values() for x in v}
    assert "REPEATED_VISUAL" in codes


def test_narration_repeated_in_separate_beats_is_blocking():
    """Câu nói lại ở beat khác (cách quãng) mới là lặp thật."""
    from backend.app import service_script_rubric as rubric
    shots = [
        {"index": 1, "narration": "The brothers were engineers.", "visual_prompt": "a",
         "audio_start_sec": 0, "audio_end_sec": 3},
        {"index": 2, "narration": "They built tires for bicycles.", "visual_prompt": "b",
         "audio_start_sec": 3, "audio_end_sec": 6},
        {"index": 3, "narration": "The brothers were engineers.", "visual_prompt": "c",
         "audio_start_sec": 6, "audio_end_sec": 9},
    ]
    r = rubric.lint_item(shots)
    codes = {x["code"] for v in r["violations"].values() for x in v}
    assert "DUPLICATE_NARRATION" in codes


def test_beat_wps_uses_group_duration():
    """Nhịp đọc tính trên cả beat, không trên một shot 2 giây."""
    from backend.app import service_script_rubric as rubric
    text = "Five astronauts got an order no crew had heard in twenty-seven years."
    shots = [{"index": i, "narration": text, "visual_prompt": f"v{i}",
              "shot_type": "scene", "audio_start_sec": i * 2.5,
              "audio_end_sec": (i + 1) * 2.5} for i in range(4)]
    r = rubric.lint_item(shots)
    codes = {x["code"] for v in r["violations"].values() for x in v}
    assert "WPS_MISMATCH" not in codes


def test_beat_grouping_does_not_flag_shared_narration():
    """Một beat thoại chạy qua nhiều shot hình khác nhau là thiết kế, không lỗi."""
    from backend.app import service_script_rubric as rubric
    shots = [{"index": i, "narration": "Air was leaking from the Russian side.",
              "visual_prompt": f"visual {i}", "shot_type": "scene",
              "audio_start_sec": i * 2.0, "audio_end_sec": (i + 1) * 2.0}
             for i in range(1, 5)]
    assert rubric.lint_item(shots)["blocking"] == 0


def test_repeated_visual_is_blocking():
    """Cùng một ảnh cho nhiều shot liền kề mới là lỗi."""
    from backend.app import service_script_rubric as rubric
    shots = [{"index": i, "narration": "Air was leaking from the Russian side.",
              "visual_prompt": "identical frame", "shot_type": "scene",
              "audio_start_sec": i * 2.0, "audio_end_sec": (i + 1) * 2.0}
             for i in range(1, 5)]
    r = rubric.lint_item(shots)
    codes = {x["code"] for v in r["violations"].values() for x in v}
    assert "REPEATED_VISUAL" in codes


def test_narration_repeated_in_separate_beats_is_blocking():
    """Câu nói lại ở beat khác (cách quãng) mới là lặp thật."""
    from backend.app import service_script_rubric as rubric
    shots = [
        {"index": 1, "narration": "The brothers were engineers.", "visual_prompt": "a",
         "audio_start_sec": 0, "audio_end_sec": 3},
        {"index": 2, "narration": "They built tires for bicycles.", "visual_prompt": "b",
         "audio_start_sec": 3, "audio_end_sec": 6},
        {"index": 3, "narration": "The brothers were engineers.", "visual_prompt": "c",
         "audio_start_sec": 6, "audio_end_sec": 9},
    ]
    r = rubric.lint_item(shots)
    codes = {x["code"] for v in r["violations"].values() for x in v}
    assert "DUPLICATE_NARRATION" in codes


def test_beat_wps_uses_group_duration():
    """Nhịp đọc tính trên cả beat, không trên một shot 2 giây."""
    from backend.app import service_script_rubric as rubric
    text = "Five astronauts got an order no crew had heard in twenty-seven years."
    shots = [{"index": i, "narration": text, "visual_prompt": f"v{i}",
              "shot_type": "scene", "audio_start_sec": i * 2.5,
              "audio_end_sec": (i + 1) * 2.5} for i in range(4)]
    r = rubric.lint_item(shots)
    codes = {x["code"] for v in r["violations"].values() for x in v}
    assert "WPS_MISMATCH" not in codes


def test_visual_rubric_catches_iss_pattern():
    """Mô phỏng job ISS: 57% wide, không static, 2 palette, 0 diagram."""
    from backend.app import service_script_rubric as rubric
    shots = []
    for i in range(1, 41):
        size = "wide establishing shot" if i % 2 else "close detail shot"
        shots.append({
            "index": i, "shot_type": "scene",
            "narration": f"The station reached {420 + i} tonnes in orbit.",
            "visual_prompt": (f"Stylized 3D animated film still, feature render. "
                              f"warm amber palette. {size}. the module. Camera: slow drift left."),
        })
    r = rubric.lint_visual(shots)
    codes = {x["code"] for v in r["violations"].values() for x in v}
    assert "WIDE_OVERUSE" in codes
    assert "NO_STATIC" in codes
    assert "PALETTE_MONOTONE" in codes
    assert "NO_DIAGRAM" in codes
    assert "TEMPLATE_REPEAT" in codes


def test_visual_rubric_passes_varied_prompts():
    from backend.app import service_script_rubric as rubric
    sizes = ["wide establishing shot", "medium shot", "close detail shot",
             "insert shot", "medium shot", "close detail shot",
             "wide establishing shot", "medium shot", "macro detail", "close detail shot"]
    cams = ["static", "slow push-in", "handheld drift", "static", "slow pull-out",
            "rack focus", "static", "slow push-in", "static", "whip pan"]
    pals = ["cool teal palette", "warm amber palette", "cold steel palette",
            "sodium orange palette"]
    shots = []
    for i in range(40):
        shots.append({
            "index": i + 1,
            "shot_type": "diagram" if i % 12 == 0 else "scene",
            "narration": "A sentence about the station and its numbers.",
            "visual_prompt": (f"{pals[i % 4]}. {sizes[i % 10]}. subject {i} "
                              f"with distinct detail. Camera: {cams[i % 10]}."),
        })
    r = rubric.lint_visual(shots)
    assert r["blocking"] == 0, r


def test_visual_score_punishes_iss_pattern():
    """Job ISS: 62% wide, 0 diagram, 0 cutaway, 2 palette → điểm thấp."""
    from backend.app import service_script_rubric as rubric
    shots = []
    for i in range(1, 61):
        shots.append({
            "index": i, "shot_type": "scene",
            "narration": f"The station reached {420 + i} tonnes.",
            "visual_prompt": (f"Stylized 3D animated film still. warm amber palette. "
                              f"wide establishing shot. the module. Camera: slow drift left."),
        })
    r = rubric.score_visual(shots)
    assert r["score"] < 40, r
    assert r["grade"] in {"D", "F"}
    assert any("wide" in f for f in r["fixes"])
    assert any("diagram" in f for f in r["fixes"])


def test_visual_score_rewards_instrument_heavy_prompts():
    """Mô phỏng Exploded Works: dụng cụ, hình cắt, số trên hình, người trong khung."""
    from backend.app import service_script_rubric as rubric
    sizes = ["close detail shot", "medium shot", "insert shot", "close detail shot",
             "wide establishing shot", "medium shot", "close detail shot", "insert shot",
             "medium shot", "close detail shot"]
    cams = ["static", "slow push-in", "handheld drift", "static", "slow pull-out",
            "rack focus", "static", "whip pan", "slow push-in", "static"]
    pals = ["cool teal palette", "warm amber palette", "cold steel palette",
            "sodium orange palette"]
    shots = []
    for i in range(60):
        subject = ("a cutaway of the stator with copper bars in slots, a gauge reads 59.69"
                   if i % 5 == 0 else
                   "an operator in a hard hat checks the sync panel, two lamps lit"
                   if i % 7 == 0 else
                   "a copper bar close detail, machined surface")
        shots.append({
            "index": i + 1,
            "shot_type": "diagram" if i % 6 == 0 else "scene",
            "narration": "The stator holds the field steady at sixty hertz.",
            "on_screen_text": "59.69 Hz" if i % 6 == 0 else "",
            "visual_prompt": f"{pals[i % 4]}. {sizes[i % 10]}. {subject}. Camera: {cams[i % 10]}.",
        })
    r = rubric.score_visual(shots)
    assert r["score"] >= 70, r


def test_shot_direction_meets_standard_quotas():
    """Bộ dựng prompt phải đạt phân bổ chuẩn trên một job 200 shot."""
    from backend.app import service_script_rubric as rubric
    from backend.app import service_shot_direction as sd

    rows = [{"index": i, "narration": "The crew holds the station steady in orbit.",
             "visual_prompt": f"wide establishing shot. the module {i}. Camera: slow drift left.",
             "shot_type": "scene", "on_screen_text": ""} for i in range(1, 201)]
    new = sd.rebuild_prompts(rows, chapters=5)
    shots = [{"index": n["index"], "narration": rows[i]["narration"],
              "visual_prompt": n["visual_prompt"], "shot_type": n["shot_type"],
              "on_screen_text": n["on_screen_text"]} for i, n in enumerate(new)]

    st = rubric.score_visual(shots)["stats"]
    n = st["shots"]
    assert st["wide_ratio"] <= 0.30
    assert st["close_ratio"] >= 0.25
    assert st["static_ratio"] >= 0.15
    assert st["diagram"] / n >= 0.10
    assert st["cutaway"] / n >= 0.08
    assert st["people_ratio"] >= 0.15
    assert st["palettes"] >= 4
    assert rubric.score_visual(shots)["score"] >= 70


def test_shot_direction_keeps_subject_text():
    """Phần mô tả chủ thể phải được giữ, chỉ thay khuôn."""
    from backend.app import service_shot_direction as sd
    rows = [{"index": 1, "narration": "Air was leaking.",
             "visual_prompt": "Stylized render. warm amber palette. close detail shot. "
                              "a gloved hand closes around a hatch wheel. Camera: slow drift left.",
             "shot_type": "scene", "on_screen_text": ""}]
    out = sd.rebuild_prompts(rows)[0]
    assert "hatch wheel" in out["visual_prompt"]
    assert "Stylized render" not in out["visual_prompt"]


def test_shot_direction_meets_standard_quotas():
    """Bộ dựng prompt phải đạt phân bổ chuẩn trên một job 200 shot."""
    from backend.app import service_script_rubric as rubric
    from backend.app import service_shot_direction as sd

    rows = [{"index": i, "narration": "The crew holds the station steady in orbit.",
             "visual_prompt": f"wide establishing shot. the module {i}. Camera: slow drift left.",
             "shot_type": "scene", "on_screen_text": ""} for i in range(1, 201)]
    new = sd.rebuild_prompts(rows, chapters=5)
    shots = [{"index": n["index"], "narration": rows[i]["narration"],
              "visual_prompt": n["visual_prompt"], "shot_type": n["shot_type"],
              "on_screen_text": n["on_screen_text"]} for i, n in enumerate(new)]

    st = rubric.score_visual(shots)["stats"]
    n = st["shots"]
    assert st["wide_ratio"] <= 0.30
    assert st["close_ratio"] >= 0.25
    assert st["static_ratio"] >= 0.15
    assert st["diagram"] / n >= 0.10
    assert st["cutaway"] / n >= 0.08
    assert st["people_ratio"] >= 0.15
    assert st["palettes"] >= 4
    assert rubric.score_visual(shots)["score"] >= 70


def test_shot_direction_keeps_subject_text():
    """Phần mô tả chủ thể phải được giữ, chỉ thay khuôn."""
    from backend.app import service_shot_direction as sd
    rows = [{"index": 1, "narration": "Air was leaking.",
             "visual_prompt": "Stylized render. warm amber palette. close detail shot. "
                              "a gloved hand closes around a hatch wheel. Camera: slow drift left.",
             "shot_type": "scene", "on_screen_text": ""}]
    out = sd.rebuild_prompts(rows)[0]
    assert "hatch wheel" in out["visual_prompt"]
    assert "Stylized render" not in out["visual_prompt"]


def test_shot_direction_never_puts_bare_face_in_vacuum():
    """Ngoài tàu/chân không: người phải có mũ kín, kể cả shot không rơi quota người."""
    from backend.app import service_shot_direction as sd

    rows = [
        {"index": 2, "narration": "Two cosmonauts cut through a bracket in a vacuum.",
         "visual_prompt": "medium shot. the Russian segment exterior, long and pale. Camera: static.",
         "shot_type": "scene", "on_screen_text": ""},
        {"index": 20, "narration": "It sent one twin to space; the other stayed on the ground.",
         "visual_prompt": "wide establishing shot. two identical figures standing apart, "
                          "one on green ground, one in orbit. Camera: static.",
         "shot_type": "scene", "on_screen_text": ""},
    ]
    out = sd.rebuild_prompts(rows)
    for n in out:
        p = n["visual_prompt"].lower()
        assert "helmet" in p and "visor" in p, p
        assert "suit" in p, p
    # Người trên mặt đất không được đội mũ: chỉ người trên quỹ đạo được gắn mũ.
    assert "the figure on the ground does not" in out[1]["visual_prompt"].lower()


def test_shot_direction_does_not_force_people_into_object_shots():
    """Bình nhiên liệu / số tiền / bóng đêm không được gắn cái vai người vô nghĩa."""
    from backend.app import service_shot_direction as sd

    rows = [
        {"index": 1, "narration": "Pushing it up takes more than twice the fuel.",
         "visual_prompt": "medium shot. a fuel tank, huge, frosted, venting white. Camera: static.",
         "shot_type": "scene", "on_screen_text": ""},
        {"index": 2, "narration": "Two stacks of coins, one huge, one tiny.",
         "visual_prompt": "medium shot. two stacks of coins on dark ground. Camera: static.",
         "shot_type": "scene", "on_screen_text": ""},
    ]
    for n in sd.rebuild_prompts(rows):
        assert "figure" not in n["visual_prompt"].lower(), n["visual_prompt"]
        assert "crew member" not in n["visual_prompt"].lower(), n["visual_prompt"]


def test_shot_direction_forbids_helmet_inside_pressurized_cabin():
    """Người trong module kín thì KHÔNG đội mũ — chèn mũ vào đây cũng là sai."""
    from backend.app import service_shot_direction as sd

    rows = [{"index": 8, "narration": "Seven people are living up there in the station.",
             "visual_prompt": "medium shot. the module interior, racks of equipment. Camera: static.",
             "shot_type": "scene", "on_screen_text": ""}]
    p = sd.rebuild_prompts(rows)[0]["visual_prompt"].lower()
    assert "not wearing a helmet" in p, p
    assert "sealed eva suit" not in p, p


def test_shot_direction_glove_in_museum_is_not_a_person():
    """Một chiếc găng trong tủ bảo tàng là đồ vật, không phải người cần mũ."""
    from backend.app import service_shot_direction as sd

    rows = [{"index": 39, "narration": "The Smithsonian will get a glove. A patch. A tool.",
             "visual_prompt": "close detail shot. a museum case, one worn glove on a stand. Camera: static.",
             "shot_type": "scene", "on_screen_text": ""}]
    p = sd.rebuild_prompts(rows)[0]["visual_prompt"].lower()
    assert "helmet" not in p, p
    assert "figure" not in p, p


def test_shot_direction_rebuild_is_idempotent():
    """Apply rebuild hai lần không được nhân đôi prefix mũ / cutaway."""
    from backend.app import service_shot_direction as sd

    def _rows(prompt: str):
        return [{"index": i + 1,
                 "narration": "Two cosmonauts cut through a bracket in a vacuum.",
                 "visual_prompt": prompt if i == 1 else "medium shot. a hatch wheel. Camera: static.",
                 "shot_type": "scene", "on_screen_text": ""} for i in range(2)]

    first = sd.rebuild_prompts(_rows("medium shot. the Russian segment exterior. "
                                     "Camera: static."))[1]["visual_prompt"]
    again = sd.rebuild_prompts(_rows(first))[1]["visual_prompt"]
    assert again == first, (first, again)
    assert first.lower().count("helmet and visor clearly closed") == 1


def test_shot_direction_strips_broken_placeholder_fragment():
    """Rác 'exploded view of very , subject small in frame' phải bị bỏ."""
    from backend.app import service_shot_direction as sd

    rows = [{"index": 7, "narration": "The station is one hundred metres across.",
             "visual_prompt": "close detail shot. exploded view of very , subject small in frame. "
                              "Earth's limb at sunrise, the station a bright speck crossing. "
                              "Camera: slow drift left.",
             "shot_type": "scene", "on_screen_text": ""}]
    p = sd.rebuild_prompts(rows)[0]["visual_prompt"].lower()
    assert "of very" not in p
    assert "earth's limb at sunrise" in p


def test_shot_direction_strips_legacy_half_figure_template():
    """Prompt cũ chứa cụm 'figure half in frame' phải được làm sạch khi rebuild."""
    from backend.app import service_shot_direction as sd

    rows = [{"index": 1, "narration": "The crew checks the hatch.",
             "visual_prompt": "medium shot. a figure half in frame — shoulders and hands only — "
                              "the hatch wheel, brass, worn. Camera: static.",
             "shot_type": "scene", "on_screen_text": ""}]
    p = sd.rebuild_prompts(rows)[0]["visual_prompt"].lower()
    assert "shoulders and hands only" not in p
    assert "hatch wheel" in p


def test_direction_rebuild_can_reset_stale_keyframes(
        client, ingest, make_item_fn, import_payload_factory, wav_file, store_fixture):
    """Đổi prompt cả batch mà giữ ảnh cũ thì muse vẫn gen clip từ ảnh sai."""
    item = make_item_fn("dir-reset-kf")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item}/shots/import",
                       headers=ingest, json=payload).status_code == 201
    store_fixture.execute(
        "UPDATE shots SET keyframe_status='approved', keyframe_round=1, "
        "keyframe_hash='oldhash' WHERE item_id=?", (item,))
    r = client.post(f"/api/v1/todos/{item}/shots/direction/rebuild",
                    headers=ingest,
                    json={"apply": True, "reset_keyframes": True})
    assert r.status_code == 200, r.text
    assert r.json()["keyframes_invalidated"] == 1
    row = store_fixture.query(
        "SELECT keyframe_status, keyframe_round, keyframe_hash FROM shots "
        "WHERE item_id=?", (item,))[0]
    assert row["keyframe_status"] is None
    assert row["keyframe_hash"] is None


def test_board_treats_closed_keyframe_gate_as_done_not_review(
        client, ingest, make_item_fn, import_payload_factory, wav_file, store_fixture):
    """Đủ 1 approve thì cổng đóng — không được giao review mãi (bug shot 1/13)."""
    from backend.app.service_board import BoardService
    from backend.app.service_items import ItemService

    item = make_item_fn("kf-gate-closed")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item}/shots/import",
                       headers=ingest, json=payload).status_code == 201
    store_fixture.execute(
        "UPDATE shots SET keyframe_status='pending_review', keyframe_round=1, "
        "keyframe_hash='h' WHERE item_id=?", (item,))
    store_fixture.execute(
        "INSERT INTO keyframe_reviews (id, item_id, shot_index, keyframe_round, "
        "keyframe_hash, reviewer, verdict, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (f"kf-{item}", item, 1, 1, "h", "muse-other", "approve", 1.0))
    board = BoardService(store_fixture, ItemService(store_fixture))
    shot = {"index_num": 1, "keyframe_status": "pending_review",
            "keyframe_round": 1, "keyframe_asset_id": "a"}
    assert board._keyframe_gate_closed(item, shot) is True


def test_character_sheet_payload_names_the_character(client, ingest, admin,
                                                     make_item_fn,
                                                     import_payload_factory,
                                                     wav_file, store_fixture,
                                                     approve_keyframes):
    """needs_character_sheet phải nói rõ vẽ AI — nếu không 54 muse vẽ cùng một người."""
    from backend.app.service_board import BoardService
    from backend.app.service_items import ItemService

    item = make_item_fn("cast-payload")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item}/shots/import",
                       headers=ingest, json=payload).status_code == 201
    store_fixture.execute(
        "UPDATE shots SET character_ids='[\"commander\"]' WHERE item_id=?", (item,))

    client.put(f"/api/v1/todos/{item}/cast", headers=admin, json={
        "characters": [{"name": "commander", "role": "main",
                        "brief": "man in his fifties, grey hair, blue flight suit"}]})
    client.post(f"/api/v1/todos/{item}/cast/lock", headers=admin)

    board = BoardService(store_fixture, ItemService(store_fixture))
    res = board.next_shot(item, "muse-1")
    assert res["reason"] == "needs_character_sheet", res["reason"]
    to_draw = res["shot"].get("characters_to_draw") or []
    assert [c["name"] for c in to_draw] == ["commander"]
    assert "flight suit" in to_draw[0]["brief"]


def test_dispatch_payload_carries_style_block(client, ingest, admin, make_item_fn,
                                              import_payload_factory, wav_file,
                                              store_fixture):
    """Việc vẽ phải kèm style — thiếu style thì muse vẽ sai phong cách."""
    from backend.app.service_board import BoardService
    from backend.app.service_items import ItemService

    item = make_item_fn("style-payload")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item}/shots/import",
                       headers=ingest, json=payload).status_code == 201
    store_fixture.execute(
        "UPDATE shots SET character_ids='[\"commander\"]' WHERE item_id=?", (item,))
    client.put(f"/api/v1/todos/{item}/cast", headers=admin, json={
        "characters": [{"name": "commander", "role": "main", "brief": "grey hair"}]})
    client.post(f"/api/v1/todos/{item}/cast/lock", headers=admin)

    res = BoardService(store_fixture, ItemService(store_fixture)).next_shot(item, "muse-9")
    style = res["shot"].get("style_block") or ""
    assert "NOT 2D illustration" in style, style[:80]
    assert len(style) > 200


def test_style_endpoint_serves_verified_block(client, ingest):
    r = client.get("/api/v1/style", headers=ingest)
    assert r.status_code == 200
    body = r.json()
    assert body["style_block"]
    assert "NOT 2D illustration" in body["style_block"]


def test_dispatch_payload_carries_style_block(client, ingest, admin, make_item_fn,
                                              import_payload_factory, wav_file,
                                              store_fixture):
    """Việc vẽ phải kèm style — thiếu style thì muse vẽ sai phong cách."""
    from backend.app.service_board import BoardService
    from backend.app.service_items import ItemService

    item = make_item_fn("style-payload")
    payload = import_payload_factory(count=1, duration=8.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(8.0))
    assert client.post(f"/api/v1/items/{item}/shots/import",
                       headers=ingest, json=payload).status_code == 201
    store_fixture.execute(
        "UPDATE shots SET character_ids='[\"commander\"]' WHERE item_id=?", (item,))
    client.put(f"/api/v1/todos/{item}/cast", headers=admin, json={
        "characters": [{"name": "commander", "role": "main", "brief": "grey hair"}]})
    client.post(f"/api/v1/todos/{item}/cast/lock", headers=admin)

    res = BoardService(store_fixture, ItemService(store_fixture)).next_shot(item, "muse-9")
    style = res["shot"].get("style_block") or ""
    assert "NOT 2D illustration" in style, style[:80]
    assert len(style) > 200


def test_style_endpoint_serves_verified_block(client, ingest):
    r = client.get("/api/v1/style", headers=ingest)
    assert r.status_code == 200
    body = r.json()
    assert body["style_block"]
    assert "NOT 2D illustration" in body["style_block"]
