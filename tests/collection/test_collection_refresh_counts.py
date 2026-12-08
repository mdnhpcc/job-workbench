from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from backend import db
from backend.app import app, security
from backend.collection.connectors.fixture import InMemoryFixtureConnector
from backend.collection.repository import CollectionRepository
from backend.collection.schemas import Card, CollectionSettings, CreateTaskRequest, Detail
from backend.collection.service import CollectionService
from backend.preparation.service import PreparationFailure, PreparationService
from tests.support.collection_fixtures import card, repository, search, settings, valid_detail


def make_service(repo, cards):
    class Connector(InMemoryFixtureConnector):
        def list_batch(self, number, _search):
            self.actions.append(f"list:{number}")
            self.list_state = "confirmed_end"
            return [Card.model_validate(item) for item in cards]

        def detail(self, job_id):
            self.actions.append(f"detail:{job_id}")
            return Detail(raw_text=valid_detail(), acquired_at="TEST ONLY")

    return CollectionService(repo, PreparationService(repo.path), Connector)


def run_task(service, **changes):
    task = service.create(CreateTaskRequest(settings=CollectionSettings(**changes)))
    return service.run(task["id"])


def outcome(task):
    counts = task["counts"]
    return tuple(counts[field] for field in (
        "scanned", "detail_success", "qualified_new", "qualified_updated", "detail_failed",
    ))


def test_prior_encounters_can_now_be_new_and_formal_jobs_only_scan_by_default(tmp_path):
    repo = repository(tmp_path)
    previously_formal = [card(f"formal-{i}") for i in range(10)]
    previously_seen = [card(f"seen-{i}") for i in range(5)]
    prior = [*previously_formal, *({**item, "city": "深圳"} for item in previously_seen)]
    assert outcome(run_task(make_service(repo, prior))) == (15, 10, 10, 0, 0)

    task = run_task(make_service(repo, previously_formal + previously_seen))

    assert task["status"] == "completed"
    assert outcome(task) == (15, 5, 5, 0, 0)
    assert repo.task(task["id"])["cursor"]["actions"] == ["list:1", *[f"detail:seen-{i}" for i in range(5)]]
    with db.connect(repo.path) as connection:
        assert connection.execute("SELECT count(*) FROM jobs").fetchone()[0] == 15
        assert [tuple(row) for row in connection.execute("""
            SELECT e.encounter_sequence, a.promotion_kind FROM collection_detail_attempts a
            JOIN collection_batch_encounters e ON e.id=a.encounter_id WHERE a.task_id=?
        """, (task["id"],))] == [(2, "new")] * 5


def test_enabled_cadence_uses_prior_disabled_encounters_and_continues_frozen_task(tmp_path):
    repo = repository(tmp_path)
    job = card()
    service = make_service(repo, [job, job])
    assert outcome(run_task(service)) == (1, 1, 1, 0, 0)
    with db.transaction(repo.path) as connection:
        connection.execute("UPDATE staged_jobs SET formal_job_id=NULL")
    for _ in range(3):  # Disabled at sequences 2, 3 and 4, including a cadence node.
        assert outcome(run_task(service, refresh_encounter_interval=3)) == (1, 0, 0, 0, 0)
    for _ in range(2):
        assert outcome(run_task(service, refresh_existing_jobs=True, refresh_encounter_interval=3)) == (1, 0, 0, 0, 0)

    pending = service.create(CreateTaskRequest(settings=CollectionSettings(
        refresh_existing_jobs=True, refresh_encounter_interval=3,
    )))
    assert service.pause(pending["id"])["status"] == "paused"
    continued = service.run(pending["id"], continued=True)

    assert continued["status"] == "completed" and continued["continued_count"] == 1
    assert continued["settings"] == pending["settings"]
    assert continued["settings_snapshot_sha256"] == pending["settings_snapshot_sha256"]
    assert outcome(continued) == (1, 1, 0, 1, 0)
    assert repo.task(continued["id"])["cursor"]["actions"] == ["list:1", f"detail:{job['stable_job_id']}"]
    with db.connect(repo.path) as connection:
        assert connection.execute("SELECT encounter_count FROM staged_jobs").fetchone()[0] == 7
        assert connection.execute("SELECT count(*) FROM job_detail_versions").fetchone()[0] == 1
        assert connection.execute(
            "SELECT promotion_kind FROM collection_detail_attempts WHERE task_id=?", (pending["id"],),
        ).fetchone()[0] == "updated"


