from __future__ import annotations

import pytest

from backend.monitoring.boss_chat_scanner import (
    BossChatScanner,
    ChatScanError,
    ChatScanSafetyStop,
    _BODY_TEXT_JS,
    _CHAT_EXTRACT_JS,
    _ROW_COUNT_JS,
)
from backend.sending.native_boss_cdp import (
    BossCdpDisconnectedError,
    BossCdpError,
    BossCdpUnreachableError,
)


def _sample_row():
    return {
        "hr_name": "测试HR",
        "company": "虚构科技",
        "job_title": "后端工程师",
        "latest_message": "您好，方便聊聊吗？",
        "has_own_status_badge": False,
        "last_is_self": False,
        "unread_count": 1,
        "time_text": "10:00",
        "raw_href": "/web/geek/chat?friend=1",
    }


class _FakeNativeClient:
    def __init__(self, *, targets: list[dict], rows: list[dict], fail_on: str | None = None):
        self._targets = list(targets)
        self._rows = list(rows)
        self._fail_on = fail_on
        self.events: list[str] = []
        self.current_url = ""

    def __enter__(self):
        self.events.append("enter")
        if self._fail_on == "unreachable":
            raise BossCdpUnreachableError("CHROME_CDP_UNREACHABLE")
        return self

    def __exit__(self, *_a):
        self.events.append("close_owned")

    def list_targets(self):
        self.events.append("list_targets")
        return list(self._targets)

    def attach_readonly(self, target_id: str):
        self.events.append(f"attach_readonly:{target_id}")
        match = next(t for t in self._targets if t["targetId"] == target_id)
        self.current_url = match["url"]
        return {"target_id": target_id, "url": self.current_url}

    def open_tab(self):
        self.events.append("open_tab")
        self.current_url = "about:blank"
        return "owned-tab-1"

    def navigate(self, url: str, **_kw):
        self.events.append(f"navigate:{url}")
        if self._fail_on == "disconnect":
            raise BossCdpDisconnectedError("CHROME_CDP_DISCONNECTED")
        self.current_url = url
        return url

    def evaluate(self, script: str, args=None, **_kw):
        if script == _BODY_TEXT_JS:
            return self.current_url, "聊天列表正常"
        if script == _ROW_COUNT_JS:
            return self.current_url, len(self._rows)
        if script == _CHAT_EXTRACT_JS:
            return self.current_url, list(self._rows)
        return self.current_url, []


def test_scanner_reuses_existing_boss_chat_tab_readonly_without_open_or_navigate():
    client = _FakeNativeClient(
        targets=[{"targetId": "user-chat-1", "url": "https://www.zhipin.com/web/geek/chat?id=keep", "type": "page"}],
        rows=[_sample_row()],
    )
    scanner = BossChatScanner("http://127.0.0.1:9223", client_factory=lambda *_a, **_kw: client)
    rows = scanner.scan()

    assert len(rows) == 1
    assert rows[0]["company"] == "虚构科技"
    assert client.events == ["enter", "list_targets", "attach_readonly:user-chat-1", "close_owned"]


def test_scanner_opens_owned_background_tab_when_no_chat_tab_exists_and_closes_on_exit():
    client = _FakeNativeClient(
        targets=[{"targetId": "user-job-1", "url": "https://www.zhipin.com/web/geek/job", "type": "page"}],
        rows=[_sample_row()],
    )
    scanner = BossChatScanner("http://127.0.0.1:9223", client_factory=lambda *_a, **_kw: client)
    rows = scanner.scan()

    assert len(rows) == 1
    assert rows[0]["company"] == "虚构科技"
    assert client.events == [
        "enter",
        "list_targets",
        "open_tab",
        "navigate:https://www.zhipin.com/web/geek/chat",
        "close_owned",
    ]


def test_scanner_maps_unreachable_and_disconnect_to_structured_chat_scan_errors():
    unreachable_client = _FakeNativeClient(targets=[], rows=[], fail_on="unreachable")
    with pytest.raises(ChatScanError) as unreachable_exc:
        BossChatScanner("http://127.0.0.1:9223", client_factory=lambda *_a, **_kw: unreachable_client).scan()
    assert unreachable_exc.value.code == "CHROME_CDP_UNREACHABLE"

    disconnect_client = _FakeNativeClient(targets=[], rows=[], fail_on="disconnect")
    with pytest.raises(ChatScanError) as disconnect_exc:
        BossChatScanner("http://127.0.0.1:9223", client_factory=lambda *_a, **_kw: disconnect_client).scan()
    assert disconnect_exc.value.code == "CHROME_CDP_DISCONNECTED"
    assert "close_owned" in disconnect_client.events


@pytest.mark.parametrize(
    "err_code",
    ["NODE_ENVIRONMENT_INVALID", "NODE_VERSION_UNSUPPORTED", "NODE_HASH_MISMATCH", "NODE_MANIFEST_INVALID"],
)
def test_scanner_propagates_node_environment_errors_with_clear_chinese_message(err_code: str):
    class _NodeErrorClient(_FakeNativeClient):
        def __enter__(self):
            raise BossCdpError(err_code)

    client = _NodeErrorClient(targets=[], rows=[])
    with pytest.raises(ChatScanError) as exc:
        BossChatScanner("http://127.0.0.1:9223", client_factory=lambda *_a, **_kw: client).scan()
    assert exc.value.code == err_code
    assert "Node.js" in exc.value.message


