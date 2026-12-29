from __future__ import annotations

import base64
import hashlib
import io
import re
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError
import pytest

from backend.materials.materializer import content_choice, materialize_resume
from backend.materials.page_fit import _clean_layout, _effective_tightening_ladder
from backend.materials.presentation import markup
from backend.materials.renderer import ResumeRenderer, theme_layout_css_vars
from backend.materials.repository import MaterialIntegrityError, MaterialRepository
from backend.materials.routes import router as materials_router
from backend.materials.schemas import ReflowRequest
from backend.materials.service import MaterialService
from backend.materials.themes import (
    DEFAULT_RESUME_THEME_ID,
    RESUME_THEME_IDS,
    RESUME_THEMES,
    get_theme_spec,
    resolve_theme_id,
)
from tests.support.material_fixtures import stage5_database

ROOT = Path(__file__).resolve().parents[2]
FORBIDDEN_RESOURCE_RE = re.compile(
    r"(?:\b(?:src|href)\s*=|@import\b|\burl\s*\(|<\s*(?:script|iframe|object|embed)\b)",
    re.I,
)


def _tiny_portrait_payload() -> dict[str, object]:
    buf = io.BytesIO()
    Image.new("RGB", (90, 120), color=(40, 80, 120)).save(buf, format="PNG")
    raw = buf.getvalue()
    return {
        "media_type": "image/png",
        "data_base64": base64.b64encode(raw).decode("ascii"),
        "width": 90,
        "height": 120,
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def _bound_runs(text: str, runs: list[tuple[int, int, str, str]]) -> dict[str, object]:
    return {
        "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "runs": [
            {"start": start, "end": end, "font": font, "color": color}
            for start, end, font, color in runs
        ],
    }


def _rich_resume_content(*, with_photo: bool = False) -> dict[str, object]:
    bullet_text = "主导核心网关重构，P99 延迟下降 40%\n补充离线压测流程"
    edu_text = "虚构大学 | 软件工程 | 全日制本科 | 2024"
    cert_text = "PMP, 软考高项"
    content: dict[str, object] = {
        "visual_template": "visual-master-v2",
        "basic_info": [
            {"id": "bi_name", "label": "姓名", "text": "虚构候选人"},
            {"id": "bi_phone", "label": "手机", "text": "138-0000-0000"},
            {"id": "bi_email", "label": "邮箱", "text": "demo@example.invalid"},
            {"id": "bi_wechat", "label": "微信", "text": "demo_wx"},
            {"id": "bi_city", "label": "期望城市", "text": "上海", "show_in_header": True},
            {"id": "bi_exp", "label": "工作年限", "text": "5 年", "show_in_header": True},
        ],
        "summary": [
            {"id": "sum_1", "text": "聚焦高并发后端服务与可靠性治理。"},
        ],
        "skills": [
            {"id": "sk_1", "text": "Python / FastAPI / SQLite / Playwright"},
        ],
        "work_experiences": [
            {
                "id": "w_1",
                "company": "虚构星辰科技",
                "position": "后端研发工程师",
                "time": "2022.06 - 2025.12",
                "groups": [
                    {"id": "g_nodate", "title": "无日期核心子项目", "title_kind": "content"},
                    {
                        "id": "g_dated",
                        "title": "有日期治理子项目",
                        "title_kind": "content",
                        "time": "2024.01 - 2024.12",
                        "tech_stack": "Python | Redis",
                    },
                ],
                "content": [
                    {"id": "wc_0", "text": "负责核心交易链路稳定性建设。"},
                    {"id": "wc_1", "text": bullet_text, "group_id": "g_nodate"},
                    {"id": "wc_2", "text": "建立告警分级与自动回滚机制。", "group_id": "g_dated"},
                ],
            }
        ],
        "projects": [
            {
                "id": "p_1",
                "name": "分布式调度平台",
                "role": "负责人",
                "time": "2023.03 - 2024.09",
                "tech_stack": "Python | PostgreSQL",
                "content": [
                    {"id": "pc_1", "text": bullet_text},
                ],
            }
        ],
        "education": [
            {"id": "edu_1", "text": edu_text},
        ],
        "certificates": [
            {"id": "cert_1", "text": cert_text},
        ],
        "presentation": {
            "wc_1": _bound_runs(
                bullet_text,
                [
                    (0, 6, "MicrosoftYaHei", "#1f4e79"),
                    (6, 12, "MicrosoftYaHei-Bold", "#1f4e79"),
                    (12, 16, "Arial-ItalicMT", "#222222"),
                    (16, len(bullet_text), "MicrosoftYaHei", "#222222"),
                ],
            ),
            "edu_1": _bound_runs(
                edu_text,
                [
                    (0, 4, "MicrosoftYaHei-Bold", "#1f4e79"),
                    (4, len(edu_text), "MicrosoftYaHei", "#222222"),
                ],
            ),
            "cert_1": _bound_runs(
                cert_text,
                [
                    (0, 3, "Arial-BoldItalicMT", "#1f4e79"),
                    (3, len(cert_text), "MicrosoftYaHei", "#222222"),
                ],
            ),
        },
    }
    if with_photo:
        content["photo"] = _tiny_portrait_payload()
    return content


