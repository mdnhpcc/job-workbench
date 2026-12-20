from __future__ import annotations

import json
from copy import deepcopy

import pytest

from backend.materials.contract import ContractError, _validate_resume, validate_resume_only
from backend.materials.input_builder import build_resume_model_payload, resume_fact_entries
from backend.materials.materializer import materialize_resume
from backend.materials.page_fit import estimate_resume_page_bounds
from backend.materials.prompts import OUTPUT_SCHEMA_VERSION, build_resume_system_prompt


def _base_frozen() -> dict:
    src = {"kind": "manual", "locator": "test"}
    return {
        "schema_version": "job-resume-selection-input-v2",
        "resume_flow": "general-v1",
        "job": {"id": 1, "job_ref": "job-1", "title": "后端工程师", "company": "示例公司"},
        "jd": {"duties": ["负责后端开发"], "requirements": ["熟悉 Python"]},
        "preferences": {
            "target_directions": ["后端开发"],
            "target_core_work": "后端架构",
            "excluded_work": "",
        },
        "candidate_facts": {
            "basic_info": [{"id": "b1", "label": "姓名", "text": "测试", "source": src}],
            "summary": [],
            "education": [{"id": "e1", "text": "本科", "source": src}],
            "certificates": [],
            "skills": [
                {"id": "s1", "text": "Python 后端开发", "source": src},
                {"id": "s2", "text": "FastAPI 接口设计", "source": src},
                {"id": "s3", "text": "Redis 缓存优化", "source": src},
            ],
            "projects": [
                {
                    "id": "p1",
                    "name": "核心平台",
                    "role": "负责人",
                    "time": "2025-2026",
                    "source": src,
                    "content": [
                        {"id": "p1_stack", "text": "技术栈：Python / FastAPI", "source": src},
                        {"id": "p1_1", "text": "负责核心接口设计", "source": src},
                        {"id": "p1_2", "text": "实现异步队列处理", "source": src},
                        {"id": "p1_3", "text": "完成监控告警接入", "source": src},
                    ],
                },
                {
                    "id": "p2",
                    "name": "停用项目",
                    "role": "开发",
                    "time": "2024-2025",
                    "source": src,
                    "content": [
                        {"id": "p2_1", "text": "停用项目的要点内容", "source": src},
                    ],
                },
            ],
            "work_experiences": [
                {
                    "id": "w1",
                    "company": "星辰科技",
                    "position": "后端工程师",
                    "time": "2024-2026",
                    "source": src,
                    "groups": [
                        {"id": "g1", "title": "订单子系统", "title_kind": "content", "time": "2025-2026", "source": src},
                        {"id": "g2", "title": "停用子项目", "title_kind": "content", "time": "2024-2025", "source": src},
                    ],
                    "content": [
                        {"id": "w1_ov1", "text": "负责团队架构治理", "source": src},
                        {"id": "w1_ov2", "text": "推进工程规范落地", "source": src},
                        {"id": "w1_g1_1", "text": "重构订单状态机", "group_id": "g1", "source": src},
                        {"id": "w1_g1_2", "text": "优化下单查询耗时", "group_id": "g1", "source": src},
                        {"id": "w1_g2_1", "text": "停用子项目要点", "group_id": "g2", "source": src},
                    ],
                },
                {
                    "id": "w2",
                    "company": "停用公司",
                    "position": "实习生",
                    "time": "2023-2024",
                    "source": src,
                    "content": [
                        {"id": "w2_1", "text": "停用公司要点", "source": src},
                    ],
                },
            ],
        },
        "resume_selection": {
            "projects": [
                {
                    "id": "p1",
                    "fixed": True,
                    "fixed_content_ids": ["p1_1"],
                    "candidate_content_ids": ["p1_stack", "p1_2", "p1_3"],
                    "item_display_count": 3,
                },
                {
                    "id": "p2",
                    "enabled": False,
                    "fixed": True,
                    "fixed_content_ids": ["p2_1"],
                    "candidate_content_ids": [],
                    "item_display_count": 1,
                },
            ],
            "fixed_skill_ids": ["s1"],
            "candidate_skill_ids": ["s2", "s3"],
            "work_experiences": [
                {
                    "id": "w1",
                    "fixed": True,
                    "fixed_content_ids": ["w1_ov1"],
                    "candidate_content_ids": ["w1_ov2", "w1_g1_1", "w1_g1_2", "w1_g2_1"],
                    "item_display_count": 2,
                    "group_selections": [
                        {"id": "g1", "fixed": True, "item_display_count": 1},
                        {"id": "g2", "enabled": False, "fixed": True, "item_display_count": 1},
                    ],
                },
                {
                    "id": "w2",
                    "enabled": False,
                    "fixed": True,
                    "fixed_content_ids": ["w2_1"],
                    "candidate_content_ids": [],
                    "item_display_count": 1,
                },
            ],
            "project_display_count": 2,
            "project_item_display_count": 4,
            "skill_display_count": 3,
            "work_item_display_count": 3,
            "display_counts_confirmed": True,
            "target_pages": "1",
        },
        "limits": {
            "projects": 2,
            "project_items": 4,
            "skills": 3,
            "work_items": 3,
        },
        "template_project_tech_stack_ids": {"p1": ["p1_stack"], "p2": []},
    }


