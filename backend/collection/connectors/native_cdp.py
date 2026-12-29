from __future__ import annotations

from collections import deque
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import random
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit

from backend.collection.connectors.boss import (
    DETAIL_EXTRACT_SCRIPT, EMPTY_SHELL_SCRIPT, LIST_END_SCRIPT, LIST_EXTRACT_SCRIPT, SAFETY_SCRIPT, SCROLL_LIST_SCRIPT,
    build_search_parameters, filter_verification_script, require_verified_filters, interruptible_wait,
)
from backend.collection.connectors.fixture import SafetySignal
from backend.collection.schemas import Card, Detail
from backend.runtime_paths import guarded_project_path


PROJECT_ROOT = Path(__file__).resolve().parents[3]
MAX_MESSAGE = 2 * 1024 * 1024
REQUEST_SAMPLE_LIMIT = 2000
IPC_TIMEOUT_BUFFER_SECONDS = 2.0
_SITE_DEFAULT_ORIGINS = {
    'boss': 'https://www.zhipin.com',
    'liepin': 'https://www.liepin.com',
    '51job': 'https://we.51job.com',
    'zhilian': 'https://www.zhaopin.com',
}
ERROR_CODES = frozenset({
    'LOOPBACK_CDP_REQUIRED', 'INVALID_WS_ADDRESS', 'CDP_ENDPOINT_STATUS', 'CDP_ENDPOINT_SIZE',
    'CDP_ENDPOINT_JSON', 'CDP_ENDPOINT_ERROR', 'CDP_ENDPOINT_TIMEOUT', 'CDP_WS_TIMEOUT',
    'CDP_DISCONNECTED', 'CDP_TIMEOUT', 'CDP_MESSAGE_SIZE', 'CDP_PROTOCOL_ERROR',
    'CONTEXT_DESTROYED', 'TARGET_CLOSED', 'SESSION_OWNERSHIP', 'TARGET_OWNERSHIP',
    'UNAUTHORIZED_NAVIGATION', 'NAVIGATION_FAILED', 'RUNTIME_EXCEPTION', 'CDP_POLICY_ERROR',
    'IPC_MESSAGE_SIZE', 'IPC_PROTOCOL_ERROR', 'NATIVE_RUNTIME_ERROR', 'COLLECTION_STOPPED',
})
SAFETY_CODES = frozenset({'captcha', 'verification_unconfirmed', 'login_required', 'rate_limit', 'account_abnormal', 'daily_limit'})
JS_ERROR_TYPES = frozenset({
    'Error', 'AggregateError', 'EvalError', 'RangeError', 'ReferenceError',
    'SuppressedError', 'SyntaxError', 'TypeError', 'URIError',
})
RUNTIME_CHECKS = {
    SAFETY_SCRIPT: 'safety',
    LIST_EXTRACT_SCRIPT: 'list_extract',
    LIST_END_SCRIPT: 'list_end',
    SCROLL_LIST_SCRIPT: 'list_scroll',
    DETAIL_EXTRACT_SCRIPT: 'detail_extract',
    EMPTY_SHELL_SCRIPT: 'empty_shell',
}


def _runtime_exception_diagnostic(script, metadata) -> dict:
    check = RUNTIME_CHECKS.get(script, 'unknown') if isinstance(script, str) else 'unknown'
    if isinstance(script, str) and script.startswith('() => { const expected='):
        check = 'filter_verification'
    if not isinstance(metadata, dict):
        metadata = {}
    kind = metadata.get('type')
    diagnostic = {'check': check, 'type': kind if isinstance(kind, str) and kind in JS_ERROR_TYPES else 'unknown'}
    for field in ('line', 'column'):
        position = metadata.get(field)
        if type(position) is int and 0 <= position < 2**53:
            diagnostic[field] = position
    return diagnostic


def _runtime_exception_action(script, metadata) -> str:
    diagnostic = _runtime_exception_diagnostic(script, metadata)
    return 'runtime_exception:' + json.dumps(diagnostic, separators=(',', ':'))


class ContextDestroyed(RuntimeError):
    pass


class CollectionStopped(RuntimeError):
    """Task was explicitly paused/stopped while an operation was in progress."""


class RecoverableCollectionInterruption(RuntimeError):
    """Recoverable interruption that allows the user to resume via continue."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


class DetailPageTimeoutError(RuntimeError):
    """Recoverable per-job timeout on the dedicated detail tab."""

    def __init__(self, reason: str = "detail_navigate_timeout"):
        self.reason = reason
        super().__init__(reason)


class DetailPageRuntimeError(RuntimeError):
    """Recoverable per-job JS runtime exception on the dedicated detail tab."""

    def __init__(self, reason: str = "detail_runtime_exception", diagnostic: dict | None = None):
        self.reason = reason
        self.diagnostic = dict(diagnostic or {})
        super().__init__(reason)


class JobUnavailableError(RuntimeError):
    """Non-terminal per-job unavailability (closed, not found, or home redirect)."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


class ConnectorTerminalError(RuntimeError):
    """Safe first RPC failure from a connector that can no longer be used."""

    def __init__(self, code: str, operation: str):
        self.code = code if code in ERROR_CODES | {'IPC_EOF', 'IPC_TIMEOUT'} else 'NATIVE_RUNTIME_ERROR'
        self.operation = operation if operation in {'init', 'evaluate', 'navigate', 'fill_search', 'close'} else 'rpc'
        self.occurred_at = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
        super().__init__(f'connector_terminal:{self.code}:{self.operation}:{self.occurred_at}')


def _endpoint(raw: str) -> str:
    try:
        value = urlsplit(raw)
        port = value.port
    except ValueError as exc:
        raise ValueError('LOOPBACK_CDP_REQUIRED') from exc
    if (value.scheme != 'http' or value.hostname not in {'127.0.0.1', 'localhost'} or not port
            or value.username is not None or value.password is not None or value.path not in {'', '/'}
            or value.query or value.fragment):
        raise ValueError('LOOPBACK_CDP_REQUIRED')
    return raw.rstrip('/')


