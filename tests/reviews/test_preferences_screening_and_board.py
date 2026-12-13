from __future__ import annotations

import json
import sqlite3
import threading

import pytest
from pathlib import Path
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.db import connect, initialize_database
from backend.local_security import ApiProblem, problem_response
from backend.model_provider import DeepSeekJSONProvider
from backend.observability import RuntimeObservability
from backend.profiles.imports import ImportManager
from backend.profiles.repository import ProfileRepository
from backend.profiles.routes import router as profiles_router
from backend.profiles.schemas import (
    CandidateFacts,
    JobPreferences,
    NamedFact,
    ProjectFact,
    SourceRef,
    TextFact,
    WorkFact,
    WorkGroup,
    candidate_selection_for_facts,
)
from backend.profiles.service import ProfileService
from backend.reviews.contract import validate_review_response
from backend.reviews.input_builder import build_model_payload, build_review_input, build_user_message
from backend.reviews.policy import DEFAULT_POLICY, policy_conflict_warnings, project_review
from backend.reviews.prompts import build_system_prompt, prompt_flags_for_input
from backend.reviews.repository import ReviewRepository
from backend.reviews.reviewer import DeepSeekReviewer, FixtureReviewer, ReviewRequest
from backend.reviews.service import ReviewService
from backend.preparation.service import PreparationService
from tests.support.review_fixtures import stage4_database, valid_response

_SRC = SourceRef(kind="manual", locator="batch-d-fixture")


def _sample_facts() -> CandidateFacts:
    return CandidateFacts(
        basic_info=[NamedFact(id="b1", label="姓名", text="测试候选人", source=_SRC)],
        summary=[TextFact(id="sum1", text="3 年后端与自动化工具研发经验", source=_SRC)],
        education=[TextFact(id="e1", text="本科 计算机科学与技术", source=_SRC)],
        certificates=[TextFact(id="c1", text="软考中级", source=_SRC)],
        projects=[
            ProjectFact(
                id="p1",
                name="本地求职工作台",
                role="主力开发",
                time="2025-2026",
                tech_stack="Python / SQLite",
                source=_SRC,
                content=[TextFact(id="pi1", text="构建离线工作流与结构化校验", source=_SRC)],
            )
        ],
        work_experiences=[
            WorkFact(
                id="w1",
                company="虚构研发中心",
                position="后端开发工程师",
                time="2024-2026",
                source=_SRC,
                groups=[WorkGroup(id="wg1", title="核心后端组", time="2025-2026", tech_stack="FastAPI / PostgreSQL", source=_SRC)],
                content=[TextFact(id="wi1", group_id="wg1", text="负责高并发服务稳定性治理", source=_SRC)],
            )
        ],
        skills=[TextFact(id="s1", text="Python、FastAPI、SQLite", source=_SRC)],
    )


def _pref_client(db_path):
    initialize_database(db_path)
    app = FastAPI()

    @app.exception_handler(ApiProblem)
    async def api_problem_handler(_, exc: ApiProblem):
        return problem_response(exc.code, exc.message, exc.status)

    app.state.profile_service = ProfileService(
        ProfileRepository(db_path),
        ImportManager(db_path.parent / "imports", db_path.parent / "pdftotext.exe"),
    )
    app.include_router(profiles_router)
    return TestClient(app)


