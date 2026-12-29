"""Read-only Liepin connectors (Node 22+ native WebSocket CDP & offline fixture)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
import json
import random
import re
import time
from urllib.parse import urlsplit, urlunsplit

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
from backend.collection.identity import extract_liepin_job_id, normalize_job_url
from backend.collection.liepin_cities import SNAPSHOT_LIEPIN_CITY_CODE, liepin_city_code
from backend.collection.liepin_filters import build_liepin_search_url
from backend.collection.schemas import Card, Detail


LIEPIN_LIST_DELAY_RANGE: tuple[float, float] = (20.0, 35.0)
LIEPIN_DETAIL_DELAY_RANGE: tuple[float, float] = (15.0, 28.0)
LIEPIN_SCROLL_STEP_DELAY_RANGE: tuple[float, float] = (0.35, 0.85)
LIEPIN_SPLIT_DETAIL_TIMEOUT_SECONDS: float = 6.0
LIEPIN_SPLIT_DETAIL_POLL_INTERVAL_SECONDS: float = 0.25
LIEPIN_SPLIT_CLICK_SETTLE_SECONDS: float = 0.25


# Visible-element safety detector only; never scans long JD prose for "验证" or "登录".
LIEPIN_SAFETY_SCRIPT = r"""() => {
 try {
  if (!document || !document.documentElement) return '';
  const path = String(location.pathname || '');
  if (/(?:^|\/)(?:verify|captcha|security)(?:\/|\.|$)/i.test(path)) return 'captcha';
  if (/(?:^|\/)(?:login|signin|passport)(?:\/|\.|$)/i.test(path)) return 'login_required';

  const title = String(document.title || '').trim();
  if (/安全验证|人机验证|滑动验证|验证码/.test(title)) return 'captcha';
  if (/请先登录|账号登录|扫码登录|登录.*猎聘|猎聘.*登录/.test(title)) return 'login_required';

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
      if (typeof el.getBoundingClientRect !== 'function') return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    } catch {
      return false;
    }
  };

  for (const frame of document.querySelectorAll('iframe[src*="captcha"], iframe[src*="verify"]')) {
    if (isVisible(frame)) return 'captcha';
  }
  for (const el of document.querySelectorAll('.verify-container, .captcha-container')) {
    if (isVisible(el)) return 'captcha';
  }
  for (const el of document.querySelectorAll('.login-container, input[type="password"]')) {
    if (isVisible(el)) return 'login_required';
  }
  for (const dlg of document.querySelectorAll('[role="dialog"]')) {
    if (!isVisible(dlg)) continue;
    const text = String(dlg.innerText || '').replace(/退出登录/g, '').trim();
    if (/验证码|安全验证|人机验证|滑动验证|滑块|拼图验证/.test(text)) return 'captcha';
    if (/请先登录|扫码登录|手机登录|账号登录|密码登录|登录\/注册|登录后查看|立即登录|验证码登录/.test(text)) return 'login_required';
  }

  const root = document.body || document.documentElement;
  const compact = root ? String(root.innerText || '').replace(/\s+/g, '') : '';
  if (compact.length > 0 && compact.length < 180) {
    if (/操作频繁|访问频繁|请求过于频繁|频率限制/.test(compact)) return 'rate_limit';
    if (/账号异常|账号受限/.test(compact)) return 'account_abnormal';
    if (/安全验证|人机验证|验证码|滑动验证|滑块/.test(compact)) return 'captcha';
  }
  const compactNoLogout = compact.replace(/退出登录/g, '');
  if (compactNoLogout.length > 0 && compactNoLogout.length < 400) {
    if (/请先登录|扫码登录|登录后查看|立即登录|账号登录|密码登录|登录失效|重新登录/.test(compactNoLogout)) {
      return 'login_required';
    }
  }
  return '';
 } catch {
  return '';
 }
}"""


# Pure DOM stable list extraction; zero CSS-module random hash dependency.
# Supports legacy single-column anchors and new split-pane cards (.job-list-item / .search-job-card).
LIEPIN_LIST_EXTRACT_SCRIPT = r"""() => {
 try {
  if (!document || !document.documentElement) return { status: 'waiting', cards: [] };
  const visible = el => {
    try {
      if (!el || el.nodeType !== 1) return false;
      const s = getComputedStyle(el);
      if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity) === 0) return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    } catch { return false; }
  };
  const clean = s => String(s || '').replace(/\s+/g, ' ').trim();
  const salaryRe = /(?:\d+(?:\.\d+)?\s*(?:[-—－~至]\s*\d+(?:\.\d+)?)?\s*(?:[kK万](?:[·•・]\d+薪)?|元\/[天时月日周])|面议)/;
  const salaryExactRe = /^(?:\d+(?:\.\d+)?\s*(?:[-—－~至]\s*\d+(?:\.\d+)?)?\s*(?:[kK万](?:[·•・]\d+薪)?|元\/[天时月日周])|面议)$/;
  const expRe = /(?:经验不限|应届|在校|实习|\d+\s*[-—－~至]\s*\d+\s*年|\d+年以内|\d+年以上)/;
  const expExactRe = /^(?:经验不限|应届(?:毕业生|生)?|在校(?:生)?|实习|\d+\s*[-—－~至]\s*\d+\s*年|\d+年以内|\d+年以上)$/;
  const eduRe = /(?:学历不限|初中|高中|中专|大专|本科|硕士|博士|统招)/;
  const eduExactRe = /^(?:学历不限|初中(?:及以下)?|高中|中专|中技|大专|本科|统招本科|硕士|博士|MBA\/EMBA)$/;
  const cityDashRe = /^[\u4e00-\u9fa5]{2,8}(?:[-—－·][\u4e00-\u9fa5]{2,10})+$/;
  const cityShortRe = /^[\u4e00-\u9fa5]{2,5}$/;
  const cityNoiseRe = /(?:人|融资|上市|小时|天|周|月|更新|活跃|在线|刚刚|今日|回复|急聘|猎头|全职|兼职|实习|直招|内推|热门|推荐|最新|公司|企业|集团|有限|科技|行业|经验|学历|不限|面议|薪)/;

  const anchors = Array.from(document.querySelectorAll('a[data-nick="job-detail-job-info"]'));
  if (anchors.length) {
    const cards = [];
    for (const a of anchors) {
      if (!visible(a)) continue;
      const href = String(a.getAttribute('href') || '').trim();
      let jobId = String(a.getAttribute('data-jobid') || '').trim();
      if (!/^[1-9][0-9]*$/.test(jobId)) {
        const m = href.match(/\/(?:job|a)\/([1-9][0-9]*)\.shtml/);
        jobId = m ? m[1] : '';
      }
      if (!jobId) continue;

      const box = a.closest('.job-detail-box') || a.closest('.job-card-pc-container') || a.parentElement || a;
      const titleNode = a.querySelector('.ellipsis-1') || a;
      const rawTitle = clean(titleNode.innerText).replace(/【[^】]*】/g, '').replace(/^招聘\s*/, '').trim();

      const companyNode =
        box.querySelector("div[data-nick='job-detail-company-info'] .ellipsis-1") ||
        box.querySelector("[data-nick='job-detail-company-info'] .ellipsis-1") ||
        box.querySelector("[data-nick='job-detail-company-info']");
      const company = clean(companyNode?.innerText || '');

      let city = '';
      const dqBox = box.querySelector('.job-dq-box');
      const citySource = clean(dqBox?.innerText || a.innerText || '');
      const bracketMatch = citySource.match(/【([^】]+)】/);
      if (bracketMatch) {
        city = clean(bracketMatch[1]);
      } else if (dqBox) {
        city = clean(dqBox.innerText).replace(/[【】\[\]]/g, '').trim();
      }

      let salary = '';
      const salaryNode = box.querySelector('.job-salary');
      if (salaryNode && visible(salaryNode)) {
        salary = clean(salaryNode.innerText).replace(/\s+/g, '');
      }
      if (!salary) {
        for (const node of box.querySelectorAll('span, div, p, strong')) {
          if (!visible(node) || node.children.length > 0) continue;
          const txt = clean(node.innerText);
          if (!txt || txt.length > 24) continue;
          if (salaryRe.test(txt)) {
            salary = txt.replace(/\s+/g, '');
            break;
          }
        }
      }

      let experience = '';
      let education = '';
      const skipTexts = new Set([rawTitle, company, city, salary].filter(Boolean));
      for (const node of box.querySelectorAll('.job-labels-box span, .labels-tag, span, li')) {
        if (!visible(node) || node.children.length > 0) continue;
        if (node.closest("div[data-nick='job-detail-company-info']")) continue;
        const txt = clean(node.innerText).replace(/[【】]/g, '').trim();
        if (!txt || txt.length > 20 || skipTexts.has(txt)) continue;
        if (!experience && expRe.test(txt)) {
          experience = txt;
        } else if (!education && eduRe.test(txt)) {
          education = txt;
        }
      }

      cards.push({
        stable_job_id: jobId,
        raw_job_id: jobId,
        job_kind: /\/a\//.test(href) ? '1' : '',
        url: href || `/job/${jobId}.shtml`,
        title: rawTitle,
        company,
        city,
        salary,
        experience,
        education,
        employment_type: 'unknown',
        layout: 'legacy',
        card_index: cards.length,
        has_split_detail: false,
      });
    }
    return { status: 'ok', cards, layout: 'legacy', has_split_detail: false };
  }

  // New split-pane layout extraction (no random CSS hash classes).
  let splitCards = Array.from(document.querySelectorAll('.job-list-item')).map(item =>
    item.querySelector('.job-card-pc-container.search-job-card[data-tlg-elem-id="c_pc_search_kw_job_card"]') ||
    item.querySelector('.job-card-pc-container.search-job-card') ||
    item.querySelector('.search-job-card') ||
    item
  );
  if (!splitCards.length) {
    splitCards = Array.from(
      document.querySelectorAll('.job-card-pc-container.search-job-card[data-tlg-elem-id="c_pc_search_kw_job_card"], .job-card-pc-container.search-job-card')
    );
  }
  if (!splitCards.length) {
    const bodyText = String(document.body?.innerText || '');
    if (/没有找到|暂无满足|未找到/.test(bodyText)) {
      return { status: 'empty', cards: [], layout: 'unknown', has_split_detail: false };
    }
    return { status: 'waiting', cards: [], layout: 'unknown', has_split_detail: false };
  }

  const detailPaneEl = document.querySelector('.search-job-detail-card');
  const hasSplitDetail = Boolean(detailPaneEl && visible(detailPaneEl));

  const parseMetaFromTlgExt = raw => {
    const text = String(raw || '').trim();
    if (!text) return null;
    for (const candidate of [
      () => JSON.parse(decodeURIComponent(text)),
      () => JSON.parse(text),
    ]) {
      try {
        const obj = candidate();
        const jid = String(obj?.jobId ?? '').trim();
        const kind = String(obj?.jobKind ?? '').trim();
        if (/^[1-9][0-9]*$/.test(jid)) return { jobId: jid, jobKind: kind };
      } catch {}
    }
    return null;
  };

  const extractSplitJobMeta = card => {
    const containers = [card, ...Array.from(card.querySelectorAll('[data-tlg-ext]'))];
    for (const node of containers) {
      const ext = node.getAttribute?.('data-tlg-ext');
      const meta = parseMetaFromTlgExt(ext);
      if (meta) return meta;
    }
    const scmNodes = [card, ...Array.from(card.querySelectorAll('[data-tlg-scm]'))];
    for (const node of scmNodes) {
      const scm = String(node.getAttribute?.('data-tlg-scm') || '');
      const m = scm.match(/\bcid=(\d+)_([1-9][0-9]*)\b/);
      if (m) return { jobId: m[2], jobKind: m[1] };
    }
    const directNodes = [card, ...Array.from(card.querySelectorAll('[data-jobid]'))];
    for (const node of directNodes) {
      const jid = String(node.getAttribute?.('data-jobid') || '').trim();
      if (/^[1-9][0-9]*$/.test(jid)) return { jobId: jid, jobKind: '' };
    }
    for (const a of card.querySelectorAll('a[href]')) {
      const href = String(a.getAttribute('href') || '').trim();
      const m = href.match(/\/(job|a)\/([1-9][0-9]*)\.shtml/);
      if (m) return { jobId: m[2], jobKind: m[1] === 'a' ? '1' : '2' };
    }
    return { jobId: '', jobKind: '' };
  };

  const seenIds = new Set();
  const cards = [];
  for (const card of splitCards) {
    if (!visible(card)) continue;
    const { jobId, jobKind } = extractSplitJobMeta(card);
    if (!jobId || seenIds.has(jobId)) continue;
    seenIds.add(jobId);

    let href = '';
    for (const a of card.querySelectorAll('a[href]')) {
      const candidate = String(a.getAttribute('href') || '').trim();
      if (candidate && !candidate.startsWith('#') && !/^javascript:/i.test(candidate) && /\/(?:job|a)\/[1-9][0-9]*\.shtml/.test(candidate)) {
        href = candidate;
        break;
      }
    }

    const companyContainer = card.querySelector('[data-nick="job-detail-company-info"]');
    const companyTitleNode =
      card.querySelector('[data-nick="job-detail-company-info"] span[title]') ||
      card.querySelector('[data-nick="job-detail-company-info"] .ellipsis-1') ||
      companyContainer;
    const company = clean(companyTitleNode?.getAttribute?.('title') || companyTitleNode?.innerText || '');

    let salary = '';
    const salaryNode = card.querySelector('.job-salary');
    if (salaryNode && visible(salaryNode)) {
      salary = clean(salaryNode.innerText).replace(/\s+/g, '');
    }
    if (!salary) {
      for (const node of card.querySelectorAll('span, div, p, strong')) {
        if (!visible(node) || node.children.length > 0) continue;
        if (node.closest('[data-nick="job-detail-company-info"]')) continue;
        const txt = clean(node.innerText);
        if (!txt || txt.length > 24) continue;
        if (salaryRe.test(txt)) {
          salary = txt.replace(/\s+/g, '');
          break;
        }
      }
    }

    const isNonTitleTag = txt =>
      !txt ||
      txt === company ||
      salaryExactRe.test(txt.replace(/\s+/g, '')) ||
      expExactRe.test(txt) ||
      eduExactRe.test(txt) ||
      cityDashRe.test(txt);

    let rawTitle = '';
    let titleNode = null;
    for (const node of card.querySelectorAll('span[title]')) {
      if (!visible(node)) continue;
      if (node.closest('[data-nick="job-detail-company-info"]')) continue;
      if (node.closest('.job-dq-box')) continue;
      const candidate = clean(node.getAttribute('title') || node.innerText || '');
      if (isNonTitleTag(candidate)) continue;
      rawTitle = candidate.replace(/【[^】]*】/g, '').replace(/^招聘\s*/, '').trim();
      titleNode = node;
      break;
    }
    if (!rawTitle) {
      for (const node of card.querySelectorAll('h1, h2, h3, h4, .ellipsis-1, [class*="title"], span, div, p')) {
        if (!visible(node)) continue;
        if (node.closest('[data-nick="job-detail-company-info"]')) continue;
        if (node.closest('.job-dq-box')) continue;
        if (node.children.length > 0 && !node.matches('h1, h2, h3, h4, .ellipsis-1')) continue;
        const candidate = clean(node.getAttribute?.('title') || node.innerText || '');
        if (isNonTitleTag(candidate)) continue;
        rawTitle = candidate.replace(/【[^】]*】/g, '').replace(/^招聘\s*/, '').trim();
        titleNode = node;
        break;
      }
    }

    let experience = '';
    let education = '';
    const leafNodes = [];
    for (const node of card.querySelectorAll('span, li, div, p')) {
      if (!visible(node) || node.children.length > 0) continue;
      if (node.closest('[data-nick="job-detail-company-info"]')) continue;
      if (titleNode && (node === titleNode || titleNode.contains(node))) continue;
      const txt = clean(node.innerText).replace(/[【】]/g, '').trim();
      if (!txt || txt === rawTitle || txt === company || txt.replace(/\s+/g, '') === salary) continue;
      leafNodes.push({ node, txt });
      if (txt.length <= 16) {
        if (!experience && expRe.test(txt) && !eduExactRe.test(txt)) {
          experience = txt;
        } else if (!education && eduRe.test(txt)) {
          education = txt;
        }
      }
    }

    let city = '';
    const dqBox = card.querySelector('.job-dq-box');
    if (dqBox && visible(dqBox)) {
      const dqText = clean(dqBox.innerText);
      const bm = dqText.match(/【([^】]+)】/);
      city = bm ? clean(bm[1]) : dqText.replace(/[【】\[\]]/g, '').trim();
    }
    if (!city) {
      const excluded = new Set([rawTitle, company, salary, experience, education].filter(Boolean));
      let shortFallback = '';
      for (const { txt } of leafNodes) {
        if (excluded.has(txt) || salaryExactRe.test(txt.replace(/\s+/g, '')) || expExactRe.test(txt) || eduExactRe.test(txt)) continue;
        if (cityDashRe.test(txt)) {
          city = txt;
          break;
        }
        if (!shortFallback && cityShortRe.test(txt) && !cityNoiseRe.test(txt)) {
          shortFallback = txt;
        }
      }
      if (!city && shortFallback) city = shortFallback;
    }

    cards.push({
      stable_job_id: jobId,
      raw_job_id: jobId,
      job_kind: jobKind,
      url: href,
      title: rawTitle,
      company,
      city,
      salary,
      experience,
      education,
      employment_type: 'unknown',
      layout: 'split',
      card_index: cards.length,
      has_split_detail: hasSplitDetail,
    });
  }
  return { status: 'ok', cards, layout: 'split', has_split_detail: hasSplitDetail };
 } catch {
  return { status: 'waiting', cards: [], layout: 'unknown', has_split_detail: false };
 }
}"""


LIEPIN_DETAIL_STATE_SCRIPT = r"""() => {
 try {
  if (!document || !document.documentElement) return 'waiting';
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

  const intro = document.querySelector('section.job-intro-container');
  if (intro && isVisible(intro) && String(intro.innerText || '').trim().length > 0) {
    return 'ready';
  }

  const path = String(location.pathname || '');
  if (/(?:^|\/)(?:login|signin|passport|verify|captcha|security|zhaopin)(?:\/|\.|$)/i.test(path)) {
    return 'not_closed';
  }

  const recommendRoots = new Set();
  for (const el of document.querySelectorAll('section, aside, div')) {
    const txt = String(el.innerText || '');
    if (!txt.includes('投递了该职位的人还查看了以下职位')) continue;
    let isContainer = false;
    for (const child of el.children || []) {
      const childText = String(child.innerText || '').trim();
      if (childText.startsWith('投递了该职位的人还查看了以下职位')) {
        isContainer = true;
        break;
      }
    }
    if (isContainer || el.matches('section, aside')) {
      recommendRoots.add(el);
    }
  }
  const insideRecommend = el => {
    for (const root of recommendRoots) {
      if (root.contains(el)) return true;
    }
    return Boolean(el.closest('[data-nick="job-detail-job-info"], .recommend-job-list, .similar-jobs'));
  };

  const detailCard = document.querySelector('.search-job-detail-card');
  if (detailCard && isVisible(detailCard) && !insideRecommend(detailCard) && String(detailCard.innerText || '').trim().length >= 20) {
    return 'ready';
  }
  const introHeadingRe = /(?:职位描述|职位介绍|岗位职责)/;
  for (const sec of document.querySelectorAll('section')) {
    if (!isVisible(sec) || insideRecommend(sec)) continue;
    const text = String(sec.innerText || '').trim();
    if (text.length < 20) continue;
    const heading = sec.querySelector('h1, h2, h3, h4, header, strong');
    const headingText = String(heading?.innerText || text.slice(0, 24)).trim();
    if (introHeadingRe.test(headingText)) {
      return 'ready';
    }
  }

  const closedRe = /^(?:(?:该|此|本)?职位|(?:该|此|本)?岗位)(?:已停止招聘|停止招聘|已下线|已关闭|已暂停(?:招聘)?)[。！!]?$/;
  for (const el of document.querySelectorAll('div, p, span, h1, h2, h3, strong, section')) {
    if (!isVisible(el)) continue;
    if (el.closest('a, [role="link"]') || el.querySelector('a, [role="link"]')) continue;
    if (insideRecommend(el)) continue;
    const visibleChildren = Array.from(el.children || []).filter(isVisible);
    if (visibleChildren.length > 0) continue;
    const text = String(el.innerText || '').replace(/\s+/g, '').trim();
    if (text && closedRe.test(text)) {
      return 'job_closed';
    }
  }
  return 'waiting';
 } catch {
  return 'waiting';
 }
}"""


LIEPIN_DETAIL_EXTRACT_SCRIPT = r"""() => {
 const empty = () => ({
   raw_text: '',
   acquired_at: new Date().toISOString(),
   salary: '',
   benefits_text: '',
   unavailable_reason: '',
   hr_name: '',
   hr_title: '',
   hr_active: '',
 });
 try {
  if (!document || !document.documentElement) return empty();
  const isVisible = el => {
    try {
      if (!el || el.nodeType !== 1) return false;
      const s = getComputedStyle(el);
      if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity) === 0) return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    } catch { return false; }
  };
  const intro = document.querySelector('section.job-intro-container');
  let rawIntro = intro && isVisible(intro) ? String(intro.innerText || '').trim() : '';
  if (!rawIntro) {
    const recommendRoots = new Set();
    for (const el of document.querySelectorAll('section, aside, div')) {
      const txt = String(el.innerText || '');
      if (!txt.includes('投递了该职位的人还查看了以下职位')) continue;
      if (el.matches('section, aside')) recommendRoots.add(el);
    }
    const insideRecommend = el => {
      for (const root of recommendRoots) {
        if (root.contains(el)) return true;
      }
      return Boolean(el.closest('[data-nick="job-detail-job-info"], .recommend-job-list, .similar-jobs'));
    };
    const detailCard = document.querySelector('.search-job-detail-card');
    if (detailCard && isVisible(detailCard) && !insideRecommend(detailCard)) {
      rawIntro = String(detailCard.innerText || '').trim();
    }
    if (!rawIntro) {
      const introHeadingRe = /(?:职位描述|职位介绍|岗位职责)/;
      for (const sec of document.querySelectorAll('section')) {
        if (!isVisible(sec) || insideRecommend(sec)) continue;
        const text = String(sec.innerText || '').trim();
        if (text.length < 20) continue;
        const heading = sec.querySelector('h1, h2, h3, h4, header, strong');
        const headingText = String(heading?.innerText || text.slice(0, 24)).trim();
        if (introHeadingRe.test(headingText)) {
          rawIntro = text;
          break;
        }
      }
    }
  }
  const jd = rawIntro.replace(/^(?:职位介绍|职位描述)[：:\s]*/, '').trim();
  const salaryEl = document.querySelector('.job-salary');
  const detailSalary = salaryEl && isVisible(salaryEl)
    ? String(salaryEl.innerText || '').replace(/\s+/g, '')
    : '';
  return {
    raw_text: jd,
    acquired_at: new Date().toISOString(),
    salary: detailSalary,
    benefits_text: '',
    unavailable_reason: '',
    hr_name: '',
    hr_title: '',
    hr_active: '',
  };
 } catch {
  return empty();
 }
}"""


LIEPIN_SPLIT_DETAIL_EXTRACT_SCRIPT = r"""() => {
 const empty = () => ({
   present: false,
   title: '',
   salary: '',
   city: '',
   experience: '',
   education: '',
   company: '',
   hr_name: '',
   hr_title: '',
   hr_active: '',
   tags: [],
   raw_text: '',
   closed: false,
   acquired_at: new Date().toISOString(),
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
  const card = document.querySelector('.search-job-detail-card');
  if (!card || !isVisible(card)) return empty();

  const writeBtnRe = /^(?:聊一聊|立即沟通|打招呼|投递简历|立即投递|申请职位|收藏|已收藏|举报|微信分享|分享|查看全部|展开|收起)$/;
  const stripActionNoise = text =>
    String(text || '')
      .split(/\r?\n/)
      .map(line => line.trim())
      .filter(line => line && !writeBtnRe.test(line))
      .join('\n')
      .trim();

  const closedRe = /^(?:(?:该|此|本)?职位|(?:该|此|本)?岗位)(?:已停止招聘|停止招聘|已下线|已关闭|已暂停(?:招聘)?)[。！!]?$/;
  const fullCompact = clean(card.innerText).replace(/\s+/g, '');
  if (fullCompact.length < 40 && closedRe.test(fullCompact)) {
    return { ...empty(), present: true, closed: true };
  }

  const h2 = card.querySelector('h2');
  const title = clean(h2?.innerText || '')
    .replace(/【[^】]*】/g, '')
    .replace(/^招聘\s*/, '')
    .trim();

  const salaryRe = /(?:\d+(?:\.\d+)?\s*(?:[-—－~至]\s*\d+(?:\.\d+)?)?\s*(?:[kK万](?:[·•・]\d+薪)?|元\/[天时月日周])|面议)/;
  const expRe = /(?:经验不限|应届|在校|实习|\d+\s*[-—－~至]\s*\d+\s*年|\d+年以[内外上])/;
  const eduRe = /(?:学历不限|初中|高中|中专|大专|本科|硕士|博士|统招)/;
  const activeRe = /(?:在线|刚刚活跃|今日活跃|本日活跃|昨日活跃|本周活跃|本月活跃|近.+活跃|\d+分钟前|\d+小时前|\d+天前|\d+周前|\d+个月前|半年内活跃|一年内活跃)/;
  const cityDashRe = /^[\u4e00-\u9fa5]{2,8}(?:[-—－·\s][\u4e00-\u9fa5]{2,10})+$/;
  const cityShortRe = /^[\u4e00-\u9fa5]{2,5}$/;
  const cityNoiseRe = /(?:人|融资|上市|小时|天|周|月|更新|活跃|在线|刚刚|今日|回复|急聘|猎头|全职|兼职|实习|直招|内推|热门|推荐|最新|公司|企业|集团|有限|科技|行业|经验|学历|不限|面议|薪|聊一聊|收藏|举报|分享)/;

  // Locate heading sections inside .search-job-detail-card
  const h3List = Array.from(card.querySelectorAll('h3')).filter(isVisible);
  const headingContainers = new Map();
  for (const h3 of h3List) {
    const label = clean(h3.innerText);
    const container = h3.closest('section') || h3.parentElement;
    if (container && container !== card) {
      headingContainers.set(container, { label, h3 });
    }
  }
  const insideHeadingContainer = el => {
    for (const c of headingContainers.keys()) {
      if (c.contains(el)) return true;
    }
    return false;
  };

  let salary = '';
  const salaryEl = card.querySelector('.job-salary');
  if (salaryEl && isVisible(salaryEl)) {
    salary = clean(salaryEl.innerText).replace(/\s+/g, '');
  }

  let city = '';
  let experience = '';
  let education = '';
  for (const el of card.querySelectorAll('span, div, p, li, strong')) {
    if (!isVisible(el) || el.children.length > 0) continue;
    if (h2 && (el === h2 || h2.contains(el))) continue;
    if (insideHeadingContainer(el)) continue;
    if (el.closest('button')) continue;
    const txt = clean(el.innerText);
    if (!txt || txt.length > 28 || writeBtnRe.test(txt) || txt === title) continue;
    if (!salary && salaryRe.test(txt)) {
      salary = txt.replace(/\s+/g, '');
      continue;
    }
    if (!experience && expRe.test(txt)) {
      experience = txt;
      continue;
    }
    if (!education && eduRe.test(txt)) {
      education = txt;
      continue;
    }
    if (!city && (cityDashRe.test(txt) || (cityShortRe.test(txt) && !cityNoiseRe.test(txt)))) {
      city = txt;
    }
  }

  // Extract HR info from HR section (a <section> without h3 heading)
  let hrName = '';
  let hrTitle = '';
  let hrActive = '';
  for (const sec of card.querySelectorAll('section')) {
    if (!isVisible(sec) || headingContainers.has(sec) || sec.querySelector('h3')) continue;
    const leaves = Array.from(sec.querySelectorAll('span, div, p, strong'))
      .filter(el => isVisible(el) && el.children.length === 0 && !el.closest('button'))
      .map(el => clean(el.innerText))
      .filter(txt => txt && !writeBtnRe.test(txt));
    if (!leaves.length) continue;
    const hasActive = leaves.some(t => activeRe.test(t));
    const hasTitle = leaves.some(t => /HR|招聘|经理|总监|主管|专员|顾问|合伙人|负责人|BP|猎头/i.test(t));
    if (!hasActive && !hasTitle && leaves.length > 5) continue;
    for (const txt of leaves) {
      if (!hrActive && activeRe.test(txt)) {
        hrActive = txt;
      } else if (!hrName && txt.length <= 16 && !/·/.test(txt) && !salaryRe.test(txt)) {
        hrName = txt;
      } else if (!hrTitle && txt !== hrName && txt !== hrActive && txt.length <= 32) {
        hrTitle = txt;
      }
    }
    if (hrName || hrActive) break;
  }

  // Extract structured sections by h3: 职位描述 / 其他信息 / 公司信息
  let descText = '';
  let otherText = '';
  let company = '';
  const tags = [];

  for (const [container, { label, h3 }] of headingContainers.entries()) {
    const rawSec = stripActionNoise(container.innerText);
    const body = rawSec.startsWith(label) ? rawSec.slice(label.length).trim() : rawSec;
    if (/职位描述|职位介绍|岗位职责/.test(label)) {
      descText = body;
      for (const tagEl of container.querySelectorAll('li, span')) {
        if (!isVisible(tagEl) || tagEl.children.length > 0 || tagEl === h3) continue;
        const t = clean(tagEl.innerText);
        if (t && t.length <= 16 && t !== label && !writeBtnRe.test(t) && !tags.includes(t)) {
          tags.push(t);
        }
      }
    } else if (/其他信息/.test(label)) {
      otherText = body;
    } else if (/公司信息/.test(label)) {
      const lines = body.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
      if (lines.length) company = lines[0].slice(0, 80);
    }
  }

  let rawText = descText;
  if (rawText && otherText) {
    rawText = `${rawText}\n\n其他信息：\n${otherText}`;
  }
  if (!rawText) {
    rawText = stripActionNoise(card.innerText);
  }

  return {
    present: true,
    title,
    salary,
    city,
    experience,
    education,
    company,
    hr_name: hrName,
    hr_title: hrTitle,
    hr_active: hrActive,
    tags,
    raw_text: rawText,
    closed: false,
    acquired_at: new Date().toISOString(),
  };
 } catch {
  return empty();
 }
}"""


def build_liepin_split_click_script(raw_job_id: str, stable_job_id: str, card_index: int = -1) -> str:
    """Build strictly read-only script to click the inner .job-card-pc-container.search-job-card of a split-pane item."""
    candidates: list[str] = []
    for val in (raw_job_id, stable_job_id):
        cleaned = str(val or "").strip()
        if cleaned and cleaned not in candidates:
            candidates.append(cleaned)
        if cleaned.startswith("19") and len(cleaned) > 2 and cleaned[2:] not in candidates:
            candidates.append(cleaned[2:])
        if re.fullmatch(r"[1-9][0-9]*", cleaned) and len(cleaned) <= 8 and not cleaned.startswith("19"):
            prefixed = f"19{cleaned}"
            if prefixed not in candidates:
                candidates.append(prefixed)
    cand_json = json.dumps(candidates)
    idx = int(card_index)
    return (
        "() => {"
        " try {"
        "  const visible = el => {"
        "    try {"
        "      if (!el || el.nodeType !== 1) return false;"
        "      const s = getComputedStyle(el);"
        "      if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity) === 0) return false;"
        "      const r = el.getBoundingClientRect();"
        "      return r.width > 0 && r.height > 0;"
        "    } catch { return false; }"
        "  };"
        f"  const targetIds = new Set({cand_json});"
        "  const parseId = node => {"
        "    if (!node) return '';"
        "    const extNodes = [node, ...Array.from(node.querySelectorAll('[data-tlg-ext]'))];"
        "    for (const n of extNodes) {"
        "      const raw = String(n.getAttribute?.('data-tlg-ext') || '').trim();"
        "      if (!raw) continue;"
        "      for (const fn of [() => JSON.parse(decodeURIComponent(raw)), () => JSON.parse(raw)]) {"
        "        try { const jid = String(fn()?.jobId ?? '').trim(); if (/^[1-9][0-9]*$/.test(jid)) return jid; } catch {}"
        "      }"
        "    }"
        "    const scmNodes = [node, ...Array.from(node.querySelectorAll('[data-tlg-scm]'))];"
        "    for (const n of scmNodes) {"
        "      const m = String(n.getAttribute?.('data-tlg-scm') || '').match(/\\bcid=\\d+_([1-9][0-9]*)\\b/);"
        "      if (m) return m[1];"
        "    }"
        "    const directNodes = [node, ...Array.from(node.querySelectorAll('[data-jobid]'))];"
        "    for (const n of directNodes) {"
        "      const jid = String(n.getAttribute?.('data-jobid') || '').trim();"
        "      if (/^[1-9][0-9]*$/.test(jid)) return jid;"
        "    }"
        "    return '';"
        "  };"
        "  const items = Array.from(document.querySelectorAll('.job-list-item')).filter(visible);"
        "  let matchedCard = null;"
        "  let matchedItem = null;"
        "  for (const item of items) {"
        "    const inner = item.querySelector('.job-card-pc-container.search-job-card') || item.querySelector('.search-job-card');"
        "    if (!inner || !visible(inner)) continue;"
        "    const jid = parseId(inner) || parseId(item);"
        "    if (jid && targetIds.has(jid)) {"
        "      matchedCard = inner;"
        "      matchedItem = item;"
        "      break;"
        "    }"
        "  }"
        "  if (!matchedCard) {"
        "    const directCards = Array.from(document.querySelectorAll('.job-card-pc-container.search-job-card')).filter(visible);"
        "    for (const c of directCards) {"
        "      const jid = parseId(c);"
        "      if (jid && targetIds.has(jid)) { matchedCard = c; matchedItem = c.closest('.job-list-item') || c; break; }"
        "    }"
        f"    if (!matchedCard && {idx} >= 0 && {idx} < directCards.length) {{"
        f"      const cand = directCards[{idx}];"
        "      const jid = parseId(cand);"
        "      if (!jid || targetIds.has(jid)) { matchedCard = cand; matchedItem = cand.closest('.job-list-item') || cand; }"
        "    }"
        "  }"
        "  const hasDetailPane = Boolean(document.querySelector('.search-job-detail-card') && visible(document.querySelector('.search-job-detail-card')));"
        "  if (!matchedCard) {"
        "    return { found: false, clicked: false, already_active: false, has_detail_pane: hasDetailPane };"
        "  }"
        "  const cls = `${matchedCard.className || ''} ${matchedItem?.className || ''}`;"
        "  const alreadyActive = /(?:^|\\s|[-_])(?:active|selected|current)(?:$|\\s|[-_])/i.test(cls);"
        "  try { matchedCard.scrollIntoView({ block: 'center' }); } catch {}"
        "  matchedCard.click();"
        "  return { found: true, clicked: true, already_active: alreadyActive, has_detail_pane: hasDetailPane };"
        " } catch {"
        "  return { found: false, clicked: false, already_active: false, has_detail_pane: false };"
        " }"
        "}"
    )


def _is_allowed_liepin_host(host: str) -> bool:
    clean = str(host or "").lower().rstrip(".")
    return clean in {"liepin.com", "127.0.0.1", "localhost"} or clean.endswith(".liepin.com")


def _canonical_liepin_id_and_path(raw_id: str, job_kind: str = "") -> tuple[str, str]:
    """Derive canonical (stable_job_id, '/job/<id>.shtml' or '/a/<id>.shtml') from raw jobId & jobKind."""
    sid = str(raw_id or "").strip()
    kind = str(job_kind or "").strip()
    if kind == "1":
        return sid, f"/a/{sid}.shtml"
    if len(sid) <= 8 and not sid.startswith("19"):
        sid = f"19{sid}"
    return sid, f"/job/{sid}.shtml"


def resolve_liepin_card_identity(
    raw_sid: str,
    raw_url: str,
    *,
    job_kind: str = "",
) -> tuple[str, str] | None:
    """Validate Liepin card link domain and resolve canonical (stable_job_id, url), skipping dirty/foreign cards."""
    url_text = str(raw_url or "").strip()
    sid_text = str(raw_sid or "").strip()
    parsed = urlsplit(url_text) if url_text else None

    if parsed is not None:
        if parsed.username or parsed.password:
            return None
        scheme = (parsed.scheme or "").lower()
        host = (parsed.hostname or "").lower().rstrip(".")
        if scheme and scheme not in {"http", "https", "javascript"}:
            return None
        if scheme == "javascript":
            url_text = ""
            parsed = None
        elif host and not _is_allowed_liepin_host(host):
            return None

    sid = sid_text if re.fullmatch(r"[1-9][0-9]*", sid_text) else ""
    if not sid and url_text:
        sid = extract_liepin_job_id(url_text) or ""
    if not sid:
        return None

    if url_text and not url_text.startswith("#"):
        try:
            canonical_url = normalize_job_url("liepin", url_text)
        except ValueError:
            canonical_url = ""
        if canonical_url:
            url_sid = extract_liepin_job_id(canonical_url)
            if url_sid == sid:
                return sid, canonical_url

    canonical_sid, canonical_path = _canonical_liepin_id_and_path(sid, job_kind=job_kind)
    return canonical_sid, f"https://www.liepin.com{canonical_path}"


def _normalize_title_for_match(value: str) -> str:
    cleaned = re.sub(r"【[^】]*】", "", str(value or ""))
    cleaned = re.sub(r"^招聘\s*", "", cleaned)
    cleaned = re.sub(r"(?:\.\.\.|…)+$", "", cleaned)
    return re.sub(r"\s+", "", cleaned).lower()


def _liepin_titles_match(expected_title: str, actual_title: str) -> bool:
    exp = _normalize_title_for_match(expected_title)
    act = _normalize_title_for_match(actual_title)
    if not exp or not act:
        return True
    if exp == act or exp in act:
        return True
    actual_truncated = bool(re.search(r"(?:\.\.\.|…)+\s*$", str(actual_title or "")))
    return actual_truncated and exp.startswith(act)


def _normalize_company_for_match(value: str) -> str:
    cleaned = re.sub(r"(?:\.\.\.|…)+$", "", str(value or "").strip())
    return re.sub(r"[\s()（）\-—－·•・]+", "", cleaned).lower()


def _liepin_companies_match(expected_company: str, actual_company: str) -> bool:
    exp = _normalize_company_for_match(expected_company)
    act = _normalize_company_for_match(actual_company)
    if not exp or not act:
        return True
    if exp == act:
        return True
    if len(exp) >= 2 and exp in act:
        return True
    if len(act) >= 2 and act in exp:
        return True
    return False


def _scroll_step_script(delta_px: int) -> str:
    step = max(120, min(1400, int(delta_px)))
    return (
        "() => {"
        " const box = document.querySelector('.job-list-box');"
        " let pos = 0;"
        " if (box && box.scrollHeight > box.clientHeight) {"
        f"   box.scrollBy(0, {step});"
        "   box.dispatchEvent(new Event('scroll'));"
        "   pos = Math.round(box.scrollTop || 0);"
        " }"
        f" window.scrollBy(0, {step});"
        " window.dispatchEvent(new Event('scroll'));"
        " return pos || Math.round(window.scrollY || 0);"
        " }"
    )


class LiepinNativeChromeConnector(NativeChromeConnector):
    """Read-only Liepin connector over the controlled Node 22+ native WebSocket CDP channel."""

    paces_requests = True

    def __init__(
        self,
        cdp_url: str,
        *,
        delay_multiplier: float = 1.0,
        stopped: Callable[[], bool] | None = None,
        _test_origin: str | None = None,
        list_delay_range: tuple[float, float] = LIEPIN_LIST_DELAY_RANGE,
        detail_delay_range: tuple[float, float] = LIEPIN_DETAIL_DELAY_RANGE,
        scroll_step_delay_range: tuple[float, float] = LIEPIN_SCROLL_STEP_DELAY_RANGE,
        split_detail_timeout: float = LIEPIN_SPLIT_DETAIL_TIMEOUT_SECONDS,
        split_detail_poll_interval: float = LIEPIN_SPLIT_DETAIL_POLL_INTERVAL_SECONDS,
        split_click_settle_delay: float = LIEPIN_SPLIT_CLICK_SETTLE_SECONDS,
        delay_fn: Callable[[float, Callable[[], bool]], bool] | None = None,
        risk_confirm_delay: float = 0.25,
        list_timeout: float | None = None,
        detail_timeout: float | None = None,
    ):
        super().__init__(
            cdp_url,
            delay_multiplier=delay_multiplier,
            stopped=stopped,
            _test_origin=_test_origin,
            risk_confirm_delay=risk_confirm_delay,
            site_profile="liepin",
        )
        self._list_delay_range = (max(0.0, float(list_delay_range[0])), max(0.0, float(list_delay_range[1])))
        self._detail_delay_range = (max(0.0, float(detail_delay_range[0])), max(0.0, float(detail_delay_range[1])))
        self._scroll_step_delay_range = (
            max(0.0, float(scroll_step_delay_range[0])),
            max(0.0, float(scroll_step_delay_range[1])),
        )
        self._split_detail_timeout = max(0.5, float(split_detail_timeout))
        self._split_detail_poll_interval = max(0.05, float(split_detail_poll_interval))
        self._split_click_settle_delay = max(0.0, float(split_click_settle_delay))
        self._delay_fn = delay_fn or interruptible_wait
        if list_timeout is not None:
            self._list_timeout = max(2.0, float(list_timeout))
        if detail_timeout is not None:
            self._detail_timeout = max(2.0, float(detail_timeout))
        self._card_meta: dict[str, dict] = {}
        self._last_split_job_id: str | None = None

    def _sleep_range(self, label: str, bounds: tuple[float, float], *, apply_multiplier: bool = True) -> None:
        low, high = bounds
        if high < low:
            low, high = high, low
        base = random.uniform(low, high) if high > low else low
        seconds = base * self._delay_multiplier if apply_multiplier else base
        self.actions.append(f"{label}:{seconds:.3f}")
        if seconds > 0 and self._delay_fn(seconds, self._stopped):
            raise CollectionStopped("COLLECTION_STOPPED")
        if self._stopped():
            raise CollectionStopped("COLLECTION_STOPPED")

    def _liepin_safety(self, deadline: float, *, tab: str = "list", expected_job_id: str = "") -> str:
        signal = self._read_tab(
            LIEPIN_SAFETY_SCRIPT,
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
            self.actions.append(f"safety:{tab}:clear")
            return ""
        if self._risk_confirm_delay > 0:
            wait_seconds = min(self._risk_confirm_delay, max(0.0, deadline - time.monotonic()))
            if wait_seconds > 0 and self._delay_fn(wait_seconds, self._stopped):
                raise CollectionStopped("COLLECTION_STOPPED")
            confirm_deadline = max(deadline, time.monotonic() + 1.0)
            confirmed = self._read_tab(
                LIEPIN_SAFETY_SCRIPT,
                confirm_deadline,
                tab=tab,
                expected_job_id=expected_job_id,
                soft_safety_return=False,
            )
            if confirmed == "waiting":
                return "waiting"
            if not confirmed:
                self.actions.append(f"safety_transient_cleared:{tab}:{signal}")
                return ""
            signal = confirmed
        self.actions.append(f"safety:{tab}:{signal}")
        if tab == "detail" and signal == "login_required":
            raise JobUnavailableError("liepin_login_wall")
        raise SafetySignal(str(signal))

    def _progressive_scroll(self, deadline: float) -> None:
        steps = random.randint(2, 3)
        for index in range(steps):
            if time.monotonic() >= deadline - 0.5:
                break
            delta = random.randint(420, 780)
            pos = self._read_tab(_scroll_step_script(delta), deadline, tab="list", retry=False)
            self.actions.append(f"liepin_scroll_step:{index + 1}:{delta}:{pos}")
            self._sleep_range("liepin_scroll_pause", self._scroll_step_delay_range, apply_multiplier=False)
            if self._liepin_safety(deadline, tab="list") == "waiting":
                break

    def list_batch(self, batch_number: int, search: dict) -> list[Card]:
        self._phase = "list"
        self._sleep_range("throttle_list", self._list_delay_range, apply_multiplier=True)
        city_name = str((search.get("cities") or [""])[0])
        resolved_code = (
            str(search[SNAPSHOT_LIEPIN_CITY_CODE])
            if SNAPSHOT_LIEPIN_CITY_CODE in search
            else liepin_city_code(city_name)
        )
        keyword = str((search.get("keywords") or [""])[0])
        url = build_liepin_search_url(
            keyword=keyword,
            city_code=resolved_code,
            page=batch_number,
            filters=search.get("liepin_filters"),
            origin=self._origin,
        )
        for entry in self._card_meta.values():
            entry["in_current_list_page"] = False
        self._last_split_job_id = None
        deadline = time.monotonic() + self._list_timeout
        self._navigate_tab(url, deadline, tab="list")
        self.actions.append(f"list_navigate:page={batch_number}")

        scrolled = False
        while time.monotonic() < deadline - 0.25:
            safety_state = self._liepin_safety(deadline, tab="list")
            if safety_state == "waiting":
                if self._delay_fn(min(0.1, max(0.0, deadline - time.monotonic())), self._stopped):
                    raise CollectionStopped("COLLECTION_STOPPED")
                continue

            extracted = self._read_tab(LIEPIN_LIST_EXTRACT_SCRIPT, deadline, tab="list")
            if extracted == "waiting" or not isinstance(extracted, dict):
                if self._delay_fn(min(0.15, max(0.0, deadline - time.monotonic())), self._stopped):
                    raise CollectionStopped("COLLECTION_STOPPED")
                continue

            status = str(extracted.get("status") or "waiting")
            if status == "empty":
                self.list_state = "confirmed_end"
                self.actions.append("list_end:empty")
                return []
            if status == "ok":
                if not scrolled:
                    scrolled = True
                    self._progressive_scroll(deadline)
                    re_extracted = self._read_tab(LIEPIN_LIST_EXTRACT_SCRIPT, deadline, tab="list")
                    if isinstance(re_extracted, dict) and re_extracted.get("status") == "ok":
                        extracted = re_extracted
                raw_cards = extracted.get("cards") or []
                page_has_split_detail = bool(extracted.get("has_split_detail"))
                cards: list[Card] = []
                for idx, item in enumerate(raw_cards):
                    if not isinstance(item, dict):
                        continue
                    raw_job_id = str(item.get("raw_job_id") or item.get("stable_job_id") or "").strip()
                    job_kind = str(item.get("job_kind") or "").strip()
                    resolved = resolve_liepin_card_identity(
                        raw_job_id,
                        str(item.get("url") or ""),
                        job_kind=job_kind,
                    )
                    if resolved is None:
                        continue
                    sid, canonical_url = resolved
                    card = Card.model_validate(
                        {
                            "stable_job_id": sid,
                            "url": canonical_url,
                            "title": str(item.get("title") or ""),
                            "company": str(item.get("company") or ""),
                            "city": str(item.get("city") or ""),
                            "salary": str(item.get("salary") or ""),
                            "experience": str(item.get("experience") or ""),
                            "education": str(item.get("education") or ""),
                            "employment_type": str(item.get("employment_type") or "unknown"),
                        }
                    )
                    cards.append(card)
                    self._card_meta[sid] = {
                        "raw_job_id": raw_job_id or sid,
                        "stable_job_id": sid,
                        "detail_url": canonical_url,
                        "job_kind": job_kind,
                        "title": card.title,
                        "company": card.company,
                        "salary": card.salary,
                        "layout": str(item.get("layout") or extracted.get("layout") or "legacy"),
                        "card_index": int(item.get("card_index") if item.get("card_index") is not None else idx),
                        "has_split_detail": bool(item.get("has_split_detail") or page_has_split_detail),
                        "in_current_list_page": True,
                    }
                new_cards = {c.stable_job_id: c for c in cards if c.stable_job_id not in self._loaded_ids}
                if new_cards:
                    self._loaded_ids.update(new_cards)
                    self.list_state = "advanced"
                    self.actions.append(f"list_extract_new:{len(new_cards)}")
                    return list(new_cards.values())
                self.list_state = "confirmed_end"
                self.actions.append("list_end:no_new_cards")
                return []

            if self._delay_fn(min(0.15, max(0.0, deadline - time.monotonic())), self._stopped):
                raise CollectionStopped("COLLECTION_STOPPED")

        self.list_state = "no_progress"
        self.actions.append("list_no_progress:end_unknown")
        return []

    def _build_standalone_detail_url(self, stable_job_id: str, meta: dict | None) -> str:
        canonical_url = str((meta or {}).get("detail_url") or "").strip()
        if canonical_url:
            parsed = urlsplit(canonical_url)
            if parsed.path:
                origin_parsed = urlsplit(self._origin)
                return urlunsplit((origin_parsed.scheme, origin_parsed.netloc, parsed.path, "", ""))
        return f"{self._origin}/job/{stable_job_id}.shtml"

    def _detail_split_pane(self, stable_job_id: str, meta: dict) -> Detail | None:
        expected_title = str(meta.get("title") or "").strip()
        expected_company = str(meta.get("company") or "").strip()
        raw_job_id = str(meta.get("raw_job_id") or stable_job_id).strip()
        card_index = int(meta.get("card_index") if meta.get("card_index") is not None else -1)
        detail_url = str(meta.get("detail_url") or "")

        deadline = time.monotonic() + self._split_detail_timeout
        if self._liepin_safety(deadline, tab="list") == "waiting":
            return None

        pre_raw = self._read_tab(LIEPIN_SPLIT_DETAIL_EXTRACT_SCRIPT, deadline, tab="list")
        pre_sig = ""
        if isinstance(pre_raw, dict) and pre_raw.get("present"):
            pre_title = str(pre_raw.get("title") or "").strip()
            pre_company = str(pre_raw.get("company") or "").strip()
            pre_salary = str(pre_raw.get("salary") or "").strip()
            pre_jd = str(pre_raw.get("raw_text") or "").strip()
            pre_sig = f"{pre_title}|{pre_company}|{pre_salary}|{pre_jd[:120]}"
            can_short_circuit = (
                self._last_split_job_id is None
                and card_index == 0
                and bool(expected_title)
                and bool(pre_title)
                and _liepin_titles_match(expected_title, pre_title)
                and _liepin_companies_match(expected_company, pre_company)
                and len(re.sub(r"[\W_]+", "", pre_jd)) >= 20
            )
            if can_short_circuit:
                self._last_split_job_id = stable_job_id
                self.actions.append(f"liepin_split_already_selected:{stable_job_id}")
                return Detail(
                    raw_text=pre_jd,
                    acquired_at=str(pre_raw.get("acquired_at") or datetime.now(timezone.utc).isoformat()),
                    salary=pre_salary,
                    company=pre_company,
                    title=pre_title,
                    city=normalize_city(str(pre_raw.get("city") or "")),
                    detail_url=detail_url,
                    hr_name=str(pre_raw.get("hr_name") or "").strip(),
                    hr_title=str(pre_raw.get("hr_title") or "").strip(),
                    hr_active=str(pre_raw.get("hr_active") or "").strip(),
                )

        click_script = build_liepin_split_click_script(raw_job_id, stable_job_id, card_index)
        click_res = self._read_tab(click_script, deadline, tab="list", retry=False)
        if not isinstance(click_res, dict) or click_res.get("clicked") is not True:
            self.actions.append(f"liepin_split_click_miss:{stable_job_id}")
            return None
        already_active = bool(click_res.get("already_active"))
        self.actions.append(f"liepin_split_click:{stable_job_id}:active={already_active}")

        if self._split_click_settle_delay > 0:
            settle = min(self._split_click_settle_delay, max(0.0, deadline - time.monotonic()))
            if settle > 0 and self._delay_fn(settle, self._stopped):
                raise CollectionStopped("COLLECTION_STOPPED")

        must_change = (
            (self._last_split_job_id is not None and self._last_split_job_id != stable_job_id)
            or not already_active
        )
        while time.monotonic() < deadline:
            safety_state = self._liepin_safety(max(deadline, time.monotonic() + 1.0), tab="list")
            if safety_state == "waiting":
                wait_slice = min(self._split_detail_poll_interval, max(0.0, deadline - time.monotonic()))
                if wait_slice > 0 and self._delay_fn(wait_slice, self._stopped):
                    raise CollectionStopped("COLLECTION_STOPPED")
                continue

            raw = self._read_tab(LIEPIN_SPLIT_DETAIL_EXTRACT_SCRIPT, max(deadline, time.monotonic() + 1.0), tab="list")
            if isinstance(raw, dict) and raw.get("present"):
                if raw.get("closed"):
                    self.actions.append(f"detail_unavailable:{stable_job_id}:job_closed")
                    raise JobUnavailableError("job_closed")
                cur_title = str(raw.get("title") or "").strip()
                cur_company = str(raw.get("company") or "").strip()
                cur_salary = str(raw.get("salary") or "").strip()
                cur_jd = str(raw.get("raw_text") or "").strip()
                cur_sig = f"{cur_title}|{cur_company}|{cur_salary}|{cur_jd[:120]}"
                meaningful = len(re.sub(r"[\W_]+", "", cur_jd))
                title_ok = _liepin_titles_match(expected_title, cur_title)
                company_ok = _liepin_companies_match(expected_company, cur_company)
                has_pre = bool(pre_sig.strip("|"))
                changed = (cur_sig != pre_sig) if (must_change and has_pre) else ((cur_sig != pre_sig) or already_active or not has_pre)
                if meaningful >= 20 and title_ok and company_ok and changed:
                    self._last_split_job_id = stable_job_id
                    self.actions.append(f"detail_extract_split:{stable_job_id}")
                    return Detail(
                        raw_text=cur_jd,
                        acquired_at=str(raw.get("acquired_at") or datetime.now(timezone.utc).isoformat()),
                        salary=cur_salary,
                        company=cur_company,
                        title=cur_title,
                        city=normalize_city(str(raw.get("city") or "")),
                        detail_url=detail_url,
                        hr_name=str(raw.get("hr_name") or "").strip(),
                        hr_title=str(raw.get("hr_title") or "").strip(),
                        hr_active=str(raw.get("hr_active") or "").strip(),
                    )

            wait_slice = min(self._split_detail_poll_interval, max(0.0, deadline - time.monotonic()))
            if wait_slice <= 0:
                break
            if self._delay_fn(wait_slice, self._stopped):
                raise CollectionStopped("COLLECTION_STOPPED")

        self.actions.append(f"liepin_split_timeout:{stable_job_id}")
        return None

    def _detail_standalone_tab(self, stable_job_id: str, meta: dict | None) -> Detail:
        deadline = time.monotonic() + self._detail_timeout
        url = self._build_standalone_detail_url(stable_job_id, meta)
        self.actions.append(f"detail_navigate:{stable_job_id}")
        try:
            self._navigate_tab(url, deadline, tab="detail", expected_job_id=stable_job_id)
            saw_only_about_blank = True
            while time.monotonic() < deadline - 0.2:
                safety_state = self._liepin_safety(deadline, tab="detail", expected_job_id=stable_job_id)
                if safety_state == "waiting":
                    if self._delay_fn(min(0.1, max(0.0, deadline - time.monotonic())), self._stopped):
                        raise CollectionStopped("COLLECTION_STOPPED")
                    continue
                saw_only_about_blank = False

                state = self._read_tab(
                    LIEPIN_DETAIL_STATE_SCRIPT, deadline, tab="detail", expected_job_id=stable_job_id
                )
                if state == "waiting":
                    if self._delay_fn(min(0.15, max(0.0, deadline - time.monotonic())), self._stopped):
                        raise CollectionStopped("COLLECTION_STOPPED")
                    continue
                if state == "job_closed":
                    self.actions.append(f"detail_unavailable:{stable_job_id}:job_closed")
                    raise JobUnavailableError("job_closed")
                if state == "ready":
                    raw = self._read_tab(
                        LIEPIN_DETAIL_EXTRACT_SCRIPT, deadline, tab="detail", expected_job_id=stable_job_id
                    )
                    if raw == "waiting":
                        continue
                    value = Detail.model_validate(raw)
                    if len(re.sub(r"[\W_]+", "", value.raw_text)) < 20:
                        self.actions.append(f"detail_unavailable:{stable_job_id}:empty_jd")
                        raise JobUnavailableError("empty_jd")
                    self.actions.append(f"detail_extract:{stable_job_id}")
                    return value
                if self._delay_fn(min(0.15, max(0.0, deadline - time.monotonic())), self._stopped):
                    raise CollectionStopped("COLLECTION_STOPPED")

            if saw_only_about_blank:
                raise DetailPageTimeoutError("detail_navigate_timeout")
            self.actions.append(f"detail_unavailable:{stable_job_id}:empty_jd")
            raise JobUnavailableError("empty_jd")
        except TimeoutError:
            if not self._closed and self.terminal_error is None:
                raise DetailPageTimeoutError("detail_navigate_timeout") from None
            raise

    def detail(self, stable_job_id: str) -> Detail:
        if not re.fullmatch(r"[1-9][0-9]*", str(stable_job_id or "")):
            raise ValueError("INVALID_LIEPIN_JOB_ID")
        self.check_terminal()
        if self._closed:
            raise RuntimeError("CDP_DISCONNECTED")

        self._phase = "detail"
        self._sleep_range("throttle_detail", self._detail_delay_range, apply_multiplier=True)
        meta = self._card_meta.get(stable_job_id)
        if meta and meta.get("layout") == "split" and meta.get("in_current_list_page") and meta.get("has_split_detail"):
            split_detail = self._detail_split_pane(stable_job_id, meta)
            if split_detail is not None:
                return split_detail
            self.actions.append(f"liepin_split_fallback_tab:{stable_job_id}")
        return self._detail_standalone_tab(stable_job_id, meta)


class LiepinFixtureConnector:
    """Offline deterministic read-only Liepin connector for fast tests and fixture mode."""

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
        self.actions.append(f"liepin_list:{batch_number}")
        if self.fixture_id == "local-safety":
            raise SafetySignal("captcha")
        if batch_number > 1:
            self.list_state = "confirmed_end"
            return []
        self.list_state = "advanced"
        city = str((search.get("cities") or ["广州"])[0])
        return [
            Card(
                stable_job_id="19600001",
                url="https://www.liepin.com/job/19600001.shtml?d_sfrom=search",
                title="Python 后端开发工程师",
                company="虚构岭南数科有限公司",
                city=f"{city}-天河区",
                salary="1.5-2.5万·14薪",
                experience="3-5年",
                education="本科",
                employment_type="unknown",
            ),
            Card(
                stable_job_id="19600002",
                url="https://wow.liepin.com/job/19600002.shtml?imscid=test",
                title="AI 平台后端工程师",
                company="虚构珠江智算科技",
                city=f"{city}-越秀区",
                salary="",
                experience="1-3年",
                education="本科",
                employment_type="unknown",
            ),
            Card(
                stable_job_id="19600003",
                url="https://www.liepin.com/job/19600003.shtml",
                title="异地推荐研发工程师",
                company="虚构异地科技",
                city="上海-浦东新区" if city != "上海" else "北京-朝阳区",
                salary="1-2万",
                experience="3-5年",
                education="本科",
                employment_type="unknown",
            ),
        ]

    def detail(self, stable_job_id: str) -> Detail:
        self.actions.append(f"liepin_detail:{stable_job_id}")
        raw = (
            "职位介绍\n"
            "岗位职责\n"
            "1. 负责后端 API 设计与数据管道维护，包括用户安全验证与登录模块开发。\n"
            "2. 编写高质量自动化测试并保障服务高可用。\n"
            "任职要求\n"
            "1. 熟悉 Python、FastAPI、SQLite 及分布式系统基础。\n"
            "2. 具备良好的代码规范和跨团队协作能力。\n"
            "福利待遇\n"
            "周末双休、五险一金、年度体检。"
        )
        detail_salary = "12-18K" if stable_job_id == "19600002" else "15-25K"
        return Detail(
            raw_text=raw,
            acquired_at=datetime.now(timezone.utc).isoformat(),
            salary=detail_salary,
        )

    def wait(self, _seconds: float, stopped: Callable[[], bool]) -> bool:
        return stopped()
