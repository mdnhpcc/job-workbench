from __future__ import annotations

import copy
import json
from pathlib import Path

from backend.materials.contract import ResumeChoice, validate_greeting_only
from backend.materials.input_builder import (
    build_greeting_model_payload,
    build_greeting_user_message,
    build_resume_model_payload,
    build_resume_user_message,
    greeting_fact_entries,
    resume_fact_entries,
)
from backend.materials.interview import prepare_interview
from backend.materials.interview_records import extract_exposed_gaps
from backend.materials.materializer import assert_verbatim, materialize_resume
from backend.materials.presentation import markup, render_master_preview_html
from backend.materials.prompts import (
    build_resume_system_prompt_for_payload,
    resume_prompt_flags,
)
from backend.materials.repository import MaterialRepository
from backend.materials.service import MaterialService
from backend.observability import RuntimeObservability
from backend.profiles.schemas import (
    CandidateFacts,
    NamedFact,
    ProjectFact,
    SourceRef,
    TextFact,
    WorkFact,
    candidate_selection_for_facts,
)
from tests.support.material_fixtures import frozen_request, stage5_database
from tests.support.review_fixtures import preferences


SOURCE = SourceRef(kind="manual", locator="card-a-material-boundary")
TEMPLATES_ROOT = Path(__file__).resolve().parents[2] / "templates"


def _facts_with_contacts_and_non_contacts() -> CandidateFacts:
    return CandidateFacts(
        basic_info=[
            NamedFact(id="b_name", label="姓名", text="林测试", source=SOURCE),
            NamedFact(id="b_phone", label="手机", text="13800001234", source=SOURCE),
            NamedFact(id="b_email", label="邮箱", text="lin.test@example.com", source=SOURCE),
            NamedFact(id="b_wechat", label="微信", text="wx_lin_test", source=SOURCE),
            NamedFact(id="b_qq", label="QQ", text="987654321", source=SOURCE),
            NamedFact(id="b_city", label="所在城市", text="深圳", show_in_header=True, source=SOURCE),
            NamedFact(id="b_years", label="工作年限", text="6年", source=SOURCE),
            NamedFact(id="b_github", label="GitHub", text="https://github.com/lin-demo", source=SOURCE),
        ],
        summary=[TextFact(id="sum_1", text="6年 Python 后端与本地工作台研发经验", source=SOURCE)],
        education=[TextFact(id="edu_1", text="虚构大学 计算机 本科", source=SOURCE)],
        certificates=[TextFact(id="cert_1", text="高级工程师证书", source=SOURCE)],
        skills=[
            TextFact(id="sk_1", text="Python / FastAPI / SQLite", source=SOURCE),
            TextFact(id="sk_2", text="Docker / Linux 性能调优", source=SOURCE),
        ],
        projects=[
            ProjectFact(
                id="proj_1",
                name="本地求职工作台",
                role="主程",
                time="2025-2026",
                tech_stack="Python, FastAPI, SQLite",
                source=SOURCE,
                content=[
                    TextFact(id="proj_1_1", text="主导离线精筛与定制简历选材链路", source=SOURCE),
                    TextFact(id="proj_1_2", text="搭建端到端离线回归测试体系", source=SOURCE),
                ],
            )
        ],
        work_experiences=[
            WorkFact(
                id="work_1",
                company="虚构云科技",
                position="高级后端工程师",
                time="2022-2026",
                source=SOURCE,
                content=[
                    TextFact(id="work_1_1", text="负责高并发服务稳定性治理与排障", source=SOURCE),
                ],
            )
        ],
    )


