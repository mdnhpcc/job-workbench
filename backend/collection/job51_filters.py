"""Verified 51job (前程无忧) 6-group official search-pc API filter allowlist."""

from __future__ import annotations

from collections.abc import Mapping

JOB51_FILTER_ORDER: tuple[str, ...] = (
    "salary",
    "workYear",
    "degree",
    "jobType",
    "companyType",
    "companySize",
)

JOB51_SINGLE_SELECT_KEYS: frozenset[str] = frozenset()
JOB51_MULTI_SELECT_KEYS: frozenset[str] = frozenset(
    {"salary", "workYear", "degree", "jobType", "companyType", "companySize"}
)

LEGACY_JOB51_SALARY_MAP: dict[str, str] = {
    "01": "201",
    "02": "201",
    "03": "201",
    "04": "201",
    "05": "201",
}

JOB51_FILTER_OPTIONS: dict[str, dict[str, str]] = {
    "salary": {
        "201": "8千以下",
        "06": "0.8-1万",
        "07": "1-1.5万",
        "08": "1.5-2万",
        "09": "2-3万",
        "10": "3-4万",
        "11": "4-5万",
        "12": "5万以上",
    },
    "workYear": {
        "01": "在校生/应届生",
        "02": "1-3年",
        "03": "3-5年",
        "04": "5-10年",
        "05": "10年以上",
        "06": "无需经验",
    },
    "degree": {
        "01": "初中及以下",
        "02": "高中/中技/中专",
        "03": "大专",
        "04": "本科",
        "05": "硕士",
        "06": "博士",
        "07": "无学历要求",
    },
    "jobType": {
        "01": "全职",
        "02": "兼职",
        "03": "实习",
    },
    "companyType": {
        "04": "国企",
        "01": "外资（欧美）",
        "02": "外资（非欧美）",
        "10": "已上市",
        "03": "合资",
        "05": "民营",
        "06": "外企代表处",
        "07": "政府机关",
        "08": "事业单位",
        "09": "非营利组织",
        "11": "创业公司",
    },
    "companySize": {
        "01": "少于50人",
        "02": "50-150人",
        "03": "150-500人",
        "04": "500-1000人",
        "05": "1000-5000人",
        "06": "5000-10000人",
        "07": "10000人以上",
    },
}

JOB51_FILTER_LABELS: dict[str, str] = {
    "salary": "月薪范围（多选）",
    "workYear": "工作年限（多选）",
    "degree": "学历要求（多选）",
    "jobType": "工作类型（多选）",
    "companyType": "公司性质（多选）",
    "companySize": "公司规模（多选）",
}


def normalize_job51_salary_codes(
    raw_value: object,
    *,
    allow_legacy: bool = False,
) -> list[str]:
    """Normalize 51job salary filter input (list, single/comma string, or empty) into validated codes."""
    if raw_value is None:
        return []
    raw_items: list[str]
    if isinstance(raw_value, str):
        cleaned = raw_value.strip()
        if not cleaned:
            return []
        raw_items = [part.strip() for part in cleaned.split(",")]
    elif isinstance(raw_value, (list, tuple)):
        raw_items = []
        for item in raw_value:
            if not isinstance(item, str):
                raise ValueError("INVALID_JOB51_FILTER_VALUE:salary")
            raw_items.append(item.strip())
    else:
        raise ValueError("INVALID_JOB51_FILTER_VALUE:salary")

    allowed = JOB51_FILTER_OPTIONS["salary"]
    deduped: list[str] = []
    seen: set[str] = set()
    for token in raw_items:
        if not token:
            raise ValueError("INVALID_JOB51_FILTER_VALUE:salary")
        if token in allowed:
            code = token
        elif allow_legacy and token in LEGACY_JOB51_SALARY_MAP:
            code = LEGACY_JOB51_SALARY_MAP[token]
        else:
            raise ValueError("INVALID_JOB51_FILTER_VALUE:salary")
        if code not in seen:
            seen.add(code)
            deduped.append(code)
    return deduped


def job51_filter_schema() -> list[dict]:
    """Return config-driven filter metadata for frontend rendering."""
    return [
        {
            "key": key,
            "label": JOB51_FILTER_LABELS[key],
            "multi": key in JOB51_MULTI_SELECT_KEYS,
            "options": [
                {"value": value, "label": label}
                for value, label in JOB51_FILTER_OPTIONS[key].items()
            ],
        }
        for key in JOB51_FILTER_ORDER
    ]


def validate_job51_filters(
    filters: Mapping[str, object] | None,
    *,
    allow_legacy_salary: bool = False,
) -> dict[str, str]:
    """Validate 51job filters against the strict allowlist and serialize for /api/job/search-pc."""
    if filters is None:
        return {}
    if not isinstance(filters, Mapping):
        raise ValueError("INVALID_JOB51_FILTERS")
    unknown = [key for key in filters if key not in JOB51_FILTER_OPTIONS]
    if unknown:
        raise ValueError(f"UNKNOWN_JOB51_FILTER:{unknown[0]}")

    normalized: dict[str, str] = {}
    for key in JOB51_FILTER_ORDER:
        if key not in filters:
            continue
        raw_value = filters[key]
        if raw_value is None:
            continue
        if key == "salary":
            deduped = normalize_job51_salary_codes(raw_value, allow_legacy=allow_legacy_salary)
            if deduped:
                normalized[key] = ",".join(deduped)
            continue
        allowed = JOB51_FILTER_OPTIONS[key]
        if key in JOB51_SINGLE_SELECT_KEYS:
            if not isinstance(raw_value, str):
                raise ValueError(f"INVALID_JOB51_FILTER_VALUE:{key}")
            value = raw_value.strip()
            if value not in allowed:
                raise ValueError(f"INVALID_JOB51_FILTER_VALUE:{key}")
            if value:
                normalized[key] = value
        else:
            if not isinstance(raw_value, (list, tuple)):
                raise ValueError(f"INVALID_JOB51_FILTER_VALUE:{key}")
            deduped = []
            seen: set[str] = set()
            for item in raw_value:
                if not isinstance(item, str):
                    raise ValueError(f"INVALID_JOB51_FILTER_VALUE:{key}")
                cleaned = item.strip()
                if not cleaned or cleaned not in allowed:
                    raise ValueError(f"INVALID_JOB51_FILTER_VALUE:{key}")
                if cleaned not in seen:
                    seen.add(cleaned)
                    deduped.append(cleaned)
            if deduped:
                normalized[key] = ",".join(deduped)
    return normalized
