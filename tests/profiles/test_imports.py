from __future__ import annotations

import asyncio
import base64
import html
import io
import multiprocessing
import time
import zipfile
from pathlib import Path

import pytest
from playwright.async_api import async_playwright
from pypdf import PdfWriter

from backend.profiles.imports import ImportFailure, ImportManager, parse_document_with_timeout
from tests.support.profile_fixtures import write_docx


CONTENT = """## 基本信息
姓名：测试候选人
## 教育经历
虚构大学 软件工程
## 项目经历
名称：本地工作台
角色：开发
时间：2026
内容：实现本地资料编辑
## 技能
Python
## 未定义章节
这段无法可靠归类
"""


def _slow_parser(sender, suffix: str, content: bytes) -> None:
    time.sleep(5)
    sender.send(("ok", (content.decode("utf-8"), ["line:1"])))
    sender.close()


def preview(manager: ImportManager, filename: str, content: bytes):
    intent = manager.create_intent(filename, len(content))
    return manager.create_preview(str(intent["intent_token"]), filename, base64.b64encode(content).decode("ascii"))


def test_md_and_docx_preserve_content_sources_and_unclassified(tmp_path):
    manager = ImportManager(tmp_path / "imports", tmp_path / "missing-pdftotext.exe")
    md = preview(manager, "candidate.md", CONTENT.encode("utf-8"))
    assert md["facts"]["basic_info"][0]["text"] == "测试候选人"
    assert md["facts"]["projects"][0]["content"][0]["source"]["locator"].startswith("line:")
    assert any("无法可靠归类" in item["text"] for item in md["unclassified"])
    docx_path = tmp_path / "candidate.docx"
    write_docx(docx_path, CONTENT.splitlines())
    docx = preview(manager, "candidate.docx", docx_path.read_bytes())
    assert docx["facts"]["skills"][0]["text"] == "Python"
    assert docx["facts"]["skills"][0]["source"]["kind"] == "docx"


def test_intent_is_one_time_and_unsupported_or_wrong_size_is_rejected(tmp_path):
    manager = ImportManager(tmp_path / "imports", tmp_path / "missing.exe")
    with pytest.raises(ImportFailure, match="IMPORT_UNSUPPORTED"):
        manager.create_intent("photo.png", 12)
    token = manager.create_intent("x.md", 3)["intent_token"]
    with pytest.raises(ImportFailure, match="CAPACITY_EXCEEDED"):
        manager.create_preview(str(token), "x.md", base64.b64encode(b"four").decode())
    with pytest.raises(ImportFailure, match="IMPORT_CONFIRMATION_REQUIRED"):
        manager.create_preview(str(token), "x.md", base64.b64encode(b"abc").decode())


def test_docx_external_relationship_and_zip_bomb_are_rejected(tmp_path):
    manager = ImportManager(tmp_path / "imports", tmp_path / "missing.exe")
    external = tmp_path / "external.docx"
    write_docx(external, ["技能", "Python"])
    with zipfile.ZipFile(external, "a") as archive:
        archive.writestr("word/_rels/document.xml.rels", '<Relationships><Relationship TargetMode="External" Target="https://invalid.example"/></Relationships>')
    with pytest.raises(ImportFailure, match="IMPORT_PARSE_FAILED"):
        preview(manager, "external.docx", external.read_bytes())


