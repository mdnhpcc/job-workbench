from __future__ import annotations

import base64
import hashlib
import io
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend.db import transaction
from backend.local_security import ApiProblem, problem_response
from backend.materials.interview import (
    DEBRIEF_ROUND_FOCUS,
    FACTS_MASTER_RESUME_ID,
    FOLLOWUP_RULES,
    MODE_RULES,
    ROUND_GUIDANCE,
    ROUND_LABELS,
    format_facts_markdown,
    prepare_interview,
    resume_options,
)
from backend.materials.repository import MaterialIntegrityError, MaterialRepository
from backend.materials.routes import router as materials_router
from backend.materials.service import MaterialService
from backend.profiles.schemas import CandidateFacts, canonical_json, payload_hash
from backend.settings.workspace_prefs import JobNotesStore
from tests.materials.test_interview import _resume
from tests.support.material_fixtures import stage5_database


TEMPLATES = Path(__file__).resolve().parents[2] / "templates"


class _StubRenderer:
    def __init__(self, template_root: Path) -> None:
        self.template = template_root / "resume_v1.html"
        self.root = None


def _build_api(path: Path, runtime_root: Path) -> FastAPI:
    repo = MaterialRepository(path)
    service = MaterialService(repo, _StubRenderer(TEMPLATES))
    api = FastAPI()
    api.add_exception_handler(ApiProblem, lambda _, exc: problem_response(exc.code, exc.message, exc.status))
    api.include_router(materials_router)
    api.state.material_service = service
    api.state.adapter_mode = "fixture"
    api.state.job_notes_store = JobNotesStore(runtime_root)
    return api


def _set_job_state(path: Path, job_id: int, availability: str, followup_status: str | None) -> None:
    with transaction(path) as cx:
        cx.execute("UPDATE jobs SET availability=? WHERE id=?", (availability, job_id))
        cx.execute("DELETE FROM job_followup_status_versions WHERE job_id=?", (job_id,))
        if followup_status is not None:
            previous_status = "communicating" if followup_status == "hidden" else None
            cx.execute(
                "INSERT INTO job_followup_status_versions(job_id,status,previous_status,source,note,created_at) "
                "VALUES(?,?,?,'manual','fixture','2026-12-06T00:00:00Z')",
                (job_id, followup_status, previous_status),
            )


@pytest.mark.parametrize("interview_round", ["round1", "round2", "hr"])
def test_three_rounds_approved_voice_prompt_and_five_section_debrief(tmp_path, interview_round):
    path, jobs = stage5_database(tmp_path, 1)
    _, resume = _resume(path, jobs[0], "三轮测试简历")
    result = prepare_interview(
        path,
        TEMPLATES,
        jobs[0],
        resume["id"],
        "simulation",
        "intensive",
        30,
        interview_round=interview_round,
    )
    interview_text = result["interview_text"]
    debrief_text = result["debrief_text"]

    assert result["interview_round"] == interview_round
    assert result["resume_source"] == "tailored_resume"
    assert result["job_availability"] == "active"
    assert result["interview_char_count"] == len(interview_text)
    assert result["debrief_char_count"] == len(debrief_text)

    # Exact approved prompt sections and voice-AI rules
    assert "# 模拟面试主持指令" in interview_text
    assert f"- 面试轮次：{ROUND_LABELS[interview_round]}" in interview_text
    assert MODE_RULES["simulation"] in interview_text
    assert FOLLOWUP_RULES["intensive"] in interview_text
    assert ROUND_GUIDANCE[interview_round] in interview_text
    assert "## 3. 真实对话与语音交互铁律" in interview_text
    assert "全程用自然简短的中文口语对话，不要输出 Markdown 符号、长列表或括号旁白。" in interview_text
    assert "## 4. 真实性与边界铁律" in interview_text
    assert "## 6. 本次选用简历正文（本岗定制简历实际可见正文）" in interview_text
    assert "## 7. 本轮补充背景" not in interview_text

    # Exact approved 5-section debrief and round focus
    assert f"本轮【{ROUND_LABELS[interview_round]}】模拟面试已结束" in debrief_text
    assert f"4. 本轮复盘重点（{ROUND_LABELS[interview_round]}）：{DEBRIEF_ROUND_FOCUS[interview_round]}" in debrief_text
    for heading in (
        "### 一、模拟结论与四维评分（1～5 分）",
        "### 二、逐题诊断",
        "### 三、对照事实库的真实性核查与遗漏亮点",
        "### 四、高频失分题口语改写（2～3 题）",
        "### 五、下一轮最优先改进清单（3 条）",
    ):
        assert heading in debrief_text
    assert "## 3. 候选人真实事实库（结构化摘要）" in debrief_text
    assert "schema_version" not in debrief_text
    assert "data_base64" not in debrief_text


