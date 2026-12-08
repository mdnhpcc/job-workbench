from __future__ import annotations

import pytest

from backend.db import connect, transaction
from backend.sending.connector import BeforeActionFailure, UnknownOutcome, message_matches, target_matches
from backend.sending.repository import SendConflict
from tests.support.sending_fixtures import FakeConnector, service


def test_two_images_then_text_and_text_only(tmp_path):
    sender, jobs, items, connector = service(tmp_path)
    items[1]["send_images"] = False
    tasks = sender.approve("approval-exec0001", items)
    results = sender.run_batch("approval-exec0001")
    assert [task["status"] for task in results] == ["sent", "sent"]
    assert [kind for _,kind,_ in connector.calls] == ["image", "image", "text", "text"]
    with connect(sender.repository.path) as cx:
        assert cx.execute("SELECT count(*) FROM job_followup_status_versions WHERE status='awaiting_reply'").fetchone()[0] == 2
    with pytest.raises(SendConflict):
        sender.run_batch("approval-exec0001")


def test_preaction_retry_once_skips_failed_job_and_continues(tmp_path):
    connector = FakeConnector([BeforeActionFailure("before"), BeforeActionFailure("before")])
    sender, jobs, items, _ = service(tmp_path, connector=connector)
    sender.approve("approval-exec0002", items)
    results = sender.run_batch("approval-exec0002")
    assert [task["status"] for task in results] == ["failed", "sent"]
    assert results[0]["steps"][0]["attempt_count"] == 2


def test_unknown_and_crash_recovery_never_automatically_resends(tmp_path):
    connector = FakeConnector([UnknownOutcome("unknown")])
    sender, jobs, items, _ = service(tmp_path, 1, connector)
    task = sender.approve("approval-exec0003", items)[0]
    assert sender.run_batch("approval-exec0003")[0]["status"] == "needs_review"
    assert len(connector.calls) == 1
    sender.repository.interrupt_orphaned()
    assert sender.repository.task(task["id"])["status"] == "needs_review"
    with pytest.raises(SendConflict):
        sender.continue_task(task["id"])
    sender.repository.resolve_step(task["id"], confirmed_sent=True)
    sender.continue_task(task["id"])
    assert sender.repository.task(task["id"])["status"] == "sent"
    assert [kind for _,kind,_ in connector.calls] == ["image", "image", "text"]


def test_critical_restart_requires_manual_resolution_and_pending_restart_can_continue(tmp_path):
    sender, jobs, items, connector = service(tmp_path, 1)
    task = sender.approve("approval-exec0004", items)[0]
    sender.repository.claim(task["id"], continued=False)
    sender.repository.begin_step(task["id"], task["steps"][0]["id"])
    sender.repository.interrupt_orphaned()
    assert sender.repository.task(task["id"])["status"] == "needs_review"
    sender.repository.resolve_step(task["id"], confirmed_sent=True)
    sender.continue_task(task["id"])
    assert [kind for _,kind,_ in connector.calls] == ["image", "text"]


def test_accepted_loose_matching_and_failure_markers():
    job = {"job_ref":"abc-123", "company":"虚构星河", "title":"后端工程师"}
    assert target_matches(job,{"id":"abc-123","company":"", "title":""})
    assert target_matches(job,{"id":"","company":"虚构星河科技","title":"资深后端工程师"})
    assert message_matches("您好 你好", "已送达 您好你好", own=False, failed=False, sending=False)
    assert not message_matches("您好", "您好", own=True, failed=True, sending=False)
    assert not message_matches("您好", "您好", own=True, failed=False, sending=True)
