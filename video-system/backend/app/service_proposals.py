"""Muse proposals — đề xuất ý tưởng short từ muse agents, review chéo, chốt cho owner.

Luồng (milestone 2026-11-28):

    proposed (muse đẩy lên, tự schedule mỗi giờ)
      → under_review (3 reviewer bất kỳ trong pool, chấm mù, loại người đề xuất)
      → awaiting_owner (≥2/3 pass ≥9.5 → Telegram cho owner)
      → needs_script   (owner Duyệt qua web hoặc /duyet — hàng chờ ưu tiên)
    nhánh: rejected (không đủ pass / owner từ chối), expired (chờ owner quá hạn)

Tái dùng: pattern chấm mù N-reviewer của Shot Board (service_board.py) — chặn
tự chấm, chặn chấm lại, blind redact theo caller; scheduler daemon thread +
gate env (service_news); Telegram outbound đọc cùng VIDEO_TELEGRAM_BOT_TOKEN/
CHAT_ID (service_news._send_telegram) — chưa cấu hình thì im lặng, không lỗi.
"""
from __future__ import annotations

import html
import json
import logging
import os
import re
import threading
import time
from typing import Any

import httpx

from . import new_id, now
from . import service_daily_supply
from . import service_heat
from .config import resolve_style_profile
from .store import Store

logger = logging.getLogger("video-system.proposals")

PROPOSAL_STATUSES = (
    "proposed", "under_review", "awaiting_owner", "needs_script",
    "in_production", "rejected", "expired", "parked",
)
ALLOWED_MODES = ("news", "decode", "trailer", "long_video")
ALLOWED_LANGS = ("vi", "en")

DEDUPE_WINDOW_SEC = 72 * 3600

# Rubric 4 trục — server tính tổng, client KHÔNG được gửi score (Q3, mirror
# luật client_score_rejected của Shot Board). dimensions thiếu/giá trị sai → 422.
DIMENSION_LIMITS: dict[str, float] = {
    "hook": 3.0,
    "topicality": 3.0,
    "freshness": 2.0,
    "feasibility": 2.0,
}

LONG_DIMENSION_LIMITS: dict[str, float] = {
    "paradox_hook": 3.0,
    "visualizability": 3.0,
    "data_richness": 2.0,
    "evergreen_appeal": 2.0,
}


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(float(os.environ.get(name, "") or default))
    except (TypeError, ValueError):
        return default


def pass_score() -> float:
    return _env_float("VIDEO_PROPOSAL_PASS_SCORE", 9.5)


def long_pass_score() -> float:
    return _env_float("VIDEO_LONG_PROPOSAL_PASS_SCORE", 9.0)


def hook_floor() -> float:
    """Sàn cứng cho trục `hook` — mặc định 2.9.

    Rubric cũ chỉ so TỔNG với ngưỡng, nên hook 2,8/3 vẫn pass nếu ba trục kia cao —
    trục quyết định "người ta có bấm vào không" lại là trục duy nhất không có
    sàn. Đo 96 phiếu chấm đúng trục trên prod (snapshot 2026-12-13 09:50, toàn bộ
    là long_video nên trục là `paradox_hook`): tb 2,80, dồn vào 2,8 (44 phiếu) và
    2,9 (27 phiếu), chỉ 1/96 chạm trần 3,0 — tức gần như hằng số, không phân biệt
    được gì. Với sàn 2.5 luật này vô hại: lật 0 phiếu đang pass. Sàn 2.9 đúng chỗ
    phân bố tách đôi: 67/96 phiếu dưới sàn, 25/45 phiếu đang pass bị lật.
    Sàn này trả hook về đúng vai.
    """
    return _env_float("VIDEO_PROPOSAL_HOOK_FLOOR", 2.9)


def comment_min_chars() -> int:
    """Comment tối thiểu. 54/100 phiếu thật đang để trống hoàn toàn — không có
    lý do thì không có gì để review chéo, và owner không có chứng cứ để tin."""
    return _env_int("VIDEO_PROPOSAL_COMMENT_MIN", 40)


def scout_cooldown_sec() -> float:
    """Giãn cách tối thiểu giữa hai đề xuất của cùng một muse.

    MUSE_OPS_CONTRACT ghi "3 muse scout, cách nhau 20 phút" nhưng code cũ không
    có gì cả: muse-05 đẩy 12 đề xuất trong 15 phút, kho đầy nhanh hơn khâu chấm
    rút. Đặt mặc định đúng bằng con số tài liệu đã hứa.
    """
    return _env_float("VIDEO_PROPOSAL_SCOUT_COOLDOWN_SEC", 20 * 60)


def stale_review_hours() -> float:
    """Đề xuất chưa chốt (proposed/under_review) quá hạn này thì expire.

    `expire_stale` cũ CHỈ xử lý `awaiting_owner`, nên đề xuất chưa ai chấm hoặc
    kẹt 1 phiếu nằm lại vĩnh viễn — 93 cái tính đến 2026-12-13. Owner chốt 2
    tuần.
    """
    return _env_float("VIDEO_PROPOSAL_STALE_HOURS", 14 * 24)


def min_target_seconds() -> float:
    """Thời lượng tối thiểu để một đề xuất long_video được coi là ĐẠT.

    Owner chốt 2026-12-13: dưới 10 phút thì không đủ chỗ để kể một câu chuyện
    có nghịch lý, dẫn chứng và kết — 480s (8 phút) là quá ngắn, và đó là con số
    gần như mọi đề xuất đang dùng. Áp ở CẢ lúc tạo (để khỏi tốn một vòng chấm
    cho đề xuất chắc chắn trượt) và lúc chấm (đề xuất cũ đã nằm trong hàng).
    """
    return _env_float("VIDEO_PROPOSAL_MIN_SECONDS", 600.0)


def reviews_required() -> int:
    return max(1, _env_int("VIDEO_PROPOSAL_REVIEWS_REQUIRED", 3))


def pass_required() -> int:
    return max(1, _env_int("VIDEO_PROPOSAL_PASS_REQUIRED", 2))


def expire_hours() -> float:
    return _env_float("VIDEO_PROPOSAL_EXPIRE_HOURS", 12.0)


