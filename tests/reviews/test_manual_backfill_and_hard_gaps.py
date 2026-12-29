from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.collection.manual_ingest import ingest_manual_job
from backend.collection.repository import canonical_json, sha256_text
from backend.collection.schemas import ManualJobIngestRequest
from backend.db import connect, transaction
from backend.preparation.repository import load_valid_preparation
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import candidate_selection_for_facts
from backend.reviews.prompts import (
    OUTPUT_SCHEMA_VERSION,
    PROMPT_READABLE_VERSION,
    PROMPT_VERSION,
    SYSTEM_PROMPT,
)
from backend.reviews.repository import ReviewRepository
from backend.reviews.reviewer import FixtureReviewer, ReviewInvocationError, ReviewRequest
from backend.reviews.service import ReviewService
from tests.support.review_fixtures import facts, preferences, stage4_database, valid_response


def test_prompt_version_v21_includes_hard_gaps_and_extracted_meta_without_greeting_avoidance() -> None:
    assert PROMPT_VERSION == "job-fit-review-system-v2.1"
    assert PROMPT_READABLE_VERSION == "精筛 v2.1"
    assert OUTPUT_SCHEMA_VERSION == "job-fit-review-v2"
    assert "jd_hard_gaps" in SYSTEM_PROMPT
    assert "extracted_company" in SYSTEM_PROMPT
    assert "extracted_title" in SYSTEM_PROMPT
    assert "extracted_salary" in SYSTEM_PROMPT
    assert "extracted_city" in SYSTEM_PROMPT
    assert "招呼语避坑" not in SYSTEM_PROMPT
    assert "避坑建议" not in SYSTEM_PROMPT


class _ExtractingReviewer:
    def __init__(self, *, hard_gaps: list[str], company: str | None, title: str | None, city: str | None, salary: str | None):
        self.hard_gaps = hard_gaps
        self.company = company
        self.title = title
        self.city = city
        self.salary = salary

    def review(self, request: ReviewRequest) -> str:
        payload = json.loads(valid_response(request.review_input, scores=(39, 21, 13, 12)))
        payload["jd_hard_gaps"] = self.hard_gaps
        payload["extracted_company"] = self.company
        payload["extracted_title"] = self.title
        payload["extracted_city"] = self.city
        payload["extracted_salary"] = self.salary
        return canonical_json(payload)


