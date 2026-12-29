from __future__ import annotations

import json
import sys
import threading
from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.db import connect, initialize_database, transaction
from backend.sending.boss_connector import BossChatConnector
from backend.sending.connector import BeforeActionFailure
from backend.settings.connectivity import (
    DEFAULT_CHROME_CDP_URL,
    DEFAULT_DAILY_SEND_LIMIT,
    ChromeCdpStore,
    build_chrome_launch_command,
    detect_chrome_executable,
    read_boss_activity_today,
    test_chrome_cdp as probe_chrome_cdp,
    test_deepseek_api_key as probe_deepseek_api_key,
    validate_chrome_cdp_url,
)
from backend.settings.key_store import KeyStore, KeyStoreFailure

SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")


def _headers(client: TestClient) -> dict[str, str]:
    token = client.get("/api/session").json()["session_token"]
    return {"X-Session-Token": token}


def test_validate_chrome_cdp_url_accepts_and_canonicalizes() -> None:
    assert validate_chrome_cdp_url("http://127.0.0.1:9223") == "http://127.0.0.1:9223"
    assert validate_chrome_cdp_url("  http://127.0.0.1:9224/  ") == "http://127.0.0.1:9224"
    assert validate_chrome_cdp_url("HTTP://LOCALHOST:9222") == "http://localhost:9222"


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "https://127.0.0.1:9223",
        "http://example.com:9223",
        "http://192.168.1.10:9223",
        "http://127.0.0.1:9223/json",
        "http://127.0.0.1:9223?a=1",
        "http://127.0.0.1:9223#frag",
        "http://user@127.0.0.1:9223",
        "http://user:pass@127.0.0.1:9223",
        "http://127.0.0.1",
        "http://127.0.0.1:0",
        "http://127.0.0.1:65536",
        "http://127.0.0.1:abc",
    ],
)
def test_validate_chrome_cdp_url_rejects_invalid_and_non_loopback(bad_url: str) -> None:
    with pytest.raises(ValueError, match="INVALID_CDP_URL"):
        validate_chrome_cdp_url(bad_url)


def test_chrome_cdp_store_priority_persistence_and_reset(tmp_path: Path) -> None:
    runtime_root = tmp_path / "rt"
    runtime_root.mkdir(parents=True)
    project_root = tmp_path / "proj"

    default_store = ChromeCdpStore(runtime_root, "", project_root)
    initial = default_store.read()
    assert initial["cdp_url"] == DEFAULT_CHROME_CDP_URL
    assert initial["source"] == "default"
    assert initial["port"] == 9223
    assert initial["launch_command"] == build_chrome_launch_command(9223, project_root)
    assert "--remote-debugging-port=9223" in initial["launch_command"]
    assert str(project_root / "work" / "chrome-cdp-profile") in initial["launch_command"]

    invalid_env_store = ChromeCdpStore(runtime_root, "https://evil.example:9223", project_root)
    assert invalid_env_store.read()["source"] == "default"
    assert invalid_env_store.effective_url() == DEFAULT_CHROME_CDP_URL

    env_store = ChromeCdpStore(runtime_root, "http://localhost:9333/", project_root)
    assert env_store.read()["source"] == "env"
    assert env_store.effective_url() == "http://localhost:9333"
    assert env_store.read()["port"] == 9333

    saved = env_store.save("http://127.0.0.1:9224/")
    assert saved["source"] == "saved"
    assert saved["cdp_url"] == "http://127.0.0.1:9224"
    assert saved["saved_cdp_url"] == "http://127.0.0.1:9224"
    assert saved["port"] == 9224
    assert "--remote-debugging-port=9224" in saved["launch_command"]
    persisted = json.loads((runtime_root / "chrome-cdp-config.json").read_text(encoding="utf-8"))
    assert persisted == {"schema": 1, "cdp_url": "http://127.0.0.1:9224"}

    cleared = env_store.save("   ")
    assert cleared["source"] == "env"
    assert cleared["cdp_url"] == "http://localhost:9333"
    assert not (runtime_root / "chrome-cdp-config.json").exists()

    (runtime_root / "chrome-cdp-config.json").write_text("{corrupt", encoding="utf-8")
    assert default_store.read()["source"] == "default"
    assert default_store.effective_url() == DEFAULT_CHROME_CDP_URL


