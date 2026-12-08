from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import threading
import time

import pytest

from backend.collection.repository import ActiveTaskExists, QuotaExceeded, SHANGHAI
from backend.collection.connectors.fixture import InMemoryFixtureConnector
from backend.collection.schemas import CreateTaskRequest
from backend.collection.service import CollectionExecutionActive, CollectionService
from backend.collection.schemas import CollectionSettings
from backend.db import connect
from backend.preparation.service import PreparationService
from tests.support.collection_fixtures import card, repository, search, settings


def new_task(repo, fixture="local-basic", **setting_changes):
    return repo.create_task(fixture, search(), settings(**setting_changes))


def test_same_batch_idempotency_refresh_nodes_and_task_queue_isolation(tmp_path):
    repo = repository(tmp_path)
    task_a = new_task(repo)
    due = []
    for index in range(1, 12):
        batch = repo.reserve_batch(task_a, f"a-{index}", 60)
        first = repo.stage_card(batch, card(), search())
        duplicate = repo.stage_card(batch, card(), search())
        assert not duplicate["inserted"]
        if first["inserted"] and first["queue_status"] == "queued":
            due.append(index)
        repo.finish_batch(batch)
    assert due == [1]
    repo.set_status(task_a, "paused", "user_paused")
    task_b = new_task(repo)
    batch_b = repo.reserve_batch(task_b, "b-1", 60)
    encounter_b = repo.stage_card(batch_b, card(company="虚构 B 公司"), search())
    assert encounter_b["queue_status"] == "not_due"
    assert len(repo.due_encounters(task_a)) == 1
    assert all(item["card"]["company"] == "虚构星河科技有限公司" for item in repo.due_encounters(task_a))
    assert repo.due_encounters(task_b) == []
    queued_a = repo.due_encounters(task_a)[0]
    with pytest.raises(ValueError, match="QUEUE_TASK_MISMATCH"):
        repo.reserve_detail(task_b, queued_a["id"], queued_a["queue_token"], 150)
    with pytest.raises(ValueError, match="QUEUE_TOKEN_MISMATCH"):
        repo.reserve_detail(task_a, queued_a["id"], "wrong-token", 150)


def test_list_and_detail_quota_boundaries_failures_count_and_midnight_changes_date(tmp_path):
    repo = repository(tmp_path)
    task = new_task(repo)
    before = datetime(2026, 9, 19, 23, 59, tzinfo=SHANGHAI)
    for index in range(60):
        repo.reserve_batch(task, f"batch-{index}", 60, clock=lambda: before)
    with pytest.raises(QuotaExceeded, match="LIST_QUOTA_REACHED"):
        repo.reserve_batch(task, "batch-61", 60, clock=lambda: before)
    after = before + timedelta(minutes=2)
    repo.reserve_batch(task, "next-day", 60, clock=lambda: after)
    queue_batch = 1
    encounters = []
    for index in range(151):
        encounters.append(repo.stage_card(queue_batch, card(f"job-{index}"), search()))
    for encounter in encounters[:150]:
        repo.reserve_detail(task, encounter["encounter_id"], encounter["token"], 150, clock=lambda: before)
    with pytest.raises(QuotaExceeded, match="DETAIL_QUOTA_REACHED"):
        repo.reserve_detail(task, encounters[150]["encounter_id"], encounters[150]["token"], 150, clock=lambda: before)
    repo.reserve_detail(task, encounters[150]["encounter_id"], encounters[150]["token"], 150, clock=lambda: after)
    with connect(repo.path) as connection:
        assert connection.execute("SELECT count(*) FROM collection_batches WHERE quota_date='2026-09-19'").fetchone()[0] == 60
        assert connection.execute("SELECT count(*) FROM collection_detail_attempts WHERE quota_date='2026-09-19'").fetchone()[0] == 150


def test_two_concurrent_starts_only_one_succeeds_and_restart_interrupts(tmp_path):
    repo = repository(tmp_path)
    def attempt():
        try:
            return new_task(repo)
        except ActiveTaskExists:
            return "blocked"
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: attempt(), range(2)))
    assert results.count("blocked") == 1
    task_id = next(value for value in results if value != "blocked")
    repo.set_status(task_id, "running")
    assert repo.interrupt_orphaned_tasks() == 1
    assert repo.task(task_id)["status"] == "interrupted"
    assert repo.task(task_id)["counts"]["batches"] == 0


