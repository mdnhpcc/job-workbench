"""Fast regression tests for post-detail plaintext salary and daily/hourly second-pass filtering."""
from __future__ import annotations

from backend.collection.connectors.fixture import InMemoryFixtureConnector
from backend.collection.connectors.native_cdp import DetailPageTimeoutError
from backend.collection.runner import CollectionRunner
from backend.collection.schemas import Card, Detail
from backend.db import connect
from backend.preparation.service import PreparationService
from tests.support.collection_fixtures import card, repository, search, settings, valid_detail


JD = valid_detail().replace("薪资：8-15K\n", "")


def test_detail_plaintext_salary_filters_low_and_high_and_keeps_valid_negotiable_empty_pua(tmp_path):
    salaries = {
        "job-low": "6-11K",
        "job-high": "18-25K",
        "job-ok-min": "7-12K",
        "job-ok-max": "15-22K",
        "job-negotiable": "面议",
        "job-empty": "",
        "job-pua": "\ue036-\ue031\ue031K",
    }

    class DetailSalaryConnector(InMemoryFixtureConnector):
        def list_batch(self, *_):
            # Real BOSS list cards yield empty string after PUA salary cleanup
            return [Card.model_validate(card(job_id, salary="")) for job_id in salaries]

        def detail(self, job_id):
            return Detail(raw_text=JD, acquired_at="TEST ONLY", salary=salaries[job_id])

    repo = repository(tmp_path)
    task_id = repo.create_task(
        "local-basic",
        search(),
        settings(max_batches_per_combo=1),
        local_salary_filter={"min_k": 7, "max_k": 15},
    )
    result = CollectionRunner(repo, PreparationService(repo.path), lambda _: DetailSalaryConnector("local-basic")).run(task_id)

    assert result["status"] == "completed"
    assert result["counts"]["salary_filtered"] == 2
    assert result["counts"]["filtered"] == 2
    assert result["counts"]["detail_failed"] == 0
    assert result["counts"]["detail_success"] == 5
    assert result["counts"]["qualified_new"] == 5
    assert result["progress"]["detail_used"] == 7

    kept_ids = {item["stable_job_id"] for item in repo.results(task_id)}
    assert kept_ids == {"job-ok-min", "job-ok-max", "job-negotiable", "job-empty", "job-pua"}
    with connect(repo.path) as cx:
        db_job_ids = {row["stable_job_id"] for row in cx.execute("SELECT stable_job_id FROM jobs").fetchall()}
    assert db_job_ids == kept_ids


def test_detail_daily_or_hourly_filter_respects_toggle(tmp_path):
    salaries = {
        "job-hourly": "30元/小时",
        "job-daily": "200元/天",
        "job-monthly": "10-15K",
    }

    class RateConnector(InMemoryFixtureConnector):
        def list_batch(self, *_):
            return [Card.model_validate(card(job_id, salary="")) for job_id in salaries]

        def detail(self, job_id):
            return Detail(raw_text=JD, acquired_at="TEST ONLY", salary=salaries[job_id])

    # Enabled: rejects hourly and daily without counting detail_failed or salary_filtered
    repo_on = repository(tmp_path / "on")
    task_on = repo_on.create_task(
        "local-basic",
        search(),
        settings(max_batches_per_combo=1, skip_daily_or_hourly=True),
        local_salary_filter={"min_k": 7, "max_k": 15},
    )
    res_on = CollectionRunner(repo_on, PreparationService(repo_on.path), lambda _: RateConnector("local-basic")).run(task_on)
    assert res_on["status"] == "completed"
    assert res_on["counts"]["filtered"] == 2
    assert res_on["counts"]["salary_filtered"] == 0
    assert res_on["counts"]["detail_failed"] == 0
    assert res_on["counts"]["detail_success"] == 1
    assert [item["stable_job_id"] for item in repo_on.results(task_on)] == ["job-monthly"]

    # Disabled: keeps hourly and daily jobs
    repo_off = repository(tmp_path / "off")
    task_off = repo_off.create_task(
        "local-basic",
        search(),
        settings(max_batches_per_combo=1, skip_daily_or_hourly=False),
        local_salary_filter={"min_k": 7, "max_k": 15},
    )
    res_off = CollectionRunner(repo_off, PreparationService(repo_off.path), lambda _: RateConnector("local-basic")).run(task_off)
    assert res_off["status"] == "completed"
    assert res_off["counts"]["filtered"] == 0
    assert res_off["counts"]["detail_success"] == 3


