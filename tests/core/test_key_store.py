from __future__ import annotations

import json
import os
import sys
import uuid

import pytest

from backend.runtime_config import load_runtime_config
from backend.settings.key_store import KeyStore, KeyStoreFailure


def store(tmp_path, acl=lambda: None):
    config = load_runtime_config()
    task = config.task_root
    root = task / "temp" / f"key-{uuid.uuid4().hex[:8]}" / "secrets"
    return KeyStore(root, task, config.project_root, acl_setter=acl)


def test_save_replace_empty_and_delete_never_return_full_key(tmp_path):
    key_store = store(tmp_path)
    first = "sk-synthetic-first-1234"
    assert key_store.save(first) == {"configured": True, "last_four": "1234", "status": "saved_unverified"}
    assert first not in json.dumps(key_store.status())
    assert key_store.save("")["last_four"] == "1234"
    assert key_store.save("sk-synthetic-second-5678")["last_four"] == "5678"
    assert key_store.delete()["configured"] is False


def test_acl_failure_and_replace_failure_preserve_old_value(tmp_path, monkeypatch):
    key_store = store(tmp_path)
    key_store.save("sk-old-1111")
    key_store._acl_setter = lambda: (_ for _ in ()).throw(KeyStoreFailure("KEY_ACL_FAILED"))
    with pytest.raises(KeyStoreFailure, match="KEY_ACL_FAILED"):
        key_store.save("sk-new-2222")
    key_store._acl_setter = lambda: None
    monkeypatch.setattr(os, "replace", lambda *_: (_ for _ in ()).throw(OSError("synthetic replace failure")))
    with pytest.raises(KeyStoreFailure, match="KEY_SAVE_FAILED"):
        key_store.save("sk-new-3333")
    assert key_store.status()["last_four"] == "1111"


def test_model_only_reader_and_status_do_not_call_provider(tmp_path):
    key_store = store(tmp_path)
    with pytest.raises(KeyStoreFailure, match="MODEL_KEY_UNAVAILABLE"):
        key_store.read_for_model()
    key_store.save("sk-synthetic-private-2468")
    assert key_store.read_for_model() == "sk-synthetic-private-2468"
    assert "sk-synthetic-private-2468" not in json.dumps(key_store.status())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows icacls ACL integration test")
def test_real_windows_acl_save_replace_delete():
    config = load_runtime_config()
    secrets = config.runtime_root / "acl-integration" / "secrets"
    key_store = KeyStore(secrets, config.task_root, config.project_root)
    assert key_store.save("sk-acl-integration-first-1357")["last_four"] == "1357"
    assert key_store.save("")["last_four"] == "1357"
    assert key_store.save("sk-acl-integration-second-8642")["last_four"] == "8642"
    assert key_store.delete()["configured"] is False
