"""Group semantics on the existing four-key choice and local version services."""
from copy import deepcopy
import json

import pytest

from backend.materials.contract import ContractError, validate_resume_only
from backend.materials.generator import FixtureMaterialAdapter, MaterialInvocation
from backend.materials.input_builder import build_resume_model_payload, build_resume_user_message
from backend.materials.materializer import assert_verbatim, content_choice, materialize_resume
from backend.materials.prompts import build_resume_system_prompt_for_payload, resume_prompt_flags
from backend.materials.renderer import build_resume_markup
from backend.materials.repository import MaterialIntegrityError, MaterialRepository
from backend.materials.service import MaterialService
from backend.profiles.imports import ImportManager
from backend.profiles.model_import import FixtureImportAdapter
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import CandidateFacts, candidate_selection_for_facts, canonical_json
from tests.support.material_fixtures import stage5_database
from tests.profiles.test_resume_model_import import preview, POPPLER


def grouped(tmp_path):
    path, jobs = stage5_database(tmp_path, 1)
    profiles = ProfileRepository(path)
    manager = ImportManager(tmp_path / "imports", POPPLER / "pdftotext.exe", FixtureImportAdapter())
    value = preview(manager)
    facts = CandidateFacts.model_validate(manager.classify_preview(value["preview_id"], True)["facts"])
    selected = candidate_selection_for_facts(facts)
    selected = selected.model_copy(update={
        "project_display_count": 2,
        "project_item_display_count": 4,
        "skill_display_count": 2,
        "work_item_display_count": 2,
        "display_counts_confirmed": True,
    })
    selected.projects[0].fixed = True
    selected.work_experiences[0].fixed = True
    profiles.publish_fact(facts, selected, {}, profiles.current_fact()["id"])
    repo = MaterialRepository(path)
    row = repo.create_request(jobs[0], None, "")
    frozen = row["frozen_input"]
    payload, id_maps = build_resume_model_payload(frozen)
    sys_prompt = build_resume_system_prompt_for_payload(payload)
    usr_msg = build_resume_user_message(payload)
    raw = FixtureMaterialAdapter().generate(
        MaterialInvocation(sys_prompt, usr_msg, payload, flags=resume_prompt_flags(payload), stage="material")
    )
    return repo, row, json.loads(raw), id_maps


def test_groups_share_existing_limit_and_render_original_headings_once(tmp_path):
    repo, row, value, id_maps = grouped(tmp_path)
    frozen = repo.validate_frozen(row)
    choice, _ = validate_resume_only(canonical_json(value), frozen, id_maps)
    parent = frozen["candidate_facts"]["projects"][0]
    assert set(value) == {"schema_version", "project_ids", "project_content_ids", "skill_ids", "work_content_ids"}
    assert len(choice.project_content_ids[parent["id"]]) == 4  # stack+2 responsibilities+1 achievement
    content = materialize_resume(frozen, choice)
    assert_verbatim(content, frozen)
    html = build_resume_markup(content)
    assert 'class="tech-stack"' in html
    assert "TEST ONLY 无分组描述原文。" in html
    altered = deepcopy(content)
    altered["projects"][0]["groups"][0]["title"] = "改写标题"
    with pytest.raises(ValueError, match="VERBATIM"):
        assert_verbatim(altered, frozen)
    frozen["limits"]["project_items"] = 3
    frozen["resume_selection"]["projects"][0]["item_display_count"] = 3
    trimmed, _ = validate_resume_only(canonical_json(value), frozen, id_maps)
    assert len(trimmed.project_content_ids[parent["id"]]) == 3
    from backend.materials.contract import _validate_resume
    with pytest.raises(ContractError):
        _validate_resume(choice, frozen)


