from __future__ import annotations

import base64
import functools
import hashlib
import json
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.request import urlopen

import pytest

from backend.collection.repository import canonical_json, sha256_text
from backend.db import transaction
from backend.sending.boss_connector import (
    _BODY_TEXT_JS,
    _FIND_SEND_BUTTON_JS,
    _FIND_TEXT_INPUT_JS,
    _HAS_CHAT_CONTROLS_JS,
    _HAS_FILE_INPUT_JS,
    _OBSERVE_TARGET_JS,
    _POPUP_INSPECT_JS,
    _READ_TEXT_INPUT_JS,
    _RECORDS_JS,
    _VUE_MESSAGES_JS,
    _VUE_SILENT_PREPARE_JS,
    _VUE_SILENT_SUBMIT_JS,
    BossChatConnector,
)
from backend.sending.connector import BeforeActionFailure, SafetyStop
from tests.sending.test_boss_sending import local_cdp  # noqa: F401
from tests.support.sending_fixtures import service


_VALID_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScL/nwAAAABJRU5ErkJggg=="
)


class _ScriptedClient:
    """Offline mock CDP client for deterministic readiness & Vue submit unit tests."""

    def __init__(self, handler, *, initial_url: str = "https://www.zhipin.com/job_detail/job-1.html"):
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

    def set_file_input(self, selector: str, files: list[str]) -> None:
        self.calls.append(("set_file_input", (selector, files)))

    def close_target(self, target_id: str) -> None:
        self.calls.append(("close_target", target_id))

    def close(self) -> None:
        self.closed = True
        self.calls.append(("close", None))


def _snap(url: str = "https://www.zhipin.com/job_detail/job-1.html") -> dict[str, Any]:
    return {
        "job_ref": "job-1",
        "company": "虚构公司",
        "title": "后端工程师",
        "job_url": url,
    }


def _fast_connector(monkeypatch: pytest.MonkeyPatch, client_factory=None, **kwargs) -> BossChatConnector:
    connector = BossChatConnector("http://127.0.0.1:9223", client_factory=client_factory, recheck_delay_seconds=0.0, **kwargs)
    monkeypatch.setattr(connector, "_poll_sleep", lambda _s: None)
    monkeypatch.setattr(connector, "_wait_seconds", lambda _s: None)
    return connector


# ---------------------------------------------------------------------------
# Offline unit tests (fast suite)
# ---------------------------------------------------------------------------


def test_hidden_textarea_and_file_only_do_not_fool_readiness(monkeypatch: pytest.MonkeyPatch):
    assert "display === 'none'" in _HAS_CHAT_CONTROLS_JS
    assert "visibility === 'hidden'" in _HAS_CHAT_CONTROLS_JS
    assert "opacity === '0'" in _HAS_CHAT_CONTROLS_JS
    assert "rect.width > 0 && rect.height > 0" in _HAS_CHAT_CONTROLS_JS
    assert "hasVisibleInput" in _HAS_CHAT_CONTROLS_JS
    assert "hasFileInput" in _HAS_CHAT_CONTROLS_JS

    controls_polls = 0

    def handler(client: _ScriptedClient, expr: str, args: list[Any]):
        nonlocal controls_polls
        if expr == _BODY_TEXT_JS:
            return "虚构公司 后端工程师"
        if expr == _POPUP_INSPECT_JS:
            return {"kind": "none"}
        if expr == _HAS_CHAT_CONTROLS_JS:
            controls_polls += 1
            if controls_polls < 4:
                # Skeleton page: hidden textarea + hidden file input only -> NOT ready
                return {"hasAny": False, "hasVisibleInput": False, "hasChatInput": False, "hasFileInput": True}
            return {"hasAny": True, "hasVisibleInput": True, "hasChatInput": True, "hasFileInput": True}
        if expr == _OBSERVE_TARGET_JS:
            return {"url": client.current_url, "text": "虚构公司 后端工程师 job-1"}
        return None

    client = _ScriptedClient(handler, initial_url="https://www.zhipin.com/web/geek/chat?jid=job-1")
    connector = _fast_connector(monkeypatch)
    mode, payload = connector._resolve_chat_or_popup(
        client,
        before_target_ids=set(),
        job_target_id="tab-1",
        snapshot=_snap(),
        click_info={"clicked": True, "redirectUrl": ""},
    )
    assert mode == "chat_page"
    assert payload is None
    assert controls_polls == 4


