from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.collection.manual_ingest import ingest_manual_job
from backend.collection.schemas import ManualJobIngestRequest
from backend.db import connect, initialize_database
from backend.materials.generator import FixtureMaterialAdapter
from backend.materials.repository import MaterialRepository
from backend.materials.service import MaterialService
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import ParentSelection, ResumeSelection
from backend.reviews.repository import ReviewRepository
from backend.reviews.reviewer import FixtureReviewer, ReviewInvocationError, ReviewRequest
from backend.reviews.service import ReviewService
from tests.support.review_fixtures import add_job, facts, preferences


class _FakeRenderer:
    def render(self, _request_id, _version_id, _content, _layout):
        return {"pages": []}


def _headers(client: TestClient) -> dict[str, str]:
    token = client.get("/api/session").json()["session_token"]
    return {"X-Session-Token": token}


def _seed_profile(db_path: Path) -> None:
    profile = ProfileRepository(db_path)
    fact = facts()
    selection = ResumeSelection(
        projects=[ParentSelection(id="project-v1", fixed=True, fixed_content_ids=["project-item-v1"])],
        fixed_skill_ids=["skill-v1"],
        work_experiences=[ParentSelection(id="work-v1", fixed_content_ids=["work-item-v1"])],
        project_display_count=1,
        project_item_display_count=1,
        skill_display_count=1,
        work_item_display_count=1,
        display_counts_confirmed=True,
    )
    profile.publish_fact(fact, selection, {"kind": "manual"}, None)
    profile.save_preference(preferences(), None)


def _wait_material(repo: MaterialRepository, request_id: str) -> dict:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        row = repo.request(request_id)
        if row["status"] not in ("pending", "running"):
            return row
        time.sleep(0.02)
    raise AssertionError("material worker did not finish in time")


def test_board_platform_filter_query_and_validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_root = tmp_path / "board-platform-runtime"
    db_path = runtime_root / "db" / "job-workbench.sqlite3"
    initialize_database(db_path)
    _seed_profile(db_path)

    boss_job_id = add_job(db_path, index=0)
    liepin_job_id = ingest_manual_job(
        db_path,
        ManualJobIngestRequest(
            jd_text="岗位职责：负责 Python 后端接口研发与自动化测试，虚构样本岗位，双休五险一金。",
            source_url="https://www.liepin.com/job/900101.shtml",
            company="虚构猎聘科技",
            title="Python 后端工程师",
        ),
    )["job"]["job_id"]
    zhilian_job_id = ingest_manual_job(
        db_path,
        ManualJobIngestRequest(
            jd_text="岗位职责：负责 Python 服务与 SQLite 工具研发，虚构智联样本岗位，双休五险一金。",
            source_url="https://jobs.zhaopin.com/900102.htm",
            company="虚构智联科技",
            title="后端工程师",
        ),
    )["job"]["job_id"]
    manual_job_id = ingest_manual_job(
        db_path,
        ManualJobIngestRequest(
            jd_text="岗位职责：负责 Python API 开发与脚本工具维护，虚构纯文本样本岗位，双休五险一金。",
            company="虚构手动公司",
            title="研发工程师",
        ),
    )["job"]["job_id"]

    repo = ReviewRepository(db_path)
    svc = ReviewService(repo, FixtureReviewer())
    batch = svc.create_batch(
        mode="fake",
        job_ids=[boss_job_id, liepin_job_id, zhilian_job_id, manual_job_id],
        quantity=None,
        search="",
        auto_generate_greetings=False,
    )
    svc.run(batch["id"])
    done = svc.wait(batch["id"], 15)
    assert done["counts"]["success"] == 4

    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(tmp_path))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(runtime_root))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "fixture")

    with TestClient(app) as client:
        hdrs = _headers(client)

        all_default = client.get("/api/reviews/board?status=pending_contact", headers=hdrs)
        assert all_default.status_code == 200
        assert all_default.json()["total"] == 4

        all_explicit = client.get("/api/reviews/board?status=pending_contact&platform=all", headers=hdrs)
        assert all_explicit.status_code == 200
        assert all_explicit.json()["total"] == 4

        only_liepin = client.get("/api/reviews/board?status=pending_contact&platform=liepin", headers=hdrs)
        assert only_liepin.status_code == 200
        assert [item["job_id"] for item in only_liepin.json()["items"]] == [liepin_job_id]
        assert only_liepin.json()["items"][0]["platform"] == "liepin"

        only_zhilian = client.get("/api/reviews/board?status=pending_contact&platform=ZHILIAN", headers=hdrs)
        assert only_zhilian.status_code == 200
        assert [item["job_id"] for item in only_zhilian.json()["items"]] == [zhilian_job_id]

        only_manual = client.get("/api/reviews/board?status=pending_contact&platform=manual", headers=hdrs)
        assert only_manual.status_code == 200
        assert [item["job_id"] for item in only_manual.json()["items"]] == [manual_job_id]

        only_boss = client.get("/api/reviews/board?status=pending_contact&platform=boss", headers=hdrs)
        assert only_boss.status_code == 200
        assert [item["job_id"] for item in only_boss.json()["items"]] == [boss_job_id]

        empty_other = client.get("/api/reviews/board?status=pending_contact&platform=lagou", headers=hdrs)
        assert empty_other.status_code == 200
        assert empty_other.json()["total"] == 0
        assert empty_other.json()["items"] == []

        invalid = client.get("/api/reviews/board?status=pending_contact&platform=unknown_site", headers=hdrs)
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "INVALID_PLATFORM"


