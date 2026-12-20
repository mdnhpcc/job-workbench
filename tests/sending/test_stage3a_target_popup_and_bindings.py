from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import sync_playwright

from backend.job_bindings import get_job_chat_binding, upsert_job_chat_binding
from backend.sending.boss_connector import (
    _BODY_TEXT_JS,
    _CHAT_LIST_TEXTS_JS,
    _CONTACT_EVAL_JS,
    _DETAIL_HR_EXTRACT_JS,
    _HAS_CHAT_CONTROLS_JS,
    _OBSERVE_TARGET_JS,
    _POPUP_INSPECT_JS,
    _TITLE_AND_BODY_JS,
    CHAT_LIST_ROWS,
    JOB_CLOSED_MARKERS,
    BossChatConnector,
)
from backend.sending.connector import (
    BeforeActionFailure,
    JobClosedFailure,
    _clean_hr_name,
    is_anonymous_company_placeholder,
    target_matches,
)
from tests.support.sending_fixtures import service

ROOT = Path(__file__).resolve().parents[2]
CHROME = ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe"


class _ScriptedClient:
    def __init__(self, handler, *, initial_url: str = "https://www.zhipin.com/job_detail/anon-job-1.html"):
        self._handler = handler
        self.current_url = initial_url
        self.active_target_id = "tab-1"
        self.clicks: list[tuple[float, float]] = []
        self.closed = False

    def connect(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True

    def list_targets(self) -> list[dict[str, str]]:
        return [{"targetId": self.active_target_id, "url": self.current_url}]

    def open_tab(self) -> str:
        return self.active_target_id

    def navigate(self, url: str, timeout_ms: int = 10000, target_id: str | None = None) -> None:
        self.current_url = url

    def adopt_tab(self, target_id: str, *, own: bool = True, close_previous_owned: bool = False) -> None:
        self.active_target_id = target_id

    def close_target(self, target_id: str) -> None:
        pass

    def switch_target(self, target_id: str) -> None:
        self.active_target_id = target_id

    def click_at(self, x: float, y: float) -> None:
        self.clicks.append((x, y))

    def evaluate(self, expression: str, args: list[Any] | None = None, timeout_ms: int = 4000, target_id: str | None = None):
        return self.current_url, self._handler(self, expression, args or [])


def _fast_connector(client_holder: dict[str, Any] | None = None) -> BossChatConnector:
    def factory(_cdp: str, **_kwargs: Any) -> Any:
        assert client_holder is not None
        return client_holder["client"]

    connector = BossChatConnector(
        "http://127.0.0.1:9222",
        _test_origin="http://127.0.0.1:18080",
        sleep_fn=lambda _sec: None,
        client_factory=factory if client_holder is not None else None,
    )
    connector._poll_sleep = lambda _sec: None  # type: ignore[method-assign]
    return connector


@pytest.fixture(scope="module")
def browser_page():
    if not CHROME.is_file():
        pytest.skip("controlled Chromium missing")
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=str(CHROME), headless=True)
        try:
            page = browser.new_page()
            yield page
        finally:
            browser.close()


# ---------------------------------------------------------------------------
# 1. Anonymous company placeholder & HR name cleaning
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "company",
    [
        "某科技公司",
        "某知名互联网大厂",
        "某AI创业公司",
        "某上市公司",
        "某 医疗 机构",
        "某外企（北京）",
        "保密公司",
        "匿名企业",
        "保密机构",
        "招聘方已隐藏公司名",
        "提示：该公司已隐藏名称，请沟通了解",
    ],
)
def test_is_anonymous_company_placeholder_positive(company: str) -> None:
    assert is_anonymous_company_placeholder(company) is True


@pytest.mark.parametrize(
    "company",
    [
        "",
        "   ",
        "字节跳动科技有限公司",
        "阿里云计算有限公司",
        "腾讯科技",
        "虚构网络工作室",
        "某某",
        "某人",
    ],
)
def test_is_anonymous_company_placeholder_negative(company: str) -> None:
    assert is_anonymous_company_placeholder(company) is False


