"""Read-only BOSS Zhipin chat list scanners driven by Node 24 native WebSocket CDP."""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

from backend.db import connect
from backend.sending.boss_connector import SAFETY, validate_loopback_cdp
from backend.sending.connector import BeforeActionFailure, normalize
from backend.sending.native_boss_cdp import (
    NODE_ENV_ERROR_CODES,
    BossCdpDisconnectedError,
    BossCdpError,
    BossCdpTimeoutError,
    BossCdpUnreachableError,
    NativeBossCdpClient,
)
from backend.sending.repository import _effective_status


CHAT_ROW_SELECTOR = "li[role='listitem'], .chat-list .chat-item, .user-list li, .geek-item, .friend-content, [data-chat-row]"
DEFAULT_BOSS_CHAT_URL = "https://www.zhipin.com/web/geek/chat"

_SAFETY_MESSAGES = {
    "captcha": "检测到 BOSS 直聘安全验证或滑块验证码，已自动暂停后台监测，请人工确认后再试。",
    "login_required": "检测到 BOSS 直聘登录失效或需要重新登录，已自动暂停后台监测，请登录后再试。",
    "rate_limit": "检测到 BOSS 直聘操作频繁或上限提示，已自动暂停后台监测，请稍后再试。",
    "account_abnormal": "检测到 BOSS 直聘账号异常或受限提示，已自动暂停后台监测，请人工核查账号状态。",
}

_NODE_ENV_MESSAGES = {
    "NODE_ENVIRONMENT_INVALID": "未检测到可用的 Node.js 22+ 运行环境，请安装 Node.js 22 或更高版本后重试。",
    "NODE_VERSION_UNSUPPORTED": "当前本机 Node.js 版本过低（需 22 及以上并支持原生 WebSocket），请升级 Node.js 22+ 后重试。",
    "NODE_HASH_MISMATCH": "项目内置 Node.js 完整性校验未通过，已安全阻断执行。",
    "NODE_MANIFEST_INVALID": "项目环境清单中的 Node.js 配置异常，已安全阻断执行。",
}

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
  const excluded = 'li[role="listitem"], .chat-list .chat-item, .user-list li, .geek-item, .friend-content, [data-chat-row], .last-msg, .last-message, .chat-msg, .msg-text, .message-content, .chat-message, .text-message, .message-card, .message, .chat-record .message-item, .chat-conversation .message-item';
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

_ROW_COUNT_JS = "(selector) => document.querySelectorAll(selector).length"

