from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.monitoring.boss_chat_scanner import ChatScanError, ChatScanSafetyStop
from backend.monitoring.service import ChatMonitorService
from backend.monitoring.store import ChatMonitorPolicyStore, ChatMonitorStateStore, default_chat_monitor_policy
from backend.observability import RuntimeObservability
from backend.sending.connector import SafetyStop
from backend.sending.repository import SendRepository
from backend.sending.service import SendPolicyBlocked, SendService
from backend.settings.risk_cooldown import RiskCooldownStore
from tests.support.sending_fixtures import sending_database

SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")


def _headers(client: TestClient) -> dict[str, str]:
    token = client.get("/api/session").json()["session_token"]
    return {"X-Session-Token": token}


def test_risk_cooldown_store_lifecycle_expiry_and_corrupt_tolerance(tmp_path: Path) -> None:
    store = RiskCooldownStore(tmp_path, default_minutes=15)
    t0 = datetime(2026, 12, 20, 10, 0, 0, tzinfo=SHANGHAI)
    t_mid = datetime(2026, 12, 20, 10, 4, 30, tzinfo=SHANGHAI)
    t_exp = datetime(2026, 12, 20, 10, 15, 0, tzinfo=SHANGHAI)

    initial = store.status(clock=lambda: t0)
    assert initial == {
        "active": False,
        "remaining_seconds": 0,
        "remaining_minutes": 0,
        "module": "",
        "reason_code": "",
        "triggered_at": "",
        "expires_at": "",
        "message": "",
    }

    active = store.trigger("sending", "rate_limit", clock=lambda: t0)
    assert active["active"] is True
    assert active["remaining_seconds"] == 900
    assert active["remaining_minutes"] == 15
    assert active["module"] == "sending"
    assert active["reason_code"] == "rate_limit"
    assert active["triggered_at"] == t0.isoformat()
    assert active["expires_at"] == t_exp.isoformat()
    assert "投递发送" in active["message"]
    assert "平台访问频率限制" in active["message"]

    mid = store.status(clock=lambda: t_mid)
    assert mid["active"] is True
    assert mid["remaining_seconds"] == 630
    assert mid["remaining_minutes"] == 11

    expired = store.status(clock=lambda: t_exp)
    assert expired["active"] is False
    assert expired["remaining_seconds"] == 0

    store.trigger("monitoring", "captcha", minutes=5, clock=lambda: t0)
    assert store.status(clock=lambda: t0)["remaining_minutes"] == 5
    cleared = store.clear(clock=lambda: t0)
    assert cleared["active"] is False
    assert not store.path.exists()

    # Corrupt file falls back cleanly to inactive
    store.path.write_text("{corrupt json", encoding="utf-8")
    assert store.status(clock=lambda: t0)["active"] is False


def test_sending_safety_stop_triggers_cooldown_and_blocks_run_and_continue(tmp_path: Path) -> None:
    db_path, jobs, items = sending_database(tmp_path, job_count=1)
    rt = tmp_path / "rt-send"
    rt.mkdir()
    cooldown = RiskCooldownStore(rt, default_minutes=15)
    obs = RuntimeObservability(rt)
    lock = threading.Lock()
    send_repo = SendRepository(db_path)
    now = datetime(2026, 12, 20, 10, 30, 0, tzinfo=SHANGHAI)

    class _SafetyConnector:
        def __init__(self) -> None:
            self.should_fail = True

        def perform(self, _snapshot, _kind, _content):
            if self.should_fail:
                raise SafetyStop("captcha", uncertain=False)
            return {"ok": True}

    connector = _SafetyConnector()
    svc = SendService(
        send_repo,
        SimpleNamespace(verify_artifact=lambda *_: None, verify_page=lambda path, _digest: path),
        connector,
        lock,
        risk_cooldown_store=cooldown,
        observability=obs,
        adapter_mode="fixture",
        clock=lambda: now,
    )

    approved = svc.approve("batch-cd-001", [{**items[0], "send_images": False}])
    task_id = approved[0]["id"]
    after_stop = svc.run_batch("batch-cd-001")
    assert after_stop[0]["status"] == "paused"
    assert cooldown.status(clock=lambda: now)["active"] is True
    assert cooldown.status(clock=lambda: now)["module"] == "sending"
    assert cooldown.status(clock=lambda: now)["reason_code"] == "captcha"

    # Active cooldown blocks continue_task, continue_batch, and run_batch
    with pytest.raises(SendPolicyBlocked) as exc_task:
        svc.continue_task(task_id)
    assert exc_task.value.code == "RISK_COOLDOWN_ACTIVE"

    with pytest.raises(SendPolicyBlocked) as exc_batch:
        svc.continue_batch("batch-cd-001")
    assert exc_batch.value.code == "RISK_COOLDOWN_ACTIVE"

    # After clearing cooldown, continue_batch succeeds
    cooldown.clear()
    connector.should_fail = False
    resumed = svc.continue_batch("batch-cd-001")
    assert resumed[0]["status"] == "sent"


