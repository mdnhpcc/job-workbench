"""Synthetic checks for the approved display contract, never new resume facts."""
from copy import deepcopy
import hashlib
import base64
import json
from pathlib import Path
import pytest
from backend.materials.presentation import contacts, education_text, certificate_parts, styled_text, markup
from backend.materials.input_builder import model_visible_input
from backend.profiles.schemas import CandidateFacts, payload_hash

def synthetic_formatted_pdf():
    """A tiny entirely fictional PDF with explicit PDF face names, no font files."""
    stream=b'BT /F1 9.45 Tf 60 750 Td (TEST ONLY body ) Tj /F2 9.45 Tf (CODE) Tj 0 -20 Td /F1 9.45 Tf (TEST ONLY school | ) Tj /F3 9.45 Tf (2025) Tj ET'
    objects=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595.28 841.89] /Resources << /Font << /F1 4 0 R /F2 5 0 R /F3 6 0 R >> >> /Contents 7 0 R >>',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /ArialMT /Encoding /WinAnsiEncoding >>',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Arial-BoldItalicMT /Encoding /WinAnsiEncoding >>',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Arial-Black /Encoding /WinAnsiEncoding >>',
        b'<< /Length '+str(len(stream)).encode()+b' >>\nstream\n'+stream+b'\nendstream']
    output=b'%PDF-1.4\n';offsets=[0]
    for index,obj in enumerate(objects,1):
        offsets.append(len(output));output+=str(index).encode()+b' 0 obj\n'+obj+b'\nendobj\n'
    start=len(output);output+=b'xref\n0 8\n0000000000 65535 f \n'
    output+=b''.join(f'{offset:010d} 00000 n \n'.encode() for offset in offsets[1:])
    return output+b'trailer\n<< /Size 8 /Root 1 0 R >>\nstartxref\n'+str(start).encode()+b'\n%%EOF\n'

def bound(text,font="ArialMT"):
    return {"text_sha256":hashlib.sha256(text.encode()).hexdigest(),"runs":[{"start":0,"end":len(text),"font":font,"color":"#222222"}]}

def test_pdf_import_local_styles_review_save_freeze_and_materialize(tmp_path):
    from backend.profiles.imports import ImportManager
    from backend.profiles.repository import ProfileRepository
    from backend.profiles.service import ProfileService
    from backend.profiles.schemas import ResumeSelection
    from backend.materials.repository import MaterialRepository
    from backend.materials.contract import ResumeChoice
    from backend.materials.materializer import materialize_resume, assert_verbatim
    from tests.support.material_fixtures import stage5_database
    root=Path(__file__).resolve().parents[2]
    response={"schema_version":"resume-import-v2","basic_info":[],"summary":["TEST ONLY body CODE"],"education":["TEST ONLY school | 2025"],"certificates":[],"skills":[],"projects":[],"work_experiences":[],"unclassified":[]}
    calls=[]
    class Stub:
        def invoke(self,system,user):
            calls.append(json.loads(user));return json.dumps(response)
    path,jobs=stage5_database(tmp_path,1)
    profiles=ProfileRepository(path)
    manager=ImportManager(tmp_path/"imports",root/"work/environment/poppler/poppler-26.09.0/Library/bin/pdftotext.exe",Stub())
    raw=synthetic_formatted_pdf();intent=manager.create_intent("test-only.pdf",len(raw))
    preview=manager.create_preview(intent["intent_token"],"test-only.pdf",base64.b64encode(raw).decode(),"model")
    preview=manager.classify_preview(preview["preview_id"],True)
    assert len(calls)==1 and set(calls[0])=={"schema_version","text"}
    facts=CandidateFacts.model_validate(preview["facts"])
    summary=facts.summary[0];education=facts.education[0]
    assert facts.presentation[summary.id].runs[-1].font=="Arial-BoldItalicMT"
    assert facts.presentation[education.id].runs[-1].font=="Arial-Black"
    service=ProfileService(profiles,manager);previous=profiles.current_fact()
    saved=service.save_fact(facts,previous["id"],None,preview["preview_id"],review_confirmed=True)
    assert profiles.history("facts",previous["id"])["payload"]==previous["payload"]
    service.save_selection(ResumeSelection(display_counts_confirmed=True),saved["facts"]["id"],saved["selection"]["id"])
    repo=MaterialRepository(path);row=repo.create_request(jobs[0],None,"TEST ONLY",mode="production")
    frozen=repo.validate_frozen(row)
    assert frozen["candidate_facts"]["presentation"]==saved["facts"]["payload"]["presentation"]
    value=materialize_resume(frozen,ResumeChoice(project_ids=[],project_content_ids={},skill_ids=[],work_content_ids={}))
    assert_verbatim(value,frozen)
    html=markup(value)
    assert 'font-family:vm-bold-italic' in html and '> CODE</span>' in html
    assert 'font-family:vm-black' in html and '> 2025</span>' in html
    visible=model_visible_input(frozen)
    assert "presentation" not in visible["candidate_facts"] and "presentation" in frozen["candidate_facts"]
    edited=deepcopy(saved["facts"]["payload"]);edited["summary"][0]["text"]+=" edited"
    updated=service.save_fact(CandidateFacts.model_validate(edited),saved["facts"]["id"],ResumeSelection(display_counts_confirmed=True),None)
    assert summary.id not in updated["facts"]["payload"]["presentation"]
    assert education.id in updated["facts"]["payload"]["presentation"]
    assert repo.validate_frozen(row)==frozen

