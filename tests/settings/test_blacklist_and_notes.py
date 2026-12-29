from __future__ import annotations

import hashlib
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.collection.filters import prefilter
from backend.collection.repository import CollectionRepository, canonical_json, now_text, sha256_text
from backend.db import connect, initialize_database, transaction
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
from backend.settings.workspace_prefs import (
    CompanyBlacklistStore,
    JobNotesStore,
    matching_blacklisted_company,
    normalize_company_keyword,
)
from tests.support.review_fixtures import add_job, facts, preferences


def _seed_review_item(
    repo: ReviewRepository,
    db_path: Path,
    job_id: int,
    *,
    status: str,
    base_score: int = 86,
    finished_at: str = "2026-12-04T10:00:00+08:00",
) -> int:
    created = repo.create_batch(
        mode="fake",
        job_ids=[job_id],
        quantity=None,
        search="",
        auto_generate_greetings=False,
    )
    batch_id = created["id"]
    item_id = repo.claim_batch(batch_id)[0]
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
        result = {
            "schema_version": OUTPUT_SCHEMA_VERSION,
            "decision_type": "full",
            "role_summary": "测试职责",
            "scores": {
                "core_responsibility_match": 40,
                "transferable_capability": 22,
                "hard_requirements_match": 12,
                "tools_industry_match": max(0, base_score - 74),
            },
            "base_score": base_score,
            "primary_reason": "测试匹配",
            "bottom_line_checks": [{"id": "bl-1", "status": "clear", "basis": "测试"}],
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
    repo.finish_batch(batch_id)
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


def test_company_blacklist_store_normalization_dedupe_validation_and_remove(tmp_path: Path) -> None:
    assert normalize_company_keyword("  Acme   Tech ") == "acme tech"
    assert matching_blacklisted_company("深圳 ACME  Tech 有限公司", ["acme tech"]) == "acme tech"
    assert matching_blacklisted_company("正常科技有限公司", ["acme tech"]) is None

    store = CompanyBlacklistStore(tmp_path)
    assert store.list() == {"items": [], "count": 0}
    assert store.keywords() == []

    # Batch paste across newlines, ASCII/Chinese commas and semicolons with duplicate
    res = store.add_entries(
        companies_text="  Alpha  外包 , beta人力，ALPHA 外包; 伽马科技；\nDelta ",
        reason="外包驻场",
    )
    assert res["count"] == 4
    assert res["added_count"] == 4
    assert res["skipped_count"] == 1
    assert [item["company"] for item in res["items"]] == ["Alpha 外包", "beta人力", "伽马科技", "Delta"]
    assert all(item["reason"] == "外包驻场" for item in res["items"])
    assert (tmp_path / "company-blacklist.json").is_file()

    # Duplicate adds skip, and empty reason gets backfilled if new non-empty reason provided
    store.add_entries(company="无理由公司", reason="")
    dup = store.add_entries(company="  无理由公司 ", reason="补填原因")
    assert dup["added_count"] == 0
    assert dup["skipped_count"] == 1
    by_name = {item["company"]: item for item in dup["items"]}
    assert by_name["无理由公司"]["reason"] == "补填原因"

    # Persistence across fresh store instance
    reloaded = CompanyBlacklistStore(tmp_path)
    assert reloaded.list()["count"] == 5

    # Validation errors
    with pytest.raises(ValueError, match="COMPANY_REQUIRED"):
        store.add_entries(companies_text="  , ， ; \n ")
    with pytest.raises(ValueError, match="COMPANY_TOO_LONG"):
        store.add_entries(company="X" * 121)
    with pytest.raises(ValueError, match="REASON_TOO_LONG"):
        store.add_entries(company="合法公司", reason="R" * 201)

    # Remove case-insensitively with whitespace normalization
    removed = store.remove("  alpha   外包 ")
    assert removed["removed"] is True
    assert removed["count"] == 4
    assert "Alpha 外包" not in store.keywords()

    not_found = store.remove("不存在公司")
    assert not_found["removed"] is False
    assert not_found["count"] == 4


def test_job_notes_store_atomic_crud_and_validation(tmp_path: Path) -> None:
    store = JobNotesStore(tmp_path)
    assert store.list_all() == {}
    assert store.get(1) is None

    saved = store.save(42, "  已约周三二面，薪资范围 25-30K  ")
    assert saved is not None
    assert saved["job_id"] == 42
    assert saved["content"] == "已约周三二面，薪资范围 25-30K"
    assert saved["updated_at"]
    assert (tmp_path / "job-notes.json").is_file()

    # Reload from disk
    reloaded = JobNotesStore(tmp_path)
    assert reloaded.get(42) == saved
    assert 42 in reloaded.list_all()

    # Update existing
    updated = store.save(42, "改期到周四下午")
    assert updated is not None and updated["content"] == "改期到周四下午"

    # Empty string clears note
    assert store.save(42, "   \n  ") is None
    assert store.get(42) is None
    assert store.list_all() == {}

    # Delete
    store.save(7, "关注团队规模")
    assert store.delete(7) is True
    assert store.delete(7) is False

    # Validation errors
    with pytest.raises(ValueError, match="INVALID_JOB_ID"):
        store.save(0, "bad")
    with pytest.raises(ValueError, match="NOTE_TOO_LONG"):
        store.save(1, "字" * 2001)


def test_collection_prefilter_and_stage_card_skip_blacklisted_without_detail_quota(tmp_path: Path) -> None:
    db_path = tmp_path / "db" / "job-workbench.sqlite3"
    initialize_database(db_path)
    blacklist = CompanyBlacklistStore(tmp_path)
    blacklist.add_entries(company="黑名单外包")

    search = {
        "filter_version": 2,
        "keywords": ["Python"],
        "cities": ["深圳"],
        "accepted_types": ["full_time"],
        "salary_band": None,
        "experience": [],
        "education": [],
        "company_size": [],
    }
    settings = {
        "max_batches_per_combo": 1,
        "delay_multiplier": 1.0,
        "daily_list_limit": 20,
        "daily_detail_limit": 20,
        "refresh_existing_jobs": False,
        "refresh_encounter_interval": 5,
        "skip_headhunter": False,
        "skip_daily_or_hourly": False,
    }

    # Direct prefilter checks blacklist BEFORE city/type/salary
    ok, reason = prefilter(
        {"company": "深圳黑名单外包科技", "city": "北京", "employment_type": "internship", "salary": "1-2K"},
        search,
        blacklisted_companies=["黑名单外包"],
    )
    assert (ok, reason) == (False, "company_blacklisted")

    repo = CollectionRepository(db_path, blacklist_provider=blacklist.keywords)
    task_id = repo.create_task("local-basic", search, settings)
    batch_id = repo.reserve_batch(task_id, "深圳:Python:1:attempt-1", 20)

    blacklisted_card = {
        "stable_job_id": "fixture-bl-1",
        "title": "Python 工程师",
        "company": "深圳 黑名单外包 有限公司",
        "city": "深圳",
        "salary": "20-30K",
        "employment_type": "full_time",
        "url": "https://www.zhipin.com/job_detail/bl1.html",
    }
    normal_card = {
        "stable_job_id": "fixture-ok-1",
        "title": "Python 工程师",
        "company": "虚构优质科技",
        "city": "深圳",
        "salary": "20-30K",
        "employment_type": "full_time",
        "url": "https://www.zhipin.com/job_detail/ok1.html",
    }

    r_bl = repo.stage_card(batch_id, blacklisted_card, search)
    r_ok = repo.stage_card(batch_id, normal_card, search)
    assert r_bl["queue_status"] == "skipped"
    assert r_ok["queue_status"] == "queued"

    due = repo.due_encounters(task_id)
    assert [item["stable_job_id"] for item in due] == ["fixture-ok-1"]

    task = repo.task(task_id)
    assert task["counts"]["filtered"] == 1
    assert task["counts"]["blacklist_filtered"] == 1

    with connect(db_path) as cx:
        row = cx.execute(
            "SELECT e.prefilter_reason, e.queue_status FROM collection_batch_encounters e "
            "JOIN staged_jobs s ON s.id=e.staged_job_id WHERE s.stable_job_id='fixture-bl-1'"
        ).fetchone()
        assert (row["prefilter_reason"], row["queue_status"]) == ("company_blacklisted", "skipped")
        detail_attempts = cx.execute("SELECT count(*) FROM collection_detail_attempts").fetchone()[0]
        assert detail_attempts == 0


def test_screening_board_option2_overview_parity_and_notes_recovery(tmp_path: Path) -> None:
    runtime_root = tmp_path / "rt"
    db_path = runtime_root / "db" / "job-workbench.sqlite3"
    initialize_database(db_path)

    profiles = ProfileRepository(db_path)
    fact_payload = facts()
    profiles.publish_fact(fact_payload, candidate_selection_for_facts(fact_payload), {"kind": "manual"}, None)
    profiles.save_preference(preferences(), None)

    blacklist = CompanyBlacklistStore(runtime_root)
    notes = JobNotesStore(runtime_root)
    review_repo = ReviewRepository(db_path, blacklist_provider=blacklist.keywords, notes_provider=notes.list_all)

    # Create one job for every single one of the 7 board statuses with a target company name, plus an unscreened job
    # AND one visible job from another company to prove non-matching companies remain intact.
    bl_jobs: dict[str, int] = {}
    for idx, status_key in enumerate(BOARD_STATUS_KEYS, start=1):
        jid = add_job(db_path, idx, availability="active")
        with transaction(db_path) as cx:
            cx.execute("UPDATE jobs SET company=? WHERE id=?", ("虚构拉黑目标科技", jid))
        _seed_review_item(
            review_repo,
            db_path,
            jid,
            status="early_exit" if status_key == "early_exit" else "success",
            base_score=88,
            finished_at=f"2026-12-04T10:0{idx}:00+08:00",
        )
        if status_key != "early_exit":
            _set_followup_status(db_path, jid, status_key)
        bl_jobs[status_key] = jid

    unscreened_bl = add_job(db_path, 20, availability="active")
    with transaction(db_path) as cx:
        cx.execute("UPDATE jobs SET company=? WHERE id=?", ("虚构拉黑目标科技", unscreened_bl))

    visible_job = add_job(db_path, 30, availability="active")
    with transaction(db_path) as cx:
        cx.execute("UPDATE jobs SET company=? WHERE id=?", ("虚构保留科技", visible_job))
    _seed_review_item(review_repo, db_path, visible_job, status="success", base_score=90, finished_at="2026-12-04T11:00:00+08:00")

    unscreened_ok = add_job(db_path, 31, availability="active")
    with transaction(db_path) as cx:
        cx.execute("UPDATE jobs SET company=? WHERE id=?", ("虚构保留科技", unscreened_ok))

    # Add a note to visible_job and verify note attachment + non-searchable note text
    saved_note = notes.save(visible_job, "特殊加密备忘录XYZ987")
    assert saved_note is not None
    board_before = review_repo.board(search="", sort="score", page=1, page_size=50, status="pending_contact")
    visible_card = next(item for item in board_before["items"] if item["job_id"] == visible_job)
    assert visible_card["note"] == saved_note
    # Search must NOT match note content
    assert review_repo.board(search="XYZ987", sort="score", page=1, page_size=50, status="pending_contact")["total"] == 0

    # Setup overview dependencies + HR replies (one blacklisted company, one visible company)
    key_store = KeyStore(runtime_root / "secrets", tmp_path, tmp_path, acl_setter=lambda: None)
    chrome_cdp_store = ChromeCdpStore(runtime_root, "", tmp_path)
    sending_policy_store = SendingPolicyStore(runtime_root)
    monitor_policy_store = ChatMonitorPolicyStore(runtime_root)
    monitor_state_store = ChatMonitorStateStore(runtime_root)
    state = monitor_state_store.read()
    state["replies_by_job"] = {
        str(bl_jobs["communicating"]): {
            "job_id": bl_jobs["communicating"],
            "company": "虚构拉黑目标科技",
            "title": "拉黑岗",
            "hr_name": "HR黑",
            "latest_message": "你好",
            "unread_count": 1,
            "time_text": "10:15",
            "detected_at": "2026-12-04T10:15:00+08:00",
            "chat_url": "https://www.zhipin.com/web/geek/chat?id=1",
        },
        str(visible_job): {
            "job_id": visible_job,
            "company": "虚构保留科技",
            "title": "保留岗",
            "hr_name": "HR白",
            "latest_message": "欢迎聊聊",
            "unread_count": 1,
            "time_text": "10:20",
            "detected_at": "2026-12-04T10:20:00+08:00",
            "chat_url": "https://www.zhipin.com/web/geek/chat?id=30",
        },
    }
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

    # Before blacklisting: both unscreened jobs are candidates
    cand_before = [c["job_id"] for c in review_repo.candidate_jobs(limit=50, unscreened_only=True)]
    assert set(cand_before) == {unscreened_bl, unscreened_ok}

    # Add blacklist keyword (substring match!)
    blacklist.add_entries(company="拉黑目标")

    # 1. Screening candidates exclude blacklisted job even with limit=1
    cand_after = [c["job_id"] for c in review_repo.candidate_jobs(limit=1, unscreened_only=True)]
    assert cand_after == [unscreened_ok]

    # 2. Board hides blacklisted company across ALL 7 statuses (Option 2)
    db_before_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()
    summary = build_overview_summary(
        db_path=db_path,
        key_store=key_store,
        chrome_cdp_store=chrome_cdp_store,
        sending_policy_store=sending_policy_store,
        chat_monitor_service=monitor_service,
        adapter_mode="fixture",
        company_blacklist_store=blacklist,
    )
    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == db_before_sha

    for status_key in BOARD_STATUS_KEYS:
        page = review_repo.board(search="", sort="score", page=1, page_size=50, status=status_key)
        expected = 1 if status_key == "pending_contact" else 0
        assert page["total"] == expected
        assert summary["funnel"]["status_counts"][status_key] == page["total"]

    assert summary["funnel"]["active_jobs"] == 2  # visible_job + unscreened_ok
    assert summary["funnel"]["screened_jobs"] == 1
    assert summary["funnel"]["passed_jobs"] == 1
    assert summary["funnel"]["early_exit_jobs"] == 0
    assert [r["job_id"] for r in summary["recent_hr_replies"]] == [visible_job]

    # 3. Removing from blacklist restores ALL 7 statuses, screening candidates, and overview counts intact
    blacklist.remove("拉黑目标")
    assert set(c["job_id"] for c in review_repo.candidate_jobs(limit=50, unscreened_only=True)) == {
        unscreened_bl,
        unscreened_ok,
    }
    restored = build_overview_summary(
        db_path=db_path,
        key_store=key_store,
        chrome_cdp_store=chrome_cdp_store,
        sending_policy_store=sending_policy_store,
        chat_monitor_service=monitor_service,
        adapter_mode="fixture",
        company_blacklist_store=blacklist,
    )
    for status_key in BOARD_STATUS_KEYS:
        page = review_repo.board(search="", sort="score", page=1, page_size=50, status=status_key)
        expected = 2 if status_key == "pending_contact" else 1
        assert page["total"] == expected
        assert restored["funnel"]["status_counts"][status_key] == page["total"]
    assert restored["funnel"]["active_jobs"] == len(BOARD_STATUS_KEYS) + 3
    assert restored["funnel"]["screened_jobs"] == len(BOARD_STATUS_KEYS) + 1
    assert len(restored["recent_hr_replies"]) == 2


def test_settings_blacklist_and_notes_api_routes_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runtime_root = tmp_path / "api-rt"
    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(tmp_path))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(runtime_root))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "fixture")

    with TestClient(app) as client:
        token = client.get("/api/session").json()["session_token"]
        headers = {"X-Session-Token": token, "Content-Type": "application/json"}

        # Company Blacklist CRUD
        assert client.get("/api/settings/company-blacklist").json() == {"items": [], "count": 0}

        # Missing session token rejected
        unauth = client.post(
            "/api/settings/company-blacklist",
            headers={"Content-Type": "application/json"},
            json={"company": "未授权公司"},
        )
        assert unauth.status_code == 403

        # Empty input rejected with 422
        empty_res = client.post(
            "/api/settings/company-blacklist",
            headers=headers,
            json={"companies_text": "   "},
        )
        assert empty_res.status_code == 422
        assert empty_res.json()["error"]["code"] == "COMPANY_REQUIRED"

        # Add batch
        added = client.post(
            "/api/settings/company-blacklist",
            headers=headers,
            json={"companies_text": "XX外包\nYY人力", "reason": "不考虑外包"},
        )
        assert added.status_code == 200
        body = added.json()
        assert body["count"] == 2
        assert body["added_count"] == 2
        assert body["skipped_count"] == 0

        # Remove via DELETE
        removed = client.request(
            "DELETE",
            "/api/settings/company-blacklist",
            params={"company": "XX外包"},
            headers=headers,
            content="{}",
        )
        assert removed.status_code == 200
        assert removed.json()["removed"] is True
        assert removed.json()["count"] == 1

        # Job Notes CRUD
        assert client.get("/api/settings/job-notes").json() == {"notes": {}}

        saved = client.put(
            "/api/settings/job-notes/15",
            headers=headers,
            json={"content": "周四 14:00 一面"},
        )
        assert saved.status_code == 200
        assert saved.json()["job_id"] == 15
        assert saved.json()["note"]["content"] == "周四 14:00 一面"

        listed = client.get("/api/settings/job-notes").json()
        assert listed["notes"]["15"]["content"] == "周四 14:00 一面"

        # Invalid job_id -> 422
        bad_id = client.put(
            "/api/settings/job-notes/0",
            headers=headers,
            json={"content": "测试"},
        )
        assert bad_id.status_code == 422
        assert bad_id.json()["error"]["code"] == "INVALID_JOB_ID"

        # Empty string clears note
        cleared = client.put(
            "/api/settings/job-notes/15",
            headers=headers,
            json={"content": "   "},
        )
        assert cleared.status_code == 200
        assert cleared.json() == {"job_id": 15, "note": None}

        # Save again then DELETE
        client.put("/api/settings/job-notes/15", headers=headers, json={"content": "二面通过"})
        deleted = client.request("DELETE", "/api/settings/job-notes/15", headers=headers, content="{}")
        assert deleted.status_code == 200
        assert deleted.json() == {"job_id": 15, "note": None, "removed": True}
        assert client.get("/api/settings/job-notes").json() == {"notes": {}}
