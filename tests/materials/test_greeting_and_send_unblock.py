from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import db
from backend.app import app
from backend.collection.repository import canonical_json
from backend.materials.contract import greeting_review, validate_greeting_only
from backend.materials.generator import FixtureMaterialAdapter
from backend.materials.input_builder import build_greeting_model_payload, build_greeting_user_message
from backend.materials.prompts import (
    build_greeting_correction_prompt,
    build_greeting_system_prompt,
    greeting_prompt_sha256_for_payload,
)
from backend.materials.repository import MaterialRepository
from backend.materials.service import MaterialService
from backend.model_provider import ModelProviderError
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import ParentSelection, ResumeSelection, TextFact, candidate_selection_for_facts
from backend.reviews.repository import ReviewRepository
from backend.reviews.reviewer import FixtureReviewer, ReviewInvocationError
from backend.reviews.service import ReviewService
from backend.sending.repository import SendConflict, SendRepository
from backend.sending.schemas import ApprovalItem
from backend.sending.service import SendService
from tests.support.review_fixtures import SOURCE, add_job, facts, preferences
from tests.support.material_fixtures import stage5_database
from tests.support.sending_fixtures import FakeConnector, FakeRenderer, digest


def _wait_material(repo: MaterialRepository, request_id: str) -> dict:
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        row = repo.request(request_id)
        if row["status"] not in ("pending", "running"):
            return row
        time.sleep(0.02)
    raise AssertionError("material request did not finish in time")


class _PassRenderer:
    root = None

    def render(self, request_id, version_id, content, layout):
        return {"html": {}, "pdf": {}, "pages": []}


class _FailRenderer:
    root = None

    def render(self, request_id, version_id, content, layout):
        raise RuntimeError("RENDER_FAILED")


def test_greeting_v2_five_layer_prompt_and_payload_prefix_cache():
    base_facts = facts()
    base_facts = base_facts.model_copy(
        update={"summary": [TextFact(id="summary-v1", text="5年 Python 与 AI 应用研发经验", source=SOURCE)]}
    )
    proj = base_facts.projects[0].model_copy(
        update={
            "tech_stack": "Python, FastAPI, SQLite",
            "content": [
                base_facts.projects[0].content[0].model_copy(
                    update={"text": "设计并落地本地离线精筛系统"}
                )
            ],
        }
    )
    base_facts = base_facts.model_copy(update={"projects": [proj]})
    frozen_job_a = {
        "greeting_preference": "",
        "candidate_facts": base_facts.model_dump(mode="json"),
        "preferences": {**preferences().model_dump(mode="json"), "greeting_preference": ""},
        "job": {"job_ref": "fixture-1", "title": "AI 应用工程师", "company": "虚构甲"},
        "jd": {"duties": ["负责 Agent 编排"], "requirements": ["熟悉 Python"]},
        "review_context": {
            "conclusion": {
                "role_summary": "偏重 Agent 工程化与后端接口交付",
                "scores": {"core_responsibility_match": 41},
                "base_score": 85,
                "primary_reason": "核心经历高度匹配",
            }
        },
    }
    frozen_job_b = {
        **frozen_job_a,
        "job": {"job_ref": "fixture-2", "title": "后端开发工程师", "company": "虚构乙"},
        "jd": {"duties": ["负责 FastAPI 服务"], "requirements": ["3年以上经验"]},
        "review_context": None,
    }
    payload_a, short_map = build_greeting_model_payload(frozen_job_a, current_year_month="2026-11")
    payload_b, _ = build_greeting_model_payload(frozen_job_b, current_year_month="2026-11")
    assert "cities" not in payload_a["preferences"]
    assert all("salary" not in k for k in payload_a["preferences"])
    assert list(payload_a["preferences"].keys())[-1] == "current_year_month"
    assert payload_a["preferences"]["current_year_month"] == "2026-11"
    assert payload_a["job"]["screening_conclusion"] == {"role_summary": "偏重 Agent 工程化与后端接口交付"}
    assert "primary_reason" not in payload_a["job"]["screening_conclusion"]
    assert "base_score" not in payload_a["job"]["screening_conclusion"]
    assert "screening_conclusion" not in payload_b["job"]
    assert any(entry.get("kind") == "summary" for entry in payload_a["candidate_facts"])
    assert any(entry.get("kind") == "projects" and "技术栈：Python, FastAPI, SQLite" in str(entry.get("text")) for entry in payload_a["candidate_facts"])
    assert "M1" in short_map and "P1-1" in short_map
    assert canonical_json(payload_a["candidate_facts"]) == canonical_json(payload_b["candidate_facts"])
    assert canonical_json(payload_a["preferences"]) == canonical_json(payload_b["preferences"])
    no_pref_prompt = build_greeting_system_prompt(has_greeting_preference=False)
    with_pref_prompt = build_greeting_system_prompt(has_greeting_preference=True)
    assert greeting_prompt_sha256_for_payload(payload_a) == hashlib.sha256(no_pref_prompt.encode("utf-8")).hexdigest()
    assert "当前用户已在 preferences.greeting_preference" not in no_pref_prompt
    assert "当前用户已在 preferences.greeting_preference" in with_pref_prompt
    assert "严禁跨事实强行嫁接" in no_pref_prompt
    assert "一律以用户偏好优先" in no_pref_prompt
    assert "方便深入聊聊岗位吗" in no_pref_prompt
    assert "是否还在招" not in no_pref_prompt
    assert "发份简历供参考" not in no_pref_prompt
    msg_a = build_greeting_user_message(payload_a)
    assert "job_ref" not in msg_a

    pref_payload = {**payload_a, "preferences": {**payload_a["preferences"], "greeting_preference": "优先突出 FastAPI 性能调优"}}
    assert greeting_prompt_sha256_for_payload(pref_payload) == hashlib.sha256(with_pref_prompt.encode("utf-8")).hexdigest()


