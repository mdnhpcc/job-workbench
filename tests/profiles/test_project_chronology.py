"""TEST ONLY: chronology uses saved dates, never model order or body guesses."""
from copy import deepcopy
import hashlib
from pathlib import Path

import pytest

from backend.materials.contract import ContractError, ResumeChoice, validate_resume_only
from backend.materials.input_builder import build_resume_model_payload, build_resume_user_message
from backend.materials.materializer import assert_verbatim, materialize_resume
from backend.materials.project_order import normalize_project_order
from backend.materials.prompts import OUTPUT_SCHEMA_VERSION
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import CandidateFacts, ResumeSelection, canonical_json
from tests.support.material_fixtures import stage5_database


def project(identifier, time="", name="TEST ONLY project"):
    return {"id":identifier, "name":name, "role":"TEST ONLY", "time":time,
            "source":{"kind":"manual", "locator":"manual-editor"},
            "content":[{"id":identifier+"a", "text":"TEST ONLY first body 2099-2100", "source":{"kind":"manual", "locator":"manual-editor"}},
                       {"id":identifier+"b", "text":"TEST ONLY second body", "source":{"kind":"manual", "locator":"manual-editor"}}]}


def ids(content):
    return content["source_order"]["project_ids"] if "source_order" in content else [p["id"] for p in content["projects"]]


def ordered(facts, selected=None):
    return normalize_project_order({"projects":deepcopy(selected if selected is not None else list(reversed(facts)))}, {"candidate_facts":{"projects":facts}})


@pytest.mark.parametrize("earlier,later", [
    ("2020-2022", "2021-2023"), ("2022.01-2024.05", "2023/02 - 2024/06"),
    ("2022年1月到2024年5月", "2022年2月 至 2024年5月"),
    ("2024-01-31", "2024-02-01"), ("2024/02/28", "2024/02/29"),
    ("2024.01.02—2024.01.20", "2024年1月3日～2024年1月20日"),
    ("2023", "2024"), ("2024年", "2025年"),
    ("2022-01 - 2024-01-01", "2022-02 - 2024-01-01"),
])
def test_end_then_start_date_descending(earlier, later):
    facts=[project("old",earlier),project("new",later)]
    # Model puts the older one first; source facts are never rewritten.
    before=deepcopy(facts)
    assert ids(ordered(facts,facts)) == ["new","old"]
    assert facts == before


@pytest.mark.parametrize("ongoing", ["2020.01-至今","2020年1月到现在","2020/01 - PRESENT","2020-01 to current","至今","current",
    "2024年1月至今","2024.01至今","2024年1月现在","2024/01 PRESENT","2024-01 current","2024年1月1日至今"])
def test_explicit_ongoing_precedes_completed_without_clock(ongoing):
    facts=[project("done","2099.01-2099.12"),project("active",ongoing)]
    assert ids(ordered(facts,facts)) == ["active","done"]


@pytest.mark.parametrize("title", ["TEST ONLY 项目 (2024年1月至今)","TEST ONLY 项目 (2024.01至今)"])
def test_title_ongoing_without_separator_when_time_empty(title):
    facts=[project("done","2099"),project("active","",title)]
    assert ids(ordered(facts,facts)) == ["active","done"]
    facts[1]["time"]="not a date"
    assert ids(ordered(facts,facts)) == ["done","active"]


def test_ongoing_start_tie_and_unknowns_keep_master_order():
    facts=[project("unknown1"),project("same1","2020-2024"),project("same2","2020-2024"),
           project("unknown2","not a date"),project("active1","2020-至今"),
           project("active2","2021-current"),project("active3","2021-现在")]
    assert ids(ordered(facts)) == ["active2","active3","active1","same1","same2","unknown1","unknown2"]


@pytest.mark.parametrize("invalid", ["2024-13","2024/02/30","2024-01-32","2024年0月","2024-2022","2020/01/01 - 2022/02/01 - 2024/01/01","pending"])
def test_unreliable_time_does_not_fall_back_to_title_or_body(invalid):
    facts=[project("unknown",invalid,"TEST ONLY 2099.01-2100.01"),project("dated","2023")]
    assert ids(ordered(facts,facts)) == ["dated","unknown"]


