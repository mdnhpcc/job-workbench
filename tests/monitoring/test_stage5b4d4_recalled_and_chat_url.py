from __future__ import annotations

import functools
import threading
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from backend.db import connect, initialize_database, transaction
from backend.monitoring.boss_chat_scanner import (
    DEFAULT_BOSS_CHAT_URL,
    BossChatScanner,
    _CHAT_EXTRACT_JS,
)
from backend.monitoring.service import (
    SYSTEM_MESSAGE_MARKERS,
    ChatMonitorService,
    is_genuine_hr_reply,
)
from backend.monitoring.store import ChatMonitorPolicyStore, ChatMonitorStateStore
from backend.sending.repository import SendRepository, _effective_status
from tests.sending.test_boss_sending import local_cdp  # noqa: F401


SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")


class _StaticScanner:
    def __init__(self, rows: list[dict[str, Any]]):
        self.rows = rows

    def scan(self) -> list[dict[str, Any]]:
        return list(self.rows)


def _seed_job(
    db_path: Path,
    *,
    stable_job_id: str,
    title: str,
    company: str,
    followup_status: str,
) -> int:
    with transaction(db_path) as cx:
        cursor = cx.execute(
            "INSERT INTO jobs(platform, stable_job_id, normalized_url, title, company, availability, created_at, updated_at) "
            "VALUES('boss', ?, ?, ?, ?, 'active', '2026-12-07T09:00:00+08:00', '2026-12-07T09:00:00+08:00')",
            (stable_job_id, f"https://www.zhipin.com/job_detail/{stable_job_id}.html", title, company),
        )
        job_id = int(cursor.lastrowid)
        cx.execute(
            "INSERT INTO job_followup_status_versions(job_id, status, previous_status, source, note, created_at) "
            "VALUES(?, ?, 'pending_contact', 'send', '', '2026-12-07T09:05:00+08:00')",
            (job_id, followup_status),
        )
        return job_id


def test_recalled_messages_filtered_from_hr_replies() -> None:
    assert "你撤回了一条消息" in SYSTEM_MESSAGE_MARKERS
    assert "您撤回了一条消息" in SYSTEM_MESSAGE_MARKERS

    for msg in ("你撤回了一条消息", "您撤回了一条消息", "你撤回了一条消息 重新编辑"):
        assert is_genuine_hr_reply({"latest_message": msg, "unread_count": 0}, []) is False
        assert is_genuine_hr_reply({"latest_message": msg, "unread_count": 1}, []) is False

    assert is_genuine_hr_reply({"latest_message": "您好，方便约一下明天下午的面试吗？", "unread_count": 0}, []) is True


