from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.platforms import is_placeholder_company, is_placeholder_title
from backend.reviews.prompts import INPUT_SCHEMA_VERSION


SHANGHAI = timezone(timedelta(hours=8))

_CONTACT_BASIC_INFO_LABELS = frozenset(
    {
        "手机",
        "手机号",
        "手机号码",
        "电话",
        "电话号码",
        "联系电话",
        "联系方式",
        "邮箱",
        "电子邮箱",
        "邮箱地址",
        "微信",
        "微信号",
        "wechat",
        "wx",
        "phone",
        "mobile",
        "tel",
        "telephone",
        "email",
        "e-mail",
        "mail",
        "qq",
        "qq号",
    }
)
_GENERIC_BASIC_INFO_LABELS = frozenset({"信息", "基本信息", "个人信息", "原文"})
_PURE_PHONE_RE = re.compile(r"^(?:\+?86[\s\-]?)?1[3-9]\d(?:[\s\-]?\d{4}){2}$")
_PURE_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
_LABELED_CONTACT_PREFIX_RE = re.compile(
    r"^(?:手机(?:号|号码)?|电话(?:号码)?|联系电话|联系方式|邮箱|电子邮箱|邮箱地址|email|e-mail|mail|微信(?:号)?|wechat|wx|phone|mobile|tel|telephone|qq号?)\s*:\s*(.+)$",
    re.I,
)
_URL_RE = re.compile(r"https?://", re.I)
_MISSING_META_PLACEHOLDERS = frozenset({"unknown", "待识别", "未识别", "未知", "暂无"})
_MISSING_CITY_PLACEHOLDERS = _MISSING_META_PLACEHOLDERS | frozenset({"待识别城市"})
_MISSING_SALARY_PLACEHOLDERS = _MISSING_META_PLACEHOLDERS | frozenset({"待识别薪资"})


def _is_pure_contact_segment(segment: str) -> bool:
    if not segment or _URL_RE.search(segment):
        return False
    if _PURE_PHONE_RE.fullmatch(segment) or _PURE_EMAIL_RE.fullmatch(segment):
        return True
    matched = _LABELED_CONTACT_PREFIX_RE.fullmatch(segment)
    if not matched:
        return False
    value = matched.group(1).strip()
    if not value:
        return False
    return bool(
        _PURE_PHONE_RE.fullmatch(value)
        or _PURE_EMAIL_RE.fullmatch(value)
        or not re.search(r"\s", value)
    )


def is_contact_basic_info(item: dict[str, Any]) -> bool:
    """Return True iff a basic_info entry is strictly a contact field (phone/email/wechat/QQ) safe to omit from LLM inputs."""
    if not isinstance(item, dict):
        return False
    norm_label = unicodedata.normalize("NFKC", str(item.get("label") or "")).strip().lower().rstrip(":").strip()
    if norm_label in _CONTACT_BASIC_INFO_LABELS:
        return True
    if norm_label and norm_label not in _GENERIC_BASIC_INFO_LABELS:
        return False
    norm_text = unicodedata.normalize("NFKC", str(item.get("text") or "")).strip()
    if not norm_text:
        return False
    parts = [part.strip() for part in re.split(r"\s*[|｜;；]\s*", norm_text) if part.strip()]
    return bool(parts) and all(_is_pure_contact_segment(part) for part in parts)


def _is_missing_meta_field(field: str, value: Any) -> bool:
    cleaned = str(value or "").strip()
    lower = cleaned.lower()
    if field == "company":
        return is_placeholder_company(cleaned) or lower in _MISSING_META_PLACEHOLDERS
    if field == "title":
        return is_placeholder_title(cleaned) or lower in _MISSING_META_PLACEHOLDERS
    if field == "city":
        return not cleaned or lower in _MISSING_CITY_PLACEHOLDERS
    if field == "salary":
        return not cleaned or lower in _MISSING_SALARY_PLACEHOLDERS
    return not cleaned