def test_monitoring_respects_and_triggers_shared_risk_cooldown(tmp_path: Path) -> None:
    db_path, _jobs, _items = sending_database(tmp_path, job_count=1)
    rt = tmp_path / "rt-mon"
    rt.mkdir()
    cooldown = RiskCooldownStore(rt, default_minutes=15)
    policy_store = ChatMonitorPolicyStore(rt)
    state_store = ChatMonitorStateStore(rt)
    obs = RuntimeObservability(rt)
    lock = threading.Lock()
    now = datetime(2026, 12, 20, 11, 0, 0, tzinfo=SHANGHAI)

    policy_store.save({**default_chat_monitor_policy(), "auto_enabled": True, "only_within_send_window": False})

    class _BoomScanner:
        def __init__(self, exc=None):
            self.exc = exc
            self.calls = 0

        def scan(self):
            self.calls += 1
            if self.exc is not None:
                raise self.exc
            return []

    safety_scanner = _BoomScanner(exc=ChatScanSafetyStop("rate_limit", "检测到频繁操作"))
    svc_boom = ChatMonitorService(
        db_path,
        policy_store,
        state_store,
        safety_scanner,
        SendRepository(db_path),
        lock,
        risk_cooldown_store=cooldown,
        adapter_mode="production",
        observability=obs,
        clock=lambda: now,
    )
    with pytest.raises(ChatScanSafetyStop):
        svc_boom.scan_now(trigger="manual")
    assert cooldown.status(clock=lambda: now)["active"] is True
    assert cooldown.status(clock=lambda: now)["module"] == "monitoring"
    assert cooldown.status(clock=lambda: now)["reason_code"] == "rate_limit"

    # Re-enable auto and test cooldown blocking for both auto (silent skip) and manual (ChatScanError)
    policy_store.save({**default_chat_monitor_policy(), "auto_enabled": True, "only_within_send_window": False})
    ok_scanner = _BoomScanner()
    svc_ok = ChatMonitorService(
        db_path,
        policy_store,
        state_store,
        ok_scanner,
        SendRepository(db_path),
        lock,
        risk_cooldown_store=cooldown,
        adapter_mode="production",
        observability=obs,
        clock=lambda: now,
    )
    assert svc_ok.scan_now(trigger="auto") == {"skipped": True, "reason": "RISK_COOLDOWN_ACTIVE"}
    with pytest.raises(ChatScanError) as manual_exc:
        svc_ok.scan_now(trigger="manual")
    assert manual_exc.value.code == "RISK_COOLDOWN_ACTIVE"
    assert ok_scanner.calls == 0


def test_settings_and_monitoring_risk_cooldown_http_routes(tmp_path: Path, monkeypatch) -> None:
    rt = tmp_path / "api-cooldown"
    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(tmp_path))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(rt))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "fixture")

    with TestClient(app) as client:
        hdrs = _headers(client)

        initial = client.get("/api/settings/risk-cooldown")
        assert initial.status_code == 200
        assert initial.json()["active"] is False

        activity_before = client.get("/api/settings/boss-activity/today")
        assert activity_before.status_code == 200
        assert activity_before.json()["risk_cooldown"]["active"] is False

        # Trigger cooldown through shared app store
        app.state.risk_cooldown_store.trigger("collection", "safety_captcha", minutes=15)

        active = client.get("/api/settings/risk-cooldown")
        assert active.status_code == 200
        assert active.json()["active"] is True
        assert active.json()["module"] == "collection"
        assert active.json()["reason_code"] == "safety_captcha"

        activity_active = client.get("/api/settings/boss-activity/today")
        assert activity_active.status_code == 200
        assert activity_active.json()["risk_cooldown"]["active"] is True
        assert activity_active.json()["risk_cooldown"]["remaining_minutes"] == 15

        # Monitoring manual scan returns 409 RISK_COOLDOWN_ACTIVE
        scan_blocked = client.post("/api/monitoring/chat-replies/scan", headers=hdrs, json={})
        assert scan_blocked.status_code == 409
        assert scan_blocked.json()["error"]["code"] == "RISK_COOLDOWN_ACTIVE"

        # Collection create returns 409 RISK_COOLDOWN_ACTIVE
        col_blocked = client.post("/api/collection/tasks", headers=hdrs, json={})
        assert col_blocked.status_code == 409
        assert col_blocked.json()["error"]["code"] == "RISK_COOLDOWN_ACTIVE"

        # Clear cooldown via settings endpoint
        cleared = client.post("/api/settings/risk-cooldown/clear", headers=hdrs, json={})
        assert cleared.status_code == 200
        assert cleared.json()["active"] is False

        activity_after = client.get("/api/settings/boss-activity/today")
        assert activity_after.status_code == 200
        assert activity_after.json()["risk_cooldown"]["active"] is False

        # Manual scan succeeds after clear
        scan_ok = client.post("/api/monitoring/chat-replies/scan", headers=hdrs, json={})
        assert scan_ok.status_code == 200
