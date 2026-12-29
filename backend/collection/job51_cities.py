"""Static 160-city 51job (前程无忧) city code dictionary (leading-zero 6-digit strings preserved, hot cities first)."""

from __future__ import annotations

import json
from pathlib import Path

from backend.collection.cities import UnknownCity

_DIRECTORY_FILE = "job51_cities.json"
_BUILTIN_JOB51_CODES: dict[str, str] = json.loads(
    (Path(__file__).with_name("data") / _DIRECTORY_FILE).read_text(encoding="utf-8")
)
SNAPSHOT_JOB51_CITY_CODE = "_job51_city_code"


class UnknownJob51City(UnknownCity):
    """Raised when a city name is not in the verified 160-city 51job dictionary."""


def normalize_job51_city_name(name: str) -> str:
    """Normalize a 51job city lookup name by trimming whitespace and a trailing '市'."""
    cleaned = str(name or "").strip()
    if len(cleaned) > 1 and cleaned.endswith("市"):
        cleaned = cleaned[:-1].strip()
    return cleaned


def job51_city_codes() -> dict[str, str]:
    """Return a copy of the verified 160-city 51job city-to-areaCode mapping (hot cities first)."""
    return _BUILTIN_JOB51_CODES.copy()


def job51_city_code(name: str) -> str:
    """Resolve a 51job city name to its exact 6-digit string code, failing closed on unknown cities."""
    cleaned = normalize_job51_city_name(name)
    if not cleaned or cleaned not in _BUILTIN_JOB51_CODES:
        raise UnknownJob51City(f"UNKNOWN_JOB51_CITY:{name}")
    return _BUILTIN_JOB51_CODES[cleaned]
