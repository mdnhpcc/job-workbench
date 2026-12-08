"""Fictional fixtures for work-only title semantics; no provider or real facts."""
from copy import deepcopy
import base64
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path

import pytest

from backend.materials.contract import ContractError, ResumeChoice, _validate_resume
from backend.materials.input_builder import model_visible_input
from backend.materials.materializer import assert_verbatim, materialize_resume
from backend.materials.presentation import markup
from backend.materials.input_builder import build_resume_model_payload, build_resume_user_message
from backend.materials.repository import MaterialRepository
from backend.profiles.imports import ImportManager
from backend.profiles.model_import import ImportClassification, SYSTEM_PROMPT, classify, reconstruct
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import CandidateFacts, candidate_selection_for_facts, canonical_json, payload_hash
from backend.profiles.service import ProfileService
from tests.support.material_fixtures import stage5_database


def response():
    return {"schema_version": "resume-import-v2", "basic_info": [], "summary": ["TEST ONLY 虚构总结"],
            "education": [], "certificates": [], "skills": ["TEST ONLY 虚构技能"], "unclassified": [],
            "projects": [{"name": "TEST ONLY 项目", "role": "", "time": "2023", "content": ["技术栈：TEST ONLY"],
                          "groups": [{"title": "TEST ONLY 项目结构标签", "items": ["TEST ONLY 项目正文"]}]}],
            "work_experiences": [
                {"company": "TEST ONLY 公司甲", "position": "TEST ONLY 职位甲", "time": "2025", "content": ["TEST ONLY 无组正文"],
                 "groups": [{"title": "TEST ONLY 职责结构标签", "title_kind": "structural", "items": ["TEST ONLY 结构下正文"]},
                            {"title": "TEST ONLY 业务甲", "title_kind": "content", "items": ["TEST ONLY 甲一", "TEST ONLY 甲二"]},
                            {"title": "TEST ONLY 业务乙", "title_kind": "content", "items": ["TEST ONLY 乙一"]}]},
                {"company": "TEST ONLY 公司乙", "position": "TEST ONLY 职位乙", "time": "2024", "content": [],
                 "groups": [{"title": '<script>alert("TEST ONLY")</script> & 业务', "title_kind": "content", "items": ["TEST ONLY 恶意标题下正文一", "TEST ONLY 恶意标题下正文二"]},
                            {"title": "TEST ONLY 未选组", "title_kind": "content", "items": ["TEST ONLY 未选正文"]},
                            {"title": "TEST ONLY 旧未确认标题", "items": ["TEST ONLY 旧未确认正文"]}]}]}


def preview():
    return {"raw_text": "TEST ONLY 全部虚构", "source": {"kind": "md", "sha256": "a" * 64}}


class Visible(HTMLParser):
    def __init__(self):
        super().__init__(); self.parts = []
    def handle_data(self, value):
        self.parts.append(value)


def visible(html):
    parser = Visible(); parser.feed(html); return "".join(parser.parts)


