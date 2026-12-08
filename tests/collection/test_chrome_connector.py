from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import socket
import subprocess
import threading
import time
from urllib.request import urlopen

import pytest

pytestmark = pytest.mark.slow

from backend.collection.connectors.chrome import ChromeConnector
from backend.collection.connectors.fixture import SafetySignal


ROOT = Path(__file__).resolve().parents[2]
BROWSER = ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe"


class Pages(BaseHTTPRequestHandler):
    safety = False
    requests: list[str] = []

    def do_GET(self):
        self.requests.append(self.path)
        if self.path.startswith("/web/geek/job"):
            body = "<html><body><div>验证码</div><div id='bypass'>继续</div></body></html>" if self.safety else "<html><body><div data-test-filters><input data-search-keyword value='Python'><span data-selected-city='广州'>广州</span></div><article data-job-card data-job-id='local-001' data-job-type='full_time'><a href='/job_detail/local-001.html'>岗位</a><span data-title>Python 开发</span><span data-company>虚构公司</span><span data-city>广州</span><span data-salary>8-15K</span></article></body></html>"
        elif self.path == "/job_detail/local-001.html":
            body = "<html><body><div data-job-detail>职位描述 本地虚构岗位，负责开发维护接口与自动化测试，要求熟悉 Python 数据处理。</div></body></html>"
        else:
            self.send_error(404)
            return
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


def test_loopback_validation_and_navigation_whitelist():
    for url in ("http://example.com:9222", "https://127.0.0.1:9222", "http://127.0.0.1:9222/path", "http://user@127.0.0.1:9222"):
        with pytest.raises(ValueError):
            ChromeConnector(url)
    connector = ChromeConnector("http://127.0.0.1:9222")
    assert connector._allowed("https://www.zhipin.com/web/geek/job?city=101280100", "document")
    assert connector._allowed("https://www.zhipin.com/job_detail/abc_123.html", "document")
    assert not connector._allowed("https://www.zhipin.com/web/user/login", "document")
    assert not connector._allowed("https://evil.example/web/geek/job", "document")
    assert not connector._allowed("https://www.zhipin.com/web/geek/job", "fetch", "POST")


def test_owned_temporary_chromium_cdp_local_pages_and_disconnect(tmp_path):
    from backend.collection.schemas import SearchSnapshot

    Pages.requests = []
    Pages.safety = False
    server = ThreadingHTTPServer(("127.0.0.1", 0), Pages)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    task_root = tmp_path / "task-root"
    (task_root / "logs").mkdir(parents=True, exist_ok=True)
    profile = tmp_path / f"cdp-{os.getpid()}"
    profile.mkdir(parents=True)
    chrome_log = task_root / "logs" / f"chrome-process-{os.getpid()}.log"
    error_output = chrome_log.open("wb")
    process = subprocess.Popen([
        str(BROWSER), f"--user-data-dir={profile}", "--remote-debugging-port=0", "--remote-allow-origins=*",
        "--headless=new", "--no-first-run", "--no-sandbox", "--disable-background-networking", "--disable-component-update",
        "--disable-sync", "--disable-default-apps", "about:blank",
    ], stdout=subprocess.DEVNULL, stderr=error_output, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        active_port = profile / "DevToolsActivePort"
        deadline = time.monotonic() + 15
        while not active_port.exists() and time.monotonic() < deadline:
            assert process.poll() is None
            time.sleep(.1)
        assert active_port.exists()
        port = int(active_port.read_text(encoding="utf-8").splitlines()[0])
        cdp = f"http://127.0.0.1:{port}"
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=.5):
                    pass
                with urlopen(f"{cdp}/json/version", timeout=.5) as response:
                    if response.status == 200:
                        break
            except OSError:
                time.sleep(.1)
        else:
            raise AssertionError("owned Chromium CDP did not become ready")
        assert process.poll() is None
        origin = f"http://127.0.0.1:{server.server_port}"
        connector = ChromeConnector(cdp, _test_origin=origin)
        with connector:
            search_snapshot = SearchSnapshot(cities=["广州"], keywords=["Python"], accepted_types=[]).model_dump(mode="json")
            cards = connector.list_batch(1, search_snapshot)
            assert len(cards) == 1 and cards[0].stable_job_id == "local-001"
            detail = connector.detail("local-001")
            assert "本地虚构岗位" in detail.raw_text
            Pages.safety = True
            next_search = SearchSnapshot(cities=["深圳"], keywords=["Python"], accepted_types=[]).model_dump(mode="json")
            with pytest.raises(SafetySignal, match="captcha"):
                connector.list_batch(2, next_search)
        assert process.poll() is None, "connector must not close the user-owned browser"
        with urlopen(f"{cdp}/json/version", timeout=2) as response:
            assert response.status == 200
        assert connector.blocked_requests == []
        assert len(Pages.requests) == 3
        evidence = task_root / "evidence/chrome-cdp.json"
        evidence.parent.mkdir(parents=True, exist_ok=True)
        evidence.write_text(json.dumps({"cdp_host": "127.0.0.1", "profile_in_task_runtime": True, "requests": Pages.requests, "blocked_requests": connector.blocked_requests, "actions": connector.actions, "browser_alive_after_disconnect": True, "external_requests": 0}, ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        process.terminate()
        process.wait(timeout=10)
        error_output.close()
        server.shutdown()
        worker.join(timeout=3)
        server.server_close()
