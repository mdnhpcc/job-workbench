"""Gold-derived STRUCTURE STUB regression; no claim of model extraction accuracy."""
from copy import deepcopy
import base64
import importlib.util
import json
import os
from pathlib import Path

import pytest

from backend.profiles.imports import ImportManager
from backend.profiles.schemas import canonical_json

PROJECT = Path(__file__).resolve().parents[2]
TASK = Path(os.environ["JOB_WORKBENCH_TASK_ROOT"])
EVIDENCE = TASK / "direct-import"
EVIDENCE.mkdir(parents=True, exist_ok=True)
PUBLIC = PROJECT / "tests/fixtures/resume_import"
SPEC = importlib.util.spec_from_file_location("compare_direct", PUBLIC / "compare_direct.py")
MODULE = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(MODULE)
compare_facts = MODULE.compare_facts
GOLD = json.loads((PUBLIC / "expected.json").read_text(encoding="utf-8-sig"))["cases"]


def structure_stub(gold):
    """Explicit reference-answer stub, never a recorded or real LLM response."""
    data = {key:list(gold[key+"_verbatim"]) for key in ("summary","education","certificates","skills")}
    data["schema_version"] = "resume-import-v2"
    data["basic_info"] = [{"label":value.split("：",1)[0],"text":value.split("：",1)[1]} for value in gold["basic_info_verbatim"]]
    data["unclassified"] = [item["text_verbatim"] for item in gold["manual_review"]]
    for section, key in (("projects","project_entries"),("work_experiences","work_entries")):
        data[section] = []
        for entry in gold[key]:
            work = section == "work_experiences"
            parent = {"company" if work else "name": entry["name"], "position" if work else "role":entry["role"],"time":entry["time_verbatim"],"content":[],"groups":[]}
            if "stack_verbatim" in entry: parent["content"].append(entry["stack_verbatim"])
            if "description_verbatim" in entry: parent["content"].append(entry["description_verbatim"])
            grouped = {number for group in entry["groups"] for number in group["point_numbers"]}
            parent["content"].extend(value for number,value in enumerate(entry["complete_points_verbatim"],1) if number not in grouped)
            for group in entry["groups"]:
                parent["groups"].append({"title":group["heading_verbatim"],"items":[entry["complete_points_verbatim"][number-1] for number in group["point_numbers"]]})
            data[section].append(parent)
    return data


@pytest.mark.parametrize("name", ["graduate.md","operations.docx","multi-experience.pdf"])
def test_public_three_cases_full_extraction_and_direct_stub_exact_comparison(tmp_path,name):
    gold = GOLD[name]; stub = structure_stub(gold)
    class GoldDerivedStub:
        calls = 0
        def invoke(self, system, user, correction=None):
            self.calls += 1
            sent = json.loads(user)
            assert set(sent) == {"schema_version","text"} and correction is None
            assert "TEST ONLY" in sent["text"] and "case_type" not in user and "_verbatim" not in user
            return canonical_json(stub)
    adapter = GoldDerivedStub()
    manager = ImportManager(tmp_path / "imports", PROJECT / "work/environment/poppler/poppler-26.09.0/Library/bin/pdftotext.exe",adapter)
    content = (PUBLIC / name).read_bytes(); intent = manager.create_intent(name,len(content))
    raw = manager.create_preview(intent["intent_token"],name,base64.b64encode(content).decode(),"model")
    result = manager.classify_preview(raw["preview_id"],True)
    differences = compare_facts(result["facts"],result["unclassified"],gold)
    artifact = {"evidence_nature":"gold-derived structure stub; NOT model extraction evidence","source":result["source"],"input_text":raw["raw_text"],"stub_response":stub,"facts":result["facts"],"pending":result["unclassified"],"raw_differences":differences}
    (EVIDENCE/(name.replace(".","-")+"-stub.json")).write_text(json.dumps(artifact,ensure_ascii=False,indent=2),encoding="utf-8")
    assert adapter.calls == 1 and result["classification"] == "model-direct-v2" and not result["validation_error"]
    assert differences == []
    if name == "multi-experience.pdf":
        point = gold["cross_page_point"]["full_text_verbatim"]
        assert sum(item["text"]==point for parent in result["facts"]["work_experiences"] for item in parent["content"]) == 1
        text = gold["repeated_text_occurrences"][0]["text_verbatim"]
        owners = [parent["company"] for parent in result["facts"]["work_experiences"] if any(item["text"]==text for item in parent["content"])]
        assert owners == [item["parent_company"] for item in gold["repeated_text_occurrences"]]


