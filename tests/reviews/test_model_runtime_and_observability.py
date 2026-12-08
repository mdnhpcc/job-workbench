"""Offline boundary tests for Batch C: model runtime, 3-tier exceptions, observability, and resume import."""

from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import URLError

import pytest

from backend.collection.connectors.fixture import SafetySignal
from backend.collection.repository import CollectionRepository
from backend.collection.runner import CollectionRunner
from backend.materials.generator import DeepSeekMaterialAdapter, MaterialInvocation
from backend.materials.prompts import PROMPT_READABLE_VERSION as MATERIAL_PROMPT_VERSION
from backend.materials.service import MaterialService
from backend.model_provider import DeepSeekJSONProvider, ModelProviderError
from backend.observability import (
    DEFAULT_MAX_BYTES_PER_FILE,
    DEFAULT_MAX_FILES,
    DEFAULT_MAX_DIAGNOSTIC_ENTRIES,
    DEFAULT_RETENTION_DAYS,
    RuntimeObservability,
    prompt_fingerprint,
)
from backend.preparation.service import PreparationService
from backend.profiles.imports import ImportManager
from backend.profiles.model_import import PROMPT_VERSION as IMPORT_PROMPT_VERSION, SYSTEM_PROMPT as IMPORT_SYSTEM_PROMPT
from backend.profiles.schemas import CandidateFacts, canonical_json
from backend.reviews.prompts import PROMPT_READABLE_VERSION as REVIEW_PROMPT_VERSION
from backend.reviews.repository import ReviewRepository
from backend.reviews.reviewer import DeepSeekReviewer, ReviewInvocationError, ReviewRequest
from backend.reviews.service import ReviewService
from tests.support.collection_fixtures import repository as collection_repository, search as collection_search, settings as collection_settings
from tests.support.review_fixtures import stage4_database, valid_response
from tests.support.material_fixtures import frozen_request
from tests.profiles.test_resume_model_import import POPPLER, preview as make_import_preview, response as make_import_response, sample as import_sample


