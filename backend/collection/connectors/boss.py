from __future__ import annotations

import json
import time
from collections.abc import Callable
from urllib.parse import urlencode

from backend.collection.cities import SNAPSHOT_CITY_CODE, city_code
from backend.collection.search_filters import selected_filters


UPSTREAM_COMMIT = "bdba43a879ff37e58075fa2767554a4a8529d007"
UPSTREAM_LICENSE = "https://polyformproject.org/licenses/noncommercial/1.0.0/"
FILTER_TITLES = {
    "jobType": "求职类型", "salary": "薪资待遇", "experience": "工作经验",
    "degree": "学历要求", "scale": "公司规模",
}

# Selectively adapted from the fixed upstream commit above; includes safe HR metadata extraction and null guards.
LIST_EXTRACT_SCRIPT = r"""() => {
 try {
  if (!document || !document.documentElement) return [];
  const visible = e => {
    try {
      return Boolean(e && typeof e.getClientRects === 'function' && e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden');
    } catch { return false; }
  };
  const text = e => { try { return e && visible(e) ? String(e.innerText || '').trim() : ''; } catch { return ''; } };
  const cleanSalary = s => /[\uE000-\uF8FF]|[\u{F0000}-\u{10FFFF}]/u.test(s) ? '' : s;
  return Array.from(document.querySelectorAll('[data-job-card], .job-card-wrap')).filter(visible).map(wrap => {
    const fixture = Boolean(wrap && typeof wrap.matches === 'function' && wrap.matches('[data-job-card]'));
    const box = (wrap && wrap.querySelector('.job-card-box')) || wrap;
    if (!box) return {stable_job_id:'', url:'', title:'', company:'', city:'', salary:'', experience:'', education:'', employment_type:'unknown'};
    const name = box.querySelector(fixture ? '[data-title]' : '.job-name');
    const link = fixture ? box.querySelector('a[href]') : (name?.closest?.('a[href]') || box.querySelector('a.job-name[href]'));
    let path = '', id = '';
    try {
      const u = new URL(link?.getAttribute?.('href') || '', location.href);
      const match = u.pathname.match(/^\/job_detail\/([A-Za-z0-9_-]+)\.html$/);
      if (u.origin === location.origin && !u.username && !u.password && match) { path = u.pathname; id = match[1]; }
    } catch {}
    if (fixture && wrap?.dataset?.jobId !== id) id = '';
    const tags = box.querySelectorAll('.tag-list li');
    return {stable_job_id:id, url:path, title:text(name),
      company:text(box.querySelector(fixture ? '[data-company]' : '.company-name, .boss-name')),
      city:text(box.querySelector(fixture ? '[data-city]' : '.company-location')),
      salary:cleanSalary(text(box.querySelector(fixture ? '[data-salary]' : '.job-salary'))),
      experience:text(fixture ? box.querySelector('[data-experience]') : tags[0]),
      education:text(fixture ? box.querySelector('[data-education]') : tags[1]),
      employment_type:fixture ? (wrap?.dataset?.jobType || 'unknown') : 'unknown'};
  });
 } catch { return []; }
}"""
DETAIL_EXTRACT_SCRIPT = r"""() => {
 const emptyResult = () => ({
   raw_text: '',
   acquired_at: new Date().toISOString(),
   salary: '',
   benefits_text: '',
   unavailable_reason: '',
   hr_name: '',
   hr_title: '',
   hr_active: ''
 });
 try {
  if (!document || !document.documentElement) return emptyResult();
  const visible = e => {
    try {
      return Boolean(e && typeof e.getClientRects === 'function' && e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden');
    } catch { return false; }
  };
  const text = e => { try { return e && visible(e) ? String(e.innerText || '').trim() : ''; } catch { return ''; } };
  const heading = Array.from(document.querySelectorAll('.info-primary h1')).find(visible);
  const header = heading?.closest?.('.info-primary');
  const salary = header && Array.from(header.querySelectorAll('.salary')).find(visible);
  const rawText = Array.from(document.querySelectorAll('[data-job-detail], .job-sec-text'))
    .map(text).filter(Boolean).join('\n');
  const excluded = '.job-sec-text, [data-job-detail], .job-boss-info, .boss-info, .sider-boss, .similar-job, .recommend-job, .job-card-wrap, .job-list-box';
  let unavailableReason = '';
  for (const el of document.querySelectorAll('[data-job-status], .job-status, .status-label, .job-banner .status, .btn-startchat, .op-btn-chat')) {
    if (!visible(el) || el.closest?.(excluded)) continue;
    const t = String(el.innerText || '').replace(/\s+/g, ' ').trim();
    if (t && t.length <= 40 && /^(?:该)?(?:职位|岗位)?(?:已关闭|已下线|已停止招聘|已暂停招聘|已失效)$/.test(t)) {
      unavailableReason = 'job_closed';
      break;
    }
  }
  if (!unavailableReason && rawText.replace(/[\W_]+/g, '').length < 20) {
    for (const el of document.querySelectorAll('[data-job-unavailable], .error-content, .empty-box, .job-status, h1, h2, h3, body > div, body > p')) {
      if (!visible(el) || el.closest?.(excluded)) continue;
      const children = Array.from(el.children || []);
      if (children.length > 0 && children.some(c => visible(c))) continue;
      const t = String(el.innerText || '').replace(/\s+/g, ' ').trim();
      if (!t || t.length > 60) continue;
      if (/^(?:该)?(?:职位|岗位)(?:已关闭|已下线|已停止招聘|已暂停招聘|已失效)$/.test(t)) {
        unavailableReason = 'job_closed';
        break;
      }
      if (/^(?:职位不存在|该职位不存在|找不到该网页|找不到资源|页面不存在)$/.test(t)) {
        unavailableReason = 'job_not_found';
        break;
      }
    }
  }
  const uiNoise = /^(?:立即沟通|继续沟通|收藏|举报|举报该职位|分享|微信扫码分享|查看地图|查看全部职位|展开|收起)$/;
  const benefitItems = [];
  const seenBenefits = new Set();
  let benefitChars = 0;
  const pushBenefit = value => {
    const v = String(value || '').replace(/\s+/g, ' ').trim();
    if (!v || v.length > 80 || uiNoise.test(v) || seenBenefits.has(v)) return;
    if (benefitItems.length >= 15 || benefitChars + v.length > 500) return;
    seenBenefits.add(v);
    benefitItems.push(v);
    benefitChars += v.length;
  };
  for (const el of document.querySelectorAll('[data-job-benefits] span, [data-job-benefits] li, [data-job-benefits], .job-tags span, .tag-container-new span, .welfare-tag, .job-benefit span, .company-welfare span')) {
    if (!visible(el) || el.closest?.(excluded)) continue;
    const children = Array.from(el.children || []);
    if (children.length > 0 && children.some(c => visible(c))) continue;
    const t = String(el.innerText || '').trim();
    if (t && t.length <= 30) pushBenefit(t);
  }
  const scheduleRe = /工作时间|休息|双休|单休|大小周|排班|加班|五险|一金|社保|公积金|年假|弹性|补贴|体检|年终|朝九晚六|做五休二/;
  for (const el of document.querySelectorAll('[data-work-time], .work-time, .res-time, .work-schedule, .job-detail-company .info-item, .company-info .info-item')) {
    if (!visible(el) || el.closest?.(excluded)) continue;
    const children = Array.from(el.children || []);
    if (children.length > 0 && children.some(c => visible(c))) continue;
    const t = String(el.innerText || '').trim();
    if (t && t.length >= 2 && t.length <= 80 && scheduleRe.test(t)) pushBenefit(t);
  }
  const activeRe = /(在线|刚刚活跃|今日活跃|本周活跃|本月活跃|半年前活跃|数月前活跃|一年前活跃|[0-9一二两三四五六七八九十]+(?:日|天|周|个?月|年)(?:内|前)活跃)/;
  const activeReGlobal = /(?:在线|刚刚活跃|今日活跃|本周活跃|本月活跃|半年前活跃|数月前活跃|一年前活跃|[0-9一二两三四五六七八九十]+(?:日|天|周|个?月|年)(?:内|前)活跃)/g;
  const readAttrOrText = (selector, attr) => {
    try {
      const el = document.querySelector(selector);
      if (!el) return '';
      const attrVal = String(el.getAttribute?.(attr) || '').trim();
      if (attrVal) return attrVal;
      return text(el);
    } catch { return ''; }
  };
  let hrName = readAttrOrText('[data-hr-name]', 'data-hr-name');
  let hrTitle = readAttrOrText('[data-hr-title]', 'data-hr-title');
  let hrActive = readAttrOrText('[data-hr-active]', 'data-hr-active');
  const bossRoot = document.querySelector('.job-boss-info, .boss-info-wrap, .sider-boss, [data-hr-info]');
  if (!hrActive) {
    const activeScope = bossRoot || document;
    const activeNode = Array.from(activeScope.querySelectorAll('.boss-active-time, .boss-online-tag')).find(visible);
    const activeNodeText = text(activeNode);
    if (activeNodeText) {
      const m = activeNodeText.match(activeRe);
      hrActive = m ? m[1] : activeNodeText.slice(0, 40);
    } else if (bossRoot && visible(bossRoot)) {
      const bossAllText = String(bossRoot.innerText || '').trim();
      const m = bossAllText.match(activeRe);
      if (m) hrActive = m[1];
    }
  }
  if (!hrName && bossRoot) {
    const nameNode = Array.from(bossRoot.querySelectorAll('.name, h2, .boss-name')).find(visible)
      || Array.from(bossRoot.querySelectorAll('span')).find(e => visible(e) && !e.matches?.('.boss-active-time, .boss-online-tag'));
    if (nameNode) {
      let rawName = String(nameNode.innerText || '').replace(/\s+/g, ' ').trim();
      if (!hrActive) {
        const m = rawName.match(activeRe);
        if (m) hrActive = m[1];
      }
      rawName = rawName.replace(activeReGlobal, ' ');
      if (hrActive) rawName = rawName.split(hrActive).join(' ');
      hrName = rawName.replace(/^[\s·•・|/\-—]+|[\s·•・|/\-—]+$/g, '').replace(/\s+/g, ' ').trim().slice(0, 40);
    }
  } else if (hrName) {
    let cleanName = hrName.replace(activeReGlobal, ' ');
    if (hrActive) cleanName = cleanName.split(hrActive).join(' ');
    hrName = cleanName.replace(/^[\s·•・|/\-—]+|[\s·•・|/\-—]+$/g, '').replace(/\s+/g, ' ').trim().slice(0, 40);
  }
  if (!hrTitle && bossRoot) {
    const attrNode = Array.from(bossRoot.querySelectorAll('.boss-info-attr, .boss-title, .info-desc')).find(visible);
    if (attrNode) {
      const rawAttr = String(attrNode.innerText || '').replace(activeReGlobal, ' ').replace(/\s+/g, ' ').trim();
      const parts = rawAttr.split(/[·•・]/).map(s => s.trim()).filter(Boolean);
      hrTitle = (parts.length > 1 ? parts[parts.length - 1] : rawAttr).slice(0, 80);
    }
  }
  return {
    raw_text: rawText,
    acquired_at: new Date().toISOString(),
    salary: text(salary),
    benefits_text: benefitItems.join('；'),
    unavailable_reason: unavailableReason,
    hr_name: hrName,
    hr_title: hrTitle,
    hr_active: hrActive
  };
 } catch {
  return emptyResult();
 }
}"""
EMPTY_LIST_SCRIPT = r"""() => {
 try {
  if (!document || !document.documentElement) return false;
  return Array.from(document.querySelectorAll('[data-search-empty]')).some(e => {
    try {
      return Boolean(e && typeof e.getClientRects === 'function' && e.getClientRects().length
        && /^(暂无相关职位|暂无符合条件的职位|没有找到相关职位)$/.test(String(e.innerText || '').trim()));
    } catch { return false; }
  });
 } catch { return false; }
}"""
LIST_END_SCRIPT = r"""() => {
 try {
  if (!document || !document.documentElement) return false;
  return Array.from(document.querySelectorAll('[data-search-end], [data-search-empty], .job-list-container .no-more, .job-list-container .load-more, .job-list-container .job-list-empty')).some(e => {
    try {
      return Boolean(e && typeof e.getClientRects === 'function' && e.getClientRects().length
        && /^(没有更多了|没有更多职位了|已显示全部职位|暂无相关职位|暂无符合条件的职位|没有找到相关职位)$/.test(String(e.innerText || '').trim()));
    } catch { return false; }
  });
 } catch { return false; }
}"""
SCROLL_LIST_SCRIPT = r"""() => {
 try {
  const node = document?.querySelector?.('.job-list-container');
  if (node && node.scrollHeight > node.clientHeight) {
    let overflowY = '';
    try { overflowY = getComputedStyle(node).overflowY || ''; } catch {}
    if (/auto|scroll/.test(overflowY)) {
      node.scrollTop = node.scrollHeight;
      node.dispatchEvent(new Event('scroll'));
    }
  }
  const bodyH = Number(document?.body?.scrollHeight || 0);
  const docH = Number(document?.documentElement?.scrollHeight || 0);
  window.scrollTo(0, Math.max(bodyH, docH));
  window.dispatchEvent(new Event('scroll'));
  return true;
 } catch { return false; }
}"""
EMPTY_SHELL_SCRIPT = r"""() => {
 try {
  if (!document) return false;
  const title = String(document.title || '').trim();
  if (!/(?:求职|找工作|招聘信息.*BOSS|BOSS直聘)/i.test(title)) return false;
  const visible = e => {
    try {
      if (!e || typeof e.getClientRects !== 'function' || !e.getClientRects().length) return false;
      const s = getComputedStyle(e);
      return s.display !== 'none' && s.visibility !== 'hidden' && Number(s.opacity) !== 0;
    } catch { return false; }
  };
  const hasContainer = Array.from(
    document.querySelectorAll('.job-card-wrap, [data-job-card], .page-jobs, .job-list-container, [data-search-empty]')
  ).some(visible);
  if (hasContainer) return false;
  const root = document.body || document.documentElement;
  const compact = root ? String(root.innerText || '').replace(/\s+/g, '') : '';
  return compact.length < 500;
 } catch { return false; }
}"""
SAFETY_SCRIPT = r"""() => {
 // Node names and JD prose are not proof of a user-facing challenge.
 try {
  const docRoot = document?.body || document?.documentElement;
  if (!docRoot) return '';
  const visible = e => {
    try {
      if (!e || e.nodeType !== 1) return false;
      for (let node=e; node && node.nodeType === 1; node=node.parentElement) {
        const s=getComputedStyle(node);
        if (node.hidden || node.getAttribute?.('aria-hidden')==='true' || s.display==='none' || /hidden|collapse/.test(s.visibility) || Number(s.opacity)===0) return false;
      }
      if (typeof e.getBoundingClientRect !== 'function') return false;
      const r=e.getBoundingClientRect();
      return r.width>0 && r.height>0 && r.bottom>0 && r.right>0 && r.top<innerHeight && r.left<innerWidth;
    } catch { return false; }
  };
  // .job-detail/.job-primary are page containers and may also contain alerts.
  const jd = '[data-job-detail], [data-job-card], .job-sec-text, .job-card-wrap, .job-description';
  const visibleText = (root, excludeJD=false) => {
    if (!root) return '';
    try {
      const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);
      const parts=[];let node;
      while ((node=walker.nextNode())) {
        const parent = node.parentElement;
        if (parent && visible(parent) && (!excludeJD || !parent.closest?.(jd))) parts.push(node.textContent||'');
      }
      return parts.join('');
    } catch { return ''; }
  };
  const instruction = /(?:请|完成|进行).{0,8}(?:安全验证|人机验证|验证码)|(?:拖动|按住|滑动|向右拖动).{0,16}滑块|(?:drag|move).{0,16}slider/i;
  const scopeNodes = document.body ? [...document.querySelectorAll('body *')] : [...document.querySelectorAll('*')];
  const nodes = scopeNodes.filter(visible);
  if (nodes.some(e => {
    try {
      if (e.matches?.('iframe')) {
        let source='';try { source=new URL(e.getAttribute?.('src')||'',location.href).pathname; } catch {}
        return /captcha|verify|verification|geetest|yidun/i.test(source+' '+(e.title||''));
      }
      if (e.matches?.('.geetest_panel, .geetest_slider, .yidun_control')) return true;
      if (e.matches?.('[role="dialog"], .dialog-wrap, .boss-popup, .zp-dialog') && instruction.test(visibleText(e))) return true;
      if (e.matches?.('input') && /验证码/.test((e.placeholder||'')+' '+(e.getAttribute?.('aria-label')||''))) return true;
      if (e.closest?.(jd)) return false;
      const value=String(e.innerText||'').trim();
      return (e.children?.length||0)===0 && ((value.length<=40 && instruction.test(value) && !/开发|设计|负责|经验|测试|功能/.test(value)) || /^(验证码|安全验证|人机验证)$/.test(value));
    } catch { return false; }
  })) return 'captcha';
  const text=visibleText(docRoot,true);
  if (/登录失效|请先登录|重新登录/.test(text)) return 'login_required';
  if (/操作频繁|访问频繁|请求频繁|频率限制/.test(text)) return 'rate_limit';
  if (/账号异常|账号受限/.test(text)) return 'account_abnormal';
  if (/今日.{0,12}上限|当日.{0,12}上限/.test(text)) return 'daily_limit';
  return '';
 } catch { return ''; }
}"""


