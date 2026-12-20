from __future__ import annotations

from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator

from backend.collection.cities import city_code
from backend.collection.filters import normalize_city
from backend.collection.search_filters import OPTIONS


class SearchSnapshot(BaseModel):
    model_config = {"extra": "forbid"}
    filter_version: Literal[2] = 2
    keywords: list[str] = Field(default_factory=lambda: ["Python"], min_length=1, max_length=1)
    cities: list[str] = Field(default_factory=lambda: ["广州"], min_length=1, max_length=1)
    salary_band: str | None = None
    accepted_types: list[Literal["full_time", "part_time", "internship"]] = Field(default_factory=lambda: ["full_time"], max_length=1)
    experience: list[str] = Field(default_factory=list)
    education: list[str] = Field(default_factory=list)
    company_size: list[str] = Field(default_factory=list)
    connector_mode: Literal["fixture", "chrome"] = "fixture"
    cdp_url: str | None = None

    @field_validator("salary_band")
    @classmethod
    def known_salary(cls, value):
        if value is not None and value not in OPTIONS["salary_band"]:
            raise ValueError("UNKNOWN_SALARY_BAND")
        return value

    @field_validator("experience", "education", "company_size")
    @classmethod
    def known_selections(cls, values, info):
        if any(value not in OPTIONS[info.field_name] for value in values):
            raise ValueError(f"UNKNOWN_{info.field_name.upper()}")
        return list(dict.fromkeys(values))

    @field_validator("keywords", "cities")
    @classmethod
    def non_blank(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip() for value in values]
        if not cleaned or any(not value or ":" in value for value in cleaned):
            raise ValueError("至少保留一项")
        return list(dict.fromkeys(cleaned))

    @field_validator("cities")
    @classmethod
    def known_cities(cls, values: list[str], info: ValidationInfo) -> list[str]:
        if not (info.context and info.context.get("frozen_city")):
            city_code(values[0])
        return values

    @model_validator(mode="after")
    def validate_connector(self):
        if self.connector_mode == "fixture":
            if self.cdp_url is not None:
                raise ValueError("CDP_REQUIRES_CHROME_MODE")
        else:
            if not self.cdp_url:
                raise ValueError("CDP_URL_REQUIRED")
            parsed = urlsplit(self.cdp_url)
            try:
                port = parsed.port
            except ValueError as exc:
                raise ValueError("INVALID_CDP_PORT") from exc
            if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"} or not port or parsed.username or parsed.password or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
                raise ValueError("LOOPBACK_CDP_REQUIRED")
        return self


class CollectionSettings(BaseModel):
    max_batches_per_combo: int = Field(default=5, ge=1, le=10)
    delay_multiplier: float = Field(default=1.5, ge=1, le=5)
    daily_list_limit: int = Field(default=60, ge=1, le=150)
    daily_detail_limit: int = Field(default=150, ge=1, le=2000)
    refresh_existing_jobs: bool = False
    refresh_encounter_interval: int = Field(default=5, strict=True, ge=3, le=20)
    skip_headhunter: bool = False
    skip_daily_or_hourly: bool = False
    skip_inactive_hr: bool = False


class CreateTaskRequest(BaseModel):
    fixture_id: Literal["local-basic", "local-safety"] = "local-basic"
    search: SearchSnapshot = Field(default_factory=SearchSnapshot)
    settings: CollectionSettings = Field(default_factory=CollectionSettings)


class TaskResponse(BaseModel):
    id: str
    platform: Literal["boss"]
    fixture_id: str
    status: str
    stop_reason: str
    search: dict
    settings: dict
    counts: dict[str, int]
    created_at: str
    updated_at: str


class Card(BaseModel):
    stable_job_id: str
    url: str
    title: str
    company: str
    city: str = ""
    salary: str = ""
    experience: str = ""
    education: str = ""
    employment_type: str = "unknown"

    _city_only = field_validator("city")(normalize_city)


class Detail(BaseModel):
    raw_text: str
    acquired_at: str
    salary: str = ""
    benefits_text: str = ""
    unavailable_reason: str = ""
    hr_name: str = ""
    hr_title: str = ""
    hr_active: str = ""
