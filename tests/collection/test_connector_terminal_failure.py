"""TEST ONLY: real native IPC/client and repository with a synthetic Node peer.

No browser, network, saved collection, private runtime or protected test imports.
Only the external child process is replaced; runner and persistence are real.
"""
from datetime import datetime
import json
import time
import threading

import pytest

from backend.collection.connectors import native_cdp
from backend.collection.connectors.boss import DETAIL_EXTRACT_SCRIPT, SAFETY_SCRIPT
from backend.collection.connectors.fixture import SafetySignal
from backend.collection.repository import QuotaExceeded
from backend.collection.runner import CollectionRunner
from backend.db import connect
from backend.preparation.service import PreparationService
from tests.support.collection_fixtures import card, repository, search, settings, valid_detail


@pytest.fixture
def native_peer(tmp_path, monkeypatch):
    real_popen = native_cdp.subprocess.Popen
    peers = []

    def make(mode="terminal", cleanup_ok=True, stopped=None, request_events=False):
        index = len(peers)
        log = tmp_path / f"ipc-{index}.jsonl"
        script = tmp_path / f"peer-{index}.mjs"
        config = {"mode": mode, "cleanup_ok": cleanup_ok, "log": str(log), "safety": SAFETY_SCRIPT, "detail": DETAIL_EXTRACT_SCRIPT, "valid": {"raw_text": valid_detail(), "acquired_at": "TEST ONLY"}, "request_events": request_events}
        script.write_text("import readline from 'node:readline';\nimport fs from 'node:fs';\nconst cfg=" + json.dumps(config, ensure_ascii=False) + ";\n" + r'''
let reads=0, details=0;
const phase=process.argv[2];
function events(event, first, end) {
 let message='';
 for(let i=first; i<end; i++) {
   message += JSON.stringify({event,url:`http://127.0.0.1:9222/synthetic/${phase}/${event}/${i}`})+'\n';
 }
 process.stdout.write(message);
}
const lines=readline.createInterface({input:process.stdin});
lines.on('line', line=>{
 const v=JSON.parse(line); fs.appendFileSync(cfg.log, JSON.stringify({op:v.op})+'\n');
 const send=x=>process.stdout.write(JSON.stringify({id:v.id,...x})+'\n');
 if(v.op==='init') {
   if(cfg.request_events) {
     events('request',0,2004);
     events('blocked',0,2003);
   }
   return send({result:true});
 }
 if(v.op==='close') {
   if(cfg.request_events) {
     events('request',2004,2005);
     events('blocked',2003,2004);
   }
   send({result:{owned_closed:cfg.cleanup_ok,transport_closed:cfg.cleanup_ok,state:'not_created',target_id:null}});
   lines.close(); process.stdin.destroy(); return;
 }
 if(v.op==='navigate') {
   if(cfg.mode==='cancel') { setTimeout(()=>send({result:true}),300); return; }
   return send({result:true});
 }
 if(v.op==='evaluate') {
   const s=v.params.script;
   if(s===cfg.safety) return send({result:cfg.mode==='safety_value'?'captcha':null});
   reads++;
   if(cfg.mode==='context_once' && reads===1 || cfg.mode==='context_twice') return send({error:'CONTEXT_DESTROYED'});
   if(cfg.mode==='safety') return send({error:'SAFETY:captcha'});
   if(cfg.mode==='unknown') return send({error:'TEST ONLY secret https://example.test/token?key=private'});
   if(cfg.mode==='terminal') return send({error:'TARGET_CLOSED'});
   if(cfg.mode==='oversize') return process.stdout.write('x'.repeat(2*1024*1024+1)+'\n');
   if(s===cfg.detail) {
     details++;
     return send({result:cfg.mode==='ordinary' && details===1 ? {raw_text:cfg.valid.raw_text} : cfg.valid});
   }
   return send({result:'TEST ONLY success'});
 }
 send({error:'IPC_PROTOCOL_ERROR'});
});
''', encoding="utf-8")

        phase = "list"

        def child(args, **kwargs):
            nonlocal phase
            process = real_popen([args[0], str(script), phase], **kwargs)
            phase = "detail"
            return process

        monkeypatch.setattr(native_cdp.subprocess, "Popen", child)
        monkeypatch.setattr(native_cdp.NativeChromeConnector, "_throttle", lambda *args, **kwargs: None)
        monkeypatch.setattr(native_cdp.NativeChromeConnector, "_pause", lambda *args, **kwargs: None)
        connector = native_cdp.NativeChromeConnector("http://127.0.0.1:9222", stopped=stopped)
        peers.append(connector)
        return connector, log

    yield make
    for peer in peers:
        if not peer._closed:
            peer.__exit__()


def _ops(log):
    return [json.loads(line)["op"] for line in log.read_text().splitlines()]


