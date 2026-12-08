from __future__ import annotations

import base64
import functools
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from backend.sending.boss_connector import (
    _BODY_TEXT_JS,
    _FIND_IMAGE_BUTTON_JS,
    _FIND_IMAGE_FILE_INPUT_JS,
    _FIND_SEND_BUTTON_JS,
    _FIND_TEXT_INPUT_JS,
    _RECORDS_JS,
    _VUE_MESSAGES_JS,
    _VUE_SILENT_PREPARE_JS,
    _VUE_SILENT_SUBMIT_JS,
    BossChatConnector,
    _image_name_matches,
)
from backend.sending.connector import BeforeActionFailure, SafetyStop
from tests.sending.test_boss_sending import local_cdp  # noqa: F401
from tests.sending.test_stage5b4d3_status_toolbar_and_timing import (
    _VALID_PNG_1X1,
    _ScriptedClient,
    _live_page_count,
    _snap,
)


def _write_png(path: Path, suffix_byte: bytes = b"\x01") -> Path:
    path.write_bytes(_VALID_PNG_1X1 + suffix_byte)
    return path


def test_toolbar_settle_once_per_session_and_timeout_prod_vs_test(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    img1 = _write_png(tmp_path / "resume-p1.png", b"\x01")
    img2 = _write_png(tmp_path / "resume-p2.png", b"\x02")

    # 1. Production mode: 0.8s settle once per session, 6000ms file chooser timeout
    waits: list[float] = []
    sent_images: list[str] = []

    def prod_handler(client: _ScriptedClient, expr: str, args: list[Any]):
        if expr == _BODY_TEXT_JS:
            return "目标科技 AI后端工程师"
        if expr == _FIND_IMAGE_BUTTON_JS:
            return {"found": True, "x": 120, "y": 300, "source": "explicit"}
        if expr == "__choose_file_via_click__":
            chosen_name = Path(args[2][0]).name
            sent_images.append(chosen_name)
            return {"chosen": True}
        if expr == _RECORDS_JS:
            return [
                {"text": "", "own": True, "failed": False, "sending": False, "image": True, "imageName": name}
                for name in sent_images
            ]
        return None

    prod_client = _ScriptedClient(prod_handler)
    prod_conn = BossChatConnector(
        "http://127.0.0.1:9223",
        client_factory=lambda *_a, **_kw: prod_client,
        recheck_delay_seconds=0.0,
        image_recheck_delay_seconds=0.0,
        sleep_fn=waits.append,
    )
    monkeypatch.setattr(prod_conn, "_poll_sleep", lambda _s: None)

    with prod_conn.open_session(_snap()) as session:
        session._client = prod_client
        session._prepared = True
        session._mode = "chat_page"

        assert session._toolbar_settled is False
        session.perform("image", img1)
        assert session._toolbar_settled is True
        session.perform("image", img2)

    chooser_calls = [args for name, args in prod_client.calls if name == "choose_file_via_click"]
    assert len(chooser_calls) == 2
    assert all(call[3] == 6000 for call in chooser_calls)
    # 0.8s toolbar settle happened ONCE (before img1), NOT before img2; 0.1s post-choose wait happened twice
    assert waits.count(0.8) == 1
    assert waits.count(0.1) == 2

    # 2. Test origin mode: 0.05s settle once per session, 3000ms file chooser timeout
    waits.clear()
    sent_images.clear()
    test_client = _ScriptedClient(prod_handler)
    test_conn = BossChatConnector(
        "http://127.0.0.1:9223",
        _test_origin="http://127.0.0.1:19991",
        client_factory=lambda *_a, **_kw: test_client,
        recheck_delay_seconds=0.0,
        image_recheck_delay_seconds=0.0,
        sleep_fn=waits.append,
    )
    monkeypatch.setattr(test_conn, "_poll_sleep", lambda _s: None)

    with test_conn.open_session(_snap(url="http://127.0.0.1:19991/job.html")) as session:
        session._client = test_client
        session._prepared = True
        session._mode = "chat_page"

        session.perform("image", img1)
        session.perform("image", img2)

    test_chooser_calls = [args for name, args in test_client.calls if name == "choose_file_via_click"]
    assert len(test_chooser_calls) == 2
    assert all(call[3] == 3000 for call in test_chooser_calls)
    assert waits.count(0.05) == 1


def test_cold_start_chooser_miss_retries_once_with_safety_and_requery_while_acted_false(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    img = _write_png(tmp_path / "resume-p1.png", b"\x03")
    waits: list[float] = []
    chooser_attempts = 0
    find_btn_calls = 0
    safety_calls = 0
    uploaded = False

    def handler(client: _ScriptedClient, expr: str, args: list[Any]):
        nonlocal chooser_attempts, find_btn_calls, safety_calls, uploaded
        if expr == _BODY_TEXT_JS:
            safety_calls += 1
            return "目标科技 AI后端工程师"
        if expr == _FIND_IMAGE_BUTTON_JS:
            find_btn_calls += 1
            # Return slightly shifted coordinates on re-query after hydration
            return {"found": True, "x": 120 + find_btn_calls * 5, "y": 300, "source": "explicit"}
        if expr == "__choose_file_via_click__":
            chooser_attempts += 1
            if chooser_attempts == 1:
                return {"chosen": False, "reason": "FILE_CHOOSER_NOT_OPENED"}
            uploaded = True
            return {"chosen": True}
        if expr == _RECORDS_JS:
            if uploaded:
                return [{"text": "", "own": True, "failed": False, "sending": False, "image": True, "imageName": "图片"}]
            return []
        return None

    client = _ScriptedClient(handler)
    conn = BossChatConnector(
        "http://127.0.0.1:9223",
        client_factory=lambda *_a, **_kw: client,
        recheck_delay_seconds=0.0,
        image_recheck_delay_seconds=0.0,
        sleep_fn=waits.append,
    )
    monkeypatch.setattr(conn, "_poll_sleep", lambda _s: None)

    with conn.open_session(_snap()) as session:
        session._client = client
        session._prepared = True
        session._mode = "chat_page"

        res = session.perform("image", img)
        assert res == {"preset_greeting_used": False}

    chooser_calls = [args for name, args in client.calls if name == "choose_file_via_click"]
    assert len(chooser_calls) == 2
    # First click used initial button coords (125, 300), retry used re-queried coords (130, 300)
    assert (chooser_calls[0][0], chooser_calls[0][1]) == (125.0, 300.0)
    assert (chooser_calls[1][0], chooser_calls[1][1]) == (130.0, 300.0)
    assert chooser_calls[0][3] == 6000 and chooser_calls[1][3] == 6000
    assert find_btn_calls == 2
    assert safety_calls >= 3
    # Initial 0.8s toolbar settle + 0.8s retry settle
    assert waits.count(0.8) == 2


def test_cold_start_retry_stops_on_safety_and_double_miss_raises_before_action_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    img = _write_png(tmp_path / "resume-p1.png", b"\x04")

    # Case A: Safety captcha appears right after first miss -> SafetyStop(uncertain=False)
    body_checks = 0

    def captcha_handler(client: _ScriptedClient, expr: str, args: list[Any]):
        nonlocal body_checks
        if expr == _BODY_TEXT_JS:
            body_checks += 1
            if body_checks >= 3:
                return "请完成滑块验证码"
            return "目标科技 AI后端工程师"
        if expr == _FIND_IMAGE_BUTTON_JS:
            return {"found": True, "x": 120, "y": 300, "source": "explicit"}
        if expr == "__choose_file_via_click__":
            return {"chosen": False}
        if expr == _RECORDS_JS:
            return []
        return None

    c_cap = _ScriptedClient(captcha_handler)
    conn_cap = BossChatConnector(
        "http://127.0.0.1:9223",
        client_factory=lambda *_a, **_kw: c_cap,
        sleep_fn=lambda _s: None,
    )
    monkeypatch.setattr(conn_cap, "_poll_sleep", lambda _s: None)
    with conn_cap.open_session(_snap()) as session:
        session._client = c_cap
        session._prepared = True
        session._mode = "chat_page"
        with pytest.raises(SafetyStop) as exc_info:
            session.perform("image", img)
        assert str(exc_info.value) == "captcha"
        assert exc_info.value.uncertain is False

    # Case B: Both attempts return chosen=False and no direct file input -> BeforeActionFailure("IMAGE_INPUT_MISSING")
    def double_miss_handler(client: _ScriptedClient, expr: str, args: list[Any]):
        if expr == _BODY_TEXT_JS:
            return "目标科技 AI后端工程师"
        if expr == _FIND_IMAGE_BUTTON_JS:
            return {"found": True, "x": 120, "y": 300, "source": "toolbar_index_3"}
        if expr == "__choose_file_via_click__":
            return {"chosen": False}
        if expr == _FIND_IMAGE_FILE_INPUT_JS:
            return {"found": False}
        if expr == _RECORDS_JS:
            return []
        return None

    c_miss = _ScriptedClient(double_miss_handler)
    conn_miss = BossChatConnector(
        "http://127.0.0.1:9223",
        client_factory=lambda *_a, **_kw: c_miss,
        sleep_fn=lambda _s: None,
    )
    monkeypatch.setattr(conn_miss, "_poll_sleep", lambda _s: None)
    with conn_miss.open_session(_snap()) as session:
        session._client = c_miss
        session._prepared = True
        session._mode = "chat_page"
        with pytest.raises(BeforeActionFailure, match="IMAGE_INPUT_MISSING"):
            session.perform("image", img)
        # Session stays open for clean text fallback
        assert c_miss.closed is False
        assert session._prepared is True
        chooser_calls = [args for name, args in c_miss.calls if name == "choose_file_via_click"]
        assert len(chooser_calls) == 2


def test_generic_image_alt_matching_and_avatar_exclusion_in_records_js(monkeypatch: pytest.MonkeyPatch) -> None:
    # Verify _RECORDS_JS explicitly excludes avatar selectors & containers
    assert '[class*="avatar"]' in _RECORDS_JS
    assert '[alt*="头像"]' in _RECORDS_JS
    assert ".figure" in _RECORDS_JS

    # Generic non-filename imageName values match any uploaded image
    for generic in ("", "图片", "image", "IMAGE", "img", "预览", "缩略图", "photo", "picture"):
        assert _image_name_matches("resume-page-1.png", generic) is True

    # Real filenames are still strictly checked
    assert _image_name_matches("resume-page-1.png", "resume-page-1.png") is True
    assert _image_name_matches("resume-page-1.png", "other-page-2.png") is False

    # Verify _delivery_state behavior with generic alt="图片" vs mismatched filename
    conn = BossChatConnector("http://127.0.0.1:9223")
    c_generic = _ScriptedClient(
        lambda _c, expr, _a: [
            {"text": "", "own": True, "failed": False, "sending": False, "image": True, "imageName": "图片"}
        ]
        if expr == _RECORDS_JS
        else []
    )
    assert conn._delivery_state(c_generic, "resume-p1.png", kind="image", baseline=0) == "delivered"

    c_mismatch = _ScriptedClient(
        lambda _c, expr, _a: [
            {"text": "", "own": True, "failed": False, "sending": False, "image": True, "imageName": "different.png"}
        ]
        if expr == _RECORDS_JS
        else []
    )
    assert conn._delivery_state(c_mismatch, "resume-p1.png", kind="image", baseline=0) == "none"


_JOB_D4_HTML = """<!doctype html><meta charset="utf-8"><title>D4 岗位</title>
<main>
  <h1>目标科技 · AI后端工程师 · d4-job-1</h1>
  <a class="btn-startchat" href="javascript:void(0)">立即沟通</a>
</main>
<script>
document.querySelector('.btn-startchat').onclick = () => {
  location.href = '/chat.html';
};
</script>
"""

_CHAT_D4_AVATAR_GENERIC_ALT_HTML = """<!doctype html><meta charset="utf-8"><title>D4 会话</title>
<style>
  .chat-controls { display: flex; gap: 8px; margin-bottom: 6px; }
  .btn-image { display: inline-flex; width: 28px; height: 24px; border: 1px solid #999; cursor: pointer; }
  #chat-input { width: 320px; height: 48px; display: block; }
</style>
<section class="chat-conversation">
  <header class="position-main"><h2>目标科技 · AI后端工程师</h2></header>
  <div class="chat-record" id="messages">
    <!-- Existing own text message with an avatar img inside .figure: must NOT be counted as uploaded image -->
    <div class="message-item item-self">
      <div class="figure"><img class="avatar" alt="我的头像" src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==" /></div>
      <span class="message-status status-delivery">送达</span>
      <div class="message-content">历史文字消息</div>
    </div>
  </div>
  <div class="chat-editor">
    <div class="chat-controls">
      <button type="button" class="btn-image" title="发送图片">图</button>
    </div>
    <textarea id="chat-input"></textarea>
    <button class="btn-send" type="button">发送</button>
  </div>
</section>
<script>
const messages = document.querySelector('#messages');
const imgBtn = document.querySelector('.btn-image');
let clickCount = 0;

// First click simulates unhydrated toolbar (does nothing); second click opens file chooser and renders generic alt="图片" + avatar!
imgBtn.addEventListener('click', () => {
  clickCount += 1;
  if (clickCount === 1) return;
  const inp = document.createElement('input');
  inp.type = 'file';
  inp.accept = 'image/png,image/jpeg';
  inp.addEventListener('change', e => {
    const f = e.target.files && e.target.files[0];
    if (!f) return;
    const row = document.createElement('div');
    row.className = 'message-item item-self';
    row.innerHTML =
      '<div class="figure"><img class="user-avatar" alt="用户头像" src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==" /></div>' +
      '<span class="message-status status-delivery">送达</span>' +
      '<div class="message-content"><img alt="图片" src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==" /></div>';
    messages.append(row);
  });
  inp.click();
});
</script>
"""


@pytest.mark.slow
def test_e2e_cold_start_retry_excludes_avatar_and_accepts_generic_image_alt(
    local_cdp,
    tmp_path: Path,
) -> None:
    pages = tmp_path / "d4_pages"
    pages.mkdir()
    (pages / "job.html").write_text(_JOB_D4_HTML, encoding="utf-8")
    (pages / "chat.html").write_text(_CHAT_D4_AVATAR_GENERIC_ALT_HTML, encoding="utf-8")
    img = _write_png(tmp_path / "tailored-resume-p1.png", b"\x05")

    class _QuietHandler(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_QuietHandler, directory=str(pages)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    try:
        before_tabs = _live_page_count(local_cdp)
        connector = BossChatConnector(local_cdp, _test_origin=origin, image_recheck_delay_seconds=0.1)
        res = connector.perform(
            _snap(job_ref="d4-job-1", url=f"{origin}/job.html"),
            "image",
            img,
        )
        assert res == {"preset_greeting_used": False}
        assert _live_page_count(local_cdp) == before_tabs
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
