"""Synthetic-only unified template tests. No credentials, network or old database."""
from __future__ import annotations

from copy import deepcopy
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from backend.materials.contract import ContractError, ResumeChoice, validate_resume_only
from backend.materials.generator import DeepSeekMaterialAdapter, FixtureMaterialAdapter, MaterialInvocation
from backend.materials.input_builder import build_resume_model_payload, build_resume_user_message
from backend.materials.materializer import assert_verbatim, content_choice, materialize_resume
from backend.materials.prompts import build_resume_system_prompt_for_payload, resume_prompt_flags
from backend.materials.renderer import ResumeRenderer
from backend.materials.repository import MaterialConflict, MaterialIntegrityError, MaterialRepository
from backend.materials.service import MaterialService
from backend.profiles.imports import ImportFailure, ImportManager, parse_structured_text
from backend.profiles.repository import ProfileRepository, VersionConflict
from backend.profiles.schemas import CandidateFacts, ResumeSelection, candidate_selection_for_facts, canonical_json, payload_hash
from backend.profiles.service import ProfileService
from tests.support.profile_fixtures import write_docx
from tests.support.material_fixtures import stage5_database


class StubProvider:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def invoke(self, system, user, correction=None, **kwargs):
        self.calls.append((system, user, correction, kwargs))
        return canonical_json(next(self.responses))


PROJECT_ROOT=Path(__file__).resolve().parents[2]
TASK_ROOT=Path(os.environ["JOB_WORKBENCH_TASK_ROOT"])
OUTPUT=TASK_ROOT/"template-general"/"outputs"
POPPLER=PROJECT_ROOT/"work/environment/poppler/poppler-26.09.0/Library/bin"


def renderer(root):
    return ResumeRenderer(materials_root=root/"materials",template_path=PROJECT_ROOT/"templates/resume_v1.html",
        browser=PROJECT_ROOT/"work/environment/browsers/chromium-1243/chrome-win64/chrome.exe",
        pdfinfo=POPPLER/"pdfinfo.exe",pdftoppm=POPPLER/"pdftoppm.exe",
        regular_font=PROJECT_ROOT/"work/environment/fonts/NotoSansCJKsc-Regular.otf",
        bold_font=PROJECT_ROOT/"work/environment/fonts/NotoSansCJKsc-Bold.otf")


def source_text(long=False, aliases=False):
    body="虚构测试正文，保留原文、标点和编号，说明本地数据处理与验证过程。"*(16 if long else 1)
    lines=["个人信息" if aliases else "基本信息","姓名：TEST ONLY 虚构候选人",
        "自我评价" if aliases else "个人总结","TEST ONLY 个人总结逐字保留，不是实际经历。",
        "教育背景" if aliases else "教育经历","TEST ONLY 虚构大学 软件工程",
        "资格证书" if aliases else "证书","TEST ONLY 虚构实践证书",
        "专业技能" if aliases else "技能","TEST ONLY Python","TEST ONLY SQLite",
        "工作经验" if aliases else "工作经历"]
    for index,time in enumerate(["2020-2021","2024年1月至今","2022-2023"]):
        lines.extend([f"公司：TEST ONLY 公司{index}","职位：TEST ONLY 开发",f"时间：{time}",
            f"内容：TEST ONLY 工作{index}正文A。"+body[:120],f"内容：TEST ONLY 工作{index}正文B。"+body[:120]])
    lines.append("项目经验" if aliases else "项目经历")
    for index,time in enumerate(["2020-2021","2024-至今","2022-2023"]):
        lines.extend([f"项目名称：TEST ONLY 项目{index}","角色：TEST ONLY 开发",f"起止时间：{time}","技术环境：TEST ONLY Python / SQLite"])
        for item in range(5 if long else 2):lines.append(f"内容：TEST ONLY 项目{index}条目{item}。"+body)
    lines.extend(["## 待人工归类","TEST ONLY 这条备注需要用户明确处理。"])
    return "\n".join(lines)


def preview_file(manager,filename,content):
    intent=manager.create_intent(filename,len(content))
    return manager.create_preview(intent["intent_token"],filename,base64.b64encode(content).decode())


