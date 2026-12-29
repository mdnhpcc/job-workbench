from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qs, urlsplit, urlunsplit


_BOSS_PATH = re.compile(r"^/job_detail/([^/]+?)(?:\.html)?/?$")
_LIEPIN_PATH = re.compile(r"^/(job|a)/([1-9][0-9]*)\.shtml/?$")
_LIEPIN_HOSTS = frozenset({"www.liepin.com", "wow.liepin.com", "liepin.com", "127.0.0.1", "localhost"})
_JOB51_PATH = re.compile(r"^/(?:[A-Za-z0-9_-]+/)*([1-9][0-9]*)\.html/?$")
_JOB51_HOSTS = frozenset({"we.51job.com", "jobs.51job.com", "www.51job.com", "51job.com", "127.0.0.1", "localhost"})
_ZHILIAN_DETAIL_PATH = re.compile(
    r"^/(?:jobdetail|job|position|detail)/([A-Za-z0-9_-]{2,128})(?:\.html?)?/?$",
    re.IGNORECASE,
)
_ZHILIAN_JOBS_HOST_PATH = re.compile(r"^/([A-Za-z0-9_-]{4,128})\.html?/?$", re.IGNORECASE)
_ZHILIAN_HOSTS = frozenset({
    "www.zhaopin.com",
    "sou.zhaopin.com",
    "jobs.zhaopin.com",
    "zhaopin.com",
    "127.0.0.1",
    "localhost",
})
_ZHILIAN_FORBIDDEN_IDS = frozenset({"0", "login", "signin", "passport", "verify", "captcha", "security", "index", "sou"})


def extract_liepin_job_id(value: str) -> str | None:
    """Extract a validated positive-digit Liepin job ID from a canonical or local test URL."""
    raw = str(value or "").strip()
    if not raw:
        return None
    parsed = urlsplit(raw)
    if parsed.username or parsed.password:
        return None
    if parsed.scheme and parsed.scheme.lower() not in {"http", "https"}:
        return None
    host = (parsed.hostname or "").lower().rstrip(".")
    if host and host not in _LIEPIN_HOSTS:
        return None
    match = _LIEPIN_PATH.fullmatch(parsed.path)
    return match.group(2) if match else None


def extract_job51_job_id(value: str) -> str | None:
    """Extract a validated positive-digit 51job job ID from a canonical or local test URL."""
    raw = str(value or "").strip()
    if not raw:
        return None
    parsed = urlsplit(raw)
    if parsed.username or parsed.password:
        return None
    if parsed.scheme and parsed.scheme.lower() not in {"http", "https"}:
        return None
    host = (parsed.hostname or "").lower().rstrip(".")
    if host and host not in _JOB51_HOSTS:
        return None
    if _BOSS_PATH.fullmatch(parsed.path):
        return None
    match = _JOB51_PATH.fullmatch(parsed.path)
    if match:
        return match.group(1)
    if parsed.path.rstrip("/") in {"/pc/detail", "/pc/job"}:
        qs = parse_qs(parsed.query, keep_blank_values=False)
        for key in ("jobId", "jobid"):
            candidates = qs.get(key)
            if candidates and re.fullmatch(r"[1-9][0-9]*", candidates[0].strip()):
                return candidates[0].strip()
    return None


def extract_zhilian_job_id(value: str) -> str | None:
    """Extract a validated Zhilian source job ID from a canonical, jobs-subdomain, relative, or local test URL."""
    raw = str(value or "").strip()
    if not raw:
        return None
    parsed = urlsplit(raw)
    if parsed.username or parsed.password:
        return None
    if parsed.scheme and parsed.scheme.lower() not in {"http", "https"}:
        return None
    host = (parsed.hostname or "").lower().rstrip(".")
    if host and host not in _ZHILIAN_HOSTS:
        return None
    path = parsed.path or ""
    if _BOSS_PATH.fullmatch(path) or path.lower().endswith(".shtml") or path.lower().startswith("/sou/"):
        return None
    match = _ZHILIAN_DETAIL_PATH.fullmatch(path)
    if not match and host == "jobs.zhaopin.com":
        match = _ZHILIAN_JOBS_HOST_PATH.fullmatch(path)
    if not match:
        return None
    candidate = match.group(1).strip()
    if not candidate or candidate.lower() in _ZHILIAN_FORBIDDEN_IDS:
        return None
    return candidate


def normalize_job_url(platform: str, value: str) -> str:
    raw = str(value or "").strip()
    parsed = urlsplit(raw)
    host = (parsed.hostname or "").lower().rstrip(".")
    match = _BOSS_PATH.fullmatch(parsed.path)
    if platform == "boss" and match and (not host or host == "zhipin.com" or host.endswith(".zhipin.com")):
        return f"https://www.zhipin.com/job_detail/{match.group(1)}.html"
    if platform == "liepin":
        if parsed.username or parsed.password:
            raise ValueError("INVALID_JOB_URL")
        if parsed.scheme and parsed.scheme.lower() not in {"http", "https"}:
            raise ValueError("INVALID_JOB_URL")
        liepin_match = _LIEPIN_PATH.fullmatch(parsed.path)
        if liepin_match and (not host or host in _LIEPIN_HOSTS):
            return f"https://www.liepin.com/{liepin_match.group(1)}/{liepin_match.group(2)}.shtml"
        raise ValueError("INVALID_JOB_URL")
    if platform == "51job":
        if parsed.username or parsed.password:
            raise ValueError("INVALID_JOB_URL")
        if parsed.scheme and parsed.scheme.lower() not in {"http", "https"}:
            raise ValueError("INVALID_JOB_URL")
        job51_id = extract_job51_job_id(raw)
        if job51_id:
            return f"https://jobs.51job.com/all/{job51_id}.html"
        raise ValueError("INVALID_JOB_URL")
    if platform == "zhilian":
        if parsed.username or parsed.password:
            raise ValueError("INVALID_JOB_URL")
        if parsed.scheme and parsed.scheme.lower() not in {"http", "https"}:
            raise ValueError("INVALID_JOB_URL")
        zhilian_id = extract_zhilian_job_id(raw)
        if zhilian_id:
            return f"https://www.zhaopin.com/jobdetail/{zhilian_id}.htm"
        raise ValueError("INVALID_JOB_URL")
    if not parsed.scheme or not host:
        raise ValueError("INVALID_JOB_URL")
    port = parsed.port
    default = (parsed.scheme.lower() == "https" and port == 443) or (parsed.scheme.lower() == "http" and port == 80)
    netloc = host if port is None or default else f"{host}:{port}"
    return urlunsplit((parsed.scheme.lower(), netloc, parsed.path or "/", parsed.query, ""))


def stable_job_id(value: str) -> str:
    path = urlsplit(value).path
    match = _BOSS_PATH.fullmatch(path)
    if match:
        return match.group(1)
    liepin_match = _LIEPIN_PATH.fullmatch(path)
    if liepin_match:
        return liepin_match.group(2)
    zhilian_id = extract_zhilian_job_id(value)
    if zhilian_id:
        return zhilian_id
    job51_id = extract_job51_job_id(value)
    if job51_id:
        return job51_id
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:20]

