from __future__ import annotations

import re

from backend.preparation.extractor import meaningful_count


class RedactionFailure(ValueError):
    pass


_PHONE = re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_ADDRESS = re.compile(r"(?:地址|工作地点|办公地点)[：:]?[^\n]{4,80}")
_REDACTION_PLACEHOLDER = re.compile(r"\[已脱敏(?:联系方式|邮箱|地址|公司)\]")


def redact_text(value: str, *, company: str = "", validate_retention: bool = True) -> str:
    source = str(value or "")
    redacted = _PHONE.sub("[已脱敏联系方式]", source)
    redacted = _EMAIL.sub("[已脱敏邮箱]", redacted)
    redacted = _ADDRESS.sub("地址：[已脱敏地址]", redacted)
    if company.strip():
        redacted = redacted.replace(company.strip(), "[已脱敏公司]")
    redacted = re.sub(r"<[^>]+>", " ", redacted)
    redacted = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", redacted)
    if _PHONE.search(redacted) or _EMAIL.search(redacted):
        raise RedactionFailure("PRIVACY_REMAINS")
    if validate_retention:
        source_count = meaningful_count(source)
        kept = meaningful_count(_REDACTION_PLACEHOLDER.sub("", redacted))
        if kept < 20 or (source_count and kept / source_count < 0.5):
            raise RedactionFailure("REDACTION_RETENTION_FAILED")
    return redacted


def validate_shared_payload(source: str, payload_text: str) -> None:
    if _PHONE.search(payload_text) or _EMAIL.search(payload_text) or re.search(r"<[^>]+>", payload_text):
        raise RedactionFailure("PRIVACY_REMAINS")
    kept = meaningful_count(_REDACTION_PLACEHOLDER.sub("", payload_text))
    source_count = meaningful_count(source)
    if kept < 20 or (source_count and kept / source_count < 0.5):
        raise RedactionFailure("REDACTION_RETENTION_FAILED")
