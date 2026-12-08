from __future__ import annotations

import functools
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

pytestmark = pytest.mark.slow

from backend.monitoring.boss_chat_scanner import BossChatScanner, ChatScanError, ChatScanSafetyStop
from backend.monitoring.service import is_genuine_hr_reply
from tests.sending.test_boss_sending import local_cdp  # noqa: F401


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


_CHAT_MONITOR_HTML = """<!doctype html><meta charset="utf-8"><title>BOSS 聊天列表</title>
<main>
  <ul class="chat-list" role="list">
    <li role="listitem" class="chat-item" data-chat-row>
      <a href="/chat.html?friend=hr-alice">
        <span class="name">张女士</span>
        <span class="company-name">量子智算</span>
        <span class="job-title">AI Agent 工程师</span>
        <span class="last-msg">您好，看了您的简历非常匹配，明天下午 2 点方便聊聊吗？</span>
        <span class="unread-count">2</span>
        <span class="time">10:30</span>
      </a>
    </li>
    <li role="listitem" class="chat-item" data-chat-row id="vue-own-row">
      <a href="/chat.html?friend=hr-bob">
        <span class="name">王先生</span>
        <span class="company-name">天际线网络</span>
        <span class="job-title">后端架构师</span>
        <span class="last-msg">您好，我对贵司后端架构师岗位很感兴趣</span>
        <span class="message-status">已读</span>
        <span class="time">09:15</span>
      </a>
    </li>
    <li role="listitem" class="chat-item" data-chat-row>
      <a href="/chat.html?friend=hr-sys">
        <span class="name">赵经理</span>
        <span class="company-name">星海科技</span>
        <span class="job-title">平台工程师</span>
        <span class="last-msg">对方查看了你的简历</span>
        <span class="time">08:40</span>
      </a>
    </li>
  </ul>
  <div id="composer">
    <textarea id="chat-input"></textarea>
    <button id="send-btn" type="button">发送</button>
  </div>
  <img src="https://external.example.invalid/tracker.png" alt="blocked" />
</main>
<script>
window.__writeAttempted = false;
document.querySelector('#chat-input').addEventListener('input', () => { window.__writeAttempted = true; });
document.querySelector('#send-btn').addEventListener('click', () => { window.__writeAttempted = true; });
const vueRow = document.querySelector('#vue-own-row');
vueRow.__vue__ = {
  lastIsSelf: true,
  unreadCount: 0,
  brandName: '天际线网络',
  jobName: '后端架构师',
  name: '王先生'
};
</script>
"""

_SAFETY_LOGIN_HTML = """<!doctype html><meta charset="utf-8"><title>请先登录</title>
<main><p>当前登录状态已失效，请先登录后继续查看聊天记录。</p></main>
"""

_SAFETY_CAPTCHA_HTML = """<!doctype html><meta charset="utf-8"><title>安全验证</title>
<main><p>请完成滑块验证码后继续访问。</p></main>
"""


