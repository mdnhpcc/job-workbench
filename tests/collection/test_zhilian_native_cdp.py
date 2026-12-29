"""Fast local offline Chromium CDP integration tests for ZhilianNativeChromeConnector (new /jobs/ direct search, 7 official filters, Vue/clamp DOM, window scroll pagination & resume, legacy /sou/ fallback, dual layouts, click-miss retry, login hint vs wall, company backfill, post-detail filter, single timeout skip)."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

import pytest

from backend.collection.connectors.zhilian import ZhilianNativeChromeConnector
from backend.collection.repository import CollectionRepository
from backend.collection.runner import CollectionRunner
from backend.collection.schemas import CreateTaskRequest
from backend.db import connect, initialize_database
from backend.preparation.service import PreparationService
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import JobPreferences
from backend.settings.risk_cooldown import RiskCooldownStore


ROOT = Path(__file__).resolve().parents[2]
BROWSER = ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe"

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not BROWSER.is_file(),
    reason="Local Windows offline Chromium binary required",
)


SPLIT_JOBS_HTML = """<!doctype html>
<html>
<head><meta charset="utf-8"><title>北京招聘-智联招聘</title></head>
<body>
  <header class="site-header">
    <a href="javascript:void(0)">立即登录</a>
    <span>登录查看更多职位推荐</span>
  </header>
  <div class="layout" style="display:flex;gap:16px;">
    <div class="job-list-panel" style="width:420px;min-height:1400px;">
      <div class="job-card" id="card-1">
        <div class="job-card__title-clamp" aria-label="Python 高级后端开发工程师（完整无截断标题）">
          <span class="vue-clamp__text">Python 高级后端开发...</span>
        </div>
        <div class="job-card__company-name"></div>
        <div class="job-card__salary">1.5-2.5万</div>
        <div class="job-card__location"><span title="北京-朝阳区">北京-朝...</span></div>
      </div>
      <div class="job-card" id="card-2" data-positionid="CC500002">
        <div class="job-card__title-text">Python 数据平台工程师</div>
        <div class="job-card__company-name">虚构智联滚屏重试数科</div>
        <div class="job-card__salary">1.2-1.8万</div>
        <div class="job-card__location"><span title="北京-海淀区">北京-海淀区</span></div>
      </div>
      <div class="job-card" id="card-3" data-positionid="CC500003">
        <div class="job-card__title-text">Python 研发工程师</div>
        <div class="job-card__company-name">虚构低薪过滤科技</div>
        <div class="job-card__salary"></div>
        <div class="job-card__location">北京-丰台区</div>
      </div>
      <div class="job-list-panel__status job-list-panel__status--more">没有更多了</div>
    </div>
    <div class="detail-pane" style="width:520px;min-height:400px;">
      <div class="job-detail-summary">
        <div class="job-detail-summary__title-text"></div>
        <div class="job-detail-summary__salary"></div>
        <div class="job-detail-summary__company-name"></div>
        <span class="job-detail-summary__tag"></span>
      </div>
      <div class="job-detail-card">
        <div class="job-detail-card__title">职位描述</div>
        <div class="job-detail-card__body"></div>
      </div>
      <a class="job-detail-view-more" href="">查看更多职位信息</a>
    </div>
  </div>
  <script>
    const panel = document.querySelector('.job-list-panel');
    const detailSummaryTitle = document.querySelector('.job-detail-summary__title-text');
    const detailSummarySalary = document.querySelector('.job-detail-summary__salary');
    const detailSummaryCompany = document.querySelector('.job-detail-summary__company-name');
    const detailSummaryTag = document.querySelector('.job-detail-summary__tag');
    const detailBody = document.querySelector('.job-detail-card__body');
    const detailLink = document.querySelector('a.job-detail-view-more');

    const JOBS = {
      'CC500001': {
        title: 'Python 高级后端开发工程师（完整无截断标题）',
        salary: '1.5-2.5万',
        company: '虚构智联分栏回填科技',
        city: '北京-朝阳区',
        url: 'https://www.zhaopin.com/jobdetail/CC500001.htm?refcode=4019',
        body: '岗位职责：1. 负责风控安全平台后端研发，设计验证码、滑块防刷与访问频繁限流策略。2. 维护高可用自动化测试。任职要求：熟悉 Python、FastAPI 与 SQLite。来自智联招聘'
      },
      'CC500002': {
        title: 'Python 数据平台工程师',
        salary: '1.2-1.8万',
        company: '虚构智联滚屏重试数科',
        city: '北京-海淀区',
        url: 'https://www.zhaopin.com/jobdetail/CC500002.htm',
        body: '岗位职责：1. 负责离线数据处理引擎与 API 服务开发。2. 持续优化查询性能与稳定性。任职要求：熟悉 Python 与 SQLite。'
      },
      'CC500003': {
        title: 'Python 研发工程师',
        salary: '5-7K',
        company: '虚构低薪过滤科技',
        city: '北京-丰台区',
        url: 'https://www.zhaopin.com/jobdetail/CC500003.htm',
        body: '岗位职责：1. 负责内部脚本开发与接口维护。2. 协助完成日常测试。任职要求：熟悉 Python 基础开发。'
      }
    };

    function bindCardClick(cardEl, id) {
      cardEl.addEventListener('click', () => {
        document.querySelectorAll('.job-card').forEach(c => c.classList.remove('job-card--active'));
        cardEl.classList.add('job-card--active');
        const info = JOBS[id];
        setTimeout(() => {
          detailSummaryTitle.textContent = info.title;
          detailSummarySalary.textContent = info.salary;
          detailSummaryCompany.textContent = info.company;
          detailSummaryTag.textContent = info.city;
          detailBody.textContent = info.body;
          detailLink.setAttribute('href', info.url);
          if (!cardEl.querySelector('.job-card__company-name')?.textContent?.trim()) {
            let cn = cardEl.querySelector('.job-card__company-name');
            if (!cn) { cn = document.createElement('div'); cn.className = 'job-card__company-name'; cardEl.appendChild(cn); }
            cn.textContent = info.company;
          }
        }, 80);
      });
    }

    const c1 = document.getElementById('card-1');
    // Card 1 intentionally omits data-positionid and href; provides ID & URL via Vue instance!
    c1.__vue__ = { job: { number: 'CC500001', positionURL: 'https://www.zhaopin.com/jobdetail/CC500001.htm' } };
    const c2 = document.getElementById('card-2');
    const c3 = document.getElementById('card-3');
    bindCardClick(c1, 'CC500001');
    bindCardClick(c2, 'CC500002');
    bindCardClick(c3, 'CC500003');

    let lazyCardMounted = false;
    function mountLazySecondCard() {
      if (lazyCardMounted) return;
      lazyCardMounted = true;
      const card2 = document.createElement('div');
      card2.className = 'job-card';
      card2.setAttribute('data-positionid', 'CC500002');
      card2.innerHTML = '<div class="job-card__title-text">Python 数据平台工程师</div><div class="job-card__company-name">虚构智联滚屏重试数科</div><div class="job-card__salary">1.2-1.8万</div><div class="job-card__location">北京-海淀区</div>';
      bindCardClick(card2, 'CC500002');
      panel.insertBefore(card2, panel.querySelector('.job-list-panel__status'));
    }

    c1.addEventListener('click', () => {
      if (c2.parentNode) {
        c2.remove();
        window.addEventListener('scroll', () => mountLazySecondCard(), { once: true });
      }
    }, { once: true });
  </script>
