from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import db
from backend.app import app
from backend.job_bindings import get_job_chat_binding, list_job_chat_bindings, upsert_job_chat_binding
from backend.sending.repository import SendRepository
from tests.support.review_fixtures import add_job


EXPECTED_INDEXES = {
    "idx_selection_fact_seq",
    "idx_collection_tasks_one_active",
    "idx_collection_batches_quota",
    "idx_encounters_task_queue",
    "idx_detail_attempts_quota",
    "idx_jobs_dedup_fingerprint",
    "idx_review_batches_one_active",
    "idx_review_items_job_finished",
    "idx_review_items_batch_status",
    "idx_material_job_active",
    "idx_material_fifo",
    "idx_greeting_resume_history",
    "idx_send_job_active",
    "idx_send_batch_fifo",
    "idx_send_steps_task",
    "idx_followup_job_seq",
    "idx_job_chat_bindings_hr",
    "idx_job_chat_bindings_boss",
    "idx_model_usage_daily_date",
    "idx_job_interview_records_job",
}

EXPECTED_TRIGGERS = {"trg_jobs_ingest_mode_immutable"}


def _schema_signature(db_path: Path) -> dict[str, object]:
    with db.connect(db_path) as cx:
        tables = sorted(
            row[0]
            for row in cx.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        )
        indexes = sorted(
            row[0]
            for row in cx.execute("SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'")
        )
        triggers = sorted(
            row[0]
            for row in cx.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
        )
        columns = {
            table: [
                (row[1], row[2], row[3], row[4], row[5])
                for row in cx.execute(f"PRAGMA table_info({table})")
            ]
            for table in tables
        }
    return {
        "tables": tables,
        "indexes": indexes,
        "triggers": triggers,
        "columns": columns,
    }


