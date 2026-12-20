from __future__ import annotations

import functools
import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from backend.db import connect, initialize_database, transaction
from backend.job_bindings import upsert_job_chat_binding
from backend.monitoring.boss_chat_scanner import (
    BossChatScanner,
    _merge_scanned_rows,
)
from backend.monitoring.service import (
    OFFICIAL_BOT_MESSAGE_MARKERS,
    OFFICIAL_BOT_SENDER_MARKERS,
    SYSTEM_MESSAGE_MARKERS,
    UNREAD_FALLBACK_PLACEHOLDER,
    ChatMonitorService,
    _format_display_message,
    _load_historical_contacted_jobs,
    _load_monitor_candidates,
    _sanitize_cached_replies,
    classify_and_match_replies,
    is_genuine_hr_reply,
    is_high_confidence_rejection,
    is_official_marketing_or_bot_row,
)
from backend.monitoring.store import (
    ChatMonitorPolicyStore,
    ChatMonitorStateStore,
    default_chat_monitor_policy,
    validate_chat_monitor_policy,
)
from backend.sending.repository import SendRepository, _effective_status
from tests.sending.test_boss_sending import local_cdp  # noqa: F401


SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")


class _StaticScanner:
    def __init__(self, rows: list[dict[str, Any]]):
        self.rows = list(rows)

    def scan(self) -> list[dict[str, Any]]:
        return list(self.rows)


def _seed_job(
    db_path: Path,
    *,
    stable_job_id: str,
    title: str,
    company: str,
    followup_status: str = "pending_contact",
    availability: str = "active",
    hr_name: str = "",
    encrypt_boss_id: str = "",
    observed_company: str = "",
) -> int:
    with transaction(db_path) as cx:
        cursor = cx.execute(
            "INSERT INTO jobs(platform, stable_job_id, normalized_url, title, company, availability, created_at, updated_at) "
            "VALUES('boss', ?, ?, ?, ?, ?, '2026-12-20T09:00:00+08:00', '2026-12-20T09:00:00+08:00')",
            (stable_job_id, f"https://www.zhipin.com/job_detail/{stable_job_id}.html", title, company, availability),
        )
        job_id = int(cursor.lastrowid)
        if followup_status != "pending_contact":
            prev = "pending_contact"
            cx.execute(
                "INSERT INTO job_followup_status_versions(job_id, status, previous_status, source, note, created_at) "
                "VALUES(?, ?, ?, 'send', '', '2026-12-20T09:05:00+08:00')",
                (job_id, followup_status, prev),
            )
        if hr_name or encrypt_boss_id or observed_company:
            upsert_job_chat_binding(
                cx,
                job_id,
                hr_name=hr_name,
                encrypt_boss_id=encrypt_boss_id,
                observed_company=observed_company,
                source="sending",
            )
        return job_id


# ---------------------------------------------------------------------------
# Fast offline unit tests
# ---------------------------------------------------------------------------


def test_legacy_policy_json_defaults_auto_reject_enabled_true(tmp_path: Path) -> None:
    store = ChatMonitorPolicyStore(tmp_path)
    legacy_payload = {
        "schema": 1,
        "policy": {
            "auto_enabled": True,
            "interval_minutes": 20,
            "daily_scan_limit": 50,
            "only_within_send_window": False,
        },
    }
    store.path.write_text(json.dumps(legacy_payload, ensure_ascii=False), encoding="utf-8")
    loaded = store.read()
    assert loaded["auto_reject_enabled"] is True
    assert loaded["interval_minutes"] == 20
    assert default_chat_monitor_policy()["auto_reject_enabled"] is True

    with pytest.raises(ValueError, match="自动标记明确拒信开关必须是布尔值"):
        validate_chat_monitor_policy({**default_chat_monitor_policy(), "auto_reject_enabled": "true"})