def imported(root,kind="md",long=False):
    path,jobs=stage5_database(root,1)
    profiles=ProfileRepository(path)
    service=ProfileService(profiles,ImportManager(root/"imports",POPPLER/"pdftotext.exe"))
    text=source_text(long,kind=="docx")
    if kind=="docx":
        source=root/"synthetic.docx";write_docx(source,text.splitlines());content=source.read_bytes()
    else:content=text.encode()
    preview=preview_file(service.imports,"synthetic."+kind,content)
    assert preview["raw_text"]==text and preview["source"]["sha256"]==hashlib.sha256(content).hexdigest()
    assert preview["unclassified"] and "source_document" not in preview["facts"]
    facts=CandidateFacts.model_validate(preview["facts"])
    current=profiles.current_fact()
    with pytest.raises(ValueError,match="IMPORT_UNCLASSIFIED_NOT_REVIEWED"):
        service.save_fact(facts,current["id"],None,preview["preview_id"])
    assert profiles.current_fact()["id"]==current["id"]
    handled=[item["source"] for item in preview["unclassified"]]
    saved=service.save_fact(facts,current["id"],None,preview["preview_id"],handled_unclassified_sources=handled,unclassified_resolutions=[{"source":source,"action":"exclude","reason":"TEST ONLY 明确排除测试备注"} for source in handled])
    assert profiles.history("facts",current["id"])["payload"]==current["payload"]
    assert json.loads(saved["facts"]["source_json"])["reviewed_import"]["raw_text"]==text
    selection=deepcopy(saved["selection"]["payload"])
    selection.update(project_display_count=3,project_item_display_count=6 if long else 3,
        skill_display_count=2,work_item_display_count=2,display_counts_confirmed=True,target_pages="auto")
    selection["projects"][0]["fixed"]=True
    for item in selection["projects"]:
        item["fixed_content_ids"]=[item["candidate_content_ids"].pop(0)]
    selection["work_experiences"][0]["fixed"]=True
    selection["fixed_skill_ids"]=[selection["candidate_skill_ids"].pop(0)]
    saved_selection=service.save_selection(ResumeSelection.model_validate(selection),saved["facts"]["id"],saved["selection"]["id"])
    assert saved_selection["payload"]==selection
    repo=MaterialRepository(path)
    return service,repo,repo.create_request(jobs[0],None,"TEST ONLY",mode="production")


def model_response(frozen):
    payload, _ = build_resume_model_payload(frozen)
    sys_prompt = build_resume_system_prompt_for_payload(payload)
    usr_msg = build_resume_user_message(payload)
    flags = resume_prompt_flags(payload)
    value = json.loads(
        FixtureMaterialAdapter().generate(
            MaterialInvocation(sys_prompt, usr_msg, payload, flags=flags, stage="material")
        )
    )
    value["project_ids"].reverse()
    value["skill_ids"].reverse()
    for ids in value["project_content_ids"].values():
        ids[1:] = reversed(ids[1:])
    for ids in value["work_content_ids"].values():
        ids.reverse()
    return value


@pytest.mark.slow
@pytest.mark.parametrize("kind,long", [("md", True), ("docx", False)])
def test_import_to_production_adapter_service_actual_template_and_download(tmp_path, monkeypatch, kind, long):
    _, repo, row = imported(tmp_path, kind, long)
    frozen = repo.validate_frozen(row)
    before = canonical_json(frozen)
    assert frozen["resume_flow"] == "general-v1" and "source_document" not in frozen
    greeting_resp = {"schema_version": "job-greeting-v2", "text": "您好，有相关项目和 Python 工程经验，希望沟通该岗位职责。", "evidence_ids": ["S1"]}
    provider = StubProvider([model_response(frozen), greeting_resp])
    actual = renderer(tmp_path)
    service = MaterialService(repo, actual, DeepSeekMaterialAdapter(provider), mode="production")
    monkeypatch.setattr(service, "cleanup_job", lambda _: None)
    service._execute(repo.claim_next())
    done = repo.request(row["id"])
    assert done["status"] == "completed" and done["correction_count"] == 0 and len(provider.calls) == 2, done["error_code"]
    resume = done["resume_versions"][0]
    content = resume["content"]
    assert [x["name"] for x in content["projects"]] == ["TEST ONLY 项目1", "TEST ONLY 项目2", "TEST ONLY 项目0"]
    assert [x["company"] for x in content["work_experiences"]] == ["TEST ONLY 公司1", "TEST ONLY 公司2", "TEST ONLY 公司0"]
    assert content["summary"] == [{"id": x["id"], "text": x["text"]} for x in frozen["candidate_facts"]["summary"]]
    assert canonical_json(repo.validate_frozen(done)) == before
    assert_verbatim(content, frozen)
    html = service.download_path(resume["id"], "html").read_text(encoding="utf-8")
    for section in ("basic_info", "summary", "skills", "education", "certificates"):
        for item in content[section]:
            assert item["text"] in html
    for project in content["projects"]:
        assert project["content"][0]["id"] in frozen["template_project_tech_stack_ids"][project["id"]]
        for item in project["content"]:
            assert item["text"] in html
    for work in content["work_experiences"]:
        for item in work["content"]:
            assert item["text"] in html
    pdf = service.download_path(resume["id"], "pdf")
    extracted = subprocess.run([str(POPPLER / "pdftotext.exe"), "-enc", "UTF-8", str(pdf), "-"], capture_output=True, check=True).stdout.decode("utf-8")
    compact = lambda value: "".join(value.split())
    all_text = [item["text"] for section in ("basic_info", "summary", "skills", "education", "certificates") for item in content[section]]
    all_text += [item["text"] for section in ("projects", "work_experiences") for parent in content[section] for item in parent["content"]]
    assert all(compact(text) in compact(extracted) for text in all_text)
    if long:
        assert resume["artifact"]["pdf"]["page_count"] >= 2
    target = OUTPUT / ("synthetic-" + kind)
    target.mkdir(parents=True, exist_ok=True)
    for out_kind in ("html", "pdf"):
        shutil.copyfile(service.download_path(resume["id"], out_kind), target / ("resume." + out_kind))
    for page in resume["artifact"]["pages"]:
        shutil.copyfile(service.page_path(resume["id"], page["page"]), target / f'page-{page["page"]}.png')
    print("SYNTHETIC_OUTPUT", target, "PAGES", resume["artifact"]["pdf"]["page_count"])


