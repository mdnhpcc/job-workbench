from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

from backend.app import app, security
from backend.collection.connectors import boss, native_cdp
from backend.collection.connectors.boss import (
    DETAIL_EXTRACT_SCRIPT,
    EMPTY_LIST_SCRIPT,
    EMPTY_SHELL_SCRIPT,
    LIST_END_SCRIPT,
    LIST_EXTRACT_SCRIPT,
    SAFETY_SCRIPT,
    SCROLL_LIST_SCRIPT,
)
from backend.collection.connectors.fixture import InMemoryFixtureConnector, SafetySignal
from backend.collection.filters import is_inactive_hr_status
from backend.collection.runner import CollectionRunner
from backend.collection.schemas import Card, CollectionSettings, CreateTaskRequest, Detail
from backend.collection.service import CollectionRiskCooldownActive, CollectionService
from backend.db import connect
from backend.job_bindings import get_job_chat_binding
from backend.observability import RuntimeObservability
from backend.preparation.service import PreparationService
from backend.settings.risk_cooldown import RiskCooldownStore
from tests.support.collection_fixtures import card, repository, search, settings, valid_detail

ROOT = Path(__file__).resolve().parents[2]
BROWSER = ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe"


def test_is_inactive_hr_status_rules() -> None:
    for active in (
        "",
        "   ",
        "在线",
        "刚刚活跃",
        "今日活跃",
        "本日活跃",
        "昨日活跃",
        "本周活跃",
        "本月活跃",
        "3日内活跃",
        "7天内活跃",
        "30天内活跃",
        "1周内活跃",
        "2周内活跃",
        "两周前活跃",
        "4周内活跃",
        "1月内活跃",
        "1个月内活跃",
        "近1个月活跃",
    ):
        assert is_inactive_hr_status(active) is False, active

    for inactive in (
        "2月内活跃",
        "2个月内活跃",
        "3月内活跃",
        "3个月内活跃",
        "4月内活跃",
        "近2个月活跃",
        "近半年活跃",
        "半年内活跃",
        "1个月前活跃",
        "2个月前活跃",
        "3个月前活跃",
        "4个月前活跃",
        "6个月前活跃",
        "9个月前活跃",
        "三个月前活跃",
        "半年前活跃",
        "数月前活跃",
        "近一年活跃",
        "一年内活跃",
        "一年前活跃",
        "1年前活跃",
        "2年前活跃",
        "两年前活跃",
        "45天前活跃",
        "5周前活跃",
        "长期未活跃",
    ):
        assert is_inactive_hr_status(inactive) is True, inactive


