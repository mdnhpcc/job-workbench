import assert from 'node:assert/strict';
import { test } from 'node:test';
import fs from 'node:fs';
import path from 'node:path';
import http from 'node:http';
import { createHash } from 'node:crypto';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import {
  NativeCDP, NativeError, allowed, endpoint, isReusableListUrl, wsAddress, protocolResult, evaluated,
  liepinSafetyPath, isDebugPortUrl, isLiepinAllowedDocument, isLiepinAllowedDetailUrl,
  sanitizeLiepinPath, buildLiepinNavigationDiagnostic,
  job51SafetyPath, isJob51AllowedDocument,
  zhilianSafetyPath, isZhilianAllowedDocument, isZhilianAllowedDetailUrl,
  selectAllKeyDescriptor, buildControlledInputScript,
  WS_HANDSHAKE_TIMEOUT_MS, EVALUATE_MAX_TIMEOUT_MS, ATTACH_RETRY_ATTEMPTS, ATTACH_RETRY_DELAY_MS,
} from '../../backend/collection/connectors/native_cdp_runtime.mjs';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

test('finite policy, endpoint, redaction and ownership checks', async () => {
  for (const p of ['/web/geek/job', '/web/geek/jobs', '/job_detail/a-1.html']) assert(allowed('https://www.zhipin.com'+p, 'Document'));
  assert(allowed('https://www.zhipin.com/wapi/zpgeek/search/joblist.json', 'XHR', 'POST'));
  for (const kind of ['Script', 'Stylesheet', 'Font', 'Image']) assert(allowed('https://static.zhipin.com/a', kind));
  for (const [url,type,method] of [
    ['https://www.zhipin.com/unknown','Document','GET'],
    ['https://evil.test/a','Script','GET'],
    ['https://static.zhipin.com/a','Fetch','GET'],
    ['https://img.bosszhipin.com/a','Image','POST'],
    ['https://www.zhipin.com/wapi/zpgeek/search/joblist.json/other','XHR','POST'],
    ['https://www.zhipin.com/wapi/zpgeek/search/joblist.json','Document','POST'],
    ['https://www.zhipin.com/chat','Fetch','POST'],
  ]) assert(!allowed(url,type,method));
  for (const raw of ['http://evil.test:1','https://127.0.0.1:1','http://user@127.0.0.1:1','http://127.0.0.1:1/x','http://127.0.0.1','http://127.0.0.1:1/?x=1']) assert.throws(() => endpoint(raw));
  const base=endpoint('http://127.0.0.1:1234');
  assert.equal(wsAddress('ws://localhost:1234/devtools/browser/abc',base),'ws://localhost:1234/devtools/browser/abc');
  for (const raw of ['ws://127.0.0.1:1235/devtools/browser/a','ws://127.0.0.1:1234/devtools/page/a','ws://127.0.0.1:1234/devtools/browser/a?token=secret']) assert.throws(() => wsAddress(raw,base));
  assert.throws(() => protocolResult({error:{message:'Execution context was destroyed SECRET'}}), e => e.message==='CONTEXT_DESTROYED');
  assert.throws(() => evaluated({exceptionDetails:{text:'SECRET'}}),e=>e.message==='RUNTIME_EXCEPTION');
  const c=new NativeCDP(); c.target='owned'; c.session='session';
  await assert.rejects(c.request('Target.closeTarget',{targetId:'other'}),/TARGET_OWNERSHIP/);
  await assert.rejects(c.request('Runtime.evaluate',{},'other'),/SESSION_OWNERSHIP/);
});

test('runtime exception diagnostics', () => {
  const secret = 'synthetic-secret';
  const raw = {
    text: secret,
    url: 'https://example.invalid/' + secret,
    scriptId: secret,
    stackTrace: {callFrames: [{functionName: secret}]},
  };
  const cases = [
    [
      {exception: {className: 'TypeError', description: secret, value: secret}, lineNumber: 0, columnNumber: 42},
      {type: 'TypeError', line: 0, column: 42},
    ],
    [
      {exception: {className: secret}, lineNumber: -1, columnNumber: 1.5},
      {type: 'unknown'},
    ],
    [
      {lineNumber: String(12), columnNumber: Number.MAX_SAFE_INTEGER + 1},
      {type: 'unknown'},
    ],
  ];
  for (const [details, expected] of cases) {
    assert.throws(() => evaluated({exceptionDetails: {...raw, ...details}}), error => {
      assert(error instanceof NativeError);
      assert.equal(error.message, 'RUNTIME_EXCEPTION');
      const serialized = JSON.stringify(error);
      assert(!serialized.includes(secret));
      assert.deepEqual(JSON.parse(serialized), {code: 'RUNTIME_EXCEPTION', runtime_exception: expected});
      return true;
    });
  }
});

test('BOSS security page freezes as verification without permitting navigation', async () => {
  const security = 'https://www.zhipin.com/web/passport/zp/security.html';
  for (const url of [security, security+'?token=synthetic']) {
    assert.equal(allowed(url,'Document'),false);
    const c=new NativeCDP();c.origin='https://www.zhipin.com';c.target='owned';c.session='session';
    let sent=0;c.ws={readyState:1,send:()=>sent++};
    const business=c.request('Runtime.evaluate',{},'session',false,500);
    const rejected=assert.rejects(business,e=>e.code==='SAFETY:captcha');
    c.navigation(url);
    await rejected;
    assert.equal(c.fatal.code,'SAFETY:captcha');assert.equal(c.pending.size,0);
    await assert.rejects(c.request('Runtime.evaluate',{},'session'),e=>e.code==='SAFETY:captcha');
    assert.equal(sent,1,'safety freeze prevents subsequent business commands');
    await assert.rejects(c.navigate(url),e=>e.code==='UNAUTHORIZED_NAVIGATION');
  }
  for (const url of [
    'https://evil.test/web/passport/zp/security.html',
    'http://www.zhipin.com/web/passport/zp/security.html',
    security+'/other',
    'https://www.zhipin.com/unknown-security',
    'https://user@www.zhipin.com/web/passport/zp/security.html',
  ]) {
    const c=new NativeCDP();c.origin='https://www.zhipin.com';
    assert.equal(allowed(url,'Document'),false);
    c.navigation(url);assert.equal(c.fatal.code,'UNAUTHORIZED_NAVIGATION');
  }
});

