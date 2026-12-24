"""Hero Asset lock & 4-view turnaround sheet approval gate (props, vehicles, locations).

Mirrors `service_cast.py` so recurring non-human subjects (e.g., ISS_Station,
Zvezda_Russian_Module, Soyuz_Lifeboat_Capsule) maintain consistent silhouette
and geometry across every shot without drifting.

State lives in three tables:
- `item_hero_assets_lock`: one row per job (`locked_at` non-NULL means locked).
- `hero_assets`: one row per drawn VERSION (`version` bumps on upload; `status`
  is `draft | pending_review | approved | rejected`).
- `hero_asset_reviews`: one vote per (asset_name, sheet_id, reviewer), bound to
  `sheet_hash`.
"""
from __future__ import annotations

import hashlib
from typing import Any

from . import new_id
from .store import Store, now

HERO_KINDS = ("prop", "vehicle", "location")
HERO_DEFECT_CODES = frozenset(
    {
        "HERO_ASSET_DRIFT",
        "SILHOUETTE_WRONG",
        "STYLE_DRIFT",
        "TEXT_LEAK",
        "CROP_WRONG",
        "EXTRA_SUBJECT",
    }
)
APPROVALS_NEEDED = 2
MIN_REASON = 25

_DRAFT = "draft"
_PENDING = "pending_review"
_APPROVED = "approved"
_REJECTED = "rejected"

_DDL = """
CREATE TABLE IF NOT EXISTS hero_assets (
  id TEXT PRIMARY KEY,
  item_id TEXT NOT NULL,
  name TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'vehicle',
  version INTEGER NOT NULL DEFAULT 1,
  brief TEXT,
  silhouette_invariants TEXT,
  reference_asset_id TEXT,
  hash TEXT,
  status TEXT NOT NULL DEFAULT 'draft',
  drawn_by TEXT,
  approved_by TEXT,
  approved_at REAL,
  reject_count INTEGER NOT NULL DEFAULT 0,
  sheet_round INTEGER NOT NULL DEFAULT 1,
  created_at REAL,
  updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_hero_assets_item ON hero_assets(item_id, name, version);

CREATE TABLE IF NOT EXISTS hero_asset_reviews (
  id TEXT PRIMARY KEY,
  item_id TEXT NOT NULL,
  asset_name TEXT NOT NULL,
  sheet_id TEXT NOT NULL,
  sheet_hash TEXT NOT NULL,
  reviewer TEXT NOT NULL,
  verdict TEXT NOT NULL,
  defect_code TEXT,
  reason TEXT,
  stale INTEGER NOT NULL DEFAULT 0,
  created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_hero_asset_reviews_item ON hero_asset_reviews(item_id, asset_name, sheet_id);

CREATE TABLE IF NOT EXISTS item_hero_assets_lock (
  item_id TEXT PRIMARY KEY,
  locked_at REAL,
  locked_by TEXT,
  note TEXT
);
"""

_LATEST_SQL = (
    "SELECT * FROM hero_assets WHERE item_id=? AND name=? "
    "ORDER BY version DESC LIMIT 1"
)

_APPROVAL_SQL = (
    "SELECT COUNT(DISTINCT reviewer) AS c FROM hero_asset_reviews "
    "WHERE item_id=? AND asset_name=? AND sheet_id=? "
    "AND verdict='approve' AND stale=0"
)