def test_fixed_work_zero_items_summary_integrity_and_work_date_fallback(tmp_path):
    _, repo, row = imported(tmp_path)
    frozen = deepcopy(row["frozen_input"])
    selected = frozen["resume_selection"]
    selected["work_item_display_count"] = 0
    for w_sel in selected["work_experiences"]:
        w_sel["item_display_count"] = 0
    frozen["limits"]["work_items"] = 0
    works = frozen["candidate_facts"]["work_experiences"]
    works[0]["time"] = ""
    works[0]["company"] += " 2025-2026"
    works[1]["time"] = "unknown"
    works[1]["company"] += " 2099"
    _, id_maps = build_resume_model_payload(frozen)
    value = model_response(frozen)
    fixed = selected["work_experiences"][0]["id"]
    ws = id_maps["uuid_to_short"][fixed]
    assert value["work_content_ids"] == {ws: []}
    choice, _ = validate_resume_only(canonical_json(value), frozen, id_maps, inject_priority_tiers=id_maps["inject_priority_tiers"])
    content = materialize_resume(frozen, choice)
    assert content["work_experiences"][0]["id"] == fixed and content["work_experiences"][0]["content"] == []
    value["work_content_ids"] = {}
    with pytest.raises(ContractError) as exc:
        validate_resume_only(canonical_json(value), frozen, id_maps, inject_priority_tiers=id_maps["inject_priority_tiers"])
    assert any(ws in m for m in exc.value.error_messages)
    altered = deepcopy(content)
    altered["summary"] = []
    with pytest.raises(ValueError, match="RESUME_TEXT_NOT_VERBATIM"):
        assert_verbatim(altered, frozen)
    choice = choice.model_copy(update={"work_content_ids": {item["id"]: [] for item in works}})
    assert [w["id"] for w in materialize_resume(frozen, choice)["work_experiences"]] == [works[0]["id"], works[2]["id"], works[1]["id"]]


@pytest.mark.parametrize("mutation", ["stack", "body", "work", "limit", "fixed"])
def test_closed_ids_quantity_fixed_parent_and_stack_gates(tmp_path, mutation):
    _, repo, row = imported(tmp_path)
    frozen = row["frozen_input"]
    _, id_maps = build_resume_model_payload(frozen)
    choice = model_response(frozen)
    if mutation == "stack":
        parent_s = next(iter(choice["project_content_ids"]))
        parent_u = id_maps["short_to_uuid"][parent_s]
        choice["project_content_ids"][parent_s].reverse()
        before = deepcopy(choice)
        normalized, _ = validate_resume_only(canonical_json(choice), frozen, id_maps, inject_priority_tiers=id_maps["inject_priority_tiers"])
        stack = frozen["template_project_tech_stack_ids"][parent_u]
        actual = normalized.project_content_ids[parent_u]
        assert actual[:len(stack)] == stack
        assert len(actual) == len(before["project_content_ids"][parent_s])
        return
    if mutation == "body":
        choice["body"] = "MODEL MUST NOT WRITE RESUME"
    if mutation == "work":
        next(iter(choice["work_content_ids"].values())).append(choice["skill_ids"][0])
    if mutation == "limit":
        choice["skill_ids"].append("unknown")
    if mutation == "fixed":
        fixed_s = id_maps["uuid_to_short"][frozen["resume_selection"]["projects"][0]["id"]]
        choice["project_ids"].remove(fixed_s)
        choice["project_content_ids"].pop(fixed_s)
    with pytest.raises(ContractError):
        validate_resume_only(canonical_json(choice), frozen, id_maps, inject_priority_tiers=id_maps["inject_priority_tiers"])


