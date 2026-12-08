"""HTTP review projections with synthetic text and local stubs; no model access."""
import base64
from copy import deepcopy
import json

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
import pytest

from backend.db import initialize_database
from backend.local_security import ApiProblem, LocalSecurity, LocalSecurityMiddleware, problem_response
from backend.model_provider import ModelProviderError
from backend.profiles.imports import ImportManager
from backend.profiles.repository import ProfileRepository
from backend.profiles.routes import router
from backend.profiles.schemas import CandidateFacts, JobPreferences, ResumeSelection, canonical_json
from backend.profiles.service import ProfileService


RAW = "TEST ONLY 虚构 RAW_PRIVATE_MARKER complete extracted document"
PENDING = "TEST ONLY 虚构待确认文字，尚未完成的事项。"
FACT = "TEST ONLY 虚构事实正文，参与范围保持原文。"
PUBLIC_PREVIEW_KEYS = {"preview_id", "filename", "facts", "unclassified", "warnings", "classification", "validation_error"}
PUBLIC_FACT_KEYS = {"id", "seq", "schema_version", "payload_sha256", "created_at", "payload"}


def structured_result():
    return {
        "schema_version": "resume-import-v2", "basic_info": [], "summary": [FACT],
        "education": [], "certificates": [], "skills": ["TEST ONLY 虚构技能"],
        "projects": [], "work_experiences": [], "unclassified": [PENDING],
    }


class Stub:
    def __init__(self, raw=None, error=None):
        self.raw = raw if raw is not None else canonical_json(structured_result())
        self.error = error
        self.calls = 0

    def invoke(self, system, user, correction=None):
        self.calls += 1
        assert json.loads(user) == {"schema_version": "resume-import-source-v2", "text": RAW}
        assert correction is None
        if self.error:
            raise self.error
        return self.raw


@pytest.fixture
def review_client(tmp_path, monkeypatch):
    # Use the actual route/service/import/repository chain without the application
    # lifespan, key store, unrelated adapters, or any existing database.
    path = tmp_path / "runtime" / "synthetic.sqlite3"
    initialize_database(path, tmp_path / "backup1.sqlite3", tmp_path / "backup2.sqlite3")
    repo = ProfileRepository(path)
    manager = ImportManager(tmp_path / "imports", tmp_path / "unused-pdftotext.exe", Stub())
    monkeypatch.setattr("backend.profiles.imports.parse_document_with_timeout", lambda suffix, content: (content.decode(), ["line:1"]))
    profile = ProfileService(repo, manager)
    app = FastAPI()
    security = LocalSecurity.create()
    app.add_middleware(LocalSecurityMiddleware, security=security)
    app.state.profile_service = profile
    app.state.adapter_mode = "fixture"
    app.include_router(router)

    @app.exception_handler(ApiProblem)
    async def problem(_: Request, exc: ApiProblem):
        return problem_response(exc.code, exc.message, exc.status)

    @app.exception_handler(RequestValidationError)
    async def validation(_: Request, exc: RequestValidationError):
        capacity = any(error.get("type") in {"too_long", "less_than_equal"} for error in exc.errors())
        return problem_response("CAPACITY_EXCEEDED" if capacity else "VALIDATION_ERROR", "输入超过允许数量或大小。" if capacity else "输入格式不正确，请检查后重试。", 422)

    with TestClient(app, headers={"X-Session-Token": security.session_token, "Origin": "http://testserver"}) as client:
        yield client, profile, manager, repo


def create_preview(client, flow="model", content=RAW):
    encoded = content.encode()
    intent = client.post("/api/candidate/import-intents", json={"filename": "synthetic.md", "size": len(encoded)})
    assert intent.status_code == 200
    response = client.post("/api/candidate/import-previews", json={
        "intent_token": intent.json()["intent_token"], "filename": "synthetic.md",
        "content_base64": base64.b64encode(encoded).decode(), "flow": flow,
    })
    assert response.status_code == 200
    assert set(response.json()) <= PUBLIC_PREVIEW_KEYS
    return response.json()


def assert_no_private_fields(value):
    if isinstance(value, dict):
        assert not {"raw_text", "model_response", "source_json"} & value.keys()
        for item in value.values():
            assert_no_private_fields(item)
    elif isinstance(value, list):
        for item in value:
            assert_no_private_fields(item)


def classify(client, preview_id, consent=True):
    return client.post("/api/candidate/import-model/classify", json={"preview_id": preview_id, "send_resume_text_confirmed": consent})


