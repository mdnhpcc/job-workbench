from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unicodedata import category

from backend.collection.repository import canonical_json, now_text, sha256_text
from backend.db import connect, transaction
from backend.preparation.extractor import extract
from backend.preparation.redaction import redact_text, validate_shared_payload
from backend.preparation.schemas import CLEANING_VERSION, PARSER_VERSION, PAYLOAD_SCHEMA_VERSION, REDACTION_VERSION, Evidence, SharedPayload


class PreparationFailure(ValueError):
    pass


METADATA_KEYS = ("stable_job_id", "url", "title", "city", "salary", "experience", "education", "employment_type")


def _readable_salary(value: str) -> str:
    return "" if any(category(char) == "Co" for char in value) else value.strip()


class PreparationService:
    def __init__(self, path: Path):
        self.path = path

    @staticmethod
    def _build(raw: str, card: dict) -> tuple[str, str, str, str]:
        parsed = extract(raw, card)
        if parsed.get("closed_notice"):
            raise PreparationFailure("JOB_CLOSED")
        if parsed["completeness"] == "insufficient":
            raise PreparationFailure("CLEANED_JD_INSUFFICIENT")
        company = str(card.get("company") or "")
        groups: dict[str, list[str]] = {}
        evidence: list[Evidence] = []
        counter = 1
        for section in ("duties", "requirements", "benefits", "unclassified"):
            groups[section] = []
            for item in parsed[section]:
                cleaned = redact_text(item, company=company, validate_retention=False)
                groups[section].append(cleaned)
                evidence.append(Evidence(id=f"e{counter}", section=section, text=cleaned))
                counter += 1
        payload = SharedPayload(
            title=redact_text(parsed["title"] or "未提供标题", company=company, validate_retention=False),
            city=parsed["city"], salary=parsed["salary"], experience=parsed["experience"], education=parsed["education"],
            completeness=parsed["completeness"], duties=groups["duties"], requirements=groups["requirements"],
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
    def _preparation_id(connection: sqlite3.Connection, *, detail_id: int, source_hash: str, metadata_hash: str, payload_json: str) -> int:
        existing = connection.execute("""SELECT id,payload_json,payload_sha256,validation_status FROM shared_jd_preparations
            WHERE detail_version_id=? AND parser_version=? AND cleaning_version=? AND redaction_version=? AND schema_version=?
            AND source_sha256=? AND metadata_sha256=?""", (detail_id, PARSER_VERSION, CLEANING_VERSION, REDACTION_VERSION,
            PAYLOAD_SCHEMA_VERSION, source_hash, metadata_hash)).fetchone()
        payload_hash = sha256_text(payload_json)
        if existing:
            if existing["validation_status"] != "valid" or existing["payload_json"] != payload_json or existing["payload_sha256"] != payload_hash:
                raise PreparationFailure("PREPARATION_CACHE_CONFLICT")
            return int(existing["id"])
        return int(connection.execute("""INSERT INTO shared_jd_preparations(detail_version_id,parser_version,cleaning_version,
            redaction_version,schema_version,source_sha256,metadata_sha256,payload_json,payload_sha256,validation_status,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,'valid',?)""", (detail_id, PARSER_VERSION, CLEANING_VERSION, REDACTION_VERSION,
            PAYLOAD_SCHEMA_VERSION, source_hash, metadata_hash, payload_json, payload_hash, now_text())).lastrowid)

    def promote(self, attempt_id: int, *, detail_salary: str = "", inject_failure_at: str = "") -> int:
        with transaction(self.path) as connection:
            row = connection.execute("""SELECT a.*,e.staged_job_id,e.card_snapshot_json,e.card_snapshot_sha256,e.queue_token,e.queue_status,
                b.task_id AS encounter_task_id,
                EXISTS(SELECT 1 FROM collection_detail_attempts prior WHERE prior.encounter_id=e.id
                    AND prior.status IN ('failed','promoted')) AS encounter_finished
                FROM collection_detail_attempts a
                JOIN collection_batch_encounters e ON e.id=a.encounter_id
                JOIN collection_batches b ON b.id=e.batch_id WHERE a.id=?""", (attempt_id,)).fetchone()
            if row is None or row["temporary_raw_text"] is None:
                raise PreparationFailure("ATTEMPT_RAW_MISSING")
            if row["task_id"] != row["encounter_task_id"]:
                raise PreparationFailure("ATTEMPT_TASK_MISMATCH")
            if row["status"] != "reserved" or row["queue_status"] != "queued" or not row["queue_token"] or row["encounter_finished"]:
                raise PreparationFailure("ATTEMPT_QUEUE_OWNERSHIP_INVALID")
            snapshot_json = str(row["card_snapshot_json"])
            if sha256_text(snapshot_json) != row["card_snapshot_sha256"]:
                raise PreparationFailure("ENCOUNTER_SNAPSHOT_DRIFT")
            raw, card = str(row["temporary_raw_text"]), json.loads(snapshot_json)
            source_hash = sha256_text(raw)
            company = str(card.get("company") or "")
            job = connection.execute("SELECT * FROM jobs WHERE platform='boss' AND stable_job_id=?", (card["stable_job_id"],)).fetchone()
            promotion_kind = "new" if job is None else "updated"
            if job is None:
                job_id = int(connection.execute("""INSERT INTO jobs(platform,stable_job_id,normalized_url,title,company,created_at,updated_at)
                    VALUES('boss',?,?,?,?,?,?)""", (card["stable_job_id"], card["url"], card["title"], company, now_text(), now_text())).lastrowid)
            else:
                job_id = int(job["id"])
            existing = connection.execute("SELECT id,source_summary_json FROM job_detail_versions WHERE job_id=? AND source_sha256=?", (job_id, source_hash)).fetchone()
            if existing:
                frozen_metadata = canonical_json(json.loads(existing["source_summary_json"]))
                source_card = {**json.loads(frozen_metadata), "company": company}
            else:
                salary = _readable_salary(detail_salary) or _readable_salary(str(card.get("salary") or ""))
                source_card = {**card, "salary": salary}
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
            prep_id = self._preparation_id(connection, detail_id=detail_id, source_hash=source_hash, metadata_hash=metadata_hash, payload_json=payload_json)
            if inject_failure_at == "after_preparation":
                raise RuntimeError("INJECTED_PROMOTION_FAILURE")
            connection.execute("UPDATE jobs SET current_detail_version_id=?,current_preparation_id=?,availability='active',title=?,company=?,updated_at=? WHERE id=?", (detail_id, prep_id, card["title"], company, now_text(), job_id))
            connection.execute("UPDATE staged_jobs SET formal_job_id=? WHERE id=?", (job_id, row["staged_job_id"]))
            connection.execute("""UPDATE collection_detail_attempts SET status='promoted',error='',temporary_raw_text=NULL,
                temporary_raw_sha256=NULL,detail_version_id=?,promotion_kind=? WHERE id=?""",
                (detail_id, promotion_kind, attempt_id))
            connection.execute("UPDATE collection_batch_encounters SET queue_status='consumed' WHERE id=?", (row["encounter_id"],))
            return prep_id

    def rebuild_current(self, job_id: int, *, inject_failure_at: str = "") -> int:
        with connect(self.path) as connection:
            row = connection.execute("""SELECT j.id AS job_id,j.stable_job_id,j.normalized_url,j.title,j.company,
                j.current_detail_version_id,j.current_preparation_id,d.source_sha256,d.source_summary_json,d.qualified_text
                FROM jobs j JOIN job_detail_versions d ON d.id=j.current_detail_version_id WHERE j.id=?""", (job_id,)).fetchone()
        if row is None:
            raise PreparationFailure("CURRENT_DETAIL_MISSING")
        raw = str(row["qualified_text"])
        if sha256_text(raw) != row["source_sha256"]:
            raise PreparationFailure("SOURCE_DETAIL_DRIFT")
        stored_metadata_json = canonical_json(json.loads(row["source_summary_json"]))
        card = {**json.loads(stored_metadata_json), "company": row["company"]}
        payload_json, source_hash, metadata_json, metadata_hash = self._build(raw, card)
        if metadata_json != stored_metadata_json:
            raise PreparationFailure("SOURCE_METADATA_DRIFT")
        expected_detail_id = int(row["current_detail_version_id"])
        with transaction(self.path) as connection:
            current = connection.execute("SELECT current_detail_version_id,current_preparation_id FROM jobs WHERE id=?", (job_id,)).fetchone()
            if current is None or int(current["current_detail_version_id"] or 0) != expected_detail_id:
                raise PreparationFailure("CURRENT_DETAIL_CHANGED")
            prep_id = self._preparation_id(connection, detail_id=expected_detail_id, source_hash=source_hash,
                metadata_hash=metadata_hash, payload_json=payload_json)
            if inject_failure_at == "after_preparation":
                raise RuntimeError("INJECTED_REBUILD_FAILURE")
            connection.execute("UPDATE jobs SET current_preparation_id=?,updated_at=? WHERE id=?", (prep_id, now_text(), job_id))
            return prep_id
