from __future__ import annotations

from collections import Counter
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError

pytestmark = pytest.mark.slow

from backend.collection.connectors import chrome
from backend.collection.connectors.boss import (
    EMPTY_LIST_SCRIPT, LIST_END_SCRIPT, LIST_EXTRACT_SCRIPT, SAFETY_SCRIPT, SCROLL_LIST_SCRIPT,
)
from backend.collection.connectors.chrome import ChromeConnector
from backend.collection.connectors.fixture import SafetySignal

ROOT = Path(__file__).resolve().parents[2]
TASK = ROOT / 'work/job-workbench-boss-recovery-repair-20261021'
CARD = {'stable_job_id': 'synthetic', 'url': '/job_detail/synthetic.html', 'title': '虚构岗位',
        'company': '', 'city': '', 'salary': '', 'experience': '', 'education': '', 'employment_type': 'unknown'}
RACE = 'Execution context was destroyed, most likely because of a navigation'


from backend.collection.schemas import SearchSnapshot


class OfflinePage:
    def __init__(self):
        self.url = 'https://www.zhipin.com/web/geek/job'
        self.closed = False
        self.calls = Counter()
        self.waits = []
        self.faults = {}
        self.raw = [CARD]
        self.empty = False
        self.on_wait = lambda: None
        self.on_error = lambda: None

    def is_closed(self):
        return self.closed

    def evaluate(self, script):
        self.calls[script] += 1
        fault = self.faults.get((script, self.calls[script]))
        if fault is not None:
            self.on_error()
            raise fault
        if script.startswith('() => { const expected='):
            return {'verified': True, 'mismatch': [], 'unverifiable': []}
        if script == SAFETY_SCRIPT:
            return ''
        if script == LIST_EXTRACT_SCRIPT:
            return self.raw(self.calls[script]) if callable(self.raw) else self.raw
        if script in (EMPTY_LIST_SCRIPT, LIST_END_SCRIPT):
            return self.empty
        return None

    def goto(self, url, **_):
        self.calls['goto'] += 1
        self.url = url

    def wait_for_timeout(self, milliseconds):
        self.waits.append(milliseconds)
        self.on_wait()


def connector():
    c = ChromeConnector('http://127.0.0.1:9223')
    c._page = OfflinePage()
    return c


def run_list(c):
    return c.list_batch(1, SearchSnapshot(cities=['深圳'], keywords=['ai应用'], accepted_types=[]).model_dump(mode='json'))


@pytest.mark.parametrize('where', ['first', 'empty', 'final'])
def test_production_list_recovers_each_read_site_once(where):
    c = connector()
    page = c._page
    if where == 'empty':
        script = LIST_END_SCRIPT
        page.faults[LIST_END_SCRIPT, 1] = PlaywrightError(RACE)
        page.raw, page.empty = [], True
    elif where == 'final':
        script = LIST_EXTRACT_SCRIPT
        page.faults[LIST_EXTRACT_SCRIPT, 2] = PlaywrightError(RACE)
        page.raw = lambda count: [] if count == 1 else [CARD]
    else:
        script = LIST_EXTRACT_SCRIPT
        page.faults[LIST_EXTRACT_SCRIPT, 1] = PlaywrightError(RACE)
    result = run_list(c)
    assert bool(result) == (where != 'empty')
    assert c._loading_context_retry_used and page.waits.count(50) == 1
    assert page.calls['goto'] == 1
    assert page.calls[script] == (3 if where == 'final' else 2)
    if where == 'empty':
        assert c.list_state == 'confirmed_end'


@pytest.mark.parametrize('first_script,second_script', [(SAFETY_SCRIPT, LIST_EXTRACT_SCRIPT),
    (LIST_EXTRACT_SCRIPT, SAFETY_SCRIPT), (LIST_EXTRACT_SCRIPT, EMPTY_LIST_SCRIPT)])
