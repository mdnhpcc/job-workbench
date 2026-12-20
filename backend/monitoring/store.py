"""Atomic JSON persistence for BOSS chat reply monitor policy and daily state."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from backend.collection.repository import quota_date
from backend.runtime_paths import guarded_child
from backend.settings.connectivity import _atomic_write_json


def default_chat_monitor_policy() -> dict[str, Any]:
    """Return default BOSS chat reply monitoring policy values."""
    return {
        "auto_enabled": False,
        "interval_minutes": 15,
        "daily_scan_limit": 40,
        "only_within_send_window": True,
        "auto_reject_enabled": True,
    }


def _require_bool(payload: dict[str, Any], key: str, label: str) -> bool:
    value = payload.get(key)
    if not isinstance(value, bool):
        raise ValueError(f"INVALID_CHAT_MONITOR_POLICY:{label}必须是布尔值。")
    return value


def _require_int_range(payload: dict[str, Any], key: str, lo: int, hi: int, label: str) -> int:
    value = payload.get(key)
    if type(value) is not int:
        raise ValueError(f"INVALID_CHAT_MONITOR_POLICY:{label}必须是整数。")
    if not (lo <= value <= hi):
        raise ValueError(f"INVALID_CHAT_MONITOR_POLICY:{label}必须在 {lo} 到 {hi} 之间。")
    return value


def validate_chat_monitor_policy(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a chat reply monitor policy payload."""
    if not isinstance(payload, dict):
        raise ValueError("INVALID_CHAT_MONITOR_POLICY:监测策略数据格式不正确。")
    auto_enabled = _require_bool(payload, "auto_enabled", "后台自动监测开关")
    interval_minutes = _require_int_range(payload, "interval_minutes", 5, 60, "自动监测间隔（分钟）")
    daily_scan_limit = _require_int_range(payload, "daily_scan_limit", 1, 200, "每日扫描上限")
    only_within_send_window = _require_bool(payload, "only_within_send_window", "仅在发送时间窗口内自动监测")
    if "auto_reject_enabled" not in payload:
        auto_reject_enabled = True
    else:
        auto_reject_enabled = _require_bool(payload, "auto_reject_enabled", "自动标记明确拒信开关")
    return {
        "auto_enabled": auto_enabled,
        "interval_minutes": interval_minutes,
        "daily_scan_limit": daily_scan_limit,
        "only_within_send_window": only_within_send_window,
        "auto_reject_enabled": auto_reject_enabled,
    }


class ChatMonitorPolicyStore:
    """Atomic JSON store for BOSS chat reply monitor policy."""

    def __init__(self, runtime_root: Path):
        self.runtime_root = runtime_root
        self.path = guarded_child(runtime_root, "chat-monitor-policy.json")

    def read(self) -> dict[str, Any]:
        """Load saved policy or return defaults when missing or corrupt."""
        if not self.path.is_file():
            return default_chat_monitor_policy()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or raw.get("schema") != 1:
                return default_chat_monitor_policy()
            data = raw.get("policy") if isinstance(raw.get("policy"), dict) else raw
            return validate_chat_monitor_policy(data)
        except (OSError, ValueError, TypeError):
            return default_chat_monitor_policy()

    def save(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Validate and atomically persist the monitor policy."""
        validated = validate_chat_monitor_policy(payload)
        _atomic_write_json(self.path, "chat-monitor-policy", {"schema": 1, "policy": validated})
        return validated

    def reset(self) -> dict[str, Any]:
        """Remove saved policy overrides and return default policy."""
        self.path.unlink(missing_ok=True)
        return default_chat_monitor_policy()

    def set_auto_enabled(self, enabled: bool) -> dict[str, Any]:
        """Toggle auto_enabled while preserving the remaining policy settings."""
        current = self.read()
        current["auto_enabled"] = bool(enabled)
        return self.save(current)


def _default_state(day: str) -> dict[str, Any]:
    return {
        "scan_date": day,
        "scans_today": 0,
        "last_scan_at": None,
        "last_scan_status": "never",
        "last_scan_summary": None,
        "last_error_code": "",
        "last_error_message": "",
        "safety_alert": "",
        "replies_by_job": {},
    }


class ChatMonitorStateStore:
    """Atomic JSON store for daily scan quota, safety state, and matched HR replies."""

    def __init__(self, runtime_root: Path):
        self.runtime_root = runtime_root
        self.path = guarded_child(runtime_root, "chat-monitor-state.json")

    def read(self, clock=None) -> dict[str, Any]:
        """Load state and roll over scans_today automatically when quota_date changes."""
        day = quota_date(clock)
        default = _default_state(day)
        if not self.path.is_file():
            return default
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or raw.get("schema") != 1:
                return default
            data = raw.get("state")
            if not isinstance(data, dict):
                return default
        except (OSError, ValueError, TypeError):
            return default

        replies = data.get("replies_by_job")
        replies_by_job = dict(replies) if isinstance(replies, dict) else {}
        stored_date = data.get("scan_date")
        stored_scans = data.get("scans_today")
        if stored_date != day:
            scans_today = 0
        else:
            scans_today = stored_scans if type(stored_scans) is int and stored_scans >= 0 else 0

        last_scan_at = data.get("last_scan_at")
        last_scan_status = data.get("last_scan_status")
        last_scan_summary = data.get("last_scan_summary")
        last_error_code = data.get("last_error_code")
        last_error_message = data.get("last_error_message")
        safety_alert = data.get("safety_alert")

        return {
            "scan_date": day,
            "scans_today": scans_today,
            "last_scan_at": last_scan_at if isinstance(last_scan_at, str) or last_scan_at is None else None,
            "last_scan_status": str(last_scan_status) if isinstance(last_scan_status, str) else "never",
            "last_scan_summary": dict(last_scan_summary) if isinstance(last_scan_summary, dict) else None,
            "last_error_code": str(last_error_code) if isinstance(last_error_code, str) else "",
            "last_error_message": str(last_error_message) if isinstance(last_error_message, str) else "",
            "safety_alert": str(safety_alert) if isinstance(safety_alert, str) else "",
            "replies_by_job": replies_by_job,
        }

    def save(self, state: dict[str, Any]) -> dict[str, Any]:
        """Atomically persist monitor state."""
        _atomic_write_json(self.path, "chat-monitor-state", {"schema": 1, "state": state})
        return state
