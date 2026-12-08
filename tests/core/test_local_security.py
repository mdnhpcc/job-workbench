from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app import app, security
from backend.local_security import LocalSecurityMiddleware


def _clear_key_rate_limit() -> None:
    layer = getattr(app, "middleware_stack", None)
    while layer is not None:
        if isinstance(layer, LocalSecurityMiddleware):
            layer.key_attempts.clear()
        layer = getattr(layer, "app", None)


def test_host_origin_content_type_and_token_are_enforced():
    with TestClient(app, base_url="http://testserver") as client:
        evil_host = client.get("/health", headers={"host": "evil.invalid"})
        assert evil_host.status_code == 403
        assert "access-control-allow-origin" not in evil_host.headers

        evil_host_allowed_origin = client.get("/health", headers={"host": "evil.invalid", "origin": "http://127.0.0.1:5173"})
        assert evil_host_allowed_origin.status_code == 403

        evil_origin = client.get("/api/session", headers={"origin": "https://evil.invalid"})
        assert evil_origin.status_code == 403
        assert "access-control-allow-origin" not in evil_origin.headers

        bad_ct = client.post(
            "/api/candidate/import-intents",
            content="{}",
            headers={"content-type": "text/plain", "origin": "http://127.0.0.1:5173"},
        )
        assert bad_ct.status_code == 415
        assert bad_ct.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"

        denied = client.post(
            "/api/candidate/import-intents",
            json={"filename": "x.md", "size": 1},
            headers={"origin": "http://127.0.0.1:5173"},
        )
        assert denied.status_code == 403 and denied.json()["error"]["code"] == "REQUEST_FORBIDDEN"
        assert denied.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"

        allowed = client.post(
            "/api/candidate/import-intents",
            json={"filename": "x.md", "size": 1},
            headers={"x-session-token": security.session_token, "origin": "http://testserver"},
        )
        assert allowed.status_code == 200
        assert allowed.headers.get("access-control-allow-origin") == "http://testserver"


def test_key_rate_limit_is_stable_and_does_not_echo_input():
    secret = "sk-rate-limit-secret-9999"
    headers = {"x-session-token": security.session_token, "origin": "http://testserver"}
    _clear_key_rate_limit()
    try:
        with TestClient(app, base_url="http://testserver") as client:
            responses = [client.put("/api/settings/api-key", json={"api_key": ""}, headers=headers) for _ in range(11)]
        assert responses[-1].status_code == 429
        assert responses[-1].json()["error"]["code"] == "RATE_LIMITED"
        assert secret not in "".join(response.text for response in responses)
    finally:
        _clear_key_rate_limit()
