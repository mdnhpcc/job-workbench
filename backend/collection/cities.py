from __future__ import annotations

import http.client
import itertools
import json
import os
import re
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile

from backend.runtime_config import load_runtime_config
from backend.runtime_paths import guarded_child


_DIRECTORY_FILE = "boss_cities.json"
_BUILTIN_CODES = json.loads((Path(__file__).with_name("data") / _DIRECTORY_FILE).read_bytes())
_BUILTIN_HOT_CITIES: tuple[str, ...] = tuple(
    itertools.takewhile(lambda name: name != "鞍山", _BUILTIN_CODES)
)
_MAJOR_CITIES = {"北京", "上海", "广州", "深圳"}
_MAX_RESPONSE_BYTES = 1024 * 1024
SNAPSHOT_CITY_CODE = "_boss_city_code"


def _prioritize_hot_cities(
    codes: dict[str, str],
    explicit_hot: list[str] | None = None,
) -> dict[str, str]:
    """Place explicit upstream hot cities and builtin hot cities first while preserving all entries."""
    ordered: dict[str, str] = {}
    for name in explicit_hot or ():
        if name in codes and name not in ordered:
            ordered[name] = codes[name]
    for name in _BUILTIN_HOT_CITIES:
        if name in codes and name not in ordered:
            ordered[name] = codes[name]
    for name, code in codes.items():
        if name not in ordered:
            ordered[name] = code
    return ordered


class CityDirectoryRefreshError(RuntimeError):
    pass


class UnknownCity(ValueError):
    pass


def _cache_path() -> Path:
    return guarded_child(load_runtime_config().runtime_root, _DIRECTORY_FILE)


def _validated_codes(entries) -> dict[str, str]:
    codes: dict[str, str] = {}
    for name, code in entries:
        if not isinstance(name, str) or not name.isalpha() or len(name) > 32 or name == "全国" or name in codes:
            raise ValueError("INVALID_CITY_NAME")
        if type(code) not in (str, int) or not re.fullmatch(r"[0-9]{9}", str(code)) or str(code) == "100010000":
            raise ValueError("INVALID_CITY_CODE")
        codes[name] = str(code)
    if len(codes) < 300 or not _MAJOR_CITIES.issubset(codes) or len(set(codes.values())) != len(codes):
        raise ValueError("INCOMPLETE_CITY_DIRECTORY")
    return codes


def city_codes() -> dict[str, str]:
    try:
        pairs = json.loads(_cache_path().read_bytes(), object_pairs_hook=tuple)
        if not isinstance(pairs, tuple):
            raise ValueError("INVALID_CITY_DIRECTORY")
        codes = _validated_codes(pairs)
        top_eight = set(itertools.islice(codes, 8))
        if not (_MAJOR_CITIES & top_eight):
            return _prioritize_hot_cities(codes)
        return codes
    except (OSError, ValueError, RecursionError):
        return _BUILTIN_CODES.copy()


def city_code(name: str, *, builtin: bool = False) -> str:
    codes = _BUILTIN_CODES if builtin else city_codes()
    if name not in codes:
        raise UnknownCity(f"UNKNOWN_CITY:{name}")
    return codes[name]


def _fetch_city_directory() -> dict[str, str]:
    with closing(http.client.HTTPSConnection("www.zhipin.com", timeout=5)) as connection:
        connection.request("GET", "/wapi/zpCommon/data/cityGroup.json", headers={"Accept": "application/json"})
        with connection.getresponse() as response:
            if response.status != 200:
                raise ValueError("CITY_DIRECTORY_HTTP_ERROR")
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise ValueError("CITY_DIRECTORY_TOO_LARGE")
    document = json.loads(raw)
    if type(document["code"]) is not int or document["code"] != 0:
        raise ValueError("CITY_DIRECTORY_UPSTREAM_ERROR")
    groups = document["zpData"]["cityGroup"]
    if not isinstance(groups, list) or any(not isinstance(group["cityList"], list) for group in groups):
        raise ValueError("INVALID_CITY_GROUP")
    explicit_hot_names: list[str] = []
    hot_list = document["zpData"].get("hotCityList")
    if isinstance(hot_list, list):
        for item in hot_list:
            if isinstance(item, dict):
                name = item.get("name")
                if isinstance(name, str) and name != "全国" and name not in explicit_hot_names:
                    explicit_hot_names.append(name)
    all_entries = []
    for group in groups:
        for city in group["cityList"]:
            name = city["name"]
            if name == "全国":
                continue
            all_entries.append((name, city["code"]))
            if city.get("hot") in (True, 1) and isinstance(name, str) and name not in explicit_hot_names:
                explicit_hot_names.append(name)
    validated = _validated_codes(all_entries)
    return _prioritize_hot_cities(validated, explicit_hot_names)


def refresh_city_directory() -> int:
    try:
        path = _cache_path()
        codes = _fetch_city_directory()
        temp = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
        try:
            with temp:
                json.dump(codes, temp, ensure_ascii=False)
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)
        return len(codes)
    except (OSError, ValueError, http.client.HTTPException, TypeError, KeyError, RecursionError) as exc:
        raise CityDirectoryRefreshError from exc
