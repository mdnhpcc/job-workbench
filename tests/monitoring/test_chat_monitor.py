from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.db import connect, initialize_database, transaction
from backend.monitoring.boss_chat_scanner import (
    ChatScanError,
    ChatScanSafetyStop,
    DisabledChatScanner,
    FixtureChatScanner,
)
from backend.monitoring.service import (
    ChatMonitorService,
    SYSTEM_MESSAGE_MARKERS,
    _load_monitor_candidates,
    classify_and_match_replies,
    is_genuine_hr_reply,
)
from backend.monitoring.store import (
    ChatMonitorPolicyStore,
    ChatMonitorStateStore,
    default_chat_monitor_policy,
    validate_chat_monitor_policy,
)
from backend.observability import RuntimeObservability
from backend.sending.repository import SendRepository, _effective_status
from backend.settings.connectivity import SendingPolicyStore
from tests.support.sending_fixtures import sending_database


SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")


def _headers(client: TestClient) -> dict[str, str]:
    token = client.get("/api/session").json()["session_token"]
    return {"X-Session-Token": token}


class _StaticScanner:
    def __init__(self, rows=None, exc: Exception | None = None):
        self.rows = list(rows or [])
        self.exc = exc
        self.calls = 0

    def scan(self):
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        return list(self.rows)


def _seed_job(
    db_path: Path,
    *,
    stable_job_id: str,
    title: str,
    company: str,
    followup_status: str | None = None,
) -> int:
    with transaction(db_path) as cx:
        cursor = cx.execute(
            "INSERT INTO jobs(platform, stable_job_id, normalized_url, title, company, availability, created_at, updated_at) "
            "VALUES('boss', ?, ?, ?, ?, 'active', '2026-12-04T09:00:00+08:00', '2026-12-04T09:00:00+08:00')",
            (stable_job_id, f"https://www.zhipin.com/job_detail/{stable_job_id}.html", title, company),
        )
        job_id = int(cursor.lastrowid)
        if followup_status and followup_status != "pending_contact":
            prev = "hidden" if followup_status == "restore" else "pending_contact"
            if followup_status == "hidden":
                cx.execute(
                    "INSERT INTO job_followup_status_versions(job_id, status, previous_status, source, note, created_at) "
                    "VALUES(?, 'hidden', 'pending_contact', 'manual', '', '2026-12-04T09:05:00+08:00')",
                    (job_id,),
                )
            else:
                cx.execute(
                    "INSERT INTO job_followup_status_versions(job_id, status, previous_status, source, note, created_at) "
                    "VALUES(?, ?, ?, 'send', '', '2026-12-04T09:05:00+08:00')",
                    (job_id, followup_status, prev),
                )
        return job_id


