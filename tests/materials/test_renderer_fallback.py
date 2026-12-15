from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfWriter

from backend.materials import renderer as renderer_mod
from backend.materials.renderer import (
    MaterialRenderError,
    ResumeRenderer,
    _read_pdf_pages_and_size,
    _render_pdf_to_pngs,
    detect_render_browser,
    resolve_render_browser,
)
from backend.rendering import pdf_page_count

ROOT = Path(__file__).resolve().parents[2]


def _write_blank_pdf(path: Path, pages: list[tuple[float, float, int]]) -> Path:
    writer = PdfWriter()
    for width, height, rotate in pages:
        page = writer.add_blank_page(width=width, height=height)
        if rotate:
            page.rotate(rotate)
    with path.open("wb") as stream:
        writer.write(stream)
    return path


def test_detect_render_browser_priority_and_unavailable_error(tmp_path, monkeypatch):
    managed = tmp_path / "managed-chrome.exe"
    managed.write_bytes(b"managed")
    system_chrome = tmp_path / "system-chrome.exe"
    system_chrome.write_bytes(b"chrome")
    system_edge = tmp_path / "system-edge.exe"
    system_edge.write_bytes(b"edge")

    monkeypatch.setattr(renderer_mod, "detect_chrome_executable", lambda: system_chrome)
    monkeypatch.setattr(renderer_mod, "detect_edge_executable", lambda: system_edge)
    assert detect_render_browser(managed) == managed

    missing = tmp_path / "missing-chrome.exe"
    assert detect_render_browser(missing) == system_chrome

    monkeypatch.setattr(renderer_mod, "detect_chrome_executable", lambda: None)
    assert detect_render_browser(missing) == system_edge

    monkeypatch.setattr(renderer_mod, "detect_edge_executable", lambda: None)
    assert detect_render_browser(missing) is None
    with pytest.raises(MaterialRenderError, match="RENDER_BROWSER_UNAVAILABLE"):
        resolve_render_browser(missing)

    active = ResumeRenderer(
        materials_root=tmp_path / "materials-no-browser",
        template_path=ROOT / "templates/resume_v1.html",
        browser=missing,
        pdfinfo=tmp_path / "missing-pdfinfo.exe",
        pdftoppm=tmp_path / "missing-pdftoppm.exe",
        regular_font=tmp_path / "missing-regular.otf",
        bold_font=tmp_path / "missing-bold.otf",
    )
    minimal = {
        "basic_info": [{"id": "b", "label": "姓名", "text": "测试"}],
        "skills": [],
        "work_experiences": [],
        "projects": [],
        "education": [],
        "certificates": [],
    }
    with pytest.raises(MaterialRenderError, match="RENDER_BROWSER_UNAVAILABLE"):
        active.render("req-no-browser", "res-no-browser", minimal, {"font_size_px": 12.6, "line_height": 1.42, "page_margin_mm": 14})
    assert not (tmp_path / "materials-no-browser/req-no-browser").exists()


def test_read_pdf_pages_and_size_pdfminer_fallback_handles_a4_rotation_and_errors(tmp_path):
    missing_pdfinfo = tmp_path / "missing-pdfinfo.exe"

    one_page = _write_blank_pdf(tmp_path / "one.pdf", [(595.28, 841.89, 0)])
    pages, width, height = _read_pdf_pages_and_size(one_page, missing_pdfinfo)
    assert pages == 1
    assert abs(width - 595.28) < 0.5
    assert abs(height - 841.89) < 0.5

    two_pages = _write_blank_pdf(tmp_path / "two.pdf", [(595.28, 841.89, 0), (595.28, 841.89, 0)])
    assert _read_pdf_pages_and_size(two_pages, missing_pdfinfo)[0] == 2
    assert pdf_page_count(two_pages, missing_pdfinfo) == 2

    rotated = _write_blank_pdf(tmp_path / "rotated.pdf", [(841.89, 595.28, 90)])
    r_pages, r_width, r_height = _read_pdf_pages_and_size(rotated, missing_pdfinfo)
    assert r_pages == 1
    assert abs(r_width - 595.28) < 0.5
    assert abs(r_height - 841.89) < 0.5

    non_a4 = _write_blank_pdf(tmp_path / "small.pdf", [(300.0, 300.0, 0)])
    active = ResumeRenderer(
        materials_root=tmp_path / "materials",
        template_path=ROOT / "templates/resume_v1.html",
        browser=tmp_path / "missing-browser.exe",
        pdfinfo=missing_pdfinfo,
        pdftoppm=tmp_path / "missing-pdftoppm.exe",
        regular_font=tmp_path / "missing-regular.otf",
        bold_font=tmp_path / "missing-bold.otf",
    )
    with pytest.raises(MaterialRenderError, match="PDF_NOT_A4"):
        active._inspect_pdf(non_a4, False, {})

    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_bytes(b"not a pdf")
    with pytest.raises(MaterialRenderError, match="PDF_INSPECTION_FAILED"):
        _read_pdf_pages_and_size(corrupt, missing_pdfinfo)


def test_render_pdf_to_pngs_pypdfium2_fallback_produces_144dpi_pngs_and_closes_handles(tmp_path):
    pdf_path = _write_blank_pdf(tmp_path / "two-a4.pdf", [(595.28, 841.89, 0), (595.28, 841.89, 0)])
    target = tmp_path / "out"
    target.mkdir()
    missing_pdftoppm = tmp_path / "missing-pdftoppm.exe"

    _render_pdf_to_pngs(pdf_path, target, pages=2, pdftoppm_path=missing_pdftoppm)

    for index in (1, 2):
        png = target / f"page-{index}.png"
        assert png.is_file() and png.stat().st_size > 0
        with Image.open(png) as img:
            assert img.format == "PNG"
            assert abs(img.width - 1191) <= 3
            assert abs(img.height - 1684) <= 3

    with pytest.raises(MaterialRenderError, match="PNG_PAGE_COUNT_MISMATCH"):
        _render_pdf_to_pngs(pdf_path, target, pages=3, pdftoppm_path=missing_pdftoppm)

    # Confirm pypdfium2 released file handles cleanly on Windows.
    pdf_path.unlink()
    assert not pdf_path.exists()

    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_bytes(b"broken-pdf")
    with pytest.raises(MaterialRenderError, match="PNG_RENDER_FAILED"):
        _render_pdf_to_pngs(corrupt, target, pages=1, pdftoppm_path=missing_pdftoppm)
