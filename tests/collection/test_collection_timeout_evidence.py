"""Synthetic-only runner regression: safe failures, continued work, and stop boundaries."""
import pytest

from backend.collection.connectors.fixture import InMemoryFixtureConnector, SafetySignal
from backend.collection.connectors.native_cdp import ConnectorTerminalError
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
    assert "const maxTimeout = method === 'Page.navigate' ? 20000 : 6000;" in runtime_src
    assert "Math.max(1, Math.min(maxTimeout, timeout))" in runtime_src