def test_greeting_user_message_strips_internal_ids_and_unused_prefs_with_prefix_order():
    facts_dict = _facts_with_contacts_and_non_contacts().model_dump(mode="json")
    prefs_dict = {
        **preferences().model_dump(mode="json"),
        "target_directions": ["Python 后端", "AI 应用"],
        "target_core_work": "后端架构设计",
        "excluded_work": "外呼销售",
        "greeting_preference": "保持真诚简洁",
    }
    frozen_a = {
        "greeting_preference": "保持真诚简洁",
        "candidate_facts": facts_dict,
        "preferences": prefs_dict,
        "job": {"id": 42, "job_ref": "fixture-42", "title": "后端架构师", "company": "虚构甲"},
        "jd": {"duties": ["负责微服务架构"], "requirements": ["精通 Python"]},
        "review_context": {"conclusion": {"role_summary": "偏向 Python 后端架构落地"}},
    }
    frozen_b = {
        **frozen_a,
        "job": {"id": 43, "job_ref": "fixture-43", "title": "平台研发工程师", "company": "虚构乙"},
        "jd": {"duties": ["负责平台稳定性"], "requirements": ["熟悉 SQLite"]},
        "review_context": None,
    }

    payload_a, _ = build_greeting_model_payload(frozen_a, current_year_month="2026-12")
    payload_b, _ = build_greeting_model_payload(frozen_b, current_year_month="2026-12")
    snapshot_a = copy.deepcopy(payload_a)

    msg_a = build_greeting_user_message(payload_a)
    msg_b = build_greeting_user_message(payload_b)

    # Pure view: model_payload is never mutated
    assert payload_a == snapshot_a

    # Shared prefix bytes before ,"job":{ match identically
    assert msg_a.split(',"job":{', 1)[0] == msg_b.split(',"job":{', 1)[0]

    parsed_a = json.loads(msg_a.split("<greeting_input>\n", 1)[1].rsplit("\n</greeting_input>", 1)[0])
    parsed_b = json.loads(msg_b.split("<greeting_input>\n", 1)[1].rsplit("\n</greeting_input>", 1)[0])

    # Strict 5-layer top-level order
    assert list(parsed_a.keys()) == ["candidate_facts", "preferences", "job"]
    # Visible preferences only contain greeting_preference & current_year_month in order
    assert list(parsed_a["preferences"].keys()) == ["greeting_preference", "current_year_month"]
    assert parsed_a["preferences"]["greeting_preference"] == "保持真诚简洁"
    assert parsed_a["preferences"]["current_year_month"] == "2026-12"
    for removed_pref in ("target_directions", "target_core_work", "excluded_work", "后端架构设计", "外呼销售"):
        assert removed_pref not in msg_a

    # Visible job removes id and job_ref while preserving order
    assert list(parsed_a["job"].keys()) == ["title", "company", "jd_text", "screening_conclusion"]
    assert list(parsed_b["job"].keys()) == ["title", "company", "jd_text"]
    assert "job_ref" not in parsed_a["job"] and "id" not in parsed_a["job"]
    assert "fixture-42" not in msg_a


