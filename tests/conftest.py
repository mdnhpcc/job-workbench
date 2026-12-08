"""Shared pytest configuration for short Windows basetemp and fast/slow test markers."""
from __future__ import annotations

import atexit
import os
from pathlib import Path
import shutil
import uuid

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def pytest_configure(config) -> None:
    """Register slow marker and set a short Windows-safe default basetemp inside active TaskRoot."""
    config.addinivalue_line(
        "markers",
        "slow: tests launching real Chromium/Playwright or full service lifecycle",
    )
    if getattr(config.option, "basetemp", None):
        return
    task_root_env = os.environ.get("JOB_WORKBENCH_TASK_ROOT", "").strip()
    if task_root_env:
        base_parent = Path(task_root_env).resolve() / "_pt"
    else:
        base_parent = PROJECT_ROOT / "work" / "_pt"
    base_parent.mkdir(parents=True, exist_ok=True)
    short_base = base_parent / f"r_{uuid.uuid4().hex[:6]}"
    config.option.basetemp = str(short_base)
    atexit.register(shutil.rmtree, short_base, True)
