"""Synthetic regression for model-only placement; no private resume fixtures."""
from copy import deepcopy

import pytest

from backend.materials.contract import ContractError, ResumeChoice, _validate_resume, validate_resume_only
from backend.materials.input_builder import build_resume_model_payload
from backend.materials.materializer import materialize_resume
from backend.materials.prompts import OUTPUT_SCHEMA_VERSION
from backend.materials.repository import MaterialIntegrityError
from backend.materials.service import MaterialService
from backend.profiles.schemas import canonical_json


def sample(stack=("tech-a",)):
    items = [{"id": identifier, "text": "TEST ONLY " + identifier} for identifier in (*stack, "body-a", "body-b")]
    frozen = {
        "resume_flow": "general-v1",
        "candidate_facts": {
            "skills": [{"id": "skill", "text": "TEST ONLY Python"}],
            "projects": [{"id": "project", "name": "TEST ONLY", "role": "TEST ONLY", "time": "", "content": items}],
            "work_experiences": [],
        },
        "resume_selection": {
            "projects": [{"id": "project", "fixed": True, "fixed_content_ids": [], "candidate_content_ids": [item["id"] for item in items]}],
            "fixed_skill_ids": [],
            "candidate_skill_ids": ["skill"],
            "work_experiences": [],
        },
        "limits": {"projects": 1, "project_items": len(items), "skills": 1, "work_items": 0},
        "template_project_tech_stack_ids": {"project": list(stack)},
    }
    _, id_maps = build_resume_model_payload(frozen)
    short_items = [id_maps["uuid_to_short"][item["id"]] for item in items]
    value = {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "project_ids": ["P1"],
        "project_content_ids": {"P1": short_items},
        "skill_ids": ["S1"],
        "work_content_ids": {},
    }
    return frozen, value, id_maps


@pytest.mark.parametrize("ids,expected", [
    (["tech-a", "body-b", "body-a"], ["tech-a", "body-b", "body-a"]),
    (["body-b", "tech-a", "body-a"], ["tech-a", "body-b", "body-a"]),
    (["body-b", "body-a", "tech-a"], ["tech-a", "body-b", "body-a"]),
])
def test_single_stack_positions_preserve_other_order_and_inputs(ids, expected):
    frozen, value, id_maps = sample()
    value["project_content_ids"]["P1"] = [id_maps["uuid_to_short"][i] for i in ids]
    original = deepcopy((frozen, value))
    choice, _ = validate_resume_only(canonical_json(value), frozen, id_maps)
    assert choice.project_content_ids["project"] == expected
    assert choice.skill_ids == ["skill"] and choice.project_ids == ["project"] and choice.work_content_ids == {}
    assert (frozen, value) == original


def test_multiple_stack_frozen_order_and_no_stack_project():
    frozen, value, id_maps = sample(("tech-a", "tech-b"))
    value["project_content_ids"]["P1"] = [id_maps["uuid_to_short"][i] for i in ["body-b", "tech-b", "body-a", "tech-a"]]
    choice, _ = validate_resume_only(canonical_json(value), frozen, id_maps)
    assert choice.project_content_ids["project"] == ["tech-a", "tech-b", "body-b", "body-a"]
    frozen, value, id_maps = sample(())
    value["project_content_ids"]["P1"].reverse()
    choice, _ = validate_resume_only(canonical_json(value), frozen, id_maps)
    assert [id_maps["uuid_to_short"][i] for i in choice.project_content_ids["project"]] == value["project_content_ids"]["P1"]


