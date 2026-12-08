"""OpenAI-compatible model provider presets, SSRF-safe Base URL validation, and atomic config store."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from backend.runtime_paths import guarded_child


SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")

DEFAULT_PROVIDER_ID = "deepseek"
DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-flash"

MAX_BASE_URL_LENGTH = 500
MAX_MODEL_NAME_LENGTH = 160

MODEL_PROVIDER_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "deepseek",
        "label": "DeepSeek（默认）",
        "base_url": "https://api.deepseek.com",
        "default_model": "deepseek-flash",
        "models": ["deepseek-flash", "deepseek-chat", "deepseek-reasoner"],
        "supports_deepseek_thinking": True,
    },
    {
        "id": "openai",
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4.1-mini",
        "models": ["gpt-4.1-mini", "gpt-4.1", "gpt-4o-mini", "gpt-4o"],
        "supports_deepseek_thinking": False,
    },
    {
        "id": "qwen",
        "label": "通义千问（百炼）",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "models": ["qwen-plus", "qwen-max", "qwen-turbo", "qwen3-max"],
        "supports_deepseek_thinking": False,
    },
    {
        "id": "zhipu",
        "label": "智谱 GLM",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "default_model": "glm-4.5",
        "models": ["glm-4.5", "glm-4.5-air", "glm-4-plus"],
        "supports_deepseek_thinking": False,
    },
    {
        "id": "kimi",
        "label": "Kimi（月之暗面）",
        "base_url": "https://api.moonshot.cn/v1",
        "default_model": "kimi-k2-turbo-preview",
        "models": ["kimi-k2-turbo-preview", "moonshot-v1-32k", "moonshot-v1-8k"],
        "supports_deepseek_thinking": False,
    },
    {
        "id": "openrouter",
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "deepseek/deepseek-chat",
        "models": ["deepseek/deepseek-chat", "openai/gpt-4.1-mini", "anthropic/claude-sonnet-4"],
        "supports_deepseek_thinking": False,
    },
    {
        "id": "custom",
        "label": "自定义 OpenAI 兼容接口",
        "base_url": "",
        "default_model": "",
        "models": [],
        "supports_deepseek_thinking": False,
    },
)

VALID_PROVIDER_IDS: frozenset[str] = frozenset(preset["id"] for preset in MODEL_PROVIDER_PRESETS)

_NUMERIC_LABEL_RE = re.compile(r"^(?:0x[0-9a-f]+|\d+)$")


def _now_text() -> str:
    return datetime.now(SHANGHAI).isoformat()


def _copy_preset(preset: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(preset["id"]),
        "label": str(preset["label"]),
        "base_url": str(preset["base_url"]),
        "default_model": str(preset["default_model"]),
        "models": list(preset["models"]),
        "supports_deepseek_thinking": bool(preset["supports_deepseek_thinking"]),
    }


def list_presets() -> list[dict[str, Any]]:
    """Return fresh copies of the 7 ordered model provider presets."""
    return [_copy_preset(preset) for preset in MODEL_PROVIDER_PRESETS]


def get_preset_by_id(provider_id: str) -> dict[str, Any] | None:
    """Look up a provider preset by id, returning a fresh copy or None."""
    if not isinstance(provider_id, str):
        return None
    cleaned = provider_id.strip().lower()
    for preset in MODEL_PROVIDER_PRESETS:
        if preset["id"] == cleaned:
            return _copy_preset(preset)
    return None


def validate_provider_id(raw: Any) -> str:
    """Validate provider preset id against the supported 7 presets."""
    if not isinstance(raw, str):
        raise ValueError("MODEL_PROVIDER_INVALID")
    cleaned = raw.strip().lower()
    if cleaned not in VALID_PROVIDER_IDS:
        raise ValueError("MODEL_PROVIDER_INVALID")
    return cleaned


def validate_model_name(raw: Any) -> str:
    """Validate and trim a model identifier (Model ID)."""
    if raw is None:
        raise ValueError("MODEL_NAME_REQUIRED")
    if not isinstance(raw, str):
        raise ValueError("MODEL_NAME_INVALID")
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("MODEL_NAME_REQUIRED")
    if len(cleaned) > MAX_MODEL_NAME_LENGTH:
        raise ValueError("MODEL_NAME_TOO_LONG")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned):
        raise ValueError("MODEL_NAME_INVALID")
    return cleaned


def validate_model_base_url(raw: Any) -> str:
    """Validate and canonicalize an OpenAI-compatible Base URL with strict SSRF protection."""
    if raw is None:
        raise ValueError("MODEL_BASE_URL_REQUIRED")
    if not isinstance(raw, str):
        raise ValueError("MODEL_BASE_URL_INVALID")
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("MODEL_BASE_URL_REQUIRED")
    if len(cleaned) > MAX_BASE_URL_LENGTH:
        raise ValueError("MODEL_BASE_URL_TOO_LONG")
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in cleaned):
        raise ValueError("MODEL_BASE_URL_INVALID")
    if "?" in cleaned or "#" in cleaned:
        raise ValueError("MODEL_BASE_URL_INVALID")

    try:
        parsed = urlsplit(cleaned)
    except ValueError as exc:
        raise ValueError("MODEL_BASE_URL_INVALID") from exc

    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise ValueError("MODEL_BASE_URL_INVALID")
    if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        raise ValueError("MODEL_BASE_URL_INVALID")

    hostname = parsed.hostname
    if not hostname or "%" in hostname:
        raise ValueError("MODEL_BASE_URL_INVALID")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("MODEL_BASE_URL_INVALID") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("MODEL_BASE_URL_INVALID")

    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None
    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        effective_ip: ipaddress.IPv4Address | ipaddress.IPv6Address = ip_obj
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
            effective_ip = ip_obj.ipv4_mapped

        if effective_ip.is_loopback:
            pass
        elif (
            effective_ip.is_private
            or effective_ip.is_link_local
            or effective_ip.is_multicast
            or effective_ip.is_reserved
            or effective_ip.is_unspecified
            or not effective_ip.is_global
        ):
            raise ValueError("MODEL_BASE_URL_PRIVATE_HOST")
        elif scheme != "https":
            raise ValueError("MODEL_BASE_URL_HTTPS_REQUIRED")

        host_part = f"[{ip_obj}]" if isinstance(ip_obj, ipaddress.IPv6Address) else str(ip_obj)
    else:
        host = hostname.lower().rstrip(".")
        if not host or host.startswith(".") or ".." in host:
            raise ValueError("MODEL_BASE_URL_INVALID")

        if host == "localhost":
            pass
        else:
            if (
                host.endswith(".local")
                or host.endswith(".internal")
                or host.endswith(".localhost")
                or "." not in host
            ):
                raise ValueError("MODEL_BASE_URL_PRIVATE_HOST")
            labels = host.split(".")
            if all(_NUMERIC_LABEL_RE.match(label) for label in labels):
                raise ValueError("MODEL_BASE_URL_PRIVATE_HOST")
            if scheme != "https":
                raise ValueError("MODEL_BASE_URL_HTTPS_REQUIRED")

        host_part = host

    path = (parsed.path or "").rstrip("/")
    if path.lower().endswith("/chat/completions"):
        path = path[: -len("/chat/completions")].rstrip("/")

    netloc = f"{host_part}:{port}" if port is not None else host_part
    return f"{scheme}://{netloc}{path}"


def build_chat_completions_url(base_url: str) -> str:
    """Return canonical <base_url>/chat/completions endpoint."""
    return f"{validate_model_base_url(base_url)}/chat/completions"


def build_models_url(base_url: str) -> str:
    """Return canonical <base_url>/models endpoint."""
    return f"{validate_model_base_url(base_url)}/models"


def is_deepseek_official_url(base_url: str) -> bool:
    """Return True iff base_url uses HTTPS and targets api.deepseek.com."""
    if not isinstance(base_url, str) or not base_url.strip():
        return False
    try:
        parsed = urlsplit(base_url.strip())
    except ValueError:
        return False
    return (parsed.scheme or "").lower() == "https" and (parsed.hostname or "").lower().rstrip(".") == "api.deepseek.com"


def _atomic_write_json(path: Path, prefix: str, body: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.parent / f"{prefix}.{uuid.uuid4().hex}.tmp"
    payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    try:
        with temp.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    except Exception:
        try:
            if temp.exists():
                temp.unlink()
        except OSError:
            pass
        raise


class ModelProviderConfigStore:
    """Thread-safe atomic JSON store for active LLM provider, Base URL, and model selection."""

    def __init__(self, runtime_root: Path):
        self.runtime_root = runtime_root
        self.path = guarded_child(runtime_root, "model-provider-config.json")
        self._lock = threading.RLock()

    @staticmethod
    def _default_response() -> dict[str, Any]:
        return {
            "provider_id": DEFAULT_PROVIDER_ID,
            "base_url": DEFAULT_BASE_URL,
            "model": DEFAULT_MODEL,
            "is_deepseek_official": True,
            "source": "default",
            "updated_at": None,
            "presets": list_presets(),
        }

    def read(self) -> dict[str, Any]:
        """Return effective provider configuration, falling back to DeepSeek default if missing or corrupt."""
        with self._lock:
            if not self.path.is_file():
                return self._default_response()
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict) or raw.get("schema") != 1:
                    return self._default_response()
                provider_id = validate_provider_id(raw.get("provider_id"))
                base_url = validate_model_base_url(raw.get("base_url"))
                model = validate_model_name(raw.get("model"))
                raw_updated = raw.get("updated_at")
                updated_at = raw_updated.strip() if isinstance(raw_updated, str) and raw_updated.strip() else None
            except (OSError, ValueError, TypeError):
                return self._default_response()
            return {
                "provider_id": provider_id,
                "base_url": base_url,
                "model": model,
                "is_deepseek_official": is_deepseek_official_url(base_url),
                "source": "saved",
                "updated_at": updated_at,
                "presets": list_presets(),
            }

    def save(self, provider_id: str, base_url: str, model: str) -> dict[str, Any]:
        """Validate and atomically persist provider_id, base_url, and model."""
        valid_provider_id = validate_provider_id(provider_id)
        valid_base_url = validate_model_base_url(base_url)
        valid_model = validate_model_name(model)
        with self._lock:
            _atomic_write_json(
                self.path,
                "model-provider-config",
                {
                    "schema": 1,
                    "provider_id": valid_provider_id,
                    "base_url": valid_base_url,
                    "model": valid_model,
                    "updated_at": _now_text(),
                },
            )
            return self.read()

    def reset(self) -> dict[str, Any]:
        """Remove saved provider override and return DeepSeek default config."""
        with self._lock:
            self.path.unlink(missing_ok=True)
            return self.read()
