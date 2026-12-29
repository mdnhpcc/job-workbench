from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import app, security
from backend.collection import repository as ledger
from backend.collection.connectors import native_cdp
from backend.collection.connectors.boss import (
    DETAIL_EXTRACT_SCRIPT,
    LIST_END_SCRIPT,
    LIST_EXTRACT_SCRIPT,
    SAFETY_SCRIPT,
    SCROLL_LIST_SCRIPT,
    filter_verification_script,
)
from backend.collection.schemas import CollectionSettings, CreateTaskRequest
from backend.collection.service import CollectionService
from backend.db import connect, transaction
from backend.preparation.service import PreparationService
from tests.support.collection_fixtures import card, repository, search, settings, valid_detail


def test_results_read_saved_description_in_source_order_without_changing_payload(tmp_path, monkeypatch):
    repo = repository(tmp_path)
    preparation = PreparationService(repo.path)
    task = repo.create_task("local-basic", search(), settings())
    batch_id = repo.reserve_batch(task, "legacy-batch", 60)
    job = card()
    encounter = repo.stage_card(batch_id, job, search())
    attempt_id = repo.reserve_detail(task, encounter["encounter_id"], encounter["token"], 150)
    raw = (
        "核⼼职责\r\n"
        "  1. 开发和维护接口，验证交付结果，记录服务异常。\r\n\r\n"
        "任职条件\r\n"
        "2. 熟悉接口测试、数据建模及本地文档开发。\n"
        "3. 能够定位数据差异，记录分析过程，复核交付内容并编写系统验证说明。\n"
        '<span title="跨行标签首段\r\n跨行标签末段">本行正文继续保留。\r\n'
        f"公司：{job['company']}\n"
        "电话：13800138000\n"
        "邮箱：fixture@example.test\r\n"
        "地\x01址：广州市天河区虚构路88号\r\n"
    )
    repo.store_attempt_raw(attempt_id, raw, "TEST ONLY")
    prep_id = preparation.promote(attempt_id)
    with connect(repo.path) as connection:
        payload_json = connection.execute(
            "SELECT payload_json FROM shared_jd_preparations WHERE id=?", (prep_id,)
        ).fetchone()[0]
    monkeypatch.setattr(app.state, "collection_service", CollectionService(repo, preparation), raising=False)
    client = TestClient(app)
    path = f"/api/collection/tasks/{task}/results"

    response = client.get(path)
    assert response.status_code == 200
    result, = response.json()
    assert result["payload"] == json.loads(payload_json)
    assert all(result["payload"][key] == [] for key in ("duties", "requirements", "benefits"))
    assert result["description"] == (
        "核⼼职责\r\n"
        "  1. 开发和维护接口，验证交付结果，记录服务异常。\r\n\r\n"
        "任职条件\r\n"
        "2. 熟悉接口测试、数据建模及本地文档开发。\n"
        "3. 能够定位数据差异，记录分析过程，复核交付内容并编写系统验证说明。\n"
        " \r\n本行正文继续保留。\r\n"
        "公司：[已脱敏公司]\n"
        "电话：[已脱敏联系方式]\n"
        "邮箱：[已脱敏邮箱]\r\n"
        "地址：[已脱敏地址]\r\n"
    )
    for secret in ("13800138000", "fixture@example.test", "虚构路88号", "跨行标签", "qualified_text"):
        assert secret not in response.text

    with transaction(repo.path) as connection:
        stored = connection.execute("SELECT qualified_text FROM job_detail_versions").fetchone()[0]
        assert stored == raw
        connection.execute("UPDATE job_detail_versions SET qualified_text=?", (raw + "损坏",))
    drifted = client.get(path)
    assert drifted.status_code == 409 and drifted.json()["error"]["code"] == "PREPARATION_INVALID"
    assert "description" not in drifted.text


