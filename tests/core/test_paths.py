from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from backend.runtime_paths import UnsafeRuntimePath, guarded_test_path


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_guard_accepts_only_children_without_opening_sentinel(tmp_path):
    root = tmp_path / "synthetic-test-root"
    root.mkdir()
    sentinel = root / "sentinel.txt"
    sentinel.write_text("synthetic-not-a-secret", encoding="utf-8")
    before = digest(sentinel)
    assert guarded_test_path(root, "output/result.json") == root / "output" / "result.json"
    escape_requests: list[str | Path] = ["../escape.txt", tmp_path / "absolute.txt", root]
    if os.name == "nt":
        escape_requests.append("..\\escape.txt")
    for request in escape_requests:
        with pytest.raises(UnsafeRuntimePath, match="PATH_OUTSIDE_TEST_ROOT"):
            guarded_test_path(root, request)
    assert digest(sentinel) == before


def test_reparse_component_is_rejected_before_open(monkeypatch, tmp_path):
    root = tmp_path / "synthetic-test-root"
    trap = root / "trap"
    root.mkdir()
    trap.mkdir()
    original = Path.lstat

    class ReparseStat:
        st_file_attributes = 0x400

    def fake_lstat(path: Path):
        if path == trap:
            return ReparseStat()
        return original(path)

    monkeypatch.setattr(Path, "lstat", fake_lstat)
    with pytest.raises(UnsafeRuntimePath, match="REPARSE_POINT_REJECTED"):
        guarded_test_path(root, "trap/result.json")

