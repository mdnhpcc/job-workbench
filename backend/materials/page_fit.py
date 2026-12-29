"""0-Token precision page-fit estimation, mild tightening, and priority-tiered pruning."""
from __future__ import annotations

import hashlib
import math
import re
import shutil
import uuid
from typing import Any

from backend.materials.contract import ResumeChoice, effective_project_item_limit, work_bucket_limits
from backend.materials.materializer import assert_verbatim, materialize_resume
from backend.materials.project_order import normalize_project_order
from backend.materials.themes import DEFAULT_RESUME_THEME_ID, resolve_theme_id
from backend.profiles.limits import (
    CANDIDATE_ENTRY_MIN_ITEMS,
    MAX_SELECTION_PROJECTS,
    MAX_SELECTION_SKILLS,
)
from backend.profiles.schemas import DEFAULT_SECTION_ORDER, active_resume_selection
from backend.runtime_paths import guarded_child


LINES_PER_PAGE = 52.0
CHARS_PER_LINE = 45.0
BULLET_GAP = 0.17
SECTION_HEADING_LINES = 2.2
_CJK_SOFT_WRAP = re.compile(
    r"(?<=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])\r?\n(?=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffefA-Za-z0-9])"
)
MILD_COMPACT_PRESET: dict[str, Any] = {
    "font_size_px": 12.0,
    "line_height": 1.32,
    "page_margin_mm": 11,
}
TIGHTENING_LADDER: tuple[dict[str, Any], ...] = (
    {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 8},
    {"font_size_px": 11.5, "line_height": 1.36, "page_margin_mm": 8},
    {"font_size_px": 11.0, "line_height": 1.32, "page_margin_mm": 8},
)


def estimate_text_lines(text: str, chars_per_line: float = CHARS_PER_LINE) -> float:
    clean = str(text or "").strip()
    if not clean:
        return 0.0
    clean = _CJK_SOFT_WRAP.sub("", clean)
    total = 0
    for part in clean.splitlines():
        visual_width = sum(0.52 if ord(ch) <= 0x7F else 1.0 for ch in part)
        total += max(1, math.ceil(visual_width / chars_per_line))
    return float(total)


def _bullet_lines(text: str) -> float:
    return estimate_text_lines(text) + BULLET_GAP


