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
    "docs/screenshots/03-resume-workspace.png",
    "docs/screenshots/04-review-detail.png",
    "docs/screenshots/05-candidate-facts.png",
    "docs/screenshots/06-mock-interview.png",
    "docs/screenshots/07-diagnostics.png",
    "docs/screenshots/08-interview-records.png",
)

DEMO_GIF_FILE = "docs/screenshots/demo-workflow.gif"
MAX_DEMO_GIF_BYTES = 3 * 1024 * 1024

DEPRECATED_SCREENSHOT_FILES = (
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
    assert (ROOT / "scripts/launch_workbench.ps1").read_bytes().startswith(b"\xef\xbb\xbf"), (
        "scripts/launch_workbench.ps1 must keep UTF-8 BOM for Windows PowerShell 5.1"
    )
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

    pwsh_exe = shutil.which("pwsh") or shutil.which("pwsh.exe")
    if pwsh_exe:
        parse_pwsh = (
            "$tokens=$null;$errs=$null;"
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{str(ROOT / 'scripts/launch_workbench.ps1')}',[ref]$tokens,[ref]$errs);"
            "if($errs.Count -gt 0){$errs | ForEach-Object{[Console]::Error.WriteLine($_.Message)}; exit 1}"
        )
        pwsh_res = subprocess.run([pwsh_exe, "-NoProfile", "-Command", parse_pwsh], capture_output=True, text=True, timeout=20, check=False)
        assert pwsh_res.returncode == 0, f"pwsh 7 parse error: {pwsh_res.stderr}\n{pwsh_res.stdout}"


def test_launcher_rejects_unsupported_python_versions_and_missing_env_without_side_effects(tmp_path: Path) -> None:
    ps51 = _powershell51()
    fake_project = tmp_path / "clean-proj"
    (fake_project / "scripts").mkdir(parents=True)
    (fake_project / "frontend" / "dist").mkdir(parents=True)
    shutil.copy2(ROOT / "scripts/launch_workbench.ps1", fake_project / "scripts/launch_workbench.ps1")
    shutil.copy2(ROOT / "pyproject.toml", fake_project / "pyproject.toml")
    (fake_project / "frontend" / "dist" / "index.html").write_text("<html></html>", encoding="utf-8")

    system32 = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32")
    base_env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        not in {
            "PYTHONPATH",
            "JOB_WORKBENCH_ADAPTER_MODE",
            "JOB_WORKBENCH_TASK_ROOT",
            "JOB_WORKBENCH_RUNTIME_ROOT",
            "PLAYWRIGHT_BROWSERS_PATH",
        }
    }

    def run_check(fake_bin: Path) -> subprocess.CompletedProcess[str]:
        env = dict(base_env)
        env["PATH"] = f"{fake_bin}{os.pathsep}{system32}"
        return subprocess.run(
            [
                ps51,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(fake_project / "scripts/launch_workbench.ps1"),
                "-CheckOnly",
            ],
            cwd=fake_project,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )

    # 1. Missing both uv and system python -> ENV_NOT_READY with guidance
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    missing_res = run_check(empty_bin)
    assert missing_res.returncode != 0
    assert "ENV_NOT_READY" in missing_res.stderr
    assert "3.11" in missing_res.stderr
    assert "winget" in missing_res.stderr
    assert not (fake_project / ".venv").exists()

    # 2. Unsupported system Python (<3.11 and >=3.15) -> PYTHON_VERSION_UNSUPPORTED, no .venv created
    for bad_ver in ("3.10.14", "3.15.0"):
        bad_bin = tmp_path / f"bin-{bad_ver}"
        bad_bin.mkdir()
        (bad_bin / "python.cmd").write_text(f"@echo off\r\necho {bad_ver}\r\nexit /b 0\r\n", encoding="ascii")
        bad_res = run_check(bad_bin)
        assert bad_res.returncode != 0, f"expected failure for Python {bad_ver}"
        assert "PYTHON_VERSION_UNSUPPORTED" in bad_res.stderr
        assert bad_ver in bad_res.stderr
        assert not (fake_project / ".venv").exists()

    # 3. Supported system Python (3.12.8) missing runtime deps -> CheckOnly reports needs_bootstrap=true without side effects
    #    and enforces PYTHONNOUSERSITE=1 during the dependency probe itself.
    ok_bin = tmp_path / "bin-3.12.8"
    ok_bin.mkdir()
    (ok_bin / "python.cmd").write_text(
        "@echo off\r\n"
        "if not \"%PYTHONNOUSERSITE%\"==\"1\" (echo MISSING_NOUSERSITE 1>&2 & exit /b 9)\r\n"
        "echo %* | findstr /C:\"sys.version_info\" >nul\r\n"
        "if %errorlevel%==0 (echo 3.12.8 & exit /b 0)\r\n"
        "exit /b 1\r\n",
        encoding="ascii",
    )
    ok_res = run_check(ok_bin)
    assert ok_res.returncode == 0, f"stderr={ok_res.stderr}\nstdout={ok_res.stdout}"
    line = next((ln for ln in ok_res.stdout.splitlines() if "launch-check-ok " in ln), None)
    assert line is not None
    payload = json.loads(line.split("launch-check-ok ", 1)[1])
    assert payload["python_kind"] == "system-python"
    assert payload["python_version"] == "3.12.8"
    assert payload["needs_bootstrap"] is True
    assert payload["adapter_mode"] == "production"
    assert not (fake_project / ".venv").exists()


