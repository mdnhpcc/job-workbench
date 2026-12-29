from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.db import initialize_database, transaction
from backend.monitoring.boss_chat_scanner import ChatScanError
from backend.monitoring.service import ChatMonitorService
from backend.monitoring.store import (
    ChatMonitorPolicyStore,
    ChatMonitorStateStore,
    default_chat_monitor_policy,
)
from backend.sending.repository import SendRepository
from backend.settings.connectivity import SendingPolicyStore

SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")


def _headers(client: TestClient) -> dict[str, str]:
    token = client.get("/api/session").json()["session_token"]
    return {"X-Session-Token": token}


class _CountingScanner:
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.calls = 0

    def scan(self):
        self.calls += 1
        return list(self.rows)


class _OneTickEvent:
    """Fake stop event that runs exactly one background loop iteration then exits."""

    def __init__(self) -> None:
        self.ticks = 0

    def wait(self, _timeout: float) -> bool:
        self.ticks += 1
        return self.ticks > 1


def _make_service(
    tmp_path: Path,
    *,
    adapter_mode: str = "production",
    connector_enabled_provider=None,
    scanner=None,
    lock: threading.Lock | None = None,
) -> tuple[ChatMonitorService, _CountingScanner, ChatMonitorPolicyStore]:
    db_path = tmp_path / "monitor.sqlite3"
    initialize_database(db_path)
    runtime_root = tmp_path / "runtime"
    runtime_root.mkdir(exist_ok=True)
    policy_store = ChatMonitorPolicyStore(runtime_root)
    state_store = ChatMonitorStateStore(runtime_root)
    sending_policy_store = SendingPolicyStore(runtime_root)
    send_repo = SendRepository(db_path)
    scan_impl = scanner or _CountingScanner([])
    svc = ChatMonitorService(
        db_path,
        policy_store,
        state_store,
        scan_impl,
        send_repo,
        lock or threading.Lock(),
        sending_policy_store=sending_policy_store,
        adapter_mode=adapter_mode,
        clock=lambda: datetime(2026, 12, 25, 10, 0, tzinfo=SHANGHAI),
        connector_enabled_provider=connector_enabled_provider,
    )
    return svc, scan_impl, policy_store


def test_pure_mode_monitor_service_sleeps_on_auto_manual_and_background_loop(tmp_path: Path) -> None:
    lock = threading.Lock()
    enabled_flag = {"value": False}
    svc, scanner, policy_store = _make_service(
        tmp_path,
        adapter_mode="production",
        connector_enabled_provider=lambda: enabled_flag["value"],
        lock=lock,
    )
    policy_store.save({**default_chat_monitor_policy(), "auto_enabled": True, "only_within_send_window": False})

    # Hold execution lock to prove pure mode skips BEFORE touching lock or scanner
    lock.acquire()
    try:
        assert svc.scan_now(trigger="auto") == {"skipped": True, "reason": "CONNECTOR_DISABLED"}
        with pytest.raises(ChatScanError) as manual_exc:
            svc.scan_now(trigger="manual")
        assert manual_exc.value.code == "CONNECTOR_DISABLED"
        assert scanner.calls == 0
    finally:
        lock.release()

    # Background loop must skip cleanly without invoking scanner when connector is disabled
    svc._stop_event = _OneTickEvent()  # type: ignore[assignment]
    svc._background_loop()
    assert scanner.calls == 0

    # Fail-closed when connector_enabled_provider raises an error
    def _boom() -> bool:
        raise RuntimeError("store unreadable")

    svc_err, scanner_err, _ = _make_service(
        tmp_path / "err",
        adapter_mode="production",
        connector_enabled_provider=_boom,
    )
    assert svc_err.scan_now(trigger="auto") == {"skipped": True, "reason": "CONNECTOR_DISABLED"}
    with pytest.raises(ChatScanError) as err_exc:
        svc_err.scan_now(trigger="manual")
    assert err_exc.value.code == "CONNECTOR_DISABLED"
    assert scanner_err.calls == 0

    # Toggling provider to True dynamically resumes scanning without restart
    enabled_flag["value"] = True
    res = svc.scan_now(trigger="manual")
    assert res["scans_today"] == 1
    assert scanner.calls == 1


def test_disabled_mode_takes_precedence_over_connector_disabled(tmp_path: Path) -> None:
    svc, scanner, _ = _make_service(
        tmp_path,
        adapter_mode="disabled",
        connector_enabled_provider=lambda: False,
    )
    assert svc.scan_now(trigger="auto") == {"skipped": True, "reason": "MONITOR_MODE_DISABLED"}
    with pytest.raises(ChatScanError) as exc_info:
        svc.scan_now(trigger="manual")
    assert exc_info.value.code == "MONITOR_MODE_DISABLED"
    assert scanner.calls == 0


def test_pure_mode_http_route_sleeps_and_hot_recovers_via_workspace_mode_without_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_root = tmp_path / "pure-runtime"
    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(tmp_path))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(runtime_root))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "fixture")
    monkeypatch.delenv("JOB_WORKBENCH_BOSS_CDP_URL", raising=False)

    with TestClient(app) as client:
        hdrs = _headers(client)

        mode_resp = client.get("/api/settings/workspace-mode", headers=hdrs)
        assert mode_resp.status_code == 200
        assert mode_resp.json()["boss_connector_enabled"] is False
        assert mode_resp.json()["source"] == "default_pure"

        # Pure mode blocks manual scan with 409 CONNECTOR_DISABLED
        blocked = client.post("/api/monitoring/chat-replies/scan", headers=hdrs, json={})
        assert blocked.status_code == 409
        assert blocked.json()["error"]["code"] == "CONNECTOR_DISABLED"

        # Auto trigger also returns CONNECTOR_DISABLED without touching scanner
        assert app.state.chat_monitor_service.scan_now(trigger="auto") == {
            "skipped": True,
            "reason": "CONNECTOR_DISABLED",
        }

        # Hot-enable BOSS connector via workspace-mode API without restarting FastAPI app
        enabled = client.put(
            "/api/settings/workspace-mode",
            headers=hdrs,
            json={"boss_connector_enabled": True},
        )
        assert enabled.status_code == 200
        assert enabled.json()["boss_connector_enabled"] is True

        # Manual scan immediately resumes and returns 200
        resumed = client.post("/api/monitoring/chat-replies/scan", headers=hdrs, json={})
        assert resumed.status_code == 200
        assert resumed.json()["scans_today"] == 1

        # Hot-disable again returns 409 CONNECTOR_DISABLED immediately
        disabled_again = client.put(
            "/api/settings/workspace-mode",
            headers=hdrs,
            json={"boss_connector_enabled": False},
        )
        assert disabled_again.status_code == 200
        blocked_again = client.post("/api/monitoring/chat-replies/scan", headers=hdrs, json={})
        assert blocked_again.status_code == 409
        assert blocked_again.json()["error"]["code"] == "CONNECTOR_DISABLED"

    # Disabled adapter mode still returns 409 MONITOR_MODE_DISABLED even in pure default runtime
    disabled_runtime = tmp_path / "disabled-runtime"
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(disabled_runtime))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "disabled")
    with TestClient(app) as client:
        hdrs = _headers(client)
        res = client.post("/api/monitoring/chat-replies/scan", headers=hdrs, json={})
        assert res.status_code == 409
        assert res.json()["error"]["code"] == "MONITOR_MODE_DISABLED"
