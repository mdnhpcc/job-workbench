"""Local atomic JSON stores for company blacklist and lightweight per-job notes."""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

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
