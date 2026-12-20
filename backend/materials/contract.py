from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.materials.project_order import chronological_work_group_order
from backend.materials.prompts import GREETING_OUTPUT_SCHEMA_VERSION, OUTPUT_SCHEMA_VERSION
from backend.profiles.schemas import active_resume_selection


class ContractError(ValueError):
    def __init__(
        self,
        codes: list[str],
        valid_parts: dict[str, Any] | None = None,
        field_errors: list[dict[str, Any]] | None = None,
        error_messages: list[str] | None = None,
    ):
        super().__init__(",".join(codes))
        self.codes = codes
        self.valid_parts = valid_parts or {}
        self.field_errors = field_errors or []
        self.error_messages = error_messages or []


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ResumeChoice(_Strict):
    project_ids: list[str]
    project_content_ids: dict[str, list[str]]
    skill_ids: list[str]
    work_content_ids: dict[str, list[str]]


class GreetingChoice(_Strict):
    text: str = Field(min_length=1, max_length=1000)
    evidence_ids: list[str] = Field(min_length=1, max_length=20)


class GreetingOnlyChoice(_Strict):
    schema_version: str
    text: str = Field(min_length=1, max_length=1000)
    evidence_ids: list[str] = Field(min_length=1, max_length=3)


class MaterialChoice(_Strict):
    schema_version: str
    resume_selection: ResumeChoice
    greeting: GreetingChoice


def _duplicates(values: list[str]) -> bool:
    return len(values) != len(set(values))


def fact_index(facts: dict[str, Any]) -> tuple[dict[str, dict], dict[str, str]]:
    items: dict[str, dict] = {}; parents: dict[str, str] = {}
    for section in ("basic_info", "summary", "education", "certificates", "skills"):
        for item in facts.get(section, []): items[item["id"]] = item
    for section in ("projects", "work_experiences"):
        for parent in facts.get(section, []):
            items[parent["id"]] = parent
            for child in parent.get("content", []): items[child["id"]] = child; parents[child["id"]] = parent["id"]
    return items, parents


def evidence_index(facts:dict[str,Any])->dict[str,str]:
    values:dict[str,str]={}
    for section in ("basic_info","summary","education","certificates","skills"):
        for item in facts.get(section,[]):values[str(item["id"])]=str(item["text"])
    for section in ("projects","work_experiences"):
        for parent in facts.get(section,[]):
            for item in parent.get("content",[]):values[str(item["id"])]=str(item["text"])
    return values


def validate_greeting_evidence(text:str,evidence_ids:list[str],facts:dict[str,Any])->None:
    evidence=evidence_index(facts)
    if not evidence_ids:raise ContractError(["GREETING_EVIDENCE_REQUIRED"])
    if len(evidence_ids)!=len(set(evidence_ids)) or not set(evidence_ids)<=set(evidence):raise ContractError(["GREETING_EVIDENCE_INVALID"])
    source_text=" ".join(evidence[item] for item in evidence_ids)
    markers:set[str]=set(re.findall(r"[A-Za-z][A-Za-z0-9+#.\-]{1,30}",source_text))
    for value in re.findall(r"[\u4e00-\u9fff]{2,}",source_text):
        markers.add(value);markers.update(value[index:index+4] for index in range(max(1,len(value)-3)))
    if not any(marker in text for marker in markers):raise ContractError(["GREETING_EVIDENCE_TEXT_MISSING"])
    claims=re.findall(r"(?:精通|熟练掌握|已掌握)\s*([A-Za-z][A-Za-z0-9+#.\-]{1,20}|[\u4e00-\u9fff]{2,10})",text)
    if any(claim not in source_text for claim in claims):raise ContractError(["GREETING_EXPLICIT_CONTRADICTION"])
    years=re.findall(r"\d+\s*年(?:以上)?(?:经验|经历)",text)
    if any(claim not in source_text for claim in years):raise ContractError(["GREETING_EXPLICIT_CONTRADICTION"])


def _active_selection(frozen: dict[str, Any]) -> dict[str, Any]:
    return active_resume_selection(frozen.get("resume_selection") or {}, frozen.get("candidate_facts") or {})


def effective_project_item_limit(frozen: dict[str, Any], project_id: str) -> int:
    selection = _active_selection(frozen)
    base = int(frozen.get("limits", {}).get("project_items", selection.get("project_item_display_count", 0)))
    parent = next((x for x in selection.get("projects", []) if x.get("id") == project_id), None)
    if parent and parent.get("item_display_count") is not None:
        return int(parent["item_display_count"])
    return base


def work_bucket_limits(frozen: dict[str, Any], work_id: str) -> tuple[int, dict[str, int], bool]:
    selection = _active_selection(frozen)
    base = int(frozen.get("limits", {}).get("work_items", selection.get("work_item_display_count", 0)))
    parent = next((x for x in selection.get("work_experiences", []) if x.get("id") == work_id), None)
    overview_limit = int(parent["item_display_count"]) if parent and parent.get("item_display_count") is not None else base
    group_sels = (parent or {}).get("group_selections", [])
    group_limits: dict[str, int] = {}
    for g in group_sels:
        group_limits[g["id"]] = int(g["item_display_count"]) if g.get("item_display_count") is not None else base
    per_bucket_mode = bool(group_sels) and (
        (parent is not None and parent.get("item_display_count") is not None)
        or any(g.get("item_display_count") is not None for g in group_sels)
    )
    return overview_limit, group_limits, per_bucket_mode


def required_work_content_ids(
    wsel: dict[str, Any],
    facts_work: dict[str, Any],
    chosen_items: list[str],
    *,
    work_selected: bool,
) -> set[str]:
    """Return conditionally required work content IDs for a work experience under the current choice."""
    if not work_selected:
        return set()
    content_group_ids = {g["id"] for g in (facts_work.get("groups") or []) if g.get("title_kind") == "content"}
    item_group = {c["id"]: c.get("group_id") for c in (facts_work.get("content") or [])}
    fixed_gids = {g["id"] for g in (wsel.get("group_selections") or []) if g.get("fixed")}
    selected_gids = {item_group.get(cid) for cid in chosen_items if item_group.get(cid) in content_group_ids}
    required: set[str] = set()
    for cid in wsel.get("fixed_content_ids") or []:
        gid = item_group.get(cid)
        if gid not in content_group_ids:
            required.add(cid)
        elif gid in fixed_gids or gid in selected_gids:
            required.add(cid)
    return required


