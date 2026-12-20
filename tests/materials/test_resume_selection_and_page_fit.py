"""Batch F acceptance tests: Resume Selection v2.0, Plan 1 priority_tiers, 0-Token Page-Fit pruning, and Option B legacy removal."""
from __future__ import annotations

import base64
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
import pytest

from backend.app import api_problem_handler, validation_handler
from backend.db import initialize_database
from backend.local_security import ApiProblem, LocalSecurity, LocalSecurityMiddleware
from backend.materials.contract import ContractError, validate_resume_only
from backend.materials.generator import DeepSeekMaterialAdapter, FixtureMaterialAdapter, MaterialInvocation
from backend.materials.input_builder import build_resume_model_payload, build_resume_user_message
from backend.materials.page_fit import (
    MILD_COMPACT_PRESET,
    TIGHTENING_LADDER,
    estimate_resume_page_bounds,
    next_prunable_action,
    prune_choice_once,
    run_page_fit,
)
from backend.materials.prompts import (
    OUTPUT_SCHEMA_VERSION,
    PROMPT_READABLE_VERSION,
    build_resume_system_prompt_for_payload,
    resume_prompt_flags,
)
from backend.materials.renderer import ResumeRenderer
from backend.materials.repository import MaterialRepository
from backend.materials.service import MaterialService
from backend.observability import RuntimeObservability
from backend.profiles.imports import ImportManager
from backend.profiles.repository import ProfileRepository
from backend.profiles.routes import router as profile_router
from backend.profiles.schemas import (
    CandidateFacts,
    ResumeSelection,
    SourceRef,
    TextFact,
    canonical_json,
)
from backend.profiles.service import ProfileService
from tests.support.material_fixtures import stage5_database


PROJECT_ROOT = Path(__file__).resolve().parents[2]
POPPLER = PROJECT_ROOT / "work/environment/poppler/poppler-26.09.0/Library/bin"


def _src(locator: str = "manual-editor") -> SourceRef:
    return SourceRef(kind="manual", locator=locator)


def _chromium_exe() -> Path:
    return PROJECT_ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe"


def _build_renderer(root: Path) -> ResumeRenderer:
    files = root / "materials"
    files.mkdir(parents=True, exist_ok=True)
    return ResumeRenderer(
        materials_root=files,
        template_path=PROJECT_ROOT / "templates" / "resume_v1.html",
        browser=_chromium_exe(),
        pdfinfo=POPPLER / "pdfinfo.exe",
        pdftoppm=POPPLER / "pdftoppm.exe",
        regular_font=PROJECT_ROOT / "work/environment/fonts/NotoSansCJKsc-Regular.otf",
        bold_font=PROJECT_ROOT / "work/environment/fonts/NotoSansCJKsc-Bold.otf",
    )


def _sample_facts() -> CandidateFacts:
    return CandidateFacts.model_validate({
        "basic_info": [
            {"id": "b_name", "label": "姓名", "text": "TEST ONLY 林测试", "source": _src()},
            {"id": "b_phone", "label": "手机", "text": "13800001234", "source": _src()},
            {"id": "b_city", "label": "意向城市", "text": "杭州", "show_in_header": True, "source": _src()},
        ],
        "summary": [{"id": "sum_1", "text": "5年后端与AI工程开发经验，专注于高并发接口与可控本地工具开发。", "source": _src()}],
        "education": [{"id": "edu_1", "text": "TEST ONLY XX大学 | 计算机科学与技术 本科 | 2016.09 - 2020.06", "source": _src()}],
        "certificates": [{"id": "cert_1", "text": "系统架构设计师", "source": _src()}],
        "skills": [
            {"id": "sk_1", "text": "Python / FastAPI / AsyncIO 高并发接口设计", "source": _src()},
            {"id": "sk_2", "text": "SQLite / PostgreSQL 索引调优与事务设计", "source": _src()},
            {"id": "sk_3", "text": "Vue 3 / TypeScript 前端协同开发与交付", "source": _src()},
            {"id": "sk_4", "text": "Docker / CI 自动化脚本与观测日志实践", "source": _src()},
        ],
        "work_experiences": [
            {
                "id": "w_1",
                "company": "TEST ONLY 主力科技",
                "position": "高级后端工程师",
                "time": "2023.03 - 至今",
                "source": _src(),
                "groups": [
                    {"id": "g_main", "title": "智能工作台核心链路", "title_kind": "content", "time": "2024.06 - 至今", "tech_stack": "Python、FastAPI", "source": _src()},
                    {"id": "g_sub", "title": "离线数据清洗工具", "title_kind": "content", "time": "2023.03 - 2024.05", "source": _src()},
                ],
                "content": [
                    {"id": "w1_ov1", "text": "主导核心后端团队日常研发协作与版本质量把关。", "source": _src()},
                    {"id": "w1_ov2", "text": "参与技术方案评审与线上值班保障机制建设。", "source": _src()},
                    {"id": "w1_m1", "group_id": "g_main", "text": "设计并发限流与SQLite事务落库链路，接口P99由420ms降至95ms。", "source": _src()},
                    {"id": "w1_m2", "group_id": "g_main", "text": "构建结构化提示词前缀缓存机制，降低大模型长上下文调用延时60%。", "source": _src()},
                    {"id": "w1_s1", "group_id": "g_sub", "text": "实现多格式PDF解析与字段严格校验，日均处理超万份非结构化文档。", "source": _src()},
                    {"id": "w1_s2", "group_id": "g_sub", "text": "补充命令行诊断与回归测试脚本，缩短故障定位时间。", "source": _src()},
                ],
            },
            {
                "id": "w_2",
                "company": "TEST ONLY 早期软件",
                "position": "软件工程师",
                "time": "2020.07 - 2023.02",
                "source": _src(),
                "content": [
                    {"id": "w2_1", "text": "负责订单对账后台接口重构，显著减少超时重试积压问题。", "source": _src()},
                    {"id": "w2_2", "text": "维护日常数据分析报表脚本并协助业务排障。", "source": _src()},
                ],
            },
        ],
        "projects": [
            {
                "id": "p_1",
                "name": "TEST ONLY 本地求职引擎",
                "role": "负责人",
                "time": "2024.01 - 2025.03",
                "source": _src(),
                "content": [
                    {"id": "p1_stack", "text": "技术栈：Python、FastAPI、SQLite、Vue 3", "source": _src()},
                    {"id": "p1_1", "text": "实现简历原文无改写锚点校验与可控两阶段导入流程。", "source": _src()},
                    {"id": "p1_2", "text": "开发零Token页数精准控制与渐进裁剪引擎，保障A4版式严谨合规。", "source": _src()},
                    {"id": "p1_3", "text": "撰写本地自动化脚本与文档维护指南。", "source": _src()},
                ],
            },
            {
                "id": "p_2",
                "name": "TEST ONLY 候选备用项目",
                "role": "核心开发",
                "time": "2022.01 - 2023.11",
                "source": _src(),
                "content": [
                    {"id": "p2_stack", "text": "技术栈：Flask、PostgreSQL", "source": _src()},
                    {"id": "p2_1", "text": "实现团队内部轻量审批看板接口服务。", "source": _src()},
                    {"id": "p2_2", "text": "补充基础统计导出功能与权限校验模块。", "source": _src()},
                ],
            },
        ],
        "photo": (lambda raw_b64: {
            "media_type": "image/png",
            "data_base64": raw_b64,
            "width": 1,
            "height": 1,
            "sha256": __import__("hashlib").sha256(base64.b64decode(raw_b64)).hexdigest(),
        })("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2ScAAAAASUVORK5CYII="),
    })