@pytest.mark.parametrize("mutation",["font","color","extra","gap","length","id"])
def test_presentation_schema_rejects_illegal_styles(mutation):
    value=CandidateFacts.model_validate({"summary":[{"id":"s","text":"TEST ONLY","source":{"kind":"manual","locator":"test-only"}}]}).model_dump(mode="json")
    value["presentation"]={"s":bound("TEST ONLY")};runs=value["presentation"]["s"]["runs"]
    if mutation=="font":runs[0]["font"]='url(untrusted)'
    if mutation=="color":runs[0]["color"]='red; background:url(untrusted)'
    if mutation=="extra":runs[0]["size"]=1
    if mutation=="gap":runs[0]["start"]=1
    if mutation=="length":runs[0]["end"]+=1
    if mutation=="id":value["presentation"]["unknown"]=value["presentation"].pop("s")
    with pytest.raises(ValueError):CandidateFacts.model_validate(value)

def test_pdf_style_binding_ambiguous_absent_and_unsupported_are_unstyled():
    from backend.materials.presentation import bind_pdf_styles
    facts={"summary":[{"id":"s","text":"TEST ONLY"}]}
    def source(text,style):return [(char,style) for char in text if not char.isspace()]
    assert bind_pdf_styles(facts,source("TEST ONLY TEST ONLY",("ArialMT","#222222")))=={}
    assert bind_pdf_styles(facts,source("OTHER",("ArialMT","#222222")))=={}
    assert bind_pdf_styles(facts,source("TEST ONLY",None))=={}

def test_education_composition_retains_bound_digit_font_and_layout_line_strut():
    value=content();raw="TEST ONLY school     2025\nSoftware Bachelor"
    value["education"]=[{"id":"e","text":raw}];value["presentation"]={"e":bound(raw,"Arial-Black")}
    html=markup(value)
    assert " | " in html and "font-family:vm-black" in html and ">2025</span>" in html
    css=(Path(__file__).resolve().parents[2]/"templates/resume_visual_master_v2.html").read_text(encoding="utf-8")
    assert 'li{font-family:vm-yahei;line-height:13.5pt' in css and 'span{line-height:0}' in css

def test_source_style_only_save_keeps_fact_comparison_and_selection(tmp_path):
    from backend.profiles.imports import ImportManager
    from backend.profiles.repository import ProfileRepository
    from backend.profiles.service import ProfileService
    from backend.profiles.schemas import ResumeSelection, candidate_selection_for_facts, SourceRef
    from tests.support.material_fixtures import stage5_database
    path, _ = stage5_database(tmp_path, 1)
    profiles = ProfileRepository(path)
    src = SourceRef(kind="manual", locator="manual-editor")
    facts = CandidateFacts.model_validate({
        "basic_info": [],
        "summary": [],
        "education": [],
        "certificates": [],
        "skills": [{"id": "s1", "text": "Python", "source": src}],
        "projects": [{"id": "p1", "name": "项目", "role": "", "time": "", "source": src, "content": [{"id": "c1", "text": "TEST ONLY body", "source": src}]}],
        "work_experiences": [],
    })
    first, selection = profiles.publish_fact(facts, candidate_selection_for_facts(facts), {}, profiles.current_fact()["id"])
    item = facts.projects[0].content[0]
    value = facts.model_dump(mode="json")
    value["presentation"] = {item.id: bound(item.text)}
    manager = ImportManager(tmp_path / "imports", Path("unused"))
    saved = ProfileService(profiles, manager).save_fact(CandidateFacts.model_validate(value), first["id"], ResumeSelection.model_validate(selection["payload"]), None)
    assert saved["facts"]["payload"]["presentation"] == value["presentation"]