class HeroAssetError(Exception):
    def __init__(self, status_code: int, message: str, code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def ensure(store: Store) -> None:
    for stmt in _DDL.strip().split(";"):
        s = stmt.strip()
        if s:
            store.execute(s)


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _sheet_hash(item_id: str, name: str, version: int, ref: str) -> str:
    raw = f"{item_id}:{name}:v{version}:{ref}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _latest_by_name(rows: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for row in rows:
        name = row.get("name")
        if name and name not in out:
            out[name] = row
    return out


def _approvals(store: Store, item_id: str, name: str, sheet_id: str) -> int:
    row = store.query_one(_APPROVAL_SQL, (item_id, name, sheet_id))
    return int((row or {}).get("c") or 0)


def _sheet_url(item_id: str, name: str, ref: str | None) -> str | None:
    if not ref:
        return None
    return f"/api/v1/todos/{item_id}/hero-assets/{name}/sheet/file"


def _asset_public(row: dict, approvals: int = 0) -> dict[str, Any]:
    ref = row.get("reference_asset_id")
    return {
        "id": row["id"],
        "item_id": row["item_id"],
        "name": row["name"],
        "kind": row.get("kind") or "vehicle",
        "brief": row.get("brief") or "",
        "silhouette_invariants": row.get("silhouette_invariants") or "",
        "version": int(row.get("version") or 1),
        "sheet_round": int(row.get("sheet_round") or 1),
        "reject_count": int(row.get("reject_count") or 0),
        "status": row.get("status") or _DRAFT,
        "hash": row.get("hash"),
        "reference_asset_id": ref,
        "sheet_url": _sheet_url(row["item_id"], row["name"], ref),
        "drawn_by": row.get("drawn_by"),
        "approved_by": row.get("approved_by"),
        "approved_at": row.get("approved_at"),
        "approvals": approvals,
    }


def is_locked(store: Store, item_id: str) -> bool:
    ensure(store)
    row = store.query_one(
        "SELECT locked_at FROM item_hero_assets_lock WHERE item_id=?", (item_id,)
    )
    return bool(row and row.get("locked_at") is not None)


def set_hero_assets(
    store: Store,
    item_id: str,
    assets: list[dict[str, Any]],
    actor: str = "owner",
    *,
    force: bool = False,
) -> list[dict[str, Any]]:
    ensure(store)
    if not store.query_one("SELECT 1 AS ok FROM items WHERE id=?", (item_id,)):
        raise HeroAssetError(404, f"Không tìm thấy item {item_id}.", "item_not_found")
    if is_locked(store, item_id) and not force:
        raise HeroAssetError(
            409,
            "Hero assets đã khóa — không thể sửa danh sách trừ khi force=true.",
            "hero_assets_locked",
        )
    if not isinstance(assets, list) or not assets:
        raise HeroAssetError(422, "Cần ít nhất 1 hero asset.", "validation_error")

    cleaned: list[dict[str, str]] = []
    seen_names: set[str] = set()
    for i, raw in enumerate(assets, start=1):
        if not isinstance(raw, dict):
            raise HeroAssetError(422, f"Hero asset #{i} phải là object.", "validation_error")
        name = _text(raw.get("name"))
        if not name or any(ch in name for ch in "/\\?&#"):
            raise HeroAssetError(422, f"Tên hero asset #{i} không hợp lệ: {name!r}", "validation_error")
        if name in seen_names:
            raise HeroAssetError(422, f"Trùng tên hero asset: {name!r}", "duplicate_hero_asset")
        seen_names.add(name)
        kind = _text(raw.get("kind") or "vehicle").lower()
        if kind not in HERO_KINDS:
            raise HeroAssetError(
                422, f"kind={kind!r} không hợp lệ (dùng {HERO_KINDS}).", "validation_error"
            )
        brief = _text(raw.get("brief"))
        invariants = _text(raw.get("silhouette_invariants"))
        if not brief or not invariants:
            raise HeroAssetError(
                422, f"Hero asset {name!r} thiếu `brief` hoặc `silhouette_invariants`.", "validation_error"
            )
        cleaned.append({
            "name": name,
            "kind": kind,
            "brief": brief,
            "silhouette_invariants": invariants,
        })

    t_now = now()
    for entry in cleaned:
        existing = store.query_one(_LATEST_SQL, (item_id, entry["name"]))
        if existing:
            store.execute(
                "UPDATE hero_assets SET kind=?, brief=?, silhouette_invariants=?, updated_at=? WHERE id=?",
                (entry["kind"], entry["brief"], entry["silhouette_invariants"], t_now, existing["id"]),
            )
        else:
            store.execute(
                "INSERT INTO hero_assets "
                "(id,item_id,name,kind,version,brief,silhouette_invariants,status,created_at,updated_at) "
                "VALUES (?,?,?,?,1,?,?,?, ?,?)",
                (
                    new_id("hra"),
                    item_id,
                    entry["name"],
                    entry["kind"],
                    entry["brief"],
                    entry["silhouette_invariants"],
                    _DRAFT,
                    t_now,
                    t_now,
                ),
            )
    return list_hero_assets(store, item_id)


def lock_hero_assets(
    store: Store, item_id: str, actor: str = "owner", note: str | None = None
) -> dict[str, Any]:
    ensure(store)
    rows = store.query(
        "SELECT * FROM hero_assets WHERE item_id=? ORDER BY name ASC, version DESC",
        (item_id,),
    )
    if not rows:
        raise HeroAssetError(409, "Chưa khai báo hero asset nào để khóa.", "no_hero_assets")
    t_now = now()
    store.execute(
        "INSERT INTO item_hero_assets_lock (item_id, locked_at, locked_by, note) "
        "VALUES (?,?,?,?) ON CONFLICT(item_id) DO UPDATE SET locked_at=?, locked_by=?, note=?",
        (item_id, t_now, actor, note, t_now, actor, note),
    )
    return {
        "item_id": item_id,
        "locked": True,
        "locked_at": t_now,
        "locked_by": actor,
        "assets": list_hero_assets(store, item_id),
    }


def list_hero_assets(store: Store, item_id: str) -> list[dict[str, Any]]:
    ensure(store)
    rows = store.query(
        "SELECT * FROM hero_assets WHERE item_id=? ORDER BY name ASC, version DESC",
        (item_id,),
    )
    latest = _latest_by_name(rows)
    out: list[dict[str, Any]] = []
    for name in sorted(latest):
        r = latest[name]
        app_cnt = _approvals(store, item_id, name, r["id"])
        out.append(_asset_public(r, approvals=app_cnt))
    return out


def approved_sheets(store: Store, item_id: str) -> dict[str, dict[str, Any]]:
    ensure(store)
    rows = store.query(
        "SELECT * FROM hero_assets WHERE item_id=? ORDER BY name ASC, version DESC",
        (item_id,),
    )
    latest = _latest_by_name(rows)
    out: dict[str, dict[str, Any]] = {}
    for name, r in latest.items():
        if r.get("status") == _APPROVED and r.get("reference_asset_id"):
            out[name] = {
                "id": r["id"],
                "name": name,
                "kind": r.get("kind") or "vehicle",
                "hash": r.get("hash"),
                "brief": r.get("brief") or "",
                "silhouette_invariants": r.get("silhouette_invariants") or "",
                "reference_asset_id": r["reference_asset_id"],
                "sheet_url": _sheet_url(item_id, name, r["reference_asset_id"]),
            }
    return out


def assets_needing_sheet(store: Store, item_id: str) -> list[dict[str, Any]]:
    if not is_locked(store, item_id):
        return []
    return [
        a for a in list_hero_assets(store, item_id)
        if a["status"] in {_DRAFT, _REJECTED} or not a.get("reference_asset_id")
    ]


def assets_pending_review(
    store: Store, item_id: str, exclude_reviewer: str | None = None
) -> list[dict[str, Any]]:
    if not is_locked(store, item_id):
        return []
    out: list[dict[str, Any]] = []
    for a in list_hero_assets(store, item_id):
        if a["status"] != _PENDING:
            continue
        if exclude_reviewer:
            if (a.get("drawn_by") or "") == exclude_reviewer:
                continue
            voted = store.query_one(
                "SELECT 1 AS ok FROM hero_asset_reviews "
                "WHERE item_id=? AND asset_name=? AND sheet_id=? AND reviewer=? AND stale=0",
                (item_id, a["name"], a["id"], exclude_reviewer),
            )
            if voted:
                continue
        out.append(a)
    return out


def upload_sheet(
    store: Store, item_id: str, name: str, asset_id: str, actor: str
) -> dict[str, Any]:
    ensure(store)
    cur = store.query_one(_LATEST_SQL, (item_id, name))
    if not cur:
        raise HeroAssetError(404, f"Chưa khai báo hero asset {name!r} cho item {item_id}.", "unknown_hero_asset")
    if not asset_id:
        raise HeroAssetError(422, "Thiếu asset_id cho sheet.", "validation_error")

    t_now = now()
    if cur.get("reference_asset_id"):
        new_ver = int(cur.get("version") or 1) + 1
        new_hash = _sheet_hash(item_id, name, new_ver, asset_id)
        sheet_id = new_id("hra")
        store.execute(
            "INSERT INTO hero_assets "
            "(id,item_id,name,kind,version,brief,silhouette_invariants,reference_asset_id,"
            "hash,status,drawn_by,reject_count,sheet_round,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                sheet_id,
                item_id,
                name,
                cur.get("kind") or "vehicle",
                new_ver,
                cur.get("brief"),
                cur.get("silhouette_invariants"),
                asset_id,
                new_hash,
                _PENDING,
                actor,
                int(cur.get("reject_count") or 0),
                int(cur.get("sheet_round") or 1),
                t_now,
                t_now,
            ),
        )
    else:
        sheet_id = cur["id"]
        ver = int(cur.get("version") or 1)
        new_hash = _sheet_hash(item_id, name, ver, asset_id)
        store.execute(
            "UPDATE hero_assets SET reference_asset_id=?, hash=?, status=?, drawn_by=?, updated_at=? WHERE id=?",
            (asset_id, new_hash, _PENDING, actor, t_now, sheet_id),
        )

    store.execute(
        "UPDATE hero_asset_reviews SET stale=1 WHERE item_id=? AND asset_name=? AND sheet_id!=?",
        (item_id, name, sheet_id),
    )
    row = store.query_one("SELECT * FROM hero_assets WHERE id=?", (sheet_id,))
    return {"hero_asset": _asset_public(row, approvals=0)}