def _setup_workspace(tmp_path: Path, facts: CandidateFacts, selection: ResumeSelection, *, with_review: bool = True):
    path, job_ids = stage5_database(tmp_path, 1)
    profiles = ProfileRepository(path)
    cur_fact = profiles.current_fact()
    saved_fact, _ = profiles.publish_fact(facts, selection, {}, cur_fact["id"])
    prefs = profiles.current_preference()["payload"]
    prefs["cities"] = ["北京-HIDDEN-PREF"]
    prefs["salary_min_k"] = 30
    prefs["salary_max_k"] = 50
    prefs["salary_range"] = "30-50K-HIDDEN"
    from backend.profiles.schemas import JobPreferences
    profiles.save_preference(JobPreferences.model_validate(prefs), profiles.current_preference()["id"])

    review_id = None
    if with_review:
        from backend.db import transaction
        from backend.reviews.input_builder import sha256_text
        from backend.reviews.policy import DEFAULT_POLICY
        with transaction(path) as cx:
            pol_raw = canonical_json(DEFAULT_POLICY)
            cx.execute(
                "INSERT OR IGNORE INTO scoring_policy_versions(id,schema_version,payload_json,payload_sha256,created_at) VALUES (?,?,?,?,?)",
                ("pol_v2", "scoring-policy-v2", pol_raw, sha256_text(pol_raw), "2026-11-29T00:00:00Z"),
            )
            cx.execute(
                "INSERT INTO review_batches(id,mode,selection_snapshot_json,selection_snapshot_sha256,concurrency_limit,status,reasoning_effort,auto_generate_greetings,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                ("review-batch-1", "fake", "[]", sha256_text("[]"), 1, "completed", "high", 0, "2026-11-29T00:00:00Z"),
            )
            job_row = cx.execute(
                "SELECT current_detail_version_id, current_preparation_id FROM jobs WHERE id=?",
                (job_ids[0],),
            ).fetchone()
            in_raw = canonical_json({"test": True})
            out_raw = canonical_json({"ok": True})
            cx.execute(
                "INSERT INTO review_items(batch_id,job_id,preparation_id,detail_version_id,fact_version_id,preference_version_id,"
                "starting_policy_id,completion_policy_id,reviewer_contract_version,input_schema_version,output_schema_version,"
                "prompt_sha256,validation_version,input_payload_json,input_sha256,status,"
                "core_responsibility_match,transferable_capability,hard_requirements_match,tools_industry_match,base_score,primary_reason,role_summary,output_sha256,created_at,finished_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "review-batch-1", job_ids[0], job_row["current_preparation_id"], job_row["current_detail_version_id"], saved_fact["id"], profiles.current_preference()["id"],
                    "pol_v2", "pol_v2", "review-v2", "job-fit-review-input-v2", "job-fit-review-v2",
                    "0" * 64, "validation-v2", in_raw, sha256_text(in_raw), "success",
                    40, 22, 14, 13, 89, "高并发FastAPI与SQLite优化高度匹配，少量前后端协同可迁移。", "后端平台与并发接口负责人", sha256_text(out_raw), "2026-11-29T00:00:00Z", "2026-11-29T00:00:00Z",
                ),
            )
            review_id = cx.execute("SELECT last_insert_rowid()").fetchone()[0]
    repo = MaterialRepository(path)
    row = repo.create_request(job_ids[0], review_id, "您好风格", mode="production")
    return path, repo, row


def _selection_fitting_or_exceeding(facts: CandidateFacts, *, target_pages: str, fixed_all: bool) -> ResumeSelection:
    sel = ResumeSelection.model_validate({
        "projects": [
            {
                "id": "p_1",
                "fixed": True,
                "fixed_content_ids": ["p1_stack", "p1_1"] + (["p1_2", "p1_3"] if fixed_all else []),
                "candidate_content_ids": [] if fixed_all else ["p1_2", "p1_3"],
                "item_display_count": 4,
            },
            {
                "id": "p_2",
                "fixed": fixed_all,
                "fixed_content_ids": ["p2_stack", "p2_1", "p2_2"] if fixed_all else [],
                "candidate_content_ids": [] if fixed_all else ["p2_stack", "p2_1", "p2_2"],
                "item_display_count": 3,
            },
        ],
        "fixed_skill_ids": ["sk_1"] + (["sk_2", "sk_3", "sk_4"] if fixed_all else []),
        "candidate_skill_ids": [] if fixed_all else ["sk_2", "sk_3", "sk_4"],
        "work_experiences": [
            {
                "id": "w_1",
                "fixed": True,
                "fixed_content_ids": ["w1_ov1", "w1_m1"] + (["w1_ov2", "w1_m2", "w1_s1", "w1_s2"] if fixed_all else []),
                "candidate_content_ids": [] if fixed_all else ["w1_ov2", "w1_m2", "w1_s1", "w1_s2"],
                "item_display_count": 2,
                "group_selections": [
                    {"id": "g_main", "fixed": True, "item_display_count": 2},
                    {"id": "g_sub", "fixed": fixed_all, "item_display_count": 2},
                ],
            },
            {
                "id": "w_2",
                "fixed": fixed_all,
                "fixed_content_ids": ["w2_1", "w2_2"] if fixed_all else [],
                "candidate_content_ids": [] if fixed_all else ["w2_1", "w2_2"],
                "item_display_count": 2,
            },
        ],
        "project_display_count": 2,
        "project_item_display_count": 4,
        "skill_display_count": 4,
        "work_item_display_count": 4,
        "display_counts_confirmed": True,
        "target_pages": target_pages,
        "work_subproject_order_mode": "chronological",
    })
    return sel


def test_5_layer_prefix_short_ids_field_purity_and_prefix_stability(tmp_path):
    facts = _sample_facts()
    sel = _selection_fitting_or_exceeding(facts, target_pages="1", fixed_all=False)
    _, _, row = _setup_workspace(tmp_path, facts, sel, with_review=True)
    frozen = row["frozen_input"]

    payload, id_maps = build_resume_model_payload(frozen, current_year_month="2026-11")
    assert list(payload) == ["candidate_facts", "preferences", "job"]
    pref_keys = list(payload["preferences"])
    assert pref_keys[-1] == "current_year_month" and payload["preferences"]["current_year_month"] == "2026-11"
    for forbidden in ("cities", "salary_range", "salary_min_k", "salary_max_k"):
        assert forbidden not in payload["preferences"]

    cf = payload["candidate_facts"]
    assert cf["skills"][0] == {"id": "S1", "role": "固定必选", "text": facts.skills[0].text}
    assert cf["skills"][1]["role"] == "候选"
    assert cf["projects"][0]["id"] == "P1" and cf["projects"][0]["role"] == "固定必选"
    assert cf["projects"][0]["items"][0] == {"id": "P1-1", "role": "固定必选", "text": facts.projects[0].content[0].text}
    assert cf["projects"][0]["items"][2]["role"] == "候选"
    assert cf["work_experiences"][0]["id"] == "W1" and cf["work_experiences"][0]["items"][2]["subproject"] == "智能工作台核心链路"

    assert "screening_conclusion" in payload["job"]
    assert payload["job"]["screening_conclusion"]["base_score"] == 89

    user_msg = build_resume_user_message(payload)
    assert "<resume_selection_input>" in user_msg and "</resume_selection_input>" in user_msg
    for secret in ("sha256", "iVBOR", "b_name", "p1_stack", "北京-HIDDEN-PREF", "30-50K-HIDDEN", "job_ref", "b" * 32):
        assert secret not in user_msg

    # Changing only the job description / screening conclusion preserves the prefix bytes up to job!
    frozen2 = deepcopy(frozen)
    frozen2["jd"]["duties"] = ["CHANGED DUTY ONLY"]
    payload2, _ = build_resume_model_payload(frozen2, current_year_month="2026-11")
    msg2 = build_resume_user_message(payload2)
    cut1 = user_msg.index('"job":{')
    cut2 = msg2.index('"job":{')
    assert cut1 == cut2 and user_msg[:cut1] == msg2[:cut2]