NODE_ENV_ERROR_CODES = frozenset({
    'NODE_ENVIRONMENT_INVALID',
    'NODE_VERSION_UNSUPPORTED',
    'NODE_HASH_MISMATCH',
    'NODE_MANIFEST_INVALID',
})
MIN_SYSTEM_NODE_MAJOR = 22
_SYSTEM_NODE_PROBE_CACHE: dict[tuple[str, int, int], bool] = {}


def _clean_node_probe_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(('NODE_', 'NPM_', 'UV_'))}


def _system_node_candidates(project_root: Path = PROJECT_ROOT) -> list[Path]:
    """Return deduplicated candidate paths for a system-installed Node.js binary outside work/environment."""
    seen: set[str] = set()
    candidates: list[Path] = []
    managed_env_root: Path | None = None
    try:
        managed_env_root = (project_root / 'work' / 'environment').resolve()
    except OSError:
        managed_env_root = None

    def _add(raw: str | Path | None) -> None:
        if not raw:
            return
        text = str(raw).strip()
        if not text:
            return
        path = Path(text)
        try:
            if not path.is_file():
                return
            resolved = path.resolve()
        except OSError:
            return
        if managed_env_root is not None and resolved.is_relative_to(managed_env_root):
            return
        key = str(resolved).lower() if os.name == 'nt' else str(resolved)
        if key in seen:
            return
        seen.add(key)
        candidates.append(resolved)

    which_node = shutil.which('node')
    if which_node:
        _add(which_node)

    if sys.platform == 'darwin':
        _add(Path('/opt/homebrew/bin/node'))
        _add(Path('/usr/local/bin/node'))
        _add(Path.home() / '.volta' / 'bin' / 'node')
        _add(Path.home() / '.asdf' / 'shims' / 'node')
    elif os.name == 'nt':
        for env_key in ('ProgramFiles', 'PROGRAMFILES', 'ProgramFiles(x86)', 'PROGRAMFILES(X86)'):
            base = os.environ.get(env_key, '').strip()
            if base:
                _add(Path(base) / 'nodejs' / 'node.exe')
        local_app = os.environ.get('LOCALAPPDATA', '').strip()
        if local_app:
            _add(Path(local_app) / 'Programs' / 'nodejs' / 'node.exe')
        nvm_symlink = os.environ.get('NVM_SYMLINK', '').strip()
        if nvm_symlink:
            _add(Path(nvm_symlink) / 'node.exe')
        _add(Path(r'C:\Program Files\nodejs\node.exe'))
        _add(Path(r'C:\Program Files (x86)\nodejs\node.exe'))

    return candidates


