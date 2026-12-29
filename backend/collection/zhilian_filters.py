"""Verified Zhilian (智联招聘) 7-group official /jobs/ filter allowlist and search URL builder."""

from __future__ import annotations

from collections.abc import Mapping
import re
from urllib.parse import urlencode

ZHILIAN_FILTER_ORDER: tuple[str, ...] = (
    "sl",
    "el",
    "we",
    "ct",
    "fs",
    "cs",
    "et",
)

ZHILIAN_SINGLE_SELECT_KEYS: frozenset[str] = frozenset({"sl"})
ZHILIAN_MULTI_SELECT_KEYS: frozenset[str] = frozenset(
    {"el", "we", "ct", "fs", "cs", "et"}
)
ZHILIAN_UNLIMITED_SALARY_CODE = "0000,9999999"

ZHILIAN_FILTER_OPTIONS: dict[str, dict[str, str]] = {
    "sl": {
        "": "不限",
        "0000,4000": "4K以下",
        "4001,6000": "4K-6K",
        "6001,8000": "6K-8K",
        "8001,10000": "8K-10K",
        "10001,15000": "10K-15K",
        "15001,25000": "15K-25K",
        "25001,35000": "25K-35K",
        "35001,50000": "35K-50K",
        "50001,9999999": "50K以上",
    },
    "el": {
        "9": "初中及以下",
        "7": "高中",
        "12": "中专/中技",
        "5": "大专",
        "4": "本科",
        "3": "硕士",
        "10": "MBA/EMBA",
        "1": "博士",
    },
    "we": {
        "-1": "经验不限",
        "0001": "1年以下",
        "0103": "1-3年",
        "0305": "3-5年",
        "0510": "5-10年",
        "1099": "10年以上",
    },
    "ct": {
        "1": "国企",
        "2": "外企",
        "4": "中外合资",
        "16": "港澳台企业",
        "5": "民营",
        "6;10": "机关/事业单位",
        "7;14;15": "其他",
    },
    "fs": {
        "7": "已上市",
        "2;3;4;5;6": "有融资",
        "8": "不需要融资",
        "1": "未融资",
    },
    "cs": {
        "1": "20人以下",
        "2": "20-99人",
        "3": "100-299人",
        "8": "300-499人",
        "4": "500-999人",
        "5": "1000-9999人",
        "6": "10000人以上",
    },
    "et": {
        "2": "全职",
        "1": "兼职/临时",
        "4": "实习",
        "5": "校园",
    },
}

ZHILIAN_FILTER_LABELS: dict[str, str] = {
    "sl": "薪资范围（智联官网筛选）",
    "el": "学历要求（多选）",
    "we": "工作经验（多选）",
    "ct": "公司性质（多选）",
    "fs": "融资阶段（多选）",
    "cs": "公司人数（多选）",
    "et": "工作性质（多选）",
}


def normalize_zhilian_salary_code(value: str) -> str:
    """Normalize Zhilian salary option value, treating official unlimited code as empty string."""
    cleaned = str(value or "").strip()
    if cleaned == ZHILIAN_UNLIMITED_SALARY_CODE:
        return ""
    return cleaned


def zhilian_filter_schema() -> list[dict]:
    """Return config-driven filter metadata for frontend rendering."""
    return [
        {
            "key": key,
            "label": ZHILIAN_FILTER_LABELS[key],
            "multi": key in ZHILIAN_MULTI_SELECT_KEYS,
            "options": [
                {"value": value, "label": label}
                for value, label in ZHILIAN_FILTER_OPTIONS[key].items()
            ],
        }
        for key in ZHILIAN_FILTER_ORDER
    ]


def validate_zhilian_filters(filters: Mapping[str, object] | None) -> dict[str, str]:
    """Validate Zhilian filters against the strict allowlist and serialize for /jobs/ query params."""
    if filters is None:
        return {}
    if not isinstance(filters, Mapping):
        raise ValueError("INVALID_ZHILIAN_FILTERS")
    unknown = [key for key in filters if key not in ZHILIAN_FILTER_OPTIONS]
    if unknown:
        raise ValueError(f"UNKNOWN_ZHILIAN_FILTER:{unknown[0]}")

    normalized: dict[str, str] = {}
    for key in ZHILIAN_FILTER_ORDER:
        if key not in filters:
            continue
        raw_value = filters[key]
        if raw_value is None:
            continue
        allowed = ZHILIAN_FILTER_OPTIONS[key]
        if key in ZHILIAN_SINGLE_SELECT_KEYS:
            if not isinstance(raw_value, str):
                raise ValueError(f"INVALID_ZHILIAN_FILTER_VALUE:{key}")
            value = normalize_zhilian_salary_code(raw_value)
            if value not in allowed:
                raise ValueError(f"INVALID_ZHILIAN_FILTER_VALUE:{key}")
            if value:
                normalized[key] = value
        else:
            if not isinstance(raw_value, (list, tuple)):
                raise ValueError(f"INVALID_ZHILIAN_FILTER_VALUE:{key}")
            deduped: list[str] = []
            seen: set[str] = set()
            for item in raw_value:
                if not isinstance(item, str):
                    raise ValueError(f"INVALID_ZHILIAN_FILTER_VALUE:{key}")
                cleaned = item.strip()
                if not cleaned or cleaned not in allowed:
                    raise ValueError(f"INVALID_ZHILIAN_FILTER_VALUE:{key}")
                if cleaned not in seen:
                    seen.add(cleaned)
                    deduped.append(cleaned)
            if deduped:
                normalized[key] = ",".join(deduped)
    return normalized


def build_zhilian_search_url(
    keyword: str,
    city_code: str,
    filters: Mapping[str, object] | None = None,
    origin: str = "https://www.zhaopin.com",
) -> str:
    """Build the verified Zhilian /jobs/ direct search URL with strict parameter allowlist."""
    clean_keyword = str(keyword or "").strip()
    if not clean_keyword:
        raise ValueError("ZHILIAN_KEYWORD_REQUIRED")
    clean_city_code = str(city_code or "").strip()
    if not re.fullmatch(r"\d+", clean_city_code):
        raise ValueError("INVALID_ZHILIAN_CITY_CODE")
    clean_origin = str(origin or "").strip().rstrip("/")
    if not clean_origin:
        raise ValueError("INVALID_ZHILIAN_ORIGIN")

    validated = validate_zhilian_filters(filters)
    params: list[tuple[str, str]] = [
        ("pageMode", "search"),
        ("jl", clean_city_code),
        ("kw", clean_keyword),
    ]
    for key in ZHILIAN_FILTER_ORDER:
        if key in validated:
            params.append((key, validated[key]))
    return f"{clean_origin}/jobs/?{urlencode(params)}"