class ProposalError(Exception):
    def __init__(self, status_code: int, message: str, code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def _normalize_title(title: str) -> str:
    """Chuẩn hóa title để so trùng: thường hóa, bỏ dấu câu, gộp khoảng trắng."""
    t = (title or "").lower()
    t = re.sub(r"[^\w\s]", " ", t, flags=re.UNICODE)
    return re.sub(r"\s+", " ", t).strip()


def _priority_from_avg(avg: float | None) -> int:
    if avg is None:
        return 3
    if avg >= 9.8:
        return 1
    if avg >= pass_score():
        return 2
    return 3


class ProposalService:
    def __init__(self, store: Store, briefs=None) -> None:
        self.store = store
        self.briefs = briefs  # BriefService — cần cho convert_to_brief (Q6)
        self._ensure_long_columns()

    def _ensure_long_columns(self) -> None:
        try:
            cols = {r["name"] for r in self.store.query("PRAGMA table_info(muse_proposals)")}
            if not cols:
                return
            for col, col_def in (
                ("style_profile", "TEXT"),
                ("paradox", "TEXT"),
                ("key_numbers_json", "TEXT"),
                ("visual_scenes_json", "TEXT"),
                ("signal_id", "TEXT"),
                ("park_reason", "TEXT"),
            ):
                if col not in cols:
                    self.store.execute(f"ALTER TABLE muse_proposals ADD COLUMN {col} {col_def}")
        except Exception:
            pass
        # Cột/bảng daily supply (origin, supply_day, expire_at, heat_score,
        # delivered_at, proposal_supply_days) — ensure idempotent, bỏ qua nếu
        # bảng chưa tồn tại (giống _ensure_long_columns ở trên).
        try:
            service_daily_supply.ensure(self.store)
        except Exception:
            pass
        # heat_check trên phiếu chấm (Phase 1 heat gate) — audit reviewer đã khai
        # gì so với tier server tự tính.
        try:
            rcols = {r["name"] for r in self.store.query("PRAGMA table_info(muse_proposal_reviews)")}
            if rcols and "heat_check" not in rcols:
                self.store.execute("ALTER TABLE muse_proposal_reviews ADD COLUMN heat_check TEXT")
        except Exception:
            pass

    # -- helpers ---------------------------------------------------------------

    def _get(self, proposal_id: str) -> dict:
        row = self.store.query_one(
            "SELECT * FROM muse_proposals WHERE id=?", (proposal_id,)
        )
        if not row:
            raise ProposalError(404, f"Proposal {proposal_id} not found.", "proposal_not_found")
        return row

    # -- heat gate helpers (Phase 1) -------------------------------------------

    def _heat_mode(self) -> str:
        """off | shadow | on — đọc config/env mỗi lần gọi để kill-switch tức thì."""
        try:
            mode = str(service_heat.load_heat_config().get("mode") or "shadow").strip().lower()
        except Exception:  # noqa: BLE001 — config lỗi → mặc định an toàn
            mode = "shadow"
        return mode if mode in {"off", "shadow", "on"} else "shadow"

    def _stored_heat(self, signal_id: str | None) -> dict[str, Any] | None:
        """Heat đã lưu trong topic_signals (không gọi mạng); None nếu chưa chấm."""
        if not signal_id:
            return None
        try:
            service_heat.ensure_heat_columns(self.store)
            row = self.store.query_one(
                "SELECT heat_score, heat_json, heat_checked_at FROM topic_signals WHERE id=?",
                (signal_id,),
            )
        except Exception:  # noqa: BLE001
            return None
        if not row or row.get("heat_checked_at") is None:
            return None
        try:
            score = float(row.get("heat_score") or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        data: dict[str, Any] = {}
        raw_json = row.get("heat_json")
        if raw_json:
            try:
                parsed = json.loads(raw_json)
                if isinstance(parsed, dict):
                    data = parsed
            except (TypeError, ValueError):
                data = {}
        cfg = service_heat.load_heat_config()
        data["score"] = round(score, 2)
        data["tier"] = service_heat.heat_tier(
            score, hot=cfg.get("hot_threshold"), warm=cfg.get("warm_threshold")
        )
        data.setdefault("breakdown", {})
        data.setdefault("sources", [])
        data["checked_at"] = row.get("heat_checked_at")
        return data

    def _current_heat(self, signal_id: str | None, *, force: bool = False) -> dict[str, Any]:
        """Heat hiện tại của signal: recompute nếu cache quá TTL (2h).

        Không có signal / signal lỗi → cold 0 điểm (không bao giờ raise để
        không làm đứt luồng chấm; lỗi mạng đã được refresh_heat trả cache cũ).
        """
        if signal_id:
            try:
                heat = service_heat.refresh_heat(self.store, signal_id, force=force)
                if isinstance(heat, dict):
                    return heat
            except Exception as exc:  # noqa: BLE001
                logger.warning("refresh_heat(%s) loi: %s", signal_id, exc)
                stored = self._stored_heat(signal_id)
                if stored is not None:
                    return stored
        return {
            "score": 0.0,
            "tier": "cold",
            "breakdown": {"errors": {"signal": "missing"}},
            "checked_at": now(),
            "sources": [],
        }

    def _claim_signal(self, signal_id: str, proposal_id: str, t: float) -> None:
        """CAS signal `new` → `proposed` và gắn proposal_id (xoá lease).

        Phải gọi BÊN TRONG transaction của proposal: CAS hỏng → raise để rollback
        luôn proposal vừa insert, không bao giờ có 2 proposal trên cùng signal.
        Idempotent: signal đã trỏ đúng proposal này thì bỏ qua.
        """
        sig = self.store.query_one(
            "SELECT id, status, proposal_id FROM topic_signals WHERE id=?", (signal_id,)
        )
        if not sig:
            raise ProposalError(404, f"Signal {signal_id} không tồn tại.", "signal_not_found")
        if sig["status"] == "proposed" and sig.get("proposal_id") == proposal_id:
            return
        ok = self.store.cas_update(
            "UPDATE topic_signals SET status='proposed', proposal_id=?, "
            "claimed_by=NULL, claim_lease_until=NULL, updated_at=? "
            "WHERE id=? AND status='new'",
            (proposal_id, t, signal_id),
        )
        if not ok:
            raise ProposalError(
                409,
                f"Signal {signal_id} đã thuộc proposal khác (status={sig['status']}).",
                "signal_taken",
            )

    def _close_signal_rejected(
        self, proposal_id: str, signal_id: str | None, t: float
    ) -> None:
        """Đóng signal khi proposal bị từ chối: status='rejected', GIỮ proposal_id
        để audit, nhả lease. Chỉ đụng signal còn thuộc proposal này (hoặc chưa gắn)
        — không giật signal của proposal khác. Idempotent. Gọi trong transaction."""
        sid = signal_id
        if not sid:
            row = self.store.query_one(
                "SELECT id FROM topic_signals WHERE proposal_id=? LIMIT 1", (proposal_id,)
            )
            sid = (row or {}).get("id")
        if not sid:
            return
        self.store.execute(
            "UPDATE topic_signals SET status='rejected', "
            "proposal_id=COALESCE(proposal_id, ?), claimed_by=NULL, "
            "claim_lease_until=NULL, updated_at=? "
            "WHERE id=? AND (proposal_id IS NULL OR proposal_id=?)",
            (proposal_id, t, sid, proposal_id),
        )

    def _reviews(self, proposal_id: str) -> list[dict]:
        rows = self.store.query(
            "SELECT * FROM muse_proposal_reviews WHERE proposal_id=? ORDER BY created_at ASC",
            (proposal_id,),
        )
        return [self._parse_review(r) for r in rows]

    def _parse_review(self, row: dict) -> dict[str, Any]:
        dims = json.loads(row["dimensions_json"]) if row.get("dimensions_json") else None
        return {
            "id": row["id"],
            "proposal_id": row["proposal_id"],
            "reviewer": row["reviewer"],
            "score": float(row["score"]),
            "dimensions": dims,
            "verdict": row["verdict"],
            "comment": row.get("comment"),
            "heat_check": row.get("heat_check"),
            "created_at": row["created_at"],
        }

    def _format_proposal(
        self, row: dict, caller: str | None = None, privileged: bool = False
    ) -> dict[str, Any]:
        """Blind theo luật C-4: điểm/review của người khác ẩn cho tới khi caller
        đã chấm proposal đó (manager/admin thấy hết). Sau khi chốt thì verdict
        tổng hiện với tất cả — progress (review_count) luôn hiện cho UI."""
        reviews = self._reviews(row["id"])
        settled = row["status"] in {
            "awaiting_owner", "needs_script", "in_production", "rejected", "expired", "parked",
        }
        caller_reviewed = (
            privileged or settled
            or (caller is not None and any(r["reviewer"] == caller for r in reviews))
        )
        visible_reviews = []
        for r in reviews:
            if caller_reviewed:
                visible_reviews.append(r)
            else:
                visible_reviews.append({
                    "id": r["id"],
                    "reviewer": r["reviewer"],
                    "created_at": r["created_at"],
                    "score": None,
                    "dimensions": None,
                    "verdict": None,
                    # Comment MỞ, số điểm ĐÓNG. Người chấm sau đọc được lý do để
                    # phản biện, nhưng không thấy con số để neo theo. Đây là chỗ
                    # review chéo thành khả thi: trước 2026-12-13 comment cũng bị
                    # ẩn nên mỗi người chấm một mình, và 54/100 phiếu để trống.
                    "comment": r.get("comment"),
                })
        def _json_list(raw_val: Any) -> list[Any]:
            if not raw_val:
                return []
            try:
                parsed = json.loads(raw_val)
                return parsed if isinstance(parsed, list) else []
            except (TypeError, ValueError):
                return []

        heat_score_raw = row.get("heat_score")
        heat_tier: str | None = None
        if heat_score_raw is not None:
            try:
                hcfg = service_heat.load_heat_config()
                heat_tier = service_heat.heat_tier(
                    float(heat_score_raw),
                    hot=hcfg.get("hot_threshold"),
                    warm=hcfg.get("warm_threshold"),
                )
            except (TypeError, ValueError):
                heat_tier = None

        return {
            "id": row["id"],
            "proposer": row["proposer"],
            "title": row["title"],
            "hook": row["hook"],
            "angle": row.get("angle"),
            "source_url": row.get("source_url"),
            "source_note": row.get("source_note"),
            "mode": row["mode"],
            "lang": row["lang"],
            "target_seconds": float(row["target_seconds"] or 60.0),
            "style_profile": row.get("style_profile"),
            "paradox": row.get("paradox"),
            "key_numbers": _json_list(row.get("key_numbers_json")),
            "visual_scenes": _json_list(row.get("visual_scenes_json")),
            "signal_id": row.get("signal_id"),
            "origin": row.get("origin") or "radar",
            "supply_day": row.get("supply_day"),
            "expire_at": row.get("expire_at"),
            "heat_score": heat_score_raw,
            "heat_tier": heat_tier,
            "park_reason": row.get("park_reason"),
            "delivered_at": row.get("delivered_at"),
            "status": row["status"],
            "priority": int(row["priority"] or 3),
            "signals": int(row["signals"] or 1),
            "brief_id": row.get("brief_id"),
            # `avg_score` cũng phải theo luật mù như `pass_count`: sau phiếu đầu
            # tiên `_settle` ghi avg vào row, nên người chưa chấm mà đọc được
            # avg là thấy ngay điểm của người trước.
            "avg_score": row.get("avg_score") if caller_reviewed else None,
            "review_count": int(row["review_count"] or 0),
            "pass_count": row.get("pass_count") if caller_reviewed else None,
            "reviews_required": reviews_required(),
            "pass_required": pass_required(),
            "reviews": visible_reviews,
            "reviews_visible": caller_reviewed,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # -- create + dedupe ---------------------------------------------------------

    def create_proposal(
        self, caller: str, payload: dict[str, Any], *, skip_cooldown: bool = False
    ) -> dict[str, Any]:
        """Muse đẩy đề xuất. Trùng ý (title chuẩn hóa hoặc source_url) trong 72h
        → gộp: signals +1 trên proposal cũ, trả deduped=true — cho thấy nhiều
        muse cùng nghĩ một ý thay vì tạo trùng.

        Daily supply (Phase 0): nếu payload có `evidence` → bắt buộc là scout,
        kiểm tra bằng chứng + quota ngày, tạo/khớp signal `muse_scout`, snapshot
        `heat_score` server-side vào proposal (`origin='muse_scout'`, `supply_day`).
        """
        # -- Daily supply evidence branch (chạy trước validate nội dung) --------
        evidence = payload.get("evidence")
        daily_cfg: dict[str, Any] | None = None
        evidence_url: str | None = None
        evidence_name: str | None = None
        evidence_observed: dict[str, Any] = {}
        evidence_extra: list[Any] | None = None
        evidence_original_title: str | None = None
        if evidence is not None:
            if not isinstance(evidence, dict):
                raise ProposalError(422, "evidence phải là object JSON.", "evidence_invalid")
            daily_cfg = service_daily_supply.load_daily_config()
            if not daily_cfg.get("enabled"):
                raise ProposalError(
                    409, "Tính năng daily supply đang tắt.", "daily_supply_disabled"
                )
            scouts = daily_cfg.get("scouts") or []
            if scouts and caller not in scouts:
                raise ProposalError(
                    403,
                    "Chỉ muse trong danh sách scout được nộp proposal daily.",
                    "not_a_scout",
                )
            ev_url = evidence.get("source_url")
            if not service_daily_supply.is_valid_http_url(ev_url):
                raise ProposalError(
                    422,
                    "evidence.source_url phải là URL http/https hợp lệ.",
                    "evidence_invalid",
                )
            ev_name = evidence.get("source_name")
            if not isinstance(ev_name, str) or not ev_name.strip():
                raise ProposalError(
                    422, "evidence.source_name là bắt buộc.", "evidence_invalid"
                )
            observed = evidence.get("observed")
            if observed is not None and not isinstance(observed, dict):
                raise ProposalError(422, "evidence.observed phải là object.", "evidence_invalid")
            extra_sources = evidence.get("extra_sources")
            if extra_sources is not None:
                if not isinstance(extra_sources, list):
                    raise ProposalError(
                        422, "evidence.extra_sources phải là list.", "evidence_invalid"
                    )
                for idx, item in enumerate(extra_sources):
                    if not isinstance(item, dict):
                        raise ProposalError(
                            422,
                            f"evidence.extra_sources[{idx}] phải là object.",
                            "evidence_invalid",
                        )
                    if not service_daily_supply.is_valid_http_url(item.get("source_url")):
                        raise ProposalError(
                            422,
                            f"evidence.extra_sources[{idx}].source_url phải là URL "
                            "http/https hợp lệ.",
                            "evidence_invalid",
                        )
                    item_name = item.get("source_name")
                    if not isinstance(item_name, str) or not item_name.strip():
                        raise ProposalError(
                            422,
                            f"evidence.extra_sources[{idx}].source_name là bắt buộc.",
                            "evidence_invalid",
                        )
            ev_title = evidence.get("title") or evidence.get("original_title")
            if ev_title is not None and not isinstance(ev_title, str):
                raise ProposalError(
                    422, "evidence.title phải là chuỗi (tiêu đề gốc của bài/video).",
                    "evidence_invalid",
                )
            evidence_original_title = (ev_title or "").strip()[:300] or None
            evidence_url = str(ev_url).strip()
            evidence_name = ev_name.strip()
            evidence_observed = observed if isinstance(observed, dict) else {}
            evidence_extra = extra_sources

        title = (payload.get("title") or "").strip()
        hook = (payload.get("hook") or "").strip()
        if not title or not hook:
            raise ProposalError(422, "title và hook là bắt buộc.", "validation_error")
        if len(title) > 300 or len(hook) > 600:
            raise ProposalError(422, "title ≤ 300 ký tự, hook ≤ 600 ký tự.", "validation_error")
        mode = (payload.get("mode") or "news").strip()
        if mode not in ALLOWED_MODES:
            raise ProposalError(422, f"mode phải là 1 trong {ALLOWED_MODES}.", "validation_error")
        lang = (payload.get("lang") or "en").strip()
        if lang not in ALLOWED_LANGS:
            raise ProposalError(422, f"lang phải là 1 trong {ALLOWED_LANGS}.", "validation_error")
        target_seconds = float(
            payload.get("target_seconds") or (720.0 if mode == "long_video" else 60.0)
        )
        if mode == "long_video":
            floor_sec = min_target_seconds()
            if not (floor_sec <= target_seconds <= 2400.0):
                raise ProposalError(
                    422,
                    f"long_video cần target_seconds >= {floor_sec:.0f}s (10 phút) và "
                    f"<= 2400s. Đề xuất {target_seconds:.0f}s là quá ngắn để kể được "
                    "một câu chuyện có nghịch lý, dẫn chứng và kết.",
                    "validation_error",
                )
        elif not (10.0 <= target_seconds <= 300.0):
            raise ProposalError(422, "target_seconds trong khoảng 10-300.", "validation_error")
        source_url = (payload.get("source_url") or "").strip() or None
        angle = (payload.get("angle") or "").strip() or None
        source_note = (payload.get("source_note") or "").strip() or None
        paradox = (payload.get("paradox") or "").strip() or None
        raw_signal_id = (payload.get("signal_id") or "").strip() or None
        # Có evidence → server tự tạo/khớp signal muse_scout, bỏ qua signal_id client gửi.
        signal_id = None if evidence is not None else raw_signal_id
        raw_sp = (payload.get("style_profile") or "").strip() or None
        style_profile = resolve_style_profile(raw_sp)["id"] if (raw_sp or mode == "long_video") else None
        key_numbers = payload.get("key_numbers")
        visual_scenes = payload.get("visual_scenes")
        if mode == "long_video":
            if not paradox:
                raise ProposalError(422, "long_video proposal bắt buộc có `paradox` (nghịch lý trung tâm).", "validation_error")
            if not isinstance(key_numbers, list) or len(key_numbers) < 2:
                raise ProposalError(422, "long_video proposal cần ít nhất 2 `key_numbers` có nguồn.", "validation_error")
            if not isinstance(visual_scenes, list) or len(visual_scenes) < 2:
                raise ProposalError(422, "long_video proposal cần ít nhất 2 `visual_scenes`.", "validation_error")

        if evidence is not None and daily_cfg is not None:
            # Round đã cutoff/delivered → không nhận proposal daily mới nữa
            # (plan §2: 17:00 chốt sổ; tránh proposal rơi sau giờ deliver).
            today_local = service_daily_supply.local_day(tz=daily_cfg.get("timezone"))
            try:
                round_row = self.store.query_one(
                    "SELECT status FROM proposal_supply_days WHERE day=?", (today_local,)
                )
            except Exception:  # noqa: BLE001 — bảng chưa có (DB cũ) → coi như chưa chốt
                round_row = None
            if round_row and str(round_row.get("status") or "open") in {"cutoff", "delivered"}:
                raise ProposalError(
                    409,
                    "Round daily hôm nay đã chốt (cutoff/delivered), không nhận proposal mới.",
                    "daily_round_closed",
                )
            # source_url hiệu lực: payload.source_url nếu có, không thì evidence.source_url.
            if source_url is not None and not service_daily_supply.is_valid_http_url(source_url):
                raise ProposalError(
                    422, "source_url phải là URL http/https hợp lệ.", "evidence_invalid"
                )
            source_url = source_url or evidence_url
            if daily_cfg.get("verify_url") and not service_daily_supply.verify_url(source_url):
                raise ProposalError(
                    422,
                    f"Không kiểm chứng được source_url: {source_url}",
                    "evidence_unverifiable",
                )

        cutoff = now() - DEDUPE_WINDOW_SEC
        title_norm = _normalize_title(title)
        existing = self.store.query_one(
            "SELECT id, signals FROM muse_proposals "
            "WHERE status IN ('proposed','under_review','awaiting_owner','needs_script') "
            "AND created_at >= ? AND ("
            "  (source_url IS NOT NULL AND source_url = ?) "
            "  OR title_norm = ?) "
            "ORDER BY created_at DESC LIMIT 1",
            (cutoff, source_url or "\0none", title_norm),
        )
        if existing:
            t = now()
            with self.store.transaction() as conn:
                conn.execute(
                    "UPDATE muse_proposals SET signals = signals + 1, updated_at = ? WHERE id = ?",
                    (t, existing["id"]),
                )
                # Đóng luôn signal vào proposal cũ — nếu signal đã trỏ đúng
                # proposal này thì no-op (vẫn deduped=True); nếu signal đã bị
                # proposal khác giữ thì 409 và rollback signals+1.
                if signal_id:
                    self._claim_signal(signal_id, existing["id"], t)
            return {
                "deduped": True,
                "proposal_id": existing["id"],
                "signals": int(existing["signals"]) + 1,
            }

        # Quota daily chạy SAU dedupe (gộp trùng không tiêu quota) và TRƯỚC
        # cooldown để thông báo đúng lý do khi đã hết lượt trong ngày.
        if evidence is not None and daily_cfg is not None:
            used = service_daily_supply.quota_used(self.store, caller, cfg=daily_cfg)
            quota = int(daily_cfg.get("quota_per_muse", 2))
            if used >= quota:
                raise ProposalError(
                    429,
                    f"Hôm nay {caller} đã nộp {used}/{quota} proposal daily. "
                    "Quota reset lúc 00:00 ngày mai (giờ local của hệ thống).",
                    "daily_quota_exceeded",
                )

        # Giãn cách giữa hai đề xuất MỚI của cùng một muse. Đặt sau nhánh dedupe
        # để gộp trùng vẫn chạy — chỉ chặn việc đẻ thêm ý mới liên tục. Không có
        # luật này thì một muse đẩy 12 đề xuất/15 phút trong khi khâu chấm không
        # theo kịp, và kho chỉ to ra.
        cd = scout_cooldown_sec()
        if cd > 0 and not skip_cooldown:
            last = self.store.query_one(
                "SELECT created_at FROM muse_proposals WHERE proposer=? "
                "ORDER BY created_at DESC LIMIT 1",
                (caller,),
            )
            if last and last.get("created_at"):
                wait = float(last["created_at"]) + cd - now()
                if wait > 0:
                    raise ProposalError(
                        429,
                        f"Mỗi muse scout chỉ đẩy một đề xuất mỗi {int(cd // 60)} phút "
                        f"(còn {int(wait // 60) + 1} phút). Dùng thời gian đó để CHẤM "
                        "đề xuất của người khác — khâu chấm mới là chỗ đang tắc.",
                        "scout_cooldown",
                    )

        heat_score = 0.0
        origin = "radar"
        supply_day: str | None = None
        new_signal_id: str | None = None
        if evidence is not None and daily_cfg is not None:
            res = service_daily_supply.create_muse_signal(
                self.store,
                caller=caller,
                title=title,
                source_url=source_url or evidence_url or "",
                source_name=evidence_name or caller,
                original_title=evidence_original_title,
                observed=evidence_observed,
                observed_at=evidence.get("observed_at"),
                extra_sources=evidence_extra,
                style_profile=style_profile or "stick_hero",
                summary=source_note or hook,
                cfg=daily_cfg,
            )
            signal_id = res["signal"]["id"]
            if not res.get("reused"):
                new_signal_id = signal_id
            heat_score = float((res.get("heat") or {}).get("score") or 0.0)
            origin = "muse_scout"
            supply_day = service_daily_supply.local_day(tz=daily_cfg.get("timezone"))

        pid = new_id("prop")
        t = now()
        try:
            with self.store.transaction() as conn:
                conn.execute(
                    "INSERT INTO muse_proposals (id,proposer,title,title_norm,hook,angle,"
                    "source_url,source_note,mode,lang,target_seconds,style_profile,paradox,"
                    "key_numbers_json,visual_scenes_json,signal_id,status,priority,"
                    "signals,origin,supply_day,heat_score,created_at,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'proposed',3,1,?,?,?,?,?)",
                    (
                        pid, caller, title, title_norm, hook, angle, source_url, source_note,
                        mode, lang, target_seconds, style_profile, paradox,
                        json.dumps(key_numbers, ensure_ascii=False) if key_numbers else None,
                        json.dumps(visual_scenes, ensure_ascii=False) if visual_scenes else None,
                        signal_id, origin, supply_day, heat_score, t, t,
                    ),
                )
                # Một signal chỉ thuộc một proposal. CAS hỏng → raise → rollback insert.
                if signal_id:
                    self._claim_signal(signal_id, pid, t)
        except Exception:
            # Signal vừa tạo mà proposal insert/claim hỏng → dọn để không mồ côi.
            # Chỉ xoá signal còn 'new' + chưa gắn proposal (không đụng signal đã bị claim).
            if new_signal_id:
                try:
                    self.store.execute(
                        "DELETE FROM topic_signals WHERE id=? AND status='new' "
                        "AND proposal_id IS NULL",
                        (new_signal_id,),
                    )
                except Exception as exc:  # noqa: BLE001 — dọn best-effort
                    logger.warning("khong don duoc signal moi %s: %s", new_signal_id, exc)
            raise
        return {"deduped": False, "proposal": self.get_proposal(pid, caller=caller)}

    # -- review dispatch ---------------------------------------------------------

    def next_review_proposal(self, caller: str) -> dict[str, Any]:
        """Dispatch kiểu board: loại proposal của chính mình, đã chấm; ưu tiên
        proposal đã có lượt chấm (chốt sớm) rồi đề xuất cũ nhất. B1: CAS giữ
        chỗ trước khi trả — reviewer khác gọi cùng lúc nhận đề xuất kế, không
        ai nhận trùng việc (hết lease tự trả hàng chờ). Hết việc trả
        no_review_proposal + retry_after_sec để vòng lặp agent biết nghỉ."""
        rows = self.store.query(
            "SELECT * FROM muse_proposals WHERE status IN ('proposed','under_review') "
            "ORDER BY created_at ASC"
        )
        tier_progress: list[dict] = []
        tier_open: list[dict] = []
        t_now = now()
        for row in rows:
            if row["proposer"] == caller:
                continue
            if self._has_reviewed(row["id"], caller):
                continue
            lease_until = row.get("claim_lease_until")
            if lease_until and float(lease_until) > t_now and row.get("claimed_by") != caller:
                continue
            reviews = self._reviews(row["id"])
            if len(reviews) < reviews_required():
                (tier_progress if reviews else tier_open).append(row)
        bucket = tier_progress + tier_open
        if not bucket:
            return {"proposal": None, "reason": "no_review_proposal", "retry_after_sec": 60}
        from .service_board import review_claim_lease_sec

        lease_until = t_now + review_claim_lease_sec()
        for row in bucket:
            claimed = self.store.cas_update(
                "UPDATE muse_proposals SET claimed_by=?, claim_lease_until=? "
                "WHERE id=? AND status IN ('proposed','under_review') "
                "AND (claim_lease_until IS NULL OR claim_lease_until < ? OR claimed_by = ?)",
                (caller, lease_until, row["id"], t_now, caller),
            )
            if claimed:
                h_mode = self._heat_mode()
                return {
                    "proposal": self._format_proposal(row, caller=caller),
                    "evidence": self._signal_evidence(row.get("signal_id")),
                    "heat_gate": {
                        "mode": h_mode,
                        "heat_check_required": h_mode != "off",
                    },
                    "reason": "awaiting_review",
                    "claim_lease_until": lease_until,
                }
        return {"proposal": None, "reason": "no_review_proposal", "retry_after_sec": 60}

    def _signal_evidence(self, signal_id: str | None) -> dict[str, Any] | None:
        """Bằng chứng sức hút của chủ đề, lấy từ signal gốc.

        `topic_signals` giữ số liệu thật của video đối thủ (views, median kênh,
        outlier_ratio) và heat score server tự tính (Phase 1). Không tự cộng
        điểm: đưa ra cho người chấm cân nhắc + bắt buộc khai `heat_check`
        (xem docs/TOPIC_RUBRIC.md mục 3).
        """
        if not signal_id:
            return None
        row = self.store.query_one(
            "SELECT metrics_json, source_kind, source_name FROM topic_signals WHERE id=?",
            (signal_id,),
        )
        if not row:
            return None
        try:
            m = json.loads(row.get("metrics_json") or "{}")
        except (TypeError, ValueError):
            m = {}
        if not isinstance(m, dict):
            m = {}
        heat: dict[str, Any] | None = None
        try:
            if self._heat_mode() != "off":
                heat = service_heat.refresh_heat(self.store, signal_id)
            else:
                heat = self._stored_heat(signal_id)
        except Exception as exc:  # noqa: BLE001 — lỗi heat không được chặn chấm
            logger.warning("heat evidence loi cho %s: %s", signal_id, exc)
            heat = self._stored_heat(signal_id)
        return {
            "source_kind": row.get("source_kind"),
            "source_name": row.get("source_name"),
            "views": m.get("views"),
            "channel_median_views": m.get("channel_median_views"),
            "outlier_ratio": m.get("outlier_ratio"),
            # `is True` chứ không `bool(...)`: bool("false") là True, và chuỗi
            # "false" trong JSON cũ sẽ biến thành bằng chứng ăn khách giả.
            "is_outlier": m.get("is_outlier") is True,
            "heat": heat,
        }

    def _has_reviewed(self, proposal_id: str, caller: str | None) -> bool:
        if not caller:
            return False
        row = self.store.query_one(
            "SELECT 1 AS ok FROM muse_proposal_reviews WHERE proposal_id=? AND reviewer=?",
            (proposal_id, caller),
        )
        return row is not None

    # -- submit review + settle --------------------------------------------------

    def submit_proposal_review(
        self,
        caller: str,
        proposal_id: str,
        dimensions: dict[str, float],
        comment: str | None = None,
        heat_check: str | None = None,
    ) -> dict[str, Any]:
        """Bọc `_submit_proposal_review_inner` để NHẢ CLAIM khi phiếu bị từ chối.

        Lượt chấm giữ claim 600s. Nếu validate hỏng (vd client cũ chưa cập nhật,
        thiếu comment) mà không nhả, đề xuất bị khoá khỏi người khác suốt 10
        phút cho mỗi lần thử — một client lỗi có thể chặn cả hàng chờ.
        """
        try:
            return self._submit_proposal_review_inner(
                caller, proposal_id, dimensions, comment, heat_check)
        except ProposalError:
            try:
                self.store.execute(
                    "UPDATE muse_proposals SET claimed_by=NULL, claim_lease_until=NULL "
                    "WHERE id=? AND claimed_by=?",
                    (proposal_id, caller),
                )
            except Exception:  # noqa: BLE001 — nhả claim không được che lỗi gốc
                logger.warning("khong nha duoc claim cho %s", proposal_id)
            raise

    def _submit_proposal_review_inner(
        self,
        caller: str,
        proposal_id: str,
        dimensions: dict[str, float],
        comment: str | None = None,
        heat_check: str | None = None,
    ) -> dict[str, Any]:
        """Chấm proposal bằng 4 trục — score do SERVER tính từ tổng trục (Q3).

        Client chỉ gửi dimensions {hook, topicality, freshness, feasibility};
        route đã chặn body chứa "score" (client_score_rejected). Giúp luật
        "2/3 pass ≥ 9.5" không thể lách bằng một con số khai ra."""
        row = self._get(proposal_id)
        if row["status"] not in {"proposed", "under_review"}:
            raise ProposalError(
                409, f"Proposal đã chốt ({row['status']}), không chấm tiếp được.",
                "proposal_settled",
            )
        if row["proposer"] == caller:
            raise ProposalError(403, "Người đề xuất không chấm proposal của chính mình.", "self_review")
        if self._has_reviewed(proposal_id, caller):
            raise ProposalError(409, "Caller đã chấm proposal này rồi.", "already_reviewed")
        is_long = row.get("mode") == "long_video"
        # Rubric chọn theo MODE, không theo hình dạng payload. Bản trước chọn
        # theo `any(k in dimensions for k in LONG_...)`, nên một đề xuất
        # long_video mà người chấm gửi bộ trục ngắn sẽ được chấm bằng rubric
        # ngắn — và sàn hook rơi vào `hook` do client tự đặt, còn `paradox_hook`
        # thì không bao giờ bị kiểm.
        limits = LONG_DIMENSION_LIMITS if is_long else DIMENSION_LIMITS
        if not isinstance(dimensions, dict) or not dimensions:
            raise ProposalError(
                422, f"dimensions bắt buộc đủ 4 trục: {sorted(limits)}.",
                "validation_error",
            )
        total = 0.0
        clean_dims: dict[str, float] = {}
        for key, limit in limits.items():
            if key not in dimensions:
                raise ProposalError(
                    422, f"Thiếu trục '{key}' — dimensions phải đủ {sorted(limits)}.",
                    "validation_error",
                )
            try:
                v = round(float(dimensions[key]), 2)
            except (TypeError, ValueError):
                raise ProposalError(422, f"Trục '{key}' phải là số.", "validation_error")
            if not (0.0 <= v <= limit):
                raise ProposalError(
                    422, f"Trục '{key}' trong khoảng 0-{limit}.", "validation_error",
                )
            clean_dims[key] = v
            total += v
        score = round(total, 1)
        cmt = " ".join(str(comment or "").split())
        if len(cmt) > 2000:
            raise ProposalError(422, "comment quá 2000 ký tự.", "comment_too_long")
        # Comment là chứng cứ, không phải tuỳ chọn. Người chấm sau đọc nó để
        # phản biện (review chéo); owner đọc nó để tin con số. 54/100 phiếu cũ
        # để trống hoàn toàn nên không có gì để đối chiếu.
        min_cmt = comment_min_chars()
        if len(cmt) < min_cmt:
            raise ProposalError(
                422,
                f"comment bắt buộc ≥ {min_cmt} ký tự — nêu CHỨNG CỨ cho điểm vừa "
                "cho: chi tiết nào trong nguồn làm hook mạnh/yếu, ai sẽ bấm vào và "
                "vì sao, và nếu có lượt chấm trước thì nói rõ đồng ý hay phản đối "
                "lý do của họ.",
                "comment_required",
            )
        threshold = long_pass_score() if is_long else pass_score()
        verdict = "pass" if score >= threshold else "fail"
        # Sàn cứng cho hook: tổng cao không cứu được một hook yếu. Trục này là
        # trục duy nhất nói về việc người xem có bấm hay không.
        floor = hook_floor()
        hook_val = clean_dims.get("hook", clean_dims.get("paradox_hook", 0.0))
        if hook_val < floor:
            verdict = "fail"
        # Sàn thời lượng: dưới 10 phút thì không đủ chỗ kể một câu chuyện có
        # nghịch lý, dẫn chứng và kết. CHỈ áp cho long_video — short 60s là
        # đúng thể loại của nó, không phải lỗi. Owner chốt 2026-12-13.
        target_sec = float(row.get("target_seconds") or 0.0)
        if is_long and target_sec < min_target_seconds():
            verdict = "fail"

        # -- Heat gate (Phase 1, D1/D2) ------------------------------------
        # mode shadow/on: phiếu bắt buộc khai `heat_check`; server tự tính heat
        # và đối chiếu — lệch → 422 (không cho đoán bừa). `not_hot` KHÔNG ép
        # verdict fail: cổng chặn nằm ở `_settle` (on → parked, shadow → chỉ
        # log would_park) để shadow đo được yield thật và parked còn đường
        # quay lại (thả signal về new + re-check heat). mode off: hành vi cũ.
        heat_mode = self._heat_mode()
        heat_check_norm: str | None = None
        raw_hc = str(heat_check or "").strip().lower()
        if heat_mode != "off":
            if raw_hc not in {"hot", "not_hot"}:
                raise ProposalError(
                    422,
                    "Thiếu `heat_check` bắt buộc — gửi \"hot\" hoặc \"not_hot\" khớp "
                    "với evidence.heat server đã tính (xem docs/TOPIC_RUBRIC.md mục 3).",
                    "heat_check_required",
                )
            heat_check_norm = raw_hc
            heat = self._current_heat(row.get("signal_id"))
            server_tier = str(heat.get("tier") or "cold")
            reviewer_hot = heat_check_norm == "hot"
            server_hot = server_tier == "hot"
            if reviewer_hot != server_hot:
                raise ProposalError(
                    422,
                    f"heat_check='{heat_check_norm}' lệch với server "
                    f"(tier={server_tier}, score={heat.get('score')}). "
                    "Đọc lại evidence.heat rồi gửi lại phiếu.",
                    "heat_check_mismatch",
                )
            try:
                self.store.execute(
                    "UPDATE muse_proposals SET heat_score=? WHERE id=?",
                    (float(heat.get("score") or 0.0), proposal_id),
                )
            except Exception:  # noqa: BLE001 — snapshot không được chặn phiếu
                pass
        elif raw_hc in {"hot", "not_hot"}:
            heat_check_norm = raw_hc

        rv_id = new_id("prv")
        t = now()
        with self.store.transaction() as conn:
            conn.execute(
                "INSERT INTO muse_proposal_reviews (id,proposal_id,reviewer,score,"
                "dimensions_json,verdict,comment,heat_check,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (rv_id, proposal_id, caller, score,
                 json.dumps(clean_dims, ensure_ascii=False),
                 verdict, cmt, heat_check_norm, t),
            )
        return self._settle(proposal_id, caller)

    def _settle(self, proposal_id: str, caller: str) -> dict[str, Any]:
        """Recompute sau mỗi lượt chấm: đủ pass → awaiting_owner + Telegram;
        đủ fail (không thể đạt 2/3) hoặc chấm đủ số lượt mà thiếu pass → rejected."""
        row = self._get(proposal_id)
        reviews = self._reviews(proposal_id)
        n = len(reviews)
        passes = sum(1 for r in reviews if r["verdict"] == "pass")
        fails = n - passes
        need_req = reviews_required()
        pass_req = pass_required()

        new_status: str | None = None
        avg = round(sum(r["score"] for r in reviews) / n, 2) if n else None
        heat_mode = self._heat_mode()
        heat: dict[str, Any] | None = None
        is_owner_request = (row.get("origin") or "") == "owner_request"
        if passes >= pass_req:
            if is_owner_request:
                # Owner đã trigger trực tiếp đề tài này: bỏ qua heat gate (không
                # cần bằng chứng nhu cầu), nhưng VẪN phải qua cổng chấm nội dung
                # 2/3 phiếu pass + sàn hook + sàn thời lượng như mọi proposal.
                new_status = "awaiting_owner"
            elif heat_mode == "off":
                new_status = "awaiting_owner"
            else:
                # Server tự tính lại heat (cache TTL 2h) — không tin phiếu.
                heat = self._current_heat(row.get("signal_id"))
                tier = str(heat.get("tier") or "cold")
                if heat_mode == "on":
                    new_status = "awaiting_owner" if tier == "hot" else "parked"
                else:  # shadow: chưa chặn, chỉ ghi log would_park để đo yield
                    if tier != "hot":
                        logger.warning(
                            "heat_gate would_park proposal=%s tier=%s score=%s (shadow)",
                            proposal_id, tier, heat.get("score"),
                        )
                    new_status = "awaiting_owner"
        elif fails > need_req - pass_req:  # mất khả năng đạt 2/3 pass → chốt sớm
            new_status = "rejected"
        elif n >= need_req:
            new_status = "rejected"

        t = now()
        if new_status:
            heat_score = row.get("heat_score")
            if isinstance(heat, dict) and heat.get("score") is not None:
                try:
                    heat_score = float(heat["score"])
                except (TypeError, ValueError):
                    pass
            with self.store.transaction() as conn:
                conn.execute(
                    "UPDATE muse_proposals SET status=?, avg_score=?, review_count=?, "
                    "pass_count=?, priority=?, decided_at=?, updated_at=?, "
                    "heat_score=COALESCE(?, heat_score), park_reason=?, "
                    "claimed_by=NULL, claim_lease_until=NULL WHERE id=?",
                    (new_status, avg, n, passes,
                     _priority_from_avg(avg) if new_status == "awaiting_owner" else row["priority"],
                     t, t, heat_score,
                     "heat_gate" if new_status == "parked" else None,
                     proposal_id),
                )
                # Chấm trượt → proposal rejected: đóng signal luôn, cùng nhánh với
                # reject_proposal. Không đóng thì signal kẹt 'proposed' và không
                # bao giờ được pitch lại, còn nếu thả về 'new' thì nội dung chết
                # lại quay về — cả hai đều sai.
                if new_status == "rejected":
                    self._close_signal_rejected(proposal_id, row.get("signal_id"), t)
                elif new_status == "parked":
                    # Parked vì thiếu bằng chứng nhu cầu: KHÔNG phải từ chối —
                    # thả signal về 'new' để pitch lại khi chủ đề nóng lên.
                    conn.execute(
                        "UPDATE topic_signals SET status='new', proposal_id=NULL, "
                        "claimed_by=NULL, claim_lease_until=NULL, updated_at=? "
                        "WHERE proposal_id=? AND status='proposed'",
                        (t, proposal_id),
                    )
            if new_status == "awaiting_owner":
                if is_owner_request:
                    # Owner request pass cổng chấm → tự duyệt luôn: needs_script
                    # + tạo script_factory job (needs_research) để muse viết kịch bản.
                    return self.approve_proposal(proposal_id, priority=1)
                self._notify_owner(proposal_id)
        else:
            with self.store.transaction() as conn:
                conn.execute(
                    "UPDATE muse_proposals SET status='under_review', review_count=?, "
                    "pass_count=?, avg_score=?, updated_at=?, claimed_by=NULL, "
                    "claim_lease_until=NULL WHERE id=?",
                    (n, passes, avg, t, proposal_id),
                )
        return self.get_proposal(proposal_id, caller=caller)

    def recheck_heat(self, proposal_id: str) -> dict[str, Any]:
        """Admin: tính lại heat (force) cho signal của proposal.

        Nếu proposal đang `parked` mà heat giờ đã `hot` → đưa lại awaiting_owner
        (relink signal về `proposed` nếu signal còn `new`) và báo owner.
        """
        row = self._get(proposal_id)
        signal_id = row.get("signal_id")
        if not signal_id:
            raise ProposalError(422, "Proposal không gắn signal nào để tính heat.", "no_signal")
        heat = service_heat.refresh_heat(self.store, signal_id, force=True)
        if not isinstance(heat, dict):
            raise ProposalError(404, f"Signal {signal_id} không tồn tại.", "signal_not_found")
        score = float(heat.get("score") or 0.0)
        tier = str(heat.get("tier") or "cold")
        t = now()
        promoted = False
        self.store.execute(
            "UPDATE muse_proposals SET heat_score=?, updated_at=? WHERE id=?",
            (score, t, proposal_id),
        )
        if row["status"] == "parked" and tier == "hot":
            with self.store.transaction() as conn:
                cur = conn.execute(
                    "UPDATE muse_proposals SET status='awaiting_owner', decided_at=?, "
                    "updated_at=?, park_reason=NULL WHERE id=? AND status='parked'",
                    (t, t, proposal_id),
                )
                if cur.rowcount:
                    promoted = True
                    conn.execute(
                        "UPDATE topic_signals SET status='proposed', proposal_id=?, "
                        "claimed_by=NULL, claim_lease_until=NULL, updated_at=? "
                        "WHERE id=? AND status='new'",
                        (proposal_id, t, signal_id),
                    )
            if promoted:
                self._notify_owner(proposal_id)
        return {"proposal": self.get_proposal(proposal_id), "heat": heat, "promoted": promoted}

    # -- owner decisions -----------------------------------------------------------

    def create_owner_request(self, payload: dict[str, Any], caller: str = "owner") -> dict[str, Any]:
        """Owner trigger trực tiếp 1 đề tài long_video (>15 phút).

        Tạo proposal `origin='owner_request'`, priority 1, không tiêu quota daily,
        không gắn signal/evidence. Proposal vẫn vào vòng blind review 3 muse chấm
        nội dung cực gắt (2/3 phiếu pass, tổng ≥9.0, sàn hook 2.9, comment ≥40);
        pass xong `_settle` bỏ qua heat gate và TỰ DUYỆT → needs_script + job
        script_factory (needs_research). Trượt chấm → rejected như bình thường.
        """
        if not isinstance(payload, dict):
            raise ProposalError(422, "Payload phải là object JSON.", "validation_error")
        mode = str(payload.get("mode") or "long_video").strip()
        if mode != "long_video":
            raise ProposalError(
                422, "Owner request chỉ hỗ trợ mode='long_video'.", "validation_error"
            )
        try:
            target = float(payload.get("target_seconds") or 0)
        except (TypeError, ValueError):
            raise ProposalError(422, "target_seconds phải là số.", "validation_error")
        if target <= 900.0:
            raise ProposalError(
                422,
                "Owner request phải dài HƠN 15 phút: target_seconds > 900 "
                "(đề xuất 1080 = 18 phút).",
                "validation_error",
            )
        clean = dict(payload)
        clean["mode"] = "long_video"
        clean["target_seconds"] = target
        clean.setdefault("style_profile", "3d_exploded")
        clean.pop("evidence", None)
        clean.pop("signal_id", None)
        res = self.create_proposal(caller, clean, skip_cooldown=True)
        pid = res["proposal"]["id"]
        if not res.get("deduped"):
            self.store.execute(
                "UPDATE muse_proposals SET origin='owner_request', priority=1, updated_at=? "
                "WHERE id=?",
                (now(), pid),
            )
        return {
            "deduped": bool(res.get("deduped")),
            "proposal": self.get_proposal(pid, privileged=True),
        }

    def approve_proposal(self, proposal_id: str, priority: int | None = None) -> dict[str, Any]:
        """Owner duyệt: awaiting_owner → needs_script (hàng chờ ưu tiên gen kịch bản)."""
        row = self._get(proposal_id)
        if row["status"] != "awaiting_owner":
            raise ProposalError(
                409, f"Chỉ duyệt được proposal đang awaiting_owner (hiện: {row['status']}).",
                "proposal_not_awaiting",
            )
        prio = int(priority) if priority is not None else int(row["priority"] or 3)
        if prio not in (1, 2, 3):
            raise ProposalError(422, "priority phải là 1, 2 hoặc 3.", "validation_error")
        t = now()
        with self.store.transaction() as conn:
            conn.execute(
                "UPDATE muse_proposals SET status='needs_script', priority=?, updated_at=? "
                "WHERE id=?",
                (prio, t, proposal_id),
            )
        out = self.get_proposal(proposal_id)
        if row.get("mode") == "long_video":
            try:
                from . import service_script_factory as script_factory
                job = script_factory.create_job_from_proposal(self.store, proposal_id, actor="owner")
                out["script_factory_job"] = job
            except Exception as exc:
                logger.warning("Failed to auto-create script_factory job for %s: %s", proposal_id, exc)
        return out

    def reject_proposal(self, proposal_id: str, reason: str | None = None) -> dict[str, Any]:
        row = self._get(proposal_id)
        # Idempotent: gọi lại trên proposal đã rejected chỉ cần bảo đảm signal
        # vẫn đóng (trường hợp lần trước chết giữa chừng), không raise.
        if row["status"] == "rejected":
            t = now()
            with self.store.transaction() as conn:
                self._close_signal_rejected(proposal_id, row.get("signal_id"), t)
            return self.get_proposal(proposal_id)
        if row["status"] not in {"awaiting_owner", "under_review", "proposed", "parked"}:
            raise ProposalError(
                409, f"Không từ chối được proposal ở trạng thái {row['status']}.",
                "proposal_not_rejectable",
            )
        t = now()
        with self.store.transaction() as conn:
            conn.execute(
                "UPDATE muse_proposals SET status='rejected', decided_at=?, updated_at=? "
                "WHERE id=?",
                (t, t, proposal_id),
            )
            # Đóng signal: rejected là trạng thái cuối, KHÔNG thả về 'new' —
            # nếu thả thì đúng nội dung vừa bị từ chối sẽ được pitch lại.
            self._close_signal_rejected(proposal_id, row.get("signal_id"), t)
        return self.get_proposal(proposal_id)

    def convert_to_brief(self, proposal_id: str, caller: str) -> dict[str, Any]:
        """Script-writer tiêu thụ hàng chờ (Q6): needs_script → in_production,
        tạo brief qua BriefService hiện có (mode calendar — owner đã duyệt đề
        xuất nên không quay lại vòng objection). Lần chuyển thứ hai → 409
        already_converted kèm brief_id cũ."""
        if self.briefs is None:
            raise ProposalError(500, "BriefService chưa được wire.", "briefs_not_wired")
        row = self._get(proposal_id)
        if row["status"] == "in_production" and row.get("brief_id"):
            raise ProposalError(
                409, f"Proposal đã chuyển sang brief {row['brief_id']} rồi.",
                "already_converted",
            )
        if row["status"] != "needs_script":
            raise ProposalError(
                409, f"Chỉ chuyển được proposal đang needs_script (hiện: {row['status']}).",
                "proposal_not_convertible",
            )
        brief = self.briefs.create(
            title=row["title"],
            created_by=caller,
            angle=(row.get("angle") or row["hook"] or "").strip() or None,
            target_duration_sec=max(60.0, min(3600.0, float(row["target_seconds"] or 60.0))),
            language=row["lang"] or "en",
            source_links=[row["source_url"]] if row.get("source_url") else None,
            approval_mode="calendar",
        )
        t = now()
        with self.store.transaction() as conn:
            conn.execute(
                "UPDATE muse_proposals SET status='in_production', brief_id=?, "
                "updated_at=? WHERE id=?",
                (brief["id"], t, proposal_id),
            )
        return {"brief_id": brief["id"], "brief": brief,
                "proposal": self.get_proposal(proposal_id)}

    def expire_stale(self) -> dict[str, Any]:
        """Scheduler gọi: awaiting_owner quá hạn → expired (owner không phản hồi).
        Mỗi proposal hết hạn được báo Telegram (Q4) — hết hạn im lặng là lỗ hổng
        quan sát: owner không biết pipeline đã ngừng chờ mình.

        Hạn chờ: `expire_at` nếu có (daily: delivered_at + expire_hours), còn lại
        radar dùng `decided_at + expire_hours`. Proposal daily chưa được giao
        digest (supply_day có, delivered_at NULL, expire_at NULL) KHÔNG bị expire
        trước khi owner kịp nhận bản tin.
        """
        t = now()
        expire_sec = expire_hours() * 3600.0
        # Miễn trừ "daily chưa giao digest" chỉ áp khi daily supply đang bật;
        # tắt tính năng giữa chừng → proposal daily cũ quay về hạn decided_at+12h
        # để không kẹt vĩnh viễn (QA finding M2).
        try:
            daily_enabled = bool(service_daily_supply.load_daily_config().get("enabled"))
        except Exception:  # noqa: BLE001
            daily_enabled = False
        rows = self.store.query(
            "SELECT * FROM muse_proposals WHERE status='awaiting_owner'"
        )
        due: list[dict[str, Any]] = []
        for r in rows:
            exp = r.get("expire_at")
            if (
                daily_enabled
                and r.get("supply_day") is not None
                and r.get("delivered_at") is None
                and exp is None
            ):
                continue
            deadline: float | None = None
            if exp is not None:
                try:
                    deadline = float(exp)
                except (TypeError, ValueError):
                    deadline = None
            elif r.get("decided_at") is not None:
                try:
                    deadline = float(r["decided_at"]) + expire_sec
                except (TypeError, ValueError):
                    deadline = None
            if deadline is not None and deadline < t:
                due.append(r)
        for r in due:
            with self.store.transaction() as conn:
                conn.execute(
                    "UPDATE muse_proposals SET status='expired', decided_at=?, updated_at=? WHERE id=?",
                    (t, t, r["id"]),
                )
                # Hết hạn chờ owner KHÔNG phải từ chối: thả signal về 'new' (xoá
                # back-link + lease) để chủ đề còn được pitch lại sau này.
                # Chỉ thả signal đang 'proposed' — không đụng in_production.
                conn.execute(
                    "UPDATE topic_signals SET status='new', proposal_id=NULL, "
                    "claimed_by=NULL, claim_lease_until=NULL, updated_at=? "
                    "WHERE proposal_id=? AND status='proposed'",
                    (t, r["id"]),
                )
            try:
                if self._telegram_configured():
                    self._send_telegram(
                        "⏰ <b>Đề xuất short HẾT HẠN chờ duyệt</b> "
                        f"(quá {expire_hours():g}h không phản hồi)\n"
                        f"📌 {r['title']}\n"
                        f"👤 đề xuất: {r['proposer']} · avg {r['avg_score']}\n"
                        f"🆔 <code>{r['id']}</code>\n"
                        f"Xem lại trong web: Short Studio → Inbox đề xuất (mục Đã từ chối / Quá hạn)."
                    )
            except Exception as exc:  # noqa: BLE001 — notify không được hỏng scheduler
                logger.warning("proposal expired notify failed: %s", exc)

        # Đề xuất CHƯA CHỐT: trước đây không có hạn nào. `expire_stale` cũ chỉ
        # nhìn `awaiting_owner`, nên đề xuất chưa ai chấm hoặc kẹt đúng 1 phiếu
        # nằm lại vĩnh viễn — 93 cái tính đến 2026-12-13, và đó mới là chỗ "chật"
        # thật sự, không phải mấy cái rejected. Owner chốt hạn 2 tuần.
        stale_cutoff = t - stale_review_hours() * 3600.0
        stale = self.store.query(
            "SELECT * FROM muse_proposals WHERE status IN ('proposed','under_review') "
            "AND COALESCE(updated_at, created_at) < ? "
            "AND (claim_lease_until IS NULL OR claim_lease_until < ?)",
            (stale_cutoff, t),
        )
        stale_expired = 0
        for r in stale:
            with self.store.transaction() as conn:
                # Guard theo status NGAY TRONG câu UPDATE: danh sách `stale` được
                # đọc ngoài transaction, nên giữa lúc đọc và lúc ghi có thể có
                # người vừa chấm xong và proposal đã sang awaiting_owner. Không
                # có guard thì câu này ghi đè trạng thái đó và một đề xuất ĐẠT
                # biến thành expired mà owner không hề được báo.
                cur = conn.execute(
                    "UPDATE muse_proposals SET status='expired', decided_at=?, "
                    "updated_at=?, claimed_by=NULL, claim_lease_until=NULL "
                    "WHERE id=? AND status IN ('proposed','under_review')",
                    (t, t, r["id"]),
                )
                if not cur.rowcount:
                    continue
                stale_expired += 1
                # Hết hạn KHÔNG phải từ chối: thả signal về 'new' để chủ đề còn
                # được pitch lại khi có góc mới.
                conn.execute(
                    "UPDATE topic_signals SET status='new', proposal_id=NULL, "
                    "claimed_by=NULL, claim_lease_until=NULL, updated_at=? "
                    "WHERE proposal_id=? AND status='proposed'",
                    (t, r["id"]),
                )
        if stale_expired:
            logger.info("expire_stale: %d de xuat chua chot qua han", stale_expired)
        return {"expired": len(due), "stale_expired": stale_expired}

    # -- queries -----------------------------------------------------------------

    def list_proposals(self, status: str | None = None) -> dict[str, Any]:
        if status and status not in PROPOSAL_STATUSES:
            raise ProposalError(422, f"status phải là 1 trong {PROPOSAL_STATUSES}.", "validation_error")
        if status:
            rows = self.store.query(
                "SELECT * FROM muse_proposals WHERE status=? ORDER BY priority ASC, created_at ASC",
                (status,),
            )
        else:
            rows = self.store.query(
                "SELECT * FROM muse_proposals ORDER BY "
                "CASE status WHEN 'awaiting_owner' THEN 0 WHEN 'under_review' THEN 1 "
                "WHEN 'proposed' THEN 2 WHEN 'needs_script' THEN 3 ELSE 4 END, "
                "priority ASC, created_at ASC",
            )
        return {"proposals": [self._format_proposal(r) for r in rows]}

    def get_proposal(
        self, proposal_id: str, caller: str | None = None, privileged: bool = False
    ) -> dict[str, Any]:
        row = self._get(proposal_id)
        return self._format_proposal(row, caller=caller, privileged=privileged)

    def needs_script_queue(self) -> dict[str, Any]:
        rows = self.store.query(
            "SELECT * FROM muse_proposals WHERE status='needs_script' "
            "ORDER BY priority ASC, created_at ASC",
        )
        return {"queue": [self._format_proposal(r) for r in rows], "total": len(rows)}

    # -- scheduler ----------------------------------------------------------------

    def start_expire_scheduler(self) -> threading.Thread | None:
        """Gate env VIDEO_PROPOSAL_SCHEDULER (mặc định bật, '0'/'false' để tắt).
        Tick 60s nhưng chỉ quét expire mỗi giờ (khóa theo giờ lịch)."""
        gate = os.environ.get("VIDEO_PROPOSAL_SCHEDULER", "1").strip().lower()
        if gate in {"0", "false", "no", "off"}:
            logger.info("proposal scheduler disabled (VIDEO_PROPOSAL_SCHEDULER=%s)", gate)
            return None
        state = {"last_hour": None}

        def _tick() -> None:
            hour_key = int(now() // 3600)
            if state["last_hour"] == hour_key:
                return
            state["last_hour"] = hour_key
            res = self.expire_stale()
            if res.get("expired"):
                logger.info("proposal scheduler: expired %s awaiting_owner", res["expired"])

        def _loop() -> None:
            while True:
                try:
                    _tick()
                except Exception as exc:  # noqa: BLE001
                    logger.exception("proposal scheduler error: %s", exc)
                time.sleep(60)

        th = threading.Thread(target=_loop, name="proposal-expire", daemon=True)
        th.start()
        return th

    # -- telegram ----------------------------------------------------------------

    def _telegram_configured(self) -> bool:
        return bool(
            os.environ.get("VIDEO_TELEGRAM_BOT_TOKEN", "").strip()
            and os.environ.get("VIDEO_TELEGRAM_CHAT_ID", "").strip()
        )

    def send_telegram_video(self, video_path, caption: str) -> bool:
        """Gửi MP4 qua Telegram sendVideo (B-T2, best-effort) — dùng khi
        downstream render xong short/track sinh ra từ proposal. Cap 48MB,
        quá lớn/quên cấu hình → False (caller fallback gửi link)."""
        if not self._telegram_configured():
            return False
        try:
            token = os.environ["VIDEO_TELEGRAM_BOT_TOKEN"].strip()
            chat_id = os.environ["VIDEO_TELEGRAM_CHAT_ID"].strip()
            size = os.path.getsize(video_path) if os.path.exists(video_path) else 0
            if not size or size > 48 * 1024 * 1024:
                logger.info("skip Telegram video upload: %d bytes (limit 48MB)", size)
                return False
            url = f"https://api.telegram.org/bot{token}/sendVideo"
            with httpx.Client(timeout=120.0) as client:
                with open(video_path, "rb") as f:
                    resp = client.post(url, data={
                        "chat_id": chat_id, "caption": caption[:1000],
                        "supports_streaming": "true",
                    }, files={"video": (os.path.basename(str(video_path)), f, "video/mp4")})
            resp.raise_for_status()
            return True
        except Exception as exc:  # noqa: BLE001 — video notify không làm fail flow
            logger.warning("send_telegram_video failed: %s", exc)
            return False

    def _send_telegram(self, text: str, reply_markup: dict | None = None) -> None:
        token = os.environ["VIDEO_TELEGRAM_BOT_TOKEN"].strip()
        chat_id = os.environ["VIDEO_TELEGRAM_CHAT_ID"].strip()
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        body: dict[str, Any] = {
            "chat_id": chat_id, "text": text,
            "parse_mode": "HTML", "disable_web_page_preview": True,
        }
        if reply_markup:
            body["reply_markup"] = reply_markup
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(url, json=body)
        resp.raise_for_status()

    def _notify_owner(self, proposal_id: str) -> None:
        """Gửi Telegram cho owner khi proposal đủ 2/3 pass. Telegram chưa cấu
        hình → log và bỏ qua (không làm hỏng flow chấm).

        notify_mode='daily' (mặc định) → proposal thuộc round daily (supply_day
        khác NULL) không gửi tin lẻ; owner nhận digest lúc deliver. Proposal
        radar (supply_day NULL) vẫn gửi tin lẻ như cũ.
        """
        try:
            row = self._get(proposal_id)
            if row.get("supply_day") is not None:
                try:
                    daily_cfg = service_daily_supply.load_daily_config()
                except Exception:  # noqa: BLE001 — config lỗi không chặn flow
                    daily_cfg = {}
                # Chỉ bỏ tin lẻ khi daily supply ĐANG BẬT + notify_mode='daily'.
                # Tắt tính năng giữa chừng (kill-switch) → quay về gửi tin lẻ như
                # cũ, tránh proposal daily cũ bị kẹt im lặng (QA finding M2).
                if daily_cfg.get("enabled") and daily_cfg.get("notify_mode", "daily") == "daily":
                    logger.info(
                        "proposal %s thuộc daily supply — bỏ qua tin lẻ (notify_mode=daily)",
                        proposal_id,
                    )
                    return
            if not self._telegram_configured():
                logger.info("proposal %s awaiting_owner (telegram chưa cấu hình)", proposal_id)
                return
            reviews = self._reviews(proposal_id)
            e = html.escape
            lines = [
                f"🛡 <b>Đề xuất short CHỜ DUYỆT</b> "
                f"({row['pass_count']}/{reviews_required()} pass ≥ {pass_score()})",
                f"📌 <b>{e(row['title'])}</b>",
                f"🎣 {e(row['hook'])}",
            ]
            if row.get("source_url"):
                lines.append(f"🔗 {e(row['source_url'])}")
            if row.get("heat_score") is not None:
                try:
                    h_score = float(row["heat_score"])
                    hcfg = service_heat.load_heat_config()
                    h_tier = service_heat.heat_tier(
                        h_score, hot=hcfg.get("hot_threshold"), warm=hcfg.get("warm_threshold")
                    )
                    lines.append(f"🔥 heat {h_score:g}/100 ({e(h_tier)})")
                except (TypeError, ValueError):
                    pass
            lines.append(
                f"👤 đề xuất: {e(row['proposer'])} · {e(row['mode'])}/{e(row['lang'])} "
                f"· ~{int(row['target_seconds'] or 60)}s · avg {row['avg_score']}"
            )
            for r in reviews:
                c = f" — {e(str(r['comment'])[:120])}" if r.get("comment") else ""
                lines.append(f"  • {e(r['reviewer'])}: {r['score']}/{r['verdict']}{c}")
            lines.append(
                f"\n✅ Duyệt: <code>/duyet {proposal_id}</code> · "
                f"❌ Từ chối: <code>/tuchoi {proposal_id} [lý do]</code>"
            )
            lines.append("(hoặc bấm nút dưới đây / nút Duyệt trong web: Short Studio → Inbox đề xuất)")
            # B-T1: 2 nút bấm trực tiếp thay câu lệnh (callback_query pp:ok/pp:no)
            markup = {"inline_keyboard": [[
                {"text": "✅ Duyệt → Cần kịch bản", "callback_data": f"pp:ok:{proposal_id}"},
                {"text": "❌ Từ chối", "callback_data": f"pp:no:{proposal_id}"},
            ]]}
            self._send_telegram("\n".join(lines), reply_markup=markup)
        except Exception as exc:  # noqa: BLE001 — notify phải không bao giờ làm đỏ flow
            logger.warning("proposal telegram notify failed: %s", exc)
