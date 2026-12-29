from __future__ import annotations

import hashlib
import json
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.collection.repository import SHANGHAI, canonical_json, sha256_text
from backend.db import initialize_database, transaction
from backend.overview.diagnostics import build_overview_diagnostics
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import candidate_selection_for_facts
from backend.reviews.prompts import OUTPUT_SCHEMA_VERSION
from backend.reviews.repository import ReviewRepository
from backend.settings.workspace_prefs import CompanyBlacklistStore
from tests.support.review_fixtures import add_job, facts, preferences


def _seed_db(runtime_root: Path) -> Path:
    db_path = runtime_root / "db" / "job-workbench.sqlite3"
    initialize_database(db_path)
    profiles = ProfileRepository(db_path)
    fact_payload = facts()
    profiles.publish_fact(fact_payload, candidate_selection_for_facts(fact_payload), {"kind": "manual"}, None)
    profiles.save_preference(preferences(), None)
    return db_path


def _seed_review_item(
    repo: ReviewRepository,
    db_path: Path,
    job_id: int,
    *,
    status: str = "success",
    base_score: int = 84,
    finished_at: str = "2026-12-10T10:00:00+08:00",
    bottom_line_hit: bool = False,
    schedule: str = "double_day_off",
    jd_hard_gaps: list[str] | None = None,
    primary_reason: str = "测试匹配原因",
) -> int:
    created = repo.create_batch(
        mode="fake",
        job_ids=[job_id],
        quantity=None,
        search="",
        auto_generate_greetings=False,
    )
    batch_id = created["id"]
    item_id = repo.claim_batch(batch_id)[0]
    repo.claim_item(item_id)
    if status == "early_exit":
        result = {
            "schema_version": OUTPUT_SCHEMA_VERSION,
            "decision_type": "early_exit",
            "early_exit_type": "non_target_direction",
            "early_exit_reason": "测试早退",
            "base_score": None,
        }
        repo.complete_early_exit(
            item_id,
            result,
            invocation_count=1,
            correction_count=0,
            output_sha256=sha256_text(canonical_json(result)),
        )
    else:
        core = max(0, min(45, base_score // 2))
        transfer = min(25, max(0, base_score - core - 20))
        hard = min(15, max(0, base_score - core - transfer - 5))
        tools = max(0, base_score - core - transfer - hard)
        result = {
            "schema_version": OUTPUT_SCHEMA_VERSION,
            "decision_type": "full",
            "role_summary": "测试职责",
            "scores": {
                "core_responsibility_match": core,
                "transferable_capability": transfer,
                "hard_requirements_match": hard,
                "tools_industry_match": tools,
            },
            "base_score": base_score,
            "primary_reason": primary_reason,
            "bottom_line_checks": [{"id": "bl-1", "status": "hit" if bottom_line_hit else "clear", "basis": "测试"}],
            "bonus_checks": [],
            "benefits": {
                "work_schedule": {"category": schedule, "basis": "工作制测试"},
                "social_insurance_housing_fund": {"category": "full", "basis": "五险一金"},
            },
        }
        repo.complete_success(
            item_id,
            result,
            invocation_count=1,
            correction_count=0,
            output_sha256=sha256_text(canonical_json(result)),
        )
    with transaction(db_path) as cx:
        cx.execute(
            "UPDATE review_items SET finished_at=?, jd_hard_gaps_json=? WHERE id=?",
            (
                finished_at,
                json.dumps(jd_hard_gaps, ensure_ascii=False) if jd_hard_gaps is not None else None,
                item_id,
            ),
        )
    repo.finish_batch(batch_id)
    return item_id


def _set_job_meta(db_path: Path, job_id: int, *, platform: str, company: str | None = None, availability: str = "active") -> None:
    with transaction(db_path) as cx:
        if company is not None:
            cx.execute(
                "UPDATE jobs SET platform=?, company=?, availability=? WHERE id=?",
                (platform, company, availability, job_id),
            )
        else:
            cx.execute(
                "UPDATE jobs SET platform=?, availability=? WHERE id=?",
                (platform, availability, job_id),
            )


def _set_followup_status(db_path: Path, job_id: int, status: str, created_at: str) -> None:
    with transaction(db_path) as cx:
        cx.execute(
            "INSERT INTO job_followup_status_versions(job_id, status, previous_status, source, note, created_at) "
            "VALUES(?, ?, 'pending_contact', 'manual', '', ?)",
            (job_id, status, created_at),
        )


def test_diagnostics_empty_db_is_safe_and_readonly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runtime_root = tmp_path / "empty-rt"
    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(tmp_path))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(runtime_root))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "disabled")
    monkeypatch.delenv("JOB_WORKBENCH_BOSS_CDP_URL", raising=False)

    def _forbid_network(*_args, **_kwargs):
        raise AssertionError("diagnostics must not issue external HTTP requests")

    monkeypatch.setattr(urllib.request, "urlopen", _forbid_network)

    with TestClient(app) as client:
        db_path = app.state.runtime_config.database_path
        before_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()

        res = client.get("/api/overview/diagnostics")
        assert res.status_code == 200
        data = res.json()

        after_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()
        assert after_sha == before_sha

        assert data["filters"] == {
            "min_score": 80,
            "stale_days": 5,
            "gap_scope": "all_screened",
        }
        assert data["funnel"] == {
            "active_jobs": 0,
            "screened_jobs": 0,
            "passed_jobs": 0,
            "early_exit_jobs": 0,
            "contacted_jobs": 0,
            "replied_jobs": 0,
            "interviewable_jobs": 0,
            "offer_jobs": 0,
            "rejected_jobs": 0,
            "awaiting_reply_jobs": 0,
            "stale_awaiting_jobs": 0,
            "threshold": 65,
            "screened_to_passed_rate": 0.0,
            "passed_to_contacted_rate": 0.0,
            "contacted_to_replied_rate": 0.0,
            "replied_to_interviewable_rate": 0.0,
            "contacted_to_interviewable_rate": 0.0,
        }
        assert data["platform_breakdown"] == []
        assert data["high_score_rejections"] == {
            "min_score": 80,
            "stale_days": 5,
            "total_count": 0,
            "rejected_count": 0,
            "stale_no_reply_count": 0,
            "high_score_contacted_total": 0,
            "items": [],
        }
        assert data["hard_gap_diagnostics"] == {
            "scope": "all_screened",
            "sampled_jobs": 0,
            "jobs_with_gaps": 0,
            "unique_gap_count": 0,
            "items": [],
        }


