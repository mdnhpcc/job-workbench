from __future__ import annotations

import base64
import functools
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow

from backend.sending.boss_connector import BossChatConnector
from backend.sending.connector import BeforeActionFailure, JobClosedFailure, SafetyStop, UnknownOutcome
from tests.sending.test_boss_sending import local_cdp  # noqa: F401


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


_JOB_CLOSED_HTML = """<!doctype html><meta charset="utf-8"><title>职位已关闭</title>
<main><h1>虚构公司 · 后端工程师</h1><p>fixture-closed</p><p>抱歉，该职位已关闭招聘。</p></main>
"""

_SCORED_BTN_JOB_HTML = """<!doctype html><meta charset="utf-8"><title>虚构岗位</title>
<main>
  <h1>虚构公司 · 后端工程师 · fixture-scored</h1>
  <button disabled>立即沟通</button>
  <button style="display:none">立即沟通</button>
  <div class="btn-startchat-wrap">
    <a class="btn-startchat" redirect-url="/chat.html" href="javascript:void(0)">立即沟通</a>
  </div>
</main>
<script>
document.querySelector('a.btn-startchat').onclick = () => {
  location.href = '/chat.html' + location.search;
};
</script>
"""

_CHAT_STAGE2_HTML = """<!doctype html><meta charset="utf-8"><title>虚构会话</title>
<main>
  <h1>虚构公司 · 后端工程师 · fixture-scored</h1>
  <section class="chat-record" id="messages"></section>
  <textarea id="chat-input"></textarea>
  <button class="btn-send disabled" disabled>发送</button>
  <div id="chat-list"><div class="chat-row">虚构公司</div></div>
</main>
<script>
const params = new URLSearchParams(location.search);
const input = document.querySelector('#chat-input');
const sendBtn = document.querySelector('.btn-send');
const messages = document.querySelector('#messages');
let vueList = [];
messages.__vue__ = { list$: vueList };

function appendRow(text, opts = {}) {
  const row = document.createElement('div');
  row.className = 'message-item item-myself' + (opts.failed ? ' failed' : '') + (opts.sending ? ' sending' : '');
  const body = document.createElement('span');
  body.textContent = text;
  row.append(body);
  if (opts.statusText) {
    const st = document.createElement('span');
    st.className = 'message-status';
    st.textContent = opts.statusText;
    row.append(st);
  }
  messages.append(row);
  return row;
}

if (params.get('pre') === 'delivered') {
  appendRow('您好，想了解岗位。\u200b', { statusText: '已读' });
}
if (params.get('pre') === 'sending') {
  appendRow('您好，想了解岗位。', { sending: true, statusText: '发送中' });
}

let keyCount = 0;
input.addEventListener('keydown', () => {
  keyCount += 1;
  if (keyCount >= 1 && input.value.trim()) {
    sendBtn.disabled = false;
    sendBtn.classList.remove('disabled');
  }
});

sendBtn.onclick = () => {
  if (params.get('pre') === 'delivered') {
    throw new Error('SEND_SHOULD_NOT_BE_CLICKED_ON_IDEMPOTENT_HIT');
  }
  const text = input.value;
  if (params.get('swallow') === '1') {
    const row = appendRow(text);
    const chatRow = document.querySelector('.chat-row');
    chatRow.textContent = '虚构公司';
    setTimeout(() => row.remove(), 220);
    return;
  }
  appendRow(text + '\u200b', { statusText: '已读' });
  vueList.push({ isSelf: true, text, status: 'sent' });
  document.querySelector('.chat-row').textContent = '虚构公司 ' + text;
};
</script>
"""

