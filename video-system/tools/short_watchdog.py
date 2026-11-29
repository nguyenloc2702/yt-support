#!/usr/bin/env python3
"""Close shorts stuck in non-terminal states (watchdog).

Symptom this fixes: shorts frozen in `queued` / `producing` / `scripted` for
days. The watchdog marks them `failed` and records why in `error_detail`.
Nothing is deleted: rows, assets and files stay where they are, so the owner
can inspect and re-run.

Principles:
  - only `queued`, `producing`, `scripted` are candidates;
  - `draft` (owner may be editing), `ready`, `failed`, `cancelled` are never
    touched;
  - age = now - COALESCE(updated_at, created_at), so a live short that keeps
    bumping `updated_at` is never closed;
  - dry-run by default; only `--apply` writes;
  - a stuck short is not a crash: exit 0 for both dry-run and apply.

Usage:
  python video-system/tools/short_watchdog.py                 # dry-run table
  python video-system/tools/short_watchdog.py --apply         # mark failed
  python video-system/tools/short_watchdog.py --only producing,queued
  python video-system/tools/short_watchdog.py --json          # machine-readable

Environment:
  SHORT_TTL_QUEUED_MIN      (default 60)     minutes
  SHORT_TTL_PRODUCING_MIN   (default 120)    minutes
  SHORT_TTL_SCRIPTED_MIN    (default 1440)   minutes (24h)
  VIDEO_DATA_DIR            (default /opt/video-system/data, else ../data)
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]  # video-system/
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from backend.app import service_short_watchdog as wd  # noqa: E402


def data_dir() -> Path:
    d = os.environ.get("VIDEO_DATA_DIR")
    if d:
        return Path(d)
    p = Path("/opt/video-system/data")
    return p if p.exists() else REPO / "data"


class _Db:
    """Minimal store adapter (query/query_one/execute) over sqlite3.

    Deliberately not `SQLiteStore`: that constructor creates/migrates the
    schema, which a dry-run must not do.
    """

    def __init__(self, path: Path, read_only: bool) -> None:
        if read_only:
            conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro",
                                   uri=True, timeout=5)
        else:
            conn = sqlite3.connect(path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        self._conn = conn

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def query_one(self, sql: str, params: tuple = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def execute(self, sql: str, params: tuple = ()) -> int:
        cur = self._conn.execute(sql, params)
        self._conn.commit()
        return cur.rowcount

    def close(self) -> None:
        self._conn.close()


def _age(sec: float) -> str:
    return f"{sec / 3600:.1f}h"


def _print_table(stuck: list[dict], closed_ids: set[str], apply: bool) -> None:
    if not stuck:
        print("no stuck shorts")
        return
    print(f"{'id':28s} {'status':10s} {'age':>8s}  action")
    for it in stuck:
        if it["id"] in closed_ids:
            action = "closed"
        elif apply:
            action = "skipped (changed)"
        else:
            action = "would close"
        print(f"{it['id']:28s} {it['status']:10s} {_age(it['age_sec']):>8s}  {action}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Close shorts stuck in non-terminal states")
    ap.add_argument("--apply", action="store_true",
                    help="mark them failed (default: dry-run)")
    ap.add_argument("--only", default="queued,producing,scripted",
                    help="statuses to scan, comma separated")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    a = ap.parse_args()

    only = {x.strip() for x in a.only.split(",") if x.strip()}
    unknown = only - set(wd.NON_TERMINAL)
    if unknown or not only:
        print(f"invalid --only (allowed: {','.join(wd.NON_TERMINAL)}): "
              f"{','.join(sorted(unknown)) or '<empty>'}", file=sys.stderr)
        return 2

    db = data_dir() / "video_system.sqlite3"
    if not db.exists():
        print(f"db not found: {db}", file=sys.stderr)
        return 2

    started = time.time()
    try:
        store = _Db(db, read_only=not a.apply)
        try:
            res = wd.close_stuck(
                store,
                apply=a.apply,
                only=only,
                log_path=data_dir() / "short_watchdog_log.jsonl",
            )
        finally:
            store.close()
    except sqlite3.Error as exc:
        print(f"db error: {exc}", file=sys.stderr)
        return 2

    stuck, closed = res["stuck"], res["closed"]
    if a.json:
        payload = {
            "apply": res["apply"],
            "stuck": len(stuck),
            "closed": len(closed),
            "log_path": res["log_path"],
            "shorts": [
                {"id": it["id"], "status": it["status"],
                 "age_sec": round(it["age_sec"], 3), "reason": it["reason"]}
                for it in stuck
            ],
            "closed_ids": [c["short_id"] for c in closed],
        }
        print(json.dumps(payload, ensure_ascii=False))
        return 0

    print(f"db: {db}")
    _print_table(stuck, {c["short_id"] for c in closed}, a.apply)
    mode = "apply" if a.apply else "dry-run"
    print(f"stuck={len(stuck)} closed={len(closed)} ({mode})")
    if res["log_path"] and closed:
        print(f"log: {res['log_path']}")
    print(f"took {time.time() - started:.2f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
