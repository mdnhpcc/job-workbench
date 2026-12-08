from __future__ import annotations

import copy
import json

import pytest

from backend.db import transaction
from backend.materials.contract import ContractError, ResumeChoice, validate_resume_only
from backend.materials.generator import FixtureMaterialAdapter, MaterialInvocation
from backend.materials.input_builder import build_resume_model_payload, build_resume_user_message
from backend.materials.prompts import (
    OUTPUT_SCHEMA_VERSION,
    PROMPT_READABLE_VERSION,
    SYSTEM_PROMPT,
    build_resume_correction_prompt,
    build_resume_system_prompt_for_payload,
    resume_prompt_flags,
)
from backend.materials.repository import MaterialIntegrityError
from backend.materials.service import MaterialService
from backend.profiles.schemas import canonical_json
from backend.reviews.input_builder import sha256_text
from tests.support.material_fixtures import frozen_request


class Responses:
    def __init__(self, values):
        self.values = iter(values)
        self.requests = []

    def generate(self, request):
        self.requests.append(request)
        value = next(self.values)
        if isinstance(value, Exception):
            raise value
        return canonical_json(value)


def setup(tmp_path):
    path, repo, row = frozen_request(tmp_path)
    frozen = row["frozen_input"]
    payload, id_maps = build_resume_model_payload(frozen)
    sys_prompt = build_resume_system_prompt_for_payload(payload)
    usr_msg = build_resume_user_message(payload)
    raw = FixtureMaterialAdapter().generate(
        MaterialInvocation(sys_prompt, usr_msg, payload, flags=resume_prompt_flags(payload), stage="material")
    )
    return path, repo, row, json.loads(raw), id_maps


def test_prompt_contract_and_closed_resume_schema():
    assert PROMPT_READABLE_VERSION == "选材 v2.0"
    assert OUTPUT_SCHEMA_VERSION in SYSTEM_PROMPT
    assert "绝不改写、润色、补写或捏造任何正文汉字" in SYSTEM_PROMPT
    assert set(ResumeChoice.model_fields) == {"project_ids", "project_content_ids", "skill_ids", "work_content_ids"}
    assert all(field.is_required() for field in ResumeChoice.model_fields.values())
    corr = build_resume_correction_prompt(["工作经历 W1 漏选固定必选条目 W1-2"])
    assert "请直接丢弃上一次无效输出" in corr and "W1-2" in corr


@pytest.mark.parametrize("wrong", ["input_shape", "wrong_type"])
def test_specific_errors_trigger_pinpoint_correction_without_draft_echo(tmp_path, wrong):
    _, repo, row, valid, _ = setup(tmp_path)
    bad = copy.deepcopy(valid)
    if wrong == "input_shape":
        bad = {"schema_version": OUTPUT_SCHEMA_VERSION, "extra_field": "PRIVATE-MODEL-SENTINEL"}
    else:
        bad["project_ids"] = "PRIVATE-MODEL-SENTINEL"
    adapter = Responses([bad, valid])
    service = MaterialService(repo, None, adapter)
    resume, tiers, _, count, errors = service._invoke(row["frozen_input"], row["id"])
    assert resume is not None and tiers is None and count == 1 and errors == []
    assert adapter.requests[0].reasoning_effort == "high"
    assert adapter.requests[1].reasoning_effort == "low"
    assert "PRIVATE-MODEL-SENTINEL" not in adapter.requests[1].correction_prompt
    diagnostics = (tmp_path / "materials" / row["id"] / "model-diagnostic-1.json").read_text()
    assert "PRIVATE-MODEL-SENTINEL" not in diagnostics
    assert '"input"' not in diagnostics and '"ctx"' not in diagnostics


def test_two_failures_are_bounded_restart_readable_and_private(tmp_path):
    _, repo, row, valid, _ = setup(tmp_path)
    bad = copy.deepcopy(valid)
    bad["project_content_ids"] = {"PRIVATE-DYNAMIC-KEY": [42]}
    service = MaterialService(repo, None, Responses([bad, bad]))
    resume, tiers, _, count, errors = service._invoke(row["frozen_input"], row["id"])
    assert resume is None and tiers is None and count == 1 and errors
    restarted = MaterialService(repo, None, Responses([]))
    records = sorted((restarted.repository.path.parent.parent / "materials" / row["id"]).glob("*.json"))
    assert len(records) == 2
    for path in records:
        assert path.stat().st_size <= 16384
        text = path.read_text()
        record = json.loads(text)
        assert record["response_sha256"] == sha256_text(canonical_json(bad))
        assert "PRIVATE-DYNAMIC-KEY" not in text and "reasoning_content" not in text


