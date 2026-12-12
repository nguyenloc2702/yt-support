"""Show Bible & Dual-Style Job Lock (Pipeline v2 — Component 1).

Khóa phong cách, thời kỳ lịch sử, bảng màu theo chương và quy tắc tạo hình
nhân vật ở cấp job trước khi bất kỳ Muse nào viết prompt hay gen ảnh/clip.
"""
from __future__ import annotations

import json
import time
from typing import Any

from .config import STYLE_LOCK, resolve_style_profile
from .store import Store

_DDL = """
CREATE TABLE IF NOT EXISTS job_show_bibles (
  item_id TEXT PRIMARY KEY,
  style_profile TEXT NOT NULL,
  era_anchor TEXT,
  visual_rules_json TEXT,
  chapters_json TEXT,
  cast_archetypes_json TEXT,
  shot_overrides_json TEXT,
  locked INTEGER NOT NULL DEFAULT 0,
  locked_by TEXT,
  locked_at REAL,
  updated_at REAL
)
"""


class ShowBibleError(Exception):
    def __init__(self, status_code: int, message: str, code: str = "show_bible_error") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def ensure(store: Store) -> None:
    store.execute(_DDL)


def is_valid_style_profile(raw: str | None) -> bool:
    """Check whether `raw` explicitly matches a known profile id or alias in style_lock_v3.yaml."""
    val = str(raw or "").strip().lower()
    if not val:
        return False
    profiles = (STYLE_LOCK or {}).get("profiles") or {}
    for pid, cfg in profiles.items():
        if val == str(pid).strip().lower():
            return True
        aliases = [str(a).strip().lower() for a in (cfg or {}).get("aliases") or []]
        if val in aliases:
            return True
    return False