def test_general_local_reorder_exact_selected_set_conflict_and_no_model(tmp_path, monkeypatch):
    _, repo, row = imported(tmp_path)
    greeting_resp = {"schema_version": "job-greeting-v2", "text": "您好，有相关项目和 Python 工程经验，希望沟通该岗位职责。", "evidence_ids": ["S1"]}
    provider = StubProvider([model_response(row["frozen_input"]), greeting_resp])

    class Memory:
        def render(self, *args):
            return {"pages": []}

    service = MaterialService(repo, Memory(), DeepSeekMaterialAdapter(provider))
    service._execute(repo.claim_next())
    original = repo.request(row["id"])["resume_versions"][0]
    monkeypatch.setattr(service, "start", lambda: None)
    order = content_choice(original["content"]).model_dump()
    order["skill_ids"].reverse()
    for ids in order["work_content_ids"].values():
        ids.reverse()
    for ids in order["project_content_ids"].values():
        ids[1:] = reversed(ids[1:])
    bad = deepcopy(order)
    bad["skill_ids"].append("unselected-skill-id")
    with pytest.raises(MaterialIntegrityError):
        service.source_order(original["id"], original["id"], bad)
    new = service.source_order(original["id"], original["id"], order)
    service._execute(repo.claim_next())
    new = repo.request(new["id"])
    assert new["status"] == "completed" and len(provider.calls) == 2
    assert new["resume_versions"][0]["content"]["skills"][0]["id"] == order["skill_ids"][0]
    assert repo.resume(original["id"])["content"] == original["content"]
    with pytest.raises(MaterialConflict, match="RESUME_VERSION_CONFLICT"):
        service.source_order(original["id"], original["id"], order)


def test_display_counts_confirmation_required_for_resume_snapshot(tmp_path):
    profile, repo, row = imported(tmp_path)
    from backend.db import transaction

    with transaction(repo.path) as cx:
        cx.execute("UPDATE material_requests SET status='completed' WHERE id=?", (row["id"],))
    fact = profile.repository.current_fact()
    sel = profile.repository.current_selection()
    unconfirmed = deepcopy(sel["payload"])
    unconfirmed["display_counts_confirmed"] = False
    profile.save_selection(ResumeSelection.model_validate(unconfirmed), fact["id"], sel["id"])
    with pytest.raises(MaterialIntegrityError, match="DISPLAY_COUNTS_NOT_CONFIRMED"):
        repo.create_request(row["job_id"], None, "")
    confirmed = deepcopy(unconfirmed)
    confirmed["display_counts_confirmed"] = True
    profile.save_selection(ResumeSelection.model_validate(confirmed), fact["id"], profile.repository.current_selection()["id"])
    frozen = repo.create_request(row["job_id"], None, "")["frozen_input"]
    assert frozen["resume_selection"] == confirmed and "source_document" not in frozen


def test_import_capacity_refuses_without_silent_truncation_and_old_serialization_unchanged(tmp_path):
    manager=ImportManager(tmp_path/"imports",POPPLER/"pdftotext.exe")
    with pytest.raises(ImportFailure,match="CAPACITY_EXCEEDED"):
        preview_file(manager,"over.md",("技能\n"+"\n".join("TEST ONLY skill" for _ in range(16))).encode())
    empty=CandidateFacts().model_dump(mode="json")
    assert "summary" not in empty and "source_document" not in empty
    assert payload_hash(CandidateFacts.model_validate(empty))==payload_hash(empty)