def _verify_system_node_binary(binary: Path) -> bool:
    """Verify that a system Node.js binary is >= v22 and provides native global WebSocket."""
    try:
        resolved = binary.resolve()
        stat = resolved.stat()
    except OSError:
        return False
    cache_key = (str(resolved).lower() if os.name == 'nt' else str(resolved), stat.st_mtime_ns, stat.st_size)
    cached = _SYSTEM_NODE_PROBE_CACHE.get(cache_key)
    if cached is not None:
        return cached
    ok = False
    try:
        proc = subprocess.run(
            [
                str(resolved),
                '-e',
                "process.stdout.write(JSON.stringify({v:process.versions.node,ws:typeof globalThis.WebSocket==='function'}))",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=_clean_node_probe_env(),
            timeout=5.0,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            info = json.loads(proc.stdout.decode('utf-8', errors='strict'))
            if isinstance(info, dict) and info.get('ws') is True and isinstance(info.get('v'), str):
                match = re.match(r'^(\d+)\.', info['v'].strip())
                if match and int(match.group(1)) >= MIN_SYSTEM_NODE_MAJOR:
                    ok = True
    except (OSError, subprocess.SubprocessError, ValueError, UnicodeError):
        ok = False
    _SYSTEM_NODE_PROBE_CACHE[cache_key] = ok
    return ok


def _portable_playwright_node_candidates(project_root: Path = PROJECT_ROOT) -> list[Path]:
    """Return deduplicated candidate paths for Node.js bundled inside the project's portable Python runtime."""
    seen: set[str] = set()
    candidates: list[Path] = []
    try:
        resolved_project = project_root.resolve()
    except OSError:
        return candidates
    managed_env_root: Path | None = None
    try:
        managed_env_root = (resolved_project / 'work' / 'environment').resolve()
    except OSError:
        managed_env_root = None

    def _add(candidate: Path | None) -> None:
        if candidate is None:
            return
        try:
            if not candidate.is_file():
                return
            resolved = candidate.resolve()
        except OSError:
            return
        if not resolved.is_relative_to(resolved_project):
            return
        if managed_env_root is not None and resolved.is_relative_to(managed_env_root):
            return
        key = str(resolved).lower() if os.name == 'nt' else str(resolved)
        if key in seen:
            return
        seen.add(key)
        candidates.append(resolved)

    node_name = 'node.exe' if os.name == 'nt' else 'node'
    try:
        _add(guarded_project_path(project_root, f'runtime/py/Lib/site-packages/playwright/driver/{node_name}'))
    except ValueError:
        pass
    try:
        exe_parent = Path(sys.executable).resolve().parent
        _add(exe_parent / 'Lib' / 'site-packages' / 'playwright' / 'driver' / node_name)
    except OSError:
        pass

    return candidates


def _discover_system_node(project_root: Path = PROJECT_ROOT) -> Path:
    """Locate a compatible system Node.js (>= 22 with native WebSocket), or fall back to portable Playwright Node."""
    seen: set[str] = set()
    candidates: list[Path] = []
    for candidate in (*_system_node_candidates(project_root), *_portable_playwright_node_candidates(project_root)):
        key = str(candidate).lower() if os.name == 'nt' else str(candidate)
        if key in seen:
            continue
        seen.add(key)
        candidates.append(candidate)
    if not candidates:
        raise ValueError('NODE_ENVIRONMENT_INVALID')
    for candidate in candidates:
        if _verify_system_node_binary(candidate):
            return candidate
    raise ValueError('NODE_VERSION_UNSUPPORTED')


def verified_node(project_root: Path = PROJECT_ROOT, manifest_path: Path | None = None) -> Path:
    """Prefer verified managed project Node; fail closed on tampering; fall back to system Node 22+ only when managed binary is absent."""
    manifest = guarded_project_path(project_root, manifest_path or 'config/environment-manifest.json')
    if not manifest.is_file():
        return _discover_system_node(project_root)
    try:
        entry = json.loads(manifest.read_text(encoding='utf-8'))['node']
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError('NODE_ENVIRONMENT_INVALID') from exc
    if (
        not isinstance(entry, dict)
        or entry.get('version') != '24.21.0'
        or not isinstance(entry.get('path'), str)
        or not isinstance(entry.get('executable_sha256'), str)
        or not re.fullmatch(r'[a-f0-9]{64}', entry['executable_sha256'])
    ):
        raise ValueError('NODE_MANIFEST_INVALID')
    binary = guarded_project_path(project_root, entry['path'])
    if not binary.exists():
        return _discover_system_node(project_root)
    try:
        with binary.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    except OSError as exc:
        raise ValueError('NODE_ENVIRONMENT_INVALID') from exc
    if digest != entry['executable_sha256']:
        raise ValueError('NODE_HASH_MISMATCH')
    return binary


def close_preserved_target(cdp_url: str, target_id: str, *, _test_origin: str | None = None) -> bool:
    """Best-effort cleanup for a previously preserved collection list tab."""
    if not isinstance(target_id, str) or not target_id.strip():
        return False
    try:
        clean_cdp = _endpoint(cdp_url)
        clean_origin = _endpoint(_test_origin) if _test_origin else None
        binary = verified_node()
        runtime = guarded_project_path(PROJECT_ROOT, Path(__file__).with_name('native_cdp_runtime.mjs'))
    except Exception:
        return False
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('NODE_', 'NPM_', 'UV_'))}
    payload = (
        json.dumps(
            {
                'id': 1,
                'op': 'close_target',
                'params': {'cdp_url': clean_cdp, 'target_id': target_id.strip(), 'test_origin': clean_origin},
            },
            ensure_ascii=False,
        )
        + '\n'
    ).encode('utf-8')
    process = None
    try:
        process = subprocess.Popen(
            [str(binary), str(runtime)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=PROJECT_ROOT,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        stdout_data, _ = process.communicate(input=payload, timeout=4.5)
        for raw_line in stdout_data.splitlines():
            try:
                parsed = json.loads(raw_line)
            except (ValueError, UnicodeError):
                continue
            if isinstance(parsed, dict) and parsed.get('id') == 1:
                if 'error' in parsed:
                    return False
                if isinstance(parsed.get('result'), dict):
                    return bool(parsed['result'].get('closed'))
        return False
    except Exception:
        if process is not None and process.poll() is None:
            try:
                process.kill()
                process.wait(timeout=1)
            except Exception:
                pass
        return False


class NativeChromeConnector:
    """Python owns one verified Node child; Node owns only its collection tab."""

    paces_requests = True

    def __init__(self, cdp_url: str, *, delay_multiplier: float = 1.5, stopped=None,
                 _test_origin: str | None = None, reuse_target_id: str | None = None,
                 initial_list_search: str | None = None, initial_list_parameters: dict[str, str | int] | None = None,
                 initial_loaded_ids: set[str] | None = None, risk_confirm_delay: float = 0.35,
                 site_profile: str = 'boss', background: bool | None = None):
        if site_profile not in _SITE_DEFAULT_ORIGINS:
            raise ValueError('UNSUPPORTED_SITE_PROFILE')
        self._site_profile = site_profile
        self._background = background
        self.cdp_url = _endpoint(cdp_url)
        default_origin = _SITE_DEFAULT_ORIGINS[site_profile]
        self._origin = _endpoint(_test_origin) if _test_origin else default_origin
        self._test_origin = _test_origin
        if not math.isfinite(delay_multiplier) or not 1 <= delay_multiplier <= 5:
            raise ValueError('INVALID_DELAY_MULTIPLIER')
        self._delay_multiplier = delay_multiplier
        self._risk_confirm_delay = max(0.0, float(risk_confirm_delay))
        self._list_timeout = max(30.0, 20 * delay_multiplier)
        self._detail_timeout = max(30.0, 22 * delay_multiplier)
        self._reuse_target_id = reuse_target_id.strip() if isinstance(reuse_target_id, str) and reuse_target_id.strip() else None
        self._initial_list_search = initial_list_search
        self._initial_list_parameters = dict(initial_list_parameters) if initial_list_parameters else None
        self._initial_loaded_ids = set(initial_loaded_ids or ())
        self.reused_list_tab = False
        self.preserve_list_tab = False
        self.actions: list[str] = []
        self._requests: deque[str] = deque(maxlen=REQUEST_SAMPLE_LIMIT)
        self._blocked_requests: deque[str] = deque(maxlen=REQUEST_SAMPLE_LIMIT)
        self._request_count = 0
        self._blocked_request_count = 0
        self._detail_requests: list[str] = []
        self._detail_blocked_requests: list[str] = []
        self._detail_request_count = 0
        self._detail_blocked_request_count = 0
        self._process = None
        self._responses: queue.Queue = queue.Queue(maxsize=128)
        self._writes: queue.Queue = queue.Queue(maxsize=4)
        self._reader = self._writer = None
        self._serial = 0
        self._stopped = stopped or (lambda: False)
        self._context_retry_used = False
        self._soft_safety_probe = False
        self._closed = False
        self._diagnostic_error = None
        self._owned_target_id = None
        self._owned_detail_target_id = None
        self.detail_tab_creations = 0
        self.cleanup_receipt = None
        self.cleanup_error = None
        self.terminal_error: ConnectorTerminalError | None = None
        self.last_runtime_exception: dict | None = None
        self.last_navigation_diagnostic: dict | None = None
        self.diagnostics: list[dict] = []
        self.first_signal: dict | None = None
        self._phase = 'list'
        self._detail_worker = None
        self._list_search = None
        self._list_parameters: dict[str, str | int] | None = None
        self._loaded_ids: set[str] = set()
        self.list_state = "not_started"

    @staticmethod
    def _reused_url_matches(current_url: str, expected_params: dict[str, str | int] | None) -> bool:
        if not current_url or not expected_params:
            return False
        parsed = urlsplit(current_url)
        if parsed.path not in {'/web/geek/job', '/web/geek/jobs'}:
            return False
        actual = dict(parse_qsl(parsed.query, keep_blank_values=True))
        return all(actual.get(str(k)) == str(v) for k, v in expected_params.items())

    @property
    def can_preserve_list_tab(self) -> bool:
        return bool(
            self._site_profile == 'boss'
            and not self._closed
            and self.terminal_error is None
            and self.first_signal is None
            and self.cleanup_error is None
            and self._owned_target_id
            and self._list_search is not None
            and self.list_state != 'empty_shell'
        )

    def preserved_tab_snapshot(self) -> dict | None:
        if not self.can_preserve_list_tab:
            return None
        return {
            'cdp_url': self.cdp_url,
            'target_id': self._owned_target_id,
            'list_search': self._list_search,
            'list_parameters': dict(self._list_parameters) if self._list_parameters else None,
            'loaded_ids': set(self._loaded_ids),
            '_test_origin': self._test_origin,
        }

    @property
    def requests(self) -> list[str]:
        return list(self._requests) + self._detail_requests

    @property
    def blocked_requests(self) -> list[str]:
        return list(self._blocked_requests) + self._detail_blocked_requests

    @property
    def request_count(self) -> int:
        return self._request_count + self._detail_request_count

    @property
    def blocked_request_count(self) -> int:
        return self._blocked_request_count + self._detail_blocked_request_count

    def __enter__(self):
        if self._stopped():
            raise CollectionStopped('COLLECTION_STOPPED')
        binary = verified_node()
        runtime = guarded_project_path(PROJECT_ROOT, Path(__file__).with_name('native_cdp_runtime.mjs'))
        # Node injection knobs must not affect the controlled runtime.
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('NODE_', 'NPM_', 'UV_'))}
        if self._stopped():
            raise CollectionStopped('COLLECTION_STOPPED')
        self._process = subprocess.Popen(
            [str(binary), str(runtime)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, env=env, cwd=PROJECT_ROOT,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), bufsize=0,
        )
        process = self._process

        def deliver(value):
            if value.get('event') == 'diagnostic':
                if value.get('source') == 'first_signal' and self.first_signal is None:
                    self.first_signal = {key: value.get(key) for key in ('code', 'occurred_at', 'phase', 'evidence_category', 'frame_kind', 'frame_id', 'parent_frame_id', 'url')}
                    self.actions.append('first_signal:' + json.dumps(self.first_signal, ensure_ascii=False, separators=(',', ':')))
                if value.get('source') == 'navigation_diagnostic' and isinstance(value.get('navigation_diagnostic'), dict):
                    self.last_navigation_diagnostic = dict(value['navigation_diagnostic'])
                    self.actions.append('navigation_diagnostic:' + json.dumps(self.last_navigation_diagnostic, ensure_ascii=False, separators=(',', ':')))
                if len(self.diagnostics) < 128:
                    self.diagnostics.append(value)
                return
            if value.get('event') in {'request', 'blocked'}:
                try:
                    self._event(value)
                except RuntimeError:
                    self._diagnostic_error = 'IPC_MESSAGE_SIZE'
                return
            if value.get('event') == 'owned':
                if not isinstance(value.get('target_id'), str) or not value['target_id'] or self._owned_target_id not in {None, value['target_id']}:
                    self._diagnostic_error = 'IPC_PROTOCOL_ERROR'
                else:
                    self._owned_target_id = value['target_id']
                return
            if value.get('event') == 'owned_detail':
                if not isinstance(value.get('target_id'), str) or not value['target_id'] or self._owned_detail_target_id not in {None, value['target_id']}:
                    self._diagnostic_error = 'IPC_PROTOCOL_ERROR'
                else:
                    self._owned_detail_target_id = value['target_id']
                    self.detail_tab_creations += 1
                return
            try:
                self._responses.put(value, timeout=.1)
            except queue.Full:
                self._diagnostic_error = 'IPC_PROTOCOL_ERROR'

        def read():
            try:
                while True:
                    line = process.stdout.readline(MAX_MESSAGE + 1)
                    if not line:
                        deliver({'transport_error': 'IPC_EOF'})
                        return
                    if len(line) > MAX_MESSAGE or not line.endswith(b'\n'):
                        deliver({'transport_error': 'IPC_MESSAGE_SIZE'})
                        return
                    try:
                        value = json.loads(line)
                    except (ValueError, UnicodeError):
                        deliver({'transport_error': 'IPC_PROTOCOL_ERROR'})
                        return
                    if not isinstance(value, dict):
                        deliver({'transport_error': 'IPC_PROTOCOL_ERROR'})
                        return
                    deliver(value)
            except OSError:
                deliver({'transport_error': 'IPC_EOF'})

        def write():
            try:
                while True:
                    value = self._writes.get()
                    if value is None:
                        return
                    remaining = memoryview(value)
                    while remaining:
                        written = process.stdin.write(remaining)
                        if not written:
                            raise OSError('IPC_EOF')
                        remaining = remaining[written:]
                    process.stdin.flush()
            except (OSError, ValueError):
                deliver({'transport_error': 'IPC_EOF'})

        self._reader = threading.Thread(target=read, daemon=True)
        self._writer = threading.Thread(target=write, daemon=True)
        self._reader.start()
        self._writer.start()
        try:
            init_params = {'cdp_url': self.cdp_url, 'test_origin': self._test_origin}
            if self._site_profile != 'boss':
                init_params['site_profile'] = self._site_profile
            if self._background is not None:
                init_params['background'] = bool(self._background)
            if self._reuse_target_id:
                init_params['reuse_target_id'] = self._reuse_target_id
            init_result = self._rpc('init', init_params, time.monotonic() + 15)
            if isinstance(init_result, dict) and init_result.get('reused') is True:
                current_url = str(init_result.get('current_url') or '')
                if self._reused_url_matches(current_url, self._initial_list_parameters):
                    self.reused_list_tab = True
                    self._list_search = self._initial_list_search
                    self._list_parameters = dict(self._initial_list_parameters) if self._initial_list_parameters else None
                    self._loaded_ids = set(self._initial_loaded_ids)
                    self.actions.append('list_tab_reused')
            self.actions.extend(['cdp_connected', f'budgets:list={self._list_timeout:g},detail={self._detail_timeout:g},delay={self._delay_multiplier:g}'])
            return self
        except BaseException as exc:
            self.__exit__(type(exc), exc, exc.__traceback__)
            raise

    def _send(self, op, params):
        self._serial += 1
        line = (json.dumps({'id': self._serial, 'op': op, 'params': params}, ensure_ascii=False) + '\n').encode('utf-8')
        if len(line) > MAX_MESSAGE:
            raise RuntimeError('IPC_MESSAGE_SIZE')
        try:
            self._writes.put_nowait(line)
        except queue.Full as exc:
            raise RuntimeError('IPC_PROTOCOL_ERROR') from exc
        return self._serial

    def _event(self, value):
        if value.get('event') in {'request', 'blocked'} and isinstance(value.get('url'), str):
            if len(value['url']) > 4096:
                raise RuntimeError('IPC_MESSAGE_SIZE')
            if value['event'] == 'request':
                self._requests.append(value['url'])
                self._request_count += 1
            else:
                self._blocked_requests.append(value['url'])
                self._blocked_request_count += 1
            return True
        return False

    def _rpc(self, op, params, deadline):
        try:
            return self._exchange(op, params, deadline)
        except (ContextDestroyed, JobUnavailableError, DetailPageTimeoutError):
            raise
        except CollectionStopped as exc:
            try:
                self.__exit__(type(exc), exc, exc.__traceback__)
            except Exception:
                exc.add_note('CDP_CLEANUP_UNCONFIRMED')
            raise
        except BaseException as exc:
            failure = exc
            if isinstance(exc, Exception) and not isinstance(exc, SafetySignal):
                if self.terminal_error is None:
                    self.terminal_error = ConnectorTerminalError(str(exc), op)
                failure = self.terminal_error
                if self.first_signal is None:
                    self.first_signal = {
                        'code': failure.code, 'occurred_at': failure.occurred_at,
                        'phase': self._phase, 'operation': failure.operation,
                        'evidence_category': 'transport', 'frame_kind': 'unknown',
                        'frame_id': 'unknown', 'parent_frame_id': 'unknown', 'url': 'unknown',
                    }
                    self.actions.append('first_signal:' + json.dumps(self.first_signal, ensure_ascii=False, separators=(',', ':')))
            try:
                self.__exit__(type(failure), failure, failure.__traceback__)
            except Exception:
                # Cleanup cannot replace the first business/safety failure.
                failure.add_note('CDP_CLEANUP_UNCONFIRMED')
            if failure is exc:
                raise
            raise failure from None

    def _exchange(self, op, params, deadline):
        self.check_terminal()
        if self._closed:
            raise RuntimeError('CDP_DISCONNECTED')
        if self._stopped():
            raise CollectionStopped('COLLECTION_STOPPED')
        request_id = self._send(op, params)
        ipc_deadline = deadline
        if isinstance(params, dict):
            raw_timeout_ms = params.get('timeout_ms')
            if isinstance(raw_timeout_ms, (int, float)) and not isinstance(raw_timeout_ms, bool) and raw_timeout_ms > 0:
                ipc_deadline = max(deadline, time.monotonic() + (float(raw_timeout_ms) / 1000.0) + IPC_TIMEOUT_BUFFER_SECONDS)
        while True:
            if self._stopped():
                raise CollectionStopped('COLLECTION_STOPPED')
            if self._diagnostic_error:
                raise RuntimeError(self._diagnostic_error)
            remaining = ipc_deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('IPC_TIMEOUT')
            try:
                value = self._responses.get(timeout=min(.05, remaining))
            except queue.Empty:
                if self._process.poll() is not None:
                    raise RuntimeError('IPC_EOF')
                continue
            if value.get('transport_error'):
                raise RuntimeError(value['transport_error'])
            if value.get('id') != request_id:
                raise RuntimeError('IPC_PROTOCOL_ERROR')
            if 'error' in value:
                code = value['error']
                if isinstance(value.get('navigation_diagnostic'), dict):
                    self.last_navigation_diagnostic = dict(value['navigation_diagnostic'])
                if isinstance(code, str) and code.startswith('SAFETY:') and code[7:] in SAFETY_CODES:
                    raise SafetySignal(code[7:])
                if code == 'DETAIL_REDIRECT_HOME':
                    raise JobUnavailableError('detail_redirect_home')
                if code == 'DETAIL_LOGIN_WALL':
                    raise JobUnavailableError('liepin_login_wall')
                if code == 'DETAIL_OUTSIDE_ALLOWLIST':
                    raise JobUnavailableError('page_outside_allowlist')
                if code == 'DETAIL_TIMEOUT':
                    raise DetailPageTimeoutError('detail_navigate_timeout')
                # This one known read race is handled by _read using its original
                # navigation deadline; keep the connection alive for that retry.
                if code == 'CONTEXT_DESTROYED':
                    raise ContextDestroyed('CONTEXT_DESTROYED')
                if op == 'evaluate' and code == 'RUNTIME_EXCEPTION':
                    diagnostic = _runtime_exception_diagnostic(params.get('script'), value.get('runtime_exception'))
                    self.last_runtime_exception = diagnostic
                    self.actions.append('runtime_exception:' + json.dumps(diagnostic, separators=(',', ':')))
                raise RuntimeError(code if isinstance(code, str) and code in ERROR_CODES else 'IPC_PROTOCOL_ERROR')
            if 'result' not in value:
                raise RuntimeError('IPC_PROTOCOL_ERROR')
            return value['result']

    def check_terminal(self):
        """No RPC: reject new reservations after an already delivered signal."""
        if self._detail_worker is not None:
            self._detail_worker.check_terminal()
        if self.terminal_error is not None:
            raise self.terminal_error
        if self.first_signal is not None:
            code = self.first_signal.get('code', '')
            if code.startswith('SAFETY:') and code[7:] in SAFETY_CODES:
                raise SafetySignal(code[7:])
            self.terminal_error = ConnectorTerminalError(code, 'evaluate')
            raise self.terminal_error

    def __exit__(self, exc_type=None, exc=None, traceback=None):
        detail_failure = None
        if self._detail_worker is not None:
            worker, self._detail_worker = self._detail_worker, None
            worker.preserve_list_tab = False
            try:
                worker.__exit__(exc_type, exc, traceback)
            except BaseException as failure:
                detail_failure = failure
            finally:
                self.actions.extend('detail_worker:' + action for action in worker.actions)
                if self.first_signal is None:
                    self.first_signal = getattr(worker, 'first_signal', None)
                # The list reader can still receive events during its own close.
                # Keep the detail samples separate from that reader's windows.
                self._detail_requests.extend(worker.requests)
                self._detail_blocked_requests.extend(worker.blocked_requests)
                self._detail_request_count += worker.request_count
                self._detail_blocked_request_count += worker.blocked_request_count
                if len(self._detail_requests) > REQUEST_SAMPLE_LIMIT:
                    self._detail_requests = self._detail_requests[-REQUEST_SAMPLE_LIMIT:]
                if len(self._detail_blocked_requests) > REQUEST_SAMPLE_LIMIT:
                    self._detail_blocked_requests = self._detail_blocked_requests[-REQUEST_SAMPLE_LIMIT:]
                if worker.cleanup_error:
                    self.cleanup_error = worker.cleanup_error
        if self._closed:
            # A detail error can be caught by the per-item business loop after
            # _rpc already shut down this child. The final context exit must
            # still enforce the persistent cleanup failure before completion.
            if self.cleanup_error:
                if exc is not None:
                    if self.cleanup_error not in getattr(exc, '__notes__', []):
                        exc.add_note(self.cleanup_error)
                else:
                    raise RuntimeError(self.cleanup_error)
            return
        self._closed = True
        process = self._process
        if process is None:
            return
        keep_target = bool(
            self.preserve_list_tab
            and self.terminal_error is None
            and self.first_signal is None
            and self.cleanup_error is None
            and self._owned_target_id
            and not isinstance(exc, SafetySignal)
        )
        close_id = None
        try:
            if process.poll() is None:
                try:
                    close_id = self._send('close', {'keep_target': True} if keep_target else {})
                except RuntimeError:
                    pass
            end = time.monotonic() + 7
            while time.monotonic() < end:
                try:
                    value = self._responses.get(timeout=.05)
                except queue.Empty:
                    if process.poll() is not None and (not self._reader or not self._reader.is_alive()):
                        break
                    continue
                # Shutdown deliberately drains ordinary response/diagnostic errors.
                # Only the exact close response (or an unsolicited EOF finish when
                # no close command could be delivered) can confirm cleanup.
                if ((close_id is not None and value.get('id') == close_id)
                        or (value.get('event') == 'closed' and 'id' not in value)):
                    receipt = value.get('result')
                    if isinstance(receipt, dict):
                        self.cleanup_receipt = receipt
                if process.poll() is not None and self._responses.empty() and not self._reader.is_alive():
                    break
            receipt = self.cleanup_receipt
            expected_target_state = 'preserved' if keep_target else 'absent'
            valid = (isinstance(receipt, dict) and receipt.get('owned_closed') is True
                     and receipt.get('transport_closed') is True
                     and ((receipt.get('state') == 'not_created' and receipt.get('target_id') is None and self._owned_target_id is None and not keep_target)
                          or (receipt.get('state') == expected_target_state and isinstance(receipt.get('target_id'), str)
                              and receipt['target_id'] == self._owned_target_id)))
            if not valid or process.poll() != 0:
                self.cleanup_error = 'CDP_CLEANUP_UNCONFIRMED'
            if keep_target and valid:
                self.actions.append('owned_preserved:true')
            else:
                self.actions.append('owned_closed:true' if valid else 'owned_closed:unconfirmed')
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=1)
            try:
                self._writes.put_nowait(None)
            except queue.Full:
                pass
            for thread in (self._reader, self._writer):
                if thread:
                    thread.join(timeout=.2)
            for stream in (process.stdin, process.stdout):
                if stream:
                    stream.close()
        if self.cleanup_error:
            if exc is not None:
                exc.add_note(self.cleanup_error)
            else:
                raise RuntimeError(self.cleanup_error)
        if detail_failure is not None:
            raise detail_failure

    def _read_tab(
        self,
        script,
        deadline,
        *,
        tab: str = 'list',
        expected_job_id: str = '',
        retry: bool = True,
        timeout_ms: int | None = None,
        await_promise: bool | None = None,
        soft_safety_return: bool = False,
    ):
        if self._stopped():
            raise CollectionStopped('COLLECTION_STOPPED')
        if time.monotonic() >= deadline:
            raise TimeoutError('BOSS_PAGE_TIMEOUT')
        effective_timeout_ms = (
            max(1, int(timeout_ms))
            if timeout_ms is not None
            else max(1, int((deadline - time.monotonic()) * 1000))
        )
        params: dict = {
            'script': script,
            'phase': self._phase,
            'timeout_ms': effective_timeout_ms,
        }
        if tab != 'list':
            params['tab'] = tab
        if expected_job_id:
            params['expected_job_id'] = expected_job_id
        if await_promise is not None:
            params['await_promise'] = bool(await_promise)
        if soft_safety_return or self._soft_safety_probe:
            params['soft_safety_return'] = True
        try:
            return self._rpc('evaluate', params, deadline)
        except ContextDestroyed as exc:
            if not retry or self._context_retry_used:
                raise
            self._context_retry_used = True
            if interruptible_wait(min(.05, max(0, deadline - time.monotonic())), self._stopped):
                raise CollectionStopped('COLLECTION_STOPPED') from exc
            return self._read_tab(
                script,
                deadline,
                tab=tab,
                expected_job_id=expected_job_id,
                retry=False,
                timeout_ms=timeout_ms,
                await_promise=await_promise,
                soft_safety_return=soft_safety_return,
            )

    def _navigate_tab(
        self,
        url: str,
        deadline: float,
        *,
        tab: str = 'list',
        expected_job_id: str = '',
        background: bool | None = None,
    ):
        self._context_retry_used = False
        params: dict = {
            'url': url,
            'phase': self._phase,
            'timeout_ms': max(1, int((deadline - time.monotonic()) * 1000)),
        }
        if tab != 'list':
            params['tab'] = tab
        if expected_job_id:
            params['expected_job_id'] = expected_job_id
        if background is not None:
            params['background'] = bool(background)
        return self._rpc('navigate', params, deadline)

    def _fill_search_tab(
        self,
        *,
        input_selector: str,
        button_selector: str,
        keyword: str,
        deadline: float,
        tab: str = 'list',
        use_cdp_fallback: bool = True,
    ):
        if self._stopped():
            raise CollectionStopped('COLLECTION_STOPPED')
        if time.monotonic() >= deadline:
            raise TimeoutError('BOSS_PAGE_TIMEOUT')
        params: dict = {
            'input_selector': input_selector,
            'button_selector': button_selector,
            'keyword': keyword,
            'phase': self._phase,
            'timeout_ms': max(1, int((deadline - time.monotonic()) * 1000)),
            'use_cdp_fallback': bool(use_cdp_fallback),
        }
        if tab != 'list':
            params['tab'] = tab
        return self._rpc('fill_search', params, deadline)

    def _read(self, script, deadline, *, retry=True, soft_safety_return: bool = False):
        if self._stopped():
            raise CollectionStopped('COLLECTION_STOPPED')
        if time.monotonic() >= deadline:
            raise TimeoutError('BOSS_PAGE_TIMEOUT')
        params: dict = {'script': script, 'phase': self._phase, 'timeout_ms': max(1, int((deadline - time.monotonic()) * 1000))}
        if soft_safety_return or self._soft_safety_probe:
            params['soft_safety_return'] = True
        try:
            return self._rpc('evaluate', params, deadline)
        except RuntimeError as exc:
            if str(exc) != 'CONTEXT_DESTROYED' or not retry or self._context_retry_used:
                raise
            self._context_retry_used = True
            # Only this known read race, using the navigation's original budget.
            if interruptible_wait(min(.05, max(0, deadline - time.monotonic())), self._stopped):
                raise CollectionStopped('COLLECTION_STOPPED') from exc
            return self._read(script, deadline, retry=False, soft_safety_return=soft_safety_return)

    def _safety(self, deadline):
        if self._risk_confirm_delay > 0:
            self._soft_safety_probe = True
            try:
                signal = self._read(SAFETY_SCRIPT, deadline)
            finally:
                self._soft_safety_probe = False
        else:
            signal = self._read(SAFETY_SCRIPT, deadline)
        if signal and signal not in SAFETY_CODES:
            raise RuntimeError('IPC_PROTOCOL_ERROR')
        if not signal:
            self.actions.append("safety:clear")
            return
        if self._risk_confirm_delay > 0:
            wait_seconds = min(self._risk_confirm_delay, max(0.0, deadline - time.monotonic()))
            if wait_seconds > 0:
                if interruptible_wait(wait_seconds, self._stopped):
                    raise CollectionStopped('COLLECTION_STOPPED')
            confirm_deadline = max(deadline, time.monotonic() + 1.0)
            confirmed = self._read(SAFETY_SCRIPT, confirm_deadline)
            if confirmed and confirmed not in SAFETY_CODES:
                raise RuntimeError('IPC_PROTOCOL_ERROR')
            if not confirmed:
                self.actions.append(f"safety_transient_cleared:{signal}")
                return
            signal = confirmed
        self.actions.append(f"safety:{signal}")
        raise SafetySignal(signal)

    def _pause(self, seconds, deadline):
        end = min(time.monotonic() + seconds, deadline)
        while time.monotonic() < end:
            self._safety(deadline)
            if interruptible_wait(min(.2, max(0, end - time.monotonic())), self._stopped):
                raise CollectionStopped('COLLECTION_STOPPED')
        self._safety(deadline)

    def _throttle(self, deadline, minimum=2.0, maximum=5.0):
        seconds = random.uniform(minimum, maximum) * self._delay_multiplier
        self.actions.append(f'throttle:{seconds:.3f}')
        self._pause(seconds, deadline)

    def _navigate(self, url, deadline):
        self._context_retry_used = False
        self._safety(deadline)
        self._rpc('navigate', {'url': url, 'phase': self._phase, 'timeout_ms': max(1, int((deadline - time.monotonic()) * 1000))}, deadline)

    def list_batch(self, batch_number: int, search: dict) -> list[Card]:
        parameters = build_search_parameters(search, batch_number)
        signature = json.dumps(parameters, sort_keys=True)
        self._phase = 'list'
        throttle_deadline = time.monotonic() + (5.0 * self._delay_multiplier) + 8.0
        self._throttle(throttle_deadline)
        deadline = time.monotonic() + self._list_timeout
        initial = self._list_search != signature
        if initial:
            self._navigate(f'{self._origin}/web/geek/job?{urlencode(parameters)}', deadline)
            self.actions.append('list_navigate:initial')
            self._list_search = signature
            self._list_parameters = dict(parameters)
            self._loaded_ids.clear()
        else:
            self._safety(deadline)
            self._read(SCROLL_LIST_SCRIPT, deadline, retry=False)
            self.actions.append(f'list_advance:{batch_number}')
        verified = False
        last_verification = None
        while time.monotonic() < deadline - .3:
            self._safety(deadline)
            last_verification = self._read(filter_verification_script(search), deadline)
            if not isinstance(last_verification, dict) or not last_verification.get('verified'):
                if isinstance(last_verification, dict) and last_verification.get('mismatch'):
                    require_verified_filters(last_verification)
                self._pause(.2, deadline)
                continue
            verified = True
            raw = self._read(LIST_EXTRACT_SCRIPT, deadline)
            ended = self._read(LIST_END_SCRIPT, deadline)
            if raw:
                cards = [Card.model_validate(item) for item in raw]
                if any(not c.title or not re.fullmatch(r'[A-Za-z0-9_-]+', c.stable_job_id)
                       or c.url != f'/job_detail/{c.stable_job_id}.html' for c in cards):
                    raise ValueError('BOSS_LIST_PARSE_FAILED')
                new = {card.stable_job_id: card for card in cards if card.stable_job_id not in self._loaded_ids}
                if new:
                    self._loaded_ids.update(new)
                    self.list_state = 'confirmed_end' if ended else 'advanced'
                    self.actions.append(f'list_extract_new:{len(new)}')
                    return list(new.values())
            if ended:
                self.list_state = 'confirmed_end'
                self.actions.append('list_end:explicit')
                return []
            self._pause(.2, deadline)
        shell_deadline = max(deadline, time.monotonic() + 1.0)
        if self._read(EMPTY_SHELL_SCRIPT, shell_deadline) is True:
            self.list_state = 'empty_shell'
            self.actions.append('list_empty_shell:detected')
            return []
        if not verified:
            require_verified_filters(last_verification)
        self.list_state = 'no_progress'
        self.actions.append('list_no_progress:end_unknown')
        return []

    def _recycle_detail_worker(self) -> None:
        worker, self._detail_worker = self._detail_worker, None
        if worker is None:
            return
        worker.preserve_list_tab = False
        try:
            worker.__exit__()
        except Exception:
            pass
        finally:
            self.actions.extend('detail_worker:' + action for action in worker.actions)
            worker_signal = getattr(worker, 'first_signal', None)
            if isinstance(worker_signal, dict) and str(worker_signal.get('code', '')).startswith('SAFETY:'):
                if self.first_signal is None:
                    self.first_signal = worker_signal
            if worker.cleanup_error and self.cleanup_error is None:
                self.cleanup_error = worker.cleanup_error
            self._detail_requests.extend(worker.requests)
            self._detail_blocked_requests.extend(worker.blocked_requests)
            self._detail_request_count += worker.request_count
            self._detail_blocked_request_count += worker.blocked_request_count
            if len(self._detail_requests) > REQUEST_SAMPLE_LIMIT:
                self._detail_requests = self._detail_requests[-REQUEST_SAMPLE_LIMIT:]
            if len(self._detail_blocked_requests) > REQUEST_SAMPLE_LIMIT:
                self._detail_blocked_requests = self._detail_blocked_requests[-REQUEST_SAMPLE_LIMIT:]

    def _raise_if_recycled_safety_or_cleanup_failed(self) -> None:
        if isinstance(self.first_signal, dict):
            code = str(self.first_signal.get('code', ''))
            if code.startswith('SAFETY:') and code[7:] in SAFETY_CODES:
                raise SafetySignal(code[7:])
        if self.cleanup_error:
            failure = ConnectorTerminalError('NATIVE_RUNTIME_ERROR', 'close')
            failure.add_note(self.cleanup_error)
            self.terminal_error = failure
            raise failure

    def detail(self, stable_job_id: str) -> Detail:
        if not re.fullmatch(r'[A-Za-z0-9_-]+', stable_job_id):
            raise ValueError('INVALID_JOB_ID')
        if self.terminal_error is not None:
            raise self.terminal_error
        if self._closed:
            raise RuntimeError('CDP_DISCONNECTED')
        if self._detail_worker is None:
            self._detail_worker = NativeChromeConnector(self.cdp_url, delay_multiplier=self._delay_multiplier,
                stopped=lambda: self._stopped(), _test_origin=self._test_origin,
                risk_confirm_delay=self._risk_confirm_delay)
            self._detail_worker._detail_timeout = self._detail_timeout
            self._detail_worker.__enter__()
        try:
            return self._detail_worker._detail_on_page(stable_job_id)
        except CollectionStopped:
            self._recycle_detail_worker()
            self._raise_if_recycled_safety_or_cleanup_failed()
            raise
        except ConnectorTerminalError as exc:
            if exc.code in {'CDP_TIMEOUT', 'IPC_TIMEOUT'} and exc.operation == 'navigate':
                self.actions.append(f'detail_navigate_timeout:{stable_job_id}')
                self._recycle_detail_worker()
                self._raise_if_recycled_safety_or_cleanup_failed()
                raise DetailPageTimeoutError('detail_navigate_timeout') from None
            if exc.code == 'RUNTIME_EXCEPTION' and exc.operation == 'evaluate':
                diagnostic = dict(getattr(self._detail_worker, 'last_runtime_exception', None) or {})
                self.actions.append(f'detail_runtime_exception:{stable_job_id}')
                self._recycle_detail_worker()
                self._raise_if_recycled_safety_or_cleanup_failed()
                raise DetailPageRuntimeError('detail_runtime_exception', diagnostic=diagnostic) from None
            self.terminal_error = exc
            raise

    def _detail_on_page(self, stable_job_id: str) -> Detail:
        if not re.fullmatch(r'[A-Za-z0-9_-]+', stable_job_id):
            raise ValueError('INVALID_JOB_ID')
        self.actions.append(f'detail_navigate:{stable_job_id}')
        self._phase = 'detail'
        throttle_deadline = time.monotonic() + (10.0 * self._delay_multiplier) + 8.0
        self._throttle(throttle_deadline, 4.0, 10.0)
        deadline = time.monotonic() + self._detail_timeout
        try:
            self._navigate(f'{self._origin}/job_detail/{stable_job_id}.html', deadline)
            settle = 4 * self._delay_multiplier
            self.actions.append(f'detail_settle:{settle:.3f}')
            self._pause(settle, deadline)
            while True:
                self._safety(deadline)
                value = Detail.model_validate(self._read(DETAIL_EXTRACT_SCRIPT, deadline))
                if value.unavailable_reason:
                    self.actions.append(f'detail_unavailable:{stable_job_id}:{value.unavailable_reason}')
                    raise JobUnavailableError(value.unavailable_reason)
                if len(re.sub(r'[\W_]+', '', value.raw_text)) >= 20:
                    self.actions.append(f'detail_extract:{stable_job_id}')
                    return value
                self._pause(.2, deadline)
        except JobUnavailableError as exc:
            tag = f'detail_unavailable:{stable_job_id}:{exc.reason}'
            if not self.actions or self.actions[-1] != tag:
                self.actions.append(tag)
            raise

    def wait(self, seconds: float, stopped) -> bool:
        self._stopped = stopped
        self.actions.append(f'wait:{seconds:.3f}')
        return interruptible_wait(seconds, stopped)