def test_disabled_entries_excluded_from_model_payload_page_fit_and_validation():
    frozen = _base_frozen()
    facts_block, short_to_uuid, uuid_to_short, _ = resume_fact_entries(frozen)

    # Disabled project p2, disabled company w2, and disabled subproject g2 must NOT appear
    assert [p["name"] for p in facts_block["projects"]] == ["核心平台"]
    assert [w["company"] for w in facts_block["work_experiences"]] == ["星辰科技"]
    assert [sp["title"] for sp in facts_block["work_experiences"][0]["subprojects"]] == ["订单子系统"]
    assert all(item.get("subproject") != "停用子项目" for item in facts_block["work_experiences"][0]["items"])

    # Page estimate must exclude disabled entries identically to removing them entirely
    bounds_with_disabled = estimate_resume_page_bounds(frozen)
    stripped = deepcopy(frozen)
    stripped["resume_selection"]["projects"] = [stripped["resume_selection"]["projects"][0]]
    stripped["resume_selection"]["work_experiences"] = [stripped["resume_selection"]["work_experiences"][0]]
    stripped["resume_selection"]["work_experiences"][0]["group_selections"] = [
        stripped["resume_selection"]["work_experiences"][0]["group_selections"][0]
    ]
    stripped["resume_selection"]["work_experiences"][0]["candidate_content_ids"] = ["w1_ov2", "w1_g1_1", "w1_g1_2"]
    assert bounds_with_disabled == estimate_resume_page_bounds(stripped)

    # Valid choice omitting disabled p2, w2, g2 passes validation & materializes cleanly
    _, id_maps = build_resume_model_payload(frozen)
    payload = {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "project_ids": [uuid_to_short["p1"]],
        "project_content_ids": {uuid_to_short["p1"]: [uuid_to_short["p1_stack"], uuid_to_short["p1_1"]]},
        "skill_ids": [uuid_to_short["s1"]],
        "work_content_ids": {uuid_to_short["w1"]: [uuid_to_short["w1_ov1"], uuid_to_short["w1_g1_1"]]},
    }
    choice, _ = validate_resume_only(json.dumps(payload, ensure_ascii=False), frozen, id_maps)
    content = materialize_resume(frozen, choice)
    assert [p["id"] for p in content["projects"]] == ["p1"]
    assert [w["id"] for w in content["work_experiences"]] == ["w1"]

    # Disabled project child p2_1 is not even registered in the model-visible id map
    assert "p2_1" not in uuid_to_short

    # Trying to select a disabled project MUST be rejected
    bad = deepcopy(payload)
    bad["project_ids"].append(uuid_to_short["p2"])
    bad["project_content_ids"][uuid_to_short["p2"]] = ["p2_1"]
    with pytest.raises(ContractError):
        validate_resume_only(json.dumps(bad, ensure_ascii=False), frozen, id_maps)


def test_non_binding_limits_omitted_and_binding_limits_kept():
    frozen = _base_frozen()
    # skills_cap=3 == len(skill_rows)=3 (non-binding), projects_cap=2 >= 1 (non-binding)
    # p1 limit=3 < 4 (binding!), w1 ov_limit=2 == 2 (non-binding!), g1 limit=1 < 2 (binding!)
    block, _, _, _ = resume_fact_entries(frozen)
    assert "limits" not in block
    assert block["projects"][0]["limit"] == 3
    assert "overview_limit" not in block["work_experiences"][0]
    assert block["work_experiences"][0]["subprojects"][0]["limit"] == 1

    # Tighten skills_cap=2 -> binding!
    frozen["limits"]["skills"] = 2
    block2, _, _, _ = resume_fact_entries(frozen)
    assert block2["limits"] == {"skills": 2}

    prompt = build_resume_system_prompt(relevance_work_order=False, inject_priority_tiers=False)
    assert "绝非必须凑满的目标" in prompt
    assert "非固定加分项目/子项目" in prompt


