from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from backend.db import transaction
from backend.local_security import ApiProblem, problem_response
from backend.materials.interview import FACTS_MASTER_RESUME_ID, prepare_interview, resume_options
from backend.materials.interview_records import (
    aggregated_exposed_gaps,
    create_interview_record,
    delete_interview_record,
    extract_exposed_gaps,
    interview_counts_for_jobs,
    list_interview_records,
    normalize_exposed_gaps,
    update_interview_record,
)
from backend.materials.repository import MaterialIntegrityError, MaterialRepository
from backend.materials.routes import router as materials_router
from backend.materials.service import MaterialService
from backend.reviews.repository import ReviewRepository
from backend.reviews.routes import router as reviews_router
from backend.reviews.service import ReviewService
from backend.settings.workspace_prefs import JobNotesStore
from tests.materials.test_interview import _resume
from tests.support.material_fixtures import stage5_database
from tests.support.review_fixtures import stage4_database, valid_response

TEMPLATES = Path(__file__).resolve().parents[2] / "templates"


class _StubRenderer:
    def __init__(self, template_root: Path) -> None:
        self.template = template_root / "resume_v1.html"
        self.root = None


def _build_api(path: Path, runtime_root: Path) -> FastAPI:
    repo = MaterialRepository(path)
    service = MaterialService(repo, _StubRenderer(TEMPLATES))
    api = FastAPI()
    api.add_exception_handler(ApiProblem, lambda _, exc: problem_response(exc.code, exc.message, exc.status))
    api.include_router(materials_router)
    api.include_router(reviews_router)
    api.state.material_service = service
    api.state.adapter_mode = "fixture"
    api.state.job_notes_store = JobNotesStore(runtime_root)

    class _ValidReviewer:
        def review(self, request):
            return valid_response(request.review_input)

    review_repo = ReviewRepository(path)
    api.state.review_service = ReviewService(review_repo, _ValidReviewer())
    return api


def test_normalize_and_extract_exposed_gaps_rules():
    # Normalization: NFKC, list prefixes, case/punctuation dedup preserving order, 200-char cap, 30-item cap
    raw = [
        "  - 缺乏 Redis 分布式锁实战经验。 ",
        "1. 缺乏redis分布式锁实战经验",
        "（2）SQLite WAL 锁竞争排查不够深入",
        "•  sqlite  wal 锁竞争排查不够深入！",
        "   ",
        "*" + "长" * 250,
    ] + [f"短板条目 {i}" for i in range(1, 35)]
    normalized = normalize_exposed_gaps(raw)
    assert normalized[0] == "缺乏 Redis 分布式锁实战经验。"
    assert normalized[1] == "SQLite WAL 锁竞争排查不够深入"
    assert len(normalized[2]) == 200
    assert len(normalized) == 30

    # Structured trailing heading takes priority over legacy sections
    structured_debrief = """
### 一、模拟结论与四维评分（1～5 分）
- **主要失分/噪音点（Noise）**：
  - 这条不应在有结构化清单时混入

### 五、下一轮最优先改进清单（3 条）
1. 这条也不应混入

### 暴露短板清单（便于回填档案）
- 缺少 Kubernetes 生产排障案例
- 无高并发生产经验
- 量化收益口径未说明基线
- 缺少 kubernetes 生产排障案例。
- 无明显短板
"""
    extracted = extract_exposed_gaps(structured_debrief)
    assert extracted == [
        "缺少 Kubernetes 生产排障案例",
        "无高并发生产经验",
        "量化收益口径未说明基线",
    ]

    # Structured heading with only placeholder -> empty list (does not leak unrelated noise)
    placeholder_only = """
### 暴露短板清单（便于回填档案）
- 无
- 暂无明显短板
- None
- N/A
"""
    assert extract_exposed_gaps(placeholder_only) == []

    # Legacy 5-section debrief compatibility
    legacy_debrief = """
### 一、模拟结论与四维评分（1～5 分）
- **正向信号（Signal）**：
  - 表达清晰、有条理
- **主要失分/噪音点（Noise）**：
  - 对 FastAPI 异步任务取消机制回答含糊
  - 缺少线上压测数据支撑

### 三、对照事实库的真实性核查与遗漏亮点
1. **真实性偏差/夸大风险**：
   - 将团队协作完成的迁移说成了完全独立负责
2. **漏讲的高价值真实亮点**：
   - 曾主导过 SQLite 事务优化

### 五、下一轮最优先改进清单（3 条）
1. 补齐压测 QPS 与 P99 基线口径
2. 明确说明 AI 协助边界
3. 对 fastapi 异步任务取消机制回答含糊。
"""
    legacy_extracted = extract_exposed_gaps(legacy_debrief)
    assert legacy_extracted == [
        "对 FastAPI 异步任务取消机制回答含糊",
        "缺少线上压测数据支撑",
        "将团队协作完成的迁移说成了完全独立负责",
        "补齐压测 QPS 与 P99 基线口径",
        "明确说明 AI 协助边界",
    ]
    assert all("表达清晰" not in item and "主导过 SQLite" not in item for item in legacy_extracted)

    # Cap extracted gaps at 15
    many_lines = "### 短板清单\n" + "\n".join(f"- 暴露短板项 {idx}" for idx in range(1, 25))
    assert len(extract_exposed_gaps(many_lines)) == 15


