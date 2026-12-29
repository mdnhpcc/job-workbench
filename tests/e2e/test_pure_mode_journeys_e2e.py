"""E2E-A1 & E2E-A3: Pure-mode full domains 1-6 lifecycle and cross-module sync suite."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.e2e._harness import (
    IsolatedServer,
    api_request,
    clear_company_blacklist,
    create_material_and_wait,
    ensure_candidate_profile,
    get_session_token,
    open_e2e_page,
    reset_resume_defaults,
    run_review_batch_and_wait,
    seed_manual_job,
    set_connector_mode,
    set_job_followup,
    start_isolated_server,
    wait_until,
)

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def server() -> Iterator[IsolatedServer]:
    with start_isolated_server("a1a3-pure") as srv:
        yield srv


def _find_review_item_id(job_id: int, *, token: str) -> int:
    board = api_request("GET", "/api/reviews/board?status=pending_contact&page=1&page_size=50", token=token)
    for item in board.get("items", []):
        if int(item["job_id"]) == job_id:
            return int(item["review_item_id"])
    raise AssertionError(f"Could not find review_item_id for job_id={job_id} on pending_contact board")


def test_pure_mode_full_domains_1_to_6_lifecycle(server: IsolatedServer) -> None:
    set_connector_mode(False)
    reset_resume_defaults()
    clear_company_blacklist()
    token = get_session_token()
    ensure_candidate_profile(token=token)

    with open_e2e_page(width=1280, height=860) as session:
        page = session.page

        # 1) Configure default resume theme on /settings (评分、看板与简历)
        page.goto(f"{server.app_url}/settings?tab=board", wait_until="networkidle")
        defaults_card = page.locator(".resume-defaults-card")
        defaults_card.wait_for(state="visible", timeout=15000)
        defaults_card.locator('button[data-theme-id="modern-slate"]').click()
        with page.expect_response(
            lambda r: "/api/settings/resume-defaults" in r.url and r.request.method == "PUT" and r.status == 200
        ):
            defaults_card.get_by_role("button", name="保存默认配置").click()
        defaults_card.get_by_text("已自定义").wait_for(state="visible", timeout=10000)

        # 2) Verify /candidates master resume preview renders & switches theme
        page.goto(f"{server.app_url}/candidates", wait_until="networkidle")
        page.get_by_role("button", name="本地预览母版").click()
        preview_dialog = page.locator(".el-dialog:visible", has_text="本地母版排版预览")
        preview_dialog.wait_for(state="visible", timeout=15000)
        iframe = preview_dialog.locator('iframe[sandbox=""]')
        iframe.wait_for(state="visible", timeout=15000)
        initial_srcdoc = iframe.get_attribute("srcdoc") or ""
        assert initial_srcdoc.strip(), "Master preview iframe srcdoc should not be empty"
        assert preview_dialog.locator('button[data-preview-theme="modern-slate"]').get_attribute("aria-pressed") == "true"

        with page.expect_response(
            lambda r: "/api/candidate/facts/preview" in r.url and r.status == 200
        ):
            preview_dialog.locator('button[data-preview-theme="executive-pine"]').click()
        wait_until(
            lambda: preview_dialog.locator('button[data-preview-theme="executive-pine"]').get_attribute("aria-pressed") == "true",
            timeout=10.0,
            description="master preview theme switched to executive-pine",
        )
        updated_srcdoc = iframe.get_attribute("srcdoc") or ""
        assert updated_srcdoc.strip() and updated_srcdoc != initial_srcdoc
        preview_dialog.get_by_role("button", name="关闭预览").click()
        preview_dialog.wait_for(state="hidden", timeout=10000)

        # 3) On /screening, open ManualJobPasteDialog: auto-detect, save, dedup (exact_url & fingerprint), save-and-screen (P0-6)
        page.goto(f"{server.app_url}/screening", wait_until="networkidle")
        page.get_by_role("button", name="粘贴岗位 JD").click()
        paste_dialog = page.locator(".manual-paste-dialog:visible")
        paste_dialog.wait_for(state="visible", timeout=10000)

        dedup_jd = (
            "公司：虚构猎聘防重科技\n"
            "岗位：高级 Python 工程师\n"
            "岗位职责：\n"
            "1. 负责 Python、FastAPI 后端服务研发与 SQLite 事务存储。\n"
            "2. 维护 Kubernetes 部署流水线与自动化回归测试。\n"
            "任职要求：熟悉 Python 3.12、HTTP 协议与高并发治理。\n"
            "福利待遇：双休、五险一金。"
        )
        paste_dialog.locator("#manual-jd-textarea").fill(dedup_jd)
        paste_dialog.locator("#manual-source-url").fill("https://www.liepin.com/job/199990001.shtml")
        paste_dialog.get_by_text("自动识别：猎聘").wait_for(state="visible", timeout=5000)

        with page.expect_response(
            lambda r: "/api/collection/manual-jobs" in r.url and r.request.method == "POST" and r.status == 200
        ) as first_save:
            paste_dialog.get_by_role("button", name="先存待筛（继续贴下一个）").click()
        saved_dedup = first_save.value.json()
        assert saved_dedup["status"] == "created"
        assert saved_dedup["job"]["platform"] == "liepin"
        paste_dialog.get_by_text("已入库").wait_for(state="visible", timeout=10000)

        # exact_url dedup
        paste_dialog.locator("#manual-jd-textarea").fill(dedup_jd)
        paste_dialog.locator("#manual-source-url").fill("https://www.liepin.com/job/199990001.shtml")
        paste_dialog.get_by_role("button", name="先存待筛（继续贴下一个）").click()
        paste_dialog.get_by_text("检测到相同原帖链接的已有岗位").wait_for(state="visible", timeout=10000)
        assert paste_dialog.get_by_role("button", name="仍作为新岗位保存").count() == 0
        paste_dialog.get_by_role("button", name="复用已有岗位").click()
        paste_dialog.get_by_text("已复用已有岗位").wait_for(state="visible", timeout=10000)

        # jd_fingerprint dedup
        paste_dialog.locator("#manual-jd-textarea").fill(dedup_jd)
        paste_dialog.locator("#manual-source-url").fill("https://www.zhipin.com/job_detail/dedup999.html")
        paste_dialog.get_by_text("自动识别：BOSS直聘").wait_for(state="visible", timeout=5000)
        paste_dialog.get_by_role("button", name="先存待筛（继续贴下一个）").click()
        paste_dialog.get_by_text("检测到高度相似或疑似重复的岗位").wait_for(state="visible", timeout=10000)
        paste_dialog.get_by_role("button", name="仍作为新岗位保存").wait_for(state="visible", timeout=5000)
        paste_dialog.get_by_role("button", name="返回修改").click()

        # Save and immediately screen (P0-6 backfill verification)
        primary_jd = (
            "公司：虚构纯净闭环科技\n"
            "岗位：Python 后端核心工程师\n"
            "城市：广州\n"
            "薪资：18-24K\n"
            "岗位职责：\n"
            "1. 独立负责 Python、FastAPI 核心业务 API 与离线任务调度引擎。\n"
            "2. 协同运维完成 Kubernetes 容器编排及 SQLite 性能调优。\n"
            "任职要求：\n"
            "1. 熟悉 Python 3.12 与自动化测试。\n"
            "福利待遇：双休、五险一金。"
        )
        paste_dialog.locator("#manual-jd-textarea").fill(primary_jd)
        paste_dialog.locator("#manual-source-url").fill("")
        with page.expect_response(
            lambda r: "/api/reviews/batches" in r.url and r.request.method == "POST" and r.status == 200
        ) as batch_resp:
            paste_dialog.get_by_role("button", name="保存并立即精筛").click()
        created_batch = batch_resp.value.json()
        primary_job_id = int(created_batch["items"][0]["job_id"])
        paste_dialog.wait_for(state="hidden", timeout=15000)

        # ScreeningView should show batch progress and complete with backfilled metadata & hard gaps
        page.locator(".screening").get_by_text("批次进度", exact=True).wait_for(state="visible", timeout=15000)
        wait_until(
            lambda: "Python 后端核心工程师" in page.locator(".screening").inner_text()
            and "虚构纯净闭环科技" in page.locator(".screening").inner_text(),
            timeout=25.0,
            description="immediate screening batch completed with backfilled title/company",
        )
        assert "已完成" in page.locator(".screening").inner_text()

        # 4) /board: customize resume -> 0-Token theme switch -> source trace highlight -> mark manual sent
        page.goto(f"{server.app_url}/board", wait_until="networkidle")
        page.locator(".board-skeleton").wait_for(state="detached", timeout=15000)
        assert page.get_by_role("button", name="刷新 HR 回复").count() == 0

        primary_card = page.locator(f"#board-job-{primary_job_id}")
        primary_card.wait_for(state="visible", timeout=15000)
        assert "Python 后端核心工程师" in primary_card.inner_text()

        primary_card.get_by_role("button", name="定制简历与招呼语").click()
        drawer = page.locator(".job-workspace-drawer:visible")
        drawer.wait_for(state="visible", timeout=10000)

        with page.expect_response(
            lambda r: "/api/materials/requests" in r.url and r.request.method == "POST" and r.status == 200
        ):
            drawer.get_by_role("button", name="一键定制（简历+招呼语）").click()

        preview_btn = drawer.get_by_role("button", name="预览与微调简历")
        preview_btn.wait_for(state="visible", timeout=35000)
        preview_btn.click()

        ws_dialog = page.locator(".resume-workspace-dialog:visible")
        ws_dialog.wait_for(state="visible", timeout=15000)
        # Verify inherited default theme from /settings
        assert ws_dialog.locator('button[data-theme-id="modern-slate"]').get_attribute("aria-pressed") == "true"

        # 0-Token theme switch to non-default executive-pine
        with page.expect_response(
            lambda r: "/api/materials/resumes/reflow" in r.url and r.request.method == "POST" and r.status == 200
        ) as reflow_resp:
            ws_dialog.locator('button[data-theme-id="executive-pine"]').click()
        reflow_body = reflow_resp.value.json()
        assert reflow_body["layout"]["theme_id"] == "executive-pine" or reflow_body.get("theme_id") == "executive-pine"
        wait_until(
            lambda: ws_dialog.locator('button[data-theme-id="executive-pine"]').get_attribute("aria-pressed") == "true",
            timeout=15.0,
            description="resume workspace theme updated to executive-pine",
        )

        # Anti-hallucination / source trace highlight
        ws_dialog.locator(".provenance-pill").first.click()
        prov_card = ws_dialog.locator(".provenance-card.is-selected")
        prov_card.wait_for(state="visible", timeout=10000)
        assert "100% 原文一致" in prov_card.inner_text()
        assert "冻结事实母版原始全文" in prov_card.inner_text()

        ws_dialog.locator(".el-dialog__headerbtn").click()
        ws_dialog.wait_for(state="hidden", timeout=10000)
        drawer.locator(".el-drawer__close-btn").click()
        drawer.wait_for(state="hidden", timeout=10000)

        # Mark manual sent
        with page.expect_response(
            lambda r: f"/api/sending/jobs/{primary_job_id}/followup" in r.url and r.request.method == "POST" and r.status == 200
        ):
            primary_card.get_by_role("button", name="标记已投递").click()
        primary_card.wait_for(state="detached", timeout=10000)

        # 5) Switch to awaiting_reply -> Mock Interview with non-default theme + hard-gap injection
        page.locator(".status-select").click()
        page.locator(".el-select-dropdown__item:visible", has_text="已联系，待回复").first.click()
        primary_card = page.locator(f"#board-job-{primary_job_id}")
        primary_card.wait_for(state="visible", timeout=15000)

        primary_card.get_by_role("button", name="模拟面试").click()
        drawer = page.locator(".job-workspace-drawer:visible")
        drawer.wait_for(state="visible", timeout=10000)
        interview_panel = drawer.locator(".interview-panel")
        interview_panel.wait_for(state="visible", timeout=10000)

        gap_checkbox = interview_panel.locator("label", has_text="附带精筛识别的 JD 硬缺口")
        gap_checkbox.wait_for(state="visible", timeout=10000)
        assert "Kubernetes" in interview_panel.inner_text()
        gap_checkbox.click()

        with page.expect_response(
            lambda r: f"/api/materials/jobs/{primary_job_id}/interview/prepare" in r.url
            and r.request.method == "POST"
            and r.status == 200
        ) as prepare_resp:
            interview_panel.get_by_role("button", name="准备两份文本").click()
        prepared = prepare_resp.value.json()
        assert "Kubernetes" in prepared["interview_text"]
        assert "高并发线上治理经验" in prepared["interview_text"]
        interview_panel.locator(".prepared-summary").wait_for(state="visible", timeout=10000)

        # 6) Interview Archive: add record with structured weakness -> verify feedback into Mock Interview
        drawer.get_by_role("tab", name="面试档案").click()
        archive_panel = drawer.locator(".archive-panel")
        archive_panel.wait_for(state="visible", timeout=10000)
        archive_panel.get_by_role("button", name="新增面试轮次").click()
        archive_panel.locator('input[placeholder*="技术一面"]').fill("技术一面")
        archive_panel.locator('input[placeholder*="输入单条短板"]').fill("分布式事务一致性排查不够深入")
        archive_panel.get_by_role("button", name="添加短板").click()
        with page.expect_response(
            lambda r: f"/api/materials/jobs/{primary_job_id}/interview/records" in r.url
            and r.request.method == "POST"
            and r.status == 200
        ):
            archive_panel.get_by_role("button", name="保存记录").click()
        archive_panel.locator(".aggregated-gaps-bar").get_by_text("分布式事务一致性排查不够深入").wait_for(
            state="visible", timeout=10000
        )

        # Switch back to Mock Interview and verify archive weakness feeds into options
        drawer.get_by_role("tab", name="模拟面试").click()
        interview_panel.get_by_text("附带过往面试暴露短板").wait_for(state="visible", timeout=10000)
        assert "分布式事务一致性排查不够深入" in interview_panel.inner_text()
        drawer.locator(".el-drawer__close-btn").click()
        drawer.wait_for(state="hidden", timeout=10000)

        # 7) Transition primary job -> offer; seed platform job (score 73) -> rejected
        set_job_followup(primary_job_id, "communicating", token=token)
        set_job_followup(primary_job_id, "interviewable", token=token)
        set_job_followup(primary_job_id, "offer", token=token)

        platform_job_id = seed_manual_job(
            title="虚构平台架构工程师",
            company="虚构诊断平台科技",
            city="广州",
            salary="18-22K",
            source_url="https://www.lagou.com/jobs/88881111.html",
            jd_text=(
                "岗位职责：\n"
                "1. 负责大型平台工程接口设计与自动化验证体系。\n"
                "2. 协助推动研发效能工具建设。\n"
                "任职要求：熟悉 Python、FastAPI 与平台架构设计。\n"
                "福利待遇：双休、五险一金。"
            ),
            token=token,
        )
        run_review_batch_and_wait([platform_job_id], token=token)
        set_job_followup(platform_job_id, "awaiting_reply", token=token)
        set_job_followup(platform_job_id, "rejected", token=token)

        # 8) /diagnostics: verify threshold switch 80 -> 70, gap clustering, jump-to-board
        page.goto(f"{server.app_url}/diagnostics", wait_until="networkidle")
        page.get_by_text("投递漏斗与分平台转化").wait_for(state="visible", timeout=15000)
        assert "已拿 Offer" in page.locator(".diagnostics").inner_text()
        assert "被拒绝 1" in page.locator(".diagnostics").inner_text()
        # At 80 threshold, score 73 platform job should NOT be listed as high-score rejection
        assert "虚构诊断平台科技" not in page.locator(".diagnostics").inner_text()

        with page.expect_response(
            lambda r: "/api/overview/diagnostics" in r.url and "min_score=70" in r.url and r.status == 200
        ):
            page.locator('[aria-label="高分阈值"]').get_by_role("button", name="70").click()
        page.get_by_text("虚构诊断平台科技").first.wait_for(state="visible", timeout=10000)

        # Expand first gap cluster and jump to board
        page.locator(".gap-cluster-trigger").first.click()
        page.locator(".gap-matched-jobs").first.wait_for(state="visible", timeout=10000)
        page.locator(".gap-matched-jobs").first.get_by_role("button", name="去看板查看").first.click()
        page.wait_for_url(lambda url: "/board" in url and "focus=" in url, timeout=10000)

        # 9) /overview: verify funnel consistency & model usage card
        page.goto(f"{server.app_url}/overview", wait_until="networkidle")
        overview_text = page.locator(".overview").inner_text()
        assert "已拿 Offer 1" in overview_text
        assert "被拒绝 1" in overview_text
        usage_card = page.locator(".usage-card")
        usage_card.wait_for(state="visible", timeout=10000)
        usage_card.get_by_role("button", name="近 7 天").click()
        usage_card.get_by_role("button", name="累计").click()

        session.assert_clean()
        session.assert_no_forbidden_requests()


def test_pure_mode_cross_module_sync(server: IsolatedServer) -> None:
    set_connector_mode(False)
    reset_resume_defaults()
    clear_company_blacklist()
    token = get_session_token()
    ensure_candidate_profile(token=token)

    sync_company = "虚构联动黑名单检验科技"
    job_id = seed_manual_job(
        title="联动验证 Python 后端工程师",
        company=sync_company,
        city="杭州",
        salary="18-25K",
        source_url="https://www.maimai.cn/job/e2e-sync-001",
        jd_text=(
            "岗位职责：\n"
            "1. 负责 Python、FastAPI 后端服务研发与 SQLite 数据存储优化。\n"
            "2. 负责跨模块接口一致性设计与自动化回归测试。\n"
            "任职要求：熟悉 Python 与 HTTP 协议。\n"
            "福利待遇：双休、五险一金。"
        ),
        token=token,
    )
    run_review_batch_and_wait([job_id], token=token)
    review_item_id = _find_review_item_id(job_id, token=token)
    create_material_and_wait(job_id, review_item_id, request_kind="resume", token=token)

    baseline_summary = api_request("GET", "/api/overview/summary", token=token)
    baseline_active = int(baseline_summary["funnel"]["active_jobs"])

    with open_e2e_page(width=1280, height=860) as session:
        page = session.page

        # A) Resume workspace "设为全局默认" writes back to /settings & survives reload; reset restores defaults
        page.goto(f"{server.app_url}/board", wait_until="networkidle")
        page.locator(".board-skeleton").wait_for(state="detached", timeout=15000)
        card = page.locator(f"#board-job-{job_id}")
        card.wait_for(state="visible", timeout=15000)
        card.get_by_role("button", name="定制简历与招呼语").click()

        drawer = page.locator(".job-workspace-drawer:visible")
        drawer.wait_for(state="visible", timeout=10000)
        drawer.get_by_role("button", name="预览与微调简历").click()

        ws_dialog = page.locator(".resume-workspace-dialog:visible")
        ws_dialog.wait_for(state="visible", timeout=15000)
        with page.expect_response(
            lambda r: "/api/materials/resumes/reflow" in r.url and r.request.method == "POST" and r.status == 200
        ):
            ws_dialog.locator('button[data-theme-id="ink-compact"]').click()
        wait_until(
            lambda: ws_dialog.locator('button[data-theme-id="ink-compact"]').get_attribute("aria-pressed") == "true",
            timeout=15.0,
            description="resume theme switched to ink-compact",
        )
        with page.expect_response(
            lambda r: "/api/settings/resume-defaults" in r.url and r.request.method == "PUT" and r.status == 200
        ):
            ws_dialog.get_by_role("button", name="将当前模板与排版设为默认").click()
        ws_dialog.locator(".el-dialog__headerbtn").click()
        ws_dialog.wait_for(state="hidden", timeout=10000)

        # B) Editing and deleting an interview archive record live-updates Mock Interview weakness options
        drawer.get_by_role("tab", name="面试档案").click()
        archive_panel = drawer.locator(".archive-panel")
        archive_panel.wait_for(state="visible", timeout=10000)
        archive_panel.get_by_role("button", name="新增面试轮次").click()
        archive_panel.locator('input[placeholder*="技术一面"]').fill("技术二面")
        archive_panel.locator('input[placeholder*="输入单条短板"]').fill("Redis 热点 Key 治理方案不完整")
        archive_panel.get_by_role("button", name="添加短板").click()
        with page.expect_response(
            lambda r: f"/api/materials/jobs/{job_id}/interview/records" in r.url
            and r.request.method == "POST"
            and r.status == 200
        ):
            archive_panel.get_by_role("button", name="保存记录").click()
        archive_panel.get_by_text("Redis 热点 Key 治理方案不完整").first.wait_for(state="visible", timeout=10000)

        drawer.get_by_role("tab", name="模拟面试").click()
        interview_panel = drawer.locator(".interview-panel")
        interview_panel.get_by_text("附带过往面试暴露短板").wait_for(state="visible", timeout=10000)
        assert "Redis 热点 Key 治理方案不完整" in interview_panel.inner_text()

        # Edit archive record weakness
        drawer.get_by_role("tab", name="面试档案").click()
        archive_panel.get_by_role("button", name="编辑").first.click()
        archive_panel.locator(".el-tag__close").first.click()
        archive_panel.locator('input[placeholder*="输入单条短板"]').fill("SQL 慢查询执行计划分析偏弱")
        archive_panel.get_by_role("button", name="添加短板").click()
        with page.expect_response(
            lambda r: f"/api/materials/jobs/{job_id}/interview/records/" in r.url
            and r.request.method == "PUT"
            and r.status == 200
        ):
            archive_panel.get_by_role("button", name="保存修改").click()
        archive_panel.get_by_text("SQL 慢查询执行计划分析偏弱").first.wait_for(state="visible", timeout=10000)

        drawer.get_by_role("tab", name="模拟面试").click()
        wait_until(
            lambda: "SQL 慢查询执行计划分析偏弱" in interview_panel.inner_text()
            and "Redis 热点 Key 治理方案不完整" not in interview_panel.inner_text(),
            timeout=10.0,
            description="mock interview synced edited archive weakness",
        )

        # Delete archive record
        drawer.get_by_role("tab", name="面试档案").click()
        archive_panel.get_by_role("button", name="删除").first.click()
        popconfirm = page.locator(".el-popconfirm:visible")
        popconfirm.wait_for(state="visible", timeout=10000)
        with page.expect_response(
            lambda r: f"/api/materials/jobs/{job_id}/interview/records/" in r.url
            and r.request.method == "DELETE"
            and r.status == 200
        ):
            popconfirm.get_by_role("button", name="确认删除").click()
        archive_panel.get_by_text("暂无面试记录").wait_for(state="visible", timeout=10000)

        drawer.get_by_role("tab", name="模拟面试").click()
        wait_until(
            lambda: "附带过往面试暴露短板" not in interview_panel.inner_text(),
            timeout=10.0,
            description="mock interview removed deleted archive weakness",
        )
        drawer.locator(".el-drawer__close-btn").click()
        drawer.wait_for(state="hidden", timeout=10000)

        # Verify /settings resume defaults wrote back & survive reload, then reset
        page.goto(f"{server.app_url}/settings?tab=board", wait_until="networkidle")
        defaults_card = page.locator(".resume-defaults-card")
        defaults_card.wait_for(state="visible", timeout=15000)
        assert defaults_card.locator('button[data-theme-id="ink-compact"]').get_attribute("aria-pressed") == "true"
        assert "已自定义" in defaults_card.inner_text()
        page.reload(wait_until="networkidle")
        defaults_card = page.locator(".resume-defaults-card")
        defaults_card.wait_for(state="visible", timeout=15000)
        assert defaults_card.locator('button[data-theme-id="ink-compact"]').get_attribute("aria-pressed") == "true"
        with page.expect_response(
            lambda r: "/api/settings/resume-defaults/reset" in r.url and r.request.method == "POST" and r.status == 200
        ):
            defaults_card.get_by_role("button", name="恢复系统默认").click()
        assert defaults_card.locator('button[data-theme-id="classic-blue"]').get_attribute("aria-pressed") == "true"
        assert "系统默认" in defaults_card.inner_text()

        # C) Blacklisting a company hides its jobs/stats from /overview & /diagnostics, removing restores them
        blacklist_card = page.locator(".blacklist-card")
        blacklist_card.locator("textarea").fill(sync_company)
        with page.expect_response(
            lambda r: "/api/settings/company-blacklist" in r.url and r.request.method == "POST" and r.status == 200
        ):
            blacklist_card.get_by_role("button", name="加入黑名单").click()
        blacklist_card.get_by_text(sync_company).wait_for(state="visible", timeout=10000)

        hidden_summary = api_request("GET", "/api/overview/summary", token=token)
        assert int(hidden_summary["funnel"]["active_jobs"]) == baseline_active - 1
        page.goto(f"{server.app_url}/overview", wait_until="networkidle")
        assert page.locator(".kpi-card").first.locator(".kpi-value").inner_text().strip() == str(baseline_active - 1)
        page.goto(f"{server.app_url}/diagnostics", wait_until="networkidle")
        assert sync_company not in page.locator(".diagnostics").inner_text()

        page.goto(f"{server.app_url}/settings?tab=board", wait_until="networkidle")
        blacklist_card = page.locator(".blacklist-card")
        blacklist_card.get_by_text(sync_company).wait_for(state="visible", timeout=10000)
        with page.expect_response(
            lambda r: "/api/settings/company-blacklist" in r.url and r.request.method == "DELETE" and r.status == 200
        ):
            blacklist_card.locator("button", has_text="移出").first.click()
        blacklist_card.get_by_text("当前暂无黑名单公司").wait_for(state="visible", timeout=10000)

        restored_summary = api_request("GET", "/api/overview/summary", token=token)
        assert int(restored_summary["funnel"]["active_jobs"]) == baseline_active
        page.goto(f"{server.app_url}/overview", wait_until="networkidle")
        assert page.locator(".kpi-card").first.locator(".kpi-value").inner_text().strip() == str(baseline_active)

        session.assert_clean()
        session.assert_no_forbidden_requests()
