"""The local visual-master-v2 display contract; never a selection policy."""
from __future__ import annotations

import hashlib
import html
from pathlib import Path
import re
from typing import Any
import unicodedata

from backend.materials.themes import DEFAULT_RESUME_THEME_ID, get_theme_spec, resolve_theme_id
from backend.profiles.limits import DEFAULT_WORK_SECTION_TITLE, MAX_HEADER_EXTRA_FIELDS
from backend.profiles.schemas import DEFAULT_SECTION_ORDER

VERSION = "visual-master-v2"
FACES = {
    "MicrosoftYaHei": ("vm-yahei", "Microsoft YaHei", "400", "normal"),
    "MicrosoftYaHei-Bold": ("vm-yahei-bold", "Microsoft YaHei Bold", "700", "normal"),
    "ArialMT": ("vm-arial", "Arial", "400", "normal"),
    "Arial-Black": ("vm-black", "Arial Black", "400", "normal"),
    "Arial-BoldItalicMT": ("vm-bold-italic", "Arial Bold Italic", "700", "italic"),
    "Arial-ItalicMT": ("vm-italic", "Arial Italic", "400", "italic"),
}
COLORS = {"#222222", "#000000", "#555555", "#888888", "#1f4e79"}


def _pdf_color_hex(color) -> str:
    if color is None:
        return "#000000"
    if isinstance(color, (int, float)):
        v = max(0, min(255, round(float(color) * 255)))
        return f"#{v:02x}{v:02x}{v:02x}"
    if isinstance(color, (tuple, list)) and all(isinstance(c, (int, float)) for c in color):
        if len(color) == 1:
            v = max(0, min(255, round(float(color[0]) * 255)))
            return f"#{v:02x}{v:02x}{v:02x}"
        if len(color) == 3:
            r, g, b = (max(0, min(255, round(float(c) * 255))) for c in color)
            return f"#{r:02x}{g:02x}{b:02x}"
        if len(color) == 4:
            c, m, y, k = (max(0.0, min(1.0, float(v))) for v in color)
            r = max(0, min(255, round(255 * (1.0 - c) * (1.0 - k))))
            g = max(0, min(255, round(255 * (1.0 - m) * (1.0 - k))))
            b = max(0, min(255, round(255 * (1.0 - y) * (1.0 - k))))
            return f"#{r:02x}{g:02x}{b:02x}"
    return "#000000"


def pdf_style_source(path):
    """Read only embedded text formatting; never infer emphasis from vocabulary."""
    from pdfminer.converter import PDFPageAggregator
    from pdfminer.layout import LAParams, LTChar, LTTextLine
    from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
    from pdfminer.pdfpage import PDFPage

    class _BaseFontResourceManager(PDFResourceManager):
        def get_font(self, objid, spec):
            font = super().get_font(objid, spec)
            if getattr(font, "fontname", None) in (None, "", "unknown"):
                basefont = getattr(font, "basefont", None)
                if basefont and basefont != "unknown":
                    font.fontname = basefont
            return font

    def collect_lines(element, out):
        if isinstance(element, LTTextLine):
            out.append(element)
            return
        if hasattr(element, "__iter__"):
            for child in element:
                collect_lines(child, out)

    source = []
    with Path(path).open("rb") as stream:
        resource_manager = _BaseFontResourceManager(caching=True)
        device = PDFPageAggregator(resource_manager, laparams=LAParams())
        interpreter = PDFPageInterpreter(resource_manager, device)
        for pdf_page in PDFPage.get_pages(stream, caching=True):
            interpreter.process_page(pdf_page)
            page = device.get_result()
            rows = []
            collect_lines(page, rows)
            rows.sort(key=lambda line: (-round(float(line.y1), 1), float(line.x0)))
            for line in rows:
                chars = sorted((c for c in line if isinstance(c, LTChar)), key=lambda c: float(c.x0))
                for char in chars:
                    font = re.sub(r"^[A-Z]{6}\+", "", char.fontname or "")
                    gs = getattr(char, "graphicstate", None)
                    color = _pdf_color_hex(getattr(gs, "ncolor", None))
                    style = (font, color) if font in FACES and color in COLORS else None
                    for normalized in unicodedata.normalize("NFKC", char.get_text()):
                        if not normalized.isspace():
                            source.append((normalized, style))
    return source


