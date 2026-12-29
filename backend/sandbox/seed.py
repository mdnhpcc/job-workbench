"""Deterministic offline seed generator for the «林清远» experience sandbox."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from playwright.async_api import async_playwright

from backend.collection.repository import SHANGHAI, canonical_json, sha256_text
from backend.db import connect, initialize_database, transaction
from backend.materials.contract import (
    ResumeChoice,
    greeting_review,
    validate_greeting_only,
    validate_greeting_safety,
)
from backend.materials.input_builder import build_material_input
from backend.materials.interview_records import create_interview_record
from backend.materials.materializer import assert_verbatim, materialize_resume
from backend.materials.prompts import GREETING_OUTPUT_SCHEMA_VERSION
from backend.materials.renderer import (
    ResumeRenderer,
    _render_html_on_context,
    _render_pdf_to_pngs,
    _sha,
    resolve_render_browser,
)
from backend.materials.repository import MaterialRepository
from backend.monitoring.store import ChatMonitorPolicyStore, ChatMonitorStateStore
from backend.platforms import compute_dedup_fingerprint, compute_jd_text_fingerprint
from backend.preparation.repository import load_valid_preparation
from backend.preparation.service import PreparationService
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import (
    CandidateFacts,
    JobPreferences,
    ParentSelection,
    ProjectFact,
    ResumeSelection,
    SourceRef,
    TextFact,
    NamedFact,
    WorkFact,
    payload_hash,
)
from backend.reviews.input_builder import build_review_input
from backend.reviews.policy import DEFAULT_POLICY
from backend.reviews.prompts import (
    INPUT_SCHEMA_VERSION,
    OUTPUT_SCHEMA_VERSION,
    REVIEWER_CONTRACT_VERSION,
    VALIDATION_VERSION,
    prompt_sha256_for_input,
)
from backend.reviews.repository import ReviewRepository
from backend.runtime_config import RuntimeConfig
from backend.settings.workspace_prefs import (
    CompanyBlacklistStore,
    JobNotesStore,
    WorkspaceModeStore,
)
from backend.usage_ledger import ModelUsageRepository


SANDBOX_PERSONA_NAME = "林清远"
SANDBOX_POLICY_THRESHOLD = 75
SANDBOX_BASE_LAYOUT = {
    "font_size_px": 12.0,
    "line_height": 1.42,
    "page_margin_mm": 11,
}


def _manual_src(locator: str) -> SourceRef:
    return SourceRef(kind="manual", locator=locator)


def _ts(now_dt: datetime, *, days_ago: int = 0, hours_ago: int = 0) -> str:
    return (now_dt - timedelta(days=days_ago, hours=hours_ago)).isoformat()


def _build_facts() -> tuple[CandidateFacts, ResumeSelection]:
    facts = CandidateFacts(
        basic_info=[
            NamedFact(id="b_name", label="姓名", text="林清远", source=_manual_src("basic:name")),
            NamedFact(
                id="b_title",
                label="目标方向",
                text="全栈 / AI 应用研发工程师",
                source=_manual_src("basic:title"),
            ),
            NamedFact(
                id="b_city",
                label="现居城市",
                text="广州",
                source=_manual_src("basic:city"),
                show_in_header=True,
            ),
            NamedFact(
                id="b_exp",
                label="工作年限",
                text="4 年",
                source=_manual_src("basic:exp"),
                show_in_header=True,
            ),
            NamedFact(
                id="b_phone",
                label="电话",
                text="138-0000-0000",
                source=_manual_src("basic:phone"),
                show_in_header=True,
            ),
            NamedFact(
                id="b_email",
                label="邮箱",
                text="linqingyuan@example.com",
                source=_manual_src("basic:email"),
                show_in_header=True,
            ),
        ],
        summary=[
            TextFact(
                id="sum_1",
                text="4 年全栈与 AI 应用研发经验，熟悉 Python、TypeScript、Vue 3 与 FastAPI 工程落地，长期负责企业知识库问答、智能工作流与研发效能平台从 0 到 1 交付。",
                source=_manual_src("summary:1"),
            ),
            TextFact(
                id="sum_2",
                text="注重业务稳定性与交付成本控制，具备 RAG 混合检索、模型路由容灾、Prompt 评测回归及容器化部署实践经验。",
                source=_manual_src("summary:2"),
            ),
        ],
        education=[
            TextFact(
                id="edu_1",
                text="2018.09 - 2022.06  华南理工大学  软件工程  本科（GPA 3.7/4.0）",
                source=_manual_src("education:1"),
            ),
        ],
        certificates=[
            TextFact(
                id="cert_1",
                text="AWS Certified Developer - Associate（示例证书）",
                source=_manual_src("cert:1"),
            ),
        ],
        skills=[
            TextFact(
                id="s_1",
                text="后端开发：熟练使用 Python、FastAPI、SQLAlchemy 与 Celery 构建异步 API 与任务编排服务，具备 SQLite/PostgreSQL 建模与查询调优经验。",
                source=_manual_src("skill:1"),
            ),
            TextFact(
                id="s_2",
                text="前端工程：熟练使用 Vue 3、TypeScript、Vite 与 Element Plus 构建中后台工作台，擅长状态管理、SSE 流式渲染与复杂表单交互。",
                source=_manual_src("skill:2"),
            ),
            TextFact(
                id="s_3",
                text="AI 应用与 RAG：熟悉大模型 API 接入、RAG 文档切片、向量与 BM25 混合检索、重排过滤及引用溯源链路建设。",
                source=_manual_src("skill:3"),
            ),
            TextFact(
                id="s_4",
                text="Agent 与工作流编排：具备多步工具调用、结构化 JSON 输出校验、失败重试与人工复核工作流设计经验。",
                source=_manual_src("skill:4"),
            ),
            TextFact(
                id="s_5",
                text="评测与成本优化：搭建过离线回归评测集与提示词版本管理机制，通过前缀缓存与分级路由降低模型调用成本。",
                source=_manual_src("skill:5"),
            ),
            TextFact(
                id="s_6",
                text="数据与缓存：熟悉 Redis、pgvector、Milvus 与对象存储，能够处理高并发读写、热点缓存与幂等去重问题。",
                source=_manual_src("skill:6"),
            ),
            TextFact(
                id="s_7",
                text="工程化与部署：熟练使用 Docker、Linux、Nginx、GitHub Actions 与 Playwright 完成 CI/CD 自动化发布与端到端回归测试。",
                source=_manual_src("skill:7"),
            ),
            TextFact(
                id="s_8",
                text="Node.js 与全栈协作：具备 Node.js 工程脚手架、OpenAPI 契约联调与接口性能压测经验，能独立推进前后端端到端交付。",
                source=_manual_src("skill:8"),
            ),
        ],
        work_experiences=[
            WorkFact(
                id="w_1",
                company="南粤智研科技有限公司（示例）",
                position="高级全栈开发工程师（AI 应用方向）",
                time="2023.07 - 至今",
                source=_manual_src("work:1"),
                content=[
                    TextFact(
                        id="w_1_1",
                        text="主导企业知识库 RAG 问答平台前后端架构设计与迭代，覆盖 12 个业务部门与 1800+ 内部日活用户，首字响应稳定在 1.2 秒内。",
                        source=_manual_src("work:1:1"),
                    ),
                    TextFact(
                        id="w_1_2",
                        text="建设多模型网关与提示词回归评测链路，通过前缀缓存与任务分级路由将月度推理 Token 成本下降 38%，接口可用性保持 99.9%。",
                        source=_manual_src("work:1:2"),
                    ),
                    TextFact(
                        id="w_1_3",
                        text="推动 FastAPI、Vue 3 与 Playwright 自动化回归流程落地，将核心发版前人工回归耗时从 2 天缩短至 45 分钟。",
                        source=_manual_src("work:1:3"),
                    ),
                    TextFact(
                        id="w_1_4",
                        text="负责对接产品、算法与客户成功团队，拆解企业私有化部署需求并完成 6 家重点客户现场上线交付。",
                        source=_manual_src("work:1:4"),
                    ),
                ],
            ),
            WorkFact(
                id="w_2",
                company="珠江云帆软件有限公司（示例）",
                position="全栈开发工程师",
                time="2022.07 - 2023.06",
                source=_manual_src("work:2"),
                content=[
                    TextFact(
                        id="w_2_1",
                        text="负责 B 端运营协作工作台前后端核心模块开发，独立交付审批流、看板筛选与数据导出功能，支撑 400+ 运营人员日常作业。",
                        source=_manual_src("work:2:1"),
                    ),
                    TextFact(
                        id="w_2_2",
                        text="重构高频统计接口并引入 Redis 缓存与索引优化，P95 查询延迟由 1.8 秒降至 260 毫秒。",
                        source=_manual_src("work:2:2"),
                    ),
                    TextFact(
                        id="w_2_3",
                        text="参与前端组件库规范建设与 TypeScript 类型迁移，减少联调返工问题约 30%。",
                        source=_manual_src("work:2:3"),
                    ),
                ],
            ),
        ],
        projects=[
            ProjectFact(
                id="p_1",
                name="企业知识库 RAG 智能问答平台",
                role="核心全栈负责人",
                time="2024.02 - 至今",
                tech_stack="Python / FastAPI / Vue 3 / TypeScript / pgvector / Redis / Docker",
                source=_manual_src("project:1"),
                content=[
                    TextFact(
                        id="p_1_1",
                        text="设计 PDF、Word 与 Markdown 混合文档解析切片流水线，结合向量与 BM25 双路召回及重排策略，问答 Top-3 命中率由 68% 提升至 89%。",
                        source=_manual_src("project:1:1"),
                    ),
                    TextFact(
                        id="p_1_2",
                        text="实现 SSE 流式对话工作台与原文引用高亮溯源功能，支持权限隔离检索与敏感信息脱敏输出。",
                        source=_manual_src("project:1:2"),
                    ),
                    TextFact(
                        id="p_1_3",
                        text="搭建基于 120 条业务黄金样本的离线评测脚本，每次提示词与切片参数调整均自动对比召回率、引用准确率与延迟。",
                        source=_manual_src("project:1:3"),
                    ),
                    TextFact(
                        id="p_1_4",
                        text="通过文档哈希去重、异步增量索引与缓存预热机制，将万篇文档全量建库耗时从 52 分钟压缩至 14 分钟。",
                        source=_manual_src("project:1:4"),
                    ),
                ],
            ),
            ProjectFact(
                id="p_2",
                name="智能工单分派与 Agent 编排工作台",
                role="技术负责人",
                time="2023.09 - 2024.08",
                tech_stack="Python / FastAPI / Vue 3 / Celery / PostgreSQL / Playwright",
                source=_manual_src("project:2"),
                content=[
                    TextFact(
                        id="p_2_1",
                        text="基于结构化 JSON 输出契约与工具调用编排，实现客服工单自动分类、字段抽取与建议草稿生成，人工分派耗时减少 54%。",
                        source=_manual_src("project:2:1"),
                    ),
                    TextFact(
                        id="p_2_2",
                        text="设计可插拔人工复核节点与失败重试补偿队列，确保外发操作 100% 经过人工确认，零误发事故。",
                        source=_manual_src("project:2:2"),
                    ),
                    TextFact(
                        id="p_2_3",
                        text="实现调用用量账本与超时降级策略，支持按业务线统计 Token 消耗与缓存命中率。",
                        source=_manual_src("project:2:3"),
                    ),
                ],
            ),
            ProjectFact(
                id="p_3",
                name="研发效能与自动化发布看板",
                role="核心开发",
                time="2022.10 - 2023.06",
                tech_stack="TypeScript / Vue 3 / Node.js / Python / Docker / GitHub Actions",
                source=_manual_src("project:3"),
                content=[
                    TextFact(
                        id="p_3_1",
                        text="聚合代码评审、构建状态与测试覆盖率数据，构建团队交付漏斗与瓶颈预警看板，覆盖 6 个研发小组。",
                        source=_manual_src("project:3:1"),
                    ),
                    TextFact(
                        id="p_3_2",
                        text="封装标准化 Docker 构建与灰度发布模板，使新服务上线配置时间由半天缩短至 20 分钟。",
                        source=_manual_src("project:3:2"),
                    ),
                    TextFact(
                        id="p_3_3",
                        text="集成 Playwright 端到端烟雾测试脚本，发布前自动拦截关键页面白屏与接口异常。",
                        source=_manual_src("project:3:3"),
                    ),
                ],
            ),
        ],
    )

    selection = ResumeSelection(
        projects=[
            ParentSelection(
                id="p_1",
                fixed=True,
                fixed_content_ids=["p_1_1", "p_1_2"],
                candidate_content_ids=["p_1_3", "p_1_4"],
                item_display_count=4,
            ),
            ParentSelection(
                id="p_2",
                fixed=True,
                fixed_content_ids=["p_2_1", "p_2_2"],
                candidate_content_ids=["p_2_3"],
                item_display_count=3,
            ),
            ParentSelection(
                id="p_3",
                fixed=False,
                fixed_content_ids=[],
                candidate_content_ids=["p_3_1", "p_3_2", "p_3_3"],
                item_display_count=3,
            ),
        ],
        fixed_skill_ids=["s_1", "s_2", "s_3", "s_4"],
        candidate_skill_ids=["s_5", "s_6", "s_7", "s_8"],
        work_experiences=[
            ParentSelection(
                id="w_1",
                fixed=True,
                fixed_content_ids=["w_1_1", "w_1_2"],
                candidate_content_ids=["w_1_3", "w_1_4"],
                item_display_count=4,
            ),
            ParentSelection(
                id="w_2",
                fixed=True,
                fixed_content_ids=["w_2_1"],
                candidate_content_ids=["w_2_2", "w_2_3"],
                item_display_count=3,
            ),
        ],
        project_display_count=3,
        project_item_display_count=4,
        skill_display_count=8,
        work_item_display_count=4,
        display_counts_confirmed=True,
        target_pages="1",
        work_subproject_order_mode="chronological",
    )
    return facts, selection


def _build_preferences() -> JobPreferences:
    return JobPreferences(
        target_directions=["AI 应用全栈工程师", "LLM 应用研发", "全栈开发工程师（Python/Vue）"],
        target_core_work="负责企业级 AI 应用、RAG 知识库、智能体工作流与全栈工作台从需求到上线的端到端开发与稳定性优化。",
        excluded_work="传统 ERP 实施运维、纯驻场外包、无研发属性的纯客服或纯销售支持岗位。",
        salary_range="20K-30K",
        salary_min_k=20,
        salary_max_k=30,
        hard_limits=["不接受单休或大小周长期加班", "不接受纯驻场外包岗位"],
        priorities=["优先周末双休且五险一金齐全", "优先 AI 应用核心业务与工程质量并重团队"],
        greeting_preference="",
        ai_assist_enabled=True,
    )


def _job_specs() -> list[dict[str, Any]]:
    return [
        {
            "key": "job_1",
            "platform": "boss",
            "ingest_mode": "connector",
            "stable_job_id": "sandbox_boss_01",
            "url": "https://www.zhipin.com/job_detail/sandbox01.html",
            "title": "AI 应用全栈工程师",
            "company": "星穹智联科技",
            "city": "广州",
            "salary": "22K-30K",
            "experience": "3-5年",
            "education": "本科",
            "hr_name": "林女士",
            "hr_title": "资深招聘经理",
            "created_days_ago": 8,
            "followup_status": "interviewable",
            "followup_days_ago": 2,
            "followup_note": "已完成技术一面，HR 约本周五技术二面。",
            "job_note": "业务线是企业级 RAG 智能客服，团队技术氛围不错，周末双休，入职六险一金。技术一面被追问了大规模向量分片与幻觉归因指标，二面前重点复习。",
            "jd_text": (
                "岗位职责：\n"
                "1. 负责企业级 AI 知识库 RAG 问答平台的前后端全栈架构设计与迭代开发。\n"
                "2. 基于 Python、FastAPI 与 Vue 3、TypeScript 实现 SSE 流式对话工作台及原文引用溯源功能。\n"
                "3. 搭建提示词回归评测集、多模型路由降级与调用成本监控体系，提升回答准确率与系统稳定性。\n"
                "4. 协同产品与算法团队推动重点客户私有化部署及工程交付。\n\n"
                "任职要求：\n"
                "1. 3年以上全栈研发经验，熟练掌握 Python（FastAPI）与 Vue 3/TypeScript。\n"
                "2. 有实际 RAG 检索增强、向量与 BM25 混合召回及文档切片流水线落地经验。\n"
                "3. 熟悉 Redis、PostgreSQL/pgvector 与 Docker 容器化部署，重视自动化测试与代码质量。\n"
                "4. 具备良好的业务拆解能力与跨团队沟通协作能力。\n\n"
                "福利待遇：\n"
                "周末双休，入职缴纳五险一金与补充医疗保险，年度体检，弹性打卡。"
            ),
            "review": {
                "kind": "full",
                "role_summary": "主导企业级 RAG 知识库与流式全栈工作台迭代",
                "scores": {
                    "core_responsibility_match": 43,
                    "transferable_capability": 22,
                    "hard_requirements_match": 13,
                    "tools_industry_match": 13,
                },
                "primary_reason": "核心职责与候选人企业知识库 RAG 平台、FastAPI/Vue 3 全栈及离线评测成本优化经历高度重合，硬门槛与技术栈几乎全匹配，优先争取面试。",
                "jd_hard_gaps": [],
                "bottom_line_checks": [
                    {"id": "B1", "status": "clear", "basis": "JD明确写明“周末双休”"},
                    {"id": "B2", "status": "clear", "basis": "JD为企业自研产品团队，未见外包要求"},
                ],
                "bonus_checks": [
                    {"id": "P1", "status": "match", "basis": "JD明确写明“周末双休”及“五险一金”"},
                    {"id": "P2", "status": "match", "basis": "JD明确强调自动化测试与离线评测"},
                ],
                "benefits": {
                    "work_schedule": {"category": "double_day_off", "basis": "JD明确写明“周末双休”"},
                    "social_insurance_housing_fund": {"category": "full", "basis": "JD明确写明“入职缴纳五险一金”"},
                },
            },
            "resume_theme": "modern-slate",
            "resume_choice": {
                "project_ids": ["p_1", "p_2", "p_3"],
                "project_content_ids": {
                    "p_1": ["p_1_1", "p_1_2", "p_1_3", "p_1_4"],
                    "p_2": ["p_2_1", "p_2_2", "p_2_3"],
                    "p_3": ["p_3_1", "p_3_3"],
                },
                "skill_ids": ["s_1", "s_2", "s_3", "s_4", "s_5", "s_6", "s_7", "s_8"],
                "work_content_ids": {
                    "w_1": ["w_1_1", "w_1_2", "w_1_3", "w_1_4"],
                    "w_2": ["w_2_1", "w_2_2"],
                },
            },
            "greeting": {
                "text": "做过企业知识库问答平台的前后端全栈开发，用 Python、FastAPI 和 Vue 3 落地了流式对话与原文引用溯源，也将推理成本降了近四成。方便具体聊聊这个岗位的业务场景吗？",
                "evidence_ids": ["p_1_2", "w_1_2"],
            },
            "hr_reply": {
                "latest_message": "林清远你好，团队看了你的 RAG 项目和全栈履历挺匹配的，本周五下午 3 点方便安排线上技术二面吗？",
                "unread_count": 1,
                "time_text": "昨天 16:42",
                "hours_ago": 22,
            },
        },
        {
            "key": "job_2",
            "platform": "boss",
            "ingest_mode": "connector",
            "stable_job_id": "sandbox_boss_02",
            "url": "https://www.zhipin.com/job_detail/sandbox02.html",
            "title": "高级全栈开发工程师（AI 方向）",
            "company": "云禾数据科技",
            "city": "深圳",
            "salary": "24K-32K",
            "experience": "3-5年",
            "education": "本科",
            "hr_name": "陈先生",
            "hr_title": "技术招聘专家",
            "created_days_ago": 6,
            "followup_status": "communicating",
            "followup_days_ago": 1,
            "followup_note": "HR 已索取简历 PDF，正在协调业务负责人评估。",
            "job_note": "深圳南山科技园，数据智能协作平台，允许每周一天远程办公。",
            "jd_text": (
                "岗位职责：\n"
                "1. 负责数据智能协作工作台的核心前后端模块设计与开发。\n"
                "2. 将大模型能力接入工单分类、字段抽取与报告草稿生成链路，保障输出可靠性与人工复核机制。\n"
                "3. 持续优化高频查询接口性能、Redis 缓存策略与任务异步调度稳定性。\n"
                "4. 与产品设计团队协作推进中后台体验升级与自动化回归测试。\n\n"
                "任职要求：\n"
                "1. 本科及以上学历，3年以上 Python/Node.js + Vue 3/TypeScript 全栈开发经验。\n"
                "2. 有 AI 应用落地或工作流编排经验，理解结构化输出校验与失败重试机制。\n"
                "3. 熟悉 PostgreSQL、Redis、Celery 与 Docker 部署流程。\n"
                "4. 具备线上性能优化和跨部门交付经验。\n\n"
                "福利待遇：\n"
                "周末双休，五险一金，年终奖金，餐饮补贴。"
            ),
            "review": {
                "kind": "full",
                "role_summary": "建设 AI 工单工作台与高性能全栈中后台",
                "scores": {
                    "core_responsibility_match": 40,
                    "transferable_capability": 22,
                    "hard_requirements_match": 13,
                    "tools_industry_match": 12,
                },
                "primary_reason": "智能工单自动分类、人工复核工作流及接口性能优化经验与岗位高度契合，技术栈完全覆盖，仅城市在深圳需沟通异地安排。",
                "jd_hard_gaps": [],
                "bottom_line_checks": [
                    {"id": "B1", "status": "clear", "basis": "JD明确写明“周末双休”"},
                    {"id": "B2", "status": "clear", "basis": "自研数据平台团队，无外包驻场要求"},
                ],
                "bonus_checks": [
                    {"id": "P1", "status": "match", "basis": "JD明确写明“周末双休，五险一金”"},
                    {"id": "P2", "status": "match", "basis": "强调可靠性与自动化回归"},
                ],
                "benefits": {
                    "work_schedule": {"category": "double_day_off", "basis": "JD明确写明“周末双休”"},
                    "social_insurance_housing_fund": {"category": "full", "basis": "JD明确写明“五险一金”"},
                },
            },
            "resume_theme": "classic-blue",
            "resume_choice": {
                "project_ids": ["p_2", "p_1"],
                "project_content_ids": {
                    "p_2": ["p_2_1", "p_2_2", "p_2_3"],
                    "p_1": ["p_1_1", "p_1_2", "p_1_3"],
                },
                "skill_ids": ["s_1", "s_2", "s_3", "s_4", "s_5", "s_6", "s_7"],
                "work_content_ids": {
                    "w_1": ["w_1_1", "w_1_2", "w_1_3"],
                    "w_2": ["w_2_1", "w_2_2", "w_2_3"],
                },
            },
            "greeting": {
                "text": "做过智能工单自动分类与草稿生成功能，把人工分派耗时降了超过五成，也设计过人工复核节点与失败重试补偿队列保障零误发。方便聊聊这个岗位目前的业务侧重吗？",
                "evidence_ids": ["p_2_1", "p_2_2"],
            },
            "hr_reply": {
                "latest_message": "收到啦，已经把你的简历转给业务线技术负责人了，预计明天下班前给你同步面试安排。",
                "unread_count": 0,
                "time_text": "今天 10:15",
                "hours_ago": 3,
            },
        },
        {
            "key": "job_3",
            "platform": "boss",
            "ingest_mode": "connector",
            "stable_job_id": "sandbox_boss_03",
            "url": "https://www.zhipin.com/job_detail/sandbox03.html",
            "title": "LLM 应用架构师",
            "company": "领航智能系统",
            "city": "广州",
            "salary": "26K-35K",
            "experience": "5年左右",
            "education": "本科",
            "hr_name": "周女士",
            "hr_title": "招聘负责人",
            "created_days_ago": 9,
            "followup_status": "rejected",
            "followup_days_ago": 3,
            "followup_note": "初筛后反馈更倾向有大规模推理集群与微调训练背景的候选人。",
            "job_note": "",
            "jd_text": (
                "岗位职责：\n"
                "1. 主导公司多租户大模型应用平台架构设计，负责高可用网关、RAG 与 Agent 引擎演进。\n"
                "2. 负责垂直行业模型微调与 LoRA 训练经验落地，结合业务评测集持续迭代效果。\n"
                "3. 设计 Kubernetes 大规模推理部署架构与 GPU 资源调度策略，优化吞吐与显存利用率。\n"
                "4. 指导跨端团队推进多模态文档解析经验在政企合同场景的应用。\n\n"
                "任职要求：\n"
                "1. 本科及以上学历，具备扎实的 Python 工程能力及全栈平台架构经验。\n"
                "2. 熟悉大模型应用评测、前缀缓存及分布式调度。\n"
                "3. 有实际模型微调与 LoRA 训练经验，了解 vLLM 或 Kubernetes 大规模推理部署。\n"
                "4. 有多模态文档解析经验者优先。\n\n"
                "福利待遇：\n"
                "周末双休，五险一金，技术分享津贴。"
            ),
            "review": {
                "kind": "full",
                "role_summary": "设计多租户大模型网关与私有化推理架构",
                "scores": {
                    "core_responsibility_match": 38,
                    "transferable_capability": 22,
                    "hard_requirements_match": 11,
                    "tools_industry_match": 13,
                },
                "primary_reason": "应用层 RAG、多模型网关与评测能力匹配度高，但岗位额外要求模型微调与 K8s 推理集群经验，存在硬性偏科风险，适合作为冲刺岗。",
                "jd_hard_gaps": [
                    "模型微调与 LoRA 训练经验",
                    "Kubernetes 大规模推理部署",
                    "多模态文档解析经验",
                ],
                "bottom_line_checks": [
                    {"id": "B1", "status": "clear", "basis": "JD明确写明“周末双休”"},
                    {"id": "B2", "status": "clear", "basis": "自研平台团队"},
                ],
                "bonus_checks": [
                    {"id": "P1", "status": "match", "basis": "JD明确写明“周末双休，五险一金”"},
                    {"id": "P2", "status": "match", "basis": "强调评测与工程稳定性"},
                ],
                "benefits": {
                    "work_schedule": {"category": "double_day_off", "basis": "JD明确写明“周末双休”"},
                    "social_insurance_housing_fund": {"category": "full", "basis": "JD明确写明“五险一金”"},
                },
            },
            "resume_theme": None,
            "resume_choice": None,
            "greeting": None,
            "hr_reply": None,
        },
        {
            "key": "job_4",
            "platform": "boss",
            "ingest_mode": "connector",
            "stable_job_id": "sandbox_boss_04",
            "url": "https://www.zhipin.com/job_detail/sandbox04.html",
            "title": "Python / Vue 全栈工程师",
            "company": "锐捷数科",
            "city": "广州",
            "salary": "20K-26K",
            "experience": "3-5年",
            "education": "本科",
            "hr_name": "黄先生",
            "hr_title": "HRBP",
            "created_days_ago": 3,
            "followup_status": "pending_contact",
            "followup_days_ago": 0,
            "followup_note": "",
            "job_note": "",
            "jd_text": (
                "岗位职责：\n"
                "1. 负责企业 SaaS 协作平台与内部 AI 辅助模块的日常研发与架构维护。\n"
                "2. 使用 FastAPI 构建后端 RESTful 接口与异步任务队列，结合 Vue 3 与 TypeScript 开发管理后台。\n"
                "3. 负责数据库表设计、查询优化及 Redis 热点缓存治理。\n"
                "4. 编写核心链路自动化测试，协同推进 Docker 与 Nginx 发布。\n\n"
                "任职要求：\n"
                "1. 3年以上 Python 与 Vue 3 全栈开发经验，代码规范扎实。\n"
                "2. 熟悉 PostgreSQL、Redis、Docker 与 CI/CD 流程。\n"
                "3. 有大模型 API 接入或知识库工具开发经验加分。\n\n"
                "福利待遇：\n"
                "周末双休，五险一金，带薪年假 10 天。"
            ),
            "review": {
                "kind": "full",
                "role_summary": "负责企业 SaaS 全栈模块与 AI 辅助工具",
                "scores": {
                    "core_responsibility_match": 37,
                    "transferable_capability": 21,
                    "hard_requirements_match": 13,
                    "tools_industry_match": 12,
                },
                "primary_reason": "FastAPI、Vue 3、Redis 及自动化发布经验高度契合，属于稳健对口岗，且带 AI 辅助工具加分空间。",
                "jd_hard_gaps": [],
                "bottom_line_checks": [
                    {"id": "B1", "status": "clear", "basis": "JD明确写明“周末双休”"},
                    {"id": "B2", "status": "clear", "basis": "产品自研 SaaS 团队"},
                ],
                "bonus_checks": [
                    {"id": "P1", "status": "match", "basis": "JD明确写明“周末双休，五险一金”"},
                    {"id": "P2", "status": "match", "basis": "强调自动化测试与 CI/CD"},
                ],
                "benefits": {
                    "work_schedule": {"category": "double_day_off", "basis": "JD明确写明“周末双休”"},
                    "social_insurance_housing_fund": {"category": "full", "basis": "JD明确写明“五险一金”"},
                },
            },
            "resume_theme": "ink-compact",
            "resume_choice": {
                "project_ids": ["p_3", "p_1", "p_2"],
                "project_content_ids": {
                    "p_3": ["p_3_1", "p_3_2", "p_3_3"],
                    "p_1": ["p_1_1", "p_1_2"],
                    "p_2": ["p_2_1", "p_2_2"],
                },
                "skill_ids": ["s_1", "s_2", "s_3", "s_4", "s_6", "s_7", "s_8"],
                "work_content_ids": {
                    "w_1": ["w_1_1", "w_1_2", "w_1_3"],
                    "w_2": ["w_2_1", "w_2_2", "w_2_3"],
                },
            },
            "greeting": {
                "text": "用 Python 做过 B 端运营协作工作台的前后端开发，交付过审批流与看板筛选，也用 Redis 缓存与索引优化压低了高频统计接口延迟。方便聊聊这个岗位的团队配置吗？",
                "evidence_ids": ["w_2_1", "w_2_2", "s_1"],
            },
            "hr_reply": None,
        },
        {
            "key": "job_5",
            "platform": "liepin",
            "ingest_mode": "connector",
            "stable_job_id": "sandbox_liepin_01",
            "url": "https://www.liepin.com/job/sandbox01.shtml",
            "title": "AI Agent 研发工程师",
            "company": "极光智算科技",
            "city": "深圳",
            "salary": "25K-35K",
            "experience": "3-5年",
            "education": "本科",
            "hr_name": "赵女士",
            "hr_title": "人才顾问",
            "created_days_ago": 10,
            "followup_status": "awaiting_reply",
            "followup_days_ago": 7,
            "followup_note": "已通过猎聘站内发送定制简历，等待用人部门反馈。",
            "job_note": "",
            "jd_text": (
                "岗位职责：\n"
                "1. 设计并开发面向研发与运营的多步骤 AI Agent 工具链与人工复核工作流。\n"
                "2. 构建结构化输出校验、失败补偿重试与调用成本观测账本。\n"
                "3. 协同推进模型微调与 LoRA 训练经验在垂直工单场景的效果提升。\n"
                "4. 参与 Kubernetes 大规模推理部署与服务弹性扩容建设。\n\n"
                "任职要求：\n"
                "1. 本科及以上学历，3年以上 Python 后端或全栈研发经验。\n"
                "2. 有实际 Agent 工具调用、工作流编排或 RAG 平台上线经历。\n"
                "3. 具备模型微调与 LoRA 训练经验或 Kubernetes 大规模推理部署经验者优先。\n\n"
                "福利待遇：\n"
                "周末双休，五险一金，绩效奖金。"
            ),
            "review": {
                "kind": "full",
                "role_summary": "研发多步工具调用 Agent 与可靠编排引擎",
                "scores": {
                    "core_responsibility_match": 40,
                    "transferable_capability": 22,
                    "hard_requirements_match": 12,
                    "tools_industry_match": 12,
                },
                "primary_reason": "候选人智能工单 Agent 编排、人工复核与 Token 用量观测经验高度对口，仅在模型微调与 K8s 推理部署上存在缺口。",
                "jd_hard_gaps": [
                    "模型微调与 LoRA 训练经验",
                    "Kubernetes 大规模推理部署",
                ],
                "bottom_line_checks": [
                    {"id": "B1", "status": "clear", "basis": "JD明确写明“周末双休”"},
                    {"id": "B2", "status": "clear", "basis": "科技公司直招"},
                ],
                "bonus_checks": [
                    {"id": "P1", "status": "match", "basis": "JD明确写明“周末双休，五险一金”"},
                    {"id": "P2", "status": "match", "basis": "强调工作流可靠性与观测"},
                ],
                "benefits": {
                    "work_schedule": {"category": "double_day_off", "basis": "JD明确写明“周末双休”"},
                    "social_insurance_housing_fund": {"category": "full", "basis": "JD明确写明“五险一金”"},
                },
            },
            "resume_theme": None,
            "resume_choice": None,
            "greeting": None,
            "hr_reply": None,
        },
        {
            "key": "job_6",
            "platform": "liepin",
            "ingest_mode": "connector",
            "stable_job_id": "sandbox_liepin_02",
            "url": "https://www.liepin.com/job/sandbox02.shtml",
            "title": "全栈研发工程师（研发效能方向）",
            "company": "启明软件",
            "city": "广州",
            "salary": "20K-28K",
            "experience": "3-5年",
            "education": "本科",
            "hr_name": "吴先生",
            "hr_title": "高级猎头",
            "created_days_ago": 4,
            "followup_status": "pending_contact",
            "followup_days_ago": 0,
            "followup_note": "",
            "job_note": "",
            "jd_text": (
                "岗位职责：\n"
                "1. 负责内部研发效能平台、CI/CD 流水线与发布看板的持续演进。\n"
                "2. 开发自动化测试调度模块与端到端烟雾测试集成能力。\n"
                "3. 逐步引入 AI 辅助代码评审与构建日志诊断功能。\n\n"
                "任职要求：\n"
                "1. 3年以上 TypeScript/Vue 3 及 Python 或 Node.js 全栈经验。\n"
                "2. 熟悉 Docker、GitHub Actions/GitLab CI 与 Playwright 自动化测试。\n"
                "3. 有交付效率指标看板或发布模板标准化经验。\n\n"
                "福利待遇：\n"
                "周末双休，五险一金，学习经费。"
            ),
            "review": {
                "kind": "full",
                "role_summary": "迭代研发效能平台与自动化发布测试工具",
                "scores": {
                    "core_responsibility_match": 35,
                    "transferable_capability": 21,
                    "hard_requirements_match": 12,
                    "tools_industry_match": 11,
                },
                "primary_reason": "研发效能看板、Docker 灰度模板与 Playwright 自动化回归经历完全对口，AI 辅助能力为加分项。",
                "jd_hard_gaps": [],
                "bottom_line_checks": [
                    {"id": "B1", "status": "clear", "basis": "JD明确写明“周末双休”"},
                    {"id": "B2", "status": "clear", "basis": "内部效能团队"},
                ],
                "bonus_checks": [
                    {"id": "P1", "status": "match", "basis": "JD明确写明“周末双休，五险一金”"},
                    {"id": "P2", "status": "match", "basis": "重视工程质量与自动化"},
                ],
                "benefits": {
                    "work_schedule": {"category": "double_day_off", "basis": "JD明确写明“周末双休”"},
                    "social_insurance_housing_fund": {"category": "full", "basis": "JD明确写明“五险一金”"},
                },
            },
            "resume_theme": None,
            "resume_choice": None,
            "greeting": {
                "text": "做过研发效能看板与自动化发布，用 Docker 灰度模板把新服务上线配置从半天缩到二十分钟，也用 Playwright 回归把发版前人工测试从两天压到四十五分钟。方便了解下该岗位的重点规划吗？",
                "evidence_ids": ["p_3_1", "p_3_2", "w_1_3"],
            },
            "hr_reply": None,
        },
        {
            "key": "job_7",
            "platform": "job51",
            "ingest_mode": "connector",
            "stable_job_id": "sandbox_job51_01",
            "url": "https://jobs.51job.com/guangzhou/sandbox01.html",
            "title": "AI 工程化全栈开发",
            "company": "华南智造云",
            "city": "广州",
            "salary": "18K-25K",
            "experience": "3-5年",
            "education": "本科",
            "hr_name": "刘女士",
            "hr_title": "招聘主管",
            "created_days_ago": 11,
            "followup_status": "offer",
            "followup_days_ago": 1,
            "followup_note": "已收到口头 Offer，等待书面薪酬方案邮件确认。",
            "job_note": "制造业知识问答与设备工单场景，节奏适中，通勤 25 分钟。",
            "jd_text": (
                "岗位职责：\n"
                "1. 负责工业知识库问答与设备报修工单系统的全栈开发与上线维护。\n"
                "2. 完成 PDF 技术手册解析、检索优化及前端流式展示。\n"
                "3. 参与客户现场私有化部署、接口监控与问题排查。\n\n"
                "任职要求：\n"
                "1. 3年以上 Python/FastAPI 与 Vue 3 开发经验。\n"
                "2. 有企业内部知识库或工单系统项目落地经历。\n"
                "3. 熟悉 Docker 与常见数据库索引优化。\n\n"
                "福利待遇：\n"
                "周末双休，五险一金，免费午餐与年度体检。"
            ),
            "review": {
                "kind": "full",
                "role_summary": "交付工业知识库问答与设备工单全栈系统",
                "scores": {
                    "core_responsibility_match": 37,
                    "transferable_capability": 21,
                    "hard_requirements_match": 12,
                    "tools_industry_match": 11,
                },
                "primary_reason": "文档解析检索、私有化部署交付与工单系统经历全部命中，虽行业背景偏制造业，但迁移难度很低。",
                "jd_hard_gaps": [],
                "bottom_line_checks": [
                    {"id": "B1", "status": "clear", "basis": "JD明确写明“周末双休”"},
                    {"id": "B2", "status": "clear", "basis": "自研工业云平台"},
                ],
                "bonus_checks": [
                    {"id": "P1", "status": "match", "basis": "JD明确写明“周末双休，五险一金”"},
                    {"id": "P2", "status": "unknown", "basis": "JD未说明自动化评测要求"},
                ],
                "benefits": {
                    "work_schedule": {"category": "double_day_off", "basis": "JD明确写明“周末双休”"},
                    "social_insurance_housing_fund": {"category": "full", "basis": "JD明确写明“五险一金”"},
                },
            },
            "resume_theme": "executive-pine",
            "resume_choice": {
                "project_ids": ["p_1", "p_2"],
                "project_content_ids": {
                    "p_1": ["p_1_1", "p_1_2", "p_1_4"],
                    "p_2": ["p_2_1", "p_2_2"],
                },
                "skill_ids": ["s_1", "s_2", "s_3", "s_4", "s_6", "s_7"],
                "work_content_ids": {
                    "w_1": ["w_1_1", "w_1_2", "w_1_4"],
                    "w_2": ["w_2_1", "w_2_2"],
                },
            },
            "greeting": {
                "text": "做过 PDF 与 Word 文档解析检索流水线，把问答命中率从 68% 提到 89%，也有 6 家重点客户企业私有化部署的现场上线交付经验。方便简单聊聊这个团队的日常业务吗？",
                "evidence_ids": ["w_1_4", "p_1_1"],
            },
            "hr_reply": None,
        },
        {
            "key": "job_8",
            "platform": "job51",
            "ingest_mode": "connector",
            "stable_job_id": "sandbox_job51_02",
            "url": "https://jobs.51job.com/foshan/sandbox02.html",
            "title": "Java 传统 ERP 实施工程师",
            "company": "宏达供应链管理",
            "city": "佛山",
            "salary": "12K-16K",
            "experience": "2-4年",
            "education": "大专",
            "hr_name": "孙先生",
            "hr_title": "人事专员",
            "created_days_ago": 5,
            "followup_status": "pending_contact",
            "followup_days_ago": 0,
            "followup_note": "",
            "job_note": "",
            "jd_text": (
                "岗位职责：\n"
                "1. 负责传统进销存 ERP 系统的客户现场驻场实施、单据配置与日常操作培训。\n"
                "2. 协助维护老旧 Java JSP 模块及 Oracle 存储过程报表。\n"
                "3. 配合客户做月底对账支持，需适应单休及出差驻场。\n\n"
                "任职要求：\n"
                "1. 熟悉基础 SQL 与传统 ERP 实施流程。\n"
                "2. 能接受长期客户现场驻场办公与单休。\n\n"
                "福利待遇：\n"
                "单休，仅五险。"
            ),
            "review": {
                "kind": "early_exit",
                "early_exit_type": "non_target_direction",
                "early_exit_reason": "岗位核心主责为传统 ERP 驻场实施与老旧报表维护，明确落入候选人排除方向且为单休。",
            },
            "resume_theme": None,
            "resume_choice": None,
            "greeting": None,
            "hr_reply": None,
        },
        {
            "key": "job_9",
            "platform": "zhilian",
            "ingest_mode": "connector",
            "stable_job_id": "sandbox_zl_01",
            "url": "https://jobs.zhaopin.com/sandbox01.htm",
            "title": "大模型应用开发工程师",
            "company": "蓝海数智科技",
            "city": "广州",
            "salary": "20K-28K",
            "experience": "3-5年",
            "education": "本科",
            "hr_name": "郑女士",
            "hr_title": "招聘经理",
            "created_days_ago": 4,
            "followup_status": "pending_contact",
            "followup_days_ago": 0,
            "followup_note": "",
            "job_note": "",
            "jd_text": (
                "岗位职责：\n"
                "1. 负责多模态文档解析经验在票据识别与合同审核流程中的工程化落地。\n"
                "2. 承担领域模型微调与 LoRA 训练经验任务，评估垂直场景准确率。\n"
                "3. 协同运维完成 Kubernetes 大规模推理部署与模型服务监控。\n\n"
                "任职要求：\n"
                "1. 熟悉 Python 与 PyTorch，具备模型微调与 LoRA 训练经验。\n"
                "2. 熟悉 Kubernetes 大规模推理部署或 Triton 推理加速。\n"
                "3. 有多模态文档解析经验者优先。\n\n"
                "福利待遇：\n"
                "周末双休，五险一金。"
            ),
            "review": {
                "kind": "full",
                "role_summary": "主攻多模态解析与垂直模型微调部署",
                "scores": {
                    "core_responsibility_match": 32,
                    "transferable_capability": 21,
                    "hard_requirements_match": 10,
                    "tools_industry_match": 11,
                },
                "primary_reason": "虽同属大模型领域，但主责偏模型微调、多模态解析与 K8s 推理部署，与候选人应用层全栈优势错位，未达 75 分推荐门槛。",
                "jd_hard_gaps": [
                    "模型微调与 LoRA 训练经验",
                    "Kubernetes 大规模推理部署",
                    "多模态文档解析经验",
                ],
                "bottom_line_checks": [
                    {"id": "B1", "status": "clear", "basis": "JD明确写明“周末双休”"},
                    {"id": "B2", "status": "clear", "basis": "自研科技团队"},
                ],
                "bonus_checks": [
                    {"id": "P1", "status": "match", "basis": "JD明确写明“周末双休，五险一金”"},
                    {"id": "P2", "status": "unknown", "basis": "JD未说明工程测试规范"},
                ],
                "benefits": {
                    "work_schedule": {"category": "double_day_off", "basis": "JD明确写明“周末双休”"},
                    "social_insurance_housing_fund": {"category": "full", "basis": "JD明确写明“五险一金”"},
                },
            },
            "resume_theme": None,
            "resume_choice": None,
            "greeting": None,
            "hr_reply": None,
        },
        {
            "key": "job_10",
            "platform": "other",
            "ingest_mode": "manual",
            "stable_job_id": "manual_sandbox_01",
            "url": None,
            "title": "AI 产品工程全栈（远程/混合）",
            "company": "清风创新实验室",
            "city": "广州",
            "salary": "22K-28K",
            "experience": "3-5年",
            "education": "本科",
            "hr_name": "",
            "hr_title": "",
            "created_days_ago": 2,
            "followup_status": "pending_contact",
            "followup_days_ago": 0,
            "followup_note": "",
            "job_note": "",
            "jd_text": (
                "岗位职责：\n"
                "1. 从 0 到 1 负责 AI 协作生产力工具的前后端全栈开发，支持快速原型验证与迭代。\n"
                "2. 构建提示词版本评测、流式对话交互与人工确认工作流，关注成本与延迟体验。\n"
                "3. 参与端到端自动化测试与小团队高效发布流程。\n\n"
                "任职要求：\n"
                "1. 3年以上 Python（FastAPI）与 Vue 3/TypeScript 全栈经验，自驱力强。\n"
                "2. 有实际 RAG 或 Agent 应用上线经验，注重用户交互细节。\n"
                "3. 熟悉 Docker、Redis 与自动化回归测试，支持远程或混合办公。\n\n"
                "福利待遇：\n"
                "周末双休，五险一金，远程混合办公。"
            ),
            "review": {
                "kind": "full",
                "role_summary": "从零迭代 AI 生产力工具与评测工作流",
                "scores": {
                    "core_responsibility_match": 41,
                    "transferable_capability": 22,
                    "hard_requirements_match": 13,
                    "tools_industry_match": 12,
                },
                "primary_reason": "从 0 到 1 打造 AI 产品工作台、离线回归评测与人工确认机制的经验高度契合，远程混合办公模式也很匹配偏好。",
                "jd_hard_gaps": [],
                "bottom_line_checks": [
                    {"id": "B1", "status": "clear", "basis": "JD明确写明“周末双休”"},
                    {"id": "B2", "status": "clear", "basis": "创新实验室直招"},
                ],
                "bonus_checks": [
                    {"id": "P1", "status": "match", "basis": "JD明确写明“周末双休，五险一金”"},
                    {"id": "P2", "status": "match", "basis": "强调自动化测试与成本体验"},
                ],
                "benefits": {
                    "work_schedule": {"category": "double_day_off", "basis": "JD明确写明“周末双休”"},
                    "social_insurance_housing_fund": {"category": "full", "basis": "JD明确写明“五险一金”"},
                },
            },
            "resume_theme": None,
            "resume_choice": None,
            "greeting": {
                "text": "做过从零落地的企业 AI 问答与工单编排工作台，搭建过离线评测脚本对比召回率与延迟，也设计过人工复核节点确保零误发。方便沟通下这个远程混合岗位吗？",
                "evidence_ids": ["sum_1", "p_1_3", "p_2_2"],
            },
            "hr_reply": None,
        },
    ]


async def _render_batch_single_browser(
    renderer: ResumeRenderer,
    render_tasks: list[tuple[str, str, dict[str, Any], dict[str, Any]]],
) -> dict[str, dict[str, Any]]:
    """Render all sandbox resumes reusing one headless Chromium instance."""
    browser_executable = resolve_render_browser(renderer.browser)
    results: dict[str, dict[str, Any]] = {}
    renderer.root.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(executable_path=str(browser_executable), headless=True)
        try:
            context = await browser.new_context(service_workers="block")
            try:
                for request_id, resume_id, content, layout in render_tasks:
                    output, source_mode = renderer._compile_html(content, layout)
                    request_root = renderer.root / request_id
                    request_root.mkdir(parents=True, exist_ok=True)
                    target = request_root / resume_id
                    target.mkdir(parents=True, exist_ok=False)
                    html_path = target / "resume.html"
                    pdf_path = target / "resume.pdf"
                    with html_path.open("x", encoding="utf-8", newline="\n") as stream:
                        stream.write(output)
                    await _render_html_on_context(context, html_path, pdf_path, renderer.regular, renderer.bold)
                    pages, width, height, fill_ratio = renderer._inspect_pdf(pdf_path, source_mode, content)
                    _render_pdf_to_pngs(pdf_path, target, pages, renderer.pdftoppm)
                    images = []
                    for index in range(1, pages + 1):
                        img_path = target / f"page-{index}.png"
                        images.append(
                            {
                                "page": index,
                                "path": str(img_path),
                                "bytes": img_path.stat().st_size,
                                "sha256": _sha(img_path),
                            }
                        )
                    pdf_meta: dict[str, Any] = {
                        "path": str(pdf_path),
                        "bytes": pdf_path.stat().st_size,
                        "sha256": _sha(pdf_path),
                        "page_count": pages,
                        "a4_points": [width, height],
                    }
                    if fill_ratio is not None:
                        pdf_meta["last_page_fill_ratio"] = fill_ratio
                    results[resume_id] = {
                        "html": {
                            "path": str(html_path),
                            "bytes": html_path.stat().st_size,
                            "sha256": _sha(html_path),
                        },
                        "pdf": pdf_meta,
                        "pages": images,
                    }
            finally:
                await context.close()
        finally:
            await browser.close()
    return results


def _insert_job_with_prep(
    db_path: Path,
    prep_service: PreparationService,
    spec: dict[str, Any],
    *,
    created_at: str,
) -> tuple[int, int, int]:
    raw_jd = str(spec["jd_text"])
    is_manual = spec["ingest_mode"] == "manual"
    card = {
        "stable_job_id": spec["stable_job_id"],
        "url": spec["url"] or "",
        "title": spec["title"],
        "company": spec["company"],
        "city": spec["city"],
        "salary": spec["salary"],
        "experience": spec["experience"],
        "education": spec["education"],
        "employment_type": "全职",
    }
    payload_json, source_hash, metadata_json, metadata_hash = prep_service._build(
        raw_jd, card, allow_limited_manual=is_manual
    )
    dedup_fp = compute_dedup_fingerprint(spec["company"], spec["title"], spec["city"]) or compute_jd_text_fingerprint(raw_jd)

    with transaction(db_path) as cx:
        job_id = int(
            cx.execute(
                """INSERT INTO jobs(
                    platform, stable_job_id, normalized_url, title, company,
                    availability, ingest_mode, dedup_fingerprint, created_at, updated_at, city, salary
                ) VALUES(?,?,?,?,?,'active',?,?,?,?,?,?)""",
                (
                    spec["platform"],
                    spec["stable_job_id"],
                    spec["url"],
                    spec["title"],
                    spec["company"],
                    spec["ingest_mode"],
                    dedup_fp,
                    created_at,
                    created_at,
                    spec["city"],
                    spec["salary"],
                ),
            ).lastrowid
        )
        detail_id = int(
            cx.execute(
                """INSERT INTO job_detail_versions(
                    job_id, source_sha256, source_summary_json, qualified_text, acquired_at, created_at
                ) VALUES(?,?,?,?,?,?)""",
                (job_id, source_hash, metadata_json, raw_jd, created_at, created_at),
            ).lastrowid
        )
        prep_id = prep_service._preparation_id(
            cx,
            detail_id=detail_id,
            source_hash=source_hash,
            metadata_hash=metadata_hash,
            payload_json=payload_json,
        )
        cx.execute(
            "UPDATE jobs SET current_detail_version_id=?, current_preparation_id=? WHERE id=?",
            (detail_id, prep_id, job_id),
        )
        if spec.get("hr_name"):
            cx.execute(
                """INSERT INTO job_chat_bindings(
                    job_id, hr_name, hr_title, hr_active, encrypt_boss_id, observed_company, source, updated_at
                ) VALUES(?,?,?,?,?,?,?,?)""",
                (
                    job_id,
                    spec["hr_name"],
                    spec.get("hr_title", "HR"),
                    "刚刚活跃",
                    f"enc_{spec['stable_job_id']}",
                    spec["company"],
                    "collection",
                    created_at,
                ),
            )
    return job_id, detail_id, prep_id


def _seed_usage_ledger(db_path: Path, now_dt: datetime) -> None:
    """Seed exact model_usage_daily rows matching seeded calls: screening=10, resume_selection=4, greeting=6."""
    repo = ModelUsageRepository(db_path)
    day_0 = now_dt
    day_1 = now_dt - timedelta(days=1)
    day_2 = now_dt - timedelta(days=2)

    # 10 screening calls across 3 days
    for idx in range(10):
        when = day_2 if idx < 4 else (day_1 if idx < 7 else day_0)
        prompt = 1900 + idx * 45
        hit = int(prompt * 0.65)
        miss = prompt - hit
        completion = 280 + idx * 12
        repo.record_model_call(
            {
                "stage": "screening",
                "response_model": "deepseek-chat",
                "outcome": "success",
                "prompt_tokens": prompt,
                "prompt_cache_hit_tokens": hit,
                "prompt_cache_miss_tokens": miss,
                "completion_tokens": completion,
                "total_tokens": prompt + completion,
                "reasoning_tokens": 0,
            },
            now=when,
        )

    # 4 resume_selection calls across 2 days
    for idx in range(4):
        when = day_1 if idx < 2 else day_0
        prompt = 2600 + idx * 80
        hit = int(prompt * 0.72)
        miss = prompt - hit
        completion = 240 + idx * 15
        repo.record_model_call(
            {
                "stage": "resume_selection",
                "response_model": "deepseek-chat",
                "outcome": "success",
                "prompt_tokens": prompt,
                "prompt_cache_hit_tokens": hit,
                "prompt_cache_miss_tokens": miss,
                "completion_tokens": completion,
                "total_tokens": prompt + completion,
                "reasoning_tokens": 0,
            },
            now=when,
        )

    # 6 greeting calls across 2 days
    for idx in range(6):
        when = day_1 if idx < 3 else day_0
        prompt = 1350 + idx * 30
        hit = int(prompt * 0.68)
        miss = prompt - hit
        completion = 95 + idx * 6
        repo.record_model_call(
            {
                "stage": "greeting",
                "response_model": "deepseek-chat",
                "outcome": "success",
                "prompt_tokens": prompt,
                "prompt_cache_hit_tokens": hit,
                "prompt_cache_miss_tokens": miss,
                "completion_tokens": completion,
                "total_tokens": prompt + completion,
                "reasoning_tokens": 0,
            },
            now=when,
        )


def _insert_followup_chain(
    db_path: Path,
    job_id: int,
    final_status: str,
    *,
    final_created_at: str,
    note: str,
    resume_version_id: str | None = None,
) -> None:
    if final_status == "pending_contact":
        return
    with transaction(db_path) as cx:
        if final_status == "awaiting_reply":
            cx.execute(
                """INSERT INTO job_followup_status_versions(
                    job_id, status, previous_status, source, note, created_at, resume_version_id
                ) VALUES(?, 'awaiting_reply', 'pending_contact', 'manual', ?, ?, ?)""",
                (job_id, note, final_created_at, resume_version_id),
            )
            return

        # For communicating / interviewable / offer / rejected, record realistic transition timestamps.
        dt_final = datetime.fromisoformat(final_created_at)
        t_await = (dt_final - timedelta(days=3)).isoformat()
        cx.execute(
            """INSERT INTO job_followup_status_versions(
                job_id, status, previous_status, source, note, created_at, resume_version_id
            ) VALUES(?, 'awaiting_reply', 'pending_contact', 'manual', '已沟通投递', ?, ?)""",
            (job_id, t_await, resume_version_id),
        )
        if final_status == "rejected":
            cx.execute(
                """INSERT INTO job_followup_status_versions(
                    job_id, status, previous_status, source, note, created_at, resume_version_id
                ) VALUES(?, 'rejected', 'awaiting_reply', 'manual', ?, ?, NULL)""",
                (job_id, note, final_created_at),
            )
            return
        t_comm = (dt_final - timedelta(days=2)).isoformat() if final_status != "communicating" else final_created_at
        cx.execute(
            """INSERT INTO job_followup_status_versions(
                job_id, status, previous_status, source, note, created_at, resume_version_id
            ) VALUES(?, 'communicating', 'awaiting_reply', 'manual', ?, ?, ?)""",
            (job_id, note if final_status == "communicating" else "HR 已回复并推进沟通", t_comm, resume_version_id),
        )
        if final_status == "communicating":
            return
        t_int = (dt_final - timedelta(days=1)).isoformat() if final_status == "offer" else final_created_at
        cx.execute(
            """INSERT INTO job_followup_status_versions(
                job_id, status, previous_status, source, note, created_at, resume_version_id
            ) VALUES(?, 'interviewable', 'communicating', 'manual', ?, ?, ?)""",
            (job_id, note if final_status == "interviewable" else "已进入面试流程", t_int, resume_version_id),
        )
        if final_status == "offer":
            cx.execute(
                """INSERT INTO job_followup_status_versions(
                    job_id, status, previous_status, source, note, created_at, resume_version_id
                ) VALUES(?, 'offer', 'interviewable', 'manual', ?, ?, NULL)""",
                (job_id, note, final_created_at),
            )


def seed_linqingyuan_sandbox(sandbox_root: Path, config: RuntimeConfig) -> dict[str, Any]:
    """Create and seed an isolated «林清远» SQLite database, JSON prefs, and rendered resumes."""
    started = time.perf_counter()
    now_dt = datetime.now(SHANGHAI)

    db_dir = sandbox_root / "db"
    materials_root = sandbox_root / "materials"
    imports_root = sandbox_root / "imports"
    logs_root = sandbox_root / "logs"
    for directory in (sandbox_root, db_dir, materials_root, imports_root, logs_root):
        directory.mkdir(parents=True, exist_ok=True)

    db_path = db_dir / "workbench.sqlite3"
    initialize_database(db_path)

    # 1. Set scoring policy threshold to 75 (matching brief requirement: 74 < 75 not passed)
    policy_payload = {**DEFAULT_POLICY, "threshold": SANDBOX_POLICY_THRESHOLD}
    policy_raw = canonical_json(policy_payload)
    policy_id = "policy-sandbox-v2"
    with transaction(db_path) as cx:
        cx.execute(
            "INSERT INTO scoring_policy_versions(id, schema_version, payload_json, payload_sha256, created_at) "
            "VALUES(?, 'scoring-policy-v2', ?, ?, ?)",
            (policy_id, policy_raw, sha256_text(policy_raw), _ts(now_dt, days_ago=12)),
        )

    # 2. Seed candidate profile (facts, selection with display_counts_confirmed=True, preferences)
    profile_repo = ProfileRepository(db_path)
    facts, selection = _build_facts()
    prefs = _build_preferences()
    fact_record, selection_record = profile_repo.publish_fact(
        facts,
        selection,
        {"kind": "manual", "note": "内置「林清远」体验沙盒示例资料"},
        expected_fact_id=None,
    )
    pref_record = profile_repo.save_preference(prefs, expected_id=None)

    facts_dict = fact_record["payload"]
    selection_dict = selection_record["payload"]
    prefs_dict = pref_record["payload"]

    # 3. Seed 10 jobs + detail_versions + shared_jd_preparations
    prep_service = PreparationService(db_path)
    specs = _job_specs()
    job_meta: dict[str, dict[str, Any]] = {}
    for spec in specs:
        created_at = _ts(now_dt, days_ago=int(spec["created_days_ago"]))
        job_id, detail_id, prep_id = _insert_job_with_prep(db_path, prep_service, spec, created_at=created_at)
        job_meta[spec["key"]] = {
            "spec": spec,
            "job_id": job_id,
            "detail_id": detail_id,
            "prep_id": prep_id,
            "created_at": created_at,
        }

    # 4. Seed screening batch + 10 review items (strictly hashed & matching prompt/schema versions)
    review_repo = ReviewRepository(db_path)
    policy = review_repo.current_policy()
    batch_id = f"review-sandbox-{uuid.uuid4().hex[:10]}"
    selection_snapshot = [
        {
            "job_id": meta["job_id"],
            "job_ref": meta["spec"]["stable_job_id"],
            "title": meta["spec"]["title"],
            "company": meta["spec"]["company"],
        }
        for meta in job_meta.values()
    ]
    selection_snap_json = canonical_json(selection_snapshot)
    batch_created_at = _ts(now_dt, days_ago=4)
    batch_finished_at = _ts(now_dt, days_ago=4, hours_ago=-1)

    with transaction(db_path) as cx:
        cx.execute(
            """INSERT INTO review_batches(
                id, mode, selection_snapshot_json, selection_snapshot_sha256,
                concurrency_limit, status, stop_reason, reasoning_effort,
                auto_generate_greetings, created_at, started_at, finished_at
            ) VALUES(?, 'fake', ?, ?, 5, 'completed', '', 'high', 0, ?, ?, ?)""",
            (
                batch_id,
                selection_snap_json,
                sha256_text(selection_snap_json),
                batch_created_at,
                batch_created_at,
                batch_finished_at,
            ),
        )

    for key, meta in job_meta.items():
        spec = meta["spec"]
        with connect(db_path) as cx:
            job_row = cx.execute("SELECT * FROM jobs WHERE id=?", (meta["job_id"],)).fetchone()
            detail_row = cx.execute("SELECT * FROM job_detail_versions WHERE id=?", (meta["detail_id"],)).fetchone()
        assert job_row is not None and detail_row is not None
        metadata_raw = canonical_json(json.loads(detail_row["source_summary_json"]))
        preparation = load_valid_preparation(
            db_path,
            meta["prep_id"],
            expected_source_sha256=str(detail_row["source_sha256"]),
            expected_metadata_sha256=sha256_text(metadata_raw),
        )
        metadata = json.loads(metadata_raw)
        review_input = build_review_input(
            job={**dict(job_row), "employment_type": metadata.get("employment_type", "unknown")},
            preparation=preparation,
            fact_version_id=str(fact_record["id"]),
            facts=facts_dict,
            preference_version_id=str(pref_record["id"]),
            preferences=prefs_dict,
        )
        input_json = canonical_json(review_input)
        input_sha = sha256_text(input_json)
        item_prompt_sha = prompt_sha256_for_input(review_input)
        rev = spec["review"]
        finished_at = _ts(now_dt, days_ago=min(int(spec["created_days_ago"]), 3), hours_ago=2)

        with transaction(db_path) as cx:
            item_id = int(
                cx.execute(
                    """INSERT INTO review_items(
                        batch_id, job_id, preparation_id, detail_version_id, fact_version_id,
                        preference_version_id, starting_policy_id, completion_policy_id,
                        reviewer_contract_version, input_schema_version, output_schema_version,
                        prompt_sha256, validation_version, input_payload_json, input_sha256,
                        status, error_code, invocation_count, correction_count, created_at, started_at, finished_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'pending','',1,0,?,?,?)""",
                    (
                        batch_id,
                        meta["job_id"],
                        meta["prep_id"],
                        meta["detail_id"],
                        fact_record["id"],
                        pref_record["id"],
                        policy["id"],
                        policy["id"],
                        REVIEWER_CONTRACT_VERSION,
                        INPUT_SCHEMA_VERSION,
                        OUTPUT_SCHEMA_VERSION,
                        item_prompt_sha,
                        VALIDATION_VERSION,
                        input_json,
                        input_sha,
                        batch_created_at,
                        batch_created_at,
                        finished_at,
                    ),
                ).lastrowid
            )
            if rev["kind"] == "early_exit":
                result_obj = {
                    "schema_version": OUTPUT_SCHEMA_VERSION,
                    "decision_type": "early_exit",
                    "early_exit_type": rev["early_exit_type"],
                    "early_exit_reason": rev["early_exit_reason"],
                    "base_score": None,
                }
                cx.execute(
                    """UPDATE review_items SET status='early_exit',
                        early_exit_type=?, early_exit_reason=?,
                        base_score=NULL, output_sha256=?
                    WHERE id=?""",
                    (
                        rev["early_exit_type"],
                        rev["early_exit_reason"],
                        sha256_text(canonical_json(result_obj)),
                        item_id,
                    ),
                )
            else:
                scores = rev["scores"]
                base_score = sum(scores.values())
                result_obj = {
                    "schema_version": OUTPUT_SCHEMA_VERSION,
                    "decision_type": "full",
                    "role_summary": rev["role_summary"],
                    "scores": scores,
                    "primary_reason": rev["primary_reason"],
                    "jd_hard_gaps": rev["jd_hard_gaps"],
                    "bottom_line_checks": rev["bottom_line_checks"],
                    "bonus_checks": rev["bonus_checks"],
                    "benefits": rev["benefits"],
                    "base_score": base_score,
                }
                cx.execute(
                    """UPDATE review_items SET status='success',
                        core_responsibility_match=?, transferable_capability=?,
                        hard_requirements_match=?, tools_industry_match=?,
                        role_summary=?, base_score=?, primary_reason=?,
                        bottom_line_checks_json=?, bonus_checks_json=?,
                        benefits_json=?, jd_hard_gaps_json=?, output_sha256=?
                    WHERE id=?""",
                    (
                        scores["core_responsibility_match"],
                        scores["transferable_capability"],
                        scores["hard_requirements_match"],
                        scores["tools_industry_match"],
                        rev["role_summary"],
                        base_score,
                        rev["primary_reason"],
                        canonical_json(rev["bottom_line_checks"]),
                        canonical_json(rev["bonus_checks"]),
                        canonical_json(rev["benefits"]),
                        canonical_json(rev["jd_hard_gaps"]),
                        sha256_text(canonical_json(result_obj)),
                        item_id,
                    ),
                )
        meta["review_item_id"] = item_id

    # 5. Prepare 4 resumes (single Chromium session) + 6 verified greetings
    material_repo = MaterialRepository(db_path)
    renderer = ResumeRenderer(
        materials_root=materials_root,
        template_path=config.project_root / "templates/resume_v1.html",
        browser=config.chromium_path,
        pdfinfo=config.pdfinfo_path,
        pdftoppm=config.pdftoppm_path,
        regular_font=config.regular_font_path,
        bold_font=config.bold_font_path,
    )

    render_tasks: list[tuple[str, str, dict[str, Any], dict[str, Any]]] = []
    material_plans: list[dict[str, Any]] = []

    for key, meta in job_meta.items():
        spec = meta["spec"]
        has_resume = spec.get("resume_theme") is not None and spec.get("resume_choice") is not None
        has_greeting = spec.get("greeting") is not None
        if not has_resume and not has_greeting:
            continue

        request_kind = "both" if (has_resume and has_greeting) else ("resume" if has_resume else "greeting")
        frozen, _ = material_repo._snapshot(
            meta["job_id"],
            meta["review_item_id"],
            "",
            request_kind=request_kind,
        )
        frozen_raw = canonical_json(frozen)
        request_id = f"material_sb_{key}"
        layout = dict(SANDBOX_BASE_LAYOUT)
        if has_resume and spec["resume_theme"] != "classic-blue":
            layout["theme_id"] = spec["resume_theme"]

        plan: dict[str, Any] = {
            "key": key,
            "meta": meta,
            "spec": spec,
            "request_id": request_id,
            "request_kind": request_kind,
            "frozen": frozen,
            "frozen_raw": frozen_raw,
            "layout": layout,
            "resume_id": None,
            "resume_content": None,
            "greeting_text": None,
            "greeting_evidence": None,
            "greeting_review_status": None,
        }

        if has_resume:
            resume_id = f"resume_sb_{key}"
            choice = ResumeChoice.model_validate(spec["resume_choice"])
            content = materialize_resume(frozen, choice)
            assert_verbatim(content, frozen)
            render_tasks.append((request_id, resume_id, content, layout))
            plan["resume_id"] = resume_id
            plan["resume_content"] = content

        if has_greeting:
            g_spec = spec["greeting"]
            g_text = str(g_spec["text"]).strip()
            g_eids = list(g_spec["evidence_ids"])
            raw_g = canonical_json(
                {
                    "schema_version": GREETING_OUTPUT_SCHEMA_VERSION,
                    "text": g_text,
                    "evidence_ids": g_eids,
                }
            )
            validated_g = validate_greeting_only(raw_g, frozen)
            validate_greeting_safety(validated_g.text)
            g_status, _ = greeting_review(validated_g.text)
            assert g_status == "ready", f"Sandbox greeting for {key} not ready: {g_text}"
            plan["greeting_text"] = validated_g.text
            plan["greeting_evidence"] = list(validated_g.evidence_ids)
            plan["greeting_review_status"] = g_status

        material_plans.append(plan)

    render_start = time.perf_counter()
    rendered_artifacts = asyncio.run(_render_batch_single_browser(renderer, render_tasks))
    render_seconds = round(time.perf_counter() - render_start, 3)

    resume_id_by_key: dict[str, str] = {}
    for plan in material_plans:
        key = plan["key"]
        meta = plan["meta"]
        req_id = plan["request_id"]
        created_at = _ts(now_dt, days_ago=min(int(plan["spec"]["created_days_ago"]), 3), hours_ago=1)
        has_resume = plan["resume_id"] is not None
        has_greeting = plan["greeting_text"] is not None
        with transaction(db_path) as cx:
            cx.execute(
                """INSERT INTO material_requests(
                    id, job_id, detail_version_id, preparation_id, fact_version_id,
                    preference_version_id, selection_version_id, review_item_id,
                    parent_request_id, parent_resume_version_id, mode, request_kind,
                    status, resume_status, greeting_status, error_code, correction_count,
                    frozen_input_json, frozen_input_sha256, layout_json,
                    created_at, started_at, finished_at
                ) VALUES(?,?,?,?,?,?,?,?,NULL,NULL,'fake',?,'completed',?,?,'',0,?,?,?,?,?,?)""",
                (
                    req_id,
                    meta["job_id"],
                    meta["detail_id"],
                    meta["prep_id"],
                    fact_record["id"],
                    pref_record["id"],
                    selection_record["id"],
                    meta["review_item_id"],
                    plan["request_kind"],
                    "success" if has_resume else "skipped",
                    "success" if has_greeting else "skipped",
                    plan["frozen_raw"],
                    sha256_text(plan["frozen_raw"]),
                    canonical_json(plan["layout"]),
                    created_at,
                    created_at,
                    created_at,
                ),
            )
            if has_resume:
                resume_id = plan["resume_id"]
                content_raw = canonical_json(plan["resume_content"])
                artifact_obj = rendered_artifacts[resume_id]
                artifact_raw = canonical_json(artifact_obj)
                cx.execute(
                    """INSERT INTO resume_versions(
                        id, request_id, parent_version_id, content_json, content_sha256,
                        artifact_json, artifact_sha256, created_at
                    ) VALUES(?,?,NULL,?,?,?,?,?)""",
                    (
                        resume_id,
                        req_id,
                        content_raw,
                        sha256_text(content_raw),
                        artifact_raw,
                        sha256_text(artifact_raw),
                        created_at,
                    ),
                )
                resume_id_by_key[key] = resume_id
            if has_greeting:
                g_text = plan["greeting_text"]
                g_eids = plan["greeting_evidence"]
                g_status = plan["greeting_review_status"]
                g_digest = sha256_text(
                    canonical_json({"text": g_text, "evidence_ids": g_eids, "review_status": g_status})
                )
                cx.execute(
                    """INSERT INTO greeting_versions(
                        id, request_id, resume_version_id, parent_version_id, source,
                        text, evidence_ids_json, review_status, payload_sha256, created_at
                    ) VALUES(?,?,?,NULL,'fake',?,?,?,?,?)""",
                    (
                        f"greeting_sb_{key}",
                        req_id,
                        plan["resume_id"],
                        g_text,
                        canonical_json(g_eids),
                        g_status,
                        g_digest,
                        created_at,
                    ),
                )

    # 6. Seed followup statuses (relative timestamps for diagnostics stale_days=5)
    for key, meta in job_meta.items():
        spec = meta["spec"]
        final_status = str(spec["followup_status"])
        if final_status == "pending_contact":
            continue
        _insert_followup_chain(
            db_path,
            meta["job_id"],
            final_status,
            final_created_at=_ts(now_dt, days_ago=int(spec["followup_days_ago"])),
            note=str(spec.get("followup_note") or ""),
            resume_version_id=resume_id_by_key.get(key),
        )

    # 7. Seed interview records (#1 has 2 rounds incl. exposed_gaps; #7 has 1 round)
    j1_id = job_meta["job_1"]["job_id"]
    create_interview_record(
        db_path,
        j1_id,
        round_name="HR 初面",
        interview_at=(now_dt - timedelta(days=3)).strftime("%Y-%m-%d 15:00"),
        resume_version_id=resume_id_by_key["job_1"],
        notes_text="沟通了离职动机、广州稳定发展意愿与项目主导角色，反馈积极并推进技术一面。",
        external_debrief_text="整体表达清晰，重点对齐了企业知识库从 0 到 1 交付经验。",
        exposed_gaps=[],
    )
    create_interview_record(
        db_path,
        j1_id,
        round_name="技术一面",
        interview_at=(now_dt - timedelta(days=2)).strftime("%Y-%m-%d 19:30"),
        resume_version_id=resume_id_by_key["job_1"],
        notes_text="重点深挖了 RAG 切片策略、BM25 + 向量混合召回、前缀缓存成本优化与 FastAPI 异步任务排查。",
        external_debrief_text=(
            "模拟/复盘结论：应用工程基础扎实，项目量化指标清晰。\n\n"
            "暴露短板清单：\n"
            "- 大规模向量库分片与冷热分层扩容细节不够深入\n"
            "- RAG 幻觉归因评估与自动告警闭环缺少定量指标\n"
            "- 多租户权限隔离在高并发缓存下的边界场景需补充方案\n"
        ),
        exposed_gaps=[
            "大规模向量库分片与冷热分层扩容细节不够深入",
            "RAG 幻觉归因评估与自动告警闭环缺少定量指标",
            "多租户权限隔离在高并发缓存下的边界场景需补充方案",
        ],
    )
    j7_id = job_meta["job_7"]["job_id"]
    create_interview_record(
        db_path,
        j7_id,
        round_name="技术综合面",
        interview_at=(now_dt - timedelta(days=2)).strftime("%Y-%m-%d 14:00"),
        resume_version_id=resume_id_by_key["job_7"],
        notes_text="讨论了工业 PDF 手册解析与内网私有化部署经验，面试官认可工程落地速度。",
        external_debrief_text="综合表现稳健，沟通顺畅，已推进至 Offer 确认阶段。",
        exposed_gaps=[],
    )

    # 8. Seed model_usage_daily (screening=10, resume_selection=4, greeting=6)
    _seed_usage_ledger(db_path, now_dt)

    # 9. Seed sandbox JSON prefs: workspace mode (True), chat replies (#1 & #2), blacklist, notes
    WorkspaceModeStore(sandbox_root).save(True)

    blacklist_store = CompanyBlacklistStore(sandbox_root)
    blacklist_store.add_entries(company="示例外包劳务有限公司", reason="示例黑名单规则（不影响演示岗位）")

    notes_store = JobNotesStore(sandbox_root)
    for key, meta in job_meta.items():
        note_text = str(meta["spec"].get("job_note") or "").strip()
        if note_text:
            notes_store.save(meta["job_id"], note_text)

    ChatMonitorPolicyStore(sandbox_root).save(
        {
            "auto_enabled": False,
            "interval_minutes": 15,
            "daily_scan_limit": 40,
            "only_within_send_window": True,
            "auto_reject_enabled": True,
        }
    )
    replies_by_job: dict[str, dict[str, Any]] = {}
    for key in ("job_1", "job_2"):
        meta = job_meta[key]
        spec = meta["spec"]
        hr = spec["hr_reply"]
        replies_by_job[str(meta["job_id"])] = {
            "job_id": meta["job_id"],
            "company": spec["company"],
            "title": spec["title"],
            "hr_name": spec["hr_name"],
            "latest_message": hr["latest_message"],
            "unread_count": int(hr["unread_count"]),
            "time_text": hr["time_text"],
            "detected_at": _ts(now_dt, hours_ago=int(hr["hours_ago"])),
            "chat_url": spec["url"],
        }
    state_store = ChatMonitorStateStore(sandbox_root)
    state_store.save(
        {
            "scan_date": now_dt.date().isoformat(),
            "scans_today": 2,
            "last_scan_at": _ts(now_dt, hours_ago=1),
            "last_scan_status": "ok",
            "last_scan_summary": {"scanned": 2, "matched": 2, "unread": 1},
            "last_error_code": "",
            "last_error_message": "",
            "safety_alert": "",
            "replies_by_job": replies_by_job,
        }
    )

    total_seconds = round(time.perf_counter() - started, 3)
    return {
        "sandbox_db_path": db_path,
        "persona_name": SANDBOX_PERSONA_NAME,
        "job_count": len(specs),
        "resume_count": len(rendered_artifacts),
        "greeting_count": sum(1 for p in material_plans if p["greeting_text"]),
        "render_seconds": render_seconds,
        "total_seconds": total_seconds,
    }
