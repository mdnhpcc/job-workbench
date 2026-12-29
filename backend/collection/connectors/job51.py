"""Read-only 51job (前程无忧) connectors (Node 22+ native WebSocket CDP same-origin fetch & offline fixture)."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
import json
import math
import random
import re
import time
from urllib.parse import urlencode

from backend.collection.connectors.boss import interruptible_wait
from backend.collection.connectors.fixture import SafetySignal
from backend.collection.connectors.native_cdp import (
    CollectionStopped,
    ConnectorTerminalError,
    JobUnavailableError,
    NativeChromeConnector,
    RecoverableCollectionInterruption,
)
from backend.collection.filters import normalize_city
from backend.collection.identity import extract_job51_job_id, normalize_job_url
from backend.collection.job51_cities import SNAPSHOT_JOB51_CITY_CODE, job51_city_code
from backend.collection.job51_filters import JOB51_FILTER_OPTIONS, JOB51_FILTER_ORDER, validate_job51_filters
from backend.collection.schemas import Card, Detail


JOB51_PAGE_SIZE = 20
JOB51_MAX_NATIVE_PAGES = 50
JOB51_FETCH_TIMEOUT_MS = 25000
JOB51_WARMUP_SECONDS = 5.0
JOB51_DEFAULT_BASE_DELAY_RANGE: tuple[float, float] = (2.0, 3.0)
JOB51_DEFAULT_CLUSTER_PAUSE_RANGE: tuple[float, float] = (20.0, 45.0)
JOB51_DEFAULT_CLUSTER_SIZE_RANGE: tuple[int, int] = (4, 7)
JOB51_DEFAULT_MAX_RPM = 30
JOB51_DEFAULT_TRANSIENT_RETRIES = 2
JOB51_DEFAULT_TRANSIENT_RETRY_DELAYS: tuple[float, ...] = (2.0, 4.0)
JOB51_UI_ACTION_DELAY_SECONDS: float = 0.25
JOB51_UI_LOAD_TIMEOUT_SECONDS: float = 15.0
JOB51_UI_POLL_INTERVAL_SECONDS: float = 0.25

JOB51_UI_GROUP_TITLES: dict[str, str] = {
    "salary": "月薪范围",
    "workYear": "工作年限",
    "degree": "学历要求",
    "jobType": "工作类型",
    "companyType": "公司性质",
    "companySize": "公司规模",
}

_LOGIN_SIGNAL_RE = re.compile(
    r"(?:^|/|[^a-z])(?:login|signin|passport)(?:$|/|[^a-z])|请先登录|请登录|扫码登录|账号登录|登录失效|重新登录|未登录|登录",
    re.IGNORECASE,
)
_CAPTCHA_SIGNAL_RE = re.compile(
    r"verify|captcha|waf|slider|滑动|滑块|安全验证|人机验证|验证码|验证|风控",
    re.IGNORECASE,
)
_BAN_SIGNAL_RE = re.compile(
    r"封禁|封号|账号异常|异常访问|\bban\b|封|异常",
    re.IGNORECASE,
)


def build_job51_host_url(keyword: str, area_code: str, *, origin: str = "https://we.51job.com") -> str:
    """Build the same-origin 51job search host page URL on we.51job.com (or test origin)."""
    qs = urlencode({"jobArea": str(area_code).strip(), "keyword": str(keyword or "").strip()})
    return f"{origin.rstrip('/')}/pc/search?{qs}"


def build_job51_search_api_path(
    keyword: str,
    area_code: str,
    page: int,
    *,
    timestamp_ms: int | None = None,
    timestamp: int | None = None,
    filters: Mapping[str, object] | None = None,
    allow_legacy_salary: bool = False,
) -> str:
    """Build the same-origin 51job search-pc API path with 10-digit second timestamp and full standard parameters."""
    if timestamp is not None:
        raw_ts = int(timestamp)
        ts = raw_ts // 1000 if raw_ts >= 10**11 else raw_ts
    elif timestamp_ms is not None:
        raw_ts = int(timestamp_ms)
        ts = raw_ts // 1000 if raw_ts >= 10**11 else raw_ts
    else:
        ts = int(time.time())
    validated_filters = validate_job51_filters(filters, allow_legacy_salary=allow_legacy_salary)
    params: list[tuple[str, str]] = [
        ("api_key", "51job"),
        ("timestamp", str(ts)),
        ("keyword", str(keyword or "").strip()),
        ("searchType", "2"),
        ("function", ""),
        ("industry", ""),
        ("jobArea", str(area_code).strip()),
        ("jobArea2", ""),
        ("landmark", ""),
        ("metro", ""),
        ("issueDate", ""),
        ("sortType", "0"),
        ("pageNum", str(max(1, int(page)))),
        ("requestId", ""),
        ("pageSize", str(JOB51_PAGE_SIZE)),
        ("source", "1"),
        ("pageCode", "sou|sou|soulb"),
        ("scene", "7"),
    ]
    for key in JOB51_FILTER_ORDER:
        if key in validated_filters:
            params.append((key, validated_filters[key]))
    qs = urlencode(params)
    return f"/api/job/search-pc?{qs}"


_JOB51_FIND_PCSEARCH_HELPER = r"""
  const findPCSearch = () => {
    const appEl = document.querySelector('#app');
    const rootVm = appEl && appEl.__vue__;
    if (!rootVm) return null;
    const queue = [rootVm];
    const seen = new Set();
    let scanned = 0;
    while (queue.length && scanned < 500) {
      const vm = queue.shift();
      if (!vm || seen.has(vm)) continue;
      seen.add(vm);
      scanned += 1;
      const name = String(vm.$options?.name || vm.$options?._componentTag || '');
      if (name === 'PCSearch') return vm;
      if (Array.isArray(vm.$children)) {
        for (const child of vm.$children) {
          if (child && !seen.has(child)) queue.push(child);
        }
      }
    }
    return null;
  };