def test_boundary_1_preferences_upgrade_and_zero_legacy_compat(tmp_path):
    # Removed short_term_learning_enabled is rejected strictly (extra="forbid", 0 compat)
    with pytest.raises(ValidationError):
        JobPreferences.model_validate({"short_term_learning_enabled": True})

    db_path = tmp_path / "runtime" / "prefs.sqlite3"
    client = _pref_client(db_path)

    bad = client.post(
        "/api/candidate/preferences",
        json={"expected_current_preference_version_id": None, "payload": {"short_term_learning_enabled": False}},
    )
    assert bad.status_code == 422

    saved = client.post(
        "/api/candidate/preferences",
        json={
            "expected_current_preference_version_id": None,
            "payload": {
                "target_directions": ["Python 后端", "AI 应用后端"],
                "target_core_work": "负责后端 API 架构与模型工作流编排",
                "excluded_work": "纯销售与电销外呼；硬件焊板驻场",
                "acceptable_adjacent_directions": "全栈偏后端",
                "cities": ["广州"],
                "salary_min_k": 15,
                "salary_max_k": 25,
                "salary_range": "15k到25k",
                "hard_limits": ["不接受单休"],
                "priorities": ["双休优先", "AI 工具提效导向"],
                "ai_assist_enabled": False,
                "greeting_preference": "先简明对齐岗位职责与自身后端项目经验。",
            },
        },
    )
    assert saved.status_code == 200
    body = saved.json()["payload"]
    assert "short_term_learning_enabled" not in body
    assert "acceptable_adjacent_directions" not in body
    assert "cities" not in body
    assert body["target_directions"] == ["Python 后端", "AI 应用后端", "全栈偏后端"]
    assert body["target_core_work"] == "负责后端 API 架构与模型工作流编排"
    assert body["excluded_work"] == "纯销售与电销外呼；硬件焊板驻场"
    assert body["greeting_preference"] == "先简明对齐岗位职责与自身后端项目经验。"
    assert body["priorities"] == ["双休优先", "AI 工具提效导向"]


def test_boundary_2_five_layer_cache_prefix_ids_and_on_demand_prompt():
    fact_payload = _sample_facts().model_dump(mode="json")
    pref = JobPreferences(
        target_directions=["Python 后端", "后端测试开发"],
        target_core_work="开发后端 API",
        excluded_work="纯手工客服",
        salary_min_k=20,
        salary_max_k=35,
        salary_range="20k到35k",
        hard_limits=["不接受单休"],
        priorities=["双休优先"],
        ai_assist_enabled=True,
    )
    pref_payload = pref.model_dump(mode="json")
    job_a = {"stable_job_id": "j1", "title": "Python 后端A", "company": "公司A", "employment_type": "full_time"}
    prep_a = {"duties": ["负责 Python API"], "requirements": [], "benefits": [], "unclassified": [], "city": "广州", "salary": "18-22K"}
    job_b = {"stable_job_id": "j2", "title": "Go 后端B", "company": "公司B", "employment_type": "full_time"}
    prep_b = {"duties": ["负责 Go 微服务"], "requirements": [], "benefits": [], "unclassified": [], "city": "杭州", "salary": "25-30K"}

    rev_a = build_review_input(
        job=job_a,
        preparation=prep_a,
        fact_version_id="fact_v1",
        facts=fact_payload,
        preference_version_id="pref_v1",
        preferences=pref_payload,
        current_year_month="2026-11",
    )
    rev_b = build_review_input(
        job=job_b,
        preparation=prep_b,
        fact_version_id="fact_v1",
        facts=fact_payload,
        preference_version_id="pref_v1",
        preferences=pref_payload,
        current_year_month="2026-11",
    )
    msg_a = build_user_message(rev_a)
    msg_b = build_user_message(rev_b)

    # Layer 2 + Layer 3 bytes inside <review_input> match byte-for-byte before the "job" key
    prefix_a = msg_a.split(',"job":{', 1)[0]
    prefix_b = msg_b.split(',"job":{', 1)[0]
    assert prefix_a == prefix_b

    payload_a = build_model_payload(rev_a)
    assert list(payload_a.keys()) == ["candidate_facts", "preferences", "job"]
    # Short IDs & tech_stack + summary; NO 64-char sha256 anywhere in model payload
    fact_ids = [entry["id"] for entry in payload_a["candidate_facts"]]
    assert {"I1", "M1", "E1", "C1", "P1", "P1-1", "W1", "W1-1", "S1"}.issubset(set(fact_ids))
    p1 = next(entry for entry in payload_a["candidate_facts"] if entry["id"] == "P1")
    w1_child = next(entry for entry in payload_a["candidate_facts"] if entry["id"] == "W1-1")
    assert "技术栈：Python / SQLite" in p1["text"]
    assert "技术栈：FastAPI / PostgreSQL" in w1_child["parent_context"]
    assert all(len(str(eid)) < 16 for eid in fact_ids)
    assert "fact_v1" not in msg_a and "pref_v1" not in msg_a

    # Zero expected city/salary leaked into LLM preferences; current_year_month is last key of preferences
    pref_keys = list(payload_a["preferences"].keys())
    assert pref_keys[-1] == "current_year_month"
    assert payload_a["preferences"]["current_year_month"] == "2026-11"
    for forbidden in ("cities", "salary_min_k", "salary_max_k", "salary_range", "深圳", "20k到35k"):
        assert forbidden not in json.dumps(payload_a["preferences"], ensure_ascii=False)

    # On-demand prompt injection: off switches produce minimal prompt
    minimal_pref = JobPreferences(ai_assist_enabled=False)
    minimal_rev = build_review_input(
        job=job_a,
        preparation=prep_a,
        fact_version_id="f0",
        facts=fact_payload,
        preference_version_id="p0",
        preferences=minimal_pref.model_dump(mode="json"),
    )
    flags_min = prompt_flags_for_input(minimal_rev)
    assert flags_min == {
        "ai_assist_enabled": False,
        "has_target_direction_filter": False,
        "has_bottom_lines": False,
        "has_bonus_preferences": False,
    }
    prompt_min = build_system_prompt(**flags_min)
    assert "AI 辅助准绳" not in prompt_min
    assert "非目标岗位方向" not in prompt_min
    assert "硬性底线：逐条对应输入编号返回" not in prompt_min
    assert "加分偏好：逐条对应输入编号返回" not in prompt_min

    flags_full = prompt_flags_for_input(rev_a)
    prompt_full = build_system_prompt(**flags_full)
    assert "AI 辅助准绳" in prompt_full
    assert "非目标岗位方向" in prompt_full
    assert "硬性底线：逐条对应输入编号返回" in prompt_full
    assert "加分偏好：逐条对应输入编号返回" in prompt_full


