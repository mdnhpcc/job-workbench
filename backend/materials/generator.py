from __future__ import annotations

import json
import re
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Protocol

from backend.materials.prompts import GREETING_OUTPUT_SCHEMA_VERSION, OUTPUT_SCHEMA_VERSION, PROMPT_READABLE_VERSION
from backend.model_provider import DeepSeekJSONProvider, invoke_provider
from backend.platforms import is_offline_fixture_job
from backend.profiles.schemas import canonical_json


@dataclass(frozen=True)
class MaterialInvocation:
    system_prompt: str
    user_prompt: str
    material_input: dict[str, Any]
    correction_prompt: str | None = None
    reasoning_effort: str = "low"
    thinking_enabled: bool = True
    prompt_version: str = PROMPT_READABLE_VERSION
    flags: dict[str, Any] | None = None
    ref_id: str = ""
    attempt: int = 1
    stage: str = "material"
    ingest_mode: str = ""


class MaterialAdapter(Protocol):
    def generate(self, request: MaterialInvocation) -> str: ...


class DeepSeekMaterialAdapter:
    def __init__(self, provider: DeepSeekJSONProvider):
        self.provider = provider

    def generate(self, request: MaterialInvocation) -> str:
        effort = "low" if request.correction_prompt is not None else request.reasoning_effort
        ref_id = request.ref_id or str(request.material_input.get("job", {}).get("job_ref", ""))
        return invoke_provider(
            self.provider,
            request.system_prompt,
            request.user_prompt,
            request.correction_prompt,
            reasoning_effort=effort,
            thinking_enabled=request.thinking_enabled,
            stage=request.stage,
            prompt_version=request.prompt_version,
            flags=request.flags,
            ref_id=ref_id,
            attempt=request.attempt,
        )


class DisabledMaterialAdapter:
    def generate(self, request: MaterialInvocation) -> str:
        raise RuntimeError("MODEL_MODE_DISABLED")


