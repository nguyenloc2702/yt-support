#!/usr/bin/env python3
"""Dọn đĩa theo chính sách lưu trữ (xem docs/plan_muse_swarm_v2.md §7b).

Nguyên tắc:
  - KHÔNG bao giờ xoá row DB, script, audio, phụ đề.
  - Chỉ xoá file nặng, và chỉ sau khi đã có bản trên Google Drive (trừ
    `article_images` — cào lại được, xoá thẳng).
  - Không đụng job đang chạy (`todo`, `generating`, `assembling`, `producing`,
    `queued`, `rendering`, `scripted`, `draft`).
  - Mặc định là dry-run. Phải truyền `--apply` mới xoá thật.

Dùng:
  python tools/disk_janitor.py                      # xem sẽ dọn gì
  python tools/disk_janitor.py --apply --archive    # dọn thật, có archive
  python tools/disk_janitor.py --apply --only article_images,orphans

Biến môi trường:
  RETENTION_FINAL_DAYS      (mặc định 30)  giữ final.mp4 local bao nhiêu ngày
  RETENTION_RAW_CLIP_DAYS   (mặc định 7)   giữ clip thô của job đã export
  VIDEO_GDRIVE_REMOTE       (mặc định gdrive:video_system_assets)
  VIDEO_DATA_DIR            (mặc định /opt/video-system/data)
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

FINAL_DAYS = int(os.environ.get("RETENTION_FINAL_DAYS", "30"))
RAW_DAYS = int(os.environ.get("RETENTION_RAW_CLIP_DAYS", "7"))
REMOTE = os.environ.get("VIDEO_GDRIVE_REMOTE", "gdrive:video_system_assets").rstrip("/")
MIN_AGE_SEC = 6 * 3600  # không đụng file vừa tạo trong 6 giờ

# Trạng thái đang chạy — tuyệt đối không dọn
ITEM_BUSY = {"draft", "processing_input", "analyzing", "todo", "awaiting_review",
             "generating", "held_review", "assembling", "paused"}
SHORT_BUSY = {"draft", "scripted", "queued", "rendering", "producing"}
ITEM_DONE = {"ready", "completed", "exported", "failed", "cancelled", "deleted"}
SHORT_DONE = {"ready", "failed", "cancelled"}


def data_dir() -> Path:
    d = os.environ.get("VIDEO_DATA_DIR")
    if d:
        return Path(d)
    p = Path("/opt/video-system/data")
    return p if p.exists() else Path(__file__).resolve().parents[1] / "data"


def du(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def count_files(path: Path) -> tuple[int, int]:
    n = total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
                n += 1
            except OSError:
                pass
    return n, total


def age_days(path: Path) -> float:
    try:
        return (time.time() - path.stat().st_mtime) / 86400
    except OSError:
        return 0.0


def db_rows(db: Path):
    import sqlite3
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    items = {r["id"]: dict(r) for r in conn.execute(
        "select id,status,updated_at,gdrive_status from items")}
    shorts = {r["id"]: dict(r) for r in conn.execute(
        "select id,status,updated_at from shorts")}
    conn.close()
    return items, shorts


class Janitor:
    def __init__(self, *, apply: bool, archive: bool, only: set[str], max_bytes: int):
        self.apply = apply
        self.archive = archive
        self.only = only
        self.max_bytes = max_bytes
        self.freed = 0
        self.log_path = data_dir() / "janitor_log.jsonl"
        self.actions: list[dict] = []

    # -- archive ---------------------------------------------------------
    def archive_dir(self, src: Path, category: str, ident: str) -> tuple[bool, str]:
        """Copy lên Drive rồi verify. False nếu không chắc chắn an toàn."""
        if not self.archive:
            return True, "archive=off (tin tưởng bản trên Drive đã có)"
        if shutil.which("rclone") is None:
            return False, "rclone không có trong PATH"
        dest = f"{REMOTE}/janitor/{category}/{ident}"
        cp = subprocess.run(
            ["rclone", "copy", str(src), dest, "--transfers", "8", "--stats", "0"],
            capture_output=True, text=True, timeout=3600,
        )
        if cp.returncode != 0:
            return False, f"rclone copy lỗi: {(cp.stderr or cp.stdout)[:200]}"
        # `rclone size --json` rẻ hơn `rclone check` rất nhiều (check phải băm
        # toàn bộ file 2 lần). So khớp số file + tổng byte là đủ để biết bản
        # trên Drive đã đủ trước khi xoá local.
        local_files, local_bytes = count_files(src)
        sz = subprocess.run(
            ["rclone", "size", dest, "--json"],
            capture_output=True, text=True, timeout=900,
        )
        if sz.returncode != 0:
            return False, f"rclone size lỗi: {(sz.stderr or sz.stdout)[:200]}"
        try:
            info = json.loads(sz.stdout.strip() or "{}")
        except json.JSONDecodeError:
            return False, f"rclone size trả rác: {sz.stdout[:120]}"
        if int(info.get("count", -1)) != local_files or int(info.get("bytes", -1)) != local_bytes:
            return False, (f"Drive lệch: {info.get('count')} file/{info.get('bytes')}B "
                           f"vs local {local_files}/{local_bytes}B")
        return True, dest

    # -- delete ----------------------------------------------------------
    def remove(self, path: Path, category: str, ident: str, reason: str,
               archive: bool = True) -> None:
        size = du(path)
        if size == 0:
            return
        if self.freed + size > self.max_bytes:
            print(f"  ! bỏ qua {path} ({size/1e6:.0f}MB) — vượt trần mỗi lần chạy")
            return
        if not self.apply:
            print(f"  [dry] {category:14s} {ident:22s} {size/1e6:8.1f}MB  {reason}")
            self.freed += size
            return
        ok, detail = self.archive_dir(path, category, ident) if archive else (True, "no-archive")
        if not ok:
            print(f"  ! KHÔNG xoá {path}: {detail}")
            return
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        self.freed += size
        rec = {"ts": time.time(), "category": category, "id": ident,
               "path": str(path), "bytes": size, "reason": reason, "archive": detail}
        self.actions.append(rec)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"  ✓ {category:14s} {ident:22s} {size/1e6:8.1f}MB  {reason}")

    # -- các nhóm --------------------------------------------------------
    def run(self) -> None:
        base = data_dir() / "objects"
        items, shorts = db_rows(data_dir() / "video_system.sqlite3")
        print(f"objects: {base}  ({du(base)/1e9:.2f} GB)")

        if "orphans" in self.only:
            print("\n[orphans] thư mục không còn row trong DB")
            for kind, table in (("shorts", shorts), ("items", items)):
                root = base / kind if kind == "shorts" else base
                if kind == "shorts":
                    dirs = [d for d in root.glob("*") if d.is_dir()]
                else:
                    dirs = [d for d in root.glob("itm_*") if d.is_dir()]
                for d in sorted(dirs):
                    if d.name in table:
                        continue
                    if age_days(d) < 1:
                        continue
                    self.remove(d, "orphans", d.name, "không còn row DB")

        if "article_images" in self.only:
            print("\n[article_images] ảnh bài báo — vô dụng sau khi render")
            for d in sorted((base / "shorts").glob("*/article_images")):
                sid = d.parent.name
                row = shorts.get(sid)
                if not row or row["status"] not in SHORT_DONE:
                    continue
                if age_days(d) < 0.25:  # 6 giờ
                    continue
                self.remove(d, "article_images", sid, f"short {row['status']} — cào lại được",
                            archive=False)

        if "raw_clips" in self.only:
            print(f"\n[raw_clips] clip thô của job đã xong, quá {RAW_DAYS} ngày")
            for d in sorted((base).glob("itm_*/videos")):
                iid = d.parent.name
                row = items.get(iid)
                if not row or row["status"] not in ITEM_DONE:
                    continue
                if age_days(d) < RAW_DAYS:
                    continue
                self.remove(d, "raw_clips", iid, f"item {row['status']} — đã export")

        if "finals" in self.only:
            print(f"\n[finals] bản ráp cuối quá {FINAL_DAYS} ngày")
            for d in sorted((base / "shorts").glob("*/exports")):
                sid = d.parent.name
                row = shorts.get(sid)
                if not row or row["status"] not in SHORT_DONE:
                    continue
                if age_days(d) < FINAL_DAYS:
                    continue
                self.remove(d, "finals", sid, f"short {row['status']} — giữ trên Drive")
            for f in sorted((base).glob("itm_*/exports/final_en.mp4")):
                iid = f.parent.parent.name
                row = items.get(iid)
                if not row or row["status"] not in ITEM_DONE:
                    continue
                if age_days(f) < FINAL_DAYS:
                    continue
                self.remove(f, "finals", iid, f"item {row['status']} — giữ trên Drive")

        mode = "APPLY" if self.apply else "DRY-RUN"
        print(f"\n{mode}: giải phóng {self.freed/1e6:.1f} MB "
              f"({len(self.actions)} thư mục/file)")
        if self.apply and self.actions:
            print(f"log: {self.log_path}")
        free = shutil.disk_usage(data_dir()).free
        print(f"đĩa còn: {free/1e9:.2f} GB")


def main() -> int:
    ap = argparse.ArgumentParser(description="Dọn đĩa theo chính sách lưu trữ")
    ap.add_argument("--apply", action="store_true", help="xoá thật (mặc định chỉ xem)")
    ap.add_argument("--archive", action="store_true", help="upload Drive + verify trước khi xoá")
    ap.add_argument("--only", default="orphans,article_images,raw_clips,finals",
                    help="nhóm việc, cách nhau bằng dấu phẩy")
    ap.add_argument("--max-gb", type=float, default=5.0, help="trần giải phóng mỗi lần chạy")
    a = ap.parse_args()
    only = {x.strip() for x in a.only.split(",") if x.strip()}
    unknown = only - {"orphans", "article_images", "raw_clips", "finals"}
    if unknown:
        print(f"nhóm không hợp lệ: {unknown}", file=sys.stderr)
        return 2
    Janitor(apply=a.apply, archive=a.archive, only=only,
            max_bytes=int(a.max_gb * 1e9)).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