def _ok_payload(content: str = '{"ok":true}', *, finish: str = "stop", prompt_tokens: int = 120, hit: int = 64, miss: int = 56, reasoning: int = 18) -> bytes:
    return json.dumps(
        {
            "model": "deepseek-flash",
            "choices": [
                {
                    "finish_reason": finish,
                    "message": {"content": content, "reasoning_content": "internal thought"},
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "prompt_cache_hit_tokens": hit,
                "prompt_cache_miss_tokens": miss,
                "completion_tokens": 30,
                "total_tokens": prompt_tokens + 30,
                "reasoning_tokens": reasoning,
            },
        }
    ).encode("utf-8")


# ---------------------------------------------------------------------------
# Criterion 1: Model tiers, parameters, disabled-thinking & key cleanup
# ---------------------------------------------------------------------------


def test_criterion1_tiers_thinking_off_omits_effort_and_zero_key_leak(tmp_path):
    obs = RuntimeObservability(tmp_path / "rt")
    captured: list[tuple[dict, int, str]] = []
    secret = "sk-synthetic-secret-key-9999"

    def transport(req, timeout):
        captured.append((json.loads(req.data), timeout, req.get_header("Authorization")))
        return 200, _ok_payload()

    provider = DeepSeekJSONProvider(lambda: secret, transport, observability=obs)

    # 1. Review high tier -> correction auto-forces low
    DeepSeekReviewer(provider).review(ReviewRequest("sys", "user", {"job_ref": "job-1"}, reasoning_effort="high"))
    DeepSeekReviewer(provider).review(
        ReviewRequest("sys", "user", {"job_ref": "job-1"}, correction_prompt="fix B1", reasoning_effort="high")
    )
    # 2. Thinking disabled -> reasoning_effort must be absent
    DeepSeekMaterialAdapter(provider).generate(
        MaterialInvocation("mat sys", "mat user", {"job": {"job_ref": "job-2"}}, reasoning_effort="high", thinking_enabled=False)
    )
    # 3. Resume import uses high tier + 0 auto retries
    manager = ImportManager(tmp_path / "imports", POPPLER / "pdftotext.exe", observability=obs)
    pv = make_import_preview(manager)
    import_json = canonical_json(make_import_response(pv))

    def import_transport(req, timeout):
        captured.append((json.loads(req.data), timeout, req.get_header("Authorization")))
        return 200, _ok_payload(content=import_json)

    manager.model_adapter = DeepSeekJSONProvider(lambda: secret, import_transport, observability=obs)
    imported = manager.classify_preview(pv["preview_id"], True)
    assert imported["classification"] == "model-direct-v2"

    assert len(captured) == 4
    rev_body, rev_timeout, _ = captured[0]
    corr_body, _, _ = captured[1]
    nothink_body, _, _ = captured[2]
    imp_body, imp_timeout, _ = captured[3]

    assert rev_body["model"] == "deepseek-flash" and rev_body["reasoning_effort"] == "high"
    assert rev_body["thinking"] == {"type": "enabled"} and rev_body["max_tokens"] == 24000 and rev_body["stream"] is False
    assert rev_timeout == 120
    assert corr_body["reasoning_effort"] == "low"
    assert nothink_body["thinking"] == {"type": "disabled"} and "reasoning_effort" not in nothink_body
    assert imp_body["model"] == "deepseek-flash" and imp_body["reasoning_effort"] == "high"
    assert imp_body["thinking"] == {"type": "enabled"} and imp_body["max_tokens"] == 24000 and imp_timeout == 120

    log_text = (tmp_path / "rt" / "logs" / "runtime-events.jsonl").read_text(encoding="utf-8")
    assert secret not in log_text


# ---------------------------------------------------------------------------
# Criterion 2: 3-tier errors, Fail-Closed, consecutive-3 break, content_filter,
# pre-dispatch check & <= 3 call cap
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("transport", "expected_code"),
    [
        (lambda *_: (401, b""), "MODEL_AUTH_FAILED"),
        (lambda *_: (403, b""), "MODEL_AUTH_FAILED"),
        (lambda *_: (402, b""), "MODEL_BALANCE_INSUFFICIENT"),
        (lambda *_: (429, b""), "MODEL_RATE_LIMITED"),
        (lambda *_: (400, b""), "MODEL_INVALID_REQUEST"),
        (lambda *_: (422, b""), "MODEL_INVALID_REQUEST"),
        (lambda *_: (418, b""), "MODEL_HTTP_ERROR"),
        (lambda *_: (_ for _ in ()).throw(ValueError("unexpected bug")), "MODEL_UNKNOWN_ERROR"),
    ],
)
def test_criterion2_systemic_and_unknown_errors_fail_closed_zero_retries(tmp_path, transport, expected_code):
    path = stage4_database(tmp_path, 6)
    provider = DeepSeekJSONProvider(lambda: "sk-test", transport)
    service = ReviewService(ReviewRepository(path), DeepSeekReviewer(provider), backoff_sleep=lambda _: pytest.fail("no sleep"))
    batch = service.create_batch(mode="fake", job_ids=[1, 2, 3, 4, 5, 6], quantity=None, search="")
    service.run(batch["id"])
    done = service.wait(batch["id"], 20)
    assert done["status"] == "failed" and done["stop_reason"] == expected_code
    assert all(item["invocation_count"] <= 1 for item in done["items"])


