from __future__ import annotations

import base64
import functools
import subprocess
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from urllib.request import urlopen

import pytest
from playwright.sync_api import sync_playwright

pytestmark = pytest.mark.slow

from backend.db import transaction
from backend.sending.boss_connector import BossChatConnector
from backend.sending.connector import BeforeActionFailure, SafetyStop, UnknownOutcome
from backend.sending.repository import SendConflict
from tests.support.sending_fixtures import service


ROOT = Path(__file__).resolve().parents[2]
CHROME = ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe"
PAGES = ROOT / "tests/fixtures/completion5"


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


@pytest.fixture
def local_pages():
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_QuietHandler, directory=str(PAGES)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def local_cdp(tmp_path):
    if not CHROME.is_file():
        pytest.skip("controlled Chromium missing")
    profile = tmp_path / "cdp-profile"
    profile.mkdir()
    log = tmp_path / "chrome.log"
    log_stream = log.open("wb")
    process = subprocess.Popen(
        [
            str(CHROME),
            "--headless=new",
            "--no-first-run",
            "--no-sandbox",
            "--disable-default-apps",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-sync",
            "--remote-debugging-port=0",
            "--remote-allow-origins=*",
            f"--user-data-dir={profile}",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=log_stream,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        port_file = profile / "DevToolsActivePort"
        deadline = time.monotonic() + 15
        port = None
        while time.monotonic() < deadline and process.poll() is None:
            if port_file.is_file():
                try:
                    lines = port_file.read_text(encoding="utf-8").splitlines()
                    if lines:
                        port = int(lines[0])
                        break
                except (OSError, ValueError):
                    pass
            time.sleep(0.1)
        if port is None:
            pytest.fail("isolated Chromium CDP did not start: " + log.read_text(errors="replace")[-1000:])
        ready = False
        while time.monotonic() < deadline and process.poll() is None:
            try:
                with urlopen(f"http://127.0.0.1:{port}/json/version", timeout=0.5):
                    ready = True
                break
            except OSError:
                time.sleep(0.1)
        if not ready:
            pytest.fail("isolated Chromium CDP unavailable: " + log.read_text(errors="replace")[-1000:])
        yield f"http://127.0.0.1:{port}"
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        log_stream.close()


def snapshot(origin: str, query: str = "") -> dict:
    return {"job_ref": "fixture-1", "company": "虚构公司", "title": "后端工程师", "job_url": origin + "/job.html" + query}


def test_approved_job_url_rejects_drift_and_still_sends_when_unchanged(tmp_path):
    sender, _, items, connector = service(tmp_path, 1)
    prepared = sender.repository.prepare(items, sender.renderer)
    approved_url = prepared[0]["job_url"]
    with transaction(sender.repository.path) as cx:
        cx.execute("UPDATE jobs SET normalized_url=? WHERE id=?", (approved_url + "?changed=1", items[0]["job_id"]))
    with pytest.raises(SendConflict, match="APPROVAL_INPUT_DRIFT"):
        sender.repository.approve("approval-url-drift", prepared)
    with transaction(sender.repository.path) as cx:
        cx.execute("UPDATE jobs SET normalized_url=? WHERE id=?", (approved_url, items[0]["job_id"]))
    task = sender.repository.approve("approval-url-unchanged", prepared)[0]
    assert task["snapshot"]["job_url"] == approved_url
    assert sender.run_batch("approval-url-unchanged")[0]["status"] == "sent"
    assert connector.calls


@pytest.mark.parametrize("page_mode", ["", "?page=new"])
def test_text_and_png_confirmed_without_closing_existing_tab(local_cdp, local_pages, tmp_path, page_mode):
    connector = BossChatConnector(local_cdp, _test_origin=local_pages)
    image = tmp_path / "resume-page.png"
    image.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScL/nwAAAABJRU5ErkJggg=="))
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(local_cdp)
        sentinel = browser.contexts[0].new_page()
        sentinel.goto(local_pages + "/job.html")
        sentinel_id = sentinel.url
        before = len(browser.contexts[0].pages)
    connector.perform(snapshot(local_pages, page_mode), "text", "您好，想了解岗位。")
    connector.perform(snapshot(local_pages, page_mode), "image", image)
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(local_cdp)
        assert len(browser.contexts[0].pages) == before
        sentinel = next(page for page in browser.contexts[0].pages if page.url == sentinel_id)
        assert not sentinel.is_closed()
        sentinel.close()


def test_new_tab_cleanup_preserves_unrelated_page_opened_during_send(local_cdp, local_pages, monkeypatch):
    connector = BossChatConnector(local_cdp, _test_origin=local_pages)
    unrelated_url = local_pages + "/job.html?unrelated=1"
    open_unrelated = Event()
    unrelated_opened = Event()
    release_unrelated = Event()
    worker_errors = []

    def open_other_page():
        try:
            assert open_unrelated.wait(15)
            with sync_playwright() as playwright:
                browser = playwright.chromium.connect_over_cdp(local_cdp)
                page = browser.contexts[0].new_page()
                page.goto(unrelated_url)
                unrelated_opened.set()
                release_unrelated.wait(30)
                if not page.is_closed():
                    page.close()
        except Exception as exc:
            worker_errors.append(exc)
            unrelated_opened.set()

    original_safety = connector._safety
    def safety_after_unrelated_page_opens(page, *, uncertain):
        if "/chat.html" in page.url and not open_unrelated.is_set():
            open_unrelated.set()
            assert unrelated_opened.wait(15)
            assert not worker_errors
        original_safety(page, uncertain=uncertain)

    monkeypatch.setattr(connector, "_safety", safety_after_unrelated_page_opens)
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(local_cdp)
        before = len(browser.contexts[0].pages)
    worker = Thread(target=open_other_page)
    worker.start()
    try:
        connector.perform(snapshot(local_pages, "?page=new"), "text", "您好，想了解岗位。")
        with sync_playwright() as playwright:
            browser = playwright.chromium.connect_over_cdp(local_cdp)
            pages = browser.contexts[0].pages
            assert len(pages) == before + 1
            assert [page.url for page in pages if page.url == unrelated_url] == [unrelated_url]
            assert not any("/chat.html" in page.url for page in pages)
    finally:
        release_unrelated.set()
        worker.join(timeout=10)
    assert not worker.is_alive()
    assert not worker_errors


def test_unknown_and_safety_stop_classification(local_cdp, local_pages):
    connector = BossChatConnector(local_cdp, _test_origin=local_pages)
    with pytest.raises(UnknownOutcome, match="SEND_CONFIRMATION_UNKNOWN"):
        connector.perform(snapshot(local_pages, "?unknown=1"), "text", "您好")
    with pytest.raises(SafetyStop) as before:
        connector.perform(snapshot(local_pages, "?safety=before"), "text", "您好")
    assert before.value.uncertain is False
    with pytest.raises(SafetyStop) as after:
        connector.perform(snapshot(local_pages, "?safety=after"), "text", "您好")
    assert after.value.uncertain is True
    with pytest.raises(BeforeActionFailure, match="SEND_TARGET_INVALID"):
        connector.perform({**snapshot(local_pages), "job_url": "https://example.com/"}, "text", "您好")
