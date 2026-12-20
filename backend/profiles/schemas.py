from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.profiles.limits import (
    DEFAULT_FIXED_MIN_ITEMS,
    DEFAULT_TARGET_PAGES,
    DEFAULT_WORK_SECTION_TITLE,
    DEFAULT_WORK_SUBPROJECT_ORDER_MODE,
    MAX_BASIC_INFO,
    MAX_CERTIFICATES,
    MAX_EDUCATION,
    MAX_HEADER_EXTRA_FIELDS,
    MAX_MANUAL_WORK_ITEMS,
    MAX_PROJECT_GROUPS,
    MAX_PROJECT_ITEMS,
    MAX_PROJECTS,
    MAX_SELECTION_PROJECT_ITEMS,
    MAX_SELECTION_PROJECTS,
    MAX_SELECTION_SKILLS,
    MAX_SELECTION_WORK_ITEMS,
    MAX_SKILLS,
    MAX_SUMMARY,
    MAX_WORK_EXPERIENCES,
    MAX_WORK_GROUPS,
)


DEFAULT_SECTION_ORDER: tuple[str, ...] = (
    "summary",
    "skills",
    "work_experiences",
    "projects",
    "education",
    "certificates",
)
ResumeSectionKey = Literal[
    "summary",
    "skills",
    "work_experiences",
    "projects",
    "education",
    "certificates",
]


def validate_section_order(order: list[str] | None) -> list[str] | None:
    """Validate that an optional section_order is an exact permutation of all 6 resume sections."""
    if order is None:
        return None
    if len(order) != len(DEFAULT_SECTION_ORDER) or set(order) != set(DEFAULT_SECTION_ORDER):
        raise ValueError("section_order must be a permutation of all 6 resume sections")
    return list(order)


ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SourceRef(StrictModel):
    kind: Literal["manual", "md", "docx", "pdf"]
    locator: str = Field(min_length=1, max_length=240)


class TextFact(StrictModel):
    id: str
    text: str = Field(min_length=1, max_length=4000)
    source: SourceRef
    group_id: str | None = Field(default=None, exclude_if=lambda value: value is None)

    @field_validator("id")
    @classmethod
    def valid_id(cls, value: str) -> str:
        if not ID_PATTERN.fullmatch(value):
            raise ValueError("invalid stable id")
        return value


class NamedFact(StrictModel):
    id: str
    label: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=1000)
    source: SourceRef
    show_in_header: bool = Field(default=False, exclude_if=lambda value: not value)

    _valid_id = field_validator("id")(TextFact.valid_id.__func__)


class ContentGroup(StrictModel):
    id: str
    title: str = Field(min_length=1, max_length=200)
    source: SourceRef

    _valid_id = field_validator("id")(TextFact.valid_id.__func__)


class WorkGroup(ContentGroup):
    # Absence retains the historical display/hash contract; never infer a type.
    title_kind: Literal["structural", "content"] | None = Field(default=None, exclude_if=lambda value: value is None)
    time: str = Field(default="", max_length=120, exclude_if=lambda value: not value)
    tech_stack: str = Field(default="", max_length=500, exclude_if=lambda value: not value)


class ProjectFact(StrictModel):
    id: str
    name: str = Field(min_length=1, max_length=200)
    role: str = Field(default="", max_length=200)
    time: str = Field(default="", max_length=120)
    tech_stack: str = Field(default="", max_length=500, exclude_if=lambda value: not value)
    source: SourceRef
    content: list[TextFact] = Field(default_factory=list, max_length=MAX_PROJECT_ITEMS)
    groups: list[ContentGroup] = Field(default_factory=list, max_length=MAX_PROJECT_GROUPS, exclude_if=lambda value: not value)

    _valid_id = field_validator("id")(TextFact.valid_id.__func__)


