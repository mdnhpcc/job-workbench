from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterator


SCHEMA_VERSION = 14
V11_TABLES = frozenset({
    "candidate_fact_versions",
    "job_preference_versions",
    "resume_selection_versions",
    "collection_tasks",
    "collection_batches",
    "jobs",
    "staged_jobs",
    "collection_batch_encounters",
    "collection_detail_attempts",
    "job_detail_versions",
    "shared_jd_preparations",
    "scoring_policy_versions",
    "review_batches",
    "review_items",
    "material_requests",
    "resume_versions",
    "greeting_versions",
    "send_tasks",
    "send_steps",
    "job_followup_status_versions",
})
V12_TABLES = V11_TABLES | frozenset({"job_chat_bindings"})
V13_TABLES = V12_TABLES | frozenset({"model_usage_daily"})
SCHEMA_TABLES = V13_TABLES | frozenset({"job_interview_records"})
V13_TRIGGERS = frozenset({"trg_jobs_ingest_mode_immutable"})

JOBS_INGEST_MODE_TRIGGER_DDL = """
CREATE TRIGGER trg_jobs_ingest_mode_immutable
BEFORE UPDATE OF ingest_mode ON jobs
WHEN NEW.ingest_mode <> OLD.ingest_mode
BEGIN
  SELECT RAISE(ABORT, 'JOBS_INGEST_MODE_IMMUTABLE');
END
"""

MODEL_USAGE_DAILY_DDL = """
CREATE TABLE model_usage_daily (
  usage_date TEXT NOT NULL CHECK(length(usage_date) = 10),
  stage TEXT NOT NULL CHECK(length(trim(stage)) > 0),
  model_name TEXT NOT NULL CHECK(length(trim(model_name)) > 0),
  call_count INTEGER NOT NULL DEFAULT 0 CHECK(call_count >= 0),
  success_count INTEGER NOT NULL DEFAULT 0 CHECK(success_count >= 0),
  failed_count INTEGER NOT NULL DEFAULT 0 CHECK(failed_count >= 0),
  prompt_tokens INTEGER NOT NULL DEFAULT 0 CHECK(prompt_tokens >= 0),
  prompt_cache_hit_tokens INTEGER NOT NULL DEFAULT 0 CHECK(prompt_cache_hit_tokens >= 0),
  prompt_cache_miss_tokens INTEGER NOT NULL DEFAULT 0 CHECK(prompt_cache_miss_tokens >= 0),
  completion_tokens INTEGER NOT NULL DEFAULT 0 CHECK(completion_tokens >= 0),
  total_tokens INTEGER NOT NULL DEFAULT 0 CHECK(total_tokens >= 0),
  reasoning_tokens INTEGER NOT NULL DEFAULT 0 CHECK(reasoning_tokens >= 0),
  updated_at TEXT NOT NULL,
  PRIMARY KEY (usage_date, stage, model_name)
);
CREATE INDEX idx_model_usage_daily_date ON model_usage_daily(usage_date DESC);
"""

V11_TO_V12_DDL = """
CREATE TABLE job_chat_bindings (
  job_id INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE RESTRICT,
  hr_name TEXT NOT NULL DEFAULT '',
  hr_title TEXT NOT NULL DEFAULT '',
  hr_active TEXT NOT NULL DEFAULT '',
  encrypt_boss_id TEXT NOT NULL DEFAULT '',
  observed_company TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'collection',
  updated_at TEXT NOT NULL
);
CREATE INDEX idx_job_chat_bindings_hr ON job_chat_bindings(hr_name);
CREATE INDEX idx_job_chat_bindings_boss ON job_chat_bindings(encrypt_boss_id);
"""

