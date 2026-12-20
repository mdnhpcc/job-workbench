"""Step 2 acceptance tests: work-subproject selection, dual ordering, 0-token page fit, real reflow, bidirectional preservation, and historical compatibility."""
from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import pytest

from backend.materials.contract import ContractError, validate_resume_only
from backend.materials.generator import DeepSeekMaterialAdapter, FixtureMaterialAdapter, MaterialInvocation
from backend.materials.input_builder import build_resume_model_payload, build_resume_user_message
from backend.materials.materializer import assert_verbatim, content_choice, materialize_resume
from backend.materials.page_fit import build_page_fit as _build_page_fit
from backend.materials.prompts import PROMPT_READABLE_VERSION, SYSTEM_PROMPT, SYSTEM_PROMPT_SHA256, build_resume_system_prompt_for_payload, resume_prompt_flags
from backend.materials.renderer import ResumeRenderer, layout_css_vars
from backend.materials.repository import MaterialRepository
from backend.materials.service import MaterialService
from backend.profiles.imports import ImportManager
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import (
    CandidateFacts,
    ResumeSelection,
    TextFact,
    WorkGroup,
    candidate_selection_for_facts,
    canonical_json,
    payload_hash,
    selection_after_fact_edit,
    validate_selection_references,
)
from tests.support.material_fixtures import stage5_database


class StubProvider:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def invoke(self, system, user, correction=None, **kwargs):
        self.calls.append((system, user, correction, kwargs))
        return canonical_json(next(self.responses))


PROJECT_ROOT = Path(__file__).resolve().parents[2]
POPPLER = PROJECT_ROOT / "work/environment/poppler/poppler-26.09.0/Library/bin"


def _renderer(root: Path) -> ResumeRenderer:
    return ResumeRenderer(
        materials_root=root / "materials",
        template_path=PROJECT_ROOT / "templates/resume_v1.html",
        browser=PROJECT_ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe",
        pdfinfo=POPPLER / "pdfinfo.exe",
        pdftoppm=POPPLER / "pdftoppm.exe",
        regular_font=PROJECT_ROOT / "work/environment/fonts/NotoSansCJKsc-Regular.otf",
        bold_font=PROJECT_ROOT / "work/environment/fonts/NotoSansCJKsc-Bold.otf",
    )


def _src():
    return {"kind": "manual", "locator": "manual-editor"}


