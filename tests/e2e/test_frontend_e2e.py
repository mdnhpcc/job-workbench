from __future__ import annotations

import os
import queue
import shutil
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import pytest
from playwright.sync_api import ConsoleMessage, Page, Response, sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CHROMIUM_PATH = PROJECT_ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe"
START_SCRIPT = PROJECT_ROOT / "scripts/start_project.ps1"
STOP_SCRIPT = PROJECT_ROOT / "scripts/stop_project.ps1"

pytestmark = pytest.mark.slow


def _pump_stream(stream, target_queue: queue.Queue[str], buffer: list[str]) -> None:
    try:
        for line in iter(stream.readline, ""):
            cleaned = line.rstrip("\r\n")
            buffer.append(cleaned)
            target_queue.put(cleaned)
    finally:
        try:
            stream.close()
        except OSError:
            pass


@pytest.fixture(scope="module")
def e2e_app_url() -> Iterator[str]:
    assert CHROMIUM_PATH.is_file(), f"Missing Playwright Chromium binary: {CHROMIUM_PATH}"
    task_rel = f"work/harness-ag/e2e-stage5b1-{uuid.uuid4().hex[:8]}"
    runtime_rel = f"{task_rel}/tests/runtime"
    task_dir = PROJECT_ROOT / task_rel
    (PROJECT_ROOT / runtime_rel).mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["JOB_WORKBENCH_ADAPTER_MODE"] = "fixture"

    proc = subprocess.Popen(
        [
            "pwsh",
            "-NoProfile",
            "-File",
            str(START_SCRIPT),
            "-TaskRoot",
            task_rel,
            "-RuntimeRoot",
            runtime_rel,
        ],
        cwd=str(PROJECT_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    out_queue: queue.Queue[str] = queue.Queue()
    stdout_lines: list[str] = []
    stderr_lines: list[str] = []
    threads = [
        threading.Thread(target=_pump_stream, args=(proc.stdout, out_queue, stdout_lines), daemon=True),
        threading.Thread(target=_pump_stream, args=(proc.stderr, out_queue, stderr_lines), daemon=True),
    ]
    for t in threads:
        t.start()

    try:
        deadline = time.monotonic() + 45.0
        started = False
        while time.monotonic() < deadline:
            try:
                line = out_queue.get(timeout=0.25)
                if "project-start-ok" in line:
                    started = True
                    break
            except queue.Empty:
                pass
            if proc.poll() is not None:
                break

        if not started:
            time.sleep(0.3)
            raise RuntimeError(
                f"start_project.ps1 failed to reach project-start-ok within 45s (rc={proc.poll()}).\n"
                f"STDOUT:\n{chr(10).join(stdout_lines)}\n"
                f"STDERR:\n{chr(10).join(stderr_lines)}"
            )

        yield "http://127.0.0.1:5173"
    finally:
        subprocess.run(
            ["pwsh", "-NoProfile", "-File", str(STOP_SCRIPT), "-TaskRoot", task_rel],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        for t in threads:
            t.join(timeout=2)
        shutil.rmtree(task_dir, ignore_errors=True)


@contextmanager
def _open_e2e_page() -> Iterator[tuple[Page, list[str], list[str], list[str]]]:
    assert CHROMIUM_PATH.is_file(), f"Missing Playwright Chromium binary: {CHROMIUM_PATH}"
    console_errors: list[str] = []
    page_errors: list[str] = []
    http_5xx: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(CHROMIUM_PATH), headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        page = context.new_page()

        def on_console(msg: ConsoleMessage) -> None:
            if msg.type == "error":
                loc_url = (msg.location or {}).get("url", "")
                if loc_url.endswith("/favicon.ico") and "404" in msg.text:
                    return
                console_errors.append(f"{msg.text} ({loc_url})" if loc_url else msg.text)

        def on_page_error(exc: Exception) -> None:
            page_errors.append(str(exc))

        def on_response(resp: Response) -> None:
            if resp.status >= 500 or (resp.status >= 400 and not resp.url.endswith("/favicon.ico")):
                http_5xx.append(f"{resp.status} {resp.url}")

        page.on("console", on_console)
        page.on("pageerror", on_page_error)
        page.on("response", on_response)

        try:
            yield page, console_errors, page_errors, http_5xx
        finally:
            context.close()
            browser.close()


def _assert_clean_diagnostics(
    console_errors: list[str],
    page_errors: list[str],
    http_5xx: list[str],
) -> None:
    assert console_errors == [], f"Unexpected browser console errors: {console_errors}"
    assert page_errors == [], f"Unexpected uncaught page errors: {page_errors}"
    assert http_5xx == [], f"Unexpected >=500 HTTP responses: {http_5xx}"


def test_frontend_e2e_navigation_and_viewport(e2e_app_url: str) -> None:
    route_landmarks = [
        ("/overview", "求职漏斗转化一览"),
        ("/candidates", "统一审核并保存事实"),
        ("/jobs", "搜索条件"),
        ("/screening", "模型筛选"),
        ("/board", "刷新 HR 回复"),
        ("/settings?tab=connect", "大模型服务商与 API Key"),
    ]
    with _open_e2e_page() as (page, console_errors, page_errors, http_5xx):
        for path, expected_text in route_landmarks:
            page.goto(f"{e2e_app_url}{path}", wait_until="networkidle")
            page.locator(".app-shell").wait_for(state="visible", timeout=15000)
            page.get_by_text(expected_text).first.wait_for(state="visible", timeout=15000)

            app_text = page.locator("#app").inner_text().strip()
            assert app_text, f"Empty #app content on {path}"

            has_overflow, scroll_w, inner_w = page.evaluate(
                "() => [document.documentElement.scrollWidth > window.innerWidth, "
                "document.documentElement.scrollWidth, window.innerWidth]"
            )
            assert not has_overflow, f"Horizontal overflow on {path}: scrollWidth={scroll_w} > innerWidth={inner_w}"

        _assert_clean_diagnostics(console_errors, page_errors, http_5xx)


def test_frontend_e2e_settings_provider_and_blacklist(e2e_app_url: str) -> None:
    with _open_e2e_page() as (page, console_errors, page_errors, http_5xx):
        page.goto(f"{e2e_app_url}/settings?tab=connect", wait_until="networkidle")
        provider_card = page.locator(".model-provider-card")
        provider_card.wait_for(state="visible", timeout=15000)

        # Select OpenAI preset
        provider_card.locator(".model-select").nth(0).click()
        page.locator(".el-select-dropdown__item:visible", has_text="OpenAI").first.click()

        # Enter custom model ID in filterable + allow-create ElSelect
        model_select = provider_card.locator(".model-select").nth(1)
        model_select.click()
        model_input = model_select.locator("input")
        model_input.fill("gpt-4.1-e2e-check")
        page.locator(".el-select-dropdown__item:visible", has_text="gpt-4.1-e2e-check").first.click()

        with page.expect_response(
            lambda r: "/api/settings/model-provider" in r.url and r.request.method == "PUT" and r.status == 200
        ):
            provider_card.get_by_role("button", name="保存模型配置").click()

        page.reload(wait_until="networkidle")
        provider_card = page.locator(".model-provider-card")
        provider_card.wait_for(state="visible", timeout=15000)
        assert "OpenAI" in provider_card.locator(".model-select").nth(0).inner_text()
        assert "gpt-4.1-e2e-check" in provider_card.locator(".model-select").nth(1).inner_text()

        # Reset back to default DeepSeek
        with page.expect_response(
            lambda r: "/api/settings/model-provider/reset" in r.url and r.request.method == "POST" and r.status == 200
        ):
            provider_card.get_by_role("button", name="恢复默认 DeepSeek").click()
        assert "DeepSeek（默认）" in provider_card.locator(".model-select").nth(0).inner_text()
        assert "deepseek-flash" in provider_card.locator(".model-select").nth(1).inner_text()

        # Switch to 评分与看板 tab and test Company Blacklist flow
        page.get_by_role("tab", name="评分与看板").click()
        blacklist_card = page.locator(".blacklist-card")
        blacklist_card.wait_for(state="visible", timeout=15000)

        blacklist_card.locator("textarea").fill("测试黑名单科技有限公司")
        blacklist_card.locator("input[placeholder*='拉黑原因']").fill("E2E 测试原因")
        with page.expect_response(
            lambda r: "/api/settings/company-blacklist" in r.url and r.request.method == "POST" and r.status == 200
        ):
            blacklist_card.get_by_role("button", name="加入黑名单").click()

        blacklist_card.get_by_text("测试黑名单科技有限公司").wait_for(state="visible", timeout=10000)
        assert "已拉黑 1 家" in blacklist_card.inner_text()

        page.reload(wait_until="networkidle")
        blacklist_card = page.locator(".blacklist-card")
        blacklist_card.wait_for(state="visible", timeout=15000)
        blacklist_card.get_by_text("测试黑名单科技有限公司").wait_for(state="visible", timeout=10000)
        assert "已拉黑 1 家" in blacklist_card.inner_text()

        with page.expect_response(
            lambda r: "/api/settings/company-blacklist" in r.url and r.request.method == "DELETE" and r.status == 200
        ):
            blacklist_card.get_by_role("button", name="移出").click()

        blacklist_card.get_by_text("当前暂无黑名单公司").wait_for(state="visible", timeout=10000)
        assert "已拉黑 0 家" in blacklist_card.inner_text()

        _assert_clean_diagnostics(console_errors, page_errors, http_5xx)


def test_frontend_e2e_board_empty_and_interactions(e2e_app_url: str) -> None:
    with _open_e2e_page() as (page, console_errors, page_errors, http_5xx):
        page.goto(f"{e2e_app_url}/board", wait_until="networkidle")

        # Wait for skeleton to clear and empty state with actionable links to appear
        page.locator(".board-skeleton").wait_for(state="detached", timeout=15000)
        empty_card = page.locator(".board-empty-card")
        empty_card.wait_for(state="visible", timeout=15000)
        empty_card.get_by_role("button", name="前往模型筛选").wait_for(state="visible")
        empty_card.get_by_role("button", name="前往岗位采集").wait_for(state="visible")

        # Type search keyword and verify 清空搜索条件 resets search
        search_input = page.get_by_placeholder("岗位编号／公司／标题")
        search_input.fill("Python")
        clear_btn = page.get_by_role("button", name="清空搜索条件")
        clear_btn.wait_for(state="visible", timeout=10000)
        clear_btn.click()
        assert search_input.input_value() == ""

        # Open status dropdown and verify all 7 statuses with (0) counts exist
        page.locator(".status-select").click()
        expected_statuses = [
            "待沟通 (0)",
            "已联系，待回复 (0)",
            "沟通中 (0)",
            "可面试 (0)",
            "被拒绝 (0)",
            "已隐藏 (0)",
            "已早退 (0)",
        ]
        dropdown_options = page.locator(".el-select-dropdown__item:visible")
        for label in expected_statuses:
            dropdown_options.filter(has_text=label).first.wait_for(state="visible", timeout=10000)

        _assert_clean_diagnostics(console_errors, page_errors, http_5xx)
