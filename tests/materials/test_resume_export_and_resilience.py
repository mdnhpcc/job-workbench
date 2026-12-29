"""Batch K acceptance tests: dynamic UTF-8 resume export filenames, RFC 5987 headers,
11mm standard margin default (while keeping 14mm backward-compat branch), tight centered
photo-to-identity header spacing, and real Chromium export verification."""
from __future__ import annotations

import base64
import hashlib
import io
from pathlib import Path
import urllib.parse

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfWriter
import pytest

from backend.app import api_problem_handler, validation_handler
from backend.local_security import ApiProblem
from backend.materials.page_fit import _clean_layout
from backend.materials.presentation import render_master_preview_html
from backend.materials.renderer import ResumeRenderer, layout_css_vars
from backend.materials.repository import MaterialRepository
from backend.materials.routes import router as material_router
from backend.materials.schemas import ReflowRequest
from backend.materials.service import (
    DEFAULT_LAYOUT,
    MaterialService,
    build_resume_export_filename,
    strip_job_title_parentheses,
)
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import CandidateFacts, candidate_selection_for_facts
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


def _sample_photo() -> dict:
    buf = io.BytesIO()
    Image.new("RGB", (80, 100), (47, 111, 190)).save(buf, format="PNG")
    raw = buf.getvalue()
    return {
        "media_type": "image/png",
        "data_base64": base64.b64encode(raw).decode("ascii"),
        "width": 80,
        "height": 100,
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def _sample_facts(*, with_photo: bool = False) -> CandidateFacts:
    payload: dict = {
        "basic_info": [
            {"id": "b_name", "label": "姓名", "text": "张伟", "source": _src()},
            {"id": "b_phone", "label": "手机", "text": "13800001111", "source": _src()},
            {"id": "b_email", "label": "邮箱", "text": "test@example.invalid", "source": _src()},
        ],
        "summary": [{"id": "sum_1", "text": "TEST ONLY 专注 Python 与 FastAPI 后端研发。", "source": _src()}],
        "education": [{"id": "edu_1", "text": "TEST ONLY 大学 | 计算机 | 本科 | 2018-2022", "source": _src()}],
        "certificates": [{"id": "cert_1", "text": "TEST ONLY 软考高级", "source": _src()}],
        "skills": [{"id": "sk_1", "text": "Python / FastAPI 后端开发与接口测试", "source": _src()}],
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
                ],
            }
        ],
        "work_experiences": [
            {
                "id": "w1",
                "company": "TEST ONLY 虚构云科技",
                "position": "高级后端工程师",
                "time": "2024.06 - 2026.05",
                "source": _src(),
                "content": [
                    {"id": "wc1", "text": "TEST ONLY 主导服务拆分与异步任务管线可靠性改造。", "source": _src()},
                ],
            }
        ],
    }
    if with_photo:
        payload["photo"] = _sample_photo()
    return CandidateFacts.model_validate(payload)


def _setup_job(
    root: Path,
    *,
    job_title: str = "Python后端开发工程师（双休/深圳）(急招)",
    company: str = "星辰智能科技有限公司",
    with_photo: bool = False,
) -> tuple[int, MaterialRepository]:
    db_path, _ = stage5_database(root, 1)
    from backend.db import transaction

    with transaction(db_path) as cx:
        cx.execute("UPDATE jobs SET title=?, company=? WHERE id=1", (job_title, company))
    facts = _sample_facts(with_photo=with_photo)
    selection = candidate_selection_for_facts(facts)
    selection.display_counts_confirmed = True
    selection.target_pages = "auto"
    selection.fixed_skill_ids = ["sk_1"]
    selection.candidate_skill_ids = []
    for proj in selection.projects:
        proj.fixed = True
        proj.fixed_content_ids = ["pc1"]
        proj.candidate_content_ids = []
        proj.item_display_count = 1
    for work in selection.work_experiences:
        work.fixed = True
        work.fixed_content_ids = ["wc1"]
        work.candidate_content_ids = []
        work.item_display_count = 1
    profiles = ProfileRepository(db_path)
    current = profiles.current_fact()
    profiles.publish_fact(facts, selection, {"kind": "manual", "locator": "test-only"}, current["id"])
    return 1, MaterialRepository(db_path)


def _create_app(service: MaterialService) -> TestClient:
    app = FastAPI()
    app.state.material_service = service
    app.state.adapter_mode = "fixture"
    app.include_router(material_router)
    app.add_exception_handler(RequestValidationError, validation_handler)
    app.add_exception_handler(ApiProblem, api_problem_handler)
    return TestClient(app)