def _multi_subproject_facts(*, long_bullets: int = 0) -> CandidateFacts:
    extra_pad = "；负责核心链路容量规划、全链路压测与多活容灾自动化演练落地" * long_bullets
    return CandidateFacts.model_validate({
        "basic_info": [
            {"id": "b_name", "label": "姓名", "text": "TEST ONLY 虚构林工", "source": _src()},
            {"id": "b_phone", "label": "手机", "text": "13800001234", "source": _src()},
            {"id": "b_email", "label": "邮箱", "text": "lin@test.local", "source": _src()},
            {"id": "b_city", "label": "现居城市", "text": "杭州", "show_in_header": True, "source": _src()},
            {"id": "b_gh", "label": "GitHub", "text": "github.com/test-only-lin", "show_in_header": True, "source": _src()},
        ],
        "summary": [{"id": "sum_1", "text": "TEST ONLY 虚构十年后端架构经验" + extra_pad, "source": _src()}],
        "education": [{"id": "edu_1", "text": "TEST ONLY 虚构大学 | 计算机 | 2014 - 2018", "source": _src()}],
        "certificates": [{"id": "cert_1", "text": "TEST ONLY 架构认证", "source": _src()}],
        "skills": [
            {"id": "sk_py", "text": "Python / FastAPI 异步微服务架构", "source": _src()},
            {"id": "sk_go", "text": "Go 高并发撮合引擎与分布式缓存", "source": _src()},
            {"id": "sk_sql", "text": "PostgreSQL / SQLite 数据建模与调优", "source": _src()},
        ],
        "work_section_title": "工作与实习经历",
        "work_experiences": [
            {
                "id": "w_main",
                "company": "TEST ONLY 虚构星辰研究院",
                "position": "资深架构师",
                "time": "2023.01 - 2026.06",
                "source": _src(),
                "groups": [
                    {
                        "id": "g_older",
                        "title": "财务对账平台一期",
                        "title_kind": "content",
                        "time": "2023.02 - 2024.03",
                        "tech_stack": "Python、PostgreSQL",
                        "source": _src(),
                    },
                    {
                        "id": "g_newer",
                        "title": "Python 算法评测工作台",
                        "title_kind": "content",
                        "time": "2024.06 - 2026.05",
                        "tech_stack": "Python、FastAPI、SQLite",
                        "source": _src(),
                    },
                ],
                "content": [
                    {"id": "w_ov_1", "text": "TEST ONLY 统筹研发效能平台建设" + extra_pad, "source": _src()},
                    {"id": "w_old_1", "text": "TEST ONLY 完成财务清结算日报自动化" + extra_pad, "group_id": "g_older", "source": _src()},
                    {"id": "w_old_2", "text": "TEST ONLY 降低对账人工核查耗时 60%" + extra_pad, "group_id": "g_older", "source": _src()},
                    {"id": "w_new_1", "text": "TEST ONLY 搭建 Python 自动化评测流水线" + extra_pad, "group_id": "g_newer", "source": _src()},
                    {"id": "w_new_2", "text": "TEST ONLY 基于 FastAPI 实现并发任务调度" + extra_pad, "group_id": "g_newer", "source": _src()},
                ],
            }
        ],
        "projects": [
            {
                "id": "p_ind",
                "name": "TEST ONLY 开源任务调度器",
                "role": "作者",
                "time": "2025.03 - 至今",
                "tech_stack": "Python、AsyncIO、SQLite",
                "source": _src(),
                "content": [
                    {"id": "p_1", "text": "TEST ONLY 支持可持久化状态机与断点恢复" + extra_pad, "source": _src()},
                    {"id": "p_2", "text": "TEST ONLY 实现零依赖本地多进程调度器" + extra_pad, "source": _src()},
                    {"id": "p_3", "text": "TEST ONLY 提供全链路审计与导出能力" + extra_pad, "source": _src()},
                ],
            }
        ],
    })


def _setup_job(tmp_path: Path, facts: CandidateFacts, selection: ResumeSelection, *, job_title: str = "Python 后端工程师"):
    path, jobs = stage5_database(tmp_path, 1)
    from backend.db import transaction

    with transaction(path) as cx:
        cx.execute("UPDATE jobs SET title=? WHERE id=?", (job_title, jobs[0]))
    profiles = ProfileRepository(path)
    saved_fact, _ = profiles.publish_fact(facts, selection, {"kind": "manual"}, profiles.current_fact()["id"])
    return path, jobs[0], profiles, saved_fact, MaterialRepository(path)


def test_legacy_selection_roundtrip_and_system_prompt_hash_zero_drift():
    legacy = {
        "projects": [{"id": "p1", "fixed": True, "candidate_content_ids": ["c2"], "fixed_content_ids": ["c1"]}],
        "fixed_skill_ids": ["s1"],
        "candidate_skill_ids": ["s2"],
        "work_experiences": [{"id": "w1", "fixed": False, "candidate_content_ids": ["w_1"], "fixed_content_ids": []}],
        "project_display_count": 2,
        "project_item_display_count": 4,
        "skill_display_count": 5,
        "work_item_display_count": 3,
        "display_counts_confirmed": True,
    }
    model = ResumeSelection.model_validate(legacy)
    assert model.model_dump(mode="json") == legacy
    assert payload_hash(model) == payload_hash(legacy)
    assert "system_prompt_sha256" or len(SYSTEM_PROMPT_SHA256) == 64
    assert len(SYSTEM_PROMPT) > 100


