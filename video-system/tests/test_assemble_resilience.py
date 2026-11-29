"""Ráp video: chống 2 lượt song song, giữ file tạm khi lỗi, và KHÔNG nuốt stderr.

Bối cảnh sự cố 2026-11-29 (job ISS): ráp thất bại 2 lần ở 2 shot khác nhau
(105 rồi 7), cùng exit 255, clip gốc ffprobe vẫn tốt và chạy đúng câu lệnh của
server ở máy khác thì pass. Nguyên nhân: `systemctl restart` của deploy giết
uvicorn giữa lúc ffmpeg đang chạy. Nhưng lỗi chỉ lộ ra được sau khi đọc log
server, vì API trả 500 trắng và `-v error` bị nuốt.

Ba thứ được khoá ở đây:
1. hai lượt ráp song song không được chạy (chúng ghi đè file tạm của nhau —
   đây cũng là cách tạo ra "Invalid data found" trên clip lành);
2. lỗi ffmpeg phải trả về stderr thật + giữ file tạm để lần sau chạy tiếp;
3. ráp xong mới dọn `_tmp_norm`.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest


def _make_mp4(path: Path, duration_sec: float = 8.0, color: str = "navy") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = shutil.which("ffmpeg") or r"C:\ffmpeg\ffmpeg-8.1-essentials_build\bin\ffmpeg.exe"
    cmd = [ffmpeg, "-y", "-f", "lavfi",
           "-i", f"color=c={color}:s=640x360:r=24:d={duration_sec:.3f}",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
           "-movflags", "+faststart", str(path)]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    if res.returncode != 0:
        pytest.skip(f"ffmpeg không dựng được clip test: {res.stderr[:200]}")
    return path


@pytest.fixture()
def fast_offline_tts(monkeypatch):
    monkeypatch.setenv("VIDEO_OFFLINE_TTS", "1")
    monkeypatch.setenv("VIDEO_OFFLINE_SEARCH", "1")


@pytest.fixture()
def ready_job(client, ingest, approve_shots, fast_offline_tts, tmp_path):
    """Job có audio thật + clip đã qua 2 pass ⇒ gate mở, sẵn sàng ráp."""
    r = client.post("/api/v1/todos/from-script", headers=ingest, json={
        "title": "Assemble resilience",
        "script_text": "The station has a death date. Nobody wants to say it out loud.",
        "bgm_enabled": False,
    })
    assert r.status_code == 201, r.text
    item_id = r.json()["item_id"]

    detail = client.get(f"/api/v1/todos/{item_id}", headers=ingest).json()
    shots = (detail.get("shot_checklist") or {}).get("shots") or []
    assert shots, "from-script không tạo shot nào"

    clip = _make_mp4(tmp_path / "clip1.mp4")
    with open(clip, "rb") as fh:
        up = client.post(
            f"/api/v1/todos/{item_id}/videos",
            headers=ingest,
            files={"file": ("clip.mp4", fh, "video/mp4")},
            data={"seq_num": "1", "covered_shot_indexes": str(shots[0]["index"])},
        )
    assert up.status_code == 201, up.text

    approve_shots(item_id)
    return item_id


def _norm_dir(item_id: str) -> Path:
    from backend.app.config import data_dir
    return data_dir() / "objects" / item_id / "exports" / "_tmp_norm"


def _lock(item_id: str) -> Path:
    from backend.app.config import data_dir
    return data_dir() / "objects" / item_id / ".assemble.lock"


def _assemble(client, admin, item_id):
    return client.post(
        f"/api/v1/todos/{item_id}/confirm-assemble",
        headers=admin,
        json={"allow_missing_thumbnail": True},
    )


def test_second_assemble_while_one_is_running_returns_409(client, admin, ready_job):
    """Hai lượt ráp song song ghi đè file tạm của nhau — phải chặn, và chặn
    TRƯỚC khi item bị đổi sang `assembling` (không để job kẹt)."""
    lock = _lock(ready_job)
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(f"{os.getpid()} {time.time():.0f}\n", encoding="utf-8")

    r = client.post(f"/api/v1/todos/{ready_job}/confirm-assemble", headers=admin, json={"allow_missing_thumbnail": True})
    assert r.status_code == 409, r.text
    assert r.json()["error"] == "assemble_busy"

    detail = client.get(f"/api/v1/todos/{ready_job}", headers=admin).json()
    assert detail["status"] != "assembling", "item bị kẹt ở assembling vì lock chặn sau transition"


def test_stale_lock_does_not_block(client, admin, ready_job, store_fixture):
    """Lock của tiến trình đã chết (quá 90 phút) phải được thu hồi, không khoá vĩnh viễn."""
    lock = _lock(ready_job)
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(f"999999 {time.time() - 7200:.0f}\n", encoding="utf-8")

    r = client.post(f"/api/v1/todos/{ready_job}/confirm-assemble", headers=admin, json={"allow_missing_thumbnail": True})
    assert r.status_code != 409 or r.json().get("error") != "assemble_busy", r.text
    assert not lock.exists(), "lock cũ phải được dọn sau khi ráp xong"


def test_ffmpeg_failure_returns_real_stderr(client, admin, ready_job):
    """Lỗi ffmpeg phải trả stderr thật (trước đây là 500 trắng)."""
    norm_dir = _norm_dir(ready_job)
    norm_dir.mkdir(parents=True, exist_ok=True)
    # Chặn đường ghi của layer đầu: đặt một THƯ MỤC đúng tên file đích.
    blocker = norm_dir / "norm_0000.mp4"
    blocker.mkdir()

    r = client.post(f"/api/v1/todos/{ready_job}/confirm-assemble", headers=admin, json={"allow_missing_thumbnail": True})
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["error"] == "assemble_ffmpeg_failed", body
    layer = body["failed_layer"]
    assert layer["shot_index"] == 0
    assert layer["returncode"] != 0
    assert layer["stderr"], "stderr rỗng — lại nuốt lỗi rồi"
    assert "ffmpeg" in layer["command"]


def test_failure_keeps_temp_dir_for_resume(client, admin, ready_job):
    """Thất bại KHÔNG được xoá `_tmp_norm`: lần sau phải chạy tiếp, không làm lại từ shot 1."""
    norm_dir = _norm_dir(ready_job)
    norm_dir.mkdir(parents=True, exist_ok=True)
    (norm_dir / "norm_0000.mp4").mkdir()  # blocker cho layer 0

    client.post(f"/api/v1/todos/{ready_job}/confirm-assemble", headers=admin, json={"allow_missing_thumbnail": True})
    assert norm_dir.exists(), "file tạm bị xoá sau khi lỗi ⇒ lượt sau phải làm lại từ đầu"

    # Lock phải được nhả dù ráp lỗi — nếu không, item bị khoá tới 90 phút.
    assert not _lock(ready_job).exists(), "lock không được nhả sau khi ráp lỗi"


def test_success_cleans_temp_dir(client, admin, ready_job):
    """Ráp thành công thì dọn `_tmp_norm` (không để rác 300MB)."""
    r = client.post(f"/api/v1/todos/{ready_job}/confirm-assemble", headers=admin, json={"allow_missing_thumbnail": True})
    assert r.status_code == 200, r.text
    assert not _norm_dir(ready_job).exists()
    assert not _lock(ready_job).exists()


def test_norm_is_complete_detects_truncated_file(tmp_path):
    """Resume chỉ tin file đã đủ frame; file cụt phải bị coi là chưa xong."""
    from backend.app.service_assembler import _norm_is_complete

    good = _make_mp4(tmp_path / "good.mp4", duration_sec=2.0)
    assert _norm_is_complete(good, 40) is True       # 2s @ 24fps ~ 48 frame
    assert _norm_is_complete(good, 200) is False, "đòi 200 frame nhưng file chỉ có ~48"

    cut = tmp_path / "cut.mp4"
    raw = good.read_bytes()
    cut.write_bytes(raw[: len(raw) // 3])
    assert _norm_is_complete(cut, 10) is False

    assert _norm_is_complete(tmp_path / "khong-ton-tai.mp4", 1) is False