def test_greeting_v2_invocation_pinpoint_correction_and_blocking(tmp_path):
    path, jobs = stage5_database(tmp_path, 1)
    repo = MaterialRepository(path)

    class _PinpointAdapter:
        def __init__(self, responses: list[str]):
            self.responses = list(responses)
            self.invocations = []

        def generate(self, invocation):
            self.invocations.append(invocation)
            return self.responses.pop(0)

    good_text = "5年Python及Agent实战：曾设计并落地本地离线精筛系统，熟悉FastAPI与SQLite事务开发，方便深入聊聊该岗位吗？"
    bad_first = json.dumps({"schema_version": "job-greeting-v2", "text": "您好，欢迎访问 https://bad-site.example 查看作品并联系微信 abc123，希望能获得面试机会谢谢", "evidence_ids": ["P1-1"]}, ensure_ascii=False)
    valid_second = json.dumps({"schema_version": "job-greeting-v2", "text": good_text, "evidence_ids": ["P1-1", "S1"]}, ensure_ascii=False)

    adapter = _PinpointAdapter([bad_first, valid_second])
    service = MaterialService(repo, _PassRenderer(), adapter)
    req = repo.create_request(jobs[0], None, "", request_kind="greeting")
    assert req["resume_status"] == "skipped"
    try:
        service.start()
        done = _wait_material(repo, req["id"])
        assert done["status"] == "completed"
        assert done["resume_status"] == "skipped"
        assert done["greeting_status"] == "success"
        assert done["greeting_versions"][0]["review_status"] == "ready"
        assert len(adapter.invocations) == 2
        assert adapter.invocations[0].stage == "greeting"
        assert adapter.invocations[0].reasoning_effort == "low"
        assert adapter.invocations[0].thinking_enabled is True
        assert adapter.invocations[1].reasoning_effort == "low"
        assert "bad-site.example" not in (adapter.invocations[1].correction_prompt or "")
        assert "未经用户提供的网址外链" in (adapter.invocations[1].correction_prompt or "")

        # regenerate_greeting also uses standalone _invoke_greeting
        adapter.responses.append(json.dumps({"schema_version": "job-greeting-v2", "text": "简短Python实战招呼语，方便沟通吗？", "evidence_ids": ["P1-1"]}, ensure_ascii=False))
        regen = service.regenerate_greeting(req["id"], None, done["greeting_versions"][0]["id"])
        assert regen["review_status"] == "ready"
        assert adapter.invocations[-1].stage == "greeting"
    finally:
        service.shutdown()

    # Soft review vs hard block validation
    assert greeting_review(good_text) == ("ready", [])
    assert greeting_review("简短Python实战招呼语")[1] == ["LENGTH_OUTSIDE_SUGGESTION"]
    assert greeting_review("您好，欢迎访问 https://bad-site.example")[0] == "needs_edit"
    with pytest.raises(Exception):
        validate_greeting_only(json.dumps({"schema_version": "job-greeting-v2", "text": "一。二。三。四。五。", "evidence_ids": ["P1-1"]}, ensure_ascii=False), facts().model_dump(mode="json"), {"P1-1": "project-item-v1"})

    corr = build_greeting_correction_prompt(["GREETING_FORBIDDEN_PHRASE"])
    assert "GREETING_FORBIDDEN_PHRASE" in corr


