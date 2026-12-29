"""Static 252-city Zhilian (智联招聘) city code dictionary (excluding 全国/489, hot cities first)."""

from __future__ import annotations

import json
from pathlib import Path

from backend.collection.cities import UnknownCity

_DIRECTORY_FILE = "zhilian_cities.json"
_BUILTIN_ZHILIAN_CODES: dict[str, str] = json.loads(
    (Path(__file__).with_name("data") / _DIRECTORY_FILE).read_text(encoding="utf-8")
)
SNAPSHOT_ZHILIAN_CITY_CODE = "_zhilian_city_code"


class UnknownZhilianCity(UnknownCity):
    """Raised when a city name is not in the verified 252-city Zhilian dictionary."""


def normalize_zhilian_city_name(name: str) -> str:
    """Normalize a Zhilian city lookup name by trimming whitespace and a trailing '市'."""
    cleaned = str(name or "").strip()
    if len(cleaned) > 1 and cleaned.endswith("市"):
        cleaned = cleaned[:-1].strip()
    return cleaned


def zhilian_city_codes() -> dict[str, str]:
    """Return a copy of the verified 252-city Zhilian city-to-code mapping (hot cities first)."""
    return _BUILTIN_ZHILIAN_CODES.copy()


def zhilian_city_code(name: str) -> str:
    """Resolve a Zhilian city name to its verified string code, failing closed on unknown cities or '全国'."""
    cleaned = normalize_zhilian_city_name(name)
    if not cleaned or cleaned == "全国" or cleaned not in _BUILTIN_ZHILIAN_CODES:
        raise UnknownZhilianCity(f"UNKNOWN_ZHILIAN_CITY:{name}")
    return _BUILTIN_ZHILIAN_CODES[cleaned]