def test_probe_chrome_cdp_with_mock_and_real_loopback_http() -> None:
    with pytest.raises(ValueError, match="INVALID_CDP_URL"):
        probe_chrome_cdp("http://example.com:9223")

    def ok_transport(url: str, timeout: float) -> tuple[int, bytes]:
        assert timeout == 3.0
        if url.endswith("/json/version"):
            return 200, json.dumps({"Browser": "Chrome/134.0.0.0"}).encode("utf-8")
        if url.endswith("/json/list"):
            pages = [
                {"type": "page", "url": "https://www.zhipin.com/web/geek/job"},
                {"type": "page", "url": "https://zhipin.com/"},
                {"type": "background_page", "url": "https://www.zhipin.com/bg"},
                {"type": "page", "url": "chrome-extension://xyz/popup.html"},
                {"type": "page", "url": "https://example.com/"},
            ]
            return 200, json.dumps(pages).encode("utf-8")
        raise AssertionError(f"unexpected url: {url}")

    ok_res = probe_chrome_cdp("http://127.0.0.1:9223/", transport=ok_transport)
    assert ok_res["ok"] is True
    assert ok_res["status"] == "connected"
    assert ok_res["cdp_url"] == "http://127.0.0.1:9223"
    assert ok_res["browser"] == "Chrome/134.0.0.0"
    assert ok_res["boss_tab_open"] is True
    assert ok_res["boss_tab_count"] == 2
    assert "Chrome/134.0.0.0" in ok_res["message"]
    assert "2 个 BOSS 直聘标签页" in ok_res["message"]

    def list_fail_transport(url: str, _timeout: float) -> tuple[int, bytes]:
        if url.endswith("/json/version"):
            return 200, b'{"Browser":"Chrome/134"}'
        raise URLError("list failed")

    partial_res = probe_chrome_cdp("http://127.0.0.1:9223", transport=list_fail_transport)
    assert partial_res["ok"] is True
    assert partial_res["boss_tab_open"] is False
    assert partial_res["boss_tab_count"] == 0

    def down_transport(_url: str, _timeout: float) -> tuple[int, bytes]:
        raise ConnectionRefusedError("refused")

    down_res = probe_chrome_cdp("http://127.0.0.1:9223", transport=down_transport)
    assert down_res["ok"] is False
    assert down_res["status"] == "unreachable"
    assert down_res["boss_tab_count"] == 0

    # Verify default _loopback_http_get against an isolated local loopback HTTP server.
    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/json/version":
                body = b'{"Browser":"HeadlessChrome/135"}'
            elif self.path == "/json/list":
                body = b'[{"type":"page","url":"https://www.zhipin.com/"}]'
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        real_res = probe_chrome_cdp(f"http://127.0.0.1:{port}", timeout=2.0)
        assert real_res["ok"] is True
        assert real_res["browser"] == "HeadlessChrome/135"
        assert real_res["boss_tab_open"] is True
        assert real_res["boss_tab_count"] == 1
    finally:
        server.shutdown()
        server.server_close()


