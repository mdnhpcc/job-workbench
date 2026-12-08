// Original Node 24 native WebSocket CDP runtime for BOSS sending and read-only chat scanning.
// Hard invariants: loopback CDP only, strict main-frame allowlist, background tabs only,
// native WebSocket protocol only, no browser shutdown or auto-attach or Fetch interception,
// and last-tab anti-close protection so the user's Chrome instance never exits.
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const MAX_IPC_BYTES = 2 * 1024 * 1024;

export class BossCdpError extends Error {
  constructor(code, detail = '') {
    super(detail ? `${code}: ${detail}` : code);
    this.name = 'BossCdpError';
    this.code = code;
  }
}

export function validateLoopbackHttp(raw) {
  let parsed;
  try {
    parsed = new URL(String(raw ?? ''));
  } catch {
    throw new BossCdpError('LOOPBACK_CDP_REQUIRED');
  }
  if (
    parsed.protocol !== 'http:' ||
    (parsed.hostname !== '127.0.0.1' && parsed.hostname !== 'localhost') ||
    !parsed.port ||
    parsed.username ||
    parsed.password ||
    (parsed.pathname !== '' && parsed.pathname !== '/') ||
    parsed.search ||
    parsed.hash
  ) {
    throw new BossCdpError('LOOPBACK_CDP_REQUIRED');
  }
  return parsed;
}

export function validateLoopbackWs(raw, baseUrl) {
  let parsed;
  try {
    parsed = new URL(String(raw ?? ''));
  } catch {
    throw new BossCdpError('INVALID_WS_ADDRESS');
  }
  if (
    parsed.protocol !== 'ws:' ||
    (parsed.hostname !== '127.0.0.1' && parsed.hostname !== 'localhost') ||
    parsed.port !== baseUrl.port ||
    parsed.username ||
    parsed.password ||
    parsed.search ||
    parsed.hash ||
    !/^\/devtools\/browser\/[A-Za-z0-9_-]+$/.test(parsed.pathname)
  ) {
    throw new BossCdpError('INVALID_WS_ADDRESS');
  }
  return parsed.href;
}

export function isAllowedMainFrameUrl(raw, testOrigin = null) {
  let parsed;
  try {
    parsed = new URL(String(raw ?? ''));
  } catch {
    return false;
  }
  if (parsed.username || parsed.password) {
    return false;
  }
  if (testOrigin) {
    let allowedOrigin;
    try {
      allowedOrigin = new URL(testOrigin);
    } catch {
      return false;
    }
    return parsed.protocol === allowedOrigin.protocol && parsed.host === allowedOrigin.host;
  }
  const host = parsed.hostname.toLowerCase();
  return parsed.protocol === 'https:' && (host === 'zhipin.com' || host.endsWith('.zhipin.com'));
}

function fetchJsonVersion(baseUrl, timeoutMs = 3000) {
  return new Promise((resolve, reject) => {
    let settled = false;
    const finish = (err, data) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (err) reject(err);
      else resolve(data);
    };
    const req = http.get(new URL('/json/version', baseUrl), { timeout: timeoutMs, agent: false }, res => {
      if (res.statusCode !== 200) {
        res.resume();
        finish(new BossCdpError('CHROME_CDP_UNREACHABLE'));
        return;
      }
      const chunks = [];
      let total = 0;
      res.on('data', chunk => {
        total += chunk.length;
        if (total > 65536) {
          req.destroy();
          finish(new BossCdpError('CHROME_CDP_UNREACHABLE'));
          return;
        }
        chunks.push(chunk);
      });
      res.on('end', () => {
        try {
          finish(null, JSON.parse(Buffer.concat(chunks).toString('utf8')));
        } catch {
          finish(new BossCdpError('CHROME_CDP_UNREACHABLE'));
        }
      });
      res.on('error', () => finish(new BossCdpError('CHROME_CDP_UNREACHABLE')));
    });
    const timer = setTimeout(() => {
      req.destroy();
      finish(new BossCdpError('CHROME_CDP_UNREACHABLE'));
    }, timeoutMs);
    req.on('timeout', () => {
      req.destroy();
      finish(new BossCdpError('CHROME_CDP_UNREACHABLE'));
    });
    req.on('error', () => finish(new BossCdpError('CHROME_CDP_UNREACHABLE')));
  });
}

function classifyProtocolError(message) {
  const lower = String(message || '').toLowerCase();
  if (/execution context.*destroy|cannot find context|inspected target navigated or closed/.test(lower)) {
    return 'CONTEXT_DESTROYED';
  }
  if (/target.*closed|session.*closed|no session|no target with given id/.test(lower)) {
    return 'TARGET_CLOSED';
  }
  return 'CDP_PROTOCOL_ERROR';
}

