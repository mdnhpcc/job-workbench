"""T1-5C tests: Windows lightweight portable release (job-workbench-win64-portable.zip)."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import textwrap
import time
import urllib.request
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[2]
RULES_PATH = ROOT / "config" / "public_export_rules.json"
BUILD_SCRIPT = ROOT / "scripts" / "build_release_zip.ps1"
LAUNCH_SCRIPT = ROOT / "scripts" / "launch_workbench.ps1"


def _powershell51() -> str:
    candidate = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if candidate.is_file():
        return str(candidate)
    found = shutil.which("powershell") or shutil.which("powershell.exe")
    assert found is not None, "Windows PowerShell 5.1 (powershell.exe) must be available on Windows"
    return found


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _terminate_process_tree(proc: subprocess.Popen[str]) -> None:
    try:
        if proc.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    check=False,
                )
            else:
                proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
    finally:
        for stream in (proc.stdout, proc.stderr, proc.stdin):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass


def _minimal_windows_env() -> dict[str, str]:
    """Build a stripped Windows environment simulating a clean machine with no Python, uv, or Node on PATH."""
    sys_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    minimal_path_dirs = [
        str(sys_root / "System32"),
        str(sys_root),
        str(sys_root / "System32" / "Wbem"),
        str(sys_root / "System32" / "WindowsPowerShell" / "v1.0"),
    ]
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        not in {
            "PYTHONPATH",
            "PYTHONHOME",
            "VIRTUAL_ENV",
            "UV_CACHE_DIR",
            "JOB_WORKBENCH_ADAPTER_MODE",
            "JOB_WORKBENCH_TASK_ROOT",
            "JOB_WORKBENCH_RUNTIME_ROOT",
            "PLAYWRIGHT_BROWSERS_PATH",
            "JOB_WORKBENCH_PDFTOTEXT",
            "JOB_WORKBENCH_PDFINFO",
            "JOB_WORKBENCH_PDFTOPPM",
            "JOB_WORKBENCH_REGULAR_FONT",
            "JOB_WORKBENCH_BOLD_FONT",
        }
    }
    env["PATH"] = os.pathsep.join(minimal_path_dirs)
    return env


def _http_json(url: str, *, method: str = "GET", headers: dict[str, str] | None = None, payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req_headers = dict(headers or {})
    if data is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    with urllib.request.urlopen(req, timeout=20.0) as resp:
        return int(resp.status), json.loads(resp.read().decode("utf-8"))


def _make_minimal_valid_lightweight_staging(staging: Path) -> None:
    (staging / "config").mkdir(parents=True, exist_ok=True)
    (staging / "scripts").mkdir(parents=True, exist_ok=True)
    (staging / "frontend" / "dist").mkdir(parents=True, exist_ok=True)
    (staging / "docs").mkdir(parents=True, exist_ok=True)
    rt = staging / "runtime" / "py"
    pw_driver = rt / "Lib" / "site-packages" / "playwright" / "driver"
    pdfium_lic = rt / "Lib" / "site-packages" / "pypdfium2-5.15.2.dist-info" / "licenses"
    pw_driver.mkdir(parents=True, exist_ok=True)
    pdfium_lic.mkdir(parents=True, exist_ok=True)

    (staging / "LICENSE").write_text("PolyForm Noncommercial License 1.0.0\n", encoding="utf-8")
    (staging / "README.md").write_text("# Job Workbench\n", encoding="utf-8")
    (staging / "启动工作台.bat").write_text("@echo off\r\n", encoding="utf-8")
    (staging / "config" / "environment-manifest.json").write_text("{}\n", encoding="utf-8")
    (staging / "scripts" / "launch_workbench.ps1").write_text("# stub\n", encoding="utf-8")
    (staging / "scripts" / "set_private_acl.ps1").write_text("# stub\n", encoding="utf-8")
    (staging / "frontend" / "dist" / "index.html").write_text("<html></html>\n", encoding="utf-8")
    (staging / "docs" / "third-party-notices.md").write_text(
        "python-build-standalone CPython pypdfium2 PDFium Playwright Node.js pdfminer.six\n",
        encoding="utf-8",
    )
    for rel in ("python.exe", "python313.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        (rt / rel).write_bytes(b"stub-content")
    (pw_driver / "node.exe").write_bytes(b"stub-node")
    (pw_driver / "LICENSE").write_text("MIT License\n", encoding="utf-8")
    (pdfium_lic / "Apache-2.0.txt").write_text("Apache License 2.0\n", encoding="utf-8")


def test_public_export_rules_lightweight_portable_config() -> None:
    rules = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    win = rules["release_zip"]["platform_profiles"]["windows"]
    assert win["default_zip_name"] == "job-workbench-win64-release.zip"
    assert win["lightweight_portable_zip_name"] == "job-workbench-win64-portable.zip"
    assert win["lightweight_portable_python_rel_dir"] == "runtime/py"
    assert "启动工作台.bat" in win["root_files"]
    assert "启动工作台.command" in win["exclude_rel_paths"]
    assert "scripts/launch_workbench.sh" in win["exclude_rel_paths"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell launcher tests")
def test_launch_workbench_bom_portable_python_priority_and_env_isolation(tmp_path: Path) -> None:
    assert LAUNCH_SCRIPT.read_bytes().startswith(b"\xef\xbb\xbf"), "launch_workbench.ps1 must retain UTF-8 BOM"
    assert BUILD_SCRIPT.read_bytes().startswith(b"\xef\xbb\xbf"), "build_release_zip.ps1 must retain UTF-8 BOM"

    ps51 = _powershell51()
    proj = tmp_path / "便携测试 目录"
    (proj / "scripts").mkdir(parents=True)
    (proj / "frontend" / "dist").mkdir(parents=True)
    (proj / "runtime" / "py").mkdir(parents=True)
    (proj / "work" / "environment" / "venv" / "Scripts").mkdir(parents=True)
    (proj / ".venv" / "Scripts").mkdir(parents=True)
    shutil.copy2(LAUNCH_SCRIPT, proj / "scripts" / "launch_workbench.ps1")
    (proj / "frontend" / "dist" / "index.html").write_text("<html></html>", encoding="utf-8")

    # Copy real managed python.exe + required DLLs is heavy; instead use tiny python.exe wrapper via real interpreter
    # Actually copy the real standalone python.exe + python313.dll + vcruntime or test priority with a real base python copy
    # Better: use a small test script via real python? Wait: Launch checks Test-Path runtime\py\python.exe and runs it!
    # So copy the lightweight standalone binaries needed for `python -c "import sys..."`? No, a real exe needs python313.dll.
    # Let's check: copying python.exe + python313.dll + vcruntime140.dll + vcruntime140_1.dll is ~6MB, super fast (<50ms)!
    base_py_dir = ROOT / "work" / "environment" / "python" / "cpython-3.13.15-windows-x86_64-none"
    for fname in ("python.exe", "python3.dll", "python313.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        shutil.copy2(base_py_dir / fname, proj / "runtime" / "py" / fname)
    # Also create dummy bundled-venv and local-venv python.exe to verify portable-python wins priority
    (proj / "work" / "environment" / "venv" / "Scripts" / "python.exe").write_bytes(b"dummy-bundled")
    (proj / ".venv" / "Scripts" / "python.exe").write_bytes(b"dummy-local")

    # Also drop a tiny backend/server.py stub to verify env isolation on actual launch (-NoBrowser)
    (proj / "backend").mkdir(parents=True)
    (proj / "backend" / "__init__.py").write_text("", encoding="utf-8")
    env_dump_path = tmp_path / "launched_env.json"
    (proj / "backend" / "server.py").write_text(
        "import json, os\n"
        f"open({str(env_dump_path)!r}, 'w', encoding='utf-8').write(json.dumps({{\n"
        "    'PYTHONNOUSERSITE': os.environ.get('PYTHONNOUSERSITE'),\n"
        "    'PYTHONDONTWRITEBYTECODE': os.environ.get('PYTHONDONTWRITEBYTECODE'),\n"
        "    'PYTHONHOME': os.environ.get('PYTHONHOME'),\n"
        "    'VIRTUAL_ENV': os.environ.get('VIRTUAL_ENV'),\n"
        "    'PYTHONPATH': os.environ.get('PYTHONPATH'),\n"
        "    'JOB_WORKBENCH_ADAPTER_MODE': os.environ.get('JOB_WORKBENCH_ADAPTER_MODE'),\n"
        "}))\n",
        encoding="utf-8",
    )

    env = _minimal_windows_env()
    env["PYTHONHOME"] = r"C:\polluted\pythonhome"
    env["VIRTUAL_ENV"] = r"C:\polluted\venv"
    env["PYTHONPATH"] = r"C:\polluted\pythonpath"

    # 1. CheckOnly selects portable-python ahead of bundled-venv and .venv
    check_res = subprocess.run(
        [
            ps51,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(proj / "scripts" / "launch_workbench.ps1"),
            "-CheckOnly",
        ],
        cwd=str(proj),
        env=env,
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
    assert line is not None, check_res.stdout
    payload = json.loads(line.split(marker, 1)[1])
    assert payload["status"] == "ok"
    assert payload["python_kind"] == "portable-python"
    assert Path(payload["python"]).resolve() == (proj / "runtime" / "py" / "python.exe").resolve()
    assert payload["needs_bootstrap"] is False
    assert payload["adapter_mode"] == "production"

    # 2. Launch with minimal stdlib Lib copied (or zip? No, python needs encodings for startup; copy minimal encodings/os/json?
    #    Better: symlink? No, no symlinks; copy Lib/*.py + Lib/encodings + Lib/json for fast startup check)
    #    Actually, copying just the few stdlib files needed by `import json, os` takes <100ms, or simpler: run with -S?
    #    Launch runs without -S so copy Lib/encodings, Lib/json, and top-level Lib/*.py (fast, ~3MB).
    src_lib = base_py_dir / "Lib"
    dst_lib = proj / "runtime" / "py" / "Lib"
    dst_lib.mkdir(parents=True, exist_ok=True)
    for py_file in src_lib.glob("*.py"):
        shutil.copy2(py_file, dst_lib / py_file.name)
    for sub in ("encodings", "json", "collections", "importlib", "re"):
        shutil.copytree(src_lib / sub, dst_lib / sub)

    launch_res = subprocess.run(
        [
            ps51,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(proj / "scripts" / "launch_workbench.ps1"),
            "-NoBrowser",
        ],
        cwd=str(proj),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        check=False,
    )
    assert launch_res.returncode == 0, f"stderr={launch_res.stderr}\nstdout={launch_res.stdout}"
    dumped = json.loads(env_dump_path.read_text(encoding="utf-8"))
    assert dumped["PYTHONNOUSERSITE"] == "1"
    assert dumped["PYTHONDONTWRITEBYTECODE"] == "1"
    assert dumped["PYTHONHOME"] is None
    assert dumped["VIRTUAL_ENV"] is None
    assert Path(dumped["PYTHONPATH"]).resolve() == proj.resolve()
    assert dumped["JOB_WORKBENCH_ADAPTER_MODE"] == "production"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell packaging guard tests")
def test_build_release_zip_lightweight_negative_guards(tmp_path: Path) -> None:
    ps51 = _powershell51()

    # 1. macos + IncludeLightweightPortable -> rejected
    out1 = tmp_path / "bad-macos-lw.zip"
    r1 = subprocess.run(
        [
            ps51, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(BUILD_SCRIPT),
            "-TargetPlatform", "macos", "-IncludeLightweightPortable", "-OutputPath", str(out1),
        ],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False,
    )
    assert r1.returncode != 0
    assert "LIGHTWEIGHT_PORTABLE_UNSUPPORTED_PLATFORM" in (r1.stderr + r1.stdout)
    assert not out1.exists()

    # 2. IncludePortableRuntime + IncludeLightweightPortable -> conflict rejected
    out2 = tmp_path / "bad-conflict.zip"
    r2 = subprocess.run(
        [
            ps51, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(BUILD_SCRIPT),
            "-IncludePortableRuntime", "-IncludeLightweightPortable", "-OutputPath", str(out2),
        ],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False,
    )
    assert r2.returncode != 0
    assert "PORTABLE_MODE_CONFLICT" in (r2.stderr + r2.stdout)
    assert not out2.exists()

    # 3. Missing lightweight third-party notice markers -> fail-closed
    bad_notice_root = tmp_path / "bad-notices"
    (bad_notice_root / "docs").mkdir(parents=True)
    (bad_notice_root / "docs" / "third-party-notices.md").write_text("# incomplete notice\n", encoding="utf-8")
    out3 = tmp_path / "bad-notice.zip"
    r3 = subprocess.run(
        [
            ps51, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(BUILD_SCRIPT),
            "-IncludeLightweightPortable", "-LicenseAuditRoot", str(bad_notice_root), "-OutputPath", str(out3),
        ],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False,
    )
    assert r3.returncode != 0
    assert "LIGHTWEIGHT_LICENSE_NOTICE_MISSING" in (r3.stderr + r3.stdout)
    assert not out3.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell staging audit tests")
def test_lightweight_portable_staging_audit_negative_guards(tmp_path: Path) -> None:
    ps51 = _powershell51()

    def run_audit(staging_dir: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                ps51, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(BUILD_SCRIPT),
                "-AuditLightweightStagingDir", str(staging_dir),
            ],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False,
        )

    # Baseline valid staging passes
    valid_dir = tmp_path / "valid-staging"
    _make_minimal_valid_lightweight_staging(valid_dir)
    ok_res = run_audit(valid_dir)
    assert ok_res.returncode == 0, f"stderr={ok_res.stderr}\nstdout={ok_res.stdout}"
    assert "lightweight-audit-ok" in ok_res.stdout

    # Mutation cases that MUST fail closed
    mutations = [
        (
            "missing_license",
            lambda d: (d / "runtime" / "py" / "LICENSE.txt").unlink(),
            "LIGHTWEIGHT_PORTABLE_MISSING_REQUIRED",
        ),
        (
            "leftover_pyc",
            lambda d: (d / "runtime" / "py" / "Lib" / "bad.pyc").write_bytes(b"\x00\x00"),
            "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE",
        ),
        (
            "leftover_poppler",
            lambda d: (d / "runtime" / "py" / "pdftoppm.exe").write_bytes(b"exe"),
            "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE",
        ),
        (
            "leftover_font",
            lambda d: (d / "runtime" / "py" / "Lib" / "site-packages" / "codicon.ttf").write_bytes(b"font"),
            "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE",
        ),
        (
            "leftover_dev_dep",
            lambda d: (
                (d / "runtime" / "py" / "Lib" / "site-packages" / "pytest-9.1.1.dist-info").mkdir(parents=True, exist_ok=True),
                (d / "runtime" / "py" / "Lib" / "site-packages" / "pytest-9.1.1.dist-info" / "METADATA").write_text("Name: pytest\n", encoding="utf-8"),
            ),
            "LIGHTWEIGHT_PORTABLE_DEV_DEP_LEAK",
        ),
        (
            "host_path_leak",
            lambda d: (d / "runtime" / "py" / "Lib" / "site-packages" / "leak.py").write_text(
                "HOST = r'C:\\Users\\" + "AliceRealUser\\secret'\n", encoding="utf-8"
            ),
            "DESENSITIZATION_VIOLATION",
        ),
        (
            "missing_root_license",
            lambda d: (d / "LICENSE").unlink(),
            "LIGHTWEIGHT_PORTABLE_MISSING_REQUIRED",
        ),
        (
            "missing_readme",
            lambda d: (d / "README.md").unlink(),
            "LIGHTWEIGHT_PORTABLE_MISSING_REQUIRED",
        ),
        (
            "missing_set_private_acl",
            lambda d: (d / "scripts" / "set_private_acl.ps1").unlink(),
            "LIGHTWEIGHT_PORTABLE_MISSING_REQUIRED",
        ),
        (
            "missing_env_manifest",
            lambda d: (d / "config" / "environment-manifest.json").unlink(),
            "LIGHTWEIGHT_PORTABLE_MISSING_REQUIRED",
        ),
        (
            "forbidden_tests_file",
            lambda d: (
                (d / "tests").mkdir(parents=True, exist_ok=True),
                (d / "tests" / "test_dummy.py").write_text("# dummy\n", encoding="utf-8"),
            ),
            "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE",
        ),
        (
            "forbidden_frontend_src",
            lambda d: (
                (d / "frontend" / "src").mkdir(parents=True, exist_ok=True),
                (d / "frontend" / "src" / "App.vue").write_text("<template></template>\n", encoding="utf-8"),
            ),
            "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE",
        ),
        (
            "forbidden_frontend_package_json",
            lambda d: (d / "frontend" / "package.json").write_text("{}\n", encoding="utf-8"),
            "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE",
        ),
        (
            "forbidden_script_build_release",
            lambda d: (d / "scripts" / "build_release_zip.ps1").write_text("# build\n", encoding="utf-8"),
            "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE",
        ),
        (
            "forbidden_config_export_rules",
            lambda d: (d / "config" / "public_export_rules.json").write_text("{}\n", encoding="utf-8"),
            "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE",
        ),
        (
            "forbidden_root_pyproject",
            lambda d: (d / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8"),
            "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE",
        ),
        (
            "forbidden_root_uv_lock",
            lambda d: (d / "uv.lock").write_text("version = 1\n", encoding="utf-8"),
            "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE",
        ),
        (
            "forbidden_root_gitignore",
            lambda d: (d / ".gitignore").write_text("*.pyc\n", encoding="utf-8"),
            "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE",
        ),
        (
            "forbidden_root_gitattributes",
            lambda d: (d / ".gitattributes").write_text("* text=auto\n", encoding="utf-8"),
            "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE",
        ),
    ]
    for label, mutate, expected_code in mutations:
        case_dir = tmp_path / f"case-{label}"
        _make_minimal_valid_lightweight_staging(case_dir)
        mutate(case_dir)
        res = run_audit(case_dir)
        assert res.returncode != 0, f"Expected failure for {label}"
        assert expected_code in (res.stderr + res.stdout), (
            f"[{label}] expected {expected_code}, got stderr={res.stderr}\nstdout={res.stdout}"
        )

    # Path-length guard (>= 160 chars relative) tested inside a short staging directory so Windows MAX_PATH doesn't block setup
    short_case = ROOT / "work" / "release" / f"lp{os.getpid()}"
    try:
        if short_case.exists():
            shutil.rmtree(short_case)
        _make_minimal_valid_lightweight_staging(short_case)
        long_dir = short_case / "runtime" / "py" / "Lib" / "site-packages" / ("a" * 60) / ("b" * 60)
        long_dir.mkdir(parents=True, exist_ok=True)
        (long_dir / "toolong_entry_name.txt").write_text("x", encoding="utf-8")
        long_res = run_audit(short_case)
        assert long_res.returncode != 0, "Expected failure for path_too_long"
        assert "LIGHTWEIGHT_PORTABLE_PATH_TOO_LONG" in (long_res.stderr + long_res.stdout)
    finally:
        shutil.rmtree(short_case, ignore_errors=True)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell UV cache isolation tests")
def test_offline_mode_uv_cache_candidates_no_user_default_fallback(tmp_path: Path) -> None:
    ps51 = _powershell51()
    base_root = tmp_path / "offline-cache-root"
    proj_cache = base_root / "work" / "cache" / "uv"
    proj_cache.mkdir(parents=True)
    explicit_cache = tmp_path / "explicit-uv-cache"
    explicit_cache.mkdir(parents=True)

    probe_ps = textwrap.dedent(
        """
        param([string]$ScriptPath, [string]$BaseRoot)
        $tokens = $null
        $errors = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseFile($ScriptPath, [ref]$tokens, [ref]$errors)
        if ($errors -and $errors.Count -gt 0) { throw "PARSE_ERROR: $($errors[0].Message)" }
        $fn = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Get-LocalUvCacheCandidates' }, $true)
        if ($null -eq $fn) { throw "FUNCTION_NOT_FOUND" }
        Invoke-Expression $fn.Extent.Text
        $res = @(Get-LocalUvCacheCandidates $BaseRoot)
        ConvertTo-Json -InputObject $res -Compress
        """
    )
    probe_file = tmp_path / "probe_uv_cache.ps1"
    probe_file.write_text(probe_ps, encoding="utf-8-sig")

    # 1. JOB_WORKBENCH_OFFLINE_ONLY=1 with no UV_CACHE_DIR -> must NOT include empty string fallback
    env_offline = os.environ.copy()
    env_offline["JOB_WORKBENCH_OFFLINE_ONLY"] = "1"
    env_offline.pop("UV_CACHE_DIR", None)
    r_off = subprocess.run(
        [ps51, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(probe_file), "-ScriptPath", str(BUILD_SCRIPT), "-BaseRoot", str(base_root)],
        cwd=str(ROOT), env=env_offline, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False,
    )
    assert r_off.returncode == 0, f"stderr={r_off.stderr}\nstdout={r_off.stdout}"
    cands_off = json.loads(r_off.stdout.strip())
    assert "" not in cands_off, f"Offline mode must not append empty-string user cache fallback: {cands_off}"
    assert any(Path(c).resolve() == proj_cache.resolve() for c in cands_off)

    # 2. JOB_WORKBENCH_OFFLINE_ONLY=1 with explicit UV_CACHE_DIR -> includes explicit & project caches, still no empty string
    env_offline_explicit = env_offline.copy()
    env_offline_explicit["UV_CACHE_DIR"] = str(explicit_cache)
    r_off_exp = subprocess.run(
        [ps51, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(probe_file), "-ScriptPath", str(BUILD_SCRIPT), "-BaseRoot", str(base_root)],
        cwd=str(ROOT), env=env_offline_explicit, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False,
    )
    assert r_off_exp.returncode == 0, f"stderr={r_off_exp.stderr}\nstdout={r_off_exp.stdout}"
    cands_off_exp = json.loads(r_off_exp.stdout.strip())
    assert "" not in cands_off_exp, f"Offline mode must not append empty-string fallback: {cands_off_exp}"
    assert Path(cands_off_exp[0]).resolve() == explicit_cache.resolve()
    assert any(Path(c).resolve() == proj_cache.resolve() for c in cands_off_exp)

    # 3. Non-offline mode keeps empty string fallback as the final entry
    env_online = os.environ.copy()
    env_online.pop("JOB_WORKBENCH_OFFLINE_ONLY", None)
    env_online.pop("UV_CACHE_DIR", None)
    r_on = subprocess.run(
        [ps51, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(probe_file), "-ScriptPath", str(BUILD_SCRIPT), "-BaseRoot", str(base_root)],
        cwd=str(ROOT), env=env_online, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False,
    )
    assert r_on.returncode == 0, f"stderr={r_on.stderr}\nstdout={r_on.stdout}"
    cands_on = json.loads(r_on.stdout.strip())
    assert cands_on[-1] == "", f"Non-offline mode should preserve default fallback: {cands_on}"


@pytest.mark.slow
@pytest.mark.skipif(sys.platform != "win32", reason="Windows lightweight portable release full E2E")
def test_lightweight_portable_zip_full_build_and_clean_chinese_space_e2e(tmp_path: Path) -> None:
    ps51 = _powershell51()
    zip_path = tmp_path / "job-workbench-win64-portable.zip"

    # Build 100% offline using project local uv caches (zero network)
    build_env = os.environ.copy()
    build_env["JOB_WORKBENCH_OFFLINE_ONLY"] = "1"
    build_res = subprocess.run(
        [
            ps51,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(BUILD_SCRIPT),
            "-IncludeLightweightPortable",
            "-OutputPath",
            str(zip_path),
        ],
        cwd=str(ROOT),
        env=build_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=240,
        check=False,
    )
    assert build_res.returncode == 0, f"Build failed:\nSTDOUT:\n{build_res.stdout}\nSTDERR:\n{build_res.stderr}"
    assert "lightweight=True" in build_res.stdout
    assert zip_path.is_file()

    # 1. Full static ZIP inspection
    rules = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    skip_exts = {e.lower() for e in rules["desensitization_scan"]["skip_extensions"]}
    placeholders = [p.lower() for p in rules["desensitization_scan"]["allowed_placeholders"]]
    win_user_re = re.compile(rules["desensitization_scan"]["patterns"]["windows_user_path"])
    api_key_re = re.compile(rules["desensitization_scan"]["patterns"]["api_secret_key"])

    zip_bytes = zip_path.stat().st_size
    uncompressed_bytes = 0
    max_rel_len = 0
    longest_rel = ""

    with zipfile.ZipFile(zip_path, "r") as zf:
        assert zf.testzip() is None
        infos = zf.infolist()
        raw_names = [info.filename for info in infos]
        assert all("\\" not in n for n in raw_names)
        names = set(raw_names)

        for req in (
            "LICENSE",
            "README.md",
            "启动工作台.bat",
            "config/environment-manifest.json",
            "scripts/launch_workbench.ps1",
            "scripts/set_private_acl.ps1",
            "frontend/dist/index.html",
            "docs/third-party-notices.md",
            "runtime/py/python.exe",
            "runtime/py/python313.dll",
            "runtime/py/vcruntime140.dll",
            "runtime/py/vcruntime140_1.dll",
            "runtime/py/LICENSE.txt",
            "runtime/py/Lib/site-packages/playwright/driver/node.exe",
            "runtime/py/Lib/site-packages/playwright/driver/LICENSE",
        ):
            assert req in names, f"Missing required entry in portable ZIP: {req}"

        assert any(n.startswith("backend/") for n in names), "Missing backend/ entries in portable ZIP"
        assert any(n.startswith("templates/") for n in names), "Missing templates/ entries in portable ZIP"
        assert any(
            n.startswith("runtime/py/Lib/site-packages/pypdfium2") and "/licenses/" in n.lower()
            for n in names
        ), "Missing pypdfium2 dist-info licenses in portable ZIP"
        assert any(n.startswith("runtime/py/Lib/site-packages/pypdfium2/") for n in names)

        allowed_exes = {
            "runtime/py/python.exe",
            "runtime/py/lib/site-packages/playwright/driver/node.exe",
        }
        allowed_scripts = {
            "scripts/launch_workbench.ps1",
            "scripts/set_private_acl.ps1",
        }
        forbidden_root_files = {
            "pyproject.toml",
            "uv.lock",
            ".gitignore",
            ".gitattributes",
        }
        forbidden_dev_tops = {
            "pytest", "httpx", "httpcore", "pypdf", "pluggy", "iniconfig",
            "packaging", "pygments", "colorama", "certifi", "pip", "setuptools", "wheel",
        }

        for info in infos:
            uncompressed_bytes += info.file_size
            rel = info.filename
            low = rel.lower()
            if len(rel) > max_rel_len:
                max_rel_len = len(rel)
                longest_rel = rel

            assert len(rel) < 160, f"ZIP entry path too long ({len(rel)}): {rel}"
            assert not low.startswith(("work/", ".git/", "outputs/", "docs/harness/", "docs/archive/", "tests/")), rel
            assert not (low.startswith("frontend/") and not low.startswith("frontend/dist/")), f"Non-dist frontend file in portable ZIP: {rel}"
            assert not (low.startswith("scripts/") and low not in allowed_scripts), f"Non-runtime script in portable ZIP: {rel}"
            assert not (low.startswith("config/") and low != "config/environment-manifest.json"), f"Non-runtime config in portable ZIP: {rel}"
            assert low not in forbidden_root_files, f"Dev root file in portable ZIP: {rel}"
            assert "/__pycache__/" not in f"/{low}", rel
            assert not low.endswith((".pyc", ".pyo", ".pdb", ".ttf", ".ttc", ".otf")), rel
            assert not low.endswith(("/direct_url.json", "/pyvenv.cfg")) and low not in {"direct_url.json", "pyvenv.cfg"}, rel
            assert "poppler" not in low and not low.endswith(("pdftoppm.exe", "pdftotext.exe", "pdfinfo.exe")), rel
            assert "ms-playwright" not in low and "chrome-headless-shell" not in low and "chromium-" not in low, rel
            if low.endswith(".exe"):
                assert low in allowed_exes, f"Unexpected .exe in portable ZIP: {rel}"

            sp_prefix = "runtime/py/lib/site-packages/"
            if low.startswith(sp_prefix):
                top = low[len(sp_prefix):].split("/", 1)[0]
                for dev_name in forbidden_dev_tops:
                    assert not (top == dev_name or top.startswith(dev_name + "-") or top.startswith(dev_name + ".")), (
                        f"Dev/packaging dep leaked into portable ZIP: {rel}"
                    )

            ext = Path(rel).suffix.lower()
            if ext not in skip_exts and info.file_size > 0:
                raw_data = zf.read(info)
                if b"\x00" not in raw_data[:4096]:
                    text = raw_data.decode("utf-8", errors="ignore")
                    for pat_name, pat in (("windows_user_path", win_user_re), ("api_secret_key", api_key_re)):
                        for m in pat.finditer(text):
                            val_low = m.group(0).lower()
                            assert any(ph in val_low for ph in placeholders), (
                                f"Desensitization leak ({pat_name}) in {rel}: {m.group(0)!r}"
                            )

        # 2. Extract to clean Chinese + space path outside work/environment/
        extract_dir = tmp_path / "求职工作台 绿包实测"
        zf.extractall(extract_dir)

    assert not (extract_dir / "work" / "environment").exists()
    assert not (extract_dir / ".venv").exists()
    assert (extract_dir / "runtime" / "py" / "python.exe").is_file()

    # 3. Clean-machine CheckOnly (stripped PATH with no external Python/uv/node)
    clean_env = _minimal_windows_env()
    check_res = subprocess.run(
        [
            ps51,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(extract_dir / "scripts" / "launch_workbench.ps1"),
            "-CheckOnly",
        ],
        cwd=str(extract_dir),
        env=clean_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=25,
        check=False,
    )
    assert check_res.returncode == 0, f"Clean CheckOnly failed:\nSTDERR:\n{check_res.stderr}\nSTDOUT:\n{check_res.stdout}"
    marker = "launch-check-ok "
    check_line = next((ln for ln in check_res.stdout.splitlines() if marker in ln), None)
    assert check_line is not None, check_res.stdout
    check_payload = json.loads(check_line.split(marker, 1)[1])
    assert check_payload["python_kind"] == "portable-python"
    assert check_payload["needs_bootstrap"] is False
    assert check_payload["adapter_mode"] == "production"
    assert Path(check_payload["python"]).resolve() == (extract_dir / "runtime" / "py" / "python.exe").resolve()

    # 4. Zero-arg default production server launch + HTTP API E2E (health, SPA, Lin Qingyuan sandbox, PDF import)
    port = _free_loopback_port()
    base_url = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [
            ps51,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(extract_dir / "scripts" / "launch_workbench.ps1"),
            "-NoBrowser",
            "-Port",
            str(port),
            "-MaxPortAttempts",
            "1",
        ],
        cwd=str(extract_dir),
        env=clean_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        deadline = time.monotonic() + 30.0
        healthy = False
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            try:
                status, body = _http_json(f"{base_url}/health")
                if status == 200 and body.get("status") == "ok":
                    healthy = True
                    break
            except Exception:
                time.sleep(0.25)
        assert healthy, (
            f"Portable server failed health check on port {port} (rc={proc.poll()})\n"
            f"STDOUT={proc.stdout.read() if proc.poll() is not None and proc.stdout else ''}\n"
            f"STDERR={proc.stderr.read() if proc.poll() is not None and proc.stderr else ''}"
        )

        # SPA root HTML
        with urllib.request.urlopen(f"{base_url}/", timeout=5.0) as root_resp:
            assert root_resp.status == 200
            assert "<html" in root_resp.read().decode("utf-8").lower()

        # Default production mode check
        st, overview = _http_json(f"{base_url}/api/overview/summary")
        assert st == 200
        assert overview["readiness"]["adapter_mode"] == "production"
        assert overview["readiness"]["sandbox_active"] is False

        # Fetch session token
        st, sess = _http_json(f"{base_url}/api/session")
        assert st == 200
        headers = {"X-Session-Token": sess["session_token"]}

        # 4a. Lin Qingyuan sandbox enter -> verify data -> exit & clean
        st, sb_enter = _http_json(f"{base_url}/api/sandbox/enter", method="POST", headers=headers, payload={})
        assert st == 200
        assert sb_enter["active"] is True
        assert sb_enter["persona_name"] == "林清远"
        assert sb_enter["sandbox_dir_exists"] is True

        st, sb_overview = _http_json(f"{base_url}/api/overview/summary")
        assert st == 200
        assert sb_overview["readiness"]["sandbox_active"] is True

        st, sb_facts = _http_json(f"{base_url}/api/candidate/current")
        assert st == 200
        assert "林清远" in json.dumps(sb_facts, ensure_ascii=False)

        st, sb_exit = _http_json(f"{base_url}/api/sandbox/exit", method="POST", headers=headers, payload={})
        assert st == 200
        assert sb_exit["active"] is False
        assert sb_exit["sandbox_dir_exists"] is False
        assert not (extract_dir / "work" / "local-workbench" / "runtime" / "sandbox").exists()

        # 4b. Render a real 1-page PDF using extracted portable runtime, then upload it via HTTP PDF import API
        #     (exercises pdfminer.six + multiprocessing.get_context("spawn") inside portable server)
        pdf_gen_script = textwrap.dedent(
            """
            import base64, os, sys
            from pathlib import Path
            from backend.materials.renderer import ResumeRenderer
            from backend.runtime_config import load_runtime_config

            root = Path.cwd().resolve()
            task_root = root / "work" / "portable-pdf-seed"
            runtime_root = task_root / "runtime"
            runtime_root.mkdir(parents=True, exist_ok=True)
            os.environ["JOB_WORKBENCH_TASK_ROOT"] = str(task_root)
            os.environ["JOB_WORKBENCH_RUNTIME_ROOT"] = str(runtime_root)
            cfg = load_runtime_config()
            renderer = ResumeRenderer(
                materials_root=cfg.materials_root,
                template_path=root / "templates/resume_v1.html",
                browser=cfg.chromium_path,
                pdfinfo=cfg.pdfinfo_path,
                pdftoppm=cfg.pdftoppm_path,
                regular_font=cfg.regular_font_path,
                bold_font=cfg.bold_font_path,
            )
            content = {
                "basic_info": [{"id": "b1", "label": "姓名", "text": "陈明远"}],
                "skills": [{"id": "s1", "text": "熟悉 Python、FastAPI、Vue3 与自动化测试"}],
                "work_experiences": [],
                "projects": [],
                "education": [],
                "certificates": [],
            }
            out = renderer.render("seed-req", "seed-res", content, {"font_size_px": 12.6, "line_height": 1.42, "page_margin_mm": 14})
            print(base64.b64encode(Path(out["pdf"]["path"]).read_bytes()).decode("ascii"))
            """
        )
        portable_py = extract_dir / "runtime" / "py" / "python.exe"
        py_sub_env = _minimal_windows_env()
        py_sub_env["PYTHONNOUSERSITE"] = "1"
        py_sub_env["PYTHONDONTWRITEBYTECODE"] = "1"
        seed_res = subprocess.run(
            [str(portable_py), "-c", pdf_gen_script],
            cwd=str(extract_dir),
            env=py_sub_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
        assert seed_res.returncode == 0, f"Seed PDF render failed:\nSTDERR:\n{seed_res.stderr}\nSTDOUT:\n{seed_res.stdout}"
        pdf_b64 = seed_res.stdout.strip().splitlines()[-1]
        pdf_raw = base64.b64decode(pdf_b64)
        assert pdf_raw.startswith(b"%PDF")

        st, intent = _http_json(
            f"{base_url}/api/candidate/import-intents",
            method="POST",
            headers=headers,
            payload={"filename": "便携绿包测试简历.pdf", "size": len(pdf_raw)},
        )
        assert st == 200
        st, preview = _http_json(
            f"{base_url}/api/candidate/import-previews",
            method="POST",
            headers=headers,
            payload={
                "intent_token": intent["intent_token"],
                "filename": "便携绿包测试简历.pdf",
                "content_base64": pdf_b64,
                "flow": "general",
            },
        )
        assert st == 200
        assert preview["preview_id"]
        assert preview["filename"] == "便携绿包测试简历.pdf"
        serialized_preview = json.dumps(preview, ensure_ascii=False)
        assert "陈明远" in serialized_preview
        assert "FastAPI" in serialized_preview
    finally:
        _terminate_process_tree(proc)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe_sock:
        probe_sock.settimeout(0.5)
        assert probe_sock.connect_ex(("127.0.0.1", port)) != 0, f"Orphan server still listening on port {port}"

    # 5. Isolated portable Python E2E: A4 1-page/2-page render + >2 page hard block + bundled Playwright Node 24 fallback & CDP smoke
    portable_e2e_script = textwrap.dedent(
        """
        import http.server, json, os, shutil, socket, subprocess, sys, tempfile, threading, time, urllib.request
        from http.server import ThreadingHTTPServer
        from pathlib import Path

        from backend.collection.connectors import native_cdp
        from backend.collection.connectors.native_cdp import NativeChromeConnector, verified_node
        from backend.collection.schemas import SearchSnapshot
        from backend.materials.renderer import MaterialRenderError, ResumeRenderer, resolve_render_browser
        from backend.runtime_config import load_runtime_config
        from backend.sending.native_boss_cdp import NativeBossCdpClient

        root = Path.cwd().resolve()
        assert Path(sys.executable).resolve() == (root / "runtime" / "py" / "python.exe").resolve()
        assert not (root / "work" / "environment").exists()

        task_root = root / "work" / "portable-e2e-task"
        runtime_root = task_root / "runtime"
        runtime_root.mkdir(parents=True, exist_ok=True)
        os.environ["JOB_WORKBENCH_TASK_ROOT"] = str(task_root)
        os.environ["JOB_WORKBENCH_RUNTIME_ROOT"] = str(runtime_root)
        cfg = load_runtime_config()

        # A. A4 1-page, 2-page PDF/PNG render + verify_artifact + 3-page hard rejection
        renderer = ResumeRenderer(
            materials_root=cfg.materials_root,
            template_path=root / "templates/resume_v1.html",
            browser=cfg.chromium_path,
            pdfinfo=cfg.pdfinfo_path,
            pdftoppm=cfg.pdftoppm_path,
            regular_font=cfg.regular_font_path,
            bold_font=cfg.bold_font_path,
        )
        layout = {"font_size_px": 12.6, "line_height": 1.42, "page_margin_mm": 14}
        def make_content(lines):
            return {
                "basic_info": [{"id": "b1", "label": "姓名", "text": "绿包测试人"}],
                "skills": [{"id": f"s{i}", "text": ("安全文本" * 8) + str(i)} for i in range(lines)],
                "work_experiences": [],
                "projects": [],
                "education": [],
                "certificates": [],
            }
        one = renderer.render("lw-1", "res-1", make_content(3), layout)
        assert one["pdf"]["page_count"] == 1 and len(one["pages"]) == 1 and one["pages"][0]["bytes"] > 0
        renderer.verify_artifact(one, "lw-1", "res-1")

        two = renderer.render("lw-2", "res-2", make_content(75), layout)
        assert two["pdf"]["page_count"] == 2 and len(two["pages"]) == 2
        renderer.verify_artifact(two, "lw-2", "res-2")

        try:
            renderer.render("lw-3", "res-3", make_content(140), layout)
            raise AssertionError("expected PAGE_LIMIT_EXCEEDED")
        except MaterialRenderError as exc:
            assert str(exc).startswith("PAGE_LIMIT_EXCEEDED")

        # B. Bundled Playwright Node 24 fallback when system Node is absent
        native_cdp._system_node_candidates = lambda *_a, **_kw: []
        native_cdp._SYSTEM_NODE_PROBE_CACHE.clear()
        expected_pw_node = (root / "runtime" / "py" / "Lib" / "site-packages" / "playwright" / "driver" / "node.exe").resolve()
        resolved_node = verified_node(root)
        assert resolved_node == expected_pw_node, f"expected {expected_pw_node}, got {resolved_node}"
        assert native_cdp._verify_system_node_binary(resolved_node) is True

        # C. Loopback CDP smoke test powered by bundled Playwright Node 24
        class FixtureHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                if self.path.startswith("/web/geek/job"):
                    body = '''<html><body>
                      <div data-test-filters><input data-search-keyword value="Python"><span data-selected-city="广州">广州</span><span data-search-filter="jobType" data-filter-code="1901" data-selected="true">全职</span></div>
                      <article data-job-card data-job-id="lw-e2e-001" data-job-type="full_time">
                        <a href="/job_detail/lw-e2e-001.html">岗位</a>
                        <span data-title>后端工程师</span>
                        <span data-company>轻量测试科技</span>
                        <span data-city>广州</span>
                        <span data-salary>15-20K</span>
                        <span data-experience>3-5年</span>
                        <span data-education>本科</span>
                      </article></body></html>'''
                elif self.path.startswith("/job_detail/lw-e2e-001.html"):
                    body = '''<html><body><div data-job-detail>负责 Python 后端接口研发与自动化测试，熟悉 FastAPI 与 SQLite。</div></body></html>'''
                else:
                    body = '''<html><body><div id="ping">ok</div></body></html>'''
                encoded = body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
        origin = f"http://127.0.0.1:{server.server_address[1]}"
        threading.Thread(target=server.serve_forever, daemon=True).start()

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            cdp_port = int(s.getsockname()[1])
        browser_exe = resolve_render_browser(cfg.chromium_path)
        profile_dir = Path(tempfile.mkdtemp(dir=str(task_root), prefix="cdp_"))
        browser_proc = subprocess.Popen(
            [
                str(browser_exe),
                "--headless=new",
                f"--remote-debugging-port={cdp_port}",
                f"--user-data-dir={profile_dir}",
                "--no-first-run",
                "--no-default-browser-check",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        cdp_url = f"http://127.0.0.1:{cdp_port}"
        try:
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                try:
                    with urllib.request.urlopen(f"{cdp_url}/json/version", timeout=1.0) as r:
                        if r.status == 200:
                            break
                except Exception:
                    time.sleep(0.2)
            else:
                raise RuntimeError("local headless browser CDP failed to start")

            search = SearchSnapshot().model_dump(mode="json")
            with NativeChromeConnector(cdp_url, _test_origin=origin, delay_multiplier=1) as connector:
                cards = connector.list_batch(1, search)
                assert len(cards) == 1 and cards[0].stable_job_id == "lw-e2e-001"
                detail = connector.detail("lw-e2e-001")
                assert "FastAPI" in detail.raw_text

            with NativeBossCdpClient(cdp_url, _test_origin=origin) as client:
                client.open_tab()
                final_url = client.navigate(f"{origin}/ping", timeout_ms=15000)
                assert final_url.startswith(origin)
                _, ping_val = client.evaluate("() => document.getElementById('ping').textContent")
                assert ping_val == "ok"
        finally:
            if browser_proc.poll() is None:
                subprocess.run(
                    ["taskkill", "/PID", str(browser_proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    check=False,
                )
                try:
                    browser_proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    browser_proc.kill()
                    browser_proc.wait(timeout=5)
            server.shutdown()
            server.server_close()
            shutil.rmtree(profile_dir, ignore_errors=True)

        print("LIGHTWEIGHT_PORTABLE_E2E_OK")
        """
    )

    portable_py = extract_dir / "runtime" / "py" / "python.exe"
    sub_env = _minimal_windows_env()
    sub_env["PYTHONNOUSERSITE"] = "1"
    sub_env["PYTHONDONTWRITEBYTECODE"] = "1"
    e2e_res = subprocess.run(
        [str(portable_py), "-c", portable_e2e_script],
        cwd=str(extract_dir),
        env=sub_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    assert e2e_res.returncode == 0, f"Portable E2E failed:\nSTDOUT:\n{e2e_res.stdout}\nSTDERR:\n{e2e_res.stderr}"
    assert "LIGHTWEIGHT_PORTABLE_E2E_OK" in e2e_res.stdout

    # Report measured artifact metrics for release verification logs
    print(
        f"\n[PORTABLE_METRICS] zip_mb={zip_bytes / (1024 * 1024):.2f} "
        f"uncompressed_mb={uncompressed_bytes / (1024 * 1024):.2f} "
        f"file_count={len(infos)} "
        f"max_rel_len={max_rel_len} longest_rel={longest_rel}"
    )
