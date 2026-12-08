"""Order selected projects using saved dates; keep facts and selection untouched."""
from __future__ import annotations

from datetime import date
import re
from typing import Any


_DATE = re.compile(
    r"(?<![A-Za-z0-9])(?P<year>[12]\d{3})"
    r"(?:年(?:(?P<cn_month>\d{1,2})月(?:(?P<cn_day>\d{1,2})日?)?)?"
    r"|[-./](?P<month>\d{1,2})(?!\d)(?:[-./](?P<day>\d{1,2})(?!\d))?)?(?!\d)"
)
_ONGOING = re.compile(r"至今|现在|(?<![A-Za-z])(?:present|current)(?![A-Za-z])", re.I)
_RANGE = re.compile(r"\s*(?:[-–—~～至到]+|to)\s*", re.I)
_ZERO = (0, 0, 0)


def _chronology(project: dict[str, Any]) -> tuple:
    # An explicit but unparseable time must never be replaced by a title guess.
    time = project.get("time", "").strip()
    text = time or project.get("name", "")
    dates = list(_DATE.finditer(text))
    ongoing = list(_ONGOING.finditer(text))
    unknown = (0, _ZERO, _ZERO)
    if not dates:
        return (2, _ZERO, _ZERO) if time and _ONGOING.fullmatch(time) else unknown
    if len(dates) > 2:
        return unknown
    values = []
    for match in dates:
        year = int(match["year"])
        month = int(match["cn_month"] or match["month"] or 0)
        day = int(match["cn_day"] or match["day"] or 0)
        if (match["cn_month"] is not None or match["month"] is not None) and not 1 <= month <= 12:
            return unknown
        if (match["cn_day"] is not None or match["day"] is not None) and day == 0:
            return unknown
        try:
            date(year, month or 1, day or 1)
        except ValueError:
            return unknown
        # Zero denotes absent precision for comparison only, not an inferred date.
        values.append((year, month, day))
    tail = text[dates[-1].end():]
    if re.match(r"\s*[-./]\s*\d", tail) or re.match(r"\d", tail):
        return unknown  # Do not accept a truncated malformed numeric date.
    start = values[0]
    if len(dates) == 2:
        if not _RANGE.fullmatch(text[dates[0].end():dates[1].start()]):
            return unknown
        end = values[1]
        if start > end:
            return unknown
        return (1, end, start)
    if any(marker.start() >= dates[0].end() and
           (not text[dates[0].end():marker.start()].strip() or
            _RANGE.fullmatch(text[dates[0].end():marker.start()])) for marker in ongoing):
        return (2, _ZERO, start)
    return (1, start, start)


def chronological_work_group_order(parent: dict[str, Any]) -> list[str]:
    """Return work group IDs ordered by reverse chronology with master order tiebreaker."""
    groups = list(parent.get("groups", []))
    indexed = list(enumerate(groups))
    indexed.sort(
        key=lambda pair: (_chronology({"time": pair[1].get("time", ""), "name": ""}), -pair[0]),
        reverse=True,
    )
    return [group["id"] for _, group in indexed]


def normalize_project_order(content: dict[str, Any], frozen: dict[str, Any]) -> dict[str, Any]:
    """Return a new project and work sequence by chronology and subproject order mode."""
    facts = frozen.get("candidate_facts", {}).get("projects", [])
    project_map = {project["id"]: project for project in facts}
    master_rank = {project["id"]: index for index, project in enumerate(facts)}
    selected = [p["id"] for p in content.get("projects", [])]
    # Start from master order so equal and unknown dates cannot inherit model order.
    ordered = sorted(selected, key=lambda identifier: master_rank.get(identifier, len(facts)))
    ordered.sort(key=lambda identifier: _chronology(project_map.get(identifier, {})), reverse=True)
    tech_stack_ids = frozen.get("template_project_tech_stack_ids", {}) or content.get("project_tech_stack_ids", {})
    selected_map: dict[str, dict[str, Any]] = {}
    for project in content.get("projects", []):
        stack_set = set(tech_stack_ids.get(project["id"], []))
        if stack_set:
            items = list(project.get("content", []))
            front = [item for item in items if item["id"] in stack_set]
            rest = [item for item in items if item["id"] not in stack_set]
            project = {**project, "content": [*front, *rest]}
        selected_map[project["id"]] = project
    result = {**content, "projects": [selected_map[identifier] for identifier in ordered]}
    works = frozen.get("candidate_facts", {}).get("work_experiences", [])
    work_rank = {work["id"]: index for index, work in enumerate(works)}
    work_map = {work["id"]: {**work, "name": " ".join((work.get("company", ""), work.get("position", "")))} for work in works}
    selected_works = sorted(content.get("work_experiences", []), key=lambda work: work_rank.get(work["id"], len(works)))
    selected_works.sort(key=lambda work: _chronology(work_map.get(work["id"], {})), reverse=True)
    order_mode = frozen.get("resume_selection", {}).get("work_subproject_order_mode") or "chronological"
    reordered_works = []
    for work in selected_works:
        groups = work.get("groups")
        if not groups:
            reordered_works.append(work)
            continue
        by_id = {group["id"]: group for group in groups}
        if order_mode == "chronological":
            group_order = chronological_work_group_order(work)
            ordered_groups = [by_id[gid] for gid in group_order if gid in by_id]
            rank = {None: -1, **{gid: idx for idx, gid in enumerate(group_order)}}
            ordered_content = sorted(
                enumerate(work.get("content", [])),
                key=lambda pair: (rank.get(pair[1].get("group_id"), len(group_order)), pair[0]),
            )
            reordered_works.append({
                **work,
                "groups": ordered_groups,
                "content": [item for _, item in ordered_content],
            })
        else:
            seen_gids: list[str] = []
            for item in work.get("content", []):
                gid = item.get("group_id")
                if gid and gid in by_id and gid not in seen_gids:
                    seen_gids.append(gid)
            remaining_gids = [group["id"] for group in groups if group["id"] not in seen_gids]
            ordered_groups = [by_id[gid] for gid in [*seen_gids, *remaining_gids]]
            reordered_works.append({**work, "groups": ordered_groups})
    result["work_experiences"] = reordered_works
    return result
