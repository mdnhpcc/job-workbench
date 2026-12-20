"""BOSS first-contact sender driven by Node 24 native WebSocket CDP."""

from __future__ import annotations

import random
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

from backend.sending.connector import (
    BeforeActionFailure,
    JobClosedFailure,
    SafetyStop,
    UnknownOutcome,
    _clean_hr_name,
    clean_message_text,
    message_matches,
    normalize,
    target_matches,
)
from backend.sending.native_boss_cdp import (
    NODE_ENV_ERROR_CODES,
    BossCdpDisconnectedError,
    BossCdpError,
    BossCdpTimeoutError,
    BossCdpUnreachableError,
    NativeBossCdpClient,
)
from backend.settings.connectivity import sample_browse_dwell


FILE_INPUT = "input[type='file']"
MESSAGE_ROW = (
    "[data-message], .message, .item-myself, .chat-message, "
    ".chat-record .message-item, .chat-record .message-item.item-self, "
    ".chat-record [class*='item-my'], .message-item"
)
CHAT_LIST_ROWS = "#chat-list .chat-row, .chat-list .chat-item, .user-list li, li[role='listitem'], .geek-item, [data-chat-row]"

_LEADING_BADGE_RE = re.compile(
    r"^(?:\[\s*(?:送达|已读|未读|发送中|发送成功|重试|重新发送)\s*\]"
    r"|(?:送达|已读|未读|发送中|发送成功|重试|重新发送)(?=[\s:：]|$))[\s:：]*"
)
_INLINE_BRACKET_BADGE_RE = re.compile(r"\[\s*(?:送达|已读|未读|发送中|发送成功|重试|重新发送)\s*\]")


_GENERIC_IMAGE_NAMES = frozenset(
    normalize(item) for item in ("图片", "image", "img", "预览", "缩略图", "photo", "picture")
)


def _image_name_matches(expected: str, raw_image_name: Any) -> bool:
    norm_name = normalize(str(raw_image_name or ""))
    if not norm_name or norm_name in _GENERIC_IMAGE_NAMES:
        return True
    return normalize(expected) in norm_name


def _strip_status_badges(value: str) -> str:
    """Strip leading/trailing BOSS delivery badges (with or without brackets) in addition to clean_message_text."""
    raw = str(value or "")
    lines: list[str] = []
    for line in raw.splitlines():
        part = _INLINE_BRACKET_BADGE_RE.sub(" ", line).strip()
        while part:
            updated = _LEADING_BADGE_RE.sub("", part).strip()
            if updated == part:
                break
            part = updated
        part = clean_message_text(part)
        if part:
            lines.append(part)
    text = " ".join(lines).strip()
    while text:
        updated = _LEADING_BADGE_RE.sub("", text).strip()
        if updated == text:
            break
        text = updated
    return clean_message_text(text)
SAFETY = {
    "captcha": ("验证码", "滑块", "安全验证"),
    "login_required": ("请先登录", "重新登录", "登录失效"),
    "rate_limit": ("操作频繁", "访问频繁", "频率限制", "今日沟通次数已达上限"),
    "account_abnormal": ("账号异常", "账号受限"),
}
JOB_CLOSED_MARKERS = (
    "访问的页面不存在",
    "您访问的页面不存在",
    "Oops!",
    "职位已关闭",
    "职位已经关闭",
    "该职位已关闭",
    "此职位已关闭",
    "岗位已关闭",
    "该岗位已关闭",
    "此岗位已关闭",
    "该职位已下线",
    "该职位已下架",
    "职位已下线",
    "职位已下架",
    "岗位已下线",
    "该岗位已下线",
    "岗位已下架",
    "该岗位已下架",
    "该职位已暂停招聘",
    "职位已暂停招聘",
    "职位暂停招聘",
    "该岗位已暂停招聘",
    "岗位已暂停招聘",
    "岗位暂停招聘",
    "停止招聘",
    "已停止招聘",
    "暂停招聘",
    "招聘已暂停",
    "该职位已招满",
    "职位已招满",
    "该岗位已招满",
    "岗位已招满",
    "已招满",
    "该职位暂不招人",
    "该岗位暂不招人",
    "岗位暂不招人",
    "暂不招人",
)

_DETAIL_HR_EXTRACT_JS = r"""() => {
  try {
    const clean = v => String(v || '').replace(/[\u200b-\u200f\ufeff]/g, '').replace(/\s+/g, ' ').trim();
    const activeToken = '(?:在线|刚刚活跃|今日活跃|今天活跃|本周活跃|本月活跃|半年前活跃|数月前活跃|一年前活跃|[0-9一二两三四五六七八九十]+(?:日|天|周|个?月|年)(?:内|前)活跃)';
    const sepActiveRe = new RegExp('\\s*[·•|\\-—]\\s*' + activeToken + '.*$');
    const tailActiveRe = new RegExp('\\s*' + activeToken + '\\s*$');
    const stripActive = raw => {
      let t = clean(raw);
      while (t) {
        const next = t.replace(sepActiveRe, '').replace(tailActiveRe, '').trim();
        if (next === t) break;
        t = next;
      }
      return t;
    };
    const pickText = selectors => {
      for (const sel of selectors) {
        const el = document.querySelector(sel);
        if (!el) continue;
        const t = clean(el.innerText || el.textContent || '');
        if (t) return t;
      }
      return '';
    };
    let hrActive = '';
    const attrActive = document.querySelector('[data-hr-active]');
    if (attrActive) {
      hrActive = clean(attrActive.getAttribute('data-hr-active') || attrActive.innerText || attrActive.textContent || '');
    }
    if (!hrActive) {
      hrActive = pickText(['.boss-active-time', '.boss-online-tag']);
    }
    let hrTitle = '';
    const attrTitle = document.querySelector('[data-hr-title]');
    if (attrTitle) {
      hrTitle = clean(attrTitle.getAttribute('data-hr-title') || attrTitle.innerText || attrTitle.textContent || '');
    }
    if (!hrTitle) {
      hrTitle = pickText(['.boss-info-attr', '.job-boss-info .boss-info-attr', '.sider-boss .boss-info-attr']);
    }
    let hrName = '';
    const attrName = document.querySelector('[data-hr-name]');
    if (attrName) {
      hrName = stripActive(attrName.getAttribute('data-hr-name') || attrName.innerText || attrName.textContent || '');
    }
    if (!hrName) {
      for (const sel of ['.job-boss-info .name', '.sider-boss .name']) {
        const el = document.querySelector(sel);
        if (!el) continue;
        const clone = el.cloneNode(true);
        for (const child of clone.querySelectorAll('.boss-active-time, .boss-online-tag')) {
          if (!hrActive) hrActive = clean(child.textContent || '');
          child.remove();
        }
        const t = stripActive(clone.textContent || '');
        if (t) {
          hrName = t;
          break;
        }
      }
    }
    if (!hrActive) {
      const rawName = pickText(['.job-boss-info .name', '.sider-boss .name']);
      const m = rawName.match(new RegExp(activeToken));
      if (m) hrActive = clean(m[0]);
    }
    return { hr_name: hrName, hr_title: hrTitle, hr_active: hrActive };
  } catch {
    return { hr_name: '', hr_title: '', hr_active: '' };
  }
}"""

_BODY_TEXT_JS = r"""() => {
  const path = String(location.pathname || '').toLowerCase();
  if (path === '/web/passport/zp/security.html' || /captcha|verify/.test(path)) {
    return { signal: 'captcha', text: '' };
  }
  if (/login|signin/.test(path)) {
    return { signal: 'login_required', text: '' };
  }
  const visible = e => {
    if (!e || e.nodeType !== 1) return false;
    for (let node = e; node; node = node.parentElement) {
      const s = getComputedStyle(node);
      if (node.hidden || node.getAttribute('aria-hidden') === 'true' || s.display === 'none' || /hidden|collapse/.test(s.visibility) || Number(s.opacity) === 0) return false;
    }
    const r = e.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const excluded = '[data-job-detail], [data-job-card], .job-sec-text, .job-card-wrap, .job-card-body, .job-card-box, .job-description, .job-detail-section, .job-detail-body, .job-detail-content, .job-boss-info, .boss-info, .sider-boss, .company-info-box, .similar-job, .similar-job-wrapper, .similar-job-list, .recommend-job, .recommend-job-list, .sider-list, .message-content, .chat-message, .msg-text, .text-message, .message-card, .message, .chat-record .message-item';
  const visibleText = (root, excludeProse = false) => {
    if (!root) return '';
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const parts = [];
    let node;
    while ((node = walker.nextNode())) {
      const parent = node.parentElement;
      if (parent && visible(parent) && (!excludeProse || !parent.closest(excluded))) {
        parts.push(node.textContent || '');
      }
    }
    return parts.join('');
  };
  const instruction = /(?:请|完成|进行).{0,8}(?:安全验证|人机验证|验证码)|(?:拖动|按住|滑动|向右拖动).{0,16}滑块|(?:drag|move).{0,16}slider/i;
  const nodes = [...document.querySelectorAll('body *')].filter(visible);
  const hasCaptcha = nodes.some(e => {
    if (e.matches('iframe')) {
      let source = '';
      try {
        const parsed = new URL(e.getAttribute('src') || '', location.href);
        source = parsed.hostname + ' ' + parsed.pathname;
      } catch {}
      return /captcha|verify|verification|geetest|yidun/i.test(source + ' ' + (e.title || ''));
    }
    if (e.matches('.geetest_panel, .geetest_slider, .yidun_control, .verify-slider-wrap, #captcha-box')) return true;
    if (e.matches('[role="dialog"], .dialog-wrap, .boss-popup, .zp-dialog') && instruction.test(visibleText(e))) return true;
    if (e.matches('input') && /验证码/.test((e.placeholder || '') + ' ' + (e.getAttribute('aria-label') || ''))) return true;
    if (e.closest(excluded)) return false;
    const value = (e.innerText || '').trim();
    return e.children.length === 0 && (
      (value.length <= 40 && instruction.test(value) && !/开发|设计|负责|经验|测试|功能/.test(value))
      || /^(验证码|安全验证|人机验证)$/.test(value)
    );
  });
  return {
    signal: hasCaptcha ? 'captcha' : '',
    text: visibleText(document.body || document.documentElement, true),
  };
}"""

_TITLE_AND_BODY_JS = r"""() => {
  const visible = e => {
    if (!e || e.nodeType !== 1) return false;
    for (let node = e; node; node = node.parentElement) {
      const s = getComputedStyle(node);
      if (node.hidden || node.getAttribute('aria-hidden') === 'true' || s.display === 'none' || /hidden|collapse/.test(s.visibility) || Number(s.opacity) === 0) return false;
    }
    const r = e.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const excluded = '[data-job-detail], [data-job-card], .job-sec-text, .job-description, .job-detail-section, .job-detail-body, .job-detail-content, .similar-job, .similar-job-wrapper, .similar-job-list, .recommend-job, .recommend-job-list, .sider-list, .job-card-wrap, .job-card-body, .job-card-box';
  const root = document.body || document.documentElement;
  const parts = [];
  if (root) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) {
      const parent = node.parentElement;
      if (parent && visible(parent) && !parent.closest(excluded)) {
        parts.push(node.textContent || '');
      }
    }
  }
  return {
    title: String(document.title || ''),
    body: parts.join('\n'),
  };
}"""

