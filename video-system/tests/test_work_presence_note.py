"""Presence ghi nhận từ work/next phải nói đúng lý do idle (không gán bừa 'hết việc')."""
from __future__ import annotations

from backend.app.main import _note_work_presence, store
from backend.app import service_muse_identity


def _mk_muse(name: str) -> None:
    if not store.query_one("SELECT 1 FROM muse_identities WHERE name=?", (name,)):
        service_muse_identity.create_identity(store, name, scope="ingest")


def _state(name: str) -> dict:
    return store.query_one("SELECT * FROM muse_presence WHERE identity=?", (name,))


def test_no_work_with_clip_gen_cooldown_is_not_labeled_hết_việc():
    who = "muse-pcool"
    _mk_muse(who)
    _note_work_presence(who, {
        "shot": None, "reason": "no_work",
        "clip_gen_cooldown": {"reason": "budget_exhausted", "cooldown_until": 9999999999},
        "retry_after_sec": 300,
    })
    row = _state(who)
    assert row["state"] == "idle"
    assert "clip_gen cooldown" in row["note"]
    assert "budget_exhausted" in row["note"]
    assert row["note"] != "hết việc"


def test_preflight_and_true_idle_notes():
    who = "muse-ppre"
    _mk_muse(who)
    _note_work_presence(who, {"shot": None, "reason": "preflight_required"})
    assert "preflight_required" in _state(who)["note"]
    _note_work_presence(who, {"shot": None, "reason": "no_work"})
    assert _state(who)["note"] == "hết việc"
