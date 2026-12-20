"""Automated Long-Form Script Factory (Component 0).

Dây chuyền tự động hút ý tưởng chất lượng cao + chia 3 vai Muse tách biệt:
  1. Signal Radar (topic_signals): YouTube Outliers + Hồ sơ gốc (NASA/CSB/SEC) + RSS
  2. Long-Video Pitch Arena (service_proposals mode='long_video') → Telegram /duyet
  3. 3-Role Script Factory (script_factory_jobs):
       needs_research  (Muse Researcher: Fact Ledger 2 nguồn + >=3 ảnh reference)
     → needs_script    (Muse Writer: Hook 4 câu + >=4 chương + shots + callout_spec)
     → needs_critique  (Muse Critic khác Writer: kiểm mù fact & retention >=90)
     ↔ needs_revision  (tối đa 2 vòng)
     → ready_for_production → promote_to_pipeline_v2 (tạo Item v2 + Show Bible khóa)
"""
from __future__ import annotations

import json
import logging
import os
import re
import statistics
import sys
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import httpx
import yaml

logger = logging.getLogger("video_system.script_factory")

from . import service_heat
from . import service_daily_supply
from . import service_overlays as overlays
from . import service_lease
from . import service_prompt_authoring as prompt_authoring
from . import service_show_bible as show_bible
from .config import CONFIG_DIR, resolve_style_profile
from .store import Store, new_id

AUTHORITATIVE_DOMAINS = (
    "nasa.gov", "esa.int", "csb.gov", "ntsb.gov", "sec.gov",
    "justice.gov", "faa.gov", "noaa.gov", "wikipedia.org",
    "nature.com", "science.org",
)
DEFAULT_LEASE_SEC = 1800
MAX_REVISIONS = 2
# Vòng đời của topic_signals. `new` mới được dispatch/pitch; `proposed` đã có
# proposal; `in_production` đã thành job; `rejected` là trạng thái cuối (không
# bao giờ quay lại `new` — đó là điều đóng vòng lặp lọc).
SIGNAL_STATUSES = ("new", "proposed", "in_production", "rejected")

_DDL_SIGNALS = """
CREATE TABLE IF NOT EXISTS topic_signals (
  id TEXT PRIMARY KEY,
  source_kind TEXT NOT NULL,
  source_name TEXT NOT NULL,
  title TEXT NOT NULL,
  title_norm TEXT NOT NULL,
  url TEXT,
  summary TEXT,
  metrics_json TEXT,
  style_profile TEXT NOT NULL,
  priority_score REAL NOT NULL DEFAULT 0.0,
  status TEXT NOT NULL DEFAULT 'new',
  claimed_by TEXT,
  claim_lease_until REAL,
  proposal_id TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
)
"""

_DDL_JOBS = """
CREATE TABLE IF NOT EXISTS script_factory_jobs (
  id TEXT PRIMARY KEY,
  proposal_id TEXT UNIQUE NOT NULL,
  brief_id TEXT,
  title TEXT NOT NULL,
  style_profile TEXT NOT NULL,
  language TEXT NOT NULL DEFAULT 'en',
  target_seconds REAL NOT NULL DEFAULT 720.0,
  stage TEXT NOT NULL DEFAULT 'needs_research',
  researcher TEXT,
  writer TEXT,
  critic TEXT,
  fact_ledger_json TEXT,
  references_json TEXT,
  script_json TEXT,
  critique_json TEXT,
  revision_count INTEGER NOT NULL DEFAULT 0,
  item_id TEXT,
  claimed_by TEXT,
  claim_lease_until REAL,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
)
"""


class ScriptFactoryError(Exception):
    def __init__(self, status_code: int, message: str, code: str = "script_factory_error") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


def ensure(store: Store) -> None:
    store.execute(_DDL_SIGNALS)
    store.execute(_DDL_JOBS)
    cols = {r["name"] for r in store.query("PRAGMA table_info(topic_signals)")}
    if "priority_score" not in cols:
        store.execute("ALTER TABLE topic_signals ADD COLUMN priority_score REAL NOT NULL DEFAULT 0.0")
    service_heat.ensure_heat_columns(store)
    store.execute(
        "CREATE INDEX IF NOT EXISTS idx_topic_signals_status "
        "ON topic_signals(status, priority_score DESC, created_at DESC)"
    )
    store.execute(
        "CREATE INDEX IF NOT EXISTS idx_script_factory_stage "
        "ON script_factory_jobs(stage, created_at)"
    )


def _normalize_title(title: str) -> str:
    t = (title or "").lower()
    t = re.sub(r"[^\w\s]", " ", t, flags=re.UNICODE)
    return re.sub(r"\s+", " ", t).strip()


def load_config(config_path: Path | None = None) -> dict[str, Any]:
    path = config_path or (CONFIG_DIR / "script_factory.yaml")
    if not path.exists():
        return {"buffer": {"max_ready_scripts": 2, "long_proposal_pass_score": 9.0}, "primary_feeds": [], "youtube_channels": {}}
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return data if isinstance(data, dict) else {}


def _is_authoritative_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return False
    if not host:
        return False
    if host.endswith(".gov") or host.endswith(".edu"):
        return True
    return any(host == d or host.endswith("." + d) for d in AUTHORITATIVE_DOMAINS)


# --------------------------------------------------------------------------- #
# 1. Signal Radar (ingest, dedupe, RSS/Atom scan)
# --------------------------------------------------------------------------- #

def ingest_signals(store: Store, signals: list[dict[str, Any]]) -> dict[str, Any]:
    ensure(store)
    t_now = time.time()
    added: list[dict[str, Any]] = []
    skipped = 0

    for sig in signals:
        if not isinstance(sig, dict):
            continue
        title = str(sig.get("title") or "").strip()
        if not title:
            continue
        url = str(sig.get("url") or "").strip() or None
        title_norm = _normalize_title(title)
        existing = store.query_one(
            "SELECT id FROM topic_signals WHERE (url IS NOT NULL AND url=?) OR title_norm=? LIMIT 1",
            (url or "\0none", title_norm),
        )
        if existing:
            skipped += 1
            continue

        style_profile = resolve_style_profile(sig.get("style_profile"))["id"]
        sid = new_id("sig")
        metrics = sig.get("metrics") or {}
        try:
            prio = float(
                sig.get("priority_score")
                if sig.get("priority_score") is not None
                else (metrics.get("outlier_ratio") or 0.0)
            )
        except (TypeError, ValueError):
            prio = 0.0
        store.execute(
            "INSERT INTO topic_signals "
            "(id,source_kind,source_name,title,title_norm,url,summary,metrics_json,"
            "style_profile,priority_score,status,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,'new',?,?)",
            (
                sid,
                str(sig.get("source_kind") or "rss").strip(),
                str(sig.get("source_name") or "manual").strip(),
                title[:300],
                title_norm,
                url,
                str(sig.get("summary") or "").strip()[:1200] or None,
                json.dumps(metrics, ensure_ascii=False),
                style_profile,
                round(prio, 3),
                t_now,
                t_now,
            ),
        )
        added.append(store.query_one("SELECT * FROM topic_signals WHERE id=?", (sid,)))  # type: ignore[arg-type]

    return {"added": len(added), "skipped": skipped, "signals": added}


