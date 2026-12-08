from __future__ import annotations

import base64
import functools
import hashlib
import json
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.request import urlopen

import pytest

from backend.collection.repository import canonical_json, sha256_text
from backend.db import transaction
from backend.sending.boss_connector import (
    CHAT_LIST_ROWS,
    MESSAGE_ROW,
    _BODY_TEXT_JS,
    _CHAT_LIST_TEXTS_JS,
    _FIND_IMAGE_BUTTON_JS,
    _FIND_IMAGE_FILE_INPUT_JS,
    _FIND_SEND_BUTTON_JS,
    _FIND_TEXT_INPUT_JS,
    _OBSERVE_TARGET_JS,
    _POPUP_INSPECT_JS,
    _READ_TEXT_INPUT_JS,
    _RECORDS_JS,
    _VUE_MESSAGES_JS,
    _VUE_SILENT_PREPARE_JS,
    _VUE_SILENT_SUBMIT_JS,
    BossChatConnector,
    _strip_status_badges,
)
from backend.sending.connector import BeforeActionFailure, UnknownOutcome, target_matches
from tests.sending.test_boss_sending import local_cdp  # noqa: F401
from tests.support.sending_fixtures import service


_VALID_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScL/nwAAAABJRU5ErkJggg=="
)


class _ScriptedClient:
    def __init__(self, handler, *, initial_url: str = "https://www.zhipin.com/web/geek/chat?jid=job-1"):
        self._handler = handler
        self.current_url = initial_url
        self.active_target_id = "tab-1"
        self.calls: list[tuple[str, Any]] = []
        self.closed = False

    def connect(self) -> None:
        self.calls.append(("connect", None))

    def list_targets(self) -> list[dict[str, Any]]:
        return [{"targetId": self.active_target_id, "url": self.current_url}]

    def open_tab(self) -> str:
        self.calls.append(("open_tab", None))
        return self.active_target_id

    def navigate(self, url: str, **kwargs) -> None:
        self.calls.append(("navigate", url))
        self.current_url = url

    def evaluate(self, expression: str, args: list[Any] | None = None, **kwargs):
        return self.current_url, self._handler(self, expression, args or [])

    def click_at(self, x: float, y: float) -> None:
        self.calls.append(("click_at", (x, y)))

    def press_key(self, key: str) -> None:
        self.calls.append(("press_key", key))

    def insert_text(self, text: str) -> None:
        self.calls.append(("insert_text", text))

    def choose_file_via_click(self, x: float, y: float, files: list[str], *, timeout_ms: int = 3000) -> dict[str, Any]:
        self.calls.append(("choose_file_via_click", (x, y, list(files), timeout_ms)))
        return self._handler(self, "__choose_file_via_click__", [x, y, files, timeout_ms])

    def set_file_input(self, selector: str, files: list[str], *, index: int | None = None) -> None:
        self.calls.append(("set_file_input", (selector, list(files), index)))

    def close_target(self, target_id: str) -> None:
        self.calls.append(("close_target", target_id))

    def close(self) -> None:
        self.closed = True
        self.calls.append(("close", None))


def _snap(
    *,
    job_ref: str = "job-d3-1",
    company: str = "目标科技",
    title: str = "AI后端工程师",
    url: str = "https://www.zhipin.com/job_detail/job-d3-1.html",
) -> dict[str, Any]:
    return {"job_ref": job_ref, "company": company, "title": title, "job_url": url}


def _fast_connector(monkeypatch: pytest.MonkeyPatch, client_factory=None, **kwargs) -> BossChatConnector:
    connector = BossChatConnector(
        "http://127.0.0.1:9223",
        client_factory=client_factory,
        recheck_delay_seconds=0.0,
        preset_settle_delay_seconds=0.0,
        **kwargs,
    )
    monkeypatch.setattr(connector, "_poll_sleep", lambda _s: None)
    monkeypatch.setattr(connector, "_wait_seconds", lambda _s: None)
    return connector


# ---------------------------------------------------------------------------
# Offline unit tests (fast suite)
# ---------------------------------------------------------------------------


