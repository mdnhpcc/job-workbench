"""Unified whitelisted, redacted observability logging and retention management."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.runtime_paths import UnsafeRuntimePath, guarded_child

DEFAULT_MAX_BYTES_PER_FILE = 5 * 1024 * 1024
DEFAULT_MAX_FILES = 4  # active log + .1, .2, .3 => 20 MB cap
DEFAULT_RETENTION_DAYS = 30
DEFAULT_MAX_DIAGNOSTIC_ENTRIES = 500
MAX_STRING_LEN = 160
MAX_LIST_ITEMS = 32
MAX_FLAGS = 24

EVENT_WHITELISTS: dict[str, frozenset[str]] = {
    "model_call": frozenset(
        {
            "stage",
            "ref_id",
            "prompt_version",
            "prompt_hash",
            "reasoning_effort",
            "thinking_enabled",
            "flags",
            "attempt",
            "is_correction",
            "duration_ms",
            "http_status",
            "finish_reason",
            "outcome",
            "error_code",
            "error_category",
            "stop_batch",
            "retryable",
            "prompt_tokens",
            "prompt_cache_hit_tokens",
            "prompt_cache_miss_tokens",
            "completion_tokens",
            "total_tokens",
            "reasoning_tokens",
            "content_char_count",
            "reasoning_char_count",
            "response_model",
        }
    ),
    "validation_correction": frozenset(
        {
            "stage",
            "ref_id",
            "attempt",
            "error_codes",
            "field_error_paths",
            "field_error_count",
            "response_sha256",
            "corrected",
            "prompt_version",
            "prompt_hash",
        }
    ),
    "screening_decision": frozenset(
        {
            "ref_id",
            "decision_type",
            "reason_code",
            "category_before",
            "category_after",
            "prompt_version",
            "prompt_hash",
        }
    ),
    "page_fit_trim": frozenset(
        {
            "ref_id",
            "target_pages",
            "actual_pages",
            "auto_tightened",
            "trimmed_count",
            "trimmed_short_ids",
        }
    ),
    "batch_lifecycle": frozenset(
        {
            "module",
            "batch_id",
            "phase",
            "total_items",
            "success_count",
            "failed_count",
            "stop_reason",
            "consecutive_transient_failures",
            "reasoning_effort",
        }
    ),
    "safety_audit": frozenset(
        {
            "module",
            "task_id",
            "batch_id",
            "event_kind",
            "reason_code",
            "closed_skipped_count",
            "item_count",
            "uncertain",
            "script_check",
            "js_error_type",
            "js_line",
            "js_column",
            "cooldown_minutes",
            "cooldown_until",
        }
    ),
}

_BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._-]{6,}")
_SK_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b")
_API_KEY_RE = re.compile(r"(?i)\b(?:api[_-]?key|secret|token|authorization)\s*[:=]\s*[^\s,;\"']+")
_COOKIE_RE = re.compile(r"(?i)\b(?:cookie|set-cookie|zp_token|wt2|bst|__zp_stoken__)\s*[:=]\s*[^;\r\n,]+")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_WECHAT_RE = re.compile(r"(?i)(?:微信号?|wechat|vx)\s*[:：=]?\s*[A-Za-z0-9_-]{4,}")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def prompt_fingerprint(system_prompt: str) -> str:
    """Return a deterministic 8-character content fingerprint for a prompt."""
    return hashlib.sha256(str(system_prompt or "").encode("utf-8")).hexdigest()[:8]


def _sanitize_str(value: str, *, max_len: int = MAX_STRING_LEN) -> str:
    cleaned = _CONTROL_RE.sub(" ", str(value))
    cleaned = _BEARER_RE.sub("Bearer [REDACTED]", cleaned)
    cleaned = _SK_RE.sub("[REDACTED_KEY]", cleaned)
    cleaned = _API_KEY_RE.sub("[REDACTED_SECRET]", cleaned)
    cleaned = _COOKIE_RE.sub("[REDACTED_COOKIE]", cleaned)
    cleaned = _PHONE_RE.sub("[REDACTED_PHONE]", cleaned)
    cleaned = _EMAIL_RE.sub("[REDACTED_EMAIL]", cleaned)
    cleaned = _WECHAT_RE.sub("[REDACTED_WECHAT]", cleaned)
    cleaned = cleaned.strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len]
    return cleaned


def _sanitize_flags(flags: dict[str, Any] | None) -> dict[str, bool | int | float | str]:
    if not isinstance(flags, dict):
        return {}
    result: dict[str, bool | int | float | str] = {}
    for key, val in list(flags.items())[:MAX_FLAGS]:
        safe_key = _sanitize_str(str(key), max_len=64)
        if not safe_key:
            continue
        if isinstance(val, (bool, int, float)):
            result[safe_key] = val
        elif val is not None:
            result[safe_key] = _sanitize_str(str(val), max_len=64)
    return result


def _sanitize_field(key: str, value: Any) -> Any:
    if value is None:
        return None
    if key == "flags":
        return _sanitize_flags(value)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        return _sanitize_str(value)
    if isinstance(value, (list, tuple)):
        items: list[Any] = []
        for entry in list(value)[:MAX_LIST_ITEMS]:
            if isinstance(entry, (bool, int, float)):
                items.append(entry)
            elif entry is not None:
                items.append(_sanitize_str(str(entry)))
        return items
    return _sanitize_str(str(value))


def sanitize_event_payload(event_type: str, fields: dict[str, Any]) -> dict[str, Any]:
    """Filter event payload strictly to its per-type whitelist and redact sensitive patterns."""
    whitelist = EVENT_WHITELISTS.get(event_type)
    if whitelist is None:
        raise ValueError(f"UNKNOWN_EVENT_TYPE:{event_type}")
    sanitized: dict[str, Any] = {}
    for key, value in fields.items():
        if key not in whitelist or value is None:
            continue
        sanitized[key] = _sanitize_field(key, value)
    return sanitized


def prompt_metadata(
    version: str,
    system_prompt: str,
    *,
    reasoning_effort: str | None = None,
    thinking_enabled: bool = True,
    flags: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build compact version, 8-char hash, and tier/flag metadata for observability."""
    return {
        "prompt_version": _sanitize_str(version, max_len=64),
        "prompt_hash": prompt_fingerprint(system_prompt),
        "reasoning_effort": _sanitize_str(reasoning_effort, max_len=16) if reasoning_effort else None,
        "thinking_enabled": bool(thinking_enabled),
        "flags": _sanitize_flags(flags),
    }