@pytest.mark.parametrize("section", ["project_content_ids", "work_content_ids"])
def test_model_cross_group_reordering_normalized_and_relevance_or_manual_rejected(tmp_path, section):
    from backend.materials.contract import _validate_resume

    _, row, value, id_maps = grouped(tmp_path)
    frozen = row["frozen_input"]
    if section == "project_content_ids":
        parent = next(
            p for p in frozen["candidate_facts"]["projects"]
            if len(p.get("groups", [])) >= 2 and id_maps["uuid_to_short"][p["id"]] in value[section]
        )
        ps = id_maps["uuid_to_short"][parent["id"]]
        ids = value[section][ps]
        membership = {id_maps["uuid_to_short"][item["id"]]: item.get("group_id") for item in parent["content"]}
        assert len(ids) >= 4 and membership[ids[1]] == membership[ids[2]] and membership[ids[2]] != membership[ids[3]]
        ids[1:3] = reversed(ids[1:3])
        baseline, _ = validate_resume_only(canonical_json(value), frozen, id_maps)
        assert baseline.project_content_ids[parent["id"]][1:3] == [id_maps["short_to_uuid"][x] for x in ids[1:3]]
        ids[2], ids[3] = ids[3], ids[2]
        normalized, _ = validate_resume_only(canonical_json(value), frozen, id_maps)
        assert normalized.project_content_ids[parent["id"]] == baseline.project_content_ids[parent["id"]]
        bad_choice = normalized.model_copy(deep=True)
        bad_choice.project_content_ids[parent["id"]][2], bad_choice.project_content_ids[parent["id"]][3] = (
            bad_choice.project_content_ids[parent["id"]][3],
            bad_choice.project_content_ids[parent["id"]][2],
        )
        with pytest.raises(ContractError, match="CONTENT_GROUP_ORDER_INVALID"):
            _validate_resume(bad_choice, frozen)
    else:
        ids = next(iter(value[section].values()))
        baseline, _ = validate_resume_only(canonical_json(value), frozen, id_maps)
        ids.reverse()
        normalized, _ = validate_resume_only(canonical_json(value), frozen, id_maps)
        wid = next(iter(normalized.work_content_ids))
        assert len(normalized.work_content_ids[wid]) == len(baseline.work_content_ids[wid])
        rel_frozen = deepcopy(frozen)
        rel_frozen["resume_selection"]["work_subproject_order_mode"] = "relevance"
        with pytest.raises(ContractError):
            validate_resume_only(canonical_json(value), rel_frozen, id_maps)


def test_manual_reorder_uses_same_gates_and_creates_new_version_without_model(tmp_path, monkeypatch):
    repo, row, value, _ = grouped(tmp_path)

    class Adapter:
        calls = 0

        def generate(self, request):
            if request.stage == "greeting":
                return canonical_json({"schema_version": "job-greeting-v2", "text": "您好，有Python与项目实战经验，期望沟通。", "evidence_ids": ["S1"]})
            self.calls += 1
            return canonical_json(value)

    class MemoryRenderer:
        def render(self, *args):
            return {"pages": []}

    adapter = Adapter()
    service = MaterialService(repo, MemoryRenderer(), adapter)
    service._execute(repo.claim_next())
    old = repo.request(row["id"])["resume_versions"][0]
    monkeypatch.setattr(service, "start", lambda: None)
    order = content_choice(old["content"]).model_dump()
    project = order["project_ids"][0]
    bad = deepcopy(order)
    bad["project_content_ids"][project][2:] = reversed(bad["project_content_ids"][project][2:])
    with pytest.raises(MaterialIntegrityError, match="GROUP_ORDER"):
        service.source_order(old["id"], old["id"], bad)
    order["project_content_ids"][project][1:3] = reversed(order["project_content_ids"][project][1:3])
    new = service.source_order(old["id"], old["id"], order)
    service._execute(repo.claim_next())
    assert repo.request(new["id"])["status"] == "completed" and adapter.calls == 1
    assert repo.resume(old["id"])["content"] == old["content"]


def test_old_schema_roundtrip_and_fixed_work_zero_body_preserved(tmp_path):
    from tests.support.review_fixtures import facts
    old = facts().model_dump(mode="json")
    assert "group_id" not in old["projects"][0]["content"][0] and "groups" not in old["projects"][0]
    assert CandidateFacts.model_validate(old).model_dump(mode="json") == old
    _, row, value, id_maps = grouped(tmp_path)
    frozen = row["frozen_input"]
    frozen["limits"]["work_items"] = 0
    fixed = frozen["resume_selection"]["work_experiences"][0]["id"]
    ws = id_maps["uuid_to_short"][fixed]
    value["work_content_ids"] = {ws: []}
    choice, _ = validate_resume_only(canonical_json(value), frozen, id_maps)
    content = materialize_resume(frozen, choice)
    work = content["work_experiences"][0]
    assert work["id"] == fixed and not work["content"] and work["company"]
    assert work["company"] in build_resume_markup(content)
