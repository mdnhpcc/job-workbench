"""Offline pipeline tests for 51job: inline JD zero-migration persistence & resume, title relevance toggle, active last-page narrowing, L0-L3 grading, transient retry without cooldown, and strict read-only isolation."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path

import pytest

from backend.collection.connectors.fixture import SafetySignal
from backend.collection.connectors.job51 import (
    Job51FixtureConnector,
    Job51NativeChromeConnector,
    grade_job51_response,
)
from backend.collection.repository import CollectionRepository
from backend.collection.runner import CollectionRunner, RecoverableCollectionInterruption
from backend.collection.schemas import Card, CreateTaskRequest
from backend.collection.service import CollectionRiskCooldownActive, CollectionService
from backend.db import connect, initialize_database
from backend.preparation.service import METADATA_KEYS, PreparationService
from backend.settings.risk_cooldown import RiskCooldownStore


def _repo(tmp_path: Path) -> CollectionRepository:
    db_path = tmp_path / "db" / "job51.sqlite3"
    initialize_database(db_path)
    return CollectionRepository(db_path)


def _inline_card(job_id: str, **overrides) -> Card:
    data = {
        "stable_job_id": job_id,
        "url": f"https://jobs.51job.com/guangzhou/{job_id}.html",
        "title": f"Python后端工程师 {job_id}",
        "company": f"虚构前程科技{job_id}",
        "city": "广州·天河区",
        "salary": "8千-1.2万",
        "experience": "3-5年",
        "education": "本科",
        "employment_type": "unknown",
        "inline_detail_raw_text": (
            "<p>岗位职责：</p>"
            f"<p>1. 负责编号 {job_id} 后端&amp;接口研发<br/>"
            "2. 维护高可靠 Python&nbsp;3.12 服务与自动化测试</p>"
            "<p>任职要求：</p>"
            "<ul><li>熟悉 Python、FastAPI 与 SQLite</li><li>良好团队协作能力</li></ul>"
            "<div>来自前程无忧</div>"
        ),
        "inline_detail_acquired_at": datetime.now(timezone.utc).isoformat(),
    }
    data.update(overrides)
    return Card.model_validate(data)


def test_job51_fixture_pipeline_title_filter_html_jd_and_zero_chat_bindings(tmp_path: Path) -> None:
    # Part A: explicit filter_irrelevant_titles=True rejects 机械结构工程师 and cross-city card
    repo_on = _repo(tmp_path / "on")
    svc_on = CollectionService(
        repo_on,
        PreparationService(repo_on.path),
        platform_connector_factories={"51job": Job51FixtureConnector},
    )
    t_on = svc_on.create(
        CreateTaskRequest(
            platform="51job",
            search={"cities": ["广州"], "keywords": ["Python 后端工程师"]},
            settings={"filter_irrelevant_titles": True},
        )
    )
    assert t_on["settings"]["filter_irrelevant_titles"] is True
    finished_on = svc_on.run(t_on["id"])
    assert finished_on["status"] == "completed"
    assert finished_on["counts"]["scanned"] == 4
    assert finished_on["counts"]["filtered"] == 2  # 1 irrelevant title + 1 cross-city
    assert finished_on["counts"]["detail_success"] == 2

    with connect(repo_on.path) as cx:
        jobs = {r["stable_job_id"]: dict(r) for r in cx.execute("SELECT * FROM jobs").fetchall()}
        assert set(jobs.keys()) == {"15400001", "15400002"}
        assert all(j["platform"] == "51job" for j in jobs.values())
        assert jobs["15400001"]["normalized_url"] == "https://jobs.51job.com/all/15400001.html"
        assert jobs["15400001"]["city"] == "广州"
        assert cx.execute("SELECT count(*) FROM job_chat_bindings").fetchone()[0] == 0

        # Ensure source_summary_json only stores METADATA_KEYS (never inline_detail_raw_text)
        summary_rows = cx.execute("SELECT source_summary_json FROM job_detail_versions").fetchall()
        for row in summary_rows:
            summary = json.loads(row[0])
            assert set(summary.keys()) == set(METADATA_KEYS)
            assert "inline_detail_raw_text" not in summary

        skipped = {
            r["stable_job_id"]: r["prefilter_reason"]
            for r in cx.execute(
                "SELECT s.stable_job_id, e.prefilter_reason FROM collection_batch_encounters e JOIN staged_jobs s ON s.id=e.staged_job_id WHERE e.queue_status='skipped'"
            ).fetchall()
        }
        assert skipped == {
            "15400003": "irrelevant_title_rejected",
            "15400004": "city_rejected",
        }

    # Results & job_detail preserve newlines, decode entities, and strip watermarks
    results = svc_on.results(t_on["id"])
    assert len(results) == 2
    by_sid = {r["stable_job_id"]: r for r in results}
    assert len(by_sid["15400001"]["payload"]["duties"]) == 2
    assert "后端 API & 数据服务研发" in by_sid["15400001"]["payload"]["duties"][0]
    assert "来自前程无忧" not in by_sid["15400001"]["description"]
    assert "\n" in by_sid["15400001"]["description"]

    detail_view = svc_on.job_detail(by_sid["15400001"]["id"])
    assert "后端 API & 数据服务研发" in detail_view["description"]
    assert "\n" in detail_view["description"]
    assert "来自前程无忧" not in detail_view["description"]

    # Part B: omitted filter_irrelevant_titles defaults to False and retains 机械结构工程师 (3 local jobs promoted)
    repo_off = _repo(tmp_path / "off")
    svc_off = CollectionService(
        repo_off,
        PreparationService(repo_off.path),
        platform_connector_factories={"51job": Job51FixtureConnector},
    )
    t_off = svc_off.create(
        CreateTaskRequest(
            platform="51job",
            search={"cities": ["广州"], "keywords": ["Python后端工程师"]},
        )
    )
    assert t_off["settings"]["filter_irrelevant_titles"] is False
    finished_off = svc_off.run(t_off["id"])
    assert finished_off["status"] == "completed"
    assert finished_off["counts"]["filtered"] == 1  # only cross-city card
    assert finished_off["counts"]["detail_success"] == 3


def test_inline_jd_persists_across_detail_quota_pause_and_new_connector_continue(tmp_path: Path) -> None:
    """Spec #8: Pause after detail quota hit -> brand new connector on continue -> zero detail() calls, zero JD loss."""
    repo = _repo(tmp_path)
    connector_instances: list[object] = []

    class InlinePersistConnector:
        def __init__(self, _fixture_id: str):
            self.actions: list[str] = []
            self.requests: list[str] = []
            self.blocked_requests: list[str] = []
            self.list_state = "not_started"
            self.list_calls = 0
            self.detail_calls = 0
            connector_instances.append(self)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def list_batch(self, batch_number: int, _search: dict) -> list[Card]:
            self.list_calls += 1
            if batch_number > 1:
                self.list_state = "confirmed_end"
                return []
            self.list_state = "confirmed_end"
            return [_inline_card("15410001"), _inline_card("15410002"), _inline_card("15410003")]

        def detail(self, stable_job_id: str):
            self.detail_calls += 1
            raise AssertionError(f"MUST_NOT_CALL_NETWORK_DETAIL:{stable_job_id}")

        def wait(self, _seconds: float, stopped) -> bool:
            return stopped()

    svc = CollectionService(
        repo,
        PreparationService(repo.path),
        platform_connector_factories={"51job": InlinePersistConnector},
    )
    task = svc.create(
        CreateTaskRequest(
            platform="51job",
            search={"cities": ["广州"], "keywords": ["Python"]},
            settings={"max_batches_per_combo": 2, "daily_list_limit": 10, "daily_detail_limit": 1},
        )
    )
    paused = svc.run(task["id"])
    assert paused["status"] == "paused"
    assert paused["stop_reason"] == "DETAIL_QUOTA_REACHED"
    assert paused["counts"]["scanned"] == 3
    assert paused["counts"]["detail_success"] == 1
    assert len(connector_instances) == 1
    assert connector_instances[0].detail_calls == 0

    # Verify remaining 2 encounters are persisted on disk with inline JD
    due_before = repo.due_encounters(task["id"])
    assert len(due_before) == 2
    assert all(enc["card"].get("inline_detail_raw_text") for enc in due_before)

    # Simulate next-day / raised detail quota and continue with a BRAND NEW connector instance
    with connect(repo.path) as cx:
        snap = json.loads(
            cx.execute("SELECT settings_snapshot_json FROM collection_tasks WHERE id=?", (task["id"],)).fetchone()[0]
        )
        snap["daily_detail_limit"] = 10
        cx.execute("UPDATE collection_tasks SET settings_snapshot_json=? WHERE id=?", (json.dumps(snap), task["id"]))
        cx.commit()

    completed = svc.run(task["id"], continued=True)
    assert completed["status"] == "completed"
    assert completed["counts"]["detail_success"] == 3
    assert len(connector_instances) == 2
    # Second connector promoted both queued jobs from disk with ZERO detail() calls!
    assert connector_instances[1].detail_calls == 0

    with connect(repo.path) as cx:
        promoted_ids = {r[0] for r in cx.execute("SELECT stable_job_id FROM jobs").fetchall()}
    assert promoted_ids == {"15410001", "15410002", "15410003"}