_CONTACT_EVAL_JS = """() => {
  const selectors = [
    'a[redirect-url*="/web/geek/chat"]',
    'a[data-url*="/friend/add"]',
    'a.btn-startchat',
    '[ka="job_detail_chat"]',
    '[ka^="go_chat"]',
    '[ka*="gochat"]',
    '.op-btn-chat',
    '.btn-startchat-wrap',
    'button',
    'a'
  ];
  const seen = new Set();
  const candidates = [];
  for (const sel of selectors) {
    for (const el of document.querySelectorAll(sel)) {
      if (seen.has(el)) continue;
      seen.add(el);
      const tag = el.tagName;
      const text = (el.innerText || el.textContent || '').trim();
      if ((tag === 'BUTTON' || tag === 'A') && sel === tag.toLowerCase()) {
        if (!/立即沟通|继续沟通/.test(text)) continue;
      }
      if (
        el.disabled ||
        el.getAttribute('aria-disabled') === 'true' ||
        el.classList.contains('disabled') ||
        el.classList.contains('is-disabled') ||
        el.classList.contains('btn-disabled')
      ) {
        continue;
      }
      const style = window.getComputedStyle(el);
      if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') continue;
      const rect = el.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) continue;
      let score = 1000;
      const inViewport = (
        rect.bottom > 0 &&
        rect.right > 0 &&
        rect.top < window.innerHeight &&
        rect.left < window.innerWidth
      );
      if (inViewport) score += 500;
      const cx = rect.left + rect.width / 2;
      const cy = rect.top + rect.height / 2;
      const topEl = inViewport ? document.elementFromPoint(cx, cy) : null;
      if (topEl && (topEl === el || el.contains(topEl))) score += 300;
      const redirectUrl = el.getAttribute('redirect-url') || '';
      const dataUrl = el.getAttribute('data-url') || '';
      if (redirectUrl) score += 300;
      if (dataUrl) score += 250;
      if (tag === 'A') score += 200;
      if (el.classList.contains('btn-startchat')) score += 120;
      if (text.includes('沟通')) score += 80;
      if (el.classList.contains('btn-startchat-wrap')) score -= 100;
      candidates.push({ el, score, redirectUrl });
    }
  }
  if (!candidates.length) return { clicked: false };
  candidates.sort((a, b) => b.score - a.score);
  const best = candidates[0];
  best.el.scrollIntoView({ block: 'center', inline: 'center' });
  const rect = best.el.getBoundingClientRect();
  const x = rect.left + rect.width / 2;
  const y = rect.top + rect.height / 2;
  best.el.click();
  return { clicked: true, redirectUrl: best.redirectUrl || '', x, y };
}"""

_POPUP_INSPECT_JS = r"""() => {
  const isVisible = el => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  const isEnabled = el => !(
    el.disabled ||
    el.getAttribute('aria-disabled') === 'true' ||
    el.classList.contains('disabled') ||
    el.classList.contains('is-disabled') ||
    el.classList.contains('btn-disabled')
  );
  const findPresetConfirm = root => {
    const selectors = [
      '[ka="dialog_confirm"]',
      '.btn-sure',
      '.btn-confirm',
      '.btn-send',
      '.send-btn',
      '.btn-primary',
      'button',
      'a'
    ];
    const seen = new Set();
    const candidates = [];
    for (const sel of selectors) {
      for (const el of root.querySelectorAll(sel)) {
        if (seen.has(el) || !isVisible(el) || !isEnabled(el)) continue;
        seen.add(el);
        const text = (el.innerText || el.textContent || '').trim();
        if (/取消|关闭|暂不|以后再说/.test(text)) continue;
        let score = 100;
        if (/确定|确认|发送|立即沟通|继续沟通|开始沟通/.test(text)) score += 200;
        if (sel !== 'button' && sel !== 'a') score += 80;
        candidates.push({ el, score });
      }
    }
    if (!candidates.length) return { found: false };
    candidates.sort((a, b) => b.score - a.score);
    const chosen = candidates[0].el;
    chosen.scrollIntoView({ block: 'center', inline: 'center' });
    const rect = chosen.getBoundingClientRect();
    return {
      found: true,
      x: rect.left + rect.width / 2,
      y: rect.top + rect.height / 2
    };
  };
  const switchJobRe = /您与该\s*Boss\s*已沟通过|更换沟通职位将通知\s*Boss|更换沟通职位/i;
  for (const dlg of document.querySelectorAll('.dialog-wrap, .boss-popup, .zp-dialog, [role="dialog"], .el-dialog')) {
    if (!isVisible(dlg)) continue;
    const dlgText = String(dlg.innerText || dlg.textContent || '');
    if (switchJobRe.test(dlgText) || (/已沟通过/.test(dlgText) && /沟通新职位/.test(dlgText))) {
      return { kind: 'switch_job_confirm' };
    }
  }
  const presetPattern = /预设招呼语|默认招呼语|自动招呼语|打招呼语/;
  for (const el of document.querySelectorAll('.greet-boss-pop, .greet-pop')) {
    if (isVisible(el)) {
      return { kind: 'preset_greeting', confirmButton: findPresetConfirm(el) };
    }
  }
  for (const wrap of document.querySelectorAll('.dialog-wrap')) {
    if (!isVisible(wrap)) continue;
    const hasTextarea = !!wrap.querySelector('textarea.input-area, textarea');
    const text = (wrap.innerText || wrap.textContent || '');
    if (!hasTextarea && presetPattern.test(text)) {
      return { kind: 'preset_greeting', confirmButton: findPresetConfirm(wrap) };
    }
    if (wrap.classList.contains('startchat-dialog') || hasTextarea) {
      const ta = wrap.querySelector('textarea.input-area, textarea');
      if (ta && isVisible(ta)) return { kind: 'startchat_dialog' };
    }
  }
  return { kind: 'none' };
}"""