JOB_INTERVIEW_RECORDS_DDL = """
CREATE TABLE job_interview_records (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
  round_name TEXT NOT NULL CHECK(length(trim(round_name)) > 0),
  interview_at TEXT,
  resume_version_id TEXT REFERENCES resume_versions(id) ON DELETE RESTRICT,
  notes_text TEXT NOT NULL DEFAULT '',
  external_debrief_text TEXT NOT NULL DEFAULT '',
  exposed_gaps_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(exposed_gaps_json)),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX idx_job_interview_records_job ON job_interview_records(job_id, created_at DESC);
"""

SCHEMA_DDL = """
CREATE TABLE candidate_fact_versions (
  seq INTEGER PRIMARY KEY,
  id TEXT NOT NULL UNIQUE,
  schema_version INTEGER NOT NULL CHECK(schema_version = 1),
  payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
  payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256) = 64 AND payload_sha256 NOT GLOB '*[^0-9a-f]*'),
  source_json TEXT NOT NULL CHECK(json_valid(source_json)),
  created_at TEXT NOT NULL
);

CREATE TABLE job_preference_versions (
  seq INTEGER PRIMARY KEY,
  id TEXT NOT NULL UNIQUE,
  schema_version INTEGER NOT NULL CHECK(schema_version = 1),
  payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
  payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256) = 64 AND payload_sha256 NOT GLOB '*[^0-9a-f]*'),
  created_at TEXT NOT NULL
);

CREATE TABLE resume_selection_versions (
  seq INTEGER PRIMARY KEY,
  id TEXT NOT NULL UNIQUE,
  fact_version_id TEXT NOT NULL REFERENCES candidate_fact_versions(id) ON DELETE RESTRICT,
  schema_version INTEGER NOT NULL CHECK(schema_version = 1),
  payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
  payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256) = 64 AND payload_sha256 NOT GLOB '*[^0-9a-f]*'),
  created_at TEXT NOT NULL
);
CREATE INDEX idx_selection_fact_seq ON resume_selection_versions(fact_version_id, seq DESC);

CREATE TABLE collection_tasks (
  id TEXT PRIMARY KEY,
  platform TEXT NOT NULL CHECK(length(trim(platform)) > 0),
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
);
CREATE UNIQUE INDEX idx_collection_tasks_one_active ON collection_tasks(platform) WHERE status IN ('pending','running');

CREATE TABLE collection_batches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL REFERENCES collection_tasks(id) ON DELETE RESTRICT,
  batch_key TEXT NOT NULL,
  quota_date TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('reserved','completed','failed')),
  error TEXT NOT NULL DEFAULT '',
  started_at TEXT NOT NULL,
  finished_at TEXT,
  UNIQUE(task_id, batch_key)
);
CREATE INDEX idx_collection_batches_quota ON collection_batches(quota_date, id);

CREATE TABLE jobs (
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
  city TEXT,
  salary TEXT,
  UNIQUE(platform, stable_job_id)
);
CREATE INDEX idx_jobs_dedup_fingerprint ON jobs(dedup_fingerprint) WHERE dedup_fingerprint IS NOT NULL;

CREATE TABLE staged_jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  platform TEXT NOT NULL CHECK(length(trim(platform)) > 0),
  stable_job_id TEXT NOT NULL,
  normalized_url TEXT CHECK(normalized_url IS NULL OR length(trim(normalized_url)) > 0),
  current_card_json TEXT NOT NULL CHECK(json_valid(current_card_json)),
  current_card_sha256 TEXT NOT NULL CHECK(length(current_card_sha256) = 64),
  encounter_count INTEGER NOT NULL DEFAULT 0 CHECK(encounter_count >= 0),
  formal_job_id INTEGER REFERENCES jobs(id) ON DELETE RESTRICT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(platform, stable_job_id)
);

CREATE TABLE collection_batch_encounters (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id INTEGER NOT NULL REFERENCES collection_batches(id) ON DELETE RESTRICT,
  staged_job_id INTEGER NOT NULL REFERENCES staged_jobs(id) ON DELETE RESTRICT,
  encounter_sequence INTEGER NOT NULL CHECK(encounter_sequence > 0),
  queue_status TEXT NOT NULL CHECK(queue_status IN ('not_due','queued','consumed','skipped')),
  queue_token TEXT NOT NULL DEFAULT '',
  prefilter_reason TEXT NOT NULL DEFAULT '',
  card_snapshot_json TEXT NOT NULL CHECK(json_valid(card_snapshot_json)),
  card_snapshot_sha256 TEXT NOT NULL CHECK(length(card_snapshot_sha256) = 64),
  created_at TEXT NOT NULL,
  UNIQUE(batch_id, staged_job_id)
);
CREATE INDEX idx_encounters_task_queue ON collection_batch_encounters(batch_id, queue_status, id);

CREATE TABLE collection_detail_attempts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL REFERENCES collection_tasks(id) ON DELETE RESTRICT,
  encounter_id INTEGER NOT NULL REFERENCES collection_batch_encounters(id) ON DELETE RESTRICT,
  quota_date TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('reserved','failed','promoted')),
  error TEXT NOT NULL DEFAULT '',
  temporary_raw_text TEXT,
  temporary_raw_sha256 TEXT,
  acquired_at TEXT,
  detail_version_id INTEGER REFERENCES job_detail_versions(id) ON DELETE RESTRICT,
  created_at TEXT NOT NULL,
  promotion_kind TEXT CHECK(promotion_kind IN ('new','updated'))
);
CREATE INDEX idx_detail_attempts_quota ON collection_detail_attempts(quota_date, id);

CREATE TABLE job_detail_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
  source_sha256 TEXT NOT NULL CHECK(length(source_sha256) = 64),
  source_summary_json TEXT NOT NULL CHECK(json_valid(source_summary_json)),
  qualified_text TEXT NOT NULL,
  acquired_at TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(job_id, source_sha256)
);

CREATE TABLE shared_jd_preparations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  detail_version_id INTEGER NOT NULL REFERENCES job_detail_versions(id) ON DELETE RESTRICT,
  parser_version TEXT NOT NULL,
  cleaning_version TEXT NOT NULL,
  redaction_version TEXT NOT NULL,
  schema_version TEXT NOT NULL,
  source_sha256 TEXT NOT NULL CHECK(length(source_sha256) = 64),
  metadata_sha256 TEXT NOT NULL CHECK(length(metadata_sha256) = 64),
  payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
  payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256) = 64),
  validation_status TEXT NOT NULL CHECK(validation_status = 'valid'),
  created_at TEXT NOT NULL,
  UNIQUE(detail_version_id, parser_version, cleaning_version, redaction_version, schema_version, source_sha256, metadata_sha256)
);

CREATE TABLE scoring_policy_versions (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  id TEXT NOT NULL UNIQUE,
  schema_version TEXT NOT NULL CHECK(schema_version IN ('scoring-policy-v1','scoring-policy-v2')),
  payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
  payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256) = 64 AND payload_sha256 NOT GLOB '*[^0-9a-f]*'),
  created_at TEXT NOT NULL
);

CREATE TABLE review_batches (
  id TEXT PRIMARY KEY,
  mode TEXT NOT NULL CHECK(mode IN ('fake','production')),
  selection_snapshot_json TEXT NOT NULL CHECK(json_valid(selection_snapshot_json)),
  selection_snapshot_sha256 TEXT NOT NULL CHECK(length(selection_snapshot_sha256) = 64),
  concurrency_limit INTEGER NOT NULL CHECK(concurrency_limit BETWEEN 1 AND 5),
  status TEXT NOT NULL CHECK(status IN ('pending','running','interrupted','completed','failed')),
  stop_reason TEXT NOT NULL DEFAULT '',
  reasoning_effort TEXT NOT NULL DEFAULT 'high' CHECK(reasoning_effort IN ('low','high')),
  auto_generate_greetings INTEGER NOT NULL DEFAULT 0 CHECK(auto_generate_greetings IN (0,1)),
  auto_greeting_summary_json TEXT CHECK(auto_greeting_summary_json IS NULL OR json_valid(auto_greeting_summary_json)),
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT
);
CREATE UNIQUE INDEX idx_review_batches_one_active ON review_batches((1)) WHERE status IN ('pending','running');

CREATE TABLE review_items (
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
  jd_hard_gaps_json TEXT CHECK(jd_hard_gaps_json IS NULL OR json_valid(jd_hard_gaps_json)),
  UNIQUE(batch_id, job_id)
);
CREATE INDEX idx_review_items_job_finished ON review_items(job_id, finished_at DESC, id DESC);
CREATE INDEX idx_review_items_batch_status ON review_items(batch_id, status, id);

CREATE TABLE material_requests (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  id TEXT NOT NULL UNIQUE,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
  detail_version_id INTEGER NOT NULL REFERENCES job_detail_versions(id) ON DELETE RESTRICT,
  preparation_id INTEGER NOT NULL REFERENCES shared_jd_preparations(id) ON DELETE RESTRICT,
  fact_version_id TEXT NOT NULL REFERENCES candidate_fact_versions(id) ON DELETE RESTRICT,
  preference_version_id TEXT NOT NULL REFERENCES job_preference_versions(id) ON DELETE RESTRICT,
  selection_version_id TEXT NOT NULL REFERENCES resume_selection_versions(id) ON DELETE RESTRICT,
  review_item_id INTEGER REFERENCES review_items(id) ON DELETE RESTRICT,
  parent_request_id TEXT REFERENCES material_requests(id) ON DELETE RESTRICT,
  parent_resume_version_id TEXT REFERENCES resume_versions(id) ON DELETE RESTRICT,
  mode TEXT NOT NULL CHECK(mode IN ('fake','production','local_reflow')),
  request_kind TEXT NOT NULL DEFAULT 'both' CHECK(request_kind IN ('both','resume','greeting')),
  status TEXT NOT NULL CHECK(status IN ('pending','running','interrupted','completed','partial','failed')),
  resume_status TEXT NOT NULL CHECK(resume_status IN ('pending','success','failed','skipped')),
  greeting_status TEXT NOT NULL CHECK(greeting_status IN ('pending','success','failed','skipped')),
  error_code TEXT NOT NULL DEFAULT '',
  correction_count INTEGER NOT NULL DEFAULT 0 CHECK(correction_count BETWEEN 0 AND 1),
  frozen_input_json TEXT NOT NULL CHECK(json_valid(frozen_input_json)),
  frozen_input_sha256 TEXT NOT NULL CHECK(length(frozen_input_sha256)=64),
  layout_json TEXT NOT NULL CHECK(json_valid(layout_json)),
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT
);
CREATE UNIQUE INDEX idx_material_job_active ON material_requests(job_id) WHERE status IN ('pending','running');
CREATE INDEX idx_material_fifo ON material_requests(status,seq);

CREATE TABLE resume_versions (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  id TEXT NOT NULL UNIQUE,
  request_id TEXT NOT NULL UNIQUE REFERENCES material_requests(id) ON DELETE RESTRICT,
  parent_version_id TEXT REFERENCES resume_versions(id) ON DELETE RESTRICT,
  content_json TEXT NOT NULL CHECK(json_valid(content_json)),
  content_sha256 TEXT NOT NULL CHECK(length(content_sha256)=64),
  artifact_json TEXT NOT NULL CHECK(json_valid(artifact_json)),
  artifact_sha256 TEXT NOT NULL CHECK(length(artifact_sha256)=64),
  created_at TEXT NOT NULL
);

CREATE TABLE greeting_versions (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  id TEXT NOT NULL UNIQUE,
  request_id TEXT NOT NULL REFERENCES material_requests(id) ON DELETE RESTRICT,
  resume_version_id TEXT REFERENCES resume_versions(id) ON DELETE RESTRICT,
  parent_version_id TEXT REFERENCES greeting_versions(id) ON DELETE RESTRICT,
  source TEXT NOT NULL CHECK(source IN ('fake','model','manual')),
  text TEXT NOT NULL,
  evidence_ids_json TEXT NOT NULL CHECK(json_valid(evidence_ids_json)),
  review_status TEXT NOT NULL CHECK(review_status IN ('ready','needs_edit')),
  payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256)=64),
  created_at TEXT NOT NULL
);
CREATE INDEX idx_greeting_resume_history ON greeting_versions(resume_version_id,seq DESC);

CREATE TABLE send_tasks (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  id TEXT NOT NULL UNIQUE,
  batch_id TEXT NOT NULL,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
  resume_version_id TEXT REFERENCES resume_versions(id) ON DELETE RESTRICT,
  greeting_version_id TEXT NOT NULL REFERENCES greeting_versions(id) ON DELETE RESTRICT,
  snapshot_json TEXT NOT NULL CHECK(json_valid(snapshot_json)),
  snapshot_sha256 TEXT NOT NULL CHECK(length(snapshot_sha256)=64),
  status TEXT NOT NULL CHECK(status IN ('pending','running','interrupted','sent','failed','needs_review','cancelled','paused')),
  error_code TEXT NOT NULL DEFAULT '',
  approved_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT,
  updated_at TEXT NOT NULL,
  UNIQUE(batch_id,job_id)
);
CREATE UNIQUE INDEX idx_send_job_active ON send_tasks(job_id) WHERE status IN ('pending','running','interrupted','needs_review','paused');
CREATE INDEX idx_send_batch_fifo ON send_tasks(batch_id,seq);

CREATE TABLE send_steps (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL REFERENCES send_tasks(id) ON DELETE RESTRICT,
  ordinal INTEGER NOT NULL CHECK(ordinal > 0),
  kind TEXT NOT NULL CHECK(kind IN ('image','text')),
  content_sha256 TEXT NOT NULL CHECK(length(content_sha256)=64),
  status TEXT NOT NULL CHECK(status IN ('pending','critical','success','failed','needs_review')),
  attempt_count INTEGER NOT NULL DEFAULT 0 CHECK(attempt_count >= 0),
  error_code TEXT NOT NULL DEFAULT '',
  started_at TEXT,
  finished_at TEXT,
  UNIQUE(task_id,ordinal)
);
CREATE INDEX idx_send_steps_task ON send_steps(task_id,ordinal);

CREATE TABLE job_followup_status_versions (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
  status TEXT NOT NULL CHECK(status IN ('pending_contact','awaiting_reply','communicating','interviewable','interviewing','offer','rejected','hidden')),
  previous_status TEXT CHECK(previous_status IS NULL OR previous_status IN ('pending_contact','awaiting_reply','communicating','interviewable','interviewing','offer','rejected','hidden')),
  source TEXT NOT NULL CHECK(source IN ('manual','send')),
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  resume_version_id TEXT REFERENCES resume_versions(id) ON DELETE RESTRICT,
  CHECK(status <> 'hidden' OR (previous_status IS NOT NULL AND previous_status <> 'hidden'))
);
CREATE INDEX idx_followup_job_seq ON job_followup_status_versions(job_id,seq DESC);

CREATE TABLE job_chat_bindings (
  job_id INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE RESTRICT,
  hr_name TEXT NOT NULL DEFAULT '',
  hr_title TEXT NOT NULL DEFAULT '',
  hr_active TEXT NOT NULL DEFAULT '',
  encrypt_boss_id TEXT NOT NULL DEFAULT '',
  observed_company TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'collection',
  updated_at TEXT NOT NULL
);
CREATE INDEX idx_job_chat_bindings_hr ON job_chat_bindings(hr_name);
CREATE INDEX idx_job_chat_bindings_boss ON job_chat_bindings(encrypt_boss_id);

CREATE TABLE model_usage_daily (
  usage_date TEXT NOT NULL CHECK(length(usage_date) = 10),
  stage TEXT NOT NULL CHECK(length(trim(stage)) > 0),
  model_name TEXT NOT NULL CHECK(length(trim(model_name)) > 0),
  call_count INTEGER NOT NULL DEFAULT 0 CHECK(call_count >= 0),
  success_count INTEGER NOT NULL DEFAULT 0 CHECK(success_count >= 0),
  failed_count INTEGER NOT NULL DEFAULT 0 CHECK(failed_count >= 0),
  prompt_tokens INTEGER NOT NULL DEFAULT 0 CHECK(prompt_tokens >= 0),
  prompt_cache_hit_tokens INTEGER NOT NULL DEFAULT 0 CHECK(prompt_cache_hit_tokens >= 0),
  prompt_cache_miss_tokens INTEGER NOT NULL DEFAULT 0 CHECK(prompt_cache_miss_tokens >= 0),
  completion_tokens INTEGER NOT NULL DEFAULT 0 CHECK(completion_tokens >= 0),
  total_tokens INTEGER NOT NULL DEFAULT 0 CHECK(total_tokens >= 0),
  reasoning_tokens INTEGER NOT NULL DEFAULT 0 CHECK(reasoning_tokens >= 0),
  updated_at TEXT NOT NULL,
  PRIMARY KEY (usage_date, stage, model_name)
);
CREATE INDEX idx_model_usage_daily_date ON model_usage_daily(usage_date DESC);

CREATE TABLE job_interview_records (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
  round_name TEXT NOT NULL CHECK(length(trim(round_name)) > 0),
  interview_at TEXT,
  resume_version_id TEXT REFERENCES resume_versions(id) ON DELETE RESTRICT,
  notes_text TEXT NOT NULL DEFAULT '',
  external_debrief_text TEXT NOT NULL DEFAULT '',
  exposed_gaps_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(exposed_gaps_json)),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX idx_job_interview_records_job ON job_interview_records(job_id, created_at DESC);

PRAGMA user_version = 14;
"""


