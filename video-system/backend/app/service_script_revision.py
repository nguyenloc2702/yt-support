"""Sửa kịch bản và dựng lại audio cho đúng chuẩn hệ thống.

Luồng owner chốt: **sửa → duyệt (2 phiếu) → dựng lại audio → mới đi tiếp**.

Hai điều module này phải bảo đảm, vì cả hai đều từng sai:

1. **Sửa chữ thì ảnh và clip cũ hết hiệu lực.** Ảnh keyframe và clip được vẽ
   cho câu CŨ; giữ chúng lại là ráp ra video lệch tiếng. Clip cũ được giữ
   **một bản gần nhất** làm lịch sử (`superseded_video_*`), không xoá.
2. **Audio dựng lại phải đúng chuẩn**, không phải chỉ retime file cũ. Dựng lại
   bằng đúng pipeline `synthesize_en_todo_package` (rate -14%, gộp cụm 16 từ,
   strip_commas, pause 0.24/0.26/2.20 từ `audio_config.yaml`), tạo **version
   mới** để còn quay lại bản cũ.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any

from . import service_script_rubric as rubric
from .config import AUDIO_CONFIG
from .store import Store, now

# Khi độ dài shot đổi quá ngưỡng này, clip cũ chắc chắn sai thời lượng.
DUR_CHANGE_TOLERANCE_SEC = 0.15

_EDITABLE = ("narration", "visual_prompt", "on_screen_text", "shot_type")


class RevisionError(Exception):
    def __init__(self, status_code: int, message: str, code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def _shot(store: Store, item_id: str, index: int) -> dict:
    row = store.query_one(
        "SELECT * FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
        (item_id, int(index)))
    if row is None:
        raise RevisionError(404, f"Không có shot #{index} trong job này.", "unknown_shot")
    return dict(row)


def _has_active_claim(store: Store, item_id: str) -> bool:
    t = now()
    row = store.query_one(
        "SELECT COUNT(*) AS n FROM shots WHERE item_id=? AND status != 'superseded' "
        "AND ((claim_lease_until IS NOT NULL AND claim_lease_until > ?) "
        "OR (keyframe_claim_lease_until IS NOT NULL AND keyframe_claim_lease_until > ?))",
        (item_id, t, t))
    return bool(row and int(row["n"] or 0) > 0)


def _invalidate_shot(conn, shot: dict, *, reason: str) -> None:
    """Vô hiệu ảnh + clip của một shot, giữ 1 bản clip cũ làm lịch sử."""
    vid_hash = shot.get("video_hash")
    vid_asset = shot.get("video_asset_id")
    conn.execute(
        "UPDATE shots SET keyframe_asset_id=NULL, keyframe_hash=NULL, "
        "keyframe_status=NULL, keyframe_character_hashes=NULL, keyframe_reference_ids=NULL, "
        "keyframe_uploaded_by=NULL, keyframe_claimed_by=NULL, keyframe_claim_lease_until=NULL, "
        "video_hash=NULL, video_asset_id=NULL, agent_checked=0, "
        "superseded_video_hash=COALESCE(?, superseded_video_hash), "
        "superseded_video_asset_id=COALESCE(?, superseded_video_asset_id), "
        "superseded_at=CASE WHEN ? IS NOT NULL THEN ? ELSE superseded_at END, "
        "held_reason=NULL, held_detail=NULL, "
        "status=CASE WHEN status IN ('approved','exported','completed') THEN 'pending' "
        "ELSE status END, updated_at=? "
        "WHERE id=?",
        (vid_hash, vid_asset, vid_hash, now(), now(), shot["id"]))
    conn.execute("UPDATE keyframe_reviews SET stale=1 WHERE item_id=? AND shot_index=?",
                 (shot["item_id"], shot["index_num"]))
    conn.execute("UPDATE shot_reviews SET stale=1 WHERE item_id=? AND shot_index=?",
                 (shot["item_id"], shot["index_num"]))


def edit_shot(store: Store, item_id: str, index: int, patch: dict,
              actor: str) -> dict[str, Any]:
    """Sửa câu chữ / prompt của một shot. Trả kèm vi phạm rubric."""
    shot = _shot(store, item_id, index)
    if not isinstance(patch, dict) or not any(k in patch for k in _EDITABLE):
        raise RevisionError(422, "Cần ít nhất một trong: " + ", ".join(_EDITABLE),
                            "empty_patch")

    changes: dict[str, Any] = {}
    for key in _EDITABLE:
        if key not in patch or patch[key] is None:
            continue
        val = str(patch[key]).strip()
        if key == "narration" and not val:
            raise RevisionError(422, "narration không được rỗng.", "empty_narration")
        if val != str(shot.get(key) or "").strip():
            changes[key] = val
    if not changes:
        return {"shot": {"index": shot["index_num"]},
                "changed": [], "rubric": rubric.lint_shot(shot),
                "invalidated": [], "message": "Không có gì thay đổi."}

    narr_changed = "narration" in changes
    new_narr = changes.get("narration", shot.get("narration") or "")
    new_visual = changes.get("visual_prompt", shot.get("visual_prompt") or "")
    start = float(shot.get("audio_start_sec") or 0.0)
    end = float(shot.get("audio_end_sec") or 0.0)
    planned = end - start if end > start else None

    after = {**shot, "narration": new_narr, "visual_prompt": new_visual,
             "on_screen_text": changes.get("on_screen_text", shot.get("on_screen_text")),
             "shot_type": changes.get("shot_type", shot.get("shot_type"))}
    violations = rubric.lint_shot(after, planned_dur=planned)

    invalidated: list[str] = []
    with store.transaction() as conn:
        sets = ", ".join(f"{k}=?" for k in changes)
        params = list(changes.values()) + [now(), shot["id"]]
        conn.execute(f"UPDATE shots SET {sets}, updated_at=? WHERE id=?", params)

        if narr_changed:
            # Câu chữ đổi ⇒ ảnh và clip cũ vẽ cho câu cũ ⇒ vô hiệu.
            _invalidate_shot(conn, shot, reason="narration_changed")
            invalidated = ["keyframe", "clip", "keyframe_reviews", "clip_reviews"]
            conn.execute(
                "UPDATE shots SET narration_hash=?, script_status='pending_review', "
                "script_dirty=1, script_revision=COALESCE(script_revision,0)+1, "
                "script_claimed_by=NULL, script_claim_lease_until=NULL, updated_at=? "
                "WHERE id=?",
                (rubric.narration_hash(new_narr), now(), shot["id"]))
            # Sửa chữ LUÔN kéo theo duyệt lại, nên cổng duyệt phải bật — nếu
            # không, shot nằm ở pending_review mà không endpoint nào nhận phiếu,
            # và `apply_audio` cũng từ chối ⇒ job kẹt vĩnh viễn.
            conn.execute(
                "UPDATE items SET script_gate_enabled=1, updated_at=? "
                "WHERE id=? AND COALESCE(script_gate_enabled,0)=0",
                (now(), item_id))
        elif "visual_prompt" in changes:
            # Prompt hình đổi ⇒ ảnh cũ không còn mô tả đúng ⇒ vô hiệu ảnh,
            # nhưng clip đã gen từ ảnh đó cũng sai theo ⇒ vô hiệu luôn.
            _invalidate_shot(conn, shot, reason="visual_changed")
            invalidated = ["keyframe", "clip"]

    return {
        "shot": {"index": shot["index_num"], "status": "pending_review" if narr_changed
                 else shot.get("status")},
        "changed": sorted(changes),
        "rubric": violations,
        "blocking": sum(1 for v in violations if v["severity"] == "hard"),
        "invalidated": invalidated,
        "script_status": "pending_review" if narr_changed else shot.get("script_status"),
        "message": ("Câu chữ đã đổi — cần 2 phiếu duyệt rồi mới dựng lại audio."
                    if narr_changed else "Đã cập nhật."),
    }


def apply_audio(store: Store, item_id: str, *, actor: str,
                voice: str | None = None, bgm_enabled: bool | None = None,
                force: bool = False) -> dict[str, Any]:
    """Dựng lại toàn bộ audio từ câu chữ hiện tại, đúng chuẩn trong config."""
    item = store.query_one("SELECT * FROM items WHERE id=?", (item_id,))
    if item is None or item.get("status") == "deleted":
        raise RevisionError(404, "Không có job này.", "unknown_item")
    if str(item.get("status")) == "assembling":
        raise RevisionError(409, "Job đang ráp — không dựng lại audio lúc này.",
                            "job_assembling")
    if not force and _has_active_claim(store, item_id):
        raise RevisionError(
            409, "Đang có muse giữ shot của job này. Chờ lease hết hoặc dùng "
                 "force=true (sẽ làm hỏng việc đang làm của muse).",
            "active_claims")

    shots = store.query(
        "SELECT * FROM shots WHERE item_id=? AND status != 'superseded' "
        "ORDER BY index_num ASC", (item_id,))
    if not shots:
        raise RevisionError(422, "Job chưa có shot nào.", "no_shots")

    pending = [int(s["index_num"]) for s in shots
               if (s.get("script_status") or "") == "pending_review"]
    if pending and not force:
        raise RevisionError(
            409, f"Shot {pending[:8]} chưa duyệt kịch bản xong. Phải duyệt trước "
                 "khi dựng lại audio — nếu không thì sửa mà không ai xem.",
            "script_not_approved")

    old_dur = {int(s["index_num"]): (float(s["audio_end_sec"] or 0)
                                     - float(s["audio_start_sec"] or 0))
               for s in shots}

    from .config import data_dir
    from .pipeline_en.audio_generator_en import synthesize_en_todo_package

    out_dir = data_dir() / "objects" / item_id / "todo"
    payload = [{
        "index": int(s["index_num"]),
        "shot_type": s["shot_type"],
        "narration": s["narration"],
        "visual_prompt": s["visual_prompt"],
        "on_screen_text": s.get("on_screen_text"),
        "on_screen_type": s.get("on_screen_type"),
        "beat_type": s.get("beat_type"),
        "voice": s.get("voice"),
    } for s in shots]

    bgm = (bool(int(item.get("bgm_enabled") or 0)) if bgm_enabled is None else bgm_enabled)
    pkg = synthesize_en_todo_package(
        shots=payload, out_dir=out_dir, bgm_enabled=bgm,
        voice=voice or (AUDIO_CONFIG.get("tts_en", {}) or {}).get("default_voice"),
    )

    new_shots = pkg["shots"]
    new_dur_total = float(pkg["audio_duration_sec"])
    t = now()
    invalidated: list[int] = []

    with store.transaction() as conn:
        for s in new_shots:
            idx = int(s["index"])
            dur = float(s["audio_end_sec"]) - float(s["audio_start_sec"])
            conn.execute(
                "UPDATE shots SET audio_start_sec=?, audio_end_sec=?, script_dirty=0, "
                "updated_at=? WHERE item_id=? AND index_num=?",
                (s["audio_start_sec"], s["audio_end_sec"], t, item_id, idx))
            if abs(dur - old_dur.get(idx, dur)) > DUR_CHANGE_TOLERANCE_SEC:
                row = store.query_one(
                    "SELECT * FROM shots WHERE item_id=? AND index_num=?", (item_id, idx))
                if row:
                    _invalidate_shot(conn, dict(row), reason="duration_changed")
                    invalidated.append(idx)

        # Version mới, không ghi đè — để còn quay lại bản cũ.
        prev = store.query_one(
            "SELECT COALESCE(MAX(version),0) AS v FROM audios WHERE item_id=?", (item_id,))
        next_ver = int((prev or {}).get("v") or 0) + 1
        audio_row = store.query_one(
            "SELECT audio_asset_id, hash FROM audios WHERE item_id=? "
            "ORDER BY version DESC LIMIT 1", (item_id,))
        conn.execute(
            "INSERT INTO audios (id,item_id,version,kind,audio_asset_id,duration_sec,"
            "voice_id,hash,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (f"aud_{item_id[-6:]}_{next_ver}", item_id, next_ver, "master",
             (audio_row or {}).get("audio_asset_id"), new_dur_total,
             pkg.get("voice"), pkg.get("audio_sha256") or "", t))
        conn.execute("UPDATE items SET audio_duration_sec=?, updated_at=? WHERE id=?",
                     (new_dur_total, t, item_id))

    try:
        from .service_items import ItemService
        ItemService(store).event(item_id, None, "todo.audio_rebuilt", actor, {
            "audio_duration_sec": new_dur_total,
            "audio_version": next_ver,
            "shots_retimed": len(new_shots),
            "invalidated_by_duration": invalidated,
        })
    except Exception:  # noqa: BLE001 — ghi event hỏng không được làm hỏng việc chính
        pass

    return {
        "item_id": item_id,
        "audio_version": next_ver,
        "audio_duration_sec": round(new_dur_total, 3),
        "shots_retimed": len(new_shots),
        "invalidated_by_duration": invalidated,
        "message": "Đã dựng lại audio theo câu chữ hiện tại.",
    }


# --- Chạy nền -------------------------------------------------------------
# Dựng lại audio cho job 385 shot là hàng trăm lời gọi TTS, có thể mất >10
# phút. Trả về trong request đồng bộ là sai: client timeout, còn thread thì
# vẫn chạy và commit sau lưng — đúng sự cố đã xảy ra 2026-12-01.
_REBUILDS: dict[str, dict[str, Any]] = {}
_REBUILD_LOCK = threading.Lock()


def rebuild_status(item_id: str) -> dict[str, Any]:
    with _REBUILD_LOCK:
        st = dict(_REBUILDS.get(item_id) or {})
    if not st:
        return {"item_id": item_id, "state": "idle"}
    return st


def start_audio_rebuild(store: Store, item_id: str, *, actor: str,
                        voice: str | None = None,
                        bgm_enabled: bool | None = None,
                        force: bool = False) -> dict[str, Any]:
    """Kiểm tra đồng bộ rồi chạy nền. Lỗi trả ngay, việc nặng chạy sau."""
    with _REBUILD_LOCK:
        cur = _REBUILDS.get(item_id)
        if cur and cur.get("state") == "running":
            raise RevisionError(409, "Job này đang dựng lại audio rồi.",
                                "rebuild_in_progress")
        _REBUILDS[item_id] = {"item_id": item_id, "state": "running",
                              "started_at": time.time(), "actor": actor,
                              "result": None, "error": None}

    # Kiểm tra trước khi nhả thread: lỗi cấu hình phải trả ngay cho người gọi.
    try:
        _precheck(store, item_id, force=force)
    except RevisionError:
        with _REBUILD_LOCK:
            _REBUILDS.pop(item_id, None)
        raise

    def _run() -> None:
        try:
            res = apply_audio(store, item_id, actor=actor, voice=voice,
                              bgm_enabled=bgm_enabled, force=force)
            with _REBUILD_LOCK:
                _REBUILDS[item_id] = {**_REBUILDS.get(item_id, {}),
                                      "state": "done", "result": res,
                                      "finished_at": time.time()}
        except Exception as e:  # noqa: BLE001 — nền không được ném ra ngoài
            with _REBUILD_LOCK:
                _REBUILDS[item_id] = {**_REBUILDS.get(item_id, {}),
                                      "state": "failed",
                                      "error": f"{type(e).__name__}: {e}",
                                      "finished_at": time.time()}

    threading.Thread(target=_run, name=f"audio-rebuild-{item_id}", daemon=True).start()
    return {"item_id": item_id, "state": "running",
            "message": "Đang dựng lại audio ở nền. Theo dõi bằng /audio/rebuild/status."}


def _precheck(store: Store, item_id: str, *, force: bool) -> None:
    item = store.query_one("SELECT * FROM items WHERE id=?", (item_id,))
    if item is None or item.get("status") == "deleted":
        raise RevisionError(404, "Không có job này.", "unknown_item")
    if str(item.get("status")) == "assembling":
        raise RevisionError(409, "Job đang ráp — không dựng lại audio lúc này.",
                            "job_assembling")
    if not force and _has_active_claim(store, item_id):
        raise RevisionError(409, "Đang có muse giữ shot của job này.",
                            "active_claims")
    rows = store.query(
        "SELECT index_num, script_status FROM shots WHERE item_id=? "
        "AND status != 'superseded'", (item_id,))
    if not rows:
        raise RevisionError(422, "Job chưa có shot nào.", "no_shots")
    pending = [int(r["index_num"]) for r in rows
               if (r.get("script_status") or "") == "pending_review"]
    if pending and not force:
        raise RevisionError(
            409, f"Shot {pending[:8]} chưa duyệt kịch bản xong. Phải duyệt trước.",
            "script_not_approved")