@pytest.mark.slow
def test_boss_scripts_null_safety_hr_extraction_and_empty_shell_in_chromium() -> None:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=str(BROWSER),
            headless=True,
            args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"],
        )
        try:
            context = browser.new_context()
            context.route("**/*", lambda route: route.abort())
            page = context.new_page()

            # 1. Null-body / blank document safety for every injected script
            page.set_content("<html><head><title>空文档</title></head><body></body></html>")
            page.evaluate("() => { document.body && document.body.remove(); }")
            assert page.evaluate(LIST_EXTRACT_SCRIPT) == []
            detail_empty = Detail.model_validate(page.evaluate(DETAIL_EXTRACT_SCRIPT))
            assert detail_empty.raw_text == "" and detail_empty.hr_name == ""
            assert page.evaluate(EMPTY_LIST_SCRIPT) is False
            assert page.evaluate(LIST_END_SCRIPT) is False
            assert page.evaluate(SCROLL_LIST_SCRIPT) in (True, False)
            assert page.evaluate(SAFETY_SCRIPT) == ""
            assert page.evaluate(EMPTY_SHELL_SCRIPT) is False

            # 2. HR extraction on standard BOSS detail markup (strips active text from .name)
            page.set_content(
                """
                <html><body>
                  <div class="info-primary"><h1>Python 后端</h1><span class="salary">15-20K</span></div>
                  <div class="job-sec-text">岗位职责：负责本地工作台后端与数据一致性验证开发，覆盖自动化测试。</div>
                  <div class="job-boss-info">
                    <h2 class="name">张女士<span class="boss-active-time">刚刚活跃</span></h2>
                    <div class="boss-info-attr">星河科技<em class="vdot">·</em>招聘经理</div>
                  </div>
                </body></html>
                """
            )
            d1 = Detail.model_validate(page.evaluate(DETAIL_EXTRACT_SCRIPT))
            assert d1.hr_name == "张女士"
            assert d1.hr_title == "招聘经理"
            assert d1.hr_active == "刚刚活跃"

            # 3. Online tag & single-span combined text
            page.set_content(
                """
                <html><body>
                  <div class="job-sec-text">岗位职责：负责核心研发与自动化测试，保障系统稳定运行与质量验收。</div>
                  <div class="job-boss-info">
                    <h2 class="name">李先生<span class="boss-online-tag">在线</span></h2>
                    <div class="boss-info-attr">技术总监</div>
                  </div>
                </body></html>
                """
            )
            d2 = Detail.model_validate(page.evaluate(DETAIL_EXTRACT_SCRIPT))
            assert d2.hr_name == "李先生"
            assert d2.hr_title == "技术总监"
            assert d2.hr_active == "在线"

            # 4. Fixture data-hr-* attributes with inactive status
            page.set_content(
                """
                <html><body>
                  <div data-job-detail>岗位职责：负责核心服务开发与自动化测试，保障平台数据质量。</div>
                  <div class="job-boss-info" data-hr-name="王经理 · 半年前活跃" data-hr-title="资深HRBP" data-hr-active="半年前活跃"></div>
                </body></html>
                """
            )
            d3 = Detail.model_validate(page.evaluate(DETAIL_EXTRACT_SCRIPT))
            assert d3.hr_name == "王经理"
            assert d3.hr_title == "资深HRBP"
            assert d3.hr_active == "半年前活跃"

            # 5. EMPTY_SHELL_SCRIPT detection matrix
            page.set_content("<html><head><title>【广州Python招聘信息】-BOSS直聘</title></head><body><div class='header'>BOSS直聘</div></body></html>")
            assert page.evaluate(EMPTY_SHELL_SCRIPT) is True

            # Has visible job card -> NOT empty shell
            page.set_content("<html><head><title>【广州Python招聘信息】-BOSS直聘</title></head><body><div class='job-card-wrap'>岗位卡片</div></body></html>")
            assert page.evaluate(EMPTY_SHELL_SCRIPT) is False

            # Has visible [data-search-empty] -> NOT empty shell
            page.set_content("<html><head><title>【广州Python招聘信息】-BOSS直聘</title></head><body><div data-search-empty>暂无相关职位</div></body></html>")
            assert page.evaluate(EMPTY_SHELL_SCRIPT) is False

            # Long body text >= 500 non-whitespace chars -> NOT empty shell
            long_text = "招聘信息正文" * 100
            page.set_content(f"<html><head><title>【广州Python招聘信息】-BOSS直聘</title></head><body><div>{long_text}</div></body></html>")
            assert page.evaluate(EMPTY_SHELL_SCRIPT) is False
        finally:
            browser.close()