_CHAT_EXTRACT_JS = r"""(selector) => {
  const nodes = Array.from(document.querySelectorAll(selector));
  const nodeSet = new Set(nodes);
  const topNodes = nodes.filter(row => {
    let parent = row.parentElement;
    while (parent) {
      if (nodeSet.has(parent)) return false;
      parent = parent.parentElement;
    }
    return true;
  });
  const parseNonNegInt = v => {
    if (typeof v === 'number' && Number.isFinite(v)) {
      return v >= 0 ? Math.trunc(v) : 0;
    }
    if (typeof v === 'string') {
      const m = v.trim().match(/\d+/);
      if (m) return Math.max(0, Number.parseInt(m[0], 10));
    }
    return 0;
  };
  const cleanId = v => {
    if (typeof v === 'string') return v.trim();
    if (typeof v === 'number' && Number.isFinite(v)) return String(v);
    return '';
  };
  const extractJobIdFromHref = href => {
    const m = String(href || '').match(/\/job_detail\/([^/?#]+?)(?:\.html)?(?:[?#]|$)/i);
    return m ? m[1].trim() : '';
  };
  const isVisibleEl = el => {
    if (!el || el.nodeType !== 1) return false;
    for (let node = el; node; node = node.parentElement) {
      const style = getComputedStyle(node);
      if (
        node.hidden ||
        node.getAttribute('aria-hidden') === 'true' ||
        style.display === 'none' ||
        style.visibility === 'hidden' ||
        style.visibility === 'collapse' ||
        Number(style.opacity) === 0
      ) {
        return false;
      }
    }
    return el.getClientRects().length > 0;
  };
  const jobIdKeys = ['encryptJobId', 'encrypt_job_id', 'jobId', 'jid'];
  const bossIdKeys = ['encryptBossId', 'encrypt_boss_id', 'bossId', 'encryptUid', 'uid'];
  const scanVueIds = root => {
    let foundJobId = '';
    let foundBossId = '';
    if (!root || typeof root !== 'object') return { foundJobId, foundBossId };
    const visited = new WeakSet();
    const queue = [{ obj: root, depth: 0 }];
    let visits = 0;
    const maxVisits = 40;
    const maxDepth = 3;
    while (queue.length > 0 && visits < maxVisits && (!foundJobId || !foundBossId)) {
      const { obj, depth } = queue.shift();
      if (!obj || typeof obj !== 'object' || visited.has(obj)) continue;
      visited.add(obj);
      visits += 1;
      for (const key of jobIdKeys) {
        if (foundJobId) break;
        try {
          const val = cleanId(obj[key]);
          if (val) foundJobId = val;
        } catch {}
      }
      for (const key of bossIdKeys) {
        if (foundBossId) break;
        try {
          const val = cleanId(obj[key]);
          if (val) foundBossId = val;
        } catch {}
      }
      if (depth >= maxDepth || (foundJobId && foundBossId)) continue;
      const priorityNested = ['item', 'data', 'chat', 'source', 'friend', 'boss', 'job', 'jobInfo', 'bossInfo', '$props', '_props'];
      const keys = new Set(priorityNested);
      try {
        for (const k of Object.keys(obj)) {
          if (k.startsWith('$') || k.startsWith('_') || k === 'parent' || k === '$parent' || k === '$root' || k === '$el') continue;
          keys.add(k);
        }
      } catch {}
      for (const k of keys) {
        if (visits + queue.length >= maxVisits * 2) break;
        try {
          const child = obj[k];
          if (child && typeof child === 'object' && !Array.isArray(child) && !(child instanceof Node) && !visited.has(child)) {
            queue.push({ obj: child, depth: depth + 1 });
          }
        } catch {}
      }
    }
    return { foundJobId, foundBossId };
  };
  const excludedBadgeSel = '.status-badge, .own-status, .read-status, .msg-status, .message-status, [data-own-badge]';
  const unreadDotSel = '.unread-count, .badge-count, .notice-badge, [class*="unread-num"], [class*="unread"], .figure .badge, .badge';
  const numericBadgeSel = '[class*="badge"]';

  return topNodes.map(row => {
    const safeText = el => (el ? (el.innerText || el.textContent || '').trim() : '');
    const pickText = selectors => {
      for (const sel of selectors) {
        const el = row.querySelector(sel);
        const t = safeText(el);
        if (t) return t;
      }
      return '';
    };
    const firstDefined = (...vals) => {
      for (const v of vals) {
        if (v !== undefined && v !== null && v !== '') return v;
      }
      return undefined;
    };

    let vueRoot = null;
    try {
      vueRoot = row.__vue__ || row.__vueParentComponent?.proxy || null;
    } catch {
      vueRoot = null;
    }
    const vueItem = vueRoot && typeof vueRoot === 'object'
      ? (vueRoot.item || vueRoot.data || vueRoot.chat || vueRoot)
      : null;

    const nameBoxSpans = Array.from(row.querySelectorAll('.name-box span'))
      .map(el => safeText(el))
      .filter(Boolean);
    const nameBoxHr = nameBoxSpans[0] || '';
    const nameBoxCompany = nameBoxSpans[1] || '';

    const hrName = String(firstDefined(
      row.dataset.hrName,
      vueRoot?.name,
      vueRoot?.bossName,
      vueItem?.name,
      vueItem?.bossName,
      pickText(['.name-text', '.name', '.boss-name', '.geek-name', '[data-hr-name]']),
      nameBoxHr
    ) ?? '').trim();

    const company = String(firstDefined(
      row.dataset.company,
      vueRoot?.brandName,
      vueRoot?.companyName,
      vueItem?.brandName,
      vueItem?.companyName,
      pickText(['.company', '.company-name', '.brand-name', '[data-company]']),
      nameBoxCompany
    ) ?? '').trim();

    const jobTitle = String(firstDefined(
      row.dataset.jobTitle,
      row.dataset.title,
      vueRoot?.jobName,
      vueRoot?.positionName,
      vueItem?.jobName,
      vueItem?.positionName,
      pickText(['.job-title', '.position-name', '.job-name', '[data-job-title]'])
    ) ?? '').trim();

    const latestMessage = String(firstDefined(
      row.dataset.latestMessage,
      vueRoot?.lastMsg,
      vueRoot?.lastMessage,
      vueRoot?.latestMessage,
      vueItem?.lastMsg,
      vueItem?.lastMessage,
      vueItem?.latestMessage,
      pickText(['.last-msg-text', '.last-msg', '.msg-text', '.last-message', '.chat-msg', '[data-latest-message]'])
    ) ?? '').trim();

    const timeText = String(firstDefined(
      row.dataset.time,
      vueRoot?.timeText,
      vueRoot?.lastTime,
      vueItem?.timeText,
      vueItem?.lastTime,
      pickText(['.time', '.time-text', '.chat-time'])
    ) ?? '').trim();

    // Never short-circuit DOM unread detection when vueRoot?.unreadCount === 0
    const vueUnread = Math.max(
      parseNonNegInt(vueRoot?.unreadCount),
      parseNonNegInt(vueRoot?.unread),
      parseNonNegInt(vueRoot?.unreadMsgCount),
      parseNonNegInt(vueRoot?.newMsgCount),
      parseNonNegInt(vueItem?.unreadCount),
      parseNonNegInt(vueItem?.unread),
      parseNonNegInt(vueItem?.unreadMsgCount),
      parseNonNegInt(vueItem?.newMsgCount),
    );
    const dataUnread = Math.max(
      parseNonNegInt(row.dataset.unreadCount),
      parseNonNegInt(row.dataset.unread),
    );
    let domUnread = 0;
    let domHasDot = false;
    const seenUnreadEls = new Set();
    const inspectUnreadEl = (el, allowPureDot) => {
      if (!el || seenUnreadEls.has(el)) return;
      seenUnreadEls.add(el);
      if (el.matches(excludedBadgeSel) || el.closest(excludedBadgeSel)) return;
      if (!isVisibleEl(el)) return;
      const t = safeText(el);
      if (/^0+$/.test(t)) return;
      const m = t.match(/\d+/);
      if (m) {
        const n = Number.parseInt(m[0], 10);
        if (n > 0) {
          domUnread = Math.max(domUnread, n);
          if (t.includes('+')) domHasDot = true;
        }
        return;
      }
      if (allowPureDot && (t === '' || t.includes('+'))) {
        domHasDot = true;
      }
    };
    for (const el of row.querySelectorAll(unreadDotSel)) {
      inspectUnreadEl(el, true);
    }
    for (const el of row.querySelectorAll(numericBadgeSel)) {
      inspectUnreadEl(el, false);
    }
    const unreadCount = Math.max(vueUnread, dataUnread, domUnread, domHasDot ? 1 : 0);
    const hasUnread = unreadCount > 0 || domHasDot;

    const vueLastIsSelf = firstDefined(
      vueRoot?.lastIsSelf,
      vueRoot?.isSelf,
      vueItem?.lastIsSelf,
      vueItem?.isSelf
    );
    let lastIsSelf = false;
    if (typeof vueLastIsSelf === 'boolean') {
      lastIsSelf = vueLastIsSelf;
    } else {
      lastIsSelf = (
        row.dataset.lastIsSelf === 'true' ||
        row.dataset.isSelf === 'true' ||
        row.classList.contains('last-is-self') ||
        row.classList.contains('is-self') ||
        Boolean(row.querySelector('[data-last-is-self="true"], .last-is-self'))
      );
    }

    const statusText = pickText([
      '.message-status',
      '.msg-status',
      '.status-badge',
      '.own-status',
      '.read-status',
      '[data-own-badge]',
    ]);
    const ownPrefixRe = /^(?:\[\s*(?:送达|已读|未读|发送中|发送成功)\s*\]|(?:送达|已读|未读|发送中|发送成功)(?:\s|$))/;
    const hasLoadingSpinner = Boolean(
      row.matches('.status-loading, [class*="loading"], [class*="spinner"]') ||
      row.querySelector('.status-loading, [class*="loading"], [class*="spinner"]')
    );
    const hasOwnStatusBadge = (
      row.dataset.ownStatusBadge === 'true' ||
      Boolean(row.querySelector('.message-status.status-read, .message-status.status-delivery, .status-read, .status-delivery, .status-badge.own, .own-status, .msg-status, .read-status, [data-own-badge]')) ||
      hasLoadingSpinner ||
      /^(?:\[\s*)?(?:已读|未读|送达|发送中|发送成功)(?:\s*\])?$/.test(statusText) ||
      ownPrefixRe.test(latestMessage)
    );

    const jobDetailLink = row.querySelector('a[href*="/job_detail/"]');
    const vueIds = scanVueIds(vueRoot);
    const encryptJobId = String(firstDefined(
      cleanId(row.dataset.encryptJobId),
      cleanId(row.dataset.jobId),
      cleanId(row.dataset.jid),
      extractJobIdFromHref(jobDetailLink?.getAttribute('href')),
      extractJobIdFromHref(row.getAttribute('href')),
      vueIds.foundJobId
    ) ?? '').trim();
    const encryptBossId = String(firstDefined(
      cleanId(row.dataset.encryptBossId),
      cleanId(row.dataset.bossId),
      vueIds.foundBossId
    ) ?? '').trim();

    const rawHref = String(firstDefined(
      row.getAttribute('href'),
      row.dataset.chatUrl,
      row.dataset.href,
      row.querySelector('a[href]')?.getAttribute('href'),
      vueRoot?.chatUrl,
      vueItem?.chatUrl
    ) ?? '').trim();

    return {
      hr_name: hrName,
      company,
      job_title: jobTitle,
      latest_message: latestMessage,
      has_own_status_badge: Boolean(hasOwnStatusBadge),
      last_is_self: Boolean(lastIsSelf),
      unread_count: unreadCount,
      has_unread: Boolean(hasUnread),
      encrypt_job_id: encryptJobId,
      encrypt_boss_id: encryptBossId,
      time_text: timeText,
      raw_href: rawHref,
    };
  });
}"""