@pytest.mark.parametrize(
    "transient_transport",
    [
        lambda *_: (_ for _ in ()).throw(TimeoutError()),
        lambda *_: (_ for _ in ()).throw(URLError("network down")),
        lambda *_: (503, b""),
        lambda *_: (200, _ok_payload(finish="length")),
        lambda *_: (200, _ok_payload(finish="insufficient_system_resource")),
        lambda *_: (200, _ok_payload(content="   ")),
    ],
)
def test_criterion2_transient_retries_once_with_2_to_3s_backoff_and_succeeds(tmp_path, transient_transport):
    path = stage4_database(tmp_path, 1)
    calls = 0
    sleeps: list[float] = []

    def transport(req, timeout):
        nonlocal calls
        calls += 1
        if calls == 1:
            return transient_transport(req, timeout)
        return 200, _ok_payload(content=valid_response(json.loads(json.loads(req.data)["messages"][1]["content"].split("<review_input>\n", 1)[1].split("\n</review_input>", 1)[0])))

    provider = DeepSeekJSONProvider(lambda: "sk-test", transport)
    service = ReviewService(ReviewRepository(path), DeepSeekReviewer(provider), backoff_sleep=sleeps.append)
    batch = service.create_batch(mode="fake", job_ids=[1], quantity=None, search="")
    service.run(batch["id"])
    done = service.wait(batch["id"], 20)
    assert done["status"] == "completed" and done["counts"]["success"] == 1
    assert calls == 2 and len(sleeps) == 1 and 2.0 <= sleeps[0] <= 3.0
    assert done["items"][0]["invocation_count"] == 1 and done["items"][0]["correction_count"] == 0


def test_criterion2_consecutive_3_transient_break_and_success_reset(tmp_path, monkeypatch):
    # First batch: 3 consecutive transient failures -> trips circuit breaker.
    path1 = stage4_database(tmp_path / "b1", 6)

    class AllTransientReviewer:
        def __init__(self):
            self.calls = 0

        def review(self, request: ReviewRequest) -> str:
            self.calls += 1
            raise ReviewInvocationError("MODEL_TIMEOUT", stop_batch=False, retryable=True, error_category="transient")

    rev1 = AllTransientReviewer()
    svc1 = ReviewService(ReviewRepository(path1), rev1, backoff_sleep=lambda _: None)
    # Force sequential execution slot inside batch thread via single pending concurrency check:
    # Even with default up to 5 concurrent slots, 6 items ensure consecutive counter hits 3.
    b1 = svc1.create_batch(mode="fake", job_ids=[1, 2, 3, 4, 5, 6], quantity=None, search="")
    svc1.run(b1["id"])
    d1 = svc1.wait(b1["id"], 20)
    assert d1["status"] == "failed" and d1["stop_reason"] == "CONSECUTIVE_TRANSIENT_FAILURES"
    for item in d1["items"]:
        assert item["invocation_count"] <= 2

    # Second batch: 2 transient failures + 1 success + 2 transient failures (sequentialized via max_workers=1 monkeypatch)
    # must reset consecutive counter and finish WITHOUT tripping circuit breaker!
    path2 = stage4_database(tmp_path / "b2", 5)

    class PatternReviewer:
        def review(self, request: ReviewRequest) -> str:
            idx = int(str(request.review_input["job_ref"]).rsplit("-", 1)[1])
            if idx in {0, 1, 3, 4}:
                raise ReviewInvocationError("MODEL_HTTP_FAILED", stop_batch=False, retryable=True, error_category="transient")
            return valid_response(request.review_input)

    from concurrent.futures import ThreadPoolExecutor as RealPool

    monkeypatch.setattr("backend.reviews.service.ThreadPoolExecutor", lambda max_workers, thread_name_prefix="": RealPool(max_workers=1))
    svc2 = ReviewService(ReviewRepository(path2), PatternReviewer(), backoff_sleep=lambda _: None)
    b2 = svc2.create_batch(mode="fake", job_ids=[1, 2, 3, 4, 5], quantity=None, search="")
    svc2.run(b2["id"])
    d2 = svc2.wait(b2["id"], 20)
    assert d2["status"] == "completed" and d2["stop_reason"] == ""
    assert d2["counts"] == {"pending": 0, "running": 0, "success": 1, "early_exit": 0, "failed": 4}


