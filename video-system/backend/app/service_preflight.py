"""Preflight bat buoc truoc khi nhan viec / upload artefact.

Muc tieu: khong the "quen doc guide" chi vi prompt khong nhac. Server giu
ack theo identity + version; thieu ack thi `work/next` tra `preflight_required`
va upload bi chan 428.
"""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger("video-system.preflight")

PLAYBOOK_V2 = "MUSE_PLAYBOOK@v2"

# Brief điều muse — bản LUẬT VẬN HÀNH, không phải gợi ý. Tách khỏi playbook vì
# playbook dạy *cách làm một shot*; brief dạy *không được dừng sau khi xong việc*
# và *cách giữ việc*. Đo trên prod 2026-12-14: muse xong task rồi im, owner phải
# poke tay từng con — vì chưa có cửa nào bắt chúng đọc luật này.
BRIEF = "MUSE_TASK_V9@v2"
BRIEF_DOC = "docs/MUSE_TASK_V9.md"

# Guide chấm ĐỀ TÀI — tách khỏi REQUIRED có chủ ý: REQUIRED chặn MỌI việc
# (gen ảnh, chấm artefact), còn guide này chỉ liên quan khâu chấm đề xuất. Ai chỉ
# vẽ ảnh thì không cần đọc, và không nên bị chặn vì nó.
TOPIC_RUBRIC = "TOPIC_RUBRIC@v2"
TOPIC_RUBRIC_DOC = "docs/TOPIC_RUBRIC.md"
# v1 vẫn được chấp nhận trong chu kỳ chuyển tiếp (env VIDEO_TOPIC_RUBRIC_ACCEPT_V1=0
# để tắt hẳn) — muse đang chạy ack v1 không bị chặn 428 giữa chừng.
TOPIC_RUBRIC_LEGACY = ("TOPIC_RUBRIC@v1",)
_LEGACY_WARNED: set[str] = set()


def _topic_rubric_accepted(value: Any) -> bool:
    val = str(value or "").strip()
    if val == TOPIC_RUBRIC:
        return True
    legacy_ok = os.environ.get("VIDEO_TOPIC_RUBRIC_ACCEPT_V1", "1").strip().lower() not in {
        "0", "false", "no", "off",
    }
    return legacy_ok and val in TOPIC_RUBRIC_LEGACY

REQUIRED = {
    "read_sop": "ops/muse-sop.md@v3",
    "read_contract": "08_muse_contract.md@v4",
    "gate": "QUALITY_GATE_V2",
    "rubric": "RUBRIC_100@v1",
    "brief": BRIEF,
}

REPORT_LINE = (
    "read_sop: ops/muse-sop.md@v3 · read_contract: 08_muse_contract.md@v4"
    " · gate: QUALITY_GATE_V2 · rubric: RUBRIC_100@v1 · playbook: MUSE_PLAYBOOK@v2"
    " · brief: MUSE_TASK_V9@v2"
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
  brief TEXT,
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
    if "brief" not in cols:
        store.execute("ALTER TABLE muse_preflight ADD COLUMN brief TEXT")


def brief_text() -> str:
    """Nội dung brief, đọc thẳng từ file đã deploy.

    Trả kèm trong payload preflight để muse KHÔNG phải đi tìm: đường dẫn tương
    đối là thứ dễ trượt nhất (đo trên prod: `docs/MUSE_PLAYBOOK_V2.md` được
    preflight liệt kê nhưng không có `id` trong kho tri thức, nên muse không có
    cách nào tải). Đọc file lỗi thì trả chuỗi rỗng — preflight không được sập vì
    thiếu một tài liệu.
    """
    try:
        return (Path(__file__).resolve().parents[2] / BRIEF_DOC).read_text(
            encoding="utf-8")
    except Exception:  # noqa: BLE001
        return ""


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
        "brief": BRIEF,
        "report_line": REPORT_LINE,
        "ack_endpoint": "/api/v1/muse/preflight",
        "docs": [
            {"path": "docs/MUSE_PLAYBOOK_V2.md", "version": "v2", "single_source_of_truth": True},
            {
                "path": BRIEF_DOC,
                "version": BRIEF,
                "endpoint": "/api/v1/muse/brief",
                # Chặn mọi việc: đây là luật "xong việc phải kéo việc kế tiếp".
                # Muse không đọc thì nó dừng sau task đầu và owner phải poke tay.
                "blocks": "work/next + upload + review",
                "note": "Bắt buộc. Ack bằng {\"brief\": \"" + BRIEF + "\"}.",
            },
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
        and _topic_rubric_accepted(row.get("topic_rubric"))
    )
    if row and float(row.get("expires_at") or 0) > now:
        has_v2 = row.get("playbook") == PLAYBOOK_V2
        # Mọi REQUIRED phải khớp — KỂ CẢ khi đã ack playbook.
        #
        # Bản cũ viết `missing = [] if has_v2 else [...]`, nên ack playbook một
        # dòng là đi qua cửa mà không cần ack gì khác. Đó đúng là lỗ làm brief
        # "xong việc phải kéo việc kế tiếp" không bao giờ tới được muse: ack
        # playbook có sẵn từ trước, brief thêm sau, nên brief không chặn ai.
        missing = [k for k, v in REQUIRED.items() if row.get(k) != v]
        if strict_v2 and not has_v2:
            missing = [*missing, "playbook"]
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
        # Chỉ nhét toàn văn brief khi CHƯA qua cửa. Kèm ở đây để `work/next` trả
        # `preflight_required` là muse đọc được luật ngay trong chính câu trả lời
        # của lần poll đó — không phải đi tìm file, không phải nhớ endpoint.
        "brief_text": brief_text(),
    }