def estimate_resume_page_bounds(frozen: dict[str, Any]) -> dict[str, Any]:
    """Estimate fixed-only min_pages and full-cap max_pages cleanly on frozen inputs."""
    facts = frozen.get("candidate_facts") or {}
    selection = active_resume_selection(frozen.get("resume_selection") or {}, facts)
    limits = frozen.get("limits") or {}
    tech_stacks = frozen.get("template_project_tech_stack_ids") or {}

    min_lines = 5.5
    max_lines = 5.5

    summary_items = facts.get("summary") or []
    if summary_items:
        sum_lines = SECTION_HEADING_LINES + sum(estimate_text_lines(item.get("text", "")) for item in summary_items)
        min_lines += sum_lines
        max_lines += sum_lines

    edu_items = facts.get("education") or []
    if edu_items:
        edu_lines = SECTION_HEADING_LINES + len(edu_items) * 1.3
        min_lines += edu_lines
        max_lines += edu_lines

    cert_items = facts.get("certificates") or []
    if cert_items:
        cert_lines = SECTION_HEADING_LINES + math.ceil(len(cert_items) / 3.0) * 1.4
        min_lines += cert_lines
        max_lines += cert_lines

    skill_by_id = {item["id"]: item for item in (facts.get("skills") or [])}
    skill_cap = min(
        MAX_SELECTION_SKILLS,
        int(limits.get("skills", selection.get("skill_display_count", 0)) or 0),
    )
    fixed_skill_ids = [sid for sid in (selection.get("fixed_skill_ids") or []) if sid in skill_by_id]
    cand_skill_ids = [
        sid
        for sid in (selection.get("candidate_skill_ids") or [])
        if sid in skill_by_id and sid not in set(fixed_skill_ids)
    ]
    min_skill_count = min(len(fixed_skill_ids), skill_cap)
    max_skill_count = min(len(fixed_skill_ids) + len(cand_skill_ids), skill_cap)
    if min_skill_count > 0:
        min_lines += SECTION_HEADING_LINES + sum(
            max(1.0, estimate_text_lines(skill_by_id[sid].get("text", ""))) + BULLET_GAP
            for sid in fixed_skill_ids[:min_skill_count]
        )
    if max_skill_count > 0:
        all_skills = (fixed_skill_ids + cand_skill_ids)[:max_skill_count]
        max_lines += SECTION_HEADING_LINES + sum(
            max(1.0, estimate_text_lines(skill_by_id[sid].get("text", ""))) + BULLET_GAP
            for sid in all_skills
        )
    has_non_fixed_candidates = len(fixed_skill_ids) < skill_cap and len(cand_skill_ids) > 0

    work_sels = {item["id"]: item for item in (selection.get("work_experiences") or [])}
    min_work_lines = 0.0
    max_work_lines = 0.0
    for work in facts.get("work_experiences") or []:
        wsel = work_sels.get(work["id"])
        if not wsel:
            continue
        fixed_set = set(wsel.get("fixed_content_ids") or [])
        cand_set = set(wsel.get("candidate_content_ids") or []) - fixed_set
        ov_limit, group_limits, per_bucket_mode = work_bucket_limits(frozen, work["id"])
        groups = [g for g in (work.get("groups") or []) if g.get("title_kind") == "content"]
        group_sels = {g["id"]: g for g in (wsel.get("group_selections") or [])}
        content = work.get("content") or []

        if not per_bucket_mode:
            w_fixed = [x for x in content if x["id"] in fixed_set][:ov_limit]
            w_cand = [x for x in content if x["id"] in cand_set]
            w_all = (w_fixed + w_cand)[:ov_limit]
            if wsel.get("fixed"):
                if w_cand and len(w_fixed) < ov_limit:
                    has_non_fixed_candidates = True
                min_work_lines += 1.8 + sum(_bullet_lines(x.get("text", "")) for x in w_fixed)
                max_work_lines += 1.8 + sum(_bullet_lines(x.get("text", "")) for x in w_all)
            else:
                if w_all:
                    has_non_fixed_candidates = True
                    max_work_lines += 1.8 + sum(_bullet_lines(x.get("text", "")) for x in w_all)
            continue

        group_id_set = {g["id"] for g in groups}
        ov_items = [x for x in content if not x.get("group_id") or x.get("group_id") not in group_id_set]
        ov_fixed = [x for x in ov_items if x["id"] in fixed_set][:ov_limit]
        ov_cand = [x for x in ov_items if x["id"] in cand_set]
        ov_all = (ov_fixed + ov_cand)[:ov_limit]
        work_is_fixed = bool(wsel.get("fixed"))
        if work_is_fixed and ov_cand and len(ov_fixed) < ov_limit:
            has_non_fixed_candidates = True
        elif not work_is_fixed and ov_all:
            has_non_fixed_candidates = True

        work_min = 0.0
        if work_is_fixed:
            work_min += 1.8 + sum(_bullet_lines(x.get("text", "")) for x in ov_fixed)

        any_max_work = bool(work_is_fixed or ov_all)
        work_max = sum(_bullet_lines(x.get("text", "")) for x in ov_all)
        for group in groups:
            gid = group["id"]
            gsel = group_sels.get(gid) or {}
            glimit = int(group_limits.get(gid, 0))
            g_items = [x for x in content if x.get("group_id") == gid]
            g_fixed = [x for x in g_items if x["id"] in fixed_set][:glimit]
            g_cand = [x for x in g_items if x["id"] in cand_set]
            g_all = (g_fixed + g_cand)[:glimit]
            sub_is_fixed = bool(gsel.get("fixed"))
            if g_all and (not work_is_fixed or not sub_is_fixed):
                has_non_fixed_candidates = True
            elif g_cand and len(g_fixed) < glimit:
                has_non_fixed_candidates = True
            sub_head = 1.4 + (1.1 if group.get("tech_stack") else 0.0)
            if work_is_fixed and sub_is_fixed:
                first_cost = _bullet_lines(g_all[0].get("text", "")) if g_all else 0.0
                fixed_cost = sum(_bullet_lines(x.get("text", "")) for x in g_fixed)
                work_min += sub_head + max(fixed_cost, first_cost)
            if g_all:
                any_max_work = True
                work_max += sub_head + sum(_bullet_lines(x.get("text", "")) for x in g_all)
        if any_max_work:
            work_max += 1.8
        min_work_lines += work_min
        max_work_lines += work_max
    if min_work_lines > 0:
        min_lines += SECTION_HEADING_LINES + min_work_lines
    if max_work_lines > 0:
        max_lines += SECTION_HEADING_LINES + max_work_lines

    proj_sels = {item["id"]: item for item in (selection.get("projects") or [])}
    proj_cap = min(
        MAX_SELECTION_PROJECTS,
        int(limits.get("projects", selection.get("project_display_count", 0)) or 0),
    )
    fixed_projs: list[dict[str, Any]] = []
    cand_projs: list[dict[str, Any]] = []
    for proj in facts.get("projects") or []:
        psel = proj_sels.get(proj["id"])
        if not psel:
            continue
        if psel.get("fixed"):
            fixed_projs.append(proj)
        elif psel.get("fixed_content_ids") or psel.get("candidate_content_ids"):
            cand_projs.append(proj)

    def _project_lines(proj: dict[str, Any], fixed_only: bool) -> float:
        psel = proj_sels[proj["id"]]
        plimit = effective_project_item_limit(frozen, proj["id"])
        stack = set(tech_stacks.get(proj["id"], []))
        req = set(psel.get("fixed_content_ids") or []) | stack
        cand = set(psel.get("candidate_content_ids") or []) - req
        content = proj.get("content") or []
        req_items = [x for x in content if x["id"] in req][:plimit]
        cand_items = [x for x in content if x["id"] in cand]
        chosen = req_items if fixed_only else (req_items + cand_items)[:plimit]
        if not chosen and not psel.get("fixed"):
            return 0.0
        if fixed_only and psel.get("fixed") and not req_items and cand_items:
            chosen = cand_items[:1]
        head = 1.6 + (1.1 if proj.get("tech_stack") else 0.0)
        return head + sum(_bullet_lines(x.get("text", "")) for x in chosen)

    min_proj_items = fixed_projs[:proj_cap]
    max_proj_items = (fixed_projs + cand_projs)[:proj_cap]
    if min_proj_items:
        min_lines += SECTION_HEADING_LINES + sum(_project_lines(p, True) for p in min_proj_items)
    if max_proj_items:
        max_lines += SECTION_HEADING_LINES + sum(_project_lines(p, False) for p in max_proj_items)
    if (len(fixed_projs) < proj_cap and cand_projs):
        has_non_fixed_candidates = True
    else:
        for proj in min_proj_items:
            psel = proj_sels[proj["id"]]
            plimit = effective_project_item_limit(frozen, proj["id"])
            req = set(psel.get("fixed_content_ids") or []) | set(tech_stacks.get(proj["id"], []))
            cand = [x for x in (psel.get("candidate_content_ids") or []) if x not in req]
            if cand and len(req) < plimit:
                has_non_fixed_candidates = True
                break

    min_pages = round(min_lines / LINES_PER_PAGE, 1)
    max_pages = round(max_lines / LINES_PER_PAGE, 1)
    target_pages = str(selection.get("target_pages") or "auto")
    fixed_exceeds_target = target_pages in {"1", "2"} and min_pages > float(target_pages)
    max_exceeds_target = target_pages in {"1", "2"} and max_pages > float(target_pages)
    inject_priority_tiers = (
        target_pages in {"1", "2"}
        and (not fixed_exceeds_target)
        and max_exceeds_target
        and has_non_fixed_candidates
    )
    return {
        "target_pages": target_pages,
        "min_pages": min_pages,
        "max_pages": max_pages,
        "fixed_exceeds_target": fixed_exceeds_target,
        "max_exceeds_target": max_exceeds_target,
        "has_non_fixed_candidates": has_non_fixed_candidates,
        "inject_priority_tiers": inject_priority_tiers,
    }