def _downgrade_to_v13_with_legacy_constraints(db_path: Path) -> None:
    """Rebuild a fresh v14 DB back into exact v13 shape + user_version=13."""
    with db.connect(db_path) as cx:
        cx.execute("PRAGMA foreign_keys = OFF")
        try:
            cx.execute("BEGIN IMMEDIATE")
            cx.execute("DROP TABLE IF EXISTS job_interview_records")
            cx.execute("DROP TRIGGER IF EXISTS trg_jobs_ingest_mode_immutable")

            cx.execute(
                """
                CREATE TABLE jobs_v13 (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  platform TEXT NOT NULL CHECK(length(trim(platform)) > 0),
                  stable_job_id TEXT NOT NULL,
                  normalized_url TEXT CHECK(normalized_url IS NULL OR length(trim(normalized_url)) > 0),
                  title TEXT NOT NULL,
                  company TEXT NOT NULL,
                  current_detail_version_id INTEGER REFERENCES job_detail_versions(id) ON DELETE RESTRICT,
                  current_preparation_id INTEGER REFERENCES shared_jd_preparations(id) ON DELETE RESTRICT,
                  availability TEXT NOT NULL DEFAULT 'active' CHECK(availability IN ('active','paused','closed')),
                  ingest_mode TEXT NOT NULL DEFAULT 'connector' CHECK(ingest_mode IN ('connector','manual')),
                  dedup_fingerprint TEXT CHECK(dedup_fingerprint IS NULL OR length(trim(dedup_fingerprint)) > 0),
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL,
                  UNIQUE(platform, stable_job_id)
                )
                """
            )
            cx.execute(
                """
                INSERT INTO jobs_v13(
                  id,platform,stable_job_id,normalized_url,title,company,
                  current_detail_version_id,current_preparation_id,availability,
                  ingest_mode,dedup_fingerprint,created_at,updated_at
                )
                SELECT
                  id,platform,stable_job_id,normalized_url,title,company,
                  current_detail_version_id,current_preparation_id,availability,
                  ingest_mode,dedup_fingerprint,created_at,updated_at
                FROM jobs
                """
            )
            cx.execute("DROP TABLE jobs")
            cx.execute("ALTER TABLE jobs_v13 RENAME TO jobs")
            cx.execute(
                "CREATE INDEX idx_jobs_dedup_fingerprint ON jobs(dedup_fingerprint) WHERE dedup_fingerprint IS NOT NULL"
            )
            cx.execute(db.JOBS_INGEST_MODE_TRIGGER_DDL)

            cx.execute(
                """
                CREATE TABLE review_items_v13 (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  batch_id TEXT NOT NULL REFERENCES review_batches(id) ON DELETE RESTRICT,
                  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
                  preparation_id INTEGER NOT NULL REFERENCES shared_jd_preparations(id) ON DELETE RESTRICT,
                  detail_version_id INTEGER NOT NULL REFERENCES job_detail_versions(id) ON DELETE RESTRICT,
                  fact_version_id TEXT NOT NULL REFERENCES candidate_fact_versions(id) ON DELETE RESTRICT,
                  preference_version_id TEXT NOT NULL REFERENCES job_preference_versions(id) ON DELETE RESTRICT,
                  starting_policy_id TEXT NOT NULL REFERENCES scoring_policy_versions(id) ON DELETE RESTRICT,
                  completion_policy_id TEXT REFERENCES scoring_policy_versions(id) ON DELETE RESTRICT,
                  reviewer_contract_version TEXT NOT NULL,
                  input_schema_version TEXT NOT NULL,
                  output_schema_version TEXT NOT NULL,
                  prompt_sha256 TEXT NOT NULL CHECK(length(prompt_sha256) = 64),
                  validation_version TEXT NOT NULL,
                  input_payload_json TEXT NOT NULL CHECK(json_valid(input_payload_json)),
                  input_sha256 TEXT NOT NULL CHECK(length(input_sha256) = 64),
                  status TEXT NOT NULL CHECK(status IN ('pending','running','success','early_exit','failed')),
                  error_code TEXT NOT NULL DEFAULT '',
                  invocation_count INTEGER NOT NULL DEFAULT 0 CHECK(invocation_count BETWEEN 0 AND 2),
                  correction_count INTEGER NOT NULL DEFAULT 0 CHECK(correction_count BETWEEN 0 AND 1),
                  core_responsibility_match INTEGER,
                  transferable_capability INTEGER,
                  hard_requirements_match INTEGER,
                  tools_industry_match INTEGER,
                  practical_conditions_match INTEGER,
                  role_summary TEXT,
                  early_exit_type TEXT,
                  early_exit_reason TEXT,
                  base_score INTEGER,
                  primary_reason TEXT,
                  bottom_line_checks_json TEXT CHECK(bottom_line_checks_json IS NULL OR json_valid(bottom_line_checks_json)),
                  bonus_checks_json TEXT CHECK(bonus_checks_json IS NULL OR json_valid(bonus_checks_json)),
                  benefits_json TEXT CHECK(benefits_json IS NULL OR json_valid(benefits_json)),
                  output_sha256 TEXT,
                  created_at TEXT NOT NULL,
                  started_at TEXT,
                  finished_at TEXT,
                  UNIQUE(batch_id, job_id)
                )
                """
            )
            cx.execute(
                """
                INSERT INTO review_items_v13(
                  id,batch_id,job_id,preparation_id,detail_version_id,fact_version_id,preference_version_id,
                  starting_policy_id,completion_policy_id,reviewer_contract_version,input_schema_version,
                  output_schema_version,prompt_sha256,validation_version,input_payload_json,input_sha256,
                  status,error_code,invocation_count,correction_count,core_responsibility_match,
                  transferable_capability,hard_requirements_match,tools_industry_match,practical_conditions_match,
                  role_summary,early_exit_type,early_exit_reason,base_score,primary_reason,
                  bottom_line_checks_json,bonus_checks_json,benefits_json,output_sha256,created_at,started_at,finished_at
                )
                SELECT
                  id,batch_id,job_id,preparation_id,detail_version_id,fact_version_id,preference_version_id,
                  starting_policy_id,completion_policy_id,reviewer_contract_version,input_schema_version,
                  output_schema_version,prompt_sha256,validation_version,input_payload_json,input_sha256,
                  status,error_code,invocation_count,correction_count,core_responsibility_match,
                  transferable_capability,hard_requirements_match,tools_industry_match,practical_conditions_match,
                  role_summary,early_exit_type,early_exit_reason,base_score,primary_reason,
                  bottom_line_checks_json,bonus_checks_json,benefits_json,output_sha256,created_at,started_at,finished_at
                FROM review_items
                """
            )
            cx.execute("DROP TABLE review_items")
            cx.execute("ALTER TABLE review_items_v13 RENAME TO review_items")
            cx.execute("CREATE INDEX idx_review_items_job_finished ON review_items(job_id, finished_at DESC, id DESC)")
            cx.execute("CREATE INDEX idx_review_items_batch_status ON review_items(batch_id, status, id)")

            cx.execute(
                """
                CREATE TABLE job_followup_status_versions_v13 (
                  seq INTEGER PRIMARY KEY AUTOINCREMENT,
                  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
                  status TEXT NOT NULL CHECK(status IN ('pending_contact','awaiting_reply','communicating','interviewable','rejected','hidden')),
                  previous_status TEXT CHECK(previous_status IN ('pending_contact','awaiting_reply','communicating','interviewable','rejected','hidden')),
                  source TEXT NOT NULL CHECK(source IN ('manual','send')),
                  note TEXT NOT NULL DEFAULT '',
                  created_at TEXT NOT NULL,
                  CHECK(status <> 'hidden' OR (previous_status IS NOT NULL AND previous_status <> 'hidden'))
                )
                """
            )
            cx.execute(
                """
                INSERT INTO job_followup_status_versions_v13(
                  seq,job_id,status,previous_status,source,note,created_at
                )
                SELECT seq,job_id,status,previous_status,source,note,created_at
                FROM job_followup_status_versions
                """
            )
            cx.execute("DROP TABLE job_followup_status_versions")
            cx.execute("ALTER TABLE job_followup_status_versions_v13 RENAME TO job_followup_status_versions")
            cx.execute("CREATE INDEX idx_followup_job_seq ON job_followup_status_versions(job_id,seq DESC)")

            cx.execute("PRAGMA user_version = 13")
            assert cx.execute("PRAGMA foreign_key_check").fetchall() == []
            cx.execute("COMMIT")
        finally:
            cx.execute("PRAGMA foreign_keys = ON")