def _valid_work_group_order(parent: dict[str, Any], chosen_ids: list[str], mode: str) -> bool:
    groups = parent.get("groups") or []
    if not groups:
        return True
    by_id = {item["id"]: item for item in parent.get("content", [])}
    if mode == "relevance":
        content_groups = {group["id"] for group in groups if group.get("title_kind") == "content"}
        non_content_ranks = {None: -1, **{group["id"]: idx for idx, group in enumerate(groups) if group["id"] not in content_groups}}
        seen_content_started = False
        prev_content_gid: str | None = None
        closed_content_groups: set[str] = set()
        last_non_content_rank = -2
        for cid in chosen_ids:
            if cid not in by_id:
                return False
            gid = by_id[cid].get("group_id")
            if gid in content_groups:
                seen_content_started = True
                if gid != prev_content_gid:
                    if gid in closed_content_groups:
                        return False
                    if prev_content_gid is not None:
                        closed_content_groups.add(prev_content_gid)
                    prev_content_gid = gid
            else:
                if seen_content_started or gid not in non_content_ranks:
                    return False
                rank = non_content_ranks[gid]
                if rank < last_non_content_rank:
                    return False
                last_non_content_rank = rank
        return True
    group_order = chronological_work_group_order(parent)
    ranks = {None: -1, **{gid: index for index, gid in enumerate(group_order)}}
    values = [ranks.get(by_id[item].get("group_id"), -2) for item in chosen_ids if item in by_id]
    return values == sorted(values) and -2 not in values


def _validate_resume(resume: ResumeChoice, frozen: dict[str, Any], *, enforce_fixed: bool = True) -> None:
    errors: list[str] = []
    facts, parents = fact_index(frozen["candidate_facts"]); selection = _active_selection(frozen); limits = frozen["limits"]
    projects = {x["id"]: x for x in selection["projects"]}; works = {x["id"]: x for x in selection["work_experiences"]}
    allowed_projects = set(projects); allowed_skills = set(selection["fixed_skill_ids"] + selection["candidate_skill_ids"])
    allowed_work = {child for x in works.values() for child in x["fixed_content_ids"] + x["candidate_content_ids"]}
    flat_project = [x for values in resume.project_content_ids.values() for x in values]
    if _duplicates(resume.project_ids + flat_project + resume.skill_ids + [x for values in resume.work_content_ids.values() for x in values]): errors.append("DUPLICATE_ID")
    if not set(resume.project_ids) <= allowed_projects or len(resume.project_ids) > limits["projects"]: errors.append("PROJECT_ID_INVALID")
    if not set(resume.skill_ids) <= allowed_skills or len(resume.skill_ids) > limits["skills"]: errors.append("SKILL_ID_INVALID")
    if enforce_fixed:
        fixed_projects = {key for key, val in projects.items() if val["fixed"]}
        if not fixed_projects <= set(resume.project_ids): errors.append("FIXED_PROJECT_MISSING")
        if not set(selection["fixed_skill_ids"]) <= set(resume.skill_ids): errors.append("FIXED_SKILL_MISSING")
    for parent, children in resume.project_content_ids.items():
        source = projects.get(parent)
        p_limit = effective_project_item_limit(frozen, parent)
        if parent not in resume.project_ids or not source or len(children) > p_limit or not set(children) <= set(source["fixed_content_ids"] + source["candidate_content_ids"]) or any(parents.get(child) != parent for child in children): errors.append("PROJECT_CONTENT_INVALID")
        elif (enforce_fixed and not set(source["fixed_content_ids"]) <= set(children)) or (not children and frozen.get("resume_flow") != "general-v1"): errors.append("PROJECT_CONTENT_REQUIRED")
    for parent in resume.project_ids:
        if parent not in resume.project_content_ids: errors.append("PROJECT_CONTENT_REQUIRED")
        if frozen.get("resume_flow") == "general-v1":
            stack = frozen.get("template_project_tech_stack_ids", {}).get(parent, [])
            effective_stack = stack if enforce_fixed else [sid for sid in stack if sid in set(resume.project_content_ids.get(parent, []))]
            if resume.project_content_ids.get(parent, [])[:len(effective_stack)] != effective_stack:
                errors.append("TECH_STACK_POSITION_INVALID")
    for parent, children in resume.work_content_ids.items():
        source = works.get(parent)
        overview_limit, group_limits, per_bucket_mode = work_bucket_limits(frozen, parent)
        if not source or not set(children) <= allowed_work or any(parents.get(child) != parent for child in children):
            errors.append("WORK_CONTENT_INVALID")
            continue
        if not per_bucket_mode:
            if len(children) > overview_limit:
                errors.append("WORK_CONTENT_INVALID")
                continue
        else:
            child_group = {item["id"]: item.get("group_id") for item in facts.get(parent, {}).get("content", [])}
            overview_count = sum(1 for cid in children if child_group.get(cid) not in group_limits)
            if overview_count > overview_limit or any(
                sum(1 for cid in children if child_group.get(cid) == gid) > glimit
                for gid, glimit in group_limits.items()
            ):
                errors.append("WORK_CONTENT_INVALID")
                continue
        if enforce_fixed and not required_work_content_ids(source, facts.get(parent, {}), children, work_selected=True) <= set(children):
            errors.append("FIXED_WORK_CONTENT_MISSING")
    if enforce_fixed:
        for parent, source in works.items():
            if parent in resume.work_content_ids:
                chosen = resume.work_content_ids[parent]
                if not required_work_content_ids(source, facts.get(parent, {}), chosen, work_selected=True) <= set(chosen):
                    errors.append("FIXED_WORK_CONTENT_MISSING")
            if frozen.get("resume_flow") == "general-v1":
                if source["fixed"] and parent not in resume.work_content_ids:
                    errors.append("FIXED_WORK_MISSING")
                if source.get("group_selections") and (source["fixed"] or parent in resume.work_content_ids):
                    chosen = resume.work_content_ids.get(parent, [])
                    ov_limit, group_limits, per_bucket_mode = work_bucket_limits(frozen, parent)
                    child_group = {item["id"]: item.get("group_id") for item in facts.get(parent, {}).get("content", [])}
                    for gsel in source["group_selections"]:
                        eff_limit = int(group_limits.get(gsel["id"], 0)) if per_bucket_mode else ov_limit
                        if gsel.get("fixed") and eff_limit > 0 and not any(child_group.get(cid) == gsel["id"] for cid in chosen):
                            errors.append("FIXED_WORK_GROUP_MISSING")
                            break
    if frozen.get("resume_flow") == "general-v1":
        work_mode = selection.get("work_subproject_order_mode") or "chronological"
        for section, selections in (("projects", resume.project_content_ids), ("work_experiences", resume.work_content_ids)):
            for parent in frozen["candidate_facts"].get(section, []):
                if not parent.get("groups") or parent["id"] not in selections:
                    continue
                if section == "work_experiences":
                    if not _valid_work_group_order(parent, selections[parent["id"]], work_mode):
                        errors.append("CONTENT_GROUP_ORDER_INVALID")
                else:
                    ranks = {None: -1, **{group["id"]: index for index, group in enumerate(parent["groups"])}}
                    by_id = {item["id"]: item for item in parent["content"]}
                    stack = frozen.get("template_project_tech_stack_ids", {}).get(parent["id"], [])
                    values = [ranks.get(by_id[item].get("group_id"), -2) for item in selections[parent["id"]] if item in by_id and item not in stack]
                    if values != sorted(values) or -2 in values:
                        errors.append("CONTENT_GROUP_ORDER_INVALID")
    substantive_ids=[*resume.skill_ids,*flat_project,*[item for values in resume.work_content_ids.values() for item in values]]
    substantive=any(str(facts[item].get("text","")).strip() for item in substantive_ids if item in facts)
    substantive=substantive or any(str(item.get("text","")).strip() for section in ("summary","education","certificates") for item in frozen["candidate_facts"].get(section,[]))
    if not substantive: errors.append("EMPTY_SUBSTANTIVE_RESUME")
    if errors: raise ContractError(sorted(set(errors)))