def test_api_validates_interval_and_freezes_defaults_and_overrides(tmp_path, monkeypatch):
    repo = repository(tmp_path)
    monkeypatch.setattr(app.state, "collection_service", make_service(repo, []), raising=False)
    client = TestClient(app, headers={"x-session-token": security.session_token})
    url = "/api/collection/tasks"
    default_settings = client.get("/api/collection/config").json()["defaults"]
    assert default_settings["refresh_existing_jobs"] is False
    assert default_settings["refresh_encounter_interval"] == 5
    for interval in (0, 2, 21, 3.5):
        response = client.post(url, json={"settings": {"refresh_encounter_interval": interval}})
        assert response.status_code == 422
        assert response.json()["error"]["issues"][0]["path"] == ["settings", "refresh_encounter_interval"]
    for overrides in ({}, {"refresh_encounter_interval": 3}, {
        "refresh_existing_jobs": True, "refresh_encounter_interval": 20,
    }):
        response = client.post(url, json={"settings": overrides})
        assert response.status_code == 200
        task = response.json()
        assert task["settings"] == {**default_settings, **overrides}
        with db.connect(repo.path) as connection:
            snapshot = json.loads(connection.execute(
                "SELECT settings_snapshot_json FROM collection_tasks WHERE id=?", (task["id"],),
            ).fetchone()[0])
        assert snapshot == {**task["settings"], "fixture_id": "local-basic"}
        repo.set_status(task["id"], "completed")


def test_queue_failure_rolls_back_saved_detail_and_success_marker(tmp_path):
    repo = repository(tmp_path)
    with db.transaction(repo.path) as connection:
        connection.execute("""
            CREATE TRIGGER reject_successful_consumption BEFORE UPDATE OF queue_status ON collection_batch_encounters
            WHEN NEW.queue_status='consumed' AND EXISTS(
                SELECT 1 FROM collection_detail_attempts a
                WHERE a.encounter_id=NEW.id AND a.status='promoted' AND a.promotion_kind='new'
            )
            BEGIN SELECT RAISE(ABORT, 'TEST ONLY'); END
        """)

    task = run_task(make_service(repo, [card()]))

    assert task["status"] == "completed"
    assert outcome(task) == (1, 0, 0, 0, 1)
    with db.connect(repo.path) as connection:
        attempt = connection.execute(
            "SELECT status,detail_version_id,promotion_kind FROM collection_detail_attempts",
        ).fetchone()
        assert tuple(attempt) == ("failed", None, None)
        for table in ("jobs", "job_detail_versions", "shared_jd_preparations"):
            assert connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
        assert connection.execute("SELECT formal_job_id FROM staged_jobs").fetchone()[0] is None
        assert connection.execute("SELECT queue_status FROM collection_batch_encounters").fetchone()[0] == "consumed"


def test_interruption_after_commit_does_not_repeat_or_downgrade_success(tmp_path):
    repo = repository(tmp_path)
    job = card()
    service = make_service(repo, [job])
    task = service.create(CreateTaskRequest(settings=CollectionSettings(max_batches_per_combo=1)))
    task_id = task["id"]
    repo.claim_execution(task_id, continued=False)
    batch = repo.reserve_batch(task_id, "广州:Python:1:attempt-1", 60)
    encounter = repo.stage_card(batch, job, search())
    repo.finish_batch(batch)
    encounter_id, token = encounter["encounter_id"], encounter["token"]
    attempt = repo.reserve_detail(task_id, encounter_id, token, 150)
    competing = repo.reserve_detail(task_id, encounter_id, token, 150)
    for attempt_id in (attempt, competing):
        repo.store_attempt_raw(attempt_id, valid_detail(), "TEST ONLY")
    service.preparation.promote(attempt)

    assert repo.interrupt_orphaned_tasks() == 1
    with pytest.raises(PreparationFailure, match="ATTEMPT_QUEUE_OWNERSHIP_INVALID"):
        service.preparation.promote(competing)
    repo.store_attempt_raw(attempt, "late raw", "TEST ONLY")
    repo.fail_attempt(attempt, "late failure")
    repo.fail_attempt(competing, "competing attempt lost ownership")
    with pytest.raises(ValueError, match="QUEUE_TASK_MISMATCH"):
        repo.reserve_detail(task_id, encounter_id, token, 150)

    continued = service.run(task_id, continued=True)

    assert continued["status"] == "completed"
    assert outcome(continued) == (1, 1, 1, 0, 0)
    assert continued["cursor"]["actions"] == []
    with db.connect(repo.path) as connection:
        assert connection.execute("SELECT queue_status FROM collection_batch_encounters").fetchone()[0] == "consumed"
        assert [tuple(row) for row in connection.execute("""
            SELECT status, promotion_kind, temporary_raw_text IS NULL FROM collection_detail_attempts ORDER BY id
        """)] == [("promoted", "new", 1), ("reserved", None, 0)]
