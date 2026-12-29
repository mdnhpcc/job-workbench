"""Local atomic JSON stores for company blacklist and lightweight per-job notes."""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import threading
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend.materials.themes import DEFAULT_RESUME_THEME_ID, resolve_theme_id
from backend.runtime_paths import guarded_child


SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")
MAX_COMPANY_LENGTH = 120
MAX_REASON_LENGTH = 200
MAX_BLACKLIST_ITEMS = 500
MAX_NOTE_LENGTH = 2000

_WHITESPACE_RE = re.compile(r"\s+")
_BATCH_SPLIT_RE = re.compile(r"[\r\n,，;；]+")


def _now_text() -> str:
    return datetime.now(SHANGHAI).isoformat()


def normalize_company_keyword(value: str) -> str:
    """Trim, collapse internal whitespace, and casefold a company keyword or name."""
    return _WHITESPACE_RE.sub(" ", str(value or "").strip()).casefold()


def matching_blacklisted_company(
    company: str,
    keywords: list[str] | tuple[str, ...] | None,
) -> str | None:
    """Return the first matching blacklist keyword when contained case-insensitively in company."""
    if not keywords:
        return None
    normalized_company = normalize_company_keyword(company)
    if not normalized_company:
        return None
    for keyword in keywords:
        normalized_kw = normalize_company_keyword(keyword)
        if normalized_kw and normalized_kw in normalized_company:
            return keyword
    return None


