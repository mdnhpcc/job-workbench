from __future__ import annotations

from pathlib import Path
import copy
import os

import pytest

pytestmark = pytest.mark.slow

from backend.materials.renderer import MaterialRenderError,ResumeRenderer
from backend.runtime_paths import UnsafeRuntimePath


ROOT=Path(__file__).resolve().parents[2]


def renderer(tmp_path):return ResumeRenderer(materials_root=tmp_path/"materials",template_path=ROOT/"templates/resume_v1.html",browser=ROOT/"work/environment/browsers/chromium-1243/chrome-win64/chrome.exe",pdfinfo=ROOT/"work/environment/poppler/poppler-26.09.0/Library/bin/pdfinfo.exe",pdftoppm=ROOT/"work/environment/poppler/poppler-26.09.0/Library/bin/pdftoppm.exe",regular_font=ROOT/"work/environment/fonts/NotoSansCJKsc-Regular.otf",bold_font=ROOT/"work/environment/fonts/NotoSansCJKsc-Bold.otf")


def content(lines:int):return {"basic_info":[{"id":"b","label":"说明","text":"虚构测试 <script>alert(1)</script> {{x}}"}],"skills":[{"id":f"s{i}","text":("安全文本"*8)+str(i)} for i in range(lines)],"work_experiences":[],"projects":[],"education":[],"certificates":[]}


def test_real_one_page_a4_png_and_escaped_html(tmp_path):
    artifact=renderer(tmp_path).render("request-one","resume-one",content(4),{"font_size_px":12.6,"line_height":1.42,"page_margin_mm":14})
    assert artifact["pdf"]["page_count"]==1 and len(artifact["pages"])==1 and artifact["pages"][0]["bytes"]>0
    text=Path(artifact["html"]["path"]).read_text(encoding="utf-8");assert "&lt;script&gt;" in text and "<script>alert" not in text
    renderer(tmp_path).verify_artifact(artifact,"request-one","resume-one")
    with Path(artifact["pdf"]["path"]).open("ab") as stream:stream.write(b"tamper")
    with pytest.raises(MaterialRenderError,match="ARTIFACT_INTEGRITY_FAILED"):renderer(tmp_path).verify_artifact(artifact)


def test_real_two_pages_and_three_page_rejection(tmp_path):
    two=renderer(tmp_path).render("request-two","resume-two",content(75),{"font_size_px":12.6,"line_height":1.42,"page_margin_mm":14});assert two["pdf"]["page_count"]==2 and len(two["pages"])==2
    with pytest.raises(MaterialRenderError,match="PAGE_LIMIT_EXCEEDED"):renderer(tmp_path).render("request-three","resume-three",content(140),{"font_size_px":12.6,"line_height":1.42,"page_margin_mm":14})


def test_same_root_redirect_page_sequence_and_bytes_rejected(tmp_path):
    active=renderer(tmp_path)
    one=active.render("request-one","resume-one",content(4),{"font_size_px":12.6,"line_height":1.42,"page_margin_mm":14})
    two=active.render("request-two","resume-two",content(4),{"font_size_px":12.6,"line_height":1.42,"page_margin_mm":14})
    redirected=copy.deepcopy(one);redirected["pages"][0]=two["pages"][0]
    with pytest.raises(MaterialRenderError,match="ARTIFACT_INTEGRITY_FAILED"):active.verify_artifact(redirected,"request-one","resume-one")
    wrong_bytes=copy.deepcopy(one);wrong_bytes["pages"][0]["bytes"]+=1
    with pytest.raises(MaterialRenderError,match="ARTIFACT_INTEGRITY_FAILED"):active.verify_artifact(wrong_bytes,"request-one","resume-one")
    wrong_page=copy.deepcopy(one);wrong_page["pages"][0]["page"]=2
    with pytest.raises(MaterialRenderError,match="ARTIFACT_INTEGRITY_FAILED"):active.verify_artifact(wrong_page,"request-one","resume-one")


@pytest.mark.parametrize("injection",['<img src="file:///C:/unrelated.txt">','<link href="https://example.invalid/x.css" rel="stylesheet">','@import url("file:///C:/unrelated.css");'])
def test_template_resource_rejected_before_artifact_directory(tmp_path,injection):
    active=renderer(tmp_path);template=tmp_path/"evil.html"
    template.write_text((ROOT/"templates/resume_v1.html").read_text(encoding="utf-8").replace("</style>",injection+"</style>"),encoding="utf-8")
    active.template=template
    with pytest.raises(MaterialRenderError,match="TEMPLATE_RESOURCE_BLOCKED"):active.render("request-evil","resume-evil",content(1),{"font_size_px":12.6,"line_height":1.42,"page_margin_mm":14})
    assert not (tmp_path/"materials/request-evil").exists()


def test_artifact_path_escape_and_reparse_rejected(tmp_path):
    active=renderer(tmp_path);artifact=active.render("request-safe","resume-safe",content(1),{"font_size_px":12.6,"line_height":1.42,"page_margin_mm":14})
    outside=copy.deepcopy(artifact);outside["pages"][0]["path"]=str(tmp_path/"outside.png")
    with pytest.raises(UnsafeRuntimePath):active.verify_artifact(outside,"request-safe","resume-safe")
    link=tmp_path/"materials/request-safe/linked.png"
    try:os.symlink(artifact["pages"][0]["path"],link)
    except OSError:pytest.skip("local Windows symlink creation unavailable")
    linked=copy.deepcopy(artifact);linked["pages"][0]["path"]=str(link)
    with pytest.raises(UnsafeRuntimePath):active.verify_artifact(linked,"request-safe","resume-safe")
