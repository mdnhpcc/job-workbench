from __future__ import annotations

from pydantic import BaseModel, Field


PARSER_VERSION = "stage3-parser-v2"
CLEANING_VERSION = "stage3-cleaning-v1"
REDACTION_VERSION = "stage3-redaction-v1"
PAYLOAD_SCHEMA_VERSION = "shared-jd-v1"


class Evidence(BaseModel):
    id: str
    section: str
    text: str


class SharedPayload(BaseModel):
    title: str
    city: str
    salary: str
    experience: str
    education: str
    completeness: str
    duties: list[str] = Field(default_factory=list)
    requirements: list[str] = Field(default_factory=list)
    benefits: list[str] = Field(default_factory=list)
    unclassified: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)
    evidence: list[Evidence] = Field(default_factory=list)

