"""Python subprocess wrapper for the Node 24 native WebSocket CDP BOSS runtime."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from backend.collection.connectors.native_cdp import NODE_ENV_ERROR_CODES, PROJECT_ROOT, verified_node
from backend.runtime_paths import guarded_project_path


MAX_IPC_BYTES = 2 * 1024 * 1024


class BossCdpError(RuntimeError):
    """Structured error raised by the native WebSocket CDP runtime."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class BossCdpUnreachableError(BossCdpError):
    pass


class BossCdpDisconnectedError(BossCdpError):
    pass


class BossCdpTimeoutError(BossCdpError):
    pass


def _raise_for_code(code: str) -> None:
    if code == "CHROME_CDP_UNREACHABLE":
        raise BossCdpUnreachableError(code)
    if code in {"CHROME_CDP_DISCONNECTED", "IPC_EOF", "TARGET_CLOSED"}:
        raise BossCdpDisconnectedError("CHROME_CDP_DISCONNECTED")
    if code in {"BOSS_PAGE_TIMEOUT", "IPC_TIMEOUT"}:
        raise BossCdpTimeoutError("BOSS_PAGE_TIMEOUT")
    raise BossCdpError(code)


class NativeBossCdpClient:
    """Manages one verified Node 24 child talking directly to Chrome DevTools WebSocket."""

    def __init__(
        self,
        cdp_url: str,
        *,
        _test_origin: str | None = None,
        max_session_seconds: float = 90.0,
    ):
        self.cdp_url = cdp_url
        self._test_origin = _test_origin.rstrip("/") if _test_origin else None
        self._max_session_seconds = max(0.2, float(max_session_seconds))
        self._session_deadline = 0.0
        self._process: subprocess.Popen[bytes] | None = None
        self._responses: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=64)
        self._writes: queue.Queue[bytes | None] = queue.Queue(maxsize=8)
        self._reader: threading.Thread | None = None
        self._writer: threading.Thread | None = None
        self._serial = 0
        self._closed = False
        self.active_target_id: str | None = None
        self.current_url: str = ""
        self.cleanup_receipt: dict[str, Any] | None = None

    def __enter__(self) -> NativeBossCdpClient:
        self.connect()
        return self

    def __exit__(self, exc_type=None, exc=None, tb=None) -> None:
        self.close()

    def remaining_seconds(self) -> float:
        return max(0.0, self._session_deadline - time.monotonic())

    @property
    def url(self) -> str:
        return self.current_url

    def connect(self) -> None:
        if self._process is not None:
            return
        self._session_deadline = time.monotonic() + self._max_session_seconds
        try:
            binary = verified_node()
        except ValueError as exc:
            code = str(exc)
            if code in NODE_ENV_ERROR_CODES:
                raise BossCdpError(code) from exc
            raise
        runtime_path = guarded_project_path(PROJECT_ROOT, Path(__file__).with_name("native_boss_cdp_runtime.mjs"))
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("NODE_", "NPM_", "UV_"))}
        self._process = subprocess.Popen(
            [str(binary), str(runtime_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=PROJECT_ROOT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            bufsize=0,
        )
        process = self._process

        def _deliver(payload: dict[str, Any]) -> None:
            try:
                self._responses.put(payload, timeout=0.2)
            except queue.Full:
                pass

        def _read_loop() -> None:
            assert process.stdout is not None
            try:
                while True:
                    line = process.stdout.readline(MAX_IPC_BYTES + 1)
                    if not line:
                        _deliver({"transport_error": "IPC_EOF"})
                        return
                    if len(line) > MAX_IPC_BYTES or not line.endswith(b"\n"):
                        _deliver({"transport_error": "IPC_PROTOCOL_ERROR"})
                        return
                    try:
                        parsed = json.loads(line)
                    except (ValueError, UnicodeError):
                        _deliver({"transport_error": "IPC_PROTOCOL_ERROR"})
                        return
                    if not isinstance(parsed, dict):
                        _deliver({"transport_error": "IPC_PROTOCOL_ERROR"})
                        return
                    _deliver(parsed)
            except OSError:
                _deliver({"transport_error": "IPC_EOF"})

        def _write_loop() -> None:
            assert process.stdin is not None
            try:
                while True:
                    chunk = self._writes.get()
                    if chunk is None:
                        return
                    view = memoryview(chunk)
                    while view:
                        written = process.stdin.write(view)
                        if not written:
                            raise OSError("IPC_EOF")
                        view = view[written:]
                    process.stdin.flush()
            except (OSError, ValueError):
                _deliver({"transport_error": "IPC_EOF"})

        self._reader = threading.Thread(target=_read_loop, daemon=True)
        self._writer = threading.Thread(target=_write_loop, daemon=True)
        self._reader.start()
        self._writer.start()

        try:
            self._rpc(
                "connect",
                {"cdp_url": self.cdp_url, "test_origin": self._test_origin},
                timeout_seconds=min(8.0, self._max_session_seconds),
            )
        except BaseException:
            self.close()
            raise

    def _enqueue(self, op: str, params: dict[str, Any]) -> int:
        self._serial += 1
        req_id = self._serial
        raw = (json.dumps({"id": req_id, "op": op, "params": params}, ensure_ascii=False) + "\n").encode("utf-8")
        if len(raw) > MAX_IPC_BYTES:
            raise BossCdpError("IPC_MESSAGE_SIZE")
        try:
            self._writes.put_nowait(raw)
        except queue.Full as exc:
            raise BossCdpDisconnectedError("CHROME_CDP_DISCONNECTED") from exc
        return req_id

    def _rpc(self, op: str, params: dict[str, Any], *, timeout_seconds: float = 15.0) -> dict[str, Any]:
        if self._closed or self._process is None:
            raise BossCdpDisconnectedError("CHROME_CDP_DISCONNECTED")
        now = time.monotonic()
        if now >= self._session_deadline:
            self._force_kill()
            raise BossCdpTimeoutError("BOSS_PAGE_TIMEOUT")
        deadline = min(self._session_deadline, now + max(0.1, timeout_seconds))
        req_id = self._enqueue(op, params)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._force_kill()
                raise BossCdpTimeoutError("BOSS_PAGE_TIMEOUT")
            try:
                msg = self._responses.get(timeout=min(0.05, remaining))
            except queue.Empty:
                if self._process.poll() is not None:
                    raise BossCdpDisconnectedError("CHROME_CDP_DISCONNECTED")
                continue
            if msg.get("transport_error"):
                _raise_for_code(str(msg["transport_error"]))
            if msg.get("id") != req_id:
                continue
            if "error" in msg:
                _raise_for_code(str(msg["error"]))
            result = msg.get("result")
            if not isinstance(result, dict):
                raise BossCdpError("IPC_PROTOCOL_ERROR")
            return result

    def _force_kill(self) -> None:
        process = self._process
        if process is not None and process.poll() is None:
            try:
                process.kill()
                process.wait(timeout=1.0)
            except Exception:
                pass

    def close(self) -> dict[str, Any] | None:
        if self._closed:
            return self.cleanup_receipt
        self._closed = True
        process = self._process
        if process is None:
            return None
        try:
            close_id = None
            if process.poll() is None:
                try:
                    close_id = self._enqueue("close_owned", {})
                except BossCdpError:
                    close_id = None
            end = time.monotonic() + 4.0
            while close_id is not None and time.monotonic() < end:
                try:
                    msg = self._responses.get(timeout=0.05)
                except queue.Empty:
                    if process.poll() is not None:
                        break
                    continue
                if msg.get("id") == close_id and isinstance(msg.get("result"), dict):
                    self.cleanup_receipt = msg["result"]
                    break
                if msg.get("transport_error") and process.poll() is not None:
                    break
            if process.poll() is None:
                try:
                    process.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if process.poll() is None:
                try:
                    process.kill()
                    process.wait(timeout=1.0)
                except Exception:
                    pass
            try:
                self._writes.put_nowait(None)
            except queue.Full:
                pass
            for thread in (self._reader, self._writer):
                if thread is not None:
                    thread.join(timeout=0.3)
            for stream in (process.stdin, process.stdout):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
            self._process = None
        return self.cleanup_receipt

    def list_targets(self) -> list[dict[str, Any]]:
        res = self._rpc("list_targets", {}, timeout_seconds=5.0)
        targets = res.get("targets")
        return list(targets) if isinstance(targets, list) else []

    def open_tab(self) -> str:
        res = self._rpc("open_tab", {}, timeout_seconds=6.0)
        tid = str(res["target_id"])
        self.active_target_id = tid
        self.current_url = "about:blank"
        return tid

    def attach_readonly(self, target_id: str) -> dict[str, Any]:
        res = self._rpc("attach_readonly", {"target_id": target_id}, timeout_seconds=6.0)
        self.active_target_id = str(res["target_id"])
        self.current_url = str(res.get("url") or "")
        return res

    def adopt_tab(
        self,
        target_id: str,
        *,
        own: bool = True,
        close_previous_owned: bool = False,
    ) -> dict[str, Any]:
        res = self._rpc(
            "adopt_tab",
            {
                "target_id": target_id,
                "own": own,
                "close_previous_owned": close_previous_owned,
            },
            timeout_seconds=6.0,
        )
        self.active_target_id = str(res["target_id"])
        self.current_url = str(res.get("url") or "")
        return res

    def switch_target(self, target_id: str) -> dict[str, Any]:
        res = self._rpc("switch_target", {"target_id": target_id}, timeout_seconds=5.0)
        self.active_target_id = str(res["target_id"])
        self.current_url = str(res.get("url") or "")
        return res

    def close_target(self, target_id: str) -> dict[str, Any]:
        return self._rpc("close_target", {"target_id": target_id}, timeout_seconds=5.0)

    def navigate(
        self,
        url: str,
        *,
        timeout_ms: int = 15000,
        target_id: str | None = None,
    ) -> str:
        params: dict[str, Any] = {"url": url, "timeout_ms": int(timeout_ms)}
        if target_id is not None:
            params["target_id"] = target_id
        res = self._rpc("navigate", params, timeout_seconds=max(2.0, timeout_ms / 1000.0 + 2.0))
        final_url = str(res.get("url") or url)
        if target_id is None or target_id == self.active_target_id:
            self.current_url = final_url
        return final_url

    def evaluate(
        self,
        script: str,
        args: list[Any] | None = None,
        *,
        timeout_ms: int = 10000,
        target_id: str | None = None,
    ) -> tuple[str, Any]:
        params: dict[str, Any] = {
            "script": script,
            "args": list(args) if args is not None else [],
            "timeout_ms": int(timeout_ms),
        }
        if target_id is not None:
            params["target_id"] = target_id
        res = self._rpc("evaluate", params, timeout_seconds=max(2.0, timeout_ms / 1000.0 + 2.0))
        url = str(res.get("url") or "")
        if url and (target_id is None or target_id == self.active_target_id):
            self.current_url = url
        return url, res.get("value")

    def click_at(self, x: float, y: float, *, target_id: str | None = None) -> None:
        params: dict[str, Any] = {"x": float(x), "y": float(y)}
        if target_id is not None:
            params["target_id"] = target_id
        self._rpc("click_at", params, timeout_seconds=5.0)

    def insert_text(self, text: str, *, target_id: str | None = None) -> None:
        params: dict[str, Any] = {"text": str(text)}
        if target_id is not None:
            params["target_id"] = target_id
        self._rpc("insert_text", params, timeout_seconds=6.0)

    def press_key(self, key: str, *, target_id: str | None = None) -> None:
        params: dict[str, Any] = {"key": str(key)}
        if target_id is not None:
            params["target_id"] = target_id
        self._rpc("press_key", params, timeout_seconds=5.0)

    def choose_file_via_click(
        self,
        x: float,
        y: float,
        files: list[str],
        *,
        timeout_ms: int = 3000,
        target_id: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "x": float(x),
            "y": float(y),
            "files": [str(f) for f in files],
            "timeout_ms": int(timeout_ms),
        }
        if target_id is not None:
            params["target_id"] = target_id
        return self._rpc(
            "choose_file_via_click",
            params,
            timeout_seconds=max(5.0, timeout_ms / 1000.0 + 4.0),
        )

    def set_file_input(
        self,
        selector: str,
        files: list[str],
        *,
        index: int | None = None,
        target_id: str | None = None,
    ) -> None:
        params: dict[str, Any] = {"selector": selector, "files": [str(f) for f in files]}
        if index is not None:
            params["index"] = int(index)
        if target_id is not None:
            params["target_id"] = target_id
        self._rpc("set_file_input", params, timeout_seconds=6.0)