def test_clean_hr_name_strips_activity_and_zero_width() -> None:
    assert _clean_hr_name("张女士 · 刚刚活跃") == "张女士"
    assert _clean_hr_name("王先生·3日内活跃") == "王先生"
    assert _clean_hr_name("李经理\u200b | 2个月前活跃") == "李经理"
    assert _clean_hr_name("陈女士在线") == "陈女士"
    assert _clean_hr_name("赵总监 - 本周活跃") == "赵总监"
    assert _clean_hr_name("周主管  刚刚活跃") == "周主管"
    assert _clean_hr_name("林女士") == "林女士"


# ---------------------------------------------------------------------------
# 2. Authoritative job ID extraction via DOM / attributes / HTML / Vue
# ---------------------------------------------------------------------------


def test_observe_target_extracts_authoritative_ids_from_links_attrs_html_and_nested_vue(browser_page) -> None:
    # 2a. <a href="/job_detail/<id>.html">
    browser_page.set_content(
        """
        <div class="chat-conversation">
          <a href="/job_detail/abc98765XYZ.html?securityId=sec1">查看职位</a>
          <div class="boss-name">张女士 · 刚刚活跃</div>
          <div class="company-name">示例科技</div>
          <div class="position-main">Python 后端工程师</div>
        </div>
        """
    )
    obs = browser_page.evaluate(_OBSERVE_TARGET_JS)
    assert "abc98765XYZ" in obs.get("htmlJobIds", "")
    assert obs.get("hrName") == "张女士"
    assert obs.get("observedCompany") == "示例科技"
    assert target_matches({"job_ref": "abc98765XYZ", "company": "另一家公司", "title": "完全不同标题"}, obs) is True

    # 2b. Query param encryptJobId / jobId / jid + data-encrypt-job-id / data-encrypt-boss-id
    browser_page.set_content(
        """
        <div class="chat-conversation" data-encrypt-job-id="encJob_2222" data-encrypt-boss-id="encBoss_9999">
          <a href="/web/geek/job?jid=jid_3333&amp;jobId=qid_4444">职位</a>
        </div>
        """
    )
    obs = browser_page.evaluate(_OBSERVE_TARGET_JS)
    assert obs.get("encryptJobId") == "encJob_2222"
    assert obs.get("encryptBossId") == "encBoss_9999"
    assert "jid_3333" in obs.get("htmlJobIds", "")
    assert "qid_4444" in obs.get("htmlJobIds", "")
    assert target_matches({"job_ref": "encJob_2222", "company": "X", "title": "Y"}, obs) is True

    # 2c. outerHTML regex extraction (without returning raw HTML)
    browser_page.set_content(
        """
        <div class="chat-conversation">
          <script type="application/json">{"encryptJobId":"htmlEncJob777","company":"保密"}</script>
          <span>/job_detail/htmlPathJob888.html</span>
        </div>
        """
    )
    obs = browser_page.evaluate(_OBSERVE_TARGET_JS)
    assert "htmlEncJob777" in obs.get("htmlJobIds", "")
    assert "htmlPathJob888" in obs.get("htmlJobIds", "")
    assert all("<div" not in str(v) for v in obs.values())
    assert target_matches({"job_ref": "htmlEncJob777", "company": "X", "title": "Y"}, obs) is True

    # 2d. 4-level nested Vue 2 & Vue 3 instances with circular references (no infinite loop)
    browser_page.set_content('<div class="chat-conversation"><span class="title">高级后端</span></div>')
    obs = browser_page.evaluate(
        """() => {
          const host = document.querySelector('.chat-conversation');
          const leaf = { encryptJobId: 'vueDeepJob444', encryptBossId: 'vueBoss444', brandName: 'Vue 科技', bossName: '林女士 · 在线' };
          const l3 = { jobInfo: leaf };
          const l2 = { payload: l3 };
          const l1 = { state: l2 };
          leaf.self = l1;
          l1.cycle = l1;
          host.__vue__ = { currentChat: l1, $el: host };
          host.__vueParentComponent = { proxy: { wrapper: { nested: { deep: { hrName: '王先生' } } } } };
          return ("""
        + _OBSERVE_TARGET_JS
        + """)();
        }"""
    )
    assert obs.get("encryptJobId") == "vueDeepJob444"
    assert obs.get("encryptBossId") == "vueBoss444"
    assert obs.get("brandName") == "Vue 科技"
    assert obs.get("observedCompany") == "Vue 科技"
    assert target_matches({"job_ref": "vueDeepJob444", "company": "A", "title": "B"}, obs) is True