def test_defaults_and_multiplier_contract():
    defaults = CollectionSettings()
    assert defaults.max_batches_per_combo == 5
    assert defaults.delay_multiplier == 1.5
    assert defaults.daily_list_limit == 60 and defaults.daily_detail_limit == 150
    assert CollectionSettings(delay_multiplier=1).delay_multiplier == 1
    assert CollectionSettings(delay_multiplier=5).delay_multiplier == 5
    with pytest.raises(ValueError):
        CollectionSettings(delay_multiplier=.5)
    with pytest.raises(ValueError):
        CollectionSettings(delay_multiplier=5.5)


def test_pause_manual_continue_same_task_and_safety_signal_stops_whole_task(tmp_path):
    repo = repository(tmp_path)
    service = CollectionService(repo, PreparationService(repo.path))
    task = service.create(CreateTaskRequest())
    paused = service.pause(task["id"])
    assert paused["id"] == task["id"] and paused["status"] == "paused"
    with pytest.raises(ValueError, match="TASK_NOT_RUNNABLE"):
        service.run(task["id"])
    assert repo.task(task["id"])["status"] == "paused"
    completed = service.run(task["id"], continued=True)
    assert completed["id"] == task["id"] and completed["status"] == "completed"
    assert completed["continued_count"] == 1 and len(service.results(task["id"])) == 3

    safety = service.create(CreateTaskRequest(fixture_id="local-safety"))
    stopped = service.run(safety["id"])
    assert stopped["status"] == "failed" and stopped["stop_reason"] == "safety_captcha"
    assert stopped["counts"]["batches"] == 1
    assert stopped["counts"]["scanned"] == 0 and stopped["counts"]["detail_success"] == 0


def test_running_pause_interrupts_multiplier_wait_preserves_status_and_retries_new_batch_reservation(tmp_path):
    repo = repository(tmp_path)
    waiting = threading.Event()

    class BlockingConnector(InMemoryFixtureConnector):
        def wait(self, _seconds, stopped):
            waiting.set()
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                if stopped():
                    return True
                time.sleep(.01)
            raise AssertionError("pause did not interrupt the running wait")

    service = CollectionService(repo, PreparationService(repo.path), BlockingConnector)
    task = service.create(CreateTaskRequest())
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(service.run, task["id"])
        assert waiting.wait(1)
        paused = service.pause(task["id"])
        result = running.result(timeout=3)
    assert paused["status"] == result["status"] == "paused"
    assert result["stop_reason"] == "user_paused"
    assert result["counts"]["batches"] == 1

    completed = CollectionService(repo, PreparationService(repo.path)).run(task["id"], continued=True)
    assert completed["status"] == "completed" and completed["continued_count"] == 1
    attempts = repo.batch_attempts(task["id"], "广州:Python:1")
    assert [item["status"] for item in attempts] == ["reserved", "completed"]
    assert [item["batch_key"] for item in attempts] == ["广州:Python:1:attempt-1", "广州:Python:1:attempt-2"]


def test_interrupted_reserved_detail_is_not_auto_run_and_continue_creates_new_attempt(tmp_path):
    repo = repository(tmp_path)
    task_id = repo.create_task("local-basic", search(), settings())
    batch_id = repo.reserve_batch(task_id, "seed", 60)
    encounter = repo.stage_card(batch_id, card(), search())
    repo.finish_batch(batch_id)
    first_attempt = repo.reserve_detail(task_id, encounter["encounter_id"], encounter["token"], 150)
    repo.set_status(task_id, "running")
    assert repo.interrupt_orphaned_tasks() == 1
    with connect(repo.path) as connection:
        assert connection.execute("SELECT status FROM collection_detail_attempts WHERE id=?", (first_attempt,)).fetchone()[0] == "reserved"
        before_attempts = connection.execute("SELECT count(*) FROM collection_detail_attempts").fetchone()[0]
    time.sleep(.02)
    with connect(repo.path) as connection:
        assert connection.execute("SELECT count(*) FROM collection_detail_attempts").fetchone()[0] == before_attempts

    completed = CollectionService(repo, PreparationService(repo.path)).run(task_id, continued=True)
    assert completed["status"] == "completed"
    with connect(repo.path) as connection:
        rows = connection.execute("SELECT id,status FROM collection_detail_attempts WHERE encounter_id=? ORDER BY id", (encounter["encounter_id"],)).fetchall()
    assert [(row["id"], row["status"]) for row in rows] == [(first_attempt, "reserved"), (first_attempt + 1, "promoted")]


