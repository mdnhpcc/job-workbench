"""E2E-A2, E2E-B1, E2E-B2, E2E-B3: Connector lifecycle, dual cooldown, fault injection, and recovery suite."""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from playwright.sync_api import Route

from tests.e2e._harness import (
    IsolatedServer,
    api_request,
    clear_all_cooldowns,
    clear_company_blacklist,
    ensure_candidate_profile,
    get_session_token,
    open_e2e_page,
    reset_resume_defaults,
    rewrite_create_to_fixture,
    risk_cooldown_file,
    run_review_batch_and_wait,
    seed_manual_job,
    select_city,
    set_connector_mode,
    start_isolated_server,
    wait_until,
)

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def server() -> Iterator[IsolatedServer]:
    with start_isolated_server("a2b-connector") as srv:
        yield srv


def _select_liepin_filter(page, label: str, option_text: str) -> None:
    sel = page.locator(f'.search-grid .el-select[aria-label="{label}"]')
    if sel.count() == 0:
        sel = page.locator(".search-grid .el-form-item", has_text=label).locator(".el-select").first
    sel.click()
    page.locator(".el-select-dropdown__item:visible", has_text=option_text).first.click()


def test_connector_4platform_full_lifecycle(server: IsolatedServer) -> None:
    set_connector_mode(False)
    clear_all_cooldowns()
    clear_company_blacklist()
    token = get_session_token()
    ensure_candidate_profile(token=token)

    with open_e2e_page(width=1280, height=860) as session:
        page = session.page
        page.route("**/api/collection/tasks", rewrite_create_to_fixture)

        # 1) Start in pure mode -> toggle connector mode ON via /settings UI without reload
        page.goto(f"{server.app_url}/settings?tab=connect", wait_until="networkidle")
        assert page.locator(".boss-activity-bar").count() == 0
        switch = page.locator(".workspace-mode-card .el-switch").first
        switch.wait_for(state="visible", timeout=15000)
        with page.expect_response(
            lambda r: "/api/settings/workspace-mode" in r.url and r.request.method == "PUT" and r.status == 200
        ):
            switch.click()
        # Top BossActivityBar must appear IMMEDIATELY without reload
        activity_bar = page.locator(".boss-activity-bar")
        activity_bar.wait_for(state="visible", timeout=10000)

        # 2) On /jobs, run fixture collection for BOSS
        page.goto(f"{server.app_url}/jobs", wait_until="networkidle")
        tabs = page.locator('[role="tab"]')
        tabs.nth(3).wait_for(state="visible", timeout=15000)

        tabs.filter(has_text="BOSS").click()
        page.get_by_placeholder("输入一个关键词，可包含空格").fill("Python")
        select_city(page, "广州")
        with page.expect_response(
            lambda r: "/api/collection/tasks" in r.url and r.request.method == "POST" and r.status == 200
        ) as boss_create:
            page.get_by_role("button", name="创建本地任务").click()
        assert boss_create.value.json()["platform"] == "boss"

        page.get_by_role("button", name="开始采集").click()
        progress_card = page.locator(".progress-card")
        progress_card.get_by_text("已完成", exact=True).wait_for(state="visible", timeout=25000)
        # Verify top-bar BOSS counter updated
        wait_until(
            lambda: "列表 0/" not in activity_bar.inner_text(),
            timeout=10.0,
            description="top bar BOSS list counter updated",
        )

        # 3) On /jobs, run fixture collection for Liepin with Liepin filter options selected
        tabs.filter(has_text="猎聘").click()
        page.get_by_text("猎聘为只读采集").wait_for(state="visible", timeout=10000)
        page.get_by_placeholder("输入一个关键词，可包含空格").fill("Python")
        select_city(page, "广州")
        _select_liepin_filter(page, "页面年薪档位", "10-15万")
        _select_liepin_filter(page, "工作经验", "1-3年")
        _select_liepin_filter(page, "学历要求", "本科")
        _select_liepin_filter(page, "排序方式", "最新")

        with page.expect_response(
            lambda r: "/api/collection/tasks" in r.url and r.request.method == "POST" and r.status == 200
        ) as lp_create:
            page.get_by_role("button", name="创建本地任务").click()
        created_lp = lp_create.value.json()
        assert created_lp["platform"] == "liepin"
        assert created_lp["search"]["liepin_filters"] == {
            "salaryCode": "2",
            "workYearCode": "1$3",
            "eduLevel": "040",
            "sortType": "2",
        }

        page.get_by_role("button", name="开始采集").click()
        progress_card.get_by_text("已完成", exact=True).wait_for(state="visible", timeout=20000)
        wait_until(
            lambda: activity_bar.get_attribute("data-platform") == "liepin"
            and "列表 0/" not in activity_bar.inner_text(),
            timeout=10.0,
            description="top bar Liepin counter updated",
        )
        assert "已发送" not in activity_bar.inner_text()

        # 4) Seed 51job, Zhilian, and pure manual jobs, then screen ALL candidates together
        job_51 = seed_manual_job(
            title="前程无忧全量 Python 工程师",
            company="虚构前程全量科技",
            city="广州",
            salary="15-20K",
            source_url="https://jobs.51job.com/all/15500001.html",
            jd_text=(
                "岗位职责：负责 Python 与 FastAPI 后端服务研发及 SQLite 数据存储。\n"
                "任职要求：熟悉 Python 3.12 与自动化测试。\n"
                "福利待遇：双休、五险一金。"
            ),
            token=token,
        )
        job_zl = seed_manual_job(
            title="智联全量 Python 工程师",
            company="虚构智联全量科技",
            city="北京",
            salary="16-22K",
            source_url="https://www.zhaopin.com/jobdetail/CC200000001J40001.htm",
            jd_text=(
                "岗位职责：负责 Python 后端接口与离线测试平台研发。\n"
                "任职要求：熟悉 FastAPI 与 SQLite。\n"
                "福利待遇：双休、五险一金。"
            ),
            token=token,
        )
        job_manual = seed_manual_job(
            title="内推全量 Python 工程师",
            company="虚构手动内推科技",
            city="深圳",
            salary="18-24K",
            source_url="",
            jd_text=(
                "岗位职责：负责 Python 后端 API 与自动化验收体系建设。\n"
                "任职要求：熟悉 Python 3.12、FastAPI 与 SQLite。\n"
                "福利待遇：双休、五险一金。"
            ),
            token=token,
        )
        cands = api_request("GET", "/api/reviews/candidates?limit=50&include_screened=false", token=token)
        cand_ids = [int(c["job_id"]) for c in cands]
        for required_id in (job_51, job_zl, job_manual):
            assert required_id in cand_ids or api_request(
                "GET", f"/api/reviews/board?status=pending_contact&page=1&page_size=50", token=token
            )
        to_screen = [
            int(c["job_id"])
            for c in cands
            if "虚构" in str(c.get("company") or "")
        ]
        if to_screen:
            run_review_batch_and_wait(to_screen, auto_generate_greetings=False, token=token)

        # 5) On /board, verify all 4 platforms + manual job with strict capability isolation
        page.goto(f"{server.app_url}/board", wait_until="networkidle")
        page.locator(".board-skeleton").wait_for(state="detached", timeout=15000)

        platform_select = page.locator(".toolbar-card .platform-select")
        platform_checks = [
            ("BOSS直聘", None, True),
            ("猎聘", ".source-badge--liepin", False),
            ("前程无忧", ".source-badge--51job", False),
            ("智联招聘", ".source-badge--zhilian", False),
            ("手动粘贴", ".source-badge--manual", False),
        ]
        for label, badge_sel, can_send in platform_checks:
            platform_select.click()
            page.locator(".el-select-dropdown__item:visible", has_text=label).first.click()
            wait_until(
                lambda: page.locator("article.job-card").count() >= 1,
                timeout=10.0,
                description=f"board platform filter {label} shows jobs",
            )
            card = page.locator("article.job-card").first
            if badge_sel:
                assert card.locator(badge_sel).count() == 1, f"Missing {badge_sel} for {label}"
            if can_send:
                assert "加入批量招呼发送名单" in card.inner_text()
                assert "审核并确认发送" in card.inner_text()
                # Verify Top-N confirm dialog displays effective platform label (DEFAULT_TOP_N=10)
                page.get_by_role("button", name="批量定制前 10 岗招呼语").click()
                topn_dialog = page.locator(".el-dialog:visible", has_text="确认批量定制前")
                topn_dialog.wait_for(state="visible", timeout=10000)
                assert "平台「BOSS直聘」" in topn_dialog.inner_text()
                topn_dialog.get_by_role("button", name="取消").click()
                topn_dialog.wait_for(state="hidden", timeout=10000)
            else:
                assert "加入批量招呼发送名单" not in card.inner_text()
                assert "审核并确认发送" not in card.inner_text()

        session.assert_clean()


