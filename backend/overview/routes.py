"""FastAPI routes for the read-only workspace overview summary and diagnostics."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Query, Request

from backend.overview.diagnostics import build_overview_diagnostics
from backend.overview.service import build_overview_summary

router = APIRouter(prefix="/api/overview", tags=["overview"])


@router.get("/summary")
def overview_summary(request: Request):
    """Return read-only overview readiness, funnel, BOSS activity, and reply summary."""
    db_path = getattr(request.app.state, "active_database_path", request.app.state.runtime_config.database_path)
    return build_overview_summary(
        db_path=db_path,
        key_store=request.app.state.key_store,
        chrome_cdp_store=request.app.state.chrome_cdp_store,
        sending_policy_store=getattr(request.app.state, "sending_policy_store", None),
        chat_monitor_service=request.app.state.chat_monitor_service,
        adapter_mode=request.app.state.adapter_mode,
        company_blacklist_store=getattr(request.app.state, "company_blacklist_store", None),
        workspace_mode_store=getattr(request.app.state, "workspace_mode_store", None),
        usage_repository=getattr(request.app.state, "usage_repository", None),
        sandbox_active=bool(getattr(request.app.state, "sandbox_active", False)),
    )


@router.get("/diagnostics")
def overview_diagnostics(
    request: Request,
    min_score: int = Query(default=80, ge=0, le=100),
    stale_days: int = Query(default=5, ge=1, le=90),
    gap_scope: Literal["all_screened", "high_score_rejected", "passed"] = Query(default="all_screened"),
):
    """Return read-only funnel conversion, high-score rejection, and hard-gap diagnostics."""
    db_path = getattr(request.app.state, "active_database_path", request.app.state.runtime_config.database_path)
    return build_overview_diagnostics(
        db_path=db_path,
        company_blacklist_store=getattr(request.app.state, "company_blacklist_store", None),
        min_score=min_score,
        stale_days=stale_days,
        gap_scope=gap_scope,
    )
