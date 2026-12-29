from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from backend.collection.filters import normalize_city, salary_matches_range
from backend.collection.repository import canonical_json, now_text, sha256_text
from backend.db import connect, transaction
from backend.platforms import (
    compute_job_capabilities,
    is_offline_fixture_job,
    is_placeholder_company,
    is_placeholder_title,
)
from backend.preparation.repository import load_valid_preparation
from backend.profiles.schemas import CandidateFacts, JobPreferences, payload_hash
from backend.reviews.input_builder import build_review_input
from backend.reviews.policy import DEFAULT_POLICY, policy_conflict_warnings, project_review
from backend.reviews.prompts import (
    INPUT_SCHEMA_VERSION,
    OUTPUT_SCHEMA_VERSION,
    REVIEWER_CONTRACT_VERSION,
    SYSTEM_PROMPT_SHA256,
    VALIDATION_VERSION,
    prompt_sha256_for_input,
)
from backend.settings.workspace_prefs import matching_blacklisted_company


class ActiveReviewBatch(RuntimeError):
    pass


class NoExecutableReviewItems(RuntimeError):
    pass


class ReviewVersionConflict(RuntimeError):
    pass


class ReviewIntegrityError(RuntimeError):
    pass


def _decode_json_row(row: sqlite3.Row, key: str, expected_hash_key: str | None = None) -> dict[str, Any]:
    raw = str(row[key])
    if expected_hash_key and sha256_text(raw) != row[expected_hash_key]:
        raise ReviewIntegrityError("STORED_PAYLOAD_HASH_MISMATCH")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ReviewIntegrityError("STORED_PAYLOAD_INVALID")
    return value


def _review_from_row(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    if row["status"] == "early_exit":
        return {
            "schema_version": OUTPUT_SCHEMA_VERSION,
            "decision_type": "early_exit",
            "early_exit_type": str(row["early_exit_type"] or ""),
            "early_exit_reason": str(row["early_exit_reason"] or ""),
            "base_score": None,
        }
    raw_hard_gaps = (
        row["jd_hard_gaps_json"]
        if (isinstance(row, sqlite3.Row) and "jd_hard_gaps_json" in row.keys())
        or (isinstance(row, dict) and "jd_hard_gaps_json" in row)
        else None
    )
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "decision_type": "full",
        "role_summary": str(row["role_summary"] or ""),
        "scores": {
            "core_responsibility_match": int(row["core_responsibility_match"]),
            "transferable_capability": int(row["transferable_capability"]),
            "hard_requirements_match": int(row["hard_requirements_match"]),
            "tools_industry_match": int(row["tools_industry_match"]),
        },
        "base_score": int(row["base_score"]),
        "primary_reason": str(row["primary_reason"]),
        "jd_hard_gaps": json.loads(str(raw_hard_gaps)) if raw_hard_gaps else [],
        "bottom_line_checks": json.loads(str(row["bottom_line_checks_json"] or "[]")),
        "bonus_checks": json.loads(str(row["bonus_checks_json"] or "[]")),
        "benefits": json.loads(str(row["benefits_json"])),
    }