def ack(store, identity: str, body: dict[str, Any]) -> dict[str, Any]:
    _ensure(store)
    pb_val = str(body.get("playbook") or "").strip()
    brief_val = str(body.get("brief") or "").strip()
    topic_val = str(body.get("topic_rubric") or "").strip() or None
    if topic_val is not None and not _topic_rubric_accepted(topic_val):
        raise PreflightError(
            422,
            f"topic_rubric phải là '{TOPIC_RUBRIC}' (đọc {TOPIC_RUBRIC_DOC}).",
            "invalid_preflight",
        )
    if brief_val and brief_val != BRIEF:
        raise PreflightError(
            422,
            f"brief phải là '{BRIEF}' (đọc {BRIEF_DOC}).",
            "invalid_preflight",
        )
    strict_v2 = os.environ.get("VIDEO_PREFLIGHT_V2_STRICT") == "1"
    if pb_val == PLAYBOOK_V2:
        # Ack playbook KHÔNG đủ. Brief là luật vận hành ("xong việc phải kéo việc
        # kế tiếp"); nếu ack playbook đi qua cửa mà bỏ brief thì muse vẫn dừng
        # sau task đầu và owner vẫn phải poke tay — đúng thứ brief sinh ra để chặn.
        if brief_val != BRIEF:
            raise PreflightError(
                422,
                f"Thiếu brief. Đọc {BRIEF_DOC} (GET /api/v1/muse/brief) rồi gửi "
                f'{{"playbook": "{PLAYBOOK_V2}", "brief": "{BRIEF}"}}.',
                "brief_required",
            )
        now = time.time()
        expires = now + ACK_TTL_SEC
        store.execute(
            "INSERT INTO muse_preflight (identity,read_sop,read_contract,gate,rubric,playbook,topic_rubric,brief,acked_at,expires_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(identity) DO UPDATE SET "
            "read_sop=excluded.read_sop, read_contract=excluded.read_contract, "
            "gate=excluded.gate, rubric=excluded.rubric, playbook=excluded.playbook, "
            "topic_rubric=COALESCE(excluded.topic_rubric, muse_preflight.topic_rubric), "
            "brief=excluded.brief, "
            "acked_at=excluded.acked_at, expires_at=excluded.expires_at",
            (
                identity, REQUIRED["read_sop"], REQUIRED["read_contract"],
                REQUIRED["gate"], REQUIRED["rubric"], PLAYBOOK_V2, topic_val,
                BRIEF, now, expires,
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
        "INSERT INTO muse_preflight (identity,read_sop,read_contract,gate,rubric,playbook,topic_rubric,brief,acked_at,expires_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(identity) DO UPDATE SET "
        "read_sop=excluded.read_sop, read_contract=excluded.read_contract, "
        "gate=excluded.gate, rubric=excluded.rubric, playbook=excluded.playbook, "
        "topic_rubric=COALESCE(excluded.topic_rubric, muse_preflight.topic_rubric), "
        "brief=excluded.brief, "
        "acked_at=excluded.acked_at, expires_at=excluded.expires_at",
        (
            identity, REQUIRED["read_sop"], REQUIRED["read_contract"],
            REQUIRED["gate"], REQUIRED["rubric"], None, topic_val,
            BRIEF, now, expires,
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
        and _topic_rubric_accepted(row.get("topic_rubric"))
    ):
        if str(row.get("topic_rubric") or "") != TOPIC_RUBRIC and identity not in _LEGACY_WARNED:
            _LEGACY_WARNED.add(identity)
            logger.warning(
                "preflight: %s còn ack %s (legacy) — cần đọc lại %s và ack %s",
                identity, row.get("topic_rubric"), TOPIC_RUBRIC_DOC, TOPIC_RUBRIC,
            )
        return
    raise PreflightError(
        428,
        f"Phải đọc {TOPIC_RUBRIC_DOC} rồi ack `topic_rubric: \"{TOPIC_RUBRIC}\"` "
        "(gửi kèm preflight) trước khi chấm đề xuất. Guide nêu mốc điểm từng trục, "
        "sàn hook, cách dùng bằng chứng outlier/heat, và luật phản biện chéo.",
        "topic_rubric_required",
    )