def _clean_layout(layout: dict[str, Any] | None) -> dict[str, Any]:
    raw = layout or {}
    result: dict[str, Any] = {
        "font_size_px": round(float(raw.get("font_size_px", 12.0)), 1),
        "line_height": round(float(raw.get("line_height", 1.42)), 2),
        "page_margin_mm": int(raw.get("page_margin_mm", 11)),
    }
    theme_id = resolve_theme_id(raw.get("theme_id"))
    if theme_id != DEFAULT_RESUME_THEME_ID:
        result["theme_id"] = theme_id
    return result


def build_page_fit(
    *,
    target_pages: str,
    actual_pages: int,
    fill_ratio: float | None,
    applied_layout: dict[str, Any],
    auto_tightened: bool,
    pruned_items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    pruned = list(pruned_items or [])
    trimmed_count = len(pruned)
    if target_pages in {"1", "2"} and actual_pages > int(target_pages):
        status = "over_target"
        if trimmed_count:
            message = (
                f"当前实际 {actual_pages} 页，超出目标 {target_pages} 页；"
                f"已自动阶梯收紧版面至底线（11.0px/1.32/8mm），并按 low → medium → high 裁减/整段移出了 {trimmed_count} 项非固定候选内容，但固定必选项已无更多可删空间。"
                "可在下方手动继续微调，或到「候选人资料」减少固定必选项。"
            )
        else:
            message = (
                f"当前实际 {actual_pages} 页，超出目标 {target_pages} 页（无非固定可删候选项或无法再缩）；"
                "建议在「候选人资料」适当减少固定必选项，或在下方手动调小字号、行距或页边距。"
            )
    elif trimmed_count:
        status = "auto_tightened"
        message = (
            f"已自动阶梯收紧版面并按 low → medium → high 裁减/整段移出 {trimmed_count} 项非固定候选内容，"
            f"当前严格落在目标 {target_pages} 页内（未改写、未删除任何固定必选内容）。"
        )
    elif auto_tightened:
        status = "auto_tightened"
        message = f"已自动阶梯收紧版面以贴合目标 {target_pages} 页（0 额外 Token，未删减任何内容）。"
    elif actual_pages >= 2 and fill_ratio is not None and fill_ratio < 0.25:
        status = "sparse_tail"
        message = (
            f"当前共 {actual_pages} 页，但末页内容仅占约 {int(round(fill_ratio * 100))}%；"
            "建议在下方使用“紧凑”预设收进前一页，或适度微调条目。"
        )
    elif target_pages in {"1", "2"}:
        status = "ok"
        message = f"当前共 {actual_pages} 页，符合目标 {target_pages} 页。"
    else:
        status = "ok"
        message = f"当前自然排版共 {actual_pages} 页。"
    return {
        "status": status,
        "target_pages": target_pages,
        "actual_pages": actual_pages,
        "last_page_fill_ratio": fill_ratio,
        "auto_tightened": auto_tightened,
        "applied_layout": _clean_layout(applied_layout),
        "trimmed_count": trimmed_count,
        "pruned_items": pruned,
        "message": message,
    }


def _locked_ids_for_choice(
    choice: ResumeChoice,
    frozen: dict[str, Any],
) -> tuple[set[str], set[str], set[str]]:
    """Return locked (skill_ids, project_content_ids, work_content_ids) under current choice."""
    facts = frozen.get("candidate_facts") or {}
    sel = active_resume_selection(frozen.get("resume_selection") or {}, facts)
    tech_stacks = frozen.get("template_project_tech_stack_ids") or {}

    locked_skills = set(sel.get("fixed_skill_ids") or [])
    locked_proj_items: set[str] = set()
    proj_sels = {p["id"]: p for p in (sel.get("projects") or [])}
    for pid in choice.project_ids:
        psel = proj_sels.get(pid) or {}
        items = list(choice.project_content_ids.get(pid, []))
        stack = set(tech_stacks.get(pid, []))
        fixed_cids = set(psel.get("fixed_content_ids") or [])
        locked = stack | fixed_cids
        non_stack = [cid for cid in items if cid not in stack]
        if psel.get("fixed"):
            if len(non_stack) <= 1 and non_stack:
                locked.add(non_stack[0])
            elif len(items) <= 1 and items:
                locked.add(items[0])
        locked_proj_items.update(locked & set(items))

    locked_work_items: set[str] = set()
    work_sels = {w["id"]: w for w in (sel.get("work_experiences") or [])}
    facts_works = {w["id"]: w for w in (facts.get("work_experiences") or [])}
    for wid, items in choice.work_content_ids.items():
        wsel = work_sels.get(wid) or {}
        fixed_cids = set(wsel.get("fixed_content_ids") or [])
        locked_work_items.update(fixed_cids & set(items))
        if wsel.get("fixed") and len(items) <= 1 and items:
            locked_work_items.add(items[0])
        fixed_gids = {g["id"] for g in (wsel.get("group_selections") or []) if g.get("fixed")}
        if fixed_gids and wid in facts_works:
            item_group = {c["id"]: c.get("group_id") for c in (facts_works[wid].get("content") or [])}
            for gid in fixed_gids:
                group_items = [cid for cid in items if item_group.get(cid) == gid]
                if len(group_items) <= 1 and group_items:
                    locked_work_items.add(group_items[0])

    return locked_skills, locked_proj_items, locked_work_items


def _hard_and_conditional_locks(
    choice: ResumeChoice,
    frozen: dict[str, Any],
) -> tuple[set[str], set[str], set[str], set[str], set[str]]:
    """Split locks into hard-locked (skills/proj/work) vs conditional-fixed (proj/work)."""
    facts = frozen.get("candidate_facts") or {}
    sel = active_resume_selection(frozen.get("resume_selection") or {}, facts)
    tech_stacks = frozen.get("template_project_tech_stack_ids") or {}

    hard_skills = set(sel.get("fixed_skill_ids") or [])
    hard_proj: set[str] = set()
    cond_proj: set[str] = set()
    proj_sels = {p["id"]: p for p in (sel.get("projects") or [])}
    for pid in choice.project_ids:
        psel = proj_sels.get(pid) or {}
        items = list(choice.project_content_ids.get(pid, []))
        item_set = set(items)
        stack = set(tech_stacks.get(pid, []))
        fixed_cids = set(psel.get("fixed_content_ids") or [])
        locked = (stack | fixed_cids) & item_set
        if psel.get("fixed"):
            non_stack = [cid for cid in items if cid not in stack]
            if len(non_stack) <= 1 and non_stack:
                locked.add(non_stack[0])
            elif len(items) <= 1 and items:
                locked.add(items[0])
            hard_proj.update(locked)
        else:
            cond_proj.update(locked)

    hard_work: set[str] = set()
    cond_work: set[str] = set()
    work_sels = {w["id"]: w for w in (sel.get("work_experiences") or [])}
    facts_works = {w["id"]: w for w in (facts.get("work_experiences") or [])}
    for wid, items in choice.work_content_ids.items():
        wsel = work_sels.get(wid) or {}
        work_is_fixed = bool(wsel.get("fixed"))
        fixed_cids = set(wsel.get("fixed_content_ids") or [])
        fixed_gids = {g["id"] for g in (wsel.get("group_selections") or []) if g.get("fixed")}
        fw = facts_works.get(wid) or {}
        content_group_ids = {g["id"] for g in (fw.get("groups") or []) if g.get("title_kind") == "content"}
        item_group = {c["id"]: c.get("group_id") for c in (fw.get("content") or [])}

        for cid in items:
            if cid not in fixed_cids:
                continue
            gid = item_group.get(cid)
            if gid not in content_group_ids:
                if work_is_fixed:
                    hard_work.add(cid)
                else:
                    cond_work.add(cid)
            else:
                if work_is_fixed and gid in fixed_gids:
                    hard_work.add(cid)
                else:
                    cond_work.add(cid)

        if work_is_fixed and len(items) <= 1 and items:
            hard_work.add(items[0])
        if work_is_fixed and fixed_gids and wid in facts_works:
            for gid in fixed_gids:
                group_items = [cid for cid in items if item_group.get(cid) == gid]
                if len(group_items) <= 1 and group_items:
                    hard_work.add(group_items[0])

    return hard_skills, hard_proj, hard_work, cond_proj, cond_work


def _candidate_entries_in_visual_order(
    choice: ResumeChoice,
    content: dict[str, Any],
    frozen: dict[str, Any],
    short_label: dict[str, dict[str, str]],
) -> list[dict[str, str]]:
    """Enumerate selected items in visual top-to-bottom order for tail-first fallback."""
    entries: list[dict[str, str]] = []
    order = content.get("section_order") or (frozen.get("candidate_facts") or {}).get("section_order") or DEFAULT_SECTION_ORDER
    for section_key in order:
        if section_key == "skills":
            for item in content.get("skills") or []:
                cid = item["id"]
                meta = short_label.get(cid) or {}
                entries.append({
                    "id": cid,
                    "kind": "skill",
                    "parent_id": "",
                    "group_id": "",
                    "short_id": meta.get("short_id", cid),
                    "section": "专业技能",
                    "parent_title": "",
                    "text": str(item.get("text") or ""),
                })
        elif section_key == "work_experiences":
            for work in content.get("work_experiences") or []:
                wid = work["id"]
                ptitle = " · ".join(part for part in (work.get("company", ""), work.get("position", "")) if part)
                for item in work.get("content") or []:
                    cid = item["id"]
                    meta = short_label.get(cid) or {}
                    entries.append({
                        "id": cid,
                        "kind": "work",
                        "parent_id": wid,
                        "group_id": str(item.get("group_id") or ""),
                        "short_id": meta.get("short_id", cid),
                        "section": str(content.get("work_section_title") or "工作经历"),
                        "parent_title": ptitle,
                        "text": str(item.get("text") or ""),
                    })
        elif section_key == "projects":
            for proj in content.get("projects") or []:
                pid = proj["id"]
                ptitle = str(proj.get("name") or "")
                for item in proj.get("content") or []:
                    cid = item["id"]
                    meta = short_label.get(cid) or {}
                    entries.append({
                        "id": cid,
                        "kind": "project",
                        "parent_id": pid,
                        "group_id": "",
                        "short_id": meta.get("short_id", cid),
                        "section": "项目经历",
                        "parent_title": ptitle,
                        "text": str(item.get("text") or ""),
                    })
    return entries


def _entry_min_for_project(frozen: dict[str, Any], pid: str) -> int:
    facts_projs = {p["id"]: p for p in ((frozen.get("candidate_facts") or {}).get("projects") or [])}
    proj = facts_projs.get(pid) or {}
    stack_ids = set((frozen.get("template_project_tech_stack_ids") or {}).get(pid, []))
    master_non_stack = sum(1 for item in (proj.get("content") or []) if item["id"] not in stack_ids)
    return 1 if master_non_stack <= 1 else CANDIDATE_ENTRY_MIN_ITEMS


def _entry_min_for_work_subproject(frozen: dict[str, Any], wid: str, gid: str) -> int:
    facts_works = {w["id"]: w for w in ((frozen.get("candidate_facts") or {}).get("work_experiences") or [])}
    work = facts_works.get(wid) or {}
    master_sub = sum(1 for item in (work.get("content") or []) if item.get("group_id") == gid)
    return 1 if master_sub <= 1 else CANDIDATE_ENTRY_MIN_ITEMS


def next_prunable_action(
    choice: ResumeChoice,
    content: dict[str, Any],
    frozen: dict[str, Any],
    priority_tiers: dict[str, list[str]] | None,
    short_label: dict[str, dict[str, str]],
) -> dict[str, str] | None:
    """Select next page-fit pruning action: Phase A (low->medium->high loose items, entry threshold) then Phase B (whole-block drop)."""
    facts = frozen.get("candidate_facts") or {}
    sel = active_resume_selection(frozen.get("resume_selection") or {}, facts)
    tech_stacks = frozen.get("template_project_tech_stack_ids") or {}
    proj_sels = {p["id"]: p for p in (sel.get("projects") or [])}
    work_sels = {w["id"]: w for w in (sel.get("work_experiences") or [])}
    facts_works = {w["id"]: w for w in (facts.get("work_experiences") or [])}

    hard_skills, hard_proj, hard_work, cond_proj, cond_work = _hard_and_conditional_locks(choice, frozen)
    blocked_all = hard_skills | hard_proj | hard_work | cond_proj | cond_work
    visual = _candidate_entries_in_visual_order(choice, content, frozen, short_label)
    by_id = {entry["id"]: entry for entry in visual}

    def _maybe_upgrade_to_block(entry: dict[str, str], priority: str) -> dict[str, str]:
        kind = entry["kind"]
        pid = entry["parent_id"]
        if kind == "project":
            psel = proj_sels.get(pid) or {}
            if not psel.get("fixed"):
                stack = set(tech_stacks.get(pid, []))
                cur_items = list(choice.project_content_ids.get(pid, []))
                remaining_non_stack = sum(1 for x in cur_items if x != entry["id"] and x not in stack)
                entry_min = _entry_min_for_project(frozen, pid)
                if remaining_non_stack < entry_min:
                    meta = short_label.get(pid) or {}
                    return {
                        "id": pid,
                        "kind": "project_block",
                        "parent_id": pid,
                        "group_id": "",
                        "short_id": meta.get("short_id", pid),
                        "section": "项目经历",
                        "parent_title": entry["parent_title"],
                        "text": f"整段移出候选项目：{entry['parent_title']}（剩余不足 {entry_min} 条要点）",
                        "priority": priority,
                    }
        elif kind == "work":
            gid = entry.get("group_id") or ""
            wsel = work_sels.get(pid) or {}
            fw = facts_works.get(pid) or {}
            content_groups = {g["id"]: g for g in (fw.get("groups") or []) if g.get("title_kind") == "content"}
            if gid and gid in content_groups:
                gsels = {g["id"]: g for g in (wsel.get("group_selections") or [])}
                if not (gsels.get(gid) or {}).get("fixed"):
                    item_group = {c["id"]: c.get("group_id") for c in (fw.get("content") or [])}
                    cur_items = list(choice.work_content_ids.get(pid, []))
                    remaining_sub = sum(1 for x in cur_items if x != entry["id"] and item_group.get(x) == gid)
                    entry_min = _entry_min_for_work_subproject(frozen, pid, gid)
                    if remaining_sub < entry_min:
                        sub_title = str(content_groups[gid].get("title") or gid)
                        meta = short_label.get(gid) or {}
                        return {
                            "id": gid,
                            "kind": "work_subproject_block",
                            "parent_id": pid,
                            "group_id": gid,
                            "short_id": meta.get("short_id", gid),
                            "section": entry["section"],
                            "parent_title": f"{entry['parent_title']} · {sub_title}".strip(" ·"),
                            "text": f"整段移出候选子项目：{sub_title}（剩余不足 {entry_min} 条要点）",
                            "priority": priority,
                        }
        return {**entry, "priority": priority}

    # Phase A: tiered loose candidate pruning (including high tier tail-first).
    if priority_tiers is not None:
        for tier_name in ("low", "medium", "high"):
            tier_ids = list(priority_tiers.get(tier_name) or [])
            for cid in reversed(tier_ids):
                if cid in by_id and cid not in blocked_all:
                    return _maybe_upgrade_to_block(by_id[cid], tier_name)
    else:
        for entry in reversed(visual):
            if entry["id"] not in blocked_all:
                return _maybe_upgrade_to_block(entry, "candidate")

    # Phase B: whole-block drop of remaining candidate projects, candidate subprojects (even under fixed company), or candidate works.
    order = content.get("section_order") or facts.get("section_order") or DEFAULT_SECTION_ORDER
    work_section_title = str(content.get("work_section_title") or "工作经历")
    for section_key in reversed(order):
        if section_key == "projects":
            for proj in reversed(content.get("projects") or []):
                pid = proj["id"]
                psel = proj_sels.get(pid) or {}
                if not psel.get("fixed") and pid in choice.project_ids:
                    ptitle = str(proj.get("name") or pid)
                    meta = short_label.get(pid) or {}
                    return {
                        "id": pid,
                        "kind": "project_block",
                        "parent_id": pid,
                        "group_id": "",
                        "short_id": meta.get("short_id", pid),
                        "section": "项目经历",
                        "parent_title": ptitle,
                        "text": f"整段移出候选项目：{ptitle}",
                        "priority": "block",
                    }
        elif section_key == "work_experiences":
            for work in reversed(content.get("work_experiences") or []):
                wid = work["id"]
                wsel = work_sels.get(wid) or {}
                fw = facts_works.get(wid) or {}
                ptitle = " · ".join(part for part in (work.get("company", ""), work.get("position", "")) if part)
                content_groups = {g["id"]: g for g in (fw.get("groups") or []) if g.get("title_kind") == "content"}
                gsels = {g["id"]: g for g in (wsel.get("group_selections") or [])}
                item_group = {c["id"]: c.get("group_id") for c in (fw.get("content") or [])}
                seen_gids: list[str] = []
                for item in reversed(work.get("content") or []):
                    gid = str(item_group.get(item["id"]) or "")
                    if gid in content_groups and gid not in seen_gids:
                        seen_gids.append(gid)
                for gid in seen_gids:
                    if not (gsels.get(gid) or {}).get("fixed"):
                        sub_title = str(content_groups[gid].get("title") or gid)
                        meta = short_label.get(gid) or {}
                        return {
                            "id": gid,
                            "kind": "work_subproject_block",
                            "parent_id": wid,
                            "group_id": gid,
                            "short_id": meta.get("short_id", gid),
                            "section": work_section_title,
                            "parent_title": f"{ptitle} · {sub_title}".strip(" ·"),
                            "text": f"整段移出候选子项目：{sub_title}",
                            "priority": "block",
                        }
                if not wsel.get("fixed") and choice.work_content_ids.get(wid):
                    meta = short_label.get(wid) or {}
                    return {
                        "id": wid,
                        "kind": "work_block",
                        "parent_id": wid,
                        "group_id": "",
                        "short_id": meta.get("short_id", wid),
                        "section": work_section_title,
                        "parent_title": ptitle,
                        "text": f"整段移出候选工作经历：{ptitle}",
                        "priority": "block",
                    }
    return None


def next_prunable_candidate(
    choice: ResumeChoice,
    content: dict[str, Any],
    frozen: dict[str, Any],
    priority_tiers: dict[str, list[str]] | None,
    short_label: dict[str, dict[str, str]],
) -> dict[str, str] | None:
    """Backward-compatible wrapper delegating to next_prunable_action."""
    return next_prunable_action(choice, content, frozen, priority_tiers, short_label)


def prune_choice_once(
    choice: ResumeChoice,
    frozen: dict[str, Any],
    candidate: dict[str, str],
) -> ResumeChoice:
    """Return a new ResumeChoice with one candidate item or candidate block removed cleanly."""
    facts = frozen.get("candidate_facts") or {}
    sel = active_resume_selection(frozen.get("resume_selection") or {}, facts)
    tech_stacks = frozen.get("template_project_tech_stack_ids") or {}
    proj_sels = {p["id"]: p for p in (sel.get("projects") or [])}
    work_sels = {w["id"]: w for w in (sel.get("work_experiences") or [])}
    facts_works = {w["id"]: w for w in (facts.get("work_experiences") or [])}

    cid = candidate["id"]
    kind = candidate["kind"]
    pid = candidate["parent_id"]

    skill_ids = list(choice.skill_ids)
    project_ids = list(choice.project_ids)
    project_content_ids = {k: list(v) for k, v in choice.project_content_ids.items()}
    work_content_ids = {k: list(v) for k, v in choice.work_content_ids.items()}

    if kind == "skill":
        skill_ids = [s for s in skill_ids if s != cid]
    elif kind == "project_block":
        project_ids = [x for x in project_ids if x != pid]
        project_content_ids.pop(pid, None)
    elif kind == "project" and pid in project_content_ids:
        project_content_ids[pid] = [x for x in project_content_ids[pid] if x != cid]
        psel = proj_sels.get(pid) or {}
        if not psel.get("fixed"):
            stack = set(tech_stacks.get(pid, []))
            remaining_non_stack = [x for x in project_content_ids[pid] if x not in stack]
            if not remaining_non_stack:
                project_ids = [x for x in project_ids if x != pid]
                project_content_ids.pop(pid, None)
    elif kind == "work_subproject_block" and pid in work_content_ids:
        gid = candidate.get("group_id") or cid
        fw = facts_works.get(pid) or {}
        item_group = {c["id"]: c.get("group_id") for c in (fw.get("content") or [])}
        work_content_ids[pid] = [x for x in work_content_ids[pid] if item_group.get(x) != gid]
        wsel = work_sels.get(pid) or {}
        if not wsel.get("fixed") and not work_content_ids[pid]:
            work_content_ids.pop(pid, None)
    elif kind == "work_block":
        wsel = work_sels.get(pid) or {}
        if not wsel.get("fixed"):
            work_content_ids.pop(pid, None)
    elif kind == "work" and pid in work_content_ids:
        work_content_ids[pid] = [x for x in work_content_ids[pid] if x != cid]
        wsel = work_sels.get(pid) or {}
        if not wsel.get("fixed") and not work_content_ids[pid]:
            work_content_ids.pop(pid, None)

    return ResumeChoice(
        project_ids=project_ids,
        project_content_ids=project_content_ids,
        skill_ids=skill_ids,
        work_content_ids=work_content_ids,
    )


def _effective_tightening_ladder(base_layout: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cleaned = _clean_layout(base_layout)
    theme_id = cleaned.get("theme_id")
    steps: list[dict[str, Any]] = []
    seen: set[tuple[float, float, int]] = {(cleaned["font_size_px"], cleaned["line_height"], cleaned["page_margin_mm"])}
    for raw in TIGHTENING_LADDER:
        candidate: dict[str, Any] = {
            "font_size_px": round(min(float(raw["font_size_px"]), cleaned["font_size_px"]), 1),
            "line_height": round(min(float(raw["line_height"]), cleaned["line_height"]), 2),
            "page_margin_mm": min(int(raw["page_margin_mm"]), cleaned["page_margin_mm"]),
        }
        if theme_id:
            candidate["theme_id"] = theme_id
        key = (candidate["font_size_px"], candidate["line_height"], candidate["page_margin_mm"])
        if key not in seen:
            seen.add(key)
            steps.append(candidate)
    floor = dict(steps[-1]) if steps else dict(cleaned)
    return steps, floor


def run_page_fit(
    renderer: Any,
    request_id: str,
    version_id: str,
    content: dict[str, Any],
    choice: ResumeChoice | None,
    frozen: dict[str, Any],
    base_layout: dict[str, Any],
    priority_tiers: dict[str, list[str]] | None = None,
    short_label: dict[str, dict[str, str]] | None = None,
    *,
    is_local_reflow: bool = False,
    observability: Any = None,
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Run initial render + 0-token ladder tightening & low-to-high pruning/whole-block drops when needed."""
    cleaned_base = _clean_layout(base_layout)
    artifact = renderer.render(request_id, version_id, content, base_layout)
    if not (isinstance(artifact, dict) and isinstance(artifact.get("pdf"), dict) and "page_count" in artifact["pdf"]):
        return version_id, content, artifact

    target_pages = str(frozen.get("resume_selection", {}).get("target_pages") or "auto")
    actual_pages = int(artifact["pdf"]["page_count"])
    fill_ratio = artifact["pdf"].get("last_page_fill_ratio")
    applied_layout = dict(cleaned_base)
    auto_tightened = False
    pruned_items: list[dict[str, Any]] = []
    final_version_id = version_id
    final_content = content

    if (
        not is_local_reflow
        and target_pages in {"1", "2"}
        and actual_pages > int(target_pages)
        and (hasattr(renderer, "measure_session") or hasattr(renderer, "measure_pdf"))
    ):
        target_num = int(target_pages)
        steps, floor_layout = _effective_tightening_ladder(cleaned_base)
        best_choice = choice
        probe_pages = actual_pages
        fitted_on_ladder = False
        measured_at_floor = False

        from contextlib import nullcontext

        session_cm = renderer.measure_session(request_id) if hasattr(renderer, "measure_session") else nullcontext(None)
        with session_cm as session:
            def _measure(probe_content: dict[str, Any], probe_layout: dict[str, Any]) -> tuple[int, float | None]:
                if session is not None:
                    return session.measure(probe_content, probe_layout)
                return renderer.measure_pdf(request_id, probe_content, probe_layout)

            # Step 1: ladder tightening with 0 deletions.
            for step_layout in steps:
                probe_pages, _ = _measure(final_content, step_layout)
                if step_layout == floor_layout:
                    measured_at_floor = True
                if probe_pages <= target_num:
                    applied_layout = dict(step_layout)
                    auto_tightened = True
                    fitted_on_ladder = True
                    break

            # Step 2 & 3: at floor layout, prune loose candidates (low->medium->high) and whole-block drop candidate blocks.
            if not fitted_on_ladder:
                applied_layout = dict(floor_layout)
                auto_tightened = floor_layout != cleaned_base
                if not measured_at_floor:
                    probe_pages, _ = _measure(final_content, floor_layout)
                labels = short_label or {}
                while probe_pages > target_num and best_choice is not None:
                    action = next_prunable_action(best_choice, final_content, frozen, priority_tiers, labels)
                    if action is None:
                        break
                    next_choice = prune_choice_once(best_choice, frozen, action)
                    if next_choice == best_choice:
                        break
                    next_content = normalize_project_order(materialize_resume(frozen, next_choice), frozen)
                    assert_verbatim(next_content, frozen)
                    best_choice = next_choice
                    final_content = next_content
                    pruned_items.append({
                        "id": action["id"],
                        "short_id": action["short_id"],
                        "section": action["section"],
                        "parent_title": action["parent_title"],
                        "text": action["text"],
                        "priority": action["priority"],
                    })
                    probe_pages, _ = _measure(final_content, floor_layout)

        if pruned_items or probe_pages <= target_num or probe_pages < actual_pages:
            old_dir = guarded_child(guarded_child(renderer.root, request_id), final_version_id)
            if old_dir.exists():
                shutil.rmtree(old_dir)
            final_version_id = f"resume_{uuid.uuid4().hex}"
            artifact = renderer.render(
                request_id,
                final_version_id,
                final_content,
                {**base_layout, **applied_layout},
            )
            actual_pages = int(artifact["pdf"]["page_count"])
            fill_ratio = artifact["pdf"].get("last_page_fill_ratio")
            if applied_layout != cleaned_base:
                auto_tightened = True
        else:
            applied_layout = dict(cleaned_base)
            auto_tightened = False

        if observability is not None and (auto_tightened or pruned_items):
            observability.log_page_fit_trim(
                ref_id=request_id,
                target_pages=target_pages,
                actual_pages=actual_pages,
                auto_tightened=auto_tightened,
                trimmed_count=len(pruned_items),
                trimmed_short_ids=[item["short_id"] for item in pruned_items],
            )

    artifact["page_fit"] = build_page_fit(
        target_pages=target_pages,
        actual_pages=actual_pages,
        fill_ratio=fill_ratio,
        applied_layout=applied_layout,
        auto_tightened=auto_tightened,
        pruned_items=pruned_items,
    )
    return final_version_id, final_content, artifact
