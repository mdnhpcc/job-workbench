from fastapi.testclient import TestClient

from backend.app import app


def test_health_is_local_foundation_only():
    response = TestClient(app).get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert "instance_id" in response.json()
    assert app.docs_url is None


def test_current_routes_keep_health_and_local_business_boundaries():
    paths = set(app.openapi()["paths"])
    assert {"/health", "/api/session", "/api/candidate/current"} <= paths
    assert all(path == "/health" or path.startswith("/api/") for path in paths)
    assert app.docs_url is None and app.redoc_url is None

