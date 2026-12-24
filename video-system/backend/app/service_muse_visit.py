"""Điểm đến của muse — "tôi tới rồi, có gì cho tôi không?" trong MỘT request.

Vấn đề đo được trên prod (2026-12-13 22:5x):
- 55 danh tính, **0 con** gửi heartbeat trong 5 phút → dashboard trống.
- Nhưng hàng đợi **không** trống: 177 signal `new` đang chờ viết đề xuất, 2 trong
  số đó còn bị `muse-01` / `muse-05` giữ lease rồi biến mất.

Tức là muse **không tới**, chứ không phải "không có việc". Hai thứ đó cần hai
cách chữa khác nhau, và trước module này không có cửa nào để phân biệt.

Vì sao không dùng `/work/next` cho việc "ghé thăm":
`/work/next` là cửa **nhận** việc — nó claim (giữ lease) ngay khi trả. Một agent
chỉ muốn xem "có gì không" mà gọi nó sẽ giữ một signal 15 phút rồi bỏ đi, và
signal đó biến khỏi hàng đợi của 53 con còn lại. Đó đúng là vết tích còn trên
prod. Nên tách đôi:

    visit      → đọc, KHÔNG claim (module này)
    work/next  → claim, có lease, có trách nhiệm nộp

Thứ tự nguồn việc ở đây phải khớp `main.get_work_next`. Lệch một bậc là `visit`
báo "có việc" trong khi `work/next` trả `no_work` — muse tin visit một lần rồi
thôi tin.
"""
from __future__ import annotations

import os
from typing import Any

from .store import now

# Trần số signal liệt kê kèm — muse chỉ cần biết "có bao nhiêu", không cần cả 177.
SAMPLE_LIMIT = 5


def _one(store, sql: str, params: tuple = ()) -> int:
    row = store.query_one(sql, params)
    if not row:
        return 0
    value = row[0] if not isinstance(row, dict) else next(iter(row.values()))
    return int(value or 0)


def _safe_one(store, sql: str, params: tuple = ()) -> int:
    """`_one` cho bảng có thể CHƯA tồn tại (DB cũ / lần khởi tạo đầu).

    Visit là cửa đầu tiên muse gọi; nó không được 500 chỉ vì một module khác
    chưa tạo bảng của nó. Bảng thiếu = nguồn việc đó chưa mở = 0.
    """
    try:
        return _one(store, sql, params)
    except Exception:  # noqa: BLE001
        return 0


def _ready_buffer(store) -> int:
    """Số kịch bản đã sẵn sàng quay — dùng đúng định nghĩa của script factory.

    Gọi lại định nghĩa ở đây thay vì import để tránh vòng import
    (factory → proposals → …), nhưng công thức phải giữ y hệt
    `service_script_factory._ready_buffer_count`.
    """
    rows = store.query(
        "SELECT j.stage AS stage, i.status AS item_status "
        "FROM script_factory_jobs j LEFT JOIN items i ON i.id = j.item_id "
        "WHERE j.stage IN ('ready_for_production', 'promoted')"
    )
    active = 0
    for r in rows:
        if r["stage"] == "ready_for_production":
            active += 1
        elif r["item_status"] not in {"completed", "deleted", "published"}:
            active += 1
    return active


def _max_buffer() -> int:
    try:
        raw = os.environ.get("VIDEO_MAX_READY_SCRIPTS")
        if raw and raw.strip():
            return int(raw)
    except (TypeError, ValueError):
        pass
    return 2


def _active_item(store) -> str | None:
    """Job đang được bật sản xuất (FIFO, bỏ job đã completed/deleted).

    Sao lại y hệt `service_production_queue.active_item`; viết lại ở đây để
    `visit` không phải kéo cả board vào (và để đọc được mà không cần store
    có bảng production_queue).
    """
    try:
        row = store.query_one(
            "SELECT q.item_id AS item_id FROM production_queue q "
            "JOIN items i ON i.id = q.item_id "
            "WHERE q.enabled=1 AND q.finished_at IS NULL "
            "AND i.status NOT IN ('completed','deleted') "
            "ORDER BY q.enabled_at ASC, q.item_id ASC LIMIT 1"
        )
    except Exception:  # noqa: BLE001 — DB cũ chưa có bảng thì coi như không có job
        return None
    return row["item_id"] if row else None