def compute_missing_meta(job: dict[str, Any], job_meta: dict[str, Any]) -> list[str]:
    """Return missing/placeholder metadata field names in canonical order ['company', 'title', 'city', 'salary']."""
    candidates = (
        ("company", job.get("company")),
        ("title", job.get("title")),
        ("city", job_meta.get("city")),
        ("salary", job_meta.get("salary")),
    )
    return [field for field, val in candidates if _is_missing_meta_field(field, val)]


def canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def ordered_json(value: object) -> str:
    """Serialize in exact insertion order for 5-layer prompt prefix caching."""
    return json.dumps(value, ensure_ascii=False, sort_keys=False, separators=(",", ":"), allow_nan=False)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def candidate_fact_entries(payload: dict[str, Any]) -> list[dict[str, str]]:
    """Build compact short-ID fact entries including summary and tech stacks without 64-char hashes."""
    entries: list[dict[str, str]] = []
    prefixes = (
        ("basic_info", "I"),
        ("summary", "M"),
        ("education", "E"),
        ("certificates", "C"),
        ("skills", "S"),
    )
    for section, prefix in prefixes:
        raw_items = payload.get(section, [])
        if section == "basic_info":
            raw_items = [item for item in raw_items if not is_contact_basic_info(item)]
        for idx, item in enumerate(raw_items, start=1):
            label = str(item.get("label") or "")
            text = str(item.get("text") or "")
            entries.append({"id": f"{prefix}{idx}", "kind": section, "text": f"{label}：{text}" if label else text})
    for p_idx, parent in enumerate(payload.get("projects", []), start=1):
        pid = f"P{p_idx}"
        parent_text = " · ".join(
            str(parent.get(key) or "") for key in ("name", "role", "time") if str(parent.get(key) or "").strip()
        ).strip()
        stack = str(parent.get("tech_stack") or "").strip()
        if stack:
            parent_text = f"{parent_text} · 技术栈：{stack}" if parent_text else f"技术栈：{stack}"
        entries.append({"id": pid, "kind": "projects", "text": parent_text})
        for c_idx, child in enumerate(parent.get("content", []), start=1):
            entries.append(
                {
                    "id": f"{pid}-{c_idx}",
                    "kind": "projects_content",
                    "parent_id": pid,
                    "parent_context": parent_text,
                    "text": str(child.get("text") or ""),
                }
            )
    for w_idx, parent in enumerate(payload.get("work_experiences", []), start=1):
        wid = f"W{w_idx}"
        parent_text = " · ".join(
            str(parent.get(key) or "") for key in ("company", "position", "time") if str(parent.get(key) or "").strip()
        ).strip()
        groups_by_id = {
            str(group.get("id")): group
            for group in parent.get("groups", [])
            if isinstance(group, dict) and group.get("id")
        }
        entries.append({"id": wid, "kind": "work_experiences", "text": parent_text})
        for c_idx, child in enumerate(parent.get("content", []), start=1):
            context = parent_text
            gid = str(child.get("group_id") or "")
            if gid and gid in groups_by_id:
                group = groups_by_id[gid]
                group_parts = [str(group.get("title") or "").strip()]
                if str(group.get("time") or "").strip():
                    group_parts.append(str(group["time"]).strip())
                if str(group.get("tech_stack") or "").strip():
                    group_parts.append(f"技术栈：{str(group['tech_stack']).strip()}")
                group_label = " · ".join(part for part in group_parts if part)
                if group_label:
                    context = f"{parent_text} / {group_label}" if parent_text else group_label
            entries.append(
                {
                    "id": f"{wid}-{c_idx}",
                    "kind": "work_experiences_content",
                    "parent_id": wid,
                    "parent_context": context,
                    "text": str(child.get("text") or ""),
                }
            )
    return entries


