"""Read-only aggregation service for the workspace overview endpoint."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
from typing import Any

from backend.db import connect
from backend.monitoring.service import ChatMonitorService
from backend.reviews.repository import ReviewRepository, _review_from_row, project_review
from backend.sending.repository import SendRepository
from backend.settings.connectivity import (
    ChromeCdpStore,
    SendingPolicyStore,
    default_sending_policy,
    evaluate_send_window,
    read_boss_activity_today,
)
from backend.settings.key_store import KeyStore, KeyStoreFailure
from backend.settings.workspace_prefs import (
    CompanyBlacklistStore,
    WorkspaceModeStore,
    matching_blacklisted_company,
)
from backend.usage_ledger import ModelUsageRepository

BOARD_STATUS_KEYS = (
    "pending_contact",
    "awaiting_reply",
    "communicating",
    "interviewable",
    "offer",
    "rejected",
    "hidden",
    "early_exit",
)

MODEL_USAGE_PRICING_REFERENCE = {
    "currency": "CNY",
    "input_cache_hit_per_million": 0.2,
    "input_cache_miss_per_million": 2.0,
    "output_per_million": 3.0,
    "note": "按常见 DeepSeek 参考单价估算（缓存命中 ¥0.2/百万、未命中输入 ¥2/百万、输出 ¥3/百万），未计入空闲时段折扣及不同模型/服务商差价，实际费用请以所用模型服务商账单为准。",
}


def _format_usage_bucket(raw: dict[str, Any]) -> dict[str, Any]:
    prompt = max(0, int(raw.get("prompt_tokens") or 0))
    hit = max(0, int(raw.get("prompt_cache_hit_tokens") or 0))
    miss = max(0, int(raw.get("prompt_cache_miss_tokens") or 0))
    completion = max(0, int(raw.get("completion_tokens") or 0))
    effective_miss = max(miss, max(0, prompt - hit))
    cache_hit_rate = round(min(hit, prompt) / prompt, 4) if prompt > 0 else 0.0
    estimated_cost_cny = round(
        (hit * 0.2 + effective_miss * 2.0 + completion * 3.0) / 1_000_000,
        4,
    )
    estimated_saved_cny = round((hit * (2.0 - 0.2)) / 1_000_000, 4)
    return {
        "call_count": max(0, int(raw.get("call_count") or 0)),
        "success_count": max(0, int(raw.get("success_count") or 0)),
        "failed_count": max(0, int(raw.get("failed_count") or 0)),
        "prompt_tokens": prompt,
        "prompt_cache_hit_tokens": hit,
        "prompt_cache_miss_tokens": miss,
        "completion_tokens": completion,
        "total_tokens": max(0, int(raw.get("total_tokens") or 0)),
        "reasoning_tokens": max(0, int(raw.get("reasoning_tokens") or 0)),
        "by_stage": dict(raw.get("by_stage") or {}),
        "by_model": dict(raw.get("by_model") or {}),
        "cache_hit_rate": cache_hit_rate,
        "estimated_cost_cny": estimated_cost_cny,
        "estimated_saved_cny": estimated_saved_cny,
    }


def _read_effective_cdp_url(chrome_cdp_store: ChromeCdpStore | Any) -> str:
    attr = getattr(chrome_cdp_store, "effective_url", "")
    return str(attr() if callable(attr) else attr)


def _is_cdp_explicitly_configured(chrome_cdp_store: ChromeCdpStore | Any) -> bool:
    reader = getattr(chrome_cdp_store, "read", None)
    if not callable(reader):
        return False
    try:
        data = reader()
        return isinstance(data, dict) and data.get("source") in {"saved", "env"}
    except Exception:
        return False


def _read_api_key_configured(key_store: KeyStore | Any) -> bool:
    try:
        return bool(key_store.status().get("configured"))
    except KeyStoreFailure:
        return False


def build_overview_summary(
    *,
    db_path: Path,
    key_store: KeyStore | Any,
    chrome_cdp_store: ChromeCdpStore | Any,
    sending_policy_store: SendingPolicyStore | None,
    chat_monitor_service: ChatMonitorService | Any,
    adapter_mode: str,
    company_blacklist_store: CompanyBlacklistStore | None = None,
    workspace_mode_store: WorkspaceModeStore | None = None,
    usage_repository: ModelUsageRepository | None = None,
    sandbox_active: bool = False,
) -> dict[str, Any]:
    """Build the read-only overview summary payload without mutating SQLite or calling external APIs."""
    review_repo = ReviewRepository(db_path)
    current_policy = review_repo.current_policy()
    send_repo = SendRepository(db_path)
    blacklisted = company_blacklist_store.keywords() if company_blacklist_store is not None else []

    with closing(connect(db_path)) as cx:
        latest_fact_row = cx.execute(
            "SELECT id FROM candidate_fact_versions ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        facts_saved = latest_fact_row is not None
        selection_saved = False
        if latest_fact_row is not None:
            latest_selection_row = cx.execute(
                "SELECT payload_json FROM resume_selection_versions WHERE fact_version_id = ? ORDER BY seq DESC LIMIT 1",
                (latest_fact_row["id"],),
            ).fetchone()
            if latest_selection_row is not None:
                try:
                    sel_payload = json.loads(latest_selection_row["payload_json"])
                    selection_saved = bool(
                        isinstance(sel_payload, dict) and sel_payload.get("display_counts_confirmed")
                    )
                except (ValueError, TypeError):
                    selection_saved = False
        preferences_saved = cx.execute("SELECT 1 FROM job_preference_versions LIMIT 1").fetchone() is not None
        if blacklisted:
            active_companies = cx.execute("SELECT company FROM jobs WHERE availability='active'").fetchall()
            active_jobs = sum(
                1
                for row in active_companies
                if not matching_blacklisted_company(str(row["company"] or ""), blacklisted)
            )
        else:
            active_jobs = int(cx.execute("SELECT count(*) FROM jobs WHERE availability='active'").fetchone()[0])
        latest_rows = cx.execute(
            """SELECT r.*, j.availability, j.company
            FROM review_items r
            JOIN jobs j ON j.id = r.job_id
            WHERE r.status IN ('success', 'early_exit')
              AND r.id = (
                SELECT rs.id
                FROM review_items rs
                WHERE rs.job_id = r.job_id AND rs.status IN ('success', 'early_exit')
                ORDER BY rs.finished_at DESC, rs.id DESC
                LIMIT 1
              )"""
        ).fetchall()

    visible_rows = (
        [row for row in latest_rows if not matching_blacklisted_company(str(row["company"] or ""), blacklisted)]
        if blacklisted
        else list(latest_rows)
    )
    screened_jobs = len(visible_rows)
    passed_jobs = 0
    early_exit_jobs = 0
    status_counts: dict[str, int] = {key: 0 for key in BOARD_STATUS_KEYS}

    latest_job_ids = [int(row["job_id"]) for row in visible_rows]
    followups = send_repo.status_for_jobs(latest_job_ids) if latest_job_ids else {}

    for row in visible_rows:
        row_status = str(row["status"])
        if row_status == "early_exit":
            early_exit_jobs += 1
            status_counts["early_exit"] += 1
            continue

        projection = project_review(_review_from_row(row), current_policy)
        if projection.get("eligible") is True:
            passed_jobs += 1

        job_id = int(row["job_id"])
        followup_status = str(followups.get(job_id, {}).get("status") or "pending_contact")
        if followup_status == "pending_contact":
            if projection.get("eligible") and row["availability"] == "active":
                status_counts["pending_contact"] += 1
        elif followup_status in status_counts:
            status_counts[followup_status] += 1

    contacted_jobs = (
        status_counts["awaiting_reply"]
        + status_counts["communicating"]
        + status_counts["interviewable"]
        + status_counts["offer"]
        + status_counts["rejected"]
    )
    replied_jobs = (
        status_counts["communicating"]
        + status_counts["interviewable"]
        + status_counts["offer"]
    )
    pass_rate = round(passed_jobs / screened_jobs, 4) if screened_jobs > 0 else 0.0
    reply_rate = round(replied_jobs / contacted_jobs, 4) if contacted_jobs > 0 else 0.0

    sending_policy = sending_policy_store.read() if sending_policy_store is not None else default_sending_policy()
    boss_activity = read_boss_activity_today(
        db_path,
        daily_send_limit=sending_policy["daily_send_limit"],
    )
    win = evaluate_send_window(sending_policy)
    sending_window = {
        "window_enabled": bool(win["window_enabled"]),
        "allowed": bool(win["allowed"]),
        "message": str(win["message"]),
        "next_window_text": str(win["next_window_text"]),
        "send_windows": list(sending_policy.get("send_windows") or []),
    }

    replies_state = chat_monitor_service.get_replies()
    replies_by_job = replies_state.get("replies_by_job") or {}
    parsed_replies: list[tuple[int, dict[str, Any]]] = []
    for raw_key, entry in replies_by_job.items():
        if not isinstance(entry, dict):
            continue
        try:
            job_id = int(entry.get("job_id") or raw_key)
        except (TypeError, ValueError):
            continue
        parsed_replies.append((job_id, entry))

    reply_job_ids = [job_id for job_id, _ in parsed_replies]
    missing_followup_ids = [job_id for job_id in reply_job_ids if job_id not in followups]
    if missing_followup_ids:
        followups = {**followups, **send_repo.status_for_jobs(missing_followup_ids)}

    recent_hr_replies: list[dict[str, Any]] = []
    for job_id, entry in parsed_replies:
        company_name = str(entry.get("company") or "")
        if blacklisted and matching_blacklisted_company(company_name, blacklisted):
            continue
        board_status = str(followups.get(int(job_id), {}).get("status") or "communicating")
        recent_hr_replies.append(
            {
                "job_id": job_id,
                "company": company_name,
                "title": str(entry.get("title") or ""),
                "hr_name": str(entry.get("hr_name") or ""),
                "latest_message": str(entry.get("latest_message") or ""),
                "unread_count": int(entry.get("unread_count") or 0),
                "time_text": str(entry.get("time_text") or ""),
                "detected_at": str(entry.get("detected_at") or ""),
                "chat_url": str(entry.get("chat_url") or ""),
                "board_status": board_status,
            }
        )
    recent_hr_replies.sort(key=lambda item: (item["detected_at"], item["job_id"]), reverse=True)
    recent_hr_replies = recent_hr_replies[:6]

    monitor_summary = {
        "auto_enabled": bool(replies_state.get("auto_enabled", False)),
        "interval_minutes": int(replies_state.get("interval_minutes", 15)),
        "scans_today": int(replies_state.get("scans_today", 0)),
        "daily_scan_limit": int(replies_state.get("daily_scan_limit", 40)),
        "last_scan_at": replies_state.get("last_scan_at"),
        "safety_alert": str(replies_state.get("safety_alert") or ""),
    }

    cdp_configured = _is_cdp_explicitly_configured(chrome_cdp_store)
    workspace_mode = (
        workspace_mode_store.read(db_path=db_path, chrome_cdp_configured=cdp_configured)
        if workspace_mode_store is not None
        else WorkspaceModeStore.detect_default(db_path=db_path, chrome_cdp_configured=cdp_configured)
    )

    usage_repo = usage_repository if usage_repository is not None else ModelUsageRepository(db_path)
    model_usage = {
        "all_time": _format_usage_bucket(usage_repo.summary()),
        "last_7_days": _format_usage_bucket(usage_repo.summary(days=7)),
        "pricing_reference": dict(MODEL_USAGE_PRICING_REFERENCE),
    }

    return {
        "readiness": {
            "facts_saved": facts_saved,
            "preferences_saved": preferences_saved,
            "selection_saved": selection_saved,
            "profile_ready": facts_saved and preferences_saved and selection_saved,
            "api_key_configured": _read_api_key_configured(key_store),
            "chrome_cdp_url": _read_effective_cdp_url(chrome_cdp_store),
            "adapter_mode": str(adapter_mode),
            "boss_connector_enabled": bool(workspace_mode["boss_connector_enabled"]),
            "workspace_mode_source": str(workspace_mode["source"]),
            "sandbox_active": bool(sandbox_active),
        },
        "funnel": {
            "active_jobs": active_jobs,
            "screened_jobs": screened_jobs,
            "passed_jobs": passed_jobs,
            "early_exit_jobs": early_exit_jobs,
            "contacted_jobs": contacted_jobs,
            "replied_jobs": replied_jobs,
            "pass_rate": pass_rate,
            "reply_rate": reply_rate,
            "threshold": int(current_policy["threshold"]),
            "status_counts": status_counts,
        },
        "boss_activity": boss_activity,
        "sending_window": sending_window,
        "recent_hr_replies": recent_hr_replies,
        "monitor_summary": monitor_summary,
        "model_usage": model_usage,
    }