def _holdings(store, caller: str, t: float) -> dict[str, Any]:
    """Những gì `caller` ĐANG giữ (lease còn sống) — để muse tự thấy mình ôm gì.

    Đây là nửa còn lại của câu "có việc làm luôn": một con ôm 3 signal rồi đi
    ngủ trông y hệt một con không có việc. Không đếm phần này thì owner không
    phân biệt được, và con đó cũng không biết mình đang nợ gì.
    """
    out: dict[str, Any] = {}
    out["signals"] = _safe_one(
        store,
        "SELECT COUNT(*) FROM topic_signals WHERE claimed_by=? AND status='new' "
        "AND claim_lease_until IS NOT NULL AND claim_lease_until > ?",
        (caller, t),
    )
    out["factory_jobs"] = _safe_one(
        store,
        "SELECT COUNT(*) FROM script_factory_jobs WHERE claimed_by=? "
        "AND claim_lease_until IS NOT NULL AND claim_lease_until > ?",
        (caller, t),
    )
    out["shadow_tasks"] = _safe_one(
        store,
        "SELECT COUNT(*) FROM shadow_prompt_tasks WHERE claimed_by=? "
        "AND claim_lease_until IS NOT NULL AND claim_lease_until > ?",
        (caller, t),
    )
    out["shots_to_draw"] = _safe_one(
        store,
        "SELECT COUNT(*) FROM shots WHERE claimed_by=? "
        "AND claim_lease_until IS NOT NULL AND claim_lease_until > ?",
        (caller, t),
    )
    out["keyframes"] = _safe_one(
        store,
        "SELECT COUNT(*) FROM shots WHERE keyframe_claimed_by=? "
        "AND keyframe_claim_lease_until IS NOT NULL AND keyframe_claim_lease_until > ?",
        (caller, t),
    )
    out["total"] = sum(int(v) for v in out.values())
    return out


def _blind_gate(store, caller: str) -> int:
    """Task chấm mù mở, không phải do chính caller vẽ, caller chưa chấm.

    Khớp `service_blind_gate.next_task`: nó lọc `status='open'`, bỏ task của
    chính mình (`_artifact_author == judge`), bỏ task đã có phiếu của judge.
    """
    try:
        return _one(
            store,
            "SELECT COUNT(*) FROM blind_gate_tasks t WHERE t.status='open' "
            "AND COALESCE(t.generator,'') != ? "
            "AND NOT EXISTS (SELECT 1 FROM blind_gate_scores s "
            "                WHERE s.task_id = t.task_id AND s.judge = ?)",
            (caller, caller),
        )
    except Exception:  # noqa: BLE001
        return 0


def _shadow_prompts(store, caller: str, t: float) -> int:
    """Prompt chờ chấm chéo. Có phanh toàn cục: quá nhiều lease sống thì thôi."""
    try:
        from . import service_shadow_prompt as sp

        busy = _one(
            store,
            "SELECT COUNT(*) FROM shadow_prompt_tasks WHERE status != 'done' "
            "AND claim_lease_until IS NOT NULL AND claim_lease_until > ?",
            (t,),
        )
        if busy >= int(getattr(sp, "MAX_ACTIVE_GLOBAL", 99)):
            return 0
        return _one(
            store,
            "SELECT COUNT(*) FROM shadow_prompt_tasks s WHERE s.status='needs_review' "
            "AND COALESCE(s.author,'') != ? "
            "AND NOT EXISTS (SELECT 1 FROM shadow_prompt_reviews r "
            "                WHERE r.task_id = s.task_id AND r.reviewer = ?)",
            (caller, caller),
        )
    except Exception:  # noqa: BLE001
        return 0


def _shot_work(store) -> tuple[str | None, int, int]:
    """(job đang bật, số shot cần vẽ, số shot cần chấm) — đọc, không claim."""
    item_id = _active_item(store)
    if not item_id:
        return None, 0, 0
    try:
        draw = _one(
            store,
            "SELECT COUNT(*) FROM shots WHERE item_id=? AND status != 'superseded' "
            "AND (video_hash IS NULL OR video_hash = '')",
            (item_id,),
        )
        review = _one(
            store,
            "SELECT COUNT(*) FROM shots WHERE item_id=? AND status != 'superseded' "
            "AND video_hash IS NOT NULL AND video_hash != ''",
            (item_id,),
        )
    except Exception:  # noqa: BLE001
        return item_id, 0, 0
    return item_id, draw, review


def _signal_pitch(store, t: float) -> tuple[int, list[dict[str, Any]]]:
    """Signal chưa ai giữ lease — đây là nguồn việc dồi dào nhất của hệ."""
    try:
        rows = store.query(
            "SELECT id, title, priority_score FROM topic_signals "
            "WHERE status='new' AND (claim_lease_until IS NULL OR claim_lease_until < ? "
            "OR claimed_by IS NULL) "
            "ORDER BY priority_score DESC, created_at DESC LIMIT ?",
            (t, SAMPLE_LIMIT),
        )
        total = _one(
            store,
            "SELECT COUNT(*) FROM topic_signals WHERE status='new' "
            "AND (claim_lease_until IS NULL OR claim_lease_until < ? OR claimed_by IS NULL)",
            (t,),
        )
    except Exception:  # noqa: BLE001
        return 0, []
    return total, [
        {"id": r["id"], "title": str(r["title"])[:120],
         "priority_score": r["priority_score"]}
        for r in rows
    ]