def bind_pdf_styles(facts, source):
    """Bind a unique exact normalized source occurrence to unchanged fact text.

    Normalization only bridges PDF wrap whitespace and compatibility glyphs.
    Ambiguous, absent or unsupported formatting produces no emphasis.
    """
    haystack = "".join(char for char, _ in source)
    items = [
        item
        for section in ("basic_info", "summary", "education", "certificates", "skills")
        for item in facts.get(section, [])
    ]
    items += [
        item
        for section in ("projects", "work_experiences")
        for parent in facts.get(section, [])
        for item in parent["content"]
    ]
    result = {}
    for item in items:
        text = item["text"]
        needle = "".join(unicodedata.normalize("NFKC", text).split())
        left = haystack.find(needle) if needle else -1
        if left < 0 or haystack.find(needle, left + 1) >= 0:
            continue
        source_styles = [style for _, style in source[left : left + len(needle)]]
        if any(style is None for style in source_styles):
            continue
        offset = 0
        runs = []
        for index, char in enumerate(text):
            normalized = "".join(unicodedata.normalize("NFKC", char).split())
            style = source_styles[min(offset, len(source_styles) - 1)]
            if normalized:
                if any(value != style for value in source_styles[offset : offset + len(normalized)]):
                    break
                offset += len(normalized)
            font, color = style
            if runs and (runs[-1]["font"], runs[-1]["color"]) == style:
                runs[-1]["end"] = index + 1
            else:
                runs.append({"start": index, "end": index + 1, "font": font, "color": color})
        else:
            result[item["id"]] = {"text_sha256": hashlib.sha256(text.encode()).hexdigest(), "runs": runs}
    return result


def escaped(value):
    return html.escape(str(value), quote=True)


def styled_text(text, bound=None, start=0, end=None, *, strip_color: bool = False):
    end = len(text) if end is None else end
    if not bound or bound.get("text_sha256") != hashlib.sha256(text.encode()).hexdigest():
        return escaped(text[start:end])
    runs = bound.get("runs", [])
    try:
        invalid = any(
            run["start"] != (runs[index - 1]["end"] if index else 0)
            or run["end"] <= run["start"]
            or run["end"] > len(text)
            or run["font"] not in FACES
            or run["color"] not in COLORS
            for index, run in enumerate(runs)
        )
        if invalid or not runs or runs[-1]["end"] != len(text):
            return escaped(text[start:end])
    except (KeyError, TypeError):
        return escaped(text[start:end])
    output = ""
    for run in runs:
        left, right = max(start, run["start"]), min(end, run["end"])
        if left >= right:
            continue
        alias, _, weight, style = FACES[run["font"]]
        if strip_color:
            if weight != "400" or style != "normal":
                output += f'<span style="font-weight:{weight};font-style:{style}">{escaped(text[left:right])}</span>'
            else:
                output += escaped(text[left:right])
        else:
            output += (
                f'<span style="font-family:{alias};font-weight:{weight};'
                f'font-style:{style};color:{run["color"]}">{escaped(text[left:right])}</span>'
            )
    return output


def contacts(facts):
    values = {}
    generic = {"信息", "基本信息", "个人信息"}
    aliases = {
        "姓名": "name",
        "名字": "name",
        "name": "name",
        "手机": "phone",
        "电话": "phone",
        "联系电话": "phone",
        "邮箱": "email",
        "电子邮箱": "email",
        "email": "email",
        "微信": "wechat",
        "微信号": "wechat",
    }
    contact_pattern = (
        r"(手机|电话|联系电话|邮箱|电子邮箱|email|微信|微信号)\s*:\s*(.*?)"
        r"(?=\s*(?:[|｜]\s*)?(?:手机|电话|联系电话|邮箱|电子邮箱|email|微信|微信号)\s*:|$)"
    )
    for index, item in enumerate(facts):
        label = unicodedata.normalize("NFKC", item["label"]).strip().lower()
        value = unicodedata.normalize("NFKC", item["text"]).strip()
        key = aliases.get(label)
        if key and not re.search(r"(?:手机|邮箱|微信)\s*:", value):
            values.setdefault(key, (value, item))
            continue
        for match in re.finditer(contact_pattern, value, re.I):
            values.setdefault(aliases[match[1].lower()], (match[2].strip().strip("|｜ "), item))
        if index == 0 and label in generic and re.fullmatch(r"[^:@|\n\r]{1,40}", value):
            values.setdefault("name", (item["text"].strip(), item))
    return values


