from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.collection.repository import sha256_text
from backend.db import connect
from backend.preparation.repository import PreparationDrift, load_valid_preparation
from backend.preparation.service import PreparationFailure, PreparationService
from tests.support.collection_fixtures import card, repository, search, settings, valid_detail


def queued_attempt(repo, task_id: str, batch_key: str, value: dict) -> tuple[int, int]:
    batch = repo.reserve_batch(task_id, batch_key, 60)
    encounter = repo.stage_card(batch, value, search())
    repo.finish_batch(batch)
    if encounter["queue_status"] != "queued":
        return int(encounter["encounter_id"]), 0
    attempt = repo.reserve_detail(task_id, int(encounter["encounter_id"]), str(encounter["token"]), 150)
    return int(encounter["encounter_id"]), attempt


def advance_to_node(repo, task_id: str, start: int, stop: int, value: dict) -> tuple[int, int]:
    result = (0, 0)
    if repo.task(task_id)["status"] in ("pending", "running"):
        repo.set_status(task_id, "paused", "test_probe")
    for index in range(start, stop + 1):
        probe_task = repo.create_task("local-basic", search(), settings())
        result = queued_attempt(repo, probe_task, f"batch-{index}", value)
        repo.set_status(probe_task, "paused" if index == stop else "completed", "test_probe")
    return result


def pointers(repo, job_id: str) -> tuple[int, int]:
    with connect(repo.path) as connection:
        row = connection.execute("SELECT current_detail_version_id,current_preparation_id FROM jobs WHERE stable_job_id=?", (job_id,)).fetchone()
        return int(row[0]), int(row[1])


def test_successful_atomic_promotion_clears_attempt_raw_and_redacts_shared_payload(tmp_path):
    repo = repository(tmp_path)
    task_id = repo.create_task("local-basic", search(), settings())
    encounter, attempt = queued_attempt(repo, task_id, "batch-1", card())
    raw = valid_detail()
    repo.store_attempt_raw(attempt, raw, datetime.now(timezone.utc).isoformat())
    preparation_id = PreparationService(repo.path).promote(attempt)
    repo.consume_encounter(encounter)
    with connect(repo.path) as connection:
        attempt_row = connection.execute("SELECT * FROM collection_detail_attempts WHERE id=?", (attempt,)).fetchone()
        prep = connection.execute("SELECT * FROM shared_jd_preparations WHERE id=?", (preparation_id,)).fetchone()
        detail_count = connection.execute("SELECT count(*) FROM job_detail_versions").fetchone()[0]
    assert attempt_row["status"] == "promoted" and attempt_row["temporary_raw_text"] is None
    assert detail_count == 1
    payload = str(prep["payload_json"])
    for secret in ("13800138000", "hr@example.test", "虚构星河科技有限公司", "虚构路88号"):
        assert secret not in payload
    decoded = __import__("json").loads(payload)
    assert decoded["duties"] and decoded["requirements"] and decoded["benefits"]
    sections = [item["section"] for item in decoded["evidence"]]
    assert sections[:4] == ["duties", "duties", "requirements", "requirements"]
    benefit_end = 4 + len(decoded["benefits"])
    assert sections[4:benefit_end] and set(sections[4:benefit_end]) == {"benefits"}
    assert sections[benefit_end:] and set(sections[benefit_end:]) == {"unclassified"}
    assert decoded["unclassified"][0] == "Python 后端工程师"
    assert [item["id"] for item in decoded["evidence"]] == [f"e{index}" for index in range(1, len(sections) + 1)]