def test_startchat_dialog_redirect_url_waits_for_visible_composer(monkeypatch: pytest.MonkeyPatch):
    controls_polls_after_nav = 0
    navigated_urls: list[str] = []

    def handler(client: _ScriptedClient, expr: str, args: list[Any]):
        nonlocal controls_polls_after_nav
        if expr == _BODY_TEXT_JS:
            return "虚构公司 后端工程师"
        if expr == _POPUP_INSPECT_JS:
            if "/web/geek/chat" not in client.current_url:
                return {"kind": "startchat_dialog"}
            return {"kind": "none"}
        if expr == _HAS_CHAT_CONTROLS_JS:
            if "/web/geek/chat" in client.current_url:
                controls_polls_after_nav += 1
                if controls_polls_after_nav < 3:
                    return {"hasAny": False, "hasVisibleInput": False, "hasChatInput": False, "hasFileInput": False}
                return {"hasAny": True, "hasVisibleInput": True, "hasChatInput": True, "hasFileInput": False}
            return {"hasAny": False, "hasVisibleInput": False, "hasChatInput": False, "hasFileInput": False}
        if expr == _OBSERVE_TARGET_JS:
            return {"url": client.current_url, "text": "虚构公司 后端工程师 job-1"}
        return None

    client = _ScriptedClient(handler)
    orig_nav = client.navigate

    def track_nav(url: str, **kwargs):
        navigated_urls.append(url)
        orig_nav(url, **kwargs)

    client.navigate = track_nav  # type: ignore[method-assign]
    connector = _fast_connector(monkeypatch)

    mode, payload = connector._resolve_chat_or_popup(
        client,
        before_target_ids=set(),
        job_target_id="tab-1",
        snapshot=_snap(),
        click_info={"clicked": True, "redirectUrl": "/web/geek/chat?jid=job-1"},
    )
    assert mode == "chat_page"
    assert payload is None
    assert navigated_urls == ["https://www.zhipin.com/web/geek/chat?jid=job-1"]
    # Must NOT have returned immediately on navigate; waited for 3 hydration polls!
    assert controls_polls_after_nav == 3


def test_wait_for_chat_composer_ready_polls_with_safety_and_aborts_on_safety_stop(monkeypatch: pytest.MonkeyPatch):
    # 1. Succeeds after composer becomes visible on 4th poll, checking safety on every poll
    safety_calls = 0
    find_calls = 0

    def handler_ready(client: _ScriptedClient, expr: str, args: list[Any]):
        nonlocal safety_calls, find_calls
        if expr == _BODY_TEXT_JS:
            safety_calls += 1
            return "虚构公司 正常会话"
        if expr == _FIND_TEXT_INPUT_JS:
            find_calls += 1
            if find_calls < 4:
                return {"found": False}
            return {"found": True, "x": 120, "y": 340, "isInput": False}
        return None

    connector = _fast_connector(monkeypatch)
    field = connector._wait_for_chat_composer_ready(_ScriptedClient(handler_ready))
    assert field == {"found": True, "x": 120, "y": 340, "isInput": False}
    assert find_calls == 4
    assert safety_calls == 4

    # 2. SafetyStop during composer wait immediately aborts with uncertain=False
    safety_calls_2 = 0
    find_calls_2 = 0

    def handler_safety(client: _ScriptedClient, expr: str, args: list[Any]):
        nonlocal safety_calls_2, find_calls_2
        if expr == _BODY_TEXT_JS:
            safety_calls_2 += 1
            return "请完成安全验证滑块" if safety_calls_2 == 2 else "正常加载中"
        if expr == _FIND_TEXT_INPUT_JS:
            find_calls_2 += 1
            return {"found": False}
        return None

    with pytest.raises(SafetyStop) as exc_info:
        connector._wait_for_chat_composer_ready(_ScriptedClient(handler_safety))
    assert str(exc_info.value) == "captcha"
    assert exc_info.value.uncertain is False
    assert safety_calls_2 == 2
    assert find_calls_2 == 1

    # 3. Exhausting polls raises BeforeActionFailure("MESSAGE_INPUT_MISSING")
    def handler_missing(client: _ScriptedClient, expr: str, args: list[Any]):
        if expr == _BODY_TEXT_JS:
            return "正常会话"
        if expr == _FIND_TEXT_INPUT_JS:
            return {"found": False}
        return None

    with pytest.raises(BeforeActionFailure, match="MESSAGE_INPUT_MISSING"):
        connector._wait_for_chat_composer_ready(_ScriptedClient(handler_missing), attempts=3, interval_sec=0.01)