def test_strip_parentheses_and_build_resume_export_filename():
    assert strip_job_title_parentheses("Python后端工程师（双休/深圳）(急招)") == "Python后端工程师"
    assert strip_job_title_parentheses("算法工程师（大模型（多模态））") == "算法工程师"
    assert strip_job_title_parentheses("  （仅括号岗位）  ") == "（仅括号岗位）"
    assert strip_job_title_parentheses("   ") == ""

    assert (
        build_resume_export_filename("张伟", "Python后端工程师（双休）(深圳)", "星辰科技", "pdf")
        == "张伟-Python后端工程师-星辰科技.pdf"
    )
    assert (
        build_resume_export_filename("张伟", "Python后端工程师（双休）", "星辰科技", "png", page=2)
        == "张伟-Python后端工程师-星辰科技-2.png"
    )
    assert build_resume_export_filename("", "", "", "pdf") == "resume.pdf"
    assert build_resume_export_filename("", "", "", "png", page=1) == "resume-1.png"

    unsafe = build_resume_export_filename(
        '张"伟;\r\n\t\x00\x7f',
        "Python/Go\\工程师:*?<>|（深圳）",
        "星辰;科技/A|B",
        "html",
    )
    for bad in ('"', ";", "\r", "\n", "\t", "\x00", "\x7f", "\\", "/", ":", "*", "?", "<", ">", "|"):
        assert bad not in unsafe
    assert unsafe == "张伟-PythonGo工程师-星辰科技AB.html"


def test_default_11mm_margin_and_explicit_14mm_preservation(tmp_path: Path):
    assert DEFAULT_LAYOUT == {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11}
    assert ReflowRequest(resume_version_id="r1", expected_current_resume_id="r1").font_size_px == 12.0
    assert ReflowRequest(resume_version_id="r1", expected_current_resume_id="r1").page_margin_mm == 11
    assert _clean_layout(None) == {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11}

    default_css = layout_css_vars({})
    assert "--body-size:9.00pt" in default_css
    assert "--page-margin:11mm" in default_css
    assert "@page{margin:48.91pt 59.52pt 39.81pt}" in default_css

    explicit_14_css = layout_css_vars({"font_size_px": 12.6, "line_height": 1.42, "page_margin_mm": 14})
    assert "--body-size:9.45pt" in explicit_14_css
    assert "--page-margin:14mm" in explicit_14_css
    assert "@page{margin:62.25pt 75.75pt 50.67pt}" in explicit_14_css

    _, repo = _setup_job(tmp_path)
    req = repo.create_request(1, None, "TEST ONLY", mode="fake")
    assert req["layout"] == {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11}


def test_header_centered_tight_photo_spacing_with_and_without_photo():
    html_with_photo = render_master_preview_html(_sample_facts(with_photo=True).model_dump(mode="json"))
    html_no_photo = render_master_preview_html(_sample_facts(with_photo=False).model_dump(mode="json"))
    for rendered in (html_with_photo, html_no_photo):
        assert "header{display:flex;align-items:center;justify-content:center;gap:20pt;margin-bottom:18pt;break-inside:avoid}" in rendered
        assert ".portrait-frame{flex:0 0 auto;display:flex;justify-content:center;align-items:center}" in rendered
        assert ".identity{flex:0 1 auto;min-width:0;text-align:center}" in rendered
    assert '<div class="portrait-frame">' in html_with_photo
    assert '<div class="portrait-frame">' not in html_no_photo


def test_download_routes_emit_single_rfc5987_utf8_content_disposition_headers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    job_id, repo = _setup_job(tmp_path)
    renderer = _renderer(tmp_path)
    service = MaterialService(repo, renderer, mode="fixture")
    monkeypatch.setattr(service, "cleanup_job", lambda _: None)
    monkeypatch.setattr(service, "start", lambda: None)

    req = repo.create_request(job_id, None, "TEST ONLY", mode="fake")
    frozen = repo.validate_frozen(req)
    claimed = repo.claim_next()
    target = renderer.root / req["id"] / "resume_k_test"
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
    content = {**frozen["candidate_facts"], "visual_template": "visual-master-v2", "template_flow": "general-v1"}
    resume = repo.publish_resume(claimed["id"], content, artifact, None, version_id="resume_k_test")
    repo.finish(claimed["id"], 0)

    assert service.download_path(resume["id"], "pdf") == pdf_path
    assert service.page_path(resume["id"], 1) == png_path
    assert service.export_filename(resume["id"], "pdf") == "张伟-Python后端开发工程师-星辰智能科技有限公司.pdf"
    assert service.export_filename(resume["id"], "png", page=1) == "张伟-Python后端开发工程师-星辰智能科技有限公司-1.png"

    client = _create_app(service)
    for url, expected_name, expected_type in (
        (f"/api/materials/resumes/{resume['id']}/download/pdf", "张伟-Python后端开发工程师-星辰智能科技有限公司.pdf", "application/pdf"),
        (f"/api/materials/resumes/{resume['id']}/download/html", "张伟-Python后端开发工程师-星辰智能科技有限公司.html", "text/html; charset=utf-8"),
        (f"/api/materials/resumes/{resume['id']}/download/png/1", "张伟-Python后端开发工程师-星辰智能科技有限公司-1.png", "image/png"),
    ):
        resp = client.get(url)
        assert resp.status_code == 200
        assert resp.headers["content-type"] == expected_type
        assert resp.headers["cache-control"] == "no-store"
        cd_list = resp.headers.get_list("content-disposition")
        assert len(cd_list) == 1
        cd = cd_list[0]
        assert cd.startswith("attachment; filename=")
        assert f"filename*=UTF-8''{urllib.parse.quote(expected_name, safe='')}" in cd