def test_greeting_and_resume_contact_filter_keeps_provenance_and_local_rendering_intact():
    facts_obj = _facts_with_contacts_and_non_contacts()
    facts_dict = facts_obj.model_dump(mode="json")
    selection = candidate_selection_for_facts(facts_obj)
    selection.display_counts_confirmed = True
    selection.projects[0].fixed = True
    selection.projects[0].fixed_content_ids = ["proj_1_1"]
    selection.projects[0].candidate_content_ids = ["proj_1_2"]
    selection.fixed_skill_ids = ["sk_1"]
    selection.candidate_skill_ids = ["sk_2"]
    selection.work_experiences[0].fixed = True
    selection.work_experiences[0].fixed_content_ids = ["work_1_1"]

    frozen = {
        "resume_flow": "general-v1",
        "visual_template": "visual-master-v2",
        "candidate_facts": facts_dict,
        "preferences": preferences().model_dump(mode="json"),
        "resume_selection": selection.model_dump(mode="json"),
        "limits": {"projects": 2, "project_items": 4, "skills": 4, "work_items": 4},
        "job": {"id": 9, "job_ref": "fixture-9", "title": "Python 后端工程师", "company": "虚构星海"},
        "jd": {"duties": ["负责后端开发"], "requirements": ["熟悉 Python"]},
        "greeting_preference": "",
    }

    # 1. Greeting chain filtering & provenance mapping (including raw blank-label phone boundary)
    facts_with_blank_phone = copy.deepcopy(facts_dict)
    facts_with_blank_phone["basic_info"].insert(5, {"id": "b_blank_phone", "label": "", "text": "13900009999"})
    g_entries, g_short_to_uuid = greeting_fact_entries(facts_with_blank_phone)
    g_basic = [entry for entry in g_entries if entry["kind"] == "basic_info"]
    assert [entry["id"] for entry in g_basic] == ["I1", "I2", "I3", "I4"]
    assert g_short_to_uuid["I1"] == "b_name"
    assert g_short_to_uuid["I2"] == "b_city"
    assert g_short_to_uuid["I3"] == "b_years"
    assert g_short_to_uuid["I4"] == "b_github"
    assert "I5" not in g_short_to_uuid
    for filtered_uid in ("b_phone", "b_email", "b_wechat", "b_qq", "b_blank_phone"):
        assert filtered_uid not in g_short_to_uuid.values()

    # Provenance check using retained I4 (GitHub) and I2 (深圳)
    g_raw = json.dumps(
        {
            "schema_version": "job-greeting-v2",
            "text": "现居深圳，有6年Python后端研发经验，个人项目开源在 https://github.com/lin-demo，方便深入聊聊岗位吗？",
            "evidence_ids": ["I2", "I3", "I4"],
        },
        ensure_ascii=False,
    )
    validated_g = validate_greeting_only(g_raw, frozen, g_short_to_uuid)
    assert validated_g.evidence_ids == ["b_city", "b_years", "b_github"]

    # 2. Resume chain filtering & provenance maps (including raw blank-label phone boundary)
    frozen_with_blank = {**frozen, "candidate_facts": facts_with_blank_phone}
    r_block, r_s2u, r_u2s, r_labels = resume_fact_entries(frozen_with_blank)
    assert [row["id"] for row in r_block["basic_info"]] == ["I1", "I2", "I3", "I4"]
    assert r_s2u["I1"] == "b_name" and r_u2s["b_name"] == "I1"
    assert r_s2u["I2"] == "b_city" and r_u2s["b_city"] == "I2"
    assert r_s2u["I3"] == "b_years" and r_u2s["b_years"] == "I3"
    assert r_s2u["I4"] == "b_github" and r_u2s["b_github"] == "I4"
    assert "I5" not in r_s2u
    for filtered_uid in ("b_phone", "b_email", "b_wechat", "b_qq", "b_blank_phone"):
        assert filtered_uid not in r_u2s
        assert filtered_uid not in r_labels
        assert filtered_uid not in r_s2u.values()

    r_payload, _ = build_resume_model_payload(frozen_with_blank, current_year_month="2026-12")
    r_msg = build_resume_user_message(r_payload)
    for secret in ("13800001234", "lin.test@example.com", "wx_lin_test", "987654321", "13900009999"):
        assert secret not in r_msg
    for kept in ("林测试", "所在城市：深圳", "工作年限：6年", "https://github.com/lin-demo"):
        assert kept in r_msg

    # 3. Local resume materialization, assert_verbatim & HTML rendering STILL keep full user contacts!
    choice = ResumeChoice(
        project_ids=["proj_1"],
        project_content_ids={"proj_1": ["proj_1_1", "proj_1_2"]},
        skill_ids=["sk_1", "sk_2"],
        work_content_ids={"work_1": ["work_1_1"]},
    )
    materialized = materialize_resume(frozen, choice)
    assert_verbatim(materialized, frozen)
    tailored_html = markup(materialized)
    master_html = render_master_preview_html(facts_dict)
    for contact_val in ("13800001234", "lin.test@example.com", "wx_lin_test"):
        assert contact_val in tailored_html
        assert contact_val in master_html


