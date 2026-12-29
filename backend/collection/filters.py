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


_MONTHLY_RANGE = re.compile(
    r"(?P<low>\d+(?:\.\d+)?)(?P<low_unit>万元|千元|万|千|[KkWw]|元)?"
    r"[-—－–~至]"
    r"(?P<high>\d+(?:\.\d+)?)(?P<high_unit>万元|千元|万|千|[KkWw]|元)?"
    r"(?P<suffix>(?:(?:·|•|・|\*)?\d+薪)|(?:(?:/|／)月|每月))?"
)
_MONTHLY_SINGLE = re.compile(
    r"^[¥￥]?(?P<val>\d+(?:\.\d+)?)(?P<unit>万元|千元|万|千|[KkWw]|元)"
    r"(?:(?:·|•|・|\*)?\d+薪|(?:/|／)月|每月)?$"
)


def _scale_to_k(value: float, unit: str) -> float:
    if unit in {"万", "万元", "W", "w"}:
        return round(value * 10.0, 4)
    if unit in {"千", "千元", "K", "k"}:
        return round(value, 4)
    if unit == "元":
        return round(value / 1000.0, 4)
    return round(value, 4)


def normalize_city(value: str) -> str:
    """Keep the explicitly supplied city, without inferring from the search."""
    first = re.split(r"[\s·•・\-－]+", str(value or "").strip(), maxsplit=1)[0].strip()
    if len(first) > 1 and first.endswith("市"):
        first = first[:-1].strip()
    return first


def parse_salary(value: str) -> SalaryRange:
    text = re.sub(r"\s+", "", str(value or ""))
    if not text:
        return SalaryRange(None, None, False)
    if "面议" in text or "open" in text.lower():
        return SalaryRange(None, None, False, True, "negotiable")
    if re.search(r"(?:/|／|每)(?:小?时|h(?:our)?\b)|时薪|按小时", text, re.IGNORECASE):
        return SalaryRange(None, None, False, False, "hour")
    if re.search(r"(?:/|／|每)(?:年|天|日|周|次|单|班|趟|件)|年薪|日薪|日结|周薪|按天|按周|按次|按单|按件", text):
        return SalaryRange(None, None, False)

    range_match = _MONTHLY_RANGE.search(text)
    if range_match:
        low_raw = float(range_match.group("low"))
        high_raw = float(range_match.group("high"))
        low_unit = range_match.group("low_unit") or ""
        high_unit = range_match.group("high_unit") or ""
        suffix = range_match.group("suffix") or ""

        if low_unit or high_unit or suffix:
            if low_unit and high_unit:
                low_k = _scale_to_k(low_raw, low_unit)
                high_k = _scale_to_k(high_raw, high_unit)
            elif high_unit:
                high_k = _scale_to_k(high_raw, high_unit)
                if high_unit != "元" and low_raw >= 500:
                    low_k = round(low_raw / 1000.0, 4)
                else:
                    low_k = _scale_to_k(low_raw, high_unit)
            elif low_unit:
                low_k = _scale_to_k(low_raw, low_unit)
                if low_unit != "元" and high_raw >= 500:
                    high_k = round(high_raw / 1000.0, 4)
                else:
                    high_k = _scale_to_k(high_raw, low_unit)
            else:
                # Suffix like '/月' without explicit unit: only interpret realistic yuan values (>= 500).
                if low_raw >= 500 and high_raw >= 500:
                    low_k = round(low_raw / 1000.0, 4)
                    high_k = round(high_raw / 1000.0, 4)
                else:
                    return SalaryRange(None, None, False)

            if (low_unit == "元" or high_unit == "元") and low_k < 0.5:
                return SalaryRange(None, None, False)

            if 0 < low_k <= high_k:
                return SalaryRange(low_k, high_k, True, False, "month")
            return SalaryRange(None, None, False)

    single_match = _MONTHLY_SINGLE.match(text)
    if single_match:
        val_raw = float(single_match.group("val"))
        unit = single_match.group("unit")
        if unit == "元" and val_raw < 500:
            return SalaryRange(None, None, False)
        val_k = _scale_to_k(val_raw, unit)
        if val_k > 0:
            return SalaryRange(val_k, val_k, True, False, "month")
    return SalaryRange(None, None, False)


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
    r"(?:/|／|每)(?:小?时|天|日|周|h(?:our)?\b)|时薪|日薪|日结|周薪|按天(?:结算)?|按小时|按周(?:结算)?",
    re.IGNORECASE,
)
_GENERIC_TITLE_TERMS: tuple[str, ...] = tuple(
    sorted(
        (
            "主管工程师", "负责人工程师", "副总裁", "总经理", "副总经理",
            "项目经理", "部门经理", "团队经理", "负责人", "主管", "经理",
            "总监", "专员", "工程师", "管理员", "顾问", "助理", "实习生",
            "管培生", "培训生", "专家", "主任", "总裁", "高级", "资深",
            "初级", "中级", "师",
        ),
        key=len,
        reverse=True,
    )
)
_KEYWORD_SPLIT_RE = re.compile(r"[\s/·\-—,，、:：()（）]+")
_HAS_ASCII_LETTER_RE = re.compile(r"[A-Za-z]")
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
    """Return True when salary explicitly indicates hourly, daily, or weekly pay."""
    text = re.sub(r"\s+", "", str(salary_text or ""))
    if not text:
        return False
    if parse_salary(text).unit == "hour":
        return True
    return bool(_DAILY_OR_HOURLY.search(text))