def test_chat_monitor_policy_validation_and_state_rollover(tmp_path: Path) -> None:
    defaults = default_chat_monitor_policy()
    assert defaults == {
        "auto_enabled": False,
        "interval_minutes": 15,
        "daily_scan_limit": 40,
        "only_within_send_window": True,
        "auto_reject_enabled": True,
    }

    assert validate_chat_monitor_policy(
        {
            "auto_enabled": True,
            "interval_minutes": 5,
            "daily_scan_limit": 200,
            "only_within_send_window": False,
        }
    ) == {
        "auto_enabled": True,
        "interval_minutes": 5,
        "daily_scan_limit": 200,
        "only_within_send_window": False,
        "auto_reject_enabled": True,
    }

    assert validate_chat_monitor_policy(
        {
            "auto_enabled": True,
            "interval_minutes": 5,
            "daily_scan_limit": 200,
            "only_within_send_window": False,
            "auto_reject_enabled": False,
        }
    )["auto_reject_enabled"] is False

    invalid_cases = [
        "not-a-dict",
        {**defaults, "auto_enabled": 1},
        {**defaults, "interval_minutes": True},
        {**defaults, "interval_minutes": 4},
        {**defaults, "interval_minutes": 61},
        {**defaults, "daily_scan_limit": False},
        {**defaults, "daily_scan_limit": 0},
        {**defaults, "daily_scan_limit": 201},
        {**defaults, "only_within_send_window": "true"},
        {**defaults, "auto_reject_enabled": "yes"},
    ]
    for bad in invalid_cases:
        with pytest.raises(ValueError, match="INVALID_CHAT_MONITOR_POLICY"):
            validate_chat_monitor_policy(bad)  # type: ignore[arg-type]

    policy_store = ChatMonitorPolicyStore(tmp_path)
    assert policy_store.read() == defaults
    policy_store.path.write_text("{broken json", encoding="utf-8")
    assert policy_store.read() == defaults

    saved = policy_store.save({**defaults, "auto_enabled": True, "interval_minutes": 30})
    assert saved["auto_enabled"] is True
    assert policy_store.set_auto_enabled(False)["auto_enabled"] is False
    assert policy_store.read()["interval_minutes"] == 30
    assert policy_store.reset() == defaults
    assert not policy_store.path.exists()

    day1 = lambda: datetime(2026, 12, 4, 10, 0, tzinfo=SHANGHAI)
    day2 = lambda: datetime(2026, 12, 5, 9, 0, tzinfo=SHANGHAI)
    state_store = ChatMonitorStateStore(tmp_path)
    initial = state_store.read(clock=day1)
    assert initial["scan_date"] == "2026-12-04"
    assert initial["scans_today"] == 0
    assert initial["last_scan_status"] == "never"

    state_store.save(
        {
            "scan_date": "2026-12-04",
            "scans_today": 17,
            "last_scan_at": "2026-12-04T10:00:00+08:00",
            "last_scan_status": "ok",
            "last_scan_summary": {"scanned_count": 3, "matched_replies": 1, "transitioned_count": 1, "ambiguous_companies": []},
            "last_error_code": "",
            "last_error_message": "",
            "safety_alert": "已有告警",
            "replies_by_job": {"1": {"job_id": 1, "latest_message": "方便聊聊吗"}},
        }
    )
    rolled = state_store.read(clock=day2)
    assert rolled["scan_date"] == "2026-12-05"
    assert rolled["scans_today"] == 0
    assert rolled["last_scan_at"] == "2026-12-04T10:00:00+08:00"
    assert rolled["safety_alert"] == "已有告警"
    assert rolled["replies_by_job"] == {"1": {"job_id": 1, "latest_message": "方便聊聊吗"}}


def test_transition_awaiting_to_communicating_guard(tmp_path: Path) -> None:
    db_path = tmp_path / "guard.sqlite3"
    initialize_database(db_path)
    repo = SendRepository(db_path)

    assert repo.transition_awaiting_to_communicating(99999, "missing") is None

    jobs = {
        status: _seed_job(db_path, stable_job_id=f"job-{status}", title="后端工程师", company="虚构科技", followup_status=status)
        for status in ("pending_contact", "awaiting_reply", "communicating", "interviewable", "rejected", "hidden")
    }

    for status in ("pending_contact", "communicating", "interviewable", "rejected", "hidden"):
        assert repo.transition_awaiting_to_communicating(jobs[status], "should-not-change") is None

    res = repo.transition_awaiting_to_communicating(jobs["awaiting_reply"], "  监测到 HR 回复：张女士  ")
    assert res is not None
    assert res["job_id"] == jobs["awaiting_reply"]
    assert res["status"] == "communicating"
    assert res["previous_status"] == "awaiting_reply"
    assert repo.transition_awaiting_to_communicating(jobs["awaiting_reply"], "idempotent") is None

    with connect(db_path) as cx:
        for status, jid in jobs.items():
            eff, _ = _effective_status(cx, jid)
            expected = "communicating" if status == "awaiting_reply" else status
            assert eff == expected
        row = cx.execute(
            "SELECT source, note FROM job_followup_status_versions WHERE seq=?",
            (res["version_seq"],),
        ).fetchone()
        assert row["source"] == "send"
        assert row["note"] == "监测到 HR 回复：张女士"


