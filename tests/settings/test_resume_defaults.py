from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from backend.local_security import ApiProblem, problem_response
from backend.materials.repository import MaterialRepository
from backend.settings.routes import router as settings_router
from backend.settings.workspace_prefs import ResumeDefaultsStore
from tests.support.material_fixtures import stage5_database


def _build_app(tmp_path: Path) -> tuple[FastAPI, ResumeDefaultsStore]:
    store = ResumeDefaultsStore(tmp_path)
    app = FastAPI()
    app.state.runtime_config = SimpleNamespace(runtime_root=tmp_path)
    app.state.resume_defaults_store = store
    app.include_router(settings_router)

    @app.exception_handler(ApiProblem)
    async def api_problem_handler(_, exc: ApiProblem):
        return problem_response(exc.code, exc.message, exc.status)

    return app, store


def test_resume_defaults_store_crud_validation_and_corruption_fallback(tmp_path: Path):
    store = ResumeDefaultsStore(tmp_path)
    assert store.read() == {
        "theme_id": "classic-blue",
        "font_size_px": 12.0,
        "line_height": 1.42,
        "page_margin_mm": 11,
        "source": "default",
        "updated_at": "",
    }
    assert store.to_material_layout() == {
        "font_size_px": 12.0,
        "line_height": 1.42,
        "page_margin_mm": 11,
    }

    saved = store.save(theme_id="modern-slate", font_size_px=12.64, line_height=1.484, page_margin_mm=13)
    assert saved["theme_id"] == "modern-slate"
    assert saved["font_size_px"] == 12.6
    assert saved["line_height"] == 1.48
    assert saved["page_margin_mm"] == 13
    assert saved["source"] == "saved"
    assert saved["updated_at"]
    assert store.to_material_layout() == {
        "theme_id": "modern-slate",
        "font_size_px": 12.6,
        "line_height": 1.48,
        "page_margin_mm": 13,
    }

    # Saving classic-blue omits redundant theme_id in material layout
    store.save(theme_id="classic-blue", font_size_px=13.0, line_height=1.5, page_margin_mm=14)
    assert store.to_material_layout() == {
        "font_size_px": 13.0,
        "line_height": 1.5,
        "page_margin_mm": 14,
    }

    # Validation rejects blank/invalid theme and out-of-range/bool layout values
    with pytest.raises(ValueError, match="INVALID_RESUME_THEME"):
        store.save(theme_id="   ", font_size_px=12.0, line_height=1.42, page_margin_mm=11)
    with pytest.raises(ValueError, match="INVALID_RESUME_THEME"):
        store.save(theme_id="unknown", font_size_px=12.0, line_height=1.42, page_margin_mm=11)
    with pytest.raises(ValueError, match="INVALID_RESUME_DEFAULTS"):
        store.save(theme_id="ink-compact", font_size_px=10.5, line_height=1.42, page_margin_mm=11)
    with pytest.raises(ValueError, match="INVALID_RESUME_DEFAULTS"):
        store.save(theme_id="ink-compact", font_size_px=12.0, line_height=1.80, page_margin_mm=11)
    with pytest.raises(ValueError, match="INVALID_RESUME_DEFAULTS"):
        store.save(theme_id="ink-compact", font_size_px=12.0, line_height=1.42, page_margin_mm=25)
    with pytest.raises(ValueError, match="INVALID_RESUME_DEFAULTS"):
        store.save(theme_id="ink-compact", font_size_px=True, line_height=1.42, page_margin_mm=11)  # type: ignore[arg-type]

    # Corrupted JSON falls back cleanly to default
    store.path.write_text("{corrupt json", encoding="utf-8")
    assert store.read()["source"] == "default"
    assert store.read()["theme_id"] == "classic-blue"

    # Reset deletes file and restores defaults
    store.save(theme_id="executive-pine", font_size_px=13.4, line_height=1.52, page_margin_mm=16)
    assert store.path.is_file()
    reset = store.reset()
    assert not store.path.exists()
    assert reset["source"] == "default"
    assert reset["theme_id"] == "classic-blue"


