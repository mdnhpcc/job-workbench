"""Cross-module per-platform risk cooldown store persisted under runtime_root."""

from __future__ import annotations

import json
import math
import os
import threading
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend.runtime_paths import guarded_child

_SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")

COOLDOWN_PLATFORMS: frozenset[str] = frozenset({"boss", "liepin", "51job", "zhilian"})
_PLATFORM_FILES: dict[str, str] = {
    "boss": "boss-risk-cooldown.json",
    "liepin": "liepin-risk-cooldown.json",
    "51job": "51job-risk-cooldown.json",
    "zhilian": "zhilian-risk-cooldown.json",
}
_PLATFORM_LABELS: dict[str, str] = {
    "boss": "BOSS",
    "liepin": "猎聘",
    "51job": "前程无忧",
    "zhilian": "智联招聘",
}


def normalize_cooldown_platform(platform: str | None) -> str:
    """Validate and normalize cooldown platform code (defaulting None/empty to 'boss')."""
    if platform is None:
        return "boss"
    cleaned = str(platform).strip().lower()
    if not cleaned:
        return "boss"
    if cleaned not in COOLDOWN_PLATFORMS:
        raise ValueError(f"UNSUPPORTED_COOLDOWN_PLATFORM:{platform}")
    return cleaned

_MODULE_LABELS: dict[str, str] = {
    "collection": "岗位采集",
    "sending": "投递发送",
    "monitoring": "回复监测",
}

_REASON_LABELS: dict[str, str] = {
    "captcha": "验证码/安全验证",
    "safety_captcha": "验证码/安全验证",
    "verification_unconfirmed": "待确认安全验证",
    "safety_verification_unconfirmed": "待确认安全验证",
    "rate_limit": "平台访问频率限制",
    "safety_rate_limit": "平台访问频率限制",
    "login_required": "BOSS 登录态失效",
    "safety_login_required": "BOSS 登录态失效",
    "account_abnormal": "账号异常或受限",
    "safety_account_abnormal": "账号异常或受限",
    "daily_limit": "平台当日交互上限",
    "safety_daily_limit": "平台当日交互上限",
    "PRESET_GREETING_POPUP_BLOCKED": "自动打招呼弹窗",
}


def _now_shanghai(clock: Callable[[], datetime] | None = None) -> datetime:
    current = clock() if clock is not None else datetime.now(_SHANGHAI)
    if current.tzinfo is None:
        current = current.replace(tzinfo=_SHANGHAI)
    return current.astimezone(_SHANGHAI)


def _atomic_write_json(path: Path, body: dict[str, Any], *, prefix: str = "boss-risk-cooldown") -> None:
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


def _inactive_state() -> dict[str, Any]:
    return {
        "active": False,
        "remaining_seconds": 0,
        "remaining_minutes": 0,
        "module": "",
        "reason_code": "",
        "triggered_at": "",
        "expires_at": "",
        "message": "",
    }


