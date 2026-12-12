"""Tests for dual style profile resolution (`3d_exploded` vs `stick_hero`)."""
from __future__ import annotations

from backend.app.config import resolve_style_profile
from backend.app import service_contract as ct
from backend.app.store import SQLiteStore


def test_resolve_style_profile_aliases_and_default():
    assert resolve_style_profile(None)["id"] == "3d_exploded"
    assert resolve_style_profile("v3")["id"] == "3d_exploded"
    assert resolve_style_profile("3d_exploded")["id"] == "3d_exploded"
    assert "NOT stick figure" in resolve_style_profile("3d_exploded")["style_block"]

    stick = resolve_style_profile("stick_hero")
    assert stick["id"] == "stick_hero"
    assert resolve_style_profile("stick_man")["id"] == "stick_hero"
    assert resolve_style_profile("stick")["id"] == "stick_hero"
    assert "Stick-Hero" in stick["style_block"]


def test_contract_validates_against_item_style_profile(tmp_path):
    store = SQLiteStore(tmp_path / "style_contract.db")
    store.execute(
        "INSERT INTO items (id,title,type,status,style_lock_version) VALUES "
        "('itm_stick','Stick Job','long_video','todo','stick_hero')"
    )
    stick_block = resolve_style_profile("stick_hero")["style_block"]
    store.execute(
        "INSERT INTO shots (id,item_id,index_num,status,visual_prompt) VALUES "
        "('s1','itm_stick',1,'pending',?)",
        (stick_block + " Stick hero standing on a rocket launchpad, slow push-in.",),
    )
    res = ct.build(store, "itm_stick", 1)
    assert res["style_profile"] == "stick_hero"
    assert res["style_block_present"] is True
    assert res["valid"] is True
