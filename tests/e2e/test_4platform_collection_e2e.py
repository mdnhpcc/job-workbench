"""E2E-C2: Hardened independent 4-platform collection, cooldown, and board isolation suite."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.e2e._harness import (
    IsolatedServer,
    clear_all_cooldowns,
    ensure_candidate_profile,
    get_session_token,
    open_e2e_page,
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
    with start_isolated_server("c2-4platform") as srv:
        yield srv


def _ensure_board_jobs() -> None:
    token = get_session_token()
    ensure_candidate_profile(token=token)
    job_51 = seed_manual_job(
        title="前程无忧虚构 Python 工程师",
        company="虚构前程看板科技",
        city="广州",
        salary="15-20K",
        source_url="https://jobs.51job.com/all/15400099.html",
        jd_text=(
            "岗位职责：\n"
            "1. 负责 Python、FastAPI 后端接口设计与 SQLite 数据层开发。\n"
            "2. 维护自动化测试与本地调试流水线。\n"
            "任职要求：\n"
            "1. 熟悉 Python 3.12 与 HTTP 协议。\n"
            "福利待遇：双休、五险一金。"
        ),
        token=token,
    )
    job_zl = seed_manual_job(
        title="智联招聘虚构 Python 工程师",
        company="虚构智联看板科技",
        city="北京",
        salary="16-22K",
        source_url="https://www.zhaopin.com/jobdetail/CC100000099J40099.htm",
        jd_text=(
            "岗位职责：\n"
            "1. 负责 Python 后端服务与自动化测试体系研发。\n"
            "2. 持续优化离线数据采集与接口稳定性。\n"
            "任职要求：\n"
            "1. 熟悉 Python、FastAPI 与 SQLite。\n"
            "福利待遇：双休、五险一金。"
        ),
        token=token,
    )
    run_review_batch_and_wait([job_51, job_zl], auto_generate_greetings=False, token=token)


def test_four_platform_tabs_cities_settings_and_draft_isolation(server: IsolatedServer) -> None:
    set_connector_mode(False)
    clear_all_cooldowns()
    with open_e2e_page(width=1280, height=860) as session:
        page = session.page
        # Verify 4-platform collapsed wording in pure mode
        page.goto(f"{server.app_url}/jobs", wait_until="networkidle")
        collapsed_bar = page.locator(".boss-collapsed-bar")
        collapsed_bar.wait_for(state="visible", timeout=15000)
        assert "BOSS 直聘 / 猎聘 / 前程无忧 / 智联招聘" in collapsed_bar.inner_text()

        # Enable connector mode via real API so both BossActivityBar and auto-collection are active
        set_connector_mode(True)
        page.reload(wait_until="networkidle")
        tabs = page.locator('[role="tab"]')
        tabs.nth(3).wait_for(state="visible", timeout=15000)
        assert tabs.count() == 4
        tab_texts = [tabs.nth(i).inner_text().strip() for i in range(4)]
        assert any("BOSS" in t for t in tab_texts)
        assert any("猎聘" in t for t in tab_texts)
        assert any("前程无忧" in t for t in tab_texts)
        assert any("智联招聘" in t for t in tab_texts)

        # Edit BOSS keyword draft to verify draft isolation later
        kw_input = page.get_by_placeholder("输入一个关键词，可包含空格")
        kw_input.fill("BOSS草稿词")

        def ensure_advanced_open() -> None:
            header = page.locator("#advanced .el-collapse-item__header")
            if header.get_attribute("aria-expanded") != "true":
                header.click()
            page.locator("#advanced .el-collapse-item__wrap").wait_for(state="visible", timeout=10000)

        # Switch to Liepin: verify quota defaults 3 / 20 / 100 and no filter_irrelevant_titles
        tabs.filter(has_text="猎聘").click()
        page.get_by_text("猎聘为只读采集").wait_for(state="visible", timeout=10000)
        assert "https://www.liepin.com" in page.locator(".cdp-guide-alert").inner_text()
        assert "内置 40 城" in page.locator(".collection").inner_text()
        assert "默认 3 批" in page.locator(".collection").inner_text()
        ensure_advanced_open()
        adv_text = page.locator("#advanced").inner_text()
        assert "过滤标题不相关岗位" not in adv_text
        assert page.locator('#advanced input[aria-label="每组合批次数"]').input_value() == "3"
        assert page.locator('#advanced input[aria-label="每日列表额度"]').input_value() == "20"
        assert page.locator('#advanced input[aria-label="每日详情额度"]').input_value() == "100"

        # Switch to 51job: verify hot top-8 cities, foreground tab guide, filter_irrelevant_titles default ON
        tabs.filter(has_text="前程无忧").click()
        page.get_by_text("前程无忧为只读采集").wait_for(state="visible", timeout=10000)
        guide_51 = page.locator(".cdp-guide-alert").inner_text()
        assert "https://we.51job.com" in guide_51
        assert "前台标签页" in guide_51
        assert "内置 160 城" in page.locator(".collection").inner_text()
        assert "6 项官网筛选条件" in page.locator(".collection").inner_text()
        # Verify 51job renders city + 6 official multi-select filter selects (total 7 selects in search-grid)
        assert page.locator(".search-grid .el-select").count() == 7
        assert "月薪范围（多选）" in page.locator(".search-grid").inner_text()
        assert "公司规模（多选）" in page.locator(".search-grid").inner_text()
        wait_until(lambda: kw_input.input_value() == "", timeout=5.0, description="51job keyword draft empty")
        kw_input.fill("51job草稿词")

        # Verify top 8 hot cities
        city_select = page.locator(".search-grid .el-select").nth(0)
        city_select.click()
        page.locator(".el-select-dropdown__item:visible").first.wait_for(state="visible", timeout=10000)
        visible_cities = page.locator(".el-select-dropdown__item:visible").all_inner_texts()
        assert [c.strip() for c in visible_cities] == ["北京", "上海", "广州", "深圳", "杭州", "成都", "武汉", "南京"]
        page.keyboard.press("Escape")
        page.locator(".section-head-left b").click()
        wait_until(
            lambda: page.locator(".el-select-dropdown:visible").count() == 0,
            timeout=5.0,
            description="51job city dropdown closed",
        )

        ensure_advanced_open()
        assert "过滤标题不相关岗位" not in page.locator("#advanced").inner_text()
        assert "51job 搜词容易混入其他行业岗位" not in page.locator("#advanced").inner_text()
        assert page.locator('#advanced input[aria-label="每组合批次数"]').input_value() == "3"
        assert page.locator('#advanced input[aria-label="每日列表额度"]').input_value() == "20"
        assert page.locator('#advanced input[aria-label="每日详情额度"]').input_value() == "120"

        # Switch to Zhilian: verify hot top-8 cities, no "全国", 7 official filters, defaults 3 / 20 / 100, switch hidden
        tabs.filter(has_text="智联招聘").click()
        page.get_by_text("智联招聘为只读采集").wait_for(state="visible", timeout=10000)
        assert "https://www.zhaopin.com" in page.locator(".cdp-guide-alert").inner_text()
        assert "不支持「全国」" in page.locator(".collection").inner_text()
        assert "7 项官网筛选条件" in page.locator(".collection").inner_text()
        # Verify Zhilian renders city + 7 official filter selects (total 8 selects in search-grid)
        assert page.locator(".search-grid .el-select").count() == 8
        assert "薪资范围（智联官网筛选）" in page.locator(".search-grid").inner_text()
        assert "工作性质（多选）" in page.locator(".search-grid").inner_text()
        wait_until(lambda: kw_input.input_value() == "", timeout=5.0, description="zhilian keyword draft empty")

        city_select = page.locator(".search-grid .el-select").nth(0)
        city_select.click()
        page.locator(".el-select-dropdown__item:visible").first.wait_for(state="visible", timeout=10000)
        zl_top8 = [c.strip() for c in page.locator(".el-select-dropdown__item:visible").all_inner_texts()]
        assert zl_top8 == ["北京", "上海", "广州", "深圳", "杭州", "成都", "武汉", "南京"]
        city_select.locator("input").fill("全国")
        wait_until(
            lambda: page.locator(".el-select-dropdown__item:visible", has_text="全国").count() == 0,
            timeout=5.0,
            description="zhilian 全国 city absent",
        )
        page.keyboard.press("Escape")
        page.locator(".section-head-left b").click()
        wait_until(
            lambda: page.locator(".el-select-dropdown:visible").count() == 0,
            timeout=5.0,
            description="zhilian city dropdown closed",
        )

        ensure_advanced_open()
        assert "过滤标题不相关岗位" not in page.locator("#advanced").inner_text()
        assert "51job 搜词容易混入其他行业岗位" not in page.locator("#advanced").inner_text()
        assert page.locator('#advanced input[aria-label="每组合批次数"]').input_value() == "3"
        assert page.locator('#advanced input[aria-label="每日列表额度"]').input_value() == "20"
        assert page.locator('#advanced input[aria-label="每日详情额度"]').input_value() == "100"

        # Switch back to BOSS & 51job to verify draft isolation
        tabs.filter(has_text="BOSS").click()
        page.get_by_text("搜索条件（BOSS直聘自动采集）").wait_for(state="visible", timeout=10000)
        wait_until(lambda: kw_input.input_value() == "BOSS草稿词", timeout=5.0, description="BOSS draft restored")
        tabs.filter(has_text="前程无忧").click()
        page.get_by_text("前程无忧为只读采集").wait_for(state="visible", timeout=10000)
        wait_until(lambda: kw_input.input_value() == "51job草稿词", timeout=5.0, description="51job draft restored")

        session.assert_clean()


def test_51job_and_zhilian_fixture_collection_roundtrip(server: IsolatedServer) -> None:
    set_connector_mode(True)
    clear_all_cooldowns()
    ensure_candidate_profile()
    with open_e2e_page(width=1280, height=860) as session:
        page = session.page
        page.route("**/api/collection/tasks", rewrite_create_to_fixture)
        page.goto(f"{server.app_url}/jobs", wait_until="networkidle")
        tabs = page.locator('[role="tab"]')
        tabs.nth(3).wait_for(state="visible", timeout=15000)

        # --- 51job fixture collection ---
        tabs.filter(has_text="前程无忧").click()
        page.get_by_text("前程无忧为只读采集").wait_for(state="visible", timeout=10000)
        page.get_by_placeholder("输入一个关键词，可包含空格").fill("Python")
        select_city(page, "广州")
        # Pick 51job official multi-select salary filters ("8千以下" + "1-1.5万")
        page.locator(".search-grid .el-select").nth(1).click()
        page.locator(".el-select-dropdown__item:visible", has_text="8千以下").first.click()
        page.locator(".el-select-dropdown__item:visible", has_text="1-1.5万").first.click()
        page.keyboard.press("Escape")
        page.locator(".section-head-left b").click()
        wait_until(
            lambda: page.locator(".el-select-dropdown:visible").count() == 0,
            timeout=5.0,
            description="51job salary multi-select dropdown closed",
        )

        with page.expect_response(
            lambda r: "/api/collection/tasks" in r.url and r.request.method == "POST" and r.status == 200
        ) as create_resp:
            page.get_by_role("button", name="创建本地任务").click()
        created_51 = create_resp.value.json()
        assert created_51["platform"] == "51job"
        assert "liepin_filters" not in created_51["search"] or created_51["search"]["liepin_filters"] is None
        assert "zhilian_filters" not in created_51["search"] or created_51["search"]["zhilian_filters"] is None
        assert created_51["search"]["job51_filters"]["salary"] == ["201", "07"]
        assert created_51["settings"]["filter_irrelevant_titles"] is False

        page.get_by_role("button", name="开始采集").click()
        progress_card = page.locator(".progress-card")
        progress_card.get_by_text("已完成", exact=True).wait_for(state="visible", timeout=15000)
        p51_text = progress_card.inner_text()
        assert "搜索不限" not in p51_text
        assert "月薪：8千以下、1-1.5万" in p51_text
        assert "过滤标题不相关岗位" not in p51_text
        assert "不可用跳过" in p51_text

        page.get_by_text("Python后端工程师").first.wait_for(state="visible", timeout=10000)
        page.get_by_text("AI Python开发工程师").first.wait_for(state="visible", timeout=10000)
        page.get_by_text("机械结构工程师").first.wait_for(state="visible", timeout=10000)

        # Open detail dialog for 51job job and verify inline JD rendered
        page.locator(".el-table__body-wrapper tr").first.get_by_role("button").click()
        dialog = page.locator(".el-dialog:visible")
        dialog.wait_for(state="visible", timeout=10000)
        dialog.get_by_text("负责核心后端 API").wait_for(state="visible", timeout=10000)
        assert "负责核心后端 API" in dialog.inner_text()
        dialog.locator(".el-dialog__headerbtn").click()
        dialog.wait_for(state="hidden", timeout=10000)

        # --- Zhilian fixture collection ---
        tabs.filter(has_text="智联招聘").click()
        page.get_by_text("智联招聘为只读采集").wait_for(state="visible", timeout=10000)
        page.get_by_placeholder("输入一个关键词，可包含空格").fill("Python")
        select_city(page, "北京")
        # Pick Zhilian official single-select salary filter ("10K-15K")
        page.locator(".search-grid .el-select").nth(1).click()
        page.locator(".el-select-dropdown__item:visible", has_text="10K-15K").first.click()

        with page.expect_response(
            lambda r: "/api/collection/tasks" in r.url and r.request.method == "POST" and r.status == 200
        ) as create_zl_resp:
            page.get_by_role("button", name="创建本地任务").click()
        created_zl = create_zl_resp.value.json()
        assert created_zl["platform"] == "zhilian"
        assert "liepin_filters" not in created_zl["search"] or created_zl["search"]["liepin_filters"] is None
        assert "job51_filters" not in created_zl["search"] or created_zl["search"]["job51_filters"] is None
        assert created_zl["search"]["zhilian_filters"]["sl"] == "10001,15000"

        page.get_by_role("button", name="开始采集").click()
        progress_card.get_by_text("已完成", exact=True).wait_for(state="visible", timeout=15000)
        zl_text = progress_card.inner_text()
        assert "搜索不限" not in zl_text
        assert "薪资：10K-15K" in zl_text
        assert "过滤标题不相关岗位" not in zl_text
        assert "不可用跳过" in zl_text

        page.get_by_text("虚构智联回填科技有限公司").first.wait_for(state="visible", timeout=10000)
        page.get_by_text("AI 平台研发工程师").first.wait_for(state="visible", timeout=10000)
        page.locator(".el-table__body-wrapper tr").first.get_by_role("button").click()
        dialog = page.locator(".el-dialog:visible")
        dialog.wait_for(state="visible", timeout=10000)
        dialog.get_by_text("负责核心后端接口研发与自动化测试体系建设").wait_for(state="visible", timeout=10000)
        assert "负责核心后端接口研发与自动化测试体系建设" in dialog.inner_text()
        dialog.locator(".el-dialog__headerbtn").click()
        dialog.wait_for(state="hidden", timeout=10000)

        # Verify top activity bar synced to zhilian and hides 已发送 chip
        activity_bar = page.locator(".boss-activity-bar")
        wait_until(
            lambda: activity_bar.get_attribute("data-platform") == "zhilian"
            and "智联招聘" in activity_bar.locator(".platform-select").inner_text(),
            timeout=5.0,
            description="activity bar synced to zhilian",
        )
        assert "已发送" not in activity_bar.inner_text()

        session.assert_clean()


def test_cross_platform_cooldown_dot_and_clear(server: IsolatedServer) -> None:
    set_connector_mode(True)
    clear_all_cooldowns()
    with risk_cooldown_file(
        server.runtime_dir,
        "zhilian",
        reason_code="safety_login_required",
        minutes=15,
    ):
        with open_e2e_page(width=1280, height=860) as session:
            page = session.page
            page.goto(f"{server.app_url}/jobs", wait_until="networkidle")
            activity_bar = page.locator(".boss-activity-bar")
            activity_bar.wait_for(state="visible", timeout=15000)

            # Viewing BOSS shows cross-platform red dot because zhilian is cooling down
            dot = activity_bar.locator(".cross-platform-cooldown-dot")
            dot.wait_for(state="visible", timeout=10000)
            assert "智联招聘" in (dot.get_attribute("title") or "")

            # Switch to zhilian tab -> cooldown banner appears & dot disappears & no 已发送 chip
            page.locator('[role="tab"]').filter(has_text="智联招聘").click()
            cooldown_alert = page.locator(".card-cooldown-alert")
            cooldown_alert.wait_for(state="visible", timeout=10000)
            assert "智联招聘账号风控冷却中" in cooldown_alert.inner_text()
            assert "智联招聘登录失效" in cooldown_alert.inner_text()
            assert activity_bar.locator(".cross-platform-cooldown-dot").count() == 0
            assert "已发送" not in activity_bar.inner_text()

            # Click 解除冷却 -> real POST /api/settings/risk-cooldown/clear?platform=zhilian
            with page.expect_response(
                lambda r: "/api/settings/risk-cooldown/clear" in r.url
                and "platform=zhilian" in r.url
                and r.request.method == "POST"
                and r.status == 200
            ):
                page.locator(".card-cooldown-banner").get_by_role("button", name="解除冷却").click()

            cooldown_alert.wait_for(state="detached", timeout=10000)
            activity_bar.locator(".risk-cooldown-chip").wait_for(state="detached", timeout=10000)
            assert "风控冷却中" not in activity_bar.inner_text()

            session.assert_clean()


def test_board_4platform_filter_badges_and_readonly_isolation(server: IsolatedServer) -> None:
    set_connector_mode(True)
    clear_all_cooldowns()
    _ensure_board_jobs()

    with open_e2e_page(width=1280, height=860) as session:
        page = session.page
        page.goto(f"{server.app_url}/board", wait_until="networkidle")
        page.locator(".board-skeleton").wait_for(state="detached", timeout=15000)

        platform_select = page.locator(".toolbar-card .platform-select")
        platform_select.wait_for(state="visible", timeout=15000)

        # Filter to 前程无忧
        platform_select.click()
        page.locator(".el-select-dropdown__item:visible", has_text="前程无忧").first.click()
        page.get_by_text("前程无忧虚构 Python 工程师").wait_for(state="visible", timeout=10000)
        assert page.get_by_text("智联招聘虚构 Python 工程师").count() == 0
        card_51 = page.locator("article.job-card").first
        assert card_51.locator(".source-badge--51job").count() == 1
        assert card_51.get_by_role("button", name="原岗位页面").is_enabled()
        assert "加入批量招呼发送名单" not in card_51.inner_text()
        assert "审核并确认发送" not in card_51.inner_text()

        # Filter to 智联招聘
        platform_select.click()
        page.locator(".el-select-dropdown__item:visible", has_text="智联招聘").first.click()
        page.get_by_text("智联招聘虚构 Python 工程师").wait_for(state="visible", timeout=10000)
        assert page.get_by_text("前程无忧虚构 Python 工程师").count() == 0
        card_zl = page.locator("article.job-card").first
        assert card_zl.locator(".source-badge--zhilian").count() == 1
        assert card_zl.get_by_role("button", name="原岗位页面").is_enabled()
        assert "加入批量招呼发送名单" not in card_zl.inner_text()
        assert "审核并确认发送" not in card_zl.inner_text()

        session.assert_clean()