def education_text(text):
    lines = [line.strip() for line in text.replace("\r\n", "\n").split("\n") if line.strip()]
    if len(lines) == 1:
        return re.sub(r"\s*[|｜]\s*", " | ", lines[0])
    head = re.split(r"[ \t]{3,}", lines[0], maxsplit=1)
    parts = [head[0], *lines[1:]]
    if len(head) > 1:
        parts.append(head[1])
    return " | ".join(parts)


def certificate_parts(text):
    prefix = re.match(r"\s*(?:证书|技能证书|资格证书)\s*[:：]\s*", text)
    start = prefix.end() if prefix else 0
    level = 0
    left = start
    parts = []
    for index in range(start, len(text)):
        char = text[index]
        if char in "(（[【":
            level += 1
        elif char in ")）]】":
            level = max(0, level - 1)
        elif not level and char in ",，、;；|｜\n":
            if text[left:index].strip():
                parts.append((left, index))
            left = index + 1
    if text[left:].strip():
        parts.append((left, len(text)))
    return parts


def markup(content, *, strip_inline_color: bool = False):
    styles = content.get("presentation", {})
    soft = set(content.get("display_soft_wrap_ids", []))

    def text(item, start=0):
        raw = item["text"]
        if item["id"] in styles:
            return styled_text(raw, styles[item["id"]], start, strip_color=strip_inline_color)
        raw = raw[start:]
        if item["id"] in soft:
            raw = re.sub(r"(?<=[\u2e80-\u2fff\u3400-\u9fff])[^\S\n]*\n(?![^\S\n]*\n)[^\S\n]*(?=\S)", "", raw)
            raw = re.sub(r"(?<=[^\s。！？.!?])[^\S\n]*\n(?![^\S\n]*\n)[^\S\n]*(?=[\u2e80-\u2fff\u3400-\u9fff])", "", raw)
        return escaped(raw.strip())

    def attr(item):
        return f'data-fact-id="{escaped(item["id"])}" data-source-text="{escaped(item["text"])}"'

    def section(title, body):
        return f"<section><h2>{title}</h2>{body}</section>" if body else ""

    def items(values):
        return "<ul>" + "".join(f"<li {attr(item)}>{text(item)}</li>" for item in values) + "</ul>" if values else ""

    def tech_stack(item):
        if isinstance(item, str):
            cleaned = re.sub(r"^\s*(?:[-*+]\s*)?(?:技术栈|技术环境)\s*[:：]\s*", "", item).strip()
            return f'<p class="tech-stack">技术栈：{escaped(cleaned)}</p>' if cleaned else ""
        raw = item["text"]
        prefix = re.match(r"^\s*技术栈\s*[:：]\s*", raw)
        start = prefix.end() if prefix else 0
        if not raw[start:].strip():
            return ""
        return f'<p class="tech-stack" {attr(item)}>技术栈：{text(item, start)}</p>'

    contact = contacts(content["basic_info"])
    name = contact.get("name")
    identity = f"<h1>{escaped(name[0])}</h1>" if name else ""
    first = "".join(
        f"<span>{label}：{escaped(contact[key][0])}</span>"
        for key, label in (("phone", "手机"), ("email", "邮箱"))
        if key in contact
    )
    identity += f'<div class="contact-primary">{first}</div>'
    if "wechat" in contact:
        identity += '<div class="contact-wechat">微信：' + escaped(contact["wechat"][0]) + "</div>"
    used_contact_ids = {entry[1]["id"] for entry in contact.values()}
    generic_labels = {"信息", "基本信息", "个人信息"}
    extra_header = [
        item
        for item in content["basic_info"]
        if item.get("show_in_header") and item.get("id") not in used_contact_ids and str(item.get("text", "")).strip()
    ][:MAX_HEADER_EXTRA_FIELDS]
    if extra_header:
        extra_spans = []
        for item in extra_header:
            label_text = str(item.get("label", "")).strip()
            val_text = str(item.get("text", "")).strip()
            prefix = "" if label_text in generic_labels or not label_text else f"{escaped(label_text)}："
            extra_spans.append(f"<span {attr(item)}>{prefix}{escaped(val_text)}</span>")
        identity += f'<div class="contact-extra">{"".join(extra_spans)}</div>'
    photo = ""
    if content.get("photo"):
        from backend.profiles.schemas import ResumePhoto

        value = ResumePhoto.model_validate(content["photo"])
        photo = (
            f'<div class="portrait-frame"><img class="portrait" '
            f'src="data:{value.media_type};base64,{value.data_base64}" '
            f'width="{value.width}" height="{value.height}" alt="证件照"></div>'
        )
    header = f'<header>{photo}<div class="identity">{identity}</div></header>'

    def experience(parent, work=False):
        title = parent["company" if work else "name"]
        role = parent.get("position" if work else "role")
        role_part = f'<span class="experience-role">{escaped(role)}</span>' if role and str(role).strip() else ""
        time_part = f'<strong class="date">{escaped(parent["time"])}</strong>' if parent.get("time") else ""
        body = f'<div class="experience-head"><h3>{escaped(title)}</h3>{role_part}{time_part}</div>'
        if parent.get("project_title"):
            body += '<h3 class="work-project">' + escaped(parent["project_title"]) + "</h3>"
        stack = set(content.get("project_tech_stack_ids", {}).get(parent["id"], []))
        if parent.get("tech_stack"):
            body += tech_stack(parent["tech_stack"])
        for item in parent["content"]:
            if item["id"] in stack:
                body += tech_stack(item)
        values = [item for item in parent["content"] if item["id"] not in stack]
        # Only explicitly reviewed work content titles interrupt the continuous
        # body. Empty/unselected groups and historical/structural labels stay hidden.
        work_groups = {
            group["id"]: group
            for group in parent.get("groups", [])
            if work and group.get("title_kind") == "content"
        }
        pending = []
        shown = set()
        for item in values:
            group_id = item.get("group_id")
            if group_id in work_groups and group_id not in shown:
                body += items(pending)
                pending = []
                group = work_groups[group_id]
                group_time = str(group.get("time") or "").strip()
                if group_time:
                    body += (
                        f'<div class="experience-head work-project-head">'
                        f'<h3 class="work-project">{escaped(group["title"])}</h3>'
                        f'<strong class="date">{escaped(group_time)}</strong></div>'
                    )
                else:
                    body += '<h3 class="work-project">' + escaped(group["title"]) + "</h3>"
                if group.get("tech_stack"):
                    body += tech_stack(group["tech_stack"])
                shown.add(group_id)
            pending.append(item)
        body += items(pending)
        return "<article>" + body + "</article>"

    def education_markup(item):
        raw = item["text"]
        display = education_text(raw)
        if display == raw:
            return styled_text(raw, styles.get(item["id"]), strip_color=strip_inline_color)
        # Apply original slices after the existing one-line composition; inserted
        # separators have no claimed source formatting.
        parts = display.split(" | ")
        used = []
        output = []
        for part in parts:
            start = raw.find(part)
            if start < 0 or (start, start + len(part)) in used:
                return escaped(display)
            used.append((start, start + len(part)))
            output.append(styled_text(raw, styles.get(item["id"]), start, start + len(part), strip_color=strip_inline_color))
        return " | ".join(output)

    education = "".join(f'<p class="education" {attr(item)}>{education_markup(item)}</p>' for item in content["education"])
    certificates = ""
    for item in content["certificates"]:
        for start, end in certificate_parts(item["text"]):
            cert_html = styled_text(item["text"], styles.get(item["id"]), start, end, strip_color=strip_inline_color).strip()
            certificates += f'<span class="certificate" {attr(item)}>{cert_html}</span>'
    work_heading = str(content.get("work_section_title") or DEFAULT_WORK_SECTION_TITLE)
    works_html = "".join(experience(parent, True) for parent in content["work_experiences"])
    projects_html = "".join(experience(parent) for parent in content["projects"])
    sections = {
        "summary": section("个人总结", items(content.get("summary", []))),
        "skills": section("专业技能", items(content["skills"])),
        "work_experiences": section(escaped(work_heading), works_html),
        "projects": section("项目经历", projects_html),
        "education": section("教育经历", education),
        "certificates": section("技能证书", certificates),
    }
    order = content.get("section_order") or DEFAULT_SECTION_ORDER
    return header + "".join(sections[key] for key in order if key in sections)


