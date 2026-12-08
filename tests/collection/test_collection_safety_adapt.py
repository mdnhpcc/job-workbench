"""Focused synthetic safety/pacing checks; no user browser or external access."""
import json
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

pytestmark = pytest.mark.slow

from backend.collection.connectors import native_cdp
from backend.collection.connectors.boss import SAFETY_SCRIPT, DETAIL_EXTRACT_SCRIPT
from backend.collection.connectors.fixture import InMemoryFixtureConnector, SafetySignal
from backend.collection.runner import CollectionRunner
from backend.collection.schemas import Detail
from backend.db import connect
from backend.preparation.service import PreparationService
from tests.support.collection_fixtures import card, repository, search, settings, valid_detail


def test_actual_safety_script_visible_semantic_evidence_only():
    jd = '<div class="job-sec-text">负责验证码、滑块、安全验证功能开发及测试。请完成验证码功能开发。</div>'
    clear = [jd, '<div class="captcha-report">验证码系统开发</div>',
             '<div id="verify-business">业务安全验证模块</div>',
             '<div hidden><div class="geetest_panel">请完成安全验证</div></div>',
             '<div aria-hidden="true"><div class="geetest_panel">验证</div></div>',
             '<div style="display:none"><div class="geetest_panel">验证</div></div>',
             '<div style="visibility:hidden"><div class="geetest_panel">验证</div></div>',
             '<div style="opacity:0"><div class="geetest_panel">验证</div></div>',
             '<div class="geetest_panel" style="width:0;height:0;overflow:hidden">验证</div>',
             '<iframe hidden src="https://example.test/captcha"></iframe>',
             '<div class="job-detail">'+jd+'<div role="dialog">帮助<span aria-hidden="true">请完成安全验证</span></div></div>',
             '<div role="dialog">帮助<span style="opacity:0">请完成验证码</span></div>',
             '<div role="dialog">帮助<span hidden>请完成安全验证</span></div>']
    stopped = [(jd+'<div role="dialog">请完成安全验证</div>', 'captcha'),
               (jd+'<div class="geetest_panel">拖动滑块</div>', 'captcha'),
               (jd+'<input placeholder="请输入验证码">', 'captcha'),
               (jd+'<iframe src="https://example.test/captcha"></iframe>', 'captcha'),
               (jd+'<p>账号异常</p>', 'account_abnormal'),
               (jd+'<div>账号异常<button>帮助</button></div>', 'account_abnormal'),
               (jd+'<div>操作<span>频繁</span><button>帮助</button></div>', 'rate_limit'),
               (jd+'<p>操作频繁</p>', 'rate_limit'),
               (jd+'<p>请先登录</p>', 'login_required'),
               (jd+'<p>今日访问已达上限</p>', 'daily_limit')]
    stopped += [
        ('<div class="job-detail">'+jd+'<input placeholder="请输入验证码"></div>', 'captcha'),
        ('<div class="job-sec-text">'+jd+'<input aria-label="验证码"></div>', 'captcha'),
        ('<div class="job-primary">'+jd+'<div>账号异常<button>帮助</button></div></div>', 'account_abnormal'),
        ('<div class="job-detail">'+jd+'<p>操作频繁</p></div>', 'rate_limit'),
        ('<div class="job-detail">'+jd+'<p>请先登录</p></div>', 'login_required'),
        ('<div class="job-detail">'+jd+'<p>今日访问已达上限</p></div>', 'daily_limit'),
        ('<div class="job-detail">'+jd+'<div role="dialog"><span>请完成</span><b>安全验证</b></div></div>', 'captcha'),
    ]
    root = Path(__file__).resolve().parents[2]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(root/'work/environment/browsers/chromium-1243/chrome-win64/chrome.exe'), headless=True,
            args=['--disable-background-networking', '--host-resolver-rules=MAP * ~NOTFOUND'])
        try:
            context = browser.new_context()
            context.route('**/*', lambda route: route.abort())
            page = context.new_page()
            for html in clear:
                page.set_content(html)
                assert page.evaluate(SAFETY_SCRIPT) == '', html
            for html, signal in stopped:
                page.set_content(html)
                assert page.evaluate(SAFETY_SCRIPT) == signal, html
        finally:
            browser.close()


