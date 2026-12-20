"""Tests for Component 0: Automated Long-Form Script Factory."""
from __future__ import annotations

import pytest

from backend.app import service_proposals as prop_mod
from backend.app import service_script_factory as sf
from backend.app import service_show_bible as show_bible
from backend.app.store import SQLiteStore


@pytest.fixture()
def store(tmp_path):
    st = SQLiteStore(tmp_path / "script_factory.db")
    sf.ensure(st)
    return st


@pytest.fixture(autouse=True)
def _heat_gate_off(monkeypatch):
    """Luồng proposal cũ trong file này không gửi heat_check — heat gate có
    test riêng ở test_heat_gate.py."""
    monkeypatch.setenv("VIDEO_HEAT_GATE", "off")


def _sample_ledger():
    return [
        {"claim": "ISS total pressurized mass", "value": "420 tonnes", "sources": ["https://www.nasa.gov/iss-facts"]},
        {"claim": "Deorbit contract award", "value": "$843 million", "sources": ["https://www.nasa.gov/deorbit", "https://esa.int/iss"]},
        {"claim": "Orbital speed", "value": "27,600 km/h", "sources": ["https://www.nasa.gov/orbit"]},
        {"claim": "Target retirement year", "value": "2030", "sources": ["https://www.nasa.gov/transition"]},
        {"claim": "Crew capacity", "value": "7 astronauts", "sources": ["https://www.nasa.gov/crew"]},
    ]


def _sample_refs():
    return [
        {"label": "ISS Truss Diagram", "era_or_subject": "2024 LEO", "url_or_note": "https://nasa.gov/truss.jpg"},
        {"label": "US Deorbit Vehicle", "era_or_subject": "SpaceX Dragon tug", "url_or_note": "https://nasa.gov/deorbit.jpg"},
        {"label": "Skylab 1979 Debris", "era_or_subject": "1979 Western Australia", "url_or_note": "https://nasa.gov/skylab.jpg"},
    ]


def _sample_chapters():
    return [
        {"chapter_id": "ch_1", "title": "The Paradox", "shot_from": 1, "shot_to": 2, "palette": "deep void blue + amber"},
        {"chapter_id": "ch_2", "title": "Structural Stress", "shot_from": 3, "shot_to": 3, "palette": "industrial crimson"},
        {"chapter_id": "ch_3", "title": "The Tug Machine", "shot_from": 4, "shot_to": 5, "palette": "metallic silver"},
        {"chapter_id": "ch_4", "title": "Re-entry Physics", "shot_from": 6, "shot_to": 6, "palette": "plasma orange"},
    ]


def _sample_shots():
    return [
        {
            "index": 1,
            "chapter_id": "ch_1",
            "narration": "A 420 tonnes laboratory orbits overhead at 27,600 km/h, and soon NASA will destroy it.",
            "duration_sec": 12.0,
            "callout_spec": {"items": [{"kind": "stat_card", "value": "420", "unit": "TONNES", "label": "ISS MASS"}]},
        },
        {"index": 2, "chapter_id": "ch_1", "narration": "By 2030 its core trusses exceed fatigue limits.", "duration_sec": 11.0},
        {"index": 3, "chapter_id": "ch_2", "narration": "Micro-cracks form inside pressurized modules.", "duration_sec": 12.0},
        {"index": 4, "chapter_id": "ch_3", "narration": "Instead of abandoning it, NASA pays $843 million for a custom tug.", "duration_sec": 13.0},
        {"index": 5, "chapter_id": "ch_3", "narration": "Seven astronauts finish the final handover.", "duration_sec": 11.0},
        {"index": 6, "chapter_id": "ch_4", "narration": "Point Nemo waits across an empty Pacific corridor.", "duration_sec": 12.0},
    ]


