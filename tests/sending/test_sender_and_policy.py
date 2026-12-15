from __future__ import annotations

import json
import random
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.collection.repository import CollectionRepository, quota_date
from backend.db import connect, initialize_database, transaction
from backend.sending.connector import (
    BeforeActionFailure,
    JobClosedFailure,
    SafetyStop,
    clean_message_text,
    message_matches,
)
from backend.sending.repository import SendRepository
from backend.sending.service import SendPolicyBlocked, SendService
from backend.settings.connectivity import (
    DEFAULT_DAILY_SEND_LIMIT,
    SendingPolicyStore,
    default_sending_policy,
    evaluate_send_window,
    read_boss_activity_today,
    sample_batch_interval,
    sample_browse_dwell,
    validate_sending_policy,
)
from tests.support.sending_fixtures import FakeConnector, FakeRenderer, sending_database


SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")


def _headers(client: TestClient) -> dict[str, str]:
    token = client.get("/api/session").json()["session_token"]
    return {"X-Session-Token": token}


def _collection_search() -> dict:
    return {
        "cities": ["深圳"],
        "keywords": ["Python"],
        "salary_band": None,
        "experience": [],
        "education": [],
        "company_size": [],
        "accepted_types": ["full_time"],
    }


def _collection_card(stable_job_id: str) -> dict:
    return {
        "stable_job_id": stable_job_id,
        "url": f"https://www.zhipin.com/job_detail/{stable_job_id}.html",
        "title": "Python 后端工程师",
        "company": "虚构科技",
        "city": "深圳",
        "salary": "20-30K",
        "employment_type": "full_time",
        "tags": [],
    }


def test_closed_job_never_recollected_even_when_refresh_due(tmp_path: Path) -> None:
    db_path = tmp_path / "collection.sqlite3"
    initialize_database(db_path)
    repo = CollectionRepository(db_path)
    settings = {
        "max_batches_per_combo": 1,
        "delay_multiplier": 1.0,
        "daily_list_limit": 60,
        "daily_detail_limit": 150,
        "refresh_existing_jobs": True,
        "refresh_encounter_interval": 2,
    }
    search = _collection_search()

    with transaction(db_path) as cx:
        cx.execute(
            "INSERT INTO detail_versions_seed_dummy"
        ) if False else None
        # Seed formal jobs: one closed, one active
        for idx, (jid, avail) in enumerate([("boss-closed-1", "closed"), ("boss-active-1", "active")], start=1):
            cx.execute(
                "INSERT INTO staged_jobs(platform, stable_job_id, normalized_url, encounter_count, current_card_json, current_card_sha256, created_at, updated_at) "
                "VALUES('boss', ?, ?, 2, '{}', ?, '2026-12-01T09:00:00+08:00', '2026-12-01T09:00:00+08:00')",
                (jid, f"https://www.zhipin.com/job_detail/{jid}.html", str(idx) * 64),
            )
            cx.execute(
                "INSERT INTO jobs(platform, stable_job_id, normalized_url, title, company, availability, created_at, updated_at) "
                "VALUES('boss', ?, ?, 'Python 后端工程师', '虚构科技', ?, '2026-12-01T09:00:00+08:00', '2026-12-01T09:00:00+08:00')",
                (jid, f"https://www.zhipin.com/job_detail/{jid}.html", avail),
            )

    task_id = repo.create_task("fake", search, settings)
    batch_id = repo.reserve_batch(task_id, "深圳:Python:1:attempt-1", 60)

    # Sequence becomes 3; (3 - 1) % 2 == 0 so refresh IS due for active job, but MUST stay not_due for closed job.
    closed_enc = repo.stage_card(batch_id, _collection_card("boss-closed-1"), search)
    active_enc = repo.stage_card(batch_id, _collection_card("boss-active-1"), search)
    new_enc = repo.stage_card(batch_id, _collection_card("boss-brand-new"), search)

    assert closed_enc["queue_status"] == "not_due"
    assert active_enc["queue_status"] == "queued"
    assert new_enc["queue_status"] == "queued"


