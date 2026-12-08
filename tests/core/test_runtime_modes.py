from __future__ import annotations

import pytest

from backend.runtime_config import load_runtime_config
from backend.sending.boss_connector import validate_loopback_cdp
from backend.sending.connector import BeforeActionFailure, DisabledChatConnector


def test_runtime_mode_defaults_to_disabled(monkeypatch):
    monkeypatch.delenv("JOB_WORKBENCH_ADAPTER_MODE", raising=False)
    assert load_runtime_config().adapter_mode == "disabled"


@pytest.mark.parametrize("mode", ["fixture", "production"])
def test_runtime_mode_is_explicit(monkeypatch, mode):
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", mode)
    assert load_runtime_config().adapter_mode == mode


def test_invalid_mode_and_non_loopback_cdp_fail_closed(monkeypatch):
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "fake")
    with pytest.raises(ValueError, match="ADAPTER_MODE_INVALID"):
        load_runtime_config()
    for url in ("", "https://127.0.0.1:9222", "http://example.com:9222", "http://127.0.0.1:9222/path"):
        with pytest.raises(BeforeActionFailure, match="LOOPBACK_CDP_REQUIRED"):
            validate_loopback_cdp(url)
    assert validate_loopback_cdp("http://127.0.0.1:9222") == "http://127.0.0.1:9222"
    with pytest.raises(BeforeActionFailure, match="SEND_MODE_DISABLED"):
        DisabledChatConnector().perform({}, "text", "hello")
