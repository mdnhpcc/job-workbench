"""Synthetic-only runner regression: safe failures, continued work, and stop boundaries."""
import pytest

from backend.collection.connectors.fixture import InMemoryFixtureConnector, SafetySignal
from backend.collection.connectors.native_cdp import ConnectorTerminalError, DetailPageTimeoutError
from backend.collection.runner import CollectionRunner
from backend.collection.schemas import Detail
from backend.db import connect
from backend.preparation.service import PreparationService
from tests.support.collection_fixtures import card, repository, search, settings, valid_detail


class FaultConnector(InMemoryFixtureConnector):
    def __init__(self, error):
        super().__init__("local-basic")
        self.error = error
        self.detail_calls = []

    def detail(self, identifier):
        self.detail_calls.append(identifier)
        if len(self.detail_calls) == 1:
            raise self.error
        return Detail(raw_text=valid_detail(), acquired_at="TEST ONLY")


def queued(tmp_path, error):
    repo = repository(tmp_path)
    task = repo.create_task("local-basic", search(), settings(max_batches_per_combo=1))
    batch = repo.reserve_batch(task, "广州:Python:1:attempt-1", 60)
    for identifier in ("test-a", "test-b", "test-c"):
        repo.stage_card(batch, card(identifier), search())
    repo.finish_batch(batch)
    repo.set_status(task, "paused", "TEST ONLY queued")
    connector = FaultConnector(error)
    result = CollectionRunner(repo, PreparationService(repo.path), lambda _: connector).run(task, continued=True)
    with connect(repo.path) as cx:
        attempts = [dict(row) for row in cx.execute("SELECT encounter_id,status,error FROM collection_detail_attempts ORDER BY id")]
        batches = cx.execute("SELECT count(*) FROM collection_batches").fetchone()[0]
    return repo, task, connector, result, attempts, batches


def test_known_page_timeout_keeps_safe_stage_then_promotes_later_jobs(tmp_path):
    repo, task, connector, result, attempts, batches = queued(tmp_path, TimeoutError("BOSS_PAGE_TIMEOUT"))
    assert result["status"] == "completed"
    assert [row["status"] for row in attempts] == ["failed", "promoted", "promoted"]
    assert attempts[0]["error"] == "TimeoutError:BOSS_PAGE_TIMEOUT:page-read"
    assert connector.detail_calls == ["test-a", "test-b", "test-c"]
    assert len(repo.results(task)) == 2 and not repo.due_encounters(task)
    assert batches == result["progress"]["list_used"] == 1
    assert result["progress"]["detail_used"] == 3


@pytest.mark.parametrize("error", [TimeoutError("secret https://example.test/?token=private"), RuntimeError("secret credential"), TimeoutError("BOSS_PAGE_TIMEOUT", "secret")])
def test_unknown_messages_are_not_persisted(tmp_path, error):
    _, _, connector, result, attempts, _ = queued(tmp_path, error)
    assert result["status"] == "completed" and len(connector.detail_calls) == 3
    assert attempts[0]["error"] == type(error).__name__
    assert all(word not in attempts[0]["error"] for word in ("secret", "https", "token", "private", "credential"))


def test_ipc_timeout_stays_terminal_and_stops_further_reservations(tmp_path):
    error = ConnectorTerminalError("IPC_TIMEOUT", "evaluate")
    repo, task, connector, result, attempts, batches = queued(tmp_path, error)
    assert result["status"] == "failed" and result["stop_reason"] == str(error)
    assert len(attempts) == 1 and attempts[0]["error"] == str(error)
    assert attempts[0]["status"] == "failed" and connector.detail_calls == ["test-a"]
    assert len(repo.due_encounters(task)) == 2 and batches == 1
    assert result["progress"]["detail_used"] == 1


def test_safety_signal_stops_without_later_reservations(tmp_path):
    repo, task, connector, result, attempts, batches = queued(tmp_path, SafetySignal("captcha"))
    assert result["status"] == "failed" and result["stop_reason"] == "safety_captcha"
    assert len(attempts) == 1 and attempts[0]["status"] == "reserved"
    assert connector.detail_calls == ["test-a"] and len(repo.due_encounters(task)) == 3
    assert batches == 1 and result["progress"]["detail_used"] == 1


