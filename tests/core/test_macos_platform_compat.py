"""T1-5A cross-platform tests for macOS/POSIX compatibility alongside Windows invariants."""

from __future__ import annotations

import asyncio
import os
import shlex
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app import api_problem_handler
from backend.collection.connectors import native_cdp
from backend.local_security import ApiProblem
from backend.materials import renderer as renderer_mod
from backend.materials.renderer import (
    MaterialRenderError,
    _build_posix_visual_master_fallback_css,
    _load_visual_master_fonts,
    detect_edge_executable,
)
from backend.runtime_paths import UnsafeRuntimePath, _has_reparse_component, guarded_child, guarded_project_path
from backend.server import _open_url_in_preferred_browser
from backend.settings import connectivity
from backend.settings import key_store as key_store_mod
from backend.settings.connectivity import (
    ChromeCdpStore,
    build_chrome_launch_command,
    current_os_family,
    detect_chrome_executable,
    shell_label_for_os,
)
from backend.settings.key_store import KeyStore, KeyStoreFailure
from backend.settings.routes import router as settings_router


# ---------------------------------------------------------------------------
# 1. POSIX KeyStore (0700 / 0600, symlink rejection, failure rollback, route)
# ---------------------------------------------------------------------------


def test_key_store_posix_permissions_and_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    task_root = tmp_path / "task"
    secrets_root = task_root / "runtime" / "secrets"
    task_root.mkdir(parents=True)

    events: list[tuple[str, Path, int | None]] = []
    mkdir_modes: list[tuple[Path, int]] = []
    chmod_calls: list[tuple[Path, int]] = []
    open_modes: list[int] = []
    real_mkdir = Path.mkdir
    real_chmod = os.chmod
    real_open = os.open
    real_replace = os.replace

    def spy_mkdir(self: Path, mode=0o777, parents=False, exist_ok=False):
        if self == secrets_root:
            mkdir_modes.append((self, mode))
            events.append(("mkdir", self, mode))
        return real_mkdir(self, mode=mode, parents=parents, exist_ok=exist_ok)

    def spy_chmod(path, mode, *args, **kwargs):
        chmod_calls.append((Path(path), mode))
        events.append(("chmod", Path(path), mode))
        return real_chmod(path, mode, *args, **kwargs)

    def spy_open(path, flags, mode=0o777, *args, **kwargs):
        open_modes.append(mode)
        events.append(("open", Path(path), mode))
        return real_open(path, flags, mode, *args, **kwargs)

    def spy_replace(src, dst, *args, **kwargs):
        events.append(("replace", Path(dst), None))
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(key_store_mod, "_is_windows", lambda: False)
    monkeypatch.setattr(Path, "mkdir", spy_mkdir)
    monkeypatch.setattr(key_store_mod.os, "chmod", spy_chmod)
    monkeypatch.setattr(key_store_mod.os, "open", spy_open)
    monkeypatch.setattr(key_store_mod.os, "replace", spy_replace)

    store = KeyStore(secrets_root, task_root, tmp_path)
    saved = store.save("sk-macos-secret-1234")
    assert saved == {"configured": True, "last_four": "1234", "status": "saved_unverified"}
    assert store.read_for_model() == "sk-macos-secret-1234"
    assert (secrets_root, 0o700) in mkdir_modes
    assert (secrets_root, 0o700) in chmod_calls
    assert any(p.parent == secrets_root and p.name.endswith(".tmp") and m == 0o600 for p, m in chmod_calls)
    assert 0o600 in open_modes
    # Temp inode is hardened with 0o600 BEFORE os.replace, and no post-replace chmod runs on self.path.
    replace_idx = next(i for i, ev in enumerate(events) if ev[0] == "replace" and ev[1] == store.path)
    assert any(
        ev[0] == "chmod" and ev[1].parent == secrets_root and ev[1].name.endswith(".tmp") and ev[2] == 0o600
        for ev in events[:replace_idx]
    )
    assert not any(ev[0] == "chmod" and ev[1] == store.path for ev in events[replace_idx + 1 :])

    # Failure during replace cleans up temp file and preserves old key value.
    monkeypatch.setattr(
        key_store_mod.os,
        "replace",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("replace boom")),
    )
    with pytest.raises(KeyStoreFailure, match="KEY_SAVE_FAILED"):
        store.save("sk-macos-new-9999")
    assert store.read_for_model() == "sk-macos-secret-1234"
    assert list(secrets_root.glob("*.tmp")) == []


