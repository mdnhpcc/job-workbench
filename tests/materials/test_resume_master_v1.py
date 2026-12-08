"""Step 1 tests for flexible master capacity, modes, conversion reconciliation, and sandboxed preview."""
from __future__ import annotations

import base64
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend.app import api_problem_handler, validation_handler
from backend.local_security import ApiProblem
from backend.materials.presentation import markup, render_master_preview_html
from backend.profiles.imports import ImportManager
from backend.profiles.repository import ProfileRepository
from backend.profiles.routes import router as profile_router
from backend.profiles.schemas import (
    CandidateFacts,
    ParentSelection,
    ResumeSelection,
    canonical_json,
    payload_hash,
)
from backend.profiles.service import ProfileService
from tests.support.profile_fixtures import facts_at_limits, source, text
from tests.support.material_fixtures import stage5_database

PROJECT = Path(__file__).resolve().parents[2]
POPPLER_PDFTOTEXT = PROJECT / "work/environment/poppler/poppler-26.09.0/Library/bin/pdftotext.exe"


def _build_client(tmp_path):
    path, _ = stage5_database(tmp_path, 1)
    repo = ProfileRepository(path)
    manager = ImportManager(tmp_path / "imports", POPPLER_PDFTOTEXT)
    service = ProfileService(repo, manager)
    app = FastAPI()
    app.state.profile_service = service
    app.state.adapter_mode = "fixture"
    app.include_router(profile_router)
    app.add_exception_handler(RequestValidationError, validation_handler)
    app.add_exception_handler(ApiProblem, api_problem_handler)
    return TestClient(app), repo, manager, service


def test_ac1_multi_subproject_work_11_plus_bullets_import_save_and_reload(tmp_path):
    client, repo, manager, _ = _build_client(tmp_path)
    model_json = {
        "schema_version": "resume-import-v2",
        "basic_info": [
            {"label": "姓名", "text": "TEST ONLY 候选人"},
            {"label": "手机", "text": "13800000000"},
            {"label": "现居城市", "text": "深圳"},
        ],
        "summary": [],
        "education": ["TEST ONLY 大学 | 计算机 | 本科 | 2020-2024"],
        "certificates": [],
        "skills": ["Python", "FastAPI", "Vue"],
        "projects": [],
        "work_experiences": [
            {
                "company": "TEST ONLY 云计算研究院",
                "position": "开发工程师",
                "time": "2025.03 - 2026.07",
                "content": [],
                "groups": [
                    {
                        "title": "电商多仓发货异常工作台",
                        "title_kind": "content",
                        "time": "2025.04 - 2025.08",
                        "tech_stack": "技术栈：Python、FastAPI、MySQL、Vue",
                        "items": [f"TEST ONLY 电商要点 {i}" for i in range(1, 7)],
                    },
                    {
                        "title": "陶瓷酒瓶品检机",
                        "title_kind": "content",
                        "time": "2025.08 - 2026.07",
                        "tech_stack": "Spring Boot、Vue、Socket",
                        "items": [f"TEST ONLY 品检要点 {i}" for i in range(1, 6)],
                    },
                ],
            }
        ],
        "unclassified": [],
    }

    class Stub:
        def invoke(self, system, user):
            return canonical_json(model_json)

    manager.model_adapter = Stub()
    raw = b"# TEST ONLY multi subproject resume"
    intent = manager.create_intent("nested.md", len(raw))
    preview = manager.create_preview(intent["intent_token"], "nested.md", base64.b64encode(raw).decode(), "model")
    classified = manager.classify_preview(preview["preview_id"], True)

    assert classified["validation_error"] is None
    work = classified["facts"]["work_experiences"][0]
    assert len(work["content"]) == 11
    assert len(work["groups"]) == 2
    assert work["groups"][0]["time"] == "2025.04 - 2025.08"
    assert work["groups"][0]["tech_stack"] == "Python、FastAPI、MySQL、Vue"
    assert work["groups"][1]["tech_stack"] == "Spring Boot、Vue、Socket"

    current = repo.current_fact()
    resp = client.post(
        "/api/candidate/facts",
        json={
            "expected_current_fact_version_id": current["id"],
            "payload": classified["facts"],
            "import_preview_id": classified["preview_id"],
            "review_confirmed": True,
        },
    )
    assert resp.status_code == 200, resp.text
    reloaded = client.get("/api/candidate/current").json()["facts"]["payload"]
    assert len(reloaded["work_experiences"][0]["content"]) == 11
    assert reloaded["work_experiences"][0]["groups"][0]["time"] == "2025.04 - 2025.08"
    assert reloaded["work_experiences"][0]["groups"][0]["tech_stack"] == "Python、FastAPI、MySQL、Vue"


