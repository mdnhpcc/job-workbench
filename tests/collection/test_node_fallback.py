from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from backend.collection import runner
from backend.collection.connectors import native_cdp
from backend.collection.runner import CollectionRunner
from backend.preparation.service import PreparationService
from tests.support.collection_fixtures import repository, search, settings


def _write_manifest(project_root: Path, *, version: str = "24.21.0", path: str = "work/environment/node/node.exe", sha256: str = "a" * 64) -> Path:
    cfg = project_root / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    manifest = cfg / "environment-manifest.json"
    manifest.write_text(
        json.dumps({"node": {"version": version, "path": path, "executable_sha256": sha256}}),
        encoding="utf-8",
    )
    return manifest


def test_verified_node_prefers_valid_managed_binary_without_probing_system(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    managed = tmp_path / "work" / "environment" / "node" / "node.exe"
    managed.parent.mkdir(parents=True)
    managed.write_bytes(b"managed-node-binary")
    digest = hashlib.sha256(managed.read_bytes()).hexdigest()
    _write_manifest(tmp_path, path="work/environment/node/node.exe", sha256=digest)

    probed: list[bool] = []
    monkeypatch.setattr(native_cdp, "_discover_system_node", lambda *_a, **_kw: probed.append(True) or Path("unexpected"))

    assert native_cdp.verified_node(tmp_path) == managed
    assert probed == []


def test_verified_node_fails_closed_on_hash_manifest_or_path_tampering_even_with_system_node(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    system_node = tmp_path / "sys-node.exe"
    system_node.write_bytes(b"system-node")
    monkeypatch.setattr(native_cdp, "_system_node_candidates", lambda *_a, **_kw: [system_node])
    monkeypatch.setattr(native_cdp, "_verify_system_node_binary", lambda *_a, **_kw: True)

    managed = tmp_path / "work" / "environment" / "node" / "node.exe"
    managed.parent.mkdir(parents=True)
    managed.write_bytes(b"tampered-managed-binary")

    # 1. Hash mismatch on existing managed binary MUST fail closed
    _write_manifest(tmp_path, path="work/environment/node/node.exe", sha256="0" * 64)
    with pytest.raises(ValueError, match="NODE_HASH_MISMATCH"):
        native_cdp.verified_node(tmp_path)

    # 2. Invalid manifest version MUST fail closed
    _write_manifest(tmp_path, version="18.0.0", path="work/environment/node/node.exe", sha256="0" * 64)
    with pytest.raises(ValueError, match="NODE_MANIFEST_INVALID"):
        native_cdp.verified_node(tmp_path)

    # 3. Invalid manifest hash format MUST fail closed
    _write_manifest(tmp_path, version="24.21.0", path="work/environment/node/node.exe", sha256="not-a-sha")
    with pytest.raises(ValueError, match="NODE_MANIFEST_INVALID"):
        native_cdp.verified_node(tmp_path)

    # 4. Path escaping project root MUST fail closed
    _write_manifest(tmp_path, version="24.21.0", path="../outside.exe", sha256="a" * 64)
    with pytest.raises(ValueError, match="PATH_OUTSIDE_PROJECT"):
        native_cdp.verified_node(tmp_path)

    # 5. Corrupt manifest JSON MUST fail closed
    (tmp_path / "config" / "environment-manifest.json").write_text("{corrupt", encoding="utf-8")
    with pytest.raises(ValueError, match="NODE_ENVIRONMENT_INVALID"):
        native_cdp.verified_node(tmp_path)


def test_verified_node_falls_back_to_compatible_system_node_when_managed_absent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_manifest(tmp_path, path="work/environment/node/node-v24.21.0-win-x64/node.exe", sha256="a" * 64)
    old_node = tmp_path / "node20.exe"
    good_node = tmp_path / "node22.exe"
    old_node.write_bytes(b"old")
    good_node.write_bytes(b"good")

    monkeypatch.setattr(native_cdp, "_system_node_candidates", lambda *_a, **_kw: [old_node, good_node])
    monkeypatch.setattr(native_cdp, "_verify_system_node_binary", lambda p: p == good_node)

    assert native_cdp.verified_node(tmp_path) == good_node

    # Also works when manifest itself is absent
    (tmp_path / "config" / "environment-manifest.json").unlink()
    assert native_cdp.verified_node(tmp_path) == good_node


def test_verified_node_reports_missing_vs_unsupported_system_node(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_manifest(tmp_path, path="work/environment/node/node-v24.21.0-win-x64/node.exe", sha256="a" * 64)

    monkeypatch.setattr(native_cdp, "_system_node_candidates", lambda *_a, **_kw: [])
    with pytest.raises(ValueError, match="NODE_ENVIRONMENT_INVALID"):
        native_cdp.verified_node(tmp_path)

    old_node = tmp_path / "node18.exe"
    old_node.write_bytes(b"old")
    monkeypatch.setattr(native_cdp, "_system_node_candidates", lambda *_a, **_kw: [old_node])
    monkeypatch.setattr(native_cdp, "_verify_system_node_binary", lambda _p: False)
    with pytest.raises(ValueError, match="NODE_VERSION_UNSUPPORTED"):
        native_cdp.verified_node(tmp_path)


def test_system_node_candidates_excludes_project_managed_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if os.name == "nt":
        managed = tmp_path / "work" / "environment" / "node" / "node.exe"
        managed.parent.mkdir(parents=True)
        managed.write_bytes(b"managed")

        external = tmp_path / "external" / "nodejs" / "node.exe"
        external.parent.mkdir(parents=True)
        external.write_bytes(b"external")

        monkeypatch.setattr(native_cdp.shutil, "which", lambda _name: str(managed))
        monkeypatch.setenv("ProgramFiles", str(tmp_path / "external"))
        monkeypatch.setenv("PROGRAMFILES", str(tmp_path / "external"))
        monkeypatch.delenv("ProgramFiles(x86)", raising=False)
        monkeypatch.delenv("PROGRAMFILES(X86)", raising=False)
        monkeypatch.delenv("LOCALAPPDATA", raising=False)
        monkeypatch.delenv("NVM_SYMLINK", raising=False)

        candidates = native_cdp._system_node_candidates(tmp_path)
        assert managed.resolve() not in candidates
        assert external.resolve() in candidates
    elif sys.platform == "darwin":
        managed = tmp_path / "work" / "environment" / "node" / "node"
        managed.parent.mkdir(parents=True)
        managed.write_bytes(b"managed")

        fake_home = tmp_path / "fakehome"
        external = fake_home / ".volta" / "bin" / "node"
        external.parent.mkdir(parents=True)
        external.write_bytes(b"external")

        monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
        monkeypatch.setattr(native_cdp.shutil, "which", lambda _name: str(managed))

        candidates = native_cdp._system_node_candidates(tmp_path)
        assert managed.resolve() not in candidates
        assert external.resolve() in candidates
    else:
        managed = tmp_path / "work" / "environment" / "node" / "node"
        managed.parent.mkdir(parents=True)
        managed.write_bytes(b"managed")

        external = tmp_path / "external" / "bin" / "node"
        external.parent.mkdir(parents=True)
        external.write_bytes(b"external")

        monkeypatch.setattr(native_cdp.shutil, "which", lambda _name: str(managed))
        assert managed.resolve() not in native_cdp._system_node_candidates(tmp_path)
        monkeypatch.setattr(native_cdp.shutil, "which", lambda _name: str(external))
        assert external.resolve() in native_cdp._system_node_candidates(tmp_path)


def test_verify_system_node_binary_version_and_websocket_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    native_cdp._SYSTEM_NODE_PROBE_CACHE.clear()
    real_node = native_cdp.verified_node()
    assert native_cdp._verify_system_node_binary(real_node) is True

    fake_old = tmp_path / "fake-old-node.exe"
    fake_old.write_bytes(b"1")
    fake_no_ws = tmp_path / "fake-no-ws-node.exe"
    fake_no_ws.write_bytes(b"22")
    fake_ok = tmp_path / "fake-v22-node.exe"
    fake_ok.write_bytes(b"222")

    def fake_run(cmd, **_kw):
        exe = Path(cmd[0]).name
        if exe == "fake-old-node.exe":
            return subprocess.CompletedProcess(cmd, 0, stdout=b'{"v":"20.18.0","ws":true}')
        if exe == "fake-no-ws-node.exe":
            return subprocess.CompletedProcess(cmd, 0, stdout=b'{"v":"22.12.0","ws":false}')
        return subprocess.CompletedProcess(cmd, 0, stdout=b'{"v":"22.12.0","ws":true}')

    monkeypatch.setattr(native_cdp.subprocess, "run", fake_run)
    assert native_cdp._verify_system_node_binary(fake_old) is False
    assert native_cdp._verify_system_node_binary(fake_no_ws) is False
    assert native_cdp._verify_system_node_binary(fake_ok) is True


@pytest.mark.parametrize("err_code", ["NODE_ENVIRONMENT_INVALID", "NODE_VERSION_UNSUPPORTED"])
def test_collection_runner_surfaces_node_environment_stop_reason(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    err_code: str,
) -> None:
    def _raise_node(*_a, **_kw):
        raise ValueError(err_code)

    monkeypatch.setattr(native_cdp, "verified_node", _raise_node)
    monkeypatch.setattr(runner, "ChromeConnector", native_cdp.NativeChromeConnector)
    repo = repository(tmp_path)
    task_id = repo.create_task(
        "local-basic",
        {**search(), "connector_mode": "chrome", "cdp_url": "http://127.0.0.1:9223"},
        settings(max_batches_per_combo=1, delay_multiplier=1),
    )
    task = CollectionRunner(repo, PreparationService(repo.path)).run(task_id)
    assert task["status"] == "failed"
    assert task["stop_reason"] == err_code


def test_verified_node_falls_back_to_portable_playwright_node_when_managed_and_system_absent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_manifest(tmp_path, path="work/environment/node/node-v24.21.0-win-x64/node.exe", sha256="a" * 64)
    node_name = "node.exe" if native_cdp.os.name == "nt" else "node"
    portable_node = tmp_path / "runtime" / "py" / "Lib" / "site-packages" / "playwright" / "driver" / node_name
    portable_node.parent.mkdir(parents=True)
    portable_node.write_bytes(b"portable-playwright-node-24")

    monkeypatch.setattr(native_cdp, "_system_node_candidates", lambda *_a, **_kw: [])
    monkeypatch.setattr(native_cdp, "_verify_system_node_binary", lambda p: p.resolve() == portable_node.resolve())

    resolved = native_cdp.verified_node(tmp_path)
    assert resolved == portable_node.resolve()


def test_verified_node_fails_closed_on_tampered_managed_binary_even_with_portable_playwright_node(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    managed = tmp_path / "work" / "environment" / "node" / "node.exe"
    managed.parent.mkdir(parents=True)
    managed.write_bytes(b"tampered-managed-node")
    _write_manifest(tmp_path, path="work/environment/node/node.exe", sha256="0" * 64)

    node_name = "node.exe" if native_cdp.os.name == "nt" else "node"
    portable_node = tmp_path / "runtime" / "py" / "Lib" / "site-packages" / "playwright" / "driver" / node_name
    portable_node.parent.mkdir(parents=True)
    portable_node.write_bytes(b"portable-playwright-node-24")

    monkeypatch.setattr(native_cdp, "_system_node_candidates", lambda *_a, **_kw: [])
    monkeypatch.setattr(native_cdp, "_verify_system_node_binary", lambda *_a, **_kw: True)

    with pytest.raises(ValueError, match="NODE_HASH_MISMATCH"):
        native_cdp.verified_node(tmp_path)


def test_verified_node_prefers_compatible_system_node_over_portable_and_rejects_old_portable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_manifest(tmp_path, path="work/environment/node/node-v24.21.0-win-x64/node.exe", sha256="a" * 64)
    node_name = "node.exe" if native_cdp.os.name == "nt" else "node"
    sys_node = tmp_path / "external-sys-node.exe"
    sys_node.write_bytes(b"sys-node-22")
    portable_node = tmp_path / "runtime" / "py" / "Lib" / "site-packages" / "playwright" / "driver" / node_name
    portable_node.parent.mkdir(parents=True)
    portable_node.write_bytes(b"portable-node-24")

    # 1. Compatible system Node takes priority over portable Playwright Node
    monkeypatch.setattr(native_cdp, "_system_node_candidates", lambda *_a, **_kw: [sys_node])
    monkeypatch.setattr(native_cdp, "_verify_system_node_binary", lambda *_a, **_kw: True)
    assert native_cdp.verified_node(tmp_path) == sys_node

    # 2. If system Node is incompatible (<22) and portable Node is compatible, falls back to portable
    monkeypatch.setattr(native_cdp, "_verify_system_node_binary", lambda p: p.resolve() == portable_node.resolve())
    assert native_cdp.verified_node(tmp_path) == portable_node.resolve()

    # 3. If no system Node and portable Node fails >=22/WebSocket check -> NODE_VERSION_UNSUPPORTED
    monkeypatch.setattr(native_cdp, "_system_node_candidates", lambda *_a, **_kw: [])
    monkeypatch.setattr(native_cdp, "_verify_system_node_binary", lambda *_a, **_kw: False)
    with pytest.raises(ValueError, match="NODE_VERSION_UNSUPPORTED"):
        native_cdp.verified_node(tmp_path)


def test_portable_playwright_node_candidates_never_includes_work_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    node_name = "node.exe" if native_cdp.os.name == "nt" else "node"
    managed_venv_py = tmp_path / "work" / "environment" / "venv" / "Scripts" / "python.exe"
    managed_venv_py.parent.mkdir(parents=True)
    managed_venv_py.write_bytes(b"py")
    managed_pw_node = tmp_path / "work" / "environment" / "venv" / "Scripts" / "Lib" / "site-packages" / "playwright" / "driver" / node_name
    managed_pw_node.parent.mkdir(parents=True)
    managed_pw_node.write_bytes(b"managed-pw-node")

    monkeypatch.setattr(native_cdp.sys, "executable", str(managed_venv_py))
    candidates = native_cdp._portable_playwright_node_candidates(tmp_path)
    assert managed_pw_node.resolve() not in candidates
    assert candidates == []
