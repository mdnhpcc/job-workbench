from __future__ import annotations

import ast
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from playwright.sync_api import Error as PlaywrightError, sync_playwright

pytestmark = pytest.mark.slow

from backend.collection.connectors.boss import DETAIL_EXTRACT_SCRIPT, LIST_EXTRACT_SCRIPT, SAFETY_SCRIPT
from backend.collection.connectors.chrome import BOSS_CDN_HOSTS, BOSS_CDN_TYPES, ChromeConnector
from backend.collection.connectors.fixture import FixtureConnector, SafetySignal

ROOT = Path(__file__).resolve().parents[2]
TASK = ROOT / 'work/job-workbench-boss-real-adapter-repair-20261020'
REAL_LIST = '''<li class="job-card-wrap"><div class="job-card-box">
<a class="job-name" href="/job_detail/synthetic_123-abc.html?tracking=fixture">Python 虚构工程师</a>
<span class="job-salary">12-20K</span><ul class="tag-list"><li>3-5年</li><li>本科</li></ul>
<a class="company-name">虚构星河公司</a><span class="company-location">广州·天河区</span>
<div class="job-boss-info">不应采集的HR资料</div></div></li>'''
JD = '岗位职责\n负责本地接口开发与自动化测试，维护可靠的数据处理流程。\n岗位要求\n熟悉 Python 和数据库，能够清晰记录验证结果。'


@pytest.mark.parametrize('host', sorted(BOSS_CDN_HOSTS))
@pytest.mark.parametrize('kind', sorted(BOSS_CDN_TYPES))
def test_domain_type_policy_has_no_asset_version_pin(host, kind):
    production = ChromeConnector('http://127.0.0.1:9223')
    local = ChromeConnector('http://127.0.0.1:9223', _test_origin='http://127.0.0.1:8123')
    for method in ('GET', 'HEAD'):
        for authority in (host, host + ':443'):
            for path in ('/new-version/hash.asset', '/assets/arbitrary-resource'):
                url = 'https://' + authority + path
                assert production._allowed(url, kind, method)
                assert not local._allowed(url, kind, method)
    for prefix in ('http://' + host, 'https://' + host + ':444', 'https://' + host + ':',
                   'https://' + host + ':bad', 'https://' + host + '.evil.test',
                   'https://cdn.' + host, 'https://' + host + '.', 'https://evil.test',
                   'https://user@' + host, 'https://user:password@' + host,
                   'https://' + host + '@evil.test'):
        assert not production._allowed(prefix + '/asset', kind)
    for wrong_kind in ('document', 'fetch', 'xhr', 'worker', 'serviceworker', 'websocket', 'other'):
        assert not production._allowed('https://' + host + '/asset', wrong_kind)
    for method in ('POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS', 'get'):
        assert not production._allowed('https://' + host + '/asset', kind, method)


def test_original_same_origin_policy_and_test_origin_isolation():
    production = ChromeConnector('http://127.0.0.1:9223')
    local = ChromeConnector('http://127.0.0.1:9223', _test_origin='http://127.0.0.1:8123')
    for connector, origin in ((production, 'https://www.zhipin.com'), (local, 'http://127.0.0.1:8123')):
        assert connector._allowed(origin + '/web/geek/job?query=synthetic', 'document')
        assert connector._allowed(origin + '/job_detail/valid_123-abc.html', 'document', 'HEAD')
        assert connector._allowed(origin + '/arbitrary-same-origin', 'xhr')
        assert not connector._allowed(origin + '/web/user/login', 'document')
        assert not connector._allowed(origin + '/web/geek/job', 'fetch', 'POST')
    assert not local._allowed('https://www.zhipin.com/web/geek/job', 'document')
    assert not production._allowed('http://127.0.0.1:8123/web/geek/job', 'document')
    with pytest.raises(ValueError):
        ChromeConnector('http://127.0.0.1:9223', _test_origin='http://user@127.0.0.1:8123')