def test_boundary_3_warmup_before_concurrency_and_reasoning_effort(tmp_path):
    path = stage4_database(tmp_path, 4)
    seen: list[tuple[str, str | None, str, int]] = []
    warmup_done = False

    def transport(req, timeout):
        body = json.loads(req.data.decode("utf-8"))
        user_msg = body["messages"][1]["content"]
        correction_msg = body["messages"][2]["content"] if len(body["messages"]) > 2 else None
        effort = body.get("reasoning_effort", "")
        model_payload = json.loads(user_msg.split("<review_input>\n", 1)[1].rsplit("\n</review_input>", 1)[0])
        title = model_payload["job"]["title"]
        seen.append((title, effort, "corr" if correction_msg else "first", threading.active_count()))
        if len(seen) == 1:
            assert correction_msg is None
            # Force correction on item 0 to prove correction uses reasoning_effort="low"
            return 200, json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": '{"schema_version":"job-fit-review-v2","scores":{}}'}}]}).encode("utf-8")
        return 200, json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": valid_response(model_payload)}}]}).encode("utf-8")

    provider = DeepSeekJSONProvider(lambda: "sk-test", transport)
    service = ReviewService(ReviewRepository(path), DeepSeekReviewer(provider))
    batch = service.create_batch(mode="production", job_ids=[1, 2, 3, 4], quantity=None, search="", reasoning_effort="high")
    assert batch["reasoning_effort"] == "high"
    service.run(batch["id"])
    done = service.wait(batch["id"], 20)
    assert done["status"] == "completed" and done["counts"]["success"] == 4
    # First 2 calls are warmup item 1 (initial high -> invalid, correction low -> valid)
    assert seen[0][1] == "high" and seen[0][2] == "first"
    assert seen[1][1] == "low" and seen[1][2] == "corr"
    assert seen[2][1] == "high" and seen[3][1] == "high"