def test_is_genuine_hr_reply_filters_system_own_and_badges() -> None:
    own_greetings = ["您好，我对贵司后端工程师岗位非常感兴趣，希望能沟通一下。"]

    for marker in SYSTEM_MESSAGE_MARKERS:
        assert not is_genuine_hr_reply({"latest_message": marker, "unread_count": 0}, own_greetings)
        assert not is_genuine_hr_reply({"latest_message": f"{marker}：详情", "unread_count": 0}, own_greetings)

    for short in ("打了个招呼", "正在沟通", "开始沟通"):
        assert not is_genuine_hr_reply({"latest_message": short, "unread_count": 0}, own_greetings)

    assert not is_genuine_hr_reply({"latest_message": "", "unread_count": 0}, own_greetings)
    assert not is_genuine_hr_reply({"latest_message": "你好，请问方便沟通吗", "last_is_self": True, "unread_count": 0}, own_greetings)
    assert not is_genuine_hr_reply({"latest_message": "你好，请问方便沟通吗", "has_own_status_badge": True, "unread_count": 0}, own_greetings)
    assert not is_genuine_hr_reply(
        {"latest_message": "您好，我对贵司后端工程师岗位非常感兴趣，希望能沟通一下。\u200b已读", "unread_count": 0},
        own_greetings,
    )

    # Genuine HR unread red-dot fallback allows empty/stale-greeting rows (bot rows remain blocked)
    assert is_genuine_hr_reply({"hr_name": "张女士", "latest_message": "", "unread_count": 1}, own_greetings)
    assert is_genuine_hr_reply(
        {"latest_message": "你好，简历看到了，今天下午方便约个电话沟通吗？", "last_is_self": False, "has_own_status_badge": False, "unread_count": 1},
        own_greetings,
    )
    assert is_genuine_hr_reply(
        {"latest_message": "方便发一份最新简历吗", "last_is_self": False, "has_own_status_badge": False, "unread_count": 0},
        own_greetings,
    )


def test_classify_and_match_replies_handles_disambiguation_and_ambiguity(tmp_path: Path) -> None:
    db_path = tmp_path / "match.sqlite3"
    initialize_database(db_path)

    j_unique = _seed_job(db_path, stable_job_id="u1", title="Python 后端", company="独角兽科技", followup_status="awaiting_reply")
    j_comm = _seed_job(db_path, stable_job_id="c1", title="架构师", company="沟通公司", followup_status="communicating")
    j_same_a = _seed_job(db_path, stable_job_id="s1", title="后端开发工程师", company="多岗公司", followup_status="awaiting_reply")
    j_same_b = _seed_job(db_path, stable_job_id="s2", title="前端开发工程师", company="多岗公司", followup_status="awaiting_reply")
    j_amb_1 = _seed_job(db_path, stable_job_id="a1", title="AI 工程师", company="重名公司", followup_status="awaiting_reply")
    j_amb_2 = _seed_job(db_path, stable_job_id="a2", title="AI 工程师", company="重名公司", followup_status="awaiting_reply")
    assert j_same_a != j_same_b and j_amb_1 != j_amb_2

    candidates = _load_monitor_candidates(db_path)
    rows = [
        {
            "hr_name": "陈经理",
            "company": "独角兽科技有限公司",
            "job_title": "",
            "latest_message": "您好，方便聊聊吗",
            "unread_count": 2,
            "last_is_self": False,
            "has_own_status_badge": False,
            "time_text": "10:15",
            "chat_url": "https://www.zhipin.com/web/geek/chat?id=1",
        },
        {
            "hr_name": "王总监",
            "company": "沟通公司",
            "job_title": "架构师",
            "latest_message": "周三下午 3 点面试可以吗？",
            "unread_count": 1,
            "last_is_self": False,
            "has_own_status_badge": False,
            "time_text": "10:20",
            "chat_url": "https://www.zhipin.com/web/geek/chat?id=2",
        },
        {
            "hr_name": "林HR",
            "company": "多岗公司",
            "job_title": "后端开发工程师",
            "latest_message": "后端这边想约一面",
            "unread_count": 1,
            "last_is_self": False,
            "has_own_status_badge": False,
            "time_text": "10:22",
            "chat_url": "https://www.zhipin.com/web/geek/chat?id=3",
        },
        {
            "hr_name": "赵HR",
            "company": "重名公司",
            "job_title": "AI 工程师",
            "latest_message": "您好，方便发一份简历吗？",
            "unread_count": 1,
            "last_is_self": False,
            "has_own_status_badge": False,
            "time_text": "10:25",
            "chat_url": "https://www.zhipin.com/web/geek/chat?id=4",
        },
    ]

    result = classify_and_match_replies(rows, candidates)
    matched_ids = {item["job_id"]: item for item in result["matches"]}
    assert set(matched_ids.keys()) == {j_unique, j_comm, j_same_a}
    assert matched_ids[j_unique]["transitioned"] is True
    assert matched_ids[j_comm]["transitioned"] is False
    assert matched_ids[j_same_a]["transitioned"] is True
    assert result["ambiguous_companies"] == ["重名公司"]


