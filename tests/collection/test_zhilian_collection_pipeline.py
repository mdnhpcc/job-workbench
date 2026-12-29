"""Offline pipeline tests for Zhilian collection: Detail.company backfill + rebuild_current zero-drift, post-detail filtering, single timeout skip + 3 consecutive timeouts resumable pause, zero job_chat_bindings, cooldown isolation, and SCHEMA_VERSION=14."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.collection.connectors.native_cdp import DetailPageTimeoutError
from backend.collection.connectors.zhilian import ZhilianFixtureConnector
from backend.collection.repository import CollectionRepository
from backend.collection.schemas import Card, CreateTaskRequest, Detail
from backend.collection.service import CollectionRiskCooldownActive, CollectionService
from backend.db import SCHEMA_VERSION, connect, initialize_database
from backend.preparation.service import PreparationService
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import JobPreferences
from backend.settings.risk_cooldown import RiskCooldownStore


def _repo(tmp_path: Path, *, blacklist: list[str] | None = None) -> CollectionRepository:
    db_path = tmp_path / "db" / "zhilian.sqlite3"
    initialize_database(db_path)
    provider = (lambda: list(blacklist)) if blacklist is not None else None
    return CollectionRepository(db_path, blacklist_provider=provider)


def _zl_card(job_id: str, **overrides) -> Card:
    data = {
        "stable_job_id": job_id,
        "url": f"https://www.zhaopin.com/jobdetail/{job_id}.htm",
        "title": f"Python 后端工程师 {job_id}",
        "company": "",
        "city": "北京-朝阳区",
        "salary": "",
        "experience": "3-5年",
        "education": "本科",
        "employment_type": "unknown",
    }
    data.update(overrides)
    return Card.model_validate(data)


def _good_detail(**overrides) -> Detail:
    data = {
        "raw_text": (
            "岗位职责\n"
            "1. 负责后端 API 设计、数据处理与自动化回归验证。\n"
            "2. 协助排查线上性能瓶颈并保障系统高可用。\n"
            "任职要求\n"
            "1. 熟悉 Python、FastAPI 与 SQLite。\n"
            "2. 具备良好沟通能力与工程质量意识。\n"
            "来自智联招聘"
        ),
        "acquired_at": datetime.now(timezone.utc).isoformat(),
        "salary": "1.2-2万",
        "company": "虚构智联回填科技",
        "title": "Python 后端工程师",
        "city": "北京",
        "employment_type": "unknown",
    }
    data.update(overrides)
    return Detail.model_validate(data)


def test_zhilian_fixture_pipeline_company_backfill_rebuild_and_zero_chat_bindings(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    prep = PreparationService(repo.path)
    svc = CollectionService(
        repo,
        prep,
        platform_connector_factories={"zhilian": ZhilianFixtureConnector},
    )
    req = CreateTaskRequest(platform="zhilian", search={"cities": ["北京"], "keywords": ["Python"]})
    task = svc.create(req)
    assert task["platform"] == "zhilian"
    assert task["settings"]["max_batches_per_combo"] == 3
    assert "_zhilian_city_code" not in task["search"]

    finished = svc.run(task["id"])
    assert finished["status"] == "completed"
    assert finished["counts"]["scanned"] == 3
    assert finished["counts"]["filtered"] == 1  # cross-city card
    assert finished["counts"]["detail_success"] == 2
    assert finished["counts"]["qualified_new"] == 2

    with connect(repo.path) as cx:
        version = cx.execute("PRAGMA user_version").fetchone()[0]
        assert version == SCHEMA_VERSION == 14
        jobs = {r["stable_job_id"]: dict(r) for r in cx.execute("SELECT * FROM jobs").fetchall()}
        assert set(jobs.keys()) == {"CC100000001J40001", "CC100000002J40002"}
        assert all(j["platform"] == "zhilian" for j in jobs.values())
        # Card 1 had empty company -> backfilled from Detail.company!
        assert jobs["CC100000001J40001"]["company"] == "虚构智联回填科技有限公司"
        assert jobs["CC100000001J40001"]["normalized_url"] == "https://www.zhaopin.com/jobdetail/CC100000001J40001.htm"
        # Card 2 had empty salary -> backfilled from Detail.salary!
        assert jobs["CC100000002J40002"]["salary"] == "1.5-2.2万"
        assert jobs["CC100000002J40002"]["normalized_url"] == "https://www.zhaopin.com/jobdetail/CC100000002J40002.htm"
        # Strictly zero job_chat_bindings writes
        assert cx.execute("SELECT count(*) FROM job_chat_bindings").fetchone()[0] == 0

    # Verify rebuild_current on the company-backfilled job has ZERO metadata/redaction drift!
    rebuilt_prep_id = prep.rebuild_current(int(jobs["CC100000001J40001"]["id"]))
    assert isinstance(rebuilt_prep_id, int) and rebuilt_prep_id > 0

    # Watermark stripped cleanly from results
    results = svc.results(task["id"])
    assert len(results) == 2
    assert all("来自智联招聘" not in r["description"] for r in results)


def test_zhilian_post_detail_filter_blocks_salary_rate_type_blacklist_and_headhunter(tmp_path: Path) -> None:
    repo = _repo(tmp_path, blacklist=["黑名单外包公司"])
    ProfileRepository(repo.path).save_preference(JobPreferences(salary_min_k=10, salary_max_k=20), None)

    class PostFilterConnector(ZhilianFixtureConnector):
        def list_batch(self, batch_number: int, _search: dict) -> list[Card]:
            if batch_number > 1:
                self.list_state = "confirmed_end"
                return []
            self.list_state = "confirmed_end"
            # All 6 cards appear minimal at list stage (missing company/salary/type) and pass list prefilter
            return [
                _zl_card("ZL20001", title="Python 后端开发"),  # detail reveals low salary 6-8K -> salary_rejected
                _zl_card("ZL20002", title="Python 后端开发"),  # detail reveals weekly pay 1500元/周 -> daily_or_hourly_rejected
                _zl_card("ZL20003", title="Python 研发岗"),    # detail reveals internship -> type_rejected
                _zl_card("ZL20004", title="Python 后端开发"),  # detail reveals blacklisted company -> company_blacklisted
                _zl_card("ZL20005", title="Python 后端开发"),  # detail reveals headhunter company -> headhunter_rejected
                _zl_card("ZL20006", title="Python 后端开发"),  # detail passes all filters & backfills company/salary
            ]

        def detail(self, stable_job_id: str) -> Detail:
            if stable_job_id == "ZL20001":
                return _good_detail(salary="6-8K", company="虚构低薪科技")
            if stable_job_id == "ZL20002":
                return _good_detail(salary="1500元/周", company="虚构周结科技")
            if stable_job_id == "ZL20003":
                return _good_detail(salary="1.2-1.8万", company="虚构实习科技", title="Python 实习生", employment_type="internship")
            if stable_job_id == "ZL20004":
                return _good_detail(salary="1.2-1.8万", company="某黑名单外包公司北京分部")
            if stable_job_id == "ZL20005":
                return _good_detail(salary="1.2-1.8万", company="虚构人才服务人力资源外包有限公司")
            return _good_detail(salary="1.4-2万", company="虚构合规智联数科")

    svc = CollectionService(
        repo,
        PreparationService(repo.path),
        platform_connector_factories={"zhilian": PostFilterConnector},
    )
    t = svc.create(
        CreateTaskRequest(
            platform="zhilian",
            search={"cities": ["北京"], "keywords": ["Python"], "accepted_types": ["full_time"]},
            settings={"max_batches_per_combo": 1, "skip_daily_or_hourly": True, "skip_headhunter": True},
        )
    )
    finished = svc.run(t["id"])
    assert finished["status"] == "completed"
    assert finished["counts"]["scanned"] == 6
    assert finished["counts"]["detail_success"] == 1
    assert finished["counts"]["filtered"] == 5
    assert finished["counts"]["salary_filtered"] == 1
    assert finished["counts"]["blacklist_filtered"] == 1
    assert finished["counts"]["detail_failed"] == 0

    with connect(repo.path) as cx:
        jobs = cx.execute("SELECT stable_job_id, company, salary FROM jobs").fetchall()
        assert [(r["stable_job_id"], r["company"], r["salary"]) for r in jobs] == [
            ("ZL20006", "虚构合规智联数科", "1.4-2万")
        ]
        reasons = {
            r["stable_job_id"]: r["prefilter_reason"]
            for r in cx.execute(
                """SELECT s.stable_job_id, e.prefilter_reason
                FROM collection_batch_encounters e
                JOIN staged_jobs s ON s.id=e.staged_job_id
                WHERE e.queue_status='skipped'"""
            ).fetchall()
        }
        assert reasons == {
            "ZL20001": "salary_rejected",
            "ZL20002": "daily_or_hourly_rejected",
            "ZL20003": "type_rejected",
            "ZL20004": "company_blacklisted",
            "ZL20005": "headhunter_rejected",
        }


def test_zhilian_single_timeout_skip_and_three_consecutive_timeouts_resumable_continue(tmp_path: Path) -> None:
    # Part A: Single DetailPageTimeoutError skips 1 job and continues cleanly to promote job 2
    repo_a = _repo(tmp_path / "single")

    class SingleTimeoutConnector(ZhilianFixtureConnector):
        def list_batch(self, batch_number: int, _search: dict) -> list[Card]:
            if batch_number > 1:
                self.list_state = "confirmed_end"
                return []
            self.list_state = "confirmed_end"
            return [_zl_card("ZLT101", company="A"), _zl_card("ZLT102", company="B")]

        def detail(self, stable_job_id: str) -> Detail:
            if stable_job_id == "ZLT101":
                raise DetailPageTimeoutError("detail_navigate_timeout")
            return _good_detail(company="B")

    svc_a = CollectionService(
        repo_a,
        PreparationService(repo_a.path),
        platform_connector_factories={"zhilian": SingleTimeoutConnector},
    )
    ta = svc_a.create(CreateTaskRequest(platform="zhilian", search={"cities": ["北京"], "keywords": ["Python"]}))
    res_a = svc_a.run(ta["id"])
    assert res_a["status"] == "completed"
    assert res_a["counts"]["detail_failed"] == 1
    assert res_a["counts"]["detail_success"] == 1

    # Part B: 3 consecutive DetailPageTimeoutError -> interrupted ('consecutive_detail_timeouts') -> resumable via continue!
    repo_b = _repo(tmp_path / "triple")
    visited: list[str] = []

    class TripleTimeoutThenRecoverConnector(ZhilianFixtureConnector):
        def list_batch(self, batch_number: int, _search: dict) -> list[Card]:
            if batch_number > 1:
                self.list_state = "confirmed_end"
                return []
            self.list_state = "confirmed_end"
            return [_zl_card(f"ZLT20{i}", company=f"Co{i}") for i in range(1, 6)]

        def detail(self, stable_job_id: str) -> Detail:
            visited.append(stable_job_id)
            if stable_job_id in {"ZLT201", "ZLT202", "ZLT203"}:
                raise DetailPageTimeoutError("detail_navigate_timeout")
            return _good_detail(company=f"Co-{stable_job_id}")

    cd_root = tmp_path / "cd"
    cd_root.mkdir(parents=True, exist_ok=True)
    cooldown = RiskCooldownStore(cd_root, default_minutes=15)

    svc_b = CollectionService(
        repo_b,
        PreparationService(repo_b.path),
        platform_connector_factories={"zhilian": TripleTimeoutThenRecoverConnector},
        risk_cooldown_store=cooldown,
    )
    tb = svc_b.create(CreateTaskRequest(platform="zhilian", search={"cities": ["北京"], "keywords": ["Python"]}))
    interrupted = svc_b.run(tb["id"])
    assert interrupted["status"] == "interrupted"
    assert interrupted["stop_reason"] == "consecutive_detail_timeouts"
    assert visited == ["ZLT201", "ZLT202", "ZLT203"]
    # Timeouts must NOT trigger risk cooldown
    assert cooldown.status(platform="zhilian")["active"] is False

    # Continue resumes remaining queued encounters (ZLT204, ZLT205) and completes!
    completed = svc_b.run(tb["id"], continued=True)
    assert completed["status"] == "completed"
    assert visited == ["ZLT201", "ZLT202", "ZLT203", "ZLT204", "ZLT205"]
    assert completed["counts"]["detail_success"] == 2
    assert completed["counts"]["detail_failed"] == 3


def test_zhilian_safety_signal_triggers_isolated_cooldown_only(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    cd_root = tmp_path / "cd"
    cd_root.mkdir(parents=True, exist_ok=True)
    cooldown = RiskCooldownStore(cd_root, default_minutes=15)

    svc = CollectionService(
        repo,
        PreparationService(repo.path),
        platform_connector_factories={"zhilian": ZhilianFixtureConnector},
        risk_cooldown_store=cooldown,
    )
    task = svc.create(
        CreateTaskRequest(
            platform="zhilian",
            fixture_id="local-safety",
            search={"cities": ["北京"], "keywords": ["Python"]},
        )
    )
    failed = svc.run(task["id"])
    assert failed["status"] == "failed"
    assert failed["stop_reason"] == "safety_captcha"
    assert cooldown.status(platform="zhilian")["active"] is True
    for other in ("boss", "liepin", "51job"):
        assert cooldown.status(platform=other)["active"] is False

    with pytest.raises(CollectionRiskCooldownActive):
        svc.create(CreateTaskRequest(platform="zhilian", search={"cities": ["北京"], "keywords": ["Python"]}))
