from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from backend.settings.workspace_prefs import matching_blacklisted_company


@dataclass(frozen=True)
class SalaryRange:
    minimum_k: float | None
    maximum_k: float | None
    reliable: bool
    negotiable: bool = False
    unit: Literal["month", "hour", "unknown", "negotiable"] = "unknown"


_RANGE = re.compile(r"(?P<low>\d+(?:\.\d+)?)\s*[Kk]?\s*[-—－~至]\s*(?P<high>\d+(?:\.\d+)?)\s*[Kk]")


def normalize_city(value: str) -> str:
    """Keep the explicitly supplied city, without inferring from the search."""
    return re.split(r"[·•・]", str(value or ""), maxsplit=1)[0].strip()


def parse_salary(value: str) -> SalaryRange:
    text = re.sub(r"\s+", "", str(value or ""))
    if "面议" in text or "open" in text.lower():
        return SalaryRange(None, None, False, True, "negotiable")
    if re.search(r"(?:/|／|每)(?:小?时|h(?:our)?\b)|时薪", text, re.IGNORECASE):
        return SalaryRange(None, None, False, False, "hour")
    if re.search(r"(?:/|／|每)(?:年|天|日|周)|年薪|日薪", text):
        return SalaryRange(None, None, False)
    match = _RANGE.search(text)
    if not match:
        return SalaryRange(None, None, False)
    low, high = float(match.group("low")), float(match.group("high"))
    if low > high:
        return SalaryRange(None, None, False)
    return SalaryRange(low, high, True, False, "month")


def salary_matches_range(salary_text: str, *, min_k: int | None = None, max_k: int | None = None) -> bool:
    """Filter strictly by reliable monthly minimum salary; keep negotiable/non-monthly/missing."""
    if min_k is None and max_k is None:
        return True
    parsed = parse_salary(salary_text)
    if not parsed.reliable or parsed.unit != "month" or parsed.minimum_k is None:
        return True
    if min_k is not None and parsed.minimum_k < min_k:
        return False
    if max_k is not None and parsed.minimum_k > max_k:
        return False
    return True


_HEADHUNTER_TITLE = re.compile(
    r"(?:^|[\s【(\[（·/])(?:猎头|代招|代聘|猎聘代招|RPO)(?:$|[\s】)\]）·/])"
    r"|猎头顾问|某知名.{0,8}代招|替客户招聘",
    re.IGNORECASE,
)
_HEADHUNTER_COMPANY = re.compile(
    r"(?:猎头|人才服务|人力资源(?:服务|外包|代理|派遣)|劳务派遣|外包服务)"
)
_DAILY_OR_HOURLY = re.compile(
    r"(?:/|／|每)(?:小?时|天|日|h(?:our)?\b)|时薪|日薪|日结|按天结算|按小时",
    re.IGNORECASE,
)
_INACTIVE_HR_EXPLICIT = re.compile(
    r"(?:近半年|半年内|半年前|近一年|一年内|一年前|两年前|数月前|多月前|多年前|很久前)活跃|长期未活跃"
)
_INACTIVE_HR_YEARS = re.compile(r"^(?:近)?(?P<num>\d+|[一二两三四五六七八九十]+)年(?:前|内)活跃$")
_INACTIVE_HR_MONTHS_AGO = re.compile(r"^(?P<num>\d+|[一二两三四五六七八九十]+)个?月前活跃$")
_INACTIVE_HR_MONTHS_WITHIN = re.compile(
    r"^(?:近(?P<num1>\d+|[一二两三四五六七八九十]+)个?月|(?P<num2>\d+|[一二两三四五六七八九十]+)个?月内)活跃$"
)
_INACTIVE_HR_DAYS = re.compile(r"^(?:近)?(?P<num>\d+|[一二两三四五六七八九十]+)[天日](?:前|内)?活跃$")
_INACTIVE_HR_WEEKS = re.compile(r"^(?:近)?(?P<num>\d+|[一二两三四五六七八九十]+)周(?:前|内)?活跃$")
_CN_NUMERALS = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}