def test_detail_hr_extract_js_supports_boss_and_fixture_markup(browser_page) -> None:
    browser_page.set_content(
        """
        <div class="job-boss-info">
          <h2 class="name">张女士<i class="boss-active-time">刚刚活跃</i></h2>
          <div class="boss-info-attr">招聘主管</div>
        </div>
        """
    )
    data = browser_page.evaluate(_DETAIL_HR_EXTRACT_JS)
    assert data == {"hr_name": "张女士", "hr_title": "招聘主管", "hr_active": "刚刚活跃"}

    browser_page.set_content(
        """
        <div data-hr-name="陈先生 · 3日内活跃" data-hr-title="技术总监" data-hr-active="3日内活跃"></div>
        """
    )
    data = browser_page.evaluate(_DETAIL_HR_EXTRACT_JS)
    assert data == {"hr_name": "陈先生", "hr_title": "技术总监", "hr_active": "3日内活跃"}


# ---------------------------------------------------------------------------
# 3. Anonymous company controlled fallback & anti-misdelivery guards
# ---------------------------------------------------------------------------


def test_target_matches_anonymous_company_controlled_fallback() -> None:
    expected = {
        "job_ref": "anon-id-999",
        "company": "某知名科技公司",
        "title": "资深Python后端开发工程师",
        "detail_hr_name": "张女士 · 刚刚活跃",
    }

    # Full title + matching explicit HR -> allow
    assert target_matches(
        expected,
        {"url": "", "text": "资深Python后端开发工程师", "hrName": "张女士 · 在线"},
    ) is True

    # Truncated title prefix (>=4 chars) + matching explicit HR -> allow
    assert target_matches(
        expected,
        {"url": "", "text": "资深Python后端...", "bossName": "张女士"},
    ) is True

    # Empty explicit HR fields -> allowed to check text body
    assert target_matches(
        expected,
        {"url": "", "text": "资深Python后端开发工程师 张女士 刚刚活跃", "hrName": ""},
    ) is True

    # Same title, different explicit HR -> block!
    assert target_matches(
        expected,
        {"url": "", "text": "资深Python后端开发工程师", "hrName": "李先生"},
    ) is False

    # Missing detail HR name -> block (never degrade to title-only)!
    assert target_matches(
        {"job_ref": "anon-id-999", "company": "某知名科技公司", "title": "资深Python后端开发工程师"},
        {"url": "", "text": "资深Python后端开发工程师 张女士", "hrName": "张女士"},
    ) is False

    # Explicit hrName disagrees even when body text contains target HR name -> block!
    assert target_matches(
        expected,
        {"url": "", "text": "资深Python后端开发工程师 张女士曾浏览", "hrName": "王经理"},
    ) is False

    # Non-anonymous company mismatch must NOT use anonymous HR fallback -> block!
    assert target_matches(
        {
            "job_ref": "real-id-888",
            "company": "真实字节公司",
            "title": "资深Python后端开发工程师",
            "detail_hr_name": "张女士",
        },
        {"url": "", "text": "资深Python后端开发工程师 其他公司", "hrName": "张女士"},
    ) is False

    # Single-char explicit HR must not match -> block!
    assert target_matches(
        expected,
        {"url": "", "text": "资深Python后端开发工程师 张女士", "hrName": "张"},
    ) is False