def test_joblist_post_policy():
    production = ChromeConnector('http://127.0.0.1:9223')
    local = ChromeConnector('http://127.0.0.1:9223', _test_origin='http://127.0.0.1:8123')
    path = '/wapi/zpgeek/search/joblist.json'
    for authority in ('www.zhipin.com', 'www.zhipin.com:443'):
        for kind in ('xhr', 'fetch'):
            for suffix in ('', '?synthetic=fixture'):
                url = 'https://' + authority + path + suffix
                assert production._allowed(url, kind, 'POST')
                assert not local._allowed(url, kind, 'POST')
    for prefix in ('http://www.zhipin.com', 'https://www.zhipin.com:444',
                   'https://www.zhipin.com:', 'https://www.zhipin.com:bad',
                   'https://www.zhipin.com.evil.test', 'https://evil.test',
                   'https://static.zhipin.com', 'https://img.bosszhipin.com',
                   'https://user@www.zhipin.com', 'https://user:password@www.zhipin.com',
                   'http://127.0.0.1:8123'):
        assert not production._allowed(prefix + path, 'xhr', 'POST')
    for wrong_path in (path + '/', path + '/extra', path + '.bak',
                       '/wapi/zpgeek/search/other.json', '/wapi/zpCommon/toggle/all',
                       '/wapi/zppassport/set/zpToken', '/wapi/zpgeek/search/%6aoblist.json'):
        assert not production._allowed('https://www.zhipin.com' + wrong_path, 'xhr', 'POST')
    for kind in ('document', 'script', 'stylesheet', 'font', 'image', 'ping', 'other', 'websocket'):
        assert not production._allowed('https://www.zhipin.com' + path, kind, 'POST')
    for method in ('PUT', 'PATCH', 'DELETE', 'OPTIONS', 'post', 'get'):
        assert not production._allowed('https://www.zhipin.com' + path, 'xhr', method)
    assert not local._allowed('http://127.0.0.1:8123' + path, 'xhr', 'POST')
    allowed = FakeRoute('https://www.zhipin.com' + path, 'xhr', 'POST')
    denied = FakeRoute('https://www.zhipin.com/wapi/zpCommon/toggle/all', 'xhr', 'POST')
    production._route(allowed)
    production._route(denied)
    assert allowed.continued == 1 and not allowed.aborts
    assert denied.aborts and not denied.continued


class FakeRoute:
    def __init__(self, url, kind='script', method='GET'):
        self.request = SimpleNamespace(url=url, resource_type=kind, method=method)
        self.aborts = []
        self.continued = 0
    def abort(self, reason):
        self.aborts.append(reason)
    def continue_(self):
        self.continued += 1


def test_denial_does_not_poison_later_allowed_route():
    c = ChromeConnector('http://127.0.0.1:9223')
    for url, kind, method in [('https://evil.test/sdk.js','script','GET'),
                              ('https://www.zhipin.com/wapi/synthetic.json','xhr','POST')]:
        r = FakeRoute(url, kind, method)
        c._route(r)
        assert r.aborts and not r.continued
    r = FakeRoute('https://img.bosszhipin.com/static/zhipin/geek/sdk/browser-check-v2.js')
    c._route(r)
    assert r.continued == 1 and not r.aborts
    assert c._navigation_signal == ''


@pytest.mark.parametrize('path,signal', [('/web/user/login','login_required'),('/captcha/verify','captcha')])
def test_denied_navigation_preserves_safety(path, signal):
    c = ChromeConnector('http://127.0.0.1:9223')
    c._route(FakeRoute('https://www.zhipin.com' + path, 'document'))
    with pytest.raises(SafetySignal, match=signal):
        c._check_safety()


class ContextRacePage:
    def __init__(self, values):
        self.values = iter(values)
        self.evaluations = 0
        self.waits = []
        self.navigations = 0

    def evaluate(self, script):
        assert script == SAFETY_SCRIPT
        self.evaluations += 1
        value = next(self.values)
        if isinstance(value, Exception):
            raise value
        return value

    def wait_for_timeout(self, milliseconds):
        self.waits.append(milliseconds)

    def goto(self, *_args, **_kwargs):
        self.navigations += 1


def context_race_connector(values):
    c = ChromeConnector('http://127.0.0.1:9223')
    c._page = ContextRacePage(values)
    return c


def test_loading_context_race_rechecks_safety_only_once_per_navigation():
    import time
    race = PlaywrightError('Execution context was destroyed, most likely because of a navigation')
    c = context_race_connector([race, '', race])
    deadline = time.monotonic() + 1
    c._check_loading(deadline, 'BOSS_LIST_NOT_READY')
    assert c._page.evaluations == 2 and c._page.waits == [50]
    with pytest.raises(PlaywrightError) as caught:
        c._check_loading(deadline, 'BOSS_LIST_NOT_READY')
    assert caught.value is race and c._page.evaluations == 3 and c._page.waits == [50]


