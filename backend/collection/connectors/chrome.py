from __future__ import annotations

import re
import time
from urllib.parse import urlencode, urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Route, sync_playwright

from backend.collection.connectors.boss import (
    DETAIL_EXTRACT_SCRIPT, LIST_END_SCRIPT, LIST_EXTRACT_SCRIPT, SAFETY_SCRIPT, SCROLL_LIST_SCRIPT,
    build_search_parameters, filter_verification_script, require_verified_filters, interruptible_wait,
)
from backend.collection.connectors.fixture import SafetySignal
from backend.collection.schemas import Card, Detail


# User-authorized production static hosts and browser resource types.
BOSS_CDN_HOSTS = frozenset({'static.zhipin.com', 'img.bosszhipin.com'})
BOSS_CDN_TYPES = frozenset({'script', 'stylesheet', 'font', 'image'})


class ChromeConnector:
    """Attach to an explicitly supplied local CDP endpoint and own one new tab."""

    def __init__(self, cdp_url: str, *, _test_origin: str | None = None):
        parsed = urlsplit(cdp_url or "")
        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError("INVALID_CDP_PORT") from exc
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"} or not port or parsed.username or parsed.password or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            raise ValueError("LOOPBACK_CDP_REQUIRED")
        if _test_origin is not None:
            test = urlsplit(_test_origin)
            if test.scheme != "http" or test.hostname not in {"127.0.0.1", "localhost"} or not test.port or test.username or test.password or test.path not in {"", "/"} or test.query or test.fragment:
                raise ValueError("LOOPBACK_TEST_ORIGIN_REQUIRED")
        self.cdp_url = cdp_url
        self._origin = _test_origin.rstrip("/") if _test_origin else "https://www.zhipin.com"
        self._playwright = self._browser = self._page = None
        self.actions: list[str] = []
        self.requests: list[str] = []
        self.blocked_requests: list[str] = []
        self._navigation_signal = ""
        self._stopped = lambda: False
        self._load_timeout = 15.0
        self._loading_context_retry_used = False
        self._detail_page = None
        self._list_parameters = None
        self._loaded_ids: set[str] = set()
        self.list_state = "not_started"

    def __enter__(self):
        self._playwright = sync_playwright().start()
        try:
            self._browser = self._playwright.chromium.connect_over_cdp(self.cdp_url, timeout=5000)
            if not self._browser.contexts:
                raise RuntimeError("CDP_CONTEXT_MISSING")
            self._page = self._browser.contexts[0].new_page()
            self._page.route("**/*", self._route)
            self._page.route_web_socket("**/*", lambda route: route.close())
            self.actions.append("cdp_connected")
            return self
        except Exception:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *_):
        # The attached browser and its existing tabs belong to the user.
        if self._page is not None:
            self._page.close()
        if self._detail_page is not None:
            self._detail_page.close()
        if self._browser is not None:
            self._browser.close()
        if self._playwright is not None:
            self._playwright.stop()

    def _allowed(self, url: str, resource_type: str, method: str = "GET") -> bool:
        parsed = urlsplit(url)
        origin = urlsplit(self._origin)
        if self._origin == "https://www.zhipin.com" and method == "POST":
            return (
                parsed.scheme == "https"
                and parsed.netloc.lower() in {"www.zhipin.com", "www.zhipin.com:443"}
                and parsed.username is None and parsed.password is None
                and parsed.path == "/wapi/zpgeek/search/joblist.json"
                and resource_type in {"xhr", "fetch"}
            )
        if self._origin == "https://www.zhipin.com" and parsed.hostname in BOSS_CDN_HOSTS:
            return (
                parsed.scheme == "https"
                and parsed.netloc.lower() in {parsed.hostname, parsed.hostname + ":443"}
                and parsed.username is None and parsed.password is None
                and method in {"GET", "HEAD"}
                and resource_type in BOSS_CDN_TYPES
            )
        if method not in {"GET", "HEAD"} or parsed.scheme != origin.scheme or parsed.netloc != origin.netloc:
            return False
        if resource_type != "document":
            return True
        return parsed.path == "/web/geek/job" or bool(re.fullmatch(r"/job_detail/[A-Za-z0-9_-]+\.html", parsed.path))

    def _route(self, route: Route) -> None:
        url = route.request.url
        if not self._allowed(url, route.request.resource_type, route.request.method):
            self.blocked_requests.append(url)
            if route.request.resource_type == "document":
                path = urlsplit(url).path.lower()
                if "captcha" in path or "verify" in path:
                    self._navigation_signal = "captcha"
                elif "login" in path or "signin" in path:
                    self._navigation_signal = "login_required"
            route.abort("blockedbyclient")
            return
        self.requests.append(url)
        route.continue_()

    def _check_safety(self) -> None:
        if self._navigation_signal:
            raise SafetySignal(self._navigation_signal)
        signal = str(self._page.evaluate(SAFETY_SCRIPT) or "")
        self.actions.append(f"safety:{signal or 'clear'}")
        if signal:
            raise SafetySignal(signal)

    def _check_loading(self, deadline: float, failure: str) -> None:
        if self._stopped():
            raise RuntimeError("COLLECTION_STOPPED")
        try:
            self._check_safety()
        except PlaywrightError as exc:
            # A page navigation can replace the context during this read.
            # Retry only this known race, once within the navigation's deadline.
            if self._loading_context_retry_used or "execution context was destroyed" not in str(exc).lower():
                raise
            self._loading_context_retry_used = True
            if self._stopped():
                raise RuntimeError("COLLECTION_STOPPED") from exc
            if time.monotonic() >= deadline:
                raise TimeoutError(failure) from exc
            self._page.wait_for_timeout(min(50, max(0, (deadline - time.monotonic()) * 1000)))
            self._check_loading(deadline, failure)
            return
        if time.monotonic() >= deadline:
            raise TimeoutError(failure)

    def _pause_loading(self, deadline: float, failure: str) -> None:
        self._check_loading(deadline, failure)
        self._page.wait_for_timeout(min(200, max(0, (deadline - time.monotonic()) * 1000)))
        self._check_loading(deadline, failure)

    def _read_loading(self, script: str, deadline: float, failure: str):
        """Read list DOM with the navigation's existing single context-race budget."""
        self._check_loading(deadline, failure)
        page = self._page
        try:
            return page.evaluate(script)
        except PlaywrightError as exc:
            if self._loading_context_retry_used or "execution context was destroyed" not in str(exc).lower():
                raise
            self._loading_context_retry_used = True

            def check_retry_target():
                if self._stopped():
                    raise RuntimeError("COLLECTION_STOPPED") from exc
                if time.monotonic() >= deadline:
                    raise TimeoutError(failure) from exc
                if self._navigation_signal:
                    raise SafetySignal(self._navigation_signal) from exc
                if page is not self._page or page.is_closed():
                    raise exc
                current, origin = urlsplit(page.url), urlsplit(self._origin)
                if (current.scheme != origin.scheme or current.netloc != origin.netloc
                        or current.path not in {"/web/geek/job", "/web/geek/jobs"}):
                    raise exc

            check_retry_target()
            page.wait_for_timeout(min(50, max(0, (deadline - time.monotonic()) * 1000)))
            check_retry_target()
            self._check_loading(deadline, failure)
            check_retry_target()
            return page.evaluate(script)

    def _navigate(self, url: str, *, deadline: float) -> None:
        self._navigation_signal = ""
        self._loading_context_retry_used = False
        self._check_loading(deadline, "BOSS_NAVIGATION_TIMEOUT")
        try:
            self._page.goto(url, wait_until="domcontentloaded", timeout=max(1, (deadline - time.monotonic()) * 1000))
        except PlaywrightError:
            if self._navigation_signal:
                raise SafetySignal(self._navigation_signal) from None
            raise
        if self._navigation_signal:
            raise SafetySignal(self._navigation_signal)

    def list_batch(self, batch_number: int, search: dict) -> list[Card]:
        parameters = build_search_parameters(search, batch_number)
        url = f"{self._origin}/web/geek/job?{urlencode(parameters)}"
        deadline = time.monotonic() + self._load_timeout
        if self._list_parameters != parameters:
            self._navigate(url, deadline=deadline)
            self._list_parameters = parameters
            self._loaded_ids.clear()
            self.actions.append("list_navigate:initial")
        else:
            self._check_loading(deadline, "BOSS_LIST_NOT_READY")
            self._page.evaluate(SCROLL_LIST_SCRIPT)
            self.actions.append(f"list_advance:{batch_number}")
        verified, state = False, None
        while time.monotonic() < deadline - .3:
            state = self._read_loading(filter_verification_script(search), deadline, "BOSS_LIST_NOT_READY")
            if not isinstance(state, dict) or not state.get("verified"):
                if isinstance(state, dict) and state.get("mismatch"):
                    require_verified_filters(state)
                self._pause_loading(deadline, "BOSS_LIST_NOT_READY")
                continue
            verified = True
            raw = self._read_loading(LIST_EXTRACT_SCRIPT, deadline, "BOSS_LIST_NOT_READY")
            ended = self._read_loading(LIST_END_SCRIPT, deadline, "BOSS_LIST_NOT_READY")
            cards = [Card.model_validate(item) for item in raw or []]
            if any(not c.title or not re.fullmatch(r"[A-Za-z0-9_-]+", c.stable_job_id) or c.url != f"/job_detail/{c.stable_job_id}.html" for c in cards):
                raise ValueError("BOSS_LIST_PARSE_FAILED")
            new = {card.stable_job_id: card for card in cards if card.stable_job_id not in self._loaded_ids}
            if new or ended:
                self._loaded_ids.update(new)
                self.list_state = "confirmed_end" if ended else "advanced"
                self.actions.append(f"list_extract_new:{len(new)}")
                return list(new.values())
            self._pause_loading(deadline, "BOSS_LIST_NOT_READY")
        if not verified:
            require_verified_filters(state)
        self.list_state = "no_progress"
        return []

    def detail(self, stable_job_id: str) -> Detail:
        if self._detail_page is None:
            self._detail_page = self._browser.contexts[0].new_page()
            self._detail_page.route("**/*", self._route)
            self._detail_page.route_web_socket("**/*", lambda route: route.close())
        list_page = self._page
        self._page = self._detail_page
        try:
            return self._detail_on_page(stable_job_id)
        finally:
            self._page = list_page

    def _detail_on_page(self, stable_job_id: str) -> Detail:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", stable_job_id):
            raise ValueError("INVALID_JOB_ID")
        self.actions.append(f"detail_navigate:{stable_job_id}")
        deadline = time.monotonic() + self._load_timeout
        self._navigate(f"{self._origin}/job_detail/{stable_job_id}.html", deadline=deadline)
        while True:
            self._check_loading(deadline, "BOSS_DETAIL_NOT_READY")
            value = Detail.model_validate(self._page.evaluate(DETAIL_EXTRACT_SCRIPT))
            # A heading, blank container or loading label is not a valid JD.
            if len(re.sub(r"[\W_]+", "", value.raw_text)) >= 20:
                break
            self._pause_loading(deadline, "BOSS_DETAIL_NOT_READY")
        self.actions.append(f"detail_extract:{stable_job_id}")
        return value

    def wait(self, seconds: float, stopped) -> bool:
        self._stopped = stopped
        self.actions.append(f"wait:{seconds:.3f}")
        return interruptible_wait(seconds, stopped)
