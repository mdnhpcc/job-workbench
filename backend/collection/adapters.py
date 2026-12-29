"""Extensible multi-platform collection adapter skeleton and registry."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any, Literal

from backend.collection.cities import SNAPSHOT_CITY_CODE, city_code, city_codes
from backend.collection.connectors.fixture import InMemoryFixtureConnector
from backend.collection.connectors.job51 import (
    JOB51_DEFAULT_BASE_DELAY_RANGE,
    Job51FixtureConnector,
    Job51NativeChromeConnector,
)
from backend.collection.connectors.liepin import (
    LIEPIN_DETAIL_DELAY_RANGE,
    LIEPIN_LIST_DELAY_RANGE,
    LiepinFixtureConnector,
    LiepinNativeChromeConnector,
)
from backend.collection.connectors.native_cdp import NativeChromeConnector
from backend.collection.connectors.zhilian import (
    ZHILIAN_DETAIL_DELAY_RANGE,
    ZHILIAN_LIST_DELAY_RANGE,
    ZhilianFixtureConnector,
    ZhilianNativeChromeConnector,
)
from backend.collection.identity import (
    extract_job51_job_id,
    extract_liepin_job_id,
    extract_zhilian_job_id,
    normalize_job_url,
)
from backend.collection.job51_cities import (
    SNAPSHOT_JOB51_CITY_CODE,
    job51_city_code,
    job51_city_codes,
    normalize_job51_city_name,
)
from backend.collection.job51_filters import job51_filter_schema, validate_job51_filters
from backend.collection.liepin_cities import (
    SNAPSHOT_LIEPIN_CITY_CODE,
    liepin_city_code,
    liepin_city_codes,
    normalize_liepin_city_name,
)
from backend.collection.liepin_filters import liepin_filter_schema, validate_liepin_filters
from backend.collection.search_filters import OPTIONS as BOSS_OPTIONS, catalog as boss_catalog, validate_snapshot as validate_boss_snapshot
from backend.collection.zhilian_cities import (
    SNAPSHOT_ZHILIAN_CITY_CODE,
    normalize_zhilian_city_name,
    zhilian_city_code,
    zhilian_city_codes,
)
from backend.collection.zhilian_filters import zhilian_filter_schema, validate_zhilian_filters


PaginationMode = Literal["scroll_load", "direct_page"]

BOSS_DEFAULT_SETTINGS: dict[str, Any] = {
    "max_batches_per_combo": 5,
    "delay_multiplier": 1.5,
    "daily_list_limit": 60,
    "daily_detail_limit": 150,
    "refresh_existing_jobs": False,
    "refresh_encounter_interval": 5,
    "skip_headhunter": False,
    "skip_daily_or_hourly": False,
    "skip_inactive_hr": False,
    "filter_irrelevant_titles": False,
}

BOSS_SETTINGS_LIMITS: dict[str, dict[str, int | float]] = {
    "max_batches_per_combo": {"min": 1, "max": 10},
    "delay_multiplier": {"min": 1, "max": 5},
    "daily_list_limit": {"min": 1, "max": 150},
    "daily_detail_limit": {"min": 1, "max": 2000},
    "refresh_encounter_interval": {"min": 3, "max": 20},
}

LIEPIN_DEFAULT_SETTINGS: dict[str, Any] = {
    "max_batches_per_combo": 3,
    "delay_multiplier": 1.0,
    "daily_list_limit": 20,
    "daily_detail_limit": 100,
    "refresh_existing_jobs": False,
    "refresh_encounter_interval": 5,
    "skip_headhunter": False,
    "skip_daily_or_hourly": False,
    "skip_inactive_hr": False,
    "filter_irrelevant_titles": False,
}

LIEPIN_SETTINGS_LIMITS: dict[str, dict[str, int | float]] = {
    "max_batches_per_combo": {"min": 1, "max": 10},
    "delay_multiplier": {"min": 1, "max": 5},
    "daily_list_limit": {"min": 1, "max": 100},
    "daily_detail_limit": {"min": 1, "max": 500},
    "refresh_encounter_interval": {"min": 3, "max": 20},
}

JOB51_DEFAULT_SETTINGS: dict[str, Any] = {
    "max_batches_per_combo": 3,
    "delay_multiplier": 1.0,
    "daily_list_limit": 20,
    "daily_detail_limit": 120,
    "refresh_existing_jobs": False,
    "refresh_encounter_interval": 5,
    "skip_headhunter": False,
    "skip_daily_or_hourly": False,
    "skip_inactive_hr": False,
    "filter_irrelevant_titles": False,
}

JOB51_SETTINGS_LIMITS: dict[str, dict[str, int | float]] = {
    "max_batches_per_combo": {"min": 1, "max": 10},
    "delay_multiplier": {"min": 1, "max": 5},
    "daily_list_limit": {"min": 1, "max": 50},
    "daily_detail_limit": {"min": 1, "max": 500},
    "refresh_encounter_interval": {"min": 3, "max": 20},
}

ZHILIAN_DEFAULT_SETTINGS: dict[str, Any] = {
    "max_batches_per_combo": 3,
    "delay_multiplier": 1.0,
    "daily_list_limit": 20,
    "daily_detail_limit": 100,
    "refresh_existing_jobs": False,
    "refresh_encounter_interval": 5,
    "skip_headhunter": False,
    "skip_daily_or_hourly": False,
    "skip_inactive_hr": False,
    "filter_irrelevant_titles": False,
}

ZHILIAN_SETTINGS_LIMITS: dict[str, dict[str, int | float]] = {
    "max_batches_per_combo": {"min": 1, "max": 10},
    "delay_multiplier": {"min": 1, "max": 5},
    "daily_list_limit": {"min": 1, "max": 100},
    "daily_detail_limit": {"min": 1, "max": 500},
    "refresh_encounter_interval": {"min": 3, "max": 20},
}


class CollectionPlatformAdapter(ABC):
    """Abstract platform contract decoupling site specifics from the core collection runner."""

    platform: str
    display_name: str
    pagination_mode: PaginationMode
    snapshot_city_code_key: str

    @property
    @abstractmethod
    def capabilities(self) -> dict[str, bool]:
        """Platform capability flags (read-only vs interactive connectors)."""

    @abstractmethod
    def cities_payload(self) -> dict[str, str]:
        """Return city name -> platform code dictionary."""

    @abstractmethod
    def resolve_city_code(self, city: str, *, builtin: bool = False) -> str:
        """Validate and resolve a city name into a platform city code."""

    def normalize_city_name(self, city: str) -> str:
        """Normalize user-supplied city name before validation (platform-specific)."""
        return str(city or "").strip()

    @abstractmethod
    def filter_schema(self) -> list[dict[str, Any]]:
        """Return config-driven filter group metadata for frontend rendering."""

    @abstractmethod
    def default_settings(self) -> dict[str, Any]:
        """Return platform-specific default collection settings."""

    @abstractmethod
    def settings_limits(self) -> dict[str, dict[str, int | float]]:
        """Return platform-specific min/max setting bounds."""

    @abstractmethod
    def delay_profile(self) -> dict[str, list[float]]:
        """Return base delay ranges in seconds before delay_multiplier scaling."""

    @abstractmethod
    def validate_search_snapshot(self, search: dict, *, stored: bool = False) -> None:
        """Validate a search snapshot against this platform's rules."""

    @abstractmethod
    def normalize_url(self, url: str) -> str:
        """Validate and canonicalize a job URL for this platform."""

    @abstractmethod
    def build_fixture_connector(self, fixture_id: str):
        """Construct an offline fixture connector for this platform."""

    @abstractmethod
    def build_chrome_connector(
        self,
        cdp_url: str,
        *,
        settings: dict[str, Any],
        stopped: Callable[[], bool],
        preserved_tab: dict[str, Any] | None = None,
        chrome_connector_cls=None,
    ):
        """Construct a native local Chrome CDP connector for this platform."""

    def config_payload(self) -> dict[str, Any]:
        """Serialize platform metadata for GET /api/collection/config."""
        return {
            "platform": self.platform,
            "display_name": self.display_name,
            "pagination_mode": self.pagination_mode,
            "capabilities": dict(self.capabilities),
            "cities": self.cities_payload(),
            "filters": self.filter_schema(),
            "defaults": self.default_settings(),
            "limits": self.settings_limits(),
            "delay_profile": self.delay_profile(),
        }


