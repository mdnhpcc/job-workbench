from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import threading
import time

import pytest
from playwright.sync_api import sync_playwright

pytestmark = pytest.mark.slow

from backend.collection import runner
from backend.collection.connectors.boss import DETAIL_EXTRACT_SCRIPT, LIST_EXTRACT_SCRIPT
from backend.collection.connectors.fixture import SafetySignal
from backend.collection.connectors.native_cdp import NativeChromeConnector
from backend.collection.filters import is_daily_or_hourly_salary, is_headhunter_or_agency, prefilter
from backend.collection.runner import CollectionRunner
from backend.collection.schemas import Card, CollectionSettings, Detail
from backend.db import connect, transaction
from backend.preparation.extractor import extract
from backend.preparation.schemas import CLEANING_VERSION, PARSER_VERSION
from backend.preparation.service import PreparationService
from backend.reviews.repository import ReviewRepository
from tests.support.collection_fixtures import card, repository, search, settings, valid_detail
from tests.support.review_fixtures import facts, preferences, valid_response
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import candidate_selection_for_facts
from backend.reviews.contract import validate_review_response
from backend.reviews.input_builder import sha256_text


ROOT = Path(__file__).resolve().parents[2]
BROWSER = ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe"


class _BatchBPages(BaseHTTPRequestHandler):
    routes: dict[str, tuple[int, dict[str, str], str]] = {}

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        entry = type(self).routes.get(path)
        if entry is None:
            self.send_error(404)
            return
        status, headers, body = entry
        data = body.encode("utf-8")
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        if status == 200:
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if status == 200:
            self.wfile.write(data)

    def log_message(self, *_):
        pass