_VUE_CHAT_LIST_EXTRACT_JS = r"""() => {
  const firstDefined = (...vals) => {
    for (const v of vals) {
      if (v !== undefined && v !== null && v !== '') return v;
    }
    return undefined;
  };
  const parseNonNegInt = v => {
    if (typeof v === 'number' && Number.isFinite(v)) {
      return v >= 0 ? Math.trunc(v) : 0;
    }
    if (typeof v === 'string') {
      const m = v.trim().match(/\d+/);
      if (m) return Math.max(0, Number.parseInt(m[0], 10));
    }
    return 0;
  };
  const cleanId = v => {
    if (typeof v === 'string') return v.trim();
    if (typeof v === 'number' && Number.isFinite(v)) return String(v);
    return '';
  };
  const listProps = ['list$', 'friendList', 'chatList', 'userList', 'geekList', 'sessionList', 'list'];
  const hosts = document.querySelectorAll('.user-list, .chat-list, .chat-user, .chat-wrap, .main-wrap, #wrap, #app, [data-vue-chat-list]');
  const seenHosts = new Set();
  const extractFromArray = arr => {
    const out = [];
    for (const raw of arr) {
      if (!raw || typeof raw !== 'object') continue;
      const item = raw.item || raw.data || raw.chat || raw;
      if (!item || typeof item !== 'object') continue;
      const company = String(firstDefined(item.brandName, item.companyName, item.company, raw.brandName, raw.companyName) ?? '').trim();
      const jobTitle = String(firstDefined(item.jobName, item.positionName, item.jobTitle, raw.jobName, raw.positionName) ?? '').trim();
      const latestMessage = String(firstDefined(item.lastMsg, item.lastMessage, item.latestMessage, raw.lastMsg, raw.lastMessage) ?? '').trim();
      const hrName = String(firstDefined(item.name, item.bossName, item.hrName, raw.name, raw.bossName) ?? '').trim();
      const encryptJobId = cleanId(firstDefined(
        item.encryptJobId, item.encrypt_job_id, item.jobId, item.jid,
        item.jobInfo?.encryptJobId, item.jobInfo?.jobId,
        raw.encryptJobId, raw.encrypt_job_id, raw.jobId, raw.jid
      ));
      const encryptBossId = cleanId(firstDefined(
        item.encryptBossId, item.encrypt_boss_id, item.bossId, item.encryptUid, item.uid,
        item.bossInfo?.encryptBossId, item.bossInfo?.bossId,
        raw.encryptBossId, raw.encrypt_boss_id, raw.bossId, raw.encryptUid, raw.uid
      ));
      if (!company && !latestMessage && !hrName && !encryptJobId && !encryptBossId) continue;
      const unreadCount = Math.max(
        parseNonNegInt(item.unreadCount),
        parseNonNegInt(item.unread),
        parseNonNegInt(item.unreadMsgCount),
        parseNonNegInt(item.newMsgCount),
        parseNonNegInt(raw.unreadCount),
        parseNonNegInt(raw.unread),
        parseNonNegInt(raw.unreadMsgCount),
        parseNonNegInt(raw.newMsgCount),
      );
      const hasUnread = unreadCount > 0 || Boolean(item.hasUnread || raw.hasUnread);
      const lastIsSelf = Boolean(firstDefined(item.lastIsSelf, item.isSelf, raw.lastIsSelf, raw.isSelf, false));
      const statusText = String(firstDefined(item.lastMsgStatusText, item.statusText, raw.lastMsgStatusText, raw.statusText) ?? '').trim();
      const statusClassMeta = String(firstDefined(
        item.statusClass, item.msgStatusClass, item.messageStatusClass, item.lastMsgStatusClass,
        item.lastMsgStatus, raw.statusClass, raw.lastMsgStatus
      ) ?? '').trim();
      const ownPrefixRe = /^(?:\[\s*(?:送达|已读|未读|发送中|发送成功)\s*\]|(?:送达|已读|未读|发送中|发送成功)(?:\s|$))/;
      const hasOwnStatusBadge = Boolean(
        item.hasOwnStatusBadge ||
        raw.hasOwnStatusBadge ||
        /(?:status-read|status-delivery)/i.test(statusClassMeta) ||
        /^(?:\[\s*)?(?:已读|未读|送达|发送中|发送成功)(?:\s*\])?$/.test(statusText) ||
        ownPrefixRe.test(latestMessage)
      );
      out.push({
        hr_name: hrName,
        company,
        job_title: jobTitle,
        latest_message: latestMessage,
        has_own_status_badge: hasOwnStatusBadge,
        last_is_self: lastIsSelf,
        unread_count: unreadCount,
        has_unread: hasUnread,
        encrypt_job_id: encryptJobId,
        encrypt_boss_id: encryptBossId,
        time_text: String(firstDefined(item.timeText, item.lastTime, raw.timeText, raw.lastTime) ?? '').trim(),
        raw_href: String(firstDefined(item.chatUrl, item.href, raw.chatUrl, raw.href) ?? '').trim(),
      });
    }
    return out;
  };
  for (const host of hosts) {
    if (seenHosts.has(host)) continue;
    seenHosts.add(host);
    const vmCandidates = [];
    try {
      if (host.__vue__ && typeof host.__vue__ === 'object') vmCandidates.push(host.__vue__);
    } catch {}
    try {
      const comp = host.__vueParentComponent;
      if (comp && typeof comp === 'object') {
        if (comp.proxy && typeof comp.proxy === 'object') vmCandidates.push(comp.proxy);
        if (comp.setupState && typeof comp.setupState === 'object') vmCandidates.push(comp.setupState);
      }
    } catch {}
    for (const vm of vmCandidates) {
      for (const prop of listProps) {
        let arr = null;
        try {
          arr = vm[prop];
        } catch {
          arr = null;
        }
        if (Array.isArray(arr) && arr.length > 0) {
          const extracted = extractFromArray(arr);
          if (extracted.length > 0) return extracted;
        }
      }
    }
  }
  return [];
}"""


