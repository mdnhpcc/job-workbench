from __future__ import annotations

from pathlib import Path

from playwright.async_api import Route, async_playwright

from backend.materials.renderer import _read_pdf_pages_and_size, resolve_render_browser


class RenderPageLimitError(RuntimeError):
    pass


class ExternalResourceBlockedError(RuntimeError):
    pass


async def render_local_html(
    html_path: Path,
    pdf_path: Path,
    *,
    browser_executable: Path,
    regular_font: Path,
    bold_font: Path,
) -> None:
    html = html_path.resolve(strict=True)
    pdf = pdf_path.resolve(strict=False)
    pdf.parent.mkdir(parents=True, exist_ok=True)
    resolved_browser = resolve_render_browser(browser_executable)
    if regular_font.is_file() and bold_font.is_file():
        font_css = f"""
    @font-face {{ font-family: 'Noto CJK'; src: url('{regular_font.resolve().as_uri()}'); font-weight: 400; }}
    @font-face {{ font-family: 'Noto CJK'; src: url('{bold_font.resolve().as_uri()}'); font-weight: 700; }}
    html, body {{ font-family: 'Noto CJK', sans-serif !important; }}
    """
    else:
        font_css = """
    html, body { font-family: 'Microsoft YaHei', 'PingFang SC', 'Noto Sans CJK SC', sans-serif !important; }
    """

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(executable_path=str(resolved_browser), headless=True)
        try:
            context = await browser.new_context(service_workers="block")
            page = await context.new_page()
            blocked_urls: list[str] = []

            async def block_external(route: Route) -> None:
                url = route.request.url
                if url.startswith(("file:", "data:", "http://127.0.0.1:", "http://localhost:")):
                    await route.continue_()
                else:
                    blocked_urls.append(url)
                    await route.abort("blockedbyclient")

            await page.route("**/*", block_external)
            await page.goto(html.as_uri(), wait_until="load")
            if blocked_urls:
                raise ExternalResourceBlockedError(f"EXTERNAL_RESOURCE_BLOCKED:{blocked_urls[0]}")
            await page.add_style_tag(content=font_css)
            await page.emulate_media(media="print")
            await page.pdf(
                path=str(pdf),
                format="A4",
                print_background=True,
                prefer_css_page_size=True,
                margin={"top": "0mm", "right": "0mm", "bottom": "0mm", "left": "0mm"},
            )
        finally:
            await browser.close()


def pdf_page_count(pdf_path: Path, pdfinfo_executable: Path) -> int:
    pages, _, _ = _read_pdf_pages_and_size(pdf_path, pdfinfo_executable)
    return pages


async def render_fixture_with_limit(
    html_path: Path,
    pdf_path: Path,
    *,
    browser_executable: Path,
    pdfinfo_executable: Path,
    regular_font: Path,
    bold_font: Path,
    maximum_pages: int = 2,
) -> int:
    await render_local_html(
        html_path,
        pdf_path,
        browser_executable=browser_executable,
        regular_font=regular_font,
        bold_font=bold_font,
    )
    pages = pdf_page_count(pdf_path, pdfinfo_executable)
    if pages > maximum_pages:
        raise RenderPageLimitError(f"PAGE_LIMIT_EXCEEDED:{pages}>{maximum_pages}")
    return pages