def test_extra_context_and_job_note_block_behavior(tmp_path):
    path, jobs = stage5_database(tmp_path, 1)
    _, resume = _resume(path, jobs[0], "补充上下文")

    # Empty extra_context and include_job_note=False -> no section 7
    plain = prepare_interview(
        path,
        TEMPLATES,
        jobs[0],
        resume["id"],
        "training",
        "standard",
        45,
        interview_round="round2",
        extra_context="   ",
        job_note="岗位备注不应出现",
        include_job_note=False,
    )
    assert "## 7. 本轮补充背景" not in plain["interview_text"]
    assert "岗位备注不应出现" not in plain["interview_text"]

    # Extra context only
    extra_only = prepare_interview(
        path,
        TEMPLATES,
        jobs[0],
        resume["id"],
        "training",
        "standard",
        45,
        interview_round="round2",
        extra_context="重点考察 SQLite 事务并发边界",
        job_note="岗位备注不应出现",
        include_job_note=False,
    )
    assert "## 7. 本轮补充背景\n重点考察 SQLite 事务并发边界" in extra_only["interview_text"]
    assert "岗位备注不应出现" not in extra_only["interview_text"]

    # Both extra_context and include_job_note=True
    both = prepare_interview(
        path,
        TEMPLATES,
        jobs[0],
        resume["id"],
        "training",
        "standard",
        45,
        interview_round="hr",
        extra_context="核实换工作节奏",
        job_note="内推岗位，下周二一面",
        include_job_note=True,
    )
    assert "## 7. 本轮补充背景\n- 补充关注重点：核实换工作节奏\n- 岗位备注：内推岗位，下周二一面" in both["interview_text"]


def test_format_facts_markdown_denoised_grouped_and_empty_fallback():
    assert format_facts_markdown({}) == "- 暂无结构化事实条目"

    buf = io.BytesIO()
    Image.new("RGB", (16, 16), (0, 0, 0)).save(buf, format="PNG")
    png = buf.getvalue()
    facts = {
        "basic_info": [{"id": "b1", "label": "姓名", "text": "张三", "source": {"kind": "manual", "locator": "m"}}],
        "summary": [],
        "work_section_title": "工作与实习经历",
        "work_experiences": [
            {
                "id": "w1",
                "company": "示例科技",
                "position": "后端研发",
                "time": "2023-2026",
                "source": {"kind": "manual", "locator": "m"},
                "groups": [{"id": "g1", "title": "订单核心重构", "time": "2024", "tech_stack": "FastAPI, SQLite", "source": {"kind": "manual", "locator": "m"}}],
                "content": [
                    {"id": "wc1", "text": "负责接口服务维护", "source": {"kind": "manual", "locator": "m"}},
                    {"id": "wc2", "text": "将关键事务延迟降低 30%", "group_id": "g1", "source": {"kind": "manual", "locator": "m"}},
                ],
            }
        ],
        "projects": [
            {
                "id": "p1",
                "name": "离线求职工作台",
                "role": "主力开发",
                "time": "2025",
                "tech_stack": "Python, Vue3",
                "source": {"kind": "manual", "locator": "m"},
                "content": [{"id": "pc1", "text": "实现本地只读面试准备器", "source": {"kind": "manual", "locator": "m"}}],
            }
        ],
        "skills": [{"id": "s1", "text": "Python / SQLite", "source": {"kind": "manual", "locator": "m"}}],
        "education": [],
        "certificates": [],
        "photo": {
            "media_type": "image/png",
            "width": 16,
            "height": 16,
            "sha256": hashlib.sha256(png).hexdigest(),
            "data_base64": base64.b64encode(png).decode(),
        },
    }
    md = format_facts_markdown(facts)
    assert "### 基本信息\n- 姓名：张三" in md
    assert "### 个人简介" not in md
    assert "### 工作与实习经历" in md
    assert "- **示例科技 | 后端研发 | 2023-2026**" in md
    assert "  - 负责接口服务维护" in md
    assert "  - **订单核心重构 | 2024 | 技术栈：FastAPI, SQLite**" in md
    assert "    - 将关键事务延迟降低 30%" in md
    assert "### 项目经历" in md
    assert "  - 技术栈：Python, Vue3" in md
    assert "### 专业技能\n- Python / SQLite" in md
    assert "### 教育背景" not in md
    assert "### 证书与荣誉" not in md
    for forbidden in ("schema_version", "data_base64", "photo", "locator", "wc1", "pc1", "manual"):
        assert forbidden not in md