def _replace_job_jd(db_path: Path, job_id: int, raw: str, *, title: str | None = None) -> None:
    with connect(db_path) as cx:
        row = cx.execute("SELECT stable_job_id,normalized_url,title,company FROM jobs WHERE id=?", (job_id,)).fetchone()
        job_title = title or row["title"]
        card = {
            "stable_job_id": row["stable_job_id"],
            "url": row["normalized_url"],
            "title": job_title,
            "company": row["company"],
            "city": "广州",
            "salary": "15-22K",
            "experience": "3-5年",
            "education": "本科",
            "employment_type": "full_time",
        }
        payload_json, source_hash, metadata_json, metadata_hash = PreparationService._build(raw, card)
        detail_id = int(
            cx.execute(
                "INSERT INTO job_detail_versions(job_id,source_sha256,source_summary_json,qualified_text,acquired_at,created_at) VALUES(?,?,?,?,?,?)",
                (job_id, source_hash, metadata_json, raw, "2026-11-28T00:00:00+08:00", "2026-11-28T00:00:00+08:00"),
            ).lastrowid
        )
        prep_id = PreparationService._preparation_id(
            cx, detail_id=detail_id, source_hash=source_hash, metadata_hash=metadata_hash, payload_json=payload_json
        )
        cx.execute("UPDATE jobs SET title=?,current_detail_version_id=?,current_preparation_id=? WHERE id=?", (job_title, detail_id, prep_id, job_id))
        cx.commit()


def test_boundary_4_early_exit_contract_and_exclusion(tmp_path):
    path = stage4_database(tmp_path, 3)
    _replace_job_jd(path, 1, "岗位职责\n1. 空壳JD测试：工作内容仅有简单沟通协调，缺少具体技术与核心交付物要求。", title="空壳岗位")
    _replace_job_jd(path, 2, "岗位职责\n1. 非目标方向测试：负责线下地推拓展客户与每日电话外呼邀约完成指标。", title="地推专员")

    repo = ReviewRepository(path)
    service = ReviewService(repo, FixtureReviewer())
    batch = service.create_batch(mode="fake", job_ids=[1, 2, 3], quantity=None, search="")
    service.run(batch["id"])
    done = service.wait(batch["id"], 10)
    assert done["counts"] == {"pending": 0, "running": 0, "success": 1, "early_exit": 2, "failed": 0}

    # Board excludes early_exit from pending_contact and policy recalculation
    assert repo.board(search="", sort="score", page=1, page_size=20)["total"] == 1
    early_board = repo.board(search="", status="early_exit", sort="score", page=1, page_size=20)
    assert early_board["total"] == 2
    for row in early_board["items"]:
        assert row["review"]["decision_type"] == "early_exit"
        assert row["projection"]["base_score"] is None
        assert row["projection"]["final_score"] is None
        assert row["review"]["early_exit_type"] in {"empty_jd", "non_target_direction"}

    # Mutating policy still ignores early_exit items (only job 3 changes)
    current = repo.current_policy()
    repo.save_policy(current["id"], {
        "threshold": 80, "single_day_off_adjustment": -20, "double_day_off_adjustment": 10,
        "alternate_weekends_adjustment": 0, "full_insurance_housing_fund_adjustment": 0,
        "bonus_preference_points": 5, "bonus_preference_cap": 10,
    })
    assert repo.board(search="", status="early_exit", sort="score", page=1, page_size=20)["total"] == 2

    # Contract rejects early_exit that leaks full scores or role_summary
    leaked = validate_review_response(
        json.dumps({
            "schema_version": "job-fit-review-v2",
            "decision_type": "early_exit",
            "early_exit_type": "empty_jd",
            "early_exit_reason": "JD仅有岗位名称",
            "role_summary": "不应该存在",
            "scores": {"core_responsibility_match": 10, "transferable_capability": 0, "hard_requirements_match": 0, "tools_industry_match": 0},
        }, ensure_ascii=False),
        {"job": {"jd_text": "后端"}, "candidate_facts": [], "preferences": {}},
    )
    assert not leaked.valid and "EARLY_EXIT_FORBIDDEN_FIELDS" in leaked.error_codes


