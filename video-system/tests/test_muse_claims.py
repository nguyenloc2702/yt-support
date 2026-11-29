"""3c.1 / 3c.2 / 3c.3 / 3c.4 — giữ chỗ khi gen, siết cờ bỏ qua kiểm tra,
đóng băng nhận việc, đếm chi phí theo muse.

Bối cảnh: `docs/plan_muse_swarm_v2.md` mục 3c. Bốn thứ này là "rẻ mà chặn
tiền" — làm trước pha 1 vì không phụ thuộc UI/identity.

Điểm dễ sai nhất được khoá ở đây: **ai không claim thì không bị chặn**. Job
ISS đang chạy (370/385) dùng agent cũ chưa biết claim, nên guard phải im lặng
với họ — nếu không là tự bắn vào chân giữa lúc đang sản xuất.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("VIDEO_BOARD_ACCEPTANCE") != "1",
    reason="Shot board API cần ffmpeg — bật bằng VIDEO_BOARD_ACCEPTANCE=1",
)


def _make_mp4(path, duration_sec: float = 8.0, color: str = "navy"):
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
def muses(client):
    """3 muse riêng danh tính + owner — claim chỉ có nghĩa khi danh tính khác nhau."""
    from backend.app.main import auth

    extra = {"muse-a": "ingest", "muse-b": "ingest", "muse-c": "ingest", "owner": "admin"}
    saved_env = os.environ.get("VIDEO_API_KEYS")
    saved_keys = dict(auth.keys or {})
    os.environ["VIDEO_API_KEYS"] = (
        "test-admin:admin,test-ingest:ingest,test-read:read,"
        + ",".join(f"{k}:{v}" for k, v in extra.items())
    )
    auth.keys = dict(saved_keys, **extra)
    try:
        yield {k: {"Authorization": f"Bearer {k}"} for k in extra}
    finally:
        if saved_env is None:
            os.environ.pop("VIDEO_API_KEYS", None)
        else:
            os.environ["VIDEO_API_KEYS"] = saved_env
        auth.keys = saved_keys


@pytest.fixture()
def job(client, ingest, muses, wav_file, make_item_fn, import_payload_factory):
    item_id = make_item_fn("claim-tests")
    payload = import_payload_factory(count=3, duration=24.0, seg=8.0)
    payload["audio"]["file_path"] = str(wav_file(24.0))
    r = client.post(f"/api/v1/items/{item_id}/shots/import", headers=ingest, json=payload)
    assert r.status_code == 201, r.text
    return item_id


@pytest.fixture(autouse=True)
def _clean_freeze(store_fixture):
    """Mỗi test bắt đầu với hệ thống KHÔNG đóng băng."""
    from backend.app import service_flags
    service_flags.set_freeze(store_fixture, False, "test")
    yield
    service_flags.set_freeze(store_fixture, False, "test")


def _claim(client, hdrs, job_id, index, actor):
    return client.post(f"/api/v1/todos/{job_id}/shots/{index}/gen-claim",
                       headers=hdrs[actor])


def _upload(client, hdrs, job_id, actor, index, tmp_path, seq=1):
    clip = _make_mp4(tmp_path / f"c{index}_{seq}.mp4",
                     color="navy" if seq % 2 else "darkgreen")
    with open(clip, "rb") as f:
        return client.post(
            f"/api/v1/todos/{job_id}/videos",
            headers=hdrs[actor],
            files={"file": ("clip.mp4", f, "video/mp4")},
            data={"shot_index": str(index), "seq_num": str(seq),
                  "covered_shot_indexes": str(index)},
        )


# --------------------------------------------------------------------------
# 3c.1 — giữ chỗ khi gen/upload
# --------------------------------------------------------------------------
def test_second_muse_cannot_claim_same_shot(client, muses, job):
    first = _claim(client, muses, job, 1, "muse-a")
    assert first.status_code == 200, first.text
    assert first.json()["claim_lease_until"] > time.time()

    second = _claim(client, muses, job, 1, "muse-b")
    assert second.status_code == 409, second.text
    assert second.json()["code"] == "shot_taken"
    assert "muse-a" in second.json()["detail"]


def test_same_muse_can_reclaim_to_extend(client, muses, job):
    assert _claim(client, muses, job, 1, "muse-a").status_code == 200
    again = _claim(client, muses, job, 1, "muse-a")
    assert again.status_code == 200, again.text


def test_expired_lease_frees_the_shot(client, muses, job, store_fixture):
    assert _claim(client, muses, job, 1, "muse-a").status_code == 200
    # Giả lập muse-a bỏ ngang: lease về quá khứ.
    store_fixture.execute(
        "UPDATE shots SET claim_lease_until=? WHERE item_id=? AND index_num=1",
        (time.time() - 60, job),
    )
    assert _claim(client, muses, job, 1, "muse-b").status_code == 200


def test_release_only_by_holder(client, muses, job):
    assert _claim(client, muses, job, 1, "muse-a").status_code == 200
    wrong = client.delete(f"/api/v1/todos/{job}/shots/1/gen-claim", headers=muses["muse-b"])
    assert wrong.status_code == 200 and wrong.json()["released"] is False
    right = client.delete(f"/api/v1/todos/{job}/shots/1/gen-claim", headers=muses["muse-a"])
    assert right.json()["released"] is True
    assert _claim(client, muses, job, 1, "muse-b").status_code == 200


def test_dispatch_claims_and_skips_shot_held_by_other(client, muses, job):
    r1 = client.get(f"/api/v1/todos/{job}/shots/next", headers=muses["muse-a"])
    assert r1.status_code == 200, r1.text
    body1 = r1.json()
    assert body1["reason"] == "empty_ready"
    assert body1["claim_lease_until"] > time.time()
    taken = body1["shot"]["index_num"]

    r2 = client.get(f"/api/v1/todos/{job}/shots/next", headers=muses["muse-b"])
    assert r2.status_code == 200, r2.text
    body2 = r2.json()
    assert body2["reason"] == "empty_ready"
    assert body2["shot"]["index_num"] != taken, "muse-b nhận lại đúng shot muse-a đang giữ"


def test_upload_blocked_when_other_muse_holds_shot(client, muses, job, tmp_path):
    assert _claim(client, muses, job, 1, "muse-a").status_code == 200
    res = _upload(client, muses, job, "muse-b", 1, tmp_path)
    assert res.status_code == 409, res.text
    assert res.json()["code"] == "shot_taken"


def test_upload_allowed_when_nobody_claimed(client, muses, job, tmp_path):
    """Tương thích ngược: agent cũ không claim vẫn upload được (job ISS)."""
    res = _upload(client, muses, job, "muse-b", 1, tmp_path)
    assert res.status_code == 201, res.text


def test_upload_by_holder_clears_claim(client, muses, job, tmp_path, store_fixture):
    assert _claim(client, muses, job, 1, "muse-a").status_code == 200
    assert _upload(client, muses, job, "muse-a", 1, tmp_path).status_code == 201
    row = store_fixture.query_one(
        "SELECT claimed_by FROM shots WHERE item_id=? AND index_num=1", (job,))
    assert row["claimed_by"] is None


def test_claim_error_does_not_leak_api_key(client, muses, job, store_fixture):
    """`VIDEO_API_KEYS` dùng chính key làm identity ⇒ message 409 suýt in nguyên
    văn khoá của người khác. Phải che phần giữa."""
    secret = "sk-abcdef1234567890abcdef1234567890"
    store_fixture.execute(
        "UPDATE shots SET claimed_by=?, claim_lease_until=? "
        "WHERE item_id=? AND index_num=1",
        (secret, time.time() + 600, job),
    )
    r = _claim(client, muses, job, 1, "muse-b")
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert "abcdef1234567890abcdef" not in detail, detail
    assert "sk-abcde" in detail


# --------------------------------------------------------------------------
# 3c.2 — cờ "bỏ qua kiểm tra" chỉ manager
# --------------------------------------------------------------------------
def test_ingest_cannot_allow_shortfall(client, ingest, job):
    r = client.post(f"/api/v1/todos/{job}/confirm-assemble",
                    headers=ingest, json={"allow_shortfall": True})
    assert r.status_code == 403, r.text
    assert "manager" in r.text


def test_ingest_can_still_allow_missing_thumbnail(client, ingest, job):
    """`allow_missing_thumbnail` GIỮ cho ingest: thiếu thumbnail không làm hỏng
    video, và agent hiện tại không upload thumbnail. Chỉ `allow_shortfall` mới bị siết."""
    r = client.post(f"/api/v1/todos/{job}/confirm-assemble",
                    headers=ingest, json={"allow_missing_thumbnail": True})
    assert r.status_code != 403, r.text


def test_shortfall_bypass_has_env_escape_hatch(client, ingest, job, monkeypatch):
    """Job cũ bị kẹt vì shortfall thì owner mở cửa bằng env, không cần deploy."""
    monkeypatch.setenv("VIDEO_ALLOW_INGEST_SHORTFALL_BYPASS", "1")
    r = client.post(f"/api/v1/todos/{job}/confirm-assemble",
                    headers=ingest, json={"allow_shortfall": True})
    assert r.status_code != 403, r.text


def test_ingest_can_assemble_without_bypass_flags(client, ingest, job):
    """Không dùng cờ thì vẫn được ráp — chỉ bị chặn ở board gate, không 403 quyền."""
    r = client.post(f"/api/v1/todos/{job}/confirm-assemble",
                    headers=ingest, json={})
    assert r.status_code != 403, r.text


# --------------------------------------------------------------------------
# 3c.3 — đóng băng nhận việc
# --------------------------------------------------------------------------
def test_freeze_blocks_dispatch_but_not_reads(client, muses, job):
    assert client.post("/api/v1/system/freeze", headers=muses["owner"],
                       json={"reason": "prompt sai"}).status_code == 200
    r = client.get(f"/api/v1/todos/{job}/shots/next", headers=muses["muse-a"])
    assert r.status_code == 200, r.text
    assert r.json()["reason"] == "system_frozen"
    assert "prompt sai" in r.json()["frozen_reason"]
    # Đọc vẫn chạy
    assert client.get(f"/api/v1/items/{job}/shots", headers=muses["muse-a"]).status_code == 200


def test_freeze_blocks_upload(client, muses, job, tmp_path):
    client.post("/api/v1/system/freeze", headers=muses["owner"], json={"reason": "stop"})
    res = _upload(client, muses, job, "muse-a", 1, tmp_path)
    assert res.status_code == 409, res.text
    assert res.json()["code"] == "system_frozen"


def test_unfreeze_restores_work(client, muses, job):
    client.post("/api/v1/system/freeze", headers=muses["owner"], json={})
    assert client.post("/api/v1/system/unfreeze",
                       headers=muses["owner"]).status_code == 200
    r = client.get(f"/api/v1/todos/{job}/shots/next", headers=muses["muse-a"])
    assert r.json()["reason"] == "empty_ready"


def test_freeze_requires_manager(client, muses):
    assert client.post("/api/v1/system/freeze",
                       headers=muses["muse-a"], json={}).status_code == 403


def test_flags_endpoint_reports_state(client, muses):
    client.post("/api/v1/system/freeze", headers=muses["owner"], json={"reason": "x"})
    body = client.get("/api/v1/system/flags", headers=muses["muse-a"]).json()
    assert body["freeze"]["frozen"] is True
    assert body["freeze"]["reason"] == "x"


# --------------------------------------------------------------------------
# 3c.4 — đếm chi phí theo muse
# --------------------------------------------------------------------------
def test_scoreboard_counts_uploads_and_reviews(client, muses, job, tmp_path):
    assert _upload(client, muses, job, "muse-b", 1, tmp_path).status_code == 201
    body = client.get("/api/v1/muse/scoreboard?days=7", headers=muses["owner"]).json()
    by_id = {x["identity"]: x for x in body["identities"]}
    assert "muse-b" in by_id, body
    assert by_id["muse-b"]["uploads"] >= 1
    assert by_id["muse-b"]["reject_rate"] is not None


def test_scoreboard_requires_manager(client, muses):
    assert client.get("/api/v1/muse/scoreboard",
                      headers=muses["muse-a"]).status_code == 403
