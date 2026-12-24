#!/usr/bin/env python3
"""Generate clean, 100% copyright-free procedural documentary SFX WAVs (48kHz stereo 16-bit).

Run:
    python tools/generate_sfx_pack.py
Writes 5 WAV files into assets/music/sfx/:
  - sub_hit.wav       (0.70s) warm sub-bass drop + transient for hook/reveals
  - whoosh_cut.wav    (0.32s) soft stereo air sweep for scene cuts
  - ui_tick.wav       (0.09s) crisp telemetry ping for callout overlay pops
  - tension_riser.wav (1.20s) smooth filtered swell for climax/questions
  - alert_pulse.wav   (0.40s) subtle muted sonar pulse for alert beats
"""
from __future__ import annotations

import math
import random
import struct
import wave
from pathlib import Path

SAMPLE_RATE = 48000
CHANNELS = 2
MAX_AMP = 32767


def _write_stereo_wav(path: Path, samples_lr: list[tuple[float, float]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = bytearray()
    for l_val, r_val in samples_lr:
        li = max(-MAX_AMP, min(MAX_AMP, int(round(l_val * MAX_AMP))))
        ri = max(-MAX_AMP, min(MAX_AMP, int(round(r_val * MAX_AMP))))
        buf.extend(struct.pack("<hh", li, ri))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(bytes(buf))


def _gen_sub_hit(dur: float = 0.70) -> list[tuple[float, float]]:
    n = int(round(dur * SAMPLE_RATE))
    rng = random.Random(101)
    lp = 0.0
    phase = 0.0
    out: list[tuple[float, float]] = []
    for i in range(n):
        t = i / SAMPLE_RATE
        freq = 28.0 + 52.0 * math.exp(-t * 9.0)
        phase += 2.0 * math.pi * freq / SAMPLE_RATE
        attack = min(1.0, t / 0.008)
        env = attack * math.exp(-t * 4.5)
        sub = math.sin(phase) * 0.85
        # Soft thump noise burst at onset
        lp = 0.82 * lp + 0.18 * rng.uniform(-1.0, 1.0)
        click = lp * math.exp(-t * 32.0) * 0.35
        val = max(-0.95, min(0.95, (sub + click) * env))
        out.append((val, val))
    return out


def _gen_whoosh_cut(dur: float = 0.32) -> list[tuple[float, float]]:
    n = int(round(dur * SAMPLE_RATE))
    rng_l = random.Random(202)
    rng_r = random.Random(203)
    lp_l = lp_r = 0.0
    prev_l = prev_r = 0.0
    out: list[tuple[float, float]] = []
    for i in range(n):
        t = i / SAMPLE_RATE
        u = t / dur
        env = math.sin(math.pi * u) ** 1.6
        # Band-limited filtered air noise sweeping slightly L->R
        alpha = 0.08 + 0.22 * math.sin(math.pi * u)
        nl = rng_l.uniform(-1.0, 1.0)
        nr = rng_r.uniform(-1.0, 1.0)
        lp_l = (1.0 - alpha) * lp_l + alpha * nl
        lp_r = (1.0 - alpha) * lp_r + alpha * nr
        hp_l = lp_l - 0.94 * prev_l
        hp_r = lp_r - 0.94 * prev_r
        prev_l, prev_r = lp_l, lp_r
        pan_l = math.cos(u * math.pi * 0.25)
        pan_r = math.sin((0.25 + 0.5 * u) * math.pi * 0.5)
        out.append((max(-0.9, min(0.9, hp_l * env * pan_l * 1.4)), max(-0.9, min(0.9, hp_r * env * pan_r * 1.4))))
    return out


def _gen_ui_tick(dur: float = 0.09) -> list[tuple[float, float]]:
    n = int(round(dur * SAMPLE_RATE))
    out: list[tuple[float, float]] = []
    for i in range(n):
        t = i / SAMPLE_RATE
        attack = min(1.0, t / 0.002)
        env = attack * math.exp(-t * 48.0)
        tone = 0.65 * math.sin(2.0 * math.pi * 1320.0 * t) + 0.35 * math.sin(2.0 * math.pi * 2640.0 * t)
        val = max(-0.85, min(0.85, tone * env))
        out.append((val * 0.95, val))
    return out


def _gen_tension_riser(dur: float = 1.20) -> list[tuple[float, float]]:
    n = int(round(dur * SAMPLE_RATE))
    rng = random.Random(303)
    lp = 0.0
    phase = 0.0
    out: list[tuple[float, float]] = []
    for i in range(n):
        t = i / SAMPLE_RATE
        u = t / dur
        env = (u ** 2.2) * (1.0 if u < 0.94 else max(0.0, (1.0 - u) / 0.06))
        freq = 110.0 + 340.0 * (u ** 2)
        phase += 2.0 * math.pi * freq / SAMPLE_RATE
        lp = 0.88 * lp + 0.12 * rng.uniform(-1.0, 1.0)
        val = max(-0.85, min(0.85, (0.45 * math.sin(phase) + 0.55 * lp) * env * 0.8))
        out.append((val, val))
    return out


def _gen_alert_pulse(dur: float = 0.40) -> list[tuple[float, float]]:
    n = int(round(dur * SAMPLE_RATE))
    out: list[tuple[float, float]] = []
    for i in range(n):
        t = i / SAMPLE_RATE
        attack = min(1.0, t / 0.006)
        env = attack * math.exp(-t * 9.5)
        tone = 0.7 * math.sin(2.0 * math.pi * 587.33 * t) + 0.3 * math.sin(2.0 * math.pi * 880.0 * t)
        val = max(-0.85, min(0.85, tone * env * 0.75))
        out.append((val, val * 0.92))
    return out


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    out_dir = root / "assets" / "music" / "sfx"
    files = {
        "sub_hit.wav": _gen_sub_hit(),
        "whoosh_cut.wav": _gen_whoosh_cut(),
        "ui_tick.wav": _gen_ui_tick(),
        "tension_riser.wav": _gen_tension_riser(),
        "alert_pulse.wav": _gen_alert_pulse(),
    }
    for name, samples in files.items():
        target = out_dir / name
        _write_stereo_wav(target, samples)
        print(f"generated {target} ({len(samples)} frames)")


if __name__ == "__main__":
    main()
