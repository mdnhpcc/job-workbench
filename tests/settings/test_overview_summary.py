from __future__ import annotations

import hashlib
import json
import threading
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.collection.repository import canonical_json, now_text, sha256_text
from backend.db import initialize_database, transaction
from backend.monitoring.boss_chat_scanner import DisabledChatScanner
from backend.monitoring.service import ChatMonitorService
from backend.monitoring.store import ChatMonitorPolicyStore, ChatMonitorStateStore
from backend.overview.service import BOARD_STATUS_KEYS, build_overview_summary
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import candidate_selection_for_facts
from backend.reviews.prompts import OUTPUT_SCHEMA_VERSION
from backend.reviews.repository import ReviewRepository
from backend.sending.repository import SendRepository
from backend.settings.connectivity import ChromeCdpStore, SendingPolicyStore
from backend.settings.key_store import KeyStore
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
        }
        assert data["readiness"] == {
            "facts_saved": False,
            "preferences_saved": False,
            "profile_ready": False,
            "api_key_configured": False,
            "chrome_cdp_url": "http://127.0.0.1:9223",
            "adapter_mode": "disabled",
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
            "threshold": 75,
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
    profiles.publish_fact(fact_payload, candidate_selection_for_facts(fact_payload), {"kind": "manual"}, None)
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
        "profile_ready": True,
        "api_key_configured": True,
        "chrome_cdp_url": "http://127.0.0.1:9223",
        "adapter_mode": "fixture",
    }

    funnel = summary["funnel"]
    assert funnel["active_jobs"] == 9
    assert funnel["screened_jobs"] == 9
    assert funnel["passed_jobs"] == 7
    assert funnel["early_exit_jobs"] == 1
    assert funnel["contacted_jobs"] == 4
    assert funnel["replied_jobs"] == 2
    assert funnel["pass_rate"] == round(7 / 9, 4)
    assert funnel["reply_rate"] == round(2 / 4, 4)
    assert funnel["threshold"] == 75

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