def test_greeting_and_resume_generic_label_named_fact_contact_filter_boundaries():
    facts_obj = CandidateFacts(
        basic_info=[
            NamedFact(id="g_name", label="基本信息", text="林测试", source=SOURCE),
            NamedFact(id="g_combo", label="基本信息", text="手机：+86 138 0000 1234 | 邮箱：a@b.com", source=SOURCE),
            NamedFact(id="g_wx", label="个人信息", text="微信：wx_demo", source=SOURCE),
            NamedFact(id="g_phone", label="信息", text="13800001234", source=SOURCE),
            NamedFact(id="g_spaced_tel", label="原文", text="电话：138 0000 1234", source=SOURCE),
            NamedFact(id="g_exp", label="基本信息", text="5年经验 | 现居深圳", source=SOURCE),
            NamedFact(id="g_mixed", label="基本信息", text="现居北京 | 13800001234", source=SOURCE),
            NamedFact(id="g_github", label="基本信息", text="https://github.com/demo", source=SOURCE),
        ],
        summary=[TextFact(id="sum_1", text="5年 Python 后端研发经验", source=SOURCE)],
        education=[TextFact(id="edu_1", text="虚构大学 计算机 本科", source=SOURCE)],
        certificates=[TextFact(id="cert_1", text="软件设计师", source=SOURCE)],
        skills=[TextFact(id="sk_1", text="Python / FastAPI", source=SOURCE)],
        projects=[
            ProjectFact(
                id="proj_1",
                name="本地工作台",
                role="主程",
                time="2025-2026",
                tech_stack="Python, FastAPI",
                source=SOURCE,
                content=[TextFact(id="proj_1_1", text="主导核心链路研发", source=SOURCE)],
            )
        ],
        work_experiences=[
            WorkFact(
                id="work_1",
                company="虚构云科技",
                position="高级后端工程师",
                time="2022-2026",
                source=SOURCE,
                content=[TextFact(id="work_1_1", text="负责高并发服务稳定性治理", source=SOURCE)],
            )
        ],
    )
    facts_dict = facts_obj.model_dump(mode="json")
    selection = candidate_selection_for_facts(facts_obj)
    selection.display_counts_confirmed = True
    selection.projects[0].fixed = True
    selection.projects[0].fixed_content_ids = ["proj_1_1"]
    selection.fixed_skill_ids = ["sk_1"]
    selection.work_experiences[0].fixed = True
    selection.work_experiences[0].fixed_content_ids = ["work_1_1"]

    frozen = {
        "resume_flow": "general-v1",
        "visual_template": "visual-master-v2",
        "candidate_facts": facts_dict,
        "preferences": preferences().model_dump(mode="json"),
        "resume_selection": selection.model_dump(mode="json"),
        "limits": {"projects": 2, "project_items": 4, "skills": 4, "work_items": 4},
        "job": {"id": 19, "job_ref": "fixture-19", "title": "后端工程师", "company": "虚构星海"},
        "jd": {"duties": ["负责后端开发"], "requirements": ["熟悉 Python"]},
        "greeting_preference": "",
    }

    # 1. Greeting chain: generic-label pure contacts filtered; generic-label non-contact/mixed kept with sequential I1..I4
    g_entries, g_s2u = greeting_fact_entries(facts_dict)
    g_basic = [entry for entry in g_entries if entry["kind"] == "basic_info"]
    assert [entry["id"] for entry in g_basic] == ["I1", "I2", "I3", "I4"]
    assert [g_s2u[f"I{idx}"] for idx in range(1, 5)] == ["g_name", "g_exp", "g_mixed", "g_github"]
    assert "I5" not in g_s2u
    for filtered_uid in ("g_combo", "g_wx", "g_phone", "g_spaced_tel"):
        assert filtered_uid not in g_s2u.values()

    g_payload, _ = build_greeting_model_payload(frozen, current_year_month="2026-12")
    g_msg = build_greeting_user_message(g_payload)
    for leaked in ("+86 138 0000 1234", "a@b.com", "wx_demo", "138 0000 1234"):
        assert leaked not in g_msg
    for kept in ("基本信息：林测试", "基本信息：5年经验 | 现居深圳", "基本信息：现居北京 | 13800001234", "https://github.com/demo"):
        assert kept in g_msg

    # 2. Resume chain: same generic-label filtering & zero dangling maps
    r_block, r_s2u, r_u2s, r_labels = resume_fact_entries(frozen)
    assert [row["id"] for row in r_block["basic_info"]] == ["I1", "I2", "I3", "I4"]
    assert [r_s2u[f"I{idx}"] for idx in range(1, 5)] == ["g_name", "g_exp", "g_mixed", "g_github"]
    assert "I5" not in r_s2u
    for filtered_uid in ("g_combo", "g_wx", "g_phone", "g_spaced_tel"):
        assert filtered_uid not in r_u2s
        assert filtered_uid not in r_labels
        assert filtered_uid not in r_s2u.values()

    r_payload, _ = build_resume_model_payload(frozen, current_year_month="2026-12")
    r_msg = build_resume_user_message(r_payload)
    for leaked in ("+86 138 0000 1234", "a@b.com", "wx_demo", "138 0000 1234"):
        assert leaked not in r_msg
    for kept in ("基本信息：林测试", "基本信息：5年经验 | 现居深圳", "基本信息：现居北京 | 13800001234", "https://github.com/demo"):
        assert kept in r_msg

    # 3. Local rendering still preserves generic-label contacts intact
    choice = ResumeChoice(
        project_ids=["proj_1"],
        project_content_ids={"proj_1": ["proj_1_1"]},
        skill_ids=["sk_1"],
        work_content_ids={"work_1": ["work_1_1"]},
    )
    materialized = materialize_resume(frozen, choice)
    assert_verbatim(materialized, frozen)
    tailored_html = markup(materialized)
    for contact_val in ("+86 138 0000 1234", "a@b.com", "wx_demo"):
        assert contact_val in tailored_html