def _queued(tmp_path, **limits):
    repo = repository(tmp_path)
    task = repo.create_task("local-basic", search(), settings(max_batches_per_combo=1, **limits))
    batch = repo.reserve_batch(task, "广州:Python:1:attempt-1", 60)
    for identifier in ("test-a", "test-b", "test-c"):
        repo.stage_card(batch, card(identifier), search())
    repo.finish_batch(batch)
    repo.set_status(task, "paused", "TEST ONLY queued fixture")
    return repo, task


def _attempts(repo):
    with connect(repo.path) as cx:
        return [dict(row) for row in cx.execute("SELECT * FROM collection_detail_attempts ORDER BY id")]


@pytest.mark.parametrize("cleanup_ok", [True, False])
def test_terminal_failure_keeps_first_safe_error_and_stops_all_later_reservations(tmp_path, native_peer, cleanup_ok):
    repo, task = _queued(tmp_path)
    peer, log = native_peer(cleanup_ok=cleanup_ok)
    result = CollectionRunner(repo, PreparationService(repo.path), lambda _: peer).run(task, continued=True)
    rows = _attempts(repo)
    assert result["status"] == "failed" and len(rows) == 1
    assert rows[0]["status"] == "failed" and rows[0]["error"] == result["stop_reason"] == str(peer.terminal_error)
    error = peer.terminal_error
    assert error.code == "TARGET_CLOSED" and error.operation == "evaluate"
    assert datetime.fromisoformat(error.occurred_at).tzinfo is not None
    assert _ops(log) == ["init", "init", "evaluate", "navigate", "evaluate", "evaluate", "close", "close"]
    assert len(repo.due_encounters(task)) == 2
    with connect(repo.path) as cx:
        assert cx.execute("SELECT count(*) FROM collection_batches").fetchone()[0] == 1
    assert error.occurred_at in rows[0]["error"]
    if not cleanup_ok:
        assert peer.cleanup_error == "CDP_CLEANUP_UNCONFIRMED"
        assert "CDP_CLEANUP_UNCONFIRMED" in error.__notes__
    # A repeat close neither navigates nor replaces the original terminal cause.
    peer.__exit__(type(error), error, None)
    assert peer.terminal_error is error and _ops(log).count("close") == 2
    with pytest.raises(native_cdp.ConnectorTerminalError) as again:
        peer._rpc("navigate", {"url": "TEST ONLY"}, time.monotonic() + 1)
    assert again.value is error and _ops(log).count("close") == 2


def test_ordinary_detail_parse_failure_continues_to_next_success(tmp_path, native_peer):
    repo, task = _queued(tmp_path)
    peer, log = native_peer("ordinary")
    result = CollectionRunner(repo, PreparationService(repo.path), lambda _: peer).run(task, continued=True)
    assert result["status"] == "completed" and result["stop_reason"] == "batch_limit_end_unknown"
    assert [row["status"] for row in _attempts(repo)] == ["failed", "promoted", "promoted"]
    assert _attempts(repo)[0]["error"] == "ValidationError"
    assert len(repo.results(task)) == 2 and peer.terminal_error is None
    assert _ops(log).count("navigate") == 3


def test_saturated_request_samples_preserve_each_peer_window_in_task_cursor(tmp_path, native_peer):
    repo, task = _queued(tmp_path)
    peer, log = native_peer("success", request_events=True)
    assert "request_count" not in repo.task(task)["cursor"]

    result = CollectionRunner(repo, PreparationService(repo.path), lambda _: peer).run(task, continued=True)
    assert result["status"] == "completed"
    assert [row["status"] for row in _attempts(repo)] == ["promoted"] * 3
    assert _ops(log).count("navigate") == 3
    assert _ops(log).count("close") == 2
    cursor = repo.task(task)["cursor"]
    assert result["cursor"] == cursor
    for event, key, count_key, total in (
        ("request", "requests", "request_count", 2005),
        ("blocked", "blocked_requests", "blocked_request_count", 2004),
    ):
        expected = [
            f"http://127.0.0.1:9222/synthetic/{phase}/{event}/{i}"
            for phase in ("list", "detail")
            for i in range(total - 2000, total)
        ]
        assert cursor[key] == getattr(peer, key) == expected
        assert cursor[count_key] == getattr(peer, count_key) == 2 * total
    peer.__exit__()
    assert peer.requests == cursor["requests"] and peer.request_count == cursor["request_count"]
    assert peer.blocked_requests == cursor["blocked_requests"]
    assert peer.blocked_request_count == cursor["blocked_request_count"]


