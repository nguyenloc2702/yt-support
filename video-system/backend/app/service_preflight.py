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


def required_payload() -> dict[str, Any]:
    return {
        "ok": False,
        "required": dict(REQUIRED),
        "playbook_v2": PLAYBOOK_V2,
        "report_line": REPORT_LINE,
        "ack_endpoint": "/api/v1/muse/preflight",
        "docs": [
            {"path": "docs/MUSE_PLAYBOOK_V2.md", "version": "v2", "single_source_of_truth": True},
            {"id": "knd_e3f339c0c410fb2f", "path": "ops/muse-sop.md", "version": "v3"},
            {"id": "knd_bfc9a33b23606c28", "path": "08_muse_contract.md", "version": "v4"},
            {"path": "docs/QUALITY_GATE_V2.md", "version": "2"},
            {"path": "docs/RUBRIC_100.md", "version": "1"},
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
    if row and float(row.get("expires_at") or 0) > now:
        has_v2 = row.get("playbook") == PLAYBOOK_V2
        if strict_v2:
            if has_v2:
                return {
                    **required_payload(),
                    "ok": True,
                    "playbook": PLAYBOOK_V2,
                    "acked_at": row.get("acked_at"),
                    "expires_at": row.get("expires_at"),
                    "missing": [],
                }
            missing = ["playbook"]
        else:
            missing = [] if has_v2 else [k for k, v in REQUIRED.items() if row.get(k) != v]
            if not missing:
                return {
                    **required_payload(),
                    "ok": True,
                    "playbook": row.get("playbook") or PLAYBOOK_V2,
                    "acked_at": row.get("acked_at"),
                    "expires_at": row.get("expires_at"),
                    "missing": [],
                }
    return {
        **required_payload(),
        "ok": False,
        "acked_at": (row or {}).get("acked_at"),
        "expires_at": (row or {}).get("expires_at"),
        "missing": missing,
    }


def ack(store, identity: str, body: dict[str, Any]) -> dict[str, Any]:
    _ensure(store)
    pb_val = str(body.get("playbook") or "").strip()
    strict_v2 = os.environ.get("VIDEO_PREFLIGHT_V2_STRICT") == "1"
    if pb_val == PLAYBOOK_V2:
        now = time.time()
        expires = now + ACK_TTL_SEC
        store.execute(
            "INSERT INTO muse_preflight (identity,read_sop,read_contract,gate,rubric,playbook,acked_at,expires_at) "
            "VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(identity) DO UPDATE SET "
            "read_sop=excluded.read_sop, read_contract=excluded.read_contract, "
            "gate=excluded.gate, rubric=excluded.rubric, playbook=excluded.playbook, "
            "acked_at=excluded.acked_at, expires_at=excluded.expires_at",
            (
                identity, REQUIRED["read_sop"], REQUIRED["read_contract"],
                REQUIRED["gate"], REQUIRED["rubric"], PLAYBOOK_V2, now, expires,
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
        "INSERT INTO muse_preflight (identity,read_sop,read_contract,gate,rubric,playbook,acked_at,expires_at) "
        "VALUES (?,?,?,?,?,?,?,?) "
        "ON CONFLICT(identity) DO UPDATE SET "
        "read_sop=excluded.read_sop, read_contract=excluded.read_contract, "
        "gate=excluded.gate, rubric=excluded.rubric, playbook=excluded.playbook, "
        "acked_at=excluded.acked_at, expires_at=excluded.expires_at",
        (
            identity, REQUIRED["read_sop"], REQUIRED["read_contract"],
            REQUIRED["gate"], REQUIRED["rubric"], None, now, expires,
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