def test_production_timing_dwell_and_session_timeout_defaults():
    prod = BossChatConnector("http://127.0.0.1:9223")
    assert prod._max_session_seconds == 150.0
    assert prod._recheck_delay == 6.0
    assert prod._image_recheck_delay == 3.0
    assert prod._preset_settle_delay == 5.0

    test_conn = BossChatConnector("http://127.0.0.1:9223", _test_origin="http://127.0.0.1:18888")
    assert test_conn._max_session_seconds == 150.0
    assert test_conn._recheck_delay == 0.15
    assert test_conn._image_recheck_delay == 0.15
    assert test_conn._preset_settle_delay == 0.15


def test_spinner_stays_pending_until_delivered_and_dwell_uses_kind_defaults(monkeypatch: pytest.MonkeyPatch):
    assert ".chat-record .message-item.item-self" in MESSAGE_ROW
    assert ".status-loading" in _RECORDS_JS
    assert ".status-error" in _RECORDS_JS
    assert ".status-delivery" in _RECORDS_JS
    assert "lastText" in _VUE_MESSAGES_JS

    waits: list[float] = []
    polls = 0

    def handler(client: _ScriptedClient, expr: str, args: list[Any]):
        nonlocal polls
        if expr == _BODY_TEXT_JS:
            return "正常对话"
        if expr == _RECORDS_JS:
            polls += 1
            if polls <= 3:
                # Spinning loading icon -> sending=True must stay pending!
                return [{"text": "您好，想了解贵司岗位", "own": True, "failed": False, "sending": True, "image": False, "imageName": ""}]
            return [{"text": "送达\n您好，想了解贵司岗位", "own": True, "failed": False, "sending": False, "image": False, "imageName": ""}]
        if expr == _VUE_MESSAGES_JS:
            return []
        return None

    connector = BossChatConnector("http://127.0.0.1:9223", sleep_fn=waits.append)
    monkeypatch.setattr(connector, "_poll_sleep", lambda _s: None)
    client = _ScriptedClient(handler)

    connector._confirm_delivery(client, set(), _snap(), "您好，想了解贵司岗位", kind="text", baseline=0)
    # 3 pending polls + 1 delivered poll + 1 post-dwell recheck poll = 5
    assert polls == 5
    assert waits == [6.0]

    # Image delivery uses 3.0s production dwell
    waits.clear()
    img_polls = 0

    def img_handler(client: _ScriptedClient, expr: str, args: list[Any]):
        nonlocal img_polls
        if expr == _BODY_TEXT_JS:
            return "正常对话"
        if expr == _RECORDS_JS:
            img_polls += 1
            return [{"text": "", "own": True, "failed": False, "sending": img_polls < 2, "image": True, "imageName": "resume.png"}]
        return None

    connector._confirm_delivery(_ScriptedClient(img_handler), set(), _snap(), "resume.png", kind="image", baseline=0)
    assert waits == [3.0]


def test_vue_status_4_and_dom_failed_raise_unknown_outcome(monkeypatch: pytest.MonkeyPatch):
    connector = _fast_connector(monkeypatch)

    # 1. Vue status === 4 -> failed -> UnknownOutcome("SEND_REJECTED_AFTER_CLICK")
    def handler_vue_4(client: _ScriptedClient, expr: str, args: list[Any]):
        if expr == _BODY_TEXT_JS:
            return "正常对话"
        if expr == _RECORDS_JS:
            return []
        if expr == _VUE_MESSAGES_JS:
            return [{"text": "您好，想沟通岗位", "own": True, "status": "4"}]
        return None

    assert connector._delivery_state(_ScriptedClient(handler_vue_4), "您好，想沟通岗位") == "failed"
    with pytest.raises(UnknownOutcome, match="SEND_REJECTED_AFTER_CLICK"):
        connector._confirm_delivery(_ScriptedClient(handler_vue_4), set(), _snap(), "您好，想沟通岗位", kind="text", baseline=0)

    # 2. DOM failed (.status-error) -> failed -> UnknownOutcome("SEND_REJECTED_AFTER_CLICK")
    def handler_dom_fail(client: _ScriptedClient, expr: str, args: list[Any]):
        if expr == _BODY_TEXT_JS:
            return "正常对话"
        if expr == _RECORDS_JS:
            return [{"text": "您好，想沟通岗位", "own": True, "failed": True, "sending": False, "image": False, "imageName": ""}]
        if expr == _VUE_MESSAGES_JS:
            return []
        return None

    assert connector._delivery_state(_ScriptedClient(handler_dom_fail), "您好，想沟通岗位") == "failed"
    with pytest.raises(UnknownOutcome, match="SEND_REJECTED_AFTER_CLICK"):
        connector._confirm_delivery(_ScriptedClient(handler_dom_fail), set(), _snap(), "您好，想沟通岗位", kind="text", baseline=0)