# ---------------------------------------------------------------------------
# 4. Same-HR-different-job popup: zero click, single-shot stop, batch continues
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "popup_html",
    [
        '<div class="dialog-wrap"><p>您与该 Boss 已沟通过，确定更换沟通职位吗？</p><button class="btn-sure">确定</button></div>',
        '<div class="boss-popup"><p>更换沟通职位将通知Boss</p><button>确认</button></div>',
        '<div role="dialog"><p>您已沟通过，是否沟通新职位？</p><button>确定</button></div>',
    ],
)
def test_popup_inspect_js_detects_switch_job_confirm_without_confirm_coords(browser_page, popup_html: str) -> None:
    browser_page.set_content(popup_html)
    res = browser_page.evaluate(_POPUP_INSPECT_JS)
    assert res == {"kind": "switch_job_confirm"}
    assert "confirmButton" not in res
    assert "x" not in res


def test_boss_connector_stops_on_switch_job_confirm_without_clicking_confirm() -> None:
    def handler(client: _ScriptedClient, expr: str, args: list[Any]):
        if expr == _BODY_TEXT_JS:
            return {"signal": "", "text": "虚构公司 后端工程师"}
        if expr == _TITLE_AND_BODY_JS:
            return {"title": "职位详情", "body": "虚构公司 后端工程师"}
        if expr == _OBSERVE_TARGET_JS:
            return {"url": client.current_url, "text": "虚构公司 后端工程师 job-1"}
        if expr == _DETAIL_HR_EXTRACT_JS:
            return {"hr_name": "张女士", "hr_title": "HRBP", "hr_active": "刚刚活跃"}
        if expr == _CONTACT_EVAL_JS:
            return {"clicked": True, "redirectUrl": "", "x": 100.0, "y": 200.0}
        if expr == _POPUP_INSPECT_JS:
            return {"kind": "switch_job_confirm"}
        if expr == _HAS_CHAT_CONTROLS_JS:
            return {"hasAny": False, "hasVisibleInput": False, "hasChatInput": False, "hasFileInput": False}
        return None

    client = _ScriptedClient(handler, initial_url="http://127.0.0.1:18080/job_detail/job-1.html")
    connector = _fast_connector({"client": client})
    snapshot = {
        "job_id": 1,
        "job_ref": "job-1",
        "company": "虚构公司",
        "title": "后端工程师",
        "job_url": "http://127.0.0.1:18080/job_detail/job-1.html",
    }
    with pytest.raises(BeforeActionFailure, match="^HR_ALREADY_CONTACTED_OTHER_JOB$"):
        connector.perform(snapshot, "text", "你好")
    assert client.clicks == []
    assert client.closed is True


def test_service_stops_single_shot_on_hr_already_contacted_and_continues_batch(tmp_path) -> None:
    class _SwitchPopupConnector:
        def __init__(self):
            self.calls: list[tuple[int, str]] = []

        def perform(self, snapshot: dict[str, Any], kind: str, content: str | Path):
            job_id = int(snapshot["job_id"])
            self.calls.append((job_id, kind))
            if job_id == 1:
                raise BeforeActionFailure("HR_ALREADY_CONTACTED_OTHER_JOB")
            return {
                "preset_greeting_used": False,
                "binding_info": {
                    "hr_name": "赵经理",
                    "encrypt_boss_id": "boss_job2",
                    "observed_company": "第二家公司",
                },
            }

    connector = _SwitchPopupConnector()
    sender, jobs, items, _ = service(tmp_path, 2, connector)
    # Use text-only so each task runs cleanly in 1 step
    for item in items:
        item["send_images"] = False
    tasks = sender.approve("approval-switch001", items)
    result = sender.run_batch(tasks[0]["batch_id"])

    assert [t["status"] for t in result] == ["failed", "sent"]
    assert result[0]["error_code"] == "HR_ALREADY_CONTACTED_OTHER_JOB"
    assert result[0]["steps"][0]["attempt_count"] == 1
    assert [c[0] for c in connector.calls] == [jobs[0], jobs[1]]
    assert get_job_chat_binding(sender.repository.path, jobs[1])["encrypt_boss_id"] == "boss_job2"