def test_sending_policy_validation_store_window_and_sampling(tmp_path: Path) -> None:
    assert DEFAULT_DAILY_SEND_LIMIT == 150
    defaults = default_sending_policy()
    assert defaults == {
        "window_enabled": True,
        "send_windows": [{"start": "09:00", "end": "12:00"}, {"start": "14:00", "end": "18:00"}],
        "browse_min_seconds": 8,
        "browse_max_seconds": 15,
        "interval_min_seconds": 10,
        "interval_mean_seconds": 18,
        "interval_max_seconds": 25,
        "daily_send_limit": 150,
    }

    # Touching windows are valid and automatically sorted
    valid = validate_sending_policy({
        **defaults,
        "send_windows": [{"start": "12:00", "end": "14:00"}, {"start": "09:00", "end": "12:00"}],
    })
    assert valid["send_windows"] == [{"start": "09:00", "end": "12:00"}, {"start": "12:00", "end": "14:00"}]

    invalid_cases = [
        {**defaults, "window_enabled": "yes"},
        {**defaults, "send_windows": []},
        {**defaults, "send_windows": [{"start": f"0{i}:00", "end": f"0{i}:30"} for i in range(5)]},
        {**defaults, "send_windows": [{"start": "9:00", "end": "12:00"}]},
        {**defaults, "send_windows": [{"start": "24:00", "end": "24:30"}]},
        {**defaults, "send_windows": [{"start": "12:00", "end": "12:00"}]},
        {**defaults, "send_windows": [{"start": "09:00", "end": "13:00"}, {"start": "12:00", "end": "15:00"}]},
        {**defaults, "browse_min_seconds": True},
        {**defaults, "browse_min_seconds": 40, "browse_max_seconds": 30},
        {**defaults, "browse_max_seconds": 61},
        {**defaults, "interval_min_seconds": 4},
        {**defaults, "interval_min_seconds": 20, "interval_mean_seconds": 15, "interval_max_seconds": 30},
        {**defaults, "interval_max_seconds": 121},
        {**defaults, "daily_send_limit": 0},
        {**defaults, "daily_send_limit": 201},
    ]
    for bad in invalid_cases:
        with pytest.raises(ValueError, match="INVALID_SENDING_POLICY"):
            validate_sending_policy(bad)

    store = SendingPolicyStore(tmp_path)
    assert store.read() == defaults
    store.path.write_text("{corrupt json", encoding="utf-8")
    assert store.read() == defaults

    saved = store.save({**defaults, "daily_send_limit": 80, "window_enabled": False})
    assert saved["daily_send_limit"] == 80
    assert store.read()["window_enabled"] is False
    assert store.reset() == defaults
    assert not store.path.exists()

    # Window evaluation
    assert evaluate_send_window(defaults, now=datetime(2026, 12, 4, 9, 0))["allowed"] is True
    assert evaluate_send_window(defaults, now=datetime(2026, 12, 4, 11, 59))["allowed"] is True
    mid = evaluate_send_window(defaults, now=datetime(2026, 12, 4, 12, 0))
    assert mid["allowed"] is False and mid["next_window_text"] == "14:00–18:00"
    evening = evaluate_send_window(defaults, now=datetime(2026, 12, 4, 19, 0))
    assert evening["allowed"] is False and evening["next_window_text"] == "明日 09:00–12:00"
    early = evaluate_send_window(defaults, now=datetime(2026, 12, 4, 8, 30))
    assert early["allowed"] is False and early["next_window_text"] == "09:00–12:00"
    assert evaluate_send_window({**defaults, "window_enabled": False}, now=datetime(2026, 12, 4, 23, 0))["allowed"] is True

    # Sampling bounds
    rng = random.Random(42)
    assert sample_browse_dwell({**defaults, "browse_min_seconds": 0, "browse_max_seconds": 0}, rng=rng) == 0.0
    for _ in range(20):
        dwell = sample_browse_dwell(defaults, rng=rng)
        assert 8.0 <= dwell <= 15.0
        interval = sample_batch_interval(defaults, rng=rng)
        assert 10.0 <= interval <= 25.0


