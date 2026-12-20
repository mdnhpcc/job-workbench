from __future__ import annotations

import json

import pytest

from backend.profiles.schemas import (
    CandidateFacts,
    GroupSelection,
    ParentSelection,
    ProjectFact,
    ResumeSelection,
    SelectionReferenceError,
    SourceRef,
    TextFact,
    WorkFact,
    WorkGroup,
    active_resume_selection,
    canonical_json,
    selection_after_fact_edit,
    validate_selection_references,
)

SRC = SourceRef(kind="manual", locator="manual-editor")


def _sample_facts() -> CandidateFacts:
    return CandidateFacts(
        projects=[
            ProjectFact(
                id="p1",
                name="项目A",
                source=SRC,
                content=[
                    TextFact(id="p1_1", text="要点1", source=SRC),
                    TextFact(id="p1_2", text="要点2", source=SRC),
                ],
            ),
            ProjectFact(
                id="p2",
                name="项目B",
                source=SRC,
                content=[TextFact(id="p2_1", text="要点B1", source=SRC)],
            ),
        ],
        work_experiences=[
            WorkFact(
                id="w1",
                company="星辰科技",
                position="后端",
                time="2024-2026",
                source=SRC,
                groups=[
                    WorkGroup(id="g1", title="子项目一", title_kind="content", source=SRC),
                    WorkGroup(id="g2", title="子项目二", title_kind="content", source=SRC),
                ],
                content=[
                    TextFact(id="w1_ov", text="概览", source=SRC),
                    TextFact(id="w1_g1_1", text="G1要点1", group_id="g1", source=SRC),
                    TextFact(id="w1_g2_1", text="G2要点1", group_id="g2", source=SRC),
                ],
            ),
        ],
    )


def test_enabled_true_excluded_from_canonical_json_for_backward_compat():
    sel_default = ResumeSelection(
        projects=[ParentSelection(id="p1", fixed=True, fixed_content_ids=["p1_1"], item_display_count=1)],
        project_display_count=1,
        project_item_display_count=1,
    )
    sel_explicit_true = ResumeSelection(
        projects=[ParentSelection(id="p1", enabled=True, fixed=True, fixed_content_ids=["p1_1"], item_display_count=1)],
        work_experiences=[
            ParentSelection(
                id="w1",
                enabled=True,
                group_selections=[GroupSelection(id="g1", enabled=True, fixed=False, item_display_count=1)],
            )
        ],
        project_display_count=1,
        project_item_display_count=1,
    )
    dumped = json.loads(canonical_json(sel_default))
    assert "enabled" not in dumped["projects"][0]
    dumped_true = json.loads(canonical_json(sel_explicit_true))
    assert "enabled" not in dumped_true["projects"][0]
    assert "enabled" not in dumped_true["work_experiences"][0]
    assert "enabled" not in dumped_true["work_experiences"][0]["group_selections"][0]

    # enabled=False round-trips faithfully
    sel_disabled = ResumeSelection(
        projects=[ParentSelection(id="p1", enabled=False, fixed=True, fixed_content_ids=["p1_1"], item_display_count=1)],
        work_experiences=[
            ParentSelection(
                id="w1",
                enabled=True,
                fixed=True,
                fixed_content_ids=["w1_ov", "w1_g1_1"],
                item_display_count=1,
                group_selections=[GroupSelection(id="g1", enabled=False, fixed=True, item_display_count=0)],
            )
        ],
        project_display_count=0,
        project_item_display_count=0,
    )
    reloaded = ResumeSelection.model_validate_json(canonical_json(sel_disabled))
    assert reloaded.projects[0].enabled is False
    assert reloaded.projects[0].fixed is True
    assert reloaded.projects[0].fixed_content_ids == ["p1_1"]
    assert reloaded.work_experiences[0].group_selections[0].enabled is False


def test_disabled_items_skip_fixed_count_enforcement_but_still_validate_references():
    facts = _sample_facts()
    # p1 and p2 are both fixed, project_display_count=1 -> valid only because p2 is disabled
    sel = ResumeSelection(
        projects=[
            ParentSelection(id="p1", fixed=True, fixed_content_ids=["p1_1"], item_display_count=1),
            ParentSelection(id="p2", enabled=False, fixed=True, fixed_content_ids=["p2_1"], item_display_count=0),
        ],
        work_experiences=[
            ParentSelection(
                id="w1",
                enabled=True,
                fixed=True,
                fixed_content_ids=["w1_ov", "w1_g1_1"],
                candidate_content_ids=["w1_g2_1"],
                item_display_count=1,
                group_selections=[
                    GroupSelection(id="g1", enabled=False, fixed=True, item_display_count=0),
                    GroupSelection(id="g2", enabled=True, fixed=False, item_display_count=1),
                ],
            )
        ],
        project_display_count=1,
        project_item_display_count=1,
        work_item_display_count=1,
    )
    validate_selection_references(facts, sel)

    # Disabled parent with stale/missing ID MUST still fail reference validation
    bad_sel = sel.model_copy(deep=True)
    bad_sel.projects[1].id = "deleted-project"
    with pytest.raises(SelectionReferenceError):
        validate_selection_references(facts, bad_sel)

    # Disabled subproject with stale group ID MUST still fail reference validation
    bad_group = sel.model_copy(deep=True)
    bad_group.work_experiences[0].group_selections[0].id = "missing-group"
    with pytest.raises(SelectionReferenceError):
        validate_selection_references(facts, bad_group)

    # active_resume_selection strips disabled project and disabled subproject + its content IDs
    active = active_resume_selection(sel.model_dump(mode="json"), facts.model_dump(mode="json"))
    assert [p["id"] for p in active["projects"]] == ["p1"]
    assert [g["id"] for g in active["work_experiences"][0]["group_selections"]] == ["g2"]
    assert active["work_experiences"][0]["fixed_content_ids"] == ["w1_ov"]
    assert active["work_experiences"][0]["candidate_content_ids"] == ["w1_g2_1"]


def test_selection_after_fact_edit_preserves_enabled_false():
    facts = _sample_facts()
    sel = ResumeSelection(
        projects=[
            ParentSelection(id="p1", enabled=False, fixed=True, fixed_content_ids=["p1_1"], item_display_count=1),
            ParentSelection(id="p2", fixed=False, candidate_content_ids=["p2_1"], item_display_count=1),
        ],
        work_experiences=[
            ParentSelection(
                id="w1",
                enabled=False,
                fixed=True,
                fixed_content_ids=["w1_ov", "w1_g1_1"],
                candidate_content_ids=["w1_g2_1"],
                item_display_count=1,
                group_selections=[
                    GroupSelection(id="g1", enabled=False, fixed=True, item_display_count=1),
                    GroupSelection(id="g2", enabled=True, fixed=False, item_display_count=1),
                ],
            )
        ],
        project_display_count=1,
        project_item_display_count=1,
        work_item_display_count=1,
    )
    edited = facts.model_copy(deep=True)
    edited.projects[0].content.append(TextFact(id="p1_3", text="新增要点", source=SRC))
    reconciled = selection_after_fact_edit(facts, edited, sel)
    assert reconciled.projects[0].enabled is False
    assert reconciled.projects[0].fixed is True
    assert reconciled.work_experiences[0].enabled is False
    assert reconciled.work_experiences[0].group_selections[0].enabled is False
    assert reconciled.work_experiences[0].group_selections[1].enabled is True