def test_leading_and_trailing_status_badges_stripped_cleanly():
    assert _strip_status_badges("[送达] 您好，想了解岗位") == "您好，想了解岗位"
    assert _strip_status_badges("送达\n您好，想了解岗位\n已读") == "您好，想了解岗位"
    assert _strip_status_badges("[已读]您好，请问在吗？") == "您好，请问在吗？"
    assert _strip_status_badges("您好，请问在吗？ 送达") == "您好，请问在吗？"


def test_active_conversation_only_target_matching_and_pdf_input_exclusion():
    # Static check on active-conversation restriction in _OBSERVE_TARGET_JS
    assert ".chat-conversation" in _OBSERVE_TARGET_JS
    assert ".friend-content.selected" in _OBSERVE_TARGET_JS
    assert "isChatPage" in _OBSERVE_TARGET_JS

    # If active conversation only shows a different company/title (even if sidebar has target),
    # target_matches MUST return False.
    snap = _snap(job_ref="job-target-99", company="目标科技", title="资深后端")
    active_wrong = {"url": "https://www.zhipin.com/web/geek/chat", "text": "别的公司 · 前端工程师"}
    assert target_matches(snap, active_wrong) is False

    # Static check on PDF exclusion in _FIND_IMAGE_FILE_INPUT_JS
    assert "pdf" in _FIND_IMAGE_FILE_INPUT_JS
    assert "image" in _FIND_IMAGE_FILE_INPUT_JS
    assert "index" in _FIND_IMAGE_FILE_INPUT_JS


