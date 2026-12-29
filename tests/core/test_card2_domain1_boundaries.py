"""Card 2 Domain 1 offline boundary tests: DB migration rollback, capabilities, usage ledger, KeyStore, observability, and cross-platform scripts."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import db
from backend.app import app
from backend.collection.repository import SHANGHAI
from backend.observability import RuntimeObservability
from backend.overview.service import _format_usage_bucket
from backend.platforms import compute_job_capabilities
from backend.sending.repository import SendRepository
from backend.settings.connectivity import test_deepseek_api_key as probe_deepseek_api_key
from backend.settings.key_store import KeyStore, KeyStoreFailure
from backend.usage_ledger import ModelUsageRepository
from tests.core.test_database_schema import (
    _downgrade_to_v12_with_legacy_constraints,
    _downgrade_to_v13_with_legacy_constraints,
)
from tests.core.test_macos_launcher_and_packaging import (
    BUILD_SCRIPT,
    MACOS_COMMAND,
    MACOS_SH,
    ROOT,
    RULES_PATH,
    _find_working_bash,
    _powershell51,
)
from tests.support.review_fixtures import add_job


def _headers(client: TestClient) -> dict[str, str]:
    token = client.get("/api/session").json()["session_token"]
    return {"X-Session-Token": token}


# ---------------------------------------------------------------------------
# 1. db.py _migrate_v12_to_v13 & _migrate_v13_to_v14 rollback atomicity
# ---------------------------------------------------------------------------


def test_migrate_v12_to_v13_and_v13_to_v14_rollback_atomicity_and_fk_restoration(tmp_path: Path) -> None:
    # A. _migrate_v12_to_v13 rollback on late foreign_key_check failure
    v12_path = tmp_path / "rollback-v12.sqlite3"
    db.initialize_database(v12_path)
    job_id = add_job(v12_path, 1)
    _downgrade_to_v12_with_legacy_constraints(v12_path)

    # Inject an orphan collection_batches row (FK off) so PRAGMA foreign_key_check fails AFTER table rebuilds & user_version=13
    with db.connect(v12_path) as cx:
        cx.execute("PRAGMA foreign_keys = OFF")
        cx.execute("BEGIN IMMEDIATE")
        cx.execute(
            "INSERT INTO collection_batches(task_id,batch_key,quota_date,status,started_at) "
            "VALUES('missing-task','b-orphan','2026-12-20','completed','2026-12-20')"
        )
        cx.execute("COMMIT")
        cx.execute("PRAGMA foreign_keys = ON")

        with pytest.raises(db.DatabaseSchemaError, match="SCHEMA_FOREIGN_KEY_INVALID"):
            db._migrate_v12_to_v13(cx)

        assert cx.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert cx.execute("PRAGMA user_version").fetchone()[0] == 12
        tables = db._tables(cx)
        assert tables == set(db.V12_TABLES)
        assert "model_usage_daily" not in tables
        assert "jobs_v13" not in tables
        assert cx.execute("SELECT COUNT(*) FROM jobs WHERE id=?", (job_id,)).fetchone()[0] == 1

    # B. _migrate_v13_to_v14 rollback on late foreign_key_check failure
    v13_path = tmp_path / "rollback-v13.sqlite3"
    db.initialize_database(v13_path)
    job_v13 = add_job(v13_path, 2)
    SendRepository(v13_path).followup(job_v13, "awaiting_reply", 0)
    _downgrade_to_v13_with_legacy_constraints(v13_path)

    with db.connect(v13_path) as cx:
        cx.execute("PRAGMA foreign_keys = OFF")
        cx.execute("BEGIN IMMEDIATE")
        cx.execute(
            "INSERT INTO job_followup_status_versions(job_id,status,previous_status,source,note,created_at) "
            "VALUES(999999,'awaiting_reply','pending_contact','manual','','2026-12-25')"
        )
        cx.execute("COMMIT")
        cx.execute("PRAGMA foreign_keys = ON")

        with pytest.raises(db.DatabaseSchemaError, match="SCHEMA_FOREIGN_KEY_INVALID"):
            db._migrate_v13_to_v14(cx)

        assert cx.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert cx.execute("PRAGMA user_version").fetchone()[0] == 13
        tables_v13 = db._tables(cx)
        assert tables_v13 == set(db.V13_TABLES)
        assert "job_interview_records" not in tables_v13
        job_cols = {row[1] for row in cx.execute("PRAGMA table_info(jobs)")}
        assert "city" not in job_cols and "salary" not in job_cols
        assert cx.execute("SELECT COUNT(*) FROM job_followup_status_versions WHERE job_id=?", (job_v13,)).fetchone()[0] == 1


# ---------------------------------------------------------------------------
# 2. platforms.py compute_job_capabilities BOSS detail vs external/list guard
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "stable_job_id", "expected_connector"),
    [
        # Valid BOSS detail URLs -> allowed
        ("https://www.zhipin.com/job_detail/abc123.html", "abc123", True),
        ("https://zhipin.com/job_detail/xyz_99.html", "xyz_99", True),
        ("https://m.zhipin.com/job_detail/mob77.html", "mob77", True),
        # Explicit offline test fixtures -> allowed
        ("https://fixture.invalid/fixture-review-001", "fixture-review-001", True),
        ("http://127.0.0.1:18080/job_detail/local-1.html", "local-1", True),
        # External sites masquerading as platform="boss" -> blocked
        ("https://evil.example.com/job_detail/abc123.html", "abc123", False),
        ("https://zhipin.com.evil.test/job_detail/abc123.html", "abc123", False),
        ("https://www.liepin.com/job/19600001.shtml", "19600001", False),
        # BOSS search / list / home / chat pages (non-detail) -> blocked
        ("https://www.zhipin.com/web/geek/job?query=python&city=101280100", "search-1", False),
        ("https://www.zhipin.com/c101280100/?query=python", "search-2", False),
        ("https://www.zhipin.com/web/geek/chat", "chat-1", False),
        ("https://www.zhipin.com/job_detail/", "empty-1", False),
        ("https://www.zhipin.com/job_detail/.html", "dot-1", False),
        # Credentialed BOSS detail URL -> blocked
        ("https://user:pass@www.zhipin.com/job_detail/abc123.html", "abc123", False),
        # fixture.invalid without fixture- stable_job_id -> blocked
        ("https://fixture.invalid/non-fixture-id", "real-id", False),
    ],
)
def test_compute_job_capabilities_blocks_external_and_boss_list_urls(
    url: str, stable_job_id: str, expected_connector: bool
) -> None:
    caps = compute_job_capabilities(
        platform="boss",
        normalized_url=url,
        stable_job_id=stable_job_id,
    )
    assert caps["can_open_source_url"] is True
    assert caps["can_send_via_connector"] is expected_connector
    assert caps["can_monitor_chat"] is expected_connector


# ---------------------------------------------------------------------------
# 3. usage_ledger.py & overview/service.py mixed-provider cost & clamp
# ---------------------------------------------------------------------------


def test_usage_ledger_day_windows_unknown_model_and_mixed_provider_cost_clamp(tmp_path: Path) -> None:
    db_path = tmp_path / "usage-bounds.sqlite3"
    db.initialize_database(db_path)
    repo = ModelUsageRepository(db_path)

    now_sh = datetime.now(SHANGHAI)
    today_early = now_sh.replace(hour=0, minute=5, second=0, microsecond=0)
    yesterday_late = today_early - timedelta(minutes=10)  # yesterday 23:55 Shanghai time

    # Today's DeepSeek call (reports cache hit & miss) + today's other-provider call (missing response_model, miss=0)
    repo.record_model_call(
        {
            "stage": "review",
            "response_model": "deepseek-reasoner",
            "outcome": "success",
            "prompt_tokens": 1000,
            "prompt_cache_hit_tokens": 600,
            "prompt_cache_miss_tokens": 400,
            "completion_tokens": 200,
            "total_tokens": 1200,
        },
        now=today_early,
    )
    repo.record_model_call(
        {
            "stage": "material",
            "response_model": "   ",  # missing/blank model -> unknown bucket
            "outcome": "success",
            "prompt_tokens": 10000,
            "prompt_cache_hit_tokens": 0,
            "prompt_cache_miss_tokens": 0,
            "completion_tokens": 500,
            "total_tokens": 10500,
        },
        now=today_early,
    )
    # Yesterday's call -> excluded from days=1
    repo.record_model_call(
        {
            "stage": "review",
            "response_model": "deepseek-chat",
            "outcome": "success",
            "prompt_tokens": 2000,
            "completion_tokens": 300,
            "total_tokens": 2300,
        },
        now=yesterday_late,
    )

    # days=1 includes ONLY Shanghai today (2 rows), excludes yesterday
    daily_1 = repo.list_daily(days=1)
    assert len(daily_1) == 2
    assert {row["usage_date"] for row in daily_1} == {today_early.date().isoformat()}
    summary_1 = repo.summary(days=1)
    assert summary_1["call_count"] == 2
    assert "unknown" in summary_1["by_model"]
    assert summary_1["by_model"]["unknown"]["prompt_tokens"] == 10000

    # days=-5 returns empty list and zeroed summary
    assert repo.list_daily(days=-5) == []
    assert repo.summary(days=-5)["call_count"] == 0

    # Mixed DeepSeek (miss=400, hit=600) + non-DeepSeek (prompt=10000, miss=0)
    # effective_miss MUST be max(400, 11000 - 600) = 10400 (NOT 400!)
    bucket = _format_usage_bucket(summary_1)
    expected_cost = round((600 * 0.2 + 10400 * 2.0 + 700 * 3.0) / 1_000_000, 4)
    assert bucket["estimated_cost_cny"] == expected_cost
    assert bucket["cache_hit_rate"] == round(600 / 11000, 4)

    # When hit > prompt, cache_hit_rate must clamp to 1.0 and effective_miss must be >= 0
    clamped = _format_usage_bucket(
        {
            "prompt_tokens": 500,
            "prompt_cache_hit_tokens": 800,
            "prompt_cache_miss_tokens": 0,
            "completion_tokens": 100,
        }
    )
    assert clamped["cache_hit_rate"] == 1.0
    assert clamped["estimated_cost_cny"] == round((800 * 0.2 + 0 * 2.0 + 100 * 3.0) / 1_000_000, 4)


# ---------------------------------------------------------------------------
# 4. KeyStore whitespace rejection, trimming & test_deepseek_api_key consistency
# ---------------------------------------------------------------------------


def test_key_store_rejects_whitespace_trims_valid_and_matches_api_test_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_root = tmp_path / "task"
    runtime_root = task_root / "runtime"
    secrets_root = runtime_root / "secrets"
    secrets_root.mkdir(parents=True)

    ks = KeyStore(secrets_root, task_root, ROOT, acl_setter=lambda: None)

    # Pure whitespace rejected with INVALID_API_KEY and does NOT create file
    for ws in (" ", "   ", "\t\n  "):
        with pytest.raises(KeyStoreFailure, match="INVALID_API_KEY"):
            ks.save(ws)
    assert not ks.path.exists()
    assert ks.status() == {"configured": False, "last_four": None, "status": "not_configured"}
    assert probe_deepseek_api_key(adapter_mode="fixture", key_reader=ks.read_for_model)["status"] == "not_configured"

    # Trims leading/trailing whitespace on save and stays consistent with read_for_model + test_deepseek_api_key
    saved = ks.save("  sk-card2-trim-9876 \n")
    assert saved == {"configured": True, "last_four": "9876", "status": "saved_unverified"}
    assert ks.read_for_model() == "sk-card2-trim-9876"
    assert ks.status() == {"configured": True, "last_four": "9876", "status": "saved_unverified"}

    captured_auth: list[str] = []

    def fake_transport(req, _timeout):
        captured_auth.append(req.get_header("Authorization") or "")
        return 200, b'{"object":"list","data":[{"id":"deepseek-chat"}]}'

    probe = probe_deepseek_api_key(
        adapter_mode="production",
        key_reader=ks.read_for_model,
        transport=fake_transport,
    )
    assert probe["ok"] is True
    assert probe["status"] == "verified"
    assert captured_auth == ["Bearer sk-card2-trim-9876"]

    # Subsequent pure-whitespace save fails WITHOUT clobbering existing key; empty string preserves existing contract
    with pytest.raises(KeyStoreFailure, match="INVALID_API_KEY"):
        ks.save("   ")
    assert ks.status()["last_four"] == "9876"
    assert ks.save("")["last_four"] == "9876"

    # HTTP route PUT /api/settings/api-key returns 422 INVALID_API_KEY on whitespace
    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(task_root))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(runtime_root))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "fixture")
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        app.state.key_store = KeyStore(
            runtime_root / "http-secrets",
            task_root,
            ROOT,
            acl_setter=lambda: None,
        )
        hdrs = _headers(client)
        bad = client.put("/api/settings/api-key", headers=hdrs, json={"api_key": "   \t "})
        assert bad.status_code == 422
        assert bad.json()["error"]["code"] == "INVALID_API_KEY"
        assert client.get("/api/settings/api-key").json()["configured"] is False
        assert client.post("/api/settings/api-key/test", headers=hdrs, json={}).json()["status"] == "not_configured"

        good = client.put("/api/settings/api-key", headers=hdrs, json={"api_key": "  sk-http-4321  "})
        assert good.status_code == 200
        assert good.json()["last_four"] == "4321"
        assert app.state.key_store.read_for_model() == "sk-http-4321"
        assert client.post("/api/settings/api-key/test", headers=hdrs, json={}).json()["status"] == "fixture_skipped"


# ---------------------------------------------------------------------------
# 5. observability.py listener & unwritable log dir isolation
# ---------------------------------------------------------------------------


def test_observability_failing_listener_and_unwritable_logs_do_not_block_usage_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "obs-isolation.sqlite3"
    db.initialize_database(db_path)
    usage_repo = ModelUsageRepository(db_path)

    runtime_root = tmp_path / "rt"
    runtime_root.mkdir(parents=True)
    obs = RuntimeObservability(runtime_root=runtime_root)

    def crashing_listener(_event_type: str, _payload: dict) -> None:
        raise RuntimeError("LISTENER_FAILURE")

    obs.register_listener(crashing_listener)
    obs.register_listener(usage_repo.handle_observability_event)

    orig_open = Path.open

    def deny_log_open(self: Path, *args, **kwargs):
        if self.name == "runtime-events.jsonl":
            raise PermissionError("simulated unwritable logs directory")
        return orig_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", deny_log_open)

    written = obs.log_model_call(
        stage="review",
        response_model="deepseek-chat",
        outcome="success",
        prompt_tokens=600,
        prompt_cache_hit_tokens=200,
        prompt_cache_miss_tokens=400,
        completion_tokens=150,
        total_tokens=750,
    )
    assert written is False

    summary = usage_repo.summary()
    assert summary["call_count"] == 1
    assert summary["success_count"] == 1
    assert summary["prompt_tokens"] == 600
    assert summary["completion_tokens"] == 150
    assert summary["total_tokens"] == 750


# ---------------------------------------------------------------------------
# 6. Cross-platform launcher & release ZIP packaging boundaries
# ---------------------------------------------------------------------------


def test_launch_workbench_sh_leading_zero_port_space_path_and_broken_venv_fallback(tmp_path: Path) -> None:
    bash_exe = _find_working_bash()
    if bash_exe is None:
        if sys.platform != "win32":
            pytest.fail("bash must be available on POSIX platforms")
        pytest.skip("No working bash available on this Windows host")

    # Isolated fake project with spaces in path and a broken .venv/bin/python
    fake_proj = tmp_path / "job workbench space dir"
    (fake_proj / "scripts").mkdir(parents=True)
    (fake_proj / "frontend" / "dist").mkdir(parents=True)
    (fake_proj / "work").mkdir(parents=True)
    (fake_proj / ".venv" / "bin").mkdir(parents=True)
    shutil.copy2(MACOS_SH, fake_proj / "scripts" / "launch_workbench.sh")
    (fake_proj / "frontend" / "dist" / "index.html").write_text("<html></html>", encoding="utf-8")

    # Broken .venv: create a dangling symlink on POSIX (or empty non-executable placeholder on Windows)
    broken_venv_py = fake_proj / ".venv" / "bin" / "python"
    if sys.platform != "win32":
        broken_venv_py.symlink_to(fake_proj / ".venv" / "bin" / "nonexistent-python")
    else:
        # On Git Bash / MSYS, a non-script empty file without shebang/exec fails probe_python_version or is non-executable;
        # leaving .venv/bin empty simulates a broken/incomplete .venv directory missing its python binary.
        pass

    # Put a stub python3 shim on PATH that reports 3.13.5 so launch_workbench.sh falls back cleanly without touching host python
    fake_bin = tmp_path / "fake bin"
    fake_bin.mkdir()
    stub_py = fake_bin / "python3"
    stub_py.write_text(
        "#!/usr/bin/env bash\n"
        "if [[ \"$*\" == *\"sys.version_info\"* ]]; then\n"
        "  echo '3.13.5'\n"
        "  exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
        newline="\n",
    )
    os.chmod(stub_py, 0o755)

    # Convert Windows paths to POSIX-compatible path when invoking via Git Bash
    def _to_bash_path(p: Path) -> str:
        s = str(p)
        if sys.platform == "win32" and len(s) >= 2 and s[1] == ":":
            drive = s[0].lower()
            rest = s[2:].replace("\\", "/")
            return f"/{drive}{rest}"
        return s

    empty_home = tmp_path / "empty_home"
    empty_home.mkdir()
    env = os.environ.copy()
    env["HOME"] = _to_bash_path(empty_home)
    env["PATH"] = f"{_to_bash_path(fake_bin)}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

    res = subprocess.run(
        [
            bash_exe,
            _to_bash_path(fake_proj / "scripts" / "launch_workbench.sh"),
            "--check-only",
            "--port",
            "08000",
            "--max-port-attempts",
            "05",
            "--task-root",
            "work/card2-space-check",
            "--adapter-mode",
            "disabled",
        ],
        cwd=fake_proj,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        check=False,
    )
    assert res.returncode == 0, f"stderr={res.stderr}\nstdout={res.stdout}"
    marker = "launch-check-ok "
    line = next((ln for ln in res.stdout.splitlines() if marker in ln), None)
    assert line is not None, res.stdout
    payload = json.loads(line.split(marker, 1)[1])
    assert payload["port"] == 8000
    assert payload["max_port_attempts"] == 5
    assert payload["python_kind"] == "system-python"
    assert payload["python_version"] == "3.13.5"
    assert payload["needs_bootstrap"] is True
    assert "job workbench space dir" in payload["task_root"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell Release ZIP packaging test")
def test_build_release_zip_chinese_filename_nested_sh_and_testzip(tmp_path: Path) -> None:
    ps51 = _powershell51()
    src = tmp_path / "zh-src"
    (src / "config").mkdir(parents=True)
    (src / "docs").mkdir(parents=True)
    (src / "scripts" / "nested").mkdir(parents=True)
    shutil.copy2(RULES_PATH, src / "config" / "public_export_rules.json")
    shutil.copy2(ROOT / "LICENSE", src / "LICENSE")
    shutil.copy2(MACOS_COMMAND, src / "启动工作台.command")
    shutil.copy2(MACOS_SH, src / "scripts" / "launch_workbench.sh")
    (src / "README.md").write_text("# Clean\n", encoding="utf-8")
    (src / "docs" / "中文使用说明.md").write_text("# 中文文档\n离线打包验证。\n", encoding="utf-8")
    (src / "scripts" / "nested" / "helper.sh").write_text("#!/usr/bin/env bash\necho ok\n", encoding="utf-8", newline="\n")

    out_zip = tmp_path / "macos-zh-nested.zip"
    res = subprocess.run(
        [
            ps51,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(BUILD_SCRIPT),
            "-TargetPlatform",
            "macos",
            "-SourceRoot",
            str(src),
            "-OutputPath",
            str(out_zip),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
        check=False,
    )
    assert res.returncode == 0, f"stderr={res.stderr}\nstdout={res.stdout}"
    assert out_zip.is_file()

    with zipfile.ZipFile(out_zip, "r") as zf:
        assert zf.testzip() is None
        names = set(zf.namelist())
        assert "启动工作台.command" in names
        assert "docs/中文使用说明.md" in names
        assert "scripts/nested/helper.sh" in names

        zh_info = zf.getinfo("docs/中文使用说明.md")
        assert zh_info.create_system == 3
        assert ((zh_info.external_attr >> 16) & 0o777) == 0o644
        assert "中文文档" in zf.read("docs/中文使用说明.md").decode("utf-8")

        nested_sh = zf.getinfo("scripts/nested/helper.sh")
        assert nested_sh.create_system == 3
        assert ((nested_sh.external_attr >> 16) & 0o777) == 0o755