def test_facts_master_fallback_and_tamper_checks(tmp_path):
    path, jobs = stage5_database(tmp_path, 1)
    rt = tmp_path / "rt"
    rt.mkdir()
    api = _build_api(path, rt)
    api.state.job_notes_store.save(jobs[0], "老板直接面，关注稳定性")

    options = resume_options(path, jobs[0], job_note="老板直接面，关注稳定性")
    assert options["resumes"] == []
    assert options["facts_fallback_available"] is True
    assert options["facts_fallback_id"] == FACTS_MASTER_RESUME_ID
    assert options["preferred_resume_version_id"] == FACTS_MASTER_RESUME_ID
    assert options["has_job_note"] is True
    assert "老板直接面" in options["job_note_preview"]

    with TestClient(api) as client:
        r_opt = client.get(f"/api/materials/jobs/{jobs[0]}/interview/resumes")
        assert r_opt.status_code == 200
        opt_body = r_opt.json()
        assert opt_body["preferred_resume_version_id"] == FACTS_MASTER_RESUME_ID
        assert opt_body["has_job_note"] is True

        r_prep = client.post(
            f"/api/materials/jobs/{jobs[0]}/interview/prepare",
            json={
                "resume_version_id": FACTS_MASTER_RESUME_ID,
                "interview_round": "round2",
                "interview_mode": "simulation",
                "followup_style": "intensive",
                "duration_minutes": 30,
                "extra_context": "追问项目归属",
                "include_job_note": True,
            },
        )
        assert r_prep.status_code == 200
        prep_body = r_prep.json()
        assert prep_body["resume_source"] == "facts_master"
        assert prep_body["send_note"] == "未生成定制简历，使用事实母版"
        assert "候选人真实事实母版，尚未生成本岗定制简历" in prep_body["interview_text"]
        assert "## 7. 本轮补充背景\n- 补充关注重点：追问项目归属\n- 岗位备注：老板直接面，关注稳定性" in prep_body["interview_text"]
        assert prep_body["interview_char_count"] == len(prep_body["interview_text"])
        assert prep_body["debrief_char_count"] == len(prep_body["debrief_text"])

        # Invalid round rejected by schema
        bad_round = client.post(
            f"/api/materials/jobs/{jobs[0]}/interview/prepare",
            json={"resume_version_id": FACTS_MASTER_RESUME_ID, "interview_round": "round99"},
        )
        assert bad_round.status_code == 422

    # Direct function invalid settings check
    with pytest.raises(MaterialIntegrityError, match="INTERVIEW_SETTINGS_INVALID"):
        prepare_interview(
            path,
            TEMPLATES,
            jobs[0],
            FACTS_MASTER_RESUME_ID,
            "simulation",
            "intensive",
            30,
            interview_round="round99",
        )

    # Facts hash tamper fails closed on facts_master path
    with transaction(path) as cx:
        row = cx.execute("SELECT id,payload_json FROM candidate_fact_versions ORDER BY seq DESC LIMIT 1").fetchone()
        orig_json = row["payload_json"]
        tampered = CandidateFacts.model_validate_json(orig_json).model_dump(mode="json")
        tampered["skills"][0]["text"] += " tampered"
        cx.execute("UPDATE candidate_fact_versions SET payload_json=? WHERE id=?", (canonical_json(tampered), row["id"]))
    with pytest.raises(MaterialIntegrityError, match="INTERVIEW_FACTS_DRIFT"):
        prepare_interview(path, TEMPLATES, jobs[0], FACTS_MASTER_RESUME_ID, "simulation", "intensive", 30)
    with transaction(path) as cx:
        cx.execute("UPDATE candidate_fact_versions SET payload_json=? WHERE id=?", (orig_json, row["id"]))

    # JD hash tamper fails closed on facts_master path
    with transaction(path) as cx:
        detail_id = cx.execute("SELECT current_detail_version_id FROM jobs WHERE id=?", (jobs[0],)).fetchone()[0]
        cx.execute("UPDATE job_detail_versions SET source_sha256=? WHERE id=?", ("0" * 64, detail_id))
    with pytest.raises(MaterialIntegrityError, match="INTERVIEW_JD_HASH_DRIFT"):
        prepare_interview(path, TEMPLATES, jobs[0], FACTS_MASTER_RESUME_ID, "simulation", "intensive", 30)

    # Missing facts fails closed
    with transaction(path) as cx:
        cx.execute("UPDATE jobs SET current_detail_version_id=NULL WHERE id=?", (jobs[0],))
    with pytest.raises(MaterialIntegrityError, match="INTERVIEW_JD_VERSION_INVALID"):
        prepare_interview(path, TEMPLATES, jobs[0], FACTS_MASTER_RESUME_ID, "simulation", "intensive", 30)


