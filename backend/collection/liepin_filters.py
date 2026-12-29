"""Verified Liepin single-select URL filter allowlist and search URL builder."""

from __future__ import annotations

import re
from collections.abc import Mapping
from urllib.parse import urlencode

LIEPIN_FILTER_ORDER: tuple[str, ...] = (
    "salaryCode",
    "workYearCode",
    "eduLevel",
    "sortType",
)

LIEPIN_FILTER_OPTIONS: dict[str, dict[str, str]] = {
    "salaryCode": {
        "": "不限",
        "1": "10万以下",
        "2": "10-15万",
        "3": "16-20万",
    },
    "workYearCode": {
        "": "不限",
        "0$1": "1年以内",
        "1$3": "1-3年",
        "3$5": "3-5年",
    },
    "eduLevel": {
        "": "不限",
        "050": "大专",
        "040": "本科",
    },
    "sortType": {
        "": "默认排序",
        "2": "最新",
    },
}

LIEPIN_FILTER_LABELS: dict[str, str] = {
    "salaryCode": "页面年薪档位（猎聘官网年薪筛选，区别于本地月薪筛选）",
    "workYearCode": "工作经验",
    "eduLevel": "学历要求",
    "sortType": "排序方式",
}


def liepin_filter_schema() -> list[dict]:
    """Return config-driven single-select filter metadata for frontend rendering."""
    return [
        {
            "key": key,
            "label": LIEPIN_FILTER_LABELS[key],
            "multi": False,
            "options": [
                {"value": value, "label": label}
                for value, label in LIEPIN_FILTER_OPTIONS[key].items()
            ],
        }
        for key in LIEPIN_FILTER_ORDER
    ]


def validate_liepin_filters(filters: Mapping[str, object] | None) -> dict[str, str]:
    """Validate Liepin single-select filters against the strict allowlist, omitting empty values."""
    if filters is None:
        return {}
    if not isinstance(filters, Mapping):
        raise ValueError("INVALID_LIEPIN_FILTERS")
    unknown = [key for key in filters if key not in LIEPIN_FILTER_OPTIONS]
    if unknown:
        raise ValueError(f"UNKNOWN_LIEPIN_FILTER:{unknown[0]}")
    normalized: dict[str, str] = {}
    for key in LIEPIN_FILTER_ORDER:
        if key not in filters:
            continue
        raw_value = filters[key]
        if raw_value is None:
            continue
        if not isinstance(raw_value, str):
            raise ValueError(f"INVALID_LIEPIN_FILTER_VALUE:{key}")
        value = raw_value.strip()
        if value not in LIEPIN_FILTER_OPTIONS[key]:
            raise ValueError(f"INVALID_LIEPIN_FILTER_VALUE:{key}")
        if value:
            normalized[key] = value
    return normalized


def build_liepin_search_url(
    keyword: str,
    city_code: str,
    page: int = 1,
    filters: Mapping[str, object] | None = None,
    origin: str = "https://www.liepin.com",
) -> str:
    """Build a verified Liepin search URL with 0-indexed currentPage and strict parameter allowlist."""
    clean_keyword = str(keyword or "").strip()
    if not clean_keyword:
        raise ValueError("LIEPIN_KEYWORD_REQUIRED")
    clean_city_code = str(city_code or "").strip()
    if not re.fullmatch(r"\d+", clean_city_code):
        raise ValueError("INVALID_LIEPIN_CITY_CODE")
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        raise ValueError("INVALID_LIEPIN_PAGE")
    clean_origin = str(origin or "").strip().rstrip("/")
    if not clean_origin:
        raise ValueError("INVALID_LIEPIN_ORIGIN")

    validated_filters = validate_liepin_filters(filters)
    params: list[tuple[str, str]] = [
        ("key", clean_keyword),
        ("city", clean_city_code),
        ("dq", clean_city_code),
        ("currentPage", str(page - 1)),
    ]
    for key in LIEPIN_FILTER_ORDER:
        if key in validated_filters:
            params.append((key, validated_filters[key]))
    return f"{clean_origin}/zhaopin/?{urlencode(params)}"
