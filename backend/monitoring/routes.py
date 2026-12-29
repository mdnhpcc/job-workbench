"""FastAPI routes for BOSS chat reply monitoring policy and manual/automatic scans."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from backend.local_security import ApiProblem
from backend.monitoring.boss_chat_scanner import ChatScanError, ChatScanSafetyStop
from backend.sandbox.manager import SANDBOX_EXTERNAL_ACTION_BLOCKED_MONITORING


router = APIRouter(prefix="/api/monitoring", tags=["monitoring"])

_CONFLICT_SCAN_ERRORS = frozenset(
    {
        "CONNECTOR_DISABLED",
        "DAILY_SCAN_LIMIT_REACHED",
        "EXECUTION_ACTIVE",
        "MONITOR_MODE_DISABLED",
        "INVALID_CDP_URL",
        "RISK_COOLDOWN_ACTIVE",
    }
)


def _service(request: Request):
    return request.app.state.chat_monitor_service


def _call(action):
    try:
        return action()
    except ValueError as exc:
        detail = str(exc)
        message = detail.split(":", 1)[1].strip() if ":" in detail else "聊天回复监测策略参数无效。"
        raise ApiProblem("INVALID_CHAT_MONITOR_POLICY", message, 422) from exc
    except ChatScanSafetyStop as exc:
        raise ApiProblem(exc.code, exc.message, 409) from exc
    except ChatScanError as exc:
        status = 409 if exc.code in _CONFLICT_SCAN_ERRORS else 502
        raise ApiProblem(exc.code, exc.message, status) from exc


@router.get("/chat-policy")
def get_chat_policy(request: Request):
    return _call(lambda: _service(request).get_policy())


@router.put("/chat-policy")
def save_chat_policy(body: dict[str, Any], request: Request):
    return _call(lambda: _service(request).save_policy(body))


@router.post("/chat-policy/reset")
def reset_chat_policy(request: Request):
    return _call(lambda: _service(request).reset_policy())


@router.get("/chat-replies")
def get_chat_replies(request: Request):
    return _call(lambda: _service(request).get_replies())


@router.post("/chat-replies/scan")
def scan_chat_replies(request: Request):
    if bool(getattr(request.app.state, "sandbox_active", False)):
        raise ApiProblem("SANDBOX_EXTERNAL_ACTION_BLOCKED", SANDBOX_EXTERNAL_ACTION_BLOCKED_MONITORING, 409)
    return _call(lambda: _service(request).scan_now(trigger="manual"))