def test_merge_scanned_rows_dedup_priority_complement_and_virtual_scroll() -> None:
    dom_rows = [
        # Visible row missing job_title & encrypt_job_id, but has DOM red dot (unread_count=2)
        {
            "hr_name": "张女士",
            "company": "彩讯股份",
            "job_title": "",
            "latest_message": "您好，方便聊聊吗",
            "has_own_status_badge": False,
            "last_is_self": False,
            "unread_count": 2,
            "has_unread": True,
            "encrypt_job_id": "",
            "encrypt_boss_id": "",
            "time_text": "10:20",
            "raw_href": "/chat.html?friend=1",
        },
        # Visible row with encrypt_job_id only
        {
            "hr_name": "王经理",
            "company": "星河科技",
            "job_title": "AI 架构师",
            "latest_message": "收到简历了",
            "has_own_status_badge": False,
            "last_is_self": False,
            "unread_count": 1,
            "has_unread": True,
            "encrypt_job_id": "job_xinghe_1",
            "encrypt_boss_id": "",
            "time_text": "10:10",
            "raw_href": "",
        },
        # Two rows with empty hr_name & empty company must NOT be merged together
        {
            "hr_name": "",
            "company": "",
            "job_title": "",
            "latest_message": "未知会话 A",
            "unread_count": 0,
            "has_unread": False,
        },
    ]
    vue_rows = [
        # Overlaps DOM row 0: Vue has unreadCount=0 (stale) but complements job_title & IDs
        {
            "hr_name": "张女士",
            "company": "彩讯股份",
            "job_title": "AI Agent 工程师",
            "latest_message": "旧摘要",
            "has_own_status_badge": False,
            "last_is_self": False,
            "unread_count": 0,
            "has_unread": False,
            "encrypt_job_id": "job_caixun_1",
            "encrypt_boss_id": "boss_caixun_zhang",
            "time_text": "10:19",
            "raw_href": "",
        },
        # Overlaps DOM row 1 by encrypt_job_id: complements encrypt_boss_id and higher unread_count
        {
            "hr_name": "王经理",
            "company": "星河科技",
            "job_title": "AI 架构师",
            "latest_message": "收到简历了",
            "has_own_status_badge": False,
            "last_is_self": False,
            "unread_count": 3,
            "has_unread": True,
            "encrypt_job_id": "job_xinghe_1",
            "encrypt_boss_id": "boss_xinghe_wang",
            "time_text": "10:10",
            "raw_href": "",
        },
        # Empty hr_name & company in Vue must NOT merge with DOM empty-key row
        {
            "hr_name": "",
            "company": "",
            "job_title": "",
            "latest_message": "未知会话 B",
            "unread_count": 0,
            "has_unread": False,
        },
        # Off-screen below virtual scroll fold: only exists in Vue list -> must be preserved!
        {
            "hr_name": "林总监",
            "company": "深蓝数据",
            "job_title": "高级后端工程师",
            "latest_message": "抱歉，您的简历虽优秀，但与我们当前岗位需求不太匹配",
            "has_own_status_badge": False,
            "last_is_self": False,
            "unread_count": 1,
            "has_unread": True,
            "encrypt_job_id": "job_shenlan_99",
            "encrypt_boss_id": "boss_shenlan_lin",
            "time_text": "昨天",
            "raw_href": "",
        },
    ]

    merged = _merge_scanned_rows(dom_rows, vue_rows)
    assert len(merged) == 5

    caixun = next(r for r in merged if r["company"] == "彩讯股份")
    assert caixun["job_title"] == "AI Agent 工程师"
    assert caixun["encrypt_job_id"] == "job_caixun_1"
    assert caixun["encrypt_boss_id"] == "boss_caixun_zhang"
    assert caixun["latest_message"] == "您好，方便聊聊吗"  # DOM visible text preserved
    assert caixun["unread_count"] == 2  # max(DOM=2, Vue=0)
    assert caixun["has_unread"] is True

    xinghe = next(r for r in merged if r["company"] == "星河科技")
    assert xinghe["encrypt_boss_id"] == "boss_xinghe_wang"
    assert xinghe["unread_count"] == 3  # max(DOM=1, Vue=3)

    shenlan = next(r for r in merged if r["company"] == "深蓝数据")
    assert shenlan["hr_name"] == "林总监"
    assert shenlan["encrypt_job_id"] == "job_shenlan_99"

    unknowns = [r["latest_message"] for r in merged if not r["company"] and not r["hr_name"]]
    assert unknowns == ["未知会话 A", "未知会话 B"]