class BossCollectionAdapter(CollectionPlatformAdapter):
    """BOSS直聘 collection adapter preserving 100% of existing defaults and semantics."""

    platform = "boss"
    display_name = "BOSS直聘"
    pagination_mode: PaginationMode = "scroll_load"
    snapshot_city_code_key = SNAPSHOT_CITY_CODE

    @property
    def capabilities(self) -> dict[str, bool]:
        return {
            "can_open_source_url": True,
            "can_send_via_connector": True,
            "can_monitor_chat": True,
        }

    def cities_payload(self) -> dict[str, str]:
        return city_codes()

    def resolve_city_code(self, city: str, *, builtin: bool = False) -> str:
        return city_code(city, builtin=builtin)

    def filter_schema(self) -> list[dict[str, Any]]:
        boss_cat = boss_catalog()
        labels = {
            "accepted_types": ("用工类型", False),
            "salary_band": ("薪资范围", False),
            "experience": ("工作经验", True),
            "education": ("学历", True),
            "company_size": ("公司规模", True),
        }
        return [
            {
                "key": key,
                "label": labels[key][0],
                "multi": labels[key][1],
                "options": boss_cat[key],
            }
            for key in BOSS_OPTIONS
        ]

    def default_settings(self) -> dict[str, Any]:
        return dict(BOSS_DEFAULT_SETTINGS)

    def settings_limits(self) -> dict[str, dict[str, int | float]]:
        return {k: dict(v) for k, v in BOSS_SETTINGS_LIMITS.items()}

    def delay_profile(self) -> dict[str, list[float]]:
        return {"list_seconds": [2.0, 5.0], "detail_seconds": [4.0, 10.0]}

    def validate_search_snapshot(self, search: dict, *, stored: bool = False) -> None:
        validate_boss_snapshot(search, stored=stored)
        if search.get("liepin_filters") is not None:
            raise ValueError("LIEPIN_FILTERS_NOT_ALLOWED_FOR_BOSS")
        if search.get("job51_filters") is not None:
            raise ValueError("JOB51_FILTERS_ONLY_FOR_51JOB")
        if search.get("zhilian_filters") is not None:
            raise ValueError("ZHILIAN_FILTERS_ONLY_FOR_ZHILIAN")

    def normalize_url(self, url: str) -> str:
        return normalize_job_url("boss", url)

    def build_fixture_connector(self, fixture_id: str):
        return InMemoryFixtureConnector(fixture_id)

    def build_chrome_connector(
        self,
        cdp_url: str,
        *,
        settings: dict[str, Any],
        stopped: Callable[[], bool],
        preserved_tab: dict[str, Any] | None = None,
        chrome_connector_cls=None,
    ):
        cls = chrome_connector_cls or NativeChromeConnector
        kwargs: dict[str, Any] = {
            "delay_multiplier": settings["delay_multiplier"],
            "stopped": stopped,
        }
        if preserved_tab is not None and preserved_tab.get("cdp_url") == cdp_url:
            kwargs["reuse_target_id"] = preserved_tab.get("target_id")
            kwargs["initial_list_search"] = preserved_tab.get("list_search")
            kwargs["initial_list_parameters"] = preserved_tab.get("list_parameters")
            kwargs["initial_loaded_ids"] = preserved_tab.get("loaded_ids")
        return cls(cdp_url, **kwargs)


