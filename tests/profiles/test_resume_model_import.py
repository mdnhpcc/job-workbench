"""Direct-import contract tests using explicitly synthetic stub responses only."""
from copy import deepcopy
import base64
import json
from pathlib import Path
import time

import pytest
from pydantic import ValidationError

from backend.profiles.imports import ImportManager
from backend.profiles.model_import import FixtureImportAdapter, ImportClassification, SYSTEM_PROMPT, model_input, reconstruct
from backend.profiles.schemas import CandidateFacts, canonical_json
from backend.profiles.repository import ProfileRepository, VersionConflict
from backend.profiles.routes import FactSaveRequest
from backend.profiles.service import ProfileService
from backend.model_provider import ModelProviderError
from tests.support.profile_fixtures import write_docx
from tests.support.material_fixtures import stage5_database

PROJECT = Path(__file__).resolve().parents[2]
POPPLER = PROJECT / "work/environment/poppler/poppler-26.09.0/Library/bin"


def sample():
    return "\n".join([
        "个人信息", "TEST ONLY 虚构候选人 电话：000-TEST-000", "自我评价", "TEST ONLY 原文总结。",
        "教育背景", "TEST ONLY 虚构大学 软件工程", "资格证书", "TEST ONLY 虚构证书", "专业技能", "TEST ONLY Python", "TEST ONLY SQLite",
        "工作经验", "公司：TEST ONLY 虚构甲公司", "职位：TEST ONLY 开发", "时间：2020-2021", "工作职责", "TEST ONLY 工作职责原文。", "个人业绩", "TEST ONLY 工作业绩原文。",
        "项目经验", "项目名称：TEST ONLY 虚构项目甲", "角色：TEST ONLY 开发", "时间：2024-2025", "技术栈：TEST ONLY Python / SQLite", "项目职责", "TEST ONLY 重复原文。", "TEST ONLY 第二条职责。", "个人业绩", "TEST ONLY 重复原文。",
        "项目名称：TEST ONLY 虚构项目乙", "时间：2021-2022", "TEST ONLY 无分组描述原文。"])


def preview(manager, text=None):
    content = (text or sample()).encode()
    intent = manager.create_intent("synthetic.md", len(content))
    return manager.create_preview(intent["intent_token"], "synthetic.md", base64.b64encode(content).decode(), "model")


def response(value):
    return json.loads(FixtureImportAdapter().invoke("", canonical_json(model_input(value))))


@pytest.mark.parametrize("kind", ["md", "docx"])
def test_actual_extract_direct_structure_file_sources_and_occurrences(tmp_path, kind):
    manager = ImportManager(tmp_path / "imports", POPPLER / "pdftotext.exe", FixtureImportAdapter())
    if kind == "md":
        content = sample().encode()
    else:
        path = tmp_path / "source.docx"; write_docx(path, sample().splitlines()); content = path.read_bytes()
    intent = manager.create_intent("source." + kind, len(content))
    raw = manager.create_preview(intent["intent_token"], "source." + kind, base64.b64encode(content).decode(), "model")
    assert raw["facts"]["projects"] == [] and raw["classification"] == "awaiting-model-consent"
    assert "fragments" not in raw
    with pytest.raises(ValueError, match="CONSENT_REQUIRED"):
        manager.classify_preview(raw["preview_id"], False)
    result = manager.classify_preview(raw["preview_id"], True)
    facts = CandidateFacts.model_validate(result["facts"])
    assert len(facts.projects) == 2 and len(facts.work_experiences) == 1 and not result["unclassified"]
    assert all(result["facts"].get(section) for section in ("basic_info", "summary", "education", "certificates", "skills"))
    first = facts.projects[0]
    assert (first.name, first.role, first.time) == ("TEST ONLY 虚构项目甲", "TEST ONLY 开发", "2024-2025")
    assert len(first.content) == 4 and [group.title for group in first.groups] == ["项目职责", "个人业绩"]
    repeated = [item for item in first.content if "重复原文。" in item.text]
    assert len(repeated) == 2 and repeated[0].id != repeated[1].id and repeated[0].group_id != repeated[1].group_id
    assert repeated[0].source == repeated[1].source
    assert repeated[0].source.locator == "file:sha256:" + raw["source"]["sha256"]
    assert "audit" not in result and "chars:" not in canonical_json(result["facts"])
    with pytest.raises(ValueError, match="ALREADY_ATTEMPTED"):
        manager.classify_preview(raw["preview_id"], True)