def test_official_marketing_bot_filtered_even_with_unread_red_dot() -> None:
    for msg in OFFICIAL_BOT_MESSAGE_MARKERS:
        row = {
            "hr_name": "普通名字",
            "company": "普通公司",
            "latest_message": f"提示：{msg}，详情查看",
            "unread_count": 3,
            "has_unread": True,
        }
        assert is_official_marketing_or_bot_row(row) is True
        assert is_genuine_hr_reply(row, []) is False

    for sender in OFFICIAL_BOT_SENDER_MARKERS:
        row = {
            "hr_name": sender,
            "company": "",
            "latest_message": "您好，有一条新通知",
            "unread_count": 2,
            "has_unread": True,
        }
        assert is_official_marketing_or_bot_row(row) is True
        assert is_genuine_hr_reply(row, []) is False

    # New system message markers added in Stage 3B
    for sys_msg in ("附件简历请求已发送", "附件简历已发送给对方", "已发送给Boss", "已发送给对方"):
        assert sys_msg in SYSTEM_MESSAGE_MARKERS
        assert is_genuine_hr_reply({"latest_message": sys_msg, "unread_count": 0}, []) is False


def test_genuine_hr_unread_dot_fallback_placeholder_and_cache_sanitization() -> None:
    own_greetings = ["您好，我对贵司后端工程师岗位非常感兴趣，期待沟通。"]

    stale_rows = [
        {"hr_name": "陈女士", "company": "极光科技", "latest_message": "", "unread_count": 1, "has_unread": True},
        {
            "hr_name": "陈女士",
            "company": "极光科技",
            "latest_message": "[已读] 您好，我对贵司后端工程师岗位非常感兴趣，期待沟通。",
            "unread_count": 1,
            "has_unread": True,
            "has_own_status_badge": True,
        },
        {
            "hr_name": "陈女士",
            "company": "极光科技",
            "latest_message": "您好，我对贵司后端工程师岗位非常感兴趣，期待沟通。",
            "unread_count": 0,
            "has_unread": True,
            "last_is_self": True,
        },
    ]
    for row in stale_rows:
        assert is_genuine_hr_reply(row, own_greetings) is True
        display_msg, is_placeholder = _format_display_message(row, own_greetings)
        assert display_msg == UNREAD_FALLBACK_PLACEHOLDER
        assert is_placeholder is True
        assert is_high_confidence_rejection(display_msg) is False

    # Placeholder cached entry must survive _sanitize_cached_replies even if unread_count=0
    sanitized = _sanitize_cached_replies(
        {
            "10": {
                "job_id": 10,
                "company": "极光科技",
                "hr_name": "陈女士",
                "latest_message": UNREAD_FALLBACK_PLACEHOLDER,
                "unread_count": 0,
                "chat_url": "https://www.zhipin.com/web/geek/chat?id=10",
            },
            "11": {
                "job_id": 11,
                "company": "",
                "hr_name": "BOSS直聘助手",
                "latest_message": "点击续费vip享受更多曝光",
                "unread_count": 2,
                "chat_url": "https://www.zhipin.com/web/geek/chat",
            },
        }
    )
    assert "10" in sanitized
    assert sanitized["10"]["latest_message"] == UNREAD_FALLBACK_PLACEHOLDER
    assert "11" not in sanitized


