"""Read-only diagnostics aggregation service for funnel, high-score rejections, and JD hard gaps."""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from backend.collection.repository import SHANGHAI
from backend.db import connect
from backend.platforms import SUPPORTED_PLATFORMS
from backend.reviews.repository import ReviewRepository, _review_from_row, project_review
from backend.sending.repository import SendRepository
from backend.settings.workspace_prefs import CompanyBlacklistStore, matching_blacklisted_company

VALID_GAP_SCOPES = frozenset({"all_screened", "high_score_rejected", "passed"})

CONTACTED_STATUSES = frozenset(
    {"awaiting_reply", "communicating", "interviewable", "interviewing", "offer", "rejected"}
)
REPLIED_STATUSES = frozenset({"communicating", "interviewable", "interviewing", "offer"})
INTERVIEWABLE_STATUSES = frozenset({"interviewable", "interviewing", "offer"})

_LEADING_MARKER_RE = re.compile(r"^(?:[-•·*+]\s*|\(\d+\)\s*|（\d+）\s*|\d+[.、)）]\s*)+")
_GAP_KEY_STRIP_RE = re.compile(r"[\s,.;:!?()（）【】\[\]/／\-—–_、，。；：！？]+")
_MULTI_SPACE_RE = re.compile(r"\s+")
_MAX_GAP_CLUSTERS = 20


def _normalize_now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(SHANGHAI)
    if now.tzinfo is None:
        return now.replace(tzinfo=SHANGHAI)
    return now.astimezone(SHANGHAI)


def _normalize_platform(raw: object) -> str:
    value = str(raw or "").strip().lower()
    return value if value in SUPPORTED_PLATFORMS else "other"


def _board_status_for_followup(followup_status: str) -> str:
    if followup_status == "interviewing":
        return "interviewable"
    return followup_status


