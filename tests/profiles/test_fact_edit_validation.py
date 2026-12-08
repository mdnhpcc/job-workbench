"""Synthetic saved-request regressions; no model, PDF extraction, or user runtime."""
from copy import deepcopy
import json
from pathlib import Path
import time

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
import pytest

from backend.app import api_problem_handler, validation_handler
from backend.db import initialize_database
from backend.local_security import ApiProblem, LocalSecurity, LocalSecurityMiddleware
from backend.profiles.imports import ImportManager
from backend.profiles.repository import ProfileRepository
from backend.profiles.routes import router
from backend.profiles.schemas import CandidateFacts, candidate_selection_for_facts
from backend.profiles.service import ProfileService


@pytest.fixture
def serialized():
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "resume_import" / "fact-delete-save.json"
    return json.loads(fixture.read_text(encoding="utf-8"))


@pytest.fixture
def context(tmp_path, serialized):
    database = tmp_path / "runtime" / "synthetic.sqlite3"
    initialize_database(database)
    repo = ProfileRepository(database)
    imports = ImportManager(tmp_path / "imports", tmp_path / "unused-pdftotext.exe")
    preview = {
        "filename": "TEST ONLY synthetic.pdf", "facts": deepcopy(serialized["original"]),
        "classification": "model-direct-v2", "unclassified": [],
        "source": {"kind": "pdf", "sha256": "a" * 64},
        "raw_text": "TEST ONLY PRIVATE_RAW", "model_response": "TEST ONLY PRIVATE_MODEL",
    }
    imports._previews["preview_synthetic_pdf"] = (time.monotonic(), preview)
    app = FastAPI()
    security = LocalSecurity.create()
    app.add_middleware(LocalSecurityMiddleware, security=security)
    app.state.profile_service = ProfileService(repo, imports)
    app.include_router(router)
    app.add_exception_handler(RequestValidationError, validation_handler)
    app.add_exception_handler(ApiProblem, api_problem_handler)
    with TestClient(app, headers={"X-Session-Token": security.session_token, "Origin": "http://testserver"}) as client:
        yield client, repo, imports, preview


def assert_safe_error(response):
    assert response.status_code == 422
    error = response.json()["error"]
    assert set(error) == {"code", "message", "issues"}
    assert error["issues"]
    for issue in error["issues"]:
        assert set(issue) == {"path", "location", "message"}
    for secret in ("PRIVATE", "input", "ctx", "Traceback", "Value error", "raw_text", "model_response"):
        assert secret not in response.text
    return error["issues"]


def test_frontend_serialized_pdf_project_deletion_saves_through_review_and_preserves_history(context, serialized):
    client, repo, imports, preview = context
    original_preview = deepcopy(preview)
    # Shared synthetic request checked against saveFacts by the frontend test.
    request = deepcopy(serialized["request"])
    request.pop("paragraph_replacements", None)
    response = client.post("/api/candidate/facts", json=request)
    assert response.status_code == 200, response.text
    saved = response.json()
    payload = saved["facts"]["payload"]
    assert payload == CandidateFacts.model_validate(request["payload"]).model_dump(mode="json")
    assert [item["id"] for item in payload["projects"]] == ["p2"]
    assert "p1_body" not in payload["presentation"]
    assert payload["presentation"] == request["payload"]["presentation"]
    assert payload["projects"][0] == request["payload"]["projects"][0]
    assert payload["projects"][0]["content"][0]["group_id"] == "p2_g"
    assert saved["selection"]["payload"] == candidate_selection_for_facts(CandidateFacts.model_validate(payload)).model_dump(mode="json")
    assert imports._previews["preview_synthetic_pdf"][1] == original_preview
    assert "PRIVATE" not in response.text
    old = repo.history("facts", saved["facts"]["id"])

    # Existing text-hash rule still drops only the changed text's old binding.
    edited = deepcopy(payload)
    edited["skills"][0]["text"] = "TEST ONLY edited skill"
    second = client.post("/api/candidate/facts", json={
        "payload": edited, "expected_current_fact_version_id": saved["facts"]["id"],
        "selection": saved["selection"]["payload"],
    })
    assert second.status_code == 200, second.text
    styles = second.json()["facts"]["payload"]["presentation"]
    assert styles == {key: value for key, value in payload["presentation"].items() if key != "skill"}
    assert repo.history("facts", saved["facts"]["id"]) == old