def _parse_nonneg_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _coerce_raw_row(item: dict[str, Any]) -> dict[str, Any]:
    unread_count = _parse_nonneg_int(item.get("unread_count"))
    has_unread = bool(item.get("has_unread")) or unread_count > 0
    if has_unread and unread_count == 0:
        unread_count = 1
    return {
        "hr_name": str(item.get("hr_name") or "").strip(),
        "company": str(item.get("company") or "").strip(),
        "job_title": str(item.get("job_title") or "").strip(),
        "latest_message": str(item.get("latest_message") or "").strip(),
        "has_own_status_badge": bool(item.get("has_own_status_badge")),
        "last_is_self": bool(item.get("last_is_self")),
        "unread_count": unread_count,
        "has_unread": has_unread,
        "encrypt_job_id": str(item.get("encrypt_job_id") or "").strip(),
        "encrypt_boss_id": str(item.get("encrypt_boss_id") or "").strip(),
        "time_text": str(item.get("time_text") or "").strip(),
        "raw_href": str(item.get("raw_href") or "").strip(),
        "chat_url": str(item.get("chat_url") or "").strip(),
    }


def _row_is_empty(row: dict[str, Any]) -> bool:
    return not (
        row["hr_name"]
        or row["company"]
        or row["job_title"]
        or row["latest_message"]
        or row["encrypt_job_id"]
        or row["encrypt_boss_id"]
        or row["unread_count"] > 0
        or row["has_unread"]
    )


