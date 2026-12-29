from __future__ import annotations

from contextvars import ContextVar
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator

from backend.collection.filters import normalize_city
from backend.collection.job51_filters import JOB51_FILTER_OPTIONS, normalize_job51_salary_codes
from backend.collection.liepin_filters import LIEPIN_FILTER_OPTIONS
from backend.collection.search_filters import OPTIONS
from backend.collection.zhilian_filters import ZHILIAN_FILTER_OPTIONS, normalize_zhilian_salary_code
from backend.platforms import is_valid_external_url, validate_platform
from backend.profiles.schemas import StrictModel

_ACTIVE_TASK_PLATFORM: ContextVar[str | None] = ContextVar("_ACTIVE_TASK_PLATFORM", default=None)


class LiepinFilters(BaseModel):
    model_config = {"extra": "forbid"}
    salaryCode: str = ""
    workYearCode: str = ""
    eduLevel: str = ""
    sortType: str = ""

    @field_validator("salaryCode", "workYearCode", "eduLevel", "sortType")
    @classmethod
    def known_liepin_option(cls, value: str, info: ValidationInfo) -> str:
        cleaned = str(value or "").strip()
        allowed = LIEPIN_FILTER_OPTIONS[str(info.field_name)]
        if cleaned not in allowed:
            raise ValueError(f"UNKNOWN_LIEPIN_{str(info.field_name).upper()}")
        return cleaned


class Job51Filters(BaseModel):
    model_config = {"extra": "forbid"}
    salary: list[str] = Field(default_factory=list)
    workYear: list[str] = Field(default_factory=list)
    degree: list[str] = Field(default_factory=list)
    jobType: list[str] = Field(default_factory=list)
    companyType: list[str] = Field(default_factory=list)
    companySize: list[str] = Field(default_factory=list)

    @field_validator("salary", mode="before")
    @classmethod
    def known_job51_salary(cls, value: object, info: ValidationInfo) -> list[str]:
        ctx = info.context or {}
        allow_legacy = bool(ctx.get("stored"))
        try:
            return normalize_job51_salary_codes(value, allow_legacy=allow_legacy)
        except ValueError as exc:
            raise ValueError("UNKNOWN_JOB51_SALARY") from exc

    @field_validator("workYear", "degree", "jobType", "companyType", "companySize")
    @classmethod
    def known_job51_multi(cls, values: list[str], info: ValidationInfo) -> list[str]:
        field_name = str(info.field_name)
        allowed = JOB51_FILTER_OPTIONS[field_name]
        cleaned_list: list[str] = []
        for raw in values:
            cleaned = str(raw or "").strip()
            if not cleaned or cleaned not in allowed:
                raise ValueError(f"UNKNOWN_JOB51_{field_name.upper()}")
            cleaned_list.append(cleaned)
        return list(dict.fromkeys(cleaned_list))


class ZhilianFilters(BaseModel):
    model_config = {"extra": "forbid"}
    sl: str = ""
    el: list[str] = Field(default_factory=list)
    we: list[str] = Field(default_factory=list)
    ct: list[str] = Field(default_factory=list)
    fs: list[str] = Field(default_factory=list)
    cs: list[str] = Field(default_factory=list)
    et: list[str] = Field(default_factory=list)

    @field_validator("sl")
    @classmethod
    def known_zhilian_salary(cls, value: str) -> str:
        cleaned = normalize_zhilian_salary_code(value)
        if cleaned not in ZHILIAN_FILTER_OPTIONS["sl"]:
            raise ValueError("UNKNOWN_ZHILIAN_SL")
        return cleaned

    @field_validator("el", "we", "ct", "fs", "cs", "et")
    @classmethod
    def known_zhilian_multi(cls, values: list[str], info: ValidationInfo) -> list[str]:
        field_name = str(info.field_name)
        allowed = ZHILIAN_FILTER_OPTIONS[field_name]
        cleaned_list: list[str] = []
        for raw in values:
            cleaned = str(raw or "").strip()
            if not cleaned or cleaned not in allowed:
                raise ValueError(f"UNKNOWN_ZHILIAN_{field_name.upper()}")
            cleaned_list.append(cleaned)
        return list(dict.fromkeys(cleaned_list))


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
    liepin_filters: LiepinFilters | None = None
    job51_filters: Job51Filters | None = None
    zhilian_filters: ZhilianFilters | None = None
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
        ctx = info.context or {}
        if ctx.get("frozen_city"):
            return values
        platform = ctx.get("platform") or _ACTIVE_TASK_PLATFORM.get() or "boss"
        from backend.collection.adapters import default_registry
        registry = default_registry()
        if str(platform) in registry.platforms():
            registry.get(str(platform)).resolve_city_code(values[0])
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
    filter_irrelevant_titles: bool = False


