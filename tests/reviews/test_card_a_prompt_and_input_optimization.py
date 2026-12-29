from __future__ import annotations

import json
import re

import pytest

from backend.platforms import MANUAL_PLACEHOLDER_COMPANY, MANUAL_PLACEHOLDER_TITLE
from backend.profiles.schemas import CandidateFacts, JobPreferences, NamedFact, ProjectFact, SourceRef, TextFact, WorkFact
from backend.reviews.input_builder import (
    build_model_payload,
    build_review_input,
    build_user_message,
    candidate_fact_entries,
    compute_missing_meta,
    is_contact_basic_info,
)
from backend.reviews.prompts import build_system_prompt


SOURCE = SourceRef(kind="manual", locator="card-a-boundary-test")


def _rich_facts() -> CandidateFacts:
    return CandidateFacts(
        basic_info=[
            NamedFact(id="b_name", label="姓名", text="林测试", source=SOURCE),
            NamedFact(id="b_phone_cn", label="手机", text="13800001234", source=SOURCE),
            NamedFact(id="b_phone_cn2", label="手机号", text="13900005678", source=SOURCE),
            NamedFact(id="b_tel_cn", label="联系电话", text="137-0000-1111", source=SOURCE),
            NamedFact(id="b_contact", label="联系方式", text="13600002222", source=SOURCE),
            NamedFact(id="b_email_cn", label="电子邮箱", text="lin@example.com", source=SOURCE),
            NamedFact(id="b_email_en", label=" E-Mail ", text="dev@example.com", source=SOURCE),
            NamedFact(id="b_wechat_cn", label="微信号", text="wx_lin_99", source=SOURCE),
            NamedFact(id="b_wechat_en", label="WeChat", text="wx_en_01", source=SOURCE),
            NamedFact(id="b_phone_en", label="Phone", text="+86 135 0000 3333", source=SOURCE),
            NamedFact(id="b_mobile_en", label="Mobile", text="13400004444", source=SOURCE),
            NamedFact(id="b_tel_en", label="Tel", text="13300005555", source=SOURCE),
            NamedFact(id="b_qq", label="QQ", text="123456789", source=SOURCE),
            NamedFact(id="b_edu", label="学历", text="硕士", source=SOURCE),
            NamedFact(id="b_years", label="工作年限", text="5年", source=SOURCE),
            NamedFact(id="b_age", label="年龄", text="29岁", source=SOURCE),
            NamedFact(id="b_city", label="现居地", text="深圳", source=SOURCE),
            NamedFact(id="b_intent", label="求职意向", text="Python 后端架构师", source=SOURCE),
            NamedFact(id="b_github", label="GitHub", text="https://github.com/demo-user", source=SOURCE),
            NamedFact(id="b_portfolio", label="作品集", text="https://portfolio.example.com", source=SOURCE),
            NamedFact(id="b_blog", label="博客", text="https://blog.example.com", source=SOURCE),
            NamedFact(id="b_bio", label="个人简介", text="专注高并发与可观测系统研发", source=SOURCE),
        ],
        education=[TextFact(id="edu_1", text="虚构理工 计算机 本科", source=SOURCE)],
        certificates=[TextFact(id="cert_1", text="软件设计师", source=SOURCE)],
        skills=[TextFact(id="skill_1", text="Python、FastAPI、SQLite", source=SOURCE)],
        projects=[
            ProjectFact(
                id="proj_1",
                name="离线精筛引擎",
                role="负责人",
                time="2025-2026",
                source=SOURCE,
                content=[TextFact(id="proj_1_1", text="搭建本地离线精筛服务", source=SOURCE)],
            )
        ],
        work_experiences=[
            WorkFact(
                id="work_1",
                company="虚构云科技",
                position="高级后端工程师",
                time="2023-2026",
                source=SOURCE,
                content=[TextFact(id="work_1_1", text="主导接口性能治理", source=SOURCE)],
            )
        ],
    )


