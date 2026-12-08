import assert from 'node:assert/strict';
import test from 'node:test';

import {
  BossCdpError,
  BossCdpRuntime,
  isAllowedMainFrameUrl,
  validateLoopbackHttp,
  validateLoopbackWs,
} from '../../backend/sending/native_boss_cdp_runtime.mjs';

class MockWebSocket {
  constructor(handler) {
    this.readyState = 1;
    this.listeners = new Map();
    this.sent = [];
    this.closed = false;
    this._handler = handler;
  }

  addEventListener(type, fn, opts = {}) {
    const list = this.listeners.get(type) || [];
    list.push({ fn, once: Boolean(opts.once) });
    this.listeners.set(type, list);
  }

  emit(type, evt = {}) {
    const list = this.listeners.get(type) || [];
    const remaining = [];
    for (const entry of list) {
      entry.fn(evt);
      if (!entry.once) remaining.push(entry);
    }
    this.listeners.set(type, remaining);
  }

  send(raw) {
    const msg = JSON.parse(raw);
    this.sent.push(msg);
    if (this._handler) {
      queueMicrotask(() => {
        const reply = this._handler(msg, this);
        if (reply !== undefined) {
          this.emit('message', { data: JSON.stringify(reply) });
        }
      });
    }
  }

  close() {
    this.closed = true;
    this.readyState = 3;
    queueMicrotask(() => this.emit('close', {}));
  }
}

test('validateLoopbackHttp enforces strict loopback http origin without path/query/userinfo', () => {
  assert.equal(validateLoopbackHttp('http://127.0.0.1:9223').origin, 'http://127.0.0.1:9223');
  assert.equal(validateLoopbackHttp('http://localhost:9223/').origin, 'http://localhost:9223');

  for (const bad of [
    '',
    'https://127.0.0.1:9223',
    'http://example.com:9223',
    'http://127.0.0.1',
    'http://user:pass@127.0.0.1:9223',
    'http://127.0.0.1:9223/json/version',
    'http://127.0.0.1:9223/?x=1',
    'http://127.0.0.1:9223/#hash',
  ]) {
    assert.throws(() => validateLoopbackHttp(bad), err => err instanceof BossCdpError && err.code === 'LOOPBACK_CDP_REQUIRED');
  }
});

test('validateLoopbackWs enforces loopback ws matching port and /devtools/browser/ path', () => {
  const base = validateLoopbackHttp('http://127.0.0.1:9223');
  assert.equal(
    validateLoopbackWs('ws://127.0.0.1:9223/devtools/browser/abc-123_XYZ', base),
    'ws://127.0.0.1:9223/devtools/browser/abc-123_XYZ',
  );
  for (const bad of [
    'wss://127.0.0.1:9223/devtools/browser/abc',
    'ws://127.0.0.1:9224/devtools/browser/abc',
    'ws://example.com:9223/devtools/browser/abc',
    'ws://127.0.0.1:9223/devtools/page/abc',
    'ws://127.0.0.1:9223/devtools/browser/abc?x=1',
  ]) {
    assert.throws(() => validateLoopbackWs(bad, base), err => err instanceof BossCdpError && err.code === 'INVALID_WS_ADDRESS');
  }
});

test('isAllowedMainFrameUrl enforces zhipin.com https or explicit loopback testOrigin', () => {
  assert.equal(isAllowedMainFrameUrl('https://zhipin.com/job_detail/1.html'), true);
  assert.equal(isAllowedMainFrameUrl('https://www.zhipin.com/web/geek/chat'), true);
  assert.equal(isAllowedMainFrameUrl('http://www.zhipin.com/web/geek/chat'), false);
  assert.equal(isAllowedMainFrameUrl('https://evilzhipin.com/web/geek/chat'), false);
  assert.equal(isAllowedMainFrameUrl('https://static.bosszhipin.com/a.html'), false);
  assert.equal(isAllowedMainFrameUrl('https://user@www.zhipin.com/web/geek/chat'), false);
  assert.equal(isAllowedMainFrameUrl('data:text/html,hi'), false);

  assert.equal(isAllowedMainFrameUrl('http://127.0.0.1:18888/job.html', 'http://127.0.0.1:18888'), true);
  assert.equal(isAllowedMainFrameUrl('https://www.zhipin.com/web/geek/chat', 'http://127.0.0.1:18888'), false);
});

