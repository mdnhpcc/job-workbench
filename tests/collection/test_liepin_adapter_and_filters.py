"""Offline unit tests for multi-platform adapter skeleton, Liepin 40 cities, 4 filter groups, identity, prefilter, config, and cooldown isolation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.collection.adapters import (
    BossCollectionAdapter,
    CollectorRegistry,
    LiepinCollectionAdapter,
    default_registry,
)
from backend.collection.filters import normalize_city, parse_salary, prefilter, salary_matches_range
from backend.collection.identity import extract_liepin_job_id, normalize_job_url, stable_job_id
from backend.collection.liepin_cities import UnknownLiepinCity, liepin_city_code, liepin_city_codes
from backend.collection.liepin_filters import (
    LIEPIN_FILTER_OPTIONS,
    build_liepin_search_url,
    validate_liepin_filters,
)
from backend.collection.schemas import CreateTaskRequest
from backend.settings.risk_cooldown import RiskCooldownStore

SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")


def _headers(client: TestClient) -> dict[str, str]:
    token = client.get("/api/session").json()["session_token"]
    return {"X-Session-Token": token}


def test_collector_registry_and_adapter_contracts() -> None:
    registry = default_registry()
    assert set(registry.platforms()) == {"boss", "liepin", "51job", "zhilian"}

    boss = registry.get("boss")
    assert isinstance(boss, BossCollectionAdapter)
    assert boss.pagination_mode == "scroll_load"
    assert boss.capabilities == {
        "can_open_source_url": True,
        "can_send_via_connector": True,
        "can_monitor_chat": True,
    }
    assert boss.default_settings()["max_batches_per_combo"] == 5
    assert boss.default_settings()["delay_multiplier"] == 1.5
    assert boss.default_settings()["daily_list_limit"] == 60
    assert boss.default_settings()["daily_detail_limit"] == 150

    liepin = registry.get("liepin")
    assert isinstance(liepin, LiepinCollectionAdapter)
    assert liepin.pagination_mode == "direct_page"
    assert liepin.capabilities == {
        "can_open_source_url": True,
        "can_send_via_connector": False,
        "can_monitor_chat": False,
    }
    lp_defaults = liepin.default_settings()
    assert lp_defaults["max_batches_per_combo"] == 3
    assert lp_defaults["delay_multiplier"] == 1.0
    assert lp_defaults["daily_list_limit"] == 20
    assert lp_defaults["daily_detail_limit"] == 100
    assert liepin.settings_limits()["max_batches_per_combo"] == {"min": 1, "max": 10}
    assert liepin.settings_limits()["daily_list_limit"] == {"min": 1, "max": 100}
    assert liepin.settings_limits()["daily_detail_limit"] == {"min": 1, "max": 500}
    assert liepin.delay_profile() == {"list_seconds": [20.0, 35.0], "detail_seconds": [15.0, 28.0]}

    with pytest.raises(ValueError, match="UNSUPPORTED_COLLECTION_PLATFORM"):
        registry.get("unknown_site")

    custom = CollectorRegistry([boss])
    assert custom.platforms() == ["boss"]


def test_liepin_40_city_dictionary_leading_zeros_and_fail_closed() -> None:
    codes = liepin_city_codes()
    assert len(codes) == 40
    assert len(set(codes.values())) == 40

    expected_subset = {
        "北京": "010",
        "上海": "020",
        "天津": "030",
        "重庆": "040",
        "澳门": "330",
        "广州": "050020",
        "深圳": "050090",
        "佛山": "050050",
        "惠州": "050060",
        "东莞": "050040",
        "中山": "050130",
        "珠海": "050140",
        "苏州": "060080",
        "杭州": "070020",
        "保山": "310070",
    }
    for city, code in expected_subset.items():
        assert codes[city] == code
        assert isinstance(codes[city], str)
        assert liepin_city_code(city) == code

    assert liepin_city_code(" 广州市 ") == "050020"
    assert liepin_city_code("北京市") == "010"
    assert liepin_city_code("东莞市") == "050040"

    for unknown in ("", "   ", "拉萨", "全国", "未知城市"):
        with pytest.raises(UnknownLiepinCity):
            liepin_city_code(unknown)


def test_liepin_4_filter_groups_allowlist_and_url_builder() -> None:
    assert set(LIEPIN_FILTER_OPTIONS.keys()) == {"salaryCode", "workYearCode", "eduLevel", "sortType"}

    # Empty / unlimited selections are omitted from URL; page 1 -> currentPage=0
    base_url = build_liepin_search_url(
        keyword="Python 后端",
        city_code="050020",
        page=1,
        filters={"salaryCode": "", "workYearCode": "", "eduLevel": "", "sortType": ""},
    )
    parsed = urlsplit(base_url)
    assert parsed.scheme == "https" and parsed.netloc == "www.liepin.com" and parsed.path == "/zhaopin/"
    qs = parse_qs(parsed.query, keep_blank_values=True)
    assert qs == {
        "key": ["Python 后端"],
        "city": ["050020"],
        "dq": ["050020"],
        "currentPage": ["0"],
    }
    for forbidden in ("salaryCode", "workYearCode", "eduLevel", "sortType", "init", "dqs", "curPage"):
        assert forbidden not in qs

    # Full valid single-select filters + page 3 -> currentPage=2 + '$' encoded as %24
    filtered_url = build_liepin_search_url(
        keyword="AI应用",
        city_code="050090",
        page=3,
        filters={
            "salaryCode": "3",
            "workYearCode": "1$3",
            "eduLevel": "040",
            "sortType": "2",
        },
    )
    assert "workYearCode=1%243" in filtered_url
    fqs = parse_qs(urlsplit(filtered_url).query)
    assert fqs == {
        "key": ["AI应用"],
        "city": ["050090"],
        "dq": ["050090"],
        "currentPage": ["2"],
        "salaryCode": ["3"],
        "workYearCode": ["1$3"],
        "eduLevel": ["040"],
        "sortType": ["2"],
    }

    # Reject unknown filter key or unverified code
    with pytest.raises(ValueError, match="UNKNOWN_LIEPIN_FILTER"):
        validate_liepin_filters({"companySize": "1"})
    for bad_key, bad_val in (
        ("salaryCode", "4"),
        ("workYearCode", "5$10"),
        ("eduLevel", "030"),
        ("sortType", "1"),
    ):
        with pytest.raises(ValueError, match="INVALID_LIEPIN_FILTER_VALUE"):
            validate_liepin_filters({bad_key: bad_val})


def test_liepin_dual_subdomain_url_normalization_and_identity() -> None:
    canonical = "https://www.liepin.com/job/19600001.shtml"
    variants = [
        "https://www.liepin.com/job/19600001.shtml?d_sfrom=search_prime#section",
        "https://wow.liepin.com/job/19600001.shtml?imscid=r00001",
        "http://www.liepin.com/job/19600001.shtml",
        "http://127.0.0.1:8765/job/19600001.shtml?test=1",
        "/job/19600001.shtml",
    ]
    for raw in variants:
        normalized = normalize_job_url("liepin", raw)
        assert normalized == canonical
        assert stable_job_id(normalized) == "19600001"
        assert extract_liepin_job_id(raw) == "19600001"

    # Headhunter /a/<id>.shtml preserves /a/ path and resolves identical stable_job_id
    canonical_a = "https://www.liepin.com/a/86145311.shtml"
    for raw_a in (
        "https://www.liepin.com/a/86145311.shtml?d_sfrom=search",
        "https://wow.liepin.com/a/86145311.shtml",
        "http://127.0.0.1:8765/a/86145311.shtml",
        "/a/86145311.shtml",
    ):
        normalized_a = normalize_job_url("liepin", raw_a)
        assert normalized_a == canonical_a
        assert stable_job_id(normalized_a) == "86145311"
        assert extract_liepin_job_id(raw_a) == "86145311"

    adapter = LiepinCollectionAdapter()
    for bad in (
        "https://www.liepin.com/job/0.shtml",
        "https://www.liepin.com/a/0.shtml",
        "https://www.liepin.com/job/abc.shtml",
        "https://evil.test/job/19600001.shtml",
        "https://evil.test/a/86145311.shtml",
        "https://user:pass@www.liepin.com/job/19600001.shtml",
    ):
        with pytest.raises(ValueError, match="INVALID_LIEPIN_JOB_URL"):
            adapter.normalize_url(bad)


def test_normalize_city_and_parse_salary_wan_compat_and_exclusions() -> None:
    assert normalize_city("广州-天河区") == "广州"
    assert normalize_city("广州－越秀区") == "广州"
    assert normalize_city("广州市-天河区") == "广州"
    assert normalize_city("广州市") == "广州"
    assert normalize_city("深圳·南山区·科技园") == "深圳"
    assert normalize_city("广州 黄埔 九佛") == "广州"
    assert normalize_city("广州 天河 天河南") == "广州"
    assert normalize_city("深圳 南山区 科技园") == "深圳"
    assert normalize_city("") == ""

    # Prefilter rejects cross-city card and never fabricates missing city
    ok_local, _ = prefilter({"city": "广州-天河区", "company": "A"}, {"cities": ["广州"]})
    assert ok_local is True
    ok_missing, _ = prefilter({"city": "", "company": "A"}, {"cities": ["广州"]})
    assert ok_missing is True
    ok_cross, reason = prefilter({"city": "上海-浦东新区", "company": "A"}, {"cities": ["广州"]})
    assert ok_cross is False and reason == "city_rejected"

    # Monthly 万 formats
    r1 = parse_salary("1-2万")
    assert (r1.minimum_k, r1.maximum_k, r1.reliable, r1.unit) == (10.0, 20.0, True, "month")
    r2 = parse_salary("1.5-2.5万·14薪")
    assert (r2.minimum_k, r2.maximum_k, r2.reliable, r2.unit) == (15.0, 25.0, True, "month")
    r3 = parse_salary("2万")
    assert (r3.minimum_k, r3.maximum_k, r3.reliable, r3.unit) == (20.0, 20.0, True, "month")
    r4 = parse_salary("1.8万·13薪")
    assert (r4.minimum_k, r4.maximum_k, r4.reliable, r4.unit) == (18.0, 18.0, True, "month")

    # BOSS K-range unchanged
    rk = parse_salary("10-20K·14薪")
    assert (rk.minimum_k, rk.maximum_k, rk.reliable, rk.unit) == (10.0, 20.0, True, "month")

    # Exclusions: annual / daily / hourly / open / upper-bound-only annual label
    for excluded in ("25-35万年薪", "20万/年", "30-40万/年", "300元/天", "日薪300", "80元/小时", "时薪80", "10万以下", "面议"):
        parsed = parse_salary(excluded)
        assert parsed.reliable is False
        assert salary_matches_range(excluded, min_k=10, max_k=15) is True

    assert salary_matches_range("1-2万", min_k=8, max_k=12) is True
    assert salary_matches_range("1.5-2.5万·14薪", min_k=8, max_k=12) is False
    assert salary_matches_range("0.6-0.9万", min_k=8, max_k=12) is False


def test_create_task_request_liepin_defaults_and_limits() -> None:
    boss_req = CreateTaskRequest()
    assert boss_req.platform == "boss"
    assert boss_req.settings.max_batches_per_combo == 5
    assert boss_req.settings.daily_list_limit == 60

    lp_req = CreateTaskRequest(platform="liepin", search={"cities": ["广州市"], "keywords": ["Python"]})
    assert lp_req.platform == "liepin"
    assert lp_req.search.cities == ["广州"]
    assert lp_req.settings.max_batches_per_combo == 3
    assert lp_req.settings.delay_multiplier == 1.0
    assert lp_req.settings.daily_list_limit == 20
    assert lp_req.settings.daily_detail_limit == 100

    with pytest.raises(ValueError):
        CreateTaskRequest(platform="liepin", search={"cities": ["拉萨"], "keywords": ["Python"]})
    with pytest.raises(ValueError, match="less_than_equal|LIEPIN_MAX_BATCHES_OUT_OF_RANGE"):
        CreateTaskRequest(platform="liepin", settings={"max_batches_per_combo": 11})
    with pytest.raises(ValueError, match="LIEPIN_DAILY_LIST_LIMIT_OUT_OF_RANGE"):
        CreateTaskRequest(platform="liepin", settings={"daily_list_limit": 101})
    with pytest.raises(ValueError, match="LIEPIN_DAILY_DETAIL_LIMIT_OUT_OF_RANGE"):
        CreateTaskRequest(platform="liepin", settings={"daily_detail_limit": 501})


def test_config_endpoint_compat_and_per_platform_cooldown_isolation(tmp_path: Path, monkeypatch) -> None:
    # Store-level isolation
    cd_root = tmp_path / "cd"
    cd_root.mkdir(parents=True, exist_ok=True)
    store = RiskCooldownStore(cd_root, default_minutes=15)
    t0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=SHANGHAI)
    store.trigger("collection", "safety_captcha", platform="boss", clock=lambda: t0)
    assert store.status(platform="boss", clock=lambda: t0)["active"] is True
    assert store.status(platform="liepin", clock=lambda: t0)["active"] is False
    assert (tmp_path / "cd" / "boss-risk-cooldown.json").is_file()
    assert not (tmp_path / "cd" / "liepin-risk-cooldown.json").exists()

    store.trigger("collection", "safety_login_required", platform="liepin", clock=lambda: t0)
    lp_status = store.status(platform="liepin", clock=lambda: t0)
    assert lp_status["active"] is True
    assert "猎聘" in lp_status["message"]
    assert (tmp_path / "cd" / "liepin-risk-cooldown.json").is_file()

    store.clear(platform="boss", clock=lambda: t0)
    assert store.status(platform="boss", clock=lambda: t0)["active"] is False
    assert store.status(platform="liepin", clock=lambda: t0)["active"] is True

    # HTTP route-level config & cooldown isolation
    rt = tmp_path / "api-rt"
    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(tmp_path))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(rt))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "fixture")

    with TestClient(app) as client:
        hdrs = _headers(client)
        cfg = client.get("/api/collection/config").json()
        # Existing top-level BOSS keys preserved
        assert cfg["mode"] == "explicit_local_chrome"
        assert "广州" in cfg["cities"]
        assert cfg["defaults"]["max_batches_per_combo"] == 5
        assert "options" in cfg and "limits" in cfg
        # New config-driven platforms metadata
        assert set(cfg["platforms"].keys()) == {"boss", "liepin", "51job", "zhilian"}
        assert len(cfg["platforms"]["liepin"]["cities"]) == 40
        assert cfg["platforms"]["liepin"]["capabilities"]["can_send_via_connector"] is False
        assert cfg["platforms"]["liepin"]["defaults"]["daily_list_limit"] == 20

        # Trigger BOSS cooldown -> Liepin task creation is NOT blocked; BOSS IS blocked
        app.state.risk_cooldown_store.trigger("collection", "safety_captcha", platform="boss")
        boss_cd = client.get("/api/settings/risk-cooldown?platform=boss").json()
        lp_cd = client.get("/api/settings/risk-cooldown?platform=liepin").json()
        assert boss_cd["active"] is True and boss_cd["platform"] == "boss"
        assert lp_cd["active"] is False and lp_cd["platform"] == "liepin"

        assert client.post("/api/collection/tasks", headers=hdrs, json={"platform": "boss"}).status_code == 409
        lp_created = client.post(
            "/api/collection/tasks",
            headers=hdrs,
            json={"platform": "liepin", "search": {"cities": ["广州"], "keywords": ["Python"]}},
        )
        assert lp_created.status_code == 200
        assert lp_created.json()["platform"] == "liepin"

        # GET /api/collection/tasks/current supports ?platform=
        assert client.get("/api/collection/tasks/current?platform=liepin").json()["platform"] == "liepin"
        assert client.get("/api/collection/tasks/current?platform=boss").json() is None

        # Clear only liepin cooldown leaves boss cooldown active
        app.state.risk_cooldown_store.trigger("collection", "safety_captcha", platform="liepin")
        cleared_lp = client.post("/api/settings/risk-cooldown/clear?platform=liepin", headers=hdrs, json={}).json()
        assert cleared_lp["active"] is False and cleared_lp["platform"] == "liepin"
        assert client.get("/api/settings/risk-cooldown?platform=boss").json()["active"] is True