_BRANCH_B_HTML = """<!doctype html><meta charset="utf-8"><title>虚构岗位</title>
<main>
  <h1>虚构公司 · 后端工程师 · fixture-branch-b</h1>
  <a class="btn-startchat" href="javascript:void(0)">立即沟通</a>
  <div class="dialog-wrap startchat-dialog" style="display:none">
    <h3>开启沟通</h3>
    <textarea class="input-area"></textarea>
    <button class="send-message">发送</button>
  </div>
  <section id="messages"></section>
  <div id="chat-list"><div class="chat-row">虚构公司</div></div>
</main>
<script>
const dlg = document.querySelector('.startchat-dialog');
document.querySelector('.btn-startchat').onclick = () => {
  dlg.style.display = 'block';
};
document.querySelector('.send-message').onclick = () => {
  const val = dlg.querySelector('textarea.input-area').value;
  const row = document.createElement('div');
  row.className = 'message own';
  row.textContent = val;
  document.querySelector('#messages').append(row);
  document.querySelector('.chat-row').textContent = '虚构公司 ' + val;
};
</script>
"""

_BRANCH_C_HTML = """<!doctype html><meta charset="utf-8"><title>虚构岗位</title>
<main>
  <h1>虚构公司 · 后端工程师 · fixture-branch-c</h1>
  <a class="btn-startchat" href="javascript:void(0)">立即沟通</a>
  <div class="greet-boss-pop" style="display:none">
    <p>将自动发送预设招呼语，确认发送吗？</p>
    <button id="preset-confirm" onclick="window.__presetConfirmed = true">确定发送</button>
  </div>
</main>
<script>
window.__presetConfirmed = false;
document.querySelector('.btn-startchat').onclick = () => {
  document.querySelector('.greet-boss-pop').style.display = 'block';
};
</script>
"""

_JOB_DELAYED_AND_REDIRECT_HTML = """<!doctype html><meta charset="utf-8"><title>虚构岗位</title>
<main>
  <h1 id="header">加载中...</h1>
  <div id="actions"></div>
  <img id="data-img" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScL/nwAAAABJRU5ErkJggg==" alt="ok" />
  <script src="https://external.example.invalid/blocked.js" onerror="window.__externalBlocked = true"></script>
</main>
<script>
const params = new URLSearchParams(location.search);
setTimeout(() => {
  document.querySelector('#header').textContent = '星辰智联科技 · 高级Python后端开发工程师';
  const a = document.createElement('a');
  a.className = 'btn-startchat';
  a.href = 'javascript:void(0)';
  a.setAttribute('redirect-url', '/delayed/chat.html' + location.search);
  a.textContent = '立即沟通';
  if (params.get('noop_click') !== '1') {
    a.onclick = () => { location.href = '/delayed/chat.html' + location.search; };
  }
  document.querySelector('#actions').append(a);
}, 260);
</script>
"""

_CHAT_DELAYED_HTML = """<!doctype html><meta charset="utf-8"><title>虚构会话</title>
<main>
  <div class="chat-conversation">
    <h1 id="chat-header">会话加载中...</h1>
    <section class="chat-record" id="messages"></section>
    <textarea id="chat-input"></textarea>
    <button class="btn-send">发送</button>
    <div id="chat-list"><div class="chat-row">星辰智联科技</div></div>
  </div>
</main>
<script>
const params = new URLSearchParams(location.search);
const header = document.querySelector('#chat-header');
const conv = document.querySelector('.chat-conversation');
const input = document.querySelector('#chat-input');
const sendBtn = document.querySelector('.btn-send');
const messages = document.querySelector('#messages');
setTimeout(() => {
  if (params.get('mismatch') === '1') {
    header.textContent = '星辰智联科技 · 前端开发工程师';
    return;
  }
  if (params.get('vue_only') === '1') {
    header.textContent = '沟通窗口';
    conv.__vue__ = { currentChat: { brandName: '星辰智联科技', jobName: '高级Python后端...' } };
    return;
  }
  header.textContent = '星辰智联科技 · 高级Python后端...';
}, 380);
sendBtn.onclick = () => {
  const row = document.createElement('div');
  row.className = 'message-item item-myself';
  row.textContent = input.value;
  messages.append(row);
  document.querySelector('.chat-row').textContent = '星辰智联科技 ' + input.value;
};
</script>
"""