def content():
    return {"visual_template":"visual-master-v2","basic_info":[{"id":"n","label":"信息","text":"TEST ONLY 姓名"},{"id":"c","label":"信息","text":"⼿机： 123-456 | 邮箱：test@example.invalid"},{"id":"w","label":"微信","text":"test-wechat"},{"id":"p","label":"信息","text":"政治面貌：TEST ONLY"}],"summary":[],"skills":[],"work_experiences":[],"projects":[],"education":[],"certificates":[]}

def test_header_whitelist_and_combined_contact_without_mutating_facts():
    value=content();before=deepcopy(value);html=markup(value)
    assert contacts(value["basic_info"])["phone"][0]=="123-456"
    assert contacts(value["basic_info"])["email"][0]=="test@example.invalid"
    assert "政治面貌" not in html and "信息" not in html
    assert "手机：123-456" in html and "邮箱：test@example.invalid" in html and "微信：test-wechat" in html
    assert value==before

def test_education_single_composite_line_without_invented_graduation():
    text="TEST ONLY 学校     2020.09 - 2024.06\n软件工程 全日制 本科"
    result=education_text(text)
    assert result=="TEST ONLY 学校 | 软件工程 全日制 本科 | 2020.09 - 2024.06"
    assert "毕业" not in result and "\n" not in result
    original="TEST ONLY 学校 | 软件工程 | 全日制本科 | 2025年毕业"
    assert education_text(original)==original

def test_certificates_independent_labels_and_parenthesis_comma():
    value=content();text="证书：Cloud (A，B), Java；TEST ONLY 第三项"
    value["certificates"]=[{"id":"cert","text":text}]
    assert [text[a:b].strip() for a,b in certificate_parts(text)]==["Cloud (A，B)","Java","TEST ONLY 第三项"]
    html=markup(value)
    assert html.count('class="certificate"')==3 and ">证书：" not in html
    assert value["certificates"][0]["text"]==text

def test_original_span_styles_are_bound_and_escape_html():
    text="AI<&>";bound={"text_sha256":hashlib.sha256(text.encode()).hexdigest(),"runs":[{"start":0,"end":len(text),"font":"Arial-BoldItalicMT","color":"#000000"}]}
    html=styled_text(text,bound)
    assert "font-weight:700" in html and "font-style:italic" in html and "color:#000000" in html and "AI&lt;&amp;&gt;" in html
    assert styled_text(text+" edited",bound)=="AI&lt;&amp;&gt; edited"
    invalid=deepcopy(bound);invalid["runs"][0]["font"]="url(untrusted)"
    assert styled_text(text,invalid)=="AI&lt;&amp;&gt;"

def test_display_metadata_and_photo_are_absent_from_model_view():
    value={"visual_template":"visual-master-v2","presentation":{"private":"styles"},"candidate_facts":{"photo":{"secret":"image"},"presentation":{"private":"bound-runs"},"basic_info":[]},"resume_flow":"general-v1"}
    before=deepcopy(value);visible=model_visible_input(value)
    assert visible=={"candidate_facts":{"basic_info":[]},"preferences":{},"resume_flow":"general-v1"}
    assert value==before

def test_old_fact_serialization_hash_has_no_added_style_field():
    old=CandidateFacts().model_dump(mode="json")
    assert "presentation" not in old and "photo" not in old
    assert payload_hash(CandidateFacts.model_validate(old))==payload_hash(old)

def test_reference_and_test_data_are_separate_without_semantic_bolding():
    reference=content();reference["projects"]=[{"id":"master-p","name":"MASTER ONLY","role":"","time":"","content":[{"id":"master-t","text":"MASTER ONLY body"}]}]
    test=content();test["projects"]=[{"id":"test-p","name":"TEST ONLY project","role":"","time":"","content":[{"id":"test-t","text":"TEST ONLY body"}]}]
    assert "MASTER ONLY" not in markup(test) and "TEST ONLY project" not in markup(reference)
    assert "font-weight:700" not in markup(test)