def test_review_basic_info_contact_filter_positive_and_negative_cases():
    facts_dict = _rich_facts().model_dump(mode="json")
    # Also include raw blank-label entries (possible in legacy/unstructured payloads)
    facts_dict["basic_info"].extend(
        [
            {"id": "b_blank_phone", "label": "", "text": "139-1234-5678"},
            {"id": "b_blank_email", "label": "", "text": "blank@example.com"},
            {"id": "b_blank_wx", "label": "", "text": "微信：wx_blank_01"},
            {"id": "b_blank_combo", "label": "", "text": "手机：13811112222 | 邮箱：combo@example.com"},
            {"id": "b_blank_url", "label": "", "text": "https://github.com/open-source-demo"},
            {"id": "b_blank_mixed", "label": "", "text": "5年后端经验 | 现居杭州"},
        ]
    )
    entries = candidate_fact_entries(facts_dict)
    basic_entries = [entry for entry in entries if entry["kind"] == "basic_info"]

    # Sequential short IDs I1..I12 with zero gaps (10 labeled non-contact + 2 blank-label non-contact)
    assert [entry["id"] for entry in basic_entries] == [f"I{idx}" for idx in range(1, 13)]

    joined = "\n".join(entry["text"] for entry in basic_entries)
    for leaked in (
        "13800001234",
        "13900005678",
        "137-0000-1111",
        "13600002222",
        "lin@example.com",
        "dev@example.com",
        "wx_lin_99",
        "wx_en_01",
        "135 0000 3333",
        "13400004444",
        "13300005555",
        "123456789",
        "139-1234-5678",
        "blank@example.com",
        "wx_blank_01",
        "13811112222",
        "combo@example.com",
    ):
        assert leaked not in joined

    for kept in (
        "姓名：林测试",
        "学历：硕士",
        "工作年限：5年",
        "年龄：29岁",
        "现居地：深圳",
        "求职意向：Python 后端架构师",
        "GitHub：https://github.com/demo-user",
        "作品集：https://portfolio.example.com",
        "博客：https://blog.example.com",
        "个人简介：专注高并发与可观测系统研发",
        "https://github.com/open-source-demo",
        "5年后端经验 | 现居杭州",
    ):
        assert kept in joined

    # Edge cases on is_contact_basic_info
    assert is_contact_basic_info({"label": "", "text": "202601"}) is False
    assert is_contact_basic_info({"label": "", "text": "现居北京 | 13800001234"}) is False
    assert is_contact_basic_info({"label": "所在城市", "text": "上海"}) is False
    assert is_contact_basic_info({"label": "电话：", "text": "13800001234"}) is True
    assert is_contact_basic_info({"label": "邮箱", "text": "a@b.cn"}) is True
    assert is_contact_basic_info({"label": "基本信息", "text": "手机：13800001234 现居北京"}) is False


def test_review_generic_label_named_fact_contact_filter_positive_and_negative_cases():
    generic_facts = CandidateFacts(
        basic_info=[
            # Positive cases (valid non-empty generic NamedFact labels carrying pure contacts -> MUST filter)
            NamedFact(id="g_combo", label="基本信息", text="手机：+86 138 0000 1234 | 邮箱：a@b.com", source=SOURCE),
            NamedFact(id="g_wx", label="个人信息", text="微信：wx_demo", source=SOURCE),
            NamedFact(id="g_phone", label="信息", text="13800001234", source=SOURCE),
            NamedFact(id="g_spaced_tel", label="原文", text="电话：138 0000 1234", source=SOURCE),
            # Negative cases (valid generic NamedFact labels with non-contact / mixed info -> MUST keep)
            NamedFact(id="g_name", label="基本信息", text="林测试", source=SOURCE),
            NamedFact(id="g_exp", label="基本信息", text="5年经验 | 现居深圳", source=SOURCE),
            NamedFact(id="g_mixed", label="基本信息", text="现居北京 | 13800001234", source=SOURCE),
            NamedFact(id="g_github", label="基本信息", text="https://github.com/demo", source=SOURCE),
        ],
        education=[TextFact(id="edu_1", text="虚构理工 计算机 本科", source=SOURCE)],
        certificates=[TextFact(id="cert_1", text="软件设计师", source=SOURCE)],
        skills=[TextFact(id="skill_1", text="Python、FastAPI", source=SOURCE)],
        projects=[
            ProjectFact(
                id="proj_1",
                name="离线精筛引擎",
                role="负责人",
                time="2025-2026",
                source=SOURCE,
                content=[TextFact(id="proj_1_1", text="搭建本地离线精筛服务", source=SOURCE)],
            )
        ],
        work_experiences=[
            WorkFact(
                id="work_1",
                company="虚构云科技",
                position="后端工程师",
                time="2023-2026",
                source=SOURCE,
                content=[TextFact(id="work_1_1", text="负责后端服务研发", source=SOURCE)],
            )
        ],
    )
    entries = candidate_fact_entries(generic_facts.model_dump(mode="json"))
    basic_entries = [entry for entry in entries if entry["kind"] == "basic_info"]
    assert [entry["id"] for entry in basic_entries] == ["I1", "I2", "I3", "I4"]
    assert [entry["text"] for entry in basic_entries] == [
        "基本信息：林测试",
        "基本信息：5年经验 | 现居深圳",
        "基本信息：现居北京 | 13800001234",
        "基本信息：https://github.com/demo",
    ]
    joined = "\n".join(entry["text"] for entry in basic_entries)
    for leaked in ("+86 138 0000 1234", "a@b.com", "wx_demo", "138 0000 1234"):
        assert leaked not in joined