def test_probe_deepseek_api_key_modes_errors_and_secret_safety() -> None:
    secret = "sk-test-super-secret-value-9988"

    def missing_reader() -> str:
        raise KeyStoreFailure("MODEL_KEY_UNAVAILABLE")

    res_missing = probe_deepseek_api_key(adapter_mode="production", key_reader=missing_reader)
    assert res_missing == {
        "ok": False,
        "status": "not_configured",
        "message": "尚未配置 API Key，请先保存后再测试。",
        "available_models": [],
        "base_url": "https://api.deepseek.com",
    }

    res_disabled = probe_deepseek_api_key(adapter_mode="disabled", key_reader=lambda: secret)
    assert res_disabled["ok"] is False
    assert res_disabled["status"] == "mode_disabled"
    assert secret not in json.dumps(res_disabled, ensure_ascii=False)

    res_fixture = probe_deepseek_api_key(adapter_mode="fixture", key_reader=lambda: secret)
    assert res_fixture["ok"] is True
    assert res_fixture["status"] == "fixture_skipped"
    assert secret not in json.dumps(res_fixture, ensure_ascii=False)

    captured_auth: list[str] = []

    def ok_transport(req: Request, timeout: float) -> tuple[int, bytes]:
        assert req.full_url == "https://api.deepseek.com/models"
        assert req.get_method() == "GET"
        assert timeout == 8.0
        captured_auth.append(req.get_header("Authorization") or "")
        return 200, b'{"object":"list","data":[{"id":"deepseek-chat"}]}'

    res_ok = probe_deepseek_api_key(adapter_mode="production", key_reader=lambda: secret, transport=ok_transport)
    assert res_ok["ok"] is True
    assert res_ok["status"] == "verified"
    assert captured_auth == [f"Bearer {secret}"]
    assert secret not in json.dumps(res_ok, ensure_ascii=False)

    for code, expected_status in [(401, "invalid_key"), (403, "invalid_key"), (402, "insufficient_balance"), (429, "rate_limited"), (503, "provider_error")]:
        def http_err_transport(_req: Request, _timeout: float, code: int = code) -> tuple[int, bytes]:
            raise HTTPError("https://api.deepseek.com/models", code, f"err-{secret}", {}, BytesIO(b"{}"))

        err_res = probe_deepseek_api_key(adapter_mode="production", key_reader=lambda: secret, transport=http_err_transport)
        assert err_res["ok"] is False
        assert err_res["status"] == expected_status
        assert secret not in json.dumps(err_res, ensure_ascii=False)

    net_res = probe_deepseek_api_key(
        adapter_mode="production",
        key_reader=lambda: secret,
        transport=lambda _req, _t: (_ for _ in ()).throw(URLError(f"dns fail {secret}")),
    )
    assert net_res["ok"] is False
    assert net_res["status"] == "network_error"
    assert secret not in json.dumps(net_res, ensure_ascii=False)

    bad_json_res = probe_deepseek_api_key(
        adapter_mode="production",
        key_reader=lambda: secret,
        transport=lambda _req, _t: (200, b"not-json"),
    )
    assert bad_json_res["ok"] is False
    assert bad_json_res["status"] == "provider_error"


