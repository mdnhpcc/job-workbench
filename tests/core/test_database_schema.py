from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import db
from backend.app import app
from backend.sending.repository import SendRepository
from tests.support.review_fixtures import add_job


EXPECTED_INDEXES = {
    "idx_selection_fact_seq",
    "idx_collection_tasks_one_active",
    "idx_collection_batches_quota",
    "idx_encounters_task_queue",
    "idx_detail_attempts_quota",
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
}


def test_fresh_initialize_database_creates_exact_v11_schema_and_default_policy(tmp_path: Path) -> None:
    db_path = tmp_path / "fresh-v11.sqlite3"
    db.initialize_database(db_path)

    with db.connect(db_path) as cx:
        assert cx.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION == 11
        assert cx.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert cx.execute("PRAGMA foreign_key_check").fetchall() == []
        assert cx.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

        tables = {
            row[0]
            for row in cx.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        }
        assert tables == set(db.SCHEMA_TABLES)
        assert db.V11_TABLES == db.SCHEMA_TABLES
        assert len(tables) == 20

        indexes = {
            row[0]
            for row in cx.execute("SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'")
        }
        assert indexes == EXPECTED_INDEXES

        # Key v11 schema invariants across domains.
        rb_cols = {row[1] for row in cx.execute("PRAGMA table_info(review_batches)")}
        assert {"reasoning_effort", "auto_generate_greetings", "auto_greeting_summary_json"} <= rb_cols

        ri_cols = {row[1] for row in cx.execute("PRAGMA table_info(review_items)")}
        assert {"role_summary", "early_exit_type", "early_exit_reason", "bonus_checks_json"} <= ri_cols

        mr_cols = {row[1] for row in cx.execute("PRAGMA table_info(material_requests)")}
        assert "request_kind" in mr_cols

        st_cols = {row[1]: row for row in cx.execute("PRAGMA table_info(send_tasks)")}
        assert st_cols["resume_version_id"][3] == 0  # nullable for greeting-only sending

        cda_cols = {row[1] for row in cx.execute("PRAGMA table_info(collection_detail_attempts)")}
        assert "promotion_kind" in cda_cols

        jobs_cols = {row[1]: row for row in cx.execute("PRAGMA table_info(jobs)")}
        assert jobs_cols["availability"][4] == "'active'"

        # Partial unique indexes preserve active-row uniqueness constraints.
        partial_sql = {
            row[0]: row[1]
            for row in cx.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='index' AND name IN "
                "('idx_collection_tasks_one_active','idx_review_batches_one_active','idx_material_job_active','idx_send_job_active')"
            )
        }
        assert "WHERE status IN ('pending','running')" in partial_sql["idx_collection_tasks_one_active"]
        assert "WHERE status IN ('pending','running')" in partial_sql["idx_review_batches_one_active"]
        assert "WHERE status IN ('pending','running')" in partial_sql["idx_material_job_active"]
        assert "WHERE status IN ('pending','running','interrupted','needs_review','paused')" in partial_sql["idx_send_job_active"]

        # Default v2 scoring policy seeded on fresh initialization.
        policy = cx.execute("SELECT id, schema_version, payload_json FROM scoring_policy_versions ORDER BY seq DESC LIMIT 1").fetchone()
        assert policy is not None
        assert policy["id"] == "policy-default-v2"
        assert policy["schema_version"] == "scoring-policy-v2"
        payload = json.loads(policy["payload_json"])
        assert payload["aggregation_version"] == "deterministic-sum-v2"
        assert payload["bonus_preference_cap"] == 10
        assert payload["bonus_preference_points"] == 0
        assert payload["threshold"] == 75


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


def test_idempotent_reinit_preserves_existing_v11_data_and_accepts_legacy_args(tmp_path: Path) -> None:
    db_path = tmp_path / "existing-v11.sqlite3"
    db.initialize_database(db_path)
    job_id = add_job(db_path, 7)

    # Re-initializing an existing populated v11 DB with legacy positional/keyword args is a no-op.
    backup_arg = tmp_path / "unused-backup.sqlite3"
    db.initialize_database(db_path, backup_arg, schema10_backup_path=backup_arg)
    assert not backup_arg.exists()

    with db.connect(db_path) as cx:
        assert cx.execute("PRAGMA user_version").fetchone()[0] == 11
        assert cx.execute("SELECT COUNT(*) FROM jobs WHERE id=?", (job_id,)).fetchone()[0] == 1
        assert cx.execute("SELECT COUNT(*) FROM scoring_policy_versions").fetchone()[0] == 1


@pytest.mark.parametrize("legacy_version", [1, 2, 5, 9, 10, 12])
def test_initialize_database_rejects_non_v11_or_corrupted_schema(tmp_path: Path, legacy_version: int) -> None:
    legacy_path = tmp_path / f"legacy-v{legacy_version}.sqlite3"
    db.initialize_database(legacy_path)
    with db.connect(legacy_path) as cx:
        cx.execute(f"PRAGMA user_version = {legacy_version}")

    with pytest.raises(db.DatabaseSchemaError, match="UNKNOWN_DATABASE_SCHEMA"):
        db.initialize_database(legacy_path)


def test_initialize_database_rejects_missing_table_even_at_v11(tmp_path: Path) -> None:
    broken_path = tmp_path / "missing-table-v11.sqlite3"
    db.initialize_database(broken_path)
    with db.connect(broken_path) as cx:
        cx.execute("DROP TABLE job_followup_status_versions")

    with pytest.raises(db.DatabaseSchemaError, match="UNKNOWN_DATABASE_SCHEMA"):
        db.initialize_database(broken_path)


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