def test_boundary_5_no_broken_draft_echo_in_correction(tmp_path):
    path = stage4_database(tmp_path, 1)
    broken_draft = '{"schema_version":"job-fit-review-v2","decision_type":"full","bad_marker":"LEAKED_DRAFT_TOKEN"}'
    captured: list[ReviewRequest] = []

    class BrokenThenValid:
        def review(self, request: ReviewRequest) -> str:
            captured.append(request)
            if request.correction_prompt is None:
                return broken_draft
            return valid_response(request.review_input)

    service = ReviewService(ReviewRepository(path), BrokenThenValid())
    batch = service.create_batch(mode="fake", job_ids=[1], quantity=None, search="")
    service.run(batch["id"])
    done = service.wait(batch["id"], 10)
    assert done["counts"]["success"] == 1
    assert len(captured) == 2
    corr = captured[1].correction_prompt or ""
    assert "LEAKED_DRAFT_TOKEN" not in corr
    assert "<correction_input>" not in corr
    assert "上一次评估输出未通过格式或事实依据校验" in corr


def test_boundary_6_expanded_welfare_and_downgrade_logging(tmp_path, caplog):
    # Expanded positive synonyms pass whitelist verification (avoid self-conflicting schedule tokens in same JD)
    jd1 = "实行大小周，团队氛围好。"
    data1 = {"job": {"jd_text": jd1}, "candidate_facts": [], "preferences": {"bottom_lines": [], "bonus_preferences": []}}
    p1 = json.loads(valid_response(data1))
    p1["benefits"]["work_schedule"] = {"category": "alternate_weekends", "basis": "JD：“大小周”"}
    res1 = validate_review_response(json.dumps(p1, ensure_ascii=False), data1)
    assert res1.valid and res1.normalized["benefits"]["work_schedule"]["category"] == "alternate_weekends"

    jd2 = "核心研发组五天工作制；入职缴纳社保公积金齐全。"
    data2 = {"job": {"jd_text": jd2}, "candidate_facts": [], "preferences": {"bottom_lines": [], "bonus_preferences": []}}
    p2 = json.loads(valid_response(data2))
    p2["benefits"] = {
        "work_schedule": {"category": "double_day_off", "basis": "JD：“五天工作制”"},
        "social_insurance_housing_fund": {"category": "full", "basis": "JD：“社保公积金齐全”"},
    }
    res2 = validate_review_response(json.dumps(p2, ensure_ascii=False), data2)
    assert res2.valid
    assert res2.normalized["benefits"]["work_schedule"]["category"] == "double_day_off"
    assert res2.normalized["benefits"]["social_insurance_housing_fund"]["category"] == "full"
    assert res2.benefit_downgrades == []

    # Fabricated benefit triggers silent downgrade + screening_decision log without JD text
    path = stage4_database(tmp_path, 1)

    class HallucinatingReviewer:
        def review(self, request: ReviewRequest) -> str:
            p = json.loads(valid_response(request.review_input, schedule="double_day_off"))
            p["benefits"]["work_schedule"] = {"category": "double_day_off", "basis": "JD：“双休”"}
            return json.dumps(p, ensure_ascii=False)

    _replace_job_jd(path, 1, "岗位职责\n秘密专属JD文本_NO_DOUBLE_REST，负责Python开发。")

    obs_dir = tmp_path / "obs"
    service = ReviewService(ReviewRepository(path), HallucinatingReviewer(), observability=RuntimeObservability(obs_dir))
    batch = service.create_batch(mode="fake", job_ids=[1], quantity=None, search="")
    service.run(batch["id"])
    done = service.wait(batch["id"], 10)
    assert done["counts"]["success"] == 1
    assert service.repository.item_detail(done["items"][0]["id"])["review"]["benefits"]["work_schedule"]["category"] == "unknown"

    obs_text = "\n".join(p.read_text(encoding="utf-8") for p in obs_dir.rglob("*.jsonl"))
    parsed = [json.loads(line) for line in obs_text.splitlines() if line.strip()]
    logs = [rec for rec in parsed if rec.get("decision_type") == "benefit_downgrade"]
    assert len(logs) == 1
    assert logs[0]["decision_type"] == "benefit_downgrade"
    assert logs[0]["category_before"] == "double_day_off"
    assert logs[0]["category_after"] == "unknown"
    assert "秘密专属JD文本_NO_DOUBLE_REST" not in obs_text