def test_chat_monitor_service_limits_locks_windows_and_safety_circuit_breaker(tmp_path: Path) -> None:
    db_path, jobs, items = sending_database(tmp_path, job_count=2)
    # Put job 0 into awaiting_reply and link send_tasks greeting so own greeting filtering is verified end-to-end
    with transaction(db_path) as cx:
        cx.execute(
            "UPDATE jobs SET company='星辰云', title='Agent 工程师' WHERE id=?",
            (jobs[0],),
        )
        cx.execute(
            "INSERT INTO job_followup_status_versions(job_id, status, previous_status, source, note, created_at) "
            "VALUES(?, 'awaiting_reply', 'pending_contact', 'send', '', '2026-12-04T09:00:00+08:00')",
            (jobs[0],),
        )

    runtime_root = tmp_path / "runtime"
    runtime_root.mkdir()
    policy_store = ChatMonitorPolicyStore(runtime_root)
    state_store = ChatMonitorStateStore(runtime_root)
    sending_policy_store = SendingPolicyStore(runtime_root)
    observability = RuntimeObservability(runtime_root)
    send_repo = SendRepository(db_path)
    lock = threading.Lock()
    morning_clock = lambda: datetime(2026, 12, 4, 10, 0, tzinfo=SHANGHAI)
    night_clock = lambda: datetime(2026, 12, 4, 22, 0, tzinfo=SHANGHAI)

    # 1. Execution lock held -> manual raises EXECUTION_ACTIVE, auto skips
    scanner = _StaticScanner([])
    svc = ChatMonitorService(
        db_path,
        policy_store,
        state_store,
        scanner,
        send_repo,
        lock,
        sending_policy_store=sending_policy_store,
        adapter_mode="production",
        observability=observability,
        clock=morning_clock,
    )
    policy_store.save({**default_chat_monitor_policy(), "auto_enabled": True, "daily_scan_limit": 2})
    lock.acquire()
    try:
        with pytest.raises(ChatScanError) as exc_info:
            svc.scan_now(trigger="manual")
        assert exc_info.value.code == "EXECUTION_ACTIVE"
        assert svc.scan_now(trigger="auto") == {"skipped": True, "reason": "EXECUTION_ACTIVE"}
    finally:
        lock.release()

    # 2. Outside send window -> auto skips cleanly
    night_svc = ChatMonitorService(
        db_path,
        policy_store,
        state_store,
        scanner,
        send_repo,
        lock,
        sending_policy_store=sending_policy_store,
        adapter_mode="production",
        observability=observability,
        clock=night_clock,
    )
    assert night_svc.scan_now(trigger="auto") == {"skipped": True, "reason": "OUTSIDE_SEND_WINDOW"}

    # 3. Successful scan transitions awaiting_reply -> communicating and respects daily_scan_limit=2
    scanner.rows = [
        {
            "hr_name": "周经理",
            "company": "星辰云",
            "job_title": "Agent 工程师",
            "latest_message": "您好，看了您的简历很合适，明天方便聊聊吗？",
            "unread_count": 1,
            "has_own_status_badge": False,
            "last_is_self": False,
            "time_text": "10:05",
            "chat_url": "https://www.zhipin.com/web/geek/chat?friend=zhou",
        }
    ]
    res1 = svc.scan_now(trigger="manual")
    assert res1["scans_today"] == 1
    assert res1["scan_result"]["transitioned_count"] == 1
    assert str(jobs[0]) in res1["replies_by_job"]
    assert res1["replies_by_job"][str(jobs[0])]["transitioned_to_communicating"] is True

    # Second scan uses up daily_scan_limit=2
    res2 = svc.scan_now(trigger="manual")
    assert res2["scans_today"] == 2
    assert res2["scan_result"]["transitioned_count"] == 0

    with pytest.raises(ChatScanError) as limit_exc:
        svc.scan_now(trigger="manual")
    assert limit_exc.value.code == "DAILY_SCAN_LIMIT_REACHED"
    assert svc.scan_now(trigger="auto") == {"skipped": True, "reason": "DAILY_SCAN_LIMIT_REACHED"}

    # 4. Safety stop circuit breaker disables auto_enabled, writes safety_alert & safety audit log
    policy_store.save({**default_chat_monitor_policy(), "auto_enabled": True, "daily_scan_limit": 10})
    safety_svc = ChatMonitorService(
        db_path,
        policy_store,
        state_store,
        _StaticScanner(exc=ChatScanSafetyStop("captcha", "检测到验证码，已暂停监测。")),
        send_repo,
        lock,
        sending_policy_store=sending_policy_store,
        adapter_mode="production",
        observability=observability,
        clock=morning_clock,
    )
    with pytest.raises(ChatScanSafetyStop):
        safety_svc.scan_now(trigger="manual")
    assert policy_store.read()["auto_enabled"] is False
    assert state_store.read(clock=morning_clock)["safety_alert"] == "检测到验证码，已暂停监测。"

    # Re-enabling auto_enabled clears safety_alert
    updated = safety_svc.save_policy({**default_chat_monitor_policy(), "auto_enabled": True, "daily_scan_limit": 10})
    assert updated["safety_alert"] == ""

    log_lines = (runtime_root / "logs" / "runtime-events.jsonl").read_text(encoding="utf-8").splitlines()
    assert any(json.loads(line).get("event_kind") == "chat_scan_safety_stop" for line in log_lines)


