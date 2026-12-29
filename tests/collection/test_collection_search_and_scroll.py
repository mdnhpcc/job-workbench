"""TEST ONLY: fresh DBs, synthetic pages and owned offline Chromium.

No protected test import/discovery, saved runtime, real platform or model access.
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from playwright.sync_api import sync_playwright

pytestmark = pytest.mark.slow

from backend.collection.connectors import native_cdp
from backend.collection.connectors.boss import (
    LIST_EXTRACT_SCRIPT, LIST_END_SCRIPT, SCROLL_LIST_SCRIPT, SAFETY_SCRIPT,
    build_search_parameters, filter_verification_script, require_verified_filters,
)
from backend.collection.connectors.fixture import InMemoryFixtureConnector, SafetySignal
from backend.collection.filters import prefilter
from backend.collection.routes import config
from backend.collection.runner import CollectionRunner
from backend.collection.schemas import Card, CollectionSettings, SearchSnapshot
from backend.collection.search_filters import selected_filters
from backend.db import connect
from backend.preparation.service import PreparationService
from tests.support.collection_fixtures import card, repository, search, settings


def representative():
    return SearchSnapshot(keywords=["ai 全栈"], cities=["深圳"], salary_band="10_20k",
        experience=["under_1", "1_3", "under_1"], education=["college", "bachelor"],
        company_size=["20_99", "100_499"]).model_dump(mode="json")


@pytest.mark.parametrize("field,value", [
    ("keywords", ["A", "B"]), ("cities", ["广州", "深圳"]), ("cities", ["火星"]),
    ("accepted_types", ["wrong"]), ("accepted_types", ["full_time", "part_time"]),
    ("salary_band", "bogus"), ("experience", ["bogus"]), ("education", ["bogus"]),
    ("company_size", ["bogus"]), ("experience", "不限"), ("minimum_salary_k", 10),
])
def test_invalid_values_have_field_location(field, value):
    with pytest.raises(ValidationError) as caught:
        SearchSnapshot.model_validate({field: value})
    assert caught.value.errors()[0]["loc"][0] == field


def test_complete_catalog_mapping_and_unrestricted_are_explicit(tmp_path):
    snapshot = representative()
    assert snapshot["keywords"] == ["ai 全栈"] and snapshot["experience"] == ["under_1", "1_3"]
    assert build_search_parameters(snapshot, 9) == {
        "query": "ai 全栈", "city": "101280600", "jobType": "1901", "salary": "405",
        "experience": "103,104", "degree": "202,203", "scale": "302,303",
    }
    unrestricted = SearchSnapshot(accepted_types=[], experience=[], education=[]).model_dump(mode="json")
    assert build_search_parameters(unrestricted, 1) == {"query": "Python", "city": "101280100"}
    actual_categories = SearchSnapshot(experience=["any_experience", "1_3"], education=["any_degree", "bachelor"]).model_dump(mode="json")
    assert build_search_parameters(actual_categories, 1)["experience"] == "101,104"
    assert build_search_parameters(actual_categories, 1)["degree"] == "201,203"
    assert prefilter(card(salary="1-2K", city="", employment_type="unknown"), snapshot)[0]
    options = config(SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(collection_service=SimpleNamespace(repository=repository(tmp_path))))))
    assert set(options) >= {"mode", "real_boss_authorized", "cities", "defaults", "options"}
    assert options["defaults"] == settings(
        refresh_existing_jobs=False,
        refresh_encounter_interval=5,
        skip_headhunter=False,
        skip_daily_or_hourly=False,
        skip_inactive_hr=False,
        filter_irrelevant_titles=False,
    )
    assert options["limits"]["max_batches_per_combo"] == {"min": 1, "max": 10}
    assert set(options["options"]) == {"accepted_types", "salary_band", "experience", "education", "company_size"}
    assert CollectionSettings(max_batches_per_combo=10).max_batches_per_combo == 10
    with pytest.raises(ValidationError):
        CollectionSettings(max_batches_per_combo=11)


def test_legacy_is_readable_but_never_opened_or_rewritten(tmp_path):
    repo = repository(tmp_path)
    legacy = {"keywords": ["A", "B"], "cities": ["广州"], "minimum_salary_k": 10, "experience": "不限"}
    task = repo.create_task("local-basic", legacy, settings())
    result = CollectionRunner(repo, PreparationService(repo.path), lambda _: pytest.fail("legacy must not connect")).run(task)
    assert result["status"] == "failed" and result["stop_reason"] == "LEGACY_SEARCH_REQUIRES_NEW_TASK"
    assert repo.task(task)["search"] == legacy and result["counts"]["batches"] == 0


class Overlap(InMemoryFixtureConnector):
    def __init__(self, fixture_id, *, state="confirmed_end", pause=None):
        super().__init__(fixture_id)
        self.batches = []
        self.end_state = state
        self.pause = pause

    def list_batch(self, number, snapshot):
        self.batches.append(number)
        self.list_state = self.end_state if number == 3 else "advanced"
        values = {1: ["overlap-a", "overlap-b"], 2: ["overlap-b", "overlap-c"], 3: []}[number]
        return [Card.model_validate({**card(value), "url": f"/job_detail/{value}.html"}) for value in values]

    def detail(self, identifier):
        result = super().detail(identifier)
        if self.pause:
            self.pause()
            self.pause = None
        return result


@pytest.mark.parametrize("state,status,reason", [
    ("confirmed_end", "completed", "confirmed_site_end"),
    ("no_progress", "paused", "list_no_progress_end_unknown"),
])
def test_overlapping_batches_store_new_ids_once_and_distinguish_end(tmp_path, state, status, reason):
    repo = repository(tmp_path)
    # Use the fixture city while retaining all representative platform filters.
    task_search = representative()
    task_search["cities"] = ["广州"]
    task = repo.create_task("local-basic", task_search, settings())
    connector = Overlap("local-basic", state=state)
    result = CollectionRunner(repo, PreparationService(repo.path), lambda _: connector).run(task)
    assert (result["status"], result["stop_reason"]) == (status, reason)
    assert result["counts"]["scanned"] == result["counts"]["detail_success"] == 3
    assert connector.batches == [1, 2, 3] and len(repo.results(task)) == 3
    assert repo.task(task)["search"] == task_search


def test_batch_cap_and_list_quota_are_not_confirmed_end(tmp_path):
    repo = repository(tmp_path)
    task = repo.create_task("local-basic", search(), settings(max_batches_per_combo=1))
    result = CollectionRunner(repo, PreparationService(repo.path), Overlap).run(task)
    assert result["stop_reason"] == "batch_limit_end_unknown" and result["status"] == "completed"
    second = repo.create_task("local-basic", search(), settings(daily_list_limit=1))
    result = CollectionRunner(repo, PreparationService(repo.path), Overlap).run(second)
    assert result["status"] == "paused" and result["stop_reason"] == "LIST_QUOTA_REACHED"
    assert result["counts"]["batches"] == 0


def test_resume_processes_due_before_list_and_restoration_consumes_quota(tmp_path):
    repo = repository(tmp_path)
    snapshot = search()
    task = repo.create_task("local-basic", snapshot, settings(max_batches_per_combo=3))
    first = Overlap("local-basic", pause=lambda: repo.set_status(task, "paused", "user_paused"))
    runner = CollectionRunner(repo, PreparationService(repo.path), lambda _: first)
    assert runner.run(task)["status"] == "paused"
    assert len(repo.due_encounters(task)) == 2  # raw read happened before safe promotion
    order = []
    class Resumed(Overlap):
        def detail(self, identifier):
            order.append("detail")
            return super().detail(identifier)
        def list_batch(self, number, snapshot):
            order.append(f"list:{number}")
            return super().list_batch(number, snapshot)
    second = Resumed("local-basic")
    result = CollectionRunner(repo, PreparationService(repo.path), lambda _: second).run(task, continued=True)
    assert result["stop_reason"] == "confirmed_site_end" and result["continued_count"] == 1
    assert order[:3] == ["detail", "detail", "list:1"]
    assert result["counts"]["batches"] == 4 and result["counts"]["detail_success"] == 3
    assert result["search"] == snapshot and result["progress"]["completed_batches"] == 3
    with connect(repo.path) as cx:
        assert cx.execute("SELECT count(*) FROM collection_batches WHERE batch_key LIKE 'restore:%'").fetchone()[0] == 1
        assert cx.execute("SELECT count(*) FROM collection_batch_encounters").fetchone()[0] == 3


def test_same_task_overlap_preserves_cross_task_fifth_refresh(tmp_path):
    repo = repository(tmp_path)
    due = []
    for number in range(1, 7):
        task = repo.create_task("local-basic", search(), settings())
        for batch_number in (1, 2):
            batch = repo.reserve_batch(task, f"TEST ONLY {batch_number}", 60)
            encounter = repo.stage_card(batch, card(), search())
            repo.finish_batch(batch)
            assert encounter["inserted"] == (batch_number == 1)
        if repo.due_encounters(task):
            due.append(number)
        repo.set_status(task, "completed", "TEST ONLY")
    assert due == [1, 6]


def test_native_list_initializes_once_scrolls_original_and_returns_only_new_ids(monkeypatch):
    monkeypatch.setattr(native_cdp.NativeChromeConnector, "_throttle", lambda *args, **kwargs: None)
    connector = native_cdp.NativeChromeConnector("http://127.0.0.1:9222")
    navigations, scrolls = [], []
    number = [0]
    monkeypatch.setattr(connector, "_navigate", lambda url, deadline: navigations.append(url))
    def read(script, deadline, **kwargs):
        assert deadline > native_cdp.time.monotonic()
        if script == SAFETY_SCRIPT: return ""
        if script == SCROLL_LIST_SCRIPT:
            scrolls.append(script); number[0] += 1; return True
        if script == LIST_END_SCRIPT: return number[0] == 2
        if script == LIST_EXTRACT_SCRIPT:
            ids = ["a", "b"] if number[0] == 0 else ["b", "c"]
            return [{**card(i), "url": f"/job_detail/{i}.html"} for i in ids]
        return {"verified": True, "mismatch": [], "unverifiable": []}
    monkeypatch.setattr(connector, "_read", read)
    assert [c.stable_job_id for c in connector.list_batch(1, search())] == ["a", "b"]
    assert [c.stable_job_id for c in connector.list_batch(2, search())] == ["c"]
    assert connector.list_batch(3, search()) == [] and connector.list_state == "confirmed_end"
    assert len(navigations) == 1 and "page=" not in navigations[0] and len(scrolls) == 2


def test_native_mismatch_stops_before_cards_and_blank_is_unknown(monkeypatch):
    monkeypatch.setattr(native_cdp.NativeChromeConnector, "_throttle", lambda *args, **kwargs: None)
    for verified in (False, True):
        connector = native_cdp.NativeChromeConnector("http://127.0.0.1:9222")
        connector._list_timeout = .35
        reads = []
        monkeypatch.setattr(connector, "_navigate", lambda *args: None)
        def read(script, deadline, **kwargs):
            reads.append(script)
            if script == SAFETY_SCRIPT: return ""
            if script == LIST_EXTRACT_SCRIPT: return []
            if script == LIST_END_SCRIPT: return False
            return {"verified": verified, "mismatch": [] if verified else ["experience"], "unverifiable": []}
        monkeypatch.setattr(connector, "_read", read)
        if verified:
            assert connector.list_batch(1, search()) == [] and connector.list_state == "no_progress"
        else:
            with pytest.raises(ValueError, match="BOSS_FILTER_MISMATCH:experience"):
                connector.list_batch(1, search())
            assert LIST_EXTRACT_SCRIPT not in reads


def test_native_detail_reuses_separate_owned_worker_before_any_list(monkeypatch):
    owner = native_cdp.NativeChromeConnector("http://127.0.0.1:9222")
    events = []
    class Worker:
        actions, requests, blocked_requests = [], [], []
        request_count = blocked_request_count = 0
        cleanup_error = None
        def __init__(self, url, **kwargs): events.append(("new", url))
        def __enter__(self): events.append("enter"); return self
        def _detail_on_page(self, identifier): events.append(identifier); return identifier
        def __exit__(self, *args): events.append("close")
    monkeypatch.setattr(native_cdp, "NativeChromeConnector", Worker)
    assert owner.detail("a") == "a" and owner.detail("b") == "b"
    assert owner._list_search is None and events == [("new", owner.cdp_url), "enter", "a", "b"]
    owner.__exit__()
    assert events[-1] == "close"


def test_actual_selected_dom_is_required_not_query_parameters():
    root = Path(__file__).resolve().parents[2]
    snapshot = representative()
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=str(root / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe"), headless=True,
            args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"])
        try:
            page = browser.new_page()
            html = '<input class="search-input" value="ai 全栈"><span class="city-label">深圳</span><div class="condition-filter-select">'
            for field, values in selected_filters(snapshot).items():
                control_field = "exp" if field == "experience" else field
                html += ''.join(f'<a ka="search-list-{control_field}-{code}" class="active">{label}</a>' for label, code in values or [("不限", "0")])
            page.set_content(html + '</div>')
            require_verified_filters(page.evaluate(filter_verification_script(snapshot)))
            page.evaluate("() => document.querySelector('[ka$=\"-103\"]').classList.remove('active')")
            with pytest.raises(ValueError, match="BOSS_FILTER_MISMATCH:experience"):
                require_verified_filters(page.evaluate(filter_verification_script(snapshot)))
            page.set_content('<div>loading</div>')
            with pytest.raises(ValueError, match="BOSS_FILTER_UNVERIFIABLE"):
                require_verified_filters(page.evaluate(filter_verification_script(snapshot)))
        finally:
            browser.close()