def _thumbnail_missing(store, item_id: str | None) -> bool:
    if not item_id:
        return False
    try:
        return _one(
            store, "SELECT COUNT(*) FROM todo_images WHERE item_id=? AND kind='thumbnail'",
            (item_id,),
        ) == 0
    except Exception:  # noqa: BLE001
        return False


def available(store, caller: str, t: float | None = None) -> dict[str, Any]:
    """Các nguồn việc đang mở, xếp ĐÚNG thứ tự `/work/next` sẽ phát.

    Trả `sources` (mọi nguồn, kể cả 0) để owner thấy cái gì cạn, và
    `total` = tổng việc thật sự lấy được ngay.
    """
    if t is None:
        t = now()

    sources: list[dict[str, Any]] = []

    def add(kind: str, count: int, reason: str, how: str,
            **extra: Any) -> None:
        sources.append({"kind": kind, "available": int(count), "reason": reason,
                        "take": "GET /api/v1/work/next", "how": how, **extra})

    add("blind_gate", _blind_gate(store, caller), "blind_gate",
        "Tải artifact_url, chấm theo RUBRIC_100 (hoặc RUBRIC_SPLIT_100 nếu kind=shot_split), POST score_endpoint.")

    try:
        from . import service_shot_split as shot_split

        ss_cnt = shot_split.available_draft_count(store)
    except Exception:  # noqa: BLE001
        ss_cnt = 0
    if ss_cnt:
        add("shot_split_draft", ss_cnt, "shot_split_draft",
            "Đề xuất bản split_plan.json (4–12s/shot con, đủ 100% narration) rồi POST submit_endpoint.")

    add("shadow_prompt_review", _shadow_prompts(store, caller, t),
        "shadow_prompt_review",
        "So sánh prompt_a / prompt_b, chọn bên giữ đúng chi tiết kể chuyện hơn.")

    item_id, draw, review = _shot_work(store)
    # `"no_work" if not draw else "no_work"` — bản cũ trả CÙNG một chuỗi cho cả
    # hai nhánh, nên một job có 5 shot chờ vẽ vẫn báo `reason=no_work`. Muse đọc
    # `sources` rồi kết luận "hết việc" trong khi `available=5` nằm ngay bên
    # cạnh. Đo trên prod 2026-12-14: pilot ISS có 5 shot chờ prompt mà visit vẫn
    # nói no_work.
    add("shot_draw", draw, "shot_draw" if draw else "no_work",
        "Vẽ keyframe/clip cho shot được giao (kèm regen_brief nếu có).",
        item_id=item_id)
    add("shot_review", review, "no_review_work",
        "Chấm clip đã có: đủ 2 phiếu pass mới xanh.", item_id=item_id)

    if _thumbnail_missing(store, item_id):
        add("thumbnail", 1, "needs_thumbnail",
            "Upload 1 ảnh 1280x720, kind=thumbnail. Thiếu thì không ráp được.")

    buffer_full = _ready_buffer(store) >= _max_buffer()
    try:
        critique = _one(store, "SELECT COUNT(*) FROM script_factory_jobs WHERE stage='needs_critique'")
        revision = _one(store, "SELECT COUNT(*) FROM script_factory_jobs WHERE stage='needs_revision'")
        write = _one(store, "SELECT COUNT(*) FROM script_factory_jobs WHERE stage='needs_script'")
        research = _one(store, "SELECT COUNT(*) FROM script_factory_jobs WHERE stage='needs_research'")
    except Exception:  # noqa: BLE001
        critique = revision = write = research = 0

    # Job đang bật còn shot chưa xong ⇒ khoá Nhà Máy Kịch Bản (critique, viết,
    # research, signal_pitch). `work/next` chặn y hệt; visit phải nói cùng một
    # sự thật, nếu không muse tin visit rồi gọi work/next chỉ để nhận no_work.
    prod_first = bool(item_id and _safe_one(
        store,
        "SELECT COUNT(*) FROM shots WHERE item_id=? AND status != 'superseded' "
        "AND (video_hash IS NULL OR video_hash = '' "
        "OR COALESCE(board_status, '') != 'green')",
        (item_id,),
    ))

    add("script_critique", 0 if prod_first else critique, "script_critique",
        "Phản biện kịch bản của muse khác; nêu chỗ hụt dẫn chứng, không viết lại.",
        gated_by="production_first" if prod_first else None)
    add("script_revision", 0 if prod_first else revision, "script_revision", "Sửa kịch bản theo finding.",
        gated_by="production_first" if prod_first else None)
    add("script_write", 0 if prod_first else write, "script_write", "Viết kịch bản từ research đã có.",
        gated_by="production_first" if prod_first else None)
    add("script_research", 0 if (buffer_full or prod_first) else research, "script_research",
        "Thu thập dẫn chứng cho đề tài đã duyệt.",
        gated_by=("production_first" if prod_first else ("buffer_full" if buffer_full else None)))

    pitch_total, pitch_sample = _signal_pitch(store, t)
    add("signal_pitch", 0 if (buffer_full or prod_first) else pitch_total, "signal_pitch",
        "Viết đề xuất long_video từ signal: cần paradox + ≥2 key_numbers có nguồn "
        "+ ≥2 visual_scenes, target_seconds ≥ 600.",
        gated_by=("production_first" if prod_first else ("buffer_full" if buffer_full else None)),
        sample=pitch_sample)

    total = sum(s["available"] for s in sources)
    return {"sources": sources, "total": total, "buffer_full": buffer_full,
            "production_first": prod_first}