def _downgrade_to_v12_with_legacy_constraints(db_path: Path, *, include_empty_url_job_id: int | None = None) -> None:
    """Rebuild a fresh DB's migrated tables back into exact v12 shape + user_version=12."""
    _downgrade_to_v13_with_legacy_constraints(db_path)
    with db.connect(db_path) as cx:
        cx.execute("PRAGMA foreign_keys = OFF")
        try:
            cx.execute("BEGIN IMMEDIATE")
            cx.execute("DROP TABLE model_usage_daily")
            cx.execute("DROP TRIGGER IF EXISTS trg_jobs_ingest_mode_immutable")

            cx.execute(
                """
                CREATE TABLE collection_tasks_v12 (
                  id TEXT PRIMARY KEY,
                  platform TEXT NOT NULL CHECK(platform = 'boss'),
                  search_snapshot_json TEXT NOT NULL CHECK(json_valid(search_snapshot_json)),
                  search_snapshot_sha256 TEXT NOT NULL CHECK(length(search_snapshot_sha256) = 64),
                  settings_snapshot_json TEXT NOT NULL CHECK(json_valid(settings_snapshot_json)),
                  settings_snapshot_sha256 TEXT NOT NULL CHECK(length(settings_snapshot_sha256) = 64),
                  status TEXT NOT NULL CHECK(status IN ('pending','running','paused','interrupted','completed','failed')),
                  stop_reason TEXT NOT NULL DEFAULT '',
                  cursor_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(cursor_json)),
                  started_at TEXT,
                  finished_at TEXT,
                  continued_count INTEGER NOT NULL DEFAULT 0 CHECK(continued_count >= 0),
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL
                )
                """
            )
            cx.execute("INSERT INTO collection_tasks_v12 SELECT * FROM collection_tasks")
            cx.execute("DROP TABLE collection_tasks")
            cx.execute("ALTER TABLE collection_tasks_v12 RENAME TO collection_tasks")
            cx.execute(
                "CREATE UNIQUE INDEX idx_collection_tasks_one_active ON collection_tasks(platform) WHERE status IN ('pending','running')"
            )

            cx.execute(
                """
                CREATE TABLE jobs_v12 (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  platform TEXT NOT NULL CHECK(platform = 'boss'),
                  stable_job_id TEXT NOT NULL,
                  normalized_url TEXT NOT NULL,
                  title TEXT NOT NULL,
                  company TEXT NOT NULL,
                  current_detail_version_id INTEGER REFERENCES job_detail_versions(id) ON DELETE RESTRICT,
                  current_preparation_id INTEGER REFERENCES shared_jd_preparations(id) ON DELETE RESTRICT,
                  availability TEXT NOT NULL DEFAULT 'active' CHECK(availability IN ('active','paused','closed')),
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL,
                  UNIQUE(platform, stable_job_id)
                )
                """
            )
            cx.execute(
                """
                INSERT INTO jobs_v12(
                  id,platform,stable_job_id,normalized_url,title,company,
                  current_detail_version_id,current_preparation_id,availability,created_at,updated_at
                )
                SELECT
                  id,platform,stable_job_id,COALESCE(normalized_url, ''),title,company,
                  current_detail_version_id,current_preparation_id,availability,created_at,updated_at
                FROM jobs
                """
            )
            if include_empty_url_job_id is not None:
                cx.execute("UPDATE jobs_v12 SET normalized_url='   ' WHERE id=?", (include_empty_url_job_id,))
            cx.execute("DROP TABLE jobs")
            cx.execute("ALTER TABLE jobs_v12 RENAME TO jobs")

            cx.execute(
                """
                CREATE TABLE staged_jobs_v12 (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  platform TEXT NOT NULL CHECK(platform = 'boss'),
                  stable_job_id TEXT NOT NULL,
                  normalized_url TEXT NOT NULL,
                  current_card_json TEXT NOT NULL CHECK(json_valid(current_card_json)),
                  current_card_sha256 TEXT NOT NULL CHECK(length(current_card_sha256) = 64),
                  encounter_count INTEGER NOT NULL DEFAULT 0 CHECK(encounter_count >= 0),
                  formal_job_id INTEGER REFERENCES jobs(id) ON DELETE RESTRICT,
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL,
                  UNIQUE(platform, stable_job_id)
                )
                """
            )
            cx.execute(
                """
                INSERT INTO staged_jobs_v12(
                  id,platform,stable_job_id,normalized_url,current_card_json,
                  current_card_sha256,encounter_count,formal_job_id,created_at,updated_at
                )
                SELECT
                  id,platform,stable_job_id,COALESCE(normalized_url, ''),current_card_json,
                  current_card_sha256,encounter_count,formal_job_id,created_at,updated_at
                FROM staged_jobs
                """
            )
            cx.execute("DROP TABLE staged_jobs")
            cx.execute("ALTER TABLE staged_jobs_v12 RENAME TO staged_jobs")

            cx.execute("PRAGMA user_version = 12")
            assert cx.execute("PRAGMA foreign_key_check").fetchall() == []
            cx.execute("COMMIT")
        finally:
            cx.execute("PRAGMA foreign_keys = ON")


