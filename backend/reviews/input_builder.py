from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.reviews.prompts import INPUT_SCHEMA_VERSION


SHANGHAI = timezone(timedelta(hours=8))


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
        for idx, item in enumerate(payload.get(section, []), start=1):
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
            "city": str(preparation.get("city") or "unknown"),
            "salary": str(preparation.get("salary") or "unknown"),
        },
    }


def build_model_payload(review_input: dict[str, Any]) -> dict[str, Any]:
    """Assemble layers 2 -> 3 -> 4 in strict static-to-dynamic order without private city/salary."""
    prefs = review_input.get("preferences") or {}
    job = review_input.get("job") or {}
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
        "job": {
            "title": job.get("title", ""),
            "company": job.get("company", ""),
            "employment_type": job.get("employment_type", ""),
            "jd_text": job.get("jd_text", ""),
        },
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