def test_native_cdp_runtime_relaxes_only_page_navigate_timeout_cap():
    from pathlib import Path

    runtime_src = (
        Path(__file__).resolve().parents[2]
        / "backend"
        / "collection"
        / "connectors"
        / "native_cdp_runtime.mjs"
    ).read_text(encoding="utf-8")
    assert "export const EVALUATE_MAX_TIMEOUT_MS = 30000;" in runtime_src
    assert "const maxTimeout = (method === 'Page.navigate' || method === 'Runtime.evaluate') ? EVALUATE_MAX_TIMEOUT_MS : 6000;" in runtime_src
    assert "Math.max(1, Math.min(maxTimeout, timeout))" in runtime_src


def test_single_detail_navigate_timeout_skips_job_and_completes_batch(tmp_path):
    repo, task, connector, result, attempts, batches = queued(tmp_path, DetailPageTimeoutError("detail_navigate_timeout"))
    assert result["status"] == "completed"
    assert [row["status"] for row in attempts] == ["failed", "promoted", "promoted"]
    assert attempts[0]["error"] == "detail_navigate_timeout"
    assert connector.detail_calls == ["test-a", "test-b", "test-c"]
    assert len(repo.results(task)) == 2 and batches == 1


def test_three_consecutive_detail_timeouts_interrupt_task_and_allow_continue(tmp_path):
    repo = repository(tmp_path)
    task = repo.create_task("local-basic", search(), settings(max_batches_per_combo=1))
    batch = repo.reserve_batch(task, "广州:Python:1:attempt-1", 60)
    for identifier in ("test-a", "test-b", "test-c", "test-d"):
        repo.stage_card(batch, card(identifier), search())
    repo.finish_batch(batch)
    repo.set_status(task, "paused", "TEST ONLY queued")

    class ThreeTimeoutThenOkConnector(InMemoryFixtureConnector):
        def __init__(self):
            super().__init__("local-basic")
            self.calls = []

        def detail(self, identifier):
            self.calls.append(identifier)
            if identifier in {"test-a", "test-b", "test-c"}:
                raise DetailPageTimeoutError("detail_navigate_timeout")
            return Detail(raw_text=valid_detail(), acquired_at="TEST ONLY")

    runner = CollectionRunner(repo, PreparationService(repo.path), lambda _: ThreeTimeoutThenOkConnector())
    first = runner.run(task, continued=True)
    assert first["status"] == "interrupted"
    assert first["stop_reason"] == "consecutive_detail_timeouts"
    assert len(repo.due_encounters(task)) == 1

    # Can resume cleanly via continued=True because status is interrupted
    resumed = runner.run(task, continued=True)
    assert resumed["status"] == "completed"
    assert len(repo.results(task)) == 1 and not repo.due_encounters(task)


def test_non_consecutive_detail_timeouts_reset_counter_on_success(tmp_path):
    repo = repository(tmp_path)
    task = repo.create_task("local-basic", search(), settings(max_batches_per_combo=1))
    batch = repo.reserve_batch(task, "广州:Python:1:attempt-1", 60)
    for identifier in ("test-a", "test-b", "test-c", "test-d", "test-e"):
        repo.stage_card(batch, card(identifier), search())
    repo.finish_batch(batch)
    repo.set_status(task, "paused", "TEST ONLY queued")

    class NonConsecutiveConnector(InMemoryFixtureConnector):
        def __init__(self):
            super().__init__("local-basic")
            self.calls = []

        def detail(self, identifier):
            self.calls.append(identifier)
            if identifier in {"test-a", "test-b", "test-d", "test-e"}:
                raise DetailPageTimeoutError("detail_navigate_timeout")
            return Detail(raw_text=valid_detail(), acquired_at="TEST ONLY")

    result = CollectionRunner(repo, PreparationService(repo.path), lambda _: NonConsecutiveConnector()).run(task, continued=True)
    assert result["status"] == "completed"
    assert len(repo.results(task)) == 1


def test_navigate_timeout_terminal_marks_interrupted_for_resume(tmp_path):
    error = ConnectorTerminalError("CDP_TIMEOUT", "navigate")
    repo, task, connector, result, attempts, batches = queued(tmp_path, error)
    assert result["status"] == "interrupted"
    assert result["stop_reason"] == str(error)
    assert len(attempts) == 1 and attempts[0]["error"] == str(error)
    assert len(repo.due_encounters(task)) == 2 and batches == 1


