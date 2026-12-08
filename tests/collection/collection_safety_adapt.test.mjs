import assert from 'node:assert/strict';
import {test} from 'node:test';
import {NativeCDP, allowed, safeAddress} from '../../backend/collection/connectors/native_cdp_runtime.mjs';

test('safety adaptation distinguishes main subframe unknown identity and different origin', () => {
  for (const [frameId, mainFrame, url, code, kind] of [
    ['main','main','https://www.zhipin.com/web/passport/zp/security.html?token=secret','SAFETY:captcha','main'],
    ['child','main','https://www.zhipin.com/web/passport/zp/security.html?token=secret','SAFETY:verification_unconfirmed','subframe'],
    ['child','main','https://different.test/captcha?token=secret','SAFETY:verification_unconfirmed','subframe'],
    [undefined,'main','https://different.test/verify','SAFETY:verification_unconfirmed','unknown'],
    ['child',null,'https://different.test/verify','SAFETY:verification_unconfirmed','unknown'],
    ['child','main','https://different.test/unapproved','UNAUTHORIZED_NAVIGATION','subframe'],
  ]) {
    const events=[];const c=new NativeCDP(e=>events.push(e));c.origin='https://www.zhipin.com';c.mainFrame=mainFrame;c.phase='detail';
    assert.equal(allowed(url,'Document'),false);
    c.documentRequest(url,frameId);
    assert.equal(c.fatal.code,code);assert.equal(c.firstSignal.frame_kind,kind);
    assert.equal(c.firstSignal.evidence_category,kind==='main'?'main_frame_navigation':'blocked_document_request');
    assert.equal(c.firstSignal.frame_id,frameId||'unknown');assert.equal(c.firstSignal.phase,'detail');
    assert(!JSON.stringify(c.firstSignal).includes('secret'));
    assert.equal(events.filter(e=>e.source==='first_signal').length,1);
  }
});

test('safety adaptation first signal remains bounded redacted and immutable through cleanup', async () => {
  const events=[];const c=new NativeCDP(e=>events.push(e));c.origin='https://www.zhipin.com';c.mainFrame='main';c.phase='list';
  c.target='owned';c.session='session';let sent=0;c.ws={readyState:1,send:()=>sent++};
  c.diagnosticCount=128;
  const pending=c.request('Runtime.evaluate',{},'session',false,1000);
  const rejected=assert.rejects(pending,e=>e.code==='SAFETY:verification_unconfirmed');
  c.documentRequest('https://user:secret@different.test/verify?token=private#secret','child');
  await rejected;
  const original=JSON.stringify(c.firstSignal);
  c.phase='detail';c.navigation('https://www.zhipin.com/captcha');c.freeze('COLLECTION_STOPPED','cleanup_begin');
  assert.equal(JSON.stringify(c.firstSignal),original);
  assert.equal(c.firstSignal.url,'https://different.test/verify');
  assert.equal(events.filter(e=>e.source==='first_signal').length,1);
  assert(!/secret|private|token|user:/.test(original));
  assert(Number.isFinite(Date.parse(c.firstSignal.occurred_at)));
  await assert.rejects(c.request('Runtime.evaluate',{},'session'),/SAFETY:verification_unconfirmed/);
  assert.equal(sent,1);assert.equal(c.pending.size,0);
  assert.equal(safeAddress('https://u:p@example.test/path?key=secret#x'),'https://example.test/path');
  assert(safeAddress('https://example.test/'+'x'.repeat(1000)).length<=384);
  assert.equal(safeAddress('bad'),'invalid');
});

test('safety adaptation visible DOM and body evidence freeze before returning data', async () => {
  for (const signal of ['captcha','login_required','rate_limit','account_abnormal','daily_limit']) {
    const c=new NativeCDP();c.origin='https://www.zhipin.com';c.mainFrame='owned-main';c.phase='detail';c.navigated=true;
    c.request=async()=>({result:{value:{url:'https://www.zhipin.com/job_detail/synthetic.html?token=secret',value:signal}}});
    await assert.rejects(c.evaluate('() => "synthetic"',1000),e=>e.code==='SAFETY:'+signal);
    assert.equal(c.firstSignal.evidence_category,signal==='captcha'?'visible_control':'body_signal');
    assert.equal(c.firstSignal.frame_id,'owned-main');assert.equal(c.firstSignal.frame_kind,'main');
    assert(!c.firstSignal.url.includes('?'));
  }
});