def test_title_fallback_only_when_time_empty_and_empty_single_cases():
    facts=[project("title","","TEST ONLY (2023.01—2024.01)"),
           project("time","2022","TEST ONLY 2099-2100"),project("body")]
    assert ids(ordered(facts)) == ["title","time","body"]
    assert ids(ordered([])) == []
    assert ids(ordered([facts[0]])) == ["title"]
    assert ordered(facts,[facts[2]])["projects"] == [facts[2]]


def general_request(root):
    from backend.materials.repository import MaterialRepository

    path, jobs = stage5_database(root, 1)
    profiles = ProfileRepository(path)
    current = profiles.current_fact()
    facts = deepcopy(current["payload"])
    facts["projects"] = [project("old", "2020-2021"), project("new", "2022-2024"), project("omit", "2025-2026")]
    selection = ResumeSelection.model_validate({
        "projects": [
            {"id": "old", "fixed": True, "fixed_content_ids": ["olda"], "candidate_content_ids": ["oldb"]},
            {"id": "new", "candidate_content_ids": ["newa", "newb"]},
            {"id": "omit", "candidate_content_ids": ["omita", "omitb"]},
        ],
        "fixed_skill_ids": ["skill-v1"],
        "work_experiences": [{"id": "work-v1", "fixed_content_ids": ["work-item-v1"]}],
        "project_display_count": 2,
        "project_item_display_count": 2,
        "skill_display_count": 1,
        "work_item_display_count": 1,
        "display_counts_confirmed": True,
    })
    profiles.publish_fact(CandidateFacts.model_validate(facts), selection, {}, current["id"])
    repo = MaterialRepository(path)
    return repo, repo.create_request(jobs[0], None, "")


def general_response():
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "project_ids": ["P1", "P2"],
        "project_content_ids": {"P1": ["P1-2", "P1-1"], "P2": ["P2-2", "P2-1"]},
        "skill_ids": ["S1"],
        "work_content_ids": {"W1": ["W1-1"]},
    }


def test_general_selection_fixed_limits_body_and_frozen_unchanged(tmp_path):
    repo, row = general_request(tmp_path)
    frozen = row["frozen_input"]
    before = deepcopy(frozen)
    payload, id_maps = build_resume_model_payload(frozen)
    value = general_response()
    choice, _ = validate_resume_only(canonical_json(value), frozen, id_maps)
    content = materialize_resume(frozen, choice)
    assert ids(content) == ["new", "old"] and set(ids(content)) == set(choice.project_ids)
    assert [x["id"] for x in content["projects"][0]["content"]] == ["newb", "newa"]
    assert [x["id"] for x in content["skills"]] == choice.skill_ids
    assert content["work_experiences"][0]["id"] == "work-v1"
    assert_verbatim(content, frozen)
    assert frozen == before and value == general_response()
    for mutation in ("fixed", "limit", "parent"):
        bad = deepcopy(value)
        if mutation == "fixed":
            bad["project_ids"] = ["P2"]
            bad["project_content_ids"].pop("P1")
        if mutation == "limit":
            bad["project_ids"].append("P3")
            bad["project_content_ids"]["P3"] = ["P3-1"]
            trimmed, _ = validate_resume_only(canonical_json(bad), frozen, id_maps)
            assert trimmed.project_ids == ["old", "new"]
            continue
        if mutation == "parent":
            bad["project_content_ids"]["P2"] = ["P1-1"]
        with pytest.raises(ContractError):
            validate_resume_only(canonical_json(bad), frozen, id_maps)
    assert "current_year_month" in payload["preferences"]
    assert "<resume_selection_input>" in build_resume_user_message(payload)


class MemoryRenderer:
    def __init__(self):
        self.contents = []

    def render(self, request_id, version_id, content, layout):
        self.contents.append(content)
        return {"pages": []}