class CreateTaskRequest(BaseModel):
    platform: str = "boss"
    fixture_id: Literal["local-basic", "local-safety"] = "local-basic"
    search: SearchSnapshot = Field(default_factory=SearchSnapshot)
    settings: CollectionSettings = Field(default_factory=CollectionSettings)

    @field_validator("platform")
    @classmethod
    def known_platform(cls, value: str) -> str:
        from backend.collection.adapters import default_registry
        cleaned = str(value or "").strip().lower()
        if cleaned not in default_registry().platforms():
            raise ValueError("UNSUPPORTED_COLLECTION_PLATFORM")
        return cleaned

    @model_validator(mode="wrap")
    @classmethod
    def route_platform_validation(cls, data, handler):
        if not isinstance(data, dict):
            return handler(data)
        raw_platform = str(data.get("platform", "boss") or "boss").strip().lower()
        token = _ACTIVE_TASK_PLATFORM.set(raw_platform)
        try:
            return handler(data)
        finally:
            _ACTIVE_TASK_PLATFORM.reset(token)

    @model_validator(mode="before")
    @classmethod
    def apply_platform_defaults_and_city_normalization(cls, data):
        if not isinstance(data, dict):
            return data
        from backend.collection.adapters import default_registry
        registry = default_registry()
        raw_platform = str(data.get("platform", "boss") or "boss").strip().lower()
        if raw_platform not in registry.platforms():
            return data
        adapter = registry.get(raw_platform)
        updated = dict(data)
        updated["platform"] = adapter.platform
        defaults = adapter.default_settings()
        raw_settings = updated.get("settings")
        if raw_settings is None:
            updated["settings"] = dict(defaults)
        elif isinstance(raw_settings, dict):
            updated["settings"] = {**defaults, **raw_settings}
        raw_search = updated.get("search")
        if isinstance(raw_search, dict) and isinstance(raw_search.get("cities"), list):
            norm_cities = [
                adapter.normalize_city_name(c) if isinstance(c, str) else c
                for c in raw_search["cities"]
            ]
            updated["search"] = {**raw_search, "cities": norm_cities}
        return updated

    @model_validator(mode="after")
    def validate_platform_constraints(self):
        from backend.collection.adapters import default_registry
        adapter = default_registry().get(self.platform)
        if self.platform != "liepin" and self.search.liepin_filters is not None:
            code = "LIEPIN_FILTERS_NOT_ALLOWED_FOR_BOSS" if self.platform == "boss" else "LIEPIN_FILTERS_ONLY_FOR_LIEPIN"
            raise ValueError(code)
        if self.platform != "51job" and self.search.job51_filters is not None:
            raise ValueError("JOB51_FILTERS_ONLY_FOR_51JOB")
        if self.platform != "zhilian" and self.search.zhilian_filters is not None:
            raise ValueError("ZHILIAN_FILTERS_ONLY_FOR_ZHILIAN")
        adapter.resolve_city_code(self.search.cities[0])
        limits = adapter.settings_limits()
        prefix = self.platform.upper()
        field_error_codes = {
            "max_batches_per_combo": f"{prefix}_MAX_BATCHES_OUT_OF_RANGE",
            "delay_multiplier": f"{prefix}_DELAY_MULTIPLIER_OUT_OF_RANGE",
            "daily_list_limit": f"{prefix}_DAILY_LIST_LIMIT_OUT_OF_RANGE",
            "daily_detail_limit": f"{prefix}_DAILY_DETAIL_LIMIT_OUT_OF_RANGE",
            "refresh_encounter_interval": f"{prefix}_REFRESH_INTERVAL_OUT_OF_RANGE",
        }
        for field_name, bounds in limits.items():
            value = getattr(self.settings, field_name)
            if value < bounds["min"] or value > bounds["max"]:
                raise ValueError(field_error_codes.get(field_name, f"{prefix}_{field_name.upper()}_OUT_OF_RANGE"))
        return self


class TaskResponse(BaseModel):
    id: str
    platform: str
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
    inline_detail_raw_text: str = Field(default="", exclude=True)
    inline_detail_acquired_at: str = Field(default="", exclude=True)

    _city_only = field_validator("city")(normalize_city)


class Detail(BaseModel):
    raw_text: str
    acquired_at: str
    salary: str = ""
    company: str = ""
    title: str = ""
    city: str = ""
    detail_url: str = ""
    employment_type: str = ""
    benefits_text: str = ""
    unavailable_reason: str = ""
    hr_name: str = ""
    hr_title: str = ""
    hr_active: str = ""


class ManualJobIngestRequest(StrictModel):
    jd_text: str
    platform: str | None = None
    source_url: str | None = None
    title: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=80)
    salary: str | None = Field(default=None, max_length=80)
    conflict_action: Literal["detect", "reuse", "update_detail", "force_create"] = "detect"
    target_job_id: int | None = Field(default=None, gt=0, strict=True)

    @field_validator("jd_text")
    @classmethod
    def validate_jd_text(cls, value: str) -> str:
        cleaned = str(value or "").strip()
        if len(cleaned) < 20:
            raise ValueError("JD_TEXT_TOO_SHORT")
        if len(cleaned) > 50000:
            raise ValueError("JD_TEXT_TOO_LONG")
        return cleaned

    @field_validator("platform")
    @classmethod
    def validate_optional_platform(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        return validate_platform(cleaned)

    @field_validator("source_url")
    @classmethod
    def validate_optional_source_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if len(cleaned) > 2000:
            raise ValueError("SOURCE_URL_TOO_LONG")
        if not is_valid_external_url(cleaned):
            raise ValueError("INVALID_SOURCE_URL")
        return cleaned

    @field_validator("title", "company", "city", "salary")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None