def test_fresh_initialize_database_creates_exact_v14_schema_and_default_policy(tmp_path: Path) -> None:
    db_path = tmp_path / "fresh-v14.sqlite3"
    db.initialize_database(db_path)

    with db.connect(db_path) as cx:
        assert cx.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION == 14
        assert cx.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert cx.execute("PRAGMA foreign_key_check").fetchall() == []
        assert cx.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

        tables = {
            row[0]
            for row in cx.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        }
        assert tables == set(db.SCHEMA_TABLES)
        assert len(db.V11_TABLES) == 20
        assert len(db.V12_TABLES) == 21
        assert len(db.V13_TABLES) == 22
        assert db.V12_TABLES == db.V11_TABLES | frozenset({"job_chat_bindings"})
        assert db.V13_TABLES == db.V12_TABLES | frozenset({"model_usage_daily"})
        assert db.SCHEMA_TABLES == db.V13_TABLES | frozenset({"job_interview_records"})
        assert len(tables) == 23

        indexes = {
            row[0]
            for row in cx.execute("SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'")
        }
        assert indexes == EXPECTED_INDEXES

        triggers = {row[0] for row in cx.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        assert triggers == EXPECTED_TRIGGERS == set(db.V13_TRIGGERS)

        jcb_cols = {row[1] for row in cx.execute("PRAGMA table_info(job_chat_bindings)")}
        assert jcb_cols == {
            "job_id",
            "hr_name",
            "hr_title",
            "hr_active",
            "encrypt_boss_id",
            "observed_company",
            "source",
            "updated_at",
        }

        usage_cols = {row[1] for row in cx.execute("PRAGMA table_info(model_usage_daily)")}
        assert usage_cols == {
            "usage_date",
            "stage",
            "model_name",
            "call_count",
            "success_count",
            "failed_count",
            "prompt_tokens",
            "prompt_cache_hit_tokens",
            "prompt_cache_miss_tokens",
            "completion_tokens",
            "total_tokens",
            "reasoning_tokens",
            "updated_at",
        }

        # Key v11-v13 schema invariants across domains.
        rb_cols = {row[1] for row in cx.execute("PRAGMA table_info(review_batches)")}
        assert {"reasoning_effort", "auto_generate_greetings", "auto_greeting_summary_json"} <= rb_cols

        ri_cols = {row[1] for row in cx.execute("PRAGMA table_info(review_items)")}
        assert {"role_summary", "early_exit_type", "early_exit_reason", "bonus_checks_json", "jd_hard_gaps_json"} <= ri_cols

        mr_cols = {row[1] for row in cx.execute("PRAGMA table_info(material_requests)")}
        assert "request_kind" in mr_cols

        st_cols = {row[1]: row for row in cx.execute("PRAGMA table_info(send_tasks)")}
        assert st_cols["resume_version_id"][3] == 0  # nullable for greeting-only sending

        cda_cols = {row[1] for row in cx.execute("PRAGMA table_info(collection_detail_attempts)")}
        assert "promotion_kind" in cda_cols

        jobs_cols = {row[1]: row for row in cx.execute("PRAGMA table_info(jobs)")}
        assert jobs_cols["availability"][4] == "'active'"
        assert jobs_cols["normalized_url"][3] == 0  # nullable in v13+
        assert jobs_cols["ingest_mode"][4] == "'connector'"
        assert jobs_cols["dedup_fingerprint"][3] == 0
        assert jobs_cols["city"][3] == 0  # nullable in v14
        assert jobs_cols["salary"][3] == 0  # nullable in v14

        jf_cols = {row[1]: row for row in cx.execute("PRAGMA table_info(job_followup_status_versions)")}
        assert jf_cols["resume_version_id"][3] == 0

        jir_cols = {row[1] for row in cx.execute("PRAGMA table_info(job_interview_records)")}
        assert jir_cols == {
            "id",
            "job_id",
            "round_name",
            "interview_at",
            "resume_version_id",
            "notes_text",
            "external_debrief_text",
            "exposed_gaps_json",
            "created_at",
            "updated_at",
        }

        staged_cols = {row[1]: row for row in cx.execute("PRAGMA table_info(staged_jobs)")}
        assert staged_cols["normalized_url"][3] == 0  # nullable in v13

        # Partial unique / non-null indexes preserve invariants.
        partial_sql = {
            row[0]: row[1]
            for row in cx.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='index' AND name IN "
                "('idx_collection_tasks_one_active','idx_review_batches_one_active','idx_material_job_active','idx_send_job_active','idx_jobs_dedup_fingerprint')"
            )
        }
        assert "WHERE status IN ('pending','running')" in partial_sql["idx_collection_tasks_one_active"]
        assert "WHERE status IN ('pending','running')" in partial_sql["idx_review_batches_one_active"]
        assert "WHERE status IN ('pending','running')" in partial_sql["idx_material_job_active"]
        assert "WHERE status IN ('pending','running','interrupted','needs_review','paused')" in partial_sql["idx_send_job_active"]
        assert "WHERE dedup_fingerprint IS NOT NULL" in partial_sql["idx_jobs_dedup_fingerprint"]

        # Default v2 scoring policy seeded on fresh initialization.
        policy = cx.execute("SELECT id, schema_version, payload_json FROM scoring_policy_versions ORDER BY seq DESC LIMIT 1").fetchone()
        assert policy is not None
        assert policy["id"] == "policy-default-v2"
        assert policy["schema_version"] == "scoring-policy-v2"
        payload = json.loads(policy["payload_json"])
        assert payload["aggregation_version"] == "deterministic-sum-v2"
        assert payload["bonus_preference_cap"] == 10
        assert payload["bonus_preference_points"] == 2
        assert payload["threshold"] == 65