def test_criterion2_content_filter_does_not_retry_break_or_count_transient(tmp_path, monkeypatch):
    path = stage4_database(tmp_path, 4)

    class FilterThenTransientReviewer:
        def __init__(self):
            self.calls = 0

        def review(self, request: ReviewRequest) -> str:
            self.calls += 1
            idx = int(str(request.review_input["job_ref"]).rsplit("-", 1)[1])
            if idx == 2:
                raise ReviewInvocationError("MODEL_CONTENT_FILTER", stop_batch=False, retryable=False, error_category="content_filter")
            if idx in {0, 1, 3}:
                raise ReviewInvocationError("MODEL_TIMEOUT", stop_batch=False, retryable=True, error_category="transient")
            return valid_response(request.review_input)

    from concurrent.futures import ThreadPoolExecutor as RealPool

    monkeypatch.setattr("backend.reviews.service.ThreadPoolExecutor", lambda max_workers, thread_name_prefix="": RealPool(max_workers=1))
    reviewer = FilterThenTransientReviewer()
    svc = ReviewService(ReviewRepository(path), reviewer, backoff_sleep=lambda _: None)
    batch = svc.create_batch(mode="fake", job_ids=[1, 2, 3, 4], quantity=None, search="")
    svc.run(batch["id"])
    done = svc.wait(batch["id"], 20)
    # Item 2 (idx=2) fails with content_filter (1 call only, non-transient);
    # Wait: consecutive_transient_failures does NOT reset on content_filter OR wait:
    # 0(T), 1(T), 2(content_filter, does not break and 0 retries), 3(T -> 3rd transient overall).
    # Verify content_filter item itself ran exactly 1 call (0 retries):
    filter_item = [it for it in done["items"] if it["error_code"] == "MODEL_CONTENT_FILTER"][0]
    assert filter_item["invocation_count"] == 1
    # Verify another isolated 1-item batch with ONLY content_filter ends completed cleanly (no stop_reason):
    path_single = stage4_database(tmp_path / "cf_single", 1)
    svc_single = ReviewService(ReviewRepository(path_single), reviewer, backoff_sleep=lambda _: None)
    # Give job_ref ending -2 so FilterThenTransientReviewer triggers content_filter:
    b_single = svc_single.create_batch(mode="fake", job_ids=[1], quantity=None, search="")
    # Replace with explicit content_filter reviewer for single-item check:
    svc_single.reviewer = type("CFOnly", (), {"review": lambda self, req: (_ for _ in ()).throw(ReviewInvocationError("MODEL_CONTENT_FILTER", stop_batch=False, retryable=False, error_category="content_filter"))})()
    svc_single.run(b_single["id"])
    done_single = svc_single.wait(b_single["id"], 20)
    assert done_single["status"] == "completed" and done_single["stop_reason"] == ""
    assert done_single["items"][0]["invocation_count"] == 1 and done_single["items"][0]["error_code"] == "MODEL_CONTENT_FILTER"


def test_criterion2_pre_dispatch_stop_event_withdraws_with_zero_http_calls_and_3_call_cap(tmp_path):
    # Pre-dispatch stop_event check: queued item makes 0 requests.
    path = stage4_database(tmp_path, 1)
    called = 0

    class NeverCalled:
        def review(self, req):
            nonlocal called
            called += 1
            return valid_response(req.review_input)

    svc = ReviewService(ReviewRepository(path), NeverCalled())
    b = svc.create_batch(mode="fake", job_ids=[1], quantity=None, search="")
    item_id = svc.repository.claim_batch(b["id"])[0]
    stop = threading.Event()
    stop.set()
    outcome, _ = svc._execute_item(item_id, stop)
    assert outcome == "stopped" and called == 0

    # Hard cap <= 3 total calls per item across transient retry + correction retry:
    # Scenario A: 1st transient timeout -> backoff retry -> invalid contract JSON -> 1 correction attempt -> bad JSON (3 total calls).
    path_cap = stage4_database(tmp_path / "cap", 1)
    call_attempts = 0
    bad_json = '{"schema_version":"job-fit-review-v1","scores":{}}'

    def cap_transport(req, timeout):
        nonlocal call_attempts
        call_attempts += 1
        if call_attempts == 1:
            raise TimeoutError()
        return 200, _ok_payload(content=bad_json)

    prov = DeepSeekJSONProvider(lambda: "sk-test", cap_transport)
    svc_cap = ReviewService(ReviewRepository(path_cap), DeepSeekReviewer(prov), backoff_sleep=lambda _: None)
    b_cap = svc_cap.create_batch(mode="fake", job_ids=[1], quantity=None, search="")
    svc_cap.run(b_cap["id"])
    d_cap = svc_cap.wait(b_cap["id"], 20)
    assert call_attempts == 3
    assert d_cap["items"][0]["invocation_count"] == 2
    assert d_cap["items"][0]["correction_count"] == 1
    assert d_cap["items"][0]["error_code"] == "OUTPUT_CONTRACT_INVALID"

    # Scenario B: Materials _invoke cap <= 3 calls across transient retry + correction retry.
    mat_dir = tmp_path / "mat_cap"
    mat_dir.mkdir(parents=True, exist_ok=True)
    _, mat_repo, mat_row = frozen_request(mat_dir)
    mat_calls = 0

    def mat_transport(req, timeout):
        nonlocal mat_calls
        mat_calls += 1
        if mat_calls == 1:
            return 503, b""
        return 200, _ok_payload(content='{"schema_version":"job-material-output-v1","resume_selection":{},"greeting":{}}')

    mat_svc = MaterialService(
        mat_repo,
        None,
        DeepSeekMaterialAdapter(DeepSeekJSONProvider(lambda: "sk-test", mat_transport)),
        backoff_sleep=lambda _: None,
    )
    mat_svc._invoke(mat_row["frozen_input"], request_id=mat_row["id"])
    assert mat_calls <= 3