def test_decoupled_request_kind_greeting_skips_resume_preconditions(tmp_path):
    path = tmp_path / "db" / "decoupled.sqlite3"
    db.initialize_database(path)
    profile = ProfileRepository(path)
    fact = facts()
    # display_counts_confirmed=False & empty tech stack
    sel = ResumeSelection(
        projects=[ParentSelection(id="project-v1")],
        work_experiences=[ParentSelection(id="work-v1")],
        display_counts_confirmed=False,
    )
    published, _ = profile.publish_fact(fact, sel, {"kind": "manual"}, None)
    profile.save_preference(preferences(), None)
    job_id = add_job(path, 0)
    repo = MaterialRepository(path)

    # Full resume request still blocks on unconfirmed display counts
    with pytest.raises(Exception, match="DISPLAY_COUNTS_NOT_CONFIRMED"):
        repo.create_request(job_id, None, "", request_kind="resume")

    # Standalone greeting request succeeds cleanly without resume confirmations!
    req_g = repo.create_request(job_id, None, "", request_kind="greeting")
    assert req_g["resume_status"] == "skipped"
    service = MaterialService(repo, _PassRenderer(), FixtureMaterialAdapter())
    try:
        service.start()
        done_g = _wait_material(repo, req_g["id"])
        assert done_g["status"] == "completed"
        assert done_g["resume_status"] == "skipped"
        assert done_g["greeting_status"] == "success"
        assert done_g["resume_versions"] == [] and len(done_g["greeting_versions"]) == 1
    finally:
        service.shutdown()

    # Now confirm display counts + tech stack and verify 'resume' request_kind skips greeting
    confirmed_sel = ResumeSelection(
        projects=[ParentSelection(id="project-v1", fixed=True, fixed_content_ids=["project-item-v1"])],
        fixed_skill_ids=["skill-v1"],
        work_experiences=[ParentSelection(id="work-v1", fixed_content_ids=["work-item-v1"])],
        project_display_count=1,
        project_item_display_count=1,
        skill_display_count=1,
        work_item_display_count=1,
        display_counts_confirmed=True,
    )
    profile.publish_fact(fact, confirmed_sel, {"kind": "manual"}, published["id"])
    req_r = repo.create_request(job_id, None, "", request_kind="resume")
    assert req_r["greeting_status"] == "skipped"
    service2 = MaterialService(repo, _PassRenderer(), FixtureMaterialAdapter())
    try:
        service2.start()
        done_r = _wait_material(repo, req_r["id"])
        assert done_r["status"] == "completed"
        assert done_r["resume_status"] == "success"
        assert done_r["greeting_status"] == "skipped"
        assert len(done_r["resume_versions"]) == 1 and done_r["greeting_versions"] == []
    finally:
        service2.shutdown()


