from __future__ import annotations

import hashlib
import json
import threading
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.collection.repository import SHANGHAI, canonical_json, now_text, sha256_text
from backend.db import initialize_database, transaction
from backend.monitoring.boss_chat_scanner import DisabledChatScanner
from backend.monitoring.service import ChatMonitorService
from backend.monitoring.store import ChatMonitorPolicyStore, ChatMonitorStateStore
from backend.overview.service import BOARD_STATUS_KEYS, MODEL_USAGE_PRICING_REFERENCE, build_overview_summary
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import candidate_selection_for_facts
from backend.reviews.prompts import OUTPUT_SCHEMA_VERSION
from backend.reviews.repository import ReviewRepository
from backend.sending.repository import SendRepository
from backend.settings.connectivity import ChromeCdpStore, SendingPolicyStore
from backend.settings.key_store import KeyStore
from backend.usage_ledger import ModelUsageRepository
from tests.support.review_fixtures import add_job, facts, preferences


def _seed_review_item(
    repo: ReviewRepository,
    db_path: Path,
    job_id: int,
    *,
    status: str,
    base_score: int = 84,
    finished_at: str = "2026-12-04T10:00:00+08:00",
    batch_suffix: str = "1",
    bottom_line_hit: bool = False,
) -> int:
    batch_id = f"review-test-{batch_suffix}"
    policy = repo.current_policy()
    created = repo.create_batch(
        mode="fake",
        job_ids=[job_id],
        quantity=None,
        search="",
        auto_generate_greetings=False,
    )
    actual_batch_id = created["id"]
    item_ids = repo.claim_batch(actual_batch_id)
    item_id = item_ids[0]
    repo.claim_item(item_id)
    if status == "early_exit":
        result = {
            "schema_version": OUTPUT_SCHEMA_VERSION,
            "decision_type": "early_exit",
            "early_exit_type": "non_target_direction",
            "early_exit_reason": "测试早退",
            "base_score": None,
        }
        repo.complete_early_exit(
            item_id,
            result,
            invocation_count=1,
            correction_count=0,
            output_sha256=sha256_text(canonical_json(result)),
        )
    else:
        bottom_checks = [{"id": "bl-1", "status": "hit" if bottom_line_hit else "clear", "basis": "测试"}]
        result = {
            "schema_version": OUTPUT_SCHEMA_VERSION,
            "decision_type": "full",
            "role_summary": f"职责 {batch_id}",
            "scores": {
                "core_responsibility_match": max(0, min(45, base_score // 2)),
                "transferable_capability": 20,
                "hard_requirements_match": 12,
                "tools_industry_match": max(0, base_score - (base_score // 2) - 32),
            },
            "base_score": base_score,
            "primary_reason": "测试原因",
            "bottom_line_checks": bottom_checks,
            "bonus_checks": [],
            "benefits": {
                "work_schedule": {"category": "double_day_off", "basis": "双休"},
                "social_insurance_housing_fund": {"category": "full", "basis": "五险一金"},
            },
        }
        repo.complete_success(
            item_id,
            result,
            invocation_count=1,
            correction_count=0,
            output_sha256=sha256_text(canonical_json(result)),
        )
    with transaction(db_path) as cx:
        cx.execute("UPDATE review_items SET finished_at=? WHERE id=?", (finished_at, item_id))
    repo.finish_batch(actual_batch_id)
    return item_id


def _set_followup_status(db_path: Path, job_id: int, status: str) -> None:
    if status == "pending_contact":
        return
    with transaction(db_path) as cx:
        cx.execute(
            "INSERT INTO job_followup_status_versions(job_id, status, previous_status, source, note, created_at) "
            "VALUES(?, ?, 'pending_contact', 'manual', '', ?)",
            (job_id, status, now_text()),
        )


def test_overview_summary_empty_db_is_safe_and_readonly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runtime_root = tmp_path / "empty-rt"
    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(tmp_path))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(runtime_root))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "disabled")
    monkeypatch.delenv("JOB_WORKBENCH_BOSS_CDP_URL", raising=False)

    def _forbid_network(*_args, **_kwargs):
        raise AssertionError("overview summary must not issue external HTTP requests")

    monkeypatch.setattr(urllib.request, "urlopen", _forbid_network)

    with TestClient(app) as client:
        db_path = app.state.runtime_config.database_path
        before_bytes = db_path.read_bytes()
        before_sha = hashlib.sha256(before_bytes).hexdigest()

        res = client.get("/api/overview/summary")
        assert res.status_code == 200
        data = res.json()

        after_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()
        assert after_sha == before_sha

        assert set(data.keys()) == {
            "readiness",
            "funnel",
            "boss_activity",
            "sending_window",
            "recent_hr_replies",
            "monitor_summary",
            "model_usage",
        }
        expected_empty_bucket = {
            "call_count": 0,
            "success_count": 0,
            "failed_count": 0,
            "prompt_tokens": 0,
            "prompt_cache_hit_tokens": 0,
            "prompt_cache_miss_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "reasoning_tokens": 0,
            "by_stage": {},
            "by_model": {},
            "cache_hit_rate": 0.0,
            "estimated_cost_cny": 0.0,
            "estimated_saved_cny": 0.0,
        }
        assert data["model_usage"] == {
            "all_time": expected_empty_bucket,
            "last_7_days": expected_empty_bucket,
            "pricing_reference": dict(MODEL_USAGE_PRICING_REFERENCE),
        }
        assert data["readiness"] == {
            "facts_saved": False,
            "preferences_saved": False,
            "selection_saved": False,
            "profile_ready": False,
            "api_key_configured": False,
            "chrome_cdp_url": "http://127.0.0.1:9223",
            "adapter_mode": "disabled",
            "boss_connector_enabled": False,
            "workspace_mode_source": "default_pure",
            "sandbox_active": False,
        }
        assert data["funnel"] == {
            "active_jobs": 0,
            "screened_jobs": 0,
            "passed_jobs": 0,
            "early_exit_jobs": 0,
            "contacted_jobs": 0,
            "replied_jobs": 0,
            "pass_rate": 0.0,
            "reply_rate": 0.0,
            "threshold": 65,
            "status_counts": {key: 0 for key in BOARD_STATUS_KEYS},
        }
        assert data["boss_activity"]["sent_today"] == 0
        assert data["boss_activity"]["list_used"] == 0
        assert data["recent_hr_replies"] == []
        assert data["monitor_summary"]["scans_today"] == 0
        assert data["monitor_summary"]["auto_enabled"] is False
        assert data["sending_window"]["window_enabled"] is True


def test_overview_summary_matches_board_counts_and_enriches_replies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runtime_root = tmp_path / "pop-rt"
    db_path = runtime_root / "db" / "job-workbench.sqlite3"
    initialize_database(db_path)

    profiles = ProfileRepository(db_path)
    fact_payload = facts()
    published_fact, published_selection = profiles.publish_fact(
        fact_payload,
        candidate_selection_for_facts(fact_payload),
        {"kind": "manual"},
        None,
    )
    profiles.save_preference(preferences(), None)

    review_repo = ReviewRepository(db_path)
    # 1: pending_contact eligible active (with an earlier early_exit overridden by later success)
    job_pending_ok = add_job(db_path, 1, availability="active")
    _seed_review_item(review_repo, db_path, job_pending_ok, status="early_exit", finished_at="2026-12-04T09:00:00+08:00", batch_suffix="1a")
    _seed_review_item(review_repo, db_path, job_pending_ok, status="success", base_score=86, finished_at="2026-12-04T09:30:00+08:00", batch_suffix="1b")

    # 2: pending_contact below threshold (ineligible -> screened, NOT passed, NOT pending_contact)
    job_below_threshold = add_job(db_path, 2, availability="active")
    _seed_review_item(review_repo, db_path, job_below_threshold, status="success", base_score=60, finished_at="2026-12-04T09:40:00+08:00", batch_suffix="2")

    # 3: pending_contact paused job (eligible -> screened + passed, NOT active_jobs, NOT pending_contact)
    job_paused = add_job(db_path, 3, availability="active")
    _seed_review_item(review_repo, db_path, job_paused, status="success", base_score=88, finished_at="2026-12-04T09:50:00+08:00", batch_suffix="3")
    with transaction(db_path) as cx:
        cx.execute("UPDATE jobs SET availability='paused' WHERE id=?", (job_paused,))

    # 4: early_exit latest (after earlier success)
    job_early = add_job(db_path, 4, availability="active")
    _seed_review_item(review_repo, db_path, job_early, status="success", base_score=85, finished_at="2026-12-04T09:00:00+08:00", batch_suffix="4a")
    _seed_review_item(review_repo, db_path, job_early, status="early_exit", finished_at="2026-12-04T10:00:00+08:00", batch_suffix="4b")

    # 5: awaiting_reply
    job_awaiting = add_job(db_path, 5, availability="active")
    _seed_review_item(review_repo, db_path, job_awaiting, status="success", base_score=82, finished_at="2026-12-04T10:10:00+08:00", batch_suffix="5")
    _set_followup_status(db_path, job_awaiting, "awaiting_reply")

    # 6: communicating
    job_comm = add_job(db_path, 6, availability="active")
    _seed_review_item(review_repo, db_path, job_comm, status="success", base_score=90, finished_at="2026-12-04T10:20:00+08:00", batch_suffix="6")
    _set_followup_status(db_path, job_comm, "communicating")

    # 7: interviewable
    job_interview = add_job(db_path, 7, availability="active")
    _seed_review_item(review_repo, db_path, job_interview, status="success", base_score=92, finished_at="2026-12-04T10:30:00+08:00", batch_suffix="7")
    _set_followup_status(db_path, job_interview, "interviewable")

    # 7b: offer
    job_offer = add_job(db_path, 11, availability="active")
    _seed_review_item(review_repo, db_path, job_offer, status="success", base_score=93, finished_at="2026-12-04T10:35:00+08:00", batch_suffix="11")
    _set_followup_status(db_path, job_offer, "offer")

    # 8: rejected
    job_rejected = add_job(db_path, 8, availability="active")
    _seed_review_item(review_repo, db_path, job_rejected, status="success", base_score=80, finished_at="2026-12-04T10:40:00+08:00", batch_suffix="8")
    _set_followup_status(db_path, job_rejected, "rejected")

    # 9: hidden
    job_hidden = add_job(db_path, 9, availability="active")
    _seed_review_item(review_repo, db_path, job_hidden, status="success", base_score=80, finished_at="2026-12-04T10:50:00+08:00", batch_suffix="9")
    _set_followup_status(db_path, job_hidden, "hidden")

    # 10: unscreened active job
    add_job(db_path, 10, availability="active")

    key_store = KeyStore(runtime_root / "secrets", tmp_path, tmp_path, acl_setter=lambda: None)
    key_store.save("sk-overview-test-9999")
    chrome_cdp_store = ChromeCdpStore(runtime_root, "", tmp_path)
    sending_policy_store = SendingPolicyStore(runtime_root)
    monitor_policy_store = ChatMonitorPolicyStore(runtime_root)
    monitor_state_store = ChatMonitorStateStore(runtime_root)

    # Seed 7 HR replies so we verify max-6 truncation & detected_at descending sort & board_status enrichment
    state = monitor_state_store.read()
    replies_by_job = {}
    for idx, jid in enumerate([job_awaiting, job_comm, job_interview, job_rejected, job_hidden, job_pending_ok, job_below_threshold], start=1):
        replies_by_job[str(jid)] = {
            "job_id": jid,
            "company": f"虚构公司{idx}",
            "title": f"岗位{idx}",
            "hr_name": f"HR{idx}",
            "latest_message": f"消息{idx}",
            "unread_count": idx % 2,
            "time_text": f"10:0{idx}",
            "detected_at": f"2026-12-04T11:0{idx}:00+08:00",
            "chat_url": f"https://www.zhipin.com/web/geek/chat?id={jid}",
        }
    state["replies_by_job"] = replies_by_job
    state["scans_today"] = 3
    state["last_scan_at"] = "2026-12-04T11:10:00+08:00"
    monitor_state_store.save(state)

    monitor_service = ChatMonitorService(
        db_path,
        monitor_policy_store,
        monitor_state_store,
        DisabledChatScanner(),
        SendRepository(db_path),
        threading.Lock(),
        sending_policy_store=sending_policy_store,
        adapter_mode="fixture",
    )

    before_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()
    summary = build_overview_summary(
        db_path=db_path,
        key_store=key_store,
        chrome_cdp_store=chrome_cdp_store,
        sending_policy_store=sending_policy_store,
        chat_monitor_service=monitor_service,
        adapter_mode="fixture",
    )
    after_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()
    assert after_sha == before_sha

    assert summary["readiness"] == {
        "facts_saved": True,
        "preferences_saved": True,
        "selection_saved": False,
        "profile_ready": False,
        "api_key_configured": True,
        "chrome_cdp_url": "http://127.0.0.1:9223",
        "adapter_mode": "fixture",
        "boss_connector_enabled": True,
        "workspace_mode_source": "auto_detected",
        "sandbox_active": False,
    }

    confirmed_selection = candidate_selection_for_facts(fact_payload).model_copy(
        update={"display_counts_confirmed": True}
    )
    profiles.save_selection(confirmed_selection, published_fact["id"], published_selection["id"])

    before_sha_confirmed = hashlib.sha256(db_path.read_bytes()).hexdigest()
    summary_confirmed = build_overview_summary(
        db_path=db_path,
        key_store=key_store,
        chrome_cdp_store=chrome_cdp_store,
        sending_policy_store=sending_policy_store,
        chat_monitor_service=monitor_service,
        adapter_mode="fixture",
    )
    after_sha_confirmed = hashlib.sha256(db_path.read_bytes()).hexdigest()
    assert after_sha_confirmed == before_sha_confirmed
    assert summary_confirmed["readiness"]["selection_saved"] is True
    assert summary_confirmed["readiness"]["profile_ready"] is True

    funnel = summary["funnel"]
    assert funnel["active_jobs"] == 10
    assert funnel["screened_jobs"] == 10
    assert funnel["passed_jobs"] == 8
    assert funnel["early_exit_jobs"] == 1
    assert funnel["contacted_jobs"] == 5
    assert funnel["replied_jobs"] == 3
    assert funnel["status_counts"]["offer"] == 1
    assert funnel["pass_rate"] == round(8 / 10, 4)
    assert funnel["reply_rate"] == round(3 / 5, 4)
    assert funnel["threshold"] == 65

    # Exact parity with ReviewRepository.board() for every single BoardStatus
    for status_key in BOARD_STATUS_KEYS:
        board_total = review_repo.board(search="", sort="score", page=1, page_size=50, status=status_key)["total"]
        assert funnel["status_counts"][status_key] == board_total

    replies = summary["recent_hr_replies"]
    assert len(replies) == 6
    assert [r["detected_at"] for r in replies] == sorted([r["detected_at"] for r in replies], reverse=True)
    # Top item is job_below_threshold (idx 7), second is job_pending_ok (idx 6), then hidden (5), rejected (4), interviewable (3), communicating (2)
    by_job = {r["job_id"]: r for r in replies}
    assert by_job[job_comm]["board_status"] == "communicating"
    assert by_job[job_interview]["board_status"] == "interviewable"
    assert by_job[job_rejected]["board_status"] == "rejected"
    assert by_job[job_hidden]["board_status"] == "hidden"

    assert summary["monitor_summary"] == {
        "auto_enabled": False,
        "interval_minutes": 15,
        "scans_today": 3,
        "daily_scan_limit": 40,
        "last_scan_at": "2026-12-04T11:10:00+08:00",
        "safety_alert": "",
    }


def test_overview_summary_model_usage_aggregates_all_time_and_last_7_days_readonly(tmp_path: Path) -> None:
    runtime_root = tmp_path / "usage-rt"
    db_path = runtime_root / "db" / "job-workbench.sqlite3"
    initialize_database(db_path)

    usage_repo = ModelUsageRepository(db_path)
    today = datetime.now(SHANGHAI).replace(hour=12, minute=0, second=0, microsecond=0)
    three_days_ago = today - timedelta(days=3)
    ten_days_ago = today - timedelta(days=10)

    usage_repo.record_model_call(
        {
            "stage": "review",
            "response_model": "deepseek-chat",
            "outcome": "success",
            "prompt_tokens": 100_000,
            "prompt_cache_hit_tokens": 80_000,
            "prompt_cache_miss_tokens": 20_000,
            "completion_tokens": 10_000,
            "total_tokens": 110_000,
            "reasoning_tokens": 0,
        },
        now=today,
    )
    usage_repo.record_model_call(
        {
            "stage": "material",
            "response_model": "deepseek-reasoner",
            "outcome": "failed",
            "prompt_tokens": 50_000,
            "prompt_cache_hit_tokens": 0,
            "prompt_cache_miss_tokens": 50_000,
            "completion_tokens": 5_000,
            "total_tokens": 55_000,
            "reasoning_tokens": 2_000,
        },
        now=three_days_ago,
    )
    usage_repo.record_model_call(
        {
            "stage": "review",
            "response_model": "deepseek-chat",
            "outcome": "success",
            "prompt_tokens": 200_000,
            "prompt_cache_hit_tokens": 100_000,
            "prompt_cache_miss_tokens": 100_000,
            "completion_tokens": 20_000,
            "total_tokens": 220_000,
            "reasoning_tokens": 0,
        },
        now=ten_days_ago,
    )

    key_store = KeyStore(runtime_root / "secrets", tmp_path, tmp_path, acl_setter=lambda: None)
    chrome_cdp_store = ChromeCdpStore(runtime_root, "", tmp_path)
    sending_policy_store = SendingPolicyStore(runtime_root)
    monitor_service = ChatMonitorService(
        db_path,
        ChatMonitorPolicyStore(runtime_root),
        ChatMonitorStateStore(runtime_root),
        DisabledChatScanner(),
        SendRepository(db_path),
        threading.Lock(),
        sending_policy_store=sending_policy_store,
        adapter_mode="disabled",
    )

    before_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()
    summary = build_overview_summary(
        db_path=db_path,
        key_store=key_store,
        chrome_cdp_store=chrome_cdp_store,
        sending_policy_store=sending_policy_store,
        chat_monitor_service=monitor_service,
        adapter_mode="disabled",
        usage_repository=usage_repo,
    )
    after_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()
    assert after_sha == before_sha

    usage = summary["model_usage"]
    assert usage["pricing_reference"] == MODEL_USAGE_PRICING_REFERENCE
    assert (
        usage["pricing_reference"]["note"]
        == "按常见 DeepSeek 参考单价估算（缓存命中 ¥0.2/百万、未命中输入 ¥2/百万、输出 ¥3/百万），未计入空闲时段折扣及不同模型/服务商差价，实际费用请以所用模型服务商账单为准。"
    )

    last_7 = usage["last_7_days"]
    assert last_7["call_count"] == 2
    assert last_7["success_count"] == 1
    assert last_7["failed_count"] == 1
    assert last_7["prompt_tokens"] == 150_000
    assert last_7["prompt_cache_hit_tokens"] == 80_000
    assert last_7["prompt_cache_miss_tokens"] == 70_000
    assert last_7["completion_tokens"] == 15_000
    assert last_7["total_tokens"] == 165_000
    assert last_7["reasoning_tokens"] == 2_000
    assert last_7["cache_hit_rate"] == round(80_000 / 150_000, 4)
    assert last_7["estimated_cost_cny"] == 0.201
    assert last_7["estimated_saved_cny"] == 0.144
    assert set(last_7["by_stage"].keys()) == {"material", "review"}
    assert set(last_7["by_model"].keys()) == {"deepseek-chat", "deepseek-reasoner"}
    assert last_7["by_stage"]["review"]["call_count"] == 1
    assert last_7["by_model"]["deepseek-chat"]["total_tokens"] == 110_000

    all_time = usage["all_time"]
    assert all_time["call_count"] == 3
    assert all_time["success_count"] == 2
    assert all_time["failed_count"] == 1
    assert all_time["prompt_tokens"] == 350_000
    assert all_time["prompt_cache_hit_tokens"] == 180_000
    assert all_time["prompt_cache_miss_tokens"] == 170_000
    assert all_time["completion_tokens"] == 35_000
    assert all_time["total_tokens"] == 385_000
    assert all_time["reasoning_tokens"] == 2_000
    assert all_time["cache_hit_rate"] == round(180_000 / 350_000, 4)
    assert all_time["estimated_cost_cny"] == 0.481
    assert all_time["estimated_saved_cny"] == 0.324
    assert all_time["by_stage"]["review"]["call_count"] == 2
    assert all_time["by_model"]["deepseek-chat"]["total_tokens"] == 330_000

    # Also verify effective_miss fallback when prompt_cache_miss_tokens is 0
    fb_root = tmp_path / "usage-fallback-rt"
    fb_db = fb_root / "db" / "job-workbench.sqlite3"
    initialize_database(fb_db)
    fb_repo = ModelUsageRepository(fb_db)
    fb_repo.record_model_call(
        {
            "stage": "review",
            "response_model": "deepseek-chat",
            "outcome": "success",
            "prompt_tokens": 100_000,
            "prompt_cache_hit_tokens": 40_000,
            "prompt_cache_miss_tokens": 0,
            "completion_tokens": 10_000,
            "total_tokens": 110_000,
            "reasoning_tokens": 0,
        },
        now=today,
    )
    fb_before_sha = hashlib.sha256(fb_db.read_bytes()).hexdigest()
    fb_summary = build_overview_summary(
        db_path=fb_db,
        key_store=KeyStore(fb_root / "secrets", tmp_path, tmp_path, acl_setter=lambda: None),
        chrome_cdp_store=ChromeCdpStore(fb_root, "", tmp_path),
        sending_policy_store=SendingPolicyStore(fb_root),
        chat_monitor_service=ChatMonitorService(
            fb_db,
            ChatMonitorPolicyStore(fb_root),
            ChatMonitorStateStore(fb_root),
            DisabledChatScanner(),
            SendRepository(fb_db),
            threading.Lock(),
            sending_policy_store=SendingPolicyStore(fb_root),
            adapter_mode="disabled",
        ),
        adapter_mode="disabled",
        usage_repository=fb_repo,
    )
    assert hashlib.sha256(fb_db.read_bytes()).hexdigest() == fb_before_sha
    # effective_miss = 100_000 - 40_000 = 60_000
    # cost = (40_000*0.2 + 60_000*2.0 + 10_000*3.0) / 1e6 = 0.158
    # saved = (40_000*1.8) / 1e6 = 0.072
    assert fb_summary["model_usage"]["all_time"]["estimated_cost_cny"] == 0.158
    assert fb_summary["model_usage"]["all_time"]["estimated_saved_cny"] == 0.072
    assert fb_summary["model_usage"]["all_time"]["cache_hit_rate"] == 0.4
