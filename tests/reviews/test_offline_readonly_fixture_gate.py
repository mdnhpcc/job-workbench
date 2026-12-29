from __future__ import annotations

from pathlib import Path

import pytest

from backend.collection.repository import now_text
from backend.db import initialize_database, transaction
from backend.materials.generator import FixtureMaterialAdapter, MaterialInvocation
from backend.preparation.service import PreparationService
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import candidate_selection_for_facts
from backend.reviews.repository import ReviewRepository
from backend.reviews.reviewer import FixtureReviewer, ReviewInvocationError, ReviewRequest
from tests.support.review_fixtures import facts, preferences


def _seed_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "db" / "offline_gate.sqlite3"
    initialize_database(db_path)
    profiles = ProfileRepository(db_path)
    fact_payload = facts()
    profiles.publish_fact(fact_payload, candidate_selection_for_facts(fact_payload), {"kind": "manual"}, None)
    profiles.save_preference(preferences(), None)
    return db_path


def _insert_connector_job(
    db_path: Path,
    *,
    platform: str,
    stable_job_id: str,
    company: str,
    jd_text: str,
) -> int:
    title = "Python 后端工程师"
    url = {
        "liepin": f"https://www.liepin.com/job/{stable_job_id}.shtml",
        "51job": f"https://jobs.51job.com/shenzhen/{stable_job_id}.html",
        "zhilian": f"https://jobs.zhaopin.com/{stable_job_id}.htm",
    }[platform]
    card = {
        "stable_job_id": stable_job_id,
        "url": url,
        "title": title,
        "company": company,
        "city": "深圳",
        "salary": "15-22K",
        "experience": "3-5年",
        "education": "本科",
        "employment_type": "full_time",
    }
    payload_json, source_hash, metadata_json, metadata_hash = PreparationService._build(jd_text, card)
    with transaction(db_path) as connection:
        job_id = int(
            connection.execute(
                """INSERT INTO jobs(
                    platform,stable_job_id,normalized_url,title,company,
                    ingest_mode,availability,created_at,updated_at
                ) VALUES(?,?,?,?,?,'connector','active',?,?)""",
                (platform, stable_job_id, url, title, company, now_text(), now_text()),
            ).lastrowid
        )
        detail_id = int(
            connection.execute(
                """INSERT INTO job_detail_versions(
                    job_id,source_sha256,source_summary_json,qualified_text,acquired_at,created_at
                ) VALUES(?,?,?,?,?,?)""",
                (job_id, source_hash, metadata_json, jd_text, now_text(), now_text()),
            ).lastrowid
        )
        preparation_id = PreparationService._preparation_id(
            connection,
            detail_id=detail_id,
            source_hash=source_hash,
            metadata_hash=metadata_hash,
            payload_json=payload_json,
        )
        connection.execute(
            "UPDATE jobs SET current_detail_version_id=?,current_preparation_id=? WHERE id=?",
            (detail_id, preparation_id, job_id),
        )
    return job_id


def _review_request(job_ref: str, company: str, jd_text: str) -> ReviewRequest:
    return ReviewRequest(
        system_prompt="sys",
        user_prompt="user",
        ingest_mode="connector",
        review_input={
            "job_ref": job_ref,
            "job": {
                "title": "Python 后端工程师",
                "company": company,
                "jd_text": jd_text,
            },
            "preferences": {
                "bottom_lines": [],
                "priorities": [],
            },
        },
    )


def _material_request(job_ref: str, company: str, jd_text: str) -> MaterialInvocation:
    return MaterialInvocation(
        system_prompt="sys",
        user_prompt="user",
        stage="greeting",
        ingest_mode="connector",
        material_input={
            "job": {
                "job_ref": job_ref,
                "title": "Python 后端工程师",
                "company": company,
                "jd_text": jd_text,
            },
            "candidate_facts": [
                {"id": "skill-1", "kind": "skills", "text": "熟练掌握 Python 与 SQLite 开发"},
            ],
            "preferences": {"greeting_preference": "您好"},
        },
    )