def test_review_missing_meta_contract_and_prefix_byte_stability():
    fact_payload = _rich_facts().model_dump(mode="json")
    pref_payload = JobPreferences(
        target_directions=["Python 后端"],
        target_core_work="API 研发",
        excluded_work="电销",
        hard_limits=["不接受单休"],
        priorities=["双休"],
        ai_assist_enabled=True,
    ).model_dump(mode="json")

    complete_job = {
        "stable_job_id": "boss-1001",
        "title": "Python 后端工程师",
        "company": "虚构星海科技",
        "employment_type": "full_time",
    }
    complete_prep = {
        "duties": ["负责后端接口开发"],
        "requirements": ["3年以上 Python 经验"],
        "benefits": ["双休"],
        "unclassified": [],
        "city": "深圳",
        "salary": "25-35K",
    }
    complete_rev = build_review_input(
        job=complete_job,
        preparation=complete_prep,
        fact_version_id="fact-1",
        facts=fact_payload,
        preference_version_id="pref-1",
        preferences=pref_payload,
        current_year_month="2026-12",
    )
    complete_payload = build_model_payload(complete_rev)
    assert "missing_meta" not in complete_payload["job"]
    assert list(complete_payload["job"].keys()) == ["title", "company", "employment_type", "jd_text"]
    complete_msg = build_user_message(complete_rev)
    assert "missing_meta" not in complete_msg
    # City/salary values must never leak into model payload or user message
    assert "25-35K" not in complete_msg
    assert '"city"' not in complete_msg and '"salary"' not in complete_msg

    # Manual job missing all 4 metadata fields (placeholder title/company, empty city/salary)
    manual_all_missing_job = {
        "stable_job_id": "manual:abcd1234",
        "title": MANUAL_PLACEHOLDER_TITLE,
        "company": MANUAL_PLACEHOLDER_COMPANY,
        "employment_type": "unknown",
    }
    manual_empty_prep = {
        "duties": ["负责分布式服务开发"],
        "requirements": ["熟悉 Go"],
        "benefits": [],
        "unclassified": [],
        "city": "",
        "salary": "",
    }
    manual_all_rev = build_review_input(
        job=manual_all_missing_job,
        preparation=manual_empty_prep,
        fact_version_id="fact-1",
        facts=fact_payload,
        preference_version_id="pref-1",
        preferences=pref_payload,
        current_year_month="2026-12",
    )
    manual_all_payload = build_model_payload(manual_all_rev)
    assert list(manual_all_payload["job"].keys()) == [
        "title",
        "company",
        "employment_type",
        "jd_text",
        "missing_meta",
    ]
    assert manual_all_payload["job"]["missing_meta"] == ["company", "title", "city", "salary"]
    manual_all_msg = build_user_message(manual_all_rev)

    # Shared prefix bytes before ,"job":{ are 100% identical across complete and manual missing jobs
    assert complete_msg.split(',"job":{', 1)[0] == manual_all_msg.split(',"job":{', 1)[0]
    parsed_manual = json.loads(
        manual_all_msg.split("<review_input>\n", 1)[1].rsplit("\n</review_input>", 1)[0]
    )
    assert list(parsed_manual["job"].keys())[-1] == "missing_meta"
    assert parsed_manual["job"]["missing_meta"] == ["company", "title", "city", "salary"]

    # Partial missing cases & canonical ordering
    assert compute_missing_meta(
        {"company": "已知公司", "title": "未识别"},
        {"city": "上海", "salary": "unknown"},
    ) == ["title", "salary"]
    assert compute_missing_meta(
        {"company": "待识别", "title": "高级开发"},
        {"city": "", "salary": "30-40K"},
    ) == ["company", "city"]

    # Backfilled manual job (preparation city/salary empty, but jobs row already backfilled)
    backfilled_rev = build_review_input(
        job={
            "stable_job_id": "manual:backfilled",
            "title": "后端开发工程师",
            "company": "星海科技",
            "city": "深圳",
            "salary": "28-38K",
            "employment_type": "full_time",
        },
        preparation=manual_empty_prep,
        fact_version_id="fact-1",
        facts=fact_payload,
        preference_version_id="pref-1",
        preferences=pref_payload,
        current_year_month="2026-12",
    )
    backfilled_payload = build_model_payload(backfilled_rev)
    assert "missing_meta" not in backfilled_payload["job"]
    assert "28-38K" not in build_user_message(backfilled_rev)


@pytest.mark.parametrize("has_target_filter", [False, True])
def test_review_system_prompt_guardrail_numbering_hard_gaps_and_missing_meta_contract(has_target_filter: bool):
    prompt = build_system_prompt(
        ai_assist_enabled=True,
        has_target_direction_filter=has_target_filter,
        has_bottom_lines=True,
        has_bonus_preferences=True,
    )
    # Guardrail numbering must be contiguous starting at 1.
    guardrail_block = prompt.split("防误杀护栏（必须遵守）：\n", 1)[1].split("\n\n第二步", 1)[0]
    numbers = [int(m.group(1)) for m in re.finditer(r"^(\d+)\.\s", guardrail_block, flags=re.MULTILINE)]
    if has_target_filter:
        assert numbers == [1, 2, 3, 4]
    else:
        assert numbers == [1, 2]
        assert "4. 混合职责" not in guardrail_block

    # Missing meta contract tightening
    assert "job.missing_meta" in prompt
    assert "对应字段名未列出" in prompt

    # jd_hard_gaps concise phrase guidance
    assert "Kubernetes 容器编排" in prompt
    assert "3年以上后端经验" in prompt
    assert "本科及以上学历" in prompt