def test_input_contains_only_full_text_and_fixed_contract(tmp_path):
    value = preview(ImportManager(tmp_path / "imports", POPPLER / "pdftotext.exe"))
    assert model_input(value) == {"schema_version": "resume-import-source-v2", "text": sample()}
    for forbidden in ("case_type", "expected", "fragments", "source", "jd"):
        assert forbidden not in model_input(value)
    assert "不润色" in SYSTEM_PROMPT and "参与范围" in SYSTEM_PROMPT
    data = response(value)
    data["projects"][0]["groups"][0]["items"][1] = "TEST ONLY 第二条职责，跨页续行，不改数字123和否定。"
    data["projects"][0]["name"] = "**项目名称：TEST ONLY 虚构项目甲**"
    result = reconstruct(value, ImportClassification.model_validate(data))
    assert len(result["facts"]["projects"][0]["content"]) == 4
    assert result["facts"]["projects"][0]["name"] == "TEST ONLY 虚构项目甲"
    assert result["facts"]["projects"][0]["content"][2]["text"] == data["projects"][0]["groups"][0]["items"][1]


def test_disabled_and_fixture_cannot_send_real_resume(tmp_path):
    manager = ImportManager(tmp_path / "imports", POPPLER / "pdftotext.exe")
    value = preview(manager)
    with pytest.raises(ValueError, match="DISABLED"):
        manager.classify_preview(value["preview_id"], True)
    with pytest.raises(ValueError, match="FIXTURE_REQUIRED"):
        FixtureImportAdapter().invoke("", canonical_json({"text": "普通真实资料"}))


def test_fixture_guard_handles_horizontal_spacing_without_changing_text():
    data = json.loads(FixtureImportAdapter().invoke("", canonical_json({"text": "TEST    ONLY    虚构候选人"})))
    assert data["unclassified"] == ["TEST    ONLY    虚构候选人"]
    for value in ("TESTING ONLY 虚构", "TESTONLY 虚构", "TEST ONLY\n虚构"):
        with pytest.raises(ValueError, match="FIXTURE_REQUIRED"):
            FixtureImportAdapter().invoke("", canonical_json({"text": value}))


@pytest.mark.parametrize("error", ["MODEL_TIMEOUT", "MODEL_BAD_JSON", "MODEL_CONNECTION_FAILED"])
def test_failed_invocation_consumes_single_attempt_and_does_not_publish(tmp_path, error):
    class Failure:
        calls = 0
        def invoke(self, *args):
            self.calls += 1
            raise ModelProviderError(error)
    adapter = Failure(); manager = ImportManager(tmp_path / "imports", POPPLER / "pdftotext.exe", adapter)
    value = preview(manager)
    with pytest.raises(ModelProviderError, match=error):
        manager.classify_preview(value["preview_id"], True)
    assert adapter.calls == 1
    with pytest.raises(ValueError, match="ALREADY_ATTEMPTED"):
        manager.classify_preview(value["preview_id"], True)
    with pytest.raises(ValueError, match="CLASSIFICATION_REQUIRED"):
        manager.reviewed_preview(value["preview_id"], [], CandidateFacts(), review_confirmed=True)


@pytest.mark.parametrize("mutation", ["bad_json", "wrong_type", "missing", "extra_id", "mixed_header", "empty", "empty_group"])
def test_invalid_model_response_retains_full_text_and_raw_without_publish(tmp_path, mutation):
    manager = ImportManager(tmp_path / "imports", POPPLER / "pdftotext.exe")
    value = preview(manager); data = response(value)
    if mutation == "bad_json": raw = '{"unfinished":'
    else:
        if mutation == "wrong_type": data["summary"] = "not-array"
        if mutation == "missing": del data["skills"]
        if mutation == "extra_id": data["projects"][0]["id"] = "model-generated"
        if mutation == "mixed_header": data["projects"][0]["name"] += " | 开发 | 2024"
        if mutation == "empty":
            for key in data:
                if key != "schema_version": data[key] = []
        if mutation == "empty_group": data["projects"][0]["groups"][0]["items"] = []
        raw = canonical_json(data)
    class Stub:
        def invoke(self, *args): return raw
    manager.model_adapter = Stub()
    result = manager.classify_preview(value["preview_id"], True)
    assert result["classification"] == "model-invalid" and result["raw_text"] == sample() and result["model_response"] == raw
    with pytest.raises(ValueError, match="CLASSIFICATION_REQUIRED"):
        manager.reviewed_preview(value["preview_id"], [], CandidateFacts(), review_confirmed=True)


@pytest.mark.parametrize("section,count", [("basic_info",31),("summary",21),("education",21),("certificates",21),("skills",16),("projects",9),("work_experiences",9)])
def test_capacity_never_slices_or_erases_model_draft(tmp_path, section, count):
    manager = ImportManager(tmp_path / "imports", POPPLER / "pdftotext.exe")
    value = preview(manager); data = response(value)
    data[section] = [deepcopy(data[section][0]) for _ in range(count)]
    class Stub:
        def invoke(self, *args): return canonical_json(data)
    manager.model_adapter = Stub()
    result = manager.classify_preview(value["preview_id"], True)
    assert result["classification"] == "model-direct-v2" and result["validation_error"] == "IMPORT_DRAFT_INVALID"
    assert len(result["facts"][section]) == count and result["model_response"] == canonical_json(data)
    with pytest.raises(ValidationError): CandidateFacts.model_validate(result["facts"])
    # A human can remove excess entries and publish only after review.
    result["facts"][section] = result["facts"][section][:1]
    manager.reviewed_preview(value["preview_id"], [], CandidateFacts.model_validate(result["facts"]), review_confirmed=True)