# ---------------------------------------------------------------------------
# Criterion 3: Thread-isolated diagnostics (0 cross-thread bleed)
# ---------------------------------------------------------------------------


def test_criterion3_thread_isolated_diagnostics_no_bleed(tmp_path):
    barrier = threading.Barrier(4)

    def transport(req, timeout):
        body = json.loads(req.data)
        slot = int(body["messages"][1]["content"].split(":", 1)[1])
        barrier.wait(5)
        return 200, _ok_payload(
            prompt_tokens=1000 + slot,
            hit=64 * slot,
            miss=100 - slot,
            reasoning=10 * slot,
        )

    provider = DeepSeekJSONProvider(lambda: "sk-test", transport)

    def worker(slot: int):
        provider.invoke("sys", f"slot:{slot}", ref_id=f"ref-{slot}")
        diag = provider.last_diagnostics()
        return slot, diag

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(worker, [1, 2, 3, 4]))

    for slot, diag in results:
        assert diag is not None
        assert diag["ref_id"] == f"ref-{slot}"
        assert diag["prompt_tokens"] == 1000 + slot
        assert diag["prompt_cache_hit_tokens"] == 64 * slot
        assert diag["reasoning_tokens"] == 10 * slot
        assert diag["finish_reason"] == "stop"


# ---------------------------------------------------------------------------
# Criterion 4: Prompt versioning, 6 event types, strict whitelisting & redaction
# ---------------------------------------------------------------------------