def _next_action(sources: list[dict[str, Any]]) -> dict[str, Any] | None:
    for s in sources:
        if s["available"] > 0:
            return s
    return None


def snapshot(store, caller: str, t: float | None = None) -> dict[str, Any]:
    """Ảnh chụp hàng đợi cho một danh tính: có việc gì, đang nợ gì, làm gì tiếp."""
    if t is None:
        t = now()

    holdings = _holdings(store, caller, t)
    work = available(store, caller, t)
    action = _next_action(work["sources"])

    if holdings["total"] > 0:
        verdict = "you_are_holding"
        advice = (
            f"Bạn đang giữ {holdings['total']} việc chưa nộp. Làm xong và nộp trước, "
            "rồi hãy xin việc mới — giữ lease rồi bỏ đi làm nghẽn hàng đợi của "
            "những muse khác."
        )
    elif action is not None:
        verdict = "work_available"
        advice = (
            f"Có {action['available']} việc loại `{action['kind']}` đang mở. "
            f"Gọi {action['take']} để nhận đúng một việc (server giữ lease cho bạn)."
        )
    else:
        verdict = "queue_empty"
        advice = (
            "Hàng đợi đang cạn ở mọi nguồn. Báo `state=idle` rồi nghỉ; đừng gọi "
            "work/next liên tục — sẽ bị phanh 429."
        )

    return {
        "identity": caller,
        "at": t,
        "verdict": verdict,
        "advice": advice,
        "next_action": action,
        "available_total": work["total"],
        "sources": work["sources"],
        "holdings": holdings,
        "buffer_full": work["buffer_full"],
        "production_first": work.get("production_first", False),
    }


# Bảng + điều kiện nhả, khớp đúng bộ bảng mà `_holdings` đếm. Danh sách viết
# cứng (không nhận tên bảng từ ngoài): tên bảng đi thẳng vào SQL.
_RELEASE_TARGETS: tuple[tuple[str, str, str], ...] = (
    ("topic_signals", "AND status='new'", "signals"),
    ("script_factory_jobs", "", "factory_jobs"),
    ("shadow_prompt_tasks", "", "shadow_tasks"),
)


def release_held(store, caller: str) -> dict[str, int]:
    """Trả lại mọi việc `caller` đang giữ NGOÀI bảng `shots`.

    Vì sao cần: `board.release_claims_for_actor` chỉ nhả claim trong `shots`.
    Một con bỏ việc giữa chừng vẫn ghim signal / factory job tới hết lease, và
    không có cửa nào để trả sớm.

    Vì sao KHÔNG gọi hàm này ở `state=idle`: đo trên prod 2026-12-13, `muse-05`
    gửi heartbeat `idle` **4 giây sau khi vừa nhận việc** — `idle` là keepalive
    với agent đó, không phải "tôi đã xong". Nhả ở `idle` là giật việc khỏi tay
    con đang làm. Chỉ nhả khi `blocked` hoặc `release=true`.

    Bảng chưa tồn tại (DB cũ) thì bỏ qua, giống `_safe_one`: heartbeat không
    được 500 vì một module khác chưa tạo bảng.
    """
    out: dict[str, int] = {}
    for table, extra, key in _RELEASE_TARGETS:
        try:
            changed = store.execute(
                f"UPDATE {table} SET claimed_by=NULL, claim_lease_until=NULL "
                f"WHERE claimed_by=? {extra}",
                (caller,),
            )
            out[key] = int(changed or 0)
        except Exception:  # noqa: BLE001
            out[key] = 0
    out["total"] = out["signals"] + out["factory_jobs"] + out["shadow_tasks"]
    return out
