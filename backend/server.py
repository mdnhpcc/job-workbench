"""Loopback single-port launcher with automatic port fallback for Job Workbench."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from typing import Sequence

import uvicorn

ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})


def find_available_port(
    host: str = "127.0.0.1",
    preferred_port: int = 8000,
    max_attempts: int = 20,
) -> int:
    if host not in ALLOWED_LOOPBACK_HOSTS:
        raise ValueError(f"Only loopback hosts are allowed, got: {host!r}")
    if isinstance(preferred_port, bool) or not isinstance(preferred_port, int) or not (1 <= preferred_port <= 65535):
        raise ValueError(f"Invalid preferred_port: {preferred_port!r}")
    if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or max_attempts < 1:
        raise ValueError(f"Invalid max_attempts: {max_attempts!r}")

    last_port = min(65535, preferred_port + max_attempts - 1)
    for candidate in range(preferred_port, last_port + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                probe.bind(("127.0.0.1", candidate))
            except OSError:
                continue
            return candidate
    raise RuntimeError("NO_AVAILABLE_PORT")


def _find_chrome_executable() -> str | None:
    """Return the path to an installed Chrome binary without launching or probing debug ports."""
    for cmd in ("chrome", "google-chrome"):
        found = shutil.which(cmd)
        if found:
            return found

    for env_key in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
        base_dir = os.environ.get(env_key)
        if not base_dir:
            continue
        candidate = os.path.join(base_dir, "Google", "Chrome", "Application", "chrome.exe")
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def _has_macos_chrome_app() -> bool:
    """Return True if Google Chrome.app exists in standard macOS Applications folders."""
    for app_path in (
        Path("/Applications/Google Chrome.app"),
        Path.home() / "Applications" / "Google Chrome.app",
    ):
        try:
            if app_path.exists():
                return True
        except OSError:
            continue
    return False


def _open_url_in_preferred_browser(url: str) -> None:
    """Open url in the user's normal Chrome browser if available, else fall back to webbrowser."""
    if sys.platform == "darwin":
        if _has_macos_chrome_app():
            try:
                subprocess.Popen(
                    ["open", "-a", "Google Chrome", url],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except OSError:
                pass
        webbrowser.open(url)
        return

    chrome_exe = _find_chrome_executable()
    if chrome_exe:
        try:
            subprocess.Popen(
                [chrome_exe, url],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except OSError:
            pass
    webbrowser.open(url)


def _open_browser_when_ready(url: str, timeout_seconds: float = 15.0) -> None:
    health_url = f"{url}/health"
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=1.0) as response:
                if response.status == 200:
                    _open_url_in_preferred_browser(url)
                    return
        except Exception:
            time.sleep(0.2)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Start the local single-port Job Workbench server.")
    parser.add_argument("--host", default="127.0.0.1", help="Loopback bind host (127.0.0.1 or localhost).")
    parser.add_argument("--port", type=int, default=8000, help="Preferred starting port.")
    parser.add_argument("--max-port-attempts", type=int, default=20, help="Maximum consecutive ports to probe.")
    parser.add_argument("--open-browser", action="store_true", help="Open default browser once /health responds.")
    args = parser.parse_args(argv)

    port = find_available_port(host=args.host, preferred_port=args.port, max_attempts=args.max_port_attempts)
    os.environ["JOB_WORKBENCH_PORT"] = str(port)
    url = f"http://127.0.0.1:{port}"
    print(f"job-workbench-ready url={url} port={port}", flush=True)

    if args.open_browser:
        threading.Thread(target=_open_browser_when_ready, args=(url,), daemon=True).start()

    uvicorn.run("backend.app:app", host="127.0.0.1", port=port, reload=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
