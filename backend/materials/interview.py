from __future__ import annotations

import json
import hashlib
import re
import sqlite3
from contextlib import contextmanager
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from backend.materials.interview_records import aggregated_exposed_gaps, interview_counts_for_jobs
from backend.materials.repository import MaterialIntegrityError, job_material_eligible
from backend.runtime_paths import UnsafeRuntimePath, guarded_child
from backend.preparation.schemas import CLEANING_VERSION, PARSER_VERSION, PAYLOAD_SCHEMA_VERSION, REDACTION_VERSION, SharedPayload
from backend.profiles.schemas import CandidateFacts, canonical_json, payload_hash
from backend.reviews.input_builder import sha256_text
from backend.sending.repository import ALLOWED_IMAGE_FALLBACK_CODES


FACTS_MASTER_RESUME_ID = "__facts_master__"
INTERVIEW_ROUNDS = ("round1", "round2", "hr")
ROUND_LABELS: dict[str, str] = {
    "round1": "业务/技术一面",
    "round2": "技术二面/主管面",
    "hr": "HR 面/综合面",
}
MODE_RULES: dict[str, str] = {
    "simulation": "连续提问，过程不代答、不提示、不逐题讲解，面试结束后再统一复盘评价",
    "training": "每题先给候选人独立回答机会；若卡壳或遗漏关键证据，可适当提示或追问引导，但严格区分独立答出与提示后答出",
}
FOLLOWUP_RULES: dict[str, str] = {
    "standard": "聚焦核心岗位职责与关键事实，每题适度追问 1～2 层确认真实度即可",
    "intensive": "高压深挖个人实际动作、技术或业务取舍、边界异常、量化依据与结果复盘，持续追问至见底",
}
ROUND_GUIDANCE: dict[str, str] = {
    "round1": (
        "角色：一线业务骨干或技术面试官。\n"
        "考察重心：岗位核心硬技能匹配度、实际动手深度、关键项目/业务落地的具体过程、问题定位与排查思路，以及日常协作与执行细节。\n"
        "提问原则：围绕 JD 高频硬性要求与简历中最相关的核心项目切入，少问宏观概念，多问“当时怎么做的、为什么这么选、遇到什么坑、怎么验证结果”。"
    ),
    "round2": (
        "角色：技术主管、架构负责人或用人业务主管。\n"
        "考察重心：复杂问题拆解与方案权衡能力、跨团队推进与业务理解、架构/流程设计合理性、边界风险控制、线上稳定性与复盘沉淀，以及与团队当前痛点的契合度。\n"
        "提问原则：从项目全局目标、关键取舍、资源限制与复盘改进切入，追问如果重新做一次会如何优化，以及个人在关键节点上的判断依据。"
    ),
    "hr": (
        "角色：HRBP 或招聘负责人。\n"
        "考察重心：求职动机与离职原因自洽性、目标岗位匹配度、跨角色沟通与抗压协作方式、职业规划稳定性，以及过往经历时间线与职责边界的一致性。\n"
        "提问原则：温和但敏锐地核实动机、团队冲突处理、优缺点与成长反思，注意识别空泛套话与前后口径矛盾。"
    ),
}
DEBRIEF_ROUND_FOCUS: dict[str, str] = {
    "round1": "重点核查硬技能真实掌握深度、个人动手归属是否清晰，以及是否能用具体细节和量化数据支撑结果。",
    "round2": "重点核查方案取舍依据、复杂问题全局视角、业务/技术边界思考，以及主管视角下的可信赖度与成熟度。",
    "hr": "重点核查求职动机自洽性、沟通表达真诚度、经历时间线与职责口径一致性，以及是否暴露稳定性或协作风险。",
}


def _format_grouped_content(items: list[dict[str, Any]], groups: list[dict[str, Any]]) -> list[str]:
    lines: list[str] = []
    group_map = {str(g["id"]): g for g in groups if isinstance(g, dict) and g.get("id")}
    emitted_groups: set[str] = set()
    grouped_texts: dict[str, list[str]] = {}
    ungrouped: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        gid = str(item.get("group_id") or "")
        if gid and gid in group_map:
            grouped_texts.setdefault(gid, []).append(text)
        else:
            ungrouped.append(text)
    for text in ungrouped:
        lines.append(f"  - {text}")
    for group in groups:
        gid = str(group.get("id") or "")
        if not gid or gid in emitted_groups or gid not in grouped_texts:
            continue
        emitted_groups.add(gid)
        parts = [str(group.get("title") or "").strip()]
        if str(group.get("time") or "").strip():
            parts.append(str(group["time"]).strip())
        if str(group.get("tech_stack") or "").strip():
            parts.append(f"技术栈：{str(group['tech_stack']).strip()}")
        header = " | ".join(part for part in parts if part)
        if header:
            lines.append(f"  - **{header}**")
            for text in grouped_texts[gid]:
                lines.append(f"    - {text}")
        else:
            for text in grouped_texts[gid]:
                lines.append(f"  - {text}")
    return lines