def test_v13_constraints_and_immutable_ingest_mode_trigger(tmp_path: Path) -> None:
    db_path = tmp_path / "constraints-v13.sqlite3"
    db.initialize_database(db_path)

    with db.transaction(db_path) as cx:
        # Multi-platform manual job with NULL normalized_url and non-empty dedup_fingerprint
        manual_id = int(
            cx.execute(
                """
                INSERT INTO jobs(platform,stable_job_id,normalized_url,title,company,ingest_mode,dedup_fingerprint,created_at,updated_at)
                VALUES('liepin','manual:abc123',NULL,'高级后端','星海科技','manual','fp-abc-123','2026-12-25T10:00:00+08:00','2026-12-25T10:00:00+08:00')
                """
            ).lastrowid
        )
        # Updating other columns on the same job must continue to work.
        cx.execute("UPDATE jobs SET title='资深后端', availability='paused' WHERE id=?", (manual_id,))
        # Multi-platform collection_tasks and staged_jobs with NULL url
        cx.execute(
            """
            INSERT INTO collection_tasks(
              id,platform,search_snapshot_json,search_snapshot_sha256,
              settings_snapshot_json,settings_snapshot_sha256,status,created_at,updated_at
            ) VALUES('task-liepin','liepin','{}',?,'{}',?,'completed','2026-12-25','2026-12-25')
            """,
            ("a" * 64, "b" * 64),
        )
        cx.execute(
            """
            INSERT INTO staged_jobs(
              platform,stable_job_id,normalized_url,current_card_json,current_card_sha256,
              encounter_count,formal_job_id,created_at,updated_at
            ) VALUES('liepin','manual:abc123',NULL,'{}',?,1,?,'2026-12-25','2026-12-25')
            """,
            ("c" * 64, manual_id),
        )

    # Trigger blocks changing ingest_mode from manual -> connector and connector -> manual
    connector_id = add_job(db_path, 1)
    with db.transaction(db_path) as cx:
        with pytest.raises(sqlite3.IntegrityError, match="JOBS_INGEST_MODE_IMMUTABLE"):
            cx.execute("UPDATE jobs SET ingest_mode='connector' WHERE id=?", (manual_id,))
        with pytest.raises(sqlite3.IntegrityError, match="JOBS_INGEST_MODE_IMMUTABLE"):
            cx.execute("UPDATE jobs SET ingest_mode='manual' WHERE id=?", (connector_id,))
        # No-op update with identical ingest_mode is permitted
        cx.execute("UPDATE jobs SET ingest_mode='manual' WHERE id=?", (manual_id,))

        # CHECK constraints reject blank platform, blank normalized_url, invalid ingest_mode, blank dedup_fingerprint
        with pytest.raises(sqlite3.IntegrityError):
            cx.execute(
                """
                INSERT INTO jobs(platform,stable_job_id,normalized_url,title,company,created_at,updated_at)
                VALUES('   ','id-1',NULL,'T','C','2026-12-25','2026-12-25')
                """
            )
        with pytest.raises(sqlite3.IntegrityError):
            cx.execute(
                """
                INSERT INTO jobs(platform,stable_job_id,normalized_url,title,company,created_at,updated_at)
                VALUES('boss','id-2','   ','T','C','2026-12-25','2026-12-25')
                """
            )
        with pytest.raises(sqlite3.IntegrityError):
            cx.execute(
                """
                INSERT INTO jobs(platform,stable_job_id,normalized_url,title,company,ingest_mode,created_at,updated_at)
                VALUES('boss','id-3',NULL,'T','C','api','2026-12-25','2026-12-25')
                """
            )
        with pytest.raises(sqlite3.IntegrityError):
            cx.execute(
                """
                INSERT INTO jobs(platform,stable_job_id,normalized_url,title,company,dedup_fingerprint,created_at,updated_at)
                VALUES('boss','id-4',NULL,'T','C','  ','2026-12-25','2026-12-25')
                """
            )
        with pytest.raises(sqlite3.IntegrityError):
            cx.execute(
                """
                INSERT INTO staged_jobs(platform,stable_job_id,normalized_url,current_card_json,current_card_sha256,created_at,updated_at)
                VALUES('boss','s-1','','{}',?,'2026-12-25','2026-12-25')
                """,
                ("d" * 64,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            cx.execute(
                """
                INSERT INTO model_usage_daily(usage_date,stage,model_name,call_count,updated_at)
                VALUES('2026-12','review','deepseek',1,'2026-12-25')
                """
            )
        with pytest.raises(sqlite3.IntegrityError):
            cx.execute(
                """
                INSERT INTO model_usage_daily(usage_date,stage,model_name,prompt_tokens,updated_at)
                VALUES('2026-12-25','review','deepseek',-1,'2026-12-25')
                """
            )


def test_v11_followup_constraints_and_transitions(tmp_path: Path) -> None:
    db_path = tmp_path / "followup-v11.sqlite3"
    db.initialize_database(db_path)
    job_id = add_job(db_path, 1)

    repo = SendRepository(db_path)
    awaiting = repo.followup(job_id, "awaiting_reply", 0)
    assert awaiting["status"] == "awaiting_reply"
    assert awaiting["previous_status"] == "pending_contact"

    hidden = repo.followup(job_id, "hidden", awaiting["version_seq"])
    assert hidden["status"] == "hidden"
    assert hidden["previous_status"] == "awaiting_reply"

    restored = repo.followup(job_id, "restore", hidden["version_seq"])
    assert restored["status"] == "awaiting_reply"
    assert restored["previous_status"] == "hidden"

    # Legacy status values and hidden-without-previous_status must be rejected by CHECK constraints.
    with db.transaction(db_path) as cx:
        with pytest.raises(sqlite3.IntegrityError):
            cx.execute(
                "INSERT INTO job_followup_status_versions(job_id,status,previous_status,source,note,created_at) "
                "VALUES(?, 'pending_customization', NULL, 'manual', '', '2026-12-06T00:00:00+08:00')",
                (job_id,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            cx.execute(
                "INSERT INTO job_followup_status_versions(job_id,status,previous_status,source,note,created_at) "
                "VALUES(?, 'hidden', NULL, 'manual', '', '2026-12-06T00:00:00+08:00')",
                (job_id,),
            )


def test_idempotent_reinit_preserves_existing_v13_data_and_accepts_legacy_args(tmp_path: Path) -> None:
    db_path = tmp_path / "existing-v13.sqlite3"
    db.initialize_database(db_path)
    job_id = add_job(db_path, 7)

    # Re-initializing an existing populated v13 DB with legacy positional/keyword args is a no-op.
    backup_arg = tmp_path / "unused-backup.sqlite3"
    db.initialize_database(db_path, backup_arg, schema10_backup_path=backup_arg)
    assert not backup_arg.exists()

    with db.connect(db_path) as cx:
        assert cx.execute("PRAGMA user_version").fetchone()[0] == 14
        assert cx.execute("SELECT COUNT(*) FROM jobs WHERE id=?", (job_id,)).fetchone()[0] == 1
        assert cx.execute("SELECT COUNT(*) FROM scoring_policy_versions").fetchone()[0] == 1


def test_v14_new_constraints_followup_reserved_statuses_and_interview_records(tmp_path: Path) -> None:
    db_path = tmp_path / "constraints-v14.sqlite3"
    db.initialize_database(db_path)
    job_id = add_job(db_path, 1)

    with db.transaction(db_path) as cx:
        # Reserved v14 followup statuses interviewing / offer are allowed at schema layer.
        cx.execute(
            "INSERT INTO job_followup_status_versions(job_id,status,previous_status,source,note,created_at,resume_version_id) "
            "VALUES(?, 'interviewing', 'interviewable', 'manual', '一面安排', '2026-12-25T10:00:00+08:00', NULL)",
            (job_id,),
        )
        cx.execute(
            "INSERT INTO job_followup_status_versions(job_id,status,previous_status,source,note,created_at,resume_version_id) "
            "VALUES(?, 'offer', 'interviewing', 'manual', '录用通知', '2026-12-25T11:00:00+08:00', NULL)",
            (job_id,),
        )
        # Foreign key rejects nonexistent resume_version_id on followup
        with pytest.raises(sqlite3.IntegrityError):
            cx.execute(
                "INSERT INTO job_followup_status_versions(job_id,status,previous_status,source,note,created_at,resume_version_id) "
                "VALUES(?, 'awaiting_reply', 'pending_contact', 'manual', '', '2026-12-25T12:00:00+08:00', 'nonexistent-resume')",
                (job_id,),
            )

        # job_interview_records valid insert and CHECK/FK rejections
        cx.execute(
            """INSERT INTO job_interview_records(
              job_id,round_name,interview_at,resume_version_id,notes_text,
              external_debrief_text,exposed_gaps_json,created_at,updated_at
            ) VALUES(?, '一面', '2026-12-26T14:00:00+08:00', NULL, '考察系统设计', '', '["分布式锁"]', '2026-12-25', '2026-12-25')""",
            (job_id,),
        )
        with pytest.raises(sqlite3.IntegrityError):
            cx.execute(
                "INSERT INTO job_interview_records(job_id,round_name,created_at,updated_at) VALUES(?, '   ', '2026-12-25', '2026-12-25')",
                (job_id,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            cx.execute(
                "INSERT INTO job_interview_records(job_id,round_name,exposed_gaps_json,created_at,updated_at) "
                "VALUES(?, '二面', 'not-json', '2026-12-25', '2026-12-25')",
                (job_id,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            cx.execute(
                "INSERT INTO job_interview_records(job_id,round_name,created_at,updated_at) VALUES(999999, '一面', '2026-12-25', '2026-12-25')"
            )


def test_v13_populated_database_auto_migrates_atomically_to_v14_with_exact_parity(tmp_path: Path) -> None:
    fresh_path = tmp_path / "fresh-reference-v14.sqlite3"
    db.initialize_database(fresh_path)

    db_path = tmp_path / "populated-v13.sqlite3"
    db.initialize_database(db_path)
    job1 = add_job(db_path, 1)
    job2 = add_job(db_path, 2)
    f1 = SendRepository(db_path).followup(job1, "awaiting_reply", 0)
    f2 = SendRepository(db_path).followup(job1, "communicating", f1["version_seq"])

    _downgrade_to_v13_with_legacy_constraints(db_path)
    with db.connect(db_path) as cx:
        assert cx.execute("PRAGMA user_version").fetchone()[0] == 13
        v13_tables = {
            row[0]
            for row in cx.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        }
        assert v13_tables == set(db.V13_TABLES)

    db.initialize_database(db_path)
    assert _schema_signature(db_path) == _schema_signature(fresh_path)

    with db.connect(db_path) as cx:
        assert cx.execute("PRAGMA user_version").fetchone()[0] == 14
        assert cx.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert cx.execute("PRAGMA foreign_key_check").fetchall() == []
        assert cx.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        rows = cx.execute(
            "SELECT seq, status, previous_status, resume_version_id FROM job_followup_status_versions WHERE job_id=? ORDER BY seq",
            (job1,),
        ).fetchall()
        assert [(r["seq"], r["status"], r["previous_status"], r["resume_version_id"]) for r in rows] == [
            (f1["version_seq"], "awaiting_reply", "pending_contact", None),
            (f2["version_seq"], "communicating", "awaiting_reply", None),
        ]
        assert cx.execute("SELECT city, salary FROM jobs WHERE id=?", (job2,)).fetchone()[:] == (None, None)
        assert cx.execute("SELECT COUNT(*) FROM job_interview_records").fetchone()[0] == 0

    db.initialize_database(db_path)


def test_v12_populated_database_auto_migrates_atomically_to_v13_with_exact_parity(tmp_path: Path) -> None:
    fresh_path = tmp_path / "fresh-reference-v13.sqlite3"
    db.initialize_database(fresh_path)

    db_path = tmp_path / "populated-v12.sqlite3"
    db.initialize_database(db_path)
    job1 = add_job(db_path, 1)
    job2 = add_job(db_path, 2)
    SendRepository(db_path).followup(job1, "awaiting_reply", 0)
    upsert_job_chat_binding(
        db_path,
        job1,
        hr_name="李女士",
        hr_title="招聘负责人",
        hr_active="刚刚活跃",
        observed_company="虚构星河科技001",
        source="collection",
    )
    with db.transaction(db_path) as cx:
        cx.execute(
            """
            INSERT INTO collection_tasks(
              id,platform,search_snapshot_json,search_snapshot_sha256,
              settings_snapshot_json,settings_snapshot_sha256,status,created_at,updated_at
            ) VALUES('ct-v12','boss','{}',?,'{}',?,'completed','2026-12-20','2026-12-20')
            """,
            ("1" * 64, "2" * 64),
        )
        cx.execute(
            """
            INSERT INTO collection_batches(task_id,batch_key,quota_date,status,started_at)
            VALUES('ct-v12','batch-1','2026-12-20','completed','2026-12-20')
            """
        )
        cx.execute(
            """
            INSERT INTO staged_jobs(
              platform,stable_job_id,normalized_url,current_card_json,current_card_sha256,
              encounter_count,formal_job_id,created_at,updated_at
            ) VALUES('boss','fixture-review-001','https://fixture.invalid/fixture-review-001','{}',?,2,?,'2026-12-20','2026-12-20')
            """,
            ("3" * 64, job1),
        )

    # Downgrade to exact v12 shape with one whitespace normalized_url row to verify NULLIF normalization
    _downgrade_to_v12_with_legacy_constraints(db_path, include_empty_url_job_id=job2)
    with db.connect(db_path) as cx:
        assert cx.execute("PRAGMA user_version").fetchone()[0] == 12
        v12_tables = {
            row[0]
            for row in cx.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        }
        assert v12_tables == set(db.V12_TABLES)

    # Auto-upgrade v12 -> v13 -> v14
    db.initialize_database(db_path)
    assert _schema_signature(db_path) == _schema_signature(fresh_path)

    with db.connect(db_path) as cx:
        assert cx.execute("PRAGMA user_version").fetchone()[0] == 14
        assert cx.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert cx.execute("PRAGMA foreign_key_check").fetchall() == []
        assert cx.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

        rows = {
            int(row["id"]): dict(row)
            for row in cx.execute("SELECT id,platform,normalized_url,ingest_mode,dedup_fingerprint FROM jobs")
        }
        assert set(rows) == {job1, job2}
        assert rows[job1]["normalized_url"] == "https://fixture.invalid/fixture-review-001"
        assert rows[job1]["ingest_mode"] == "connector"
        assert rows[job1]["dedup_fingerprint"] is None
        assert rows[job2]["normalized_url"] is None
        assert rows[job2]["ingest_mode"] == "connector"
        assert rows[job2]["dedup_fingerprint"] is None

        assert cx.execute("SELECT COUNT(*) FROM collection_tasks WHERE id='ct-v12'").fetchone()[0] == 1
        assert cx.execute("SELECT COUNT(*) FROM collection_batches WHERE task_id='ct-v12'").fetchone()[0] == 1
        assert cx.execute("SELECT COUNT(*) FROM staged_jobs WHERE formal_job_id=?", (job1,)).fetchone()[0] == 1
        assert cx.execute("SELECT COUNT(*) FROM job_followup_status_versions WHERE job_id=?", (job1,)).fetchone()[0] == 1
        assert get_job_chat_binding(db_path, job1)["hr_name"] == "李女士"

        with pytest.raises(sqlite3.IntegrityError, match="JOBS_INGEST_MODE_IMMUTABLE"):
            cx.execute("UPDATE jobs SET ingest_mode='manual' WHERE id=?", (job1,))

    # Idempotent re-init after v12 -> v13 migration
    db.initialize_database(db_path)


def test_v11_populated_database_auto_migrates_atomically_to_v13_without_data_loss(tmp_path: Path) -> None:
    fresh_path = tmp_path / "fresh-ref-v13.sqlite3"
    db.initialize_database(fresh_path)

    db_path = tmp_path / "populated-v11.sqlite3"
    db.initialize_database(db_path)
    job1 = add_job(db_path, 1)
    job2 = add_job(db_path, 2)
    SendRepository(db_path).followup(job1, "awaiting_reply", 0)

    # Downgrade to exact v11 shape (20 tables, v12 constraints, user_version=11) with live populated rows
    _downgrade_to_v12_with_legacy_constraints(db_path)
    with db.connect(db_path) as cx:
        cx.execute("DROP TABLE job_chat_bindings")
        cx.execute("PRAGMA user_version = 11")
        assert cx.execute("PRAGMA user_version").fetchone()[0] == 11
        v11_tables = {
            row[0]
            for row in cx.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        }
        assert v11_tables == set(db.V11_TABLES)

    # Auto-upgrade v11 -> v12 -> v13 -> v14
    db.initialize_database(db_path)
    assert _schema_signature(db_path) == _schema_signature(fresh_path)

    with db.connect(db_path) as cx:
        assert cx.execute("PRAGMA user_version").fetchone()[0] == 14
        assert cx.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert cx.execute("PRAGMA foreign_key_check").fetchall() == []
        assert cx.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        tables = {
            row[0]
            for row in cx.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        }
        assert tables == set(db.SCHEMA_TABLES)
        indexes = {
            row[0]
            for row in cx.execute("SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'")
        }
        assert {"idx_job_chat_bindings_hr", "idx_job_chat_bindings_boss", "idx_jobs_dedup_fingerprint", "idx_model_usage_daily_date"} <= indexes
        assert cx.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 2
        assert cx.execute("SELECT COUNT(*) FROM job_followup_status_versions").fetchone()[0] == 1

    # Idempotent re-init after migration
    db.initialize_database(db_path)

    # Exercise job_bindings upsert/get/list with non-empty merge preservation
    first = upsert_job_chat_binding(
        db_path,
        job1,
        hr_name="张女士",
        hr_title="招聘经理",
        hr_active="刚刚活跃",
        observed_company="星河科技",
        source="collection",
    )
    assert first["hr_name"] == "张女士"
    assert first["hr_title"] == "招聘经理"
    assert first["hr_active"] == "刚刚活跃"

    # Empty strings must NOT overwrite previously saved non-empty fields
    merged = upsert_job_chat_binding(
        db_path,
        job1,
        hr_name="",
        hr_title="",
        hr_active="今日活跃",
        encrypt_boss_id="boss_enc_001",
        source="sending",
    )
    assert merged["hr_name"] == "张女士"
    assert merged["hr_title"] == "招聘经理"
    assert merged["hr_active"] == "今日活跃"
    assert merged["encrypt_boss_id"] == "boss_enc_001"
    assert merged["observed_company"] == "星河科技"
    assert merged["source"] == "sending"

    assert get_job_chat_binding(db_path, job1) == merged
    assert get_job_chat_binding(db_path, job2) is None
    listed = list_job_chat_bindings(db_path, [job1, job2])
    assert list(listed.keys()) == [job1]
    assert list_job_chat_bindings(db_path, []) == {}
    assert list(list_job_chat_bindings(db_path).keys()) == [job1]


@pytest.mark.parametrize("legacy_version", [1, 2, 5, 9, 10, 15])
def test_initialize_database_rejects_non_v14_or_corrupted_schema(tmp_path: Path, legacy_version: int) -> None:
    legacy_path = tmp_path / f"legacy-v{legacy_version}.sqlite3"
    db.initialize_database(legacy_path)
    with db.connect(legacy_path) as cx:
        cx.execute(f"PRAGMA user_version = {legacy_version}")

    with pytest.raises(db.DatabaseSchemaError, match="UNKNOWN_DATABASE_SCHEMA"):
        db.initialize_database(legacy_path)


def test_initialize_database_rejects_missing_table_or_trigger_at_v11_v12_and_v13(tmp_path: Path) -> None:
    broken_v13 = tmp_path / "missing-table-v13.sqlite3"
    db.initialize_database(broken_v13)
    with db.connect(broken_v13) as cx:
        cx.execute("DROP TABLE job_followup_status_versions")

    with pytest.raises(db.DatabaseSchemaError, match="UNKNOWN_DATABASE_SCHEMA"):
        db.initialize_database(broken_v13)

    missing_trigger_v13 = tmp_path / "missing-trigger-v13.sqlite3"
    db.initialize_database(missing_trigger_v13)
    _downgrade_to_v13_with_legacy_constraints(missing_trigger_v13)
    with db.connect(missing_trigger_v13) as cx:
        cx.execute("DROP TRIGGER trg_jobs_ingest_mode_immutable")

    with pytest.raises(db.DatabaseSchemaError, match="UNKNOWN_DATABASE_SCHEMA"):
        db.initialize_database(missing_trigger_v13)
    with db.connect(missing_trigger_v13) as cx:
        assert cx.execute("PRAGMA user_version").fetchone()[0] == 13

    broken_v12 = tmp_path / "missing-table-v12.sqlite3"
    db.initialize_database(broken_v12)
    _downgrade_to_v12_with_legacy_constraints(broken_v12)
    with db.connect(broken_v12) as cx:
        cx.execute("DROP TABLE job_followup_status_versions")

    with pytest.raises(db.DatabaseSchemaError, match="UNKNOWN_DATABASE_SCHEMA"):
        db.initialize_database(broken_v12)
    with db.connect(broken_v12) as cx:
        assert cx.execute("PRAGMA user_version").fetchone()[0] == 12

    broken_v11 = tmp_path / "missing-table-v11.sqlite3"
    db.initialize_database(broken_v11)
    _downgrade_to_v12_with_legacy_constraints(broken_v11)
    with db.connect(broken_v11) as cx:
        cx.execute("DROP TABLE job_chat_bindings")
        cx.execute("DROP TABLE job_followup_status_versions")
        cx.execute("PRAGMA user_version = 11")

    with pytest.raises(db.DatabaseSchemaError, match="UNKNOWN_DATABASE_SCHEMA"):
        db.initialize_database(broken_v11)
    with db.connect(broken_v11) as cx:
        assert cx.execute("PRAGMA user_version").fetchone()[0] == 11


def test_unexpected_error_middleware_preserves_cors_for_allowed_origin_and_keeps_403_strict(monkeypatch) -> None:
    class _ExplodingProfileService:
        def current(self):
            raise RuntimeError("SIMULATED_UNHANDLED_CRASH")

    monkeypatch.setattr(app.state, "profile_service", _ExplodingProfileService(), raising=False)
    client = TestClient(app, base_url="http://127.0.0.1:8000", raise_server_exceptions=False)

    allowed_res = client.get("/api/candidate/current", headers={"Origin": "http://127.0.0.1:5173"})
    assert allowed_res.status_code == 500
    assert allowed_res.json()["error"]["code"] == "STORAGE_FAILED"
    assert allowed_res.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"

    bad_origin_res = client.get("/api/candidate/current", headers={"Origin": "https://evil.invalid"})
    assert bad_origin_res.status_code == 403
    assert bad_origin_res.json()["error"]["code"] == "REQUEST_FORBIDDEN"
    assert "access-control-allow-origin" not in bad_origin_res.headers

    bad_host_res = client.get(
        "/api/candidate/current",
        headers={"Host": "evil.invalid:8000", "Origin": "https://evil.invalid"},
    )
    assert bad_host_res.status_code == 403
    assert bad_host_res.json()["error"]["code"] == "REQUEST_FORBIDDEN"
    assert "access-control-allow-origin" not in bad_host_res.headers