def save(client, preview, payload=None, confirmed=True, expected=None):
    return client.post("/api/candidate/facts", json={
        "payload": payload if payload is not None else preview["facts"],
        "import_preview_id": preview["preview_id"], "review_confirmed": confirmed,
        "expected_current_fact_version_id": expected,
    })


def test_import_classify_review_save_and_current_keep_internal_evidence(review_client):
    client, profile, manager, repo = review_client
    assert client.get("/api/candidate/current").json() == {"facts": None, "preferences": None, "selection": None}
    preference = repo.save_preference(JobPreferences(target_directions=["TEST ONLY 虚构方向"]), None)
    preview = create_preview(client)
    identifier = preview["preview_id"]
    internal = manager._previews[identifier][1]
    assert internal["raw_text"] == RAW and internal["source"]["kind"] == "md"
    assert preview["classification"] == "awaiting-model-consent" and "source" not in preview
    assert RAW not in canonical_json(preview)
    assert save(client, preview).status_code == 400
    assert classify(client, identifier, False).status_code == 409
    assert manager.model_adapter.calls == 0
    assert internal["classification"] == "awaiting-model-consent"

    response = classify(client, identifier)
    assert response.status_code == 200
    classified = response.json()
    assert set(classified) <= PUBLIC_PREVIEW_KEYS
    assert_no_private_fields(classified)
    assert "source" not in classified and RAW not in response.text and "resume-import-v2" not in response.text
    internal = manager._previews[identifier][1]
    internal_snapshot = deepcopy(internal)
    assert internal["raw_text"] == RAW and internal["model_response"] == manager.model_adapter.raw
    assert classified["unclassified"] == internal["unclassified"]
    assert classified["unclassified"][0]["text"] == PENDING
    assert classified["facts"] == internal["facts"]
    assert classified["facts"]["summary"][0]["text"] == FACT
    source = classified["facts"]["summary"][0]["source"]
    assert source == {"kind": "md", "locator": "file:sha256:" + internal["source"]["sha256"]}
    assert save(client, classified, confirmed=False).status_code == 400
    assert repo.current_fact() is None

    edited = deepcopy(classified["facts"])
    edited["summary"][0]["text"] = "TEST ONLY 虚构用户审核后的正文。"
    edited["summary"][0]["source"] = {"kind": "manual", "locator": "untrusted-editor-value"}
    edited["summary"].append({"id": "manual_pending", "text": PENDING, "source": {"kind": "manual", "locator": "manual-editor"}})
    saved_response = save(client, classified, edited)
    assert saved_response.status_code == 200
    saved = saved_response.json()
    assert_no_private_fields(saved)
    assert set(saved["facts"]) == PUBLIC_FACT_KEYS
    assert RAW not in saved_response.text and "resume-import-v2" not in saved_response.text
    assert saved["facts"]["payload"]["summary"][0]["source"] == source
    assert saved["facts"]["payload"]["summary"][-1]["text"] == PENDING
    assert saved["selection"]["fact_version_id"] == saved["facts"]["id"]
    assert saved["selection"]["payload"]["candidate_skill_ids"] == [edited["skills"][0]["id"]]
    assert saved["selection"]["payload"]["display_counts_confirmed"] is False
    assert manager._previews[identifier][1] == internal_snapshot
    stored = repo.current_fact()
    provenance = json.loads(stored["source_json"])["reviewed_import"]
    assert provenance["raw_text"] == RAW and provenance["model_response"] == manager.model_adapter.raw
    assert provenance["source"] == internal["source"] and provenance["pending_content_reviewed"] == internal["unclassified"]
    assert provenance["review_confirmed"] is True
    current_response = client.get("/api/candidate/current")
    current = current_response.json()
    assert_no_private_fields(current)
    assert current == {**saved, "preferences": preference}
    assert RAW not in current_response.text and "resume-import-v2" not in current_response.text
    # History remains an evidence-bearing endpoint; no global stripping/storage edit.
    assert client.get("/api/candidate/history/facts/" + stored["id"]).json() == stored
    assert repo.current_fact() == stored
    assert save(client, classified, edited).status_code == 409