class FixtureMaterialAdapter:
    """Deterministic offline adapter; accepts only explicit synthetic fixture jobs."""
    def generate(self, request: MaterialInvocation) -> str:
        data = request.material_input
        job = data["job"]
        job_ref = str(job.get("job_ref") or "")
        company = str(job.get("company") or "")
        jd_text = str(job.get("jd_text") or "")
        if not is_offline_fixture_job(
            job_ref=job_ref,
            company=company,
            jd_text=jd_text,
            ingest_mode=request.ingest_mode,
        ):
            raise RuntimeError("FAKE_MATERIAL_FIXTURE_REQUIRED")
        if request.stage == "greeting":
            entries = list(data.get("candidate_facts") or [])
            chosen = next(
                (entry for entry in entries if entry.get("kind") in {"skills", "projects_content", "work_experiences_content"} and str(entry.get("text") or "").strip()),
                None,
            ) or next(
                (entry for entry in entries if entry.get("kind") in {"summary", "basic_info", "education", "certificates"} and str(entry.get("text") or "").strip()),
                None,
            )
            if chosen is None:
                raise RuntimeError("GREETING_EVIDENCE_REQUIRED")
            eid = str(chosen["id"])
            ev_text = str(chosen["text"]).strip()
            clean_ev = re.sub(r"https?://\S+", "", ev_text)[:36].strip()
            pref_hint = str((data.get("preferences") or {}).get("greeting_preference") or "").strip()
            hook = "您好，" if "您好" in pref_hint else ""
            title = str(job.get("title") or "目标岗位").strip()
            msg = f"{hook}可独立承担{title[:10]}。曾在实战中{clean_ev}，能快速对齐团队主力交付节奏。方便具体聊聊该岗位的核心需求吗？"
            if len(msg) < 58:
                msg = f"{msg[:-1]}并沟通近期研发重点？"
            return canonical_json({"schema_version": GREETING_OUTPUT_SCHEMA_VERSION, "text": msg, "evidence_ids": [eid]})
        facts = data.get("candidate_facts") or {}
        prefs = data.get("preferences") or {}
        limits = facts.get("limits") or {}
        jd_tokens: set[str] = set()
        for text_val in [job.get("title", ""), job.get("jd_text", "")]:
            for tok in re.findall(r"[A-Za-z0-9+#._-]{2,}|[\u4e00-\u9fff]{2,}", str(text_val)):
                low = tok.lower()
                jd_tokens.add(low)
                if re.fullmatch(r"[\u4e00-\u9fff]{3,}", low):
                    jd_tokens.update(low[i:i + 2] for i in range(len(low) - 1))

        skill_rows = list(facts.get("skills") or [])
        fixed_skills = [x["id"] for x in skill_rows if x.get("role") == "固定必选"]
        cand_skills = [x["id"] for x in skill_rows if x.get("role") != "固定必选"]
        skill_cap = int(limits.get("skills", len(skill_rows)))
        skills = (fixed_skills + cand_skills)[:skill_cap]

        proj_rows = list(facts.get("projects") or [])
        proj_cap = int(limits.get("projects", len(proj_rows)))
        fixed_projs = [p for p in proj_rows if p.get("role") == "固定必选"]
        cand_projs = [p for p in proj_rows if p.get("role") != "固定必选"]
        selected_projs = (fixed_projs + cand_projs)[:proj_cap]
        project_ids: list[str] = []
        project_content: dict[str, list[str]] = {}
        non_fixed_chosen: list[str] = [sid for sid in skills if sid not in fixed_skills]

        fixed_roles = {"固定必选", "入选该项时必带"}
        for proj in selected_projs:
            items = list(proj.get("items") or [])
            req = [x["id"] for x in items if x.get("role") in fixed_roles]
            cand = [x["id"] for x in items if x.get("role") not in fixed_roles]
            plimit = int(proj.get("limit", len(items)))
            chosen = (req + cand)[:plimit]
            project_ids.append(proj["id"])
            project_content[proj["id"]] = chosen
            for cid in chosen:
                if cid not in req:
                    non_fixed_chosen.append(cid)

        work_rows = list(facts.get("work_experiences") or [])
        order_mode = str(prefs.get("work_subproject_order_mode") or "chronological")
        work_content: dict[str, list[str]] = {}
        for work in work_rows:
            items = list(work.get("items") or [])
            req = [x["id"] for x in items if x.get("role") in fixed_roles]
            cand = [x["id"] for x in items if x.get("role") not in fixed_roles]
            subprojects = work.get("subprojects") or []
            per_bucket = bool(subprojects) and "limit" not in work
            if not subprojects:
                wlimit = int(work.get("limit", len(items)))
                chosen = (req + cand)[:wlimit]
                if work.get("role") == "固定必选" or chosen:
                    work_content[work["id"]] = chosen
                    for cid in chosen:
                        if cid not in req:
                            non_fixed_chosen.append(cid)
            elif not per_bucket:
                wlimit = int(work.get("limit", len(items)))
                sp_titles = [sp["title"] for sp in subprojects]
                rank_map: dict[str, int] = {"": -1}
                for idx, title in enumerate(sp_titles):
                    rank_map[title] = idx
                ordered_pool = sorted(
                    [*req, *cand],
                    key=lambda cid: (
                        0 if cid in req else 1,
                        rank_map.get(str(next((x.get("subproject") or "" for x in items if x["id"] == cid), "")), len(sp_titles)),
                    ),
                )
                chosen = ordered_pool[:wlimit]
                chosen.sort(
                    key=lambda cid: rank_map.get(str(next((x.get("subproject") or "" for x in items if x["id"] == cid), "")), len(sp_titles))
                )
                if work.get("role") == "固定必选" or chosen:
                    work_content[work["id"]] = chosen
                    for cid in chosen:
                        if cid not in req:
                            non_fixed_chosen.append(cid)
            else:
                ov_items = [x for x in items if not x.get("subproject")]
                ov_limit = int(work.get("overview_limit", len(ov_items)))
                ov_req = [x["id"] for x in ov_items if x.get("role") in fixed_roles]
                ov_cand = [x["id"] for x in ov_items if x.get("role") not in fixed_roles]
                chosen_ov = (ov_req + ov_cand)[:ov_limit]

                sp_map = {sp["title"]: sp for sp in subprojects}
                ordered_titles = [sp["title"] for sp in subprojects]
                if order_mode == "relevance":
                    scored: list[tuple[int, int, str]] = []
                    for idx, title in enumerate(ordered_titles):
                        sp = sp_map[title]
                        blob = " ".join([
                            title,
                            str(sp.get("tech_stack") or ""),
                            *(str(x.get("text") or "") for x in items if x.get("subproject") == title),
                        ]).lower()
                        score = sum(1 for tok in jd_tokens if tok in blob)
                        scored.append((-score, idx, title))
                    scored.sort()
                    ordered_titles = [t for _, _, t in scored]

                chosen_all = list(chosen_ov)
                for title in ordered_titles:
                    sp = sp_map[title]
                    sp_items = [x for x in items if x.get("subproject") == title]
                    slimit = int(sp.get("limit", len(sp_items)))
                    sp_req = [x["id"] for x in sp_items if x.get("role") in fixed_roles]
                    sp_cand = [x["id"] for x in sp_items if x.get("role") not in fixed_roles]
                    chosen_all.extend((sp_req + sp_cand)[:slimit])

                if work.get("role") == "固定必选" or chosen_all:
                    work_content[work["id"]] = chosen_all
                    for cid in chosen_all:
                        if cid not in req:
                            non_fixed_chosen.append(cid)

        result: dict[str, Any] = {
            "schema_version": OUTPUT_SCHEMA_VERSION,
            "project_ids": project_ids,
            "project_content_ids": project_content,
            "skill_ids": skills,
            "work_content_ids": work_content,
        }
        flags = request.flags or {}
        if flags.get("inject_priority_tiers") or prefs.get("inject_priority_tiers"):
            n = len(non_fixed_chosen)
            high_cut = max(0, n // 3)
            med_cut = max(high_cut, (2 * n) // 3)
            result["priority_tiers"] = {
                "high": non_fixed_chosen[:high_cut],
                "medium": non_fixed_chosen[high_cut:med_cut],
                "low": non_fixed_chosen[med_cut:],
            }
        return canonical_json(result)