class LiepinCollectionAdapter(CollectionPlatformAdapter):
    """Read-only Liepin collection adapter with direct pagination and conservative defaults."""

    platform = "liepin"
    display_name = "猎聘"
    pagination_mode: PaginationMode = "direct_page"
    snapshot_city_code_key = SNAPSHOT_LIEPIN_CITY_CODE

    @property
    def capabilities(self) -> dict[str, bool]:
        return {
            "can_open_source_url": True,
            "can_send_via_connector": False,
            "can_monitor_chat": False,
        }

    def cities_payload(self) -> dict[str, str]:
        return liepin_city_codes()

    def resolve_city_code(self, city: str, *, builtin: bool = False) -> str:
        del builtin
        return liepin_city_code(city)

    def normalize_city_name(self, city: str) -> str:
        return normalize_liepin_city_name(city)

    def filter_schema(self) -> list[dict[str, Any]]:
        return liepin_filter_schema()

    def default_settings(self) -> dict[str, Any]:
        return dict(LIEPIN_DEFAULT_SETTINGS)

    def settings_limits(self) -> dict[str, dict[str, int | float]]:
        return {k: dict(v) for k, v in LIEPIN_SETTINGS_LIMITS.items()}

    def delay_profile(self) -> dict[str, list[float]]:
        return {
            "list_seconds": [LIEPIN_LIST_DELAY_RANGE[0], LIEPIN_LIST_DELAY_RANGE[1]],
            "detail_seconds": [LIEPIN_DETAIL_DELAY_RANGE[0], LIEPIN_DETAIL_DELAY_RANGE[1]],
        }

    def validate_search_snapshot(self, search: dict, *, stored: bool = False) -> None:
        if search.get("filter_version") != 2 or "minimum_salary_k" in search:
            raise ValueError("LEGACY_SEARCH_REQUIRES_NEW_TASK")
        from backend.collection.schemas import SearchSnapshot

        snapshot_keys = {
            SNAPSHOT_CITY_CODE,
            SNAPSHOT_LIEPIN_CITY_CODE,
            SNAPSHOT_JOB51_CITY_CODE,
            SNAPSHOT_ZHILIAN_CITY_CODE,
        }
        fields = {
            key: value
            for key, value in search.items()
            if key not in snapshot_keys
        }
        validated = SearchSnapshot.model_validate(
            fields,
            context={
                "platform": "liepin",
                "frozen_city": stored or SNAPSHOT_LIEPIN_CITY_CODE in search,
            },
        )
        if validated.job51_filters is not None:
            raise ValueError("JOB51_FILTERS_ONLY_FOR_51JOB")
        if validated.zhilian_filters is not None:
            raise ValueError("ZHILIAN_FILTERS_ONLY_FOR_ZHILIAN")
        if not (stored or SNAPSHOT_LIEPIN_CITY_CODE in search):
            liepin_city_code(validated.cities[0])
        if validated.liepin_filters is not None:
            validate_liepin_filters(validated.liepin_filters.model_dump(mode="json"))

    def normalize_url(self, url: str) -> str:
        job_id = extract_liepin_job_id(url)
        if not job_id:
            raise ValueError("INVALID_LIEPIN_JOB_URL")
        return normalize_job_url("liepin", url)

    def build_fixture_connector(self, fixture_id: str):
        return LiepinFixtureConnector(fixture_id)

    def build_chrome_connector(
        self,
        cdp_url: str,
        *,
        settings: dict[str, Any],
        stopped: Callable[[], bool],
        preserved_tab: dict[str, Any] | None = None,
        chrome_connector_cls=None,
    ):
        del preserved_tab
        cls = chrome_connector_cls or LiepinNativeChromeConnector
        return cls(
            cdp_url,
            delay_multiplier=settings["delay_multiplier"],
            stopped=stopped,
        )