def test_read_boss_activity_today_counts_and_thresholds(tmp_path: Path) -> None:
    db_path = tmp_path / "activity.sqlite3"
    initialize_database(db_path)
    now = datetime(2026, 12, 4, 10, 30, tzinfo=SHANGHAI)
    today = "2026-12-04"
    yesterday = "2026-12-03"

    empty = read_boss_activity_today(db_path, clock=lambda: now)
    assert empty == {
        "date": today,
        "list_used": 0,
        "list_limit": 60,
        "list_level": "normal",
        "detail_used": 0,
        "detail_limit": 150,
        "detail_level": "normal",
        "jobs_added_today": 0,
        "sent_today": 0,
        "sent_limit": DEFAULT_DAILY_SEND_LIMIT,
        "sent_level": "normal",
    }

    with transaction(db_path) as cx:
        cx.execute(
            """INSERT INTO collection_tasks(
                id, platform, search_snapshot_json, search_snapshot_sha256,
                settings_snapshot_json, settings_snapshot_sha256, status, created_at, updated_at
            ) VALUES(?, 'boss', '{}', ?, ?, ?, 'completed', ?, ?)""",
            (
                "task-1",
                "0" * 64,
                json.dumps({"daily_list_limit": 10, "daily_detail_limit": 5}),
                "1" * 64,
                f"{today}T09:00:00+08:00",
                f"{today}T09:00:00+08:00",
            ),
        )
        # 8 list batches today -> 8/10 = 80% -> warning; 1 batch yesterday ignored
        for i in range(8):
            cx.execute(
                "INSERT INTO collection_batches(task_id, batch_key, quota_date, status, started_at) VALUES(?, ?, ?, 'completed', ?)",
                ("task-1", f"b-{i}", today, f"{today}T09:00:00+08:00"),
            )
        cx.execute(
            "INSERT INTO collection_batches(task_id, batch_key, quota_date, status, started_at) VALUES(?, 'b-prev', ?, 'completed', ?)",
            ("task-1", yesterday, f"{yesterday}T09:00:00+08:00"),
        )
        # 2 jobs added today, 1 yesterday
        for i in range(2):
            cx.execute(
                "INSERT INTO jobs(platform, stable_job_id, normalized_url, title, company, created_at, updated_at) VALUES('boss', ?, ?, 'Dev', 'Co', ?, ?)",
                (f"job-{i}", f"https://www.zhipin.com/job_detail/j{i}.html", f"{today}T09:10:00+08:00", f"{today}T09:10:00+08:00"),
            )
        cx.execute(
            "INSERT INTO jobs(platform, stable_job_id, normalized_url, title, company, created_at, updated_at) VALUES('boss', 'job-old', 'https://www.zhipin.com/job_detail/old.html', 'Old', 'Co', ?, ?)",
            (f"{yesterday}T09:10:00+08:00", f"{yesterday}T09:10:00+08:00"),
        )
        cx.execute(
            "INSERT INTO staged_jobs(platform, stable_job_id, normalized_url, current_card_json, current_card_sha256, created_at, updated_at) VALUES('boss', 'job-0', 'https://www.zhipin.com/job_detail/j0.html', '{}', ?, ?, ?)",
            ("2" * 64, f"{today}T09:05:00+08:00", f"{today}T09:05:00+08:00"),
        )
        cx.execute(
            "INSERT INTO collection_batch_encounters(batch_id, staged_job_id, encounter_sequence, queue_status, card_snapshot_json, card_snapshot_sha256, created_at) VALUES(1, 1, 1, 'consumed', '{}', ?, ?)",
            ("3" * 64, f"{today}T09:06:00+08:00"),
        )
        # 5 detail attempts today -> 5/5 = 100% -> danger
        for _ in range(5):
            cx.execute(
                "INSERT INTO collection_detail_attempts(task_id, encounter_id, quota_date, status, created_at) VALUES('task-1', 1, ?, 'promoted', ?)",
                (today, f"{today}T09:07:00+08:00"),
            )
        cx.execute(
            "INSERT INTO collection_detail_attempts(task_id, encounter_id, quota_date, status, created_at) VALUES('task-1', 1, ?, 'promoted', ?)",
            (yesterday, f"{yesterday}T09:07:00+08:00"),
        )
        # Send tasks: 40 sent today (80% of 50 -> warning), 1 failed today, 1 sent yesterday
    with closing(connect(db_path)) as cx:
        cx.execute("PRAGMA foreign_keys = OFF")
        cx.execute("BEGIN IMMEDIATE")
        for i in range(40):
            cx.execute(
                """INSERT INTO send_tasks(id, batch_id, job_id, resume_version_id, greeting_version_id, snapshot_json, snapshot_sha256, status, approved_at, updated_at, finished_at)
                VALUES(?, ?, 1, NULL, 'g-1', '{}', ?, 'sent', ?, ?, ?)""",
                (f"st-{i}", f"send-b-{i}", "4" * 64, f"{today}T09:30:00+08:00", f"{today}T09:31:00+08:00", f"{today}T09:32:00+08:00"),
            )
        cx.execute(
            """INSERT INTO send_tasks(id, batch_id, job_id, resume_version_id, greeting_version_id, snapshot_json, snapshot_sha256, status, approved_at, updated_at, finished_at)
            VALUES('st-fail', 'send-b-fail', 1, NULL, 'g-1', '{}', ?, 'failed', ?, ?, ?)""",
            ("4" * 64, f"{today}T09:30:00+08:00", f"{today}T09:31:00+08:00", f"{today}T09:32:00+08:00"),
        )
        cx.execute(
            """INSERT INTO send_tasks(id, batch_id, job_id, resume_version_id, greeting_version_id, snapshot_json, snapshot_sha256, status, approved_at, updated_at, finished_at)
            VALUES('st-old', 'send-b-old', 1, NULL, 'g-1', '{}', ?, 'sent', ?, ?, ?)""",
            ("4" * 64, f"{yesterday}T09:30:00+08:00", f"{yesterday}T09:31:00+08:00", f"{yesterday}T09:32:00+08:00"),
        )
        cx.execute("COMMIT")

    summary = read_boss_activity_today(db_path, clock=lambda: now)
    assert summary == {
        "date": today,
        "list_used": 8,
        "list_limit": 10,
        "list_level": "warning",
        "detail_used": 5,
        "detail_limit": 5,
        "detail_level": "danger",
        "jobs_added_today": 2,
        "sent_today": 40,
        "sent_limit": 150,
        "sent_level": "normal",
    }
    assert read_boss_activity_today(db_path, clock=lambda: now, daily_send_limit=50)["sent_level"] == "warning"