class RuntimeObservability:
    """Thread-safe JSONL observability logger with strict 5MBx4 rotation and 30d/500 auto-cleanup."""

    def __init__(
        self,
        runtime_root: Path | None = None,
        *,
        max_bytes_per_file: int = DEFAULT_MAX_BYTES_PER_FILE,
        max_files: int = DEFAULT_MAX_FILES,
        retention_days: int = DEFAULT_RETENTION_DAYS,
        max_diagnostic_entries: int = DEFAULT_MAX_DIAGNOSTIC_ENTRIES,
    ):
        self.runtime_root = Path(runtime_root) if runtime_root is not None else None
        self.max_bytes_per_file = max(256, int(max_bytes_per_file))
        self.max_files = max(1, int(max_files))
        self.retention_days = max(1, int(retention_days))
        self.max_diagnostic_entries = max(1, int(max_diagnostic_entries))
        self._lock = threading.Lock()
        self._listeners: list[Callable[[str, dict[str, Any]], None]] = []
        self._log_filename = "runtime-events.jsonl"

    def register_listener(self, listener: Callable[[str, dict[str, Any]], None]) -> None:
        """Register an in-process listener invoked with (event_type, sanitized_payload)."""
        with self._lock:
            if listener not in self._listeners:
                self._listeners.append(listener)

    @property
    def logs_dir(self) -> Path | None:
        if self.runtime_root is None:
            return None
        try:
            if not self.runtime_root.exists():
                self.runtime_root.mkdir(parents=True, exist_ok=True)
            return guarded_child(self.runtime_root, "logs")
        except (UnsafeRuntimePath, OSError):
            return None

    def _active_log_path(self) -> Path | None:
        logs = self.logs_dir
        if logs is None:
            return None
        logs.mkdir(parents=True, exist_ok=True)
        return guarded_child(logs, self._log_filename)

    def _rotate_if_needed(self, logs: Path, active: Path, next_bytes: int) -> None:
        if not active.exists():
            return
        try:
            current_size = active.stat().st_size
        except OSError:
            return
        if current_size == 0 or current_size + next_bytes <= self.max_bytes_per_file:
            return
        for idx in range(self.max_files - 1, 0, -1):
            src = guarded_child(logs, f"{self._log_filename}.{idx}" if idx > 0 else self._log_filename)
            if idx == self.max_files - 1:
                if src.exists():
                    src.unlink()
            else:
                dst = guarded_child(logs, f"{self._log_filename}.{idx + 1}")
                if src.exists():
                    os.replace(src, dst)
        if self.max_files > 1 and active.exists():
            first_archive = guarded_child(logs, f"{self._log_filename}.1")
            os.replace(active, first_archive)
        elif active.exists():
            active.unlink()

    def emit(self, event_type: str, **fields: Any) -> bool:
        """Emit one sanitized JSONL event. Never raises to callers on disk I/O errors."""
        try:
            payload = sanitize_event_payload(event_type, fields)
        except Exception:
            return False

        written = False
        try:
            active = self._active_log_path()
            if active is not None:
                record = {
                    "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                    "event": event_type,
                    **payload,
                }
                encoded = (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
                with self._lock:
                    logs = active.parent
                    self._rotate_if_needed(logs, active, len(encoded))
                    with active.open("ab") as stream:
                        stream.write(encoded)
                written = True
        except Exception:
            written = False

        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(event_type, dict(payload))
            except Exception:
                pass
        return written

    def log_model_call(self, **fields: Any) -> bool:
        return self.emit("model_call", **fields)

    def log_validation_correction(self, **fields: Any) -> bool:
        return self.emit("validation_correction", **fields)

    def log_screening_decision(self, **fields: Any) -> bool:
        return self.emit("screening_decision", **fields)

    def log_page_fit_trim(self, **fields: Any) -> bool:
        return self.emit("page_fit_trim", **fields)

    def log_batch_lifecycle(self, **fields: Any) -> bool:
        return self.emit("batch_lifecycle", **fields)

    def log_safety_audit(self, **fields: Any) -> bool:
        return self.emit("safety_audit", **fields)

    def cleanup_stale_diagnostics(
        self,
        materials_root: Path | None = None,
        *,
        active_request_ids: set[str] | None = None,
        now: float | None = None,
    ) -> dict[str, int]:
        """Remove diagnostic files older than retention_days or beyond max_diagnostic_entries."""
        deleted_age = 0
        deleted_cap = 0
        kept = 0
        try:
            current_time = time.time() if now is None else float(now)
            cutoff = current_time - (self.retention_days * 86400)
            active_ids = {str(item) for item in (active_request_ids or set()) if item}
            candidates: list[tuple[float, Path]] = []

            if materials_root is not None:
                mat_path = Path(materials_root)
                if mat_path.is_dir():
                    approved_mat = mat_path.resolve(strict=True)
                    for child in approved_mat.iterdir():
                        if not child.is_dir():
                            continue
                        if child.name in active_ids:
                            continue
                        try:
                            safe_dir = guarded_child(approved_mat, child.name)
                        except UnsafeRuntimePath:
                            continue
                        for entry in safe_dir.glob("model-diagnostic-*.json"):
                            try:
                                safe_entry = guarded_child(safe_dir, entry.name)
                                stat_info = safe_entry.lstat()
                            except (UnsafeRuntimePath, OSError):
                                continue
                            candidates.append((float(stat_info.st_mtime), safe_entry))

            logs = self.logs_dir
            if logs is not None and logs.is_dir():
                diag_dir = logs / "diagnostics"
                if diag_dir.is_dir():
                    try:
                        safe_diag_dir = guarded_child(logs, "diagnostics")
                        for entry in safe_diag_dir.glob("*.json"):
                            try:
                                safe_entry = guarded_child(safe_diag_dir, entry.name)
                                stat_info = safe_entry.lstat()
                            except (UnsafeRuntimePath, OSError):
                                continue
                            candidates.append((float(stat_info.st_mtime), safe_entry))
                    except UnsafeRuntimePath:
                        pass

            surviving: list[tuple[float, Path]] = []
            for mtime, path in candidates:
                if mtime < cutoff:
                    try:
                        path.unlink(missing_ok=True)
                        deleted_age += 1
                    except OSError:
                        surviving.append((mtime, path))
                else:
                    surviving.append((mtime, path))

            surviving.sort(key=lambda item: (item[0], str(item[1])), reverse=True)
            for idx, (_, path) in enumerate(surviving):
                if idx >= self.max_diagnostic_entries:
                    try:
                        path.unlink(missing_ok=True)
                        deleted_cap += 1
                    except OSError:
                        kept += 1
                else:
                    kept += 1

            # Clean empty request folders only if nothing remains inside (never touch resume files).
            touched_parents = {path.parent for _, path in candidates}
            for parent in touched_parents:
                try:
                    if parent.is_dir() and not any(parent.iterdir()):
                        parent.rmdir()
                except OSError:
                    pass
        except Exception:
            pass
        return {"deleted_age": deleted_age, "deleted_cap": deleted_cap, "kept": kept}