class Job51CollectionAdapter(CollectionPlatformAdapter):
    """Read-only 51job (前程无忧) collection adapter with direct pagination and inline JD persistence."""

    platform = "51job"
    display_name = "前程无忧"
    pagination_mode: PaginationMode = "direct_page"
    snapshot_city_code_key = SNAPSHOT_JOB51_CITY_CODE

    @property
    def capabilities(self) -> dict[str, bool]:
        return {
            "can_open_source_url": True,
            "can_send_via_connector": False,
            "can_monitor_chat": False,
        }

    def cities_payload(self) -> dict[str, str]:
        return job51_city_codes()

    def resolve_city_code(self, city: str, *, builtin: bool = False) -> str:
        del builtin
        return job51_city_code(city)

    def normalize_city_name(self, city: str) -> str:
        return normalize_job51_city_name(city)

    def filter_schema(self) -> list[dict[str, Any]]:
        return job51_filter_schema()

    def default_settings(self) -> dict[str, Any]:
        return dict(JOB51_DEFAULT_SETTINGS)

    def settings_limits(self) -> dict[str, dict[str, int | float]]:
        return {k: dict(v) for k, v in JOB51_SETTINGS_LIMITS.items()}

    def delay_profile(self) -> dict[str, list[float]]:
        return {
            "list_seconds": [JOB51_DEFAULT_BASE_DELAY_RANGE[0], JOB51_DEFAULT_BASE_DELAY_RANGE[1]],
            "detail_seconds": [0.0, 0.0],
        }

    def validate_search_snapshot(self, search: dict, *, stored: bool = False) -> None:
        if search.get("filter_version") != 2 or "minimum_salary_k" in search:
            raise ValueError("LEGACY_SEARCH_REQUIRES_NEW_TASK")
        from backend.collection.schemas import SearchSnapshot

        snapshot_keys = {
            SNAPSHOT_CITY_CODE,
            SNAPSHOT_LIEPIN_CITY_CODE,
            SNAPSHOT_JOB51_CITY_CODE,
            SNAPSHOT_ZHILIAN_CITY_CODE,
        }
        fields = {key: value for key, value in search.items() if key not in snapshot_keys}
        validated = SearchSnapshot.model_validate(
            fields,
            context={
                "platform": "51job",
                "frozen_city": stored or SNAPSHOT_JOB51_CITY_CODE in search,
                "stored": stored,
            },
        )
        if validated.liepin_filters is not None:
            raise ValueError("LIEPIN_FILTERS_ONLY_FOR_LIEPIN")
        if validated.zhilian_filters is not None:
            raise ValueError("ZHILIAN_FILTERS_ONLY_FOR_ZHILIAN")
        if not (stored or SNAPSHOT_JOB51_CITY_CODE in search):
            job51_city_code(validated.cities[0])
        if validated.job51_filters is not None:
            validate_job51_filters(
                validated.job51_filters.model_dump(mode="json"),
                allow_legacy_salary=stored,
            )

    def normalize_url(self, url: str) -> str:
        job_id = extract_job51_job_id(url)
        if not job_id:
            raise ValueError("INVALID_JOB51_JOB_URL")
        return normalize_job_url("51job", url)

    def build_fixture_connector(self, fixture_id: str):
        return Job51FixtureConnector(fixture_id)

    def build_chrome_connector(
        self,
        cdp_url: str,
        *,
        settings: dict[str, Any],
        stopped: Callable[[], bool],
        preserved_tab: dict[str, Any] | None = None,
        chrome_connector_cls=None,
    ):
        del preserved_tab
        cls = chrome_connector_cls or Job51NativeChromeConnector
        return cls(
            cdp_url,
            delay_multiplier=settings["delay_multiplier"],
            stopped=stopped,
        )


