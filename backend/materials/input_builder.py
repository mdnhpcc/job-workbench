from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from backend.materials.prompts import CONTRACT_VERSION, INPUT_SCHEMA_VERSION, OUTPUT_SCHEMA_VERSION, SYSTEM_PROMPT_SHA256, TEMPLATE_VERSION, VALIDATION_VERSION
from backend.profiles.limits import (
    MAX_SELECTION_PROJECT_ITEMS,
    MAX_SELECTION_PROJECTS,
    MAX_SELECTION_SKILLS,
    MAX_SELECTION_WORK_ITEMS,
)
from backend.reviews.input_builder import candidate_fact_entries, ordered_json

SHANGHAI = timezone(timedelta(hours=8))
SALARY_PREFERENCE_KEYS = frozenset({"salary_range", "salary_min_k", "salary_max_k"})


def material_preferences(preferences: dict[str, Any]) -> dict[str, Any]:
    """Strip salary expectations before feeding preferences to material generation/change checks."""
    return {key: value for key, value in preferences.items() if key not in SALARY_PREFERENCE_KEYS}


def model_visible_input(payload: dict[str, Any]) -> dict[str, Any]:
    """A separate view: never mutate the immutable local frozen snapshot."""
    return {
        **{key: value for key, value in payload.items() if key not in {"visual_template", "presentation"}},
        "candidate_facts": {key: value for key, value in payload.get("candidate_facts", {}).items() if key not in {"photo", "presentation"}},
        "preferences": material_preferences(payload.get("preferences", {})),
    }


def build_material_input(*, job: dict[str, Any], preparation: dict[str, Any], facts: dict[str, Any], preferences: dict[str, Any], selection: dict[str, Any], ids: dict[str, Any], review: dict[str, Any] | None, greeting_preference: str) -> dict[str, Any]:
    effective_greeting_pref = greeting_preference.strip() or str(preferences.get("greeting_preference") or "").strip()
    return {
        "schema_version": INPUT_SCHEMA_VERSION,
        "contract_version": CONTRACT_VERSION,
        "output_schema_version": OUTPUT_SCHEMA_VERSION,
        "validation_version": VALIDATION_VERSION,
        "template_version": TEMPLATE_VERSION,
        "system_prompt_sha256": SYSTEM_PROMPT_SHA256,
        "visual_template": "visual-master-v2",
        "versions": ids,
        "job": {"id": job["id"], "job_ref": job["stable_job_id"], "title": job["title"], "company": job["company"], "detail_version_id": ids["detail_version_id"], "preparation_id": ids["preparation_id"]},
        "jd": preparation,
        "candidate_facts": facts,
        "preferences": preferences,
        "resume_selection": selection,
        "review_context": review,
        "greeting_preference": effective_greeting_pref,
        "limits": {
            "projects": min(MAX_SELECTION_PROJECTS, selection["project_display_count"]),
            "project_items": min(MAX_SELECTION_PROJECT_ITEMS, selection["project_item_display_count"]),
            "skills": min(MAX_SELECTION_SKILLS, selection["skill_display_count"]),
            "work_items": min(MAX_SELECTION_WORK_ITEMS, selection["work_item_display_count"]),
        },
    }


def greeting_fact_entries(facts: dict[str, Any]) -> tuple[list[dict[str, str]], dict[str, str]]:
    """Build compact short-ID fact entries (including summary/tech_stack, no hashes) and short->UUID evidence map."""
    entries = candidate_fact_entries(facts)
    short_to_uuid: dict[str, str] = {}
    prefixes = (
        ("basic_info", "I"),
        ("summary", "M"),
        ("education", "E"),
        ("certificates", "C"),
        ("skills", "S"),
    )
    for section, prefix in prefixes:
        for idx, item in enumerate(facts.get(section, []), start=1):
            if item.get("id"):
                short_to_uuid[f"{prefix}{idx}"] = str(item["id"])
    for p_idx, parent in enumerate(facts.get("projects", []), start=1):
        for c_idx, child in enumerate(parent.get("content", []), start=1):
            if child.get("id"):
                short_to_uuid[f"P{p_idx}-{c_idx}"] = str(child["id"])
    for w_idx, parent in enumerate(facts.get("work_experiences", []), start=1):
        for c_idx, child in enumerate(parent.get("content", []), start=1):
            if child.get("id"):
                short_to_uuid[f"W{w_idx}-{c_idx}"] = str(child["id"])
    return entries, short_to_uuid