def test_stale_recalled_and_system_cache_pruned_and_urls_normalized_on_read_and_scan(tmp_path: Path) -> None:
    db_path = tmp_path / "d4_monitor.sqlite3"
    initialize_database(db_path)
    j_recalled = _seed_job(
        db_path,
        stable_job_id="d4-rec-1",
        title="AI工程师",
        company="撤回测试公司",
        followup_status="awaiting_reply",
    )
    j_genuine = _seed_job(
        db_path,
        stable_job_id="d4-gen-1",
        title="后端工程师",
        company="正常回复公司",
        followup_status="awaiting_reply",
    )

    runtime_root = tmp_path / "runtime"
    runtime_root.mkdir()
    policy_store = ChatMonitorPolicyStore(runtime_root)
    state_store = ChatMonitorStateStore(runtime_root)
    clock = lambda: datetime(2026, 12, 7, 10, 30, tzinfo=SHANGHAI)

    # Pre-seed stale cache with recalled message, own-prefix read message, and legacy zhipin query URL
    state = state_store.read(clock=clock)
    state["replies_by_job"] = {
        str(j_recalled): {
            "job_id": j_recalled,
            "company": "撤回测试公司",
            "title": "AI工程师",
            "hr_name": "张HR",
            "latest_message": "你撤回了一条消息",
            "unread_count": 0,
            "time_text": "10:00",
            "detected_at": "2026-12-07T10:00:00+08:00",
            "chat_url": "https://www.zhipin.com/web/geek/chat?id=old-1",
        },
        "999": {
            "job_id": 999,
            "company": "旧缓存公司",
            "title": "架构师",
            "hr_name": "李HR",
            "latest_message": "[送达] 您好，我对贵司岗位很感兴趣",
            "unread_count": 0,
            "time_text": "09:50",
            "detected_at": "2026-12-07T09:50:00+08:00",
            "chat_url": "https://www.zhipin.com/web/geek/chat?id=old-999",
        },
        str(j_genuine): {
            "job_id": j_genuine,
            "company": "正常回复公司",
            "title": "后端工程师",
            "hr_name": "陈经理",
            "latest_message": "您好，简历看到了，明天方便聊吗？",
            "unread_count": 0,
            "time_text": "10:10",
            "detected_at": "2026-12-07T10:10:00+08:00",
            "chat_url": "https://www.zhipin.com/web/geek/chat?friend=chen123",
        },
    }
    state_store.save(state)

    scanner = _StaticScanner(
        [
            {
                "hr_name": "张HR",
                "company": "撤回测试公司",
                "job_title": "AI工程师",
                "latest_message": "您撤回了一条消息",
                "unread_count": 0,
                "has_own_status_badge": False,
                "last_is_self": False,
                "time_text": "10:25",
                "chat_url": "https://www.zhipin.com/web/geek/chat?id=recalled",
            },
            {
                "hr_name": "陈经理",
                "company": "正常回复公司",
                "job_title": "后端工程师",
                "latest_message": "您好，今天下午三点电话沟通可以吗？",
                "unread_count": 2,
                "has_own_status_badge": False,
                "last_is_self": False,
                "time_text": "10:28",
                "chat_url": "https://www.zhipin.com/web/geek/chat?friend=chen123",
            },
        ]
    )
    svc = ChatMonitorService(
        db_path,
        policy_store,
        state_store,
        scanner,
        SendRepository(db_path),
        threading.Lock(),
        adapter_mode="production",
        clock=clock,
    )

    # 1. Immediate read via get_replies() prunes stale recalled/own-prefix entries & normalizes chat_url
    read_before = svc.get_replies()
    assert str(j_recalled) not in read_before["replies_by_job"]
    assert "999" not in read_before["replies_by_job"]
    assert str(j_genuine) in read_before["replies_by_job"]
    assert read_before["replies_by_job"][str(j_genuine)]["chat_url"] == DEFAULT_BOSS_CHAT_URL

    # 2. First scan_now(): recalled row does NOT transition awaiting_reply; genuine row transitions ONCE
    res1 = svc.scan_now(trigger="manual")
    assert res1["scan_result"]["transitioned_count"] == 1
    assert str(j_recalled) not in res1["replies_by_job"]
    assert "999" not in res1["replies_by_job"]
    assert res1["replies_by_job"][str(j_genuine)]["unread_count"] == 2
    assert res1["replies_by_job"][str(j_genuine)]["chat_url"] == DEFAULT_BOSS_CHAT_URL
    assert res1["replies_by_job"][str(j_genuine)]["transitioned_to_communicating"] is True

    # Verify stale entries were also persisted out of state file
    persisted = state_store.read(clock=clock)
    assert set(persisted["replies_by_job"].keys()) == {str(j_genuine)}

    with connect(db_path) as cx:
        assert _effective_status(cx, j_recalled)[0] == "awaiting_reply"
        assert _effective_status(cx, j_genuine)[0] == "communicating"

    # 3. Second scan while already communicating: does NOT re-transition, refreshes message & unread badge
    scanner.rows[1] = {
        **scanner.rows[1],
        "latest_message": "好的，会议链接我发您邮箱。",
        "unread_count": 3,
    }
    res2 = svc.scan_now(trigger="manual")
    assert res2["scan_result"]["transitioned_count"] == 0
    assert res2["replies_by_job"][str(j_genuine)]["latest_message"] == "好的，会议链接我发您邮箱。"
    assert res2["replies_by_job"][str(j_genuine)]["unread_count"] == 3
    assert res2["replies_by_job"][str(j_genuine)]["transitioned_to_communicating"] is False