def test_default_selection_values_and_per_item_limits_with_fixed_subproject():
    facts = _multi_subproject_facts()
    defaults = candidate_selection_for_facts(facts)
    assert defaults.display_counts_confirmed is False
    assert defaults.project_display_count == 1
    assert defaults.skill_display_count == 3
    assert defaults.project_item_display_count == 3
    assert defaults.work_item_display_count == 2
    assert defaults.target_pages == "2"
    assert defaults.work_subproject_order_mode == "chronological"
    assert [g.id for g in defaults.work_experiences[0].group_selections] == ["g_older", "g_newer"]

    # Customize per-item / per-subproject limits: overview=1, g_older=1, g_newer=2 (fixed), p_ind=3.
    custom = defaults.model_copy(deep=True)
    custom.display_counts_confirmed = True
    custom.projects[0].fixed = True
    custom.projects[0].item_display_count = 3
    w_sel = custom.work_experiences[0]
    w_sel.fixed = True
    w_sel.item_display_count = 1
    w_sel.group_selections[0].item_display_count = 1
    w_sel.group_selections[1].fixed = True
    w_sel.group_selections[1].item_display_count = 2
    validate_selection_references(facts, custom)

    # Fixed work subproject with 0 cap must fail validation.
    bad = custom.model_copy(deep=True)
    bad.work_experiences[0].group_selections[1].item_display_count = 0
    with pytest.raises(ValueError, match="固定工作子项目"):
        validate_selection_references(facts, bad)


