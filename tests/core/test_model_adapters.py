from __future__ import annotations

import json
from urllib.error import URLError

import pytest

from backend.model_provider import DeepSeekJSONProvider, ModelProviderError
from backend.materials.generator import DeepSeekMaterialAdapter, MaterialInvocation
from backend.reviews.reviewer import DeepSeekReviewer, ReviewInvocationError, ReviewRequest


def response(content: str = '{"ok":true}', finish: str = "stop") -> bytes:
    return json.dumps({"choices": [{"finish_reason": finish, "message": {"content": content}}]}).encode()


def test_fixed_request_shared_by_review_and_material_without_leaking_key():
    requests = []
    key = "private-test-key-1234"

    def transport(request, timeout):
        requests.append((request, timeout))
        return 200, response()

    provider = DeepSeekJSONProvider(lambda: key, transport)
    assert DeepSeekReviewer(provider).review(ReviewRequest("review system", "review user", {}, "correction")) == '{"ok":true}'
    assert DeepSeekMaterialAdapter(provider).generate(MaterialInvocation("material system", "material user", {})) == '{"ok":true}'
    assert len(requests) == 2
    for request, timeout in requests:
        body = json.loads(request.data)
        assert request.full_url == "https://api.deepseek.com/chat/completions"
        assert request.get_header("Authorization") == "Bearer " + key
        assert key not in request.data.decode()
        assert timeout == 120
        assert body["model"] == "deepseek-flash"
        assert body["response_format"] == {"type": "json_object"}
        assert body["thinking"] == {"type": "enabled"}
        assert body["reasoning_effort"] == "low"
        assert body["max_tokens"] == 24000
        assert body["stream"] is False
    assert requests[0][0].data.count(b"correction") == 1


@pytest.mark.parametrize(("transport", "code", "stop", "retryable"), [
    (lambda *_: (401, b"secret"), "MODEL_AUTH_FAILED", True, False),
    (lambda *_: (403, b"secret"), "MODEL_AUTH_FAILED", True, False),
    (lambda *_: (402, b"secret"), "MODEL_BALANCE_INSUFFICIENT", True, False),
    (lambda *_: (429, b"secret"), "MODEL_RATE_LIMITED", True, False),
    (lambda *_: (400, b"secret"), "MODEL_INVALID_REQUEST", True, False),
    (lambda *_: (422, b"secret"), "MODEL_INVALID_REQUEST", True, False),
    (lambda *_: (500, b"secret"), "MODEL_HTTP_FAILED", False, True),
    (lambda *_: (200, response(finish="length")), "MODEL_FINISH_LENGTH", False, True),
    (lambda *_: (200, response(finish="insufficient_system_resource")), "MODEL_INSUFFICIENT_RESOURCE", False, True),
    (lambda *_: (200, response(finish="content_filter")), "MODEL_CONTENT_FILTER", False, False),
    (lambda *_: (200, response(content="")), "MODEL_EMPTY_RESULT", False, True),
    (lambda *_: (200, response(content="not json")), "MODEL_BAD_JSON", False, False),
    (lambda *_: (200, b"bad"), "MODEL_BAD_JSON", False, False),
])
def test_stable_model_failures(transport, code, stop, retryable):
    provider = DeepSeekJSONProvider(lambda: "private-test-key", transport)
    with pytest.raises(ModelProviderError) as caught:
        provider.invoke("system", "user")
    assert caught.value.code == code
    assert caught.value.stop_batch is stop
    assert caught.value.retryable is retryable
    assert "private-test-key" not in str(caught.value)


def test_transport_failures_and_review_mapping():
    def offline(*_):
        raise URLError("private-test-key")

    provider = DeepSeekJSONProvider(lambda: "private-test-key", offline)
    with pytest.raises(ReviewInvocationError) as caught:
        DeepSeekReviewer(provider).review(ReviewRequest("s", "u", {}))
    assert str(caught.value) == "MODEL_CONNECTION_FAILED"
    with pytest.raises(ModelProviderError, match="MODEL_KEY_UNAVAILABLE"):
        DeepSeekJSONProvider(lambda: "", lambda *_: pytest.fail("must not call transport")).invoke("s", "u")
    with pytest.raises(ModelProviderError, match="MODEL_TIMEOUT"):
        DeepSeekJSONProvider(lambda: "private-test-key", lambda *_: (_ for _ in ()).throw(URLError(TimeoutError()))).invoke("s", "u")


def test_http_transport_reads_live_system_proxies_per_request(monkeypatch):
    from urllib.request import ProxyHandler, Request
    import backend.model_provider as mp

    proxy_sequence = [
        {"https": "http://127.0.0.1:7890"},
        {},
        {"https": "http://127.0.0.1:7891"},
    ]
    observed_proxies: list[dict[str, str]] = []

    class _FakeResp:
        status = 200

        def read(self) -> bytes:
            return b'{"ok":true}'

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _FakeOpener:
        def open(self, request, timeout=None):
            assert timeout == 30
            return _FakeResp()

    def fake_getproxies() -> dict[str, str]:
        return proxy_sequence.pop(0)

    def fake_build_opener(*handlers):
        assert len(handlers) == 1 and isinstance(handlers[0], ProxyHandler)
        observed_proxies.append(dict(handlers[0].proxies))
        return _FakeOpener()

    monkeypatch.setattr(mp, "getproxies", fake_getproxies)
    monkeypatch.setattr(mp, "build_opener", fake_build_opener)

    for _ in range(3):
        status, body = mp._http_transport(Request("https://api.deepseek.com/models"), 30)
        assert status == 200 and body == b'{"ok":true}'

    assert observed_proxies == [
        {"https": "http://127.0.0.1:7890"},
        {},
        {"https": "http://127.0.0.1:7891"},
    ]
