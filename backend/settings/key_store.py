from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Callable


class KeyStoreFailure(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class KeyStore:
    def __init__(self, secrets_root: Path, task_root: Path, project_root: Path, acl_setter: Callable[[], None] | None = None):
        self.secrets_root = secrets_root
        self.task_root = task_root
        self.project_root = project_root
        self.path = secrets_root / "provider-api-key.json"
        self._acl_setter = acl_setter

    def _harden(self) -> None:
        if self._acl_setter is not None:
            self._acl_setter()
            return
        shell = shutil.which("pwsh") or shutil.which("powershell") or shutil.which("powershell.exe")
        script = self.project_root / "scripts/set_private_acl.ps1"
        if not shell or not script.is_file():
            raise KeyStoreFailure("KEY_ACL_FAILED")
        result = subprocess.run(
            [
                shell,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script),
                "-Directory",
                str(self.secrets_root),
                "-AllowedRoot",
                str(self.task_root),
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        if result.returncode != 0 or "private-acl-ok" not in result.stdout:
            raise KeyStoreFailure("KEY_ACL_FAILED")

    def status(self) -> dict[str, str | bool | None]:
        if not self.path.exists():
            return {"configured": False, "last_four": None, "status": "not_configured"}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            value = payload["api_key"]
            if not isinstance(value, str) or not value:
                raise ValueError
        except Exception as exc:
            raise KeyStoreFailure("STORAGE_FAILED") from exc
        return {"configured": True, "last_four": value[-4:], "status": "saved_unverified"}

    def read_for_model(self) -> str:
        """Return the full secret only to the process-local model adapter."""
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))["api_key"]
            if not isinstance(value, str) or not value:
                raise ValueError
            return value
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise KeyStoreFailure("MODEL_KEY_UNAVAILABLE") from None

    def save(self, value: str) -> dict[str, str | bool | None]:
        if not value:
            return self.status()
        if len(value.encode("utf-8")) > 6000:
            raise KeyStoreFailure("KEY_SAVE_FAILED")
        self.secrets_root.mkdir(parents=True, exist_ok=True)
        self._harden()
        temp = self.secrets_root / f"provider-api-key.{uuid.uuid4().hex}.tmp"
        data = json.dumps({"schema": 1, "api_key": value}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            with temp.open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, self.path)
        except Exception as exc:
            try:
                if temp.exists():
                    temp.unlink()
            except OSError:
                pass
            raise KeyStoreFailure("KEY_SAVE_FAILED") from exc
        return {"configured": True, "last_four": value[-4:], "status": "saved_unverified"}

    def delete(self) -> dict[str, str | bool | None]:
        if self.path.exists():
            try:
                self.path.unlink()
            except OSError as exc:
                raise KeyStoreFailure("KEY_SAVE_FAILED") from exc
        return {"configured": False, "last_four": None, "status": "not_configured"}
