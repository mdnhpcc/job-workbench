from __future__ import annotations

import hashlib
import re
import unicodedata
from urllib.parse import urlparse


SUPPORTED_PLATFORMS = frozenset({
    "boss",
    "liepin",
    "zhilian",
    "51job",
    "lagou",
    "maimai",
    "manual",
    "other",
})

MANUAL_JOB_ID_PREFIX = "manual:"
MANUAL_PLACEHOLDER_TITLE = "待识别岗位"
MANUAL_PLACEHOLDER_COMPANY = "待识别公司"

OFFLINE_READONLY_FIXTURE_JOB_REFS: frozenset[str] = frozenset({
    "19600001",
    "19600002",
    "19600003",
    "15400001",
    "15400002",
    "15400003",
    "15400004",
    "CC100000001J40001",
    "CC100000002J40002",
    "CC100000003J40003",
})


def is_offline_fixture_job(
    *,
    job_ref: str,
    company: str,
    jd_text: str = "",
    ingest_mode: str = "",
) -> bool:
    sid = str(job_ref or "")
    comp = str(company or "")
    jd = str(jd_text or "")
    is_standard_fixture = (
        sid.startswith("fixture-") or sid in OFFLINE_READONLY_FIXTURE_JOB_REFS
    ) and "虚构" in comp
    is_manual_fixture = (
        str(ingest_mode or "") == "manual" or sid.startswith(MANUAL_JOB_ID_PREFIX)
    ) and ("虚构" in comp or "虚构" in jd)
    return is_standard_fixture or is_manual_fixture

_PUNCT_AND_SPACE_RE = re.compile(
    r"[\s\u3000\u00a0,.;:!?()\[\]{}<>'\"`~@#$%^&*+=|\\/\-—–_，。；：！？（）【】《》「」『』、“”‘’·•…￥]+"
)
_JD_STRIP_RE = re.compile(r"[\s\W_]+", flags=re.UNICODE)

_URL_PLATFORM_DOMAINS: tuple[tuple[str, str], ...] = (
    ("zhipin.com", "boss"),
    ("liepin.com", "liepin"),
    ("zhaopin.com", "zhilian"),
    ("51job.com", "51job"),
    ("lagou.com", "lagou"),
    ("maimai.cn", "maimai"),
)


def is_placeholder_title(value: str | None) -> bool:
    """Return True if title is missing/blank or equals the manual placeholder title."""
    cleaned = str(value or "").strip()
    return not cleaned or cleaned == MANUAL_PLACEHOLDER_TITLE


def is_placeholder_company(value: str | None) -> bool:
    """Return True if company is missing/blank or equals the manual placeholder company."""
    cleaned = str(value or "").strip()
    return not cleaned or cleaned == MANUAL_PLACEHOLDER_COMPANY


def infer_platform_from_url(url: str | None) -> str:
    """Infer platform code from an external http(s) URL, or 'manual' when absent."""
    if not isinstance(url, str) or not url.strip():
        return "manual"
    if not is_valid_external_url(url):
        return "manual"
    host = (urlparse(url.strip()).hostname or "").lower().rstrip(".")
    for domain, platform in _URL_PLATFORM_DOMAINS:
        if host == domain or host.endswith(f".{domain}"):
            return platform
    return "other"


def compute_jd_text_fingerprint(jd_text: str) -> str:
    """Compute a deterministic SHA-256 fingerprint of JD text (NFKC, lowercase, strip whitespace & punctuation)."""
    normalized = unicodedata.normalize("NFKC", str(jd_text or "")).lower()
    compact = _JD_STRIP_RE.sub("", normalized)
    return hashlib.sha256(compact.encode("utf-8")).hexdigest()


def validate_platform(platform: str) -> str:
    """Normalize and validate platform code against SUPPORTED_PLATFORMS."""
    normalized = str(platform or "").strip().lower()
    if normalized not in SUPPORTED_PLATFORMS:
        raise ValueError("UNSUPPORTED_PLATFORM")
    return normalized


def is_valid_external_url(url: str | None) -> bool:
    """Return True iff url is a non-empty http/https URL with a non-empty netloc."""
    if not isinstance(url, str):
        return False
    trimmed = url.strip()
    if not trimmed:
        return False
    try:
        parsed = urlparse(trimmed)
    except ValueError:
        return False
    return parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc)


_BOSS_DETAIL_PATH_RE = re.compile(r"^/job_detail/(?!\.+\.html/?$)[^/]+\.html/?$")


def is_valid_boss_detail_url(url: str | None) -> bool:
    """Return True iff url is a canonical BOSS detail page URL on zhipin.com without credentials."""
    if not isinstance(url, str):
        return False
    trimmed = url.strip()
    if not trimmed:
        return False
    try:
        parsed = urlparse(trimmed)
    except ValueError:
        return False
    if parsed.scheme.lower() not in {"http", "https"}:
        return False
    if parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if not (host == "zhipin.com" or host.endswith(".zhipin.com")):
        return False
    return bool(_BOSS_DETAIL_PATH_RE.fullmatch(parsed.path or ""))


def _is_offline_boss_fixture(normalized_url: str | None, stable_job_id: str) -> bool:
    """Allow explicit offline test fixtures while rejecting arbitrary external sites and BOSS list pages."""
    if not isinstance(normalized_url, str) or not normalized_url.strip():
        return False
    try:
        parsed = urlparse(normalized_url.strip())
    except ValueError:
        return False
    if parsed.scheme.lower() not in {"http", "https"} or parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if host == "fixture.invalid" and stable_job_id.startswith("fixture-"):
        return True
    if host in {"127.0.0.1", "localhost"} and bool(_BOSS_DETAIL_PATH_RE.fullmatch(parsed.path or "")):
        return True
    return False


def compute_job_capabilities(
    *,
    platform: str | None,
    normalized_url: str | None,
    stable_job_id: str | None,
) -> dict[str, bool]:
    """Compute platform-neutral UI and connector capabilities for a job."""
    has_url = is_valid_external_url(normalized_url)
    norm_platform = str(platform or "").strip().lower()
    sid = str(stable_job_id or "").strip()
    is_manual_placeholder = sid.startswith(MANUAL_JOB_ID_PREFIX)
    boss_detail_ok = is_valid_boss_detail_url(normalized_url) or _is_offline_boss_fixture(normalized_url, sid)
    boss_connector_capable = norm_platform == "boss" and has_url and not is_manual_placeholder and boss_detail_ok
    return {
        "can_open_source_url": has_url,
        "can_send_via_connector": boss_connector_capable,
        "can_monitor_chat": boss_connector_capable,
    }


def _normalize_fingerprint_part(value: str | None) -> str:
    if not value:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).lower()
    return _PUNCT_AND_SPACE_RE.sub("", text)


def compute_dedup_fingerprint(
    company: str | None,
    title: str | None,
    city: str | None = None,
) -> str | None:
    """Compute a deterministic soft-dedup fingerprint from company, title, and optional city."""
    norm_company = _normalize_fingerprint_part(company)
    norm_title = _normalize_fingerprint_part(title)
    if not norm_company and not norm_title:
        return None
    norm_city = _normalize_fingerprint_part(city)
    canonical = f"{norm_company}|{norm_title}|{norm_city}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