def test_delayed_file_input_grace_window_and_missing_file_fallback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    img = tmp_path / "resume-page-1.png"
    img.write_bytes(_VALID_PNG_1X1)

    # 1. Delayed _HAS_FILE_INPUT_JS succeeds on 3rd poll within grace window (with safety checked each poll)
    file_polls = 0
    safety_polls = 0

    def handler_delayed_file(client: _ScriptedClient, expr: str, args: list[Any]):
        nonlocal file_polls, safety_polls
        if expr == _BODY_TEXT_JS:
            safety_polls += 1
            return "虚构公司 后端工程师"
        if expr == _HAS_FILE_INPUT_JS:
            file_polls += 1
            return file_polls >= 3
        return None

    connector = _fast_connector(monkeypatch)
    assert connector._wait_for_file_input(_ScriptedClient(handler_delayed_file)) is True
    assert file_polls == 3
    assert safety_polls == 3

    # 2. SafetyStop during file-input grace polling aborts immediately with uncertain=False
    file_safety_polls = 0

    def handler_file_safety(client: _ScriptedClient, expr: str, args: list[Any]):
        nonlocal file_safety_polls
        if expr == _BODY_TEXT_JS:
            file_safety_polls += 1
            return "请先登录" if file_safety_polls == 2 else "正常会话"
        if expr == _HAS_FILE_INPUT_JS:
            return False
        return None

    with pytest.raises(SafetyStop) as safety_exc:
        connector._wait_for_file_input(_ScriptedClient(handler_file_safety))
    assert str(safety_exc.value) == "login_required"
    assert safety_exc.value.uncertain is False
    assert file_safety_polls == 2

    # 3. Missing file input raises IMAGE_INPUT_MISSING, keeps prepared tab alive, and text fallback succeeds
    delivered_texts: list[str] = []
    client_holder: list[_ScriptedClient] = []

    def handler_no_file(client: _ScriptedClient, expr: str, args: list[Any]):
        if expr == _BODY_TEXT_JS:
            return "虚构公司 后端工程师 job-1"
        if expr == _HAS_FILE_INPUT_JS:
            return False
        if expr == _FIND_TEXT_INPUT_JS:
            return {"found": True, "x": 50, "y": 50, "isInput": False}
        if expr == _VUE_SILENT_PREPARE_JS:
            return {"ready": True, "readback": args[0], "method": "handleSubmit"}
        if expr == _VUE_SILENT_SUBMIT_JS:
            delivered_texts.append("您好，想了解岗位。")
            return {"invoked": True, "method": "handleSubmit"}
        if expr == _RECORDS_JS:
            return [{"text": t, "own": True, "failed": False, "sending": False, "image": False, "imageName": ""} for t in delivered_texts]
        if expr == _VUE_MESSAGES_JS:
            return []
        return None

    mock_client = _ScriptedClient(handler_no_file, initial_url="https://www.zhipin.com/web/geek/chat?jid=job-1")
    client_holder.append(mock_client)
    connector2 = _fast_connector(monkeypatch, client_factory=lambda *_a, **_kw: mock_client)

    with connector2.open_session(_snap()) as session:
        session._client = mock_client
        session._prepared = True
        session._mode = "chat_page"

        with pytest.raises(BeforeActionFailure, match="IMAGE_INPUT_MISSING"):
            session.perform("image", img)
        # Prepared session must stay alive for same-session text fallback
        assert mock_client.closed is False
        assert session._prepared is True

        res = session.perform("text", "您好，想了解岗位。")
        assert res == {"preset_greeting_used": False}
        assert delivered_texts == ["您好，想了解岗位。"]