def test_clean_message_text_and_message_matches() -> None:
    assert clean_message_text("您好，\u200b请问还在招吗？\ufeff 已读 送达 发送成功 ") == "您好，请问还在招吗？"
    assert clean_message_text("发送中") == ""
    assert message_matches("您好，请问还在招吗？", "您好，请问还在招吗？\u200b已读送达", own=True, failed=False, sending=False)
    assert not message_matches("发送", "发送中", own=True, failed=False, sending=False)
    assert not message_matches("您好", "您好", own=True, failed=True, sending=False)
    assert not message_matches("您好", "您好", own=True, failed=False, sending=True)


def test_job_closed_failure_marks_job_closed_and_continues_batch(tmp_path: Path) -> None:
    path, jobs, items = sending_database(tmp_path, job_count=2)
    for item in items:
        item["send_images"] = False
    repo = SendRepository(path)
    connector = FakeConnector([JobClosedFailure("JOB_CLOSED"), None])
    sender = SendService(repo, FakeRenderer(), connector, threading.Lock())
    sender.approve("batch-closed-1", items)
    results = sender.run_batch("batch-closed-1")

    assert [t["status"] for t in results] == ["failed", "sent"]
    assert results[0]["error_code"] == "JOB_CLOSED"
    assert results[0]["steps"][0]["attempt_count"] == 1  # No retry on JOB_CLOSED!
    assert len(connector.calls) == 2

    with connect(path) as cx:
        avail_0 = cx.execute("SELECT availability FROM jobs WHERE id=?", (jobs[0],)).fetchone()[0]
        avail_1 = cx.execute("SELECT availability FROM jobs WHERE id=?", (jobs[1],)).fetchone()[0]
    assert avail_0 == "closed"
    assert avail_1 == "active"

    summary = repo.batch_summary("batch-closed-1")
    assert summary["total"] == 2
    assert summary["sent"] == 1
    assert summary["failed"] == 1
    assert summary["closed"] == 1


def test_batch_summary_counts_closed_separately_from_actionable_failures(tmp_path: Path) -> None:
    path, _jobs, items = sending_database(tmp_path, job_count=3)
    for item in items:
        item["send_images"] = False
    repo = SendRepository(path)
    connector = FakeConnector([
        JobClosedFailure("JOB_CLOSED"),
        BeforeActionFailure("CHAT_TARGET_MISMATCH"),
        BeforeActionFailure("CHAT_TARGET_MISMATCH"),
        None,
    ])
    sender = SendService(repo, FakeRenderer(), connector, threading.Lock())
    sender.approve("batch-mixed-closed", items)
    results = sender.run_batch("batch-mixed-closed")

    assert [t["status"] for t in results] == ["failed", "failed", "sent"]
    assert results[0]["error_code"] == "JOB_CLOSED"
    assert results[1]["error_code"] == "CHAT_TARGET_MISMATCH"
    summary = repo.batch_summary("batch-mixed-closed")
    assert summary["total"] == 3
    assert summary["sent"] == 1
    assert summary["failed"] == 2
    assert summary["closed"] == 1