def _field_errors(exc: ValidationError, part: str) -> list[dict[str, Any]]:
    # Dynamic mapping keys and extra field names are model data, not safe log labels.
    fields = {"project_ids", "project_content_ids", "skill_ids", "work_content_ids", "text", "evidence_ids"}
    return [{"path": [part, *[item if isinstance(item, int) or item in fields else "<key>" for item in error["loc"]]], "type": error["type"]}
            for error in exc.errors(include_input=False, include_context=False, include_url=False)]


def _normalize_model_tech_stack(resume: ResumeChoice, frozen: dict[str, Any]) -> ResumeChoice:
    if frozen.get("resume_flow") != "general-v1":
        return resume
    projects = {item["id"]: item for item in _active_selection(frozen).get("projects", [])}
    _, parents = fact_index(frozen["candidate_facts"])
    content = {parent: list(children) for parent, children in resume.project_content_ids.items()}
    for parent, children in content.items():
        stack = frozen.get("template_project_tech_stack_ids", {}).get(parent, [])
        source = projects.get(parent)
        if not stack or not source or parent not in resume.project_ids or _duplicates(stack) or _duplicates(children):
            continue
        allowed = source["fixed_content_ids"] + source["candidate_content_ids"]
        if any(child not in allowed or parents.get(child) != parent for child in children) or any(child not in children for child in stack):
            continue
        # Move only existing, unique IDs; preserve every other selected ID's order.
        content[parent] = list(stack) + [child for child in children if child not in stack]
    return resume.model_copy(update={"project_content_ids": content}, deep=True)


def _normalize_model_group_order(resume: ResumeChoice, frozen: dict[str, Any]) -> ResumeChoice:
    """Deterministically normalize work (chronological) and project group order while preserving within-group relative order."""
    if frozen.get("resume_flow") != "general-v1":
        return resume
    facts = frozen.get("candidate_facts") or {}
    selection = _active_selection(frozen)
    order_mode = selection.get("work_subproject_order_mode") or "chronological"

    work_content = {wid: list(items) for wid, items in resume.work_content_ids.items()}
    if order_mode == "chronological":
        facts_works = {w["id"]: w for w in (facts.get("work_experiences") or [])}
        for wid, items in work_content.items():
            facts_work = facts_works.get(wid)
            if not facts_work or not facts_work.get("groups"):
                continue
            group_order = chronological_work_group_order(facts_work)
            ranks = {None: -1, **{gid: idx for idx, gid in enumerate(group_order)}}
            by_id = {item["id"]: item for item in (facts_work.get("content") or [])}
            fallback_rank = len(group_order)
            work_content[wid] = [
                cid
                for _, cid in sorted(
                    enumerate(items),
                    key=lambda pair: (
                        ranks.get(by_id[pair[1]].get("group_id"), fallback_rank)
                        if pair[1] in by_id
                        else fallback_rank,
                        pair[0],
                    ),
                )
            ]

    project_content = {pid: list(items) for pid, items in resume.project_content_ids.items()}
    facts_projs = {p["id"]: p for p in (facts.get("projects") or [])}
    tech_stacks = frozen.get("template_project_tech_stack_ids") or {}
    for pid, items in project_content.items():
        facts_proj = facts_projs.get(pid)
        if not facts_proj or not facts_proj.get("groups"):
            continue
        groups = facts_proj["groups"]
        stack = list(tech_stacks.get(pid, []))
        stack_set = set(stack)
        front = [cid for cid in items if cid in stack_set]
        rest = [cid for cid in items if cid not in stack_set]
        ranks = {None: -1, **{g["id"]: idx for idx, g in enumerate(groups)}}
        by_id = {item["id"]: item for item in (facts_proj.get("content") or [])}
        fallback_rank = len(groups)
        sorted_rest = [
            cid
            for _, cid in sorted(
                enumerate(rest),
                key=lambda pair: (
                    ranks.get(by_id[pair[1]].get("group_id"), fallback_rank)
                    if pair[1] in by_id
                    else fallback_rank,
                    pair[0],
                ),
            )
        ]
        project_content[pid] = [*front, *sorted_rest]

    return resume.model_copy(
        update={"work_content_ids": work_content, "project_content_ids": project_content},
        deep=True,
    )


_SHORT_ID_PATTERN = re.compile(r"^[IMECSPW]\d+(?:-\d+)?$")