def test_two_phase_screening_auto_greeting_and_opt_out(tmp_path):
    path, jobs = stage5_database(tmp_path, 3)
    # Job 2 already has a fresh ready greeting -> Phase 2 must skip it!
    mat_repo = MaterialRepository(path)
    pre_req = mat_repo.create_request(jobs[2], None, "", request_kind="greeting")
    with db.transaction(path) as cx:
        cx.execute("UPDATE material_requests SET status='running' WHERE id=?", (pre_req["id"],))
    mat_repo.publish_greeting(
        pre_req["id"],
        None,
        "您好，我已经针对该后端与平台研发岗位整理好对应项目实战经历，具备完整落地及协作交付能力，期望能与您约时间详细交流一下！",
        ["project-item-v1"],
        "ready",
        "fake",
        None,
    )
    mat_repo.finish(pre_req["id"], 0)

    class _MixedReviewer:
        def __init__(self, mode: str = "mixed"):
            self.mode = mode

        def review(self, request):
            if self.mode == "systemic":
                raise ReviewInvocationError("MODEL_KEY_UNAVAILABLE", stop_batch=True, retryable=False, error_category="systemic")
            job_ref = str(request.review_input.get("job_ref") or "")
            if job_ref.endswith("001"):
                return json.dumps({
                    "schema_version": "job-fit-review-output-v1",
                    "decision_type": "early_exit",
                    "early_exit_type": "non_target_direction",
                    "early_exit_reason": "测试早退岗位",
                    "base_score": None,
                }, ensure_ascii=False)
            return FixtureReviewer().review(request)

    rev_repo = ReviewRepository(path)
    mat_svc = MaterialService(mat_repo, _PassRenderer(), FixtureMaterialAdapter())
    rev_svc = ReviewService(rev_repo, _MixedReviewer("mixed"), material_service=mat_svc)

    # Default auto_generate_greetings=True
    batch = rev_svc.create_batch(mode="fake", job_ids=jobs, quantity=None, search="", auto_generate_greetings=True)
    assert batch["auto_generate_greetings"] is True
    rev_svc.run(batch["id"])
    done = rev_svc.wait(batch["id"])
    assert done["status"] == "completed"
    summary = done["auto_greeting_summary"]
    assert summary is not None and summary["enabled"] is True and summary["status"] == "completed"
    # Jobs 0 and 2 pass (eligible=2), Job 1 is early_exit (excluded).
    # Job 2 already has fresh ready greeting -> skipped_existing_count == 1, triggered_count == 1, success_count == 1!
    assert summary["eligible_count"] == 2
    assert summary["skipped_existing_count"] == 1
    assert summary["triggered_count"] == 1
    assert summary["success_count"] == 1
    assert mat_repo.latest_greeting_for_job(jobs[0]) is not None
    assert mat_repo.latest_greeting_for_job(jobs[1]) is None

    # Re-screen with auto_generate_greetings=False
    batch_off = rev_svc.create_batch(mode="fake", job_ids=[jobs[0]], quantity=None, search="", auto_generate_greetings=False)
    rev_svc.run(batch_off["id"])
    done_off = rev_svc.wait(batch_off["id"])
    assert done_off["auto_greeting_summary"]["status"] == "disabled"
    assert done_off["auto_greeting_summary"]["enabled"] is False

    # Systemic stop cancels Phase 2
    rev_sys = ReviewService(rev_repo, _MixedReviewer("systemic"), material_service=mat_svc)
    batch_sys = rev_sys.create_batch(mode="fake", job_ids=[jobs[0]], quantity=None, search="", auto_generate_greetings=True)
    rev_sys.run(batch_sys["id"])
    done_sys = rev_sys.wait(batch_sys["id"])
    assert done_sys["status"] == "failed"
    assert done_sys["auto_greeting_summary"]["status"] == "cancelled"


