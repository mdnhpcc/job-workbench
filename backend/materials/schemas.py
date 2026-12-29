from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator

from backend.materials.themes import ResumeThemeId
from backend.profiles.schemas import ResumeSectionKey, StrictModel, validate_section_order


class CreateMaterialRequest(StrictModel):
    mode: Literal["fake", "production"] = "fake"
    job_id: int = Field(gt=0)
    review_item_id: int | None = Field(default=None, gt=0)
    request_kind: Literal["both", "resume", "greeting"] = "both"
    greeting_preference: str = Field(default="", max_length=1000)


class BatchMaterialRequest(StrictModel):
    mode: Literal["fake", "production"] = "fake"
    job_ids: list[int] = Field(min_length=1, max_length=50)
    request_kind: Literal["both", "resume", "greeting"] = "both"
    greeting_preference: str = Field(default="", max_length=1000)

    @field_validator("job_ids")
    @classmethod
    def unique_jobs(cls, value: list[int]) -> list[int]:
        if len(value) != len(set(value)) or any(item <= 0 for item in value):
            raise ValueError("job_ids must be unique positive integers")
        return value


class EditGreetingRequest(StrictModel):
    request_id: str = Field(min_length=1, max_length=100)
    resume_version_id: str | None = Field(default=None, max_length=100)
    expected_current_greeting_id: str | None = Field(default=None, max_length=100)
    text: str = Field(min_length=1, max_length=1000)
    evidence_ids: list[str] = Field(min_length=1, max_length=20)


class RegenerateGreetingRequest(StrictModel):
    request_id: str = Field(min_length=1, max_length=100)
    resume_version_id: str | None = Field(default=None, max_length=100)
    expected_current_greeting_id: str | None = Field(default=None, max_length=100)


class ReflowRequest(StrictModel):
    resume_version_id: str = Field(min_length=1, max_length=100)
    expected_current_resume_id: str = Field(min_length=1, max_length=100)
    font_size_px: float = Field(default=12.0, ge=11.0, le=15.0)
    line_height: float = Field(default=1.42, ge=1.22, le=1.65)
    page_margin_mm: int = Field(default=11, ge=8, le=22)
    theme_id: ResumeThemeId | None = Field(default=None)


class SourceOrderRequest(StrictModel):
    resume_version_id: str = Field(min_length=1, max_length=100)
    expected_current_resume_id: str = Field(min_length=1, max_length=100)
    project_ids: list[str]
    project_content_ids: dict[str, list[str]]
    skill_ids: list[str]
    work_content_ids: dict[str, list[str]]
    section_order: list[ResumeSectionKey] | None = None

    @field_validator("section_order")
    @classmethod
    def valid_section_order(cls, value: list[ResumeSectionKey] | None) -> list[ResumeSectionKey] | None:
        return validate_section_order(value)  # type: ignore[return-value]


class PrepareInterviewRequest(StrictModel):
    resume_version_id: str = Field(min_length=1, max_length=100)
    interview_round: Literal["round1", "round2", "hr"] = "round1"
    interview_mode: Literal["simulation", "training"] = "simulation"
    followup_style: Literal["intensive", "standard"] = "intensive"
    duration_minutes: Literal[15, 30, 45] = 30
    extra_context: str = Field(default="", max_length=1000)
    include_job_note: bool = False
    include_jd_hard_gaps: bool = False
    include_past_exposed_gaps: bool = False


class InterviewRecordCreateRequest(StrictModel):
    round_name: str = Field(max_length=100)
    interview_at: str | None = Field(default=None, max_length=64)
    resume_version_id: str | None = Field(default=None, max_length=100)
    notes_text: str = Field(default="", max_length=20000)
    external_debrief_text: str = Field(default="", max_length=50000)
    exposed_gaps: list[str] = Field(default_factory=list, max_length=50)


class InterviewRecordUpdateRequest(InterviewRecordCreateRequest):
    pass


class ExtractExposedGapsRequest(StrictModel):
    debrief_text: str = Field(default="", max_length=50000)