def test_plan1_priority_tiers_injection_truth_table(tmp_path):
    facts = _sample_facts()

    # 1. Fixed fits + max > 1p + non-fixed candidates -> inject_priority_tiers = True
    sel_split = _selection_fitting_or_exceeding(facts, target_pages="1", fixed_all=False)
    _, _, row_split = _setup_workspace(tmp_path / "split", facts, sel_split)
    bounds_split = estimate_resume_page_bounds(row_split["frozen_input"])
    assert not bounds_split["fixed_exceeds_target"]
    assert bounds_split["max_exceeds_target"]
    assert bounds_split["has_non_fixed_candidates"]
    assert bounds_split["inject_priority_tiers"] is True
    sys_split = build_resume_system_prompt_for_payload(build_resume_model_payload(row_split["frozen_input"])[0])
    assert "跨栏目重要度分档" in sys_split and "priority_tiers" in sys_split

    # 2. Plan 1 core: fixed items alone already exceed 1 page -> fixed_exceeds_target = True -> skip priority_tiers!
    facts_heavy = facts.model_copy(deep=True)
    for item in facts_heavy.work_experiences[1].content:
        item.text += "；主导跨部门对账链路重构、压测基线建设与全量自动化回归保障实施。"
    for item in facts_heavy.projects[1].content[1:]:
        item.text += "；覆盖多租户审批流引擎、精细化权限矩阵设计与异步审计日志落库。"
    sel_fixed_heavy = _selection_fitting_or_exceeding(facts_heavy, target_pages="1", fixed_all=True)
    # Give 1 tiny candidate item so only fixed_exceeds_target gates it
    sel_fixed_heavy.candidate_skill_ids = ["sk_4"]
    sel_fixed_heavy.fixed_skill_ids = ["sk_1", "sk_2", "sk_3"]
    _, _, row_heavy = _setup_workspace(tmp_path / "heavy", facts_heavy, sel_fixed_heavy)
    bounds_heavy = estimate_resume_page_bounds(row_heavy["frozen_input"])
    assert bounds_heavy["fixed_exceeds_target"] is True
    assert bounds_heavy["inject_priority_tiers"] is False
    sys_heavy = build_resume_system_prompt_for_payload(build_resume_model_payload(row_heavy["frozen_input"])[0])
    assert "跨栏目重要度分档" not in sys_heavy and "priority_tiers" not in sys_heavy

    # 3. Target = auto -> skip priority_tiers
    sel_auto = _selection_fitting_or_exceeding(facts, target_pages="auto", fixed_all=False)
    _, _, row_auto = _setup_workspace(tmp_path / "auto", facts, sel_auto)
    assert estimate_resume_page_bounds(row_auto["frozen_input"])["inject_priority_tiers"] is False


@pytest.fixture
def short_tmp():
    raw_base = os.environ.get("JOB_WORKBENCH_TASK_ROOT")
    base = Path(raw_base) if raw_base else (PROJECT_ROOT / "work" / "_pytest_short")
    if not base.is_absolute():
        base = PROJECT_ROOT / base
    base = base.resolve()
    if not base.is_relative_to(PROJECT_ROOT):
        base = PROJECT_ROOT / "work" / "_pytest_short"
    base.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="bf_", dir=str(base)))
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_high_then_1x_low_pinpoint_correction_without_raw_draft_echo_and_duplicate_key_reject(short_tmp):
    facts = _sample_facts()
    sel = _selection_fitting_or_exceeding(facts, target_pages="1", fixed_all=False)
    _, repo, row = _setup_workspace(short_tmp, facts, sel)
    frozen = row["frozen_input"]

    # Reject duplicate JSON keys cleanly
    _, id_maps = build_resume_model_payload(frozen)
    dup_json = '{"schema_version":"job-resume-selection-v2","schema_version":"job-resume-selection-v2"}'
    with pytest.raises(ContractError, match="INVALID_JSON"):
        validate_resume_only(dup_json, frozen, id_maps, inject_priority_tiers=True)

    payload, _ = build_resume_model_payload(frozen)
    good_raw = FixtureMaterialAdapter().generate(
        MaterialInvocation(build_resume_system_prompt_for_payload(payload), build_resume_user_message(payload), payload, flags=resume_prompt_flags(payload), stage="material")
    )
    bad = json.loads(good_raw)
    # Remove fixed item W1-3 (which is w1_m1!) and put invalid text
    bad["work_content_ids"]["W1"].remove("W1-3")
    bad["skill_ids"].append("RAW-SENTINEL-DO-NOT-ECHO")

    calls = []

    class StubProvider:
        def invoke(self, system, user, correction=None, **kwargs):
            calls.append({"effort": kwargs.get("reasoning_effort"), "correction": correction})
            if len(calls) == 1:
                return canonical_json(bad)
            return good_raw

    obs = RuntimeObservability(short_tmp / "runtime", retention_days=14)
    service = MaterialService(repo, None, DeepSeekMaterialAdapter(StubProvider()), observability=obs)
    choice, tiers, _, corr_count, errors = service._invoke(frozen, row["id"])
    assert choice is not None and tiers is not None and corr_count == 1 and errors == []
    assert calls[0]["effort"] == "high" and calls[0]["correction"] is None
    assert calls[1]["effort"] == "low"
    corr_msg = calls[1]["correction"]
    assert "W1" in corr_msg and "W1-3" in corr_msg
    assert "RAW-SENTINEL-DO-NOT-ECHO" not in corr_msg  # Prefix cache preserved; bad draft not echoed!


