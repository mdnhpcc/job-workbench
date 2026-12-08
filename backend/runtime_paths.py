from __future__ import annotations

import os
from pathlib import Path


class UnsafeRuntimePath(ValueError):
    """Raised before a path outside the approved test root is opened."""


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _has_reparse_component(path: Path, stop: Path) -> bool:
    current = path
    while _is_relative_to(current, stop):
        if current.exists():
            attributes = getattr(current.lstat(), "st_file_attributes", 0)
            if attributes & 0x400:
                return True
        if current == stop:
            break
        current = current.parent
    return False


def guarded_test_path(test_root: Path, requested: str | os.PathLike[str]) -> Path:
    """Resolve a path strictly inside a synthetic test root without opening it."""

    root = test_root.resolve(strict=True)
    raw = Path(requested)
    candidate = raw if raw.is_absolute() else root / raw
    resolved = candidate.resolve(strict=False)
    if resolved == root or not _is_relative_to(resolved, root):
        raise UnsafeRuntimePath("PATH_OUTSIDE_TEST_ROOT")
    if _has_reparse_component(candidate.absolute(), root):
        raise UnsafeRuntimePath("REPARSE_POINT_REJECTED")
    return resolved


def guarded_project_path(project_root: Path, requested: str | os.PathLike[str], *, allow_root: bool = False) -> Path:
    """Resolve a project-owned path before any caller performs I/O."""

    root = project_root.resolve(strict=True)
    raw = Path(requested)
    candidate = raw if raw.is_absolute() else root / raw
    resolved = candidate.resolve(strict=False)
    if (resolved == root and not allow_root) or not _is_relative_to(resolved, root):
        raise UnsafeRuntimePath("PATH_OUTSIDE_PROJECT")
    if _has_reparse_component(candidate.absolute(), root):
        raise UnsafeRuntimePath("REPARSE_POINT_REJECTED")
    return resolved


def guarded_child(root: Path, requested: str | os.PathLike[str], *, allow_root: bool = False) -> Path:
    """Resolve a child of an already approved root and reject link escapes."""

    approved = root.resolve(strict=True)
    raw = Path(requested)
    candidate = raw if raw.is_absolute() else approved / raw
    resolved = candidate.resolve(strict=False)
    if (resolved == approved and not allow_root) or not _is_relative_to(resolved, approved):
        raise UnsafeRuntimePath("PATH_OUTSIDE_RUNTIME_ROOT")
    if _has_reparse_component(candidate.absolute(), approved):
        raise UnsafeRuntimePath("REPARSE_POINT_REJECTED")
    return resolved