def test_detail_salary_rejection_resets_timeout_counter_and_never_requeues_on_continue(tmp_path):
    # 1. Salary rejection between 2+2 detail timeouts resets consecutive timeout counter
    repo = repository(tmp_path / "reset")
    task_id = repo.create_task(
        "local-basic",
        search(),
        settings(max_batches_per_combo=1),
        local_salary_filter={"min_k": 7, "max_k": 15},
    )
    batch_id = repo.reserve_batch(task_id, "广州:Python:1:attempt-1", 60)
    for job_id in ("t1", "t2", "low-mid", "t3", "t4"):
        repo.stage_card(batch_id, card(job_id, salary=""), search())
    repo.finish_batch(batch_id)
    repo.set_status(task_id, "paused", "TEST ONLY queued")

    class TimeoutAndRejectConnector(InMemoryFixtureConnector):
        def detail(self, job_id):
            if job_id == "low-mid":
                return Detail(raw_text=JD, acquired_at="TEST ONLY", salary="6-11K")
            raise DetailPageTimeoutError("detail_navigate_timeout")

    res = CollectionRunner(repo, PreparationService(repo.path), lambda _: TimeoutAndRejectConnector("local-basic")).run(
        task_id, continued=True
    )
    assert res["status"] == "completed"
    assert res["counts"]["salary_filtered"] == 1
    assert res["counts"]["detail_failed"] == 4

    # 2. Pause after a detail salary-rejected job -> continue does NOT re-fetch the skipped job
    repo2 = repository(tmp_path / "resume")
    task2 = repo2.create_task(
        "local-basic",
        search(),
        settings(max_batches_per_combo=1, daily_detail_limit=1),
        local_salary_filter={"min_k": 7, "max_k": 15},
    )
    batch2 = repo2.reserve_batch(task2, "广州:Python:1:attempt-1", 60)
    for job_id in ("skip-first", "keep-second"):
        repo2.stage_card(batch2, card(job_id, salary=""), search())
    repo2.finish_batch(batch2)
    repo2.set_status(task2, "paused", "TEST ONLY queued")

    visited: list[str] = []

    class ResumeSalaryConnector(InMemoryFixtureConnector):
        def detail(self, job_id):
            visited.append(job_id)
            return Detail(raw_text=JD, acquired_at="TEST ONLY", salary="6-11K" if job_id == "skip-first" else "10-15K")

    runner = CollectionRunner(repo2, PreparationService(repo2.path), lambda _: ResumeSalaryConnector("local-basic"))
    first = runner.run(task2, continued=True)
    assert first["status"] == "paused" and first["stop_reason"] == "DETAIL_QUOTA_REACHED"
    assert visited == ["skip-first"]

    with connect(repo2.path) as cx:
        import json
        raw_cfg = json.loads(cx.execute("SELECT settings_snapshot_json FROM collection_tasks WHERE id=?", (task2,)).fetchone()[0])
        raw_cfg["daily_detail_limit"] = 5
        cx.execute("UPDATE collection_tasks SET settings_snapshot_json=? WHERE id=?", (json.dumps(raw_cfg), task2))
        cx.commit()

    second = runner.run(task2, continued=True)
    assert second["status"] == "completed"
    assert visited == ["skip-first", "keep-second"]
    assert second["counts"]["salary_filtered"] == 1
    assert second["counts"]["detail_failed"] == 0
    assert [item["stable_job_id"] for item in repo2.results(task2)] == ["keep-second"]