def test_docx_allows_standard_ooxml_http_and_mailto_hyperlinks(tmp_path):
    manager = ImportManager(tmp_path / "imports", tmp_path / "missing.exe")

    # 1. Standard OOXML package namespace with internal + https + mailto hyperlinks.
    namespaced = tmp_path / "resume-links.docx"
    write_docx(namespaced, ["## 技能", "Python", "https://github.com/example/repo"])
    with zipfile.ZipFile(namespaced, "a") as archive:
        archive.writestr(
            "word/_rels/document.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="https://github.com/example/repo" TargetMode="External"/>'
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="mailto:candidate@example.com" TargetMode="External"/>'
            '<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="http://portfolio.example.com" TargetMode="External"/>'
            "</Relationships>",
        )
    parsed = preview(manager, "resume-links.docx", namespaced.read_bytes())
    assert parsed["facts"]["skills"][0]["text"] == "Python"
    assert "https://github.com/example/repo" in parsed["raw_text"]

    # 2. Un-namespaced Relationships with valid hyperlink Type and safe target.
    unnamespaced = tmp_path / "resume-links-no-ns.docx"
    write_docx(unnamespaced, ["## 技能", "FastAPI"])
    with zipfile.ZipFile(unnamespaced, "a") as archive:
        archive.writestr(
            "word/_rels/document.xml.rels",
            '<Relationships>'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="mailto:candidate@example.com" TargetMode="external"/>'
            "</Relationships>",
        )
    parsed_no_ns = preview(manager, "resume-links-no-ns.docx", unnamespaced.read_bytes())
    assert parsed_no_ns["facts"]["skills"][0]["text"] == "FastAPI"