def test_quota_settings_allow_caps_and_reject_out_of_range_at_creation(tmp_path, monkeypatch):
    repo = repository(tmp_path)
    service = CollectionService(repo, PreparationService(repo.path))
    monkeypatch.setattr(app.state, "collection_service", service, raising=False)
    client = TestClient(app, headers={"x-session-token": security.session_token})
    defaults = client.get("/api/collection/config").json()["defaults"]
    assert defaults == settings(
        refresh_existing_jobs=False,
        refresh_encounter_interval=5,
        skip_headhunter=False,
        skip_daily_or_hourly=False,
        skip_inactive_hr=False,
        filter_irrelevant_titles=False,
    )
    assert defaults == CollectionSettings().model_dump()
    path = "/api/collection/tasks"
    for field, upper in (("daily_list_limit", 150), ("daily_detail_limit", 2000)):
        for invalid in (0, upper + 1):
            response = client.post(path, json={"settings": {field: invalid}})
            assert response.status_code == 422 and response.json()["error"]["issues"][0]["path"] == ["settings", field]
    assert CollectionSettings(daily_list_limit=1, daily_detail_limit=1).daily_detail_limit == 1
    response = client.post(path, json={"settings": {"daily_list_limit": 150, "daily_detail_limit": 2000}})
    assert response.status_code == 200
    assert response.json()["settings"] == {
        **defaults, "daily_list_limit": 150, "daily_detail_limit": 2000,
    }


@pytest.mark.parametrize("at_limit", ["list", "detail"])
def test_last_daily_reservation_runs_and_next_stops_before_navigation(tmp_path, monkeypatch, at_limit):
    repo = repository(tmp_path)
    service = CollectionService(repo, PreparationService(repo.path))
    day = "2026-11-18"
    monkeypatch.setattr(ledger, "quota_date", lambda clock=None: day)
    historical_task = repo.create_task("local-basic", search(), settings())
    if at_limit == "list":
        with transaction(repo.path) as connection:
            connection.executemany(
                "INSERT INTO collection_batches(task_id,batch_key,quota_date,status,started_at) VALUES(?,?,?,'failed','TEST ONLY')",
                [(historical_task, f"seed-{index}", day) for index in range(149)],
            )
    else:
        batch_id = repo.reserve_batch(historical_task, "seed", 60)
        encounter = repo.stage_card(batch_id, card("legacy-seed"), search())
        with transaction(repo.path) as connection:
            connection.executemany(
                "INSERT INTO collection_detail_attempts(task_id,encounter_id,quota_date,status,created_at) VALUES(?,?,?,'failed','TEST ONLY')",
                [(historical_task, encounter["encounter_id"], day)] * 1999,
            )
    repo.set_status(historical_task, "completed")
    task = service.create(CreateTaskRequest(settings=CollectionSettings(
        max_batches_per_combo=2, daily_list_limit=150, daily_detail_limit=2000,
    )))

    result = service.run(task["id"])

    assert result["status"] == "paused"
    assert result["stop_reason"] == f"{at_limit.upper()}_QUOTA_REACHED"
    actions = result["cursor"]["actions"]
    assert [action for action in actions if action.startswith("list:")] == ["list:1"]
    if at_limit == "list":
        assert result["progress"]["list_used"] == 150
    else:
        assert result["progress"]["detail_used"] == 2000
        assert [action for action in actions if action.startswith("detail:")] == ["detail:fixture-python-001"]
    assert repo.task(historical_task)["settings"] == settings()


@pytest.fixture
def synthetic_clock(monkeypatch):
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(native_cdp, "time", SimpleNamespace(monotonic=lambda: clock.now))

    def wait(seconds, stopped):
        clock.now += seconds
        return stopped()

    monkeypatch.setattr(native_cdp, "interruptible_wait", wait)
    monkeypatch.setattr(native_cdp.NativeChromeConnector, "__enter__", lambda connector: connector)
    return clock