def _managed_renderer(tmp_path: Path) -> ResumeRenderer:
    return ResumeRenderer(
        materials_root=tmp_path / "materials",
        template_path=ROOT / "templates/resume_v1.html",
        browser=ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe",
        pdfinfo=ROOT / "work/environment/poppler/poppler-26.09.0/Library/bin/pdfinfo.exe",
        pdftoppm=ROOT / "work/environment/poppler/poppler-26.09.0/Library/bin/pdftoppm.exe",
        regular_font=ROOT / "work/environment/fonts/NotoSansCJKsc-Regular.otf",
        bold_font=ROOT / "work/environment/fonts/NotoSansCJKsc-Bold.otf",
    )


def _missing_font_renderer(tmp_path: Path) -> ResumeRenderer:
    return ResumeRenderer(
        materials_root=tmp_path / "materials-no-font",
        template_path=ROOT / "templates/resume_v1.html",
        browser=ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe",
        pdfinfo=ROOT / "work/environment/poppler/poppler-26.09.0/Library/bin/pdfinfo.exe",
        pdftoppm=ROOT / "work/environment/poppler/poppler-26.09.0/Library/bin/pdftoppm.exe",
        regular_font=tmp_path / "absent-regular.otf",
        bold_font=tmp_path / "absent-bold.otf",
    )


class _RecordingRenderer:
    def __init__(self, tmp_path: Path):
        self.root = tmp_path / "materials"
        self.template = ROOT / "templates/resume_v1.html"
        self.calls: list[dict[str, object]] = []

    def render(self, request_id: str, version_id: str, content: dict[str, object], layout: dict[str, object]) -> dict[str, object]:
        self.calls.append({"request_id": request_id, "version_id": version_id, "layout": dict(layout)})
        return {
            "html": {"path": "a.html", "bytes": 1, "sha256": "x"},
            "pdf": {"path": "a.pdf", "bytes": 1, "sha256": "y", "page_count": 1, "a4_points": [595.28, 841.89]},
            "pages": [],
        }


def _wait_terminal(repo: MaterialRepository, request_id: str) -> dict[str, object]:
    until = time.monotonic() + 8
    while time.monotonic() < until:
        row = repo.request(request_id)
        if row["status"] not in ("pending", "running"):
            return row
        time.sleep(0.02)
    raise AssertionError(f"request {request_id} did not reach terminal state")


