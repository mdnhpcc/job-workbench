from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.db import connect, transaction
from backend.sending.repository import SendConflict
from tests.support.sending_fixtures import FakeRenderer, service


def _assert_zero_send_rows(db_path) -> None:
    with connect(db_path) as cx:
        assert cx.execute("SELECT COUNT(*) FROM send_tasks").fetchone()[0] == 0
        assert cx.execute("SELECT COUNT(*) FROM send_steps").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("sql", "params"),
    [
        ("UPDATE jobs SET platform='liepin' WHERE id=?", ()),
        ("UPDATE jobs SET platform='manual', normalized_url=NULL WHERE id=?", ()),
        ("UPDATE jobs SET stable_job_id='manual:placeholder-1' WHERE id=?", ()),
        ("UPDATE jobs SET normalized_url=NULL WHERE id=?", ()),
    ],
)
def test_prepare_and_approve_block_unsupported_jobs_with_zero_persistence(tmp_path, sql, params) -> None:
    sender, jobs, items, _ = service(tmp_path, job_count=2)
    db_path = sender.repository.path
    blocked_job_id = jobs[1]

    # Build a valid snapshot BEFORE mutating the job so we can also test repository.approve() directly.
    valid_snapshots = sender.repository.prepare(items, FakeRenderer())

    with transaction(db_path) as cx:
        cx.execute(sql, (*params, blocked_job_id))

    # 1. prepare() blocks immediately with PLATFORM_SEND_UNSUPPORTED
    with pytest.raises(SendConflict, match="PLATFORM_SEND_UNSUPPORTED"):
        sender.repository.prepare([items[1]], FakeRenderer())

    # 2. service.approve() blocks mixed batch atomically with zero rows written
    with pytest.raises(SendConflict, match="PLATFORM_SEND_UNSUPPORTED"):
        sender.approve("batch-guard-mixed", items)
    _assert_zero_send_rows(db_path)

    # 3. repository.approve() directly also blocks before inserting any send_tasks/send_steps
    with pytest.raises(SendConflict, match="PLATFORM_SEND_UNSUPPORTED"):
        sender.repository.approve("batch-guard-direct", valid_snapshots)
    _assert_zero_send_rows(db_path)

    # 4. Valid BOSS job in the same DB still approves normally
    tasks = sender.approve("batch-guard-valid-boss", [items[0]])
    assert len(tasks) == 1
    assert tasks[0]["job_id"] == jobs[0]


def test_http_approvals_returns_409_platform_send_unsupported_with_zero_rows(tmp_path, monkeypatch) -> None:
    sender, jobs, items, _ = service(tmp_path, job_count=1)
    db_path = sender.repository.path
    with transaction(db_path) as cx:
        cx.execute("UPDATE jobs SET platform='liepin' WHERE id=?", (jobs[0],))

    monkeypatch.setattr(app.state, "adapter_mode", "fixture", raising=False)
    monkeypatch.setattr(app.state, "send_service", sender, raising=False)

    client = TestClient(app, base_url="http://127.0.0.1:8000")
    token = client.get("/api/session").json()["session_token"]
    response = client.post(
        "/api/sending/approvals",
        headers={"X-Session-Token": token},
        json={"batch_id": "approval-http-guard", "items": items},
    )

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "PLATFORM_SEND_UNSUPPORTED"
    assert "连接器发送" in error["message"]
    assert "人工投递" in error["message"]
    _assert_zero_send_rows(db_path)
