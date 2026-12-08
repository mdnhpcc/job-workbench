"""Stage 5C-3 tests: Windows launcher, Release ZIP hygiene, portable notice guard, clean-extract launch, screenshots, and README."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import zipfile

from PIL import Image
import pytest

ROOT = Path(__file__).resolve().parents[2]

SCREENSHOT_FILES = (
    "docs/screenshots/01-overview.png",
    "docs/screenshots/02-board-batch-greeting.png",
    "docs/screenshots/03-job-workspace-drawer.png",
    "docs/screenshots/04-settings-chrome-guide.png",
)


def _powershell51() -> str:
    found = shutil.which("powershell") or shutil.which("powershell.exe")
    assert found is not None, "Windows PowerShell 5.1 (powershell.exe) must be available on Windows"
    return found


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def test_launcher_bat_and_ps51_syntax_and_check_only() -> None:
    bat_path = ROOT / "启动工作台.bat"
    assert bat_path.is_file()
    raw_bat = bat_path.read_bytes()
    assert not raw_bat.startswith(b"\xef\xbb\xbf"), "Batch file must not start with UTF-8 BOM"
    assert b"\r\n" in raw_bat and b"\n" not in raw_bat.replace(b"\r\n", b""), "启动工作台.bat must use CRLF line endings"
    bat_text = raw_bat.decode("utf-8")
    assert "launch_workbench.ps1" in bat_text
    assert "pwsh.exe" in bat_text
    assert "powershell.exe" in bat_text
    assert "pause" in bat_text.lower()

    ps51 = _powershell51()
    for rel in ("scripts/launch_workbench.ps1", "scripts/build_release_zip.ps1"):
        script_path = ROOT / rel
        assert script_path.is_file()
        parse_cmd = (
            "$tokens=$null;$errs=$null;"
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{str(script_path)}',[ref]$tokens,[ref]$errs);"
            "if($errs.Count -gt 0){$errs | ForEach-Object{[Console]::Error.WriteLine($_.Message)}; exit 1}"
        )
        res = subprocess.run([ps51, "-NoProfile", "-Command", parse_cmd], capture_output=True, text=True, timeout=20, check=False)
        assert res.returncode == 0, f"PS 5.1 parse error in {rel}: {res.stderr}\n{res.stdout}"

    check_res = subprocess.run(
        [
            ps51,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "scripts/launch_workbench.ps1"),
            "-CheckOnly",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        check=False,
    )
    assert check_res.returncode == 0, f"stderr={check_res.stderr}\nstdout={check_res.stdout}"
    marker = "launch-check-ok "
    line = next((ln for ln in check_res.stdout.splitlines() if marker in ln), None)
    assert line is not None, f"Missing launch-check-ok output: {check_res.stdout}"
    payload = json.loads(line.split(marker, 1)[1])
    assert payload["status"] == "ok"
    assert payload["adapter_mode"] == "production"
    assert Path(payload["frontend_dist"]).name == "index.html"

    disabled_res = subprocess.run(
        [
            ps51,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "scripts/launch_workbench.ps1"),
            "-CheckOnly",
            "-AdapterMode",
            "disabled",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        check=False,
    )
    assert disabled_res.returncode == 0, f"stderr={disabled_res.stderr}\nstdout={disabled_res.stdout}"
    disabled_line = next((ln for ln in disabled_res.stdout.splitlines() if marker in ln), None)
    assert disabled_line is not None, f"Missing launch-check-ok output: {disabled_res.stdout}"
    disabled_payload = json.loads(disabled_line.split(marker, 1)[1])
    assert disabled_payload["status"] == "ok"
    assert disabled_payload["adapter_mode"] == "disabled"


def test_release_zip_hygiene_and_clean_extract_single_port_launch(tmp_path: Path) -> None:
    ps51 = _powershell51()
    zip_path = tmp_path / "job-workbench-release.zip"
    build_res = subprocess.run(
        [
            ps51,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "scripts/build_release_zip.ps1"),
            "-OutputPath",
            str(zip_path),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert build_res.returncode == 0, f"stderr={build_res.stderr}\nstdout={build_res.stdout}"
    assert zip_path.is_file()

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = {name.replace("\\", "/") for name in zf.namelist()}
        for required in (
            "启动工作台.bat",
            "LICENSE",
            "README.md",
            "pyproject.toml",
            "uv.lock",
            "backend/app.py",
            "backend/server.py",
            "frontend/dist/index.html",
            "docs/third-party-notices.md",
            "scripts/launch_workbench.ps1",
            "templates/resume_v1.html",
            "templates/resume_visual_master_v2.html",
            "config/environment-manifest.json",
            *SCREENSHOT_FILES,
        ):
            assert required in names, f"Missing expected entry in Release ZIP: {required}"

        forbidden_prefixes = (
            "work/",
            ".git/",
            "outputs/",
            "frontend/node_modules/",
            "docs/harness/",
            "docs/archive/",
        )
        forbidden_exact = {
            "AGENTS.md",
            "scripts/ag_harness.py",
            "config/ag_harness_routing.json",
            "tests/test_ag_harness.py",
            "tests/test_ag_harness_docs.py",
        }
        for name in names:
            assert not name.startswith(forbidden_prefixes), f"Forbidden prefix in ZIP: {name}"
            assert name not in forbidden_exact, f"Forbidden file in ZIP: {name}"
            assert "/__pycache__/" not in f"/{name}", f"__pycache__ leaked into ZIP: {name}"
            assert not name.endswith((".pyc", ".pyo", ".db", ".sqlite", ".sqlite3", ".ttf", ".ttc")), (
                f"Forbidden extension in ZIP: {name}"
            )
            assert not name.endswith("provider-api-key.json"), f"Secret leaked into ZIP: {name}"

        zip_readme = zf.read("README.md").decode("utf-8")
        assert "AGENTS.md" not in zip_readme
        assert "release-strip-start" not in zip_readme

        extract_dir = tmp_path / "extracted"
        zf.extractall(extract_dir)

    task_root = extract_dir / "work" / "local-workbench"
    runtime_root = task_root / "runtime"
    runtime_root.mkdir(parents=True, exist_ok=True)
    port = _free_loopback_port()

    env = os.environ.copy()
    env["JOB_WORKBENCH_TASK_ROOT"] = str(task_root)
    env["JOB_WORKBENCH_RUNTIME_ROOT"] = str(runtime_root)
    env["JOB_WORKBENCH_ADAPTER_MODE"] = "disabled"
    env["PYTHONPATH"] = str(extract_dir)
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "backend.server",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--max-port-attempts",
            "1",
        ],
        cwd=str(extract_dir),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 20.0
        healthy = False
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1.0) as resp:
                    if resp.status == 200 and json.loads(resp.read().decode("utf-8"))["status"] == "ok":
                        healthy = True
                        break
            except Exception:
                time.sleep(0.2)
        assert healthy, f"Extracted ZIP server failed health check on port {port} (rc={proc.poll()})"

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2.0) as root_resp:
            assert root_resp.status == 200
            html = root_resp.read().decode("utf-8")
            assert "<html" in html.lower()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def test_portable_release_notice_guard_fails_closed_when_licenses_missing(tmp_path: Path) -> None:
    ps51 = _powershell51()
    incomplete_root = tmp_path / "incomplete-notices"
    (incomplete_root / "docs").mkdir(parents=True)
    (incomplete_root / "docs" / "third-party-notices.md").write_text("# incomplete\n", encoding="utf-8")
    zip_out = tmp_path / "should-not-exist.zip"

    res = subprocess.run(
        [
            ps51,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "scripts/build_release_zip.ps1"),
            "-OutputPath",
            str(zip_out),
            "-IncludePortableRuntime",
            "-LicenseAuditRoot",
            str(incomplete_root),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        check=False,
    )
    assert res.returncode != 0
    assert "LICENSE_NOTICE_MISSING" in (res.stderr + res.stdout)
    assert not zip_out.exists()


def test_screenshots_readme_and_third_party_notices_are_valid_and_desensitized() -> None:
    for rel in SCREENSHOT_FILES:
        path = ROOT / rel
        assert path.is_file(), f"Missing screenshot: {rel}"
        with Image.open(path) as img:
            width, height = img.size
            assert img.format == "PNG", f"Expected PNG for {rel}, got {img.format}"
            assert width >= 800 and height >= 500, f"Screenshot {rel} too small: {width}x{height}"

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    if (ROOT / "AGENTS.md").is_file():
        assert "[AGENTS.md](AGENTS.md)" in readme
    else:
        assert "AGENTS.md" not in readme
        assert "release-strip-start" not in readme
    for rel in SCREENSHOT_FILES:
        assert rel in readme, f"README.md missing screenshot reference: {rel}"

    for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", readme):
        clean_target = target.split("#", 1)[0].strip()
        if not clean_target or "://" in clean_target:
            continue
        assert (ROOT / clean_target).resolve().exists(), f"Broken README link: {target}"

    notices = (ROOT / "docs/third-party-notices.md").read_text(encoding="utf-8")
    for token in (
        "Microsoft YaHei",
        "SIL Open Font License 1.1",
        "GPL-2.0",
        "https://poppler.freedesktop.org/",
        "Chromium",
        "ESLint",
        "Prettier",
        "eslint-config-prettier",
    ):
        assert token in notices, f"Missing notice token {token!r} in docs/third-party-notices.md"

    user_path_re = re.compile(r"[A-Za-z]:[/\\]Users[/\\][^/\\<>\"'\s]+")
    qq_email_re = re.compile(r"\b\d{7,12}@qq\.com\b", re.IGNORECASE)
    for rel in (
        "README.md",
        "启动工作台.bat",
        "scripts/launch_workbench.ps1",
        "scripts/build_release_zip.ps1",
        "docs/third-party-notices.md",
        "docs/environment.md",
    ):
        text = (ROOT / rel).read_text(encoding="utf-8-sig")
        assert not qq_email_re.search(text), f"Personal QQ email leak in {rel}"
        for match in user_path_re.finditer(text):
            low = match.group(0).lower()
            assert any(tok in low for tok in ("<user>", "placeholder", "example")), f"User path leak in {rel}: {low}"


def test_connectivity_mode_disabled_guidance_mentions_launcher_and_production() -> None:
    from backend.settings.connectivity import test_deepseek_api_key as probe_deepseek_api_key

    res = probe_deepseek_api_key(
        adapter_mode="disabled",
        key_reader=lambda: "sk-test-1234",
    )
    assert res["ok"] is False
    assert res["status"] == "mode_disabled"
    assert "当前运行模式为「已禁用」" in res["message"]
    assert "启动工作台.bat" in res["message"]
    assert "production" in res["message"]