test('openTab uses background:true and closeOwned navigates last tab to about:blank instead of closing', async () => {
  const targets = new Map([['owned-1', { targetId: 'owned-1', type: 'page', url: 'about:blank', title: '' }]]);
  const ws = new MockWebSocket(msg => {
    if (msg.method === 'Target.createTarget') {
      assert.equal(msg.params.background, true);
      assert.equal(msg.params.newWindow, undefined);
      return { id: msg.id, result: { targetId: 'owned-1' } };
    }
    if (msg.method === 'Target.attachToTarget') {
      assert.equal(msg.params.flatten, true);
      return { id: msg.id, result: { sessionId: 'sess-1' } };
    }
    if (msg.method === 'Target.getTargets') {
      return { id: msg.id, result: { targetInfos: [...targets.values()] } };
    }
    if (msg.method === 'Page.navigate') {
      const t = targets.get('owned-1');
      if (t) t.url = msg.params.url;
      return { id: msg.id, result: {} };
    }
    return { id: msg.id, result: {} };
  });

  const runtime = new BossCdpRuntime({
    versionFetcher: async () => ({ webSocketDebuggerUrl: 'ws://127.0.0.1:9223/devtools/browser/test-1' }),
    wsFactory: () => ws,
  });
  await runtime.connect('http://127.0.0.1:9223');
  const opened = await runtime.openTab();
  assert.equal(opened.target_id, 'owned-1');

  // Disallowed main-frame navigation must fail closed.
  await assert.rejects(
    () => runtime.navigate('https://evil.example.com/phish'),
    err => err instanceof BossCdpError && err.code === 'UNAUTHORIZED_NAVIGATION',
  );

  // Close owned when livePageCount === 1 MUST NOT call Target.closeTarget; MUST navigate to about:blank.
  const receipt = await runtime.closeOwned();
  assert.deepEqual(receipt.closed_targets, []);
  assert.deepEqual(receipt.blanked_targets, ['owned-1']);
  assert.equal(ws.closed, true);

  const methods = ws.sent.map(m => m.method);
  assert.equal(methods.includes('Target.closeTarget'), false);
  assert.equal(methods.includes('Browser.close'), false);
  assert.equal(methods.includes('Target.setAutoAttach'), false);
  assert.equal(methods.includes('Fetch.enable'), false);
  assert.equal(
    ws.sent.some(m => m.method === 'Network.setCacheDisabled' && m.params?.cacheDisabled === true),
    true,
  );
  assert.equal(
    ws.sent.some(m => m.method === 'Page.navigate' && m.params?.url === 'about:blank'),
    true,
  );
});

test('closeOwned closes extra owned tabs while preserving last surviving tab as about:blank', async () => {
  const targets = new Map();
  let nextId = 0;
  const ws = new MockWebSocket(msg => {
    if (msg.method === 'Target.createTarget') {
      const tid = `owned-${++nextId}`;
      targets.set(tid, { targetId: tid, type: 'page', url: 'about:blank', title: '' });
      return { id: msg.id, result: { targetId: tid } };
    }
    if (msg.method === 'Target.attachToTarget') {
      return { id: msg.id, result: { sessionId: `sess-${msg.params.targetId}` } };
    }
    if (msg.method === 'Target.getTargets') {
      return { id: msg.id, result: { targetInfos: [...targets.values()] } };
    }
    if (msg.method === 'Target.closeTarget') {
      targets.delete(msg.params.targetId);
      return { id: msg.id, result: { success: true } };
    }
    return { id: msg.id, result: {} };
  });

  const runtime = new BossCdpRuntime({
    versionFetcher: async () => ({ webSocketDebuggerUrl: 'ws://127.0.0.1:9223/devtools/browser/test-2' }),
    wsFactory: () => ws,
  });
  await runtime.connect('http://127.0.0.1:9223');
  await runtime.openTab();
  await runtime.openTab();
  const receipt = await runtime.closeOwned();
  assert.deepEqual(receipt.closed_targets, ['owned-2']);
  assert.deepEqual(receipt.blanked_targets, ['owned-1']);
  assert.equal(targets.size, 1);
});

