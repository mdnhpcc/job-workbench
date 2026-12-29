"""Offline unit tests for Zhilian 252-city hot-first dictionary, synced Liepin/Zhilian quotas, URL normalization, login-hint vs login-wall detection, hard-risk prose immunity, and 4-platform cooldown isolation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.collection.adapters import ZhilianCollectionAdapter, default_registry
from backend.collection.connectors.zhilian import (
    build_zhilian_city_landing_url,
    build_zhilian_page_url,
    detect_zhilian_detail_safety,
    detect_zhilian_list_safety,
    has_zhilian_search_url_keyword,
    infer_zhilian_employment_type,
)
from backend.collection.filters import normalize_city, parse_salary, prefilter
from backend.collection.identity import extract_zhilian_job_id, normalize_job_url, stable_job_id
from backend.collection.schemas import CreateTaskRequest
from backend.collection.zhilian_cities import (
    UnknownZhilianCity,
    normalize_zhilian_city_name,
    zhilian_city_code,
    zhilian_city_codes,
)
from backend.collection.zhilian_filters import (
    ZHILIAN_FILTER_OPTIONS,
    ZHILIAN_FILTER_ORDER,
    build_zhilian_search_url,
    validate_zhilian_filters,
    zhilian_filter_schema,
)
from backend.settings.risk_cooldown import RiskCooldownStore

SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")


def _headers(client: TestClient) -> dict[str, str]:
    token = client.get("/api/session").json()["session_token"]
    return {"X-Session-Token": token}


def test_zhilian_252_city_dictionary_hot_first_excludes_quanguo_489() -> None:
    codes = zhilian_city_codes()
    assert len(codes) == 252
    assert len(set(codes.values())) == 252
    assert "全国" not in codes
    assert "489" not in codes.values()

    # Top 8 must be hot tier-1 / new-tier-1 cities for SearchForm default display
    top8 = list(codes.keys())[:8]
    assert top8 == ["北京", "上海", "广州", "深圳", "杭州", "成都", "武汉", "南京"]

    for name, code in codes.items():
        assert isinstance(name, str) and name.strip() == name
        assert isinstance(code, str) and len(code) >= 3 and code.isdigit()

    expected_codes = {
        "北京": "530",
        "上海": "538",
        "广州": "763",
        "深圳": "765",
        "杭州": "653",
        "成都": "801",
        "武汉": "736",
        "西安": "854",
        "南京": "635",
        "苏州": "639",
        "普洱": "10163",
    }
    for city, code in expected_codes.items():
        assert codes[city] == code
        assert zhilian_city_code(city) == code

    assert normalize_zhilian_city_name(" 北京市 ") == "北京"
    assert zhilian_city_code("广州市") == "763"

    for unknown in ("", "   ", "全国", "489", "未知城市"):
        with pytest.raises(UnknownZhilianCity):
            zhilian_city_code(unknown)


def test_zhilian_and_liepin_synced_quotas_while_boss_and_51job_unchanged(tmp_path: Path, monkeypatch) -> None:
    registry = default_registry()
    assert set(registry.platforms()) == {"boss", "liepin", "51job", "zhilian"}

    zhilian = registry.get("zhilian")
    assert isinstance(zhilian, ZhilianCollectionAdapter)
    assert zhilian.display_name == "智联招聘"
    assert zhilian.pagination_mode == "direct_page"
    assert zhilian.capabilities == {
        "can_open_source_url": True,
        "can_send_via_connector": False,
        "can_monitor_chat": False,
    }
    assert zhilian.delay_profile() == {"list_seconds": [15.0, 30.0], "detail_seconds": [10.0, 22.0]}

    # Synced quotas for BOTH liepin and zhilian
    for platform_key in ("zhilian", "liepin"):
        adapter = registry.get(platform_key)
        defaults = adapter.default_settings()
        limits = adapter.settings_limits()
        assert defaults["max_batches_per_combo"] == 3
        assert defaults["delay_multiplier"] == 1.0
        assert defaults["daily_list_limit"] == 20
        assert defaults["daily_detail_limit"] == 100
        assert defaults["refresh_encounter_interval"] == 5
        assert limits == {
            "max_batches_per_combo": {"min": 1, "max": 10},
            "delay_multiplier": {"min": 1, "max": 5},
            "daily_list_limit": {"min": 1, "max": 100},
            "daily_detail_limit": {"min": 1, "max": 500},
            "refresh_encounter_interval": {"min": 3, "max": 20},
        }

    # BOSS and 51job quotas remain 100% untouched
    boss = registry.get("boss")
    assert boss.default_settings()["max_batches_per_combo"] == 5
    assert boss.default_settings()["delay_multiplier"] == 1.5
    assert boss.default_settings()["daily_list_limit"] == 60
    assert boss.default_settings()["daily_detail_limit"] == 150
    assert boss.settings_limits()["daily_list_limit"] == {"min": 1, "max": 150}
    assert boss.settings_limits()["daily_detail_limit"] == {"min": 1, "max": 2000}

    job51 = registry.get("51job")
    assert job51.default_settings()["max_batches_per_combo"] == 3
    assert job51.default_settings()["daily_list_limit"] == 20
    assert job51.default_settings()["daily_detail_limit"] == 120
    assert job51.default_settings()["filter_irrelevant_titles"] is False
    assert job51.settings_limits()["daily_list_limit"] == {"min": 1, "max": 50}
    assert job51.settings_limits()["daily_detail_limit"] == {"min": 1, "max": 500}

    # CreateTaskRequest validation & defaults for zhilian
    zl_req = CreateTaskRequest(platform="zhilian", search={"cities": ["北京市"], "keywords": ["Python"]})
    assert zl_req.platform == "zhilian"
    assert zl_req.search.cities == ["北京"]
    assert zl_req.settings.max_batches_per_combo == 3
    assert zl_req.settings.daily_list_limit == 20
    assert zl_req.settings.daily_detail_limit == 100

    # Reject 全国, out-of-range limits, and liepin_filters on zhilian
    with pytest.raises(ValueError):
        CreateTaskRequest(platform="zhilian", search={"cities": ["全国"], "keywords": ["Python"]})
    with pytest.raises(ValueError, match="less_than_equal|ZHILIAN_MAX_BATCHES_OUT_OF_RANGE"):
        CreateTaskRequest(platform="zhilian", settings={"max_batches_per_combo": 11})
    with pytest.raises(ValueError, match="ZHILIAN_DAILY_LIST_LIMIT_OUT_OF_RANGE"):
        CreateTaskRequest(platform="zhilian", settings={"daily_list_limit": 101})
    with pytest.raises(ValueError, match="ZHILIAN_DAILY_DETAIL_LIMIT_OUT_OF_RANGE"):
        CreateTaskRequest(platform="zhilian", settings={"daily_detail_limit": 501})
    with pytest.raises(ValueError, match="LIEPIN_FILTERS_ONLY_FOR_LIEPIN"):
        CreateTaskRequest(
            platform="zhilian",
            search={"cities": ["北京"], "keywords": ["Python"], "liepin_filters": {"salaryCode": "3"}},
        )

    # Annual salary reliable=False invariant preserved
    for annual in ("25-35万年薪", "20万/年", "30-40万/年"):
        assert parse_salary(annual).reliable is False

    # HTTP route config & task creation for zhilian
    rt = tmp_path / "zl-api-rt"
    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(tmp_path))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(rt))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "fixture")
    with TestClient(app) as client:
        hdrs = _headers(client)
        cfg = client.get("/api/collection/config").json()
        assert set(cfg["platforms"].keys()) == {"boss", "liepin", "51job", "zhilian"}
        assert len(cfg["platforms"]["zhilian"]["cities"]) == 252
        assert "全国" not in cfg["platforms"]["zhilian"]["cities"]
        assert list(cfg["platforms"]["zhilian"]["cities"].keys())[:8] == [
            "北京", "上海", "广州", "深圳", "杭州", "成都", "武汉", "南京",
        ]
        assert cfg["platforms"]["zhilian"]["defaults"]["daily_list_limit"] == 20
        assert cfg["platforms"]["zhilian"]["defaults"]["daily_detail_limit"] == 100
        assert cfg["platforms"]["zhilian"]["capabilities"]["can_send_via_connector"] is False

        created = client.post(
            "/api/collection/tasks",
            headers=hdrs,
            json={"platform": "zhilian", "search": {"cities": ["普洱"], "keywords": ["Python"]}},
        )
        assert created.status_code == 200
        body = created.json()
        assert body["platform"] == "zhilian"
        assert "_zhilian_city_code" not in body["search"]

        rejected_qg = client.post(
            "/api/collection/tasks",
            headers=hdrs,
            json={"platform": "zhilian", "search": {"cities": ["全国"], "keywords": ["Python"]}},
        )
        assert rejected_qg.status_code == 422


def test_zhilian_url_normalization_search_urls_and_pagination() -> None:
    canonical = "https://www.zhaopin.com/jobdetail/CC123456789J40123456701.htm"
    variants = [
        "https://www.zhaopin.com/jobdetail/CC123456789J40123456701.htm?refcode=4019&srccode=401901",
        "https://www.zhaopin.com/jobdetail/CC123456789J40123456701.html#top",
        "https://jobs.zhaopin.com/CC123456789J40123456701.htm",
        "https://www.zhaopin.com/job/CC123456789J40123456701.htm",
        "https://www.zhaopin.com/position/CC123456789J40123456701",
        "https://www.zhaopin.com/detail/CC123456789J40123456701.htm",
        "http://127.0.0.1:8765/jobdetail/CC123456789J40123456701.htm",
        "/jobdetail/CC123456789J40123456701.htm",
    ]
    for raw in variants:
        assert extract_zhilian_job_id(raw) == "CC123456789J40123456701"
        norm = normalize_job_url("zhilian", raw)
        assert norm == canonical
        assert stable_job_id(norm) == "CC123456789J40123456701"

    adapter = ZhilianCollectionAdapter()
    for bad in (
        "https://www.zhaopin.com/sou/jl530/",
        "https://www.zhaopin.com/passport/login",
        "https://evil.test/jobdetail/CC123456789J40123456701.htm",
        "https://user:pass@www.zhaopin.com/jobdetail/CC123456789J40123456701.htm",
        "https://www.zhaopin.com/jobdetail/0.htm",
    ):
        with pytest.raises(ValueError, match="INVALID_ZHILIAN_JOB_URL"):
            adapter.normalize_url(bad)

    # Landing URL never fabricates /kw.../
    assert build_zhilian_city_landing_url("530") == "https://www.zhaopin.com/sou/jl530/"
    assert "/kw" not in build_zhilian_city_landing_url("530")

    # Search URL keyword confirmation
    assert has_zhilian_search_url_keyword("https://www.zhaopin.com/sou/jl530/kwF18000G/", "Python") is True
    assert has_zhilian_search_url_keyword("https://www.zhaopin.com/sou/jl530/kwF18000G/p2", "Python") is True
    assert has_zhilian_search_url_keyword("https://www.zhaopin.com/sou/jl530/?kw=Python", "Python") is True
    assert has_zhilian_search_url_keyword("https://www.zhaopin.com/sou/jl530/", "Python") is False
    assert has_zhilian_search_url_keyword("https://www.zhaopin.com/sou/jl530/?kw=Java", "Python") is False

    # Direct pagination replaces or appends /p{page}
    assert build_zhilian_page_url("https://www.zhaopin.com/sou/jl530/kwF18000G/", 2) == "https://www.zhaopin.com/sou/jl530/kwF18000G/p2"
    assert build_zhilian_page_url("https://www.zhaopin.com/sou/jl530/kwF18000G/p2", 3) == "https://www.zhaopin.com/sou/jl530/kwF18000G/p3"
    assert build_zhilian_page_url("https://www.zhaopin.com/sou/jl530/?kw=Python", 2) == "https://www.zhaopin.com/sou/jl530/p2?kw=Python"

    # Space-separated Zhilian locations normalize to city-level only (no district/sub-area mismatch)
    assert normalize_city("广州 黄埔 九佛") == "广州"
    assert normalize_city("广州 天河 天河南") == "广州"
    assert normalize_city("深圳 南山区 科技园") == "深圳"
    ok_gz, _ = prefilter({"city": "广州 黄埔 九佛", "company": "A"}, {"cities": ["广州"]})
    assert ok_gz is True
    ok_sz, reason_sz = prefilter({"city": "深圳 南山区 科技园", "company": "A"}, {"cities": ["广州"]})
    assert ok_sz is False and reason_sz == "city_rejected"

    # Employment type inference
    assert infer_zhilian_employment_type("Python 后端实习生") == "internship"
    assert infer_zhilian_employment_type("Python 兼职开发") == "part_time"
    assert infer_zhilian_employment_type("Python 后端工程师") == "unknown"


def test_zhilian_precision_login_hint_vs_wall_and_hard_risk_prose_immunity() -> None:
    # 1. List page: sidebar/header '登录查看更多 / 立即登录' IGNORED when cards > 0 & no login dialog/route
    assert detect_zhilian_list_safety(
        pathname="/sou/jl530/kwABC/",
        title="北京Python招聘-智联招聘",
        card_count=10,
        body_text="立即登录 登录查看更多 Python后端工程师 15-25K " + ("岗位详情内容" * 80),
    ) == ""

    # 2. List page: real login wall cases MUST trigger login_required
    assert detect_zhilian_list_safety(pathname="/passport/login", card_count=0) == "login_required"
    assert detect_zhilian_list_safety(pathname="/login/index", card_count=5) == "login_required"
    assert detect_zhilian_list_safety(hostname="passport.zhaopin.com", pathname="/", card_count=5) == "login_required"
    assert detect_zhilian_list_safety(
        pathname="/sou/jl530/kwABC/",
        card_count=5,
        visible_dialog_text="请先登录或扫码登录后继续浏览",
    ) == "login_required"
    assert detect_zhilian_list_safety(
        pathname="/sou/jl530/kwABC/",
        card_count=0,
        body_text="登录后查看全部职位，立即登录",
    ) == "login_required"
    assert detect_zhilian_list_safety(
        pathname="/sou/jl530/kwABC/",
        title="登录失效提示",
        card_count=3,
    ) == "login_required"

    # 3. Detail page: readable JD with risk words ('验证码'/'滑块'/'访问频繁'/'账号异常') & sidebar '立即登录' MUST PASS!
    long_security_jd = (
        "岗位职责：1. 负责核心反爬与安全风控平台研发，设计滑动验证码、滑块人机校验、访问频繁限流、频率限制及账号异常识别系统。"
        "2. 保障高并发拒绝访问防护网关稳定运行。"
        "任职要求：熟悉 Python、Go 与分布式系统。"
    )
    assert detect_zhilian_detail_safety(
        pathname="/jobdetail/CC100001.htm",
        title="安全风控研发工程师-智联招聘",
        jd_text=long_security_jd,
        job_title="安全风控研发工程师",
        company="虚构安全科技",
        body_text="立即登录 登录查看更多 " + long_security_jd,
    ) == ""

    # 4. Detail page: real login modal / login route / hard risk title / iframe / short risk page MUST intercept
    assert detect_zhilian_detail_safety(pathname="/passport/login", jd_text=long_security_jd) == "login_required"
    assert detect_zhilian_detail_safety(
        pathname="/jobdetail/CC100001.htm",
        jd_text=long_security_jd,
        visible_dialog_text="请登录后查看完整职位信息",
    ) == "login_required"
    assert detect_zhilian_detail_safety(
        pathname="/jobdetail/CC100001.htm",
        jd_text="",
        job_title="",
        company="",
        body_text="请先登录，扫码登录后查看职位",
    ) == "login_required"
    assert detect_zhilian_detail_safety(
        pathname="/jobdetail/CC100001.htm",
        title="安全验证-滑块验证码",
        jd_text=long_security_jd,
    ) == "captcha"
    assert detect_zhilian_detail_safety(
        pathname="/jobdetail/CC100001.htm",
        visible_risk_iframe=True,
        jd_text=long_security_jd,
    ) == "captcha"
    assert detect_zhilian_detail_safety(
        pathname="/jobdetail/CC100001.htm",
        jd_text="",
        body_text="您的访问频繁，系统已触发频率限制，请稍后再试。",
    ) == "rate_limit"


def test_four_platform_cooldown_isolation_and_zhilian_localized_message(tmp_path: Path) -> None:
    cd_root = tmp_path / "cd"
    cd_root.mkdir(parents=True, exist_ok=True)
    store = RiskCooldownStore(cd_root, default_minutes=15)
    t0 = datetime(2026, 12, 27, 10, 0, 0, tzinfo=SHANGHAI)

    store.trigger("collection", "safety_login_required", platform="zhilian", clock=lambda: t0)
    assert (cd_root / "zhilian-risk-cooldown.json").is_file()
    for other in ("boss", "liepin", "51job"):
        assert store.status(platform=other, clock=lambda: t0)["active"] is False

    st = store.status(platform="zhilian", clock=lambda: t0)
    assert st["active"] is True
    assert "智联招聘账号风控冷却中" in st["message"]
    assert "智联招聘登录态失效" in st["message"]


def test_zhilian_7_official_filters_schema_validation_search_url_and_isolation(tmp_path: Path, monkeypatch) -> None:
    from urllib.parse import parse_qs, urlsplit

    assert ZHILIAN_FILTER_ORDER == ("sl", "el", "we", "ct", "fs", "cs", "et")
    assert len(ZHILIAN_FILTER_OPTIONS["sl"]) == 10  # "" + 9 bands
    assert ZHILIAN_FILTER_OPTIONS["we"]["-1"] == "经验不限"
    assert ZHILIAN_FILTER_OPTIONS["ct"]["6;10"] == "机关/事业单位"
    assert ZHILIAN_FILTER_OPTIONS["ct"]["7;14;15"] == "其他"
    assert ZHILIAN_FILTER_OPTIONS["fs"]["2;3;4;5;6"] == "有融资"

    schema = zhilian_filter_schema()
    assert [f["key"] for f in schema] == list(ZHILIAN_FILTER_ORDER)
    assert [f["multi"] for f in schema] == [False, True, True, True, True, True, True]
    assert ZhilianCollectionAdapter().filter_schema() == schema
    assert ZhilianCollectionAdapter().pagination_mode == "direct_page"

    # Unlimited salary code "0000,9999999" normalizes to "" and is omitted from URL
    url_unlimited = build_zhilian_search_url(
        keyword="Python 后端",
        city_code="763",
        filters={"sl": "0000,9999999", "el": [], "we": [], "ct": [], "fs": [], "cs": [], "et": []},
    )
    parsed_u = urlsplit(url_unlimited)
    assert parsed_u.scheme == "https" and parsed_u.netloc == "www.zhaopin.com" and parsed_u.path == "/jobs/"
    assert parse_qs(parsed_u.query) == {"pageMode": ["search"], "jl": ["763"], "kw": ["Python 后端"]}

    # Full 7 filters URL build + dedup + order preservation
    url_full = build_zhilian_search_url(
        keyword="Python",
        city_code="530",
        filters={
            "sl": "10001,15000",
            "el": ["4", "3", "4"],
            "we": ["-1", "0103"],
            "ct": ["5", "6;10"],
            "fs": ["7", "2;3;4;5;6"],
            "cs": ["3", "4"],
            "et": ["2"],
        },
    )
    fqs = parse_qs(urlsplit(url_full).query)
    assert fqs == {
        "pageMode": ["search"],
        "jl": ["530"],
        "kw": ["Python"],
        "sl": ["10001,15000"],
        "el": ["4,3"],
        "we": ["-1,0103"],
        "ct": ["5,6;10"],
        "fs": ["7,2;3;4;5;6"],
        "cs": ["3,4"],
        "et": ["2"],
    }

    # Reject unknown filter key or invalid code
    with pytest.raises(ValueError, match="UNKNOWN_ZHILIAN_FILTER"):
        validate_zhilian_filters({"badKey": ["1"]})
    with pytest.raises(ValueError, match="INVALID_ZHILIAN_FILTER_VALUE:sl"):
        validate_zhilian_filters({"sl": "1,2"})
    with pytest.raises(ValueError, match="INVALID_ZHILIAN_FILTER_VALUE:we"):
        validate_zhilian_filters({"we": ["9999"]})

    # CreateTaskRequest validation & cross-platform isolation
    req_ok = CreateTaskRequest(
        platform="zhilian",
        search={
            "cities": ["北京"],
            "keywords": ["Python"],
            "zhilian_filters": {
                "sl": "0000,9999999",
                "el": ["4", "3", "4"],
                "we": ["-1", "0103"],
                "ct": ["5"],
                "fs": ["7"],
                "cs": ["3"],
                "et": ["2"],
            },
        },
    )
    assert req_ok.search.zhilian_filters is not None
    assert req_ok.search.zhilian_filters.sl == ""
    assert req_ok.search.zhilian_filters.el == ["4", "3"]

    for other_platform in ("boss", "liepin", "51job"):
        with pytest.raises(ValueError, match="ZHILIAN_FILTERS_ONLY_FOR_ZHILIAN"):
            CreateTaskRequest(
                platform=other_platform,
                search={"cities": ["广州"], "keywords": ["Python"], "zhilian_filters": {"sl": "10001,15000"}},
            )

    # HTTP route /api/collection/config & /api/collection/tasks
    rt = tmp_path / "rt-zlfilters"
    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(tmp_path))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(rt))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "fixture")
    with TestClient(app) as client:
        hdrs = _headers(client)
        cfg = client.get("/api/collection/config").json()
        assert [f["key"] for f in cfg["platforms"]["zhilian"]["filters"]] == list(ZHILIAN_FILTER_ORDER)

        ok = client.post(
            "/api/collection/tasks",
            headers=hdrs,
            json={
                "platform": "zhilian",
                "search": {
                    "cities": ["北京"],
                    "keywords": ["Python"],
                    "zhilian_filters": {"sl": "10001,15000", "el": ["4"], "we": ["-1"]},
                },
            },
        )
        assert ok.status_code == 200
        assert ok.json()["search"]["zhilian_filters"]["sl"] == "10001,15000"
        assert ok.json()["search"]["zhilian_filters"]["we"] == ["-1"]

        bad = client.post(
            "/api/collection/tasks",
            headers=hdrs,
            json={
                "platform": "zhilian",
                "search": {
                    "cities": ["北京"],
                    "keywords": ["Python"],
                    "zhilian_filters": {"sl": "invalid"},
                },
            },
        )
        assert bad.status_code == 422
        assert "智联招聘筛选条件" in bad.json()["error"]["issues"][0]["location"]