</body>
</html>"""


SCROLL_PAGED_JOBS_HTML = """<!doctype html>
<html>
<head><meta charset="utf-8"><title>广州招聘-智联招聘</title></head>
<body>
  <div class="layout" style="display:flex;gap:16px;">
    <div class="job-list-panel" style="width:420px;">
      <div class="job-card" data-positionid="CC700001" style="height:600px;">
        <div class="job-card__title-clamp" aria-label="滚屏批次1岗位A"><span class="vue-clamp__text">滚屏批次1岗位A</span></div>
        <div class="job-card__company-name">虚构滚屏一科</div>
        <div class="job-card__salary">1.2-1.8万</div>
        <div class="job-card__location">广州-天河区</div>
      </div>
      <div class="job-card" data-positionid="CC700002" style="height:600px;">
        <div class="job-card__title-clamp" aria-label="滚屏批次1岗位B"><span class="vue-clamp__text">滚屏批次1岗位B</span></div>
        <div class="job-card__company-name">虚构滚屏二科</div>
        <div class="job-card__salary">1.4-2.0万</div>
        <div class="job-card__location">广州-越秀区</div>
      </div>
      <div class="job-list-panel__status job-list-panel__status--more">加载更多</div>
    </div>
    <div class="detail-pane" style="width:520px;min-height:400px;">
      <div class="job-detail-summary">
        <div class="job-detail-summary__title-text"></div>
        <div class="job-detail-summary__salary"></div>
        <div class="job-detail-summary__company-name"></div>
        <span class="job-detail-summary__tag"></span>
      </div>
      <div class="job-detail-card">
        <div class="job-detail-card__title">职位描述</div>
        <div class="job-detail-card__body"></div>
      </div>
      <a class="job-detail-view-more" href="">查看更多</a>
    </div>
  </div>
  <script>
    const panel = document.querySelector('.job-list-panel');
    const statusEl = document.querySelector('.job-list-panel__status');
    const dTitle = document.querySelector('.job-detail-summary__title-text');
    const dSal = document.querySelector('.job-detail-summary__salary');
    const dComp = document.querySelector('.job-detail-summary__company-name');
    const dTag = document.querySelector('.job-detail-summary__tag');
    const dBody = document.querySelector('.job-detail-card__body');
    const dLink = document.querySelector('a.job-detail-view-more');

    const DETAILS = {
      'CC700001': ['滚屏批次1岗位A', '1.2-1.8万', '虚构滚屏一科', '广州-天河区'],
      'CC700002': ['滚屏批次1岗位B', '1.4-2.0万', '虚构滚屏二科', '广州-越秀区'],
      'CC700003': ['滚屏批次2新加载岗位C', '1.6-2.4万', '虚构滚屏三科', '广州-海珠区'],
    };

    function bindClick(el, id) {
      el.addEventListener('click', () => {
        document.querySelectorAll('.job-card').forEach(c => c.classList.remove('job-card--active'));
        el.classList.add('job-card--active');
        const [title, salary, company, city] = DETAILS[id];
        setTimeout(() => {
          dTitle.textContent = title;
          dSal.textContent = salary;
          dComp.textContent = company;
          dTag.textContent = city;
          dBody.textContent = `岗位职责：1. 负责编号 ${id} 后端研发与数据服务建设。2. 维护高质量自动化测试流水线。任职要求：熟悉 Python、FastAPI 与 SQLite。`;
          dLink.setAttribute('href', `https://www.zhaopin.com/jobdetail/${id}.htm`);
        }, 40);
      });
    }

    document.querySelectorAll('.job-card').forEach(c => bindClick(c, c.getAttribute('data-positionid')));

    let page2Loaded = false;
    window.addEventListener('scroll', () => {
      if (page2Loaded) return;
      const nearBottom = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 100;
      if (!nearBottom) return;
      page2Loaded = true;
      setTimeout(() => {
        const c3 = document.createElement('div');
        c3.className = 'job-card';
        c3.setAttribute('data-positionid', 'CC700003');
        c3.innerHTML = '<div class="job-card__title-clamp" aria-label="滚屏批次2新加载岗位C"><span class="vue-clamp__text">滚屏批次2新加载岗位C</span></div><div class="job-card__company-name">虚构滚屏三科</div><div class="job-card__salary">1.6-2.4万</div><div class="job-card__location">广州-海珠区</div>';
        bindClick(c3, 'CC700003');
        panel.insertBefore(c3, statusEl);
        statusEl.textContent = '没有更多了';
      }, 80);
    });
  </script>
</body>
</html>"""


SCROLL_STUCK_JOBS_HTML = """<!doctype html>
<html>
<head><meta charset="utf-8"><title>广州招聘-智联招聘</title></head>
<body>
  <div class="job-list-panel" style="width:420px;min-height:1400px;">
    <div class="job-card" data-positionid="CC710001">
      <div class="job-card__title-text">首屏唯一岗位</div>
      <div class="job-card__company-name">虚构卡住科技</div>
      <div class="job-card__salary">1.2-1.8万</div>
      <div class="job-card__location">广州-天河区</div>
    </div>
    <div class="job-list-panel__status job-list-panel__status--more">加载更多</div>
  </div>
  <div class="detail-pane">
    <div class="job-detail-summary">
      <div class="job-detail-summary__title-text">首屏唯一岗位</div>
      <div class="job-detail-summary__salary">1.2-1.8万</div>
      <div class="job-detail-summary__company-name">虚构卡住科技</div>
      <span class="job-detail-summary__tag">广州-天河区</span>
    </div>
    <div class="job-detail-card">
      <div class="job-detail-card__title">职位描述</div>
      <div class="job-detail-card__body">岗位职责：1. 负责后端 API 研发与自动化测试。任职要求：熟悉 Python、FastAPI 与 SQLite。</div>
    </div>
  </div>
</body>
</html>"""


CLASSIC_JOBS_HTML = """<!doctype html>
<html>
<head><meta charset="utf-8"><title>上海招聘-智联招聘</title></head>
<body>
  <header><a href="javascript:void(0)">立即登录</a></header>
  <div class="positionlist__list">
    <div class="joblist-box__item" data-positionid="CC600001">
      <a class="jobinfo__name" href="/jobdetail/CC600001.htm">经典超时测试岗位</a>
      <span class="companyinfo__name">虚构超时科技</span>
      <p class="jobinfo__salary">1.2-1.8万</p>
      <div class="jobinfo__other-info-item">3-5年</div>
      <div class="jobinfo__other-info-item">上海-浦东新区</div>
    </div>
    <div class="joblist-box__item" data-positionid="CC600002">
      <a class="jobinfo__name" href="/jobdetail/CC600002.htm">经典详情回填工程师</a>
      <span class="companyinfo__name"></span>
      <p class="jobinfo__salary">1.5-2.2万</p>
      <div class="jobinfo__other-info-item">3-5年</div>
      <div class="jobinfo__other-info-item">上海-徐汇区</div>
    </div>
  </div>