_OBSERVE_TARGET_JS = r"""() => {
  const url = String(location.href || '');
  const isChatPage = url.includes('/web/geek/chat') || url.includes('/chat.html');
  const activeSel = '.chat-conversation, .friend-content.selected, .chat-user .selected, .position-main, .chat-op, .job-info, #conversation';
  const sidebarSel = '.chat-user, .user-list, #chat-list';
  const isInUnselectedSidebar = el => {
    const sb = el && el.closest ? el.closest(sidebarSel) : null;
    return Boolean(sb && !el.closest('.selected'));
  };
  const extractSafeText = root => {
    if (!root) return '';
    const parts = [];
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let tn;
    while ((tn = walker.nextNode())) {
      const parent = tn.parentElement;
      if (!parent || isInUnselectedSidebar(parent)) continue;
      const val = String(tn.textContent || '').trim();
      if (val) parts.push(val);
    }
    return parts.join('\n');
  };
  const collectSafeHtmlRoots = (el, out) => {
    if (!el || el.nodeType !== 1) return;
    if (isInUnselectedSidebar(el)) return;
    if (!el.matches(sidebarSel) && !el.querySelector(sidebarSel)) {
      out.push(el);
      return;
    }
    for (const child of el.children) {
      collectSafeHtmlRoots(child, out);
    }
  };

  const activeNodes = Array.from(document.querySelectorAll(activeSel)).filter(el => !isInUnselectedSidebar(el));
  const fallbackContainers = activeNodes.length === 0
    ? Array.from(document.querySelectorAll('.chat-container'))
    : [];
  const usingFallbackContainer = activeNodes.length === 0 && fallbackContainers.length > 0;
  const domRoots = activeNodes.length > 0 ? activeNodes : fallbackContainers;

  let observedText = '';
  if (isChatPage) {
    if (activeNodes.length > 0) {
      observedText = activeNodes
        .map(el => (el.querySelector(sidebarSel) ? extractSafeText(el) : String(el.innerText || el.textContent || '').trim()))
        .filter(Boolean)
        .join('\n');
    } else if (fallbackContainers.length > 0) {
      observedText = fallbackContainers
        .map(el => extractSafeText(el))
        .filter(Boolean)
        .join('\n');
    } else {
      observedText = document.body ? String(document.body.innerText || '') : '';
    }
  } else {
    observedText = document.body ? String(document.body.innerText || '') : '';
  }
  const result = {
    url,
    text: observedText
  };
  const clean = v => String(v || '').replace(/[\u200b-\u200f\ufeff]/g, '').replace(/\s+/g, ' ').trim();
  const activeToken = '(?:在线|刚刚活跃|今日活跃|今天活跃|本周活跃|本月活跃|半年前活跃|数月前活跃|一年前活跃|[0-9一二两三四五六七八九十]+(?:日|天|周|个?月|年)(?:内|前)活跃)';
  const sepActiveRe = new RegExp('\\s*[·•|\\-—]\\s*' + activeToken + '.*$');
  const tailActiveRe = new RegExp('\\s*' + activeToken + '\\s*$');
  const stripActive = raw => {
    let t = clean(raw);
    while (t) {
      const next = t.replace(sepActiveRe, '').replace(tailActiveRe, '').trim();
      if (next === t) break;
      t = next;
    }
    return t;
  };
  const jobIds = new Set();
  const addJobId = raw => {
    const id = clean(raw);
    if (id && jobIds.size < 20) jobIds.add(id);
  };
  const detailPathRe = /\/job_detail\/([A-Za-z0-9_-]+)\.html/g;
  const htmlJobIdRe = /(?:encryptJobId|jobId)["']?\s*[:=]\s*["']?([A-Za-z0-9_-]{6,})/gi;
  const attrSel = '[data-job-id], [data-encrypt-job-id], [data-jid], [data-boss-id], [data-encrypt-boss-id]';
  const hrSelectors = ['.boss-name', '.name-text', '.job-boss-info .name', '[data-hr-name]'];
  const companySelectors = ['.company-name', '.name-box span:nth-child(2)', '[data-company]'];

  for (const node of domRoots) {
    try {
      const rawAttrNodes = node.matches(attrSel)
        ? [node, ...Array.from(node.querySelectorAll(attrSel))]
        : Array.from(node.querySelectorAll(attrSel));
      const attrNodes = rawAttrNodes.filter(el => !isInUnselectedSidebar(el));
      for (const el of attrNodes) {
        const jid = el.getAttribute('data-encrypt-job-id') || el.getAttribute('data-job-id') || el.getAttribute('data-jid') || '';
        if (jid) {
          addJobId(jid);
          if (!result.encryptJobId && el.getAttribute('data-encrypt-job-id')) result.encryptJobId = clean(el.getAttribute('data-encrypt-job-id'));
          if (!result.jobId && el.getAttribute('data-job-id')) result.jobId = clean(el.getAttribute('data-job-id'));
        }
        const ebid = el.getAttribute('data-encrypt-boss-id') || '';
        const bid = el.getAttribute('data-boss-id') || '';
        if (ebid && !result.encryptBossId) result.encryptBossId = clean(ebid);
        if (bid && !result.bossId) result.bossId = clean(bid);
      }
      for (const anchor of node.querySelectorAll('a[href]')) {
        if (isInUnselectedSidebar(anchor)) continue;
        const href = String(anchor.getAttribute('href') || '');
        if (!href) continue;
        detailPathRe.lastIndex = 0;
        let m;
        while ((m = detailPathRe.exec(href)) !== null) {
          addJobId(m[1]);
        }
        try {
          const baseUrl = /^https?:\/\//i.test(location.href) ? location.href : 'https://www.zhipin.com';
          const parsed = new URL(href, baseUrl);
          for (const qk of ['encryptJobId', 'jobId', 'jid']) {
            const qv = parsed.searchParams.get(qk);
            if (qv) addJobId(qv);
          }
        } catch { /* ignore invalid href */ }
      }
      const safeHtmlRoots = [];
      collectSafeHtmlRoots(node, safeHtmlRoots);
      for (const htmlEl of safeHtmlRoots) {
        if (jobIds.size >= 20) break;
        const html = String(htmlEl.outerHTML || '');
        if (!html) continue;
        detailPathRe.lastIndex = 0;
        let hm;
        while ((hm = detailPathRe.exec(html)) !== null) {
          addJobId(hm[1]);
          if (jobIds.size >= 20) break;
        }
        if (jobIds.size < 20) {
          htmlJobIdRe.lastIndex = 0;
          while ((hm = htmlJobIdRe.exec(html)) !== null) {
            addJobId(hm[1]);
            if (jobIds.size >= 20) break;
          }
        }
      }
      if (!result.hrName) {
        for (const sel of hrSelectors) {
          const matches = node.matches(sel)
            ? [node, ...Array.from(node.querySelectorAll(sel))]
            : Array.from(node.querySelectorAll(sel));
          const el = matches.find(cand => !isInUnselectedSidebar(cand));
          if (!el) continue;
          let rawHr = el.getAttribute('data-hr-name') || '';
          if (!rawHr) {
            const clone = el.cloneNode(true);
            for (const child of clone.querySelectorAll('.boss-active-time, .boss-online-tag')) {
              child.remove();
            }
            rawHr = clone.textContent || '';
          }
          const cleanedHr = stripActive(rawHr);
          if (cleanedHr) {
            result.hrName = cleanedHr;
            break;
          }
        }
      }
      if (!result.observedCompany) {
        for (const sel of companySelectors) {
          const matches = node.matches(sel)
            ? [node, ...Array.from(node.querySelectorAll(sel))]
            : Array.from(node.querySelectorAll(sel));
          const el = matches.find(cand => !isInUnselectedSidebar(cand));
          if (!el) continue;
          const comp = clean(el.getAttribute('data-company') || el.innerText || el.textContent || '');
          if (comp) {
            result.observedCompany = comp;
            break;
          }
        }
      }
    } catch { /* ignore DOM inspection errors */ }
  }

  const fields = ['brandName', 'companyName', 'jobName', 'positionName', 'encryptJobId', 'jobId', 'encryptBossId', 'bossId', 'bossName', 'hrName'];
  const priorityKeys = ['$data', '$props', 'currentChat', 'conversation', 'chat', 'jobInfo', 'positionInfo', 'currentFriend', 'friendInfo', 'data', 'item'];
  const skipKeys = new Set(['$el', '$parent', '$root', '$options', '$refs', '$slots', '$scopedSlots', '$children', '$store', '_vnode', '_renderProxy', '_watchers', '_watcher', '_c', '_staticTrees', '_uid', '__proto__', 'chatList', 'friendList', 'userList', 'sessionList', 'conversationList', 'contactList', 'list', 'list$']);
  const pickFrom = obj => {
    for (const key of fields) {
      if (result[key]) continue;
      try {
        const val = obj[key];
        if (typeof val === 'string' && val.trim()) {
          result[key] = (key === 'hrName' || key === 'bossName') ? stripActive(val) : val.trim();
        } else if (typeof val === 'number' && Number.isFinite(val)) {
          result[key] = String(val);
        }
      } catch {
        // Ignore reactive getter errors.
      }
    }
  };
  const isTraversable = obj => {
    if (!obj || typeof obj !== 'object') return false;
    if (obj.nodeType) return false;
    if (obj instanceof Date || obj instanceof RegExp) return false;
    if (Array.isArray(obj) && obj.length > 50) return false;
    return true;
  };
  const visited = new WeakSet();
  let visitedCount = 0;
  const maxVisited = 120;
  const maxDepth = usingFallbackContainer ? 0 : 4;
  const queue = [];
  for (const host of domRoots) {
    let vm2 = null;
    let vm3 = null;
    try { vm2 = host.__vue__ || null; } catch { vm2 = null; }
    try { vm3 = (host.__vueParentComponent && host.__vueParentComponent.proxy) || null; } catch { vm3 = null; }
    for (const seed of [vm2, vm3]) {
      if (isTraversable(seed) && !visited.has(seed) && visitedCount < maxVisited) {
        visited.add(seed);
        visitedCount += 1;
        queue.push({ obj: seed, depth: 0 });
      }
    }
  }
  let qi = 0;
  while (qi < queue.length) {
    const { obj, depth } = queue[qi++];
    pickFrom(obj);
    if (depth >= maxDepth || visitedCount >= maxVisited) continue;
    const nextKeys = [];
    for (const pk of priorityKeys) nextKeys.push(pk);
    let ownKeys = [];
    try { ownKeys = Object.keys(obj); } catch { ownKeys = []; }
    for (const ok of ownKeys) {
      if (!skipKeys.has(ok) && !ok.startsWith('_') && !ok.startsWith('$') && !priorityKeys.includes(ok)) {
        nextKeys.push(ok);
      }
    }
    for (const key of nextKeys) {
      if (visitedCount >= maxVisited) break;
      if (skipKeys.has(key)) continue;
      let child = null;
      try { child = obj[key]; } catch { continue; }
      if (!isTraversable(child) || visited.has(child)) continue;
      if (usingFallbackContainer && Array.isArray(child)) continue;
      visited.add(child);
      visitedCount += 1;
      queue.push({ obj: child, depth: depth + 1 });
    }
  }

  if (jobIds.size > 0) {
    result.htmlJobIds = Array.from(jobIds).join(' ');
  }
  if (!result.observedCompany) {
    result.observedCompany = result.brandName || result.companyName || '';
  }
  return result;
}"""

_HAS_CHAT_CONTROLS_JS = """() => {
  const isVisible = el => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  let hasVisibleInput = false;
  let hasChatInput = false;
  for (const el of document.querySelectorAll("#chat-input, textarea, [contenteditable='true']")) {
    if (!isVisible(el)) continue;
    hasVisibleInput = true;
    if (el.id === 'chat-input') hasChatInput = true;
  }
  const hasFileInput = Boolean(document.querySelector("input[type='file']"));
  return {
    hasAny: hasVisibleInput,
    hasVisibleInput,
    hasChatInput,
    hasFileInput
  };
}"""

_RECORDS_JS = """(selector) => {
  const stripBadges = raw => {
    let text = String(raw || '').replace(/[\\u200b-\\u200f\\ufeff]/g, '').trim();
    const leadRe = /^(?:\\[\\s*(?:送达|已读|未读|发送中|发送成功|重试|重新发送)\\s*\\]|(?:送达|已读|未读|发送中|发送成功|重试|重新发送)(?=[\\s:：]|$))[\\s:：]*/;
    const trailRe = /[\\s:：]*(?:\\[\\s*(?:送达|已读|未读|发送中|发送成功|重试|重新发送)\\s*\\]|(?:送达|已读|未读|发送中|发送成功|重试|重新发送))$/;
    while (text) {
      const next = text.replace(leadRe, '').replace(trailRe, '').trim();
      if (next === text) break;
      text = next;
    }
    return text;
  };
  const failSel = '.failed, .status-fail, .status-error, .fail, [data-status="failed"]';
  const deliveredSel = '.status-delivery, .status-read, .status-delivered, [data-status="delivered"], [data-status="read"]';
  const loadingSel = '.sending, .status-loading, [data-status="sending"], [class*="loading"], [class*="spinner"]';
  const contentSel = '.message-content, .text, .content, .message-text, [class*="message-content"], [class*="msg-content"]';
  return Array.from(document.querySelectorAll(selector)).map(n => {
    const statusEl = n.querySelector('.message-status, .msg-status, .status, [class*="message-status"]');
    const statusText = (statusEl?.innerText || statusEl?.textContent || '').trim();
    const contentEl = n.querySelector(contentSel);
    const rawText = contentEl
      ? (contentEl.innerText || contentEl.textContent || '')
      : (n.innerText || n.textContent || '');
    const text = stripBadges(rawText);
    const isFailed = (
      n.matches(failSel) ||
      !!statusEl?.matches(failSel) ||
      !!n.querySelector(failSel) ||
      /失败|重发|重试/.test(statusText)
    );
    const explicitDelivered = (
      !isFailed && (
        /送达|已读|发送成功/.test(statusText) ||
        !!statusEl?.matches(deliveredSel) ||
        !!n.querySelector(deliveredSel)
      )
    );
    const hasLoadingIcon = (
      n.matches(loadingSel) ||
      !!statusEl?.matches(loadingSel) ||
      !!n.querySelector(loadingSel) ||
      /发送中/.test(statusText)
    );
    const isSending = (
      !isFailed && (
        hasLoadingIcon ||
        (!!statusEl && !explicitDelivered && !statusText)
      )
    );
    const avatarSel = '.avatar, [class*="avatar"], [alt*="头像"]';
    const avatarContainerSel = '.avatar, .figure, [class*="avatar"]';
    const contentImg = Array.from(n.querySelectorAll('img')).find(
      img => !img.matches(avatarSel) && !img.closest(avatarContainerSel)
    ) || null;
    const dataFilename = (
      contentImg?.getAttribute('data-filename') ||
      n.getAttribute('data-filename') ||
      ''
    );
    const imgAlt = contentImg?.getAttribute('alt') || '';
    return {
      text,
      own: (
        n.matches('.own,.item-myself,.item-self,[class*="item-my"],[data-own="true"]') ||
        !!n.closest('.item-myself,.item-self,[class*="item-my"]')
      ),
      failed: isFailed,
      sending: isSending,
      image: !!contentImg,
      imageName: dataFilename || imgAlt
    };
  });
}"""

