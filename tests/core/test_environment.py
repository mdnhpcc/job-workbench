from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import fastapi
import httpx
import playwright
import pytest
import uvicorn


ROOT = Path(__file__).resolve().parents[2]
PWSH = Path(Path(sys.executable).anchor) / "Program Files" / "PowerShell" / "7" / "pwsh.exe"
if not PWSH.exists():
    PWSH = Path("pwsh.exe")
VERIFY_ENVIRONMENT = ROOT / "scripts" / "verify_environment.ps1"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_locked_python_versions_and_manifest_hashes():
    manifest = json.loads((ROOT / "config/environment-manifest.json").read_text(encoding="utf-8"))
    assert sys.version_info[:3] == (3, 13, 15)
    assert fastapi.__version__ == "0.141.1"
    assert uvicorn.__version__ == "0.53.0"
    assert pytest.__version__ == "9.1.1"
    assert httpx.__version__ == "0.28.1"
    assert playwright.__file__
    assert sha256(ROOT / "pyproject.toml") == manifest["locks"]["pyproject_sha256"]
    assert sha256(ROOT / "uv.lock") == manifest["locks"]["uv_lock_sha256"]


def test_sqlite_commit_rollback_and_close(tmp_path):
    database = tmp_path / "synthetic.sqlite3"
    connection = sqlite3.connect(database)
    connection.execute("create table synthetic_items (value text not null)")
    connection.execute("insert into synthetic_items values ('committed')")
    connection.commit()
    connection.execute("insert into synthetic_items values ('rolled-back')")
    connection.rollback()
    assert connection.execute("select value from synthetic_items").fetchall() == [("committed",)]
    connection.close()
    assert database.exists()


def test_environment_verifier_rejects_manifest_hash_drift_without_repair(tmp_path):
    source = ROOT / "config" / "environment-manifest.json"
    manifest = json.loads(source.read_text(encoding="utf-8"))
    manifest["locks"]["uv_lock_sha256"] = "0" * 64
    drifted = tmp_path / "environment-manifest-drifted.json"
    drifted.write_text(json.dumps(manifest), encoding="utf-8")
    before = sha256(drifted)
    result = subprocess.run(
        [str(PWSH), "-NoProfile", "-File", str(VERIFY_ENVIRONMENT), "-ManifestPath", str(drifted)],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert result.returncode != 0
    assert "LOCK_DRIFT" in result.stderr
    assert sha256(drifted) == before


def test_environment_verifier_rejects_transitive_npm_drift_without_repair():
    # Only the stage7a disposable reconstruction may alter an installed tree.
    rebuild_root = os.environ.get("JOB_WORKBENCH_REBUILD_ROOT")
    if not rebuild_root or ROOT != Path(rebuild_root).resolve():
        pytest.skip("requires disposable rebuild workspace (JOB_WORKBENCH_REBUILD_ROOT)")
    package = ROOT / "frontend" / "node_modules" / "picocolors"
    displaced = package.with_name("picocolors.stage1-drift")
    package_lock = ROOT / "frontend" / "package-lock.json"
    lock_before = sha256(package_lock)
    assert package.is_dir() and not displaced.exists()
    package.rename(displaced)
    try:
        result = subprocess.run(
            [str(PWSH), "-NoProfile", "-File", str(VERIFY_ENVIRONMENT)],
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=45,
        )
        assert result.returncode != 0
        assert "LOCK_DRIFT" in result.stderr
        assert not package.exists()
    finally:
        displaced.rename(package)
    assert sha256(package_lock) == lock_before