class ReviewRepository:
    def __init__(
        self,
        path: Path,
        *,
        blacklist_provider: Callable[[], list[str]] | None = None,
        notes_provider: Callable[[], dict[int, dict[str, Any]]] | None = None,
    ):
        self.path = path
        self.blacklist_provider = blacklist_provider
        self.notes_provider = notes_provider

    def interrupt_orphaned_batches(self) -> int:
        with transaction(self.path) as connection:
            now = now_text()
            connection.execute(
                "UPDATE review_items SET status='failed',error_code='PROCESS_RESTARTED',finished_at=? WHERE status='running'",
                (now,),
            )
            return connection.execute(
                "UPDATE review_batches SET status='interrupted',stop_reason='process_restarted',finished_at=? WHERE status='running'",
                (now,),
            ).rowcount

    def current_policy(self, connection: sqlite3.Connection | None = None) -> dict[str, Any]:
        owns = connection is None
        connection = connection or connect(self.path)
        try:
            row = connection.execute("SELECT * FROM scoring_policy_versions ORDER BY seq DESC LIMIT 1").fetchone()
            if row is None:
                raise ReviewIntegrityError("SCORING_POLICY_MISSING")
            payload = _decode_json_row(row, "payload_json", "payload_sha256")
            required = set(DEFAULT_POLICY)
            if set(payload) != required or payload.get("aggregation_version") != DEFAULT_POLICY["aggregation_version"]:
                raise ReviewIntegrityError("SCORING_POLICY_INVALID")
            return {"id": row["id"], "created_at": row["created_at"], **payload}
        finally:
            if owns:
                connection.close()

    def save_policy(self, expected_policy_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        value = {**payload, "aggregation_version": DEFAULT_POLICY["aggregation_version"]}
        raw = canonical_json(value)
        policy_id = f"policy-{uuid.uuid4().hex}"
        with transaction(self.path) as connection:
            current = connection.execute("SELECT id FROM scoring_policy_versions ORDER BY seq DESC LIMIT 1").fetchone()
            if current is None or str(current["id"]) != expected_policy_id:
                raise ReviewVersionConflict("POLICY_VERSION_CONFLICT")
            connection.execute(
                "INSERT INTO scoring_policy_versions(id,schema_version,payload_json,payload_sha256,created_at) VALUES(?,'scoring-policy-v2',?,?,?)",
                (policy_id, raw, sha256_text(raw), now_text()),
            )
        return self.policy_state()

    def policy_state(self) -> dict[str, Any]:
        policy = self.current_policy()
        with connect(self.path) as connection:
            row = connection.execute("SELECT payload_json FROM job_preference_versions ORDER BY seq DESC LIMIT 1").fetchone()
        pref_data = json.loads(row["payload_json"]) if row else {}
        hard_limits = list(pref_data.get("hard_limits", []))
        bonus_preferences = list(pref_data.get("priorities", []))
        return {"policy": policy, "warnings": policy_conflict_warnings(policy, hard_limits, bonus_preferences)}

    def _current_salary_bounds(self, connection: sqlite3.Connection) -> tuple[int | None, int | None]:
        row = connection.execute("SELECT payload_json FROM job_preference_versions ORDER BY seq DESC LIMIT 1").fetchone()
        if row is None:
            return None, None
        pref = JobPreferences.model_validate_json(row["payload_json"])
        return pref.salary_min_k, pref.salary_max_k

    def candidate_jobs(self, *, search: str = "", limit: int = 50, unscreened_only: bool = True, filter_by_salary: bool = False) -> list[dict[str, Any]]:
        query = """SELECT j.id,j.stable_job_id,j.title,j.company,j.city AS job_city,j.salary AS job_salary,j.availability,j.updated_at,
            d.id AS detail_version_id,p.id AS preparation_id,p.payload_json,
            EXISTS(SELECT 1 FROM review_items r WHERE r.job_id=j.id AND r.status IN ('success','early_exit')) AS screened
            FROM jobs j JOIN job_detail_versions d ON d.id=j.current_detail_version_id
            JOIN shared_jd_preparations p ON p.id=j.current_preparation_id AND p.detail_version_id=d.id
            WHERE j.availability='active' AND p.validation_status='valid'"""
        params: list[Any] = []
        if search.strip():
            stripped = search.strip()
            numeric = stripped.lstrip("#")
            token = f"%{stripped}%"
            if numeric.isdigit():
                query += " AND (j.id = ? OR j.stable_job_id LIKE ? OR j.title LIKE ? OR j.company LIKE ?)"
                params.extend([int(numeric), token, token, token])
            else:
                query += " AND (j.stable_job_id LIKE ? OR j.title LIKE ? OR j.company LIKE ?)"
                params.extend([token, token, token])
        if unscreened_only:
            query += " AND NOT EXISTS(SELECT 1 FROM review_items r WHERE r.job_id=j.id AND r.status IN ('success','early_exit'))"
        query += " ORDER BY j.updated_at DESC,j.id DESC"
        blacklisted = self.blacklist_provider() if self.blacklist_provider else []
        with connect(self.path) as connection:
            min_k, max_k = self._current_salary_bounds(connection) if filter_by_salary else (None, None)
            apply_salary_filter = filter_by_salary and (min_k is not None or max_k is not None)
            if not apply_salary_filter and not blacklisted:
                query += " LIMIT ?"
                params.append(limit)
            rows = connection.execute(query, params).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            if blacklisted and matching_blacklisted_company(str(row["company"] or ""), blacklisted):
                continue
            payload = json.loads(row["payload_json"])
            salary = str(payload.get("salary") or row["job_salary"] or "")
            if apply_salary_filter and not salary_matches_range(salary, min_k=min_k, max_k=max_k):
                continue
            results.append(
                {
                    "job_id": int(row["id"]), "job_ref": row["stable_job_id"], "title": row["title"],
                    "company": row["company"], "city": str(payload.get("city") or row["job_city"] or ""), "salary": salary,
                    "updated_at": row["updated_at"], "screened": bool(row["screened"]),
                }
            )
            if len(results) >= limit:
                break
        return results

    def _profile_versions(self, connection: sqlite3.Connection) -> tuple[sqlite3.Row, dict[str, Any], sqlite3.Row, dict[str, Any]]:
        fact = connection.execute("SELECT * FROM candidate_fact_versions ORDER BY seq DESC LIMIT 1").fetchone()
        preference = connection.execute("SELECT * FROM job_preference_versions ORDER BY seq DESC LIMIT 1").fetchone()
        if fact is None or preference is None:
            raise NoExecutableReviewItems("PROFILE_AND_PREFERENCES_REQUIRED")
        facts = CandidateFacts.model_validate_json(fact["payload_json"]).model_dump(mode="json")
        preferences = JobPreferences.model_validate_json(preference["payload_json"]).model_dump(mode="json")
        if payload_hash(facts) != fact["payload_sha256"] or payload_hash(preferences) != preference["payload_sha256"]:
            raise ReviewIntegrityError("PROFILE_VERSION_HASH_MISMATCH")
        return fact, facts, preference, preferences

    def create_batch(
        self,
        *,
        mode: str,
        job_ids: list[int],
        quantity: int | None,
        search: str,
        filter_by_salary: bool = False,
        reasoning_effort: str = "high",
        auto_generate_greetings: bool = True,
    ) -> dict[str, Any]:
        if mode not in {"fake", "production"}:
            raise ValueError("REAL_MODEL_NOT_AUTHORIZED")
        if reasoning_effort not in {"low", "high"}:
            raise ValueError("INVALID_REASONING_EFFORT")
        if bool(job_ids) == bool(quantity):
            raise ValueError("EXACTLY_ONE_SELECTION_MODE_REQUIRED")
        if len(job_ids) != len(set(job_ids)) or len(job_ids) > 50:
            raise ValueError("INVALID_JOB_SELECTION")
        with connect(self.path) as read:
            fact, facts, preference, preferences = self._profile_versions(read)
            policy = self.current_policy(read)
            if quantity:
                selected = self.candidate_jobs(search=search, limit=quantity, unscreened_only=True, filter_by_salary=filter_by_salary)
                chosen_ids = [int(item["job_id"]) for item in selected]
            else:
                chosen_ids = job_ids
            if not chosen_ids:
                raise NoExecutableReviewItems("NO_EXECUTABLE_REVIEW_ITEMS")
            placeholders = ",".join("?" for _ in chosen_ids)
            rows = read.execute(
                f"""SELECT j.*,d.id AS detail_version_id,d.source_sha256,d.source_summary_json,d.qualified_text,
                p.id AS preparation_id,p.metadata_sha256 FROM jobs j
                JOIN job_detail_versions d ON d.id=j.current_detail_version_id
                JOIN shared_jd_preparations p ON p.id=j.current_preparation_id AND p.detail_version_id=d.id
                WHERE j.id IN ({placeholders}) AND j.availability='active'""",
                chosen_ids,
            ).fetchall()
            by_id = {int(row["id"]): row for row in rows}
            if set(by_id) != set(chosen_ids):
                raise NoExecutableReviewItems("JOB_NOT_CURRENTLY_REVIEWABLE")
            frozen: list[tuple[sqlite3.Row, dict[str, Any], str, str]] = []
            selection: list[dict[str, Any]] = []
            for job_id in chosen_ids:
                row = by_id[job_id]
                if mode == "fake":
                    sid = str(row["stable_job_id"])
                    comp = str(row["company"])
                    jd_raw = str(row["qualified_text"] or "")
                    if not is_offline_fixture_job(
                        job_ref=sid,
                        company=comp,
                        jd_text=jd_raw,
                        ingest_mode=str(row["ingest_mode"] or ""),
                    ):
                        raise ValueError("FAKE_REVIEW_FIXTURE_REQUIRED")
                metadata_raw = canonical_json(json.loads(row["source_summary_json"]))
                preparation = load_valid_preparation(
                    self.path,
                    int(row["preparation_id"]),
                    expected_source_sha256=str(row["source_sha256"]),
                    expected_metadata_sha256=sha256_text(metadata_raw),
                )
                metadata = json.loads(metadata_raw)
                review_input = build_review_input(
                    job={**dict(row), "employment_type": metadata.get("employment_type", "unknown")},
                    preparation=preparation,
                    fact_version_id=str(fact["id"]),
                    facts=facts,
                    preference_version_id=str(preference["id"]),
                    preferences=preferences,
                )
                input_json = canonical_json(review_input)
                item_prompt_hash = prompt_sha256_for_input(review_input)
                frozen.append((row, review_input, input_json, item_prompt_hash))
                selection.append({"job_id": job_id, "job_ref": row["stable_job_id"], "title": row["title"], "company": row["company"]})
        batch_id = f"review-{uuid.uuid4().hex}"
        selection_json = canonical_json(selection)
        concurrency_limit = min(len(frozen), 5)
        try:
            with transaction(self.path) as connection:
                connection.execute(
                    """INSERT INTO review_batches(id,mode,selection_snapshot_json,selection_snapshot_sha256,
                    concurrency_limit,status,reasoning_effort,auto_generate_greetings,created_at) VALUES(?,?,?,?,?,'pending',?,?,?)""",
                    (
                        batch_id,
                        mode,
                        selection_json,
                        sha256_text(selection_json),
                        concurrency_limit,
                        reasoning_effort,
                        1 if auto_generate_greetings else 0,
                        now_text(),
                    ),
                )
                for row, _, input_json, item_prompt_hash in frozen:
                    connection.execute(
                        """INSERT INTO review_items(batch_id,job_id,preparation_id,detail_version_id,fact_version_id,
                        preference_version_id,starting_policy_id,reviewer_contract_version,input_schema_version,
                        output_schema_version,prompt_sha256,validation_version,input_payload_json,input_sha256,status,created_at)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'pending',?)""",
                        (
                            batch_id, row["id"], row["preparation_id"], row["detail_version_id"], fact["id"],
                            preference["id"], policy["id"], REVIEWER_CONTRACT_VERSION, INPUT_SCHEMA_VERSION,
                            OUTPUT_SCHEMA_VERSION, item_prompt_hash, VALIDATION_VERSION, input_json,
                            sha256_text(input_json), now_text(),
                        ),
                    )
        except sqlite3.IntegrityError as exc:
            if "idx_review_batches_one_active" in str(exc) or "UNIQUE constraint failed: index" in str(exc):
                raise ActiveReviewBatch("ACTIVE_REVIEW_BATCH_EXISTS") from exc
            raise
        return self.batch(batch_id)

    def batch(self, batch_id: str) -> dict[str, Any]:
        with connect(self.path) as connection:
            row = connection.execute("SELECT rowid AS batch_seq,* FROM review_batches WHERE id=?", (batch_id,)).fetchone()
            if row is None:
                raise KeyError("REVIEW_BATCH_NOT_FOUND")
            counts = {
                status: int(connection.execute("SELECT count(*) FROM review_items WHERE batch_id=? AND status=?", (batch_id, status)).fetchone()[0])
                for status in ("pending", "running", "success", "early_exit", "failed")
            }
            items = connection.execute(
                """SELECT r.id,r.job_id,r.status,r.error_code,r.invocation_count,r.correction_count,r.base_score,
                r.role_summary,r.early_exit_type,r.early_exit_reason,r.primary_reason,r.finished_at,
                j.stable_job_id,j.title,j.company FROM review_items r
                JOIN jobs j ON j.id=r.job_id WHERE r.batch_id=? ORDER BY r.id""",
                (batch_id,),
            ).fetchall()
        result = dict(row)
        result["batch_seq"] = int(row["batch_seq"])
        result["selection"] = json.loads(result.pop("selection_snapshot_json"))
        result.pop("selection_snapshot_sha256", None)
        result["auto_generate_greetings"] = bool(result.get("auto_generate_greetings", 1))
        raw_greeting_summary = result.pop("auto_greeting_summary_json", "")
        result["auto_greeting_summary"] = json.loads(str(raw_greeting_summary)) if raw_greeting_summary else None
        result["counts"] = counts
        result["items"] = [dict(item) for item in items]
        return result

    def eligible_job_ids_for_batch(self, batch_id: str) -> list[int]:
        """Return job IDs from batch whose screening status='success' and projection['eligible'] is True."""
        with connect(self.path) as connection:
            policy = self.current_policy(connection)
            rows = connection.execute(
                "SELECT * FROM review_items WHERE batch_id=? AND status='success' ORDER BY id",
                (batch_id,),
            ).fetchall()
            eligible_ids: list[int] = []
            for row in rows:
                row_policy = policy
                if row["completion_policy_id"] and row["completion_policy_id"] != policy["id"]:
                    policy_row = connection.execute(
                        "SELECT * FROM scoring_policy_versions WHERE id=?",
                        (row["completion_policy_id"],),
                    ).fetchone()
                    if policy_row is not None:
                        row_policy = {"id": policy_row["id"], **_decode_json_row(policy_row, "payload_json", "payload_sha256")}
                projection = project_review(_review_from_row(row), row_policy)
                if projection.get("eligible") is True:
                    eligible_ids.append(int(row["job_id"]))
            return eligible_ids

    def update_auto_greeting_summary(self, batch_id: str, summary: dict[str, Any]) -> None:
        raw = canonical_json(summary)
        with transaction(self.path) as connection:
            connection.execute(
                "UPDATE review_batches SET auto_greeting_summary_json=? WHERE id=?",
                (raw, batch_id),
            )

    def current_batch(self) -> dict[str, Any] | None:
        with connect(self.path) as connection:
            row = connection.execute("SELECT id FROM review_batches ORDER BY created_at DESC LIMIT 1").fetchone()
        return self.batch(str(row["id"])) if row else None

    def claim_batch(self, batch_id: str) -> list[int]:
        with transaction(self.path) as connection:
            changed = connection.execute(
                "UPDATE review_batches SET status='running',started_at=?,stop_reason='' WHERE id=? AND status='pending'",
                (now_text(), batch_id),
            ).rowcount
            if changed != 1:
                raise ValueError("REVIEW_BATCH_NOT_RUNNABLE")
            return [int(row[0]) for row in connection.execute("SELECT id FROM review_items WHERE batch_id=? AND status='pending' ORDER BY id", (batch_id,))]

    def claim_item(self, item_id: int) -> dict[str, Any]:
        with transaction(self.path) as connection:
            changed = connection.execute(
                "UPDATE review_items SET status='running',started_at=? WHERE id=? AND status='pending'",
                (now_text(), item_id),
            ).rowcount
            if changed != 1:
                raise ValueError("REVIEW_ITEM_NOT_RUNNABLE")
            row = connection.execute(
                "SELECT r.*, j.ingest_mode FROM review_items r JOIN jobs j ON j.id=r.job_id WHERE r.id=?",
                (item_id,),
            ).fetchone()
        return dict(row)

    def validate_frozen_input(self, item: dict[str, Any]) -> dict[str, Any]:
        if item["reviewer_contract_version"] != REVIEWER_CONTRACT_VERSION:
            raise ReviewIntegrityError("REVIEW_CONTRACT_VERSION_DRIFT")
        if item["input_schema_version"] != INPUT_SCHEMA_VERSION or item["output_schema_version"] != OUTPUT_SCHEMA_VERSION:
            raise ReviewIntegrityError("REVIEW_SCHEMA_VERSION_DRIFT")
        if item["validation_version"] != VALIDATION_VERSION:
            raise ReviewIntegrityError("REVIEW_VALIDATION_VERSION_DRIFT")
        raw = str(item["input_payload_json"])
        if sha256_text(raw) != item["input_sha256"]:
            raise ReviewIntegrityError("REVIEW_INPUT_HASH_DRIFT")
        value = json.loads(raw)
        if item["prompt_sha256"] != prompt_sha256_for_input(value):
            raise ReviewIntegrityError("REVIEW_PROMPT_VERSION_DRIFT")
        if value.get("schema_version") != INPUT_SCHEMA_VERSION or value.get("candidate_facts_version") != item["fact_version_id"] or value.get("preferences_version") != item["preference_version_id"]:
            raise ReviewIntegrityError("REVIEW_INPUT_VERSION_DRIFT")
        with connect(self.path) as connection:
            fact = connection.execute("SELECT payload_json,payload_sha256 FROM candidate_fact_versions WHERE id=?", (item["fact_version_id"],)).fetchone()
            preference = connection.execute("SELECT payload_json,payload_sha256 FROM job_preference_versions WHERE id=?", (item["preference_version_id"],)).fetchone()
            detail = connection.execute("SELECT source_sha256,source_summary_json FROM job_detail_versions WHERE id=?", (item["detail_version_id"],)).fetchone()
            prep = connection.execute("SELECT detail_version_id FROM shared_jd_preparations WHERE id=?", (item["preparation_id"],)).fetchone()
        if fact is None or preference is None or detail is None or prep is None or int(prep["detail_version_id"]) != int(item["detail_version_id"]):
            raise ReviewIntegrityError("FROZEN_VERSION_MISSING")
        if payload_hash(json.loads(fact["payload_json"])) != fact["payload_sha256"] or payload_hash(json.loads(preference["payload_json"])) != preference["payload_sha256"]:
            raise ReviewIntegrityError("FROZEN_PROFILE_HASH_DRIFT")
        metadata_raw = canonical_json(json.loads(detail["source_summary_json"]))
        load_valid_preparation(self.path, int(item["preparation_id"]), expected_source_sha256=str(detail["source_sha256"]), expected_metadata_sha256=sha256_text(metadata_raw))
        return value

    def complete_success(self, item_id: int, result: dict[str, Any], *, invocation_count: int, correction_count: int, output_sha256: str) -> None:
        scores = result["scores"]
        now = now_text()
        with transaction(self.path) as connection:
            policy = self.current_policy(connection)
            changed = connection.execute(
                """UPDATE review_items SET status='success',error_code='',invocation_count=?,correction_count=?,
                core_responsibility_match=?,transferable_capability=?,hard_requirements_match=?,tools_industry_match=?,
                practical_conditions_match=NULL,role_summary=?,early_exit_type=NULL,early_exit_reason=NULL,
                base_score=?,primary_reason=?,bottom_line_checks_json=?,bonus_checks_json=?,benefits_json=?,
                jd_hard_gaps_json=?,output_sha256=?,completion_policy_id=?,finished_at=? WHERE id=? AND status='running'""",
                (
                    invocation_count, correction_count, scores["core_responsibility_match"], scores["transferable_capability"],
                    scores["hard_requirements_match"], scores["tools_industry_match"],
                    result["role_summary"], result["base_score"], result["primary_reason"],
                    canonical_json(result["bottom_line_checks"]), canonical_json(result.get("bonus_checks", [])),
                    canonical_json(result["benefits"]), canonical_json(result.get("jd_hard_gaps") or []),
                    output_sha256, policy["id"], now, item_id,
                ),
            ).rowcount
            if changed != 1:
                raise ReviewIntegrityError("REVIEW_ITEM_COMPLETION_RACE")
            job_row = connection.execute(
                """SELECT j.id, j.ingest_mode, j.title, j.company, j.city, j.salary
                FROM jobs j JOIN review_items r ON r.job_id = j.id
                WHERE r.id = ?""",
                (item_id,),
            ).fetchone()
            if job_row is not None and str(job_row["ingest_mode"]) == "manual":
                extracted_company = str(result.get("extracted_company") or "").strip()
                extracted_title = str(result.get("extracted_title") or "").strip()
                extracted_city = normalize_city(str(result.get("extracted_city") or ""))
                extracted_salary = str(result.get("extracted_salary") or "").strip()

                new_company = (
                    extracted_company
                    if (is_placeholder_company(job_row["company"]) and extracted_company and not is_placeholder_company(extracted_company))
                    else str(job_row["company"])
                )
                new_title = (
                    extracted_title
                    if (is_placeholder_title(job_row["title"]) and extracted_title and not is_placeholder_title(extracted_title))
                    else str(job_row["title"])
                )
                current_city = str(job_row["city"] or "").strip()
                current_salary = str(job_row["salary"] or "").strip()
                new_city = extracted_city if (not current_city and extracted_city) else (job_row["city"] or None)
                new_salary = extracted_salary if (not current_salary and extracted_salary) else (job_row["salary"] or None)

                if (
                    new_company != str(job_row["company"])
                    or new_title != str(job_row["title"])
                    or new_city != (job_row["city"] or None)
                    or new_salary != (job_row["salary"] or None)
                ):
                    connection.execute(
                        "UPDATE jobs SET title=?, company=?, city=?, salary=?, updated_at=? WHERE id=?",
                        (new_title, new_company, new_city, new_salary, now, int(job_row["id"])),
                    )

    def complete_early_exit(self, item_id: int, result: dict[str, Any], *, invocation_count: int, correction_count: int, output_sha256: str) -> None:
        with transaction(self.path) as connection:
            policy = self.current_policy(connection)
            changed = connection.execute(
                """UPDATE review_items SET status='early_exit',error_code='',invocation_count=?,correction_count=?,
                core_responsibility_match=NULL,transferable_capability=NULL,hard_requirements_match=NULL,
                tools_industry_match=NULL,practical_conditions_match=NULL,role_summary=NULL,
                early_exit_type=?,early_exit_reason=?,base_score=NULL,primary_reason=NULL,
                bottom_line_checks_json=NULL,bonus_checks_json=NULL,benefits_json=NULL,jd_hard_gaps_json=NULL,
                output_sha256=?,completion_policy_id=?,finished_at=? WHERE id=? AND status='running'""",
                (
                    invocation_count,
                    correction_count,
                    result["early_exit_type"],
                    result["early_exit_reason"],
                    output_sha256,
                    policy["id"],
                    now_text(),
                    item_id,
                ),
            ).rowcount
            if changed != 1:
                raise ReviewIntegrityError("REVIEW_ITEM_COMPLETION_RACE")

    def complete_failure(self, item_id: int, code: str, *, invocation_count: int, correction_count: int) -> None:
        with transaction(self.path) as connection:
            connection.execute(
                """UPDATE review_items SET status='failed',error_code=?,invocation_count=?,correction_count=?,finished_at=?
                WHERE id=? AND status IN ('pending','running')""",
                (code, invocation_count, correction_count, now_text(), item_id),
            )

    def stop_pending(self, batch_id: str, reason: str) -> None:
        with transaction(self.path) as connection:
            connection.execute(
                "UPDATE review_items SET status='failed',error_code='BATCH_STOPPED',finished_at=? WHERE batch_id=? AND status='pending'",
                (now_text(), batch_id),
            )
            connection.execute("UPDATE review_batches SET stop_reason=? WHERE id=?", (reason, batch_id))

    def finish_batch(self, batch_id: str, stop_reason: str = "") -> None:
        with transaction(self.path) as connection:
            nonterminal = int(connection.execute("SELECT count(*) FROM review_items WHERE batch_id=? AND status IN ('pending','running')", (batch_id,)).fetchone()[0])
            if nonterminal:
                raise ReviewIntegrityError("REVIEW_BATCH_HAS_ACTIVE_ITEMS")
            status = "failed" if stop_reason else "completed"
            connection.execute(
                "UPDATE review_batches SET status=?,stop_reason=?,finished_at=? WHERE id=? AND status='running'",
                (status, stop_reason, now_text(), batch_id),
            )

    def item_detail(self, item_id: int) -> dict[str, Any]:
        with connect(self.path) as connection:
            row = connection.execute(
                """SELECT r.*,j.stable_job_id,j.title,j.company FROM review_items r
                JOIN jobs j ON j.id=r.job_id WHERE r.id=?""",
                (item_id,),
            ).fetchone()
            if row is None:
                raise KeyError("REVIEW_ITEM_NOT_FOUND")
            result = dict(row)
            result["frozen_input"] = _decode_json_row(row, "input_payload_json", "input_sha256")
            result.pop("input_payload_json")
            if row["status"] in {"success", "early_exit"}:
                review = _review_from_row(row)
                policy_row = connection.execute("SELECT * FROM scoring_policy_versions WHERE id=?", (row["completion_policy_id"],)).fetchone()
                policy = {"id": policy_row["id"], **_decode_json_row(policy_row, "payload_json", "payload_sha256")}
                result["review"] = review
                result["historical_projection"] = project_review(review, policy)
                result["completion_policy"] = policy
        return result

    def review_records(self, *, page: int, page_size: int) -> dict[str, Any]:
        offset = (page - 1) * page_size
        with connect(self.path) as connection:
            total = int(connection.execute("SELECT count(*) FROM review_items").fetchone()[0])
            rows = connection.execute(
                """SELECT r.id,r.batch_id,b.rowid AS batch_seq,r.job_id,r.status,r.error_code,r.base_score,
                r.role_summary,r.early_exit_type,r.early_exit_reason,
                COALESCE(NULLIF(r.primary_reason,''), r.early_exit_reason) AS primary_reason,
                r.finished_at,j.stable_job_id,j.title,j.company FROM review_items r
                JOIN jobs j ON j.id=r.job_id LEFT JOIN review_batches b ON b.id=r.batch_id
                ORDER BY r.created_at DESC,r.id DESC LIMIT ? OFFSET ?""",
                (page_size, offset),
            ).fetchall()
        return {"items": [dict(row) for row in rows], "page": page, "page_size": page_size, "total": total}

    def board(
        self,
        *,
        search: str,
        sort: str,
        page: int,
        page_size: int,
        status: str = "pending_contact",
        platform: str = "",
    ) -> dict[str, Any]:
        current_policy = self.current_policy()
        target_item_status = "early_exit" if status == "early_exit" else "success"
        with connect(self.path) as connection:
            fact = connection.execute("SELECT id FROM candidate_fact_versions ORDER BY seq DESC LIMIT 1").fetchone()
            preference = connection.execute("SELECT id FROM job_preference_versions ORDER BY seq DESC LIMIT 1").fetchone()
            rows = connection.execute(
                """SELECT r.*,j.platform,j.ingest_mode,j.stable_job_id,j.title,j.company,j.city AS job_city,j.salary AS job_salary,j.availability,j.normalized_url,j.current_detail_version_id,j.current_preparation_id,
                p.payload_json AS prep_payload_json,
                (SELECT rf.error_code FROM review_items rf WHERE rf.job_id=r.job_id AND rf.status='failed' AND rf.finished_at>r.finished_at ORDER BY rf.finished_at DESC,rf.id DESC LIMIT 1) AS latest_failure
                FROM review_items r JOIN jobs j ON j.id=r.job_id
                LEFT JOIN shared_jd_preparations p ON p.id=j.current_preparation_id
                WHERE r.status=?
                AND r.id=(SELECT rs.id FROM review_items rs WHERE rs.job_id=r.job_id AND rs.status IN ('success','early_exit') ORDER BY rs.finished_at DESC,rs.id DESC LIMIT 1)""",
                (target_item_status,),
            ).fetchall()
            row_job_ids = [int(row["job_id"]) for row in rows]
            latest_greetings: dict[int, dict[str, str]] = {}
            latest_resume_ids: dict[int, str] = {}
            if row_job_ids:
                placeholders = ",".join("?" for _ in row_job_ids)
                for g_row in connection.execute(
                    f"""SELECT m.job_id, g.id, g.text, g.review_status
                    FROM greeting_versions g
                    JOIN material_requests m ON m.id = g.request_id
                    WHERE m.job_id IN ({placeholders})
                    ORDER BY g.seq DESC""",
                    row_job_ids,
                ).fetchall():
                    jid = int(g_row["job_id"])
                    if jid not in latest_greetings:
                        latest_greetings[jid] = {
                            "id": str(g_row["id"]),
                            "text": str(g_row["text"]),
                            "review_status": str(g_row["review_status"]),
                        }
                for rv_row in connection.execute(
                    f"""SELECT m.job_id, rv.id
                    FROM resume_versions rv
                    JOIN material_requests m ON m.id = rv.request_id
                    WHERE m.job_id IN ({placeholders})
                    ORDER BY rv.seq DESC""",
                    row_job_ids,
                ).fetchall():
                    jid = int(rv_row["job_id"])
                    if jid not in latest_resume_ids:
                        latest_resume_ids[jid] = str(rv_row["id"])
        blacklisted = self.blacklist_provider() if self.blacklist_provider else []
        notes_map = self.notes_provider() if self.notes_provider else {}
        values: list[dict[str, Any]] = []
        token = search.strip().lower()
        numeric_token = token.lstrip("#")
        normalized_platform = platform.strip().lower()
        from backend.sending.repository import SendRepository
        sending = SendRepository(self.path)
        followups = sending.status_for_jobs([int(row["job_id"]) for row in rows])
        send_types = sending.successful_send_types([int(row["job_id"]) for row in rows])
        for row in rows:
            if blacklisted and matching_blacklisted_company(str(row["company"] or ""), blacklisted):
                continue
            if normalized_platform and normalized_platform != "all":
                if str(row["platform"] or "").strip().lower() != normalized_platform:
                    continue
            if token:
                matches_id = numeric_token.isdigit() and int(numeric_token) == int(row["job_id"])
                matches_text = token in f"{row['stable_job_id']} {row['title']} {row['company']}".lower()
                if not matches_id and not matches_text:
                    continue
            review = _review_from_row(row)
            try:
                frozen_input = json.loads(str(row["input_payload_json"] or "{}"))
            except (ValueError, TypeError):
                frozen_input = {}
            prep_payload: dict[str, Any] = {}
            if row["prep_payload_json"]:
                try:
                    parsed_prep = json.loads(str(row["prep_payload_json"]))
                    if isinstance(parsed_prep, dict):
                        prep_payload = parsed_prep
                except (ValueError, TypeError):
                    prep_payload = {}
            job_meta = frozen_input.get("job_meta", {}) if isinstance(frozen_input, dict) else {}
            job_data = frozen_input.get("job", {}) if isinstance(frozen_input, dict) else {}

            def _clean_meta(value: object) -> str:
                text = str(value or "").strip()
                return "" if text.lower() == "unknown" else text

            city = (
                _clean_meta(prep_payload.get("city"))
                or _clean_meta(row["job_city"])
                or _clean_meta(job_meta.get("city") if isinstance(job_meta, dict) else "")
                or _clean_meta(job_data.get("city") if isinstance(job_data, dict) else "")
            )
            salary = (
                _clean_meta(prep_payload.get("salary"))
                or _clean_meta(row["job_salary"])
                or _clean_meta(job_meta.get("salary") if isinstance(job_meta, dict) else "")
                or _clean_meta(job_data.get("salary") if isinstance(job_data, dict) else "")
            )
            prefs_data = frozen_input.get("preferences", {}) if isinstance(frozen_input, dict) else {}
            if review["decision_type"] == "full":
                bottom_rules = {
                    str(item["id"]): str(item["rule"])
                    for item in prefs_data.get("bottom_lines", [])
                    if isinstance(item, dict) and item.get("id") and item.get("rule")
                }
                review["bottom_line_checks"] = [
                    {**check, "rule": bottom_rules.get(str(check.get("id", "")), f"底线规则 #{idx}")}
                    for idx, check in enumerate(review["bottom_line_checks"], start=1)
                ]
                bonus_rules = {
                    str(item["id"]): str(item["rule"])
                    for item in prefs_data.get("bonus_preferences", [])
                    if isinstance(item, dict) and item.get("id") and item.get("rule")
                }
                review["bonus_checks"] = [
                    {**check, "rule": bonus_rules.get(str(check.get("id", "")), f"加分偏好 #{idx}")}
                    for idx, check in enumerate(review.get("bonus_checks", []), start=1)
                ]
            projection = project_review(review, current_policy)
            followup = followups[int(row["job_id"])]
            if status != "early_exit":
                if followup["status"] != status:
                    continue
                if status == "pending_contact" and (not projection["eligible"] or row["availability"] != "active"):
                    continue
            values.append(
                {
                    "review_item_id": int(row["id"]), "job_id": int(row["job_id"]), "job_ref": row["stable_job_id"],
                    "platform": str(row["platform"]),
                    "ingest_mode": str(row["ingest_mode"]),
                    "capabilities": compute_job_capabilities(
                        platform=row["platform"],
                        normalized_url=row["normalized_url"],
                        stable_job_id=row["stable_job_id"],
                    ),
                    "title": row["title"], "company": row["company"], "city": city, "salary": salary, "reviewed_at": row["finished_at"],
                    "availability": row["availability"],
                    "detail_url": str(row["normalized_url"] or ""),
                    "review": review, "projection": projection, "latest_failure": row["latest_failure"],
                    "followup": followup,
                    "send_type": send_types.get(int(row["job_id"])),
                    "note": notes_map.get(int(row["job_id"])),
                    "latest_greeting": latest_greetings.get(int(row["job_id"])),
                    "latest_resume_id": latest_resume_ids.get(int(row["job_id"])),
                    "has_updates": (not fact or row["fact_version_id"] != fact["id"] or not preference or row["preference_version_id"] != preference["id"] or int(row["detail_version_id"]) != int(row["current_detail_version_id"] or 0) or int(row["preparation_id"]) != int(row["current_preparation_id"] or 0)),
                }
            )
        if sort == "status_updated":
            values.sort(key=lambda item: (str(item["followup"]["status_updated_at"] or item["reviewed_at"]), item["review_item_id"]), reverse=True)
        elif sort == "recent":
            values.sort(key=lambda item: (str(item["reviewed_at"]), item["review_item_id"]), reverse=True)
        elif sort == "base_score":
            values.sort(
                key=lambda item: (
                    item["projection"]["base_score"] if item["projection"]["base_score"] is not None else -10**9,
                    str(item["reviewed_at"]),
                    item["review_item_id"],
                ),
                reverse=True,
            )
        else:
            values.sort(
                key=lambda item: (
                    item["projection"]["final_score"] if item["projection"]["final_score"] is not None else -10**9,
                    str(item["reviewed_at"]),
                    item["review_item_id"],
                ),
                reverse=True,
            )
        total = len(values)
        start = (page - 1) * page_size
        return {"items": values[start:start + page_size], "page": page, "page_size": page_size, "total": total, "policy": current_policy}