def test_safety_and_list_reads_share_one_navigation_budget(first_script, second_script):
    c = connector()
    page = c._page
    first, second = PlaywrightError(RACE), PlaywrightError(RACE)
    page.faults[first_script, 1] = first
    if first_script == LIST_EXTRACT_SCRIPT and second_script == SAFETY_SCRIPT:
        page.faults[SAFETY_SCRIPT, 2] = second
    else:
        page.faults[second_script, 1] = second
    if second_script == EMPTY_LIST_SCRIPT:
        page.raw = []
    with pytest.raises(PlaywrightError) as caught:
        c._read_loading(LIST_EXTRACT_SCRIPT, float('inf'), 'BOSS_LIST_NOT_READY')
        if second_script == EMPTY_LIST_SCRIPT:
            c._read_loading(EMPTY_LIST_SCRIPT, float('inf'), 'BOSS_LIST_NOT_READY')
    assert caught.value is second and page.waits == [50]


@pytest.mark.parametrize('error', [PlaywrightError(RACE), PlaywrightError('unknown private error'),
    PlaywrightError('Target page, context or browser has been closed'), PlaywrightTimeoutError('Timeout 15000ms exceeded')])
def test_second_context_error_and_other_errors_propagate_unchanged(error):
    c = connector()
    page = c._page
    first = PlaywrightError(RACE) if str(error) == RACE else error
    page.faults[LIST_EXTRACT_SCRIPT, 1] = first
    if str(error) == RACE:
        page.faults[LIST_EXTRACT_SCRIPT, 2] = error
    with pytest.raises(PlaywrightError) as caught:
        c._read_loading(LIST_EXTRACT_SCRIPT, float('inf'), 'BOSS_LIST_NOT_READY')
    assert caught.value is error
    assert page.waits == ([50] if str(error) == RACE else [])