def test_manual_url_fixture_end_to_end_review_and_materials_and_real_job_guard(tmp_path: Path) -> None:
    db_path = tmp_path / "db" / "manual-url-fixture.sqlite3"
    initialize_database(db_path)
    _seed_profile(db_path)

    # 1. Synthetic manual job WITH Liepin URL (stable_job_id does NOT start with "manual:")
    #    Case A: "虚构" only inside JD text, company is placeholder/backfilled
    liepin_fake = ingest_manual_job(
        db_path,
        ManualJobIngestRequest(
            jd_text="公司：星云样本科技\n岗位：Python 后端工程师\n岗位职责：负责 Python 接口与 SQLite 调试工具开发（虚构测试岗位），双休五险一金。",
            source_url="https://www.liepin.com/job/881122.shtml",
        ),
    )["job"]
    assert liepin_fake["platform"] == "liepin"
    assert not str(liepin_fake["stable_job_id"]).startswith("manual:")

    #    Case B: Zhilian URL with "虚构" in company name
    zhilian_fake = ingest_manual_job(
        db_path,
        ManualJobIngestRequest(
            jd_text="岗位职责：负责 Python 后端接口研发与自动化验证，双休五险一金。",
            source_url="https://jobs.zhaopin.com/881123.htm",
            company="虚构智联样例公司",
            title="Python 研发工程师",
        ),
    )["job"]
    assert zhilian_fake["platform"] == "zhilian"
    assert not str(zhilian_fake["stable_job_id"]).startswith("manual:")

    # 2. ReviewService in fixture mode succeeds for both URL manual fixture jobs
    review_repo = ReviewRepository(db_path)
    review_svc = ReviewService(review_repo, FixtureReviewer())
    batch = review_svc.create_batch(
        mode="fake",
        job_ids=[liepin_fake["job_id"], zhilian_fake["job_id"]],
        quantity=None,
        search="",
        auto_generate_greetings=False,
    )
    review_svc.run(batch["id"])
    done = review_svc.wait(batch["id"], 15)
    assert done["status"] == "completed"
    assert done["counts"]["success"] == 2

    # 3. MaterialService in fixture mode generates BOTH resume and greeting for URL manual fixture jobs
    material_repo = MaterialRepository(db_path)
    material_svc = MaterialService(
        material_repo,
        _FakeRenderer(),  # type: ignore[arg-type]
        adapter=FixtureMaterialAdapter(),
        mode="fixture",
    )
    try:
        req_both = material_svc.enqueue(liepin_fake["job_id"], None, "", request_kind="both")
        finished_both = _wait_material(material_repo, req_both["id"])
        assert finished_both["status"] == "completed"
        assert finished_both["resume_status"] == "success"
        assert finished_both["greeting_status"] == "success"
        assert len(finished_both["resume_versions"]) == 1
        assert len(finished_both["greeting_versions"]) == 1

        # Also test Phase 2 greeting-only batch path (run_greeting_batch_sync -> _execute_greeting_item)
        greeting_summary = material_svc.run_greeting_batch_sync(
            [zhilian_fake["job_id"]],
            mode="fake",
            skip_if_latest_ready=False,
        )
        assert greeting_summary["success_count"] == 1
        assert greeting_summary["failed_count"] == 0
    finally:
        material_svc.shutdown()

    # 4. Non-synthetic real manual job WITH URL (no "虚构" in company or jd) MUST be strictly blocked
    real_manual = ingest_manual_job(
        db_path,
        ManualJobIngestRequest(
            jd_text="岗位职责：负责核心支付链路 Python 后端接口研发、高可用治理与压测保障，双休五险一金。",
            source_url="https://www.liepin.com/job/999001.shtml",
            company="真实测试科技有限公司",
            title="高级后端工程师",
        ),
    )["job"]
    with pytest.raises(ValueError, match="FAKE_REVIEW_FIXTURE_REQUIRED"):
        review_svc.create_batch(
            mode="fake",
            job_ids=[real_manual["job_id"]],
            quantity=None,
            search="",
        )

    # Also verify direct FixtureReviewer guard blocks non-synthetic manual job even with ingest_mode="manual"
    with pytest.raises(ReviewInvocationError) as rev_exc:
        FixtureReviewer().review(
            ReviewRequest(
                system_prompt="",
                user_prompt="",
                review_input={
                    "job_ref": real_manual["stable_job_id"],
                    "job": {
                        "company": "真实测试科技有限公司",
                        "title": "高级后端工程师",
                        "jd_text": "负责核心支付链路开发",
                    },
                    "preferences": {"bottom_lines": [], "bonus_preferences": []},
                },
                ingest_mode="manual",
            )
        )
    assert rev_exc.value.code == "FAKE_REVIEW_FIXTURE_REQUIRED"

    # And MaterialService fixture adapter MUST strictly block non-synthetic URL manual job
    material_svc_real = MaterialService(
        material_repo,
        _FakeRenderer(),  # type: ignore[arg-type]
        adapter=FixtureMaterialAdapter(),
        mode="fixture",
    )
    try:
        req_real = material_svc_real.enqueue(real_manual["job_id"], None, "", request_kind="both")
        finished_real = _wait_material(material_repo, req_real["id"])
        assert finished_real["status"] == "failed"
        assert finished_real["resume_status"] == "failed"
        assert finished_real["greeting_status"] == "failed"
        assert "FAKE_MATERIAL_FIXTURE_REQUIRED" in str(finished_real["error_code"])
    finally:
        material_svc_real.shutdown()

    # Verify DB schema / ingest_mode integrity
    with connect(db_path) as cx:
        row = cx.execute("SELECT ingest_mode, platform FROM jobs WHERE id=?", (liepin_fake["job_id"],)).fetchone()
        assert row["ingest_mode"] == "manual"
        assert row["platform"] == "liepin"
