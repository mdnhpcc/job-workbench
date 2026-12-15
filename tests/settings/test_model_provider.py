"""Offline tests for Stage 5A: custom OpenAI-compatible model providers, SSRF protection, and 0-token /models check."""

from __future__ import annotations

import json
import sqlite3
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.model_provider import DeepSeekJSONProvider, ModelProviderError
from backend.observability import RuntimeObservability
from backend.settings.connectivity import (
    test_deepseek_api_key as probe_deepseek_api_key,
    test_model_provider_connection as probe_model_provider_connection,
)
from backend.settings.key_store import KeyStore
from backend.settings.model_config import (
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    DEFAULT_PROVIDER_ID,
    MODEL_PROVIDER_PRESETS,
    ModelProviderConfigStore,
    build_chat_completions_url,
    build_models_url,
    get_preset_by_id,
    is_deepseek_official_url,
    validate_model_base_url,
    validate_model_name,
)


def _headers(client: TestClient) -> dict[str, str]:
    token = client.get("/api/session").json()["session_token"]
    return {"X-Session-Token": token}


def _chat_ok_payload(content: str, model: str = "gpt-4.1-mini") -> bytes:
    return json.dumps(
        {
            "model": model,
            "choices": [{"finish_reason": "stop", "message": {"content": content}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
        }
    ).encode("utf-8")


# ---------------------------------------------------------------------------
# 1. Presets, URL SSRF Validation, Model Name Validation, and Config Store
# ---------------------------------------------------------------------------


def test_presets_order_and_lookup() -> None:
    ids = [preset["id"] for preset in MODEL_PROVIDER_PRESETS]
    assert ids == ["deepseek", "openai", "qwen", "zhipu", "kimi", "openrouter", "custom"]
    deepseek = get_preset_by_id("deepseek")
    assert deepseek is not None
    assert deepseek["base_url"] == "https://api.deepseek.com"
    assert deepseek["default_model"] == "deepseek-flash"
    assert deepseek["models"] == ["deepseek-flash", "deepseek-v4-pro"]
    assert deepseek["supports_deepseek_thinking"] is True
    # Mutating returned copy must not affect module constants.
    deepseek["models"].append("mutated")
    assert "mutated" not in get_preset_by_id("deepseek")["models"]
    assert get_preset_by_id("unknown") is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://api.deepseek.com", "https://api.deepseek.com"),
        ("https://api.deepseek.com/", "https://api.deepseek.com"),
        ("https://api.deepseek.com/chat/completions", "https://api.deepseek.com"),
        ("https://api.openai.com/v1/chat/completions/", "https://api.openai.com/v1"),
        ("HTTPS://API.OPENAI.COM/v1/CHAT/COMPLETIONS", "https://api.openai.com/v1"),
        ("https://dashscope.aliyuncs.com/compatible-mode/v1/", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
        ("http://127.0.0.1:11434/v1/", "http://127.0.0.1:11434/v1"),
        ("http://localhost:8000/v1/chat/completions", "http://localhost:8000/v1"),
        ("https://localhost:8443/v1", "https://localhost:8443/v1"),
        ("http://[::1]:11434/v1/", "http://[::1]:11434/v1"),
        ("https://8.8.8.8:8443/v1", "https://8.8.8.8:8443/v1"),
    ],
)
def test_validate_model_base_url_accepts_and_normalizes(raw: str, expected: str) -> None:
    assert validate_model_base_url(raw) == expected
    assert build_chat_completions_url(raw) == f"{expected}/chat/completions"
    assert build_models_url(raw) == f"{expected}/models"


@pytest.mark.parametrize(
    ("raw", "expected_code"),
    [
        ("", "MODEL_BASE_URL_REQUIRED"),
        ("   ", "MODEL_BASE_URL_REQUIRED"),
        ("https://api.openai.com/" + "a" * 500, "MODEL_BASE_URL_TOO_LONG"),
        ("http://api.openai.com/v1", "MODEL_BASE_URL_HTTPS_REQUIRED"),
        ("http://8.8.8.8/v1", "MODEL_BASE_URL_HTTPS_REQUIRED"),
        ("https://10.0.0.1/v1", "MODEL_BASE_URL_PRIVATE_HOST"),
        ("https://172.16.0.5/v1", "MODEL_BASE_URL_PRIVATE_HOST"),
        ("https://192.168.1.10/v1", "MODEL_BASE_URL_PRIVATE_HOST"),
        ("https://100.100.100.200/v1", "MODEL_BASE_URL_PRIVATE_HOST"),
        ("https://[::ffff:100.64.0.1]/v1", "MODEL_BASE_URL_PRIVATE_HOST"),
        ("http://169.254.169.254/latest/meta-data", "MODEL_BASE_URL_PRIVATE_HOST"),
        ("https://0.0.0.0/v1", "MODEL_BASE_URL_PRIVATE_HOST"),
        ("https://[::ffff:10.0.0.1]/v1", "MODEL_BASE_URL_PRIVATE_HOST"),
        ("http://[::ffff:169.254.169.254]/latest", "MODEL_BASE_URL_PRIVATE_HOST"),
        ("https://service.local/v1", "MODEL_BASE_URL_PRIVATE_HOST"),
        ("https://api.internal/v1", "MODEL_BASE_URL_PRIVATE_HOST"),
        ("https://sub.localhost/v1", "MODEL_BASE_URL_PRIVATE_HOST"),
        ("https://metadata/v1", "MODEL_BASE_URL_PRIVATE_HOST"),
        ("https://intranet/v1", "MODEL_BASE_URL_PRIVATE_HOST"),
        ("http://0177.0.0.1/v1", "MODEL_BASE_URL_PRIVATE_HOST"),
        ("file:///etc/passwd", "MODEL_BASE_URL_INVALID"),
        ("ftp://example.com/v1", "MODEL_BASE_URL_INVALID"),
        ("https://user:pass@api.openai.com/v1", "MODEL_BASE_URL_INVALID"),
        ("https://user@api.openai.com/v1", "MODEL_BASE_URL_INVALID"),
        ("https://api.openai.com/v1?key=1", "MODEL_BASE_URL_INVALID"),
        ("https://api.openai.com/v1#frag", "MODEL_BASE_URL_INVALID"),
        ("https://api.openai.com:99999/v1", "MODEL_BASE_URL_INVALID"),
        ("https:///v1", "MODEL_BASE_URL_INVALID"),
    ],
)
def test_validate_model_base_url_ssrf_and_invalid_rejections(raw: str, expected_code: str) -> None:
    with pytest.raises(ValueError, match=expected_code):
        validate_model_base_url(raw)


def test_is_deepseek_official_url_and_model_name_validation() -> None:
    assert is_deepseek_official_url("https://api.deepseek.com") is True
    assert is_deepseek_official_url("https://api.deepseek.com/v1") is True
    assert is_deepseek_official_url("http://api.deepseek.com") is False
    assert is_deepseek_official_url("https://proxy.api.deepseek.com") is False
    assert is_deepseek_official_url("https://api.openai.com/v1") is False

    assert validate_model_name("  openai/gpt-4.1-mini  ") == "openai/gpt-4.1-mini"
    assert validate_model_name("qwen3:32b") == "qwen3:32b"
    with pytest.raises(ValueError, match="MODEL_NAME_REQUIRED"):
        validate_model_name("   ")
    with pytest.raises(ValueError, match="MODEL_NAME_TOO_LONG"):
        validate_model_name("m" * 161)
    with pytest.raises(ValueError, match="MODEL_NAME_INVALID"):
        validate_model_name("gpt 4.1")
    with pytest.raises(ValueError, match="MODEL_NAME_INVALID"):
        validate_model_name("gpt-4\nmini")


def test_model_provider_config_store_lifecycle_and_corruption_fallback(tmp_path: Path) -> None:
    runtime_root = tmp_path / "rt"
    runtime_root.mkdir(parents=True)
    store = ModelProviderConfigStore(runtime_root)

    default_cfg = store.read()
    assert default_cfg["provider_id"] == DEFAULT_PROVIDER_ID
    assert default_cfg["base_url"] == DEFAULT_BASE_URL
    assert default_cfg["model"] == DEFAULT_MODEL
    assert default_cfg["is_deepseek_official"] is True
    assert default_cfg["source"] == "default"
    assert default_cfg["updated_at"] is None
    assert len(default_cfg["presets"]) == 7

    saved = store.save("openai", "https://api.openai.com/v1/chat/completions/", "gpt-4.1")
    assert saved["provider_id"] == "openai"
    assert saved["base_url"] == "https://api.openai.com/v1"
    assert saved["model"] == "gpt-4.1"
    assert saved["is_deepseek_official"] is False
    assert saved["source"] == "saved"
    assert isinstance(saved["updated_at"], str) and saved["updated_at"]

    reloaded = ModelProviderConfigStore(runtime_root).read()
    assert reloaded["provider_id"] == "openai"
    assert reloaded["base_url"] == "https://api.openai.com/v1"
    assert reloaded["model"] == "gpt-4.1"
    assert reloaded["source"] == "saved"

    # Corrupt file gracefully falls back to DeepSeek default.
    store.path.write_text("{corrupt-json", encoding="utf-8")
    corrupt_fallback = store.read()
    assert corrupt_fallback["provider_id"] == "deepseek"
    assert corrupt_fallback["source"] == "default"

    # Saved again then reset cleanly unlinks file.
    store.save("custom", "http://127.0.0.1:11434/v1", "qwen3:32b")
    assert store.path.is_file()
    reset_cfg = store.reset()
    assert not store.path.exists()
    assert reset_cfg["provider_id"] == "deepseek"
    assert reset_cfg["base_url"] == "https://api.deepseek.com"
    assert reset_cfg["model"] == "deepseek-flash"
    assert reset_cfg["source"] == "default"


# ---------------------------------------------------------------------------
# 2. DeepSeekJSONProvider: Param Isolation, Fence Stripping & Secret Safety
# ---------------------------------------------------------------------------


def test_provider_keeps_deepseek_params_and_strips_for_non_deepseek(tmp_path: Path) -> None:
    obs = RuntimeObservability(tmp_path / "rt")
    secret = "sk-stage5a-secret-key-xyz987"
    captured: list[tuple[str, dict]] = []

    def transport(req: Request, _timeout: int) -> tuple[int, bytes]:
        captured.append((req.full_url, json.loads(req.data.decode("utf-8"))))
        return 200, _chat_ok_payload('{"ok":true}')

    # 1. DeepSeek official with custom model keeps max_tokens=24000, thinking & reasoning_effort.
    ds_provider = DeepSeekJSONProvider(
        lambda: secret,
        transport,
        observability=obs,
        config_reader=lambda: {"base_url": "https://api.deepseek.com", "model": "deepseek-chat"},
    )
    ds_provider.invoke("sys", "usr", reasoning_effort="high", thinking_enabled=True)

    # 2. All non-DeepSeek OpenAI-compatible presets omit max_tokens, thinking & reasoning_effort.
    non_deepseek_cases = [
        ("https://api.openai.com/v1", "gpt-4.1-mini", "high", True),
        ("https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus", "low", False),
        ("https://open.bigmodel.cn/api/paas/v4", "glm-4-plus", "high", True),
        ("https://api.moonshot.cn/v1", "moonshot-v1-8k", "low", True),
        ("https://openrouter.ai/api/v1", "openai/gpt-4.1-mini", "high", True),
        ("http://127.0.0.1:11434/v1", "qwen2.5:14b", "high", True),
    ]
    for base_url, model_name, effort, thinking_enabled in non_deepseek_cases:
        provider = DeepSeekJSONProvider(
            lambda: secret,
            transport,
            observability=obs,
            config_reader=lambda u=base_url, m=model_name: {"base_url": u, "model": m},
        )
        provider.invoke("sys", "usr", reasoning_effort=effort, thinking_enabled=thinking_enabled)

    assert captured[0][0] == "https://api.deepseek.com/chat/completions"
    assert captured[0][1]["model"] == "deepseek-chat"
    assert captured[0][1]["max_tokens"] == 24000
    assert captured[0][1]["thinking"] == {"type": "enabled"}
    assert captured[0][1]["reasoning_effort"] == "high"
    assert captured[0][1]["response_format"] == {"type": "json_object"}
    assert captured[0][1]["stream"] is False
    assert captured[0][1]["messages"] == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "usr"},
    ]

    for idx, (base_url, model_name, _effort, _thinking) in enumerate(non_deepseek_cases, start=1):
        url, body = captured[idx]
        assert url == f"{base_url}/chat/completions"
        assert body["model"] == model_name
        assert body["messages"] == [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "usr"},
        ]
        assert body["response_format"] == {"type": "json_object"}
        assert body["stream"] is False
        assert "max_tokens" not in body
        assert "thinking" not in body
        assert "reasoning_effort" not in body

    log_text = (tmp_path / "rt" / "logs" / "runtime-events.jsonl").read_text(encoding="utf-8")
    assert secret not in log_text