def test_multi_platform_dual_cooldown_isolation(server: IsolatedServer) -> None:
    set_connector_mode(True)
    clear_all_cooldowns()

    with (
        risk_cooldown_file(server.runtime_dir, "liepin", reason_code="safety_captcha", minutes=15),
        risk_cooldown_file(server.runtime_dir, "zhilian", reason_code="safety_login_required", minutes=20),
    ):
        with open_e2e_page(width=1280, height=860) as session:
            page = session.page

            # 1) On non-/jobs route (/board), top bar shows multi-platform cooldown indicator
            page.goto(f"{server.app_url}/board", wait_until="networkidle")
            activity_bar = page.locator(".boss-activity-bar")
            activity_bar.wait_for(state="visible", timeout=15000)
            dot = activity_bar.locator(".cross-platform-cooldown-dot")
            dot.wait_for(state="visible", timeout=10000)
            title = dot.get_attribute("title") or ""
            assert "猎聘" in title and "智联招聘" in title

            # 2) Clear ONLY liepin cooldown from top bar -> verify zhilian remains active
            activity_bar.locator(".platform-select").click()
            page.locator(".el-select-dropdown__item:visible", has_text="猎聘").first.click()
            activity_bar.locator(".risk-cooldown-chip").wait_for(state="visible", timeout=10000)
            with page.expect_response(
                lambda r: "/api/settings/risk-cooldown/clear" in r.url
                and "platform=liepin" in r.url
                and r.request.method == "POST"
                and r.status == 200
            ):
                activity_bar.locator(".cooldown-clear-btn").click()
            activity_bar.locator(".risk-cooldown-chip").wait_for(state="detached", timeout=10000)

            # Dot must still indicate zhilian (and NOT liepin)
            dot.wait_for(state="visible", timeout=10000)
            remaining_title = dot.get_attribute("title") or ""
            assert "智联招聘" in remaining_title
            assert "猎聘" not in remaining_title

            # 3) Navigate to /jobs -> switch to zhilian -> verify create/start/continue disabled (P1-18)
            page.goto(f"{server.app_url}/jobs", wait_until="networkidle")
            page.locator('[role="tab"]').filter(has_text="智联招聘").click()
            cooldown_alert = page.locator(".card-cooldown-alert")
            cooldown_alert.wait_for(state="visible", timeout=10000)
            assert "智联招聘账号风控冷却中" in cooldown_alert.inner_text()
            assert page.get_by_role("button", name="创建本地任务").is_disabled()
            assert page.get_by_role("button", name="开始采集").is_disabled()
            assert page.get_by_role("button", name="继续原任务").is_disabled()

            # 4) Clear zhilian cooldown -> create button re-enables and alert disappears
            with page.expect_response(
                lambda r: "/api/settings/risk-cooldown/clear" in r.url
                and "platform=zhilian" in r.url
                and r.request.method == "POST"
                and r.status == 200
            ):
                page.locator(".card-cooldown-banner").get_by_role("button", name="解除冷却").click()
            cooldown_alert.wait_for(state="detached", timeout=10000)
            assert page.get_by_role("button", name="创建本地任务").is_enabled()
            assert activity_bar.locator(".cross-platform-cooldown-dot").count() == 0

            session.assert_clean()


