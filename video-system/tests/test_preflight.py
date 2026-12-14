"""Preflight gate: thieu ack dung version thi khong duoc nhan viec/upload."""
from __future__ import annotations

import time

import pytest

from backend.app import service_preflight as pf
from backend.app.store import SQLiteStore


@pytest.fixture()
def store(tmp_path):
    return SQLiteStore(tmp_path / "preflight.db")


def test_missing_ack_blocks(store):
    st = pf.status(store, "muse-01")
    assert st["ok"] is False
    assert set(st["missing"]) == set(pf.REQUIRED)
    with pytest.raises(pf.PreflightError) as e:
        pf.require(store, "muse-01")
    assert e.value.status_code == 428
    assert e.value.code == "preflight_required"


def test_wrong_version_rejected(store):
    body = dict(pf.REQUIRED)
    body["read_sop"] = "ops/muse-sop.md@v1"
    with pytest.raises(pf.PreflightError) as e:
        pf.ack(store, "muse-01", body)
    assert e.value.status_code == 422
    assert e.value.code == "invalid_preflight"
    assert pf.status(store, "muse-01")["ok"] is False


def test_correct_ack_passes_and_expires(store):
    st = pf.ack(store, "muse-01", dict(pf.REQUIRED))
    assert st["ok"] is True
    assert st["missing"] == []
    assert pf.require(store, "muse-01")["ok"] is True

    # Het han -> phai ack lai.
    store.execute(
        "UPDATE muse_preflight SET expires_at=? WHERE identity=?",
        (time.time() - 1, "muse-01"),
    )
    st2 = pf.status(store, "muse-01")
    assert st2["ok"] is False
    assert set(st2["missing"]) == set(pf.REQUIRED)


def test_playbook_v2_single_line_ack(store):
    st = pf.ack(store, "muse-02", {"playbook": pf.PLAYBOOK_V2, "brief": pf.BRIEF})
    assert st["ok"] is True
    assert st["playbook"] == pf.PLAYBOOK_V2
    assert st["missing"] == []


def test_playbook_alone_is_not_enough_without_the_brief(store):
    """Ack playbook một dòng KHÔNG được đi qua cửa.

    Đây là lỗ thật: ack playbook có sẵn từ trước, brief thêm sau. Nếu nhánh
    `pb_val == PLAYBOOK_V2` ghi thẳng rồi trả `status()` thì brief không bao giờ
    chặn ai — luật "xong việc phải kéo việc kế tiếp" không tới được muse và owner
    vẫn phải poke tay.
    """
    with pytest.raises(pf.PreflightError) as e:
        pf.ack(store, "muse-03", {"playbook": pf.PLAYBOOK_V2})
    assert e.value.status_code == 422
    assert e.value.code == "brief_required"
    assert pf.status(store, "muse-03")["ok"] is False


def test_old_ack_row_without_brief_is_blocked(store):
    """Muse đã ack đủ 4 mục cũ, chưa ack brief → vẫn bị chặn.

    Mô phỏng đúng trạng thái prod lúc thêm brief: `muse_preflight` đầy dòng hợp
    lệ nhưng cột `brief` NULL. Nếu `status` bỏ qua brief thì cửa này vô dụng với
    toàn bộ muse đang chạy.
    """
    pf._ensure(store)
    store.execute(
        "INSERT INTO muse_preflight "
        "(identity,read_sop,read_contract,gate,rubric,playbook,topic_rubric,acked_at,expires_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (
            "muse-04", pf.REQUIRED["read_sop"], pf.REQUIRED["read_contract"],
            pf.REQUIRED["gate"], pf.REQUIRED["rubric"], pf.PLAYBOOK_V2, None,
            time.time(), time.time() + 3600,
        ),
    )
    st = pf.status(store, "muse-04")
    assert st["ok"] is False
    assert st["missing"] == ["brief"]

    st2 = pf.ack(store, "muse-04", {"playbook": pf.PLAYBOOK_V2, "brief": pf.BRIEF})
    assert st2["ok"] is True
    assert st2["missing"] == []


def test_brief_wrong_version_rejected(store):
    with pytest.raises(pf.PreflightError) as e:
        pf.ack(store, "muse-05", {
            "playbook": pf.PLAYBOOK_V2, "brief": "MUSE_TASK_V9@v0"})
    assert e.value.status_code == 422
    assert e.value.code == "invalid_preflight"


def test_blocked_preflight_carries_the_brief_text(store):
    """Chưa qua cửa thì chính câu trả lời của lần poll phải chứa toàn văn brief."""
    st = pf.status(store, "muse-06")
    assert st["ok"] is False
    assert "brief" in st["missing"]
    assert "LUẬT SỐ 1" in st["brief_text"]
    assert "/api/v1/work/next" in st["brief_text"]


def test_ok_preflight_does_not_ship_the_brief_text(store):
    """Qua cửa rồi thì không nhét lại 10KB vào mỗi lần gọi `work/next`."""
    pf.ack(store, "muse-07", {"playbook": pf.PLAYBOOK_V2, "brief": pf.BRIEF})
    st = pf.status(store, "muse-07")
    assert st["ok"] is True
    assert "brief_text" not in st


def test_brief_doc_ships_with_the_repo():
    """File brief phải nằm trong `docs/` để deploy rsync mang lên prod."""
    text = pf.brief_text()
    assert text, f"không đọc được {pf.BRIEF_DOC}"
    assert "MUSE_TASK_V9@v1" in text
