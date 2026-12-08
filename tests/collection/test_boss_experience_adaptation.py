"""Offline real-DOM regressions for BOSS selections and platform defaults."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import sync_playwright

pytestmark = pytest.mark.slow

from backend.collection.connectors import chrome, native_cdp
from backend.collection.connectors.boss import (
    LIST_EXTRACT_SCRIPT, build_search_parameters,
    filter_verification_script, require_verified_filters,
)
from backend.collection.connectors.fixture import SafetySignal
from backend.collection.schemas import SearchSnapshot
from backend.collection.search_filters import OPTIONS

ROOT = Path(__file__).resolve().parents[2]
SEARCH = dict(filter_version=2, keywords=['ai全栈'], cities=['深圳'], salary_band='10_20k',
              accepted_types=['full_time'], experience=['under_1', '1_3'],
              education=['college', 'bachelor'], company_size=['20_99', '100_499'])
FIELDS = {
    'accepted_types': ('jobType', '求职类型'),
    'salary_band': ('salary', '薪资待遇'),
    'experience': ('exp', '工作经验'),
    'education': ('degree', '学历要求'),
    'company_size': ('scale', '公司规模'),
}
DEFAULT_FILTERS = dict(accepted_types=[], salary_band=None, experience=[], education=[], company_size=[])
REQUIRED_PARAMETERS = {'query': 'ai全栈', 'city': '101280600'}
TEST_ORIGIN = 'http://127.0.0.1:18743'
HTML_CONTENT_TYPE = 'text/html; charset=utf-8'
CARD_HTML = ('<article data-job-card data-job-id="synthetic"><a href="/job_detail/synthetic.html" '
             'data-title>合成职位</a><span data-company>合成公司</span></article>')
OTHER_CONTROLS = '''<input class="search-input" value="ai全栈">
<div class="city-sel"><span class="label-text">深圳</span></div>
<div class="condition-filter-select"><ul hidden>
<li class="active" ka="sel-job-rec-jobType-1901">全职</li>
<li class="active" ka="sel-job-rec-salary-405">10-20K</li>
<li class="active" ka="sel-job-rec-degree-202">大专</li>
<li class="active" ka="sel-job-rec-degree-203">本科</li>
<li class="active" ka="sel-job-rec-scale-302">20-99人</li>
<li class="active" ka="sel-job-rec-scale-303">100-499人</li>
</ul></div>'''


@pytest.fixture(scope='module')
def page():
    manifest = json.loads((ROOT / 'config/environment-manifest.json').read_text(encoding='utf-8'))
    executable = ROOT / manifest['playwright']['executable_path']
    with executable.open('rb') as stream:
        assert hashlib.file_digest(stream, 'sha256').hexdigest() == manifest['playwright']['executable_sha256']
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True, executable_path=str(executable),
            args=['--disable-background-networking', '--host-resolver-rules=MAP * ~NOTFOUND'],
        )
        context = browser.new_context(service_workers='block')
        context.route('**/*', lambda route: route.abort('blockedbyclient'))
        p = context.new_page()
        p.route(f'{TEST_ORIGIN}/fixture', lambda route: route.fulfill(body='<body></body>', content_type=HTML_CONTENT_TYPE))
        p.goto(f'{TEST_ORIGIN}/fixture')
        p.unroute(f'{TEST_ORIGIN}/fixture')
        yield p
        context.close()
        browser.close()


@pytest.fixture
def controls(page):
    actual = (ROOT / 'tests/fixtures/collection/boss-experience-control.html').read_text(encoding='utf-8')
    page.set_content(OTHER_CONTROLS + actual + CARD_HTML)
    return page


def select(page, codes):
    page.evaluate('''codes => document.querySelectorAll('[ka*="-exp-"]').forEach(e=>e.classList.toggle('active',codes.includes(e.getAttribute('ka').split('-').pop())))''', codes)


def verify(page, **search_delta):
    return page.evaluate(filter_verification_script({**SEARCH, **search_delta}))


def render_controls(page, **search_delta):
    search = {**SEARCH, **search_delta}
    html = ['<input class="search-input" value="ai全栈"><span class="city-label">深圳</span>']
    for field, (dom_field, title) in FIELDS.items():
        wanted = search[field]
        values = [wanted] if isinstance(wanted, str) else wanted or []
        if not values:
            continue
        count = f'<span> ({len(values)})</span>'
        html.append(f'<div class="condition-filter-select"><div class="current-select">'
                    f'<span class="placeholder-text">{title}</span>{count}</div><ul hidden>')
        for value, (label, code) in OPTIONS[field].items():
            css = ' class="active"' if value in values else ''
            html.append(f'<li{css} ka="sel-job-rec-{dom_field}-{code}">{label}</li>')
        html.append('</ul></div>')
    page.set_content(''.join(html) + CARD_HTML)


def test_actual_hidden_multi_controls_match_exactly(controls):
    assert controls.locator('[data-search-filter]').count() == 0
    assert controls.locator('[ka="sel-job-rec-exp-103"]').is_hidden()
    assert verify(controls) == dict(verified=True, mismatch=[], unverifiable=[])
    assert build_search_parameters(SEARCH, 1)['experience'] == '103,104'


@pytest.mark.parametrize('codes', [['103'], ['104'], ['103', '105'], ['103', '104', '105']])
def test_missing_wrong_or_extra_selection_fails(controls, codes):
    select(controls, codes)
    state = verify(controls)
    assert state == dict(verified=False, mismatch=['experience'], unverifiable=[])
    with pytest.raises(ValueError, match='BOSS_FILTER_MISMATCH:experience'):
        require_verified_filters(state)


def test_explicit_any_experience_requires_code_101(controls):
    assert verify(controls, experience=['any_experience'])['mismatch'] == ['experience']
    select(controls, ['101'])
    assert verify(controls, experience=[])['verified'] is True
    assert verify(controls, experience=['any_experience'])['verified'] is True
    assert build_search_parameters({**SEARCH, 'experience':['any_experience']}, 1)['experience'] == '101'


@pytest.mark.parametrize('field', FIELDS)
def test_each_empty_optional_field_omits_parameter_and_verification(page, field):
    delta = {field: DEFAULT_FILTERS[field]}
    dom_field, _ = FIELDS[field]
    parameter = 'experience' if dom_field == 'exp' else dom_field
    expected = build_search_parameters(SEARCH, 1)
    del expected[parameter]
    assert build_search_parameters({**SEARCH, **delta}, 1) == expected

    render_controls(page)
    options = page.locator(f'[ka*="-{dom_field}-"].active')
    assert options.count() > 0
    assert verify(page, **delta) == dict(verified=True, mismatch=[], unverifiable=[])
    options.evaluate_all('(nodes) => nodes.forEach(e => e.classList.remove("active"))')
    assert verify(page, **delta) == dict(verified=True, mismatch=[], unverifiable=[])
    render_controls(page, **delta)
    assert page.locator(f'[ka*="-{dom_field}-"]').count() == 0
    assert verify(page, **delta) == dict(verified=True, mismatch=[], unverifiable=[])


@pytest.mark.parametrize('delta,parameters', [
    ({}, {}),
    ({'accepted_types': ['full_time']}, {'jobType': '1901'}),
    ({'company_size': ['20_99']}, {'scale': '302'}),
])
def test_platform_default_combinations(page, delta, parameters):
    selection = {**DEFAULT_FILTERS, **delta}
    render_controls(page, **selection)
    assert build_search_parameters({**SEARCH, **selection}, 1) == {**REQUIRED_PARAMETERS, **parameters}
    assert verify(page, **selection) == dict(verified=True, mismatch=[], unverifiable=[])


@pytest.mark.parametrize('field,selector,wrong', [
    ('keyword', '.search-input', '(e) => e.value = "另一个关键词"'),
    ('city', '.city-label', '(e) => e.textContent = "广州"'),
])
def test_keyword_and_city_are_required_with_platform_defaults(page, field, selector, wrong):
    render_controls(page, **DEFAULT_FILTERS)
    assert verify(page, **DEFAULT_FILTERS) == dict(verified=True, mismatch=[], unverifiable=[])
    page.locator(selector).evaluate(wrong)
    assert verify(page, **DEFAULT_FILTERS) == dict(verified=False, mismatch=[field], unverifiable=[])
    page.locator(selector).evaluate('(e) => e.remove()')
    assert verify(page, **DEFAULT_FILTERS) == dict(verified=False, mismatch=[], unverifiable=[field])


def test_explicit_any_degree_requires_code_201(page):
    render_controls(page, education=['bachelor'])
    assert verify(page, education=['any_degree'])['mismatch'] == ['degree']
    render_controls(page, education=['any_degree'])
    assert verify(page, education=[])['verified'] is True
    assert verify(page, education=['any_degree'])['verified'] is True
    assert build_search_parameters({**SEARCH, 'education': ['any_degree']}, 1)['degree'] == '201'


def test_count_agrees_with_selected_codes_and_never_replaces_them(page):
    render_controls(page, experience=['under_1', '3_5'])
    assert verify(page)['mismatch'] == ['experience']
    page.locator('[ka="sel-job-rec-exp-105"]').evaluate('(e) => e.classList.remove("active")')
    assert verify(page) == dict(verified=False, mismatch=[], unverifiable=['experience'])


def test_non_option_analytics_and_inactive_options_do_not_change_selection(page):
    render_controls(page)
    page.locator('.current-select').first.evaluate('''e => e.insertAdjacentHTML('beforeend',
        '<button hidden class="active" ka="sel-job-rec-jobType-toggle"></button>')''')
    page.locator('[ka="sel-job-rec-jobType-1901"]').evaluate('''e => e.insertAdjacentHTML('afterend',
        '<li ka="sel-job-rec-jobType-unknown">待定</li>')''')
    assert verify(page) == dict(verified=True, mismatch=[], unverifiable=[])


def test_no_controls_or_url_only_does_not_pass(controls):
    controls.locator('[ka*="-exp-"]').evaluate_all('(nodes)=>nodes.forEach(e=>e.remove())')
    sanitized = controls.content()
    controls.route('http://fixture.local/**', lambda route: route.fulfill(body=sanitized, content_type=HTML_CONTENT_TYPE))
    try:
        controls.goto('http://fixture.local/web/geek/job?experience=103,104')
        assert verify(controls)['unverifiable'] == ['experience']
    finally:
        controls.unroute('http://fixture.local/**')


@pytest.mark.parametrize('bad', ['arbitrary', '103', 'under_1&experience=105'])
def test_invalid_experience_remains_rejected(bad):
    with pytest.raises(ValueError):
        SearchSnapshot.model_validate({**SEARCH, 'experience':[bad]})


class OfflineNative(native_cdp.NativeChromeConnector):
    """Production list loop with actual page JS; no CDP or external navigation."""
    def __init__(self, page, monkeypatch, ready_after=None):
        super().__init__('http://127.0.0.1:9223', _test_origin=TEST_ORIGIN)
        self.page, self.ready_after = page, ready_after
        self.clock, self.pauses, self.card_reads = 0.0, 0, 0
        monkeypatch.setattr(native_cdp, 'time', SimpleNamespace(monotonic=lambda: self.clock))

    def _navigate(self, url, deadline):
        self._safety(deadline)

    def _throttle(self, deadline):
        # Isolate the verification wait from the pre-navigation delay.
        self._safety(deadline)

    def _read(self, script, deadline, **kwargs):
        if script == LIST_EXTRACT_SCRIPT:
            self.card_reads += 1
        return self.page.evaluate(script)

    def _pause(self, seconds, deadline):
        self._safety(deadline)
        self.clock += seconds
        self.pauses += 1
        if self.pauses == self.ready_after:
            select(self.page, ['103', '104'])


def test_unready_then_ready_within_original_deadline(controls, monkeypatch):
    select(controls, [])
    connector = OfflineNative(controls, monkeypatch, ready_after=2)
    cards = connector.list_batch(1, SEARCH)
    assert connector.pauses == 2 and connector.card_reads == 1
    assert [card.stable_job_id for card in cards] == ['synthetic']
    assert connector.clock < connector._list_timeout


def test_unready_timeout_fails_before_card_read(controls, monkeypatch):
    select(controls, [])
    connector = OfflineNative(controls, monkeypatch)
    with pytest.raises(ValueError, match='^BOSS_FILTER_UNVERIFIABLE:experience$'):
        connector.list_batch(1, SEARCH)
    assert connector.pauses > 0 and connector.card_reads == 0
    assert connector.clock <= connector._list_timeout


def test_completed_partial_selection_fails_without_wait_or_card(controls, monkeypatch):
    select(controls, ['103'])
    connector = OfflineNative(controls, monkeypatch)
    with pytest.raises(ValueError, match='BOSS_FILTER_MISMATCH:experience'):
        connector.list_batch(1, SEARCH)
    assert connector.pauses == connector.card_reads == 0


def test_platform_default_experience_reads_cards_with_no_active_option(controls, monkeypatch):
    selected = controls.locator('[ka*="-exp-"].active')
    assert selected.count() == 2
    selected.evaluate_all('(nodes) => nodes.forEach(e => e.classList.remove("active"))')
    assert controls.locator('[ka*="-exp-"]').count() == 8
    connector = OfflineNative(controls, monkeypatch)
    cards = connector.list_batch(1, {**SEARCH, 'experience': []})
    assert [card.stable_job_id for card in cards] == ['synthetic']
    assert connector.pauses == 0 and connector.card_reads == 1


@pytest.mark.parametrize('outcome', ['ready', 'unverifiable', 'mismatch', 'captcha'])
def test_native_city_verification_and_safety_before_cards(page, monkeypatch, outcome):
    render_controls(page, **DEFAULT_FILTERS)
    city = page.locator('.city-label')
    city.evaluate('(e, value) => e.textContent = value', '广州' if outcome == 'mismatch' else '城市')
    connector = OfflineNative(page, monkeypatch)
    connector._list_timeout = 1.2
    advance_clock = connector._pause

    def pause(seconds, deadline):
        advance_clock(seconds, deadline)
        if outcome == 'ready' and connector.pauses == 2:
            city.evaluate('(e) => e.textContent = "深圳"')
        if outcome == 'captcha':
            page.locator('body').evaluate('e => e.insertAdjacentHTML("beforeend", "<p>验证码</p>")')

    monkeypatch.setattr(connector, '_pause', pause)
    search = {**SEARCH, **DEFAULT_FILTERS}
    if outcome == 'ready':
        assert [card.stable_job_id for card in connector.list_batch(1, search)] == ['synthetic']
        assert connector.pauses == 2 and connector.card_reads == 1
    else:
        error = SafetySignal if outcome == 'captcha' else ValueError
        reason = 'captcha' if outcome == 'captcha' else f'BOSS_FILTER_{outcome.upper()}:city'
        with pytest.raises(error, match=f'^{reason}$'):
            connector.list_batch(1, search)
        assert connector.card_reads == 0
        if outcome == 'captcha':
            assert connector.pauses == 1 and 'safety:captcha' in connector.actions
        elif outcome == 'mismatch':
            assert connector.pauses == 0
        else:
            assert connector.pauses > 0 and connector.clock <= connector._list_timeout


def test_native_verified_blank_list_is_no_progress_without_explicit_end(page, monkeypatch):
    render_controls(page, **DEFAULT_FILTERS)
    page.locator('[data-job-card]').evaluate('(e) => e.remove()')
    connector = OfflineNative(page, monkeypatch)
    connector._list_timeout = 1.2
    assert connector.list_batch(1, {**SEARCH, **DEFAULT_FILTERS}) == []
    assert connector.card_reads > 0 and connector.list_state == 'no_progress'


def test_explicit_degree_still_requires_exact_selection(controls):
    controls.locator('[ka="sel-job-rec-degree-203"]').evaluate('(e)=>e.classList.remove("active")')
    assert verify(controls) == dict(verified=False, mismatch=['degree'], unverifiable=[])


@pytest.fixture(params=['native', 'playwright'])
def offline_list(page, monkeypatch, request):
    if request.param == 'native':
        connector = OfflineNative(page, monkeypatch)
        monkeypatch.setattr(connector, '_navigate', lambda url, deadline: page.goto(url))
        connector._list_timeout = 1.2
    else:
        connector = chrome.ChromeConnector('http://127.0.0.1:9222', _test_origin=TEST_ORIGIN)
        connector._page = page
        connector._load_timeout = 1.2
    documents, requests, reads = [], [], []
    evaluate = page.evaluate

    def record_evaluation(script, *args):
        reads.append(script)
        return evaluate(script, *args)

    def fulfill_navigation(route):
        requests.append(parse_qs(urlsplit(route.request.url).query))
        route.fulfill(body=documents.pop(0), content_type=HTML_CONTENT_TYPE)

    monkeypatch.setattr(page, 'evaluate', record_evaluation)
    pattern = f'{TEST_ORIGIN}/web/geek/job?*'
    page.route(pattern, fulfill_navigation)
    yield connector, documents, requests, reads
    page.unroute(pattern, fulfill_navigation)


@pytest.mark.parametrize('platform_type', [[], ['internship']], ids=['no-control', 'platform-selected'])
def test_full_time_then_platform_default_navigates_and_reads_cards(page, offline_list, platform_type):
    connector, documents, requests, reads = offline_list
    final = {**DEFAULT_FILTERS, 'company_size': ['20_99']}
    initial = {**final, 'accepted_types': ['full_time']}
    render_controls(page, **initial)
    documents.append(page.content())
    render_controls(page, **{**final, 'accepted_types': platform_type})
    documents.append(page.content())

    for selection in (initial, final):
        cards = connector.list_batch(1, {**SEARCH, **selection})
        assert [card.stable_job_id for card in cards] == ['synthetic']
    mandatory = {field: [value] for field, value in REQUIRED_PARAMETERS.items()}
    assert requests == [
        {**mandatory, 'jobType': ['1901'], 'scale': ['302']},
        {**mandatory, 'scale': ['302']},
    ]
    assert reads.count(LIST_EXTRACT_SCRIPT) == 2


@pytest.mark.parametrize('shown,mutation,reason', [
    (['internship'], None, 'MISMATCH'),
    ([], None, 'UNVERIFIABLE'),
    (['full_time'], '(e) => e.classList.remove("active")', 'UNVERIFIABLE'),
    (['full_time'], '(e) => e.setAttribute("aria-selected", "false")', 'UNVERIFIABLE'),
    (['full_time'], '''e => e.insertAdjacentHTML('afterend',
        '<li class="active" ka="sel-job-rec-jobType-unknown">待定</li>')''', 'UNVERIFIABLE'),
    (['full_time'], '''e => e.insertAdjacentHTML('afterend',
        '<li class="active" ka="sel-job-rec-jobType">待定</li>')''', 'UNVERIFIABLE'),
])
def test_selected_job_type_rejects_wrong_or_unknown_state_before_cards(page, offline_list, shown, mutation, reason):
    connector, documents, _, reads = offline_list
    render_controls(page, **{**DEFAULT_FILTERS, 'accepted_types': shown})
    if mutation:
        page.locator('[ka="sel-job-rec-jobType-1901"]').evaluate(mutation)
    documents.append(page.content())
    search = {**SEARCH, **DEFAULT_FILTERS, 'accepted_types': ['full_time']}
    with pytest.raises(ValueError, match=f'^BOSS_FILTER_{reason}:jobType$'):
        connector.list_batch(1, search)
    verification_reads = reads.count(filter_verification_script(search))
    assert verification_reads == 1 if reason == 'MISMATCH' else verification_reads > 1
    assert LIST_EXTRACT_SCRIPT not in reads


def test_definite_conflicts_keep_unverifiable_fields_in_stop_reason(page, monkeypatch):
    render_controls(page, salary_band=None, accepted_types=['internship'])
    page.locator('.search-input').fill('另一个关键词')
    connector = OfflineNative(page, monkeypatch)
    with pytest.raises(ValueError, match=r'^BOSS_FILTER_MISMATCH:keyword,jobType\|BOSS_FILTER_UNVERIFIABLE:salary$'):
        connector.list_batch(1, SEARCH)
    assert connector.pauses == connector.card_reads == 0