def test_key_store_posix_rejects_outside_root_symlinks_and_chmod_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_root = tmp_path / "task"
    outside_root = tmp_path / "outside" / "secrets"
    task_root.mkdir(parents=True)
    monkeypatch.setattr(key_store_mod, "_is_windows", lambda: False)

    # 1. secrets_root outside task_root
    outside_store = KeyStore(outside_root, task_root, tmp_path)
    with pytest.raises(KeyStoreFailure, match="KEY_ACL_FAILED"):
        outside_store.save("sk-outside-0001")
    assert not outside_root.exists()

    # 2. Intermediate symlink component from task_root to secrets_root
    link_parent = task_root / "linked"
    secrets_under_link = link_parent / "secrets"
    real_lstat = os.lstat

    def fake_lstat_dir_symlink(path, *args, **kwargs):
        if Path(path) == link_parent:
            return SimpleNamespace(st_mode=stat.S_IFLNK | 0o777)
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(key_store_mod.os, "lstat", fake_lstat_dir_symlink)
    link_store = KeyStore(secrets_under_link, task_root, tmp_path)
    with pytest.raises(KeyStoreFailure, match="KEY_ACL_FAILED"):
        link_store.save("sk-symlink-dir-0002")

    # 2b. Intermediate symlink outside raw_task that resolves back inside task_root is also rejected.
    outside_link = tmp_path / "outside-link"
    secrets_via_outside_link = outside_link / "nested" / "secrets"
    real_resolve = Path.resolve

    def fake_resolve_into_task(self: Path, strict: bool = False) -> Path:
        if self == secrets_via_outside_link:
            return (task_root / "resolved-target" / "secrets").resolve(strict=False)
        return real_resolve(self, strict=strict)

    def fake_lstat_outside_ancestor_symlink(path, *args, **kwargs):
        if Path(path) == outside_link:
            return SimpleNamespace(st_mode=stat.S_IFLNK | 0o777)
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", fake_resolve_into_task)
    monkeypatch.setattr(key_store_mod.os, "lstat", fake_lstat_outside_ancestor_symlink)
    outside_link_store = KeyStore(secrets_via_outside_link, task_root, tmp_path)
    with pytest.raises(KeyStoreFailure, match="KEY_ACL_FAILED"):
        outside_link_store._validate_posix_path()
    monkeypatch.setattr(Path, "resolve", real_resolve)

    # 3. Existing target key file is a symlink
    good_secrets = task_root / "good" / "secrets"
    good_secrets.mkdir(parents=True)
    good_store = KeyStore(good_secrets, task_root, tmp_path)
    target_path = good_store.path

    def fake_lstat_file_symlink(path, *args, **kwargs):
        if Path(path) == target_path:
            return SimpleNamespace(st_mode=stat.S_IFLNK | 0o777)
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(key_store_mod.os, "lstat", fake_lstat_file_symlink)
    with pytest.raises(KeyStoreFailure, match="KEY_ACL_FAILED"):
        good_store.save("sk-symlink-file-0003")
    assert not target_path.exists()

    # 4. os.chmod failure on secrets_root raises KEY_ACL_FAILED
    monkeypatch.setattr(key_store_mod.os, "lstat", real_lstat)
    monkeypatch.setattr(
        key_store_mod.os,
        "chmod",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(PermissionError("chmod denied")),
    )
    with pytest.raises(KeyStoreFailure, match="KEY_ACL_FAILED"):
        good_store.save("sk-chmod-fail-0004")


def test_settings_route_key_acl_failed_uses_platform_neutral_message(tmp_path: Path) -> None:
    mini = FastAPI()
    mini.add_exception_handler(ApiProblem, api_problem_handler)
    mini.include_router(settings_router)
    mini.state.key_store = KeyStore(
        tmp_path / "secrets",
        tmp_path,
        tmp_path,
        acl_setter=lambda: (_ for _ in ()).throw(KeyStoreFailure("KEY_ACL_FAILED")),
    )

    with TestClient(mini) as client:
        resp = client.put("/api/settings/api-key", json={"api_key": "sk-test-1234"})
    assert resp.status_code == 500
    body = resp.json()
    assert body["error"]["code"] == "KEY_ACL_FAILED"
    assert body["error"]["message"] == "无法设置私有访问权限，凭据未写入。"


