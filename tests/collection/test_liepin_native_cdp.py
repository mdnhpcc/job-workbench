"""Fast local offline CDP end-to-end tests for LiepinNativeChromeConnector (no @pytest.mark.slow, <20s)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

import pytest

from backend.collection.connectors.fixture import SafetySignal
from backend.collection.connectors.liepin import LiepinNativeChromeConnector
from backend.collection.connectors.native_cdp import JobUnavailableError
from backend.collection.repository import CollectionRepository
from backend.collection.runner import CollectionRunner
from backend.collection.schemas import CreateTaskRequest
from backend.db import connect, initialize_database
from backend.preparation.service import PreparationService


ROOT = Path(__file__).resolve().parents[2]
BROWSER = ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe"

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not BROWSER.is_file(),
    reason="Local Windows offline Chromium binary required",
)


class LiepinMockHandler(BaseHTTPRequestHandler):
    list_mode = "normal"  # "normal" | "captcha" | "timeout_mix" | "timeout_three" | "split_new" | "split_interactive" | "split_collision"
    requests: list[str] = []
    cdp_port: int = 0
    detail_delay_seconds: dict[str, float] = {}

    def do_GET(self) -> None:
        type(self).requests.append(self.path)
        parsed = urlsplit(self.path)
        path = parsed.path

        if path == "/api/spa-ping":
            payload = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        if path.startswith("/zhaopin"):
            if type(self).list_mode == "captcha":
                body = (
                    '<div role="dialog" style="width:300px;height:180px;">'
                    "请完成安全验证后继续访问，拖动滑块完成验证码校验"
                    "</div>"
                )
            elif type(self).list_mode == "timeout_mix":
                body = """
                <div style="height:1800px;">
                  <div class="job-detail-box">
                    <a data-nick="job-detail-job-info" data-jobid="19600101" href="/job/19600101.shtml">
                      <span class="ellipsis-1">超时岗位1</span><span class="job-dq-box">【广州-天河区】</span>
                    </a>
                    <div data-nick="job-detail-company-info"><span class="ellipsis-1">虚构超时科技</span></div>
                    <span class="job-salary">1-2万</span>
                  </div>
                  <div class="job-detail-box">
                    <a data-nick="job-detail-job-info" data-jobid="19600002" href="/job/19600002.shtml">
                      <span class="ellipsis-1">后续正常岗位2</span><span class="job-dq-box">【广州-越秀区】</span>
                    </a>
                    <div data-nick="job-detail-company-info"><span class="ellipsis-1">虚构恢复科技</span></div>
                    <span class="job-salary">1.2-1.8万</span>
                  </div>
                </div>
                """
            elif type(self).list_mode == "timeout_three":
                body = """
                <div style="height:1800px;">
                  <div class="job-detail-box">
                    <a data-nick="job-detail-job-info" data-jobid="19600101" href="/job/19600101.shtml">
                      <span class="ellipsis-1">连超岗位1</span><span class="job-dq-box">【广州-天河区】</span>
                    </a>
                    <div data-nick="job-detail-company-info"><span class="ellipsis-1">虚构超时科技</span></div>
                  </div>
                  <div class="job-detail-box">
                    <a data-nick="job-detail-job-info" data-jobid="19600102" href="/job/19600102.shtml">
                      <span class="ellipsis-1">连超岗位2</span><span class="job-dq-box">【广州-天河区】</span>
                    </a>
                    <div data-nick="job-detail-company-info"><span class="ellipsis-1">虚构超时科技</span></div>
                  </div>
                  <div class="job-detail-box">
                    <a data-nick="job-detail-job-info" data-jobid="19600103" href="/job/19600103.shtml">
                      <span class="ellipsis-1">连超岗位3</span><span class="job-dq-box">【广州-天河区】</span>
                    </a>
                    <div data-nick="job-detail-company-info"><span class="ellipsis-1">虚构超时科技</span></div>
                  </div>
                  <div class="job-detail-box">
                    <a data-nick="job-detail-job-info" data-jobid="19600002" href="/job/19600002.shtml">
                      <span class="ellipsis-1">不该继续抓的岗位4</span><span class="job-dq-box">【广州-天河区】</span>
                    </a>
                    <div data-nick="job-detail-company-info"><span class="ellipsis-1">虚构恢复科技</span></div>
                  </div>
                </div>
                """
            elif type(self).list_mode == "split_new":
                body = """
                <div class="job-list-box" style="height:240px;overflow-y:auto;">
                  <div style="height:1800px;">
                    <div class="job-list-item">
                      <div class="job-card-pc-container search-job-card"
                           data-tlg-elem-id="c_pc_search_kw_job_card"
                           data-tlg-ext="%7B%22jobId%22%3A%2219610001%22%2C%22jobKind%22%3A%222%22%7D">
                        <div>
                          <span title="Python 高级后端工程师">Python 高级后端...</span>
                          <span>10-14k·14薪</span>
                        </div>
                        <div>
                          <span>广州-番禺区</span>
                          <span>3-5年</span>
                          <span>统招本科</span>
                        </div>
                        <div data-nick="job-detail-company-info">
                          <span title="虚构双栏数科有限公司">虚构双栏数科...</span>
                        </div>
                      </div>
                    </div>
                    <div class="job-list-item">
                      <div class="job-card-pc-container search-job-card"
                           data-tlg-elem-id="c_pc_search_kw_job_card"
                           data-tlg-scm="rec.0.0&cid=2_19610002&pos=1">
                        <div>
                          <span title="AI 应用实习研发">AI 应用实习研发</span>
                          <span>250-400元/天</span>
                        </div>
                        <div>
                          <span>广州-天河区</span>
                          <span>经验不限</span>
                          <span>本科</span>
                        </div>
                        <div data-nick="job-detail-company-info">
                          <span class="ellipsis-1">虚构智算实验室</span>
                        </div>
                      </div>
                    </div>
                    <div class="job-list-item">
                      <div class="job-card-pc-container search-job-card"
                           data-tlg-elem-id="c_pc_search_kw_job_card"
                           data-tlg-ext='{"jobId":"19610003"}'>
                        <div>
                          <span title="异地后端专家">异地后端专家</span>
                          <span>1-2万</span>
                        </div>
                        <div>
                          <span>上海-徐汇区</span>
                          <span>5-10年</span>
                          <span>硕士</span>
                        </div>
                        <div data-nick="job-detail-company-info">
                          <span title="虚构沪上科技">虚构沪上科技</span>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
                <script>
                  window.__listBoxScrollEvents = 0;
                  document.querySelector('.job-list-box').addEventListener('scroll', () => {
                    window.__listBoxScrollEvents += 1;
                  });
                </script>
                """
            elif type(self).list_mode == "split_interactive":
                body = """
                <div style="display:flex;gap:16px;">
                  <div class="job-list-box" style="width:380px;height:400px;overflow-y:auto;">
                    <div style="height:1200px;">
                      <div class="job-list-item" id="item-direct">
                        <div class="job-card-pc-container search-job-card active"
                             data-tlg-elem-id="c_pc_search_kw_job_card"
                             data-tlg-ext="%7B%22jobId%22%3A%2287236607%22%2C%22jobKind%22%3A%222%22%7D">
                          <div>
                            <span title="Python 双栏直招架构师">Python 双栏直招架构师</span>
                            <span>1.5-2.5万·14薪</span>
                          </div>
                          <div><span>广州-天河区</span><span>3-5年</span><span>本科</span></div>
                          <div data-nick="job-detail-company-info"><span title="虚构双栏直招科技">虚构双栏直招科技</span></div>
                        </div>
                      </div>
                      <div class="job-list-item" id="item-headhunter">
                        <div class="job-card-pc-container search-job-card"
                             data-tlg-elem-id="c_pc_search_kw_job_card"
                             data-tlg-ext="%7B%22jobId%22%3A%2286145311%22%2C%22jobKind%22%3A%221%22%7D">
                          <div>
                            <span title="Python AI 猎头核心岗">Python AI 猎头核心岗</span>
                            <span>2-3万</span>
                          </div>
                          <div><span>广州-越秀区</span><span>5-10年</span><span>本科</span></div>
                          <div data-nick="job-detail-company-info"><span title="虚构某知名科技企业">虚构某知名科技企业</span></div>
                        </div>
                      </div>
                      <div class="job-list-item" id="item-fallback">
                        <div class="job-card-pc-container search-job-card"
                             data-tlg-elem-id="c_pc_search_kw_job_card"
                             data-tlg-ext="%7B%22jobId%22%3A%2286145399%22%2C%22jobKind%22%3A%221%22%7D">
                          <div>
                            <span title="Python 降级独立页猎头岗">Python 降级独立页猎头岗</span>
                            <span>1.8-2.6万</span>
                          </div>
                          <div><span>广州-海珠区</span><span>3-5年</span><span>本科</span></div>
                          <div data-nick="job-detail-company-info"><span title="虚构降级科技">虚构降级科技</span></div>
                        </div>
                      </div>
                    </div>
                  </div>
                  <div class="search-job-detail-card" style="width:520px;min-height:360px;">
                    <h2 id="d-title">Python 双栏直招架构师</h2>
                    <div class="meta-row">
                      <span id="d-salary">1.5-2.5万·14薪</span>
                      <span id="d-city">广州-天河区</span>
                      <span id="d-exp">3-5年</span>
                      <span id="d-edu">本科</span>
                    </div>
                    <div class="action-bar">
                      <button type="button" onclick="window.__writeClicks++">聊一聊</button>
                      <button type="button" onclick="window.__writeClicks++">收藏</button>
                      <button type="button" onclick="window.__writeClicks++">举报</button>
                    </div>
                    <section id="d-hr">
                      <span id="d-hr-name">林经理</span>
                      <span id="d-hr-title">招聘负责人</span>
                      <span id="d-hr-active">今日活跃</span>
                    </section>
                    <section id="d-desc-sec">
                      <h3>职位描述</h3>
                      <div id="d-desc">岗位职责：1. 负责双栏直招核心 Python 后端平台架构与稳定性建设。2. 维护高质量自动化测试流水线。任职要求：熟悉 Python、FastAPI 与 SQLite。</div>
                    </section>
                    <section id="d-other-sec">
                      <h3>其他信息</h3>
                      <div id="d-other">所属部门：基础架构部</div>
                    </section>
                    <section id="d-company-sec">
                      <h3>公司信息</h3>
                      <div id="d-company">虚构双栏直招科技</div>
                    </section>
                  </div>
                </div>
                <script>
                  window.__writeClicks = 0;
                  window.__innerClicks = [];
                  const DETAILS = {
                    '87236607': {
                      title: 'Python 双栏直招架构师',
                      salary: '1.5-2.5万·14薪',
                      city: '广州-天河区',
                      hrName: '林经理',
                      hrTitle: '招聘负责人',
                      hrActive: '今日活跃',
                      desc: '岗位职责：1. 负责双栏直招核心 Python 后端平台架构与稳定性建设。2. 维护高质量自动化测试流水线。任职要求：熟悉 Python、FastAPI 与 SQLite。',
                      other: '所属部门：基础架构部',
                      company: '虚构双栏直招科技',
                    },
                    '86145311': {
                      title: 'Python AI 猎头核心岗',
                      salary: '2-3万',
                      city: '广州-越秀区',
                      hrName: '陈顾问',
                      hrTitle: '资深猎头顾问',
                      hrActive: '刚刚活跃',
                      desc: '岗位职责：1. 负责 AI Agent 工作流编排与工具调用平台研发。2. 参与高并发检索与本地模型推理优化。任职要求：精通 Python 与分布式系统。',
                      other: '汇报对象：技术总监',
                      company: '虚构某知名科技企业',
                    },
                  };
                  document.querySelectorAll('.job-list-item .job-card-pc-container.search-job-card').forEach(card => {
                    card.addEventListener('click', (e) => {
                      e.stopPropagation();
                      const ext = JSON.parse(decodeURIComponent(card.getAttribute('data-tlg-ext')));
                      window.__innerClicks.push(ext.jobId);
                      // Intentionally do NOT switch detail card for 86145399 to test fallback to standalone /a/ tab
                      if (!DETAILS[ext.jobId]) return;
                      document.querySelectorAll('.search-job-card').forEach(c => c.classList.remove('active'));
                      card.classList.add('active');
                      const info = DETAILS[ext.jobId];
                      setTimeout(() => {
                        document.getElementById('d-title').textContent = info.title;
                        document.getElementById('d-salary').textContent = info.salary;
                        document.getElementById('d-city').textContent = info.city;
                        document.getElementById('d-hr-name').textContent = info.hrName;
                        document.getElementById('d-hr-title').textContent = info.hrTitle;
                        document.getElementById('d-hr-active').textContent = info.hrActive;
                        document.getElementById('d-desc').textContent = info.desc;
                        document.getElementById('d-other').textContent = info.other;
                        document.getElementById('d-company').textContent = info.company;
                      }, 60);
                    });
                  });
                </script>
                """
            elif type(self).list_mode == "split_collision":
                body = """
                <div style="display:flex;gap:16px;">
                  <div class="job-list-box" style="width:380px;height:400px;overflow-y:auto;">
                    <div style="height:1200px;">
                      <div class="job-list-item">
                        <div class="job-card-pc-container search-job-card active"
                             data-tlg-elem-id="c_pc_search_kw_job_card"
                             data-tlg-ext="%7B%22jobId%22%3A%2287236610%22%2C%22jobKind%22%3A%222%22%7D">
                          <div><span title="Python 后端工程师">Python 后端工程师</span><span>1.5-2万</span></div>
                          <div><span>广州-天河区</span><span>3-5年</span><span>本科</span></div>
                          <div data-nick="job-detail-company-info"><span title="A科技有限公司">A科技有限公司</span></div>
                        </div>
                      </div>
                      <div class="job-list-item">
                        <div class="job-card-pc-container search-job-card"
                             data-tlg-elem-id="c_pc_search_kw_job_card"
                             data-tlg-ext="%7B%22jobId%22%3A%2287236611%22%2C%22jobKind%22%3A%222%22%7D">
                          <div><span title="Python 后端工程师">Python 后端工程师</span><span>1.8-2.5万</span></div>
                          <div><span>广州-越秀区</span><span>3-5年</span><span>本科</span></div>
                          <div data-nick="job-detail-company-info"><span title="B智能有限公司">B智能有限公司</span></div>
                        </div>
                      </div>
                      <div class="job-list-item">
                        <div class="job-card-pc-container search-job-card"
                             data-tlg-elem-id="c_pc_search_kw_job_card"
                             data-tlg-ext="%7B%22jobId%22%3A%2287236612%22%2C%22jobKind%22%3A%222%22%7D">
                          <div><span title="AI产品经理">AI产品经理</span><span>2-3万</span></div>
                          <div><span>广州-海珠区</span><span>3-5年</span><span>本科</span></div>
                          <div data-nick="job-detail-company-info"><span title="丙数科有限公司">丙数科有限公司</span></div>
                        </div>
                      </div>
                      <div class="job-list-item">
                        <div class="job-card-pc-container search-job-card"
                             data-tlg-elem-id="c_pc_search_kw_job_card"
                             data-tlg-ext="%7B%22jobId%22%3A%2287236613%22%2C%22jobKind%22%3A%222%22%7D">
                          <div><span title="高级AI产品经理">高级AI产品经理</span><span>2.5-3.5万</span></div>
                          <div><span>广州-海珠区</span><span>5-10年</span><span>本科</span></div>
                          <div data-nick="job-detail-company-info"><span title="丙数科有限公司">丙数科有限公司</span></div>
                        </div>
                      </div>
                    </div>
                  </div>
                  <div class="search-job-detail-card" style="width:520px;min-height:360px;">
                    <h2 id="c-title">Python 后端工程师</h2>
                    <div class="meta-row">
                      <span id="c-salary">1.5-2万</span>
                      <span id="c-city">广州-天河区</span>
                      <span id="c-exp">3-5年</span>
                      <span id="c-edu">本科</span>
                    </div>
                    <section id="c-hr">
                      <span id="c-hr-name">张经理A</span>
                      <span id="c-hr-title">招聘主管A</span>
                      <span id="c-hr-active">今日活跃</span>
                    </section>
                    <section>
                      <h3>职位描述</h3>
                      <div id="c-desc">岗位职责：1. A科技专属后端研发，负责电商订单服务与高并发缓存体系建设。2. 维护自动化测试。任职要求：熟悉 Python、FastAPI 与 SQLite。</div>
                    </section>
                    <section>
                      <h3>公司信息</h3>
                      <div id="c-company">A科技有限公司</div>
                    </section>
                  </div>
                </div>
                <script>
                  const COLLISION_DETAILS = {
                    '87236610': {
                      title: 'Python 后端工程师',
                      salary: '1.5-2万',
                      city: '广州-天河区',
                      hrName: '张经理A',
                      hrTitle: '招聘主管A',
                      hrActive: '今日活跃',
                      desc: '岗位职责：1. A科技专属后端研发，负责电商订单服务与高并发缓存体系建设。2. 维护自动化测试。任职要求：熟悉 Python、FastAPI 与 SQLite。',
                      company: 'A科技有限公司',
                    },
                    '87236611': {
                      title: 'Python 后端工程师',
                      salary: '1.8-2.5万',
                      city: '广州-越秀区',
                      hrName: '李总监B',
                      hrTitle: '技术招聘B',
                      hrActive: '刚刚活跃',
                      desc: '岗位职责：1. B智能专属数据引擎研发，负责智能风控流式计算平台架构设计。2. 保障低延迟稳定运行。任职要求：熟悉 Python 与分布式调度。',
                      company: 'B智能有限公司',
                    },
                    '87236612': {
                      title: 'AI产品经理',
                      salary: '2-3万',
                      city: '广州-海珠区',
                      hrName: '王BP丙一',
                      hrTitle: '产品HRBP',
                      hrActive: '今日活跃',
                      desc: '岗位职责：1. 丙数科基础AI产品规划，负责智能客服对话流程设计与评测体系搭建。2. 协同算法团队落地需求。任职要求：熟悉大模型应用场景。',
                      company: '丙数科有限公司',
                    },
                    '87236613': {
                      title: '高级AI产品经理',
                      salary: '2.5-3.5万',
                      city: '广州-海珠区',
                      hrName: '赵总监丙二',
                      hrTitle: '高级招聘负责人',
                      hrActive: '本周活跃',
                      desc: '岗位职责：1. 丙数科高级AI产品战略统筹，主导企业级多Agent平台商业化与定价体系建设。2. 带领产品小组完成核心大客户交付。任职要求：5年以上B端AI产品经验。',
                      company: '丙数科有限公司',
                    },
                  };
                  document.querySelectorAll('.job-list-item .job-card-pc-container.search-job-card').forEach(card => {
                    card.addEventListener('click', (e) => {
                      e.stopPropagation();
                      const ext = JSON.parse(decodeURIComponent(card.getAttribute('data-tlg-ext')));
                      const info = COLLISION_DETAILS[ext.jobId];
                      if (!info) return;
                      document.querySelectorAll('.search-job-card').forEach(c => c.classList.remove('active'));
                      card.classList.add('active');
                      setTimeout(() => {
                        document.getElementById('c-title').textContent = info.title;
                        document.getElementById('c-salary').textContent = info.salary;
                        document.getElementById('c-city').textContent = info.city;
                        document.getElementById('c-hr-name').textContent = info.hrName;
                        document.getElementById('c-hr-title').textContent = info.hrTitle;
                        document.getElementById('c-hr-active').textContent = info.hrActive;
                        document.getElementById('c-desc').textContent = info.desc;
                        document.getElementById('c-company').textContent = info.company;
                      }, 70);
                    });
                  });
                </script>
                """
            else:
                body = f"""
                <div style="height:2600px;">
                  <div class="job-detail-box">
                    <a data-nick="job-detail-job-info" data-jobid="19600001" href="/job/19600001.shtml?d_sfrom=search">
                      <span class="ellipsis-1">招聘Python后端工程师</span>
                      <span class="job-dq-box">【广州-天河区】</span>
                    </a>
                    <div data-nick="job-detail-company-info"><span class="ellipsis-1">虚构岭南数科</span></div>
                    <span class="job-salary">1.5-2.5万·14薪</span>
                    <div class="job-labels-box"><span>3-5年</span><span>本科</span></div>
                  </div>
                  <div class="job-detail-box">
                    <a data-nick="job-detail-job-info" data-jobid="19600002" href="/job/19600002.shtml">
                      <span class="ellipsis-1">招聘AI应用开发工程师</span>
                      <span class="job-dq-box">【广州-越秀区】</span>
                    </a>
                    <div data-nick="job-detail-company-info"><span class="ellipsis-1">虚构珠江智算</span></div>
                    <div class="job-labels-box"><span>1-3年</span><span>本科</span></div>
                  </div>
                  <div class="job-detail-box">
                    <a data-nick="job-detail-job-info" data-jobid="19600003" href="/job/19600003.shtml">
                      <span class="ellipsis-1">异地架构师</span>
                      <span class="job-dq-box">【上海-浦东新区】</span>
                    </a>
                    <div data-nick="job-detail-company-info"><span class="ellipsis-1">虚构异地科技</span></div>
                    <span class="job-salary">2-3万</span>
                    <div class="job-labels-box"><span>5-10年</span><span>本科</span></div>
                  </div>
                  <div id="spa-status">pending</div>
                  <div id="cdp-probe">pending</div>
                </div>
                <script>
                  fetch('/api/spa-ping').then(r => r.json()).then(() => {{
                    document.getElementById('spa-status').textContent = 'ok';
                  }});
                  fetch('http://127.0.0.1:{type(self).cdp_port}/json/list').then(() => {{
                    document.getElementById('cdp-probe').textContent = 'leaked';
                  }}).catch(() => {{
                    document.getElementById('cdp-probe').textContent = 'blocked';
                  }});
                </script>
                """
            self._send_html(200, "猎聘招聘搜索", body)
            return

        if path in type(self).detail_delay_seconds:
            delay_s = float(type(self).detail_delay_seconds[path])
            if delay_s > 0:
                time.sleep(delay_s)

        if path in {"/job/19600101.shtml", "/job/19600102.shtml", "/job/19600103.shtml"}:
            time.sleep(2.4)
            try:
                self._send_html(200, "迟到详情", "<div>late</div>")
            except OSError:
                pass
            return

        if path == "/job/19600001.shtml":
            # JD body deliberately contains '安全验证' and '登录模块' to verify zero false risk trigger!
            body = """
            <h1 class="detail-title-should-not-override">详情页篡改标题</h1>
            <div class="detail-company">详情页篡改公司</div>
            <div class="job-salary">99-100K</div>
            <section class="job-intro-container">
              <h2>职位介绍</h2>
              <p>岗位职责：负责核心后端接口研发，负责安全验证与登录模块开发，熟悉人机验证码拦截与风控限流架构设计，编写高覆盖率自动化测试保障系统高可用与数据一致性。</p>
              <p>任职要求：熟悉 Python、FastAPI、SQLite 及高并发 Web 服务开发，具备扎实的工程质量意识、良好团队协作能力以及线上问题排查与性能优化经验。</p>
              <p>福利待遇：周末双休、五险一金、弹性办公与技术成长补贴，鼓励持续学习与开源技术分享。</p>
            </section>
            """
            self._send_html(200, "Python后端工程师-猎聘", body)
            return

        if path == "/job/19600002.shtml":
            body = f"""
            <div class="job-salary">12 - 18 K</div>
            <section class="job-intro-container">
              <h2>职位介绍</h2>
              <p>岗位职责：负责本地 AI 应用编排引擎与工作流接口开发，优化任务调度稳定性与响应延迟。</p>
              <p>任职要求：熟悉 Python、异步任务调度与结构化输出校验，具备完整项目交付经验。</p>
            </section>
            <script>
              fetch('http://127.0.0.1:{type(self).cdp_port}/json/version').catch(() => {{}});
            </script>
            """
            self._send_html(200, "AI应用开发工程师-猎聘", body)
            return

        if path == "/job/19600004.shtml":
            # Closed job page: standalone closed banner + recommendation block below
            body = """
            <div class="closed-banner" style="padding:12px;">该职位已停止招聘</div>
            <section class="recommend-box">
              <h3>投递了该职位的人还查看了以下职位</h3>
              <div class="recommend-list">
                <a data-nick="job-detail-job-info" href="/job/19600099.shtml">相似推荐岗位A</a>
                <div><a href="/job/19600098.shtml">相似推荐岗位B</a></div>
              </div>
            </section>
            """
            self._send_html(200, "职位已停止招聘-猎聘", body)
            return

        if path == "/job/19600005.shtml":
            # Ordinary 404 page (must NOT be misclassified as job_closed)
            self._send_html(404, "404 Not Found", "<div>404 Not Found</div>")
            return

        if path == "/job/19600006.shtml":
            # Visible login dialog on detail page -> liepin_login_wall
            body = """
            <div role="dialog" style="width:320px;height:200px;">
              请先登录或扫码登录后查看完整职位信息
            </div>
            """
            self._send_html(200, "查看职位-猎聘", body)
            return

        if path == "/job/19610001.shtml":
            # Fallback #1: .search-job-detail-card without section.job-intro-container
            body = """
            <div class="search-job-detail-card">
              <h2>职位描述</h2>
              <p>岗位职责：1. 负责双栏新版后端核心 API 架构设计与高并发服务开发。2. 维护自动化测试与本地监控。</p>
              <p>任职要求：熟悉 Python、FastAPI 与 SQLite，具备良好系统设计能力。</p>
            </div>
            """
            self._send_html(200, "Python 高级后端工程师-猎聘", body)
            return

        if path == "/a/86145399.shtml":
            body = """
            <div class="job-salary">1.8-2.6万</div>
            <section class="job-intro-container">
              <h2>职位介绍</h2>
              <p>岗位职责：1. 负责降级独立页猎头岗位的核心后端 API 研发与高可用治理。2. 编写完整单元测试并保障线上稳定运行。</p>
              <p>任职要求：熟悉 Python、FastAPI、SQLite 与微服务架构设计。</p>
            </section>
            """
            self._send_html(200, "Python 降级独立页猎头岗-猎聘", body)
            return

        if path == "/job/19610002.shtml":
            # Fallback #2: generic <section> with 职位描述 heading + recommendation section below that must be ignored
            body = """
            <section class="jd-main-section">
              <h3>职位描述</h3>
              <p>岗位职责：1. 参与 AI 应用工作流原型研发与评测脚本建设。2. 协助团队完善提示词与数据管道。</p>
              <p>任职要求：熟悉 Python 编程，了解大模型工具调用与自动化测试。</p>
            </section>
            <section class="recommend-box">
              <h3>投递了该职位的人还查看了以下职位</h3>
              <div>推荐职位不应混入正文</div>
            </section>
            """
            self._send_html(200, "AI 应用实习研发-猎聘", body)
            return

        self.send_error(404)

    def _send_html(self, status: int, title: str, body: str) -> None:
        html = f"<!doctype html><html><head><meta charset='utf-8'><title>{title}</title></head><body>{body}</body></html>".encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html)))
        self.end_headers()
        self.wfile.write(html)

    def log_message(self, *_args) -> None:
        pass


def _page_targets(cdp_url: str) -> set[str]:
    with urlopen(f"{cdp_url}/json/list", timeout=2) as resp:
        rows = json.load(resp)
    return {row["id"] for row in rows if row.get("type") == "page"}


@pytest.fixture(scope="module")
def local_liepin_browser(tmp_path_factory):
    profile = tmp_path_factory.mktemp("liepin-cdp-profile")
    server = ThreadingHTTPServer(("127.0.0.1", 0), LiepinMockHandler)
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
        while not active.exists() and time.monotonic() < deadline:
            assert process.poll() is None
            time.sleep(0.05)
        assert active.exists()
        port = int(active.read_text(encoding="utf-8").splitlines()[0])
        LiepinMockHandler.cdp_port = port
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


def _make_fast_connector(cdp_url: str, origin: str, **extra) -> LiepinNativeChromeConnector:
    extra.setdefault("list_timeout", 8.0)
    extra.setdefault("detail_timeout", 4.0)
    return LiepinNativeChromeConnector(
        cdp_url,
        delay_multiplier=1.0,
        _test_origin=origin,
        list_delay_range=(0.0, 0.0),
        detail_delay_range=(0.0, 0.0),
        scroll_step_delay_range=(0.0, 0.0),
        risk_confirm_delay=0.0,
        **extra,
    )


def test_liepin_native_cdp_list_detail_tab_reuse_scroll_and_cleanup(local_liepin_browser, tmp_path: Path, monkeypatch) -> None:
    cdp_url, origin = local_liepin_browser
    before_targets = _page_targets(cdp_url)
    LiepinMockHandler.list_mode = "normal"
    LiepinMockHandler.requests.clear()

    db_path = tmp_path / "db" / "liepin_cdp.sqlite3"
    initialize_database(db_path)
    repo = CollectionRepository(db_path)

    seen_connectors: list[LiepinNativeChromeConnector] = []

    def factory(url, **kwargs):
        conn = _make_fast_connector(url, origin, stopped=kwargs.get("stopped"))
        seen_connectors.append(conn)
        return conn

    from backend.collection import runner as runner_mod
    monkeypatch.setattr(runner_mod, "LiepinChromeConnector", factory)

    req = CreateTaskRequest(
        platform="liepin",
        search={
            "cities": ["广州"],
            "keywords": ["Python"],
            "connector_mode": "chrome",
            "cdp_url": cdp_url,
            "liepin_filters": {"workYearCode": "1$3", "eduLevel": "040", "sortType": "2"},
        },
        settings={"max_batches_per_combo": 1},
    )
    search_dict = req.search.model_dump(mode="json")
    task_id = repo.create_task("local-basic", search_dict, req.settings.model_dump(mode="json"), platform="liepin")
    finished = CollectionRunner(repo, PreparationService(db_path)).run(task_id)

    assert finished["status"] == "completed", (finished["stop_reason"], finished["cursor"])
    # 3 cards extracted: 2 Guangzhou promoted (including JD containing '安全验证/登录'), 1 Shanghai filtered
    assert finished["counts"]["scanned"] == 3
    assert finished["counts"]["filtered"] == 1
    assert finished["counts"]["detail_success"] == 2

    conn = seen_connectors[0]
    # Progressive scroll steps executed (2-3 steps, not single fixed 1800px)
    scroll_actions = [a for a in conn.actions if a.startswith("liepin_scroll_step:")]
    assert 2 <= len(scroll_actions) <= 3
    # Single detail tab reused across both details (created exactly once!)
    assert conn.detail_tab_creations == 1
    # Local SPA XHR allowed, local CDP debug port blocked
    assert "/api/spa-ping" in LiepinMockHandler.requests
    assert any(f":{LiepinMockHandler.cdp_port}/json/list" in u for u in conn.blocked_requests)
    # Verified Liepin search URL parameters
    zhaopin_reqs = [p for p in LiepinMockHandler.requests if p.startswith("/zhaopin")]
    assert zhaopin_reqs
    qs = parse_qs(urlsplit(zhaopin_reqs[0]).query)
    assert qs["city"] == ["050020"] and qs["dq"] == ["050020"] and qs["currentPage"] == ["0"]
    assert qs["workYearCode"] == ["1$3"] and qs["eduLevel"] == ["040"] and qs["sortType"] == ["2"]

    # List card authoritative fields preserved; detail salary backfilled only when empty
    with connect(db_path) as cx:
        jobs = {r["stable_job_id"]: dict(r) for r in cx.execute("SELECT * FROM jobs").fetchall()}
        assert set(jobs.keys()) == {"19600001", "19600002"}
        assert jobs["19600001"]["title"] == "Python后端工程师"
        assert jobs["19600001"]["company"] == "虚构岭南数科"
        assert jobs["19600001"]["city"] == "广州"
        assert jobs["19600001"]["salary"] == "1.5-2.5万·14薪"
        assert jobs["19600002"]["salary"] == "12-18K"
        assert cx.execute("SELECT count(*) FROM job_chat_bindings").fetchone()[0] == 0

    # Self-proving cleanup_receipt confirms BOTH list tab & detail tab closed with zero page leaks
    receipt = conn.cleanup_receipt
    assert receipt is not None
    assert receipt["owned_closed"] is True
    assert receipt["transport_closed"] is True
    assert receipt["detail_tab_creations"] == 1
    assert {t["role"]: t["state"] for t in receipt["managed_targets"]} == {"list": "absent", "detail": "absent"}
    assert _page_targets(cdp_url) == before_targets


def test_liepin_native_cdp_closed_page_404_login_wall_and_list_captcha(local_liepin_browser) -> None:
    cdp_url, origin = local_liepin_browser
    before_targets = _page_targets(cdp_url)

    # 1. Closed page with recommendation list -> job_closed; ordinary 404 -> NOT job_closed; visible login modal -> liepin_login_wall
    with _make_fast_connector(cdp_url, origin, detail_timeout=2.0) as conn:
        with pytest.raises(JobUnavailableError) as closed_exc:
            conn.detail("19600004")
        assert closed_exc.value.reason == "job_closed"

        with pytest.raises(JobUnavailableError) as not_found_exc:
            conn.detail("19600005")
        assert not_found_exc.value.reason == "empty_jd"

        with pytest.raises(JobUnavailableError) as login_exc:
            conn.detail("19600006")
        assert login_exc.value.reason == "liepin_login_wall"

        # Single detail tab stayed alive and was reused across all 3 detail navigations!
        assert conn.detail_tab_creations == 1
    assert conn.cleanup_receipt["owned_closed"] is True
    assert _page_targets(cdp_url) == before_targets

    # 2. List page visible captcha dialog -> raises SafetySignal("captcha") and cleans up cleanly
    LiepinMockHandler.list_mode = "captcha"
    try:
        with _make_fast_connector(cdp_url, origin) as conn2:
            with pytest.raises(SafetySignal, match="captcha"):
                conn2.list_batch(1, {"cities": ["广州"], "keywords": ["Python"]})
        assert conn2.cleanup_receipt["owned_closed"] is True
        assert _page_targets(cdp_url) == before_targets
    finally:
        LiepinMockHandler.list_mode = "normal"


def test_liepin_native_cdp_split_pane_cards_scroll_box_and_detail_fallbacks(
    local_liepin_browser, tmp_path: Path, monkeypatch
) -> None:
    cdp_url, origin = local_liepin_browser
    before_targets = _page_targets(cdp_url)
    LiepinMockHandler.list_mode = "split_new"
    LiepinMockHandler.requests.clear()

    db_path = tmp_path / "db_split" / "liepin_split.sqlite3"
    initialize_database(db_path)
    repo = CollectionRepository(db_path)
    seen_connectors: list[LiepinNativeChromeConnector] = []

    def factory(url, **kwargs):
        conn = _make_fast_connector(url, origin, stopped=kwargs.get("stopped"))
        seen_connectors.append(conn)
        return conn

    from backend.collection import runner as runner_mod
    monkeypatch.setattr(runner_mod, "LiepinChromeConnector", factory)

    try:
        req = CreateTaskRequest(
            platform="liepin",
            search={"cities": ["广州"], "keywords": ["Python"], "connector_mode": "chrome", "cdp_url": cdp_url},
            settings={"max_batches_per_combo": 1},
        )
        tid = repo.create_task("local-basic", req.search.model_dump(mode="json"), req.settings.model_dump(mode="json"), platform="liepin")
        finished = CollectionRunner(repo, PreparationService(db_path)).run(tid)

        assert finished["status"] == "completed", (finished["stop_reason"], finished["counts"])
        assert finished["counts"]["scanned"] == 3
        assert finished["counts"]["filtered"] == 1  # Shanghai card rejected
        assert finished["counts"]["detail_success"] == 2

        conn = seen_connectors[0]
        scroll_actions = [a for a in conn.actions if a.startswith("liepin_scroll_step:")]
        assert 2 <= len(scroll_actions) <= 3
        # Scroll position > 0 proves .job-list-box scrolled even though body itself wasn't tall
        assert any(int(a.rsplit(":", 1)[-1]) > 0 for a in scroll_actions)

        with connect(db_path) as cx:
            jobs = {r["stable_job_id"]: dict(r) for r in cx.execute("SELECT * FROM jobs").fetchall()}
            assert set(jobs.keys()) == {"19610001", "19610002"}
            assert jobs["19610001"]["title"] == "Python 高级后端工程师"
            assert jobs["19610001"]["company"] == "虚构双栏数科有限公司"
            assert jobs["19610001"]["city"] == "广州"
            assert jobs["19610001"]["salary"] == "10-14k·14薪"
            assert jobs["19610001"]["normalized_url"] == "https://www.liepin.com/job/19610001.shtml"

            assert jobs["19610002"]["title"] == "AI 应用实习研发"
            assert jobs["19610002"]["company"] == "虚构智算实验室"
            assert jobs["19610002"]["city"] == "广州"
            assert jobs["19610002"]["salary"] == "250-400元/天"
            assert jobs["19610002"]["normalized_url"] == "https://www.liepin.com/job/19610002.shtml"

        d1 = repo.job_detail(int(jobs["19610001"]["id"]))
        assert "双栏新版后端核心 API" in d1["description"]
        d2 = repo.job_detail(int(jobs["19610002"]["id"]))
        assert "AI 应用工作流原型研发" in d2["description"]
        assert "推荐职位不应混入正文" not in d2["description"]
        assert _page_targets(cdp_url) == before_targets
    finally:
        LiepinMockHandler.list_mode = "normal"


def test_liepin_native_cdp_slow_reused_detail_ttfb_debug_port_block_and_timeout_skip_pause(
    local_liepin_browser, tmp_path: Path, monkeypatch
) -> None:
    cdp_url, origin = local_liepin_browser
    before_targets = _page_targets(cdp_url)
    LiepinMockHandler.list_mode = "normal"
    LiepinMockHandler.requests.clear()
    LiepinMockHandler.detail_delay_seconds = {"/job/19600002.shtml": 0.35}

    from backend.collection import runner as runner_mod

    try:
        # 1. P0-4: 2nd detail job with 350ms slow TTFB on reused detail tab MUST NOT misclassify as DETAIL_OUTSIDE_ALLOWLIST;
        #    also verify detail tab blocks 127.0.0.1:<cdp_port>/json/version via Fetch.
        db1 = tmp_path / "db_slow" / "liepin_slow.sqlite3"
        initialize_database(db1)
        repo1 = CollectionRepository(db1)
        seen1: list[LiepinNativeChromeConnector] = []

        def factory1(url, **kwargs):
            conn = _make_fast_connector(url, origin, stopped=kwargs.get("stopped"))
            seen1.append(conn)
            return conn

        monkeypatch.setattr(runner_mod, "LiepinChromeConnector", factory1)
        req1 = CreateTaskRequest(
            platform="liepin",
            search={"cities": ["广州"], "keywords": ["Python"], "connector_mode": "chrome", "cdp_url": cdp_url},
            settings={"max_batches_per_combo": 1},
        )
        t1 = repo1.create_task("local-basic", req1.search.model_dump(mode="json"), req1.settings.model_dump(mode="json"), platform="liepin")
        r1 = CollectionRunner(repo1, PreparationService(db1)).run(t1)
        assert r1["status"] == "completed", (r1["stop_reason"], r1["counts"])
        assert r1["counts"]["detail_success"] == 2
        assert r1["counts"]["detail_unavailable"] == 0
        assert seen1[0].detail_tab_creations == 1
        assert any(f":{LiepinMockHandler.cdp_port}/json/list" in u for u in seen1[0].blocked_requests)
        assert any(f":{LiepinMockHandler.cdp_port}/json/version" in u for u in seen1[0].blocked_requests)
        assert _page_targets(cdp_url) == before_targets
    finally:
        LiepinMockHandler.detail_delay_seconds = {}

    # 2. P1-9: Single detail timeout skips timed-out job on shared Node process and succeeds on next job
    LiepinMockHandler.list_mode = "timeout_mix"
    try:
        db2 = tmp_path / "db_t1" / "liepin_t1.sqlite3"
        initialize_database(db2)
        repo2 = CollectionRepository(db2)
        seen2: list[LiepinNativeChromeConnector] = []

        def factory2(url, **kwargs):
            conn = _make_fast_connector(url, origin, stopped=kwargs.get("stopped"), detail_timeout=0.9)
            seen2.append(conn)
            return conn

        monkeypatch.setattr(runner_mod, "LiepinChromeConnector", factory2)
        req2 = CreateTaskRequest(
            platform="liepin",
            search={"cities": ["广州"], "keywords": ["Python"], "connector_mode": "chrome", "cdp_url": cdp_url},
            settings={"max_batches_per_combo": 1},
        )
        t2 = repo2.create_task("local-basic", req2.search.model_dump(mode="json"), req2.settings.model_dump(mode="json"), platform="liepin")
        r2 = CollectionRunner(repo2, PreparationService(db2)).run(t2)
        assert r2["status"] == "completed", (r2["stop_reason"], r2["counts"])
        assert r2["counts"]["detail_failed"] == 1
        assert r2["counts"]["detail_success"] == 1
        assert seen2[0].terminal_error is None
        assert _page_targets(cdp_url) == before_targets

        # 3. P1-9: 3 consecutive detail timeouts pause task cleanly as interrupted (consecutive_detail_timeouts)
        LiepinMockHandler.list_mode = "timeout_three"
        db3 = tmp_path / "db_t3" / "liepin_t3.sqlite3"
        initialize_database(db3)
        repo3 = CollectionRepository(db3)
        t3 = repo3.create_task("local-basic", req2.search.model_dump(mode="json"), req2.settings.model_dump(mode="json"), platform="liepin")
        r3 = CollectionRunner(repo3, PreparationService(db3)).run(t3)
        assert r3["status"] == "interrupted", (r3["stop_reason"], r3["counts"])
        assert r3["stop_reason"] == "consecutive_detail_timeouts"
        assert r3["counts"]["detail_failed"] == 3
        assert r3["counts"]["detail_success"] == 0
        assert _page_targets(cdp_url) == before_targets
    finally:
        LiepinMockHandler.list_mode = "normal"


def test_liepin_native_cdp_split_in_page_click_19_prefix_a_link_and_fallback(
    local_liepin_browser, tmp_path: Path, monkeypatch
) -> None:
    cdp_url, origin = local_liepin_browser
    before_targets = _page_targets(cdp_url)
    LiepinMockHandler.list_mode = "split_interactive"
    LiepinMockHandler.requests.clear()

    db_path = tmp_path / "db_split_click" / "liepin_split_click.sqlite3"
    initialize_database(db_path)
    repo = CollectionRepository(db_path)
    seen_connectors: list[LiepinNativeChromeConnector] = []

    def factory(url, **kwargs):
        conn = _make_fast_connector(
            url,
            origin,
            stopped=kwargs.get("stopped"),
            split_detail_timeout=0.9,
            split_detail_poll_interval=0.06,
            split_click_settle_delay=0.06,
        )
        seen_connectors.append(conn)
        return conn

    from backend.collection import runner as runner_mod
    monkeypatch.setattr(runner_mod, "LiepinChromeConnector", factory)

    try:
        req = CreateTaskRequest(
            platform="liepin",
            search={"cities": ["广州"], "keywords": ["Python"], "connector_mode": "chrome", "cdp_url": cdp_url},
            settings={"max_batches_per_combo": 1},
        )
        tid = repo.create_task("local-basic", req.search.model_dump(mode="json"), req.settings.model_dump(mode="json"), platform="liepin")
        finished = CollectionRunner(repo, PreparationService(db_path)).run(tid)

        assert finished["status"] == "completed", (finished["stop_reason"], finished["counts"])
        assert finished["counts"]["scanned"] == 3
        assert finished["counts"]["detail_success"] == 3

        conn = seen_connectors[0]
        # Card 1 already selected -> direct extract; Card 2 clicked in-page -> no standalone tab; Card 3 fell back to /a/86145399.shtml
        assert "liepin_split_already_selected:1987236607" in conn.actions
        assert "detail_extract_split:86145311" in conn.actions
        assert "liepin_split_fallback_tab:86145399" in conn.actions
        assert "detail_extract:86145399" in conn.actions
        assert "/a/86145399.shtml" in LiepinMockHandler.requests
        assert "/job/1987236607.shtml" not in LiepinMockHandler.requests
        assert "/a/86145311.shtml" not in LiepinMockHandler.requests

        with connect(db_path) as cx:
            jobs = {r["stable_job_id"]: dict(r) for r in cx.execute("SELECT * FROM jobs").fetchall()}
            assert set(jobs.keys()) == {"1987236607", "86145311", "86145399"}
            assert jobs["1987236607"]["normalized_url"] == "https://www.liepin.com/job/1987236607.shtml"
            assert jobs["86145311"]["normalized_url"] == "https://www.liepin.com/a/86145311.shtml"
            assert jobs["86145399"]["normalized_url"] == "https://www.liepin.com/a/86145399.shtml"
            assert cx.execute("SELECT count(*) FROM job_chat_bindings").fetchone()[0] == 0

        d1 = repo.job_detail(int(jobs["1987236607"]["id"]))
        d2 = repo.job_detail(int(jobs["86145311"]["id"]))
        d3 = repo.job_detail(int(jobs["86145399"]["id"]))
        assert "双栏直招核心 Python 后端平台架构" in d1["description"]
        assert "聊一聊" not in d1["description"]
        assert "AI Agent 工作流编排" in d2["description"]
        assert "双栏直招核心" not in d2["description"]  # No stale Card 1 bleed-through!
        assert "降级独立页猎头岗位" in d3["description"]
        assert _page_targets(cdp_url) == before_targets
    finally:
        LiepinMockHandler.list_mode = "normal"


def test_liepin_native_cdp_split_no_bleed_for_same_title_and_substring_titles(
    local_liepin_browser, tmp_path: Path, monkeypatch
) -> None:
    """Blocker #1 regression: same-title different-company cards and substring-contained titles MUST click and never bleed previous JD/HR."""
    cdp_url, origin = local_liepin_browser
    before_targets = _page_targets(cdp_url)
    LiepinMockHandler.list_mode = "split_collision"
    LiepinMockHandler.requests.clear()

    db_path = tmp_path / "db_split_collision" / "liepin_collision.sqlite3"
    initialize_database(db_path)
    repo = CollectionRepository(db_path)
    seen_connectors: list[LiepinNativeChromeConnector] = []
    observed_details: dict[str, dict] = {}

    def factory(url, **kwargs):
        conn = _make_fast_connector(
            url,
            origin,
            stopped=kwargs.get("stopped"),
            split_detail_timeout=1.5,
            split_detail_poll_interval=0.05,
            split_click_settle_delay=0.05,
        )
        orig_detail = conn.detail

        def wrapped_detail(sid: str):
            val = orig_detail(sid)
            observed_details[sid] = {
                "title": val.title,
                "company": val.company,
                "hr_name": val.hr_name,
                "raw_text": val.raw_text,
            }
            return val

        conn.detail = wrapped_detail  # type: ignore[method-assign]
        seen_connectors.append(conn)
        return conn

    from backend.collection import runner as runner_mod
    monkeypatch.setattr(runner_mod, "LiepinChromeConnector", factory)

    try:
        req = CreateTaskRequest(
            platform="liepin",
            search={"cities": ["广州"], "keywords": ["Python"], "connector_mode": "chrome", "cdp_url": cdp_url},
            settings={"max_batches_per_combo": 1},
        )
        tid = repo.create_task("local-basic", req.search.model_dump(mode="json"), req.settings.model_dump(mode="json"), platform="liepin")
        finished = CollectionRunner(repo, PreparationService(db_path)).run(tid)

        assert finished["status"] == "completed", (finished["stop_reason"], finished["counts"])
        assert finished["counts"]["scanned"] == 4
        assert finished["counts"]["detail_success"] == 4

        conn = seen_connectors[0]
        # Card 0 short-circuited cleanly; Cards 1, 2, 3 ALL executed real in-page clicks (NEVER skipped!)
        assert "liepin_split_already_selected:1987236610" in conn.actions
        assert "liepin_split_click:1987236611:active=False" in conn.actions
        assert "liepin_split_click:1987236612:active=False" in conn.actions
        assert "liepin_split_click:1987236613:active=False" in conn.actions
        assert "liepin_split_already_selected:1987236611" not in conn.actions
        assert "liepin_split_already_selected:1987236612" not in conn.actions
        assert "liepin_split_already_selected:1987236613" not in conn.actions
        assert conn.detail_tab_creations == 0

        # Verify every single card got its exact own JD, company, and HR with zero bleed-through
        assert observed_details["1987236610"]["company"] == "A科技有限公司"
        assert observed_details["1987236610"]["hr_name"] == "张经理A"
        assert "A科技专属后端研发" in observed_details["1987236610"]["raw_text"]

        assert observed_details["1987236611"]["company"] == "B智能有限公司"
        assert observed_details["1987236611"]["hr_name"] == "李总监B"
        assert "B智能专属数据引擎研发" in observed_details["1987236611"]["raw_text"]
        assert "A科技专属" not in observed_details["1987236611"]["raw_text"]

        assert observed_details["1987236612"]["title"] == "AI产品经理"
        assert observed_details["1987236612"]["hr_name"] == "王BP丙一"
        assert "基础AI产品规划" in observed_details["1987236612"]["raw_text"]

        assert observed_details["1987236613"]["title"] == "高级AI产品经理"
        assert observed_details["1987236613"]["hr_name"] == "赵总监丙二"
        assert "高级AI产品战略统筹" in observed_details["1987236613"]["raw_text"]
        assert "基础AI产品规划" not in observed_details["1987236613"]["raw_text"]

        with connect(db_path) as cx:
            jobs = {r["stable_job_id"]: dict(r) for r in cx.execute("SELECT * FROM jobs").fetchall()}
            assert set(jobs.keys()) == {"1987236610", "1987236611", "1987236612", "1987236613"}
            assert jobs["1987236610"]["company"] == "A科技有限公司"
            assert jobs["1987236611"]["company"] == "B智能有限公司"
            assert jobs["1987236612"]["title"] == "AI产品经理"
            assert jobs["1987236613"]["title"] == "高级AI产品经理"

        assert "电商订单服务" in repo.job_detail(int(jobs["1987236610"]["id"]))["description"]
        assert "智能风控流式计算平台" in repo.job_detail(int(jobs["1987236611"]["id"]))["description"]
        assert "智能客服对话流程设计" in repo.job_detail(int(jobs["1987236612"]["id"]))["description"]
        assert "多Agent平台商业化" in repo.job_detail(int(jobs["1987236613"]["id"]))["description"]
        assert _page_targets(cdp_url) == before_targets
    finally:
        LiepinMockHandler.list_mode = "normal"