def test_monitoring_routes_in_fixture_and_disabled_modes(tmp_path: Path, monkeypatch) -> None:
    runtime_root = tmp_path / "app-runtime"
    db_dir = runtime_root / "db"
    db_dir.mkdir(parents=True)
    db_path = db_dir / "job-workbench.sqlite3"
    initialize_database(db_path)
    job_id = _seed_job(
        db_path,
        stable_job_id="fixture-route-1",
        title="高级后端工程师",
        company="蓝鲸数据",
        followup_status="awaiting_reply",
    )

    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(tmp_path))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(runtime_root))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "fixture")

    with TestClient(app) as client:
        hdrs = _headers(client)
        policy = client.get("/api/monitoring/chat-policy", headers=hdrs)
        assert policy.status_code == 200
        assert policy.json()["auto_enabled"] is False
        assert policy.json()["daily_scan_limit"] == 40

        bad = client.put(
            "/api/monitoring/chat-policy",
            headers=hdrs,
            json={"auto_enabled": False, "interval_minutes": 2, "daily_scan_limit": 40, "only_within_send_window": True},
        )
        assert bad.status_code == 422
        assert bad.json()["error"]["code"] == "INVALID_CHAT_MONITOR_POLICY"

        saved = client.put(
            "/api/monitoring/chat-policy",
            headers=hdrs,
            json={"auto_enabled": True, "interval_minutes": 20, "daily_scan_limit": 50, "only_within_send_window": False},
        )
        assert saved.status_code == 200
        assert saved.json()["interval_minutes"] == 20

        scanned = client.post("/api/monitoring/chat-replies/scan", headers=hdrs, json={})
        assert scanned.status_code == 200
        payload = scanned.json()
        assert payload["scans_today"] == 1
        assert payload["scan_result"]["transitioned_count"] == 1
        assert payload["replies_by_job"][str(job_id)]["hr_name"] == "李经理（模拟）"

        with connect(db_path) as cx:
            eff, _ = _effective_status(cx, job_id)
            assert eff == "communicating"

        reset = client.post("/api/monitoring/chat-policy/reset", headers=hdrs, json={})
        assert reset.status_code == 200
        assert reset.json()["auto_enabled"] is False
        assert reset.json()["interval_minutes"] == 15

    # Disabled mode returns 409 MONITOR_MODE_DISABLED on scan
    runtime_disabled = tmp_path / "app-disabled"
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(runtime_disabled))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "disabled")
    with TestClient(app) as client:
        hdrs = _headers(client)
        res = client.post("/api/monitoring/chat-replies/scan", headers=hdrs, json={})
        assert res.status_code == 409
        assert res.json()["error"]["code"] == "MONITOR_MODE_DISABLED"
        assert FixtureChatScanner(tmp_path / "missing.sqlite3").scan() == []
        with pytest.raises(ChatScanError, match="当前运行模式已禁用"):
            DisabledChatScanner().scan()


