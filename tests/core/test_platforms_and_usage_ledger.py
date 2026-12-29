from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.collection.repository import SHANGHAI
from backend.db import connect, initialize_database
from backend.observability import RuntimeObservability
from backend.platforms import (
    MANUAL_JOB_ID_PREFIX,
    MANUAL_PLACEHOLDER_COMPANY,
    MANUAL_PLACEHOLDER_TITLE,
    SUPPORTED_PLATFORMS,
    compute_dedup_fingerprint,
    compute_jd_text_fingerprint,
    compute_job_capabilities,
    infer_platform_from_url,
    is_placeholder_company,
    is_placeholder_title,
    is_valid_external_url,
    validate_platform,
)
from backend.usage_ledger import ModelUsageRepository


def test_platform_validation_and_external_url_checks() -> None:
    assert SUPPORTED_PLATFORMS == frozenset({
        "boss",
        "liepin",
        "zhilian",
        "51job",
        "lagou",
        "maimai",
        "manual",
        "other",
    })
    assert MANUAL_JOB_ID_PREFIX == "manual:"

    for platform in SUPPORTED_PLATFORMS:
        assert validate_platform(f"  {platform.upper()} \t") == platform

    for bad in ("", "   ", "linkedin", "indeed", "boss_直聘"):
        with pytest.raises(ValueError, match="UNSUPPORTED_PLATFORM"):
            validate_platform(bad)

    assert is_valid_external_url("https://www.zhipin.com/job_detail/abc.html") is True
    assert is_valid_external_url("  http://example.com/jobs/1  ") is True
    assert is_valid_external_url("HTTPS://www.liepin.com/job/123") is True
    for invalid_url in (None, "", "   ", "javascript:alert(1)", "file:///etc/passwd", "https://", "not-a-url", "ftp://example.com/a"):
        assert is_valid_external_url(invalid_url) is False


@pytest.mark.parametrize(
    ("platform", "url", "stable_job_id", "expected"),
    [
        (
            "boss",
            "https://www.zhipin.com/job_detail/abc.html",
            "abc123",
            {"can_open_source_url": True, "can_send_via_connector": True, "can_monitor_chat": True},
        ),
        (
            " BOSS ",
            "http://www.zhipin.com/job_detail/xyz.html",
            "xyz456",
            {"can_open_source_url": True, "can_send_via_connector": True, "can_monitor_chat": True},
        ),
        (
            "boss",
            "https://www.zhipin.com/job_detail/manual-1.html",
            "manual:999",
            {"can_open_source_url": True, "can_send_via_connector": False, "can_monitor_chat": False},
        ),
        (
            "boss",
            None,
            "abc123",
            {"can_open_source_url": False, "can_send_via_connector": False, "can_monitor_chat": False},
        ),
        (
            "boss",
            "javascript:alert(1)",
            "abc123",
            {"can_open_source_url": False, "can_send_via_connector": False, "can_monitor_chat": False},
        ),
        (
            "liepin",
            "https://www.liepin.com/job/123.shtml",
            "lp-123",
            {"can_open_source_url": True, "can_send_via_connector": False, "can_monitor_chat": False},
        ),
        (
            "zhilian",
            "https://jobs.zhaopin.com/123.htm",
            "zl-123",
            {"can_open_source_url": True, "can_send_via_connector": False, "can_monitor_chat": False},
        ),
        (
            "manual",
            None,
            "manual:abc",
            {"can_open_source_url": False, "can_send_via_connector": False, "can_monitor_chat": False},
        ),
        (
            "other",
            "https://company.example/careers/42",
            "manual:42",
            {"can_open_source_url": True, "can_send_via_connector": False, "can_monitor_chat": False},
        ),
    ],
)
def test_compute_job_capabilities_matrix(platform, url, stable_job_id, expected) -> None:
    assert compute_job_capabilities(
        platform=platform,
        normalized_url=url,
        stable_job_id=stable_job_id,
    ) == expected


