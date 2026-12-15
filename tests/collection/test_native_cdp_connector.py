from __future__ import annotations

import hashlib
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import threading
import time
from urllib.request import urlopen

import pytest

pytestmark = pytest.mark.slow

from backend.collection.connectors.native_cdp import ConnectorTerminalError, NativeChromeConnector, verified_node
from backend.collection.connectors.fixture import SafetySignal
from backend.collection import runner
from backend.collection.runner import CollectionRunner
from backend.preparation.service import PreparationService
from tests.support.collection_fixtures import repository, search, settings, valid_detail

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = Path(os.environ['JOB_WORKBENCH_RUNTIME_ROOT'])
BROWSER = ROOT / 'work/environment/browsers/chromium-1243/chrome-win64/chrome.exe'


class Pages(BaseHTTPRequestHandler):
    signal = ''
    redirect = ''
    requests = []

    def do_GET(self):
        type(self).requests.append(self.path)
        if self.path.startswith('/web/geek/job'):
            if type(self).redirect:
                self.send_response(302)
                self.send_header('Location',type(self).redirect)
                self.end_headers()
                return
            body = f"<div>{type(self).signal}</div>" if type(self).signal else """<div data-test-filters><input data-search-keyword value='Python'><span data-selected-city='广州'>广州</span><span data-search-filter='jobType' data-filter-code='1901' data-selected='true'>全职</span></div>
              <article data-job-card data-job-id='native-001' data-job-type='full_time'>
              <a href='/job_detail/native-001.html'>岗位</a><span data-title>Python 后端工程师</span>
              <span data-company>虚构星河科技有限公司</span><span data-city>广州</span>
              <span data-salary>8-15K</span><span data-experience>3-5年</span><span data-education>本科</span></article>"""
        elif self.path == '/job_detail/native-001.html':
            body = '<div data-job-detail>'+valid_detail()+'</div>'
        else:
            self.send_error(404)
            return
        data = ('<html><body>'+body+'</body></html>').encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


def targets(cdp):
    with urlopen(cdp+'/json/list', timeout=2) as response:
        rows = json.load(response)
    classified = [{'id':row['id'], 'type':row['type'], 'url_class':
                   'blank' if row.get('url') == 'about:blank' else
                   'local_fixture' if row.get('url','').startswith('http://127.0.0.1:') else 'other'} for row in rows]
    print(json.dumps({'stage':'typed_targets','targets':classified}))
    return {row['id'] for row in rows if row['type'] == 'page'}


def assert_owned_cleanup(connector, cdp, before):
    receipt=connector.cleanup_receipt
    print(json.dumps({'stage':'cleanup_receipt','owned_id':connector._owned_target_id,'receipt':receipt,'cleanup_error':connector.cleanup_error}))
    assert receipt and receipt['owned_closed'] is True and receipt['transport_closed'] is True
    assert receipt['target_id'] == connector._owned_target_id and receipt['state']=='absent'
    end=time.monotonic()+2
    while True:
        after=targets(cdp)
        if after==before and connector._owned_target_id not in after:
            break
        assert time.monotonic()<end, 'owned page or unexpected extra page persisted; typed targets recorded'
        time.sleep(.05)