def _atomic_write_json(path: Path, prefix: str, body: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.parent / f"{prefix}.{uuid.uuid4().hex}.tmp"
    payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    try:
        with temp.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    except Exception:
        try:
            if temp.exists():
                temp.unlink()
        except OSError:
            pass
        raise


def _clean_display_text(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", str(value or "").strip())


class CompanyBlacklistStore:
    """Thread-safe atomic JSON store for blacklisted company keywords."""

    def __init__(self, runtime_root: Path):
        self.runtime_root = runtime_root
        self.path = guarded_child(runtime_root, "company-blacklist.json")
        self._lock = threading.RLock()

    def _read_items(self) -> list[dict[str, str]]:
        if not self.path.is_file():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return []
        if not isinstance(raw, dict):
            return []
        entries = raw.get("items")
        if not isinstance(entries, list):
            return []
        result: list[dict[str, str]] = []
        seen: set[str] = set()
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            company = _clean_display_text(str(entry.get("company") or ""))
            norm = normalize_company_keyword(company)
            if not norm or norm in seen or len(company) > MAX_COMPANY_LENGTH:
                continue
            seen.add(norm)
            reason = str(entry.get("reason") or "").strip()[:MAX_REASON_LENGTH]
            created_at = str(entry.get("created_at") or "").strip()
            result.append({"company": company, "reason": reason, "created_at": created_at})
            if len(result) >= MAX_BLACKLIST_ITEMS:
                break
        return result

    def _write_items(self, items: list[dict[str, str]]) -> None:
        _atomic_write_json(self.path, "company-blacklist", {"items": items})

    def list(self) -> dict[str, Any]:
        with self._lock:
            items = self._read_items()
            return {"items": [dict(item) for item in items], "count": len(items)}

    def keywords(self) -> list[str]:
        with self._lock:
            return [item["company"] for item in self._read_items()]

    def add_entries(
        self,
        *,
        company: str | None = None,
        companies_text: str | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        clean_reason = str(reason or "").strip()
        if len(clean_reason) > MAX_REASON_LENGTH:
            raise ValueError("REASON_TOO_LONG")

        candidates: list[str] = []
        if company is not None:
            cleaned_single = _clean_display_text(company)
            if cleaned_single:
                candidates.append(cleaned_single)
        if companies_text is not None:
            for part in _BATCH_SPLIT_RE.split(str(companies_text)):
                cleaned_part = _clean_display_text(part)
                if cleaned_part:
                    candidates.append(cleaned_part)

        if not candidates:
            raise ValueError("COMPANY_REQUIRED")
        for cand in candidates:
            if len(cand) > MAX_COMPANY_LENGTH:
                raise ValueError("COMPANY_TOO_LONG")

        with self._lock:
            items = self._read_items()
            existing_index = {
                normalize_company_keyword(item["company"]): idx for idx, item in enumerate(items)
            }
            new_items: list[dict[str, str]] = []
            seen_new: set[str] = set()
            added_count = 0
            skipped_count = 0
            changed = False

            for cand in candidates:
                norm = normalize_company_keyword(cand)
                if norm in existing_index:
                    skipped_count += 1
                    idx = existing_index[norm]
                    if clean_reason and not items[idx]["reason"]:
                        items[idx]["reason"] = clean_reason
                        changed = True
                    continue
                if norm in seen_new:
                    skipped_count += 1
                    continue
                if len(items) + len(new_items) >= MAX_BLACKLIST_ITEMS:
                    raise ValueError("BLACKLIST_LIMIT_REACHED")
                seen_new.add(norm)
                new_items.append(
                    {
                        "company": cand,
                        "reason": clean_reason,
                        "created_at": _now_text(),
                    }
                )
                added_count += 1
                changed = True

            merged = [*new_items, *items]
            if changed:
                self._write_items(merged)
            return {
                "items": [dict(item) for item in merged],
                "count": len(merged),
                "added_count": added_count,
                "skipped_count": skipped_count,
            }

    def remove(self, company: str) -> dict[str, Any]:
        target = normalize_company_keyword(company)
        with self._lock:
            items = self._read_items()
            if not target:
                return {"items": [dict(item) for item in items], "count": len(items), "removed": False}
            kept = [item for item in items if normalize_company_keyword(item["company"]) != target]
            removed = len(kept) != len(items)
            if removed:
                self._write_items(kept)
            return {"items": [dict(item) for item in kept], "count": len(kept), "removed": removed}


class JobNotesStore:
    """Thread-safe atomic JSON store for lightweight per-job user notes."""

    def __init__(self, runtime_root: Path):
        self.runtime_root = runtime_root
        self.path = guarded_child(runtime_root, "job-notes.json")
        self._lock = threading.RLock()

    @staticmethod
    def _validate_job_id(job_id: int) -> int:
        if not isinstance(job_id, int) or isinstance(job_id, bool) or job_id <= 0:
            raise ValueError("INVALID_JOB_ID")
        return job_id

    def _read_notes(self) -> dict[int, dict[str, Any]]:
        if not self.path.is_file():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        entries = raw.get("notes")
        if not isinstance(entries, dict):
            return {}
        result: dict[int, dict[str, Any]] = {}
        for raw_key, entry in entries.items():
            if not isinstance(entry, dict):
                continue
            try:
                jid = int(entry.get("job_id") or raw_key)
            except (TypeError, ValueError):
                continue
            if jid <= 0:
                continue
            content = str(entry.get("content") or "").strip()
            if not content or len(content) > MAX_NOTE_LENGTH:
                continue
            updated_at = str(entry.get("updated_at") or "").strip()
            result[jid] = {"job_id": jid, "content": content, "updated_at": updated_at}
        return result

    def _write_notes(self, notes: dict[int, dict[str, Any]]) -> None:
        serialized = {str(jid): entry for jid, entry in sorted(notes.items())}
        _atomic_write_json(self.path, "job-notes", {"notes": serialized})

    def list_all(self) -> dict[int, dict[str, Any]]:
        with self._lock:
            notes = self._read_notes()
            return {jid: dict(entry) for jid, entry in notes.items()}

    def get(self, job_id: int) -> dict[str, Any] | None:
        jid = self._validate_job_id(job_id)
        with self._lock:
            entry = self._read_notes().get(jid)
            return dict(entry) if entry is not None else None

    def save(self, job_id: int, content: str) -> dict[str, Any] | None:
        jid = self._validate_job_id(job_id)
        cleaned = str(content or "").strip()
        if len(cleaned) > MAX_NOTE_LENGTH:
            raise ValueError("NOTE_TOO_LONG")
        with self._lock:
            notes = self._read_notes()
            if cleaned == "":
                if jid in notes:
                    del notes[jid]
                    self._write_notes(notes)
                return None
            entry = {"job_id": jid, "content": cleaned, "updated_at": _now_text()}
            notes[jid] = entry
            self._write_notes(notes)
            return dict(entry)

    def delete(self, job_id: int) -> bool:
        jid = self._validate_job_id(job_id)
        with self._lock:
            notes = self._read_notes()
            if jid not in notes:
                return False
            del notes[jid]
            self._write_notes(notes)
            return True


def _has_boss_activity(db_path: Path | None) -> bool:
    if db_path is None or not db_path.is_file():
        return False
    try:
        uri = db_path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=2, isolation_level=None)) as cx:
            cx.execute("PRAGMA query_only = ON")
            for sql in (
                "SELECT 1 FROM jobs WHERE platform='boss' AND ingest_mode='connector' LIMIT 1",
                "SELECT 1 FROM collection_tasks WHERE platform='boss' LIMIT 1",
                "SELECT 1 FROM send_tasks LIMIT 1",
            ):
                if cx.execute(sql).fetchone() is not None:
                    return True
    except sqlite3.Error:
        return False
    return False


class WorkspaceModeStore:
    """Thread-safe atomic JSON store for Pure / General Mode toggle (boss_connector_enabled)."""

    def __init__(self, runtime_root: Path):
        self.runtime_root = runtime_root
        self.path = guarded_child(runtime_root, "workspace-mode.json")
        self._lock = threading.RLock()

    @staticmethod
    def detect_default(
        *,
        db_path: Path | None = None,
        chrome_cdp_configured: bool = False,
    ) -> dict[str, Any]:
        if chrome_cdp_configured or _has_boss_activity(db_path):
            return {
                "boss_connector_enabled": True,
                "source": "auto_detected",
                "updated_at": "",
            }
        return {
            "boss_connector_enabled": False,
            "source": "default_pure",
            "updated_at": "",
        }

    def read(
        self,
        *,
        db_path: Path | None = None,
        chrome_cdp_configured: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            if self.path.is_file():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict) and type(raw.get("boss_connector_enabled")) is bool:
                        return {
                            "boss_connector_enabled": raw["boss_connector_enabled"],
                            "source": "explicit",
                            "updated_at": str(raw.get("updated_at") or "").strip(),
                        }
                except (OSError, ValueError, TypeError):
                    pass
        return self.detect_default(db_path=db_path, chrome_cdp_configured=chrome_cdp_configured)

    def save(self, boss_connector_enabled: bool) -> dict[str, Any]:
        if type(boss_connector_enabled) is not bool:
            raise ValueError("INVALID_WORKSPACE_MODE")
        updated_at = _now_text()
        with self._lock:
            _atomic_write_json(
                self.path,
                "workspace-mode",
                {
                    "schema": 1,
                    "boss_connector_enabled": boss_connector_enabled,
                    "updated_at": updated_at,
                },
            )
            return {
                "boss_connector_enabled": boss_connector_enabled,
                "source": "explicit",
                "updated_at": updated_at,
            }


DEFAULT_RESUME_FONT_SIZE_PX = 12.0
DEFAULT_RESUME_LINE_HEIGHT = 1.42
DEFAULT_RESUME_PAGE_MARGIN_MM = 11


def _validate_resume_defaults(
    *,
    theme_id: Any,
    font_size_px: Any,
    line_height: Any,
    page_margin_mm: Any,
) -> dict[str, Any]:
    if not isinstance(theme_id, str):
        raise ValueError("INVALID_RESUME_THEME")
    resolved_theme = resolve_theme_id(theme_id, strict=True)
    if (
        isinstance(font_size_px, bool)
        or isinstance(line_height, bool)
        or isinstance(page_margin_mm, bool)
    ):
        raise ValueError("INVALID_RESUME_DEFAULTS")
    try:
        font_val = round(float(font_size_px), 1)
        leading_val = round(float(line_height), 2)
    except (TypeError, ValueError) as exc:
        raise ValueError("INVALID_RESUME_DEFAULTS") from exc
    if not math.isfinite(font_val) or not (11.0 <= font_val <= 15.0):
        raise ValueError("INVALID_RESUME_DEFAULTS")
    if not math.isfinite(leading_val) or not (1.22 <= leading_val <= 1.65):
        raise ValueError("INVALID_RESUME_DEFAULTS")
    if isinstance(page_margin_mm, float):
        if not math.isfinite(page_margin_mm) or not page_margin_mm.is_integer():
            raise ValueError("INVALID_RESUME_DEFAULTS")
        margin_val = int(page_margin_mm)
    elif isinstance(page_margin_mm, int):
        margin_val = page_margin_mm
    else:
        raise ValueError("INVALID_RESUME_DEFAULTS")
    if not (8 <= margin_val <= 22):
        raise ValueError("INVALID_RESUME_DEFAULTS")
    return {
        "theme_id": resolved_theme,
        "font_size_px": font_val,
        "line_height": leading_val,
        "page_margin_mm": margin_val,
    }


class ResumeDefaultsStore:
    """Thread-safe atomic JSON store for global default resume theme and starting layout."""

    def __init__(self, runtime_root: Path):
        self.runtime_root = runtime_root
        self.path = guarded_child(runtime_root, "resume-defaults.json")
        self._lock = threading.RLock()

    @staticmethod
    def defaults() -> dict[str, Any]:
        return {
            "theme_id": DEFAULT_RESUME_THEME_ID,
            "font_size_px": DEFAULT_RESUME_FONT_SIZE_PX,
            "line_height": DEFAULT_RESUME_LINE_HEIGHT,
            "page_margin_mm": DEFAULT_RESUME_PAGE_MARGIN_MM,
            "source": "default",
            "updated_at": "",
        }

    def read(self) -> dict[str, Any]:
        with self._lock:
            if self.path.is_file():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        validated = _validate_resume_defaults(
                            theme_id=raw.get("theme_id"),
                            font_size_px=raw.get("font_size_px"),
                            line_height=raw.get("line_height"),
                            page_margin_mm=raw.get("page_margin_mm"),
                        )
                        return {
                            **validated,
                            "source": "saved",
                            "updated_at": str(raw.get("updated_at") or "").strip(),
                        }
                except (OSError, ValueError, TypeError):
                    pass
        return self.defaults()

    def save(
        self,
        *,
        theme_id: str,
        font_size_px: float,
        line_height: float,
        page_margin_mm: int,
    ) -> dict[str, Any]:
        validated = _validate_resume_defaults(
            theme_id=theme_id,
            font_size_px=font_size_px,
            line_height=line_height,
            page_margin_mm=page_margin_mm,
        )
        updated_at = _now_text()
        with self._lock:
            _atomic_write_json(
                self.path,
                "resume-defaults",
                {
                    "schema": 1,
                    **validated,
                    "updated_at": updated_at,
                },
            )
            return {
                **validated,
                "source": "saved",
                "updated_at": updated_at,
            }

    def reset(self) -> dict[str, Any]:
        with self._lock:
            if self.path.exists():
                self.path.unlink()
            return self.defaults()

    def to_material_layout(self) -> dict[str, Any]:
        current = self.read()
        layout: dict[str, Any] = {
            "font_size_px": current["font_size_px"],
            "line_height": current["line_height"],
            "page_margin_mm": current["page_margin_mm"],
        }
        if current["theme_id"] != DEFAULT_RESUME_THEME_ID:
            layout["theme_id"] = current["theme_id"]
        return layout