def test_compute_dedup_fingerprint_normalization_and_empty_guard() -> None:
    fp1 = compute_dedup_fingerprint("星河科技（深圳）有限公司", "Python 后端工程师 - AI方向", "深圳")
    fp2 = compute_dedup_fingerprint("  星河科技(深圳)有限公司 ", "python后端工程师、AI方向！", " 深圳 ")
    fp3 = compute_dedup_fingerprint("星河科技（深圳）有限公司", "Python 后端工程师", "北京")
    assert fp1 is not None
    assert len(fp1) == 64
    assert fp1 == fp2
    assert fp1 != fp3

    assert compute_dedup_fingerprint("", "", None) is None
    assert compute_dedup_fingerprint("   ", "——·！", "广州") is None
    assert compute_dedup_fingerprint("星河科技", "", None) is not None
    assert compute_dedup_fingerprint(None, "后端开发", None) is not None


def test_manual_placeholders_url_platform_inference_and_jd_fingerprint() -> None:
    assert MANUAL_PLACEHOLDER_TITLE == "待识别岗位"
    assert MANUAL_PLACEHOLDER_COMPANY == "待识别公司"

    assert is_placeholder_title(None) is True
    assert is_placeholder_title("   ") is True
    assert is_placeholder_title("待识别岗位") is True
    assert is_placeholder_title("Python 后端工程师") is False

    assert is_placeholder_company(None) is True
    assert is_placeholder_company("") is True
    assert is_placeholder_company("待识别公司") is True
    assert is_placeholder_company("星河科技") is False

    assert infer_platform_from_url(None) == "manual"
    assert infer_platform_from_url("   ") == "manual"
    assert infer_platform_from_url("https://www.zhipin.com/job_detail/abc.html") == "boss"
    assert infer_platform_from_url("https://m.zhipin.com/job_detail/abc.html") == "boss"
    assert infer_platform_from_url("https://www.liepin.com/job/123.shtml") == "liepin"
    assert infer_platform_from_url("https://jobs.zhaopin.com/123.htm") == "zhilian"
    assert infer_platform_from_url("https://jobs.51job.com/guangzhou/123.html") == "51job"
    assert infer_platform_from_url("https://www.lagou.com/jobs/123.html") == "lagou"
    assert infer_platform_from_url("https://maimai.cn/job/123") == "maimai"
    assert infer_platform_from_url("https://careers.example.com/roles/42") == "other"

    fp_a = compute_jd_text_fingerprint("岗位职责：\n1. 负责 Python API（FastAPI）开发；\n2. 双休！")
    fp_b = compute_jd_text_fingerprint("岗位职责 1负责python api(fastapi)开发 2双休")
    fp_c = compute_jd_text_fingerprint("岗位职责：负责 Java 微服务开发")
    assert len(fp_a) == 64
    assert fp_a == fp_b
    assert fp_a != fp_c


def test_model_usage_repository_accumulates_and_queries_daily_and_summary(tmp_path: Path) -> None:
    db_path = tmp_path / "usage.sqlite3"
    initialize_database(db_path)
    repo = ModelUsageRepository(db_path)

    today = datetime.now(SHANGHAI).replace(hour=10, minute=0, second=0, microsecond=0)
    old_day = today - timedelta(days=10)

    repo.record_model_call(
        {
            "stage": "review",
            "response_model": "deepseek-reasoner",
            "outcome": "success",
            "prompt_tokens": 1000,
            "prompt_cache_hit_tokens": 600,
            "prompt_cache_miss_tokens": 400,
            "completion_tokens": 250,
            "total_tokens": 1250,
            "reasoning_tokens": 120,
        },
        now=today,
    )
    repo.record_model_call(
        {
            "stage": "review",
            "response_model": "deepseek-reasoner",
            "outcome": "error",
            "prompt_tokens": -50,
            "prompt_cache_hit_tokens": True,  # booleans must not be coerced to 1
            "completion_tokens": None,
            "total_tokens": "bad",
            "reasoning_tokens": 30,
        },
        now=today,
    )
    repo.record_model_call(
        {
            "outcome": "success",
            "prompt_tokens": 500,
            "completion_tokens": 100,
            "total_tokens": 600,
        },
        now=old_day,
    )

    all_rows = repo.list_daily()
    assert len(all_rows) == 2
    assert all_rows[0]["usage_date"] == today.date().isoformat()
    assert all_rows[0]["stage"] == "review"
    assert all_rows[0]["model_name"] == "deepseek-reasoner"
    assert all_rows[0]["call_count"] == 2
    assert all_rows[0]["success_count"] == 1
    assert all_rows[0]["failed_count"] == 1
    assert all_rows[0]["prompt_tokens"] == 1000
    assert all_rows[0]["prompt_cache_hit_tokens"] == 600
    assert all_rows[0]["prompt_cache_miss_tokens"] == 400
    assert all_rows[0]["completion_tokens"] == 250
    assert all_rows[0]["total_tokens"] == 1250
    assert all_rows[0]["reasoning_tokens"] == 150

    assert all_rows[1]["usage_date"] == old_day.date().isoformat()
    assert all_rows[1]["stage"] == "unknown"
    assert all_rows[1]["model_name"] == "unknown"

    recent_rows = repo.list_daily(days=7)
    assert len(recent_rows) == 1
    assert recent_rows[0]["usage_date"] == today.date().isoformat()
    assert repo.list_daily(days=0) == []

    summary_all = repo.summary()
    assert summary_all["call_count"] == 3
    assert summary_all["success_count"] == 2
    assert summary_all["failed_count"] == 1
    assert summary_all["total_tokens"] == 1850
    assert summary_all["by_stage"]["review"]["call_count"] == 2
    assert summary_all["by_stage"]["unknown"]["call_count"] == 1
    assert summary_all["by_model"]["deepseek-reasoner"]["reasoning_tokens"] == 150

    summary_7d = repo.summary(days=7)
    assert summary_7d["call_count"] == 2
    assert summary_7d["total_tokens"] == 1250