def test_scanner_safety_check_handles_structured_payload_and_url_paths():
    class _SafetyEvalClient:
        def __init__(self, url: str, payload):
            self.current_url = url
            self._payload = payload

        def evaluate(self, script: str, *_a, **_kw):
            assert script == _BODY_TEXT_JS
            return self.current_url, self._payload

    # Non-safety structured payload (e.g. chat rows excluded so text is clean) passes cleanly
    BossChatScanner._check_safety(
        _SafetyEvalClient("https://www.zhipin.com/web/geek/chat", {"signal": "", "text": "BOSS直聘 聊天 全部"})
    )

    # Captcha signal in structured dict stops immediately
    with pytest.raises(ChatScanSafetyStop) as cap_exc:
        BossChatScanner._check_safety(
            _SafetyEvalClient("https://www.zhipin.com/web/geek/chat", {"signal": "captcha", "text": ""})
        )
    assert cap_exc.value.code == "captcha"

    # Security / login redirect URLs stop immediately
    with pytest.raises(ChatScanSafetyStop) as url_cap:
        BossChatScanner._check_safety(
            _SafetyEvalClient("https://www.zhipin.com/web/passport/zp/security.html", {"signal": "", "text": ""})
        )
    assert url_cap.value.code == "captcha"

    with pytest.raises(ChatScanSafetyStop) as url_login:
        BossChatScanner._check_safety(
            _SafetyEvalClient("https://www.zhipin.com/web/user/login", {"signal": "", "text": ""})
        )
    assert url_login.value.code == "login_required"

    # Non-chat visible system banners still stop immediately
    for marker, expected in (
        ("当前账号已退出，请先登录", "login_required"),
        ("您的操作频繁，请稍后再试", "rate_limit"),
        ("检测到账号异常，暂时受限", "account_abnormal"),
    ):
        with pytest.raises(ChatScanSafetyStop) as banner_exc:
            BossChatScanner._check_safety(
                _SafetyEvalClient("https://www.zhipin.com/web/geek/chat", {"signal": "", "text": marker})
            )
        assert banner_exc.value.code == expected


from tests.sending.test_boss_sending import local_cdp  # noqa: F401


@pytest.mark.slow
def test_scanner_real_dom_excludes_chat_prose_and_catches_real_security_signals(local_cdp, tmp_path):
    import functools
    import threading
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    class _QuietHandler(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    pages_dir = tmp_path / "chat_safety_pages"
    pages_dir.mkdir()
    # Chat list rows and message bubbles containing safety keywords MUST NOT false-positive
    (pages_dir / "chat.html").write_text(
        """<!doctype html><meta charset="utf-8"><title>聊天列表</title>
        <main>
          <div class="chat-header">消息列表</div>
          <ul class="chat-list" role="list">
            <li role="listitem" class="chat-item" data-chat-row>
              <a href="/chat.html?friend=hr-1">
                <span class="name">陈女士</span>
                <span class="company-name">风控验证科技</span>
                <span class="job-title">全栈开发</span>
                <span class="last-msg">请完成滑块验证码和登录失效排查，平时遇到操作频繁或账号异常怎么处理？</span>
                <span class="unread-count">1</span>
              </a>
            </li>
          </ul>
          <section class="chat-conversation">
            <div class="message-content">项目里做过验证码、滑块和安全验证模块，也排查过登录失效与账号异常。</div>
          </section>
          <div style="display:none">请完成安全验证 滑块 请先登录</div>
        </main>""",
        encoding="utf-8",
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_QuietHandler, directory=str(pages_dir)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    try:
        scanner = BossChatScanner(local_cdp, _test_origin=origin)
        rows = scanner.scan()
        assert len(rows) == 1
        assert rows[0]["company"] == "风控验证科技"

        # Visible verification modal outside chat rows MUST trigger captcha stop
        (pages_dir / "chat.html").write_text(
            """<!doctype html><meta charset="utf-8"><title>聊天列表</title>
            <main>
              <div role="dialog" class="boss-popup">请拖动滑块完成安全验证</div>
            </main>""",
            encoding="utf-8",
        )
        with pytest.raises(ChatScanSafetyStop) as modal_exc:
            scanner.scan()
        assert modal_exc.value.code == "captcha"

        # Visible system rate-limit toast outside chat rows MUST trigger rate_limit stop
        (pages_dir / "chat.html").write_text(
            """<!doctype html><meta charset="utf-8"><title>聊天列表</title>
            <main>
              <div class="toast-alert">当前操作频繁，请稍后再试</div>
            </main>""",
            encoding="utf-8",
        )
        with pytest.raises(ChatScanSafetyStop) as rate_exc:
            scanner.scan()
        assert rate_exc.value.code == "rate_limit"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
