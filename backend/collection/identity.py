from __future__ import annotations

import hashlib
import re
from urllib.parse import urlsplit, urlunsplit


_BOSS_PATH = re.compile(r"^/job_detail/([^/]+?)(?:\.html)?/?$")


def normalize_job_url(platform: str, value: str) -> str:
    raw = str(value or "").strip()
    parsed = urlsplit(raw)
    host = (parsed.hostname or "").lower().rstrip(".")
    match = _BOSS_PATH.fullmatch(parsed.path)
    if platform == "boss" and match and (not host or host == "zhipin.com" or host.endswith(".zhipin.com")):
        return f"https://www.zhipin.com/job_detail/{match.group(1)}.html"
    if not parsed.scheme or not host:
        raise ValueError("INVALID_JOB_URL")
    port = parsed.port
    default = (parsed.scheme.lower() == "https" and port == 443) or (parsed.scheme.lower() == "http" and port == 80)
    netloc = host if port is None or default else f"{host}:{port}"
    return urlunsplit((parsed.scheme.lower(), netloc, parsed.path or "/", parsed.query, ""))


def stable_job_id(value: str) -> str:
    match = _BOSS_PATH.fullmatch(urlsplit(value).path)
    if match:
        return match.group(1)
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:20]