def test_boss_connector_dynamic_resolver_and_settings_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    current = {"url": "http://127.0.0.1:9223"}
    connector = BossChatConnector(lambda: current["url"])
    assert connector.cdp_url == "http://127.0.0.1:9223"
    current["url"] = "http://127.0.0.1:9224"
    assert connector.cdp_url == "http://127.0.0.1:9224"
    current["url"] = "https://bad.example:9224"
    with pytest.raises(BeforeActionFailure, match="LOOPBACK_CDP_REQUIRED"):
        connector.perform({"job_url": "https://www.zhipin.com/job_detail/1.html"}, "text", "hi")

    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(tmp_path / "api-rt"))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "fixture")
    monkeypatch.delenv("JOB_WORKBENCH_BOSS_CDP_URL", raising=False)

    with TestClient(app) as client:
        headers = _headers(client)

        cdp_get = client.get("/api/settings/chrome-cdp")
        assert cdp_get.status_code == 200
        assert cdp_get.json()["cdp_url"] == "http://127.0.0.1:9223"
        assert cdp_get.json()["source"] == "default"
        assert app.state.effective_boss_cdp_url() == "http://127.0.0.1:9223"

        bad_put = client.put("/api/settings/chrome-cdp", headers=headers, json={"cdp_url": "http://example.com:9223"})
        assert bad_put.status_code == 422
        assert bad_put.json()["error"]["code"] == "INVALID_CDP_URL"

        good_put = client.put("/api/settings/chrome-cdp", headers=headers, json={"cdp_url": "http://127.0.0.1:9224/"})
        assert good_put.status_code == 200
        assert good_put.json()["cdp_url"] == "http://127.0.0.1:9224"
        assert good_put.json()["source"] == "saved"
        assert good_put.json()["port"] == 9224
        assert app.state.effective_boss_cdp_url() == "http://127.0.0.1:9224"

        bad_test = client.post("/api/settings/chrome-cdp/test", headers=headers, json={"cdp_url": "https://127.0.0.1:9224"})
        assert bad_test.status_code == 422
        assert bad_test.json()["error"]["code"] == "INVALID_CDP_URL"

        # Fixture key test: unconfigured first, then configured
        assert client.post("/api/settings/api-key/test", headers=headers, json={}).json()["status"] == "not_configured"
        app.state.key_store = KeyStore(
            app.state.runtime_config.secrets_root,
            app.state.runtime_config.task_root,
            app.state.runtime_config.project_root,
            acl_setter=lambda: None,
        )
        assert client.put("/api/settings/api-key", headers=headers, json={"api_key": "sk-local-test-1234"}).status_code == 200
        key_test = client.post("/api/settings/api-key/test", headers=headers, json={})
        assert key_test.status_code == 200
        assert key_test.json()["ok"] is True
        assert key_test.json()["status"] == "fixture_skipped"

        activity = client.get("/api/settings/boss-activity/today")
        assert activity.status_code == 200
        assert activity.json()["sent_limit"] == 150

        # Reset CDP back to default
        reset_put = client.put("/api/settings/chrome-cdp", headers=headers, json={"cdp_url": ""})
        assert reset_put.status_code == 200
        assert reset_put.json()["source"] == "default"
        assert app.state.effective_boss_cdp_url() == "http://127.0.0.1:9223"

        # Sending route checks dynamic resolver when production mode is active
        app.state.adapter_mode = "production"
        assert client.post("/api/sending/batches/missing-batch/run", headers=headers, json={}).status_code == 404
        app.state.effective_boss_cdp_url = lambda: ""
        no_cdp = client.post("/api/sending/batches/missing-batch/run", headers=headers, json={})
        assert no_cdp.status_code == 409
        assert no_cdp.json()["error"]["code"] == "CDP_URL_REQUIRED"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Chrome detection and PowerShell command")
