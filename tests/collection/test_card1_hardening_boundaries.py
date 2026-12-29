"""Card 1 (v0.1.6+) hardening & P0/P1 offline boundary tests across collection & preparation."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.collection.connectors.fixture import InMemoryFixtureConnector, SafetySignal
from backend.collection.connectors.job51 import Job51NativeChromeConnector, parse_job51_item
from backend.collection.connectors.liepin import LiepinNativeChromeConnector, resolve_liepin_card_identity
from backend.collection.connectors.native_cdp import CollectionStopped, DetailPageTimeoutError
from backend.collection.connectors.zhilian import (
    ZhilianNativeChromeConnector,
    detect_zhilian_detail_safety,
    detect_zhilian_list_safety,
)
from backend.collection.filters import is_title_relevant_to_keyword, parse_salary, salary_matches_range
from backend.collection.liepin_filters import build_liepin_search_url
from backend.collection.repository import CollectionRepository, sha256_text
from backend.collection.runner import CollectionRunner
from backend.collection.schemas import Card, CollectionSettings, CreateTaskRequest, Detail
from backend.collection.service import CollectionExecutionActive, CollectionService
from backend.db import connect, initialize_database, transaction
from backend.preparation.service import PreparationFailure, PreparationService
from backend.sending.repository import SendRepository
from backend.sending.service import SendService
from backend.settings.risk_cooldown import RiskCooldownStore
from tests.support.collection_fixtures import card, repository, search, settings, valid_detail
from tests.support.sending_fixtures import sending_database


def _queued_attempt(repo: CollectionRepository, task_id: str, batch_key: str, card_payload: dict) -> tuple[int, int]:
    batch_id = repo.reserve_batch(task_id, batch_key, 60)
    encounter = repo.stage_card(batch_id, card_payload, search())
    repo.finish_batch(batch_id)
    attempt = repo.reserve_detail(task_id, encounter["encounter_id"], encounter["token"], 150)
    return encounter["encounter_id"], attempt


# ---------------------------------------------------------------------------
# P1-10: Zhilian split resume missing _card_meta safe skip (no blacklist)
# ---------------------------------------------------------------------------


def test_zhilian_split_resume_missing_card_meta_skips_safely_without_blacklisting(tmp_path: Path) -> None:
    db_path = tmp_path / "db" / "zhilian_resume.sqlite3"
    initialize_database(db_path)
    repo = CollectionRepository(db_path)
    cd_root = tmp_path / "cd"
    cd_root.mkdir()
    cooldown = RiskCooldownStore(cd_root, default_minutes=15)

    # Direct connector check: synthetic zl<16hex> without _card_meta raises DetailPageTimeoutError("zhilian_split_context_missing")
    # and NEVER invokes _detail_classic_tab()!
    conn = ZhilianNativeChromeConnector("http://127.0.0.1:9223", detail_delay_range=(0.0, 0.0))
    classic_called: list[str] = []
    conn._detail_classic_tab = lambda sid: classic_called.append(sid)  # type: ignore[method-assign]
    syn_ids = ["zl" + hashlib.sha256(f"seed-{i}".encode()).hexdigest()[:16] for i in range(4)]
    with pytest.raises(DetailPageTimeoutError) as exc_info:
        conn.detail(syn_ids[0])
    assert exc_info.value.reason == "zhilian_split_context_missing"
    assert classic_called == []

    # Full runner resume check with 4 pending synthetic zl encounters:
    # must NOT trip consecutive_detail_timeouts (limit=3), NOT write job_unavailable:*,
    # NOT blacklist as unavailable_previously, NOT mark closed, and NOT trigger cooldown!
    req = CreateTaskRequest(
        platform="zhilian",
        search={"cities": ["北京"], "keywords": ["Python"]},
        settings={"max_batches_per_combo": 1},
    )
    task_id = repo.create_task("local-basic", req.search.model_dump(mode="json"), req.settings.model_dump(mode="json"), platform="zhilian")
    batch_id = repo.reserve_batch(task_id, "北京:Python:1:attempt-1", 60)
    for idx, sid in enumerate(syn_ids):
        repo.stage_card(
            batch_id,
            {
                "stable_job_id": sid,
                "url": f"https://www.zhaopin.com/jobdetail/{sid}.htm",
                "title": f"Python 分栏无ID岗-{idx}",
                "company": "虚构续跑科技",
                "city": "北京",
                "salary": "1.5-2万",
                "experience": "3-5年",
                "education": "本科",
                "employment_type": "unknown",
            },
            req.search.model_dump(mode="json"),
        )
    repo.finish_batch(batch_id)
    repo.set_status(task_id, "paused", "user_paused")

    class _ResumeZhilianConnector:
        paces_requests = True
        list_state = "confirmed_end"

        def __init__(self, _fixture_id: str) -> None:
            self.actions: list[str] = []
            self.requests: list[str] = []
            self.blocked_requests: list[str] = []

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def list_batch(self, _batch_number: int, _search: dict):
            return []

        def detail(self, stable_job_id: str):
            self.actions.append(f"detail_skip_split_context_missing:{stable_job_id}")
            raise DetailPageTimeoutError("zhilian_split_context_missing")

    resumed = CollectionRunner(
        repo,
        PreparationService(db_path),
        risk_cooldown_store=cooldown,
        platform_connector_factories={"zhilian": _ResumeZhilianConnector},
    ).run(task_id, continued=True)

    assert resumed["status"] == "completed", (resumed["stop_reason"], resumed["counts"])
    assert resumed["counts"]["detail_failed"] == 4
    assert resumed["counts"]["detail_unavailable"] == 0
    assert cooldown.status(platform="zhilian")["active"] is False

    # Re-encountering the same synthetic ID in a later task MUST NOT be blacklisted as unavailable_previously!
    t2 = repo.create_task("local-basic", req.search.model_dump(mode="json"), req.settings.model_dump(mode="json"), platform="zhilian")
    b2 = repo.reserve_batch(t2, "北京:Python:1:attempt-1", 60)
    re_staged = repo.stage_card(
        b2,
        {
            "stable_job_id": syn_ids[0],
            "url": f"https://www.zhaopin.com/jobdetail/{syn_ids[0]}.htm",
            "title": "Python 分栏无ID岗-0",
            "company": "虚构续跑科技",
            "city": "北京",
            "salary": "1.5-2万",
            "experience": "3-5年",
            "education": "本科",
            "employment_type": "unknown",
        },
        req.search.model_dump(mode="json"),
    )
    assert re_staged["queue_status"] == "queued"


# ---------------------------------------------------------------------------
# P0-5: Pure-Python Zhilian safety helpers for 0-result and closed detail pages
# ---------------------------------------------------------------------------


def test_zhilian_pure_python_safety_helpers_ignore_zero_result_and_closed_pages() -> None:
    assert (
        detect_zhilian_list_safety(
            pathname="/sou/jl530/kwNONE/",
            card_count=0,
            body_text="立即登录 没有找到符合条件的职位，换个关键词试试",
        )
        == ""
    )
    assert (
        detect_zhilian_detail_safety(
            pathname="/jobdetail/CC100009.htm",
            jd_text="",
            job_title="",
            company="",
            body_text="立即登录 该职位已停止招聘",
        )
        == ""
    )


# ---------------------------------------------------------------------------
# P1-11 & Liepin URL validation
# ---------------------------------------------------------------------------


def test_liepin_dirty_nonstandard_and_foreign_links_fallback_and_filter_param_rejection() -> None:
    # 1. /a/{id}.shtml preserves /a/ headhunter path; #, javascript:void(0) -> safe canonical fallback; jobKind 1/2 rules
    assert resolve_liepin_card_identity("", "/a/19600011.shtml") == (
        "19600011",
        "https://www.liepin.com/a/19600011.shtml",
    )
    assert resolve_liepin_card_identity("", "https://www.liepin.com/a/19600012.shtml?from=pc") == (
        "19600012",
        "https://www.liepin.com/a/19600012.shtml",
    )
    assert resolve_liepin_card_identity("19600013", "#") == (
        "19600013",
        "https://www.liepin.com/job/19600013.shtml",
    )
    assert resolve_liepin_card_identity("19600014", "javascript:void(0)") == (
        "19600014",
        "https://www.liepin.com/job/19600014.shtml",
    )
    # 8-digit direct-hire ID without '19' prefix gets '19' prefix; already-prefixed 10-digit ID does not double-prefix; jobKind='1' uses /a/
    assert resolve_liepin_card_identity("87236607", "", job_kind="2") == (
        "1987236607",
        "https://www.liepin.com/job/1987236607.shtml",
    )
    assert resolve_liepin_card_identity("1987236607", "", job_kind="2") == (
        "1987236607",
        "https://www.liepin.com/job/1987236607.shtml",
    )
    assert resolve_liepin_card_identity("86145311", "", job_kind="1") == (
        "86145311",
        "https://www.liepin.com/a/86145311.shtml",
    )
    # 2. Foreign domain & userinfo & invalid sid -> rejected (returns None, never throws)
    assert resolve_liepin_card_identity("19600015", "https://evil.test/job/19600015.shtml") is None
    assert resolve_liepin_card_identity("19600016", "https://phish-liepin.com/job/19600016.shtml") is None
    assert resolve_liepin_card_identity("19600017", "https://user:pass@www.liepin.com/job/19600017.shtml") is None
    assert resolve_liepin_card_identity("0", "#") is None
    assert resolve_liepin_card_identity("ad_banner", "javascript:void(0)") is None

    # 3. End-to-end LiepinNativeChromeConnector.list_batch skips dirty/foreign cards without crashing batch
    conn = LiepinNativeChromeConnector(
        "http://127.0.0.1:9223",
        list_delay_range=(0.0, 0.0),
        scroll_step_delay_range=(0.0, 0.0),
        risk_confirm_delay=0.0,
    )
    conn._navigate_tab = lambda *_a, **_kw: True  # type: ignore[method-assign]
    conn._progressive_scroll = lambda *_a, **_kw: None  # type: ignore[method-assign]
    conn._liepin_safety = lambda *_a, **_kw: ""  # type: ignore[method-assign]
    conn._read_tab = lambda *_a, **_kw: {  # type: ignore[method-assign]
        "status": "ok",
        "cards": [
            {"stable_job_id": "", "url": "/a/19600021.shtml", "title": "Python开发", "company": "虚构甲", "city": "广州", "salary": "1-2万"},
            {"stable_job_id": "19600022", "url": "javascript:void(0)", "title": "Python架构", "company": "虚构乙", "city": "广州", "salary": "2-3万"},
            {"stable_job_id": "19600023", "url": "https://evil.test/job/19600023.shtml", "title": "外域钓鱼", "company": "坏域", "city": "广州", "salary": "1-2万"},
            {"stable_job_id": "0", "url": "#", "title": "脏卡片", "company": "坏卡", "city": "广州", "salary": ""},
        ],
    }
    cards = conn.list_batch(1, {"cities": ["广州"], "keywords": ["Python"]})
    assert [(c.stable_job_id, c.url) for c in cards] == [
        ("19600021", "https://www.liepin.com/a/19600021.shtml"),
        ("19600022", "https://www.liepin.com/job/19600022.shtml"),
    ]

    # 4. build_liepin_search_url rejects illegal page & non-string filter values
    for bad_page in (0, -1, True):
        with pytest.raises(ValueError, match="INVALID_LIEPIN_PAGE"):
            build_liepin_search_url("Python", "050020", page=bad_page)
    for bad_filter in ({"eduLevel": 40}, {"sortType": ["2"]}, {"workYearCode": True}):
        with pytest.raises(ValueError, match="INVALID_LIEPIN_FILTER_VALUE"):
            build_liepin_search_url("Python", "050020", page=1, filters=bad_filter)


# ---------------------------------------------------------------------------
# P1-12: 51job dirty jobId skip, stepped pacing thresholds (30/80), last-page narrowing
# ---------------------------------------------------------------------------


def test_job51_dirty_jobid_stepped_pacing_and_dynamic_last_page_narrowing() -> None:
    # 1. Dirty jobId ('0', 'ad_1', '-10') skipped unless jobHref provides valid positive int
    assert parse_job51_item({"jobId": "0", "jobName": "推广位", "jobHref": ""}) is None
    assert parse_job51_item({"jobId": "ad_1", "jobName": "广告卡片", "jobHref": "https://ad.example.test/promo"}) is None
    assert parse_job51_item({"jobId": "-5", "jobName": "负ID", "jobHref": ""}) is None
    recovered = parse_job51_item(
        {
            "jobId": "ad_9",
            "jobName": "Python后端工程师",
            "fullCompanyName": "虚构前程科技",
            "jobAreaString": "广州·天河区",
            "jobHref": "https://jobs.51job.com/guangzhou/15400088.html?s=sou",
        }
    )
    assert recovered is not None
    assert recovered.stable_job_id == "15400088"
    assert recovered.url == "https://jobs.51job.com/all/15400088.html"

    # 2. Stepped pacing thresholds at 30 and 80 API requests
    conn = Job51NativeChromeConnector("http://127.0.0.1:9223", warmup_seconds=0.0)
    conn._total_api_requests = 0
    assert conn._current_pacing_tier() == ((2.0, 3.0), (20.0, 45.0), 30)
    conn._total_api_requests = 29
    assert conn._current_pacing_tier() == ((2.0, 3.0), (20.0, 45.0), 30)
    conn._total_api_requests = 30
    assert conn._current_pacing_tier() == ((3.0, 5.0), (40.0, 80.0), 20)
    conn._total_api_requests = 79
    assert conn._current_pacing_tier() == ((3.0, 5.0), (40.0, 80.0), 20)
    conn._total_api_requests = 80
    assert conn._current_pacing_tier() == ((5.0, 8.0), (90.0, 180.0), 12)

    # 3. Dynamic last-page narrowing prevents out-of-range API calls
    narrow = Job51NativeChromeConnector(
        "http://127.0.0.1:9223",
        warmup_seconds=0.0,
        base_delay_range=(0.0, 0.0),
        cluster_pause_range=(0.0, 0.0),
    )
    narrow._host_combo = ("030200", "Python")
    narrow._known_last_page = 2
    fetch_calls: list[int] = []
    narrow._read_tab = lambda *_a, **_kw: fetch_calls.append(1)  # type: ignore[method-assign]
    assert narrow.list_batch(3, {"cities": ["广州"], "keywords": ["Python"]}) == []
    assert narrow.list_state == "confirmed_end"
    assert fetch_calls == []


# ---------------------------------------------------------------------------
# P1-13 & P1-10: PreparationService.promote refresh COALESCE, company completion,
#                detail_city backfill, and synthetic detail_url backfill
# ---------------------------------------------------------------------------


def test_preparation_promote_refresh_coalesce_company_completion_detail_city_and_url(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    prep = PreparationService(repo.path)

    # 1. Refresh salary/city update: non-empty new value overwrites; empty new value preserves old value!
    t1 = repo.create_task("local-basic", search(), settings(refresh_existing_jobs=True, refresh_encounter_interval=3))
    e1, a1 = _queued_attempt(repo, t1, "b1", card(stable_job_id="job-sal", city="广州", salary="15-20K", company=""))
    jd_with_company = (
        "岗位职责\n"
        "1. 在虚构云帆科技有限公司负责 Python 后端服务与自动化测试。\n"
        "2. 负责 SQLite 数据一致性与接口性能优化。\n"
        "岗位要求\n"
        "1. 熟悉 FastAPI、SQLite，认同虚构云帆科技有限公司工程文化。"
    )
    repo.store_attempt_raw(a1, jd_with_company, "2026-12-27T10:00:00+08:00")
    p1 = prep.promote(a1)
    repo.set_status(t1, "completed")

    # Refresh 1: salary changes 15-20K -> 18-25K, city changes 广州 -> 深圳, company completes "" -> "虚构云帆科技有限公司"
    # Same JD text -> MUST NOT raise PREPARATION_CACHE_CONFLICT!
    t2 = repo.create_task("local-basic", search(), settings(refresh_existing_jobs=True, refresh_encounter_interval=3))
    b2 = repo.reserve_batch(t2, "b2", 60)
    with transaction(repo.path) as cx:
        cx.execute("UPDATE staged_jobs SET encounter_count=3 WHERE stable_job_id='job-sal'")
    e2 = repo.stage_card(
        b2,
        card(stable_job_id="job-sal", city="深圳", salary="18-25K", company="虚构云帆科技有限公司"),
        {**search(), "cities": ["深圳"]},
    )
    repo.finish_batch(b2)
    a2 = repo.reserve_detail(t2, e2["encounter_id"], e2["token"], 150)
    repo.store_attempt_raw(a2, jd_with_company, "2026-12-27T11:00:00+08:00")
    p2 = prep.promote(a2)
    assert p2 == p1
    repo.set_status(t2, "completed")

    with connect(repo.path) as cx:
        j = cx.execute("SELECT id, city, salary, company FROM jobs WHERE stable_job_id='job-sal'").fetchone()
        assert (j["city"], j["salary"], j["company"]) == ("深圳", "18-25K", "虚构云帆科技有限公司")
        job_id = int(j["id"])

    # Refresh 2: empty new city & empty new salary preserve existing "深圳" & "18-25K", and company update still succeeds!
    t3 = repo.create_task("local-basic", search(), settings(refresh_existing_jobs=True, refresh_encounter_interval=3))
    b3 = repo.reserve_batch(t3, "b3", 60)
    with transaction(repo.path) as cx:
        cx.execute("UPDATE staged_jobs SET encounter_count=6 WHERE stable_job_id='job-sal'")
    e3 = repo.stage_card(
        b3,
        card(stable_job_id="job-sal", city="", salary="", company="虚构星海科技有限公司"),
        search(),
    )
    repo.finish_batch(b3)
    a3 = repo.reserve_detail(t3, e3["encounter_id"], e3["token"], 150)
    repo.store_attempt_raw(a3, jd_with_company, "2026-12-27T12:00:00+08:00")
    assert prep.promote(a3) == p1
    repo.set_status(t3, "completed")

    with connect(repo.path) as cx:
        j2 = cx.execute("SELECT city, salary, company FROM jobs WHERE id=?", (job_id,)).fetchone()
        assert (j2["city"], j2["salary"], j2["company"]) == ("深圳", "18-25K", "虚构星海科技有限公司")

    # Actual cache tampering MUST still fail closed with PREPARATION_CACHE_CONFLICT!
    tampered = '{"title":"篡改","city":"","salary":"","experience":"","education":"","completeness":"limited","duties":[],"requirements":[],"benefits":[],"evidence":[]}'
    with transaction(repo.path) as cx:
        cx.execute(
            "UPDATE shared_jd_preparations SET payload_json=?, payload_sha256=? WHERE id=?",
            (tampered, sha256_text(tampered), p1),
        )
    with pytest.raises(PreparationFailure, match="PREPARATION_CACHE_CONFLICT"):
        prep.rebuild_current(job_id)

    # 2. Zhilian detail_city persisted to BOTH jobs.city and payload.city + synthetic detail_url backfilled safely
    req_zl = CreateTaskRequest(platform="zhilian", search={"cities": ["北京"], "keywords": ["Python"]})
    tz = repo.create_task("local-basic", req_zl.search.model_dump(mode="json"), req_zl.settings.model_dump(mode="json"), platform="zhilian")
    bz = repo.reserve_batch(tz, "北京:Python:1:attempt-1", 60)
    syn_id = "zl" + "a1b2c3d4e5f60718"
    ez = repo.stage_card(
        bz,
        {
            "stable_job_id": syn_id,
            "url": f"https://www.zhaopin.com/jobdetail/{syn_id}.htm",
            "title": "Python 后端开发",
            "company": "虚构智联城科",
            "city": "",  # Missing on list card!
            "salary": "1.5-2万",
            "experience": "3-5年",
            "education": "本科",
            "employment_type": "unknown",
        },
        req_zl.search.model_dump(mode="json"),
    )
    repo.finish_batch(bz)
    az = repo.reserve_detail(tz, ez["encounter_id"], ez["token"], 150)
    repo.store_attempt_raw(az, valid_detail(), "2026-12-27T12:30:00+08:00")
    prep.promote(
        az,
        detail_city="北京-海淀区",
        detail_url="https://www.zhaopin.com/jobdetail/CC888888J40001.htm?refcode=4019",
    )
    with connect(repo.path) as cx:
        row = cx.execute("SELECT id, city, normalized_url FROM jobs WHERE platform='zhilian' AND stable_job_id=?", (syn_id,)).fetchone()
        assert row["city"] == "北京"
        assert row["normalized_url"] == "https://www.zhaopin.com/jobdetail/CC888888J40001.htm"
    detail_view = repo.job_detail(int(row["id"]))
    assert detail_view["city"] == "北京"


# ---------------------------------------------------------------------------
# P1-14: Versioned tech titles & yuan salary range (<500 / per-unit)
# ---------------------------------------------------------------------------


def test_title_version_numbers_and_salary_yuan_bounds_and_per_unit_exclusions() -> None:
    # Versioned tech titles pass when root is >= 3 pure ASCII letters
    assert is_title_relevant_to_keyword("Python3 后端开发工程师", "Python 后端工程师") is True
    assert is_title_relevant_to_keyword("Vue3 前端开发", "Vue 开发") is True
    assert is_title_relevant_to_keyword("React18 高级前端", "React 工程师") is True
    assert is_title_relevant_to_keyword("Java17 研发工程师", "Java 工程师") is True
    # False-positive guards remain intact
    assert is_title_relevant_to_keyword("JavaScript 前端开发", "Java 工程师") is False
    assert is_title_relevant_to_keyword("Pythonic 文化顾问", "Python 工程师") is False
    assert is_title_relevant_to_keyword("Golang 后端工程师", "Go 工程师") is False
    assert is_title_relevant_to_keyword("Retail 门店运营", "AI 工程师") is False

    # Yuan range < 500 and per-unit salaries must be marked reliable=False and conservatively retained
    for text in ("150-200元", "200-300元/次", "600-800元/单", "500-900元/班", "100-150元/趟", "80-120元/件", "按次计费300元"):
        parsed = parse_salary(text)
        assert parsed.reliable is False, text
        assert salary_matches_range(text, min_k=10, max_k=30) is True, text

    # Realistic monthly yuan range >= 500 still parses reliably
    ok_yuan = parse_salary("6000-8000元")
    assert ok_yuan.reliable is True
    assert ok_yuan.minimum_k == pytest.approx(6.0)
    assert ok_yuan.maximum_k == pytest.approx(8.0)


# ---------------------------------------------------------------------------
# Cross-page duplicate deduplication & counts consistency within one task
# ---------------------------------------------------------------------------


def test_cross_page_duplicate_cards_within_same_task_dedup_and_count_consistency(tmp_path: Path) -> None:
    repo = repository(tmp_path)

    class _CrossPageDupConnector(InMemoryFixtureConnector):
        def list_batch(self, batch_number: int, _search: dict):
            if batch_number == 1:
                self.list_state = "advanced"
                return [
                    Card.model_validate(card("dup-job-1")),
                    Card.model_validate(card("dup-job-2")),
                ]
            self.list_state = "confirmed_end"
            # Page 2 repeats dup-job-1 and adds fresh dup-job-3
            return [
                Card.model_validate(card("dup-job-1")),
                Card.model_validate(card("dup-job-3")),
            ]

        def detail(self, _job_id: str):
            return Detail(raw_text=valid_detail(), acquired_at="2026-12-27T10:00:00+08:00")

    tid = repo.create_task("local-basic", search(), settings(max_batches_per_combo=2))
    res = CollectionRunner(repo, PreparationService(repo.path), _CrossPageDupConnector).run(tid)
    assert res["status"] == "completed"
    # Same-task duplicate card is deduplicated in stage_card: 3 unique encounters scanned & promoted, 0 double-promotions!
    assert res["counts"]["batches"] == 2
    assert res["counts"]["scanned"] == 3
    assert res["counts"]["duplicates"] == 0
    assert res["counts"]["detail_success"] == 3
    assert res["counts"]["qualified_new"] == 3
    with connect(repo.path) as cx:
        assert cx.execute("SELECT count(*) FROM jobs").fetchone()[0] == 3
        assert cx.execute("SELECT encounter_count FROM staged_jobs WHERE stable_job_id='dup-job-1'").fetchone()[0] == 1


# ---------------------------------------------------------------------------
# P1-16 (Plan B): Zombie batch cleanup on list_batch interruption +
#                 temporary_raw_text=NULL cleanup on post-raw pause/stop/exception
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["not_running", "safety", "stopped"])
def test_list_batch_interruption_finishes_reserved_batch_without_zombie(tmp_path: Path, mode: str) -> None:
    repo = repository(tmp_path)
    tid = repo.create_task("local-basic", search(), settings(max_batches_per_combo=1))

    class _InterruptListConnector(InMemoryFixtureConnector):
        paces_requests = True

        def list_batch(self, _batch_number: int, _search: dict):
            if mode == "not_running":
                repo.set_status(tid, "paused", "user_paused")
                return [Card.model_validate(card("late-card"))]
            if mode == "safety":
                raise SafetySignal("captcha")
            raise CollectionStopped("COLLECTION_STOPPED")

    CollectionRunner(repo, PreparationService(repo.path), _InterruptListConnector).run(tid)
    with connect(repo.path) as cx:
        rows = cx.execute("SELECT status, error, finished_at FROM collection_batches WHERE task_id=?", (tid,)).fetchall()
    assert len(rows) == 1
    assert rows[0]["status"] == "failed"
    assert rows[0]["finished_at"] is not None
    if mode == "safety":
        assert rows[0]["error"] == "safety_captcha"
    else:
        assert rows[0]["error"] == "collection_stopped"


def test_pause_after_store_attempt_raw_clears_unredacted_raw_text_and_remains_resumable(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    tid = repo.create_task("local-basic", search(), settings(max_batches_per_combo=1))
    secret_raw = (
        "岗位职责\n"
        "1. 联系人张三 13812345678，微信 wxid_secret_999，负责核心后端开发。\n"
        "岗位要求\n"
        "1. 熟悉 Python、FastAPI 与 SQLite 事务设计。"
    )

    class _PauseAfterRawConnector(InMemoryFixtureConnector):
        paces_requests = True

        def list_batch(self, _batch_number: int, _search: dict):
            self.list_state = "confirmed_end"
            return [Card.model_validate(card("raw-pause-1"))]

        def detail(self, _job_id: str):
            return Detail(raw_text=secret_raw, acquired_at="2026-12-27T10:00:00+08:00")

    orig_store = repo.store_attempt_raw

    def pause_immediately_after_store(attempt_id: int, raw: str, acquired_at: str) -> None:
        orig_store(attempt_id, raw, acquired_at)
        repo.set_status(tid, "paused", "user_paused")

    repo.store_attempt_raw = pause_immediately_after_store  # type: ignore[method-assign]
    paused = CollectionRunner(repo, PreparationService(repo.path), _PauseAfterRawConnector).run(tid)
    assert paused["status"] == "paused"

    with connect(repo.path) as cx:
        attempt = cx.execute(
            "SELECT status, temporary_raw_text, temporary_raw_sha256 FROM collection_detail_attempts WHERE task_id=?",
            (tid,),
        ).fetchone()
    assert attempt["status"] == "reserved"
    assert attempt["temporary_raw_text"] is None
    assert attempt["temporary_raw_sha256"] is None
    assert len(repo.due_encounters(tid)) == 1


# ---------------------------------------------------------------------------
# Four-platform read-only isolation: active BOSS send_task never blocks
# Liepin / 51job / Zhilian, and non-BOSS never writes job_chat_bindings
# ---------------------------------------------------------------------------


def test_four_platform_isolation_active_boss_send_does_not_block_non_boss_and_zero_chat_bindings(tmp_path: Path) -> None:
    import threading
    db_path, _jobs, items = sending_database(tmp_path, job_count=1)
    send_repo = SendRepository(db_path)
    # Create an active BOSS send task ('approved') via SendService
    send_svc = SendService(
        send_repo,
        SimpleNamespace(verify_artifact=lambda *_: None, verify_page=lambda path, _digest: path),
        SimpleNamespace(perform=lambda *_args: {"ok": True}),
        threading.Lock(),
        adapter_mode="fixture",
    )
    send_svc.approve("batch-iso-1", [{**items[0], "send_images": False}])

    col_repo = CollectionRepository(db_path)
    svc = CollectionService(col_repo, PreparationService(db_path))
    svc.send_repository = send_repo

    # BOSS create is blocked by active BOSS send task
    with pytest.raises(CollectionExecutionActive, match="SEND_ACTIVE"):
        svc.create(CreateTaskRequest(platform="boss"))

    # Liepin / 51job / Zhilian create AND run succeed completely unimpeded and write ZERO job_chat_bindings!
    for plat, city in (("liepin", "广州"), ("51job", "广州"), ("zhilian", "北京")):
        created = svc.create(CreateTaskRequest(platform=plat, search={"cities": [city], "keywords": ["Python"]}))
        finished = svc.run(created["id"])
        assert finished["status"] == "completed", (plat, finished["stop_reason"])
        assert finished["counts"]["detail_success"] >= 1

    with connect(db_path) as cx:
        assert cx.execute("SELECT count(*) FROM job_chat_bindings").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# r3 blocker fix: RedactionFailure PII zero-retention in CollectionRunner
# ---------------------------------------------------------------------------


def test_runner_redaction_failure_privacy_remains_clears_temporary_raw_text(tmp_path: Path, monkeypatch) -> None:
    from backend.preparation.redaction import RedactionFailure

    repo = repository(tmp_path)
    tid = repo.create_task("local-basic", search(), settings(max_batches_per_combo=1))
    pii_raw = (
        "岗位职责\n"
        "1. 负责后端 API 研发，请直接联系 13812345678 或 hr@secret.test。\n"
        "岗位要求\n"
        "1. 熟悉 Python、FastAPI 与 SQLite 事务模型。"
    )

    class _PiiConnector(InMemoryFixtureConnector):
        paces_requests = True

        def list_batch(self, _batch_number: int, _search: dict):
            self.list_state = "confirmed_end"
            return [Card.model_validate(card("pii-remains-1"))]

        def detail(self, _job_id: str):
            return Detail(raw_text=pii_raw, acquired_at="2026-12-27T13:00:00+08:00")

    prep = PreparationService(repo.path)
    monkeypatch.setattr(prep, "promote", lambda *_a, **_kw: (_ for _ in ()).throw(RedactionFailure("PRIVACY_REMAINS")))

    finished = CollectionRunner(repo, prep, _PiiConnector).run(tid)
    assert finished["status"] == "completed"
    assert finished["counts"]["detail_failed"] == 1
    with connect(repo.path) as cx:
        row = cx.execute(
            "SELECT status, error, temporary_raw_text, temporary_raw_sha256 FROM collection_detail_attempts WHERE task_id=?",
            (tid,),
        ).fetchone()
    assert row["status"] == "failed"
    assert row["error"] == "PRIVACY_REMAINS"
    assert row["temporary_raw_text"] is None
    assert row["temporary_raw_sha256"] is None


def test_runner_redaction_retention_failed_with_pii_clears_temporary_raw_text(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    tid = repo.create_task("local-basic", search(), settings(max_batches_per_combo=1))
    # Heavy PII short text triggers REDACTION_RETENTION_FAILED during real PreparationService.promote()
    pii_short_raw = "联系方式：13812345678，简历投递 hr@secret.test，办公地点：北京市海淀区中关村大街1号"

    class _PiiRetentionConnector(InMemoryFixtureConnector):
        paces_requests = True

        def list_batch(self, _batch_number: int, _search: dict):
            self.list_state = "confirmed_end"
            return [Card.model_validate(card("pii-retention-1"))]

        def detail(self, _job_id: str):
            return Detail(raw_text=pii_short_raw, acquired_at="2026-12-27T13:05:00+08:00")

    finished = CollectionRunner(repo, PreparationService(repo.path), _PiiRetentionConnector).run(tid)
    assert finished["status"] == "completed"
    assert finished["counts"]["detail_failed"] == 1
    with connect(repo.path) as cx:
        row = cx.execute(
            "SELECT status, error, temporary_raw_text, temporary_raw_sha256 FROM collection_detail_attempts WHERE task_id=?",
            (tid,),
        ).fetchone()
    assert row["status"] == "failed"
    assert row["error"] == "REDACTION_RETENTION_FAILED"
    assert row["temporary_raw_text"] is None
    assert row["temporary_raw_sha256"] is None
