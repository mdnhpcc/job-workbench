from __future__ import annotations

import json
import logging
import pytest

from backend.collection.repository import canonical_json, sha256_text
from backend.db import transaction
from backend.local_security import ApiProblem
from backend.sending.boss_connector import BossChatConnector
from backend.sending.connector import BeforeActionFailure, SafetyStop, UnknownOutcome
from backend.sending.native_boss_cdp import (
    BossCdpDisconnectedError,
    BossCdpTimeoutError,
    BossCdpUnreachableError,
)
from backend.sending.repository import SendConflict
from backend.sending.routes import _CONFLICT_MESSAGES, _DEFAULT_CONFLICT_MESSAGE, call
from backend.sending.service import SendExecutionActive
from tests.support.sending_fixtures import FakeConnector, service


def test_cancel_failed_interrupted_and_paused_tasks_unlock_reapproval(tmp_path):
    # 1. Failed task can be cancelled and unlocks fresh re-approval
    connector = FakeConnector([BeforeActionFailure("before"), BeforeActionFailure("before")])
    sender, _, items, _ = service(tmp_path / "case_failed", 1, connector)
    task = sender.approve("approval-fail-unlock-1", items)[0]
    assert sender.run_batch(task["batch_id"])[0]["status"] == "failed"
    with pytest.raises(SendConflict, match="JOB_SEND_RESUMABLE"):
        sender.approve("approval-fail-unlock-2", items)

    cancelled = sender.cancel_task(task["id"])
    assert cancelled["status"] == "cancelled"
    assert cancelled["error_code"] == "USER_CANCELLED"
    summary = sender.repository.batch_summary(task["batch_id"])
    assert summary["failed"] == 0 and summary["cancelled"] == 1 and summary["total"] == 1

    fresh = sender.approve("approval-fail-unlock-3", items)[0]
    assert fresh["status"] == "pending"
    assert sender.run_batch(fresh["batch_id"])[0]["status"] == "sent"

    # 2. Interrupted task can be cancelled and unlocks fresh re-approval
    sender2, _, items2, _ = service(tmp_path / "case_interrupted", 1)
    task2 = sender2.approve("approval-int-unlock-1", items2)[0]
    sender2.repository.interrupt_orphaned()
    assert sender2.repository.task(task2["id"])["status"] == "interrupted"
    cancelled2 = sender2.cancel_task(task2["id"])
    assert cancelled2["status"] == "cancelled"
    assert sender2.repository.batch_summary(task2["batch_id"])["cancelled"] == 1
    fresh2 = sender2.approve("approval-int-unlock-2", items2)[0]
    assert sender2.run_batch(fresh2["batch_id"])[0]["status"] == "sent"

    # 3. Paused task can be cancelled, updates batch summary, and unlocks fresh re-approval
    connector3 = FakeConnector([SafetyStop("captcha", uncertain=False)])
    sender3, _, items3, _ = service(tmp_path / "case_paused", 2, connector3)
    tasks3 = sender3.approve("approval-pause-unlock-1", items3)
    assert [t["status"] for t in sender3.run_batch(tasks3[0]["batch_id"])] == ["paused", "paused"]
    cancelled3 = sender3.cancel_task(tasks3[0]["id"])
    assert cancelled3["status"] == "cancelled"
    summary3 = sender3.repository.batch_summary(tasks3[0]["batch_id"])
    assert summary3["paused"] == 1 and summary3["cancelled"] == 1 and summary3["total"] == 2
    fresh3 = sender3.approve("approval-pause-unlock-2", [items3[0]])[0]
    assert fresh3["status"] == "pending"


def test_sent_running_needs_review_and_cancelled_tasks_remain_non_cancellable(tmp_path):
    # sent & already-cancelled
    sender, _, items, _ = service(tmp_path / "case_protected", 2)
    tasks = sender.approve("approval-prot-1", items)
    sender.cancel_task(tasks[1]["id"])
    with pytest.raises(SendConflict, match="SEND_TASK_NOT_CANCELLABLE"):
        sender.cancel_task(tasks[1]["id"])
    sender.run_batch(tasks[0]["batch_id"])
    assert sender.repository.task(tasks[0]["id"])["status"] == "sent"
    with pytest.raises(SendConflict, match="SEND_TASK_NOT_CANCELLABLE"):
        sender.cancel_task(tasks[0]["id"])

    # running
    sender2, _, items2, _ = service(tmp_path / "case_running", 1)
    task2 = sender2.approve("approval-prot-2", items2)[0]
    sender2.repository.claim(task2["id"], continued=False)
    with pytest.raises(SendConflict, match="SEND_TASK_NOT_CANCELLABLE"):
        sender2.cancel_task(task2["id"])

    # needs_review
    connector3 = FakeConnector([UnknownOutcome("SEND_CONFIRMATION_UNKNOWN")])
    sender3, _, items3, _ = service(tmp_path / "case_review", 1, connector3)
    task3 = sender3.approve("approval-prot-3", items3)[0]
    assert sender3.run_batch(task3["batch_id"])[0]["status"] == "needs_review"
    with pytest.raises(SendConflict, match="SEND_TASK_NOT_CANCELLABLE"):
        sender3.cancel_task(task3["id"])

    # defense-in-depth: a failed task with a corrupted needs_review step still cannot be cancelled
    with transaction(sender3.repository.path) as cx:
        cx.execute("UPDATE send_tasks SET status='failed' WHERE id=?", (task3["id"],))
    with pytest.raises(SendConflict, match="SEND_TASK_NOT_CANCELLABLE"):
        sender3.cancel_task(task3["id"])


