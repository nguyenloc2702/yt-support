"""Scheduling rules for auto-assembly — no ffmpeg, no HTTP.

The assembler is a fake with the same `confirm_and_assemble` signature that
records calls and writes a fake `final_en.mp4`, so these tests pin the timing
and state-machine behaviour, not the rendering pipeline.
"""
from __future__ import annotations

import json
import uuid

import pytest

from backend.app.config import data_dir
from backend.app.service_assembler import (
    AssembleBusyError,
    AssembleLayerError,
    ShortfallWarningError,
    ThumbnailMissingError,
)
from backend.app.service_auto_assemble import DEFAULT_DELAY_SEC, MAX_PER_RUN, scan
from backend.app.service_board import BoardService
from backend.app.service_flags import set_freeze
from backend.app.service_items import ItemService
from backend.app.service_todos import TodoService
from backend.app.store import SQLiteStore


class FakeAssembler:
    """Same public shape as AssemblerService.confirm_and_assemble."""

    def __init__(self, todos, error: Exception | None = None) -> None:
        self.todos = todos
        self.error = error
        self.calls: list[str] = []

    def confirm_and_assemble(
        self,
        item_id: str,
        burn_subtitles: bool = False,
        allow_shortfall: bool = False,
        actor: str = "user",
        watermark_enabled: bool = True,
        watermark_text: str | None = None,
        allow_missing_thumbnail: bool = False,
    ) -> dict:
        self.calls.append(item_id)
        if self.error is not None:
            raise self.error
        out = data_dir() / "objects" / item_id / "exports"
        out.mkdir(parents=True, exist_ok=True)
        (out / "final_en.mp4").write_bytes(b"FAKE_FINAL_MP4")
        return {"item_id": item_id, "status": "completed"}


class _Env:
    def __init__(self, tmp_path) -> None:
        self.store = SQLiteStore(tmp_path / "auto_assemble.db")
        self.items = ItemService(self.store)
        self.todos = TodoService(self.store, self.items)
        self.board = BoardService(self.store, self.items)


@pytest.fixture()
def env(tmp_path):
    return _Env(tmp_path)


def _insert_job(
    store,
    *,
    status: str = "todo",
    audio_dur: float = 8.0,
    shot_count: int = 2,
    with_video: bool = True,
    with_thumbnail: bool = True,
    state: str | None = None,
    after: float | None = None,
    created_at: float = 1000.0,
) -> str:
    """Insert a job whose readiness is fully controlled by the arguments."""
    item_id = f"itm_{uuid.uuid4().hex[:12]}"
    store.execute(
        "INSERT INTO items (id,title,type,status,language,audio_duration_sec,"
        "auto_assemble_after,auto_assemble_state,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            item_id, "auto job", "todo", status, "en", audio_dur,
            after, state, created_at, created_at,
        ),
    )
    seg = audio_dur / shot_count
    for i in range(1, shot_count + 1):
        store.execute(
            "INSERT INTO shots (id,item_id,script_version,index_num,"
            "audio_start_sec,audio_end_sec,status,grandfathered) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                f"sh_{item_id}_{i}", item_id, 1, i,
                (i - 1) * seg, i * seg, "ready", 1,
            ),
        )
    if with_video:
        store.execute(
            "INSERT INTO todo_videos (id,item_id,seq_num,video_asset_id,filename,"
            "duration_sec,covered_shot_indexes,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                f"vid_{item_id}", item_id, 1, f"ast_{item_id}", "clip.mp4",
                audio_dur, json.dumps(list(range(1, shot_count + 1))),
                created_at, created_at,
            ),
        )
    if with_thumbnail:
        store.execute(
            "INSERT INTO todo_images (id,item_id,kind,seq_num,image_asset_id,"
            "filename,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
            (
                f"img_{item_id}", item_id, "thumbnail", 1,
                f"astimg_{item_id}", "thumb.png", created_at, created_at,
            ),
        )
    return item_id


def _row(store, item_id: str) -> dict:
    return store.query_one("SELECT * FROM items WHERE id=?", (item_id,))


def test_first_scan_schedules_without_assembling(env):
    assembler = FakeAssembler(env.todos)
    item_id = _insert_job(env.store)

    res = scan(env.store, assembler, env.board, now_ts=1000.0)

    assert res["scheduled"] == [item_id]
    assert res["assembled"] == []
    assert assembler.calls == []
    assert res["delay_sec"] == DEFAULT_DELAY_SEC

    row = _row(env.store, item_id)
    assert row["auto_assemble_state"] == "waiting"
    assert row["auto_assemble_after"] == pytest.approx(1000.0 + DEFAULT_DELAY_SEC)


def test_assembles_only_after_grace_window(env):
    assembler = FakeAssembler(env.todos)
    item_id = _insert_job(env.store)
    scan(env.store, assembler, env.board, now_ts=1000.0)

    early = scan(env.store, assembler, env.board, now_ts=1899.0)
    assert early["assembled"] == []
    assert assembler.calls == []

    due = scan(env.store, assembler, env.board, now_ts=1901.0)
    assert due["assembled"] == [item_id]
    assert assembler.calls == [item_id]

    row = _row(env.store, item_id)
    assert row["auto_assemble_state"] == "done"
    assert row["auto_assemble_after"] is not None