@pytest.mark.slow
def test_real_chromium_batch_k_11mm_photo_header_and_dynamic_export_headers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    job_id, repo = _setup_job(
        tmp_path,
        job_title="高级Python后端工程师（杭州/双休）",
        company="虚构未来云智能有限公司",
        with_photo=True,
    )
    service = MaterialService(repo, _renderer(tmp_path), mode="fixture")
    monkeypatch.setattr(service, "cleanup_job", lambda _: None)
    monkeypatch.setattr(service, "start", lambda: None)

    req = repo.create_request(job_id, None, "TEST ONLY", mode="fake")
    service._execute(repo.claim_next())
    done = repo.request(req["id"])
    assert done["status"] == "completed", done["error_code"]
    resume = done["resume_versions"][-1]
    assert resume["artifact"]["page_fit"]["applied_layout"] == {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11}

    rendered_html = service.download_path(resume["id"], "html").read_text(encoding="utf-8")
    assert "@page{margin:48.91pt 59.52pt 39.81pt}" in rendered_html
    assert "header{display:flex;align-items:center;justify-content:center;gap:20pt;margin-bottom:18pt;break-inside:avoid}" in rendered_html
    assert ".identity{flex:0 1 auto;min-width:0;text-align:center}" in rendered_html

    client = _create_app(service)
    pdf_resp = client.get(f"/api/materials/resumes/{resume['id']}/download/pdf")
    html_resp = client.get(f"/api/materials/resumes/{resume['id']}/download/html")
    png_resp = client.get(f"/api/materials/resumes/{resume['id']}/download/png/1")
    for resp, expected_name in (
        (pdf_resp, "张伟-高级Python后端工程师-虚构未来云智能有限公司.pdf"),
        (html_resp, "张伟-高级Python后端工程师-虚构未来云智能有限公司.html"),
        (png_resp, "张伟-高级Python后端工程师-虚构未来云智能有限公司-1.png"),
    ):
        assert resp.status_code == 200
        assert len(resp.headers.get_list("content-disposition")) == 1
        assert f"filename*=UTF-8''{urllib.parse.quote(expected_name, safe='')}" in resp.headers["content-disposition"]
    assert pdf_resp.content.startswith(b"%PDF")
    assert png_resp.content.startswith(b"\x89PNG")


def test_export_naming_module_and_service_reexports_are_identical() -> None:
    from backend.materials import export_naming, service as material_service

    assert material_service.strip_job_title_parentheses is export_naming.strip_job_title_parentheses
    assert material_service._sanitize_filename_part is export_naming._sanitize_filename_part
    assert material_service.build_resume_export_filename is export_naming.build_resume_export_filename
    assert material_service.content_disposition_attachment is export_naming.content_disposition_attachment

    filename = export_naming.build_resume_export_filename(
        "张伟", "后端工程师（双休）(急招)", "星辰科技", "pdf", page=2
    )
    assert filename == "张伟-后端工程师-星辰科技-2.pdf"
    header = export_naming.content_disposition_attachment(filename)
    assert header.startswith('attachment; filename="resume-2.pdf"; filename*=UTF-8\'\'')


def test_open_export_folder_route_and_service_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo = _setup_job(tmp_path)
    service = MaterialService(repo, _renderer(tmp_path), mode="fixture")
    monkeypatch.setattr(service, "cleanup_job", lambda _: None)
    monkeypatch.setattr(service, "start", lambda: None)

    assert hasattr(MaterialService, "open_export_folder") is False
    client = _create_app(service)
    resp = client.post("/api/materials/resumes/any/open-folder")
    assert resp.status_code == 404
