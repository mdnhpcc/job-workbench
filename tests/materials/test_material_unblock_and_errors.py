from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.db import connect, transaction
from backend.local_security import ApiProblem, problem_response
from backend.materials.generator import FixtureMaterialAdapter
from backend.materials.repository import MaterialIntegrityError, MaterialRepository
from backend.materials.routes import router as materials_router
from backend.materials.service import MaterialService
from backend.preparation.service import PreparationService
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import JobPreferences, ParentSelection, ResumeSelection
from backend.reviews.contract import validate_review_response
from backend.reviews.input_builder import sha256_text
from backend.reviews.repository import ReviewRepository
from tests.support.review_fixtures import facts, preferences, valid_response
from tests.support.material_fixtures import stage5_database


def _complete_review(path, job_id: int) -> int:
    reviews = ReviewRepository(path)
    batch = reviews.create_batch(mode="fake", job_ids=[job_id], quantity=None, search="")
    item_id = reviews.claim_batch(batch["id"])[0]
    item = reviews.claim_item(item_id)
    source = reviews.validate_frozen_input(item)
    output = valid_response(source)
    result = validate_review_response(output, source)
    assert result.valid and result.normalized is not None
    reviews.complete_success(
        item_id,
        result.normalized,
        invocation_count=1,
        correction_count=0,
        output_sha256=sha256_text(output),
    )
    return item_id


def test_single_job_material_unblocked_after_profile_pref_and_jd_updates(tmp_path):
    path, jobs = stage5_database(tmp_path, 1)
    job_id = jobs[0]
    review_item_id = _complete_review(path, job_id)

    # Update candidate facts + selection
    profiles = ProfileRepository(path)
    updated_facts = facts("v2")
    updated_selection = ResumeSelection(
        projects=[ParentSelection(id="project-v2", fixed=True, fixed_content_ids=["project-item-v2"])],
        fixed_skill_ids=["skill-v2"],
        work_experiences=[ParentSelection(id="work-v2", fixed_content_ids=["work-item-v2"])],
        project_display_count=1,
        project_item_display_count=1,
        skill_display_count=1,
        work_item_display_count=1,
        display_counts_confirmed=True,
    )
    current_fact = profiles.current_fact()
    profiles.publish_fact(updated_facts, updated_selection, {"kind": "manual"}, current_fact["id"])

    # Update job preferences
    current_pref = profiles.current_preference()
    updated_pref = JobPreferences(
        target_directions=["AI 应用后端"],
        salary_range="15K以上",
        hard_limits=["不接受单休"],
        priorities=["Python与FastAPI"],
        ai_assist_enabled=True,
    )
    profiles.save_preference(updated_pref, current_pref["id"])

    # Update job detail & preparation version
    new_raw = (
        "职位描述\nPython 后端工程师（更新版）\n城市：广州\n薪资：18-25K\n"
        "岗位职责\n1. 设计并维护 FastAPI 服务与 SQLite 存储。\n"
        "岗位要求\n1. 熟悉 Python 和自动化测试。\n福利待遇\n双休。\n公司：虚构星河科技000"
    )
    card_meta = {
        "stable_job_id": "fixture-review-000",
        "url": "https://fixture.invalid/fixture-review-000",
        "title": "Python 后端工程师",
        "company": "虚构星河科技000",
        "city": "广州",
        "salary": "18-25K",
        "experience": "3-5年",
        "education": "本科",
        "employment_type": "full_time",
    }
    payload_json, source_hash, metadata_json, metadata_hash = PreparationService._build(new_raw, card_meta)
    with transaction(path) as cx:
        detail_id = int(
            cx.execute(
                "INSERT INTO job_detail_versions(job_id,source_sha256,source_summary_json,qualified_text,acquired_at,created_at) VALUES(?,?,?,?,?,?)",
                (job_id, source_hash, metadata_json, new_raw, "2026-11-27T10:00:00+08:00", "2026-11-27T10:00:00+08:00"),
            ).lastrowid
        )
        prep_id = PreparationService._preparation_id(
            cx, detail_id=detail_id, source_hash=source_hash, metadata_hash=metadata_hash, payload_json=payload_json
        )
        cx.execute(
            "UPDATE jobs SET current_detail_version_id=?,current_preparation_id=? WHERE id=?",
            (detail_id, prep_id, job_id),
        )

    materials = MaterialRepository(path)
    req = materials.create_request(job_id, review_item_id, "")
    assert req["review_item_id"] == review_item_id
    assert req["fact_version_id"] != current_fact["id"]
    assert req["preference_version_id"] != current_pref["id"]
    assert req["detail_version_id"] == detail_id
    assert req["preparation_id"] == prep_id
    frozen = materials.validate_frozen(req)
    assert frozen["candidate_facts"]["skills"][0]["id"] == "skill-v2"


class _DummyRenderer:
    def render(self, request_id, version_id, content, layout):
        return {"pages": []}


def test_material_routes_return_specific_chinese_error_messages(tmp_path):
    path, jobs = stage5_database(tmp_path, 1)
    materials = MaterialRepository(path)
    service = MaterialService(materials, _DummyRenderer(), FixtureMaterialAdapter())
    api = FastAPI()
    api.add_exception_handler(ApiProblem, lambda _, exc: problem_response(exc.code, exc.message, exc.status))
    api.include_router(materials_router)
    api.state.material_service = service
    api.state.adapter_mode = "fixture"

    try:
        with TestClient(api) as client:
            # 1. Invalid review reference
            resp_review = client.post(
                "/api/materials/requests",
                json={"mode": "fake", "job_id": jobs[0], "review_item_id": 99999, "greeting_preference": ""},
            )
            assert resp_review.status_code == 409
            assert resp_review.json()["error"]["code"] == "REVIEW_REFERENCE_INVALID"
            assert "关联的精筛记录不存在" in resp_review.json()["error"]["message"]
            assert "冻结输入不完整或已漂移" not in resp_review.text

            # 2. Missing job / incomplete input
            resp_missing = client.post(
                "/api/materials/requests",
                json={"mode": "fake", "job_id": 99999, "review_item_id": None, "greeting_preference": ""},
            )
            assert resp_missing.status_code == 409
            assert resp_missing.json()["error"]["code"] == "MATERIAL_INPUT_INCOMPLETE"
            assert "尚不完整" in resp_missing.json()["error"]["message"]
            assert "冻结输入不完整或已漂移" not in resp_missing.text

            # 3. Display counts not confirmed
            profiles = ProfileRepository(path)
            current_fact = profiles.current_fact()
            unconfirmed = ResumeSelection(
                projects=[ParentSelection(id="project-v1", fixed=True, fixed_content_ids=["project-item-v1"])],
                fixed_skill_ids=["skill-v1"],
                work_experiences=[ParentSelection(id="work-v1", fixed_content_ids=["work-item-v1"])],
                project_display_count=1,
                project_item_display_count=1,
                skill_display_count=1,
                work_item_display_count=1,
                display_counts_confirmed=False,
            )
            profiles.publish_fact(facts(), unconfirmed, {"kind": "manual"}, current_fact["id"])
            resp_counts = client.post(
                "/api/materials/requests",
                json={"mode": "fake", "job_id": jobs[0], "review_item_id": None, "greeting_preference": ""},
            )
            assert resp_counts.status_code == 409
            assert resp_counts.json()["error"]["code"] == "DISPLAY_COUNTS_NOT_CONFIRMED"
            assert "确认简历页数与各模块展示条目数" in resp_counts.json()["error"]["message"]
            assert "Traceback" not in resp_counts.text
    finally:
        service.shutdown()