def test_normalize_chat_url_production_always_unified_and_test_origin_preserved() -> None:
    prod = BossChatScanner("http://127.0.0.1:9223")
    for raw in (
        "",
        "javascript:void(0)",
        "/web/geek/chat?id=abc123",
        "/web/geek/chat/98765",
        "https://www.zhipin.com/job_detail/xyz.html",
        "https://www.zhipin.com/web/geek/chat?friend=123&securityId=foo",
    ):
        assert prod._normalize_chat_url("https://www.zhipin.com/web/geek/chat", raw) == DEFAULT_BOSS_CHAT_URL

    local = BossChatScanner("http://127.0.0.1:9223", _test_origin="http://127.0.0.1:19992")
    assert (
        local._normalize_chat_url("http://127.0.0.1:19992/chat.html", "/chat.html?friend=hr-1")
        == "http://127.0.0.1:19992/chat.html?friend=hr-1"
    )
    assert local._normalize_chat_url("http://127.0.0.1:19992/chat.html", "") == DEFAULT_BOSS_CHAT_URL


def test_chat_extract_js_includes_badge_and_unread_num_selectors() -> None:
    assert ".figure .badge" in _CHAT_EXTRACT_JS
    assert '[class*="unread-num"]' in _CHAT_EXTRACT_JS
    assert ".badge" in _CHAT_EXTRACT_JS
    assert '[class*="badge"]' in _CHAT_EXTRACT_JS


_CHAT_D4_BADGE_HTML = """<!doctype html><meta charset="utf-8"><title>BOSS 未读角标 D4</title>
<ul class="user-list">
  <li role="listitem" class="chat-item">
    <div class="figure"><span class="badge">3</span></div>
    <div class="name-box"><span>王经理</span><span>红点科技</span></div>
    <span class="job-title">后端工程师</span>
    <span class="last-msg">您好，简历非常匹配，方便聊聊吗？</span>
  </li>
  <li role="listitem" class="chat-item">
    <span class="unread-num-dot">5</span>
    <div class="name-box"><span>李总监</span><span>星河智算</span></div>
    <span class="job-title">算法工程师</span>
    <span class="last-msg">本周四方便约一面吗？</span>
  </li>
  <li role="listitem" class="chat-item">
    <div class="name-box"><span>赵HR</span><span>撤回样本公司</span></div>
    <span class="job-title">测试开发</span>
    <span class="status-badge own">已读</span>
    <span class="last-msg">你撤回了一条消息</span>
  </li>
</ul>
"""


@pytest.mark.slow
def test_e2e_unread_badge_extraction_and_recalled_filtering(local_cdp, tmp_path: Path) -> None:
    pages = tmp_path / "d4_badge_pages"
    pages.mkdir()
    (pages / "chat.html").write_text(_CHAT_D4_BADGE_HTML, encoding="utf-8")

    class _QuietHandler(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_QuietHandler, directory=str(pages)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    try:
        rows = BossChatScanner(local_cdp, _test_origin=origin).scan()
        by_company = {r["company"]: r for r in rows}
        assert by_company["红点科技"]["unread_count"] == 3
        assert is_genuine_hr_reply(by_company["红点科技"], []) is True

        assert by_company["星河智算"]["unread_count"] == 5
        assert is_genuine_hr_reply(by_company["星河智算"], []) is True

        assert by_company["撤回样本公司"]["unread_count"] == 0
        assert is_genuine_hr_reply(by_company["撤回样本公司"], []) is False
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
