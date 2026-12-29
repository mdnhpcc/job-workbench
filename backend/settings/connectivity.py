"""Local connectivity checks, shared Chrome CDP config store, and daily BOSS activity summary."""

from __future__ import annotations

import json
import os
import random
import re
import shlex
import shutil
import sys
import uuid
from collections.abc import Callable
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from backend.collection.adapters import default_registry
from backend.collection.repository import quota_date
from backend.db import connect
from backend.model_provider import _http_transport
from backend.runtime_paths import guarded_child
from backend.settings.key_store import KeyStoreFailure
from backend.settings.model_config import (
    DEFAULT_BASE_URL,
    build_models_url,
    get_preset_by_id,
    is_deepseek_official_url,
    validate_model_base_url,
)


DEFAULT_CHROME_CDP_URL = "http://127.0.0.1:9223"
DEFAULT_DAILY_SEND_LIMIT = 150
DEEPSEEK_MODELS_URL = "https://api.deepseek.com/models"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})
_MAX_PROBE_BYTES = 1024 * 1024
_HHMM_RE = re.compile(r"^\d{2}:\d{2}$")


def validate_chrome_cdp_url(raw: str) -> str:
    """Validate and canonicalize a loopback HTTP Chrome CDP URL."""
    parsed = urlsplit((raw or "").strip())
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("INVALID_CDP_URL") from exc
    if (
        parsed.scheme != "http"
        or parsed.hostname not in _LOOPBACK_HOSTS
        or not isinstance(port, int)
        or not (1 <= port <= 65535)
        or parsed.username
        or parsed.password
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("INVALID_CDP_URL")
    return f"http://{parsed.hostname}:{port}"


def current_os_family(platform_name: str | None = None) -> str:
    """Return normalized OS family identifier: 'windows', 'darwin', or 'linux'."""
    raw = (platform_name if platform_name is not None else sys.platform).strip().lower()
    if raw in {"win32", "nt", "windows"} or raw.startswith("win"):
        return "windows"
    if raw == "darwin" or raw.startswith("darwin"):
        return "darwin"
    return "linux"


def shell_label_for_os(os_family: str) -> str:
    """Return user-facing shell label for the given OS family."""
    if os_family == "windows":
        return "Windows PowerShell"
    if os_family == "darwin":
        return "终端（Terminal）"
    return "终端（Shell）"


def detect_chrome_executable() -> Path | None:
    """Detect an installed Google Chrome executable from standard Windows/macOS paths or PATH."""
    seen: set[str] = set()
    candidates: list[Path] = []

    def _add(raw: str | Path | None) -> None:
        if not raw:
            return
        text = str(raw).strip()
        if not text:
            return
        key = text.lower() if os.name == "nt" else text
        if key in seen:
            return
        seen.add(key)
        candidates.append(Path(text))

    if sys.platform == "darwin":
        _add(Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"))
        _add(Path.home() / "Applications" / "Google Chrome.app" / "Contents" / "MacOS" / "Google Chrome")
        _add(Path("/Applications/Chromium.app/Contents/MacOS/Chromium"))
        _add(Path.home() / "Applications" / "Chromium.app" / "Contents" / "MacOS" / "Chromium")
    elif os.name == "nt":
        for env_key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(env_key, "").strip()
            if base:
                _add(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe")
        _add(Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"))
        _add(Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"))

    for name in ("chrome", "chrome.exe", "google-chrome", "chromium"):
        found = shutil.which(name)
        if found:
            _add(found)

    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def build_chrome_launch_command(
    port: int,
    project_root: Path,
    *,
    chrome_executable: Path | None = None,
    platform_name: str | None = None,
) -> str:
    """Return a platform-appropriate command to launch the dedicated Chrome CDP profile."""
    os_family = current_os_family(platform_name)
    if chrome_executable is not None:
        resolved_chrome: Path | None = chrome_executable
    elif platform_name is None or os_family == current_os_family():
        resolved_chrome = detect_chrome_executable()
    else:
        resolved_chrome = None

    if os_family == "windows":
        profile_dir = str(project_root / "work" / "chrome-cdp-profile").replace("'", "''")
        if resolved_chrome is not None:
            escaped_exe = str(resolved_chrome).replace("'", "''")
            target = f"'{escaped_exe}'"
        else:
            target = "chrome"
        return f"Start-Process {target} -ArgumentList '--remote-debugging-port={port}', '--user-data-dir=\"{profile_dir}\"'"

    profile_path = str(project_root / "work" / "chrome-cdp-profile")
    if os_family == "darwin":
        exe_str = (
            str(resolved_chrome)
            if resolved_chrome is not None
            else "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        )
    else:
        exe_str = str(resolved_chrome) if resolved_chrome is not None else "google-chrome"
    return f"{shlex.quote(exe_str)} --remote-debugging-port={port} {shlex.quote(f'--user-data-dir={profile_path}')}"


class ChromeCdpStore:
    """Atomic JSON store for the shared loopback Chrome CDP URL."""

    def __init__(self, runtime_root: Path, env_cdp_url: str, project_root: Path):
        self.runtime_root = runtime_root
        self.project_root = project_root
        self.path = guarded_child(runtime_root, "chrome-cdp-config.json")
        cleaned_env = (env_cdp_url or "").strip()
        if cleaned_env:
            try:
                self.env_cdp_url = validate_chrome_cdp_url(cleaned_env)
            except ValueError:
                self.env_cdp_url = ""
        else:
            self.env_cdp_url = ""

    def _read_saved(self) -> str:
        if not self.path.is_file():
            return ""
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or payload.get("schema") != 1:
                return ""
            raw_url = payload.get("cdp_url")
            if not isinstance(raw_url, str) or not raw_url.strip():
                return ""
            return validate_chrome_cdp_url(raw_url)
        except (OSError, ValueError, TypeError):
            return ""

    def read(self) -> dict[str, Any]:
        """Return effective CDP configuration, source, and launch command."""
        saved_cdp_url = self._read_saved()
        if saved_cdp_url:
            cdp_url = saved_cdp_url
            source = "saved"
        elif self.env_cdp_url:
            cdp_url = self.env_cdp_url
            source = "env"
        else:
            cdp_url = DEFAULT_CHROME_CDP_URL
            source = "default"
        port = int(urlsplit(cdp_url).port or 9223)
        os_family = current_os_family()
        return {
            "cdp_url": cdp_url,
            "source": source,
            "saved_cdp_url": saved_cdp_url,
            "env_cdp_url": self.env_cdp_url,
            "default_cdp_url": DEFAULT_CHROME_CDP_URL,
            "port": port,
            "launch_command": build_chrome_launch_command(port, self.project_root),
            "os_family": os_family,
            "shell_label": shell_label_for_os(os_family),
        }

    def effective_url(self) -> str:
        """Return the currently active loopback Chrome CDP URL."""
        return str(self.read()["cdp_url"])

    def save(self, raw_url: str) -> dict[str, Any]:
        """Persist a validated CDP URL atomically or clear saved override on blank input."""
        if (raw_url or "").strip() == "":
            self.path.unlink(missing_ok=True)
            return self.read()
        normalized = validate_chrome_cdp_url(raw_url)
        _atomic_write_json(self.path, "chrome-cdp-config", {"schema": 1, "cdp_url": normalized})
        return self.read()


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


def _loopback_http_get(url: str, timeout: float) -> tuple[int, bytes]:
    """Perform a proxy-free HTTP GET against a local loopback URL."""
    opener = build_opener(ProxyHandler({}))
    request = Request(url, method="GET", headers={"Accept": "application/json"})
    with opener.open(request, timeout=timeout) as response:
        body = response.read(_MAX_PROBE_BYTES + 1)
        if len(body) > _MAX_PROBE_BYTES:
            raise ValueError("PROBE_RESPONSE_TOO_LARGE")
        return int(response.status), body


def _is_boss_page(item: Any) -> bool:
    if not isinstance(item, dict) or item.get("type") != "page":
        return False
    raw_url = item.get("url")
    if not isinstance(raw_url, str) or not raw_url.strip():
        return False
    try:
        parsed = urlsplit(raw_url.strip())
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower()
    return host == "zhipin.com" or host.endswith(".zhipin.com")


def test_chrome_cdp(
    cdp_url: str,
    *,
    transport: Callable[[str, float], tuple[int, bytes]] | None = None,
    timeout: float = 3.0,
) -> dict[str, Any]:
    """Probe local Chrome CDP /json/version and /json/list without reading cookies or page DOM."""
    normalized = validate_chrome_cdp_url(cdp_url)
    requester = transport or _loopback_http_get
    try:
        status_code, version_raw = requester(f"{normalized}/json/version", timeout)
        if status_code != 200:
            raise ValueError("CDP_VERSION_HTTP_ERROR")
        version_payload = json.loads(version_raw.decode("utf-8"))
        if not isinstance(version_payload, dict):
            raise ValueError("CDP_VERSION_INVALID")
        browser_raw = version_payload.get("Browser")
        browser = browser_raw.strip() if isinstance(browser_raw, str) else ""
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, UnicodeDecodeError):
        return {
            "ok": False,
            "status": "unreachable",
            "cdp_url": normalized,
            "browser": "",
            "boss_tab_open": False,
            "boss_tab_count": 0,
            "message": "无法连接本地 Chrome 调试口，请确认已用调试端口启动专用 Chrome 窗口。",
        }

    boss_tab_count = 0
    try:
        list_status, list_raw = requester(f"{normalized}/json/list", timeout)
        if list_status == 200:
            list_payload = json.loads(list_raw.decode("utf-8"))
            if isinstance(list_payload, list):
                boss_tab_count = sum(1 for item in list_payload if _is_boss_page(item))
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, UnicodeDecodeError):
        boss_tab_count = 0

    boss_tab_open = boss_tab_count > 0
    browser_note = f"（{browser}）" if browser else ""
    if boss_tab_open:
        message = f"已连接本地 Chrome{browser_note}，检测到 {boss_tab_count} 个 BOSS 直聘标签页。"
    else:
        message = f"已连接本地 Chrome{browser_note}，当前未检测到已打开的 BOSS 直聘标签页，可在该窗口打开 zhipin.com 并登录后使用。"

    return {
        "ok": True,
        "status": "connected",
        "cdp_url": normalized,
        "browser": browser,
        "boss_tab_open": boss_tab_open,
        "boss_tab_count": boss_tab_count,
        "message": message,
    }


def _classify_provider_http_status(status_code: int, *, label: str, base_url: str) -> dict[str, Any]:
    if status_code in (401, 403):
        return {
            "ok": False,
            "status": "invalid_key",
            "message": f"API Key 无效或无访问权限（HTTP {status_code}），请检查是否与当前服务商匹配后重新保存。",
            "available_models": [],
            "base_url": base_url,
        }
    if status_code == 402:
        return {
            "ok": False,
            "status": "insufficient_balance",
            "message": f"{label} 账户余额不足（HTTP 402），请充值后再试。",
            "available_models": [],
            "base_url": base_url,
        }
    if status_code == 404:
        return {
            "ok": False,
            "status": "endpoint_not_found",
            "message": f"{label} 未找到 /models 接口（HTTP 404），请检查 Base URL 是否缺少或多余 /v1 路径。",
            "available_models": [],
            "base_url": base_url,
        }
    if status_code == 429:
        return {
            "ok": False,
            "status": "rate_limited",
            "message": f"{label} 接口请求过于频繁（HTTP 429），请稍后再试。",
            "available_models": [],
            "base_url": base_url,
        }
    return {
        "ok": False,
        "status": "provider_error",
        "message": f"{label} 接口返回异常状态（HTTP {status_code}），请稍后重试。",
        "available_models": [],
        "base_url": base_url,
    }


def _extract_available_models(payload: Any, *, limit: int = 200) -> list[str]:
    if not isinstance(payload, dict):
        return []
    raw_data = payload.get("data")
    if not isinstance(raw_data, list):
        return []
    models: list[str] = []
    seen: set[str] = set()
    for item in raw_data:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id")
        if not isinstance(model_id, str):
            continue
        cleaned = model_id.strip()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        models.append(cleaned)
        if len(models) >= limit:
            break
    return models


def test_deepseek_api_key(
    *,
    adapter_mode: str,
    key_reader: Callable[[], str],
    transport: Callable[[Request, float], tuple[int, bytes]] | None = None,
    timeout: float = 8.0,
    base_url: str | None = None,
    provider_id: str | None = None,
    provider_label: str | None = None,
) -> dict[str, Any]:
    """Perform a 0-token read-only GET /models connectivity check without leaking the secret."""
    if base_url is not None and str(base_url).strip():
        target_base_url = validate_model_base_url(base_url)
    else:
        target_base_url = DEFAULT_BASE_URL

    if provider_label and provider_label.strip():
        label = provider_label.strip()
    elif is_deepseek_official_url(target_base_url):
        label = "DeepSeek"
    else:
        preset = get_preset_by_id(provider_id) if provider_id else None
        preset_base_url = (
            validate_model_base_url(str(preset["base_url"]))
            if preset and str(preset.get("base_url") or "").strip()
            else ""
        )
        if preset and preset["id"] != "custom" and preset_base_url == target_base_url:
            label = "DeepSeek" if preset["id"] == "deepseek" else str(preset["label"])
        else:
            label = "模型服务商"

    api_key: str | None = None
    request: Request | None = None
    try:
        try:
            api_key = key_reader()
        except KeyStoreFailure:
            return {
                "ok": False,
                "status": "not_configured",
                "message": "尚未配置 API Key，请先保存后再测试。",
                "available_models": [],
                "base_url": target_base_url,
            }
        if not isinstance(api_key, str) or not api_key.strip():
            return {
                "ok": False,
                "status": "not_configured",
                "message": "尚未配置 API Key，请先保存后再测试。",
                "available_models": [],
                "base_url": target_base_url,
            }
        if adapter_mode == "disabled":
            return {
                "ok": False,
                "status": "mode_disabled",
                "message": "当前运行模式为「已禁用」，未发起外网校验；请通过「启动工作台.bat」或在启动前开启正式运行模式（production）。",
                "available_models": [],
                "base_url": target_base_url,
            }
        if adapter_mode == "fixture":
            return {
                "ok": True,
                "status": "fixture_skipped",
                "message": "当前为本地模拟模式，未发起真实外网校验（已确认本地 Key 文件可读）。",
                "available_models": [],
                "base_url": target_base_url,
            }

        requester = transport or _http_transport
        request = Request(
            build_models_url(target_base_url),
            method="GET",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
            },
        )
        api_key = None  # Drop secret reference immediately after constructing request header.
        try:
            status_code, raw_body = requester(request, timeout)
        except HTTPError as exc:
            code = int(exc.code)
            try:
                exc.close()
            except Exception:
                pass
            return _classify_provider_http_status(code, label=label, base_url=target_base_url)
        except (URLError, TimeoutError, OSError):
            return {
                "ok": False,
                "status": "network_error",
                "message": f"无法连接 {label} 接口，请检查接口地址、本机网络或代理设置。",
                "available_models": [],
                "base_url": target_base_url,
            }
    finally:
        api_key = None
        request = None

    if status_code != 200:
        return _classify_provider_http_status(int(status_code), label=label, base_url=target_base_url)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {
            "ok": False,
            "status": "provider_error",
            "message": f"{label} 接口返回了无法解析的响应格式。",
            "available_models": [],
            "base_url": target_base_url,
        }
    if not isinstance(payload, (dict, list)):
        return {
            "ok": False,
            "status": "provider_error",
            "message": f"{label} 接口返回了异常的数据结构。",
            "available_models": [],
            "base_url": target_base_url,
        }

    available_models = _extract_available_models(payload)
    if available_models:
        message = f"API Key 验证通过，{label} 接口连通正常，已获取 {len(available_models)} 个可用模型。"
    else:
        message = f"API Key 验证通过，{label} 接口连通正常（未返回标准模型列表，可手动输入模型名称）。"
    return {
        "ok": True,
        "status": "verified",
        "message": message,
        "available_models": available_models,
        "base_url": target_base_url,
    }


test_model_provider_connection = test_deepseek_api_key


def _warning_level(used: int, limit: int) -> str:
    if limit > 0 and used >= limit:
        return "danger"
    if limit > 0 and used / limit >= 0.8:
        return "warning"
    return "normal"


def _read_collection_limits(cx, platform: str = "boss") -> tuple[int, int]:
    adapter = default_registry().get(platform)
    defaults = adapter.default_settings()
    default_list = int(defaults["daily_list_limit"])
    default_detail = int(defaults["daily_detail_limit"])
    row = cx.execute(
        "SELECT settings_snapshot_json FROM collection_tasks WHERE platform=? ORDER BY created_at DESC, id DESC LIMIT 1",
        (adapter.platform,),
    ).fetchone()
    if row is None:
        return default_list, default_detail
    try:
        snapshot = json.loads(str(row[0]))
    except (ValueError, TypeError):
        return default_list, default_detail
    if not isinstance(snapshot, dict):
        return default_list, default_detail
    raw_list = snapshot.get("daily_list_limit", default_list)
    raw_detail = snapshot.get("daily_detail_limit", default_detail)
    list_limit = raw_list if isinstance(raw_list, int) and not isinstance(raw_list, bool) and raw_list > 0 else default_list
    detail_limit = raw_detail if isinstance(raw_detail, int) and not isinstance(raw_detail, bool) and raw_detail > 0 else default_detail
    return list_limit, detail_limit


def _parse_hhmm(raw: Any, label: str) -> str:
    if not isinstance(raw, str) or not _HHMM_RE.match(raw):
        raise ValueError(f"INVALID_SENDING_POLICY:{label}格式必须为 HH:MM（如 09:00）。")
    hour, minute = int(raw[:2]), int(raw[3:])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"INVALID_SENDING_POLICY:{label}时间范围必须在 00:00 到 23:59 之间。")
    return raw


def _require_exact_int(payload: dict[str, Any], key: str, lo: int, hi: int, label: str) -> int:
    value = payload.get(key)
    if type(value) is not int:
        raise ValueError(f"INVALID_SENDING_POLICY:{label}必须是整数。")
    if not (lo <= value <= hi):
        raise ValueError(f"INVALID_SENDING_POLICY:{label}必须在 {lo} 到 {hi} 之间。")
    return value


def default_sending_policy() -> dict[str, Any]:
    """Return default BOSS sending safety policy values."""
    return {
        "window_enabled": True,
        "send_windows": [
            {"start": "09:00", "end": "12:00"},
            {"start": "14:00", "end": "18:00"},
        ],
        "browse_min_seconds": 8,
        "browse_max_seconds": 15,
        "interval_min_seconds": 10,
        "interval_mean_seconds": 18,
        "interval_max_seconds": 25,
        "daily_send_limit": DEFAULT_DAILY_SEND_LIMIT,
    }


def validate_sending_policy(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a sending safety policy dictionary."""
    if not isinstance(payload, dict):
        raise ValueError("INVALID_SENDING_POLICY:策略数据格式不正确。")
    window_enabled = payload.get("window_enabled")
    if not isinstance(window_enabled, bool):
        raise ValueError("INVALID_SENDING_POLICY:时间窗口开关必须是布尔值。")

    raw_windows = payload.get("send_windows")
    if not isinstance(raw_windows, list) or not (1 <= len(raw_windows) <= 4):
        raise ValueError("INVALID_SENDING_POLICY:允许发送时段必须设置 1 至 4 个。")
    normalized_windows: list[dict[str, str]] = []
    for item in raw_windows:
        if not isinstance(item, dict):
            raise ValueError("INVALID_SENDING_POLICY:发送时段格式不正确。")
        start = _parse_hhmm(item.get("start"), "开始时间")
        end = _parse_hhmm(item.get("end"), "结束时间")
        if start >= end:
            raise ValueError("INVALID_SENDING_POLICY:每个发送时段的结束时间必须晚于开始时间。")
        normalized_windows.append({"start": start, "end": end})
    normalized_windows.sort(key=lambda win: (win["start"], win["end"]))
    for index in range(1, len(normalized_windows)):
        if normalized_windows[index - 1]["end"] > normalized_windows[index]["start"]:
            raise ValueError("INVALID_SENDING_POLICY:多个发送时段不能重叠。")

    browse_min = _require_exact_int(payload, "browse_min_seconds", 0, 60, "发前浏览最小秒数")
    browse_max = _require_exact_int(payload, "browse_max_seconds", 0, 60, "发前浏览最大秒数")
    if browse_min > browse_max:
        raise ValueError("INVALID_SENDING_POLICY:发前浏览最小秒数不能大于最大秒数。")

    interval_min = _require_exact_int(payload, "interval_min_seconds", 5, 120, "批量发送最小间隔")
    interval_mean = _require_exact_int(payload, "interval_mean_seconds", 5, 120, "批量发送均值间隔")
    interval_max = _require_exact_int(payload, "interval_max_seconds", 5, 120, "批量发送最大间隔")
    if not (interval_min <= interval_mean <= interval_max):
        raise ValueError("INVALID_SENDING_POLICY:批量发送间隔需满足最小 ≤ 均值 ≤ 最大。")

    daily_limit = _require_exact_int(payload, "daily_send_limit", 1, 200, "每日发送上限")
    return {
        "window_enabled": window_enabled,
        "send_windows": normalized_windows,
        "browse_min_seconds": browse_min,
        "browse_max_seconds": browse_max,
        "interval_min_seconds": interval_min,
        "interval_mean_seconds": interval_mean,
        "interval_max_seconds": interval_max,
        "daily_send_limit": daily_limit,
    }


class SendingPolicyStore:
    """Atomic JSON store for user-configurable BOSS sending safety policy."""

    def __init__(self, runtime_root: Path):
        self.runtime_root = runtime_root
        self.path = guarded_child(runtime_root, "sending-policy-config.json")

    def read(self) -> dict[str, Any]:
        if not self.path.is_file():
            return default_sending_policy()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or raw.get("schema") != 1:
                return default_sending_policy()
            data = raw.get("policy") if isinstance(raw.get("policy"), dict) else raw
            return validate_sending_policy(data)
        except (OSError, ValueError, TypeError):
            return default_sending_policy()

    def save(self, payload: dict[str, Any]) -> dict[str, Any]:
        validated = validate_sending_policy(payload)
        _atomic_write_json(self.path, "sending-policy-config", {"schema": 1, "policy": validated})
        return validated

    def reset(self) -> dict[str, Any]:
        self.path.unlink(missing_ok=True)
        return default_sending_policy()


def evaluate_send_window(policy: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    """Check whether current local wall-clock time falls inside any allowed send window."""
    if not policy.get("window_enabled", True):
        return {
            "allowed": True,
            "window_enabled": False,
            "active_window": None,
            "next_window_text": "",
            "message": "发送时间窗口限制已关闭，当前可发送。",
        }
    current = now if now is not None else datetime.now()
    hhmm = current.strftime("%H:%M")
    windows = sorted(policy.get("send_windows") or [], key=lambda win: (win["start"], win["end"]))
    for win in windows:
        if win["start"] <= hhmm < win["end"]:
            return {
                "allowed": True,
                "window_enabled": True,
                "active_window": {"start": win["start"], "end": win["end"]},
                "next_window_text": "",
                "message": f"当前位于允许发送时段（{win['start']}–{win['end']}）内。",
            }
    upcoming = next((win for win in windows if win["start"] > hhmm), None)
    if upcoming is not None:
        next_text = f"{upcoming['start']}–{upcoming['end']}"
    elif windows:
        next_text = f"明日 {windows[0]['start']}–{windows[0]['end']}"
    else:
        next_text = "未配置"
    return {
        "allowed": False,
        "window_enabled": True,
        "active_window": None,
        "next_window_text": next_text,
        "message": f"当前不在允许发送时段内，下一可用时段：{next_text}。",
    }


def sample_browse_dwell(policy: dict[str, Any], *, rng: random.Random | None = None) -> float:
    """Sample pre-contact job browsing dwell duration in seconds."""
    lo = int(policy.get("browse_min_seconds", 8))
    hi = int(policy.get("browse_max_seconds", 15))
    if hi <= 0:
        return 0.0
    lo = max(0, min(lo, hi))
    generator = rng or random
    return float(generator.uniform(lo, hi))


def sample_batch_interval(policy: dict[str, Any], *, rng: random.Random | None = None) -> float:
    """Sample Gaussian-distributed inter-task wait clamped within [min, max]."""
    lo = int(policy.get("interval_min_seconds", 10))
    mean = int(policy.get("interval_mean_seconds", 18))
    hi = int(policy.get("interval_max_seconds", 25))
    generator = rng or random
    sigma = max((hi - lo) / 4.0, 1.0)
    raw = generator.gauss(mean, sigma)
    return max(float(lo), min(float(hi), float(raw)))


def read_platform_activity_today(
    db_path: Path,
    *,
    platform: str = "boss",
    clock=None,
    daily_send_limit: int | None = None,
) -> dict[str, Any]:
    """Read today's interaction counts, per-platform limits, and warning thresholds from SQLite."""
    adapter = default_registry().get(platform)
    platform_key = adapter.platform
    supports_sending = bool(adapter.capabilities.get("can_send_via_connector"))
    day = quota_date(clock)
    with closing(connect(db_path)) as cx:
        list_used = int(
            cx.execute(
                "SELECT count(*) FROM collection_batches b JOIN collection_tasks t ON t.id=b.task_id WHERE t.platform=? AND b.quota_date=?",
                (platform_key, day),
            ).fetchone()[0]
        )
        detail_used = int(
            cx.execute(
                "SELECT count(*) FROM collection_detail_attempts a JOIN collection_tasks t ON t.id=a.task_id WHERE t.platform=? AND a.quota_date=?",
                (platform_key, day),
            ).fetchone()[0]
        )
        jobs_added_today = int(
            cx.execute(
                "SELECT count(*) FROM jobs WHERE platform=? AND substr(created_at, 1, 10)=?",
                (platform_key, day),
            ).fetchone()[0]
        )
        if supports_sending:
            sent_today = int(
                cx.execute(
                    "SELECT count(*) FROM send_tasks WHERE status='sent' AND substr(COALESCE(finished_at, updated_at), 1, 10)=?",
                    (day,),
                ).fetchone()[0]
            )
        else:
            sent_today = 0
        list_limit, detail_limit = _read_collection_limits(cx, platform=platform_key)

    if supports_sending:
        sent_limit = (
            daily_send_limit
            if isinstance(daily_send_limit, int) and not isinstance(daily_send_limit, bool) and daily_send_limit > 0
            else DEFAULT_DAILY_SEND_LIMIT
        )
        sent_level = _warning_level(sent_today, sent_limit)
    else:
        sent_limit = 0
        sent_level = "normal"

    return {
        "platform": platform_key,
        "display_name": adapter.display_name,
        "supports_sending": supports_sending,
        "date": day,
        "list_used": list_used,
        "list_limit": list_limit,
        "list_level": _warning_level(list_used, list_limit),
        "detail_used": detail_used,
        "detail_limit": detail_limit,
        "detail_level": _warning_level(detail_used, detail_limit),
        "jobs_added_today": jobs_added_today,
        "sent_today": sent_today,
        "sent_limit": sent_limit,
        "sent_level": sent_level,
    }


def read_boss_activity_today(
    db_path: Path,
    *,
    clock=None,
    daily_send_limit: int | None = None,
) -> dict[str, Any]:
    """Read today's BOSS interaction counts and warning thresholds from SQLite."""
    summary = read_platform_activity_today(
        db_path,
        platform="boss",
        clock=clock,
        daily_send_limit=daily_send_limit,
    )
    summary.pop("platform", None)
    summary.pop("display_name", None)
    summary.pop("supports_sending", None)
    return summary