@pytest.mark.parametrize('message', ['unknown synthetic failure', 'Target page, context or browser has been closed'])
def test_loading_context_recovery_does_not_catch_other_errors(message):
    import time
    error = PlaywrightError(message)
    c = context_race_connector([error])
    with pytest.raises(PlaywrightError) as caught:
        c._check_loading(time.monotonic() + 1, 'BOSS_LIST_NOT_READY')
    assert caught.value is error and c._page.evaluations == 1 and not c._page.waits


def test_loading_context_recovery_second_race_is_not_swallowed():
    import time
    c = context_race_connector([PlaywrightError('Execution context was destroyed')] * 2)
    with pytest.raises(PlaywrightError):
        c._check_loading(time.monotonic() + 1, 'BOSS_LIST_NOT_READY')
    assert c._page.evaluations == 2 and c._page.waits == [50]


def test_loading_context_recovery_keeps_original_deadline():
    c = context_race_connector([PlaywrightError('Execution context was destroyed')])
    with pytest.raises(TimeoutError, match='BOSS_LIST_NOT_READY'):
        c._check_loading(0, 'BOSS_LIST_NOT_READY')
    assert c._page.evaluations == 1 and not c._page.waits


@pytest.mark.parametrize('signal', ['captcha', 'login_required', 'rate_limit', 'account_abnormal', 'daily_limit'])
def test_loading_context_recovery_preserves_safety_signal(signal):
    import time
    c = context_race_connector([PlaywrightError('Execution context was destroyed'), signal])
    with pytest.raises(SafetySignal, match=signal):
        c._check_loading(time.monotonic() + 1, 'BOSS_LIST_NOT_READY')
    assert c._page.evaluations == 2 and c._page.waits == [50]


def test_loading_context_recovery_rechecks_stop_before_reading():
    import time
    c = context_race_connector([PlaywrightError('Execution context was destroyed')])
    c._stopped = lambda: bool(c._page.waits)
    with pytest.raises(RuntimeError, match='COLLECTION_STOPPED'):
        c._check_loading(time.monotonic() + 1, 'BOSS_LIST_NOT_READY')
    assert c._page.evaluations == 1 and c._page.waits == [50]


def test_loading_context_recovery_budget_resets_only_for_next_navigation():
    import time
    c = context_race_connector([PlaywrightError('Execution context was destroyed'), '',
                                PlaywrightError('Execution context was destroyed'), ''])
    for _ in range(2):
        c._navigate('https://www.zhipin.com/web/geek/job', deadline=time.monotonic() + 1)
    assert c._page.navigations == 2 and c._page.evaluations == 4 and c._page.waits == [50, 50]


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=str(ROOT / 'work/environment/browsers/chromium-1243/chrome-win64/chrome.exe'), headless=True)
        yield b
        b.close()


from backend.collection.schemas import SearchSnapshot


@pytest.fixture
def local_page(browser):
    context = browser.new_context(service_workers='block')
    page = context.new_page()
    header = '<div data-test-filters><input data-search-keyword value="Python"><span data-selected-city="广州">广州</span></div>'
    def make(body, *, timeout=1.5):
        payload = body if 'data-search-keyword' in body else header + body
        page.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html; charset=utf-8', body='<html><body>' + payload + '</body></html>'))
        c = ChromeConnector('http://127.0.0.1:9223', _test_origin='http://127.0.0.1:8123')
        c._page = page
        c._detail_page = page
        c._load_timeout = timeout
        return c
    yield make
    context.close()


def search(c):
    return c.list_batch(1, SearchSnapshot(cities=['广州'], keywords=['Python'], accepted_types=[]).model_dump(mode='json'))


def test_real_structure_fields_unknown_employment_and_no_hr(local_page):
    c = local_page(REAL_LIST)
    cards = search(c)
    assert len(cards) == 1
    assert cards[0].model_dump() == dict(stable_job_id='synthetic_123-abc',url='/job_detail/synthetic_123-abc.html',
        title='Python 虚构工程师',company='虚构星河公司',city='广州',salary='12-20K',experience='3-5年',education='本科',employment_type='unknown')
    assert 'list_navigate:initial' in c.actions and 'list_extract_new:1' in c.actions
    assert 'HR' not in str(cards[0].model_dump())


def test_missing_optional_fields_are_not_fabricated(local_page):
    c = local_page('<div class="job-card-wrap"><a class="job-name" href="/job_detail/minimal.html">虚构岗位</a></div>')
    card = search(c)[0]
    assert all(getattr(card,k) == '' for k in ('company','city','salary','experience','education'))
    assert card.employment_type == 'unknown'