def _clean_text(raw: str) -> str:
    import html as _html
    txt = _html.unescape(raw or "")
    txt = re.sub(r"<[^>]+>", " ", txt)
    return re.sub(r"\s+", " ", txt).strip()


def _parse_feed_xml(
    xml_text: str,
    source_kind: str,
    source_name: str,
    style_profile: str,
    limit: int = 12,
    outlier_multiplier: float = 1.8,
    min_views: int = 100000,
) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    items: list[dict[str, Any]] = []
    # RSS 2.0 <item>
    for el in root.findall(".//item")[:limit]:
        title = _clean_text(el.findtext("title") or "")
        link = (el.findtext("link") or "").strip()
        desc = _clean_text(el.findtext("description") or "")
        if title:
            items.append({
                "source_kind": source_kind,
                "source_name": source_name,
                "title": title,
                "url": link or None,
                "summary": desc[:800],
                "style_profile": style_profile,
                "priority_score": 1.5,
                "metrics": {"source_kind": source_kind},
            })
    if items:
        return items

    # Atom <entry> (bao gồm YouTube Atom + media:group/media:statistics)
    ns = {
        "atom": "http://www.w3.org/2005/Atom",
        "media": "http://search.yahoo.com/mrss/",
    }
    raw_entries: list[dict[str, Any]] = []
    for el in (root.findall(".//atom:entry", ns) or root.findall(".//entry"))[:15]:
        title = _clean_text(el.findtext("atom:title", namespaces=ns) or el.findtext("title") or "")
        if not title or "#shorts" in title.lower():
            continue
        link_el = el.find("atom:link", ns)
        if link_el is None:
            link_el = el.find("link")
        link = ((link_el.attrib.get("href") if link_el is not None else "") or "").strip()
        if "/shorts/" in link:
            continue
        summary = _clean_text(
            el.findtext("media:group/media:description", namespaces=ns)
            or el.findtext("atom:summary", namespaces=ns)
            or el.findtext("atom:content", namespaces=ns)
            or el.findtext("summary")
            or ""
        )
        stat_el = el.find("media:group/media:community/media:statistics", ns)
        views = None
        if stat_el is not None and stat_el.attrib.get("views"):
            try:
                views = int(stat_el.attrib["views"])
            except (TypeError, ValueError):
                views = None
        raw_entries.append({
            "title": title,
            "url": link or None,
            "summary": summary[:800],
            "views": views,
        })

    view_vals = [e["views"] for e in raw_entries if isinstance(e["views"], int) and e["views"] > 0]
    median_views = statistics.median(view_vals) if view_vals else 0.0

    for e in raw_entries[:limit]:
        views = e["views"]
        metrics: dict[str, Any] = {"source_kind": source_kind}
        prio = 1.5
        if isinstance(views, int) and median_views > 0:
            ratio = round(views / float(median_views), 2)
            is_outlier = (ratio >= outlier_multiplier) and (views >= min_views)
            metrics.update({
                "views": views,
                "channel_median_views": int(median_views),
                "outlier_ratio": ratio,
                "is_outlier": is_outlier,
            })
            prio = ratio * (10.0 if is_outlier else 2.0)
        items.append({
            "source_kind": source_kind,
            "source_name": source_name,
            "title": e["title"],
            "url": e["url"],
            "summary": e["summary"],
            "style_profile": style_profile,
            "priority_score": round(prio, 3),
            "metrics": metrics,
        })
    return items


def scan_sources(store: Store, config_path: Path | None = None, timeout_sec: float = 8.0) -> dict[str, Any]:
    ensure(store)
    cfg = load_config(config_path)
    collected: list[dict[str, Any]] = []
    source_results: list[dict[str, Any]] = []

    feeds_to_poll: list[tuple[str, str, str, str, float, int]] = []
    for f in cfg.get("primary_feeds") or []:
        if isinstance(f, dict) and f.get("url"):
            feeds_to_poll.append((
                "primary_feed",
                str(f.get("name") or "feed"),
                str(f["url"]),
                str(f.get("style_profile") or "3d_exploded"),
                1.8,
                0,
            ))
    yt_cfg = cfg.get("youtube_channels") or {}
    for sp, grp in yt_cfg.items():
        mult = float((grp or {}).get("outlier_multiplier", 1.8))
        min_v = int((grp or {}).get("min_views", 100000))
        for ch in (grp or {}).get("channels") or []:
            if isinstance(ch, dict) and ch.get("rss"):
                feeds_to_poll.append((
                    "youtube_channel",
                    str(ch.get("name") or "youtube"),
                    str(ch["rss"]),
                    str(sp),
                    mult,
                    min_v,
                ))

    with httpx.Client(
        timeout=timeout_sec,
        follow_redirects=True,
        headers={"User-Agent": "Mozilla/5.0 (compatible; VideoSystemScriptFactory/2.0)"},
    ) as client:
        for s_kind, s_name, url, sp, mult, min_v in feeds_to_poll:
            try:
                resp = client.get(url)
                resp.raise_for_status()
                parsed = _parse_feed_xml(
                    resp.text, s_kind, s_name, sp,
                    outlier_multiplier=mult, min_views=min_v,
                )
                collected.extend(parsed)
                source_results.append({"name": s_name, "ok": True, "fetched": len(parsed)})
            except Exception as exc:  # noqa: BLE001 — lỗi mạng không làm sập scan
                source_results.append({"name": s_name, "ok": False, "error": str(exc)[:140]})

    res = ingest_signals(store, collected)
    heat_enriched = 0
    heat_failed = 0
    try:
        heat_cfg = service_heat.load_heat_config(cfg)
    except Exception:  # noqa: BLE001 — lỗi đọc config heat không làm hỏng scan
        heat_cfg = {"enrich_on_scan": False}
    if heat_cfg.get("enrich_on_scan"):
        # Tối đa 40 signal/scan để lỗi mạng/rate-limit không kéo dài scheduler.
        for sig in res["signals"][:40]:
            try:
                service_heat.refresh_heat(store, sig["id"], cfg=heat_cfg)
                heat_enriched += 1
            except Exception as exc:  # noqa: BLE001 — enrich lỗi không làm sập scan
                heat_failed += 1
                logger.warning("heat enrich failed for signal %s: %s", sig.get("id"), exc)
    return {
        "added": res["added"],
        "skipped": res["skipped"],
        "sources": source_results,
        "heat_enriched": heat_enriched,
        "heat_failed": heat_failed,
    }


