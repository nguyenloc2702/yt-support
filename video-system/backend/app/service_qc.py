"""Automatic QC — geometry ONLY (plan §4.B.5).

Two different contracts, do not mix them up:

- **Video** (`run_video_qc`): geometry + the presence of burned-in text is a
  defect, because the style contract forbids text inside generated frames.
- **Keyframe** (`run_keyframe_qc`): geometry only. On-screen text is an OVERLAY
  concern — `service_overlays.py` draws it on top after the fact — so a clean
  keyframe is the CORRECT output and is never compared against
  `on_screen_text`.

Character colour/expression is HUMAN QC at batch review; this module never
claims it. Fail-closed applies to the geometry adapters: if the probe adapter is
not configured, the shot is held with QC_TOOL_UNAVAILABLE, never silently
passed (the repo-old disease of placeholder validators returning True).
"""
from __future__ import annotations

from . import domain
from .providers import AdapterNotConfigured, registry
from .config import RENDER_SPEC


class QcResult:
    def __init__(self) -> None:
        self.checks: list[dict] = []
        self.reason: domain.HeldReason | None = None
        self.detail: str | None = None

    def ok(self) -> bool:
        return self.reason is None

    def _fail(self, reason: domain.HeldReason, detail: str) -> None:
        if self.reason is None:
            self.reason = reason
            self.detail = detail


def run_video_qc(video_path: str, shot: dict, narration_keyframes: dict) -> QcResult:
    """QC a generated shot against render_spec. `shot` is a DB row dict."""
    res = QcResult()
    spec = RENDER_SPEC
    adapter = registry.require_probe()
    try:
        info = adapter.probe_video(video_path)
    except AdapterNotConfigured:
        res._fail(domain.HeldReason.QC_TOOL_UNAVAILABLE, "probe adapter not configured")
        return res

    v = spec["video"]
    if (info.get("width"), info.get("height")) != (v["width"], v["height"]):
        res._fail(domain.HeldReason.RESOLUTION_FAIL,
                  f"got {info.get('width')}x{info.get('height')}")
    if abs(info.get("fps", 0) - v["fps"]) > 0.01:
        res._fail(domain.HeldReason.SPEC_MISMATCH, f"fps {info.get('fps')} != {v['fps']}")
    if info.get("codec") != v["codec"] or info.get("pix_fmt") != v["pix_fmt"]:
        res._fail(domain.HeldReason.SPEC_MISMATCH,
                  f"codec/pix_fmt {info.get('codec')}/{info.get('pix_fmt')}")
    expected = float(shot["audio_end_sec"]) - float(shot["audio_start_sec"])
    tol = spec["qc"]["duration_tolerance_sec"]
    if abs(float(info.get("duration", 0)) - expected) > tol:
        res._fail(domain.HeldReason.DURATION_MISMATCH,
                  f"video {info.get('duration')}s vs audio {expected}s (±{tol}s)")

    # Text law: NO shot clip may contain text — not even quote/diagram. Wording
    # and numbers are burned later by the overlay layer, so any text already in
    # the clip becomes a duplicate. OCR unavailable => cannot pass.
    ocr = None
    try:
        ocr = registry.require_ocr()
    except AdapterNotConfigured:
        res._fail(domain.HeldReason.QC_TOOL_UNAVAILABLE,
                  "ocr adapter not configured — text law unverifiable")
    if ocr is not None:
        try:
            seen = ocr.ocr(video_path, at_seconds=info.get("duration", 0) / 2)
        except AdapterNotConfigured:
            res._fail(domain.HeldReason.QC_TOOL_UNAVAILABLE, "ocr raised not-configured")
            return res
        if seen.strip():
            res._fail(domain.HeldReason.VIDEO_TEXT_LEAK, f"unexpected text: {seen.strip()!r}")
    return res


def run_keyframe_qc(image_path: str, shot: dict) -> QcResult:
    """Keyframe QC: size only. Style check is a separate adapter gate.

    On-screen text is NOT checked here on purpose. The style contract forbids
    text/letters/numbers inside generated images ("no text, no letters, no
    numbers"), so any `on_screen_text` is an OVERLAY concern drawn later by
    `service_overlays.py` — never burned into the keyframe. Comparing OCR of
    the clean keyframe against `on_screen_text` would fail every correct image
    the moment a writer populates that field.
    """
    res = QcResult()
    v = RENDER_SPEC["video"]
    try:
        adapter = registry.require_probe()
        dims = adapter.probe_image(image_path)
    except AdapterNotConfigured:
        res._fail(domain.HeldReason.QC_TOOL_UNAVAILABLE, "probe adapter not configured")
        return res
    if (dims.get("width"), dims.get("height")) != (v["width"], v["height"]):
        res._fail(domain.HeldReason.KEYFRAME_SIZE_FAIL,
                  f"got {dims.get('width')}x{dims.get('height')}")
    return res
