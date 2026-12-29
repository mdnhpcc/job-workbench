"""Shared offline Playwright E2E harness for job-workbench."""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from playwright.sync_api import ConsoleMessage, Page, Request, Response, Route, sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CHROMIUM_PATH = PROJECT_ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe"
START_SCRIPT = PROJECT_ROOT / "scripts/start_project.ps1"
STOP_SCRIPT = PROJECT_ROOT / "scripts/stop_project.ps1"
APP_URL = "http://127.0.0.1:5173"
API_URL = "http://127.0.0.1:8000"
SHANGHAI_TZ = timezone(timedelta(hours=8), "Asia/Shanghai")

COOLDOWN_FILENAMES: dict[str, str] = {
    "boss": "boss-risk-cooldown.json",
    "liepin": "liepin-risk-cooldown.json",
    "51job": "51job-risk-cooldown.json",
    "zhilian": "zhilian-risk-cooldown.json",
}

PURE_MODE_FORBIDDEN_REQUEST_TOKENS: tuple[str, ...] = (
    "boss-activity",
    "chrome-cdp",
    "/api/sending/tasks/recent",
    "chat-replies",
    "sending-policy",
)

AllowPredicate = Callable[[int, str], bool]


def _pump_stream(stream: Any, target_queue: queue.Queue[str], buffer: list[str]) -> None:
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


def wait_port_free(host: str, port: int, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.5)
            if sock.connect_ex((host, port)) != 0:
                return
        time.sleep(0.25)
    raise RuntimeError(f"Port {host}:{port} did not become free within {timeout}s")


def wait_until(
    predicate: Callable[[], bool],
    *,
    timeout: float = 15.0,
    interval: float = 0.15,
    description: str = "condition",
) -> None:
    deadline = time.monotonic() + timeout
    last_exc: Exception | None = None
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except Exception as exc:  # pragma: no cover - diagnostic retry
            last_exc = exc
        time.sleep(interval)
    detail = f" (last error: {last_exc})" if last_exc else ""
    raise AssertionError(f"Timed out waiting for {description} after {timeout}s{detail}")


@dataclass(frozen=True)
class IsolatedServer:
    app_url: str
    api_url: str
    runtime_dir: Path
    task_dir: Path


@contextmanager
def start_isolated_server(tag: str) -> Iterator[IsolatedServer]:
    assert CHROMIUM_PATH.is_file(), f"Missing Playwright Chromium binary: {CHROMIUM_PATH}"
    wait_port_free("127.0.0.1", 8000, timeout=15.0)
    wait_port_free("127.0.0.1", 5173, timeout=15.0)

    safe_tag = re.sub(r"[^a-zA-Z0-9_-]", "-", tag).strip("-") or "suite"
    task_rel = f"work/harness-ag/e2e-{safe_tag}-{uuid.uuid4().hex[:8]}"
    runtime_rel = f"{task_rel}/tests/runtime"
    task_dir = PROJECT_ROOT / task_rel
    runtime_dir = PROJECT_ROOT / runtime_rel
    runtime_dir.mkdir(parents=True, exist_ok=True)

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
    for thread in threads:
        thread.start()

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

        yield IsolatedServer(
            app_url=APP_URL,
            api_url=API_URL,
            runtime_dir=runtime_dir,
            task_dir=task_dir,
        )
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
        for thread in threads:
            thread.join(timeout=2)
        wait_port_free("127.0.0.1", 8000, timeout=15.0)
        wait_port_free("127.0.0.1", 5173, timeout=15.0)
        shutil.rmtree(task_dir, ignore_errors=True)