@pytest.fixture
def local_batch_b_browser(tmp_path):
    profile = tmp_path / "owned-chrome-profile"
    profile.mkdir()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _BatchBPages)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    process = subprocess.Popen(
        [
            str(BROWSER),
            f"--user-data-dir={profile}",
            "--remote-debugging-port=0",
            "--headless=new",
            "--no-first-run",
            "--no-sandbox",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-sync",
            "--disable-default-apps",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        active = profile / "DevToolsActivePort"
        deadline = time.monotonic() + 10
        while not active.exists() and time.monotonic() < deadline:
            assert process.poll() is None
            time.sleep(0.05)
        assert active.exists()
        port = int(active.read_text().splitlines()[0])
        yield f"http://127.0.0.1:{port}", f"http://127.0.0.1:{server.server_port}"
    finally:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=1)
        server.shutdown()
        server.server_close()


def test_closed_offline_redirect_home_skip_updates_active_job_and_preserves_safety(
    local_batch_b_browser, tmp_path, monkeypatch
):
    cdp, origin = local_batch_b_browser
    _BatchBPages.routes = {
        "/web/geek/job": (
            200,
            {},
            """<html><body>
            <div data-test-filters><input data-search-keyword value='Python'><span data-selected-city='广州'>广州</span><span data-search-filter='jobType' data-filter-code='1901' data-selected='true'>全职</span></div>
            <article data-job-card data-job-id='closed-1' data-job-type='full_time'>
              <a href='/job_detail/closed-1.html'>岗位</a><span data-title>Python 后端工程师</span>
              <span data-company>虚构关停科技</span><span data-city>广州</span><span data-salary>15-20K</span>
            </article>
            <article data-job-card data-job-id='notfound-2' data-job-type='full_time'>
              <a href='/job_detail/notfound-2.html'>岗位</a><span data-title>Python 开发</span>
              <span data-company>虚构消失科技</span><span data-city>广州</span><span data-salary>15-20K</span>
            </article>
            <article data-job-card data-job-id='redir-3' data-job-type='full_time'>
              <a href='/job_detail/redir-3.html'>岗位</a><span data-title>Python 平台工程师</span>
              <span data-company>虚构跳转科技</span><span data-city>广州</span><span data-salary>15-20K</span>
            </article>
            <article data-job-card data-job-id='good-4' data-job-type='full_time'>
              <a href='/job_detail/good-4.html'>岗位</a><span data-title>Python 正常岗位</span>
              <span data-company>虚构正常科技</span><span data-city>广州</span><span data-salary>18-25K</span>
            </article>
            <article data-job-card data-job-id='falsepos-5' data-job-type='full_time'>
              <a href='/job_detail/falsepos-5.html'>岗位</a><span data-title>Python 服务下线改造工程师</span>
              <span data-company>虚构正常科技二</span><span data-city>广州</span><span data-salary>16-22K</span>
              <span data-experience>3-5年</span><span data-education>本科</span>
            </article>
            </body></html>""",
        ),
        "/job_detail/closed-1.html": (200, {}, "<html><body><div class='job-status'>职位已关闭</div></body></html>"),
        "/job_detail/notfound-2.html": (200, {}, "<html><body><div class='error-content'>找不到资源</div></body></html>"),
        "/job_detail/redir-3.html": (302, {"Location": "/"}, ""),
        "/job_detail/good-4.html": (
            200,
            {},
            f"<html><body><div data-job-detail>{valid_detail('虚构正常科技')}</div></body></html>",
        ),
        "/job_detail/falsepos-5.html": (
            200,
            {},
            """<html><body><pre data-job-detail>职位描述
Python 服务下线改造工程师
城市：广州
薪资：16-22K
岗位职责
1. 负责关闭旧接口、下线废弃微服务并完成平滑迁移。
2. 编写完整测试并协助上线灰度。
岗位要求
1. 熟悉 Python、FastAPI 与自动化测试。
福利待遇
双休、五险一金。
公司：虚构正常科技二</pre></body></html>""",
        ),
        "/job_detail/safety-6.html": (
            200,
            {},
            "<html><body><div>请完成安全验证</div><div class='job-status'>职位已关闭</div></body></html>",
        ),
    }

    repo = repository(tmp_path)
    # Seed closed-1 as an existing active job with a successful review to confirm availability->closed removes it from board/candidates
    with transaction(repo.path) as cx:
        existing_job_id = int(
            cx.execute(
                "INSERT INTO jobs(platform,stable_job_id,normalized_url,title,company,availability,created_at,updated_at) VALUES('boss','closed-1','https://www.zhipin.com/job_detail/closed-1.html','Python 后端工程师','虚构关停科技','active','2026-11-27','2026-11-27')"
            ).lastrowid
        )
    profiles = ProfileRepository(repo.path)
    f = facts()
    profiles.publish_fact(f, candidate_selection_for_facts(f), {"kind": "manual"}, None)
    profiles.save_preference(preferences(), None)

    created = []
    def _make(url, **kw):
        c = NativeChromeConnector(url, _test_origin=origin, **kw)
        created.append(c)
        return c
    monkeypatch.setattr(runner, "ChromeConnector", _make)
    task_id = repo.create_task(
        "local-basic",
        {**search(), "connector_mode": "chrome", "cdp_url": cdp},
        settings(max_batches_per_combo=1, delay_multiplier=1, refresh_existing_jobs=True, refresh_encounter_interval=3),
    )
    # Simulate an existing staged encounter count = 3 so closed-1 is due on refresh!
    with transaction(repo.path) as cx:
        cx.execute(
            "INSERT INTO staged_jobs(platform,stable_job_id,normalized_url,current_card_json,current_card_sha256,encounter_count,formal_job_id,created_at,updated_at) VALUES('boss','closed-1','https://www.zhipin.com/job_detail/closed-1.html','{}',?,3,?,'2026-11-27','2026-11-27')",
            (sha256_text("{}"), existing_job_id),
        )

    started = time.monotonic()
    result = CollectionRunner(repo, PreparationService(repo.path)).run(task_id)
    elapsed = time.monotonic() - started
    assert elapsed < 90  # No 22s timeout per closed/redirect job
    assert result["status"] == "completed", (
        result["stop_reason"],
        result["counts"],
        created[0].actions if created else [],
        created[0].first_signal if created else None,
        created[0]._detail_worker.first_signal if created and created[0]._detail_worker else None,
    )
    assert result["counts"]["detail_success"] == 2
    assert result["counts"]["detail_unavailable"] == 3
    assert {r["stable_job_id"] for r in repo.result_summaries(task_id)} == {"good-4", "falsepos-5"}
    with connect(repo.path) as cx:
        assert cx.execute("SELECT availability FROM jobs WHERE id=?", (existing_job_id,)).fetchone()[0] == "closed"
    assert all(c["job_ref"] != "closed-1" for c in ReviewRepository(repo.path).candidate_jobs(unscreened_only=False))

    # Safety MUST win over closed badge when both exist
    with NativeChromeConnector(cdp, _test_origin=origin, delay_multiplier=1) as c:
        with pytest.raises(SafetySignal, match="captcha"):
            c.detail("safety-6")


def test_outside_jd_benefits_and_pua_salary_dom_extraction(tmp_path):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(BROWSER), headless=True)
        try:
            page = browser.new_page(offline=True)
            page.set_content(
                """
                <div class="job-card-wrap">
                  <div class="job-card-box">
                    <a class="job-name" href="/job_detail/pua-1.html">Python 开发工程师</a>
                    <span class="company-name">虚构测试公司</span>
                    <span class="company-location">广州</span>
                    <span class="job-salary">\ue031\ue035-\ue032\ue030K</span>
                  </div>
                </div>
                """
            )
            cards = page.evaluate(LIST_EXTRACT_SCRIPT)
            assert len(cards) == 1 and cards[0]["salary"] == ""

            page.set_content(
                """
                <div class="job-banner">
                  <div class="info-primary">
                    <div class="name"><h1>Python 开发工程师</h1><span class="salary">15-20K</span></div>
                  </div>
                  <div class="job-tags">
                    <span>周末双休</span><span>全额五险一金</span><span>立即沟通</span><span>举报该职位</span>
                  </div>
                  <div class="work-time">工作时间：朝九晚六</div>
                </div>
                <div class="job-sec-text">岗位职责
1. 负责核心 Python 服务开发与接口联调，编写严谨的自动化测试。
2. 保障本地持久化事务一致性和系统可靠性。
岗位要求
1. 熟悉 Python、FastAPI 与 SQLite。</div>
                <div class="job-boss-info"><span>张经理 · 刚刚活跃</span></div>
                <aside class="similar-job"><div class="job-tags"><span>不该抓取的推荐福利</span></div></aside>
                """
            )
            detail = Detail.model_validate(page.evaluate(DETAIL_EXTRACT_SCRIPT))
            assert detail.salary == "15-20K"
            assert detail.unavailable_reason == ""
            assert "周末双休" in detail.benefits_text
            assert "全额五险一金" in detail.benefits_text
            assert "朝九晚六" in detail.benefits_text
            for unwanted in ("立即沟通", "举报该职位", "张经理", "不该抓取的推荐福利"):
                assert unwanted not in detail.benefits_text
        finally:
            browser.close()

    # Verify runner merges outside-JD benefits into preparation benefits and redact-safe /detail output
    class _OutsideBenefitConnector:
        actions: list[str] = []
        requests: list[str] = []
        blocked_requests: list[str] = []
        list_state = "confirmed_end"

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def list_batch(self, *_):
            return [Card.model_validate(card("pua-1", salary=""))]

        def detail(self, *_):
            return detail

        def wait(self, *_):
            return False

    repo = repository(tmp_path)
    tid = repo.create_task("local-basic", search(), settings(max_batches_per_combo=1))
    res = CollectionRunner(repo, PreparationService(repo.path), lambda _: _OutsideBenefitConnector()).run(tid)
    assert res["counts"]["detail_success"] == 1
    promoted = repo.results(tid)[0]
    assert promoted["payload"]["salary"] == "15-20K"
    assert any("周末双休" in item and "全额五险一金" in item for item in promoted["payload"]["benefits"])
    assert "朝九晚六" in promoted["description"]


