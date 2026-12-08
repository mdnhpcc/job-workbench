from __future__ import annotations

import json
from pathlib import Path

from backend.collection.repository import canonical_json, sha256_text
from backend.db import connect
from backend.preparation.schemas import CLEANING_VERSION, PARSER_VERSION, PAYLOAD_SCHEMA_VERSION, REDACTION_VERSION, SharedPayload


class PreparationDrift(ValueError):
    pass


def load_valid_preparation(path: Path, preparation_id: int, *, expected_source_sha256: str, expected_metadata_sha256: str) -> dict:
    with connect(path) as connection:
        row = connection.execute("SELECT * FROM shared_jd_preparations WHERE id=?", (preparation_id,)).fetchone()
    if row is None:
        raise PreparationDrift("PREPARATION_NOT_FOUND")
    expected = {
        "parser_version": PARSER_VERSION, "cleaning_version": CLEANING_VERSION,
        "redaction_version": REDACTION_VERSION, "schema_version": PAYLOAD_SCHEMA_VERSION,
        "source_sha256": expected_source_sha256, "metadata_sha256": expected_metadata_sha256,
    }
    if any(str(row[key]) != value for key, value in expected.items()):
        raise PreparationDrift("PREPARATION_VERSION_DRIFT")
    payload = SharedPayload.model_validate_json(row["payload_json"]).model_dump(mode="json")
    if sha256_text(canonical_json(payload)) != row["payload_sha256"]:
        raise PreparationDrift("PREPARATION_HASH_DRIFT")
    return payload