def test_provider_invalid_config_reader_fails_closed() -> None:
    bad_provider = DeepSeekJSONProvider(
        lambda: "sk-test-key",
        lambda *_: pytest.fail("transport must not be called on invalid config"),
        config_reader=lambda: {"base_url": "http://169.254.169.254/latest", "model": "gpt-4.1"},
    )
    with pytest.raises(ModelProviderError) as exc_info:
        bad_provider.invoke("sys", "usr")
    assert exc_info.value.code == "MODEL_INVALID_REQUEST"
    assert exc_info.value.stop_batch is True
    assert exc_info.value.retryable is False
    assert exc_info.value.error_category == "systemic"


@pytest.mark.parametrize(
    ("raw_content", "expected"),
    [
        ('{"score": 90}', '{"score": 90}'),
        ('```json\n{"score": 91}\n```', '{"score": 91}'),
        ('```\n{"score": 92, "nested": {"k": "v"}}\n```', '{"score": 92, "nested": {"k": "v"}}'),
        ('  ```JSON\r\n{"score": 93}\r\n```  ', '{"score": 93}'),
    ],
)
def test_provider_strips_markdown_json_fence(raw_content: str, expected: str) -> None:
    provider = DeepSeekJSONProvider(
        lambda: "sk-test-key",
        lambda _req, _t: (200, _chat_ok_payload(raw_content)),
        config_reader=lambda: {"base_url": "https://api.openai.com/v1", "model": "gpt-4.1-mini"},
    )
    result = provider.invoke("sys", "usr")
    assert result == expected
    assert json.loads(result) == json.loads(expected)