def submit_review(
    store: Store,
    item_id: str,
    name: str,
    reviewer: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    ensure(store)
    cur = store.query_one(_LATEST_SQL, (item_id, name))
    if not cur:
        raise HeroAssetError(404, f"Không có hero asset {name!r}.", "unknown_hero_asset")
    if cur.get("status") != _PENDING or not cur.get("reference_asset_id"):
        raise HeroAssetError(
            409,
            f"Hero asset {name!r} hiện không ở trạng thái pending_review (status={cur.get('status')}).",
            "not_pending_review",
        )
    if (cur.get("drawn_by") or "") == reviewer:
        raise HeroAssetError(403, "Không được tự duyệt hero asset mình vẽ.", "self_review")

    verdict = _text(body.get("verdict")).lower()
    if verdict not in {"approve", "reject"}:
        raise HeroAssetError(422, "verdict phải là 'approve' hoặc 'reject'.", "invalid_verdict")

    defect_code: str | None = None
    reason = _text(body.get("reason")) or None
    if verdict == "reject":
        code = _text(body.get("defect_code")).upper()
        if code not in HERO_DEFECT_CODES:
            raise HeroAssetError(
                422,
                f"defect_code={code!r} không hợp lệ. Dùng {sorted(HERO_DEFECT_CODES)}.",
                "invalid_defect_code",
            )
        if not reason or len(reason) < MIN_REASON:
            raise HeroAssetError(
                422,
                f"Phiếu reject cần lý do >= {MIN_REASON} ký tự.",
                "reject_detail_required",
            )
        defect_code = code

    dup = store.query_one(
        "SELECT 1 AS ok FROM hero_asset_reviews "
        "WHERE item_id=? AND asset_name=? AND sheet_id=? AND reviewer=? AND stale=0",
        (item_id, name, cur["id"], reviewer),
    )
    if dup:
        raise HeroAssetError(409, "Bạn đã chấm phiên bản sheet này rồi.", "already_reviewed")

    t_now = now()
    rev_id = new_id("har")
    store.execute(
        "INSERT INTO hero_asset_reviews "
        "(id,item_id,asset_name,sheet_id,sheet_hash,reviewer,verdict,defect_code,reason,stale,created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,0,?)",
        (
            rev_id,
            item_id,
            name,
            cur["id"],
            cur.get("hash") or "",
            reviewer,
            verdict,
            defect_code,
            reason,
            t_now,
        ),
    )

    if verdict == "reject":
        store.execute(
            "UPDATE hero_asset_reviews SET stale=1 WHERE item_id=? AND asset_name=? AND sheet_id=?",
            (item_id, name, cur["id"]),
        )
        store.execute(
            "UPDATE hero_assets SET status=?, reject_count=COALESCE(reject_count,0)+1, "
            "sheet_round=COALESCE(sheet_round,1)+1, updated_at=? WHERE id=?",
            (_REJECTED, t_now, cur["id"]),
        )
    else:
        app_cnt = _approvals(store, item_id, name, cur["id"])
        if app_cnt >= APPROVALS_NEEDED:
            store.execute(
                "UPDATE hero_assets SET status=?, approved_by=?, approved_at=?, updated_at=? WHERE id=?",
                (_APPROVED, reviewer, t_now, t_now, cur["id"]),
            )

    updated = store.query_one("SELECT * FROM hero_assets WHERE id=?", (cur["id"],))
    app_cnt = _approvals(store, item_id, name, cur["id"])
    return {
        "review_id": rev_id,
        "verdict": verdict,
        "hero_asset": _asset_public(updated, approvals=app_cnt),
    }
