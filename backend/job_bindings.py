"""Persistence helpers for job-to-HR/session bindings (schema v12+)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend.db import connect, transaction

_SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")

_UPSERT_SQL = """
INSERT INTO job_chat_bindings(
  job_id,
  hr_name,
  hr_title,
  hr_active,
  encrypt_boss_id,
  observed_company,
  source,
  updated_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(job_id) DO UPDATE SET
  hr_name = CASE WHEN excluded.hr_name <> '' THEN excluded.hr_name ELSE job_chat_bindings.hr_name END,
  hr_title = CASE WHEN excluded.hr_title <> '' THEN excluded.hr_title ELSE job_chat_bindings.hr_title END,
  hr_active = CASE WHEN excluded.hr_active <> '' THEN excluded.hr_active ELSE job_chat_bindings.hr_active END,
  encrypt_boss_id = CASE WHEN excluded.encrypt_boss_id <> '' THEN excluded.encrypt_boss_id ELSE job_chat_bindings.encrypt_boss_id END,
  observed_company = CASE WHEN excluded.observed_company <> '' THEN excluded.observed_company ELSE job_chat_bindings.observed_company END,
  source = CASE WHEN excluded.source <> '' THEN excluded.source ELSE job_chat_bindings.source END,
  updated_at = excluded.updated_at
"""


def _now_iso() -> str:
    return datetime.now(_SHANGHAI).isoformat()


def _clean_text(value: Any, *, max_len: int = 160) -> str:
    cleaned = " ".join(str(value or "").split()).strip()
    return cleaned[:max_len]


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "job_id": int(row["job_id"]),
        "hr_name": str(row["hr_name"] or ""),
        "hr_title": str(row["hr_title"] or ""),
        "hr_active": str(row["hr_active"] or ""),
        "encrypt_boss_id": str(row["encrypt_boss_id"] or ""),
        "observed_company": str(row["observed_company"] or ""),
        "source": str(row["source"] or "collection"),
        "updated_at": str(row["updated_at"] or ""),
    }


def upsert_job_chat_binding(
    db_path_or_conn: Path | sqlite3.Connection,
    job_id: int,
    *,
    hr_name: str = "",
    hr_title: str = "",
    hr_active: str = "",
    encrypt_boss_id: str = "",
    observed_company: str = "",
    source: str = "collection",
) -> dict[str, Any]:
    """Insert or non-empty merge-update a job's HR/session binding record."""
    params = (
        int(job_id),
        _clean_text(hr_name, max_len=80),
        _clean_text(hr_title, max_len=120),
        _clean_text(hr_active, max_len=64),
        _clean_text(encrypt_boss_id, max_len=160),
        _clean_text(observed_company, max_len=160),
        _clean_text(source, max_len=40) or "collection",
        _now_iso(),
    )

    if isinstance(db_path_or_conn, sqlite3.Connection):
        db_path_or_conn.execute(_UPSERT_SQL, params)
        row = db_path_or_conn.execute(
            "SELECT * FROM job_chat_bindings WHERE job_id=?",
            (int(job_id),),
        ).fetchone()
        assert row is not None
        return _row_to_dict(row)

    with transaction(Path(db_path_or_conn)) as cx:
        cx.execute(_UPSERT_SQL, params)
        row = cx.execute(
            "SELECT * FROM job_chat_bindings WHERE job_id=?",
            (int(job_id),),
        ).fetchone()
        assert row is not None
        return _row_to_dict(row)


def get_job_chat_binding(db_path: Path, job_id: int) -> dict[str, Any] | None:
    """Return one job's HR/session binding record, or None if absent."""
    with closing(connect(Path(db_path))) as cx:
        row = cx.execute(
            "SELECT * FROM job_chat_bindings WHERE job_id=?",
            (int(job_id),),
        ).fetchone()
    return _row_to_dict(row) if row is not None else None


def list_job_chat_bindings(
    db_path: Path,
    job_ids: Iterable[int] | None = None,
) -> dict[int, dict[str, Any]]:
    """Return HR/session bindings keyed by job_id, optionally filtered to job_ids."""
    with closing(connect(Path(db_path))) as cx:
        if job_ids is None:
            rows = cx.execute("SELECT * FROM job_chat_bindings ORDER BY job_id ASC").fetchall()
        else:
            unique_ids = list(dict.fromkeys(int(item) for item in job_ids))
            if not unique_ids:
                return {}
            placeholders = ",".join("?" for _ in unique_ids)
            rows = cx.execute(
                f"SELECT * FROM job_chat_bindings WHERE job_id IN ({placeholders}) ORDER BY job_id ASC",
                unique_ids,
            ).fetchall()
    return {int(row["job_id"]): _row_to_dict(row) for row in rows}