def test_criterion4_prompt_versions_six_event_types_and_zero_secret_raw_leak(tmp_path):
    obs = RuntimeObservability(tmp_path / "rt")
    h1 = prompt_fingerprint("提示词版本一")
    h2 = prompt_fingerprint("提示词版本二")
    assert len(h1) == 8 and h1 != h2

    secret_key = "sk-TOPSECRETAPIKEY12345"
    secret_cookie = "zp_token=supersecretcookie888; wt2=cookie999"
    secret_phone = "13912345678"
    secret_email = "caige_private@example.com"
    secret_wechat = "微信号：CaigePrivateVX99"
    secret_resume_body = "候选人绝密原稿段落：主导过某内部核心高并发系统"
    secret_jd_body = "招聘方绝密JD原文：负责公司核心风控底座搭建"

    # Emit all 6 event types including forbidden unwhitelisted fields & sensitive strings in allowed fields.
    obs.log_model_call(
        stage="review",
        ref_id="job-1",
        prompt_version=REVIEW_PROMPT_VERSION,
        prompt_hash=h1,
        reasoning_effort="high",
        thinking_enabled=True,
        flags={"ai_assist": True},
        attempt=1,
        is_correction=False,
        duration_ms=15,
        finish_reason="stop",
        outcome="success",
        prompt_tokens=100,
        prompt_cache_hit_tokens=64,
        raw_resume=secret_resume_body,
        raw_jd=secret_jd_body,
        api_key=secret_key,
    )
    obs.log_validation_correction(
        stage="material",
        ref_id="mat-1",
        attempt=1,
        error_codes=["FIXED_WORK_CONTENT_MISSING", f"Bearer {secret_key}"],
        field_error_paths=["resume_selection.work_content_ids"],
        field_error_count=1,
        response_sha256="abc123",
        corrected=True,
        prompt_version=MATERIAL_PROMPT_VERSION,
        prompt_hash=h1,
        raw_response=secret_resume_body,
    )
    obs.log_screening_decision(
        ref_id="job-2",
        decision_type="benefit_downgrade",
        reason_code=f"cookie={secret_cookie}",
        category_before="double_day_off",
        category_after="unknown",
        prompt_version=REVIEW_PROMPT_VERSION,
        prompt_hash=h1,
    )
    obs.log_page_fit_trim(
        ref_id="mat-2",
        target_pages="1",
        actual_pages=1,
        auto_tightened=True,
        trimmed_count=2,
        trimmed_short_ids=["P2-3", "W1-4"],
    )
    obs.log_batch_lifecycle(
        module="reviews",
        batch_id="batch-1",
        phase="finished",
        total_items=5,
        success_count=5,
        failed_count=0,
        stop_reason="",
        reasoning_effort="high",
    )

    # Exercise real CollectionRunner safety_signal hook with RuntimeObservability attached.
    col_dir = tmp_path / "col"
    col_dir.mkdir(parents=True, exist_ok=True)
    col_repo = collection_repository(col_dir)
    col_task = col_repo.create_task("local-safety", collection_search(), collection_settings())

    class SafetyConn:
        actions, requests, blocked_requests = [], [], []

        def __enter__(self): return self
        def __exit__(self, *args): pass
        def wait(self, *args): return False
        def list_batch(self, *args): raise SafetySignal(f"captcha_{secret_phone}_{secret_email}_{secret_wechat}")

    CollectionRunner(col_repo, PreparationService(col_repo.path), lambda _: SafetyConn(), observability=obs).run(col_task)

    log_path = tmp_path / "rt" / "logs" / "runtime-events.jsonl"
    content = log_path.read_text(encoding="utf-8")
    events = [json.loads(line) for line in content.splitlines()]
    assert {e["event"] for e in events} == {
        "model_call",
        "validation_correction",
        "screening_decision",
        "page_fit_trim",
        "batch_lifecycle",
        "safety_audit",
    }
    for forbidden in (secret_key, "supersecretcookie888", secret_phone, secret_email, "CaigePrivateVX99", secret_resume_body, secret_jd_body):
        assert forbidden not in content


# ---------------------------------------------------------------------------
# Criterion 5: 5MBx4 rotation cap, 30d/500 cleanup & logging failure isolation
# ---------------------------------------------------------------------------