def test_extractor_heading_normalization_noise_truncation_and_version_compat():
    assert PARSER_VERSION == "stage3-parser-v2"
    assert CLEANING_VERSION == "stage3-cleaning-v1"

    raw = (
        "职位描述\n"
        "立即沟通\n"
        "主要职责\n"
        "1. 负责后端架构设计与接口开发，持续优化代码质量与稳定性。\n"
        "2. 主导关键数据模块改造并完成自动化回归验证。\n"
        "任职资格\n"
        "1. 三年以上 Python 研发经验，熟悉 Web API 与数据库。\n"
        "薪资福利\n"
        "周末双休，全额五险一金，提供年度体检与技术培训。\n"
        "工作时间：09:00-18:00\n"
        "举报该职位\n"
        "看过该职位的人还看了\n"
        + "\n".join(f"推荐相似岗位{i} · 25-35K · 某推荐公司" for i in range(25))
    )
    parsed = extract(raw, card())
    assert parsed["duties"] == [
        "1. 负责后端架构设计与接口开发，持续优化代码质量与稳定性。",
        "2. 主导关键数据模块改造并完成自动化回归验证。",
    ]
    assert parsed["requirements"] == ["1. 三年以上 Python 研发经验，熟悉 Web API 与数据库。"]
    assert "周末双休，全额五险一金，提供年度体检与技术培训。" in parsed["benefits"]
    assert "09:00-18:00" in parsed["benefits"]
    assert "立即沟通" not in parsed["clean_text"]
    assert "举报该职位" not in parsed["clean_text"]
    assert "看过该职位的人还看了" not in parsed["clean_text"]
    assert "推荐相似岗位0" not in parsed["clean_text"]

    # Even though trailing recommended section was larger than the JD body, _build passes retention cleanly!
    payload_json, _, _, _ = PreparationService._build(raw, card())
    payload = json.loads(payload_json)
    assert payload["duties"] == parsed["duties"]
    assert payload["requirements"] == parsed["requirements"]
    assert len(payload["benefits"]) >= 2


