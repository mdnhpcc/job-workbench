// A single owned collection tab. No browser framework or user browser lifecycle.
import http from 'node:http';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

export const MAX_MESSAGE = 2 * 1024 * 1024;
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
export function allowed(raw, type, method = 'GET', origin = 'https://www.zhipin.com') {
  let u; try { u = new URL(raw); } catch { return false; }
  if (u.username || u.password) return false;
  type = type.toLowerCase();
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
    if (sessionId && sessionId !== this.session) return Promise.reject(new NativeError('SESSION_OWNERSHIP'));
    if (['Target.attachToTarget', 'Target.closeTarget', 'Target.getTargetInfo'].includes(method) && (!this.target || params.targetId !== this.target)) return Promise.reject(new NativeError('TARGET_OWNERSHIP'));
    if (!cleanup && (this.fatal || this.closing)) return Promise.reject(this.fatal || new NativeError('COLLECTION_STOPPED'));
    if (!this.ws || this.ws.readyState !== 1) return Promise.reject(new NativeError('CDP_DISCONNECTED'));
    return new Promise((resolve, reject) => {
      const id = ++this.serial;
      if (['Page.stopLoading','Target.closeTarget','Target.getTargetInfo'].includes(method)) this.diagnostic('cleanup_request', {id,method});
      const creating = method === 'Target.createTarget';
      if (creating) { this.creation = 'pending'; this.creationEnd = Date.now() + 5000; }
      const maxTimeout = method === 'Page.navigate' ? 30000 : 6000;
      const timer = setTimeout(() => {
        if (!creating) this.pending.delete(id);
        reject(new NativeError('CDP_TIMEOUT'));
      }, Math.max(1, Math.min(maxTimeout, timeout)));
      const preciseCleanup = cleanup && ['Page.stopLoading','Fetch.disable','Target.detachFromTarget','Target.closeTarget','Target.getTargetInfo'].includes(method);
      this.pending.set(id, {resolve, reject, timer, method, cleanup:preciseCleanup});
      try { this.ws.send(JSON.stringify({id, method, params, ...(sessionId ? {sessionId} : {})})); }
      catch { clearTimeout(timer); this.pending.delete(id); reject(new NativeError('CDP_DISCONNECTED')); }
    });
  }
  navigation(raw, frame = {}) {
    if (this.closing) return;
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
  async init(cdp, testOrigin = null, reuseTargetId = null) {
    const base = endpoint(cdp);
    if (testOrigin) endpoint(testOrigin);
    this.origin = testOrigin ? new URL(testOrigin).origin : 'https://www.zhipin.com';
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
            if (typeof result.targetId !== 'string' || !result.targetId) { this.creation = 'unknown'; fail('TARGET_OWNERSHIP'); }
            this.target = result.targetId; this.creation = 'known';
            this.notify({event:'owned', target_id:this.target});
          }
          p.resolve(result);
        } catch(e) {
          this.diagnostic('protocol_error', {id:msg.id,method:p.method,code:e.code || 'NATIVE_RUNTIME_ERROR',protocol_class:protocolClass(msg)});
          if (p.method === 'Target.createTarget') this.creation = 'unknown'; p.reject(e);
        }
        return;
      }
      if (!this.session || msg.sessionId !== this.session) return;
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
        this.mainFrame=msg.params?.frame?.id || null;
        this.navigation(msg.params?.frame?.url,msg.params?.frame);
      }
      if (msg.method === 'Inspector.detached') {
        this.diagnostic('inspector_detached');
        this.freeze('TARGET_CLOSED','inspector_detached');
      }
      if (msg.method === 'Fetch.requestPaused') {
        const {request, requestId, resourceType, frameId} = msg.params;
        this.fetchPaused.add(requestId);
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
      const timer = setTimeout(() => reject(new NativeError('CDP_WS_TIMEOUT')), 3000);
      this.ws.addEventListener('open', () => { clearTimeout(timer); resolve(); }, {once:true});
      this.ws.addEventListener('error', () => { clearTimeout(timer); reject(new NativeError('CDP_DISCONNECTED')); }, {once:true});
    });
    let reused = false;
    let currentUrl = '';
    if (typeof reuseTargetId === 'string' && reuseTargetId.trim()) {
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
      const created = await this.request('Target.createTarget', {url:'about:blank', background:true});
      if (typeof created.targetId !== 'string' || !created.targetId) fail('TARGET_OWNERSHIP');
      this.target = created.targetId;
      if (this.closing) fail('COLLECTION_STOPPED');
      this.session = (await this.request('Target.attachToTarget', {targetId:this.target, flatten:true})).sessionId;
      if (typeof this.session !== 'string' || !this.session) fail('SESSION_OWNERSHIP');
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
    await this.request('Fetch.enable', {patterns:[{urlPattern:'*', requestStage:'Request'}]}, this.session);
    return {connected:true, target_id:this.target, reused, ...(currentUrl ? {current_url: currentUrl} : {})};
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
  async navigate(url, timeout) {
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
  async evaluate(script, timeout) {
    const deadline = Date.now() + (Number.isFinite(timeout) && timeout > 0 ? timeout : 3000);
    const remaining = () => { const value = deadline-Date.now(); if (value <= 0) fail('CDP_TIMEOUT'); return value; };
    const expression = `(async () => ({url: location.href, value: await (${script})()}))()`;
    let response;
    try {
      response = await this.request('Runtime.evaluate', {expression, returnByValue:true, awaitPromise:true}, this.session, false, remaining());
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
      this.freeze('SAFETY:'+result.value,'dom', {evidence_category:result.value==='captcha'?'visible_control':'body_signal',frame_kind:'main',frame_id:this.mainFrame,url:result.url});
      throw this.fatal;
    }
    return result.value;
  }
  close(keepTarget = false) {
    if (!this.closePromise) this.closePromise = this.closeOwned(keepTarget);
    return this.closePromise;
  }
  async closeOwned(keepTarget = false) {
    const cleanupStarted = Date.now(), cleanupEnd = cleanupStarted + 5000;
    const canPreserve = Boolean(keepTarget && !this.fatal && this.target && this.ws?.readyState === 1);
    this.closing = true;
    this.diagnostic('cleanup_begin', {creation:this.creation,keep_target:canPreserve,loading:this.loadingFrames.size,network_pending:this.networkPending.size,fetch_paused:this.fetchPaused.size});
    this.freeze('COLLECTION_STOPPED','cleanup_begin');
    while (this.creation === 'pending' && this.ws?.readyState === 1 && Date.now() < Math.min(this.creationEnd,cleanupEnd)) await new Promise(r => setTimeout(r, 20));
    if (this.creation === 'pending') this.creation = 'unknown';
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
    if (this.target && this.ws?.readyState === 1 && Date.now() < cleanupEnd) {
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
    const receipt = {owned_closed:closed, target_id:this.target, close_ack:closeAck, state:closed === true ? (this.target ? 'absent' : 'not_created') : closed === false ? 'present' : 'unknown', transport_closed:!this.ws || this.ws.readyState === 3};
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
          if (msg.op === 'init' && !client.ws) result = await client.init(msg.params.cdp_url, msg.params.test_origin, msg.params.reuse_target_id);
          else if (msg.op === 'close_target' && !client.ws) result = await client.closeTargetById(msg.params.cdp_url, msg.params.target_id, msg.params.test_origin);
          else if (msg.op === 'navigate') {
            if (['list','detail','throttle'].includes(msg.params.phase)) client.phase=msg.params.phase;
            result = await client.navigate(msg.params.url, msg.params.timeout_ms);
          }
          else if (msg.op === 'evaluate' && typeof msg.params.script === 'string') {
            if (['list','detail','throttle'].includes(msg.params.phase)) client.phase=msg.params.phase;
            result = await client.evaluate(msg.params.script, msg.params.timeout_ms);
          }
          else fail('IPC_PROTOCOL_ERROR');
          send({id:msg.id,result});
        } catch(e) {
          const code = e instanceof NativeError ? e.code : 'NATIVE_RUNTIME_ERROR';
          const response = {id:msg.id,error:code};
          if (code === 'RUNTIME_EXCEPTION') response.runtime_exception = e.runtime_exception;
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