</body>
</html>"""


SCROLL_TALL_11970_JOBS_HTML = """<!doctype html>
<html>
<head><meta charset="utf-8"><title>广州招聘-智联招聘</title></head>
<body>
  <div class="layout" style="display:flex;gap:16px;">
    <div class="job-list-panel" style="width:420px;">
      <div class="job-card" data-positionid="CC720001" style="height:5985px;">
        <div class="job-card__title-clamp" aria-label="超长页批次1岗位A"><span class="vue-clamp__text">超长页批次1岗位A</span></div>
        <div class="job-card__company-name">虚构超长一科</div>
        <div class="job-card__salary">1.2-1.8万</div>
        <div class="job-card__location">广州 黄埔 九佛</div>
      </div>
      <div class="job-card" data-positionid="CC720002" style="height:5985px;">
        <div class="job-card__title-clamp" aria-label="超长页批次1岗位B"><span class="vue-clamp__text">超长页批次1岗位B</span></div>
        <div class="job-card__company-name">虚构超长二科</div>
        <div class="job-card__salary">1.4-2.0万</div>
        <div class="job-card__location">广州 天河 天河南</div>
      </div>
      <div class="job-list-panel__status job-list-panel__status--more">加载更多...</div>
    </div>
    <div class="detail-pane" style="width:520px;min-height:400px;">
      <div class="job-detail-summary">
        <div class="job-detail-summary__title-text"></div>
        <div class="job-detail-summary__salary"></div>
        <div class="job-detail-summary__company-name"></div>
        <span class="job-detail-summary__tag"></span>
      </div>
      <div class="job-detail-card">
        <div class="job-detail-card__title">职位描述</div>
        <div class="job-detail-card__body"></div>
      </div>
      <a class="job-detail-view-more" href="">查看更多</a>
    </div>
  </div>
  <script>
    const panel = document.querySelector('.job-list-panel');
    const statusEl = document.querySelector('.job-list-panel__status');
    const dTitle = document.querySelector('.job-detail-summary__title-text');
    const dSal = document.querySelector('.job-detail-summary__salary');
    const dComp = document.querySelector('.job-detail-summary__company-name');
    const dTag = document.querySelector('.job-detail-summary__tag');
    const dBody = document.querySelector('.job-detail-card__body');
    const dLink = document.querySelector('a.job-detail-view-more');

    const DETAILS = {
      'CC720001': ['超长页批次1岗位A', '1.2-1.8万', '虚构超长一科', '广州 黄埔 九佛'],
      'CC720002': ['超长页批次1岗位B', '1.4-2.0万', '虚构超长二科', '广州 天河 天河南'],
      'CC720003': ['超长页批次2新加载岗位C', '1.6-2.4万', '虚构超长三科', '广州 越秀 环市东'],
    };
    function bindClick(el, id) {
      el.addEventListener('click', () => {
        document.querySelectorAll('.job-card').forEach(c => c.classList.remove('job-card--active'));
        el.classList.add('job-card--active');
        const [title, salary, company, city] = DETAILS[id];
        setTimeout(() => {
          dTitle.textContent = title;
          dSal.textContent = salary;
          dComp.textContent = company;
          dTag.textContent = city;
          dBody.textContent = `岗位职责：1. 负责编号 ${id} 后端研发与高可靠接口开发。2. 维护自动化测试流水线。任职要求：熟悉 Python、FastAPI 与 SQLite。`;
          dLink.setAttribute('href', `https://www.zhaopin.com/jobdetail/${id}.htm`);
        }, 30);
      });
    }
    document.querySelectorAll('.job-card').forEach(c => bindClick(c, c.getAttribute('data-positionid')));

    let page2Loaded = false;
    window.addEventListener('scroll', () => {
      if (page2Loaded) return;
      const maxScrollY = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
      if (window.scrollY < maxScrollY - 10) return;
      page2Loaded = true;
      setTimeout(() => {
        const c3 = document.createElement('div');
        c3.className = 'job-card';
        c3.setAttribute('data-positionid', 'CC720003');
        c3.innerHTML = '<div class="job-card__title-clamp" aria-label="超长页批次2新加载岗位C"><span class="vue-clamp__text">超长页批次2新加载岗位C</span></div><div class="job-card__company-name">虚构超长三科</div><div class="job-card__salary">1.6-2.4万</div><div class="job-card__location">广州 越秀 环市东</div>';
        bindClick(c3, 'CC720003');
        panel.insertBefore(c3, statusEl);
        statusEl.textContent = '没有更多了';
      }, 60);
    });
  </script>
