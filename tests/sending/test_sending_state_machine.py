from __future__ import annotations

import pytest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from backend.db import connect
from backend.sending.connector import BeforeActionFailure, SafetyStop
from backend.sending.repository import SendConflict
from tests.support.sending_fixtures import FakeConnector, service


def test_cancel_pending_is_preserved_and_cannot_be_claimed(tmp_path):
    sender, _, items, connector = service(tmp_path, 2)
    tasks = sender.approve("approval-cancel001", items)
    cancelled = sender.cancel_task(tasks[1]["id"])
    assert cancelled["status"] == "cancelled"
    with pytest.raises(SendConflict):
        sender.repository.claim(tasks[1]["id"], continued=False)
    result = sender.run_batch("approval-cancel001")
    assert [task["status"] for task in result] == ["sent", "cancelled"]
    assert len(connector.calls) == 3


def test_cancel_and_claim_have_exactly_one_winner(tmp_path):
    sender, _, items, _ = service(tmp_path, 1)
    task = sender.approve("approval-race0001", items)[0]
    barrier = Barrier(3)

    def attempt(action):
        barrier.wait()
        try:
            return action()
        except SendConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        cancel = pool.submit(attempt, lambda: sender.repository.cancel_pending(task["id"]))
        claim = pool.submit(attempt, lambda: sender.repository.claim(task["id"], continued=False))
        barrier.wait()
        outcomes = [cancel.result(), claim.result()]
    assert sum(value is not None for value in outcomes) == 1
    assert sender.repository.task(task["id"])["status"] in {"cancelled", "running"}


def test_continue_failed_text_skips_successful_images_and_counts_attempts(tmp_path):
    connector = FakeConnector([None, None, BeforeActionFailure("before"), BeforeActionFailure("before")])
    sender, _, items, _ = service(tmp_path, 1, connector)
    task = sender.approve("approval-continue001", items)[0]
    first = sender.run_batch(task["batch_id"])[0]
    assert first["status"] == "failed"
    assert [step["status"] for step in first["steps"]] == ["success", "success", "failed"]
    assert [step["attempt_count"] for step in first["steps"]] == [1, 1, 2]
    result = sender.continue_task(task["id"])
    assert result["status"] == "sent"
    assert [step["attempt_count"] for step in result["steps"]] == [1, 1, 3]
    assert [kind for _, kind, _ in connector.calls] == ["image", "image", "text", "text", "text"]


def test_safety_stop_pauses_batch_until_explicit_resume(tmp_path):
    connector = FakeConnector([SafetyStop("SAFETY_SIGNAL")])
    sender, _, items, _ = service(tmp_path, 2, connector)
    tasks = sender.approve("approval-safety001", items)
    result = sender.run_batch(tasks[0]["batch_id"])
    assert [task["status"] for task in result] == ["paused", "paused"]
    assert len(connector.calls) == 1
    with pytest.raises(SendConflict):
        sender.continue_task(tasks[0]["id"])
    result = sender.continue_batch(tasks[0]["batch_id"])
    assert [task["status"] for task in result] == ["sent", "sent"]


def test_uncertain_safety_stop_requires_resolution_before_batch_resume(tmp_path):
    connector = FakeConnector([SafetyStop("SAFETY_SIGNAL", uncertain=True)])
    sender, _, items, _ = service(tmp_path, 2, connector)
    tasks = sender.approve("approval-safety002", items)
    assert [task["status"] for task in sender.run_batch(tasks[0]["batch_id"])] == ["needs_review", "paused"]
    assert len(connector.calls) == 1
    with pytest.raises(SendConflict, match="BATCH_NEEDS_REVIEW"):
        sender.continue_batch(tasks[0]["batch_id"])
    sender.repository.resolve_step(tasks[0]["id"], confirmed_sent=False)
    assert [task["status"] for task in sender.continue_batch(tasks[0]["batch_id"])] == ["sent", "sent"]


def test_restart_interrupts_pending_and_running_without_execution(tmp_path):
    sender, _, items, connector = service(tmp_path, 2)
    tasks = sender.approve("approval-restart001", items)
    sender.repository.claim(tasks[0]["id"], continued=False)
    sender.repository.interrupt_orphaned()
    assert [task["status"] for task in sender.repository.batch(tasks[0]["batch_id"])] == ["interrupted", "interrupted"]
    assert connector.calls == []
    with pytest.raises(SendConflict):
        sender.run_batch(tasks[0]["batch_id"])
    assert [task["status"] for task in sender.continue_batch(tasks[0]["batch_id"])] == ["sent", "sent"]


def test_batch_summary_keeps_distinct_outcomes(tmp_path):
    sender, _, items, _ = service(tmp_path, 2)
    tasks = sender.approve("approval-summary001", items)
    sender.cancel_task(tasks[1]["id"])
    sender.run_batch(tasks[0]["batch_id"])
    assert sender.repository.batch_summary(tasks[0]["batch_id"]) == {
        "sent": 1, "failed": 0, "closed": 0, "paused": 0, "needs_review": 0, "cancelled": 1,
        "pending": 0, "running": 0, "interrupted": 0, "total": 2,
    }
    with connect(sender.repository.path) as cx:
        assert cx.execute("SELECT count(*) FROM job_followup_status_versions WHERE status='awaiting_reply'").fetchone()[0] == 1


def test_failed_approval_must_continue_frozen_task(tmp_path):
    connector = FakeConnector([BeforeActionFailure("before"), BeforeActionFailure("before")])
    sender, _, items, _ = service(tmp_path, 1, connector)
    task = sender.approve("approval-resume001", items)[0]
    assert sender.run_batch(task["batch_id"])[0]["status"] == "failed"
    with pytest.raises(SendConflict, match="JOB_SEND_RESUMABLE"):
        sender.approve("approval-resume002", items)
    assert sender.continue_task(task["id"])["status"] == "sent"