@pytest.fixture
def stage3_chat_pages(tmp_path: Path):
    pages_dir = tmp_path / "stage3_chat_pages"
    pages_dir.mkdir()
    (pages_dir / "chat.html").write_text(_CHAT_MONITOR_HTML, encoding="utf-8")
    (pages_dir / "login.html").write_text(_SAFETY_LOGIN_HTML, encoding="utf-8")
    (pages_dir / "captcha.html").write_text(_SAFETY_CAPTCHA_HTML, encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_QuietHandler, directory=str(pages_dir)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield pages_dir, f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_boss_chat_scanner_readonly_extraction_tab_isolation_and_safety_stop(local_cdp, stage3_chat_pages) -> None:
    pages_dir, origin = stage3_chat_pages

    # Keep an unrelated tab open in the CDP browser to verify BossChatScanner never closes existing tabs.
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(local_cdp)
        ctx = browser.contexts[0]
        existing_page = ctx.new_page()
        existing_page.set_content("<title>Existing User Tab</title><p>keep-open</p>")
        existing_count = len(ctx.pages)

    scanner = BossChatScanner(local_cdp, _test_origin=origin)
    rows = scanner.scan()
    assert len(rows) == 3

    alice = rows[0]
    assert alice["hr_name"] == "张女士"
    assert alice["company"] == "量子智算"
    assert alice["job_title"] == "AI Agent 工程师"
    assert alice["unread_count"] == 2
    assert alice["last_is_self"] is False
    assert alice["has_own_status_badge"] is False
    assert alice["time_text"] == "10:30"
    assert alice["chat_url"] == f"{origin}/chat.html?friend=hr-alice"
    assert is_genuine_hr_reply(alice, []) is True

    bob = rows[1]
    assert bob["company"] == "天际线网络"
    assert bob["last_is_self"] is True
    assert bob["has_own_status_badge"] is True
    assert bob["unread_count"] == 0
    assert is_genuine_hr_reply(bob, []) is False

    sys_row = rows[2]
    assert sys_row["latest_message"] == "对方查看了你的简历"
    assert is_genuine_hr_reply(sys_row, []) is False

    # Verify owned tab was closed while existing unrelated tab stayed intact.
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(local_cdp)
        ctx = browser.contexts[0]
        assert len(ctx.pages) == existing_count
        assert any("Existing User Tab" in pg.title() for pg in ctx.pages)

    # Swap /chat.html to login-required safety stop and verify ChatScanSafetyStop('login_required')
    (pages_dir / "chat.html").write_text(_SAFETY_LOGIN_HTML, encoding="utf-8")
    with pytest.raises(ChatScanSafetyStop) as login_exc:
        scanner.scan()
    assert login_exc.value.code == "login_required"

    # Swap /chat.html to captcha safety stop and verify ChatScanSafetyStop('captcha')
    (pages_dir / "chat.html").write_text(_SAFETY_CAPTCHA_HTML, encoding="utf-8")
    with pytest.raises(ChatScanSafetyStop) as captcha_exc:
        scanner.scan()
    assert captcha_exc.value.code == "captcha"

    # Invalid / unreachable CDP URL checks
    with pytest.raises(ChatScanError) as bad_cdp:
        BossChatScanner("http://example.com:9223").scan()
    assert bad_cdp.value.code == "INVALID_CDP_URL"

    with pytest.raises(ChatScanError) as unreachable:
        BossChatScanner("http://127.0.0.1:1").scan()
    assert unreachable.value.code == "CHROME_CDP_UNREACHABLE"


def test_boss_chat_scanner_in_place_reuse_expanded_selectors_and_vue_fallback(local_cdp, stage3_chat_pages) -> None:
    pages_dir, origin = stage3_chat_pages

    # 1. Pre-open /chat.html in CDP browser with a JS sentinel marker proving zero reload/navigation and zero close.
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(local_cdp)
        ctx = browser.contexts[0]
        chat_tab = ctx.new_page()
        chat_tab.goto(f"{origin}/chat.html?keep=1", wait_until="domcontentloaded")
        chat_tab.evaluate("() => { window.__inPlaceMarker = 'preserved-no-reload'; }")
        before_count = len(ctx.pages)

    scanner = BossChatScanner(local_cdp, _test_origin=origin)
    rows = scanner.scan()
    assert len(rows) == 3
    assert rows[0]["company"] == "量子智算"
    assert rows[0]["unread_count"] == 2

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(local_cdp)
        ctx = browser.contexts[0]
        assert len(ctx.pages) == before_count
        reused = next(pg for pg in ctx.pages if "/chat.html?keep=1" in pg.url)
        assert reused.evaluate("() => window.__inPlaceMarker") == "preserved-no-reload"
        assert reused.evaluate("() => window.__writeAttempted") is False
        reused.close()

    # 2. Expanded nested selectors (.user-list li > .friend-content) must not duplicate rows
    (pages_dir / "chat.html").write_text(
        """<!doctype html><meta charset="utf-8"><title>嵌套列表</title>
<ul class="user-list">
  <li role="listitem">
    <div class="friend-content">
      <span class="name">陈HR</span>
      <span class="company-name">星河动力</span>
      <span class="job-title">后端负责人</span>
      <span class="last-msg">您好，方便约个电话吗？</span>
      <span class="unread-count">1</span>
    </div>
  </li>
</ul>""",
        encoding="utf-8",
    )
    nested_rows = scanner.scan()
    assert len(nested_rows) == 1
    assert nested_rows[0]["company"] == "星河动力"
    assert nested_rows[0]["latest_message"] == "您好，方便约个电话吗？"

    # 3. Safe read-only Vue list fallback when DOM has no matching CSS row selectors
    (pages_dir / "chat.html").write_text(
        """<!doctype html><meta charset="utf-8"><title>Vue列表</title>
<div class="user-list" id="vue-list-host"><p>自定义渲染容器</p></div>
<script>
document.querySelector('#vue-list-host').__vue__ = {
  friendList: [
    {
      name: '林经理',
      brandName: '云帆智能',
      jobName: '资深后端工程师',
      lastMsg: '您好，欢迎参加明天一面',
      unreadCount: 3,
      lastIsSelf: false,
      timeText: '11:20',
      chatUrl: '/chat.html?friend=vue-1'
    }
  ]
};
</script>""",
        encoding="utf-8",
    )
    vue_rows = scanner.scan()
    assert len(vue_rows) == 1
    assert vue_rows[0]["hr_name"] == "林经理"
    assert vue_rows[0]["company"] == "云帆智能"
    assert vue_rows[0]["unread_count"] == 3
    assert vue_rows[0]["chat_url"] == f"{origin}/chat.html?friend=vue-1"
