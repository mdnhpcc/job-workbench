from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.db import connect, initialize_database
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import candidate_selection_for_facts
from backend.reviews.repository import ReviewRepository
from backend.reviews.reviewer import FixtureReviewer
from backend.reviews.service import ReviewService
from backend.sending.repository import SendRepository
from tests.support.review_fixtures import facts, preferences


def _client_with_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, mode: str = "fixture"):
    task_root = tmp_path / "task"
    runtime_root = task_root / "runtime"
    task_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(task_root))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(runtime_root))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", mode)
    return TestClient(app, base_url="http://127.0.0.1:8000")


def _headers(client: TestClient) -> dict[str, str]:
    token = client.get("/api/session").json()["session_token"]
    return {"X-Session-Token": token}


def test_manual_ingest_pure_text_placeholder_defaults_and_end_to_end_screening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _client_with_env(tmp_path, monkeypatch) as client:
        headers = _headers(client)
        jd_text = (
            "岗位：高级 Python 后端工程师\n"
            "公司：虚构极光智能科技\n"
            "城市：深圳\n"
            "薪资：22-32K\n"
            "负责 FastAPI 微服务与 SQLite 数据管道建设，熟悉 Kubernetes 优先，周末双休，五险一金。"
        )
        res = client.post("/api/collection/manual-jobs", headers=headers, json={"jd_text": jd_text})
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "created"
        assert data["match_type"] is None
        assert data["created"] is True
        job = data["job"]
        assert job["platform"] == "manual"
        assert job["ingest_mode"] == "manual"
        assert job["stable_job_id"].startswith("manual:")
        assert job["title"] == "待识别岗位"
        assert job["company"] == "待识别公司"
        assert job["normalized_url"] is None
        assert job["capabilities"] == {
            "can_open_source_url": False,
            "can_send_via_connector": False,
            "can_monitor_chat": False,
        }

        # Immediately appears in /api/reviews/candidates
        candidates = client.get("/api/reviews/candidates").json()
        assert [c["job_id"] for c in candidates] == [job["job_id"]]

        # End-to-end screening with FixtureReviewer backfills placeholder metadata
        db_path = app.state.runtime_config.database_path
        profiles = ProfileRepository(db_path)
        fact_payload = facts()
        profiles.publish_fact(fact_payload, candidate_selection_for_facts(fact_payload), {"kind": "manual"}, None)
        profiles.save_preference(preferences(), None)

        review_repo = ReviewRepository(db_path)
        review_svc = ReviewService(review_repo, FixtureReviewer())
        batch = review_svc.create_batch(mode="fake", job_ids=[job["job_id"]], quantity=None, search="")
        review_svc.run(batch["id"])
        done = review_svc.wait(batch["id"], 10)
        assert done["counts"]["success"] == 1

        board = review_repo.board(search="", sort="score", page=1, page_size=20)
        assert board["total"] == 1
        card = board["items"][0]
        assert card["job_id"] == job["job_id"]
        assert card["title"] == "高级 Python 后端工程师"
        assert card["company"] == "虚构极光智能科技"
        assert card["city"] == "深圳"
        assert card["salary"] == "22-32K"
        assert "Kubernetes 容器编排" in card["review"]["jd_hard_gaps"]


@pytest.mark.parametrize(
    ("source_url", "expected_platform"),
    [
        ("https://www.zhipin.com/job_detail/boss123.html?ka=search", "boss"),
        ("https://www.liepin.com/job/19600001.shtml", "liepin"),
        ("https://jobs.zhaopin.com/CC123456.htm", "zhilian"),
        ("https://jobs.51job.com/shenzhen/998877.html", "51job"),
        ("https://www.lagou.com/jobs/112233.html", "lagou"),
        ("https://maimai.cn/job/detail/5566", "maimai"),
        ("https://careers.example.org/jobs/42", "other"),
    ],
)
def test_manual_ingest_infers_platform_from_source_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source_url: str, expected_platform: str
) -> None:
    with _client_with_env(tmp_path, monkeypatch) as client:
        headers = _headers(client)
        res = client.post(
            "/api/collection/manual-jobs",
            headers=headers,
            json={
                "jd_text": f"负责后端服务开发与系统稳定性保障，熟悉 Python 与 SQLite，来源标识 {expected_platform}。",
                "source_url": source_url,
            },
        )
        assert res.status_code == 200
        job = res.json()["job"]
        assert job["platform"] == expected_platform
        assert job["ingest_mode"] == "manual"
        assert job["capabilities"]["can_open_source_url"] is True


