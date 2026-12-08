from __future__ import annotations

from typing import Any


DEFAULT_POLICY = {
    "threshold": 75,
    "single_day_off_adjustment": -20,
    "double_day_off_adjustment": 0,
    "alternate_weekends_adjustment": 0,
    "full_insurance_housing_fund_adjustment": 0,
    "bonus_preference_points": 0,
    "bonus_preference_cap": 10,
    "aggregation_version": "deterministic-sum-v2",
}


def project_review(review: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    if review.get("decision_type") == "early_exit":
        return {
            "decision_type": "early_exit",
            "base_score": None,
            "benefit_adjustment": 0,
            "bonus_adjustment": 0,
            "bonus_matched_count": 0,
            "total_adjustment": 0,
            "final_score": None,
            "excluded_by_bottom_line": False,
            "eligible": False,
            "threshold": int(policy["threshold"]),
        }
    schedule = review["benefits"]["work_schedule"]["category"]
    insurance = review["benefits"]["social_insurance_housing_fund"]["category"]
    schedule_adjustment = {
        "single_day_off": policy["single_day_off_adjustment"],
        "double_day_off": policy["double_day_off_adjustment"],
        "alternate_weekends": policy["alternate_weekends_adjustment"],
        "unknown": 0,
    }.get(schedule, 0)
    insurance_adjustment = policy["full_insurance_housing_fund_adjustment"] if insurance == "full" else 0
    benefit_adjustment = int(schedule_adjustment) + int(insurance_adjustment)
    bonus_matched_count = sum(1 for item in review.get("bonus_checks", []) if item.get("status") == "match")
    points_per_match = int(policy.get("bonus_preference_points", 0))
    bonus_cap = int(policy.get("bonus_preference_cap", 10))
    bonus_adjustment = min(bonus_matched_count * points_per_match, bonus_cap)
    total_adjustment = benefit_adjustment + bonus_adjustment
    base_score = int(review["base_score"])
    final_score = base_score + total_adjustment
    excluded = any(item["status"] == "hit" for item in review["bottom_line_checks"])
    return {
        "decision_type": "full",
        "base_score": base_score,
        "benefit_adjustment": benefit_adjustment,
        "bonus_adjustment": bonus_adjustment,
        "bonus_matched_count": bonus_matched_count,
        "total_adjustment": total_adjustment,
        "final_score": final_score,
        "excluded_by_bottom_line": excluded,
        "eligible": not excluded and base_score >= int(policy["threshold"]),
        "threshold": int(policy["threshold"]),
    }


def policy_conflict_warnings(
    policy: dict[str, Any],
    hard_limits: list[str],
    bonus_preferences: list[str] = (),
) -> list[str]:
    limits_text = "\n".join(hard_limits)
    bonus_text = "\n".join(bonus_preferences)
    warnings: list[str] = []
    if "单休" in limits_text and policy["single_day_off_adjustment"] != 0:
        warnings.append("单休同时出现在硬性底线和福利调整中，请检查是否重复配置。")
    if ("双休" in limits_text or "大小周" in limits_text) and (
        policy["double_day_off_adjustment"] != 0 or policy["alternate_weekends_adjustment"] != 0
    ):
        warnings.append("工作制同时出现在硬性底线和福利调整中，请检查是否重复配置。")
    if ("五险" in limits_text or "公积金" in limits_text) and policy["full_insurance_housing_fund_adjustment"] != 0:
        warnings.append("五险一金同时出现在硬性底线和福利调整中，请检查是否重复配置。")

    if "单休" in bonus_text and policy["single_day_off_adjustment"] != 0:
        warnings.append("加分偏好与「单休」福利调分存在重叠，若加分分值大于 0 可能重复计分。")
    if ("双休" in bonus_text or "做五休二" in bonus_text) and policy["double_day_off_adjustment"] != 0:
        warnings.append("加分偏好包含「双休」且双休福利调分非 0，请注意避免重复计分。")
    if "大小周" in bonus_text and policy["alternate_weekends_adjustment"] != 0:
        warnings.append("加分偏好包含「大小周」且大小周福利调分非 0，请注意避免重复计分。")
    if ("五险" in bonus_text or "公积金" in bonus_text or "社保" in bonus_text) and policy[
        "full_insurance_housing_fund_adjustment"
    ] != 0:
        warnings.append("加分偏好包含「五险一金/社保」且五险一金福利调分非 0，请注意避免重复计分。")
    return warnings