@pytest.mark.parametrize(
    "availability,followup_status,expected_eligible",
    [
        ("active", None, True),
        ("active", "rejected", True),
        ("paused", None, False),
        ("paused", "pending_contact", False),
        ("paused", "awaiting_reply", False),
        ("paused", "rejected", False),
        ("paused", "hidden", False),
        ("paused", "communicating", True),
        ("paused", "interviewable", True),
        ("paused", "offer", True),
        ("closed", None, False),
        ("closed", "pending_contact", False),
        ("closed", "awaiting_reply", False),
        ("closed", "rejected", False),
        ("closed", "hidden", False),
        ("closed", "communicating", True),
        ("closed", "interviewable", True),
        ("closed", "offer", True),
    ],
)
def test_closed_job_eligibility_matrix_for_materials_and_interview(
    tmp_path,
    availability,
    followup_status,
    expected_eligible,
):
    path, jobs = stage5_database(tmp_path, 1)
    job_id = jobs[0]
    repo = MaterialRepository(path)

    # Create a historical greeting + resume while active so we can also test has_fresh_ready_greeting & interview
    req = repo.create_request(job_id, None, "")
    with transaction(path) as cx:
        cx.execute("UPDATE material_requests SET status='running' WHERE id=?", (req["id"],))
    repo.publish_greeting(req["id"], None, "虚构招呼语测试", ["skill-v1"], "ready", "fake", None)
    repo.finish(req["id"], 0)

    _set_job_state(path, job_id, availability, followup_status)

    # 1. MaterialRepository.has_fresh_ready_greeting
    assert repo.has_fresh_ready_greeting(job_id) is expected_eligible

    # 2. MaterialRepository.create_request
    if expected_eligible:
        created = repo.create_request(job_id, None, "", request_kind="greeting")
        assert created["job_id"] == job_id
    else:
        with pytest.raises(MaterialIntegrityError, match="MATERIAL_INPUT_INCOMPLETE"):
            repo.create_request(job_id, None, "", request_kind="greeting")

    # 3. resume_options & prepare_interview & HTTP routes
    rt = tmp_path / "rt"
    rt.mkdir(exist_ok=True)
    api = _build_api(path, rt)
    with TestClient(api) as client:
        opt_resp = client.get(f"/api/materials/jobs/{job_id}/interview/resumes")
        prep_resp = client.post(
            f"/api/materials/jobs/{job_id}/interview/prepare",
            json={
                "resume_version_id": FACTS_MASTER_RESUME_ID,
                "interview_round": "round1",
                "interview_mode": "simulation",
                "followup_style": "intensive",
                "duration_minutes": 30,
            },
        )
        if expected_eligible:
            assert opt_resp.status_code == 200
            assert opt_resp.json()["job_availability"] == availability
            assert prep_resp.status_code == 200
            assert prep_resp.json()["job_availability"] == availability
        else:
            assert opt_resp.status_code == 409
            assert opt_resp.json()["error"]["code"] == "JOB_NOT_ACTIVE"
            assert prep_resp.status_code == 409
            assert prep_resp.json()["error"]["code"] == "JOB_NOT_ACTIVE"
