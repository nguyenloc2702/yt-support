"""Luật chống spam của cảnh báo đĩa (tools/disk_guard.py) — thuần logic, không I/O."""
from __future__ import annotations

import importlib.util
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "tools" / "disk_guard.py"
_spec = importlib.util.spec_from_file_location("disk_guard", _SRC)
dg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dg)  # type: ignore[union-attr]

COOLDOWN = 6 * 3600
NOW = 1_800_000_000.0


def test_below_threshold_and_healthy_is_quiet():
    assert dg.decide(70.0, 85.0, 0.0, "ok", NOW, COOLDOWN) == "quiet"


def test_crossing_threshold_alerts():
    assert dg.decide(86.0, 85.0, 0.0, "ok", NOW, COOLDOWN) == "alert"


def test_still_high_within_cooldown_does_not_repeat():
    assert dg.decide(88.0, 85.0, NOW - 600, "alerting", NOW, COOLDOWN) == "quiet"


def test_still_high_after_cooldown_alerts_again():
    assert dg.decide(88.0, 85.0, NOW - COOLDOWN - 1, "alerting", NOW, COOLDOWN) == "alert"


def test_dropping_below_sends_one_recovery():
    assert dg.decide(80.0, 85.0, NOW - 60, "alerting", NOW, COOLDOWN) == "recover"
    assert dg.decide(80.0, 85.0, NOW - 60, "ok", NOW, COOLDOWN) == "quiet"


def test_exact_threshold_counts_as_alert():
    assert dg.decide(85.0, 85.0, 0.0, "ok", NOW, COOLDOWN) == "alert"