def test_production_policy_window_daily_limit_and_gaussian_interval(tmp_path: Path) -> None:
    path, jobs, items = sending_database(tmp_path, job_count=3)
    for item in items:
        item["send_images"] = False
    repo = SendRepository(path)
    store = SendingPolicyStore(tmp_path)
    store.save({
        **default_sending_policy(),
        "window_enabled": True,
        "send_windows": [{"start": "09:00", "end": "12:00"}],
        "interval_min_seconds": 10,
        "interval_mean_seconds": 20,
        "interval_max_seconds": 30,
        "daily_send_limit": 2,
    })
    sleeps: list[float] = []
    connector = FakeConnector()

    # Outside window blocks before touching connector
    outside_sender = SendService(
        repo,
        FakeRenderer(),
        connector,
        threading.Lock(),
        policy_store=store,
        adapter_mode="production",
        clock=lambda: datetime.now(SHANGHAI).replace(hour=13, minute=0, second=0, microsecond=0),
        sleep_fn=sleeps.append,
        rng=random.Random(7),
    )
    outside_sender.approve("batch-prod-1", items)
    with pytest.raises(SendPolicyBlocked) as blocked:
        outside_sender.run_batch("batch-prod-1")
    assert blocked.value.code == "OUTSIDE_SEND_WINDOW"
    assert connector.calls == []

    # Inside window with daily_send_limit=2 sends first 2 with 1 Gaussian sleep, then breaks cleanly before 3rd
    inside_sender = SendService(
        repo,
        FakeRenderer(),
        connector,
        threading.Lock(),
        policy_store=store,
        adapter_mode="production",
        clock=lambda: datetime.now(SHANGHAI).replace(hour=10, minute=0, second=0, microsecond=0),
        sleep_fn=sleeps.append,
        rng=random.Random(7),
    )
    results = inside_sender.run_batch("batch-prod-1")
    assert [t["status"] for t in results] == ["sent", "sent", "pending"]
    assert len(sleeps) == 1
    assert 10.0 <= sleeps[0] <= 30.0

    # Trying to continue remaining task hits DAILY_SEND_LIMIT_REACHED
    with pytest.raises(SendPolicyBlocked) as limit_exc:
        inside_sender.continue_task(results[2]["id"])
    assert limit_exc.value.code == "DAILY_SEND_LIMIT_REACHED"


def test_sending_policy_routes_and_activity_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(tmp_path / "rt"))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "production")
    monkeypatch.delenv("JOB_WORKBENCH_BOSS_CDP_URL", raising=False)

    with TestClient(app) as client:
        headers = _headers(client)

        initial = client.get("/api/settings/sending-policy")
        assert initial.status_code == 200
        body = initial.json()
        assert body["daily_send_limit"] == 150
        assert body["send_windows"] == [{"start": "09:00", "end": "12:00"}, {"start": "14:00", "end": "18:00"}]
        assert "window_status" in body
        assert client.get("/api/settings/boss-activity/today").json()["sent_limit"] == 150

        bad_put = client.put(
            "/api/settings/sending-policy",
            headers=headers,
            json={
                **default_sending_policy(),
                "send_windows": [{"start": "09:00", "end": "13:00"}, {"start": "12:00", "end": "15:00"}],
            },
        )
        assert bad_put.status_code == 422
        assert bad_put.json()["error"]["code"] == "INVALID_SENDING_POLICY"

        good_put = client.put(
            "/api/settings/sending-policy",
            headers=headers,
            json={
                **default_sending_policy(),
                "daily_send_limit": 77,
                "window_enabled": False,
            },
        )
        assert good_put.status_code == 200
        assert good_put.json()["daily_send_limit"] == 77
        assert good_put.json()["window_status"]["allowed"] is True
        assert client.get("/api/settings/boss-activity/today").json()["sent_limit"] == 77

        reset = client.post("/api/settings/sending-policy/reset", headers=headers, json={})
        assert reset.status_code == 200
        assert reset.json()["daily_send_limit"] == 150
        assert client.get("/api/settings/boss-activity/today").json()["sent_limit"] == 150


