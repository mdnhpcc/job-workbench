from __future__ import annotations

import base64
import functools
import hashlib
import json
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen

import pytest

pytestmark = pytest.mark.slow

from backend.collection.repository import canonical_json, sha256_text
from backend.db import transaction
from backend.monitoring.boss_chat_scanner import BossChatScanner
from backend.sending.boss_connector import BossChatConnector
from tests.sending.test_boss_sending import local_cdp  # noqa: F401
from tests.support.sending_fixtures import service


_JOB_MULTI_HTML = """<!doctype html><meta charset="utf-8"><title>虚构岗位</title>
<main>
  <h1>虚构公司 · 后端工程师 · multi-1</h1>
  <a class="btn-startchat" href="javascript:void(0)">立即沟通</a>
</main>
<script>
document.querySelector('.btn-startchat').onclick = () => {
  location.href = '/chat_multi.html' + location.search;
};
</script>
"""

_CHAT_MULTI_HTML = """<!doctype html><meta charset="utf-8"><title>虚构会话</title>
<main>
  <div class="chat-conversation" id="composer-host">
    <h1>虚构公司 · 后端工程师 · multi-1</h1>
    <section class="chat-record" id="messages"></section>
    <textarea id="chat-input"></textarea>
    <button class="btn-send" type="button">发送</button>
    <input id="image-file" type="file" accept="image/png" />
    <div id="chat-list"><div class="chat-row">虚构公司</div></div>
  </div>
</main>
<script>
const params = new URLSearchParams(location.search);
if (params.get('no_upload') === '1') {
  document.querySelector('#image-file')?.remove();
}
const input = document.querySelector('#chat-input');
const sendBtn = document.querySelector('.btn-send');
const messages = document.querySelector('#messages');
const fileInput = document.querySelector('#image-file');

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

if (params.get('vue_channel') === '1') {
  document.querySelector('#composer-host').__vue__ = {
    sendMessage() {
      const val = input.value;
      if (val) {
        fetch('/event?kind=vue_send').catch(() => {});
        appendRow(val);
      }
    }
  };
}

sendBtn.onclick = () => {
  if (input.value) appendRow(input.value);
};
if (fileInput) {
  fileInput.onchange = e => {
    const f = e.target.files && e.target.files[0];
    if (f) appendRow('', f.name);
  };
}
</script>
"""

_JOB_STARTCHAT_POPUP_HTML = """<!doctype html><meta charset="utf-8"><title>虚构岗位</title>
<main>
  <h1>虚构公司 · 后端工程师 · popup-1</h1>
  <a class="btn-startchat" href="javascript:void(0)">立即沟通</a>
  <div class="dialog-wrap startchat-dialog" style="display:none">
    <h3>首次沟通</h3>
    <textarea class="input-area"></textarea>
    <button class="send-message" type="button">发送</button>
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

_JOB_PRESET_HTML = """<!doctype html><meta charset="utf-8"><title>虚构岗位</title>
<main>
  <h1>虚构公司 · 后端工程师 · preset-1</h1>
  <a class="btn-startchat" href="javascript:void(0)">立即沟通</a>
  <div class="greet-boss-pop" style="display:none">
    <p>将自动发送预设招呼语，确认发送吗？</p>
    <button id="preset-confirm" type="button">确定发送</button>
  </div>
</main>
<script>
const pop = document.querySelector('.greet-boss-pop');
document.querySelector('.btn-startchat').onclick = () => {
  pop.style.display = 'block';
};
document.querySelector('#preset-confirm').onclick = () => {
  fetch('/event?kind=preset_confirm').catch(() => {});
  pop.style.display = 'none';
};
</script>
"""

_CHAT_SCAN_HTML = """<!doctype html><meta charset="utf-8"><title>聊天列表</title>
<ul class="chat-list">
  <li role="listitem" class="chat-item" data-chat-row>
    <a href="/chat.html?friend=1">
      <span class="name">林HR</span>
      <span class="company-name">虚构公司</span>
      <span class="job-title">后端工程师</span>
      <span class="last-msg">您好，方便聊聊吗？</span>
      <span class="unread-count">1</span>
    </a>
  </li>