@pytest.mark.parametrize("mutation", ["omit_body","change_number","wrong_parent"])
def test_semantic_comparator_negative_controls_fail(tmp_path,mutation):
    gold = GOLD["multi-experience.pdf"]
    from backend.profiles.model_import import ImportClassification, reconstruct
    preview = {"raw_text":"TEST ONLY 虚构比较器样本","source":{"kind":"pdf","sha256":"a"*64}}
    value = reconstruct(preview,ImportClassification.model_validate(structure_stub(gold)))
    facts = deepcopy(value["facts"])
    if mutation == "omit_body": facts["work_experiences"][1]["content"].pop(1)
    elif mutation == "change_number": facts["work_experiences"][1]["time"] = "2021.07 - 2093.12"
    else:
        item = facts["work_experiences"][0]["content"].pop(0)
        facts["work_experiences"][2]["content"].append(item)
    differences = compare_facts(facts,value["unclassified"],gold)
    (EVIDENCE/(mutation+"-negative.json")).write_text(json.dumps({"mutation":mutation,"expected":"FAIL","raw_differences":differences},ensure_ascii=False,indent=2),encoding="utf-8")
    assert differences


def test_fixed_sections_allow_lossless_adjacent_paragraph_combination_but_not_changed_symbol():
    gold = GOLD["graduate.md"]
    from backend.profiles.model_import import ImportClassification, reconstruct
    preview = {"raw_text":"TEST ONLY 虚构比较器样本","source":{"kind":"md","sha256":"a"*64}}
    value = reconstruct(preview,ImportClassification.model_validate(structure_stub(gold)))
    facts = deepcopy(value["facts"])
    facts["summary"] = [{**facts["summary"][0],"text":"\n".join(item["text"] for item in facts["summary"])}]
    assert compare_facts(facts,value["unclassified"],gold) == []
    facts["projects"][0]["content"][0]["text"] = facts["projects"][0]["content"][0]["text"].replace("、",",")
    assert compare_facts(facts,value["unclassified"],gold)

@pytest.mark.parametrize("valid", [False, True])
def test_actual_provider_transport_stub_preserves_only_message_content_and_consumes_attempt(tmp_path,valid):
    from backend.model_provider import DeepSeekJSONProvider
    from backend.profiles.schemas import CandidateFacts
    from tests.profiles.test_resume_model_import import sample, preview
    gold = GOLD["graduate.md"]
    content = canonical_json(structure_stub(gold)) if valid else '{"schema_version":"resume-import-v2","broken":'
    calls = []
    def transport(request,timeout):
        calls.append(1)
        return 200, json.dumps({"envelope_private":"DO_NOT_EXPOSE_ENVELOPE","choices":[{"finish_reason":"stop","message":{"content":content,"reasoning_content":"DO_NOT_EXPOSE_REASONING"}}]}).encode()
    provider = DeepSeekJSONProvider(lambda:"TEST_ONLY_TRANSPORT_PLACEHOLDER",transport)
    manager = ImportManager(tmp_path/"imports",PROJECT/"work/environment/poppler/poppler-26.09.0/Library/bin/pdftotext.exe",provider)
    raw = preview(manager,sample()); result = manager.classify_preview(raw["preview_id"],True)
    assert len(calls)==1 and result["raw_text"]==sample() and result["model_response"]==content
    encoded = canonical_json(result)
    assert "DO_NOT_EXPOSE_ENVELOPE" not in encoded and "DO_NOT_EXPOSE_REASONING" not in encoded and "TEST_ONLY_TRANSPORT_PLACEHOLDER" not in encoded
    assert result["classification"] == ("model-direct-v2" if valid else "model-invalid")
    if not valid:
        assert result["validation_error"]=="MODEL_BAD_JSON"
        with pytest.raises(ValueError,match="CLASSIFICATION_REQUIRED"):
            manager.reviewed_preview(raw["preview_id"],[],CandidateFacts(),review_confirmed=True)
    with pytest.raises(ValueError,match="ALREADY_ATTEMPTED"): manager.classify_preview(raw["preview_id"],True)
    assert len(calls)==1


def test_provider_bad_json_exception_exposes_safe_code_and_never_response_envelope(tmp_path):
    from backend.model_provider import DeepSeekJSONProvider, ModelProviderError
    def transport(request,timeout):
        return 200,b'{"choices":[{"finish_reason":"stop","message":{"content":"NOT JSON","reasoning_content":"PRIVATE"}}]}'
    with pytest.raises(ModelProviderError) as failure:
        DeepSeekJSONProvider(lambda:"PLACEHOLDER",transport).invoke("system","user")
    assert str(failure.value)=="MODEL_BAD_JSON" and failure.value.message_content=="NOT JSON" and failure.value.stop_batch is False
    def missing_content(request,timeout): return 200,b'{"choices":[{"finish_reason":"stop","message":{"reasoning_content":"PRIVATE"}}]}'
    with pytest.raises(ModelProviderError) as absent:
        DeepSeekJSONProvider(lambda:"PLACEHOLDER",missing_content).invoke("system","user")
    assert str(absent.value)=="MODEL_BAD_JSON" and absent.value.message_content is None