def test_end_to_end_signal_to_promoted_v2_job_and_buffer_cap(store):
    # 1. Signal ingest + dedupe
    ing = sf.ingest_signals(store, [
        {"source_kind": "primary_feed", "source_name": "NASA", "title": "Why NASA Must Destroy a $150B Station", "url": "https://nasa.gov/1", "style_profile": "3d_exploded"},
        {"source_kind": "primary_feed", "source_name": "NASA", "title": "Why NASA Must Destroy a $150B Station!", "url": "https://nasa.gov/1", "style_profile": "3d_exploded"},
    ])
    assert ing["added"] == 1 and ing["skipped"] == 1
    sig_id = ing["signals"][0]["id"]

    # 2. Dispatch signal_pitch via next_factory_task
    t_pitch = sf.next_factory_task(store, "muse-01")
    assert t_pitch["reason"] == "signal_pitch"
    assert t_pitch["script_factory"]["signal"]["id"] == sig_id

    # 3. Muse submits long_video proposal + 3 blind judges review >= 9.0 -> awaiting_owner
    psvc = prop_mod.ProposalService(store)
    created = psvc.create_proposal("muse-01", {
        "title": "Why NASA Must Destroy a $150B Station",
        "hook": "In 2030, humanity will intentionally crash its greatest machine into the ocean.",
        "mode": "long_video",
        "style_profile": "3d_exploded",
        "target_seconds": 780,
        "paradox": "Too dangerous to leave up, too valuable to crash",
        "key_numbers": ["420 tonnes", "$843 million", "2030"],
        "visual_scenes": ["Exploded ISS truss", "SpaceX tug docking", "Point Nemo re-entry"],
        "signal_id": sig_id,
    })
    pid = created["proposal"]["id"]
    for judge in ("muse-02", "muse-03"):
        psvc.submit_proposal_review(
            judge, pid,
            {"paradox_hook": 2.9, "visualizability": 2.8,
             "data_richness": 1.8, "evergreen_appeal": 1.8},
            "Nghịch lý tự đứng được trong một câu: quá nguy hiểm để giữ, quá giá "
            "trị để bỏ. Số liệu 420 tấn và $843 triệu đều có nguồn, dựng được "
            "bằng ảnh truss thật. Người xem tò mò vì sao phải đốt cả trạm.",
        )
    assert psvc.get_proposal(pid)["status"] == "awaiting_owner"

    # 4. Owner approves -> auto creates script_factory_job in stage='needs_research'
    approved = psvc.approve_proposal(pid)
    jid = approved["script_factory_job"]["id"]
    assert approved["script_factory_job"]["stage"] == "needs_research"

    # 5. Researcher submits Fact Ledger + References (blocks < 5 facts)
    with pytest.raises(sf.ScriptFactoryError):
        sf.submit_research(store, jid, "muse-05", {"fact_ledger": _sample_ledger()[:2], "references": _sample_refs()})
    job = sf.submit_research(store, jid, "muse-05", {"fact_ledger": _sample_ledger(), "references": _sample_refs()})
    assert job["stage"] == "needs_script"

    # 6. Writer submits full script
    job = sf.submit_script(store, jid, "muse-06", {
        "title": "ISS Death Date",
        "hook_4_sentences": ["Humanity built it.", "It weighs 420 tonnes.", "It travels 27,600 km/h.", "And in 2030 it dies."],
        "era_anchor": "2024-2030 Low Earth Orbit",
        "cast_archetypes": ["matte 3D astronauts"],
        "chapters": _sample_chapters(),
        "shots": _sample_shots(),
    })
    assert job["stage"] == "needs_critique"

    # 7. Self-critique forbidden; Critic rejects once -> needs_revision -> Writer fixes -> Critic approves -> auto promoted!
    with pytest.raises(sf.ScriptFactoryError) as e_self:
        sf.submit_critique(store, jid, "muse-06", {"verdict": "approve", "fact_check_passed": True, "retention_score": 95, "blocking_issues": []})
    assert e_self.value.code == "self_critique_forbidden"

    job = sf.submit_critique(store, jid, "muse-07", {
        "verdict": "reject",
        "fact_check_passed": True,
        "retention_score": 82,
        "blocking_issues": ["Shot 3 needs specific heat loop number"],
        "fix_instructions": "Sharpen chapter 2 heat rejection transition before docking scene.",
    })
    assert job["stage"] == "needs_revision"
    assert sf.next_factory_task(store, "muse-08")["reason"] == "script_revision"

    sf.submit_script(store, jid, "muse-06", {
        "title": "ISS Death Date",
        "hook_4_sentences": ["Humanity built it.", "It weighs 420 tonnes.", "It travels 27,600 km/h.", "And in 2030 it dies."],
        "era_anchor": "2024-2030 Low Earth Orbit",
        "cast_archetypes": ["matte 3D astronauts"],
        "chapters": _sample_chapters(),
        "shots": _sample_shots(),
    })
    promoted = sf.submit_critique(store, jid, "muse-07", {
        "verdict": "approve",
        "fact_check_passed": True,
        "retention_score": 94,
        "blocking_issues": [],
    })
    assert promoted["stage"] == "promoted"
    new_item_id = promoted["item_id"]
    assert new_item_id is not None

    # Promoted item is pipeline_version=2 and Show Bible is locked!
    itm = store.query_one("SELECT pipeline_version, style_lock_version FROM items WHERE id=?", (new_item_id,))
    assert itm["pipeline_version"] == 2
    assert itm["style_lock_version"] == "3d_exploded"
    assert show_bible.get(store, new_item_id)["locked"] is True

    # 8. Buffer cap = 1 stops new signal_pitch once ready queue >= 1
    sf.ingest_signals(store, [{"source_kind": "rss", "source_name": "CSB", "title": "Refinery Vapor Cloud", "style_profile": "3d_exploded"}])
    import os
    os.environ["VIDEO_MAX_READY_SCRIPTS"] = "1"
    try:
        assert sf.next_factory_task(store, "muse-09") is None
    finally:
        os.environ.pop("VIDEO_MAX_READY_SCRIPTS", None)