def test_manual_ingest_rejects_invalid_urls_and_short_jd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _client_with_env(tmp_path, monkeypatch) as client:
        headers = _headers(client)
        valid_jd = "负责 Python 后端接口研发、自动化测试、数据建模与系统排错，熟悉数据库事务。"

        for bad_url in ("javascript:alert(1)", "file:///etc/passwd", "ftp://example.com/job", "not-a-url"):
            res = client.post(
                "/api/collection/manual-jobs",
                headers=headers,
                json={"jd_text": valid_jd, "source_url": bad_url},
            )
            assert res.status_code == 422

        too_short = client.post(
            "/api/collection/manual-jobs",
            headers=headers,
            json={"jd_text": "太短了"},
        )
        assert too_short.status_code == 422

        bad_platform = client.post(
            "/api/collection/manual-jobs",
            headers=headers,
            json={"jd_text": valid_jd, "platform": "linkedin"},
        )
        assert bad_platform.status_code == 422


def test_manual_ingest_layer1_exact_url_dedup_and_nondestructive_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _client_with_env(tmp_path, monkeypatch) as client:
        headers = _headers(client)
        url_with_query = "https://www.zhipin.com/job_detail/exact999.html?ka=list_1"
        url_clean = "https://www.zhipin.com/job_detail/exact999.html"
        jd_v1 = "岗位职责：负责 Python 后端服务开发与接口联调，熟悉 SQLite 数据库设计与测试。"
        jd_v2 = "岗位职责：负责 Python 后端服务开发、高可用架构演进与性能调优，熟悉 FastAPI 与 SQLite。"

        first = client.post(
            "/api/collection/manual-jobs",
            headers=headers,
            json={
                "jd_text": jd_v1,
                "source_url": url_with_query,
                "title": "高级后端工程师",
                "company": "待识别公司",
            },
        )
        assert first.status_code == 200
        job_id = first.json()["job"]["job_id"]
        assert first.json()["job"]["normalized_url"] == url_clean

        # Attach followup & note to confirm update_detail never destroys history
        db_path = app.state.runtime_config.database_path
        SendRepository(db_path).followup(job_id, "awaiting_reply", 0)
        app.state.job_notes_store.save(job_id, "原岗位备注保留")

        # 1. detect
        dup = client.post(
            "/api/collection/manual-jobs",
            headers=headers,
            json={"jd_text": jd_v2, "source_url": url_clean, "conflict_action": "detect"},
        )
        assert dup.status_code == 200
        assert dup.json()["status"] == "duplicate"
        assert dup.json()["match_type"] == "exact_url"
        assert dup.json()["created"] is False
        assert dup.json()["job"]["job_id"] == job_id
        assert len(dup.json()["duplicates"]) == 1

        # 2. reuse
        reused = client.post(
            "/api/collection/manual-jobs",
            headers=headers,
            json={"jd_text": jd_v2, "source_url": url_clean, "conflict_action": "reuse"},
        )
        assert reused.status_code == 200
        assert reused.json()["status"] == "reused"
        assert reused.json()["match_type"] == "exact_url"
        assert reused.json()["job"]["job_id"] == job_id

        # 3. force_create on exact_url -> 409
        forced = client.post(
            "/api/collection/manual-jobs",
            headers=headers,
            json={"jd_text": jd_v2, "source_url": url_clean, "conflict_action": "force_create"},
        )
        assert forced.status_code == 409
        assert forced.json()["error"]["code"] == "EXACT_URL_DUPLICATE_CANNOT_FORCE_CREATE"

        # 4. update_detail -> backfills placeholder company & empty city/salary, NEVER overwrites non-placeholder title!
        updated = client.post(
            "/api/collection/manual-jobs",
            headers=headers,
            json={
                "jd_text": jd_v2,
                "source_url": url_clean,
                "title": "试图覆盖原非占位标题",
                "company": "虚构星辰科技",
                "city": "杭州",
                "salary": "25-35K",
                "conflict_action": "update_detail",
            },
        )
        assert updated.status_code == 200
        assert updated.json()["status"] == "updated"
        assert updated.json()["match_type"] == "exact_url"
        job = updated.json()["job"]
        assert job["job_id"] == job_id
        assert job["title"] == "高级后端工程师"  # preserved!
        assert job["company"] == "虚构星辰科技"  # placeholder backfilled!
        assert job["city"] == "杭州"
        assert job["salary"] == "25-35K"
        assert job["ingest_mode"] == "manual"

        with connect(db_path) as cx:
            assert cx.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
            assert cx.execute("SELECT COUNT(*) FROM job_detail_versions WHERE job_id=?", (job_id,)).fetchone()[0] == 2
            assert cx.execute("SELECT status FROM job_followup_status_versions WHERE job_id=?", (job_id,)).fetchone()[0] == "awaiting_reply"
        assert app.state.job_notes_store.get(job_id)["content"] == "原岗位备注保留"