def test_high_confidence_rejection_and_anti_exclusion_guardrails() -> None:
    positive_rejections = [
        "抱歉，您的简历虽优秀，但与我们当前岗位需求不太匹配",
        "您的经历与该岗位暂不匹配，祝求职顺利",
        "很遗憾，您的简历与该职位不太符合要求",
        "经过综合评估，您与该岗位暂时无法推进",
        "感谢您的关注，目前该职位已招满",
        "抱歉，经过综合评估不太合适",
        "很遗憾，经过评估暂不推进",
        "该岗位已关闭，感谢关注",
        "这个职位已暂停招聘",
        "已经招到人了，不好意思",
    ]
    for msg in positive_rejections:
        assert is_high_confidence_rejection(msg) is True, f"Expected rejection: {msg}"

    # Anti-exclusion & standalone soft apologies MUST return False
    non_rejections = [
        "抱歉，回复晚了，我们目前原岗暂不合适但可以聊聊另一个岗位",
        "不好意思回复太晚，刚看到消息，这个岗位已招满但推荐其他职位给您，方便发份简历吗？",
        "很遗憾原岗已招满，不过另一个岗位挺匹配的，方便加微信聊一下吗",
        "抱歉，工作地点在深圳南山，您是否接受？",
        "对不起，刚刚在开会",
        "抱歉",
        "暂时没有排期，明天联系您",
        "不好意思，请问方便打电话沟通一下吗？",
        "附件简历请求已发送",
        UNREAD_FALLBACK_PLACEHOLDER,
        "",
    ]
    for msg in non_rejections:
        assert is_high_confidence_rejection(msg) is False, f"Must NOT classify as rejection: {msg}"


def test_caixun_historical_conflict_anti_mismatch_and_anonymous_observed_company(tmp_path: Path) -> None:
    db_path = tmp_path / "stage3b_match.sqlite3"
    initialize_database(db_path)

    # Scenario 1: 彩讯股份 with bindings — Job A rejected (陈女士), Job B awaiting_reply (李先生)
    j_cx_rej = _seed_job(
        db_path,
        stable_job_id="job_cx_rej",
        title="AI 架构师",
        company="彩讯股份",
        followup_status="rejected",
        hr_name="陈女士",
        encrypt_boss_id="boss_cx_chen",
    )
    j_cx_wait = _seed_job(
        db_path,
        stable_job_id="job_cx_wait",
        title="全栈开发工程师",
        company="彩讯股份",
        followup_status="awaiting_reply",
        hr_name="李先生",
        encrypt_boss_id="boss_cx_li",
    )

    # Scenario 2: 云端科技 WITHOUT bindings — Job C rejected (closed), Job D awaiting_reply (active)
    _seed_job(
        db_path,
        stable_job_id="job_cloud_rej",
        title="后端开发",
        company="云端科技",
        followup_status="rejected",
        availability="closed",
    )
    j_cloud_wait = _seed_job(
        db_path,
        stable_job_id="job_cloud_wait",
        title="后端研发",
        company="云端科技",
        followup_status="awaiting_reply",
    )

    # Scenario 3: Anonymous company matched by observed_company + hr_name (with active suffix)
    j_anon = _seed_job(
        db_path,
        stable_job_id="job_anon_1",
        title="LLM 平台工程师",
        company="某知名上市互联网公司",
        followup_status="awaiting_reply",
        hr_name="林女士·刚刚活跃",
        observed_company="星核智能科技有限公司",
    )

    candidates = _load_monitor_candidates(db_path)
    historical = _load_historical_contacted_jobs(db_path)
    assert {c["job_id"] for c in candidates} == {j_cx_wait, j_cloud_wait, j_anon}
    assert j_cx_rej in {h["job_id"] for h in historical}

    # Case A: 彩讯股份 HR 陈女士 (belongs to REJECTED job) sends rejection message ->
    # MUST hit rejected historical job at Tier 3 and STOP/SKIP, NEVER touching 李先生's awaiting_reply job!
    rows_a = [
        {
            "hr_name": "陈女士",
            "company": "彩讯股份",
            "job_title": "",
            "latest_message": "抱歉，您的简历虽优秀，但与我们当前岗位需求不太匹配",
            "unread_count": 1,
            "has_unread": True,
        },
        # Case B: 云端科技 without hr_name / job_title / id -> historical pool has 2 jobs -> ambiguous, NEVER mis-matched or auto-rejected!
        {
            "hr_name": "某HR",
            "company": "云端科技",
            "job_title": "",
            "latest_message": "抱歉，您的简历虽优秀，但与我们当前岗位需求不太匹配",
            "unread_count": 1,
            "has_unread": True,
        },
        # Case C: Anonymous company matched via observed_company + hr_name (activity suffix stripped)
        {
            "hr_name": "林女士",
            "company": "星核智能科技",
            "job_title": "",
            "latest_message": "您好，简历很匹配，方便约一下明天下午一面吗？",
            "unread_count": 1,
            "has_unread": True,
        },
    ]

    result = classify_and_match_replies(rows_a, candidates, historical_jobs=historical, auto_reject_enabled=True)
    matched_ids = [item["job_id"] for item in result["matches"]]
    assert matched_ids == [j_anon]
    assert result["matches"][0]["auto_reject"] is False
    assert result["ambiguous_companies"] == ["云端科技"]

    # Case D: Tier 1 (encrypt_job_id) and Tier 2 (encrypt_boss_id) hitting settled rejected job also STOP & SKIP
    rows_d = [
        {
            "hr_name": "陌生名字",
            "company": "彩讯股份",
            "encrypt_job_id": "job_cx_rej",
            "latest_message": "该岗位已招满",
            "unread_count": 1,
        },
        {
            "hr_name": "陌生名字",
            "company": "彩讯股份",
            "encrypt_boss_id": "boss_cx_chen",
            "latest_message": "该岗位已招满",
            "unread_count": 1,
        },
    ]
    res_d = classify_and_match_replies(rows_d, candidates, historical_jobs=historical, auto_reject_enabled=True)
    assert res_d["matches"] == []
    assert res_d["ambiguous_companies"] == []


