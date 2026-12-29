from __future__ import annotations

import re
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from backend.materials.themes import RESUME_THEME_IDS
from backend.profiles.routes import router as profiles_router
from backend.settings.workspace_prefs import ResumeDefaultsStore
from tests.support.review_fixtures import facts

FORBIDDEN_RESOURCE_RE = re.compile(
    r"(?:\b(?:src|href)\s*=|@import\b|\burl\s*\(|<\s*(?:script|iframe|object|embed)\b)",
    re.I,
)


def _build_client(tmp_path: Path) -> tuple[TestClient, ResumeDefaultsStore]:
    store = ResumeDefaultsStore(tmp_path)
    app = FastAPI()
    app.state.resume_defaults_store = store
    app.include_router(profiles_router)
    return TestClient(app), store


def test_master_preview_uses_saved_default_and_preserves_classic_blue_default_css(tmp_path: Path):
    client, store = _build_client(tmp_path)
    payload = facts().model_dump(mode="json")

    # Unsaved defaults preserve exact legacy classic-blue preview CSS
    resp_default = client.post("/api/candidate/facts/preview", json={"payload": payload})
    assert resp_default.status_code == 200
    body_default = resp_default.json()
    assert body_default["theme_id"] == "classic-blue"
    assert ":root{--body-size:12.6px;--body-leading:1.42;--page-margin:14mm}" in body_default["html"]
    assert FORBIDDEN_RESOURCE_RE.search(body_default["html"]) is None

    # Save non-default theme & layout -> preview without theme_id automatically inherits
    store.save(theme_id="modern-slate", font_size_px=13.0, line_height=1.50, page_margin_mm=15)
    resp_saved = client.post("/api/candidate/facts/preview", json={"payload": payload})
    assert resp_saved.status_code == 200
    body_saved = resp_saved.json()
    assert body_saved["theme_id"] == "modern-slate"
    assert 'content="modern-slate"' in body_saved["html"]
    assert "--page-margin:15mm" in body_saved["html"]
    assert "#1f4e79" not in body_saved["html"]
    assert FORBIDDEN_RESOURCE_RE.search(body_saved["html"]) is None


@pytest.mark.parametrize("theme_id", RESUME_THEME_IDS)
def test_master_preview_explicit_theme_id_returns_offline_safe_html(tmp_path: Path, theme_id: str):
    client, store = _build_client(tmp_path)
    store.save(theme_id="ink-compact", font_size_px=12.4, line_height=1.40, page_margin_mm=12)
    payload = facts().model_dump(mode="json")

    resp = client.post("/api/candidate/facts/preview", json={"payload": payload, "theme_id": theme_id})
    assert resp.status_code == 200
    body = resp.json()
    assert body["theme_id"] == theme_id
    html = body["html"]
    assert "{{RESUME_BODY}}" not in html
    assert "{{LAYOUT_CSS}}" not in html
    assert FORBIDDEN_RESOURCE_RE.search(html) is None
    if theme_id == "classic-blue":
        assert 'content="visual-master-v2"' in html
    else:
        assert f'content="{theme_id}"' in html
        assert "#1f4e79" not in html


def test_master_preview_rejects_invalid_theme_id_with_422(tmp_path: Path):
    client, _ = _build_client(tmp_path)
    payload = facts().model_dump(mode="json")
    resp = client.post("/api/candidate/facts/preview", json={"payload": payload, "theme_id": "invalid-theme"})
    assert resp.status_code == 422