def test_detail_recycle_cleanup_failure_and_safety_race_fail_closed():
    from backend.collection.connectors.native_cdp import CollectionStopped, NativeChromeConnector

    # 1. Detail navigate timeout + unconfirmed detail cleanup MUST fail closed as non-recoverable close error
    parent = NativeChromeConnector("http://127.0.0.1:9222", _test_origin="http://127.0.0.1:8765")
    parent._owned_target_id = "list-target-1"
    parent._list_search = "{}"

    class BadCleanupDetailWorker:
        preserve_list_tab = False
        actions = ["owned_closed:unconfirmed"]
        requests: list[str] = []
        blocked_requests: list[str] = []
        request_count = 0
        blocked_request_count = 0
        cleanup_error = "CDP_CLEANUP_UNCONFIRMED"
        first_signal = None

        def _detail_on_page(self, _job_id):
            raise ConnectorTerminalError("CDP_TIMEOUT", "navigate")

        def __exit__(self, *args):
            raise RuntimeError("CDP_CLEANUP_UNCONFIRMED")

    parent._detail_worker = BadCleanupDetailWorker()
    with pytest.raises(ConnectorTerminalError) as caught:
        parent.detail("job-1")
    assert caught.value.operation == "close"
    assert "CDP_CLEANUP_UNCONFIRMED" in getattr(caught.value, "__notes__", [])
    assert parent.cleanup_error == "CDP_CLEANUP_UNCONFIRMED"
    assert parent.can_preserve_list_tab is False

    # 2. Detail SAFETY:* signal racing with user pause MUST raise SafetySignal and block list preservation
    parent2 = NativeChromeConnector("http://127.0.0.1:9222", _test_origin="http://127.0.0.1:8765")
    parent2._owned_target_id = "list-target-2"
    parent2._list_search = "{}"

    class SafetyRaceDetailWorker:
        preserve_list_tab = False
        actions = []
        requests: list[str] = []
        blocked_requests: list[str] = []
        request_count = 0
        blocked_request_count = 0
        cleanup_error = None
        first_signal = {"code": "SAFETY:captcha"}

        def _detail_on_page(self, _job_id):
            raise CollectionStopped("COLLECTION_STOPPED")

        def __exit__(self, *args):
            return None

    parent2._detail_worker = SafetyRaceDetailWorker()
    with pytest.raises(SafetySignal, match="captcha"):
        parent2.detail("job-2")
    assert parent2.first_signal == {"code": "SAFETY:captcha"}
    assert parent2.can_preserve_list_tab is False


@pytest.mark.parametrize("trigger", ["quota", "consecutive_timeouts"])
def test_cleanup_failure_after_deferred_pause_or_interrupt_marks_task_failed(tmp_path, trigger):
    repo = repository(tmp_path)
    detail_limit = 0 if trigger == "quota" else 10
    task = repo.create_task("local-basic", search(), settings(max_batches_per_combo=1, daily_detail_limit=detail_limit))
    batch = repo.reserve_batch(task, "广州:Python:1:attempt-1", 60)
    for identifier in ("test-a", "test-b", "test-c"):
        repo.stage_card(batch, card(identifier), search())
    repo.finish_batch(batch)
    repo.set_status(task, "paused", "TEST ONLY queued")

    class CleanupFailsConnector(InMemoryFixtureConnector):
        def __init__(self):
            super().__init__("local-basic")

        def detail(self, identifier):
            raise DetailPageTimeoutError("detail_navigate_timeout")

        def __exit__(self, *args):
            raise RuntimeError("CDP_CLEANUP_UNCONFIRMED")

    result = CollectionRunner(repo, PreparationService(repo.path), lambda _: CleanupFailsConnector()).run(task, continued=True)
    assert result["status"] == "failed"


def test_unhandled_filter_error_racing_with_user_pause_never_preserves_list_tab(tmp_path):
    repo = repository(tmp_path)
    task = repo.create_task("local-basic", search(), settings(max_batches_per_combo=1))

    class FilterMismatchDuringPauseConnector(InMemoryFixtureConnector):
        can_preserve_list_tab = True
        preserve_list_tab = False

        def __init__(self):
            super().__init__("local-basic")

        def preserved_tab_snapshot(self):
            return {"cdp_url": "http://127.0.0.1:9222", "target_id": "tab-x", "list_search": "{}"}

        def list_batch(self, batch_number, combo_search):
            repo.set_status_if_running(task, "paused", "user_paused")
            raise ValueError("BOSS_FILTER_MISMATCH")

    conn = FilterMismatchDuringPauseConnector()
    runner_inst = CollectionRunner(repo, PreparationService(repo.path), lambda _: conn)
    result = runner_inst.run(task)
    assert result["status"] == "paused"
    assert conn.preserve_list_tab is False
    assert runner_inst._preserved_tabs == {}
