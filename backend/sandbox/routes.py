"""FastAPI routes for the isolated «林清远» experience sandbox."""

from __future__ import annotations

from fastapi import APIRouter, Request

from backend.local_security import ApiProblem


router = APIRouter(prefix="/api/sandbox", tags=["sandbox"])


def _manager(request: Request):
    manager = getattr(request.app.state, "sandbox_manager", None)
    if manager is None:
        raise ApiProblem("SANDBOX_UNAVAILABLE", "体验沙盒服务未初始化。", 500)
    return manager


@router.get("/status")
def sandbox_status(request: Request):
    return _manager(request).status()


@router.post("/enter")
def sandbox_enter(request: Request):
    return _manager(request).enter()


@router.post("/reset")
def sandbox_reset(request: Request):
    return _manager(request).reset()


@router.post("/exit")
def sandbox_exit(request: Request):
    return _manager(request).exit()