def test_job51_l0_to_l3_response_grading_and_active_last_page_narrowing(tmp_path: Path) -> None:
    # 1. L0 normal (including empty totalCount == 0)
    grade, items, total = grade_job51_response(
        {"ok": True, "status": 200, "content_type": "application/json", "url": "https://we.51job.com/api/job/search-pc",
         "text": json.dumps({"status": "1", "resultbody": {"job": {"items": [], "totalCount": 0}}})},
        page_number=1,
    )
    assert (grade, items, total) == ("ok", [], 0)

    # 2. L3 hard safety: non-200 HTTP, HTML captcha/login, or status != "1" with risk/login words -> immediate SafetySignal
    with pytest.raises(SafetySignal, match="captcha"):
        grade_job51_response({"ok": True, "status": 403, "content_type": "text/html", "url": "", "text": "<html>请完成滑动验证</html>"}, page_number=1)
    with pytest.raises(SafetySignal, match="login_required"):
        grade_job51_response({"ok": True, "status": 200, "content_type": "text/html", "url": "https://login.51job.com/login", "text": "<html>请先登录</html>"}, page_number=1)
    with pytest.raises(SafetySignal, match="captcha"):
        grade_job51_response(
            {"ok": True, "status": 200, "content_type": "application/json", "url": "",
             "text": json.dumps({"status": "0", "message": "触发安全验证滑块"})},
            page_number=1,
        )
    with pytest.raises(SafetySignal, match="login_required"):
        grade_job51_response(
            {"ok": True, "status": 200, "content_type": "application/json", "url": "",
             "text": json.dumps({"status": "0", "message": "登录失效，请重新登录"})},
            page_number=1,
        )

    # 3. L2 confirmed degradation: status != "1" without hard risk terms, OR totalCount > 0 && items == [] before last page
    with pytest.raises(SafetySignal, match="rate_limit"):
        grade_job51_response(
            {"ok": True, "status": 200, "content_type": "application/json", "url": "",
             "text": json.dumps({"status": "0", "message": "系统繁忙请稍后再试"})},
            page_number=1,
        )
    with pytest.raises(SafetySignal, match="rate_limit"):
        grade_job51_response(
            {"ok": True, "status": 200, "content_type": "application/json", "url": "",
             "text": json.dumps({"status": "1", "resultbody": {"job": {"items": [], "totalCount": 40}}})},
            page_number=2,
        )

    # 4. L1 structural error: HTTP 200 invalid JSON (non-HTML, non-safety) or missing structure -> ValueError (NO cooldown)
    with pytest.raises(ValueError, match="JOB51_RESPONSE_INVALID_JSON"):
        grade_job51_response({"ok": True, "status": 200, "content_type": "application/json", "url": "", "text": "{broken"}, page_number=1)
    with pytest.raises(ValueError, match="JOB51_RESPONSE_INVALID_STRUCTURE"):
        grade_job51_response({"ok": True, "status": 200, "content_type": "application/json", "url": "", "text": '{"status":"1","resultbody":{}}'}, page_number=1)

    # 5. Transient: None / aborted fetch -> ("transient", [], None)
    assert grade_job51_response(None, page_number=1)[0] == "transient"
    assert grade_job51_response({"ok": False, "aborted": True, "error_name": "AbortError"}, page_number=1)[0] == "transient"


