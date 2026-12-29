from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from backend.reviews.prompts import OUTPUT_SCHEMA_VERSION


SCORE_LIMITS = {
    "core_responsibility_match": 45,
    "transferable_capability": 25,
    "hard_requirements_match": 15,
    "tools_industry_match": 15,
}
EARLY_EXIT_TYPES = {"empty_jd", "non_target_direction"}
EARLY_EXIT_ALLOWED_KEYS = frozenset({"schema_version", "decision_type", "early_exit_type", "early_exit_reason"})
EXTRACTED_META_FIELDS = ("extracted_company", "extracted_title", "extracted_salary", "extracted_city")
BOTTOM_STATUSES = {"hit", "clear", "unknown"}
BONUS_STATUSES = {"match", "mismatch", "unknown"}
SCHEDULE_CATEGORIES = {"single_day_off", "double_day_off", "alternate_weekends", "unknown"}
INSURANCE_CATEGORIES = {"full", "social_insurance_only", "conditional", "absent", "unknown"}


class DuplicateKey(ValueError):
    pass


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise DuplicateKey(key)
        value[key] = item
    return value


def _strip_single_fence(text: str) -> str:
    value = text.strip()
    match = re.fullmatch(r"```(?:json)?\s*\n?(.*?)\n?```", value, flags=re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else value


def _score(value: object, maximum: int) -> int | None:
    if isinstance(value, bool):
        return None
    if type(value) is int:
        result = value
    elif isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        result = int(value)
    else:
        return None
    return result if 0 <= result <= maximum else None


def _quoted_phrases(text: str) -> list[str]:
    return [value for pair in re.findall(r"“([^”]+)”|\"([^\"]+)\"", text) for value in pair if value]


def _basis_valid(basis: object, source_text: str) -> bool:
    if not isinstance(basis, str) or not basis.strip():
        return False
    return all(phrase in source_text for phrase in _quoted_phrases(basis))


def _basis_explicitly_unknown(basis: str) -> bool:
    compact = re.sub(r"[\s，。；：:,.!?！？]", "", basis).lower()
    return any(marker in compact for marker in ("jd未说明", "jd未提及", "jd无法确定", "jd信息不足", "无法确定", "资料未提供相关事实"))


def _has_positive_literal(
    source_text: str,
    literals: tuple[str, ...],
    *,
    negatives: tuple[str, ...],
    double_negatives: tuple[str, ...] = (),
) -> bool:
    normalized = source_text
    for phrase in sorted(double_negatives, key=len, reverse=True):
        normalized = normalized.replace(phrase, f"明确{literals[0]}")
    for phrase in sorted(negatives, key=len, reverse=True):
        normalized = normalized.replace(phrase, "")
    return any(literal in normalized for literal in literals)


def _schedule_support(source_text: str) -> tuple[set[str], bool]:
    # Strip multi-token alternating terms before matching literal single/double rest words.
    ordinary = source_text.replace("单双休交替", "").replace("单双休", "").replace("隔周双休", "")
    categories: set[str] = set()
    if _has_positive_literal(
        ordinary,
        ("单休", "月休四天", "月休4天", "六天工作制", "6天工作制"),
        negatives=("不保证单休", "不能保证单休", "无法保证单休", "不承诺单休", "并非单休", "不是单休", "非单休"),
    ):
        categories.add("single_day_off")
    if _has_positive_literal(
        ordinary,
        ("双休", "做五休二", "五天工作制", "5天工作制", "周末双休", "周末休息"),
        negatives=(
            "不保证双休",
            "不能保证双休",
            "无法保证双休",
            "不承诺双休",
            "并非双休",
            "不是双休",
            "非双休",
            "无双休",
            "不保证周末双休",
            "不保证周末休息",
            "无法保证做五休二",
            "不保证做五休二",
        ),
    ):
        categories.add("double_day_off")
    if any(token in source_text for token in ("大小周", "单双休交替", "单双休", "隔周双休")):
        categories.add("alternate_weekends")
    return categories, "非单休" in source_text


def _insurance_supported(category: str, source_text: str) -> bool:
    conditional_markers = (
        "转正后缴纳五险一金",
        "转正后购买五险一金",
        "转正后提供五险一金",
        "转正后五险一金",
        "试用期后缴纳五险一金",
        "试用期后购买五险一金",
        "试用期后提供五险一金",
        "试用期后五险一金",
        "转正后缴纳五险",
        "转正后购买五险",
        "转正后提供五险",
        "转正后缴纳社保",
        "试用期后缴纳五险",
        "试用期后购买五险",
        "试用期后提供五险",
        "试用期后缴纳社保",
    )
    has_conditional = any(marker in source_text for marker in conditional_markers)
    # Strip conditional phrases first so "试用期后购买五险一金" cannot falsely trigger full.
    non_conditional_text = source_text
    for marker in sorted(conditional_markers, key=len, reverse=True):
        non_conditional_text = non_conditional_text.replace(marker, "")
    full = _has_positive_literal(
        non_conditional_text,
        ("六险一金", "七险一金", "五险一金", "社保公积金齐全", "社保公积金"),
        negatives=(
            "不保证五险一金",
            "不提供五险一金",
            "不含五险一金",
            "没有五险一金",
            "无五险一金",
            "不缴纳五险一金",
            "不购买五险一金",
        ),
        double_negatives=("并非不提供五险一金", "并不是不提供五险一金", "不是不提供五险一金"),
    )
    exclusion_markers = (
        "仅五险",
        "只缴五险",
        "只提供五险",
        "无公积金",
        "不含公积金",
        "不提供公积金",
        "无住房公积金",
        "不含住房公积金",
        "没有公积金",
    )
    contradictory = full and any(marker in non_conditional_text for marker in exclusion_markers)
    if contradictory:
        return False
    if category == "full":
        return full and not has_conditional
    if category == "social_insurance_only":
        return any(marker in source_text for marker in exclusion_markers)
    if category == "conditional":
        return has_conditional
    if category == "absent":
        insurance_absence = source_text
        for phrase in ("并非不提供五险一金", "并不是不提供五险一金", "不是不提供五险一金", "不提供五险一金"):
            insurance_absence = insurance_absence.replace(phrase, "")
        return any(marker in insurance_absence for marker in ("不缴纳社保", "无社保", "不提供五险", "无五险"))
    return category == "unknown"


def _benefit(
    value: object,
    allowed: set[str],
    source_text: str,
    kind: str,
    downgrades: list[dict[str, str]],
) -> dict[str, str]:
    unknown = {"category": "unknown", "basis": "JD未说明"}
    if not isinstance(value, dict):
        return unknown
    category, basis = value.get("category"), value.get("basis")
    if not isinstance(category, str) or category.lower() not in allowed:
        if isinstance(category, str) and category.strip():
            downgrades.append({"kind": kind, "before": category.strip(), "after": "unknown", "reason": "INVALID_BENEFIT_CATEGORY"})
        return unknown
    category = category.lower()
    if not _basis_valid(basis, source_text):
        if category != "unknown":
            downgrades.append({"kind": kind, "before": category, "after": "unknown", "reason": "INVALID_BENEFIT_BASIS"})
        return unknown
    compact = str(basis).replace(" ", "")
    if category != "unknown" and _basis_explicitly_unknown(str(basis)):
        downgrades.append({"kind": kind, "before": category, "after": "unknown", "reason": "UNKNOWN_BASIS_CLAIM"})
        return unknown
    if kind == "schedule" and category != "unknown":
        supported, negative_only = _schedule_support(source_text)
        has_literal_double = any(tok in source_text for tok in ("双休", "做五休二", "五天工作制", "5天工作制", "周末双休", "周末休息"))
        if len(supported) > 1 or category not in supported or (category == "double_day_off" and negative_only and not has_literal_double):
            downgrades.append({"kind": kind, "before": category, "after": "unknown", "reason": "UNSUPPORTED_OR_CONFLICTING_SCHEDULE"})
            return unknown
    if kind == "insurance" and category != "unknown" and not _insurance_supported(category, source_text):
        downgrades.append({"kind": kind, "before": category, "after": "unknown", "reason": "UNSUPPORTED_INSURANCE_CLAIM"})
        return unknown
    schedule_basis = compact.replace("单双休交替", "").replace("单双休", "").replace("隔周双休", "")
    if kind == "schedule" and (("单休" in schedule_basis and "双休" in schedule_basis) or ("大小周" in schedule_basis and "双休" in schedule_basis)):
        downgrades.append({"kind": kind, "before": category, "after": "unknown", "reason": "CONFLICTING_SCHEDULE_BASIS"})
        return unknown
    if kind == "insurance" and category == "full" and any(token in compact for token in ("转正后", "试用期后", "条件", "仅五险")):
        downgrades.append({"kind": kind, "before": category, "after": "unknown", "reason": "CONDITIONAL_CLAIM_NOT_FULL"})
        return unknown
    return {"category": category, "basis": str(basis).strip()}


def _validate_check_list(
    raw_checks: object,
    *,
    expected_ids: list[str],
    allowed_statuses: set[str],
    source_text: str,
    prefix: str,
    label: str,
    errors: list[str],
    messages: list[str],
) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    if not isinstance(raw_checks, list):
        errors.append(f"{prefix}_CHECKS_REQUIRED")
        messages.append(f"{label}数组缺失或格式不是数组。")
        return normalized
    for item in raw_checks:
        if not isinstance(item, dict):
            errors.append(f"INVALID_{prefix}_CHECK")
            messages.append(f"{label}存在非对象元素。")
            continue
        check_id, status, basis = item.get("id"), item.get("status"), item.get("basis")
        if not isinstance(check_id, str) or check_id not in expected_ids:
            errors.append(f"UNKNOWN_{prefix}_ID")
            messages.append(f"{label}包含未定义的编号 {check_id!r}，只能使用输入编号 {expected_ids}。")
            continue
        if check_id in seen:
            errors.append(f"DUPLICATE_{prefix}_ID")
            messages.append(f"{label} {check_id} 重复返回。")
            continue
        seen.add(check_id)
        if not isinstance(status, str) or status.lower() not in allowed_statuses:
            errors.append(f"INVALID_{prefix}_STATUS")
            messages.append(f"{label} {check_id} 状态无效，只能是 {'|'.join(sorted(allowed_statuses))}。")
            continue
        if not _basis_valid(basis, source_text):
            errors.append(f"INVALID_{prefix}_BASIS")
            messages.append(f"{label} {check_id} 引号中的内容并非原文，非逐字摘抄请勿使用引号或写“JD未说明”。")
            continue
        if status.lower() != "unknown" and _basis_explicitly_unknown(str(basis)):
            errors.append(f"{prefix}_BASIS_CONTRADICTS_STATUS")
            messages.append(f"{label} {check_id} 依据写了未说明却给出确定结论 {status.lower()}。")
            continue
        normalized.append({"id": check_id, "status": status.lower(), "basis": str(basis).strip()})
    if seen != set(expected_ids):
        missing = [item_id for item_id in expected_ids if item_id not in seen]
        errors.append(f"{prefix}_IDS_INCOMPLETE")
        messages.append(f"{label}遗漏了输入编号：{missing}。")
    return normalized


@dataclass(frozen=True)
class ValidatedReview:
    normalized: dict[str, Any] | None
    error_codes: list[str]
    error_messages: list[str] = field(default_factory=list)
    benefit_downgrades: list[dict[str, str]] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return self.normalized is not None and not self.error_codes


def validate_review_response(response_text: str, review_input: dict[str, Any]) -> ValidatedReview:
    errors: list[str] = []
    messages: list[str] = []
    try:
        parsed = json.loads(_strip_single_fence(response_text), object_pairs_hook=_pairs)
    except DuplicateKey:
        return ValidatedReview(None, ["DUPLICATE_JSON_KEY"], ["JSON 存在重复键名，请输出严格合法的闭合 JSON 对象。"])
    except (json.JSONDecodeError, TypeError):
        return ValidatedReview(None, ["INVALID_JSON_OBJECT"], ["输出不是合法 JSON，请只返回一个闭合 JSON 对象。"])
    if not isinstance(parsed, dict):
        return ValidatedReview(None, ["INVALID_JSON_OBJECT"], ["顶层必须是 JSON 对象。"])

    if parsed.get("schema_version") != OUTPUT_SCHEMA_VERSION:
        errors.append("INVALID_SCHEMA_VERSION")
        messages.append(f"schema_version 必须为 {OUTPUT_SCHEMA_VERSION}。")

    decision_type = parsed.get("decision_type")
    if decision_type not in {"early_exit", "full"}:
        errors.append("INVALID_DECISION_TYPE")
        messages.append("decision_type 必须明确为 early_exit 或 full。")
        return ValidatedReview(None, sorted(set(errors)), messages)

    if decision_type == "early_exit":
        exit_type = parsed.get("early_exit_type")
        if exit_type not in EARLY_EXIT_TYPES:
            errors.append("INVALID_EARLY_EXIT_TYPE")
            messages.append("早退分支 early_exit_type 必须为 empty_jd 或 non_target_direction。")
        exit_reason = parsed.get("early_exit_reason")
        if not isinstance(exit_reason, str) or not exit_reason.strip():
            errors.append("EARLY_EXIT_REASON_REQUIRED")
            messages.append("早退分支必须填写一句具体的 early_exit_reason。")
        extra_early_keys = set(parsed) - EARLY_EXIT_ALLOWED_KEYS
        if extra_early_keys:
            errors.append("EARLY_EXIT_FORBIDDEN_FIELDS")
            messages.append(f"早退分支严禁输出额外字段：{sorted(extra_early_keys)}。")
        if errors:
            return ValidatedReview(None, sorted(set(errors)), messages)
        return ValidatedReview(
            {
                "schema_version": OUTPUT_SCHEMA_VERSION,
                "decision_type": "early_exit",
                "early_exit_type": exit_type,
                "early_exit_reason": str(exit_reason).strip(),
                "base_score": None,
            },
            [],
            [],
            [],
        )

    # Full evaluation branch
    role_summary = parsed.get("role_summary")
    if not isinstance(role_summary, str) or not role_summary.strip():
        errors.append("ROLE_SUMMARY_REQUIRED")
        messages.append("缺少或为空的 role_summary（岗位核心主责概括，约 15–25 字）。")

    scores_raw = parsed.get("scores")
    normalized_scores: dict[str, int] = {}
    if not isinstance(scores_raw, dict):
        errors.append("SCORES_REQUIRED")
        messages.append("缺少 scores 对象。")
    else:
        for key, maximum in SCORE_LIMITS.items():
            value = _score(scores_raw.get(key), maximum)
            if value is None:
                errors.append(f"INVALID_SCORE_{key.upper()}")
                messages.append(f"scores.{key} 必须是 0 到 {maximum} 之间的整数。")
            else:
                normalized_scores[key] = value
        extra_score_keys = set(scores_raw) - set(SCORE_LIMITS)
        if extra_score_keys:
            errors.append("EXTRA_SCORE_DIMENSION")
            messages.append(f"scores 禁止包含额外维度：{sorted(extra_score_keys)}。")

    reason = parsed.get("primary_reason")
    if not isinstance(reason, str) or not reason.strip():
        errors.append("PRIMARY_REASON_REQUIRED")
        messages.append("缺少或为空的 primary_reason（40–100 字主要理由）。")

    jd_text = str(review_input["job"]["jd_text"])
    source_text = jd_text + "\n" + "\n".join(str(item["text"]) for item in review_input["candidate_facts"])

    expected_bottom_ids = [str(item["id"]) for item in review_input["preferences"].get("bottom_lines", [])]
    raw_bottom = parsed.get("bottom_line_checks", [] if not expected_bottom_ids else None)
    normalized_bottom = _validate_check_list(
        raw_bottom,
        expected_ids=expected_bottom_ids,
        allowed_statuses=BOTTOM_STATUSES,
        source_text=source_text,
        prefix="BOTTOM_LINE",
        label="硬性底线",
        errors=errors,
        messages=messages,
    )

    expected_bonus_ids = [str(item["id"]) for item in review_input["preferences"].get("bonus_preferences", [])]
    raw_bonus = parsed.get("bonus_checks", [] if not expected_bonus_ids else None)
    normalized_bonus = _validate_check_list(
        raw_bonus,
        expected_ids=expected_bonus_ids,
        allowed_statuses=BONUS_STATUSES,
        source_text=source_text,
        prefix="BONUS",
        label="加分偏好",
        errors=errors,
        messages=messages,
    )

    benefits_raw = parsed.get("benefits")
    downgrades: list[dict[str, str]] = []
    if not isinstance(benefits_raw, dict):
        errors.append("BENEFITS_REQUIRED")
        messages.append("完整评估必须返回 benefits（包含 work_schedule 与 social_insurance_housing_fund）。")
        normalized_benefits = {}
    else:
        normalized_benefits = {
            "work_schedule": _benefit(benefits_raw.get("work_schedule"), SCHEDULE_CATEGORIES, jd_text, "schedule", downgrades),
            "social_insurance_housing_fund": _benefit(
                benefits_raw.get("social_insurance_housing_fund"), INSURANCE_CATEGORIES, jd_text, "insurance", downgrades
            ),
        }

    normalized_hard_gaps: list[str] = []
    if "jd_hard_gaps" in parsed:
        raw_gaps = parsed["jd_hard_gaps"]
        if not isinstance(raw_gaps, list) or len(raw_gaps) > 3:
            errors.append("INVALID_JD_HARD_GAPS")
            messages.append("jd_hard_gaps 必须是长度 0 到 3 的字符串数组。")
        else:
            seen_gaps: set[str] = set()
            gaps_ok = True
            for item in raw_gaps:
                if not isinstance(item, str):
                    gaps_ok = False
                    break
                cleaned = item.strip()
                if not (1 <= len(cleaned) <= 32):
                    gaps_ok = False
                    break
                if cleaned not in seen_gaps:
                    seen_gaps.add(cleaned)
                    normalized_hard_gaps.append(cleaned)
            if not gaps_ok:
                errors.append("INVALID_JD_HARD_GAPS")
                messages.append("jd_hard_gaps 每项必须是 1 到 32 字的非空字符串。")

    normalized_extracted: dict[str, str | None] = {key: None for key in EXTRACTED_META_FIELDS}
    for key in EXTRACTED_META_FIELDS:
        if key not in parsed:
            continue
        raw_val = parsed[key]
        if raw_val is None:
            normalized_extracted[key] = None
        elif isinstance(raw_val, str):
            cleaned = raw_val.strip()
            if len(cleaned) > 80:
                errors.append(f"INVALID_{key.upper()}")
                messages.append(f"{key} 长度不能超过 80 字符。")
            else:
                normalized_extracted[key] = cleaned or None
        else:
            errors.append(f"INVALID_{key.upper()}")
            messages.append(f"{key} 必须是字符串或 null。")

    if errors:
        return ValidatedReview(None, sorted(set(errors)), messages, downgrades)

    normalized = {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "decision_type": "full",
        "role_summary": str(role_summary).strip(),
        "scores": normalized_scores,
        "primary_reason": str(reason).strip(),
        "jd_hard_gaps": normalized_hard_gaps,
        "extracted_company": normalized_extracted["extracted_company"],
        "extracted_title": normalized_extracted["extracted_title"],
        "extracted_salary": normalized_extracted["extracted_salary"],
        "extracted_city": normalized_extracted["extracted_city"],
        "bottom_line_checks": normalized_bottom,
        "bonus_checks": normalized_bonus,
        "benefits": normalized_benefits,
        "base_score": sum(normalized_scores.values()),
    }
    return ValidatedReview(normalized, [], [], downgrades)