def test_diagnostic_failure_explicit_and_preserves_original_code(tmp_path, monkeypatch):
    _, repo, row, valid, _ = setup(tmp_path)
    service = MaterialService(repo, None, Responses([]))

    def denied(*args, **kwargs):
        raise OSError("PRIVATE-ERROR")

    monkeypatch.setattr("backend.materials.service.guarded_child", denied)
    with pytest.raises(MaterialIntegrityError, match="RESUME_SELECTION_INVALID,MATERIAL_DIAGNOSTIC_WRITE_FAILED"):
        service._diagnostic(row["id"], 1, canonical_json(valid), ContractError(["RESUME_SELECTION_INVALID"]))


@pytest.mark.parametrize("mutation,expected_text", [
    (lambda v: v.update(skill_ids=[]), "S1"),
    (lambda v: v.update(project_content_ids={"P1": ["W1-1"]}), "P1"),
    (lambda v: v.update(skill_ids=["unknown"]), "S1"),
])
def test_strict_id_gates_survive_correction(tmp_path, mutation, expected_text):
    _, repo, row, valid, _ = setup(tmp_path)
    bad = copy.deepcopy(valid)
    mutation(bad)
    adapter = Responses([bad, bad])
    service = MaterialService(repo, None, adapter)
    resume, _, _, _, errors = service._invoke(row["frozen_input"])
    assert resume is None and errors
    assert expected_text in adapter.requests[1].correction_prompt


def test_historical_prompt_drift_read_but_new_generation_rejected(tmp_path):
    path, repo, row, _, _ = setup(tmp_path)
    frozen = copy.deepcopy(row["frozen_input"])
    frozen["system_prompt_sha256"] = "0" * 64
    raw = canonical_json(frozen)
    with transaction(path) as cx:
        cx.execute("UPDATE material_requests SET frozen_input_json=?,frozen_input_sha256=? WHERE id=?", (raw, sha256_text(raw), row["id"]))
    historical = repo.request(row["id"])
    assert repo.validate_frozen(historical, require_current_job=False) == frozen
    with pytest.raises(MaterialIntegrityError, match="MATERIAL_CONTRACT_VERSION_DRIFT"):
        repo.validate_frozen(historical)
    page = tmp_path / "old-page.png"
    page.write_bytes(b"synthetic-page")
    artifact = {"pages": [{"path": str(page), "sha256": sha256_text("synthetic-page")}]}
    version = repo.publish_resume(row["id"], {"education": []}, artifact, None)

    class Reader:
        def verify_artifact(self, stored, request_id, resume_id):
            assert stored == artifact and request_id == row["id"] and resume_id == version["id"]

        def verify_page(self, p, digest):
            assert sha256_text(p.read_text()) == digest
            return p

    assert MaterialService(repo, Reader()).page_path(version["id"], 1) == page
    altered = copy.deepcopy(historical)
    altered["frozen_input"]["candidate_facts"]["skills"][0]["text"] = "drift"
    altered["frozen_input_sha256"] = sha256_text(canonical_json(altered["frozen_input"]))
    with pytest.raises(MaterialIntegrityError, match="FROZEN_PAYLOAD_DRIFT"):
        repo.validate_frozen(altered, require_current_job=False)
    with transaction(path) as cx:
        cx.execute("UPDATE resume_versions SET artifact_json='{}' WHERE id=?", (version["id"],))
    with pytest.raises(MaterialIntegrityError, match="RESUME_VERSION_HASH_DRIFT"):
        MaterialService(repo, Reader()).page_path(version["id"], 1)


def test_first_network_error_never_corrected(tmp_path):
    _, repo, row, _, _ = setup(tmp_path)
    adapter = Responses([RuntimeError("MODEL_TIMEOUT")])
    with pytest.raises(RuntimeError, match="MODEL_TIMEOUT"):
        MaterialService(repo, None, adapter)._invoke(row["frozen_input"])
    assert len(adapter.requests) == 1