def test_work_title_normal_extraction_review_save_freeze_materialize(tmp_path):
    """Use actual public import/service/repository methods, not injected fields."""
    data = response(); calls = []
    class Stub:
        def invoke(self, system, user):
            calls.append((system, json.loads(user))); return canonical_json(data)
    root = Path(__file__).resolve().parents[2]
    path, jobs = stage5_database(tmp_path, 1)
    profiles = ProfileRepository(path)
    manager = ImportManager(tmp_path / "imports", root / "work/environment/poppler/poppler-26.09.0/Library/bin/pdftotext.exe", Stub())
    raw = ("# TEST ONLY 虚构\n" + canonical_json(data)).encode()
    intent = manager.create_intent("test-only.md", len(raw))
    draft = manager.create_preview(intent["intent_token"], "test-only.md", base64.b64encode(raw).decode(), "model")
    with pytest.raises(ValueError): manager.classify_preview(draft["preview_id"], False)
    assert not calls
    draft = manager.classify_preview(draft["preview_id"], True)
    assert len(calls) == 1 and calls[0][0] == SYSTEM_PROMPT
    assert calls[0][1] == {"schema_version": "resume-import-source-v2", "text": raw.decode()}
    assert draft["classification"] == "model-direct-v2" and draft["validation_error"] is None
    facts = CandidateFacts.model_validate(draft["facts"])
    # A missing type is explicitly pending, not automatically marked structural.
    assert any("标题类型未确认" in value for value in draft["warnings"])
    assert facts.work_experiences[1].groups[-1].title_kind is None
    # Human confirms this fictional previously unset group through the same editable payload.
    facts.work_experiences[1].groups[-1].title_kind = "structural"
    service = ProfileService(profiles, manager); previous = profiles.current_fact()
    with pytest.raises(ValueError, match="REVIEW_CONFIRMATION_REQUIRED"):
        service.save_fact(facts, previous["id"], None, draft["preview_id"])
    assert profiles.current_fact() == previous
    saved = service.save_fact(facts, previous["id"], None, draft["preview_id"], review_confirmed=True)
    assert saved["facts"]["payload"] == facts.model_dump(mode="json")
    selected = candidate_selection_for_facts(facts)
    selected.project_display_count = 1; selected.project_item_display_count = 6
    selected.work_item_display_count = 5; selected.skill_display_count = 7; selected.display_counts_confirmed = True
    selected.work_experiences[1].fixed = True
    service.save_selection(selected, saved["facts"]["id"], saved["selection"]["id"])
    repo = MaterialRepository(path); row = repo.create_request(jobs[0], None, "TEST ONLY", mode="production")
    frozen = repo.validate_frozen(row)
    assert frozen["candidate_facts"] == saved["facts"]["payload"]
    assert model_visible_input(frozen)["candidate_facts"]["work_experiences"] == frozen["candidate_facts"]["work_experiences"]
    first, second = facts.work_experiences; project = facts.projects[0]
    choice = ResumeChoice(project_ids=[project.id], project_content_ids={project.id: [x.id for x in project.content]},
                          skill_ids=[facts.skills[0].id], work_content_ids={first.id: [x.id for x in first.content], second.id: [x.id for x in second.content[:2]]})
    _validate_resume(choice, frozen)
    result = materialize_resume(frozen, choice); assert_verbatim(result, frozen)
    html = markup(result); text = visible(html)
    assert html.count('class="work-project"') == 3
    assert html.count("<li ") == 10  # summary + skill + project body + five work + two work
    assert "TEST ONLY 职责结构标签" not in html and "TEST ONLY 项目结构标签" not in html
    assert "TEST ONLY 未选组" not in html and "TEST ONLY 未选正文" not in html
    assert "TEST ONLY 旧未确认标题" not in html
    assert '<script>' not in html and '&lt;script&gt;alert(&quot;TEST ONLY&quot;)&lt;/script&gt; &amp; 业务' in html
    for work in (first, second):
        rendered = next(x for x in result["work_experiences"] if x["id"] == work.id)
        assert rendered["groups"] == [{k: v for k, v in group.model_dump(mode="json").items() if k != "source"} for group in work.groups]
        for item in rendered["content"]:
            assert item == {k: v for k, v in next(x for x in work.content if x.id == item["id"]).model_dump(mode="json").items() if k != "source"}
    for title, body in (("TEST ONLY 业务甲", "TEST ONLY 甲一"), ("TEST ONLY 业务乙", "TEST ONLY 乙一")):
        assert text.count(title) == 1 and text.index(title) < text.index(body) < text.index(second.company)
    assert text.index(second.company) < text.index(second.groups[0].title) < text.index(second.content[0].text)
    assert text.count("技术栈：") == 1
    # First selected item can be the second original item; no empty/duplicated heading.
    partial = choice.model_copy(deep=True); partial.work_content_ids[first.id] = [first.content[3].id]
    _validate_resume(partial, frozen)
    partial_html = markup(materialize_resume(frozen, partial))
    assert partial_html.count("TEST ONLY 业务甲") == 1 and "TEST ONLY 甲一" not in partial_html
    # A fixed work head with zero body has no content/group title.
    zero = choice.model_copy(deep=True); zero.work_content_ids = {second.id: []}
    _validate_resume(zero, frozen)
    zero_html = markup(materialize_resume(frozen, zero))
    assert second.company in zero_html and 'class="work-project"' not in zero_html
    # Existing order, parent ownership and counts are still enforced.
    for mutation, code in (("cross-parent", "WORK_CONTENT_INVALID"), ("cross-group", "CONTENT_GROUP_ORDER_INVALID"), ("over-count", "WORK_CONTENT_INVALID")):
        bad = choice.model_copy(deep=True); limits = deepcopy(frozen)
        if mutation == "cross-parent": bad.work_content_ids[first.id] = [second.content[0].id]
        elif mutation == "cross-group": bad.work_content_ids[first.id] = list(reversed(bad.work_content_ids[first.id]))
        else:
            limits["limits"]["work_items"] = 4
            for w_sel in limits["resume_selection"]["work_experiences"]:
                w_sel["item_display_count"] = None
                for g_sel in w_sel.get("group_selections", []):
                    g_sel["item_display_count"] = None
        with pytest.raises(ContractError, match=code): _validate_resume(bad, limits)
    changed = deepcopy(result); changed["work_experiences"][0]["groups"][1]["title_kind"] = "structural"
    with pytest.raises(ValueError, match="VERBATIM"): assert_verbatim(changed, frozen)
    # Ordinary saved-master edits can change the type without changing old frozen input.
    edited = facts.model_copy(deep=True); edited.work_experiences[0].groups[1].title_kind = "structural"
    updated = service.save_fact(edited, saved["facts"]["id"], selected, None)
    assert updated["facts"]["payload"]["work_experiences"][0]["groups"][1]["title_kind"] == "structural"
    assert profiles.history("facts", saved["facts"]["id"])["payload"] == saved["facts"]["payload"]
    assert repo.validate_frozen(row) == frozen
    payload, _ = build_resume_model_payload(frozen)
    instruction = build_resume_user_message(payload)
    assert "TEST ONLY 业务甲" in instruction and '"subprojects"' in instruction