def format_facts_markdown(facts: dict[str, Any]) -> str:
    """Format validated CandidateFacts into clean, denoised Markdown without IDs, sources, or photos."""
    sections: list[str] = []

    basic_lines: list[str] = []
    for item in facts.get("basic_info") or []:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        text = str(item.get("text") or "").strip()
        if label and text:
            basic_lines.append(f"- {label}：{text}")
        elif text:
            basic_lines.append(f"- {text}")
    if basic_lines:
        sections.append("### 基本信息\n" + "\n".join(basic_lines))

    summary_lines = [
        f"- {str(item.get('text') or '').strip()}"
        for item in (facts.get("summary") or [])
        if isinstance(item, dict) and str(item.get("text") or "").strip()
    ]
    if summary_lines:
        sections.append("### 个人简介\n" + "\n".join(summary_lines))

    work_title = str(facts.get("work_section_title") or "").strip() or "工作经历"
    work_lines: list[str] = []
    for work in facts.get("work_experiences") or []:
        if not isinstance(work, dict):
            continue
        header_parts = [
            str(work.get("company") or "").strip(),
            str(work.get("position") or "").strip(),
            str(work.get("time") or "").strip(),
        ]
        header = " | ".join(part for part in header_parts if part)
        content_lines = _format_grouped_content(work.get("content") or [], work.get("groups") or [])
        if header or content_lines:
            work_lines.append(f"- **{header or work_title}**")
            work_lines.extend(content_lines)
    if work_lines:
        sections.append(f"### {work_title}\n" + "\n".join(work_lines))

    project_lines: list[str] = []
    for project in facts.get("projects") or []:
        if not isinstance(project, dict):
            continue
        header_parts = [
            str(project.get("name") or "").strip(),
            str(project.get("role") or "").strip(),
            str(project.get("time") or "").strip(),
        ]
        header = " | ".join(part for part in header_parts if part)
        tech_stack = str(project.get("tech_stack") or "").strip()
        content_lines = _format_grouped_content(project.get("content") or [], project.get("groups") or [])
        if header or tech_stack or content_lines:
            project_lines.append(f"- **{header or '项目经历'}**")
            if tech_stack:
                project_lines.append(f"  - 技术栈：{tech_stack}")
            project_lines.extend(content_lines)
    if project_lines:
        sections.append("### 项目经历\n" + "\n".join(project_lines))

    for title, key in (
        ("专业技能", "skills"),
        ("教育背景", "education"),
        ("证书与荣誉", "certificates"),
    ):
        item_lines = [
            f"- {str(item.get('text') or '').strip()}"
            for item in (facts.get(key) or [])
            if isinstance(item, dict) and str(item.get("text") or "").strip()
        ]
        if item_lines:
            sections.append(f"### {title}\n" + "\n".join(item_lines))

    return "\n\n".join(sections) if sections else "- 暂无结构化事实条目"


@contextmanager
def _read_only(path: Path):
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, isolation_level=None)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        yield connection
    finally:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        connection.close()


def _sent_resume_ids(cx: sqlite3.Connection, job_id: int) -> set[str]:
    rows = cx.execute("""SELECT t.resume_version_id,t.snapshot_json,t.snapshot_sha256,t.id
        FROM send_tasks t WHERE t.job_id=? AND t.status='sent'""", (job_id,)).fetchall()
    sent: set[str] = set()
    for task in rows:
        raw = str(task["snapshot_json"])
        if sha256_text(raw) != task["snapshot_sha256"]:
            raise MaterialIntegrityError("SEND_SNAPSHOT_DRIFT")
        snapshot = json.loads(raw)
        if snapshot.get("job_id") != job_id or snapshot.get("resume_version_id") != task["resume_version_id"]:
            raise MaterialIntegrityError("SEND_SNAPSHOT_DRIFT")
        if not snapshot.get("send_images"):
            continue
        pages = snapshot.get("pages")
        steps = cx.execute(
            "SELECT kind,content_sha256,status,error_code FROM send_steps WHERE task_id=? ORDER BY ordinal",
            (task["id"],),
        ).fetchall()
        if not isinstance(pages, list) or not pages or len(steps) != len(pages) + 1:
            raise MaterialIntegrityError("SEND_IMAGE_EVIDENCE_DRIFT")
        if steps[-1]["kind"] != "text" or steps[-1]["status"] != "success":
            raise MaterialIntegrityError("SEND_IMAGE_EVIDENCE_DRIFT")
        image_steps = steps[:-1]
        if any(
            step["kind"] != "image" or step["content_sha256"] != page.get("sha256")
            for step, page in zip(image_steps, pages)
        ):
            raise MaterialIntegrityError("SEND_IMAGE_EVIDENCE_DRIFT")
        if all(step["status"] == "success" for step in image_steps):
            sent.add(str(task["resume_version_id"]))
            continue
        failed_image_steps = [step for step in image_steps if step["status"] == "failed"]
        if (
            failed_image_steps
            and all(step["status"] in {"success", "failed"} for step in image_steps)
            and all(str(step["error_code"] or "") in ALLOWED_IMAGE_FALLBACK_CODES for step in failed_image_steps)
        ):
            continue
        raise MaterialIntegrityError("SEND_IMAGE_EVIDENCE_DRIFT")
    return sent