test('attachReadonly blocks mutations and only detaches on closeOwned without closing user tab', async () => {
  const userTarget = { targetId: 'user-chat', type: 'page', url: 'https://www.zhipin.com/web/geek/chat', title: 'Chat' };
  const ws = new MockWebSocket(msg => {
    if (msg.method === 'Target.getTargets') {
      return { id: msg.id, result: { targetInfos: [userTarget] } };
    }
    if (msg.method === 'Target.attachToTarget') {
      return { id: msg.id, result: { sessionId: 'sess-readonly' } };
    }
    return { id: msg.id, result: {} };
  });

  const runtime = new BossCdpRuntime({
    versionFetcher: async () => ({ webSocketDebuggerUrl: 'ws://127.0.0.1:9223/devtools/browser/test-3' }),
    wsFactory: () => ws,
  });
  await runtime.connect('http://127.0.0.1:9223');
  await runtime.attachReadonly('user-chat');

  await assert.rejects(
    () => runtime.navigate('https://www.zhipin.com/web/geek/job'),
    err => err instanceof BossCdpError && err.code === 'READONLY_TARGET_MUTATION_FORBIDDEN',
  );
  await assert.rejects(
    () => runtime.clickAt(10, 10),
    err => err instanceof BossCdpError && err.code === 'READONLY_TARGET_MUTATION_FORBIDDEN',
  );
  await assert.rejects(
    () => runtime.insertText('hi'),
    err => err instanceof BossCdpError && err.code === 'READONLY_TARGET_MUTATION_FORBIDDEN',
  );
  await assert.rejects(
    () => runtime.chooseFileViaClick(10, 10, ['/tmp/a.png'], 200),
    err => err instanceof BossCdpError && err.code === 'READONLY_TARGET_MUTATION_FORBIDDEN',
  );

  const receipt = await runtime.closeOwned();
  assert.deepEqual(receipt.closed_targets, []);
  assert.deepEqual(receipt.blanked_targets, []);
  assert.deepEqual(receipt.detached_targets, ['user-chat']);
  const methods = ws.sent.map(m => m.method);
  assert.equal(methods.includes('Target.detachFromTarget'), true);
  assert.equal(methods.includes('Target.closeTarget'), false);
  assert.equal(methods.includes('Page.navigate'), false);
  assert.equal(methods.includes('Network.setCacheDisabled'), false);
});

test('WebSocket disconnect immediately rejects all pending RPCs with CHROME_CDP_DISCONNECTED', async () => {
  const ws = new MockWebSocket(msg => {
    if (msg.method === 'Target.getTargets') {
      // Simulate sudden Chrome disconnect before replying.
      setTimeout(() => {
        ws.readyState = 3;
        ws.emit('close', {});
      }, 15);
      return undefined;
    }
    return { id: msg.id, result: {} };
  });

  const runtime = new BossCdpRuntime({
    versionFetcher: async () => ({ webSocketDebuggerUrl: 'ws://127.0.0.1:9223/devtools/browser/test-4' }),
    wsFactory: () => ws,
  });
  await runtime.connect('http://127.0.0.1:9223');
  const start = Date.now();
  await assert.rejects(
    () => runtime.listTargets(),
    err => err instanceof BossCdpError && err.code === 'CHROME_CDP_DISCONNECTED',
  );
  assert.ok(Date.now() - start < 1000, 'Disconnect failure must be sub-second');
});

test('chooseFileViaClick intercepts Page.fileChooserOpened, sets files by backendNodeId, and disables intercept in finally', async () => {
  const targets = new Map([['owned-fc-1', { targetId: 'owned-fc-1', type: 'page', url: 'about:blank', title: '' }]]);
  const ws = new MockWebSocket((msg, sock) => {
    if (msg.method === 'Target.createTarget') {
      return { id: msg.id, result: { targetId: 'owned-fc-1' } };
    }
    if (msg.method === 'Target.attachToTarget') {
      return { id: msg.id, result: { sessionId: 'sess-fc-1' } };
    }
    if (msg.method === 'Target.getTargets') {
      return { id: msg.id, result: { targetInfos: [...targets.values()] } };
    }
    if (msg.method === 'Input.dispatchMouseEvent' && msg.params?.type === 'mouseReleased') {
      setTimeout(() => {
        sock.emit('message', {
          data: JSON.stringify({
            method: 'Page.fileChooserOpened',
            sessionId: 'sess-fc-1',
            params: { frameId: 'frame-1', mode: 'selectSingle', backendNodeId: 4242 },
          }),
        });
      }, 10);
      return { id: msg.id, result: {} };
    }
    return { id: msg.id, result: {} };
  });

  const runtime = new BossCdpRuntime({
    versionFetcher: async () => ({ webSocketDebuggerUrl: 'ws://127.0.0.1:9223/devtools/browser/test-fc-1' }),
    wsFactory: () => ws,
  });
  await runtime.connect('http://127.0.0.1:9223');
  await runtime.openTab();

  const res = await runtime.chooseFileViaClick(120, 240, ['/abs/resume-1.png'], 1000);
  assert.deepEqual(res, { chosen: true, backend_node_id: 4242 });
  assert.equal(runtime.fileChooserWaiters.size, 0);

  const interceptCalls = ws.sent.filter(m => m.method === 'Page.setInterceptFileChooserDialog');
  assert.deepEqual(
    interceptCalls.map(m => m.params.enabled),
    [true, false],
  );
  const setFilesCall = ws.sent.find(m => m.method === 'DOM.setFileInputFiles');
  assert.ok(setFilesCall);
  assert.equal(setFilesCall.params.backendNodeId, 4242);
  assert.deepEqual(setFilesCall.params.files, ['/abs/resume-1.png']);

  await runtime.closeOwned();
});