def test_chat_monitor_service_auto_reject_toggle_and_restore_undo(tmp_path: Path) -> None:
    db_path = tmp_path / "stage3b_service.sqlite3"
    initialize_database(db_path)

    j_rej_await = _seed_job(
        db_path,
        stable_job_id="s3b-rej-await",
        title="后端工程师",
        company="甲公司",
        followup_status="awaiting_reply",
        hr_name="赵HR",
    )
    j_rej_comm = _seed_job(
        db_path,
        stable_job_id="s3b-rej-comm",
        title="架构师",
        company="乙公司",
        followup_status="communicating",
        hr_name="钱HR",
    )
    j_pos_anti = _seed_job(
        db_path,
        stable_job_id="s3b-pos-anti",
        title="AI 工程师",
        company="丙公司",
        followup_status="awaiting_reply",
        hr_name="孙HR",
    )
    j_fallback = _seed_job(
        db_path,
        stable_job_id="s3b-fallback",
        title="全栈工程师",
        company="丁公司",
        followup_status="awaiting_reply",
        hr_name="周HR",
    )
    # Conflict company: 1 rejected + 1 awaiting_reply, no hr_name binding
    _seed_job(
        db_path,
        stable_job_id="s3b-conflict-old",
        title="岗位1",
        company="戊冲突公司",
        followup_status="rejected",
    )
    j_conflict_wait = _seed_job(
        db_path,
        stable_job_id="s3b-conflict-wait",
        title="岗位2",
        company="戊冲突公司",
        followup_status="awaiting_reply",
    )

    runtime_root = tmp_path / "runtime"
    runtime_root.mkdir()
    policy_store = ChatMonitorPolicyStore(runtime_root)
    state_store = ChatMonitorStateStore(runtime_root)
    send_repo = SendRepository(db_path)
    clock = lambda: datetime(2026, 12, 20, 10, 0, tzinfo=SHANGHAI)

    scanner = _StaticScanner(
        [
            {
                "hr_name": "赵HR",
                "company": "甲公司",
                "latest_message": "抱歉，您的简历虽优秀，但与我们当前岗位需求不太匹配",
                "unread_count": 1,
                "has_unread": True,
            },
            {
                "hr_name": "钱HR",
                "company": "乙公司",
                "latest_message": "经过综合评估，您与该岗位暂时无法推进",
                "unread_count": 0,
                "has_unread": False,
            },
            {
                "hr_name": "孙HR",
                "company": "丙公司",
                "latest_message": "抱歉回复晚了，原岗暂不合适但推荐其他职位聊聊，方便发份简历吗？",
                "unread_count": 1,
                "has_unread": True,
            },
            {
                "hr_name": "周HR",
                "company": "丁公司",
                "latest_message": "",
                "unread_count": 0,
                "has_unread": True,
            },
            {
                "hr_name": "未知HR",
                "company": "戊冲突公司",
                "latest_message": "该岗位已招满，感谢关注",
                "unread_count": 1,
                "has_unread": True,
            },
            {
                "hr_name": "BOSS直聘助手",
                "company": "",
                "latest_message": "新岗位速递：点击续费vip",
                "unread_count": 5,
                "has_unread": True,
            },
        ]
    )

    svc = ChatMonitorService(
        db_path,
        policy_store,
        state_store,
        scanner,
        send_repo,
        threading.Lock(),
        adapter_mode="production",
        clock=clock,
    )

    # 1. Default policy has auto_reject_enabled=True
    assert svc.get_replies()["auto_reject_enabled"] is True
    res = svc.scan_now(trigger="manual")
    summary = res["scan_result"]
    assert summary["auto_rejected_count"] == 2
    assert summary["transitioned_count"] == 2  # j_pos_anti + j_fallback
    assert summary["ambiguous_companies"] == ["戊冲突公司"]

    assert res["replies_by_job"][str(j_rej_await)]["auto_rejected"] is True
    assert res["replies_by_job"][str(j_rej_await)]["transitioned_to_communicating"] is False
    assert res["replies_by_job"][str(j_rej_comm)]["auto_rejected"] is True
    assert res["replies_by_job"][str(j_pos_anti)]["auto_rejected"] is False
    assert res["replies_by_job"][str(j_pos_anti)]["transitioned_to_communicating"] is True
    assert res["replies_by_job"][str(j_fallback)]["latest_message"] == UNREAD_FALLBACK_PLACEHOLDER
    assert res["replies_by_job"][str(j_fallback)]["unread_count"] == 1
    assert res["replies_by_job"][str(j_fallback)]["auto_rejected"] is False

    with connect(db_path) as cx:
        s_await, seq_await = _effective_status(cx, j_rej_await)
        s_comm, seq_comm = _effective_status(cx, j_rej_comm)
        assert s_await == "rejected"
        assert s_comm == "rejected"
        assert _effective_status(cx, j_pos_anti)[0] == "communicating"
        assert _effective_status(cx, j_fallback)[0] == "communicating"
        # Same-company conflict job stays untouched!
        assert _effective_status(cx, j_conflict_wait)[0] == "awaiting_reply"

    # 2. One-click restore undo returns auto-rejected jobs back to their original states!
    restored_a = send_repo.followup(j_rej_await, "restore", seq_await)
    assert restored_a["status"] == "awaiting_reply"
    restored_c = send_repo.followup(j_rej_comm, "restore", seq_comm)
    assert restored_c["status"] == "communicating"

    # 3. Disable auto_reject_enabled -> rejection reply does NOT mark rejected; awaiting_reply moves to communicating
    svc.save_policy({**default_chat_monitor_policy(), "auto_reject_enabled": False})
    assert svc.get_replies()["auto_reject_enabled"] is False
    scanner.rows = [
        {
            "hr_name": "赵HR",
            "company": "甲公司",
            "latest_message": "抱歉，您的简历虽优秀，但与我们当前岗位需求不太匹配",
            "unread_count": 1,
            "has_unread": True,
        }
    ]
    res_off = svc.scan_now(trigger="manual")
    assert res_off["scan_result"]["auto_rejected_count"] == 0
    assert res_off["scan_result"]["transitioned_count"] == 1
    assert res_off["replies_by_job"][str(j_rej_await)]["auto_rejected"] is False
    with connect(db_path) as cx:
        assert _effective_status(cx, j_rej_await)[0] == "communicating"