def test_interview_records_crud_validation_and_http_routes(tmp_path):
    path, jobs = stage5_database(tmp_path, 2)
    job_a, job_b = jobs[0], jobs[1]
    _, resume_a = _resume(path, job_a, "岗位A简历")
    _, resume_b = _resume(path, job_b, "岗位B简历")

    rt = tmp_path / "rt"
    rt.mkdir()
    api = _build_api(path, rt)

    with TestClient(api) as client:
        # 404 on unknown job
        assert client.get("/api/materials/jobs/999999/interview/records").status_code == 404
        assert (
            client.post("/api/materials/jobs/999999/interview/extract-gaps", json={"debrief_text": "### 短板清单\n- 测试"}).status_code
            == 404
        )

        # Empty round_name rejected with 409 INTERVIEW_ROUND_NAME_REQUIRED
        blank_resp = client.post(
            f"/api/materials/jobs/{job_a}/interview/records",
            json={"round_name": "   "},
        )
        assert blank_resp.status_code == 409
        assert blank_resp.json()["error"]["code"] == "INTERVIEW_ROUND_NAME_REQUIRED"

        # Cross-job resume_version_id rejected with 409 RESUME_VERSION_INVALID_FOR_JOB
        cross_resume = client.post(
            f"/api/materials/jobs/{job_a}/interview/records",
            json={"round_name": "技术一面", "resume_version_id": resume_b["id"]},
        )
        assert cross_resume.status_code == 409
        assert cross_resume.json()["error"]["code"] == "RESUME_VERSION_INVALID_FOR_JOB"

        # Nonexistent resume_version_id rejected
        bad_resume = client.post(
            f"/api/materials/jobs/{job_a}/interview/records",
            json={"round_name": "技术一面", "resume_version_id": "resume-missing"},
        )
        assert bad_resume.status_code == 409
        assert bad_resume.json()["error"]["code"] == "RESUME_VERSION_INVALID_FOR_JOB"

        # Create record 1 with valid same-job resume
        rec1_resp = client.post(
            f"/api/materials/jobs/{job_a}/interview/records",
            json={
                "round_name": "技术一面",
                "interview_at": "2026-12-26 10:00",
                "resume_version_id": resume_a["id"],
                "notes_text": "问了 SQLite 并发事务",
                "external_debrief_text": "### 暴露短板清单（便于回填档案）\n- SQLite 事务锁排查不够细致\n- 缺少监控指标口径",
                "exposed_gaps": ["- SQLite 事务锁排查不够细致", "缺少监控指标口径"],
            },
        )
        assert rec1_resp.status_code == 200
        rec1 = rec1_resp.json()
        assert rec1["job_id"] == job_a
        assert rec1["round_name"] == "技术一面"
        assert rec1["resume_version_id"] == resume_a["id"]
        assert rec1["exposed_gaps"] == ["SQLite 事务锁排查不够细致", "缺少监控指标口径"]

        # Create record 2 with __facts_master__ normalized to None
        rec2_resp = client.post(
            f"/api/materials/jobs/{job_a}/interview/records",
            json={
                "round_name": "技术二面",
                "resume_version_id": FACTS_MASTER_RESUME_ID,
                "exposed_gaps": ["架构取舍依据偏笼统", "缺少监控指标口径。"],
            },
        )
        assert rec2_resp.status_code == 200
        rec2 = rec2_resp.json()
        assert rec2["resume_version_id"] is None

        # List returns newest first + aggregated deduplicated gaps (newest round prioritized)
        list_resp = client.get(f"/api/materials/jobs/{job_a}/interview/records")
        assert list_resp.status_code == 200
        assert list_resp.headers.get("cache-control") == "no-store"
        body = list_resp.json()
        assert [item["id"] for item in body["items"]] == [rec2["id"], rec1["id"]]
        assert body["aggregated_exposed_gaps"] == [
            "架构取舍依据偏笼统",
            "缺少监控指标口径。",
            "SQLite 事务锁排查不够细致",
        ]

        # Extract endpoint returns local 0-token rule result
        ext_resp = client.post(
            f"/api/materials/jobs/{job_a}/interview/extract-gaps",
            json={"debrief_text": "### 暴露短板清单（便于回填档案）\n- 缺少异常回滚演练\n- 无"},
        )
        assert ext_resp.status_code == 200
        assert ext_resp.json() == {"exposed_gaps": ["缺少异常回滚演练"]}

        # Update record 1 & verify cross-job record access fails with 404
        cross_put = client.put(
            f"/api/materials/jobs/{job_b}/interview/records/{rec1['id']}",
            json={"round_name": "越权修改"},
        )
        assert cross_put.status_code == 404
        assert cross_put.json()["error"]["code"] == "INTERVIEW_RECORD_NOT_FOUND"

        upd_resp = client.put(
            f"/api/materials/jobs/{job_a}/interview/records/{rec1['id']}",
            json={
                "round_name": "技术一面（复盘更新）",
                "interview_at": "2026-12-26 11:00",
                "resume_version_id": "",
                "notes_text": "补充了索引优化讨论",
                "external_debrief_text": "",
                "exposed_gaps": ["索引覆盖分析不足"],
            },
        )
        assert upd_resp.status_code == 200
        updated = upd_resp.json()
        assert updated["round_name"] == "技术一面（复盘更新）"
        assert updated["resume_version_id"] is None
        assert updated["exposed_gaps"] == ["索引覆盖分析不足"]

        # Cross-job delete returns 404
        assert client.delete(f"/api/materials/jobs/{job_b}/interview/records/{rec1['id']}").status_code == 404

        # Valid delete
        del_resp = client.delete(f"/api/materials/jobs/{job_a}/interview/records/{rec1['id']}")
        assert del_resp.status_code == 200
        assert del_resp.json() == {"deleted": True, "id": rec1["id"], "job_id": job_a}
        assert len(list_interview_records(path, job_a)) == 1
        assert interview_counts_for_jobs(path, [job_a, job_b]) == {job_a: 1}


