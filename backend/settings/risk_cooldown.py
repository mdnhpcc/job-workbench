"""Cross-module shared BOSS risk cooldown store persisted under runtime_root."""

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


def _atomic_write_json(path: Path, body: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.parent / f"boss-risk-cooldown.{uuid.uuid4().hex}.tmp"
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
    """Thread-safe, atomically persisted shared cooldown lock across collection, sending, and monitoring."""

    def __init__(self, runtime_root: Path, *, default_minutes: int = 15):
        self.runtime_root = Path(runtime_root)
        self.default_minutes = max(1, int(default_minutes))
        self.path = guarded_child(self.runtime_root, "boss-risk-cooldown.json")
        self._lock = threading.Lock()

    @staticmethod
    def format_block_message(state: dict[str, Any]) -> str:
        """Build a concise Chinese warning message for an active cooldown state."""
        module_raw = str(state.get("module") or "").strip()
        reason_raw = str(state.get("reason_code") or "").strip()
        module_label = _MODULE_LABELS.get(module_raw, module_raw or "BOSS 交互")
        reason_label = _REASON_LABELS.get(reason_raw, reason_raw or "风控安全信号")
        remaining_minutes = int(state.get("remaining_minutes") or 0)
        if remaining_minutes <= 0:
            remaining_seconds = int(state.get("remaining_seconds") or 0)
            remaining_minutes = max(1, int(math.ceil(remaining_seconds / 60))) if remaining_seconds > 0 else 1
        return (
            f"账号风控冷却中（来源：{module_label}，原因：{reason_label}），"
            f"剩余约 {remaining_minutes} 分钟。请先在浏览器确认账号安全，待冷却结束或点击顶部「解除冷却」后再试。"
        )

    def _build_status_from_record(self, record: dict[str, Any], now: datetime) -> dict[str, Any]:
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
        state["message"] = stored_message or self.format_block_message(state)
        return state

    def trigger(
        self,
        module: str,
        reason_code: str,
        *,
        minutes: int | None = None,
        message: str = "",
        clock: Callable[[], datetime] | None = None,
    ) -> dict[str, Any]:
        """Activate or extend the shared risk cooldown window and persist atomically."""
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
            _atomic_write_json(self.path, record)
            return self._build_status_from_record(record, now)

    def status(self, *, clock: Callable[[], datetime] | None = None) -> dict[str, Any]:
        """Read current cooldown state; returns inactive state when absent, expired, or corrupt."""
        now = _now_shanghai(clock)
        with self._lock:
            if not self.path.is_file():
                return _inactive_state()
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                return _inactive_state()
            if not isinstance(raw, dict) or raw.get("schema") != 1:
                return _inactive_state()
            return self._build_status_from_record(raw, now)

    def clear(self, *, clock: Callable[[], datetime] | None = None) -> dict[str, Any]:
        """Manually clear any active cooldown window."""
        del clock
        with self._lock:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass
            return _inactive_state()