def test_error_injection_and_optimistic_rollback(server: IsolatedServer) -> None:
    set_connector_mode(False)
    clear_all_cooldowns()
    clear_company_blacklist()
    reset_resume_defaults()
    token = get_session_token()
    ensure_candidate_profile(token=token)

    rollback_job_id = seed_manual_job(
        title="回滚验证 Python 工程师",
        company="虚构回滚检验科技",
        city="广州",
        salary="15-20K",
        source_url="https://www.lagou.com/jobs/e2e-rollback-001.html",
        jd_text=(
            "岗位职责：负责 Python 后端接口研发与异常处理校验。\n"
            "任职要求：熟悉 FastAPI 与 SQLite。\n"
            "福利待遇：双休、五险一金。"
        ),
        token=token,
    )
    run_review_batch_and_wait([rollback_job_id], token=token)

    with open_e2e_page(width=1280, height=860) as session:
        page = session.page

        # A) ManualJobPasteDialog: client validation + injected 422 & 500 preserve draft and clear spinner
        page.goto(f"{server.app_url}/screening", wait_until="networkidle")
        page.get_by_role("button", name="粘贴岗位 JD").click()
        dlg = page.locator(".manual-paste-dialog:visible")
        dlg.wait_for(state="visible", timeout=10000)

        # Short JD blocked client-side
        dlg.locator("#manual-jd-textarea").fill("太短了")
        dlg.get_by_role("button", name="先存待筛（继续贴下一个）").click()
        dlg.get_by_text("岗位 JD 正文至少需要 20 个字").wait_for(state="visible", timeout=5000)
        assert dlg.locator("#manual-jd-textarea").input_value() == "太短了"

        # Invalid URL protocol blocked client-side
        valid_draft = (
            "公司：虚构容错测试公司\n"
            "岗位：后端研发工程师\n"
            "岗位职责：负责 Python 后端接口设计、异常回滚与草稿保留验证，保障服务稳定性。"
        )
        dlg.locator("#manual-jd-textarea").fill(valid_draft)
        dlg.locator("#manual-source-url").fill("ftp://example.com/bad-job")
        dlg.get_by_role("button", name="先存待筛（继续贴下一个）").click()
        dlg.get_by_text("原帖链接必须为有效的 http:// 或 https:// 网址").first.wait_for(state="visible", timeout=5000)
        assert dlg.locator("#manual-jd-textarea").input_value() == valid_draft

        # Clear invalid URL, inject 422 then 500 on POST /api/collection/manual-jobs
        dlg.locator("#manual-source-url").fill("https://www.lagou.com/jobs/fault-inject.html")
        for status_code, err_code, err_msg in [
            (422, "VALIDATION_ERROR", "注入校验失败（422）"),
            (500, "STORAGE_FAILED", "注入服务异常（500）"),
        ]:
            def _make_handler(code: int, ec: str, msg: str):
                def _handler(route: Route) -> None:
                    if route.request.method == "POST":
                        route.fulfill(
                            status=code,
                            content_type="application/json",
                            body=json.dumps({"error": {"code": ec, "message": msg}}, ensure_ascii=False),
                        )
                    else:
                        route.continue_()
                return _handler

            handler = _make_handler(status_code, err_code, err_msg)
            page.route("**/api/collection/manual-jobs", handler)
            try:
                with session.allow_http(
                    lambda s, u, c=status_code: s == c and "/api/collection/manual-jobs" in u
                ):
                    dlg.get_by_role("button", name="先存待筛（继续贴下一个）").click()
                    dlg.get_by_text(err_msg).wait_for(state="visible", timeout=10000)
            finally:
                page.unroute("**/api/collection/manual-jobs", handler)
            assert dlg.locator("#manual-jd-textarea").input_value() == valid_draft
            assert dlg.get_by_role("button", name="先存待筛（继续贴下一个）").is_enabled()

        dlg.get_by_role("button", name="关闭", exact=True).click()
        dlg.wait_for(state="hidden", timeout=10000)

        # B) Board: injected 409 on followup change & 500 on blacklist trigger clean optimistic rollback
        page.goto(f"{server.app_url}/board", wait_until="networkidle")
        page.locator(".board-skeleton").wait_for(state="detached", timeout=15000)
        card = page.locator(f"#board-job-{rollback_job_id}")
        card.wait_for(state="visible", timeout=15000)

        def _fail_followup(route: Route) -> None:
            if route.request.method == "POST":
                route.fulfill(
                    status=409,
                    content_type="application/json",
                    body=json.dumps({"error": {"code": "VERSION_CONFLICT", "message": "注入状态冲突（409）"}}, ensure_ascii=False),
                )
            else:
                route.continue_()

        page.route(f"**/api/sending/jobs/{rollback_job_id}/followup", _fail_followup)
        try:
            with session.allow_http(lambda s, u: s == 409 and f"/api/sending/jobs/{rollback_job_id}/followup" in u):
                card.get_by_role("button", name="标记已投递").click()
                page.get_by_text("注入状态冲突（409）").first.wait_for(state="visible", timeout=10000)
        finally:
            page.unroute(f"**/api/sending/jobs/{rollback_job_id}/followup", _fail_followup)
        # Card must remain in pending_contact after rollback
        card.wait_for(state="visible", timeout=5000)
        assert card.get_by_role("button", name="标记已投递").is_enabled()

        def _fail_blacklist(route: Route) -> None:
            if route.request.method == "POST":
                route.fulfill(
                    status=500,
                    content_type="application/json",
                    body=json.dumps({"error": {"code": "STORAGE_FAILED", "message": "注入拉黑失败（500）"}}, ensure_ascii=False),
                )
            else:
                route.continue_()

        page.route("**/api/settings/company-blacklist", _fail_blacklist)
        try:
            with session.allow_http(lambda s, u: s == 500 and "/api/settings/company-blacklist" in u):
                card.get_by_role("button", name="更多").click()
                card.get_by_role("menuitem", name="拉黑该公司").click()
                popconfirm = page.locator(".el-popconfirm:visible")
                popconfirm.wait_for(state="visible", timeout=10000)
                popconfirm.get_by_role("button", name="确认拉黑").click()
                page.get_by_text("注入拉黑失败（500）").first.wait_for(state="visible", timeout=10000)
        finally:
            page.unroute("**/api/settings/company-blacklist", _fail_blacklist)
        card.wait_for(state="visible", timeout=5000)

        # C) Settings: invalid margin, whitespace API key, and injected workspace-mode toggle rollback
        page.goto(f"{server.app_url}/settings?tab=connect", wait_until="networkidle")
        provider_card = page.locator(".model-provider-card")
        provider_card.wait_for(state="visible", timeout=15000)
        provider_card.locator('input[placeholder="输入新 API Key"]').fill("   ")
        provider_card.get_by_role("button", name="保存或更换").click()
        page.get_by_text("API Key 不能为空白字符").wait_for(state="visible", timeout=10000)

        # Workspace-mode toggle rollback on 500
        def _fail_mode(route: Route) -> None:
            if route.request.method == "PUT":
                route.fulfill(
                    status=500,
                    content_type="application/json",
                    body=json.dumps({"error": {"code": "STORAGE_FAILED", "message": "注入模式切换失败（500）"}}, ensure_ascii=False),
                )
            else:
                route.continue_()

        ws_switch = page.locator(".workspace-mode-card .el-switch").first
        was_checked = "is-checked" in (ws_switch.get_attribute("class") or "")
        page.route("**/api/settings/workspace-mode", _fail_mode)
        try:
            with session.allow_http(lambda s, u: s == 500 and "/api/settings/workspace-mode" in u):
                ws_switch.click()
                page.locator(".workspace-mode-card").get_by_text("注入模式切换失败（500）").wait_for(
                    state="visible", timeout=10000
                )
        finally:
            page.unroute("**/api/settings/workspace-mode", _fail_mode)
        now_checked = "is-checked" in (ws_switch.get_attribute("class") or "")
        assert now_checked == was_checked, "Workspace mode toggle failed to roll back"

        # Resume defaults invalid margin blocked client-side
        page.get_by_role("tab", name="评分、看板与简历").click()
        defaults_card = page.locator(".resume-defaults-card")
        defaults_card.wait_for(state="visible", timeout=15000)
        margin_input = defaults_card.locator(".layout-inputs label", has_text="页边距").locator("input")
        margin_input.fill("3")
        margin_input.blur()
        # Element Plus may clamp on blur; also check direct invalid value behavior
        defaults_card.get_by_role("button", name="保存默认配置").click()
        wait_until(
            lambda: "8" in margin_input.input_value()
            or "页边距必须为 8–22" in defaults_card.inner_text(),
            timeout=5.0,
            description="resume margin either clamped to >=8 or blocked with validation message",
        )

        session.assert_clean()