# ---------------------------------------------------------------------------
# 5. Expanded JOB_CLOSED_MARKERS
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "marker",
    [
        "该岗位已关闭",
        "此岗位已关闭",
        "岗位已下线",
        "该岗位已下线",
        "岗位已下架",
        "该岗位已下架",
        "该岗位已暂停招聘",
        "岗位已暂停招聘",
        "岗位暂停招聘",
        "该岗位已招满",
        "岗位已招满",
        "该岗位暂不招人",
        "岗位暂不招人",
    ],
)
def test_job_closed_markers_trigger_job_closed_failure(marker: str) -> None:
    assert marker in JOB_CLOSED_MARKERS
    client = _ScriptedClient(lambda _c, expr, _a: {"title": "职位详情", "body": marker} if expr == _TITLE_AND_BODY_JS else None)
    with pytest.raises(JobClosedFailure, match="^JOB_CLOSED$"):
        BossChatConnector._check_job_closed(client)


# ---------------------------------------------------------------------------
# 6. Chat list failed-state interception
# ---------------------------------------------------------------------------


def test_chat_list_js_and_matcher_skip_failed_rows(browser_page) -> None:
    browser_page.set_content(
        """
        <ul class="user-list">
          <li role="listitem" class="row-err-1">
            <div class="name-box"><span>张女士</span><span>示例科技</span></div>
            <span class="message-status status-error">发送失败</span>
            <p>你好，请问岗位还在招吗</p>
          </li>
          <li role="listitem" class="row-err-2">
            <div class="name-box"><span>张女士</span><span>示例科技</span></div>
            <span class="status-fail">!</span>
            <p>你好，请问岗位还在招吗</p>
          </li>
          <li role="listitem" class="row-err-3">
            <div class="name-box"><span>张女士</span><span>示例科技</span></div>
            <span class="message-status">重试</span>
            <p>你好，请问岗位还在招吗</p>
          </li>
        </ul>
        """
    )
    rows = browser_page.evaluate(_CHAT_LIST_TEXTS_JS, CHAT_LIST_ROWS)
    assert len(rows) == 3
    assert all(r["failed"] is True for r in rows)

    connector = _fast_connector()
    client = _ScriptedClient(lambda _c, expr, _a: rows if expr == _CHAT_LIST_TEXTS_JS else None)
    assert (
        connector._chat_list_matches(
            client,
            {"company": "示例科技"},
            "你好，请问岗位还在招吗",
            kind="text",
        )
        is False
    )

    # Non-failed row matches normally
    ok_rows = [{"text": "张女士 示例科技 你好，请问岗位还在招吗", "company": "示例科技", "loading": False, "failed": False}]
    ok_client = _ScriptedClient(lambda _c, expr, _a: ok_rows if expr == _CHAT_LIST_TEXTS_JS else None)
    assert (
        connector._chat_list_matches(
            ok_client,
            {"company": "示例科技"},
            "你好，请问岗位还在招吗",
            kind="text",
        )
        is True
    )


# ---------------------------------------------------------------------------
# 7. Binding persistence (normal + preset greeting + merge) & error_code clearing
# ---------------------------------------------------------------------------


