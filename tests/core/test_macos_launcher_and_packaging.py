"""T1-5B tests: macOS launcher scripts, .gitattributes, dual-platform Release ZIP packaging (with Unix 0755), README, and macOS CI."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import textwrap
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[2]
RULES_PATH = ROOT / "config" / "public_export_rules.json"
BUILD_SCRIPT = ROOT / "scripts" / "build_release_zip.ps1"
MACOS_SH = ROOT / "scripts" / "launch_workbench.sh"
MACOS_COMMAND = ROOT / "启动工作台.command"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


def _powershell51() -> str:
    found = shutil.which("powershell") or shutil.which("powershell.exe")
    assert found is not None, "Windows PowerShell 5.1 (powershell.exe) must be available on Windows"
    return found


def _powershell_engines() -> list[tuple[str, str]]:
    engines: list[tuple[str, str]] = [("ps51", _powershell51())]
    pwsh = shutil.which("pwsh") or shutil.which("pwsh.exe")
    if pwsh is not None:
        engines.append(("pwsh7", pwsh))
    return engines


def _find_working_bash() -> str | None:
    candidates: list[str] = []
    if sys.platform == "win32":
        for win_bash in (
            r"C:\Program Files\Git\bin\bash.exe",
            r"C:\Program Files\Git\usr\bin\bash.exe",
            r"C:\Program Files (x86)\Git\bin\bash.exe",
        ):
            if Path(win_bash).is_file():
                candidates.append(win_bash)
    which_bash = shutil.which("bash")
    if which_bash:
        candidates.append(which_bash)

    seen: set[str] = set()
    for candidate in candidates:
        key = candidate.lower() if sys.platform == "win32" else candidate
        if key in seen:
            continue
        seen.add(key)
        try:
            probe = subprocess.run(
                [candidate, "-c", "exit 0"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except OSError:
            continue
        if probe.returncode == 0:
            return candidate
    return None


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


def test_macos_launcher_scripts_encoding_lf_shebang_and_desensitization() -> None:
    rules = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    patterns = rules["desensitization_scan"]["patterns"]
    placeholders = [str(p).lower() for p in rules["desensitization_scan"]["allowed_placeholders"]]

    for script_path in (MACOS_SH, MACOS_COMMAND):
        assert script_path.is_file(), f"Missing macOS launcher script: {script_path}"
        raw = script_path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"{script_path.name} must not have UTF-8 BOM"
        assert b"\r" not in raw, f"{script_path.name} must use pure LF line endings"
        text = raw.decode("utf-8")
        assert text.startswith("#!/usr/bin/env bash\n"), f"{script_path.name} must start with #!/usr/bin/env bash"

    sh_text = MACOS_SH.read_text(encoding="utf-8")
    for token in (
        "set -euo pipefail",
        "PYTHONNOUSERSITE=1",
        "PYTHONDONTWRITEBYTECODE=1",
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "--check-only",
        "--port",
        "--max-port-attempts",
        "--no-browser",
        "--task-root",
        "--runtime-root",
        "--adapter-mode",
        "PATH_BOUNDARY",
        "FRONTEND_DIST_MISSING",
        "PYTHON_VERSION_UNSUPPORTED",
        "ENV_NOT_READY",
        "ENV_BOOTSTRAP_FAILED",
        "https://pypi.tuna.tsinghua.edu.cn/simple",
        "launch-check-ok ",
    ):
        assert token in sh_text, f"Missing expected token in launch_workbench.sh: {token}"

    cmd_text = MACOS_COMMAND.read_text(encoding="utf-8")
    assert "scripts/launch_workbench.sh" in cmd_text
    assert "read -r -p" in cmd_text

    # Desensitization scan across all newly touched text artifacts
    for rel in (
        "scripts/launch_workbench.sh",
        "启动工作台.command",
        ".github/workflows/ci.yml",
        "README.md",
        "config/public_export_rules.json",
    ):
        content = (ROOT / rel).read_text(encoding="utf-8")
        for pat_name, pat_expr in patterns.items():
            for match in re.finditer(pat_expr, content):
                low = match.group(0).lower()
                assert any(ph in low for ph in placeholders), (
                    f"Desensitization leak ({pat_name}) in {rel}: {match.group(0)!r}"
                )


def test_gitattributes_and_export_rules_dual_platform_profiles() -> None:
    gitattributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "*.sh text eol=lf" in gitattributes
    assert "*.command text eol=lf" in gitattributes

    rules = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    assert rules["schema_version"] == 1
    release_zip = rules["release_zip"]
    shared_roots = release_zip["root_files"]
    for shared in ("LICENSE", "pyproject.toml", "uv.lock", ".gitignore", ".gitattributes"):
        assert shared in shared_roots
    assert "启动工作台.bat" not in shared_roots
    assert "启动工作台.command" not in shared_roots

    profiles = release_zip["platform_profiles"]
    win = profiles["windows"]
    assert win["default_zip_name"] == "job-workbench-win64-release.zip"
    assert "启动工作台.bat" in win["root_files"]
    assert "启动工作台.command" in win["exclude_rel_paths"]
    assert "scripts/launch_workbench.sh" in win["exclude_rel_paths"]
    assert "*.command" in win["exclude_file_globs"]
    assert "*.sh" in win["exclude_file_globs"]
    assert win["unix_executable_globs"] == []

    mac = profiles["macos"]
    assert mac["default_zip_name"] == "job-workbench-macos-release.zip"
    assert "启动工作台.command" in mac["root_files"]
    assert "启动工作台.bat" in mac["exclude_rel_paths"]
    assert "scripts/launch_workbench.ps1" in mac["exclude_rel_paths"]
    assert "*.bat" in mac["exclude_file_globs"]
    assert "*.cmd" in mac["exclude_file_globs"]
    assert "*.ps1" in mac["exclude_file_globs"]
    assert "*.sh" in mac["unix_executable_globs"]
    assert "*.command" in mac["unix_executable_globs"]


def test_ci_workflow_yaml_structure_and_macos_job_coverage() -> None:
    assert CI_WORKFLOW.is_file()
    raw = CI_WORKFLOW.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in raw
    ci_text = raw.decode("utf-8")
    assert "\t" not in ci_text, "YAML files must not contain tab characters"

    try:
        import yaml  # type: ignore[import-not-found]
    except ImportError:
        yaml = None
    if yaml is not None:
        parsed = yaml.safe_load(ci_text)
        assert isinstance(parsed, dict)
        assert "backend" in parsed["jobs"]
        assert "backend-macos" in parsed["jobs"]
        assert "frontend" in parsed["jobs"]
        assert parsed["jobs"]["backend-macos"]["runs-on"] == "macos-latest"

    for token in (
        "backend:",
        "windows-latest",
        "backend-macos:",
        "macos-latest",
        "frontend:",
        "ubuntu-latest",
        "scripts/launch_workbench.sh",
        "启动工作台.command",
        "--check-only",
        "/health",
        "/api/settings/chrome-cdp",
        'data["os_family"] == "darwin"',
        'data["shell_label"] == "终端（Terminal）"',
        "classic-blue",
        "ink-compact",
        "modern-slate",
        "executive-pine",
        "work/ci-macos-resume-artifacts/",
        "actions/upload-artifact@v4",
    ):
        assert token in ci_text, f"Missing expected CI workflow token: {token}"

    # Verify every inline `uv run python -c '...'` snippet in ci.yml compiles cleanly as valid Python
    snippets = re.findall(r"uv run python -c '\n(.*?)\n[ \t]*'", ci_text, re.S)
    assert len(snippets) >= 3, "Expected inline Python verification snippets in macOS CI job"
    for idx, snippet in enumerate(snippets):
        compile(textwrap.dedent(snippet), f"ci.yml:snippet_{idx}", "exec")


def test_macos_launcher_bash_syntax_check() -> None:
    bash_exe = _find_working_bash()
    if bash_exe is None:
        if sys.platform != "win32":
            pytest.fail("bash must be available on POSIX platforms")
        pytest.skip("No working bash (Git Bash / WSL) available on this Windows host")

    for script_path in (MACOS_SH, MACOS_COMMAND):
        res = subprocess.run(
            [bash_exe, "-n", str(script_path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
        assert res.returncode == 0, f"bash -n failed for {script_path}: {res.stderr}\n{res.stdout}"

    # Verify json_escape from launch_workbench.sh correctly escapes \, ", tab, CR, and LF into valid single-line JSON
    sh_text = MACOS_SH.read_text(encoding="utf-8")
    fn_match = re.search(r"json_escape\(\)\s*\{.*?\n\}", sh_text, re.S)
    assert fn_match is not None, "json_escape function not found in scripts/launch_workbench.sh"
    probe_script = (
        fn_match.group(0)
        + "\n"
        + 'sample=$1\n'
        + 'printf \'{"v":"%s"}\' "$(json_escape "$sample")"\n'
    )
    sample_value = 'path\\with "quotes"\tand\rcarriage\nnewline 中文'
    esc_res = subprocess.run(
        [bash_exe, "-c", probe_script, "_", sample_value],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
        check=False,
    )
    assert esc_res.returncode == 0, f"json_escape probe failed: {esc_res.stderr}\n{esc_res.stdout}"
    raw_json = esc_res.stdout
    assert "\n" not in raw_json and "\r" not in raw_json and "\t" not in raw_json, (
        f"json_escape produced unescaped control character: {raw_json!r}"
    )
    assert json.loads(raw_json) == {"v": sample_value}


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX live execution test for scripts/launch_workbench.sh")
def test_macos_launcher_posix_check_only_and_boundary_guards(tmp_path: Path) -> None:
    # 1. Valid --check-only on project root (with isolated task root inside work/)
    rel_task = f"work/pytest-sh-check-{os.getpid()}"
    res = subprocess.run(
        [
            "bash",
            str(MACOS_SH),
            "--check-only",
            "--task-root",
            rel_task,
            "--adapter-mode",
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
    assert res.returncode == 0, f"stderr={res.stderr}\nstdout={res.stdout}"
    marker = "launch-check-ok "
    line = next((ln for ln in res.stdout.splitlines() if marker in ln), None)
    assert line is not None, res.stdout
    payload = json.loads(line.split(marker, 1)[1])
    assert payload["status"] == "ok"
    assert payload["adapter_mode"] == "disabled"
    assert payload["port"] == 8000
    assert payload["max_port_attempts"] == 20
    assert Path(payload["frontend_dist"]).name == "index.html"
    assert not (ROOT / rel_task).exists(), "--check-only must not create task_root"

    # 2. Validation errors
    for bad_args in (
        ["--adapter-mode", "invalid"],
        ["--port", "70000"],
        ["--max-port-attempts", "0"],
    ):
        bad_res = subprocess.run(
            ["bash", str(MACOS_SH), "--check-only", *bad_args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
        assert bad_res.returncode == 2
        assert "VALIDATION_ERROR" in bad_res.stderr

    # 3. Path boundary and symlink guards in isolated fake project
    fake_proj = tmp_path / "proj with space"
    (fake_proj / "scripts").mkdir(parents=True)
    (fake_proj / "frontend" / "dist").mkdir(parents=True)
    (fake_proj / "work").mkdir(parents=True)
    shutil.copy2(MACOS_SH, fake_proj / "scripts" / "launch_workbench.sh")
    (fake_proj / "frontend" / "dist" / "index.html").write_text("<html></html>", encoding="utf-8")

    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    symlink_in_work = fake_proj / "work" / "linked-task"
    symlink_in_work.symlink_to(outside_dir)

    for bad_path_args in (
        ["--task-root", "work"],
        ["--task-root", "work/../outside"],
        ["--task-root", str(outside_dir)],
        ["--task-root", "work/linked-task"],
        ["--task-root", "work/task-a", "--runtime-root", "work/task-a"],
        ["--task-root", "work/task-a", "--runtime-root", "work/task-b/runtime"],
    ):
        p_res = subprocess.run(
            ["bash", str(fake_proj / "scripts" / "launch_workbench.sh"), "--check-only", *bad_path_args],
            cwd=fake_proj,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
        assert p_res.returncode == 2, f"expected PATH_BOUNDARY for {bad_path_args}, got rc={p_res.returncode}"
        assert "PATH_BOUNDARY" in p_res.stderr
        assert not (fake_proj / ".venv").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell Release ZIP build tests")
def test_build_release_zip_bom_dual_engine_syntax_and_dual_platform_packaging(tmp_path: Path) -> None:
    assert BUILD_SCRIPT.read_bytes().startswith(b"\xef\xbb\xbf"), (
        "scripts/build_release_zip.ps1 must retain UTF-8 BOM for Windows PowerShell 5.1"
    )

    engines = _powershell_engines()
    for engine_name, shell_exe in engines:
        parse_cmd = (
            "$tokens=$null;$errs=$null;"
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{str(BUILD_SCRIPT)}',[ref]$tokens,[ref]$errs);"
            "if($errs.Count -gt 0){$errs | ForEach-Object{[Console]::Error.WriteLine($_.Message)}; exit 1}"
        )
        parse_res = subprocess.run(
            [shell_exe, "-NoProfile", "-Command", parse_cmd],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert parse_res.returncode == 0, f"[{engine_name}] syntax error: {parse_res.stderr}\n{parse_res.stdout}"

    # 1. Windows target (explicit & default compatibility)
    ps51 = _powershell51()
    win_zip = tmp_path / "job-workbench-win64-release.zip"
    win_res = subprocess.run(
        [
            ps51,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(BUILD_SCRIPT),
            "-TargetPlatform",
            "windows",
            "-OutputPath",
            str(win_zip),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert win_res.returncode == 0, f"stderr={win_res.stderr}\nstdout={win_res.stdout}"
    assert "release-zip-ok " in win_res.stdout
    assert "target=windows" in win_res.stdout
    assert win_zip.is_file()

    with zipfile.ZipFile(win_zip, "r") as zf:
        assert zf.testzip() is None
        raw_names = zf.namelist()
        assert all("\\" not in name for name in raw_names), "All ZIP entries must use forward slashes"
        names = set(raw_names)
        assert "启动工作台.bat" in names
        assert "scripts/launch_workbench.ps1" in names
        assert "启动工作台.command" not in names
        assert "scripts/launch_workbench.sh" not in names
        assert not any(n.endswith((".sh", ".command")) for n in names)

    # 2. macOS target verified under BOTH PS 5.1 and pwsh 7
    for engine_name, shell_exe in engines:
        mac_zip = tmp_path / f"job-workbench-macos-{engine_name}.zip"
        mac_res = subprocess.run(
            [
                shell_exe,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(BUILD_SCRIPT),
                "-TargetPlatform",
                "macos",
                "-OutputPath",
                str(mac_zip),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
        assert mac_res.returncode == 0, f"[{engine_name}] stderr={mac_res.stderr}\nstdout={mac_res.stdout}"
        assert "release-zip-ok " in mac_res.stdout
        assert "target=macos" in mac_res.stdout
        assert mac_zip.is_file()

        with zipfile.ZipFile(mac_zip, "r") as zf:
            assert zf.testzip() is None, f"[{engine_name}] macOS ZIP integrity check failed"
            infos = zf.infolist()
            assert len(infos) > 20
            raw_names = [info.filename for info in infos]
            assert all("\\" not in name for name in raw_names), f"[{engine_name}] Backslash found in ZIP entry"
            names = set(raw_names)

            for required in (
                "启动工作台.command",
                "scripts/launch_workbench.sh",
                "LICENSE",
                "README.md",
                "pyproject.toml",
                "uv.lock",
                ".gitignore",
                ".gitattributes",
                "backend/app.py",
                "backend/server.py",
                "frontend/dist/index.html",
                "config/public_export_rules.json",
                "docs/third-party-notices.md",
            ):
                assert required in names, f"[{engine_name}] Missing required entry in macOS ZIP: {required}"

            for forbidden in (
                "启动工作台.bat",
                "scripts/launch_workbench.ps1",
                "AGENTS.md",
                "scripts/ag_harness.py",
                "scripts/sync_public_release.ps1",
                "config/ag_harness_routing.json",
            ):
                assert forbidden not in names, f"[{engine_name}] Forbidden entry leaked into macOS ZIP: {forbidden}"

            assert not any(n.endswith((".bat", ".cmd", ".ps1")) for n in names), (
                f"[{engine_name}] Windows script leaked into macOS ZIP"
            )
            assert not any(n.startswith(("work/", ".git/", "docs/harness/", "docs/archive/")) for n in names)

            # Verify Unix create_system (3) and POSIX permissions (0755 for .sh/.command, 0644 for regular files)
            for info in infos:
                assert info.create_system == 3, (
                    f"[{engine_name}] Expected Unix create_system=3 for {info.filename}, got {info.create_system}"
                )
                unix_mode = (info.external_attr >> 16) & 0xFFFF
                assert (unix_mode & 0o170000) == 0o100000, (
                    f"[{engine_name}] Expected S_IFREG (0o100000) for {info.filename}, got {oct(unix_mode)}"
                )
                expected_perm = 0o755 if info.filename.endswith((".sh", ".command")) else 0o644
                actual_perm = unix_mode & 0o777
                assert actual_perm == expected_perm, (
                    f"[{engine_name}] Expected {oct(expected_perm)} for {info.filename}, got {oct(actual_perm)}"
                )

            # Verify sanitized README inside macOS ZIP has zero broken local links
            mac_readme = zf.read("README.md").decode("utf-8")
            assert "AGENTS.md" not in mac_readme
            assert "release-strip-start" not in mac_readme
            assert "job-workbench-macos-release.zip" in mac_readme
            assert "启动工作台.command" in mac_readme
            for target in _extract_markdown_local_links(mac_readme):
                assert target in names, f"[{engine_name}] Broken README link inside macOS ZIP: {target}"

    # 3. macOS + IncludePortableRuntime must fail closed without creating any ZIP
    rejected_zip = tmp_path / "should-not-exist-macos-portable.zip"
    reject_res = subprocess.run(
        [
            ps51,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(BUILD_SCRIPT),
            "-TargetPlatform",
            "macos",
            "-IncludePortableRuntime",
            "-OutputPath",
            str(rejected_zip),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        check=False,
    )
    assert reject_res.returncode != 0
    assert "PORTABLE_RUNTIME_UNSUPPORTED_PLATFORM" in (reject_res.stderr + reject_res.stdout)
    assert not rejected_zip.exists()

    # 4. Atomic overwrite of existing ZIP + zero leftover .tmp-* files on both success and failure
    atomic_dir = tmp_path / "atomic-check"
    atomic_dir.mkdir()
    atomic_zip = atomic_dir / "job-workbench-macos-atomic.zip"
    sentinel_bytes = b"PREVIOUS_VALID_ARCHIVE_SENTINEL"
    atomic_zip.write_bytes(sentinel_bytes)

    # 4a. Failed build (desensitization leak) must preserve existing target ZIP and leave zero .tmp-* files
    leaky_src = tmp_path / "leaky-macos-src"
    (leaky_src / "config").mkdir(parents=True)
    (leaky_src / "docs").mkdir(parents=True)
    shutil.copy2(RULES_PATH, leaky_src / "config" / "public_export_rules.json")
    shutil.copy2(ROOT / "LICENSE", leaky_src / "LICENSE")
    (leaky_src / "README.md").write_text("# Clean\n", encoding="utf-8")
    (leaky_src / "docs" / "bad.md").write_text("/Users/" + "alice_private/secret.txt\n", encoding="utf-8")

    fail_res = subprocess.run(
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
            str(leaky_src),
            "-OutputPath",
            str(atomic_zip),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    assert fail_res.returncode != 0
    assert "DESENSITIZATION_VIOLATION" in (fail_res.stderr + fail_res.stdout)
    assert atomic_zip.read_bytes() == sentinel_bytes, "Failed build must not clobber pre-existing output ZIP"
    assert list(atomic_dir.glob("*.tmp-*")) == []

    # 4b. Successful atomic replace over existing target ZIP under PS 5.1 & pwsh 7 leaves zero .tmp-* files
    clean_src = tmp_path / "clean-macos-src"
    (clean_src / "config").mkdir(parents=True)
    (clean_src / "scripts").mkdir(parents=True)
    shutil.copy2(RULES_PATH, clean_src / "config" / "public_export_rules.json")
    shutil.copy2(ROOT / "LICENSE", clean_src / "LICENSE")
    shutil.copy2(MACOS_COMMAND, clean_src / "启动工作台.command")
    shutil.copy2(MACOS_SH, clean_src / "scripts" / "launch_workbench.sh")
    (clean_src / "README.md").write_text("# Clean\n", encoding="utf-8")

    for engine_name, shell_exe in engines:
        atomic_zip.write_bytes(sentinel_bytes)
        replace_res = subprocess.run(
            [
                shell_exe,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(BUILD_SCRIPT),
                "-TargetPlatform",
                "macos",
                "-SourceRoot",
                str(clean_src),
                "-OutputPath",
                str(atomic_zip),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
        assert replace_res.returncode == 0, f"[{engine_name}] stderr={replace_res.stderr}\nstdout={replace_res.stdout}"
        assert list(atomic_dir.glob("*.tmp-*")) == []
        assert list(tmp_path.glob("*.tmp-*")) == []
        with zipfile.ZipFile(atomic_zip, "r") as zf:
            assert zf.testzip() is None
            info_sh = zf.getinfo("scripts/launch_workbench.sh")
            assert info_sh.create_system == 3
            assert ((info_sh.external_attr >> 16) & 0o777) == 0o755

    # 4c. Failure after writing & patching temp ZIP (promote onto existing directory) must clean up temp ZIP
    dir_collision = atomic_dir / "cannot-overwrite-dir.zip"
    dir_collision.mkdir()
    collide_res = subprocess.run(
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
            str(clean_src),
            "-OutputPath",
            str(dir_collision),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    assert collide_res.returncode != 0
    assert dir_collision.is_dir()
    assert list(atomic_dir.glob("*.tmp-*")) == []