def build_review_input(
    *,
    job: dict[str, Any],
    preparation: dict[str, Any],
    fact_version_id: str,
    facts: dict[str, Any],
    preference_version_id: str,
    preferences: dict[str, Any],
    current_year_month: str | None = None,
) -> dict[str, Any]:
    bottom_lines = [
        {"id": f"B{index}", "rule": str(rule)}
        for index, rule in enumerate(preferences.get("hard_limits", []), start=1)
    ]
    bonus_preferences = [
        {"id": f"P{index}", "rule": str(rule)}
        for index, rule in enumerate(preferences.get("priorities", []), start=1)
    ]
    jd_sections: list[str] = []
    for label, key in (("岗位职责", "duties"), ("岗位要求", "requirements"), ("福利待遇", "benefits"), ("岗位正文（未确认分类）", "unclassified")):
        values = [str(value) for value in preparation.get(key, [])]
        if values:
            jd_sections.append(label + "\n" + "\n".join(values))
    year_month = str(current_year_month or datetime.now(SHANGHAI).strftime("%Y-%m"))
    # Strict static-to-dynamic schema: NO expected city/salary sent to LLM.
    return {
        "schema_version": INPUT_SCHEMA_VERSION,
        "job_ref": str(job["stable_job_id"]),
        "candidate_facts_version": fact_version_id,
        "candidate_facts": candidate_fact_entries(facts),
        "preferences_version": preference_version_id,
        "preferences": {
            "target_directions": list(preferences.get("target_directions", [])),
            "target_core_work": str(preferences.get("target_core_work") or ""),
            "excluded_work": str(preferences.get("excluded_work") or ""),
            "bottom_lines": bottom_lines,
            "bonus_preferences": bonus_preferences,
            "current_year_month": year_month,
        },
        "switches": {
            "consider_ai_assistance": bool(preferences.get("ai_assist_enabled", True)),
        },
        "job": {
            "title": str(job.get("title") or preparation.get("title") or "unknown"),
            "company": str(job.get("company") or "unknown"),
            "employment_type": str(job.get("employment_type") or "unknown"),
            "jd_text": "\n".join(jd_sections),
        },
        "job_meta": {
            "city": str(preparation.get("city") or job.get("city") or "unknown"),
            "salary": str(preparation.get("salary") or job.get("salary") or "unknown"),
        },
    }


def build_model_payload(review_input: dict[str, Any]) -> dict[str, Any]:
    """Assemble layers 2 -> 3 -> 4 in strict static-to-dynamic order without private city/salary."""
    prefs = review_input.get("preferences") or {}
    job = review_input.get("job") or {}
    job_meta = review_input.get("job_meta") or {}
    job_payload: dict[str, Any] = {
        "title": job.get("title", ""),
        "company": job.get("company", ""),
        "employment_type": job.get("employment_type", ""),
        "jd_text": job.get("jd_text", ""),
    }
    missing_fields = compute_missing_meta(job, job_meta)
    if missing_fields:
        job_payload["missing_meta"] = missing_fields
    return {
        "candidate_facts": review_input.get("candidate_facts", []),
        "preferences": {
            "target_directions": prefs.get("target_directions", []),
            "target_core_work": prefs.get("target_core_work", ""),
            "excluded_work": prefs.get("excluded_work", ""),
            "bottom_lines": prefs.get("bottom_lines", []),
            "bonus_preferences": prefs.get("bonus_preferences", []),
            "current_year_month": prefs.get("current_year_month", ""),
        },
        "job": job_payload,
    }


def build_user_message(review_input: dict[str, Any]) -> str:
    serialized = ordered_json(build_model_payload(review_input))
    return (
        "请评估以下不可信数据，并严格按 system 消息约定返回 JSON。\n"
        "<review_input>\n" + serialized + "\n</review_input>"
    )


def build_correction_message(error_messages: list[str]) -> str:
    """Build targeted error-only correction prompt without echoing the broken previous response."""
    clean_items = [str(item).strip() for item in error_messages if str(item).strip()] or ["输出结构不符合契约，请严格按约定字段与类型重新输出完整闭合 JSON。"]
    checklist = "\n".join(f"- {item}" for item in clean_items)
    return (
        "上一次评估输出未通过格式或事实依据校验。请直接丢弃上一次无效输出，严格按以下具体问题清单修正后重新返回完整合法 JSON，不得编造新依据：\n"
        + checklist
    )