def extract_keyword_roots(keyword: str) -> list[str]:
    """Strip generic position terms (longest first) and split keyword into domain roots."""
    text = str(keyword or "").strip()
    if not text:
        return []
    stripped = text
    for term in _GENERIC_TITLE_TERMS:
        stripped = stripped.replace(term, " ")
    roots = [part.strip() for part in _KEYWORD_SPLIT_RE.split(stripped) if part.strip()]
    return list(dict.fromkeys(roots))


def is_title_relevant_to_keyword(title: str, keyword: str) -> bool:
    """Return True when job title matches any domain root from keyword (or roots are empty)."""
    roots = extract_keyword_roots(keyword)
    if not roots:
        return True
    raw_title = str(title or "")
    if not raw_title.strip():
        return False
    lower_title = raw_title.lower()
    compact_title = re.sub(r"\s+", "", raw_title)
    compact_lower = compact_title.lower()
    for root in roots:
        if _HAS_ASCII_LETTER_RE.search(root):
            right_boundary = r"(?![a-z])" if (root.isascii() and root.isalpha() and len(root) >= 3) else r"(?![a-z0-9])"
            pattern = re.compile(r"(?<![a-z0-9])" + re.escape(root.lower()) + right_boundary)
            target = lower_title if root.isascii() else compact_lower
            if pattern.search(target):
                return True
        else:
            if root in compact_title:
                return True
    return False


def prefilter(
    card: dict,
    search: dict,
    *,
    salary_filter: dict | None = None,
    skip_headhunter: bool = False,
    skip_daily_or_hourly: bool = False,
    filter_irrelevant_titles: bool = False,
    blacklisted_companies: list[str] | None = None,
) -> tuple[bool, str]:
    if blacklisted_companies and matching_blacklisted_company(str(card.get("company") or ""), blacklisted_companies):
        return False, "company_blacklisted"
    cities = {normalize_city(c) for c in (search.get("cities") or []) if normalize_city(c)}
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
    if filter_irrelevant_titles:
        keywords = [str(kw).strip() for kw in (search.get("keywords") or []) if str(kw).strip()]
        if keywords and not any(is_title_relevant_to_keyword(str(card.get("title") or ""), kw) for kw in keywords):
            return False, "irrelevant_title_rejected"
    return True, "kept_unknown_or_eligible"
