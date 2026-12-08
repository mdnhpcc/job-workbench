from __future__ import annotations

import functools
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from backend.monitoring.boss_chat_scanner import BossChatScanner
from backend.monitoring.service import is_genuine_hr_reply
from tests.sending.test_boss_sending import local_cdp  # noqa: F401


# ---------------------------------------------------------------------------
# Offline unit tests (fast suite)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "row",
    [
        {"latest_message": "[送达] 您好，对贵司岗位很感兴趣", "unread_count": 0, "last_is_self": False, "has_own_status_badge": False},
        {"latest_message": "[已读] 您好，这是我的简历图片", "unread_count": 0, "last_is_self": False, "has_own_status_badge": False},
        {"latest_message": "[未读] 您好，请问方便聊聊吗", "unread_count": 0, "last_is_self": False, "has_own_status_badge": False},
        {"latest_message": "[发送中] 您好，想了解岗位", "unread_count": 0, "last_is_self": False, "has_own_status_badge": False},
        {"latest_message": "您正在与Boss莫女士沟通", "unread_count": 0, "last_is_self": False, "has_own_status_badge": False},
        {"latest_message": "您正在与boss张先生沟通", "unread_count": 1, "last_is_self": False, "has_own_status_badge": False},
        {"latest_message": "您正在与王经理沟通", "unread_count": 0, "last_is_self": False, "has_own_status_badge": False},
        {"latest_message": "正在发送图片...", "unread_count": 0, "last_is_self": False, "has_own_status_badge": True},
    ],
)
def test_own_prefixes_loading_and_boss_placeholder_not_classified_as_hr_reply(row: dict):
    assert is_genuine_hr_reply(row, []) is False


def test_unprefixed_read_hr_reply_with_zero_unread_still_detected():
    row = {
        "latest_message": "您好，看了您的简历很匹配，方便约个时间聊一下吗？",
        "unread_count": 0,
        "last_is_self": False,
        "has_own_status_badge": False,
    }
    assert is_genuine_hr_reply(row, ["您好，我对贵司后端岗位很感兴趣"]) is True


# ---------------------------------------------------------------------------
# Slow local loopback Chromium 1243 native CDP E2E tests
# ---------------------------------------------------------------------------

_CHAT_D3_SCAN_HTML = """<!doctype html><meta charset="utf-8"><title>BOSS 聊天列表 D3</title>
<ul class="user-list">
  <li role="listitem" class="chat-item">
    <div class="name-box"><span>莫女士</span><span>星辰科技</span></div>
    <span class="job-title">AI架构师</span>
    <span class="last-msg">您正在与Boss莫女士沟通</span>
  </li>
  <li role="listitem" class="chat-item">
    <div class="name-box"><span>刘先生</span><span>蓝鲸数据</span></div>
    <span class="job-title">后端工程师</span>
    <span class="last-msg">[送达] 您好，想了解贵司后端岗位</span>
  </li>
  <li role="listitem" class="chat-item">
    <div class="name-box"><span>陈女士</span><span>云海智能</span></div>
    <span class="job-title">算法工程师</span>
    <span class="last-msg">[已读] 请查收我的简历</span>
  </li>
  <li role="listitem" class="chat-item">
    <div class="name-box"><span>周经理</span><span>量子网络</span></div>
    <span class="job-title">研发经理</span>
    <span class="status-loading"></span>
    <span class="last-msg">您好，想沟通该岗位</span>
  </li>
  <li role="listitem" class="chat-item">
    <div class="name-box"><span>林女士</span><span>极光创新</span></div>
    <span class="job-title">资深后端工程师</span>
    <span class="last-msg">您好，请问本周四下午方便一面吗？</span>
  </li>
</ul>
"""


@pytest.fixture
def d3_scan_server(tmp_path: Path):
    pages = tmp_path / "d3_scan_pages"
    pages.mkdir()
    (pages / "chat.html").write_text(_CHAT_D3_SCAN_HTML, encoding="utf-8")

    class _QuietHandler(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_QuietHandler, directory=str(pages)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.slow
def test_e2e_scanner_namebox_extraction_prefix_loading_placeholder_and_read_hr_reply(local_cdp, d3_scan_server):
    scanner = BossChatScanner(local_cdp, _test_origin=d3_scan_server)
    t0 = time.monotonic()
    rows = scanner.scan()
    elapsed = time.monotonic() - t0
    # Newly opened background tab completed the test settle dwell (>= 0.1s)
    assert elapsed >= 0.08
    assert len(rows) == 5

    by_company = {r["company"]: r for r in rows}
    assert set(by_company.keys()) == {"星辰科技", "蓝鲸数据", "云海智能", "量子网络", "极光创新"}

    # .name-box span index 0 (HR name) & index 1 (company) extracted cleanly
    assert by_company["星辰科技"]["hr_name"] == "莫女士"
    assert by_company["蓝鲸数据"]["hr_name"] == "刘先生"
    assert by_company["极光创新"]["hr_name"] == "林女士"

    # Placeholder, [送达], [已读], loading spinner -> NOT genuine HR replies
    assert is_genuine_hr_reply(by_company["星辰科技"], []) is False
    assert by_company["蓝鲸数据"]["has_own_status_badge"] is True
    assert is_genuine_hr_reply(by_company["蓝鲸数据"], []) is False
    assert by_company["云海智能"]["has_own_status_badge"] is True
    assert is_genuine_hr_reply(by_company["云海智能"], []) is False
    assert by_company["量子网络"]["has_own_status_badge"] is True
    assert is_genuine_hr_reply(by_company["量子网络"], []) is False

    # Unprefixed read HR message (unread_count == 0) IS a genuine HR reply!
    aurora = by_company["极光创新"]
    assert aurora["unread_count"] == 0
    assert aurora["has_own_status_badge"] is False
    assert is_genuine_hr_reply(aurora, []) is True