@pytest.mark.parametrize("work",[False,True])
@pytest.mark.parametrize("grouped",[False,True])
def test_display_experience_body_continues_without_source_group_headings(work,grouped):
    import html as html_module
    value=content()
    parent={"id":"test-parent","time":"2024-2025","content":[
        {"id":"first","text":"TEST ONLY ungrouped"},
        {"id":"second","text":"TEST ONLY 项目职责作为正文保留 <&>"},
        {"id":"third","text":"TEST ONLY last body"}]}
    parent.update({"company":"TEST ONLY company","position":"TEST ONLY role"} if work else {"name":"TEST ONLY project","role":"TEST ONLY role"})
    if grouped:
        parent["groups"]=[{"id":"g1","title":"SOURCE GROUP ONE"},{"id":"g2","title":"任意源分组标题"}]
        parent["content"][1]["group_id"]="g1";parent["content"][2]["group_id"]="g2"
    value["work_experiences" if work else "projects"]=[parent]
    before=deepcopy(value);rendered=markup(value)
    assert "<h4" not in rendered and "data-group-id" not in rendered
    assert "SOURCE GROUP ONE" not in rendered and "任意源分组标题" not in rendered
    assert rendered.count("<ul>")==1 and rendered.count("<li ")==3
    positions=[rendered.index(f'data-fact-id="{item["id"]}"') for item in parent["content"]]
    assert positions==sorted(positions)
    assert all(html_module.escape(item["text"],quote=True) in rendered for item in parent["content"])
    assert value==before


@pytest.mark.parametrize("entry",["parent","selected-id"])
@pytest.mark.parametrize("prefix",["","技术栈:"," \t技术栈 ：\t "])
def test_display_tech_stack_single_prefix_preserves_bound_slices_and_escaping(entry,prefix):
    import html as html_module
    import re
    from html.parser import HTMLParser
    class Visible(HTMLParser):
        def __init__(self):super().__init__();self.parts=[]
        def handle_data(self,data):self.parts.append(data)
    value=content();raw=prefix+"TEST<&> / GREY";item={"id":"stack","text":raw}
    parent={"id":"parent","name":"TEST ONLY project","role":"","time":"","content":[{"id":"body","text":"TEST ONLY body"}]}
    if entry=="parent":parent["tech_stack"]=item
    else:
        parent["content"].insert(0,item);value["project_tech_stack_ids"]={"parent":["stack"]}
    value["projects"]=[parent]
    runs=[]
    if prefix:runs.append({"start":0,"end":len(prefix),"font":"MicrosoftYaHei","color":"#888888"})
    runs += [{"start":len(prefix),"end":len(prefix)+len("TEST<&>"),"font":"Arial-BoldItalicMT","color":"#000000"},
             {"start":len(prefix)+len("TEST<&>"),"end":len(raw),"font":"Arial-ItalicMT","color":"#888888"}]
    value["presentation"]={"stack":{"text_sha256":hashlib.sha256(raw.encode()).hexdigest(),"runs":runs}}
    before=deepcopy(value);rendered=markup(value)
    stack=re.search(r'<p class="tech-stack"[^>]*>(.*?)</p>',rendered,re.S).group(1)
    visible=Visible();visible.feed(stack)
    assert ''.join(visible.parts)=="技术栈：TEST<&> / GREY"
    assert ''.join(visible.parts).count("技术栈：")==1
    assert 'font-family:vm-bold-italic;font-weight:700;font-style:italic;color:#000000">TEST&lt;&amp;&gt;</span>' in stack
    assert 'font-family:vm-italic;font-weight:400;font-style:italic;color:#888888"> / GREY</span>' in stack
    assert f'data-source-text="{html_module.escape(raw,quote=True)}"' in rendered
    assert rendered.count('data-fact-id="stack"')==1
    assert rendered.index('class="tech-stack"')<rendered.index('data-fact-id="body"')
    assert value==before


@pytest.mark.parametrize("entry",["parent","selected-id"])
@pytest.mark.parametrize("raw",[""," \t\n ","技术栈: \t"])
def test_display_empty_tech_stack_does_not_create_label(entry,raw):
    value=content();item={"id":"empty-stack","text":raw}
    parent={"id":"parent","name":"TEST ONLY project","role":"","time":"","content":[]}
    if entry=="parent":parent["tech_stack"]=item
    else:
        parent["content"]=[item];value["project_tech_stack_ids"]={"parent":["empty-stack"]}
    value["projects"]=[parent];before=deepcopy(value)
    rendered=markup(value)
    assert 'class="tech-stack"' not in rendered and "技术栈：" not in rendered
    assert value==before