export class BossCdpRuntime {
  constructor({ versionFetcher = fetchJsonVersion, wsFactory = url => new WebSocket(url) } = {}) {
    this._versionFetcher = versionFetcher;
    this._wsFactory = wsFactory;
    this.ws = null;
    this.baseUrl = null;
    this.testOrigin = null;
    this.serial = 0;
    this.pending = new Map();
    this.ownedTargets = new Set();
    this.readonlyTargets = new Set();
    this.sessions = new Map();
    this.sessionToTarget = new Map();
    this.targetUrls = new Map();
    this.activeTargetId = null;
    this.activeSessionId = null;
    this.domLoadedWaiters = new Map();
    this.fileChooserWaiters = new Map();
    this.disconnected = false;
    this.closing = false;
    this.closed = false;
  }

  _failAllPending(code) {
    const err = new BossCdpError(code);
    for (const [id, entry] of this.pending.entries()) {
      clearTimeout(entry.timer);
      entry.reject(err);
      this.pending.delete(id);
    }
    for (const [sid, waiters] of this.domLoadedWaiters.entries()) {
      for (const resolve of waiters) resolve(false);
      this.domLoadedWaiters.delete(sid);
    }
    for (const [sid, waiters] of this.fileChooserWaiters.entries()) {
      for (const resolve of waiters) resolve(null);
      this.fileChooserWaiters.delete(sid);
    }
  }

  _handleMessage(rawData) {
    const text = typeof rawData === 'string' ? rawData : String(rawData);
    if (Buffer.byteLength(text) > MAX_IPC_BYTES) {
      this._failAllPending('CDP_PROTOCOL_ERROR');
      return;
    }
    let msg;
    try {
      msg = JSON.parse(text);
    } catch {
      return;
    }
    if (!msg || typeof msg !== 'object') return;

    if (Object.prototype.hasOwnProperty.call(msg, 'id')) {
      const entry = this.pending.get(msg.id);
      if (!entry) return;
      this.pending.delete(msg.id);
      clearTimeout(entry.timer);
      if (msg.error) {
        entry.reject(new BossCdpError(classifyProtocolError(msg.error.message)));
      } else {
        entry.resolve(msg.result ?? {});
      }
      return;
    }

    const sid = msg.sessionId || null;
    const tid = sid ? this.sessionToTarget.get(sid) || null : null;
    if (msg.method === 'Page.frameNavigated' && tid && !msg.params?.frame?.parentId) {
      const url = String(msg.params?.frame?.url || '');
      if (url) this.targetUrls.set(tid, url);
    } else if (
      (msg.method === 'Page.domContentLoadedEventFired' || msg.method === 'Page.loadEventFired') &&
      sid
    ) {
      const waiters = this.domLoadedWaiters.get(sid);
      if (waiters && waiters.length) {
        this.domLoadedWaiters.delete(sid);
        for (const resolve of waiters) resolve(true);
      }
    } else if (msg.method === 'Page.fileChooserOpened' && sid) {
      const waiters = this.fileChooserWaiters.get(sid);
      if (waiters && waiters.length) {
        this.fileChooserWaiters.delete(sid);
        const payload = msg.params && typeof msg.params === 'object' ? msg.params : {};
        for (const resolve of waiters) resolve(payload);
      }
    } else if (msg.method === 'Inspector.detached' && sid) {
      if (tid) {
        this.sessions.delete(tid);
        this.sessionToTarget.delete(sid);
      }
      const waiters = this.domLoadedWaiters.get(sid);
      if (waiters) {
        this.domLoadedWaiters.delete(sid);
        for (const resolve of waiters) resolve(false);
      }
      const fcWaiters = this.fileChooserWaiters.get(sid);
      if (fcWaiters) {
        this.fileChooserWaiters.delete(sid);
        for (const resolve of fcWaiters) resolve(null);
      }
    }
  }