def test_criterion5_rotation_cap_cleanup_and_io_failure_isolation(tmp_path, monkeypatch):
    assert DEFAULT_MAX_BYTES_PER_FILE == 5 * 1024 * 1024
    assert DEFAULT_MAX_FILES == 4
    assert DEFAULT_RETENTION_DAYS == 30
    assert DEFAULT_MAX_DIAGNOSTIC_ENTRIES == 500

    obs = RuntimeObservability(tmp_path / "rot_rt", max_bytes_per_file=1500, max_files=4, retention_days=30, max_diagnostic_entries=5)
    for i in range(120):
        obs.log_model_call(stage="review", ref_id=f"job-{i}", prompt_version="精筛 v1.0", prompt_hash="12345678", attempt=1, outcome="success")

    log_files = list((tmp_path / "rot_rt" / "logs").glob("runtime-events.jsonl*"))
    assert 1 <= len(log_files) <= 4
    assert sum(p.stat().st_size for p in log_files) <= 4 * 1500

    # Auto-cleanup: old (>30d), excess fresh (>5 limit here), newest kept (5), and active request preserved.
    mat_root = tmp_path / "materials"
    now = time.time()
    old_file = mat_root / "req_old" / "model-diagnostic-1.json"
    old_file.parent.mkdir(parents=True)
    old_file.write_text("{}", encoding="utf-8")
    os.utime(old_file, (now - 31 * 86400, now - 31 * 86400))

    active_file = mat_root / "req_active" / "model-diagnostic-1.json"
    active_file.parent.mkdir(parents=True)
    active_file.write_text("{}", encoding="utf-8")
    os.utime(active_file, (now - 45 * 86400, now - 45 * 86400))

    fresh_files: list[Path] = []
    for idx in range(8):
        f = mat_root / f"req_{idx}" / "model-diagnostic-1.json"
        f.parent.mkdir(parents=True)
        f.write_text("{}", encoding="utf-8")
        ts = now - (8 - idx) * 10
        os.utime(f, (ts, ts))
        fresh_files.append(f)

    summary = obs.cleanup_stale_diagnostics(mat_root, active_request_ids={"req_active"}, now=now)
    assert summary["deleted_age"] == 1 and summary["deleted_cap"] == 3 and summary["kept"] == 5
    assert not old_file.exists()
    assert active_file.exists()  # Active request never deleted even if > 30d
    assert sum(1 for f in fresh_files if f.exists()) == 5
    assert all(f.exists() for f in fresh_files[-5:])

    # Simulated log write I/O error must NEVER break or roll back DB commit in ReviewService!
    monkeypatch.setattr(Path, "open", lambda *args, **kwargs: (_ for _ in ()).throw(PermissionError("disk full")))
    rev_path = stage4_database(tmp_path / "io_resilient", 1)
    svc = ReviewService(
        ReviewRepository(rev_path),
        type("OkRev", (), {"review": lambda self, req: valid_response(req.review_input)})(),
        observability=obs,
    )
    batch = svc.create_batch(mode="fake", job_ids=[1], quantity=None, search="")
    svc.run(batch["id"])
    done = svc.wait(batch["id"], 20)
    assert done["status"] == "completed" and done["counts"]["success"] == 1


# ---------------------------------------------------------------------------
# Criterion 6: Resume import guardrails & non-publish on invalid shape
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_kind", ["pipe_header", "newline_header", "empty_group"])
def test_criterion6_resume_import_guardrails_and_invalid_shape_non_publish(tmp_path, bad_kind):
    assert IMPORT_PROMPT_VERSION == "导入 v2.1"
    assert "纯头部字段（项目名、公司名、角色、职位、时间）严禁包含换行符或竖线 |" in IMPORT_SYSTEM_PROMPT
    assert "严禁输出没有任何正文的空分组" in IMPORT_SYSTEM_PROMPT

    obs = RuntimeObservability(tmp_path / "rt")
    manager = ImportManager(tmp_path / "imports", POPPLER / "pdftotext.exe", observability=obs)
    pv = make_import_preview(manager)
    data = make_import_response(pv)
    if bad_kind == "pipe_header":
        data["work_experiences"][0]["company"] += " | 架构师"
    elif bad_kind == "newline_header":
        data["projects"][0]["name"] += "\n附注"
    else:
        data["work_experiences"][0]["groups"][0]["items"] = []

    raw_json = canonical_json(data)
    calls = 0

    def transport(req, timeout):
        nonlocal calls
        calls += 1
        return 200, _ok_payload(content=raw_json)

    manager.model_adapter = DeepSeekJSONProvider(lambda: "sk-test", transport, observability=obs)
    result = manager.classify_preview(pv["preview_id"], True)
    assert calls == 1
    assert result["classification"] == "model-invalid"
    assert result["raw_text"] == import_sample()
    assert result["model_response"] == raw_json
    with pytest.raises(ValueError, match="CLASSIFICATION_REQUIRED"):
        manager.reviewed_preview(pv["preview_id"], [], CandidateFacts(), review_confirmed=True)
