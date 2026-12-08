from __future__ import annotations

import zipfile
from pathlib import Path

from backend.profiles.limits import MAX_MANUAL_WORK_ITEMS, MAX_PROJECT_ITEMS, MAX_PROJECTS, MAX_SKILLS, MAX_WORK_EXPERIENCES
from backend.profiles.schemas import CandidateFacts, JobPreferences, ProjectFact, SourceRef, TextFact, WorkFact


def source(locator: str = "manual-test") -> SourceRef:
    return SourceRef(kind="manual", locator=locator)


def text(prefix: str, index: int) -> TextFact:
    return TextFact(id=f"{prefix}_{index}", text=f"虚构内容 {prefix} {index}", source=source())


def facts_at_limits() -> CandidateFacts:
    projects = [ProjectFact(id=f"project_{i}", name=f"虚构项目 {i}", role="开发", time="2026", source=source(), content=[text(f"project_{i}_item", j) for j in range(MAX_PROJECT_ITEMS)]) for i in range(MAX_PROJECTS)]
    works = [WorkFact(id=f"work_{i}", company=f"虚构公司 {i}", position="工程师", time="2026", source=source(), content=[text(f"work_{i}_item", j) for j in range(MAX_MANUAL_WORK_ITEMS)]) for i in range(MAX_WORK_EXPERIENCES)]
    return CandidateFacts(projects=projects, work_experiences=works, skills=[text("skill", i) for i in range(MAX_SKILLS)])


def preferences() -> JobPreferences:
    return JobPreferences(target_directions=["希望做 Agent"], salary_range="面议", hard_limits=["不虚构经历"], priorities=["本地优先"])


def write_docx(path: Path, lines: list[str]) -> None:
    escaped = [line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") for line in lines]
    body = "".join(f'<w:p><w:r><w:t>{line}</w:t></w:r></w:p>' for line in escaped)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>'
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\"/>")
        archive.writestr("word/document.xml", xml)
