"""TEST ONLY: local version, reference, projection and frozen-history checks."""
from copy import deepcopy
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
import pytest

from backend.app import api_problem_handler, validation_handler
from backend.db import connect
from backend.local_security import ApiProblem
from backend.materials.repository import MaterialIntegrityError, MaterialRepository
from backend.preparation.repository import PreparationDrift
from backend.profiles.imports import ImportManager
from backend.profiles.repository import ProfileRepository, VersionConflict
from backend.profiles.routes import router as profile_router
from backend.profiles.schemas import CandidateFacts, ParentSelection, ResumeSelection, canonical_json, payload_hash
from backend.profiles.service import ProfileService
from backend.reviews.repository import ReviewRepository
from backend.reviews.routes import router as review_router
from backend.reviews.service import ReviewService
from tests.support.review_fixtures import facts, stage4_database
from tests.reviews.test_projection import CountingValidReviewer, run_one
from tests.support.material_fixtures import stage5_database


@pytest.fixture
def profile_context(tmp_path):
    path = stage4_database(tmp_path, 1)
    repository = ProfileRepository(path)
    service = ProfileService(repository, ImportManager(tmp_path / "imports", tmp_path / "unused.exe"))
    value = facts().model_dump(mode="json")
    second = deepcopy(value["projects"][0]); second["id"] = "project-two"; second["content"][0]["id"] = "child-two"
    value["projects"].append(second)
    value["projects"][0]["content"].append({**value["skills"][0], "id": "child-spare"})
    value["skills"].append({**value["skills"][0], "id": "skill-two"})
    selected = ResumeSelection(projects=[ParentSelection(id="project-v1", fixed=True, fixed_content_ids=["project-item-v1"], candidate_content_ids=["child-spare"]), ParentSelection(id="project-two", candidate_content_ids=["child-two"])], work_experiences=[ParentSelection(id="work-v1", fixed_content_ids=["work-item-v1"])], fixed_skill_ids=["skill-v1"], candidate_skill_ids=["skill-two"], project_display_count=2, project_item_display_count=3, skill_display_count=2, work_item_display_count=3, display_counts_confirmed=True)
    saved = service.save_fact(CandidateFacts.model_validate(value), repository.current_fact()["id"], selected, None)
    app = FastAPI(); app.state.profile_service = service; app.include_router(profile_router)
    app.add_exception_handler(RequestValidationError, validation_handler)
    app.add_exception_handler(ApiProblem, api_problem_handler)
    with TestClient(app) as client:
        yield path, repository, service, saved, client


@pytest.mark.parametrize("deleted", ["project", "project_body", "work", "work_body", "skill"])
def test_deletion_only_prunes_matching_saved_references_and_preserves_history(profile_context, deleted):
    _, repo, service, saved, _ = profile_context
    before_fact, before_selection = repo.current_fact(), repo.current_selection()
    payload = deepcopy(before_fact["payload"])
    if deleted == "project": payload["projects"].pop(0)
    elif deleted == "project_body": payload["projects"][0]["content"].pop(0)
    elif deleted == "work": payload["work_experiences"].clear()
    elif deleted == "work_body": payload["work_experiences"][0]["content"].clear()
    else: payload["skills"].pop(0)
    result = service.save_fact(CandidateFacts.model_validate(payload), before_fact["id"], ResumeSelection.model_validate(before_selection["payload"]), None)
    selected = result["selection"]["payload"]
    expected = deepcopy(before_selection["payload"])
    if deleted == "project": expected["projects"].pop(0)
    elif deleted == "project_body": expected["projects"][0]["fixed_content_ids"].clear()
    elif deleted == "work": expected["work_experiences"].clear()
    elif deleted == "work_body": expected["work_experiences"][0]["fixed_content_ids"].clear()
    else: expected["fixed_skill_ids"].clear()
    assert selected == expected
    assert result["facts"]["payload"] == payload
    assert repo.history("facts", before_fact["id"]) == before_fact
    assert repo.history("selections", before_selection["id"]) == before_selection