def test_observability_listeners_deduplicate_isolate_failures_and_fire_without_disk(tmp_path: Path) -> None:
    db_path = tmp_path / "obs.sqlite3"
    initialize_database(db_path)
    usage_repo = ModelUsageRepository(db_path)

    received: list[tuple[str, dict]] = []

    def bad_listener(_event_type: str, _payload: dict) -> None:
        raise RuntimeError("LISTENER_BOOM")

    def mutating_listener(event_type: str, payload: dict) -> None:
        received.append((event_type, dict(payload)))
        payload["stage"] = "mutated"

    # Without runtime_root, JSONL write returns False but listeners MUST still execute.
    obs_no_disk = RuntimeObservability(runtime_root=None)
    obs_no_disk.register_listener(bad_listener)
    obs_no_disk.register_listener(mutating_listener)
    obs_no_disk.register_listener(mutating_listener)  # duplicate registration ignored
    obs_no_disk.register_listener(usage_repo.handle_observability_event)

    assert obs_no_disk.log_model_call(
        stage="materials",
        response_model="deepseek-chat",
        outcome="success",
        prompt_tokens=300,
        completion_tokens=80,
        total_tokens=380,
    ) is False
    # Non-model_call events are forwarded to listeners but ignored by usage_repo.
    assert obs_no_disk.log_safety_audit(module="sending", event_kind="test") is False

    assert len(received) == 2
    assert received[0][0] == "model_call"
    assert received[1][0] == "safety_audit"

    rows = usage_repo.list_daily()
    assert len(rows) == 1
    assert rows[0]["stage"] == "materials"
    assert rows[0]["model_name"] == "deepseek-chat"
    assert rows[0]["total_tokens"] == 380


def test_app_lifespan_mounts_usage_repository_listener_end_to_end(tmp_path: Path, monkeypatch) -> None:
    task_root = tmp_path / "task"
    runtime_root = task_root / "runtime"
    task_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(task_root))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(runtime_root))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "disabled")

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert isinstance(app.state.usage_repository, ModelUsageRepository)
        db_path = app.state.runtime_config.database_path
        written = app.state.observability.log_model_call(
            stage="review",
            response_model="deepseek-chat",
            outcome="success",
            prompt_tokens=420,
            prompt_cache_hit_tokens=200,
            prompt_cache_miss_tokens=220,
            completion_tokens=95,
            total_tokens=515,
            reasoning_tokens=40,
        )
        assert written is True

        summary = app.state.usage_repository.summary()
        assert summary["call_count"] == 1
        assert summary["success_count"] == 1
        assert summary["total_tokens"] == 515
        assert summary["by_stage"]["review"]["prompt_cache_hit_tokens"] == 200

    with connect(db_path) as cx:
        row = cx.execute("SELECT stage, model_name, call_count, total_tokens FROM model_usage_daily").fetchone()
        assert dict(row) == {
            "stage": "review",
            "model_name": "deepseek-chat",
            "call_count": 1,
            "total_tokens": 515,
        }
