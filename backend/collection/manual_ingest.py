"""Universal manual JD paste ingestion with two-layer dedup and non-destructive merge."""

from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from backend.collection.filters import normalize_city
from backend.collection.identity import normalize_job_url, stable_job_id
from backend.collection.repository import canonical_json, now_text, sha256_text
from backend.collection.schemas import ManualJobIngestRequest
from backend.db import connect, transaction
from backend.platforms import (
    MANUAL_JOB_ID_PREFIX,
    MANUAL_PLACEHOLDER_COMPANY,
    MANUAL_PLACEHOLDER_TITLE,
    compute_dedup_fingerprint,
    compute_jd_text_fingerprint,
    compute_job_capabilities,
    infer_platform_from_url,
    is_placeholder_company,
    is_placeholder_title,
    is_valid_boss_detail_url,
)
from backend.preparation.redaction import RedactionFailure
from backend.preparation.service import PreparationFailure, PreparationService


class ManualIngestConflict(RuntimeError):
    """Raised when a manual ingest action conflicts with existing duplicate state."""


class ManualIngestValidationError(ValueError):
    """Raised when pasted JD content cannot produce a valid shared preparation."""


def _job_summary(connection: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    city = str(row["city"] or "").strip()
    salary = str(row["salary"] or "").strip()
    if (not city or not salary) and row["current_preparation_id"] is not None:
        prep = connection.execute(
            "SELECT payload_json FROM shared_jd_preparations WHERE id=?",
            (row["current_preparation_id"],),
        ).fetchone()
        if prep is not None:
            try:
                parsed = json.loads(str(prep["payload_json"]))
                if isinstance(parsed, dict):
                    city = city or str(parsed.get("city") or "").strip()
                    salary = salary or str(parsed.get("salary") or "").strip()
            except (ValueError, TypeError):
                pass
    return {
        "job_id": int(row["id"]),
        "platform": str(row["platform"]),
        "ingest_mode": str(row["ingest_mode"]),
        "stable_job_id": str(row["stable_job_id"]),
        "normalized_url": row["normalized_url"],
        "title": str(row["title"]),
        "company": str(row["company"]),
        "city": city,
        "salary": salary,
        "availability": str(row["availability"]),
        "updated_at": str(row["updated_at"]),
        "capabilities": compute_job_capabilities(
            platform=row["platform"],
            normalized_url=row["normalized_url"],
            stable_job_id=row["stable_job_id"],
        ),
    }


def _find_exact_url_matches(
    connection: sqlite3.Connection,
    *,
    platform: str,
    normalized_url: str,
) -> list[sqlite3.Row]:
    sid = stable_job_id(normalized_url)
    return list(
        connection.execute(
            """SELECT * FROM jobs
            WHERE (platform=? AND stable_job_id=?) OR normalized_url=?
            ORDER BY id ASC""",
            (platform, sid, normalized_url),
        ).fetchall()
    )


def _find_fingerprint_matches(
    connection: sqlite3.Connection,
    *,
    jd_fp: str,
    raw_sha256: str,
    company: str | None,
    title: str | None,
) -> list[sqlite3.Row]:
    matched_ids: list[int] = []
    seen: set[int] = set()

    def _add(job_id: int) -> None:
        if job_id not in seen:
            seen.add(job_id)
            matched_ids.append(job_id)

    for row in connection.execute(
        "SELECT id FROM jobs WHERE dedup_fingerprint=? ORDER BY id ASC",
        (jd_fp,),
    ).fetchall():
        _add(int(row["id"]))

    for row in connection.execute(
        "SELECT DISTINCT job_id FROM job_detail_versions WHERE source_sha256=? ORDER BY job_id ASC",
        (raw_sha256,),
    ).fetchall():
        _add(int(row["job_id"]))

    for row in connection.execute(
        """SELECT j.id, d.qualified_text
        FROM jobs j
        JOIN job_detail_versions d ON d.id = j.current_detail_version_id
        ORDER BY j.id ASC"""
    ).fetchall():
        jid = int(row["id"])
        if jid in seen:
            continue
        if compute_jd_text_fingerprint(str(row["qualified_text"] or "")) == jd_fp:
            _add(jid)

    if company and title and not is_placeholder_company(company) and not is_placeholder_title(title):
        soft_fp = compute_dedup_fingerprint(company, title, None)
        if soft_fp:
            for row in connection.execute(
                "SELECT id, company, title FROM jobs ORDER BY id ASC"
            ).fetchall():
                jid = int(row["id"])
                if jid in seen:
                    continue
                if is_placeholder_company(row["company"]) or is_placeholder_title(row["title"]):
                    continue
                if compute_dedup_fingerprint(row["company"], row["title"], None) == soft_fp:
                    _add(jid)

    if not matched_ids:
        return []
    placeholders = ",".join("?" for _ in matched_ids)
    rows_by_id = {
        int(row["id"]): row
        for row in connection.execute(
            f"SELECT * FROM jobs WHERE id IN ({placeholders})",
            matched_ids,
        ).fetchall()
    }
    return [rows_by_id[jid] for jid in matched_ids if jid in rows_by_id]


def _pick_target(matches: list[sqlite3.Row], target_job_id: int | None) -> sqlite3.Row:
    if target_job_id is None:
        return matches[0]
    for row in matches:
        if int(row["id"]) == target_job_id:
            return row
    raise ManualIngestConflict("TARGET_JOB_MISMATCH")


def _build_manual_preparation(raw: str, card: dict[str, Any]) -> tuple[str, str, str, str]:
    try:
        return PreparationService._build(raw, card, allow_limited_manual=True)
    except (PreparationFailure, RedactionFailure) as exc:
        raise ManualIngestValidationError(str(exc) or "CLEANED_JD_INSUFFICIENT") from exc


def _update_existing_job_detail(
    connection: sqlite3.Connection,
    *,
    target: sqlite3.Row,
    jd_text: str,
    jd_fp: str,
    normalized_url: str | None,
    title: str | None,
    company: str | None,
    city: str,
    salary: str,
) -> sqlite3.Row:
    job_id = int(target["id"])
    source_hash = sha256_text(jd_text)
    new_title = title if (title and is_placeholder_title(target["title"])) else str(target["title"])
    new_company = company if (company and is_placeholder_company(target["company"])) else str(target["company"])
    existing_city = str(target["city"] or "").strip()
    existing_salary = str(target["salary"] or "").strip()
    new_city = city if (city and not existing_city) else existing_city
    new_salary = salary if (salary and not existing_salary) else existing_salary
    effective_url = target["normalized_url"] or normalized_url

    existing_detail = connection.execute(
        "SELECT id, source_summary_json FROM job_detail_versions WHERE job_id=? AND source_sha256=?",
        (job_id, source_hash),
    ).fetchone()
    fallback_payload_json: str | None = None
    if existing_detail is not None:
        frozen_metadata = canonical_json(json.loads(str(existing_detail["source_summary_json"])))
        metadata_dict = json.loads(frozen_metadata)
        source_card = {**metadata_dict, "company": new_company}
        payload_json, _, metadata_json, metadata_hash = _build_manual_preparation(jd_text, source_card)
        if metadata_json != frozen_metadata:
            raise ManualIngestValidationError("SOURCE_METADATA_DRIFT")
        if (
            (is_placeholder_company(target["company"]) or str(target["ingest_mode"]) == "manual")
            and not is_placeholder_company(new_company)
        ):
            fallback_payload_json, _, _, _ = _build_manual_preparation(
                jd_text, {**metadata_dict, "company": ""}
            )
        detail_id = int(existing_detail["id"])
    else:
        card = {
            "stable_job_id": str(target["stable_job_id"]),
            "url": str(effective_url or ""),
            "title": new_title,
            "company": new_company,
            "city": new_city,
            "salary": new_salary,
            "experience": "",
            "education": "",
            "employment_type": "unknown",
        }
        payload_json, _, metadata_json, metadata_hash = _build_manual_preparation(jd_text, card)
        now = now_text()
        detail_id = int(
            connection.execute(
                """INSERT INTO job_detail_versions(job_id,source_sha256,source_summary_json,qualified_text,acquired_at,created_at)
                VALUES(?,?,?,?,?,?)""",
                (job_id, source_hash, metadata_json, jd_text, now, now),
            ).lastrowid
        )

    try:
        prep_id = PreparationService._preparation_id(
            connection,
            detail_id=detail_id,
            source_hash=source_hash,
            metadata_hash=metadata_hash,
            payload_json=payload_json,
            fallback_payload_json=fallback_payload_json,
        )
    except PreparationFailure as exc:
        raise ManualIngestValidationError(str(exc) or "PREPARATION_CACHE_CONFLICT") from exc
    connection.execute(
        """UPDATE jobs
        SET current_detail_version_id=?,
            current_preparation_id=?,
            availability='active',
            title=?,
            company=?,
            city=?,
            salary=?,
            normalized_url=COALESCE(normalized_url, ?),
            dedup_fingerprint=COALESCE(dedup_fingerprint, ?),
            updated_at=?
        WHERE id=?""",
        (
            detail_id,
            prep_id,
            new_title,
            new_company,
            new_city or None,
            new_salary or None,
            normalized_url,
            jd_fp,
            now_text(),
            job_id,
        ),
    )
    refreshed = connection.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    assert refreshed is not None
    return refreshed


def ingest_manual_job(db_path: Path, payload: ManualJobIngestRequest) -> dict[str, Any]:
    """Ingest a manually pasted JD with two-layer deduplication and non-destructive merge."""
    jd_text = payload.jd_text
    platform = payload.platform or infer_platform_from_url(payload.source_url)
    normalized_url: str | None = None
    url_fallback_used = False
    if payload.source_url:
        try:
            parsed_source = urlsplit(payload.source_url.strip())
        except ValueError as exc:
            raise ManualIngestValidationError("INVALID_SOURCE_URL") from exc
        if (
            parsed_source.scheme.lower() not in {"http", "https"}
            or not (parsed_source.hostname or "").strip()
            or parsed_source.username
            or parsed_source.password
        ):
            raise ManualIngestValidationError("INVALID_SOURCE_URL")
        try:
            normalized_url = normalize_job_url(platform, payload.source_url)
        except ValueError:
            try:
                normalized_url = normalize_job_url("other", payload.source_url)
                url_fallback_used = True
            except ValueError as fallback_exc:
                raise ManualIngestValidationError("INVALID_SOURCE_URL") from fallback_exc

    clean_city = normalize_city(payload.city or "") if payload.city else ""
    clean_salary = payload.salary or ""
    jd_fp = compute_jd_text_fingerprint(jd_text)
    raw_sha256 = sha256_text(jd_text)

    # Read-only detection pass first for detect/reuse so we never acquire a write lock unnecessarily.
    if payload.conflict_action in {"detect", "reuse"}:
        with connect(db_path) as connection:
            if normalized_url is not None:
                url_matches = _find_exact_url_matches(
                    connection, platform=platform, normalized_url=normalized_url
                )
                if url_matches:
                    target = _pick_target(url_matches, payload.target_job_id)
                    if payload.conflict_action == "detect":
                        return {
                            "status": "duplicate",
                            "match_type": "exact_url",
                            "created": False,
                            "job": _job_summary(connection, target),
                            "duplicates": [_job_summary(connection, r) for r in url_matches[:5]],
                        }
                    return {
                        "status": "reused",
                        "match_type": "exact_url",
                        "created": False,
                        "job": _job_summary(connection, target),
                    }
            fp_matches = _find_fingerprint_matches(
                connection,
                jd_fp=jd_fp,
                raw_sha256=raw_sha256,
                company=payload.company,
                title=payload.title,
            )
            if fp_matches:
                target = _pick_target(fp_matches, payload.target_job_id)
                if payload.conflict_action == "detect":
                    return {
                        "status": "duplicate",
                        "match_type": "jd_fingerprint",
                        "created": False,
                        "job": _job_summary(connection, fp_matches[0]),
                        "duplicates": [_job_summary(connection, r) for r in fp_matches[:5]],
                    }
                return {
                    "status": "reused",
                    "match_type": "jd_fingerprint",
                    "created": False,
                    "job": _job_summary(connection, target),
                }
            if payload.conflict_action == "reuse":
                if payload.target_job_id is None:
                    raise ManualIngestConflict("TARGET_JOB_REQUIRED")
                explicit_target = connection.execute(
                    "SELECT * FROM jobs WHERE id=?",
                    (payload.target_job_id,),
                ).fetchone()
                if explicit_target is None:
                    raise ManualIngestConflict("TARGET_JOB_NOT_FOUND")
                return {
                    "status": "reused",
                    "match_type": "target_job_id",
                    "created": False,
                    "job": _job_summary(connection, explicit_target),
                }

    # Atomic write path (detect with no match -> create; update_detail; force_create; or reuse with no match -> create).
    with transaction(db_path) as connection:
        force_created = False
        if normalized_url is not None:
            url_matches = _find_exact_url_matches(
                connection, platform=platform, normalized_url=normalized_url
            )
            if url_matches:
                if payload.conflict_action == "force_create":
                    raise ManualIngestConflict("EXACT_URL_DUPLICATE_CANNOT_FORCE_CREATE")
                target = _pick_target(url_matches, payload.target_job_id)
                if payload.conflict_action == "detect":
                    return {
                        "status": "duplicate",
                        "match_type": "exact_url",
                        "created": False,
                        "job": _job_summary(connection, target),
                        "duplicates": [_job_summary(connection, r) for r in url_matches[:5]],
                    }
                if payload.conflict_action == "reuse":
                    return {
                        "status": "reused",
                        "match_type": "exact_url",
                        "created": False,
                        "job": _job_summary(connection, target),
                    }
                refreshed = _update_existing_job_detail(
                    connection,
                    target=target,
                    jd_text=jd_text,
                    jd_fp=jd_fp,
                    normalized_url=normalized_url,
                    title=payload.title,
                    company=payload.company,
                    city=clean_city,
                    salary=clean_salary,
                )
                return {
                    "status": "updated",
                    "match_type": "exact_url",
                    "created": False,
                    "job": _job_summary(connection, refreshed),
                }

        fp_matches = _find_fingerprint_matches(
            connection,
            jd_fp=jd_fp,
            raw_sha256=raw_sha256,
            company=payload.company,
            title=payload.title,
        )
        if fp_matches:
            if payload.conflict_action == "detect":
                return {
                    "status": "duplicate",
                    "match_type": "jd_fingerprint",
                    "created": False,
                    "job": _job_summary(connection, fp_matches[0]),
                    "duplicates": [_job_summary(connection, r) for r in fp_matches[:5]],
                }
            if payload.conflict_action == "reuse":
                target = _pick_target(fp_matches, payload.target_job_id)
                return {
                    "status": "reused",
                    "match_type": "jd_fingerprint",
                    "created": False,
                    "job": _job_summary(connection, target),
                }
            if payload.conflict_action == "reuse":
                if payload.target_job_id is None:
                    raise ManualIngestConflict("TARGET_JOB_REQUIRED")
                explicit_target = connection.execute(
                    "SELECT * FROM jobs WHERE id=?",
                    (payload.target_job_id,),
                ).fetchone()
                if explicit_target is None:
                    raise ManualIngestConflict("TARGET_JOB_NOT_FOUND")
                return {
                    "status": "reused",
                    "match_type": "target_job_id",
                    "created": False,
                    "job": _job_summary(connection, explicit_target),
                }
            if payload.conflict_action == "update_detail":
                target = _pick_target(fp_matches, payload.target_job_id)
                refreshed = _update_existing_job_detail(
                    connection,
                    target=target,
                    jd_text=jd_text,
                    jd_fp=jd_fp,
                    normalized_url=normalized_url,
                    title=payload.title,
                    company=payload.company,
                    city=clean_city,
                    salary=clean_salary,
                )
                return {
                    "status": "updated",
                    "match_type": "jd_fingerprint",
                    "created": False,
                    "job": _job_summary(connection, refreshed),
                }
            force_created = True

        if payload.conflict_action in {"reuse", "update_detail"}:
            if payload.target_job_id is None:
                raise ManualIngestConflict("TARGET_JOB_REQUIRED")
            explicit_target = connection.execute(
                "SELECT * FROM jobs WHERE id=?",
                (payload.target_job_id,),
            ).fetchone()
            if explicit_target is None:
                raise ManualIngestConflict("TARGET_JOB_NOT_FOUND")
            if payload.conflict_action == "reuse":
                return {
                    "status": "reused",
                    "match_type": "target_job_id",
                    "created": False,
                    "job": _job_summary(connection, explicit_target),
                }
            refreshed = _update_existing_job_detail(
                connection,
                target=explicit_target,
                jd_text=jd_text,
                jd_fp=jd_fp,
                normalized_url=normalized_url,
                title=payload.title,
                company=payload.company,
                city=clean_city,
                salary=clean_salary,
            )
            return {
                "status": "updated",
                "match_type": "target_job_id",
                "created": False,
                "job": _job_summary(connection, refreshed),
            }

        # Create a brand new manual job
        final_title = payload.title or MANUAL_PLACEHOLDER_TITLE
        final_company = payload.company or MANUAL_PLACEHOLDER_COMPANY
        use_manual_sid = (
            force_created
            or not normalized_url
            or url_fallback_used
            or (platform == "boss" and not is_valid_boss_detail_url(normalized_url))
        )
        sid = (
            f"{MANUAL_JOB_ID_PREFIX}{uuid.uuid4().hex[:16]}"
            if use_manual_sid
            else stable_job_id(normalized_url)
        )
        card = {
            "stable_job_id": sid,
            "url": normalized_url or "",
            "title": final_title,
            "company": final_company,
            "city": clean_city,
            "salary": clean_salary,
            "experience": "",
            "education": "",
            "employment_type": "unknown",
        }
        payload_json, source_hash, metadata_json, metadata_hash = _build_manual_preparation(jd_text, card)
        now = now_text()
        job_id = int(
            connection.execute(
                """INSERT INTO jobs(
                  platform,stable_job_id,normalized_url,title,company,
                  availability,ingest_mode,dedup_fingerprint,created_at,updated_at,city,salary
                ) VALUES(?,?,?,?,?,'active','manual',?,?,?,?,?)""",
                (
                    platform,
                    sid,
                    normalized_url,
                    final_title,
                    final_company,
                    jd_fp,
                    now,
                    now,
                    clean_city or None,
                    clean_salary or None,
                ),
            ).lastrowid
        )
        detail_id = int(
            connection.execute(
                """INSERT INTO job_detail_versions(job_id,source_sha256,source_summary_json,qualified_text,acquired_at,created_at)
                VALUES(?,?,?,?,?,?)""",
                (job_id, source_hash, metadata_json, jd_text, now, now),
            ).lastrowid
        )
        prep_id = PreparationService._preparation_id(
            connection,
            detail_id=detail_id,
            source_hash=source_hash,
            metadata_hash=metadata_hash,
            payload_json=payload_json,
        )
        connection.execute(
            "UPDATE jobs SET current_detail_version_id=?, current_preparation_id=? WHERE id=?",
            (detail_id, prep_id, job_id),
        )
        created_row = connection.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        assert created_row is not None
        return {
            "status": "created",
            "match_type": None,
            "created": True,
            "job": _job_summary(connection, created_row),
        }