def test_empty_required_and_oversized_text_return_multiple_safe_positions_without_publish(context, serialized):
    client, repo, _, _ = context
    payload = deepcopy(serialized["request"]["payload"])
    payload["projects"][0]["name"] = ""
    payload["skills"][0]["text"] = "PRIVATE" * 600
    response = client.post("/api/candidate/facts", json={"payload": payload})
    issues = assert_safe_error(response)
    assert len(issues) == 2
    assert issues[0]["path"] == ["payload", "projects", 0, "name"]
    assert "项目经历 / 第1项 / 项目名称" in issues[0]["location"]
    assert "不能为空" in issues[0]["message"]
    assert issues[1]["path"] == ["payload", "skills", 0, "text"]
    assert "4000" in issues[1]["message"]
    assert repo.current_fact() is None and repo.current_selection() is None


@pytest.mark.parametrize("mutation, expected", [
    ("group", ["payload", "projects", 0, "content", 0, "group_id"]),
    ("standalone_group", ["payload", "skills", 0, "group_id"]),
    ("duplicate_id", ["payload", "skills", 0, "id"]),
    ("invalid_id", ["payload", "skills", 0, "id"]),
    ("capacity", ["payload", "skills"]),
    ("orphan_style", ["payload", "presentation"]),
    ("style_color", ["payload", "presentation", "item", "runs", 0, "color"]),
    ("style_coverage", ["payload", "presentation"]),
    ("style_contiguity", ["payload", "presentation", "item"]),
    ("extra_field", ["payload", "field"]),
])
def test_invalid_references_ids_capacity_and_styles_stay_rejected(context, serialized, mutation, expected):
    client, repo, _, _ = context
    payload = deepcopy(serialized["request"]["payload"])
    if mutation == "group":
        payload["projects"][0]["content"][0]["group_id"] = "PRIVATE_GROUP"
    elif mutation == "standalone_group":
        payload["skills"][0]["group_id"] = "PRIVATE_GROUP"
    elif mutation == "duplicate_id":
        payload["skills"][0]["id"] = payload["certificates"][0]["id"]
    elif mutation == "invalid_id":
        payload["skills"][0]["id"] = "PRIVATE invalid identifier!"
    elif mutation == "capacity":
        payload["skills"] = [{**payload["skills"][0], "id": f"skill_{index}"} for index in range(16)]
    elif mutation == "orphan_style":
        payload = deepcopy(serialized["draft"])
    elif mutation == "style_color":
        payload["presentation"]["PRIVATE_DYNAMIC_KEY"] = payload["presentation"].pop("skill")
        payload["presentation"]["PRIVATE_DYNAMIC_KEY"]["runs"][0]["color"] = "PRIVATE_COLOR"
    elif mutation == "style_coverage":
        payload["presentation"]["skill"]["runs"][0]["end"] -= 1
    elif mutation == "style_contiguity":
        payload["presentation"]["skill"]["runs"][0]["start"] = 1
    else:
        payload["PRIVATE_EXTRA_FIELD"] = "PRIVATE_INPUT"
    response = client.post("/api/candidate/facts", json={"payload": payload})
    issues = assert_safe_error(response)
    assert expected in [issue["path"] for issue in issues]
    if mutation.startswith("style") or mutation == "orphan_style":
        assert "排版" in issues[0]["location"] or "排版" in issues[0]["message"]
    assert repo.current_fact() is None


def test_no_style_save_and_failed_later_save_leave_committed_version_unchanged(context, serialized):
    client, repo, _, _ = context
    payload = deepcopy(serialized["request"]["payload"])
    payload.pop("presentation")
    response = client.post("/api/candidate/facts", json={"payload": payload})
    assert response.status_code == 200
    before = repo.current_fact()
    assert "presentation" not in before["payload"]
    payload["skills"][0]["text"] = ""
    rejected = client.post("/api/candidate/facts", json={"payload": payload, "expected_current_fact_version_id": before["id"]})
    assert_safe_error(rejected)
    assert repo.current_fact() == before


def test_review_confirmation_and_other_endpoint_error_shape_are_unchanged(context, serialized):
    client, repo, _, _ = context
    request = deepcopy(serialized["request"])
    request.pop("paragraph_replacements", None)
    request["review_confirmed"] = False
    assert client.post("/api/candidate/facts", json=request).status_code == 400
    assert repo.current_fact() is None
    response = client.post("/api/candidate/preferences", json={"payload": {"target_directions": 123}})
    assert response.status_code == 422
    assert response.json() == {
        "error": {
            "code": "VALIDATION_ERROR",
            "message": "求职偏好格式无效，请检查后重试。",
            "issues": [{"path": ["payload", "target_directions"], "location": "事实资料 / 目标方向", "message": "求职偏好字段格式无效。"}],
        }
    }