def test_diagnostics_route_validates_query_params(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runtime_root = tmp_path / "val-rt"
    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(tmp_path))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(runtime_root))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "disabled")

    with TestClient(app) as client:
        assert client.get("/api/overview/diagnostics?gap_scope=unknown").status_code == 422
        assert client.get("/api/overview/diagnostics?min_score=101").status_code == 422
        assert client.get("/api/overview/diagnostics?min_score=-1").status_code == 422
        assert client.get("/api/overview/diagnostics?stale_days=0").status_code == 422
        assert client.get("/api/overview/diagnostics?stale_days=91").status_code == 422


def test_diagnostics_multi_platform_funnel_blacklist_latest_review_and_board_status(tmp_path: Path) -> None:
    runtime_root = tmp_path / "funnel-rt"
    db_path = _seed_db(runtime_root)
    repo = ReviewRepository(db_path)
    blacklist = CompanyBlacklistStore(runtime_root)
    blacklist.add_entries(company="黑名单测试公司", reason="测试")

    now_dt = datetime(2026, 12, 20, 12, 0, 0, tzinfo=SHANGHAI)

    # 1: boss, earlier early_exit overridden by later success (interviewing -> board_status interviewable)
    j1 = add_job(db_path, 1)
    _set_job_meta(db_path, j1, platform="boss")
    _seed_review_item(repo, db_path, j1, status="early_exit", finished_at="2026-12-10T09:00:00+08:00")
    _seed_review_item(repo, db_path, j1, status="success", base_score=88, finished_at="2026-12-10T10:00:00+08:00")
    _set_followup_status(db_path, j1, "interviewing", (now_dt - timedelta(days=2)).isoformat())

    # 2: boss, offer -> board_status offer (and counted in interviewable_jobs + offer_jobs)
    j2 = add_job(db_path, 2)
    _set_job_meta(db_path, j2, platform="boss")
    _seed_review_item(repo, db_path, j2, status="success", base_score=85, finished_at="2026-12-10T10:05:00+08:00", jd_hard_gaps=["需要分布式缓存经验"])
    _set_followup_status(db_path, j2, "offer", (now_dt - timedelta(days=1)).isoformat())

    # 3: boss, early_exit latest (after earlier success) -> early_exit only, NOT contacted/replied even if followup existed
    j3 = add_job(db_path, 3)
    _set_job_meta(db_path, j3, platform="boss")
    _seed_review_item(repo, db_path, j3, status="success", base_score=90, finished_at="2026-12-10T09:00:00+08:00")
    _seed_review_item(repo, db_path, j3, status="early_exit", finished_at="2026-12-10T11:00:00+08:00")
    _set_followup_status(db_path, j3, "communicating", (now_dt - timedelta(days=1)).isoformat())

    # 4: liepin, rejected (base_score=82)
    j4 = add_job(db_path, 4)
    _set_job_meta(db_path, j4, platform="liepin")
    _seed_review_item(repo, db_path, j4, status="success", base_score=82, finished_at="2026-12-10T10:10:00+08:00")
    _set_followup_status(db_path, j4, "rejected", (now_dt - timedelta(days=3)).isoformat())

    # 5: custom unknown platform -> normalized to "other", awaiting_reply 6 days (stale)
    j5 = add_job(db_path, 5)
    _set_job_meta(db_path, j5, platform="custom_board")
    _seed_review_item(repo, db_path, j5, status="success", base_score=81, finished_at="2026-12-10T10:20:00+08:00")
    _set_followup_status(db_path, j5, "awaiting_reply", (now_dt - timedelta(days=6)).isoformat())

    # 6: boss, unscreened active job
    j6 = add_job(db_path, 6)
    _set_job_meta(db_path, j6, platform="boss")

    # 7: blacklisted active + screened job -> excluded everywhere
    j7 = add_job(db_path, 7)
    _set_job_meta(db_path, j7, platform="boss", company="虚构黑名单测试公司分支")
    _seed_review_item(repo, db_path, j7, status="success", base_score=95, finished_at="2026-12-10T10:30:00+08:00")
    _set_followup_status(db_path, j7, "rejected", (now_dt - timedelta(days=2)).isoformat())

    result = build_overview_diagnostics(
        db_path=db_path,
        company_blacklist_store=blacklist,
        min_score=80,
        stale_days=5,
        gap_scope="all_screened",
        now=now_dt,
    )

    funnel = result["funnel"]
    assert funnel["active_jobs"] == 6
    assert funnel["screened_jobs"] == 5
    assert funnel["passed_jobs"] == 4
    assert funnel["early_exit_jobs"] == 1
    assert funnel["contacted_jobs"] == 4
    assert funnel["replied_jobs"] == 2
    assert funnel["interviewable_jobs"] == 2
    assert funnel["offer_jobs"] == 1
    assert funnel["rejected_jobs"] == 1
    assert funnel["awaiting_reply_jobs"] == 1
    assert funnel["stale_awaiting_jobs"] == 1
    assert funnel["screened_to_passed_rate"] == round(4 / 5, 4)
    assert funnel["passed_to_contacted_rate"] == 1.0
    assert funnel["contacted_to_replied_rate"] == 0.5
    assert funnel["replied_to_interviewable_rate"] == 1.0
    assert funnel["contacted_to_interviewable_rate"] == 0.5

    platforms = result["platform_breakdown"]
    assert [p["platform"] for p in platforms] == ["boss", "liepin", "other"]
    boss = platforms[0]
    assert boss["active_jobs"] == 4
    assert boss["screened_jobs"] == 3
    assert boss["passed_jobs"] == 2
    assert boss["contacted_jobs"] == 2
    assert boss["replied_jobs"] == 2
    assert boss["interviewable_jobs"] == 2
    assert boss["offer_jobs"] == 1
    assert boss["rejected_jobs"] == 0
    assert boss["pass_rate"] == round(2 / 3, 4)
    assert boss["reply_rate"] == 1.0
    assert boss["interview_rate"] == 1.0

    # Verify high_score_rejections has only j4 and j5 (blacklisted j7 excluded)
    hs = result["high_score_rejections"]
    assert [item["job_id"] for item in hs["items"]] == [j4, j5]
    assert hs["high_score_contacted_total"] == 4

    # Verify gap_scope='passed' maps offer -> board_status 'offer' and interviewing -> 'interviewable'
    passed_gap_db = build_overview_diagnostics(
        db_path=db_path,
        company_blacklist_store=blacklist,
        min_score=80,
        stale_days=5,
        gap_scope="passed",
        now=now_dt,
    )
    assert passed_gap_db["hard_gap_diagnostics"]["sampled_jobs"] == 4
    offer_gap_jobs = passed_gap_db["hard_gap_diagnostics"]["items"][0]["jobs"]
    assert offer_gap_jobs[0]["job_id"] == j2
    assert offer_gap_jobs[0]["board_status"] == "offer"