def test_boss_chat_scanner_url_allowlist_and_existing_chat_page_detection() -> None:
    from backend.monitoring.boss_chat_scanner import BossChatScanner

    class _FakePage:
        def __init__(self, url: str, closed: bool = False):
            self.url = url
            self._closed = closed

        def is_closed(self) -> bool:
            return self._closed

    prod = BossChatScanner("http://127.0.0.1:9223")
    assert prod._allowed_navigation_url("https://www.zhipin.com/web/geek/chat") is True
    assert prod._allowed_navigation_url("https://static.bosszhipin.com/chat.html") is False
    assert prod._allowed_navigation_url("data:text/html,hi") is False
    assert prod._allowed_subresource_url("https://static.bosszhipin.com/chat/app.js") is True
    assert prod._allowed_subresource_url("https://img.bosszhipin.com/avatar.png") is True
    assert prod._allowed_subresource_url("wss://ws.zhipin.com/chat") is True
    assert prod._allowed_subresource_url("wss://im.bosszhipin.com/ws") is True
    assert prod._allowed_subresource_url("data:image/png;base64,abc") is True
    assert prod._allowed_subresource_url("blob:https://www.zhipin.com/xyz") is True
    assert prod._allowed_subresource_url("https://tracker.example.com/a.js") is False
    assert prod._allowed_subresource_url("https://evilbosszhipin.com/a.js") is False

    assert prod._is_target_chat_page(_FakePage("https://www.zhipin.com/web/geek/chat")) is True
    assert prod._is_target_chat_page(_FakePage("https://www.zhipin.com/web/geek/chat?id=123")) is True
    assert prod._is_target_chat_page(_FakePage("https://www.zhipin.com/web/geek/chat", closed=True)) is False
    assert prod._is_target_chat_page(_FakePage("https://www.zhipin.com/web/geek/job")) is False
    assert prod._is_target_chat_page(_FakePage("https://evil.zhipin.com.attacker.test/web/geek/chat")) is False

    local = BossChatScanner("http://127.0.0.1:9223", _test_origin="http://127.0.0.1:19999")
    assert local._is_target_chat_page(_FakePage("http://127.0.0.1:19999/chat.html")) is True
    assert local._is_target_chat_page(_FakePage("http://127.0.0.1:19999/chat.html?friend=1")) is True
    assert local._is_target_chat_page(_FakePage("http://127.0.0.1:19999/job.html")) is False
    assert local._is_target_chat_page(_FakePage("https://www.zhipin.com/web/geek/chat")) is False