_VUE_MESSAGES_JS = """() => {
  const host = document.querySelector('.chat-record');
  const list = host && host.__vue__ && Array.isArray(host.__vue__.list$) ? host.__vue__.list$ : [];
  return list.map(item => ({
    text: String(item.text ?? item.lastText ?? item.content ?? item.message ?? item.msg ?? item.body ?? ''),
    own: Boolean(item.isSelf ?? item.isMy ?? (item.from === 'self')),
    status: String(item.status ?? item.sendStatus ?? '')
  }));
}"""

_CHAT_LIST_TEXTS_JS = """(selector) => Array.from(document.querySelectorAll(selector)).map(n => {
  const nameBoxSpans = Array.from(n.querySelectorAll('.name-box span'));
  const nameBoxCompany = nameBoxSpans.length >= 2
    ? String(nameBoxSpans[1].innerText || nameBoxSpans[1].textContent || '').trim()
    : '';
  const loading = Boolean(
    n.matches('.status-loading, [class*="loading"], [class*="spinner"]') ||
    n.querySelector('.status-loading, [class*="loading"], [class*="spinner"]')
  );
  const failSel = '.message-status.status-error, .status-error, .status-fail, .failed, [data-status="failed"]';
  const statusEl = n.querySelector('.message-status, .msg-status, .status, [class*="message-status"]');
  const statusText = String(statusEl?.innerText || statusEl?.textContent || '').trim();
  const failed = Boolean(
    n.matches(failSel) ||
    statusEl?.matches(failSel) ||
    n.querySelector(failSel) ||
    /失败|重发|重试/.test(statusText)
  );
  return {
    text: String(n.innerText || n.textContent || ''),
    company: nameBoxCompany,
    loading,
    failed
  };
})"""

_FIND_TEXT_INPUT_JS = """(dialogOnly) => {
  const isVisible = el => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  const selectors = dialogOnly
    ? ['.dialog-wrap textarea.input-area', '.dialog-wrap textarea']
    : ['#chat-input', 'textarea', "[contenteditable='true']"];
  for (const sel of selectors) {
    for (const el of document.querySelectorAll(sel)) {
      if (!isVisible(el)) continue;
      el.scrollIntoView({ block: 'center', inline: 'center' });
      const rect = el.getBoundingClientRect();
      return {
        found: true,
        x: rect.left + rect.width / 2,
        y: rect.top + rect.height / 2,
        isInput: el.tagName === 'TEXTAREA' || el.tagName === 'INPUT'
      };
    }
  }
  return { found: false };
}"""

_READ_TEXT_INPUT_JS = """(dialogOnly) => {
  const isVisible = el => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  const selectors = dialogOnly
    ? ['.dialog-wrap textarea.input-area', '.dialog-wrap textarea']
    : ['#chat-input', 'textarea', "[contenteditable='true']"];
  for (const sel of selectors) {
    for (const el of document.querySelectorAll(sel)) {
      if (!isVisible(el)) continue;
      const isInput = el.tagName === 'TEXTAREA' || el.tagName === 'INPUT';
      return { found: true, value: isInput ? String(el.value || '') : String(el.innerText || el.textContent || '') };
    }
  }
  return { found: false, value: '' };
}"""

_FIND_SEND_BUTTON_JS = """(dialogOnly) => {
  const isVisible = el => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  const isDisabled = el => (
    Boolean(el.disabled) ||
    el.getAttribute('aria-disabled') === 'true' ||
    el.classList.contains('disabled') ||
    el.classList.contains('is-disabled') ||
    el.classList.contains('btn-disabled')
  );
  const selectors = dialogOnly
    ? [
        '.dialog-wrap .send-message',
        '.dialog-wrap [ka="dialog_confirm"]',
        '.dialog-wrap .btn-sure',
        '.dialog-wrap .btn-send',
        '.dialog-wrap .send-btn',
        '.dialog-wrap button'
      ]
    : ['.btn-send', '.send-btn', 'button'];
  const textRegex = dialogOnly ? /发送|确定|开始沟通|立即沟通/ : /发送/;
  const seen = new Set();
  for (const sel of selectors) {
    for (const el of document.querySelectorAll(sel)) {
      if (seen.has(el) || !isVisible(el)) continue;
      seen.add(el);
      if (sel.endsWith('button')) {
        const text = (el.innerText || el.textContent || '').trim();
        if (!textRegex.test(text)) continue;
      }
      el.scrollIntoView({ block: 'center', inline: 'center' });
      const rect = el.getBoundingClientRect();
      return {
        found: true,
        enabled: !isDisabled(el),
        x: rect.left + rect.width / 2,
        y: rect.top + rect.height / 2
      };
    }
  }
  return { found: false, enabled: false };
}"""

# Channel 1 (original silent background Vue composer probe & fill; does NOT invoke send).
_VUE_SILENT_PREPARE_JS = """(text) => {
  const isVisible = el => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  const input = document.querySelector('#chat-input');
  if (!input || !isVisible(input)) return { ready: false };
  const methodNames = ['handleSubmit', 'sendMessage', 'onSend', 'submitMessage', 'handleSend', 'sendText'];
  let cur = input;
  let ownerVm = null;
  let methodName = '';
  for (let depth = 0; depth <= 15 && cur; depth += 1) {
    let vm = null;
    try { vm = cur.__vue__ || null; } catch { vm = null; }
    if (vm && typeof vm === 'object') {
      for (const name of methodNames) {
        try {
          if (typeof vm[name] === 'function') {
            ownerVm = vm;
            methodName = name;
            break;
          }
        } catch { /* ignore */ }
      }
    }
    if (ownerVm) break;
    cur = cur.parentElement;
  }
  if (!ownerVm || !methodName) return { ready: false };
  const isInput = input.tagName === 'TEXTAREA' || input.tagName === 'INPUT';
  if (isInput) {
    input.value = text;
  } else {
    input.innerText = text;
  }
  input.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: text }));
  input.dispatchEvent(new Event('change', { bubbles: true }));
  try {
    if (ownerVm._data && typeof ownerVm._data === 'object' && 'enableSubmit' in ownerVm._data) {
      ownerVm._data.enableSubmit = true;
    }
  } catch { /* ignore */ }
  const readback = isInput ? String(input.value || '') : String(input.innerText || input.textContent || '');
  return { ready: true, readback, method: methodName };
}"""

_VUE_SILENT_SUBMIT_JS = """() => {
  const input = document.querySelector('#chat-input');
  if (!input) return { invoked: false };
  const methodNames = ['handleSubmit', 'sendMessage', 'onSend', 'submitMessage', 'handleSend', 'sendText'];
  let cur = input;
  for (let depth = 0; depth <= 15 && cur; depth += 1) {
    let vm = null;
    try { vm = cur.__vue__ || null; } catch { vm = null; }
    if (vm && typeof vm === 'object') {
      for (const name of methodNames) {
        try {
          if (typeof vm[name] === 'function') {
            try {
              if (vm._data && typeof vm._data === 'object' && 'enableSubmit' in vm._data) {
                vm._data.enableSubmit = true;
              }
            } catch { /* ignore */ }
            vm[name]();
            return { invoked: true, method: name };
          }
        } catch { /* ignore */ }
      }
    }
    cur = cur.parentElement;
  }
  return { invoked: false };
}"""

_HAS_FILE_INPUT_JS = "() => Boolean(document.querySelector(\"input[type='file']\"))"

_FIND_IMAGE_BUTTON_JS = """() => {
  const isVisible = el => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  const isDisabled = el => (
    Boolean(el.disabled) ||
    el.getAttribute('aria-disabled') === 'true' ||
    el.classList.contains('disabled') ||
    el.classList.contains('is-disabled') ||
    el.classList.contains('btn-disabled')
  );
  const labelOf = el => [
    el.getAttribute('title') || '',
    el.getAttribute('aria-label') || '',
    el.innerText || el.textContent || ''
  ].join(' ').trim();
  const excludedActionRe = /发简历|换电话|换微信|投简历|发送简历/;

  let inputEl = null;
  for (const sel of ['#chat-input', 'textarea', "[contenteditable='true']"]) {
    for (const el of document.querySelectorAll(sel)) {
      if (isVisible(el)) {
        inputEl = el;
        break;
      }
    }
    if (inputEl) break;
  }
  if (!inputEl) return { found: false };
  const inputRect = inputEl.getBoundingClientRect();

  // Narrow search scope to the composer container surrounding #chat-input without swallowing chat history.
  let scope = inputEl.parentElement || document;
  let cur = inputEl.parentElement;
  for (let depth = 0; depth < 6 && cur && cur !== document.body; depth += 1) {
    if (cur.querySelector('.chat-record, #messages, .chat-user, .user-list')) break;
    scope = cur;
    cur = cur.parentElement;
  }

  const inToolbarRegion = rect => (
    rect.bottom <= inputRect.top + 16 &&
    rect.top >= inputRect.top - 120 &&
    rect.left >= inputRect.left - 48 &&
    rect.right <= inputRect.right + 80
  );

  // Pass 1: explicit image toolbar button attributes/classes.
  const explicitSelectors = [
    '[title*="图片"]',
    '[aria-label*="图片"]',
    '.btn-image',
    '.icon-image',
    '.btn-img',
    '.icon-img',
    '[ka*="img"]',
    '[ka*="image"]',
    '[class*="img"]',
    '[class*="image"]'
  ];
  const explicitSeen = new Set();
  const explicitCandidates = [];
  for (let sIdx = 0; sIdx < explicitSelectors.length; sIdx += 1) {
    for (const el of scope.querySelectorAll(explicitSelectors[sIdx])) {
      if (explicitSeen.has(el) || !isVisible(el) || isDisabled(el)) continue;
      explicitSeen.add(el);
      const tag = el.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'FORM') continue;
      if (el.closest('.chat-record, #messages, .chat-user, .user-list, #chat-list')) continue;
      const lbl = labelOf(el);
      if (excludedActionRe.test(lbl)) continue;
      const rect = el.getBoundingClientRect();
      if (rect.width > 120 || rect.height > 80) continue;
      const inToolbarContainer = Boolean(
        el.closest('.chat-controls, .message-controls, .chat-toolbar, .toolbar, .editor-toolbar, .chat-op')
      );
      if (!inToolbarRegion(rect) && !inToolbarContainer) continue;
      const specificity = (explicitSelectors.length - sIdx) * 100 - rect.width * rect.height * 0.01;
      explicitCandidates.push({ el, score: specificity });
    }
  }
  if (explicitCandidates.length > 0) {
    explicitCandidates.sort((a, b) => b.score - a.score);
    const best = explicitCandidates[0].el;
    best.scrollIntoView({ block: 'center', inline: 'center' });
    const rect = best.getBoundingClientRect();
    return {
      found: true,
      x: rect.left + rect.width / 2,
      y: rect.top + rect.height / 2,
      source: 'explicit'
    };
  }

  // Pass 2: fallback to the 3rd visible small icon control (index 2) in the left icon bar above #chat-input
  // before 发简历 / 换电话 / 换微信.
  const controlQuery = [
    '.chat-controls > *',
    '.message-controls > *',
    '.chat-toolbar > *',
    '.toolbar > *',
    '.editor-toolbar > *',
    'button',
    'a',
    '[role="button"]',
    'span',
    'i'
  ].join(', ');
  const rawControls = [];
  const seenCtrl = new Set();
  for (const el of scope.querySelectorAll(controlQuery)) {
    if (seenCtrl.has(el) || !isVisible(el) || isDisabled(el)) continue;
    seenCtrl.add(el);
    if (el === inputEl || el.contains(inputEl)) continue;
    if (el.closest('.chat-record, #messages, .chat-user, .user-list, #chat-list')) continue;
    const rect = el.getBoundingClientRect();
    if (rect.bottom > inputRect.top + 12 || rect.top < inputRect.top - 96) continue;
    if (rect.left < inputRect.left - 32 || rect.right > inputRect.right + 40) continue;
    const lbl = labelOf(el);
    const isActionStop = excludedActionRe.test(lbl);
    if (!isActionStop && (rect.width < 10 || rect.width > 64 || rect.height < 10 || rect.height > 64)) {
      continue;
    }
    rawControls.push({
      el,
      left: rect.left,
      top: rect.top,
      cx: rect.left + rect.width / 2,
      cy: rect.top + rect.height / 2,
      area: rect.width * rect.height,
      isActionStop
    });
  }
  rawControls.sort((a, b) => (a.left - b.left) || (a.top - b.top) || (b.area - a.area));

  // Deduplicate nested/overlapping controls (e.g. <button><i class="icon"></i></button>).
  const deduped = [];
  for (const item of rawControls) {
    const overlap = deduped.find(
      prev =>
        prev.el.contains(item.el) ||
        item.el.contains(prev.el) ||
        (Math.abs(prev.cx - item.cx) < 8 && Math.abs(prev.cy - item.cy) < 8)
    );
    if (!overlap) deduped.push(item);
  }

  const leftIcons = [];
  for (const item of deduped) {
    if (item.isActionStop) break;
    leftIcons.push(item);
  }
  if (leftIcons.length >= 3) {
    const third = leftIcons[2].el;
    third.scrollIntoView({ block: 'center', inline: 'center' });
    const rect = third.getBoundingClientRect();
    return {
      found: true,
      x: rect.left + rect.width / 2,
      y: rect.top + rect.height / 2,
      source: 'toolbar_index_3'
    };
  }
  return { found: false };
}"""