_JOB_JD_KEYWORDS_HTML = """<!doctype html><meta charset="utf-8"><title>虚构公司 · Java开发工程师</title>
<main>
  <h1>虚构公司 · Java开发工程师 · fixture-jd-keywords</h1>
  <div class="job-detail-section">
    <div class="job-sec-text">
      岗位职责：负责企业级登录验证码、滑块校验、安全验证与账号风控模块研发，保障历史系统下线迁移与业务连续性，无暂停招聘风险。
    </div>
  </div>
  <div class="similar-job-wrapper">
    <div class="job-card-body">安全验证研发工程师（该职位已关闭示例推荐）</div>
  </div>
  <div class="btn-startchat-wrap">
    <a class="btn-startchat" redirect-url="/chat_jd_keywords.html" href="javascript:void(0)">立即沟通</a>
  </div>
</main>
<script>
document.querySelector('a.btn-startchat').onclick = () => {
  location.href = '/chat_jd_keywords.html';
};
</script>
"""

_CHAT_JD_KEYWORDS_HTML = """<!doctype html><meta charset="utf-8"><title>虚构会话</title>
<main>
  <h1>虚构公司 · Java开发工程师 · fixture-jd-keywords</h1>
  <section class="chat-record" id="messages">
    <div class="message-item item-friend">
      <div class="message-content">您好，请问有做过滑块验证码、安全验证和反爬风控相关经验吗？</div>
    </div>
  </section>
  <textarea id="chat-input"></textarea>
  <button class="btn-send">发送</button>
  <div id="chat-list"><div class="chat-row">虚构公司</div></div>
</main>
<script>
const input = document.querySelector('#chat-input');
const sendBtn = document.querySelector('.btn-send');
const messages = document.querySelector('#messages');
sendBtn.onclick = () => {
  const row = document.createElement('div');
  row.className = 'message-item item-myself';
  row.textContent = input.value;
  messages.append(row);
  document.querySelector('.chat-row').textContent = '虚构公司 ' + input.value;
};
</script>
"""

_JOB_REAL_CAPTCHA_DIALOG_HTML = """<!doctype html><meta charset="utf-8"><title>虚构岗位</title>
<main>
  <h1>虚构公司 · Java开发工程师 · fixture-real-captcha</h1>
  <div role="dialog" class="verify-slider-modal" style="width:320px;height:180px;">
    <p>请完成安全验证后继续操作</p>
  </div>
</main>
"""

_JOB_REAL_CAPTCHA_IFRAME_HTML = """<!doctype html><meta charset="utf-8"><title>虚构岗位</title>
<main>
  <h1>虚构公司 · Java开发工程师 · fixture-captcha-iframe</h1>
  <iframe src="/captcha_inner.html" width="320" height="200"></iframe>
</main>
"""

_CAPTCHA_INNER_HTML = """<!doctype html><meta charset="utf-8"><title>Verify</title><p>verify</p>"""