class ZhilianCollectionAdapter(CollectionPlatformAdapter):
    """Read-only Zhilian (智联招聘) collection adapter with direct pagination and dual-layout DOM extraction."""

    platform = "zhilian"
    display_name = "智联招聘"
    pagination_mode: PaginationMode = "direct_page"
    snapshot_city_code_key = SNAPSHOT_ZHILIAN_CITY_CODE

    @property
    def capabilities(self) -> dict[str, bool]:
        return {
            "can_open_source_url": True,
            "can_send_via_connector": False,
            "can_monitor_chat": False,
        }

    def cities_payload(self) -> dict[str, str]:
        return zhilian_city_codes()

    def resolve_city_code(self, city: str, *, builtin: bool = False) -> str:
        del builtin
        return zhilian_city_code(city)

    def normalize_city_name(self, city: str) -> str:
        return normalize_zhilian_city_name(city)

    def filter_schema(self) -> list[dict[str, Any]]:
        return zhilian_filter_schema()

    def default_settings(self) -> dict[str, Any]:
        return dict(ZHILIAN_DEFAULT_SETTINGS)

    def settings_limits(self) -> dict[str, dict[str, int | float]]:
        return {k: dict(v) for k, v in ZHILIAN_SETTINGS_LIMITS.items()}

    def delay_profile(self) -> dict[str, list[float]]:
        return {
            "list_seconds": [ZHILIAN_LIST_DELAY_RANGE[0], ZHILIAN_LIST_DELAY_RANGE[1]],
            "detail_seconds": [ZHILIAN_DETAIL_DELAY_RANGE[0], ZHILIAN_DETAIL_DELAY_RANGE[1]],
        }

    def validate_search_snapshot(self, search: dict, *, stored: bool = False) -> None:
        if search.get("filter_version") != 2 or "minimum_salary_k" in search:
            raise ValueError("LEGACY_SEARCH_REQUIRES_NEW_TASK")
        from backend.collection.schemas import SearchSnapshot

        snapshot_keys = {
            SNAPSHOT_CITY_CODE,
            SNAPSHOT_LIEPIN_CITY_CODE,
            SNAPSHOT_JOB51_CITY_CODE,
            SNAPSHOT_ZHILIAN_CITY_CODE,
        }
        fields = {key: value for key, value in search.items() if key not in snapshot_keys}
        validated = SearchSnapshot.model_validate(
            fields,
            context={
                "platform": "zhilian",
                "frozen_city": stored or SNAPSHOT_ZHILIAN_CITY_CODE in search,
            },
        )
        if validated.liepin_filters is not None:
            raise ValueError("LIEPIN_FILTERS_ONLY_FOR_LIEPIN")
        if validated.job51_filters is not None:
            raise ValueError("JOB51_FILTERS_ONLY_FOR_51JOB")
        if not (stored or SNAPSHOT_ZHILIAN_CITY_CODE in search):
            zhilian_city_code(validated.cities[0])
        if validated.zhilian_filters is not None:
            validate_zhilian_filters(validated.zhilian_filters.model_dump(mode="json"))

    def normalize_url(self, url: str) -> str:
        job_id = extract_zhilian_job_id(url)
        if not job_id:
            raise ValueError("INVALID_ZHILIAN_JOB_URL")
        return normalize_job_url("zhilian", url)

    def build_fixture_connector(self, fixture_id: str):
        return ZhilianFixtureConnector(fixture_id)

    def build_chrome_connector(
        self,
        cdp_url: str,
        *,
        settings: dict[str, Any],
        stopped: Callable[[], bool],
        preserved_tab: dict[str, Any] | None = None,
        chrome_connector_cls=None,
    ):
        del preserved_tab
        cls = chrome_connector_cls or ZhilianNativeChromeConnector
        return cls(
            cdp_url,
            delay_multiplier=settings["delay_multiplier"],
            stopped=stopped,
        )