def test_sending_unblock_text_only_and_cross_request_pairing(tmp_path, monkeypatch):
    path, jobs = stage5_database(tmp_path, 2)
    mat_repo = MaterialRepository(path)

    # Job 0: greeting-only (no customized resume!)
    req_g0 = mat_repo.create_request(jobs[0], None, "", request_kind="greeting")
    with db.transaction(path) as cx:
        cx.execute("UPDATE material_requests SET status='running' WHERE id=?", (req_g0["id"],))
    greeting_0 = mat_repo.publish_greeting(
        req_g0["id"],
        None,
        "您好，我对贵司后端与平台工程方向非常感兴趣，具备扎实的 Python 与 SQLite 实践经验，期待沟通！",
        ["project-item-v1"],
        "ready",
        "fake",
        None,
    )
    mat_repo.finish(req_g0["id"], 0)

    # Schema rejects send_images=True without resume_version_id
    with pytest.raises(Exception, match="RESUME_VERSION_REQUIRED_FOR_IMAGES"):
        ApprovalItem(job_id=jobs[0], resume_version_id=None, greeting_version_id=greeting_0["id"], send_images=True)

    connector = FakeConnector()
    send_repo = SendRepository(path)
    send_svc = SendService(send_repo, FakeRenderer(), connector, threading.Lock())

    # Text-only send succeeds without any resume!
    tasks = send_svc.approve("approval-textonly1", [
        {"job_id": jobs[0], "resume_version_id": None, "greeting_version_id": greeting_0["id"], "send_images": False}
    ])
    assert tasks[0]["snapshot"]["resume_version_id"] is None
    assert [step["kind"] for step in tasks[0]["steps"]] == ["text"]
    ran = send_svc.run_batch("approval-textonly1")
    assert ran[0]["status"] == "sent"
    assert connector.calls == [(jobs[0], "text", greeting_0["text"])]

    # Duplicate text-only send still blocked!
    with pytest.raises(SendConflict, match="VERSION_PAIR_ALREADY_SENT"):
        send_svc.approve("approval-textonly2", [
            {"job_id": jobs[0], "resume_version_id": None, "greeting_version_id": greeting_0["id"], "send_images": False}
        ])

    # Job 1: cross-request pairing! Greeting from Request A, Resume from Request B!
    req_g1 = mat_repo.create_request(jobs[1], None, "", request_kind="greeting")
    with db.transaction(path) as cx:
        cx.execute("UPDATE material_requests SET status='running' WHERE id=?", (req_g1["id"],))
    greeting_1 = mat_repo.publish_greeting(
        req_g1["id"],
        None,
        "您好，我做过完整的离线工作台后端与数据流水线项目，非常契合贵司研发职责，期望沟通！",
        ["project-item-v1"],
        "ready",
        "fake",
        None,
    )
    mat_repo.finish(req_g1["id"], 0)

    req_r1 = mat_repo.create_request(jobs[1], None, "", request_kind="resume")
    img_file = tmp_path / "page1.png"
    img_file.write_bytes(b"synthetic-page-1")
    artifact = {"html": {}, "pdf": {}, "pages": [{"page": 1, "path": str(img_file), "bytes": img_file.stat().st_size, "sha256": digest(img_file)}]}
    with db.transaction(path) as cx:
        cx.execute("UPDATE material_requests SET status='running' WHERE id=?", (req_r1["id"],))
    resume_1 = mat_repo.publish_resume(req_r1["id"], {}, artifact, None)
    mat_repo.finish(req_r1["id"], 0)

    # Cross-job mismatch MUST still fail!
    with pytest.raises(SendConflict, match="VERSION_JOB_MISMATCH"):
        send_svc.approve("approval-crossjob", [
            {"job_id": jobs[1], "resume_version_id": resume_1["id"], "greeting_version_id": greeting_0["id"], "send_images": True}
        ])

    # Same job cross-request approve + send succeeds with image + text!
    tasks_1 = send_svc.approve("approval-crossreq1", [
        {"job_id": jobs[1], "resume_version_id": resume_1["id"], "greeting_version_id": greeting_1["id"], "send_images": True}
    ])
    assert [step["kind"] for step in tasks_1[0]["steps"]] == ["image", "text"]
    ran_1 = send_svc.run_batch("approval-crossreq1")
    assert ran_1[0]["status"] == "sent"
    assert [kind for _, kind, _ in connector.calls[-2:]] == ["image", "text"]

    # Check FastAPI lifespan wiring (app.state.review_service.material_service is wired)
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(tmp_path / "api-rt"))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "fixture")
    with TestClient(app) as client:
        assert app.state.review_service.material_service is app.state.material_service
        assert client.get("/api/reviews/config").status_code == 200


def test_warmup_circuit_break_cleans_remaining_and_regen_uses_service_mode(tmp_path):
    path, jobs = stage5_database(tmp_path, 3)
    repo = MaterialRepository(path)

    class _WarmupBreakAdapter:
        def __init__(self):
            self.calls = 0

        def generate(self, invocation):
            self.calls += 1
            raise ModelProviderError("MODEL_KEY_UNAVAILABLE", retryable=False, stop_batch=True, error_category="systemic")

    svc_break = MaterialService(repo, _PassRenderer(), _WarmupBreakAdapter())
    summary = svc_break.run_greeting_batch_sync(jobs, mode="fake")
    assert summary["triggered_count"] == 3
    assert summary["failed_count"] == 3
    assert summary["stop_reason"] == "MODEL_KEY_UNAVAILABLE"
    with db.connect(path) as cx:
        statuses = [row[0] for row in cx.execute("SELECT status FROM material_requests ORDER BY seq")]
    assert statuses == ["failed", "failed", "failed"]
    # None of jobs[1:] should stay stuck in 'running' / blocked by idx_material_job_active.
    followup_req = repo.create_request(jobs[2], None, "", request_kind="greeting")
    assert followup_req["resume_status"] == "skipped"

    # regenerate_greeting should reflect service.mode == 'production' even on a prior 'fake' request.
    prod_svc = MaterialService(repo, _PassRenderer(), FixtureMaterialAdapter(), mode="production")
    with db.transaction(path) as cx:
        cx.execute("UPDATE material_requests SET status='running' WHERE id=?", (followup_req["id"],))
    g1 = repo.publish_greeting(
        followup_req["id"],
        None,
        "5年Python与SQLite实战经验，独立完成过离线系统与工程交付，方便聊聊该岗位需求吗？",
        ["project-item-v1"],
        "ready",
        "fake",
        None,
    )
    repo.finish(followup_req["id"], 0)
    regen = prod_svc.regenerate_greeting(followup_req["id"], None, g1["id"])
    assert regen["source"] == "model"