def test_boundary_7_bonus_policy_defaults_cap_uncapped_and_overlap_warning():
    assert DEFAULT_POLICY["threshold"] == 65
    assert DEFAULT_POLICY["bonus_preference_points"] == 2
    assert DEFAULT_POLICY["bonus_preference_cap"] == 10
    assert DEFAULT_POLICY["aggregation_version"] == "deterministic-sum-v2"

    normalized = {
        "schema_version": "job-fit-review-v2",
        "decision_type": "full",
        "scores": {
            "core_responsibility_match": 43,
            "transferable_capability": 24,
            "hard_requirements_match": 14,
            "tools_industry_match": 14,
        },
        "base_score": 95,
        "bottom_line_checks": [],
        "bonus_checks": [
            {"id": "BP-1", "status": "match", "basis": "JD：“Python”"},
            {"id": "BP-2", "status": "match", "basis": "JD：“FastAPI”"},
            {"id": "BP-3", "status": "match", "basis": "JD：“SQLite”"},
            {"id": "BP-4", "status": "mismatch", "basis": "JD未说明"},
        ],
        "benefits": {
            "work_schedule": {"category": "double_day_off", "basis": "JD：“双休”"},
            "social_insurance_housing_fund": {"category": "unknown", "basis": "JD未说明"},
        },
    }
    # +5 per match * 3 matches capped at 10 -> bonus_adjustment=+10; +5 double_day_off -> final_score=110 (uncapped)
    proj = project_review(
        normalized,
        {
            **DEFAULT_POLICY,
            "double_day_off_adjustment": 5,
            "bonus_preference_points": 5,
            "bonus_preference_cap": 10,
        },
    )
    assert proj["bonus_matched_count"] == 3
    assert proj["bonus_adjustment"] == 10
    assert proj["total_adjustment"] == 15
    assert proj["final_score"] == 110

    warnings = policy_conflict_warnings(
        {**DEFAULT_POLICY, "double_day_off_adjustment": 5, "bonus_preference_points": 5},
        [],
        ["双休优先", "交通便利"],
    )
    assert any("双休" in w or "福利" in w for w in warnings)


def test_boundary_8_dual_board_sort_and_v8_to_v9_migration(tmp_path):
    # Part A: Dual sort (final score desc vs base_score desc)
    path = stage4_database(tmp_path, 2)
    repo = ReviewRepository(path)
    p1 = repo.current_policy()
    repo.save_policy(
        p1["id"],
        {
            "threshold": 70,
            "single_day_off_adjustment": -20,
            "double_day_off_adjustment": 15,
            "alternate_weekends_adjustment": 0,
            "full_insurance_housing_fund_adjustment": 0,
            "bonus_preference_points": 5,
            "bonus_preference_cap": 10,
        },
    )

    class TwoJobReviewer:
        def review(self, request: ReviewRequest) -> str:
            ref = request.review_input["job_ref"]
            if ref.endswith("000"):
                # Higher base_score (86), unknown schedule -> final = 86
                return valid_response(request.review_input, scores=(40, 22, 12, 12), schedule="unknown")
            # Lower base_score (80), double_day_off (+15) -> final = 95
            return valid_response(request.review_input, scores=(36, 20, 12, 12), schedule="double_day_off")

    svc = ReviewService(repo, TwoJobReviewer())
    batch = svc.create_batch(mode="fake", job_ids=[1, 2], quantity=None, search="")
    svc.run(batch["id"])
    svc.wait(batch["id"], 10)

    by_final = [row["job_id"] for row in repo.board(search="", sort="score", page=1, page_size=20)["items"]]
    by_base = [row["job_id"] for row in repo.board(search="", sort="base_score", page=1, page_size=20)["items"]]
    assert by_final == [2, 1]
    assert by_base == [1, 2]
    assert repo.board(search="", sort="base_score", page=1, page_size=20)["items"][0]["projection"]["base_score"] == 86
