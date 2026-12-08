from __future__ import annotations

import json
import sqlite3

import pytest
from pydantic import ValidationError

from backend.db import SCHEMA_TABLES, SCHEMA_VERSION, initialize_database
from backend.profiles.repository import ProfileRepository, StorageIntegrityError, VersionConflict
from backend.profiles.schemas import CandidateFacts, ResumeSelection, candidate_selection_for_facts, canonical_json, empty_selection, payload_hash
from tests.support.profile_fixtures import facts_at_limits, preferences, text


@pytest.fixture
def repository(tmp_path):
    path = tmp_path / "profiles.sqlite3"
    initialize_database(path)
    return ProfileRepository(path)


def test_initial_schema_has_current_business_tables(tmp_path):
    path = tmp_path / "schema.sqlite3"
    initialize_database(path)
    with sqlite3.connect(path) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        assert tables == set(SCHEMA_TABLES) and len(tables) == 20
        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 0  # connection-local; repository enables it


def test_publish_restarts_and_historical_versions_remain_readable(repository):
    first, first_selection = repository.publish_fact(CandidateFacts(skills=[text("skill", 1)]), empty_selection(), {"kind": "manual"}, None)
    second_payload = CandidateFacts(skills=[text("skill", 1), text("skill", 2)])
    second, _ = repository.publish_fact(second_payload, empty_selection(), {"kind": "manual"}, first["id"])
    reopened = ProfileRepository(repository.database_path)
    assert reopened.current_fact()["id"] == second["id"]
    assert reopened.history("facts", first["id"])["payload"]["skills"][0]["id"] == "skill_1"
    assert first_selection["fact_version_id"] == first["id"]
    assert second["payload_sha256"] == payload_hash(second_payload)
    assert canonical_json(second_payload) == json.dumps(second_payload.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def test_capacity_boundaries_accept_limits_and_reject_plus_one():
    facts = facts_at_limits()
    assert (len(facts.projects), len(facts.projects[0].content), len(facts.skills), len(facts.work_experiences), len(facts.work_experiences[0].content)) == (8, 10, 15, 8, 20)
    cases = [
        {**facts.model_dump(), "projects": facts.model_dump()["projects"] + [facts.model_dump()["projects"][0] | {"id": "project_extra"}]},
        {**facts.model_dump(), "skills": facts.model_dump()["skills"] + [text("skill", 99).model_dump()]},
    ]
    for payload in cases:
        with pytest.raises(ValidationError):
            CandidateFacts.model_validate(payload)
    too_many_items = facts.model_dump()
    too_many_items["projects"][0]["content"].append(text("project_extra_item", 11).model_dump())
    with pytest.raises(ValidationError):
        CandidateFacts.model_validate(too_many_items)
    too_many_work = facts.model_dump()
    too_many_work["work_experiences"].append(too_many_work["work_experiences"][0] | {"id": "work_extra"})
    with pytest.raises(ValidationError):
        CandidateFacts.model_validate(too_many_work)
    too_many_work_items = facts.model_dump()
    too_many_work_items["work_experiences"][0]["content"].append(text("work_extra_item", 21).model_dump())
    with pytest.raises(ValidationError):
        CandidateFacts.model_validate(too_many_work_items)


def test_two_level_selection_does_not_force_parent_fixed(repository):
    facts = facts_at_limits()
    selected = ResumeSelection(
        projects=[{"id": "project_0", "fixed": False, "fixed_content_ids": ["project_0_item_0"]}],
        project_display_count=1, project_item_display_count=1,
    )
    _, saved = repository.publish_fact(facts, selected, {"kind": "manual"}, None)
    assert saved["payload"]["projects"][0]["fixed"] is False
    bad = selected.model_copy(deep=True)
    bad.projects[0].fixed_content_ids = ["unknown"]
    with pytest.raises(ValueError):
        repository.publish_fact(facts, bad, {"kind": "manual"}, repository.current_fact()["id"])


def test_import_reset_marks_every_selectable_fact_as_candidate():
    facts = facts_at_limits()
    selection = candidate_selection_for_facts(facts)
    assert [item.id for item in selection.projects] == [item.id for item in facts.projects]
    assert selection.projects[0].candidate_content_ids == [item.id for item in facts.projects[0].content]
    assert selection.candidate_skill_ids == [item.id for item in facts.skills]
    assert [item.id for item in selection.work_experiences] == [item.id for item in facts.work_experiences]
    assert selection.work_experiences[0].candidate_content_ids == [item.id for item in facts.work_experiences[0].content]
    assert selection.fixed_skill_ids == [] and selection.display_counts_confirmed is False


def test_selection_display_and_fixed_count_boundaries():
    valid = ResumeSelection(
        projects=[{"id": "project_0", "fixed": True, "fixed_content_ids": [f"project_0_item_{i}" for i in range(10)]}],
        fixed_skill_ids=[f"skill_{i}" for i in range(15)],
        work_experiences=[{"id": "work_0", "fixed": True, "fixed_content_ids": [f"work_0_item_{i}" for i in range(20)]}],
        project_display_count=8, project_item_display_count=10, skill_display_count=15, work_item_display_count=20,
        display_counts_confirmed=True,
    )
    assert valid.project_item_display_count == 10
    for change in (
        {"project_display_count": 9}, {"project_item_display_count": 11}, {"skill_display_count": 16}, {"work_item_display_count": 21},
    ):
        with pytest.raises(ValidationError):
            ResumeSelection.model_validate({**valid.model_dump(), **change})
    with pytest.raises(ValidationError):
        ResumeSelection.model_validate({**valid.model_dump(), "project_display_count": 0})


def test_atomic_failure_and_version_conflict_publish_no_partial_state(repository):
    first, _ = repository.publish_fact(CandidateFacts(), empty_selection(), {"kind": "manual"}, None)
    with pytest.raises(RuntimeError, match="INJECTED"):
        repository.publish_fact(CandidateFacts(skills=[text("skill", 1)]), empty_selection(), {"kind": "manual"}, first["id"], inject_failure_after_fact=True)
    assert repository.current_fact()["id"] == first["id"]
    with pytest.raises(VersionConflict):
        repository.publish_fact(CandidateFacts(), empty_selection(), {"kind": "manual"}, "stale")
    assert repository.current_fact()["id"] == first["id"]


def test_preference_is_separate_and_tampered_hash_is_rejected(repository):
    fact, _ = repository.publish_fact(CandidateFacts(), empty_selection(), {"kind": "manual"}, None)
    pref = repository.save_preference(preferences(), None)
    assert pref["payload"]["target_directions"] == ["希望做 Agent"]
    assert repository.current_fact()["id"] == fact["id"]
    with sqlite3.connect(repository.database_path) as connection:
        connection.execute("UPDATE candidate_fact_versions SET payload_sha256=? WHERE id=?", ("0" * 64, fact["id"]))
    with pytest.raises(StorageIntegrityError):
        repository.current_fact()