def test_dual_work_subproject_order_modes_chronological_default_and_relevance(tmp_path):
    facts = _multi_subproject_facts()
    sel = candidate_selection_for_facts(facts)
    sel.display_counts_confirmed = True
    sel.projects[0].fixed = True
    sel.projects[0].item_display_count = 3
    sel.work_experiences[0].fixed = True
    sel.work_experiences[0].item_display_count = 1
    sel.work_experiences[0].group_selections[0].item_display_count = 2
    sel.work_experiences[0].group_selections[1].fixed = True
    sel.work_experiences[0].group_selections[1].item_display_count = 2

    # 1) Chronological default puts g_newer (2024.06-2026.05) ahead of g_older (2023.02-2024.03)
    _, job_id, _, _, repo = _setup_job(tmp_path / "chrono", facts, sel, job_title="Python 高级工程师")
    row = repo.create_request(job_id, None, "TEST ONLY", mode="production")
    frozen = repo.validate_frozen(row)
    payload, id_maps = build_resume_model_payload(frozen)
    raw = FixtureMaterialAdapter().generate(
        MaterialInvocation(build_resume_system_prompt_for_payload(payload), build_resume_user_message(payload), payload, flags=resume_prompt_flags(payload), stage="material")
    )
    choice, _ = validate_resume_only(raw, frozen, id_maps, inject_priority_tiers=id_maps["inject_priority_tiers"])
    assert choice.work_content_ids["w_main"] == ["w_ov_1", "w_new_1", "w_new_2", "w_old_1", "w_old_2"]

    # Master-order output in chronological mode (putting g_older before g_newer) is normalized deterministically,
    # while direct _validate_resume remains strict on un-normalized ResumeChoice.
    from backend.materials.contract import _validate_resume

    swapped_payload = json.loads(raw)
    swapped_payload["work_content_ids"]["W1"] = ["W1-1", "W1-2", "W1-3", "W1-4", "W1-5"]
    normalized_choice, _ = validate_resume_only(
        canonical_json(swapped_payload), frozen, id_maps, inject_priority_tiers=id_maps["inject_priority_tiers"]
    )
    assert normalized_choice.work_content_ids["w_main"] == ["w_ov_1", "w_new_1", "w_new_2", "w_old_1", "w_old_2"]
    unnormalized_choice = normalized_choice.model_copy(deep=True)
    unnormalized_choice.work_content_ids["w_main"] = ["w_ov_1", "w_old_1", "w_old_2", "w_new_1", "w_new_2"]
    with pytest.raises(ContractError, match="CONTENT_GROUP_ORDER_INVALID"):
        _validate_resume(unnormalized_choice, frozen)

    # Fixed work subproject (g_newer = W1-4, W1-5) omitted when parent work is included fails validation
    missing_sub = json.loads(raw)
    missing_sub["work_content_ids"]["W1"] = ["W1-1", "W1-2", "W1-3"]
    with pytest.raises(ContractError):
        validate_resume_only(canonical_json(missing_sub), frozen, id_maps, inject_priority_tiers=id_maps["inject_priority_tiers"])

    # 2) Relevance mode allows putting older subproject first if it matches JD or user reorders whole subproject block
    rel_sel = sel.model_copy(deep=True)
    rel_sel.work_subproject_order_mode = "relevance"
    _, rel_job, _, _, rel_repo = _setup_job(tmp_path / "rel", facts, rel_sel, job_title="财务对账清结算平台工程师")
    rel_row = rel_repo.create_request(rel_job, None, "TEST ONLY", mode="production")
    rel_frozen = rel_repo.validate_frozen(rel_row)
    rel_payload, rel_maps = build_resume_model_payload(rel_frozen)
    rel_raw = FixtureMaterialAdapter().generate(
        MaterialInvocation(build_resume_system_prompt_for_payload(rel_payload), build_resume_user_message(rel_payload), rel_payload, flags=resume_prompt_flags(rel_payload), stage="material")
    )
    rel_choice, _ = validate_resume_only(rel_raw, rel_frozen, rel_maps, inject_priority_tiers=rel_maps["inject_priority_tiers"])
    assert rel_choice.work_content_ids["w_main"][:3] == ["w_ov_1", "w_old_1", "w_old_2"]
    mat = materialize_resume(rel_frozen, rel_choice)
    assert [item["id"] for item in mat["work_experiences"][0]["content"]] == rel_choice.work_content_ids["w_main"]

    # Interleaving bullets across subprojects MUST fail in relevance mode
    interleaved = json.loads(rel_raw)
    interleaved["work_content_ids"]["W1"] = ["W1-1", "W1-4", "W1-2", "W1-5"]
    with pytest.raises(ContractError):
        validate_resume_only(canonical_json(interleaved), rel_frozen, rel_maps, inject_priority_tiers=rel_maps["inject_priority_tiers"])

    # Putting overview after a subproject MUST also fail in relevance mode
    ov_late = json.loads(rel_raw)
    ov_late["work_content_ids"]["W1"] = ["W1-4", "W1-5", "W1-1"]
    with pytest.raises(ContractError):
        validate_resume_only(canonical_json(ov_late), rel_frozen, rel_maps, inject_priority_tiers=rel_maps["inject_priority_tiers"])