@pytest.fixture(scope='module')
def local_browser(tmp_path_factory):
    profile = tmp_path_factory.mktemp('owned-chromium-profile')
    server = ThreadingHTTPServer(('127.0.0.1', 0), Pages)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    process = subprocess.Popen([
        str(BROWSER), f'--user-data-dir={profile}', '--remote-debugging-port=0',
        '--headless=new', '--no-first-run', '--no-sandbox', '--disable-background-networking',
        '--disable-component-update', '--disable-sync', '--disable-default-apps',
        '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost', 'about:blank',
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    print(json.dumps({'stage':'own_chromium_spawn','chrome_pid':process.pid,'python_pid':os.getpid()}))
    watchdog = threading.Timer(100, process.kill)
    watchdog.daemon = True
    watchdog.start()
    try:
        active = profile / 'DevToolsActivePort'
        deadline = time.monotonic()+10
        while not active.exists() and time.monotonic()<deadline:
            assert process.poll() is None
            time.sleep(.05)
        assert active.exists()
        port = int(active.read_text().splitlines()[0])
        cdp = f'http://127.0.0.1:{port}'
        yield cdp, f'http://127.0.0.1:{server.server_port}'
    finally:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=1)
        watchdog.cancel()
        server.shutdown()
        worker.join(timeout=2)
        server.server_close()
        print(json.dumps({'stage':'own_chromium_cleanup','chrome_pid':process.pid,'exit_code':process.returncode}))


def test_manifest_path_hash_missing_and_injection_boundaries(tmp_path, monkeypatch):
    from backend.collection.connectors import native_cdp
    assert verified_node().name == 'node.exe'
    config = tmp_path / 'config'
    config.mkdir()
    binary = tmp_path / 'fake-node.exe'
    binary.write_bytes(b'synthetic executable not run')
    manifest = config / 'environment-manifest.json'
    entry = {'version':'24.21.0','path':'fake-node.exe','executable_sha256':hashlib.sha256(binary.read_bytes()).hexdigest()}
    manifest.write_text(json.dumps({'node':entry}))
    assert verified_node(tmp_path) == binary
    entry['executable_sha256'] = '0'*64
    manifest.write_text(json.dumps({'node':entry}))
    with pytest.raises(ValueError, match='NODE_HASH_MISMATCH'):
        verified_node(tmp_path)
    entry['path'] = '../outside.exe'
    manifest.write_text(json.dumps({'node':entry}))
    with pytest.raises(ValueError, match='PATH_OUTSIDE_PROJECT'):
        verified_node(tmp_path)
    entry['path'] = 'missing.exe'
    manifest.write_text(json.dumps({'node':entry}))
    monkeypatch.setattr(native_cdp, '_system_node_candidates', lambda *_a, **_kw: [])
    with pytest.raises(ValueError, match='NODE_ENVIRONMENT_INVALID'):
        verified_node(tmp_path)
    for endpoint in ('http://example.test:9222', 'http://127.0.0.1', 'http://u@127.0.0.1:1', 'http://127.0.0.1:1/path'):
        with pytest.raises(ValueError, match='LOOPBACK_CDP_REQUIRED'):
            NativeChromeConnector(endpoint)


def test_native_cdp_collection_works_via_system_node_fallback(local_browser, tmp_path, monkeypatch):
    from backend.collection.connectors import native_cdp

    cdp, origin = local_browser
    before = targets(cdp)
    real_node = verified_node()
    clean_project = tmp_path / 'clean-zip-root'
    (clean_project / 'config').mkdir(parents=True)
    (clean_project / 'config' / 'environment-manifest.json').write_text(
        (ROOT / 'config' / 'environment-manifest.json').read_text(encoding='utf-8'),
        encoding='utf-8',
    )
    monkeypatch.setattr(native_cdp, '_system_node_candidates', lambda *_a, **_kw: [real_node])
    fallback_binary = native_cdp.verified_node(clean_project)
    assert fallback_binary == real_node

    monkeypatch.setattr(native_cdp, 'verified_node', lambda *_a, **_kw: fallback_binary)
    with NativeChromeConnector(cdp, _test_origin=origin, delay_multiplier=1) as connector:
        cards = connector.list_batch(1, search())
        assert len(cards) == 1
        assert cards[0].stable_job_id == 'native-001'
        detail = connector.detail('native-001')
        assert detail.raw_text
    assert_owned_cleanup(connector, cdp, before)


def test_production_runner_native_list_detail_cleaning(local_browser, tmp_path, monkeypatch):
    cdp, origin = local_browser
    assert runner.ChromeConnector is NativeChromeConnector
    before = targets(cdp)
    seen = []
    class TrackingConnector(NativeChromeConnector):
        def __exit__(self,*args):
            assert repo.task(task_id)['status']=='running', 'completed must follow successful cleanup'
            return super().__exit__(*args)
    def make_connector(url, **kwargs):
        assert callable(kwargs['stopped'])
        connector = TrackingConnector(url, _test_origin=origin, **kwargs)
        seen.append(connector)
        return connector
    monkeypatch.setattr(runner, 'ChromeConnector', make_connector)
    monkeypatch.setenv('NODE_OPTIONS','--invalid-injected-option')
    monkeypatch.setenv('NODE_PATH',str(tmp_path / 'untrusted'))
    repo = repository(tmp_path)
    task_id = repo.create_task('local-basic', {**search(), 'connector_mode':'chrome','cdp_url':cdp}, settings(max_batches_per_combo=1,delay_multiplier=1))
    task = CollectionRunner(repo, PreparationService(repo.path)).run(task_id)
    assert task['status'] == 'completed', (task['stop_reason'],task['cursor'])
    assert task['counts']['detail_success'] == 1
    assert len(repo.results(task_id)) == 1
    assert task['counts']['batches'] == 1
    assert seen[0]._process.poll() is not None
    assert 'list_navigate:initial' in seen[0].actions and 'list_extract_new:1' in seen[0].actions
    assert any('city=101280100' in u and 'query=Python' in u and 'page=' not in u for u in Pages.requests)
    assert_owned_cleanup(seen[0],cdp,before)


@pytest.mark.parametrize('text,signal', [('验证码','captcha'),('请先登录','login_required'),('操作频繁','rate_limit'),('账号异常','account_abnormal'),('今日访问上限','daily_limit')])
def test_real_dom_safety_stops_without_retry(local_browser, text, signal):
    cdp, origin = local_browser
    before = targets(cdp)
    Pages.signal = text
    try:
        with NativeChromeConnector(cdp, _test_origin=origin, delay_multiplier=1) as connector:
            with pytest.raises(SafetySignal, match=signal):
                connector.list_batch(1,search())
            assert not any(a.startswith(('scroll:', 'list_extract', 'list_advance')) for a in connector.actions)
        assert_owned_cleanup(connector,cdp,before)
    finally:
        Pages.signal = ''


def test_native_ipc_cancel_inflight_js_and_preserve_user_tab(local_browser):
    cdp, origin = local_browser
    before = targets(cdp)
    event = threading.Event()
    with NativeChromeConnector(cdp, _test_origin=origin) as connector:
        connector.wait(0, event.is_set)
        timer = threading.Timer(.2,event.set)
        timer.start()
        started = time.monotonic()
        try:
            with pytest.raises(RuntimeError, match='COLLECTION_STOPPED'):
                connector._rpc('evaluate',{'script':'() => { while(true) {} }'},time.monotonic()+10)
        finally:
            timer.cancel()
        assert time.monotonic()-started < 2
        assert connector._process.poll() is not None
    assert_owned_cleanup(connector,cdp,before)


def test_native_ipc_timeout_and_stdin_eof_cleanup(local_browser):
    cdp, origin = local_browser
    before = targets(cdp)
    with NativeChromeConnector(cdp, _test_origin=origin) as connector:
        started = time.monotonic()
        with pytest.raises(ConnectorTerminalError, match='IPC_TIMEOUT'):
            connector._rpc('evaluate',{'script':'() => { while(true) {} }'},time.monotonic()+.2)
        assert time.monotonic()-started < 2
    assert_owned_cleanup(connector,cdp,before)
    with NativeChromeConnector(cdp, _test_origin=origin) as connector:
        connector._process.stdin.close()
        connector._process.wait(timeout=5)
    assert_owned_cleanup(connector,cdp,before)


def test_context_destroyed_retries_one_read_only_with_same_budget(monkeypatch):
    c = NativeChromeConnector('http://127.0.0.1:1234')
    calls = []
    def rpc(op, params, deadline):
        calls.append((op,params['script'],deadline))
        if len(calls) == 1:
            raise RuntimeError('CONTEXT_DESTROYED')
        return 'ok'
    monkeypatch.setattr(c,'_rpc',rpc)
    deadline = time.monotonic()+1
    assert c._read('() => 1',deadline) == 'ok'
    assert len(calls)==2 and calls[0] == calls[1]
    def destroyed(*args):
        raise RuntimeError('CONTEXT_DESTROYED')
    monkeypatch.setattr(c,'_rpc',destroyed)
    with pytest.raises(RuntimeError,match='CONTEXT_DESTROYED'):
        c._read('() => 1',deadline)
    c._context_retry_used=False
    with pytest.raises(RuntimeError,match='CONTEXT_DESTROYED'):
        c._read('() => window.scrollBy(0,2000)',deadline,retry=False)


def test_runner_pause_retains_user_status(local_browser,tmp_path,monkeypatch):
    cdp, origin = local_browser
    before = targets(cdp)
    seen=[]
    def factory(url,**kw):
        c=NativeChromeConnector(url,_test_origin=origin,**kw)
        seen.append(c)
        return c
    monkeypatch.setattr(runner,'ChromeConnector',factory)
    repo=repository(tmp_path)
    task_id=repo.create_task('local-basic',{**search(),'connector_mode':'chrome','cdp_url':cdp},settings(max_batches_per_combo=1,delay_multiplier=1))
    timer=threading.Timer(.7,lambda:repo.set_status(task_id,'paused','user_paused'))
    timer.start()
    try:
        result=CollectionRunner(repo,PreparationService(repo.path)).run(task_id)
    finally:
        timer.cancel()
    assert result['status']=='paused' and result['stop_reason']=='user_paused'
    assert_owned_cleanup(seen[0],cdp,before)


@pytest.mark.parametrize('destination,signal',[('/web/user/login','login_required'),('/captcha/verify','captcha')])
def test_real_navigation_safety(local_browser,destination,signal):
    cdp,origin=local_browser
    before=targets(cdp)
    Pages.redirect=''
    try:
        with NativeChromeConnector(cdp,_test_origin=origin,delay_multiplier=1) as c:
            c._navigate(origin+'/web/geek/job',time.monotonic()+5)
            Pages.redirect=destination
            with pytest.raises(SafetySignal,match=signal):
                c.list_batch(1,search())
        assert_owned_cleanup(c,cdp,before)
    finally:
        Pages.redirect=''


def test_real_cdp_context_replacement_retries_only_read(local_browser):
    cdp,origin=local_browser
    before=targets(cdp)
    with NativeChromeConnector(cdp,_test_origin=origin) as baseline:
        pass
    assert_owned_cleanup(baseline,cdp,before)
    print(json.dumps({'stage':'normal_close_trace','diagnostics':baseline.diagnostics}))
    c=NativeChromeConnector(cdp,_test_origin=origin)
    try:
        with c:
            deadline=time.monotonic()+5
            c._navigate(origin+'/web/geek/jobs',deadline)
            script="""() => {
          if(location.search.includes('replaced=1')) return 'replacement-read';
          setTimeout(() => location.replace('/web/geek/jobs?replaced=1'), 0);
          return new Promise(r => setTimeout(() => r('old-context'),1000));
            }"""
            assert c._read(script,deadline)=='replacement-read'
            assert c._context_retry_used is True
            assert sum(item.get('source')=='context_retry_confirmed' for item in c.diagnostics)==1
        assert_owned_cleanup(c,cdp,before)
    finally:
        print(json.dumps({'stage':'context_replacement_trace','owned_id':c._owned_target_id,'diagnostics':c.diagnostics,'receipt':c.cleanup_receipt,'cleanup_error':c.cleanup_error}))


def test_request_saturation_allows_local_navigation_and_preserves_safety_stop(local_browser):
    cdp,origin=local_browser
    before=targets(cdp)
    c=NativeChromeConnector(cdp,_test_origin=origin)
    try:
        with pytest.raises(SafetySignal, match='captcha'):
            with c:
                addresses = [f'{origin}/synthetic/{i}' for i in range(2002)]
                for address in addresses:
                    assert c._event({'event': 'request', 'url': address})
                    assert c._event({'event': 'blocked', 'url': address})
                boundary_address = origin + '/' + 'a' * (4095 - len(origin))
                assert c._event({'event': 'blocked', 'url': boundary_address})
                with pytest.raises(RuntimeError, match='IPC_MESSAGE_SIZE'):
                    c._event({'event': 'blocked', 'url': boundary_address + 'a'})
                assert c.blocked_requests == addresses[3:] + [boundary_address]
                assert c.blocked_request_count == 2003
                deadline = time.monotonic() + 5
                c._navigate(origin+'/web/geek/job', deadline)
                assert c._read('() => document.querySelector("[data-job-card]").dataset.jobId', deadline) == 'native-001'
                assert c.request_count > 2002 and len(c.requests) == 2000
                assert addresses[2] not in c.requests
                assert origin+'/web/geek/job' in c.requests
                Pages.signal = '<input aria-label="验证码">'
                c._navigate(origin+'/web/geek/job?fixture=safety', deadline)
                c._pause(1, deadline)
        assert c.terminal_error is None
        assert c.cleanup_error is None
        assert_owned_cleanup(c, cdp, before)
    finally:
        Pages.signal = ''


def test_prebound_initialization_stop_and_runner_cleanup_failure(tmp_path,monkeypatch):
    with pytest.raises(RuntimeError,match='COLLECTION_STOPPED'):
        with NativeChromeConnector('http://127.0.0.1:1',stopped=lambda:True):
            pass
    from backend.collection.connectors.fixture import InMemoryFixtureConnector
    class BadCleanup(InMemoryFixtureConnector):
        def __exit__(self,*args):
            raise RuntimeError('CDP_CLEANUP_UNCONFIRMED')
    monkeypatch.setattr(runner,'ChromeConnector',lambda url,**kw:BadCleanup('local-basic'))
    repo=repository(tmp_path)
    tid=repo.create_task('local-basic',{**search(),'connector_mode':'chrome','cdp_url':'http://127.0.0.1:1'},settings(max_batches_per_combo=1,delay_multiplier=1))
    result=CollectionRunner(repo,PreparationService(repo.path)).run(tid)
    assert result['status']=='failed'


def test_prebound_stop_during_version_request_is_prompt():
    requested=threading.Event()
    class SlowVersion(BaseHTTPRequestHandler):
        def do_GET(self):
            requested.set()
            time.sleep(.6)
            try:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{}')
            except OSError:
                pass
        def log_message(self,*_):
            pass
    server=ThreadingHTTPServer(('127.0.0.1',0),SlowVersion)
    worker=threading.Thread(target=server.serve_forever,daemon=True)
    worker.start()
    event=threading.Event()
    c=NativeChromeConnector(f'http://127.0.0.1:{server.server_port}',stopped=event.is_set)
    def stop_after_request():
        if requested.wait(timeout=3):
            time.sleep(.1)
            event.set()
    stopper=threading.Thread(target=stop_after_request,daemon=True)
    started=time.monotonic()
    stopper.start()
    try:
        with pytest.raises(RuntimeError,match='COLLECTION_STOPPED'):
            with c:
                pytest.fail('initialization should have stopped')
        assert time.monotonic()-started<2
        assert c.cleanup_receipt['state']=='not_created' and c.cleanup_receipt['owned_closed'] is True
        assert c._process.poll()==0
    finally:
        stopper.join(timeout=1)
        server.shutdown()
        worker.join(timeout=2)
        server.server_close()


@pytest.mark.parametrize('mode,expected',[('null','IPC_PROTOCOL_ERROR'),('oversize','IPC_MESSAGE_SIZE'),('wrong_id','IPC_PROTOCOL_ERROR')])
def test_python_invalid_child_protocol_keeps_first_error_and_fails_cleanup(tmp_path,monkeypatch,mode,expected):
    from backend.collection.connectors import native_cdp
    script=tmp_path/'synthetic-protocol.mjs'
    output="'null\\n'" if mode=='null' else "'x'.repeat(2*1024*1024+1)" if mode=='oversize' else "JSON.stringify({id:999,result:{connected:true}})+'\\n'"
    script.write_text("process.stdin.once('data',()=>{process.stdout.write("+output+",()=>process.exit(0));});",encoding='utf-8')
    original=native_cdp.guarded_project_path
    def path_for_test(root,requested,*args,**kwargs):
        return script if Path(requested).name=='native_cdp_runtime.mjs' else original(root,requested,*args,**kwargs)
    monkeypatch.setattr(native_cdp,'guarded_project_path',path_for_test)
    c=NativeChromeConnector('http://127.0.0.1:1')
    start=time.monotonic()
    with pytest.raises(RuntimeError,match=expected) as caught:
        with c:
            pytest.fail('invalid child protocol must fail')
    assert time.monotonic()-start<2
    assert c.cleanup_error=='CDP_CLEANUP_UNCONFIRMED'
    assert 'CDP_CLEANUP_UNCONFIRMED' in getattr(caught.value,'__notes__',[])
    assert c._process.poll() is not None


@pytest.mark.parametrize('pause_first',[False,True])
def test_last_detail_disconnect_cleanup_unknown_cannot_complete(tmp_path,monkeypatch,pause_first):
    from backend.collection.connectors.fixture import InMemoryFixtureConnector
    repo=repository(tmp_path)
    tid=repo.create_task('local-basic',{**search(),'connector_mode':'chrome','cdp_url':'http://127.0.0.1:1'},settings(max_batches_per_combo=1,delay_multiplier=1))
    seen=[]
    class ExitedOwnedChild:
        stdin=stdout=None
        def poll(self):
            return 0
    class LastDetailDisconnect(NativeChromeConnector):
        def __enter__(self):
            self._process=ExitedOwnedChild()
            return self
        def wait(self,seconds,stopped):
            self._stopped=stopped
            return stopped()
        def list_batch(self,batch,combo):
            return InMemoryFixtureConnector('local-basic').list_batch(batch,combo)[:1]
        def _exchange(self,*args):
            self.first_error=RuntimeError('CDP_DISCONNECTED')
            raise self.first_error
        def detail(self,job_id):
            if pause_first:
                repo.set_status(tid,'paused','user_paused')
            return self._rpc('evaluate',{'script':'() => null'},time.monotonic()+1)
    def factory(url,**kwargs):
        c=LastDetailDisconnect(url,**kwargs)
        seen.append(c)
        return c
    monkeypatch.setattr(runner,'ChromeConnector',factory)
    result=CollectionRunner(repo,PreparationService(repo.path)).run(tid)
    c=seen[0]
    assert result['status']==('paused' if pause_first else 'failed')
    if pause_first:
        assert result['stop_reason']=='user_paused'
    assert result['counts']['detail_failed']==1
    assert c._closed is True and c.cleanup_error=='CDP_CLEANUP_UNCONFIRMED'
    assert str(c.first_error)=='CDP_DISCONNECTED'
    assert getattr(c.terminal_error,'__notes__',[])==['CDP_CLEANUP_UNCONFIRMED']
    with pytest.raises(RuntimeError,match='CDP_CLEANUP_UNCONFIRMED'):
        c.__exit__()


def test_single_detail_navigate_timeout_recycles_detail_tab_and_keeps_list_tab_open(local_browser, tmp_path, monkeypatch):
    from backend.collection.connectors import native_cdp

    cdp, _ = local_browser
    before = targets(cdp)
    stall_release = threading.Event()

    class SlowOnceHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith('/web/geek/job'):
                body = """<div data-test-filters><input data-search-keyword value='Python'><span data-selected-city='广州'>广州</span><span data-search-filter='jobType' data-filter-code='1901' data-selected='true'>全职</span></div>
                  <article data-job-card data-job-id='slow-001' data-job-type='full_time'>
                    <a href='/job_detail/slow-001.html'>岗位1</a><span data-title>Python 后端工程师</span>
                    <span data-company>虚构星河科技有限公司</span><span data-city>广州</span>
                    <span data-salary>10-15K</span><span data-experience>3-5年</span><span data-education>本科</span></article>
                  <article data-job-card data-job-id='fast-002' data-job-type='full_time'>
                    <a href='/job_detail/fast-002.html'>岗位2</a><span data-title>全栈工程师</span>
                    <span data-company>虚构云海科技有限公司</span><span data-city>广州</span>
                    <span data-salary>10-15K</span><span data-experience>3-5年</span><span data-education>本科</span></article>"""
            elif self.path == '/job_detail/slow-001.html':
                stall_release.wait(timeout=4.0)
                body = '<div data-job-detail>' + valid_detail() + '</div>'
            elif self.path == '/job_detail/fast-002.html':
                body = '<div data-job-detail>' + valid_detail() + '</div>'
            else:
                self.send_error(404)
                return
            data = ('<html><body>' + body + '</body></html>').encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), SlowOnceHandler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    origin = f'http://127.0.0.1:{server.server_port}'
    created = []
    try:
        repo = repository(tmp_path)
        tid = repo.create_task('local-basic', {**search(), 'connector_mode': 'chrome', 'cdp_url': cdp}, settings(max_batches_per_combo=1, delay_multiplier=1))
        monkeypatch.setattr(native_cdp.NativeChromeConnector, '_throttle', lambda *a, **kw: None)
        monkeypatch.setattr(native_cdp.NativeChromeConnector, '_pause', lambda *a, **kw: None)

        def factory(url, **kwargs):
            c = NativeChromeConnector(url, _test_origin=origin, **kwargs)
            c._detail_timeout = 0.6
            created.append(c)
            return c

        monkeypatch.setattr(runner, 'ChromeConnector', factory)
        result = CollectionRunner(repo, PreparationService(repo.path)).run(tid)
        assert result['status'] == 'completed'
        assert result['counts']['detail_failed'] == 1
        assert result['counts']['detail_success'] == 1
        assert len(repo.results(tid)) == 1
        assert any('detail_navigate_timeout:slow-001' in a for a in created[0].actions)
        assert created[0].terminal_error is None
    finally:
        stall_release.set()
        server.shutdown()
        worker.join(timeout=2)
        server.server_close()

    end = time.monotonic() + 3
    while targets(cdp) != before and time.monotonic() < end:
        time.sleep(0.05)
    assert targets(cdp) == before