def test_greeting_allows_user_supplied_github_url_and_blocks_fabricated_url():
    from backend.materials.contract import extract_user_allowed_urls, greeting_safety_issues

    base_facts = facts().model_dump(mode="json")
    frozen = {
        "greeting_preference": "可附带我的开源作品 https://github.com/mdnhpcc/job-workbench 供参考",
        "candidate_facts": base_facts,
        "preferences": {"greeting_preference": "可附带我的开源作品 https://github.com/mdnhpcc/job-workbench 供参考"},
    }
    allowed = extract_user_allowed_urls(frozen)
    assert "github.com/mdnhpcc/job-workbench" in allowed

    # User-supplied URL (both bare domain/path and https:// form) is allowed
    ok_bare = "有Python与SQLite全栈开发经验，做过离线流程调试与测试，开源项目见 github.com/mdnhpcc/job-workbench，方便深入聊聊岗位吗？"
    ok_https = "有Python与SQLite全栈开发经验，做过离线流程调试与测试，开源项目见 https://github.com/mdnhpcc/job-workbench ，方便深入聊聊岗位吗？"
    assert greeting_safety_issues(ok_bare, allowed_urls=allowed) == []
    assert greeting_safety_issues(ok_https, allowed_urls=allowed) == []
    assert greeting_review(ok_bare, allowed_urls=allowed)[0] == "ready"
    validated = validate_greeting_only(
        json.dumps({"schema_version": "job-greeting-v2", "text": ok_bare, "evidence_ids": ["P1-1"]}, ensure_ascii=False),
        frozen,
        {"P1-1": "project-item-v1"},
    )
    assert "github.com/mdnhpcc/job-workbench" in validated.text

    # Model-fabricated unauthorized URL is still blocked
    bad_url = "有Python与SQLite全栈开发经验，欢迎访问 https://fabricated-site.example 查看更多，方便深入聊聊岗位吗？"
    issues = greeting_safety_issues(bad_url, allowed_urls=allowed)
    assert any(code == "GREETING_URL_FORBIDDEN" for code, _ in issues)
    assert greeting_review(bad_url, allowed_urls=allowed)[0] == "needs_edit"

    # Off-platform contacts remain strictly forbidden even with allowed URLs
    bad_contact = "有Python与SQLite全栈开发经验，微信 abc123456，项目见 github.com/mdnhpcc/job-workbench，方便深入聊聊岗位吗？"
    contact_issues = greeting_safety_issues(bad_contact, allowed_urls=allowed)
    assert any(code == "GREETING_CONTACT_FORBIDDEN" for code, _ in contact_issues)


