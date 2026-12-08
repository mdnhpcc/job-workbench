from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Route, sync_playwright

from backend.collection.connectors.boss import DETAIL_EXTRACT_SCRIPT, LIST_EXTRACT_SCRIPT, SAFETY_SCRIPT, build_fixture_url, build_search_parameters, interruptible_wait
from backend.collection.schemas import Card, Detail


class SafetySignal(RuntimeError):
    pass


class FixtureConnector:
    """Real Chromium connector constrained to locally fulfilled fixture pages."""
    def __init__(self, fixture_id: str, *, executable_path: Path, fixture_root: Path):
        if fixture_id not in {"local-basic", "local-safety"}:
            raise ValueError("REAL_PLATFORM_NOT_AUTHORIZED")
        self.fixture_id = fixture_id
        self.executable_path = executable_path
        self.fixture_root = fixture_root
        self.actions: list[str] = []
        self.requests: list[str] = []
        self.blocked_requests: list[str] = []
        self.cards: dict[str, dict] = {}
        self._playwright = self._browser = self._page = None
        self._detail_page = None
        self._list_parameters = None
        self.list_state = "not_started"

    def __enter__(self):
        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch(executable_path=str(self.executable_path), headless=True)
        context = self._browser.new_context(service_workers="block")
        self._page = context.new_page()
        self._page.route("**/*", self._route)
        return self

    def __exit__(self, *_):
        if self._browser is not None:
            self._browser.close()
        if self._playwright is not None:
            self._playwright.stop()

    def _route(self, route: Route) -> None:
        url = route.request.url
        if not url.startswith("http://fixture.local/"):
            self.blocked_requests.append(url)
            route.abort("blockedbyclient")
            return
        self.requests.append(url)
        parsed = urlsplit(url)
        if parsed.path.endswith("/safety"):
            body = (self.fixture_root / "safety.html").read_text(encoding="utf-8")
        elif parsed.path.endswith("/detail"):
            job_id = (parse_qs(parsed.query).get("job_id") or [""])[0]
            card = self.cards.get(job_id, {})
            body = (self.fixture_root / "detail.html").read_text(encoding="utf-8")
            for key in ("title", "company", "city", "salary", "experience", "education"):
                body = body.replace("{{" + key.upper() + "}}", str(card.get(key) or ""))
        else:
            body = (self.fixture_root / "list.html").read_text(encoding="utf-8")
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)

    def _check_safety(self) -> None:
        signal = str(self._page.evaluate(SAFETY_SCRIPT) or "")
        self.actions.append(f"safety:{signal or 'clear'}")
        if signal:
            raise SafetySignal(signal)

    def list_batch(self, batch_number: int, search: dict) -> list[Card]:
        parameters = build_search_parameters(search, batch_number)
        if self._list_parameters == parameters:
            self.actions.append(f"list_advance:{batch_number}")
            self.list_state = "confirmed_end"  # the static fixture has one finite batch
            return []
        self._list_parameters = parameters
        self.list_state = "advanced"
        kind = "safety" if self.fixture_id == "local-safety" else "list"
        self.actions.append(f"list_navigate:{batch_number}")
        self._page.goto(build_fixture_url(self.fixture_id, kind, parameters), wait_until="domcontentloaded")
        self._check_safety()
        raw = self._page.evaluate(LIST_EXTRACT_SCRIPT)
        cards = [Card.model_validate(item) for item in raw]
        self.cards.update({card.stable_job_id: card.model_dump(mode="json") for card in cards})
        self.actions.append(f"list_extract:{len(cards)}")
        return cards

    def detail(self, stable_job_id: str) -> Detail:
        if self._detail_page is None:
            self._detail_page = self._page.context.new_page()
            self._detail_page.route("**/*", self._route)
        list_page = self._page
        self._page = self._detail_page
        try:
            return self._detail_on_page(stable_job_id)
        finally:
            self._page = list_page

    def _detail_on_page(self, stable_job_id: str) -> Detail:
        self.actions.append(f"detail_navigate:{stable_job_id}")
        self._page.goto(build_fixture_url(self.fixture_id, "detail", {"job_id": stable_job_id}), wait_until="domcontentloaded")
        self._check_safety()
        value = Detail.model_validate(self._page.evaluate(DETAIL_EXTRACT_SCRIPT))
        self.actions.append(f"detail_extract:{stable_job_id}")
        return value

    def wait(self, seconds: float, stopped) -> bool:
        self.actions.append(f"wait:{seconds:.3f}")
        return interruptible_wait(seconds, stopped)


class InMemoryFixtureConnector:
    """Deterministic repository-test double; production always uses FixtureConnector."""
    def __init__(self, fixture_id: str):
        self.fixture_id = fixture_id
        self.actions: list[str] = []
        self.requests: list[str] = []
        self.blocked_requests: list[str] = []
        self.list_state = "not_started"

    def __enter__(self): return self
    def __exit__(self, *_): return None

    def list_batch(self, batch_number: int, _search: dict) -> list[Card]:
        self.actions.append(f"list:{batch_number}")
        if self.fixture_id == "local-safety":
            raise SafetySignal("captcha")
        if batch_number > 1:
            self.list_state = "confirmed_end"
            return []
        self.list_state = "advanced"
        return [
            Card(stable_job_id="fixture-python-001", url="/job_detail/fixture-python-001.html", title="Python 后端工程师", company="虚构星河科技有限公司", city="广州", salary="8-15K", experience="3-5年", education="本科", employment_type="full_time"),
            Card(stable_job_id="fixture-low-002", url="/job_detail/fixture-low-002.html", title="运营专员", company="虚构低薪公司", city="广州", salary="6-9K", experience="1-3年", education="大专", employment_type="full_time"),
            Card(stable_job_id="fixture-open-003", url="/job_detail/fixture-open-003.html", title="平台开发工程师", company="虚构云帆实验室", city="", salary="面议", experience="", education="", employment_type="unknown"),
        ]

    def detail(self, stable_job_id: str) -> Detail:
        self.actions.append(f"detail:{stable_job_id}")
        company = "虚构星河科技有限公司" if stable_job_id.endswith("001") else "虚构云帆实验室"
        raw = f"职位描述\nPython 后端工程师\n城市：广州\n薪资：8-15K\n经验：3-5年\n学历：本科\n岗位职责\n负责本地求职工作台接口开发和数据一致性验证。\n编写自动化测试并维护可靠的离线流程。\n岗位要求\n熟悉 Python、SQLite 与 Web API。\n能够清晰记录证据并处理失败回滚。\n福利待遇\n双休、培训与弹性安排。\n公司：{company}\n联系人：李经理 13800138000\n邮箱：hr@example.test\n地址：广州市天河区虚构路88号"
        return Detail(raw_text=raw, acquired_at=datetime.now(timezone.utc).isoformat())

    def wait(self, _seconds: float, stopped) -> bool:
        return stopped()