def _parse_small_number(raw: str) -> int | None:
    if raw.isdigit():
        return int(raw)
    if raw in _CN_NUMERALS:
        return _CN_NUMERALS[raw]
    if raw.startswith("十") and len(raw) == 2 and raw[1] in _CN_NUMERALS:
        return 10 + _CN_NUMERALS[raw[1]]
    if len(raw) == 2 and raw[1] == "十" and raw[0] in _CN_NUMERALS:
        return _CN_NUMERALS[raw[0]] * 10
    if len(raw) == 3 and raw[1] == "十" and raw[0] in _CN_NUMERALS and raw[2] in _CN_NUMERALS:
        return _CN_NUMERALS[raw[0]] * 10 + _CN_NUMERALS[raw[2]]
    return None


def is_inactive_hr_status(hr_active: str) -> bool:
    """Return True for explicitly inactive HR statuses beyond 1 month (including BOSS 'N月内活跃' for N>=2)."""
    text = re.sub(r"\s+", "", str(hr_active or ""))
    if not text:
        return False
    if text in {"在线", "刚刚活跃", "今日活跃", "本日活跃", "昨日活跃", "本周活跃", "本月活跃"}:
        return False
    if _INACTIVE_HR_EXPLICIT.search(text):
        return True
    year_match = _INACTIVE_HR_YEARS.match(text)
    if year_match:
        num = _parse_small_number(year_match.group("num"))
        return num is not None and num >= 1
    month_ago_match = _INACTIVE_HR_MONTHS_AGO.match(text)
    if month_ago_match:
        num = _parse_small_number(month_ago_match.group("num"))
        return num is not None and num >= 1
    month_within_match = _INACTIVE_HR_MONTHS_WITHIN.match(text)
    if month_within_match:
        raw_num = month_within_match.group("num1") or month_within_match.group("num2")
        num = _parse_small_number(raw_num)
        return num is not None and num >= 2
    day_match = _INACTIVE_HR_DAYS.match(text)
    if day_match:
        num = _parse_small_number(day_match.group("num"))
        return num is not None and num > 31
    week_match = _INACTIVE_HR_WEEKS.match(text)
    if week_match:
        num = _parse_small_number(week_match.group("num"))
        return num is not None and num >= 5
    return False


def is_headhunter_or_agency(card: dict) -> bool:
    """Detect explicit headhunter or agency recruitment cards without matching normal HR tech teams."""
    title = str(card.get("title") or "")
    company = str(card.get("company") or "")
    return bool(_HEADHUNTER_TITLE.search(title) or _HEADHUNTER_COMPANY.search(company))


def is_daily_or_hourly_salary(salary_text: str) -> bool:
    """Return True when salary explicitly indicates hourly or daily pay."""
    text = re.sub(r"\s+", "", str(salary_text or ""))
    if not text:
        return False
    if parse_salary(text).unit == "hour":
        return True
    return bool(_DAILY_OR_HOURLY.search(text))


def prefilter(
    card: dict,
    search: dict,
    *,
    salary_filter: dict | None = None,
    skip_headhunter: bool = False,
    skip_daily_or_hourly: bool = False,
    blacklisted_companies: list[str] | None = None,
) -> tuple[bool, str]:
    if blacklisted_companies and matching_blacklisted_company(str(card.get("company") or ""), blacklisted_companies):
        return False, "company_blacklisted"
    cities = set(search.get("cities") or [])
    city = normalize_city(card.get("city") or "")
    if city and cities and city not in cities:
        return False, "city_rejected"
    accepted = set(search.get("accepted_types") or [])
    kind = str(card.get("employment_type") or "unknown")
    if kind != "unknown" and accepted and kind not in accepted:
        return False, "type_rejected"
    if salary_filter:
        if not salary_matches_range(
            card.get("salary") or "",
            min_k=salary_filter.get("min_k"),
            max_k=salary_filter.get("max_k"),
        ):
            return False, "salary_rejected"
    if skip_headhunter and is_headhunter_or_agency(card):
        return False, "headhunter_rejected"
    if skip_daily_or_hourly and is_daily_or_hourly_salary(card.get("salary") or ""):
        return False, "daily_or_hourly_rejected"
    return True, "kept_unknown_or_eligible"
