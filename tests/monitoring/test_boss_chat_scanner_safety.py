from __future__ import annotations

import pytest

from backend.monitoring.boss_chat_scanner import (
    BossChatScanner,
    ChatScanError,
    _BODY_TEXT_JS,
    _CHAT_EXTRACT_JS,
    _ROW_COUNT_JS,
)
from backend.sending.native_boss_cdp import BossCdpDisconnectedError, BossCdpUnreachableError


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
