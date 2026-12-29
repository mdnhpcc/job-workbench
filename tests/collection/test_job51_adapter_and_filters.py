"""Offline unit tests for 51job adapter, 160-city hot-first dictionary, cross-platform Chinese salary, title filter, HTML JD cleanup, identity, Bug #6, IPC +2s buffer, and 3-platform cooldown isolation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import time

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.collection.adapters import Job51CollectionAdapter, default_registry
from backend.collection.connectors.job51 import build_job51_search_api_path
from backend.collection.connectors.native_cdp import IPC_TIMEOUT_BUFFER_SECONDS, NativeChromeConnector
from backend.collection.filters import (
    extract_keyword_roots,
    is_daily_or_hourly_salary,
    is_title_relevant_to_keyword,
    parse_salary,
    prefilter,
    salary_matches_range,
)
from backend.collection.identity import extract_job51_job_id, normalize_job_url, stable_job_id
from backend.collection.job51_cities import (
    UnknownJob51City,
    job51_city_code,
    job51_city_codes,
    normalize_job51_city_name,
)
from backend.collection.job51_filters import (
    JOB51_FILTER_OPTIONS,
    JOB51_FILTER_ORDER,
    job51_filter_schema,
    validate_job51_filters,
)
from backend.collection.repository import _redact_description
from backend.collection.schemas import CreateTaskRequest
from backend.preparation.extractor import clean_html_to_text, extract
from backend.settings.risk_cooldown import RiskCooldownStore

SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")


def _headers(client: TestClient) -> dict[str, str]:
    token = client.get("/api/session").json()["session_token"]
    return {"X-Session-Token": token}


def test_job51_160_city_dictionary_hot_first_leading_zeros_and_fail_closed() -> None:
    codes = job51_city_codes()
    assert len(codes) == 160
    assert len(set(codes.values())) == 160
    assert "全国" not in codes

    # Top 8 must be hot tier-1 / new-tier-1 cities for SearchForm default display
    top8 = list(codes.keys())[:8]
    assert top8 == ["北京", "上海", "广州", "深圳", "杭州", "成都", "武汉", "南京"]

    for name, code in codes.items():
        assert isinstance(name, str) and name.strip() == name
        assert isinstance(code, str) and len(code) == 6 and code.isdigit()

    # Verified leading-zero codes including 51job-specific county-level cities (昆山 / 常熟)
    assert job51_city_code("北京") == "010000"
    assert job51_city_code("上海") == "020000"
    assert job51_city_code("广州") == "030200"
    assert job51_city_code("深圳") == "040000"
    assert job51_city_code("杭州") == "080200"
    assert job51_city_code("昆山") == "070600"
    assert job51_city_code("常熟") == "070700"
    assert job51_city_code(" 昆山市 ") == "070600"
    assert normalize_job51_city_name("广州市") == "广州"

    for unknown in ("", "   ", "全国", "火星", "未知城市"):
        with pytest.raises(UnknownJob51City):
            job51_city_code(unknown)


def test_job51_adapter_contract_defaults_limits_and_bug6_city_routing(tmp_path: Path, monkeypatch) -> None:
    registry = default_registry()
    assert set(registry.platforms()) == {"boss", "liepin", "51job", "zhilian"}

    adapter = registry.get("51job")
    assert isinstance(adapter, Job51CollectionAdapter)
    assert adapter.display_name == "前程无忧"
    assert adapter.pagination_mode == "direct_page"
    assert adapter.capabilities == {
        "can_open_source_url": True,
        "can_send_via_connector": False,
        "can_monitor_chat": False,
    }
    defaults = adapter.default_settings()
    assert defaults["max_batches_per_combo"] == 3
    assert defaults["delay_multiplier"] == 1.0
    assert defaults["daily_list_limit"] == 20
    assert defaults["daily_detail_limit"] == 120
    assert defaults["filter_irrelevant_titles"] is False
    assert adapter.settings_limits()["max_batches_per_combo"] == {"min": 1, "max": 10}
    assert adapter.settings_limits()["daily_list_limit"] == {"min": 1, "max": 50}
    assert adapter.settings_limits()["daily_detail_limit"] == {"min": 1, "max": 500}

    # Bug #6: 51job-only cities (昆山 / 常熟) must be accepted by CreateTaskRequest without hitting BOSS city table
    req_ks = CreateTaskRequest(platform="51job", search={"cities": ["昆山"], "keywords": ["Python后端工程师"]})
    assert req_ks.platform == "51job"
    assert req_ks.search.cities == ["昆山"]
    assert req_ks.settings.max_batches_per_combo == 3
    assert req_ks.settings.daily_list_limit == 20
    assert req_ks.settings.daily_detail_limit == 120
    assert req_ks.settings.filter_irrelevant_titles is False

    req_cs = CreateTaskRequest(
        platform="51job",
        search={"cities": ["常熟市"], "keywords": ["Python"]},
        settings={"filter_irrelevant_titles": True},
    )
    assert req_cs.search.cities == ["常熟"]
    assert req_cs.settings.filter_irrelevant_titles is True

    # Reject unknown city, out-of-range limits, and liepin_filters on 51job
    with pytest.raises(ValueError):
        CreateTaskRequest(platform="51job", search={"cities": ["全国"], "keywords": ["Python"]})
    with pytest.raises(ValueError, match="LIEPIN_FILTERS_ONLY_FOR_LIEPIN"):
        CreateTaskRequest(
            platform="51job",
            search={"cities": ["广州"], "keywords": ["Python"], "liepin_filters": {"salaryCode": "3"}},
        )
    with pytest.raises(ValueError, match="51JOB_DAILY_LIST_LIMIT_OUT_OF_RANGE"):
        CreateTaskRequest(platform="51job", settings={"daily_list_limit": 51})
    with pytest.raises(ValueError, match="51JOB_DAILY_DETAIL_LIMIT_OUT_OF_RANGE"):
        CreateTaskRequest(platform="51job", settings={"daily_detail_limit": 501})

    # HTTP route test for Bug #6 & /api/collection/config
    rt = tmp_path / "rt-bug6"
    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(tmp_path))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(rt))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "fixture")
    with TestClient(app) as client:
        hdrs = _headers(client)
        cfg = client.get("/api/collection/config").json()
        assert "51job" in cfg["platforms"]
        assert len(cfg["platforms"]["51job"]["cities"]) == 160
        assert list(cfg["platforms"]["51job"]["cities"].keys())[:4] == ["北京", "上海", "广州", "深圳"]
        assert cfg["platforms"]["51job"]["defaults"]["filter_irrelevant_titles"] is False
        assert cfg["platforms"]["51job"]["capabilities"]["can_send_via_connector"] is False

        ok_resp = client.post(
            "/api/collection/tasks",
            headers=hdrs,
            json={"platform": "51job", "search": {"cities": ["昆山"], "keywords": ["Python"]}},
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["platform"] == "51job"
        assert ok_resp.json()["search"]["cities"] == ["昆山"]
        assert ok_resp.json()["settings"]["filter_irrelevant_titles"] is False

        cur = client.get("/api/collection/tasks/current?platform=51job")
        assert cur.status_code == 200 and cur.json()["platform"] == "51job"

        bad_city = client.post(
            "/api/collection/tasks",
            headers=hdrs,
            json={"platform": "51job", "search": {"cities": ["未知城"], "keywords": ["Python"]}},
        )
        assert bad_city.status_code == 422

    # Separate isolated runtime confirms explicit filter_irrelevant_titles=True is still accepted via HTTP
    rt_explicit = tmp_path / "rt-bug6-explicit"
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(rt_explicit))
    with TestClient(app) as client:
        hdrs = _headers(client)
        explicit_on_resp = client.post(
            "/api/collection/tasks",
            headers=hdrs,
            json={
                "platform": "51job",
                "search": {"cities": ["昆山"], "keywords": ["Python"]},
                "settings": {"filter_irrelevant_titles": True},
            },
        )
        assert explicit_on_resp.status_code == 200
        assert explicit_on_resp.json()["settings"]["filter_irrelevant_titles"] is True


def test_cross_platform_chinese_salary_parsing_and_weekly_exclusion() -> None:
    # Full Chinese monthly formats
    cases = [
        ("8千-1.2万", (8.0, 12.0)),
        ("8千-1.2W", (8.0, 12.0)),
        ("8千-1.2w·13薪", (8.0, 12.0)),
        ("1-2万", (10.0, 20.0)),
        ("1.5-2万·13薪", (15.0, 20.0)),
        ("1.5-2.5W", (15.0, 25.0)),
        ("6-8千", (6.0, 8.0)),
        ("6千-8千", (6.0, 8.0)),
        ("6000-8000元/月", (6.0, 8.0)),
        ("6000-8000元", (6.0, 8.0)),
        ("6000-8000/月", (6.0, 8.0)),
        ("8000-1.2万", (8.0, 12.0)),
        ("8000元-1.2万", (8.0, 12.0)),
        ("8K-1.5万", (8.0, 15.0)),
        ("8千-12000元", (8.0, 12.0)),
        ("1.5万元-2万元/月", (15.0, 20.0)),
        ("8千", (8.0, 8.0)),
        ("6000元/月", (6.0, 6.0)),
        ("2W", (20.0, 20.0)),
        ("12–20K·13薪", (12.0, 20.0)),
    ]
    for text, (exp_min, exp_max) in cases:
        parsed = parse_salary(text)
        assert parsed.reliable is True, f"expected reliable for {text}"
        assert parsed.unit == "month", f"expected month for {text}"
        assert (parsed.minimum_k, parsed.maximum_k) == (exp_min, exp_max), f"mismatch for {text}: {parsed}"

    assert salary_matches_range("8千-1.2万", min_k=8, max_k=12) is True
    assert salary_matches_range("6000-8000元/月", min_k=8, max_k=12) is False
    assert salary_matches_range("1.5-2.5W", min_k=8, max_k=12) is False

    # Weekly pay detected as non-monthly in both parse_salary and is_daily_or_hourly_salary
    for weekly in ("1500元/周", "1500元／周", "每周1500", "周薪1500", "按周结算"):
        assert parse_salary(weekly).reliable is False
        assert is_daily_or_hourly_salary(weekly) is True

    # Annual / daily / hourly / negotiable remain non-monthly (retained by salary_matches_range)
    for non_monthly in ("25-38万/年", "25-35万年薪", "300元/天", "80元/小时", "面议", "10万以下"):
        assert parse_salary(non_monthly).reliable is False
        assert salary_matches_range(non_monthly, min_k=10, max_k=15) is True


def test_job51_title_keyword_relevance_filter_and_prefilter() -> None:
    # Stripping generic terms (longest first)
    assert extract_keyword_roots("高级Python后端工程师") == ["Python后端"]
    assert extract_keyword_roots("Python 后端工程师") == ["Python", "后端"]
    assert extract_keyword_roots("资深数据分析师") == ["数据分析"]
    assert extract_keyword_roots("主管工程师") == []
    assert extract_keyword_roots("高级项目经理") == []

    # Empty roots (all-generic keyword) -> pass through
    assert is_title_relevant_to_keyword("机械结构工程师", "高级工程师") is True
    assert is_title_relevant_to_keyword("销售代表", "副总经理") is True

    # ASCII word boundary matching (case-insensitive)
    assert is_title_relevant_to_keyword("高级Go后端开发", "Go工程师") is True
    assert is_title_relevant_to_keyword("Golang开发工程师", "Go工程师") is False
    assert is_title_relevant_to_keyword("Django后端开发", "Go工程师") is False
    assert is_title_relevant_to_keyword("AI Agent应用工程师", "AI工程师") is True
    assert is_title_relevant_to_keyword("Retail销售专员", "AI工程师") is False
    assert is_title_relevant_to_keyword("python 后端研发", "Python 工程师") is True

    # Chinese root matching with whitespace stripped from title
    assert is_title_relevant_to_keyword("高 级 数 据 分 析 岗", "数据分析师") is True
    assert is_title_relevant_to_keyword("机械结构工程师", "后端工程师") is False

    # Prefilter integration
    card = {"title": "机械结构工程师", "company": "虚构精密制造", "city": "广州", "salary": "1-1.5万"}
    ok_on, reason_on = prefilter(card, {"cities": ["广州"], "keywords": ["Python 后端工程师"]}, filter_irrelevant_titles=True)
    assert ok_on is False and reason_on == "irrelevant_title_rejected"

    ok_off, _ = prefilter(card, {"cities": ["广州"], "keywords": ["Python 后端工程师"]}, filter_irrelevant_titles=False)
    assert ok_off is True


def test_html_jd_extraction_newlines_entities_and_watermark_cleanup() -> None:
    raw_html = (
        "<p>岗位职责：</p>"
        "<p>1. 负责核心后端&amp;API系统研发<br/>"
        "2. 维护高可靠 Python&nbsp;3.12 服务，熟悉 &quot;FastAPI&quot; 与 &lt;SQLite&gt; 框架</p>"
        "<p>任职要求：</p>"
        "<ul><li>本科及以上学历，熟悉 SQLite</li><li>良好工程与测试意识</li></ul>"
        "<div>来自前程无忧</div>"
        "<div>（来自智联招聘）</div>"
        "<p>来自51job</p>"
    )
    cleaned = clean_html_to_text(raw_html)
    assert "\n" in cleaned
    assert "&amp;" not in cleaned and "&nbsp;" not in cleaned and "\xa0" not in cleaned and "&quot;" not in cleaned
    assert "核心后端&API系统研发" in cleaned
    assert '"FastAPI"' in cleaned
    assert "<SQLite>" in cleaned
    for wm in ("来自前程无忧", "来自智联招聘", "来自51job"):
        assert wm not in cleaned

    parsed = extract(raw_html, {"title": "Python后端工程师", "city": "广州", "salary": "1-2万", "experience": "3-5年", "education": "本科"})
    assert len(parsed["duties"]) == 2
    assert "核心后端&API系统研发" in parsed["duties"][0]
    assert 'Python 3.12 服务，熟悉 "FastAPI"' in parsed["duties"][1]
    assert len(parsed["requirements"]) == 2
    assert parsed["completeness"] == "sufficient"

    # Shared _redact_description preserves newlines, decoded entities, and removes watermarks
    redacted = _redact_description(raw_html, "虚构前程数科")
    assert "\n" in redacted
    assert "核心后端&API系统研发" in redacted
    assert '"FastAPI"' in redacted
    assert "来自前程无忧" not in redacted
    assert "来自51job" not in redacted


def test_job51_url_normalization_and_identity() -> None:
    canonical = "https://jobs.51job.com/all/154321098.html"
    variants = [
        "https://jobs.51job.com/guangzhou-thq/154321098.html?s=sou_sou_soulb&t=0",
        "https://jobs.51job.com/all/154321098.html#top",
        "https://we.51job.com/pc/job/154321098.html",
        "https://we.51job.com/pc/detail?jobId=154321098",
        "http://127.0.0.1:8765/guangzhou/154321098.html",
        "/guangzhou/154321098.html",
    ]
    for raw in variants:
        assert extract_job51_job_id(raw) == "154321098"
        norm = normalize_job_url("51job", raw)
        assert norm == canonical
        assert stable_job_id(norm) == "154321098"

    adapter = Job51CollectionAdapter()
    for bad in (
        "https://jobs.51job.com/all/0.html",
        "https://jobs.51job.com/all/abc.html",
        "https://evil.test/all/154321098.html",
        "https://user:pass@jobs.51job.com/all/154321098.html",
        "javascript:alert(1)",
    ):
        with pytest.raises(ValueError, match="INVALID_JOB51_JOB_URL"):
            adapter.normalize_url(bad)


def test_ipc_timeout_buffer_adds_two_seconds_over_inner_timeout(monkeypatch) -> None:
    assert IPC_TIMEOUT_BUFFER_SECONDS == 2.0
    conn = NativeChromeConnector("http://127.0.0.1:9223", site_profile="51job")
    conn._closed = False
    fake_now = {"t": 100.0}
    monkeypatch.setattr("backend.collection.connectors.native_cdp.time.monotonic", lambda: fake_now["t"])
    conn._send = lambda op, params: 1
    conn._process = type("P", (), {"poll": lambda self: None})()

    # Simulate inner timeout_ms=500ms, caller deadline=100.5s: outer IPC must NOT timeout at 101.0s (within +2.0s buffer)
    def fake_get(timeout=0.05):
        fake_now["t"] += 0.5
        if fake_now["t"] <= 102.0:
            raise __import__("queue").Empty()
        return {"id": 1, "error": "CDP_TIMEOUT"}

    conn._responses.get = fake_get
    with pytest.raises(RuntimeError, match="CDP_TIMEOUT"):
        conn._exchange("evaluate", {"script": "() => 1", "timeout_ms": 500}, 100.5)
    assert fake_now["t"] == pytest.approx(102.5)


def test_three_platform_cooldown_isolation_and_51job_localized_message(tmp_path: Path) -> None:
    cd_root = tmp_path / "cd"
    cd_root.mkdir(parents=True, exist_ok=True)
    store = RiskCooldownStore(cd_root, default_minutes=15)
    t0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=SHANGHAI)

    store.trigger("collection", "safety_login_required", platform="51job", clock=lambda: t0)
    assert (cd_root / "51job-risk-cooldown.json").is_file()
    assert not (cd_root / "boss-risk-cooldown.json").exists()
    assert not (cd_root / "liepin-risk-cooldown.json").exists()

    st51 = store.status(platform="51job", clock=lambda: t0)
    assert st51["active"] is True
    assert "前程无忧账号风控冷却中" in st51["message"]
    assert "前程无忧登录态失效" in st51["message"]
    assert store.status(platform="boss", clock=lambda: t0)["active"] is False
    assert store.status(platform="liepin", clock=lambda: t0)["active"] is False

    # Existing BOSS & Liepin messages unchanged
    store.trigger("collection", "safety_login_required", platform="boss", clock=lambda: t0)
    store.trigger("collection", "safety_login_required", platform="liepin", clock=lambda: t0)
    assert "账号风控冷却中" in store.status(platform="boss", clock=lambda: t0)["message"]
    assert "BOSS 登录态失效" in store.status(platform="boss", clock=lambda: t0)["message"]
    assert "猎聘账号风控冷却中" in store.status(platform="liepin", clock=lambda: t0)["message"]
    assert "猎聘登录态失效" in store.status(platform="liepin", clock=lambda: t0)["message"]


def test_job51_6_official_filters_schema_validation_api_path_and_isolation(tmp_path: Path, monkeypatch) -> None:
    from urllib.parse import parse_qs, urlsplit

    assert JOB51_FILTER_ORDER == ("salary", "workYear", "degree", "jobType", "companyType", "companySize")
    assert list(JOB51_FILTER_OPTIONS["salary"].items()) == [
        ("201", "8千以下"),
        ("06", "0.8-1万"),
        ("07", "1-1.5万"),
        ("08", "1.5-2万"),
        ("09", "2-3万"),
        ("10", "3-4万"),
        ("11", "4-5万"),
        ("12", "5万以上"),
    ]
    assert JOB51_FILTER_OPTIONS["companyType"]["11"] == "创业公司"
    assert JOB51_FILTER_OPTIONS["companySize"]["07"] == "10000人以上"

    schema = job51_filter_schema()
    assert [f["key"] for f in schema] == list(JOB51_FILTER_ORDER)
    assert [f["multi"] for f in schema] == [True, True, True, True, True, True]
    assert schema[0]["label"] == "月薪范围（多选）"
    assert len(schema[0]["options"]) == 8
    assert Job51CollectionAdapter().filter_schema() == schema

    # Empty / None filters produce identical 10-digit second timestamp API path with full standard params
    base_path = build_job51_search_api_path("Python", "030200", 1, timestamp_ms=1700000000000)
    empty_path = build_job51_search_api_path(
        "Python",
        "030200",
        1,
        timestamp_ms=1700000000000,
        filters={"salary": [], "workYear": [], "degree": [], "jobType": [], "companyType": [], "companySize": []},
    )
    legacy_empty_path = build_job51_search_api_path(
        "Python",
        "030200",
        1,
        timestamp=1700000000,
        filters={"salary": "", "workYear": [], "degree": [], "jobType": [], "companyType": [], "companySize": []},
    )
    assert empty_path == base_path
    assert legacy_empty_path == base_path
    base_qs = parse_qs(urlsplit(base_path).query)
    base_qs_all = parse_qs(urlsplit(base_path).query, keep_blank_values=True)
    assert base_qs["timestamp"] == ["1700000000"]
    assert len(base_qs["timestamp"][0]) == 10
    assert base_qs["pageCode"] == ["sou|sou|soulb"]
    for std_blank in ("function", "industry", "jobArea2", "landmark", "metro", "issueDate", "requestId"):
        assert base_qs_all[std_blank] == [""]
    for k in JOB51_FILTER_ORDER:
        assert k not in base_qs

    # Default timestamp without explicit arg is also 10-digit seconds
    default_ts = parse_qs(urlsplit(build_job51_search_api_path("Python", "030200", 1)).query)["timestamp"][0]
    assert default_ts.isdigit() and len(default_ts) == 10

    # Validated filters deduplicate while preserving order and join multi-select with ','
    validated = validate_job51_filters({
        "salary": ["201", "07", "08", "07"],
        "workYear": ["02", "03", "02"],
        "degree": ["04", "05"],
        "jobType": ["01"],
        "companyType": ["05", "10"],
        "companySize": ["03", "04"],
    })
    assert validated == {
        "salary": "201,07,08",
        "workYear": "02,03",
        "degree": "04,05",
        "jobType": "01",
        "companyType": "05,10",
        "companySize": "03,04",
    }
    # Backward compatibility: single/comma string salary & legacy low-salary mapping when stored/allow_legacy_salary
    assert validate_job51_filters({"salary": ""}) == {}
    assert validate_job51_filters({"salary": None}) == {}
    assert validate_job51_filters({"salary": "07"}) == {"salary": "07"}
    assert validate_job51_filters({"salary": "07,08"}) == {"salary": "07,08"}
    assert validate_job51_filters({"salary": "03"}, allow_legacy_salary=True) == {"salary": "201"}
    assert validate_job51_filters({"salary": "01,05,07"}, allow_legacy_salary=True) == {"salary": "201,07"}

    # Stored legacy snapshot validation must never raise ValidationError
    adapter = Job51CollectionAdapter()
    adapter.validate_search_snapshot(
        {
            "filter_version": 2,
            "keywords": ["Python"],
            "cities": ["广州"],
            "job51_filters": {"salary": "03", "workYear": ["02"]},
        },
        stored=True,
    )
    adapter.validate_search_snapshot(
        {
            "filter_version": 2,
            "keywords": ["Python"],
            "cities": ["广州"],
            "job51_filters": {"salary": "", "workYear": []},
        },
        stored=True,
    )

    filtered_path = build_job51_search_api_path(
        "Python",
        "030200",
        2,
        timestamp_ms=1700000000000,
        filters={
            "salary": ["07", "08"],
            "workYear": ["02", "03", "02"],
            "degree": ["04"],
            "jobType": ["01"],
            "companyType": ["05", "10"],
            "companySize": ["03"],
        },
    )
    fqs = parse_qs(urlsplit(filtered_path).query)
    assert fqs["timestamp"] == ["1700000000"]
    assert fqs["pageNum"] == ["2"]
    assert fqs["salary"] == ["07,08"]
    assert fqs["workYear"] == ["02,03"]
    assert fqs["degree"] == ["04"]
    assert fqs["jobType"] == ["01"]
    assert fqs["companyType"] == ["05,10"]
    assert fqs["companySize"] == ["03"]

    # Reject unknown key / bad values / legacy low codes on new requests
    with pytest.raises(ValueError, match="UNKNOWN_JOB51_FILTER"):
        validate_job51_filters({"unknownKey": "01"})
    with pytest.raises(ValueError, match="INVALID_JOB51_FILTER_VALUE:salary"):
        validate_job51_filters({"salary": ["99"]})
    with pytest.raises(ValueError, match="INVALID_JOB51_FILTER_VALUE:salary"):
        validate_job51_filters({"salary": ["01"]})
    with pytest.raises(ValueError, match="INVALID_JOB51_FILTER_VALUE:workYear"):
        validate_job51_filters({"workYear": ["99"]})

    # CreateTaskRequest accepts multi-select & string-compat salary and rejects cross-platform usage
    req_ok = CreateTaskRequest(
        platform="51job",
        search={
            "cities": ["广州"],
            "keywords": ["Python"],
            "job51_filters": {
                "salary": ["201", "07", "08", "07"],
                "workYear": ["02", "03", "02"],
                "degree": ["04"],
                "jobType": ["01"],
                "companyType": ["05"],
                "companySize": ["03"],
            },
        },
    )
    assert req_ok.search.job51_filters is not None
    assert req_ok.search.job51_filters.salary == ["201", "07", "08"]
    assert req_ok.search.job51_filters.workYear == ["02", "03"]

    req_str_compat = CreateTaskRequest(
        platform="51job",
        search={"cities": ["广州"], "keywords": ["Python"], "job51_filters": {"salary": "07"}},
    )
    assert req_str_compat.search.job51_filters is not None
    assert req_str_compat.search.job51_filters.salary == ["07"]

    for other_platform in ("boss", "liepin", "zhilian"):
        with pytest.raises(ValueError, match="JOB51_FILTERS_ONLY_FOR_51JOB"):
            CreateTaskRequest(
                platform=other_platform,
                search={"cities": ["广州"], "keywords": ["Python"], "job51_filters": {"salary": ["07"]}},
            )

    # HTTP route config & validation
    rt = tmp_path / "rt-51filters"
    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(tmp_path))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(rt))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "fixture")
    with TestClient(app) as client:
        hdrs = _headers(client)
        cfg = client.get("/api/collection/config").json()
        assert [f["key"] for f in cfg["platforms"]["51job"]["filters"]] == list(JOB51_FILTER_ORDER)
        assert cfg["platforms"]["51job"]["filters"][0]["multi"] is True
        assert len(cfg["platforms"]["51job"]["filters"][0]["options"]) == 8

        ok = client.post(
            "/api/collection/tasks",
            headers=hdrs,
            json={
                "platform": "51job",
                "search": {
                    "cities": ["广州"],
                    "keywords": ["Python"],
                    "job51_filters": {"salary": ["201", "06"], "workYear": ["02"], "degree": ["04"]},
                },
            },
        )
        assert ok.status_code == 200
        assert ok.json()["search"]["job51_filters"]["salary"] == ["201", "06"]
        assert ok.json()["search"]["job51_filters"]["workYear"] == ["02"]

        bad = client.post(
            "/api/collection/tasks",
            headers=hdrs,
            json={
                "platform": "51job",
                "search": {
                    "cities": ["广州"],
                    "keywords": ["Python"],
                    "job51_filters": {"salary": ["99"]},
                },
            },
        )
        assert bad.status_code == 422
        assert "前程无忧筛选条件" in bad.json()["error"]["issues"][0]["location"]
