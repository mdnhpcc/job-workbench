"""Fast local offline Chromium CDP end-to-end tests for Job51NativeChromeConnector (<20s)."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

import pytest

from backend.collection.connectors.fixture import SafetySignal
from backend.collection.connectors.job51 import Job51NativeChromeConnector
from backend.collection.repository import CollectionRepository
from backend.collection.runner import CollectionRunner
from backend.collection.schemas import CreateTaskRequest
from backend.db import connect, initialize_database
from backend.preparation.service import PreparationService
from backend.settings.risk_cooldown import RiskCooldownStore


ROOT = Path(__file__).resolve().parents[2]
BROWSER = ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe"

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not BROWSER.is_file(),
    reason="Local Windows offline Chromium binary required",
)


def _sample_item(index: int, *, title: str | None = None, salary: str = "8千-1.2万", area: str = "广州·天河区") -> dict:
    job_id = str(15450000 + index)
    return {
        "jobId": job_id,
        "jobName": title or f"Python后端工程师-{index}",
        "fullCompanyName": f"虚构前程数科{index}有限公司",
        "provideSalaryString": salary,
        "jobAreaString": area,
        "workYearString": "3-5年",
        "degreeString": "本科",
        "jobHref": f"https://jobs.51job.com/guangzhou/{job_id}.html?s=sou",
        "jobDescribe": (
            "<p>岗位职责：</p>"
            f"<p>1. 负责编号 {job_id} 后端 API &amp; 数据管道开发<br/>"
            "2. 维护高可靠 Python&nbsp;3.12 服务与自动化测试</p>"
            "<p>任职要求：</p>"
            "<ul><li>熟悉 Python、FastAPI 与 SQLite</li><li>良好团队协作与质量意识</li></ul>"
            "<div>来自前程无忧</div>"
        ),
        "hrName": "不应入绑定的51jobHR",
    }


class Job51MockHandler(BaseHTTPRequestHandler):
    api_mode = "normal"  # "normal" | "captcha_html" | "slow_timeout"
    host_mode = "plain"  # "plain" | "ui_shell" | "ui_captcha" | "ui_delayed_filter" | "ui_filter_stuck"
    host_requests: list[str] = []
    api_requests: list[dict] = []
    cdp_port: int = 0

    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path

        if path == "/pc/search":
            type(self).host_requests.append(self.path)
            if type(self).host_mode in {"ui_shell", "ui_captcha", "ui_delayed_filter", "ui_filter_stuck"}:
                p1_items = [_sample_item(i, salary="1.5-2万·13薪" if i == 1 else "8千-1.2万") for i in range(1, 20)]
                p1_items.append(_sample_item(20, title="机械结构工程师", salary="1-1.5万"))
                p2_items = [_sample_item(21, salary="6000-8000元/月")]
                filtered_items = [
                    _sample_item(91, title="Python高级研发工程师-已筛选", salary="1-1.5万"),
                    _sample_item(92, title="Python数据平台工程师-已筛选", salary="1-1.5万"),
                ]
                captcha_html = (
                    '<div role="dialog" style="width:300px;height:160px;">请完成滑动安全验证后再继续</div>'
                    if type(self).host_mode == "ui_captcha"
                    else ""
                )
                ui_mode = type(self).host_mode
                html = f"""<!doctype html><html><head><meta charset='utf-8'><title>前程无忧搜索</title></head>
                <body>
                  {captcha_html}
                  <div id="app">
                    <div class="filter-bar">
                      <span class="clear-btn">清空</span>
                      <div class="custom-select-wrapper" data-group="salary">
                        <div class="custom-select-container"><span class="fixed-text">月薪范围</span></div>
                        <div class="custom-dropdown" style="display:none;">
                          <div class="custom-option selected" data-code="201">8千以下</div>
                          <div class="custom-option" data-code="06">0.8-1万</div>
                          <div class="custom-option" data-code="07">1-1.5万</div>
                          <div class="custom-option" data-code="08">1.5-2万</div>
                        </div>
                      </div>
                      <div class="custom-select-wrapper" data-group="workYear">
                        <div class="custom-select-container"><span class="fixed-text">工作年限</span></div>
                        <div class="custom-dropdown" style="display:none;">
                          <div class="custom-option" data-code="02">1-3年</div>
                          <div class="custom-option" data-code="03">3-5年</div>
                        </div>
                      </div>
                      <div class="custom-select-wrapper" data-group="degree">
                        <div class="custom-select-container"><span class="fixed-text">学历要求</span></div>
                        <div class="custom-dropdown" style="display:none;">
                          <div class="custom-option" data-code="04">本科</div>
                        </div>
                      </div>
                      <div class="custom-select-wrapper" data-group="jobType">
                        <div class="custom-select-container"><span class="fixed-text">工作类型</span></div>
                        <div class="custom-dropdown" style="display:none;">
                          <div class="custom-option" data-code="01">全职</div>
                        </div>
                      </div>
                      <div class="custom-select-wrapper" data-group="companyType">
                        <div class="custom-select-container"><span class="fixed-text">公司性质</span></div>
                        <div class="custom-dropdown" style="display:none;">
                          <div class="custom-option" data-code="05">民营</div>
                        </div>
                      </div>
                      <div class="custom-select-wrapper" data-group="companySize">
                        <div class="custom-select-container"><span class="fixed-text">公司规模</span></div>
                        <div class="custom-dropdown" style="display:none;">
                          <div class="custom-option" data-code="03">150-500人</div>
                        </div>
                      </div>
                    </div>
                    <div class="job-actions">
                      <button type="button" onclick="window.__writeBtnClicks++">去聊一聊</button>
                      <button type="button" onclick="window.__writeBtnClicks++">投递简历</button>
                      <button type="button" onclick="window.__writeBtnClicks++">收藏</button>
                    </div>
                    <div class="bottom-page">
                      <div class="el-pagination">
                        <ul class="el-pager">
                          <li class="number active">1</li>
                          <li class="number">2</li>
                        </ul>
                        <button type="button" class="btn-next">&gt;</button>
                      </div>
                    </div>
                  </div>
                  <script>
                    window.__writeBtnClicks = 0;
                    window.__selectedHistory = [];
                    const UI_MODE = {json.dumps(ui_mode)};
                    const PAGE1 = {json.dumps(p1_items, ensure_ascii=False)};
                    const PAGE2 = {json.dumps(p2_items, ensure_ascii=False)};
                    const FILTERED_PAGE1 = {json.dumps(filtered_items, ensure_ascii=False)};
                    const pcSearch = {{
                      $options: {{ name: 'PCSearch' }},
                      $children: [],
                      isLoading: false,
                      searchParams: {{
                        pageNum: 1,
                        salary: '201',
                        workYear: '',
                        degree: '',
                        jobType: '',
                        companyType: '',
                        companySize: '',
                      }},
                      total: 21,
                      joblist: PAGE1,
                    }};
                    document.getElementById('app').__vue__ = {{
                      $options: {{ name: 'App' }},
                      $children: [pcSearch],
                    }};
                    const syncSearchParamFromWrapper = (wrapper) => {{
                      const group = wrapper.getAttribute('data-group');
                      if (!group) return;
                      const codes = Array.from(wrapper.querySelectorAll('.custom-option.selected'))
                        .map(el => el.getAttribute('data-code') || '')
                        .filter(Boolean);
                      pcSearch.searchParams[group] = codes.join(',');
                    }};
                    document.querySelectorAll('.custom-select-wrapper').forEach(w => {{
                      const dd = w.querySelector('.custom-dropdown');
                      const container = w.querySelector('.custom-select-container');
                      container.addEventListener('click', () => {{
                        dd.style.display = dd.style.display === 'none' ? 'block' : 'none';
                      }});
                      w.querySelectorAll('.custom-option').forEach(opt => {{
                        opt.addEventListener('click', () => {{
                          opt.classList.toggle('selected');
                          window.__selectedHistory.push([w.getAttribute('data-group'), opt.getAttribute('data-code'), opt.classList.contains('selected')]);
                          if (UI_MODE === 'ui_filter_stuck') {{
                            return;
                          }}
                          if (UI_MODE === 'ui_delayed_filter') {{
                            setTimeout(() => {{
                              pcSearch.isLoading = true;
                              setTimeout(() => {{
                                syncSearchParamFromWrapper(w);
                                pcSearch.joblist = FILTERED_PAGE1;
                                pcSearch.total = FILTERED_PAGE1.length;
                                pcSearch.isLoading = false;
                              }}, 80);
                            }}, 120);
                            return;
                          }}
                          pcSearch.isLoading = true;
                          setTimeout(() => {{
                            syncSearchParamFromWrapper(w);
                            pcSearch.isLoading = false;
                          }}, 30);
                        }});
                      }});
                    }});
                    const btnNext = document.querySelector('button.btn-next');
                    const pagerItems = Array.from(document.querySelectorAll('.el-pager li.number'));
                    function switchToPage(p) {{
                      pcSearch.isLoading = true;
                      setTimeout(() => {{
                        pcSearch.searchParams.pageNum = p;
                        pcSearch.joblist = p === 1 ? PAGE1 : PAGE2;
                        pagerItems.forEach(li => li.classList.toggle('active', Number(li.textContent.trim()) === p));
                        btnNext.disabled = p >= 2;
                        pcSearch.isLoading = false;
                      }}, 40);
                    }}
                    btnNext.addEventListener('click', () => {{
                      if (btnNext.disabled) return;
                      switchToPage(pcSearch.searchParams.pageNum + 1);
                    }});
                    pagerItems.forEach(li => {{
                      li.addEventListener('click', () => switchToPage(Number(li.textContent.trim())));
                    }});
                  </script>
                </body></html>""".encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Set-Cookie", "waf_session=ok; Path=/")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return

            html = (
                "<!doctype html><html><head><meta charset='utf-8'><title>51job搜索</title></head>"
                "<body><div id='host-ready'>51job-host-ready</div>"
                f"<script>fetch('http://127.0.0.1:{type(self).cdp_port}/json/list').catch(() => {{}});</script>"
                "</body></html>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Set-Cookie", "waf_session=ok; Path=/")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return

        if path == "/api/job/search-pc":
            qs = parse_qs(parsed.query)
            cookie_hdr = self.headers.get("Cookie", "")
            accept_hdr = self.headers.get("Accept", "")
            type(self).api_requests.append(
                {
                    "path": self.path,
                    "timestamp": (qs.get("timestamp") or [""])[0],
                    "pageCode": (qs.get("pageCode") or [""])[0],
                    "pageNum": (qs.get("pageNum") or [""])[0],
                    "jobArea": (qs.get("jobArea") or [""])[0],
                    "keyword": (qs.get("keyword") or [""])[0],
                    "salary": (qs.get("salary") or [""])[0],
                    "workYear": (qs.get("workYear") or [""])[0],
                    "degree": (qs.get("degree") or [""])[0],
                    "jobType": (qs.get("jobType") or [""])[0],
                    "companyType": (qs.get("companyType") or [""])[0],
                    "companySize": (qs.get("companySize") or [""])[0],
                    "cookie": cookie_hdr,
                    "accept": accept_hdr,
                }
            )
            mode = type(self).api_mode
            if mode == "captcha_html":
                body = "<!doctype html><html><body><div>请完成滑动安全验证后继续</div></body></html>".encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if mode == "slow_timeout":
                time.sleep(1.5)
                body = b'{"status":"1","resultbody":{"job":{"totalCount":0,"items":[]}}}'
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass
                return

            page_num = int((qs.get("pageNum") or ["1"])[0])
            if page_num == 1:
                # 20 items on page 1 (including 1 irrelevant title), totalCount=21 -> real last page = 2
                items = [_sample_item(i, salary="1.5-2万·13薪" if i == 1 else "8千-1.2万") for i in range(1, 20)]
                items.append(_sample_item(20, title="机械结构工程师", salary="1-1.5万"))
                payload = {"status": "1", "resultbody": {"job": {"totalCount": 21, "items": items}}}
            elif page_num == 2:
                payload = {"status": "1", "resultbody": {"job": {"totalCount": 21, "items": [_sample_item(21, salary="6000-8000元/月")]}}}
            else:
                # Should never be requested due to active last-page narrowing!
                payload = {"status": "1", "resultbody": {"job": {"totalCount": 21, "items": []}}}

            encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)
            return

        self.send_error(404)

    def log_message(self, *_args) -> None:
        pass


def _page_targets(cdp_url: str) -> set[str]:
    with urlopen(f"{cdp_url}/json/list", timeout=2) as resp:
        rows = json.load(resp)
    return {row["id"] for row in rows if row.get("type") == "page"}


@pytest.fixture(scope="module")
def local_job51_browser(tmp_path_factory):
    profile = tmp_path_factory.mktemp("job51-cdp-profile")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Job51MockHandler)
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
    watchdog = threading.Timer(45, process.kill)
    watchdog.daemon = True
    watchdog.start()
    try:
        active = profile / "DevToolsActivePort"
        deadline = time.monotonic() + 10
        while not active.exists() and time.monotonic() < deadline:
            assert process.poll() is None
            time.sleep(0.05)
        assert active.exists()
        port = int(active.read_text(encoding="utf-8").splitlines()[0])
        Job51MockHandler.cdp_port = port
        cdp_url = f"http://127.0.0.1:{port}"
        origin = f"http://127.0.0.1:{server.server_port}"
        yield cdp_url, origin
    finally:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=1)
        watchdog.cancel()
        server.shutdown()
        worker.join(timeout=2)
        server.server_close()


def _make_fast_connector(cdp_url: str, origin: str, **extra) -> Job51NativeChromeConnector:
    extra.setdefault("warmup_seconds", 0.05)
    extra.setdefault("base_delay_range", (0.0, 0.0))
    extra.setdefault("cluster_pause_range", (0.0, 0.0))
    extra.setdefault("transient_retry_delays", (0.05, 0.05))
    extra.setdefault("ui_action_delay", 0.02)
    extra.setdefault("ui_load_timeout", 3.0)
    extra.setdefault("ui_poll_interval", 0.04)
    extra.setdefault("list_timeout", 8.0)
    return Job51NativeChromeConnector(
        cdp_url,
        delay_multiplier=1.0,
        _test_origin=origin,
        **extra,
    )


def test_job51_native_cdp_same_origin_fetch_narrowing_html_jd_and_tab_cleanup(
    local_job51_browser, tmp_path: Path, monkeypatch
) -> None:
    cdp_url, origin = local_job51_browser
    before_targets = _page_targets(cdp_url)
    Job51MockHandler.host_mode = "plain"
    Job51MockHandler.api_mode = "normal"
    Job51MockHandler.host_requests.clear()
    Job51MockHandler.api_requests.clear()

    db_path = tmp_path / "db" / "job51_cdp.sqlite3"
    initialize_database(db_path)
    repo = CollectionRepository(db_path)

    seen_connectors: list[Job51NativeChromeConnector] = []

    def factory(url, **kwargs):
        conn = _make_fast_connector(url, origin, stopped=kwargs.get("stopped"))
        seen_connectors.append(conn)
        return conn

    from backend.collection import runner as runner_mod
    monkeypatch.setattr(runner_mod, "Job51ChromeConnector", factory)

    req = CreateTaskRequest(
        platform="51job",
        search={
            "cities": ["广州"],
            "keywords": ["Python"],
            "job51_filters": {
                "salary": ["201", "07", "08"],
                "workYear": ["02", "03"],
                "degree": ["04"],
                "jobType": ["01"],
                "companyType": ["05"],
                "companySize": ["03", "04"],
            },
            "connector_mode": "chrome",
            "cdp_url": cdp_url,
        },
        settings={"max_batches_per_combo": 3, "daily_list_limit": 20, "daily_detail_limit": 120},
    )
    task_id = repo.create_task("local-basic", req.search.model_dump(mode="json"), req.settings.model_dump(mode="json"), platform="51job")
    finished = CollectionRunner(repo, PreparationService(db_path)).run(task_id)

    assert finished["status"] == "completed", (finished["stop_reason"], finished["cursor"])
    assert finished["stop_reason"] == "confirmed_site_end"

    # Active last-page narrowing + 10-digit second timestamp + multi-select salary in fetch fallback!
    assert [r["pageNum"] for r in Job51MockHandler.api_requests] == ["1", "2"]
    assert all(r["timestamp"].isdigit() and len(r["timestamp"]) == 10 for r in Job51MockHandler.api_requests)
    assert all(r["pageCode"] == "sou|sou|soulb" for r in Job51MockHandler.api_requests)
    assert all(r["jobArea"] == "030200" for r in Job51MockHandler.api_requests)
    assert all(r["salary"] == "201,07,08" for r in Job51MockHandler.api_requests)
    assert all(r["workYear"] == "02,03" for r in Job51MockHandler.api_requests)
    assert all(r["degree"] == "04" for r in Job51MockHandler.api_requests)
    assert all(r["jobType"] == "01" for r in Job51MockHandler.api_requests)
    assert all(r["companyType"] == "05" for r in Job51MockHandler.api_requests)
    assert all(r["companySize"] == "03,04" for r in Job51MockHandler.api_requests)
    # Same-origin cookie from host page sent with credentials: 'include'
    assert all("waf_session=ok" in r["cookie"] for r in Job51MockHandler.api_requests)
    assert all("application/json" in r["accept"] for r in Job51MockHandler.api_requests)
    assert len(Job51MockHandler.host_requests) == 1

    # 21 items scanned: filter_irrelevant_titles defaults to False, so all 21 jobs promoted (0 filtered)
    assert finished["counts"]["scanned"] == 21
    assert finished["counts"]["filtered"] == 0
    assert finished["counts"]["detail_success"] == 21

    with connect(db_path) as cx:
        job_count = cx.execute("SELECT count(*) FROM jobs WHERE platform='51job'").fetchone()[0]
        assert job_count == 21
        assert cx.execute("SELECT count(*) FROM job_chat_bindings").fetchone()[0] == 0
        first = cx.execute("SELECT * FROM jobs WHERE stable_job_id='15450001'").fetchone()
        assert first["salary"] == "1.5-2万·13薪"
        assert first["normalized_url"] == "https://jobs.51job.com/all/15450001.html"

    # HTML JD structured and cleaned in job_detail()
    detail = repo.job_detail(int(first["id"]))
    assert "后端 API & 数据管道开发" in detail["description"]
    assert "\n" in detail["description"]
    assert "来自前程无忧" not in detail["description"]

    # Foreground owned tab cleanly closed without touching user tabs, and local CDP debug port blocked via Fetch
    conn = seen_connectors[0]
    assert any(f":{Job51MockHandler.cdp_port}/json/list" in u for u in conn.blocked_requests)
    assert conn.cleanup_receipt is not None
    assert conn.cleanup_receipt["owned_closed"] is True
    assert conn.cleanup_receipt["state"] == "absent"
    assert _page_targets(cdp_url) == before_targets


def test_job51_native_cdp_l3_captcha_no_retry_and_transient_timeout_no_cooldown(
    local_job51_browser, tmp_path: Path, monkeypatch
) -> None:
    cdp_url, origin = local_job51_browser
    before_targets = _page_targets(cdp_url)
    cd_root = tmp_path / "cd"
    cd_root.mkdir(parents=True, exist_ok=True)
    cooldown = RiskCooldownStore(cd_root, default_minutes=15)

    # 1. Transient fetch timeout -> retries 1x -> task 'interrupted', NO cooldown, owned tab closed
    Job51MockHandler.api_mode = "slow_timeout"
    Job51MockHandler.api_requests.clear()
    db_timeout = tmp_path / "db_t" / "t.sqlite3"
    initialize_database(db_timeout)
    repo_t = CollectionRepository(db_timeout)

    from backend.collection import runner as runner_mod
    monkeypatch.setattr(
        runner_mod,
        "Job51ChromeConnector",
        lambda url, **kw: _make_fast_connector(
            url, origin, stopped=kw.get("stopped"), fetch_timeout_ms=1000, max_transient_retries=1
        ),
    )
    req_t = CreateTaskRequest(
        platform="51job",
        search={"cities": ["广州"], "keywords": ["Python"], "connector_mode": "chrome", "cdp_url": cdp_url},
        settings={"max_batches_per_combo": 1},
    )
    tid_t = repo_t.create_task("local-basic", req_t.search.model_dump(mode="json"), req_t.settings.model_dump(mode="json"), platform="51job")
    res_t = CollectionRunner(repo_t, PreparationService(db_timeout), risk_cooldown_store=cooldown).run(tid_t)
    assert res_t["status"] == "interrupted"
    assert res_t["stop_reason"] == "job51_fetch_aborted_timeout"
    assert len(Job51MockHandler.api_requests) == 2  # 1 initial + 1 retry
    assert cooldown.status(platform="51job")["active"] is False
    assert _page_targets(cdp_url) == before_targets

    # 2. L3 HTML captcha -> ZERO retries (exact 1 API hit), immediate SafetySignal, triggers 51job cooldown, owned tab closed
    Job51MockHandler.api_mode = "captcha_html"
    Job51MockHandler.api_requests.clear()
    db_cap = tmp_path / "db_c" / "c.sqlite3"
    initialize_database(db_cap)
    repo_c = CollectionRepository(db_cap)
    monkeypatch.setattr(
        runner_mod,
        "Job51ChromeConnector",
        lambda url, **kw: _make_fast_connector(url, origin, stopped=kw.get("stopped"), max_transient_retries=2),
    )
    tid_c = repo_c.create_task("local-basic", req_t.search.model_dump(mode="json"), req_t.settings.model_dump(mode="json"), platform="51job")
    res_c = CollectionRunner(repo_c, PreparationService(db_cap), risk_cooldown_store=cooldown).run(tid_c)
    assert res_c["status"] == "failed"
    assert res_c["stop_reason"] == "safety_captcha"
    assert len(Job51MockHandler.api_requests) == 1  # NO retry on L3!
    assert cooldown.status(platform="51job")["active"] is True
    assert cooldown.status(platform="boss")["active"] is False
    assert _page_targets(cdp_url) == before_targets
    Job51MockHandler.api_mode = "normal"


def test_job51_native_cdp_plan1_ui_filter_clicks_pagination_anti_unselect_and_ui_captcha(
    local_job51_browser, tmp_path: Path, monkeypatch
) -> None:
    """Plan 1 primary path: UI filter clicks (incl. multi-select salary & .selected anti-unselect), .btn-next pagination, PCSearch.joblist read, zero fetch calls, and immediate UI captcha stop."""
    cdp_url, origin = local_job51_browser
    before_targets = _page_targets(cdp_url)
    Job51MockHandler.host_mode = "ui_shell"
    Job51MockHandler.api_mode = "normal"
    Job51MockHandler.host_requests.clear()
    Job51MockHandler.api_requests.clear()

    db_path = tmp_path / "db_ui" / "job51_ui.sqlite3"
    initialize_database(db_path)
    repo = CollectionRepository(db_path)
    seen_connectors: list[Job51NativeChromeConnector] = []

    def factory(url, **kwargs):
        conn = _make_fast_connector(url, origin, stopped=kwargs.get("stopped"))
        seen_connectors.append(conn)
        return conn

    from backend.collection import runner as runner_mod
    monkeypatch.setattr(runner_mod, "Job51ChromeConnector", factory)

    try:
        req = CreateTaskRequest(
            platform="51job",
            search={
                "cities": ["广州"],
                "keywords": ["Python"],
                "job51_filters": {
                    "salary": ["201", "07"],  # '201' is pre-.selected in mock DOM -> MUST NOT be clicked/unselected!
                    "workYear": ["02"],
                    "degree": ["04"],
                    "jobType": ["01"],
                    "companyType": ["05"],
                    "companySize": ["03"],
                },
                "connector_mode": "chrome",
                "cdp_url": cdp_url,
            },
            settings={"max_batches_per_combo": 3, "daily_list_limit": 20, "daily_detail_limit": 120},
        )
        tid = repo.create_task("local-basic", req.search.model_dump(mode="json"), req.settings.model_dump(mode="json"), platform="51job")
        finished = CollectionRunner(repo, PreparationService(db_path)).run(tid)

        assert finished["status"] == "completed", (finished["stop_reason"], finished["counts"])
        assert finished["stop_reason"] == "confirmed_site_end"
        assert finished["counts"]["scanned"] == 21
        assert finished["counts"]["filtered"] == 0
        assert finished["counts"]["detail_success"] == 21
        # Plan 1 UI primary path made ZERO direct /api/job/search-pc fetch calls!
        assert Job51MockHandler.api_requests == []

        conn = seen_connectors[0]
        assert "job51_ui_shell:detected" in conn.actions
        assert "job51_ui_option_kept:salary:201" in conn.actions
        assert "job51_ui_option_click:salary:07" in conn.actions
        assert "job51_ui_paginate:page=2:via=btn_next" in conn.actions
        assert not any(a.startswith("job51_ui_fallback_fetch:") for a in conn.actions)

        with connect(db_path) as cx:
            assert cx.execute("SELECT count(*) FROM jobs WHERE platform='51job'").fetchone()[0] == 21
            assert cx.execute("SELECT count(*) FROM job_chat_bindings").fetchone()[0] == 0
        assert _page_targets(cdp_url) == before_targets

        # UI-mode visible captcha stops immediately with SafetySignal("captcha") and ZERO retries
        Job51MockHandler.host_mode = "ui_captcha"
        cd_root = tmp_path / "cd_ui"
        cd_root.mkdir(parents=True, exist_ok=True)
        cooldown = RiskCooldownStore(cd_root, default_minutes=15)
        db_cap = tmp_path / "db_ui_cap" / "cap.sqlite3"
        initialize_database(db_cap)
        repo_cap = CollectionRepository(db_cap)
        tid_cap = repo_cap.create_task("local-basic", req.search.model_dump(mode="json"), req.settings.model_dump(mode="json"), platform="51job")
        res_cap = CollectionRunner(repo_cap, PreparationService(db_cap), risk_cooldown_store=cooldown).run(tid_cap)
        assert res_cap["status"] == "failed"
        assert res_cap["stop_reason"] == "safety_captcha"
        assert cooldown.status(platform="51job")["active"] is True
        assert _page_targets(cdp_url) == before_targets
    finally:
        Job51MockHandler.host_mode = "plain"
        Job51MockHandler.api_mode = "normal"


def test_job51_native_cdp_ui_delayed_filter_prevents_premature_read(
    local_job51_browser, tmp_path: Path, monkeypatch
) -> None:
    """Clicking an option that delays 120ms before setting isLoading=true and replacing joblist waits until searchParams and joblist update."""
    cdp_url, origin = local_job51_browser
    before_targets = _page_targets(cdp_url)
    Job51MockHandler.host_mode = "ui_delayed_filter"
    Job51MockHandler.api_mode = "normal"
    Job51MockHandler.host_requests.clear()
    Job51MockHandler.api_requests.clear()

    db_path = tmp_path / "db_ui_delay" / "job51_delay.sqlite3"
    initialize_database(db_path)
    repo = CollectionRepository(db_path)
    seen_connectors: list[Job51NativeChromeConnector] = []

    def factory(url, **kwargs):
        conn = _make_fast_connector(url, origin, stopped=kwargs.get("stopped"))
        seen_connectors.append(conn)
        return conn

    from backend.collection import runner as runner_mod
    monkeypatch.setattr(runner_mod, "Job51ChromeConnector", factory)

    try:
        req = CreateTaskRequest(
            platform="51job",
            search={
                "cities": ["广州"],
                "keywords": ["Python"],
                "job51_filters": {"salary": ["201", "07"]},
                "connector_mode": "chrome",
                "cdp_url": cdp_url,
            },
            settings={"max_batches_per_combo": 2, "daily_list_limit": 20, "daily_detail_limit": 120},
        )
        tid = repo.create_task("local-basic", req.search.model_dump(mode="json"), req.settings.model_dump(mode="json"), platform="51job")
        finished = CollectionRunner(repo, PreparationService(db_path)).run(tid)

        assert finished["status"] == "completed", (finished["stop_reason"], finished["counts"])
        assert finished["stop_reason"] == "confirmed_site_end"
        assert Job51MockHandler.api_requests == []
        with connect(db_path) as cx:
            job_ids = {r[0] for r in cx.execute("SELECT stable_job_id FROM jobs WHERE platform='51job'").fetchall()}
        assert job_ids == {"15450091", "15450092"}
        assert seen_connectors[0].cleanup_receipt is not None
        assert seen_connectors[0].cleanup_receipt["owned_closed"] is True
        assert _page_targets(cdp_url) == before_targets
    finally:
        Job51MockHandler.host_mode = "plain"
        Job51MockHandler.api_mode = "normal"


def test_job51_native_cdp_ui_filter_unconfirmed_pauses_without_silent_fetch_or_cooldown(
    local_job51_browser, tmp_path: Path, monkeypatch
) -> None:
    """When UI shell exists and official filters are set but searchParams never updates, pause recoverably with zero fetch fallback and zero cooldown."""
    cdp_url, origin = local_job51_browser
    before_targets = _page_targets(cdp_url)
    Job51MockHandler.host_mode = "ui_filter_stuck"
    Job51MockHandler.api_mode = "normal"
    Job51MockHandler.host_requests.clear()
    Job51MockHandler.api_requests.clear()

    cd_root = tmp_path / "cd_ui_stuck"
    cd_root.mkdir(parents=True, exist_ok=True)
    cooldown = RiskCooldownStore(cd_root, default_minutes=15)

    db_path = tmp_path / "db_ui_stuck" / "job51_stuck.sqlite3"
    initialize_database(db_path)
    repo = CollectionRepository(db_path)
    seen_connectors: list[Job51NativeChromeConnector] = []

    def factory(url, **kwargs):
        conn = _make_fast_connector(url, origin, stopped=kwargs.get("stopped"), ui_load_timeout=1.2)
        seen_connectors.append(conn)
        return conn

    from backend.collection import runner as runner_mod
    monkeypatch.setattr(runner_mod, "Job51ChromeConnector", factory)

    try:
        req = CreateTaskRequest(
            platform="51job",
            search={
                "cities": ["广州"],
                "keywords": ["Python"],
                "job51_filters": {"salary": ["201", "07"]},
                "connector_mode": "chrome",
                "cdp_url": cdp_url,
            },
            settings={"max_batches_per_combo": 2, "daily_list_limit": 20, "daily_detail_limit": 120},
        )
        tid = repo.create_task("local-basic", req.search.model_dump(mode="json"), req.settings.model_dump(mode="json"), platform="51job")
        finished = CollectionRunner(repo, PreparationService(db_path), risk_cooldown_store=cooldown).run(tid)

        assert finished["status"] == "interrupted"
        assert finished["stop_reason"] == "job51_ui_filter_failed"
        assert Job51MockHandler.api_requests == []
        assert cooldown.status(platform="51job")["active"] is False
        assert "job51_ui_filters_unconfirmed:salary" in seen_connectors[0].actions
        assert "job51_ui_filter_failed" in seen_connectors[0].actions
        assert seen_connectors[0].cleanup_receipt is not None
        assert seen_connectors[0].cleanup_receipt["owned_closed"] is True
        assert _page_targets(cdp_url) == before_targets
    finally:
        Job51MockHandler.host_mode = "plain"
        Job51MockHandler.api_mode = "normal"