test('actual native runtime permits natural WS and blocks other HTTP/POST, preserving user tab', {timeout:25000}, async () => {
  const runtime=process.env.JOB_WORKBENCH_RUNTIME_ROOT;
  assert(runtime && path.resolve(runtime).startsWith(path.join(root,'work')+path.sep));
  const profile=fs.mkdtempSync(path.join(runtime,'native-policy-'));
  let upgrades=0, forbiddenHits=0, posts=0, forbiddenDocuments=0; const sockets=new Set();
  const denied=http.createServer((req,res)=>{ forbiddenHits++;res.end('forbidden'); });
  await new Promise(r=>denied.listen(0,'127.0.0.1',r));
  const server=http.createServer((req,res)=>{
    if(req.method==='POST') posts++;
    if(req.url==='/unknown-document'){forbiddenDocuments++;res.end('forbidden synthetic document');return;}
    if(req.url==='/allowed.js'){res.setHeader('Content-Type','text/javascript');res.end('window.syntheticStatic=true');return;}
    if(req.url==='/allowed.css'){res.setHeader('Content-Type','text/css');res.end('body { color: black; }');return;}
    res.setHeader('Content-Type','text/html');
    const forbidden=`http://127.0.0.1:${denied.address().port}`;
    res.end(`<head><script src="/allowed.js"></script><link rel="stylesheet" href="/allowed.css">
      <script src="${forbidden}/denied.js"></script><link rel="stylesheet" href="${forbidden}/denied.css">
      <style>@font-face{font-family:synthetic;src:url('${forbidden}/font.woff2')}body{font-family:synthetic}</style></head>
      <body><img src="/allowed.png"><img src="${forbidden}/denied.png"><div id="state">pending</div><script>
      const ws=new WebSocket('ws://127.0.0.1:${server.address().port}/socket');
      ws.onopen=()=>document.querySelector('#state').innerText='opened';
      fetch('http://127.0.0.1:${denied.address().port}/unknown').catch(()=>{});
      fetch('/not-authorized',{method:'POST',body:'synthetic'}).catch(()=>{});
    </script></body>`);
  });
  server.on('upgrade',(req,socket)=>{
    upgrades++;sockets.add(socket);socket.on('close',()=>sockets.delete(socket));
    const accept=createHash('sha1').update(req.headers['sec-websocket-key']+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
    socket.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`);
  });
  await new Promise(r=>server.listen(0,'127.0.0.1',r));
  const chrome=spawn(path.join(root,'work/environment/browsers/chromium-1243/chrome-win64/chrome.exe'),[
    `--user-data-dir=${profile}`,'--remote-debugging-port=0','--headless=new','--no-first-run','--no-sandbox',
    '--disable-background-networking','--disable-component-update','--disable-sync','--disable-default-apps',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost','about:blank',
  ],{windowsHide:true,stdio:'ignore'});
  const events=[];const c=new NativeCDP(e=>events.push(e));
  console.log(JSON.stringify({stage:'spawn',utc:new Date().toISOString(),node_pid:process.pid,chrome_pid:chrome.pid,profile}));
  const hard=setTimeout(()=>{chrome.kill();for(const s of sockets)s.destroy();server.closeAllConnections();denied.closeAllConnections();process.exit(2);},23000);
  try {
    const active=path.join(profile,'DevToolsActivePort');const deadline=Date.now()+10000;
    while(!fs.existsSync(active)&&Date.now()<deadline) await pause(50);
    assert(fs.existsSync(active));
    const port=fs.readFileSync(active,'utf8').split(/\r?\n/)[0];
    const cdp=`http://127.0.0.1:${port}`; const origin=`http://127.0.0.1:${server.address().port}`;
    const before=await (await fetch(cdp+'/json/list')).json();
    await c.init(cdp,origin);
    assert(c.target && c.session);
    await c.navigate(origin+'/web/geek/jobs');
    let state;const ready=Date.now()+3000;
    while(Date.now()<ready){ state=await c.evaluate('() => document.querySelector("#state")?.innerText');if(state==='opened')break;await pause(50); }
    assert.equal(state,'opened');assert.equal(upgrades,1);assert.equal(posts,0);assert.equal(forbiddenHits,0);
    assert(events.filter(e=>e.event==='blocked').length>=2);
    for(const type of ['Script','Stylesheet','Image']) assert(events.some(e=>e.event==='request'&&e.type===type),`allowed ${type}`);
    const matrixEnd=Date.now()+1000;
    const blockedPath = (pathname, method) => events.find(e=>e.event==='blocked' && new URL(e.url).pathname===pathname && e.method===method);
    while((!events.some(e=>e.type==='Font') || !blockedPath('/unknown','GET') || !blockedPath('/not-authorized','POST')) && Date.now()<matrixEnd)await pause(20);
    console.log(JSON.stringify({stage:'http_type_observation',events:events.filter(e=>['request','blocked'].includes(e.event)).map(e=>({decision:e.event,path:new URL(e.url).pathname,method:e.method,type:e.type})),forbidden_server_hits:forbiddenHits,post_server_hits:posts}));
    for(const type of ['Script','Stylesheet','Image','Font']) assert(events.some(e=>e.event==='blocked'&&e.type===type),`blocked ${type}`);
    // Chromium reports these page fetch() calls as XHR in this controlled build.
    // Assert exact denied requests and the observed CDP type, not the JS API name.
    for (const [pathname,method] of [['/unknown','GET'],['/not-authorized','POST']]) {
      const event=blockedPath(pathname,method);
      assert(event && ['XHR','Fetch'].includes(event.type), `blocked ${method} ${pathname} xhr/fetch`);
    }
    assert.equal(forbiddenHits,0);assert.equal(posts,0);
    await assert.rejects(c.navigate(origin+'/unknown'),/UNAUTHORIZED_NAVIGATION/);
    await c.evaluate("() => { const frame=document.createElement('iframe');frame.src='/unknown-document';document.body.append(frame);return true; }").catch(e=>assert.equal(e.code,'UNAUTHORIZED_NAVIGATION'));
    const blockedEnd=Date.now()+1000;
    while(!events.some(e=>e.event==='blocked'&&e.type==='Document')&&Date.now()<blockedEnd)await pause(20);
    assert(events.some(e=>e.event==='blocked'&&e.type==='Document'));
    assert.equal(forbiddenDocuments,0);
    assert.equal(c.firstSignal.evidence_category,'blocked_document_request');
    assert.equal(c.firstSignal.frame_kind,'subframe');
    assert.equal(c.firstSignal.code,'UNAUTHORIZED_NAVIGATION');
    const receipt=await c.close();
    assert.equal(receipt.owned_closed,true);assert.equal(receipt.state,'absent');
    const after=await (await fetch(cdp+'/json/list')).json();
    for(const tab of before) assert(after.some(t=>t.id===tab.id));
    assert(!after.some(t=>t.id===c.target));assert.equal(chrome.exitCode,null);
    console.log(JSON.stringify({stage:'passed',ws_open:true,upgrades,blocked:events.filter(e=>e.event==='blocked').map(e=>({type:e.type,method:e.method})),user_tabs_preserved:true,owned_id:c.target,receipt,remaining_targets:after.map(t=>({id:t.id,type:t.type,url_class:t.url==='about:blank'?'blank':t.url.startsWith('http://127.0.0.1:')?'local_fixture':'other'}))}));
  } finally {
    await c.close();chrome.kill();
    await Promise.race([new Promise(r=>{if(chrome.exitCode!==null)r();else chrome.once('exit',r);}),pause(1000)]);
    for(const socket of sockets)socket.destroy();
    server.closeAllConnections();denied.closeAllConnections();
    await Promise.all([new Promise(r=>server.close(r)),new Promise(r=>denied.close(r))]);
    clearTimeout(hard);console.log('owned fixture cleanup complete');
  }
});

// Small synthetic CDP peer: deterministic late responses and disconnects only.
// It never implements page automation; real DOM/policy tests use owned Chromium.
async function protocolPeer(mode) {
  const commands=[], sockets=new Set(), timers=new Set(); let target=null;
  const server=http.createServer((req,res)=>{
    res.setHeader('Content-Type','application/json');
    res.end(JSON.stringify({webSocketDebuggerUrl:`ws://127.0.0.1:${server.address().port}/devtools/browser/synthetic`}));
  });
  function later(fn,ms){const t=setTimeout(()=>{timers.delete(t);fn();},ms);timers.add(t);}
  server.on('upgrade',(req,socket)=>{
    sockets.add(socket);socket.on('close',()=>sockets.delete(socket));
    const key=createHash('sha1').update(req.headers['sec-websocket-key']+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
    socket.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${key}\r\n\r\n`);
    function send(value){
      if(socket.destroyed)return;
      const body=Buffer.from(JSON.stringify(value));
      const header=body.length<126?Buffer.from([0x81,body.length]):Buffer.from([0x81,126,body.length>>8,body.length&255]);
      socket.write(Buffer.concat([header,body]));
    }
    let buffer=Buffer.alloc(0);
    socket.on('data',chunk=>{
      buffer=Buffer.concat([buffer,chunk]);
      while(buffer.length>=2){
        const opcode=buffer[0]&15;let size=buffer[1]&127,offset=2;
        if(size===126){if(buffer.length<4)return;size=buffer.readUInt16BE(2);offset=4;}
        if(size===127){socket.destroy();return;}
        const masked=!!(buffer[1]&128);const total=offset+(masked?4:0)+size;if(buffer.length<total)return;
        const mask=masked?buffer.subarray(offset,offset+4):null;offset+=masked?4:0;
        const body=Buffer.from(buffer.subarray(offset,total));buffer=buffer.subarray(total);
        if(mask)for(let i=0;i<body.length;i++)body[i]^=mask[i%4];
        if(opcode===8){socket.end(Buffer.from([0x88,0]));continue;}
        if(opcode!==1)continue;
        let msg;try{msg=JSON.parse(body);}catch{socket.destroy();return;}
        commands.push({method:msg.method,targetId:msg.params?.targetId,sessionId:msg.sessionId});
        const answer=result=>send({id:msg.id,result});
        if(msg.method==='Target.createTarget'){
          const create=()=>{target='owned-synthetic';answer({targetId:target});};
          if(mode==='late')later(create,3150);else create();
        } else if(msg.method==='Target.attachToTarget'){
          if(mode==='init_fail')send({id:msg.id,error:{message:'synthetic attach failure'}});
          else if(mode==='attach_wait')later(()=>answer({sessionId:'owned-session'}),1500);
          else answer({sessionId:'owned-session'});
        } else if(msg.method==='Target.closeTarget'){assert.equal(msg.params.targetId,target);target=null;answer({success:true});}
        else if(msg.method==='Target.getTargetInfo'){
          if(target)answer({targetInfo:{targetId:target,type:'page'}});else send({id:msg.id,error:{message:'No target with given id found'}});
        } else if(msg.method==='Page.enable' && mode==='disconnect'){socket.destroy();}
        else answer({});
      }
    });
  });
  await new Promise(r=>server.listen(0,'127.0.0.1',r));
  return {url:`http://127.0.0.1:${server.address().port}`,commands,
    stop:async()=>{for(const t of timers)clearTimeout(t);for(const socket of sockets)socket.destroy();server.closeAllConnections();await new Promise(r=>server.close(r));}};
}

test('late create, failed initialization and disconnect report exact cleanup state', {timeout:16000},async()=>{
  for(const mode of ['late','init_fail','disconnect']){
    const peer=await protocolPeer(mode);const c=new NativeCDP();
    try{
      await assert.rejects(c.init(peer.url),mode==='late'?/CDP_TIMEOUT/:mode==='disconnect'?/CDP_DISCONNECTED/:/CDP_PROTOCOL_ERROR/);
      const receipt=await c.close();
      if(mode==='disconnect'){
        assert.equal(receipt.owned_closed,null);assert.equal(receipt.state,'unknown');
      }else{
        assert.equal(receipt.target_id,'owned-synthetic');assert.equal(receipt.owned_closed,true);assert.equal(receipt.state,'absent');
        assert.equal(peer.commands.filter(x=>x.method==='Target.closeTarget').length,1);
      }
      assert(!peer.commands.some(x=>['Browser.close','Target.getTargets'].includes(x.method)));
      assert(!peer.commands.some(x=>x.method==='Page.navigate'));
      console.log(JSON.stringify({stage:'synthetic_lifecycle',mode,receipt}));
    }finally{await c.close();await peer.stop();}
  }
});

test('cancel while create or attach is pending never continues business initialization', {timeout:11000},async()=>{
  for(const mode of ['late','attach_wait']){
    const peer=await protocolPeer(mode);const c=new NativeCDP();
    const starting=c.init(peer.url).catch(e=>e.code);
    try{
      const end=Date.now()+1000;
      const wanted=mode==='late'?'Target.createTarget':'Target.attachToTarget';
      while(!peer.commands.some(x=>x.method===wanted)&&Date.now()<end)await pause(10);
      assert(peer.commands.some(x=>x.method===wanted));
      const receipt=await c.close();await starting;
      assert.equal(receipt.owned_closed,true);
      assert(!peer.commands.some(x=>['Page.enable','Page.navigate'].includes(x.method)));
      if(mode==='late')assert(!peer.commands.some(x=>x.method==='Target.attachToTarget'));
    }finally{await c.close();await peer.stop();}
  }
});

test('null, nonobject and oversized stdio frames use bounded owned cleanup', {timeout:15000},async()=>{
  const runtime=path.join(root,'backend/collection/connectors/native_cdp_runtime.mjs');
  for(const malformed of ['null\n','[]\n','"synthetic"\n','x'.repeat(2*1024*1024+1)]){
    const peer=await protocolPeer('normal');
    const child=spawn(process.execPath,[runtime],{stdio:['pipe','pipe','ignore'],windowsHide:true});
    let out='';child.stdout.on('data',b=>out+=b);child.stdin.on('error',()=>{});
    const hard=setTimeout(()=>child.kill(),6000);
    try{
      child.stdin.write(JSON.stringify({id:1,op:'init',params:{cdp_url:peer.url}})+'\n');
      const end=Date.now()+2000;
      while(!out.includes('"connected":true')&&Date.now()<end)await pause(10);
      assert(out.includes('"connected":true'));
      child.stdin.write(malformed);
      await new Promise(r=>{if(child.exitCode!==null)r();else child.once('exit',r);});
      const records=out.trim().split('\n').map(s=>JSON.parse(s));
      const terminal=records.find(x=>x.event==='closed');
      assert(terminal && terminal.result.owned_closed===true && terminal.result.state==='absent');
      assert(['IPC_PROTOCOL_ERROR','IPC_MESSAGE_SIZE'].includes(terminal.error));
      assert.equal(child.exitCode,0);
      assert.equal(peer.commands.filter(x=>x.method==='Target.closeTarget').length,1);
    }finally{clearTimeout(hard);if(child.exitCode===null)child.kill();await peer.stop();}
  }
});

test('only a live owned target and Page session permit the navigation-context read retry',async()=>{
  const ambiguous={error:{message:'Inspected target navigated or closed'}};
  assert.throws(()=>protocolResult(ambiguous,'Runtime.evaluate'),e=>e.code==='CONTEXT_NAVIGATION_CANDIDATE');
  assert.throws(()=>protocolResult(ambiguous,'Page.navigate'),e=>e.code==='TARGET_CLOSED');
  for(const mode of ['live','closed','missing','session_lost','safety']){
    const c=new NativeCDP();c.target='owned';c.session='session';c.origin='http://127.0.0.1:1234';c.navigated=true;
    const calls=[];
    c.request=async(method,params,sid,cleanup,timeout)=>{
      calls.push({method,sid,target:params.targetId,timeout});
      if(method==='Runtime.evaluate')throw new NativeError(mode==='closed'?'TARGET_CLOSED':'CONTEXT_NAVIGATION_CANDIDATE');
      if(method==='Target.getTargetInfo'){
        assert.equal(params.targetId,'owned');
        if(mode==='missing')throw new NativeError('TARGET_MISSING');
        return {targetInfo:{targetId:'owned',type:'page'}};
      }
      assert.equal(method,'Page.getFrameTree');assert.equal(sid,'session');
      if(mode==='session_lost')throw new NativeError('TARGET_CLOSED');
      return {frameTree:{frame:{id:'main',url:c.origin+(mode==='safety'?'/captcha/verify':'/web/geek/jobs')}}};
    };
    const expected={live:'CONTEXT_DESTROYED',closed:'TARGET_CLOSED',missing:'TARGET_MISSING',session_lost:'TARGET_CLOSED',safety:'SAFETY:captcha'}[mode];
    await assert.rejects(c.evaluate('() => 1',1000),e=>e.code===expected);
    assert.equal(calls.filter(x=>x.method==='Runtime.evaluate').length,1,'runtime never replays the business script');
    assert(!calls.some(x=>['Page.navigate','Target.closeTarget'].includes(x.method)));
    assert.equal(calls.length,mode==='closed'?1:mode==='missing'?2:3);
    for(let i=1;i<calls.length;i++)assert(calls[i].timeout<=calls[i-1].timeout,'same non-resetting deadline');
  }
});

test('late business freeze cannot reject precise cleanup pending',async()=>{
  const c=new NativeCDP();c.target='owned';c.session='session';c.ws={readyState:1,send:()=>{}};
  const cleanup=c.request('Target.getTargetInfo',{targetId:'owned'},null,true,500);
  const business=c.request('Runtime.evaluate',{},'session',false,500);
  const rejected=assert.rejects(business,/CDP_POLICY_ERROR/);
  c.freeze('CDP_POLICY_ERROR','fetch_disposition');
  await rejected;
  assert.equal(c.pending.size,1);
  const [id,p]=[...c.pending][0];
  assert.equal(p.method,'Target.getTargetInfo');assert.equal(p.cleanup,true);
  clearTimeout(p.timer);c.pending.delete(id);p.resolve({targetInfo:{targetId:'owned'}});
  assert.equal((await cleanup).targetInfo.targetId,'owned');
});

test('isReusableListUrl and preserved close strictly reject safety/foreign URLs and fatal stops', async () => {
  assert.equal(isReusableListUrl('https://www.zhipin.com/web/geek/job?query=Python&city=101280100'), true);
  assert.equal(isReusableListUrl('https://www.zhipin.com/web/geek/jobs?query=Python'), true);
  assert.equal(isReusableListUrl('https://www.zhipin.com/job_detail/abc.html'), false);
  assert.equal(isReusableListUrl('https://www.zhipin.com/web/passport/zp/security.html'), false);
  assert.equal(isReusableListUrl('https://www.zhipin.com/web/geek/job/captcha'), false);
  assert.equal(isReusableListUrl('https://evil.test/web/geek/job?query=Python'), false);

  // Healthy keepTarget=true detaches cleanly without closing target
  const c1 = new NativeCDP();
  c1.target = 'owned-keep';
  c1.session = 'sess-keep';
  const calls1 = [];
  c1.ws = { readyState: 1, addEventListener: (_e, fn) => setTimeout(fn, 0), close() { this.readyState = 3; } };
  c1.request = async method => { calls1.push(method); return {}; };
  const receipt1 = await c1.close(true);
  assert.equal(receipt1.owned_closed, true);
  assert.equal(receipt1.target_preserved, true);
  assert.equal(receipt1.state, 'preserved');
  assert(!calls1.includes('Target.closeTarget'));
  assert(calls1.includes('Fetch.disable'));
  assert(calls1.includes('Target.detachFromTarget'));

  // Safety-frozen fatal state MUST close target even if keepTarget=true is requested
  const c2 = new NativeCDP();
  c2.target = 'owned-fatal';
  c2.session = 'sess-fatal';
  c2.fatal = new NativeError('SAFETY:captcha');
  const calls2 = [];
  c2.ws = { readyState: 1, addEventListener: (_e, fn) => setTimeout(fn, 0), close() { this.readyState = 3; } };
  c2.request = async method => {
    calls2.push(method);
    if (method === 'Target.closeTarget') return { success: true };
    if (method === 'Target.getTargetInfo') throw new NativeError('TARGET_MISSING');
    return {};
  };
  const receipt2 = await c2.close(true);
  assert.equal(receipt2.owned_closed, true);
  assert.equal(receipt2.state, 'absent');
  assert(calls2.includes('Target.closeTarget'));
});

test('liepin site_profile policy: dual subdomains, CDN/XHR pass-through, debug-port block, and 6-field sanitized diagnostic', () => {
  const origin = 'https://www.liepin.com';
  // Document allowlist: www zhaopin + www/wow job/<positive-digits>.shtml & a/<positive-digits>.shtml
  assert.equal(allowed('https://www.liepin.com/zhaopin/?key=Python&city=050020&dq=050020&currentPage=0', 'Document', 'GET', origin, 'liepin', 9223), true);
  assert.equal(allowed('https://www.liepin.com/job/19600001.shtml', 'Document', 'GET', origin, 'liepin', 9223), true);
  assert.equal(allowed('https://www.liepin.com/a/86145311.shtml', 'Document', 'GET', origin, 'liepin', 9223), true);
  assert.equal(allowed('https://wow.liepin.com/job/19600001.shtml', 'Document', 'GET', origin, 'liepin', 9223), true);
  assert.equal(allowed('https://wow.liepin.com/a/86145311.shtml', 'Document', 'GET', origin, 'liepin', 9223), true);
  assert.equal(allowed('https://wow.liepin.com/zhaopin/?key=Python', 'Document', 'GET', origin, 'liepin', 9223), false);
  assert.equal(allowed('https://www.liepin.com/job/0.shtml', 'Document', 'GET', origin, 'liepin', 9223), false);
  assert.equal(allowed('https://www.liepin.com/a/0.shtml', 'Document', 'GET', origin, 'liepin', 9223), false);
  assert.equal(allowed('https://www.liepin.com/company/12345/', 'Document', 'GET', origin, 'liepin', 9223), false);
  assert.equal(allowed('https://evil.test/job/19600001.shtml', 'Document', 'GET', origin, 'liepin', 9223), false);
  assert.equal(allowed('https://evil.test/a/86145311.shtml', 'Document', 'GET', origin, 'liepin', 9223), false);
  assert.equal(allowed('https://user:secret@www.liepin.com/job/19600001.shtml', 'Document', 'GET', origin, 'liepin', 9223), false);

  // CDN, SPA XHR/Fetch, and external non-document resources are never blocked
  assert.equal(allowed('https://api-c.liepin.com/api/com.liepin.searchfront4c.pc-search-job', 'XHR', 'POST', origin, 'liepin', 9223), true);
  assert.equal(allowed('https://concat.lietou-static.com/fe-c-pc/app.js', 'Script', 'GET', origin, 'liepin', 9223), true);
  assert.equal(allowed('https://image0.lietou-static.com/img/logo.png', 'Image', 'GET', origin, 'liepin', 9223), true);

  // Local CDP debug port is always blocked
  assert.equal(isDebugPortUrl('http://127.0.0.1:9223/json/list', 9223), true);
  assert.equal(isDebugPortUrl('http://localhost:9223/devtools/browser/abc', 9223), true);
  assert.equal(isDebugPortUrl('http://127.0.0.1:8080/api/jobs', 9223), false);
  assert.equal(allowed('http://127.0.0.1:9223/json/list', 'Fetch', 'GET', origin, 'liepin', 9223), false);
  assert.equal(allowed('http://localhost:9223/json/version', 'XHR', 'GET', origin, 'liepin', 9223), false);

  // Detail URL validation permits www <-> wow for the exact same positive ID only (both /job/ and /a/)
  assert.equal(isLiepinAllowedDetailUrl('https://www.liepin.com/job/19600001.shtml', '19600001', origin), true);
  assert.equal(isLiepinAllowedDetailUrl('https://wow.liepin.com/job/19600001.shtml', '19600001', origin), true);
  assert.equal(isLiepinAllowedDetailUrl('https://www.liepin.com/a/86145311.shtml', '86145311', origin), true);
  assert.equal(isLiepinAllowedDetailUrl('https://wow.liepin.com/a/86145311.shtml', '86145311', origin), true);
  assert.equal(isLiepinAllowedDetailUrl('https://www.liepin.com/a/99999999.shtml', '86145311', origin), false);
  assert.equal(isLiepinAllowedDetailUrl('https://wow.liepin.com/job/19600002.shtml', '19600001', origin), false);
  assert.equal(isLiepinAllowedDocument('https://www.liepin.com/a/86145311.shtml', origin), true);
  assert.equal(isLiepinAllowedDocument('https://www.liepin.com/login?next=secret', origin), false);
  assert.equal(sanitizeLiepinPath('https://www.liepin.com/a/86145311.shtml', origin), '/a/86145311.shtml');

  // Safety path classification
  assert.equal(liepinSafetyPath('https://www.liepin.com/login/index'), 'login_required');
  assert.equal(liepinSafetyPath('https://www.liepin.com/signin'), 'login_required');
  assert.equal(liepinSafetyPath('https://passport.liepin.com/passport/login'), 'login_required');
  assert.equal(liepinSafetyPath('https://www.liepin.com/verify/slider'), 'captcha');
  assert.equal(liepinSafetyPath('https://www.liepin.com/captcha.html'), 'captcha');
  assert.equal(liepinSafetyPath('https://www.liepin.com/security/check'), 'captcha');

  // Sanitized navigation_diagnostic has strictly 6 fields and strips secrets
  const diag = buildLiepinNavigationDiagnostic({
    targetKind: 'detail',
    targetJobId: '19600001',
    navigationStartedAt: '2026-12-26T06:00:00.000Z',
    finalUrl: 'https://user:secret@evil.test/private/secret-token?phone=13800138000#frag',
    stopBranch: 'page_outside_allowlist',
    origin,
  });
  assert.deepEqual(Object.keys(diag).sort(), [
    'final_hostname',
    'final_path',
    'navigation_started_at',
    'stop_branch',
    'target_job_id',
    'target_kind',
  ]);
  assert.equal(diag.final_hostname, 'evil.test');
  assert.equal(diag.final_path, '/[redacted]');
  assert.equal(diag.target_kind, 'detail');
  assert.equal(diag.target_job_id, '19600001');
  assert.equal(diag.stop_branch, 'page_outside_allowlist');
  assert(!JSON.stringify(diag).includes('secret'));
  assert(!JSON.stringify(diag).includes('13800138000'));
  assert.equal(sanitizeLiepinPath('https://www.liepin.com/passport/user-secret-123', origin), '/passport/[redacted]');
});

test('liepin NativeCDP: debug-port-only Fetch, about:blank waiting race, detail tab reuse, frame/loader drift, and multi-tab cleanup', async () => {
  const c = new NativeCDP();
  c.siteProfile = 'liepin';
  c.origin = 'https://www.liepin.com';
  c.debugPort = '9223';
  c.target = 'list-tab';
  c.session = 'list-sess';
  c.creation = 'known';

  // Verify Fetch patterns only target local debug port
  assert.deepEqual(c._liepinFetchPatterns(), [
    { urlPattern: 'http://127.0.0.1:9223/*', requestStage: 'Request' },
    { urlPattern: 'http://localhost:9223/*', requestStage: 'Request' },
  ]);

  // Simulate requests for detail tab creation, about:blank race, www->wow match, loaderId drift, login wall, and dual-tab close
  const calls = [];
  let frameTreeStep = 0;
  let mode = 'about_blank';
  c.ws = { readyState: 1, addEventListener: (_e, fn) => setTimeout(fn, 0), close() { this.readyState = 3; } };
  c.request = async (method, params = {}, sid = null) => {
    calls.push({ method, params, sid });
    if (method === 'Target.createTarget') {
      c.detailTarget = 'detail-tab-1';
      c.detailCreation = 'known';
      c.detailTabCreations += 1;
      return { targetId: 'detail-tab-1' };
    }
    if (method === 'Target.attachToTarget') return { sessionId: 'detail-sess-1' };
    if (method === 'Page.navigate') return { frameId: 'f-detail', loaderId: 'loader-1' };
    if (method === 'Page.getFrameTree') {
      frameTreeStep += 1;
      if (mode === 'about_blank') return { frameTree: { frame: { id: 'f-detail', loaderId: 'loader-0', url: 'about:blank' } } };
      if (mode === 'wow_ok') return { frameTree: { frame: { id: 'f-detail', loaderId: 'loader-1', url: 'https://wow.liepin.com/job/19600001.shtml' } } };
      if (mode === 'loader_drift') {
        return { frameTree: { frame: { id: 'f-detail', loaderId: frameTreeStep % 2 === 1 ? 'loader-1' : 'loader-2', url: 'https://www.liepin.com/job/19600001.shtml' } } };
      }
      if (mode === 'login_wall') return { frameTree: { frame: { id: 'f-detail', loaderId: 'loader-3', url: 'https://www.liepin.com/login?from=job' } } };
      if (mode === 'wrong_id') return { frameTree: { frame: { id: 'f-detail', loaderId: 'loader-4', url: 'https://www.liepin.com/job/99999999.shtml' } } };
    }
    if (method === 'Runtime.evaluate') {
      const url = mode === 'about_blank' ? 'about:blank' : 'https://wow.liepin.com/job/19600001.shtml';
      return { result: { value: { url, value: { ok: true } } } };
    }
    if (method === 'Target.closeTarget') return { success: true };
    if (method === 'Target.getTargetInfo') throw new NativeError('TARGET_MISSING');
    return {};
  };

  // 1. Navigate detail tab (creates single detail tab) & about:blank within deadline returns 'waiting'
  await c.navigate('https://www.liepin.com/job/19600001.shtml', 5000, { tab: 'detail', expected_job_id: '19600001' });
  assert.equal(c.detailTabCreations, 1);
  assert.equal(await c.evaluate('() => ({})', 3000, { tab: 'detail', expected_job_id: '19600001' }), 'waiting');
  assert.equal(c.fatal, null);

  // 2. Second detail navigation reuses the exact same detail tab (no second Target.createTarget)
  mode = 'wow_ok';
  await c.navigate('https://www.liepin.com/job/19600001.shtml', 5000, { tab: 'detail', expected_job_id: '19600001' });
  assert.equal(c.detailTabCreations, 1);
  const okVal = await c.evaluate('() => ({})', 3000, { tab: 'detail', expected_job_id: '19600001' });
  assert.deepEqual(okVal, { ok: true });

  // 3. Frame loaderId drift raises DETAIL_OUTSIDE_ALLOWLIST without freezing session
  mode = 'loader_drift';
  frameTreeStep = 0;
  await assert.rejects(
    c.evaluate('() => ({})', 3000, { tab: 'detail', expected_job_id: '19600001' }),
    e => e.code === 'DETAIL_OUTSIDE_ALLOWLIST' && e.navigation_diagnostic?.stop_branch === 'detail_identity_drift',
  );
  assert.equal(c.fatal, null);

  // 4. Detail redirect to wrong job ID raises DETAIL_OUTSIDE_ALLOWLIST without freezing session
  mode = 'wrong_id';
  await assert.rejects(
    c.evaluate('() => ({})', 3000, { tab: 'detail', expected_job_id: '19600001' }),
    e => e.code === 'DETAIL_OUTSIDE_ALLOWLIST' && e.navigation_diagnostic?.final_path === '/job/99999999.shtml',
  );
  assert.equal(c.fatal, null);

  // 5. Detail login redirect raises DETAIL_LOGIN_WALL without freezing session
  mode = 'login_wall';
  await assert.rejects(
    c.evaluate('() => ({})', 3000, { tab: 'detail', expected_job_id: '19600001' }),
    e => e.code === 'DETAIL_LOGIN_WALL' && e.navigation_diagnostic?.stop_branch === 'login_required',
  );
  assert.equal(c.fatal, null);

  // 6. Close closes BOTH detail tab and list tab and produces self-proving cleanup_receipt
  const receipt = await c.close();
  assert.equal(receipt.owned_closed, true);
  assert.equal(receipt.state, 'absent');
  assert.equal(receipt.detail_tab_creations, 1);
  assert.equal(receipt.managed_targets.length, 2);
  assert.deepEqual(receipt.managed_targets.map(t => [t.role, t.target_id, t.state]), [
    ['detail', 'detail-tab-1', 'absent'],
    ['list', 'list-tab', 'absent'],
  ]);
  const closedIds = calls.filter(x => x.method === 'Target.closeTarget').map(x => x.params.targetId);
  assert.deepEqual(closedIds, ['detail-tab-1', 'list-tab']);
});

test('51job site_profile policy: strict we.51job.com host rule, safety/login path mapping, and debug-port block', () => {
  const origin = 'https://we.51job.com';
  // Production main document allowlist: strictly https://we.51job.com/pc/search
  assert.equal(allowed('https://we.51job.com/pc/search?jobArea=030200&keyword=Python', 'Document', 'GET', origin, '51job', 9223), true);
  assert.equal(isJob51AllowedDocument('https://we.51job.com/pc/search?jobArea=010000', origin), true);
  // Reject cross-subdomain 51job hosts (www.51job.com, jobs.51job.com), HTTP, ports, credentials, foreign hosts
  for (const badDoc of [
    'https://www.51job.com/pc/search?jobArea=030200',
    'https://jobs.51job.com/guangzhou/15400001.html',
    'http://we.51job.com/pc/search?jobArea=030200',
    'https://we.51job.com:8443/pc/search',
    'https://user:pass@we.51job.com/pc/search',
    'https://evil.test/pc/search',
    'https://we.51job.com/other/page',
    'http://127.0.0.1:9223/json/list',
  ]) {
    assert.equal(allowed(badDoc, 'Document', 'GET', origin, '51job', 9223), false, `should reject ${badDoc}`);
  }
  // Same-origin API fetch and static assets allowed; debug port blocked
  assert.equal(allowed('https://we.51job.com/api/job/search-pc?pageNum=1', 'Fetch', 'GET', origin, '51job', 9223), true);
  assert.equal(allowed('http://127.0.0.1:9223/json/version', 'Fetch', 'GET', origin, '51job', 9223), false);
  assert.equal(allowed('http://localhost:9223/devtools/browser/x', 'XHR', 'GET', origin, '51job', 9223), false);

  // Safety & login redirect path mapping
  assert.equal(job51SafetyPath('https://we.51job.com/verify/slider'), 'captcha');
  assert.equal(job51SafetyPath('https://waf.51job.com/challenge'), 'captcha');
  assert.equal(job51SafetyPath('https://we.51job.com/captcha.html'), 'captcha');
  assert.equal(job51SafetyPath('https://login.51job.com/login.php'), 'login_required');
  assert.equal(job51SafetyPath('https://we.51job.com/pc/login?from=search'), 'login_required');

  // Navigation freezes cleanly to SAFETY:captcha / SAFETY:login_required / UNAUTHORIZED_NAVIGATION
  for (const [url, expectedCode] of [
    ['https://we.51job.com/verify/check', 'SAFETY:captcha'],
    ['https://login.51job.com/login', 'SAFETY:login_required'],
    ['https://www.51job.com/pc/search', 'UNAUTHORIZED_NAVIGATION'],
  ]) {
    const c = new NativeCDP();
    c.siteProfile = '51job';
    c.origin = origin;
    c.navigated = true;
    c.navigation(url);
    assert.equal(c.fatal?.code, expectedCode, `expected ${expectedCode} for ${url}`);
  }
});

test('slow-network stability: WS 5s, Evaluate 30s cap, foreground tab option for 51job, and attach 3x retry', { timeout: 12000 }, async () => {
  assert.equal(WS_HANDSHAKE_TIMEOUT_MS, 5000);
  assert.equal(EVALUATE_MAX_TIMEOUT_MS, 30000);
  assert.equal(ATTACH_RETRY_ATTEMPTS, 3);
  assert.equal(ATTACH_RETRY_DELAY_MS, 250);

  // 1. Runtime.evaluate cap allows > 6000ms (e.g. 25000ms) while other methods stay capped at 6000ms
  const origSetTimeout = globalThis.setTimeout;
  const observedDelays = [];
  globalThis.setTimeout = (fn, ms, ...args) => {
    observedDelays.push(ms);
    return origSetTimeout(fn, ms, ...args);
  };
  try {
    const cCap = new NativeCDP();
    cCap.target = 'owned';
    cCap.session = 'sess';
    cCap.ws = { readyState: 1, send: () => {} };
    const pEval = cCap.request('Runtime.evaluate', { expression: '1' }, 'sess', false, 25000);
    const pEvalOver = cCap.request('Runtime.evaluate', { expression: '1' }, 'sess', false, 45000);
    const pOther = cCap.request('Page.getFrameTree', {}, 'sess', false, 25000);
    assert.deepEqual(observedDelays.slice(0, 3), [25000, 30000, 6000]);
    for (const [, pending] of cCap.pending) { clearTimeout(pending.timer); pending.resolve({}); }
    cCap.pending.clear();
    await Promise.all([pEval, pEvalOver, pOther]);
  } finally {
    globalThis.setTimeout = origSetTimeout;
  }

  // 2. Target.attachToTarget retries up to 3x (250ms) and succeeds on attempt 3
  const cRetry = new NativeCDP();
  cRetry.target = 'tab-retry';
  let attachCalls = 0;
  cRetry.request = async method => {
    assert.equal(method, 'Target.attachToTarget');
    attachCalls += 1;
    if (attachCalls < 3) throw new NativeError('CDP_PROTOCOL_ERROR');
    return { sessionId: 'sess-on-third' };
  };
  const sessionId = await cRetry._attachTargetWithRetry('tab-retry', { attempts: 3, delayMs: 10 });
  assert.equal(sessionId, 'sess-on-third');
  assert.equal(attachCalls, 3);

  // 3. _attachTargetWithRetry aborts immediately when closing or fatal (no retries)
  const cAbort = new NativeCDP();
  cAbort.target = 'tab-abort';
  let abortCalls = 0;
  cAbort.request = async () => {
    abortCalls += 1;
    cAbort.closing = true;
    throw new NativeError('CDP_PROTOCOL_ERROR');
  };
  await assert.rejects(
    cAbort._attachTargetWithRetry('tab-abort', { attempts: 3, delayMs: 250 }),
    e => e.code === 'COLLECTION_STOPPED',
  );
  assert.equal(abortCalls, 1);

  // 4. Default background option: false (foreground) for 51job, true for boss/liepin
  const peerServer = async () => {
    const createParams = [];
    const sockets = new Set();
    let target = null;
    const srv = http.createServer((_req, res) => {
      res.setHeader('Content-Type', 'application/json');
      res.end(JSON.stringify({ webSocketDebuggerUrl: `ws://127.0.0.1:${srv.address().port}/devtools/browser/bgtest` }));
    });
    srv.on('upgrade', (req, socket) => {
      sockets.add(socket);
      socket.on('close', () => sockets.delete(socket));
      const key = createHash('sha1').update(req.headers['sec-websocket-key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
      socket.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${key}\r\n\r\n`);
      const send = val => {
        const body = Buffer.from(JSON.stringify(val));
        const hdr = body.length < 126 ? Buffer.from([0x81, body.length]) : Buffer.from([0x81, 126, body.length >> 8, body.length & 255]);
        socket.write(Buffer.concat([hdr, body]));
      };
      let buf = Buffer.alloc(0);
      socket.on('data', chunk => {
        buf = Buffer.concat([buf, chunk]);
        while (buf.length >= 2) {
          const op = buf[0] & 15;
          let sz = buf[1] & 127, off = 2;
          if (sz === 126) { if (buf.length < 4) return; sz = buf.readUInt16BE(2); off = 4; }
          const masked = !!(buf[1] & 128);
          const tot = off + (masked ? 4 : 0) + sz;
          if (buf.length < tot) return;
          const mask = masked ? buf.subarray(off, off + 4) : null;
          off += masked ? 4 : 0;
          const payload = Buffer.from(buf.subarray(off, tot));
          buf = buf.subarray(tot);
          if (mask) for (let i = 0; i < payload.length; i++) payload[i] ^= mask[i % 4];
          if (op === 8) { socket.end(Buffer.from([0x88, 0])); continue; }
          if (op !== 1) continue;
          const msg = JSON.parse(payload);
          if (msg.method === 'Target.createTarget') {
            createParams.push(msg.params);
            target = 'bg-tab-' + createParams.length;
            send({ id: msg.id, result: { targetId: target } });
          } else if (msg.method === 'Target.attachToTarget') {
            send({ id: msg.id, result: { sessionId: 'bg-sess' } });
          } else if (msg.method === 'Target.closeTarget') {
            target = null;
            send({ id: msg.id, result: { success: true } });
          } else if (msg.method === 'Target.getTargetInfo') {
            if (target) send({ id: msg.id, result: { targetInfo: { targetId: target, type: 'page' } } });
            else send({ id: msg.id, error: { message: 'No target with given id found' } });
          } else {
            send({ id: msg.id, result: {} });
          }
        }
      });
    });
    await new Promise(r => srv.listen(0, '127.0.0.1', r));
    return {
      url: `http://127.0.0.1:${srv.address().port}`,
      createParams,
      stop: async () => { for (const s of sockets) s.destroy(); srv.closeAllConnections(); await new Promise(r => srv.close(r)); },
    };
  };

  const peer = await peerServer();
  try {
    const c51 = new NativeCDP();
    await c51.init(peer.url, null, null, '51job');
    assert.equal(c51.origin, 'https://we.51job.com');
    const r51 = await c51.close();
    assert.equal(r51.owned_closed, true);
    assert.equal(r51.state, 'absent');

    const cBoss = new NativeCDP();
    await cBoss.init(peer.url, null, null, 'boss');
    await cBoss.close();

    assert.equal(peer.createParams[0].background, false, '51job defaults to foreground tab');
    assert.equal(peer.createParams[1].background, true, 'boss defaults to background tab');
  } finally {
    await peer.stop();
  }
});

test('zhilian site_profile policy, cross-platform SelectAll modifiers, controlled input/click, and dual-tab timeout/cleanup', async () => {
  const origin = 'https://www.zhaopin.com';

  // 1. Zhilian document allowlist & read-only isolation (supports both legacy /sou/ and new /jobs/ direct search)
  assert.equal(allowed('https://www.zhaopin.com/sou/jl530/', 'Document', 'GET', origin, 'zhilian', 9223), true);
  assert.equal(allowed('https://www.zhaopin.com/sou/jl530/kwABC123/p2', 'Document', 'GET', origin, 'zhilian', 9223), true);
  assert.equal(allowed('https://www.zhaopin.com/jobs/?pageMode=search&jl=763&kw=Python&sl=10001%2C15000&el=4', 'Document', 'GET', origin, 'zhilian', 9223), true);
  assert.equal(allowed('https://zhaopin.com/jobs/?pageMode=search&jl=530&kw=Python', 'Document', 'GET', origin, 'zhilian', 9223), true);
  assert.equal(isZhilianAllowedDocument('https://www.zhaopin.com/jobs/?pageMode=search&jl=763&kw=Python', origin), true);
  assert.equal(isZhilianAllowedDocument('http://127.0.0.1:8765/jobs/?pageMode=search&jl=763&kw=Python', 'http://127.0.0.1:8765'), true);
  assert.equal(allowed('https://sou.zhaopin.com/sou/jl763/', 'Document', 'GET', origin, 'zhilian', 9223), true);
  assert.equal(allowed('https://sou.zhaopin.com/jobs/?pageMode=search&jl=763&kw=Python', 'Document', 'GET', origin, 'zhilian', 9223), false);
  assert.equal(allowed('https://jobs.zhaopin.com/jobs/?pageMode=search&jl=763&kw=Python', 'Document', 'GET', origin, 'zhilian', 9223), false);
  assert.equal(allowed('https://www.zhaopin.com/jobdetail/CC100001J40001.htm', 'Document', 'GET', origin, 'zhilian', 9223), true);
  assert.equal(allowed('https://jobs.zhaopin.com/CC100001J40001.htm', 'Document', 'GET', origin, 'zhilian', 9223), true);
  assert.equal(isZhilianAllowedDetailUrl('https://www.zhaopin.com/jobdetail/CC100001J40001.htm', 'CC100001J40001', origin), true);
  assert.equal(isZhilianAllowedDetailUrl('https://www.zhaopin.com/jobdetail/OTHER.htm', 'CC100001J40001', origin), false);

  for (const badDoc of [
    'https://www.zhaopin.com/passport/login',
    'https://passport.zhaopin.com/login',
    'https://www.zhaopin.com/verify/slider',
    'https://www.zhaopin.com/jobs/verify/slider',
    'https://www.zhaopin.com/jobs/login',
    'https://www.zhaopin.com/chat/123',
    'https://www.zhaopin.com/apply/123',
    'http://www.zhaopin.com/sou/jl530/',
    'http://www.zhaopin.com/jobs/?pageMode=search&jl=530&kw=Python',
    'https://www.zhaopin.com:8443/jobs/?pageMode=search&jl=530&kw=Python',
    'https://user:pass@www.zhaopin.com/sou/jl530/',
    'https://user:pass@www.zhaopin.com/jobs/?pageMode=search&jl=530&kw=Python',
    'https://evil.test/sou/jl530/',
    'https://evil.test/jobs/?pageMode=search&jl=530&kw=Python',
    'http://127.0.0.1:9223/json/list',
  ]) {
    assert.equal(allowed(badDoc, 'Document', 'GET', origin, 'zhilian', 9223), false, `should reject ${badDoc}`);
  }
  assert.equal(allowed('https://img01.zhaopin.cn/app.js', 'Script', 'GET', origin, 'zhilian', 9223), true);
  assert.equal(allowed('http://127.0.0.1:9223/json/version', 'Fetch', 'GET', origin, 'zhilian', 9223), false);

  assert.equal(zhilianSafetyPath('https://www.zhaopin.com/passport/login'), 'login_required');
  assert.equal(zhilianSafetyPath('https://passport.zhaopin.com/account/login'), 'login_required');
  assert.equal(zhilianSafetyPath('https://www.zhaopin.com/verify/check'), 'captcha');
  assert.equal(isZhilianAllowedDocument('https://www.zhaopin.com/sou/jl530/', origin), true);

  // 2. Cross-platform SelectAll modifier mapping: darwin Meta+A (4) vs Windows/Linux Control+A (2)
  const macSel = selectAllKeyDescriptor('darwin');
  assert.equal(macSel.modifiers, 4);
  assert.equal(macSel.key, 'a');
  assert.deepEqual(macSel.commands, ['selectAll']);

  const winSel = selectAllKeyDescriptor('win32');
  assert.equal(winSel.modifiers, 2);
  assert.equal(winSel.key, 'a');
  assert.deepEqual(winSel.commands, ['selectAll']);

  const linuxSel = selectAllKeyDescriptor('linux');
  assert.equal(linuxSel.modifiers, 2);

  // 3. Controlled input script contains native HTMLInputElement.prototype.value setter, input/change events, and real button click
  const scriptSrc = buildControlledInputScript('input[placeholder*="职位"]', 'Python', '.query-search__content-button');
  assert(scriptSrc.includes('HTMLInputElement'));
  assert(scriptSrc.includes("new InputEvent('input'"));
  assert(scriptSrc.includes("new Event('change'"));
  assert(scriptSrc.includes('btn.click()'));

  // 4. NativeCDP.selectAllAndType dispatches exact CDP key events for darwin & win32
  for (const [plat, expectedMod] of [['darwin', 4], ['win32', 2]]) {
    const c = new NativeCDP();
    c.session = 'sess-1';
    const keyCalls = [];
    c.request = async (method, params) => {
      keyCalls.push({ method, params });
      return {};
    };
    const res = await c.selectAllAndType('Python后端', { platform: plat });
    assert.equal(res.modifiers, expectedMod);
    assert.equal(res.typed, 'Python后端');
    assert.equal(keyCalls[0].method, 'Input.dispatchKeyEvent');
    assert.equal(keyCalls[0].params.type, 'rawKeyDown');
    assert.equal(keyCalls[0].params.modifiers, expectedMod);
    assert.equal(keyCalls[1].params.type, 'keyUp');
    assert.equal(keyCalls[1].params.modifiers, expectedMod);
    assert.equal(keyCalls[2].params.key, 'Backspace');
    assert.equal(keyCalls[4].method, 'Input.insertText');
    assert.equal(keyCalls[4].params.text, 'Python后端');
  }

  // 5. fillSearchAndSubmit falls back to CDP selectAllAndType when controlled JS setter does not stick
  const cFill = new NativeCDP();
  cFill.siteProfile = 'zhilian';
  cFill.origin = origin;
  cFill.target = 'zl-list';
  cFill.session = 'zl-sess';
  const fillOps = [];
  let evalStep = 0;
  cFill.evaluate = async (script) => {
    evalStep += 1;
    fillOps.push({ op: 'evaluate', step: evalStep });
    if (evalStep === 1) return { ok: true, reason: '', input_value: 'stale-old-value', clicked: false };
    if (evalStep === 2) return 'Python';
    return { clicked: true, reason: '' };
  };
  cFill.selectAllAndType = async (text, opts) => {
    fillOps.push({ op: 'selectAllAndType', text, platform: opts.platform });
    return { typed: text, modifiers: selectAllKeyDescriptor(opts.platform).modifiers };
  };
  const submitRes = await cFill.fillSearchAndSubmit({
    inputSelector: 'input[placeholder*="职位"]',
    buttonSelector: '.query-search__content-button',
    keyword: 'Python',
    platform: 'darwin',
  });
  assert.equal(submitRes.ok, true);
  assert.equal(submitRes.clicked, true);
  assert.equal(submitRes.used_cdp_fallback, true);
  assert.equal(submitRes.input_value, 'Python');
  assert.equal(fillOps.some(x => x.op === 'selectAllAndType' && x.platform === 'darwin'), true);

  // 6. Zhilian detail-tab timeout emits DETAIL_TIMEOUT without freezing session, and close() closes both tabs
  const cZl = new NativeCDP();
  cZl.siteProfile = 'zhilian';
  cZl.origin = origin;
  cZl.target = 'zl-list-tab';
  cZl.session = 'zl-list-sess';
  cZl.creation = 'known';
  const zlCalls = [];
  cZl.ws = { readyState: 1, addEventListener: (_e, fn) => setTimeout(fn, 0), close() { this.readyState = 3; } };
  cZl.request = async (method, params = {}, sid = null) => {
    zlCalls.push({ method, params, sid });
    if (method === 'Target.createTarget') {
      cZl.detailTarget = 'zl-detail-tab';
      cZl.detailCreation = 'known';
      cZl.detailTabCreations += 1;
      return { targetId: 'zl-detail-tab' };
    }
    if (method === 'Target.attachToTarget') return { sessionId: 'zl-detail-sess' };
    if (method === 'Page.navigate' && sid === 'zl-detail-sess') throw new NativeError('CDP_TIMEOUT');
    if (method === 'Target.closeTarget') return { success: true };
    if (method === 'Target.getTargetInfo') throw new NativeError('TARGET_MISSING');
    return {};
  };
  await assert.rejects(
    cZl.navigate('https://www.zhaopin.com/jobdetail/CC100001.htm', 2000, { tab: 'detail', expected_job_id: 'CC100001' }),
    e => e.code === 'DETAIL_TIMEOUT',
  );
  assert.equal(cZl.fatal, null, 'single detail timeout must NOT freeze session');
  assert.equal(zlCalls.some(x => x.method === 'Page.stopLoading' && x.sid === 'zl-detail-sess'), true);
  const zlReceipt = await cZl.close();
  assert.equal(zlReceipt.owned_closed, true);
  assert.equal(zlReceipt.managed_targets.length, 2);
  assert.deepEqual(zlReceipt.managed_targets.map(t => [t.role, t.target_id, t.state]), [
    ['detail', 'zl-detail-tab', 'absent'],
    ['list', 'zl-list-tab', 'absent'],
  ]);
});

test('P0-4 detail tab reuse slow-network TTFB wait: previousDetailUrl + detailNavCommitted for Liepin and Zhilian', async () => {
  // 1. Liepin: Job 1 commits -> Job 2 navigates -> stale Job 1 URL returns 'waiting' -> Job 2 commits -> real value;
  //    Foreign/login redirect intercepts immediately; past navDeadline returns DETAIL_TIMEOUT without freezing.
  const lp = new NativeCDP();
  lp.siteProfile = 'liepin';
  lp.origin = 'https://www.liepin.com';
  lp.target = 'lp-list';
  lp.session = 'lp-list-sess';
  lp.detailTarget = 'lp-detail';
  lp.detailSession = 'lp-detail-sess';
  lp.detailCreation = 'known';

  let lpFrameUrl = 'https://www.liepin.com/job/19600001.shtml';
  let lpLoaderId = 'loader-1';
  lp.request = async (method) => {
    if (method === 'Page.navigate') return { frameId: 'f-lp', loaderId: lpLoaderId };
    if (method === 'Page.getFrameTree') return { frameTree: { frame: { id: 'f-lp', loaderId: lpLoaderId, url: lpFrameUrl } } };
    if (method === 'Runtime.evaluate') return { result: { value: { url: lpFrameUrl, value: { job: lpFrameUrl } } } };
    return {};
  };

  await lp.navigate('https://www.liepin.com/job/19600001.shtml', 5000, { tab: 'detail', expected_job_id: '19600001' });
  const r1 = await lp.evaluate('() => ({})', 3000, { tab: 'detail', expected_job_id: '19600001' });
  assert.equal(r1.job, 'https://www.liepin.com/job/19600001.shtml');
  assert.equal(lp.lastDetailCommittedUrl, 'https://www.liepin.com/job/19600001.shtml');

  // Navigate to Job 2 while frame.url is still Job 1 (slow TTFB)
  lpLoaderId = 'loader-2';
  await lp.navigate('https://www.liepin.com/job/19600002.shtml', 5000, { tab: 'detail', expected_job_id: '19600002' });
  assert.equal(lp.previousDetailUrl, 'https://www.liepin.com/job/19600001.shtml');
  assert.equal(lp.detailNavCommitted, false);
  const waitRes = await lp.evaluate('() => ({})', 3000, { tab: 'detail', expected_job_id: '19600002' });
  assert.equal(waitRes, 'waiting', 'stale previous detail URL during slow TTFB must return waiting, NOT DETAIL_OUTSIDE_ALLOWLIST');
  assert.equal(lp.fatal, null);

  // Once Job 2 commits, evaluate returns real data
  lpFrameUrl = 'https://www.liepin.com/job/19600002.shtml';
  const r2 = await lp.evaluate('() => ({})', 3000, { tab: 'detail', expected_job_id: '19600002' });
  assert.equal(r2.job, 'https://www.liepin.com/job/19600002.shtml');
  assert.equal(lp.detailNavCommitted, true);

  // Navigate to Job 3: real redirect to foreign URL or login wall is intercepted immediately (not treated as waiting)
  lpLoaderId = 'loader-3';
  await lp.navigate('https://www.liepin.com/job/19600003.shtml', 5000, { tab: 'detail', expected_job_id: '19600003' });
  lpFrameUrl = 'https://evil.test/phish';
  await assert.rejects(
    lp.evaluate('() => ({})', 3000, { tab: 'detail', expected_job_id: '19600003' }),
    e => e.code === 'DETAIL_OUTSIDE_ALLOWLIST',
  );
  assert.equal(lp.fatal, null);

  // Navigate to Job 4: if stuck on previousDetailUrl past navDeadline, throw non-fatal DETAIL_TIMEOUT
  lp.lastDetailCommittedUrl = 'https://www.liepin.com/job/19600002.shtml';
  lpFrameUrl = 'https://www.liepin.com/job/19600002.shtml';
  await lp.navigate('https://www.liepin.com/job/19600004.shtml', 5000, { tab: 'detail', expected_job_id: '19600004' });
  lp.detailNavigationDeadline = Date.now() - 1;
  await assert.rejects(
    lp.evaluate('() => ({})', 3000, { tab: 'detail', expected_job_id: '19600004' }),
    e => e.code === 'DETAIL_TIMEOUT',
  );
  assert.equal(lp.fatal, null);

  // 2. Zhilian classic detail reuse: same slow TTFB wait + immediate foreign/login intercept + expired DETAIL_TIMEOUT
  const zl = new NativeCDP();
  zl.siteProfile = 'zhilian';
  zl.origin = 'https://www.zhaopin.com';
  zl.target = 'zl-list';
  zl.session = 'zl-list-sess';
  zl.detailTarget = 'zl-detail';
  zl.detailSession = 'zl-detail-sess';
  zl.detailCreation = 'known';

  let zlFrameUrl = 'https://www.zhaopin.com/jobdetail/CC100001.htm';
  zl.request = async (method) => {
    if (method === 'Page.navigate') return { frameId: 'f-zl', loaderId: 'zl-l1' };
    if (method === 'Page.getFrameTree') return { frameTree: { frame: { id: 'f-zl', loaderId: 'zl-l1', url: zlFrameUrl } } };
    if (method === 'Runtime.evaluate') return { result: { value: { url: zlFrameUrl, value: { ok: zlFrameUrl } } } };
    return {};
  };

  await zl.navigate('https://www.zhaopin.com/jobdetail/CC100001.htm', 5000, { tab: 'detail', expected_job_id: 'CC100001' });
  assert.equal((await zl.evaluate('() => ({})', 3000, { tab: 'detail', expected_job_id: 'CC100001' })).ok, zlFrameUrl);

  await zl.navigate('https://www.zhaopin.com/jobdetail/CC100002.htm', 5000, { tab: 'detail', expected_job_id: 'CC100002' });
  assert.equal(await zl.evaluate('() => ({})', 3000, { tab: 'detail', expected_job_id: 'CC100002' }), 'waiting');
  assert.equal(zl.fatal, null);

  zlFrameUrl = 'https://www.zhaopin.com/jobdetail/CC100002.htm';
  assert.equal((await zl.evaluate('() => ({})', 3000, { tab: 'detail', expected_job_id: 'CC100002' })).ok, zlFrameUrl);

  // Expired deadline while stuck on stale URL -> DETAIL_TIMEOUT (not DETAIL_OUTSIDE_ALLOWLIST)
  await zl.navigate('https://www.zhaopin.com/jobdetail/CC100003.htm', 5000, { tab: 'detail', expected_job_id: 'CC100003' });
  zl.detailNavigationDeadline = Date.now() - 1;
  await assert.rejects(
    zl.evaluate('() => ({})', 3000, { tab: 'detail', expected_job_id: 'CC100003' }),
    e => e.code === 'DETAIL_TIMEOUT',
  );
  assert.equal(zl.fatal, null);

  // Real redirect to login page freezes immediately even before navDeadline
  await zl.navigate('https://www.zhaopin.com/jobdetail/CC100004.htm', 5000, { tab: 'detail', expected_job_id: 'CC100004' });
  zlFrameUrl = 'https://www.zhaopin.com/passport/login';
  await assert.rejects(
    zl.evaluate('() => ({})', 3000, { tab: 'detail', expected_job_id: 'CC100004' }),
    e => e.code === 'SAFETY:login_required',
  );
  assert.equal(zl.fatal?.code, 'SAFETY:login_required');
});

test('P0-5 soft_safety_return returns signal without freezing, while default mode freezes immediately across BOSS/Liepin/Zhilian', async () => {
  // 1. BOSS
  const boss = new NativeCDP();
  boss.origin = 'https://www.zhipin.com';
  boss.target = 'b-t'; boss.session = 'b-s'; boss.mainFrame = 'b-f'; boss.navigated = true;
  boss.request = async () => ({ result: { value: { url: 'https://www.zhipin.com/web/geek/job', value: 'rate_limit' } } });
  assert.equal(await boss.evaluate('() => "rate_limit"', 1000, { soft_safety_return: true }), 'rate_limit');
  assert.equal(boss.fatal, null);
  await assert.rejects(boss.evaluate('() => "rate_limit"', 1000), e => e.code === 'SAFETY:rate_limit');
  assert.equal(boss.fatal?.code, 'SAFETY:rate_limit');

  // 2. Liepin list & detail
  const lpList = new NativeCDP();
  lpList.siteProfile = 'liepin'; lpList.origin = 'https://www.liepin.com';
  lpList.target = 'lp-t'; lpList.session = 'lp-s'; lpList.mainFrame = 'lp-f'; lpList.navigated = true;
  lpList.request = async () => ({ result: { value: { url: 'https://www.liepin.com/zhaopin/?key=Python', value: 'captcha' } } });
  assert.equal(await lpList.evaluate('() => "captcha"', 1000, { tab: 'list', soft_safety_return: true }), 'captcha');
  assert.equal(lpList.fatal, null);
  await assert.rejects(lpList.evaluate('() => "captcha"', 1000, { tab: 'list' }), e => e.code === 'SAFETY:captcha');
  assert.equal(lpList.fatal?.code, 'SAFETY:captcha');

  const lpDetail = new NativeCDP();
  lpDetail.siteProfile = 'liepin'; lpDetail.origin = 'https://www.liepin.com';
  lpDetail.target = 'lp-t'; lpDetail.session = 'lp-s';
  lpDetail.detailTarget = 'lp-dt'; lpDetail.detailSession = 'lp-ds';
  lpDetail.request = async (method) => {
    if (method === 'Page.getFrameTree') return { frameTree: { frame: { id: 'f-d', loaderId: 'l1', url: 'https://www.liepin.com/job/19600001.shtml' } } };
    return { result: { value: { url: 'https://www.liepin.com/job/19600001.shtml', value: 'login_required' } } };
  };
  assert.equal(
    await lpDetail.evaluate('() => "login_required"', 1000, { tab: 'detail', expected_job_id: '19600001', soft_safety_return: true }),
    'login_required',
  );
  assert.equal(lpDetail.fatal, null);
  await assert.rejects(
    lpDetail.evaluate('() => "login_required"', 1000, { tab: 'detail', expected_job_id: '19600001' }),
    e => e.code === 'DETAIL_LOGIN_WALL',
  );
  assert.equal(lpDetail.fatal, null);

  // 3. Zhilian list
  const zl = new NativeCDP();
  zl.siteProfile = 'zhilian'; zl.origin = 'https://www.zhaopin.com';
  zl.target = 'zl-t'; zl.session = 'zl-s'; zl.mainFrame = 'zl-f'; zl.navigated = true;
  zl.request = async () => ({ result: { value: { url: 'https://www.zhaopin.com/sou/jl530/', value: 'login_required' } } });
  assert.equal(await zl.evaluate('() => "login_required"', 1000, { tab: 'list', soft_safety_return: true }), 'login_required');
  assert.equal(zl.fatal, null);
  await assert.rejects(zl.evaluate('() => "login_required"', 1000, { tab: 'list' }), e => e.code === 'SAFETY:login_required');
  assert.equal(zl.fatal?.code, 'SAFETY:login_required');
});

test('P1-9 Liepin and Zhilian detail CDP_TIMEOUT converts to non-fatal DETAIL_TIMEOUT with Page.stopLoading', async () => {
  // 1. Liepin navigate(tab='detail') CDP_TIMEOUT -> stopLoading + DETAIL_TIMEOUT (no freeze)
  const lpNav = new NativeCDP();
  lpNav.siteProfile = 'liepin'; lpNav.origin = 'https://www.liepin.com';
  lpNav.target = 'lp-l'; lpNav.session = 'lp-ls';
  lpNav.detailTarget = 'lp-d'; lpNav.detailSession = 'lp-ds';
  const lpNavCalls = [];
  lpNav.request = async (method, _params, sid) => {
    lpNavCalls.push({ method, sid });
    if (method === 'Page.navigate') throw new NativeError('CDP_TIMEOUT');
    return {};
  };
  await assert.rejects(
    lpNav.navigate('https://www.liepin.com/job/19600001.shtml', 2000, { tab: 'detail', expected_job_id: '19600001' }),
    e => e.code === 'DETAIL_TIMEOUT',
  );
  assert.equal(lpNav.fatal, null);
  assert.equal(lpNavCalls.some(x => x.method === 'Page.stopLoading' && x.sid === 'lp-ds'), true);

  // 2. Liepin _evaluateLiepin(tab='detail') Page.getFrameTree & Runtime.evaluate CDP_TIMEOUT -> DETAIL_TIMEOUT
  for (const failMethod of ['Page.getFrameTree', 'Runtime.evaluate']) {
    const lpEval = new NativeCDP();
    lpEval.siteProfile = 'liepin'; lpEval.origin = 'https://www.liepin.com';
    lpEval.target = 'lp-l'; lpEval.session = 'lp-ls';
    lpEval.detailTarget = 'lp-d'; lpEval.detailSession = 'lp-ds';
    const evalCalls = [];
    lpEval.request = async (method, _params, sid) => {
      evalCalls.push({ method, sid });
      if (method === failMethod) throw new NativeError('CDP_TIMEOUT');
      if (method === 'Page.getFrameTree') return { frameTree: { frame: { id: 'f1', loaderId: 'l1', url: 'https://www.liepin.com/job/19600001.shtml' } } };
      return {};
    };
    await assert.rejects(
      lpEval.evaluate('() => ({})', 2000, { tab: 'detail', expected_job_id: '19600001' }),
      e => e.code === 'DETAIL_TIMEOUT',
    );
    assert.equal(lpEval.fatal, null);
    assert.equal(evalCalls.some(x => x.method === 'Page.stopLoading' && x.sid === 'lp-ds'), true);
  }

  // 3. Zhilian _evaluateZhilian(tab='detail') Page.getFrameTree CDP_TIMEOUT -> stopLoading + DETAIL_TIMEOUT
  const zlEval = new NativeCDP();
  zlEval.siteProfile = 'zhilian'; zlEval.origin = 'https://www.zhaopin.com';
  zlEval.target = 'zl-l'; zlEval.session = 'zl-ls';
  zlEval.detailTarget = 'zl-d'; zlEval.detailSession = 'zl-ds';
  const zlCalls = [];
  zlEval.request = async (method, _params, sid) => {
    zlCalls.push({ method, sid });
    if (method === 'Page.getFrameTree') throw new NativeError('CDP_TIMEOUT');
    return {};
  };
  await assert.rejects(
    zlEval.evaluate('() => ({})', 2000, { tab: 'detail', expected_job_id: 'CC100001' }),
    e => e.code === 'DETAIL_TIMEOUT',
  );
  assert.equal(zlEval.fatal, null);
  assert.equal(zlCalls.some(x => x.method === 'Page.stopLoading' && x.sid === 'zl-ds'), true);
});

test('detailCreation === unknown reports unconfirmed cleanup (owned_closed: null, state: unknown)', async () => {
  for (const profile of ['liepin', 'zhilian']) {
    const c = new NativeCDP();
    c.siteProfile = profile;
    c.target = `${profile}-list`;
    c.session = `${profile}-sess`;
    c.creation = 'known';
    c.detailTarget = null;
    c.detailCreation = 'unknown';
    c.ws = { readyState: 1, addEventListener: (_e, fn) => setTimeout(fn, 0), close() { this.readyState = 3; } };
    c.request = async method => {
      if (method === 'Target.closeTarget') return { success: true };
      if (method === 'Target.getTargetInfo') throw new NativeError('TARGET_MISSING');
      return {};
    };
    const receipt = await c.close();
    assert.equal(receipt.owned_closed, null, `${profile} must not claim owned_closed=true when detailCreation is unknown`);
    assert.equal(receipt.state, 'unknown');
    assert.equal(receipt.managed_targets.some(t => t.role === 'detail' && t.state === 'unknown'), true);
  }
});
