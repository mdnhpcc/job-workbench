"""Static 40-city Liepin city code dictionary (leading-zero strings preserved)."""

from __future__ import annotations

import json
from pathlib import Path

from backend.collection.cities import UnknownCity

_DIRECTORY_FILE = "liepin_cities.json"
_BUILTIN_LIEPIN_CODES: dict[str, str] = json.loads(
    (Path(__file__).with_name("data") / _DIRECTORY_FILE).read_text(encoding="utf-8")
)
SNAPSHOT_LIEPIN_CITY_CODE = "_liepin_city_code"


class UnknownLiepinCity(UnknownCity):
    """Raised when a city name is not in the verified 40-city Liepin dictionary."""


def normalize_liepin_city_name(name: str) -> str:
    """Normalize a Liepin city lookup name by trimming whitespace and a trailing '市'."""
    cleaned = str(name or "").strip()
    if len(cleaned) > 1 and cleaned.endswith("市"):
        cleaned = cleaned[:-1].strip()
    return cleaned


def liepin_city_codes() -> dict[str, str]:
    """Return a copy of the verified 40-city Liepin city-to-dqCode mapping."""
    return _BUILTIN_LIEPIN_CODES.copy()


def liepin_city_code(name: str) -> str:
    """Resolve a Liepin city name to its exact string code, failing closed on unknown cities."""
    cleaned = normalize_liepin_city_name(name)
    if not cleaned or cleaned not in _BUILTIN_LIEPIN_CODES:
        raise UnknownLiepinCity(f"UNKNOWN_LIEPIN_CITY:{name}")
    return _BUILTIN_LIEPIN_CODES[cleaned]
