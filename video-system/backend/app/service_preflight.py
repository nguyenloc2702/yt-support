"""Preflight bat buoc truoc khi nhan viec / upload artefact.

Muc tieu: khong the "quen doc guide" chi vi prompt khong nhac. Server giu
ack theo identity + version; thieu ack thi `work/next` tra `preflight_required`
va upload bi chan 428.
"""
from __future__ import annotations

import os
import time
from typing import Any

PLAYBOOK_V2 = "MUSE_PLAYBOOK@v2"

# Guide chấm ĐỀ TÀI — tách khỏi REQUIRED có chủ ý: REQUIRED chặn MỌI việc
# (gen ảnh, chấm artefact), còn guide này chỉ liên quan khâu chấm đề xuất. Ai chỉ
# vẽ ảnh thì không cần đọc, và không nên bị chặn vì nó.
TOPIC_RUBRIC = "TOPIC_RUBRIC@v1"
TOPIC_RUBRIC_DOC = "docs/TOPIC_RUBRIC.md"

REQUIRED = {
    "read_sop": "ops/muse-sop.md@v3",
    "read_contract": "08_muse_contract.md@v4",
    "gate": "QUALITY_GATE_V2",
    "rubric": "RUBRIC_100@v1",
}

REPORT_LINE = (
    "read_sop: ops/muse-sop.md@v3 · read_contract: 08_muse_contract.md@v4"
    " · gate: QUALITY_GATE_V2 · rubric: RUBRIC_100@v1 · playbook: MUSE_PLAYBOOK@v2"
)

ACK_TTL_SEC = 7 * 24 * 3600

_DDL = """
CREATE TABLE IF NOT EXISTS muse_preflight (
  identity TEXT PRIMARY KEY,
  read_sop TEXT NOT NULL,
  read_contract TEXT NOT NULL,
  gate TEXT NOT NULL,
  rubric TEXT NOT NULL,
  playbook TEXT,
  topic_rubric TEXT,
  acked_at REAL NOT NULL,
  expires_at REAL NOT NULL
)
"""


class PreflightError(Exception):
    def __init__(self, status_code: int, message: str, code: str = "preflight_required"):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def _ensure(store) -> None:
    store.execute(_DDL)
    cols = {r["name"] for r in store.query("PRAGMA table_info(muse_preflight)")}
    if "playbook" not in cols:
        store.execute("ALTER TABLE muse_preflight ADD COLUMN playbook TEXT")
    if "topic_rubric" not in cols:
        store.execute("ALTER TABLE muse_preflight ADD COLUMN topic_rubric TEXT")


def _topic_rubric_doc_id(store) -> str | None:
    """id của TOPIC_RUBRIC trong knowledge index, nếu đã được index.

    Payload preflight liệt kê docs kèm `id` cho những tài liệu sống trong kho
    tri thức — muse tải bằng `GET /api/v1/knowledge/docs/{id}`. Thiếu id thì nó
    phải tự dò theo path, và ack một guide không tìm thấy là ack suông.
    """
    try:
        row = store.query_one(
            "SELECT id FROM knowledge_docs WHERE rel_path=? AND deleted_at IS NULL "
            "ORDER BY version_no DESC LIMIT 1",
            ("TOPIC_RUBRIC.md",),
        )
        return (row or {}).get("id")
    except Exception:  # noqa: BLE001 — index chưa có cũng không được làm sập preflight
        return None


def required_payload(store=None) -> dict[str, Any]:
    rubric_doc = {
        "path": TOPIC_RUBRIC_DOC,
        "version": TOPIC_RUBRIC,
        "required_for": "cham_de_xuat",
        "note": "Bắt buộc trước khi chấm đề xuất; không cần cho việc gen/chấm artefact.",
    }
    doc_id = _topic_rubric_doc_id(store) if store is not None else None
    if doc_id:
        rubric_doc["id"] = doc_id
    return {
        "ok": False,
        "required": dict(REQUIRED),
        "playbook_v2": PLAYBOOK_V2,
        "topic_rubric": TOPIC_RUBRIC,
        "report_line": REPORT_LINE,
        "ack_endpoint": "/api/v1/muse/preflight",
        "docs": [
            {"path": "docs/MUSE_PLAYBOOK_V2.md", "version": "v2", "single_source_of_truth": True},
            {"id": "knd_e3f339c0c410fb2f", "path": "ops/muse-sop.md", "version": "v3"},
            {"id": "knd_bfc9a33b23606c28", "path": "08_muse_contract.md", "version": "v4"},
            {"path": "docs/QUALITY_GATE_V2.md", "version": "2"},
            {"path": "docs/RUBRIC_100.md", "version": "1"},
            rubric_doc,
        ],
    }


