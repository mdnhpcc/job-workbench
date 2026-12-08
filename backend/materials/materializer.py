from __future__ import annotations

from typing import Any

from backend.materials.contract import ResumeChoice, fact_index, _validate_resume
from backend.materials.project_order import normalize_project_order
from backend.profiles.schemas import DEFAULT_SECTION_ORDER, validate_section_order


def materialize_resume(frozen: dict[str, Any], choice: ResumeChoice) -> dict[str, Any]:
    facts = frozen["candidate_facts"]; indexed, _ = fact_index(facts)
    project_map = {item["id"]: item for item in facts.get("projects", [])}
    work_map = {item["id"]: item for item in facts.get("work_experiences", [])}
    def body(source, ids):
        value = {"content": [{"id": identifier, "text": indexed[identifier]["text"], **({"group_id": indexed[identifier]["group_id"]} if indexed[identifier].get("group_id") else {})} for identifier in ids]}
        if source.get("groups"):
            value["groups"] = [
                {
                    "id": group["id"],
                    "title": group["title"],
                    **({"title_kind": group["title_kind"]} if group.get("title_kind") is not None else {}),
                    **({"time": group["time"]} if group.get("time") else {}),
                    **({"tech_stack": group["tech_stack"]} if group.get("tech_stack") else {}),
                }
                for group in source["groups"]
            ]
        return value
    projects=[]
    for parent_id in choice.project_ids:
        source=project_map[parent_id]
        project_entry={key:source[key] for key in ("id","name","role","time")} | body(source, choice.project_content_ids[parent_id])
        if source.get("tech_stack"):
            project_entry["tech_stack"]=source["tech_stack"]
        projects.append(project_entry)
    works=[]
    for source in facts.get("work_experiences", []):
        ids=choice.work_content_ids.get(source["id"], [])
        if ids or frozen.get("resume_flow") == "general-v1" and source["id"] in choice.work_content_ids:
            works.append({key:source[key] for key in ("id","company","position","time")} | body(source, ids))
    basic_info=[
        {
            "id": x["id"],
            "label": x["label"],
            "text": x["text"],
            **({"show_in_header": True} if x.get("show_in_header") else {}),
        }
        for x in facts.get("basic_info",[])
    ]
    content={"basic_info":basic_info,"skills":[{"id":x,"text":indexed[x]["text"]} for x in choice.skill_ids],"work_experiences":works,"projects":projects,"education":[{"id":x["id"],"text":x["text"]} for x in facts.get("education",[])],"certificates":[{"id":x["id"],"text":x["text"]} for x in facts.get("certificates",[])]}
    if frozen.get("resume_flow") == "general-v1":
        content["template_flow"]="general-v1"
        content["summary"]=[{"id":x["id"],"text":x["text"]} for x in facts.get("summary",[])]
        content["project_tech_stack_ids"]=frozen.get("template_project_tech_stack_ids",{})
        if facts.get("work_section_title"):
            content["work_section_title"]=facts["work_section_title"]
        if frozen.get("visual_template") in {"visual-master-v1","visual-master-v2"}:
            content["visual_template"]=frozen["visual_template"]
            content["display_soft_wrap_ids"]=[identifier for identifier,item in indexed.items() if item.get("source",{}).get("kind")=="pdf" and "text" in item]
        if facts.get("presentation"):
            content["presentation"]=facts["presentation"]
        if facts.get("photo"):
            content["photo"]=facts["photo"]
    raw_order = facts.get("section_order")
    if raw_order is not None and tuple(raw_order) != DEFAULT_SECTION_ORDER:
        content["section_order"] = list(raw_order)
    return normalize_project_order(content,frozen)


def content_choice(content: dict[str, Any]) -> ResumeChoice:
    return ResumeChoice(project_ids=[p["id"] for p in content.get("projects",[])],
        project_content_ids={p["id"]:[item["id"] for item in p["content"]] for p in content.get("projects",[])},
        skill_ids=[item["id"] for item in content.get("skills",[])],
        work_content_ids={p["id"]:[item["id"] for item in p["content"]] for p in content.get("work_experiences",[])})


def assert_verbatim(content: dict[str, Any], frozen: dict[str, Any]) -> None:
    raw_order = content.get("section_order")
    if raw_order is not None:
        if not isinstance(raw_order, list) or any(not isinstance(item, str) for item in raw_order):
            raise ValueError("INVALID_SECTION_ORDER")
        validate_section_order(raw_order)
    if frozen.get("resume_flow") == "general-v1":
        choice=content_choice(content)
        _validate_resume(choice,frozen)
        expected = materialize_resume(frozen, choice)
        expected_cmp = {key: val for key, val in expected.items() if key != "section_order"}
        actual_cmp = {key: val for key, val in content.items() if key != "section_order"}
        if expected_cmp != actual_cmp:
            raise ValueError("RESUME_TEXT_NOT_VERBATIM")
        return
    indexed,_=fact_index(frozen["candidate_facts"])
    for section in ("skills","summary","education","certificates"):
        for item in content.get(section,[]):
            if item["text"] != indexed[item["id"]]["text"]: raise ValueError("RESUME_TEXT_NOT_VERBATIM")
    for section in ("projects","work_experiences"):
        for parent in content.get(section,[]):
            for item in parent["content"]:
                if item["text"] != indexed[item["id"]]["text"]: raise ValueError("RESUME_TEXT_NOT_VERBATIM")