# ---------------------------------------------------------------------------
# 2. runtime_paths containment and Windows reparse point rejection
# ---------------------------------------------------------------------------


def test_runtime_paths_containment_and_windows_reparse_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "approved"
    root.mkdir()
    normal_child = root / "nested" / "new-file.json"
    assert _has_reparse_component(normal_child, root) is False
    assert guarded_child(root, "nested/new-file.json") == normal_child.resolve()
    assert guarded_project_path(root, "nested/new-file.json") == normal_child.resolve()

    # Escaping outside root via relative traversal or sibling path is rejected.
    with pytest.raises(UnsafeRuntimePath, match="PATH_OUTSIDE_RUNTIME_ROOT"):
        guarded_child(root, "../outside.json")
    with pytest.raises(UnsafeRuntimePath, match="PATH_OUTSIDE_PROJECT"):
        guarded_project_path(root, tmp_path / "outside.json")

    # Symlink-like escape where Path.resolve resolves a child outside approved root is rejected.
    escape_candidate = root / "escape-link" / "secret.txt"
    outside_resolved = (tmp_path / "external" / "secret.txt").resolve(strict=False)
    real_resolve = Path.resolve

    def fake_escape_resolve(self: Path, strict: bool = False) -> Path:
        if self == escape_candidate:
            return outside_resolved
        return real_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", fake_escape_resolve)
    with pytest.raises(UnsafeRuntimePath, match="PATH_OUTSIDE_RUNTIME_ROOT"):
        guarded_child(root, "escape-link/secret.txt")
    with pytest.raises(UnsafeRuntimePath, match="PATH_OUTSIDE_PROJECT"):
        guarded_project_path(root, "escape-link/secret.txt")
    monkeypatch.setattr(Path, "resolve", real_resolve)

    # Simulated Windows reparse attribute (0x400) on an existing directory is rejected.
    junction_dir = root / "junction"
    junction_dir.mkdir()
    real_path_lstat = Path.lstat

    def fake_reparse_lstat(self: Path):
        if self == junction_dir:
            return SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_file_attributes=0x410)
        return real_path_lstat(self)

    monkeypatch.setattr(Path, "lstat", fake_reparse_lstat)
    assert _has_reparse_component(junction_dir / "file.txt", root) is True
    with pytest.raises(UnsafeRuntimePath, match="REPARSE_POINT_REJECTED"):
        guarded_child(root, "junction/file.txt")


# ---------------------------------------------------------------------------
# 3. macOS Chrome / Edge .app detection
# ---------------------------------------------------------------------------


def test_detect_chrome_and_edge_on_darwin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_home = tmp_path / "fakehome"
    user_chrome = fake_home / "Applications" / "Google Chrome.app" / "Contents" / "MacOS" / "Google Chrome"
    user_edge = fake_home / "Applications" / "Microsoft Edge.app" / "Contents" / "MacOS" / "Microsoft Edge"
    user_chrome.parent.mkdir(parents=True)
    user_chrome.write_bytes(b"chrome")
    user_edge.parent.mkdir(parents=True)
    user_edge.write_bytes(b"edge")

    monkeypatch.setattr(connectivity.sys, "platform", "darwin")
    monkeypatch.setattr(renderer_mod.sys, "platform", "darwin")
    monkeypatch.setattr(connectivity.shutil, "which", lambda _name: None)
    monkeypatch.setattr(renderer_mod.shutil, "which", lambda _name: None)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    real_is_file = Path.is_file

    def fake_is_file(self: Path) -> bool:
        if str(self).startswith("/Applications/"):
            return False
        return real_is_file(self)

    monkeypatch.setattr(Path, "is_file", fake_is_file)

    assert detect_chrome_executable() == user_chrome
    assert detect_edge_executable() == user_edge


# ---------------------------------------------------------------------------
# 4. Platform labels, Chrome launch command quoting, and ChromeCdpStore metadata
# ---------------------------------------------------------------------------