def test_native_detail_runtime_exception_recycles_logs_diagnostic_and_breaks_at_three(tmp_path: Path, monkeypatch) -> None:
    # 1. Verify NativeChromeConnector.detail converts RUNTIME_EXCEPTION to DetailPageRuntimeError without setting terminal_error
    connector = native_cdp.NativeChromeConnector("http://127.0.0.1:9222", risk_confirm_delay=0)
    recycled = []

    class _FakeWorker:
        actions = ['runtime_exception:{"check":"detail_extract","type":"TypeError","line":12,"column":34}']
        requests: list[str] = []
        blocked_requests: list[str] = []
        request_count = 0
        blocked_request_count = 0
        cleanup_error = None
        first_signal = None
        preserve_list_tab = False
        last_runtime_exception = {"check": "detail_extract", "type": "TypeError", "line": 12, "column": 34}

        def _detail_on_page(self, _job_id: str):
            raise native_cdp.ConnectorTerminalError("RUNTIME_EXCEPTION", "evaluate")

        def __exit__(self, *_args):
            recycled.append(True)

    connector._detail_worker = _FakeWorker()
    with pytest.raises(native_cdp.DetailPageRuntimeError) as caught:
        connector.detail("job-runtime-1")
    assert caught.value.reason == "detail_runtime_exception"
    assert caught.value.diagnostic == {"check": "detail_extract", "type": "TypeError", "line": 12, "column": 34}
    assert connector.terminal_error is None
    assert connector._detail_worker is None
    assert recycled == [True]
    assert "detail_runtime_exception:job-runtime-1" in connector.actions

    # 2. Verify runner logs sanitized safety_audit, continues on 1 failure, and circuit-breaks on 3 consecutive failures
    class _RuntimeFaultConnector(InMemoryFixtureConnector):
        paces_requests = True

        def __init__(self, fail_ids: set[str], ids: list[str]):
            super().__init__("local-basic")
            self.fail_ids = fail_ids
            self.ids = ids

        def list_batch(self, batch_number: int, _search: dict):
            self.list_state = "confirmed_end"
            if batch_number > 1:
                return []
            return [Card.model_validate({**card(jid), "url": f"/job_detail/{jid}.html"}) for jid in self.ids]

        def detail(self, stable_job_id: str) -> Detail:
            if stable_job_id in self.fail_ids:
                raise native_cdp.DetailPageRuntimeError(
                    "detail_runtime_exception",
                    diagnostic={"check": "detail_extract", "type": "TypeError", "line": 7, "column": 19},
                )
            return Detail(raw_text=valid_detail(), acquired_at=datetime.now(timezone.utc).isoformat())

    rt = tmp_path / "rt-diag"
    rt.mkdir()
    obs = RuntimeObservability(rt)
    repo = repository(tmp_path / "single")
    tid1 = repo.create_task("local-basic", search(), settings(max_batches_per_combo=1))
    res1 = CollectionRunner(
        repo,
        PreparationService(repo.path),
        lambda _: _RuntimeFaultConnector({"j1"}, ["j1", "j2"]),
        observability=obs,
    ).run(tid1)
    assert res1["status"] == "completed"
    assert res1["counts"]["detail_failed"] == 1
    assert res1["counts"]["detail_success"] == 1

    log_lines = [json.loads(line) for line in (rt / "logs" / "runtime-events.jsonl").read_text(encoding="utf-8").splitlines()]
    diag_events = [e for e in log_lines if e.get("event_kind") == "detail_runtime_exception"]
    assert len(diag_events) == 1
    assert diag_events[0]["script_check"] == "detail_extract"
    assert diag_events[0]["js_error_type"] == "TypeError"
    assert diag_events[0]["js_line"] == 7
    assert diag_events[0]["js_column"] == 19

    # 3 consecutive failures -> recoverable interruption
    repo2 = repository(tmp_path / "triple")
    tid2 = repo2.create_task("local-basic", search(), settings(max_batches_per_combo=1))
    res2 = CollectionRunner(
        repo2,
        PreparationService(repo2.path),
        lambda _: _RuntimeFaultConnector({"j1", "j2", "j3"}, ["j1", "j2", "j3", "j4"]),
        observability=obs,
    ).run(tid2)
    assert res2["status"] == "interrupted"
    assert res2["stop_reason"] == "consecutive_detail_runtime_errors"
    assert res2["counts"]["detail_failed"] == 3
    assert res2["counts"]["detail_success"] == 0