class RiskCooldownStore:
    """Thread-safe, atomically persisted per-platform cooldown lock across collection, sending, and monitoring."""

    def __init__(self, runtime_root: Path, *, default_minutes: int = 15):
        self.runtime_root = Path(runtime_root)
        self.default_minutes = max(1, int(default_minutes))
        self.path = self.path_for("boss")
        self._lock = threading.Lock()

    def path_for(self, platform: str = "boss") -> Path:
        key = normalize_cooldown_platform(platform)
        return guarded_child(self.runtime_root, _PLATFORM_FILES[key])

    @staticmethod
    def format_block_message(state: dict[str, Any], *, platform: str = "boss") -> str:
        """Build a concise Chinese warning message for an active cooldown state."""
        key = normalize_cooldown_platform(platform)
        module_raw = str(state.get("module") or "").strip()
        reason_raw = str(state.get("reason_code") or "").strip()
        module_label = _MODULE_LABELS.get(module_raw, module_raw or f"{_PLATFORM_LABELS[key]} 交互")
        if key != "boss" and reason_raw in {"login_required", "safety_login_required"}:
            reason_label = f"{_PLATFORM_LABELS[key]}登录态失效"
        else:
            reason_label = _REASON_LABELS.get(reason_raw, reason_raw or "风控安全信号")
        remaining_minutes = int(state.get("remaining_minutes") or 0)
        if remaining_minutes <= 0:
            remaining_seconds = int(state.get("remaining_seconds") or 0)
            remaining_minutes = max(1, int(math.ceil(remaining_seconds / 60))) if remaining_seconds > 0 else 1
        prefix = "账号风控冷却中" if key == "boss" else f"{_PLATFORM_LABELS[key]}账号风控冷却中"
        return (
            f"{prefix}（来源：{module_label}，原因：{reason_label}），"
            f"剩余约 {remaining_minutes} 分钟。请先在浏览器确认账号安全，待冷却结束或点击顶部「解除冷却」后再试。"
        )

    def _build_status_from_record(self, record: dict[str, Any], now: datetime, *, platform: str = "boss") -> dict[str, Any]:
        expires_raw = str(record.get("expires_at") or "").strip()
        if not expires_raw:
            return _inactive_state()
        try:
            expires_dt = datetime.fromisoformat(expires_raw)
        except ValueError:
            return _inactive_state()
        if expires_dt.tzinfo is None:
            expires_dt = expires_dt.replace(tzinfo=_SHANGHAI)
        delta_seconds = (expires_dt.astimezone(_SHANGHAI) - now).total_seconds()
        if delta_seconds <= 0:
            return _inactive_state()
        remaining_seconds = max(1, int(math.ceil(delta_seconds)))
        remaining_minutes = max(1, int(math.ceil(remaining_seconds / 60)))
        state = {
            "active": True,
            "remaining_seconds": remaining_seconds,
            "remaining_minutes": remaining_minutes,
            "module": str(record.get("module") or "").strip(),
            "reason_code": str(record.get("reason_code") or "").strip(),
            "triggered_at": str(record.get("triggered_at") or "").strip(),
            "expires_at": expires_raw,
            "message": "",
        }
        stored_message = str(record.get("message") or "").strip()
        state["message"] = stored_message or self.format_block_message(state, platform=platform)
        return state

    def trigger(
        self,
        module: str,
        reason_code: str,
        *,
        platform: str = "boss",
        minutes: int | None = None,
        message: str = "",
        clock: Callable[[], datetime] | None = None,
    ) -> dict[str, Any]:
        """Activate or extend the platform risk cooldown window and persist atomically."""
        key = normalize_cooldown_platform(platform)
        target_path = self.path_for(key)
        duration_minutes = max(1, int(minutes if minutes is not None else self.default_minutes))
        now = _now_shanghai(clock)
        expires = now + timedelta(minutes=duration_minutes)
        record = {
            "schema": 1,
            "module": str(module or "").strip()[:40],
            "reason_code": str(reason_code or "").strip()[:80],
            "triggered_at": now.isoformat(),
            "expires_at": expires.isoformat(),
            "message": str(message or "").strip()[:300],
        }
        with self._lock:
            _atomic_write_json(target_path, record, prefix=f"{key}-risk-cooldown")
            return self._build_status_from_record(record, now, platform=key)

    def status(self, *, platform: str = "boss", clock: Callable[[], datetime] | None = None) -> dict[str, Any]:
        """Read current platform cooldown state; returns inactive state when absent, expired, or corrupt."""
        key = normalize_cooldown_platform(platform)
        target_path = self.path_for(key)
        now = _now_shanghai(clock)
        with self._lock:
            if not target_path.is_file():
                return _inactive_state()
            try:
                raw = json.loads(target_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                return _inactive_state()
            if not isinstance(raw, dict) or raw.get("schema") != 1:
                return _inactive_state()
            return self._build_status_from_record(raw, now, platform=key)

    def clear(self, *, platform: str = "boss", clock: Callable[[], datetime] | None = None) -> dict[str, Any]:
        """Manually clear any active cooldown window for the specified platform."""
        del clock
        key = normalize_cooldown_platform(platform)
        target_path = self.path_for(key)
        with self._lock:
            try:
                target_path.unlink(missing_ok=True)
            except OSError:
                pass
            return _inactive_state()