@pytest.mark.parametrize(
    ("label", "rels_member", "rels_xml"),
    [
        (
            "attached_template",
            "word/_rels/settings.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/attachedTemplate" Target="https://evil.example/payload.dotm" TargetMode="External"/>'
            "</Relationships>",
        ),
        (
            "external_image",
            "word/_rels/document.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="https://tracker.example/pixel.png" TargetMode="External"/>'
            "</Relationships>",
        ),
        (
            "missing_type",
            "_rels/.rels",
            '<Relationships><Relationship Id="rId1" Target="https://example.com" TargetMode="External"/></Relationships>',
        ),
        (
            "file_scheme_hyperlink",
            "word/_rels/document.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="file:///C:/Windows/win.ini" TargetMode="External"/>'
            "</Relationships>",
        ),
        (
            "unc_path_hyperlink",
            "word/_rels/document.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="\\\\attacker\\share\\x" TargetMode="External"/>'
            "</Relationships>",
        ),
        (
            "javascript_hyperlink",
            "word/_rels/document.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="javascript:alert(1)" TargetMode="External"/>'
            "</Relationships>",
        ),
        (
            "empty_target_hyperlink",
            "word/_rels/document.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="" TargetMode="External"/>'
            "</Relationships>",
        ),
        (
            "doctype_injection",
            "word/_rels/document.xml.rels",
            '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe "boom">]><Relationships/>',
        ),
        (
            "lowercase_entity_injection",
            "word/_rels/document.xml.rels",
            '<?xml version="1.0"?><!doctype foo [<!entity xxe "boom">]><Relationships/>',
        ),
        (
            "malformed_rels_xml",
            "word/_rels/document.xml.rels",
            "<Relationships><Relationship Id='rId1'",
        ),
        (
            "case_variant_targetmode_collision",
            "word/_rels/document.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/attachedTemplate" Target="https://evil.example/payload.dotm" TargetMode="External" targetmode="Internal"/>'
            "</Relationships>",
        ),
        (
            "case_variant_type_and_target_collision",
            "word/_rels/document.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/attachedTemplate" type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="file:///C:/Windows/win.ini" target="https://safe.example" TargetMode="External"/>'
            "</Relationships>",
        ),
        (
            "case_variant_relationship_tag",
            "word/_rels/document.xml.rels",
            '<Relationships>'
            '<relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/attachedTemplate" Target="https://evil.example/payload.dotm" TargetMode="External"/>'
            "</Relationships>",
        ),
    ],
)
def test_docx_rejects_unsafe_relationships_dtd_and_malformed_rels(tmp_path, label: str, rels_member: str, rels_xml: str):
    manager = ImportManager(tmp_path / "imports", tmp_path / "missing.exe")
    bad_docx = tmp_path / f"bad-{label}.docx"
    write_docx(bad_docx, ["## 技能", "Python"])
    with zipfile.ZipFile(bad_docx, "a") as archive:
        archive.writestr(rels_member, rels_xml)
    with pytest.raises(ImportFailure, match="IMPORT_PARSE_FAILED"):
        preview(manager, f"bad-{label}.docx", bad_docx.read_bytes())


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be"])
def test_docx_rejects_utf16_dtd_and_entity_in_rels_and_document(tmp_path, encoding: str):
    manager = ImportManager(tmp_path / "imports", tmp_path / "missing.exe")

    # 1. UTF-16 DTD/ENTITY inside .rels
    rels_utf16 = tmp_path / f"utf16-rels-{encoding}.docx"
    write_docx(rels_utf16, ["## 技能", "Python"])
    rels_payload = (
        '<?xml version="1.0" encoding="UTF-16"?>'
        '<!DOCTYPE foo [<!ENTITY xxe "boom">]>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>'
    ).encode(encoding)
    with zipfile.ZipFile(rels_utf16, "a") as archive:
        archive.writestr("word/_rels/document.xml.rels", rels_payload)
    with pytest.raises(ImportFailure, match="IMPORT_PARSE_FAILED"):
        preview(manager, rels_utf16.name, rels_utf16.read_bytes())

    # 2. UTF-16 DTD/ENTITY inside word/document.xml
    doc_utf16 = tmp_path / f"utf16-doc-{encoding}.docx"
    doc_payload = (
        '<?xml version="1.0" encoding="UTF-16"?>'
        '<!DOCTYPE w:document [<!ENTITY xxe "boom">]>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>Python</w:t></w:r></w:p></w:body></w:document>"
    ).encode(encoding)
    with zipfile.ZipFile(doc_utf16, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr("word/document.xml", doc_payload)
    with pytest.raises(ImportFailure, match="IMPORT_PARSE_FAILED"):
        preview(manager, doc_utf16.name, doc_utf16.read_bytes())


def test_docx_rejects_duplicate_zip_member_shadowing_and_zip_bomb(tmp_path):
    manager = ImportManager(tmp_path / "imports", tmp_path / "missing.exe")

    # 1. Duplicate word/_rels/document.xml.rels: first malicious attachedTemplate, second benign hyperlink
    shadow_rels = tmp_path / "shadow-rels.docx"
    write_docx(shadow_rels, ["## 技能", "Python"])
    with zipfile.ZipFile(shadow_rels, "a") as archive:
        archive.writestr(
            "word/_rels/document.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/attachedTemplate" Target="https://evil.example/payload.dotm" TargetMode="External"/>'
            "</Relationships>",
        )
        archive.writestr(
            "word/_rels/document.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="https://github.com/example/repo" TargetMode="External"/>'
            "</Relationships>",
        )
    with pytest.raises(ImportFailure, match="IMPORT_PARSE_FAILED"):
        preview(manager, "shadow-rels.docx", shadow_rels.read_bytes())

    # 2. Duplicate word/document.xml shadowing rejected
    shadow_doc = tmp_path / "shadow-doc.docx"
    write_docx(shadow_doc, ["## 技能", "Python"])
    with zipfile.ZipFile(shadow_doc, "a") as archive:
        archive.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Shadow</w:t></w:r></w:p></w:body></w:document>',
        )
    with pytest.raises(ImportFailure, match="IMPORT_PARSE_FAILED"):
        preview(manager, "shadow-doc.docx", shadow_doc.read_bytes())

    # 3. Synthetic zip-bomb (>64 MB uncompressed, compressed to ~65 KB) rejected with CAPACITY_EXCEEDED
    bomb = tmp_path / "zip-bomb.docx"
    write_docx(bomb, ["## 技能", "Python"])
    with zipfile.ZipFile(bomb, "a", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/padding.bin", b"\x00" * (65 * 1024 * 1024))
    with pytest.raises(ImportFailure, match="CAPACITY_EXCEEDED"):
        preview(manager, "zip-bomb.docx", bomb.read_bytes())


def test_pdf_fallback_classifies_damaged_encrypted_and_scanned_without_pdftotext(tmp_path):
    manager = ImportManager(tmp_path / "imports", tmp_path / "missing-pdftotext.exe")
    with pytest.raises(ImportFailure, match="IMPORT_PDF_DAMAGED"):
        preview(manager, "corrupt.pdf", b"%PDF-1.4 synthetic scan")

    encrypted_writer = PdfWriter()
    encrypted_writer.add_blank_page(width=595.28, height=841.89)
    encrypted_writer.encrypt("secret")
    encrypted_buf = io.BytesIO()
    encrypted_writer.write(encrypted_buf)
    with pytest.raises(ImportFailure, match="IMPORT_PDF_ENCRYPTED"):
        preview(manager, "encrypted.pdf", encrypted_buf.getvalue())

    blank_writer = PdfWriter()
    blank_writer.add_blank_page(width=595.28, height=841.89)
    blank_buf = io.BytesIO()
    blank_writer.write(blank_buf)
    with pytest.raises(ImportFailure, match="IMPORT_PDF_NO_TEXT"):
        preview(manager, "scan.pdf", blank_buf.getvalue())


def test_pdf_fallback_locators_preserve_multipage_page_numbers():
    locators = ImportManager._build_pdf_locators("line1\nline2\n\fline3\n\fline4")
    assert locators == ["page:1:line:1", "page:1:line:2", "page:1:line:3", "page:2:line:4", "page:2:line:5", "page:3:line:6"]


def test_pdf_fallback_deadline_terminates_worker_without_orphan():
    started = time.monotonic()
    with pytest.raises(ImportFailure, match="IMPORT_PARSE_FAILED"):
        parse_document_with_timeout(".pdf", b"%PDF-1.4 slow", timeout_seconds=0.1, worker=_slow_parser)
    assert time.monotonic() - started < 2
    assert not any(child.name == "job-workbench-import-parser" for child in multiprocessing.active_children())


@pytest.mark.slow
def test_actual_pdftotext_parses_same_text_fixture(tmp_path):
    root = Path(__file__).resolve().parents[2]
    pdf = tmp_path / "candidate.pdf"
    asyncio.run(_make_text_pdf(pdf, root))
    manager = ImportManager(tmp_path / "imports", root / "work/environment/poppler/poppler-26.09.0/Library/bin/pdftotext.exe")
    parsed = preview(manager, "candidate.pdf", pdf.read_bytes())
    assert parsed["facts"]["basic_info"][0]["text"] == "测试候选人"
    assert parsed["facts"]["skills"][0]["text"] == "Python"
    assert parsed["facts"]["skills"][0]["source"]["kind"] == "pdf"


@pytest.mark.slow
def test_pdfminer_fallback_parses_same_text_fixture_without_pdftotext(tmp_path):
    root = Path(__file__).resolve().parents[2]
    pdf = tmp_path / "candidate-fallback.pdf"
    asyncio.run(_make_text_pdf(pdf, root))
    manager = ImportManager(tmp_path / "imports", tmp_path / "missing-pdftotext.exe")
    parsed = preview(manager, "candidate-fallback.pdf", pdf.read_bytes())
    assert parsed["facts"]["basic_info"][0]["text"] == "测试候选人"
    assert parsed["facts"]["skills"][0]["text"] == "Python"
    assert parsed["facts"]["skills"][0]["source"]["kind"] == "pdf"
    assert parsed["facts"]["skills"][0]["source"]["locator"].startswith("page:1:line:")
    assert any("无法可靠归类" in item["text"] for item in parsed["unclassified"])


def test_md_docx_deadline_terminates_worker_without_orphan():
    started = time.monotonic()
    with pytest.raises(ImportFailure, match="IMPORT_PARSE_FAILED"):
        parse_document_with_timeout(".md", b"slow", timeout_seconds=0.1, worker=_slow_parser)
    assert time.monotonic() - started < 2
    assert not any(child.name == "job-workbench-import-parser" for child in multiprocessing.active_children())


async def _make_text_pdf(path: Path, root: Path) -> None:
    executable = root / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe"
    font = (root / "work/environment/fonts/NotoSansCJKsc-Regular.otf").resolve().as_uri()
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(executable_path=str(executable), headless=True)
        page = await browser.new_page()
        await page.set_content(f"<style>@font-face{{font-family:noto;src:url('{font}')}}pre{{font-family:noto}}</style><pre>{html.escape(CONTENT)}</pre>")
        await page.pdf(path=str(path), format="A4")
        await browser.close()