def test_theme_registry_and_offline_templates_security_and_css_fixes(tmp_path: Path):
    assert DEFAULT_RESUME_THEME_ID == "classic-blue"
    assert RESUME_THEME_IDS == ("classic-blue", "ink-compact", "modern-slate", "executive-pine")
    assert set(RESUME_THEMES.keys()) == set(RESUME_THEME_IDS)
    assert resolve_theme_id(None) == "classic-blue"
    assert resolve_theme_id("") == "classic-blue"
    assert resolve_theme_id("   ") == "classic-blue"
    assert resolve_theme_id("unknown-theme") == "classic-blue"
    with pytest.raises(ValueError, match="INVALID_RESUME_THEME"):
        resolve_theme_id("unknown-theme", strict=True)
    with pytest.raises(ValueError, match="INVALID_RESUME_THEME"):
        resolve_theme_id("", strict=True)
    with pytest.raises(ValueError, match="INVALID_RESUME_THEME"):
        resolve_theme_id("   ", strict=True)

    renderer = _managed_renderer(tmp_path)
    sample = _rich_resume_content(with_photo=False)
    for theme_id in ("ink-compact", "modern-slate", "executive-pine"):
        spec = get_theme_spec(theme_id)
        assert spec["engine"] == "css-theme-v1"
        tpl_path = ROOT / "templates" / spec["template_filename"]
        assert tpl_path.is_file()
        raw = tpl_path.read_text(encoding="utf-8")
        assert raw.count("{{RESUME_BODY}}") == 1
        assert raw.count("{{LAYOUT_CSS}}") == 1
        assert FORBIDDEN_RESOURCE_RE.search(raw) is None
        assert f'<meta name="pdf-visual-template" content="css-theme-v1">' in raw
        assert f'<meta name="resume-theme" content="{theme_id}">' in raw
        assert "line-height: 0" not in raw and "line-height:0" not in raw
        assert "h3.work-project" in raw
        assert "h4 {" in raw
        assert ".work-project-head + ul" in raw
        assert "white-space: pre-line;" in raw
        assert "overflow-wrap: break-word;" in raw
        assert "image-orientation: from-image;" in raw
        assert "font-variant-numeric: tabular-nums;" in raw
        assert '"Noto Sans CJK SC", sans-serif' in raw
        assert "display: flex;" in raw and "column-gap: 10pt;" in raw
        if theme_id == "ink-compact":
            assert "justify-content: flex-end;" in raw

        compiled, source_mode = renderer._compile_html(
            sample,
            {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11, "theme_id": theme_id},
        )
        assert source_mode is False
        assert "{{RESUME_BODY}}" not in compiled
        assert "{{LAYOUT_CSS}}" not in compiled
        assert "#1f4e79" not in compiled
        assert "font-family:vm-" not in compiled
        assert f'content="{theme_id}"' in compiled


def test_strip_inline_color_preserves_bold_italic_and_keeps_default_output_identical():
    sample = _rich_resume_content(with_photo=False)
    default_html = markup(sample)
    explicit_false_html = markup(sample, strip_inline_color=False)
    assert default_html == explicit_false_html
    assert "font-family:vm-yahei-bold" in default_html
    assert "color:#1f4e79" in default_html

    stripped_html = markup(sample, strip_inline_color=True)
    assert "#1f4e79" not in stripped_html
    assert "#222222" not in stripped_html
    assert "font-family:vm-" not in stripped_html
    assert '<span style="font-weight:700;font-style:normal">重构，P99</span>' in stripped_html
    assert '<span style="font-weight:400;font-style:italic"> 延迟下</span>' in stripped_html
    assert '<span style="font-weight:700;font-style:italic">PMP</span>' in stripped_html
    assert "主导核心网关" in stripped_html


def test_theme_layout_css_vars_unitless_leading_and_no_page_override():
    css = theme_layout_css_vars(
        {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11},
        "ink-compact",
    )
    assert "--body-size:9.00pt" in css
    assert "--body-leading:1.42;" in css
    assert "--page-margin:11mm;" in css
    assert "--space-scale:0.920" in css
    assert "@page" not in css

    pine_css = theme_layout_css_vars(
        {"font_size_px": 14.0, "line_height": 1.65, "page_margin_mm": 15},
        "executive-pine",
    )
    assert "--body-size:10.50pt" in pine_css
    assert "--body-leading:1.65;" in pine_css
    assert "--page-margin:15mm;" in pine_css
    assert "--space-scale:1.250" in pine_css
    assert "@page" not in pine_css