@pytest.mark.parametrize('href', ['https://evil.test/job_detail/abc.html','/job_detail/bad.id.html','/job_detail/a%2Fb.html','/job_detail/abc', 'https://user@127.0.0.1:8123/job_detail/abc.html'])
def test_invalid_job_url_never_becomes_a_valid_card(local_page, href):
    c = local_page('<div class="job-card-wrap"><a class="job-name" href="'+href+'">虚构岗位</a></div>')
    with pytest.raises(ValueError, match='BOSS_LIST_PARSE_FAILED'):
        search(c)


def test_missing_title_is_parse_failure(local_page):
    c = local_page(REAL_LIST.replace('Python 虚构工程师',''))
    with pytest.raises(ValueError, match='BOSS_LIST_PARSE_FAILED'):
        search(c)


def test_company_upstream_fallback_and_hidden_fields(local_page):
    c = local_page(REAL_LIST.replace('company-name', 'boss-name').replace('class="job-salary"','class="job-salary" style="display:none"'))
    card = search(c)[0]
    assert card.company == '虚构星河公司' and card.salary == ''


def test_delayed_list_and_scroll_interval(local_page):
    import json
    c = local_page('<script>setTimeout(()=>document.body.insertAdjacentHTML("beforeend",'+json.dumps(REAL_LIST)+'),250)</script>')
    assert len(search(c)) == 1
    assert c.actions[-1] == 'list_extract_new:1'


def test_explicit_empty_requires_visible_reliable_marker(local_page):
    c = local_page('<div data-search-empty>暂无相关职位</div>')
    assert search(c) == [] and c.list_state == 'confirmed_end' and c.actions[-1] == 'list_extract_new:0'
    assert not any(a.startswith('list_advance:') for a in c.actions)


@pytest.mark.parametrize('body', ['<div>加载中</div>', '<div data-search-empty>未知状态</div>', '<div data-search-empty style="display:none">暂无相关职位</div>'])
def test_blank_or_unreliable_empty_is_timeout(local_page, body):
    c = local_page(body, timeout=.6)
    assert search(c) == [] and c.list_state == 'no_progress'
    assert not any(a.startswith('list_extract_new:') for a in c.actions)


@pytest.mark.parametrize('text,signal', [('验证码','captcha'),('登录失效','login_required'),('操作频繁','rate_limit'),('账号异常','account_abnormal'),('今日访问已达上限','daily_limit')])
def test_safety_before_extraction_or_scroll(local_page, text, signal):
    c = local_page(f'<div>{text}</div>' + REAL_LIST)
    with pytest.raises(SafetySignal, match=signal):
        search(c)
    assert not any(a.startswith(('scroll:', 'list_advance:', 'list_extract_new:')) for a in c.actions)


def test_safety_appearing_during_wait_stops(local_page):
    c = local_page('<script>setTimeout(()=>document.body.innerText="操作频繁",50)</script>')
    with pytest.raises(SafetySignal, match='rate_limit'):
        search(c)


def test_stop_callback_prevents_navigation(local_page):
    c = local_page(REAL_LIST)
    assert c.wait(0, lambda: True)
    with pytest.raises(RuntimeError, match='COLLECTION_STOPPED'):
        search(c)
    assert c._page.url == 'about:blank'


def test_detail_real_delayed_jd_and_invalid_body(local_page):
    import json
    c = local_page('<div class="job-sec-text">加载中</div><script>setTimeout(()=>document.querySelector(".job-sec-text").innerText='+json.dumps(JD)+',100)</script>')
    detail = c.detail('synthetic_123-abc')
    assert detail.raw_text == JD and detail.acquired_at


def test_detail_loading_timeout_and_id_validation(local_page):
    c = local_page('<div class="job-sec-text">职位描述</div>', timeout=.3)
    with pytest.raises(ValueError, match='INVALID_JOB_ID'):
        c.detail('../bad')
    with pytest.raises(TimeoutError, match='BOSS_DETAIL_NOT_READY'):
        c.detail('synthetic')


def test_original_fixture_scripts_keep_fields_and_body(local_page):
    c = local_page((ROOT/'tests/fixtures/stage3/list.html').read_text(encoding='utf-8'))
    cards = search(c)
    assert len(cards) == 3 and cards[0].employment_type == 'full_time'
    assert cards[0].stable_job_id == 'fixture-python-001'
    c._page.set_content((ROOT/'tests/fixtures/stage3/detail.html').read_text(encoding='utf-8'))
    assert '岗位职责' in c._page.evaluate(DETAIL_EXTRACT_SCRIPT)['raw_text']


