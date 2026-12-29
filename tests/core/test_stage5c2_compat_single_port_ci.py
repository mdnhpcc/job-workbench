"""Stage 5C-2 tests: Windows PowerShell 5.1 fallback, loopback port security, SPA hosting, auto-port-fallback, .gitattributes, and CI."""

from __future__ import annotations

import shutil
import socket
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app import configure_frontend_spa
from backend.local_security import LocalSecurity, LocalSecurityMiddleware
from backend.runtime_config import load_runtime_config
from backend.server import _find_chrome_executable, _open_url_in_preferred_browser, find_available_port
from backend.settings.key_store import KeyStore, KeyStoreFailure

ROOT = Path(__file__).resolve().parents[2]


def _windows_powershell_51() -> str:
    found = shutil.which("powershell") or shutil.which("powershell.exe")
    assert found is not None, "Windows built-in powershell.exe must be available on Windows"
    return found


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell 5.1 only")
def test_set_private_acl_runs_cleanly_under_windows_powershell_51() -> None:
    config = load_runtime_config()
    target = config.runtime_root / f"ps51-acl-{uuid.uuid4().hex[:8]}" / "secrets"
    target.mkdir(parents=True, exist_ok=True)
    ps51 = _windows_powershell_51()
    script = ROOT / "scripts" / "set_private_acl.ps1"

    result = subprocess.run(
        [
            ps51,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-Directory",
            str(target),
            "-AllowedRoot",
            str(config.task_root),
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, f"stderr={result.stderr}\nstdout={result.stdout}"
    assert "private-acl-ok" in result.stdout
    assert "entries=2" in result.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell 5.1 fallback only")
def test_key_store_falls_back_to_powershell_51_when_pwsh_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    config = load_runtime_config()
    ps51 = _windows_powershell_51()
    seen_commands: list[list[str]] = []
    real_run = subprocess.run

    def fake_which(name: str) -> str | None:
        if name == "pwsh":
            return None
        if name in {"powershell", "powershell.exe"}:
            return ps51
        return shutil.which(name)

    def spy_run(cmd, *args, **kwargs):
        seen_commands.append([str(part) for part in cmd])
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr("backend.settings.key_store.shutil.which", fake_which)
    monkeypatch.setattr("backend.settings.key_store.subprocess.run", spy_run)

    secrets_dir = config.runtime_root / f"ks-ps51-{uuid.uuid4().hex[:8]}" / "secrets"
    store = KeyStore(secrets_dir, config.task_root, config.project_root)
    saved = store.save("sk-ps51-fallback-4321")
    assert saved == {"configured": True, "last_four": "4321", "status": "saved_unverified"}
    assert len(seen_commands) == 1
    assert seen_commands[0][0] == ps51
    assert "-ExecutionPolicy" in seen_commands[0]
    assert "Bypass" in seen_commands[0]
    assert store.delete()["configured"] is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell ACL failure path only")
def test_key_store_fails_when_no_powershell_executable_exists(monkeypatch: pytest.MonkeyPatch) -> None:
    config = load_runtime_config()
    monkeypatch.setattr("backend.settings.key_store.shutil.which", lambda _: None)
    secrets_dir = config.runtime_root / f"ks-noshell-{uuid.uuid4().hex[:8]}" / "secrets"
    store = KeyStore(secrets_dir, config.task_root, config.project_root)
    with pytest.raises(KeyStoreFailure, match="KEY_ACL_FAILED"):
        store.save("sk-no-shell-0000")


def test_local_security_port_parameter_and_env_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    sec_explicit = LocalSecurity.create(port=8005)
    assert "127.0.0.1:8005" in sec_explicit.allowed_hosts
    assert "127.0.0.1:8000" not in sec_explicit.allowed_hosts
    assert "http://127.0.0.1:8005" in sec_explicit.allowed_origins
    assert "http://127.0.0.1:5173" in sec_explicit.allowed_origins
    assert "http://127.0.0.1:8000" not in sec_explicit.allowed_origins

    monkeypatch.setenv("JOB_WORKBENCH_PORT", "8012")
    sec_env = LocalSecurity.create()
    assert "127.0.0.1:8012" in sec_env.allowed_hosts
    assert "http://127.0.0.1:8012" in sec_env.allowed_origins
    assert "127.0.0.1:8000" not in sec_env.allowed_hosts

    mini = FastAPI()
    mini.add_middleware(LocalSecurityMiddleware, security=sec_explicit)

    @mini.get("/health")
    def _health():
        return {"status": "ok"}

    with TestClient(mini, base_url="http://127.0.0.1:8005") as client:
        assert client.get("/health", headers={"origin": "http://127.0.0.1:8005"}).status_code == 200
        assert client.get("/health", headers={"host": "127.0.0.1:8000"}).status_code == 403
        assert client.get("/health", headers={"host": "evil.example:8005"}).status_code == 403
        assert client.get("/health", headers={"origin": "https://evil.example"}).status_code == 403

    for bad_port in (0, -1, 65536, True):
        with pytest.raises(ValueError):
            LocalSecurity.create(port=bad_port)  # type: ignore[arg-type]

    for bad_env in ("", "abc", "0", "70000", "-5"):
        monkeypatch.setenv("JOB_WORKBENCH_PORT", bad_env)
        with pytest.raises(ValueError):
            LocalSecurity.create()


def test_single_port_spa_hosting_serves_routes_assets_and_blocks_traversal(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<!doctype html><html><body>job-workbench-spa</body></html>", encoding="utf-8")
    (assets_dir / "app.js").write_text("console.log('ok');", encoding="utf-8")
    outside_secret = tmp_path / "secret.txt"
    outside_secret.write_text("do-not-leak", encoding="utf-8")

    sec = LocalSecurity.create(port=8007)
    spa_app = FastAPI()
    spa_app.add_middleware(LocalSecurityMiddleware, security=sec)

    @spa_app.get("/health")
    def _health():
        return {"status": "ok"}

    configure_frontend_spa(spa_app, dist_dir=dist_dir)

    with TestClient(spa_app, base_url="http://127.0.0.1:8007") as client:
        root_resp = client.get("/")
        assert root_resp.status_code == 200
        assert "job-workbench-spa" in root_resp.text

        board_resp = client.get("/board")
        assert board_resp.status_code == 200
        assert "job-workbench-spa" in board_resp.text

        asset_resp = client.get("/assets/app.js")
        assert asset_resp.status_code == 200
        assert "console.log('ok');" in asset_resp.text

        missing_asset = client.get("/assets/missing.js")
        assert missing_asset.status_code == 404
        assert missing_asset.json()["error"]["code"] == "NOT_FOUND"

        missing_api = client.get("/api/nonexistent")
        assert missing_api.status_code == 404
        assert missing_api.json()["error"]["code"] == "NOT_FOUND"
        assert "job-workbench-spa" not in missing_api.text

        for bad_path in ("/../pyproject.toml", "/%2e%2e/secret.txt", "/assets/%2e%2e/%2e%2e/secret.txt", "/..%5csecret.txt"):
            traversal = client.get(bad_path)
            assert traversal.status_code == 404, f"Expected 404 for {bad_path}, got {traversal.status_code}"
            assert "do-not-leak" not in traversal.text

    missing_dist_app = FastAPI()
    configure_frontend_spa(missing_dist_app, dist_dir=tmp_path / "missing-dist")
    with TestClient(missing_dist_app, base_url="http://testserver") as client:
        res = client.get("/")
        assert res.status_code == 404
        assert res.json()["error"]["code"] == "NOT_FOUND"


def test_find_available_port_skips_occupied_loopback_port_and_rejects_non_loopback() -> None:
    with pytest.raises(ValueError):
        find_available_port(host="0.0.0.0", preferred_port=18100, max_attempts=3)
    with pytest.raises(ValueError):
        find_available_port(host="192.168.1.10", preferred_port=18100, max_attempts=3)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            blocker.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        occupied_port = blocker.getsockname()[1]

        picked = find_available_port(host="127.0.0.1", preferred_port=occupied_port, max_attempts=10)
        assert picked > occupied_port
        assert picked < occupied_port + 10

        with pytest.raises(RuntimeError, match="NO_AVAILABLE_PORT"):
            find_available_port(host="127.0.0.1", preferred_port=occupied_port, max_attempts=1)


def test_gitattributes_and_github_actions_ci_are_configured() -> None:
    gitattributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    for required in (
        "pyproject.toml text eol=lf",
        "uv.lock text eol=lf",
        "frontend/package.json text eol=lf",
        "frontend/package-lock.json text eol=lf",
        "config/environment-manifest.json text eol=lf",
        "*.bat text eol=crlf",
        "*.pdf binary",
    ):
        assert required in gitattributes

    ci_path = ROOT / ".github" / "workflows" / "ci.yml"
    assert ci_path.is_file()
    ci_text = ci_path.read_text(encoding="utf-8")
    for required in (
        "push:",
        "pull_request:",
        "backend:",
        "windows-latest",
        "astral-sh/setup-uv",
        "uv sync --frozen",
        "frontend:",
        "ubuntu-latest",
        "working-directory: frontend",
        "npm ci",
        "npm run lint",
        "npm run typecheck",
        "npm run test",
        "npm run build",
    ):
        assert required in ci_text


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Chrome executable lookup path")
def test_open_url_in_preferred_browser_prefers_chrome_without_debug_flags(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    chrome_exe = tmp_path / "Google" / "Chrome" / "Application" / "chrome.exe"
    chrome_exe.parent.mkdir(parents=True)
    chrome_exe.write_text("stub", encoding="utf-8")

    monkeypatch.setattr("backend.server.shutil.which", lambda _: None)
    monkeypatch.delenv("ProgramFiles", raising=False)
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)
    monkeypatch.setenv("LocalAppData", str(tmp_path))
    assert _find_chrome_executable() == str(chrome_exe)

    popen_calls: list[tuple[list[str], dict[str, object]]] = []
    webbrowser_calls: list[str] = []

    def fake_popen(args, **kwargs):
        popen_calls.append((list(args), dict(kwargs)))
        return object()

    monkeypatch.setattr("backend.server.subprocess.Popen", fake_popen)
    monkeypatch.setattr("backend.server.webbrowser.open", lambda url: webbrowser_calls.append(url) or True)

    target_url = "http://127.0.0.1:8000"
    _open_url_in_preferred_browser(target_url)

    assert len(popen_calls) == 1
    cmd_args, cmd_kwargs = popen_calls[0]
    assert cmd_args == [str(chrome_exe), target_url]
    assert all("--remote-debugging-port" not in part and "chrome-cdp-profile" not in part for part in cmd_args)
    assert cmd_kwargs["stdin"] is subprocess.DEVNULL
    assert cmd_kwargs["stdout"] is subprocess.DEVNULL
    assert cmd_kwargs["stderr"] is subprocess.DEVNULL
    assert webbrowser_calls == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Chrome fallback path")
def test_open_url_in_preferred_browser_falls_back_to_webbrowser_when_missing_or_popen_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    webbrowser_calls: list[str] = []
    popen_calls: list[list[str]] = []

    monkeypatch.setattr("backend.server.shutil.which", lambda _: None)
    monkeypatch.delenv("ProgramFiles", raising=False)
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)
    monkeypatch.delenv("LocalAppData", raising=False)
    assert _find_chrome_executable() is None

    monkeypatch.setattr("backend.server.subprocess.Popen", lambda args, **kwargs: popen_calls.append(list(args)))
    monkeypatch.setattr("backend.server.webbrowser.open", lambda url: webbrowser_calls.append(url) or True)

    _open_url_in_preferred_browser("http://127.0.0.1:8001")
    assert popen_calls == []
    assert webbrowser_calls == ["http://127.0.0.1:8001"]

    monkeypatch.setattr("backend.server._find_chrome_executable", lambda: r"C:\Program Files\Google\Chrome\Application\chrome.exe")

    def failing_popen(args, **kwargs):
        raise OSError("cannot launch chrome")

    monkeypatch.setattr("backend.server.subprocess.Popen", failing_popen)
    _open_url_in_preferred_browser("http://127.0.0.1:8002")
    assert webbrowser_calls == ["http://127.0.0.1:8001", "http://127.0.0.1:8002"]