@dataclass
class E2EPageSession:
    page: Page
    console_errors: list[str] = field(default_factory=list)
    page_errors: list[str] = field(default_factory=list)
    http_errors: list[str] = field(default_factory=list)
    recorded_requests: list[tuple[str, str]] = field(default_factory=list)
    _allow_rules: list[AllowPredicate] = field(default_factory=list)
    _allowed_resource_urls: set[tuple[int, str]] = field(default_factory=set)

    @contextmanager
    def allow_http(self, predicate: AllowPredicate) -> Iterator[None]:
        """Temporarily allow specific deliberately injected HTTP errors (and their matching console line)."""
        self._allow_rules.append(predicate)
        try:
            yield
        finally:
            self._allow_rules.remove(predicate)

    def _is_allowed_http(self, status: int, url: str) -> bool:
        return any(rule(status, url) for rule in self._allow_rules)

    def _is_allowed_console_resource_error(self, text: str, loc_url: str) -> bool:
        if "Failed to load resource" not in text:
            return False
        status_match = re.search(r"status of (\d{3})", text)
        status = int(status_match.group(1)) if status_match else 0
        if loc_url and (status, loc_url) in self._allowed_resource_urls:
            return True
        if status and any(
            recorded_status == status and self._is_allowed_http(recorded_status, recorded_url)
            for recorded_status, recorded_url in self._allowed_resource_urls
        ):
            return True
        return False

    def clear_recorded_requests(self) -> None:
        self.recorded_requests.clear()

    def assert_no_forbidden_requests(
        self,
        forbidden_tokens: tuple[str, ...] = PURE_MODE_FORBIDDEN_REQUEST_TOKENS,
    ) -> None:
        hits = [
            f"{method} {url}"
            for method, url in self.recorded_requests
            if any(token.lower() in url.lower() for token in forbidden_tokens)
        ]
        assert hits == [], f"Unexpected forbidden pure-mode requests: {hits}"

    def assert_clean(self) -> None:
        assert self.console_errors == [], f"Unexpected browser console errors: {self.console_errors}"
        assert self.page_errors == [], f"Unexpected uncaught page errors: {self.page_errors}"
        assert self.http_errors == [], f"Unexpected >=400 HTTP responses: {self.http_errors}"


@contextmanager
def open_e2e_page(
    *,
    width: int = 1280,
    height: int = 800,
    allow_http: AllowPredicate | None = None,
) -> Iterator[E2EPageSession]:
    assert CHROMIUM_PATH.is_file(), f"Missing Playwright Chromium binary: {CHROMIUM_PATH}"

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(CHROMIUM_PATH), headless=True)
        context = browser.new_context(viewport={"width": width, "height": height})
        page = context.new_page()
        session = E2EPageSession(page=page)
        if allow_http is not None:
            session._allow_rules.append(allow_http)

        def on_request(req: Request) -> None:
            session.recorded_requests.append((req.method, req.url))

        def on_response(resp: Response) -> None:
            if resp.status < 400 or resp.url.endswith("/favicon.ico"):
                return
            if session._is_allowed_http(resp.status, resp.url):
                session._allowed_resource_urls.add((resp.status, resp.url))
                return
            session.http_errors.append(f"{resp.status} {resp.url}")

        def on_console(msg: ConsoleMessage) -> None:
            if msg.type != "error":
                return
            loc_url = (msg.location or {}).get("url", "")
            if loc_url.endswith("/favicon.ico") and "404" in msg.text:
                return
            if session._is_allowed_console_resource_error(msg.text, loc_url):
                return
            session.console_errors.append(f"{msg.text} ({loc_url})" if loc_url else msg.text)

        def on_page_error(exc: Exception) -> None:
            session.page_errors.append(str(exc))

        page.on("request", on_request)
        page.on("response", on_response)
        page.on("console", on_console)
        page.on("pageerror", on_page_error)

        try:
            yield session
        finally:
            context.close()
            browser.close()


def assert_no_horizontal_overflow(page: Page, route_path: str) -> None:
    has_overflow, scroll_w, inner_w = page.evaluate(
        "() => [document.documentElement.scrollWidth > window.innerWidth, "
        "document.documentElement.scrollWidth, window.innerWidth]"
    )
    assert not has_overflow, f"Horizontal overflow on {route_path}: scrollWidth={scroll_w} > innerWidth={inner_w}"


def api_request(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    *,
    token: str = "",
    api_url: str = API_URL,
    app_url: str = APP_URL,
    timeout: float = 20.0,
) -> Any:
    url = f"{api_url}{path}"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Origin": app_url}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["X-Session-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise AssertionError(f"API {method} {path} failed with {exc.code}: {detail}") from exc


def get_session_token(*, api_url: str = API_URL, app_url: str = APP_URL) -> str:
    return str(api_request("GET", "/api/session", api_url=api_url, app_url=app_url)["session_token"])


def set_connector_mode(enabled: bool, *, token: str = "") -> dict[str, Any]:
    tok = token or get_session_token()
    return api_request("PUT", "/api/settings/workspace-mode", {"boss_connector_enabled": enabled}, token=tok)


def reset_resume_defaults(*, token: str = "") -> dict[str, Any]:
    tok = token or get_session_token()
    return api_request("POST", "/api/settings/resume-defaults/reset", {}, token=tok)


def clear_all_cooldowns(*, token: str = "") -> None:
    tok = token or get_session_token()
    for platform in COOLDOWN_FILENAMES:
        api_request("POST", f"/api/settings/risk-cooldown/clear?platform={platform}", {}, token=tok)


