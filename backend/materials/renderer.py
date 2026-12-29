from __future__ import annotations

import asyncio
import hashlib
import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from playwright.async_api import Route, async_playwright

from backend.materials.themes import DEFAULT_RESUME_THEME_ID, get_theme_spec, resolve_theme_id
from backend.profiles.schemas import DEFAULT_SECTION_ORDER
from backend.runtime_paths import guarded_child
from backend.settings.connectivity import detect_chrome_executable


class MaterialRenderError(RuntimeError):
    pass


_SYSTEM_FALLBACK_FONT_CSS = (
    "html,body{font-family:'Microsoft YaHei','PingFang SC','Noto Sans CJK SC',sans-serif!important}"
)
_PDF_RENDER_DPI = 144


def detect_edge_executable() -> Path | None:
    """Detect an installed Microsoft Edge executable from standard Windows/macOS paths or PATH."""
    seen: set[str] = set()
    candidates: list[Path] = []

    def _add(raw: str | Path | None) -> None:
        if not raw:
            return
        text = str(raw).strip()
        if not text:
            return
        key = text.lower() if os.name == "nt" else text
        if key in seen:
            return
        seen.add(key)
        candidates.append(Path(text))

    if sys.platform == "darwin":
        _add(Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"))
        _add(Path.home() / "Applications" / "Microsoft Edge.app" / "Contents" / "MacOS" / "Microsoft Edge")
    elif os.name == "nt":
        for env_key in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
            base = os.environ.get(env_key, "").strip()
            if base:
                _add(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
        _add(Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"))
        _add(Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"))

    for name in ("msedge", "msedge.exe", "microsoft-edge"):
        found = shutil.which(name)
        if found:
            _add(found)

    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def detect_render_browser(configured: Path | None = None) -> Path | None:
    """Return managed browser when present, otherwise fall back to system Chrome or Edge."""
    if configured is not None:
        try:
            if configured.is_file():
                return configured
        except OSError:
            pass
    chrome = detect_chrome_executable()
    if chrome is not None:
        return chrome
    return detect_edge_executable()


def resolve_render_browser(configured: Path | None = None) -> Path:
    browser = detect_render_browser(configured)
    if browser is None:
        raise MaterialRenderError("RENDER_BROWSER_UNAVAILABLE")
    return browser


def _read_pdf_pages_and_size(pdf_path: Path, pdfinfo_path: Path | None = None) -> tuple[int, float, float]:
    """Read total PDF page count and page-1 dimensions in points (pdfinfo first, pdfminer.six fallback)."""
    if pdfinfo_path is not None and pdfinfo_path.is_file():
        try:
            info = subprocess.run(
                [str(pdfinfo_path), str(pdf_path)],
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            ).stdout
        except subprocess.SubprocessError as exc:
            raise MaterialRenderError("PDF_INSPECTION_FAILED") from exc
        pages_match = re.search(r"^Pages:\s+(\d+)$", info, re.M)
        size_match = re.search(r"^Page size:\s+([\d.]+) x ([\d.]+) pts", info, re.M)
        if not pages_match or not size_match:
            raise MaterialRenderError("PDF_INSPECTION_FAILED")
        pages = int(pages_match.group(1))
        width, height = map(float, size_match.groups())
        if pages < 1 or width <= 0 or height <= 0:
            raise MaterialRenderError("PDF_INSPECTION_FAILED")
        return pages, width, height

    from pdfminer.pdfdocument import PDFDocument
    from pdfminer.pdfpage import PDFPage
    from pdfminer.pdfparser import PDFParser

    try:
        with pdf_path.open("rb") as stream:
            parser = PDFParser(stream)
            document = PDFDocument(parser)
            pages = 0
            first_width = 0.0
            first_height = 0.0
            for page in PDFPage.create_pages(document):
                pages += 1
                if pages == 1:
                    box = getattr(page, "mediabox", None)
                    if not box or len(box) != 4:
                        raise MaterialRenderError("PDF_INSPECTION_FAILED")
                    width = abs(float(box[2]) - float(box[0]))
                    height = abs(float(box[3]) - float(box[1]))
                    rotate = int(getattr(page, "rotate", 0) or 0) % 180
                    if rotate == 90:
                        width, height = height, width
                    first_width, first_height = width, height
    except MaterialRenderError:
        raise
    except Exception as exc:
        raise MaterialRenderError("PDF_INSPECTION_FAILED") from exc
    if pages < 1 or first_width <= 0 or first_height <= 0:
        raise MaterialRenderError("PDF_INSPECTION_FAILED")
    return pages, first_width, first_height


def _render_pdf_to_pngs(
    pdf_path: Path,
    target: Path,
    pages: int,
    pdftoppm_path: Path | None = None,
) -> None:
    """Rasterize each PDF page to target/page-{index}.png at 144 DPI (pdftoppm first, pypdfium2 fallback)."""
    if pdftoppm_path is not None and pdftoppm_path.is_file():
        prefix = target / "page"
        try:
            subprocess.run(
                [str(pdftoppm_path), "-png", "-r", str(_PDF_RENDER_DPI), str(pdf_path), str(prefix)],
                check=True,
                capture_output=True,
            )
        except subprocess.SubprocessError as exc:
            raise MaterialRenderError("PNG_RENDER_FAILED") from exc
        return

    import pypdfium2 as pdfium

    doc = None
    try:
        doc = pdfium.PdfDocument(str(pdf_path))
        if len(doc) != pages:
            raise MaterialRenderError("PNG_PAGE_COUNT_MISMATCH")
        scale = _PDF_RENDER_DPI / 72.0
        for index in range(pages):
            page = doc[index]
            try:
                bitmap = page.render(scale=scale)
                try:
                    pil_image = bitmap.to_pil()
                    try:
                        pil_image.save(target / f"page-{index + 1}.png", format="PNG")
                    finally:
                        pil_image.close()
                finally:
                    bitmap.close()
            finally:
                page.close()
    except MaterialRenderError:
        raise
    except Exception as exc:
        raise MaterialRenderError("PNG_RENDER_FAILED") from exc
    finally:
        if doc is not None:
            doc.close()


_POSIX_VISUAL_MASTER_LOCAL_FALLBACKS: dict[str, tuple[str, ...]] = {
    "vm-yahei": ("Microsoft YaHei", "PingFang SC", "Hiragino Sans GB", "Heiti SC", "Noto Sans CJK SC"),
    "vm-yahei-bold": (
        "Microsoft YaHei Bold",
        "PingFang SC Semibold",
        "PingFang SC",
        "Hiragino Sans GB",
        "Heiti SC",
        "Noto Sans CJK SC",
    ),
    "vm-arial": ("Arial", "Helvetica Neue", "Helvetica", "PingFang SC"),
    "vm-black": ("Arial Black", "Helvetica Neue Bold", "PingFang SC Semibold", "Arial"),
    "vm-bold-italic": ("Arial Bold Italic", "Helvetica Neue Bold Italic", "Helvetica Bold Oblique", "Arial"),
    "vm-italic": ("Arial Italic", "Helvetica Neue Italic", "Helvetica Oblique", "Arial"),
}


def _build_posix_visual_master_fallback_css(
    regular_uri: str | None = None,
    bold_uri: str | None = None,
) -> str:
    """Build local-only @font-face and fallback font-family rules for visual-master-v2 on non-Windows."""
    rules: list[str] = []
    regular_src = f",url('{regular_uri}')" if regular_uri else ""
    bold_src = f",url('{bold_uri}')" if bold_uri else ""
    if regular_uri:
        rules.append(f"@font-face{{font-family:'Noto Sans CJK SC';src:url('{regular_uri}');font-weight:400}}")
    if bold_uri:
        rules.append(f"@font-face{{font-family:'Noto Sans CJK SC';src:url('{bold_uri}');font-weight:700}}")
    rules.append(
        "@font-face{font-family:vm-yahei;src:local('PingFang SC'),local('Hiragino Sans GB'),"
        f"local('Heiti SC'),local('Noto Sans CJK SC'){regular_src};font-weight:400;font-style:normal}}"
    )
    rules.append(
        "@font-face{font-family:vm-yahei-bold;src:local('PingFang SC Semibold'),local('PingFang SC'),"
        f"local('Hiragino Sans GB'),local('Heiti SC'),local('Noto Sans CJK SC'){bold_src};font-weight:700;font-style:normal}}"
    )
    rules.append(
        "@font-face{font-family:vm-arial;src:local('Arial'),local('Helvetica Neue'),"
        f"local('PingFang SC'){regular_src};font-weight:400;font-style:normal}}"
    )
    rules.append(
        "@font-face{font-family:vm-black;src:local('Arial Black'),local('Helvetica Neue Bold'),"
        f"local('PingFang SC Semibold'),local('Arial'){bold_src};font-weight:700;font-style:normal}}"
    )
    rules.append(
        "@font-face{font-family:vm-bold-italic;src:local('Arial Bold Italic'),local('Helvetica Neue Bold Italic'),"
        f"local('Arial'),local('Helvetica Neue'){bold_src};font-weight:700;font-style:italic}}"
    )
    rules.append(
        "@font-face{font-family:vm-italic;src:local('Arial Italic'),local('Helvetica Neue Italic'),"
        f"local('Arial'),local('Helvetica Neue'){regular_src};font-weight:400;font-style:italic}}"
    )
    cjk_stack = "'PingFang SC','Hiragino Sans GB','Heiti SC','Noto Sans CJK SC',sans-serif"
    latin_stack = "'Helvetica Neue','Arial','PingFang SC','Hiragino Sans GB','Heiti SC','Noto Sans CJK SC',sans-serif"
    rules.append(f"html,body{{font-family:vm-arial,vm-yahei,{latin_stack}}}")
    rules.append(f"h1,h2,h4,.experience-role,.education{{font-family:vm-yahei-bold,{cjk_stack}}}")
    rules.append(f"h3,.date{{font-family:vm-black,vm-yahei-bold,{latin_stack}}}")
    rules.append(f"li{{font-family:vm-yahei,{cjk_stack}}}")
    rules.append(f".tech-stack{{font-family:vm-italic,vm-yahei,{latin_stack}}}")
    return "\n".join(rules)


async def _load_visual_master_fonts(
    page: Any,
    *,
    regular_uri: str | None = None,
    bold_uri: str | None = None,
    platform_name: str | None = None,
) -> None:
    """Load visual-master-v2 faces strictly on Windows, or with local-only graceful fallback on non-Windows."""
    from backend.materials.presentation import FACES

    current_platform = sys.platform if platform_name is None else platform_name
    faces = [
        {"alias": alias, "local": local, "weight": weight, "style": style}
        for alias, local, weight, style in FACES.values()
    ]
    if current_platform == "win32":
        try:
            await page.evaluate(
                """async faces => {
  for (const f of faces) {
    const font = new FontFace(f.alias, 'local("' + f.local + '")', { weight: f.weight, style: f.style });
    await font.load();
    document.fonts.add(font);
  }
}""",
                faces,
            )
        except Exception as exc:
            raise MaterialRenderError("VISUAL_MASTER_FONT_UNAVAILABLE") from exc
        return

    fallback_faces = []
    for f in faces:
        candidates = list(_POSIX_VISUAL_MASTER_LOCAL_FALLBACKS.get(f["alias"], (f["local"],)))
        if f["local"] not in candidates:
            candidates.insert(0, f["local"])
        fallback_uri = bold_uri if f["weight"] == "700" else regular_uri
        fallback_faces.append(
            {
                **f,
                "candidates": candidates,
                "fallback_uri": fallback_uri,
            }
        )
    fallback_css = _build_posix_visual_master_fallback_css(regular_uri=regular_uri, bold_uri=bold_uri)
    await page.add_style_tag(content=fallback_css)
    await page.evaluate(
        """async faces => {
  for (const f of faces) {
    let loaded = false;
    for (const candidate of f.candidates) {
      try {
        const font = new FontFace(f.alias, 'local("' + candidate + '")', { weight: f.weight, style: f.style });
        await font.load();
        document.fonts.add(font);
        loaded = true;
        break;
      } catch (_err) {
        // Try next local fallback candidate
      }
    }
    if (!loaded && f.fallback_uri) {
      try {
        const font = new FontFace(f.alias, 'url("' + f.fallback_uri + '")', { weight: f.weight, style: f.style });
        await font.load();
        document.fonts.add(font);
      } catch (_err) {
        // Fall back to CSS system font stack without failing render
      }
    }
  }
}""",
        fallback_faces,
    )


async def _render_html_on_context(
    context: Any,
    html_path: Path,
    pdf_path: Path,
    regular: Path,
    bold: Path,
) -> None:
    allowed = {html_path.resolve(strict=True).as_uri()}
    regular_uri: str | None = None
    bold_uri: str | None = None
    if regular.is_file() and bold.is_file():
        regular_uri = regular.resolve(strict=True).as_uri()
        bold_uri = bold.resolve(strict=True).as_uri()
        allowed.add(regular_uri)
        allowed.add(bold_uri)
        font_css = (
            f"@font-face{{font-family:'Noto CJK';src:url('{regular_uri}');font-weight:400}}\n"
            f"    @font-face{{font-family:'Noto CJK';src:url('{bold_uri}');font-weight:700}}\n"
            "    html,body{font-family:'Noto CJK',sans-serif!important}"
        )
    else:
        font_css = _SYSTEM_FALLBACK_FONT_CSS
    blocked: list[str] = []
    page = await context.new_page()
    try:
        async def allow(route: Route) -> None:
            if route.request.url in allowed:
                await route.continue_()
            else:
                blocked.append(route.request.url)
                await route.abort("blockedbyclient")

        await page.route("**/*", allow)
        await page.goto(html_path.resolve(strict=True).as_uri(), wait_until="load")
        if blocked:
            raise MaterialRenderError("TEMPLATE_RESOURCE_BLOCKED")
        if await page.locator('meta[name="pdf-visual-template"][content="visual-master-v2"]').count():
            await _load_visual_master_fonts(page, regular_uri=regular_uri, bold_uri=bold_uri)
        elif await page.locator('meta[name="pdf-visual-template"][content="css-theme-v1"]').count():
            if regular_uri and bold_uri:
                theme_font_css = (
                    f"@font-face{{font-family:'Noto Sans CJK SC';src:url('{regular_uri}');font-weight:400}}\n"
                    f"@font-face{{font-family:'Noto Sans CJK SC';src:url('{bold_uri}');font-weight:700}}"
                )
                await page.add_style_tag(content=theme_font_css)
        else:
            await page.add_style_tag(content=font_css)
        await page.evaluate("document.fonts.ready")
        await page.emulate_media(media="print")
        await page.pdf(
            path=str(pdf_path),
            format="A4",
            print_background=True,
            prefer_css_page_size=True,
            margin={"top": "0mm", "right": "0mm", "bottom": "0mm", "left": "0mm"},
        )
        if blocked:
            raise MaterialRenderError("TEMPLATE_RESOURCE_BLOCKED")
    finally:
        await page.close()


async def _render_allowed_html(
    html_path: Path,
    pdf_path: Path,
    browser: Path,
    regular: Path,
    bold: Path,
) -> None:
    browser_executable = resolve_render_browser(browser)
    async with async_playwright() as playwright:
        launched = await playwright.chromium.launch(executable_path=str(browser_executable), headless=True)
        try:
            context = await launched.new_context(service_workers="block")
            try:
                await _render_html_on_context(context, html_path, pdf_path, regular, bold)
            finally:
                await context.close()
        finally:
            await launched.close()


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _section(title: str, body: str) -> str:
    return f"<section><h2>{html.escape(title, quote=True)}</h2>{body}</section>" if body else ""


def build_resume_markup(content: dict[str, Any], *, theme_id: str = DEFAULT_RESUME_THEME_ID) -> str:
    if resolve_theme_id(theme_id) != DEFAULT_RESUME_THEME_ID:
        from backend.materials.presentation import markup

        return markup(content, strip_inline_color=True)
    if content.get("visual_template") == "visual-master-v2":
        from backend.materials.presentation import markup

        return markup(content)
    soft_wrap = set(content.get("display_soft_wrap_ids", []))

    def text(item, *, preserve_lines=False):
        original = item["text"]
        value = original.replace("\r\n", "\n").replace("\r", "\n")
        if item.get("id") in soft_wrap and not preserve_lines:
            # Only PDF continuations involving CJK glyphs are unambiguous here.
            # Blank lines and ASCII-to-ASCII boundaries retain their paragraphs.
            value = re.sub(
                r"(?<=[\u2e80-\u2fff\u3400-\u9fff])[^\S\n]*\n(?![^\S\n]*\n)[^\S\n]*(?=[^\s•*+])",
                "",
                value,
            )
            value = re.sub(
                r"(?<=[^\s。！？.!?])[^\S\n]*\n(?![^\S\n]*\n)[^\S\n]*(?=[\u2e80-\u2fff\u3400-\u9fff])",
                "",
                value,
            )
        return html.escape(value.strip(), quote=True)

    def attributes(item):
        return (
            f'data-fact-id="{html.escape(item["id"], quote=True)}" '
            f'data-source-text="{html.escape(item["text"], quote=True)}"'
        )

    def body(parent, excluded=()):
        def items(values):
            rows = "".join(f"<li {attributes(item)}>{text(item)}</li>" for item in values)
            return f"<ul>{rows}</ul>" if rows else ""

        values = [item for item in parent["content"] if item["id"] not in excluded]
        if not parent.get("groups"):
            return items(values)
        output = items([item for item in values if not item.get("group_id")])
        for group in parent["groups"]:
            group_items = [item for item in values if item.get("group_id") == group["id"]]
            if not group_items:
                continue
            output += f'<h4 data-group-id="{html.escape(group["id"], quote=True)}">{html.escape(group["title"], quote=True)}</h4>'
            output += items(group_items)
        return output

    generic = {"信息", "基本信息", "个人信息"}
    name = next((x for x in content["basic_info"] if x["label"].strip() in {"姓名", "名字", "name", "Name"}), None)
    if name is None and content["basic_info"]:
        first = content["basic_info"][0]
        if first["label"].strip() in generic and re.fullmatch(r"[^：:@|\n\r]{1,40}", first["text"].strip()):
            name = first
    basic = ""
    for item in content["basic_info"]:
        if item is name:
            continue
        label = item["label"].strip()
        prefix = "" if label in generic else html.escape(label, quote=True) + "："
        basic += f"<span {attributes(item)}>{prefix}{text(item, preserve_lines=True)}</span>"
    identity = (f"<h1 {attributes(name)}>{text(name)}</h1>" if name else "") + f'<div class="contact-details">{basic}</div>'
    photo = ""
    if content.get("photo"):
        from backend.profiles.schemas import ResumePhoto

        image = ResumePhoto.model_validate(content["photo"])
        photo = (
            f'<img class="portrait" src="data:{image.media_type};base64,{image.data_base64}" '
            f'width="{image.width}" height="{image.height}" alt="证件照">'
        )
    summary = "".join(f"<li {attributes(x)}>{text(x)}</li>" for x in content.get("summary", []))
    skills = "".join(f"<li {attributes(x)}>{text(x)}</li>" for x in content["skills"])

    def heading(parent, work=False):
        title = html.escape(parent["company" if work else "name"], quote=True)
        role = html.escape(parent["position" if work else "role"], quote=True)
        date = html.escape(parent["time"], quote=True)
        date_html = f'<strong class="date">{date}</strong>' if date else ""
        role_html = f'<p class="position">{role}</p>' if role else ""
        return f'<div class="experience-head"><h3>{title}</h3>{date_html}</div>{role_html}'

    works = "".join("<article>" + heading(x, True) + body(x) + "</article>" for x in content["work_experiences"])
    projects = ""
    for project in content["projects"]:
        stack = set(content.get("project_tech_stack_ids", {}).get(project["id"], []))
        title = "<article>" + heading(project)
        tech = "".join(
            f'<p class="tech-stack" {attributes(item)}>{text(item)}</p>'
            for item in project["content"]
            if item["id"] in stack
        )
        projects += title + tech + body(project, stack) + "</article>"
    education = ""
    for item in content["education"]:
        lines = item["text"].strip().replace("\r\n", "\n").split("\n")
        columns = re.split(r"[ \t]{3,}", lines[0], maxsplit=1)
        first = "<strong>" + html.escape(columns[0], quote=True) + "</strong>"
        if len(columns) == 2:
            first += "<span>" + html.escape(columns[1], quote=True) + "</span>"
        rest = "\n".join(lines[1:])
        rest_html = f"<p>{html.escape(rest, quote=True)}</p>" if rest else ""
        education += f'<div class="education" {attributes(item)}><div class="education-head">{first}</div>{rest_html}</div>'
    certificates = "".join(
        f'<span class="certificate" {attributes(x)}>{text(x, preserve_lines=True)}</span>'
        for x in content["certificates"]
    )
    sections = {
        "summary": _section("个人总结", f"<ul>{summary}</ul>" if summary else ""),
        "skills": _section("专业技能", f"<ul>{skills}</ul>" if skills else ""),
        "work_experiences": _section("工作经历", works),
        "projects": _section("项目经历", projects),
        "education": _section("教育经历", education),
        "certificates": _section("技能证书", certificates),
    }
    order = content.get("section_order") or DEFAULT_SECTION_ORDER
    return (
        f'<header class="identity">{photo}<div class="identity-text">{identity}</div></header>'
        + "".join(sections[key] for key in order if key in sections)
    )


def theme_layout_css_vars(layout: dict[str, Any], theme_id: str) -> str:
    spec = get_theme_spec(theme_id)
    font_px = float(layout.get("font_size_px", 12.0))
    leading = float(layout.get("line_height", 1.42))
    margin_mm = int(layout.get("page_margin_mm", 11))
    size_pt = font_px * 0.75
    space_scale = max(0.68, min(1.25, (leading / 1.42) * float(spec["space_scale_factor"])))
    return f":root{{--body-size:{size_pt:.2f}pt;--body-leading:{leading:.2f};--page-margin:{margin_mm}mm;--space-scale:{space_scale:.3f}}}"


def layout_css_vars(layout: dict[str, Any]) -> str:
    font_px = float(layout.get("font_size_px", 12.0))
    leading = float(layout.get("line_height", 1.42))
    margin_mm = int(layout.get("page_margin_mm", 11))
    if abs(font_px - 12.6) < 0.01 and abs(leading - 1.42) < 0.005 and margin_mm == 14:
        return (
            ":root{--body-size:9.45pt;--body-leading:13.5pt;--page-margin:14mm;"
            "--page-margin-top:62.25pt;--page-margin-x:75.75pt;--page-margin-bottom:50.67pt;--space-scale:1}"
            "@page{margin:62.25pt 75.75pt 50.67pt}"
        )
    size_pt = font_px * 0.75
    leading_pt = 13.5 * (size_pt / 9.45) * (leading / 1.42)
    margin_scale = margin_mm / 14.0
    space_scale = max(0.68, min(1.20, leading / 1.42))
    top_pt = 62.25 * margin_scale
    x_pt = 75.75 * margin_scale
    bottom_pt = 50.67 * margin_scale
    return (
        f":root{{--body-size:{size_pt:.2f}pt;--body-leading:{leading_pt:.2f}pt;--page-margin:{margin_mm}mm;"
        f"--page-margin-top:{top_pt:.2f}pt;--page-margin-x:{x_pt:.2f}pt;"
        f"--page-margin-bottom:{bottom_pt:.2f}pt;--space-scale:{space_scale:.3f}}}"
        f"@page{{margin:{top_pt:.2f}pt {x_pt:.2f}pt {bottom_pt:.2f}pt}}"
    )


def _last_page_fill_ratio(pdf_path: Path) -> float | None:
    try:
        from pdfminer.high_level import extract_pages
        from pdfminer.layout import LTFigure, LTImage, LTTextContainer

        last_page = None
        for page in extract_pages(pdf_path):
            last_page = page
        if last_page is None:
            return None
        page_h = float(last_page.height)
        if page_h <= 0:
            return None
        blocks: list[tuple[float, float]] = []

        def collect(element: Any) -> None:
            if isinstance(element, LTTextContainer):
                if element.get_text().strip():
                    blocks.append((page_h - float(element.y1), page_h - float(element.y0)))
                return
            if isinstance(element, (LTFigure, LTImage)):
                if float(element.width) > 0 and float(element.height) > 0:
                    blocks.append((page_h - float(element.y1), page_h - float(element.y0)))
                return
            if hasattr(element, "__iter__"):
                for child in element:
                    collect(child)

        collect(last_page)
        if not blocks:
            return 0.0
        top = max(0.0, min(b[0] for b in blocks))
        bottom = min(page_h, max(b[1] for b in blocks))
        usable_height = max(120.0, page_h - max(36.0, top) - 48.0)
        ratio = (bottom - top) / usable_height
        return round(max(0.0, min(1.0, ratio)), 2)
    except Exception:
        return None


class ResumeRenderer:
    def __init__(
        self,
        *,
        materials_root: Path,
        template_path: Path,
        browser: Path,
        pdfinfo: Path,
        pdftoppm: Path,
        regular_font: Path,
        bold_font: Path,
    ):
        self.root = materials_root
        self.template = template_path
        self.browser = browser
        self.pdfinfo = pdfinfo
        self.pdftoppm = pdftoppm
        self.regular = regular_font
        self.bold = bold_font

    def _compile_html(self, content: dict[str, Any], layout: dict[str, Any]) -> tuple[str, bool]:
        theme_id = resolve_theme_id(layout.get("theme_id"))
        if theme_id != DEFAULT_RESUME_THEME_ID:
            spec = get_theme_spec(theme_id)
            template_path = self.template.with_name(spec["template_filename"])
            template = template_path.read_text(encoding="utf-8")
            if template.count("{{RESUME_BODY}}") != 1 or template.count("{{LAYOUT_CSS}}") != 1:
                raise MaterialRenderError("TEMPLATE_PLACEHOLDER_INVALID")
            if re.search(r"(?:\b(?:src|href)\s*=|@import\b|\burl\s*\(|<\s*(?:script|iframe|object|embed)\b)", template, re.I):
                raise MaterialRenderError("TEMPLATE_RESOURCE_BLOCKED")
            css = theme_layout_css_vars(layout, theme_id)
            return template.replace("{{LAYOUT_CSS}}", css).replace("{{RESUME_BODY}}", build_resume_markup(content, theme_id=theme_id)), False
        template_path = (
            self.template.with_name("resume_visual_master_v2.html")
            if content.get("visual_template") == "visual-master-v2"
            else self.template
        )
        template = template_path.read_text(encoding="utf-8")
        if template.count("{{RESUME_BODY}}") != 1 or template.count("{{LAYOUT_CSS}}") != 1:
            raise MaterialRenderError("TEMPLATE_PLACEHOLDER_INVALID")
        if re.search(r"(?:\b(?:src|href)\s*=|@import\b|\burl\s*\(|<\s*(?:script|iframe|object|embed)\b)", template, re.I):
            raise MaterialRenderError("TEMPLATE_RESOURCE_BLOCKED")
        if content.get("visual_template") == "visual-master-v2":
            css = layout_css_vars(layout)
        else:
            css = (
                f":root{{--body-size:{float(layout['font_size_px']):.1f}px;"
                f"--body-leading:{float(layout['line_height']):.2f};"
                f"--page-margin:{int(layout['page_margin_mm'])}mm}}"
            )
        return template.replace("{{LAYOUT_CSS}}", css).replace("{{RESUME_BODY}}", build_resume_markup(content)), False

    def _inspect_pdf(
        self,
        pdf_path: Path,
        source_mode: bool,
        content: dict[str, Any],
    ) -> tuple[int, float, float, float | None]:
        pages, width, height = _read_pdf_pages_and_size(pdf_path, self.pdfinfo)
        if abs(width - 595.28) > 2 or abs(height - 841.89) > 2:
            raise MaterialRenderError("PDF_NOT_A4")
        if pages > 2 and not source_mode and content.get("template_flow") != "general-v1":
            raise MaterialRenderError(f"PAGE_LIMIT_EXCEEDED:{pages}")
        return pages, width, height, _last_page_fill_ratio(pdf_path)

    def measure_session(self, request_id: str) -> "_MeasureSession":
        """Create a reusable single-browser Chromium session for multiple page-fit measurement probes."""
        return _MeasureSession(self, request_id)

    def measure_pdf(self, request_id: str, content: dict[str, Any], layout: dict[str, Any]) -> tuple[int, float | None]:
        """Measure A4 page count and tail fill ratio cleanly without generating PNG artifacts."""
        output, source_mode = self._compile_html(content, layout)
        resolve_render_browser(self.browser)
        self.root.mkdir(parents=True, exist_ok=True)
        request_root = guarded_child(self.root, request_id)
        request_root.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=str(request_root), prefix="_probe_") as tmpdir:
            probe_dir = Path(tmpdir)
            html_path = probe_dir / "resume.html"
            pdf_path = probe_dir / "resume.pdf"
            with html_path.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(output)
            asyncio.run(_render_allowed_html(html_path, pdf_path, self.browser, self.regular, self.bold))
            pages, _, _, fill_ratio = self._inspect_pdf(pdf_path, source_mode, content)
            return pages, fill_ratio

    def render(self, request_id: str, resume_id: str, content: dict[str, Any], layout: dict[str, Any]) -> dict[str, Any]:
        output, source_mode = self._compile_html(content, layout)
        resolve_render_browser(self.browser)
        self.root.mkdir(parents=True, exist_ok=True)
        request_root = guarded_child(self.root, request_id)
        request_root.mkdir(exist_ok=True)
        target = guarded_child(request_root, resume_id)
        target.mkdir(exist_ok=False)
        html_path = target / "resume.html"
        pdf_path = target / "resume.pdf"
        with html_path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(output)
        asyncio.run(_render_allowed_html(html_path, pdf_path, self.browser, self.regular, self.bold))
        pages, width, height, fill_ratio = self._inspect_pdf(pdf_path, source_mode, content)
        _render_pdf_to_pngs(pdf_path, target, pages, self.pdftoppm)
        images = []
        for index in range(1, pages + 1):
            path = target / f"page-{index}.png"
            if not path.is_file() or path.stat().st_size == 0:
                raise MaterialRenderError("PNG_RENDER_FAILED")
            images.append({"page": index, "path": str(path), "bytes": path.stat().st_size, "sha256": _sha(path)})
        if len(images) != pages:
            raise MaterialRenderError("PNG_PAGE_COUNT_MISMATCH")
        pdf_meta = {
            "path": str(pdf_path),
            "bytes": pdf_path.stat().st_size,
            "sha256": _sha(pdf_path),
            "page_count": pages,
            "a4_points": [width, height],
        }
        if fill_ratio is not None:
            pdf_meta["last_page_fill_ratio"] = fill_ratio
        return {
            "html": {"path": str(html_path), "bytes": html_path.stat().st_size, "sha256": _sha(html_path)},
            "pdf": pdf_meta,
            "pages": images,
        }

    def verify_page(self, path: Path, expected_sha: str) -> Path:
        resolved = guarded_child(self.root, path)
        if not resolved.is_file() or resolved.suffix.lower() != ".png" or _sha(resolved) != expected_sha:
            raise MaterialRenderError("ARTIFACT_INTEGRITY_FAILED")
        return resolved

    def verify_artifact(
        self,
        artifact: dict[str, Any],
        request_id: str | None = None,
        resume_id: str | None = None,
    ) -> None:
        html_record = artifact.get("html", {})
        pdf_record = artifact.get("pdf", {})
        pages = artifact.get("pages", [])
        html_path = guarded_child(self.root, html_record.get("path", ""))
        pdf_path = guarded_child(self.root, pdf_record.get("path", ""))
        expected = None
        if request_id is not None and resume_id is not None:
            expected = guarded_child(guarded_child(self.root, request_id), resume_id)
            if html_path != expected / "resume.html" or pdf_path != expected / "resume.pdf":
                raise MaterialRenderError("ARTIFACT_INTEGRITY_FAILED")
        if (
            html_path.suffix.lower() != ".html"
            or pdf_path.suffix.lower() != ".pdf"
            or not html_path.is_file()
            or not pdf_path.is_file()
            or html_path.stat().st_size <= 0
            or pdf_path.stat().st_size <= 0
            or html_path.stat().st_size != html_record.get("bytes")
            or pdf_path.stat().st_size != pdf_record.get("bytes")
            or _sha(html_path) != html_record.get("sha256")
            or _sha(pdf_path) != pdf_record.get("sha256")
        ):
            raise MaterialRenderError("ARTIFACT_INTEGRITY_FAILED")
        try:
            page_count, width, height = _read_pdf_pages_and_size(pdf_path, self.pdfinfo)
        except MaterialRenderError as exc:
            raise MaterialRenderError("ARTIFACT_INTEGRITY_FAILED") from exc
        if (
            page_count != int(pdf_record.get("page_count", 0))
            or len(pages) != page_count
        ):
            raise MaterialRenderError("ARTIFACT_INTEGRITY_FAILED")
        if abs(width - 595.28) > 2 or abs(height - 841.89) > 2:
            raise MaterialRenderError("ARTIFACT_INTEGRITY_FAILED")
        if not isinstance(pages, list) or not pages:
            raise MaterialRenderError("ARTIFACT_INTEGRITY_FAILED")
        for index, record in enumerate(pages, 1):
            path = guarded_child(self.root, record["path"])
            if (
                int(record.get("page", 0)) != index
                or (expected is not None and path != expected / f"page-{index}.png")
                or not path.is_file()
                or path.stat().st_size <= 0
                or path.stat().st_size != record.get("bytes")
            ):
                raise MaterialRenderError("ARTIFACT_INTEGRITY_FAILED")
            self.verify_page(path, str(record["sha256"]))


class _MeasureSession:
    """Reuses a single headless Chromium browser/context across all page-fit probes."""

    def __init__(self, renderer: ResumeRenderer, request_id: str):
        self._renderer = renderer
        self._request_id = request_id
        self._request_root: Path | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pw_cm: Any = None
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None

    def __enter__(self) -> "_MeasureSession":
        browser_executable = resolve_render_browser(self._renderer.browser)
        self._renderer.root.mkdir(parents=True, exist_ok=True)
        request_root = guarded_child(self._renderer.root, self._request_id)
        request_root.mkdir(exist_ok=True)
        self._request_root = request_root
        loop = asyncio.new_event_loop()
        self._loop = loop
        try:
            async def _open() -> tuple[Any, Any, Any, Any]:
                pw_cm = async_playwright()
                pw = await pw_cm.__aenter__()
                launched = await pw.chromium.launch(executable_path=str(browser_executable), headless=True)
                context = await launched.new_context(service_workers="block")
                return pw_cm, pw, launched, context

            self._pw_cm, self._playwright, self._browser, self._context = loop.run_until_complete(_open())
        except Exception:
            self.__exit__(None, None, None)
            raise
        return self

    def measure(self, content: dict[str, Any], layout: dict[str, Any]) -> tuple[int, float | None]:
        if self._loop is None or self._context is None or self._request_root is None:
            raise MaterialRenderError("MEASURE_SESSION_NOT_OPEN")
        output, source_mode = self._renderer._compile_html(content, layout)
        with tempfile.TemporaryDirectory(dir=str(self._request_root), prefix="_probe_") as tmpdir:
            probe_dir = Path(tmpdir)
            html_path = probe_dir / "resume.html"
            pdf_path = probe_dir / "resume.pdf"
            with html_path.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(output)
            self._loop.run_until_complete(
                _render_html_on_context(
                    self._context,
                    html_path,
                    pdf_path,
                    self._renderer.regular,
                    self._renderer.bold,
                )
            )
            pages, _, _, fill_ratio = self._renderer._inspect_pdf(pdf_path, source_mode, content)
            return pages, fill_ratio

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            async def _close() -> None:
                if self._context is not None:
                    try:
                        await self._context.close()
                    except Exception:
                        pass
                if self._browser is not None:
                    try:
                        await self._browser.close()
                    except Exception:
                        pass
                if self._pw_cm is not None:
                    try:
                        await self._pw_cm.__aexit__(None, None, None)
                    except Exception:
                        pass

            try:
                loop.run_until_complete(_close())
            finally:
                loop.close()
        self._context = None
        self._browser = None
        self._playwright = None
        self._pw_cm = None
        self._loop = None