@pytest.mark.parametrize('mode, operation, expected', [
    ('rpc_code', 'evaluate', 'CDP_TIMEOUT'),
    ('eof', 'navigate', 'IPC_EOF'),
    ('timeout', 'init', 'IPC_TIMEOUT'),
    ('unknown', 'evaluate', 'NATIVE_RUNTIME_ERROR'),
])
def test_terminal_rpc_generates_first_signal_without_replacing_error(monkeypatch, mode, operation, expected):
    c = native_cdp.NativeChromeConnector('http://127.0.0.1:9222')
    c._phase = 'detail'
    if mode == 'rpc_code':
        c._responses.put({'id':1, 'error':'CDP_TIMEOUT'})
    elif mode == 'eof':
        c._responses.put({'transport_error':'IPC_EOF'})
    elif mode == 'unknown':
        c._responses.put({'transport_error':'secret https://example.test/?token=private'})
    exits = []
    def cleanup(exc_type, failure, tb):
        exits.append(failure)
        raise RuntimeError('TEST ONLY cleanup failure')
    monkeypatch.setattr(c, '__exit__', cleanup)
    deadline = 0 if mode == 'timeout' else native_cdp.time.monotonic() + 2
    with pytest.raises(native_cdp.ConnectorTerminalError) as raised:
        c._rpc(operation, {}, deadline)
    failure = raised.value
    assert failure is c.terminal_error is exits[0]
    assert failure.code == expected and failure.operation == operation
    assert c.first_signal == {
        'code':expected, 'occurred_at':failure.occurred_at, 'phase':'detail', 'operation':operation,
        'evidence_category':'transport', 'frame_kind':'unknown', 'frame_id':'unknown',
        'parent_frame_id':'unknown', 'url':'unknown',
    }
    original = dict(c.first_signal)
    with pytest.raises(native_cdp.ConnectorTerminalError) as again:
        c._rpc('navigate', {}, native_cdp.time.monotonic() + 2)
    assert again.value is failure and c.first_signal == original and c._serial == 1
    assert sum(a.startswith('first_signal:') for a in c.actions) == 1
    assert 'CDP_CLEANUP_UNCONFIRMED' in failure.__notes__
    assert not any(secret in json.dumps(c.first_signal) for secret in ('secret','https','token','private'))


def test_terminal_evidence_excludes_context_retry_and_ordinary_page_timeout(monkeypatch):
    c = native_cdp.NativeChromeConnector('http://127.0.0.1:9222')
    c._responses.put({'id':1, 'error':'CONTEXT_DESTROYED'})
    monkeypatch.setattr(c, '__exit__', lambda *_: pytest.fail('cleanup on retryable context'))
    with pytest.raises(native_cdp.ContextDestroyed):
        c._rpc('evaluate', {}, native_cdp.time.monotonic() + 2)
    assert c.terminal_error is None and c.first_signal is None
    with pytest.raises(TimeoutError, match='BOSS_PAGE_TIMEOUT'):
        c._read(SAFETY_SCRIPT, 0)
    assert c.terminal_error is None and c.first_signal is None
    # Actual read path retries CONTEXT_DESTROYED once within the same deadline.
    c = native_cdp.NativeChromeConnector('http://127.0.0.1:9222')
    c._responses.put({'id':1, 'error':'CONTEXT_DESTROYED'})
    c._responses.put({'id':2, 'result':''})
    monkeypatch.setattr(native_cdp, 'interruptible_wait', lambda *_: False)
    assert c._read(SAFETY_SCRIPT, native_cdp.time.monotonic() + 2) == ''
    assert c._context_retry_used and c._serial == 2
    assert c.terminal_error is None and c.first_signal is None