def test_bad_new_detail_and_injected_promotion_failure_preserve_old_good_pointers(tmp_path):
    repo = repository(tmp_path)
    task_id = repo.create_task("local-basic", search(), settings())
    encounter, attempt = queued_attempt(repo, task_id, "batch-1", card())
    repo.store_attempt_raw(attempt, valid_detail(), "2026-09-19T10:00:00+08:00")
    PreparationService(repo.path).promote(attempt)
    repo.consume_encounter(encounter)
    original = pointers(repo, "fixture-a")

    blank = card(city="", salary="", experience="", education="")
    bad_encounter, bad_attempt = advance_to_node(repo, task_id, 2, 6, blank)
    repo.store_attempt_raw(bad_attempt, "短内容", "2026-09-19T10:01:00+08:00")
    with pytest.raises(PreparationFailure, match="CLEANED_JD_INSUFFICIENT"):
        PreparationService(repo.path).promote(bad_attempt)
    repo.fail_attempt(bad_attempt, "CLEANED_JD_INSUFFICIENT")
    assert pointers(repo, "fixture-a") == original
    with connect(repo.path) as connection:
        assert connection.execute("SELECT temporary_raw_text FROM collection_detail_attempts WHERE id=?", (bad_attempt,)).fetchone()[0] == "短内容"

    fail_encounter, fail_attempt = advance_to_node(repo, task_id, 7, 11, card())
    repo.store_attempt_raw(fail_attempt, valid_detail(), "2026-09-19T10:02:00+08:00")
    with pytest.raises(RuntimeError, match="INJECTED_PROMOTION_FAILURE"):
        PreparationService(repo.path).promote(fail_attempt, inject_failure_at="after_detail")
    repo.fail_attempt(fail_attempt, "INJECTED_PROMOTION_FAILURE")
    assert pointers(repo, "fixture-a") == original
    with connect(repo.path) as connection:
        assert connection.execute("SELECT count(*) FROM job_detail_versions").fetchone()[0] == 1


def test_redaction_retention_failure_is_fail_closed(tmp_path):
    repo = repository(tmp_path)
    task_id = repo.create_task("local-basic", search(), settings())
    encounter, attempt = queued_attempt(repo, task_id, "batch-1", card())
    raw = "岗位职责\n" + "13800138000 " * 200 + "\n岗位要求\nhr@example.test"
    repo.store_attempt_raw(attempt, raw, "2026-09-19T10:00:00+08:00")
    with pytest.raises(Exception, match="REDACTION_RETENTION_FAILED"):
        PreparationService(repo.path).promote(attempt)
    with connect(repo.path) as connection:
        assert connection.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0


def test_cached_preparation_rejects_source_metadata_rule_schema_and_payload_hash_drift(tmp_path):
    repo = repository(tmp_path)
    task_id = repo.create_task("local-basic", search(), settings())
    _, attempt = queued_attempt(repo, task_id, "batch-1", card())
    raw = valid_detail()
    repo.store_attempt_raw(attempt, raw, "2026-09-19T10:00:00+08:00")
    preparation_id = PreparationService(repo.path).promote(attempt)
    with connect(repo.path) as connection:
        row = connection.execute("SELECT * FROM shared_jd_preparations WHERE id=?", (preparation_id,)).fetchone()
        source_hash, metadata_hash = str(row["source_sha256"]), str(row["metadata_sha256"])
    assert load_valid_preparation(repo.path, preparation_id, expected_source_sha256=source_hash, expected_metadata_sha256=metadata_hash)["title"] == "Python 后端工程师"
    for expected_source, expected_metadata in (("0" * 64, metadata_hash), (source_hash, "0" * 64)):
        with pytest.raises(PreparationDrift):
            load_valid_preparation(repo.path, preparation_id, expected_source_sha256=expected_source, expected_metadata_sha256=expected_metadata)
    with connect(repo.path) as connection:
        connection.execute("UPDATE shared_jd_preparations SET parser_version='tampered' WHERE id=?", (preparation_id,))
    with pytest.raises(PreparationDrift):
        load_valid_preparation(repo.path, preparation_id, expected_source_sha256=source_hash, expected_metadata_sha256=metadata_hash)