"""


JOB51_UI_SAFETY_SCRIPT = r"""() => {
 try {
  if (!document || !document.documentElement) return '';
  const path = String(location.pathname || '');
  const host = String(location.hostname || '');
  if (/(?:^|\.)(?:waf|verify|captcha)\./i.test(host)) return 'captcha';
  if (/(?:^|\/)(?:verify|captcha|security|waf|slider)(?:\/|\.|$)/i.test(path)) return 'captcha';
  if (/^(?:login|passport)\./i.test(host) || /(?:^|\/)(?:login|signin|passport)(?:\/|\.|$)/i.test(path)) return 'login_required';

  const title = String(document.title || '').trim();
  if (/安全验证|人机验证|滑动验证|验证码/.test(title)) return 'captcha';
  if (/请先登录|账号登录|扫码登录|登录.*前程无忧|前程无忧.*登录/.test(title)) return 'login_required';

  const isVisible = el => {
    try {
      if (!el || el.nodeType !== 1) return false;
      for (let node = el; node && node.nodeType === 1; node = node.parentElement) {
        const s = getComputedStyle(node);
        if (
          node.hidden ||
          node.getAttribute?.('aria-hidden') === 'true' ||
          s.display === 'none' ||
          s.visibility === 'hidden' ||
          s.visibility === 'collapse' ||
          Number(s.opacity) === 0
        ) {
          return false;
        }
      }
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    } catch { return false; }
  };

  for (const frame of document.querySelectorAll('iframe[src]')) {
    const src = String(frame.getAttribute('src') || '');
    if (/(?:captcha|verify|slider|waf|baxia|geetest|nc)/i.test(src) && isVisible(frame)) {
      return 'captcha';
    }
  }
  for (const el of document.querySelectorAll('.nc_wrapper, .waf-nc-h5-wrapper, #baxia-dialog-content, .verify-container, .captcha-container')) {
    if (isVisible(el)) return 'captcha';
  }
  for (const dlg of document.querySelectorAll('[role="dialog"], .el-dialog, .login-modal, .login-dialog')) {
    if (!isVisible(dlg)) continue;
    const text = String(dlg.innerText || '').replace(/退出登录/g, '').trim();
    if (/验证码|安全验证|人机验证|滑动验证|滑块|拼图验证/.test(text)) return 'captcha';
    if (/请先登录|扫码登录|账号登录|密码登录|登录失效|重新登录|立即登录/.test(text)) return 'login_required';
    if (/访问频繁|频率限制|请求过于频繁/.test(text)) return 'rate_limit';
    if (/账号异常|账号受限|封禁/.test(text)) return 'account_abnormal';
  }
  return '';
 } catch {
  return '';
 }
}"""


JOB51_UI_PROBE_SCRIPT = (
    "() => {"
    " try {"
    + _JOB51_FIND_PCSEARCH_HELPER
    + "  const appEl = document.querySelector('#app');"
    "  const pc = findPCSearch();"
    "  const wrappers = document.querySelectorAll('.custom-select-wrapper');"
    "  const joblist = Array.isArray(pc?.joblist) ? pc.joblist : [];"
    "  const totalRaw = pc?.total ?? pc?.totalCount ?? pc?.searchResult?.totalCount ?? 0;"
    "  const pageNumRaw = pc?.searchParams?.pageNum ?? pc?.pageNum ?? 1;"
    "  const sp = pc?.searchParams || {};"
    "  return {"
    "    has_app: Boolean(appEl),"
    "    has_ui_shell: Boolean(pc && wrappers.length > 0),"
    "    is_loading: Boolean(pc?.isLoading),"
    "    page_num: Number(pageNumRaw || 1),"
    "    total: Number(totalRaw || 0),"
    "    job_count: joblist.length,"
    "    first_job_id: String(joblist[0]?.jobId || ''),"
    "    search_params: {"
    "      salary: String(sp.salary ?? ''),"
    "      workYear: String(sp.workYear ?? ''),"
    "      degree: String(sp.degree ?? ''),"
    "      jobType: String(sp.jobType ?? ''),"
    "      companyType: String(sp.companyType ?? ''),"
    "      companySize: String(sp.companySize ?? ''),"
    "    },"
    "  };"
    " } catch {"
    "  return {"
    "    has_app: false,"
    "    has_ui_shell: false,"
    "    is_loading: false,"
    "    page_num: 1,"
    "    total: 0,"
    "    job_count: 0,"
    "    first_job_id: '',"
    "    search_params: {"
    "      salary: '',"
    "      workYear: '',"
    "      degree: '',"
    "      jobType: '',"
    "      companyType: '',"
    "      companySize: '',"
    "    },"
    "  };"
    " }"
    "}"
)


JOB51_UI_CLEAR_FILTERS_SCRIPT = r"""() => {
 try {
  const isVisible = el => {
    try {
      if (!el || el.nodeType !== 1) return false;
      const s = getComputedStyle(el);
      if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity) === 0) return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    } catch { return false; }
  };
  const candidates = Array.from(document.querySelectorAll('button, span, a, div')).filter(el => {
    if (!isVisible(el)) return false;
    if (el.children.length > 0) return false;
    const text = String(el.innerText || '').trim();
    return text === '清空';
  });
  if (!candidates.length) return { clicked: false };
  const btn = candidates[0];
  try { btn.scrollIntoView({ block: 'center' }); } catch {}
  btn.click();
  return { clicked: true };
 } catch {
  return { clicked: false };
 }
}"""


def build_job51_ui_open_group_script(group_prefix: str) -> str:
    prefix_json = json.dumps(str(group_prefix))
    return (
        "() => {"
        " try {"
        "  const isVisible = el => {"
        "    try {"
        "      if (!el || el.nodeType !== 1) return false;"
        "      const s = getComputedStyle(el);"
        "      if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity) === 0) return false;"
        "      const r = el.getBoundingClientRect();"
        "      return r.width > 0 && r.height > 0;"
        "    } catch { return false; }"
        "  };"
        f"  const prefix = {prefix_json};"
        "  const wrappers = Array.from(document.querySelectorAll('.custom-select-wrapper')).filter(isVisible);"
        "  const wrapper = wrappers.find(w => {"
        "    const ft = w.querySelector('.fixed-text');"
        "    return ft && String(ft.innerText || '').trim().startsWith(prefix);"
        "  });"
        "  if (!wrapper) return { ok: false, reason: 'group_not_found' };"
        "  const trigger = wrapper.querySelector('.custom-select-container') || wrapper;"
        "  try { trigger.scrollIntoView({ block: 'center' }); } catch {}"
        "  trigger.click();"
        "  return { ok: true };"
        " } catch {"
        "  return { ok: false, reason: 'script_error' };"
        " }"
        "}"
    )


def build_job51_ui_select_option_script(group_prefix: str, option_label: str) -> str:
    prefix_json = json.dumps(str(group_prefix))
    label_json = json.dumps(str(option_label))
    return (
        "() => {"
        " try {"
        "  const isVisible = el => {"
        "    try {"
        "      if (!el || el.nodeType !== 1) return false;"
        "      const s = getComputedStyle(el);"
        "      if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity) === 0) return false;"
        "      const r = el.getBoundingClientRect();"
        "      return r.width > 0 && r.height > 0;"
        "    } catch { return false; }"
        "  };"
        f"  const prefix = {prefix_json};"
        f"  const label = {label_json};"
        "  const wrappers = Array.from(document.querySelectorAll('.custom-select-wrapper'));"
        "  const wrapper = wrappers.find(w => {"
        "    const ft = w.querySelector('.fixed-text');"
        "    return ft && String(ft.innerText || '').trim().startsWith(prefix);"
        "  });"
        "  const scopedOptions = wrapper ? Array.from(wrapper.querySelectorAll('.custom-option')) : [];"
        "  const allOptions = scopedOptions.length ? scopedOptions : Array.from(document.querySelectorAll('.custom-option'));"
        "  const target = allOptions.find(opt => isVisible(opt) && String(opt.innerText || '').trim() === label)"
        "    || allOptions.find(opt => String(opt.innerText || '').trim() === label);"
        "  if (!target) return { ok: false, reason: 'option_not_found' };"
        "  if (target.classList.contains('selected')) {"
        "    return { ok: true, skipped_already_selected: true, clicked: false };"
        "  }"
        "  try { target.scrollIntoView({ block: 'nearest' }); } catch {}"
        "  target.click();"
        "  return { ok: true, skipped_already_selected: false, clicked: true };"
        " } catch {"
        "  return { ok: false, reason: 'script_error' };"
        " }"
        "}"
    )


def build_job51_ui_close_group_script(group_prefix: str) -> str:
    prefix_json = json.dumps(str(group_prefix))
    return (
        "() => {"
        " try {"
        f"  const prefix = {prefix_json};"
        "  const wrappers = Array.from(document.querySelectorAll('.custom-select-wrapper'));"
        "  const wrapper = wrappers.find(w => {"
        "    const ft = w.querySelector('.fixed-text');"
        "    return ft && String(ft.innerText || '').trim().startsWith(prefix);"
        "  });"
        "  if (wrapper) {"
        "    const trigger = wrapper.querySelector('.custom-select-container');"
        "    const visibleOpt = Array.from(wrapper.querySelectorAll('.custom-option')).some(o => {"
        "      const s = getComputedStyle(o); const r = o.getBoundingClientRect();"
        "      return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0;"
        "    });"
        "    if (trigger && visibleOpt) { trigger.click(); return { closed: true, via: 'trigger' }; }"
        "  }"
        "  document.body?.click();"
        "  return { closed: true, via: 'body' };"
        " } catch {"
        "  return { closed: false };"
        " }"
        "}"
    )


def build_job51_ui_paginate_script(target_page: int) -> str:
    page = max(1, int(target_page))
    return (
        "() => {"
        " try {"
        + _JOB51_FIND_PCSEARCH_HELPER
        + "  const pc = findPCSearch();"
        "  const pagination = document.querySelector('.bottom-page .el-pagination') || document.querySelector('.el-pagination');"
        "  if (!pagination) return { status: 'missing', reason: 'pagination_not_found' };"
        "  const activeEl = pagination.querySelector('.el-pager li.number.active');"
        "  const curPage = Number(activeEl?.innerText?.trim() || pc?.searchParams?.pageNum || 1);"
        f"  const targetPage = {page};"
        "  if (curPage === targetPage) return { status: 'already_on_page', cur_page: curPage };"
        "  const btnNext = pagination.querySelector('button.btn-next');"
        "  const nextDisabled = !btnNext || Boolean(btnNext.disabled) || btnNext.getAttribute('disabled') !== null || btnNext.classList.contains('is-disabled');"
        "  if (targetPage === curPage + 1 && btnNext) {"
        "    if (nextDisabled) return { status: 'end', reason: 'btn_next_disabled', cur_page: curPage };"
        "    try { btnNext.scrollIntoView({ block: 'center' }); } catch {}"
        "    btnNext.click();"
        "    return { status: 'clicked', via: 'btn_next', cur_page: curPage };"
        "  }"
        "  const pagerItems = Array.from(pagination.querySelectorAll('.el-pager li.number'));"
        "  const exact = pagerItems.find(li => String(li.innerText || '').trim() === String(targetPage));"
        "  if (exact) {"
        "    try { exact.scrollIntoView({ block: 'center' }); } catch {}"
        "    exact.click();"
        "    return { status: 'clicked', via: 'pager_number', cur_page: curPage };"
        "  }"
        "  if (nextDisabled) return { status: 'end', reason: 'page_not_found', cur_page: curPage };"
        "  if (targetPage > curPage && btnNext) {"
        "    try { btnNext.scrollIntoView({ block: 'center' }); } catch {}"
        "    btnNext.click();"
        "    return { status: 'stepped', via: 'btn_next', cur_page: curPage };"
        "  }"
        "  return { status: 'missing', reason: 'target_page_unreachable', cur_page: curPage };"
        " } catch {"
        "  return { status: 'missing', reason: 'script_error' };"
        " }"
        "}"
    )


JOB51_UI_READ_DATA_SCRIPT = (
    "() => {"
    " try {"
    + _JOB51_FIND_PCSEARCH_HELPER
    + "  const pc = findPCSearch();"
    "  if (!pc) return { ok: false, reason: 'pc_search_missing', items: [], total: 0, page_num: 1, is_loading: false };"
    "  const rawList = Array.isArray(pc.joblist) ? pc.joblist : [];"
    "  const items = rawList.map(it => ({"
    "    jobId: String(it?.jobId ?? ''),"
    "    jobName: String(it?.jobName ?? ''),"
    "    fullCompanyName: String(it?.fullCompanyName ?? ''),"
    "    companyName: String(it?.companyName ?? ''),"
    "    provideSalaryString: String(it?.provideSalaryString ?? ''),"
    "    jobAreaString: String(it?.jobAreaString ?? ''),"
    "    workYearString: String(it?.workYearString ?? ''),"
    "    degreeString: String(it?.degreeString ?? ''),"
    "    jobHref: String(it?.jobHref ?? ''),"
    "    jobDescribe: String(it?.jobDescribe ?? ''),"
    "  }));"
    "  const totalRaw = pc.total ?? pc.totalCount ?? pc.searchResult?.totalCount ?? null;"
    "  const pageNum = Number(pc.searchParams?.pageNum ?? pc.pageNum ?? 1);"
    "  return {"
    "    ok: true,"
    "    items,"
    "    total: totalRaw === null || totalRaw === undefined ? null : Number(totalRaw),"
    "    page_num: pageNum,"
    "    is_loading: Boolean(pc.isLoading),"
    "  };"
    " } catch {"
    "  return { ok: false, reason: 'script_error', items: [], total: 0, page_num: 1, is_loading: false };"
    " }"
    "}"
)


def build_job51_fetch_script(api_path: str, *, timeout_ms: int = JOB51_FETCH_TIMEOUT_MS) -> str:
    """Build an async same-origin in-page fetch script executed via Runtime.evaluate(awaitPromise=true)."""
    path_json = json.dumps(str(api_path))
    clamped_ms = max(1000, min(30000, int(timeout_ms)))
    return (
        "async () => {"
        " const controller = new AbortController();"
        f" const timer = setTimeout(() => controller.abort(), {clamped_ms});"
        " try {"
        f"  const response = await fetch({path_json}, {{"
        "   method: 'GET',"
        "   credentials: 'include',"
        "   headers: { 'Accept': 'application/json, text/plain, */*' },"
        "   signal: controller.signal,"
        "  });"
        "  const contentType = String(response.headers.get('content-type') || '');"
        "  const finalUrl = String(response.url || '');"
        "  const bodyText = await response.text();"
        "  return { ok: true, status: Number(response.status || 0), content_type: contentType, url: finalUrl, text: bodyText };"
        " } catch (err) {"
        "  const name = String(err?.name || 'Error');"
        "  const message = String(err?.message || '').slice(0, 200);"
        "  return { ok: false, aborted: name === 'AbortError', error_name: name, error_message: message };"
        " } finally { clearTimeout(timer); }"
        "}"
    )


def _classify_hard_safety(text: str, *, url: str = "") -> str:
    """Classify hard safety signal from response snippet/URL into a verified SAFETY_CODES value."""
    combined = f"{url}\n{text[:2000]}"
    has_captcha = bool(_CAPTCHA_SIGNAL_RE.search(combined))
    has_login = bool(_LOGIN_SIGNAL_RE.search(combined))
    has_ban = bool(_BAN_SIGNAL_RE.search(combined))
    if has_captcha:
        return "captcha"
    if has_login:
        return "login_required"
    if has_ban:
        return "account_abnormal"
    return "captcha"


def _probe_matches_expected_filters(
    probe: object,
    expected_filters: Mapping[str, set[str]] | None,
) -> bool:
    if not expected_filters:
        return True
    if not isinstance(probe, dict):
        return False
    raw_params = probe.get("search_params")
    if not isinstance(raw_params, dict):
        return False
    for key, expected_codes in expected_filters.items():
        actual_raw = str(raw_params.get(key, "") or "")
        actual_codes = {part.strip() for part in actual_raw.split(",") if part.strip()}
        if actual_codes != expected_codes:
            return False
    return True


def _parse_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def grade_job51_response(
    fetch_result: object,
    *,
    page_number: int,
) -> tuple[str, list[dict], int | None]:
    """Grade a 51job in-page fetch result according to Spec 2.4 L0-L3 rules.

    Returns:
        ("transient", [], None) when caller should attempt bounded interruptible backoff retry.
        ("ok", items, total_count) for L0 normal responses.
    Raises:
        SafetySignal: immediately (NO retry) on L3 hard safety or L2 confirmed degradation.
        ValueError: on L1 structural/JSON errors (fails task cleanly without cooldown).
    """
    if not isinstance(fetch_result, dict):
        return "transient", [], None
    if fetch_result.get("ok") is not True:
        return "transient", [], None

    http_status = _parse_int(fetch_result.get("status")) or 0
    body_text = str(fetch_result.get("text") or "")
    content_type = str(fetch_result.get("content_type") or "").lower()
    final_url = str(fetch_result.get("url") or "")

    # L3 Hard safety: non-200 HTTP response -> immediate SafetySignal, NO retry.
    if http_status != 200:
        if http_status == 429:
            raise SafetySignal("rate_limit")
        raise SafetySignal(_classify_hard_safety(body_text, url=final_url))

    stripped = body_text.lstrip()
    looks_html = "text/html" in content_type or stripped.startswith("<")

    try:
        payload = json.loads(body_text)
    except (ValueError, TypeError) as exc:
        if looks_html or _CAPTCHA_SIGNAL_RE.search(body_text[:2000]) or _LOGIN_SIGNAL_RE.search(body_text[:2000]):
            raise SafetySignal(_classify_hard_safety(body_text, url=final_url)) from exc
        raise ValueError("JOB51_RESPONSE_INVALID_JSON") from exc

    if not isinstance(payload, dict):
        raise ValueError("JOB51_RESPONSE_INVALID_STRUCTURE")

    raw_status = payload.get("status")
    if raw_status is None:
        raw_status = payload.get("code")
    status_str = str(raw_status).strip() if raw_status is not None else ""
    message = str(payload.get("message") or payload.get("msg") or "").strip()

    if status_str != "1":
        # L3 if message/body signals captcha, login, ban, or risk; else L2 confirmed degradation (rate_limit).
        if _CAPTCHA_SIGNAL_RE.search(message) or _LOGIN_SIGNAL_RE.search(message) or _BAN_SIGNAL_RE.search(message):
            raise SafetySignal(_classify_hard_safety(message, url=final_url))
        raise SafetySignal("rate_limit")

    resultbody = payload.get("resultbody")
    if not isinstance(resultbody, dict):
        raise ValueError("JOB51_RESPONSE_INVALID_STRUCTURE")
    job_obj = resultbody.get("job")
    if not isinstance(job_obj, dict):
        raise ValueError("JOB51_RESPONSE_INVALID_STRUCTURE")
    items = job_obj.get("items")
    if not isinstance(items, list):
        raise ValueError("JOB51_RESPONSE_INVALID_STRUCTURE")

    total_raw = job_obj.get("totalCount")
    if total_raw is None:
        total_raw = job_obj.get("total")
    total_count = _parse_int(total_raw)

    # L2 Confirmed degradation: page within real last page returned empty items despite positive totalCount.
    if len(items) == 0 and total_count is not None and total_count > 0:
        real_last_page = min(JOB51_MAX_NATIVE_PAGES, math.ceil(total_count / JOB51_PAGE_SIZE))
        if page_number <= real_last_page:
            raise SafetySignal("rate_limit")

    return "ok", items, total_count


def parse_job51_item(item: object, *, fallback_city: str = "", acquired_at: str = "") -> Card | None:
    """Map one 51job search-pc API item into a validated Card carrying inline JD."""
    if not isinstance(item, dict):
        return None
    job_id = str(item.get("jobId") or "").strip()
    title = str(item.get("jobName") or "").strip()
    raw_href = str(item.get("jobHref") or "").strip()
    if not re.fullmatch(r"[1-9][0-9]*", job_id):
        job_id = extract_job51_job_id(raw_href) or ""
    if not job_id or not title:
        return None

    company = str(item.get("fullCompanyName") or item.get("companyName") or "").strip()
    salary = str(item.get("provideSalaryString") or "").strip()
    raw_area = str(item.get("jobAreaString") or "").strip()
    city = normalize_city(raw_area) if raw_area else normalize_city(fallback_city)
    experience = str(item.get("workYearString") or "").strip()
    education = str(item.get("degreeString") or "").strip()

    if raw_href:
        try:
            canonical_url = normalize_job_url("51job", raw_href)
        except ValueError:
            canonical_url = f"https://jobs.51job.com/all/{job_id}.html"
    else:
        canonical_url = f"https://jobs.51job.com/all/{job_id}.html"

    raw_jd = str(item.get("jobDescribe") or "")
    ts = acquired_at or datetime.now(timezone.utc).isoformat()
    return Card.model_validate(
        {
            "stable_job_id": job_id,
            "url": canonical_url,
            "title": title,
            "company": company,
            "city": city,
            "salary": salary,
            "experience": experience,
            "education": education,
            "employment_type": "unknown",
            "inline_detail_raw_text": raw_jd,
            "inline_detail_acquired_at": ts if raw_jd.strip() else "",
        }
    )


class Job51NativeChromeConnector(NativeChromeConnector):
    """Read-only 51job connector: Plan 1 UI filter/pagination + PCSearch.joblist primary path, with 10-digit-timestamp same-origin fetch fallback."""

    paces_requests = True

    def __init__(
        self,
        cdp_url: str,
        *,
        delay_multiplier: float = 1.0,
        stopped: Callable[[], bool] | None = None,
        _test_origin: str | None = None,
        warmup_seconds: float = JOB51_WARMUP_SECONDS,
        fetch_timeout_ms: int = JOB51_FETCH_TIMEOUT_MS,
        base_delay_range: tuple[float, float] | None = None,
        cluster_pause_range: tuple[float, float] | None = None,
        cluster_size_range: tuple[int, int] = JOB51_DEFAULT_CLUSTER_SIZE_RANGE,
        max_requests_per_minute: int | None = None,
        max_transient_retries: int = JOB51_DEFAULT_TRANSIENT_RETRIES,
        transient_retry_delays: tuple[float, ...] = JOB51_DEFAULT_TRANSIENT_RETRY_DELAYS,
        ui_action_delay: float = JOB51_UI_ACTION_DELAY_SECONDS,
        ui_load_timeout: float = JOB51_UI_LOAD_TIMEOUT_SECONDS,
        ui_poll_interval: float = JOB51_UI_POLL_INTERVAL_SECONDS,
        delay_fn: Callable[[float, Callable[[], bool]], bool] | None = None,
        list_timeout: float | None = None,
    ):
        super().__init__(
            cdp_url,
            delay_multiplier=delay_multiplier,
            stopped=stopped,
            _test_origin=_test_origin,
            site_profile="51job",
            background=False,
        )
        self._warmup_seconds = max(0.0, float(warmup_seconds))
        self._fetch_timeout_ms = max(1000, min(30000, int(fetch_timeout_ms)))
        self._custom_base_delay_range = (
            (max(0.0, float(base_delay_range[0])), max(0.0, float(base_delay_range[1])))
            if base_delay_range is not None
            else None
        )
        self._custom_cluster_pause_range = (
            (max(0.0, float(cluster_pause_range[0])), max(0.0, float(cluster_pause_range[1])))
            if cluster_pause_range is not None
            else None
        )
        lo_c, hi_c = int(cluster_size_range[0]), int(cluster_size_range[1])
        self._cluster_size_range = (max(1, min(lo_c, hi_c)), max(1, max(lo_c, hi_c)))
        self._custom_max_rpm = int(max_requests_per_minute) if max_requests_per_minute is not None else None
        self._max_transient_retries = max(0, int(max_transient_retries))
        self._transient_retry_delays = tuple(max(0.0, float(d)) for d in transient_retry_delays) or (1.0,)
        self._ui_action_delay = max(0.0, float(ui_action_delay))
        self._ui_load_timeout = max(0.5, float(ui_load_timeout))
        self._ui_poll_interval = max(0.05, float(ui_poll_interval))
        self._delay_fn = delay_fn or interruptible_wait
        if list_timeout is not None:
            self._list_timeout = max(2.0, float(list_timeout))

        self._host_combo: tuple[str, str] | None = None
        self._active_filter_sig: tuple[tuple[str, str], ...] = ()
        self._ui_filters_applied_sig: tuple[tuple[str, str], ...] | None = None
        self._ui_shell_available: bool = False
        self._known_last_page: int | None = None
        self._request_timestamps: deque[float] = deque()
        self._total_api_requests = 0
        self._cluster_count = 0
        self._cluster_target = random.randint(*self._cluster_size_range)

    def _current_pacing_tier(self) -> tuple[tuple[float, float], tuple[float, float], int]:
        if self._custom_base_delay_range is not None or self._custom_cluster_pause_range is not None or self._custom_max_rpm is not None:
            return (
                self._custom_base_delay_range or JOB51_DEFAULT_BASE_DELAY_RANGE,
                self._custom_cluster_pause_range or JOB51_DEFAULT_CLUSTER_PAUSE_RANGE,
                self._custom_max_rpm if self._custom_max_rpm is not None else JOB51_DEFAULT_MAX_RPM,
            )
        if self._total_api_requests >= 80:
            return (5.0, 8.0), (90.0, 180.0), 12
        if self._total_api_requests >= 30:
            return (3.0, 5.0), (40.0, 80.0), 20
        return JOB51_DEFAULT_BASE_DELAY_RANGE, JOB51_DEFAULT_CLUSTER_PAUSE_RANGE, JOB51_DEFAULT_MAX_RPM

    def _wait_interruptible(self, label: str, seconds: float) -> None:
        self.actions.append(f"{label}:{seconds:.3f}")
        if seconds > 0 and self._delay_fn(seconds, self._stopped):
            raise CollectionStopped("COLLECTION_STOPPED")
        if self._stopped():
            raise CollectionStopped("COLLECTION_STOPPED")

    def _pace_before_fetch(self) -> None:
        delay_range, cluster_range, max_rpm = self._current_pacing_tier()

        if self._total_api_requests > 0:
            if self._cluster_count >= self._cluster_target:
                lo, hi = cluster_range
                rest = (random.uniform(lo, hi) if hi > lo else lo) * self._delay_multiplier
                self._wait_interruptible("job51_cluster_rest", rest)
                self._cluster_count = 0
                self._cluster_target = random.randint(*self._cluster_size_range)
            else:
                lo, hi = delay_range
                gap = (random.uniform(lo, hi) if hi > lo else lo) * self._delay_multiplier
                self._wait_interruptible("job51_throttle", gap)

        if max_rpm > 0:
            now = time.monotonic()
            while self._request_timestamps and now - self._request_timestamps[0] >= 60.0:
                self._request_timestamps.popleft()
            if len(self._request_timestamps) >= max_rpm:
                wait_for_window = max(0.0, 60.0 - (now - self._request_timestamps[0]))
                if wait_for_window > 0:
                    self._wait_interruptible("job51_rpm_window", wait_for_window)

    def _check_ui_safety(self, deadline: float) -> None:
        signal = self._read_tab(JOB51_UI_SAFETY_SCRIPT, max(deadline, time.monotonic() + 2.0), tab="list", retry=False)
        if isinstance(signal, str) and signal in {"captcha", "login_required", "rate_limit", "account_abnormal", "daily_limit"}:
            self.actions.append(f"job51_ui_safety:{signal}")
            raise SafetySignal(signal)

    def _wait_ui_settled(
        self,
        deadline: float,
        *,
        expected_page: int | None = None,
        prev_first_job_id: str | None = None,
        require_change: bool = False,
        expected_filters: Mapping[str, set[str]] | None = None,
        require_stable_idle: bool = False,
    ) -> dict | None:
        poll_deadline = min(deadline, time.monotonic() + self._ui_load_timeout)
        last_probe: dict | None = None
        stable_idle_hits = 0
        while time.monotonic() < poll_deadline:
            self._check_ui_safety(poll_deadline)
            probe = self._read_tab(JOB51_UI_PROBE_SCRIPT, max(poll_deadline, time.monotonic() + 2.0), tab="list", retry=False)
            if isinstance(probe, dict):
                last_probe = probe
                if not probe.get("has_ui_shell"):
                    return probe
                if not probe.get("is_loading"):
                    page_ok = expected_page is None or int(probe.get("page_num") or 1) >= expected_page
                    first_id = str(probe.get("first_job_id") or "")
                    changed = (
                        not require_change
                        or (prev_first_job_id is not None and first_id != prev_first_job_id)
                        or (expected_page is not None and int(probe.get("page_num") or 1) == expected_page)
                    )
                    filters_ok = _probe_matches_expected_filters(probe, expected_filters)
                    if page_ok and changed and filters_ok:
                        if not require_stable_idle:
                            return probe
                        stable_idle_hits += 1
                        if stable_idle_hits >= 2:
                            return probe
                    else:
                        stable_idle_hits = 0
                else:
                    stable_idle_hits = 0
            wait_slice = min(self._ui_poll_interval, max(0.0, poll_deadline - time.monotonic()))
            if wait_slice <= 0:
                break
            if self._delay_fn(wait_slice, self._stopped):
                raise CollectionStopped("COLLECTION_STOPPED")
        return last_probe

    def _probe_ui_shell(self, deadline: float) -> bool:
        probe_deadline = min(deadline, time.monotonic() + min(8.0, self._ui_load_timeout))
        absent_app_hits = 0
        while time.monotonic() < probe_deadline:
            self._check_ui_safety(probe_deadline)
            probe = self._read_tab(JOB51_UI_PROBE_SCRIPT, max(probe_deadline, time.monotonic() + 2.0), tab="list", retry=False)
            if isinstance(probe, dict):
                if probe.get("has_ui_shell"):
                    if probe.get("is_loading"):
                        self._wait_ui_settled(deadline)
                    self.actions.append("job51_ui_shell:detected")
                    return True
                if probe.get("has_app"):
                    absent_app_hits = 0
                else:
                    absent_app_hits += 1
                    if absent_app_hits >= 3:
                        self.actions.append("job51_ui_shell:absent")
                        return False
            wait_slice = min(self._ui_poll_interval, max(0.0, probe_deadline - time.monotonic()))
            if wait_slice <= 0:
                break
            if self._delay_fn(wait_slice, self._stopped):
                raise CollectionStopped("COLLECTION_STOPPED")
        self.actions.append("job51_ui_shell:absent")
        return False

    def _ensure_host_page(self, keyword: str, area_code: str) -> None:
        combo = (area_code, keyword)
        if self._host_combo == combo:
            return
        host_url = build_job51_host_url(keyword, area_code, origin=self._origin)
        deadline = time.monotonic() + self._list_timeout
        self._navigate_tab(host_url, deadline, tab="list", background=False)
        self.actions.append(f"job51_host_open:{area_code}")
        self._wait_interruptible("job51_warmup", self._warmup_seconds)
        self._host_combo = combo
        self._known_last_page = None
        self._loaded_ids.clear()
        self._ui_filters_applied_sig = None
        self._ui_shell_available = self._probe_ui_shell(deadline)

    def _apply_ui_filters(
        self,
        validated_filters: dict[str, str],
        filter_sig: tuple[tuple[str, str], ...],
        deadline: float,
    ) -> bool:
        if self._ui_filters_applied_sig == filter_sig:
            return True
        if not validated_filters and self._ui_filters_applied_sig is None:
            self._ui_filters_applied_sig = filter_sig
            return True

        # Reset previously applied filters when switching filter combinations.
        if self._ui_filters_applied_sig is not None:
            clear_res = self._read_tab(JOB51_UI_CLEAR_FILTERS_SCRIPT, max(deadline, time.monotonic() + 2.0), tab="list", retry=False)
            if isinstance(clear_res, dict) and clear_res.get("clicked"):
                self.actions.append("job51_ui_clear_filters")
                if self._ui_action_delay > 0:
                    self._wait_interruptible("job51_ui_clear_pause", self._ui_action_delay)
                self._wait_ui_settled(deadline)

        applied_so_far: dict[str, set[str]] = {}
        for key in JOB51_FILTER_ORDER:
            raw_codes = validated_filters.get(key, "")
            if not raw_codes:
                continue
            codes = [c.strip() for c in raw_codes.split(",") if c.strip()]
            if not codes:
                continue
            group_prefix = JOB51_UI_GROUP_TITLES[key]
            self._check_ui_safety(deadline)
            open_res = self._read_tab(
                build_job51_ui_open_group_script(group_prefix),
                max(deadline, time.monotonic() + 2.0),
                tab="list",
                retry=False,
            )
            if not isinstance(open_res, dict) or open_res.get("ok") is not True:
                self.actions.append(f"job51_ui_filter_open_miss:{key}")
                return False
            if self._ui_action_delay > 0:
                self._wait_interruptible(f"job51_ui_open:{key}", self._ui_action_delay)

            option_map = JOB51_FILTER_OPTIONS[key]
            for code in codes:
                label = option_map.get(code)
                if not label:
                    return False
                self._check_ui_safety(deadline)
                sel_res = self._read_tab(
                    build_job51_ui_select_option_script(group_prefix, label),
                    max(deadline, time.monotonic() + 2.0),
                    tab="list",
                    retry=False,
                )
                if not isinstance(sel_res, dict) or sel_res.get("ok") is not True:
                    self.actions.append(f"job51_ui_option_miss:{key}:{code}")
                    return False
                if sel_res.get("skipped_already_selected"):
                    self.actions.append(f"job51_ui_option_kept:{key}:{code}")
                else:
                    self.actions.append(f"job51_ui_option_click:{key}:{code}")
                if self._ui_action_delay > 0:
                    self._wait_interruptible(f"job51_ui_select:{key}", self._ui_action_delay)

            self._read_tab(
                build_job51_ui_close_group_script(group_prefix),
                max(deadline, time.monotonic() + 2.0),
                tab="list",
                retry=False,
            )
            applied_so_far[key] = set(codes)
            settled = self._wait_ui_settled(
                deadline,
                expected_filters=applied_so_far,
                require_stable_idle=True,
            )
            if (
                not isinstance(settled, dict)
                or not settled.get("has_ui_shell")
                or bool(settled.get("is_loading"))
                or not _probe_matches_expected_filters(settled, applied_so_far)
            ):
                self.actions.append(f"job51_ui_filters_unconfirmed:{key}")
                return False

        self._ui_filters_applied_sig = filter_sig
        self.actions.append(f"job51_ui_filters_applied:{len(validated_filters)}")
        return True

    def _list_batch_ui(
        self,
        batch_number: int,
        *,
        city_name: str,
        validated_filters: dict[str, str],
        filter_sig: tuple[tuple[str, str], ...],
    ) -> tuple[str, list[dict], int | None]:
        """Plan 1 primary path: UI filter click + pagination + PCSearch.joblist extraction.

        Returns:
            ("ok", items, total_count) on success
            ("end", [], 0) when pagination confirms end (.btn-next disabled / no target page)
            ("fallback", [], None) when UI controls are missing/unresponsive (caller falls back to fetch)
        """
        deadline = time.monotonic() + max(self._list_timeout, self._ui_load_timeout + 4.0)
        self._check_ui_safety(deadline)

        if not self._apply_ui_filters(validated_filters, filter_sig, deadline):
            if validated_filters:
                self.actions.append("job51_ui_filter_failed")
                raise RecoverableCollectionInterruption("job51_ui_filter_failed")
            return "fallback", [], None

        if batch_number > 1:
            self._pace_before_fetch()
            self._request_timestamps.append(time.monotonic())
            self._total_api_requests += 1
            self._cluster_count += 1

            for _step in range(max(1, batch_number)):
                self._check_ui_safety(deadline)
                pre_probe = self._read_tab(JOB51_UI_PROBE_SCRIPT, max(deadline, time.monotonic() + 2.0), tab="list", retry=False)
                prev_first_id = str(pre_probe.get("first_job_id") or "") if isinstance(pre_probe, dict) else ""
                pag_res = self._read_tab(
                    build_job51_ui_paginate_script(batch_number),
                    max(deadline, time.monotonic() + 2.0),
                    tab="list",
                    retry=False,
                )
                if not isinstance(pag_res, dict):
                    return "fallback", [], None
                pag_status = str(pag_res.get("status") or "missing")
                if pag_status == "already_on_page":
                    break
                if pag_status == "end":
                    self.actions.append(f"job51_ui_end:{pag_res.get('reason', 'btn_next_disabled')}:page={batch_number}")
                    return "end", [], None
                if pag_status not in {"clicked", "stepped"}:
                    self.actions.append(f"job51_ui_paginate_miss:{pag_res.get('reason', 'missing')}")
                    return "fallback", [], None

                self.actions.append(f"job51_ui_paginate:page={batch_number}:via={pag_res.get('via')}")
                if self._ui_action_delay > 0:
                    self._wait_interruptible("job51_ui_page_settle", self._ui_action_delay)
                settled = self._wait_ui_settled(
                    deadline,
                    expected_page=batch_number if pag_status == "clicked" else None,
                    prev_first_job_id=prev_first_id,
                    require_change=True,
                )
                if not isinstance(settled, dict) or not settled.get("has_ui_shell"):
                    return "fallback", [], None
                if pag_status == "clicked":
                    if int(settled.get("page_num") or 1) < batch_number and str(settled.get("first_job_id") or "") == prev_first_id:
                        self.actions.append(f"job51_ui_page_no_advance:page={batch_number}")
                        return "fallback", [], None
                    break
        else:
            self._request_timestamps.append(time.monotonic())
            self._total_api_requests += 1
            self._cluster_count += 1

        self._check_ui_safety(deadline)
        data = self._read_tab(JOB51_UI_READ_DATA_SCRIPT, max(deadline, time.monotonic() + 2.0), tab="list", retry=False)
        if not isinstance(data, dict) or data.get("ok") is not True:
            return "fallback", [], None

        items = data.get("items")
        if not isinstance(items, list):
            return "fallback", [], None
        total_count = _parse_int(data.get("total"))

        if len(items) == 0 and total_count is not None and total_count > 0:
            real_last_page = min(JOB51_MAX_NATIVE_PAGES, math.ceil(total_count / JOB51_PAGE_SIZE))
            if batch_number <= real_last_page:
                raise SafetySignal("rate_limit")

        self.actions.append(f"job51_ui_read:page={batch_number}:items={len(items)}:total={total_count}")
        return "ok", items, total_count

    def _list_batch_fetch(
        self,
        batch_number: int,
        *,
        keyword: str,
        area_code: str,
        raw_filters: Mapping[str, object] | None,
    ) -> tuple[list[dict], int | None]:
        api_path = build_job51_search_api_path(
            keyword,
            area_code,
            batch_number,
            filters=raw_filters,
            allow_legacy_salary=True,
        )
        script = build_job51_fetch_script(api_path, timeout_ms=self._fetch_timeout_ms)
        eval_timeout_ms = min(30000, self._fetch_timeout_ms + 3000)

        items: list[dict] = []
        total_count: int | None = None
        last_transient_reason = "job51_transient_timeout"

        for attempt in range(self._max_transient_retries + 1):
            if self._stopped():
                raise CollectionStopped("COLLECTION_STOPPED")
            self._pace_before_fetch()
            self._request_timestamps.append(time.monotonic())
            self._total_api_requests += 1
            self._cluster_count += 1
            self.actions.append(f"job51_fetch:page={batch_number}:attempt={attempt + 1}")

            eval_deadline = time.monotonic() + (eval_timeout_ms / 1000.0)
            try:
                raw_result = self._read_tab(
                    script,
                    eval_deadline,
                    tab="list",
                    timeout_ms=eval_timeout_ms,
                    await_promise=True,
                )
            except ConnectorTerminalError as exc:
                if exc.code in {"CDP_TIMEOUT", "IPC_TIMEOUT"}:
                    raise RecoverableCollectionInterruption("job51_transient_timeout") from None
                raise
            except TimeoutError:
                raw_result = None

            grade, parsed_items, parsed_total = grade_job51_response(raw_result, page_number=batch_number)
            if grade == "ok":
                items = parsed_items
                total_count = parsed_total
                break

            # Transient timeout / empty evaluate -> bounded interruptible backoff retry, NO cooldown!
            if isinstance(raw_result, dict) and raw_result.get("aborted"):
                last_transient_reason = "job51_fetch_aborted_timeout"
            elif raw_result is None:
                last_transient_reason = "job51_empty_evaluate"
            else:
                last_transient_reason = "job51_transient_fetch_error"

            if attempt < self._max_transient_retries:
                backoff_base = self._transient_retry_delays[min(attempt, len(self._transient_retry_delays) - 1)]
                self._wait_interruptible(
                    f"job51_transient_retry:{attempt + 1}",
                    backoff_base * self._delay_multiplier,
                )
                continue
            raise RecoverableCollectionInterruption(last_transient_reason)
        return items, total_count

    def list_batch(self, batch_number: int, search: dict) -> list[Card]:
        self._phase = "list"
        city_name = str((search.get("cities") or [""])[0])
        area_code = (
            str(search[SNAPSHOT_JOB51_CITY_CODE])
            if SNAPSHOT_JOB51_CITY_CODE in search
            else job51_city_code(city_name)
        )
        keyword = str((search.get("keywords") or [""])[0])
        raw_filters = search.get("job51_filters")
        filters_mapping = raw_filters if isinstance(raw_filters, Mapping) else None
        validated_filters = validate_job51_filters(filters_mapping, allow_legacy_salary=True)
        filter_sig = tuple(sorted(validated_filters.items()))

        # Reset combo tracking when (area_code, keyword) or official filters switch.
        if self._host_combo != (area_code, keyword) or self._active_filter_sig != filter_sig:
            self._known_last_page = None
            self._loaded_ids.clear()
            self._active_filter_sig = filter_sig

        # Active last-page narrowing: never request pages past confirmed last page or native cap (50).
        if batch_number > JOB51_MAX_NATIVE_PAGES or (
            self._known_last_page is not None and batch_number > self._known_last_page
        ):
            self.list_state = "confirmed_end"
            self.actions.append(f"job51_narrowed_end:page={batch_number}:last={self._known_last_page}")
            return []

        self._ensure_host_page(keyword, area_code)

        items: list[dict] = []
        total_count: int | None = None
        used_ui = False

        if self._ui_shell_available:
            ui_status, ui_items, ui_total = self._list_batch_ui(
                batch_number,
                city_name=city_name,
                validated_filters=validated_filters,
                filter_sig=filter_sig,
            )
            if ui_status == "end":
                self.list_state = "confirmed_end"
                return []
            if ui_status == "ok":
                items = ui_items
                total_count = ui_total
                used_ui = True
            else:
                self.actions.append(f"job51_ui_fallback_fetch:page={batch_number}")

        if not used_ui:
            items, total_count = self._list_batch_fetch(
                batch_number,
                keyword=keyword,
                area_code=area_code,
                raw_filters=filters_mapping,
            )

        # Active last-page narrowing update from totalCount.
        if total_count is not None:
            if total_count <= 0:
                self._known_last_page = 0
            else:
                computed_last = min(JOB51_MAX_NATIVE_PAGES, math.ceil(total_count / JOB51_PAGE_SIZE))
                self._known_last_page = (
                    computed_last if self._known_last_page is None else min(self._known_last_page, computed_last)
                )

        if total_count == 0 and len(items) == 0:
            self.list_state = "confirmed_end"
            self.actions.append("list_end:empty")
            return []

        acquired_at = datetime.now(timezone.utc).isoformat()
        cards: list[Card] = []
        for raw_item in items:
            parsed_card = parse_job51_item(raw_item, fallback_city=city_name, acquired_at=acquired_at)
            if parsed_card is not None:
                cards.append(parsed_card)

        new_cards = {c.stable_job_id: c for c in cards if c.stable_job_id not in self._loaded_ids}
        if new_cards:
            self._loaded_ids.update(new_cards)

        reached_end = (
            len(items) < JOB51_PAGE_SIZE
            or (self._known_last_page is not None and batch_number >= self._known_last_page)
            or batch_number >= JOB51_MAX_NATIVE_PAGES
        )
        if reached_end:
            self.list_state = "confirmed_end"
            self.actions.append(f"job51_confirmed_end:page={batch_number}:count={len(new_cards)}:last={self._known_last_page}")
        elif new_cards:
            self.list_state = "advanced"
            self.actions.append(f"list_extract_new:{len(new_cards)}")
        else:
            self.list_state = "confirmed_end"
            self.actions.append("list_end:no_new_cards")
        return list(new_cards.values())

    def detail(self, stable_job_id: str) -> Detail:
        """51job list API returns full inline JD; fallback raises JobUnavailableError if inline JD was empty."""
        self.actions.append(f"job51_detail_missing_inline:{stable_job_id}")
        raise JobUnavailableError("empty_jd")


class Job51FixtureConnector:
    """Offline deterministic read-only 51job connector with inline HTML JD cards."""

    def __init__(self, fixture_id: str = "local-basic"):
        if fixture_id not in {"local-basic", "local-safety"}:
            raise ValueError("REAL_PLATFORM_NOT_AUTHORIZED")
        self.fixture_id = fixture_id
        self.actions: list[str] = []
        self.requests: list[str] = []
        self.blocked_requests: list[str] = []
        self.list_state = "not_started"

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def list_batch(self, batch_number: int, search: dict) -> list[Card]:
        self.actions.append(f"job51_list:{batch_number}")
        if self.fixture_id == "local-safety":
            raise SafetySignal("captcha")
        if batch_number > 1:
            self.list_state = "confirmed_end"
            return []
        self.list_state = "confirmed_end"
        city = str((search.get("cities") or ["广州"])[0])
        acquired_at = datetime.now(timezone.utc).isoformat()
        return [
            Card(
                stable_job_id="15400001",
                url="https://jobs.51job.com/guangzhou-thq/15400001.html?s=sou_sou_soulb",
                title="Python后端工程师",
                company="虚构前程数科有限公司",
                city=f"{city}·天河区",
                salary="1-2万·13薪",
                experience="3-5年",
                education="本科",
                employment_type="unknown",
                inline_detail_raw_text=(
                    "<p>岗位职责：</p>"
                    "<p>1. 负责核心后端 API &amp; 数据服务研发<br/>"
                    "2. 维护高可靠 Python&nbsp;3.12 自动化采集与测试流水线</p>"
                    "<p>任职要求：</p>"
                    "<ul><li>熟悉 Python、FastAPI、SQLite 与 HTTP 协议</li>"
                    "<li>本科及以上学历，具备良好工程协作习惯</li></ul>"
                    "<div>来自前程无忧</div>"
                ),
                inline_detail_acquired_at=acquired_at,
            ),
            Card(
                stable_job_id="15400002",
                url="https://jobs.51job.com/guangzhou/15400002.html",
                title="AI Python开发工程师",
                company="虚构智汇云科技",
                city=f"{city}·越秀区",
                salary="8千-1.2万",
                experience="1-3年",
                education="本科",
                employment_type="unknown",
                inline_detail_raw_text=(
                    "<p>岗位职责</p>"
                    "<p>1. 负责 AI Agent 工作流编排与工具集成。<br/>"
                    "2. 参与模型评估脚本与本地回归验证体系建设。</p>"
                    "<p>任职要求</p>"
                    "<p>1. 熟悉 Python 与异步编程。<br/>"
                    "2. 具备清晰的文档与测试意识。</p>"
                    "<div>来自51job</div>"
                ),
                inline_detail_acquired_at=acquired_at,
            ),
            Card(
                stable_job_id="15400003",
                url="https://jobs.51job.com/guangzhou/15400003.html",
                title="机械结构工程师",
                company="虚构精密制造有限公司",
                city=f"{city}·黄埔区",
                salary="1-1.5万",
                experience="3-5年",
                education="本科",
                employment_type="unknown",
                inline_detail_raw_text=(
                    "<p>岗位职责</p><p>1. 负责工业设备结构设计与图纸输出，配合产线试制与装配验证。</p>"
                    "<p>任职要求</p><p>1. 熟悉 SolidWorks、AutoCAD 与钣金加工工艺。</p>"
                ),
                inline_detail_acquired_at=acquired_at,
            ),
            Card(
                stable_job_id="15400004",
                url="https://jobs.51job.com/shanghai/15400004.html",
                title="Python架构师",
                company="虚构异地科技",
                city="上海·浦东新区" if city != "上海" else "北京·朝阳区",
                salary="1.5-2.5W",
                experience="5-10年",
                education="本科",
                employment_type="unknown",
                inline_detail_raw_text=(
                    "<p>岗位职责</p><p>1. 负责分布式后端系统架构演进与稳定性治理。</p>"
                    "<p>任职要求</p><p>1. 精通 Python 与高并发系统设计。</p>"
                ),
                inline_detail_acquired_at=acquired_at,
            ),
        ]

    def detail(self, stable_job_id: str) -> Detail:
        self.actions.append(f"job51_detail_unexpected:{stable_job_id}")
        raise JobUnavailableError("empty_jd")

    def wait(self, _seconds: float, stopped: Callable[[], bool]) -> bool:
        return stopped()