def test_channel1_vue_handle_submit_and_enable_submit_and_channel2_fallback(monkeypatch: pytest.MonkeyPatch):
    # Verify JS constants include handleSubmit, 15-level walk, innerText, and _data.enableSubmit = true
    assert "'handleSubmit'" in _VUE_SILENT_PREPARE_JS
    assert "'handleSubmit'" in _VUE_SILENT_SUBMIT_JS
    assert "depth <= 15" in _VUE_SILENT_PREPARE_JS
    assert "depth <= 15" in _VUE_SILENT_SUBMIT_JS
    assert "input.innerText = text" in _VUE_SILENT_PREPARE_JS
    assert "ownerVm._data.enableSubmit = true" in _VUE_SILENT_PREPARE_JS
    assert "vm._data.enableSubmit = true" in _VUE_SILENT_SUBMIT_JS

    connector = _fast_connector(monkeypatch)

    # 1. Channel 1 handles brief Vue re-render (composer appears on 2nd poll) then submits silently via handleSubmit
    find_polls = 0
    acted_flags: list[bool] = []
    submitted: list[str] = []

    def handler_vue_ok(client: _ScriptedClient, expr: str, args: list[Any]):
        nonlocal find_polls
        if expr == _BODY_TEXT_JS:
            return "正常会话"
        if expr == _FIND_TEXT_INPUT_JS:
            find_polls += 1
            return {"found": False} if find_polls == 1 else {"found": True, "x": 100, "y": 200, "isInput": False}
        if expr == _VUE_SILENT_PREPARE_JS:
            return {"ready": True, "readback": args[0], "method": "handleSubmit"}
        if expr == _VUE_SILENT_SUBMIT_JS:
            submitted.append("handleSubmit")
            return {"invoked": True, "method": "handleSubmit"}
        return None

    client1 = _ScriptedClient(handler_vue_ok)
    connector._send_text_dual_channel(client1, "您好，对岗位很感兴趣。", lambda: acted_flags.append(True))
    assert find_polls == 2
    assert submitted == ["handleSubmit"]
    assert acted_flags == [True]
    # Channel 2 trusted input was NOT needed
    assert not any(op in {"click_at", "insert_text"} for op, _ in client1.calls)

    # 2. Channel 1 returns ready=False -> seamless Channel 2 trusted CDP fallback
    typed_value = ""
    acted_flags_2: list[bool] = []

    def handler_fallback(client: _ScriptedClient, expr: str, args: list[Any]):
        if expr == _BODY_TEXT_JS:
            return "正常会话"
        if expr == _FIND_TEXT_INPUT_JS:
            return {"found": True, "x": 88, "y": 99, "isInput": True}
        if expr == _VUE_SILENT_PREPARE_JS:
            return {"ready": False}
        if expr == _READ_TEXT_INPUT_JS:
            return {"found": True, "value": typed_value}
        if expr == _FIND_SEND_BUTTON_JS:
            return {"found": True, "enabled": True, "x": 200, "y": 210}
        return None

    client2 = _ScriptedClient(handler_fallback)
    orig_insert = client2.insert_text

    def capture_insert(text: str):
        nonlocal typed_value
        typed_value = text
        orig_insert(text)

    client2.insert_text = capture_insert  # type: ignore[method-assign]
    connector._send_text_dual_channel(client2, "您好，Fallback测试。", lambda: acted_flags_2.append(True))
    assert acted_flags_2 == [True]
    assert ("click_at", (88.0, 99.0)) in client2.calls
    assert ("insert_text", "您好，Fallback测试。") in client2.calls
    assert ("click_at", (200.0, 210.0)) in client2.calls


# ---------------------------------------------------------------------------
# Slow local loopback Chromium 1243 native CDP E2E tests
# ---------------------------------------------------------------------------

_JOB_DELAYED_CHAT_HTML = """<!doctype html><meta charset="utf-8"><title>虚构岗位</title>
<main>
  <h1>虚构公司 · 后端工程师 · d2-delayed</h1>
  <a class="btn-startchat" redirect-url="/chat.html?jid=d2-delayed" href="javascript:void(0)">立即沟通</a>
</main>
<script>
document.querySelector('.btn-startchat').onclick = () => {
  location.href = '/chat.html?jid=d2-delayed' + (location.search ? '&' + location.search.slice(1) : '');
};
</script>
"""

_JOB_STARTCHAT_REDIRECT_HTML = """<!doctype html><meta charset="utf-8"><title>虚构岗位</title>
<main>
  <h1>虚构公司 · 后端工程师 · d2-redirect</h1>
  <a class="btn-startchat" redirect-url="/chat.html?jid=d2-redirect" href="javascript:void(0)">立即沟通</a>
  <div class="dialog-wrap startchat-dialog" style="display:none">
    <h3>首次沟通</h3>
    <textarea class="input-area"></textarea>
    <button class="send-message" type="button">发送</button>
  </div>
</main>
<script>
document.querySelector('.btn-startchat').onclick = () => {
  document.querySelector('.startchat-dialog').style.display = 'block';
};
</script>
"""