def test_trim_excess_to_limits_protects_fixed_stack_and_syncs_priority_tiers():
    frozen = _base_frozen()
    frozen["limits"]["skills"] = 2
    frozen["resume_selection"]["skill_display_count"] = 2
    _, id_maps = build_resume_model_payload(frozen)
    u2s = id_maps["uuid_to_short"]

    # Model returns 3 skills (cap 2), 4 project items (cap 3, includes tech stack p1_stack + fixed p1_1),
    # and 2 items in subproject g1 (cap 1). All non-fixed excess MUST be trimmed from the tail.
    raw = {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "project_ids": [u2s["p1"]],
        "project_content_ids": {
            u2s["p1"]: [u2s["p1_stack"], u2s["p1_1"], u2s["p1_2"], u2s["p1_3"]],
        },
        "skill_ids": [u2s["s1"], u2s["s2"], u2s["s3"]],
        "work_content_ids": {
            u2s["w1"]: [u2s["w1_ov1"], u2s["w1_ov2"], u2s["w1_g1_1"], u2s["w1_g1_2"]],
        },
        "priority_tiers": {
            "high": [u2s["s2"], u2s["p1_2"]],
            "medium": [u2s["w1_ov2"], u2s["w1_g1_1"]],
            "low": [u2s["s3"], u2s["p1_3"], u2s["w1_g1_2"]],
        },
    }
    choice, tiers = validate_resume_only(
        json.dumps(raw, ensure_ascii=False),
        frozen,
        id_maps,
        inject_priority_tiers=True,
    )
    assert choice.skill_ids == ["s1", "s2"]
    assert choice.project_content_ids["p1"] == ["p1_stack", "p1_1", "p1_2"]
    assert choice.work_content_ids["w1"] == ["w1_ov1", "w1_ov2", "w1_g1_1"]
    assert tiers == {
        "high": ["s2", "p1_2"],
        "medium": ["w1_ov2", "w1_g1_1"],
        "low": [],
    }
    _validate_resume(choice, frozen)

    # Trimming MUST still reject truly invalid unknown IDs in priority_tiers
    bad_tier = deepcopy(raw)
    bad_tier["priority_tiers"]["low"].append("S99")
    with pytest.raises(ContractError):
        validate_resume_only(json.dumps(bad_tier, ensure_ascii=False), frozen, id_maps, inject_priority_tiers=True)

    # Trimming MUST still reject missing fixed items
    missing_fixed = deepcopy(raw)
    missing_fixed["skill_ids"] = [u2s["s2"], u2s["s3"]]
    missing_fixed["priority_tiers"] = {
        "high": [u2s["s2"], u2s["p1_2"]],
        "medium": [u2s["w1_ov2"], u2s["w1_g1_1"]],
        "low": [u2s["s3"], u2s["p1_3"], u2s["w1_g1_2"]],
    }
    with pytest.raises(ContractError):
        validate_resume_only(json.dumps(missing_fixed, ensure_ascii=False), frozen, id_maps, inject_priority_tiers=True)

    # Trimming MUST still reject duplicates
    dup = deepcopy(raw)
    dup["skill_ids"].append(u2s["s2"])
    with pytest.raises(ContractError):
        validate_resume_only(json.dumps(dup, ensure_ascii=False), frozen, id_maps, inject_priority_tiers=True)

    # Trimming MUST still reject when fixed items alone exceed limit
    over_fixed = deepcopy(frozen)
    over_fixed["resume_selection"]["fixed_skill_ids"] = ["s1", "s2", "s3"]
    over_fixed["resume_selection"]["candidate_skill_ids"] = []
    over_fixed["limits"]["skills"] = 2
    with pytest.raises(ContractError):
        validate_resume_only(
            json.dumps(
                {
                    "schema_version": OUTPUT_SCHEMA_VERSION,
                    "project_ids": [u2s["p1"]],
                    "project_content_ids": {u2s["p1"]: [u2s["p1_stack"], u2s["p1_1"]]},
                    "skill_ids": [u2s["s1"], u2s["s2"], u2s["s3"]],
                    "work_content_ids": {u2s["w1"]: [u2s["w1_ov1"], u2s["w1_g1_1"]]},
                },
                ensure_ascii=False,
            ),
            over_fixed,
            id_maps,
        )