def test_ac2_new_limits_and_plus_one_localized_errors(tmp_path):
    client, repo, _, _ = _build_client(tmp_path)
    maxed = facts_at_limits().model_dump(mode="json")
    current = repo.current_fact()
    ok_resp = client.post(
        "/api/candidate/facts",
        json={"expected_current_fact_version_id": current["id"], "payload": maxed},
    )
    assert ok_resp.status_code == 200, ok_resp.text
    current_id = ok_resp.json()["facts"]["id"]

    # Exceeding work manual items (21 > 20) reports exact localized message
    over_work = deepcopy(maxed)
    over_work["work_experiences"][0]["content"].append(text("work_extra", 99).model_dump(mode="json"))
    err_resp = client.post(
        "/api/candidate/facts",
        json={"expected_current_fact_version_id": current_id, "payload": over_work},
    )
    assert err_resp.status_code == 422
    issues = err_resp.json()["error"]["issues"]
    assert any("最多允许20条正文" in issue["message"] for issue in issues)
    assert any("工作经历" in issue["location"] for issue in issues)

    # Exceeding skills (16 > 15) reports capacity error
    over_skills = deepcopy(maxed)
    over_skills["skills"].append(text("skill_extra", 99).model_dump(mode="json"))
    err_skills = client.post(
        "/api/candidate/facts",
        json={"expected_current_fact_version_id": current_id, "payload": over_skills},
    )
    assert err_skills.status_code == 422 and err_skills.json()["error"]["code"] == "CAPACITY_EXCEEDED"


def test_ac3_four_resume_modes_and_empty_sections_hidden_in_preview(tmp_path):
    client, repo, _, _ = _build_client(tmp_path)
    base = {
        "basic_info": [{"id": "b1", "label": "姓名", "text": "TEST ONLY", "source": {"kind": "manual", "locator": "manual-editor"}}],
        "summary": [],
        "education": [],
        "certificates": [],
        "skills": [],
        "projects": [],
        "work_experiences": [],
    }
    work_only = {
        **deepcopy(base),
        "work_experiences": [
            {
                "id": "w1",
                "company": "TEST ONLY 纯工作公司",
                "position": "",
                "time": "",
                "source": {"kind": "manual", "locator": "manual-editor"},
                "content": [{"id": "wb1", "text": "完成核心交付", "source": {"kind": "manual", "locator": "manual-editor"}}],
            }
        ],
    }
    preview = client.post("/api/candidate/facts/preview", json={"payload": work_only})
    assert preview.status_code == 200
    rendered = preview.json()["html"]
    assert "工作经历" in rendered
    for hidden in ("项目经历", "个人总结", "专业技能", "教育经历", "技能证书", "技术栈："):
        assert hidden not in rendered
    assert '<p class="position">' not in rendered

    project_only = {
        **deepcopy(base),
        "projects": [
            {
                "id": "p1",
                "name": "TEST ONLY 独立项目",
                "role": "",
                "time": "",
                "source": {"kind": "manual", "locator": "manual-editor"},
                "content": [{"id": "pb1", "text": "纯项目要点", "source": {"kind": "manual", "locator": "manual-editor"}}],
            }
        ],
    }
    preview_proj = client.post("/api/candidate/facts/preview", json={"payload": project_only})
    assert preview_proj.status_code == 200
    assert "项目经历" in preview_proj.json()["html"] and "工作经历" not in preview_proj.json()["html"]