class CollectorRegistry:
    """Registry of supported collection platform adapters."""

    def __init__(self, adapters: list[CollectionPlatformAdapter] | None = None):
        self._adapters: dict[str, CollectionPlatformAdapter] = {}
        for adapter in adapters or ():
            self.register(adapter)

    def register(self, adapter: CollectionPlatformAdapter) -> None:
        key = str(adapter.platform or "").strip().lower()
        if not key:
            raise ValueError("INVALID_PLATFORM_ADAPTER")
        self._adapters[key] = adapter

    def get(self, platform: str) -> CollectionPlatformAdapter:
        key = str(platform or "").strip().lower()
        if key not in self._adapters:
            raise ValueError(f"UNSUPPORTED_COLLECTION_PLATFORM:{platform}")
        return self._adapters[key]

    def platforms(self) -> list[str]:
        return list(self._adapters)

    def all_adapters(self) -> dict[str, CollectionPlatformAdapter]:
        return dict(self._adapters)

    def configs(self) -> dict[str, dict[str, Any]]:
        return {key: adapter.config_payload() for key, adapter in self._adapters.items()}


_DEFAULT_REGISTRY = CollectorRegistry([
    BossCollectionAdapter(),
    LiepinCollectionAdapter(),
    Job51CollectionAdapter(),
    ZhilianCollectionAdapter(),
])


def default_registry() -> CollectorRegistry:
    """Return the default multi-platform collector registry."""
    return _DEFAULT_REGISTRY