_FIND_IMAGE_FILE_INPUT_JS = """() => {
  const inputs = Array.from(document.querySelectorAll("input[type='file']"));
  for (let i = 0; i < inputs.length; i += 1) {
    const el = inputs[i];
    if (el.disabled) continue;
    const accept = String(el.getAttribute('accept') || '').trim().toLowerCase();
    if (!accept) {
      const hint = `${el.id || ''} ${el.name || ''} ${el.className || ''}`.toLowerCase();
      if (/(?:pdf|resume|jianli|doc)/.test(hint) && !/(?:img|image|pic|photo|png|jpg)/.test(hint)) {
        continue;
      }
      return { found: true, selector: "input[type='file']", index: i, accept };
    }
    const allowsImage = /image|png|jpe?g/.test(accept);
    const hasPdfOrDoc = /pdf|msword|wordprocessingml|\\.docx?\\b/.test(accept);
    if (allowsImage && !hasPdfOrDoc) {
      return { found: true, selector: "input[type='file']", index: i, accept };
    }
    if (allowsImage && hasPdfOrDoc && /image\\/\\*|image\\/png|image\\/jpeg|\\.png\\b|\\.jpe?g\\b/.test(accept)) {
      return { found: true, selector: "input[type='file']", index: i, accept };
    }
  }
  return { found: false };
}"""


def validate_loopback_cdp(url: str) -> str:
    parsed = urlsplit(url or "")
    try:
        port = parsed.port
    except ValueError:
        port = None
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "localhost"}
        or not port
        or parsed.username
        or parsed.password
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise BeforeActionFailure("LOOPBACK_CDP_REQUIRED")
    return url


def _is_chat_url(url: str) -> bool:
    return "/web/geek/chat" in url or "/chat.html" in url


class BossChatSession:
    """Single-session multi-step native CDP sender for one job task."""

    def __init__(self, connector: BossChatConnector, snapshot: dict[str, Any]):
        self._connector = connector
        self._snapshot = snapshot
        self._client: Any = None
        self._prepared = False
        self._mode: str = ""
        self._before_target_ids: set[str] = set()
        self._job_target_id: str | None = None
        self._toolbar_settled = False
        self._binding_info: dict[str, str] = {}

    def _record_binding(self, data: Any) -> None:
        if not isinstance(data, dict):
            return
        candidates = {
            "hr_name": _clean_hr_name(str(data.get("hr_name") or data.get("hrName") or data.get("bossName") or "")),
            "hr_title": str(data.get("hr_title") or data.get("hrTitle") or "").strip(),
            "hr_active": str(data.get("hr_active") or data.get("hrActive") or "").strip(),
            "encrypt_boss_id": str(
                data.get("encrypt_boss_id") or data.get("encryptBossId") or data.get("bossId") or ""
            ).strip(),
            "observed_company": str(
                data.get("observed_company")
                or data.get("observedCompany")
                or data.get("brandName")
                or data.get("companyName")
                or ""
            ).strip(),
        }
        for key, value in candidates.items():
            if value:
                self._binding_info[key] = value

    def _with_binding(self, result: dict[str, Any]) -> dict[str, Any]:
        if self._binding_info:
            return {**result, "binding_info": dict(self._binding_info)}
        return result

    def __enter__(self) -> BossChatSession:
        return self

    def __exit__(self, exc_type=None, exc=None, tb=None) -> None:
        self.close()

    def close(self) -> None:
        if self._client is not None:
            client, self._client = self._client, None
            try:
                client.close()
            except Exception:
                pass
        self._prepared = False
        self._mode = ""
        self._job_target_id = None
        self._toolbar_settled = False
        self._binding_info = {}

    def _ensure_client(self) -> Any:
        if self._client is None:
            resolved_cdp = validate_loopback_cdp(self._connector.cdp_url)
            self._client = self._connector._create_client(resolved_cdp)
            self._client.connect()
        return self._client

    def _prepare_if_needed(self, set_acted: Callable[[], None]) -> dict[str, Any] | None:
        if self._prepared:
            return None

        job_url = str(self._snapshot.get("job_url", ""))
        if not self._connector._allowed_navigation_url(job_url):
            raise BeforeActionFailure("SEND_TARGET_INVALID")

        client = self._ensure_client()
        goto_timeout = 10000 if self._connector._test_origin else 25000

        self._before_target_ids = {
            str(t["targetId"]) for t in client.list_targets() if isinstance(t, dict) and t.get("targetId")
        }
        self._job_target_id = client.open_tab()
        client.navigate(job_url, timeout_ms=goto_timeout)

        if self._connector._policy_provider is not None:
            policy = self._connector._policy_provider()
            if int(policy.get("browse_max_seconds", 0)) > 0:
                dwell = sample_browse_dwell(policy, rng=self._connector._rng)
                self._connector._wait_seconds(dwell)

        self._connector._wait_for_job_detail_ready(client, self._snapshot)
        try:
            _, detail_hr = client.evaluate(_DETAIL_HR_EXTRACT_JS, timeout_ms=3000)
        except Exception:
            detail_hr = None
        if isinstance(detail_hr, dict):
            self._record_binding(detail_hr)

        effective_snapshot = (
            {**self._snapshot, "detail_hr_name": self._binding_info["hr_name"]}
            if self._binding_info.get("hr_name")
            else self._snapshot
        )

        click_info = self._connector._click_contact_button(client)
        mode, payload = self._connector._resolve_chat_or_popup(
            client,
            self._before_target_ids,
            self._job_target_id,
            effective_snapshot,
            click_info,
            on_observed=self._record_binding,
        )

        if mode == "preset_greeting":
            btn = payload.get("confirmButton") if isinstance(payload, dict) else None
            if not isinstance(btn, dict) or not btn.get("found"):
                raise BeforeActionFailure("SEND_BUTTON_DISABLED")
            set_acted()
            client.click_at(float(btn["x"]), float(btn["y"]))
            self._connector._wait_after_preset_confirm(client)
            self._mode = "preset_greeting_confirmed"
            self._prepared = True
            return self._with_binding({"preset_greeting_used": True})

        if mode == "chat_page":
            chat_observed = self._connector._wait_for_chat_target(client, effective_snapshot)
            self._record_binding(chat_observed)
            self._connector._wait_for_chat_composer_ready(client)

        self._mode = mode
        self._prepared = True
        return None

    def perform(self, kind: str, content: str | Path) -> dict[str, Any]:
        if kind not in {"text", "image"}:
            raise BeforeActionFailure("SEND_TARGET_INVALID")

        image_path: Path | None = None
        if kind == "image":
            image_path = Path(content)
            if (
                not image_path.is_file()
                or image_path.suffix.lower() != ".png"
                or image_path.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n"
            ):
                raise BeforeActionFailure("IMAGE_MISSING")
            expected = image_path.name
        else:
            expected = str(content)

        acted = False

        def mark_acted() -> None:
            nonlocal acted
            acted = True

        try:
            preset_result = self._prepare_if_needed(mark_acted)
            if preset_result is not None:
                return preset_result

            client = self._client
            assert client is not None

            if self._mode == "preset_greeting_confirmed":
                return self._with_binding({"preset_greeting_used": True})

            if self._mode == "popup_dialog":
                if kind == "image":
                    raise BeforeActionFailure("STARTCHAT_REDIRECT_UNAVAILABLE")
                self._connector._send_via_popup_dialog(
                    client,
                    self._before_target_ids,
                    self._snapshot,
                    expected,
                    mark_acted,
                )
                return self._with_binding({"preset_greeting_used": False})

            # Standard chat_page mode
            self._connector._safety(client, uncertain=False)

            if kind == "text":
                pre_state = self._connector._delivery_state(client, expected, kind="text")
                if pre_state == "delivered":
                    return self._with_binding({"preset_greeting_used": False})
                if pre_state in {"pending", "failed"}:
                    raise UnknownOutcome("EXISTING_MESSAGE_PENDING_OR_FAILED")

            baseline = len(self._connector._records(client))
            if kind == "text":
                self._connector._send_text_dual_channel(client, expected, mark_acted)
            else:
                assert image_path is not None
                control = self._connector._wait_for_image_control(client)
                file_selected = False
                if control.get("kind") == "button":
                    settle_sec = 0.05 if self._connector._test_origin else 0.8
                    chooser_timeout_ms = 3000 if self._connector._test_origin else 6000
                    if not self._toolbar_settled:
                        self._connector._wait_seconds(settle_sec)
                        self._toolbar_settled = True
                    choice = client.choose_file_via_click(
                        float(control["x"]),
                        float(control["y"]),
                        [str(image_path.resolve())],
                        timeout_ms=chooser_timeout_ms,
                    )
                    if not (isinstance(choice, dict) and choice.get("chosen") is True):
                        # File chooser did not open (acted is still False): settle, re-check safety, re-query button, retry once.
                        self._connector._wait_seconds(settle_sec)
                        self._connector._safety(client, uncertain=False)
                        _, refreshed_btn = client.evaluate(_FIND_IMAGE_BUTTON_JS, timeout_ms=4000)
                        if isinstance(refreshed_btn, dict) and refreshed_btn.get("found"):
                            choice = client.choose_file_via_click(
                                float(refreshed_btn["x"]),
                                float(refreshed_btn["y"]),
                                [str(image_path.resolve())],
                                timeout_ms=chooser_timeout_ms,
                            )
                    if isinstance(choice, dict) and choice.get("chosen") is True:
                        acted = True
                        file_selected = True
                        self._connector._wait_seconds(0.1)
                    else:
                        _, direct_inp = client.evaluate(_FIND_IMAGE_FILE_INPUT_JS, timeout_ms=4000)
                        if isinstance(direct_inp, dict) and direct_inp.get("found"):
                            control = {
                                "kind": "file_input",
                                "selector": str(direct_inp.get("selector") or FILE_INPUT),
                                "index": int(direct_inp.get("index") or 0),
                            }
                        else:
                            raise BeforeActionFailure("IMAGE_INPUT_MISSING")

                if not file_selected:
                    if control.get("kind") == "file_input":
                        acted = True  # Some BOSS upload controls send immediately on file selection.
                        idx = int(control.get("index") or 0)
                        selector = str(control.get("selector") or FILE_INPUT)
                        if idx > 0:
                            client.set_file_input(selector, [str(image_path.resolve())], index=idx)
                        else:
                            client.set_file_input(selector, [str(image_path.resolve())])
                        self._connector._wait_seconds(0.1)
                    else:
                        raise BeforeActionFailure("IMAGE_INPUT_MISSING")

                if self._connector._delivery_state(client, expected, kind="image", baseline=baseline) == "none":
                    _, send_btn = client.evaluate(_FIND_SEND_BUTTON_JS, [False], timeout_ms=4000)
                    if isinstance(send_btn, dict) and send_btn.get("found") and send_btn.get("enabled"):
                        client.click_at(float(send_btn["x"]), float(send_btn["y"]))

            self._connector._confirm_delivery(
                client,
                self._before_target_ids,
                self._snapshot,
                expected,
                kind=kind,
                baseline=baseline,
            )
            return self._with_binding({"preset_greeting_used": False})
        except (BeforeActionFailure, UnknownOutcome, SafetyStop) as exc:
            # Keep the prepared background chat/popup tab alive when image upload is unavailable
            # pre-action so the fallback text step executes immediately in the same session.
            if not (
                isinstance(exc, BeforeActionFailure)
                and self._prepared
                and str(exc) in {"IMAGE_INPUT_MISSING", "STARTCHAT_REDIRECT_UNAVAILABLE"}
            ):
                self.close()
            raise
        except BossCdpUnreachableError as exc:
            self.close()
            if acted:
                raise UnknownOutcome("SEND_CONFIRMATION_UNKNOWN") from exc
            raise BeforeActionFailure("CHROME_CDP_UNREACHABLE") from exc
        except BossCdpDisconnectedError as exc:
            self.close()
            if acted:
                raise UnknownOutcome("SEND_CONFIRMATION_UNKNOWN") from exc
            raise BeforeActionFailure("CHROME_CDP_DISCONNECTED") from exc
        except (BossCdpTimeoutError, TimeoutError) as exc:
            self.close()
            if acted:
                raise UnknownOutcome("SEND_CONFIRMATION_UNKNOWN") from exc
            raise BeforeActionFailure("BOSS_PAGE_TIMEOUT") from exc
        except BossCdpError as exc:
            self.close()
            if acted:
                raise UnknownOutcome("SEND_CONFIRMATION_UNKNOWN") from exc
            if exc.code in NODE_ENV_ERROR_CODES:
                raise BeforeActionFailure(exc.code) from exc
            if exc.code == "LOOPBACK_CDP_REQUIRED":
                raise BeforeActionFailure("LOOPBACK_CDP_REQUIRED") from exc
            if exc.code == "UNAUTHORIZED_NAVIGATION":
                raise BeforeActionFailure("SEND_TARGET_INVALID") from exc
            if exc.code == "IMAGE_INPUT_MISSING":
                raise BeforeActionFailure("IMAGE_INPUT_MISSING") from exc
            raise BeforeActionFailure("BOSS_ACTION_FAILED") from exc
        except Exception as exc:
            self.close()
            if acted:
                raise UnknownOutcome("SEND_CONFIRMATION_UNKNOWN") from exc
            raise BeforeActionFailure("BOSS_ACTION_FAILED") from exc