test('chooseFileViaClick timeout returns chosen:false cleanly and always disables intercept in finally', async () => {
  const targets = new Map([['owned-fc-2', { targetId: 'owned-fc-2', type: 'page', url: 'about:blank', title: '' }]]);
  const ws = new MockWebSocket(msg => {
    if (msg.method === 'Target.createTarget') {
      return { id: msg.id, result: { targetId: 'owned-fc-2' } };
    }
    if (msg.method === 'Target.attachToTarget') {
      return { id: msg.id, result: { sessionId: 'sess-fc-2' } };
    }
    if (msg.method === 'Target.getTargets') {
      return { id: msg.id, result: { targetInfos: [...targets.values()] } };
    }
    return { id: msg.id, result: {} };
  });

  const runtime = new BossCdpRuntime({
    versionFetcher: async () => ({ webSocketDebuggerUrl: 'ws://127.0.0.1:9223/devtools/browser/test-fc-2' }),
    wsFactory: () => ws,
  });
  await runtime.connect('http://127.0.0.1:9223');
  await runtime.openTab();

  const res = await runtime.chooseFileViaClick(50, 60, ['/abs/resume-1.png'], 120);
  assert.deepEqual(res, { chosen: false, reason: 'FILE_CHOOSER_NOT_OPENED' });
  assert.equal(runtime.fileChooserWaiters.size, 0);

  const interceptCalls = ws.sent.filter(m => m.method === 'Page.setInterceptFileChooserDialog');
  assert.deepEqual(
    interceptCalls.map(m => m.params.enabled),
    [true, false],
  );
  assert.equal(
    ws.sent.some(m => m.method === 'DOM.setFileInputFiles'),
    false,
  );

  await runtime.closeOwned();
});

test('setFileInput with positive index targets exact input via DOM.querySelectorAll', async () => {
  const targets = new Map([['owned-idx-1', { targetId: 'owned-idx-1', type: 'page', url: 'about:blank', title: '' }]]);
  const ws = new MockWebSocket(msg => {
    if (msg.method === 'Target.createTarget') {
      return { id: msg.id, result: { targetId: 'owned-idx-1' } };
    }
    if (msg.method === 'Target.attachToTarget') {
      return { id: msg.id, result: { sessionId: 'sess-idx-1' } };
    }
    if (msg.method === 'Target.getTargets') {
      return { id: msg.id, result: { targetInfos: [...targets.values()] } };
    }
    if (msg.method === 'DOM.getDocument') {
      return { id: msg.id, result: { root: { nodeId: 1 } } };
    }
    if (msg.method === 'DOM.querySelectorAll') {
      return { id: msg.id, result: { nodeIds: [101, 202] } };
    }
    return { id: msg.id, result: {} };
  });

  const runtime = new BossCdpRuntime({
    versionFetcher: async () => ({ webSocketDebuggerUrl: 'ws://127.0.0.1:9223/devtools/browser/test-idx-1' }),
    wsFactory: () => ws,
  });
  await runtime.connect('http://127.0.0.1:9223');
  await runtime.openTab();

  const res = await runtime.setFileInput("input[type='file']", ['/abs/resume-2.png'], null, 1);
  assert.deepEqual(res, { set: true, node_id: 202 });
  const setFilesCall = ws.sent.find(m => m.method === 'DOM.setFileInputFiles');
  assert.equal(setFilesCall.params.nodeId, 202);
  await runtime.closeOwned();
});
