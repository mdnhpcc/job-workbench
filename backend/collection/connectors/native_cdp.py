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
import subprocess
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

from backend.collection.connectors.boss import (
    DETAIL_EXTRACT_SCRIPT, LIST_END_SCRIPT, LIST_EXTRACT_SCRIPT, SAFETY_SCRIPT, SCROLL_LIST_SCRIPT,
    build_search_parameters, filter_verification_script, require_verified_filters, interruptible_wait,
)
from backend.collection.connectors.fixture import SafetySignal
from backend.collection.schemas import Card, Detail
from backend.runtime_paths import guarded_project_path


PROJECT_ROOT = Path(__file__).resolve().parents[3]
MAX_MESSAGE = 2 * 1024 * 1024
REQUEST_SAMPLE_LIMIT = 2000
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
}


def _runtime_exception_action(script, metadata) -> str:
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
    return 'runtime_exception:' + json.dumps(diagnostic, separators=(',', ':'))


class ContextDestroyed(RuntimeError):
    pass


class JobUnavailableError(RuntimeError):
    """Non-terminal per-job unavailability (closed, not found, or home redirect)."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


class ConnectorTerminalError(RuntimeError):
    """Safe first RPC failure from a connector that can no longer be used."""

    def __init__(self, code: str, operation: str):
        self.code = code if code in ERROR_CODES | {'IPC_EOF', 'IPC_TIMEOUT'} else 'NATIVE_RUNTIME_ERROR'
        self.operation = operation if operation in {'init', 'evaluate', 'navigate', 'close'} else 'rpc'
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


def verified_node(project_root: Path = PROJECT_ROOT, manifest_path: Path | None = None) -> Path:
    """Fail closed on a missing, redirected or changed project Node binary."""
    manifest = guarded_project_path(project_root, manifest_path or 'config/environment-manifest.json')
    try:
        entry = json.loads(manifest.read_text(encoding='utf-8'))['node']
        if entry['version'] != '24.21.0' or not isinstance(entry['path'], str):
            raise ValueError('NODE_MANIFEST_INVALID')
        binary = guarded_project_path(project_root, entry['path'])
        if not re.fullmatch(r'[a-f0-9]{64}', entry['executable_sha256']):
            raise ValueError('NODE_MANIFEST_INVALID')
        with binary.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if digest != entry['executable_sha256']:
            raise ValueError('NODE_HASH_MISMATCH')
        return binary
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError('NODE_ENVIRONMENT_INVALID') from exc


class NativeChromeConnector:
    """Python owns one verified Node child; Node owns only its collection tab."""

    paces_requests = True

    def __init__(self, cdp_url: str, *, delay_multiplier: float = 1.5, stopped=None,
                 _test_origin: str | None = None):
        self.cdp_url = _endpoint(cdp_url)
        self._origin = _endpoint(_test_origin) if _test_origin else 'https://www.zhipin.com'
        self._test_origin = _test_origin
        if not math.isfinite(delay_multiplier) or not 1 <= delay_multiplier <= 5:
            raise ValueError('INVALID_DELAY_MULTIPLIER')
        self._delay_multiplier = delay_multiplier
        self._list_timeout = 20 * delay_multiplier
        self._detail_timeout = 22 * delay_multiplier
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
        self._closed = False
        self._diagnostic_error = None
        self._owned_target_id = None
        self.cleanup_receipt = None
        self.cleanup_error = None
        self.terminal_error: ConnectorTerminalError | None = None
        self.diagnostics: list[dict] = []
        self.first_signal: dict | None = None
        self._phase = 'list'
        self._detail_worker = None
        self._list_search = None
        self._loaded_ids: set[str] = set()
        self.list_state = "not_started"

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
            raise RuntimeError('COLLECTION_STOPPED')
        binary = verified_node()
        runtime = guarded_project_path(PROJECT_ROOT, Path(__file__).with_name('native_cdp_runtime.mjs'))
        # Node injection knobs must not affect the controlled runtime.
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('NODE_', 'NPM_', 'UV_'))}
        if self._stopped():
            raise RuntimeError('COLLECTION_STOPPED')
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
            self._rpc('init', {'cdp_url': self.cdp_url, 'test_origin': self._test_origin}, time.monotonic() + 15)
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
        except (ContextDestroyed, JobUnavailableError):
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
            raise RuntimeError('COLLECTION_STOPPED')
        request_id = self._send(op, params)
        while True:
            if self._stopped():
                raise RuntimeError('COLLECTION_STOPPED')
            if self._diagnostic_error:
                raise RuntimeError(self._diagnostic_error)
            remaining = deadline - time.monotonic()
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
                if isinstance(code, str) and code.startswith('SAFETY:') and code[7:] in SAFETY_CODES:
                    raise SafetySignal(code[7:])
                if code == 'DETAIL_REDIRECT_HOME':
                    raise JobUnavailableError('detail_redirect_home')
                # This one known read race is handled by _read using its original
                # navigation deadline; keep the connection alive for that retry.
                if code == 'CONTEXT_DESTROYED':
                    raise ContextDestroyed('CONTEXT_DESTROYED')
                if op == 'evaluate' and code == 'RUNTIME_EXCEPTION':
                    self.actions.append(_runtime_exception_action(params.get('script'), value.get('runtime_exception')))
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
                self._detail_requests = worker.requests
                self._detail_blocked_requests = worker.blocked_requests
                self._detail_request_count = worker.request_count
                self._detail_blocked_request_count = worker.blocked_request_count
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
        close_id = None
        try:
            if process.poll() is None:
                try:
                    close_id = self._send('close', {})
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
            valid = (isinstance(receipt, dict) and receipt.get('owned_closed') is True
                     and receipt.get('transport_closed') is True
                     and ((receipt.get('state') == 'not_created' and receipt.get('target_id') is None and self._owned_target_id is None)
                          or (receipt.get('state') == 'absent' and isinstance(receipt.get('target_id'), str)
                              and receipt['target_id'] == self._owned_target_id)))
            if not valid or process.poll() != 0:
                self.cleanup_error = 'CDP_CLEANUP_UNCONFIRMED'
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

    def _read(self, script, deadline, *, retry=True):
        if self._stopped():
            raise RuntimeError('COLLECTION_STOPPED')
        if time.monotonic() >= deadline:
            raise TimeoutError('BOSS_PAGE_TIMEOUT')
        try:
            return self._rpc('evaluate', {'script': script, 'phase': self._phase, 'timeout_ms': max(1, int((deadline - time.monotonic()) * 1000))}, deadline)
        except RuntimeError as exc:
            if str(exc) != 'CONTEXT_DESTROYED' or not retry or self._context_retry_used:
                raise
            self._context_retry_used = True
            # Only this known read race, using the navigation's original budget.
            if interruptible_wait(min(.05, max(0, deadline - time.monotonic())), self._stopped):
                raise RuntimeError('COLLECTION_STOPPED') from exc
            return self._read(script, deadline, retry=False)

    def _safety(self, deadline):
        signal = self._read(SAFETY_SCRIPT, deadline)
        if signal and signal not in SAFETY_CODES:
            raise RuntimeError('IPC_PROTOCOL_ERROR')
        self.actions.append(f"safety:{signal or 'clear'}")
        if signal:
            raise SafetySignal(signal)

    def _pause(self, seconds, deadline):
        end = min(time.monotonic() + seconds, deadline)
        while time.monotonic() < end:
            self._safety(deadline)
            if interruptible_wait(min(.2, max(0, end - time.monotonic())), self._stopped):
                raise RuntimeError('COLLECTION_STOPPED')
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
        deadline = time.monotonic() + self._list_timeout
        self._phase = 'list'
        self._throttle(deadline)
        initial = self._list_search != signature
        if initial:
            self._navigate(f'{self._origin}/web/geek/job?{urlencode(parameters)}', deadline)
            self.actions.append('list_navigate:initial')
            self._list_search = signature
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
        if not verified:
            require_verified_filters(last_verification)
        self.list_state = 'no_progress'
        self.actions.append('list_no_progress:end_unknown')
        return []

    def detail(self, stable_job_id: str) -> Detail:
        if not re.fullmatch(r'[A-Za-z0-9_-]+', stable_job_id):
            raise ValueError('INVALID_JOB_ID')
        if self.terminal_error is not None:
            raise self.terminal_error
        if self._closed:
            raise RuntimeError('CDP_DISCONNECTED')
        if self._detail_worker is None:
            self._detail_worker = NativeChromeConnector(self.cdp_url, delay_multiplier=self._delay_multiplier,
                stopped=lambda: self._stopped(), _test_origin=self._test_origin)
            self._detail_worker.__enter__()
        try:
            return self._detail_worker._detail_on_page(stable_job_id)
        except ConnectorTerminalError as exc:
            self.terminal_error = exc
            raise

    def _detail_on_page(self, stable_job_id: str) -> Detail:
        if not re.fullmatch(r'[A-Za-z0-9_-]+', stable_job_id):
            raise ValueError('INVALID_JOB_ID')
        self.actions.append(f'detail_navigate:{stable_job_id}')
        deadline = time.monotonic() + self._detail_timeout
        self._phase = 'detail'
        self._throttle(deadline, 4.0, 10.0)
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