def test_routes_call_maps_send_conflict_codes_to_specific_chinese_messages():
    for code, expected_msg in _CONFLICT_MESSAGES.items():
        exc_cls = SendExecutionActive if code == "EXECUTION_ACTIVE" else SendConflict
        with pytest.raises(ApiProblem) as exc_info:
            call(lambda c=code, k=exc_cls: (_ for _ in ()).throw(k(c)))
        assert exc_info.value.status == 409
        assert exc_info.value.code == code
        assert exc_info.value.message == expected_msg
        assert "Traceback" not in exc_info.value.message

    # Unknown code falls back cleanly without leaking raw internals
    with pytest.raises(ApiProblem) as unknown_info:
        call(lambda: (_ for _ in ()).throw(SendConflict("SOME_INTERNAL_UNKNOWN_CODE")))
    assert unknown_info.value.status == 409
    assert unknown_info.value.code == "SOME_INTERNAL_UNKNOWN_CODE"
    assert unknown_info.value.message == _DEFAULT_CONFLICT_MESSAGE


def test_send_service_logs_sanitized_warnings_without_message_body(tmp_path, caplog):
    secret_greeting = "唯一敏感测试文本TOKEN_DO_NOT_LOG_98765"
    connector = FakeConnector([BeforeActionFailure("CHROME_CDP_UNREACHABLE"), BeforeActionFailure("CHROME_CDP_UNREACHABLE")])
    sender, _, items, _ = service(tmp_path, 1, connector)
    with transaction(sender.repository.path) as cx:
        row = cx.execute(
            "SELECT evidence_ids_json,review_status FROM greeting_versions WHERE id=?",
            (items[0]["greeting_version_id"],),
        ).fetchone()
        new_sha = sha256_text(
            canonical_json(
                {
                    "text": secret_greeting,
                    "evidence_ids": json.loads(row["evidence_ids_json"]),
                    "review_status": row["review_status"],
                }
            )
        )
        cx.execute(
            "UPDATE greeting_versions SET text=?,payload_sha256=? WHERE id=?",
            (secret_greeting, new_sha, items[0]["greeting_version_id"]),
        )
    items[0]["send_images"] = False
    task = sender.approve("approval-log-1", items)[0]
    with caplog.at_level(logging.WARNING, logger="backend.sending.service"):
        sender.run_batch(task["batch_id"])
    joined = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "send_before_action_failure" in joined
    assert "CHROME_CDP_UNREACHABLE" in joined
    assert task["id"] in joined
    assert secret_greeting not in joined


def test_boss_connector_classifies_cdp_unreachable_disconnect_and_timeout():
    snap = {"job_ref": "j1", "company": "测试公司", "title": "测试岗", "job_url": "https://www.zhipin.com/job_detail/abc.html"}

    # 1. CDP unreachable -> CHROME_CDP_UNREACHABLE
    events_1: list[str] = []

    class _UnreachableClient:
        def connect(self):
            events_1.append("connect")
            raise BossCdpUnreachableError("CHROME_CDP_UNREACHABLE")

        def close(self):
            events_1.append("close")

    connector_1 = BossChatConnector("http://127.0.0.1:9223", client_factory=lambda *_a, **_kw: _UnreachableClient())
    with pytest.raises(BeforeActionFailure, match="CHROME_CDP_UNREACHABLE"):
        connector_1.perform(snap, "text", "你好")
    assert "close" in events_1

    # 2. Pre-action timeout -> BOSS_PAGE_TIMEOUT (and client closes cleanly)
    events_2: list[str] = []

    class _TimeoutClient:
        current_url = ""
        active_target_id = "t1"

        def connect(self):
            events_2.append("connect")

        def list_targets(self):
            return []

        def open_tab(self):
            events_2.append("open_tab")
            return "t1"

        def navigate(self, url, **kwargs):
            events_2.append(f"navigate:{url}")
            raise BossCdpTimeoutError("BOSS_PAGE_TIMEOUT")

        def close(self):
            events_2.append("close")

    connector_2 = BossChatConnector("http://127.0.0.1:9223", client_factory=lambda *_a, **_kw: _TimeoutClient())
    with pytest.raises(BeforeActionFailure, match="BOSS_PAGE_TIMEOUT"):
        connector_2.perform(snap, "text", "你好")
    assert events_2 == ["connect", "open_tab", f"navigate:{snap['job_url']}", "close"]

    # 3. Pre-action disconnect -> CHROME_CDP_DISCONNECTED
    events_3: list[str] = []

    class _DisconnectClient:
        current_url = ""
        active_target_id = "t1"

        def connect(self):
            events_3.append("connect")

        def list_targets(self):
            return []

        def open_tab(self):
            return "t1"

        def navigate(self, url, **kwargs):
            raise BossCdpDisconnectedError("CHROME_CDP_DISCONNECTED")

        def close(self):
            events_3.append("close")

    connector_3 = BossChatConnector("http://127.0.0.1:9223", client_factory=lambda *_a, **_kw: _DisconnectClient())
    with pytest.raises(BeforeActionFailure, match="CHROME_CDP_DISCONNECTED"):
        connector_3.perform(snap, "text", "你好")
    assert "close" in events_3