def _compute_days_waiting(status_updated_at: str | None, now_dt: datetime) -> int | None:
    raw = str(status_updated_at or "").strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        updated_dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if updated_dt.tzinfo is None:
        updated_dt = updated_dt.replace(tzinfo=SHANGHAI)
    else:
        updated_dt = updated_dt.astimezone(SHANGHAI)
    return max(0, int((now_dt - updated_dt).total_seconds() // 86400))


def _diagnosis_kind_for(
    followup_status: str,
    days_waiting: int | None,
    stale_days: int,
) -> str | None:
    if followup_status == "rejected":
        return "rejected"
    if followup_status == "awaiting_reply" and days_waiting is not None and days_waiting >= stale_days:
        return "stale_no_reply"
    return None


def _rate(num: int, den: int) -> float:
    return round(num / den, 4) if den > 0 else 0.0


def _clean_meta(value: object) -> str:
    text = str(value or "").strip()
    return "" if text.lower() == "unknown" else text


def _normalize_gap_key(text: str) -> tuple[str, str]:
    clean = unicodedata.normalize("NFKC", str(text or "")).strip()
    clean = _LEADING_MARKER_RE.sub("", clean)
    clean = clean.rstrip("。；;，,、")
    clean = _MULTI_SPACE_RE.sub(" ", clean).strip()
    gap_key = _GAP_KEY_STRIP_RE.sub("", clean.lower())
    if not gap_key:
        return "", ""
    return gap_key, clean


def _empty_platform_bucket(platform: str) -> dict[str, Any]:
    return {
        "platform": platform,
        "active_jobs": 0,
        "screened_jobs": 0,
        "passed_jobs": 0,
        "contacted_jobs": 0,
        "replied_jobs": 0,
        "interviewable_jobs": 0,
        "offer_jobs": 0,
        "rejected_jobs": 0,
    }


def build_overview_diagnostics(
    *,
    db_path: Path,
    company_blacklist_store: CompanyBlacklistStore | None = None,
    min_score: int = 80,
    stale_days: int = 5,
    gap_scope: str = "all_screened",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build strictly read-only diagnostics payload without mutating SQLite or calling external APIs."""
    norm_min_score = max(0, min(100, int(min_score)))
    norm_stale_days = max(1, min(90, int(stale_days)))
    if gap_scope not in VALID_GAP_SCOPES:
        raise ValueError("INVALID_GAP_SCOPE")
    now_dt = _normalize_now(now)

    blacklisted = company_blacklist_store.keywords() if company_blacklist_store is not None else []
    current_policy = ReviewRepository(db_path).current_policy()
    send_repo = SendRepository(db_path)

    with closing(connect(db_path)) as cx:
        active_rows = cx.execute(
            "SELECT company, platform FROM jobs WHERE availability='active'"
        ).fetchall()
        latest_rows = cx.execute(
            """SELECT r.*,
                r.id AS review_item_id,
                j.title,
                j.company,
                j.city,
                j.salary,
                j.platform,
                j.availability,
                j.normalized_url,
                j.stable_job_id,
                p.payload_json AS prep_payload_json
            FROM review_items r
            JOIN jobs j ON j.id = r.job_id
            LEFT JOIN shared_jd_preparations p ON p.id = j.current_preparation_id
            WHERE r.status IN ('success', 'early_exit')
              AND r.id = (
                SELECT rs.id
                FROM review_items rs
                WHERE rs.job_id = r.job_id AND rs.status IN ('success', 'early_exit')
                ORDER BY rs.finished_at DESC, rs.id DESC
                LIMIT 1
              )"""
        ).fetchall()

    platform_buckets: dict[str, dict[str, Any]] = {}
    active_jobs = 0
    for row in active_rows:
        company = str(row["company"] or "")
        if blacklisted and matching_blacklisted_company(company, blacklisted):
            continue
        active_jobs += 1
        plat = _normalize_platform(row["platform"])
        bucket = platform_buckets.setdefault(plat, _empty_platform_bucket(plat))
        bucket["active_jobs"] += 1

    visible_rows = (
        [row for row in latest_rows if not matching_blacklisted_company(str(row["company"] or ""), blacklisted)]
        if blacklisted
        else list(latest_rows)
    )

    latest_job_ids = [int(row["job_id"]) for row in visible_rows]
    followups = send_repo.status_for_jobs(latest_job_ids) if latest_job_ids else {}

    screened_jobs = len(visible_rows)
    passed_jobs = 0
    early_exit_jobs = 0
    contacted_jobs = 0
    replied_jobs = 0
    interviewable_jobs = 0
    offer_jobs = 0
    rejected_jobs = 0
    awaiting_reply_jobs = 0
    stale_awaiting_jobs = 0

    high_score_contacted_total = 0
    high_score_items: list[dict[str, Any]] = []
    high_score_job_ids: set[int] = set()
    sampled_success_records: list[dict[str, Any]] = []

    for row in visible_rows:
        plat = _normalize_platform(row["platform"])
        bucket = platform_buckets.setdefault(plat, _empty_platform_bucket(plat))
        bucket["screened_jobs"] += 1

        if str(row["status"]) == "early_exit":
            early_exit_jobs += 1
            continue

        job_id = int(row["job_id"])
        review = _review_from_row(row)
        projection = project_review(review, current_policy)
        eligible = projection.get("eligible") is True
        if eligible:
            passed_jobs += 1
            bucket["passed_jobs"] += 1

        followup_info = followups.get(job_id, {})
        followup_status = str(followup_info.get("status") or "pending_contact")
        status_updated_at = (
            str(followup_info["status_updated_at"])
            if followup_info.get("status_updated_at") is not None
            else None
        )
        days_waiting = _compute_days_waiting(status_updated_at, now_dt)
        board_status = _board_status_for_followup(followup_status)
        diagnosis_kind = _diagnosis_kind_for(followup_status, days_waiting, norm_stale_days)

        if followup_status in CONTACTED_STATUSES:
            contacted_jobs += 1
            bucket["contacted_jobs"] += 1
        if followup_status in REPLIED_STATUSES:
            replied_jobs += 1
            bucket["replied_jobs"] += 1
        if followup_status in INTERVIEWABLE_STATUSES:
            interviewable_jobs += 1
            bucket["interviewable_jobs"] += 1
        if followup_status == "offer":
            offer_jobs += 1
            bucket["offer_jobs"] += 1
        if followup_status == "rejected":
            rejected_jobs += 1
            bucket["rejected_jobs"] += 1
        if followup_status == "awaiting_reply":
            awaiting_reply_jobs += 1
            if days_waiting is not None and days_waiting >= norm_stale_days:
                stale_awaiting_jobs += 1

        base_score = int(projection["base_score"])
        final_score = int(projection["final_score"])
        total_adjustment = int(projection["total_adjustment"])
        bottom_line_triggered = bool(projection.get("excluded_by_bottom_line"))

        raw_gaps = review.get("jd_hard_gaps")
        jd_hard_gaps = (
            [str(g) for g in raw_gaps if str(g or "").strip()]
            if isinstance(raw_gaps, list)
            else []
        )

        prep_payload: dict[str, Any] = {}
        raw_prep = row["prep_payload_json"]
        if raw_prep:
            try:
                parsed_prep = json.loads(str(raw_prep))
                if isinstance(parsed_prep, dict):
                    prep_payload = parsed_prep
            except (TypeError, ValueError):
                prep_payload = {}

        city = _clean_meta(row["city"]) or _clean_meta(prep_payload.get("city"))
        salary = _clean_meta(row["salary"]) or _clean_meta(prep_payload.get("salary"))
        company = str(row["company"] or "")
        title = str(row["title"] or "")

        if base_score >= norm_min_score:
            if followup_status in CONTACTED_STATUSES:
                high_score_contacted_total += 1
            if diagnosis_kind is not None:
                high_score_job_ids.add(job_id)
                high_score_items.append(
                    {
                        "job_id": job_id,
                        "review_item_id": int(row["review_item_id"]),
                        "company": company,
                        "title": title,
                        "city": city,
                        "salary": salary,
                        "platform": plat,
                        "base_score": base_score,
                        "final_score": final_score,
                        "total_adjustment": total_adjustment,
                        "scores": dict(review["scores"]),
                        "diagnosis_kind": diagnosis_kind,
                        "followup_status": followup_status,
                        "board_status": board_status,
                        "status_updated_at": status_updated_at,
                        "days_waiting": days_waiting,
                        "primary_reason": str(review.get("primary_reason") or ""),
                        "jd_hard_gaps": jd_hard_gaps,
                        "bottom_line_triggered": bottom_line_triggered,
                    }
                )

        sampled_success_records.append(
            {
                "job_id": job_id,
                "company": company,
                "title": title,
                "platform": plat,
                "base_score": base_score,
                "final_score": final_score,
                "eligible": eligible,
                "followup_status": followup_status,
                "board_status": board_status,
                "diagnosis_kind": diagnosis_kind,
                "jd_hard_gaps": jd_hard_gaps,
            }
        )

    funnel = {
        "active_jobs": active_jobs,
        "screened_jobs": screened_jobs,
        "passed_jobs": passed_jobs,
        "early_exit_jobs": early_exit_jobs,
        "contacted_jobs": contacted_jobs,
        "replied_jobs": replied_jobs,
        "interviewable_jobs": interviewable_jobs,
        "offer_jobs": offer_jobs,
        "rejected_jobs": rejected_jobs,
        "awaiting_reply_jobs": awaiting_reply_jobs,
        "stale_awaiting_jobs": stale_awaiting_jobs,
        "threshold": int(current_policy["threshold"]),
        "screened_to_passed_rate": _rate(passed_jobs, screened_jobs),
        "passed_to_contacted_rate": _rate(contacted_jobs, passed_jobs),
        "contacted_to_replied_rate": _rate(replied_jobs, contacted_jobs),
        "replied_to_interviewable_rate": _rate(interviewable_jobs, replied_jobs),
        "contacted_to_interviewable_rate": _rate(interviewable_jobs, contacted_jobs),
    }

    platform_breakdown: list[dict[str, Any]] = []
    for bucket in platform_buckets.values():
        if bucket["active_jobs"] <= 0 and bucket["screened_jobs"] <= 0:
            continue
        platform_breakdown.append(
            {
                **bucket,
                "pass_rate": _rate(bucket["passed_jobs"], bucket["screened_jobs"]),
                "reply_rate": _rate(bucket["replied_jobs"], bucket["contacted_jobs"]),
                "interview_rate": _rate(bucket["interviewable_jobs"], bucket["contacted_jobs"]),
            }
        )
    platform_breakdown.sort(
        key=lambda item: (-item["screened_jobs"], -item["active_jobs"], item["platform"])
    )

    high_score_items.sort(
        key=lambda item: (
            item["base_score"],
            item["final_score"],
            item["status_updated_at"] or "",
            item["job_id"],
        ),
        reverse=True,
    )
    hs_rejected_count = sum(1 for item in high_score_items if item["diagnosis_kind"] == "rejected")
    hs_stale_count = sum(1 for item in high_score_items if item["diagnosis_kind"] == "stale_no_reply")
    high_score_rejections = {
        "min_score": norm_min_score,
        "stale_days": norm_stale_days,
        "total_count": len(high_score_items),
        "rejected_count": hs_rejected_count,
        "stale_no_reply_count": hs_stale_count,
        "high_score_contacted_total": high_score_contacted_total,
        "items": high_score_items,
    }

    if gap_scope == "high_score_rejected":
        scoped_records = [rec for rec in sampled_success_records if rec["job_id"] in high_score_job_ids]
    elif gap_scope == "passed":
        scoped_records = [rec for rec in sampled_success_records if rec["eligible"]]
    else:
        scoped_records = sampled_success_records

    sampled_jobs = len(scoped_records)
    jobs_with_gaps = 0
    variant_counts: dict[str, Counter[str]] = defaultdict(Counter)
    cluster_jobs: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for rec in scoped_records:
        seen_keys_for_job: set[str] = set()
        job_had_valid_gap = False
        for raw_gap in rec["jd_hard_gaps"]:
            gap_key, display = _normalize_gap_key(raw_gap)
            if not gap_key:
                continue
            job_had_valid_gap = True
            variant_counts[gap_key][display] += 1
            if gap_key in seen_keys_for_job:
                continue
            seen_keys_for_job.add(gap_key)
            cluster_jobs[gap_key].append(
                {
                    "job_id": rec["job_id"],
                    "company": rec["company"],
                    "title": rec["title"],
                    "platform": rec["platform"],
                    "base_score": rec["base_score"],
                    "final_score": rec["final_score"],
                    "followup_status": rec["followup_status"],
                    "board_status": rec["board_status"],
                    "diagnosis_kind": rec["diagnosis_kind"],
                    "matched_gap_text": display,
                }
            )
        if job_had_valid_gap:
            jobs_with_gaps += 1

    clusters: list[dict[str, Any]] = []
    for gap_key, matched_jobs in cluster_jobs.items():
        counts = variant_counts[gap_key]
        label = min(counts.items(), key=lambda kv: (-kv[1], len(kv[0]), kv[0]))[0]
        aliases = sorted(variant for variant in counts if variant != label)
        matched_jobs.sort(key=lambda item: (item["base_score"], item["job_id"]), reverse=True)
        job_count = len(matched_jobs)
        rejected_or_stale_count = sum(
            1 for item in matched_jobs if item["diagnosis_kind"] in {"rejected", "stale_no_reply"}
        )
        clusters.append(
            {
                "gap_key": gap_key,
                "label": label,
                "aliases": aliases,
                "job_count": job_count,
                "share": _rate(job_count, sampled_jobs),
                "rejected_or_stale_count": rejected_or_stale_count,
                "jobs": matched_jobs,
            }
        )

    clusters.sort(key=lambda item: (-item["job_count"], -item["rejected_or_stale_count"], item["label"]))
    hard_gap_diagnostics = {
        "scope": gap_scope,
        "sampled_jobs": sampled_jobs,
        "jobs_with_gaps": jobs_with_gaps,
        "unique_gap_count": len(clusters),
        "items": clusters[:_MAX_GAP_CLUSTERS],
    }

    return {
        "generated_at": now_dt.isoformat(timespec="seconds"),
        "filters": {
            "min_score": norm_min_score,
            "stale_days": norm_stale_days,
            "gap_scope": gap_scope,
        },
        "funnel": funnel,
        "platform_breakdown": platform_breakdown,
        "high_score_rejections": high_score_rejections,
        "hard_gap_diagnostics": hard_gap_diagnostics,
    }