def test_ac5_ac8_header_extra_limit_work_title_and_sandboxed_preview(tmp_path):
    client, repo, _, _ = _build_client(tmp_path)
    payload = {
        "basic_info": [
            {"id": "b_name", "label": "姓名", "text": "TEST ONLY", "source": {"kind": "manual", "locator": "manual-editor"}},
            {"id": "b1", "label": "现居城市", "text": "广州", "source": {"kind": "manual", "locator": "manual-editor"}, "show_in_header": True},
            {"id": "b2", "label": "工作年限", "text": "3年", "source": {"kind": "manual", "locator": "manual-editor"}, "show_in_header": True},
            {"id": "b3", "label": "GitHub", "text": "github.com/test", "source": {"kind": "manual", "locator": "manual-editor"}, "show_in_header": True},
            {"id": "b4", "label": "作品集", "text": "demo.test", "source": {"kind": "manual", "locator": "manual-editor"}, "show_in_header": True},
            {"id": "b5", "label": "隐藏备注", "text": "不应展示", "source": {"kind": "manual", "locator": "manual-editor"}},
        ],
        "summary": [],
        "education": [
            {"id": "e1", "text": "测试大学 | 计算机 | 本科 | 2018-2022", "source": {"kind": "manual", "locator": "manual-editor"}},
            {"id": "e2", "text": "测试学院 | 软件工程 | 硕士 | 2022-2025", "source": {"kind": "manual", "locator": "manual-editor"}},
        ],
        "certificates": [],
        "skills": [],
        "projects": [
            {
                "id": "p1",
                "name": "独立作品",
                "role": "作者",
                "time": "2026",
                "tech_stack": "技术栈：Vue、TypeScript",
                "source": {"kind": "manual", "locator": "manual-editor"},
                "content": [{"id": "pc1", "text": "项目要点", "source": {"kind": "manual", "locator": "manual-editor"}}],
            }
        ],
        "work_experiences": [
            {
                "id": "w1",
                "company": "测试公司",
                "position": "实习生",
                "time": "2025",
                "source": {"kind": "manual", "locator": "manual-editor"},
                "groups": [
                    {
                        "id": "g1",
                        "title": "子模块A",
                        "title_kind": "content",
                        "time": "2025.04 - 2025.08",
                        "tech_stack": "Python、FastAPI",
                        "source": {"kind": "manual", "locator": "manual-editor"},
                    }
                ],
                "content": [{"id": "wc1", "text": "子模块要点", "group_id": "g1", "source": {"kind": "manual", "locator": "manual-editor"}}],
            }
        ],
        "work_section_title": "实习经历",
    }

    preview_html = client.post("/api/candidate/facts/preview", json={"payload": payload}).json()["html"]
    assert "<h2>实习经历</h2>" in preview_html
    assert "现居城市：广州" in preview_html and "作品集：demo.test" in preview_html
    assert "隐藏备注" not in preview_html
    assert preview_html.count("技术栈：") == 2
    assert "技术栈：技术栈：" not in preview_html
    assert '<div class="experience-head work-project-head"><h3 class="work-project">子模块A</h3><strong class="date">2025.04 - 2025.08</strong></div>' in preview_html
    assert "测试大学 | 计算机 | 本科 | 2018-2022" in preview_html
    assert "测试学院 | 软件工程 | 硕士 | 2022-2025" in preview_html
    assert not re.search(r"<script|src=|href=|url\(", preview_html, re.I)

    current = repo.current_fact()
    saved = client.post("/api/candidate/facts", json={"expected_current_fact_version_id": current["id"], "payload": payload})
    assert saved.status_code == 200
    assert saved.json()["facts"]["payload"]["work_section_title"] == "实习经历"

    # 5th header extra field rejected with 422
    too_many_header = deepcopy(payload)
    too_many_header["basic_info"][-1]["show_in_header"] = True
    rejected = client.post(
        "/api/candidate/facts",
        json={"expected_current_fact_version_id": saved.json()["facts"]["id"], "payload": too_many_header},
    )
    assert rejected.status_code == 422
    assert any("最多只能勾选 4 项" in issue["message"] for issue in rejected.json()["error"]["issues"])