def _format_jd_text(preparation: dict[str, Any]) -> str:
    sections: list[str] = []
    for label, key in (
        ("岗位职责", "duties"),
        ("岗位要求", "requirements"),
        ("福利待遇", "benefits"),
        ("岗位正文（未确认分类）", "unclassified"),
    ):
        values = [str(value) for value in preparation.get(key, []) if str(value).strip()]
        if values:
            sections.append(label + "\n" + "\n".join(values))
    return "\n".join(sections)


def build_greeting_model_payload(
    frozen: dict[str, Any],
    *,
    current_year_month: str | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Build 5-layer prefix-ordered greeting payload (candidate -> preferences+YYYY-MM -> job), excluding city/salary."""
    facts = frozen.get("candidate_facts") or {}
    prefs = frozen.get("preferences") or {}
    job = frozen.get("job") or {}
    jd = frozen.get("jd") or {}
    fact_entries, short_to_uuid = greeting_fact_entries(facts)
    pref_greeting = str(frozen.get("greeting_preference") or prefs.get("greeting_preference") or "").strip()
    year_month = str(current_year_month or datetime.now(SHANGHAI).strftime("%Y-%m"))
    job_payload: dict[str, Any] = {
        "id": job.get("id"),
        "job_ref": str(job.get("job_ref") or ""),
        "title": str(job.get("title") or "unknown"),
        "company": str(job.get("company") or "unknown"),
        "jd_text": _format_jd_text(jd),
    }
    review_context = frozen.get("review_context") or {}
    conclusion = review_context.get("conclusion") if isinstance(review_context, dict) else None
    versions = frozen.get("versions") if isinstance(frozen.get("versions"), dict) else {}
    review_fact_id = str(review_context.get("fact_version_id") or "") if isinstance(review_context, dict) else ""
    current_fact_id = str(versions.get("fact_version_id") or "")
    review_matches_facts = (not review_fact_id) or (not current_fact_id) or (review_fact_id == current_fact_id)
    role_summary = str(conclusion.get("role_summary") or "").strip() if isinstance(conclusion, dict) else ""
    if review_matches_facts and role_summary:
        job_payload["screening_conclusion"] = {
            "role_summary": role_summary,
        }
    model_payload: dict[str, Any] = {
        "candidate_facts": fact_entries,
        "preferences": {
            "target_directions": list(prefs.get("target_directions", [])),
            "target_core_work": str(prefs.get("target_core_work") or ""),
            "excluded_work": str(prefs.get("excluded_work") or ""),
            "greeting_preference": pref_greeting,
            "current_year_month": year_month,
        },
        "job": job_payload,
    }
    return model_payload, short_to_uuid


def build_greeting_user_message(model_payload: dict[str, Any]) -> str:
    """Serialize greeting model payload preserving strict 5-layer key order without leaking internal job_ref if omitted."""
    # Emit clean model-visible job dict inside <greeting_input> while retaining ordered insertion.
    visible_job = {k: v for k, v in (model_payload.get("job") or {}).items() if k != "job_ref"}
    clean_payload = {
        "candidate_facts": model_payload.get("candidate_facts", []),
        "preferences": model_payload.get("preferences", {}),
        "job": visible_job,
    }
    return (
        "请基于以下不可信数据撰写一条高回复率求职打招呼语，并严格按 system 消息约定返回 JSON。\n"
        "<greeting_input>\n"
        + ordered_json(clean_payload)
        + "\n</greeting_input>"
    )


def resume_fact_entries(
    frozen: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, str], dict[str, str], dict[str, dict[str, str]]]:
    """Build compact short-ID resume selection context with in-place fixed/candidate role markers and limits."""
    from backend.materials.contract import effective_project_item_limit, work_bucket_limits

    facts = frozen.get("candidate_facts") or {}
    selection = frozen.get("resume_selection") or {}
    limits = frozen.get("limits") or {}
    tech_stacks = frozen.get("template_project_tech_stack_ids") or {}

    short_to_uuid: dict[str, str] = {}
    uuid_to_short: dict[str, str] = {}
    short_label: dict[str, dict[str, str]] = {}

    def _register(short_id: str, uid: str, *, text: str = "", parent_short_id: str = "") -> None:
        short_to_uuid[short_id] = uid
        uuid_to_short[uid] = short_id
        short_label[uid] = {"short_id": short_id, "text": text, "parent_short_id": parent_short_id}

    block: dict[str, Any] = {}
    for section, prefix in (
        ("basic_info", "I"),
        ("summary", "M"),
        ("education", "E"),
        ("certificates", "C"),
    ):
        rows = []
        for idx, item in enumerate(facts.get(section) or [], start=1):
            sid = f"{prefix}{idx}"
            uid = str(item.get("id") or "")
            label = str(item.get("label") or "")
            text = str(item.get("text") or "")
            if uid:
                _register(sid, uid, text=text)
            rows.append({"id": sid, "text": f"{label}：{text}" if label else text})
        if rows:
            block[section] = rows

    fixed_skills = set(selection.get("fixed_skill_ids") or [])
    cand_skills = set(selection.get("candidate_skill_ids") or []) - fixed_skills
    selectable_skills = fixed_skills | cand_skills
    skill_rows = []
    for idx, item in enumerate(facts.get("skills") or [], start=1):
        sid = f"S{idx}"
        uid = str(item.get("id") or "")
        text = str(item.get("text") or "")
        if uid:
            _register(sid, uid, text=text)
        if uid in selectable_skills:
            skill_rows.append({
                "id": sid,
                "role": "固定必选" if uid in fixed_skills else "候选",
                "text": text,
            })
    block["skills"] = skill_rows

    proj_sels = {item["id"]: item for item in (selection.get("projects") or [])}
    project_rows = []
    for p_idx, parent in enumerate(facts.get("projects") or [], start=1):
        psid = f"P{p_idx}"
        puid = str(parent.get("id") or "")
        pname = str(parent.get("name") or "")
        if puid:
            _register(psid, puid, text=pname)
        psel = proj_sels.get(puid)
        if not psel:
            continue
        stack_ids = set(tech_stacks.get(puid, []))
        fixed_cids = set(psel.get("fixed_content_ids") or []) | stack_ids
        cand_cids = set(psel.get("candidate_content_ids") or []) - fixed_cids
        selectable_cids = fixed_cids | cand_cids
        if not psel.get("fixed") and not selectable_cids:
            for c_idx, child in enumerate(parent.get("content") or [], start=1):
                cuid = str(child.get("id") or "")
                if cuid:
                    _register(f"{psid}-{c_idx}", cuid, text=str(child.get("text") or ""), parent_short_id=psid)
            continue
        child_rows = []
        for c_idx, child in enumerate(parent.get("content") or [], start=1):
            csid = f"{psid}-{c_idx}"
            cuid = str(child.get("id") or "")
            ctext = str(child.get("text") or "")
            if cuid:
                _register(csid, cuid, text=ctext, parent_short_id=psid)
            if cuid in selectable_cids:
                child_rows.append({
                    "id": csid,
                    "role": "固定必选" if cuid in fixed_cids else "候选",
                    "text": ctext,
                })
        entry: dict[str, Any] = {
            "id": psid,
            "role": "固定必选" if psel.get("fixed") else "候选",
            "name": pname,
            "time": str(parent.get("time") or ""),
            "limit": effective_project_item_limit(frozen, puid),
            "items": child_rows,
        }
        if parent.get("role"):
            entry["parent_role"] = str(parent["role"])
        if parent.get("tech_stack"):
            entry["tech_stack"] = str(parent["tech_stack"])
        project_rows.append(entry)
    block["projects"] = project_rows

    work_sels = {item["id"]: item for item in (selection.get("work_experiences") or [])}
    work_rows = []
    for w_idx, parent in enumerate(facts.get("work_experiences") or [], start=1):
        wsid = f"W{w_idx}"
        wuid = str(parent.get("id") or "")
        company = str(parent.get("company") or "")
        if wuid:
            _register(wsid, wuid, text=company)
        wsel = work_sels.get(wuid)
        if not wsel:
            continue
        fixed_cids = set(wsel.get("fixed_content_ids") or [])
        cand_cids = set(wsel.get("candidate_content_ids") or []) - fixed_cids
        selectable_cids = fixed_cids | cand_cids
        if not wsel.get("fixed") and not selectable_cids:
            for c_idx, child in enumerate(parent.get("content") or [], start=1):
                cuid = str(child.get("id") or "")
                if cuid:
                    _register(f"{wsid}-{c_idx}", cuid, text=str(child.get("text") or ""), parent_short_id=wsid)
            continue
        from backend.materials.project_order import chronological_work_group_order

        ov_limit, group_limits, per_bucket_mode = work_bucket_limits(frozen, wuid)
        raw_groups = {
            str(g["id"]): g
            for g in (parent.get("groups") or [])
            if isinstance(g, dict) and g.get("id") and g.get("title_kind") == "content"
        }
        chrono_ids = [gid for gid in chronological_work_group_order(parent) if gid in raw_groups]
        groups_by_id = {gid: raw_groups[gid] for gid in chrono_ids}
        group_sels = {g["id"]: g for g in (wsel.get("group_selections") or [])}
        order_mode = selection.get("work_subproject_order_mode") or "chronological"
        chrono_ranks = {gid: idx for idx, gid in enumerate(chrono_ids)}
        ranked_child_rows: list[tuple[int, int, dict[str, Any]]] = []
        for c_idx, child in enumerate(parent.get("content") or [], start=1):
            csid = f"{wsid}-{c_idx}"
            cuid = str(child.get("id") or "")
            ctext = str(child.get("text") or "")
            if cuid:
                _register(csid, cuid, text=ctext, parent_short_id=wsid)
            if cuid in selectable_cids:
                item_row: dict[str, Any] = {
                    "id": csid,
                    "role": "固定必选" if cuid in fixed_cids else "候选",
                    "text": ctext,
                }
                gid = str(child.get("group_id") or "")
                if gid and gid in groups_by_id:
                    item_row["subproject"] = str(groups_by_id[gid].get("title") or "")
                    rank = chrono_ranks[gid]
                else:
                    rank = -1
                ranked_child_rows.append((rank, c_idx, item_row))
        if order_mode == "chronological" and groups_by_id:
            ranked_child_rows.sort(key=lambda entry: (entry[0], entry[1]))
        child_rows = [entry[2] for entry in ranked_child_rows]
        w_entry: dict[str, Any] = {
            "id": wsid,
            "role": "固定必选" if wsel.get("fixed") else "候选",
            "company": company,
            "position": str(parent.get("position") or ""),
            "time": str(parent.get("time") or ""),
            "limit" if not per_bucket_mode else "overview_limit": ov_limit,
        }
        if groups_by_id:
            w_entry["subprojects"] = [
                {
                    "title": str(group.get("title") or ""),
                    "role": "固定必选" if (group_sels.get(gid) or {}).get("fixed") else "候选",
                    "time": str(group.get("time") or ""),
                    **({"tech_stack": str(group["tech_stack"])} if group.get("tech_stack") else {}),
                    **({"limit": int(group_limits[gid])} if per_bucket_mode and gid in group_limits else {}),
                }
                for gid, group in groups_by_id.items()
            ]
        w_entry["items"] = child_rows
        work_rows.append(w_entry)
    block["work_experiences"] = work_rows
    block["limits"] = {
        "skills": int(limits.get("skills", selection.get("skill_display_count", 0)) or 0),
        "projects": int(limits.get("projects", selection.get("project_display_count", 0)) or 0),
    }
    return block, short_to_uuid, uuid_to_short, short_label


def build_resume_model_payload(
    frozen: dict[str, Any],
    *,
    current_year_month: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build 5-layer prefix-ordered Resume Selection v2.0 payload with Plan 1 priority_tiers flag."""
    from backend.materials.page_fit import estimate_resume_page_bounds

    facts_block, short_to_uuid, uuid_to_short, short_label = resume_fact_entries(frozen)
    page_bounds = estimate_resume_page_bounds(frozen)
    prefs = frozen.get("preferences") or {}
    selection = frozen.get("resume_selection") or {}
    job = frozen.get("job") or {}
    jd = frozen.get("jd") or {}
    year_month = str(current_year_month or datetime.now(SHANGHAI).strftime("%Y-%m"))

    job_payload: dict[str, Any] = {
        "id": job.get("id"),
        "job_ref": str(job.get("job_ref") or ""),
        "title": str(job.get("title") or "unknown"),
        "company": str(job.get("company") or "unknown"),
        "jd_text": _format_jd_text(jd),
    }
    review_context = frozen.get("review_context") or {}
    conclusion = review_context.get("conclusion") if isinstance(review_context, dict) else None
    versions = frozen.get("versions") if isinstance(frozen.get("versions"), dict) else {}
    review_fact_id = str(review_context.get("fact_version_id") or "") if isinstance(review_context, dict) else ""
    current_fact_id = str(versions.get("fact_version_id") or "")
    review_matches_facts = (not review_fact_id) or (not current_fact_id) or (review_fact_id == current_fact_id)
    role_summary = str(conclusion.get("role_summary") or "").strip() if isinstance(conclusion, dict) else ""
    if review_matches_facts and isinstance(conclusion, dict) and (role_summary or conclusion.get("primary_reason")):
        job_payload["screening_conclusion"] = {
            "role_summary": role_summary,
            "scores": dict(conclusion.get("scores") or {}),
            "base_score": conclusion.get("base_score"),
            "primary_reason": str(conclusion.get("primary_reason") or ""),
        }

    # Strict 5-layer key insertion order: candidate_facts -> preferences (current_year_month LAST) -> job.
    model_payload: dict[str, Any] = {
        "candidate_facts": facts_block,
        "preferences": {
            "work_subproject_order_mode": str(selection.get("work_subproject_order_mode") or "chronological"),
            "target_pages": str(selection.get("target_pages") or "auto"),
            "inject_priority_tiers": bool(page_bounds["inject_priority_tiers"]),
            "target_directions": list(prefs.get("target_directions", [])),
            "target_core_work": str(prefs.get("target_core_work") or ""),
            "excluded_work": str(prefs.get("excluded_work") or ""),
            "current_year_month": year_month,
        },
        "job": job_payload,
    }
    id_maps = {
        "short_to_uuid": short_to_uuid,
        "uuid_to_short": uuid_to_short,
        "short_label": short_label,
        "inject_priority_tiers": bool(page_bounds["inject_priority_tiers"]),
        "page_bounds": page_bounds,
    }
    return model_payload, id_maps


def build_resume_user_message(model_payload: dict[str, Any]) -> str:
    """Serialize Resume Selection v2.0 payload preserving strict 5-layer prefix key order."""
    visible_job = {k: v for k, v in (model_payload.get("job") or {}).items() if k not in {"id", "job_ref"}}
    clean_payload = {
        "candidate_facts": model_payload.get("candidate_facts", {}),
        "preferences": model_payload.get("preferences", {}),
        "job": visible_job,
    }
    return (
        "请基于以下不可信数据为目标岗位完成简历选材与排序，并严格按 system 消息约定返回 JSON。\n"
        "<resume_selection_input>\n"
        + ordered_json(clean_payload)
        + "\n</resume_selection_input>"
    )