def test_os_family_shell_labels_and_cross_platform_chrome_launch_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert current_os_family("win32") == "windows"
    assert current_os_family("nt") == "windows"
    assert current_os_family("darwin") == "darwin"
    assert current_os_family("linux") == "linux"
    assert shell_label_for_os("windows") == "Windows PowerShell"
    assert shell_label_for_os("darwin") == "终端（Terminal）"
    assert shell_label_for_os("linux") == "终端（Shell）"

    proj_with_spaces = tmp_path / "My Job Workbench"
    darwin_cmd = build_chrome_launch_command(9223, proj_with_spaces, platform_name="darwin")
    tokens = shlex.split(darwin_cmd)
    assert tokens == [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "--remote-debugging-port=9223",
        f"--user-data-dir={proj_with_spaces / 'work' / 'chrome-cdp-profile'}",
    ]
    assert "Start-Process" not in darwin_cmd

    linux_cmd = build_chrome_launch_command(9226, proj_with_spaces, platform_name="linux")
    assert shlex.split(linux_cmd) == [
        "google-chrome",
        "--remote-debugging-port=9226",
        f"--user-data-dir={proj_with_spaces / 'work' / 'chrome-cdp-profile'}",
    ]

    win_cmd = build_chrome_launch_command(
        9223,
        proj_with_spaces,
        chrome_executable=Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        platform_name="win32",
    )
    assert win_cmd.startswith("Start-Process 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe' -ArgumentList ")
    assert "--remote-debugging-port=9223" in win_cmd

    # ChromeCdpStore.read() includes os_family and shell_label dynamically.
    runtime_root = tmp_path / "rt"
    runtime_root.mkdir()
    monkeypatch.setattr(connectivity.sys, "platform", "darwin")
    monkeypatch.setattr(connectivity, "detect_chrome_executable", lambda: None)
    store = ChromeCdpStore(runtime_root, "", proj_with_spaces)
    payload = store.read()
    assert payload["os_family"] == "darwin"
    assert payload["shell_label"] == "终端（Terminal）"
    assert "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" in payload["launch_command"]


# ---------------------------------------------------------------------------
# 5. native_cdp macOS Homebrew / Volta / asdf Node candidates
# ---------------------------------------------------------------------------


def test_native_cdp_system_node_candidates_on_darwin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project_root = tmp_path / "proj"
    managed_node = project_root / "work" / "environment" / "node" / "bin" / "node"
    managed_node.parent.mkdir(parents=True)
    managed_node.write_bytes(b"managed")

    fake_home = tmp_path / "home"
    volta_node = fake_home / ".volta" / "bin" / "node"
    asdf_node = fake_home / ".asdf" / "shims" / "node"
    which_node = tmp_path / "custom" / "node"
    for item in (volta_node, asdf_node, which_node):
        item.parent.mkdir(parents=True)
        item.write_bytes(b"node")

    monkeypatch.setattr(native_cdp.sys, "platform", "darwin")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    # which('node') comes first, followed by darwin candidates; managed_env_root is excluded.
    monkeypatch.setattr(native_cdp.shutil, "which", lambda _name: str(which_node))
    candidates = native_cdp._system_node_candidates(project_root)
    assert candidates[0] == which_node.resolve()
    assert volta_node.resolve() in candidates
    assert asdf_node.resolve() in candidates
    assert managed_node.resolve() not in candidates

    # If which('node') points inside managed work/environment, it is excluded while darwin paths still work.
    monkeypatch.setattr(native_cdp.shutil, "which", lambda _name: str(managed_node))
    candidates_no_managed = native_cdp._system_node_candidates(project_root)
    assert managed_node.resolve() not in candidates_no_managed
    assert volta_node.resolve() in candidates_no_managed


# ---------------------------------------------------------------------------
# 6. server.py macOS browser launch via `open -a "Google Chrome"`
# ---------------------------------------------------------------------------