def clear_company_blacklist(*, token: str = "") -> None:
    tok = token or get_session_token()
    data = api_request("GET", "/api/settings/company-blacklist", token=tok)
    for item in data.get("items", []):
        company = item.get("company")
        if company:
            encoded = urllib.request.quote(str(company), safe="")
            api_request("DELETE", f"/api/settings/company-blacklist?company={encoded}", token=tok)


@contextmanager
def risk_cooldown_file(
    runtime_dir: Path,
    platform: str,
    *,
    reason_code: str = "safety_login_required",
    minutes: int = 15,
    module: str = "collection",
    message: str = "",
) -> Iterator[Path]:
    filename = COOLDOWN_FILENAMES[platform]
    path = runtime_dir / filename
    now = datetime.now(SHANGHAI_TZ)
    payload = {
        "schema": 1,
        "module": module,
        "reason_code": reason_code,
        "triggered_at": now.isoformat(),
        "expires_at": (now + timedelta(minutes=minutes)).isoformat(),
        "message": message,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    try:
        yield path
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def rewrite_create_to_fixture(route: Route) -> None:
    """Rewrite POST /api/collection/tasks connector_mode to 'fixture' for offline E2E."""
    if route.request.method != "POST":
        route.continue_()
        return
    payload = json.loads(route.request.post_data or "{}")
    if isinstance(payload.get("search"), dict):
        payload["search"]["connector_mode"] = "fixture"
        payload["search"]["cdp_url"] = None
    route.continue_(post_data=json.dumps(payload, ensure_ascii=False))


def select_city(page: Page, city_name: str) -> None:
    city_select = page.locator(".search-grid .el-select").nth(0)
    city_select.click()
    city_input = city_select.locator("input")
    city_input.fill(city_name)
    page.locator(".el-select-dropdown__item:visible", has_text=city_name).first.click()


def ensure_candidate_profile(*, token: str = "") -> dict[str, Any]:
    """Idempotently seed facts, preferences, and confirmed resume selection for full offline E2E."""
    tok = token or get_session_token()
    current = api_request("GET", "/api/candidate/current", token=tok)
    if not current.get("facts"):
        facts_payload = {
            "basic_info": [
                {
                    "id": "basic-name",
                    "label": "姓名",
                    "text": "测试候选人",
                    "source": {"kind": "manual", "locator": "e2e"},
                },
                {
                    "id": "basic-phone",
                    "label": "电话",
                    "text": "13800000001",
                    "source": {"kind": "manual", "locator": "e2e"},
                },
            ],
            "education": [
                {
                    "id": "edu-001",
                    "text": "虚构大学 计算机科学与技术 本科 2018-2022",
                    "source": {"kind": "manual", "locator": "e2e"},
                }
            ],
            "skills": [
                {
                    "id": "skill-python",
                    "text": "Python、FastAPI、SQLite 后端接口研发与自动化测试",
                    "source": {"kind": "manual", "locator": "e2e"},
                },
                {
                    "id": "skill-http",
                    "text": "HTTP 协议调试、Playwright 浏览器测试与日志排查",
                    "source": {"kind": "manual", "locator": "e2e"},
                },
            ],
            "projects": [
                {
                    "id": "proj-bench",
                    "name": "本地求职工作台后端引擎",
                    "role": "后端开发",
                    "time": "2024-2026",
                    "source": {"kind": "manual", "locator": "e2e"},
                    "groups": [],
                    "content": [
                        {
                            "id": "proj-bench-c1",
                            "text": "基于 Python 和 FastAPI 设计离线任务调度与状态持久化接口。",
                            "source": {"kind": "manual", "locator": "e2e"},
                        },
                        {
                            "id": "proj-bench-c2",
                            "text": "搭建 SQLite 单用户事务存储与端到端回归测试流水线。",
                            "source": {"kind": "manual", "locator": "e2e"},
                        },
                    ],
                }
            ],
        }
        api_request(
            "POST",
            "/api/candidate/facts",
            {"payload": facts_payload, "review_confirmed": True},
            token=tok,
        )
    if not current.get("preferences"):
        api_request(
            "POST",
            "/api/candidate/preferences",
            {
                "payload": {
                    "target_directions": ["Python 后端"],
                    "hard_limits": ["不接受单休"],
                    "priorities": ["双休"],
                    "ai_assist_enabled": True,
                }
            },
            token=tok,
        )
    current = api_request("GET", "/api/candidate/current", token=tok)
    fact_version_id = str(current["facts"]["id"])
    existing_selection = current.get("selection")
    existing_confirmed = bool(
        isinstance(existing_selection, dict)
        and isinstance(existing_selection.get("payload"), dict)
        and existing_selection["payload"].get("display_counts_confirmed")
    )
    if not existing_confirmed:
        selection_payload = {
            "projects": [
                {
                    "id": "proj-bench",
                    "fixed": True,
                    "candidate_content_ids": ["proj-bench-c2"],
                    "fixed_content_ids": ["proj-bench-c1"],
                }
            ],
            "fixed_skill_ids": ["skill-python"],
            "candidate_skill_ids": ["skill-http"],
            "work_experiences": [],
            "project_display_count": 1,
            "project_item_display_count": 2,
            "skill_display_count": 2,
            "work_item_display_count": 0,
            "display_counts_confirmed": True,
            "target_pages": "1",
        }
        save_body: dict[str, Any] = {
            "expected_current_fact_version_id": fact_version_id,
            "payload": selection_payload,
        }
        if isinstance(existing_selection, dict) and existing_selection.get("id"):
            save_body["expected_current_selection_version_id"] = str(existing_selection["id"])
        api_request("POST", "/api/candidate/selection", save_body, token=tok)
    return api_request("GET", "/api/candidate/current", token=tok)


def seed_manual_job(
    *,
    title: str,
    company: str,
    source_url: str,
    jd_text: str,
    city: str = "广州",
    salary: str = "15-20K",
    token: str = "",
) -> int:
    tok = token or get_session_token()
    res = api_request(
        "POST",
        "/api/collection/manual-jobs",
        {
            "title": title,
            "company": company,
            "city": city,
            "salary": salary,
            "source_url": source_url,
            "jd_text": jd_text,
            "conflict_action": "detect",
        },
        token=tok,
    )
    if res.get("status") == "duplicate":
        duplicates = res.get("duplicates") or []
        if duplicates:
            return int(duplicates[0]["job_id"])
    return int(res["job"]["job_id"])


def run_review_batch_and_wait(
    job_ids: list[int],
    *,
    auto_generate_greetings: bool = False,
    token: str = "",
    timeout: float = 25.0,
) -> dict[str, Any]:
    tok = token or get_session_token()
    batch = api_request(
        "POST",
        "/api/reviews/batches",
        {
            "mode": "fake",
            "job_ids": job_ids,
            "auto_generate_greetings": auto_generate_greetings,
        },
        token=tok,
    )
    batch_id = str(batch["id"])
    api_request("POST", f"/api/reviews/batches/{batch_id}/run", {}, token=tok)

    result_box: dict[str, Any] = {}

    def _done() -> bool:
        state = api_request("GET", f"/api/reviews/batches/{batch_id}", token=tok)
        result_box["state"] = state
        if state["status"] == "failed":
            raise AssertionError(f"Review batch failed: {state}")
        return state["status"] == "completed"

    wait_until(_done, timeout=timeout, interval=0.25, description=f"review batch {batch_id} completion")
    return result_box["state"]


def set_job_followup(
    job_id: int,
    action: str,
    *,
    resume_version_id: str | None = None,
    token: str = "",
) -> dict[str, Any]:
    tok = token or get_session_token()
    history = api_request("GET", f"/api/sending/jobs/{job_id}/followup", token=tok)
    expected_seq = int(history[0].get("seq", history[0].get("version_seq", 0))) if history else 0
    payload: dict[str, Any] = {"status": action, "expected_version_seq": expected_seq}
    if resume_version_id:
        payload["resume_version_id"] = resume_version_id
    return api_request("POST", f"/api/sending/jobs/{job_id}/followup", payload, token=tok)


def create_material_and_wait(
    job_id: int,
    review_item_id: int,
    *,
    request_kind: str = "both",
    token: str = "",
    timeout: float = 35.0,
) -> dict[str, Any]:
    tok = token or get_session_token()
    req = api_request(
        "POST",
        "/api/materials/requests",
        {
            "job_id": job_id,
            "review_item_id": review_item_id,
            "mode": "fake",
            "request_kind": request_kind,
        },
        token=tok,
    )
    req_id = str(req["id"])
    box: dict[str, Any] = {}

    def _done() -> bool:
        state = api_request("GET", f"/api/materials/requests/{req_id}", token=tok)
        box["state"] = state
        if state["status"] in {"failed", "interrupted"}:
            raise AssertionError(f"Material request {req_id} ended in {state['status']}: {state}")
        return state["status"] == "completed"

    wait_until(_done, timeout=timeout, interval=0.3, description=f"material request {req_id} completion")
    return box["state"]
