from __future__ import annotations

from contextlib import closing
from html import escape
import json
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright
import pytest

pytestmark = pytest.mark.slow

from backend.collection.connectors.boss import DETAIL_EXTRACT_SCRIPT
from backend.collection.connectors.fixture import InMemoryFixtureConnector
from backend.collection.repository import sha256_text
from backend.collection.routes import router
from backend.collection.schemas import Card, Detail
from backend.collection.service import CollectionService
from backend.db import connect
from backend.preparation.service import PreparationService
from tests.support.collection_fixtures import card, repository, search, settings, valid_detail


JD = valid_detail().replace("薪资：8-15K\n", "")
PRIVATE_USE = "\ue123–\U000f0123K"


def test_detail_dom_reads_only_visible_salary_from_the_job_heading():
    browser_path = Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"]) / "chromium-1243/chrome-win64/chrome.exe"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(browser_path), headless=True)
        try:
            page = browser.new_page(offline=True)
            page.set_content(f"""
                <aside><div class="info-primary">
                  <h2>推荐岗位</h2><span class="salary">90-100K</span>
                </div></aside>
                <div class="info-primary" hidden>
                  <h1>隐藏的职位标题副本</h1><span class="salary">70-80K</span>
                </div>
                <div class="job-banner"><div class="info-primary">
                  <div class="name"><h1>全栈开发</h1>
                    <span class="salary" style="visibility:hidden">50-60K</span>
                    <span class="salary" data-visible-salary>12–20K·13薪</span>
                  </div>
                </div></div>
                <pre class="job-sec-text">{escape(JD)}</pre>
                <div class="job-sec-text" hidden>隐藏的详情</div>
                <span class="salary">正文以外的薪资</span>
            """)
            for expected in ("12–20K·13薪", "¥25–35元/小时", "面议", PRIVATE_USE):
                page.locator("[data-visible-salary]").evaluate("(el, value) => { el.innerText = value }", expected)
                detail = Detail.model_validate(page.evaluate(DETAIL_EXTRACT_SCRIPT))
                assert detail.salary == expected
                assert detail.raw_text == JD

            for change in ("el => el.hidden = true", "el => el.remove()"):
                page.locator("[data-visible-salary]").evaluate(change)
                assert Detail.model_validate(page.evaluate(DETAIL_EXTRACT_SCRIPT)).salary == ""
        finally:
            browser.close()
        assert not browser.is_connected()


def test_runner_promotes_readable_detail_or_list_salary_without_changing_encounter_or_jd(tmp_path):
    examples = {
        "monthly": ("8-15K", "12–20K·13薪", "12–20K·13薪"),
        "hourly": (PRIVATE_USE, "¥25–35元/小时", "¥25–35元/小时"),
        "negotiable": ("8-15K", "面议", "面议"),
        "list-fallback": ("8-15K", PRIVATE_USE, "8-15K"),
        "legacy-detail": ("8-15K", None, "8-15K"),
        "private-use": (PRIVATE_USE, PRIVATE_USE, ""),
        "missing": ("", " ", ""),
    }

    class SalaryFixture(InMemoryFixtureConnector):
        def list_batch(self, *_):
            return [Card.model_validate(card(key, salary=list_salary))
                    for key, (list_salary, _, _) in examples.items()]

        def detail(self, key):
            value = examples[key][1]
            if value is None:
                return Detail(raw_text=JD, acquired_at="TEST ONLY")
            return Detail(raw_text=JD, acquired_at="TEST ONLY", salary=value)

    repo = repository(tmp_path)
    app = FastAPI()
    app.include_router(router)
    app.state.collection_service = CollectionService(repo, PreparationService(repo.path), SalaryFixture)
    with TestClient(app) as client:
        created = client.post("/api/collection/tasks", json={"settings": {"max_batches_per_combo": 1}})
        created.raise_for_status()
        base = f"/api/collection/tasks/{created.json()['id']}"
        terminal = client.post(base + "/run")
        terminal.raise_for_status()
        assert terminal.json()["counts"]["detail_success"] == len(examples)
        results = client.get(base + "/results")
        results.raise_for_status()
    assert {result["stable_job_id"]: result["payload"]["salary"] for result in results.json()} == {
        key: expected for key, (_, _, expected) in examples.items()
    }

    with closing(connect(repo.path)) as db:
        sources = db.execute("""
            SELECT j.stable_job_id, d.qualified_text, d.source_sha256, d.source_summary_json,
                   p.metadata_sha256, e.card_snapshot_json, e.card_snapshot_sha256
            FROM jobs j
            JOIN job_detail_versions d ON d.id=j.current_detail_version_id
            JOIN shared_jd_preparations p ON p.id=j.current_preparation_id
            JOIN collection_detail_attempts a ON a.detail_version_id=d.id
            JOIN collection_batch_encounters e ON e.id=a.encounter_id
        """).fetchall()
    assert len(sources) == len(examples)
    for row in sources:
        list_salary, _, expected = examples[row["stable_job_id"]]
        assert row["qualified_text"] == JD
        assert row["source_sha256"] == sha256_text(JD)
        assert json.loads(row["source_summary_json"])["salary"] == expected
        assert row["metadata_sha256"] == sha256_text(row["source_summary_json"])
        assert json.loads(row["card_snapshot_json"])["salary"] == list_salary
        assert row["card_snapshot_sha256"] == sha256_text(row["card_snapshot_json"])


def test_same_jd_reuses_original_salary_metadata_and_preparation(tmp_path):
    repo = repository(tmp_path)
    preparation = PreparationService(repo.path)
    for seq in range(1, 7):
        task = repo.create_task("local-basic", search(), settings())
        batch = repo.reserve_batch(task, "first", 60)
        snapshot = card(salary="8-15K") if seq == 1 else card(salary="25–28K", experience="10年以上")
        encounter = repo.stage_card(batch, snapshot, search())
        repo.finish_batch(batch)
        if encounter["queue_status"] == "queued":
            attempt = repo.reserve_detail(task, encounter["encounter_id"], encounter["token"], 150)
            repo.store_attempt_raw(attempt, JD, "TEST ONLY")
            if seq == 1:
                original = preparation.promote(attempt)
            else:
                assert seq == 6
                assert preparation.promote(attempt, detail_salary="30–40K·14薪") == original
            repo.consume_encounter(encounter["encounter_id"])
        repo.set_status(task, "completed")

    result, = repo.results(task)
    assert result["payload"]["salary"] == "8-15K"
    assert result["payload"]["experience"] == "3-5年"
    assert preparation.rebuild_current(result["id"]) == original
    with closing(connect(repo.path)) as db:
        summary, = db.execute("SELECT source_summary_json FROM job_detail_versions").fetchone()
        metadata_hash, = db.execute("SELECT metadata_sha256 FROM shared_jd_preparations").fetchone()
        assert db.execute("SELECT count(*) FROM job_detail_versions").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM shared_jd_preparations").fetchone()[0] == 1
    assert json.loads(summary)["salary"] == "8-15K"
    assert sha256_text(summary) == metadata_hash