class WorkFact(StrictModel):
    id: str
    company: str = Field(min_length=1, max_length=200)
    position: str = Field(default="", max_length=200)
    time: str = Field(default="", max_length=120)
    source: SourceRef
    content: list[TextFact] = Field(default_factory=list, max_length=MAX_MANUAL_WORK_ITEMS)
    groups: list[WorkGroup] = Field(default_factory=list, max_length=MAX_WORK_GROUPS, exclude_if=lambda value: not value)

    _valid_id = field_validator("id")(TextFact.valid_id.__func__)


class ResumePhoto(StrictModel):
    media_type: Literal["image/jpeg", "image/png"]
    data_base64: str = Field(min_length=1, max_length=7 * 1024 * 1024)
    width: int = Field(ge=1, le=16000)
    height: int = Field(ge=1, le=16000)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def decoded_image(self) -> "ResumePhoto":
        from backend.profiles.photo import validate_photo
        validate_photo(self.model_dump())
        return self


class PresentationRun(StrictModel):
    start: int = Field(ge=0)
    end: int = Field(ge=1)
    font: Literal["MicrosoftYaHei", "MicrosoftYaHei-Bold", "ArialMT", "Arial-Black", "Arial-BoldItalicMT", "Arial-ItalicMT"]
    color: Literal["#222222", "#000000", "#555555", "#888888", "#1f4e79"]


class BoundPresentation(StrictModel):
    text_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    runs: list[PresentationRun] = Field(min_length=1, max_length=4000)

    @model_validator(mode="after")
    def contiguous_runs(self) -> "BoundPresentation":
        edge = 0
        for run in self.runs:
            if run.start != edge or run.end <= run.start:
                raise ValueError("presentation runs must be contiguous")
            edge = run.end
        return self


class CandidateFacts(StrictModel):
    basic_info: list[NamedFact] = Field(default_factory=list, max_length=MAX_BASIC_INFO)
    summary: list[TextFact] = Field(default_factory=list, max_length=MAX_SUMMARY, exclude_if=lambda value: not value)
    education: list[TextFact] = Field(default_factory=list, max_length=MAX_EDUCATION)
    certificates: list[TextFact] = Field(default_factory=list, max_length=MAX_CERTIFICATES)
    projects: list[ProjectFact] = Field(default_factory=list, max_length=MAX_PROJECTS)
    work_experiences: list[WorkFact] = Field(default_factory=list, max_length=MAX_WORK_EXPERIENCES)
    skills: list[TextFact] = Field(default_factory=list, max_length=MAX_SKILLS)
    work_section_title: Literal["工作经历", "实习经历", "工作与实习经历"] | None = Field(
        default=None,
        exclude_if=lambda value: value is None or value == DEFAULT_WORK_SECTION_TITLE,
    )
    section_order: list[ResumeSectionKey] | None = Field(
        default=None,
        exclude_if=lambda value: value is None or tuple(value) == DEFAULT_SECTION_ORDER,
    )
    photo: ResumePhoto | None = Field(default=None, exclude_if=lambda value: value is None)
    presentation: dict[str, BoundPresentation] = Field(default_factory=dict, max_length=400, exclude_if=lambda value: not value)

    @field_validator("section_order")
    @classmethod
    def valid_section_order(cls, value: list[ResumeSectionKey] | None) -> list[ResumeSectionKey] | None:
        return validate_section_order(value)  # type: ignore[return-value]

    @model_validator(mode="after")
    def unique_ids(self) -> "CandidateFacts":
        if any(len(item.content) > MAX_MANUAL_WORK_ITEMS for item in self.work_experiences):
            raise ValueError(f"manual work content exceeds {MAX_MANUAL_WORK_ITEMS} items")
        if sum(1 for item in self.basic_info if item.show_in_header) > MAX_HEADER_EXTRA_FIELDS:
            raise ValueError(f"header extra fields exceed {MAX_HEADER_EXTRA_FIELDS} items")
        ids: list[str] = []
        for item in [*self.basic_info, *self.summary, *self.education, *self.certificates, *self.skills]:
            ids.append(item.id)
        for parent in [*self.projects, *self.work_experiences]:
            ids.append(parent.id)
            ids.extend(item.id for item in parent.content)
            ids.extend(group.id for group in parent.groups)
            groups = {group.id for group in parent.groups}
            if any(item.group_id is not None and item.group_id not in groups for item in parent.content):
                raise ValueError("content group must belong to its experience")
            order = {None: -1, **{group.id: index for index, group in enumerate(parent.groups)}}
            ranks = [order[item.group_id] for item in parent.content]
            if ranks != sorted(ranks):
                raise ValueError("content groups must retain source order")
        if any(item.group_id is not None for item in [*self.summary, *self.education, *self.certificates, *self.skills]):
            raise ValueError("standalone facts cannot reference experience groups")
        if len(ids) != len(set(ids)):
            raise ValueError("fact ids must be unique")
        text_items = [*self.basic_info, *self.summary, *self.education, *self.certificates, *self.skills,
                      *(child for parent in [*self.projects, *self.work_experiences] for child in parent.content)]
        text_by_id = {item.id: item.text for item in text_items}
        if not set(self.presentation).issubset(text_by_id):
            raise ValueError("presentation must reference text facts")
        valid = {}
        for identifier, bound in self.presentation.items():
            text = text_by_id[identifier]
            # An ordinary editor may retain the old metadata while changing text.
            # Drop that metadata rather than applying emphasis to different words.
            if bound.text_sha256 != hashlib.sha256(text.encode("utf-8")).hexdigest():
                continue
            if bound.runs[-1].end != len(text):
                raise ValueError("presentation runs must cover the bound text")
            valid[identifier] = bound
        self.presentation = valid
        return self