def test_zero_token_page_fit_progressive_pruning_locks_parent_cleanup_and_telemetry(short_tmp, monkeypatch):
    facts = _sample_facts()
    sel = _selection_fitting_or_exceeding(facts, target_pages="1", fixed_all=False)
    _, repo, row = _setup_workspace(short_tmp, facts, sel)
    frozen = row["frozen_input"]
    payload, id_maps = build_resume_model_payload(frozen)

    valid_json = {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "project_ids": ["P1", "P2"],
        "project_content_ids": {
            "P1": ["P1-1", "P1-2", "P1-3", "P1-4"],
            "P2": ["P2-1", "P2-2", "P2-3"],
        },
        "skill_ids": ["S1", "S2", "S3", "S4"],
        "work_content_ids": {
            "W1": ["W1-1", "W1-2", "W1-3", "W1-4", "W1-5", "W1-6"],
            "W2": ["W2-1", "W2-2"],
        },
        "priority_tiers": {
            # p1_stack is fixed & auto-kept; non-fixed selected leaves must be covered:
            "high": ["S2", "P1-3", "W1-4"],
            "medium": ["S3", "P2-2", "W2-1"],
            # Notice P2-1 is p2_stack (non-fixed parent tech stack!), P2-3 & P1-4 & S4 & W1-6 & W2-2 are low!
            "low": ["W1-2", "W1-6", "S4", "P1-4", "P2-1", "P2-2", "P2-3", "W2-2"],
        },
    }
    # Fix duplicate P2-2 in medium vs low cleanly: keep P2-2 in medium only
    valid_json["priority_tiers"]["low"] = ["W1-2", "W1-5", "W1-6", "S4", "P1-4", "P2-3", "W2-2"]

    class PageFitRenderer:
        def __init__(self, root: Path):
            self.root = root
            self.root.mkdir(parents=True, exist_ok=True)
            self.measured = []

        @staticmethod
        def _count_pages(content, layout):
            # Count total rendered blocks/items; fit into 1 page once total bullets + headings <= 10 items under floor layout.
            bullets = len(content["skills"]) + sum(len(p["content"]) for p in content["projects"]) + sum(len(w["content"]) for w in content["work_experiences"])
            if layout == TIGHTENING_LADDER[-1]:
                return 1 if bullets <= 10 else 2
            return 2

        def render(self, request_id, version_id, content, layout):
            d = self.root / request_id / version_id
            d.mkdir(parents=True, exist_ok=True)
            pages = self._count_pages(content, layout)
            return {
                "html": {"path": str(d / "resume.html"), "bytes": 1, "sha256": "0" * 64},
                "pdf": {"path": str(d / "resume.pdf"), "bytes": 1, "sha256": "0" * 64, "page_count": pages, "last_page_fill_ratio": 0.85},
                "pages": [{"page": 1, "path": str(d / "page-1.png"), "bytes": 1, "sha256": "0" * 64}],
            }

        def measure_pdf(self, request_id, content, layout):
            pages = self._count_pages(content, layout)
            self.measured.append((pages, sum(len(p["content"]) for p in content["projects"]) + len(content["skills"])))
            return pages, 0.85

    class StubProvider:
        calls = 0

        def invoke(self, *args, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return canonical_json(valid_json)
            return canonical_json({"schema_version": "job-greeting-v2", "text": "您好，曾负责后端并发接口与SQLite落地，期待交流。", "evidence_ids": ["S1"]})

    obs = RuntimeObservability(short_tmp / "obs", retention_days=14)
    renderer = PageFitRenderer(short_tmp / "materials")
    provider = StubProvider()
    service = MaterialService(repo, renderer, DeepSeekMaterialAdapter(provider), mode="production", observability=obs)
    monkeypatch.setattr(service, "cleanup_job", lambda _: None)
    service._execute(repo.claim_next())
    done = repo.request(row["id"])
    assert done["status"] == "completed" and provider.calls == 2, done["error_code"]
    res = done["resume_versions"][-1]
    pf = res["artifact"]["page_fit"]
    assert pf["status"] == "auto_tightened" and pf["actual_pages"] == 1
    assert pf["applied_layout"] == TIGHTENING_LADDER[-1]
    assert pf["trimmed_count"] >= 5 and len(pf["pruned_items"]) == pf["trimmed_count"]
    pruned_shorts = [item["short_id"] for item in pf["pruned_items"]]
    # Low tail is pruned before medium/high; dropping P2-3 leaves < 2 items so candidate P2 whole-block drops!
    assert "W2-2" in pruned_shorts and "P2" in pruned_shorts and "g_sub" in pruned_shorts
    assert "p_2" not in [p["id"] for p in res["content"]["projects"]]
    assert "S2" not in pruned_shorts and "P1-3" not in pruned_shorts and "W1-4" not in pruned_shorts
    assert "S1" not in pruned_shorts and "P1-1" not in pruned_shorts and "W1-3" not in pruned_shorts
    # Non-fixed P2 once all non-stack items pruned must NOT leave orphan empty P2 or tech-stack-only P2!
    content_pids = [p["id"] for p in res["content"]["projects"]]
    for p in res["content"]["projects"]:
        if not next(ps for ps in sel.projects if ps.id == p["id"]).fixed:
            non_stack = [x for x in p["content"] if x["id"] not in frozen["template_project_tech_stack_ids"].get(p["id"], [])]
            assert len(non_stack) >= 1
    assert "p_1" in content_pids

    log_lines = (short_tmp / "obs" / "logs" / "runtime-events.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in log_lines if json.loads(line)["event"] == "page_fit_trim"]
    assert len(events) == 1
    assert events[0]["trimmed_count"] == pf["trimmed_count"]
    assert events[0]["trimmed_short_ids"] == pruned_shorts


@pytest.mark.slow
def test_real_chromium_pdf_page_fit_prunes_overflow_to_1_page(short_tmp, monkeypatch):
    facts = _sample_facts()
    # Inflate non-fixed candidate bullets so standard & mild compact exceed 1 real A4 page while fixed alone < 1 page.
    for i in range(5):
        facts.projects[1].content.append(
            TextFact(
                id=f"p2_x{i}",
                text=f"TEST ONLY 候选扩展模块{i}：负责高可用异步队列监控指标采集与跨节点分布式调度落地实施细节汇报，实现全链路耗时的精准统计与告警。",
                source=_src(),
            )
        )
    sel = _selection_fitting_or_exceeding(facts, target_pages="1", fixed_all=False)
    sel.projects[1].candidate_content_ids.extend([f"p2_x{i}" for i in range(5)])
    sel.projects[1].item_display_count = 8
    sel.project_item_display_count = 8

    _, repo, row = _setup_workspace(short_tmp, facts, sel)
    provider = StubProvider_Single(
        BuildFixture(row["frozen_input"])
    )
    service = MaterialService(repo, _build_renderer(short_tmp), DeepSeekMaterialAdapter(provider), mode="production")
    monkeypatch.setattr(service, "cleanup_job", lambda _: None)
    service._execute(repo.claim_next())
    done = repo.request(row["id"])
    assert done["status"] == "completed", done["error_code"]
    res = done["resume_versions"][-1]
    pf = res["artifact"]["page_fit"]
    assert pf["target_pages"] == "1" and pf["actual_pages"] == 1
    assert pf["status"] == "auto_tightened" and pf["trimmed_count"] >= 1
    assert len(pf["pruned_items"]) == pf["trimmed_count"]
    # Real PDF text must still contain all 100% fixed items.
    extracted = subprocess.run(
        [str(POPPLER / "pdftotext.exe"), "-enc", "UTF-8", str(service.download_path(res["id"], "pdf")), "-"],
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8")
    compact = "".join(extracted.split())
    assert "设计并发限流" in compact and "实现简历原文无改写锚点校验" in compact


def BuildFixture(frozen):
    payload, _ = build_resume_model_payload(frozen)
    sys_prompt = build_resume_system_prompt_for_payload(payload)
    usr_msg = build_resume_user_message(payload)
    raw_resume = FixtureMaterialAdapter().generate(
        MaterialInvocation(sys_prompt, usr_msg, payload, flags=resume_prompt_flags(payload), stage="material")
    )
    raw_greet = canonical_json({"schema_version": "job-greeting-v2", "text": "您好，曾在实战中参与 Python / FastAPI 高并发接口设计研发与交付，期望交流。", "evidence_ids": ["S1"]})
    return [json.loads(raw_resume), json.loads(raw_greet)]


class StubProvider_Single:
    def __init__(self, items):
        self.items = iter(items)

    def invoke(self, *args, **kwargs):
        return canonical_json(next(self.items))


def test_option_b_removes_legacy_pdf_original_endpoints_and_schemas(tmp_path):
    db_path = tmp_path / "runtime" / "optb.sqlite3"
    initialize_database(db_path)
    repo = ProfileRepository(db_path)
    manager = ImportManager(tmp_path / "imports", POPPLER / "pdftotext.exe")
    app = FastAPI()
    security = LocalSecurity.create()
    app.add_middleware(LocalSecurityMiddleware, security=security)
    app.state.profile_service = ProfileService(repo, manager)
    app.include_router(profile_router)
    app.add_exception_handler(RequestValidationError, validation_handler)
    app.add_exception_handler(ApiProblem, api_problem_handler)
    headers = {"X-Session-Token": security.session_token, "Origin": "http://testserver"}
    with TestClient(app, headers=headers) as client:
        assert client.post("/api/candidate/pdf-documents/preview", json={}).status_code == 404
        assert client.post("/api/candidate/pdf-documents/confirm", json={}).status_code == 404

        raw = b"TEST ONLY md"
        intent = client.post("/api/candidate/import-intents", json={"filename": "a.md", "size": len(raw)}).json()["intent_token"]
        bad_flow = client.post("/api/candidate/import-previews", json={
            "intent_token": intent,
            "filename": "a.md",
            "content_base64": base64.b64encode(raw).decode(),
            "flow": "source_original",
        })
        assert bad_flow.status_code == 422

        facts = CandidateFacts().model_dump(mode="json")
        bad_fact = client.post("/api/candidate/facts", json={
            "payload": {**facts, "source_document": {"document_id": "a" * 32, "source_sha256": "b" * 64, "structure_sha256": "c" * 64}},
        })
        assert bad_fact.status_code == 422
        bad_repl = client.post("/api/candidate/facts", json={"payload": facts, "paragraph_replacements": []})
        assert bad_repl.status_code == 422


@pytest.mark.slow
def test_resume_only_reflow_and_source_order_skip_greeting_cleanly(short_tmp, monkeypatch):
    from backend.db import transaction
    from backend.materials.materializer import content_choice

    facts = _sample_facts()
    sel = _selection_fitting_or_exceeding(facts, target_pages="1", fixed_all=False)
    db_path, repo, seed_row = _setup_workspace(short_tmp, facts, sel)
    with transaction(db_path) as cx:
        cx.execute("DELETE FROM material_requests WHERE id=?", (seed_row["id"],))
    resume_only = repo.create_request(
        seed_row["job_id"],
        seed_row["review_item_id"],
        "您好风格",
        mode="fake",
        request_kind="resume",
    )
    service = MaterialService(repo, _build_renderer(short_tmp), FixtureMaterialAdapter(), mode="fixture")
    monkeypatch.setattr(service, "start", lambda: None)
    monkeypatch.setattr(service, "cleanup_job", lambda _: None)

    service._execute(repo.claim_next())
    done1 = repo.request(resume_only["id"])
    assert done1["status"] == "completed"
    assert done1["request_kind"] == "resume" and done1["greeting_status"] == "skipped" and done1["error_code"] == ""
    res1 = done1["resume_versions"][-1]

    reflow_req = service.reflow(res1["id"], res1["id"], {"font_size_px": 12.0, "line_height": 1.32, "page_margin_mm": 12})
    service._execute(repo.claim_next())
    done2 = repo.request(reflow_req["id"])
    assert done2["status"] == "completed"
    assert done2["request_kind"] == "resume" and done2["greeting_status"] == "skipped" and done2["error_code"] == ""
    res2 = done2["resume_versions"][-1]

    order = content_choice(res2["content"]).model_dump()
    order["skill_ids"].reverse()
    order_req = service.source_order(res2["id"], res2["id"], order)
    service._execute(repo.claim_next())
    done3 = repo.request(order_req["id"])
    assert done3["status"] == "completed"
    assert done3["request_kind"] == "resume" and done3["greeting_status"] == "skipped" and done3["error_code"] == ""
    assert [s["id"] for s in done3["resume_versions"][-1]["content"]["skills"]] == order["skill_ids"]


def test_fixed_work_subproject_with_candidate_only_bullets_preserved(short_tmp):
    from backend.materials.contract import ResumeChoice
    from backend.materials.materializer import materialize_resume
    from backend.materials.page_fit import _locked_ids_for_choice, run_page_fit
    from backend.materials.project_order import normalize_project_order

    facts = _sample_facts()
    sel = _selection_fitting_or_exceeding(facts, target_pages="1", fixed_all=False)
    sel = ResumeSelection.model_validate({
        **sel.model_dump(),
        "work_experiences": [
            {
                "id": "w_1",
                "fixed": True,
                "fixed_content_ids": ["w1_ov1"],
                "candidate_content_ids": ["w1_ov2", "w1_m1", "w1_m2", "w1_s1", "w1_s2"],
                "item_display_count": 2,
                "group_selections": [
                    {"id": "g_main", "fixed": True, "item_display_count": 2},
                    {"id": "g_sub", "fixed": False, "item_display_count": 2},
                ],
            },
            sel.work_experiences[1].model_dump(),
        ],
    })
    _, _, row = _setup_workspace(short_tmp, facts, sel)
    frozen = row["frozen_input"]

    # 1. Input builder labels fixed=True subproject as "固定必选" even when its bullets are all candidates.
    payload, id_maps = build_resume_model_payload(frozen)
    w1_entry = next(w for w in payload["candidate_facts"]["work_experiences"] if w["id"] == "W1")
    main_sub = next(sp for sp in w1_entry["subprojects"] if sp["title"] == "智能工作台核心链路")
    assert main_sub["role"] == "固定必选"

    # 2. estimate_resume_page_bounds accounts for fixed subproject min pages when group_selections has fixed=True.
    bounds_with_fixed = estimate_resume_page_bounds(frozen)
    frozen_unfixed = deepcopy(frozen)
    frozen_unfixed["resume_selection"]["work_experiences"][0]["group_selections"][0]["fixed"] = False
    bounds_without_fixed = estimate_resume_page_bounds(frozen_unfixed)
    assert bounds_with_fixed["min_pages"] > bounds_without_fixed["min_pages"]

    # 3. validate_resume_only gives pinpoint Chinese message when a fixed subproject has 0 selected bullets.
    uuid_to_short = id_maps["uuid_to_short"]
    bad_draft = canonical_json({
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "project_ids": ["P1"],
        "project_content_ids": {"P1": ["P1-1", "P1-2"]},
        "skill_ids": ["S1"],
        "work_content_ids": {"W1": ["W1-1"]},
    })
    with pytest.raises(ContractError) as exc_info:
        validate_resume_only(bad_draft, frozen, id_maps=id_maps, inject_priority_tiers=False)
    assert any("存在固定必选子项目未选任何要点" in msg for msg in exc_info.value.error_messages)

    # 4. _locked_ids_for_choice and run_page_fit keep at least 1 bullet of fixed g_main under low-priority pruning.
    full_choice = ResumeChoice(
        project_ids=["p_1"],
        project_content_ids={"p_1": ["p1_stack", "p1_1"]},
        skill_ids=["sk_1"],
        work_content_ids={"w_1": ["w1_ov1", "w1_m1", "w1_m2", "w1_s1"]},
    )
    single_g_main_choice = ResumeChoice(
        project_ids=["p_1"],
        project_content_ids={"p_1": ["p1_stack", "p1_1"]},
        skill_ids=["sk_1"],
        work_content_ids={"w_1": ["w1_ov1", "w1_m1"]},
    )
    _, _, locked_work = _locked_ids_for_choice(single_g_main_choice, frozen)
    assert "w1_m1" in locked_work

    class AlwaysTwoUntilOneGroupRenderer:
        def __init__(self, root: Path):
            self.root = root
            self.root.mkdir(parents=True, exist_ok=True)

        @staticmethod
        def _count(content):
            w1_len = len(content["work_experiences"][0]["content"])
            return 1 if w1_len <= 2 else 2

        def render(self, request_id, version_id, content, layout):
            d = self.root / request_id / version_id
            d.mkdir(parents=True, exist_ok=True)
            pages = self._count(content)
            return {
                "html": {"path": str(d / "resume.html"), "bytes": 1, "sha256": "0" * 64},
                "pdf": {"path": str(d / "resume.pdf"), "bytes": 1, "sha256": "0" * 64, "page_count": pages, "last_page_fill_ratio": 0.8},
                "pages": [{"page": 1, "path": str(d / "page-1.png"), "bytes": 1, "sha256": "0" * 64}],
            }

        def measure_pdf(self, request_id, content, layout):
            return self._count(content), 0.8

    content = normalize_project_order(materialize_resume(frozen, full_choice), frozen)
    _, final_content, artifact = run_page_fit(
        AlwaysTwoUntilOneGroupRenderer(short_tmp / "mat_sub"),
        "req_sub_lock",
        "res_sub_init",
        content,
        full_choice,
        frozen,
        {"font_size_px": 13.0, "line_height": 1.38, "page_margin_mm": 12},
        priority_tiers={
            "high": [],
            "medium": [],
            "low": ["w1_m1", "w1_m2", "w1_s1"],
        },
        short_label=id_maps["short_label"],
    )
    remaining_w1 = [item["id"] for item in final_content["work_experiences"][0]["content"]]
    assert len([cid for cid in remaining_w1 if cid in {"w1_m1", "w1_m2"}]) == 1
    assert "w1_s1" not in remaining_w1
    assert artifact["page_fit"]["pruned_items"]


def test_role_labels_prompt_4_tiers_and_fixed_min_items_zero(tmp_path):
    facts = _sample_facts()
    sel = ResumeSelection.model_validate({
        **_selection_fitting_or_exceeding(facts, target_pages="1", fixed_all=False).model_dump(),
        "fixed_min_items": 0,
        "projects": [
            {"id": "p_1", "fixed": True, "fixed_content_ids": ["p1_stack", "p1_1"], "candidate_content_ids": ["p1_2", "p1_3"], "item_display_count": 4},
            {"id": "p_2", "fixed": False, "fixed_content_ids": ["p2_stack", "p2_1"], "candidate_content_ids": ["p2_2"], "item_display_count": 3},
        ],
        "work_experiences": [
            {
                "id": "w_1",
                "fixed": True,
                "fixed_content_ids": ["w1_ov1", "w1_s1"],
                "candidate_content_ids": ["w1_ov2", "w1_m1", "w1_m2", "w1_s2"],
                "item_display_count": 2,
                "group_selections": [
                    {"id": "g_main", "fixed": False, "item_display_count": 2},
                    {"id": "g_sub", "fixed": False, "item_display_count": 2},
                ],
            },
            {
                "id": "w_2",
                "fixed": False,
                "fixed_content_ids": ["w2_1"],
                "candidate_content_ids": ["w2_2"],
                "item_display_count": 2,
            },
        ],
    })
    _, _, row = _setup_workspace(tmp_path, facts, sel)
    frozen = row["frozen_input"]
    payload, _ = build_resume_model_payload(frozen, current_year_month="2026-12")
    pref_keys = list(payload["preferences"])
    assert pref_keys[-1] == "current_year_month"
    assert pref_keys.index("fixed_min_items") < pref_keys.index("current_year_month")
    assert pref_keys.index("candidate_entry_min_items") < pref_keys.index("current_year_month")
    assert payload["preferences"]["fixed_min_items"] == 0
    assert payload["preferences"]["candidate_entry_min_items"] == 2

    p2 = next(p for p in payload["candidate_facts"]["projects"] if p["id"] == "P2")
    assert p2["role"] == "候选"
    assert next(i for i in p2["items"] if i["id"] == "P2-2")["role"] == "入选该项时必带"

    w1 = next(w for w in payload["candidate_facts"]["work_experiences"] if w["id"] == "W1")
    assert next(i for i in w1["items"] if i["text"].startswith("实现多格式PDF解析"))["role"] == "入选该项时必带"
    w2 = next(w for w in payload["candidate_facts"]["work_experiences"] if w["id"] == "W2")
    assert w2["role"] == "候选"
    assert next(i for i in w2["items"] if i["id"] == "W2-1")["role"] == "入选该项时必带"

    sys_prompt = build_resume_system_prompt_for_payload(payload)
    assert "入选该项时必带" in sys_prompt
    assert "4 档 JD 相关性准入规则" in sys_prompt
    assert "保留所有与岗位相关或能体现通用实力的有价值候选项" not in sys_prompt
    assert "保底条数为 0（不限制）" in sys_prompt
    assert "low → medium → high" in sys_prompt

    # Conditional-fixed bullets on candidate project/company/subproject must NOT inflate min_pages
    bounds = estimate_resume_page_bounds(frozen)
    frozen_clean = deepcopy(frozen)
    frozen_clean["resume_selection"]["projects"][1]["fixed_content_ids"] = []
    frozen_clean["resume_selection"]["work_experiences"][0]["fixed_content_ids"] = ["w1_ov1"]
    frozen_clean["resume_selection"]["work_experiences"][1]["fixed_content_ids"] = []
    assert bounds["min_pages"] == estimate_resume_page_bounds(frozen_clean)["min_pages"]
    assert bounds["has_non_fixed_candidates"] is True


def test_ladder_margin_stop_high_tier_block_drop_and_session_reuse(short_tmp):
    from backend.materials.contract import ResumeChoice
    from backend.materials.materializer import materialize_resume
    from backend.materials.project_order import normalize_project_order

    facts = _sample_facts()
    sel = ResumeSelection.model_validate({
        **_selection_fitting_or_exceeding(facts, target_pages="1", fixed_all=False).model_dump(),
        "projects": [
            {"id": "p_1", "fixed": True, "fixed_content_ids": ["p1_stack", "p1_1"], "candidate_content_ids": ["p1_2", "p1_3"], "item_display_count": 4},
            {"id": "p_2", "fixed": False, "fixed_content_ids": ["p2_stack", "p2_1"], "candidate_content_ids": ["p2_2"], "item_display_count": 3},
        ],
        "work_experiences": [
            {
                "id": "w_1",
                "fixed": True,
                "fixed_content_ids": [],
                "candidate_content_ids": ["w1_m1", "w1_m2"],
                "item_display_count": 0,
                "group_selections": [
                    {"id": "g_main", "fixed": False, "item_display_count": 2},
                ],
            },
        ],
        "fixed_skill_ids": ["sk_1"],
        "candidate_skill_ids": [],
        "skill_display_count": 1,
    })
    _, _, row = _setup_workspace(short_tmp / "lad", facts, sel)
    frozen = row["frozen_input"]
    _, id_maps = build_resume_model_payload(frozen)

    choice = ResumeChoice(
        project_ids=["p_1", "p_2"],
        project_content_ids={"p_1": ["p1_stack", "p1_1"], "p_2": ["p2_stack", "p2_1", "p2_2"]},
        skill_ids=["sk_1"],
        work_content_ids={"w_1": ["w1_m1", "w1_m2"]},
    )
    content = normalize_project_order(materialize_resume(frozen, choice), frozen)

    # 1) Stops at margin-only step (12.0 / 1.42 / 8) with 0 deletions and reuses single session!
    class MarginOnlySessionRenderer:
        def __init__(self, root: Path):
            self.root = root
            self.root.mkdir(parents=True, exist_ok=True)
            self.session_opens = 0
            self.probes = 0

        def render(self, request_id, version_id, c, layout):
            d = self.root / request_id / version_id
            d.mkdir(parents=True, exist_ok=True)
            pages = 1 if layout.get("page_margin_mm", 11) <= 8 else 2
            return {
                "html": {"path": str(d / "resume.html"), "bytes": 1, "sha256": "0" * 64},
                "pdf": {"path": str(d / "resume.pdf"), "bytes": 1, "sha256": "0" * 64, "page_count": pages, "last_page_fill_ratio": 0.9},
                "pages": [{"page": 1, "path": str(d / "page-1.png"), "bytes": 1, "sha256": "0" * 64}],
            }

        def measure_session(self, request_id):
            outer = self

            class _Sess:
                def __enter__(self):
                    outer.session_opens += 1
                    return self

                def measure(self, c, layout):
                    outer.probes += 1
                    return (1 if layout.get("page_margin_mm", 11) <= 8 else 2), 0.9

                def __exit__(self, *args):
                    return None

            return _Sess()

    r_margin = MarginOnlySessionRenderer(short_tmp / "m_root")
    _, _, art_margin = run_page_fit(
        r_margin, "req_m", "res_m", content, choice, frozen,
        {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11},
        priority_tiers={"high": ["p2_2", "w1_m1", "w1_m2"], "medium": [], "low": []},
        short_label=id_maps["short_label"],
    )
    assert r_margin.session_opens == 1 and r_margin.probes == 1
    assert art_margin["page_fit"]["applied_layout"] == TIGHTENING_LADDER[0]
    assert art_margin["page_fit"]["trimmed_count"] == 0
    assert art_margin["page_fit"]["auto_tightened"] is True

    # 2) At floor layout, high-tier pruning triggers whole-block drop of candidate p_2 and candidate subproject g_main under fixed w_1 (keeping w_1: [])!
    class FloorDropRenderer:
        def __init__(self, root: Path):
            self.root = root
            self.root.mkdir(parents=True, exist_ok=True)
            self.session_opens = 0

        @staticmethod
        def _pages(c):
            has_p2 = any(p["id"] == "p_2" for p in c["projects"])
            has_w1_items = bool(c["work_experiences"][0]["content"])
            return 2 if (has_p2 or has_w1_items) else 1

        def render(self, request_id, version_id, c, layout):
            d = self.root / request_id / version_id
            d.mkdir(parents=True, exist_ok=True)
            return {
                "html": {"path": str(d / "resume.html"), "bytes": 1, "sha256": "0" * 64},
                "pdf": {"path": str(d / "resume.pdf"), "bytes": 1, "sha256": "0" * 64, "page_count": self._pages(c), "last_page_fill_ratio": 0.75},
                "pages": [{"page": 1, "path": str(d / "page-1.png"), "bytes": 1, "sha256": "0" * 64}],
            }

        def measure_session(self, request_id):
            outer = self

            class _Sess:
                def __enter__(self):
                    outer.session_opens += 1
                    return self

                def measure(self, c, layout):
                    return outer._pages(c), 0.75

                def __exit__(self, *args):
                    return None

            return _Sess()

    r_drop = FloorDropRenderer(short_tmp / "d_root")
    _, dropped_content, art_drop = run_page_fit(
        r_drop, "req_d", "res_d", content, choice, frozen,
        {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11},
        priority_tiers={"high": ["p2_2", "w1_m1", "w1_m2"], "medium": [], "low": []},
        short_label=id_maps["short_label"],
    )
    assert r_drop.session_opens == 1
    assert art_drop["page_fit"]["actual_pages"] == 1
    assert [p["id"] for p in dropped_content["projects"]] == ["p_1"]
    assert dropped_content["work_experiences"][0]["id"] == "w_1"
    assert dropped_content["work_experiences"][0]["content"] == []
    assert any("整段移出候选项目" in item["text"] for item in art_drop["page_fit"]["pruned_items"])
    assert any("整段移出候选子项目" in item["text"] for item in art_drop["page_fit"]["pruned_items"])


def test_source_order_whole_block_removal_and_post_apply_zero_token_undo_after_cleanup(short_tmp, monkeypatch):
    import hashlib
    from backend.materials.materializer import content_choice
    from backend.materials.repository import MaterialIntegrityError

    facts = _sample_facts()
    sel = _selection_fitting_or_exceeding(facts, target_pages="auto", fixed_all=False)
    _, repo, row = _setup_workspace(short_tmp, facts, sel)
    mat_root = short_tmp / "materials"

    class FakeRenderer:
        def __init__(self, root: Path):
            self.root = root

        def render(self, request_id, resume_id, c, layout):
            d = self.root / request_id / resume_id
            d.mkdir(parents=True, exist_ok=True)
            hb = canonical_json(c).encode()
            pb = b"%PDF-1.4\n"
            png = b"\x89PNG\r\n\x1a\n"
            (d / "resume.html").write_bytes(hb)
            (d / "resume.pdf").write_bytes(pb)
            (d / "page-1.png").write_bytes(png)
            return {
                "html": {"path": str(d / "resume.html"), "bytes": len(hb), "sha256": hashlib.sha256(hb).hexdigest()},
                "pdf": {"path": str(d / "resume.pdf"), "bytes": len(pb), "sha256": hashlib.sha256(pb).hexdigest(), "page_count": 1, "a4_points": [595.28, 841.89]},
                "pages": [{"page": 1, "path": str(d / "page-1.png"), "bytes": len(png), "sha256": hashlib.sha256(png).hexdigest()}],
            }

    service = MaterialService(repo, FakeRenderer(mat_root), FixtureMaterialAdapter(), mode="production")
    monkeypatch.setattr(service, "start", lambda: None)

    # Generate v1 (origin)
    service._execute(repo.claim_next())
    v1 = repo.request(row["id"])["resume_versions"][-1]
    origin_order = content_choice(v1["content"]).model_dump()

    # v2: remove entire project p_2 and entire work w_2
    order_v2 = deepcopy(origin_order)
    order_v2["project_ids"] = ["p_1"]
    order_v2["project_content_ids"] = {"p_1": order_v2["project_content_ids"]["p_1"]}
    order_v2["work_content_ids"] = {"w_1": order_v2["work_content_ids"]["w_1"]}
    req_v2 = service.source_order(v1["id"], v1["id"], order_v2)
    service._execute(repo.claim_next())
    v2 = repo.request(req_v2["id"])["resume_versions"][-1]
    assert [p["id"] for p in v2["content"]["projects"]] == ["p_1"]
    assert [w["id"] for w in v2["content"]["work_experiences"]] == ["w_1"]

    # Arbitrary unselected ID must STILL be rejected with SELECTED_SET_CHANGED
    bad_order = deepcopy(order_v2)
    bad_order["skill_ids"].append("sk_nonexistent")
    with pytest.raises(MaterialIntegrityError, match="SELECTED_SET_CHANGED"):
        service.source_order(v2["id"], v2["id"], bad_order)

    # v3: remove all remaining bullets from fixed w_1 (keeping [])
    order_v3 = deepcopy(order_v2)
    order_v3["work_content_ids"] = {"w_1": []}
    req_v3 = service.source_order(v2["id"], v2["id"], order_v3)
    service._execute(repo.claim_next())
    v3 = repo.request(req_v3["id"])["resume_versions"][-1]
    assert v3["content"]["work_experiences"][0]["content"] == []

    # Post-apply 0-Token undo directly back to v1 (origin) succeeds even after v1/v2 artifacts were cleaned!
    from backend.profiles.schemas import DEFAULT_SECTION_ORDER

    history = repo.history(row["job_id"])
    latest_req = history[0]
    assert [rv["id"] for rv in latest_req["resume_versions"]] == [v3["id"]]
    # v1 and v2 are cleaned and excluded from resume_versions, yet exposed via restore order fields.
    assert any(c["resume_version_id"] == v1["id"] and c["status"] == "cleaned" for r in history for c in r["artifact_cleanup"])
    assert latest_req["previous_resume_order"] == {**order_v2, "section_order": list(DEFAULT_SECTION_ORDER)}
    assert latest_req["origin_resume_order"] == {**origin_order, "section_order": list(DEFAULT_SECTION_ORDER)}
    # Previous requests with cleaned versions do NOT expose cleaned versions in resume_versions.
    assert repo.request(row["id"])["resume_versions"] == []

    # Calling source_order with previous_resume_order restores the removed project/work subproject via 0-Token local_reflow!
    restore_prev_req = service.source_order(v3["id"], v3["id"], latest_req["previous_resume_order"])
    service._execute(repo.claim_next())
    v4 = repo.request(restore_prev_req["id"])["resume_versions"][-1]
    assert content_choice(v4["content"]).model_dump() == order_v2

    # And restoring origin_resume_order directly from v4 restores v1 completely!
    latest_after_v4 = repo.history(row["job_id"])[0]
    assert latest_after_v4["origin_resume_order"] == {**origin_order, "section_order": list(DEFAULT_SECTION_ORDER)}
    undo_req = service.source_order(v4["id"], v4["id"], latest_after_v4["origin_resume_order"])
    service._execute(repo.claim_next())
    v5 = repo.request(undo_req["id"])["resume_versions"][-1]
    assert content_choice(v5["content"]).model_dump() == origin_order


def test_source_order_module_order_only_undo_restores_default_section_order(short_tmp, monkeypatch):
    import hashlib
    from backend.materials.materializer import content_choice
    from backend.profiles.schemas import DEFAULT_SECTION_ORDER

    facts = _sample_facts()
    sel = _selection_fitting_or_exceeding(facts, target_pages="auto", fixed_all=False)
    _, repo, row = _setup_workspace(short_tmp, facts, sel)
    mat_root = short_tmp / "materials"

    class FakeRenderer:
        def __init__(self, root: Path):
            self.root = root

        def render(self, request_id, resume_id, c, layout):
            d = self.root / request_id / resume_id
            d.mkdir(parents=True, exist_ok=True)
            hb = canonical_json(c).encode()
            pb = b"%PDF-1.4\n"
            png = b"\x89PNG\r\n\x1a\n"
            (d / "resume.html").write_bytes(hb)
            (d / "resume.pdf").write_bytes(pb)
            (d / "page-1.png").write_bytes(png)
            return {
                "html": {"path": str(d / "resume.html"), "bytes": len(hb), "sha256": hashlib.sha256(hb).hexdigest()},
                "pdf": {"path": str(d / "resume.pdf"), "bytes": len(pb), "sha256": hashlib.sha256(pb).hexdigest(), "page_count": 1, "a4_points": [595.28, 841.89]},
                "pages": [{"page": 1, "path": str(d / "page-1.png"), "bytes": len(png), "sha256": hashlib.sha256(png).hexdigest()}],
            }

    service = MaterialService(repo, FakeRenderer(mat_root), FixtureMaterialAdapter(), mode="production")
    monkeypatch.setattr(service, "start", lambda: None)

    # Generate v1 with default section_order (omitted in content_json for general-v1)
    service._execute(repo.claim_next())
    v1 = repo.request(row["id"])["resume_versions"][-1]
    assert "section_order" not in v1["content"]

    # v2: module-order-only reorder
    mutated_sections = ["projects", "work_experiences", "skills", "summary", "education", "certificates"]
    order_v2 = {
        **content_choice(v1["content"]).model_dump(),
        "section_order": mutated_sections,
    }
    req_v2 = service.source_order(v1["id"], v1["id"], order_v2)
    service._execute(repo.claim_next())
    v2 = repo.request(req_v2["id"])["resume_versions"][-1]
    assert v2["content"]["section_order"] == mutated_sections

    # v1 is cleaned and excluded from resume_versions, yet previous_resume_order explicitly carries DEFAULT_SECTION_ORDER
    history = repo.history(row["job_id"])
    latest_req = history[0]
    assert [rv["id"] for rv in latest_req["resume_versions"]] == [v2["id"]]
    assert any(c["resume_version_id"] == v1["id"] and c["status"] == "cleaned" for r in history for c in r["artifact_cleanup"])
    assert latest_req["previous_resume_order"]["section_order"] == list(DEFAULT_SECTION_ORDER)
    assert latest_req["origin_resume_order"]["section_order"] == list(DEFAULT_SECTION_ORDER)

    # Undoing using previous_resume_order restores v3 back to DEFAULT_SECTION_ORDER (omitted in general-v1 content)
    req_v3 = service.source_order(v2["id"], v2["id"], latest_req["previous_resume_order"])
    service._execute(repo.claim_next())
    v3 = repo.request(req_v3["id"])["resume_versions"][-1]
    assert v3["content"].get("section_order", list(DEFAULT_SECTION_ORDER)) == list(DEFAULT_SECTION_ORDER)