</ul>
"""


@pytest.fixture
def stage5b4d_server(tmp_path: Path):
    pages = tmp_path / "stage5b4d_pages"
    pages.mkdir()
    (pages / "job_multi.html").write_text(_JOB_MULTI_HTML, encoding="utf-8")
    (pages / "chat_multi.html").write_text(_CHAT_MULTI_HTML, encoding="utf-8")
    (pages / "job_popup.html").write_text(_JOB_STARTCHAT_POPUP_HTML, encoding="utf-8")
    (pages / "job_preset.html").write_text(_JOB_PRESET_HTML, encoding="utf-8")
    (pages / "chat.html").write_text(_CHAT_SCAN_HTML, encoding="utf-8")

    hits: list[str] = []
    events: list[str] = []
    lock = threading.Lock()

    class _TrackingHandler(SimpleHTTPRequestHandler):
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
            if self.path.startswith("/slow_job.html"):
                time.sleep(5.0)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"<html><body>slow</body></html>")
                return
            super().do_GET()

    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_TrackingHandler, directory=str(pages)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", hits, events
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


_VALID_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScL/nwAAAABJRU5ErkJggg=="
)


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


def test_e2e_single_session_multi_step_and_browser_survival(local_cdp, stage5b4d_server, tmp_path: Path):
    origin, hits, events = stage5b4d_server
    before_tabs = _live_page_count(local_cdp)
    assert before_tabs >= 1

    connector = BossChatConnector(local_cdp, _test_origin=origin, recheck_delay_seconds=0.1)
    sender, jobs, items, _ = service(tmp_path / "multi", 1, connector)
    _set_job_meta(sender.repository.path, jobs[0], "multi-1", f"{origin}/job_multi.html")
    _ensure_valid_png_pages(sender.repository.path, items[0]["resume_version_id"])

    sender.approve("batch-e2e-multi", items)
    results = sender.run_batch("batch-e2e-multi")

    assert results[0]["status"] == "sent"
    assert results[0]["error_code"] == ""
    assert [s["status"] for s in results[0]["steps"]] == ["success", "success", "success"]
    # Job detail URL hit EXACTLY ONCE for all 3 steps (image 1 + image 2 + text 3)!
    assert sum(1 for p in hits if p.startswith("/job_multi.html")) == 1
    # Browser survived with identical tab count!
    assert _live_page_count(local_cdp) == before_tabs

    # Verify Channel 1 silent Vue submit works end-to-end
    events.clear()
    connector.perform(
        {"job_ref": "multi-1", "company": "虚构公司", "title": "后端工程师", "job_url": f"{origin}/job_multi.html?vue_channel=1"},
        "text",
        "您好，Vue静默发送测试。",
    )
    assert "vue_send" in events
    assert _live_page_count(local_cdp) == before_tabs

    # Verify BossChatScanner keeps browser alive as well
    scanner = BossChatScanner(local_cdp, _test_origin=origin)
    scanned = scanner.scan()
    assert len(scanned) == 1
    assert scanned[0]["company"] == "虚构公司"
    assert _live_page_count(local_cdp) == before_tabs


def test_e2e_image_unavailable_fallbacks_to_text_in_same_session(local_cdp, stage5b4d_server, tmp_path: Path):
    origin, hits, _ = stage5b4d_server
    connector = BossChatConnector(local_cdp, _test_origin=origin, recheck_delay_seconds=0.1)

    # 1. No upload input on chat page -> IMAGE_FALLBACK_NO_UPLOAD, job detail hit ONCE
    hits.clear()
    sender1, jobs1, items1, _ = service(tmp_path / "no_upload", 1, connector)
    _set_job_meta(sender1.repository.path, jobs1[0], "multi-1", f"{origin}/job_multi.html?no_upload=1")
    _ensure_valid_png_pages(sender1.repository.path, items1[0]["resume_version_id"])
    sender1.approve("batch-e2e-no-upload", items1)
    res1 = sender1.run_batch("batch-e2e-no-upload")[0]
    assert res1["status"] == "sent"
    assert res1["error_code"] == "IMAGE_FALLBACK_NO_UPLOAD"
    assert [(s["kind"], s["status"], s["error_code"]) for s in res1["steps"]] == [
        ("image", "failed", "IMAGE_INPUT_MISSING"),
        ("image", "failed", "IMAGE_INPUT_MISSING"),
        ("text", "success", ""),
    ]
    assert sum(1 for p in hits if p.startswith("/job_multi.html?no_upload=1")) == 1

    # 2. First-contact popup without redirect-url -> IMAGE_FALLBACK_FIRST_CONTACT_POPUP, job detail hit ONCE
    hits.clear()
    sender2, jobs2, items2, _ = service(tmp_path / "popup_fb", 1, connector)
    _set_job_meta(sender2.repository.path, jobs2[0], "popup-1", f"{origin}/job_popup.html")
    _ensure_valid_png_pages(sender2.repository.path, items2[0]["resume_version_id"])
    sender2.approve("batch-e2e-popup-fb", items2)
    res2 = sender2.run_batch("batch-e2e-popup-fb")[0]
    assert res2["status"] == "sent"
    assert res2["error_code"] == "IMAGE_FALLBACK_FIRST_CONTACT_POPUP"
    assert [(s["kind"], s["status"], s["error_code"]) for s in res2["steps"]] == [
        ("image", "failed", "STARTCHAT_REDIRECT_UNAVAILABLE"),
        ("image", "failed", "STARTCHAT_REDIRECT_UNAVAILABLE"),
        ("text", "success", ""),
    ]
    assert sum(1 for p in hits if p.startswith("/job_popup.html")) == 1


def test_e2e_preset_greeting_confirms_once_without_duplicate_send(local_cdp, stage5b4d_server, tmp_path: Path):
    origin, _, events = stage5b4d_server
    connector = BossChatConnector(local_cdp, _test_origin=origin, recheck_delay_seconds=0.1)

    # 1. Text-only preset greeting
    events.clear()
    sender1, jobs1, items1, _ = service(tmp_path / "preset_text", 1, connector)
    items1[0]["send_images"] = False
    _set_job_meta(sender1.repository.path, jobs1[0], "preset-1", f"{origin}/job_preset.html")
    sender1.approve("batch-e2e-preset-text", items1)
    res1 = sender1.run_batch("batch-e2e-preset-text")[0]
    assert res1["status"] == "sent"
    assert res1["error_code"] == "PRESET_GREETING_USED"
    assert events.count("preset_confirm") == 1

    # 2. Image+text preset greeting skips images & never sends duplicate custom text
    events.clear()
    sender2, jobs2, items2, _ = service(tmp_path / "preset_img", 1, connector)
    _set_job_meta(sender2.repository.path, jobs2[0], "preset-1", f"{origin}/job_preset.html")
    _ensure_valid_png_pages(sender2.repository.path, items2[0]["resume_version_id"])
    sender2.approve("batch-e2e-preset-img", items2)
    res2 = sender2.run_batch("batch-e2e-preset-img")[0]
    assert res2["status"] == "sent"
    assert res2["error_code"] == "PRESET_GREETING_WITH_IMAGE_SKIPPED"
    assert [(s["kind"], s["status"], s["error_code"]) for s in res2["steps"]] == [
        ("image", "failed", "PRESET_GREETING_SKIPPED_IMAGE"),
        ("image", "failed", "PRESET_GREETING_SKIPPED_IMAGE"),
        ("text", "success", ""),
    ]
    assert events.count("preset_confirm") == 1


def test_e2e_hard_timeout_aborts_and_releases_execution_lock(local_cdp, stage5b4d_server, tmp_path: Path):
    origin, _, _ = stage5b4d_server
    lock = threading.Lock()
    connector = BossChatConnector(local_cdp, _test_origin=origin, max_session_seconds=1.2)
    sender, jobs, items, _ = service(tmp_path / "timeout_lock", 1, connector)
    sender.execution_lock = lock
    items[0]["send_images"] = False
    _set_job_meta(sender.repository.path, jobs[0], "slow-1", f"{origin}/slow_job.html")
    sender.approve("batch-e2e-timeout", items)

    t0 = time.monotonic()
    res = sender.run_batch("batch-e2e-timeout")[0]
    elapsed = time.monotonic() - t0

    assert res["status"] == "failed"
    assert res["error_code"] == "BOSS_PAGE_TIMEOUT"
    assert elapsed < 8.0
    assert lock.locked() is False