def test_virtual_clock_default_throttle_detail_settle_and_original_budget(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(native_cdp.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(native_cdp.random, 'uniform', lambda lo, hi: hi)
    def wait(seconds, stopped):
        clock[0] += seconds
        return stopped()
    monkeypatch.setattr(native_cdp, 'interruptible_wait', wait)
    c = native_cdp.NativeChromeConnector('http://127.0.0.1:9222')
    checks, navigations, budgets = [], [], []
    monkeypatch.setattr(c, '_safety', lambda end: checks.append(clock[0]))
    monkeypatch.setattr(c, '_navigate', lambda url, end: navigations.append((clock[0], end)))
    def read(script, end, **kwargs):
        assert script == DETAIL_EXTRACT_SCRIPT
        budgets.append(end)
        return {'raw_text': valid_detail(), 'acquired_at': 'TEST ONLY'}
    monkeypatch.setattr(c, '_read', read)
    assert c._detail_on_page('synthetic').raw_text == valid_detail()
    assert c._delay_multiplier == 1.5 and c._detail_timeout == 33
    assert navigations == [(15, 33)]
    assert clock[0] == pytest.approx(21) and budgets == [33]
    assert checks and max(b-a for a, b in zip(checks, checks[1:])) <= .201
    assert 'throttle:15.000' in c.actions and 'detail_settle:6.000' in c.actions
    monkeypatch.setattr(native_cdp.random, 'uniform', lambda lo, hi: lo)
    c._throttle(33)
    assert clock[0] == pytest.approx(24) and 'throttle:3.000' in c.actions


def test_virtual_clock_stop_and_confirmed_safety_interrupt_without_navigation(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(native_cdp.time, 'monotonic', lambda: clock[0])
    def wait(seconds, stopped):
        clock[0] += seconds
        return stopped()
    monkeypatch.setattr(native_cdp, 'interruptible_wait', wait)
    c = native_cdp.NativeChromeConnector('http://127.0.0.1:9222', stopped=lambda: clock[0] >= .2)
    monkeypatch.setattr(c, '_safety', lambda _: None)
    monkeypatch.setattr(c, '_navigate', lambda *_: pytest.fail('navigation after stop'))
    with pytest.raises(RuntimeError, match='COLLECTION_STOPPED'):
        c._detail_on_page('synthetic')
    assert clock[0] == .2
    c = native_cdp.NativeChromeConnector('http://127.0.0.1:9222')
    def safety(_):
        raise SafetySignal('captcha')
    monkeypatch.setattr(c, '_safety', safety)
    monkeypatch.setattr(c, '_navigate', lambda *_: pytest.fail('navigation after safety'))
    with pytest.raises(SafetySignal, match='captcha'):
        c._detail_on_page('synthetic')
    assert clock[0] == .2


class FaultConnector(InMemoryFixtureConnector):
    paces_requests = True
    def __init__(self, failure):
        super().__init__('local-basic')
        self.failure, self.calls = failure, []
    def wait(self, *_):
        pytest.fail('runner duplicated connector pacing')
    def detail(self, identifier):
        self.calls.append(identifier)
        if len(self.calls) == 1:
            raise self.failure
        return Detail(raw_text=valid_detail(), acquired_at='TEST ONLY')


def test_delivered_first_safety_prevents_rpc_and_next_detail_reservation(tmp_path, monkeypatch):
    native = native_cdp.NativeChromeConnector('http://127.0.0.1:9222')
    native.first_signal = {'code':'SAFETY:verification_unconfirmed'}
    monkeypatch.setattr(native, '_send', lambda *_: pytest.fail('business RPC after first signal'))
    with pytest.raises(SafetySignal, match='verification_unconfirmed'):
        native._exchange('evaluate', {}, 1)
    repo = repository(tmp_path)
    task = repo.create_task('local-basic', search(), settings())
    batch = repo.reserve_batch(task, 'synthetic:1', 60)
    repo.stage_card(batch, card('synthetic'), search())
    repo.finish_batch(batch)
    repo.set_status(task, 'paused', 'TEST ONLY')
    c = InMemoryFixtureConnector('local-basic')
    c.check_terminal = native.check_terminal
    result = CollectionRunner(repo, PreparationService(repo.path), lambda _: c).run(task, continued=True)
    assert result['status'] == 'failed' and result['stop_reason'] == 'safety_verification_unconfirmed'
    assert result['progress']['detail_used'] == 0 and result['progress']['list_used'] == 1


@pytest.mark.parametrize('kind', ['ordinary', 'terminal', 'unconfirmed'])
def test_runner_preserves_failure_kind_first_evidence_and_no_later_reservations(tmp_path, kind):
    repo = repository(tmp_path)
    task = repo.create_task('local-basic', search(), settings(max_batches_per_combo=1))
    batch = repo.reserve_batch(task, '广州:Python:1:attempt-1', 60)
    for identifier in ('synthetic-a', 'synthetic-b'):
        repo.stage_card(batch, card(identifier), search())
    repo.finish_batch(batch)
    repo.set_status(task, 'paused', 'TEST ONLY')
    failure = {'ordinary': TimeoutError('BOSS_PAGE_TIMEOUT'),
               'terminal': native_cdp.ConnectorTerminalError('IPC_TIMEOUT', 'evaluate'),
               'unconfirmed': SafetySignal('verification_unconfirmed')}[kind]
    c = FaultConnector(failure)
    first = {'code':'SAFETY:verification_unconfirmed','occurred_at':'TEST ONLY','phase':'detail',
             'evidence_category':'blocked_document_request','frame_kind':'unknown','frame_id':'unknown',
             'parent_frame_id':'unknown','url':'https://www.zhipin.com/captcha'}
    c.actions.append('first_signal:' + json.dumps(first))
    result = CollectionRunner(repo, PreparationService(repo.path), lambda _: c).run(task, continued=True)
    with connect(repo.path) as cx:
        attempts = [dict(r) for r in cx.execute('SELECT status,error FROM collection_detail_attempts ORDER BY id')]
        cursor = json.loads(cx.execute('SELECT cursor_json FROM collection_tasks WHERE id=?', (task,)).fetchone()[0])
    assert json.loads(cursor['actions'][0].removeprefix('first_signal:')) == first
    assert result['continued_count'] == 1 and result['progress']['list_used'] == 1
    if kind == 'ordinary':
        assert result['status'] == 'completed' and len(c.calls) == 2
        assert [a['status'] for a in attempts] == ['failed', 'promoted']
        assert attempts[0]['error'] == 'TimeoutError:BOSS_PAGE_TIMEOUT:page-read'
        assert not repo.due_encounters(task)
    else:
        assert result['status'] == 'failed' and len(c.calls) == len(attempts) == 1
        assert result['stop_reason'] == ('safety_verification_unconfirmed' if kind == 'unconfirmed' else str(failure))
        assert result['progress']['detail_used'] == 1