@pytest.mark.parametrize("multiplier", [1, 5])
@pytest.mark.parametrize("endpoint", ["min", "max"])
def test_native_list_scroll_and_detail_share_the_configured_multiplier(monkeypatch, synthetic_clock, multiplier, endpoint):
    clock = synthetic_clock
    connector = native_cdp.NativeChromeConnector(
        "http://127.0.0.1:9222", delay_multiplier=multiplier, _test_origin="http://127.0.0.1:8765",
    )
    script_for_filters = filter_verification_script(search())
    cards = iter(
        {**card(job_id), "url": f"/job_detail/{job_id}.html"} for job_id in ("synthetic-one", "synthetic-two")
    )
    events = []
    ranges = []

    def choose(low, high):
        ranges.append((low, high))
        return low if endpoint == "min" else high

    def rpc(worker, operation, params, deadline):
        if operation == "navigate":
            events.append((f"{worker._phase} open", clock.now, deadline))
            return None
        assert operation == "evaluate"
        script = params["script"]
        if script == SAFETY_SCRIPT:
            return ""
        if script == SCROLL_LIST_SCRIPT:
            events.append(("list scroll", clock.now, deadline))
            return None
        if script == script_for_filters:
            return {"verified": True}
        if script == LIST_EXTRACT_SCRIPT:
            return [next(cards)]
        if script == LIST_END_SCRIPT:
            return False
        assert script == DETAIL_EXTRACT_SCRIPT
        events.append(("detail read", clock.now, deadline))
        return {"raw_text": valid_detail(), "acquired_at": "TEST ONLY"}

    monkeypatch.setattr(native_cdp.random, "uniform", choose)
    monkeypatch.setattr(native_cdp.NativeChromeConnector, "_rpc", rpc)

    assert connector.list_batch(1, search())[0].stable_job_id == "synthetic-one"
    assert connector.list_batch(2, search())[0].stable_job_id == "synthetic-two"
    assert connector.detail("synthetic-one").raw_text == valid_detail()

    assert ranges == [(2, 5), (2, 5), (4, 10)]
    list_wait = (2 if endpoint == "min" else 5) * multiplier
    detail_wait = (4 if endpoint == "min" else 10) * multiplier
    list_budget = max(30.0, 20 * multiplier)
    detail_budget = max(30.0, 22 * multiplier)
    detail_open_at = 2 * list_wait + detail_wait
    detail_deadline = detail_open_at + detail_budget
    assert events == [
        ("list open", list_wait, list_wait + list_budget),
        ("list scroll", 2 * list_wait, 2 * list_wait + list_budget),
        ("detail open", detail_open_at, detail_deadline),
        ("detail read", detail_open_at + 4 * multiplier, detail_deadline),
    ]
    if endpoint == "max":
        assert detail_deadline - clock.now == detail_budget - 4 * multiplier


def test_native_detail_stops_polling_at_original_attempt_deadline(monkeypatch, synthetic_clock):
    clock = synthetic_clock
    connector = native_cdp.NativeChromeConnector("http://127.0.0.1:9222", _test_origin="http://127.0.0.1:8765", delay_multiplier=1)
    polls = []

    def rpc(_worker, operation, params, deadline):
        assert clock.now < deadline
        if operation == "navigate":
            assert deadline == 40.0
            return None
        if params["script"] == SAFETY_SCRIPT:
            return ""
        assert params["script"] == DETAIL_EXTRACT_SCRIPT
        assert deadline == 40.0
        polls.append(clock.now)
        return {"raw_text": "等待内容", "acquired_at": "TEST ONLY"}

    monkeypatch.setattr(native_cdp.random, "uniform", lambda low, high: high)
    monkeypatch.setattr(native_cdp.NativeChromeConnector, "_rpc", rpc)
    with pytest.raises(TimeoutError, match="BOSS_PAGE_TIMEOUT"):
        connector.detail("synthetic")
    assert clock.now == 40.0 and polls[0] == 14 and polls[-1] < 40.0


@pytest.mark.parametrize("phase", ["list", "detail"])
@pytest.mark.parametrize("stop_kind", ["cancel", "safety"])
def test_native_pre_navigation_wait_stops_for_cancel_or_safety(monkeypatch, synthetic_clock, phase, stop_kind):
    clock = synthetic_clock
    connector = native_cdp.NativeChromeConnector(
        "http://127.0.0.1:9222", delay_multiplier=5,
        stopped=lambda: stop_kind == "cancel" and clock.now >= .2,
        _test_origin="http://127.0.0.1:8765",
    )
    safety_checks = []

    def rpc(_worker, operation, params, deadline):
        assert operation == "evaluate" and params["script"] == SAFETY_SCRIPT
        safety_checks.append(clock.now)
        return "captcha" if stop_kind == "safety" and clock.now >= .2 else ""

    monkeypatch.setattr(native_cdp.random, "uniform", lambda low, high: high)
    monkeypatch.setattr(native_cdp.NativeChromeConnector, "_rpc", rpc)
    error_type, message = (
        (RuntimeError, "COLLECTION_STOPPED") if stop_kind == "cancel" else (native_cdp.SafetySignal, "captcha")
    )
    with pytest.raises(error_type, match=message):
        if phase == "list":
            connector.list_batch(1, search())
        else:
            connector.detail("synthetic")
    if stop_kind == "cancel":
        assert clock.now == .2
        assert safety_checks == [0]
    else:
        confirmed_at = .2 + connector._risk_confirm_delay
        assert clock.now == pytest.approx(confirmed_at)
        assert safety_checks == [0, .2, pytest.approx(confirmed_at)]