# ---------------------------------------------------------------------------
# Slow headless Chromium DOM + Vue 2/3 E2E tests
# ---------------------------------------------------------------------------

_STAGE3B_E2E_HTML = """<!doctype html><meta charset="utf-8"><title>BOSS Stage 3B E2E</title>
<style>
  .pure-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: red; }
  .hidden-dot { display: none; width: 8px; height: 8px; }
  .zero-opacity-dot { display: inline-block; width: 8px; height: 8px; opacity: 0; }
</style>
<div class="user-list" id="vue-list-root">
  <ul class="chat-list" role="list">
    <!-- Row 1: BossHunter .name-text + .last-msg-text + vueRoot.unreadCount===0 MUST NOT short-circuit DOM numeric badge -->
    <li role="listitem" class="chat-item" id="row-dom-num" data-encrypt-boss-id="boss_dom_1">
      <a href="/job_detail/job_dom_1.html">
        <div class="name-box"><span class="name-text">陈女士</span><span>红点数显科技</span></div>
        <span class="last-msg-text">您好，明天下午方便面试吗？</span>
        <span class="unread-count">4</span>
      </a>
    </li>
    <!-- Row 2: vueRoot.unreadCount===0 with pure visible red dot (no digit) + stale own greeting -->
    <li role="listitem" class="chat-item" id="row-pure-dot">
      <div class="name-box"><span class="name-text">王先生</span><span>纯红点智算</span></div>
      <span class="last-msg-text">[已读] 您好，我对贵司岗位很感兴趣</span>
      <i class="message-status status-read"></i>
      <span class="unread-dot pure-dot"></span>
    </li>
    <!-- Row 3: .message-status.status-delivery icon + hidden / opacity:0 / explicit "0" badges -> unread MUST be 0 -->
    <li role="listitem" class="chat-item" id="row-own-delivery">
      <div class="name-box"><span class="name-text">李经理</span><span>己方送达公司</span></div>
      <span class="last-msg-text">您好，附上我的简历</span>
      <i class="message-status status-delivery"></i>
      <span class="unread-count">0</span>
      <span class="unread-dot hidden-dot"></span>
      <span class="unread-dot zero-opacity-dot"></span>
    </li>
    <!-- Row 4: Vue 3 __vueParentComponent.proxy with cyclic reference & nested encryptJobId/encryptBossId -->
    <li role="listitem" class="chat-item" id="row-vue3-cyclic">
      <div class="name-box"><span class="name-text">周总监</span><span>蓝海AI</span></div>
      <span class="last-msg-text">方便发一份简历看看吗？</span>
      <span class="badge-count">99+</span>
    </li>
  </ul>
</div>
<script>
  // Row 1: vueRoot.unreadCount === 0 should NOT short-circuit DOM unread-count "4"
  document.querySelector('#row-dom-num').__vue__ = { unreadCount: 0, brandName: '红点数显科技' };

  // Row 2: vueRoot.unreadCount === 0 should NOT short-circuit pure red dot
  document.querySelector('#row-pure-dot').__vue__ = { unreadCount: 0, encryptJobId: 'job_pure_dot_2', encryptBossId: 'boss_pure_2' };

  // Row 4: Vue 3 proxy with cyclic self-reference
  const cyclicItem = {
    jobInfo: { encryptJobId: 'job_vue3_cyclic_4' },
    bossInfo: { encryptBossId: 'boss_vue3_cyclic_4' },
  };
  cyclicItem.selfRef = cyclicItem;
  document.querySelector('#row-vue3-cyclic').__vueParentComponent = {
    proxy: { item: cyclicItem, unreadCount: 0 }
  };

  // Virtual-scroll full Vue 3 list on host container: overlaps Row 1 + adds off-screen Row 5 below the fold
  document.querySelector('#vue-list-root').__vueParentComponent = {
    proxy: {
      friendList: [
        {
          name: '陈女士',
          brandName: '红点数显科技',
          jobName: '资深 Agent 工程师',
          lastMsg: '旧缓存消息',
          unreadCount: 0,
          encryptJobId: 'job_dom_1',
          encryptBossId: 'boss_dom_1',
        },
        {
          name: '吴经理',
          brandName: '折叠区外科技',
          jobName: '高级 Python 后端',
          lastMsg: '抱歉，您的简历虽优秀，但与我们当前岗位需求不太匹配',
          unreadMsgCount: 2,
          encryptJobId: 'job_offscreen_5',
          encryptBossId: 'boss_offscreen_5',
          timeText: '昨天',
        }
      ]
    }
  };
</script>
"""