class StubProvider:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def invoke(self, system, user, correction=None, **kwargs):
        self.calls.append((system, user, correction, kwargs))
        return canonical_json(next(self.responses))


class HistoricalRenderer(MemoryRenderer):
    """Small immutable files exercise the service download path; preview renders real PDF separately."""
    def __init__(self, root):
        super().__init__(); self.root=root; self.files=root

    def render(self, request_id, version_id, content, layout):
        super().render(request_id,version_id,content,layout)
        target=self.files/request_id/version_id; target.mkdir(parents=True)
        records={}
        for kind in ("html","pdf"):
            file=target/("resume."+kind); data=canonical_json(content).encode(); file.write_bytes(data)
            records[kind]={"path":str(file),"bytes":len(data),"sha256":hashlib.sha256(data).hexdigest()}
        return {**records,"pages":[]}

    def verify_artifact(self, artifact, request_id, resume_id):
        for kind in ("html","pdf"):
            record=artifact[kind]; file=Path(record["path"])
            assert file == self.files/request_id/resume_id/("resume."+kind)
            assert len(file.read_bytes()) == record["bytes"]
            assert hashlib.sha256(file.read_bytes()).hexdigest() == record["sha256"]


def test_new_generation_and_local_reflow_normalize_without_mutating_history(tmp_path,monkeypatch):
    from backend.materials.generator import DeepSeekMaterialAdapter
    from backend.materials.service import MaterialService

    repo, row = general_request(tmp_path)
    frozen = deepcopy(row["frozen_input"])
    renderer = HistoricalRenderer(tmp_path / "files")
    greeting_resp = {"schema_version": "job-greeting-v2", "text": "您好，曾负责 Python 项目研发，期望沟通岗位需求？", "evidence_ids": ["S1"]}
    provider = StubProvider([general_response(), greeting_resp])
    service = MaterialService(repo, renderer, DeepSeekMaterialAdapter(provider))
    # This test isolates chronology/history from the independent retention policy.
    monkeypatch.setattr(service, "cleanup_job", lambda job_id: None)
    service._execute(repo.claim_next())
    new = repo.request(row["id"])
    assert new["status"] == "completed" and ids(renderer.contents[0]) == ["new", "old"]
    # Seed a pre-rule historical version through the append-only repository, not the new generator.
    legacy_content = deepcopy(new["resume_versions"][0]["content"])
    legacy_content["projects"].reverse()
    historical = repo.create_request(row["job_id"], None, "")
    assert repo.claim_next()["id"] == historical["id"]
    legacy = repo.publish_resume(historical["id"], legacy_content, renderer.render(historical["id"], "legacy", legacy_content, historical["layout"]), None, version_id="legacy")
    greeting = new["greeting_versions"][-1]
    repo.publish_greeting(historical["id"], legacy["id"], greeting["text"], greeting["evidence_ids"], greeting["review_status"], "fake", None)
    repo.finish(historical["id"], 0)
    assert repo.request(historical["id"])["status"] == "completed"
    old_downloads = {kind: service.download_path(legacy["id"], kind).read_bytes() for kind in ("html", "pdf")}
    monkeypatch.setattr(service, "start", lambda: None)
    local = service.reflow(legacy["id"], legacy["id"], row["layout"])
    service._execute(repo.claim_next())
    done = repo.request(local["id"])
    assert done["status"] == "completed" and done["correction_count"] == 0
    assert ids(done["resume_versions"][0]["content"]) == ["new", "old"]
    assert done["resume_versions"][0]["parent_version_id"] == legacy["id"]
    assert repo.resume(legacy["id"])["content"] == legacy_content
    assert {kind: service.download_path(legacy["id"], kind).read_bytes() for kind in ("html", "pdf")} == old_downloads
    assert repo.request(row["id"])["frozen_input"] == frozen and len(provider.calls) == 2
    assert repo.request(historical["id"])["frozen_input"] == historical["frozen_input"]