def status(store, identity: str) -> dict[str, Any]:
    _ensure(store)
    row = store.query_one(
        "SELECT * FROM muse_preflight WHERE identity=?", (identity,)
    )
    now = time.time()
    strict_v2 = os.environ.get("VIDEO_PREFLIGHT_V2_STRICT") == "1"
    missing = list(REQUIRED)
    tr_acked = bool(
        row
        and float(row.get("expires_at") or 0) > now
        and str(row.get("topic_rubric") or "") == TOPIC_RUBRIC
    )
    if row and float(row.get("expires_at") or 0) > now:
        has_v2 = row.get("playbook") == PLAYBOOK_V2
        if strict_v2:
            if has_v2:
                return {
                    **required_payload(store),
                    "ok": True,
                    "playbook": PLAYBOOK_V2,
                    "topic_rubric_acked": tr_acked,
                    "acked_at": row.get("acked_at"),
                    "expires_at": row.get("expires_at"),
                    "missing": [],
                }
            missing = ["playbook"]
        else:
            missing = [] if has_v2 else [k for k, v in REQUIRED.items() if row.get(k) != v]
            if not missing:
                return {
                    **required_payload(store),
                    "ok": True,
                    "playbook": row.get("playbook") or PLAYBOOK_V2,
                    # `missing` chỉ liệt kê thứ CHẶN `ok`. Guide chấm đề tài không
                    # chặn việc gen/chấm artefact, nên nó không thuộc `missing` —
                    # trạng thái của nó nằm ở `topic_rubric_acked`.
                    "topic_rubric_acked": tr_acked,
                    "acked_at": row.get("acked_at"),
                    "expires_at": row.get("expires_at"),
                    "missing": [],
                }
    return {
        **required_payload(store),
        "ok": False,
        "topic_rubric_acked": tr_acked,
        "acked_at": (row or {}).get("acked_at"),
        "expires_at": (row or {}).get("expires_at"),
        "missing": missing,
    }


def ack(store, identity: str, body: dict[str, Any]) -> dict[str, Any]:
    _ensure(store)
    pb_val = str(body.get("playbook") or "").strip()
    topic_val = str(body.get("topic_rubric") or "").strip() or None
    if topic_val is not None and topic_val != TOPIC_RUBRIC:
        raise PreflightError(
            422,
            f"topic_rubric phải là '{TOPIC_RUBRIC}' (đọc {TOPIC_RUBRIC_DOC}).",
            "invalid_preflight",
        )
    strict_v2 = os.environ.get("VIDEO_PREFLIGHT_V2_STRICT") == "1"
    if pb_val == PLAYBOOK_V2:
        now = time.time()
        expires = now + ACK_TTL_SEC
        store.execute(
            "INSERT INTO muse_preflight (identity,read_sop,read_contract,gate,rubric,playbook,topic_rubric,acked_at,expires_at) "
            "VALUES (?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(identity) DO UPDATE SET "
            "read_sop=excluded.read_sop, read_contract=excluded.read_contract, "
            "gate=excluded.gate, rubric=excluded.rubric, playbook=excluded.playbook, "
            "topic_rubric=COALESCE(excluded.topic_rubric, muse_preflight.topic_rubric), "
            "acked_at=excluded.acked_at, expires_at=excluded.expires_at",
            (
                identity, REQUIRED["read_sop"], REQUIRED["read_contract"],
                REQUIRED["gate"], REQUIRED["rubric"], PLAYBOOK_V2, topic_val, now, expires,
            ),
        )
        return status(store, identity)
    if strict_v2:
        raise PreflightError(
            422,
            f"Preflight v2 bắt buộc: gửi {{\"playbook\": \"{PLAYBOOK_V2}\"}}.",
            "invalid_preflight",
        )
    missing = [k for k in REQUIRED if str(body.get(k) or "").strip() != REQUIRED[k]]
    if missing:
        raise PreflightError(
            422,
            f"Preflight chưa đúng. Gửi {{\"playbook\": \"{PLAYBOOK_V2}\"}} hoặc khai đúng: "
            + ", ".join(f"{k}={REQUIRED[k]}" for k in missing),
            "invalid_preflight",
        )
    now = time.time()
    expires = now + ACK_TTL_SEC
    store.execute(
        "INSERT INTO muse_preflight (identity,read_sop,read_contract,gate,rubric,playbook,topic_rubric,acked_at,expires_at) "
        "VALUES (?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(identity) DO UPDATE SET "
        "read_sop=excluded.read_sop, read_contract=excluded.read_contract, "
        "gate=excluded.gate, rubric=excluded.rubric, playbook=excluded.playbook, "
        "topic_rubric=COALESCE(excluded.topic_rubric, muse_preflight.topic_rubric), "
        "acked_at=excluded.acked_at, expires_at=excluded.expires_at",
        (
            identity, REQUIRED["read_sop"], REQUIRED["read_contract"],
            REQUIRED["gate"], REQUIRED["rubric"], None, topic_val, now, expires,
        ),
    )
    return status(store, identity)


def require(store, identity: str) -> dict[str, Any]:
    st = status(store, identity)
    if not st.get("ok"):
        raise PreflightError(
            428,
            "Chưa xác nhận đọc guide. Gọi POST /api/v1/muse/preflight với đúng version.",
            "preflight_required",
        )
    return st


def require_topic_rubric(store, identity: str) -> None:
    """Bắt buộc đọc guide chấm đề tài trước khi NHẬN hoặc NỘP phiếu chấm đề xuất.

    Chỉ chặn khâu đề tài, không chặn gen/chấm artefact — guide này không liên
    quan. Thiếu ack thì trả 428 kèm đường dẫn guide và những gì nó dạy.
    """
    _ensure(store)
    row = store.query_one(
        "SELECT topic_rubric, expires_at FROM muse_preflight WHERE identity=?",
        (identity,),
    )
    if (
        row
        and float(row.get("expires_at") or 0) > time.time()
        and str(row.get("topic_rubric") or "") == TOPIC_RUBRIC
    ):
        return
    raise PreflightError(
        428,
        f"Phải đọc {TOPIC_RUBRIC_DOC} rồi ack `topic_rubric: \"{TOPIC_RUBRIC}\"` "
        "(gửi kèm preflight) trước khi chấm đề xuất. Guide nêu mốc điểm từng trục, "
        "sàn hook, cách dùng bằng chứng outlier, và luật phản biện chéo.",
        "topic_rubric_required",
    )