@pytest.mark.parametrize("section,limit", [("projects",10),("work_experiences",20)])
def test_body_capacity_keeps_description_stack_and_every_excess_item(tmp_path, section, limit):
    value = preview(ImportManager(tmp_path / "imports", POPPLER / "pdftotext.exe")); data = response(value)
    parent = data[section][0]; parent["groups"] = []; parent["content"] = [f"TEST ONLY 完整要点{i}" for i in range(limit+1)]
    result = reconstruct(value, ImportClassification.model_validate(data))
    assert len(result["facts"][section][0]["content"]) == limit+1 and result["validation_error"]


def test_review_confirmation_edit_add_remove_group_ids_history_preferences_atomic_reset(tmp_path):
    path, _ = stage5_database(tmp_path, 1); repo = ProfileRepository(path)
    manager = ImportManager(tmp_path / "imports", POPPLER / "pdftotext.exe", FixtureImportAdapter())
    value = manager.classify_preview(preview(manager, "TEST ONLY 虚构待整体审核备注。\n" + sample())["preview_id"], True)
    before = repo.current_fact(); preference = repo.current_preference(); selection = repo.current_selection(); service = ProfileService(repo, manager)
    data = deepcopy(value["facts"]); parent = data["projects"][0]; body_id = parent["content"][1]["id"]
    parent["name"] = "TEST ONLY 审核修订项目名称"; parent["content"][1]["text"] = "TEST ONLY 经用户审核的正文123，不扩大参与范围。"
    parent["groups"][0]["title"] = "审核分组"
    parent["content"][1]["source"]["locator"] = "fake:chars:1-5"
    parent["content"].pop(2)
    data["skills"].append({"id":"manual_added", "text":"TEST ONLY 用户补充", "source":{"kind":"pdf","locator":"fake:chars:1-5"}})
    facts = CandidateFacts.model_validate(data)
    for confirmed in (False, None):
        args = {} if confirmed is None else {"review_confirmed": confirmed}
        with pytest.raises(ValueError, match="CONFIRMATION_REQUIRED"):
            service.save_fact(facts, before["id"], None, value["preview_id"], **args)
        assert repo.current_fact() == before and repo.current_selection() == selection and repo.current_preference() == preference
    body = {"payload": data, "import_preview_id": value["preview_id"]}
    assert FactSaveRequest.model_validate(body).review_confirmed is False
    with pytest.raises(ValidationError): FactSaveRequest.model_validate({**body,"review_confirmed":"true"})
    saved = service.save_fact(facts, before["id"], None, value["preview_id"], review_confirmed=True)
    current = saved["facts"]["payload"]
    assert current["projects"][0]["name"] == parent["name"]
    assert current["projects"][0]["content"][1]["id"] == body_id
    assert current["projects"][0]["content"][1]["source"]["locator"].startswith("file:sha256:")
    assert current["skills"][-1]["source"] == {"kind":"manual","locator":"manual-editor"}
    assert repo.current_fact()["payload"] == current and repo.current_preference() == preference
    assert repo.history("facts",before["id"])["payload"] == before["payload"]
    selected = saved["selection"]; assert selected["fact_version_id"] == saved["facts"]["id"]
    assert selected["payload"]["candidate_skill_ids"][-1] == "manual_added" and not selected["payload"]["display_counts_confirmed"]
    assert json.loads(saved["facts"]["source_json"])["reviewed_import"]["review_confirmed"] is True
    with pytest.raises(VersionConflict): service.save_fact(facts, before["id"], None, value["preview_id"], review_confirmed=True)


def test_awaiting_expired_preview_and_illegal_group_cannot_publish(tmp_path):
    manager = ImportManager(tmp_path / "imports", POPPLER / "pdftotext.exe", FixtureImportAdapter()); value = preview(manager)
    with pytest.raises(ValueError, match="CLASSIFICATION_REQUIRED"): manager.reviewed_preview(value["preview_id"], [], CandidateFacts(), review_confirmed=True)
    result = manager.classify_preview(value["preview_id"], True); data = deepcopy(result["facts"])
    data["projects"][0]["content"][1]["group_id"] = "other-parent"
    with pytest.raises(ValidationError): CandidateFacts.model_validate(data)
    manager._previews[value["preview_id"]] = (time.monotonic()-1801,result)
    with pytest.raises(ValueError, match="unknown preview"): manager.reviewed_preview(value["preview_id"], [], CandidateFacts(), review_confirmed=True)
