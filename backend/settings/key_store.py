from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import uuid
from pathlib import Path
from typing import Callable


class KeyStoreFailure(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _is_windows() -> bool:
    return os.name == "nt"


class KeyStore:
    def __init__(self, secrets_root: Path, task_root: Path, project_root: Path, acl_setter: Callable[[], None] | None = None):
        self.secrets_root = secrets_root
        self.task_root = task_root
        self.project_root = project_root
        self.path = secrets_root / "provider-api-key.json"
        self._acl_setter = acl_setter

    def _validate_posix_path(self) -> None:
        raw_task = Path(os.path.abspath(self.task_root))
        raw_secrets = Path(os.path.abspath(self.secrets_root))
        try:
            resolved_task = self.task_root.resolve(strict=False)
            resolved_secrets = self.secrets_root.resolve(strict=False)
        except OSError as exc:
            raise KeyStoreFailure("KEY_ACL_FAILED") from exc
        if not resolved_secrets.is_relative_to(resolved_task):
            raise KeyStoreFailure("KEY_ACL_FAILED")

        def _assert_no_symlinks(start: Path, stop: Path | None) -> None:
            current = start
            while True:
                try:
                    st = os.lstat(current)
                    if stat.S_ISLNK(st.st_mode):
                        raise KeyStoreFailure("KEY_ACL_FAILED")
                except FileNotFoundError:
                    pass
                except KeyStoreFailure:
                    raise
                except OSError as exc:
                    raise KeyStoreFailure("KEY_ACL_FAILED") from exc
                if stop is not None and current == stop:
                    break
                parent = current.parent
                if parent == current:
                    if stop is not None:
                        raise KeyStoreFailure("KEY_ACL_FAILED")
                    break
                current = parent

        if raw_secrets.is_relative_to(raw_task):
            _assert_no_symlinks(raw_secrets, raw_task)
        elif raw_secrets.is_relative_to(resolved_task):
            _assert_no_symlinks(raw_secrets, resolved_task)
        else:
            _assert_no_symlinks(raw_secrets, None)
            _assert_no_symlinks(resolved_secrets, resolved_task)

    def _harden(self) -> None:
        if self._acl_setter is not None:
            self._acl_setter()
            return
        if not _is_windows():
            self._validate_posix_path()
            try:
                os.chmod(self.secrets_root, 0o700)
            except OSError as exc:
                raise KeyStoreFailure("KEY_ACL_FAILED") from exc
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
            if not isinstance(value, str) or not value.strip():
                raise ValueError
            value = value.strip()
        except Exception as exc:
            raise KeyStoreFailure("STORAGE_FAILED") from exc
        return {"configured": True, "last_four": value[-4:], "status": "saved_unverified"}

    def read_for_model(self) -> str:
        """Return the full secret only to the process-local model adapter."""
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))["api_key"]
            if not isinstance(value, str) or not value.strip():
                raise ValueError
            return value.strip()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise KeyStoreFailure("MODEL_KEY_UNAVAILABLE") from None

    def save(self, value: str) -> dict[str, str | bool | None]:
        if value == "":
            return self.status()
        cleaned = value.strip()
        if not cleaned:
            raise KeyStoreFailure("INVALID_API_KEY")
        value = cleaned
        if len(value.encode("utf-8")) > 6000:
            raise KeyStoreFailure("KEY_SAVE_FAILED")
        is_posix = not _is_windows()
        if is_posix:
            if self._acl_setter is None:
                self._validate_posix_path()
            self.secrets_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        else:
            self.secrets_root.mkdir(parents=True, exist_ok=True)
        self._harden()
        if is_posix:
            try:
                if stat.S_ISLNK(os.lstat(self.path).st_mode):
                    raise KeyStoreFailure("KEY_ACL_FAILED")
            except FileNotFoundError:
                pass
            except KeyStoreFailure:
                raise
            except OSError as exc:
                raise KeyStoreFailure("KEY_ACL_FAILED") from exc
        temp = self.secrets_root / f"provider-api-key.{uuid.uuid4().hex}.tmp"
        data = json.dumps({"schema": 1, "api_key": value}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            if is_posix:
                fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    stream = os.fdopen(fd, "wb")
                except Exception:
                    os.close(fd)
                    raise
                with stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.chmod(temp, 0o600)
                os.replace(temp, self.path)
            else:
                with temp.open("xb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, self.path)
        except Exception as exc:
            try:
                if temp.exists() or temp.is_symlink():
                    temp.unlink()
            except OSError:
                pass
            if isinstance(exc, KeyStoreFailure):
                raise
            raise KeyStoreFailure("KEY_SAVE_FAILED") from exc
        return {"configured": True, "last_four": value[-4:], "status": "saved_unverified"}

    def delete(self) -> dict[str, str | bool | None]:
        if self.path.exists():
            try:
                self.path.unlink()
            except OSError as exc:
                raise KeyStoreFailure("KEY_SAVE_FAILED") from exc
        return {"configured": False, "last_four": None, "status": "not_configured"}