def test_launcher_pypi_mirror_fallback_and_cleanup_for_uv_and_system_python(tmp_path: Path) -> None:
    ps51 = _powershell51()
    system32 = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32")
    mirror_url = "https://pypi.tuna.tsinghua.edu.cn/simple"

    base_env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        not in {
            "PYTHONPATH",
            "JOB_WORKBENCH_ADAPTER_MODE",
            "JOB_WORKBENCH_TASK_ROOT",
            "JOB_WORKBENCH_RUNTIME_ROOT",
            "PLAYWRIGHT_BROWSERS_PATH",
        }
    }

    def make_fake_project(name: str, *, include_lock: bool = True) -> Path:
        proj = tmp_path / name
        (proj / "scripts").mkdir(parents=True)
        (proj / "frontend" / "dist").mkdir(parents=True)
        (proj / "backend").mkdir(parents=True)
        shutil.copy2(ROOT / "scripts/launch_workbench.ps1", proj / "scripts/launch_workbench.ps1")
        shutil.copy2(ROOT / "pyproject.toml", proj / "pyproject.toml")
        if include_lock:
            shutil.copy2(ROOT / "uv.lock", proj / "uv.lock")
        (proj / "frontend" / "dist" / "index.html").write_text("<html></html>", encoding="utf-8")
        (proj / "backend" / "__init__.py").write_text("", encoding="utf-8")
        (proj / "backend" / "server.py").write_text("print('STUB_SERVER_OK')\n", encoding="utf-8")
        return proj

    def run_launcher(proj: Path, fake_bin: Path, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        env = dict(base_env)
        env["PATH"] = f"{fake_bin}{os.pathsep}{system32}"
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [
                ps51,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(proj / "scripts/launch_workbench.ps1"),
                "-NoBrowser",
            ],
            cwd=proj,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )

    # 1. uv path: first sync (official PyPI) fails -> auto-retries with Tsinghua mirror -> succeeds.
    uv_proj = make_fake_project("uv-mirror-ok")
    uv_bin = tmp_path / "uv-bin-ok"
    uv_bin.mkdir()
    uv_log = tmp_path / "uv-ok.log"
    (uv_bin / "uv.cmd").write_text(
        "@echo off\r\n"
        f"echo %*>>\"{uv_log}\"\r\n"
        "if \"%1\"==\"run\" (echo UV_STUB_SERVER_OK & exit /b 0)\r\n"
        f"echo %* | findstr /C:\"--default-index {mirror_url}\" >nul\r\n"
        "if %errorlevel%==0 exit /b 0\r\n"
        "echo simulated official pypi failure 1>&2\r\n"
        "exit /b 1\r\n",
        encoding="ascii",
    )
    uv_ok = run_launcher(uv_proj, uv_bin)
    assert uv_ok.returncode == 0, f"stderr={uv_ok.stderr}\nstdout={uv_ok.stdout}"
    assert "官方 PyPI 源同步失败，正在自动切换清华镜像源重试" in uv_ok.stdout
    assert "UV_STUB_SERVER_OK" in uv_ok.stdout
    uv_calls = [ln.strip() for ln in uv_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(uv_calls) == 3, f"unexpected uv calls: {uv_calls}"
    assert uv_calls[0].startswith("sync --frozen --no-dev") and "--default-index" not in uv_calls[0]
    assert f"--default-index {mirror_url}" in uv_calls[1]
    assert uv_calls[2].startswith("run --no-dev python -m backend.server")

    # 2. uv path: both official and mirror fail -> cleans partial .venv and exits 2 (ENV_BOOTSTRAP_FAILED).
    uv_fail_proj = make_fake_project("uv-mirror-fail")
    uv_fail_bin = tmp_path / "uv-bin-fail"
    uv_fail_bin.mkdir()
    uv_fail_log = tmp_path / "uv-fail.log"
    (uv_fail_bin / "uv.cmd").write_text(
        "@echo off\r\n"
        f"echo %*>>\"{uv_fail_log}\"\r\n"
        "if not exist \".venv\" mkdir \".venv\"\r\n"
        "echo partial>\".venv\\partial.txt\"\r\n"
        "exit /b 1\r\n",
        encoding="ascii",
    )
    uv_fail = run_launcher(uv_fail_proj, uv_fail_bin)
    assert uv_fail.returncode == 2, f"stderr={uv_fail.stderr}\nstdout={uv_fail.stdout}"
    assert "ENV_BOOTSTRAP_FAILED" in uv_fail.stderr
    assert f"--default-index {mirror_url}" in uv_fail.stderr
    assert not (uv_fail_proj / ".venv").exists()
    uv_fail_calls = [ln.strip() for ln in uv_fail_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(uv_fail_calls) == 2

    # 3. system-python path: pip install fails on official PyPI -> retries with Tsinghua mirror -> succeeds.
    base_py = Path(getattr(sys, "_base_executable", "") or "")
    if not base_py.is_file():
        base_py = Path(sys.base_prefix) / "python.exe"
    if not base_py.is_file():
        base_py = Path(sys.executable)

    fake_py_helper = tmp_path / "fake_sys_python.py"
    fake_py_helper.write_text(
        "import os, subprocess, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "if len(args) >= 2 and args[0] == '-c':\n"
        "    if 'sys.version_info' in args[1]:\n"
        "        print('3.12.8')\n"
        "        raise SystemExit(0)\n"
        "    raise SystemExit(1)\n"
        "if len(args) >= 3 and args[0] == '-m' and args[1] == 'venv':\n"
        "    target = Path(args[2])\n"
        "    subprocess.run([os.environ['TEST_BASE_PYTHON'], '-m', 'venv', '--without-pip', str(target)], check=True)\n"
        "    sp = target / 'Lib' / 'site-packages'\n"
        "    pip_dir = sp / 'pip'\n"
        "    pip_dir.mkdir(parents=True, exist_ok=True)\n"
        "    (pip_dir / '__init__.py').write_text('', encoding='utf-8')\n"
        "    (pip_dir / '__main__.py').write_text(\n"
        "        'import json, os, sys\\n'\n"
        "        'from pathlib import Path\\n'\n"
        "        'log_path = Path(os.environ[\"TEST_PIP_LOG\"])\\n'\n"
        "        'with log_path.open(\"a\", encoding=\"utf-8\") as f:\\n'\n"
        "        '    f.write(json.dumps(sys.argv[1:]) + \"\\\\n\")\\n'\n"
        "        'mirror = \"https://pypi.tuna.tsinghua.edu.cn/simple\"\\n'\n"
        "        'has_mirror = \"-i\" in sys.argv and mirror in sys.argv\\n'\n"
        "        'if not has_mirror or os.environ.get(\"TEST_PIP_FAIL_MIRROR\") == \"1\":\\n'\n"
        "        '    sys.stderr.write(\"simulated pip failure\\\\n\")\\n'\n"
        "        '    raise SystemExit(1)\\n'\n"
        "        'sp = Path(__file__).resolve().parents[1]\\n'\n"
        "        'for mod in (\"fastapi\", \"uvicorn\", \"pydantic\", \"playwright\", \"pdfminer\", \"pypdfium2\", \"PIL\"):\\n'\n"
        "        '    (sp / f\"{mod}.py\").write_text(\"\", encoding=\"utf-8\")\\n'\n"
        "        'raise SystemExit(0)\\n',\n"
        "        encoding='utf-8',\n"
        "    )\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(1)\n",
        encoding="utf-8",
    )

    py_bin = tmp_path / "sys-py-bin"
    py_bin.mkdir()
    (py_bin / "python.cmd").write_text(
        "@echo off\r\n"
        f"\"{base_py}\" \"{fake_py_helper}\" %*\r\n",
        encoding="ascii",
    )

    sys_ok_proj = make_fake_project("sys-py-mirror-ok", include_lock=False)
    pip_ok_log = tmp_path / "pip-ok.log"
    sys_ok = run_launcher(
        sys_ok_proj,
        py_bin,
        extra_env={
            "TEST_BASE_PYTHON": str(base_py),
            "TEST_PIP_LOG": str(pip_ok_log),
            "TEST_PIP_FAIL_MIRROR": "0",
        },
    )
    assert sys_ok.returncode == 0, f"stderr={sys_ok.stderr}\nstdout={sys_ok.stdout}"
    assert "官方 PyPI 源下载失败，正在自动切换清华镜像源重试" in sys_ok.stdout
    assert "STUB_SERVER_OK" in sys_ok.stdout
    assert (sys_ok_proj / ".venv" / "Scripts" / "python.exe").is_file()
    pip_ok_calls = [json.loads(ln) for ln in pip_ok_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(pip_ok_calls) == 2
    assert "-i" not in pip_ok_calls[0]
    assert "-i" in pip_ok_calls[1] and mirror_url in pip_ok_calls[1]

    # 4. system-python path: both official and mirror fail -> cleans up .venv and exits 2 (ENV_BOOTSTRAP_FAILED).
    sys_fail_proj = make_fake_project("sys-py-mirror-fail", include_lock=False)
    pip_fail_log = tmp_path / "pip-fail.log"
    sys_fail = run_launcher(
        sys_fail_proj,
        py_bin,
        extra_env={
            "TEST_BASE_PYTHON": str(base_py),
            "TEST_PIP_LOG": str(pip_fail_log),
            "TEST_PIP_FAIL_MIRROR": "1",
        },
    )
    assert sys_fail.returncode == 2, f"stderr={sys_fail.stderr}\nstdout={sys_fail.stdout}"
    assert "ENV_BOOTSTRAP_FAILED" in sys_fail.stderr
    assert "python -m venv .venv" in sys_fail.stderr
    assert mirror_url in sys_fail.stderr
    assert not (sys_fail_proj / ".venv").exists()
    pip_fail_calls = [json.loads(ln) for ln in pip_fail_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(pip_fail_calls) == 2
    assert "-i" not in pip_fail_calls[0]
    assert "-i" in pip_fail_calls[1] and mirror_url in pip_fail_calls[1]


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
            "config/public_export_rules.json",
            DEMO_GIF_FILE,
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
            ".python-version",
            "AGENTS.md",
            "scripts/ag_harness.py",
            "scripts/sync_public_release.ps1",
            "config/ag_harness_routing.json",
            "tests/test_ag_harness.py",
            "tests/test_ag_harness_docs.py",
            "tests/test_ag_harness_public_sync.py",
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
        assert "## 本地开发说明" not in zip_readme
        assert "# 求职工作台（Job Workbench）" in zip_readme
        assert "## 核心特性" in zip_readme
        assert "## 常见问题（FAQ）" in zip_readme
        assert len(zip_readme.splitlines()) >= 100

        extract_dir = tmp_path / "extracted"
        zf.extractall(extract_dir)

    assert not (extract_dir / "work" / "environment").exists()
    assert not (extract_dir / ".python-version").exists()

    clean_launch_env = os.environ.copy()
    for var_name in (
        "PYTHONPATH",
        "JOB_WORKBENCH_ADAPTER_MODE",
        "JOB_WORKBENCH_TASK_ROOT",
        "JOB_WORKBENCH_RUNTIME_ROOT",
        "PLAYWRIGHT_BROWSERS_PATH",
    ):
        clean_launch_env.pop(var_name, None)
    if not shutil.which("uv") and not shutil.which("python"):
        clean_launch_env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + clean_launch_env.get("PATH", "")

    clean_check = subprocess.run(
        [
            ps51,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(extract_dir / "scripts/launch_workbench.ps1"),
            "-CheckOnly",
        ],
        cwd=extract_dir,
        env=clean_launch_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        check=False,
    )
    assert clean_check.returncode == 0, f"stderr={clean_check.stderr}\nstdout={clean_check.stdout}"
    clean_line = next((ln for ln in clean_check.stdout.splitlines() if "launch-check-ok " in ln), None)
    assert clean_line is not None, f"Missing launch-check-ok in clean extract: {clean_check.stdout}"
    clean_payload = json.loads(clean_line.split("launch-check-ok ", 1)[1])
    assert clean_payload["status"] == "ok"
    assert clean_payload["adapter_mode"] == "production"
    assert clean_payload["python_kind"] != "bundled-venv"
    assert Path(clean_payload["frontend_dist"]).resolve() == (extract_dir / "frontend" / "dist" / "index.html").resolve()

    task_root = extract_dir / "work" / "local-workbench"
    runtime_root = task_root / "runtime"
    runtime_root.mkdir(parents=True, exist_ok=True)
    port = _free_loopback_port()

    env = os.environ.copy()
    env["JOB_WORKBENCH_TASK_ROOT"] = str(task_root)
    env["JOB_WORKBENCH_RUNTIME_ROOT"] = str(runtime_root)
    env["JOB_WORKBENCH_ADAPTER_MODE"] = "production"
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


def test_release_zip_desensitization_guard_blocks_leaks(tmp_path: Path) -> None:
    ps51 = _powershell51()
    for label, bad_text in (
        ("qq", "contact " + "123456789@" + "qq.com for help\n"),
        ("winpath", "C:\\Users\\" + "AlicePersonal\\Documents\\secret.txt\n"),
        ("apikey", "token = " + "sk-" + "liveSecretKeyValue1234567890abcdef\n"),
    ):
        src_root = tmp_path / f"src-{label}"
        (src_root / "config").mkdir(parents=True)
        (src_root / "docs").mkdir(parents=True)
        shutil.copy2(ROOT / "config/public_export_rules.json", src_root / "config/public_export_rules.json")
        shutil.copy2(ROOT / "LICENSE", src_root / "LICENSE")
        (src_root / "README.md").write_text("# Clean\n", encoding="utf-8")
        (src_root / "docs/leaky.md").write_text(bad_text, encoding="utf-8")

        zip_out = tmp_path / f"leaky-{label}.zip"
        res = subprocess.run(
            [
                ps51,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ROOT / "scripts/build_release_zip.ps1"),
                "-SourceRoot",
                str(src_root),
                "-OutputPath",
                str(zip_out),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
        assert res.returncode != 0
        assert "DESENSITIZATION_VIOLATION" in (res.stderr + res.stdout)
        assert not zip_out.exists()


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


def test_release_zip_readme_sanitization_dual_engine_and_empty_guard(tmp_path: Path) -> None:
    pwsh = shutil.which("pwsh") or shutil.which("pwsh.exe")
    shells: list[str] = [_powershell51()]
    if pwsh is not None:
        shells.append(pwsh)

    # 1. Verify real README.md body is preserved identically under PS 5.1 and pwsh 7
    if pwsh is not None:
        pwsh_zip = tmp_path / "job-workbench-pwsh7.zip"
        pwsh_res = subprocess.run(
            [
                pwsh,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ROOT / "scripts/build_release_zip.ps1"),
                "-OutputPath",
                str(pwsh_zip),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
        assert pwsh_res.returncode == 0, f"stderr={pwsh_res.stderr}\nstdout={pwsh_res.stdout}"
        assert pwsh_zip.is_file()
        with zipfile.ZipFile(pwsh_zip, "r") as zf:
            pwsh_readme = zf.read("README.md").decode("utf-8")
        assert "AGENTS.md" not in pwsh_readme
        assert "release-strip-start" not in pwsh_readme
        assert "## 本地开发说明" not in pwsh_readme
        assert "# 求职工作台（Job Workbench）" in pwsh_readme
        assert "## 核心特性" in pwsh_readme
        assert "## 常见问题（FAQ）" in pwsh_readme
        assert len(pwsh_readme.splitlines()) >= 100

    # 2. Verify empty sanitized README aborts packaging without producing a ZIP
    empty_src = tmp_path / "empty_readme_src"
    (empty_src / "config").mkdir(parents=True)
    shutil.copy2(ROOT / "config/public_export_rules.json", empty_src / "config/public_export_rules.json")
    (empty_src / "README.md").write_text(
        "## 本地开发说明\n\n<!-- release-strip-start -->\n仅内部 [AGENTS.md](AGENTS.md)\n<!-- release-strip-end -->\n",
        encoding="utf-8",
    )
    for idx, shell_exe in enumerate(shells):
        bad_zip = tmp_path / f"should-not-exist-{idx}.zip"
        bad_res = subprocess.run(
            [
                shell_exe,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ROOT / "scripts/build_release_zip.ps1"),
                "-SourceRoot",
                str(empty_src),
                "-OutputPath",
                str(bad_zip),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
        assert bad_res.returncode != 0
        assert "README_SANITIZATION_EMPTY" in (bad_res.stderr + bad_res.stdout)
        assert not bad_zip.exists()


def test_screenshots_readme_and_third_party_notices_are_valid_and_desensitized() -> None:
    for rel in SCREENSHOT_FILES:
        path = ROOT / rel
        assert path.is_file(), f"Missing screenshot: {rel}"
        with Image.open(path) as img:
            width, height = img.size
            assert img.format == "PNG", f"Expected PNG for {rel}, got {img.format}"
            assert width >= 800 and height >= 500, f"Screenshot {rel} too small: {width}x{height}"

    for deprecated_rel in DEPRECATED_SCREENSHOT_FILES:
        assert not (ROOT / deprecated_rel).exists(), f"Deprecated screenshot still present: {deprecated_rel}"

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    if (ROOT / "AGENTS.md").is_file():
        assert "[AGENTS.md](AGENTS.md)" in readme
    else:
        assert "AGENTS.md" not in readme
        assert "release-strip-start" not in readme
    for rel in SCREENSHOT_FILES:
        assert rel in readme, f"README.md missing screenshot reference: {rel}"

    gif_path = ROOT / DEMO_GIF_FILE
    assert gif_path.is_file(), f"Missing demo GIF: {DEMO_GIF_FILE}"
    assert gif_path.stat().st_size <= MAX_DEMO_GIF_BYTES, f"Demo GIF too large: {gif_path.stat().st_size}"
    with Image.open(gif_path) as gif_img:
        assert gif_img.format == "GIF", f"Expected GIF format, got {gif_img.format}"
        assert getattr(gif_img, "is_animated", False), "Demo GIF must be animated"
        assert getattr(gif_img, "n_frames", 1) >= 5, f"Demo GIF frame count too low: {getattr(gif_img, 'n_frames', 1)}"
        assert gif_img.size[0] >= 800, f"Demo GIF width too small: {gif_img.size}"
    assert DEMO_GIF_FILE in readme, f"README.md missing demo GIF reference: {DEMO_GIF_FILE}"

    for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", readme):
        clean_target = target.split("#", 1)[0].strip()
        if not clean_target or "://" in clean_target:
            continue
        assert (ROOT / clean_target).resolve().exists(), f"Broken README link: {target}"

    notices = (ROOT / "docs/third-party-notices.md").read_text(encoding="utf-8")
    assert "stage3-reuse-provenance.md" not in notices, "Broken internal link reference in third-party-notices.md"
    for target in _extract_markdown_local_links(notices):
        resolved = (ROOT / "docs" / target).resolve()
        assert resolved.exists(), f"Broken third-party-notices.md link: {target}"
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


INTERNAL_DEV_DOCS = (
    "docs/completion5-production-adapters.md",
    "docs/completion5-reuse-provenance.md",
    "docs/general-version-handoff.md",
    "docs/pdf-source-reorder.md",
    "docs/stage3-reuse-provenance.md",
    "docs/stage4-review-contract.md",
    "docs/stage5-material-contract.md",
    "docs/stage5-reuse-provenance.md",
    "docs/stage6a-reuse-provenance.md",
    "docs/stage6a-send-contract.md",
    "docs/stage7a-local-acceptance.md",
)

PUBLIC_DOC_FILES = (
    "docs/environment.md",
    "docs/third-party-notices.md",
    DEMO_GIF_FILE,
    *SCREENSHOT_FILES,
)


def _extract_markdown_local_links(markdown_text: str) -> list[str]:
    targets: list[str] = []
    for raw in re.findall(r"\[[^\]]*\]\(([^)]+)\)", markdown_text):
        clean = raw.split("#", 1)[0].strip()
        if not clean or "://" in clean:
            continue
        norm = clean.replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        targets.append(norm)
    return targets


def _resolve_repo_relative_link(base_dir: str, link: str) -> str:
    import posixpath

    return posixpath.normpath(posixpath.join(base_dir, link)) if base_dir else posixpath.normpath(link)


def test_internal_dev_docs_stripped_from_public_export_and_readme_refactored(tmp_path: Path) -> None:
    rules = json.loads((ROOT / "config/public_export_rules.json").read_text(encoding="utf-8"))
    strip_exact = set(rules["strip_exact_files"])
    for rel in INTERNAL_DEV_DOCS:
        assert rel in strip_exact, f"Internal dev doc missing from strip_exact_files: {rel}"

    # 1. Private repo retains all internal dev docs intact
    if (ROOT / "AGENTS.md").is_file():
        for rel in INTERNAL_DEV_DOCS:
            assert (ROOT / rel).is_file(), f"Private repo must retain internal dev doc: {rel}"

    # 2. README first-screen conversion & terminology checks
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    first_screen = "\n".join(readme.splitlines()[:35])
    assert "¥0.01" in first_screen
    assert "0-Token" in first_screen
    assert "PolyForm Noncommercial 1.0.0" in first_screen
    assert "docs/screenshots/03-resume-workspace.png" in first_screen
    assert "docs/screenshots/04-review-detail.png" in first_screen
    assert "早退" not in readme
    for rel in INTERNAL_DEV_DOCS:
        assert rel not in readme, f"README.md must not reference stripped internal doc: {rel}"

    # 3. Release ZIP strips all 11 internal dev docs while keeping public docs & all README links valid
    ps51 = _powershell51()
    zip_out = tmp_path / "t02-release-check.zip"
    zip_res = subprocess.run(
        [
            ps51,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "scripts/build_release_zip.ps1"),
            "-OutputPath",
            str(zip_out),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert zip_res.returncode == 0, f"stderr={zip_res.stderr}\nstdout={zip_res.stdout}"
    with zipfile.ZipFile(zip_out, "r") as zf:
        names = {n.replace("\\", "/") for n in zf.namelist()}
        for rel in INTERNAL_DEV_DOCS:
            assert rel not in names, f"Internal dev doc leaked into Release ZIP: {rel}"
        for rel in PUBLIC_DOC_FILES:
            assert rel in names, f"Public doc missing from Release ZIP: {rel}"
        zip_readme = zf.read("README.md").decode("utf-8")
        assert "AGENTS.md" not in zip_readme
        assert "早退" not in zip_readme
        assert DEMO_GIF_FILE in zip_readme
        for target in _extract_markdown_local_links(zip_readme):
            assert target in names, f"Broken README link inside Release ZIP: {target}"
        zip_notices = zf.read("docs/third-party-notices.md").decode("utf-8")
        assert "stage3-reuse-provenance.md" not in zip_notices
        for target in _extract_markdown_local_links(zip_notices):
            resolved = _resolve_repo_relative_link("docs", target)
            assert resolved in names, f"Broken third-party-notices.md link inside Release ZIP: {target} -> {resolved}"

    # 4. Sandbox sync_public_release.ps1 strips all 11 internal dev docs and keeps every README link valid
    sync_script = ROOT / "scripts/sync_public_release.ps1"
    if sync_script.is_file():
        sandbox = tmp_path / "public_docs_sync_sandbox"
        sandbox.mkdir(parents=True)

        def _git(*args: str) -> str:
            proc = subprocess.run(
                ["git", "-C", str(sandbox), *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=True,
            )
            return proc.stdout

        _git("init", "-b", "main")
        _git("config", "user.name", "Local Dev")
        _git("config", "user.email", "local@example.invalid")

        for copy_rel in (
            "README.md",
            "LICENSE",
            "config/public_export_rules.json",
            "templates/resume_visual_master_v2.html",
            *PUBLIC_DOC_FILES,
        ):
            dst = sandbox / copy_rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / copy_rel, dst)
        for rel in INTERNAL_DEV_DOCS:
            dst = sandbox / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(f"# internal {rel}\n", encoding="utf-8")

        _git("add", "-A")
        _git("commit", "-m", "初始化内部文档过滤测试仓")
        _git("checkout", "--orphan", "public-release")
        _git("rm", "-rf", ".")
        (sandbox / "README.md").write_text("# Old\n", encoding="utf-8")
        _git("add", "-A")
        _git("commit", "-m", "初始化公开分支")
        _git("checkout", "main")

        sync_res = subprocess.run(
            [
                ps51,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(sync_script),
                "-RepoRoot",
                str(sandbox),
                "-CommitMessage",
                "验证内部研发文档过滤同步",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
        assert sync_res.returncode == 0, f"stderr={sync_res.stderr}\nstdout={sync_res.stdout}"
        pub_files = set(
            _git("-c", "core.quotepath=false", "ls-tree", "-r", "--name-only", "public-release").splitlines()
        )
        for rel in INTERNAL_DEV_DOCS:
            assert rel not in pub_files, f"Internal dev doc leaked into public-release: {rel}"
        for rel in PUBLIC_DOC_FILES:
            assert rel in pub_files, f"Public doc missing from public-release: {rel}"
        pub_readme = _git("show", "public-release:README.md")
        assert "AGENTS.md" not in pub_readme
        assert "早退" not in pub_readme
        assert DEMO_GIF_FILE in pub_readme
        for target in _extract_markdown_local_links(pub_readme):
            assert target in pub_files, f"Broken README link inside public-release: {target}"
        pub_notices = _git("show", "public-release:docs/third-party-notices.md")
        assert "stage3-reuse-provenance.md" not in pub_notices
        for target in _extract_markdown_local_links(pub_notices):
            resolved = _resolve_repo_relative_link("docs", target)
            assert resolved in pub_files, f"Broken third-party-notices.md link inside public-release: {target} -> {resolved}"