def test_resume_user_message_strips_five_internal_control_keys_without_breaking_prompt_flags(tmp_path):
    _, _, row = frozen_request(tmp_path)
    frozen = copy.deepcopy(row["frozen_input"])
    frozen["resume_selection"]["work_subproject_order_mode"] = "relevance"
    frozen["resume_selection"]["target_pages"] = "1"
    frozen["resume_selection"]["fixed_min_items"] = 0

    payload, _ = build_resume_model_payload(frozen, current_year_month="2026-12")
    payload["preferences"]["inject_priority_tiers"] = True
    payload_before = copy.deepcopy(payload)

    # Internal model_payload["preferences"] keeps all 5 control keys for prompt assembly
    internal_keys = {
        "work_subproject_order_mode",
        "target_pages",
        "inject_priority_tiers",
        "fixed_min_items",
        "candidate_entry_min_items",
    }
    assert internal_keys.issubset(set(payload["preferences"].keys()))
    flags = resume_prompt_flags(payload)
    assert flags == {
        "relevance_work_order": True,
        "inject_priority_tiers": True,
        "fixed_min_items": 0,
    }
    sys_prompt = build_resume_system_prompt_for_payload(payload)
    assert "同公司内可按相关性重排子项目" in sys_prompt
    assert "跨栏目重要度分档" in sys_prompt
    assert "保底条数为 0（不限制）" in sys_prompt

    # User message sent to LLM strips all 5 internal keys & keeps strict 5-layer order
    user_msg = build_resume_user_message(payload)
    assert payload == payload_before
    parsed = json.loads(
        user_msg.split("<resume_selection_input>\n", 1)[1].rsplit("\n</resume_selection_input>", 1)[0]
    )
    assert list(parsed.keys()) == ["candidate_facts", "preferences", "job"]
    assert list(parsed["preferences"].keys()) == [
        "target_directions",
        "target_core_work",
        "excluded_work",
        "current_year_month",
    ]
    for key in internal_keys:
        assert key not in parsed["preferences"]
        assert f'"{key}"' not in user_msg
    assert "id" not in parsed["job"] and "job_ref" not in parsed["job"]