def test_resume_defaults_api_routes_roundtrip_and_422(tmp_path: Path):
    app, _ = _build_app(tmp_path)
    client = TestClient(app)

    r_get = client.get("/api/settings/resume-defaults")
    assert r_get.status_code == 200
    assert r_get.json()["source"] == "default"
    assert r_get.json()["theme_id"] == "classic-blue"

    r_put = client.put(
        "/api/settings/resume-defaults",
        json={"theme_id": "executive-pine", "font_size_px": 13.4, "line_height": 1.52, "page_margin_mm": 16},
    )
    assert r_put.status_code == 200
    body = r_put.json()
    assert body["source"] == "saved"
    assert body["theme_id"] == "executive-pine"
    assert body["page_margin_mm"] == 16

    # Persistence across fresh store instance
    reloaded = ResumeDefaultsStore(tmp_path).read()
    assert reloaded["theme_id"] == "executive-pine"
    assert reloaded["source"] == "saved"

    # Out-of-range and invalid theme return 422
    r_bad_theme = client.put(
        "/api/settings/resume-defaults",
        json={"theme_id": "   ", "font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11},
    )
    assert r_bad_theme.status_code == 422
    assert r_bad_theme.json()["error"]["code"] == "INVALID_RESUME_THEME"

    r_bad_font = client.put(
        "/api/settings/resume-defaults",
        json={"theme_id": "ink-compact", "font_size_px": 18.0, "line_height": 1.42, "page_margin_mm": 11},
    )
    assert r_bad_font.status_code == 422
    assert r_bad_font.json()["error"]["code"] == "INVALID_RESUME_DEFAULTS"

    r_reset = client.post("/api/settings/resume-defaults/reset")
    assert r_reset.status_code == 200
    assert r_reset.json()["source"] == "default"
    assert r_reset.json()["theme_id"] == "classic-blue"


def test_material_repository_inherits_resume_defaults_without_touching_greeting_or_explicit_layout(tmp_path: Path):
    db_path, jobs = stage5_database(tmp_path, 3)
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    store = ResumeDefaultsStore(runtime_dir)
    store.save(theme_id="modern-slate", font_size_px=12.8, line_height=1.46, page_margin_mm=13)
    repo = MaterialRepository(db_path, default_layout_provider=store.to_material_layout)

    # Single request inherits non-default theme and layout
    single = repo.create_request(jobs[0], None, "", request_kind="both")
    assert single["layout"] == {
        "theme_id": "modern-slate",
        "font_size_px": 12.8,
        "line_height": 1.46,
        "page_margin_mm": 13,
    }

    # Explicit layout (e.g. local_reflow) is never overwritten
    explicit = {"font_size_px": 11.4, "line_height": 1.28, "page_margin_mm": 9, "theme_id": "ink-compact"}
    reflow_req = repo.create_request(jobs[1], None, "", mode="local_reflow", request_kind="resume", layout=explicit)
    assert reflow_req["layout"] == explicit

    # Greeting-only request keeps default 3-key layout
    greeting_req = repo.create_request(jobs[2], None, "", request_kind="greeting")
    assert greeting_req["layout"] == {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11}

    # Switching saved default to classic-blue omits redundant theme_id in batch requests
    db_path2, jobs2 = stage5_database(tmp_path / "batch", 2)
    store.save(theme_id="classic-blue", font_size_px=13.2, line_height=1.50, page_margin_mm=15)
    repo2 = MaterialRepository(db_path2, default_layout_provider=store.to_material_layout)
    batch = repo2.create_requests_atomic(jobs2, "", request_kind="resume")
    assert len(batch) == 2
    for req in batch:
        assert req["layout"] == {"font_size_px": 13.2, "line_height": 1.50, "page_margin_mm": 15}
        assert "theme_id" not in req["layout"]