def test_regenerate_greeting_uses_latest_facts_and_drops_stale_review_reason(tmp_path):
    from backend.materials.repository import MaterialIntegrityError
    from backend.profiles.schemas import candidate_selection_for_facts

    path, jobs = stage5_database(tmp_path, 1)
    repo = MaterialRepository(path)
    profile = ProfileRepository(path)

    # Seed an old fact v1 containing a legacy metric "推荐准确率约90%"
    old_facts = facts("v1")
    old_facts = old_facts.model_copy(
        update={
            "projects": [
                old_facts.projects[0].model_copy(
                    update={
                        "content": [
                            old_facts.projects[0].content[0].model_copy(
                                update={"text": "实现Python离线精筛工作流，真实分组测试推荐准确率约90%"}
                            )
                        ]
                    }
                )
            ]
        }
    )
    cur_fact_id, _ = repo.latest_profile_version_ids()
    fact_v1, _ = profile.publish_fact(old_facts, candidate_selection_for_facts(old_facts), {"kind": "manual"}, cur_fact_id)

    # Create a greeting request under old fact v1 and publish an initial greeting
    old_req = repo.create_request(jobs[0], None, "", request_kind="greeting")
    with db.transaction(path) as cx:
        cx.execute("UPDATE material_requests SET status='running' WHERE id=?", (old_req["id"],))
    old_greeting = repo.publish_greeting(
        old_req["id"],
        None,
        "做过Python离线精筛工作流，真实分组测试推荐准确率约90%，方便深入聊聊岗位吗？",
        ["project-item-v1"],
        "ready",
        "fake",
        None,
    )
    repo.finish(old_req["id"], 0)

    # Now update candidate facts to v2 removing "90%" completely
    new_facts = facts("v2")
    new_facts = new_facts.model_copy(
        update={
            "projects": [
                new_facts.projects[0].model_copy(
                    update={
                        "content": [
                            new_facts.projects[0].content[0].model_copy(
                                update={"text": "独立开发FastAPI与Vue全栈工作台，支持结构化校验与离线测试"}
                            )
                        ]
                    }
                )
            ]
        }
    )
    fact_v2, _ = profile.publish_fact(new_facts, candidate_selection_for_facts(new_facts), {"kind": "manual"}, fact_v1["id"])

    # Simulate stale review_context pointing to old fact v1 in build_greeting_model_payload
    stale_frozen = {
        "versions": {"fact_version_id": fact_v2["id"]},
        "candidate_facts": new_facts.model_dump(mode="json"),
        "preferences": preferences().model_dump(mode="json"),
        "job": {"job_ref": "fixture-stale", "title": "AI全栈工程师", "company": "虚构公司"},
        "jd": {"duties": ["负责AI全栈研发"], "requirements": ["熟悉FastAPI与Vue"]},
        "review_context": {
            "fact_version_id": old_req["fact_version_id"],
            "conclusion": {
                "role_summary": "旧版岗位概括",
                "primary_reason": "旧版理由含真实分组测试推荐准确率约90%",
                "base_score": 90,
            },
        },
    }
    stale_payload, _ = build_greeting_model_payload(stale_frozen, current_year_month="2026-12")
    assert "screening_conclusion" not in stale_payload["job"]
    assert "90%" not in build_greeting_user_message(stale_payload)

    # Capture what regenerate_greeting actually sends to the model after facts updated to v2
    captured_invocations = []

    class _CaptureAdapter:
        def generate(self, invocation):
            captured_invocations.append(invocation)
            return json.dumps(
                {
                    "schema_version": "job-greeting-v2",
                    "text": "有FastAPI与Vue全栈开发经验，做过结构化校验与离线测试工作台，方便深入聊聊岗位吗？",
                    "evidence_ids": ["P1-1"],
                },
                ensure_ascii=False,
            )

    svc = MaterialService(repo, _PassRenderer(), _CaptureAdapter(), mode="production")
    fresh_greeting = svc.regenerate_greeting(old_req["id"], None, old_greeting["id"])
    assert len(captured_invocations) == 1
    sent_user_prompt = captured_invocations[0].user_prompt
    assert "90%" not in sent_user_prompt
    assert "独立开发FastAPI与Vue全栈工作台" in sent_user_prompt
    assert fresh_greeting["request_id"] != old_req["id"]
    assert fresh_greeting["source"] == "model"
    assert fresh_greeting["review_status"] == "ready"
    assert repo.has_fresh_ready_greeting(jobs[0]) is True

    # Failure during fresh regenerate must NOT leave an orphan running request
    new_facts_v3 = facts("v3")
    profile.publish_fact(new_facts_v3, candidate_selection_for_facts(new_facts_v3), {"kind": "manual"}, fact_v2["id"])

    class _FailAdapter:
        def generate(self, invocation):
            raise ModelProviderError("MODEL_TIMEOUT", retryable=True)

    fail_svc = MaterialService(repo, _PassRenderer(), _FailAdapter(), mode="production")
    with pytest.raises(MaterialIntegrityError, match="MODEL_TIMEOUT"):
        fail_svc.regenerate_greeting(fresh_greeting["request_id"], None, fresh_greeting["id"])
    with db.connect(path) as cx:
        running_cnt = cx.execute("SELECT count(*) FROM material_requests WHERE status='running'").fetchone()[0]
    assert running_cnt == 0