def _manual_applied_resume_ids(cx: sqlite3.Connection, job_id: int) -> set[str]:
    rows = cx.execute(
        """SELECT DISTINCT resume_version_id
        FROM job_followup_status_versions
        WHERE job_id=? AND resume_version_id IS NOT NULL""",
        (job_id,),
    ).fetchall()
    return {str(row[0]) for row in rows if row[0]}


def _eligible_job(cx: sqlite3.Connection, job_id: int) -> sqlite3.Row:
    job = cx.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if job is None:
        raise KeyError("JOB_NOT_FOUND")
    if not job_material_eligible(cx, job):
        raise MaterialIntegrityError("JOB_NOT_ACTIVE")
    return job


def _resumes(cx: sqlite3.Connection, job_id: int) -> tuple[sqlite3.Row, list[sqlite3.Row], set[str]]:
    job = _eligible_job(cx, job_id)
    rows = cx.execute("""SELECT r.id,r.seq,r.created_at,r.request_id,r.content_json,r.content_sha256,
        r.artifact_json,r.artifact_sha256,m.job_id,m.status,m.resume_status,m.fact_version_id,
        m.detail_version_id,m.preparation_id,m.frozen_input_json,m.frozen_input_sha256,m.layout_json
        FROM resume_versions r JOIN material_requests m ON m.id=r.request_id
        WHERE m.job_id=? AND m.resume_status='success' AND m.status IN ('completed','partial')
        AND json_extract(r.artifact_json,'$.cleanup.status') IS NULL
        ORDER BY r.seq DESC""", (job_id,)).fetchall()
    return job, rows, _sent_resume_ids(cx, job_id)