def test_work_title_legacy_hash_and_unconfirmed_display_are_unchanged():
    old = {"basic_info": [], "education": [], "certificates": [], "projects": [], "skills": [],
           "work_experiences": [{"id": "w", "company": "TEST ONLY", "position": "", "time": "", "source": {"kind": "manual", "locator": "test-only"},
                                 "content": [{"id": "b", "text": "TEST ONLY body", "source": {"kind": "manual", "locator": "test-only"}, "group_id": "g"}],
                                 "groups": [{"id": "g", "title": "TEST ONLY legacy", "source": {"kind": "manual", "locator": "test-only"}}]}]}
    facts = CandidateFacts.model_validate(old)
    assert facts.model_dump(mode="json") == old
    assert facts.model_dump_json() and 'title_kind' not in canonical_json(facts)
    assert payload_hash(facts) == hashlib.sha256(canonical_json(old).encode()).hexdigest()
    value = deepcopy(old); value["visual_template"] = "visual-master-v2"
    assert "TEST ONLY legacy" not in markup(value) and "TEST ONLY body" in markup(value)
    facts.work_experiences[0].groups[0].title_kind = None
    assert facts.model_dump(mode="json") == old


@pytest.mark.parametrize("kind", ["unknown", "CONTENT", "", 1, True, ["content"]])
@pytest.mark.parametrize("stage", ["import", "facts"])
def test_work_title_rejects_illegal_kind(kind, stage):
    value = response(); value["work_experiences"][0]["groups"][0]["title_kind"] = kind
    if stage == "import":
        with pytest.raises(ValueError): ImportClassification.model_validate(value)
    else:
        facts = reconstruct(preview(), ImportClassification.model_validate(response()))["facts"]
        facts["work_experiences"][0]["groups"][0]["title_kind"] = kind
        with pytest.raises(ValueError): CandidateFacts.model_validate(facts)


def test_work_title_missing_extraction_type_warns_and_never_infers_from_title():
    value = response()
    for work in value["work_experiences"]:
        for group in work["groups"]: group.pop("title_kind", None)
    rebuilt = reconstruct(preview(), ImportClassification.model_validate(value))
    assert rebuilt["validation_error"] is None
    assert any("标题类型未确认" in warning for warning in rebuilt["warnings"])
    assert all("title_kind" not in group for work in rebuilt["facts"]["work_experiences"] for group in work["groups"])
    facts = rebuilt["facts"]; assert 'class="work-project"' not in markup(facts)
    assert "title_kind" in SYSTEM_PROMPT and "不能确定工作标题类型时省略" in SYSTEM_PROMPT
    assert "structural" in SYSTEM_PROMPT and "content" in SYSTEM_PROMPT


def test_work_title_project_type_and_cross_parent_group_rejected():
    data = response(); data["projects"][0]["groups"][0]["title_kind"] = "content"
    with pytest.raises(ValueError): ImportClassification.model_validate(data)
    facts = reconstruct(preview(), ImportClassification.model_validate(response()))["facts"]
    invalid = deepcopy(facts); invalid["projects"][0]["groups"][0]["title_kind"] = "content"
    with pytest.raises(ValueError): CandidateFacts.model_validate(invalid)
    invalid = deepcopy(facts); invalid["work_experiences"][0]["content"][0]["group_id"] = invalid["work_experiences"][1]["groups"][0]["id"]
    with pytest.raises(ValueError, match="belong to its experience"): CandidateFacts.model_validate(invalid)


def test_work_title_invalid_model_type_is_review_error_without_retry():
    calls = []
    class Stub:
        def invoke(self, system, user):
            calls.append(1); data = response(); data["work_experiences"][0]["groups"][0]["title_kind"] = "guess"
            return canonical_json(data)
    value = classify(preview(), Stub())
    assert calls == [1] and value["classification"] == "model-invalid"
    assert value["validation_error"] == "IMPORT_MODEL_INVALID" and "model_response" in value