class JobPreferences(StrictModel):
    target_directions: list[str] = Field(default_factory=list, max_length=10)
    target_core_work: str = Field(default="", max_length=1000)
    excluded_work: str = Field(default="", max_length=1000)
    salary_range: str = Field(default="", max_length=120)
    salary_min_k: int | None = Field(default=None, ge=3, le=50, exclude_if=lambda value: value is None)
    salary_max_k: int | None = Field(default=None, ge=3, le=50, exclude_if=lambda value: value is None)
    hard_limits: list[str] = Field(default_factory=list, max_length=20)
    priorities: list[str] = Field(default_factory=list, max_length=20)
    greeting_preference: str = Field(default="", max_length=1000)
    ai_assist_enabled: bool = True

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_fields(cls, value: Any) -> Any:
        """Silently drop removed cities and merge legacy acceptable_adjacent_directions into target_directions."""
        if not isinstance(value, dict):
            return value
        data = dict(value)
        data.pop("cities", None)
        adjacent = data.pop("acceptable_adjacent_directions", None)
        if isinstance(adjacent, str) and adjacent.strip():
            adj_items = [line.strip() for line in adjacent.split("\n") if line.strip()]
            raw_targets = data.get("target_directions")
            if raw_targets is None:
                merged: list[Any] | None = []
            elif isinstance(raw_targets, list):
                merged = list(raw_targets)
            else:
                merged = None
            if merged is not None and adj_items:
                seen = {item.strip() if isinstance(item, str) else item for item in merged}
                added = False
                for item in adj_items:
                    if item not in seen:
                        merged.append(item)
                        seen.add(item)
                        added = True
                if added:
                    data["target_directions"] = merged[:10]
        return data

    @field_validator("target_directions", "hard_limits", "priorities")
    @classmethod
    def nonblank(cls, values: list[str]) -> list[str]:
        if any(not value.strip() or len(value) > 500 for value in values):
            raise ValueError("blank or oversized preference")
        return values

    @model_validator(mode="after")
    def valid_salary_bounds(self) -> "JobPreferences":
        if self.salary_min_k is not None and self.salary_max_k is not None and self.salary_min_k > self.salary_max_k:
            raise ValueError("salary min cannot exceed max")
        return self


class GroupSelection(StrictModel):
    id: str
    enabled: bool = Field(default=True, exclude_if=lambda value: value is True)
    fixed: bool = False
    item_display_count: int | None = Field(
        default=None,
        ge=0,
        le=MAX_SELECTION_WORK_ITEMS,
        exclude_if=lambda value: value is None,
    )

    _valid_id = field_validator("id")(TextFact.valid_id.__func__)


