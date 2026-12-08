from __future__ import annotations

from typing import Literal

from pydantic import Field

from backend.profiles.schemas import StrictModel


class CreateReviewBatchRequest(StrictModel):
    mode: Literal["fake", "production"] = "fake"
    job_ids: list[int] = Field(default_factory=list, max_length=50)
    quantity: int | None = Field(default=None, ge=1, le=50)
    search: str = Field(default="", max_length=160)
    filter_by_salary: bool = False
    reasoning_effort: Literal["low", "high"] = "high"
    auto_generate_greetings: bool = True


class SavePolicyRequest(StrictModel):
    expected_policy_id: str
    threshold: int = Field(ge=0, le=100)
    single_day_off_adjustment: int = Field(ge=-20, le=0)
    double_day_off_adjustment: int = Field(ge=-10, le=10)
    alternate_weekends_adjustment: int = Field(ge=-10, le=10)
    full_insurance_housing_fund_adjustment: int = Field(ge=-10, le=10)
    bonus_preference_points: int = Field(default=0, ge=0, le=10)
    bonus_preference_cap: int = Field(default=10, ge=0, le=20)