def _latest_jd_hard_gaps(cx: sqlite3.Connection, job_id: int) -> list[str]:
    row = cx.execute(
        "SELECT jd_hard_gaps_json FROM review_items "
        "WHERE job_id=? AND status='success' "
        "ORDER BY finished_at DESC, id DESC LIMIT 1",
        (job_id,),
    ).fetchone()
    if row is None or not row[0]:
        return []
    try:
        parsed = json.loads(str(row[0]))
    except (ValueError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []
    gaps: list[str] = []
    seen: set[str] = set()
    for item in parsed:
        if not isinstance(item, str):
            continue
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            gaps.append(cleaned)
    return gaps


def resume_options(path: Path, job_id: int, *, job_note: str = "") -> dict[str, Any]:
    with _read_only(path) as cx:
        job, rows, sent = _resumes(cx, job_id)
        manual_applied = _manual_applied_resume_ids(cx, job_id)
        jd_hard_gaps = _latest_jd_hard_gaps(cx, job_id)
        fact_row = cx.execute("SELECT id FROM candidate_fact_versions ORDER BY seq DESC LIMIT 1").fetchone()
        facts_fallback_available = fact_row is not None
        options = []
        for row in rows:
            rid = str(row["id"])
            has_image = rid in sent
            has_manual = rid in manual_applied
            if has_image:
                send_note = "已附带简历页图发送"
            elif has_manual:
                send_note = "已记录手动投递使用"
            else:
                send_note = "未记录简历发送"
            options.append(
                {
                    "resume_version_id": rid,
                    "created_at": str(row["created_at"]),
                    "has_image_send_record": has_image,
                    "has_manual_apply_record": has_manual,
                    "is_submitted": has_image or has_manual,
                    "send_note": send_note,
                }
            )
        preferred = next(
            (item["resume_version_id"] for item in options if item["is_submitted"]),
            options[0]["resume_version_id"] if options else (FACTS_MASTER_RESUME_ID if facts_fallback_available else None),
        )
        note_clean = job_note.strip()
        past_exposed_gaps = aggregated_exposed_gaps(path, job_id)
        record_count = interview_counts_for_jobs(path, [job_id]).get(job_id, 0)
        return {
            "job_id": job_id,
            "resumes": options,
            "preferred_resume_version_id": preferred,
            "facts_fallback_available": facts_fallback_available,
            "facts_fallback_id": FACTS_MASTER_RESUME_ID,
            "job_availability": str(job["availability"]),
            "has_job_note": bool(note_clean),
            "job_note_preview": note_clean[:120],
            "jd_hard_gaps": jd_hard_gaps,
            "has_jd_hard_gaps": bool(jd_hard_gaps),
            "past_exposed_gaps": past_exposed_gaps,
            "has_past_exposed_gaps": bool(past_exposed_gaps),
            "interview_record_count": record_count,
        }


class _VisibleResumeText(HTMLParser):
    _ignored = {"head", "style", "script", "template", "noscript"}
    _blocks = {"body", "header", "section", "article", "h1", "h2", "h3", "h4", "p", "ul", "ol", "li", "div", "br"}
    _void = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
    _span_separator_classes = {"certificate", "experience-role"}
    _span_separator_parents = {"contact-primary", "contact-extra", "contact-details", "education-head"}

    def __init__(self, hidden_classes: set[str], emphasis_styles: frozenset[str] = frozenset()) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden: list[bool] = []
        self.element_stack: list[tuple[str, frozenset[str], str]] = []
        self.hidden_classes = hidden_classes
        self.emphasis_styles = emphasis_styles

    def _span_separator(self, classes: set[str]) -> str:
        if "certificate" in classes:
            return "\n"
        if classes & self._span_separator_classes:
            return " "
        if self.element_stack and (self.element_stack[-1][1] & self._span_separator_parents):
            return " "
        return ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        style = attributes.get("style") or ""
        classes = set((attributes.get("class") or "").split())
        own_hidden = (
            tag in self._ignored
            or "hidden" in attributes
            or attributes.get("aria-hidden", "").lower() == "true"
            or bool(classes & self.hidden_classes)
            or (style not in self.emphasis_styles and _hidden_visibility(style))
        )
        is_hidden = own_hidden or (self.hidden[-1] if self.hidden else False)
        sep = "\n" if tag in self._blocks else (self._span_separator(classes) if tag == "span" else "")
        self.hidden.append(is_hidden)
        self.element_stack.append((tag, frozenset(classes), sep))
        if sep and not is_hidden:
            self.parts.append(sep)
        if tag in self._void:
            self.hidden.pop()
            self.element_stack.pop()

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in self._void:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        sep = self.element_stack[-1][2] if self.element_stack else ""
        if sep and self.hidden and not self.hidden[-1]:
            self.parts.append(sep)
        if self.hidden:
            self.hidden.pop()
        if self.element_stack:
            self.element_stack.pop()

    def handle_data(self, data: str) -> None:
        if self.hidden and not self.hidden[-1]:
            self.parts.append(data)


_SAFE_CSS_VALUES = {
    "size": {"a4"},
    "margin": {
        "0", "var(--page-margin)", "3px 0 5px", "2px 0", "7px 0 3px", "0 0 6px",
        "calc(var(--page-margin) + 8mm) calc(var(--page-margin) + 12.72mm) calc(var(--page-margin) + 4mm)",
        "0 0 20px", "0 0 12px", "18px 0 0", "0 0 8px", "3px 0 6px", "4px 0 8px",
        "3px 0", "9px 0 0", "4px 0 6px", "7px 0", "2px 5px 0 0",
    },
    "padding": {"0", "0 0 10px", "3px 8px"},
    "padding-bottom": {"3px", "6px"},
    "padding-left": {"18px", "19px"},
    "margin-top": {"10px"},
    "margin-left": {"auto"},
    "background": {"#fff", "#eef3f8"},
    "color": {"#1f2937", "#173e63", "#4b5563", "#222", "#555", "#1f4e79", "#888"},
    "font-size": {"var(--body-size)", "15px", "13px", "34px", "18px", ".8em"},
    "line-height": {"var(--body-leading)", "1.2", "1.5", "1.32", "1.35", "1.4"},
    "font-weight": {"400", "700"},
    "font-style": {"italic"},
    "box-sizing": {"border-box"},
    "overflow-wrap": {"anywhere", "break-word"},
    "word-break": {"break-word", "normal"},
    "align-items": {"center", "baseline"},
    "justify-content": {"space-between"},
    "flex": {"none", "1"},
    "flex-wrap": {"wrap"},
    "min-width": {"0"},
    "width": {"98px"},
    "height": {"137px"},
    "max-width": {"100%"},
    "object-fit": {"contain"},
    "image-orientation": {"from-image"},
    "border": {"1px solid #e7edf5"},
    "gap": {"5px 22px", "40px", "6px 16px", "2px 12px"},
    "border-bottom": {"2px solid #1f4e79", "1px solid #2f6f9f", "1px solid #1f4e79"},
    "white-space": {"normal", "pre-line"},
    "break-inside": {"auto", "avoid-page", "avoid"},
    "break-after": {"avoid"},
    "break-before": {"avoid"},
    "orphans": {"2"},
    "widows": {"2"},
}


def _safe_layout_variable(name: str, value: str) -> bool:
    patterns = {"--body-size": (r"\d+(?:\.\d+)?px", 10, 20),
                "--body-leading": (r"\d+(?:\.\d+)?", 1, 2),
                "--page-margin": (r"\d+mm", 5, 30)}
    if name not in patterns:
        return False
    pattern, minimum, maximum = patterns[name]
    if not re.fullmatch(pattern, value):
        return False
    return minimum <= float(re.match(r"\d+(?:\.\d+)?", value).group()) <= maximum


def _hidden_visibility(declarations: str) -> bool:
    """Accept only visibility rules and safe values emitted by the controlled template."""
    hidden = False
    for declaration in declarations.split(";"):
        declaration = declaration.strip()
        if not declaration:
            continue
        name, separator, value = declaration.partition(":")
        if not separator or not re.fullmatch(r"--?[a-zA-Z][\w-]*|[a-zA-Z][\w-]*", name.strip()):
            raise MaterialIntegrityError("RESUME_HTML_VISIBILITY_UNSUPPORTED")
        name = name.strip().lower()
        value = value.strip().lower()
        if name in _SAFE_CSS_VALUES and value in _SAFE_CSS_VALUES[name]:
            continue
        if name.startswith("--") and _safe_layout_variable(name, value):
            continue
        if name not in {"display", "visibility"}:
            raise MaterialIntegrityError("RESUME_HTML_VISIBILITY_UNSUPPORTED")
        value = re.sub(r"\s*!important\s*$", "", value).strip()
        if name == "display":
            if value not in {"none", "block", "inline", "inline-block", "flex", "grid", "list-item", "table"}:
                raise MaterialIntegrityError("RESUME_HTML_VISIBILITY_UNSUPPORTED")
            hidden |= value == "none"
        elif value == "hidden":
            hidden = True
        else:
            raise MaterialIntegrityError("RESUME_HTML_VISIBILITY_UNSUPPORTED")
    return hidden


def _hidden_css_classes(html: str) -> set[str]:
    hidden: set[str] = set()
    for style in re.findall(r"<style\b[^>]*>(.*?)</style\s*>", html, flags=re.I | re.S):
        css = re.sub(r"/\*.*?\*/", "", style, flags=re.S)
        rules = list(re.finditer(r"([^{}]+)\{([^{}]*)\}", css))
        if re.sub(r"([^{}]+)\{([^{}]*)\}", "", css).strip():
            raise MaterialIntegrityError("RESUME_HTML_VISIBILITY_UNSUPPORTED")
        for rule in rules:
            selectors, declarations = rule.groups()
            selectors = selectors.strip()
            if selectors == "@page":
                if _hidden_visibility(declarations):
                    raise MaterialIntegrityError("RESUME_HTML_VISIBILITY_UNSUPPORTED")
                continue
            if selectors.startswith("@"):
                raise MaterialIntegrityError("RESUME_HTML_VISIBILITY_UNSUPPORTED")
            if not _hidden_visibility(declarations):
                continue
            for selector in selectors.split(","):
                selector = selector.strip()
                if not re.fullmatch(r"\.[a-zA-Z_][\w-]*", selector):
                    raise MaterialIntegrityError("RESUME_HTML_VISIBILITY_UNSUPPORTED")
                hidden.add(selector[1:])
    return hidden


# Pin the reviewed templates, including their local-only font faces and fixed CSS.
# A future template change must be reviewed before gaining this permission.
_VISUAL_MASTER_TEMPLATE_SHA256 = "5afc090efbf96e3fde18279b93667341f234b169339ddb3e94a17ebb6182bb25"
_THEME_TEMPLATE_SHA256: dict[str, str] = {
    "ink-compact": "f355c60431a21b0be9f9f36e9f2519b78b94f54a40363929f1b1c2e940835306",
    "modern-slate": "71f911b8d7a0006be268ff7926c671d539225f89026cf269d11638d9414e2fa2",
    "executive-pine": "69dbfd682b760f7fc775e87c7aea779606e3edc65d8f27205d2d44308506fa4e",
}


def _visual_master_emphasis(html: str, row: sqlite3.Row, template_root: Path, frozen: dict) -> frozenset[str] | None:
    from backend.materials.presentation import COLORS, FACES
    from backend.materials.renderer import build_resume_markup, layout_css_vars, theme_layout_css_vars
    from backend.materials.schemas import ReflowRequest
    from backend.materials.themes import DEFAULT_RESUME_THEME_ID, get_theme_spec, resolve_theme_id

    content = json.loads(str(row["content_json"]))
    layout = json.loads(str(row["layout_json"]))
    page_fit = json.loads(str(row["artifact_json"])).get("page_fit")
    if isinstance(page_fit, dict) and isinstance(page_fit.get("applied_layout"), dict) and page_fit["applied_layout"]:
        layout = page_fit["applied_layout"]
    theme_id = resolve_theme_id(layout.get("theme_id"))

    if theme_id != DEFAULT_RESUME_THEME_ID:
        trusted_root = Path(__file__).resolve().parents[2] / "templates"
        if template_root.resolve() != trusted_root:
            raise MaterialIntegrityError("RESUME_HTML_VISIBILITY_UNSUPPORTED")
        spec = get_theme_spec(theme_id)
        template = guarded_child(trusted_root, spec["template_filename"]).read_text(encoding="utf-8")
        if sha256_text(template) != _THEME_TEMPLATE_SHA256[theme_id]:
            raise MaterialIntegrityError("RESUME_HTML_VISIBILITY_UNSUPPORTED")
        settings = ReflowRequest.model_validate({
            "resume_version_id": row["id"],
            "expected_current_resume_id": row["id"],
            **{key: layout[key] for key in ("font_size_px", "line_height", "page_margin_mm")},
            "theme_id": theme_id,
        })
        validated_layout = {
            "font_size_px": settings.font_size_px,
            "line_height": settings.line_height,
            "page_margin_mm": settings.page_margin_mm,
            "theme_id": theme_id,
        }
        expected = template.replace(
            "{{LAYOUT_CSS}}", theme_layout_css_vars(validated_layout, theme_id)
        ).replace(
            "{{RESUME_BODY}}", build_resume_markup(content, theme_id=theme_id)
        )
        if html != expected:
            raise MaterialIntegrityError("RESUME_HTML_VISIBILITY_UNSUPPORTED")
        return frozenset(
            f"font-weight:{weight};font-style:{style}"
            for _, _, weight, style in FACES.values()
            if weight != "400" or style != "normal"
        )

    if frozen.get("visual_template") != "visual-master-v2" or content.get("visual_template") != "visual-master-v2":
        return None
    trusted_root = Path(__file__).resolve().parents[2] / "templates"
    if template_root.resolve() != trusted_root:
        raise MaterialIntegrityError("RESUME_HTML_VISIBILITY_UNSUPPORTED")
    template = guarded_child(trusted_root, "resume_visual_master_v2.html").read_text(encoding="utf-8")
    if sha256_text(template) != _VISUAL_MASTER_TEMPLATE_SHA256:
        raise MaterialIntegrityError("RESUME_HTML_VISIBILITY_UNSUPPORTED")
    settings = ReflowRequest.model_validate({"resume_version_id": row["id"], "expected_current_resume_id": row["id"],
        **{key: layout[key] for key in ("font_size_px", "line_height", "page_margin_mm")}})
    validated_layout = {
        "font_size_px": settings.font_size_px,
        "line_height": settings.line_height,
        "page_margin_mm": settings.page_margin_mm,
    }
    body_markup = build_resume_markup(content)
    css_v2 = layout_css_vars(validated_layout)
    css_legacy = f":root{{--body-size:{settings.font_size_px:.1f}px;--body-leading:{settings.line_height:.2f};--page-margin:{settings.page_margin_mm}mm}}"
    expected_v2 = template.replace("{{LAYOUT_CSS}}", css_v2).replace("{{RESUME_BODY}}", body_markup)
    expected_legacy = template.replace("{{LAYOUT_CSS}}", css_legacy).replace("{{RESUME_BODY}}", body_markup)
    if html not in {expected_v2, expected_legacy}:
        raise MaterialIntegrityError("RESUME_HTML_VISIBILITY_UNSUPPORTED")
    return frozenset(f"font-family:{alias};font-weight:{weight};font-style:{style};color:{color}"
        for alias, _, weight, style in FACES.values() for color in COLORS)


def _resume_html_text(database: Path, row: sqlite3.Row, template_root: Path, frozen: dict) -> str:
    try:
        artifact = json.loads(str(row["artifact_json"]))
        record = artifact["html"]
        root = database.parent.parent / "materials"
        expected = guarded_child(guarded_child(root, str(row["request_id"])), str(row["id"])) / "resume.html"
        actual = guarded_child(root, record["path"])
        if actual != expected or not actual.is_file() or actual.stat().st_size != record["bytes"] or record["bytes"] <= 0:
            raise MaterialIntegrityError("RESUME_HTML_INTEGRITY_FAILED")
        data = actual.read_bytes()
        if len(data) != record["bytes"] or hashlib.sha256(data).hexdigest() != record["sha256"]:
            raise MaterialIntegrityError("RESUME_HTML_INTEGRITY_FAILED")
        html = data.decode("utf-8")
        emphasis = _visual_master_emphasis(html, row, template_root, frozen)
        parser = _VisibleResumeText(_hidden_css_classes(html) if emphasis is None else set(), emphasis or frozenset())
        parser.feed(html)
        lines = [re.sub(r"\s+", " ", part).strip() for part in "".join(parser.parts).splitlines()]
        visible = "\n".join(line for line in lines if line)
        if not visible:
            raise MaterialIntegrityError("RESUME_BODY_EMPTY")
        return visible
    except (KeyError, TypeError, ValueError, OSError, UnicodeError, UnsafeRuntimePath) as exc:
        raise MaterialIntegrityError("RESUME_HTML_INTEGRITY_FAILED") from exc


def _plain_jd(payload: dict[str, Any]) -> str:
    lines = [f"岗位：{payload['title']}"]
    for label, key in (("城市", "city"), ("薪资", "salary"), ("经验", "experience"), ("学历", "education")):
        if payload[key]:
            lines.append(f"{label}：{payload[key]}")
    for label, key in (("职责", "duties"), ("要求", "requirements"), ("福利", "benefits"), ("岗位正文（未确认分类）", "unclassified")):
        if payload.get(key):
            lines.append(label + "：")
            lines.extend("- " + value for value in payload[key])
    return "\n".join(lines)


def _render_template(path: Path, values: dict[str, str]) -> str:
    template = path.read_text(encoding="utf-8")
    placeholders = re.findall(r"{{([A-Z_]+)}}", template)
    if set(placeholders) != set(values):
        raise MaterialIntegrityError("INTERVIEW_TEMPLATE_INVALID")
    return re.sub(r"{{([A-Z_]+)}}", lambda match: values[match.group(1)], template)


def _load_validated_jd(
    cx: sqlite3.Connection,
    job_id: int,
    detail_version_id: int | None,
    preparation_id: int | None,
) -> tuple[dict[str, Any], int]:
    if detail_version_id is None or preparation_id is None:
        raise MaterialIntegrityError("INTERVIEW_JD_VERSION_INVALID")
    detail = cx.execute("SELECT * FROM job_detail_versions WHERE id=?", (detail_version_id,)).fetchone()
    prep = cx.execute("SELECT * FROM shared_jd_preparations WHERE id=?", (preparation_id,)).fetchone()
    if detail is None or prep is None or int(detail["job_id"]) != job_id or int(prep["detail_version_id"]) != int(detail["id"]):
        raise MaterialIntegrityError("INTERVIEW_JD_VERSION_INVALID")
    expected_versions = {
        "parser_version": PARSER_VERSION,
        "cleaning_version": CLEANING_VERSION,
        "redaction_version": REDACTION_VERSION,
        "schema_version": PAYLOAD_SCHEMA_VERSION,
    }
    if any(str(prep[key]) != version for key, version in expected_versions.items()):
        raise MaterialIntegrityError("INTERVIEW_PREPARATION_VERSION_DRIFT")
    if (
        sha256_text(str(detail["qualified_text"])) != detail["source_sha256"]
        or prep["source_sha256"] != detail["source_sha256"]
        or sha256_text(canonical_json(json.loads(detail["source_summary_json"]))) != prep["metadata_sha256"]
    ):
        raise MaterialIntegrityError("INTERVIEW_JD_HASH_DRIFT")
    jd = SharedPayload.model_validate_json(prep["payload_json"]).model_dump(mode="json")
    if payload_hash(jd) != prep["payload_sha256"] or prep["validation_status"] != "valid":
        raise MaterialIntegrityError("INTERVIEW_PREPARATION_DRIFT")
    return jd, int(prep["id"])


def _load_validated_facts(cx: sqlite3.Connection) -> tuple[str, dict[str, Any]]:
    fact = cx.execute("SELECT * FROM candidate_fact_versions ORDER BY seq DESC LIMIT 1").fetchone()
    if fact is None:
        raise MaterialIntegrityError("INTERVIEW_FACTS_MISSING")
    facts = CandidateFacts.model_validate_json(fact["payload_json"]).model_dump(mode="json")
    if payload_hash(facts) != fact["payload_sha256"]:
        raise MaterialIntegrityError("INTERVIEW_FACTS_DRIFT")
    return str(fact["id"]), facts


def prepare_interview(
    path: Path,
    template_root: Path,
    job_id: int,
    resume_version_id: str,
    interview_mode: str,
    followup_style: str,
    duration_minutes: int,
    *,
    interview_round: str = "round1",
    extra_context: str = "",
    job_note: str = "",
    include_job_note: bool = False,
    include_jd_hard_gaps: bool = False,
    include_past_exposed_gaps: bool = False,
) -> dict[str, Any]:
    if (
        interview_round not in ROUND_LABELS
        or interview_mode not in MODE_RULES
        or followup_style not in FOLLOWUP_RULES
        or duration_minutes not in {15, 30, 45}
    ):
        raise MaterialIntegrityError("INTERVIEW_SETTINGS_INVALID")
    jd_hard_gaps: list[str] = []
    past_exposed_gaps: list[str] = []
    with _read_only(path) as cx:
        job, rows, sent = _resumes(cx, job_id)
        manual_applied = _manual_applied_resume_ids(cx, job_id)
        if include_jd_hard_gaps:
            jd_hard_gaps = _latest_jd_hard_gaps(cx, job_id)
        if include_past_exposed_gaps:
            past_exposed_gaps = aggregated_exposed_gaps(path, job_id)
        if resume_version_id == FACTS_MASTER_RESUME_ID:
            jd, prep_id = _load_validated_jd(
                cx,
                job_id,
                job["current_detail_version_id"],
                job["current_preparation_id"],
            )
            fact_id, facts = _load_validated_facts(cx)
            facts_markdown = format_facts_markdown(facts)
            resume_text = facts_markdown
            resume_source = "facts_master"
            resume_source_label = "候选人真实事实母版，尚未生成本岗定制简历"
            has_image_send_record = False
            has_manual_apply_record = False
            send_note = "未生成定制简历，使用事实母版"
        else:
            row = next((item for item in rows if item["id"] == resume_version_id), None)
            if row is None:
                raise MaterialIntegrityError("RESUME_JOB_OR_STATUS_INVALID")
            raw = str(row["frozen_input_json"])
            if sha256_text(raw) != row["frozen_input_sha256"]:
                raise MaterialIntegrityError("MATERIAL_INPUT_HASH_DRIFT")
            frozen = json.loads(raw)
            versions = frozen.get("versions", {})
            if any(
                str(versions.get(key)) != str(row[column])
                for key, column in (
                    ("fact_version_id", "fact_version_id"),
                    ("detail_version_id", "detail_version_id"),
                    ("preparation_id", "preparation_id"),
                )
            ):
                raise MaterialIntegrityError("MATERIAL_INPUT_VERSION_DRIFT")
            content_raw = str(row["content_json"])
            if sha256_text(content_raw) != row["content_sha256"] or sha256_text(str(row["artifact_json"])) != row["artifact_sha256"]:
                raise MaterialIntegrityError("RESUME_VERSION_HASH_DRIFT")
            resume_text = _resume_html_text(path, row, template_root, frozen)
            jd, prep_id = _load_validated_jd(cx, job_id, row["detail_version_id"], row["preparation_id"])
            fact_id, facts = _load_validated_facts(cx)
            facts_markdown = format_facts_markdown(facts)
            resume_source = "tailored_resume"
            resume_source_label = "本岗定制简历实际可见正文"
            has_image_send_record = resume_version_id in sent
            has_manual_apply_record = resume_version_id in manual_applied
            if has_image_send_record:
                send_note = "已附带简历页图发送"
            elif has_manual_apply_record:
                send_note = "已记录手动投递使用"
            else:
                send_note = "未记录简历发送"
    extra_lines: list[str] = []
    clean_extra = extra_context.strip()
    clean_note = job_note.strip() if include_job_note else ""
    clean_gaps = jd_hard_gaps if include_jd_hard_gaps else []
    clean_past_gaps = past_exposed_gaps if include_past_exposed_gaps else []
    if clean_extra:
        extra_lines.append(
            f"- 补充关注重点：{clean_extra}" if (clean_note or clean_gaps or clean_past_gaps) else clean_extra
        )
    if clean_note:
        extra_lines.append(f"- 岗位备注：{clean_note}")
    if clean_gaps:
        extra_lines.append(f"- 精筛识别的 JD 硬缺口（供重点考察应对与补救思路）：{'；'.join(clean_gaps)}")
    if clean_past_gaps:
        extra_lines.append(
            "- 本岗过往面试暴露短板：请针对以下历史薄弱点做定向追问和压力测试，核验候选人是否已真正掌握，"
            f"严禁为候选人虚构或美化经历。短板清单：{'；'.join(clean_past_gaps)}"
        )
    extra_context_block = ("\n\n## 7. 本轮补充背景\n" + "\n".join(extra_lines)) if extra_lines else ""

    round_label = ROUND_LABELS[interview_round]
    mode_label = "模拟面试" if interview_mode == "simulation" else "训练面试"
    followup_label = "加强追问" if followup_style == "intensive" else "标准追问"
    first = _render_template(
        template_root / "mock_interview_prompt.md",
        {
            "ROUND_LABEL": round_label,
            "MODE": mode_label,
            "MODE_RULE": MODE_RULES[interview_mode],
            "FOLLOWUP": followup_label,
            "FOLLOWUP_RULE": FOLLOWUP_RULES[followup_style],
            "DURATION": str(duration_minutes),
            "ROUND_GUIDANCE": ROUND_GUIDANCE[interview_round],
            "JD_TEXT": _plain_jd(jd),
            "RESUME_SOURCE_LABEL": resume_source_label,
            "RESUME_TEXT": resume_text,
            "EXTRA_CONTEXT_BLOCK": extra_context_block,
        },
    )
    second = _render_template(
        template_root / "mock_interview_debrief.md",
        {
            "ROUND_LABEL": round_label,
            "DEBRIEF_ROUND_FOCUS": DEBRIEF_ROUND_FOCUS[interview_round],
            "FACTS_MARKDOWN": facts_markdown,
        },
    )
    return {
        "job_id": job_id,
        "fact_version_id": fact_id,
        "resume_version_id": resume_version_id,
        "shared_jd_preparation_id": prep_id,
        "has_image_send_record": has_image_send_record,
        "has_manual_apply_record": has_manual_apply_record,
        "is_submitted": has_image_send_record or has_manual_apply_record,
        "send_note": send_note,
        "interview_round": interview_round,
        "resume_source": resume_source,
        "job_availability": str(job["availability"]),
        "interview_char_count": len(first),
        "debrief_char_count": len(second),
        "interview_text": first,
        "debrief_text": second,
    }