class BossChatConnector:
    def __init__(
        self,
        cdp_url: str | Callable[[], str],
        *,
        _test_origin: str | None = None,
        policy_provider: Callable[[], dict[str, Any]] | None = None,
        recheck_delay_seconds: float | None = None,
        image_recheck_delay_seconds: float | None = None,
        preset_settle_delay_seconds: float | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        rng: random.Random | None = None,
        max_session_seconds: float = 150.0,
        client_factory: Callable[..., Any] | None = None,
    ):
        self._cdp_url_resolver = cdp_url if callable(cdp_url) else (lambda value=cdp_url: value)
        self._test_origin = _test_origin.rstrip("/") if _test_origin else None
        if self._test_origin:
            parsed = urlsplit(self._test_origin)
            if (
                parsed.scheme != "http"
                or parsed.hostname not in {"localhost", "127.0.0.1"}
                or not parsed.port
                or parsed.path
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError("LOOPBACK_TEST_ORIGIN_REQUIRED")
        self._policy_provider = policy_provider
        self._recheck_delay = (
            float(recheck_delay_seconds)
            if recheck_delay_seconds is not None
            else (0.15 if self._test_origin else 6.0)
        )
        self._image_recheck_delay = (
            float(image_recheck_delay_seconds)
            if image_recheck_delay_seconds is not None
            else (
                float(recheck_delay_seconds)
                if recheck_delay_seconds is not None
                else (0.15 if self._test_origin else 3.0)
            )
        )
        self._preset_settle_delay = (
            float(preset_settle_delay_seconds)
            if preset_settle_delay_seconds is not None
            else (0.15 if self._test_origin else 5.0)
        )
        self._sleep_fn = sleep_fn
        self._rng = rng
        self._max_session_seconds = float(max_session_seconds)
        self._client_factory = client_factory

    @property
    def cdp_url(self) -> str:
        return self._cdp_url_resolver()

    def _create_client(self, resolved_cdp: str) -> Any:
        if self._client_factory is not None:
            return self._client_factory(
                resolved_cdp,
                _test_origin=self._test_origin,
                max_session_seconds=self._max_session_seconds,
            )
        return NativeBossCdpClient(
            resolved_cdp,
            _test_origin=self._test_origin,
            max_session_seconds=self._max_session_seconds,
        )

    def _allowed_navigation_url(self, url: str) -> bool:
        parsed = urlsplit(url)
        if self._test_origin:
            origin = urlsplit(self._test_origin)
            return parsed.scheme == origin.scheme and parsed.netloc == origin.netloc
        host = (parsed.hostname or "").lower()
        return parsed.scheme == "https" and (host == "zhipin.com" or host.endswith(".zhipin.com"))

    def _allowed_subresource_url(self, url: str) -> bool:
        parsed = urlsplit(url)
        scheme = parsed.scheme.lower()
        if scheme in {"data", "blob"}:
            return True
        if self._test_origin:
            origin = urlsplit(self._test_origin)
            return parsed.scheme == origin.scheme and parsed.netloc == origin.netloc
        host = (parsed.hostname or "").lower()
        is_zhipin = host == "zhipin.com" or host.endswith(".zhipin.com")
        is_bosszhipin = host == "bosszhipin.com" or host.endswith(".bosszhipin.com")
        if scheme == "https" and (is_zhipin or is_bosszhipin):
            return True
        if scheme == "wss" and (host.endswith(".zhipin.com") or host.endswith(".bosszhipin.com")):
            return True
        return False

    def _allowed_url(self, url: str) -> bool:
        return self._allowed_navigation_url(url)

    def _wait_seconds(self, seconds: float) -> None:
        if seconds <= 0:
            return
        if self._sleep_fn is not None:
            self._sleep_fn(seconds)
            return
        time.sleep(seconds)

    def _poll_sleep(self, seconds: float) -> None:
        if seconds <= 0:
            return
        time.sleep(seconds)

    def _observe_target(self, client: Any) -> dict[str, str]:
        try:
            url, raw = client.evaluate(_OBSERVE_TARGET_JS, timeout_ms=4000)
        except (BossCdpDisconnectedError, BossCdpTimeoutError, BossCdpUnreachableError):
            raise
        except Exception:
            return {"url": client.current_url or "", "text": ""}
        observed: dict[str, str] = {"url": url or client.current_url or "", "text": ""}
        if isinstance(raw, dict):
            for key, value in raw.items():
                if isinstance(value, str) and value.strip():
                    observed[str(key)] = value.strip()
                elif isinstance(value, (list, tuple)):
                    joined = " ".join(str(item).strip() for item in value if isinstance(item, str) and item.strip())
                    if joined:
                        observed[str(key)] = joined
        return observed

    def _safety(self, client: Any, *, uncertain: bool) -> None:
        url, body = client.evaluate(_BODY_TEXT_JS, timeout_ms=4000)
        page_path = urlsplit(str(url or getattr(client, "current_url", "") or "")).path.lower()
        if page_path == "/web/passport/zp/security.html" or "captcha" in page_path or "verify" in page_path:
            raise SafetyStop("captcha", uncertain=uncertain)
        if "login" in page_path or "signin" in page_path:
            raise SafetyStop("login_required", uncertain=uncertain)
        if isinstance(body, dict):
            signal = str(body.get("signal") or "").strip()
            if signal in SAFETY:
                raise SafetyStop(signal, uncertain=uncertain)
            text = str(body.get("text") or "")
            for code in ("login_required", "rate_limit", "account_abnormal"):
                if any(marker in text for marker in SAFETY[code]):
                    raise SafetyStop(code, uncertain=uncertain)
            return
        text = str(body or "")
        for code, markers in SAFETY.items():
            if any(marker in text for marker in markers):
                raise SafetyStop(code, uncertain=uncertain)

    @staticmethod
    def _check_job_closed(client: Any) -> None:
        _, data = client.evaluate(_TITLE_AND_BODY_JS, timeout_ms=4000)
        title = str(data.get("title", "")) if isinstance(data, dict) else ""
        body = str(data.get("body", "")) if isinstance(data, dict) else ""
        combined = f"{title}\n{body}"
        if any(marker in combined for marker in JOB_CLOSED_MARKERS):
            raise JobClosedFailure("JOB_CLOSED")

    def _wait_for_job_detail_ready(self, client: Any, snapshot: dict[str, Any]) -> None:
        attempts = 10 if self._test_origin else 25
        interval_sec = 0.15 if self._test_origin else 0.4
        for attempt in range(attempts):
            self._safety(client, uncertain=False)
            self._check_job_closed(client)
            observed = self._observe_target(client)
            if target_matches(snapshot, observed):
                return
            if attempt + 1 < attempts:
                self._poll_sleep(interval_sec)
        raise BeforeActionFailure("CHAT_TARGET_MISMATCH")

    def _wait_for_chat_target(self, client: Any, snapshot: dict[str, Any]) -> dict[str, str]:
        attempts = 10 if self._test_origin else 25
        interval_sec = 0.12 if self._test_origin else 0.4
        for attempt in range(attempts):
            self._safety(client, uncertain=False)
            observed = self._observe_target(client)
            if target_matches(snapshot, observed):
                return observed
            if attempt + 1 < attempts:
                self._poll_sleep(interval_sec)
        raise BeforeActionFailure("CHAT_TARGET_MISMATCH")

    def _wait_for_chat_composer_ready(
        self,
        client: Any,
        *,
        attempts: int | None = None,
        interval_sec: float | None = None,
    ) -> dict[str, Any]:
        max_attempts = attempts if attempts is not None else (20 if self._test_origin else 50)
        sleep_sec = interval_sec if interval_sec is not None else (0.12 if self._test_origin else 0.4)
        for attempt in range(max_attempts):
            self._safety(client, uncertain=False)
            _, field = client.evaluate(_FIND_TEXT_INPUT_JS, [False], timeout_ms=4000)
            if isinstance(field, dict) and field.get("found"):
                return field
            if attempt + 1 < max_attempts:
                self._poll_sleep(sleep_sec)
        raise BeforeActionFailure("MESSAGE_INPUT_MISSING")

    def _wait_for_file_input(self, client: Any) -> bool:
        attempts = 4 if self._test_origin else 5
        interval_sec = 0.12 if self._test_origin else 0.4
        for attempt in range(attempts):
            self._safety(client, uncertain=False)
            _, has_file_input = client.evaluate(_HAS_FILE_INPUT_JS, timeout_ms=4000)
            if bool(has_file_input):
                return True
            if attempt + 1 < attempts:
                self._poll_sleep(interval_sec)
        return False

    def _wait_for_image_control(self, client: Any) -> dict[str, Any]:
        attempts = 5 if self._test_origin else 6
        interval_sec = 0.12 if self._test_origin else 0.4
        for attempt in range(attempts):
            self._safety(client, uncertain=False)
            _, btn = client.evaluate(_FIND_IMAGE_BUTTON_JS, timeout_ms=4000)
            if isinstance(btn, dict) and btn.get("found"):
                return {
                    "kind": "button",
                    "x": float(btn["x"]),
                    "y": float(btn["y"]),
                    "source": str(btn.get("source") or ""),
                }
            _, inp = client.evaluate(_FIND_IMAGE_FILE_INPUT_JS, timeout_ms=4000)
            if isinstance(inp, dict) and inp.get("found"):
                return {
                    "kind": "file_input",
                    "selector": str(inp.get("selector") or FILE_INPUT),
                    "index": int(inp.get("index") or 0),
                }
            if attempt + 1 < attempts:
                self._poll_sleep(interval_sec)
        return {"kind": "none"}

    def _wait_after_preset_confirm(self, client: Any) -> None:
        steps = 3 if self._test_origin else 6
        interval = 0.1 if self._test_origin else 0.25
        for _ in range(steps):
            self._poll_sleep(interval)
            self._safety(client, uncertain=True)
            try:
                _, inspection = client.evaluate(_POPUP_INSPECT_JS, timeout_ms=3000)
            except (BossCdpDisconnectedError, BossCdpTimeoutError):
                raise
            except Exception:
                break
            if not isinstance(inspection, dict) or inspection.get("kind") != "preset_greeting":
                break
        self._wait_seconds(self._preset_settle_delay)
        self._safety(client, uncertain=True)

    @staticmethod
    def _records(client: Any) -> list[dict[str, Any]]:
        try:
            _, rows = client.evaluate(_RECORDS_JS, [MESSAGE_ROW], timeout_ms=4000)
            return rows if isinstance(rows, list) else []
        except (BossCdpDisconnectedError, BossCdpTimeoutError):
            raise
        except Exception:
            return []

    @staticmethod
    def _vue_records(client: Any) -> list[dict[str, Any]]:
        try:
            _, rows = client.evaluate(_VUE_MESSAGES_JS, timeout_ms=3000)
            return rows if isinstance(rows, list) else []
        except (BossCdpDisconnectedError, BossCdpTimeoutError):
            raise
        except Exception:
            return []

    def _delivery_state(
        self,
        client: Any,
        expected: str,
        *,
        kind: str = "text",
        baseline: int = 0,
    ) -> str:
        dom_rows = self._records(client)
        if kind == "image":
            matched = [
                row
                for row in dom_rows[baseline:]
                if row.get("own")
                and row.get("image")
                and _image_name_matches(expected, row.get("imageName"))
            ]
            if any(row.get("failed") for row in matched):
                return "failed"
            if any(not row.get("sending") for row in matched):
                return "delivered"
            if any(row.get("sending") for row in matched):
                return "pending"
            return "none"

        dom_matches = [
            row
            for row in dom_rows
            if row.get("own")
            and message_matches(
                expected,
                _strip_status_badges(str(row.get("text", ""))),
                own=True,
                failed=False,
                sending=False,
            )
        ]
        vue_rows = self._vue_records(client)
        vue_matches: list[dict[str, bool]] = []
        for item in vue_rows:
            if not item.get("own"):
                continue
            if not message_matches(
                expected,
                _strip_status_badges(str(item.get("text", ""))),
                own=True,
                failed=False,
                sending=False,
            ):
                continue
            status = str(item.get("status", "")).strip().lower()
            is_failed = status in {"failed", "fail", "error", "-1", "4"}
            is_sending = (not is_failed) and status in {"sending", "pending", "0"}
            vue_matches.append({"failed": is_failed, "sending": is_sending})

        if any(row.get("failed") for row in dom_matches) or any(row["failed"] for row in vue_matches):
            return "failed"
        if dom_matches:
            if any(not row.get("sending") for row in dom_matches):
                return "delivered"
            return "pending"
        if vue_matches:
            if any(not row["sending"] for row in vue_matches):
                return "delivered"
            return "pending"
        return "none"

    def _click_contact_button(self, client: Any) -> dict[str, Any]:
        max_attempts = 6 if self._test_origin else 15
        interval_sec = 0.15 if self._test_origin else 0.4
        for attempt in range(max_attempts):
            _, result = client.evaluate(_CONTACT_EVAL_JS, timeout_ms=4000)
            if isinstance(result, dict) and result.get("clicked"):
                return result
            if attempt + 1 < max_attempts:
                self._poll_sleep(interval_sec)
        self._check_job_closed(client)
        raise BeforeActionFailure("CONTACT_BUTTON_MISSING")

    @staticmethod
    def _has_chat_controls(client: Any) -> tuple[bool, bool]:
        try:
            _, info = client.evaluate(_HAS_CHAT_CONTROLS_JS, timeout_ms=3000)
            if isinstance(info, dict):
                has_visible = info.get("hasVisibleInput") if "hasVisibleInput" in info else info.get("hasAny")
                return bool(has_visible), bool(info.get("hasChatInput"))
            return False, False
        except (BossCdpDisconnectedError, BossCdpTimeoutError):
            raise
        except Exception:
            return False, False

    def _find_new_chat_popup(
        self,
        client: Any,
        before_target_ids: set[str],
        job_target_id: str | None,
    ) -> dict[str, Any] | None:
        targets = client.list_targets()
        for item in reversed(targets):
            tid = str(item.get("targetId") or "")
            url = str(item.get("url") or "")
            if not tid or tid in before_target_ids or tid == job_target_id:
                continue
            if _is_chat_url(url) and self._allowed_navigation_url(url):
                return item
        return None

    def _resolve_chat_or_popup(
        self,
        client: Any,
        before_target_ids: set[str],
        job_target_id: str | None,
        snapshot: dict[str, Any],
        click_info: dict[str, Any],
        *,
        on_observed: Callable[[dict[str, str]], None] | None = None,
    ) -> tuple[str, Any]:
        attempts = 20 if self._test_origin else 50
        interval_sec = 0.12 if self._test_origin else 0.4
        goto_timeout = 10000 if self._test_origin else 25000
        redirect_url = str(click_info.get("redirectUrl") or "").strip()
        real_clicked = False
        redirect_attempted = False
        adopted_popup_id: str | None = None
        real_click_attempt = 2 if self._test_origin else 6
        redirect_fallback_attempt = 4 if self._test_origin else 10

        for attempt in range(attempts):
            try:
                self._safety(client, uncertain=False)
                _, inspection = client.evaluate(_POPUP_INSPECT_JS, timeout_ms=3000)
            except (BossCdpDisconnectedError, BossCdpTimeoutError, SafetyStop):
                raise
            except Exception:
                inspection = None

            popup_kind = inspection.get("kind") if isinstance(inspection, dict) else "none"

            # Branch D: Same HR contacted on another job -> never click confirm, stop immediately.
            if popup_kind == "switch_job_confirm":
                raise BeforeActionFailure("HR_ALREADY_CONTACTED_OTHER_JOB")

            # Branch C: Preset greeting confirmation popup -> confirm once without duplicate custom send.
            if popup_kind == "preset_greeting":
                return ("preset_greeting", inspection)

            # Branch B: Start-chat popup with editable textarea.
            if popup_kind == "startchat_dialog":
                if not redirect_attempted and redirect_url and _is_chat_url(redirect_url):
                    target_url = urljoin(client.current_url or str(snapshot.get("job_url", "")), redirect_url)
                    if not self._allowed_navigation_url(target_url):
                        raise BeforeActionFailure("SEND_TARGET_INVALID")
                    redirect_attempted = True
                    client.navigate(target_url, timeout_ms=goto_timeout)
                    self._safety(client, uncertain=False)
                    continue
                return ("popup_dialog", None)

            # Branch A (new background popup tab matching chat URL)
            if adopted_popup_id is None:
                popup = self._find_new_chat_popup(client, before_target_ids, job_target_id)
                if popup is not None:
                    adopted_popup_id = str(popup["targetId"])
                    client.adopt_tab(adopted_popup_id, own=True, close_previous_owned=False)

            if adopted_popup_id is not None:
                self._safety(client, uncertain=False)
                has_any, _ = self._has_chat_controls(client)
                if has_any:
                    observed = self._observe_target(client)
                    if target_matches(snapshot, observed):
                        if on_observed is not None:
                            on_observed(observed)
                        if job_target_id and job_target_id != adopted_popup_id:
                            client.close_target(job_target_id)
                        return ("chat_page", None)

            # Branch A (same-tab navigation or inline chat)
            current_url = client.current_url or ""
            has_any, has_chat_input = self._has_chat_controls(client)
            if _is_chat_url(current_url) and has_any:
                observed = self._observe_target(client)
                if target_matches(snapshot, observed):
                    if on_observed is not None:
                        on_observed(observed)
                    return ("chat_page", None)

            if not _is_chat_url(current_url) and has_chat_input:
                observed = self._observe_target(client)
                if target_matches(snapshot, observed):
                    if on_observed is not None:
                        on_observed(observed)
                    return ("chat_page", None)

            if attempt == real_click_attempt and not real_clicked and adopted_popup_id is None and not _is_chat_url(current_url):
                x = click_info.get("x")
                y = click_info.get("y")
                if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                    real_clicked = True
                    try:
                        client.click_at(float(x), float(y))
                    except (BossCdpDisconnectedError, BossCdpTimeoutError):
                        raise
                    except Exception:
                        pass

            if (
                attempt == redirect_fallback_attempt
                and not redirect_attempted
                and adopted_popup_id is None
                and not _is_chat_url(current_url)
                and popup_kind == "none"
                and redirect_url
                and _is_chat_url(redirect_url)
            ):
                target_url = urljoin(current_url or str(snapshot.get("job_url", "")), redirect_url)
                if self._allowed_navigation_url(target_url):
                    redirect_attempted = True
                    client.navigate(target_url, timeout_ms=goto_timeout)
                    continue

            if attempt + 1 < attempts:
                self._poll_sleep(interval_sec)

        has_any, _ = self._has_chat_controls(client)
        if _is_chat_url(client.current_url or "") or has_any:
            self._safety(client, uncertain=False)
            observed = self._observe_target(client)
            if target_matches(snapshot, observed) and has_any:
                if on_observed is not None:
                    on_observed(observed)
                if adopted_popup_id and job_target_id and job_target_id != adopted_popup_id:
                    client.close_target(job_target_id)
                return ("chat_page", None)
            if not target_matches(snapshot, observed):
                raise BeforeActionFailure("CHAT_TARGET_MISMATCH")
        raise BeforeActionFailure("CHAT_NAVIGATION_TIMEOUT")

    def _send_text_dual_channel(
        self,
        client: Any,
        expected: str,
        set_acted: Callable[[], None],
    ) -> None:
        # Ensure visible text composer is ready (guards against brief Vue re-renders between steps).
        field = self._wait_for_chat_composer_ready(
            client,
            attempts=5 if self._test_origin else 6,
            interval_sec=0.12 if self._test_origin else 0.35,
        )

        # Channel 1: Silent background Vue submission when #chat-input sits inside a Vue composer.
        _, probe = client.evaluate(_VUE_SILENT_PREPARE_JS, [expected], timeout_ms=4000)
        if isinstance(probe, dict) and probe.get("ready") is True:
            if normalize(str(probe.get("readback", ""))) == normalize(expected):
                self._poll_sleep(0.02 if self._test_origin else 0.25)
                set_acted()
                _, invoked = client.evaluate(_VUE_SILENT_SUBMIT_JS, timeout_ms=4000)
                if isinstance(invoked, dict) and invoked.get("invoked") is True:
                    return
                _, refreshed = client.evaluate(_FIND_TEXT_INPUT_JS, [False], timeout_ms=4000)
                if isinstance(refreshed, dict) and refreshed.get("found"):
                    field = refreshed

        # Channel 2: Native CDP trusted input fallback (click -> SelectAll + Backspace -> insert_text -> click send).
        fx = float(field["x"])
        fy = float(field["y"])
        client.click_at(fx, fy)
        client.press_key("SelectAll")
        client.press_key("Backspace")
        client.insert_text(expected)
        self._poll_sleep(0.02 if self._test_origin else 0.3)

        _, readback = client.evaluate(_READ_TEXT_INPUT_JS, [False], timeout_ms=4000)
        actual = str(readback.get("value", "")) if isinstance(readback, dict) else ""
        if normalize(actual) != normalize(expected):
            raise BeforeActionFailure("MESSAGE_READBACK_MISMATCH")

        _, button = client.evaluate(_FIND_SEND_BUTTON_JS, [False], timeout_ms=4000)
        if not isinstance(button, dict) or not button.get("found") or not button.get("enabled"):
            client.click_at(fx, fy)
            client.press_key("Space")
            client.press_key("Backspace")
            self._poll_sleep(0.05)
            _, button = client.evaluate(_FIND_SEND_BUTTON_JS, [False], timeout_ms=4000)

        if not isinstance(button, dict) or not button.get("found") or not button.get("enabled"):
            raise BeforeActionFailure("SEND_BUTTON_DISABLED")

        set_acted()
        client.click_at(float(button["x"]), float(button["y"]))

    def _chat_list_matches(
        self,
        client: Any,
        snapshot: dict[str, Any],
        expected: str,
        *,
        kind: str,
        target_id: str | None = None,
    ) -> bool:
        try:
            _, rows = client.evaluate(_CHAT_LIST_TEXTS_JS, [CHAT_LIST_ROWS], timeout_ms=4000, target_id=target_id)
        except (BossCdpDisconnectedError, BossCdpTimeoutError):
            raise
        except Exception:
            return False
        if not isinstance(rows, list) or not rows:
            return False
        company = normalize(str(snapshot["company"]))
        msg_token = normalize(_strip_status_badges(expected)) if kind == "text" else normalize("图片")
        alt_token = normalize(expected) if kind == "image" else ""
        for row in rows:
            if isinstance(row, dict):
                if row.get("loading") or row.get("failed"):
                    continue
                raw_text = str(row.get("text") or "")
                raw_company = str(row.get("company") or "")
            else:
                raw_text = str(row)
                raw_company = ""
            if "[发送中]" in raw_text or "发送中" in raw_text:
                continue
            norm_company = normalize(raw_company)
            norm_row = normalize(_strip_status_badges(raw_text))
            if company not in norm_row and company not in norm_company:
                continue
            if kind == "text" and msg_token and msg_token in norm_row:
                return True
            if kind == "image" and (msg_token in norm_row or (alt_token and alt_token in norm_row)):
                return True
        return False

    def _verify_in_chat_list(
        self,
        client: Any,
        snapshot: dict[str, Any],
        expected: str,
        *,
        kind: str,
    ) -> bool:
        if self._chat_list_matches(client, snapshot, expected, kind=kind):
            return True
        if not self._test_origin and "/web/geek/chat" not in (client.current_url or ""):
            prev_target = client.active_target_id
            verify_tid = client.open_tab()
            try:
                client.navigate("https://www.zhipin.com/web/geek/chat", timeout_ms=25000, target_id=verify_tid)
                for _ in range(6):
                    self._poll_sleep(0.3)
                    self._safety(client, uncertain=True)
                    if self._chat_list_matches(client, snapshot, expected, kind=kind, target_id=verify_tid):
                        return True
            finally:
                try:
                    client.close_target(verify_tid)
                except Exception:
                    pass
                if prev_target:
                    try:
                        client.switch_target(prev_target)
                    except Exception:
                        pass
        return False

    def _confirm_delivery(
        self,
        client: Any,
        before_target_ids: set[str],
        snapshot: dict[str, Any],
        expected: str,
        *,
        kind: str,
        baseline: int,
        follow_popups: bool = False,
    ) -> None:
        poll_schedule = (0.15,) * 12 if self._test_origin else (0.5,) * 20
        dwell = self._image_recheck_delay if kind == "image" else self._recheck_delay
        for delay_sec in poll_schedule:
            self._poll_sleep(delay_sec)
            if follow_popups:
                popup = self._find_new_chat_popup(client, before_target_ids, client.active_target_id)
                if popup is not None:
                    client.adopt_tab(str(popup["targetId"]), own=True, close_previous_owned=False)
            self._safety(client, uncertain=True)
            state = self._delivery_state(client, expected, kind=kind, baseline=baseline)
            if state == "failed":
                raise UnknownOutcome("SEND_REJECTED_AFTER_CLICK")
            if state == "delivered":
                self._wait_seconds(dwell)
                self._safety(client, uncertain=True)
                recheck_state = self._delivery_state(client, expected, kind=kind, baseline=baseline)
                if recheck_state == "delivered":
                    return
                if recheck_state == "failed":
                    raise UnknownOutcome("SEND_REJECTED_AFTER_CLICK")
                if self._verify_in_chat_list(client, snapshot, expected, kind=kind):
                    return
                raise UnknownOutcome("SEND_NOT_STABLE")
        if self._verify_in_chat_list(client, snapshot, expected, kind=kind):
            return
        raise UnknownOutcome("SEND_CONFIRMATION_UNKNOWN")

    def _send_via_popup_dialog(
        self,
        client: Any,
        before_target_ids: set[str],
        snapshot: dict[str, Any],
        expected: str,
        set_acted: Callable[[], None],
    ) -> None:
        _, field = client.evaluate(_FIND_TEXT_INPUT_JS, [True], timeout_ms=4000)
        if not isinstance(field, dict) or not field.get("found"):
            raise BeforeActionFailure("MESSAGE_INPUT_MISSING")
        client.click_at(float(field["x"]), float(field["y"]))
        client.press_key("SelectAll")
        client.press_key("Backspace")
        client.insert_text(expected)

        _, readback = client.evaluate(_READ_TEXT_INPUT_JS, [True], timeout_ms=4000)
        actual = str(readback.get("value", "")) if isinstance(readback, dict) else ""
        if normalize(actual) != normalize(expected):
            raise BeforeActionFailure("MESSAGE_READBACK_MISMATCH")

        _, button = client.evaluate(_FIND_SEND_BUTTON_JS, [True], timeout_ms=4000)
        if not isinstance(button, dict) or not button.get("found") or not button.get("enabled"):
            raise BeforeActionFailure("SEND_BUTTON_DISABLED")

        set_acted()
        client.click_at(float(button["x"]), float(button["y"]))
        self._confirm_delivery(
            client,
            before_target_ids,
            snapshot,
            expected,
            kind="text",
            baseline=0,
            follow_popups=True,
        )

    def open_session(self, snapshot: dict[str, Any]) -> BossChatSession:
        return BossChatSession(self, snapshot)

    def perform(self, snapshot: dict[str, Any], kind: str, content: str | Path) -> dict[str, Any]:
        with self.open_session(snapshot) as session:
            return session.perform(kind, content)
