from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow


ROOT = Path(__file__).resolve().parents[2]
PWSH = Path(os.environ.get("PSHOME", "")) / "pwsh.exe"
if not PWSH.exists():
    PWSH = Path("pwsh.exe")
START = ROOT / "scripts" / "start_project.ps1"
STOP = ROOT / "scripts" / "stop_project.ps1"
TASK = Path(os.environ["JOB_WORKBENCH_TASK_ROOT"])
RUNTIME = TASK / "tests/lifecycle-runtime"


def run_script(script: Path, *args: str, timeout: int = 45) -> subprocess.CompletedProcess[str]:
    log_root = TASK / "lifecycle-test-logs"
    log_root.mkdir(parents=True, exist_ok=True)
    token = f"{time.time_ns()}-{script.stem}"
    stdout_path = log_root / f"{token}.stdout.log"
    stderr_path = log_root / f"{token}.stderr.log"
    with stdout_path.open("w", encoding="utf-8") as stdout, stderr_path.open("w", encoding="utf-8") as stderr:
        process = subprocess.run(
            [str(PWSH), "-NoProfile", "-File", str(script), "-TaskRoot", str(TASK),
             *(["-RuntimeRoot", str(RUNTIME)] if script == START else []), *args],
            cwd=ROOT,
            text=True,
            stdout=stdout,
            stderr=stderr,
            timeout=timeout,
            env={**os.environ, "JOB_WORKBENCH_LIFECYCLE_VALIDATION": "1"},
        )
    return subprocess.CompletedProcess(
        process.args,
        process.returncode,
        stdout_path.read_text(encoding="utf-8"),
        stderr_path.read_text(encoding="utf-8"),
    )


def port_open(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.3)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def ensure_stopped() -> None:
    run_script(STOP)


@pytest.fixture(autouse=True)
def lifecycle_cleanup():
    ensure_stopped()
    yield
    ensure_stopped()


def test_normal_start_health_owned_state_and_repeat_stop():
    started = run_script(START, "-NoWait")
    assert started.returncode == 0, started.stderr
    assert "project-start-ok" in started.stdout
    with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=2) as response:
        health = json.load(response)
    assert health["status"] == "ok"
    assert health["instance_id"] in started.stdout
    assert port_open(5173)
    stopped = run_script(STOP)
    assert stopped.returncode == 0, stopped.stderr
    assert not port_open(8000) and not port_open(5173)
    repeated = run_script(STOP)
    assert repeated.returncode == 0
    assert "project-stop-ok" in repeated.stdout


def test_occupied_port_is_preserved():
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 8000))
    listener.listen()
    try:
        result = run_script(START, "-NoWait")
        assert result.returncode != 0
        assert "PORT_IN_USE" in result.stderr
        assert listener.getsockname()[1] == 8000
    finally:
        listener.close()


@pytest.mark.parametrize("scenario", ["BackendExit", "FrontendExit", "HealthTimeout"])
def test_partial_start_and_timeout_cleanup(scenario: str):
    result = run_script(START, "-NoWait", "-ValidationScenario", scenario, "-HealthTimeoutSeconds", "2")
    assert result.returncode != 0
    assert "START_TIMEOUT" in result.stderr
    assert not port_open(8000) and not port_open(5173)


def test_ctrl_c_uses_owned_cleanup():
    if not sys.stdin.isatty():
        pytest.skip("requires an interactive Windows console to deliver Ctrl+C")
    process = subprocess.Popen(
        [str(PWSH), "-NoProfile", "-File", str(START), "-TaskRoot", str(TASK), "-RuntimeRoot", str(RUNTIME)],
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        env={**os.environ, "JOB_WORKBENCH_LIFECYCLE_VALIDATION": "1"},
    )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and not (port_open(8000) and port_open(5173)):
        if process.poll() is not None:
            break
        time.sleep(0.2)
    assert process.poll() is None
    process.send_signal(signal.CTRL_BREAK_EVENT)
    process.wait(timeout=20)
    assert not port_open(8000) and not port_open(5173)