@pytest.mark.parametrize("case", ["unknown_parent", "cross_parent", "unknown_skill", "deleted_parent_forged_child", "moved_child"])
def test_invalid_references_are_positioned_private_and_atomic_on_both_save_routes(profile_context, case):
    _, repo, _, _, client = profile_context
    before_fact, before_selection = repo.current_fact(), repo.current_selection()
    payload, selected = deepcopy(before_fact["payload"]), deepcopy(before_selection["payload"])
    if case == "unknown_parent": selected["projects"][0]["id"] = "PRIVATE_unknown"
    elif case == "cross_parent": selected["projects"][0]["candidate_content_ids"] = ["child-two"]
    elif case == "unknown_skill": selected["candidate_skill_ids"] = ["PRIVATE_unknown"]
    elif case == "deleted_parent_forged_child":
        payload["projects"].pop(0)
        selected["projects"][0]["candidate_content_ids"] = ["PRIVATE_unknown"]
    else:
        payload["education"].append(payload["projects"][0]["content"].pop(0))
    routes = (
        ("facts", {"payload": payload, "selection": selected, "expected_current_fact_version_id": before_fact["id"]}),
        ("selection", {"payload": selected, "expected_current_fact_version_id": before_fact["id"], "expected_current_selection_version_id": before_selection["id"]}),
    )
    # Moving an ID to another factual section is not a deletion. Selection-only
    # save against the unchanged facts remains valid in this particular case.
    for route, body in routes[:1] if case == "moved_child" else routes:
        response = client.post("/api/candidate/" + route, json=body)
        assert response.status_code == 422, response.text
        issue = response.json()["error"]["issues"][0]
        assert "简历选择" in issue["location"]
        assert ("第1项" in issue["location"]) if case != "unknown_skill" else "技能" in issue["location"]
        assert "PRIVATE" not in response.text and "child-two" not in response.text
        assert repo.current_fact() == before_fact and repo.current_selection() == before_selection


def test_deletion_transaction_failure_and_stale_version_publish_neither_half(profile_context):
    _, repo, _, _, _ = profile_context
    old_fact, old_selection = repo.current_fact(), repo.current_selection()
    payload = deepcopy(old_fact["payload"]); payload["projects"].pop(0)
    selection = ResumeSelection.model_validate(old_selection["payload"])
    with pytest.raises(RuntimeError, match="INJECTED_AFTER_FACT"):
        repo.publish_fact(CandidateFacts.model_validate(payload), selection, {"kind": "manual"}, old_fact["id"], inject_failure_after_fact=True)
    with pytest.raises(VersionConflict):
        repo.publish_fact(CandidateFacts.model_validate(payload), selection, {"kind": "manual"}, "stale")
    assert repo.current_fact() == old_fact and repo.current_selection() == old_selection


def test_detail_http_projects_original_frozen_input_and_keeps_internal_history(tmp_path):
    path = stage4_database(tmp_path, 1)
    repository = ReviewRepository(path)
    result = run_one(ReviewService(repository, CountingValidReviewer()))
    item = result["items"][0]["id"]
    frozen = repository.item_detail(item)
    with connect(path) as cx:
        cx.execute("UPDATE jobs SET title='LATEST PRIVATE TITLE'")
        cx.execute("UPDATE shared_jd_preparations SET parser_version='stage3-parser-v1'")
    app = FastAPI(); app.state.review_service = SimpleNamespace(repository=repository); app.include_router(review_router)
    with TestClient(app) as client:
        response = client.get(f"/api/reviews/items/{item}")
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {"id", "status", "created_at", "finished_at", "input_summary", "review", "historical_projection", "completion_policy"}
    assert data["input_summary"]["job"]["title"] == frozen["frozen_input"]["job"]["title"]
    assert "LATEST PRIVATE TITLE" not in response.text
    for internal in ("frozen_input", "input_sha256", "policy-", "bottom-line:", "fact_version_id", "source_sha256", "prompt_sha256"):
        assert internal not in response.text
    assert data["review"]["bottom_line_checks"][0]["rule"] == "不接受长期驻场"
    assert data["completion_policy"]["threshold"] == 75
    assert repository.item_detail(item)["frozen_input"] == frozen["frozen_input"]


def test_v1_frozen_material_remains_readable_but_current_generation_rejects_old_cache(tmp_path):
    path, jobs = stage5_database(tmp_path, 1)
    repository = MaterialRepository(path)
    # Build an actual legacy-shaped synthetic payload (no optional neutral body)
    # before freezing; keep its stored content hash self-consistent.
    with connect(path) as cx:
        legacy = __import__("json").loads(cx.execute("SELECT payload_json FROM shared_jd_preparations").fetchone()[0])
        legacy.pop("unclassified", None)
        legacy["evidence"] = [item for item in legacy["evidence"] if item["section"] != "unclassified"]
        cx.execute("UPDATE shared_jd_preparations SET payload_json=?,payload_sha256=?", (canonical_json(legacy), payload_hash(legacy)))
    request = repository.create_request(jobs[0], None, "")
    with connect(path) as cx:
        cx.execute("UPDATE shared_jd_preparations SET parser_version='stage3-parser-v1'")
    history = repository.request(request["id"])
    assert "unclassified" not in history["frozen_input"]["jd"]
    assert repository.validate_frozen(history, require_current_job=False) == request["frozen_input"]
    assert repository.history(jobs[0])[0]["frozen_input"] == request["frozen_input"]
    with pytest.raises(PreparationDrift, match="PREPARATION_VERSION_DRIFT"):
        repository.create_request(jobs[0], None, "")
    with connect(path) as cx:
        cx.execute("UPDATE shared_jd_preparations SET metadata_sha256=?", ("0" * 64,))
    with pytest.raises(MaterialIntegrityError, match="FROZEN_DETAIL_DRIFT"):
        repository.validate_frozen(history, require_current_job=False)