class ParentSelection(StrictModel):
    id: str
    enabled: bool = Field(default=True, exclude_if=lambda value: value is True)
    fixed: bool = False
    candidate_content_ids: list[str] = Field(default_factory=list)
    fixed_content_ids: list[str] = Field(default_factory=list)
    item_display_count: int | None = Field(
        default=None,
        ge=0,
        le=MAX_SELECTION_WORK_ITEMS,
        exclude_if=lambda value: value is None,
    )
    group_selections: list[GroupSelection] = Field(
        default_factory=list,
        exclude_if=lambda value: not value,
    )

    _valid_id = field_validator("id")(TextFact.valid_id.__func__)


class ResumeSelection(StrictModel):
    projects: list[ParentSelection] = Field(default_factory=list)
    fixed_skill_ids: list[str] = Field(default_factory=list)
    candidate_skill_ids: list[str] = Field(default_factory=list)
    work_experiences: list[ParentSelection] = Field(default_factory=list)
    project_display_count: int = Field(default=0, ge=0, le=MAX_SELECTION_PROJECTS)
    project_item_display_count: int = Field(default=0, ge=0, le=MAX_SELECTION_PROJECT_ITEMS)
    skill_display_count: int = Field(default=0, ge=0, le=MAX_SELECTION_SKILLS)
    work_item_display_count: int = Field(default=0, ge=0, le=MAX_SELECTION_WORK_ITEMS)
    display_counts_confirmed: bool = False
    target_pages: Literal["auto", "1", "2"] | None = Field(default=None, exclude_if=lambda value: value is None)
    work_subproject_order_mode: Literal["chronological", "relevance"] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    fixed_min_items: int | None = Field(
        default=None,
        ge=0,
        le=MAX_SELECTION_WORK_ITEMS,
        exclude_if=lambda value: value is None,
    )

    @model_validator(mode="after")
    def selection_shape(self) -> "ResumeSelection":
        if len({item.id for item in self.projects}) != len(self.projects):
            raise ValueError("duplicate project selection")
        if len({item.id for item in self.work_experiences}) != len(self.work_experiences):
            raise ValueError("duplicate work selection")
        skill_ids = [*self.fixed_skill_ids, *self.candidate_skill_ids]
        if len(skill_ids) != len(set(skill_ids)):
            raise ValueError("duplicate skill selection")
        if any(item.group_selections for item in self.projects):
            raise ValueError("projects do not support group_selections")
        for item in [*self.projects, *self.work_experiences]:
            if set(item.candidate_content_ids) & set(item.fixed_content_ids):
                raise ValueError("content item cannot be both candidate and fixed")
            if len(item.candidate_content_ids) != len(set(item.candidate_content_ids)) or len(item.fixed_content_ids) != len(set(item.fixed_content_ids)):
                raise ValueError("duplicate content selection")
            if len({g.id for g in item.group_selections}) != len(item.group_selections):
                raise ValueError("duplicate group selection")
        if sum(item.fixed for item in self.projects if item.enabled) > self.project_display_count:
            raise ValueError("fixed projects exceed display count")
        if len(self.fixed_skill_ids) > self.skill_display_count:
            raise ValueError("fixed skills exceed display count")
        for item in self.projects:
            if item.item_display_count is not None and item.item_display_count > MAX_SELECTION_PROJECT_ITEMS:
                raise ValueError("project item display count exceeds limit")
            if item.enabled:
                limit = item.item_display_count if item.item_display_count is not None else self.project_item_display_count
                if len(item.fixed_content_ids) > limit:
                    raise ValueError("fixed project items exceed display count")
        for item in self.work_experiences:
            if item.enabled and not item.group_selections:
                limit = item.item_display_count if item.item_display_count is not None else self.work_item_display_count
                if len(item.fixed_content_ids) > limit:
                    raise ValueError("fixed work items exceed display count")
        return self