@pytest.mark.parametrize("failure", ["invalid-json", "provider-bad-json", "timeout", "invalid-fields"])
def test_failed_classification_keeps_state_but_never_returns_model_body(review_client, failure):
    client, _, manager, repo = review_client
    invalid = "TEST ONLY MODEL_PRIVATE_MARKER " + RAW
    if failure == "invalid-json":
        adapter = Stub(raw=invalid)
    elif failure == "provider-bad-json":
        adapter = Stub(error=ModelProviderError("MODEL_BAD_JSON", message_content=invalid))
    elif failure == "timeout":
        adapter = Stub(error=ModelProviderError("MODEL_TIMEOUT"))
    else:
        adapter = Stub(raw=canonical_json({**structured_result(), "summary": invalid}))
    manager.model_adapter = adapter
    preview = create_preview(client)
    response = classify(client, preview["preview_id"])
    assert response.status_code == (409 if failure == "timeout" else 200)
    assert_no_private_fields(response.json())
    assert RAW not in response.text and "MODEL_PRIVATE_MARKER" not in response.text
    internal = manager._previews[preview["preview_id"]][1]
    assert internal["raw_text"] == RAW and internal["source"]["kind"] == "md"
    if failure != "timeout":
        result = response.json()
        assert set(result) <= PUBLIC_PREVIEW_KEYS and "source" not in result
        assert result["classification"] == "model-invalid" and result["validation_error"]
        assert result["warnings"] and internal["model_response"] == (invalid if failure != "invalid-fields" else adapter.raw)
    assert save(client, preview, CandidateFacts().model_dump(mode="json")).status_code == 400
    assert classify(client, preview["preview_id"]).status_code == 409
    assert adapter.calls == 1 and repo.current_fact() is None


def test_capacity_draft_stays_complete_and_requires_edit_before_publish(review_client):
    client, _, manager, repo = review_client
    data = structured_result()
    data["skills"] = [f"TEST ONLY 虚构技能 {index}" for index in range(16)]
    manager.model_adapter = Stub(raw=canonical_json(data))
    preview = create_preview(client)
    response = classify(client, preview["preview_id"])
    assert response.status_code == 200
    draft = response.json()
    assert_no_private_fields(draft)
    assert "source" not in draft and RAW not in response.text and "resume-import-v2" not in response.text
    assert draft["classification"] == "model-direct-v2" and draft["validation_error"] == "IMPORT_DRAFT_INVALID"
    assert len(draft["facts"]["skills"]) == 16 and draft["unclassified"][0]["text"] == PENDING
    assert any("容量" in warning for warning in draft["warnings"])
    internal = deepcopy(manager._previews[preview["preview_id"]][1])
    blocked = save(client, draft)
    assert blocked.status_code == 422 and blocked.json()["error"]["code"] == "CAPACITY_EXCEEDED"
    assert_no_private_fields(blocked.json())
    assert RAW not in blocked.text and repo.current_fact() is None
    edited = deepcopy(draft["facts"])
    edited["skills"] = edited["skills"][:15]
    assert save(client, draft, edited, confirmed=False).status_code == 400
    assert save(client, draft, edited).status_code == 200
    assert manager._previews[preview["preview_id"]][1] == internal
    assert len(internal["facts"]["skills"]) == 16 and internal["model_response"] == manager.model_adapter.raw


def test_general_import_keeps_fact_sources_and_pending_occurrences(review_client):
    client, _, manager, _ = review_client
    preview = create_preview(client, flow="general", content="个人总结\n" + FACT + "\n未知栏目\n" + PENDING)
    internal = manager._previews[preview["preview_id"]][1]
    assert preview["facts"] == internal["facts"] and preview["unclassified"] == internal["unclassified"]
    assert "source" not in preview and "raw_text" not in preview
    assert internal["raw_text"].endswith(PENDING) and internal["source"]["kind"] == "md"
    assert preview["facts"]["summary"][0]["source"]["kind"] == "md"
    assert any(item["text"] == PENDING for item in preview["unclassified"])


def test_current_projection_preserves_editing_payload_without_mutating_service_record(review_client, monkeypatch):
    client, profile, _, repo = review_client
    facts, selection = repo.publish_fact(CandidateFacts(), ResumeSelection(), {"raw_text": RAW}, None)
    record = {"facts": facts, "selection": selection, "preferences": None, "editing_facts": {"TEST ONLY": "synthetic editing payload"}}
    snapshot = deepcopy(record)
    monkeypatch.setattr(profile, "current", lambda: record)
    response = client.get("/api/candidate/current")
    assert response.status_code == 200
    assert_no_private_fields(response.json())
    assert set(response.json()["facts"]) == PUBLIC_FACT_KEYS
    assert response.json()["editing_facts"] == record["editing_facts"]
    assert record == snapshot and "source_json" in record["facts"] and RAW not in response.text