def test_optional_headhunter_and_daily_hourly_prefilters():
    assert CollectionSettings().skip_headhunter is False
    assert CollectionSettings().skip_daily_or_hourly is False

    headhunter_card = card("hh-1", title="【猎头】高级 Python 开发", company="某知名科技公司")
    agency_card = card("hh-2", title="Python 后端", company="虚构前程人力资源服务有限公司")
    hr_tech_card = card("ok-hr-tech", title="人力资源系统开发工程师", company="虚构星河科技有限公司")
    daily_card = card("day-1", salary="200元/天")
    hourly_card = card("hr-1", salary="¥30/小时")
    monthly_card = card("mo-1", salary="15-22K")
    negotiable_card = card("neg-1", salary="面议")
    empty_salary_card = card("emp-1", salary="")

    s = search()
    # Default False keeps all of them
    assert prefilter(headhunter_card, s)[0] is True
    assert prefilter(agency_card, s)[0] is True
    assert prefilter(daily_card, s)[0] is True
    assert prefilter(hourly_card, s)[0] is True

    # Headhunter filter skips headhunter/agency, preserves HR system developer
    assert prefilter(headhunter_card, s, skip_headhunter=True) == (False, "headhunter_rejected")
    assert prefilter(agency_card, s, skip_headhunter=True) == (False, "headhunter_rejected")
    assert is_headhunter_or_agency(hr_tech_card) is False
    assert prefilter(hr_tech_card, s, skip_headhunter=True)[0] is True

    # Daily/hourly filter skips daily/hourly, preserves monthly/negotiable/empty
    assert prefilter(daily_card, s, skip_daily_or_hourly=True) == (False, "daily_or_hourly_rejected")
    assert prefilter(hourly_card, s, skip_daily_or_hourly=True) == (False, "daily_or_hourly_rejected")
    assert is_daily_or_hourly_salary("日结300") is True
    assert is_daily_or_hourly_salary("15-22K") is False
    assert prefilter(monthly_card, s, skip_daily_or_hourly=True)[0] is True
    assert prefilter(negotiable_card, s, skip_daily_or_hourly=True)[0] is True
    assert prefilter(empty_salary_card, s, skip_daily_or_hourly=True)[0] is True