class DatabaseSchemaError(RuntimeError):
    pass


def connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=5, isolation_level=None, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


def _tables(connection: sqlite3.Connection) -> set[str]:
    return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def _triggers(connection: sqlite3.Connection) -> set[str]:
    return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}


def _migrate_v12_to_v13(connection: sqlite3.Connection) -> None:
    connection.execute("PRAGMA foreign_keys = OFF")
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """
            CREATE TABLE collection_tasks_v13 (
              id TEXT PRIMARY KEY,
              platform TEXT NOT NULL CHECK(length(trim(platform)) > 0),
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
        connection.execute(
            """
            INSERT INTO collection_tasks_v13(
              id,platform,search_snapshot_json,search_snapshot_sha256,
              settings_snapshot_json,settings_snapshot_sha256,status,stop_reason,
              cursor_json,started_at,finished_at,continued_count,created_at,updated_at
            )
            SELECT
              id,platform,search_snapshot_json,search_snapshot_sha256,
              settings_snapshot_json,settings_snapshot_sha256,status,stop_reason,
              cursor_json,started_at,finished_at,continued_count,created_at,updated_at
            FROM collection_tasks
            """
        )
        connection.execute("DROP TABLE collection_tasks")
        connection.execute("ALTER TABLE collection_tasks_v13 RENAME TO collection_tasks")
        connection.execute(
            "CREATE UNIQUE INDEX idx_collection_tasks_one_active ON collection_tasks(platform) WHERE status IN ('pending','running')"
        )

        connection.execute(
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
        connection.execute(
            """
            INSERT INTO jobs_v13(
              id,platform,stable_job_id,normalized_url,title,company,
              current_detail_version_id,current_preparation_id,availability,
              ingest_mode,dedup_fingerprint,created_at,updated_at
            )
            SELECT
              id,platform,stable_job_id,NULLIF(trim(normalized_url), ''),title,company,
              current_detail_version_id,current_preparation_id,availability,
              'connector',NULL,created_at,updated_at
            FROM jobs
            """
        )
        connection.execute("DROP TABLE jobs")
        connection.execute("ALTER TABLE jobs_v13 RENAME TO jobs")
        connection.execute(
            "CREATE INDEX idx_jobs_dedup_fingerprint ON jobs(dedup_fingerprint) WHERE dedup_fingerprint IS NOT NULL"
        )
        connection.execute(JOBS_INGEST_MODE_TRIGGER_DDL)

        connection.execute(
            """
            CREATE TABLE staged_jobs_v13 (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              platform TEXT NOT NULL CHECK(length(trim(platform)) > 0),
              stable_job_id TEXT NOT NULL,
              normalized_url TEXT CHECK(normalized_url IS NULL OR length(trim(normalized_url)) > 0),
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
        connection.execute(
            """
            INSERT INTO staged_jobs_v13(
              id,platform,stable_job_id,normalized_url,current_card_json,
              current_card_sha256,encounter_count,formal_job_id,created_at,updated_at
            )
            SELECT
              id,platform,stable_job_id,NULLIF(trim(normalized_url), ''),current_card_json,
              current_card_sha256,encounter_count,formal_job_id,created_at,updated_at
            FROM staged_jobs
            """
        )
        connection.execute("DROP TABLE staged_jobs")
        connection.execute("ALTER TABLE staged_jobs_v13 RENAME TO staged_jobs")

        for statement in MODEL_USAGE_DAILY_DDL.split(";"):
            sql = statement.strip()
            if sql:
                connection.execute(sql)

        connection.execute("PRAGMA user_version = 13")
        if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise DatabaseSchemaError("SCHEMA_FOREIGN_KEY_INVALID")
        integrity = connection.execute("PRAGMA integrity_check").fetchone()
        if integrity is None or integrity[0] != "ok":
            raise DatabaseSchemaError("SCHEMA_INTEGRITY_INVALID")
        connection.execute("COMMIT")
    except Exception:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    finally:
        connection.execute("PRAGMA foreign_keys = ON")


def _migrate_v13_to_v14(connection: sqlite3.Connection) -> None:
    connection.execute("PRAGMA foreign_keys = OFF")
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("ALTER TABLE jobs ADD COLUMN city TEXT")
        connection.execute("ALTER TABLE jobs ADD COLUMN salary TEXT")
        connection.execute(
            "ALTER TABLE review_items ADD COLUMN jd_hard_gaps_json TEXT "
            "CHECK(jd_hard_gaps_json IS NULL OR json_valid(jd_hard_gaps_json))"
        )
        connection.execute(
            """
            CREATE TABLE job_followup_status_versions_v14 (
              seq INTEGER PRIMARY KEY AUTOINCREMENT,
              job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
              status TEXT NOT NULL CHECK(status IN ('pending_contact','awaiting_reply','communicating','interviewable','interviewing','offer','rejected','hidden')),
              previous_status TEXT CHECK(previous_status IS NULL OR previous_status IN ('pending_contact','awaiting_reply','communicating','interviewable','interviewing','offer','rejected','hidden')),
              source TEXT NOT NULL CHECK(source IN ('manual','send')),
              note TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL,
              resume_version_id TEXT REFERENCES resume_versions(id) ON DELETE RESTRICT,
              CHECK(status <> 'hidden' OR (previous_status IS NOT NULL AND previous_status <> 'hidden'))
            )
            """
        )
        connection.execute(
            """
            INSERT INTO job_followup_status_versions_v14(
              seq,job_id,status,previous_status,source,note,created_at,resume_version_id
            )
            SELECT
              seq,job_id,status,previous_status,source,note,created_at,NULL
            FROM job_followup_status_versions
            """
        )
        connection.execute("DROP TABLE job_followup_status_versions")
        connection.execute("ALTER TABLE job_followup_status_versions_v14 RENAME TO job_followup_status_versions")
        connection.execute("CREATE INDEX idx_followup_job_seq ON job_followup_status_versions(job_id,seq DESC)")

        for statement in JOB_INTERVIEW_RECORDS_DDL.split(";"):
            sql = statement.strip()
            if sql:
                connection.execute(sql)

        connection.execute("PRAGMA user_version = 14")
        if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise DatabaseSchemaError("SCHEMA_FOREIGN_KEY_INVALID")
        integrity = connection.execute("PRAGMA integrity_check").fetchone()
        if integrity is None or integrity[0] != "ok":
            raise DatabaseSchemaError("SCHEMA_INTEGRITY_INVALID")
        connection.execute("COMMIT")
    except Exception:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    finally:
        connection.execute("PRAGMA foreign_keys = ON")


def _insert_default_policy(connection: sqlite3.Connection) -> None:
    payload = {
        "alternate_weekends_adjustment": 0,
        "bonus_preference_cap": 10,
        "bonus_preference_points": 2,
        "double_day_off_adjustment": 0,
        "full_insurance_housing_fund_adjustment": 0,
        "single_day_off_adjustment": -20,
        "threshold": 65,
        "aggregation_version": "deterministic-sum-v2",
    }
    payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    digest = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
    connection.execute(
        "INSERT INTO scoring_policy_versions(id,schema_version,payload_json,payload_sha256,created_at) VALUES(?,?,?,?,?)",
        ("policy-default-v2", "scoring-policy-v2", payload_json, digest, "2026-09-19T00:00:00+08:00"),
    )


def initialize_database(
    path: Path,
    *legacy_backup_paths: Path | None,
    **legacy_kwargs: object,
) -> None:
    del legacy_backup_paths, legacy_kwargs
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as connection:
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        tables = _tables(connection)
        if version == 0 and not tables:
            try:
                connection.execute("BEGIN IMMEDIATE")
                for statement in SCHEMA_DDL.split(";"):
                    sql = statement.strip()
                    if sql:
                        connection.execute(sql)
                connection.execute(JOBS_INGEST_MODE_TRIGGER_DDL)
                _insert_default_policy(connection)
                if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                    raise DatabaseSchemaError("SCHEMA_FOREIGN_KEY_INVALID")
                connection.execute("COMMIT")
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            tables = _tables(connection)
        else:
            if version == 11 and tables == V11_TABLES:
                try:
                    connection.execute("BEGIN IMMEDIATE")
                    for statement in V11_TO_V12_DDL.split(";"):
                        sql = statement.strip()
                        if sql:
                            connection.execute(sql)
                    connection.execute("PRAGMA user_version = 12")
                    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                        raise DatabaseSchemaError("SCHEMA_FOREIGN_KEY_INVALID")
                    connection.execute("COMMIT")
                except Exception:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                    raise
                version = int(connection.execute("PRAGMA user_version").fetchone()[0])
                tables = _tables(connection)
            if version == 12 and tables == V12_TABLES:
                _migrate_v12_to_v13(connection)
                version = int(connection.execute("PRAGMA user_version").fetchone()[0])
                tables = _tables(connection)
            if version == 13 and tables == V13_TABLES and V13_TRIGGERS.issubset(_triggers(connection)):
                _migrate_v13_to_v14(connection)
                version = int(connection.execute("PRAGMA user_version").fetchone()[0])
                tables = _tables(connection)
        if version != SCHEMA_VERSION or tables != SCHEMA_TABLES or not V13_TRIGGERS.issubset(_triggers(connection)):
            raise DatabaseSchemaError("UNKNOWN_DATABASE_SCHEMA")
        if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise DatabaseSchemaError("FOREIGN_KEYS_DISABLED")


@contextmanager
def transaction(path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.execute("COMMIT")
    except Exception:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()
