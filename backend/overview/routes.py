"""FastAPI routes for the read-only workspace overview summary."""

from __future__ import annotations

from fastapi import APIRouter, Request

from backend.overview.service import build_overview_summary

router = APIRouter(prefix="/api/overview", tags=["overview"])


@router.get("/summary")
def overview_summary(request: Request):
    """Return read-only overview readiness, funnel, BOSS activity, and reply summary."""
    return build_overview_summary(
        db_path=request.app.state.runtime_config.database_path,
        key_store=request.app.state.key_store,
        chrome_cdp_store=request.app.state.chrome_cdp_store,
        sending_policy_store=getattr(request.app.state, "sending_policy_store", None),
        chat_monitor_service=request.app.state.chat_monitor_service,
        adapter_mode=request.app.state.adapter_mode,
        company_blacklist_store=getattr(request.app.state, "company_blacklist_store", None),
    )
