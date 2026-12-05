#!/usr/bin/env python3
"""Đo retention của một video cuối: cut/phút, shot TB, loudness, LRA, thoại, card.

Dùng:
  python tools/retention_check.py final.mp4
  python tools/retention_check.py final.mp4 --shots shots.json

`shots.json` là list shot contract có `voice`, `on_screen_text`, `audio_start_sec`,
`audio_end_sec` — dùng để đếm dialogue và text card.

Exit code 1 nếu vi phạm RETENTION_SPEC_V1.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

CUT_MIN, CUT_MAX = 18.0, 22.0
SHOT_MAX = 3.5
LUFS_MIN, LUFS_MAX = -15.0, -13.0
LRA_MAX = 3.0


def run(cmd: list[str]) -> str:
    p = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    return (p.stdout or "") + (p.stderr or "")


def probe_duration(path: str) -> float:
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
               "-of", "default=nw=1:nk=1", path])
    return float(out.strip().splitlines()[0])


def scene_cuts(path: str, threshold: float = 0.15) -> int:
    out = run(["ffmpeg", "-hide_banner", "-i", path, "-filter:v",
               f"select='gt(scene,{threshold})',showinfo", "-f", "null", "-"])
    return len(re.findall(r"pts_time:[0-9.]+", out))


def loudness(path: str) -> dict:
    out = run(["ffmpeg", "-hide_banner", "-i", path, "-af",
               "loudnorm=print_format=json", "-f", "null", "-"])
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", out, re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}


def script_stats(shots_path: str) -> dict:
    shots = json.loads(Path(shots_path).read_text(encoding="utf-8"))
    dialogue = sum(1 for s in shots if str(s.get("voice") or "").lower() == "character_2")
    cards = [s.get("on_screen_text") for s in shots if s.get("on_screen_text")]
    long_cards = [c for c in cards if len(str(c).split()) > 4]
    return {
        "editorial_shots": len(shots),
        "dialogue_turns": dialogue,
        "cards": len(cards),
        "long_cards": long_cards,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--shots")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    dur = probe_duration(args.video)
    cuts = scene_cuts(args.video)
    cpm = cuts / (dur / 60) if dur else 0
    avg_shot = dur / cuts if cuts else dur
    loud = loudness(args.video)
    lufs = float(loud.get("input_i") or 0)
    lra = float(loud.get("input_lra") or 0)
    tp = float(loud.get("input_tp") or 0)

    result = {
        "duration_sec": round(dur, 2),
        "cuts": cuts,
        "cuts_per_min": round(cpm, 1),
        "avg_shot_sec": round(avg_shot, 2),
        "lufs": lufs,
        "lra": lra,
        "true_peak": tp,
    }
    editorial_cpm = None
    if args.shots:
        result.update(script_stats(args.shots))
        n = result["editorial_shots"]
        editorial_cpm = n / (dur / 60) if dur else 0
        result["editorial_cuts_per_min"] = round(editorial_cpm, 1)

    fails = []
    gate_cpm = editorial_cpm if editorial_cpm is not None else cpm
    if not (CUT_MIN <= gate_cpm <= CUT_MAX):
        fails.append(f"cuts_per_min={gate_cpm:.1f} ngoài {CUT_MIN}-{CUT_MAX}")
    if editorial_cpm is None and avg_shot > SHOT_MAX:
        fails.append(f"avg_shot={avg_shot:.2f}s > {SHOT_MAX}s")
    if not (LUFS_MIN <= lufs <= LUFS_MAX):
        fails.append(f"lufs={lufs} ngoài {LUFS_MIN}..{LUFS_MAX}")
    if lra > LRA_MAX:
        fails.append(f"lra={lra} > {LRA_MAX}")
    if result.get("long_cards"):
        fails.append(f"card > 4 chữ: {result['long_cards']}")

    result["fails"] = fails
    result["pass"] = not fails

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"duration : {result['duration_sec']}s")
        print(f"cuts     : {cuts} ({cpm:.1f}/phút, TB {avg_shot:.2f}s)")
        print(f"loudness : {lufs} LUFS · LRA {lra} LU · TP {tp} dBTP")
        if args.shots:
            print(f"editorial: {result['editorial_shots']} shot · "
                  f"{result['editorial_cuts_per_min']}/phút")
            print(f"dialogue : {result['dialogue_turns']} turn · cards: {result['cards']}")
        print("PASS" if not fails else "FAIL: " + "; ".join(fails))
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