def test_diagnostics_base_score_not_final_score_and_stale_boundaries(tmp_path: Path) -> None:
    runtime_root = tmp_path / "boundary-rt"
    db_path = _seed_db(runtime_root)
    repo = ReviewRepository(db_path)
    now_dt = datetime(2026, 12, 20, 12, 0, 0, tzinfo=SHANGHAI)

    # Set bonus_preference_points so we can lift final_score above 80 while base_score stays 78
    policy = repo.current_policy()
    repo.save_policy(
        policy["id"],
        {
            "threshold": 65,
            "single_day_off_adjustment": -20,
            "double_day_off_adjustment": 8,
            "alternate_weekends_adjustment": 0,
            "full_insurance_housing_fund_adjustment": 0,
            "bonus_preference_points": 2,
            "bonus_preference_cap": 10,
        },
    )

    # j1: base_score=78, final_score=86 (rejected) -> excluded at min_score=80, included at min_score=75
    j1 = add_job(db_path, 1)
    _seed_review_item(repo, db_path, j1, status="success", base_score=78, schedule="double_day_off")
    _set_followup_status(db_path, j1, "rejected", (now_dt - timedelta(days=1)).isoformat())

    # j2: base_score=84, awaiting_reply 4 days ago -> NOT stale at stale_days=5
    j2 = add_job(db_path, 2)
    _seed_review_item(repo, db_path, j2, status="success", base_score=84, schedule="double_day_off")
    _set_followup_status(db_path, j2, "awaiting_reply", (now_dt - timedelta(days=4)).isoformat())

    # j3: base_score=82, awaiting_reply 5 days ago -> STALE at stale_days=5
    j3 = add_job(db_path, 3)
    _seed_review_item(repo, db_path, j3, status="success", base_score=82, schedule="double_day_off")
    _set_followup_status(db_path, j3, "awaiting_reply", (now_dt - timedelta(days=5)).isoformat())

    # j4: base_score=86, awaiting_reply with invalid timestamp -> days_waiting=None, NOT stale
    j4 = add_job(db_path, 4)
    _seed_review_item(repo, db_path, j4, status="success", base_score=86, schedule="double_day_off")
    _set_followup_status(db_path, j4, "awaiting_reply", "not-a-valid-timestamp")

    # j5: base_score=90, awaiting_reply with trailing Z timestamp 7 days ago -> STALE
    j5 = add_job(db_path, 5)
    _seed_review_item(repo, db_path, j5, status="success", base_score=90, schedule="double_day_off", bottom_line_hit=True)
    utc_7d = (now_dt - timedelta(days=7)).astimezone(SHANGHAI).replace(microsecond=0)
    z_str = (utc_7d - timedelta(hours=8)).replace(tzinfo=None).isoformat() + "Z"
    _set_followup_status(db_path, j5, "awaiting_reply", z_str)

    # j6: base_score=85, rejected with missing timestamp -> still rejected, days_waiting=None
    j6 = add_job(db_path, 6)
    _seed_review_item(repo, db_path, j6, status="success", base_score=85, schedule="double_day_off")
    _set_followup_status(db_path, j6, "rejected", "")

    res_80 = build_overview_diagnostics(db_path=db_path, min_score=80, stale_days=5, now=now_dt)
    hs_80 = res_80["high_score_rejections"]
    assert hs_80["total_count"] == 3
    assert hs_80["rejected_count"] == 1
    assert hs_80["stale_no_reply_count"] == 2
    assert hs_80["high_score_contacted_total"] == 5
    by_id = {item["job_id"]: item for item in hs_80["items"]}
    assert set(by_id.keys()) == {j3, j5, j6}
    assert by_id[j3]["diagnosis_kind"] == "stale_no_reply"
    assert by_id[j3]["days_waiting"] == 5
    assert by_id[j5]["diagnosis_kind"] == "stale_no_reply"
    assert by_id[j5]["days_waiting"] == 7
    assert by_id[j5]["bottom_line_triggered"] is True
    assert by_id[j6]["diagnosis_kind"] == "rejected"
    assert by_id[j6]["days_waiting"] is None

    res_75 = build_overview_diagnostics(db_path=db_path, min_score=75, stale_days=5, now=now_dt)
    hs_75 = res_75["high_score_rejections"]
    by_id_75 = {item["job_id"]: item for item in hs_75["items"]}
    assert j1 in by_id_75
    assert by_id_75[j1]["base_score"] == 78
    assert by_id_75[j1]["final_score"] == 86
    assert by_id_75[j1]["total_adjustment"] == 8
    assert by_id_75[j1]["diagnosis_kind"] == "rejected"

    with pytest.raises(ValueError, match="INVALID_GAP_SCOPE"):
        build_overview_diagnostics(db_path=db_path, gap_scope="bad_scope", now=now_dt)