def _rows_conflict_on_ids(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a["encrypt_job_id"] and b["encrypt_job_id"] and a["encrypt_job_id"] != b["encrypt_job_id"]:
        return True
    if a["encrypt_boss_id"] and b["encrypt_boss_id"] and a["encrypt_boss_id"] != b["encrypt_boss_id"]:
        return True
    return False


def _find_merge_target_index(merged: list[dict[str, Any]], incoming: dict[str, Any]) -> int | None:
    in_job = incoming["encrypt_job_id"]
    in_boss = incoming["encrypt_boss_id"]
    in_company = normalize(incoming["company"])
    in_hr = normalize(incoming["hr_name"])
    in_title = normalize(incoming["job_title"])

    # 1. Exact encrypt_job_id match
    if in_job:
        for idx, cur in enumerate(merged):
            if cur["encrypt_job_id"] == in_job:
                return idx

    # 2. Exact encrypt_boss_id match (without conflicting job_id / job_title)
    if in_boss:
        for idx, cur in enumerate(merged):
            if cur["encrypt_boss_id"] != in_boss:
                continue
            if cur["encrypt_job_id"] and in_job and cur["encrypt_job_id"] != in_job:
                continue
            cur_title = normalize(cur["job_title"])
            if cur_title and in_title and cur_title != in_title:
                continue
            return idx

    # 3. (company, hr_name, job_title) match — skip when both company and hr_name are empty
    if not in_company and not in_hr:
        return None

    for idx, cur in enumerate(merged):
        if _rows_conflict_on_ids(cur, incoming):
            continue
        if (
            normalize(cur["company"]) == in_company
            and normalize(cur["hr_name"]) == in_hr
            and normalize(cur["job_title"]) == in_title
        ):
            return idx

    # Complement match when DOM omits job_title (or Vue omits job_title) for the same (company, hr_name)
    if in_company and in_hr:
        for idx, cur in enumerate(merged):
            if _rows_conflict_on_ids(cur, incoming):
                continue
            cur_title = normalize(cur["job_title"])
            if (
                normalize(cur["company"]) == in_company
                and normalize(cur["hr_name"]) == in_hr
                and (not cur_title or not in_title)
            ):
                return idx

    return None


def _merge_row_pair(base: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for field in (
        "hr_name",
        "company",
        "job_title",
        "latest_message",
        "encrypt_job_id",
        "encrypt_boss_id",
        "time_text",
        "raw_href",
        "chat_url",
    ):
        if not merged[field] and incoming[field]:
            merged[field] = incoming[field]
    merged["unread_count"] = max(merged["unread_count"], incoming["unread_count"])
    merged["has_unread"] = bool(merged["has_unread"] or incoming["has_unread"] or merged["unread_count"] > 0)
    if merged["has_unread"] and merged["unread_count"] == 0:
        merged["unread_count"] = 1
    merged["has_own_status_badge"] = bool(merged["has_own_status_badge"] or incoming["has_own_status_badge"])
    merged["last_is_self"] = bool(merged["last_is_self"] or incoming["last_is_self"])
    return merged


def _merge_scanned_rows(
    dom_rows: list[dict[str, Any]],
    vue_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge visible DOM rows with full Vue session list rows to break virtual-scroll truncation."""
    merged: list[dict[str, Any]] = []
    for raw in dom_rows or []:
        if not isinstance(raw, dict):
            continue
        row = _coerce_raw_row(raw)
        if _row_is_empty(row):
            continue
        merged.append(row)

    for raw in vue_rows or []:
        if not isinstance(raw, dict):
            continue
        row = _coerce_raw_row(raw)
        if _row_is_empty(row):
            continue
        target_idx = _find_merge_target_index(merged, row)
        if target_idx is None:
            merged.append(row)
        else:
            merged[target_idx] = _merge_row_pair(merged[target_idx], row)
    return merged


class ChatScanSafetyStop(RuntimeError):
    """Raised when BOSS chat page shows a security/login/rate-limit/account risk signal."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class ChatScanError(RuntimeError):
    """Raised when chat scanning cannot complete due to mode, config, or CDP failures."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class DisabledChatScanner:
    """Scanner used when runtime mode is disabled."""

    def scan(self) -> list[dict[str, Any]]:
        raise ChatScanError("MONITOR_MODE_DISABLED", "当前运行模式已禁用，无法扫描 BOSS 聊天界面。")


class FixtureChatScanner:
    """Offline synthetic scanner returning HR replies for active awaiting_reply/communicating jobs."""

    def __init__(self, db_path: Path):
        self.db_path = db_path

    def scan(self) -> list[dict[str, Any]]:
        if not self.db_path.is_file():
            return []
        rows: list[dict[str, Any]] = []
        with closing(connect(self.db_path)) as cx:
            job_rows = cx.execute(
                "SELECT id, title, company, normalized_url FROM jobs "
                "WHERE platform='boss' AND availability='active' ORDER BY id ASC"
            ).fetchall()
            for row in job_rows:
                job_id = int(row["id"])
                status, _ = _effective_status(cx, job_id)
                if status not in {"awaiting_reply", "communicating"}:
                    continue
                title = str(row["title"] or "")
                rows.append(
                    {
                        "hr_name": "李经理（模拟）",
                        "company": str(row["company"] or ""),
                        "job_title": title,
                        "latest_message": f"您好，我们团队对您的经历很匹配，方便聊聊「{title}」的近期安排吗？",
                        "unread_count": 1,
                        "has_unread": True,
                        "encrypt_job_id": "",
                        "encrypt_boss_id": "",
                        "has_own_status_badge": False,
                        "last_is_self": False,
                        "time_text": "刚刚",
                        "chat_url": DEFAULT_BOSS_CHAT_URL,
                    }
                )
        return rows


class BossChatScanner:
    """Strictly read-only Node 24 native WebSocket CDP scanner for BOSS Zhipin /web/geek/chat."""

    def __init__(
        self,
        cdp_url: str | Callable[[], str],
        *,
        _test_origin: str | None = None,
        max_session_seconds: float = 35.0,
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

    def _is_target_chat_url(self, url: str) -> bool:
        parsed = urlsplit(url or "")
        if self._test_origin:
            origin = urlsplit(self._test_origin)
            return (
                parsed.scheme == origin.scheme
                and parsed.netloc == origin.netloc
                and parsed.path == "/chat.html"
            )
        host = (parsed.hostname or "").lower()
        is_zhipin = host == "zhipin.com" or host.endswith(".zhipin.com")
        return parsed.scheme == "https" and is_zhipin and parsed.path.startswith("/web/geek/chat")

    def _is_target_chat_page(self, target: Any) -> bool:
        if isinstance(target, str):
            return self._is_target_chat_url(target)
        if isinstance(target, dict):
            return self._is_target_chat_url(str(target.get("url") or ""))
        try:
            if hasattr(target, "is_closed") and target.is_closed():
                return False
            url = str(getattr(target, "url", "") or "")
        except Exception:
            return False
        return self._is_target_chat_url(url)

    @staticmethod
    def _extract_vue_rows(client: Any) -> list[dict[str, Any]]:
        try:
            _, rows = client.evaluate(_VUE_CHAT_LIST_EXTRACT_JS, timeout_ms=4000)
            return rows if isinstance(rows, list) else []
        except (BossCdpDisconnectedError, BossCdpTimeoutError):
            raise
        except Exception:
            return []

    @staticmethod
    def _has_meaningful_rows(rows: list[Any]) -> bool:
        return any(
            isinstance(item, dict)
            and bool(
                str(item.get("company") or "").strip()
                or str(item.get("latest_message") or "").strip()
                or str(item.get("hr_name") or "").strip()
            )
            for item in rows
        )

    @staticmethod
    def _check_safety(client: Any) -> None:
        try:
            url, body = client.evaluate(_BODY_TEXT_JS, timeout_ms=4000)
        except (BossCdpDisconnectedError, BossCdpTimeoutError):
            raise
        except Exception:
            return
        page_path = urlsplit(str(url or getattr(client, "current_url", "") or "")).path.lower()
        if page_path == "/web/passport/zp/security.html" or "captcha" in page_path or "verify" in page_path:
            raise ChatScanSafetyStop("captcha", _SAFETY_MESSAGES["captcha"])
        if "login" in page_path or "signin" in page_path:
            raise ChatScanSafetyStop("login_required", _SAFETY_MESSAGES["login_required"])
        if isinstance(body, dict):
            signal = str(body.get("signal") or "").strip()
            if signal in _SAFETY_MESSAGES:
                raise ChatScanSafetyStop(signal, _SAFETY_MESSAGES[signal])
            text = str(body.get("text") or "")
            for code in ("login_required", "rate_limit", "account_abnormal"):
                if any(marker in text for marker in SAFETY[code]):
                    raise ChatScanSafetyStop(code, _SAFETY_MESSAGES[code])
            return
        text = str(body or "")
        for code, markers in SAFETY.items():
            if any(marker in text for marker in markers):
                raise ChatScanSafetyStop(code, _SAFETY_MESSAGES[code])

    def _normalize_chat_url(self, page_url: str, raw_href: str) -> str:
        if not self._test_origin:
            return DEFAULT_BOSS_CHAT_URL
        cleaned = (raw_href or "").strip()
        if not cleaned or cleaned.lower().startswith(("javascript:", "data:")):
            return DEFAULT_BOSS_CHAT_URL
        candidate = urljoin(page_url, cleaned)
        parsed = urlsplit(candidate)
        if parsed.scheme in {"http", "https"} and parsed.hostname:
            return candidate
        return DEFAULT_BOSS_CHAT_URL

    def scan(self) -> list[dict[str, Any]]:
        """Attach to local Chrome via native WebSocket CDP, reuse existing chat tab read-only or open 1 background tab."""
        raw_cdp = (self.cdp_url or "").strip()
        try:
            resolved = validate_loopback_cdp(raw_cdp)
        except BeforeActionFailure as exc:
            raise ChatScanError(
                "INVALID_CDP_URL",
                "请输入本机回环 Chrome 调试地址（例如 http://127.0.0.1:9223）。",
            ) from exc

        target_url = f"{self._test_origin}/chat.html" if self._test_origin else DEFAULT_BOSS_CHAT_URL
        goto_timeout = 15000 if self._test_origin else 25000
        poll_sec = 0.15 if self._test_origin else 0.3

        try:
            with self._create_client(resolved) as client:
                targets = client.list_targets()
                existing_chat = next(
                    (item for item in targets if isinstance(item, dict) and self._is_target_chat_page(item)),
                    None,
                )

                if existing_chat is not None:
                    # Strictly read-only in-place reuse: never navigate, reload, focus, or close.
                    client.attach_readonly(str(existing_chat["targetId"]))
                    wait_budget = 1.5 if self._test_origin else 3.0
                else:
                    client.open_tab()
                    client.navigate(target_url, timeout_ms=goto_timeout)
                    wait_budget = 3.0 if self._test_origin else 20.0

                found_rows = False
                deadline = time.monotonic() + wait_budget
                while True:
                    self._check_safety(client)
                    _, row_count = client.evaluate(_ROW_COUNT_JS, [CHAT_ROW_SELECTOR], timeout_ms=4000)
                    if (isinstance(row_count, (int, float)) and row_count > 0) or self._extract_vue_rows(client):
                        found_rows = True
                        break
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(poll_sec)

                if existing_chat is None and found_rows:
                    settle_sec = 0.1 if self._test_origin else 1.5
                    time.sleep(settle_sec)
                    self._check_safety(client)

                self._check_safety(client)
                current_url, dom_rows = client.evaluate(_CHAT_EXTRACT_JS, [CHAT_ROW_SELECTOR], timeout_ms=5000)
                if not isinstance(dom_rows, list):
                    dom_rows = []
                vue_rows = self._extract_vue_rows(client)
                raw_rows = _merge_scanned_rows(dom_rows, vue_rows)

                effective_url = str(current_url or client.current_url or target_url)
                normalized_rows: list[dict[str, Any]] = []
                for item in raw_rows:
                    if not isinstance(item, dict):
                        continue
                    raw_href = str(item.get("raw_href") or item.get("chat_url") or "")
                    unread_count = _parse_nonneg_int(item.get("unread_count"))
                    has_unread = bool(item.get("has_unread")) or unread_count > 0
                    if has_unread and unread_count == 0:
                        unread_count = 1
                    normalized_rows.append(
                        {
                            "hr_name": str(item.get("hr_name") or "").strip(),
                            "company": str(item.get("company") or "").strip(),
                            "job_title": str(item.get("job_title") or "").strip(),
                            "latest_message": str(item.get("latest_message") or "").strip(),
                            "has_own_status_badge": bool(item.get("has_own_status_badge")),
                            "last_is_self": bool(item.get("last_is_self")),
                            "unread_count": unread_count,
                            "has_unread": has_unread,
                            "encrypt_job_id": str(item.get("encrypt_job_id") or "").strip(),
                            "encrypt_boss_id": str(item.get("encrypt_boss_id") or "").strip(),
                            "time_text": str(item.get("time_text") or "").strip(),
                            "chat_url": self._normalize_chat_url(effective_url, raw_href),
                        }
                    )
                return normalized_rows
        except (ChatScanSafetyStop, ChatScanError):
            raise
        except BossCdpUnreachableError as exc:
            raise ChatScanError(
                "CHROME_CDP_UNREACHABLE",
                "无法连接本地 Chrome 调试口，请确认已用调试端口启动专用 Chrome 并登录 BOSS 直聘。",
            ) from exc
        except BossCdpDisconnectedError as exc:
            raise ChatScanError(
                "CHROME_CDP_DISCONNECTED",
                "扫描过程中与本地 Chrome 调试口断开连接，请确认浏览器正常运行后重试。",
            ) from exc
        except BossCdpTimeoutError as exc:
            raise ChatScanError(
                "CHAT_SCAN_FAILED",
                "扫描 BOSS 聊天页面超时，请确认浏览器状态后重试。",
            ) from exc
        except BossCdpError as exc:
            if exc.code in NODE_ENV_ERROR_CODES:
                raise ChatScanError(exc.code, _NODE_ENV_MESSAGES[exc.code]) from exc
            raise ChatScanError("CHAT_SCAN_FAILED", "扫描 BOSS 聊天页面失败，请稍后重试。") from exc
        except ValueError as exc:
            code = str(exc)
            if code in NODE_ENV_ERROR_CODES:
                raise ChatScanError(code, _NODE_ENV_MESSAGES[code]) from exc
            raise ChatScanError("CHAT_SCAN_FAILED", "扫描 BOSS 聊天页面失败，请稍后重试。") from exc
        except Exception as exc:
            raise ChatScanError("CHAT_SCAN_FAILED", "扫描 BOSS 聊天页面失败，请稍后重试。") from exc
