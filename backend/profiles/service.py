from __future__ import annotations

from typing import Any

from backend.profiles.imports import ImportManager
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import CandidateFacts, JobPreferences, ResumeSelection, candidate_selection_for_facts, empty_selection


def _is_blank_unconfirmed_selection(selection: ResumeSelection | None) -> bool:
    if selection is None:
        return True
    return (
        not selection.display_counts_confirmed
        and not selection.projects
        and not selection.work_experiences
        and not selection.fixed_skill_ids
        and not selection.candidate_skill_ids
        and selection.project_display_count == 0
        and selection.project_item_display_count == 0
        and selection.skill_display_count == 0
        and selection.work_item_display_count == 0
    )


class ProfileService:
    def __init__(self, repository: ProfileRepository, imports: ImportManager):
        self.repository = repository
        self.imports = imports

    def current(self) -> dict[str, Any]:
        return {
            "facts": self.repository.current_fact(),
            "preferences": self.repository.current_preference(),
            "selection": self.repository.current_selection(),
        }

    def save_fact(
        self,
        payload: CandidateFacts,
        expected_fact_id: str | None,
        selection: ResumeSelection | None,
        preview_id: str | None,
        handled_unclassified_sources: list[str] | None = None,
        unclassified_resolutions: list[dict] | None = None,
        review_confirmed: bool = False,
    ) -> dict[str, Any]:
        reviewed = self.imports.reviewed_preview(preview_id, handled_unclassified_sources or [], payload, unclassified_resolutions, review_confirmed) if preview_id else None
        if preview_id:
            if not self.imports.has_preview(preview_id):
                raise ValueError("unknown preview")
            selected = candidate_selection_for_facts(payload)
            source = {"kind": "import", "preview_id": preview_id, "replaced_current": True,
                      "reviewed_import": reviewed, "handled_unclassified_sources": handled_unclassified_sources or []}
        else:
            if expected_fact_id is None and _is_blank_unconfirmed_selection(selection):
                selected = candidate_selection_for_facts(payload)
            else:
                selected = selection or empty_selection(confirmed=False)
            source = {"kind": "manual", "replaced_current": False}
        fact, saved_selection = self.repository.publish_fact(payload, selected, source, expected_fact_id)
        return {"facts": fact, "selection": saved_selection}

    def save_preference(self, payload: JobPreferences, expected_id: str | None) -> dict[str, Any]:
        return self.repository.save_preference(payload, expected_id)

    def save_selection(self, payload: ResumeSelection, expected_fact_id: str, expected_selection_id: str | None) -> dict[str, Any]:
        return self.repository.save_selection(payload, expected_fact_id, expected_selection_id)
