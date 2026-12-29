from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from unicodedata import category

from backend.collection.filters import normalize_city
from backend.collection.identity import normalize_job_url
from backend.collection.repository import canonical_json, now_text, sha256_text
from backend.db import connect, transaction
from backend.platforms import is_placeholder_company
from backend.preparation.extractor import extract
from backend.preparation.redaction import redact_text, validate_shared_payload
from backend.preparation.schemas import CLEANING_VERSION, PARSER_VERSION, PAYLOAD_SCHEMA_VERSION, REDACTION_VERSION, Evidence, SharedPayload


class PreparationFailure(ValueError):
    pass


METADATA_KEYS = ("stable_job_id", "url", "title", "city", "salary", "experience", "education", "employment_type")
_SYNTHETIC_ZHILIAN_ID_RE = re.compile(r"^zl[0-9a-f]{16}$")
_SYNTHETIC_ZHILIAN_URL_RE = re.compile(r"^https?://[^/]+/jobdetail/zl[0-9a-f]{16}\.htm$", re.IGNORECASE)


def _readable_salary(value: str) -> str:
    return "" if any(category(char) == "Co" for char in value) else value.strip()


class PreparationService:
    def __init__(self, path: Path):
        self.path = path

    @staticmethod
    def _build(raw: str, card: dict, *, allow_limited_manual: bool = False) -> tuple[str, str, str, str]:
        parsed = extract(raw, card)
        if parsed.get("closed_notice"):
            raise PreparationFailure("JOB_CLOSED")
        completeness = parsed["completeness"]
        if completeness == "insufficient":
            if allow_limited_manual and int(parsed.get("effective_chars") or 0) >= 20:
                completeness = "limited"
            else:
                raise PreparationFailure("CLEANED_JD_INSUFFICIENT")
        company = str(card.get("company") or "")
        redact_company = "" if is_placeholder_company(company) else company
        groups: dict[str, list[str]] = {}
        evidence: list[Evidence] = []
        counter = 1
        for section in ("duties", "requirements", "benefits", "unclassified"):
            groups[section] = []
            for item in parsed[section]:
                cleaned = redact_text(item, company=redact_company, validate_retention=False)
                groups[section].append(cleaned)
                evidence.append(Evidence(id=f"e{counter}", section=section, text=cleaned))
                counter += 1
        payload = SharedPayload(
            title=redact_text(parsed["title"] or "未提供标题", company=redact_company, validate_retention=False),
            city=parsed["city"], salary=parsed["salary"], experience=parsed["experience"], education=parsed["education"],
            completeness=completeness, duties=groups["duties"], requirements=groups["requirements"],
            benefits=groups["benefits"], unclassified=groups["unclassified"], evidence=evidence,
        ).model_dump(mode="json")
        payload_json = canonical_json(payload)
        # Check the readable content itself, without JSON keys or duplicate evidence
        # contributing to the retained-text threshold.
        retention_source = parsed["clean_text"] or raw
        validate_shared_payload(retention_source, "\n".join(item for values in groups.values() for item in values))
        validate_shared_payload(retention_source, payload_json)
        metadata_json = canonical_json({key: card.get(key, "") for key in METADATA_KEYS})
        return payload_json, sha256_text(raw), metadata_json, sha256_text(metadata_json)

    @staticmethod
    def _preparation_id(
        connection: sqlite3.Connection,
        *,
        detail_id: int,
        source_hash: str,
        metadata_hash: str,
        payload_json: str,
        fallback_payload_json: str | None = None,
        fallback_payload_jsons: tuple[str, ...] = (),
    ) -> int:
        existing = connection.execute("""SELECT id,payload_json,payload_sha256,validation_status FROM shared_jd_preparations
            WHERE detail_version_id=? AND parser_version=? AND cleaning_version=? AND redaction_version=? AND schema_version=?
            AND source_sha256=? AND metadata_sha256=?""", (detail_id, PARSER_VERSION, CLEANING_VERSION, REDACTION_VERSION,
            PAYLOAD_SCHEMA_VERSION, source_hash, metadata_hash)).fetchone()
        payload_hash = sha256_text(payload_json)
        if existing:
            existing_json = str(existing["payload_json"])
            existing_hash = str(existing["payload_sha256"])
            if existing["validation_status"] != "valid" or sha256_text(existing_json) != existing_hash:
                raise PreparationFailure("PREPARATION_CACHE_CONFLICT")
            if existing_json == payload_json and existing_hash == payload_hash:
                return int(existing["id"])
            fallbacks = [*( [fallback_payload_json] if fallback_payload_json is not None else [] ), *fallback_payload_jsons]
            for candidate in fallbacks:
                if existing_json == candidate and existing_hash == sha256_text(candidate):
                    return int(existing["id"])
            raise PreparationFailure("PREPARATION_CACHE_CONFLICT")
        return int(connection.execute("""INSERT INTO shared_jd_preparations(detail_version_id,parser_version,cleaning_version,
            redaction_version,schema_version,source_sha256,metadata_sha256,payload_json,payload_sha256,validation_status,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,'valid',?)""", (detail_id, PARSER_VERSION, CLEANING_VERSION, REDACTION_VERSION,
            PAYLOAD_SCHEMA_VERSION, source_hash, metadata_hash, payload_json, payload_hash, now_text())).lastrowid)

    def promote(
        self,
        attempt_id: int,
        *,
        detail_salary: str = "",
        detail_company: str = "",
        detail_city: str = "",
        detail_url: str = "",
        inject_failure_at: str = "",
    ) -> int:
        with transaction(self.path) as connection:
            row = connection.execute("""SELECT a.*,e.staged_job_id,e.card_snapshot_json,e.card_snapshot_sha256,e.queue_token,e.queue_status,
                b.task_id AS encounter_task_id,t.platform AS task_platform,
                EXISTS(SELECT 1 FROM collection_detail_attempts prior WHERE prior.encounter_id=e.id
                    AND prior.status IN ('failed','promoted')) AS encounter_finished
                FROM collection_detail_attempts a
                JOIN collection_batch_encounters e ON e.id=a.encounter_id
                JOIN collection_batches b ON b.id=e.batch_id
                JOIN collection_tasks t ON t.id=b.task_id WHERE a.id=?""", (attempt_id,)).fetchone()
            if row is None or row["temporary_raw_text"] is None:
                raise PreparationFailure("ATTEMPT_RAW_MISSING")
            if row["task_id"] != row["encounter_task_id"]:
                raise PreparationFailure("ATTEMPT_TASK_MISMATCH")
            if row["status"] != "reserved" or row["queue_status"] != "queued" or not row["queue_token"] or row["encounter_finished"]:
                raise PreparationFailure("ATTEMPT_QUEUE_OWNERSHIP_INVALID")
            snapshot_json = str(row["card_snapshot_json"])
            if sha256_text(snapshot_json) != row["card_snapshot_sha256"]:
                raise PreparationFailure("ENCOUNTER_SNAPSHOT_DRIFT")
            platform = str(row["task_platform"] or "boss")
            raw, card = str(row["temporary_raw_text"]), json.loads(snapshot_json)
            source_hash = sha256_text(raw)
            card_company = str(card.get("company") or "").strip()
            backfill_company = str(detail_company or "").strip()
            company = card_company or backfill_company
            card_city = normalize_city(str(card.get("city") or "")) or normalize_city(str(detail_city or ""))
            card_salary = _readable_salary(detail_salary) or _readable_salary(str(card.get("salary") or ""))
            job = connection.execute("SELECT * FROM jobs WHERE platform=? AND stable_job_id=?", (platform, card["stable_job_id"])).fetchone()
            previous_company = str(job["company"] or "").strip() if job is not None else ""
            if not company and job is not None:
                company = previous_company
            card_url = str(card.get("url") or "")
            effective_url = card_url
            raw_detail_url = str(detail_url or "").strip()
            if raw_detail_url and platform == "zhilian":
                existing_url = str(job["normalized_url"] or "") if job is not None else card_url
                is_synthetic = bool(
                    _SYNTHETIC_ZHILIAN_ID_RE.fullmatch(str(card.get("stable_job_id") or ""))
                    or _SYNTHETIC_ZHILIAN_URL_RE.fullmatch(existing_url)
                )
                if is_synthetic:
                    try:
                        candidate_url = normalize_job_url(platform, raw_detail_url)
                    except ValueError:
                        candidate_url = ""
                    if candidate_url and not _SYNTHETIC_ZHILIAN_URL_RE.fullmatch(candidate_url):
                        conflict = connection.execute(
                            "SELECT 1 FROM jobs WHERE platform=? AND normalized_url=? AND id<>? LIMIT 1",
                            (platform, candidate_url, int(job["id"]) if job is not None else -1),
                        ).fetchone()
                        if conflict is None:
                            effective_url = candidate_url
            promotion_kind = "new" if job is None else "updated"
            if job is None:
                job_id = int(connection.execute("""INSERT INTO jobs(platform,stable_job_id,normalized_url,title,company,city,salary,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?)""", (platform, card["stable_job_id"], effective_url, card["title"], company, card_city or None, card_salary or None, now_text(), now_text())).lastrowid)
                final_url = effective_url
            else:
                job_id = int(job["id"])
                final_url = effective_url if effective_url != card_url else job["normalized_url"]
            existing = connection.execute("SELECT id,source_summary_json FROM job_detail_versions WHERE job_id=? AND source_sha256=?", (job_id, source_hash)).fetchone()
            fallback_payloads: list[str] = []
            if existing:
                frozen_metadata = canonical_json(json.loads(existing["source_summary_json"]))
                frozen_card = json.loads(frozen_metadata)
                source_card = {**frozen_card, "company": company}
                fallback_companies: list[str] = []
                if job is not None and previous_company != company:
                    fallback_companies.append(previous_company)
                if company and "" not in fallback_companies:
                    fallback_companies.append("")
                for fallback_company in fallback_companies:
                    fb_payload, _, _, _ = self._build(raw, {**frozen_card, "company": fallback_company})
                    fallback_payloads.append(fb_payload)
            else:
                source_card = {**card, "company": company, "salary": card_salary, "city": card_city, "url": effective_url}
            payload_json, _, metadata_json, metadata_hash = self._build(raw, source_card)
            if existing:
                if metadata_json != frozen_metadata:
                    raise PreparationFailure("SOURCE_METADATA_DRIFT")
                detail_id = int(existing["id"])
            else:
                detail_id = int(connection.execute("""INSERT INTO job_detail_versions(job_id,source_sha256,source_summary_json,qualified_text,acquired_at,created_at)
                    VALUES(?,?,?,?,?,?)""", (job_id, source_hash, metadata_json, raw, row["acquired_at"] or now_text(), now_text())).lastrowid)
            if inject_failure_at == "after_detail":
                raise RuntimeError("INJECTED_PROMOTION_FAILURE")
            prep_id = self._preparation_id(
                connection,
                detail_id=detail_id,
                source_hash=source_hash,
                metadata_hash=metadata_hash,
                payload_json=payload_json,
                fallback_payload_jsons=tuple(fallback_payloads),
            )
            if inject_failure_at == "after_preparation":
                raise RuntimeError("INJECTED_PROMOTION_FAILURE")
            connection.execute(
                """UPDATE jobs
                SET current_detail_version_id=?,current_preparation_id=?,availability='active',
                    normalized_url=?,title=?,company=?,
                    city=COALESCE(NULLIF(trim(?),''), NULLIF(trim(city),'')),
                    salary=COALESCE(NULLIF(trim(?),''), NULLIF(trim(salary),'')),
                    updated_at=?
                WHERE id=?""",
                (detail_id, prep_id, final_url, card["title"], company, card_city, card_salary, now_text(), job_id),
            )
            connection.execute("UPDATE staged_jobs SET formal_job_id=? WHERE id=?", (job_id, row["staged_job_id"]))
            connection.execute("""UPDATE collection_detail_attempts SET status='promoted',error='',temporary_raw_text=NULL,
                temporary_raw_sha256=NULL,detail_version_id=?,promotion_kind=? WHERE id=?""",
                (detail_id, promotion_kind, attempt_id))
            connection.execute("UPDATE collection_batch_encounters SET queue_status='consumed' WHERE id=?", (row["encounter_id"],))
            return prep_id

    def rebuild_current(self, job_id: int, *, inject_failure_at: str = "") -> int:
        with connect(self.path) as connection:
            row = connection.execute("""SELECT j.id AS job_id,j.stable_job_id,j.normalized_url,j.title,j.company,j.ingest_mode,
                j.current_detail_version_id,j.current_preparation_id,d.source_sha256,d.source_summary_json,d.qualified_text
                FROM jobs j JOIN job_detail_versions d ON d.id=j.current_detail_version_id WHERE j.id=?""", (job_id,)).fetchone()
        if row is None:
            raise PreparationFailure("CURRENT_DETAIL_MISSING")
        raw = str(row["qualified_text"])
        if sha256_text(raw) != row["source_sha256"]:
            raise PreparationFailure("SOURCE_DETAIL_DRIFT")
        stored_metadata_json = canonical_json(json.loads(row["source_summary_json"]))
        stored_metadata = json.loads(stored_metadata_json)
        is_manual = str(row["ingest_mode"]) == "manual"
        card = {**stored_metadata, "company": row["company"]}
        payload_json, source_hash, metadata_json, metadata_hash = self._build(
            raw, card, allow_limited_manual=is_manual
        )
        if metadata_json != stored_metadata_json:
            raise PreparationFailure("SOURCE_METADATA_DRIFT")
        fallback_payload_json: str | None = None
        if not is_placeholder_company(row["company"]):
            fallback_payload_json, _, _, _ = self._build(
                raw, {**stored_metadata, "company": ""}, allow_limited_manual=is_manual
            )
        expected_detail_id = int(row["current_detail_version_id"])
        with transaction(self.path) as connection:
            current = connection.execute("SELECT current_detail_version_id,current_preparation_id FROM jobs WHERE id=?", (job_id,)).fetchone()
            if current is None or int(current["current_detail_version_id"] or 0) != expected_detail_id:
                raise PreparationFailure("CURRENT_DETAIL_CHANGED")
            prep_id = self._preparation_id(
                connection,
                detail_id=expected_detail_id,
                source_hash=source_hash,
                metadata_hash=metadata_hash,
                payload_json=payload_json,
                fallback_payload_json=fallback_payload_json,
            )
            if inject_failure_at == "after_preparation":
                raise RuntimeError("INJECTED_REBUILD_FAILURE")
            connection.execute("UPDATE jobs SET current_preparation_id=?,updated_at=? WHERE id=?", (prep_id, now_text(), job_id))
            return prep_id