def test_clean_layout_and_tightening_ladder_preserve_default_3_keys_and_non_default_theme():
    assert _clean_layout(None) == {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11}
    assert _clean_layout({"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11, "theme_id": "classic-blue"}) == {
        "font_size_px": 12.0,
        "line_height": 1.42,
        "page_margin_mm": 11,
    }
    assert "theme_id" not in _clean_layout({"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11, "theme_id": "classic-blue"})
    assert _clean_layout({"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11, "theme_id": "modern-slate"}) == {
        "font_size_px": 12.0,
        "line_height": 1.42,
        "page_margin_mm": 11,
        "theme_id": "modern-slate",
    }

    steps, floor = _effective_tightening_ladder(
        {"font_size_px": 13.0, "line_height": 1.50, "page_margin_mm": 14, "theme_id": "executive-pine"}
    )
    assert len(steps) >= 1
    assert all(step.get("theme_id") == "executive-pine" for step in steps)
    assert floor.get("theme_id") == "executive-pine"

    default_steps, default_floor = _effective_tightening_ladder(
        {"font_size_px": 13.0, "line_height": 1.50, "page_margin_mm": 14}
    )
    assert all("theme_id" not in step for step in default_steps)
    assert "theme_id" not in default_floor


def test_reflow_request_rejects_invalid_theme_with_422():
    with pytest.raises(ValidationError):
        ReflowRequest(
            resume_version_id="rv_1",
            expected_current_resume_id="rv_1",
            theme_id="evil-theme",  # type: ignore[arg-type]
        )

    app = FastAPI()
    app.include_router(materials_router)
    client = TestClient(app)
    resp = client.post(
        "/api/materials/resumes/reflow",
        json={
            "resume_version_id": "rv_1",
            "expected_current_resume_id": "rv_1",
            "font_size_px": 12.0,
            "line_height": 1.42,
            "page_margin_mm": 11,
            "theme_id": "invalid-theme",
        },
    )
    assert resp.status_code == 422


def test_service_reflow_theme_switch_inherit_reset_invalid_and_source_order(tmp_path: Path):
    db_path, jobs = stage5_database(tmp_path, 1)
    repo = MaterialRepository(db_path)
    renderer = _RecordingRenderer(tmp_path)
    service = MaterialService(repo, renderer)  # type: ignore[arg-type]
    try:
        req = repo.create_request(jobs[0], None, "", mode="fake")
        frozen = repo.validate_frozen(req)
        repo.claim_next()
        content = materialize_resume(frozen, content_choice({
            "projects": [],
            "work_experiences": [],
            "skills": [{"id": s["id"]} for s in frozen["candidate_facts"].get("skills", [])],
        }))
        rv1 = repo.publish_resume(
            req["id"],
            content,
            {
                "html": {"path": "a.html", "bytes": 1, "sha256": "x"},
                "pdf": {"path": "a.pdf", "bytes": 1, "sha256": "y", "page_count": 1, "a4_points": [595.28, 841.89]},
                "pages": [],
                "page_fit": {
                    "status": "ok",
                    "target_pages": "auto",
                    "actual_pages": 1,
                    "last_page_fill_ratio": 0.5,
                    "auto_tightened": False,
                    "applied_layout": {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11},
                    "message": "ok",
                },
            },
            None,
        )
        repo.finish(req["id"], 0)

        # Invalid theme raises MaterialIntegrityError("INVALID_RESUME_THEME")
        with pytest.raises(MaterialIntegrityError, match="INVALID_RESUME_THEME"):
            service.reflow(
                rv1["id"],
                rv1["id"],
                {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11, "theme_id": "nonexistent"},
            )

        # Switch to non-default theme
        r_switch = service.reflow(
            rv1["id"],
            rv1["id"],
            {"font_size_px": 12.2, "line_height": 1.44, "page_margin_mm": 12, "theme_id": "modern-slate"},
        )
        assert r_switch["layout"]["theme_id"] == "modern-slate"
        done_switch = _wait_terminal(repo, r_switch["id"])
        rv2 = done_switch["resume_versions"][-1]
        assert rv2["artifact"]["page_fit"]["applied_layout"]["theme_id"] == "modern-slate"

        # Reflow without theme_id inherits active theme
        r_inherit = service.reflow(
            rv2["id"],
            rv2["id"],
            {"font_size_px": 12.6, "line_height": 1.46, "page_margin_mm": 13},
        )
        assert r_inherit["layout"]["theme_id"] == "modern-slate"
        done_inherit = _wait_terminal(repo, r_inherit["id"])
        rv3 = done_inherit["resume_versions"][-1]
        assert rv3["artifact"]["page_fit"]["applied_layout"]["theme_id"] == "modern-slate"

        # source_order preserves non-default theme_id
        order = content_choice(rv3["content"]).model_dump()
        r_order = service.source_order(rv3["id"], rv3["id"], order)
        assert r_order["layout"]["theme_id"] == "modern-slate"
        done_order = _wait_terminal(repo, r_order["id"])
        rv4 = done_order["resume_versions"][-1]
        assert rv4["artifact"]["page_fit"]["applied_layout"]["theme_id"] == "modern-slate"

        # Switch explicitly back to classic-blue -> omits theme_id key
        r_reset = service.reflow(
            rv4["id"],
            rv4["id"],
            {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11, "theme_id": "classic-blue"},
        )
        assert "theme_id" not in r_reset["layout"]
        done_reset = _wait_terminal(repo, r_reset["id"])
        rv5 = done_reset["resume_versions"][-1]
        assert "theme_id" not in rv5["artifact"]["page_fit"]["applied_layout"]
    finally:
        service.shutdown()


@pytest.mark.slow
@pytest.mark.parametrize("theme_id", RESUME_THEME_IDS)
@pytest.mark.parametrize("with_photo", [False, True])
def test_real_chromium_render_all_themes_with_and_without_photo(tmp_path: Path, theme_id: str, with_photo: bool):
    renderer = _managed_renderer(tmp_path)
    layout: dict[str, object] = {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11}
    if theme_id != DEFAULT_RESUME_THEME_ID:
        layout["theme_id"] = theme_id
    content = _rich_resume_content(with_photo=with_photo)
    tag = f"{theme_id}-{'photo' if with_photo else 'nophoto'}"
    artifact = renderer.render(f"req-{tag}", f"rv-{tag}", content, layout)
    assert artifact["pdf"]["page_count"] == 1
    assert len(artifact["pages"]) == 1
    assert artifact["pages"][0]["bytes"] > 0
    renderer.verify_artifact(artifact, f"req-{tag}", f"rv-{tag}")
    rendered_html = Path(artifact["html"]["path"]).read_text(encoding="utf-8")
    if theme_id != DEFAULT_RESUME_THEME_ID:
        assert "#1f4e79" not in rendered_html
        assert "font-family:vm-" not in rendered_html
    if with_photo:
        assert 'class="portrait"' in rendered_html
    else:
        assert 'class="portrait"' not in rendered_html


@pytest.mark.slow
@pytest.mark.parametrize("theme_id", ("ink-compact", "modern-slate", "executive-pine"))
def test_real_chromium_new_themes_missing_local_fonts_succeed_without_blocking(tmp_path: Path, theme_id: str):
    renderer = _missing_font_renderer(tmp_path)
    artifact = renderer.render(
        f"req-nofont-{theme_id}",
        f"rv-nofont-{theme_id}",
        _rich_resume_content(with_photo=False),
        {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11, "theme_id": theme_id},
    )
    assert artifact["pdf"]["page_count"] == 1
    assert len(artifact["pages"]) == 1
    assert artifact["pages"][0]["bytes"] > 0
    renderer.verify_artifact(artifact, f"req-nofont-{theme_id}", f"rv-nofont-{theme_id}")