def test_greeting_default_low_reasoning_effort_across_single_batch_and_resume_stays_high(tmp_path):
    path, jobs = stage5_database(tmp_path, 2)
    repo = MaterialRepository(path)
    obs = RuntimeObservability(tmp_path / "runtime")
    invocations = []

    class _CaptureAdapter:
        def generate(self, invocation):
            invocations.append(invocation)
            if invocation.stage == "greeting":
                return json.dumps(
                    {
                        "schema_version": "job-greeting-v2",
                        "text": "有Python与SQLite后端实战经验，独立调试并验收本地离线流程，方便深入聊聊岗位吗？",
                        "evidence_ids": ["S1"],
                    },
                    ensure_ascii=False,
                )
            return json.dumps(
                {
                    "schema_version": "job-resume-selection-v2",
                    "project_ids": ["P1"],
                    "project_content_ids": {"P1": ["P1-1"]},
                    "skill_ids": ["S1"],
                    "work_content_ids": {"W1": ["W1-1"]},
                },
                ensure_ascii=False,
            )

    class _PassRenderer:
        root = None

        def render(self, request_id, version_id, content, layout):
            return {"html": {}, "pdf": {}, "pages": []}

    service = MaterialService(repo, _PassRenderer(), _CaptureAdapter(), observability=obs)

    # 1. Batch greeting sync -> reasoning_effort="low"
    summary = service.run_greeting_batch_sync(jobs, mode="fake", source_batch_id="batch-card-a")
    assert summary["success_count"] == 2
    greeting_calls = [inv for inv in invocations if inv.stage == "greeting"]
    assert len(greeting_calls) == 2
    assert all(inv.reasoning_effort == "low" and inv.thinking_enabled is True for inv in greeting_calls)

    # Observability batch lifecycle also logs reasoning_effort="low"
    events = [
        json.loads(line)
        for line in (tmp_path / "runtime" / "logs" / "runtime-events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    greeting_started = [
        ev for ev in events if ev.get("event") == "batch_lifecycle" and ev.get("module") == "greeting" and ev.get("phase") == "started"
    ]
    assert greeting_started and greeting_started[-1]["reasoning_effort"] == "low"

    # 2. Resume generation STILL uses reasoning_effort="high"!
    req = repo.create_request(jobs[0], None, "", request_kind="resume")
    service._invoke(req["frozen_input"], req["id"])
    resume_calls = [inv for inv in invocations if inv.stage == "material"]
    assert len(resume_calls) == 1
    assert resume_calls[0].reasoning_effort == "high" and resume_calls[0].thinking_enabled is True


def test_mock_interview_templates_tweaks_and_zero_token_gap_extraction(tmp_path):
    path, jobs = stage5_database(tmp_path, 1)
    prepared = prepare_interview(
        path,
        TEMPLATES_ROOT,
        jobs[0],
        "__facts_master__",
        "training",
        "standard",
        30,
        interview_round="round1",
    )
    assert "训练模式下按第 1 节规则适度引导提示除外" in prepared["interview_text"]
    assert "并在最末尾附固定格式的 `### 暴露短板清单`" in prepared["debrief_text"]

    # Zero-token extractor continues to extract cleanly from the template's bottom heading
    sample_debrief = (
        "### 一、模拟结论与四维评分（1～5 分）\n谨慎通过\n\n"
        "### 五、下一轮最优先改进清单（3 条）\n1. 补充压测数据\n\n"
        "### 暴露短板清单（便于回填档案）\n"
        "- 对 SQLite WAL 锁竞争机制解释不够深入\n"
        "- 缺少高并发场景下的量化性能基线\n"
    )
    assert extract_exposed_gaps(sample_debrief) == [
        "对 SQLite WAL 锁竞争机制解释不够深入",
        "缺少高并发场景下的量化性能基线",
    ]