@pytest.fixture
def stage2_pages(tmp_path: Path):
    pages_dir = tmp_path / "stage2_pages"
    pages_dir.mkdir()
    (pages_dir / "job_closed.html").write_text(_JOB_CLOSED_HTML, encoding="utf-8")
    (pages_dir / "job_scored.html").write_text(_SCORED_BTN_JOB_HTML, encoding="utf-8")
    (pages_dir / "chat.html").write_text(_CHAT_STAGE2_HTML, encoding="utf-8")
    (pages_dir / "job_branch_b.html").write_text(_BRANCH_B_HTML, encoding="utf-8")
    (pages_dir / "job_branch_c.html").write_text(_BRANCH_C_HTML, encoding="utf-8")
    (pages_dir / "job_delayed.html").write_text(_JOB_DELAYED_AND_REDIRECT_HTML, encoding="utf-8")
    (pages_dir / "job_jd_keywords.html").write_text(_JOB_JD_KEYWORDS_HTML, encoding="utf-8")
    (pages_dir / "chat_jd_keywords.html").write_text(_CHAT_JD_KEYWORDS_HTML, encoding="utf-8")
    (pages_dir / "job_dialog_challenge.html").write_text(_JOB_REAL_CAPTCHA_DIALOG_HTML, encoding="utf-8")
    (pages_dir / "job_iframe_challenge.html").write_text(_JOB_REAL_CAPTCHA_IFRAME_HTML, encoding="utf-8")
    (pages_dir / "captcha_inner.html").write_text(_CAPTCHA_INNER_HTML, encoding="utf-8")
    (pages_dir / "security_verify.html").write_text(_CAPTCHA_INNER_HTML, encoding="utf-8")
    (pages_dir / "delayed").mkdir()
    (pages_dir / "delayed" / "chat.html").write_text(_CHAT_DELAYED_HTML, encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_QuietHandler, directory=str(pages_dir)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _snap(origin: str, path: str, job_ref: str) -> dict:
    return {
        "job_ref": job_ref,
        "company": "虚构公司",
        "title": "后端工程师",
        "job_url": origin + path,
    }


def test_stage2_closed_job_branch_c_and_branch_b_flows(local_cdp, stage2_pages, tmp_path):
    connector = BossChatConnector(local_cdp, _test_origin=stage2_pages, recheck_delay_seconds=0.15)

    # 1. Closed job raises JobClosedFailure immediately
    with pytest.raises(JobClosedFailure, match="JOB_CLOSED"):
        connector.perform(_snap(stage2_pages, "/job_closed.html", "fixture-closed"), "text", "您好")

    # 2. Branch C preset greeting popup confirms once without sending a duplicate custom greeting
    preset_result = connector.perform(_snap(stage2_pages, "/job_branch_c.html", "fixture-branch-c"), "text", "您好")
    assert preset_result == {"preset_greeting_used": True}

    # 3. Branch B startchat dialog sends text without redirect-url, rejects image without redirect-url
    connector.perform(_snap(stage2_pages, "/job_branch_b.html", "fixture-branch-b"), "text", "您好，想了解贵司岗位。")
    img = tmp_path / "page1.png"
    img.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScL/nwAAAABJRU5ErkJggg=="))
    with pytest.raises(BeforeActionFailure, match="STARTCHAT_REDIRECT_UNAVAILABLE"):
        connector.perform(_snap(stage2_pages, "/job_branch_b.html", "fixture-branch-b"), "image", img)


def test_stage2_scored_button_activation_idempotency_swallow_and_dwell(local_cdp, stage2_pages):
    dwells: list[float] = []
    dwell_connector = BossChatConnector(
        local_cdp,
        _test_origin=stage2_pages,
        policy_provider=lambda: {"browse_min_seconds": 1, "browse_max_seconds": 2},
        recheck_delay_seconds=0.15,
        sleep_fn=dwells.append,
    )

    # 1. Scored button + disabled send button unlocked via Space+Backspace + trailing 已读 + zero-width char + dwell
    dwell_connector.perform(_snap(stage2_pages, "/job_scored.html", "fixture-scored"), "text", "您好，想了解岗位。")
    assert any(1.0 <= d <= 2.0 for d in dwells)
    assert 0.15 in dwells

    # 2. Pre-send idempotency: already delivered -> returns without clicking send
    real_wait_connector = BossChatConnector(local_cdp, _test_origin=stage2_pages, recheck_delay_seconds=0.25)
    real_wait_connector.perform(_snap(stage2_pages, "/job_scored.html?pre=delivered", "fixture-scored"), "text", "您好，想了解岗位。")

    # 3. Pre-send idempotency: pending ("发送中") -> raises EXISTING_MESSAGE_PENDING_OR_FAILED
    with pytest.raises(UnknownOutcome, match="EXISTING_MESSAGE_PENDING_OR_FAILED"):
        real_wait_connector.perform(_snap(stage2_pages, "/job_scored.html?pre=sending", "fixture-scored"), "text", "您好，想了解岗位。")

    # 4. Anti-swallow recheck: row removed after 220ms (after first 150ms poll) -> raises SEND_NOT_STABLE after 350ms recheck
    swallow_connector = BossChatConnector(local_cdp, _test_origin=stage2_pages, recheck_delay_seconds=0.35)
    with pytest.raises(UnknownOutcome, match="SEND_NOT_STABLE"):
        swallow_connector.perform(_snap(stage2_pages, "/job_scored.html?swallow=1", "fixture-scored"), "text", "您好，想了解岗位。")


def test_stage5b4a_delayed_hydration_truncated_title_redirect_fallback_and_window_isolation(local_cdp, stage2_pages):
    from playwright.sync_api import sync_playwright

    connector = BossChatConnector(local_cdp, _test_origin=stage2_pages, recheck_delay_seconds=0.15)
    snap_base = {
        "job_ref": "job-delayed-999",
        "company": "星辰智联科技",
        "title": "高级Python后端开发工程师",
    }

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(local_cdp)
        sentinel = browser.contexts[0].new_page()
        sentinel.set_content("<title>User Sentinel</title><p>stay-open</p>")
        before_count = len(browser.contexts[0].pages)

    # 1. Delayed job detail hydration + delayed chat header with ellipsis-truncated title ("高级Python后端...")
    connector.perform({**snap_base, "job_url": stage2_pages + "/job_delayed.html"}, "text", "您好，咨询后端岗位。")

    # 2. BossHunter Issue #187 redirect-url fallback (no-op click triggers attempt==4 redirect-url navigation) + Vue metadata
    connector.perform(
        {**snap_base, "job_url": stage2_pages + "/job_delayed.html?noop_click=1&vue_only=1"},
        "text",
        "您好，确认岗位详情。",
    )

    # 3. Genuinely mismatched title at the same company still raises CHAT_TARGET_MISMATCH after polling exhausts
    with pytest.raises(BeforeActionFailure, match="CHAT_TARGET_MISMATCH"):
        connector.perform(
            {**snap_base, "job_url": stage2_pages + "/job_delayed.html?mismatch=1"},
            "text",
            "您好，这条不应发送。",
        )

    # 4. Sentinel tab stayed untouched and all owned temp windows were closed
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(local_cdp)
        pages = browser.contexts[0].pages
        assert len(pages) == before_count
        sentinel_pg = next(pg for pg in pages if "User Sentinel" in pg.title())
        assert not sentinel_pg.is_closed()
        sentinel_pg.close()


def test_safety_ignores_jd_and_chat_prose_but_stops_on_real_captcha_signals(local_cdp, stage2_pages):
    connector = BossChatConnector(local_cdp, _test_origin=stage2_pages, recheck_delay_seconds=0.15)
    jd_snap = {
        "job_ref": "fixture-jd-keywords",
        "company": "虚构公司",
        "title": "Java开发工程师",
        "job_url": stage2_pages + "/job_jd_keywords.html",
    }

    # 1. JD prose, similar-job recommendations, and chat bubbles mentioning 验证码/安全验证/暂停招聘 MUST NOT false-trigger
    connector.perform(jd_snap, "text", "有相关 Java 全栈项目经验，做过业务系统安全校验，方便深入聊聊岗位吗？")

    # 2. Visible verification dialog (clean non-captcha URL) still raises SafetyStop("captcha")
    with pytest.raises(SafetyStop, match="captcha"):
        connector.perform(
            {
                "job_ref": "fixture-dialog-challenge",
                "company": "虚构公司",
                "title": "Java开发工程师",
                "job_url": stage2_pages + "/job_dialog_challenge.html",
            },
            "text",
            "您好",
        )

    # 3. Visible captcha iframe (clean non-captcha URL) still raises SafetyStop("captcha")
    with pytest.raises(SafetyStop, match="captcha"):
        connector.perform(
            {
                "job_ref": "fixture-iframe-challenge",
                "company": "虚构公司",
                "title": "Java开发工程师",
                "job_url": stage2_pages + "/job_iframe_challenge.html",
            },
            "text",
            "您好",
        )

    # 4. Security verification URL path raises SafetyStop("captcha")
    with pytest.raises(SafetyStop, match="captcha"):
        connector.perform(
            {
                "job_ref": "fixture-url-verify",
                "company": "虚构公司",
                "title": "Java开发工程师",
                "job_url": stage2_pages + "/security_verify.html",
            },
            "text",
            "您好",
        )
