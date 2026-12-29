"""Card 2 Domains 2, 3, and 6 offline boundary tests: manual ingest, send guard, pure mode, monitoring, reviews backfill/correction, and diagnostics."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.collection.identity import normalize_job_url
from backend.collection.manual_ingest import (
    ManualIngestConflict,
    ManualIngestValidationError,
    ingest_manual_job,
)
from backend.collection.repository import SHANGHAI, canonical_json
from backend.collection.schemas import ManualJobIngestRequest
from backend.db import connect, initialize_database, transaction
from backend.materials.interview_records import create_interview_record, list_interview_records
from backend.monitoring.service import (
    _load_historical_contacted_jobs,
    _load_monitor_candidates,
    classify_and_match_replies,
)
from backend.overview.diagnostics import build_overview_diagnostics
from backend.overview.service import build_overview_summary
from backend.reviews.repository import ReviewRepository
from backend.reviews.reviewer import ReviewRequest
from backend.reviews.service import ReviewService
from backend.sending.repository import SendRepository
from backend.settings.workspace_prefs import CompanyBlacklistStore, WorkspaceModeStore
from tests.support.review_fixtures import add_job, stage4_database, valid_response
from tests.support.sending_fixtures import service as sending_service


def _client_with_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, mode: str = "fixture") -> TestClient:
    task_root = tmp_path / "task"
    runtime_root = task_root / "runtime"
    task_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(task_root))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(runtime_root))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", mode)
    return TestClient(app, base_url="http://127.0.0.1:8000")


def _headers(client: TestClient) -> dict[str, str]:
    token = client.get("/api/session").json()["session_token"]
    return {"X-Session-Token": token}


# ---------------------------------------------------------------------------
# 7. Manual BOSS external/list URL guard + mixed approval batch atomic rollback
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "source_url",
    [
        "https://careers.external.example/jobs/boss-spoof",
        "https://www.zhipin.com/web/geek/job?query=python&city=101280100",
    ],
)
def test_manual_boss_external_and_list_url_blocked_and_mixed_approval_batch_atomic_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source_url: str
) -> None:
    sender, jobs, items, _ = sending_service(tmp_path, job_count=2)
    db_path = sender.repository.path

    # Ingest a manually selected platform="boss" job with an external or BOSS search-list URL
    res = ingest_manual_job(
        db_path,
        ManualJobIngestRequest(
            jd_text="岗位职责：负责 Python 后端接口研发、自动化测试与数据库事务治理，双休五险一金。",
            platform="boss",
            source_url=source_url,
            title="Python 后端工程师",
            company="虚构防护科技",
        ),
    )
    job = res["job"]
    assert job["platform"] == "boss"
    assert job["stable_job_id"].startswith("manual:")
    assert job["capabilities"] == {
        "can_open_source_url": True,
        "can_send_via_connector": False,
        "can_monitor_chat": False,
    }

    # Mutate jobs[1] to also hold this non-detail BOSS URL / manual sid and submit a mixed batch via HTTP
    with transaction(db_path) as cx:
        cx.execute(
            "UPDATE jobs SET normalized_url=?, stable_job_id=? WHERE id=?",
            (source_url, f"manual:spoof-{jobs[1]}", jobs[1]),
        )

    monkeypatch.setattr(app.state, "adapter_mode", "fixture", raising=False)
    monkeypatch.setattr(app.state, "send_service", sender, raising=False)
    client = TestClient(app, base_url="http://127.0.0.1:8000")
    hdrs = _headers(client)

    resp = client.post(
        "/api/sending/approvals",
        headers=hdrs,
        json={"batch_id": "approval-card2-mixed-guard", "items": items},
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "PLATFORM_SEND_UNSUPPORTED"
    with connect(db_path) as cx:
        assert cx.execute("SELECT COUNT(*) FROM send_tasks").fetchone()[0] == 0
        assert cx.execute("SELECT COUNT(*) FROM send_steps").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# 8. Pure mode manual BOSS paste does NOT exit pure mode
# ---------------------------------------------------------------------------


def test_pure_mode_manual_boss_paste_does_not_exit_pure_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _client_with_env(tmp_path, monkeypatch) as client:
        hdrs = _headers(client)
        assert client.get("/api/settings/workspace-mode").json() == {
            "boss_connector_enabled": False,
            "source": "default_pure",
            "updated_at": "",
        }

        # Paste a canonical BOSS detail URL manually
        res = client.post(
            "/api/collection/manual-jobs",
            headers=hdrs,
            json={
                "jd_text": "岗位职责：负责 Python 后端服务与 SQLite 数据管道建设，熟悉自动化测试与代码审查。",
                "source_url": "https://www.zhipin.com/job_detail/puremode123.html?ka=share",
                "title": "Python 开发",
                "company": "虚构纯净科技",
            },
        )
        assert res.status_code == 200
        assert res.json()["job"]["platform"] == "boss"
        assert res.json()["job"]["ingest_mode"] == "manual"

        # WorkspaceModeStore & HTTP endpoint MUST remain Pure Mode!
        after_manual = client.get("/api/settings/workspace-mode").json()
        assert after_manual == {
            "boss_connector_enabled": False,
            "source": "default_pure",
            "updated_at": "",
        }
        store = WorkspaceModeStore(app.state.runtime_config.runtime_root)
        assert store.read(db_path=app.state.runtime_config.database_path, chrome_cdp_configured=False) == after_manual

        # Inserting a real connector BOSS job DOES auto-detect BOSS connector activity
        with transaction(app.state.runtime_config.database_path) as cx:
            cx.execute(
                """INSERT INTO jobs(platform,stable_job_id,normalized_url,title,company,ingest_mode,created_at,updated_at)
                VALUES('boss','conn-001','https://www.zhipin.com/job_detail/conn-001.html','开发','虚构连接科技','connector','2026-12-27','2026-12-27')"""
            )
        after_connector = client.get("/api/settings/workspace-mode").json()
        assert after_connector["boss_connector_enabled"] is True
        assert after_connector["source"] == "auto_detected"


# ---------------------------------------------------------------------------
# 9. Mobile / campus URL fallback + Liepin strict identity rejection
# ---------------------------------------------------------------------------


def test_manual_ingest_mobile_campus_url_fallback_and_liepin_identity_rejects_off_domain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P1-1: identity.normalize_job_url("liepin", ...) rejects off-domain & non-detail URLs
    for bad_lp in (
        "https://evil.test/job/19600001.shtml",
        "https://m.liepin.com/job/19600001.shtml",
        "https://www.liepin.com/zhaopin/?key=python",
        "https://www.liepin.com/job/0.shtml",
    ):
        with pytest.raises(ValueError, match="INVALID_JOB_URL"):
            normalize_job_url("liepin", bad_lp)

    # P1-11: manual_ingest degrades valid mobile/campus URLs cleanly to other + manual:<uuid>
    mobile_cases = [
        ("https://m.51job.com/search/jobdetail.php?jobid=123456", "51job"),
        ("https://m.zhaopin.com/jobs/CC987654321.htm", "zhilian"),
        ("https://xiaoyuan.zhaopin.com/job/CC000123", "zhilian"),
        ("https://m.liepin.com/job/19600001.shtml?from=share", "liepin"),
    ]
    with _client_with_env(tmp_path, monkeypatch) as client:
        hdrs = _headers(client)
        for idx, (url, expected_platform) in enumerate(mobile_cases, start=1):
            resp = client.post(
                "/api/collection/manual-jobs",
                headers=hdrs,
                json={
                    "jd_text": f"岗位职责 {idx}：负责 Python 后端接口研发、单元测试与 SQLite 数据存储维护，周末双休。",
                    "source_url": url,
                },
            )
            assert resp.status_code == 200, f"failed for {url}: {resp.text}"
            job = resp.json()["job"]
            assert job["platform"] == expected_platform
            assert job["stable_job_id"].startswith("manual:")
            assert job["normalized_url"] == url
            assert job["capabilities"] == {
                "can_open_source_url": True,
                "can_send_via_connector": False,
                "can_monitor_chat": False,
            }

        # Credentialed / invalid-scheme / hostless URLs still fail with 422 INVALID_SOURCE_URL
        for bad_url in (
            "https://user:pass@m.51job.com/search/jobdetail.php?jobid=123",
            "https://token@m.liepin.com/job/19600001.shtml",
            "javascript:alert(1)",
            "https:///missing-host",
        ):
            bad_resp = client.post(
                "/api/collection/manual-jobs",
                headers=hdrs,
                json={
                    "jd_text": "岗位职责：负责 Python 后端服务与自动化测试体系建设，熟悉数据库索引优化。",
                    "source_url": bad_url,
                },
            )
            assert bad_resp.status_code == 422


# ---------------------------------------------------------------------------
# 10. update_detail restores closed/paused jobs to active while preserving history
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("initial_availability", ["closed", "paused"])
def test_manual_ingest_update_detail_restores_closed_and_paused_jobs_preserving_history(
    tmp_path: Path, initial_availability: str
) -> None:
    db_path = stage4_database(tmp_path, job_count=1)
    created = ingest_manual_job(
        db_path,
        ManualJobIngestRequest(
            jd_text="岗位职责：负责 Python 后端 API 开发、自动化测试与日常稳定性维护，双休五险一金。",
            source_url="https://jobs.51job.com/shenzhen/887766.html",
            title="Python 后端开发",
            company="虚构恢复科技",
        ),
    )
    job_id = created["job"]["job_id"]

    # Attach followup history + interview record, then mark job closed/paused
    SendRepository(db_path).followup(job_id, "awaiting_reply", 0)
    rec = create_interview_record(
        db_path,
        job_id,
        round_name="一面",
        notes_text="历史面试笔记必须保留",
        exposed_gaps=["压测口径不足"],
    )
    with transaction(db_path) as cx:
        cx.execute("UPDATE jobs SET availability=? WHERE id=?", (initial_availability, job_id))

    updated = ingest_manual_job(
        db_path,
        ManualJobIngestRequest(
            jd_text="岗位职责：负责 Python 后端 API 开发、高可用架构演进与线上监控建设，双休五险一金。",
            source_url="https://jobs.51job.com/shenzhen/887766.html",
            conflict_action="update_detail",
        ),
    )
    assert updated["status"] == "updated"
    assert updated["job"]["job_id"] == job_id
    assert updated["job"]["availability"] == "active"

    # Followup & interview records are completely preserved
    with connect(db_path) as cx:
        assert cx.execute("SELECT availability FROM jobs WHERE id=?", (job_id,)).fetchone()[0] == "active"
        assert (
            cx.execute(
                "SELECT status FROM job_followup_status_versions WHERE job_id=? ORDER BY seq DESC LIMIT 1",
                (job_id,),
            ).fetchone()[0]
            == "awaiting_reply"
        )
    records = list_interview_records(db_path, job_id)
    assert len(records) == 1 and records[0]["id"] == rec["id"] and records[0]["notes_text"] == "历史面试笔记必须保留"


# ---------------------------------------------------------------------------
# 11. Privacy residual / closed notice / target_job_id mismatch -> 0 DB writes
# ---------------------------------------------------------------------------


def test_manual_ingest_privacy_residual_closed_text_and_target_mismatch_zero_writes(tmp_path: Path) -> None:
    db_path = tmp_path / "manual-zero-writes.sqlite3"
    initialize_database(db_path)

    # 1. Privacy residual in metadata (phone number in salary triggers PRIVACY_REMAINS) -> 0 writes
    with pytest.raises(ManualIngestValidationError, match="PRIVACY_REMAINS"):
        ingest_manual_job(
            db_path,
            ManualJobIngestRequest(
                jd_text="岗位职责：负责 Python 后端接口研发、自动化测试与数据库事务治理，双休五险一金。",
                salary="13800138000",
            ),
        )

    # 2. Closed notice JD -> JOB_CLOSED, 0 writes
    with pytest.raises(ManualIngestValidationError, match="JOB_CLOSED"):
        ingest_manual_job(
            db_path,
            ManualJobIngestRequest(
                jd_text="Python 后端工程师\n该职位已关闭\n暂不接受新投递，敬请谅解。"
            ),
        )

    with connect(db_path) as cx:
        assert cx.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
        assert cx.execute("SELECT COUNT(*) FROM job_detail_versions").fetchone()[0] == 0

    # 3. target_job_id mismatch on existing duplicate -> TARGET_JOB_MISMATCH, 0 extra writes
    seed = ingest_manual_job(
        db_path,
        ManualJobIngestRequest(
            jd_text="岗位职责：负责分布式后端服务开发、SQLite 存储层维护与测试验证，周末双休。",
            source_url="https://www.zhipin.com/job_detail/mismatch001.html",
        ),
    )
    seed_id = seed["job"]["job_id"]
    with pytest.raises(ManualIngestConflict, match="TARGET_JOB_MISMATCH"):
        ingest_manual_job(
            db_path,
            ManualJobIngestRequest(
                jd_text="岗位职责：更新后的详细内容，负责分布式服务架构治理与高可用设计，周末双休。",
                source_url="https://www.zhipin.com/job_detail/mismatch001.html",
                conflict_action="update_detail",
                target_job_id=seed_id + 999,
            ),
        )
    with connect(db_path) as cx:
        assert cx.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
        assert cx.execute("SELECT COUNT(*) FROM job_detail_versions WHERE job_id=?", (seed_id,)).fetchone()[0] == 1


# ---------------------------------------------------------------------------
# 12. Monitoring same-company offer/interviewing ambiguity & offer auto no-op
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("historical_status", ["offer", "interviewing"])
def test_monitoring_same_company_offer_and_interviewing_ambiguity_and_offer_auto_noop(
    tmp_path: Path, historical_status: str
) -> None:
    db_path = stage4_database(tmp_path, job_count=2)
    with transaction(db_path) as cx:
        cx.execute("UPDATE jobs SET company='虚构同司科技', title='Python 后端工程师' WHERE id IN (1, 2)")

    send_repo = SendRepository(db_path)
    # Job 1 is awaiting_reply; Job 2 is manually in offer or interviewing (NO send_tasks row)
    send_repo.followup(1, "awaiting_reply", 0)
    with transaction(db_path) as cx:
        cx.execute(
            """INSERT INTO job_followup_status_versions(job_id,status,previous_status,source,note,created_at)
            VALUES(2, ?, 'interviewable', 'manual', '推进到目标态', '2026-12-26T10:00:00+08:00')""",
            (historical_status,),
        )

    candidates = _load_monitor_candidates(db_path)
    historical = _load_historical_contacted_jobs(db_path)
    assert [c["job_id"] for c in candidates] == [1]
    assert {h["job_id"] for h in historical} == {1, 2}

    # Ambiguous company-level reply without encrypt_job_id/boss_id/hr_name must NOT falsely match job 1
    result = classify_and_match_replies(
        [
            {
                "company": "虚构同司科技",
                "hr_name": "王女士",
                "latest_message": "你好，方便发一份最新简历看看吗？",
                "has_unread": True,
                "unread_count": 1,
                "time_text": "10:30",
            }
        ],
        candidates,
        historical_jobs=historical,
    )
    assert result["matches"] == []
    assert result["ambiguous_companies"] == ["虚构同司科技"]

    # Automatic monitor transitions on an offer-status job MUST stay no-op
    if historical_status == "offer":
        with connect(db_path) as cx:
            before_count = cx.execute(
                "SELECT COUNT(*) FROM job_followup_status_versions WHERE job_id=2"
            ).fetchone()[0]
        assert send_repo.transition_awaiting_to_communicating(2, note="自动检测回复") is None
        assert send_repo.transition_to_rejected(2, note="自动检测拒绝") is None
        with connect(db_path) as cx:
            after_count = cx.execute(
                "SELECT COUNT(*) FROM job_followup_status_versions WHERE job_id=2"
            ).fetchone()[0]
            current_status = cx.execute(
                "SELECT status FROM job_followup_status_versions WHERE job_id=2 ORDER BY seq DESC LIMIT 1"
            ).fetchone()[0]
        assert after_count == before_count
        assert current_status == "offer"


# ---------------------------------------------------------------------------
# 13. Review backfill blacklist immediate filtering & placeholder non-overwrite
# ---------------------------------------------------------------------------


def test_review_backfill_blacklist_immediate_filtering_and_placeholder_non_overwrite(tmp_path: Path) -> None:
    db_path = stage4_database(tmp_path, job_count=0)
    rt = tmp_path / "rt"
    rt.mkdir()

    # Job A: placeholder company -> screening backfills a blacklisted company name
    job_a = ingest_manual_job(
        db_path,
        ManualJobIngestRequest(
            jd_text="岗位职责：负责 Python 后端服务研发、数据管道与接口联调，双休五险一金。"
        ),
    )["job"]["job_id"]
    # Job B: real title/company/city/salary -> screening returns placeholder & empty city -> must NOT overwrite
    job_b = ingest_manual_job(
        db_path,
        ManualJobIngestRequest(
            jd_text="岗位职责：负责核心微服务架构研发、性能优化与自动化测试保障，双休五险一金。",
            title="保留原岗位名",
            company="保留原公司名",
            city="广州",
            salary="20-30K",
        ),
    )["job"]["job_id"]

    class _BackfillReviewer:
        def review(self, request: ReviewRequest) -> str:
            payload = json.loads(valid_response(request.review_input, scores=(39, 21, 13, 12)))
            job_ref = request.review_input["job_ref"]
            if job_ref.endswith(str(job_a)) or request.review_input["job"]["company"] == "待识别公司":
                payload["extracted_company"] = "黑名单外包科技有限公司"
                payload["extracted_title"] = "后端研发"
                payload["extracted_city"] = "深圳"
                payload["extracted_salary"] = "22-30K"
            else:
                payload["extracted_company"] = "待识别公司"
                payload["extracted_title"] = "待识别岗位"
                payload["extracted_city"] = ""
                payload["extracted_salary"] = ""
            return canonical_json(payload)

    blacklist = CompanyBlacklistStore(rt)
    blacklist.add_entries(company="黑名单外包", reason="不考虑外包")

    review_repo = ReviewRepository(db_path, blacklist_provider=blacklist.keywords)
    review_svc = ReviewService(review_repo, _BackfillReviewer())
    batch = review_svc.create_batch(mode="production", job_ids=[job_a, job_b], quantity=None, search="")
    review_svc.run(batch["id"])
    assert review_svc.wait(batch["id"], 10)["counts"]["success"] == 2

    # Job B preserved all original non-placeholder fields
    with connect(db_path) as cx:
        row_b = dict(cx.execute("SELECT title, company, city, salary FROM jobs WHERE id=?", (job_b,)).fetchone())
        row_a = dict(cx.execute("SELECT company FROM jobs WHERE id=?", (job_a,)).fetchone())
    assert row_a["company"] == "黑名单外包科技有限公司"
    assert row_b == {"title": "保留原岗位名", "company": "保留原公司名", "city": "广州", "salary": "20-30K"}

    # Board & Overview immediately filter out backfilled blacklisted job A
    board = review_repo.board(search="", sort="score", page=1, page_size=20)
    assert [item["job_id"] for item in board["items"]] == [job_b]

    class _StubKeyStore:
        def status(self):
            return {"configured": False}

    class _StubCdpStore:
        def effective_url(self):
            return "http://127.0.0.1:9223"

        def read(self):
            return {"source": "default"}

    class _StubMonitor:
        def get_replies(self):
            return {"replies_by_job": {}}

    overview = build_overview_summary(
        db_path=db_path,
        key_store=_StubKeyStore(),
        chrome_cdp_store=_StubCdpStore(),
        sending_policy_store=None,
        chat_monitor_service=_StubMonitor(),
        adapter_mode="fixture",
        company_blacklist_store=blacklist,
    )
    assert overview["funnel"]["active_jobs"] == 1
    assert overview["funnel"]["screened_jobs"] == 1


# ---------------------------------------------------------------------------
# 14. jd_hard_gaps over-count / over-length triggers 1x low correction & succeeds
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_gaps",
    [
        ["缺口一", "缺口二", "缺口三", "缺口四超出三条上限"],
        ["这是一条严重超过三十二个字符上限的硬缺口描述文本用于触发低推理纠偏流程验证"],
    ],
)
def test_review_hard_gaps_over_count_or_over_length_triggers_single_low_correction(
    tmp_path: Path, bad_gaps: list[str]
) -> None:
    db_path = stage4_database(tmp_path, job_count=1)
    seen_efforts: list[str] = []

    class _CorrectionReviewer:
        def review(self, request: ReviewRequest) -> str:
            seen_efforts.append(request.reasoning_effort)
            payload = json.loads(valid_response(request.review_input, scores=(38, 20, 12, 12)))
            if len(seen_efforts) == 1:
                payload["jd_hard_gaps"] = bad_gaps
            else:
                payload["jd_hard_gaps"] = ["Kubernetes 生产经验", "分布式链路追踪"]
            return canonical_json(payload)

    repo = ReviewRepository(db_path)
    svc = ReviewService(repo, _CorrectionReviewer())
    batch = svc.create_batch(mode="production", job_ids=[1], quantity=None, search="")
    svc.run(batch["id"])
    done = svc.wait(batch["id"], 10)
    assert done["counts"]["success"] == 1
    assert seen_efforts == ["high", "low"]

    with connect(db_path) as cx:
        row = dict(
            cx.execute(
                "SELECT invocation_count, correction_count, jd_hard_gaps_json FROM review_items WHERE job_id=1"
            ).fetchone()
        )
    assert row["invocation_count"] == 2
    assert row["correction_count"] == 1
    assert json.loads(row["jd_hard_gaps_json"]) == ["Kubernetes 生产经验", "分布式链路追踪"]


# ---------------------------------------------------------------------------
# 22. Diagnostics future timestamp clamp, min_score=0/100, and malformed gaps
# ---------------------------------------------------------------------------


def test_diagnostics_future_timestamp_clamp_min_score_bounds_and_malformed_gaps(tmp_path: Path) -> None:
    db_path = stage4_database(tmp_path, job_count=3)
    repo = ReviewRepository(db_path)

    class _ScoreReviewer:
        def __init__(self) -> None:
            self.idx = 0

        def review(self, request: ReviewRequest) -> str:
            self.idx += 1
            # Scores: 100, 82, 50 (base_score)
            score_map = {
                1: (45, 25, 15, 15),  # 100
                2: (38, 20, 12, 12),  # 82
                3: (20, 15, 8, 7),    # 50
            }
            payload = json.loads(valid_response(request.review_input, scores=score_map[self.idx]))
            payload["jd_hard_gaps"] = ["缺少 K8s 经验"]
            return canonical_json(payload)

    svc = ReviewService(repo, _ScoreReviewer())
    batch = svc.create_batch(mode="production", job_ids=[1, 2, 3], quantity=None, search="")
    svc.run(batch["id"])
    assert svc.wait(batch["id"], 10)["counts"]["success"] == 3

    now_dt = datetime(2026, 12, 27, 12, 0, tzinfo=SHANGHAI)
    future_ts = (now_dt + timedelta(days=3)).isoformat()
    past_ts = (now_dt - timedelta(days=10)).isoformat()

    with transaction(db_path) as cx:
        # Job 1: score=100, rejected with FUTURE timestamp -> days_waiting must clamp to 0!
        cx.execute(
            """INSERT INTO job_followup_status_versions(job_id,status,previous_status,source,note,created_at)
            VALUES(1,'rejected','awaiting_reply','manual','',?)""",
            (future_ts,),
        )
        # Job 2: score=82, awaiting_reply 10 days ago -> stale_no_reply
        cx.execute(
            """INSERT INTO job_followup_status_versions(job_id,status,previous_status,source,note,created_at)
            VALUES(2,'awaiting_reply','pending_contact','manual','',?)""",
            (past_ts,),
        )
        # Job 3: score=50, rejected
        cx.execute(
            """INSERT INTO job_followup_status_versions(job_id,status,previous_status,source,note,created_at)
            VALUES(3,'rejected','awaiting_reply','manual','',?)""",
            (past_ts,),
        )
        # Inject non-list / mixed-malformed JSON into jd_hard_gaps_json (respecting SQLite json_valid CHECK)
        cx.execute("UPDATE review_items SET jd_hard_gaps_json='{\"unexpected\":true}' WHERE job_id=1")
        cx.execute("UPDATE review_items SET jd_hard_gaps_json='123' WHERE job_id=2")
        cx.execute(
            """UPDATE review_items
            SET jd_hard_gaps_json='[null, "", "   ", "，，", "缺少 Kubernetes 经验"]'
            WHERE job_id=3"""
        )

    # min_score=0 includes all 3 jobs (scores 100, 82, 50)
    diag_0 = build_overview_diagnostics(db_path=db_path, min_score=0, stale_days=5, now=now_dt)
    assert diag_0["filters"]["min_score"] == 0
    by_job_0 = {item["job_id"]: item for item in diag_0["high_score_rejections"]["items"]}
    assert set(by_job_0) == {1, 2, 3}
    assert by_job_0[1]["days_waiting"] == 0  # future timestamp clamped to 0
    assert by_job_0[2]["days_waiting"] == 10
    # Malformed non-list JSON gracefully treated as [] and mixed list yields valid gap without crashing
    assert by_job_0[1]["jd_hard_gaps"] == []
    assert by_job_0[2]["jd_hard_gaps"] == []
    assert [c["label"] for c in diag_0["hard_gap_diagnostics"]["items"]] == ["缺少 Kubernetes 经验"]

    # min_score=100 includes ONLY job 1 (score 100)
    diag_100 = build_overview_diagnostics(db_path=db_path, min_score=100, stale_days=5, now=now_dt)
    assert diag_100["filters"]["min_score"] == 100
    assert [item["job_id"] for item in diag_100["high_score_rejections"]["items"]] == [1]
    assert diag_100["high_score_rejections"]["items"][0]["days_waiting"] == 0