def build_search_parameters(search: dict, batch: int) -> dict[str, str | int]:
    city = str((search.get("cities") or [""])[0])
    code = search[SNAPSHOT_CITY_CODE] if SNAPSHOT_CITY_CODE in search else city_code(city)
    selections = selected_filters(search)
    parameters = {
        "query": str((search.get("keywords") or [""])[0]),
        "city": code,
    }
    parameters.update({field: ",".join(code for _, code in values) for field, values in selections.items()})
    return parameters


def filter_verification_script(search: dict) -> str:
    filters = {
        field: {"title": FILTER_TITLES[field], "codes": [code for _, code in values]}
        for field, values in selected_filters(search).items()
    }
    # Read actual selected controls; location.search is intentionally never read.
    expected = {"query": search["keywords"][0], "city": search["cities"][0], "filters": filters}
    return "() => { const expected=" + json.dumps(expected, ensure_ascii=False) + r""";
 const visible=e=>Boolean(e&&e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden');
 const clean=s=>String(s||'').replace(/\s+/g,'').trim();
 const result={verified:true,mismatch:[],unverifiable:[]};
 const mark=(field,ok,known)=>{if(!known)result.unverifiable.push(field);else if(!ok)result.mismatch.push(field);};
 const inputs=[...document.querySelectorAll('[data-search-keyword], input.search-input, .search-input input, .search-input-box input, input[placeholder*="职位"], input[placeholder*="搜索"]')].filter(visible);
 mark('keyword', inputs.some(e=>String(e.value??e.textContent).trim()===expected.query),inputs.length>0);
 const cities=[...document.querySelectorAll('[data-selected-city], .city-sel .label-text, .city-select .label-text, .city-current, .city-label, .city-name')].filter(visible);
 const selectedCities=cities.map(e=>clean(e.dataset.selectedCity||e.textContent)).filter(value=>value&&value!=='城市');
 mark('city',selectedCities.some(value=>value===clean(expected.city)),selectedCities.length>0);
 const filterRoot='.condition-filter-select, .condition-filter';
 const realOptions=[...document.querySelectorAll('.condition-filter-select [ka], .condition-filter [ka]')]
   .filter(e=>e.matches('li, a, button, [role="option"]')&&!e.closest('.current-select'));
 const fixtures=[...document.querySelectorAll('[data-search-filter]')];
 const headings=[...document.querySelectorAll('.current-select .placeholder-text')]
   .filter(e=>visible(e)&&e.closest(filterRoot));
 const selected=e=>e.matches('.active, .selected, [aria-selected="true"], [aria-checked="true"], [data-selected="true"]');
 const explicitlyUnselected=e=>e.matches('[aria-selected="false"], [aria-checked="false"], [data-selected="false"]');
 for(const [field,{title,codes:wanted}] of Object.entries(expected.filters)) {
   // BOSS uses exp for experience, including when its dropdown is collapsed.
   const controlField=field==='experience'?'exp':field;
   // Identify the group's option before checking whether its code can be decoded.
   const codePattern=new RegExp('(?:^|[-_])'+controlField+'(?:[-_](.*))?$','is');
   const real=realOptions.filter(e=>codePattern.test(e.getAttribute('ka')));
   const fixture=fixtures.filter(e=>e.dataset.searchFilter===field);
   const options=fixture.length?fixture:real;
   const headingPattern=new RegExp('^'+title+'(?:\\((\\d+)\\)|（(\\d+)）)?$');
   const summaries=headings.filter(e=>headingPattern.test(clean(e.innerText)))
     .map(e=>e.closest('.current-select'));
   const summary=summaries[0];
   const summaryMatch=summary&&clean(summary.innerText).match(headingPattern);
   const count=summaryMatch?.[1]??summaryMatch?.[2];
   const states=new Map();
   let inconsistent=document.readyState==='loading'||(fixture.length>0&&real.length>0)
     ||summaries.length>1||(summary&&!summaryMatch)||summary?.closest('[aria-busy="true"]');
   for(const option of options) {
     const code=fixture.length?option.dataset.filterCode:option.getAttribute('ka').match(codePattern)[1];
     const active=selected(option);
     if (!/^\d+$/.test(code??'')) {
       if (active||fixture.length) inconsistent=true;
       continue;
     }
     if (option.closest('[aria-busy="true"]')
         ||(active&&explicitlyUnselected(option))||(states.has(code)&&states.get(code)!==active)) {
       inconsistent=true;
     }
     states.set(code,active);
   }
   const codes=[...states].filter(([,active])=>active).map(([code])=>code);
   if (inconsistent||(count!==undefined&&Number(count)!==codes.length)) {
     mark(field,false,false);
     continue;
   }
   mark(field,codes.length===wanted.length&&wanted.every(code=>codes.includes(code)),codes.length>0);
 }
 result.verified=result.mismatch.length===0&&result.unverifiable.length===0;return result;
}"""