@pytest.mark.parametrize(
    "bad_content",
    [
        "not json at all",
        '```json\n{not-valid-json}\n```',
        'Here is your JSON:\n```json\n{"score": 90}\n```',
        '```json\n{"a": 1}\n```\nextra text',
    ],
)
def test_provider_invalid_json_still_raises_model_bad_json(bad_content: str) -> None:
    provider = DeepSeekJSONProvider(
        lambda: "sk-test-key",
        lambda _req, _t: (200, _chat_ok_payload(bad_content)),
        config_reader=lambda: {"base_url": "https://api.openai.com/v1", "model": "gpt-4.1-mini"},
    )
    with pytest.raises(ModelProviderError) as exc_info:
        provider.invoke("sys", "usr")
    assert exc_info.value.code == "MODEL_BAD_JSON"


# ---------------------------------------------------------------------------
# 3. 0-Token /models Connectivity Check
# ---------------------------------------------------------------------------


def test_connectivity_models_extraction_dedup_nonstandard_and_errors() -> None:
    assert probe_model_provider_connection is probe_deepseek_api_key
    secret = "sk-conn-secret-value-5566"

    # Standard OpenAI /models payload with duplicates, blank items, and >200 cap.
    raw_items = [{"id": "gpt-4.1-mini"}, {"id": "gpt-4.1-mini"}, {"id": ""}, {"id": 123}]
    raw_items.extend({"id": f"model-{idx}"} for idx in range(250))

    def models_transport(req: Request, _timeout: float) -> tuple[int, bytes]:
        assert req.full_url == "https://api.openai.com/v1/models"
        assert req.get_method() == "GET"
        assert req.get_header("Authorization") == f"Bearer {secret}"
        return 200, json.dumps({"object": "list", "data": raw_items}).encode("utf-8")

    ok = probe_model_provider_connection(
        adapter_mode="production",
        key_reader=lambda: secret,
        transport=models_transport,
        base_url="https://api.openai.com/v1",
        provider_id="openai",
        provider_label="OpenAI",
    )
    assert ok["ok"] is True
    assert ok["status"] == "verified"
    assert ok["base_url"] == "https://api.openai.com/v1"
    assert len(ok["available_models"]) == 200
    assert ok["available_models"][0] == "gpt-4.1-mini"
    assert ok["available_models"][1] == "model-0"
    assert "OpenAI" in ok["message"]
    assert secret not in json.dumps(ok, ensure_ascii=False)

    # Valid non-standard 200 JSON dict without `data` list still returns ok=True.
    non_std = probe_model_provider_connection(
        adapter_mode="production",
        key_reader=lambda: secret,
        transport=lambda _req, _t: (200, b'{"status":"healthy"}'),
        base_url="http://127.0.0.1:11434/v1",
        provider_id="custom",
    )
    assert non_std["ok"] is True
    assert non_std["available_models"] == []
    assert non_std["base_url"] == "http://127.0.0.1:11434/v1"
    assert "模型服务商" in non_std["message"]

    # HTTP 404 -> endpoint_not_found mentioning /models and /v1.
    not_found = probe_model_provider_connection(
        adapter_mode="production",
        key_reader=lambda: secret,
        transport=lambda _req, _t: (_ for _ in ()).throw(
            HTTPError("https://api.openai.com/models", 404, f"missing {secret}", {}, BytesIO(b"{}"))
        ),
        base_url="https://api.openai.com",
        provider_id="custom",
    )
    assert not_found["ok"] is False
    assert not_found["status"] == "endpoint_not_found"
    assert not_found["available_models"] == []
    assert "/models" in not_found["message"] and "/v1" in not_found["message"]
    assert secret not in json.dumps(not_found, ensure_ascii=False)

    # HTTP 401/402/429/500 & network error preserve DeepSeek wording on official endpoint.
    for code, expected_status in [
        (401, "invalid_key"),
        (402, "insufficient_balance"),
        (429, "rate_limited"),
        (500, "provider_error"),
    ]:
        res = probe_deepseek_api_key(
            adapter_mode="production",
            key_reader=lambda: secret,
            transport=lambda _req, _t, c=code: (c, b"{}"),
        )
        assert res["ok"] is False
        assert res["status"] == expected_status
        assert res["available_models"] == []
        assert res["base_url"] == "https://api.deepseek.com"
        if code in (402, 429, 500):
            assert "DeepSeek" in res["message"]

    net_err = probe_deepseek_api_key(
        adapter_mode="production",
        key_reader=lambda: secret,
        transport=lambda _req, _t: (_ for _ in ()).throw(URLError(f"boom {secret}")),
    )
    assert net_err["ok"] is False
    assert net_err["status"] == "network_error"
    assert "DeepSeek" in net_err["message"]
    assert secret not in json.dumps(net_err, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 4. FastAPI Settings Routes & Zero DB Schema Changes
# ---------------------------------------------------------------------------


def test_model_provider_routes_api_key_test_and_zero_db_schema_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime_root = tmp_path / "api-rt"
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(runtime_root))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "fixture")

    with TestClient(app) as client:
        headers = _headers(client)

        # Verify DB schema version / tables unchanged (no model_provider table added).
        with sqlite3.connect(app.state.runtime_config.database_path) as cx:
            tables = {row[0] for row in cx.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            assert not any("model_provider" in name for name in tables)

        # GET default config
        res_get = client.get("/api/settings/model-provider")
        assert res_get.status_code == 200
        body = res_get.json()
        assert body["provider_id"] == "deepseek"
        assert body["base_url"] == "https://api.deepseek.com"
        assert body["model"] == "deepseek-flash"
        assert body["source"] == "default"
        assert len(body["presets"]) == 7

        # PUT invalid SSRF / HTTP / blank model rejected with 422 + exact codes
        bad_private = client.put(
            "/api/settings/model-provider",
            headers=headers,
            json={"provider_id": "custom", "base_url": "http://169.254.169.254/latest", "model": "m1"},
        )
        assert bad_private.status_code == 422
        assert bad_private.json()["error"]["code"] == "MODEL_BASE_URL_PRIVATE_HOST"

        bad_http = client.put(
            "/api/settings/model-provider",
            headers=headers,
            json={"provider_id": "openai", "base_url": "http://api.openai.com/v1", "model": "gpt-4.1-mini"},
        )
        assert bad_http.status_code == 422
        assert bad_http.json()["error"]["code"] == "MODEL_BASE_URL_HTTPS_REQUIRED"

        bad_model = client.put(
            "/api/settings/model-provider",
            headers=headers,
            json={"provider_id": "openai", "base_url": "https://api.openai.com/v1", "model": "   "},
        )
        assert bad_model.status_code == 422
        assert bad_model.json()["error"]["code"] == "MODEL_NAME_REQUIRED"

        bad_provider = client.put(
            "/api/settings/model-provider",
            headers=headers,
            json={"provider_id": "nonexistent", "base_url": "https://api.openai.com/v1", "model": "gpt-4.1-mini"},
        )
        assert bad_provider.status_code == 422
        assert bad_provider.json()["error"]["code"] == "MODEL_PROVIDER_INVALID"

        # PUT valid OpenAI config with /chat/completions suffix normalized
        good_put = client.put(
            "/api/settings/model-provider",
            headers=headers,
            json={
                "provider_id": "openai",
                "base_url": "https://api.openai.com/v1/chat/completions",
                "model": "gpt-4.1",
            },
        )
        assert good_put.status_code == 200
        saved = good_put.json()
        assert saved["provider_id"] == "openai"
        assert saved["base_url"] == "https://api.openai.com/v1"
        assert saved["model"] == "gpt-4.1"
        assert saved["is_deepseek_official"] is False
        assert saved["source"] == "saved"

        # Save a synthetic API key for route testing
        app.state.key_store = KeyStore(
            app.state.runtime_config.secrets_root,
            app.state.runtime_config.task_root,
            app.state.runtime_config.project_root,
            acl_setter=lambda: None,
        )
        assert client.put("/api/settings/api-key", headers=headers, json={"api_key": "sk-route-test-1234"}).status_code == 200

        # POST /api/settings/api-key/test with empty {} uses saved base_url
        res_test_default = client.post("/api/settings/api-key/test", headers=headers, json={})
        assert res_test_default.status_code == 200
        assert res_test_default.json()["ok"] is True
        assert res_test_default.json()["base_url"] == "https://api.openai.com/v1"
        assert res_test_default.json()["available_models"] == []

        # POST /api/settings/api-key/test with custom loopback URL
        res_test_custom = client.post(
            "/api/settings/api-key/test",
            headers=headers,
            json={"provider_id": "custom", "base_url": "http://127.0.0.1:11434/v1/"},
        )
        assert res_test_custom.status_code == 200
        assert res_test_custom.json()["base_url"] == "http://127.0.0.1:11434/v1"

        # POST /api/settings/api-key/test rejects SSRF URL with 422
        res_test_ssrf = client.post(
            "/api/settings/api-key/test",
            headers=headers,
            json={"provider_id": "custom", "base_url": "https://192.168.1.5/v1"},
        )
        assert res_test_ssrf.status_code == 422
        assert res_test_ssrf.json()["error"]["code"] == "MODEL_BASE_URL_PRIVATE_HOST"

        # POST /api/settings/model-provider/reset restores DeepSeek default
        res_reset = client.post("/api/settings/model-provider/reset", headers=headers, json={})
        assert res_reset.status_code == 200
        assert res_reset.json()["provider_id"] == "deepseek"
        assert res_reset.json()["base_url"] == "https://api.deepseek.com"
        assert res_reset.json()["model"] == "deepseek-flash"
        assert res_reset.json()["source"] == "default"


def test_connectivity_uses_neutral_label_when_preset_base_url_is_overridden() -> None:
    secret = "sk-override-secret-9988"

    # Keeping provider_id='deepseek' while overriding base_url to local Ollama must NOT say "DeepSeek".
    err = probe_model_provider_connection(
        adapter_mode="production",
        key_reader=lambda: secret,
        transport=lambda _req, _t: (500, b"{}"),
        base_url="http://127.0.0.1:11434/v1",
        provider_id="deepseek",
    )
    assert err["ok"] is False
    assert err["status"] == "provider_error"
    assert "模型服务商" in err["message"]
    assert "DeepSeek" not in err["message"]
    assert secret not in json.dumps(err, ensure_ascii=False)

    net_err = probe_model_provider_connection(
        adapter_mode="production",
        key_reader=lambda: secret,
        transport=lambda _req, _t: (_ for _ in ()).throw(URLError("connection refused")),
        base_url="http://127.0.0.1:11434/v1",
        provider_id="deepseek",
    )
    assert net_err["ok"] is False
    assert net_err["status"] == "network_error"
    assert "模型服务商" in net_err["message"]
    assert "DeepSeek" not in net_err["message"]

    # Matching preset base_url still uses the preset's human-readable label.
    qwen_err = probe_model_provider_connection(
        adapter_mode="production",
        key_reader=lambda: secret,
        transport=lambda _req, _t: (500, b"{}"),
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1/",
        provider_id="qwen",
    )
    assert qwen_err["ok"] is False
    assert qwen_err["status"] == "provider_error"
    assert "通义千问" in qwen_err["message"]