def test_concurrent_service_run_has_one_owner_covering_connector_enter_through_exit(tmp_path):
    repo = repository(tmp_path)
    entered, release, exited = threading.Event(), threading.Event(), threading.Event()
    counts = {"created": 0, "active": 0, "maximum": 0}
    guard = threading.Lock()

    class EnterGate(InMemoryFixtureConnector):
        def __init__(self, fixture_id):
            super().__init__(fixture_id)
            with guard:
                counts["created"] += 1

        def __enter__(self):
            with guard:
                counts["active"] += 1
                counts["maximum"] = max(counts["maximum"], counts["active"])
            self.actions.append("owner_entered")
            entered.set()
            assert release.wait(2), "test did not release connector enter gate"
            return self

        def __exit__(self, *_):
            with guard:
                counts["active"] -= 1
            exited.set()

    service = CollectionService(repo, PreparationService(repo.path), EnterGate)
    task = service.create(CreateTaskRequest())
    with ThreadPoolExecutor(max_workers=2) as pool:
        owner = pool.submit(service.run, task["id"])
        try:
            assert entered.wait(1)
            with pytest.raises(CollectionExecutionActive, match="COLLECTION_EXECUTION_ACTIVE"):
                service.run(task["id"])
            paused = service.pause(task["id"])
            assert paused["status"] == "paused" and counts == {"created": 1, "active": 1, "maximum": 1}
        finally:
            release.set()
        owner_result = owner.result(timeout=3)
    assert exited.is_set() and owner_result["status"] == "paused"
    assert owner_result["cursor"]["actions"] == ["owner_entered"]
    assert counts == {"created": 1, "active": 0, "maximum": 1}


def test_fast_pause_continue_waits_for_old_owner_then_new_owner_controls_cursor_and_terminal_state(tmp_path):
    repo = repository(tmp_path)
    waiting, release_wait, first_exited = threading.Event(), threading.Event(), threading.Event()
    counts = {"created": 0, "active": 0, "maximum": 0}
    guard = threading.Lock()

    class WaitGate(InMemoryFixtureConnector):
        def __enter__(self):
            with guard:
                counts["active"] += 1
                counts["maximum"] = max(counts["maximum"], counts["active"])
            return self

        def __exit__(self, *_):
            with guard:
                counts["active"] -= 1
            first_exited.set()

        def wait(self, _seconds, stopped):
            self.actions.append("old_owner_wait")
            waiting.set()
            assert release_wait.wait(2), "test did not release runner wait gate"
            return stopped()

    class NextOwner(InMemoryFixtureConnector):
        def __enter__(self):
            with guard:
                counts["active"] += 1
                counts["maximum"] = max(counts["maximum"], counts["active"])
            return self

        def __exit__(self, *_):
            with guard:
                counts["active"] -= 1

    def factory(fixture_id):
        with guard:
            counts["created"] += 1
            sequence = counts["created"]
        return WaitGate(fixture_id) if sequence == 1 else NextOwner(fixture_id)

    service = CollectionService(repo, PreparationService(repo.path), factory)
    task = service.create(CreateTaskRequest())
    with ThreadPoolExecutor(max_workers=1) as pool:
        old_owner = pool.submit(service.run, task["id"])
        try:
            assert waiting.wait(1)
            paused = service.pause(task["id"])
            assert paused["status"] == "paused" and paused["counts"]["batches"] == 1
            with pytest.raises(CollectionExecutionActive, match="COLLECTION_EXECUTION_ACTIVE"):
                service.run(task["id"], continued=True)
            assert not first_exited.is_set()
        finally:
            release_wait.set()
        old_result = old_owner.result(timeout=3)
    assert first_exited.is_set() and old_result["status"] == "paused"
    assert old_result["cursor"]["actions"] == ["old_owner_wait"]

    completed = service.run(task["id"], continued=True)
    assert completed["status"] == "completed" and completed["continued_count"] == 1
    persisted = repo.task(task["id"])
    assert "old_owner_wait" not in persisted["cursor"]["actions"] and "list:1" in persisted["cursor"]["actions"]
    assert counts == {"created": 2, "active": 0, "maximum": 1}
    assert [item["status"] for item in repo.batch_attempts(task["id"], "广州:Python:1")] == ["reserved", "completed"]


def test_connector_factory_exception_releases_service_execution_for_next_task(tmp_path):
    repo = repository(tmp_path)
    calls = 0

    def factory(fixture_id):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("connector construction failed")
        return InMemoryFixtureConnector(fixture_id)

    service = CollectionService(repo, PreparationService(repo.path), factory)
    first = service.create(CreateTaskRequest())
    failed = service.run(first["id"])
    assert failed["status"] == "failed" and failed["stop_reason"] == "RuntimeError"
    second = service.create(CreateTaskRequest())
    completed = service.run(second["id"])
    assert completed["status"] == "completed" and calls == 2
