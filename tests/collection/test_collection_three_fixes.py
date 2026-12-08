"""Narrow HTTP and city-readiness regressions, using only TEST ONLY data."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

pytestmark = pytest.mark.slow

from backend.app import app
from backend.collection.connectors import boss, chrome, native_cdp
from backend.collection.connectors.fixture import SafetySignal
from backend.collection.repository import CollectionRepository
from backend.collection.schemas import SearchSnapshot
from backend.collection.service import CollectionService
from backend.db import connect, initialize_database
from backend.preparation.service import PreparationService


@pytest.fixture
def http(monkeypatch, tmp_path):
    database = tmp_path / "test-only.sqlite3"
    initialize_database(database)
    repository = CollectionRepository(database)
    monkeypatch.setattr(app.state, "collection_service", CollectionService(repository, PreparationService(database)), raising=False)
    client = TestClient(app)  # no application lifespan, Key store, user DB or model
    token = client.get("/api/session").json()["session_token"]
    client.headers.update({"X-Session-Token": token})
    yield client, database
    client.close()


@pytest.mark.parametrize("field,values,indices", [
    ("experience", ["under_1", "TEST ONLY invalid", "also invalid"], [1, 2]),
    ("education", ["college", "TEST ONLY invalid"], [1]),
    ("company_size", ["TEST ONLY invalid", "20_99"], [0]),
    ("accepted_types", ["TEST ONLY invalid"], [0]),
])
def test_http_invalid_selection_positions_and_no_task(http, field, values, indices):
    client, database = http
    response = client.post("/api/collection/tasks", json={"search": {field: values}})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert error["message"] == "输入格式不正确，请检查后重试。"
    assert [issue["path"] for issue in error["issues"]] == [["search", field, i] for i in indices]
    assert all(f"第{i + 1}项" in issue["location"] for i, issue in zip(indices, error["issues"]))
    assert all(issue["message"] == "选项无效。" for issue in error["issues"])
    assert "TEST ONLY" not in response.text and "also invalid" not in response.text
    assert client.get("/api/collection/tasks/current").json() is None
    with connect(database) as cx:
        assert cx.execute("SELECT count(*) FROM collection_tasks").fetchone()[0] == 0


def test_http_multiple_fields_privacy_and_capacity_contract(http):
    client, _ = http
    response = client.post("/api/collection/tasks", json={"search": {
        "salary_band": "PRIVATE_RAW", "cities": ["PRIVATE_CITY"],
        "PRIVATE_UNKNOWN_FIELD": "PRIVATE_VALUE", "experience": ["under_1", "PRIVATE_ENUM"],
    }, "settings": {"max_batches_per_combo": 11}})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "CAPACITY_EXCEEDED" and error["message"] == "输入超过允许数量或大小。"
    assert len(error["issues"]) == 5
    assert {tuple(i["path"]) for i in error["issues"]} == {
        ("search", "salary_band"), ("search", "cities"), ("search", "field"),
        ("search", "experience", 1), ("settings", "max_batches_per_combo"),
    }
    assert "PRIVATE_" not in response.text
    assert all(set(issue) == {"path", "location", "message"} for issue in error["issues"])
    assert "ctx" not in response.text and "Value error" not in response.text


def test_http_other_endpoint_contract_and_valid_create(http):
    client, _ = http
    other = client.post("/api/candidate/import-intents", json={})
    assert other.status_code == 422
    assert other.json() == {"error": {"code": "VALIDATION_ERROR", "message": "输入格式不正确，请检查后重试。"}}
    facts = client.post("/api/candidate/facts", json={})
    assert facts.status_code == 422 and facts.json()["error"]["issues"]
    created = client.post("/api/collection/tasks", json={"search": {"experience": ["under_1", "1_3"]}})
    assert created.status_code == 200 and created.json()["search"]["experience"] == ["under_1", "1_3"]


SEARCH = SearchSnapshot(keywords=["TEST ONLY Python"], cities=["深圳"]).model_dump(mode="json")


def city_dom(value):
    city = "" if value is None else f'<div class="city-label">{value}</div>'
    controls = ''.join(f'<span data-search-filter="{field}" data-filter-code="{code}" data-selected="true">选中</span>'
                       for field, code in (("jobType", "1901"), ("salary", "0"), ("experience", "0"), ("degree", "0"), ("scale", "0")))
    return '<input data-search-keyword value="TEST ONLY Python">' + city + controls


@pytest.fixture(scope="module")
def city_page():
    root = Path(__file__).resolve().parents[2]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(root / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe"), headless=True,
                                     args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"])
        context = browser.new_context()
        context.route("**/*", lambda route: route.abort())
        page = context.new_page()
        yield page
        browser.close()


@pytest.mark.parametrize("city,expected", [(None, "unverifiable"), ("", "unverifiable"), ("城市", "unverifiable"), ("深圳", "verified"), ("广州", "mismatch"), ("深圳市", "mismatch")])
def test_shared_production_city_js(city_page, city, expected):
    assert chrome.filter_verification_script is boss.filter_verification_script
    assert native_cdp.filter_verification_script is boss.filter_verification_script
    city_page.set_content(city_dom(city))
    result = city_page.evaluate(boss.filter_verification_script(SEARCH))
    if expected == "verified":
        assert result == {"verified": True, "mismatch": [], "unverifiable": []}
    else:
        assert result["verified"] is False and result[expected] == ["city"]


@pytest.mark.parametrize("sequence,outcome,safety", [
    ([None, "城市", "深圳"], "ready", False),
    (["城市"], "BOSS_FILTER_UNVERIFIABLE", False),
    (["广州"], "BOSS_FILTER_MISMATCH:city", False),
    (["城市"], "captcha", True),
])
def test_native_bounded_city_wait_before_cards(city_page, monkeypatch, sequence, outcome, safety):
    clock = [0.0]
    monkeypatch.setattr(native_cdp, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    connector = native_cdp.NativeChromeConnector("http://127.0.0.1:19333", _test_origin="http://127.0.0.1:18743")
    connector._list_timeout = 1.2
    reads, extracts = [], []
    city_page.set_content(city_dom(None))
    monkeypatch.setattr(connector, "_navigate", lambda *args: None)
    monkeypatch.setattr(connector, "_throttle", lambda *args, **kwargs: None)
    def read(script, deadline, **kwargs):
        if script == boss.SAFETY_SCRIPT:
            return city_page.evaluate(script)
        if script == boss.LIST_EXTRACT_SCRIPT:
            extracts.append(True)
            return [{"stable_job_id": "test-only", "url": "/job_detail/test-only.html", "title": "TEST ONLY", "company": "TEST ONLY"}]
        if script == boss.LIST_END_SCRIPT:
            return False
        value = sequence[min(len(reads), len(sequence) - 1)]
        city_page.set_content(city_dom(value))
        result = city_page.evaluate(script)
        reads.append(result)
        if safety:
            city_page.set_content(city_dom(value) + '<p>验证码</p>')
        return result
    def pause(seconds, deadline):
        clock[0] += seconds
        connector._safety(deadline)
    monkeypatch.setattr(connector, "_read", read)
    monkeypatch.setattr(connector, "_pause", pause)
    if outcome == "ready":
        cards = connector.list_batch(1, SEARCH)
        assert len(cards) == 1 and len(reads) == 3 and len(extracts) == 1
    else:
        with pytest.raises(SafetySignal if safety else ValueError, match=outcome):
            connector.list_batch(1, SEARCH)
        assert not extracts
        assert clock[0] <= 1.2
        if outcome.startswith("BOSS_FILTER_MISMATCH"):
            assert len(reads) == 1
        if safety:
            assert "safety:captcha" in connector.actions