@pytest.mark.parametrize(
    ("platform", "stable_job_id", "company"),
    [
        ("liepin", "19600001", "虚构猎聘科技"),
        ("51job", "15400001", "虚构前程科技"),
        ("zhilian", "CC100000001J40001", "虚构智联科技"),
    ],
)
def test_allowlisted_offline_readonly_fixtures_pass_all_three_gates(
    tmp_path: Path,
    platform: str,
    stable_job_id: str,
    company: str,
) -> None:
    db_path = _seed_db(tmp_path)
    jd_text = "岗位职责：负责 Python 后端接口研发与自动化测试，双休五险一金。"
    job_id = _insert_connector_job(
        db_path,
        platform=platform,
        stable_job_id=stable_job_id,
        company=company,
        jd_text=jd_text,
    )

    repo = ReviewRepository(db_path)
    batch = repo.create_batch(mode="fake", job_ids=[job_id], quantity=None, search="")
    assert batch["status"] == "pending"
    assert len(batch["items"]) == 1

    review_raw = FixtureReviewer().review(_review_request(stable_job_id, company, jd_text))
    assert '"decision_type"' in review_raw

    greeting_raw = FixtureMaterialAdapter().generate(_material_request(stable_job_id, company, jd_text))
    assert '"text"' in greeting_raw


@pytest.mark.parametrize(
    ("platform", "stable_job_id", "company"),
    [
        ("liepin", "19600001", "真实猎聘示例科技"),
        ("51job", "15400001", "真实前程示例科技"),
        ("zhilian", "CC100000001J40001", "真实智联示例科技"),
    ],
)
def test_allowlisted_ids_without_synthetic_company_rejected_even_when_jd_contains_marker(
    tmp_path: Path,
    platform: str,
    stable_job_id: str,
    company: str,
) -> None:
    db_path = _seed_db(tmp_path)
    jd_text = "岗位职责：包含虚构字样的岗位描述，但公司名称不含该字样。"
    job_id = _insert_connector_job(
        db_path,
        platform=platform,
        stable_job_id=stable_job_id,
        company=company,
        jd_text=jd_text,
    )

    repo = ReviewRepository(db_path)
    with pytest.raises(ValueError, match="FAKE_REVIEW_FIXTURE_REQUIRED"):
        repo.create_batch(mode="fake", job_ids=[job_id], quantity=None, search="")

    with pytest.raises(ReviewInvocationError, match="FAKE_REVIEW_FIXTURE_REQUIRED"):
        FixtureReviewer().review(_review_request(stable_job_id, company, jd_text))

    with pytest.raises(RuntimeError, match="FAKE_MATERIAL_FIXTURE_REQUIRED"):
        FixtureMaterialAdapter().generate(_material_request(stable_job_id, company, jd_text))


@pytest.mark.parametrize(
    ("platform", "stable_job_id", "company"),
    [
        ("liepin", "19699999", "虚构猎聘科技"),
        ("51job", "15499999", "虚构前程科技"),
        ("zhilian", "CC999999999J40001", "虚构智联科技"),
    ],
)
def test_non_allowlisted_connector_ids_rejected_even_with_synthetic_company(
    tmp_path: Path,
    platform: str,
    stable_job_id: str,
    company: str,
) -> None:
    db_path = _seed_db(tmp_path)
    jd_text = "岗位职责：负责 Python 后端接口研发与自动化测试，虚构样本岗位。"
    job_id = _insert_connector_job(
        db_path,
        platform=platform,
        stable_job_id=stable_job_id,
        company=company,
        jd_text=jd_text,
    )

    repo = ReviewRepository(db_path)
    with pytest.raises(ValueError, match="FAKE_REVIEW_FIXTURE_REQUIRED"):
        repo.create_batch(mode="fake", job_ids=[job_id], quantity=None, search="")

    with pytest.raises(ReviewInvocationError, match="FAKE_REVIEW_FIXTURE_REQUIRED"):
        FixtureReviewer().review(_review_request(stable_job_id, company, jd_text))

    with pytest.raises(RuntimeError, match="FAKE_MATERIAL_FIXTURE_REQUIRED"):
        FixtureMaterialAdapter().generate(_material_request(stable_job_id, company, jd_text))