def _loads(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _normalize_chapters(chapters: Any) -> list[dict[str, Any]]:
    if chapters is None:
        return []
    if not isinstance(chapters, list):
        raise ShowBibleError(422, "chapters phải là một list.", "invalid_show_bible")
    out: list[dict[str, Any]] = []
    for i, ch in enumerate(chapters, start=1):
        if not isinstance(ch, dict):
            raise ShowBibleError(422, f"chapter #{i} phải là object.", "invalid_show_bible")
        title = str(ch.get("title") or "").strip()
        palette = str(ch.get("palette") or "").strip()
        lighting = str(ch.get("lighting_mood") or ch.get("lighting") or "").strip()
        if not title or not palette:
            raise ShowBibleError(
                422, f"chapter #{i} phải có `title` và `palette`.", "invalid_show_bible"
            )
        shot_from = int(ch.get("shot_from") or 1)
        shot_to = int(ch.get("shot_to") or shot_from)
        if shot_to < shot_from:
            raise ShowBibleError(
                422, f"chapter #{i}: shot_to ({shot_to}) < shot_from ({shot_from}).",
                "invalid_show_bible",
            )
        out.append({
            "chapter_id": str(ch.get("chapter_id") or f"ch_{i}").strip(),
            "title": title,
            "shot_from": shot_from,
            "shot_to": shot_to,
            "palette": palette,
            "lighting_mood": lighting or "controlled volumetric cinematic lighting",
        })
    return out


def _normalize_cast(cast_archetypes: Any) -> list[dict[str, Any]] | dict[str, Any]:
    if cast_archetypes is None:
        return []
    if isinstance(cast_archetypes, dict):
        if not cast_archetypes:
            return {}
        return cast_archetypes
    if isinstance(cast_archetypes, list):
        out: list[dict[str, Any]] = []
        for idx, c in enumerate(cast_archetypes, start=1):
            if isinstance(c, str):
                s = c.strip()
                if s:
                    out.append({"role": f"cast_{idx}", "visual_rule": s})
            elif isinstance(c, dict):
                out.append(c)
            else:
                raise ShowBibleError(422, "cast_archetypes phần tử không hợp lệ.", "invalid_show_bible")
        return out
    raise ShowBibleError(422, "cast_archetypes phải là list hoặc dict.", "invalid_show_bible")


def _format_row(row: dict[str, Any]) -> dict[str, Any]:
    profile = resolve_style_profile(row.get("style_profile"))
    return {
        "item_id": row["item_id"],
        "style_profile": profile["id"],
        "style_label": profile["label"],
        "style_block": profile["style_block"],
        "era_anchor": row.get("era_anchor") or "",
        "visual_rules": _loads(row.get("visual_rules_json"), {}),
        "chapters": _loads(row.get("chapters_json"), []),
        "cast_archetypes": _loads(row.get("cast_archetypes_json"), []),
        "shot_overrides": _loads(row.get("shot_overrides_json"), {}),
        "locked": bool(int(row.get("locked") or 0)),
        "locked_by": row.get("locked_by"),
        "locked_at": row.get("locked_at"),
        "updated_at": row.get("updated_at"),
    }


def get(store: Store, item_id: str) -> dict[str, Any] | None:
    ensure(store)
    row = store.query_one("SELECT * FROM job_show_bibles WHERE item_id=?", (item_id,))
    return _format_row(row) if row else None


def upsert(store: Store, item_id: str, body: dict[str, Any], actor: str = "manager") -> dict[str, Any]:
    ensure(store)
    existing = store.query_one("SELECT * FROM job_show_bibles WHERE item_id=?", (item_id,))
    if existing and int(existing.get("locked") or 0) == 1 and not body.get("force"):
        raise ShowBibleError(
            409,
            f"Show Bible của {item_id} đã khóa. Gửi force=true nếu muốn sửa cưỡng bức.",
            "show_bible_locked",
        )

    raw_style = body.get("style_profile") or (existing or {}).get("style_profile")
    if not is_valid_style_profile(raw_style):
        valid_ids = sorted(((STYLE_LOCK or {}).get("profiles") or {}).keys())
        raise ShowBibleError(
            422,
            f"style_profile không hợp lệ: {raw_style!r}. Hợp lệ: {valid_ids}",
            "invalid_style_profile",
        )
    profile = resolve_style_profile(raw_style)

    era_anchor = str(
        body.get("era_anchor") if "era_anchor" in body else (existing or {}).get("era_anchor") or ""
    ).strip()

    chapters = (
        _normalize_chapters(body.get("chapters"))
        if "chapters" in body
        else _loads((existing or {}).get("chapters_json"), [])
    )
    cast_archetypes = (
        _normalize_cast(body.get("cast_archetypes"))
        if "cast_archetypes" in body
        else _loads((existing or {}).get("cast_archetypes_json"), [])
    )
    visual_rules = (
        body.get("visual_rules") if "visual_rules" in body
        else _loads((existing or {}).get("visual_rules_json"), {})
    )
    if not isinstance(visual_rules, dict):
        raise ShowBibleError(422, "visual_rules phải là object JSON.", "invalid_show_bible")

    shot_overrides = (
        body.get("shot_overrides") if "shot_overrides" in body
        else _loads((existing or {}).get("shot_overrides_json"), {})
    )
    if not isinstance(shot_overrides, dict):
        raise ShowBibleError(422, "shot_overrides phải là object JSON keyed by shot index.", "invalid_show_bible")

    now_ts = time.time()
    keep_locked = int(existing.get("locked") or 0) if existing and not body.get("unlock") else 0
    locked_by = existing.get("locked_by") if keep_locked else None
    locked_at = existing.get("locked_at") if keep_locked else None

    store.execute(
        "INSERT INTO job_show_bibles "
        "(item_id, style_profile, era_anchor, visual_rules_json, chapters_json, "
        "cast_archetypes_json, shot_overrides_json, locked, locked_by, locked_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(item_id) DO UPDATE SET "
        "style_profile=excluded.style_profile, era_anchor=excluded.era_anchor, "
        "visual_rules_json=excluded.visual_rules_json, chapters_json=excluded.chapters_json, "
        "cast_archetypes_json=excluded.cast_archetypes_json, "
        "shot_overrides_json=excluded.shot_overrides_json, "
        "locked=excluded.locked, locked_by=excluded.locked_by, locked_at=excluded.locked_at, "
        "updated_at=excluded.updated_at",
        (
            item_id,
            profile["id"],
            era_anchor or None,
            json.dumps(visual_rules, ensure_ascii=False),
            json.dumps(chapters, ensure_ascii=False),
            json.dumps(cast_archetypes, ensure_ascii=False),
            json.dumps(shot_overrides, ensure_ascii=False),
            keep_locked,
            locked_by,
            locked_at,
            now_ts,
        ),
    )

    # Đồng bộ style_lock_version trên items nếu item tồn tại
    store.execute(
        "UPDATE items SET style_lock_version=?, updated_at=? WHERE id=?",
        (profile["id"], now_ts, item_id),
    )
    return get(store, item_id)  # type: ignore[return-value]


def lock(store: Store, item_id: str, actor: str = "manager", allow_short: bool = False) -> dict[str, Any]:
    ensure(store)
    bible = get(store, item_id)
    if not bible:
        raise ShowBibleError(404, f"Chưa tạo Show Bible cho {item_id}.", "show_bible_not_found")
    if not bible["era_anchor"]:
        raise ShowBibleError(422, "Thiếu `era_anchor` để khóa Show Bible.", "show_bible_incomplete")
    if not bible["cast_archetypes"]:
        raise ShowBibleError(422, "Thiếu `cast_archetypes` để khóa Show Bible.", "show_bible_incomplete")
    chapters = bible["chapters"]
    if not chapters:
        raise ShowBibleError(422, "Cần ít nhất 1 chương/palette trong `chapters`.", "show_bible_incomplete")

    item_row = store.query_one("SELECT total_shots FROM items WHERE id=?", (item_id,))
    total_shots = int((item_row or {}).get("total_shots") or 0)
    if not allow_short and total_shots >= 20 and len(chapters) < 4:
        raise ShowBibleError(
            422,
            f"Job dài ({total_shots} shots) cần tối thiểu 4 chương/palette trong Show Bible (hiện có {len(chapters)}).",
            "show_bible_chapters_too_few",
        )

    now_ts = time.time()
    store.execute(
        "UPDATE job_show_bibles SET locked=1, locked_by=?, locked_at=?, updated_at=? WHERE item_id=?",
        (actor, now_ts, now_ts, item_id),
    )
    return get(store, item_id)  # type: ignore[return-value]


def excerpt_for_shot(store: Store, item_id: str, shot_index: int) -> dict[str, Any] | None:
    """Trả lát cắt Show Bible gọn cho đúng shot `shot_index` để nhúng vào `work/next`."""
    bible = get(store, item_id)
    if not bible:
        return None
    idx = int(shot_index)
    chapter_match = None
    for ch in bible["chapters"]:
        if int(ch.get("shot_from") or 1) <= idx <= int(ch.get("shot_to") or idx):
            chapter_match = ch
            break
    if chapter_match is None and bible["chapters"]:
        chapter_match = bible["chapters"][-1]

    override = (bible.get("shot_overrides") or {}).get(str(idx)) or {}
    era_anchor = str(override.get("era_anchor") or bible["era_anchor"] or "").strip()
    palette = str(
        override.get("palette") or (chapter_match or {}).get("palette") or ""
    ).strip()
    lighting = str(
        override.get("lighting_mood") or (chapter_match or {}).get("lighting_mood") or ""
    ).strip()

    return {
        "style_profile": bible["style_profile"],
        "style_block": bible["style_block"],
        "locked": bible["locked"],
        "chapter": {
            "chapter_id": (chapter_match or {}).get("chapter_id"),
            "title": (chapter_match or {}).get("title"),
            "palette": palette,
            "lighting_mood": lighting,
        } if chapter_match or palette else None,
        "era_anchor": era_anchor,
        "cast_archetypes": bible["cast_archetypes"],
        "visual_rules": bible["visual_rules"],
        "shot_note": override.get("cast_note") or override.get("note"),
    }