def test_disabled_fixed_project_missing_tech_stack_skips_snapshot_error(tmp_path):
    from backend.materials.repository import MaterialRepository
    from backend.profiles.repository import ProfileRepository
    from backend.profiles.schemas import CandidateFacts, ResumeSelection, candidate_selection_for_facts
    from tests.support.material_fixtures import stage5_database

    src = {"kind": "manual", "locator": "test"}
    path, jobs = stage5_database(tmp_path, 1)
    profiles = ProfileRepository(path)
    facts = CandidateFacts.model_validate({
        "basic_info": [{"id": "b1", "label": "姓名", "text": "测试", "source": src}],
        "education": [{"id": "e1", "text": "本科", "source": src}],
        "skills": [{"id": "s1", "text": "Python", "source": src}],
        "projects": [
            {
                "id": "p_dis",
                "name": "停用且缺技术栈",
                "role": "开发",
                "time": "2024-2025",
                "source": src,
                "content": [
                    {"id": "p_stack", "text": "技术栈：Python / FastAPI", "source": src},
                    {"id": "p_body", "text": "核心开发内容", "source": src},
                ],
            }
        ],
        "work_experiences": [],
    })
    sel = candidate_selection_for_facts(facts)
    sel.display_counts_confirmed = True
    sel.projects[0].enabled = False
    sel.projects[0].fixed = True
    # Intentionally omit p_stack from both fixed and candidate lists
    sel.projects[0].fixed_content_ids = ["p_body"]
    sel.projects[0].candidate_content_ids = []
    sel.projects[0].item_display_count = 1
    sel.project_display_count = 0
    profiles.publish_fact(facts, sel, {"kind": "manual"}, profiles.current_fact()["id"])

    repo = MaterialRepository(path)
    req = repo.create_request(jobs[0], None, "", mode="production")
    frozen = repo.validate_frozen(req)
    assert frozen["resume_selection"]["projects"][0]["enabled"] is False
    assert frozen["template_project_tech_stack_ids"]["p_dis"] == ["p_stack"]


@pytest.mark.parametrize("inject_tiers", [False, True])
def test_trim_excess_project_never_masks_invalid_content_and_still_trims_clean_excess(inject_tiers):
    frozen = _base_frozen()
    # Enable p2 as a non-fixed candidate project with limit projects=1 so p2 is excess.
    frozen["resume_selection"]["projects"][1]["enabled"] = True
    frozen["resume_selection"]["projects"][1]["fixed"] = False
    frozen["resume_selection"]["projects"][1]["fixed_content_ids"] = []
    frozen["resume_selection"]["projects"][1]["candidate_content_ids"] = ["p2_1"]
    frozen["resume_selection"]["project_display_count"] = 1
    frozen["limits"]["projects"] = 1

    _, id_maps = build_resume_model_payload(frozen)
    u2s = id_maps["uuid_to_short"]

    def _make_raw(p2_items: list[str] | None, *, include_p2_in_tiers: bool = True) -> dict:
        payload: dict = {
            "schema_version": OUTPUT_SCHEMA_VERSION,
            "project_ids": [u2s["p1"], u2s["p2"]],
            "project_content_ids": {
                u2s["p1"]: [u2s["p1_stack"], u2s["p1_1"]],
            },
            "skill_ids": [u2s["s1"]],
            "work_content_ids": {u2s["w1"]: [u2s["w1_ov1"], u2s["w1_g1_1"]]},
        }
        if p2_items is not None:
            payload["project_content_ids"][u2s["p2"]] = p2_items
        if inject_tiers:
            low = [u2s["w1_g1_1"]]
            if include_p2_in_tiers and p2_items:
                low.extend(p2_items)
            payload["priority_tiers"] = {"high": [], "medium": [], "low": low}
        return payload

    # Clean excess non-fixed project trims cleanly (and drops its priority_tiers entry when enabled).
    clean_raw = _make_raw([u2s["p2_1"]])
    trimmed, tiers = validate_resume_only(
        json.dumps(clean_raw, ensure_ascii=False),
        frozen,
        id_maps,
        inject_priority_tiers=inject_tiers,
    )
    assert trimmed.project_ids == ["p1"]
    assert set(trimmed.project_content_ids) == {"p1"}
    if inject_tiers:
        assert tiers == {"high": [], "medium": [], "low": ["w1_g1_1"]}
    else:
        assert tiers is None

    # (a) Hallucinated/unknown content ID in excess project MUST raise ContractError.
    with pytest.raises(ContractError):
        validate_resume_only(
            json.dumps(_make_raw(["P2-99"]), ensure_ascii=False),
            frozen,
            id_maps,
            inject_priority_tiers=inject_tiers,
        )

    # (b) Cross-parent duplicate content ID (P1-1 inside P2) MUST raise ContractError.
    with pytest.raises(ContractError):
        validate_resume_only(
            json.dumps(_make_raw([u2s["p1_1"]]), ensure_ascii=False),
            frozen,
            id_maps,
            inject_priority_tiers=inject_tiers,
        )

    # (c) Missing key in project_content_ids MUST raise ContractError.
    with pytest.raises(ContractError):
        validate_resume_only(
            json.dumps(_make_raw(None, include_p2_in_tiers=False), ensure_ascii=False),
            frozen,
            id_maps,
            inject_priority_tiers=inject_tiers,
        )