def test_manual_ingest_layer2_jd_fingerprint_dedup_and_force_create(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _client_with_env(tmp_path, monkeypatch) as client:
        headers = _headers(client)
        jd_orig = "岗位职责：\n1. 负责后端 API 架构设计（FastAPI / Python）；\n2. 保障数据库事务一致性与性能调优。"
        jd_punct_variant = "岗位职责 1负责后端api架构设计(fastapi/python) 2保障数据库事务一致性与性能调优"

        first = client.post(
            "/api/collection/manual-jobs",
            headers=headers,
            json={"jd_text": jd_orig, "title": "Python 工程师", "company": "虚构云桥科技"},
        )
        assert first.status_code == 200
        first_id = first.json()["job"]["job_id"]

        # Punctuation/case variant triggers Layer 2 jd_fingerprint detect
        dup = client.post(
            "/api/collection/manual-jobs",
            headers=headers,
            json={"jd_text": jd_punct_variant, "conflict_action": "detect"},
        )
        assert dup.status_code == 200
        assert dup.json()["status"] == "duplicate"
        assert dup.json()["match_type"] == "jd_fingerprint"
        assert dup.json()["job"]["job_id"] == first_id

        # Same non-placeholder company+title with different JD text also triggers Layer 2
        soft_dup = client.post(
            "/api/collection/manual-jobs",
            headers=headers,
            json={
                "jd_text": "全新 JD 正文：负责分布式任务调度、服务监控告警以及核心数据存储架构建设。",
                "title": "python工程师！",
                "company": "虚构云桥科技",
                "conflict_action": "detect",
            },
        )
        assert soft_dup.status_code == 200
        assert soft_dup.json()["status"] == "duplicate"
        assert soft_dup.json()["match_type"] == "jd_fingerprint"
        assert soft_dup.json()["job"]["job_id"] == first_id

        # force_create on Layer 2 creates a distinct manual:* job
        forced = client.post(
            "/api/collection/manual-jobs",
            headers=headers,
            json={"jd_text": jd_punct_variant, "conflict_action": "force_create"},
        )
        assert forced.status_code == 200
        assert forced.json()["status"] == "created"
        assert forced.json()["created"] is True
        second_job = forced.json()["job"]
        assert second_job["job_id"] != first_id
        assert second_job["stable_job_id"].startswith("manual:")
        assert second_job["ingest_mode"] == "manual"


def test_manual_ingest_update_detail_same_jd_with_company_backfill_avoids_cache_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _client_with_env(tmp_path, monkeypatch) as client:
        headers = _headers(client)
        jd_with_company = (
            "岗位职责：\n"
            "1. 加入虚构云帆科技核心后端团队，负责 Python / FastAPI 服务研发与 SQLite 数据管道建设。\n"
            "2. 编写自动化测试并保障虚构云帆科技平台稳定性，双休五险一金。"
        )
        created = client.post(
            "/api/collection/manual-jobs",
            headers=headers,
            json={"jd_text": jd_with_company},
        )
        assert created.status_code == 200
        job_id = created.json()["job"]["job_id"]
        assert created.json()["job"]["company"] == "待识别公司"

        # Same exact jd_text + real company name inside JD + conflict_action="update_detail"
        updated = client.post(
            "/api/collection/manual-jobs",
            headers=headers,
            json={
                "jd_text": jd_with_company,
                "company": "虚构云帆科技",
                "title": "Python 后端工程师",
                "city": "深圳",
                "salary": "22-30K",
                "conflict_action": "update_detail",
            },
        )
        assert updated.status_code == 200
        body = updated.json()
        assert body["status"] == "updated"
        assert body["created"] is False
        assert body["job"]["job_id"] == job_id
        assert body["job"]["company"] == "虚构云帆科技"
        assert body["job"]["title"] == "Python 后端工程师"
        assert body["job"]["city"] == "深圳"
        assert body["job"]["salary"] == "22-30K"


def test_manual_ingest_update_detail_and_reuse_without_duplicate_require_valid_target_job_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _client_with_env(tmp_path, monkeypatch) as client:
        headers = _headers(client)
        jd_v1 = "岗位职责：负责 Python 后端服务与 SQLite 本地数据层维护，熟悉 FastAPI 与自动化测试。"
        jd_modified = "全新改写后的岗位职责：负责分布式异步任务队列、PostgreSQL 性能调优与全链路监控告警。"

        first = client.post(
            "/api/collection/manual-jobs",
            headers=headers,
            json={"jd_text": jd_v1, "title": "后端开发", "company": "虚构星辰科技"},
        )
        assert first.status_code == 200
        job_id = first.json()["job"]["job_id"]
        db_path = app.state.runtime_config.database_path

        # 1. update_detail with modified JD (no dedup match) + valid target_job_id -> updates target, does NOT create new job
        updated = client.post(
            "/api/collection/manual-jobs",
            headers=headers,
            json={
                "jd_text": jd_modified,
                "conflict_action": "update_detail",
                "target_job_id": job_id,
            },
        )
        assert updated.status_code == 200
        assert updated.json()["status"] == "updated"
        assert updated.json()["match_type"] == "target_job_id"
        assert updated.json()["created"] is False
        assert updated.json()["job"]["job_id"] == job_id
        with connect(db_path) as cx:
            assert cx.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
            assert cx.execute("SELECT COUNT(*) FROM job_detail_versions WHERE job_id=?", (job_id,)).fetchone()[0] == 2

        # 2. reuse / update_detail without duplicate match and target_job_id=None -> 409 TARGET_JOB_REQUIRED, 0 new jobs
        unmatched_jd = "完全不重复的新岗位描述：负责前端工程化构建、Vite 性能优化与组件库建设，周末双休。"
        for action in ("reuse", "update_detail"):
            missing_target = client.post(
                "/api/collection/manual-jobs",
                headers=headers,
                json={"jd_text": unmatched_jd, "conflict_action": action},
            )
            assert missing_target.status_code == 409
            assert missing_target.json()["error"]["code"] == "TARGET_JOB_REQUIRED"

        # 3. reuse / update_detail with nonexistent target_job_id -> 409 TARGET_JOB_NOT_FOUND, 0 new jobs
        for action in ("reuse", "update_detail"):
            bad_target = client.post(
                "/api/collection/manual-jobs",
                headers=headers,
                json={"jd_text": unmatched_jd, "conflict_action": action, "target_job_id": 999999},
            )
            assert bad_target.status_code == 409
            assert bad_target.json()["error"]["code"] == "TARGET_JOB_NOT_FOUND"

        with connect(db_path) as cx:
            assert cx.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