def test_server_open_url_in_preferred_browser_on_darwin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend import server as server_mod

    fake_home = tmp_path / "fakehome"
    user_chrome_app = fake_home / "Applications" / "Google Chrome.app"
    user_chrome_app.mkdir(parents=True)

    popen_calls: list[tuple[list[str], dict[str, object]]] = []
    webbrowser_calls: list[str] = []

    def fake_popen(args, **kwargs):
        popen_calls.append((list(args), dict(kwargs)))
        return object()

    monkeypatch.setattr(server_mod.sys, "platform", "darwin")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr(server_mod.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(server_mod.webbrowser, "open", lambda url: webbrowser_calls.append(url) or True)

    _open_url_in_preferred_browser("http://127.0.0.1:8000")
    assert len(popen_calls) == 1
    assert popen_calls[0][0] == ["open", "-a", "Google Chrome", "http://127.0.0.1:8000"]
    assert popen_calls[0][1]["stdin"] is subprocess.DEVNULL
    assert popen_calls[0][1]["stdout"] is subprocess.DEVNULL
    assert popen_calls[0][1]["stderr"] is subprocess.DEVNULL
    assert webbrowser_calls == []

    # Falls back to webbrowser.open when Popen raises OSError.
    monkeypatch.setattr(
        server_mod.subprocess,
        "Popen",
        lambda *_a, **_k: (_ for _ in ()).throw(OSError("open failed")),
    )
    _open_url_in_preferred_browser("http://127.0.0.1:8001")
    assert webbrowser_calls == ["http://127.0.0.1:8001"]

    # Falls back to webbrowser.open when Google Chrome.app does not exist.
    monkeypatch.setattr(server_mod, "_has_macos_chrome_app", lambda: False)
    _open_url_in_preferred_browser("http://127.0.0.1:8002")
    assert webbrowser_calls == ["http://127.0.0.1:8001", "http://127.0.0.1:8002"]


# ---------------------------------------------------------------------------
# 7. visual-master-v2 font loading: Windows strict vs non-Windows fallback
# ---------------------------------------------------------------------------


def test_visual_master_font_loading_windows_strict_vs_darwin_graceful_fallback() -> None:
    css_with_otf = _build_posix_visual_master_fallback_css(
        regular_uri="file:///opt/fonts/NotoSansCJKsc-Regular.otf",
        bold_uri="file:///opt/fonts/NotoSansCJKsc-Bold.otf",
    )
    assert "PingFang SC" in css_with_otf
    assert "Hiragino Sans GB" in css_with_otf
    assert "Heiti SC" in css_with_otf
    assert "Helvetica Neue" in css_with_otf
    assert "file:///opt/fonts/NotoSansCJKsc-Regular.otf" in css_with_otf
    assert "file:///opt/fonts/NotoSansCJKsc-Bold.otf" in css_with_otf
    assert "http://" not in css_with_otf and "https://" not in css_with_otf

    class _StrictFailPage:
        def __init__(self) -> None:
            self.styles: list[str] = []
            self.eval_calls: list[tuple[str, object]] = []

        async def add_style_tag(self, *, content: str) -> None:
            self.styles.append(content)

        async def evaluate(self, script: str, arg: object) -> None:
            self.eval_calls.append((script, arg))
            raise RuntimeError("FontFace Microsoft YaHei failed to load")

    # Windows keeps strict failure -> VISUAL_MASTER_FONT_UNAVAILABLE.
    win_page = _StrictFailPage()
    with pytest.raises(MaterialRenderError, match="VISUAL_MASTER_FONT_UNAVAILABLE"):
        asyncio.run(_load_visual_master_fonts(win_page, platform_name="win32"))
    assert win_page.styles == []

    # macOS injects local fallback CSS + tries candidates gracefully without raising.
    class _DarwinGracefulPage:
        def __init__(self) -> None:
            self.styles: list[str] = []
            self.eval_args: list[object] = []

        async def add_style_tag(self, *, content: str) -> None:
            self.styles.append(content)

        async def evaluate(self, _script: str, arg: object) -> None:
            self.eval_args.append(arg)

    mac_page = _DarwinGracefulPage()
    asyncio.run(
        _load_visual_master_fonts(
            mac_page,
            regular_uri="file:///opt/fonts/NotoSansCJKsc-Regular.otf",
            bold_uri="file:///opt/fonts/NotoSansCJKsc-Bold.otf",
            platform_name="darwin",
        )
    )
    assert len(mac_page.styles) == 1
    assert "PingFang SC" in mac_page.styles[0]
    assert len(mac_page.eval_args) == 1
    faces_payload = mac_page.eval_args[0]
    assert isinstance(faces_payload, list) and len(faces_payload) == 6
    yahei_entry = next(item for item in faces_payload if item["alias"] == "vm-yahei")
    assert "PingFang SC" in yahei_entry["candidates"]
    assert yahei_entry["fallback_uri"] == "file:///opt/fonts/NotoSansCJKsc-Regular.otf"