def test_diagnostics_hard_gap_normalization_dedup_scopes_and_top20_cap(tmp_path: Path) -> None:
    runtime_root = tmp_path / "gap-rt"
    db_path = _seed_db(runtime_root)
    repo = ReviewRepository(db_path)
    now_dt = datetime(2026, 12, 20, 12, 0, 0, tzinfo=SHANGHAI)

    # j1: high-score rejected, two equivalent K8s gaps (must count ONCE for j1) + Python/Go gap
    j1 = add_job(db_path, 1)
    _seed_review_item(
        repo,
        db_path,
        j1,
        status="success",
        base_score=88,
        jd_hard_gaps=["1. 熟悉 Kubernetes（K8s）容器编排。", "- 熟悉 kubernetes(k8s) 容器编排", "Go语言"],
    )
    _set_followup_status(db_path, j1, "rejected", (now_dt - timedelta(days=2)).isoformat())

    # j2: passed, awaiting_reply 6 days (stale), equivalent K8s gap
    j2 = add_job(db_path, 2)
    _seed_review_item(
        repo,
        db_path,
        j2,
        status="success",
        base_score=82,
        jd_hard_gaps=["• 熟悉 kubernetes(k8s) 容器编排；", "   ", "---"],
    )
    _set_followup_status(db_path, j2, "awaiting_reply", (now_dt - timedelta(days=6)).isoformat())

    # j3: NOT eligible (base_score=55 < 65), has 22 unique gaps to test top-20 cap vs unique_gap_count
    j3 = add_job(db_path, 3)
    extra_gaps = [f"独特缺口项{i:02d}" for i in range(1, 23)]
    _seed_review_item(
        repo,
        db_path,
        j3,
        status="success",
        base_score=55,
        jd_hard_gaps=extra_gaps,
    )

    all_res = build_overview_diagnostics(db_path=db_path, min_score=80, stale_days=5, gap_scope="all_screened", now=now_dt)
    all_gaps = all_res["hard_gap_diagnostics"]
    assert all_gaps["scope"] == "all_screened"
    assert all_gaps["sampled_jobs"] == 3
    assert all_gaps["jobs_with_gaps"] == 3
    assert all_gaps["unique_gap_count"] == 24
    assert len(all_gaps["items"]) == 20

    top = all_gaps["items"][0]
    assert top["job_count"] == 2
    assert top["share"] == round(2 / 3, 4)
    assert top["rejected_or_stale_count"] == 2
    assert top["label"] == "熟悉 kubernetes(k8s) 容器编排"
    assert top["aliases"] == ["熟悉 Kubernetes(K8s)容器编排"]
    assert [j["job_id"] for j in top["jobs"]] == [j1, j2]
    assert [j["diagnosis_kind"] for j in top["jobs"]] == ["rejected", "stale_no_reply"]

    passed_res = build_overview_diagnostics(db_path=db_path, min_score=80, stale_days=5, gap_scope="passed", now=now_dt)
    passed_gaps = passed_res["hard_gap_diagnostics"]
    assert passed_gaps["sampled_jobs"] == 2
    assert passed_gaps["unique_gap_count"] == 2
    assert [item["job_count"] for item in passed_gaps["items"]] == [2, 1]

    hs_res = build_overview_diagnostics(db_path=db_path, min_score=80, stale_days=5, gap_scope="high_score_rejected", now=now_dt)
    hs_gaps = hs_res["hard_gap_diagnostics"]
    assert hs_gaps["sampled_jobs"] == 2
    assert hs_gaps["unique_gap_count"] == 2