def test_native_safety_secondary_confirmation_transient_vs_persistent(monkeypatch) -> None:
    clock = [0.0]
    monkeypatch.setattr(native_cdp, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def fake_wait(seconds: float, stopped) -> bool:
        clock[0] += seconds
        return stopped()

    monkeypatch.setattr(native_cdp, "interruptible_wait", fake_wait)

    # Transient signal clears on 2nd check -> does NOT raise
    c_transient = native_cdp.NativeChromeConnector("http://127.0.0.1:9222", risk_confirm_delay=0.35)
    responses = iter(["rate_limit", ""])
    monkeypatch.setattr(c_transient, "_read", lambda script, _deadline: next(responses))
    c_transient._safety(10.0)
    assert clock[0] == pytest.approx(0.35)
    assert "safety_transient_cleared:rate_limit" in c_transient.actions

    # Persistent signal remains on 2nd check -> raises SafetySignal
    clock[0] = 0.0
    c_persistent = native_cdp.NativeChromeConnector("http://127.0.0.1:9222", risk_confirm_delay=0.35)
    responses2 = iter(["captcha", "captcha"])
    monkeypatch.setattr(c_persistent, "_read", lambda script, _deadline: next(responses2))
    with pytest.raises(SafetySignal, match="captcha"):
        c_persistent._safety(10.0)
    assert clock[0] == pytest.approx(0.35)
    assert "safety:captcha" in c_persistent.actions


def test_empty_shell_sets_list_state_and_pauses_task_safely(tmp_path: Path, monkeypatch) -> None:
    # 1. NativeChromeConnector detects empty shell on list_batch timeout
    clock = [0.0]
    monkeypatch.setattr(native_cdp, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    connector = native_cdp.NativeChromeConnector("http://127.0.0.1:9222", risk_confirm_delay=0)
    connector._list_timeout = 0.5
    connector._owned_target_id = "target-1"
    monkeypatch.setattr(connector, "_throttle", lambda *args, **kwargs: None)
    monkeypatch.setattr(connector, "_navigate", lambda *args, **kwargs: None)
    monkeypatch.setattr(connector, "_pause", lambda seconds, _deadline: clock.__setitem__(0, clock[0] + seconds))

    def fake_read(script: str, _deadline: float, **_kwargs):
        if script == SAFETY_SCRIPT:
            return ""
        if script == EMPTY_SHELL_SCRIPT:
            return True
        if script == LIST_EXTRACT_SCRIPT:
            return []
        if script == LIST_END_SCRIPT:
            return False
        return {"verified": False, "mismatch": [], "unverifiable": ["keyword", "city"]}

    monkeypatch.setattr(connector, "_read", fake_read)
    assert connector.list_batch(1, search()) == []
    assert connector.list_state == "empty_shell"
    assert connector.can_preserve_list_tab is False
    assert "list_empty_shell:detected" in connector.actions

    # 2. CollectionRunner pauses with boss_search_empty_shell and logs empty_shell_paused
    class _EmptyShellConnector(InMemoryFixtureConnector):
        def list_batch(self, _batch_number: int, _search: dict):
            self.list_state = "empty_shell"
            return []

    rt = tmp_path / "rt-shell"
    rt.mkdir()
    obs = RuntimeObservability(rt)
    repo = repository(tmp_path / "db-shell")
    tid = repo.create_task("local-basic", search(), settings(max_batches_per_combo=1))
    result = CollectionRunner(
        repo,
        PreparationService(repo.path),
        lambda _: _EmptyShellConnector("local-basic"),
        observability=obs,
    ).run(tid)
    assert result["status"] == "paused"
    assert result["stop_reason"] == "boss_search_empty_shell"
    logs = [json.loads(line) for line in (rt / "logs" / "runtime-events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert any(entry.get("event_kind") == "empty_shell_paused" and entry.get("reason_code") == "boss_search_empty_shell" for entry in logs)


def test_inactive_hr_filter_default_off_enabled_skip_and_binding_persistence(tmp_path: Path) -> None:
    assert CollectionSettings().skip_inactive_hr is False

    class _HrConnector(InMemoryFixtureConnector):
        def list_batch(self, batch_number: int, _search: dict):
            self.list_state = "confirmed_end"
            if batch_number > 1:
                return []
            return [
                Card.model_validate({**card("hr-active"), "url": "/job_detail/hr-active.html"}),
                Card.model_validate({**card("hr-stale"), "url": "/job_detail/hr-stale.html"}),
                Card.model_validate({**card("hr-empty"), "url": "/job_detail/hr-empty.html"}),
            ]

        def detail(self, stable_job_id: str) -> Detail:
            meta = {
                "hr-active": ("张女士", "招聘经理", "刚刚活跃"),
                "hr-stale": ("李先生", "技术总监", "半年前活跃"),
                "hr-empty": ("", "", ""),
            }[stable_job_id]
            return Detail(
                raw_text=valid_detail(),
                acquired_at=datetime.now(timezone.utc).isoformat(),
                hr_name=meta[0],
                hr_title=meta[1],
                hr_active=meta[2],
            )

    # Case 1: skip_inactive_hr=False (default) keeps all 3 and persists bindings for non-empty HR info
    repo_off = repository(tmp_path / "off")
    tid_off = repo_off.create_task("local-basic", search(), settings(max_batches_per_combo=1, skip_inactive_hr=False))
    res_off = CollectionRunner(repo_off, PreparationService(repo_off.path), lambda _: _HrConnector("local-basic")).run(tid_off)
    assert res_off["counts"]["detail_success"] == 3
    assert res_off["counts"]["inactive_hr_filtered"] == 0
    with connect(repo_off.path) as cx:
        job_map = {row["stable_job_id"]: int(row["id"]) for row in cx.execute("SELECT id, stable_job_id FROM jobs")}
    assert get_job_chat_binding(repo_off.path, job_map["hr-active"])["hr_name"] == "张女士"
    assert get_job_chat_binding(repo_off.path, job_map["hr-active"])["hr_title"] == "招聘经理"
    assert get_job_chat_binding(repo_off.path, job_map["hr-active"])["hr_active"] == "刚刚活跃"
    assert get_job_chat_binding(repo_off.path, job_map["hr-stale"])["hr_active"] == "半年前活跃"
    assert get_job_chat_binding(repo_off.path, job_map["hr-empty"]) is None

    # Case 2: skip_inactive_hr=True skips hr-stale, promotes hr-active and hr-empty
    repo_on = repository(tmp_path / "on")
    tid_on = repo_on.create_task("local-basic", search(), settings(max_batches_per_combo=1, skip_inactive_hr=True))
    res_on = CollectionRunner(repo_on, PreparationService(repo_on.path), lambda _: _HrConnector("local-basic")).run(tid_on)
    assert res_on["counts"]["detail_success"] == 2
    assert res_on["counts"]["inactive_hr_filtered"] == 1
    assert res_on["counts"]["filtered"] == 1
    assert res_on["counts"]["detail_failed"] == 0
    assert {r["stable_job_id"] for r in repo_on.result_summaries(tid_on)} == {"hr-active", "hr-empty"}


def test_collection_safety_triggers_cooldown_and_blocks_create_and_run(tmp_path: Path, monkeypatch) -> None:
    rt = tmp_path / "rt-cd"
    rt.mkdir()
    cooldown = RiskCooldownStore(rt, default_minutes=15)
    obs = RuntimeObservability(rt)
    repo = repository(tmp_path / "db-cd")
    svc = CollectionService(
        repo,
        PreparationService(repo.path),
        observability=obs,
        risk_cooldown_store=cooldown,
    )

    # Trigger safety via local-safety fixture -> activates shared risk cooldown
    t1 = svc.create(CreateTaskRequest(fixture_id="local-safety"))
    res = svc.run(t1["id"])
    assert res["status"] == "failed"
    assert res["stop_reason"] == "safety_captcha"
    st = cooldown.status()
    assert st["active"] is True
    assert st["module"] == "collection"
    assert st["reason_code"] == "safety_captcha"
    assert st["remaining_minutes"] == 15

    # Active cooldown blocks both create and run at service and HTTP route levels
    with pytest.raises(CollectionRiskCooldownActive):
        svc.create(CreateTaskRequest())

    monkeypatch.setattr(app.state, "collection_service", svc, raising=False)
    client = TestClient(app, headers={"X-Session-Token": security.session_token})
    create_resp = client.post("/api/collection/tasks", json={})
    assert create_resp.status_code == 409
    assert create_resp.json()["error"]["code"] == "RISK_COOLDOWN_ACTIVE"

    # Manually clear cooldown -> creation succeeds again
    cooldown.clear()
    ok_resp = client.post("/api/collection/tasks", json={})
    assert ok_resp.status_code == 200