def test_detect_chrome_executable_and_launch_command_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.settings import connectivity

    # 1. Detects Chrome from standard Program Files path and quotes path properly
    pf_root = tmp_path / "Program Files"
    fake_chrome = pf_root / "Google" / "Chrome" / "Application" / "chrome.exe"
    fake_chrome.parent.mkdir(parents=True)
    fake_chrome.write_bytes(b"chrome")

    monkeypatch.setenv("PROGRAMFILES", str(pf_root))
    monkeypatch.delenv("PROGRAMFILES(X86)", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(connectivity.shutil, "which", lambda _name: None)

    detected = detect_chrome_executable()
    assert detected == fake_chrome

    proj = tmp_path / "proj"
    cmd_detected = build_chrome_launch_command(9223, proj)
    assert f"Start-Process '{fake_chrome}'" in cmd_detected
    assert "--remote-debugging-port=9223" in cmd_detected
    assert str(proj / "work" / "chrome-cdp-profile") in cmd_detected

    # 2. Properly escapes single quotes in detected executable path
    quoted_chrome = tmp_path / "O'Brien Chrome" / "chrome.exe"
    cmd_quoted = build_chrome_launch_command(9225, proj, chrome_executable=quoted_chrome)
    assert f"Start-Process '{str(quoted_chrome).replace(chr(39), chr(39) * 2)}'" in cmd_quoted

    # 3. Falls back smoothly to short `chrome` command when Chrome is not detected anywhere
    monkeypatch.setattr(connectivity, "detect_chrome_executable", lambda: None)
    cmd_fallback = build_chrome_launch_command(9223, proj)
    assert cmd_fallback.startswith("Start-Process chrome -ArgumentList ")
    assert "--remote-debugging-port=9223" in cmd_fallback
    assert str(proj / "work" / "chrome-cdp-profile") in cmd_fallback


def test_platform_activity_isolation_limits_cooldown_and_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.settings.connectivity import read_platform_activity_today
    from backend.collection.repository import quota_date

    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(tmp_path / "mp-activity-rt"))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "fixture")
    monkeypatch.delenv("JOB_WORKBENCH_BOSS_CDP_URL", raising=False)

    with TestClient(app) as client:
        headers = _headers(client)
        db_path = app.state.runtime_config.database_path
        today = quota_date()

        # Create a Liepin task with conservative limits (15 / 40) AFTER DB init; BOSS has no tasks yet.
        create_lp = client.post(
            "/api/collection/tasks",
            headers=headers,
            json={
                "platform": "liepin",
                "fixture_id": "local-basic",
                "search": {
                    "filter_version": 2,
                    "keywords": ["Python"],
                    "cities": ["深圳"],
                    "salary_band": None,
                    "accepted_types": [],
                    "experience": [],
                    "education": [],
                    "company_size": [],
                    "liepin_filters": {"salaryCode": "", "workYearCode": "", "eduLevel": "", "sortType": ""},
                    "connector_mode": "fixture",
                    "cdp_url": None,
                },
                "settings": {
                    "max_batches_per_combo": 2,
                    "delay_multiplier": 1.0,
                    "daily_list_limit": 15,
                    "daily_detail_limit": 40,
                },
            },
        )
        assert create_lp.status_code == 200
        lp_task_id = create_lp.json()["id"]

        # Seed Liepin list/detail/job usage plus 1 BOSS sent task on today's date
        with closing(connect(db_path)) as cx:
            cx.execute("PRAGMA foreign_keys = OFF")
            cx.execute("BEGIN IMMEDIATE")
            cx.execute(
                "INSERT INTO collection_batches(task_id, batch_key, quota_date, status, started_at) VALUES(?, 'lp-b-1', ?, 'completed', ?)",
                (lp_task_id, today, f"{today}T10:00:00+08:00"),
            )
            cx.execute(
                "INSERT INTO jobs(platform, stable_job_id, normalized_url, title, company, created_at, updated_at) VALUES('liepin', '19699999', 'https://www.liepin.com/job/19699999.shtml', 'LP Dev', 'LP Co', ?, ?)",
                (f"{today}T10:05:00+08:00", f"{today}T10:05:00+08:00"),
            )
            cx.execute(
                "INSERT INTO staged_jobs(platform, stable_job_id, normalized_url, current_card_json, current_card_sha256, created_at, updated_at) VALUES('liepin', '19699999', 'https://www.liepin.com/job/19699999.shtml', '{}', ?, ?, ?)",
                ("a" * 64, f"{today}T10:01:00+08:00", f"{today}T10:01:00+08:00"),
            )
            staged_id = int(cx.execute("SELECT id FROM staged_jobs WHERE platform='liepin' AND stable_job_id='19699999'").fetchone()[0])
            batch_id = int(cx.execute("SELECT id FROM collection_batches WHERE task_id=?", (lp_task_id,)).fetchone()[0])
            cx.execute(
                "INSERT INTO collection_batch_encounters(batch_id, staged_job_id, encounter_sequence, queue_status, card_snapshot_json, card_snapshot_sha256, created_at) VALUES(?, ?, 1, 'consumed', '{}', ?, ?)",
                (batch_id, staged_id, "b" * 64, f"{today}T10:02:00+08:00"),
            )
            encounter_id = int(cx.execute("SELECT id FROM collection_batch_encounters WHERE batch_id=?", (batch_id,)).fetchone()[0])
            cx.execute(
                "INSERT INTO collection_detail_attempts(task_id, encounter_id, quota_date, status, created_at) VALUES(?, ?, ?, 'promoted', ?)",
                (lp_task_id, encounter_id, today, f"{today}T10:03:00+08:00"),
            )
            cx.execute(
                """INSERT INTO send_tasks(id, batch_id, job_id, resume_version_id, greeting_version_id, snapshot_json, snapshot_sha256, status, approved_at, updated_at, finished_at)
                VALUES('st-boss-only', 'sb-1', 1, NULL, 'g-1', '{}', ?, 'sent', ?, ?, ?)""",
                ("c" * 64, f"{today}T10:10:00+08:00", f"{today}T10:11:00+08:00", f"{today}T10:12:00+08:00"),
            )
            cx.execute("COMMIT")

        # Trigger cooldown on Liepin only
        app.state.risk_cooldown_store.trigger("collection", "liepin_login_wall_consecutive", platform="liepin", minutes=10)

        # Default BOSS endpoint must keep 60/150 limits (NOT overwritten by Liepin's 15/40) and BOSS-only counts
        boss_resp = client.get("/api/settings/boss-activity/today")
        assert boss_resp.status_code == 200
        boss_data = boss_resp.json()
        assert boss_data["platform"] == "boss"
        assert boss_data["display_name"] == "BOSS直聘"
        assert boss_data["supports_sending"] is True
        assert boss_data["list_used"] == 0
        assert boss_data["list_limit"] == 60
        assert boss_data["detail_used"] == 0
        assert boss_data["detail_limit"] == 150
        assert boss_data["jobs_added_today"] == 0
        assert boss_data["sent_today"] == 1
        assert boss_data["sent_limit"] == 150
        assert boss_data["risk_cooldown"]["active"] is False
        assert boss_data["platforms"] == [
            {"platform": "boss", "display_name": "BOSS直聘", "supports_sending": True, "cooldown_active": False},
            {"platform": "liepin", "display_name": "猎聘", "supports_sending": False, "cooldown_active": True},
            {"platform": "51job", "display_name": "前程无忧", "supports_sending": False, "cooldown_active": False},
            {"platform": "zhilian", "display_name": "智联招聘", "supports_sending": False, "cooldown_active": False},
        ]

        # Liepin endpoint returns Liepin counts, 15/40 limits, supports_sending=False, sent_today=0, Liepin cooldown
        lp_resp = client.get("/api/settings/boss-activity/today?platform=liepin")
        assert lp_resp.status_code == 200
        lp_data = lp_resp.json()
        assert lp_data["platform"] == "liepin"
        assert lp_data["display_name"] == "猎聘"
        assert lp_data["supports_sending"] is False
        assert lp_data["list_used"] == 1
        assert lp_data["list_limit"] == 15
        assert lp_data["detail_used"] == 1
        assert lp_data["detail_limit"] == 40
        assert lp_data["jobs_added_today"] == 1
        assert lp_data["sent_today"] == 0
        assert lp_data["sent_limit"] == 0
        assert lp_data["sent_level"] == "normal"
        assert lp_data["risk_cooldown"]["active"] is True
        assert lp_data["risk_cooldown"]["reason_code"] == "liepin_login_wall_consecutive"
        assert lp_data["platforms"] == boss_data["platforms"]

        # Direct helper check matches HTTP output metadata
        direct_lp = read_platform_activity_today(db_path, platform="liepin", daily_send_limit=99)
        assert direct_lp["platform"] == "liepin"
        assert direct_lp["supports_sending"] is False
        assert direct_lp["sent_today"] == 0
        assert direct_lp["sent_limit"] == 0

        # Zhilian endpoint returns Zhilian defaults (20/100), supports_sending=False, and independent cooldown
        zl_resp = client.get("/api/settings/boss-activity/today?platform=zhilian")
        assert zl_resp.status_code == 200
        zl_data = zl_resp.json()
        assert zl_data["platform"] == "zhilian"
        assert zl_data["display_name"] == "智联招聘"
        assert zl_data["supports_sending"] is False
        assert zl_data["list_limit"] == 20
        assert zl_data["detail_limit"] == 100
        assert zl_data["risk_cooldown"]["active"] is False

        # Invalid platform returns 422 UNSUPPORTED_PLATFORM
        bad_resp = client.get("/api/settings/boss-activity/today?platform=invalid")
        assert bad_resp.status_code == 422
        assert bad_resp.json()["error"]["code"] == "UNSUPPORTED_PLATFORM"