def _trim_excess_to_limits(resume: ResumeChoice, frozen: dict[str, Any]) -> tuple[ResumeChoice, set[str]]:
    """Trim valid non-fixed excess items from the tail to respect configured limits without masking contract errors."""
    selection = _active_selection(frozen)
    facts = frozen.get("candidate_facts") or {}
    limits = frozen.get("limits") or {}
    indexed, parents = fact_index(facts)
    dropped: set[str] = set()

    # 1. Skills
    skill_ids = list(resume.skill_ids)
    fixed_skills = set(selection.get("fixed_skill_ids") or [])
    allowed_skills = fixed_skills | set(selection.get("candidate_skill_ids") or [])
    skills_cap = int(limits.get("skills", selection.get("skill_display_count", 0)) or 0)
    if (
        len(skill_ids) > skills_cap
        and not _duplicates(skill_ids)
        and set(skill_ids) <= allowed_skills
        and fixed_skills <= set(skill_ids)
    ):
        idx = len(skill_ids) - 1
        while len(skill_ids) > skills_cap and idx >= 0:
            if skill_ids[idx] not in fixed_skills:
                dropped.add(skill_ids.pop(idx))
            idx -= 1

    # 2. Projects list
    tech_stacks = frozen.get("template_project_tech_stack_ids") or {}
    project_ids = list(resume.project_ids)
    project_content_ids = {pid: list(items) for pid, items in resume.project_content_ids.items()}
    proj_sels = {p["id"]: p for p in (selection.get("projects") or [])}
    fixed_projs = {pid for pid, p in proj_sels.items() if p.get("fixed")}
    allowed_projs = set(proj_sels)
    projs_cap = int(limits.get("projects", selection.get("project_display_count", 0)) or 0)
    if (
        len(project_ids) > projs_cap
        and not _duplicates(project_ids)
        and set(project_ids) <= allowed_projs
        and set(project_content_ids) == set(project_ids)
        and fixed_projs <= set(project_ids)
    ):
        idx = len(project_ids) - 1
        while len(project_ids) > projs_cap and idx >= 0:
            pid = project_ids[idx]
            if pid not in fixed_projs and pid in project_content_ids:
                p_items = project_content_ids[pid]
                psel = proj_sels[pid]
                p_stack = set(tech_stacks.get(pid, []))
                p_req = set(psel.get("fixed_content_ids") or []) | p_stack
                p_allowed = p_req | set(psel.get("candidate_content_ids") or [])
                other_project_cids = {
                    cid
                    for other_pid, other_items in project_content_ids.items()
                    if other_pid != pid
                    for cid in other_items
                }
                is_clean_project = (
                    not _duplicates(p_items)
                    and all(cid in p_allowed and parents.get(cid) == pid for cid in p_items)
                    and p_req <= set(p_items)
                    and not (set(p_items) & other_project_cids)
                )
                if is_clean_project:
                    project_ids.pop(idx)
                    for cid in project_content_ids.pop(pid, []):
                        dropped.add(cid)
            idx -= 1

    # 3. Per-project content items
    for pid in list(project_content_ids):
        if pid not in proj_sels or pid not in project_ids:
            continue
        items = project_content_ids[pid]
        psel = proj_sels[pid]
        stack = set(tech_stacks.get(pid, []))
        req = set(psel.get("fixed_content_ids") or []) | stack
        allowed = req | set(psel.get("candidate_content_ids") or [])
        p_limit = effective_project_item_limit(frozen, pid)
        if (
            len(items) > p_limit
            and not _duplicates(items)
            and all(cid in allowed and parents.get(cid) == pid for cid in items)
            and req <= set(items)
        ):
            idx = len(items) - 1
            while len(items) > p_limit and idx >= 0:
                if items[idx] not in req:
                    dropped.add(items.pop(idx))
                idx -= 1

    # 4. Per-work content items
    work_content_ids = {wid: list(items) for wid, items in resume.work_content_ids.items()}
    work_sels = {w["id"]: w for w in (selection.get("work_experiences") or [])}
    facts_works_by_id = {w["id"]: w for w in (facts.get("work_experiences") or [])}
    for wid in list(work_content_ids):
        if wid not in work_sels:
            continue
        items = work_content_ids[wid]
        wsel = work_sels[wid]
        facts_work = facts_works_by_id.get(wid, {"content": [], "groups": []})
        ov_limit, group_limits, per_bucket_mode = work_bucket_limits(frozen, wid)
        req = required_work_content_ids(wsel, facts_work, items, work_selected=True)
        allowed = set(wsel.get("fixed_content_ids") or []) | set(wsel.get("candidate_content_ids") or [])
        if (
            _duplicates(items)
            or not all(cid in indexed and cid in allowed and parents.get(cid) == wid for cid in items)
            or not (req <= set(items))
        ):
            continue
        fixed_gids = {g["id"] for g in (wsel.get("group_selections") or []) if g.get("fixed")}
        if not per_bucket_mode:
            if len(items) > ov_limit:
                fixed_g_counts: dict[str, int] = {}
                for cid in items:
                    gid = indexed[cid].get("group_id")
                    if gid in fixed_gids:
                        fixed_g_counts[gid] = fixed_g_counts.get(gid, 0) + 1
                idx = len(items) - 1
                while len(items) > ov_limit and idx >= 0:
                    cid = items[idx]
                    gid = indexed[cid].get("group_id")
                    protects_fixed_group = (
                        ov_limit > 0
                        and gid in fixed_gids
                        and fixed_g_counts.get(gid, 0) <= 1
                    )
                    if cid not in req and not protects_fixed_group:
                        items.pop(idx)
                        dropped.add(cid)
                        if gid in fixed_gids:
                            fixed_g_counts[gid] = fixed_g_counts.get(gid, 0) - 1
                    idx -= 1
        else:
            drop_indices: set[int] = set()
            ov_indices = [
                i for i, cid in enumerate(items)
                if not indexed[cid].get("group_id") or indexed[cid].get("group_id") not in group_limits
            ]
            ov_count = len(ov_indices)
            if ov_count > ov_limit:
                for i in reversed(ov_indices):
                    if ov_count <= ov_limit:
                        break
                    if items[i] not in req:
                        drop_indices.add(i)
                        ov_count -= 1
            for gid, glimit in group_limits.items():
                g_indices = [i for i, cid in enumerate(items) if indexed[cid].get("group_id") == gid]
                g_count = len(g_indices)
                min_keep = 1 if (gid in fixed_gids and glimit > 0) else 0
                if g_count > glimit:
                    for i in reversed(g_indices):
                        if g_count <= glimit or g_count <= min_keep:
                            break
                        if items[i] not in req:
                            drop_indices.add(i)
                            g_count -= 1
            if drop_indices:
                kept: list[str] = []
                for i, cid in enumerate(items):
                    if i in drop_indices:
                        dropped.add(cid)
                    else:
                        kept.append(cid)
                work_content_ids[wid] = kept

    if not dropped:
        return resume, dropped
    return (
        resume.model_copy(
            update={
                "project_ids": project_ids,
                "project_content_ids": project_content_ids,
                "skill_ids": skill_ids,
                "work_content_ids": work_content_ids,
            },
            deep=True,
        ),
        dropped,
    )