def test_list_retry_uses_original_deadline_and_caps_requested_wait(monkeypatch):
    c = connector()
    page = c._page
    now = [10.0]
    monkeypatch.setattr(chrome, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    page.faults[LIST_EXTRACT_SCRIPT, 1] = PlaywrightError(RACE)
    page.on_wait = lambda: now.__setitem__(0, now[0] + .02)
    with pytest.raises(TimeoutError, match='BOSS_LIST_NOT_READY'):
        c._read_loading(LIST_EXTRACT_SCRIPT, 10.01, 'BOSS_LIST_NOT_READY')
    assert len(page.waits) == 1 and 0 < page.waits[0] <= 10.01
    assert page.calls[LIST_EXTRACT_SCRIPT] == 1


@pytest.mark.parametrize('after_wait', [False, True])
@pytest.mark.parametrize('change', ['blank', 'unknown', 'origin', 'credentials', 'closed', 'page'])
def test_invalid_retry_target_never_rereads(change, after_wait):
    c = connector()
    page = c._page
    error = PlaywrightError(RACE)
    page.faults[LIST_EXTRACT_SCRIPT, 1] = error
    def alter():
        if change == 'closed':
            page.closed = True
        elif change == 'page':
            c._page = OfflinePage()
        else:
            page.url = {'blank': 'about:blank', 'unknown': 'https://www.zhipin.com/unknown',
                'origin': 'https://elsewhere.invalid/web/geek/job',
                'credentials': 'https://private@www.zhipin.com/web/geek/jobs'}[change]
    if after_wait:
        page.on_wait = alter
    else:
        page.on_error = alter
    with pytest.raises(PlaywrightError) as caught:
        c._read_loading(LIST_EXTRACT_SCRIPT, float('inf'), 'BOSS_LIST_NOT_READY')
    assert caught.value is error and page.calls[LIST_EXTRACT_SCRIPT] == 1
    assert page.waits == ([50] if after_wait else [])
    assert page.calls[SAFETY_SCRIPT] == 1


@pytest.mark.parametrize('path', ['/web/geek/job', '/web/geek/jobs'])
def test_known_paths_and_test_origin_recover(path):
    c = connector()
    c._origin = 'http://127.0.0.1:8123'
    c._page.url = c._origin + path
    c._page.faults[LIST_EXTRACT_SCRIPT, 1] = PlaywrightError(RACE)
    assert c._read_loading(LIST_EXTRACT_SCRIPT, float('inf'), 'BOSS_LIST_NOT_READY') == [CARD]


@pytest.mark.parametrize('signal', ['captcha', 'login_required', 'rate_limit', 'account_abnormal', 'daily_limit'])
@pytest.mark.parametrize('via_route', [False, True])
def test_retry_propagates_safety_before_list_reread(signal, via_route):
    c = connector()
    page = c._page
    page.faults[LIST_EXTRACT_SCRIPT, 1] = PlaywrightError(RACE)
    if via_route:
        page.on_error = lambda: setattr(c, '_navigation_signal', signal)
    else:
        original = page.evaluate
        def evaluate(script):
            if script == SAFETY_SCRIPT and page.calls[LIST_EXTRACT_SCRIPT]:
                return signal
            return original(script)
        page.evaluate = evaluate
    with pytest.raises(SafetySignal, match=signal):
        c._read_loading(LIST_EXTRACT_SCRIPT, float('inf'), 'BOSS_LIST_NOT_READY')
    assert page.calls[LIST_EXTRACT_SCRIPT] == 1


@pytest.mark.parametrize('after_wait', [False, True])
def test_retry_stop_propagates_before_reread(after_wait):
    c = connector()
    page = c._page
    page.faults[LIST_EXTRACT_SCRIPT, 1] = PlaywrightError(RACE)
    stop = lambda: setattr(c, '_stopped', lambda: True)
    if after_wait:
        page.on_wait = stop
    else:
        page.on_error = stop
    with pytest.raises(RuntimeError, match='COLLECTION_STOPPED'):
        c._read_loading(LIST_EXTRACT_SCRIPT, float('inf'), 'BOSS_LIST_NOT_READY')
    assert page.calls[LIST_EXTRACT_SCRIPT] == 1 and page.waits == ([50] if after_wait else [])


def test_scroll_context_error_is_not_retried():
    c = connector()
    run_list(c)
    error = PlaywrightError(RACE)
    c._page.faults[SCROLL_LIST_SCRIPT, 1] = error
    with pytest.raises(PlaywrightError) as caught:
        run_list(c)
    assert caught.value is error and not c._loading_context_retry_used
    assert c._page.calls[SCROLL_LIST_SCRIPT] == 1 and not c._page.waits


@pytest.fixture
def verifier():
    spec = importlib.util.spec_from_file_location('probe_recovery_offline', TASK / 'verify_boss.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('cleanup_fails', [False, True])
def test_first_error_is_frozen_before_cleanup_blank_and_cleanup_failure(verifier, cleanup_fails):
    class OfflineConnector(verifier.VerificationConnector):
        def __enter__(self):
            return self
    c = OfflineConnector()
    page = OfflinePage()
    page.main_frame = SimpleNamespace(url=page.url)
    c._owned_page = page
    c._page = verifier.DiagnosticPage(page, c.diagnostics)
    c.navigation_started = True
    calls = []
    def close():
        calls.append('page_close')
        page.main_frame.url = 'about:blank'
        c.navigated(page.main_frame)
        page.closed = True
        c.closed()
        if cleanup_fails:
            raise PlaywrightError('Target closed ?token=PRIVATE_SENTINEL')
    page.close = close
    c._browser = SimpleNamespace(close=lambda: pytest.fail('browser close forbidden'))
    c._playwright = SimpleNamespace(stop=lambda: calls.append('stop'))
    error = PlaywrightError(RACE + ' ?token=PRIVATE_SENTINEL')
    page.faults[EMPTY_LIST_SCRIPT, 1] = error
    assert not verifier.run_owned_session(c, lambda: c._page.evaluate(EMPTY_LIST_SCRIPT))
    snapshot = c.diagnostics.snapshot()
    primary = snapshot['primary_failure']
    assert primary['operation'] == 'empty_list_evaluate'
    assert primary['chain'][0]['category'] == 'execution_context_destroyed'
    assert primary['cached_state']['path']['path_class'] == 'search'
    assert primary['cached_state']['is_closed'] is False
    timeline = snapshot['timeline']
    assert [v['event'] for v in timeline] == ['first_error', 'cleanup_start', 'main_frame_navigation', 'cleanup_end']
    assert [v['monotonic_s'] for v in timeline] == sorted(v['monotonic_s'] for v in timeline)
    assert timeline[2]['stage'] == 'cleanup' and c.stop_reason == '' and c._navigation_signal == ''
    assert snapshot['cached_state']['path']['path_class'] == 'blank'
    assert len(snapshot['cleanup_failures']) == int(cleanup_fails)
    assert calls == ['page_close', 'stop']
    assert 'PRIVATE_SENTINEL' not in json.dumps(snapshot)
    (TASK / f'evidence/simulated-cleanup-{cleanup_fails}.json').write_text(
        json.dumps(snapshot, indent=2), encoding='utf-8')


@pytest.mark.parametrize('script,operation', [(LIST_EXTRACT_SCRIPT, 'list_evaluate'),
    (EMPTY_LIST_SCRIPT, 'empty_list_evaluate'), (SAFETY_SCRIPT, 'safety_evaluate'), ('finite-combined', 'combined_evaluate')])
def test_operation_labels_are_exact_and_no_raw_error_leaves_memory(verifier, script, operation):
    raw = OfflinePage()
    raw.faults[script, 1] = PlaywrightError(RACE + ' https://user:password@private.invalid/?token=PRIVATE_SENTINEL')
    d = verifier.Diagnostics()
    page = verifier.DiagnosticPage(raw, d, combined_script='finite-combined')
    with pytest.raises(PlaywrightError) as caught:
        page.evaluate(script)
    d.primary(caught.value)
    assert d.primary_failure['operation'] == operation
    encoded = json.dumps(d.snapshot())
    assert all(v not in encoded for v in ('PRIVATE_SENTINEL', 'private.invalid', 'password', 'token=', str(ROOT), RACE))


def test_deep_third_party_stack_keeps_project_call_lines(verifier):
    namespace = {'PlaywrightError': PlaywrightError}
    source = 'def dependency_fail(n):\n    if n: return dependency_fail(n-1)\n    raise PlaywrightError("unknown PRIVATE_SENTINEL")\n'
    exec(compile(source, str(ROOT / 'work/environment/venv/Lib/site-packages/synthetic.py'), 'exec'), namespace)
    third = {'dependency_fail': namespace['dependency_fail']}
    exec(compile('def node_layer():\n    dependency_fail(12)\n', str(ROOT / 'node_modules/synthetic.py'), 'exec'), third)
    try:
        third['node_layer']()
    except Exception as exc:
        frames = verifier.describe_exception(exc)[0]['frames']
    assert frames and frames[-1]['file'] == 'tests/collection/test_boss_probe_recovery.py'
    assert frames[-1]['function'] == 'test_deep_third_party_stack_keeps_project_call_lines'
    assert frames[-1]['line'] > 0 and len(frames) <= 4
    assert not any('environment' in v['file'] or 'node_modules' in v['file'] for v in frames)


def test_helper_uses_production_read_and_recovers_without_recording_primary(verifier):
    class OfflineConnector(verifier.VerificationConnector):
        def __enter__(self):
            return self
    c = OfflineConnector()
    raw = OfflinePage()
    raw.close = lambda: None
    c._owned_page = raw
    raw.faults[LIST_EXTRACT_SCRIPT, 1] = PlaywrightError(RACE)
    c._page = verifier.DiagnosticPage(raw, c.diagnostics)
    results = []
    clean = verifier.run_owned_session(c, lambda: results.extend(c.first_cards(
        SearchSnapshot(cities=['深圳'], keywords=['ai应用'], accepted_types=[]).model_dump(mode='json'), float('inf'))))
    assert clean and results == [CARD]
    assert c._loading_context_retry_used and raw.waits == [50]
    assert c.diagnostics.primary_failure is None
    assert verifier.VerificationConnector._read_loading is ChromeConnector._read_loading
    (TASK / 'evidence/simulated-recovered-session.json').write_text(
        json.dumps(c.diagnostics.snapshot(), indent=2), encoding='utf-8')