@pytest.mark.parametrize("kind", [
    "missing", "duplicate", "unknown", "cross_parent", "over_limit",
    "unselected_parent", "fixed_missing", "strict_type",
])
def test_normalization_does_not_hide_invalid_selection(kind):
    frozen, value, id_maps = sample()
    value["project_content_ids"]["P1"] = [id_maps["uuid_to_short"][i] for i in ("body-b", "tech-a", "body-a")]
    if kind == "missing":
        value["project_content_ids"]["P1"].remove(id_maps["uuid_to_short"]["tech-a"])
    if kind == "duplicate":
        value["project_content_ids"]["P1"].append(id_maps["uuid_to_short"]["tech-a"])
    if kind == "unknown":
        value["project_content_ids"]["P1"][-1] = "unknown"
    if kind == "cross_parent":
        frozen["candidate_facts"]["projects"].append({"id": "other", "content": [{"id": "foreign", "text": "TEST ONLY"}]})
        frozen["resume_selection"]["projects"][0]["candidate_content_ids"].append("foreign")
        value["project_content_ids"]["P1"][-1] = "P2-1"
    if kind == "over_limit":
        frozen["limits"]["project_items"] = 2
        before = deepcopy((frozen, value))
        trimmed, _ = validate_resume_only(canonical_json(value), frozen, id_maps)
        assert trimmed.project_content_ids["project"] == ["tech-a", "body-b"]
        assert (frozen, value) == before
        with pytest.raises(ContractError):
            _validate_resume(
                trimmed.model_copy(update={"project_content_ids": {"project": ["tech-a", "body-b", "body-a"]}}),
                frozen,
            )
        return
    if kind == "unselected_parent":
        frozen["resume_selection"]["projects"][0]["fixed"] = False
        value["project_ids"] = []
    if kind == "fixed_missing":
        frozen["resume_selection"]["projects"][0]["fixed_content_ids"] = ["body-a"]
        value["project_content_ids"]["P1"].remove(id_maps["uuid_to_short"]["body-a"])
    if kind == "strict_type":
        value["project_content_ids"]["P1"][-1] = 42
    before = deepcopy((frozen, value))
    with pytest.raises(ContractError):
        validate_resume_only(canonical_json(value), frozen, id_maps)
    assert (frozen, value) == before


def test_project_group_order_normalizes_model_output_while_manual_validator_stays_strict():
    frozen, value, id_maps = sample()
    parent = frozen["candidate_facts"]["projects"][0]
    parent["groups"] = [{"id": "first"}, {"id": "second"}]
    parent["content"][1]["group_id"] = "first"
    parent["content"][2]["group_id"] = "second"
    value["project_content_ids"]["P1"] = [id_maps["uuid_to_short"][i] for i in ("body-b", "tech-a", "body-a")]
    choice, _ = validate_resume_only(canonical_json(value), frozen, id_maps)
    assert choice.project_content_ids["project"] == ["tech-a", "body-a", "body-b"]
    with pytest.raises(ContractError, match="CONTENT_GROUP_ORDER_INVALID"):
        _validate_resume(
            ResumeChoice(
                project_ids=["project"],
                project_content_ids={"project": ["tech-a", "body-b", "body-a"]},
                skill_ids=["skill"],
                work_content_ids={},
            ),
            frozen,
        )


def test_manual_validator_and_actual_source_order_entry_remain_strict():
    frozen, value, _ = sample()
    valid = ResumeChoice(
        project_ids=["project"],
        project_content_ids={"project": ["tech-a", "body-a", "body-b"]},
        skill_ids=["skill"],
        work_content_ids={},
    )
    content = materialize_resume(frozen, valid)
    order = valid.model_dump()
    order["project_content_ids"]["project"].reverse()
    with pytest.raises(ContractError, match="TECH_STACK_POSITION_INVALID"):
        _validate_resume(ResumeChoice.model_validate(order), frozen)

    class Repository:
        def resume(self, _):
            return {"request_id": "request", "content": content}

        def request(self, _):
            return {"frozen_input": frozen}

        def validate_frozen(self, _, *, require_current_job: bool = True):
            return frozen

    service = MaterialService(Repository(), None, None)
    with pytest.raises(MaterialIntegrityError, match="TECH_STACK_POSITION_INVALID"):
        service.source_order("resume", "resume", order)