def test_promotion_uses_owned_encounter_snapshot_after_other_task_overwrites_staged_job(tmp_path):
    repo = repository(tmp_path)
    task_a = repo.create_task("local-basic", search(), settings())
    encounter_a, attempt_a = queued_attempt(repo, task_a, "a-1", card(title="A 标题", company="A 公司"))
    repo.store_attempt_raw(attempt_a, valid_detail(company="A 公司"), "2026-09-19T10:00:00+08:00")
    repo.set_status(task_a, "paused", "user_paused")

    encounter_b = None
    task_b = ""
    for index in range(1, 6):
        sub_task = repo.create_task("local-basic", search(), settings())
        batch = repo.reserve_batch(sub_task, f"b-{index}", 60)
        encounter_b = repo.stage_card(batch, card(title="B 标题", company="B 公司"), search())
        repo.finish_batch(batch)
        if index < 5:
            repo.set_status(sub_task, "completed", "test_probe")
        else:
            task_b = sub_task
    assert encounter_b is not None and encounter_b["queue_status"] == "queued"

    preparation_id = PreparationService(repo.path).promote(attempt_a)
    repo.consume_encounter(encounter_a)
    with connect(repo.path) as connection:
        job = connection.execute("SELECT * FROM jobs WHERE stable_job_id='fixture-a'").fetchone()
        preparation = connection.execute("SELECT payload_json FROM shared_jd_preparations WHERE id=?", (preparation_id,)).fetchone()
        b_queue = connection.execute("SELECT queue_status FROM collection_batch_encounters WHERE id=?", (encounter_b["encounter_id"],)).fetchone()[0]
        b_attempts = connection.execute("SELECT count(*) FROM collection_detail_attempts WHERE task_id=?", (task_b,)).fetchone()[0]
    assert job["title"] == "A 标题" and job["company"] == "A 公司"
    assert "A 公司" not in preparation["payload_json"] and "B 公司" not in preparation["payload_json"]
    assert b_queue == "queued" and b_attempts == 0


def test_invalid_current_cache_is_hidden_and_authoritative_rebuild_switches_atomically(tmp_path):
    repo = repository(tmp_path)
    task_id = repo.create_task("local-basic", search(), settings())
    encounter, attempt = queued_attempt(repo, task_id, "batch-1", card())
    repo.store_attempt_raw(attempt, valid_detail(), "2026-09-19T10:00:00+08:00")
    first_preparation = PreparationService(repo.path).promote(attempt)
    repo.consume_encounter(encounter)
    with connect(repo.path) as connection:
        job_id = int(connection.execute("SELECT id FROM jobs WHERE stable_job_id='fixture-a'").fetchone()[0])
        connection.execute("UPDATE shared_jd_preparations SET parser_version='legacy' WHERE id=?", (first_preparation,))
    with pytest.raises(PreparationDrift, match="PREPARATION_VERSION_DRIFT"):
        repo.results(task_id)

    service = PreparationService(repo.path)
    rebuilt = service.rebuild_current(job_id)
    assert rebuilt != first_preparation
    assert repo.results(task_id)[0]["payload"]["title"] == "Python 后端工程师"

    with connect(repo.path) as connection:
        connection.execute("UPDATE shared_jd_preparations SET cleaning_version='legacy' WHERE id=?", (rebuilt,))
        before_pointer = int(connection.execute("SELECT current_preparation_id FROM jobs WHERE id=?", (job_id,)).fetchone()[0])
        before_count = int(connection.execute("SELECT count(*) FROM shared_jd_preparations").fetchone()[0])
    with pytest.raises(RuntimeError, match="INJECTED_REBUILD_FAILURE"):
        service.rebuild_current(job_id, inject_failure_at="after_preparation")
    with connect(repo.path) as connection:
        assert int(connection.execute("SELECT current_preparation_id FROM jobs WHERE id=?", (job_id,)).fetchone()[0]) == before_pointer
        assert int(connection.execute("SELECT count(*) FROM shared_jd_preparations").fetchone()[0]) == before_count