def test_manual_job_metadata_backfill_preserves_non_placeholder_fields_and_prep_sha256_chain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = stage4_database(tmp_path, job_count=1)  # job 1: connector job

    # Manual job A: all placeholders / empty city & salary -> should backfill all 4 fields
    res_a = ingest_manual_job(
        db_path,
        ManualJobIngestRequest(
            jd_text="岗位职责：负责 Python 后端服务与 SQLite 数据管道开发，熟悉 Go 语言与 K8s 优先，周末双休。"
        ),
    )
    job_a = res_a["job"]["job_id"]

    # Manual job B: user explicitly filled non-placeholder title/company/city/salary -> NEVER overwrite!
    res_b = ingest_manual_job(
        db_path,
        ManualJobIngestRequest(
            jd_text="岗位职责：负责分布式后端架构研发、接口性能优化与自动化测试保障，双休五险一金。",
            title="用户手填岗位标题",
            company="用户手填公司名",
            city="上海",
            salary="30-45K",
        ),
    )
    job_b = res_b["job"]["job_id"]

    with connect(db_path) as cx:
        before_a = dict(cx.execute("SELECT current_detail_version_id, current_preparation_id FROM jobs WHERE id=?", (job_a,)).fetchone())
        detail_before_a = dict(cx.execute("SELECT * FROM job_detail_versions WHERE id=?", (before_a["current_detail_version_id"],)).fetchone())
        prep_before_a = dict(cx.execute("SELECT * FROM shared_jd_preparations WHERE id=?", (before_a["current_preparation_id"],)).fetchone())
        connector_before = dict(cx.execute("SELECT title, company, city, salary FROM jobs WHERE id=1").fetchone())

    reviewer = _ExtractingReviewer(
        hard_gaps=["Go 语言生产经验", "K8s 集群运维"],
        company="模型识别星海科技",
        title="模型识别高级后端",
        city="深圳·南山区",
        salary="25-35K",
    )
    repo = ReviewRepository(db_path)
    svc = ReviewService(repo, reviewer)
    batch = svc.create_batch(mode="production", job_ids=[1, job_a, job_b], quantity=None, search="")
    svc.run(batch["id"])
    done = svc.wait(batch["id"], 10)
    assert done["counts"]["success"] == 3

    with connect(db_path) as cx:
        row_a = dict(cx.execute("SELECT * FROM jobs WHERE id=?", (job_a,)).fetchone())
        row_b = dict(cx.execute("SELECT * FROM jobs WHERE id=?", (job_b,)).fetchone())
        row_conn = dict(cx.execute("SELECT * FROM jobs WHERE id=1").fetchone())
        detail_after_a = dict(cx.execute("SELECT * FROM job_detail_versions WHERE id=?", (before_a["current_detail_version_id"],)).fetchone())
        prep_after_a = dict(cx.execute("SELECT * FROM shared_jd_preparations WHERE id=?", (before_a["current_preparation_id"],)).fetchone())

    # 1. Manual placeholder job A backfilled cleanly (city normalized to 深圳)
    assert row_a["title"] == "模型识别高级后端"
    assert row_a["company"] == "模型识别星海科技"
    assert row_a["city"] == "深圳"
    assert row_a["salary"] == "25-35K"
    assert row_a["ingest_mode"] == "manual"

    # 2. job_detail_versions and shared_jd_preparations are completely untouched & SHA-256 chain stays valid!
    assert detail_after_a == detail_before_a
    assert prep_after_a == prep_before_a
    metadata_raw = canonical_json(json.loads(detail_after_a["source_summary_json"]))
    loaded_prep = load_valid_preparation(
        db_path,
        int(row_a["current_preparation_id"]),
        expected_source_sha256=str(detail_after_a["source_sha256"]),
        expected_metadata_sha256=sha256_text(metadata_raw),
    )
    assert loaded_prep["title"] == "待识别岗位"

    # 3. Manual job B's user-provided non-placeholder metadata is NEVER overwritten
    assert row_b["title"] == "用户手填岗位标题"
    assert row_b["company"] == "用户手填公司名"
    assert row_b["city"] == "上海"
    assert row_b["salary"] == "30-45K"

    # 4. Connector job 1 is NEVER modified by screening backfill
    assert (row_conn["title"], row_conn["company"], row_conn["city"], row_conn["salary"]) == (
        connector_before["title"],
        connector_before["company"],
        connector_before["city"],
        connector_before["salary"],
    )

    # 5. Board and item_detail expose jd_hard_gaps and backfilled city/salary
    board = repo.board(search="", sort="score", page=1, page_size=20)
    by_id = {item["job_id"]: item for item in board["items"]}
    assert by_id[job_a]["city"] == "深圳"
    assert by_id[job_a]["salary"] == "25-35K"
    assert by_id[job_a]["review"]["jd_hard_gaps"] == ["Go 语言生产经验", "K8s 集群运维"]

    monkeypatch.setattr(app.state, "review_service", svc, raising=False)
    client = TestClient(app, base_url="http://127.0.0.1:8000")
    item_id_a = by_id[job_a]["review_item_id"]
    detail_resp = client.get(f"/api/reviews/items/{item_id_a}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["review"]["jd_hard_gaps"] == ["Go 语言生产经验", "K8s 集群运维"]


def test_fixture_reviewer_safety_guard_rejects_real_and_non_fixture_manual_jobs(tmp_path: Path) -> None:
    db_path = stage4_database(tmp_path, job_count=1)
    # Manual job WITHOUT "虚构" in JD or company -> rejected in fake mode!
    real_manual = ingest_manual_job(
        db_path,
        ManualJobIngestRequest(
            jd_text="岗位职责：负责某真实公司后端服务开发、线上稳定性治理与接口文档编写，周末双休。"
        ),
    )
    real_manual_id = real_manual["job"]["job_id"]

    repo = ReviewRepository(db_path)
    with pytest.raises(ValueError, match="FAKE_REVIEW_FIXTURE_REQUIRED"):
        repo.create_batch(mode="fake", job_ids=[real_manual_id], quantity=None, search="")

    # Direct FixtureReviewer check also rejects real manual job
    reviewer = FixtureReviewer()
    with pytest.raises(ReviewInvocationError, match="FAKE_REVIEW_FIXTURE_REQUIRED"):
        reviewer.review(
            ReviewRequest(
                system_prompt="",
                user_prompt="",
                review_input={
                    "job_ref": real_manual["job"]["stable_job_id"],
                    "job": {"title": "待识别岗位", "company": "待识别公司", "jd_text": "真实岗位职责说明"},
                    "preferences": {},
                },
            )
        )

    # Non-fixture BOSS job also rejected
    with transaction(db_path) as cx:
        cx.execute("UPDATE jobs SET stable_job_id='real-boss-123', company='真实科技公司' WHERE id=1")
    with pytest.raises(ValueError, match="FAKE_REVIEW_FIXTURE_REQUIRED"):
        repo.create_batch(mode="fake", job_ids=[1], quantity=None, search="")