def test_mock_interview_past_exposed_gaps_strict_job_isolation_and_opt_in(tmp_path):
    path, jobs = stage5_database(tmp_path, 2)
    job_a, job_b = jobs[0], jobs[1]
    _, resume_a = _resume(path, job_a, "岗位A简历")
    _, resume_b = _resume(path, job_b, "岗位B简历")

    create_interview_record(
        path,
        job_a,
        round_name="技术一面",
        exposed_gaps=["岗位A专属短板：异步任务取消语义不清", "岗位A专属短板：缺少压测数据"],
    )
    create_interview_record(
        path,
        job_b,
        round_name="终面",
        exposed_gaps=["岗位B专属短板：跨团队推动案例单薄"],
    )

    # resume_options exposes per-job past_exposed_gaps & interview_record_count strictly isolated
    opt_a = resume_options(path, job_a)
    assert opt_a["has_past_exposed_gaps"] is True
    assert opt_a["past_exposed_gaps"] == [
        "岗位A专属短板:异步任务取消语义不清",
        "岗位A专属短板:缺少压测数据",
    ]
    assert opt_a["interview_record_count"] == 1

    opt_b = resume_options(path, job_b)
    assert opt_b["past_exposed_gaps"] == ["岗位B专属短板:跨团队推动案例单薄"]
    assert all("岗位A专属短板" not in gap for gap in opt_b["past_exposed_gaps"])

    # Default include_past_exposed_gaps=False must NOT inject past gaps
    default_prep = prepare_interview(
        path,
        TEMPLATES,
        job_a,
        resume_a["id"],
        "simulation",
        "intensive",
        30,
    )
    assert "本岗过往面试暴露短板" not in default_prep["interview_text"]
    assert "异步任务取消语义不清" not in default_prep["interview_text"]
    assert "### 暴露短板清单（便于回填档案）" in default_prep["debrief_text"]

    # Opt-in include_past_exposed_gaps=True injects ONLY job_a's past exposed gaps into section 7
    with_gaps = prepare_interview(
        path,
        TEMPLATES,
        job_a,
        resume_a["id"],
        "simulation",
        "intensive",
        30,
        include_past_exposed_gaps=True,
    )
    assert "## 7. 本轮补充背景" in with_gaps["interview_text"]
    assert "本岗过往面试暴露短板：请针对以下历史薄弱点做定向追问和压力测试，核验候选人是否已真正掌握，严禁为候选人虚构或美化经历" in with_gaps["interview_text"]
    assert "岗位A专属短板:异步任务取消语义不清；岗位A专属短板:缺少压测数据" in with_gaps["interview_text"]
    assert "岗位B专属短板" not in with_gaps["interview_text"]

    # HTTP route round-trip for include_past_exposed_gaps=True vs False
    rt = tmp_path / "rt"
    rt.mkdir()
    api = _build_api(path, rt)
    with TestClient(api) as client:
        res_off = client.post(
            f"/api/materials/jobs/{job_b}/interview/prepare",
            json={"resume_version_id": resume_b["id"], "include_past_exposed_gaps": False},
        )
        assert res_off.status_code == 200
        assert "岗位B专属短板" not in res_off.json()["interview_text"]

        res_on = client.post(
            f"/api/materials/jobs/{job_b}/interview/prepare",
            json={"resume_version_id": resume_b["id"], "include_past_exposed_gaps": True},
        )
        assert res_on.status_code == 200
        assert "岗位B专属短板:跨团队推动案例单薄" in res_on.json()["interview_text"]
        assert "岗位A专属短板" not in res_on.json()["interview_text"]


def test_board_route_includes_interview_record_count(tmp_path):
    path = stage4_database(tmp_path, 2)
    rt = tmp_path / "rt"
    rt.mkdir()
    api = _build_api(path, rt)

    batch = api.state.review_service.create_batch(mode="fake", job_ids=[1, 2], quantity=None, search="")
    api.state.review_service.run(batch["id"])
    assert api.state.review_service.wait(batch["id"])["counts"]["success"] == 2

    rec1 = create_interview_record(path, 1, round_name="一面")
    create_interview_record(path, 1, round_name="二面")

    with TestClient(api) as client:
        resp = client.get("/api/reviews/board?status=pending_contact")
        assert resp.status_code == 200
        by_job = {item["job_id"]: item for item in resp.json()["items"]}
        assert by_job[1]["interview_record_count"] == 2
        assert by_job[2]["interview_record_count"] == 0

    delete_interview_record(path, 1, rec1["id"])
    with TestClient(api) as client:
        resp2 = client.get("/api/reviews/board?status=pending_contact")
        by_job2 = {item["job_id"]: item for item in resp2.json()["items"]}
        assert by_job2[1]["interview_record_count"] == 1
        assert aggregated_exposed_gaps(path, 1) == []
