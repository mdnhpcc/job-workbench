"""The collection catalog; empty selections use the platform's defaults.

Codes selectively verified against BossHunter collection/platforms/boss.py.
Actual '经验不限' / '学历不限' categories are distinct from an empty search.
"""
from __future__ import annotations

from backend.collection.cities import SNAPSHOT_CITY_CODE

OPTIONS = {
    "accepted_types": {"full_time": ("全职", "1901"), "part_time": ("兼职", "1903"), "internship": ("实习", "1902")},
    "salary_band": {"below_3k": ("3K以下", "402"), "3_5k": ("3-5K", "403"), "5_10k": ("5-10K", "404"), "10_20k": ("10-20K", "405"), "20_50k": ("20-50K", "406"), "above_50k": ("50K以上", "407")},
    "experience": {"any_experience": ("经验不限", "101"), "graduate": ("应届生", "102"), "under_1": ("1年以内", "103"), "1_3": ("1-3年", "104"), "3_5": ("3-5年", "105"), "5_10": ("5-10年", "106"), "over_10": ("10年以上", "107"), "student": ("在校生", "108")},
    "education": {"any_degree": ("学历不限", "201"), "college": ("大专", "202"), "bachelor": ("本科", "203"), "master": ("硕士", "204"), "doctor": ("博士", "205"), "high_school": ("高中", "206"), "technical": ("中专/中技", "208"), "below_middle": ("初中及以下", "209")},
    "company_size": {"0_20": ("0-20人", "301"), "20_99": ("20-99人", "302"), "100_499": ("100-499人", "303"), "500_999": ("500-999人", "304"), "1000_9999": ("1000-9999人", "305"), "over_10000": ("10000人以上", "306")},
}
PARAMETERS = {"accepted_types": "jobType", "salary_band": "salary", "experience": "experience", "education": "degree", "company_size": "scale"}


def catalog() -> dict:
    return {field: [{"value": value, "label": label} for value, (label, _) in choices.items()] for field, choices in OPTIONS.items()}


def validate_snapshot(search: dict, *, stored: bool = False) -> None:
    # Old snapshots remain readable, but are never widened or silently migrated.
    if search.get("filter_version") != 2 or "minimum_salary_k" in search:
        raise ValueError("LEGACY_SEARCH_REQUIRES_NEW_TASK")
    from backend.collection.schemas import SearchSnapshot
    fields = {key: value for key, value in search.items() if key != SNAPSHOT_CITY_CODE}
    SearchSnapshot.model_validate(fields, context={"platform": "boss", "frozen_city": stored or SNAPSHOT_CITY_CODE in search})


def selected_filters(search: dict) -> dict[str, list[tuple[str, str]]]:
    validate_snapshot(search)
    selections = {}
    for field, options in OPTIONS.items():
        values = search.get(field)
        if values:
            if isinstance(values, str):
                values = [values]
            selections[PARAMETERS[field]] = [options[value] for value in values]
    return selections
