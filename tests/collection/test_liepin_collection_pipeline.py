"""Offline pipeline tests for Liepin collection: promotion, permanent skip, 5-login-wall pause, direct-page resume, detail salary backfill, and quota/cooldown isolation."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.collection.connectors.fixture import InMemoryFixtureConnector, SafetySignal
from backend.collection.connectors.liepin import LiepinFixtureConnector
from backend.collection.connectors.native_cdp import JobUnavailableError
from backend.collection.repository import CollectionRepository
from backend.collection.runner import CollectionRunner
from backend.collection.schemas import Card, CreateTaskRequest, Detail
from backend.collection.service import CollectionRiskCooldownActive, CollectionService
from backend.db import connect, initialize_database
from backend.preparation.service import PreparationService
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import JobPreferences
from backend.settings.risk_cooldown import RiskCooldownStore


def _repo(tmp_path: Path) -> CollectionRepository:
    db_path = tmp_path / "db" / "liepin.sqlite3"
    initialize_database(db_path)
    return CollectionRepository(db_path)


def _lp_card(job_id: str, **overrides) -> Card:
    data = {
        "stable_job_id": job_id,
        "url": f"https://www.liepin.com/job/{job_id}.shtml",
        "title": f"Python 工程师 {job_id}",
        "company": f"虚构科技{job_id}",
        "city": "广州-天河区",
        "salary": "1-2万",
        "experience": "3-5年",
        "education": "本科",
        "employment_type": "unknown",
    }
    data.update(overrides)
    return Card.model_validate(data)


def _good_detail(*, salary: str = "12-18K") -> Detail:
    raw = (
        "职位介绍\n"
        "岗位职责\n"
        "1. 负责后端核心 API 设计、实现与性能调优。\n"
        "2. 负责自动化测试与数据一致性保障。\n"
        "任职要求\n"
        "1. 熟悉 Python、FastAPI 与 SQLite。\n"
        "2. 具备良好的工程素养与沟通能力。"
    )
    return Detail(
        raw_text=raw,
        acquired_at=datetime.now(timezone.utc).isoformat(),
        salary=salary,
        hr_name="不应写入的猎聘HR",
        hr_title="招聘负责人",
        hr_active="今日活跃",
    )


def test_liepin_end_to_end_pipeline_promotes_without_job_chat_bindings(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    svc = CollectionService(
        repo,
        PreparationService(repo.path),
        platform_connector_factories={"liepin": LiepinFixtureConnector},
    )
    req = CreateTaskRequest(
        platform="liepin",
        search={"cities": ["广州"], "keywords": ["Python"]},
    )
    task = svc.create(req)
    assert task["platform"] == "liepin"
    assert task["settings"]["max_batches_per_combo"] == 3

    finished = svc.run(task["id"])
    assert finished["status"] == "completed"
    # Fixture returns 3 cards: 2 local Guangzhou cards + 1 Shanghai cross-city card
    assert finished["counts"]["scanned"] == 3
    assert finished["counts"]["filtered"] == 1
    assert finished["counts"]["detail_success"] == 2
    assert finished["counts"]["qualified_new"] == 2

    with connect(repo.path) as cx:
        jobs = cx.execute("SELECT * FROM jobs ORDER BY stable_job_id").fetchall()
        assert len(jobs) == 2
        assert all(row["platform"] == "liepin" for row in jobs)
        # wow.liepin.com URL normalized to canonical www.liepin.com URL
        assert jobs[0]["normalized_url"] == "https://www.liepin.com/job/19600001.shtml"
        assert jobs[1]["normalized_url"] == "https://www.liepin.com/job/19600002.shtml"
        assert jobs[0]["city"] == "广州"
        # Card 19600002 had empty card salary -> backfilled from detail_salary
        assert jobs[1]["salary"] == "12-18K"
        # Card 19600001 kept its authoritative list salary
        assert jobs[0]["salary"] == "1.5-2.5万·14薪"
        # Liepin MUST NEVER write to job_chat_bindings
        binding_count = cx.execute("SELECT count(*) FROM job_chat_bindings").fetchone()[0]
        assert binding_count == 0

    results = svc.results(task["id"])
    assert len(results) == 2
    assert "职位介绍" not in str(results[0]["payload"])
    assert results[0]["payload"].get("unclassified", []) == [] or results[0]["payload"]["unclassified"][0] != "职位介绍"


def test_permanent_skip_unavailable_previously_across_tasks(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    detail_calls: list[str] = []

    class UnavailConnector(LiepinFixtureConnector):
        def list_batch(self, batch_number: int, _search: dict) -> list[Card]:
            if batch_number > 1:
                self.list_state = "confirmed_end"
                return []
            self.list_state = "advanced"
            return [
                _lp_card("100001"),  # liepin_login_wall
                _lp_card("100002"),  # job_closed
                _lp_card("100003"),  # page_outside_allowlist
                _lp_card("100004"),  # empty_jd
                _lp_card("100005", city="", salary="", experience="", education=""),  # cleaned_jd_insufficient
                _lp_card("100006"),  # valid job
            ]

        def detail(self, stable_job_id: str) -> Detail:
            detail_calls.append(stable_job_id)
            if stable_job_id == "100001":
                raise JobUnavailableError("liepin_login_wall")
            if stable_job_id == "100002":
                raise JobUnavailableError("job_closed")
            if stable_job_id == "100003":
                raise JobUnavailableError("page_outside_allowlist")
            if stable_job_id == "100004":
                raise JobUnavailableError("empty_jd")
            if stable_job_id == "100005":
                return Detail(raw_text="太短", acquired_at=datetime.now(timezone.utc).isoformat())
            return _good_detail()

    svc = CollectionService(
        repo,
        PreparationService(repo.path),
        platform_connector_factories={"liepin": UnavailConnector},
    )

    # First run: visits all 6 details, promotes only 100006, marks 5 as job_unavailable:*
    t1 = svc.create(CreateTaskRequest(platform="liepin", settings={"max_batches_per_combo": 1}))
    res1 = svc.run(t1["id"])
    assert res1["status"] == "completed"
    assert res1["counts"]["detail_success"] == 1
    assert res1["counts"]["detail_unavailable"] == 5
    assert detail_calls == ["100001", "100002", "100003", "100004", "100005", "100006"]

    with connect(repo.path) as cx:
        errors = {
            row["stable_job_id"]: row["error"]
            for row in cx.execute(
                """SELECT s.stable_job_id, a.error
                FROM collection_detail_attempts a
                JOIN collection_batch_encounters e ON e.id=a.encounter_id
                JOIN staged_jobs s ON s.id=e.staged_job_id
                WHERE a.status='failed'"""
            ).fetchall()
        }
        assert errors == {
            "100001": "job_unavailable:liepin_login_wall",
            "100002": "job_unavailable:job_closed",
            "100003": "job_unavailable:page_outside_allowlist",
            "100004": "job_unavailable:empty_jd",
            "100005": "job_unavailable:cleaned_jd_insufficient",
        }
        assert [r[0] for r in cx.execute("SELECT stable_job_id FROM jobs").fetchall()] == ["100006"]

    # Second run: none of the 5 unavailable jobs are re-fetched; all marked unavailable_previously
    detail_calls.clear()
    t2 = svc.create(CreateTaskRequest(platform="liepin", settings={"max_batches_per_combo": 1}))
    res2 = svc.run(t2["id"])
    assert res2["status"] == "completed"
    assert detail_calls == []
    with connect(repo.path) as cx:
        reasons = {
            row["stable_job_id"]: (row["queue_status"], row["prefilter_reason"])
            for row in cx.execute(
                """SELECT s.stable_job_id, e.queue_status, e.prefilter_reason
                FROM collection_batch_encounters e
                JOIN collection_batches b ON b.id=e.batch_id
                JOIN staged_jobs s ON s.id=e.staged_job_id
                WHERE b.task_id=?""",
                (t2["id"],),
            ).fetchall()
        }
    for sid in ("100001", "100002", "100003", "100004", "100005"):
        assert reasons[sid] == ("skipped", "unavailable_previously")
    assert reasons["100006"][0] == "not_due"


def test_consecutive_5_login_walls_pauses_and_success_resets_counter(tmp_path: Path) -> None:
    # Part A: 4 login walls + 1 success + 4 login walls -> completes (never reaches 5 consecutive)
    repo_a = _repo(tmp_path / "reset")
    visited_a: list[str] = []

    class ResetConnector(LiepinFixtureConnector):
        def list_batch(self, batch_number: int, _search: dict) -> list[Card]:
            if batch_number > 1:
                self.list_state = "confirmed_end"
                return []
            self.list_state = "advanced"
            return [_lp_card(str(200000 + i)) for i in range(1, 10)]

        def detail(self, stable_job_id: str) -> Detail:
            visited_a.append(stable_job_id)
            if stable_job_id == "200005":
                return _good_detail()
            raise JobUnavailableError("liepin_login_wall")

    svc_a = CollectionService(
        repo_a,
        PreparationService(repo_a.path),
        platform_connector_factories={"liepin": ResetConnector},
    )
    t_a = svc_a.create(CreateTaskRequest(platform="liepin", settings={"max_batches_per_combo": 1}))
    res_a = svc_a.run(t_a["id"])
    assert res_a["status"] == "completed"
    assert res_a["counts"]["detail_success"] == 1
    assert len(visited_a) == 9

    # Part B: 5 consecutive login walls -> immediately pauses before 6th job
    repo_b = _repo(tmp_path / "pause")
    visited_b: list[str] = []

    class PauseConnector(LiepinFixtureConnector):
        def list_batch(self, batch_number: int, _search: dict) -> list[Card]:
            if batch_number > 1:
                self.list_state = "confirmed_end"
                return []
            self.list_state = "advanced"
            return [_lp_card(str(300000 + i)) for i in range(1, 8)]

        def detail(self, stable_job_id: str) -> Detail:
            visited_b.append(stable_job_id)
            raise JobUnavailableError("liepin_login_wall")

    svc_b = CollectionService(
        repo_b,
        PreparationService(repo_b.path),
        platform_connector_factories={"liepin": PauseConnector},
    )
    t_b = svc_b.create(CreateTaskRequest(platform="liepin", settings={"max_batches_per_combo": 1}))
    res_b = svc_b.run(t_b["id"])
    assert res_b["status"] == "paused"
    assert res_b["stop_reason"] == "liepin_login_wall_consecutive"
    assert len(visited_b) == 5


def test_liepin_direct_page_resume_skips_completed_pages_without_restore(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    pages_requested: list[int] = []

    class PagedConnector(LiepinFixtureConnector):
        def list_batch(self, batch_number: int, _search: dict) -> list[Card]:
            pages_requested.append(batch_number)
            self.list_state = "advanced"
            return [_lp_card(f"{batch_number}0001")]

        def detail(self, _stable_job_id: str) -> Detail:
            return _good_detail()

    svc = CollectionService(
        repo,
        PreparationService(repo.path),
        platform_connector_factories={"liepin": PagedConnector},
    )
    t = svc.create(
        CreateTaskRequest(
            platform="liepin",
            settings={"max_batches_per_combo": 3, "daily_list_limit": 1, "daily_detail_limit": 10},
        )
    )
    paused = svc.run(t["id"])
    assert paused["status"] == "paused"
    assert paused["stop_reason"] == "LIST_QUOTA_REACHED"
    assert pages_requested == [1]

    # Increase daily_list_limit on task snapshot and continue -> must jump directly to page 2 and 3 (never re-request page 1!)
    with connect(repo.path) as cx:
        import json
        snap = json.loads(cx.execute("SELECT settings_snapshot_json FROM collection_tasks WHERE id=?", (t["id"],)).fetchone()[0])
        snap["daily_list_limit"] = 10
        cx.execute("UPDATE collection_tasks SET settings_snapshot_json=? WHERE id=?", (json.dumps(snap), t["id"]))
        cx.commit()

    completed = svc.run(t["id"], continued=True)
    assert completed["status"] == "completed"
    assert pages_requested == [1, 2, 3]
    with connect(repo.path) as cx:
        batch_keys = [r[0] for r in cx.execute("SELECT batch_key FROM collection_batches WHERE task_id=? ORDER BY id", (t["id"],)).fetchall()]
    assert not any(key.startswith("restore:") for key in batch_keys)
    assert [k.rsplit(":attempt-", 1)[0] for k in batch_keys] == ["广州:Python:1", "广州:Python:2", "广州:Python:3"]


def test_liepin_detail_salary_backfill_and_second_pass_filter(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    ProfileRepository(repo.path).save_preference(JobPreferences(salary_min_k=10, salary_max_k=18), None)

    class SalaryBackfillConnector(LiepinFixtureConnector):
        def list_batch(self, batch_number: int, _search: dict) -> list[Card]:
            if batch_number > 1:
                self.list_state = "confirmed_end"
                return []
            self.list_state = "advanced"
            return [
                _lp_card("400001", salary=""),          # detail says 6-9K -> rejected at second pass
                _lp_card("400002", salary=""),          # detail says 1.2-1.8万 -> backfilled & promoted
                _lp_card("400003", salary="1.1-1.5万"), # list card authoritative -> kept as 1.1-1.5万
            ]

        def detail(self, stable_job_id: str) -> Detail:
            if stable_job_id == "400001":
                return _good_detail(salary="6-9K")
            if stable_job_id == "400002":
                return _good_detail(salary="1.2-1.8万")
            return _good_detail(salary="99-100K")

    svc = CollectionService(
        repo,
        PreparationService(repo.path),
        platform_connector_factories={"liepin": SalaryBackfillConnector},
    )
    t = svc.create(CreateTaskRequest(platform="liepin", settings={"max_batches_per_combo": 1}))
    res = svc.run(t["id"])
    assert res["status"] == "completed"
    assert res["counts"]["salary_filtered"] == 1
    assert res["counts"]["detail_success"] == 2
    with connect(repo.path) as cx:
        salaries = {r["stable_job_id"]: r["salary"] for r in cx.execute("SELECT stable_job_id, salary FROM jobs").fetchall()}
    assert salaries == {"400002": "1.2-1.8万", "400003": "1.1-1.5万"}


def test_boss_and_liepin_daily_quotas_and_cooldowns_are_strictly_isolated(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    rt_root = tmp_path / "rt"
    rt_root.mkdir(parents=True, exist_ok=True)
    cooldown = RiskCooldownStore(rt_root, default_minutes=15)
    svc = CollectionService(
        repo,
        PreparationService(repo.path),
        connector_factory=InMemoryFixtureConnector,
        platform_connector_factories={"liepin": LiepinFixtureConnector},
        risk_cooldown_store=cooldown,
    )

    # 1. Exhaust Liepin list quota (limit=1) -> BOSS still reserves & runs cleanly
    lp_task = svc.create(CreateTaskRequest(platform="liepin", settings={"max_batches_per_combo": 2, "daily_list_limit": 1}))
    lp_paused = svc.run(lp_task["id"])
    assert lp_paused["status"] == "paused" and lp_paused["stop_reason"] == "LIST_QUOTA_REACHED"
    assert repo.daily_usage("liepin")["list_used"] == 1
    assert repo.daily_usage("boss")["list_used"] == 0

    boss_task = svc.create(CreateTaskRequest(platform="boss", settings={"max_batches_per_combo": 1, "daily_list_limit": 1}))
    boss_done = svc.run(boss_task["id"])
    assert boss_done["status"] == "completed"
    assert repo.daily_usage("boss")["list_used"] == 1

    # 2. Liepin safety signal triggers ONLY Liepin cooldown -> BOSS still creates & runs cleanly
    lp_safety = svc.create(CreateTaskRequest(platform="liepin", fixture_id="local-safety"))
    lp_failed = svc.run(lp_safety["id"])
    assert lp_failed["status"] == "failed" and lp_failed["stop_reason"] == "safety_captcha"
    assert cooldown.status(platform="liepin")["active"] is True
    assert cooldown.status(platform="boss")["active"] is False

    with pytest.raises(CollectionRiskCooldownActive):
        svc.create(CreateTaskRequest(platform="liepin"))

    boss_after = svc.create(CreateTaskRequest(platform="boss", settings={"max_batches_per_combo": 1}))
    assert svc.run(boss_after["id"])["status"] == "completed"