  sendCdp(method, params = {}, sessionId = null, timeoutMs = 10000) {
    if (this.disconnected || !this.ws || this.ws.readyState !== 1) {
      return Promise.reject(new BossCdpError('CHROME_CDP_DISCONNECTED'));
    }
    return new Promise((resolve, reject) => {
      const id = ++this.serial;
      const bounded = Math.max(200, Math.min(30000, Number.isFinite(timeoutMs) ? timeoutMs : 10000));
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new BossCdpError('BOSS_PAGE_TIMEOUT'));
      }, bounded);
      this.pending.set(id, { resolve, reject, timer, method });
      const payload = { id, method, params };
      if (sessionId) payload.sessionId = sessionId;
      try {
        this.ws.send(JSON.stringify(payload));
      } catch {
        clearTimeout(timer);
        this.pending.delete(id);
        reject(new BossCdpError('CHROME_CDP_DISCONNECTED'));
      }
    });
  }

  _resolveTarget(targetId = null, { allowReadonly = true } = {}) {
    const tid = targetId || this.activeTargetId;
    if (!tid) throw new BossCdpError('TARGET_CLOSED');
    if (!allowReadonly && this.readonlyTargets.has(tid)) {
      throw new BossCdpError('READONLY_TARGET_MUTATION_FORBIDDEN');
    }
    const sid = this.sessions.get(tid);
    if (!sid) throw new BossCdpError('TARGET_CLOSED');
    return { targetId: tid, sessionId: sid };
  }

  async connect(cdpUrl, testOrigin = null) {
    this.baseUrl = validateLoopbackHttp(cdpUrl);
    if (testOrigin) {
      this.testOrigin = validateLoopbackHttp(testOrigin).origin;
    } else {
      this.testOrigin = null;
    }
    const info = await this._versionFetcher(this.baseUrl, 3000);
    const wsUrl = validateLoopbackWs(info?.webSocketDebuggerUrl, this.baseUrl);

    const ws = this._wsFactory(wsUrl);
    this.ws = ws;
    this.disconnected = false;

    ws.addEventListener('message', evt => this._handleMessage(evt.data));
    ws.addEventListener('close', () => {
      this.disconnected = true;
      if (!this.closing) this._failAllPending('CHROME_CDP_DISCONNECTED');
    });
    ws.addEventListener('error', () => {
      this.disconnected = true;
      if (!this.closing) this._failAllPending('CHROME_CDP_DISCONNECTED');
    });

    await new Promise((resolve, reject) => {
      if (ws.readyState === 1) {
        resolve();
        return;
      }
      const timer = setTimeout(() => {
        reject(new BossCdpError('CHROME_CDP_UNREACHABLE'));
      }, 3000);
      ws.addEventListener(
        'open',
        () => {
          clearTimeout(timer);
          resolve();
        },
        { once: true },
      );
      ws.addEventListener(
        'error',
        () => {
          clearTimeout(timer);
          reject(new BossCdpError('CHROME_CDP_UNREACHABLE'));
        },
        { once: true },
      );
    });

    return { connected: true };
  }

  async listTargets() {
    const res = await this.sendCdp('Target.getTargets', {}, null, 5000);
    const infos = Array.isArray(res.targetInfos) ? res.targetInfos : [];
    const pages = infos
      .filter(info => info && info.type === 'page' && typeof info.targetId === 'string')
      .map(info => ({
        targetId: info.targetId,
        url: String(info.url || ''),
        title: String(info.title || ''),
        type: 'page',
      }));
    return { targets: pages };
  }

  async _attachTarget(targetId, { enableDomains = true } = {}) {
    let sid = this.sessions.get(targetId);
    if (!sid) {
      const attached = await this.sendCdp('Target.attachToTarget', { targetId, flatten: true }, null, 5000);
      sid = attached?.sessionId;
      if (typeof sid !== 'string' || !sid) {
        throw new BossCdpError('CDP_PROTOCOL_ERROR');
      }
      this.sessions.set(targetId, sid);
      this.sessionToTarget.set(sid, targetId);
    }
    if (enableDomains) {
      await this.sendCdp('Page.enable', {}, sid, 5000);
      await this.sendCdp('DOM.enable', {}, sid, 5000);
      try {
        await this.sendCdp('Emulation.setFocusEmulationEnabled', { enabled: true }, sid, 3000);
      } catch {
        // Best effort: allows trusted Input.* dispatch on background tabs without foregrounding Chrome.
      }
      try {
        await this.sendCdp('Network.enable', {}, sid, 3000);
        await this.sendCdp('Network.setCacheDisabled', { cacheDisabled: true }, sid, 3000);
      } catch {
        // Best effort: prevents stale HTTP cache on owned background tabs without touching user tabs.
      }
    }
    return sid;
  }

  async openTab() {
    const created = await this.sendCdp(
      'Target.createTarget',
      { url: 'about:blank', background: true },
      null,
      5000,
    );
    const targetId = created?.targetId;
    if (typeof targetId !== 'string' || !targetId) {
      throw new BossCdpError('CDP_PROTOCOL_ERROR');
    }
    this.ownedTargets.add(targetId);
    this.targetUrls.set(targetId, 'about:blank');
    const sid = await this._attachTarget(targetId, { enableDomains: true });
    this.activeTargetId = targetId;
    this.activeSessionId = sid;
    return { target_id: targetId };
  }

  async attachReadonly(targetId) {
    if (typeof targetId !== 'string' || !targetId) {
      throw new BossCdpError('TARGET_CLOSED');
    }
    const { targets } = await this.listTargets();
    const match = targets.find(t => t.targetId === targetId);
    if (!match) {
      throw new BossCdpError('TARGET_CLOSED');
    }
    if (!isAllowedMainFrameUrl(match.url, this.testOrigin)) {
      throw new BossCdpError('UNAUTHORIZED_NAVIGATION');
    }
    // Never add a read-only user tab to ownedTargets.
    this.readonlyTargets.add(targetId);
    this.targetUrls.set(targetId, match.url);
    const sid = await this._attachTarget(targetId, { enableDomains: false });
    this.activeTargetId = targetId;
    this.activeSessionId = sid;
    return { target_id: targetId, url: match.url };
  }

  async adoptTab(targetId, { own = true, closePreviousOwned = false } = {}) {
    if (typeof targetId !== 'string' || !targetId) {
      throw new BossCdpError('TARGET_CLOSED');
    }
    const { targets } = await this.listTargets();
    const match = targets.find(t => t.targetId === targetId);
    if (!match) {
      throw new BossCdpError('TARGET_CLOSED');
    }
    if (match.url && match.url !== 'about:blank' && !isAllowedMainFrameUrl(match.url, this.testOrigin)) {
      throw new BossCdpError('UNAUTHORIZED_NAVIGATION');
    }
    const prevTargetId = this.activeTargetId;
    if (own && !this.readonlyTargets.has(targetId)) {
      this.ownedTargets.add(targetId);
    }
    this.targetUrls.set(targetId, match.url);
    const sid = await this._attachTarget(targetId, { enableDomains: true });
    this.activeTargetId = targetId;
    this.activeSessionId = sid;

    if (closePreviousOwned && prevTargetId && prevTargetId !== targetId && this.ownedTargets.has(prevTargetId)) {
      await this.closeOwnedTarget(prevTargetId);
    }
    return { target_id: targetId, url: match.url };
  }

  async switchTarget(targetId) {
    const { sessionId } = this._resolveTarget(targetId, { allowReadonly: true });
    this.activeTargetId = targetId;
    this.activeSessionId = sessionId;
    return { target_id: targetId, url: this.targetUrls.get(targetId) || '' };
  }

  async closeOwnedTarget(targetId) {
    if (!this.ownedTargets.has(targetId)) {
      return { closed: false, blanked: false };
    }
    let livePageIds = new Set();
    try {
      const { targets } = await this.listTargets();
      livePageIds = new Set(targets.map(t => t.targetId));
    } catch {
      this.ownedTargets.delete(targetId);
      return { closed: false, blanked: false };
    }
    if (!livePageIds.has(targetId)) {
      this.ownedTargets.delete(targetId);
      const oldSid = this.sessions.get(targetId);
      if (oldSid) this.sessionToTarget.delete(oldSid);
      this.sessions.delete(targetId);
      return { closed: true, blanked: false };
    }
    const sid = this.sessions.get(targetId);
    if (livePageIds.size > 1) {
      if (sid) {
        try {
          await this.sendCdp('Page.stopLoading', {}, sid, 1000);
        } catch {
          // Best effort before closing owned tab.
        }
      }
      try {
        await this.sendCdp('Target.closeTarget', { targetId }, null, 2000);
        await this._waitTargetAbsent(targetId, 1000);
      } catch {
        // Ignore if already closed concurrently.
      }
      this.ownedTargets.delete(targetId);
      if (sid) this.sessionToTarget.delete(sid);
      this.sessions.delete(targetId);
      if (this.activeTargetId === targetId) {
        this.activeTargetId = null;
        this.activeSessionId = null;
      }
      return { closed: true, blanked: false };
    }
    // Last surviving tab in Chrome: NEVER call Target.closeTarget; navigate to about:blank instead.
    if (sid) {
      try {
        await this.sendCdp('Page.stopLoading', {}, sid, 1000);
      } catch {
        // Best effort.
      }
      try {
        await this.sendCdp('Page.navigate', { url: 'about:blank' }, sid, 2000);
      } catch {
        // Best effort.
      }
    }
    this.targetUrls.set(targetId, 'about:blank');
    return { closed: false, blanked: true };
  }

  _waitDomLoaded(sessionId, timeoutMs) {
    return new Promise(resolve => {
      const list = this.domLoadedWaiters.get(sessionId) || [];
      let done = false;
      const finish = value => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        resolve(value);
      };
      const timer = setTimeout(() => {
        const current = this.domLoadedWaiters.get(sessionId);
        if (current) {
          const next = current.filter(fn => fn !== finish);
          if (next.length) this.domLoadedWaiters.set(sessionId, next);
          else this.domLoadedWaiters.delete(sessionId);
        }
        finish(false);
      }, timeoutMs);
      list.push(finish);
      this.domLoadedWaiters.set(sessionId, list);
    });
  }

  async navigate(url, timeoutMs = 15000, targetId = null) {
    if (!isAllowedMainFrameUrl(url, this.testOrigin)) {
      throw new BossCdpError('UNAUTHORIZED_NAVIGATION');
    }
    const { targetId: tid, sessionId } = this._resolveTarget(targetId, { allowReadonly: false });
    const deadline = Date.now() + Math.max(500, Number.isFinite(timeoutMs) ? timeoutMs : 15000);
    const remaining = () => Math.max(200, deadline - Date.now());

    const domWait = this._waitDomLoaded(sessionId, remaining());
    const navRes = await this.sendCdp('Page.navigate', { url }, sessionId, remaining());
    if (navRes?.errorText) {
      throw new BossCdpError('NAVIGATION_FAILED', String(navRes.errorText));
    }

    // Wait for domcontentloaded event or readyState !== 'loading'.
    const pollReady = async () => {
      while (Date.now() < deadline) {
        if (this.disconnected) throw new BossCdpError('CHROME_CDP_DISCONNECTED');
        try {
          const stateRes = await this.sendCdp(
            'Runtime.evaluate',
            {
              expression: '({ href: String(location.href || ""), ready: String(document.readyState || "") })',
              returnByValue: true,
            },
            sessionId,
            Math.min(1500, remaining()),
          );
          const val = stateRes?.result?.value;
          if (val && typeof val.href === 'string') {
            if (val.href && val.href !== 'about:blank' && val.ready !== 'loading') {
              return val.href;
            }
          }
        } catch (err) {
          if (err instanceof BossCdpError && err.code === 'CHROME_CDP_DISCONNECTED') throw err;
        }
        await new Promise(r => setTimeout(r, 80));
      }
      return null;
    };

    const fired = await Promise.race([
      domWait.then(ok => (ok ? '__DOM_LOADED__' : null)),
      pollReady(),
    ]);

    let finalUrl = typeof fired === 'string' && fired !== '__DOM_LOADED__' ? fired : '';
    if (!finalUrl) {
      try {
        const hrefRes = await this.sendCdp(
          'Runtime.evaluate',
          { expression: 'String(location.href || "")', returnByValue: true },
          sessionId,
          Math.min(2000, remaining()),
        );
        finalUrl = String(hrefRes?.result?.value || '');
      } catch {
        finalUrl = this.targetUrls.get(tid) || url;
      }
    }
    if (!finalUrl || finalUrl === 'about:blank') {
      if (Date.now() >= deadline) throw new BossCdpError('BOSS_PAGE_TIMEOUT');
      finalUrl = url;
    }
    if (!isAllowedMainFrameUrl(finalUrl, this.testOrigin)) {
      throw new BossCdpError('UNAUTHORIZED_NAVIGATION');
    }
    this.targetUrls.set(tid, finalUrl);
    return { url: finalUrl };
  }

  async evaluate(script, args = [], timeoutMs = 10000, targetId = null) {
    const { targetId: tid, sessionId } = this._resolveTarget(targetId, { allowReadonly: true });
    const knownUrl = this.targetUrls.get(tid) || '';
    if (knownUrl && knownUrl !== 'about:blank' && !isAllowedMainFrameUrl(knownUrl, this.testOrigin)) {
      throw new BossCdpError('UNAUTHORIZED_NAVIGATION');
    }

    const argsJson = JSON.stringify(Array.isArray(args) ? args : []);
    const expression = `(async () => {
      const __url = String(location.href || '');
      const __fn = (${script});
      const __value = await __fn(...${argsJson});
      return { __url, __value };
    })()`;

    const res = await this.sendCdp(
      'Runtime.evaluate',
      { expression, returnByValue: true, awaitPromise: true },
      sessionId,
      timeoutMs,
    );
    if (res?.exceptionDetails) {
      throw new BossCdpError('RUNTIME_EXCEPTION');
    }
    const payload = res?.result?.value;
    if (!payload || typeof payload !== 'object' || typeof payload.__url !== 'string') {
      throw new BossCdpError('CDP_PROTOCOL_ERROR');
    }
    if (payload.__url !== 'about:blank' && !isAllowedMainFrameUrl(payload.__url, this.testOrigin)) {
      throw new BossCdpError('UNAUTHORIZED_NAVIGATION');
    }
    this.targetUrls.set(tid, payload.__url);
    return { url: payload.__url, value: payload.__value };
  }

  async clickAt(x, y, targetId = null) {
    const { sessionId } = this._resolveTarget(targetId, { allowReadonly: false });
    const cx = Number(x);
    const cy = Number(y);
    if (!Number.isFinite(cx) || !Number.isFinite(cy)) {
      throw new BossCdpError('CDP_PROTOCOL_ERROR');
    }
    await this.sendCdp(
      'Input.dispatchMouseEvent',
      { type: 'mouseMoved', x: cx, y: cy, button: 'none', buttons: 0 },
      sessionId,
      3000,
    );
    await this.sendCdp(
      'Input.dispatchMouseEvent',
      { type: 'mousePressed', x: cx, y: cy, button: 'left', buttons: 1, clickCount: 1 },
      sessionId,
      3000,
    );
    await this.sendCdp(
      'Input.dispatchMouseEvent',
      { type: 'mouseReleased', x: cx, y: cy, button: 'left', buttons: 0, clickCount: 1 },
      sessionId,
      3000,
    );
    return { clicked: true };
  }

  async insertText(text, targetId = null) {
    const { sessionId } = this._resolveTarget(targetId, { allowReadonly: false });
    await this.sendCdp('Input.insertText', { text: String(text ?? '') }, sessionId, 5000);
    return { inserted: true };
  }

  async pressKey(key, targetId = null) {
    const { sessionId } = this._resolveTarget(targetId, { allowReadonly: false });
    if (key === 'Backspace') {
      const base = { key: 'Backspace', code: 'Backspace', windowsVirtualKeyCode: 8, nativeVirtualKeyCode: 8 };
      await this.sendCdp('Input.dispatchKeyEvent', { ...base, type: 'rawKeyDown' }, sessionId, 3000);
      await this.sendCdp('Input.dispatchKeyEvent', { ...base, type: 'keyUp' }, sessionId, 3000);
      return { pressed: key };
    }
    if (key === 'Enter') {
      const base = { key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 };
      await this.sendCdp('Input.dispatchKeyEvent', { ...base, type: 'rawKeyDown', text: '\r' }, sessionId, 3000);
      await this.sendCdp('Input.dispatchKeyEvent', { ...base, type: 'char', text: '\r' }, sessionId, 3000);
      await this.sendCdp('Input.dispatchKeyEvent', { ...base, type: 'keyUp' }, sessionId, 3000);
      return { pressed: key };
    }
    if (key === 'SelectAll') {
      const base = {
        key: 'a',
        code: 'KeyA',
        windowsVirtualKeyCode: 65,
        nativeVirtualKeyCode: 65,
        modifiers: 2,
        commands: ['selectAll'],
      };
      await this.sendCdp('Input.dispatchKeyEvent', { ...base, type: 'rawKeyDown' }, sessionId, 3000);
      await this.sendCdp('Input.dispatchKeyEvent', { ...base, type: 'keyUp' }, sessionId, 3000);
      return { pressed: key };
    }
    if (key === 'Space') {
      const base = { key: ' ', code: 'Space', windowsVirtualKeyCode: 32, nativeVirtualKeyCode: 32 };
      await this.sendCdp('Input.dispatchKeyEvent', { ...base, type: 'keyDown', text: ' ' }, sessionId, 3000);
      await this.sendCdp('Input.dispatchKeyEvent', { ...base, type: 'keyUp' }, sessionId, 3000);
      return { pressed: key };
    }
    throw new BossCdpError('CDP_PROTOCOL_ERROR', `unsupported key: ${key}`);
  }

  _waitFileChooser(sessionId, timeoutMs = 3000) {
    let done = false;
    let timer = null;
    let resolveFn = null;
    const finish = payload => {
      if (done) return;
      done = true;
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
      const current = this.fileChooserWaiters.get(sessionId);
      if (current) {
        const next = current.filter(fn => fn !== finish);
        if (next.length) this.fileChooserWaiters.set(sessionId, next);
        else this.fileChooserWaiters.delete(sessionId);
      }
      if (resolveFn) resolveFn(payload);
    };
    const promise = new Promise(resolve => {
      resolveFn = resolve;
      const bounded = Math.max(100, Math.min(15000, Number.isFinite(timeoutMs) ? timeoutMs : 3000));
      timer = setTimeout(() => finish(null), bounded);
      const list = this.fileChooserWaiters.get(sessionId) || [];
      list.push(finish);
      this.fileChooserWaiters.set(sessionId, list);
    });
    return { promise, cancel: () => finish(null) };
  }

  async chooseFileViaClick(x, y, files, timeoutMs = 3000, targetId = null) {
    const { targetId: resolvedTargetId, sessionId } = this._resolveTarget(targetId, { allowReadonly: false });
    const cx = Number(x);
    const cy = Number(y);
    if (!Number.isFinite(cx) || !Number.isFinite(cy) || !Array.isArray(files) || files.length === 0) {
      throw new BossCdpError('CDP_PROTOCOL_ERROR');
    }
    let interceptEnabled = false;
    let waiter = null;
    try {
      await this.sendCdp('Page.setInterceptFileChooserDialog', { enabled: true }, sessionId, 3000);
      interceptEnabled = true;
      waiter = this._waitFileChooser(sessionId, timeoutMs);
      await this.clickAt(cx, cy, resolvedTargetId);
      const event = await waiter.promise;
      const backendNodeId =
        event && Number.isSafeInteger(event.backendNodeId) && event.backendNodeId > 0
          ? event.backendNodeId
          : null;
      if (!backendNodeId) {
        return { chosen: false, reason: 'FILE_CHOOSER_NOT_OPENED' };
      }
      await this.sendCdp(
        'DOM.setFileInputFiles',
        { backendNodeId, files: files.map(f => String(f)) },
        sessionId,
        5000,
      );
      return { chosen: true, backend_node_id: backendNodeId };
    } finally {
      if (waiter) waiter.cancel();
      if (interceptEnabled) {
        try {
          await this.sendCdp('Page.setInterceptFileChooserDialog', { enabled: false }, sessionId, 2000);
        } catch {
          // Best-effort cleanup so file-chooser interception is never left enabled.
        }
      }
    }
  }

  async setFileInput(selector, files, targetId = null, index = 0) {
    const { sessionId } = this._resolveTarget(targetId, { allowReadonly: false });
    if (typeof selector !== 'string' || !selector || !Array.isArray(files) || files.length === 0) {
      throw new BossCdpError('CDP_PROTOCOL_ERROR');
    }
    const idx = Number.isInteger(index) && index >= 0 ? index : 0;
    const doc = await this.sendCdp('DOM.getDocument', { depth: -1, pierce: true }, sessionId, 5000);
    const rootId = doc?.root?.nodeId;
    if (!rootId) throw new BossCdpError('IMAGE_INPUT_MISSING');
    let nodeId = null;
    if (idx > 0) {
      const queried = await this.sendCdp(
        'DOM.querySelectorAll',
        { nodeId: rootId, selector },
        sessionId,
        5000,
      );
      const nodeIds = Array.isArray(queried?.nodeIds) ? queried.nodeIds : [];
      nodeId = nodeIds[idx] ?? null;
    } else {
      const queried = await this.sendCdp(
        'DOM.querySelector',
        { nodeId: rootId, selector },
        sessionId,
        5000,
      );
      nodeId = queried?.nodeId ?? null;
    }
    if (!nodeId) throw new BossCdpError('IMAGE_INPUT_MISSING');
    await this.sendCdp(
      'DOM.setFileInputFiles',
      { nodeId, files: files.map(f => String(f)) },
      sessionId,
      5000,
    );
    return { set: true, node_id: nodeId };
  }

  async _waitTargetAbsent(targetId, timeoutMs = 1000) {
    const end = Date.now() + timeoutMs;
    while (this.ws && this.ws.readyState === 1 && Date.now() < end) {
      try {
        const { targets } = await this.listTargets();
        if (!targets.some(t => t.targetId === targetId)) return true;
      } catch {
        return false;
      }
      await new Promise(r => setTimeout(r, 30));
    }
    return false;
  }

  async closeOwned() {
    if (this.closed) {
      return { closed_targets: [], blanked_targets: [], detached_targets: [], transport_closed: true };
    }
    this.closing = true;
    const closedTargets = [];
    const blankedTargets = [];
    const detachedTargets = [];

    if (this.ws && this.ws.readyState === 1) {
      let livePageIds = new Set();
      try {
        const { targets } = await this.listTargets();
        livePageIds = new Set(targets.map(t => t.targetId));
      } catch {
        livePageIds = new Set();
      }

      for (const tid of [...this.ownedTargets].reverse()) {
        if (!livePageIds.has(tid)) continue;
        const sid = this.sessions.get(tid);
        if (livePageIds.size > 1) {
          if (sid) {
            try {
              await this.sendCdp('Page.stopLoading', {}, sid, 800);
            } catch {
              // Best effort.
            }
          }
          try {
            await this.sendCdp('Target.closeTarget', { targetId: tid }, null, 1500);
            await this._waitTargetAbsent(tid, 1000);
            closedTargets.push(tid);
            livePageIds.delete(tid);
          } catch {
            // Best effort.
          }
        } else {
          // Last surviving tab in Chrome: NEVER call Target.closeTarget; navigate to about:blank instead.
          let navSid = sid;
          if (!navSid) {
            try {
              navSid = await this._attachTarget(tid, { enableDomains: false });
            } catch {
              navSid = null;
            }
          }
          if (navSid) {
            try {
              await this.sendCdp('Page.stopLoading', {}, navSid, 800);
            } catch {
              // Best effort.
            }
            try {
              await this.sendCdp('Page.navigate', { url: 'about:blank' }, navSid, 1500);
              blankedTargets.push(tid);
            } catch {
              // Best effort.
            }
          }
        }
      }

      for (const tid of [...this.readonlyTargets]) {
        const sid = this.sessions.get(tid);
        if (!sid) continue;
        try {
          await this.sendCdp('Target.detachFromTarget', { sessionId: sid }, null, 1000);
          detachedTargets.push(tid);
        } catch {
          // Best effort.
        }
      }
    }

    this.ownedTargets.clear();
    this.readonlyTargets.clear();
    this.sessions.clear();
    this.sessionToTarget.clear();
    this.activeTargetId = null;
    this.activeSessionId = null;

    if (this.ws && this.ws.readyState !== 3) {
      await new Promise(resolve => {
        const timer = setTimeout(resolve, 300);
        this.ws.addEventListener(
          'close',
          () => {
            clearTimeout(timer);
            resolve();
          },
          { once: true },
        );
        try {
          this.ws.close();
        } catch {
          clearTimeout(timer);
          resolve();
        }
      });
    }
    this._failAllPending('CHROME_CDP_DISCONNECTED');
    this.closed = true;
    return {
      closed_targets: closedTargets,
      blanked_targets: blankedTargets,
      detached_targets: detachedTargets,
      transport_closed: !this.ws || this.ws.readyState === 3,
    };
  }
}

