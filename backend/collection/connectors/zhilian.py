"""Read-only Zhilian (智联招聘) connectors (Node 22+ native WebSocket CDP DOM main path & offline fixture)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timezone
import hashlib
import json
import random
import re
import time
from urllib.parse import parse_qs, unquote, urlsplit, urlunsplit

from backend.collection.connectors.boss import interruptible_wait
from backend.collection.connectors.fixture import SafetySignal
from backend.collection.connectors.native_cdp import (
    CollectionStopped,
    ConnectorTerminalError,
    DetailPageTimeoutError,
    JobUnavailableError,
    NativeChromeConnector,
    SAFETY_CODES,
)
from backend.collection.filters import normalize_city
from backend.collection.identity import extract_zhilian_job_id, normalize_job_url
from backend.collection.schemas import Card, Detail
from backend.collection.zhilian_cities import SNAPSHOT_ZHILIAN_CITY_CODE, zhilian_city_code
from backend.collection.zhilian_filters import build_zhilian_search_url, validate_zhilian_filters


ZHILIAN_LIST_DELAY_RANGE: tuple[float, float] = (15.0, 30.0)
ZHILIAN_DETAIL_DELAY_RANGE: tuple[float, float] = (10.0, 22.0)
ZHILIAN_SEARCH_CONFIRM_TIMEOUT_SECONDS: float = 15.0
ZHILIAN_SEARCH_POLL_INTERVAL_SECONDS: float = 0.5
ZHILIAN_SCROLL_LOAD_TIMEOUT_SECONDS: float = 8.0
ZHILIAN_SCROLL_POLL_INTERVAL_SECONDS: float = 0.25
ZHILIAN_SCROLL_STEP_DELAY_SECONDS: float = 0.2
ZHILIAN_SPLIT_DETAIL_TIMEOUT_SECONDS: float = 10.0
ZHILIAN_SPLIT_DETAIL_POLL_INTERVAL_SECONDS: float = 0.4
ZHILIAN_SPLIT_CLICK_MAX_RETRIES: int = 2
ZHILIAN_SPLIT_CLICK_RETRY_DELAY_SECONDS: float = 0.4

ZHILIAN_SEARCH_INPUT_SELECTOR = (
    'input[placeholder="输入职位、公司等搜索"], '
    'input[placeholder="搜索职位、公司"], '
    'input[placeholder*="职位、公司"]'
)
ZHILIAN_SEARCH_BUTTON_SELECTOR = (
    '.query-search__content-button, .query-sug__button, button[class*="query-search"]'
)

_LOGIN_ROUTE_RE = re.compile(r"(?:^|/)(?:passport|login)(?:/|$)", re.IGNORECASE)
_LOGIN_WALL_TEXT_RE = re.compile(
    r"请先登录|请登录|登录后(?:查看|继续|获取)|账号登录|扫码登录|登录查看更多|登录查看全部|立即登录|手机登录|密码登录|登录失效|验证码登录"
)
_HARD_CAPTCHA_RE = re.compile(r"验证码|滑块|安全验证|人机验证|滑动验证")
_HARD_RATE_LIMIT_RE = re.compile(r"访问频繁|频率限制|请求过于频繁|拒绝访问")
_HARD_ACCOUNT_RE = re.compile(r"账号异常|账号受限")
_KW_PATH_SEGMENT_RE = re.compile(r"/kw[^/]+(?:/|$)", re.IGNORECASE)
_PAGE_SEGMENT_RE = re.compile(r"/p\d+(?=/|$)", re.IGNORECASE)
_INTERNSHIP_RE = re.compile(r"(?<!非)(?<!不招)实习")
_PART_TIME_RE = re.compile(r"(?<!非)(?<!不招)兼职")
_EMPTY_RESULT_TEXT_RE = re.compile(r"没有找到|暂无相关|暂无职位|未找到符合|换个关键词")
_CLOSED_JOB_TEXT_RE = re.compile(r"已停止招聘|停止招聘|已下线|已关闭|已失效|已暂停招聘")
_SYNTHETIC_SPLIT_ID_RE = re.compile(r"^zl[0-9a-f]{16}$")


def _validated_zhilian_detail_url(raw_url: str) -> str:
    """Validate and canonicalize an extracted Zhilian detail URL; return '' when absent or invalid."""
    raw = str(raw_url or "").strip()
    if not raw:
        return ""
    if not extract_zhilian_job_id(raw):
        return ""
    try:
        return normalize_job_url("zhilian", raw)
    except ValueError:
        return ""


def build_zhilian_city_landing_url(city_code: str, *, origin: str = "https://www.zhaopin.com") -> str:
    """Build the verified Zhilian city landing page URL without ever fabricating /kw.../."""
    code = str(city_code or "").strip()
    if not code or not code.isdigit():
        raise ValueError(f"INVALID_ZHILIAN_CITY_CODE:{city_code}")
    return f"{origin.rstrip('/')}/sou/jl{code}/"


def has_zhilian_search_url_keyword(url: str, keyword: str) -> bool:
    """Return True when the current Zhilian search URL confirms keyword submission via /kw.../ or ?kw=<keyword>."""
    raw = str(url or "").strip()
    kw = str(keyword or "").strip()
    if not raw or not kw:
        return False
    parsed = urlsplit(raw)
    if _KW_PATH_SEGMENT_RE.search(parsed.path or ""):
        return True
    qs = parse_qs(parsed.query, keep_blank_values=False)
    for key in ("kw", "keyword"):
        for candidate in qs.get(key, ()):
            if unquote(candidate).strip().lower() == kw.lower():
                return True
    return False


def build_zhilian_page_url(current_url: str, page: int) -> str:
    """Build 1-based direct_page URL by replacing or appending /p{page} on current location.pathname."""
    target_page = max(1, int(page))
    parsed = urlsplit(str(current_url or "").strip())
    if not parsed.scheme or not parsed.netloc:
        raise ValueError("INVALID_ZHILIAN_SEARCH_URL")
    path = parsed.path or "/"
    if _PAGE_SEGMENT_RE.search(path):
        new_path = _PAGE_SEGMENT_RE.sub(f"/p{target_page}", path, count=1)
    else:
        trimmed = path.rstrip("/")
        new_path = f"{trimmed}/p{target_page}"
    return urlunsplit((parsed.scheme, parsed.netloc, new_path, parsed.query, ""))


def infer_zhilian_employment_type(*texts: str) -> str:
    """Infer explicit internship or part_time employment_type from title/tags; otherwise 'unknown'."""
    combined = " ".join(str(t or "").strip() for t in texts if str(t or "").strip())
    if not combined:
        return "unknown"
    if _INTERNSHIP_RE.search(combined):
        return "internship"
    if _PART_TIME_RE.search(combined):
        return "part_time"
    return "unknown"


def _classify_hard_risk_text(text: str) -> str:
    if not text:
        return ""
    if _HARD_CAPTCHA_RE.search(text):
        return "captcha"
    if _HARD_ACCOUNT_RE.search(text):
        return "account_abnormal"
    if _HARD_RATE_LIMIT_RE.search(text):
        return "rate_limit"
    return ""


def detect_zhilian_list_safety(
    *,
    pathname: str = "",
    hostname: str = "",
    title: str = "",
    card_count: int = 0,
    visible_dialog_text: str = "",
    visible_risk_iframe: bool = False,
    body_text: str = "",
) -> str:
    """Pure-Python equivalent of Spec 3.4 precision list-page login-hint vs login-wall & hard-risk rules."""
    if visible_risk_iframe:
        return "captcha"
    if re.search(r"(?:^|/)(?:verify|captcha|security|waf|slider)(?:/|\.|$)", pathname or "", re.IGNORECASE):
        return "captcha"
    if _LOGIN_ROUTE_RE.search(pathname or "") or re.match(r"^(?:passport|login)\.", hostname or "", re.IGNORECASE):
        return "login_required"

    title_risk = _classify_hard_risk_text(title or "")
    if title_risk:
        return title_risk

    dialog_clean = re.sub(r"退出登录", "", str(visible_dialog_text or "")).strip()
    if dialog_clean:
        dlg_risk = _classify_hard_risk_text(dialog_clean)
        if dlg_risk:
            return dlg_risk
        if _LOGIN_WALL_TEXT_RE.search(dialog_clean):
            return "login_required"

    compact = re.sub(r"\s+", "", str(body_text or ""))
    if 0 < len(compact) < 220:
        short_risk = _classify_hard_risk_text(compact)
        if short_risk:
            return short_risk

    # Explicit "登录失效" is always treated as login_required; normal header/sidebar hints are ignored when cards > 0.
    if "登录失效" in compact and card_count == 0:
        return "login_required"
    if "登录失效" in str(visible_dialog_text or "") or "登录失效" in str(title or ""):
        return "login_required"
    if card_count == 0:
        if _EMPTY_RESULT_TEXT_RE.search(compact):
            return ""
        compact_no_logout = re.sub(r"退出登录", "", compact)
        if _LOGIN_WALL_TEXT_RE.search(compact_no_logout):
            return "login_required"
    return ""


def detect_zhilian_detail_safety(
    *,
    pathname: str = "",
    hostname: str = "",
    title: str = "",
    jd_text: str = "",
    job_title: str = "",
    company: str = "",
    visible_dialog_text: str = "",
    visible_risk_iframe: bool = False,
    body_text: str = "",
) -> str:
    """Pure-Python equivalent of Spec 3.4 precision detail-page login-wall & hard-risk rules (never scans long JD)."""
    if visible_risk_iframe:
        return "captcha"
    if re.search(r"(?:^|/)(?:verify|captcha|security|waf|slider)(?:/|\.|$)", pathname or "", re.IGNORECASE):
        return "captcha"
    if _LOGIN_ROUTE_RE.search(pathname or "") or re.match(r"^(?:passport|login)\.", hostname or "", re.IGNORECASE):
        return "login_required"

    title_risk = _classify_hard_risk_text(title or "")
    if title_risk:
        return title_risk

    dialog_clean = re.sub(r"退出登录", "", str(visible_dialog_text or "")).strip()
    if dialog_clean:
        dlg_risk = _classify_hard_risk_text(dialog_clean)
        if dlg_risk:
            return dlg_risk
        if _LOGIN_WALL_TEXT_RE.search(dialog_clean):
            return "login_required"

    # If JD body is readable and no login dialog/route/risk iframe exists, pass immediately (ignore sidebar login hints
    # and NEVER match risk keywords inside long JD prose!).
    jd_clean = re.sub(r"[\W_]+", "", str(jd_text or ""))
    if len(jd_clean) >= 15:
        return ""

    compact = re.sub(r"\s+", "", str(body_text or ""))
    if 0 < len(compact) < 220:
        short_risk = _classify_hard_risk_text(compact)
        if short_risk:
            return short_risk

    if _CLOSED_JOB_TEXT_RE.search(compact):
        return ""

    if not str(job_title or "").strip() and not str(company or "").strip() and len(jd_clean) < 15:
        compact_no_logout = re.sub(r"退出登录", "", compact)
        if _LOGIN_WALL_TEXT_RE.search(compact_no_logout):
            return "login_required"
    return ""


ZHILIAN_LIST_SAFETY_SCRIPT = r"""() => {
 try {
  if (!document || !document.documentElement) return '';
  const path = String(location.pathname || '');
  const host = String(location.hostname || '');
  if (/(?:^|\/)(?:verify|captcha|security|waf|slider)(?:\/|\.|$)/i.test(path)) return 'captcha';
  if (/(?:^|\/)(?:passport|login)(?:\/|$)/i.test(path) || /^(?:passport|login)\./i.test(host)) return 'login_required';

  const classifyHardRisk = text => {
    const s = String(text || '');
    if (/验证码|滑块|安全验证|人机验证|滑动验证/.test(s)) return 'captcha';
    if (/账号异常|账号受限/.test(s)) return 'account_abnormal';
    if (/访问频繁|频率限制|请求过于频繁|拒绝访问/.test(s)) return 'rate_limit';
    return '';
  };

  const titleRisk = classifyHardRisk(document.title || '');
  if (titleRisk) return titleRisk;
  if (/登录失效/.test(String(document.title || ''))) return 'login_required';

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
    if (/(?:captcha|verify|slider|waf|geetest|turing)/i.test(src) && isVisible(frame)) {
      return 'captcha';
    }
  }

  const loginRe = /请先登录|请登录|登录后(?:查看|继续|获取)|账号登录|扫码登录|登录查看更多|登录查看全部|立即登录|手机登录|密码登录|登录失效|验证码登录/;
  const dialogSel = '[role="dialog"], .login-dialog, [class*="login-modal"], [class*="login-dialog"], .verify-dialog, .captcha-dialog, [class*="captcha-modal"], [class*="verify-modal"]';
  for (const dlg of document.querySelectorAll(dialogSel)) {
    if (!isVisible(dlg)) continue;
    const text = String(dlg.innerText || '').replace(/退出登录/g, '').trim();
    if (!text) continue;
    const dlgRisk = classifyHardRisk(text);
    if (dlgRisk) return dlgRisk;
    if (loginRe.test(text)) return 'login_required';
  }

  // Detect explicit visible "登录失效" toast/banner outside job cards
  for (const el of document.querySelectorAll('.ant-message, .el-message, [role="alert"], .toast, .notice, .login-expired')) {
    if (!isVisible(el)) continue;
    if (/登录失效/.test(String(el.innerText || ''))) return 'login_required';
  }

  const cardSel = 'div.joblist-box__item, div.joblist-item, article.job-card, div.job-card';
  const cards = Array.from(document.querySelectorAll(cardSel)).filter(isVisible);

  // If cards are readable and no modal/route/expired signal triggered, ignore header/sidebar login prompts!
  if (cards.length > 0) return '';

  const chromeSel = 'header, nav, footer, [role="banner"], [role="navigation"], .site-header';
  const isStyleHidden = el => {
    try {
      if (el.hidden || el.getAttribute?.('aria-hidden') === 'true') return true;
      const s = getComputedStyle(el);
      return s.display === 'none' || s.visibility === 'hidden' || s.visibility === 'collapse' || Number(s.opacity) === 0;
    } catch { return false; }
  };
  const collectMainText = root => {
    if (!root) return '';
    const chunks = [];
    const walk = node => {
      if (!node) return;
      if (node.nodeType === 3) {
        const t = String(node.nodeValue || '').trim();
        if (t) chunks.push(t);
        return;
      }
      if (node.nodeType !== 1) return;
      const tag = String(node.tagName || '').toUpperCase();
      if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'NOSCRIPT' || tag === 'TEMPLATE') return;
      if (node.matches && node.matches(chromeSel)) return;
      if (node !== root && isStyleHidden(node)) return;
      for (const child of node.childNodes || []) walk(child);
    };
    walk(root);
    return chunks.join(' ');
  };

  const root = document.body || document.documentElement;
  const mainCompact = collectMainText(root).replace(/\s+/g, '');
  if (mainCompact.length > 0 && mainCompact.length < 220) {
    const shortRisk = classifyHardRisk(mainCompact);
    if (shortRisk) return shortRisk;
    if (/登录失效/.test(mainCompact)) return 'login_required';
  }

  // Legitimate 0-result search page or empty transition without login wall in main content must not trigger cooldown.
  if (/没有找到|暂无相关|暂无职位|未找到符合|换个关键词/.test(mainCompact)) return '';

  const mainNoLogout = mainCompact.replace(/退出登录/g, '');
  if (loginRe.test(mainNoLogout)) return 'login_required';
  return '';
 } catch {
  return '';
 }
}"""


ZHILIAN_DETAIL_SAFETY_SCRIPT = r"""() => {
 try {
  if (!document || !document.documentElement) return '';
  const path = String(location.pathname || '');
  const host = String(location.hostname || '');
  if (/(?:^|\/)(?:verify|captcha|security|waf|slider)(?:\/|\.|$)/i.test(path)) return 'captcha';
  if (/(?:^|\/)(?:passport|login)(?:\/|$)/i.test(path) || /^(?:passport|login)\./i.test(host)) return 'login_required';

  const classifyHardRisk = text => {
    const s = String(text || '');
    if (/验证码|滑块|安全验证|人机验证|滑动验证/.test(s)) return 'captcha';
    if (/账号异常|账号受限/.test(s)) return 'account_abnormal';
    if (/访问频繁|频率限制|请求过于频繁|拒绝访问/.test(s)) return 'rate_limit';
    return '';
  };

  const titleRisk = classifyHardRisk(document.title || '');
  if (titleRisk) return titleRisk;
  if (/登录失效/.test(String(document.title || ''))) return 'login_required';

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
    if (/(?:captcha|verify|slider|waf|geetest|turing)/i.test(src) && isVisible(frame)) {
      return 'captcha';
    }
  }

  const loginRe = /请先登录|请登录|登录后(?:查看|继续|获取)|账号登录|扫码登录|登录查看更多|登录查看全部|立即登录|手机登录|密码登录|登录失效|验证码登录/;
  const dialogSel = '[role="dialog"], .login-dialog, [class*="login-modal"], [class*="login-dialog"], .verify-dialog, .captcha-dialog, [class*="captcha-modal"], [class*="verify-modal"]';
  for (const dlg of document.querySelectorAll(dialogSel)) {
    if (!isVisible(dlg)) continue;
    const text = String(dlg.innerText || '').replace(/退出登录/g, '').trim();
    if (!text) continue;
    const dlgRisk = classifyHardRisk(text);
    if (dlgRisk) return dlgRisk;
    if (loginRe.test(text)) return 'login_required';
  }

  // Check if JD body is readable -> if so, pass immediately (never match risk keywords in long JD prose).
  let jdText = '';
  for (const card of document.querySelectorAll('.job-detail-card')) {
    if (!isVisible(card)) continue;
    const titleEl = card.querySelector('.job-detail-card__title');
    if (titleEl && /职位描述/.test(String(titleEl.innerText || ''))) {
      const bodyEl = card.querySelector('.job-detail-card__body');
      if (bodyEl && isVisible(bodyEl)) {
        jdText = String(bodyEl.innerText || '').trim();
        if (jdText) break;
      }
    }
  }
  if (!jdText) {
    for (const el of document.querySelectorAll('.describtion-card__detail-content, .describtion__detail-content, .job-detail, .jobdetail, .job-intro, .job-description')) {
      if (isVisible(el)) {
        const t = String(el.innerText || '').trim();
        if (t.length > jdText.length) jdText = t;
      }
    }
  }
  if (jdText.replace(/[\W_]+/g, '').length >= 15) {
    return '';
  }

  const chromeSel = 'header, nav, footer, [role="banner"], [role="navigation"], .site-header';
  const isStyleHidden = el => {
    try {
      if (el.hidden || el.getAttribute?.('aria-hidden') === 'true') return true;
      const s = getComputedStyle(el);
      return s.display === 'none' || s.visibility === 'hidden' || s.visibility === 'collapse' || Number(s.opacity) === 0;
    } catch { return false; }
  };
  const collectMainText = root => {
    if (!root) return '';
    const chunks = [];
    const walk = node => {
      if (!node) return;
      if (node.nodeType === 3) {
        const t = String(node.nodeValue || '').trim();
        if (t) chunks.push(t);
        return;
      }
      if (node.nodeType !== 1) return;
      const tag = String(node.tagName || '').toUpperCase();
      if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'NOSCRIPT' || tag === 'TEMPLATE') return;
      if (node.matches && node.matches(chromeSel)) return;
      if (node !== root && isStyleHidden(node)) return;
      for (const child of node.childNodes || []) walk(child);
    };
    walk(root);
    return chunks.join(' ');
  };

  const root = document.body || document.documentElement;
  const mainCompact = collectMainText(root).replace(/\s+/g, '');
  if (mainCompact.length > 0 && mainCompact.length < 220) {
    const shortRisk = classifyHardRisk(mainCompact);
    if (shortRisk) return shortRisk;
  }

  // Closed-job detail pages with header login links must not trigger login_required cooldown.
  if (/已停止招聘|停止招聘|已下线|已关闭|已失效|已暂停招聘/.test(mainCompact)) return '';

  const summaryTitle = String(document.querySelector('.job-detail-summary__title-text, .summary-plane__title, h1')?.innerText || '').trim();
  const summaryCompany = String(document.querySelector('.job-card--active .job-card__company-name, .job-detail-summary__company-name, .company__title')?.innerText || '').trim();
  if (!summaryTitle && !summaryCompany && jdText.replace(/[\W_]+/g, '').length < 15) {
    const mainNoLogout = mainCompact.replace(/退出登录/g, '');
    if (loginRe.test(mainNoLogout)) return 'login_required';
  }
  return '';
 } catch {
  return '';
 }
}"""


def _build_search_state_script() -> str:
    input_sel = json.dumps(ZHILIAN_SEARCH_INPUT_SELECTOR)
    button_sel = json.dumps(ZHILIAN_SEARCH_BUTTON_SELECTOR)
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
        "  const clean = s => String(s || '').replace(/\\s+/g, ' ').trim();"
        f"  const inputs = Array.from(document.querySelectorAll({input_sel}));"
        "  const input = inputs.find(isVisible) || inputs[0] || null;"
        f"  const buttons = Array.from(document.querySelectorAll({button_sel}));"
        "  const button = buttons.find(isVisible) || buttons[0] || null;"
        "  const cards = Array.from(document.querySelectorAll('div.joblist-box__item, div.joblist-item, article.job-card, div.job-card')).filter(isVisible);"
        "  const sigParts = cards.slice(0, 8).map(c => {"
        "    const a = c.querySelector('a[href*=\"/jobdetail/\"], a[href*=\"/job/\"], a[href*=\"/position/\"], a[href*=\"/detail/\"], a[href]');"
        "    const href = String(a?.getAttribute('href') || '');"
        "    const pid = String(c.getAttribute('data-positionid') || c.getAttribute('data-job-id') || c.getAttribute('data-id') || '');"
        "    const txt = clean(c.innerText).slice(0, 80);"
        "    return `${pid}|${href}|${txt}`;"
        "  });"
        "  const hasListRegion = Boolean(document.querySelector('.positionlist__list, [class*=\"positionlist\"], .job-list-panel'));"
        "  const bodyText = clean(document.body?.innerText || '');"
        "  const emptyNotice = /没有找到|暂无相关|暂无职位|未找到符合|换个关键词/.test(bodyText);"
        "  return {"
        "    url: String(location.href || ''),"
        "    input_value: input ? String(input.value || '') : '',"
        "    has_input: Boolean(input),"
        "    has_button: Boolean(button),"
        "    card_count: cards.length,"
        "    card_signature: sigParts.join('||'),"
        "    has_list_region: hasListRegion,"
        "    empty_notice: emptyNotice,"
        "  };"
        " } catch {"
        "  return { url: String(location.href || ''), input_value: '', has_input: false, has_button: false, card_count: 0, card_signature: '', has_list_region: false, empty_notice: false };"
        " }"
        "}"
    )


ZHILIAN_SEARCH_STATE_SCRIPT = _build_search_state_script()


ZHILIAN_SCROLL_BOTTOM_SCRIPT = r"""() => {
 try {
  const doc = document.documentElement;
  const body = document.body;
  const maxH = Math.max(doc ? doc.scrollHeight : 0, body ? body.scrollHeight : 0);
  const viewportH = window.innerHeight || (doc ? doc.clientHeight : 0) || 0;
  const maxScrollY = Math.max(0, maxH - viewportH);
  const curY = Math.round(window.scrollY || window.pageYOffset || 0);
  const step = Math.max(500, Math.round((viewportH || 800) * 0.85), Math.ceil(maxScrollY / 12));
  const nextY = Math.min(maxScrollY, curY + step);
  window.scrollTo(0, nextY);
  window.dispatchEvent(new Event('scroll'));
  if (nextY >= maxScrollY - 4) {
    window.scrollTo(0, maxScrollY);
    window.dispatchEvent(new Event('scroll'));
  }
  const afterY = Math.round(window.scrollY || window.pageYOffset || 0);
  const atBottom =
    afterY >= maxScrollY - 4 ||
    nextY >= maxScrollY - 4 ||
    (viewportH > 0 && afterY + viewportH >= maxH - 4);
  return {
    scroll_y: afterY,
    scroll_height: maxH,
    viewport_height: viewportH,
    max_scroll_y: maxScrollY,
    at_bottom: atBottom,
  };
 } catch {
  return { scroll_y: 0, scroll_height: 0, viewport_height: 0, max_scroll_y: 0, at_bottom: false };
 }
}"""


def build_zhilian_list_extract_script(target_city: str = "") -> str:
    """Build DOM list extractor supporting /jobs/ split-pane cards (Vue + clamp) and classic /sou/ joblist."""
    target_city_json = json.dumps(normalize_city(target_city))
    return (
        "() => {"
        " try {"
        "  if (!document || !document.documentElement) return { status: 'waiting', layout: 'unknown', cards: [], has_no_more: false, has_load_more: false, current_path: '' };"
        "  const isVisible = el => {"
        "    try {"
        "      if (!el || el.nodeType !== 1) return false;"
        "      const s = getComputedStyle(el);"
        "      if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity) === 0) return false;"
        "      const r = el.getBoundingClientRect();"
        "      return r.width > 0 && r.height > 0;"
        "    } catch { return false; }"
        "  };"
        "  const clean = s => String(s || '').replace(/\\s+/g, ' ').trim();"
        f"  const targetCity = {target_city_json};"
        "  const currentPath = String(location.pathname || '');"
        "  const statusNode = document.querySelector('.job-list-panel__status.job-list-panel__status--more, .job-list-panel__status');"
        "  const statusText = clean(statusNode?.innerText || '');"
        "  const hasNoMore = /没有更多了/.test(statusText);"
        "  const hasLoadMore = /加载更多/.test(statusText);"
        "  const cardSel = 'div.joblist-box__item, div.joblist-item, article.job-card, div.job-card';"
        "  const rawCards = Array.from(document.querySelectorAll(cardSel)).filter(isVisible);"
        "  const listRegion = document.querySelector('.positionlist__list, [class*=\"positionlist\"], .job-list-panel');"
        "  if (!rawCards.length) {"
        "    const bodyText = clean(document.body?.innerText || '');"
        "    if (/没有找到|暂无相关|暂无职位|未找到符合|换个关键词/.test(bodyText)) {"
        "      return { status: 'empty', layout: 'unknown', cards: [], has_no_more: true, has_load_more: false, current_path: currentPath };"
        "    }"
        "    return { status: listRegion ? 'waiting_empty' : 'waiting', layout: 'unknown', cards: [], has_no_more: hasNoMore, has_load_more: hasLoadMore, current_path: currentPath };"
        "  }"
        "  const hasSplitPanel = Boolean(document.querySelector('.job-detail-card, .job-detail-summary, .job-detail-summary__title-text'));"
        "  const expRe = /(?:经验不限|应届|在校|\\d+\\s*[-—－~至]\\s*\\d+\\s*年|\\d+年以[内外上])/;"
        "  const eduRe = /(?:学历不限|初中|高中|中专|大专|本科|硕士|博士|统招)/;"
        "  const cards = [];"
        "  rawCards.forEach((el, idx) => {"
        "    const isSplitCard = Boolean(el.matches('div.job-card, article.job-card')) || (hasSplitPanel && Boolean(el.querySelector('.job-card__title-text, .job-card__title-clamp')));"
        "    const layout = isSplitCard ? 'split' : 'classic';"
        "    const titleNode = el.querySelector('a.jobinfo__name, .job-card__title-clamp .vue-clamp__text, .job-card__title-text, .job-name, .job-title');"
        "    const titleClamp = el.querySelector('.job-card__title-clamp');"
        "    const title = clean("
        "      titleNode?.getAttribute?.('aria-label') ||"
        "      titleNode?.getAttribute?.('title') ||"
        "      titleClamp?.getAttribute?.('aria-label') ||"
        "      titleClamp?.getAttribute?.('title') ||"
        "      titleNode?.innerText ||"
        "      ''"
        "    );"
        "    if (!title) return;"
        "    const salaryNode = el.querySelector('p.jobinfo__salary, .job-card__salary, .job-salary, .salary');"
        "    const salary = clean(salaryNode?.innerText || '').replace(/\\s+/g, '');"
        "    const companyNode = el.querySelector('.companyinfo__name, .job-card__company-name, .company-name, .company');"
        "    const company = clean(companyNode?.getAttribute?.('title') || companyNode?.innerText || '');"
        "    let city = '';"
        "    let experience = '';"
        "    let education = '';"
        "    const infoItems = Array.from(el.querySelectorAll('.jobinfo__other-info-item')).map(n => clean(n.innerText)).filter(Boolean);"
        "    if (infoItems.length) {"
        "      if (targetCity) {"
        "        const hit = infoItems.find(t => t.includes(targetCity));"
        "        if (hit) city = hit;"
        "      }"
        "      for (const item of infoItems) {"
        "        if (!experience && expRe.test(item)) { experience = item; continue; }"
        "        if (!education && eduRe.test(item)) { education = item; continue; }"
        "        if (!city && item.length <= 24) { city = item; }"
        "      }"
        "    }"
        "    if (!city) {"
        "      const locSpan = el.querySelector('.job-card__location span[title]');"
        "      const cityNode = locSpan || el.querySelector('.jobinfo__city, .job-card__location, .job-city, .city');"
        "      city = clean(locSpan?.getAttribute?.('title') || cityNode?.getAttribute?.('title') || cityNode?.innerText || '');"
        "    }"
        "    let vueJob = null;"
        "    try { vueJob = el.__vue__?.job || null; } catch { vueJob = null; }"
        "    const linkNode = el.querySelector('a[href*=\"/jobdetail/\"], a[href*=\"/job/\"], a[href*=\"/position/\"], a[href*=\"/detail/\"]') || el.querySelector('a.jobinfo__name[href]');"
        "    let href = String(linkNode?.getAttribute('href') || '').trim();"
        "    if (!href && vueJob) {"
        "      try { href = String(vueJob.positionURL || '').trim(); } catch {}"
        "    }"
        "    let jobId = String(el.getAttribute('data-positionid') || el.getAttribute('data-job-id') || el.getAttribute('data-id') || '').trim();"
        "    if (!jobId && linkNode) {"
        "      jobId = String(linkNode.getAttribute('data-positionid') || linkNode.getAttribute('data-job-id') || linkNode.getAttribute('data-id') || '').trim();"
        "    }"
        "    if (!jobId && vueJob) {"
        "      try { jobId = String(vueJob.number || vueJob.jobId || '').trim(); } catch {}"
        "    }"
        "    const tagTexts = Array.from(el.querySelectorAll('.job-card__tag, .jobinfo__tag-item, .tag-item')).map(n => clean(n.innerText)).filter(Boolean);"
        "    for (const tag of tagTexts) {"
        "      if (!experience && expRe.test(tag)) experience = tag;"
        "      else if (!education && eduRe.test(tag)) education = tag;"
        "    }"
        "    cards.push({"
        "      stable_job_id: jobId,"
        "      url: href,"
        "      title,"
        "      company,"
        "      city,"
        "      salary,"
        "      experience,"
        "      education,"
        "      tags: tagTexts,"
        "      card_index: idx,"
        "      layout,"
        "    });"
        "  });"
        "  const pageLayout = cards.some(c => c.layout === 'split') ? 'split' : 'classic';"
        "  return { status: 'ok', layout: pageLayout, cards, has_no_more: hasNoMore, has_load_more: hasLoadMore, current_path: currentPath };"
        " } catch {"
        "  return { status: 'waiting', layout: 'unknown', cards: [], has_no_more: false, has_load_more: false, current_path: '' };"
        " }"
        "}"
    )


def build_zhilian_split_click_script(card_index: int, stable_job_id: str = "") -> str:
    """Build script to click a left-pane split-view card by stable_job_id (DOM/Vue) or card_index."""
    idx = max(0, int(card_index))
    sid_json = json.dumps(str(stable_job_id or ""))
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
        "  const cards = Array.from(document.querySelectorAll('article.job-card, div.job-card, div.joblist-box__item, div.joblist-item')).filter(isVisible);"
        f"  const targetId = {sid_json};"
        "  let target = null;"
        "  const cardIdOf = c => {"
        "    let pid = String(c.getAttribute('data-positionid') || c.getAttribute('data-job-id') || c.getAttribute('data-id') || '').trim();"
        "    if (!pid) {"
        "      try { pid = String(c.__vue__?.job?.number || c.__vue__?.job?.jobId || '').trim(); } catch {}"
        "    }"
        "    return pid;"
        "  };"
        "  if (targetId) {"
        "    target = cards.find(c => {"
        "      const pid = cardIdOf(c);"
        "      if (pid && pid === targetId) return true;"
        "      const a = c.querySelector('a[href]');"
        "      const href = String(a?.getAttribute('href') || '');"
        "      if (href.includes(targetId)) return true;"
        "      try { const pu = String(c.__vue__?.job?.positionURL || ''); if (pu.includes(targetId)) return true; } catch {}"
        "      return false;"
        "    }) || null;"
        "  }"
        f"  if (!target && {idx} < cards.length) {{"
        f"    const candidate = cards[{idx}];"
        "    const candId = cardIdOf(candidate);"
        "    if (!targetId || !candId || candId === targetId) target = candidate;"
        "  }"
        "  if (!target) {"
        "    const listPanel = document.querySelector('.job-list-panel, .positionlist__list, [class*=\"positionlist\"]');"
        "    if (listPanel && typeof listPanel.scrollBy === 'function') {"
        "      listPanel.scrollBy(0, 600);"
        "      listPanel.dispatchEvent(new Event('scroll'));"
        "    }"
        "    window.scrollBy(0, 600);"
        "    window.dispatchEvent(new Event('scroll'));"
        "    return { clicked: false, card_count: cards.length };"
        "  }"
        "  try { target.scrollIntoView({ block: 'center' }); } catch {}"
        "  const clickTarget = target.querySelector('.job-card__title-clamp, .job-card__title-text, a.jobinfo__name') || target;"
        "  clickTarget.click();"
        "  if (clickTarget !== target) { try { target.click(); } catch {} }"
        "  return { clicked: true, card_count: cards.length };"
        " } catch {"
        "  return { clicked: false, card_count: 0 };"
        " }"
        "}"
    )


ZHILIAN_DETAIL_EXTRACT_SCRIPT = r"""() => {
 const empty = () => ({
   raw_text: '',
   acquired_at: new Date().toISOString(),
   salary: '',
   company: '',
   title: '',
   city: '',
   detail_url: '',
   tags: [],
   closed: false,
   active_job_id: '',
 });
 try {
  if (!document || !document.documentElement) return empty();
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
  const clean = s => String(s || '').replace(/\s+/g, ' ').trim();

  // 1. Extract JD text: prefer .job-detail-card with title containing '职位描述', then verified fallbacks incl. 'describtion' typo.
  let rawText = '';
  for (const card of document.querySelectorAll('.job-detail-card')) {
    if (!isVisible(card)) continue;
    const heading = card.querySelector('.job-detail-card__title');
    if (heading && /职位描述/.test(String(heading.innerText || ''))) {
      const body = card.querySelector('.job-detail-card__body');
      if (body && isVisible(body)) {
        const t = String(body.innerText || '').trim();
        if (t) { rawText = t; break; }
      }
    }
  }
  if (!rawText) {
    const fallbackSel = '.describtion-card__detail-content, .describtion__detail-content, .job-detail, .jobdetail, .job-intro, .job-description';
    for (const el of document.querySelectorAll(fallbackSel)) {
      if (!isVisible(el)) continue;
      const t = String(el.innerText || '').trim();
      if (t.length > rawText.length) rawText = t;
    }
  }

  // 2. Summary metadata (works across both split-pane right panel and classic detail page).
  const firstVisibleText = sel => {
    for (const el of document.querySelectorAll(sel)) {
      if (isVisible(el)) {
        const t = clean(el.innerText);
        if (t) return t;
      }
    }
    return '';
  };

  const title = firstVisibleText('.job-detail-summary__title-text, .summary-plane__title, h1.summary-plane__title, h1');
  const salary = firstVisibleText('.job-detail-summary__salary, .summary-plane__salary, .job-salary').replace(/\s+/g, '');
  const company = firstVisibleText('.job-card--active .job-card__company-name, .job-detail-summary__company-name, .company__title, .company-name');

  const tagNodes = Array.from(document.querySelectorAll('.job-detail-summary__tag, .summary-plane__info li, .summary-plane__info span')).filter(isVisible);
  const tags = tagNodes.map(n => clean(n.innerText)).filter(Boolean);
  let city = '';
  const expOrEduRe = /(?:经验不限|应届|在校|\d+\s*[-—－~至]\s*\d+\s*年|\d+年以[内外上]|学历不限|初中|高中|中专|大专|本科|硕士|博士|统招|全职|兼职|实习)/;
  for (const tag of tags) {
    if (tag.length <= 24 && !expOrEduRe.test(tag)) {
      city = tag;
      break;
    }
  }

  const linkNode =
    Array.from(document.querySelectorAll('a.job-detail-view-more[href*="/jobdetail/"]')).find(isVisible) ||
    document.querySelector('a.job-detail-view-more[href*="/jobdetail/"]') ||
    Array.from(document.querySelectorAll('a.job-company-info__view-all, a[href*="/jobdetail/"]')).find(isVisible) ||
    document.querySelector('a.job-company-info__view-all, a[href*="/jobdetail/"]');
  const detailUrl = String(linkNode?.getAttribute('href') || '').trim();

  const activeCard = document.querySelector('.job-card--active');
  let activeJobId = String(
    activeCard?.getAttribute('data-positionid') ||
    activeCard?.getAttribute('data-job-id') ||
    activeCard?.getAttribute('data-id') ||
    ''
  ).trim();
  if (!activeJobId && activeCard) {
    try {
      activeJobId = String(activeCard.__vue__?.job?.number || activeCard.__vue__?.job?.jobId || '').trim();
    } catch {}
  }
  if (!activeJobId && detailUrl) {
    const idMatch = detailUrl.match(/\/(?:jobdetail|job|position|detail)\/([A-Za-z0-9_-]{2,128})(?:\.html?)?/i);
    if (idMatch) activeJobId = idMatch[1];
  }

  let closed = false;
  if (rawText.replace(/[\W_]+/g, '').length < 20) {
    const closedRe = /^(?:(?:该|此|本)?职位|(?:该|此|本)?岗位)(?:已停止招聘|停止招聘|已下线|已关闭|已失效|已暂停(?:招聘)?)[。！!]?$/;
    for (const el of document.querySelectorAll('div, p, span, h1, h2, h3, strong')) {
      if (!isVisible(el)) continue;
      if (Array.from(el.children || []).some(isVisible)) continue;
      const t = clean(el.innerText).replace(/\s+/g, '');
      if (t && closedRe.test(t)) {
        closed = true;
        break;
      }
    }
  }

  return {
    raw_text: rawText,
    acquired_at: new Date().toISOString(),
    salary,
    company,
    title,
    city,
    detail_url: detailUrl,
    tags,
    closed,
    active_job_id: activeJobId,
  };
 } catch {
  return empty();
 }
}"""


def _deterministic_split_id(city_code: str, title: str, company: str, card_index: int) -> str:
    seed = f"{city_code}|{title}|{company}|{card_index}"
    return "zl" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


class ZhilianNativeChromeConnector(NativeChromeConnector):
    """Read-only Zhilian DOM connector (dual-layout split-pane SPA + classic detail page)."""

    paces_requests = True

    def __init__(
        self,
        cdp_url: str,
        *,
        delay_multiplier: float = 1.0,
        stopped: Callable[[], bool] | None = None,
        _test_origin: str | None = None,
        list_delay_range: tuple[float, float] = ZHILIAN_LIST_DELAY_RANGE,
        detail_delay_range: tuple[float, float] = ZHILIAN_DETAIL_DELAY_RANGE,
        search_confirm_timeout: float = ZHILIAN_SEARCH_CONFIRM_TIMEOUT_SECONDS,
        search_poll_interval: float = ZHILIAN_SEARCH_POLL_INTERVAL_SECONDS,
        scroll_load_timeout: float = ZHILIAN_SCROLL_LOAD_TIMEOUT_SECONDS,
        scroll_poll_interval: float = ZHILIAN_SCROLL_POLL_INTERVAL_SECONDS,
        scroll_step_delay: float = ZHILIAN_SCROLL_STEP_DELAY_SECONDS,
        split_detail_timeout: float = ZHILIAN_SPLIT_DETAIL_TIMEOUT_SECONDS,
        split_detail_poll_interval: float = ZHILIAN_SPLIT_DETAIL_POLL_INTERVAL_SECONDS,
        split_click_max_retries: int = ZHILIAN_SPLIT_CLICK_MAX_RETRIES,
        split_click_retry_delay: float = ZHILIAN_SPLIT_CLICK_RETRY_DELAY_SECONDS,
        delay_fn: Callable[[float, Callable[[], bool]], bool] | None = None,
        risk_confirm_delay: float = 0.2,
        list_timeout: float | None = None,
        detail_timeout: float | None = None,
    ):
        super().__init__(
            cdp_url,
            delay_multiplier=delay_multiplier,
            stopped=stopped,
            _test_origin=_test_origin,
            risk_confirm_delay=risk_confirm_delay,
            site_profile="zhilian",
        )
        self._list_delay_range = (max(0.0, float(list_delay_range[0])), max(0.0, float(list_delay_range[1])))
        self._detail_delay_range = (max(0.0, float(detail_delay_range[0])), max(0.0, float(detail_delay_range[1])))
        self._search_confirm_timeout = max(0.5, float(search_confirm_timeout))
        self._search_poll_interval = max(0.05, float(search_poll_interval))
        self._scroll_load_timeout = max(0.3, float(scroll_load_timeout))
        self._scroll_poll_interval = max(0.05, float(scroll_poll_interval))
        self._scroll_step_delay = max(0.0, float(scroll_step_delay))
        self._split_detail_timeout = max(0.5, float(split_detail_timeout))
        self._split_detail_poll_interval = max(0.05, float(split_detail_poll_interval))
        self._split_click_max_retries = max(0, int(split_click_max_retries))
        self._split_click_retry_delay = max(0.0, float(split_click_retry_delay))
        self._delay_fn = delay_fn or interruptible_wait
        if list_timeout is not None:
            self._list_timeout = max(2.0, float(list_timeout))
        if detail_timeout is not None:
            self._detail_timeout = max(1.0, float(detail_timeout))

        self._confirmed_combo: tuple[str, str, tuple[tuple[str, str], ...]] | None = None
        self._confirmed_search_url: str | None = None
        self._using_jobs_scroll_mode: bool = True
        self._last_dom_card_count: int = 0
        self._card_meta: dict[str, dict] = {}

    def _sleep_seconds(self, label: str, seconds: float) -> None:
        self.actions.append(f"{label}:{seconds:.3f}")
        if seconds > 0 and self._delay_fn(seconds, self._stopped):
            raise CollectionStopped("COLLECTION_STOPPED")
        if self._stopped():
            raise CollectionStopped("COLLECTION_STOPPED")

    def _sleep_range(self, label: str, bounds: tuple[float, float], *, apply_multiplier: bool = True) -> None:
        low, high = bounds
        if high < low:
            low, high = high, low
        base = random.uniform(low, high) if high > low else low
        seconds = base * self._delay_multiplier if apply_multiplier else base
        self._sleep_seconds(label, seconds)

    def _zhilian_safety(self, deadline: float, *, mode: str = "list", tab: str = "list", expected_job_id: str = "") -> str:
        script = ZHILIAN_DETAIL_SAFETY_SCRIPT if mode == "detail" else ZHILIAN_LIST_SAFETY_SCRIPT
        signal = self._read_tab(
            script,
            deadline,
            tab=tab,
            expected_job_id=expected_job_id,
            soft_safety_return=self._risk_confirm_delay > 0,
        )
        if signal == "waiting":
            return "waiting"
        if signal and signal not in SAFETY_CODES:
            raise RuntimeError("IPC_PROTOCOL_ERROR")
        if not signal:
            self.actions.append(f"safety:{mode}:clear")
            return ""
        if self._risk_confirm_delay > 0:
            wait_seconds = min(self._risk_confirm_delay, max(0.0, deadline - time.monotonic()))
            if wait_seconds > 0 and self._delay_fn(wait_seconds, self._stopped):
                raise CollectionStopped("COLLECTION_STOPPED")
            confirm_deadline = max(deadline, time.monotonic() + 1.0)
            confirmed = self._read_tab(
                script,
                confirm_deadline,
                tab=tab,
                expected_job_id=expected_job_id,
                soft_safety_return=False,
            )
            if confirmed == "waiting":
                return "waiting"
            if not confirmed:
                self.actions.append(f"safety_transient_cleared:{mode}:{signal}")
                return ""
            signal = confirmed
        self.actions.append(f"safety:{mode}:{signal}")
        raise SafetySignal(str(signal))

    def _ensure_search_confirmed(self, city_code: str, keyword: str, deadline: float) -> str:
        landing_url = build_zhilian_city_landing_url(city_code, origin=self._origin)
        self._navigate_tab(landing_url, deadline, tab="list")
        self.actions.append(f"zhilian_landing:{city_code}")

        # Wait briefly for landing page search box to mount while checking safety.
        pre_state = None
        mount_deadline = min(deadline, time.monotonic() + min(6.0, self._search_confirm_timeout))
        while time.monotonic() < mount_deadline:
            if self._zhilian_safety(deadline, mode="list", tab="list") == "waiting":
                if self._delay_fn(min(0.1, max(0.0, mount_deadline - time.monotonic())), self._stopped):
                    raise CollectionStopped("COLLECTION_STOPPED")
                continue
            state = self._read_tab(ZHILIAN_SEARCH_STATE_SCRIPT, deadline, tab="list")
            if isinstance(state, dict) and state.get("has_input") and state.get("has_button"):
                pre_state = state
                break
            if self._delay_fn(min(0.2, max(0.0, mount_deadline - time.monotonic())), self._stopped):
                raise CollectionStopped("COLLECTION_STOPPED")

        if not isinstance(pre_state, dict) or not pre_state.get("has_input") or not pre_state.get("has_button"):
            self.actions.append("zhilian_search_controls_missing")
            raise ValueError("ZHILIAN_SEARCH_CONTROLS_MISSING")

        before_signature = str(pre_state.get("card_signature") or "")

        # Controlled input fill (focus/select/native value setter + input/change events + CDP SelectAll fallback) + click real button.
        submit_deadline = min(deadline, time.monotonic() + 8.0)
        fill_res = self._fill_search_tab(
            input_selector=ZHILIAN_SEARCH_INPUT_SELECTOR,
            button_selector=ZHILIAN_SEARCH_BUTTON_SELECTOR,
            keyword=keyword,
            deadline=submit_deadline,
            tab="list",
        )
        if not isinstance(fill_res, dict) or fill_res.get("ok") is not True:
            reason = str(fill_res.get("reason") if isinstance(fill_res, dict) else "submit_failed")
            self.actions.append(f"zhilian_search_submit_failed:{reason}")
            raise ValueError(f"ZHILIAN_SEARCH_SUBMIT_FAILED:{reason}")
        self.actions.append(f"zhilian_search_submitted:cdp_fallback={bool(fill_res.get('used_cdp_fallback'))}")

        # Dynamic polling up to 15s (every 0.5s) requiring ALL 3 joint confirmations.
        confirm_deadline = min(deadline, time.monotonic() + self._search_confirm_timeout)
        while time.monotonic() < confirm_deadline:
            safety_state = self._zhilian_safety(max(deadline, confirm_deadline + 1.0), mode="list", tab="list")
            if safety_state == "waiting":
                if self._delay_fn(min(self._search_poll_interval, max(0.0, confirm_deadline - time.monotonic())), self._stopped):
                    raise CollectionStopped("COLLECTION_STOPPED")
                continue

            cur_state = self._read_tab(ZHILIAN_SEARCH_STATE_SCRIPT, max(deadline, confirm_deadline + 1.0), tab="list")
            if isinstance(cur_state, dict):
                input_ok = str(cur_state.get("input_value") or "").strip() == keyword
                url_now = str(cur_state.get("url") or "")
                url_ok = has_zhilian_search_url_keyword(url_now, keyword)
                after_signature = str(cur_state.get("card_signature") or "")
                cards_changed = (
                    after_signature != before_signature
                    if before_signature
                    else (int(cur_state.get("card_count") or 0) > 0 or bool(cur_state.get("empty_notice")))
                )
                if input_ok and url_ok and cards_changed:
                    self._confirmed_combo = (city_code, keyword, ())
                    self._confirmed_search_url = url_now
                    self.actions.append("zhilian_search_confirmed")
                    return url_now

            wait_slice = min(self._search_poll_interval, max(0.0, confirm_deadline - time.monotonic()))
            if wait_slice <= 0:
                break
            if self._delay_fn(wait_slice, self._stopped):
                raise CollectionStopped("COLLECTION_STOPPED")

        self.actions.append("zhilian_search_unconfirmed_fail_closed")
        raise ValueError("ZHILIAN_SEARCH_NOT_CONFIRMED")

    def _parse_extracted_cards(self, raw_cards: list, *, city_code: str, page_url: str) -> list[Card]:
        cards: list[Card] = []
        for item in raw_cards:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            raw_href = str(item.get("url") or "").strip()
            sid = str(item.get("stable_job_id") or "").strip()
            if not sid and raw_href:
                sid = extract_zhilian_job_id(raw_href) or ""
            card_index = int(item.get("card_index") or 0)
            layout = str(item.get("layout") or "classic")
            if not sid:
                if layout == "split":
                    sid = _deterministic_split_id(city_code, title, str(item.get("company") or ""), card_index)
                else:
                    continue
            if raw_href:
                try:
                    canonical_url = normalize_job_url("zhilian", raw_href)
                except ValueError:
                    canonical_url = f"https://www.zhaopin.com/jobdetail/{sid}.htm"
            else:
                canonical_url = f"https://www.zhaopin.com/jobdetail/{sid}.htm"

            raw_tags = item.get("tags") if isinstance(item.get("tags"), list) else []
            emp_type = infer_zhilian_employment_type(title, *[str(t) for t in raw_tags])
            card = Card.model_validate(
                {
                    "stable_job_id": sid,
                    "url": canonical_url,
                    "title": title,
                    "company": str(item.get("company") or "").strip(),
                    "city": str(item.get("city") or "").strip(),
                    "salary": str(item.get("salary") or "").strip(),
                    "experience": str(item.get("experience") or "").strip(),
                    "education": str(item.get("education") or "").strip(),
                    "employment_type": emp_type,
                }
            )
            cards.append(card)
            self._card_meta[sid] = {
                "layout": layout,
                "card_index": card_index,
                "page_url": page_url,
                "title": card.title,
                "company": card.company,
                "salary": card.salary,
            }
        return cards

    def _wait_for_list_extract(self, extract_script: str, deadline: float) -> dict | None:
        waiting_empty_since: float | None = None
        while time.monotonic() < deadline - 0.25:
            safety_state = self._zhilian_safety(deadline, mode="list", tab="list")
            if safety_state == "waiting":
                if self._delay_fn(min(0.15, max(0.0, deadline - time.monotonic())), self._stopped):
                    raise CollectionStopped("COLLECTION_STOPPED")
                continue

            extracted = self._read_tab(extract_script, deadline, tab="list")
            if extracted == "waiting" or not isinstance(extracted, dict):
                if self._delay_fn(min(0.2, max(0.0, deadline - time.monotonic())), self._stopped):
                    raise CollectionStopped("COLLECTION_STOPPED")
                continue

            status = str(extracted.get("status") or "waiting")
            if status in {"empty", "ok"}:
                return extracted
            if status == "waiting_empty":
                if waiting_empty_since is None:
                    waiting_empty_since = time.monotonic()
                elif time.monotonic() - waiting_empty_since >= 1.5:
                    return {
                        "status": "empty",
                        "layout": "unknown",
                        "cards": [],
                        "has_no_more": True,
                        "has_load_more": False,
                        "current_path": str(extracted.get("current_path") or ""),
                    }
                if self._delay_fn(min(0.25, max(0.0, deadline - time.monotonic())), self._stopped):
                    raise CollectionStopped("COLLECTION_STOPPED")
                continue

            if self._delay_fn(min(0.2, max(0.0, deadline - time.monotonic())), self._stopped):
                raise CollectionStopped("COLLECTION_STOPPED")
        return None

    def _scroll_jobs_to_bottom_and_wait(
        self,
        extract_script: str,
        *,
        city_code: str,
        page_url: str,
        prev_total_cards: int,
        deadline: float,
    ) -> tuple[dict | None, list[Card]]:
        scroll_deadline = min(deadline - 0.25, time.monotonic() + self._scroll_load_timeout)
        last_extracted: dict | None = None
        step_idx = 0
        while time.monotonic() < scroll_deadline:
            safety_state = self._zhilian_safety(deadline, mode="list", tab="list")
            if safety_state == "waiting":
                if self._delay_fn(min(self._scroll_poll_interval, max(0.0, scroll_deadline - time.monotonic())), self._stopped):
                    raise CollectionStopped("COLLECTION_STOPPED")
                continue

            step_idx += 1
            scroll_info = self._read_tab(ZHILIAN_SCROLL_BOTTOM_SCRIPT, deadline, tab="list", retry=False)
            at_bottom = bool(isinstance(scroll_info, dict) and scroll_info.get("at_bottom"))
            self.actions.append(f"zhilian_scroll_step:{step_idx}:bottom={at_bottom}")

            if not at_bottom and self._scroll_step_delay > 0:
                if self._delay_fn(min(self._scroll_step_delay, max(0.0, scroll_deadline - time.monotonic())), self._stopped):
                    raise CollectionStopped("COLLECTION_STOPPED")
                continue

            extracted = self._read_tab(extract_script, deadline, tab="list")
            if isinstance(extracted, dict) and extracted.get("status") == "ok":
                last_extracted = extracted
                raw_cards = extracted.get("cards") or []
                cards = self._parse_extracted_cards(raw_cards, city_code=city_code, page_url=page_url)
                new_cards = [c for c in cards if c.stable_job_id not in self._loaded_ids]
                if new_cards or len(raw_cards) > prev_total_cards:
                    return extracted, new_cards
                if extracted.get("has_no_more"):
                    return extracted, []

            wait_slice = min(self._scroll_poll_interval, max(0.0, scroll_deadline - time.monotonic()))
            if wait_slice <= 0:
                break
            if self._delay_fn(wait_slice, self._stopped):
                raise CollectionStopped("COLLECTION_STOPPED")
        return last_extracted, []

    def list_batch(self, batch_number: int, search: dict) -> list[Card]:
        self._phase = "list"
        self._sleep_range("throttle_list", self._list_delay_range, apply_multiplier=True)

        city_name = str((search.get("cities") or [""])[0]).strip()
        city_code = (
            str(search[SNAPSHOT_ZHILIAN_CITY_CODE])
            if SNAPSHOT_ZHILIAN_CITY_CODE in search
            else zhilian_city_code(city_name)
        )
        keyword = str((search.get("keywords") or [""])[0]).strip()
        raw_filters = search.get("zhilian_filters")
        filters_mapping = raw_filters if isinstance(raw_filters, Mapping) else None
        validated_filters = validate_zhilian_filters(filters_mapping)
        filter_sig = tuple(sorted(validated_filters.items()))
        combo_key = (city_code, keyword, filter_sig)

        search_url = build_zhilian_search_url(
            keyword=keyword,
            city_code=city_code,
            filters=filters_mapping,
            origin=self._origin,
        )
        deadline = time.monotonic() + max(self._list_timeout, self._scroll_load_timeout + 6.0)
        extract_script = build_zhilian_list_extract_script(city_name)

        is_new_combo = self._confirmed_combo != combo_key or not self._confirmed_search_url
        if is_new_combo:
            self._loaded_ids.clear()
            self._card_meta.clear()
            self._last_dom_card_count = 0
            self._navigate_tab(search_url, deadline, tab="list")
            self.actions.append(f"zhilian_search_navigate:batch={batch_number}")

            extracted = self._wait_for_list_extract(extract_script, deadline)
            if extracted is None:
                self.list_state = "no_progress"
                self.actions.append("list_no_progress:end_unknown")
                return []
            if extracted.get("status") == "empty":
                self.list_state = "confirmed_end"
                self.actions.append("list_end:empty")
                return []

            current_path = str(extracted.get("current_path") or "")
            self._confirmed_combo = combo_key
            if current_path.lower().startswith("/sou"):
                self._using_jobs_scroll_mode = False
                actual_url = self._read_tab("() => String(location.href || '')", deadline, tab="list")
                self._confirmed_search_url = (
                    str(actual_url) if isinstance(actual_url, str) and actual_url.startswith("http") else search_url
                )
            else:
                self._using_jobs_scroll_mode = True
                self._confirmed_search_url = search_url

            raw_cards = extracted.get("cards") or []
            self._last_dom_card_count = len(raw_cards)

            if batch_number == 1:
                cards = self._parse_extracted_cards(raw_cards, city_code=city_code, page_url=self._confirmed_search_url)
                new_cards = {c.stable_job_id: c for c in cards if c.stable_job_id not in self._loaded_ids}
                if new_cards:
                    self._loaded_ids.update(new_cards)
                    if extracted.get("has_no_more"):
                        self.list_state = "confirmed_end"
                        self.actions.append(f"list_extract_new_end:{len(new_cards)}:{extracted.get('layout', 'unknown')}")
                    else:
                        self.list_state = "advanced"
                        self.actions.append(f"list_extract_new:{len(new_cards)}:{extracted.get('layout', 'unknown')}")
                    return list(new_cards.values())
                self.list_state = "confirmed_end"
                self.actions.append("list_end:no_new_cards")
                return []

            # Resume recovery (fresh connector starting at batch_number > 1).
            if not self._using_jobs_scroll_mode:
                page_url = build_zhilian_page_url(str(self._confirmed_search_url), batch_number)
                self._navigate_tab(page_url, deadline, tab="list")
                self.actions.append(f"zhilian_page_navigate:page={batch_number}")
                paged = self._wait_for_list_extract(extract_script, deadline)
                if paged is None:
                    self.list_state = "no_progress"
                    self.actions.append("list_no_progress:end_unknown")
                    return []
                if paged.get("status") == "empty":
                    self.list_state = "confirmed_end"
                    self.actions.append("list_end:empty")
                    return []
                cards = self._parse_extracted_cards(paged.get("cards") or [], city_code=city_code, page_url=page_url)
                new_cards = {c.stable_job_id: c for c in cards if c.stable_job_id not in self._loaded_ids}
                if new_cards:
                    self._loaded_ids.update(new_cards)
                    self.list_state = "confirmed_end" if paged.get("has_no_more") else "advanced"
                    self.actions.append(f"list_extract_new:{len(new_cards)}:{paged.get('layout', 'unknown')}")
                    return list(new_cards.values())
                self.list_state = "confirmed_end"
                self.actions.append("list_end:no_new_cards")
                return []

            # New /jobs/ scroll mode resume: register page-1 cards as seen and smoothly scroll up to batch_number - 1 rounds.
            first_cards = self._parse_extracted_cards(raw_cards, city_code=city_code, page_url=self._confirmed_search_url)
            self._loaded_ids.update(c.stable_job_id for c in first_cards)
            if extracted.get("has_no_more"):
                self.list_state = "confirmed_end"
                self.actions.append("list_end:resume_no_more")
                return []

            for step in range(2, batch_number + 1):
                step_deadline = max(deadline, time.monotonic() + self._scroll_load_timeout + 2.0)
                scrolled_ext, step_new_cards = self._scroll_jobs_to_bottom_and_wait(
                    extract_script,
                    city_code=city_code,
                    page_url=self._confirmed_search_url,
                    prev_total_cards=self._last_dom_card_count,
                    deadline=step_deadline,
                )
                if isinstance(scrolled_ext, dict):
                    self._last_dom_card_count = max(self._last_dom_card_count, len(scrolled_ext.get("cards") or []))
                has_no_more = bool(isinstance(scrolled_ext, dict) and scrolled_ext.get("has_no_more"))
                deduped = {c.stable_job_id: c for c in step_new_cards if c.stable_job_id not in self._loaded_ids}
                if step < batch_number:
                    self._loaded_ids.update(deduped)
                    if has_no_more:
                        self.list_state = "confirmed_end"
                        self.actions.append(f"list_end:resume_no_more:step={step}")
                        return []
                    if not deduped:
                        self.list_state = "no_progress"
                        self.actions.append(f"list_no_progress:resume_step={step}")
                        return []
                    continue

                if deduped:
                    self._loaded_ids.update(deduped)
                    self.list_state = "confirmed_end" if has_no_more else "advanced"
                    self.actions.append(
                        f"list_extract_new:{len(deduped)}:{scrolled_ext.get('layout', 'unknown') if isinstance(scrolled_ext, dict) else 'unknown'}"
                    )
                    return list(deduped.values())
                if has_no_more:
                    self.list_state = "confirmed_end"
                    self.actions.append("list_end:no_more")
                    return []
                self.list_state = "no_progress"
                self.actions.append("list_no_progress:scroll_timeout")
                return []

        # Subsequent batch on the same confirmed combo.
        if self._using_jobs_scroll_mode:
            scrolled_ext, step_new_cards = self._scroll_jobs_to_bottom_and_wait(
                extract_script,
                city_code=city_code,
                page_url=str(self._confirmed_search_url),
                prev_total_cards=self._last_dom_card_count,
                deadline=deadline,
            )
            if isinstance(scrolled_ext, dict):
                self._last_dom_card_count = max(self._last_dom_card_count, len(scrolled_ext.get("cards") or []))
            has_no_more = bool(isinstance(scrolled_ext, dict) and scrolled_ext.get("has_no_more"))
            deduped = {c.stable_job_id: c for c in step_new_cards if c.stable_job_id not in self._loaded_ids}
            if deduped:
                self._loaded_ids.update(deduped)
                self.list_state = "confirmed_end" if has_no_more else "advanced"
                self.actions.append(
                    f"list_extract_new:{len(deduped)}:{scrolled_ext.get('layout', 'unknown') if isinstance(scrolled_ext, dict) else 'unknown'}"
                )
                return list(deduped.values())
            if has_no_more:
                self.list_state = "confirmed_end"
                self.actions.append("list_end:no_more")
                return []
            self.list_state = "no_progress"
            self.actions.append("list_no_progress:scroll_timeout")
            return []

        # Legacy /sou/ direct pagination fallback.
        page_url = build_zhilian_page_url(str(self._confirmed_search_url), batch_number)
        self._navigate_tab(page_url, deadline, tab="list")
        self.actions.append(f"zhilian_page_navigate:page={batch_number}")
        extracted = self._wait_for_list_extract(extract_script, deadline)
        if extracted is None:
            self.list_state = "no_progress"
            self.actions.append("list_no_progress:end_unknown")
            return []
        if extracted.get("status") == "empty":
            self.list_state = "confirmed_end"
            self.actions.append("list_end:empty")
            return []
        cards = self._parse_extracted_cards(extracted.get("cards") or [], city_code=city_code, page_url=page_url)
        new_cards = {c.stable_job_id: c for c in cards if c.stable_job_id not in self._loaded_ids}
        if new_cards:
            self._loaded_ids.update(new_cards)
            self.list_state = "confirmed_end" if extracted.get("has_no_more") else "advanced"
            self.actions.append(f"list_extract_new:{len(new_cards)}:{extracted.get('layout', 'unknown')}")
            return list(new_cards.values())
        self.list_state = "confirmed_end"
        self.actions.append("list_end:no_new_cards")
        return []

    def _detail_split_pane(self, stable_job_id: str, meta: dict) -> Detail:
        card_index = int(meta.get("card_index") or 0)
        expected_title = str(meta.get("title") or "").strip()
        click_deadline = time.monotonic() + max(5.0, self._split_detail_timeout + 4.0)

        pre_raw = self._read_tab(ZHILIAN_DETAIL_EXTRACT_SCRIPT, click_deadline, tab="list")
        pre_active_id = ""
        pre_body_sig = ""
        if isinstance(pre_raw, dict):
            pre_active_id = str(pre_raw.get("active_job_id") or "").strip()
            pre_body_sig = (
                f"{str(pre_raw.get('title') or '').strip()}|"
                f"{str(pre_raw.get('salary') or '').strip()}|"
                f"{str(pre_raw.get('company') or '').strip()}|"
                f"{str(pre_raw.get('raw_text') or '').strip()[:120]}"
            )

        clicked = False
        click_script = build_zhilian_split_click_script(card_index, stable_job_id)
        for attempt in range(self._split_click_max_retries + 1):
            if self._stopped():
                raise CollectionStopped("COLLECTION_STOPPED")
            res = self._read_tab(click_script, click_deadline, tab="list", retry=False)
            if isinstance(res, dict) and res.get("clicked") is True:
                clicked = True
                self.actions.append(f"zhilian_split_click:{stable_job_id}:attempt={attempt + 1}")
                break
            self.actions.append(f"zhilian_split_click_miss:{stable_job_id}:attempt={attempt + 1}")
            if attempt < self._split_click_max_retries:
                self._sleep_seconds(f"zhilian_split_retry_wait:{attempt + 1}", self._split_click_retry_delay)

        if not clicked:
            raise DetailPageTimeoutError("zhilian_split_click_miss")

        poll_deadline = time.monotonic() + self._split_detail_timeout
        while time.monotonic() < poll_deadline:
            safety_state = self._zhilian_safety(max(poll_deadline + 1.0, time.monotonic() + 1.0), mode="detail", tab="list")
            if safety_state == "waiting":
                if self._delay_fn(min(self._split_detail_poll_interval, max(0.0, poll_deadline - time.monotonic())), self._stopped):
                    raise CollectionStopped("COLLECTION_STOPPED")
                continue

            raw = self._read_tab(ZHILIAN_DETAIL_EXTRACT_SCRIPT, max(poll_deadline + 1.0, time.monotonic() + 1.0), tab="list")
            if isinstance(raw, dict):
                if raw.get("closed"):
                    self.actions.append(f"detail_unavailable:{stable_job_id}:job_closed")
                    raise JobUnavailableError("job_closed")
                jd_text = str(raw.get("raw_text") or "").strip()
                cur_title = str(raw.get("title") or "").strip()
                cur_salary = str(raw.get("salary") or "").strip()
                cur_company = str(raw.get("company") or "").strip()
                cur_body_sig = f"{cur_title}|{cur_salary}|{cur_company}|{jd_text[:120]}"
                meaningful = len(re.sub(r"[\W_]+", "", jd_text))
                strict_title_match = bool(
                    expected_title
                    and cur_title
                    and (expected_title == cur_title or expected_title in cur_title or cur_title in expected_title)
                )
                title_matches = not expected_title or not cur_title or strict_title_match
                already_active = bool(pre_active_id) and pre_active_id == stable_job_id
                default_first_selected = (
                    card_index == 0
                    and (not pre_active_id or bool(_SYNTHETIC_SPLIT_ID_RE.fullmatch(stable_job_id)))
                    and strict_title_match
                )
                content_ready = (
                    (cur_body_sig != pre_body_sig)
                    or (already_active and title_matches)
                    or default_first_selected
                    or not pre_body_sig.strip("|")
                )
                if meaningful >= 20 and content_ready and title_matches:
                    raw_tags = raw.get("tags") if isinstance(raw.get("tags"), list) else []
                    emp_type = infer_zhilian_employment_type(cur_title, *[str(t) for t in raw_tags])
                    self.actions.append(f"detail_extract_split:{stable_job_id}")
                    return Detail(
                        raw_text=jd_text,
                        acquired_at=str(raw.get("acquired_at") or datetime.now(timezone.utc).isoformat()),
                        salary=str(raw.get("salary") or "").strip(),
                        company=str(raw.get("company") or "").strip(),
                        title=cur_title,
                        city=normalize_city(str(raw.get("city") or "")),
                        detail_url=_validated_zhilian_detail_url(str(raw.get("detail_url") or "")),
                        employment_type=emp_type,
                    )

            wait_slice = min(self._split_detail_poll_interval, max(0.0, poll_deadline - time.monotonic()))
            if wait_slice <= 0:
                break
            if self._delay_fn(wait_slice, self._stopped):
                raise CollectionStopped("COLLECTION_STOPPED")

        self.actions.append(f"detail_timeout_split:{stable_job_id}")
        raise DetailPageTimeoutError("zhilian_split_detail_timeout")

    def _detail_classic_tab(self, stable_job_id: str) -> Detail:
        deadline = time.monotonic() + self._detail_timeout
        url = f"{self._origin}/jobdetail/{stable_job_id}.htm"
        self.actions.append(f"detail_navigate:{stable_job_id}")
        try:
            self._navigate_tab(url, deadline, tab="detail", expected_job_id=stable_job_id)
            while time.monotonic() < deadline - 0.15:
                safety_state = self._zhilian_safety(deadline, mode="detail", tab="detail", expected_job_id=stable_job_id)
                if safety_state == "waiting":
                    if self._delay_fn(min(0.15, max(0.0, deadline - time.monotonic())), self._stopped):
                        raise CollectionStopped("COLLECTION_STOPPED")
                    continue

                raw = self._read_tab(ZHILIAN_DETAIL_EXTRACT_SCRIPT, deadline, tab="detail", expected_job_id=stable_job_id)
                if raw == "waiting" or not isinstance(raw, dict):
                    if self._delay_fn(min(0.2, max(0.0, deadline - time.monotonic())), self._stopped):
                        raise CollectionStopped("COLLECTION_STOPPED")
                    continue

                if raw.get("closed"):
                    self.actions.append(f"detail_unavailable:{stable_job_id}:job_closed")
                    raise JobUnavailableError("job_closed")

                jd_text = str(raw.get("raw_text") or "").strip()
                if len(re.sub(r"[\W_]+", "", jd_text)) >= 20:
                    cur_title = str(raw.get("title") or "").strip()
                    raw_tags = raw.get("tags") if isinstance(raw.get("tags"), list) else []
                    emp_type = infer_zhilian_employment_type(cur_title, *[str(t) for t in raw_tags])
                    self.actions.append(f"detail_extract_classic:{stable_job_id}")
                    return Detail(
                        raw_text=jd_text,
                        acquired_at=str(raw.get("acquired_at") or datetime.now(timezone.utc).isoformat()),
                        salary=str(raw.get("salary") or "").strip(),
                        company=str(raw.get("company") or "").strip(),
                        title=cur_title,
                        city=normalize_city(str(raw.get("city") or "")),
                        detail_url=_validated_zhilian_detail_url(str(raw.get("detail_url") or "")),
                        employment_type=emp_type,
                    )

                if self._delay_fn(min(0.2, max(0.0, deadline - time.monotonic())), self._stopped):
                    raise CollectionStopped("COLLECTION_STOPPED")

            self.actions.append(f"detail_timeout_classic:{stable_job_id}")
            raise DetailPageTimeoutError("detail_navigate_timeout")
        except TimeoutError:
            if not self._closed and self.terminal_error is None:
                raise DetailPageTimeoutError("detail_navigate_timeout") from None
            raise

    def detail(self, stable_job_id: str) -> Detail:
        sid = str(stable_job_id or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{2,128}", sid):
            raise ValueError("INVALID_ZHILIAN_JOB_ID")
        self.check_terminal()
        if self._closed:
            raise RuntimeError("CDP_DISCONNECTED")

        self._phase = "detail"
        self._sleep_range("throttle_detail", self._detail_delay_range, apply_multiplier=True)
        meta = self._card_meta.get(sid)
        if meta and meta.get("layout") == "split":
            return self._detail_split_pane(sid, meta)
        if _SYNTHETIC_SPLIT_ID_RE.fullmatch(sid):
            self.actions.append(f"detail_skip_split_context_missing:{sid}")
            raise DetailPageTimeoutError("zhilian_split_context_missing")
        return self._detail_classic_tab(sid)


class ZhilianFixtureConnector:
    """Offline deterministic read-only Zhilian connector for fast tests and fixture mode."""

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
        self.actions.append(f"zhilian_list:{batch_number}")
        if self.fixture_id == "local-safety":
            raise SafetySignal("captcha")
        if batch_number > 1:
            self.list_state = "confirmed_end"
            return []
        self.list_state = "confirmed_end"
        city = str((search.get("cities") or ["北京"])[0])
        return [
            Card(
                stable_job_id="CC100000001J40001",
                url="https://www.zhaopin.com/jobdetail/CC100000001J40001.htm?refcode=4019",
                title="Python 后端开发工程师",
                company="",  # Intentionally empty at list stage to exercise Detail.company backfill!
                city=f"{city}-朝阳区",
                salary="1.2-2万",
                experience="3-5年",
                education="本科",
                employment_type="unknown",
            ),
            Card(
                stable_job_id="CC100000002J40002",
                url="https://jobs.zhaopin.com/CC100000002J40002.htm",
                title="AI 平台研发工程师",
                company="虚构智联云科有限公司",
                city=f"{city}-海淀区",
                salary="",  # Backfilled from detail
                experience="1-3年",
                education="本科",
                employment_type="unknown",
            ),
            Card(
                stable_job_id="CC100000003J40003",
                url="https://www.zhaopin.com/jobdetail/CC100000003J40003.htm",
                title="异地全栈开发工程师",
                company="虚构异地数科",
                city="上海-浦东新区" if city != "上海" else "深圳-南山区",
                salary="1.5-2.5万",
                experience="3-5年",
                education="本科",
                employment_type="unknown",
            ),
        ]

    def detail(self, stable_job_id: str) -> Detail:
        self.actions.append(f"zhilian_detail:{stable_job_id}")
        raw = (
            "岗位职责\n"
            "1. 负责核心后端接口研发与自动化测试体系建设，包含账号安全验证码防刷机制设计。\n"
            "2. 持续优化数据采集与离线分析流水线稳定性。\n"
            "任职要求\n"
            "1. 熟悉 Python、FastAPI、SQLite 与 HTTP 协议。\n"
            "2. 具备良好的工程素养与跨团队协作能力。\n"
            "福利待遇\n"
            "周末双休、五险一金、年度体检。\n"
            "来自智联招聘"
        )
        if stable_job_id == "CC100000001J40001":
            return Detail(
                raw_text=raw,
                acquired_at=datetime.now(timezone.utc).isoformat(),
                salary="1.2-2万",
                company="虚构智联回填科技有限公司",
                title="Python 后端开发工程师",
                employment_type="unknown",
            )
        return Detail(
            raw_text=raw,
            acquired_at=datetime.now(timezone.utc).isoformat(),
            salary="1.5-2.2万",
            company="虚构智联云科有限公司",
            title="AI 平台研发工程师",
            employment_type="unknown",
        )

    def wait(self, _seconds: float, stopped: Callable[[], bool]) -> bool:
        return stopped()
