"""Batch H regressions: preference merge/migration, section_order E2E, actual-count selection defaults, and legacy project group safety."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from backend.app import api_problem_handler, validation_handler
from backend.db import connect, initialize_database
from backend.local_security import ApiProblem, LocalSecurity, LocalSecurityMiddleware
from backend.materials.input_builder import (
    build_greeting_model_payload,
    build_resume_model_payload,
)
from backend.materials.materializer import assert_verbatim, content_choice, materialize_resume
from backend.materials.page_fit import _candidate_entries_in_visual_order, next_prunable_candidate
from backend.materials.presentation import markup as visual_markup, render_master_preview_html
from backend.materials.prompts import OUTPUT_SCHEMA_VERSION
from backend.materials.renderer import build_resume_markup
from backend.materials.repository import MaterialIntegrityError, MaterialRepository
from backend.materials.routes import router as materials_router
from backend.materials.service import MaterialService
from backend.profiles.imports import ImportManager
from backend.profiles.repository import ProfileRepository
from backend.profiles.routes import router as profiles_router
from backend.profiles.schemas import (
    DEFAULT_SECTION_ORDER,
    CandidateFacts,
    JobPreferences,
    ResumeSelection,
    candidate_selection_for_facts,
    canonical_json,
    payload_hash,
    selection_after_fact_edit,
)
from backend.profiles.service import ProfileService
from backend.reviews.input_builder import build_model_payload, build_review_input
from backend.reviews.prompts import build_system_prompt
from backend.reviews.repository import ReviewRepository
from backend.reviews.routes import router as reviews_router
from backend.reviews.service import ReviewService
from tests.support.review_fixtures import add_job as add_review_job, valid_response
from tests.support.material_fixtures import stage5_database


def _src() -> dict[str, str]:
    return {"kind": "manual", "locator": "manual-editor"}


def _rich_facts(*, section_order: list[str] | None = None) -> CandidateFacts:
    payload: dict = {
        "basic_info": [
            {"id": "b_name", "label": "姓名", "text": "TEST ONLY 虚构张工", "source": _src()},
            {"id": "b_phone", "label": "手机", "text": "13800009999", "source": _src()},
        ],
        "summary": [{"id": "sum_1", "text": "TEST ONLY 十年后端与架构经验", "source": _src()}],
        "education": [{"id": "edu_1", "text": "TEST ONLY 虚构大学 | 计算机 | 2012 - 2016", "source": _src()}],
        "certificates": [{"id": "cert_1", "text": "TEST ONLY 软件架构师", "source": _src()}],
        "skills": [{"id": f"sk_{i}", "text": f"TEST ONLY 技能 {i}", "source": _src()} for i in range(1, 10)],
        "work_experiences": [
            {
                "id": "w_1",
                "company": "TEST ONLY 星河云",
                "position": "后端负责人",
                "time": "2022.01 - 2026.06",
                "source": _src(),
                "groups": [
                    {
                        "id": "g_sub",
                        "title": "AI 调度子系统",
                        "title_kind": "content",
                        "time": "2024.01 - 2026.06",
                        "tech_stack": "Python / FastAPI",
                        "source": _src(),
                    }
                ],
                "content": [
                    {"id": f"w_ov_{i}", "text": f"TEST ONLY 公司概览职责 {i}", "source": _src()}
                    for i in range(1, 6)
                ]
                + [
                    {"id": f"w_sub_{i}", "text": f"TEST ONLY 子项目业绩 {i}", "group_id": "g_sub", "source": _src()}
                    for i in range(1, 7)
                ],
            }
        ],
        "projects": [
            {
                "id": f"p_{p}",
                "name": f"TEST ONLY 独立项目 {p}",
                "role": "负责人",
                "time": f"202{p}.01 - 202{p}.12",
                "source": _src(),
                "content": [
                    {"id": f"p_{p}_c_{c}", "text": f"TEST ONLY 项目 {p} 要点 {c}", "source": _src()}
                    for c in range(1, 7)
                ],
            }
            for p in range(1, 5)
        ],
    }
    if section_order is not None:
        payload["section_order"] = section_order
    return CandidateFacts.model_validate(payload)


def test_legacy_preferences_migration_hash_invariance_and_model_input_exclusion(tmp_path: Path):
    db_path = tmp_path / "runtime" / "prefs.sqlite3"
    initialize_database(db_path)

    # Legacy DB row with cities + acceptable_adjacent_directions decodes with zero hash drift.
    legacy_raw = {
        "target_directions": ["Python 后端", "AI 应用后端"],
        "target_core_work": "负责接口设计与异步任务调度",
        "excluded_work": "纯电话销售",
        "acceptable_adjacent_directions": "AI 应用后端\n全栈偏后端\n  后端测试开发  \n",
        "cities": ["广州", "深圳"],
        "salary_range": "15k到25k",
        "salary_min_k": 15,
        "salary_max_k": 25,
        "hard_limits": ["不接受单休"],
        "priorities": ["双休优先"],
        "greeting_preference": "直接说明岗位匹配点。",
        "ai_assist_enabled": True,
    }
    legacy_json = canonical_json(legacy_raw)
    with connect(db_path) as cx:
        cx.execute(
            "INSERT INTO job_preference_versions(id,schema_version,payload_json,payload_sha256,created_at) VALUES('pref_legacy_h',1,?,?,?)",
            (legacy_json, payload_hash(legacy_raw), "2026-12-01T00:00:00Z"),
        )
        cx.commit()

    repo = ProfileRepository(db_path)
    loaded = repo.history("preferences", "pref_legacy_h")
    assert loaded is not None
    assert loaded["payload"]["target_directions"] == ["Python 后端", "AI 应用后端", "全栈偏后端", "后端测试开发"]
    assert "cities" not in loaded["payload"]
    assert "acceptable_adjacent_directions" not in loaded["payload"]

    # Arbitrary unknown keys still fail strict validation (422).
    with pytest.raises(ValidationError):
        JobPreferences.model_validate({"unknown_extra_flag": True})

    # Cap merged target_directions at 10.
    capped = JobPreferences.model_validate({
        "target_directions": [f"方向{i}" for i in range(1, 9)],
        "acceptable_adjacent_directions": "邻近A\n邻近B\n邻近C\n邻近D",
    })
    assert len(capped.target_directions) == 10
    assert capped.target_directions[-2:] == ["邻近A", "邻近B"]

    # Review prompt, review input, review item_detail, greeting payload, and resume payload exclude removed fields.
    facts = _rich_facts()
    pref_payload = loaded["payload"]
    rev_in = build_review_input(
        job={"stable_job_id": "j_h", "title": "Python 后端", "company": "虚构公司", "employment_type": "full_time"},
        preparation={"duties": ["开发 API"], "requirements": [], "benefits": [], "unclassified": [], "city": "杭州", "salary": "20-25K"},
        fact_version_id="f1",
        facts=facts.model_dump(mode="json"),
        preference_version_id="p1",
        preferences=pref_payload,
        current_year_month="2026-12",
    )
    assert "acceptable_adjacent_directions" not in rev_in["preferences"]
    model_payload = build_model_payload(rev_in)
    assert "acceptable_adjacent_directions" not in model_payload["preferences"]
    assert "cities" not in model_payload["preferences"]

    sys_prompt = build_system_prompt(has_target_direction_filter=True)
    assert "可接受的相邻方向" not in sys_prompt
    assert "可接受相邻方向" not in sys_prompt

    frozen_stub = {
        "candidate_facts": facts.model_dump(mode="json"),
        "preferences": pref_payload,
        "resume_selection": candidate_selection_for_facts(facts).model_dump(mode="json"),
        "job": {"id": 1, "job_ref": "j_h", "title": "Python 后端", "company": "虚构公司"},
        "jd": {"duties": ["开发 API"], "requirements": [], "benefits": [], "unclassified": []},
        "limits": {"projects": 4, "project_items": 6, "skills": 9, "work_items": 6},
    }
    greet_payload, _ = build_greeting_model_payload(frozen_stub, current_year_month="2026-12")
    assert "acceptable_adjacent_directions" not in greet_payload["preferences"]
    res_payload, _ = build_resume_model_payload(frozen_stub, current_year_month="2026-12")
    assert "acceptable_adjacent_directions" not in res_payload["preferences"]

    # Save migrated preferences as current version and verify review item_detail API omits acceptable_adjacent_directions.
    job_id = add_review_job(db_path, 0)
    repo.publish_fact(facts, candidate_selection_for_facts(facts), {"kind": "manual"}, None)
    repo.save_preference(JobPreferences.model_validate(pref_payload), "pref_legacy_h")

    class StubReviewer:
        def review(self, request):
            return valid_response(request.review_input)

    app = FastAPI()
    security = LocalSecurity.create()
    app.add_middleware(LocalSecurityMiddleware, security=security)
    rev_svc = ReviewService(ReviewRepository(db_path), StubReviewer())
    app.state.review_service = rev_svc
    app.state.adapter_mode = "production"
    app.include_router(reviews_router)
    batch = rev_svc.create_batch(mode="production", job_ids=[job_id], quantity=None, search="", auto_generate_greetings=False)
    rev_svc._execute_batch(batch["id"], [item["id"] for item in batch["items"]])
    item_id = rev_svc.repository.batch(batch["id"])["items"][0]["id"]
    with TestClient(app, headers={"X-Session-Token": security.session_token, "Origin": "http://testserver"}) as client:
        detail = client.get(f"/api/reviews/items/{item_id}")
        assert detail.status_code == 200
        assert "acceptable_adjacent_directions" not in detail.json()["input_summary"]["preferences"]


def test_section_order_schema_preview_markup_page_fit_and_per_job_source_order(tmp_path: Path, monkeypatch):
    # 1. Invalid section_order rejected; default omitted with zero hash drift.
    with pytest.raises(ValidationError):
        CandidateFacts.model_validate({"section_order": ["summary", "skills"]})
    with pytest.raises(ValidationError):
        CandidateFacts.model_validate({"section_order": ["summary", "summary", "skills", "work_experiences", "projects", "education"]})

    default_facts = _rich_facts(section_order=list(DEFAULT_SECTION_ORDER))
    assert "section_order" not in default_facts.model_dump(mode="json")
    assert payload_hash(default_facts) == payload_hash(_rich_facts())

    custom_order = ["projects", "work_experiences", "education", "skills", "summary", "certificates"]
    custom_facts = _rich_facts(section_order=custom_order)
    assert custom_facts.model_dump(mode="json")["section_order"] == custom_order

    # 2. Master preview reflects custom section_order immediately.
    preview_html = render_master_preview_html(custom_facts.model_dump(mode="json"))
    headings = ["项目经历", "工作经历", "教育经历", "专业技能", "个人总结", "技能证书"]
    positions = [preview_html.index(f"<h2>{heading}</h2>") for heading in headings]
    assert positions == sorted(positions)

    # 3. Materialize + visual_markup + standard build_resume_markup + page_fit visual pruning respect section_order.
    path, jobs = stage5_database(tmp_path, 1)
    profiles = ProfileRepository(path)
    sel = candidate_selection_for_facts(custom_facts)
    sel.display_counts_confirmed = True
    sel.target_pages = "auto"
    sel.projects[0].fixed = True
    sel.work_experiences[0].fixed = True
    profiles.publish_fact(custom_facts, sel, {"kind": "manual"}, profiles.current_fact()["id"])
    mat_repo = MaterialRepository(path)
    row = mat_repo.create_request(jobs[0], None, "")
    frozen = mat_repo.validate_frozen(row)

    choice = content_choice({
        "projects": [{"id": "p_1", "content": [{"id": "p_1_c_1"}]}],
        "skills": [{"id": "sk_1"}],
        "work_experiences": [{"id": "w_1", "content": [{"id": "w_ov_1"}]}],
    })
    content = materialize_resume(frozen, choice)
    assert content["section_order"] == custom_order
    assert_verbatim(content, frozen)

    # Visual markup and standard markup emit in custom_order.
    vm_html = visual_markup(content)
    std_html = build_resume_markup({**content, "visual_template": None})
    for rendered in (vm_html, std_html):
        assert rendered.index("<h2>项目经历</h2>") < rendered.index("<h2>工作经历</h2>") < rendered.index("<h2>专业技能</h2>")

    # With skills placed after work_experiences and projects, tail-first visual pruning hits skills first!
    visual_entries = _candidate_entries_in_visual_order(choice, content, frozen, {})
    assert [e["kind"] for e in visual_entries] == ["project", "work", "skill"]
    pruned = next_prunable_candidate(choice, content, frozen, None, {})
    assert pruned is not None and pruned["kind"] == "skill"

    # 4. Per-job source_order overrides section_order and preserves it across subsequent layout reflow.
    class MemoryRenderer:
        def render(self, request_id, version_id, content, layout):
            return {"pages": []}

    class StubAdapter:
        def generate(self, req):
            if req.stage == "greeting":
                return canonical_json({
                    "schema_version": "job-greeting-v2",
                    "text": "您好，有丰富 Python 与分布式系统实践经验，期待交流。",
                    "evidence_ids": ["sk_1"],
                })
            return canonical_json({
                "schema_version": OUTPUT_SCHEMA_VERSION,
                "project_ids": ["P1"],
                "project_content_ids": {"P1": ["P1-1"]},
                "skill_ids": ["S1", "S2"],
                "work_content_ids": {"W1": ["W1-1"]},
            })

    service = MaterialService(mat_repo, MemoryRenderer(), StubAdapter())
    monkeypatch.setattr(service, "start", lambda: None)
    service._execute(mat_repo.claim_next())
    v1 = mat_repo.request(row["id"])["resume_versions"][0]
    assert v1["content"]["section_order"] == custom_order

    per_job_order = ["skills", "projects", "work_experiences", "summary", "education", "certificates"]
    order_payload = content_choice(v1["content"]).model_dump()
    order_payload["section_order"] = per_job_order
    req_reorder = service.source_order(v1["id"], v1["id"], order_payload)
    service._execute(mat_repo.claim_next())
    v2 = mat_repo.request(req_reorder["id"])["resume_versions"][0]
    assert v2["content"]["section_order"] == per_job_order

    # Subsequent layout reflow preserves per_job_order.
    req_reflow = service.reflow(v2["id"], v2["id"], {"font_size_px": 12.0, "line_height": 1.32, "page_margin_mm": 11})
    service._execute(mat_repo.claim_next())
    v3 = mat_repo.request(req_reflow["id"])["resume_versions"][0]
    assert v3["content"]["section_order"] == per_job_order

    # Restoring default section_order removes content["section_order"] cleanly.
    restore_payload = content_choice(v3["content"]).model_dump()
    restore_payload["section_order"] = list(DEFAULT_SECTION_ORDER)
    req_restore = service.source_order(v3["id"], v3["id"], restore_payload)
    service._execute(mat_repo.claim_next())
    v4 = mat_repo.request(req_restore["id"])["resume_versions"][0]
    assert "section_order" not in v4["content"]

    # assert_verbatim still blocks text tampering even when section_order differs.
    tampered = deepcopy(v2["content"])
    tampered["skills"][0]["text"] = "篡改技能"
    with pytest.raises(ValueError, match="RESUME_TEXT_NOT_VERBATIM"):
        assert_verbatim(tampered, frozen)

    # API route validation rejects duplicate section keys on /resumes/source-order.
    app = FastAPI()
    security = LocalSecurity.create()
    app.add_middleware(LocalSecurityMiddleware, security=security)
    app.state.material_service = service
    app.include_router(materials_router)
    app.add_exception_handler(RequestValidationError, validation_handler)
    app.add_exception_handler(ApiProblem, api_problem_handler)
    with TestClient(app, headers={"X-Session-Token": security.session_token, "Origin": "http://testserver"}) as client:
        bad_order = {
            "resume_version_id": v4["id"],
            "expected_current_resume_id": v4["id"],
            **content_choice(v4["content"]).model_dump(),
            "section_order": ["skills", "skills", "projects", "work_experiences", "summary", "education"],
        }
        res_bad = client.post("/api/materials/resumes/source-order", json=bad_order)
        assert res_bad.status_code == 422


def test_actual_count_selection_defaults_first_manual_save_and_legacy_project_groups(tmp_path: Path):
    facts = _rich_facts()
    # Add legacy project group on project 1 to verify legacy read/render compatibility.
    facts_dict = facts.model_dump(mode="json")
    facts_dict["projects"][0]["groups"] = [{"id": "pg_legacy", "title": "历史分组", "source": _src()}]
    facts_dict["projects"][0]["content"][-1]["group_id"] = "pg_legacy"
    facts = CandidateFacts.model_validate(facts_dict)

    # 1. candidate_selection_for_facts uses actual counts (not capped at 3/4/7).
    sel = candidate_selection_for_facts(facts)
    assert sel.project_display_count == 4
    assert sel.project_item_display_count == 6
    assert sel.skill_display_count == 9
    assert sel.work_item_display_count == 6
    assert sel.projects[0].item_display_count == 6
    assert sel.work_experiences[0].item_display_count == 5
    assert sel.work_experiences[0].group_selections[0].item_display_count == 6

    # 2. First manual save initializes selection to actual counts when selection is None or blank.
    db_path = tmp_path / "runtime" / "manual.sqlite3"
    initialize_database(db_path)
    repo = ProfileRepository(db_path)
    imports = ImportManager(tmp_path / "imports", tmp_path / "pdftotext.exe")
    service = ProfileService(repo, imports)

    first = service.save_fact(facts, None, None, None)
    saved_sel = first["selection"]["payload"]
    assert saved_sel["project_display_count"] == 4
    assert saved_sel["project_item_display_count"] == 6
    assert saved_sel["skill_display_count"] == 9
    assert saved_sel["work_item_display_count"] == 6
    assert saved_sel["projects"][0]["item_display_count"] == 6
    assert saved_sel["work_experiences"][0]["item_display_count"] == 5
    assert saved_sel["work_experiences"][0]["group_selections"][0]["item_display_count"] == 6

    # 3. Adding a new project in manual edit initializes its item_display_count to actual item count.
    edited = facts.model_copy(deep=True)
    edited_dict = edited.model_dump(mode="json")
    edited_dict["projects"].append({
        "id": "p_5",
        "name": "TEST ONLY 新增项目5",
        "role": "开发",
        "time": "2026",
        "source": _src(),
        "content": [
            {"id": f"p_5_c_{i}", "text": f"TEST ONLY 新增要点 {i}", "source": _src()}
            for i in range(1, 8)
        ],
    })
    edited_facts = CandidateFacts.model_validate(edited_dict)
    reconciled = selection_after_fact_edit(facts, edited_facts, ResumeSelection.model_validate(saved_sel))
    p5_sel = next(p for p in reconciled.projects if p.id == "p_5")
    assert p5_sel.item_display_count == 7

    # 4. Legacy project with groups still renders cleanly in master preview & standard markup.
    master_html = render_master_preview_html(facts.model_dump(mode="json"))
    assert "TEST ONLY 项目 1 要点 6" in master_html
    std_html = build_resume_markup({
        "basic_info": facts_dict["basic_info"],
        "summary": facts_dict["summary"],
        "skills": facts_dict["skills"],
        "work_experiences": facts_dict["work_experiences"],
        "projects": facts_dict["projects"],
        "education": facts_dict["education"],
        "certificates": facts_dict["certificates"],
    })
    assert "历史分组" in std_html