def text_pdf(path, text, second_page=None):
    import asyncio
    import html
    from backend.materials.renderer import _render_allowed_html

    bodies = [text, second_page] if second_page else [text]
    pages_html = "".join(
        '<div class="page">'
        + "".join(f"<p>{html.escape(line)}</p>" for line in body.splitlines())
        + "</div>"
        for body in bodies
    )
    html_path = Path(path).with_suffix(".html")
    html_path.write_text(
        "<!doctype html><html><head><meta charset=\"utf-8\"><style>"
        "@page{size:A4;margin:14mm}"
        "body{margin:0;font-size:11pt;line-height:1.5}"
        ".page{page-break-after:always}.page:last-child{page-break-after:auto}"
        "p{margin:0 0 4pt 0}"
        f"</style></head><body>{pages_html}</body></html>",
        encoding="utf-8",
    )
    asyncio.run(
        _render_allowed_html(
            html_path,
            Path(path),
            PROJECT_ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe",
            PROJECT_ROOT / "work/environment/fonts/NotoSansCJKsc-Regular.otf",
            PROJECT_ROOT / "work/environment/fonts/NotoSansCJKsc-Bold.otf",
        )
    )


def test_same_pdf_page_unclassified_each_has_unique_identity_and_partial_review_rejected(tmp_path):
    path,_=stage5_database(tmp_path,1)
    service=ProfileService(ProfileRepository(path),ImportManager(tmp_path/"imports",POPPLER/"pdftotext.exe"))
    pdf=tmp_path/"unclassified.pdf"
    text_pdf(pdf,"TEST ONLY unknown first\nTEST ONLY unknown second\n技能\nPython","## TEST ONLY page two\nTEST ONLY page two body")
    preview=preview_file(service.imports,pdf.name,pdf.read_bytes())
    entries=preview["unclassified"]
    assert len(entries)==4 and len({item["source"] for item in entries})==4
    assert all(item["source"].startswith("pdf:page:1:line:") for item in entries[:2])
    assert all(item["source"].startswith("pdf:page:2:line:") for item in entries[2:])
    facts=CandidateFacts.model_validate(preview["facts"]);current=service.repository.current_fact()
    with pytest.raises(ValueError,match="IMPORT_UNCLASSIFIED_NOT_REVIEWED"):
        service.save_fact(facts,current["id"],None,preview["preview_id"],handled_unclassified_sources=[entries[0]["source"]])
    assert service.repository.current_fact()["id"]==current["id"]
    saved=service.save_fact(facts,current["id"],None,preview["preview_id"],unclassified_resolutions=[{"source":item["source"],"action":"exclude","reason":"TEST ONLY 明确排除测试备注"} for item in entries])
    assert saved["facts"]["id"]!=current["id"]


@pytest.mark.parametrize("kind",["md","docx","pdf"])
def test_unknown_plain_title_and_following_text_never_extend_known_section(tmp_path,kind):
    text="专业技能\nPython\n兴趣爱好\n篮球"
    manager=ImportManager(tmp_path/"imports",POPPLER/"pdftotext.exe")
    if kind=="md":content=text.encode()
    elif kind=="docx":
        path=tmp_path/"unknown.docx";write_docx(path,text.splitlines());content=path.read_bytes()
    else:
        path=tmp_path/"unknown.pdf";text_pdf(path,text);content=path.read_bytes()
    preview=preview_file(manager,"unknown."+kind,content)
    assert [item["text"] for item in preview["facts"]["skills"]]==["Python"]
    assert ["".join(item["text"].split()) for item in preview["unclassified"]]==["兴趣爱好","篮球"]
    assert "兴趣爱好" in "".join(preview["raw_text"].split())


def test_docx_heading_signal_and_duplicate_parent_fields_are_preserved(tmp_path):
    import zipfile
    path=tmp_path/"styled.docx"
    write_docx(path,["技能","Python","TEST ONLY custom heading","TEST ONLY text below heading"])
    with zipfile.ZipFile(path) as archive:xml=archive.read("word/document.xml").decode()
    xml=xml.replace('<w:p><w:r><w:t>TEST ONLY custom heading','<w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>TEST ONLY custom heading')
    # Rebuild this owned synthetic input, retaining a single XML member.
    with zipfile.ZipFile(path,"w") as archive:archive.writestr("word/document.xml",xml)
    preview=preview_file(ImportManager(tmp_path/"imports",POPPLER/"pdftotext.exe"),path.name,path.read_bytes())
    assert len(preview["facts"]["skills"])==1
    assert preview["unclassified"][0]["source"].endswith(":heading")
    assert len(preview["unclassified"])==2
    text="工作经历\n公司：TEST ONLY\n职位：原职位\n角色：冲突职位\n时间：2020-2021\n时间：2024-2025\n内容：TEST ONLY body"
    facts,unknown=parse_structured_text(text,"md",[f"line:{i}" for i in range(1,8)])
    assert facts.work_experiences[0].position=="原职位" and facts.work_experiences[0].time=="2020-2021"
    assert [item["text"] for item in unknown]==["角色：冲突职位","时间：2024-2025"]