def test_verifier_static_budget_and_no_raw_persistence():
    tree = ast.parse((TASK / 'verify_boss.py').read_text(encoding='utf-8'))
    attrs = [n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
    assert attrs.count('list_batch') == 1 and attrs.count('detail') == 1
    assert not set(attrs) & {'reload','click','screenshot','content','body','headers','post','request_gc'}
    assert not [n for n in ast.walk(tree) if isinstance(n, (ast.For, ast.While)) and any(isinstance(v, ast.Call) and isinstance(v.func, ast.Attribute) and v.func.attr in {'list_batch','detail'} for v in ast.walk(n))]
    spec = importlib.util.spec_from_file_location('verifier_offline', TASK/'verify_boss.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    c = module.VerificationConnector()
    denied = FakeRoute('https://unapproved.test/sdk.js')
    c._route(denied)
    allowed = FakeRoute('https://static.zhipin.com/arbitrary-new-chunk.js')
    c._route(allowed)
    assert denied.aborts and allowed.continued == 1 and not c._navigation_signal
    meta = module.metadata(SimpleNamespace(url='https://www.zhipin.com/wapi/zpgeek/search/joblist.json?token=private', resource_type='xhr',method='POST'))
    assert meta[1] == '/wapi/zpgeek/search/joblist.json' and 'private' not in str(meta)
    meta = module.metadata(SimpleNamespace(url='https://www.zhipin.com/job_detail/private-id.html?token=secret',resource_type='document',method='GET'))
    assert meta[1] == '/job_detail/:job.html'


@pytest.fixture
def verifier():
    spec = importlib.util.spec_from_file_location('verifier_r1_offline', TASK/'verify_boss.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_two_visible_detail_nodes_ignore_hidden_and_match_proof(local_page, verifier):
    first = '岗位职责：负责本地虚构接口开发、测试和数据验证。'
    second = '岗位要求：熟悉 Python 数据处理，能够记录可靠验证结果。'
    c = local_page('<div class="job-sec-text">'+first+'</div>'
                   '<div class="job-sec-text" style="display:none">隐藏正文不应输出</div>'
                   '<div class="job-sec-text" style="visibility:hidden">另一隐藏正文</div>'
                   '<div class="job-sec-text">'+second+'</div><div class="job-sec-text"></div>')
    detail = c.detail('synthetic')
    assert detail.raw_text == first + '\n' + second
    proof = c._page.evaluate(verifier.DETAIL_PROOF, detail.raw_text)
    assert proof['raw_matches_body'] and proof['visible_body_nodes'] == 3
    assert proof['body_length'] == len(detail.raw_text)
    assert '隐藏' not in detail.raw_text


@pytest.mark.parametrize('message,category', [
    ('Execution context was destroyed, most likely because of a navigation.', 'execution_context_destroyed'),
    ('Target page, context or browser has been closed', 'target_closed'),
    ('Timeout 15000ms exceeded.', 'timeout'),
    ('Undocumented failure', 'unknown'),
])
def test_playwright_error_classification_sanitizes_message_and_frames(verifier, message, category):
    import json
    from playwright.sync_api import Error as PlaywrightError
    secret = 'PRIVATE_SENTINEL_JD'
    try:
        raise PlaywrightError(message + ' https://user:password@private.test/job_detail/private-id.html?token='+secret)
    except Exception as exc:
        chain = verifier.describe_exception(exc)
    assert chain[0]['category'] == category and chain[0]['type'] == 'PlaywrightError'
    assert chain[0]['frames'][-1]['file'] == 'tests/collection/test_boss_list_adapter.py'
    assert chain[0]['frames'][-1]['line'] > 0
    serialized = json.dumps(chain)
    for private in (secret, 'private.test', 'password', 'private-id', 'token=', message, str(ROOT)):
        assert private not in serialized
    assert all(set(frame) == {'file','function','line'} for frame in chain[0]['frames'])


@pytest.mark.parametrize('script,expected', [
    ('navigation','navigation'), (SAFETY_SCRIPT,'safety_evaluate'),
    (LIST_EXTRACT_SCRIPT,'list_evaluate'), ('empty','empty_list_evaluate'),
    (DETAIL_EXTRACT_SCRIPT,'detail_evaluate'), ('wait','loading_wait'),
    ('window.scrollTo(0, 2000)','scroll'),
])
def test_finite_operation_localizes_fake_error_without_retry(verifier, script, expected):
    from playwright.sync_api import Error as PlaywrightError
    calls = []
    def fail(*args, **kwargs):
        calls.append('call')
        raise PlaywrightError('Execution context was destroyed ?token=PRIVATE_SENTINEL')
    raw = SimpleNamespace(goto=fail, evaluate=fail, wait_for_timeout=fail)
    diagnostics = verifier.Diagnostics()
    page = verifier.DiagnosticPage(raw, diagnostics)
    try:
        if script == 'navigation':
            page.goto('https://private.test/?token=PRIVATE_SENTINEL')
        elif script == 'wait':
            page.wait_for_timeout(200)
        else:
            page.evaluate(verifier.EMPTY_LIST_SCRIPT if script == 'empty' else script)
    except Exception as exc:
        diagnostics.primary(exc)
    assert diagnostics.primary_failure['operation'] == expected
    assert diagnostics.primary_failure['chain'][0]['category'] == 'execution_context_destroyed'
    assert calls == ['call']
    assert 'PRIVATE_SENTINEL' not in str(diagnostics.snapshot())


@pytest.mark.parametrize('primary_fails', [True, False])
def test_cleanup_never_masks_primary_or_turns_failure_to_success(verifier, primary_fails):
    import json
    from playwright.sync_api import Error as PlaywrightError
    calls = []
    def page_close():
        calls.append('page_close')
        raise PlaywrightError('Target page, context or browser has been closed ?token=PRIVATE_SENTINEL')
    class OfflineConnector(verifier.VerificationConnector):
        def __enter__(self):
            return self
    connector = OfflineConnector()
    connector._page = SimpleNamespace(close=page_close)
    connector._browser = SimpleNamespace(close=lambda: calls.append('browser_close'))
    connector._playwright = SimpleNamespace(stop=lambda: calls.append('playwright_stop'))
    def operation():
        calls.append('operation')
        connector.diagnostics.operation = 'safety_evaluate'
        if primary_fails:
            raise PlaywrightError('Execution context was destroyed https://private.test?token=PRIVATE_SENTINEL')
    clean = verifier.run_owned_session(connector, operation)
    snapshot = connector.diagnostics.snapshot()
    assert clean is False
    assert calls == ['operation', 'page_close', 'browser_close', 'playwright_stop']
    assert snapshot['cleanup_failures'][0]['operation'] == 'cleanup_page'
    cleanup_chain = snapshot['cleanup_failures'][0]['chain']
    assert cleanup_chain[0]['category'] == 'target_closed'
    if primary_fails:
        assert snapshot['primary_failure']['operation'] == 'safety_evaluate'
        assert snapshot['primary_failure']['chain'][0]['category'] == 'execution_context_destroyed'
        assert len(cleanup_chain) == 2 and cleanup_chain[1]['relation'] == 'context'
    else:
        assert snapshot['primary_failure'] is None and len(cleanup_chain) == 1
    encoded = json.dumps(snapshot)
    assert all(private not in encoded for private in ('PRIVATE_SENTINEL','private.test',str(ROOT)))
    if primary_fails:
        output = Path(os.environ['JOB_WORKBENCH_TASK_ROOT'])/'evidence/fake-prior-primary-cleanup.json'
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(encoded, encoding='utf-8')


def test_exception_chain_unknown_type_timeout_and_private_frame_are_bounded(verifier):
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
    class PRIVATE_SENTINEL_EXCEPTION(Exception):
        pass
    private_filename = str(ROOT/'work/PRIVATE_SENTINEL_FILE.py')
    code = compile("raise PRIVATE_SENTINEL_EXCEPTION('PRIVATE_SENTINEL_MESSAGE')", private_filename, 'exec')
    try:
        try:
            exec(code, {'PRIVATE_SENTINEL_EXCEPTION':PRIVATE_SENTINEL_EXCEPTION})
        except Exception as cause:
            raise PlaywrightTimeoutError('Timeout 15000ms exceeded. ?token=PRIVATE_SENTINEL') from cause
    except Exception as exc:
        chain = verifier.describe_exception(exc)
    assert chain[0]['category'] == 'timeout'
    assert chain[1]['relation'] == 'cause' and chain[1]['type'] == 'unknown'
    assert 'PRIVATE_SENTINEL' not in str(chain)
    assert len(chain) <= 4 and all(len(node['frames']) <= 8 for node in chain)
