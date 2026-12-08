"""Batch G acceptance tests: chronological resume normalization, error masking, page-fit calibration, city priority, and welfare rules."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from backend.collection import cities
from backend.materials.contract import ContractError, validate_resume_only
from backend.materials.generator import DeepSeekMaterialAdapter
from backend.model_provider import ModelProviderError
from backend.materials.input_builder import build_resume_model_payload
from backend.materials.page_fit import LINES_PER_PAGE, estimate_resume_page_bounds, estimate_text_lines
from backend.materials.prompts import OUTPUT_SCHEMA_VERSION
from backend.materials.repository import MaterialRepository
from backend.materials.service import MaterialService
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import CandidateFacts, ResumeSelection, candidate_selection_for_facts, canonical_json
from backend.reviews.contract import validate_review_response
from backend.reviews.prompts import build_system_prompt
from tests.support.review_fixtures import valid_response as valid_review_response
from tests.support.material_fixtures import stage5_database


def _src() -> dict[str, str]:
    return {"kind": "manual", "locator": "manual-editor"}


def _master_positive_work_facts() -> CandidateFacts:
    """Create facts where older subproject appears before newer subproject in master order."""
    return CandidateFacts.model_validate({
        "basic_info": [
            {"id": "b_name", "label": "姓名", "text": "TEST ONLY 才工", "source": _src()},
            {"id": "b_phone", "label": "手机", "text": "13800001234", "source": _src()},
        ],
        "summary": [{"id": "sum_1", "text": "TEST ONLY 八年后端架构与工程化交付经验。", "source": _src()}],
        "education": [{"id": "edu_1", "text": "TEST ONLY 示范大学 | 软件工程 本科 | 2014 - 2018", "source": _src()}],
        "certificates": [],
        "skills": [
            {"id": "sk_1", "text": "Python / FastAPI / AsyncIO 服务端开发", "source": _src()},
            {"id": "sk_2", "text": "PostgreSQL / SQLite 数据建模与性能调优", "source": _src()},
        ],
        "work_experiences": [
            {
                "id": "w_main",
                "company": "TEST ONLY 远航科技",
                "position": "后端技术专家",
                "time": "2021.03 - 至今",
                "source": _src(),
                "groups": [
                    {
                        "id": "g_older",
                        "title": "一代清结算平台",
                        "title_kind": "content",
                        "time": "2021.03 - 2023.02",
                        "tech_stack": "Python、PostgreSQL",
                        "source": _src(),
                    },
                    {
                        "id": "g_newer",
                        "title": "智能工作台核心引擎",
                        "title_kind": "content",
                        "time": "2023.04 - 至今",
                        "tech_stack": "Python、FastAPI、SQLite",
                        "source": _src(),
                    },
                ],
                "content": [
                    {"id": "w_ov_1", "text": "TEST ONLY 负责后端基础架构演进与团队工程规范落地。", "source": _src()},
                    {"id": "w_old_1", "text": "TEST ONLY 完成清结算账务对账核心链路研发。", "group_id": "g_older", "source": _src()},
                    {"id": "w_old_2", "text": "TEST ONLY 实现异步批处理补偿与异常告警机制。", "group_id": "g_older", "source": _src()},
                    {"id": "w_new_1", "text": "TEST ONLY 搭建低延迟 FastAPI 接口调度引擎。", "group_id": "g_newer", "source": _src()},
                    {"id": "w_new_2", "text": "TEST ONLY 优化 SQLite 事务锁竞争，吞吐提升 3 倍。", "group_id": "g_newer", "source": _src()},
                ],
            }
        ],
        "projects": [
            {
                "id": "p_1",
                "name": "TEST ONLY 开源规则引擎",
                "role": "核心作者",
                "time": "2024.01 - 2025.05",
                "source": _src(),
                "content": [
                    {"id": "p1_stack", "text": "技术栈：Python、FastAPI", "source": _src()},
                    {"id": "p1_1", "text": "TEST ONLY 设计可扩展规则编译与热更新机制。", "source": _src()},
                    {"id": "p1_2", "text": "TEST ONLY 编写全量单元测试与离线压测脚本。", "source": _src()},
                ],
            }
        ],
    })


def _setup_material_workspace(
    tmp_path: Path,
    facts: CandidateFacts,
    selection: ResumeSelection,
) -> tuple[MaterialRepository, dict]:
    db_path, job_ids = stage5_database(tmp_path, 1)
    profiles = ProfileRepository(db_path)
    profiles.publish_fact(facts, selection, {"kind": "manual"}, profiles.current_fact()["id"])
    repo = MaterialRepository(db_path)
    row = repo.create_request(job_ids[0], None, "您好风格", mode="production")
    return repo, row


def test_chronological_mode_accepts_and_normalizes_master_positive_order_and_preserves_within_group_order(tmp_path):
    facts = _master_positive_work_facts()
    sel = candidate_selection_for_facts(facts)
    sel.display_counts_confirmed = True
    sel.target_pages = "auto"
    sel.work_subproject_order_mode = "chronological"
    sel.projects[0].fixed = True
    sel.work_experiences[0].fixed = True
    sel.work_experiences[0].item_display_count = 1
    sel.work_experiences[0].group_selections[0].item_display_count = 2
    sel.work_experiences[0].group_selections[1].fixed = True
    sel.work_experiences[0].group_selections[1].item_display_count = 2

    repo, row = _setup_material_workspace(tmp_path / "chrono", facts, sel)
    frozen = repo.validate_frozen(row)
    payload, id_maps = build_resume_model_payload(frozen)

    # Short IDs stay stable in master order while input items are presented in reverse chronology.
    assert id_maps["short_to_uuid"]["W1-2"] == "w_old_1"
    assert id_maps["short_to_uuid"]["W1-4"] == "w_new_1"
    w1_input = payload["candidate_facts"]["work_experiences"][0]
    assert [sp["title"] for sp in w1_input["subprojects"]] == ["智能工作台核心引擎", "一代清结算平台"]
    assert [item["id"] for item in w1_input["items"]] == ["W1-1", "W1-4", "W1-5", "W1-2", "W1-3"]

    # LLM returns master positive group order (W1-2/W1-3 before W1-4/W1-5) AND custom within-group relevance order.
    llm_draft = {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "project_ids": ["P1"],
        "project_content_ids": {"P1": ["P1-3", "P1-2", "P1-1"]},
        "skill_ids": ["S1", "S2"],
        "work_content_ids": {"W1": ["W1-1", "W1-3", "W1-2", "W1-5", "W1-4"]},
    }
    choice, tiers = validate_resume_only(
        canonical_json(llm_draft),
        frozen,
        id_maps,
        inject_priority_tiers=False,
    )
    assert tiers is None
    # Group order normalized to reverse chronological (g_newer before g_older) while preserving within-group order!
    assert choice.work_content_ids["w_main"] == ["w_ov_1", "w_new_2", "w_new_1", "w_old_2", "w_old_1"]
    # Tech stack P1-1 normalized to front while preserving P1-3 before P1-2.
    assert choice.project_content_ids["p_1"] == ["p1_stack", "p1_2", "p1_1"]

    # Full MaterialService generation succeeds in 1 shot with master-order draft.
    greeting_draft = {
        "schema_version": "job-greeting-v2",
        "text": "八年 Python 与 FastAPI 后端架构实战，曾主导低延迟调度引擎与 SQLite 性能优化，方便聊聊岗位详情吗？",
        "evidence_ids": ["S1", "W1-4"],
    }

    class StubProvider:
        def __init__(self) -> None:
            self.calls = 0

        def invoke(self, *args, **kwargs):
            self.calls += 1
            return canonical_json(llm_draft if self.calls == 1 else greeting_draft)

    class StubRenderer:
        def render(self, request_id, version_id, content, layout):
            out = tmp_path / "mat" / request_id / version_id
            out.mkdir(parents=True, exist_ok=True)
            return {
                "html": {"path": str(out / "resume.html"), "bytes": 1, "sha256": "0" * 64},
                "pdf": {"path": str(out / "resume.pdf"), "bytes": 1, "sha256": "0" * 64, "page_count": 1, "last_page_fill_ratio": 0.72},
                "pages": [{"page": 1, "path": str(out / "page-1.png"), "bytes": 1, "sha256": "0" * 64}],
            }

    provider = StubProvider()
    service = MaterialService(repo, StubRenderer(), DeepSeekMaterialAdapter(provider), mode="production")
    service._execute(repo.claim_next())
    done = repo.request(row["id"])
    assert done["status"] == "completed" and provider.calls == 2
    rendered_work = done["resume_versions"][-1]["content"]["work_experiences"][0]
    assert [g["id"] for g in rendered_work["groups"]] == ["g_newer", "g_older"]
    assert [c["id"] for c in rendered_work["content"]] == ["w_ov_1", "w_new_2", "w_new_1", "w_old_2", "w_old_1"]

    # Relevance mode still enforces contiguous clustering.
    rel_sel = sel.model_copy(deep=True)
    rel_sel.work_subproject_order_mode = "relevance"
    rel_repo, rel_row = _setup_material_workspace(tmp_path / "rel", facts, rel_sel)
    rel_frozen = rel_repo.validate_frozen(rel_row)
    _, rel_maps = build_resume_model_payload(rel_frozen)
    interleaved = {**llm_draft, "work_content_ids": {"W1": ["W1-1", "W1-4", "W1-2", "W1-5"]}}
    with pytest.raises(ContractError) as exc_info:
        validate_resume_only(canonical_json(interleaved), rel_frozen, rel_maps, inject_priority_tiers=False)
    assert any("连续聚集" in msg for msg in exc_info.value.error_messages)


def test_invalid_work_id_fixed_subproject_non_bucket_priority_masking_and_provider_error(tmp_path):
    facts = _master_positive_work_facts()
    sel = candidate_selection_for_facts(facts)
    sel.display_counts_confirmed = True
    sel.target_pages = "auto"
    sel.projects[0].fixed = True
    sel.work_experiences[0].fixed = True
    sel.work_experiences[0].item_display_count = 1
    sel.work_experiences[0].group_selections[0].item_display_count = 2
    sel.work_experiences[0].group_selections[1].fixed = True
    sel.work_experiences[0].group_selections[1].item_display_count = 2

    repo, row = _setup_material_workspace(tmp_path / "err", facts, sel)
    frozen = repo.validate_frozen(row)
    _, id_maps = build_resume_model_payload(frozen)

    # 1. Hallucinated work item ID in per_bucket_mode raises ContractError (never uncaught KeyError).
    bad_id_draft = {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "project_ids": ["P1"],
        "project_content_ids": {"P1": ["P1-1", "P1-2"]},
        "skill_ids": ["S1"],
        "work_content_ids": {"W1": ["W1-1", "W1-4", "W1-999"]},
    }
    with pytest.raises(ContractError) as exc_info:
        validate_resume_only(canonical_json(bad_id_draft), frozen, id_maps, inject_priority_tiers=False)
    assert exc_info.value.codes == ["RESUME_SELECTION_INVALID"]
    assert any("W1-999" in msg for msg in exc_info.value.error_messages)

    # 2. Correction call ModelProviderError propagates real error code (not masked as MATERIAL_CORRECTION_REQUEST_FAILED).
    class TimeoutOnCorrectionProvider:
        def __init__(self) -> None:
            self.calls = 0

        def invoke(self, *args, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return canonical_json(bad_id_draft)
            raise ModelProviderError("MODEL_TIMEOUT", retryable=False, error_category="transient")

    service = MaterialService(repo, None, DeepSeekMaterialAdapter(TimeoutOnCorrectionProvider()), mode="production")
    with pytest.raises(ModelProviderError, match="MODEL_TIMEOUT"):
        service._invoke(frozen, row["id"])

    # 2b. End-to-end MaterialService._execute persists single error_code without duplicate or fallback codes.
    db_path_e2e, job_ids_e2e = stage5_database(tmp_path / "err_e2e", 2)
    profiles_e2e = ProfileRepository(db_path_e2e)
    profiles_e2e.publish_fact(facts, sel, {"kind": "manual"}, profiles_e2e.current_fact()["id"])
    repo_e2e = MaterialRepository(db_path_e2e)

    req_resume = repo_e2e.create_request(job_ids_e2e[0], None, "您好风格", mode="production", request_kind="resume")
    e2e_resume_service = MaterialService(
        repo_e2e,
        None,
        DeepSeekMaterialAdapter(TimeoutOnCorrectionProvider()),
        mode="production",
    )
    e2e_resume_service._execute(repo_e2e.claim_next())
    done_resume = repo_e2e.request(req_resume["id"])
    assert done_resume["status"] == "failed"
    assert done_resume["resume_status"] == "failed"
    assert done_resume["error_code"] == "MODEL_TIMEOUT"

    class GreetingTimeoutOnCorrectionProvider:
        def __init__(self) -> None:
            self.calls = 0

        def invoke(self, *args, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return canonical_json(
                    {"schema_version": "job-greeting-v2", "text": "您好，期待沟通。", "evidence_ids": ["S999"]}
                )
            raise ModelProviderError("MODEL_TIMEOUT", retryable=False, error_category="transient")

    req_greeting = repo_e2e.create_request(job_ids_e2e[1], None, "您好风格", mode="production", request_kind="greeting")
    e2e_greeting_service = MaterialService(
        repo_e2e,
        None,
        DeepSeekMaterialAdapter(GreetingTimeoutOnCorrectionProvider()),
        mode="production",
    )
    e2e_greeting_service._execute(repo_e2e.claim_next())
    done_greeting = repo_e2e.request(req_greeting["id"])
    assert done_greeting["status"] == "failed"
    assert done_greeting["greeting_status"] == "failed"
    assert done_greeting["error_code"] == "MODEL_TIMEOUT"

    # 3. Non-per-bucket mode with fixed group_selections emits pinpoint Chinese error when fixed subproject omitted.
    non_bucket_sel = sel.model_copy(deep=True)
    non_bucket_sel.work_experiences[0].item_display_count = None
    non_bucket_sel.work_experiences[0].group_selections[0].item_display_count = None
    non_bucket_sel.work_experiences[0].group_selections[1].item_display_count = None
    non_bucket_sel.work_item_display_count = 4
    nb_repo, nb_row = _setup_material_workspace(tmp_path / "nb", facts, non_bucket_sel)
    nb_frozen = nb_repo.validate_frozen(nb_row)
    _, nb_maps = build_resume_model_payload(nb_frozen)
    missing_fixed_group = {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "project_ids": ["P1"],
        "project_content_ids": {"P1": ["P1-1", "P1-2"]},
        "skill_ids": ["S1"],
        "work_content_ids": {"W1": ["W1-1", "W1-2"]},
    }
    with pytest.raises(ContractError) as nb_exc:
        validate_resume_only(canonical_json(missing_fixed_group), nb_frozen, nb_maps, inject_priority_tiers=False)
    assert any("存在固定必选子项目未选任何要点" in msg for msg in nb_exc.value.error_messages)

    # 4. Priority tiers pinpoint errors are validated before _validate_resume fallback.
    bad_tiers_draft = {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "project_ids": ["P1"],
        "project_content_ids": {"P1": ["P1-1", "P1-2", "P1-3"]},
        "skill_ids": ["S1", "S2"],
        "work_content_ids": {"W1": ["W1-1", "W1-4", "W1-5"]},
        "priority_tiers": {"high": ["S1"], "medium": [], "low": []},
    }
    with pytest.raises(ContractError) as tier_exc:
        validate_resume_only(canonical_json(bad_tiers_draft), frozen, id_maps, inject_priority_tiers=True)
    assert tier_exc.value.codes == ["RESUME_SELECTION_INVALID"]
    assert any("priority_tiers" in msg for msg in tier_exc.value.error_messages)


def test_calibrated_two_page_cn_en_estimate_soft_wrap_and_priority_tiers_trigger(tmp_path):
    # Soft-wrap CJK newlines are stripped and mixed ASCII uses 0.52 width under 45 chars/line.
    assert estimate_text_lines("负责高并发\n微服务架构设计\n与核心链路压测落地") == 1.0
    assert estimate_text_lines("Python / FastAPI / PostgreSQL / Docker / AsyncIO!!") == 1.0
    assert estimate_text_lines(
        "构建高并发 Python/FastAPI 微服务网关，实现分布式限流熔断与全链路异步日志采集平台，支撑核心业务平稳运行。"
    ) == 2.0
    assert LINES_PER_PAGE == 52.0

    # Realistic 2-page CN/EN full-selected resume (~95-105 effective lines -> 1.8 <= max_pages <= 2.2).
    facts = CandidateFacts.model_validate({
        "basic_info": [
            {"id": "b_name", "label": "姓名", "text": "TEST ONLY 张工程", "source": _src()},
            {"id": "b_phone", "label": "手机", "text": "13800001234", "source": _src()},
            {"id": "b_email", "label": "邮箱", "text": "zhang@test.local", "source": _src()},
        ],
        "summary": [
            {"id": "sum_1", "text": "7年全栈与 AI 工程研发经验，擅长 Python / FastAPI、TypeScript / Vue 3 与本地可控工作流引擎建设。", "source": _src()},
        ],
        "education": [
            {"id": "edu_1", "text": "TEST ONLY 示例理工大学 | 计算机科学与技术 本科 | 2015.09 - 2019.06", "source": _src()},
        ],
        "certificates": [
            {"id": "c_1", "text": "系统架构设计师", "source": _src()},
            {"id": "c_2", "text": "PMP", "source": _src()},
        ],
        "skills": [
            {"id": f"sk_{i}", "text": f"核心技术栈能力条目 {i}：熟悉 Python / FastAPI / SQLite / Vue 3 与自动化测试工程落地实践。", "source": _src()}
            for i in range(1, 7)
        ],
        "work_experiences": [
            {
                "id": "w_1",
                "company": "TEST ONLY 一号科技公司",
                "position": "高级后端工程师",
                "time": "2022.05 - 至今",
                "source": _src(),
                "groups": [
                    {"id": "g_1", "title": "智能工作台核心平台", "title_kind": "content", "time": "2024.01 - 至今", "tech_stack": "Python、FastAPI、SQLite", "source": _src()},
                    {"id": "g_2", "title": "分布式数据采集网关", "title_kind": "content", "time": "2022.05 - 2023.12", "tech_stack": "Go、Redis、PostgreSQL", "source": _src()},
                ],
                "content": [
                    {"id": "w1_ov1", "text": "负责核心平台后端总体架构设计、代码规范评审与线上稳定性保障工作，支撑多条业务线并行迭代交付。", "source": _src()},
                    {"id": "w1_ov2", "text": "推动自动化回归测试与发布流水线建设，将版本发布前置验证耗时由小时级缩短至分钟级。", "source": _src()},
                    *[
                        {"id": f"w1_g1_{i}", "group_id": "g_1", "text": f"主导智能工作台核心链路模块 {i} 设计与开发，基于 FastAPI 与 SQLite 事务队列实现高可靠异步执行与全链路可观测。", "source": _src()}
                        for i in range(1, 5)
                    ],
                    *[
                        {"id": f"w1_g2_{i}", "group_id": "g_2", "text": f"构建高可用采集网关模块 {i}，引入分层限流退避与结构化解析校验，将异常重试失败率降低 65% 以上。", "source": _src()}
                        for i in range(1, 5)
                    ],
                ],
            },
            {
                "id": "w_2",
                "company": "TEST ONLY 二号软件公司",
                "position": "后端开发工程师",
                "time": "2019.07 - 2022.04",
                "source": _src(),
                "content": [
                    {"id": f"w2_{i}", "text": f"负责企业级后台核心服务 {i} 的接口重构、SQL 索引优化与日常线上故障排查，保障核心接口 SLA 稳定达标。", "source": _src()}
                    for i in range(1, 5)
                ],
            },
        ],
        "projects": [
            {
                "id": "p_1",
                "name": "TEST ONLY 本地求职工作台",
                "role": "独立开发者",
                "time": "2025.01 - 至今",
                "tech_stack": "Python、FastAPI、Vue 3、SQLite",
                "source": _src(),
                "content": [
                    {"id": f"p1_{i}", "text": f"设计并实现项目核心模块 {i}，覆盖原文无改写锚点校验、A4 PDF 精确分页估算与多会话自动化流水线控制。", "source": _src()}
                    for i in range(1, 5)
                ],
            },
            {
                "id": "p_2",
                "name": "TEST ONLY 离线文档解析工具集",
                "role": "负责人",
                "time": "2023.06 - 2024.11",
                "tech_stack": "Python、PyMuPDF、Playwright",
                "source": _src(),
                "content": [
                    {"id": f"p2_{i}", "text": f"实现多格式 PDF/Markdown 结构化提取模块 {i}，支持软换行自动合并、样式绑定与完整回归测试验证。", "source": _src()}
                    for i in range(1, 5)
                ],
            },
        ],
    })
    sel = candidate_selection_for_facts(facts)
    sel.display_counts_confirmed = True
    sel.target_pages = "2"
    sel.skill_display_count = 6
    sel.project_display_count = 2
    sel.project_item_display_count = 4
    sel.work_item_display_count = 4
    sel.fixed_skill_ids = ["sk_1", "sk_2"]
    sel.candidate_skill_ids = ["sk_3", "sk_4", "sk_5", "sk_6"]
    sel.projects[0].fixed = True
    sel.projects[0].fixed_content_ids = ["p1_1"]
    sel.projects[0].candidate_content_ids = ["p1_2", "p1_3", "p1_4"]
    sel.projects[0].item_display_count = 4
    sel.projects[1].fixed = False
    sel.projects[1].fixed_content_ids = []
    sel.projects[1].candidate_content_ids = ["p2_1", "p2_2", "p2_3", "p2_4"]
    sel.projects[1].item_display_count = 4
    sel.work_experiences[0].fixed = True
    sel.work_experiences[0].fixed_content_ids = ["w1_ov1", "w1_g1_1"]
    sel.work_experiences[0].candidate_content_ids = [
        "w1_ov2", "w1_g1_2", "w1_g1_3", "w1_g1_4", "w1_g2_1", "w1_g2_2", "w1_g2_3", "w1_g2_4"
    ]
    sel.work_experiences[0].item_display_count = 2
    sel.work_experiences[0].group_selections[0].fixed = True
    sel.work_experiences[0].group_selections[0].item_display_count = 4
    sel.work_experiences[0].group_selections[1].item_display_count = 4
    sel.work_experiences[1].fixed = False
    sel.work_experiences[1].fixed_content_ids = []
    sel.work_experiences[1].candidate_content_ids = ["w2_1", "w2_2", "w2_3", "w2_4"]
    sel.work_experiences[1].item_display_count = 4

    repo, row = _setup_material_workspace(tmp_path / "cal", facts, sel)
    frozen = repo.validate_frozen(row)
    bounds = estimate_resume_page_bounds(frozen)
    assert 1.8 <= bounds["max_pages"] <= 2.2
    assert bounds["min_pages"] <= 1.2

    # When candidate content pushes full-cap past 2.0 pages while fixed stays <= 2.0 pages, inject_priority_tiers triggers!
    facts_over = facts.model_copy(deep=True)
    for item in facts_over.projects[1].content:
        item.text += "，并进一步补充了跨平台兼容性验证、分布式事务幂等保障与高并发异常恢复压测报告总结。" * 3
    for item in facts_over.work_experiences[1].content:
        item.text += "，同时承担跨团队联合联调、性能基线治理、灰度发布演练以及监控告警闭环优化职责。" * 3
    repo2, row2 = _setup_material_workspace(tmp_path / "cal2", facts_over, sel)
    bounds2 = estimate_resume_page_bounds(repo2.validate_frozen(row2))
    assert not bounds2["fixed_exceeds_target"]
    assert bounds2["max_exceeds_target"] and bounds2["max_pages"] > 2.0
    assert bounds2["inject_priority_tiers"] is True


def test_boss_city_directory_prioritizes_hot_cities_for_upstream_and_legacy_cache(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(runtime))

    builtin = cities._BUILTIN_CODES
    assert len(builtin) == 373

    # Build A-Z pinyin directory starting with 鞍山, 阿拉善盟... (none of _MAJOR_CITIES in top 8).
    hot_set = set(cities._BUILTIN_HOT_CITIES)
    az_names = [name for name in builtin if name not in hot_set] + [name for name in builtin if name in hot_set]
    assert az_names[0] == "鞍山" and not (cities._MAJOR_CITIES & set(az_names[:8]))

    def _mock_transport(payload_dict):
        transport = MagicMock()
        response = transport.return_value.getresponse.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")
        monkeypatch.setattr(cities.http.client, "HTTPSConnection", transport)

    # 1. Upstream without hot flags or hotCityList still restores _BUILTIN_HOT_CITIES to front.
    _mock_transport({
        "code": 0,
        "zpData": {
            "cityGroup": [
                {"firstChar": "A", "cityList": [{"name": name, "code": builtin[name]} for name in az_names]}
            ]
        },
    })
    assert cities.refresh_city_directory() == 373
    loaded_no_hot = cities.city_codes()
    assert len(loaded_no_hot) == 373
    assert list(loaded_no_hot)[:4] == ["北京", "上海", "深圳", "广州"]

    # 2. Upstream with hotCityList (including 全国 which must be skipped) places hotCityList first.
    _mock_transport({
        "code": 0,
        "zpData": {
            "hotCityList": [
                {"name": "全国", "code": 100010000},
                {"name": "杭州", "code": builtin["杭州"]},
                {"name": "成都", "code": builtin["成都"]},
            ],
            "cityGroup": [
                {"firstChar": "A", "cityList": [{"name": name, "code": builtin[name]} for name in az_names]}
            ],
        },
    })
    assert cities.refresh_city_directory() == 373
    loaded_with_hot_list = cities.city_codes()
    assert len(loaded_with_hot_list) == 373 and "全国" not in loaded_with_hot_list
    assert list(loaded_with_hot_list)[:4] == ["杭州", "成都", "北京", "上海"]

    # 3. Pre-existing cached A-Z directory starting with 鞍山 automatically restores hot cities on read!
    az_dict = {name: builtin[name] for name in az_names}
    (runtime / "boss_cities.json").write_text(json.dumps(az_dict, ensure_ascii=False), encoding="utf-8")
    restored = cities.city_codes()
    assert len(restored) == 373
    assert list(restored)[:4] == ["北京", "上海", "深圳", "广州"]


def test_welfare_complementary_rule_and_strict_exclusions():
    prompt_text = build_system_prompt(has_bonus_preferences=True)
    assert "包含互补而非矛盾" in prompt_text
    assert "不提供公积金" in prompt_text

    def _check(jd_text: str, category: str, basis: str) -> str:
        data = {
            "job": {"jd_text": jd_text},
            "candidate_facts": [{"id": "P1-1", "text": "完成 Python API 研发"}],
            "preferences": {"bottom_lines": [], "bonus_preferences": []},
        }
        payload = json.loads(valid_review_response(data, schedule="unknown"))
        payload["benefits"]["social_insurance_housing_fund"] = {"category": category, "basis": basis}
        result = validate_review_response(json.dumps(payload, ensure_ascii=False), data)
        assert result.valid
        return result.normalized["benefits"]["social_insurance_housing_fund"]["category"]

    # Complementary body "入职缴纳完整五险" + benefit tag "五险一金" -> full passes!
    assert _check("岗位福利：五险一金。\n岗位职责：入职缴纳完整五险。", "full", "JD：“五险一金”") == "full"

    # Bare "入职缴纳完整五险" alone without 五险一金/公积金 -> full MUST NOT pass!
    assert _check("岗位职责：入职缴纳完整五险，周末双休。", "full", "JD：“入职缴纳完整五险”") == "unknown"

    # Explicit exclusions pass social_insurance_only and block full even if 五险一金 appears.
    for marker in ("不提供公积金", "无住房公积金", "不含住房公积金", "没有公积金"):
        assert _check(f"入职缴纳五险，{marker}。", "social_insurance_only", f"JD：“{marker}”") == "social_insurance_only"
        assert _check(f"五险一金；备注：{marker}。", "full", "JD：“五险一金”") == "unknown"
        assert _check(f"五险一金；备注：{marker}。", "social_insurance_only", f"JD：“{marker}”") == "unknown"

    # Conditional phrasing passes conditional and blocks full.
    assert _check("转正后缴纳五险一金，提供餐补。", "full", "JD：“转正后缴纳五险一金”") == "unknown"
    assert _check("转正后缴纳五险一金，提供餐补。", "conditional", "JD：“转正后缴纳五险一金”") == "conditional"