def test_candidate_tech_stack_only_blocks_if_project_is_selected_and_fixed_still_gated(tmp_path):
    profile, repo, row = imported(tmp_path)
    selected_dict = deepcopy(row["frozen_input"]["resume_selection"])
    for parent in selected_dict["projects"]:
        parent["fixed"] = False
        parent["candidate_content_ids"] += parent["fixed_content_ids"]
        parent["fixed_content_ids"] = []
    selected_dict.update(project_display_count=0, project_item_display_count=0)
    profile.save_selection(ResumeSelection.model_validate(selected_dict), row["fact_version_id"], profile.repository.current_selection()["id"])
    frozen = repo._snapshot(row["job_id"], None, "")[0]
    payload, id_maps = build_resume_model_payload(frozen)
    value = model_response(frozen)
    assert value["project_ids"] == []
    validate_resume_only(canonical_json(value), frozen, id_maps, inject_priority_tiers=id_maps["inject_priority_tiers"])
    selected_dict.update(project_display_count=1, project_item_display_count=3)
    candidate = selected_dict["projects"][0]
    stack = frozen["template_project_tech_stack_ids"][candidate["id"]][0]
    candidate["candidate_content_ids"].remove(stack)
    profile.save_selection(ResumeSelection.model_validate(selected_dict), row["fact_version_id"], profile.repository.current_selection()["id"])
    frozen = repo._snapshot(row["job_id"], None, "")[0]
    payload, id_maps = build_resume_model_payload(frozen)
    value = model_response(frozen)
    value.update(project_ids=[], project_content_ids={})
    validate_resume_only(canonical_json(value), frozen, id_maps, inject_priority_tiers=id_maps["inject_priority_tiers"])
    ps = id_maps["uuid_to_short"][candidate["id"]]
    cand_shorts = [id_maps["uuid_to_short"][x] for x in candidate["candidate_content_ids"]]
    value.update(project_ids=[ps], project_content_ids={ps: cand_shorts})
    with pytest.raises(ContractError):
        validate_resume_only(canonical_json(value), frozen, id_maps, inject_priority_tiers=id_maps["inject_priority_tiers"])
    candidate["fixed"] = True
    profile.save_selection(ResumeSelection.model_validate(selected_dict), row["fact_version_id"], profile.repository.current_selection()["id"])
    with pytest.raises(MaterialIntegrityError, match="TECH_STACK_SELECTION_REQUIRED"):
        repo._snapshot(row["job_id"], None, "")
    candidate["candidate_content_ids"].append(stack)
    selected_dict["project_item_display_count"] = 0
    candidate["item_display_count"] = 0
    profile.save_selection(ResumeSelection.model_validate(selected_dict), row["fact_version_id"], profile.repository.current_selection()["id"])
    with pytest.raises(MaterialIntegrityError, match="TECH_STACK_SELECTION_REQUIRED"):
        repo._snapshot(row["job_id"], None, "")


@pytest.mark.parametrize("kind,code",[("scan","IMPORT_PDF_NO_TEXT"),("encrypted","IMPORT_PDF_ENCRYPTED"),("damaged","IMPORT_PDF_DAMAGED")])
def test_actual_pdf_error_boundaries(tmp_path,kind,code):
    from PIL import Image
    from pypdf import PdfWriter
    path=tmp_path/(kind+".pdf")
    if kind=="damaged":path.write_bytes(b"%PDF-1.4\nTEST ONLY corrupt object\n%%EOF")
    elif kind=="scan":
        Image.new("RGB",(30,30),(255,255,255)).save(path,format="PDF")
    else:
        writer=PdfWriter()
        writer.add_blank_page(width=595.28,height=841.89)
        writer.encrypt(user_password="synthetic-user",owner_password="synthetic-owner",algorithm="AES-256")
        with path.open("wb") as stream:
            writer.write(stream)
    manager=ImportManager(tmp_path/"imports",POPPLER/"pdftotext.exe")
    with pytest.raises(ImportFailure,match=code):preview_file(manager,path.name,path.read_bytes())


