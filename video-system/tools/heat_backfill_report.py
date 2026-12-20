"""Báo cáo backfill heat (Phase 0) — CHỈ ĐỌC DB, không ALTER/UPDATE/INSERT.

Chạy:
  python tools/heat_backfill_report.py --db <sqlite> [--days 7] [--out report.json] [--no-network]

Đối tượng chấm: signal tạo trong `days` ngày gần nhất + signal gắn với proposal
status='awaiting_owner' (qua muse_proposals.signal_id), dedupe theo id.
--no-network: chỉ chấm phần offline (yt_outlier + freshness) để smoke test.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

# Import service_heat standalone từ backend/app (không cần cài package).
_TOOLS_DIR = Path(__file__).resolve().parent
_VS_DIR = _TOOLS_DIR.parent
sys.path.insert(0, str(_VS_DIR / "backend" / "app"))

import service_heat  # noqa: E402

_SIGNAL_COLS = (
    "id", "source_kind", "source_name", "title", "url",
    "metrics_json", "created_at", "status",
)


def _ro_connect(db_path: Path) -> sqlite3.Connection:
    resolved = db_path.resolve().as_posix()
    uri = f"file:{urllib.parse.quote(resolved, safe='/:')}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _load_signals(
    conn: sqlite3.Connection, days: float, now: float
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Trả (danh sách signal dedupe, danh sách proposal awaiting_owner)."""
    tables = {
        r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    if "topic_signals" not in tables:
        raise RuntimeError("DB không có bảng topic_signals.")

    sig_cols_avail = _table_columns(conn, "topic_signals")
    if "id" not in sig_cols_avail:
        raise RuntimeError("topic_signals thiếu cột id.")
    select_cols = [c for c in _SIGNAL_COLS if c in sig_cols_avail]
    col_sql = ", ".join(select_cols)

    proposals: list[dict[str, Any]] = []
    proposal_signal_ids: set[str] = set()
    if "muse_proposals" in tables:
        prop_cols = _table_columns(conn, "muse_proposals")
        if "signal_id" in prop_cols:
            prop_select = ["id", "title", "status", "signal_id"]
            prop_select = [c for c in prop_select if c in prop_cols]
            rows = conn.execute(
                f"SELECT {', '.join(prop_select)} FROM muse_proposals "
                "WHERE status='awaiting_owner'"
            ).fetchall()
            for r in rows:
                p = dict(r)
                proposals.append(p)
                if p.get("signal_id"):
                    proposal_signal_ids.add(str(p["signal_id"]))
        else:
            rows = conn.execute(
                "SELECT id, title, status FROM muse_proposals "
                "WHERE status='awaiting_owner'"
            ).fetchall()
            proposals = [dict(r) for r in rows]

    cutoff = now - float(days) * 86400.0
    collected: dict[str, dict[str, Any]] = {}

    if "created_at" in sig_cols_avail:
        for r in conn.execute(
            f"SELECT {col_sql} FROM topic_signals WHERE created_at >= ?", (cutoff,)
        ).fetchall():
            d = dict(r)
            collected[str(d["id"])] = d

    if proposal_signal_ids:
        placeholders = ",".join("?" for _ in proposal_signal_ids)
        for r in conn.execute(
            f"SELECT {col_sql} FROM topic_signals WHERE id IN ({placeholders})",
            tuple(proposal_signal_ids),
        ).fetchall():
            d = dict(r)
            collected[str(d["id"])] = d

    return list(collected.values()), proposals


def _breakdown_summary(heat: dict[str, Any]) -> str:
    bd = heat.get("breakdown") or {}
    parts = []
    for name in ("yt_outlier", "hn", "reddit", "gdelt", "freshness"):
        comp = bd.get(name) or {}
        parts.append(f"{name}={comp.get('points', 0)}")
    errs = bd.get("errors") or {}
    if errs:
        parts.append("errors=" + ",".join(sorted(errs.keys())))
    return " ".join(parts)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Heat backfill report (read-only DB).")
    ap.add_argument("--db", required=True, help="Đường dẫn SQLite DB (mở read-only).")
    ap.add_argument("--days", type=float, default=7.0, help="Cửa sổ ngày cho signal mới (mặc định 7).")
    ap.add_argument("--out", default=None, help="Ghi JSON đầy đủ ra file này.")
    ap.add_argument("--no-network", action="store_true", help="Chỉ tính offline (yt_outlier + freshness).")
    args = ap.parse_args(argv)

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"ERROR: DB không tồn tại: {db_path}", file=sys.stderr)
        return 2

    cfg = service_heat.load_heat_config()
    timeout_sec = float(cfg.get("timeout_sec") or 6.0)
    now = time.time()

    try:
        conn = _ro_connect(db_path)
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: không mở được DB read-only: {exc}", file=sys.stderr)
        return 2
    try:
        signals, proposals = _load_signals(conn, args.days, now)
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()

    if args.no_network:
        fetchers: dict[str, Any] = {
            "hn_points": None,
            "reddit_upvotes": None,
            "gdelt_outlets": None,
        }
    else:
        reddit_lock = threading.Lock()
        last_reddit = [0.0]

        def _reddit_fetcher(sig: dict[str, Any]) -> int | None:
            # Reddit rate limit ~1 req/2s: tuần tự hoá + giãn cách giữa các call.
            with reddit_lock:
                wait = 1.2 - (time.time() - last_reddit[0])
                if wait > 0:
                    time.sleep(wait)
                last_reddit[0] = time.time()
                return service_heat.fetch_reddit_upvotes(sig, timeout_sec=timeout_sec)

        fetchers = {
            "hn_points": lambda s: service_heat.fetch_hn_points(s, timeout_sec=timeout_sec),
            "reddit_upvotes": _reddit_fetcher,
            "gdelt_outlets": lambda s: service_heat.fetch_gdelt_outlets(s, timeout_sec=timeout_sec),
        }

    results: list[dict[str, Any]] = []
    scored_by_id: dict[str, dict[str, Any]] = {}

    def _score(sig: dict[str, Any]) -> dict[str, Any]:
        heat = service_heat.compute_heat(sig, cfg=cfg, fetchers=fetchers, now=now)
        rec = {
            "id": sig.get("id"),
            "source_kind": sig.get("source_kind"),
            "source_name": sig.get("source_name"),
            "title": sig.get("title"),
            "url": sig.get("url"),
            "created_at": sig.get("created_at"),
            "status": sig.get("status"),
            "heat": heat,
        }
        return rec

    total = len(signals)
    print(f"Scoring {total} signals (days={args.days}, no_network={args.no_network})...", file=sys.stderr)
    if total:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for rec in pool.map(_score, signals):
                results.append(rec)
                scored_by_id[str(rec["id"])] = rec
    else:
        results = []

    dist = {"hot": 0, "warm": 0, "cold": 0}
    by_kind: dict[str, dict[str, int]] = {}
    for rec in results:
        tier = rec["heat"]["tier"]
        dist[tier] = dist.get(tier, 0) + 1
        kind = str(rec.get("source_kind") or "unknown")
        bucket = by_kind.setdefault(kind, {"total": 0, "hot": 0, "warm": 0, "cold": 0})
        bucket["total"] += 1
        bucket[tier] = bucket.get(tier, 0) + 1

    top = sorted(
        results,
        key=lambda r: (float(r["heat"]["score"]), float(r.get("created_at") or 0.0)),
        reverse=True,
    )[:15]

    would_hot: list[dict[str, Any]] = []
    would_parked: list[dict[str, Any]] = []
    missing_signal: list[dict[str, Any]] = []
    for p in proposals:
        sid = p.get("signal_id")
        rec = scored_by_id.get(str(sid)) if sid else None
        if rec is None:
            entry = {
                "proposal_id": p.get("id"),
                "title": p.get("title"),
                "signal_id": sid,
                "score": None,
                "tier": None,
            }
            if sid:
                missing_signal.append(entry)
            would_parked.append(entry)
            continue
        score = float(rec["heat"]["score"])
        entry = {
            "proposal_id": p.get("id"),
            "title": p.get("title"),
            "signal_id": sid,
            "signal_title": rec.get("title"),
            "score": score,
            "tier": rec["heat"]["tier"],
        }
        if score >= float(cfg["hot_threshold"]):
            would_hot.append(entry)
        else:
            would_parked.append(entry)

    # ---- stdout report -----------------------------------------------------
    print("")
    print(f"=== HEAT BACKFILL REPORT ({'OFFLINE' if args.no_network else 'NETWORK'}) ===")
    print(f"DB: {db_path} | days={args.days} | signals_scored={total}")
    print(f"Distribution: hot={dist.get('hot', 0)} warm={dist.get('warm', 0)} cold={dist.get('cold', 0)}")
    print("By source_kind:")
    for kind in sorted(by_kind):
        b = by_kind[kind]
        print(f"  {kind}: total={b['total']} hot={b['hot']} warm={b['warm']} cold={b['cold']}")
    print("Top 15 by score:")
    for rec in top:
        h = rec["heat"]
        title = str(rec.get("title") or "")[:80]
        print(
            f"  {rec['id']} | {h['score']:.2f} {h['tier']} | {rec.get('source_kind')} | "
            f"{title} | {_breakdown_summary(h)}"
        )
    print(
        f"Awaiting-owner proposals: total={len(proposals)} "
        f"would_be_hot={len(would_hot)} would_be_parked={len(would_parked)}"
    )
    if would_hot:
        print("  would_be_hot:")
        for e in would_hot:
            print(f"    {e['proposal_id']} | score={e['score']:.2f} | {str(e.get('title') or '')[:80]}")
    if would_parked:
        print("  would_be_parked (top 15):")
        for e in would_parked[:15]:
            score_txt = "n/a" if e["score"] is None else f"{e['score']:.2f}"
            print(f"    {e['proposal_id']} | score={score_txt} | {str(e.get('title') or '')[:80]}")
        if len(would_parked) > 15:
            print(f"    ... (+{len(would_parked) - 15} more)")

    if args.out:
        report = {
            "generated_at": now,
            "db": str(db_path),
            "days": args.days,
            "no_network": bool(args.no_network),
            "config": cfg,
            "total": total,
            "distribution": dist,
            "by_source_kind": by_kind,
            "top": [
                {
                    "id": r["id"],
                    "title": r.get("title"),
                    "score": r["heat"]["score"],
                    "tier": r["heat"]["tier"],
                    "source_kind": r.get("source_kind"),
                    "breakdown_summary": _breakdown_summary(r["heat"]),
                }
                for r in top
            ],
            "signals": results,
            "proposals": {
                "awaiting_owner_total": len(proposals),
                "would_be_hot": would_hot,
                "would_be_parked": would_parked,
                "missing_signal": missing_signal,
            },
        }
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"JSON report written: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