_CHAT_DELAYED_HYDRATION_HTML = """<!doctype html><meta charset="utf-8"><title>虚构会话</title>
<main>
  <div class="chat-conversation" id="conv-root">
    <h1>虚构公司 · 后端工程师 · <span id="jid-label"></span></h1>
    <!-- Hidden skeleton textarea at t=0 MUST NOT fool readiness -->
    <textarea id="skeleton-hidden" style="display:none"></textarea>
    <div style="display:none"><textarea id="ancestor-hidden"></textarea></div>
    <section class="chat-record" id="messages"></section>
    <div id="composer-mount"></div>
    <div id="upload-mount"></div>
    <div id="chat-list"><div class="chat-row">虚构公司</div></div>
  </div>
</main>
<script>
const params = new URLSearchParams(location.search);
const jid = params.get('jid') || 'd2-delayed';
document.querySelector('#jid-label').textContent = jid;
const messages = document.querySelector('#messages');

function appendRow(text, imageName = '') {
  const row = document.createElement('div');
  row.className = 'message-item item-myself own';
  if (imageName) {
    const img = document.createElement('img');
    img.alt = imageName;
    row.append(img);
  } else {
    row.textContent = text;
  }
  messages.append(row);
  document.querySelector('.chat-row').textContent = '虚构公司 ' + (imageName ? '图片' : text);
}

// Mount visible chat composer after 700ms (simulating slow BOSS Vue SPA hydration)
setTimeout(() => {
  const mount = document.querySelector('#composer-mount');
  if (params.get('vue_handle_submit') === '1') {
    // Build a 13-level nested wrapper to prove 15-level ancestor walk + handleSubmit + _data.enableSubmit
    const host = document.createElement('div');
    host.id = 'vue-host';
    let inner = host;
    for (let i = 0; i < 13; i += 1) {
      const wrap = document.createElement('div');
      inner.append(wrap);
      inner = wrap;
    }
    const input = document.createElement('div');
    input.id = 'chat-input';
    input.setAttribute('contenteditable', 'true');
    input.style.width = '240px';
    input.style.height = '40px';
    input.style.border = '1px solid #999';
    inner.append(input);

    const btn = document.createElement('button');
    btn.className = 'btn-send';
    btn.type = 'button';
    btn.textContent = '发送';
    btn.onclick = () => {
      fetch('/event?kind=dom_button_clicked').catch(() => {});
      const val = (input.innerText || '').trim();
      if (val) appendRow(val);
    };
    host.append(btn);
    mount.append(host);

    const vueData = { enableSubmit: false };
    host.__vue__ = {
      _data: vueData,
      handleSubmit() {
        if (vueData.enableSubmit !== true) {
          fetch('/event?kind=enable_submit_was_false').catch(() => {});
          return;
        }
        const val = (input.innerText || '').trim();
        if (val) {
          fetch('/event?kind=vue_handle_submit').catch(() => {});
          appendRow(val);
        }
      }
    };
  } else {
    const textarea = document.createElement('textarea');
    textarea.id = 'chat-input';
    textarea.style.width = '240px';
    textarea.style.height = '40px';
    const btn = document.createElement('button');
    btn.className = 'btn-send';
    btn.type = 'button';
    btn.textContent = '发送';
    btn.onclick = () => {
      if (textarea.value) appendRow(textarea.value);
    };
    mount.append(textarea, btn);
  }
}, 700);

// Mount hidden file input 200ms AFTER composer (at t=900ms) to prove bounded grace polling
setTimeout(() => {
  if (params.get('no_upload') === '1') return;
  const fileInput = document.createElement('input');
  fileInput.id = 'image-file';
  fileInput.type = 'file';
  fileInput.accept = 'image/png';
  fileInput.style.display = 'none';
  fileInput.onchange = e => {
    const f = e.target.files && e.target.files[0];
    if (f) appendRow('', f.name);
  };
  document.querySelector('#upload-mount').append(fileInput);
}, 900);
</script>
"""


