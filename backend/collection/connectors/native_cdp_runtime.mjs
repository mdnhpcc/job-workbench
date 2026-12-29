// A single owned collection tab. No browser framework or user browser lifecycle.
import http from 'node:http';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

export const MAX_MESSAGE = 2 * 1024 * 1024;
export const WS_HANDSHAKE_TIMEOUT_MS = 5000;
export const EVALUATE_MAX_TIMEOUT_MS = 30000;
export const ATTACH_RETRY_ATTEMPTS = 3;
export const ATTACH_RETRY_DELAY_MS = 250;
const JS_ERROR_TYPES = new Set([
  'Error', 'AggregateError', 'EvalError', 'RangeError', 'ReferenceError',
  'SuppressedError', 'SyntaxError', 'TypeError', 'URIError',
]);
export class NativeError extends Error {
  constructor(code) { super(code); this.code = code; }
}
const fail = code => { throw new NativeError(code); };
const frameIdentity = value => typeof value === 'string' && /^[A-Za-z0-9_-]{1,128}$/.test(value) ? value : 'unknown';
export function safeAddress(raw) {
  try { const u=new URL(raw); return (u.origin+u.pathname).slice(0,384); } catch { return 'invalid'; }
}
function safetyPath(raw) {
  let u;try { u=new URL(raw); } catch { return ''; }
  if (u.origin==='https://www.zhipin.com' && !u.username && !u.password && u.pathname==='/web/passport/zp/security.html') return 'captcha';
  if (/captcha|verify/i.test(u.pathname)) return 'captcha';
  if (/login|signin/i.test(u.pathname)) return 'login_required';
  return '';
}
export function liepinSafetyPath(raw) {
  let u; try { u = new URL(raw); } catch { return ''; }
  if (/(?:^|\/)(?:verify|captcha|security)(?:\/|\.|$)/i.test(u.pathname)) return 'captcha';
  if (/(?:^|\/)(?:login|signin|passport)(?:\/|\.|$)/i.test(u.pathname)) return 'login_required';
  return '';
}
export function job51SafetyPath(raw) {
  let u; try { u = new URL(raw); } catch { return ''; }
  if (/(?:^|\.)(?:waf|verify)\./i.test(u.hostname)) return 'captcha';
  if (/(?:^|\/)(?:verify|captcha|security|waf|slider)(?:\/|\.|$)/i.test(u.pathname)) return 'captcha';
  if (/^(?:login|passport)\.51job\.com$/i.test(u.hostname)) return 'login_required';
  if (/(?:^|\/)(?:login|signin|passport)(?:\/|\.|$)/i.test(u.pathname)) return 'login_required';
  return '';
}
export function isJob51AllowedDocument(raw, origin = 'https://we.51job.com') {
  let u; try { u = new URL(raw); } catch { return false; }
  if (u.username || u.password) return false;
  if (job51SafetyPath(raw)) return false;
  const isHostSearch = /^\/pc\/search(?:\/.*)?$/.test(u.pathname);
  if (origin === 'https://we.51job.com') {
    return u.protocol === 'https:' && !u.port && u.hostname === 'we.51job.com' && isHostSearch;
  }
  return u.origin === origin && isHostSearch;
}
export function zhilianSafetyPath(raw) {
  let u; try { u = new URL(raw); } catch { return ''; }
  if (/(?:^|\.)(?:waf|verify|captcha)\./i.test(u.hostname)) return 'captcha';
  if (/(?:^|\/)(?:verify|captcha|security|waf|slider)(?:\/|\.|$)/i.test(u.pathname)) return 'captcha';
  if (/^(?:passport|login)\./i.test(u.hostname)) return 'login_required';
  if (/(?:^|\/)(?:passport|login|signin)(?:\/|\.|$)/i.test(u.pathname)) return 'login_required';
  return '';
}
export function isZhilianAllowedDocument(raw, origin = 'https://www.zhaopin.com') {
  let u; try { u = new URL(raw); } catch { return false; }
  if (u.username || u.password) return false;
  if (zhilianSafetyPath(raw)) return false;
  const isSouSearch = /^\/sou(?:\/.*)?$/i.test(u.pathname);
  const isJobsSearch = /^\/jobs(?:\/.*)?$/i.test(u.pathname);
  const isDetail = /^\/(?:jobdetail|job|position|detail)\/[A-Za-z0-9_-]{2,128}(?:\.html?)?\/?$/i.test(u.pathname);
  const isJobsHostDetail = /^\/[A-Za-z0-9_-]{4,128}\.html?\/?$/i.test(u.pathname);
  if (origin === 'https://www.zhaopin.com') {
    if (u.protocol !== 'https:' || u.port) return false;
    if (['www.zhaopin.com', 'zhaopin.com'].includes(u.hostname)) return isSouSearch || isJobsSearch || isDetail;
    if (u.hostname === 'sou.zhaopin.com') return isSouSearch;
    if (u.hostname === 'jobs.zhaopin.com') return isDetail || isJobsHostDetail;
    return false;
  }
  return u.origin === origin && (isSouSearch || isJobsSearch || isDetail);
}
export function isZhilianAllowedDetailUrl(raw, expectedJobId, origin = 'https://www.zhaopin.com') {
  const id = String(expectedJobId || '').trim();
  if (!/^[A-Za-z0-9_-]{2,128}$/.test(id)) return false;
  let u; try { u = new URL(raw); } catch { return false; }
  if (u.username || u.password) return false;
  if (zhilianSafetyPath(raw)) return false;
  const escaped = id.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const detailRe = new RegExp(`^/(?:(?:jobdetail|job|position|detail)/)?${escaped}(?:\\.html?)?/?$`, 'i');
  if (!detailRe.test(u.pathname)) return false;
  if (origin === 'https://www.zhaopin.com') {
    return u.protocol === 'https:' && !u.port && ['www.zhaopin.com', 'jobs.zhaopin.com', 'zhaopin.com'].includes(u.hostname);
  }
  return u.origin === origin;
}
export function selectAllKeyDescriptor(platform = process.platform) {
  const isDarwin = platform === 'darwin';
  return {
    key: 'a',
    code: 'KeyA',
    windowsVirtualKeyCode: 65,
    nativeVirtualKeyCode: 65,
    modifiers: isDarwin ? 4 : 2,
    commands: ['selectAll'],
  };
}
export function buildControlledInputScript(inputSelector, value, buttonSelector = '') {
  const selJson = JSON.stringify(String(inputSelector || ''));
  const valJson = JSON.stringify(String(value ?? ''));
  const btnJson = JSON.stringify(String(buttonSelector || ''));
  return `() => {
    const isVisible = el => {
      try {
        if (!el || el.nodeType !== 1) return false;
        const s = getComputedStyle(el);
        if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity) === 0) return false;
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
      } catch { return false; }
    };
    const pick = sel => {
      if (!sel) return null;
      const all = Array.from(document.querySelectorAll(sel));
      return all.find(isVisible) || all[0] || null;
    };
    const input = pick(${selJson});
    if (!input) return { ok: false, reason: 'input_not_found', input_value: '', clicked: false };
    try { input.scrollIntoView({ block: 'center' }); } catch {}
    input.focus();
    if (typeof input.select === 'function') { try { input.select(); } catch {} }
    const targetVal = ${valJson};
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement?.prototype || {}, 'value')?.set;
    if (setter) {
      setter.call(input, '');
      setter.call(input, targetVal);
    } else {
      input.value = '';
      input.value = targetVal;
    }
    try {
      input.dispatchEvent(new InputEvent('input', { bubbles: true, cancelable: true, data: targetVal, inputType: 'insertText' }));
    } catch {
      input.dispatchEvent(new Event('input', { bubbles: true }));
    }
    input.dispatchEvent(new Event('change', { bubbles: true }));
    const actualVal = String(input.value || '');
    const btnSel = ${btnJson};
    if (!btnSel) return { ok: true, reason: '', input_value: actualVal, clicked: false };
    const btn = pick(btnSel);
    if (!btn) return { ok: false, reason: 'button_not_found', input_value: actualVal, clicked: false };
    try { btn.scrollIntoView({ block: 'center' }); } catch {}
    btn.click();
    return { ok: true, reason: '', input_value: actualVal, clicked: true };
  }`;
}
export function isDebugPortUrl(raw, debugPort) {
  if (!debugPort) return false;
  let u; try { u = new URL(raw); } catch { return false; }
  return u.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(u.hostname) && String(u.port) === String(debugPort);
}
export function isLiepinAllowedDocument(raw, origin = 'https://www.liepin.com') {
  let u; try { u = new URL(raw); } catch { return false; }
  if (u.username || u.password) return false;
  if (liepinSafetyPath(raw)) return false;
  const isJob = /^\/(?:job|a)\/[1-9][0-9]*\.shtml$/.test(u.pathname);
  const isSearch = /^\/zhaopin(?:\/.*)?$/.test(u.pathname);
  if (origin === 'https://www.liepin.com') {
    if (u.protocol !== 'https:' || u.port) return false;
    if (u.hostname === 'www.liepin.com') return isSearch || isJob;
    if (u.hostname === 'wow.liepin.com') return isJob;
    return false;
  }
  return u.origin === origin && (isSearch || isJob);
}
export function isLiepinAllowedDetailUrl(raw, expectedJobId, origin = 'https://www.liepin.com') {
  if (!/^[1-9][0-9]*$/.test(String(expectedJobId || ''))) return false;
  let u; try { u = new URL(raw); } catch { return false; }
  if (u.username || u.password) return false;
  if (liepinSafetyPath(raw)) return false;
  if (u.pathname !== `/job/${expectedJobId}.shtml` && u.pathname !== `/a/${expectedJobId}.shtml`) return false;
  if (origin === 'https://www.liepin.com') {
    return u.protocol === 'https:' && !u.port && ['www.liepin.com', 'wow.liepin.com'].includes(u.hostname);
  }
  return u.origin === origin;
}
export function sanitizeLiepinPath(raw, origin = 'https://www.liepin.com') {
  let u; try { u = new URL(raw); } catch { return '/[redacted]'; }
  const p = u.pathname || '/';
  const hostAllowed = origin === 'https://www.liepin.com'
    ? (u.protocol === 'https:' && !u.port && ['www.liepin.com', 'wow.liepin.com'].includes(u.hostname))
    : (u.origin === origin);
  if (hostAllowed && (/^\/zhaopin\/?$/.test(p) || /^\/(?:job|a)\/[1-9][0-9]*\.shtml$/.test(p))) return p;
  const safetyMatch = p.match(/(?:^|\/)(verify|captcha|security|login|signin|passport)(?:\/(.*))?$/i);
  if (safetyMatch) {
    const seg = safetyMatch[1].toLowerCase();
    return safetyMatch[2] ? `/${seg}/[redacted]` : `/${seg}`;
  }
  return '/[redacted]';
}
export function buildLiepinNavigationDiagnostic({ targetKind = 'list', targetJobId = '', navigationStartedAt = '', finalUrl = '', stopBranch = 'page_outside_allowlist', origin = 'https://www.liepin.com' } = {}) {
  let finalHostname = 'invalid';
  try {
    const u = new URL(finalUrl);
    finalHostname = (u.hostname || (u.protocol === 'about:' ? 'about' : 'invalid')).toLowerCase().slice(0, 128);
  } catch {}
  return {
    target_kind: targetKind === 'detail' ? 'detail' : 'list',
    target_job_id: targetKind === 'detail' ? String(targetJobId || '') : '',
    navigation_started_at: navigationStartedAt || new Date().toISOString(),
    final_hostname: finalHostname,
    final_path: sanitizeLiepinPath(finalUrl, origin),
    stop_branch: String(stopBranch || 'page_outside_allowlist'),
  };
}
export function isReusableListUrl(raw, origin = 'https://www.zhipin.com') {
  let u; try { u = new URL(raw); } catch { return false; }
  if (u.origin !== origin || u.username || u.password) return false;
  if (safetyPath(raw)) return false;
  return ['/web/geek/job', '/web/geek/jobs'].includes(u.pathname);
}
function protocolClass(msg) {
  const text = String(msg.error?.message || '').toLowerCase();
  if (/execution context.*destroy/.test(text)) return 'context_destroyed';
  if (/cannot find context/.test(text)) return 'context_missing';
  if (/inspected target navigated or closed/.test(text)) return 'inspected_navigated_or_closed';
  if (/no target with given id|target.*not found/.test(text)) return 'target_missing';
  if (/session.*closed|no session/.test(text)) return 'session_closed';
  if (/target.*closed/.test(text)) return 'target_closed';
  return 'other';
}
export function endpoint(raw) {
  let u; try { u = new URL(raw); } catch { fail('LOOPBACK_CDP_REQUIRED'); }
  if (u.protocol !== 'http:' || !['127.0.0.1', 'localhost'].includes(u.hostname) || !u.port || u.username || u.password || !['', '/'].includes(u.pathname) || u.search || u.hash) fail('LOOPBACK_CDP_REQUIRED');
  return u;
}
export function wsAddress(raw, base) {
  let u; try { u = new URL(raw); } catch { fail('INVALID_WS_ADDRESS'); }
  if (u.protocol !== 'ws:' || !['127.0.0.1', 'localhost'].includes(u.hostname) || u.port !== base.port || u.username || u.password || u.search || u.hash || !/^\/devtools\/browser\/[A-Za-z0-9-]+$/.test(u.pathname)) fail('INVALID_WS_ADDRESS');
  return u.href;
}
export function allowed(raw, type, method = 'GET', origin = 'https://www.zhipin.com', siteProfile = 'boss', debugPort = null) {
  let u; try { u = new URL(raw); } catch { return false; }
  if (u.username || u.password) return false;
  type = String(type || '').toLowerCase();
  if (siteProfile === 'liepin') {
    if (debugPort && isDebugPortUrl(raw, debugPort)) return false;
    if (type === 'document') return ['GET', 'HEAD'].includes(method) && isLiepinAllowedDocument(raw, origin);
    return true;
  }
  if (siteProfile === '51job') {
    if (debugPort && isDebugPortUrl(raw, debugPort)) return false;
    if (type === 'document') return ['GET', 'HEAD'].includes(method) && isJob51AllowedDocument(raw, origin);
    return true;
  }
  if (siteProfile === 'zhilian') {
    if (debugPort && isDebugPortUrl(raw, debugPort)) return false;
    if (type === 'document') return ['GET', 'HEAD'].includes(method) && isZhilianAllowedDocument(raw, origin);
    return true;
  }
  if (origin === 'https://www.zhipin.com') {
    if (method === 'POST') return u.origin === origin && u.pathname === '/wapi/zpgeek/search/joblist.json' && ['xhr', 'fetch'].includes(type);
    if (['static.zhipin.com', 'img.bosszhipin.com'].includes(u.hostname)) return u.protocol === 'https:' && !u.port && ['GET', 'HEAD'].includes(method) && ['script', 'stylesheet', 'font', 'image'].includes(type);
  }
  if (!['GET', 'HEAD'].includes(method) || u.origin !== origin) return false;
  return type !== 'document' || ['/web/geek/job', '/web/geek/jobs'].includes(u.pathname) || /^\/job_detail\/[A-Za-z0-9_-]+\.html$/.test(u.pathname);
}
export function protocolResult(msg, method = '') {
  if (msg.error) {
    if (method === 'Runtime.evaluate' && protocolClass(msg) === 'inspected_navigated_or_closed') fail('CONTEXT_NAVIGATION_CANDIDATE');
    const s = String(msg.error.message || '').toLowerCase();
    fail(/execution context.*destroy|cannot find context/.test(s) ? 'CONTEXT_DESTROYED' : /target.*closed|session.*closed|no session/.test(s) ? 'TARGET_CLOSED' : 'CDP_PROTOCOL_ERROR');
  }
  if (!msg.result || typeof msg.result !== 'object') fail('CDP_PROTOCOL_ERROR');
  return msg.result;
}
export function evaluated(result) {
  const details = result.exceptionDetails;
  if (details) {
    const type = details.exception?.className;
    const diagnostic = {type: JS_ERROR_TYPES.has(type) ? type : 'unknown'};
    if (Number.isSafeInteger(details.lineNumber) && details.lineNumber >= 0) diagnostic.line = details.lineNumber;
    if (Number.isSafeInteger(details.columnNumber) && details.columnNumber >= 0) diagnostic.column = details.columnNumber;
    const error = new NativeError('RUNTIME_EXCEPTION');
    error.runtime_exception = diagnostic;
    throw error;
  }
  return result.result?.value;
}
function version(base) {
  return new Promise((resolve, reject) => {
    let timer;
    const finish = (error, value) => { clearTimeout(timer); error ? reject(error) : resolve(value); };
    const req = http.get(new URL('/json/version', base), {timeout:3000, agent:false}, res => {
      if (res.statusCode !== 200) { res.resume(); finish(new NativeError('CDP_ENDPOINT_STATUS')); return; }
      let size = 0; const chunks = [];
      res.on('data', b => { size += b.length; if (size > 65536) { req.destroy(); finish(new NativeError('CDP_ENDPOINT_SIZE')); } else chunks.push(b); });
      res.on('end', () => { try { finish(null,JSON.parse(Buffer.concat(chunks).toString('utf8'))); } catch { finish(new NativeError('CDP_ENDPOINT_JSON')); } });
      res.on('error', () => finish(new NativeError('CDP_ENDPOINT_ERROR')));
    });
    timer = setTimeout(() => { req.destroy(); finish(new NativeError('CDP_ENDPOINT_TIMEOUT')); },3000);
    req.on('timeout', () => { req.destroy(); finish(new NativeError('CDP_ENDPOINT_TIMEOUT')); });
    req.on('error', () => finish(new NativeError('CDP_ENDPOINT_ERROR')));
  });
}
export class NativeCDP {
  constructor(notify = () => {}) {
    this.notify = notify; this.pending = new Map(); this.serial = 0;
    this.target = null; this.session = null; this.ws = null; this.closing = false; this.fatal = null; this.navigated = false;
    this.creation = 'not_started'; this.creationEnd = 0; this.closePromise = null;
    this.diagnosticCount = 0;
    this.mainFrame = null; this.phase = 'init'; this.firstSignal = null; this.detailRedirectHome = false; this.detailErrorPage = false;
    this.loadingFrames = new Set(); this.networkPending = new Set(); this.fetchPaused = new Set();
    this.siteProfile = 'boss'; this.debugPort = null;
    this.detailTarget = null; this.detailSession = null; this.detailMainFrame = null; this.detailNavigated = false;
    this.detailCreation = 'not_started'; this.detailCreationEnd = 0; this.detailTabCreations = 0;
    this.previousDetailUrl = ''; this.detailNavCommitted = false; this.detailNavLoaderId = '';
    this.lastDetailCommittedUrl = ''; this.lastDetailFrameLoaderId = '';
    this.listNavigationStartedAt = ''; this.listNavigationDeadline = 0;
    this.detailNavigationStartedAt = ''; this.detailNavigationDeadline = 0;
    this.expectedDetailJobId = ''; this.lastNavigationDiagnostic = null;
    this._nextCreateRole = 'list';
  }
  _ownedTarget(targetId) {
    return Boolean(targetId && ((this.target && targetId === this.target) || (this.detailTarget && targetId === this.detailTarget)));
  }
  _ownedSession(sessionId) {
    return Boolean(sessionId && ((this.session && sessionId === this.session) || (this.detailSession && sessionId === this.detailSession)));
  }
  _emitLiepinDiagnostic({ targetKind, targetJobId, navigationStartedAt, finalUrl, stopBranch }) {
    const diag = buildLiepinNavigationDiagnostic({
      targetKind,
      targetJobId,
      navigationStartedAt,
      finalUrl,
      stopBranch,
      origin: this.origin,
    });
    this.lastNavigationDiagnostic = diag;
    this.notify({ event: 'diagnostic', source: 'navigation_diagnostic', navigation_diagnostic: diag });
    return diag;
  }
  _liepinFetchPatterns() {
    if (!this.debugPort) return [];
    return [
      { urlPattern: `http://127.0.0.1:${this.debugPort}/*`, requestStage: 'Request' },
      { urlPattern: `http://localhost:${this.debugPort}/*`, requestStage: 'Request' },
    ];
  }
  isDetailHomeRedirect(raw) {
    if (this.phase !== 'detail') return false;
    let u; try { u = new URL(raw); } catch { return false; }
    return u.origin === this.origin && !u.username && !u.password && ['/', '/index.html'].includes(u.pathname);
  }
  isBlockedRedirectErrorUrl(raw) {
    return this.detailErrorPage && (raw === 'chrome-error://chromewebdata/' || raw.startsWith('data:text/html,chromewebdata'));
  }
  diagnostic(source, fields = {}) {
    if (this.diagnosticCount++ >= 128) return;
    this.notify({event:'diagnostic', source, closing:this.closing, ...fields});
  }
  freeze(code, source = 'business', evidence = {}) {
    if (!this.fatal && source !== 'cleanup_begin') {
      this.firstSignal = {code, occurred_at:new Date().toISOString(), phase:this.phase,
        evidence_category:evidence.evidence_category || 'transport',
        frame_kind:evidence.frame_kind || 'unknown', frame_id:frameIdentity(evidence.frame_id),
        parent_frame_id:frameIdentity(evidence.parent_frame_id), url:safeAddress(evidence.url)};
      // Separate from the diagnostic cap so the first terminal evidence survives.
      this.notify({event:'diagnostic',source:'first_signal',...this.firstSignal});
    }
    this.diagnostic('freeze', {code, origin:source, pending:[...this.pending].map(([id,p]) => ({id,method:p.method}))});
    this.fatal ||= new NativeError(code);
    for (const [id, p] of this.pending) {
      // A late create response is the only way to learn this owned target ID.
      if (p.method === 'Target.createTarget') { p.reject(this.fatal); continue; }
      // A late business/policy event must not reject the precise owned cleanup.
      // This is a separate static race guard; it was not the R3 observed cause.
      if (p.cleanup) continue;
      clearTimeout(p.timer); p.reject(this.fatal); this.pending.delete(id);
    }
  }
  request(method, params = {}, sessionId = null, cleanup = false, timeout = 3000) {
    if (sessionId && !this._ownedSession(sessionId)) return Promise.reject(new NativeError('SESSION_OWNERSHIP'));
    if (['Target.attachToTarget', 'Target.closeTarget', 'Target.getTargetInfo'].includes(method) && !this._ownedTarget(params.targetId)) return Promise.reject(new NativeError('TARGET_OWNERSHIP'));
    if (!cleanup && (this.fatal || this.closing)) return Promise.reject(this.fatal || new NativeError('COLLECTION_STOPPED'));
    if (!this.ws || this.ws.readyState !== 1) return Promise.reject(new NativeError('CDP_DISCONNECTED'));
    return new Promise((resolve, reject) => {
      const id = ++this.serial;
      if (['Page.stopLoading','Target.closeTarget','Target.getTargetInfo'].includes(method)) this.diagnostic('cleanup_request', {id,method});
      const creating = method === 'Target.createTarget';
      const createRole = creating ? this._nextCreateRole : null;
      if (creating) {
        this._nextCreateRole = 'list';
        if (createRole === 'detail') { this.detailCreation = 'pending'; this.detailCreationEnd = Date.now() + 5000; }
        else { this.creation = 'pending'; this.creationEnd = Date.now() + 5000; }
      }
      const maxTimeout = (method === 'Page.navigate' || method === 'Runtime.evaluate') ? EVALUATE_MAX_TIMEOUT_MS : 6000;
      const timer = setTimeout(() => {
        if (!creating) this.pending.delete(id);
        reject(new NativeError('CDP_TIMEOUT'));
      }, Math.max(1, Math.min(maxTimeout, timeout)));
      const preciseCleanup = cleanup && ['Page.stopLoading','Fetch.disable','Target.detachFromTarget','Target.closeTarget','Target.getTargetInfo'].includes(method);
      this.pending.set(id, {resolve, reject, timer, method, cleanup:preciseCleanup, role:createRole});
      try { this.ws.send(JSON.stringify({id, method, params, ...(sessionId ? {sessionId} : {})})); }
      catch { clearTimeout(timer); this.pending.delete(id); reject(new NativeError('CDP_DISCONNECTED')); }
    });
  }
  liepinListNavigation(raw, frame = {}) {
    if (this.closing) return;
    if (raw === 'about:blank' && (!this.navigated || Date.now() < this.listNavigationDeadline)) return;
    const signal = liepinSafetyPath(raw);
    const evidence = { evidence_category: 'main_frame_navigation', frame_kind: 'main', frame_id: frame.id || this.mainFrame, parent_frame_id: frame.parentId, url: raw };
    if (signal) {
      this._emitLiepinDiagnostic({ targetKind: 'list', targetJobId: '', navigationStartedAt: this.listNavigationStartedAt, finalUrl: raw, stopBranch: signal });
      this.freeze('SAFETY:' + signal, 'navigation', evidence);
      return;
    }
    if (!isLiepinAllowedDocument(raw, this.origin)) {
      this._emitLiepinDiagnostic({ targetKind: 'list', targetJobId: '', navigationStartedAt: this.listNavigationStartedAt, finalUrl: raw, stopBranch: 'page_outside_allowlist' });
      this.freeze('UNAUTHORIZED_NAVIGATION', 'navigation', evidence);
    }
  }
  liepinDetailNavigation(raw, frame = {}) {
    if (this.closing) return;
    if (raw === 'about:blank' && (!this.detailNavigated || Date.now() < this.detailNavigationDeadline)) return;
    const signal = liepinSafetyPath(raw);
    if (signal === 'captcha') {
      const evidence = { evidence_category: 'main_frame_navigation', frame_kind: 'main', frame_id: frame.id || this.detailMainFrame, parent_frame_id: frame.parentId, url: raw };
      this._emitLiepinDiagnostic({ targetKind: 'detail', targetJobId: this.expectedDetailJobId, navigationStartedAt: this.detailNavigationStartedAt, finalUrl: raw, stopBranch: 'captcha' });
      this.freeze('SAFETY:captcha', 'navigation', evidence);
    }
  }
  job51Navigation(raw, frame = {}) {
    if (this.closing) return;
    if (raw === 'about:blank' && (!this.navigated || Date.now() < this.listNavigationDeadline)) return;
    const signal = job51SafetyPath(raw);
    const evidence = { evidence_category: 'main_frame_navigation', frame_kind: 'main', frame_id: frame.id || this.mainFrame, parent_frame_id: frame.parentId, url: raw };
    if (signal) {
      this.freeze('SAFETY:' + signal, 'navigation', evidence);
      return;
    }
    if (!isJob51AllowedDocument(raw, this.origin)) {
      this.freeze('UNAUTHORIZED_NAVIGATION', 'navigation', evidence);
    }
  }
  zhilianListNavigation(raw, frame = {}) {
    if (this.closing) return;
    if (raw === 'about:blank' && (!this.navigated || Date.now() < this.listNavigationDeadline)) return;
    const signal = zhilianSafetyPath(raw);
    const evidence = { evidence_category: 'main_frame_navigation', frame_kind: 'main', frame_id: frame.id || this.mainFrame, parent_frame_id: frame.parentId, url: raw };
    if (signal) {
      this.freeze('SAFETY:' + signal, 'navigation', evidence);
      return;
    }
    if (!isZhilianAllowedDocument(raw, this.origin)) {
      this.freeze('UNAUTHORIZED_NAVIGATION', 'navigation', evidence);
    }
  }
  zhilianDetailNavigation(raw, frame = {}) {
    if (this.closing) return;
    if (raw === 'about:blank' && (!this.detailNavigated || Date.now() < this.detailNavigationDeadline)) return;
    const signal = zhilianSafetyPath(raw);
    if (signal) {
      const evidence = { evidence_category: 'main_frame_navigation', frame_kind: 'main', frame_id: frame.id || this.detailMainFrame, parent_frame_id: frame.parentId, url: raw };
      this.freeze('SAFETY:' + signal, 'navigation', evidence);
    }
  }
  navigation(raw, frame = {}) {
    if (this.closing) return;
    if (this.siteProfile === 'liepin') { this.liepinListNavigation(raw, frame); return; }
    if (this.siteProfile === '51job') { this.job51Navigation(raw, frame); return; }
    if (this.siteProfile === 'zhilian') { this.zhilianListNavigation(raw, frame); return; }
    if (raw === 'about:blank' && !this.navigated) return;
    if (this.isBlockedRedirectErrorUrl(raw)) return;
    let u; try { u = new URL(raw); } catch { this.freeze('UNAUTHORIZED_NAVIGATION'); return; }
    const signal=safetyPath(raw);
    const evidence={evidence_category:'main_frame_navigation',frame_kind:'main',frame_id:frame.id || this.mainFrame,parent_frame_id:frame.parentId,url:raw};
    if (signal) this.freeze('SAFETY:'+signal,'navigation',evidence);
    else if (this.isDetailHomeRedirect(raw)) { this.detailRedirectHome = true; this.detailErrorPage = true; }
    else if (!allowed(raw, 'document', 'GET', this.origin)) this.freeze('UNAUTHORIZED_NAVIGATION','navigation',evidence);
    else { this.detailErrorPage = false; }
  }
  documentRequest(raw, frameId) {
    if (this.closing || this.fatal) return;
    if (this.mainFrame && frameId===this.mainFrame) { this.navigation(raw,{id:frameId}); return; }
    const related=safetyPath(raw);
    if (!related && (!this.mainFrame || frameId === this.mainFrame) && this.isDetailHomeRedirect(raw)) {
      this.detailRedirectHome = true;
      this.detailErrorPage = true;
      return;
    }
    this.freeze(related ? 'SAFETY:verification_unconfirmed' : 'UNAUTHORIZED_NAVIGATION','document_request',{
      evidence_category:'blocked_document_request',frame_kind:frameId && this.mainFrame ? 'subframe' : 'unknown',
      frame_id:frameId,url:raw});
  }
  async _attachTargetWithRetry(targetId, { attempts = ATTACH_RETRY_ATTEMPTS, delayMs = ATTACH_RETRY_DELAY_MS } = {}) {
    let lastError;
    for (let attempt = 1; attempt <= attempts; attempt++) {
      if (this.closing) fail('COLLECTION_STOPPED');
      if (this.fatal) throw this.fatal;
      try {
        const attached = await this.request('Target.attachToTarget', { targetId, flatten: true });
        if (typeof attached.sessionId !== 'string' || !attached.sessionId) fail('SESSION_OWNERSHIP');
        return attached.sessionId;
      } catch (err) {
        lastError = err;
        if (this.closing) fail('COLLECTION_STOPPED');
        if (this.fatal) throw this.fatal;
        if (attempt < attempts) {
          this.diagnostic('attach_retry', { target_id: targetId, attempt, code: err?.code || 'NATIVE_RUNTIME_ERROR' });
          await new Promise(r => setTimeout(r, delayMs));
        }
      }
    }
    throw lastError;
  }
  async init(cdp, testOrigin = null, reuseTargetId = null, siteProfile = 'boss', options = {}) {
    if (!['boss', 'liepin', '51job', 'zhilian'].includes(siteProfile)) fail('IPC_PROTOCOL_ERROR');
    this.siteProfile = siteProfile;
    const base = endpoint(cdp);
    this.debugPort = base.port;
    if (testOrigin) endpoint(testOrigin);
    const defaultOrigins = {
      boss: 'https://www.zhipin.com',
      liepin: 'https://www.liepin.com',
      '51job': 'https://we.51job.com',
      zhilian: 'https://www.zhaopin.com',
    };
    this.origin = testOrigin ? new URL(testOrigin).origin : defaultOrigins[siteProfile];
    const background = typeof options?.background === 'boolean' ? options.background : (siteProfile !== '51job');
    const info = await version(base);
    if (this.closing) fail('COLLECTION_STOPPED');
    this.ws = new WebSocket(wsAddress(info.webSocketDebuggerUrl, base));
    this.ws.addEventListener('message', event => {
      if (Buffer.byteLength(String(event.data)) > MAX_MESSAGE) { this.freeze('CDP_MESSAGE_SIZE'); return; }
      let msg; try { msg = JSON.parse(String(event.data)); } catch { this.freeze('CDP_PROTOCOL_ERROR'); return; }
      if (!msg || typeof msg !== 'object' || Array.isArray(msg)) { this.freeze('CDP_PROTOCOL_ERROR'); return; }
      const p = this.pending.get(msg.id);
      if (p) {
        this.pending.delete(msg.id); clearTimeout(p.timer);
        try {
          if (p.method === 'Target.getTargetInfo' && msg.error && /no target with given id|target.*not found/i.test(String(msg.error.message || ''))) fail('TARGET_MISSING');
          const result = protocolResult(msg,p.method);
          if (p.method === 'Target.createTarget') {
            if (typeof result.targetId !== 'string' || !result.targetId) {
              if (p.role === 'detail') this.detailCreation = 'unknown'; else this.creation = 'unknown';
              fail('TARGET_OWNERSHIP');
            }
            if (p.role === 'detail') {
              this.detailTarget = result.targetId; this.detailCreation = 'known'; this.detailTabCreations += 1;
              this.notify({event:'owned_detail', target_id:this.detailTarget});
            } else {
              this.target = result.targetId; this.creation = 'known';
              this.notify({event:'owned', target_id:this.target});
            }
          }
          p.resolve(result);
        } catch(e) {
          this.diagnostic('protocol_error', {id:msg.id,method:p.method,code:e.code || 'NATIVE_RUNTIME_ERROR',protocol_class:protocolClass(msg)});
          if (p.method === 'Target.createTarget') { if (p.role === 'detail') this.detailCreation = 'unknown'; else this.creation = 'unknown'; }
          p.reject(e);
        }
        return;
      }
      if (!this._ownedSession(msg.sessionId)) return;
      const isDetailSession = Boolean(this.detailSession && msg.sessionId === this.detailSession);
      if (msg.method === 'Page.frameStartedLoading') {
        this.loadingFrames.add(msg.params.frameId);
        this.diagnostic('load_state',{phase:'started',loading:this.loadingFrames.size});
      }
      if (msg.method === 'Page.frameStoppedLoading') {
        this.loadingFrames.delete(msg.params.frameId);
        this.diagnostic('load_state',{phase:'stopped',loading:this.loadingFrames.size});
      }
      if (msg.method === 'Network.requestWillBeSent' && this.networkPending.size < 128) this.networkPending.add(msg.params.requestId);
      if (['Network.loadingFinished','Network.loadingFailed'].includes(msg.method)) this.networkPending.delete(msg.params.requestId);
      if (msg.method === 'Page.frameNavigated' && !msg.params?.frame?.parentId) {
        if (isDetailSession) {
          this.detailMainFrame = msg.params?.frame?.id || null;
          const navUrl = String(msg.params?.frame?.url || '');
          const navLoaderId = String(msg.params?.frame?.loaderId || '');
          if (navUrl) this.lastDetailCommittedUrl = navUrl;
          if (navLoaderId) this.lastDetailFrameLoaderId = navLoaderId;
          if (
            (navLoaderId && this.detailNavLoaderId && navLoaderId === this.detailNavLoaderId) ||
            (navUrl && navUrl !== 'about:blank' && (!this.previousDetailUrl || navUrl !== this.previousDetailUrl))
          ) {
            this.detailNavCommitted = true;
          }
          if (this.siteProfile === 'zhilian') {
            this.zhilianDetailNavigation(msg.params?.frame?.url, msg.params?.frame);
          } else {
            this.liepinDetailNavigation(msg.params?.frame?.url, msg.params?.frame);
          }
        } else {
          this.mainFrame = msg.params?.frame?.id || null;
          this.navigation(msg.params?.frame?.url, msg.params?.frame);
        }
      }
      if (msg.method === 'Inspector.detached') {
        this.diagnostic('inspector_detached');
        this.freeze('TARGET_CLOSED','inspector_detached');
      }
      if (msg.method === 'Fetch.requestPaused') {
        const {request, requestId, resourceType, frameId} = msg.params;
        this.fetchPaused.add(requestId);
        if (['liepin', '51job', 'zhilian'].includes(this.siteProfile)) {
          const permit = !this.closing && !this.fatal && !isDebugPortUrl(request.url, this.debugPort);
          const safe = safeAddress(request.url);
          this.notify({event:permit ? 'request' : 'blocked', url:safe, type:resourceType, method:request.method});
          const disposition = permit ? 'Fetch.continueRequest' : 'Fetch.failRequest';
          this.request(disposition, {requestId, ...(permit ? {} : {errorReason:'BlockedByClient'})}, msg.sessionId, true).catch(e => {
            this.diagnostic('fetch_disposition_error', {method:disposition,code:e.code || 'NATIVE_RUNTIME_ERROR'});
            this.freeze('CDP_POLICY_ERROR','fetch_disposition');
          }).finally(() => this.fetchPaused.delete(requestId));
          return;
        }
        // WebSocket handshakes normally bypass Fetch. The explicitly authorized
        // natural page WS is also continued if Chromium reports it here.
        const naturalWS = /^wss?:/.test(request.url) && resourceType === 'WebSocket';
        const permit = !this.closing && !this.fatal && (naturalWS || allowed(request.url, resourceType, request.method, this.origin));
        if (!permit && resourceType === 'Document') this.documentRequest(request.url,frameId);
        // Keep diagnostics finite and omit query strings/userinfo.
        const safe = safeAddress(request.url);
        this.notify({event:permit ? 'request' : 'blocked', url:safe, type:resourceType, method:request.method});
        const disposition = permit ? 'Fetch.continueRequest' : 'Fetch.failRequest';
        this.request(disposition, {requestId, ...(permit ? {} : {errorReason:'BlockedByClient'})}, this.session, true).catch(e => {
          this.diagnostic('fetch_disposition_error', {method:disposition,code:e.code || 'NATIVE_RUNTIME_ERROR'});
          this.freeze('CDP_POLICY_ERROR','fetch_disposition');
        }).finally(() => this.fetchPaused.delete(requestId));
      }
    });
    this.ws.addEventListener('close', () => { if (!this.closing) this.freeze('CDP_DISCONNECTED'); });
    this.ws.addEventListener('error', () => { if (!this.closing) this.freeze('CDP_DISCONNECTED'); });
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new NativeError('CDP_WS_TIMEOUT')), WS_HANDSHAKE_TIMEOUT_MS);
      this.ws.addEventListener('open', () => { clearTimeout(timer); resolve(); }, {once:true});
      this.ws.addEventListener('error', () => { clearTimeout(timer); reject(new NativeError('CDP_DISCONNECTED')); }, {once:true});
    });
    let reused = false;
    let currentUrl = '';
    if (this.siteProfile === 'boss' && typeof reuseTargetId === 'string' && reuseTargetId.trim()) {
      const candidateId = reuseTargetId.trim();
      this.target = candidateId;
      try {
        const targetInfo = (await this.request('Target.getTargetInfo', {targetId: candidateId}, null, false, 1500)).targetInfo;
        if (targetInfo && targetInfo.targetId === candidateId && targetInfo.type === 'page' && isReusableListUrl(targetInfo.url, this.origin)) {
          const attached = await this.request('Target.attachToTarget', {targetId: candidateId, flatten: true}, null, false, 2000);
          if (typeof attached.sessionId === 'string' && attached.sessionId) {
            this.session = attached.sessionId;
            this.creation = 'known';
            this.navigated = true;
            reused = true;
            currentUrl = String(targetInfo.url || '');
            this.notify({event: 'owned', target_id: this.target});
          }
        }
      } catch {
        // Target disappeared or is no longer reusable; fall through to creating a fresh owned tab.
      }
      if (!reused) {
        this.target = null;
        this.session = null;
        this.creation = 'not_started';
        if (this.closing) fail('COLLECTION_STOPPED');
        if (this.fatal) throw this.fatal;
      }
    }
    if (!reused) {
      this._nextCreateRole = 'list';
      const created = await this.request('Target.createTarget', {url:'about:blank', background});
      if (typeof created.targetId !== 'string' || !created.targetId) fail('TARGET_OWNERSHIP');
      this.target = created.targetId;
      if (this.closing) fail('COLLECTION_STOPPED');
      this.session = await this._attachTargetWithRetry(this.target);
    }
    await this.request('Page.enable', {}, this.session);
    if (reused) {
      try {
        const tree = await this.request('Page.getFrameTree', {}, this.session, false, 1500);
        if (typeof tree?.frameTree?.frame?.id === 'string') this.mainFrame = tree.frameTree.frame.id;
      } catch {}
    }
    await this.request('Network.enable', {}, this.session);
    await this.request('Network.setBypassServiceWorker', {bypass:true}, this.session);
    if (['liepin', '51job', 'zhilian'].includes(this.siteProfile)) {
      const patterns = this._liepinFetchPatterns();
      if (patterns.length) await this.request('Fetch.enable', {patterns}, this.session);
    } else {
      await this.request('Fetch.enable', {patterns:[{urlPattern:'*', requestStage:'Request'}]}, this.session);
    }
    return {connected:true, target_id:this.target, reused, ...(currentUrl ? {current_url: currentUrl} : {})};
  }
  async ensureDetailTarget(background = true) {
    if (this.detailTarget && this.detailSession) return { targetId: this.detailTarget, sessionId: this.detailSession, created: false };
    this._nextCreateRole = 'detail';
    const created = await this.request('Target.createTarget', { url: 'about:blank', background: Boolean(background) });
    if (typeof created.targetId !== 'string' || !created.targetId) fail('TARGET_OWNERSHIP');
    this.detailTarget = created.targetId;
    if (this.closing) fail('COLLECTION_STOPPED');
    this.detailSession = await this._attachTargetWithRetry(this.detailTarget);
    await this.request('Page.enable', {}, this.detailSession);
    await this.request('Network.enable', {}, this.detailSession);
    await this.request('Network.setBypassServiceWorker', { bypass: true }, this.detailSession);
    const patterns = this._liepinFetchPatterns();
    if (patterns.length) await this.request('Fetch.enable', { patterns }, this.detailSession);
    return { targetId: this.detailTarget, sessionId: this.detailSession, created: true };
  }
  async closeTargetById(cdp, targetId, testOrigin = null) {
    const base = endpoint(cdp);
    if (testOrigin) endpoint(testOrigin);
    if (typeof targetId !== 'string' || !targetId.trim()) fail('TARGET_OWNERSHIP');
    const info = await version(base);
    this.ws = new WebSocket(wsAddress(info.webSocketDebuggerUrl, base));
    this.ws.addEventListener('message', event => {
      if (Buffer.byteLength(String(event.data)) > MAX_MESSAGE) { this.freeze('CDP_MESSAGE_SIZE'); return; }
      let msg; try { msg = JSON.parse(String(event.data)); } catch { this.freeze('CDP_PROTOCOL_ERROR'); return; }
      if (!msg || typeof msg !== 'object' || Array.isArray(msg)) { this.freeze('CDP_PROTOCOL_ERROR'); return; }
      const p = this.pending.get(msg.id);
      if (!p) return;
      this.pending.delete(msg.id); clearTimeout(p.timer);
      try {
        if (p.method === 'Target.getTargetInfo' && msg.error && /no target with given id|target.*not found/i.test(String(msg.error.message || ''))) fail('TARGET_MISSING');
        p.resolve(protocolResult(msg, p.method));
      } catch(e) { p.reject(e); }
    });
    this.ws.addEventListener('close', () => { if (!this.closing) this.freeze('CDP_DISCONNECTED'); });
    this.ws.addEventListener('error', () => { if (!this.closing) this.freeze('CDP_DISCONNECTED'); });
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new NativeError('CDP_WS_TIMEOUT')), 2000);
      this.ws.addEventListener('open', () => { clearTimeout(timer); resolve(); }, {once:true});
      this.ws.addEventListener('error', () => { clearTimeout(timer); reject(new NativeError('CDP_DISCONNECTED')); }, {once:true});
    });
    this.target = targetId.trim();
    this.creation = 'known';
    const receipt = await this.close(false);
    return {closed: receipt.owned_closed === true, target_id: this.target, state: receipt.state};
  }
  async navigate(url, timeout, options = {}) {
    if (this.siteProfile === 'liepin') {
      if (!allowed(url, 'document', 'GET', this.origin, 'liepin', this.debugPort)) fail('UNAUTHORIZED_NAVIGATION');
      const tab = options.tab === 'detail' ? 'detail' : 'list';
      const nowIso = new Date().toISOString();
      const budgetMs = Number.isFinite(timeout) && timeout > 0 ? timeout : 30000;
      const deadlineMs = Date.now() + budgetMs;
      if (tab === 'detail') {
        await this.ensureDetailTarget(typeof options.background === 'boolean' ? options.background : true);
        this.previousDetailUrl = (this.lastDetailCommittedUrl && this.lastDetailCommittedUrl !== 'about:blank') ? this.lastDetailCommittedUrl : '';
        this.detailNavCommitted = false;
        this.detailNavLoaderId = '';
        this.detailNavigated = true;
        this.detailNavigationStartedAt = nowIso;
        this.detailNavigationDeadline = deadlineMs;
        this.expectedDetailJobId = String(options.expected_job_id || '');
        let result;
        try {
          result = await this.request('Page.navigate', { url }, this.detailSession, false, timeout);
        } catch (err) {
          if (err?.code === 'CDP_TIMEOUT' && !this.fatal && !this.closing) {
            try { await this.request('Page.stopLoading', {}, this.detailSession, true, 500); } catch {}
            fail('DETAIL_TIMEOUT');
          }
          throw err;
        }
        if (result && typeof result.loaderId === 'string' && result.loaderId) {
          this.detailNavLoaderId = result.loaderId;
          if (this.lastDetailFrameLoaderId === result.loaderId) {
            this.detailNavCommitted = true;
          }
        }
        if (this.fatal) throw this.fatal;
        if (result.errorText) fail('NAVIGATION_FAILED');
        return true;
      }
      this.navigated = true;
      this.listNavigationStartedAt = nowIso;
      this.listNavigationDeadline = deadlineMs;
      const result = await this.request('Page.navigate', { url }, this.session, false, timeout);
      if (this.fatal) throw this.fatal;
      if (result.errorText) fail('NAVIGATION_FAILED');
      return true;
    }
    if (this.siteProfile === '51job') {
      if (!allowed(url, 'document', 'GET', this.origin, '51job', this.debugPort)) fail('UNAUTHORIZED_NAVIGATION');
      const budgetMs = Number.isFinite(timeout) && timeout > 0 ? timeout : 30000;
      this.navigated = true;
      this.listNavigationStartedAt = new Date().toISOString();
      this.listNavigationDeadline = Date.now() + budgetMs;
      const result = await this.request('Page.navigate', { url }, this.session, false, timeout);
      if (this.fatal) throw this.fatal;
      if (result.errorText) fail('NAVIGATION_FAILED');
      return true;
    }
    if (this.siteProfile === 'zhilian') {
      if (!allowed(url, 'document', 'GET', this.origin, 'zhilian', this.debugPort)) fail('UNAUTHORIZED_NAVIGATION');
      const tab = options.tab === 'detail' ? 'detail' : 'list';
      const nowIso = new Date().toISOString();
      const budgetMs = Number.isFinite(timeout) && timeout > 0 ? timeout : 30000;
      const deadlineMs = Date.now() + budgetMs;
      if (tab === 'detail') {
        await this.ensureDetailTarget(typeof options.background === 'boolean' ? options.background : true);
        this.previousDetailUrl = (this.lastDetailCommittedUrl && this.lastDetailCommittedUrl !== 'about:blank') ? this.lastDetailCommittedUrl : '';
        this.detailNavCommitted = false;
        this.detailNavLoaderId = '';
        this.detailNavigated = true;
        this.detailNavigationStartedAt = nowIso;
        this.detailNavigationDeadline = deadlineMs;
        this.expectedDetailJobId = String(options.expected_job_id || '');
        let result;
        try {
          result = await this.request('Page.navigate', { url }, this.detailSession, false, timeout);
        } catch (err) {
          if (err?.code === 'CDP_TIMEOUT' && !this.fatal && !this.closing) {
            try { await this.request('Page.stopLoading', {}, this.detailSession, true, 500); } catch {}
            fail('DETAIL_TIMEOUT');
          }
          throw err;
        }
        if (result && typeof result.loaderId === 'string' && result.loaderId) {
          this.detailNavLoaderId = result.loaderId;
          if (this.lastDetailFrameLoaderId === result.loaderId) {
            this.detailNavCommitted = true;
          }
        }
        if (this.fatal) throw this.fatal;
        if (result.errorText) fail('NAVIGATION_FAILED');
        return true;
      }
      this.navigated = true;
      this.listNavigationStartedAt = nowIso;
      this.listNavigationDeadline = deadlineMs;
      const result = await this.request('Page.navigate', { url }, this.session, false, timeout);
      if (this.fatal) throw this.fatal;
      if (result.errorText) fail('NAVIGATION_FAILED');
      return true;
    }
    if (!allowed(url, 'document', 'GET', this.origin)) fail('UNAUTHORIZED_NAVIGATION');
    this.navigated = true;
    this.detailRedirectHome = false;
    this.detailErrorPage = false;
    const result = await this.request('Page.navigate', {url}, this.session, false, timeout);
    if (this.fatal) throw this.fatal;
    if (this.detailRedirectHome) { this.detailRedirectHome = false; this.detailErrorPage = true; fail('DETAIL_REDIRECT_HOME'); }
    if (result.errorText) fail('NAVIGATION_FAILED');
    return true;
  }
  _throwLiepinDetailError(code, finalUrl, stopBranch, expectedJobId) {
    const diag = this._emitLiepinDiagnostic({
      targetKind: 'detail',
      targetJobId: expectedJobId,
      navigationStartedAt: this.detailNavigationStartedAt,
      finalUrl,
      stopBranch,
    });
    const err = new NativeError(code);
    err.navigation_diagnostic = diag;
    throw err;
  }
  async evaluate(script, timeout, options = {}) {
    if (this.siteProfile === 'liepin') {
      return this._evaluateLiepin(script, timeout, options);
    }
    if (this.siteProfile === 'zhilian') {
      return this._evaluateZhilian(script, timeout, options);
    }
    const deadline = Date.now() + (Number.isFinite(timeout) && timeout > 0 ? timeout : 3000);
    const remaining = () => { const value = deadline-Date.now(); if (value <= 0) fail('CDP_TIMEOUT'); return value; };
    const awaitPromise = options.await_promise !== false;
    const expression = awaitPromise
      ? `(async () => ({url: location.href, value: await (${script})()}))()`
      : `(() => ({url: location.href, value: (${script})()}))()`;
    let response;
    try {
      response = await this.request('Runtime.evaluate', {expression, returnByValue:true, awaitPromise}, this.session, false, remaining());
    } catch(e) {
      if (!['CONTEXT_DESTROYED','CONTEXT_NAVIGATION_CANDIDATE'].includes(e.code)) throw e;
      if (this.fatal) throw this.fatal;
      // The measured navigation error arrives while the new document is still
      // loading. Wait within this same request deadline before reading its
      // Page session; this does not replay the evaluated script or navigation.
      while (this.loadingFrames.size) {
        if (this.fatal) throw this.fatal;
        if (this.closing) fail('COLLECTION_STOPPED');
        await new Promise(r => setTimeout(r,Math.min(20,remaining())));
      }
      // The ambiguous CDP wording alone is insufficient: confirm this exact
      // target and the attached Page session before permitting a read retry.
      const target = (await this.request('Target.getTargetInfo',{targetId:this.target},null,false,remaining())).targetInfo;
      if (!target || target.targetId !== this.target || target.type !== 'page') fail('TARGET_OWNERSHIP');
      const frame = (await this.request('Page.getFrameTree',{},this.session,false,remaining())).frameTree?.frame;
      if (!frame || typeof frame.id !== 'string' || typeof frame.url !== 'string') fail('CDP_PROTOCOL_ERROR');
      this.navigation(frame.url);
      if (this.fatal) throw this.fatal;
      if (this.detailRedirectHome) { this.detailRedirectHome = false; fail('DETAIL_REDIRECT_HOME'); }
      this.diagnostic('context_retry_confirmed',{method:'Runtime.evaluate'});
      fail('CONTEXT_DESTROYED'); // Python owns the single read-only retry budget.
    }
    const result = evaluated(response);
    if (!result || typeof result.url !== 'string') fail('CDP_PROTOCOL_ERROR');
    this.navigation(result.url);
    if (this.fatal) throw this.fatal;
    if (this.detailRedirectHome) { this.detailRedirectHome = false; fail('DETAIL_REDIRECT_HOME'); }
    if (['captcha','login_required','rate_limit','account_abnormal','daily_limit'].includes(result.value)) {
      if (options.soft_safety_return === true) return result.value;
      this.freeze('SAFETY:'+result.value,'dom', {evidence_category:result.value==='captcha'?'visible_control':'body_signal',frame_kind:'main',frame_id:this.mainFrame,url:result.url});
      throw this.fatal;
    }
    return result.value;
  }
  async _evaluateLiepin(script, timeout, options = {}) {
    const tab = options.tab === 'detail' ? 'detail' : 'list';
    const sessionId = tab === 'detail' ? this.detailSession : this.session;
    const targetId = tab === 'detail' ? this.detailTarget : this.target;
    if (!sessionId || !targetId) fail('SESSION_OWNERSHIP');
    const navDeadline = tab === 'detail' ? this.detailNavigationDeadline : this.listNavigationDeadline;
    const expectedJobId = String(options.expected_job_id || this.expectedDetailJobId || '');
    const verifyDetail = tab === 'detail' && Boolean(expectedJobId);
    const softSafetyReturn = options.soft_safety_return === true;
    const deadline = Date.now() + (Number.isFinite(timeout) && timeout > 0 ? timeout : 3000);
    const remaining = () => {
      const value = deadline - Date.now();
      if (value <= 0) fail(tab === 'detail' ? 'DETAIL_TIMEOUT' : 'CDP_TIMEOUT');
      return value;
    };
    const tabRequest = async (method, params = {}, sid = sessionId) => {
      try {
        return await this.request(method, params, sid, false, remaining());
      } catch (e) {
        if (e?.code === 'CDP_TIMEOUT' && tab === 'detail' && !this.fatal && !this.closing) {
          try { await this.request('Page.stopLoading', {}, sessionId, true, 500); } catch {}
          fail('DETAIL_TIMEOUT');
        }
        throw e;
      }
    };
    const checkDetailUrl = url => {
      if (url === 'about:blank') {
        if (Date.now() < navDeadline) return 'waiting';
        this._throwLiepinDetailError('DETAIL_TIMEOUT', url, 'detail_about_blank_timeout', expectedJobId);
      }
      if (!this.detailNavCommitted && this.previousDetailUrl) {
        if (url === this.previousDetailUrl && !isLiepinAllowedDetailUrl(url, expectedJobId, this.origin)) {
          if (Date.now() < navDeadline) return 'waiting';
          this._throwLiepinDetailError('DETAIL_TIMEOUT', url, 'detail_nav_timeout', expectedJobId);
        }
        this.detailNavCommitted = true;
      }
      const sig = liepinSafetyPath(url);
      if (sig === 'captcha') {
        this._emitLiepinDiagnostic({ targetKind: 'detail', targetJobId: expectedJobId, navigationStartedAt: this.detailNavigationStartedAt, finalUrl: url, stopBranch: 'captcha' });
        this.freeze('SAFETY:captcha', 'navigation', { evidence_category: 'main_frame_navigation', frame_kind: 'main', frame_id: this.detailMainFrame, url });
        throw this.fatal;
      }
      if (sig === 'login_required') {
        this._throwLiepinDetailError('DETAIL_LOGIN_WALL', url, 'login_required', expectedJobId);
      }
      if (!isLiepinAllowedDetailUrl(url, expectedJobId, this.origin)) {
        this._throwLiepinDetailError('DETAIL_OUTSIDE_ALLOWLIST', url, 'page_outside_allowlist', expectedJobId);
      }
      this.lastDetailCommittedUrl = url;
      return 'ok';
    };

    let frame1 = null;
    if (verifyDetail) {
      const tree1 = await tabRequest('Page.getFrameTree', {}, sessionId);
      frame1 = tree1?.frameTree?.frame;
      if (!frame1 || typeof frame1.id !== 'string' || typeof frame1.url !== 'string') fail('CDP_PROTOCOL_ERROR');
      if (checkDetailUrl(frame1.url) === 'waiting') return 'waiting';
    }

    const expression = `(async () => ({url: location.href, value: await (${script})()}))()`;
    let response;
    try {
      response = await tabRequest('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }, sessionId);
    } catch (e) {
      if (!['CONTEXT_DESTROYED', 'CONTEXT_NAVIGATION_CANDIDATE'].includes(e.code)) throw e;
      if (this.fatal) throw this.fatal;
      while (this.loadingFrames.size) {
        if (this.fatal) throw this.fatal;
        if (this.closing) fail('COLLECTION_STOPPED');
        await new Promise(r => setTimeout(r, Math.min(20, remaining())));
      }
      const target = (await tabRequest('Target.getTargetInfo', { targetId }, null)).targetInfo;
      if (!target || target.targetId !== targetId || target.type !== 'page') fail('TARGET_OWNERSHIP');
      const frame = (await tabRequest('Page.getFrameTree', {}, sessionId)).frameTree?.frame;
      if (!frame || typeof frame.id !== 'string' || typeof frame.url !== 'string') fail('CDP_PROTOCOL_ERROR');
      if (verifyDetail) {
        if (checkDetailUrl(frame.url) === 'waiting') return 'waiting';
      } else {
        this.liepinListNavigation(frame.url, frame);
        if (this.fatal) throw this.fatal;
      }
      fail('CONTEXT_DESTROYED');
    }

    const result = evaluated(response);
    if (!result || typeof result.url !== 'string') fail('CDP_PROTOCOL_ERROR');
    if (result.url === 'about:blank' && Date.now() < navDeadline) return 'waiting';

    if (verifyDetail) {
      if (checkDetailUrl(result.url) === 'waiting') return 'waiting';
      const tree2 = await tabRequest('Page.getFrameTree', {}, sessionId);
      const frame2 = tree2?.frameTree?.frame;
      if (!frame2 || typeof frame2.id !== 'string' || typeof frame2.url !== 'string') fail('CDP_PROTOCOL_ERROR');
      const loaderMismatch = frame1.loaderId !== undefined && frame2.loaderId !== undefined && frame2.loaderId !== frame1.loaderId;
      if (frame2.id !== frame1.id || loaderMismatch || !isLiepinAllowedDetailUrl(frame2.url, expectedJobId, this.origin)) {
        this._throwLiepinDetailError('DETAIL_OUTSIDE_ALLOWLIST', frame2.url, 'detail_identity_drift', expectedJobId);
      }
      if (result.value === 'login_required') {
        if (softSafetyReturn) return result.value;
        this._throwLiepinDetailError('DETAIL_LOGIN_WALL', result.url, 'login_required', expectedJobId);
      }
      if (['captcha', 'rate_limit', 'account_abnormal', 'daily_limit'].includes(result.value)) {
        if (softSafetyReturn) return result.value;
        this._emitLiepinDiagnostic({ targetKind: 'detail', targetJobId: expectedJobId, navigationStartedAt: this.detailNavigationStartedAt, finalUrl: result.url, stopBranch: result.value });
        this.freeze('SAFETY:' + result.value, 'dom', { evidence_category: result.value === 'captcha' ? 'visible_control' : 'body_signal', frame_kind: 'main', frame_id: frame2.id, url: result.url });
        throw this.fatal;
      }
      return result.value;
    }

    this.liepinListNavigation(result.url, { id: this.mainFrame });
    if (this.fatal) throw this.fatal;
    if (['captcha', 'login_required', 'rate_limit', 'account_abnormal', 'daily_limit'].includes(result.value)) {
      if (softSafetyReturn) return result.value;
      this._emitLiepinDiagnostic({ targetKind: 'list', targetJobId: '', navigationStartedAt: this.listNavigationStartedAt, finalUrl: result.url, stopBranch: result.value });
      this.freeze('SAFETY:' + result.value, 'dom', { evidence_category: result.value === 'captcha' ? 'visible_control' : 'body_signal', frame_kind: 'main', frame_id: this.mainFrame, url: result.url });
      throw this.fatal;
    }
    return result.value;
  }
  async _evaluateZhilian(script, timeout, options = {}) {
    const tab = options.tab === 'detail' ? 'detail' : 'list';
    const sessionId = tab === 'detail' ? this.detailSession : this.session;
    const targetId = tab === 'detail' ? this.detailTarget : this.target;
    if (!sessionId || !targetId) fail('SESSION_OWNERSHIP');
    const navDeadline = tab === 'detail' ? this.detailNavigationDeadline : this.listNavigationDeadline;
    const expectedJobId = String(options.expected_job_id || this.expectedDetailJobId || '');
    const verifyDetail = tab === 'detail' && Boolean(expectedJobId);
    const softSafetyReturn = options.soft_safety_return === true;
    const deadline = Date.now() + (Number.isFinite(timeout) && timeout > 0 ? timeout : 3000);
    const remaining = () => {
      const value = deadline - Date.now();
      if (value <= 0) fail(tab === 'detail' ? 'DETAIL_TIMEOUT' : 'CDP_TIMEOUT');
      return value;
    };
    const tabRequest = async (method, params = {}, sid = sessionId) => {
      try {
        return await this.request(method, params, sid, false, remaining());
      } catch (e) {
        if (e?.code === 'CDP_TIMEOUT' && tab === 'detail' && !this.fatal && !this.closing) {
          try { await this.request('Page.stopLoading', {}, sessionId, true, 500); } catch {}
          fail('DETAIL_TIMEOUT');
        }
        throw e;
      }
    };
    const checkDetailUrl = url => {
      if (url === 'about:blank') {
        if (Date.now() < navDeadline) return 'waiting';
        fail('DETAIL_TIMEOUT');
      }
      if (!this.detailNavCommitted && this.previousDetailUrl) {
        if (url === this.previousDetailUrl && !isZhilianAllowedDetailUrl(url, expectedJobId, this.origin)) {
          if (Date.now() < navDeadline) return 'waiting';
          fail('DETAIL_TIMEOUT');
        }
        this.detailNavCommitted = true;
      }
      const sig = zhilianSafetyPath(url);
      if (sig) {
        this.freeze('SAFETY:' + sig, 'navigation', {
          evidence_category: 'main_frame_navigation',
          frame_kind: 'main',
          frame_id: this.detailMainFrame,
          url,
        });
        throw this.fatal;
      }
      if (!isZhilianAllowedDetailUrl(url, expectedJobId, this.origin)) {
        fail('DETAIL_OUTSIDE_ALLOWLIST');
      }
      this.lastDetailCommittedUrl = url;
      return 'ok';
    };

    if (verifyDetail) {
      const tree1 = await tabRequest('Page.getFrameTree', {}, sessionId);
      const frame1 = tree1?.frameTree?.frame;
      if (!frame1 || typeof frame1.id !== 'string' || typeof frame1.url !== 'string') fail('CDP_PROTOCOL_ERROR');
      if (checkDetailUrl(frame1.url) === 'waiting') return 'waiting';
    }

    const awaitPromise = options.await_promise !== false;
    const expression = awaitPromise
      ? `(async () => ({url: location.href, value: await (${script})()}))()`
      : `(() => ({url: location.href, value: (${script})()}))()`;
    let response;
    try {
      response = await tabRequest('Runtime.evaluate', { expression, returnByValue: true, awaitPromise }, sessionId);
    } catch (e) {
      if (!['CONTEXT_DESTROYED', 'CONTEXT_NAVIGATION_CANDIDATE'].includes(e.code)) throw e;
      if (this.fatal) throw this.fatal;
      while (this.loadingFrames.size) {
        if (this.fatal) throw this.fatal;
        if (this.closing) fail('COLLECTION_STOPPED');
        await new Promise(r => setTimeout(r, Math.min(20, remaining())));
      }
      const target = (await tabRequest('Target.getTargetInfo', { targetId }, null)).targetInfo;
      if (!target || target.targetId !== targetId || target.type !== 'page') fail('TARGET_OWNERSHIP');
      const frame = (await tabRequest('Page.getFrameTree', {}, sessionId)).frameTree?.frame;
      if (!frame || typeof frame.id !== 'string' || typeof frame.url !== 'string') fail('CDP_PROTOCOL_ERROR');
      if (verifyDetail) {
        if (checkDetailUrl(frame.url) === 'waiting') return 'waiting';
      } else {
        this.zhilianListNavigation(frame.url, frame);
        if (this.fatal) throw this.fatal;
      }
      fail('CONTEXT_DESTROYED');
    }

    const result = evaluated(response);
    if (!result || typeof result.url !== 'string') fail('CDP_PROTOCOL_ERROR');
    if (result.url === 'about:blank' && Date.now() < navDeadline) return 'waiting';

    if (verifyDetail) {
      if (checkDetailUrl(result.url) === 'waiting') return 'waiting';
    } else {
      this.zhilianListNavigation(result.url, { id: this.mainFrame });
      if (this.fatal) throw this.fatal;
    }

    if (['captcha', 'login_required', 'rate_limit', 'account_abnormal', 'daily_limit'].includes(result.value)) {
      if (softSafetyReturn) return result.value;
      this.freeze('SAFETY:' + result.value, 'dom', {
        evidence_category: result.value === 'captcha' ? 'visible_control' : 'body_signal',
        frame_kind: 'main',
        frame_id: tab === 'detail' ? this.detailMainFrame : this.mainFrame,
        url: result.url,
      });
      throw this.fatal;
    }
    return result.value;
  }
  async selectAllAndType(text, { sessionId = null, timeout = 3000, platform = process.platform } = {}) {
    const sid = sessionId || this.session;
    if (!sid) fail('SESSION_OWNERSHIP');
    const selectKey = selectAllKeyDescriptor(platform);
    const budget = Math.max(500, Math.min(6000, Number(timeout) || 3000));
    await this.request('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...selectKey }, sid, false, budget);
    await this.request('Input.dispatchKeyEvent', { type: 'keyUp', ...selectKey }, sid, false, budget);
    const backspace = { key: 'Backspace', code: 'Backspace', windowsVirtualKeyCode: 8, nativeVirtualKeyCode: 8 };
    await this.request('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...backspace }, sid, false, budget);
    await this.request('Input.dispatchKeyEvent', { type: 'keyUp', ...backspace }, sid, false, budget);
    const value = String(text ?? '');
    if (value) {
      await this.request('Input.insertText', { text: value }, sid, false, budget);
    }
    return { typed: value, modifiers: selectKey.modifiers };
  }
  async fillSearchAndSubmit({
    inputSelector,
    buttonSelector = '',
    keyword = '',
    useCdpFallback = true,
    timeout = 5000,
    tab = 'list',
    platform = process.platform,
  } = {}) {
    const sid = tab === 'detail' ? this.detailSession : this.session;
    if (!sid) fail('SESSION_OWNERSHIP');
    const budget = Number.isFinite(timeout) && timeout > 0 ? timeout : 5000;
    const targetKeyword = String(keyword ?? '');
    const setScript = buildControlledInputScript(inputSelector, targetKeyword, '');
    const setResult = await this.evaluate(setScript, budget, { tab, await_promise: false });
    if (!setResult || setResult.ok !== true) {
      return {
        ok: false,
        reason: String(setResult?.reason || 'input_not_found'),
        input_value: String(setResult?.input_value || ''),
        clicked: false,
        used_cdp_fallback: false,
      };
    }
    let actualValue = String(setResult.input_value || '');
    let usedCdpFallback = false;
    if ((useCdpFallback && actualValue !== targetKeyword) || useCdpFallback === 'force') {
      usedCdpFallback = true;
      await this.selectAllAndType(targetKeyword, { sessionId: sid, timeout: Math.min(3000, budget), platform });
      const readBackScript = `() => {
        const el = document.querySelector(${JSON.stringify(String(inputSelector || ''))});
        if (!el) return '';
        el.dispatchEvent(new Event('change', { bubbles: true }));
        return String(el.value || '');
      }`;
      actualValue = String((await this.evaluate(readBackScript, Math.min(3000, budget), { tab, await_promise: false })) || '');
    }
    if (!buttonSelector) {
      return { ok: true, reason: '', input_value: actualValue, clicked: false, used_cdp_fallback: usedCdpFallback };
    }
    const clickScript = `() => {
      const isVisible = el => {
        try {
          if (!el || el.nodeType !== 1) return false;
          const s = getComputedStyle(el);
          if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity) === 0) return false;
          const r = el.getBoundingClientRect();
          return r.width > 0 && r.height > 0;
        } catch { return false; }
      };
      const all = Array.from(document.querySelectorAll(${JSON.stringify(String(buttonSelector))}));
      const btn = all.find(isVisible) || all[0] || null;
      if (!btn) return { clicked: false, reason: 'button_not_found' };
      try { btn.scrollIntoView({ block: 'center' }); } catch {}
      btn.click();
      return { clicked: true, reason: '' };
    }`;
    const clickResult = await this.evaluate(clickScript, Math.min(3000, budget), { tab, await_promise: false });
    return {
      ok: Boolean(clickResult?.clicked),
      reason: String(clickResult?.reason || ''),
      input_value: actualValue,
      clicked: Boolean(clickResult?.clicked),
      used_cdp_fallback: usedCdpFallback,
    };
  }
  async _closeOneTarget(targetId, sessionId, role, cleanupStarted, cleanupEnd) {
    let closed = null, closeAck = null;
    if (targetId && this.ws?.readyState === 1 && Date.now() < cleanupEnd) {
      if (sessionId) {
        try { await this.request('Page.stopLoading', {}, sessionId, true, Math.min(700, cleanupEnd - Date.now())); this.diagnostic('cleanup_stop_loading_ack', { role }); }
        catch (e) { this.diagnostic('cleanup_stop_loading_error', { role, code: e.code || 'NATIVE_RUNTIME_ERROR' }); }
      }
      const end = Math.min(cleanupEnd, Date.now() + 1500);
      try { closeAck = (await this.request('Target.closeTarget', { targetId }, null, true, Math.min(700, end - Date.now()))).success === true; this.diagnostic('cleanup_close_ack', { role, ack: closeAck }); }
      catch (e) { this.diagnostic('cleanup_close_error', { role, code: e.code || 'NATIVE_RUNTIME_ERROR' }); }
      while (this.ws?.readyState === 1 && Date.now() < end) {
        try {
          await this.request('Target.getTargetInfo', { targetId }, null, true, Math.min(300, end - Date.now()));
          closed = false;
          this.diagnostic('cleanup_present', { role, elapsed_ms: Date.now() - cleanupStarted });
        } catch (e) {
          if (e.code === 'TARGET_MISSING') { closed = true; break; }
          closed = null; break;
        }
        await new Promise(r => setTimeout(r, 100));
      }
    }
    return {
      role,
      target_id: targetId,
      close_ack: closeAck,
      closed,
      state: closed === true ? (targetId ? 'absent' : 'not_created') : closed === false ? 'present' : 'unknown',
    };
  }
  close(keepTarget = false) {
    if (!this.closePromise) this.closePromise = this.closeOwned(keepTarget);
    return this.closePromise;
  }
  async closeOwned(keepTarget = false) {
    const cleanupStarted = Date.now(), cleanupEnd = cleanupStarted + 5000;
    const canPreserve = Boolean(this.siteProfile === 'boss' && keepTarget && !this.fatal && this.target && this.ws?.readyState === 1);
    this.closing = true;
    this.diagnostic('cleanup_begin', {creation:this.creation,keep_target:canPreserve,loading:this.loadingFrames.size,network_pending:this.networkPending.size,fetch_paused:this.fetchPaused.size});
    this.freeze('COLLECTION_STOPPED','cleanup_begin');
    while (this.creation === 'pending' && this.ws?.readyState === 1 && Date.now() < Math.min(this.creationEnd,cleanupEnd)) await new Promise(r => setTimeout(r, 20));
    if (this.creation === 'pending') this.creation = 'unknown';
    while (this.detailCreation === 'pending' && this.ws?.readyState === 1 && Date.now() < Math.min(this.detailCreationEnd, cleanupEnd)) await new Promise(r => setTimeout(r, 20));
    if (this.detailCreation === 'pending') this.detailCreation = 'unknown';
    let closed = this.creation === 'not_started' ? true : null, closeAck = null;
    if (canPreserve) {
      if (this.session) {
        try { await this.request('Fetch.disable', {}, this.session, true, Math.min(500, cleanupEnd - Date.now())); } catch {}
        try { await this.request('Target.detachFromTarget', {sessionId: this.session}, null, true, Math.min(500, cleanupEnd - Date.now())); } catch {}
      }
      if (this.ws && this.ws.readyState !== 3) {
        await new Promise(resolve => { const timer = setTimeout(resolve, 300); this.ws.addEventListener('close', () => { clearTimeout(timer); resolve(); }, {once:true}); try { this.ws.close(); } catch { clearTimeout(timer); resolve(); } });
      }
      for (const p of this.pending.values()) { clearTimeout(p.timer); p.reject(new NativeError('CDP_DISCONNECTED')); }
      this.pending.clear();
      const receipt = {owned_closed:true, target_preserved:true, target_id:this.target, close_ack:null, state:'preserved', transport_closed:!this.ws || this.ws.readyState === 3};
      this.diagnostic('cleanup_end',{state:receipt.state,transport_closed:receipt.transport_closed,elapsed_ms:Date.now()-cleanupStarted});
      return receipt;
    }
    let managedTargets = null;
    if (['liepin', 'zhilian'].includes(this.siteProfile)) {
      managedTargets = [];
      if (this.detailTarget) {
        managedTargets.push(await this._closeOneTarget(this.detailTarget, this.detailSession, 'detail', cleanupStarted, cleanupEnd));
      } else if (this.detailCreation === 'unknown') {
        managedTargets.push({ role: 'detail', target_id: null, close_ack: null, closed: null, state: 'unknown' });
      }
      if (this.target) {
        const listRes = await this._closeOneTarget(this.target, this.session, 'list', cleanupStarted, cleanupEnd);
        managedTargets.push(listRes);
        closed = listRes.closed;
        closeAck = listRes.close_ack;
      } else if (this.creation === 'unknown') {
        managedTargets.push({ role: 'list', target_id: null, close_ack: null, closed: null, state: 'unknown' });
      }
      if (managedTargets.length > 0) {
        const allClosed = managedTargets.every(item => item.closed === true);
        const anyPresent = managedTargets.some(item => item.closed === false);
        closed = allClosed ? true : (anyPresent ? false : null);
      }
    } else if (this.target && this.ws?.readyState === 1 && Date.now() < cleanupEnd) {
      let end = cleanupEnd;
      if (this.session) {
        try { await this.request('Page.stopLoading', {}, this.session, true, Math.min(700,end-Date.now())); this.diagnostic('cleanup_stop_loading_ack'); }
        catch(e) { this.diagnostic('cleanup_stop_loading_error',{code:e.code || 'NATIVE_RUNTIME_ERROR'}); }
      }
      // stopLoading addresses the measured navigation-active close failure;
      // retain the original disappearance window rather than padding it to 5s.
      end = Math.min(cleanupEnd,Date.now()+1500);
      try { closeAck = (await this.request('Target.closeTarget', {targetId:this.target}, null, true, Math.min(700,end-Date.now()))).success === true; this.diagnostic('cleanup_close_ack',{ack:closeAck}); } catch(e) { this.diagnostic('cleanup_close_error',{code:e.code || 'NATIVE_RUNTIME_ERROR'}); }
      while (this.ws?.readyState === 1 && Date.now() < end) {
        try {
          await this.request('Target.getTargetInfo', {targetId:this.target}, null, true, Math.min(300,end-Date.now()));
          closed = false;
          this.diagnostic('cleanup_present',{elapsed_ms:Date.now()-cleanupStarted,loading:this.loadingFrames.size,network_pending:this.networkPending.size,fetch_paused:this.fetchPaused.size});
        } catch(e) {
          if (e.code === 'TARGET_MISSING') { closed = true; break; }
          closed = null; break;
        }
        await new Promise(r => setTimeout(r, 100));
      }
    }
    if (this.ws && this.ws.readyState !== 3) {
      await new Promise(resolve => { const timer = setTimeout(resolve, 300); this.ws.addEventListener('close', () => { clearTimeout(timer); resolve(); }, {once:true}); try { this.ws.close(); } catch { clearTimeout(timer); resolve(); } });
    }
    for (const p of this.pending.values()) { clearTimeout(p.timer); p.reject(new NativeError('CDP_DISCONNECTED')); }
    this.pending.clear();
    const receipt = {
      owned_closed:closed,
      target_id:this.target,
      close_ack:closeAck,
      state:closed === true ? (this.target ? 'absent' : 'not_created') : closed === false ? 'present' : 'unknown',
      transport_closed:!this.ws || this.ws.readyState === 3,
      ...(managedTargets !== null ? { managed_targets: managedTargets, detail_tab_creations: this.detailTabCreations } : {}),
    };
    this.diagnostic('cleanup_end',{state:receipt.state,transport_closed:receipt.transport_closed,elapsed_ms:Date.now()-cleanupStarted});
    return receipt;
  }
}

async function stdio() {
  let outputFailed = false;
  const send = value => {
    if (outputFailed) return;
    const line = JSON.stringify(value) + '\n';
    if (Buffer.byteLength(line) > MAX_MESSAGE) { process.stdout.write(JSON.stringify({id:value.id,error:'IPC_MESSAGE_SIZE'})+'\n'); finish(null,'IPC_MESSAGE_SIZE'); return; }
    if (process.stdout.writableLength > MAX_MESSAGE) { outputFailed = true; finish(); return; }
    process.stdout.write(line);
  };
  const client = new NativeCDP(send);
  let buffer = Buffer.alloc(0), active = false, activeOp = null, ending = false, eofPending = false;
  async function finish(id = null, reason = null, keepTarget = false) {
    if (ending) return;
    ending = true;
    const hard = setTimeout(() => process.exit(2), 7500);
    client.closing = true;
    const result = await client.close(keepTarget);
    if (!outputFailed) {
      const receipt = id === null ? {event:'closed',result,...(reason ? {error:reason} : {})} : {id,result};
      await new Promise(resolve => process.stdout.write(JSON.stringify(receipt)+'\n', resolve));
    }
    clearTimeout(hard);
    process.exit(result.owned_closed === true && result.transport_closed ? 0 : 2);
  }
  process.stdin.on('data', chunk => {
    buffer = Buffer.concat([buffer, chunk]);
    if (buffer.length > MAX_MESSAGE) { finish(null,'IPC_MESSAGE_SIZE'); return; }
    let end;
    while ((end = buffer.indexOf(10)) >= 0) {
      const line = buffer.subarray(0,end); buffer = buffer.subarray(end+1);
      let msg; try { msg = JSON.parse(line.toString('utf8')); } catch { finish(null,'IPC_PROTOCOL_ERROR'); return; }
      if (!msg || typeof msg !== 'object' || Array.isArray(msg) || !Number.isSafeInteger(msg.id) || !msg.params || typeof msg.params !== 'object' || Array.isArray(msg.params)) { finish(null,'IPC_PROTOCOL_ERROR'); return; }
      if (['close', 'cancel'].includes(msg.op)) {
        finish(msg.id, null, msg.op === 'close' && msg.params.keep_target === true);
        continue;
      }
      if (active || ending) { send({id:msg.id,error:'IPC_PROTOCOL_ERROR'}); continue; }
      active = true;
      activeOp = msg.op;
      (async () => {
        try {
          let result;
          if (msg.op === 'init' && !client.ws) result = await client.init(msg.params.cdp_url, msg.params.test_origin, msg.params.reuse_target_id, msg.params.site_profile || 'boss', { background: msg.params.background });
          else if (msg.op === 'close_target' && !client.ws) result = await client.closeTargetById(msg.params.cdp_url, msg.params.target_id, msg.params.test_origin);
          else if (msg.op === 'navigate') {
            if (['list','detail','throttle'].includes(msg.params.phase)) client.phase=msg.params.phase;
            result = await client.navigate(msg.params.url, msg.params.timeout_ms, { tab: msg.params.tab, expected_job_id: msg.params.expected_job_id, background: msg.params.background });
          }
          else if (msg.op === 'evaluate' && typeof msg.params.script === 'string') {
            if (['list','detail','throttle'].includes(msg.params.phase)) client.phase=msg.params.phase;
            result = await client.evaluate(msg.params.script, msg.params.timeout_ms, { tab: msg.params.tab, expected_job_id: msg.params.expected_job_id, await_promise: msg.params.await_promise, soft_safety_return: msg.params.soft_safety_return === true });
          }
          else if (msg.op === 'fill_search' && typeof msg.params.input_selector === 'string') {
            if (['list','detail','throttle'].includes(msg.params.phase)) client.phase=msg.params.phase;
            result = await client.fillSearchAndSubmit({
              inputSelector: msg.params.input_selector,
              buttonSelector: msg.params.button_selector || '',
              keyword: msg.params.keyword ?? '',
              useCdpFallback: msg.params.use_cdp_fallback !== false,
              timeout: msg.params.timeout_ms,
              tab: msg.params.tab || 'list',
            });
          }
          else fail('IPC_PROTOCOL_ERROR');
          send({id:msg.id,result});
        } catch(e) {
          const code = e instanceof NativeError ? e.code : 'NATIVE_RUNTIME_ERROR';
          const response = {id:msg.id,error:code};
          if (code === 'RUNTIME_EXCEPTION') response.runtime_exception = e.runtime_exception;
          if (e && e.navigation_diagnostic) response.navigation_diagnostic = e.navigation_diagnostic;
          send(response);
          if (code === 'IPC_PROTOCOL_ERROR') finish(null,code);
        }
        finally {
          active = false;
          activeOp = null;
          if (eofPending && !ending) finish();
        }
      })();
    }
  });
  process.stdin.on('end', () => { if (activeOp === 'close_target') eofPending = true; else finish(); });
  process.stdin.on('error', () => finish());
  process.stdout.on('error', () => { outputFailed = true; finish(); });
}
if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) await stdio();