def render_master_preview_html(
    facts: dict,
    *,
    theme_id: str | None = None,
    layout: dict[str, Any] | None = None,
) -> str:
    """Render an offline full-master HTML preview using the selected theme template."""
    resolved = resolve_theme_id(theme_id)
    templates_root = Path(__file__).resolve().parents[2] / "templates"
    if resolved == DEFAULT_RESUME_THEME_ID:
        template_path = templates_root / "resume_visual_master_v2.html"
    else:
        spec = get_theme_spec(resolved)
        template_path = templates_root / spec["template_filename"]
    template = template_path.read_text(encoding="utf-8")
    if template.count("{{RESUME_BODY}}") != 1 or template.count("{{LAYOUT_CSS}}") != 1:
        raise ValueError("TEMPLATE_PLACEHOLDER_INVALID")
    if re.search(r"(?:\b(?:src|href)\s*=|@import\b|\burl\s*\(|<\s*(?:script|iframe|object|embed)\b)", template, re.I):
        raise ValueError("TEMPLATE_RESOURCE_BLOCKED")
    soft_ids = [
        item["id"]
        for section in ("basic_info", "summary", "education", "certificates", "skills")
        for item in facts.get(section, [])
        if item.get("source", {}).get("kind") == "pdf"
    ] + [
        item["id"]
        for section in ("projects", "work_experiences")
        for parent in facts.get(section, [])
        for item in parent.get("content", [])
        if item.get("source", {}).get("kind") == "pdf"
    ]
    legacy_project_stack_ids = {
        project["id"]: [
            item["id"]
            for item in project.get("content", [])
            if re.match(r"^\s*(?:[-*+]\s*)?(?:技术栈|技术环境)\s*[:：]", str(item.get("text", "")))
        ]
        for project in facts.get("projects", [])
        if not project.get("tech_stack")
    }
    content = {
        "basic_info": facts.get("basic_info", []),
        "summary": facts.get("summary", []),
        "skills": facts.get("skills", []),
        "work_experiences": facts.get("work_experiences", []),
        "projects": facts.get("projects", []),
        "education": facts.get("education", []),
        "certificates": facts.get("certificates", []),
        "work_section_title": facts.get("work_section_title") or DEFAULT_WORK_SECTION_TITLE,
        "display_soft_wrap_ids": soft_ids,
        "project_tech_stack_ids": legacy_project_stack_ids,
    }
    if facts.get("presentation"):
        content["presentation"] = facts["presentation"]
    if facts.get("photo"):
        content["photo"] = facts["photo"]
    if facts.get("section_order"):
        content["section_order"] = list(facts["section_order"])
    if resolved == DEFAULT_RESUME_THEME_ID:
        if layout is None:
            css = ":root{--body-size:12.6px;--body-leading:1.42;--page-margin:14mm}"
        else:
            from backend.materials.renderer import layout_css_vars

            css = layout_css_vars(layout)
        body_html = markup(content)
    else:
        from backend.materials.renderer import theme_layout_css_vars

        css = theme_layout_css_vars(
            layout or {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11},
            resolved,
        )
        body_html = markup(content, strip_inline_color=True)
    return template.replace("{{LAYOUT_CSS}}", css).replace("{{RESUME_BODY}}", body_html)
