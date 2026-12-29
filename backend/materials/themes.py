"""Offline resume CSS theme registry; never alters candidate facts or selection policy."""
from __future__ import annotations

from typing import Any, Literal

ResumeThemeId = Literal["classic-blue", "ink-compact", "modern-slate", "executive-pine"]

DEFAULT_RESUME_THEME_ID: ResumeThemeId = "classic-blue"

RESUME_THEME_IDS: tuple[ResumeThemeId, ...] = (
    "classic-blue",
    "ink-compact",
    "modern-slate",
    "executive-pine",
)

RESUME_THEMES: dict[ResumeThemeId, dict[str, Any]] = {
    "classic-blue": {
        "id": "classic-blue",
        "label": "经典商务蓝",
        "template_filename": "resume_visual_master_v2.html",
        "engine": "visual-master-v2",
        "space_scale_factor": 1.0,
    },
    "ink-compact": {
        "id": "ink-compact",
        "label": "极简投行黑灰",
        "template_filename": "resume_theme_ink_compact.html",
        "engine": "css-theme-v1",
        "space_scale_factor": 0.92,
    },
    "modern-slate": {
        "id": "modern-slate",
        "label": "现代产研青灰",
        "template_filename": "resume_theme_modern_slate.html",
        "engine": "css-theme-v1",
        "space_scale_factor": 1.0,
    },
    "executive-pine": {
        "id": "executive-pine",
        "label": "雅致咨询墨绿",
        "template_filename": "resume_theme_executive_pine.html",
        "engine": "css-theme-v1",
        "space_scale_factor": 1.08,
    },
}


def resolve_theme_id(value: Any, *, strict: bool = False) -> ResumeThemeId:
    """Normalize a theme identifier, optionally rejecting unknown values."""
    if value is None:
        return DEFAULT_RESUME_THEME_ID
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            if strict:
                raise ValueError("INVALID_RESUME_THEME")
            return DEFAULT_RESUME_THEME_ID
        if cleaned in RESUME_THEMES:
            return cleaned  # type: ignore[return-value]
    if strict:
        raise ValueError("INVALID_RESUME_THEME")
    return DEFAULT_RESUME_THEME_ID


def get_theme_spec(theme_id: str | None) -> dict[str, Any]:
    """Return a copy of the registered theme specification."""
    return dict(RESUME_THEMES[resolve_theme_id(theme_id)])