def test_boss_connector_navigation_vs_subresource_allowlist_and_truncated_target_matches() -> None:
    from backend.sending.boss_connector import BossChatConnector
    from backend.sending.connector import target_matches

    prod = BossChatConnector("http://127.0.0.1:9223")
    # Strict main-frame navigation allowlist: https://zhipin.com and https://*.zhipin.com ONLY
    assert prod._allowed_navigation_url("https://zhipin.com/job_detail/1.html") is True
    assert prod._allowed_navigation_url("https://www.zhipin.com/web/geek/chat") is True
    assert prod._allowed_navigation_url("https://static.bosszhipin.com/page.html") is False
    assert prod._allowed_navigation_url("https://evilzhipin.com/web/geek/chat") is False
    assert prod._allowed_navigation_url("http://www.zhipin.com/web/geek/chat") is False
    assert prod._allowed_navigation_url("data:text/html,<h1>x</h1>") is False
    assert prod._allowed_navigation_url("blob:https://www.zhipin.com/123") is False
    assert prod._allowed_navigation_url("https://example.com/") is False

    # Non-document subresource allowlist: zhipin.com + bosszhipin.com + wss + data/blob, blocking external
    assert prod._allowed_subresource_url("https://www.zhipin.com/wapi/zpchat/data") is True
    assert prod._allowed_subresource_url("https://static.bosszhipin.com/fe-zhipin-geek/web/chat/app.js") is True
    assert prod._allowed_subresource_url("https://img.bosszhipin.com/beijin/icon.png") is True
    assert prod._allowed_subresource_url("https://bosszhipin.com/app.css") is True
    assert prod._allowed_subresource_url("wss://ws.zhipin.com/chat") is True
    assert prod._allowed_subresource_url("wss://im.bosszhipin.com/ws") is True
    assert prod._allowed_subresource_url("data:image/png;base64,iVBORw0KGgo=") is True
    assert prod._allowed_subresource_url("blob:https://www.zhipin.com/abc-123") is True
    assert prod._allowed_subresource_url("https://evilbosszhipin.com/app.js") is False
    assert prod._allowed_subresource_url("https://cdn.example.com/app.js") is False
    assert prod._allowed_subresource_url("http://static.bosszhipin.com/app.js") is False
    assert prod._allowed_subresource_url("wss://evil.example.com/ws") is False

    # Loopback test origin allowlist
    local = BossChatConnector("http://127.0.0.1:9223", _test_origin="http://127.0.0.1:18888")
    assert local._allowed_navigation_url("http://127.0.0.1:18888/job.html") is True
    assert local._allowed_navigation_url("https://www.zhipin.com/web/geek/chat") is False
    assert local._allowed_navigation_url("data:text/html,hi") is False
    assert local._allowed_subresource_url("http://127.0.0.1:18888/app.js") is True
    assert local._allowed_subresource_url("data:image/png;base64,abc") is True
    assert local._allowed_subresource_url("blob:http://127.0.0.1:18888/abc") is True
    assert local._allowed_subresource_url("https://static.bosszhipin.com/app.js") is False

    # target_matches: exact job_id, exact company+title, Vue fields, and safe ellipsis-truncated title tolerance
    expected = {"job_ref": "job-xyz-99", "company": "星辰智联科技", "title": "高级Python后端开发工程师"}
    assert target_matches(expected, {"url": "https://www.zhipin.com/web/geek/chat", "encryptJobId": "job-xyz-99"}) is True
    assert target_matches(expected, {"text": "星辰智联科技 · 高级Python后端开发工程师"}) is True
    assert target_matches(expected, {"text": "星辰智联科技 · 高级Python后端..."}) is True
    assert target_matches(expected, {"text": "星辰智联科技\n高级Python后端…"}) is True
    assert target_matches(expected, {"text": "星辰智联科技 高级Python后端..."}) is True
    assert target_matches(expected, {"text": "星辰智联科技\n沟通职位：高级Python后端开发... 20-35K"}) is True
    assert target_matches(expected, {"brandName": "星辰智联科技", "jobName": "高级Python..."}) is True
    # Safety: prefix too short (<4 normalized chars) MUST NOT match
    assert target_matches(expected, {"text": "星辰智联科技 · 高级..."}) is False
    # Safety: genuinely different title at the SAME company MUST NOT match (truncated or full)
    assert target_matches(expected, {"text": "星辰智联科技 · 高级Java后端..."}) is False
    assert target_matches(expected, {"text": "星辰智联科技 · 前端开发工程师"}) is False
    # Safety: right truncated title at DIFFERENT company MUST NOT match
    assert target_matches(expected, {"text": "海风云计算 · 高级Python后端..."}) is False