@pytest.mark.slow
def test_e2e_stage3b_bosshunter_selectors_red_dot_no_shortcircuit_vue3_and_virtual_scroll(
    local_cdp, tmp_path: Path
) -> None:
    pages = tmp_path / "stage3b_e2e_pages"
    pages.mkdir()
    (pages / "chat.html").write_text(_STAGE3B_E2E_HTML, encoding="utf-8")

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
        assert set(by_company.keys()) == {
            "红点数显科技",
            "纯红点智算",
            "己方送达公司",
            "蓝海AI",
            "折叠区外科技",
        }

        # Row 1: DOM unread "4" NOT short-circuited by vueRoot.unreadCount===0; Vue complements job_title
        r1 = by_company["红点数显科技"]
        assert r1["hr_name"] == "陈女士"
        assert r1["job_title"] == "资深 Agent 工程师"
        assert r1["latest_message"] == "您好，明天下午方便面试吗？"
        assert r1["unread_count"] == 4
        assert r1["has_unread"] is True
        assert r1["encrypt_job_id"] == "job_dom_1"
        assert r1["encrypt_boss_id"] == "boss_dom_1"

        # Row 2: Pure red dot detected despite vueRoot.unreadCount===0 + .status-read detected
        r2 = by_company["纯红点智算"]
        assert r2["has_own_status_badge"] is True
        assert r2["unread_count"] == 1
        assert r2["has_unread"] is True
        assert r2["encrypt_job_id"] == "job_pure_dot_2"
        assert r2["encrypt_boss_id"] == "boss_pure_2"
        assert is_genuine_hr_reply(r2, []) is True
        msg2, is_ph2 = _format_display_message(r2, [])
        assert msg2 == UNREAD_FALLBACK_PLACEHOLDER
        assert is_ph2 is True

        # Row 3: .message-status.status-delivery detected, hidden/opacity:0/"0" badges ignored -> NOT genuine HR reply
        r3 = by_company["己方送达公司"]
        assert r3["has_own_status_badge"] is True
        assert r3["unread_count"] == 0
        assert r3["has_unread"] is False
        assert is_genuine_hr_reply(r3, []) is False

        # Row 4: Vue 3 cyclic reference handled safely + "99+" badge parsed
        r4 = by_company["蓝海AI"]
        assert r4["unread_count"] == 99
        assert r4["has_unread"] is True
        assert r4["encrypt_job_id"] == "job_vue3_cyclic_4"
        assert r4["encrypt_boss_id"] == "boss_vue3_cyclic_4"

        # Row 5: Off-screen below virtual scroll fold extracted from Vue 3 list & merged cleanly
        r5 = by_company["折叠区外科技"]
        assert r5["hr_name"] == "吴经理"
        assert r5["job_title"] == "高级 Python 后端"
        assert r5["unread_count"] == 2
        assert r5["has_unread"] is True
        assert r5["encrypt_job_id"] == "job_offscreen_5"
        assert r5["encrypt_boss_id"] == "boss_offscreen_5"
        assert is_high_confidence_rejection(r5["latest_message"]) is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