def test_assembled_job_is_never_reassembled(env):
    assembler = FakeAssembler(env.todos)
    item_id = _insert_job(env.store)
    scan(env.store, assembler, env.board, now_ts=1000.0)
    scan(env.store, assembler, env.board, now_ts=1901.0)
    assert assembler.calls == [item_id]

    later = scan(env.store, assembler, env.board, now_ts=5000.0)

    assert later["assembled"] == []
    assert assembler.calls == [item_id]


def test_missing_thumbnail_is_not_scheduled(env):
    assembler = FakeAssembler(env.todos)
    item_id = _insert_job(env.store, with_thumbnail=False)

    res = scan(env.store, assembler, env.board, now_ts=1000.0)

    assert res["scheduled"] == []
    assert res["assembled"] == []
    assert assembler.calls == []
    row = _row(env.store, item_id)
    assert row["auto_assemble_after"] is None
    assert row["auto_assemble_state"] is None


def test_lost_readiness_clears_deadline(env):
    assembler = FakeAssembler(env.todos)
    item_id = _insert_job(env.store)
    scan(env.store, assembler, env.board, now_ts=1000.0)
    assert _row(env.store, item_id)["auto_assemble_after"] is not None

    env.store.execute("DELETE FROM todo_images WHERE item_id=?", (item_id,))
    res = scan(env.store, assembler, env.board, now_ts=1100.0)

    assert res["assembled"] == []
    assert assembler.calls == []
    row = _row(env.store, item_id)
    assert row["auto_assemble_after"] is None
    assert row["auto_assemble_state"] == "blocked:no_thumbnail"


def test_freeze_blocks_scheduling_and_assembly(env):
    assembler = FakeAssembler(env.todos)
    item_id = _insert_job(env.store)
    set_freeze(env.store, True, "test")

    res = scan(env.store, assembler, env.board, now_ts=1000.0)

    assert res["skipped"] == "frozen"
    assert res["scheduled"] == []
    assert res["assembled"] == []
    assert assembler.calls == []
    row = _row(env.store, item_id)
    assert row["auto_assemble_after"] is None
    assert row["auto_assemble_state"] is None


def test_layer_error_marks_failed_and_is_not_retried(env):
    error = AssembleLayerError(0, 1, 1, "boom", ["ffmpeg"])
    assembler = FakeAssembler(env.todos, error=error)
    item_id = _insert_job(env.store, state="waiting", after=1000.0)

    res = scan(env.store, assembler, env.board, now_ts=1001.0)

    assert res["failed"] == [{"item_id": item_id, "error": "assemble_layer"}]
    row = _row(env.store, item_id)
    assert row["auto_assemble_state"] == "failed:assemble_layer"
    assert row["auto_assemble_after"] is None

    again = scan(env.store, assembler, env.board, now_ts=2000.0)

    assert again["assembled"] == []
    assert again["scheduled"] == []
    assert assembler.calls == [item_id]


@pytest.mark.parametrize(
    "error,code",
    [
        (ThumbnailMissingError({"completion_warning": "no thumb"}), "thumbnail_missing"),
        (ShortfallWarningError({"shortfall_warning": "short"}), "shortfall"),
    ],
)
def test_precheck_errors_mark_failed_and_clear_deadline(env, error, code):
    assembler = FakeAssembler(env.todos, error=error)
    item_id = _insert_job(env.store, state="waiting", after=1000.0)

    res = scan(env.store, assembler, env.board, now_ts=1001.0)

    assert res["failed"] == [{"item_id": item_id, "error": code}]
    row = _row(env.store, item_id)
    assert row["auto_assemble_state"] == f"failed:{code}"
    assert row["auto_assemble_after"] is None


def test_busy_keeps_waiting_state_and_deadline(env):
    assembler = FakeAssembler(env.todos, error=AssembleBusyError("busy"))
    item_id = _insert_job(env.store, state="waiting", after=1000.0)

    res = scan(env.store, assembler, env.board, now_ts=1001.0)

    assert res["failed"] == [{"item_id": item_id, "error": "busy"}]
    row = _row(env.store, item_id)
    assert row["auto_assemble_state"] == "waiting"
    assert row["auto_assemble_after"] == 1000.0


def test_max_per_run_caps_assemblies(env):
    assembler = FakeAssembler(env.todos)
    ids = [
        _insert_job(env.store, state="waiting", after=1000.0, created_at=1000.0 + i)
        for i in range(3)
    ]

    res = scan(env.store, assembler, env.board, now_ts=1001.0)

    assert len(res["assembled"]) == MAX_PER_RUN
    assert len(assembler.calls) == MAX_PER_RUN
    remaining = [i for i in ids if i not in res["assembled"]]
    assert len(remaining) == 1
    row = _row(env.store, remaining[0])
    assert row["auto_assemble_state"] == "waiting"
    assert row["auto_assemble_after"] == 1000.0

    next_run = scan(env.store, assembler, env.board, now_ts=1002.0)
    assert next_run["assembled"] == remaining


def test_dry_run_writes_nothing_and_assembles_nothing(env):
    assembler = FakeAssembler(env.todos)
    fresh = _insert_job(env.store)
    due = _insert_job(env.store, state="waiting", after=1000.0)

    res = scan(env.store, assembler, env.board, now_ts=1001.0, dry_run=True)

    assert res["assembled"] == []
    assert assembler.calls == []
    assert fresh in res["scheduled"]

    fresh_row = _row(env.store, fresh)
    assert fresh_row["auto_assemble_after"] is None
    assert fresh_row["auto_assemble_state"] is None

    due_row = _row(env.store, due)
    assert due_row["auto_assemble_after"] == 1000.0
    assert due_row["auto_assemble_state"] == "waiting"