</body>
</html>"""


class ZhilianMockHandler(BaseHTTPRequestHandler):
    mode = "split"  # "split" | "scroll_paged" | "scroll_stuck" | "legacy_sou_redirect" | "classic" | "classic_slow" | "zero_result" | "hydration_loading" | "transient_login" | "split_no_id_first" | "login_modal" | "login_route"
    requests: list[str] = []
    cdp_port: int = 0
    detail_delay_seconds: dict[str, float] = {}

    def do_GET(self) -> None:
        type(self).requests.append(self.path)
        parsed = urlsplit(self.path)
        path = parsed.path

        if path.startswith("/jobs"):
            mode = type(self).mode
            if mode == "login_route":
                self.send_response(302)
                self.send_header("Location", "/passport/login?bk=1")
                self.end_headers()
                return
            if mode == "legacy_sou_redirect":
                self.send_response(302)
                self.send_header("Location", "/sou/jl530/kwLEGACY/")
                self.end_headers()
                return
            if mode == "login_modal":
                html = (
                    "<!doctype html><html><head><meta charset='utf-8'><title>北京招聘-智联招聘</title></head><body>"
                    "<div role='dialog' class='login-dialog' style='width:320px;height:180px;'>请先登录，扫码登录后查看职位</div>"
                    "<div class='job-card' data-positionid='X1'><div class='job-card__title-text'>岗位A</div></div>"
                    "</body></html>"
                )
                self._send_html(200, html)
                return
            if mode == "zero_result":
                html = (
                    "<!doctype html><html><head><meta charset='utf-8'><title>北京招聘-智联招聘</title></head><body>"
                    '<header><a href="javascript:void(0)">立即登录</a></header>'
                    '<nav><a href="javascript:void(0)">扫码登录</a></nav>'
                    '<div class="positionlist__list"><div class="empty-tip">没有找到符合条件的职位，换个关键词试试</div></div>'
                    "</body></html>"
                )
                self._send_html(200, html)
                return
            if mode == "hydration_loading":
                html = """<!doctype html><html><head><meta charset='utf-8'><title>北京招聘-智联招聘</title></head><body>
                <header><a href="javascript:void(0)">立即登录</a><span>登录后查看更多</span></header>
                <div class="positionlist__list"><div class="loading">正在为您筛选职位...</div></div>
                <script>
                  setTimeout(() => {
                    document.querySelector('.positionlist__list').innerHTML = `
                      <div class="joblist-box__item" data-positionid="CC600003">
                        <a class="jobinfo__name" href="/jobdetail/CC600003.htm">已关闭详情测试岗</a>
                        <span class="companyinfo__name">虚构关闭科技</span>
                        <p class="jobinfo__salary">1.2-1.8万</p>
                        <div class="jobinfo__other-info-item">北京-朝阳区</div>
                      </div>`;
                  }, 250);
                </script></body></html>"""
                self._send_html(200, html)
                return
            if mode == "transient_login":
                html = """<!doctype html><html><head><meta charset='utf-8'><title>北京招聘-智联招聘</title></head><body>
                <div role="dialog" id="transient-dlg" class="login-dialog" style="width:300px;height:150px;">请先登录</div>
                <div class="joblist-box__item" data-positionid="CC600002">
                  <a class="jobinfo__name" href="/jobdetail/CC600002.htm">瞬态弹窗恢复岗</a>
                </div>
                <script>
                  window.__removeTransient = () => {
                    const dlg = document.getElementById('transient-dlg');
                    if (dlg) dlg.remove();
                  };
                </script></body></html>"""
                self._send_html(200, html)
                return
            if mode == "classic_slow":
                html = f"""<!doctype html><html><head><meta charset="utf-8"><title>上海招聘-智联招聘</title></head><body>
                <header><a href="javascript:void(0)">立即登录</a></header>
                <div class="positionlist__list">
                  <div class="joblist-box__item" data-positionid="CC600002">
                    <a class="jobinfo__name" href="/jobdetail/CC600002.htm">慢网经典首条岗位</a>
                    <span class="companyinfo__name">虚构慢网一科</span>
                    <p class="jobinfo__salary">1.5-2.2万</p>
                    <div class="jobinfo__other-info-item">上海-徐汇区</div>
                  </div>
                  <div class="joblist-box__item" data-positionid="CC600004">
                    <a class="jobinfo__name" href="/jobdetail/CC600004.htm">慢网经典二条岗位</a>
                    <span class="companyinfo__name">虚构慢网二科</span>
                    <p class="jobinfo__salary">1.8-2.5万</p>
                    <div class="jobinfo__other-info-item">上海-浦东新区</div>
                  </div>
                </div>
                <script>
                  fetch('http://127.0.0.1:{type(self).cdp_port}/json/list').catch(() => {{}});
                </script></body></html>"""
                self._send_html(200, html)
                return
            if mode == "split_no_id_first":
                html = """<!doctype html><html><head><meta charset="utf-8"><title>北京招聘-智联招聘</title></head><body>
                <header><a href="javascript:void(0)">立即登录</a></header>
                <div class="layout" style="display:flex;gap:16px;">
                  <div class="job-list-panel" style="width:420px;">
                    <div class="job-card">
                      <div class="job-card__title-text">Python 分栏首条无ID工程师</div>
                      <div class="job-card__company-name">虚构分栏首条科技</div>
                      <div class="job-card__salary">1.6-2.4万</div>
                    </div>
                  </div>
                  <div class="detail-pane" style="width:520px;">
                    <div class="job-detail-summary">
                      <div class="job-detail-summary__title-text">Python 分栏首条无ID工程师</div>
                      <div class="job-detail-summary__salary">1.6-2.4万</div>
                      <div class="job-detail-summary__company-name">虚构分栏首条科技</div>
                      <span class="job-detail-summary__tag">北京-海淀区</span>
                    </div>
                    <div class="job-detail-card">
                      <div class="job-detail-card__title">职位描述</div>
                      <div class="job-detail-card__body">岗位职责：1. 负责核心后端平台研发与高可用架构设计。2. 完善离线自动化测试与数据校验。任职要求：熟悉 Python、FastAPI 与 SQLite。</div>
                    </div>
                    <a class="job-detail-view-more" href="https://www.zhaopin.com/jobdetail/CC900001J40001.htm?refcode=1">查看职位详情</a>
                  </div>
                </div></body></html>"""
                self._send_html(200, html)
                return
            if mode == "scroll_paged":
                self._send_html(200, SCROLL_PAGED_JOBS_HTML)
                return
            if mode == "scroll_tall_11970":
                self._send_html(200, SCROLL_TALL_11970_JOBS_HTML)
                return
            if mode == "scroll_stuck":
                self._send_html(200, SCROLL_STUCK_JOBS_HTML)
                return
            if mode == "classic":
                self._send_html(200, CLASSIC_JOBS_HTML)
                return
            self._send_html(200, SPLIT_JOBS_HTML)
            return

        if path.startswith("/sou/"):
            if "/p2" in path:
                html = """<!doctype html><html><head><meta charset='utf-8'><title>旧版第2页-智联招聘</title></head><body>
                <div class="positionlist__list">
                  <div class="joblist-box__item" data-positionid="CC800002">
                    <a class="jobinfo__name" href="/jobdetail/CC800002.htm">旧版兼容第2页岗位</a>
                    <span class="companyinfo__name">虚构旧版科技</span>
                    <p class="jobinfo__salary">1.5-2.2万</p>
                    <div class="jobinfo__other-info-item">北京-朝阳区</div>
                  </div>
                </div></body></html>"""
                self._send_html(200, html)
                return
            if type(self).mode == "transient_login":
                html = """<!doctype html><html><head><meta charset='utf-8'><title>北京招聘-智联招聘</title></head><body>
                <div role="dialog" id="transient-dlg" class="login-dialog" style="width:300px;height:150px;">请先登录</div>
                <div class="joblist-box__item" data-positionid="CC600002">
                  <a class="jobinfo__name" href="/jobdetail/CC600002.htm">瞬态弹窗恢复岗</a>
                </div>
                <script>
                  window.__removeTransient = () => {
                    const dlg = document.getElementById('transient-dlg');
                    if (dlg) dlg.remove();
                  };
                </script></body></html>"""
                self._send_html(200, html)
                return
            html = """<!doctype html><html><head><meta charset='utf-8'><title>旧版第1页-智联招聘</title></head><body>
            <div class="positionlist__list">
              <div class="joblist-box__item" data-positionid="CC800001">
                <a class="jobinfo__name" href="/jobdetail/CC800001.htm">旧版兼容第1页岗位</a>
                <span class="companyinfo__name">虚构旧版科技</span>
                <p class="jobinfo__salary">1.2-1.8万</p>
                <div class="jobinfo__other-info-item">北京-朝阳区</div>
              </div>
            </div></body></html>"""
            self._send_html(200, html)
            return

        if path in type(self).detail_delay_seconds:
            delay_s = float(type(self).detail_delay_seconds[path])
            if delay_s > 0:
                time.sleep(delay_s)

        if path == "/passport/login":
            self._send_html(200, "<!doctype html><html><head><meta charset='utf-8'><title>登录-智联招聘</title></head><body><div>账号登录</div></body></html>")
            return

        if path == "/jobdetail/CC600001.htm":
            time.sleep(2.4)
            try:
                self._send_html(200, "<!doctype html><html><body><div>late</div></body></html>")
            except OSError:
                pass
            return

        if path == "/jobdetail/CC600002.htm":
            html = """<!doctype html>
            <html><head><meta charset="utf-8"><title>经典详情回填工程师-智联招聘</title></head>
            <body>
              <header><a href="javascript:void(0)">立即登录</a></header>
              <h1 class="summary-plane__title">经典详情回填工程师</h1>
              <div class="summary-plane__salary">1.5-2.2万</div>
              <div class="company__title">虚构经典页回填科技有限公司</div>
              <div class="describtion__detail-content">
                <p>岗位职责：1. 负责后端平台架构设计与稳定性治理，参与人机验证码拦截与频率限制组件开发。</p>
                <p>任职要求：熟悉 Python、FastAPI、SQLite 与自动化测试流程。</p>
                <div>来自智联招聘</div>
              </div>
            </body></html>"""
            self._send_html(200, html)
            return

        if path == "/jobdetail/CC600003.htm":
            html = """<!doctype html>
            <html><head><meta charset="utf-8"><title>职位已下线-智联招聘</title></head>
            <body>
              <header><a href="javascript:void(0)">立即登录</a></header>
              <div class="closed-tip">该职位已停止招聘</div>
            </body></html>"""
            self._send_html(200, html)
            return

        if path == "/jobdetail/CC600004.htm":
            html = f"""<!doctype html>
            <html><head><meta charset="utf-8"><title>慢网经典二条岗位-智联招聘</title></head>
            <body>
              <header><a href="javascript:void(0)">立即登录</a></header>
              <h1 class="summary-plane__title">慢网经典二条岗位</h1>
              <div class="summary-plane__salary">1.8-2.5万</div>
              <div class="company__title">虚构慢网二科</div>
              <div class="describtion__detail-content">
                <p>岗位职责：1. 负责慢网环境下分布式数据服务开发与高并发接口优化。</p>
                <p>任职要求：熟悉 Python、异步 IO 与 SQLite 事务模型。</p>
              </div>
              <script>
                fetch('http://127.0.0.1:{type(self).cdp_port}/json/version').catch(() => {{}});
              </script>
            </body></html>"""
            self._send_html(200, html)
            return

        if path in {"/jobdetail/CC800001.htm", "/jobdetail/CC800002.htm"}:
            html = """<!doctype html>
            <html><head><meta charset="utf-8"><title>旧版详情-智联招聘</title></head>
            <body>
              <h1 class="summary-plane__title">旧版兼容岗位</h1>
              <div class="summary-plane__salary">1.5-2.2万</div>
              <div class="company__title">虚构旧版科技</div>
              <div class="describtion__detail-content">
                <p>岗位职责：1. 负责核心后端接口与测试保障。</p>
                <p>任职要求：熟悉 Python、FastAPI 与 SQLite。</p>
              </div>
            </body></html>"""
            self._send_html(200, html)
            return

        self.send_error(404)

    def _send_html(self, status: int, html: str) -> None:
        body = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        pass


def _page_targets(cdp_url: str) -> set[str]:
    with urlopen(f"{cdp_url}/json/list", timeout=2) as resp:
        rows = json.load(resp)
    return {row["id"] for row in rows if row.get("type") == "page"}


@pytest.fixture(scope="module")
def local_zhilian_browser(tmp_path_factory):
    profile = tmp_path_factory.mktemp("zhilian-cdp-profile")
    server = ThreadingHTTPServer(("127.0.0.1", 0), ZhilianMockHandler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()

    process = subprocess.Popen(
        [
            str(BROWSER),
            f"--user-data-dir={profile}",
            "--remote-debugging-port=0",
            "--headless=new",
            "--no-first-run",
            "--no-sandbox",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-sync",
            "--disable-default-apps",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    watchdog = threading.Timer(45, process.kill)
    watchdog.daemon = True
    watchdog.start()
    try:
        active = profile / "DevToolsActivePort"
        deadline = time.monotonic() + 10
        port = None
        while time.monotonic() < deadline:
            assert process.poll() is None
            if active.exists():
                try:
                    lines = active.read_text(encoding="utf-8").splitlines()
                    if lines and lines[0].strip().isdigit():
                        port = int(lines[0].strip())
                        break
                except (OSError, ValueError):
                    pass
            time.sleep(0.05)
        assert port is not None, "DevToolsActivePort did not become readable"
        ZhilianMockHandler.cdp_port = port
        cdp_url = f"http://127.0.0.1:{port}"
        origin = f"http://127.0.0.1:{server.server_port}"
        yield cdp_url, origin
    finally:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=1)
        watchdog.cancel()
        server.shutdown()
        worker.join(timeout=2)
        server.server_close()


def _make_fast_connector(cdp_url: str, origin: str, **extra) -> ZhilianNativeChromeConnector:
    extra.setdefault("list_delay_range", (0.0, 0.0))
    extra.setdefault("detail_delay_range", (0.0, 0.0))
    extra.setdefault("search_confirm_timeout", 4.0)
    extra.setdefault("search_poll_interval", 0.1)
    extra.setdefault("scroll_load_timeout", 1.5)
    extra.setdefault("scroll_poll_interval", 0.08)
    extra.setdefault("scroll_step_delay", 0.05)
    extra.setdefault("split_detail_timeout", 4.0)
    extra.setdefault("split_detail_poll_interval", 0.08)
    extra.setdefault("split_click_retry_delay", 0.08)
    extra.setdefault("risk_confirm_delay", 0.0)
    extra.setdefault("list_timeout", 8.0)
    extra.setdefault("detail_timeout", 1.2)
    return ZhilianNativeChromeConnector(
        cdp_url,
        delay_multiplier=1.0,
        _test_origin=origin,
        **extra,
    )


def test_zhilian_native_cdp_jobs_direct_search_filters_vue_clamp_retry_backfill_and_post_filter(
    local_zhilian_browser, tmp_path: Path, monkeypatch
) -> None:
    cdp_url, origin = local_zhilian_browser
    before_targets = _page_targets(cdp_url)
    ZhilianMockHandler.mode = "split"
    ZhilianMockHandler.requests.clear()

    db_path = tmp_path / "db" / "zhilian_split.sqlite3"
    initialize_database(db_path)
    ProfileRepository(db_path).save_preference(JobPreferences(salary_min_k=10, salary_max_k=25), None)
    repo = CollectionRepository(db_path)

    seen_connectors: list[ZhilianNativeChromeConnector] = []

    def factory(url, **kwargs):
        conn = _make_fast_connector(url, origin, stopped=kwargs.get("stopped"))
        seen_connectors.append(conn)
        return conn

    from backend.collection import runner as runner_mod
    monkeypatch.setattr(runner_mod, "ZhilianChromeConnector", factory)

    req = CreateTaskRequest(
        platform="zhilian",
        search={
            "cities": ["北京"],
            "keywords": ["Python"],
            "zhilian_filters": {
                "sl": "10001,15000",
                "el": ["4", "3"],
                "we": ["-1", "0103"],
                "ct": ["5"],
                "fs": ["7"],
                "cs": ["3"],
                "et": ["2"],
            },
            "connector_mode": "chrome",
            "cdp_url": cdp_url,
        },
        settings={"max_batches_per_combo": 2},
    )
    tid = repo.create_task(
        "local-basic",
        req.search.model_dump(mode="json"),
        req.settings.model_dump(mode="json"),
        platform="zhilian",
        local_salary_filter={"min_k": 10, "max_k": 25},
    )
    finished = CollectionRunner(repo, PreparationService(db_path)).run(tid)

    assert finished["status"] == "completed", (finished["stop_reason"], finished["cursor"])
    assert finished["stop_reason"] == "confirmed_site_end"
    assert finished["counts"]["scanned"] == 3, (finished["counts"], seen_connectors[0].actions)
    assert finished["counts"]["detail_success"] == 2, (finished["counts"], seen_connectors[0].actions)
    assert finished["counts"]["salary_filtered"] == 1
    assert finished["counts"]["filtered"] == 1

    # Direct /jobs/ URL navigated with all 7 verified official filters
    parsed_req = urlsplit(ZhilianMockHandler.requests[0])
    assert parsed_req.path == "/jobs/"
    assert parse_qs(parsed_req.query) == {
        "pageMode": ["search"],
        "jl": ["530"],
        "kw": ["Python"],
        "sl": ["10001,15000"],
        "el": ["4,3"],
        "we": ["-1,0103"],
        "ct": ["5"],
        "fs": ["7"],
        "cs": ["3"],
        "et": ["2"],
    }

    conn = seen_connectors[0]
    assert "zhilian_split_click_miss:CC500002:attempt=1" in conn.actions
    assert "zhilian_split_click:CC500002:attempt=2" in conn.actions

    with connect(db_path) as cx:
        jobs = {r["stable_job_id"]: dict(r) for r in cx.execute("SELECT * FROM jobs").fetchall()}
        assert set(jobs.keys()) == {"CC500001", "CC500002"}
        # Full title from aria-label (not truncated ellipsis), ID from __vue__.job.number, company backfilled
        assert jobs["CC500001"]["title"] == "Python 高级后端开发工程师（完整无截断标题）"
        assert jobs["CC500001"]["company"] == "虚构智联分栏回填科技"
        assert jobs["CC500001"]["city"] == "北京"
        assert jobs["CC500001"]["normalized_url"] == "https://www.zhaopin.com/jobdetail/CC500001.htm"
        assert jobs["CC500002"]["company"] == "虚构智联滚屏重试数科"
        assert cx.execute("SELECT count(*) FROM job_chat_bindings").fetchone()[0] == 0

    assert conn.cleanup_receipt is not None and conn.cleanup_receipt["owned_closed"] is True
    assert _page_targets(cdp_url) == before_targets


def test_zhilian_native_cdp_jobs_scroll_pagination_resume_no_progress_and_legacy_sou_fallback(
    local_zhilian_browser, tmp_path: Path, monkeypatch
) -> None:
    cdp_url, origin = local_zhilian_browser
    before_targets = _page_targets(cdp_url)
    cd_root = tmp_path / "cd_scroll"
    cd_root.mkdir(parents=True, exist_ok=True)
    cooldown = RiskCooldownStore(cd_root, default_minutes=15)

    from backend.collection import runner as runner_mod

    try:
        # 1. Multi-batch window scroll pagination on /jobs/ until "没有更多了" -> confirmed_site_end
        ZhilianMockHandler.mode = "scroll_paged"
        ZhilianMockHandler.requests.clear()
        db1 = tmp_path / "db_scroll" / "s1.sqlite3"
        initialize_database(db1)
        repo1 = CollectionRepository(db1)
        monkeypatch.setattr(
            runner_mod,
            "ZhilianChromeConnector",
            lambda url, **kw: _make_fast_connector(url, origin, stopped=kw.get("stopped")),
        )
        req1 = CreateTaskRequest(
            platform="zhilian",
            search={"cities": ["广州"], "keywords": ["Python"], "connector_mode": "chrome", "cdp_url": cdp_url},
            settings={"max_batches_per_combo": 3},
        )
        tid1 = repo1.create_task("local-basic", req1.search.model_dump(mode="json"), req1.settings.model_dump(mode="json"), platform="zhilian")
        res1 = CollectionRunner(repo1, PreparationService(db1), risk_cooldown_store=cooldown).run(tid1)
        assert res1["status"] == "completed", (res1["stop_reason"], res1["counts"])
        assert res1["stop_reason"] == "confirmed_site_end"
        assert res1["counts"]["scanned"] == 3
        assert res1["counts"]["detail_success"] == 3
        with connect(db1) as cx:
            ids1 = {r[0] for r in cx.execute("SELECT stable_job_id FROM jobs").fetchall()}
        assert ids1 == {"CC700001", "CC700002", "CC700003"}
        assert _page_targets(cdp_url) == before_targets

        # 2. Resume recovery (fresh connector starting at batch_number=2 scrolls smoothly to batch 2 new card)
        with _make_fast_connector(cdp_url, origin) as conn_resume:
            batch2_cards = conn_resume.list_batch(2, {"cities": ["广州"], "keywords": ["Python"]})
            assert [c.stable_job_id for c in batch2_cards] == ["CC700003"]
            assert conn_resume.list_state == "confirmed_end"
        assert _page_targets(cdp_url) == before_targets

        # 3. Scroll timeout with no new cards and no "没有更多了" -> no_progress -> paused cleanly, ZERO cooldown
        ZhilianMockHandler.mode = "scroll_stuck"
        db_stuck = tmp_path / "db_stuck" / "s_stuck.sqlite3"
        initialize_database(db_stuck)
        repo_stuck = CollectionRepository(db_stuck)
        monkeypatch.setattr(
            runner_mod,
            "ZhilianChromeConnector",
            lambda url, **kw: _make_fast_connector(url, origin, stopped=kw.get("stopped"), scroll_load_timeout=0.5),
        )
        req_stuck = CreateTaskRequest(
            platform="zhilian",
            search={"cities": ["广州"], "keywords": ["Python"], "connector_mode": "chrome", "cdp_url": cdp_url},
            settings={"max_batches_per_combo": 2},
        )
        tid_stuck = repo_stuck.create_task("local-basic", req_stuck.search.model_dump(mode="json"), req_stuck.settings.model_dump(mode="json"), platform="zhilian")
        res_stuck = CollectionRunner(repo_stuck, PreparationService(db_stuck), risk_cooldown_store=cooldown).run(tid_stuck)
        assert res_stuck["status"] == "paused"
        assert res_stuck["stop_reason"] == "list_no_progress_end_unknown"
        assert cooldown.status(platform="zhilian")["active"] is False
        assert _page_targets(cdp_url) == before_targets

        # 4. Legacy /sou/ redirect fallback preserves build_zhilian_page_url (/p2) pagination
        ZhilianMockHandler.mode = "legacy_sou_redirect"
        ZhilianMockHandler.requests.clear()
        db_sou = tmp_path / "db_sou" / "s_sou.sqlite3"
        initialize_database(db_sou)
        repo_sou = CollectionRepository(db_sou)
        monkeypatch.setattr(
            runner_mod,
            "ZhilianChromeConnector",
            lambda url, **kw: _make_fast_connector(url, origin, stopped=kw.get("stopped")),
        )
        req_sou = CreateTaskRequest(
            platform="zhilian",
            search={"cities": ["北京"], "keywords": ["Python"], "connector_mode": "chrome", "cdp_url": cdp_url},
            settings={"max_batches_per_combo": 2},
        )
        tid_sou = repo_sou.create_task("local-basic", req_sou.search.model_dump(mode="json"), req_sou.settings.model_dump(mode="json"), platform="zhilian")
        res_sou = CollectionRunner(repo_sou, PreparationService(db_sou)).run(tid_sou)
        assert res_sou["status"] == "completed", (res_sou["stop_reason"], res_sou["counts"])
        assert any("/sou/jl530/kwLEGACY/p2" in r for r in ZhilianMockHandler.requests)
        with connect(db_sou) as cx:
            ids_sou = {r[0] for r in cx.execute("SELECT stable_job_id FROM jobs").fetchall()}
        assert ids_sou == {"CC800001", "CC800002"}
        assert _page_targets(cdp_url) == before_targets
    finally:
        ZhilianMockHandler.mode = "split"


def test_zhilian_native_cdp_classic_layout_timeout_skip_and_login_walls(
    local_zhilian_browser, tmp_path: Path, monkeypatch
) -> None:
    cdp_url, origin = local_zhilian_browser
    before_targets = _page_targets(cdp_url)
    ZhilianMockHandler.mode = "classic"
    ZhilianMockHandler.requests.clear()

    db_path = tmp_path / "db" / "zhilian_classic.sqlite3"
    initialize_database(db_path)
    repo = CollectionRepository(db_path)

    seen_connectors: list[ZhilianNativeChromeConnector] = []

    def factory(url, **kwargs):
        conn = _make_fast_connector(url, origin, stopped=kwargs.get("stopped"), detail_timeout=1.0)
        seen_connectors.append(conn)
        return conn

    from backend.collection import runner as runner_mod
    monkeypatch.setattr(runner_mod, "ZhilianChromeConnector", factory)

    req = CreateTaskRequest(
        platform="zhilian",
        search={"cities": ["上海"], "keywords": ["Python"], "connector_mode": "chrome", "cdp_url": cdp_url},
        settings={"max_batches_per_combo": 1},
    )
    tid = repo.create_task("local-basic", req.search.model_dump(mode="json"), req.settings.model_dump(mode="json"), platform="zhilian")
    finished = CollectionRunner(repo, PreparationService(db_path)).run(tid)

    assert finished["status"] == "completed", (finished["stop_reason"], finished["cursor"])
    assert finished["counts"]["scanned"] == 2
    assert finished["counts"]["detail_failed"] == 1
    assert finished["counts"]["detail_success"] == 1

    with connect(db_path) as cx:
        rows = cx.execute("SELECT stable_job_id, company, city FROM jobs").fetchall()
        assert [(r["stable_job_id"], r["company"], r["city"]) for r in rows] == [
            ("CC600002", "虚构经典页回填科技有限公司", "上海")
        ]
    conn = seen_connectors[0]
    assert conn.cleanup_receipt is not None and conn.cleanup_receipt["owned_closed"] is True
    assert conn.cleanup_receipt["detail_tab_creations"] == 1
    assert _page_targets(cdp_url) == before_targets

    cd_root = tmp_path / "cd"
    cd_root.mkdir(parents=True, exist_ok=True)
    cooldown = RiskCooldownStore(cd_root, default_minutes=15)

    for wall_mode in ("login_modal", "login_route"):
        cooldown.clear(platform="zhilian")
        ZhilianMockHandler.mode = wall_mode
        db_wall = tmp_path / f"db_{wall_mode}" / "wall.sqlite3"
        initialize_database(db_wall)
        repo_wall = CollectionRepository(db_wall)
        tid_wall = repo_wall.create_task("local-basic", req.search.model_dump(mode="json"), req.settings.model_dump(mode="json"), platform="zhilian")
        res_wall = CollectionRunner(repo_wall, PreparationService(db_wall), risk_cooldown_store=cooldown).run(tid_wall)
        assert res_wall["status"] == "failed", (wall_mode, res_wall["stop_reason"])
        assert res_wall["stop_reason"] == "safety_login_required", (wall_mode, res_wall["stop_reason"])
        assert cooldown.status(platform="zhilian")["active"] is True
        assert cooldown.status(platform="boss")["active"] is False
        assert _page_targets(cdp_url) == before_targets
    ZhilianMockHandler.mode = "split"


def test_zhilian_native_cdp_slow_reused_detail_zero_result_hydration_closed_transient_and_split_first_card(
    local_zhilian_browser, tmp_path: Path, monkeypatch
) -> None:
    cdp_url, origin = local_zhilian_browser
    before_targets = _page_targets(cdp_url)
    cd_root = tmp_path / "cd_hardening"
    cd_root.mkdir(parents=True, exist_ok=True)
    cooldown = RiskCooldownStore(cd_root, default_minutes=15)

    from backend.collection import runner as runner_mod

    try:
        # 1. P0-4 + debug-port block
        ZhilianMockHandler.mode = "classic_slow"
        ZhilianMockHandler.detail_delay_seconds = {"/jobdetail/CC600004.htm": 0.35}
        db_slow = tmp_path / "db_slow" / "z_slow.sqlite3"
        initialize_database(db_slow)
        repo_slow = CollectionRepository(db_slow)
        seen_slow: list[ZhilianNativeChromeConnector] = []

        def slow_factory(url, **kw):
            c = _make_fast_connector(url, origin, stopped=kw.get("stopped"), detail_timeout=3.0)
            seen_slow.append(c)
            return c

        monkeypatch.setattr(runner_mod, "ZhilianChromeConnector", slow_factory)
        req_sh = CreateTaskRequest(
            platform="zhilian",
            search={"cities": ["上海"], "keywords": ["Python"], "connector_mode": "chrome", "cdp_url": cdp_url},
            settings={"max_batches_per_combo": 1},
        )
        t_slow = repo_slow.create_task("local-basic", req_sh.search.model_dump(mode="json"), req_sh.settings.model_dump(mode="json"), platform="zhilian")
        r_slow = CollectionRunner(repo_slow, PreparationService(db_slow), risk_cooldown_store=cooldown).run(t_slow)
        assert r_slow["status"] == "completed", (r_slow["stop_reason"], r_slow["counts"])
        assert r_slow["counts"]["detail_success"] == 2
        assert r_slow["counts"]["detail_unavailable"] == 0
        assert seen_slow[0].detail_tab_creations == 1
        assert any(f":{ZhilianMockHandler.cdp_port}/json/list" in u for u in seen_slow[0].blocked_requests)
        assert any(f":{ZhilianMockHandler.cdp_port}/json/version" in u for u in seen_slow[0].blocked_requests)
        assert cooldown.status(platform="zhilian")["active"] is False
        assert _page_targets(cdp_url) == before_targets
        ZhilianMockHandler.detail_delay_seconds = {}

        # 2. P0-5: 0-result search page with <header>立即登录</header> -> confirmed_site_end, ZERO cooldown!
        ZhilianMockHandler.mode = "zero_result"
        db_zero = tmp_path / "db_zero" / "z_zero.sqlite3"
        initialize_database(db_zero)
        repo_zero = CollectionRepository(db_zero)
        req_bj = CreateTaskRequest(
            platform="zhilian",
            search={"cities": ["北京"], "keywords": ["Python"], "connector_mode": "chrome", "cdp_url": cdp_url},
            settings={"max_batches_per_combo": 1},
        )
        t_zero = repo_zero.create_task("local-basic", req_bj.search.model_dump(mode="json"), req_bj.settings.model_dump(mode="json"), platform="zhilian")
        r_zero = CollectionRunner(repo_zero, PreparationService(db_zero), risk_cooldown_store=cooldown).run(t_zero)
        assert r_zero["status"] == "completed", (r_zero["stop_reason"], r_zero["counts"])
        assert r_zero["stop_reason"] == "confirmed_site_end"
        assert r_zero["counts"]["scanned"] == 0
        assert cooldown.status(platform="zhilian")["active"] is False
        assert _page_targets(cdp_url) == before_targets

        # 3. P0-5: SPA hydration loading transition + closed detail page with <header>立即登录</header> -> job_closed skip, ZERO cooldown!
        ZhilianMockHandler.mode = "hydration_loading"
        db_hyd = tmp_path / "db_hyd" / "z_hyd.sqlite3"
        initialize_database(db_hyd)
        repo_hyd = CollectionRepository(db_hyd)
        t_hyd = repo_hyd.create_task("local-basic", req_bj.search.model_dump(mode="json"), req_bj.settings.model_dump(mode="json"), platform="zhilian")
        r_hyd = CollectionRunner(repo_hyd, PreparationService(db_hyd), risk_cooldown_store=cooldown).run(t_hyd)
        assert r_hyd["status"] == "completed", (r_hyd["stop_reason"], r_hyd["counts"])
        assert r_hyd["counts"]["scanned"] == 1
        assert r_hyd["counts"]["detail_unavailable"] == 1
        assert cooldown.status(platform="zhilian")["active"] is False
        assert _page_targets(cdp_url) == before_targets

        # 4. P0-5: Real Node CDP soft_safety_return + risk_confirm_delay
        ZhilianMockHandler.mode = "transient_login"
        cleared_during_wait: list[bool] = []
        holder: list[ZhilianNativeChromeConnector] = []

        def clear_dialog_on_confirm_wait(_seconds: float, _stopped) -> bool:
            cleared_during_wait.append(True)
            holder[0]._read_tab("() => { window.__removeTransient && window.__removeTransient(); return true; }", time.monotonic() + 3.0, tab="list")
            return False

        with _make_fast_connector(cdp_url, origin, risk_confirm_delay=0.2, delay_fn=clear_dialog_on_confirm_wait) as c_trans:
            holder.append(c_trans)
            c_trans._navigate_tab(f"{origin}/jobs/?pageMode=search&jl=530&kw=Python", time.monotonic() + 5.0, tab="list")
            ready_deadline = time.monotonic() + 3.0
            while time.monotonic() < ready_deadline:
                mounted = c_trans._read_tab("() => Boolean(document.getElementById('transient-dlg'))", time.monotonic() + 3.0, tab="list")
                if mounted is True:
                    break
                time.sleep(0.05)
            res = c_trans._zhilian_safety(time.monotonic() + 5.0, mode="list", tab="list")
            assert res == ""
            assert cleared_during_wait == [True]
            assert "safety_transient_cleared:list:login_required" in c_trans.actions
        assert cooldown.status(platform="zhilian")["active"] is False
        assert _page_targets(cdp_url) == before_targets

        ZhilianMockHandler.mode = "login_modal"
        db_pers = tmp_path / "db_pers" / "z_pers.sqlite3"
        initialize_database(db_pers)
        repo_pers = CollectionRepository(db_pers)
        monkeypatch.setattr(
            runner_mod,
            "ZhilianChromeConnector",
            lambda url, **kw: _make_fast_connector(url, origin, stopped=kw.get("stopped"), risk_confirm_delay=0.15),
        )
        t_pers = repo_pers.create_task("local-basic", req_bj.search.model_dump(mode="json"), req_bj.settings.model_dump(mode="json"), platform="zhilian")
        r_pers = CollectionRunner(repo_pers, PreparationService(db_pers), risk_cooldown_store=cooldown).run(t_pers)
        assert r_pers["status"] == "failed"
        assert r_pers["stop_reason"] == "safety_login_required"
        assert cooldown.status(platform="zhilian")["active"] is True
        cooldown.clear(platform="zhilian")
        assert _page_targets(cdp_url) == before_targets

        # 5. P1-10: Split-pane card_index=0 with NO data-positionid already selected in right pane ->
        #    extracts immediately via a.job-detail-view-more, backfills normalized_url & city!
        ZhilianMockHandler.mode = "split_no_id_first"
        db_sp = tmp_path / "db_sp" / "z_sp.sqlite3"
        initialize_database(db_sp)
        repo_sp = CollectionRepository(db_sp)
        monkeypatch.setattr(runner_mod, "ZhilianChromeConnector", slow_factory)
        t_sp = repo_sp.create_task("local-basic", req_bj.search.model_dump(mode="json"), req_bj.settings.model_dump(mode="json"), platform="zhilian")
        r_sp = CollectionRunner(repo_sp, PreparationService(db_sp), risk_cooldown_store=cooldown).run(t_sp)
        assert r_sp["status"] == "completed", (r_sp["stop_reason"], r_sp["counts"])
        assert r_sp["counts"]["detail_success"] == 1
        with connect(db_sp) as cx:
            row = cx.execute("SELECT stable_job_id, normalized_url, city, company FROM jobs").fetchone()
            assert row["stable_job_id"].startswith("zl")
            assert row["normalized_url"] == "https://www.zhaopin.com/jobdetail/CC900001J40001.htm"
            assert row["city"] == "北京"
            assert row["company"] == "虚构分栏首条科技"
        assert _page_targets(cdp_url) == before_targets
    finally:
        ZhilianMockHandler.detail_delay_seconds = {}
        ZhilianMockHandler.mode = "split"


def test_zhilian_native_cdp_tall_scroll_max_scroll_y_and_space_city_normalization(
    local_zhilian_browser, tmp_path: Path, monkeypatch
) -> None:
    """Regression: scrollHeight (~12000px) >> innerHeight must compute maxScrollY = scrollHeight - viewportH and load batch 2 without scroll_timeout."""
    cdp_url, origin = local_zhilian_browser
    before_targets = _page_targets(cdp_url)
    ZhilianMockHandler.mode = "scroll_tall_11970"
    ZhilianMockHandler.requests.clear()

    db_path = tmp_path / "db_tall" / "z_tall.sqlite3"
    initialize_database(db_path)
    repo = CollectionRepository(db_path)
    seen: list[ZhilianNativeChromeConnector] = []

    def factory(url, **kwargs):
        conn = _make_fast_connector(url, origin, stopped=kwargs.get("stopped"), scroll_load_timeout=3.0)
        seen.append(conn)
        return conn

    from backend.collection import runner as runner_mod
    monkeypatch.setattr(runner_mod, "ZhilianChromeConnector", factory)

    try:
        req = CreateTaskRequest(
            platform="zhilian",
            search={"cities": ["广州"], "keywords": ["Python"], "connector_mode": "chrome", "cdp_url": cdp_url},
            settings={"max_batches_per_combo": 3},
        )
        tid = repo.create_task("local-basic", req.search.model_dump(mode="json"), req.settings.model_dump(mode="json"), platform="zhilian")
        finished = CollectionRunner(repo, PreparationService(db_path)).run(tid)

        assert finished["status"] == "completed", (finished["stop_reason"], finished["counts"], seen[0].actions)
        assert finished["stop_reason"] == "confirmed_site_end"
        assert finished["counts"]["scanned"] == 3
        assert finished["counts"]["filtered"] == 0
        assert finished["counts"]["detail_success"] == 3
        assert any(":bottom=True" in a for a in seen[0].actions)

        with connect(db_path) as cx:
            rows = {r["stable_job_id"]: r["city"] for r in cx.execute("SELECT stable_job_id, city FROM jobs").fetchall()}
        assert rows == {"CC720001": "广州", "CC720002": "广州", "CC720003": "广州"}
        assert _page_targets(cdp_url) == before_targets
    finally:
        ZhilianMockHandler.mode = "split"