def test_oversize_ipc_after_saturation_preserves_first_error(tmp_path, native_peer):
    repo, task = _queued(tmp_path)
    peer, log = native_peer("oversize", request_events=True)
    result = CollectionRunner(repo, PreparationService(repo.path), lambda _: peer).run(task, continued=True)

    error = peer.terminal_error
    assert result["status"] == "failed" and result["stop_reason"] == str(error)
    assert error.code == "IPC_MESSAGE_SIZE" and error.operation == "evaluate"
    assert "CDP_CLEANUP_UNCONFIRMED" in error.__notes__
    assert [row["error"] for row in _attempts(repo)] == [str(error)]
    assert len(repo.due_encounters(task)) == 2 and _ops(log).count("navigate") == 1
    assert result["cursor"]["request_count"] == 2005 + 2004
    assert result["cursor"]["blocked_request_count"] == 2004 + 2003


def test_unknown_ipc_error_is_redacted_without_raw_params_or_body(native_peer):
    peer, log = native_peer("unknown", cleanup_ok=False)
    with pytest.raises(native_cdp.ConnectorTerminalError) as caught:
        with peer:
            peer._read("TEST ONLY private script token", time.monotonic() + 1)
    assert caught.value.code == "IPC_PROTOCOL_ERROR"
    safe = str(caught.value) + repr(getattr(caught.value, "__notes__", [])) + repr(peer.actions)
    assert all(value not in safe for value in ("secret", "https://", "private", "token", "key="))
    assert _ops(log) == ["init", "evaluate", "close"]


@pytest.mark.parametrize("mode,count", [("context_once", 2), ("context_twice", 2)])
def test_context_destroyed_has_only_one_read_retry_with_original_deadline(native_peer, mode, count):
    peer, log = native_peer(mode)
    with peer:
        deadline = time.monotonic() + 1
        if mode == "context_once":
            assert peer._read("TEST ONLY", deadline) == "TEST ONLY success"
        else:
            with pytest.raises(native_cdp.ContextDestroyed):
                peer._read("TEST ONLY", deadline)
        assert time.monotonic() < deadline and peer.terminal_error is None and not peer._closed
    assert _ops(log).count("evaluate") == count


@pytest.mark.parametrize("mode", ["safety", "safety_value"])
def test_safety_stop_has_priority_over_cleanup_failure(tmp_path, native_peer, mode):
    repo, task = _queued(tmp_path)
    peer, log = native_peer(mode, cleanup_ok=False)
    result = CollectionRunner(repo, PreparationService(repo.path), lambda _: peer).run(task, continued=True)
    assert result["status"] == "failed" and result["stop_reason"] == "safety_captcha"
    assert [row["status"] for row in _attempts(repo)] == ["reserved"]
    assert peer.terminal_error is None and len(repo.due_encounters(task)) == 3
    assert _ops(log).count("navigate") <= 1


@pytest.mark.parametrize("status,reason", [("paused", "user_pause"), ("failed", "user_stop"), ("interrupted", "process_restarted")])
def test_user_status_is_preserved_when_native_stop_closes_connector(tmp_path, native_peer, status, reason):
    repo, task = _queued(tmp_path)
    peer, log = native_peer("cancel")
    changed = threading.Event()
    def user_action():
        end = time.monotonic() + 5
        while time.monotonic() < end:
            if log.exists() and "navigate" in log.read_text():
                repo.set_status_if_running(task, status, reason)
                changed.set()
                return
            time.sleep(.005)
    actor = threading.Thread(target=user_action)
    actor.start()
    try:
        result = CollectionRunner(repo, PreparationService(repo.path), lambda _: peer).run(task, continued=True)
    finally:
        actor.join(timeout=6)
    assert changed.is_set() and not actor.is_alive()
    assert result["status"] == status and result["stop_reason"] == reason
    assert len(_attempts(repo)) == 1 and _ops(log).count("navigate") == 1


def test_detail_quota_still_pauses_without_navigation_or_quota_refund(tmp_path, native_peer):
    repo, task = _queued(tmp_path, daily_detail_limit=0)
    peer, log = native_peer("ordinary")
    result = CollectionRunner(repo, PreparationService(repo.path), lambda _: peer).run(task, continued=True)
    assert result["status"] == "paused" and result["stop_reason"] == "DETAIL_QUOTA_REACHED"
    assert not _attempts(repo) and _ops(log) == ["init", "close"]
    with pytest.raises(QuotaExceeded, match="LIST_QUOTA_REACHED"):
        repo.reserve_batch(task, "TEST ONLY new batch", 1)


def test_base_exception_is_not_swallowed(native_peer):
    peer, log = native_peer("ordinary")
    with pytest.raises(KeyboardInterrupt):
        with peer:
            raise KeyboardInterrupt("TEST ONLY interruption")
    assert peer._closed and peer.terminal_error is None and _ops(log) == ["init", "close"]