def require_verified_filters(value: object) -> None:
    result = value if isinstance(value, dict) else {}
    if result.get("verified"):
        return
    reasons = []
    for key, reason in (("mismatch", "BOSS_FILTER_MISMATCH"), ("unverifiable", "BOSS_FILTER_UNVERIFIABLE")):
        reported = result.get(key)
        if isinstance(reported, list):
            fields = [field for field in ("keyword", "city", *FILTER_TITLES) if field in reported]
            if fields:
                reasons.append(f"{reason}:{','.join(fields)}")
    raise ValueError("|".join(reasons) or "BOSS_FILTER_UNVERIFIABLE")


def build_fixture_url(fixture_id: str, kind: str, parameters: dict | None = None) -> str:
    if fixture_id not in {"local-basic", "local-safety"}:
        raise ValueError("REAL_PLATFORM_NOT_AUTHORIZED")
    query = urlencode(parameters or {})
    return f"http://fixture.local/{fixture_id}/{kind}" + (f"?{query}" if query else "")


def decode_evaluation(value: object) -> object:
    return json.loads(value) if isinstance(value, str) else value


def interruptible_wait(seconds: float, stopped: Callable[[], bool], sleep: Callable[[float], None] = time.sleep) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if stopped():
            return True
        sleep(min(0.05, max(0.0, deadline - time.monotonic())))
    return stopped()
