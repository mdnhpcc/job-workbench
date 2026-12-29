"""E2E-C1: 7-route dual-mode navigation, viewport, settings, and board empty-state suite."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.e2e._harness import (
    IsolatedServer,
    assert_no_horizontal_overflow,
    clear_company_blacklist,
    open_e2e_page,
    set_connector_mode,
    start_isolated_server,
)

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def server() -> Iterator[IsolatedServer]:
    with start_isolated_server("c1-frontend") as srv:
        yield srv


def _verify_seven_routes(server: IsolatedServer, *, connector_enabled: bool) -> None:
    set_connector_mode(connector_enabled)
    route_landmarks: list[tuple[str, str]] = [
        ("/overview", "求职漏斗转化一览"),
        ("/candidates", "统一审核并保存事实"),
        ("/jobs", "粘贴任意平台岗位 JD（通用入库）"),
        ("/screening", "精筛记录（成功与失败均保留）"),
        ("/board", "刷新 HR 回复" if connector_enabled else "粘贴岗位 JD"),
        ("/diagnostics", "投递漏斗与分平台转化"),
        ("/settings?tab=connect", "大模型服务商与 API Key"),
    ]

    with open_e2e_page(width=1280, height=800) as session:
        page = session.page
        for path, expected_text in route_landmarks:
            page.goto(f"{server.app_url}{path}", wait_until="networkidle")
            page.locator(".app-shell").wait_for(state="visible", timeout=15000)
            page.get_by_text(expected_text).first.wait_for(state="visible", timeout=15000)

            if path == "/jobs":
                if connector_enabled:
                    page.locator('[role="tab"]').filter(has_text="BOSS").wait_for(state="visible", timeout=15000)
                else:
                    page.locator(".boss-collapsed-bar").wait_for(state="visible", timeout=15000)
            elif path == "/screening":
                page.get_by_role("button", name="粘贴岗位 JD").wait_for(state="visible", timeout=15000)
            elif path == "/board":
                page.locator(".board-skeleton").wait_for(state="detached", timeout=15000)
                page.locator(".board-empty-card").wait_for(state="visible", timeout=15000)
                if connector_enabled:
                    page.get_by_role("button", name="刷新 HR 回复").wait_for(state="visible", timeout=10000)
                else:
                    assert page.get_by_role("button", name="刷新 HR 回复").count() == 0
                    assert "刷新 HR 回复" not in page.locator(".board, .job-board, main").first.inner_text()
            elif path == "/diagnostics":
                page.get_by_text("高分被拒与超时未回诊断").wait_for(state="visible", timeout=15000)
                page.get_by_text("高频 JD 硬缺口跨岗体检").wait_for(state="visible", timeout=15000)

            if connector_enabled:
                page.locator(".boss-activity-bar").wait_for(state="visible", timeout=10000)
            else:
                assert page.locator(".boss-activity-bar").count() == 0

            app_text = page.locator("#app").inner_text().strip()
            assert app_text, f"Empty #app content on {path}"
            assert_no_horizontal_overflow(page, f"{'connector' if connector_enabled else 'pure'}:{path}")

        if not connector_enabled:
            session.assert_no_forbidden_requests()
        session.assert_clean()


def test_frontend_e2e_navigation_and_viewport_pure_mode(server: IsolatedServer) -> None:
    _verify_seven_routes(server, connector_enabled=False)


def test_frontend_e2e_navigation_and_viewport_connector_mode(server: IsolatedServer) -> None:
    _verify_seven_routes(server, connector_enabled=True)


def test_frontend_e2e_settings_provider_and_blacklist(server: IsolatedServer) -> None:
    set_connector_mode(False)
    clear_company_blacklist()
    with open_e2e_page(width=1280, height=800) as session:
        page = session.page
        page.goto(f"{server.app_url}/settings?tab=connect", wait_until="networkidle")
        provider_card = page.locator(".model-provider-card")
        provider_card.wait_for(state="visible", timeout=15000)

        # Select OpenAI preset
        provider_card.locator(".model-select").nth(0).click()
        page.locator(".el-select-dropdown__item:visible", has_text="OpenAI").first.click()

        # Enter custom model ID in filterable + allow-create ElSelect
        model_select = provider_card.locator(".model-select").nth(1)
        model_select.click()
        model_input = model_select.locator("input")
        model_input.fill("gpt-4.1-e2e-check")
        page.locator(".el-select-dropdown__item:visible", has_text="gpt-4.1-e2e-check").first.click()

        with page.expect_response(
            lambda r: "/api/settings/model-provider" in r.url and r.request.method == "PUT" and r.status == 200
        ):
            provider_card.get_by_role("button", name="保存模型配置").click()

        page.reload(wait_until="networkidle")
        provider_card = page.locator(".model-provider-card")
        provider_card.wait_for(state="visible", timeout=15000)
        assert "OpenAI" in provider_card.locator(".model-select").nth(0).inner_text()
        assert "gpt-4.1-e2e-check" in provider_card.locator(".model-select").nth(1).inner_text()

        # Reset back to default DeepSeek
        with page.expect_response(
            lambda r: "/api/settings/model-provider/reset" in r.url and r.request.method == "POST" and r.status == 200
        ):
            provider_card.get_by_role("button", name="恢复默认 DeepSeek").click()
        assert "DeepSeek（默认）" in provider_card.locator(".model-select").nth(0).inner_text()
        assert "deepseek-flash" in provider_card.locator(".model-select").nth(1).inner_text()

        # Switch to 评分、看板与简历 tab and test Company Blacklist flow
        page.get_by_role("tab", name="评分、看板与简历").click()
        blacklist_card = page.locator(".blacklist-card")
        blacklist_card.wait_for(state="visible", timeout=15000)

        blacklist_card.locator("textarea").fill("测试黑名单科技有限公司")
        blacklist_card.locator("input[placeholder*='拉黑原因']").fill("E2E 测试原因")
        with page.expect_response(
            lambda r: "/api/settings/company-blacklist" in r.url and r.request.method == "POST" and r.status == 200
        ):
            blacklist_card.get_by_role("button", name="加入黑名单").click()

        blacklist_card.get_by_text("测试黑名单科技有限公司").wait_for(state="visible", timeout=10000)
        assert "已拉黑 1 家" in blacklist_card.inner_text()

        page.reload(wait_until="networkidle")
        blacklist_card = page.locator(".blacklist-card")
        blacklist_card.wait_for(state="visible", timeout=15000)
        blacklist_card.get_by_text("测试黑名单科技有限公司").wait_for(state="visible", timeout=10000)
        assert "已拉黑 1 家" in blacklist_card.inner_text()

        with page.expect_response(
            lambda r: "/api/settings/company-blacklist" in r.url and r.request.method == "DELETE" and r.status == 200
        ):
            blacklist_card.get_by_role("button", name="移出").click()

        blacklist_card.get_by_text("当前暂无黑名单公司").wait_for(state="visible", timeout=10000)
        assert "已拉黑 0 家" in blacklist_card.inner_text()

        session.assert_clean()


def test_frontend_e2e_board_empty_and_interactions(server: IsolatedServer) -> None:
    set_connector_mode(False)
    with open_e2e_page(width=1280, height=800) as session:
        page = session.page
        page.goto(f"{server.app_url}/board", wait_until="networkidle")

        page.locator(".board-skeleton").wait_for(state="detached", timeout=15000)
        empty_card = page.locator(".board-empty-card")
        empty_card.wait_for(state="visible", timeout=15000)
        empty_card.get_by_role("button", name="前往模型筛选").wait_for(state="visible")
        empty_card.get_by_role("button", name="前往岗位采集").wait_for(state="visible")

        search_input = page.get_by_placeholder("岗位编号／公司／标题")
        search_input.fill("Python")
        clear_btn = page.get_by_role("button", name="清空搜索条件")
        clear_btn.wait_for(state="visible", timeout=10000)
        clear_btn.click()
        assert search_input.input_value() == ""

        page.locator(".status-select").click()
        expected_statuses = [
            "待沟通 (0)",
            "已联系，待回复 (0)",
            "沟通中 (0)",
            "可面试 (0)",
            "已拿 Offer (0)",
            "被拒绝 (0)",
            "已隐藏 (0)",
            "预筛淘汰 (0)",
        ]
        dropdown_options = page.locator(".el-select-dropdown__item:visible")
        for label in expected_statuses:
            dropdown_options.filter(has_text=label).first.wait_for(state="visible", timeout=10000)

        session.assert_no_forbidden_requests()
        session.assert_clean()