def test_ac4_ac6_legacy_hash_zero_drift_and_selection_reconciliation_on_conversion(tmp_path):
    # Legacy JSON hash must remain 100% identical
    legacy = {
        "basic_info": [{"id": "b1", "label": "姓名", "text": "旧版用户", "source": {"kind": "manual", "locator": "manual-editor"}}],
        "education": [],
        "certificates": [],
        "projects": [
            {
                "id": "p1",
                "name": "旧项目",
                "role": "开发",
                "time": "2024",
                "source": {"kind": "manual", "locator": "manual-editor"},
                "content": [{"id": "pc1", "text": "旧项目要点", "source": {"kind": "manual", "locator": "manual-editor"}}],
            }
        ],
        "work_experiences": [
            {
                "id": "w1",
                "company": "旧公司",
                "position": "工程师",
                "time": "2024",
                "source": {"kind": "manual", "locator": "manual-editor"},
                "groups": [{"id": "g1", "title": "旧子项目", "title_kind": "content", "source": {"kind": "manual", "locator": "manual-editor"}}],
                "content": [
                    {"id": "wc1", "text": "公司要点", "source": {"kind": "manual", "locator": "manual-editor"}},
                    {"id": "wc2", "text": "子项目要点", "group_id": "g1", "source": {"kind": "manual", "locator": "manual-editor"}},
                ],
            }
        ],
        "skills": [{"id": "s1", "text": "Python", "source": {"kind": "manual", "locator": "manual-editor"}}],
    }
    validated = CandidateFacts.model_validate(legacy)
    assert validated.model_dump(mode="json") == legacy
    assert payload_hash(validated) == hashlib.sha256(canonical_json(legacy).encode("utf-8")).hexdigest()

    # Publish legacy facts + rich selection, then edit text & convert subproject <-> project
    client, repo, _, service = _build_client(tmp_path)
    sel = ResumeSelection(
        projects=[ParentSelection(id="p1", fixed=True, fixed_content_ids=["pc1"])],
        work_experiences=[ParentSelection(id="w1", fixed=True, fixed_content_ids=["wc1"], candidate_content_ids=["wc2"])],
        fixed_skill_ids=["s1"],
        project_display_count=2,
        project_item_display_count=3,
        skill_display_count=2,
        work_item_display_count=3,
        display_counts_confirmed=True,
    )
    saved = service.save_fact(validated, repo.current_fact()["id"], sel, None)

    # Convert g1 (with wc2) into a new project p2, and edit wc1 text (typo fix)
    converted = deepcopy(saved["facts"]["payload"])
    converted["work_experiences"][0]["content"][0]["text"] = "公司要点（已修订错别字）"
    converted["work_experiences"][0]["groups"] = []
    moved_wc2 = converted["work_experiences"][0]["content"].pop(1)
    moved_wc2.pop("group_id", None)
    converted["projects"].append({
        "id": "p2",
        "name": "旧子项目",
        "role": "工程师",
        "time": "",
        "tech_stack": "FastAPI",
        "source": {"kind": "manual", "locator": "manual-editor"},
        "content": [moved_wc2],
    })
    res = client.post(
        "/api/candidate/facts",
        json={
            "expected_current_fact_version_id": saved["facts"]["id"],
            "payload": converted,
            "selection": saved["selection"]["payload"],
        },
    )
    assert res.status_code == 200, res.text
    next_sel = res.json()["selection"]["payload"]
    # Existing choices & counts remain intact; wc2 migrated to p2 cleanly!
    assert next_sel["display_counts_confirmed"] is True
    assert next_sel["project_display_count"] == 2
    assert next_sel["fixed_skill_ids"] == ["s1"]
    assert next_sel["projects"][0]["fixed"] is True
    assert next_sel["projects"][0]["fixed_content_ids"] == ["pc1"]
    assert next_sel["work_experiences"][0]["fixed_content_ids"] == ["wc1"]
    assert next_sel["work_experiences"][0]["candidate_content_ids"] == []
    assert next_sel["projects"][1]["id"] == "p2"
    assert next_sel["projects"][1]["candidate_content_ids"] == ["wc2"]


def test_ac7_scanned_pdf_clear_error_message(tmp_path):
    client, _, _, _ = _build_client(tmp_path)
    pdf_path = tmp_path / "scan.pdf"
    Image.new("RGB", (20, 20), (255, 255, 255)).save(pdf_path, format="PDF")
    raw = pdf_path.read_bytes()
    intent = client.post("/api/candidate/import-intents", json={"filename": "scan.pdf", "size": len(raw)}).json()
    resp = client.post(
        "/api/candidate/import-previews",
        json={
            "intent_token": intent["intent_token"],
            "filename": "scan.pdf",
            "content_base64": base64.b64encode(raw).decode(),
            "flow": "model",
        },
    )
    assert resp.status_code == 400
    err = resp.json()["error"]
    assert err["code"] == "IMPORT_PDF_NO_TEXT"
    assert "扫描件或图片版" in err["message"] and "手工录入" in err["message"]