@pytest.fixture
def d2_server(tmp_path: Path):
    pages = tmp_path / "d2_pages"
    pages.mkdir()
    (pages / "job_delayed.html").write_text(_JOB_DELAYED_CHAT_HTML, encoding="utf-8")
    (pages / "job_startchat_redirect.html").write_text(_JOB_STARTCHAT_REDIRECT_HTML, encoding="utf-8")
    (pages / "chat.html").write_text(_CHAT_DELAYED_HYDRATION_HTML, encoding="utf-8")

    hits: list[str] = []
    events: list[str] = []
    lock = threading.Lock()

    class _Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            with lock:
                hits.append(self.path)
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
        yield f"http://127.0.0.1:{server.server_port}", hits, events
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _set_job_meta(db_path: Path, job_id: int, stable_id: str, url: str) -> None:
    with transaction(db_path) as cx:
        cx.execute(
            "UPDATE jobs SET stable_job_id=?, normalized_url=?, company='虚构公司', title='后端工程师' WHERE id=?",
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
def test_e2e_delayed_hydration_chat_text_and_image_succeed(local_cdp, d2_server, tmp_path: Path):
    origin, hits, _ = d2_server
    before_tabs = _live_page_count(local_cdp)
    connector = BossChatConnector(local_cdp, _test_origin=origin, recheck_delay_seconds=0.1)

    # 1. Text-only on delayed-hydration chat page (hidden textarea at t=0, visible #chat-input at t=700ms)
    connector.perform(
        {
            "job_ref": "d2-delayed",
            "company": "虚构公司",
            "title": "后端工程师",
            "job_url": f"{origin}/job_delayed.html",
        },
        "text",
        "您好，延迟水合文本测试。",
    )
    assert _live_page_count(local_cdp) == before_tabs

    # 2. Full image+text multi-step batch on delayed-hydration chat page (composer at 700ms, file input at 900ms)
    hits.clear()
    sender, jobs, items, _ = service(tmp_path / "delayed_multi", 1, connector)
    _set_job_meta(sender.repository.path, jobs[0], "d2-delayed", f"{origin}/job_delayed.html")
    _ensure_valid_png_pages(sender.repository.path, items[0]["resume_version_id"])
    sender.approve("batch-d2-delayed", items)
    res = sender.run_batch("batch-d2-delayed")[0]

    assert res["status"] == "sent"
    assert res["error_code"] == ""
    assert [s["status"] for s in res["steps"]] == ["success", "success", "success"]
    assert sum(1 for p in hits if p.startswith("/job_delayed.html")) == 1
    assert _live_page_count(local_cdp) == before_tabs


@pytest.mark.slow
def test_e2e_startchat_dialog_redirect_url_to_delayed_hydration_chat(local_cdp, d2_server, tmp_path: Path):
    origin, hits, _ = d2_server
    before_tabs = _live_page_count(local_cdp)
    connector = BossChatConnector(local_cdp, _test_origin=origin, recheck_delay_seconds=0.1)

    hits.clear()
    sender, jobs, items, _ = service(tmp_path / "startchat_redirect", 1, connector)
    _set_job_meta(sender.repository.path, jobs[0], "d2-redirect", f"{origin}/job_startchat_redirect.html")
    _ensure_valid_png_pages(sender.repository.path, items[0]["resume_version_id"])
    sender.approve("batch-d2-redirect", items)
    res = sender.run_batch("batch-d2-redirect")[0]

    assert res["status"] == "sent"
    assert res["error_code"] == ""
    assert [s["status"] for s in res["steps"]] == ["success", "success", "success"]
    assert sum(1 for p in hits if p.startswith("/job_startchat_redirect.html")) == 1
    assert any(p.startswith("/chat.html?jid=d2-redirect") for p in hits)
    assert _live_page_count(local_cdp) == before_tabs


@pytest.mark.slow
def test_e2e_channel1_vue_handle_submit_and_enable_submit_in_background(local_cdp, d2_server):
    origin, _, events = d2_server
    before_tabs = _live_page_count(local_cdp)
    connector = BossChatConnector(local_cdp, _test_origin=origin, recheck_delay_seconds=0.1)

    events.clear()
    connector.perform(
        {
            "job_ref": "d2-delayed",
            "company": "虚构公司",
            "title": "后端工程师",
            "job_url": f"{origin}/job_delayed.html?vue_handle_submit=1",
        },
        "text",
        "您好，Vue handleSubmit 静默发送测试。",
    )
    assert "vue_handle_submit" in events
    assert "enable_submit_was_false" not in events
    assert "dom_button_clicked" not in events
    assert _live_page_count(local_cdp) == before_tabs
