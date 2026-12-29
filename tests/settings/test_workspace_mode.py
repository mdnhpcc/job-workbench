from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.db import initialize_database, transaction
from backend.settings.workspace_prefs import WorkspaceModeStore
from tests.support.review_fixtures import add_job


def _setup_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, cdp_env: str | None = None) -> Path:
    task_root = tmp_path / "task"
    runtime_root = task_root / "runtime"
    task_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(task_root))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(runtime_root))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "disabled")
    if cdp_env is None:
        monkeypatch.delenv("JOB_WORKBENCH_BOSS_CDP_URL", raising=False)
    else:
        monkeypatch.setenv("JOB_WORKBENCH_BOSS_CDP_URL", cdp_env)
    return runtime_root


def test_workspace_mode_default_pure_and_explicit_toggle_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_env(tmp_path, monkeypatch)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        token = client.get("/api/session").json()["session_token"]
        headers = {"X-Session-Token": token}

        # 1. Fresh empty install defaults to Pure Mode (boss_connector_enabled=False)
        initial = client.get("/api/settings/workspace-mode")
        assert initial.status_code == 200
        assert initial.json() == {
            "boss_connector_enabled": False,
            "source": "default_pure",
            "updated_at": "",
        }

        overview_before = client.get("/api/overview/summary").json()
        assert overview_before["readiness"]["boss_connector_enabled"] is False
        assert overview_before["readiness"]["workspace_mode_source"] == "default_pure"

        # 2. Strict bool validation rejects strings/ints
        for bad_val in ("true", "false", 1, 0, None):
            bad_res = client.put(
                "/api/settings/workspace-mode",
                headers=headers,
                json={"boss_connector_enabled": bad_val},
            )
            assert bad_res.status_code == 422

        # 3. Explicit enable persists atomically and overrides overview summary
        enabled = client.put(
            "/api/settings/workspace-mode",
            headers=headers,
            json={"boss_connector_enabled": True},
        )
        assert enabled.status_code == 200
        assert enabled.json()["boss_connector_enabled"] is True
        assert enabled.json()["source"] == "explicit"
        assert enabled.json()["updated_at"] != ""

        reread = client.get("/api/settings/workspace-mode").json()
        assert reread["boss_connector_enabled"] is True
        assert reread["source"] == "explicit"

        overview_after = client.get("/api/overview/summary").json()
        assert overview_after["readiness"]["boss_connector_enabled"] is True
        assert overview_after["readiness"]["workspace_mode_source"] == "explicit"

        # 4. Explicit disable also works even if BOSS jobs exist later
        add_job(app.state.runtime_config.database_path, 1)
        disabled = client.put(
            "/api/settings/workspace-mode",
            headers=headers,
            json={"boss_connector_enabled": False},
        )
        assert disabled.status_code == 200
        assert disabled.json()["boss_connector_enabled"] is False
        assert disabled.json()["source"] == "explicit"
        assert client.get("/api/settings/workspace-mode").json()["boss_connector_enabled"] is False


def test_workspace_mode_smart_auto_detect_triggers_on_cdp_or_boss_activity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A. Explicit chrome_cdp_configured triggers auto_detected
    rt_a = tmp_path / "rt-a"
    rt_a.mkdir(parents=True, exist_ok=True)
    store = WorkspaceModeStore(rt_a)
    assert store.read(db_path=None, chrome_cdp_configured=False)["source"] == "default_pure"
    detected_cdp = store.read(db_path=None, chrome_cdp_configured=True)
    assert detected_cdp == {
        "boss_connector_enabled": True,
        "source": "auto_detected",
        "updated_at": "",
    }

    # B. Manual-only job in DB does NOT trigger BOSS auto_detected
    db_manual = tmp_path / "rt-b" / "db.sqlite3"
    initialize_database(db_manual)
    with transaction(db_manual) as cx:
        cx.execute(
            """INSERT INTO jobs(platform,stable_job_id,normalized_url,title,company,ingest_mode,created_at,updated_at)
            VALUES('manual','manual:1',NULL,'后端','公司A','manual','2026-12-25','2026-12-25')"""
        )
    store_b = WorkspaceModeStore(tmp_path / "rt-b")
    assert store_b.read(db_path=db_manual, chrome_cdp_configured=False)["source"] == "default_pure"

    # C. BOSS job in DB triggers auto_detected
    add_job(db_manual, 1)
    assert store_b.read(db_path=db_manual, chrome_cdp_configured=False) == {
        "boss_connector_enabled": True,
        "source": "auto_detected",
        "updated_at": "",
    }

    # D. BOSS collection_task triggers auto_detected
    db_task = tmp_path / "rt-c" / "db.sqlite3"
    initialize_database(db_task)
    with transaction(db_task) as cx:
        cx.execute(
            """INSERT INTO collection_tasks(
              id,platform,search_snapshot_json,search_snapshot_sha256,
              settings_snapshot_json,settings_snapshot_sha256,status,created_at,updated_at
            ) VALUES('t1','boss','{}',?,'{}',?,'completed','2026-12-25','2026-12-25')""",
            ("a" * 64, "b" * 64),
        )
    store_c = WorkspaceModeStore(tmp_path / "rt-c")
    assert store_c.read(db_path=db_task, chrome_cdp_configured=False)["boss_connector_enabled"] is True
    assert store_c.read(db_path=db_task, chrome_cdp_configured=False)["source"] == "auto_detected"

    # E. Saved CDP config in HTTP app triggers auto_detected via GET /api/settings/workspace-mode
    _setup_env(tmp_path / "http-cdp", monkeypatch, cdp_env="http://127.0.0.1:9229")
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        res = client.get("/api/settings/workspace-mode")
        assert res.status_code == 200
        assert res.json() == {
            "boss_connector_enabled": True,
            "source": "auto_detected",
            "updated_at": "",
        }