async function runStdio() {
  const runtime = new BossCdpRuntime();
  let outputBroken = false;
  let ending = false;
  let inFlight = false;
  let buffer = Buffer.alloc(0);

  const sendLine = payload => {
    if (outputBroken) return;
    const raw = JSON.stringify(payload) + '\n';
    if (Buffer.byteLength(raw) > MAX_IPC_BYTES) {
      process.stdout.write(JSON.stringify({ id: payload.id ?? null, error: 'IPC_MESSAGE_SIZE' }) + '\n');
      return;
    }
    process.stdout.write(raw);
  };

  async function shutdown(requestId = null) {
    if (ending) return;
    ending = true;
    const guard = setTimeout(() => process.exit(0), 5000);
    const result = await runtime.closeOwned();
    if (!outputBroken && requestId !== null) {
      await new Promise(resolve => {
        process.stdout.write(JSON.stringify({ id: requestId, result }) + '\n', resolve);
      });
    }
    clearTimeout(guard);
    process.exit(0);
  }

  process.stdin.on('data', chunk => {
    buffer = Buffer.concat([buffer, chunk]);
    if (buffer.length > MAX_IPC_BYTES) {
      shutdown(null);
      return;
    }
    let idx;
    while ((idx = buffer.indexOf(10)) >= 0) {
      const slice = buffer.subarray(0, idx);
      buffer = buffer.subarray(idx + 1);
      if (!slice.length) continue;
      let req;
      try {
        req = JSON.parse(slice.toString('utf8'));
      } catch {
        shutdown(null);
        return;
      }
      if (!req || typeof req !== 'object' || !Number.isSafeInteger(req.id) || typeof req.op !== 'string') {
        shutdown(null);
        return;
      }
      const params = req.params && typeof req.params === 'object' ? req.params : {};
      if (req.op === 'close_owned') {
        shutdown(req.id);
        return;
      }
      if (inFlight || ending) {
        sendLine({ id: req.id, error: 'IPC_PROTOCOL_ERROR' });
        continue;
      }
      inFlight = true;
      (async () => {
        try {
          let result;
          switch (req.op) {
            case 'connect':
              result = await runtime.connect(params.cdp_url, params.test_origin ?? null);
              break;
            case 'list_targets':
              result = await runtime.listTargets();
              break;
            case 'open_tab':
              result = await runtime.openTab();
              break;
            case 'attach_readonly':
              result = await runtime.attachReadonly(params.target_id);
              break;
            case 'adopt_tab':
              result = await runtime.adoptTab(params.target_id, {
                own: params.own !== false,
                closePreviousOwned: Boolean(params.close_previous_owned),
              });
              break;
            case 'switch_target':
              result = await runtime.switchTarget(params.target_id);
              break;
            case 'close_target':
              result = await runtime.closeOwnedTarget(params.target_id);
              break;
            case 'navigate':
              result = await runtime.navigate(params.url, params.timeout_ms, params.target_id ?? null);
              break;
            case 'evaluate':
              result = await runtime.evaluate(
                params.script,
                params.args ?? [],
                params.timeout_ms,
                params.target_id ?? null,
              );
              break;
            case 'click_at':
              result = await runtime.clickAt(params.x, params.y, params.target_id ?? null);
              break;
            case 'insert_text':
              result = await runtime.insertText(params.text, params.target_id ?? null);
              break;
            case 'press_key':
              result = await runtime.pressKey(params.key, params.target_id ?? null);
              break;
            case 'choose_file_via_click':
              result = await runtime.chooseFileViaClick(
                params.x,
                params.y,
                params.files,
                params.timeout_ms ?? 3000,
                params.target_id ?? null,
              );
              break;
            case 'set_file_input':
              result = await runtime.setFileInput(
                params.selector,
                params.files,
                params.target_id ?? null,
                params.index ?? 0,
              );
              break;
            default:
              throw new BossCdpError('IPC_PROTOCOL_ERROR');
          }
          sendLine({ id: req.id, result });
        } catch (err) {
          const code = err instanceof BossCdpError ? err.code : 'NATIVE_RUNTIME_ERROR';
          sendLine({ id: req.id, error: code });
        } finally {
          inFlight = false;
        }
      })();
    }
  });

  process.stdin.on('end', () => shutdown(null));
  process.stdin.on('error', () => shutdown(null));
  process.stdout.on('error', () => {
    outputBroken = true;
    shutdown(null);
  });
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  await runStdio();
}