def test_youtube_atom_outlier_scoring_ranks_top_outlier(store):
    atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
          xmlns:media="http://search.yahoo.com/mrss/"
          xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <title>Routine Update</title>
        <link rel="alternate" href="https://www.youtube.com/watch?v=vid1"/>
        <media:group>
          <media:description>Regular video</media:description>
          <media:community><media:statistics views="100000"/></media:community>
        </media:group>
      </entry>
      <entry>
        <title>Another Regular</title>
        <link rel="alternate" href="https://www.youtube.com/watch?v=vid2"/>
        <media:group>
          <media:description>Regular video 2</media:description>
          <media:community><media:statistics views="120000"/></media:community>
        </media:group>
      </entry>
      <entry>
        <title>Why Concrete Dam Exploded</title>
        <link rel="alternate" href="https://www.youtube.com/watch?v=vid3"/>
        <media:group>
          <media:description>Huge failure mechanics breakdown</media:description>
          <media:community><media:statistics views="950000"/></media:community>
        </media:group>
      </entry>
      <entry>
        <title>Short clip #shorts</title>
        <link rel="alternate" href="https://www.youtube.com/shorts/vid4"/>
        <media:group>
          <media:description>Ignored short</media:description>
          <media:community><media:statistics views="2000000"/></media:community>
        </media:group>
      </entry>
    </feed>"""
    parsed = sf._parse_feed_xml(atom_xml, "youtube_channel", "Exploded Works", "3d_exploded", outlier_multiplier=1.8, min_views=100000)
    assert len(parsed) == 3  # #shorts bị loại
    sf.ingest_signals(store, parsed)
    sigs = sf.list_signals(store)
    assert sigs[0]["title"] == "Why Concrete Dam Exploded"
    import json as _json
    m = _json.loads(sigs[0]["metrics_json"])
    assert m["is_outlier"] is True
    assert m["outlier_ratio"] >= 7.0
    t = sf.next_factory_task(store, "muse-outlier")
    assert t["script_factory"]["signal"]["title"] == "Why Concrete Dam Exploded"


def test_long_script_quality_gate_blocks_degenerate_and_allows_full_script(store):
    """Kịch bản >15 phút (target > 900s) phải đủ nội dung: không lặp, đủ từ, đủ giờ.
    Script rỗng/lặp như mẫu 6 shot bị 422 script_quality_unmet; critic cũng không
    thể approve script chưa đạt."""
    psvc = prop_mod.ProposalService(store)
    created = psvc.create_proposal("muse-01", {
        "title": "Long script gate topic",
        "hook": "A paradox hook written for the long script quality gate test.",
        "mode": "long_video", "style_profile": "3d_exploded", "target_seconds": 1080,
        "paradox": "Ownership is not control",
        "key_numbers": ["420 tonnes", "$843 million"],
        "visual_scenes": ["Board room", "Cap table"],
    })
    pid = created["proposal"]["id"]
    job = sf.create_job_from_proposal(store, pid, actor="owner")
    sf.submit_research(store, job["id"], "muse-02", {
        "fact_ledger": _sample_ledger(), "references": _sample_refs(),
    })
    base = {
        "hook_4_sentences": ["One.", "Two is longer.", "Three is longer still.", "Four is the longest sentence here."],
        "era_anchor": "2023-2026", "cast_archetypes": ["founder", "board", "investor"],
        "chapters": [
            {"title": f"Chapter {i}", "text": f"Chapter {i} body", "palette": "navy", "lighting_mood": "cold"}
            for i in range(1, 5)
        ],
    }
    short_shots = [
        {"index": i, "shot_type": "scene", "duration_sec": 30,
         "narration": "ISS total pressurized mass is 420 tonnes and the deorbit contract is $843 million."}
        for i in range(1, 7)
    ]
    with pytest.raises(sf.ScriptFactoryError) as err:
        sf.submit_script(store, job["id"], "muse-03", {**base, "shots": short_shots})
    assert err.value.code == "script_quality_unmet"
    assert "tối thiểu" in err.value.message

    long_shots = []
    for i in range(1, 19):
        filler = " ".join(f"beat{i}word{j}" for j in range(1, 115))
        long_shots.append({
            "index": i, "shot_type": "scene", "duration_sec": 60,
            "narration": f"Shot {i}: 420 tonnes of station hardware; {filler}",
        })
    out = sf.submit_script(store, job["id"], "muse-03", {**base, "shots": long_shots})
    assert out["stage"] == "needs_critique"

    crit = sf.submit_critique(store, job["id"], "muse-04", {
        "verdict": "approve", "fact_check_passed": True, "retention_score": 92,
        "blocking_issues": [], "fix_instructions": "",
    }, auto_promote=False)
    assert crit["stage"] == "ready_for_production"


def test_submit_script_enforces_strict_callout_rules(store):
    """P0-1: script gate dùng cùng luật strict với prompt authoring."""
    psvc = prop_mod.ProposalService(store)
    created = psvc.create_proposal("muse-01", {
        "title": "Strict callout at script gate",
        "hook": "A paradox hook written for the strict callout script gate test.",
        "mode": "long_video", "style_profile": "3d_exploded", "target_seconds": 1080,
        "paradox": "Short labels are not shorter ideas",
        "key_numbers": ["420 tonnes", "$843 million"],
        "visual_scenes": ["Board room", "Cap table"],
    })
    job = sf.create_job_from_proposal(store, created["proposal"]["id"], actor="owner")
    sf.submit_research(store, job["id"], "muse-02", {
        "fact_ledger": _sample_ledger(), "references": _sample_refs(),
    })
    base = {
        "hook_4_sentences": ["One.", "Two is longer.", "Three is longer still.", "Four is the longest sentence here."],
        "era_anchor": "2023-2026", "cast_archetypes": ["founder", "board", "investor"],
        "chapters": [
            {"title": f"Chapter {i}", "text": f"Chapter {i} body", "palette": "navy", "lighting_mood": "cold"}
            for i in range(1, 5)
        ],
    }

    def _shots(first_callout):
        out = []
        for i in range(1, 19):
            filler = " ".join(f"beat{i}word{j}" for j in range(1, 115))
            shot = {
                "index": i, "shot_type": "scene", "duration_sec": 60,
                "narration": f"Shot {i}: 420 tonnes of station hardware; {filler}",
            }
            if i == 1 and first_callout is not None:
                shot["callout_spec"] = first_callout
            out.append(shot)
        return out

    with pytest.raises(sf.ScriptFactoryError) as e_long:
        sf.submit_script(store, job["id"], "muse-03", {**base, "shots": _shots({
            "items": [{"kind": "stat_card", "value": "420", "unit": "TONNES",
                       "start_sec": 1.0, "end_sec": 9.0}],
        })})
    assert e_long.value.code == "callout_too_long"

    with pytest.raises(sf.ScriptFactoryError) as e_many:
        sf.submit_script(store, job["id"], "muse-03", {**base, "shots": _shots({
            "items": [
                {"kind": "stat_card", "value": "420", "start_sec": 0.5, "end_sec": 3.0},
                {"kind": "stat_card", "value": "2030", "start_sec": 3.5, "end_sec": 6.0},
                {"kind": "stat_card", "value": "$843M", "start_sec": 6.5, "end_sec": 9.0},
            ],
        })})
    assert e_many.value.code == "too_many_callouts"

    ok = sf.submit_script(store, job["id"], "muse-03", {**base, "shots": _shots({
        "items": [{"kind": "stat_card", "value": "420", "unit": "TONNES",
                   "start_sec": 1.0, "end_sec": 4.0}],
    })})
    assert ok["stage"] == "needs_critique"