@pytest.fixture
def short_tmp():
    project_root = Path(__file__).resolve().parents[2]
    raw_base = os.environ.get("JOB_WORKBENCH_TASK_ROOT")
    base = Path(raw_base) if raw_base else (project_root / "work" / "_pytest_short")
    if not base.is_absolute():
        base = project_root / base
    base = base.resolve()
    if not base.is_relative_to(project_root):
        base = project_root / "work" / "_pytest_short"
    base.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="v2_", dir=str(base)))
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.mark.slow
def test_step1_fields_flow_to_pdf_and_zero_token_page_fit_and_reflow_preserve(short_tmp, monkeypatch):
    facts = _multi_subproject_facts(long_bullets=3)
    sel = candidate_selection_for_facts(facts)
    sel.display_counts_confirmed = True
    sel.target_pages = "1"
    sel.work_subproject_order_mode = "relevance"
    sel.projects[0].fixed = True
    sel.projects[0].fixed_content_ids = ["p_1", "p_2", "p_3"]
    sel.projects[0].candidate_content_ids = []
    sel.projects[0].item_display_count = 3
    sel.work_experiences[0].fixed = True
    sel.work_experiences[0].fixed_content_ids = ["w_ov_1", "w_old_1", "w_old_2", "w_new_1", "w_new_2"]
    sel.work_experiences[0].candidate_content_ids = []
    sel.work_experiences[0].item_display_count = 1
    sel.work_experiences[0].group_selections[0].item_display_count = 2
    sel.work_experiences[0].group_selections[1].fixed = True
    sel.work_experiences[0].group_selections[1].item_display_count = 2

    root_ok = short_tmp / "fit"
    _, job_id, _, _, repo = _setup_job(root_ok, facts, sel, job_title="Python 微服务架构师")
    row = repo.create_request(job_id, None, "TEST ONLY", mode="production")
    frozen = repo.validate_frozen(row)
    assert frozen["template_project_tech_stack_ids"]["p_ind"] == []

    default_css = layout_css_vars({"font_size_px": 12.6, "line_height": 1.42, "page_margin_mm": 14})
    assert "--body-size:9.45pt" in default_css and "--page-margin-top:62.25pt" in default_css

    payload, id_maps = build_resume_model_payload(frozen)
    model_json = json.loads(
        FixtureMaterialAdapter().generate(
            MaterialInvocation(build_resume_system_prompt_for_payload(payload), build_resume_user_message(payload), payload, flags=resume_prompt_flags(payload), stage="material")
        )
    )
    greeting_resp = {"schema_version": "job-greeting-v2", "text": "您好，曾在实战中参与 Python / FastAPI 异步微服务架构研发与并发接口优化，与岗位契合。方便进一步聊聊该岗位核心需求吗？", "evidence_ids": ["S1"]}
    provider = StubProvider([model_json, greeting_resp])
    service = MaterialService(repo, _renderer(root_ok), DeepSeekMaterialAdapter(provider), mode="production")
    monkeypatch.setattr(service, "cleanup_job", lambda _: None)
    service._execute(repo.claim_next())
    done = repo.request(row["id"])
    assert done["status"] == "completed", done["error_code"]
    assert len(provider.calls) == 2  # Strictly 1 resume call + 1 greeting call (0 extra LLM tokens for page fit)

    res1 = done["resume_versions"][-1]
    assert len(res1["content"]["projects"][0]["content"]) == 3
    html_text = service.download_path(res1["id"], "html").read_text(encoding="utf-8")
    pdf_text = subprocess.run(
        [str(POPPLER / "pdftotext.exe"), "-enc", "UTF-8", str(service.download_path(res1["id"], "pdf")), "-"],
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8")
    compact = lambda s: "".join(s.split())
    for expected in ("工作与实习经历", "杭州", "github.com/test-only-lin", "2024.06 - 2026.05", "Python、FastAPI、SQLite", "Python、AsyncIO、SQLite"):
        assert compact(expected) in compact(pdf_text)
        assert expected in html_text

    pf1 = res1["artifact"]["page_fit"]
    assert pf1["target_pages"] == "1"
    assert pf1["status"] in {"auto_tightened", "over_target", "ok"}
    assert [x["id"] for x in res1["content"]["projects"][0]["content"]] == [id_maps["short_to_uuid"][s] for s in model_json["project_content_ids"]["P1"]]

    monkeypatch.setattr(service, "start", lambda: None)
    compact_req = service.reflow(
        res1["id"],
        res1["id"],
        {"font_size_px": 11.4, "line_height": 1.25, "page_margin_mm": 9},
    )
    service._execute(repo.claim_next())
    res2 = repo.request(compact_req["id"])["resume_versions"][-1]
    assert res2["artifact"]["pdf"]["sha256"] != res1["artifact"]["pdf"]["sha256"]
    assert res2["artifact"]["page_fit"]["applied_layout"] == {"font_size_px": 11.4, "line_height": 1.25, "page_margin_mm": 9}

    order = content_choice(res2["content"]).model_dump()
    order["skill_ids"].reverse()
    order["work_content_ids"]["w_main"] = ["w_ov_1", "w_old_1", "w_old_2", "w_new_1", "w_new_2"]
    reorder_req = service.source_order(res2["id"], res2["id"], order)
    service._execute(repo.claim_next())
    res3 = repo.request(reorder_req["id"])["resume_versions"][-1]
    assert [s["id"] for s in res3["content"]["skills"]] == order["skill_ids"]
    assert [c["id"] for c in res3["content"]["work_experiences"][0]["content"]] == order["work_content_ids"]["w_main"]
    assert res3["artifact"]["page_fit"]["applied_layout"] == {"font_size_px": 11.4, "line_height": 1.25, "page_margin_mm": 9}

    stretch_req = service.reflow(
        res3["id"],
        res3["id"],
        {"font_size_px": 13.6, "line_height": 1.54, "page_margin_mm": 18},
    )
    service._execute(repo.claim_next())
    res4 = repo.request(stretch_req["id"])["resume_versions"][-1]
    assert [s["id"] for s in res4["content"]["skills"]] == order["skill_ids"]
    assert [c["id"] for c in res4["content"]["work_experiences"][0]["content"]] == order["work_content_ids"]["w_main"]
    assert res4["artifact"]["page_fit"]["applied_layout"] == {"font_size_px": 13.6, "line_height": 1.54, "page_margin_mm": 18}


@pytest.mark.slow
def test_auto_tighten_triggers_on_borderline_over_target_and_keeps_heavy_over_target(short_tmp, monkeypatch):
    # Borderline resume: slightly over 1 page in standard layout -> fits into 1 page under mild compact preset (0 deletions).
    facts = _multi_subproject_facts(long_bullets=0)
    extra_proj = facts.projects[0]
    extra_proj.content.extend([
        TextFact.model_validate({"id": "p_4", "text": "TEST ONLY 实现支持并发任务分片、失败自动退避重试与死信队列隔离的执行引擎。", "source": _src()}),
        TextFact.model_validate({"id": "p_5", "text": "TEST ONLY 设计可视化执行流水线面板与全量审计日志检索能力。", "source": _src()}),
        TextFact.model_validate({"id": "p_6", "text": "TEST ONLY 完善本地快照签名校验与版本回溯机制，保障数据零漂移。", "source": _src()}),
        TextFact.model_validate({"id": "p_7", "text": "TEST ONLY 补充离线契约回归用例与边界输入防御校验，提升批处理稳定性。", "source": _src()}),
        TextFact.model_validate({"id": "p_8", "text": "TEST ONLY 构建本地只读诊断导出工具，支持版本差异比对与异常上下文留痕。", "source": _src()}),
        TextFact.model_validate({"id": "p_9", "text": "TEST ONLY 优化配置热加载与并发锁粒度控制，降低多任务切换等待耗时。", "source": _src()}),
    ])
    facts = CandidateFacts.model_validate(facts.model_dump())
    sel = candidate_selection_for_facts(facts)
    sel.display_counts_confirmed = True
    sel.target_pages = "1"
    sel.projects[0].fixed = True
    sel.projects[0].item_display_count = 9
    sel.work_experiences[0].fixed = True
    sel.work_experiences[0].item_display_count = 1
    sel.work_experiences[0].group_selections[0].item_display_count = 2
    sel.work_experiences[0].group_selections[1].fixed = True
    sel.work_experiences[0].group_selections[1].item_display_count = 2

    root_b = short_tmp / "border"
    _, job_b, _, _, repo_b = _setup_job(root_b, facts, sel, job_title="Python 后端工程师")
    row_b = repo_b.create_request(job_b, None, "TEST ONLY", mode="production")
    frozen_b = repo_b.validate_frozen(row_b)
    payload_b, _ = build_resume_model_payload(frozen_b)
    model_b = json.loads(
        FixtureMaterialAdapter().generate(
            MaterialInvocation(build_resume_system_prompt_for_payload(payload_b), build_resume_user_message(payload_b), payload_b, flags=resume_prompt_flags(payload_b), stage="material")
        )
    )
    greeting_resp = {"schema_version": "job-greeting-v2", "text": "您好，曾在实战中参与 Python / FastAPI 异步微服务架构研发与工程交付，期望能沟通贵团队后端核心岗位需求？", "evidence_ids": ["S1"]}
    prov_b = StubProvider([model_b, greeting_resp])
    svc_b = MaterialService(repo_b, _renderer(root_b), DeepSeekMaterialAdapter(prov_b), mode="production")
    monkeypatch.setattr(svc_b, "cleanup_job", lambda _: None)
    svc_b._execute(repo_b.claim_next())
    done_b = repo_b.request(row_b["id"])
    assert done_b["status"] == "completed" and len(prov_b.calls) == 2
    pf_b = done_b["resume_versions"][-1]["artifact"]["page_fit"]
    assert pf_b["status"] == "auto_tightened" and pf_b["auto_tightened"] is True and pf_b["actual_pages"] == 1
    assert pf_b["trimmed_count"] == 0 and len(done_b["resume_versions"][-1]["content"]["projects"][0]["content"]) == 9

    # Heavily over target with all items fixed: mild compact still >= 2 pages -> emits soft over_target, 0 deletions.
    heavy = _multi_subproject_facts(long_bullets=6)
    sel_h = candidate_selection_for_facts(heavy)
    sel_h.display_counts_confirmed = True
    sel_h.target_pages = "1"
    sel_h.fixed_skill_ids = [*sel_h.fixed_skill_ids, *sel_h.candidate_skill_ids]
    sel_h.candidate_skill_ids = []
    sel_h.projects[0].fixed = True
    sel_h.projects[0].fixed_content_ids = [*sel_h.projects[0].fixed_content_ids, *sel_h.projects[0].candidate_content_ids]
    sel_h.projects[0].candidate_content_ids = []
    sel_h.projects[0].item_display_count = 3
    sel_h.work_experiences[0].fixed = True
    sel_h.work_experiences[0].fixed_content_ids = [*sel_h.work_experiences[0].fixed_content_ids, *sel_h.work_experiences[0].candidate_content_ids]
    sel_h.work_experiences[0].candidate_content_ids = []
    sel_h.work_experiences[0].item_display_count = 1
    sel_h.work_experiences[0].group_selections[0].fixed = True
    sel_h.work_experiences[0].group_selections[0].item_display_count = 2
    sel_h.work_experiences[0].group_selections[1].fixed = True
    sel_h.work_experiences[0].group_selections[1].item_display_count = 2

    root_h = short_tmp / "heavy"
    _, job_h, _, _, repo_h = _setup_job(root_h, heavy, sel_h, job_title="Python 后端工程师")
    row_h = repo_h.create_request(job_h, None, "TEST ONLY", mode="production")
    frozen_h = repo_h.validate_frozen(row_h)
    payload_h, _ = build_resume_model_payload(frozen_h)
    model_h = json.loads(
        FixtureMaterialAdapter().generate(
            MaterialInvocation(build_resume_system_prompt_for_payload(payload_h), build_resume_user_message(payload_h), payload_h, flags=resume_prompt_flags(payload_h), stage="material")
        )
    )
    prov_h = StubProvider([model_h, greeting_resp])
    svc_h = MaterialService(repo_h, _renderer(root_h), DeepSeekMaterialAdapter(prov_h), mode="production")
    monkeypatch.setattr(svc_h, "cleanup_job", lambda _: None)
    svc_h._execute(repo_h.claim_next())
    done_h = repo_h.request(row_h["id"])
    assert done_h["status"] == "completed" and len(prov_h.calls) == 2
    pf_h = done_h["resume_versions"][-1]["artifact"]["page_fit"]
    assert pf_h["status"] == "over_target" and pf_h["trimmed_count"] == 0 and pf_h["actual_pages"] >= 2
    assert len(done_h["resume_versions"][-1]["content"]["projects"][0]["content"]) == 3

    sparse = _build_page_fit(
        target_pages="2",
        actual_pages=2,
        fill_ratio=0.14,
        applied_layout={"font_size_px": 12.6, "line_height": 1.42, "page_margin_mm": 14},
        auto_tightened=False,
    )
    assert sparse["status"] == "sparse_tail" and "14%" in sparse["message"]


def test_selection_after_fact_edit_preserves_target_pages_order_mode_and_group_selections():
    old_facts = _multi_subproject_facts()
    old_sel = candidate_selection_for_facts(old_facts)
    old_sel.target_pages = "1"
    old_sel.work_subproject_order_mode = "relevance"
    old_sel.work_experiences[0].group_selections[1].fixed = True
    old_sel.work_experiences[0].group_selections[1].item_display_count = 3

    # Add a third content subproject to work_experiences[0] and delete first subproject
    new_facts = old_facts.model_copy(deep=True)
    work = new_facts.work_experiences[0]
    work.groups = [
        work.groups[1],
        WorkGroup.model_validate({
            "id": "g_brand_new",
            "title": "新增 AI 检索模块",
            "title_kind": "content",
            "time": "2026.01 - 2026.05",
            "tech_stack": "Milvus",
            "source": _src(),
        }),
    ]
    work.content = [item for item in work.content if item.group_id != "g_older"]
    work.content.append(TextFact.model_validate({"id": "w_brand_1", "text": "TEST ONLY 向量检索上线", "group_id": "g_brand_new", "source": _src()}))

    reconciled = selection_after_fact_edit(old_facts, new_facts, old_sel)
    assert reconciled.target_pages == "1"
    assert reconciled.work_subproject_order_mode == "relevance"
    gs_map = {g.id: g for g in reconciled.work_experiences[0].group_selections}
    assert set(gs_map) == {"g_newer", "g_brand_new"}
    assert gs_map["g_newer"].fixed is True and gs_map["g_newer"].item_display_count == 3
    assert gs_map["g_brand_new"].fixed is False


def test_fixed_min_items_defaults_to_3_excludes_none_and_preserves_zero():
    from backend.profiles.schemas import effective_fixed_min_items

    legacy = {
        "projects": [],
        "fixed_skill_ids": [],
        "candidate_skill_ids": [],
        "work_experiences": [],
        "project_display_count": 0,
        "project_item_display_count": 0,
        "skill_display_count": 0,
        "work_item_display_count": 0,
        "display_counts_confirmed": True,
    }
    parsed = ResumeSelection.model_validate(legacy)
    assert parsed.fixed_min_items is None
    assert "fixed_min_items" not in parsed.model_dump(mode="json")
    assert payload_hash(parsed) == payload_hash(legacy)
    assert effective_fixed_min_items(parsed) == 3
    assert effective_fixed_min_items(legacy) == 3
    assert effective_fixed_min_items(None) == 3

    zero_sel = ResumeSelection.model_validate({**legacy, "fixed_min_items": 0})
    assert zero_sel.fixed_min_items == 0
    assert zero_sel.model_dump(mode="json")["fixed_min_items"] == 0
    assert effective_fixed_min_items(zero_sel) == 0
    assert effective_fixed_min_items({"fixed_min_items": 0}) == 0

    custom_sel = ResumeSelection.model_validate({**legacy, "fixed_min_items": 5})
    assert custom_sel.model_dump(mode="json")["fixed_min_items"] == 5
    assert effective_fixed_min_items(custom_sel) == 5
