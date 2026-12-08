from __future__ import annotations

from pathlib import Path
import os
import socket
import subprocess
import time

import pytest

pytestmark = pytest.mark.slow

from backend.runtime_paths import UnsafeRuntimePath, guarded_child, guarded_project_path


ROOT = Path(__file__).resolve().parents[2]
TASK = ROOT / "work/job-workbench-stage2-candidate-config-20260919"
PWSH = Path(os.environ.get("PSHOME", "")) / "pwsh.exe"
if not PWSH.exists():
    PWSH = Path("pwsh.exe")
START = ROOT / "scripts/start_project.ps1"
STOP = ROOT / "scripts/stop_project.ps1"


def script(script_path: Path, *args: str, timeout: int = 45):
    return subprocess.run([str(PWSH), "-NoProfile", "-File", str(script_path), *args], cwd=ROOT, text=True, capture_output=True, timeout=timeout, env={**os.environ, "JOB_WORKBENCH_LIFECYCLE_VALIDATION": "1"})


def port_open(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.2)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def test_runtime_paths_reject_escape(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    task = root / "work" / "task"
    task.mkdir(parents=True)
    assert guarded_project_path(root, task) == task.resolve()
    with pytest.raises(UnsafeRuntimePath):
        guarded_project_path(root, root.parent / "outside")
    with pytest.raises(UnsafeRuntimePath):
        guarded_child(task, "../escape")


@pytest.mark.parametrize("scenario", ["BackendExit", "FrontendExit", "HealthTimeout"])
def test_failed_start_cleans_only_owned_services(scenario: str):
    runtime = TASK / "tests" / f"lifecycle-{scenario.lower()}-{time.time_ns()}"
    result = script(START, "-TaskRoot", str(TASK), "-RuntimeRoot", str(runtime), "-NoWait", "-ValidationScenario", scenario, "-HealthTimeoutSeconds", "2")
    assert result.returncode != 0
    assert "START_TIMEOUT" in result.stderr
    assert not port_open(8000) and not port_open(5173)
