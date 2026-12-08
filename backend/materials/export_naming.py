"""Resume export filename and RFC 5987 Content-Disposition helpers."""

from __future__ import annotations

import re
import urllib.parse

_PAREN_SEGMENT_RE = re.compile(r"（[^（）]*）|\([^()]*\)")
_UNSAFE_FILENAME_CHARS_RE = re.compile(r'[\x00-\x1f\x7f\\/:*?"<>|;\r\n\t]')


def strip_job_title_parentheses(title: str) -> str:
    """Iteratively remove Chinese/English parenthetical segments from a job title."""
    original = str(title or "").strip()
    if not original:
        return ""
    cleaned = original
    while True:
        updated = _PAREN_SEGMENT_RE.sub("", cleaned)
        if updated == cleaned:
            break
        cleaned = updated
    collapsed = " ".join(cleaned.split())
    return collapsed or original


def _sanitize_filename_part(value: str) -> str:
    cleaned = _UNSAFE_FILENAME_CHARS_RE.sub("", str(value or ""))
    return " ".join(cleaned.split()).strip(" .")


def build_resume_export_filename(
    candidate_name: str,
    job_title: str,
    company: str,
    ext: str,
    page: int | None = None,
) -> str:
    """Build a sanitized export filename formatted as candidate-title-company(-N).ext."""
    clean_name = _sanitize_filename_part(candidate_name)
    clean_title = _sanitize_filename_part(strip_job_title_parentheses(job_title))
    clean_company = _sanitize_filename_part(company)
    parts = [part for part in (clean_name, clean_title, clean_company) if part]
    stem = "-".join(parts) if parts else "resume"
    if page is not None:
        stem = f"{stem}-{page}"
    clean_ext = _sanitize_filename_part(ext).lstrip(".") or "bin"
    return f"{stem}.{clean_ext}"


def content_disposition_attachment(filename: str) -> str:
    """Build a single RFC 5987 Content-Disposition header with safe ASCII fallback."""
    clean = _UNSAFE_FILENAME_CHARS_RE.sub("", str(filename or "")).strip() or "resume"
    stem, dot, ext = clean.rpartition(".")
    if not dot:
        stem, ext = clean, ""
    page_match = re.search(r"-(\d+)$", stem)
    base_stem = stem[: page_match.start()] if page_match else stem
    ascii_base = re.sub(r"[^A-Za-z0-9._-]+", "-", base_stem).strip(".-")
    if not any(ch.isalnum() for ch in ascii_base):
        ascii_stem = f"resume-{page_match.group(1)}" if page_match else "resume"
    else:
        ascii_stem = f"{ascii_base}-{page_match.group(1)}" if page_match else ascii_base
    ascii_ext = re.sub(r"[^A-Za-z0-9]+", "", ext)
    ascii_fallback = f"{ascii_stem}.{ascii_ext}" if ascii_ext else ascii_stem
    encoded = urllib.parse.quote(clean, safe="")
    return f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{encoded}'
