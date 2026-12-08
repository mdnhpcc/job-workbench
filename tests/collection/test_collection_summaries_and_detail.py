from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.collection.routes import router as collection_router
from backend.collection.service import CollectionService
from backend.db import connect, transaction
from backend.local_security import ApiProblem, problem_response
from backend.preparation.service import PreparationService
from tests.support.collection_fixtures import card, repository, search, settings, valid_detail
from tests.collection.test_preparation import queued_attempt


def _test_client(repo) -> TestClient:
    api = FastAPI()
    api.add_exception_handler(ApiProblem, lambda _, exc: problem_response(exc.code, exc.message, exc.status))
    api.include_router(collection_router)
    api.state.collection_service = CollectionService(repo, PreparationService(repo.path))
    return TestClient(api)


def test_result_summaries_and_on_demand_job_detail(tmp_path):
    repo = repository(tmp_path)
    preparation = PreparationService(repo.path)
    task_id = repo.create_task("local-basic", search(), settings())
    job_card = card()
    encounter, attempt = queued_attempt(repo, task_id, "batch-1", job_card)
    raw = valid_detail(job_card["company"])
    repo.store_attempt_raw(attempt, raw, "2026-11-27T10:00:00+08:00")
    preparation.promote(attempt)
    repo.consume_encounter(encounter)
    with connect(repo.path) as cx:
        job_id = int(cx.execute("SELECT id FROM jobs WHERE stable_job_id=?", (job_card["stable_job_id"],)).fetchone()[0])

    with _test_client(repo) as client:
        summary_resp = client.get(f"/api/collection/tasks/{task_id}/result-summaries")
        assert summary_resp.status_code == 200
        summaries = summary_resp.json()
        assert len(summaries) == 1
        item = summaries[0]
        assert item == {
            "id": job_id,
            "stable_job_id": job_card["stable_job_id"],
            "title": job_card["title"],
            "company": job_card["company"],
            "city": "广州",
            "salary": "8-15K",
            "availability": "active",
        }
        assert "description" not in item
        assert "payload" not in item

        detail_resp = client.get(f"/api/collection/jobs/{job_id}/detail")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["id"] == job_id
        assert detail["city"] == "广州"
        assert detail["salary"] == "8-15K"
        assert "1. 负责本地求职工作台接口开发和数据一致性验证。" in detail["description"]
        for secret in ("13800138000", "hr@example.test", "虚构路88号", job_card["company"]):
            assert secret not in detail["description"]

        # Compatibility: full /results endpoint stays unchanged
        legacy_resp = client.get(f"/api/collection/tasks/{task_id}/results")
        assert legacy_resp.status_code == 200
        assert legacy_resp.json()[0]["description"] == detail["description"]
        assert "payload" in legacy_resp.json()[0]

        missing_resp = client.get("/api/collection/jobs/99999/detail")
        assert missing_resp.status_code == 404
        assert missing_resp.json()["error"]["code"] == "JOB_DETAIL_NOT_FOUND"

        with transaction(repo.path) as cx:
            cx.execute("UPDATE job_detail_versions SET qualified_text=?", (raw + "损坏",))
        drifted_resp = client.get(f"/api/collection/jobs/{job_id}/detail")
        assert drifted_resp.status_code == 409
        assert drifted_resp.json()["error"]["code"] == "PREPARATION_INVALID"
        assert "description" not in drifted_resp.text
