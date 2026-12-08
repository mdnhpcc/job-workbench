from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

from backend.db import connect, transaction
from backend.profiles.schemas import (
    CandidateFacts,
    JobPreferences,
    ResumeSelection,
    canonical_json,
    payload_hash,
    validate_selection_references,
    selection_after_fact_edit,
)


class VersionConflict(RuntimeError):
    pass


class StorageIntegrityError(RuntimeError):
    pass


T = TypeVar("T", bound=BaseModel)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def _decode(row: sqlite3.Row | None, model: type[T]) -> dict[str, Any] | None:
    if row is None:
        return None
    try:
        raw = json.loads(row["payload_json"])
        payload = model.model_validate(raw)
    except Exception as exc:
        raise StorageIntegrityError("STORED_PAYLOAD_INVALID") from exc
    actual = payload_hash(raw)
    if actual != row["payload_sha256"]:
        raise StorageIntegrityError("STORED_PAYLOAD_HASH_MISMATCH")
    result = dict(row)
    result["payload"] = payload.model_dump(mode="json")
    result.pop("payload_json", None)
    return result


class ProfileRepository:
    def __init__(self, database_path: Path):
        self.database_path = database_path

    def _latest(self, table: str) -> sqlite3.Row | None:
        with connect(self.database_path) as connection:
            return connection.execute(f"SELECT * FROM {table} ORDER BY seq DESC LIMIT 1").fetchone()

    def current_fact(self) -> dict[str, Any] | None:
        return _decode(self._latest("candidate_fact_versions"), CandidateFacts)

    def current_preference(self) -> dict[str, Any] | None:
        return _decode(self._latest("job_preference_versions"), JobPreferences)

    def current_selection(self) -> dict[str, Any] | None:
        fact = self.current_fact()
        if fact is None:
            return None
        with connect(self.database_path) as connection:
            row = connection.execute(
                "SELECT * FROM resume_selection_versions WHERE fact_version_id = ? ORDER BY seq DESC LIMIT 1",
                (fact["id"],),
            ).fetchone()
        return _decode(row, ResumeSelection)

    def history(self, kind: str, version_id: str) -> dict[str, Any] | None:
        mapping: dict[str, tuple[str, type[BaseModel]]] = {
            "facts": ("candidate_fact_versions", CandidateFacts),
            "preferences": ("job_preference_versions", JobPreferences),
            "selections": ("resume_selection_versions", ResumeSelection),
        }
        table, model = mapping[kind]
        with connect(self.database_path) as connection:
            row = connection.execute(f"SELECT * FROM {table} WHERE id = ?", (version_id,)).fetchone()
        return _decode(row, model)

    def publish_fact(
        self,
        facts: CandidateFacts,
        selection: ResumeSelection,
        source: dict[str, Any],
        expected_fact_id: str | None,
        *,
        inject_failure_after_fact: bool = False,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        fact_id, selection_id, created = _id("fact"), _id("selection"), _now()
        fact_json = canonical_json(facts)
        source_json = json.dumps(source, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        with transaction(self.database_path) as connection:
            row = connection.execute("SELECT id,payload_json,payload_sha256 FROM candidate_fact_versions ORDER BY seq DESC LIMIT 1").fetchone()
            current = row[0] if row else None
            if current != expected_fact_id:
                raise VersionConflict("VERSION_CONFLICT")
            if row and source.get("kind") in {"manual", "pdf_source"}:
                previous = CandidateFacts.model_validate_json(row["payload_json"])
                if payload_hash(previous) != row["payload_sha256"]:
                    raise StorageIntegrityError("PROFILE_HASH_DRIFT")
                selection = selection_after_fact_edit(previous, facts, selection)
            validate_selection_references(facts, selection)
            selection_json = canonical_json(selection)
            connection.execute(
                "INSERT INTO candidate_fact_versions(id,schema_version,payload_json,payload_sha256,source_json,created_at) VALUES(?,1,?,?,?,?)",
                (fact_id, fact_json, payload_hash(facts), source_json, created),
            )
            if inject_failure_after_fact:
                raise RuntimeError("INJECTED_AFTER_FACT")
            connection.execute(
                "INSERT INTO resume_selection_versions(id,fact_version_id,schema_version,payload_json,payload_sha256,created_at) VALUES(?,?,1,?,?,?)",
                (selection_id, fact_id, selection_json, payload_hash(selection), created),
            )
        return self.history("facts", fact_id), self.history("selections", selection_id)  # type: ignore[return-value]

    def save_preference(self, payload: JobPreferences, expected_id: str | None) -> dict[str, Any]:
        version_id, created = _id("preference"), _now()
        with transaction(self.database_path) as connection:
            row = connection.execute("SELECT id FROM job_preference_versions ORDER BY seq DESC LIMIT 1").fetchone()
            current = row[0] if row else None
            if current != expected_id:
                raise VersionConflict("VERSION_CONFLICT")
            connection.execute(
                "INSERT INTO job_preference_versions(id,schema_version,payload_json,payload_sha256,created_at) VALUES(?,1,?,?,?)",
                (version_id, canonical_json(payload), payload_hash(payload), created),
            )
        return self.history("preferences", version_id)  # type: ignore[return-value]

    def save_selection(
        self,
        payload: ResumeSelection,
        expected_fact_id: str,
        expected_selection_id: str | None,
    ) -> dict[str, Any]:
        version_id, created = _id("selection"), _now()
        with transaction(self.database_path) as connection:
            fact_row = connection.execute("SELECT * FROM candidate_fact_versions ORDER BY seq DESC LIMIT 1").fetchone()
            if fact_row is None or fact_row["id"] != expected_fact_id:
                raise VersionConflict("VERSION_CONFLICT")
            facts = CandidateFacts.model_validate(json.loads(fact_row["payload_json"]))
            if payload_hash(json.loads(fact_row["payload_json"])) != fact_row["payload_sha256"]:
                raise StorageIntegrityError("STORED_PAYLOAD_HASH_MISMATCH")
            latest = connection.execute(
                "SELECT id FROM resume_selection_versions WHERE fact_version_id=? ORDER BY seq DESC LIMIT 1",
                (expected_fact_id,),
            ).fetchone()
            current_selection = latest[0] if latest else None
            if current_selection != expected_selection_id:
                raise VersionConflict("VERSION_CONFLICT")
            validate_selection_references(facts, payload)
            connection.execute(
                "INSERT INTO resume_selection_versions(id,fact_version_id,schema_version,payload_json,payload_sha256,created_at) VALUES(?,?,1,?,?,?)",
                (version_id, expected_fact_id, canonical_json(payload), payload_hash(payload), created),
            )
        return self.history("selections", version_id)  # type: ignore[return-value]