def same_title_group_case(section):
    """Small synthetic parent; two distinct groups deliberately share a title."""
    from backend.profiles.model_import import ImportClassification, reconstruct
    from backend.profiles.schemas import CandidateFacts
    entry = {"name":"TEST ONLY 虚构同名组经历","role":"审核","time_verbatim":"2026",
             "complete_points_verbatim":["TEST ONLY 第一组完整正文。","TEST ONLY 第二组完整正文。"],
             "logical_point_count":2,"groups":[
                 {"heading_verbatim":"职责","point_numbers":[1]},
                 {"heading_verbatim":"职责","point_numbers":[2]}]}
    gold = {key+"_verbatim":[] for key in ("basic_info","summary","education","certificates","skills")}
    gold.update(project_entries=[],work_entries=[],manual_review=[])
    gold["project_entries" if section=="projects" else "work_entries"] = [entry]
    preview = {"raw_text":"TEST ONLY 虚构同名组比较器样本","source":{"kind":"md","sha256":"b"*64}}
    result = reconstruct(preview,ImportClassification.model_validate(structure_stub(gold)))
    facts = CandidateFacts.model_validate(result["facts"]).model_dump(mode="json")
    return gold, facts


@pytest.mark.parametrize("section", ["projects","work_experiences"])
@pytest.mark.parametrize("mutation", ["correct","first_to_second","ungrouped"])
def test_same_title_group_occurrence_identity_accepts_correct_and_rejects_wrong_group(section,mutation):
    from backend.profiles.schemas import CandidateFacts
    gold, facts = same_title_group_case(section)
    parent = facts[section][0]
    original_ids = [group["id"] for group in parent["groups"]]
    assert original_ids[0] != original_ids[1]
    assert [group["title"] for group in parent["groups"]] == ["职责","职责"]
    if mutation == "first_to_second":
        parent["content"][0]["group_id"] = original_ids[1]
    elif mutation == "ungrouped":
        parent["content"][0].pop("group_id")
    # Even the wrong same-title attachment is schema-legal and source-ordered;
    # the semantic comparator, not schema validation, must identify the error.
    facts = CandidateFacts.model_validate(facts).model_dump(mode="json")
    differences = compare_facts(facts,[],gold)
    assert bool(differences) is (mutation != "correct")
    if differences:
        assert [item["path"] for item in differences] == [section+"[0].body_parent_group_occurrences"]
        assert differences[0]["expected"][0][1] == 0
        assert differences[0]["actual"][0][1] == (1 if mutation=="first_to_second" else None)
    (EVIDENCE/(section+"-same-title-group-"+mutation+".json")).write_text(json.dumps({
        "evidence_nature":"small synthetic comparator case; no model call",
        "mutation":mutation,"expected":"PASS" if mutation=="correct" else "FAIL",
        "schema_legal":True,"gold":gold,"facts":facts,"raw_differences":differences},ensure_ascii=False,indent=2),encoding="utf-8")


@pytest.mark.parametrize("section", ["projects","work_experiences"])
def test_same_title_group_invalid_reference_is_distinct_from_no_group(section):
    from pydantic import ValidationError
    from backend.profiles.schemas import CandidateFacts
    gold, facts = same_title_group_case(section)
    ungrouped = deepcopy(facts); ungrouped[section][0]["content"][0].pop("group_id")
    CandidateFacts.model_validate(ungrouped)
    no_group_difference = compare_facts(ungrouped,[],gold)
    invalid = deepcopy(facts)
    invalid[section][0]["content"][0]["group_id"] = ""
    with pytest.raises(ValidationError): CandidateFacts.model_validate(invalid)
    invalid_difference = compare_facts(invalid,[],gold)
    assert no_group_difference[0]["actual"][0][1] is None
    assert invalid_difference[0]["actual"][0][1] == "INVALID_GROUP"
    assert invalid_difference[0]["expected"][0][1] == 0
    (EVIDENCE/(section+"-same-title-group-invalid.json")).write_text(json.dumps({
        "evidence_nature":"synthetic diagnostic; invalid reference is rejected by schema",
        "expected":"FAIL","ungrouped_raw_differences":no_group_difference,
        "invalid_raw_differences":invalid_difference},ensure_ascii=False,indent=2),encoding="utf-8")