def test_toolbar_button_chooser_timeout_falls_back_cleanly_to_text_without_needs_review(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    img = tmp_path / "resume-p1.png"
    img.write_bytes(_VALID_PNG_1X1)
    delivered: list[str] = []

    def handler(client: _ScriptedClient, expr: str, args: list[Any]):
        if expr == _BODY_TEXT_JS:
            return "目标科技 AI后端工程师"
        if expr == _FIND_IMAGE_BUTTON_JS:
            return {"found": True, "x": 120, "y": 300, "source": "toolbar_index_3"}
        if expr == "__choose_file_via_click__":
            # Toolbar click did NOT open file chooser -> must NOT set acted=True!
            return {"chosen": False, "reason": "FILE_CHOOSER_NOT_OPENED"}
        if expr == _FIND_IMAGE_FILE_INPUT_JS:
            # No direct image file input (e.g. only PDF input exists)
            return {"found": False}
        if expr == _FIND_TEXT_INPUT_JS:
            return {"found": True, "x": 100, "y": 360, "isInput": False}
        if expr == _VUE_SILENT_PREPARE_JS:
            return {"ready": True, "readback": args[0], "method": "handleSubmit"}
        if expr == _VUE_SILENT_SUBMIT_JS:
            delivered.append("您好，请查收我的自我介绍。")
            return {"invoked": True, "method": "handleSubmit"}
        if expr == _RECORDS_JS:
            return [
                {"text": f"送达 {t}", "own": True, "failed": False, "sending": False, "image": False, "imageName": ""}
                for t in delivered
            ]
        if expr == _VUE_MESSAGES_JS:
            return []
        return None

    client = _ScriptedClient(handler)
    connector = _fast_connector(monkeypatch, client_factory=lambda *_a, **_kw: client)
    with connector.open_session(_snap()) as session:
        session._client = client
        session._prepared = True
        session._mode = "chat_page"

        # Clean BeforeActionFailure (NOT UnknownOutcome!) -> session stays alive for text fallback
        with pytest.raises(BeforeActionFailure, match="IMAGE_INPUT_MISSING"):
            session.perform("image", img)
        assert client.closed is False
        assert session._prepared is True

        res = session.perform("text", "您好，请查收我的自我介绍。")
        assert res == {"preset_greeting_used": False}
        assert delivered == ["您好，请查收我的自我介绍。"]


def test_preset_confirm_completes_5s_production_settle_dwell_and_sync_buffers(monkeypatch: pytest.MonkeyPatch):
    waits: list[float] = []
    polls: list[float] = []

    def handler(client: _ScriptedClient, expr: str, args: list[Any]):
        if expr == _BODY_TEXT_JS:
            return "正常页面"
        if expr == _POPUP_INSPECT_JS:
            return {"kind": "none"}
        if expr == _FIND_TEXT_INPUT_JS:
            return {"found": True, "x": 50, "y": 60, "isInput": True}
        if expr == _VUE_SILENT_PREPARE_JS:
            return {"ready": True, "readback": args[0], "method": "handleSubmit"}
        if expr == _VUE_SILENT_SUBMIT_JS:
            return {"invoked": True, "method": "handleSubmit"}
        return None

    connector = BossChatConnector("http://127.0.0.1:9223", sleep_fn=waits.append)
    monkeypatch.setattr(connector, "_poll_sleep", polls.append)
    client = _ScriptedClient(handler)

    connector._wait_after_preset_confirm(client)
    assert waits == [5.0]

    # Channel 1 sync buffer (0.25s in production) between prepare & submit
    polls.clear()
    connector._send_text_dual_channel(client, "您好，测试同步缓冲。", lambda: None)
    assert 0.25 in polls

    # Channel 2 sync buffer (0.3s in production) after insert_text
    polls.clear()
    typed = ""

    def ch2_handler(c: _ScriptedClient, expr: str, args: list[Any]):
        if expr == _BODY_TEXT_JS:
            return "正常页面"
        if expr == _FIND_TEXT_INPUT_JS:
            return {"found": True, "x": 50, "y": 60, "isInput": True}
        if expr == _VUE_SILENT_PREPARE_JS:
            return {"ready": False}
        if expr == _READ_TEXT_INPUT_JS:
            return {"found": True, "value": typed}
        if expr == _FIND_SEND_BUTTON_JS:
            return {"found": True, "enabled": True, "x": 150, "y": 160}
        return None

    c2 = _ScriptedClient(ch2_handler)
    orig_ins = c2.insert_text

    def cap_ins(t: str):
        nonlocal typed
        typed = t
        orig_ins(t)

    c2.insert_text = cap_ins  # type: ignore[method-assign]
    connector._send_text_dual_channel(c2, "您好，Channel2缓冲测试。", lambda: None)
    assert 0.3 in polls


def test_chat_list_matches_supports_listitem_namebox_rejects_loading_and_strips_prefix(monkeypatch: pytest.MonkeyPatch):
    assert "li[role='listitem']" in CHAT_LIST_ROWS
    connector = _fast_connector(monkeypatch)
    snap = _snap(company="星海智算", title="算法工程师")

    # Loading row MUST be rejected
    c_loading = _ScriptedClient(
        lambda _c, expr, _a: [{"text": "王经理\n[送达] 您好，对贵司很感兴趣", "company": "星海智算", "loading": True}]
        if expr == _CHAT_LIST_TEXTS_JS
        else None
    )
    assert connector._chat_list_matches(c_loading, snap, "您好，对贵司很感兴趣", kind="text") is False

    # Delivered row using .name-box span company & leading [送达] matches text & image
    c_delivered = _ScriptedClient(
        lambda _c, expr, _a: [{"text": "王经理\n[送达] 您好，对贵司很感兴趣", "company": "星海智算", "loading": False}]
        if expr == _CHAT_LIST_TEXTS_JS
        else None
    )
    assert connector._chat_list_matches(c_delivered, snap, "您好，对贵司很感兴趣", kind="text") is True

    c_img = _ScriptedClient(
        lambda _c, expr, _a: [{"text": "王经理\n[送达] [图片]", "company": "星海智算", "loading": False}]
        if expr == _CHAT_LIST_TEXTS_JS
        else None
    )
    assert connector._chat_list_matches(c_img, snap, "resume-1.png", kind="image") is True


# ---------------------------------------------------------------------------
# Slow local loopback Chromium 1243 native CDP E2E tests
# ---------------------------------------------------------------------------

_JOB_D3_HTML = """<!doctype html><meta charset="utf-8"><title>D3 岗位</title>
<main>
  <h1>目标科技 · AI后端工程师 · d3-job-1</h1>
  <a class="btn-startchat" href="javascript:void(0)">立即沟通</a>
</main>
<script>
document.querySelector('.btn-startchat').onclick = () => {
  location.href = '/chat.html' + location.search;
};
</script>
"""

_CHAT_D3_HTML = """<!doctype html><meta charset="utf-8"><title>D3 会话</title>
<style>
  .layout { display: flex; gap: 20px; }
  .chat-user { width: 220px; border: 1px solid #ccc; padding: 8px; }
  .chat-conversation { flex: 1; border: 1px solid #ccc; padding: 12px; }
  .chat-controls { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
  .tool-icon { display: inline-flex; width: 24px; height: 24px; align-items: center; justify-content: center; border: 1px solid #999; cursor: pointer; }
  #chat-input { width: 320px; height: 48px; display: block; }
</style>
<div class="layout">
  <aside class="chat-user">
    <ul class="user-list">
      <li role="listitem" class="friend-content">
        <div class="name-box"><span>李HR</span><span>目标科技</span></div>
        <span class="job-title">AI后端工程师</span>
        <span class="last-msg">历史记录</span>
      </li>
      <li role="listitem" class="friend-content selected">
        <div class="name-box"><span>张HR</span><span id="sidebar-selected-company">目标科技</span></div>
        <span class="last-msg" id="sidebar-last-msg">等待沟通</span>
      </li>
    </ul>
  </aside>
  <section class="chat-conversation">
    <header class="position-main">
      <h2 id="active-header">目标科技 · AI后端工程师</h2>
    </header>
    <div class="chat-record" id="messages"></div>
    <div class="chat-editor">
      <!-- Decoy PDF-only resume input placed FIRST in DOM: must NEVER be touched! -->
      <input id="pdf-resume-input" type="file" accept=".pdf,application/pdf" style="display:none" />
      <div class="chat-controls" id="toolbar">
        <span class="tool-icon" id="icon-1" title="表情">☺</span>
        <span class="tool-icon" id="icon-2" title="常用语">文</span>
        <span class="tool-icon" id="icon-3">图</span>
        <button type="button" id="btn-send-resume">发简历</button>
        <button type="button" id="btn-phone">换电话</button>
      </div>
      <textarea id="chat-input"></textarea>
      <button class="btn-send" type="button">发送</button>
    </div>
  </section>
</div>
<script>
const params = new URLSearchParams(location.search);
const mode = params.get('mode') || 'spinner_to_delivered';

if (mode === 'wrong_active_company') {
  // Sidebar STILL has unselected 目标科技 · AI后端工程师, while active conversation is a DIFFERENT HR/company!
  document.querySelector('#active-header').textContent = '别的公司 · 运维工程师';
  document.querySelector('#sidebar-selected-company').textContent = '别的公司';
}

const messages = document.querySelector('#messages');
const input = document.querySelector('#chat-input');
const sendBtn = document.querySelector('.btn-send');
const pdfInput = document.querySelector('#pdf-resume-input');
const icon3 = document.querySelector('#icon-3');
const sidebarLast = document.querySelector('#sidebar-last-msg');

pdfInput.addEventListener('change', () => {
  fetch('/event?kind=pdf_input_touched').catch(() => {});
});

const vueList = [];
messages.__vue__ = { list$: vueList };

function appendMessage(text, imageName = '') {
  const row = document.createElement('div');
  row.className = 'message-item item-self';

  if (mode === 'vue_status_4') {
    vueList.push({ lastText: text, isSelf: true, status: 4 });
    return;
  }

  const statusEl = document.createElement('span');
  const contentEl = document.createElement('div');
  contentEl.className = 'message-content';
  if (imageName) {
    const img = document.createElement('img');
    img.alt = imageName;
    contentEl.append(img);
  } else {
    contentEl.textContent = text;
  }

  if (mode === 'spinner_to_delivered') {
    // Starts as icon-only spinning loader (.status-loading, NO text)
    statusEl.className = 'message-status status-loading';
    statusEl.textContent = '';
    row.append(statusEl, contentEl);
    messages.append(row);
    setTimeout(() => {
      statusEl.className = 'message-status status-delivery';
      statusEl.textContent = '送达';
      sidebarLast.textContent = '[送达] ' + (imageName ? '[图片]' : text);
      fetch('/event?kind=transitioned_to_delivered').catch(() => {});
    }, 600);
    return;
  }

  statusEl.className = 'message-status status-delivery';
  statusEl.textContent = '送达';
  row.append(statusEl, contentEl);
  messages.append(row);
  sidebarLast.textContent = '[送达] ' + (imageName ? '[图片]' : text);
}

sendBtn.onclick = () => {
  const val = (input.value || '').trim();
  if (!val) return;
  input.value = '';
  appendMessage(val);
};

// 3rd toolbar icon dynamically creates an unattached image file input & triggers OS file chooser
icon3.addEventListener('click', () => {
  fetch('/event?kind=toolbar_icon3_clicked').catch(() => {});
  const dynamicInput = document.createElement('input');
  dynamicInput.type = 'file';
  dynamicInput.accept = 'image/png,image/jpeg';
  dynamicInput.addEventListener('change', e => {
    const f = e.target.files && e.target.files[0];
    if (f) {
      fetch('/event?kind=dynamic_image_chosen_' + encodeURIComponent(f.name)).catch(() => {});
      appendMessage('', f.name);
    }
  });
  dynamicInput.click();
});
</script>
"""


@pytest.fixture
def d3_server(tmp_path: Path):
    pages = tmp_path / "d3_pages"
    pages.mkdir()
    (pages / "job.html").write_text(_JOB_D3_HTML, encoding="utf-8")
    (pages / "chat.html").write_text(_CHAT_D3_HTML, encoding="utf-8")

    events: list[str] = []
    lock = threading.Lock()

    class _Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path.startswith("/event?kind="):
                kind = self.path.split("kind=", 1)[1]
                with lock:
                    events.append(kind)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")
                return
            super().do_GET()

    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Handler, directory=str(pages)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", events
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _set_job_meta(db_path: Path, job_id: int, stable_id: str, url: str) -> None:
    with transaction(db_path) as cx:
        cx.execute(
            "UPDATE jobs SET stable_job_id=?, normalized_url=?, company='目标科技', title='AI后端工程师' WHERE id=?",
            (stable_id, url, job_id),
        )


def _ensure_valid_png_pages(db_path: Path, resume_version_id: str) -> None:
    with transaction(db_path) as cx:
        row = cx.execute("SELECT artifact_json FROM resume_versions WHERE id=?", (resume_version_id,)).fetchone()
        artifact = json.loads(row["artifact_json"])
        for idx, page in enumerate(artifact["pages"], start=1):
            p = Path(page["path"])
            payload = _VALID_PNG_1X1 + bytes([idx])
            p.write_bytes(payload)
            page["bytes"] = len(payload)
            page["sha256"] = hashlib.sha256(payload).hexdigest()
        raw = canonical_json(artifact)
        cx.execute(
            "UPDATE resume_versions SET artifact_json=?, artifact_sha256=? WHERE id=?",
            (raw, sha256_text(raw), resume_version_id),
        )


def _live_page_count(cdp_url: str) -> int:
    with urlopen(f"{cdp_url}/json/list", timeout=2.0) as resp:
        items = json.loads(resp.read().decode("utf-8"))
    return sum(1 for item in items if item.get("type") == "page")


@pytest.mark.slow
def test_e2e_spinner_transitions_to_delivered_and_waits_dwell(local_cdp, d3_server):
    origin, events = d3_server
    before_tabs = _live_page_count(local_cdp)
    connector = BossChatConnector(local_cdp, _test_origin=origin, recheck_delay_seconds=0.15)

    events.clear()
    t0 = time.monotonic()
    connector.perform(
        _snap(job_ref="d3-job-1", url=f"{origin}/job.html?mode=spinner_to_delivered"),
        "text",
        "您好，等待加载圈变为送达测试。",
    )
    elapsed = time.monotonic() - t0
    assert "transitioned_to_delivered" in events
    assert elapsed >= 0.65
    assert _live_page_count(local_cdp) == before_tabs


@pytest.mark.slow
def test_e2e_vue_status_4_raises_unknown_outcome(local_cdp, d3_server):
    origin, _ = d3_server
    before_tabs = _live_page_count(local_cdp)
    connector = BossChatConnector(local_cdp, _test_origin=origin, recheck_delay_seconds=0.1)

    with pytest.raises(UnknownOutcome, match="SEND_REJECTED_AFTER_CLICK"):
        connector.perform(
            _snap(job_ref="d3-job-1", url=f"{origin}/job.html?mode=vue_status_4"),
            "text",
            "您好，Vue status 4 失败测试。",
        )
    assert _live_page_count(local_cdp) == before_tabs


@pytest.mark.slow
def test_e2e_sidebar_only_company_mismatch_is_rejected(local_cdp, d3_server):
    origin, _ = d3_server
    before_tabs = _live_page_count(local_cdp)
    connector = BossChatConnector(local_cdp, _test_origin=origin, recheck_delay_seconds=0.1)

    # Note: job_ref is NOT present in chat.html; only unselected sidebar contains 目标科技 · AI后端工程师!
    with pytest.raises(BeforeActionFailure, match="CHAT_TARGET_MISMATCH"):
        connector.perform(
            _snap(job_ref="d3-job-1", url=f"{origin}/job.html?mode=wrong_active_company"),
            "text",
            "绝对不能发给错误HR的消息",
        )
    assert _live_page_count(local_cdp) == before_tabs


@pytest.mark.slow
def test_e2e_toolbar_3rd_icon_silent_file_chooser_sends_2_pngs_and_text_ignoring_pdf_input(
    local_cdp,
    d3_server,
    tmp_path: Path,
):
    origin, events = d3_server
    before_tabs = _live_page_count(local_cdp)
    connector = BossChatConnector(local_cdp, _test_origin=origin, recheck_delay_seconds=0.1)

    events.clear()
    sender, jobs, items, _ = service(tmp_path / "d3_toolbar", 1, connector)
    _set_job_meta(sender.repository.path, jobs[0], "d3-job-1", f"{origin}/job.html?mode=toolbar_upload")
    _ensure_valid_png_pages(sender.repository.path, items[0]["resume_version_id"])
    sender.approve("batch-d3-toolbar", items)
    res = sender.run_batch("batch-d3-toolbar")[0]

    assert res["status"] == "sent"
    assert res["error_code"] == ""
    assert [s["status"] for s in res["steps"]] == ["success", "success", "success"]
    assert events.count("toolbar_icon3_clicked") == 2
    assert sum(1 for e in events if e.startswith("dynamic_image_chosen_")) == 2
    assert "pdf_input_touched" not in events
    assert _live_page_count(local_cdp) == before_tabs
