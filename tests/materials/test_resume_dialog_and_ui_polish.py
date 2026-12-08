"""Batch J acceptance tests: centered resume identity, single-row experience header,
literal @page margin cascade, local_reflow frozen validation without prompt lock,
PNG download endpoint, and real Chromium sequential reflow + PNG download."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfWriter
import pytest

from backend.app import api_problem_handler, validation_handler
from backend.local_security import ApiProblem
from backend.materials.materializer import materialize_resume
from backend.materials.presentation import markup, render_master_preview_html
from backend.materials.prompts import PROMPT_READABLE_VERSION
from backend.materials.renderer import ResumeRenderer, layout_css_vars
from backend.materials.repository import MaterialIntegrityError, MaterialRepository
from backend.materials.routes import router as material_router
from backend.materials.service import MaterialService
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import CandidateFacts, ResumeSelection, candidate_selection_for_facts, canonical_json, payload_hash
from backend.reviews.input_builder import sha256_text
from tests.support.material_fixtures import stage5_database

PROJECT_ROOT = Path(__file__).resolve().parents[2]
POPPLER = PROJECT_ROOT / "work/environment/poppler/poppler-26.09.0/Library/bin"


def _src():
    return {"kind": "manual", "locator": "test-only"}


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


def _sample_facts() -> CandidateFacts:
    return CandidateFacts.model_validate({
        "basic_info": [
            {"id": "b_name", "label": "姓名", "text": "TEST ONLY 候选人", "source": _src()},
            {"id": "b_phone", "label": "手机", "text": "13800001111", "source": _src()},
            {"id": "b_email", "label": "邮箱", "text": "test@example.invalid", "source": _src()},
            {"id": "b_wechat", "label": "微信", "text": "test_wechat", "source": _src()},
            {"id": "b_city", "label": "现居城市", "text": "深圳", "show_in_header": True, "source": _src()},
        ],
        "summary": [{"id": "sum_1", "text": "TEST ONLY 专注 Python 与 FastAPI 后端研发。", "source": _src()}],
        "education": [{"id": "edu_1", "text": "TEST ONLY 大学 | 计算机 | 本科 | 2018-2022", "source": _src()}],
        "certificates": [{"id": "cert_1", "text": "TEST ONLY 软考高级", "source": _src()}],
        "skills": [
            {"id": "sk_1", "text": "Python / FastAPI 后端开发与接口测试", "source": _src()},
            {"id": "sk_2", "text": "SQLite / PostgreSQL 事务设计与索引优化", "source": _src()},
        ],
        "projects": [
            {
                "id": "p1",
                "name": "TEST ONLY 求职工作台",
                "role": "核心开发者",
                "time": "2025.01 - 2026.06",
                "tech_stack": "Python、FastAPI、Vue",
                "source": _src(),
                "content": [
                    {"id": "pc1", "text": "TEST ONLY 完成本地多页面简历生成与版面微调。", "source": _src()},
                    {"id": "pc2", "text": "TEST ONLY 构建可验证数据快照与离线回归测试套件。", "source": _src()},
                ],
            },
            {
                "id": "p2",
                "name": "TEST ONLY 无角色项目",
                "role": "",
                "time": "2024.01 - 2024.12",
                "source": _src(),
                "content": [
                    {"id": "pc3", "text": "TEST ONLY 独立完成后端调度与任务状态持久化。", "source": _src()},
                ],
            },
        ],
        "work_experiences": [
            {
                "id": "w1",
                "company": "TEST ONLY 虚构云科技有限公司",
                "position": "高级后端工程师",
                "time": "2024.06 - 2026.05",
                "source": _src(),
                "content": [
                    {"id": "wc1", "text": "TEST ONLY 主导服务拆分与异步任务管线可靠性改造。", "source": _src()},
                    {"id": "wc2", "text": "TEST ONLY 优化数据库事务锁冲突与高并发查询响应。", "source": _src()},
                ],
            }
        ],
    })


def _setup_ready_job(root: Path) -> tuple[Path, int, MaterialRepository]:
    db_path, _ = stage5_database(root, 1)
    facts = _sample_facts()
    selection = candidate_selection_for_facts(facts)
    selection.display_counts_confirmed = True
    selection.target_pages = "auto"
    selection.fixed_skill_ids = ["sk_1", "sk_2"]
    selection.candidate_skill_ids = []
    for proj in selection.projects:
        proj.fixed = True
        proj.fixed_content_ids = [item.id for item in next(p for p in facts.projects if p.id == proj.id).content]
        proj.candidate_content_ids = []
        proj.item_display_count = len(proj.fixed_content_ids)
    for work in selection.work_experiences:
        work.fixed = True
        work.fixed_content_ids = [item.id for item in next(w for w in facts.work_experiences if w.id == work.id).content]
        work.candidate_content_ids = []
        work.item_display_count = len(work.fixed_content_ids)
    profiles = ProfileRepository(db_path)
    current = profiles.current_fact()
    profiles.publish_fact(facts, selection, {"kind": "manual", "locator": "test-only"}, current["id"])
    return db_path, 1, MaterialRepository(db_path)


def _create_app(service: MaterialService) -> TestClient:
    app = FastAPI()
    app.state.material_service = service
    app.state.adapter_mode = "fixture"
    app.include_router(material_router)
    app.add_exception_handler(RequestValidationError, validation_handler)
    app.add_exception_handler(ApiProblem, api_problem_handler)
    return TestClient(app)


def test_centered_identity_and_single_row_experience_head():
    facts = _sample_facts().model_dump(mode="json")
    rendered = render_master_preview_html(facts)
    assert '<p class="position">' not in rendered
    assert ".identity{flex:0 1 auto;min-width:0;text-align:center}" in rendered
    assert ".contact-primary{display:flex;flex-wrap:wrap;justify-content:center;gap:0 9pt}" in rendered
    assert ".contact-wechat{text-align:center;padding-left:0}" in rendered
    assert ".contact-extra{display:flex;flex-wrap:wrap;justify-content:center;" in rendered
    assert ".experience-head{display:grid;grid-template-columns:minmax(0,1fr) auto minmax(0,1fr)" in rendered

    assert (
        '<div class="experience-head"><h3>TEST ONLY 虚构云科技有限公司</h3>'
        '<span class="experience-role">高级后端工程师</span>'
        '<strong class="date">2024.06 - 2026.05</strong></div>'
    ) in rendered
    assert (
        '<div class="experience-head"><h3>TEST ONLY 求职工作台</h3>'
        '<span class="experience-role">核心开发者</span>'
        '<strong class="date">2025.01 - 2026.06</strong></div>'
    ) in rendered
    assert '<div class="experience-head"><h3>TEST ONLY 无角色项目</h3><strong class="date">2024.01 - 2024.12</strong></div>' in rendered

    # Also verify markup() directly omits empty role span
    body_html = markup(facts)
    assert body_html.count('<span class="experience-role">') == 2


def test_layout_css_vars_emits_literal_page_margins_and_template_puts_layout_css_last(tmp_path: Path):
    standard = layout_css_vars({"font_size_px": 12.6, "line_height": 1.42, "page_margin_mm": 14})
    compact = layout_css_vars({"font_size_px": 12.0, "line_height": 1.32, "page_margin_mm": 11})
    relaxed = layout_css_vars({"font_size_px": 13.4, "line_height": 1.52, "page_margin_mm": 16})

    assert ":root{--body-size:9.45pt;" in standard and "@page{margin:62.25pt 75.75pt 50.67pt}" in standard
    assert ":root{--body-size:9.00pt;" in compact and "@page{margin:48.91pt 59.52pt 39.81pt}" in compact
    assert ":root{--body-size:10.05pt;" in relaxed and "@page{margin:71.14pt 86.57pt 57.91pt}" in relaxed

    renderer = _renderer(tmp_path)
    content = {
        **_sample_facts().model_dump(mode="json"),
        "visual_template": "visual-master-v2",
        "template_flow": "general-v1",
    }
    compiled, _ = renderer._compile_html(content, {"font_size_px": 12.0, "line_height": 1.32, "page_margin_mm": 11})
    assert "margin:var(--page-margin-top" not in compiled
    assert compiled.index(compact) > compiled.index("@page{size:A4;margin:62.25pt 75.75pt 50.67pt}")
    assert compiled.index(compact) < compiled.index("</style>")


def test_local_reflow_and_source_order_succeed_with_prompt_hash_drift_but_still_reject_frozen_hash_tampering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    db_path, job_id, repo = _setup_ready_job(tmp_path)
    # Prepare fake renderer that produces distinct deterministic PNG/PDF artifacts without launching Chromium
    materials_root = tmp_path / "materials"

    class FakeRenderer:
        def __init__(self, root: Path):
            self.root = root
            self.template = PROJECT_ROOT / "templates/resume_v1.html"

        def measure_pdf(self, request_id, content, layout):
            return 1, 0.72

        def render(self, request_id, resume_id, content, layout):
            target = self.root / request_id / resume_id
            target.mkdir(parents=True, exist_ok=True)
            html_path = target / "resume.html"
            pdf_path = target / "resume.pdf"
            png_path = target / "page-1.png"
            html_bytes = f"<html><style>{layout_css_vars(layout)}</style><body>{canonical_json(content)}</body></html>".encode()
            pdf_bytes = f"%PDF-1.4\n{canonical_json(layout)}\n".encode()
            png_bytes = b"\x89PNG\r\n\x1a\n" + hashlib.sha256(canonical_json(layout).encode()).digest()
            html_path.write_bytes(html_bytes)
            pdf_path.write_bytes(pdf_bytes)
            png_path.write_bytes(png_bytes)
            return {
                "html": {"path": str(html_path), "bytes": len(html_bytes), "sha256": hashlib.sha256(html_bytes).hexdigest()},
                "pdf": {
                    "path": str(pdf_path),
                    "bytes": len(pdf_bytes),
                    "sha256": hashlib.sha256(pdf_bytes).hexdigest(),
                    "page_count": 1,
                    "a4_points": [595.28, 841.89],
                    "last_page_fill_ratio": 0.72,
                },
                "pages": [
                    {"page": 1, "path": str(png_path), "bytes": len(png_bytes), "sha256": hashlib.sha256(png_bytes).hexdigest()}
                ],
            }

        def verify_artifact(self, artifact, request_id=None, resume_id=None):
            return None

        def verify_page(self, path, expected_sha):
            assert hashlib.sha256(Path(path).read_bytes()).hexdigest() == expected_sha
            return Path(path)

    service = MaterialService(repo, FakeRenderer(materials_root), mode="fixture")
    monkeypatch.setattr(service, "cleanup_job", lambda _: None)
    monkeypatch.setattr(service, "start", lambda: None)

    req = repo.create_request(job_id, None, "TEST ONLY", mode="fake")
    service._execute(repo.claim_next())
    done = repo.request(req["id"])
    assert done["status"] == "completed", done["error_code"]
    res1 = done["resume_versions"][-1]

    # Simulate SYSTEM_PROMPT_SHA256 drift between original generation and later local_reflow / source_order
    monkeypatch.setattr("backend.materials.repository.SYSTEM_PROMPT_SHA256", "0" * 64)

    # Full LLM regeneration would fail validate_frozen(require_current_job=True),
    with pytest.raises(MaterialIntegrityError, match="MATERIAL_CONTRACT_VERSION_DRIFT"):
        repo.validate_frozen(repo.request(req["id"]), require_current_job=True)

    # Whereas local_reflow & _execute(local_reflow) & source_order succeed!
    reflow_req = service.reflow(res1["id"], res1["id"], {"font_size_px": 12.0, "line_height": 1.32, "page_margin_mm": 11})
    service._execute(repo.claim_next())
    reflow_done = repo.request(reflow_req["id"])
    assert reflow_done["status"] == "completed", reflow_done["error_code"]
    res2 = reflow_done["resume_versions"][-1]
    assert res2["artifact"]["page_fit"]["applied_layout"] == {"font_size_px": 12.0, "line_height": 1.32, "page_margin_mm": 11}

    order = {
        "project_ids": ["p1", "p2"],
        "project_content_ids": {"p1": ["pc2", "pc1"], "p2": ["pc3"]},
        "skill_ids": ["sk_2", "sk_1"],
        "work_content_ids": {"w1": ["wc2", "wc1"]},
    }
    order_req = service.source_order(res2["id"], res2["id"], order)
    service._execute(repo.claim_next())
    order_done = repo.request(order_req["id"])
    assert order_done["status"] == "completed", order_done["error_code"]
    res3 = order_done["resume_versions"][-1]
    assert [s["id"] for s in res3["content"]["skills"]] == ["sk_2", "sk_1"]

    # Tampering with frozen_input_sha256 must STILL be rejected even for local_reflow!
    tampered_row = repo.request(reflow_req["id"])
    tampered_row["frozen_input"]["greeting_preference"] = "TAMPERED"
    with pytest.raises(MaterialIntegrityError, match="MATERIAL_INPUT_HASH_DRIFT"):
        repo.validate_frozen(tampered_row, require_current_job=False)


def test_png_download_endpoint_returns_attachment_and_rejects_invalid_pages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _, job_id, repo = _setup_ready_job(tmp_path)
    renderer = _renderer(tmp_path)
    service = MaterialService(repo, renderer, mode="fixture")
    monkeypatch.setattr(service, "cleanup_job", lambda _: None)
    monkeypatch.setattr(service, "start", lambda: None)

    req = repo.create_request(job_id, None, "TEST ONLY", mode="fake")
    frozen = repo.validate_frozen(req)
    # Build minimal artifact directly via pypdf / Pillow to stay fast & offline
    target = renderer.root / req["id"] / "resume_png_test"
    target.mkdir(parents=True, exist_ok=True)
    html_path = target / "resume.html"
    pdf_path = target / "resume.pdf"
    png_path = target / "page-1.png"
    html_path.write_text("<html><body>TEST ONLY</body></html>", encoding="utf-8")
    writer = PdfWriter()
    writer.add_blank_page(width=595.28, height=841.89)
    with pdf_path.open("wb") as stream:
        writer.write(stream)
    Image.new("RGB", (595, 842), (255, 255, 255)).save(png_path, format="PNG")

    artifact = {
        "html": {"path": str(html_path), "bytes": html_path.stat().st_size, "sha256": hashlib.sha256(html_path.read_bytes()).hexdigest()},
        "pdf": {
            "path": str(pdf_path),
            "bytes": pdf_path.stat().st_size,
            "sha256": hashlib.sha256(pdf_path.read_bytes()).hexdigest(),
            "page_count": 1,
            "a4_points": [595.28, 841.89],
        },
        "pages": [
            {"page": 1, "path": str(png_path), "bytes": png_path.stat().st_size, "sha256": hashlib.sha256(png_path.read_bytes()).hexdigest()}
        ],
    }
    claimed = repo.claim_next()
    content = {**frozen["candidate_facts"], "visual_template": "visual-master-v2", "template_flow": "general-v1"}
    resume = repo.publish_resume(claimed["id"], content, artifact, None, version_id="resume_png_test")
    repo.finish(claimed["id"], 0)

    client = _create_app(service)
    resp = client.get(f"/api/materials/resumes/{resume['id']}/download/png/1")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    assert resp.headers["cache-control"] == "no-store"
    assert "attachment" in resp.headers["content-disposition"]
    assert "filename*=UTF-8''" in resp.headers["content-disposition"]
    assert "-1.png" in resp.headers["content-disposition"]
    assert resp.content.startswith(b"\x89PNG")

    assert client.get(f"/api/materials/resumes/{resume['id']}/download/png/0").status_code == 404
    assert client.get(f"/api/materials/resumes/{resume['id']}/download/png/2").status_code == 404
    assert client.get("/api/materials/resumes/missing_resume/download/png/1").status_code == 404
    assert client.get(f"/api/materials/resumes/{resume['id']}/download/png/abc").status_code == 422

    # Tampered PNG triggers 409 integrity failure
    png_path.write_bytes(b"corrupted")
    assert client.get(f"/api/materials/resumes/{resume['id']}/download/png/1").status_code == 409


@pytest.mark.slow
def test_real_chromium_sequential_reflow_changes_margins_and_serves_verified_png_downloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _, job_id, repo = _setup_ready_job(tmp_path)
    service = MaterialService(repo, _renderer(tmp_path), mode="fixture")
    monkeypatch.setattr(service, "cleanup_job", lambda _: None)
    monkeypatch.setattr(service, "start", lambda: None)

    req = repo.create_request(job_id, None, "TEST ONLY", mode="fake")
    service._execute(repo.claim_next())
    done = repo.request(req["id"])
    assert done["status"] == "completed", done["error_code"]
    res_std = done["resume_versions"][-1]
    std_html = service.download_path(res_std["id"], "html").read_text(encoding="utf-8")
    assert "@page{margin:48.91pt 59.52pt 39.81pt}" in std_html

    # Reflow standard -> compact
    compact_req = service.reflow(res_std["id"], res_std["id"], {"font_size_px": 12.0, "line_height": 1.32, "page_margin_mm": 11})
    service._execute(repo.claim_next())
    res_compact = repo.request(compact_req["id"])["resume_versions"][-1]
    compact_html = service.download_path(res_compact["id"], "html").read_text(encoding="utf-8")
    assert "@page{margin:48.91pt 59.52pt 39.81pt}" in compact_html
    assert res_compact["artifact"]["pdf"]["sha256"] != res_std["artifact"]["pdf"]["sha256"]

    # Reflow compact -> relaxed
    relaxed_req = service.reflow(res_compact["id"], res_compact["id"], {"font_size_px": 13.4, "line_height": 1.52, "page_margin_mm": 16})
    service._execute(repo.claim_next())
    res_relaxed = repo.request(relaxed_req["id"])["resume_versions"][-1]
    relaxed_html = service.download_path(res_relaxed["id"], "html").read_text(encoding="utf-8")
    assert "@page{margin:71.14pt 86.57pt 57.91pt}" in relaxed_html
    assert res_relaxed["artifact"]["pdf"]["sha256"] != res_compact["artifact"]["pdf"]["sha256"]

    # Verify HTTP PNG download on real rendered output
    client = _create_app(service)
    png_resp = client.get(f"/api/materials/resumes/{res_relaxed['id']}/download/png/1")
    assert png_resp.status_code == 200
    assert png_resp.content.startswith(b"\x89PNG")
    assert "filename*=UTF-8''" in png_resp.headers["content-disposition"]
    assert "-1.png" in png_resp.headers["content-disposition"]


def test_manual_source_order_subset_pruning_and_ai_fixed_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from backend.materials.contract import ContractError, ResumeChoice, _validate_resume

    db_path, job_id, repo = _setup_ready_job(tmp_path)
    # Add an extra unselected candidate skill & project bullet to candidate_facts so we can verify
    # injecting non-selected fact IDs is rejected by source_order.
    profiles = ProfileRepository(db_path)
    current_fact = profiles.current_fact()
    facts = CandidateFacts.model_validate({
        **current_fact["payload"],
        "skills": [
            *current_fact["payload"]["skills"],
            {"id": "sk_unselected", "text": "TEST ONLY 未选技能", "source": _src()},
        ],
    })
    selection = candidate_selection_for_facts(facts)
    selection.display_counts_confirmed = True
    selection.target_pages = "auto"
    selection.fixed_skill_ids = ["sk_1"]
    selection.candidate_skill_ids = ["sk_2"]
    for proj in selection.projects:
        proj.fixed = True
        all_ids = [item.id for item in next(p for p in facts.projects if p.id == proj.id).content]
        proj.fixed_content_ids = all_ids[:1]
        proj.candidate_content_ids = all_ids[1:]
        proj.item_display_count = len(all_ids)
    for work in selection.work_experiences:
        work.fixed = True
        all_ids = [item.id for item in next(w for w in facts.work_experiences if w.id == work.id).content]
        work.fixed_content_ids = all_ids[:1]
        work.candidate_content_ids = all_ids[1:]
        work.item_display_count = len(all_ids)
    profiles.publish_fact(facts, selection, {"kind": "manual", "locator": "test-only"}, current_fact["id"])
    # Exclude sk_unselected from resume_selection by saving selection with only sk_1 & sk_2.
    sel_row = profiles.current_selection()
    sel_payload = ResumeSelection.model_validate({
        **sel_row["payload"],
        "fixed_skill_ids": ["sk_1"],
        "candidate_skill_ids": ["sk_2"],
        "skill_display_count": 2,
    })
    profiles.save_selection(sel_payload, profiles.current_fact()["id"], sel_row["id"])

    materials_root = tmp_path / "materials"

    class FakeRenderer:
        def __init__(self, root: Path):
            self.root = root

        def measure_pdf(self, request_id, content, layout):
            return 1, 0.68

        def render(self, request_id, resume_id, content, layout):
            target = self.root / request_id / resume_id
            target.mkdir(parents=True, exist_ok=True)
            html_bytes = canonical_json(content).encode()
            pdf_bytes = b"%PDF-1.4\n"
            png_bytes = b"\x89PNG\r\n\x1a\n"
            (target / "resume.html").write_bytes(html_bytes)
            (target / "resume.pdf").write_bytes(pdf_bytes)
            (target / "page-1.png").write_bytes(png_bytes)
            return {
                "html": {"path": str(target / "resume.html"), "bytes": len(html_bytes), "sha256": hashlib.sha256(html_bytes).hexdigest()},
                "pdf": {"path": str(target / "resume.pdf"), "bytes": len(pdf_bytes), "sha256": hashlib.sha256(pdf_bytes).hexdigest(), "page_count": 1, "a4_points": [595.28, 841.89], "last_page_fill_ratio": 0.68},
                "pages": [{"page": 1, "path": str(target / "page-1.png"), "bytes": len(png_bytes), "sha256": hashlib.sha256(png_bytes).hexdigest()}],
            }

    service = MaterialService(repo, FakeRenderer(materials_root), mode="fixture")
    monkeypatch.setattr(service, "cleanup_job", lambda _: None)
    monkeypatch.setattr(service, "start", lambda: None)

    req = repo.create_request(job_id, None, "TEST ONLY", mode="fake")
    service._execute(repo.claim_next())
    done = repo.request(req["id"])
    assert done["status"] == "completed", done["error_code"]
    res1 = done["resume_versions"][-1]
    frozen = repo.validate_frozen(done)

    # AI normal generation path MUST still reject missing fixed items
    ai_missing_fixed = ResumeChoice(
        project_ids=["p1"],  # missing fixed p2
        project_content_ids={"p1": ["pc2"]},  # missing fixed pc1
        skill_ids=["sk_2"],  # missing fixed sk_1
        work_content_ids={},  # missing fixed w1
    )
    with pytest.raises(ContractError) as exc_info:
        _validate_resume(ai_missing_fixed, frozen)
    assert {"FIXED_PROJECT_MISSING", "FIXED_SKILL_MISSING", "FIXED_WORK_MISSING"} <= set(exc_info.value.codes)

    # Reject injected non-selected ID in source_order
    injected = {
        "project_ids": ["p1", "p2"],
        "project_content_ids": {"p1": ["pc1", "pc2"], "p2": ["pc3"]},
        "skill_ids": ["sk_1", "sk_unselected"],
        "work_content_ids": {"w1": ["wc1", "wc2"]},
    }
    with pytest.raises(MaterialIntegrityError, match="SELECTED_SET_CHANGED"):
        service.source_order(res1["id"], res1["id"], injected)

    # Valid manual pruning:
    # - remove fixed skill sk_1 (keep only candidate sk_2)
    # - remove fixed bullet pc1 from p1 (keep candidate pc2)
    # - remove all bullets from fixed project p2 (empty [] -> auto-pruned from project_ids/project_content_ids)
    # - remove all bullets from fixed work w1 (keep w1: [] -> company/title/time header retained)
    pruned_order = {
        "project_ids": ["p1", "p2"],
        "project_content_ids": {"p1": ["pc2"], "p2": []},
        "skill_ids": ["sk_2"],
        "work_content_ids": {"w1": []},
    }
    order_req = service.source_order(res1["id"], res1["id"], pruned_order)
    service._execute(repo.claim_next())
    order_done = repo.request(order_req["id"])
    assert order_done["status"] == "completed", order_done["error_code"]
    res2 = order_done["resume_versions"][-1]

    assert [s["id"] for s in res2["content"]["skills"]] == ["sk_2"]
    assert [p["id"] for p in res2["content"]["projects"]] == ["p1"]
    assert [c["id"] for c in res2["content"]["projects"][0]["content"]] == ["pc2"]
    assert len(res2["content"]["work_experiences"]) == 1
    assert res2["content"]["work_experiences"][0]["id"] == "w1"
    assert res2["content"]["work_experiences"][0]["company"] == "TEST ONLY 虚构云科技有限公司"
    assert res2["content"]["work_experiences"][0]["content"] == []

    # Subsequent layout-only local_reflow on the pruned resume also succeeds without failing fixed checks
    reflow_req = service.reflow(res2["id"], res2["id"], {"font_size_px": 12.0, "line_height": 1.32, "page_margin_mm": 11})
    service._execute(repo.claim_next())
    reflow_done = repo.request(reflow_req["id"])
    assert reflow_done["status"] == "completed", reflow_done["error_code"]
    res3 = reflow_done["resume_versions"][-1]
    assert [p["id"] for p in res3["content"]["projects"]] == ["p1"]
    assert res3["content"]["work_experiences"][0]["content"] == []