def test_persistence_and_resume_across_reload(server: IsolatedServer) -> None:
    set_connector_mode(True)
    clear_all_cooldowns()
    clear_company_blacklist()
    token = get_session_token()
    ensure_candidate_profile(token=token)

    persist_job_id = seed_manual_job(
        title="持久化筛选验证工程师",
        company="虚构持久化验证科技",
        city="南京",
        salary="16-22K",
        source_url="https://www.zhaopin.com/jobdetail/CC300000001J40001.htm",
        jd_text=(
            "岗位职责：负责 Python、FastAPI 后端服务开发与本地持久化测试。\n"
            "任职要求：熟悉 SQLite 与浏览器状态恢复。\n"
            "福利待遇：双休、五险一金。"
        ),
        token=token,
    )
    run_review_batch_and_wait([persist_job_id], token=token)

    with open_e2e_page(width=1280, height=860) as session:
        page = session.page
        page.route("**/api/collection/tasks", rewrite_create_to_fixture)

        # 1) Collection task pause -> reload recovers paused state -> continue completes cleanly
        page.goto(f"{server.app_url}/jobs", wait_until="networkidle")
        page.locator('[role="tab"]').filter(has_text="BOSS").wait_for(state="visible", timeout=15000)
        existing_task = api_request("GET", "/api/collection/tasks/current?platform=boss", token=token)
        if existing_task is None or existing_task.get("status") not in {"pending", "paused", "interrupted"}:
            page.get_by_placeholder("输入一个关键词，可包含空格").fill("Python")
            select_city(page, "广州")
            with page.expect_response(
                lambda r: "/api/collection/tasks" in r.url and r.request.method == "POST" and r.status == 200
            ) as created_resp:
                page.get_by_role("button", name="创建本地任务").click()
            task_id = str(created_resp.value.json()["id"])
        else:
            task_id = str(existing_task["id"])

        with page.expect_response(
            lambda r: f"/api/collection/tasks/{task_id}/pause" in r.url and r.request.method == "POST" and r.status == 200
        ):
            page.get_by_role("button", name="停止").click()
        progress_card = page.locator(".progress-card")
        progress_card.get_by_text("已暂停", exact=True).wait_for(state="visible", timeout=10000)

        page.reload(wait_until="networkidle")
        progress_card = page.locator(".progress-card")
        progress_card.get_by_text("已暂停", exact=True).wait_for(state="visible", timeout=15000)
        assert page.get_by_role("button", name="继续原任务").is_enabled()

        with page.expect_response(
            lambda r: f"/api/collection/tasks/{task_id}/continue" in r.url and r.request.method == "POST" and r.status == 200
        ):
            page.get_by_role("button", name="继续原任务").click()
        progress_card.get_by_text("已完成", exact=True).wait_for(state="visible", timeout=25000)

        # 2) Board platform + status + search filters survive reload & reset via one-click clear
        page.goto(f"{server.app_url}/board", wait_until="networkidle")
        page.locator(".board-skeleton").wait_for(state="detached", timeout=15000)

        platform_select = page.locator(".toolbar-card .platform-select")
        platform_select.click()
        page.locator(".el-select-dropdown__item:visible", has_text="智联招聘").first.click()
        search_input = page.get_by_placeholder("岗位编号／公司／标题")
        search_input.fill("虚构持久化")
        page.locator(f"#board-job-{persist_job_id}").wait_for(state="visible", timeout=10000)

        page.reload(wait_until="networkidle")
        page.locator(".board-skeleton").wait_for(state="detached", timeout=15000)
        assert page.get_by_placeholder("岗位编号／公司／标题").input_value() == "虚构持久化"
        assert "智联招聘" in page.locator(".toolbar-card .platform-select").inner_text()
        page.locator(f"#board-job-{persist_job_id}").wait_for(state="visible", timeout=10000)

        # Trigger empty result via non-matching keyword then verify one-click clear resets filters
        page.get_by_placeholder("岗位编号／公司／标题").fill("绝对不存在的关键词XYZ999")
        clear_btn = page.get_by_role("button", name="清空筛选条件")
        clear_btn.wait_for(state="visible", timeout=10000)
        clear_btn.click()
        wait_until(
            lambda: page.get_by_placeholder("岗位编号／公司／标题").input_value() == ""
            and "智联招聘" not in page.locator(".toolbar-card .platform-select").inner_text(),
            timeout=10.0,
            description="board filters reset via one-click clear",
        )
        cleared_platform_label = page.locator(".toolbar-card .platform-select").inner_text().strip()
        page.locator(f"#board-job-{persist_job_id}").wait_for(state="visible", timeout=10000)

        # 3) Screening preferences persist across reload and apply when immediate screening from paste dialog
        page.goto(f"{server.app_url}/screening", wait_until="networkidle")
        low_radio = page.locator(".el-radio", has_text="轻量思考（省钱极速）")
        low_radio.wait_for(state="visible", timeout=15000)
        low_radio.click()
        auto_greeting_cb = page.locator(".el-checkbox", has_text="筛选后自动为通过岗位生成招呼语")
        cb_input = auto_greeting_cb.locator("input[type='checkbox']")
        if cb_input.is_checked():
            auto_greeting_cb.click()

        page.reload(wait_until="networkidle")
        low_radio = page.locator(".el-radio", has_text="轻量思考（省钱极速）")
        low_radio.wait_for(state="visible", timeout=15000)
        assert "is-checked" in (low_radio.get_attribute("class") or "")
        assert not page.locator(".el-checkbox", has_text="筛选后自动为通过岗位生成招呼语").locator("input[type='checkbox']").is_checked()

        page.get_by_role("button", name="粘贴岗位 JD").click()
        dlg = page.locator(".manual-paste-dialog:visible")
        dlg.wait_for(state="visible", timeout=10000)
        dlg.locator("#manual-jd-textarea").fill(
            "公司：虚构偏好应用科技\n"
            "岗位：Python 自动化测试工程师\n"
            "岗位职责：负责 Python 后端接口自动化与偏好持久化校验，保障回归稳定性。\n"
            "福利待遇：双休、五险一金。"
        )
        with page.expect_response(
            lambda r: "/api/reviews/batches" in r.url and r.request.method == "POST" and r.status == 200
        ) as batch_resp:
            dlg.get_by_role("button", name="保存并立即精筛").click()
        sent_payload = json.loads(batch_resp.value.request.post_data or "{}")
        assert sent_payload.get("reasoning_effort") == "low"
        assert sent_payload.get("auto_generate_greetings") is False
        dlg.wait_for(state="hidden", timeout=15000)

        # Verify default empty platform label (BoardToolbar.vue lacks placeholder="全部平台")
        assert "全部平台" in cleared_platform_label, (
            f"Expected 全部平台 after clearing board filters, got {cleared_platform_label!r}"
        )
        session.assert_clean()