def list_signals(
    store: Store,
    status: str | None = None,
    limit: int = 50,
    tier: str | None = None,
) -> list[dict[str, Any]]:
    """Liệt kê signal; `status` lọc theo SIGNAL_STATUSES
    (new | proposed | in_production | rejected). Không truyền = tất cả.
    `tier` lọc theo heat (hot | warm | cold) dùng ngưỡng từ heat_gate config.

    Mỗi row trả kèm: `heat_score` (float), `heat_tier` (hot/warm/cold),
    `heat_json` (chuỗi JSON gốc trong DB, giữ nguyên) và `heat` (dict đã parse
    hoặc None) để client không phải tự parse.
    """
    ensure(store)
    if tier is not None and tier not in service_heat.HEAT_TIERS:
        raise ValueError(f"tier phải là 1 trong {service_heat.HEAT_TIERS}.")
    heat_cfg = service_heat.load_heat_config()
    hot_t = float(heat_cfg.get("hot_threshold", service_heat.HOT_THRESHOLD))
    warm_t = float(heat_cfg.get("warm_threshold", service_heat.WARM_THRESHOLD))

    where: list[str] = []
    params: list[Any] = []
    if status:
        where.append("status=?")
        params.append(status)
    if tier == "hot":
        where.append("heat_score >= ?")
        params.append(hot_t)
    elif tier == "warm":
        where.append("heat_score >= ? AND heat_score < ?")
        params.extend([warm_t, hot_t])
    elif tier == "cold":
        where.append("heat_score < ?")
        params.append(warm_t)
    sql = "SELECT * FROM topic_signals"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY priority_score DESC, created_at DESC LIMIT ?"
    params.append(int(limit))
    rows = store.query(sql, tuple(params))

    out: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        try:
            score = float(item.get("heat_score") or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        item["heat_score"] = score
        item["heat_tier"] = service_heat.heat_tier(score, hot=hot_t, warm=warm_t)
        raw_json = item.get("heat_json")
        parsed: dict[str, Any] | None = None
        if raw_json:
            try:
                val = json.loads(raw_json)
                parsed = val if isinstance(val, dict) else None
            except (TypeError, ValueError):
                parsed = None
        item["heat"] = parsed
        out.append(item)
    return out


# --------------------------------------------------------------------------- #
# 2. 3-Role Script Duel Jobs (Researcher -> Writer -> Critic -> Promote)
# --------------------------------------------------------------------------- #

def _format_job(row: dict[str, Any]) -> dict[str, Any]:
    def _jload(raw: Any, default: Any) -> Any:
        if not raw:
            return default
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return default

    return {
        "id": row["id"],
        "proposal_id": row["proposal_id"],
        "brief_id": row.get("brief_id"),
        "title": row["title"],
        "style_profile": row["style_profile"],
        "language": row["language"],
        "target_seconds": float(row.get("target_seconds") or 720.0),
        "stage": row["stage"],
        "researcher": row.get("researcher"),
        "writer": row.get("writer"),
        "critic": row.get("critic"),
        "fact_ledger": _jload(row.get("fact_ledger_json"), []),
        "references": _jload(row.get("references_json"), []),
        "script": _jload(row.get("script_json"), None),
        "critique": _jload(row.get("critique_json"), None),
        "revision_count": int(row.get("revision_count") or 0),
        "item_id": row.get("item_id"),
        "claimed_by": row.get("claimed_by"),
        "claim_lease_until": row.get("claim_lease_until"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_job(store: Store, job_id: str) -> dict[str, Any]:
    ensure(store)
    row = store.query_one("SELECT * FROM script_factory_jobs WHERE id=?", (job_id,))
    if not row:
        raise ScriptFactoryError(404, f"Không tìm thấy script job {job_id}.", "job_not_found")
    return _format_job(row)


def list_jobs(store: Store, stage: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    ensure(store)
    if stage:
        rows = store.query(
            "SELECT * FROM script_factory_jobs WHERE stage=? ORDER BY created_at DESC LIMIT ?",
            (stage, int(limit)),
        )
    else:
        rows = store.query(
            "SELECT * FROM script_factory_jobs ORDER BY created_at DESC LIMIT ?",
            (int(limit),),
        )
    return [_format_job(r) for r in rows]


def create_job_from_proposal(store: Store, proposal_id: str, actor: str = "owner") -> dict[str, Any]:
    ensure(store)
    existing = store.query_one(
        "SELECT * FROM script_factory_jobs WHERE proposal_id=?", (proposal_id,)
    )
    if existing:
        return _format_job(existing)

    prop = store.query_one("SELECT * FROM muse_proposals WHERE id=?", (proposal_id,))
    if not prop:
        raise ScriptFactoryError(404, f"Không tìm thấy proposal {proposal_id}.", "proposal_not_found")
    if prop.get("mode") != "long_video":
        raise ScriptFactoryError(
            422, f"Proposal {proposal_id} không phải mode='long_video'.", "not_long_video"
        )

    jid = new_id("sfj")
    t_now = time.time()
    sp = resolve_style_profile(prop.get("style_profile"))["id"]
    store.execute(
        "INSERT INTO script_factory_jobs "
        "(id,proposal_id,brief_id,title,style_profile,language,target_seconds,stage,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?,'needs_research',?,?)",
        (
            jid,
            proposal_id,
            prop.get("brief_id"),
            prop["title"],
            sp,
            prop.get("lang") or "en",
            float(prop.get("target_seconds") or 720.0),
            t_now,
            t_now,
        ),
    )
    if prop.get("signal_id"):
        # CAS từ `proposed` thôi: signal đã rejected/in_production không được
        # hồi sinh thành in_production (rejected là trạng thái cuối).
        moved = store.cas_update(
            "UPDATE topic_signals SET status='in_production', proposal_id=?, updated_at=? "
            "WHERE id=? AND status='proposed'",
            (proposal_id, t_now, prop["signal_id"]),
        )
        if not moved:
            logger.warning(
                "signal %s not moved to in_production for proposal %s (not 'proposed')",
                prop["signal_id"], proposal_id,
            )
    return get_job(store, jid)


def submit_research(store: Store, job_id: str, caller: str, body: dict[str, Any]) -> dict[str, Any]:
    ensure(store)
    row = store.query_one("SELECT * FROM script_factory_jobs WHERE id=?", (job_id,))
    if not row:
        raise ScriptFactoryError(404, f"Không tìm thấy script job {job_id}.", "job_not_found")
    if row["stage"] != "needs_research":
        raise ScriptFactoryError(
            409, f"Job đang ở giai đoạn {row['stage']}, không nhận research.", "invalid_stage"
        )

    ledger = body.get("fact_ledger")
    if not isinstance(ledger, list) or len(ledger) < 5:
        raise ScriptFactoryError(
            422, "`fact_ledger` bắt buộc >= 5 sự kiện/số liệu đã kiểm chứng.", "fact_ledger_too_small"
        )
    clean_ledger: list[dict[str, Any]] = []
    for i, item in enumerate(ledger, start=1):
        if not isinstance(item, dict):
            raise ScriptFactoryError(422, f"fact #{i} phải là object.", "invalid_fact")
        claim = str(item.get("claim") or "").strip()
        value = str(item.get("value") or "").strip()
        sources = item.get("sources")
        if not claim or not value:
            raise ScriptFactoryError(422, f"fact #{i} thiếu `claim` hoặc `value`.", "invalid_fact")
        if not isinstance(sources, list) or not sources:
            raise ScriptFactoryError(422, f"fact #{i} thiếu danh sách `sources`.", "invalid_fact")
        urls = [str(u).strip() for u in sources if str(u).strip()]
        has_auth = any(_is_authoritative_url(u) for u in urls)
        if len(urls) < 2 and not has_auth:
            raise ScriptFactoryError(
                422,
                f"fact #{i}: cần >= 2 nguồn độc lập HOẶC 1 nguồn gốc uy tín (.gov/NASA/CSB/SEC/Wikipedia).",
                "insufficient_sources",
            )
        clean_ledger.append({"claim": claim, "value": value, "sources": urls})

    refs = body.get("references")
    if not isinstance(refs, list) or len(refs) < 3:
        raise ScriptFactoryError(
            422, "`references` bắt buộc >= 3 tư liệu/ảnh thật cho Show Bible.", "references_too_few"
        )
    clean_refs: list[dict[str, Any]] = []
    for i, r in enumerate(refs, start=1):
        if not isinstance(r, dict) or not str(r.get("label") or "").strip():
            raise ScriptFactoryError(422, f"reference #{i} thiếu `label`.", "invalid_reference")
        clean_refs.append({
            "label": str(r["label"]).strip(),
            "era_or_subject": str(r.get("era_or_subject") or "").strip(),
            "url_or_note": str(r.get("url_or_note") or r.get("source_url") or "").strip(),
        })

    t_now = time.time()
    store.execute(
        "UPDATE script_factory_jobs SET researcher=?, fact_ledger_json=?, references_json=?, "
        "stage='needs_script', claimed_by=NULL, claim_lease_until=NULL, updated_at=? WHERE id=?",
        (
            caller,
            json.dumps(clean_ledger, ensure_ascii=False),
            json.dumps(clean_refs, ensure_ascii=False),
            t_now,
            job_id,
        ),
    )
    return get_job(store, job_id)


def _script_quality_errors(shots: list[dict[str, Any]], target_sec: float) -> list[str]:
    """Kiểm tra chất lượng tối thiểu cho kịch bản dài (> 15 phút = 900s).

    Chống script rỗng / lặp nội dung / tổng thời lượng không đủ target:
      - narration >= target_sec * 1.8 từ (~108 wpm tối thiểu)
      - tổng duration_sec các shot >= 95% target_sec
      - >= 80% số shot có narration riêng (không copy-paste)
    Kịch bản <= 900s giữ luật cũ (không áp hàm này).
    """
    errs: list[str] = []
    if target_sec <= 900.0:
        return errs
    narrs = [str(s.get("narration") or "").strip() for s in shots if isinstance(s, dict)]
    words = sum(len(n.split()) for n in narrs)
    min_words = int(target_sec * 1.8)
    if words < min_words:
        errs.append(
            f"narration {words} từ < tối thiểu {min_words} từ cho {target_sec:.0f}s (~108 wpm)"
        )
    total_dur = sum(float(s.get("duration_sec") or 12.0) for s in shots if isinstance(s, dict))
    if total_dur < target_sec * 0.95:
        errs.append(
            f"tổng duration_sec các shot {total_dur:.0f}s < 95% target {target_sec:.0f}s"
        )
    uniq = {" ".join(n.lower().split()) for n in narrs if n}
    if narrs and len(uniq) < max(1, int(len(narrs) * 0.8)):
        errs.append(f"narration lặp: chỉ {len(uniq)}/{len(narrs)} shot có nội dung riêng")
    return errs


def submit_script(store: Store, job_id: str, caller: str, body: dict[str, Any]) -> dict[str, Any]:
    ensure(store)
    row = store.query_one("SELECT * FROM script_factory_jobs WHERE id=?", (job_id,))
    if not row:
        raise ScriptFactoryError(404, f"Không tìm thấy script job {job_id}.", "job_not_found")
    if row["stage"] not in {"needs_script", "needs_revision"}:
        raise ScriptFactoryError(
            409, f"Job đang ở giai đoạn {row['stage']}, không nhận script.", "invalid_stage"
        )

    title = str(body.get("title") or row["title"]).strip()
    hook_4 = body.get("hook_4_sentences")
    if isinstance(hook_4, list):
        hook_list = [str(s).strip() for s in hook_4 if str(s).strip()]
    elif isinstance(hook_4, str):
        hook_list = [s.strip() for s in re.split(r"(?<=[.!?])\s+", hook_4.strip()) if s.strip()]
    else:
        hook_list = []
    if len(hook_list) < 4:
        raise ScriptFactoryError(
            422, "`hook_4_sentences` phải đủ 4 câu (giảm dần độ dài để giữ nhịp hook).", "invalid_hook"
        )

    chapters = body.get("chapters")
    if not isinstance(chapters, list) or len(chapters) < 4:
        raise ScriptFactoryError(
            422, "`chapters` cần >= 4 chương kèm `palette` và `lighting_mood` cho Show Bible.", "chapters_too_few"
        )
    era_anchor = str(body.get("era_anchor") or "").strip()
    cast_archetypes = body.get("cast_archetypes")
    if not era_anchor or not cast_archetypes:
        raise ScriptFactoryError(
            422, "Thiếu `era_anchor` hoặc `cast_archetypes` để khóa Show Bible.", "missing_show_bible_fields"
        )

    shots = body.get("shots")
    if not isinstance(shots, list) or len(shots) < 6:
        raise ScriptFactoryError(422, "`shots` cần >= 6 shot chi tiết.", "shots_too_few")

    ledger = json.loads(row.get("fact_ledger_json") or "[]")
    ledger_values = [str(f.get("value") or "").strip().lower() for f in ledger if f.get("value")]
    full_narration_low = " ".join(str(s.get("narration") or "") for s in shots if isinstance(s, dict)).lower()
    if ledger_values and not any(v in full_narration_low for v in ledger_values):
        raise ScriptFactoryError(
            422,
            "Kịch bản phải lồng ít nhất 1 số liệu/giá trị cụ thể từ `fact_ledger` của Researcher.",
            "fact_ledger_unused",
        )

    clean_shots: list[dict[str, Any]] = []
    for i, s in enumerate(shots, start=1):
        if not isinstance(s, dict):
            raise ScriptFactoryError(422, f"shot #{i} phải là object.", "invalid_shot")
        narr = str(s.get("narration") or "").strip()
        if not narr:
            raise ScriptFactoryError(422, f"shot #{i} thiếu `narration`.", "invalid_shot")
        cspec = s.get("callout_spec")
        if cspec:
            try:
                # P0-1: script gate dùng CÙNG luật strict với prompt authoring để
                # lỗi callout lộ ngay lúc viết kịch bản, không đợi tới prompt draft.
                cspec = overlays.validate_callout_spec(
                    cspec, strict=overlays.STRICT_CALLOUT_RULES)
            except overlays.OverlayError as exc:
                raise ScriptFactoryError(exc.status_code, f"shot #{i}: {exc.message}", exc.code)
        dur = float(s.get("duration_sec") or 12.0)
        clean_shots.append({
            "index": int(s.get("index") or i),
            "chapter_id": str(s.get("chapter_id") or "").strip() or None,
            "shot_type": str(s.get("shot_type") or "scene").strip(),
            "narration": narr,
            "duration_sec": max(4.0, dur),
            "callout_spec": cspec,
        })

    target_sec = float(row.get("target_seconds") or 720.0)
    q_errs = _script_quality_errors(clean_shots, target_sec)
    if q_errs:
        raise ScriptFactoryError(
            422,
            "Kịch bản chưa đạt chuẩn video dài >15 phút: " + "; ".join(q_errs)
            + ". Viết lại đủ nội dung: mỗi shot narration riêng, tổng thời lượng >= target.",
            "script_quality_unmet",
        )

    script_obj = {
        "title": title,
        "hook_4_sentences": hook_list[:6],
        "era_anchor": era_anchor,
        "cast_archetypes": cast_archetypes,
        "chapters": chapters,
        "visual_rules": body.get("visual_rules") or {},
        "shots": clean_shots,
    }
    t_now = time.time()
    store.execute(
        "UPDATE script_factory_jobs SET title=?, writer=?, script_json=?, stage='needs_critique', "
        "claimed_by=NULL, claim_lease_until=NULL, updated_at=? WHERE id=?",
        (title, caller, json.dumps(script_obj, ensure_ascii=False), t_now, job_id),
    )
    return get_job(store, job_id)


def submit_critique(
    store: Store, job_id: str, caller: str, body: dict[str, Any], auto_promote: bool = True
) -> dict[str, Any]:
    ensure(store)
    row = store.query_one("SELECT * FROM script_factory_jobs WHERE id=?", (job_id,))
    if not row:
        raise ScriptFactoryError(404, f"Không tìm thấy script job {job_id}.", "job_not_found")
    if row["stage"] != "needs_critique":
        raise ScriptFactoryError(
            409, f"Job đang ở {row['stage']}, không ở giai đoạn critique.", "invalid_stage"
        )
    if (row.get("writer") or "") == caller:
        raise ScriptFactoryError(
            403, "Writer không được tự phản biện kịch bản của chính mình.", "self_critique_forbidden"
        )

    verdict = str(body.get("verdict") or "").strip().lower()
    if verdict not in {"approve", "reject"}:
        raise ScriptFactoryError(422, "verdict phải là `approve` hoặc `reject`.", "invalid_verdict")

    fact_ok = bool(body.get("fact_check_passed"))
    try:
        ret_score = int(body.get("retention_score"))
    except (TypeError, ValueError):
        raise ScriptFactoryError(422, "Thiếu `retention_score` (0..100).", "invalid_critique")
    if not (0 <= ret_score <= 100):
        raise ScriptFactoryError(422, "retention_score phải nằm trong 0..100.", "invalid_critique")

    blocking = body.get("blocking_issues") or []
    if not isinstance(blocking, list):
        raise ScriptFactoryError(422, "`blocking_issues` phải là list.", "invalid_critique")
    fix_instructions = str(body.get("fix_instructions") or "").strip()

    min_ret = int((load_config().get("buffer") or {}).get("min_retention_score", 90))
    if verdict == "approve":
        # Chặn critic approve kịch bản dài mà thiếu nội dung / lặp / không đủ giờ.
        try:
            stored_script = json.loads(row.get("script_json") or "{}")
        except (TypeError, ValueError):
            stored_script = {}
        q_errs = _script_quality_errors(
            stored_script.get("shots") or [], float(row.get("target_seconds") or 720.0)
        )
        if q_errs:
            raise ScriptFactoryError(
                422,
                "Không thể approve — kịch bản chưa đạt chuẩn >15 phút: " + "; ".join(q_errs),
                "script_quality_unmet",
            )
        if not fact_ok or ret_score < min_ret or len(blocking) > 0:
            raise ScriptFactoryError(
                422,
                f"Không thể approve khi fact_check_passed={fact_ok}, retention_score={ret_score} (< {min_ret}), "
                f"hoặc còn {len(blocking)} blocking_issues.",
                "approve_conditions_not_met",
            )
        new_stage = "ready_for_production"
        new_rev = int(row.get("revision_count") or 0)
    else:
        if len(blocking) < 1 or len(fix_instructions) < 25:
            raise ScriptFactoryError(
                422,
                "Phiếu reject phải nêu >= 1 `blocking_issues` và `fix_instructions` >= 25 ký tự.",
                "reject_detail_required",
            )
        rev = int(row.get("revision_count") or 0)
        if rev < MAX_REVISIONS:
            new_stage = "needs_revision"
            new_rev = rev + 1
        else:
            new_stage = "needs_owner"
            new_rev = rev

    critique_obj = {
        "critic": caller,
        "verdict": verdict,
        "fact_check_passed": fact_ok,
        "retention_score": ret_score,
        "blocking_issues": blocking,
        "fix_instructions": fix_instructions,
        "reviewed_at": time.time(),
    }
    t_now = time.time()
    store.execute(
        "UPDATE script_factory_jobs SET critic=?, critique_json=?, stage=?, revision_count=?, "
        "claimed_by=NULL, claim_lease_until=NULL, updated_at=? WHERE id=?",
        (caller, json.dumps(critique_obj, ensure_ascii=False), new_stage, new_rev, t_now, job_id),
    )
    if new_stage == "ready_for_production" and auto_promote:
        return promote_to_pipeline_v2(store, job_id, actor=caller)
    return get_job(store, job_id)


def promote_to_pipeline_v2(store: Store, job_id: str, actor: str = "factory") -> dict[str, Any]:
    """Chuyển kịch bản đã chốt sang Job sản xuất Pipeline v2 + khóa sẵn Show Bible.

    Idempotent: job giữ chỗ `item_id` bằng CAS TRƯỚC khi tạo item. Nếu bước
    Show Bible/lock hỏng giữa đường, lần gọi sau là RESUME trên đúng item cũ —
    không tạo item thứ hai, không nhân đôi shots, và tự khóa nốt bible.
    """
    ensure(store)
    prompt_authoring.ensure(store)
    show_bible.ensure(store)

    row = store.query_one("SELECT * FROM script_factory_jobs WHERE id=?", (job_id,))
    if not row:
        raise ScriptFactoryError(404, f"Không tìm thấy script job {job_id}.", "job_not_found")
    # Đã promote trọn vẹn → trả nguyên trạng, không tạo gì thêm.
    if row.get("item_id") and row["stage"] == "promoted":
        return get_job(store, job_id)
    if row["stage"] not in {"ready_for_production", "promoted"}:
        raise ScriptFactoryError(
            409, f"Chỉ promote được job đã ready_for_production (hiện: {row['stage']}).", "invalid_stage"
        )

    script = json.loads(row.get("script_json") or "{}")
    shots = script.get("shots") or []
    if not shots:
        raise ScriptFactoryError(422, "Script rỗng, không thể tạo job sản xuất.", "empty_script")

    sp = resolve_style_profile(row["style_profile"])["id"]
    total_dur = sum(float(s.get("duration_sec") or 12.0) for s in shots)

    # 1. Giữ chỗ item_id bằng CAS. Thất bại = đã có người promote trước → resume
    #    trên item đó, KHÔNG tạo item mới.
    item_id = row.get("item_id")
    if not item_id:
        candidate = new_id("itm")
        claimed = store.cas_update(
            "UPDATE script_factory_jobs SET item_id=?, updated_at=? "
            "WHERE id=? AND item_id IS NULL",
            (candidate, time.time(), job_id),
        )
        if claimed:
            item_id = candidate
        else:
            fresh = store.query_one(
                "SELECT item_id FROM script_factory_jobs WHERE id=?", (job_id,)
            )
            item_id = (fresh or {}).get("item_id")
            if not item_id:
                raise ScriptFactoryError(
                    409, f"Không giữ được item_id cho job {job_id}.", "promote_claim_failed"
                )

    # 2. Tạo item + shots, resume-safe: INSERT OR IGNORE + đếm shots. Một
    #    transaction để không bao giờ có item mà thiếu shots.
    t_now = time.time()
    with store.transaction() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO items (id,title,type,status,language,style_lock_version,"
            "pipeline_version,total_shots,audio_duration_sec,created_at,updated_at) "
            "VALUES (?,?,'long_video','todo',?,?,?,?,?,?,?)",
            (
                item_id,
                script.get("title") or row["title"],
                row.get("language") or "en",
                sp,
                2,
                len(shots),
                round(total_dur, 3),
                t_now,
                t_now,
            ),
        )
        # Item cũ còn 'draft' (promote lần trước hỏng trước bước này) thì nâng
        # lên 'todo'. Dispatcher chỉ phát việc cho todo/awaiting_review/
        # generating/ready, nên để 'draft' là job chết dù có bật hàng đợi.
        conn.execute(
            "UPDATE items SET status='todo', updated_at=? WHERE id=? AND status='draft'",
            (t_now, item_id),
        )
        # Xếp chỗ trong hàng đợi nhưng ĐỂ TẮT: owner bật thì muse mới vào, và
        # FIFO của `production_queue` vẫn giữ job này sau job đang chạy.
        conn.execute(
            "INSERT INTO production_queue (item_id, enabled, enabled_at, enabled_by, "
            "finished_at, note) VALUES (?,0,NULL,NULL,NULL,'promoted from script factory') "
            "ON CONFLICT(item_id) DO NOTHING",
            (item_id,),
        )
        have_shots = conn.execute(
            "SELECT COUNT(*) FROM shots WHERE item_id=?", (item_id,)
        ).fetchone()[0]
        if not have_shots:
            cursor_sec = 0.0
            for s in shots:
                idx = int(s["index"])
                dur = float(s.get("duration_sec") or 12.0)
                s_end = round(cursor_sec + dur, 3)
                cs_json = json.dumps(s["callout_spec"], ensure_ascii=False) if s.get("callout_spec") else None
                conn.execute(
                    "INSERT OR IGNORE INTO shots (id,item_id,script_version,index_num,shot_type,narration,"
                    "audio_start_sec,audio_end_sec,status,prompt_status,motion_prompt,callout_spec_json,"
                    "created_at,updated_at) VALUES (?,?,1,?,?,?,?,?,'pending','needs_draft',?,?,?,?)",
                    (
                        new_id("sht"),
                        item_id,
                        idx,
                        s.get("shot_type") or "scene",
                        s["narration"],
                        round(cursor_sec, 3),
                        s_end,
                        s.get("motion_prompt"),
                        cs_json,
                        t_now,
                        t_now,
                    ),
                )
                cursor_sec = s_end

    # 3. Upsert & Lock Show Bible — chạy cả trên đường resume. Nếu bible đã khóa
    #    (lock xong nhưng UPDATE stage hỏng) thì bỏ qua, không upsert đè.
    bible = show_bible.get(store, item_id)
    if not (bible and bible.get("locked")):
        show_bible.upsert(
            store,
            item_id,
            {
                "style_profile": sp,
                "era_anchor": script.get("era_anchor") or "Consistent historical setting",
                "chapters": script.get("chapters") or [],
                "cast_archetypes": script.get("cast_archetypes") or [],
                "visual_rules": {
                    **(script.get("visual_rules") or {}),
                    "references": json.loads(row.get("references_json") or "[]"),
                    "fact_ledger_count": len(json.loads(row.get("fact_ledger_json") or "[]")),
                },
            },
            actor=actor,
        )
        show_bible.lock(store, item_id, actor=actor, allow_short=(len(shots) < 20))

    store.execute(
        "UPDATE script_factory_jobs SET stage='promoted', item_id=?, updated_at=? WHERE id=?",
        (item_id, time.time(), job_id),
    )
    return get_job(store, job_id)


# --------------------------------------------------------------------------- #
# 3. Buffer-Capped Work Dispatcher (Hook vào đáy work/next)
# --------------------------------------------------------------------------- #

def script_job_ttl_days() -> int:
    """TTL job kẹt (ngày), override bằng VIDEO_SCRIPT_JOB_TTL_DAYS. Mặc định 7."""
    raw = os.environ.get("VIDEO_SCRIPT_JOB_TTL_DAYS", "").strip()
    try:
        return max(1, int(float(raw))) if raw else 7
    except (TypeError, ValueError):
        return 7


def abandon_stale_jobs(store: Store, max_age_days: int = 7) -> int:
    """Đóng job kẹt: `needs_owner`/`needs_revision` quá TTL → stage='abandoned'.

    Trước đây job ở `needs_owner` không bao giờ được dispatch và không có TTL,
    nên nằm im mãi trong khi buffer vẫn báo còn chỗ. Hàm này chỉ đổi stage +
    xoá lease và ghi 1 event/job — KHÔNG xoá row audit. Idempotent: chạy lại
    không tìm thấy job nào còn ở stage cũ.
    """
    ensure(store)
    cutoff = time.time() - max(0, int(max_age_days)) * 86400.0
    rows = store.query(
        "SELECT * FROM script_factory_jobs "
        "WHERE stage IN ('needs_owner','needs_revision') AND updated_at < ?",
        (cutoff,),
    )
    abandoned = 0
    for row in rows:
        t_now = time.time()
        moved = store.cas_update(
            "UPDATE script_factory_jobs SET stage='abandoned', claimed_by=NULL, "
            "claim_lease_until=NULL, updated_at=? WHERE id=? AND stage=?",
            (t_now, row["id"], row["stage"]),
        )
        if not moved:
            continue
        try:
            age_days = round((t_now - float(row.get("updated_at") or t_now)) / 86400.0, 2)
        except (TypeError, ValueError):
            age_days = None
        store.execute(
            "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                new_id("evt"),
                row.get("item_id"),
                None,
                "script_job.abandoned",
                "janitor",
                json.dumps(
                    {
                        "job_id": row["id"],
                        "previous_stage": row["stage"],
                        "age_days": age_days,
                        "ttl_days": max_age_days,
                    },
                    ensure_ascii=False,
                ),
                t_now,
            ),
        )
        abandoned += 1
    return abandoned


def _ready_buffer_count(store: Store) -> int:
    rows = store.query(
        "SELECT j.id, j.stage, i.status AS item_status "
        "FROM script_factory_jobs j LEFT JOIN items i ON i.id = j.item_id "
        "WHERE j.stage IN ('ready_for_production', 'promoted')"
    )
    active = 0
    for r in rows:
        if r["stage"] == "ready_for_production":
            active += 1
        elif r.get("item_status") not in {"completed", "deleted", "published"}:
            active += 1
    return active


def _try_claim_job(store: Store, job_id: str, caller: str, lease_sec: int = DEFAULT_LEASE_SEC) -> float | None:
    t_now = time.time()
    # Đang giữ lease sống thì trả lại hạn cũ, không gia hạn: lease cấp một lần,
    # poll lại không đẩy hạn ra (xem service_lease).
    held = service_lease.held_lease(
        store, "script_factory_jobs", job_id,
        "claimed_by", "claim_lease_until", caller, t_now)
    if held is not None:
        return held
    lease = t_now + lease_sec
    ok = store.cas_update(
        "UPDATE script_factory_jobs SET claimed_by=?, claim_lease_until=? "
        "WHERE id=? AND (claim_lease_until IS NULL OR claim_lease_until < ? OR claimed_by=?)",
        (caller, lease, job_id, t_now, caller),
    )
    return lease if ok else None


def _daily_scout_ready(brief: dict[str, Any] | None) -> bool:
    """Round daily đang mở + caller là scout + còn quota + chưa đủ target/ngày."""
    if not brief or brief.get("status") != "open" or not brief.get("is_scout"):
        return False
    if int(brief.get("quota_left") or 0) <= 0:
        return False
    return int(brief.get("submitted_today") or 0) < int(brief.get("target_per_day") or 0)


def _daily_scout_task(brief: dict[str, Any]) -> dict[str, Any]:
    return {
        "shot": None,
        "reason": "daily_scout",
        "item_id": None,
        "claim_lease_until": None,
        "script_factory": {
            "brief": brief,
            "submit_endpoint": "/api/v1/muse-proposals",
        },
    }


def first_daily_scout_task(
    store: Store, caller: str, *, now: float | None = None
) -> dict[str, Any] | None:
    """Bảo đảm MỖI scout có ít nhất 1 proposal daily/ngày.

    Trả daily_scout khi daily supply bật, round đang mở, caller là scout, còn
    quota, chưa đủ target VÀ caller CHƯA nộp proposal `muse_scout` nào hôm nay.
    Được gọi ở đầu `next_factory_task` (trước buffer cap và trước vòng chấm) và
    ở `/work/next` cả khi job sản xuất đang bận — để không có ngày nào scout
    không có proposal daily vì kẹt hàng chấm/buffer/sản xuất.
    """
    try:
        if not service_daily_supply.load_daily_config().get("enabled"):
            return None
        brief = service_daily_supply.muse_brief(store, caller, now=now)
    except Exception:  # noqa: BLE001 — daily lỗi không được chặn dispatch
        return None
    if not _daily_scout_ready(brief):
        return None
    if int(brief.get("submitted_by_caller_today") or 0) > 0:
        return None
    return _daily_scout_task(brief)


def next_factory_task(
    store: Store, caller: str, proposals_svc: Any = None, *, now: float | None = None
) -> dict[str, Any] | None:
    """Trả 1 task Script Factory cho Muse khi dây chuyền chính đang rảnh.

    Ưu tiên: script_critique → script_revision → script_write → script_research
             → long_proposal_review → signal_pitch.
    Tự đóng signal_pitch & needs_research khi hàng đợi gối đầu >= max_ready_scripts.
    """
    ensure(store)
    max_buf = int(
        os.environ.get("VIDEO_MAX_READY_SCRIPTS")
        or (load_config().get("buffer") or {}).get("max_ready_scripts", 2)
    )
    buf_count = _ready_buffer_count(store)
    t_now = time.time()

    # 0. Daily scout — ưu tiên số 1 cho scout chưa nộp proposal daily nào hôm nay
    #    (kể cả khi buffer script đã đầy hay hàng chấm còn việc): bảo đảm mỗi
    #    ngày mỗi scout có ít nhất 1 ý tưởng daily. Sau khi nộp 1 cái, scout trở
    #    lại thứ tự thường (chấm đề xuất trước, rồi mới scout tiếp ở step 4.5).
    first_scout = first_daily_scout_task(store, caller, now=now)
    if first_scout:
        return first_scout

    def _free_or_mine(row: dict[str, Any]) -> bool:
        lu = row.get("claim_lease_until")
        return not (lu and float(lu) > t_now and row.get("claimed_by") != caller)

    # 1. Critique (khác writer)
    for row in store.query(
        "SELECT * FROM script_factory_jobs WHERE stage='needs_critique' ORDER BY created_at ASC"
    ):
        if (row.get("writer") or "") == caller or not _free_or_mine(row):
            continue
        lease = _try_claim_job(store, row["id"], caller)
        if lease:
            return {
                "shot": None,
                "reason": "script_critique",
                "item_id": None,
                "claim_lease_until": lease,
                "script_factory": {
                    "job": _format_job(row),
                    "submit_endpoint": f"/api/v1/script-factory/jobs/{row['id']}/critique",
                    "min_retention_score": int((load_config().get("buffer") or {}).get("min_retention_score", 90)),
                },
            }

    # 2. Revision / Write
    for stage, reason_name in (("needs_revision", "script_revision"), ("needs_script", "script_write")):
        for row in store.query(
            "SELECT * FROM script_factory_jobs WHERE stage=? ORDER BY created_at ASC", (stage,)
        ):
            if not _free_or_mine(row):
                continue
            lease = _try_claim_job(store, row["id"], caller)
            if lease:
                return {
                    "shot": None,
                    "reason": reason_name,
                    "item_id": None,
                    "claim_lease_until": lease,
                    "script_factory": {
                        "job": _format_job(row),
                        "submit_endpoint": f"/api/v1/script-factory/jobs/{row['id']}/script",
                    },
                }

    # Buffer đã đầy → không phát thêm Research hay Pitch mới
    if buf_count >= max_buf:
        return None

    # 3. Research
    for row in store.query(
        "SELECT * FROM script_factory_jobs WHERE stage='needs_research' ORDER BY created_at ASC"
    ):
        if not _free_or_mine(row):
            continue
        lease = _try_claim_job(store, row["id"], caller)
        if lease:
            return {
                "shot": None,
                "reason": "script_research",
                "item_id": None,
                "claim_lease_until": lease,
                "script_factory": {
                    "job": _format_job(row),
                    "submit_endpoint": f"/api/v1/script-factory/jobs/{row['id']}/research",
                },
            }

    # 4. Blind Review Long Proposals
    if proposals_svc is not None:
        try:
            rev = proposals_svc.next_review_proposal(caller)
            prop = rev.get("proposal")
            if prop and prop.get("mode") == "long_video":
                sf_payload: dict[str, Any] = {
                    "proposal": prop,
                    "submit_endpoint": f"/api/v1/muse-proposals/{prop['id']}/reviews",
                }
                # Heat gate (Phase 1): reviewer cần evidence.heat + luật heat_check
                # ngay trong task payload — không bắt muse gọi thêm endpoint.
                if rev.get("evidence") is not None:
                    sf_payload["evidence"] = rev.get("evidence")
                if rev.get("heat_gate"):
                    sf_payload["heat_gate"] = rev.get("heat_gate")
                    if rev["heat_gate"].get("heat_check_required"):
                        sf_payload["heat_check_note"] = (
                            'Bắt buộc gửi "heat_check": "hot" nếu evidence.heat.tier == "hot", '
                            'ngược lại "not_hot" (not_hot làm phiếu fail). '
                            "Xem docs/TOPIC_RUBRIC.md mục 3.3."
                        )
                return {
                    "shot": None,
                    "reason": "long_proposal_review",
                    "item_id": None,
                    "claim_lease_until": rev.get("claim_lease_until"),
                    "script_factory": sf_payload,
                }
        except Exception:
            pass

    # 4.5 Daily scout (chỉ khi daily supply bật): giao brief để muse tự cào.
    # Không đổi hành vi khi disabled — rơi thẳng xuống signal_pitch. Scout đã
    # nộp ít nhất 1 proposal daily hôm nay mới tới được đây (step 0 ở trên lo
    # suất đầu tiên); đây là quota thứ 2 trở đi, sau khi hàng chấm đã trống.
    try:
        daily_enabled = bool(service_daily_supply.load_daily_config().get("enabled"))
    except Exception:  # noqa: BLE001 — config lỗi không làm hỏng dispatch
        daily_enabled = False
    if daily_enabled:
        try:
            brief = service_daily_supply.muse_brief(store, caller, now=now)
        except Exception:  # noqa: BLE001 — DailySupplyError/DB lỗi → bỏ qua bước này
            brief = None
        if _daily_scout_ready(brief):
            return _daily_scout_task(brief)

    # 5. Signal Pitch (ưu tiên Outlier cao nhất trước)
    for sig in store.query(
        "SELECT * FROM topic_signals WHERE status='new' ORDER BY priority_score DESC, created_at DESC LIMIT 20"
    ):
        lu = sig.get("claim_lease_until")
        if lu and float(lu) > t_now and sig.get("claimed_by") != caller:
            continue
        # Đang giữ lease sống: trả lại đúng hạn cũ, KHÔNG gia hạn. Trước đây nhánh
        # này đi qua CAS `OR claimed_by=?` nên mỗi vòng poll lại +30 phút, ghim
        # signal vĩnh viễn (xem service_lease). Dùng chung `held_lease` thay vì
        # tự viết lại luật: hai chỗ cài cùng một luật thì kiểm một chỗ không đủ.
        held = service_lease.held_lease(
            store, "topic_signals", sig["id"],
            "claimed_by", "claim_lease_until", caller, t_now)
        if held is not None:
            lease = held
        else:
            lease = t_now + DEFAULT_LEASE_SEC
            ok = store.cas_update(
                "UPDATE topic_signals SET claimed_by=?, claim_lease_until=? "
                "WHERE id=? AND status='new' AND (claim_lease_until IS NULL OR claim_lease_until < ? OR claimed_by=?)",
                (caller, lease, sig["id"], t_now, caller),
            )
            if not ok:
                continue
        return {
            "shot": None,
            "reason": "signal_pitch",
            "item_id": None,
            "claim_lease_until": lease,
            "script_factory": {
                "signal": sig,
                "submit_endpoint": "/api/v1/muse-proposals",
                "required_mode": "long_video",
            },
        }

    return None


def start_scan_scheduler(store: Store) -> threading.Thread | None:
    """Quét RSS/YouTube Outliers định kỳ (mặc định mỗi 6h, bỏ qua dưới pytest)."""
    if os.environ.get("PYTEST_CURRENT_TEST") or "pytest" in sys.modules:
        return None
    gate = os.environ.get("VIDEO_SCRIPT_FACTORY_SCAN_ENABLED", "1").strip().lower()
    if gate in {"0", "false", "no", "off"}:
        logger.info("script factory scan scheduler disabled")
        return None

    cfg_buf = load_config().get("buffer") or {}
    interval_sec = max(300, int(os.environ.get("VIDEO_SCRIPT_FACTORY_SCAN_INTERVAL_SEC") or cfg_buf.get("scan_interval_sec", 21600)))

    def _loop() -> None:
        time.sleep(15)
        while True:
            try:
                ensure(store)
                # Janitor: đóng job kẹt needs_owner/needs_revision quá TTL mỗi
                # tick — không để chúng nằm im trong khi buffer báo còn chỗ.
                try:
                    n_abandoned = abandon_stale_jobs(store, script_job_ttl_days())
                    if n_abandoned:
                        logger.info("script factory janitor: abandoned %s stale jobs", n_abandoned)
                except Exception as exc:  # noqa: BLE001 — janitor không được sập scan
                    logger.warning("script factory janitor error: %s", exc)
                latest = store.query_one("SELECT MAX(created_at) AS mx FROM topic_signals")
                mx = float((latest or {}).get("mx") or 0.0)
                if time.time() - mx >= interval_sec - 60:
                    res = scan_sources(store)
                    logger.info("script factory scan: added=%s skipped=%s", res["added"], res["skipped"])
            except Exception as exc:  # noqa: BLE001
                logger.warning("script factory scan scheduler error: %s", exc)
            time.sleep(min(interval_sec, 1800))

    th = threading.Thread(target=_loop, name="script-factory-scan", daemon=True)
    th.start()
    return th