def test_send_service_persists_and_merges_bindings_and_clears_old_error_code(tmp_path) -> None:
    class _BindingConnector:
        def perform(self, snapshot: dict[str, Any], kind: str, content: str | Path):
            if kind == "image":
                return {
                    "preset_greeting_used": False,
                    "binding_info": {
                        "hr_name": "孙女士",
                        "hr_title": "高级招聘专家",
                        "observed_company": "合并科技",
                    },
                }
            return {
                "preset_greeting_used": False,
                "binding_info": {
                    "hr_active": "刚刚活跃",
                    "encrypt_boss_id": "boss_merged_1",
                    "observed_company": "",  # must NOT overwrite
                },
            }

    sender, jobs, items, _ = service(tmp_path, 2, _BindingConnector())
    # Pre-seed an existing field to verify non-empty merge doesn't erase it
    upsert_job_chat_binding(
        sender.repository.path,
        jobs[0],
        hr_name="旧名字",
        hr_title="旧头衔",
        source="collection",
    )
    tasks = sender.approve("approval-bind001", items)
    result = sender.run_batch(tasks[0]["batch_id"])
    assert [t["status"] for t in result] == ["sent", "sent"]

    binding = get_job_chat_binding(sender.repository.path, jobs[0])
    assert binding is not None
    assert binding["hr_name"] == "孙女士"
    assert binding["hr_title"] == "高级招聘专家"
    assert binding["hr_active"] == "刚刚活跃"
    assert binding["encrypt_boss_id"] == "boss_merged_1"
    assert binding["observed_company"] == "合并科技"
    assert binding["source"] == "sending"

    # Preset greeting path also persists binding_info
    class _PresetBindingConnector:
        def __init__(self):
            self.fail_once = True

        def perform(self, snapshot: dict[str, Any], kind: str, content: str | Path):
            if self.fail_once:
                self.fail_once = False
                raise BeforeActionFailure("CHAT_NAVIGATION_TIMEOUT")
            return {
                "preset_greeting_used": True,
                "binding_info": {
                    "hr_name": "周先生",
                    "encrypt_boss_id": "boss_preset_2",
                    "observed_company": "预设科技",
                },
            }

    preset_dir = tmp_path / "preset_case"
    preset_dir.mkdir()
    preset_conn = _PresetBindingConnector()
    sender2, jobs2, items2, _ = service(preset_dir, 1, preset_conn)
    items2[0]["send_images"] = False
    t2 = sender2.approve("approval-preset001", items2)[0]
    first_try = sender2.run_batch(t2["batch_id"])[0]
    # Attempt 1 fails with CHAT_NAVIGATION_TIMEOUT and retries once inside run_batch -> succeeds on attempt 2!
    assert first_try["status"] == "sent"
    assert first_try["error_code"] == "PRESET_GREETING_USED"
    binding2 = get_job_chat_binding(sender2.repository.path, jobs2[0])
    assert binding2 is not None
    assert binding2["hr_name"] == "周先生"
    assert binding2["encrypt_boss_id"] == "boss_preset_2"
    assert binding2["observed_company"] == "预设科技"
    assert binding2["source"] == "sending"

    # Explicit retry after failed task clears old error_code cleanly
    class _RetryClearConnector:
        def __init__(self):
            self.calls = 0

        def perform(self, snapshot: dict[str, Any], kind: str, content: str | Path):
            self.calls += 1
            if self.calls <= 2:
                raise BeforeActionFailure("BOSS_PAGE_TIMEOUT")
            return {"preset_greeting_used": False}

    retry_dir = tmp_path / "retry_clear"
    retry_dir.mkdir()
    sender3, _, items3, _ = service(retry_dir, 1, _RetryClearConnector())
    items3[0]["send_images"] = False
    t3 = sender3.approve("approval-clear001", items3)[0]
    failed = sender3.run_batch(t3["batch_id"])[0]
    assert failed["status"] == "failed"
    assert failed["error_code"] == "BOSS_PAGE_TIMEOUT"

    retried = sender3.continue_task(t3["id"])
    assert retried["status"] == "sent"
    assert retried["error_code"] == ""


# ---------------------------------------------------------------------------
# 8. Regression: BLK-1 sidebar isolation inside .chat-container
# ---------------------------------------------------------------------------


def _load_offline_chat_html(browser_page, html: str) -> None:
    url = "https://www.zhipin.com/web/geek/chat?ka=header-message"

    def handle_route(route):
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)

    browser_page.route(url, handle_route)
    try:
        browser_page.goto(url, wait_until="load")
    finally:
        browser_page.unroute(url, handle_route)


