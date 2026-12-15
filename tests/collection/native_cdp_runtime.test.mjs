import assert from 'node:assert/strict';
import { test } from 'node:test';
import fs from 'node:fs';
import path from 'node:path';
import http from 'node:http';
import { createHash } from 'node:crypto';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { NativeCDP, NativeError, allowed, endpoint, isReusableListUrl, wsAddress, protocolResult, evaluated } from '../../backend/collection/connectors/native_cdp_runtime.mjs';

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