def test_pause_preserves_list_tab_for_in_place_resume_and_cleans_up(local_browser, tmp_path, monkeypatch):
    from backend.collection.connectors import native_cdp
    from backend.collection.connectors.native_cdp import close_preserved_target
    from backend.collection.schemas import CreateTaskRequest
    from backend.collection.service import CollectionService

    cdp, _ = local_browser
    before = targets(cdp)
    list_navigations = []

    class ScrollableListHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith('/web/geek/job'):
                list_navigations.append(self.path)
                body = """<div data-test-filters><input data-search-keyword value='Python'><span data-selected-city='广州'>广州</span><span data-search-filter='jobType' data-filter-code='1901' data-selected='true'>全职</span></div>
                  <div class='job-list-container' style='height:80px;overflow-y:auto'>
                    <div id='cards' style='height:240px'>
                      <article data-job-card data-job-id='keep-001' data-job-type='full_time'>
                        <a href='/job_detail/keep-001.html'>岗位1</a><span data-title>Python 后端工程师</span>
                        <span data-company>虚构星河科技有限公司</span><span data-city>广州</span>
                        <span data-salary>10-15K</span><span data-experience>3-5年</span><span data-education>本科</span></article>
                    </div>
                  </div>
                  <script>
                    let appended = false;
                    document.querySelector('.job-list-container').addEventListener('scroll', () => {
                      if (appended) return;
                      appended = true;
                      const el = document.createElement('article');
                      el.setAttribute('data-job-card', '');
                      el.setAttribute('data-job-id', 'keep-002');
                      el.setAttribute('data-job-type', 'full_time');
                      el.innerHTML = "<a href='/job_detail/keep-002.html'>岗位2</a><span data-title>全栈工程师</span><span data-company>虚构云海科技有限公司</span><span data-city>广州</span><span data-salary>10-15K</span><span data-experience>3-5年</span><span data-education>本科</span>";
                      document.querySelector('#cards').appendChild(el);
                    });
                  </script>"""
            elif self.path in {'/job_detail/keep-001.html', '/job_detail/keep-002.html'}:
                body = '<div data-job-detail>' + valid_detail() + '</div>'
            else:
                self.send_error(404)
                return
            data = ('<html><body>' + body + '</body></html>').encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), ScrollableListHandler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    origin = f'http://127.0.0.1:{server.server_port}'
    seen_connectors = []
    try:
        repo = repository(tmp_path)
        svc = CollectionService(repo, PreparationService(repo.path))
        monkeypatch.setattr(native_cdp.NativeChromeConnector, '_throttle', lambda *a, **kw: None)
        monkeypatch.setattr(native_cdp.NativeChromeConnector, '_pause', lambda *a, **kw: None)

        def factory(url, **kwargs):
            c = NativeChromeConnector(url, _test_origin=origin, **kwargs)
            seen_connectors.append(c)
            return c

        monkeypatch.setattr(runner, 'ChromeConnector', factory)

        # 1. Pause after batch 1 (daily_list_limit=1) -> list tab stays preserved in Chrome
        tid = repo.create_task('local-basic', {**search(), 'connector_mode': 'chrome', 'cdp_url': cdp}, settings(max_batches_per_combo=2, delay_multiplier=1, daily_list_limit=1))
        paused = svc.run(tid)
        assert paused['status'] == 'paused' and paused['stop_reason'] == 'LIST_QUOTA_REACHED'
        preserved_id = seen_connectors[-1]._owned_target_id
        assert preserved_id and preserved_id in targets(cdp)
        assert 'owned_preserved:true' in seen_connectors[-1].actions

        # Raise daily_list_limit to 2 and continue -> reuses exact same tab in-place, NO re-navigation or extra list quota!
        from backend.db import transaction
        with transaction(repo.path) as cx:
            cfg = json.loads(cx.execute("SELECT settings_snapshot_json FROM collection_tasks WHERE id=?", (tid,)).fetchone()[0])
            cfg['daily_list_limit'] = 2
            cx.execute("UPDATE collection_tasks SET settings_snapshot_json=? WHERE id=?", (json.dumps(cfg), tid))
        resumed = svc.run(tid, continued=True)
        assert resumed['status'] == 'completed'
        assert seen_connectors[-1].reused_list_tab is True
        assert seen_connectors[-1]._owned_target_id == preserved_id
        assert len(list_navigations) == 1  # Never navigated a second time!
        assert resumed['progress']['list_used'] == 2  # Exactly 2 batches, zero wasted restore quota!
        assert len(repo.results(tid)) == 2

        end = time.monotonic() + 3
        while targets(cdp) != before and time.monotonic() < end:
            time.sleep(0.05)
        assert targets(cdp) == before  # Closed cleanly on completion!

        # 2. Pause a second task -> manually close preserved tab -> continue falls back cleanly to new tab
        tid2 = repo.create_task('local-basic', {**search(), 'connector_mode': 'chrome', 'cdp_url': cdp}, settings(max_batches_per_combo=2, delay_multiplier=1, daily_list_limit=3))
        paused2 = svc.run(tid2)
        assert paused2['status'] == 'paused'
        preserved_id2 = seen_connectors[-1]._owned_target_id
        assert preserved_id2 in targets(cdp)
        assert close_preserved_target(cdp, preserved_id2, _test_origin=origin) is True
        assert preserved_id2 not in targets(cdp)

        with transaction(repo.path) as cx:
            cfg = json.loads(cx.execute("SELECT settings_snapshot_json FROM collection_tasks WHERE id=?", (tid2,)).fetchone()[0])
            cfg['daily_list_limit'] = 10
            cx.execute("UPDATE collection_tasks SET settings_snapshot_json=? WHERE id=?", (json.dumps(cfg), tid2))
        resumed2 = svc.run(tid2, continued=True)
        assert resumed2['status'] == 'completed'
        assert seen_connectors[-1].reused_list_tab is False  # Fallback opened fresh tab

        # 3. Pause a third task -> creating a new task via svc.create() automatically closes the old preserved list tab
        tid3 = repo.create_task('local-basic', {**search(), 'connector_mode': 'chrome', 'cdp_url': cdp}, settings(max_batches_per_combo=2, delay_multiplier=1, daily_list_limit=resumed2['progress']['list_used'] + 1))
        paused3 = svc.run(tid3)
        assert paused3['status'] == 'paused'
        preserved_id3 = seen_connectors[-1]._owned_target_id
        assert preserved_id3 in targets(cdp)
        created_new = svc.create(CreateTaskRequest(
            fixture_id='local-basic',
            search={**search(), 'connector_mode': 'chrome', 'cdp_url': cdp},
            settings=settings(max_batches_per_combo=2, delay_multiplier=1, daily_list_limit=resumed2['progress']['list_used'] + 2),
        ))
        end = time.monotonic() + 3
        while targets(cdp) != before and time.monotonic() < end:
            time.sleep(0.05)
        assert targets(cdp) == before

        # 4. Run the newly created task to pause -> svc.shutdown() automatically closes its preserved list tab
        paused4 = svc.run(created_new['id'])
        assert paused4['status'] == 'paused'
        preserved_id4 = seen_connectors[-1]._owned_target_id
        assert preserved_id4 in targets(cdp)
        svc.shutdown()
        end = time.monotonic() + 3
        while targets(cdp) != before and time.monotonic() < end:
            time.sleep(0.05)
        assert targets(cdp) == before
    finally:
        server.shutdown()
        worker.join(timeout=2)
        server.server_close()