def test_observe_target_isolates_sidebar_inside_chat_container_with_active_conversation(browser_page) -> None:
    _load_offline_chat_html(
        browser_page,
        """
        <html><body>
          <div class="chat-container">
            <ul class="user-list">
              <li class="friend-content" data-encrypt-job-id="SIDEBAR_JOB_999" data-encrypt-boss-id="SIDEBAR_BOSS_999">
                <a href="/job_detail/SIDEBAR_LINK_888.html">查看</a>
                <span class="name-text">王女士</span>
                <div class="name-box"><span>王女士</span><span>侧边栏无关公司</span></div>
                <span>侧边栏前端工程师</span>
              </li>
            </ul>
            <div class="chat-conversation">
              <div class="position-main"><span>目标AI工程师</span></div>
              <div class="job-boss-info"><span class="name">李先生</span></div>
            </div>
          </div>
        </body></html>
        """,
    )
    obs = browser_page.evaluate(
        """() => {
          const container = document.querySelector('.chat-container');
          container.__vue__ = {
            chatList: [
              { encryptJobId: 'SIDEBAR_JOB_999', encryptBossId: 'SIDEBAR_BOSS_999', brandName: '侧边栏无关公司', bossName: '王女士' }
            ],
            friendList: [
              { jobId: 'SIDEBAR_VUE_777', hrName: '王女士' }
            ]
          };
          return ("""
        + _OBSERVE_TARGET_JS
        + """)();
        }"""
    )
    joined = " ".join(str(v) for v in obs.values() if v)
    for leaked in (
        "SIDEBAR_JOB_999",
        "SIDEBAR_LINK_888",
        "SIDEBAR_BOSS_999",
        "SIDEBAR_VUE_777",
        "王女士",
        "侧边栏无关公司",
        "侧边栏前端工程师",
    ):
        assert leaked not in joined
    assert obs.get("hrName") == "李先生"
    assert target_matches(
        {
            "job_ref": "SIDEBAR_JOB_999",
            "company": "侧边栏无关公司",
            "title": "侧边栏前端工程师",
            "detail_hr_name": "王女士",
        },
        obs,
    ) is False
    assert target_matches(
        {
            "job_ref": "ACTIVE_ANON_123",
            "company": "某知名科技公司",
            "title": "目标AI工程师",
            "detail_hr_name": "李先生",
        },
        obs,
    ) is True


def test_observe_target_fallback_chat_container_still_excludes_unselected_sidebar(browser_page) -> None:
    _load_offline_chat_html(
        browser_page,
        """
        <html><body>
          <div class="chat-container">
            <div class="chat-user">
              <div class="friend-content" data-encrypt-job-id="SIDEBAR_JOB_999" data-encrypt-boss-id="SIDEBAR_BOSS_999">
                <a href="/job_detail/SIDEBAR_LINK_888.html">侧边栏</a>
                <span class="name-text">王女士</span>
                <div class="name-box"><span>王女士</span><span>侧边栏无关公司</span></div>
                <span>侧边栏前端工程师</span>
              </div>
            </div>
            <div class="msg-main-fallback">
              <div class="active-title">目标AI工程师</div>
              <div class="boss-name">李先生 · 刚刚活跃</div>
            </div>
          </div>
        </body></html>
        """,
    )
    obs = browser_page.evaluate(
        """() => {
          const container = document.querySelector('.chat-container');
          container.__vue__ = {
            chatList: [
              { encryptJobId: 'SIDEBAR_JOB_999', brandName: '侧边栏无关公司', bossName: '王女士' }
            ],
            nestedSidebarState: {
              encryptJobId: 'SIDEBAR_NESTED_666',
              hrName: '王女士'
            }
          };
          return ("""
        + _OBSERVE_TARGET_JS
        + """)();
        }"""
    )
    joined = " ".join(str(v) for v in obs.values() if v)
    for leaked in (
        "SIDEBAR_JOB_999",
        "SIDEBAR_LINK_888",
        "SIDEBAR_BOSS_999",
        "SIDEBAR_NESTED_666",
        "王女士",
        "侧边栏无关公司",
        "侧边栏前端工程师",
    ):
        assert leaked not in joined
    assert obs.get("hrName") == "李先生"
    assert target_matches(
        {
            "job_ref": "SIDEBAR_JOB_999",
            "company": "侧边栏无关公司",
            "title": "侧边栏前端工程师",
            "detail_hr_name": "王女士",
        },
        obs,
    ) is False
    assert target_matches(
        {
            "job_ref": "ACTIVE_ANON_123",
            "company": "某知名科技公司",
            "title": "目标AI工程师",
            "detail_hr_name": "李先生",
        },
        obs,
    ) is True