def _short_for(uid: str, uuid_to_short: dict[str, str]) -> str:
    if uid in uuid_to_short:
        return uuid_to_short[uid]
    if _SHORT_ID_PATTERN.fullmatch(uid):
        return uid
    return "<无效短序号>"


def validate_resume_only(
    raw: str,
    frozen: dict[str, Any],
    id_maps: dict[str, Any] | None = None,
    *,
    inject_priority_tiers: bool | None = None,
) -> tuple[ResumeChoice, dict[str, list[str]] | None]:
    """Validate Resume Selection v2.0 JSON output, map short IDs to UUIDs, and emit pinpoint Chinese errors."""
    maps = id_maps or {}
    short_to_uuid: dict[str, str] = maps.get("short_to_uuid") or {}
    uuid_to_short: dict[str, str] = maps.get("uuid_to_short") or {}
    tiers_required = (
        bool(inject_priority_tiers)
        if inject_priority_tiers is not None
        else bool(maps.get("inject_priority_tiers"))
    )
    text_body = (raw or "").strip()
    fence = re.fullmatch(r"```(?:json)?\s*\n?(.*?)\n?```", text_body, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        text_body = fence.group(1).strip()
    try:
        parsed = json.loads(text_body, object_pairs_hook=_duplicate_reject_pairs)
    except (ValueError, TypeError) as exc:
        raise ContractError(
            ["INVALID_JSON"],
            error_messages=["输出不是合法 JSON（或存在重复键）；请只返回一个完整合法 JSON 对象。"],
        ) from exc

    expected_keys = {"schema_version", "project_ids", "project_content_ids", "skill_ids", "work_content_ids"}
    if tiers_required:
        expected_keys.add("priority_tiers")
    if not isinstance(parsed, dict) or set(parsed) != expected_keys:
        missing = sorted(expected_keys - set(parsed)) if isinstance(parsed, dict) else sorted(expected_keys)
        extra = sorted(set(parsed) - expected_keys) if isinstance(parsed, dict) else []
        msgs: list[str] = []
        if missing:
            msgs.append(f"缺少顶层必需字段：{', '.join(missing)}。")
        if extra:
            msgs.append(f"存在禁止的额外字段：{', '.join(extra)}；请只保留约定字段。")
        raise ContractError(
            ["CLOSED_SCHEMA_VIOLATION"],
            error_messages=msgs or [f"顶层必须且只能包含 {', '.join(sorted(expected_keys))}。"],
        )
    if parsed.get("schema_version") != OUTPUT_SCHEMA_VERSION:
        raise ContractError(
            ["CLOSED_SCHEMA_VIOLATION"],
            error_messages=[f'schema_version 必须固定为 "{OUTPUT_SCHEMA_VERSION}"。'],
        )

    def _resolve_id(raw_id: Any) -> str:
        text = str(raw_id)
        return short_to_uuid.get(text, text)

    errors: list[str] = []
    if not isinstance(parsed.get("project_ids"), list) or any(not isinstance(x, str) for x in parsed["project_ids"]):
        errors.append("project_ids 必须是短序号字符串数组。")
    if not isinstance(parsed.get("skill_ids"), list) or any(not isinstance(x, str) for x in parsed["skill_ids"]):
        errors.append("skill_ids 必须是短序号字符串数组。")
    if not isinstance(parsed.get("project_content_ids"), dict) or any(
        not isinstance(k, str) or not isinstance(v, list) or any(not isinstance(x, str) for x in v)
        for k, v in parsed["project_content_ids"].items()
    ):
        errors.append("project_content_ids 必须是项目短序号到条目短序号数组的映射。")
    if not isinstance(parsed.get("work_content_ids"), dict) or any(
        not isinstance(k, str) or not isinstance(v, list) or any(not isinstance(x, str) for x in v)
        for k, v in parsed["work_content_ids"].items()
    ):
        errors.append("work_content_ids 必须是工作短序号到条目短序号数组的映射。")
    if errors:
        raise ContractError(["RESUME_SCHEMA_INVALID"], error_messages=errors)

    mapped_payload = {
        "project_ids": [_resolve_id(x) for x in parsed["project_ids"]],
        "project_content_ids": {
            _resolve_id(k): [_resolve_id(item) for item in v]
            for k, v in parsed["project_content_ids"].items()
        },
        "skill_ids": [_resolve_id(x) for x in parsed["skill_ids"]],
        "work_content_ids": {
            _resolve_id(k): [_resolve_id(item) for item in v]
            for k, v in parsed["work_content_ids"].items()
        },
    }
    try:
        choice = ResumeChoice.model_validate(mapped_payload)
    except ValidationError as exc:
        raise ContractError(
            ["RESUME_SCHEMA_INVALID"],
            error_messages=["简历选材结构或字段类型不合法，请按输入短序号和示例结构修正。"],
        ) from exc

    choice = _normalize_model_tech_stack(choice, frozen)
    choice = _normalize_model_group_order(choice, frozen)
    choice, dropped_ids = _trim_excess_to_limits(choice, frozen)
    facts = frozen["candidate_facts"]
    selection = _active_selection(frozen)
    limits = frozen["limits"]
    indexed, parents = fact_index(facts)
    messages: list[str] = []

    # Build pinpoint validation errors naming short IDs (S1/P1/P1-1/W1/W1-1).
    fixed_skills = list(selection.get("fixed_skill_ids") or [])
    cand_skills = set(selection.get("candidate_skill_ids") or [])
    allowed_skills = set(fixed_skills) | cand_skills
    if _duplicates(choice.skill_ids):
        messages.append("skill_ids 中存在重复短序号，请去重。")
    missing_skills = [_short_for(sid, uuid_to_short) for sid in fixed_skills if sid not in choice.skill_ids]
    if missing_skills:
        messages.append(f"技能栏漏选固定必选条目：{'、'.join(missing_skills)}，请补入。")
    bad_skills = [_short_for(sid, uuid_to_short) for sid in choice.skill_ids if sid not in allowed_skills]
    if bad_skills:
        messages.append(f"技能栏包含无效或非技能条目：{'、'.join(bad_skills)}。")
    if len(choice.skill_ids) > int(limits["skills"]):
        messages.append(f"技能栏共选 {len(choice.skill_ids)} 条，超过上限 {limits['skills']} 条，请精简非固定候选项。")

    proj_sels = {p["id"]: p for p in selection.get("projects") or []}
    if _duplicates(choice.project_ids):
        messages.append("project_ids 中存在重复项目短序号，请去重。")
    if set(choice.project_content_ids) != set(choice.project_ids):
        messages.append("project_content_ids 的键必须与 project_ids 完全一致。")
    fixed_projs = [_short_for(p["id"], uuid_to_short) for p in selection.get("projects") or [] if p.get("fixed") and p["id"] not in choice.project_ids]
    if fixed_projs:
        messages.append(f"漏选固定必选项目：{'、'.join(fixed_projs)}，请补入 project_ids 与 project_content_ids。")
    if len(choice.project_ids) > int(limits["projects"]):
        messages.append(f"选中项目共 {len(choice.project_ids)} 个，超过上限 {limits['projects']} 个。")

    for pid, items in choice.project_content_ids.items():
        ps = _short_for(pid, uuid_to_short)
        if pid not in proj_sels:
            messages.append(f"项目 {ps} 不在可选项目范围内，请检查短序号。")
            continue
        psel = proj_sels[pid]
        stack = set(frozen.get("template_project_tech_stack_ids", {}).get(pid, []))
        req = set(psel.get("fixed_content_ids") or []) | stack
        allowed = req | set(psel.get("candidate_content_ids") or [])
        p_limit = effective_project_item_limit(frozen, pid)
        if _duplicates(items):
            messages.append(f"项目 {ps} 存在重复条目，请去重。")
        wrong = [_short_for(cid, uuid_to_short) for cid in items if cid not in allowed or parents.get(cid) != pid]
        if wrong:
            messages.append(f"项目 {ps} 选入了不属于该项目的条目 {'、'.join(wrong)}。")
        missing = [_short_for(cid, uuid_to_short) for cid in req if cid not in items]
        if missing:
            messages.append(f"项目 {ps} 漏选固定必选条目 {'、'.join(missing)}，请补入并确保不超过上限 {p_limit} 条。")
        if len(items) > p_limit:
            messages.append(f"项目 {ps} 共选 {len(items)} 条，超过上限 {p_limit} 条。")

    work_sels = {w["id"]: w for w in selection.get("work_experiences") or []}
    facts_works_by_id = {w["id"]: w for w in (facts.get("work_experiences") or [])}
    fixed_works = [w for w in selection.get("work_experiences") or [] if w.get("fixed")]
    for fw in fixed_works:
        if fw["id"] not in choice.work_content_ids:
            ws = _short_for(fw["id"], uuid_to_short)
            messages.append(f"固定工作经历 {ws} 必须在 work_content_ids 中保留键（即使上限为 0 也需给空数组 []）。")
    order_mode = selection.get("work_subproject_order_mode") or "chronological"
    for wid, items in choice.work_content_ids.items():
        ws = _short_for(wid, uuid_to_short)
        if wid not in work_sels:
            messages.append(f"工作经历 {ws} 不在可选范围内。")
            continue
        wsel = work_sels[wid]
        facts_work = facts_works_by_id.get(wid, {"content": [], "groups": []})
        ov_limit, group_limits, per_bucket_mode = work_bucket_limits(frozen, wid)
        req = required_work_content_ids(wsel, facts_work, items, work_selected=True)
        allowed = set(wsel.get("fixed_content_ids") or []) | set(wsel.get("candidate_content_ids") or [])
        if _duplicates(items):
            messages.append(f"工作经历 {ws} 存在重复条目，请去重。")
        wrong = [_short_for(cid, uuid_to_short) for cid in items if cid not in allowed or parents.get(cid) != wid]
        if wrong:
            messages.append(f"工作经历 {ws} 选入了不属于该经历的条目 {'、'.join(wrong)}。")
        valid_items = [cid for cid in items if cid in indexed and cid in allowed and parents.get(cid) == wid]
        missing = [_short_for(cid, uuid_to_short) for cid in req if cid not in items]
        if missing:
            cap_hint = ov_limit if not per_bucket_mode else max([ov_limit, *group_limits.values()])
            messages.append(f"工作经历 {ws} 漏选固定必选条目 {'、'.join(missing)}，请补入并确保各栏条数不超上限（{cap_hint}）。")
        if not per_bucket_mode:
            if len(items) > ov_limit:
                messages.append(f"工作经历 {ws} 共选 {len(items)} 条，超过上限 {ov_limit} 条。")
            if ov_limit > 0:
                for gsel in wsel.get("group_selections") or []:
                    if gsel.get("fixed") and not any(indexed[cid].get("group_id") == gsel["id"] for cid in valid_items):
                        messages.append(f"工作经历 {ws} 存在固定必选子项目未选任何要点，请至少选择 1 条。")
        else:
            ov_count = sum(1 for cid in valid_items if not indexed[cid].get("group_id") or indexed[cid].get("group_id") not in group_limits)
            if ov_count > ov_limit:
                messages.append(f"工作经历 {ws} 的公司概览共选 {ov_count} 条，超过上限 {ov_limit} 条。")
            for gid, glimit in group_limits.items():
                gcount = sum(1 for cid in valid_items if indexed[cid].get("group_id") == gid)
                if gcount > glimit:
                    messages.append(f"工作经历 {ws} 某子项目共选 {gcount} 条，超过上限 {glimit} 条。")
            for gsel in wsel.get("group_selections") or []:
                if gsel.get("fixed") and int(group_limits.get(gsel["id"], 0)) > 0:
                    if not any(indexed[cid].get("group_id") == gsel["id"] for cid in valid_items):
                        messages.append(f"工作经历 {ws} 存在固定必选子项目未选任何要点，请至少选择 1 条。")
        if order_mode == "relevance":
            if not _valid_work_group_order(facts_work, valid_items, order_mode):
                messages.append(f"工作经历 {ws} 的概览/子项目条目未保持连续聚集或违反排序模式 {order_mode}。")

    parsed_tiers: dict[str, list[str]] | None = None
    if tiers_required:
        raw_tiers = parsed.get("priority_tiers")
        if not isinstance(raw_tiers, dict) or set(raw_tiers) != {"high", "medium", "low"} or any(
            not isinstance(raw_tiers[k], list) or any(not isinstance(item, str) for item in raw_tiers[k])
            for k in ("high", "medium", "low")
        ):
            messages.append('priority_tiers 必须且只能包含 high、medium、low 三个短序号字符串数组。')
        else:
            # Compute expected non-fixed selected leaf items (skills + project_content + work_content).
            fixed_all = set(fixed_skills)
            for pid in choice.project_ids:
                psel = proj_sels.get(pid) or {}
                fixed_all.update(psel.get("fixed_content_ids") or [])
                fixed_all.update(frozen.get("template_project_tech_stack_ids", {}).get(pid, []))
            for wid, items in choice.work_content_ids.items():
                wsel = work_sels.get(wid) or {}
                facts_work = facts_works_by_id.get(wid, {"content": [], "groups": []})
                fixed_all.update(required_work_content_ids(wsel, facts_work, items, work_selected=True))
            selected_leaves = [
                *choice.skill_ids,
                *(cid for items in choice.project_content_ids.values() for cid in items),
                *(cid for items in choice.work_content_ids.values() for cid in items),
            ]
            expected_candidates = [cid for cid in selected_leaves if cid not in fixed_all]
            expected_set = set(expected_candidates)

            tier_uuids: dict[str, list[str]] = {"high": [], "medium": [], "low": []}
            seen_tier_items: list[str] = []
            unknown_or_fixed: list[str] = []
            for tname in ("high", "medium", "low"):
                for raw_id in raw_tiers[tname]:
                    uid = _resolve_id(raw_id)
                    if uid in dropped_ids:
                        continue
                    tier_uuids[tname].append(uid)
                    seen_tier_items.append(uid)
                    if uid not in expected_set:
                        unknown_or_fixed.append(_short_for(uid, uuid_to_short))
            if unknown_or_fixed:
                messages.append(
                    f"priority_tiers 中只能放入本次已选出的非固定候选技能/正文条目，发现无效或固定条目：{'、'.join(unknown_or_fixed)}。"
                )
            if _duplicates(seen_tier_items):
                messages.append("priority_tiers 的 high/medium/low 中存在重复条目，请保证每条候选项只出现一次。")
            missing_tier = [_short_for(uid, uuid_to_short) for uid in expected_candidates if uid not in set(seen_tier_items)]
            if missing_tier:
                messages.append(
                    f"priority_tiers 漏标了以下非固定已选条目：{'、'.join(missing_tier)}，请全部归入 high/medium/low。"
                )
            if not messages:
                parsed_tiers = tier_uuids

    if messages:
        raise ContractError(["RESUME_SELECTION_INVALID"], error_messages=messages)

    # Run authoritative _validate_resume check too so no edge discrepancy passes through.
    try:
        _validate_resume(choice, frozen)
    except ContractError as exc:
        raise ContractError(exc.codes, error_messages=exc.error_messages or ["简历选材契约校验未通过，请严格遵守上下限、固定项和归属约束。"]) from exc

    return choice, parsed_tiers


def _duplicate_reject_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, val in pairs:
        if key in result:
            raise ValueError("DUPLICATE_JSON_KEY")
        result[key] = val
    return result


_URL_PATH_CHARS = r"[^\s<>\"'，。；：！？（）【】《》“”‘’、\u3000-\u303f\uff00-\uffef\u4e00-\u9fff]"
_URL_PATTERN = re.compile(
    rf"(?:https?://{_URL_PATH_CHARS}+|www\.[A-Za-z0-9.-]+\.[A-Za-z]{{2,}}(?:/{_URL_PATH_CHARS}*)?|\b[A-Za-z0-9-]{{2,}}\.(?:com|cn|net|org|io|dev|top|me|cc|xyz|ai|app)(?:/{_URL_PATH_CHARS}*)?)",
    re.IGNORECASE,
)
_EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_PATTERN = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_CONTACT_HANDLE_PATTERN = re.compile(
    r"(?:微信|微信号|vx|v信|wechat|qq|qq号|手机号|电话|联系电话|联系方式)\s*[:：]?\s*[A-Za-z0-9_-]{4,}",
    re.IGNORECASE,
)
_FORBIDDEN_GREETING_PHRASES = ("已发送", "已经投递", "保证胜任", "精通所有", "贵司JD")


_URL_TRAILING_PUNCT = ".,;:!?，。；：！？）】』》\"'、"


def _canonicalize_url_token(raw: str) -> str:
    cleaned = str(raw or "").strip().rstrip(_URL_TRAILING_PUNCT).lower()
    cleaned = re.sub(r"^https?://", "", cleaned)
    cleaned = re.sub(r"^www\.", "", cleaned)
    return cleaned.rstrip("/")


def _collect_url_tokens_from_value(value: Any, out: set[str]) -> None:
    if isinstance(value, str):
        for match in _URL_PATTERN.finditer(value):
            token = _canonicalize_url_token(match.group(0))
            if token:
                out.add(token)
        return
    if isinstance(value, dict):
        for item in value.values():
            _collect_url_tokens_from_value(item, out)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _collect_url_tokens_from_value(item, out)


def extract_user_allowed_urls(frozen: dict[str, Any] | None) -> set[str]:
    """Extract canonicalized URL tokens explicitly supplied by the user in greeting_preference or candidate_facts."""
    allowed: set[str] = set()
    if not isinstance(frozen, dict):
        return allowed
    _collect_url_tokens_from_value(frozen.get("greeting_preference") or "", allowed)
    prefs = frozen.get("preferences")
    if isinstance(prefs, dict):
        _collect_url_tokens_from_value(prefs.get("greeting_preference") or "", allowed)
    _collect_url_tokens_from_value(frozen.get("candidate_facts") or {}, allowed)
    return allowed


def greeting_safety_issues(text: str, *, allowed_urls: set[str] | None = None) -> list[tuple[str, str]]:
    """Detect unauthorized URLs, off-platform contacts, sentence/length overflow, and exaggerated claims."""
    issues: list[tuple[str, str]] = []
    allowed_norm = {_canonicalize_url_token(item) for item in (allowed_urls or set()) if _canonicalize_url_token(item)}
    unauthorized_url = False
    for match in _URL_PATTERN.finditer(text):
        token = _canonicalize_url_token(match.group(0))
        if token and token not in allowed_norm:
            unauthorized_url = True
            break
    if unauthorized_url:
        issues.append(("GREETING_URL_FORBIDDEN", "招呼语严禁擅自编造或插入未经用户提供的网址外链。"))
    if _EMAIL_PATTERN.search(text) or _PHONE_PATTERN.search(text) or _CONTACT_HANDLE_PATTERN.search(text):
        issues.append(("GREETING_CONTACT_FORBIDDEN", "招呼语严禁包含微信号、手机号、QQ 或邮箱等站外联系方式。"))
    sentences = [part for part in re.split(r"[。！？!?]+", text) if part.strip()]
    if len(sentences) > 4:
        issues.append(("GREETING_SENTENCE_LIMIT", f"招呼语最多 4 句短句（当前 {len(sentences)} 句），请精简句数。"))
    if len(text) > 180:
        issues.append(("GREETING_LENGTH_INVALID", f"招呼语总长度不能超过 180 字（当前 {len(text)} 字）。"))
    if any(word in text for word in _FORBIDDEN_GREETING_PHRASES):
        issues.append(("GREETING_FORBIDDEN_PHRASE", "招呼语严禁出现“已发送/已经投递/保证胜任/精通所有/贵司JD”等禁止表述。"))
    return issues


def validate_greeting_safety(text: str, *, allowed_urls: set[str] | None = None) -> None:
    issues = greeting_safety_issues(text, allowed_urls=allowed_urls)
    if issues:
        codes = sorted({code for code, _ in issues})
        messages = [msg for _, msg in issues]
        raise ContractError(codes, error_messages=messages)


def validate_greeting_only(
    raw: str,
    frozen: dict[str, Any],
    short_to_uuid: dict[str, str] | None = None,
) -> GreetingChoice:
    """Validate independent job-greeting-v2 JSON response and map short evidence IDs back to canonical UUIDs."""
    text_body = (raw or "").strip()
    fence = re.fullmatch(r"```(?:json)?\s*\n?(.*?)\n?```", text_body, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        text_body = fence.group(1).strip()
    try:
        parsed = json.loads(text_body, object_pairs_hook=_duplicate_reject_pairs)
    except ValueError as exc:
        code = "DUPLICATE_JSON_KEY" if str(exc) == "DUPLICATE_JSON_KEY" else "INVALID_JSON"
        raise ContractError(
            [code],
            error_messages=["输出必须是单个合法闭合 JSON 对象，不能含重复键或多余解释文字。"],
        ) from exc
    if not isinstance(parsed, dict) or set(parsed) != {"schema_version", "text", "evidence_ids"}:
        raise ContractError(
            ["CLOSED_SCHEMA_VIOLATION"],
            error_messages=[
                f'顶层必须且只能包含 schema_version（固定 "{GREETING_OUTPUT_SCHEMA_VERSION}"）、text 与 evidence_ids 三键。'
            ],
        )
    if parsed.get("schema_version") != GREETING_OUTPUT_SCHEMA_VERSION:
        raise ContractError(
            ["CLOSED_SCHEMA_VIOLATION"],
            error_messages=[f'schema_version 必须固定为 "{GREETING_OUTPUT_SCHEMA_VERSION}"。'],
        )
    try:
        choice = GreetingOnlyChoice.model_validate(parsed)
    except ValidationError as exc:
        raise ContractError(
            ["GREETING_SCHEMA_INVALID"],
            [{"path": ["greeting", *error["loc"]], "type": error["type"]} for error in exc.errors(include_input=False)],
            ["text 须为非空字符串，evidence_ids 须为 1–3 个输入候选事实短序号。"],
        ) from exc

    text_clean = choice.text.strip()
    if not text_clean:
        raise ContractError(["GREETING_SCHEMA_INVALID"], error_messages=["text 不能为空白。"])

    mapped_ids: list[str] = []
    evidence_map = evidence_index(frozen["candidate_facts"])
    short_map = short_to_uuid or {}
    for eid in choice.evidence_ids:
        canonical = short_map.get(eid, eid)
        if canonical not in evidence_map:
            raise ContractError(
                ["GREETING_EVIDENCE_INVALID"],
                error_messages=[f"evidence_ids 中的「{eid}」不是有效事实叶子条目短序号，请从 candidate_facts 中真实选取 1–3 个。"],
            )
        mapped_ids.append(canonical)
    if _duplicates(mapped_ids):
        raise ContractError(["GREETING_EVIDENCE_INVALID"], error_messages=["evidence_ids 不能包含重复事实条目。"])

    safety_issues = greeting_safety_issues(text_clean, allowed_urls=extract_user_allowed_urls(frozen))
    if safety_issues:
        raise ContractError(
            sorted({code for code, _ in safety_issues}),
            error_messages=[msg for _, msg in safety_issues],
        )

    try:
        validate_greeting_evidence(text_clean, mapped_ids, frozen["candidate_facts"])
    except ContractError as exc:
        msg_map = {
            "GREETING_EVIDENCE_REQUIRED": "evidence_ids 至少需提供 1 个真实事实条目。",
            "GREETING_EVIDENCE_INVALID": "evidence_ids 必须对应输入中的真实事实条目且不得重复。",
            "GREETING_EVIDENCE_TEXT_MISSING": "正文未体现所引用 evidence_ids 的真实事实内容，请写明具体实战或交付内容。",
            "GREETING_EXPLICIT_CONTRADICTION": "正文包含事实依据中未出现的精通/年限宣称，请改回已有真实表述。",
        }
        raise ContractError(
            exc.codes,
            error_messages=[msg_map.get(code, code) for code in exc.codes],
        ) from None
    return GreetingChoice(text=text_clean, evidence_ids=mapped_ids)


def greeting_review(text: str, *, allowed_urls: set[str] | None = None) -> tuple[str, list[str]]:
    warnings: list[str] = []
    if len(text) < 55 or len(text) > 120:
        warnings.append("LENGTH_OUTSIDE_SUGGESTION")
    if greeting_safety_issues(text, allowed_urls=allowed_urls):
        return "needs_edit", warnings + ["MANUAL_REVIEW_REQUIRED"]
    return "ready", warnings