def active_resume_selection(selection: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow-cloned selection dict excluding disabled projects, work experiences, and subprojects."""
    if not isinstance(selection, dict):
        return selection
    active_projects = [
        dict(proj)
        for proj in (selection.get("projects") or [])
        if isinstance(proj, dict) and proj.get("enabled", True) is not False
    ]
    facts_works = {
        str(w["id"]): w
        for w in (facts.get("work_experiences") or [])
        if isinstance(w, dict) and w.get("id")
    }
    active_works: list[dict[str, Any]] = []
    for work_sel in (selection.get("work_experiences") or []):
        if not isinstance(work_sel, dict) or work_sel.get("enabled", True) is False:
            continue
        raw_groups = list(work_sel.get("group_selections") or [])
        if not raw_groups:
            active_works.append(dict(work_sel))
            continue
        disabled_gids = {
            str(gs["id"])
            for gs in raw_groups
            if isinstance(gs, dict) and gs.get("id") and gs.get("enabled", True) is False
        }
        kept_groups = [
            dict(gs)
            for gs in raw_groups
            if isinstance(gs, dict) and gs.get("enabled", True) is not False
        ]
        cloned = {**work_sel, "group_selections": kept_groups}
        if disabled_gids:
            facts_work = facts_works.get(str(work_sel.get("id") or "")) or {}
            item_group = {
                str(c["id"]): str(c.get("group_id") or "")
                for c in (facts_work.get("content") or [])
                if isinstance(c, dict) and c.get("id")
            }
            cloned["fixed_content_ids"] = [
                cid
                for cid in (work_sel.get("fixed_content_ids") or [])
                if item_group.get(str(cid), "") not in disabled_gids
            ]
            cloned["candidate_content_ids"] = [
                cid
                for cid in (work_sel.get("candidate_content_ids") or [])
                if item_group.get(str(cid), "") not in disabled_gids
            ]
        active_works.append(cloned)
    return {
        **selection,
        "projects": active_projects,
        "work_experiences": active_works,
    }


def effective_fixed_min_items(selection: dict[str, Any] | ResumeSelection | None) -> int:
    """Return effective minimum items floor for fixed projects/subprojects (preserving explicit 0)."""
    if selection is None:
        return DEFAULT_FIXED_MIN_ITEMS
    raw = selection.fixed_min_items if isinstance(selection, ResumeSelection) else selection.get("fixed_min_items")
    if raw is None:
        return DEFAULT_FIXED_MIN_ITEMS
    return int(raw)


def canonical_json(model: BaseModel | dict | list) -> str:
    value = model.model_dump(mode="json") if isinstance(model, BaseModel) else model
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def payload_hash(model: BaseModel | dict | list) -> str:
    return hashlib.sha256(canonical_json(model).encode("utf-8")).hexdigest()


def empty_selection(*, confirmed: bool = False) -> ResumeSelection:
    return ResumeSelection(display_counts_confirmed=confirmed)


def _work_content_group_ids(work: WorkFact) -> set[str]:
    return {group.id for group in work.groups if group.title_kind == "content"}


def _default_work_bucket_max(facts: CandidateFacts) -> int:
    largest = 0
    for work in facts.work_experiences:
        content_ids = _work_content_group_ids(work)
        if not content_ids:
            largest = max(largest, len(work.content))
            continue
        overview_count = sum(1 for item in work.content if item.group_id not in content_ids)
        largest = max(largest, overview_count)
        for group_id in content_ids:
            largest = max(largest, sum(1 for item in work.content if item.group_id == group_id))
    return largest


def _work_selection_for_fact(item: WorkFact) -> ParentSelection:
    content_group_ids = _work_content_group_ids(item)
    content_groups = [group for group in item.groups if group.title_kind == "content"]
    if content_group_ids:
        overview_count = sum(1 for child in item.content if child.group_id not in content_group_ids)
        return ParentSelection(
            id=item.id,
            candidate_content_ids=[child.id for child in item.content],
            item_display_count=min(overview_count, MAX_SELECTION_WORK_ITEMS),
            group_selections=[
                GroupSelection(
                    id=group.id,
                    fixed=False,
                    item_display_count=min(
                        sum(1 for child in item.content if child.group_id == group.id),
                        MAX_SELECTION_WORK_ITEMS,
                    ),
                )
                for group in content_groups
            ],
        )
    return ParentSelection(
        id=item.id,
        candidate_content_ids=[child.id for child in item.content],
        item_display_count=min(len(item.content), MAX_SELECTION_WORK_ITEMS),
    )


def candidate_selection_for_facts(facts: CandidateFacts) -> ResumeSelection:
    """Reset imported selectable facts to candidates matching actual counts (unconfirmed)."""

    return ResumeSelection(
        projects=[
            ParentSelection(
                id=item.id,
                candidate_content_ids=[child.id for child in item.content],
                item_display_count=min(len(item.content), MAX_SELECTION_PROJECT_ITEMS),
            )
            for item in facts.projects
        ],
        candidate_skill_ids=[item.id for item in facts.skills],
        work_experiences=[_work_selection_for_fact(item) for item in facts.work_experiences],
        project_display_count=min(len(facts.projects), MAX_SELECTION_PROJECTS),
        project_item_display_count=min(max((len(item.content) for item in facts.projects), default=0), MAX_SELECTION_PROJECT_ITEMS),
        skill_display_count=min(len(facts.skills), MAX_SELECTION_SKILLS),
        work_item_display_count=min(_default_work_bucket_max(facts), MAX_SELECTION_WORK_ITEMS),
        display_counts_confirmed=False,
        target_pages=DEFAULT_TARGET_PAGES,
        work_subproject_order_mode=DEFAULT_WORK_SUBPROJECT_ORDER_MODE,
    )


class SelectionReferenceError(ValueError):
    def __init__(self, path: tuple, reason: str):
        super().__init__(reason)
        self.path = path
        self.reason = reason


def _reconcile_work_group_selections(existing: list[dict] | None, new_work: WorkFact) -> list[dict]:
    content_groups = [group for group in new_work.groups if group.title_kind == "content"]
    all_group_ids = {group.id for group in new_work.groups}
    existing_by_id = {entry["id"]: entry for entry in (existing or []) if entry["id"] in all_group_ids}
    reconciled: list[dict] = []
    seen: set[str] = set()
    # Keep surviving group selections (preferring content groups or already tracked groups still present).
    for group in content_groups:
        seen.add(group.id)
        if group.id in existing_by_id:
            reconciled.append(existing_by_id[group.id])
        else:
            group_count = sum(1 for child in new_work.content if child.group_id == group.id)
            reconciled.append({
                "id": group.id,
                "fixed": False,
                "item_display_count": min(group_count, MAX_SELECTION_WORK_ITEMS),
            })
    for entry in (existing or []):
        if entry["id"] in all_group_ids and entry["id"] not in seen:
            seen.add(entry["id"])
            reconciled.append(entry)
    return reconciled


def selection_after_fact_edit(previous: CandidateFacts, facts: CandidateFacts, selection: ResumeSelection) -> ResumeSelection:
    """Reconcile selection references after editing/conversion while keeping surviving choices intact."""
    value = selection.model_dump(mode="json")
    all_new_ids = {item.id for item in [*facts.basic_info, *facts.summary, *facts.education, *facts.certificates, *facts.skills]}
    all_new_ids.update(parent.id for parent in [*facts.projects, *facts.work_experiences])
    all_new_ids.update(child.id for parent in [*facts.projects, *facts.work_experiences] for child in parent.content)
    all_new_ids.update(group.id for parent in [*facts.projects, *facts.work_experiences] for group in parent.groups)

    old_child_owner: dict[str, tuple[str, str]] = {}
    new_child_owner: dict[str, tuple[str, str]] = {}
    for section in ("projects", "work_experiences"):
        for parent in getattr(previous, section):
            for child in parent.content:
                old_child_owner[child.id] = (section, parent.id)
        for parent in getattr(facts, section):
            for child in parent.content:
                new_child_owner[child.id] = (section, parent.id)

    old_skill_ids = {item.id for item in previous.skills}
    for section in ("projects", "work_experiences"):
        old = {item.id: item for item in getattr(previous, section)}
        new = {item.id: item for item in getattr(facts, section)}
        for index, item in enumerate(value[section]):
            if item["id"] in old and item["id"] not in all_new_ids:
                children = {child.id for child in old[item["id"]].content}
                if not set(item["candidate_content_ids"] + item["fixed_content_ids"]).issubset(children):
                    raise SelectionReferenceError((section, index, "content"), "所选正文不属于本条经历，请重新选择。")
        value[section] = [item for item in value[section] if not (item["id"] in old and item["id"] not in all_new_ids)]
        seen_parents = {item["id"] for item in value[section]}
        for item in value[section]:
            parent_id = item["id"]
            if parent_id not in old or parent_id not in new:
                continue
            for key in ("candidate_content_ids", "fixed_content_ids"):
                kept = []
                for identifier in item[key]:
                    was_here = old_child_owner.get(identifier) == (section, parent_id)
                    moved_to_other_parent = identifier in new_child_owner and new_child_owner[identifier] != (section, parent_id)
                    deleted_everywhere = identifier not in all_new_ids
                    # Remove deleted items or items moved between projects/work_experiences via conversion.
                    # Leave items moved to non-parent sections (e.g. education) so validation rejects invalid edits.
                    if was_here and (deleted_everywhere or moved_to_other_parent):
                        continue
                    kept.append(identifier)
                item[key] = kept
            # Add newly created or moved-in content items under this parent as candidate.
            existing = set(item["candidate_content_ids"]) | set(item["fixed_content_ids"])
            for child in new[parent_id].content:
                if child.id not in existing and old_child_owner.get(child.id) != (section, parent_id):
                    item["candidate_content_ids"].append(child.id)
            if section == "work_experiences":
                reconciled_groups = _reconcile_work_group_selections(item.get("group_selections"), new[parent_id])
                if reconciled_groups:
                    item["group_selections"] = reconciled_groups
                else:
                    item.pop("group_selections", None)
        for parent in getattr(facts, section):
            if parent.id not in old and parent.id not in seen_parents:
                entry: dict = {
                    "id": parent.id,
                    "fixed": False,
                    "candidate_content_ids": [child.id for child in parent.content],
                    "fixed_content_ids": [],
                }
                if section == "projects":
                    entry["item_display_count"] = min(len(parent.content), MAX_SELECTION_PROJECT_ITEMS)
                else:
                    reconciled_groups = _reconcile_work_group_selections(None, parent)
                    if reconciled_groups:
                        entry["group_selections"] = reconciled_groups
                        content_group_ids = _work_content_group_ids(parent)
                        overview_count = sum(1 for child in parent.content if child.group_id not in content_group_ids)
                        entry["item_display_count"] = min(overview_count, MAX_SELECTION_WORK_ITEMS)
                    else:
                        entry["item_display_count"] = min(len(parent.content), MAX_SELECTION_WORK_ITEMS)
                value[section].append(entry)
    deleted_skills = old_skill_ids - all_new_ids
    for key in ("candidate_skill_ids", "fixed_skill_ids"):
        value[key] = [identifier for identifier in value[key] if identifier not in deleted_skills]
    existing_skills = set(value["candidate_skill_ids"]) | set(value["fixed_skill_ids"])
    for skill in facts.skills:
        if skill.id not in old_skill_ids and skill.id not in existing_skills:
            value["candidate_skill_ids"].append(skill.id)
    if not value.get("display_counts_confirmed"):
        if value["project_display_count"] == 0 and facts.projects:
            value["project_display_count"] = min(len(facts.projects), MAX_SELECTION_PROJECTS)
        if value["project_item_display_count"] == 0 and any(p.content for p in facts.projects):
            value["project_item_display_count"] = min(
                max((len(p.content) for p in facts.projects), default=0),
                MAX_SELECTION_PROJECT_ITEMS,
            )
        if value["skill_display_count"] == 0 and facts.skills:
            value["skill_display_count"] = min(len(facts.skills), MAX_SELECTION_SKILLS)
        work_max = _default_work_bucket_max(facts)
        if value["work_item_display_count"] == 0 and work_max > 0:
            value["work_item_display_count"] = min(work_max, MAX_SELECTION_WORK_ITEMS)
    return ResumeSelection.model_validate(value)


def validate_selection_references(facts: CandidateFacts, selection: ResumeSelection) -> None:
    projects = {item.id: item for item in facts.projects}
    works = {item.id: item for item in facts.work_experiences}
    skills = {item.id for item in facts.skills}
    for index, selected in enumerate(selection.projects):
        if selected.id not in projects:
            raise SelectionReferenceError(("projects", index), "所选项目已不存在，请重新选择。")
        children = {item.id for item in projects[selected.id].content}
        if not set([*selected.candidate_content_ids, *selected.fixed_content_ids]).issubset(children):
            raise SelectionReferenceError(("projects", index, "content"), "所选正文不属于本条项目，请重新选择。")
    for index, selected in enumerate(selection.work_experiences):
        if selected.id not in works:
            raise SelectionReferenceError(("work_experiences", index), "所选工作经历已不存在，请重新选择。")
        work = works[selected.id]
        children = {item.id for item in work.content}
        if not set([*selected.candidate_content_ids, *selected.fixed_content_ids]).issubset(children):
            raise SelectionReferenceError(("work_experiences", index, "content"), "所选正文不属于本条工作经历，请重新选择。")
        if selected.group_selections:
            work_group_ids = {group.id for group in work.groups}
            for g_index, group_sel in enumerate(selected.group_selections):
                if group_sel.id not in work_group_ids:
                    raise SelectionReferenceError(("work_experiences", index, "group_selections", g_index), "所选工作子项目已不存在，请重新选择。")
            if not selected.enabled:
                continue
            tracked_groups = {group_sel.id for group_sel in selected.group_selections}
            group_by_child = {child.id: child.group_id for child in work.content}
            overview_limit = selected.item_display_count if selected.item_display_count is not None else selection.work_item_display_count
            overview_fixed = sum(1 for cid in selected.fixed_content_ids if group_by_child.get(cid) not in tracked_groups)
            if overview_fixed > overview_limit:
                raise SelectionReferenceError(("work_experiences", index, "fixed_content_ids"), "公司概览固定条目超出本项展示上限。")
            allowed_in_work = set(selected.fixed_content_ids) | set(selected.candidate_content_ids)
            for g_index, group_sel in enumerate(selected.group_selections):
                if not group_sel.enabled:
                    continue
                eff_limit = group_sel.item_display_count if group_sel.item_display_count is not None else selection.work_item_display_count
                fixed_in_group = sum(1 for cid in selected.fixed_content_ids if group_by_child.get(cid) == group_sel.id)
                if fixed_in_group > eff_limit:
                    raise SelectionReferenceError(("work_experiences", index, "group_selections", g_index), "工作子项目固定条目超出本子项目展示上限。")
                if group_sel.fixed:
                    has_usable = any(group_by_child.get(cid) == group_sel.id for cid in allowed_in_work)
                    if eff_limit < 1 or not has_usable:
                        raise SelectionReferenceError(("work_experiences", index, "group_selections", g_index), "固定工作子项目至少需要 1 条可用要点且展示上限不能为 0。")
    if not set([*selection.fixed_skill_ids, *selection.candidate_skill_ids]).issubset(skills):
        index = next(index for index, identifier in enumerate([*selection.fixed_skill_ids, *selection.candidate_skill_ids]) if identifier not in skills)
        raise SelectionReferenceError(("skills", index), "所选技能已不存在，请重新选择。")
