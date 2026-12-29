from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class ApprovalItem(BaseModel):
    job_id: int = Field(gt=0)
    resume_version_id: str | None = Field(default=None, min_length=1, max_length=100)
    greeting_version_id: str = Field(min_length=1, max_length=100)
    send_images: bool

    @model_validator(mode="after")
    def validate_resume_required_for_images(self) -> ApprovalItem:
        if self.send_images and not self.resume_version_id:
            raise ValueError("RESUME_VERSION_REQUIRED_FOR_IMAGES")
        return self


class ApproveRequest(BaseModel):
    batch_id: str = Field(pattern=r"^approval-[a-zA-Z0-9_-]{8,80}$")
    items: list[ApprovalItem] = Field(min_length=1, max_length=50)

    @field_validator("items")
    @classmethod
    def distinct_jobs(cls, items: list[ApprovalItem]) -> list[ApprovalItem]:
        if len({item.job_id for item in items}) != len(items):
            raise ValueError("DUPLICATE_JOB")
        return items


FollowupStatus = Literal["pending_contact", "awaiting_reply", "communicating", "interviewable", "offer", "rejected", "hidden"]
FollowupAction = Literal["awaiting_reply", "communicating", "interviewable", "offer", "rejected", "hidden", "restore"]


class FollowupRequest(BaseModel):
    status: FollowupAction
    expected_version_seq: int = Field(ge=0, strict=True)
    resume_version_id: str | None = Field(default=None, min_length=1, max_length=100)
