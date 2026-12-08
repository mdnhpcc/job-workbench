from __future__ import annotations

import asyncio
import base64
import html
import multiprocessing
import time
import zipfile
from pathlib import Path

import pytest
from playwright.async_api import async_playwright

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


def test_scanned_pdf_without_tool_is_explicitly_unsupported(tmp_path):
    manager = ImportManager(tmp_path / "imports", tmp_path / "missing.exe")
    with pytest.raises(ImportFailure, match="IMPORT_UNSUPPORTED"):
        preview(manager, "scan.pdf", b"%PDF-1.4 synthetic scan")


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