def test_job51_transient_retry_recovery_exhaustion_no_cooldown_and_l3_triggers_cooldown(tmp_path: Path) -> None:
    # Part A: Transient timeout recovers on retry #2 without triggering cooldown
    conn = Job51NativeChromeConnector(
        "http://127.0.0.1:9223",
        _test_origin="http://127.0.0.1:8765",
        warmup_seconds=0.0,
        base_delay_range=(0.0, 0.0),
        cluster_pause_range=(0.0, 0.0),
        transient_retry_delays=(0.0, 0.0),
        max_transient_retries=2,
    )
    conn._host_combo = ("030200", "Python")
    eval_calls = []

    def fake_read_recover(*_args, **_kwargs):
        eval_calls.append(1)
        if len(eval_calls) <= 2:
            return {"ok": False, "aborted": True, "error_name": "AbortError"}
        return {
            "ok": True,
            "status": 200,
            "content_type": "application/json",
            "url": "http://127.0.0.1:8765/api/job/search-pc",
            "text": json.dumps({
                "status": "1",
                "resultbody": {
                    "job": {
                        "totalCount": 1,
                        "items": [{
                            "jobId": "15420001",
                            "jobName": "Python后端工程师",
                            "fullCompanyName": "虚构恢复科技",
                            "provideSalaryString": "1-2万",
                            "jobAreaString": "广州·天河区",
                            "workYearString": "3-5年",
                            "degreeString": "本科",
                            "jobHref": "https://jobs.51job.com/guangzhou/15420001.html",
                            "jobDescribe": "<p>岗位职责：负责Python研发与测试</p>",
                        }],
                    }
                },
            }),
        }

    conn._read_tab = fake_read_recover
    cards = conn.list_batch(1, {"cities": ["广州"], "keywords": ["Python"]})
    assert len(eval_calls) == 3  # 1 initial + 2 retries
    assert len(cards) == 1 and cards[0].stable_job_id == "15420001"
    assert conn.list_state == "confirmed_end"  # totalCount=1 -> last page=1

    # Active last-page narrowing: requesting page 2 makes ZERO fetch calls
    eval_calls.clear()
    cards_p2 = conn.list_batch(2, {"cities": ["广州"], "keywords": ["Python"]})
    assert cards_p2 == [] and eval_calls == [] and conn.list_state == "confirmed_end"

    # Part B: Exhausted transient retries -> RecoverableCollectionInterruption -> task 'interrupted', ZERO cooldown!
    repo = _repo(tmp_path)
    cd_root = tmp_path / "cd"
    cd_root.mkdir(parents=True, exist_ok=True)
    cooldown = RiskCooldownStore(cd_root, default_minutes=15)

    class AlwaysTransientConnector(Job51FixtureConnector):
        def list_batch(self, _batch_number: int, _search: dict) -> list[Card]:
            raise RecoverableCollectionInterruption("job51_fetch_aborted_timeout")

    svc = CollectionService(
        repo,
        PreparationService(repo.path),
        platform_connector_factories={"51job": AlwaysTransientConnector},
        risk_cooldown_store=cooldown,
    )
    t_inter = svc.create(CreateTaskRequest(platform="51job", search={"cities": ["广州"], "keywords": ["Python"]}))
    res_inter = svc.run(t_inter["id"])
    assert res_inter["status"] == "interrupted"
    assert res_inter["stop_reason"] == "job51_fetch_aborted_timeout"
    assert cooldown.status(platform="51job")["active"] is False

    # Part C: L3 SafetySignal triggers ONLY 51job cooldown (BOSS & Liepin unaffected)
    repo.set_status(t_inter["id"], "completed")
    svc_safety = CollectionService(
        repo,
        PreparationService(repo.path),
        platform_connector_factories={"51job": Job51FixtureConnector},
        risk_cooldown_store=cooldown,
    )
    t_safe = svc_safety.create(
        CreateTaskRequest(platform="51job", fixture_id="local-safety", search={"cities": ["广州"], "keywords": ["Python"]})
    )
    res_safe = svc_safety.run(t_safe["id"])
    assert res_safe["status"] == "failed"
    assert res_safe["stop_reason"] == "safety_captcha"
    assert cooldown.status(platform="51job")["active"] is True
    assert cooldown.status(platform="boss")["active"] is False
    assert cooldown.status(platform="liepin")["active"] is False

    with pytest.raises(CollectionRiskCooldownActive):
        svc_safety.create(CreateTaskRequest(platform="51job"))
