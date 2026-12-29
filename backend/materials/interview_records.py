from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path
from typing import Any

from backend.collection.repository import now_text
from backend.db import connect, transaction
from backend.materials.repository import MaterialIntegrityError

FACTS_MASTER_RESUME_ID = "__facts_master__"

_MAX_NORMALIZED_GAPS = 30
_MAX_EXTRACTED_GAPS = 15
_MAX_GAP_LENGTH = 200

_LEADING_MARKER_RE = re.compile(
    r"^(?:[-•·*+–—]\s*|\(\d+\)\s*|（\d+）\s*|\[\d+\]\s*|【\d+】\s*|\d+[.、)）]\s*|[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳]\s*)+"
)
_LIST_ITEM_RE = re.compile(
    r"^\s*(?:[-•·*+–—]\s+|\(\d+\)\s*|（\d+）\s*|\[\d+\]\s*|【\d+】\s*|\d+[.、)）]\s*|[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳]\s*)(.+)$"
)
_MD_HEADING_RE = re.compile(r"^\s*#{1,6}\s*(.+?)\s*#*\s*$")
_HR_RE = re.compile(r"^\s*(?:[-*_]\s*){3,}$")
_MULTI_SPACE_RE = re.compile(r"\s+")
_GAP_DEDUP_STRIP_RE = re.compile(r"[\s,.;:!?()（）【】\[\]/／\-—–_、，。；：！？'\"`“”‘’]+")

_STRUCTURED_GAP_HEADING_KEYWORDS = ("暴露短板清单", "暴露短板汇总", "短板清单")
_LEGACY_GAP_HEADING_KEYWORDS = (
    "主要失分",
    "噪音点",
    "真实性偏差",
    "夸大风险",
    "下一轮最优先改进",
    "最优先改进清单",
    "暴露短板",
    "薄弱点",
)
_LEGACY_STOP_LABEL_KEYWORDS = (
    "正向信号",
    "漏讲的高价值真实亮点",
    "遗漏亮点",
    "模拟结论",
    "四维评分",
    "逐题诊断",
    "高频失分题",
    "口语改写",
    "候选人真实事实库",
)

_PLACEHOLDER_EXACT = frozenset(
    {
        "无",
        "暂无",
        "没有",
        "none",
        "n/a",
        "na",
        "null",
        "nil",
        "无明显",
        "未发现明显",
        "暂无明显",
        "未发现",
        "无短板",
        "暂无短板",
    }
)
_PLACEHOLDER_RE = re.compile(
    r"^(?:本[轮次场]?)?(?:暂)?(?:无|没有|未发现|未见|未暴露)(?:任何)?(?:明显|显著|突出)?(?:的)?"
    r"(?:短板|暴露短板|薄弱点|问题|失分|失分点|噪音点|偏差|真实性偏差|夸大风险|夸大|不足|硬缺口|改进项|风险)?$"
)


def _strip_markdown_emphasis(text: str) -> str:
    cleaned = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    cleaned = re.sub(r"__(.+?)__", r"\1", cleaned)
    return cleaned.replace("`", "")


def _clean_single_gap(raw: str) -> str:
    text = unicodedata.normalize("NFKC", str(raw or "")).strip()
    text = _LEADING_MARKER_RE.sub("", text).strip()
    text = _strip_markdown_emphasis(text)
    text = _LEADING_MARKER_RE.sub("", text).strip()
    text = _MULTI_SPACE_RE.sub(" ", text).strip()
    if len(text) > _MAX_GAP_LENGTH:
        text = text[:_MAX_GAP_LENGTH].rstrip()
    return text


def _dedup_key(text: str) -> str:
    return _GAP_DEDUP_STRIP_RE.sub("", text.lower())


def _is_placeholder_gap(text: str) -> bool:
    stripped = text.strip().rstrip("。；;，,、.!！?？")
    if not stripped:
        return True
    lower = stripped.lower()
    if lower in _PLACEHOLDER_EXACT:
        return True
    if _PLACEHOLDER_RE.fullmatch(stripped):
        return True
    if stripped.startswith(("无明显", "未发现明显", "暂无明显", "未见明显")):
        return True
    return False


def normalize_exposed_gaps(gaps: Iterable[str] | None) -> list[str]:
    """Normalize, deduplicate (case/punctuation tolerant), truncate (<=200 chars), and cap (<=30) gaps."""
    if not gaps:
        return []
    result: list[str] = []
    seen_keys: set[str] = set()
    for raw in gaps:
        if not isinstance(raw, str):
            continue
        cleaned = _clean_single_gap(raw)
        if not cleaned:
            continue
        key = _dedup_key(cleaned)
        if not key or key in seen_keys:
            continue
        seen_keys.add(key)
        result.append(cleaned)
        if len(result) >= _MAX_NORMALIZED_GAPS:
            break
    return result


def _is_heading_or_label(line: str, keywords: tuple[str, ...]) -> tuple[bool, str]:
    """Check if a line is a heading or label containing any keyword, returning (matched, inline_tail)."""
    stripped = line.strip()
    if not stripped:
        return False, ""

    md_match = _MD_HEADING_RE.match(stripped)
    if md_match:
        heading_body = _strip_markdown_emphasis(md_match.group(1)).strip()
        if any(kw in heading_body for kw in keywords):
            return True, ""
        return False, ""

    unmarked = _LEADING_MARKER_RE.sub("", stripped).strip()
    plain = _strip_markdown_emphasis(unmarked).strip()
    # Split on the first Chinese or ASCII colon to inspect label prefix vs inline tail.
    colon_match = re.match(r"^([^:：]{2,48})[:：]\s*(.*)$", plain)
    if colon_match:
        prefix = colon_match.group(1).strip()
        tail = colon_match.group(2).strip()
        if any(kw in prefix for kw in keywords):
            return True, tail
        return False, ""

    if len(plain) <= 48 and any(kw in plain for kw in keywords):
        if stripped.startswith(("**", "【", "[")) or stripped.endswith(("**", "】", "]")):
            return True, ""
        if not _LIST_ITEM_RE.match(stripped):
            return True, ""
    return False, ""


def _is_stop_boundary(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    if _MD_HEADING_RE.match(stripped) or _HR_RE.match(stripped):
        return True
    unmarked = _LEADING_MARKER_RE.sub("", stripped).strip()
    plain = _strip_markdown_emphasis(unmarked).strip()
    colon_match = re.match(r"^([^:：]{2,48})[:：]", plain)
    if colon_match:
        prefix = colon_match.group(1)
        if any(kw in prefix for kw in _LEGACY_STOP_LABEL_KEYWORDS):
            return True
    if len(plain) <= 48 and any(kw in plain for kw in _LEGACY_STOP_LABEL_KEYWORDS):
        if stripped.startswith(("**", "【", "[")) or not _LIST_ITEM_RE.match(stripped):
            return True
    return False


def _split_inline_items(tail: str) -> list[str]:
    clean = tail.strip()
    if not clean:
        return []
    parts = [part.strip() for part in re.split(r"[;；\n]+", clean) if part.strip()]
    return parts


_STRUCTURED_TAIL_NOTE_LABELS = frozenset(
    {
        "注",
        "注意",
        "说明",
        "提示",
        "备注",
        "温馨提示",
        "特别说明",
        "免责声明",
        "补充说明",
        "使用说明",
    }
)


def _is_tail_note_boundary(line: str) -> bool:
    stripped = line.strip()
    if not stripped or _LIST_ITEM_RE.match(line):
        return False
    unquoted = stripped.lstrip(">").strip()
    plain = _strip_markdown_emphasis(unquoted).strip()
    colon_match = re.match(r"^([^:：]{1,16})[:：]", plain)
    if colon_match:
        prefix = colon_match.group(1).strip()
        if prefix in _STRUCTURED_TAIL_NOTE_LABELS:
            return True
    return False


def _extract_from_structured_section(lines: list[str]) -> tuple[bool, list[str]]:
    in_section = False
    matched_any_heading = False
    collected: list[str] = []
    inline_items: list[str] = []
    list_items: list[str] = []
    plain_lines: list[str] = []

    def _flush_section() -> None:
        nonlocal inline_items, list_items, plain_lines
        if list_items:
            collected.extend(inline_items)
            collected.extend(list_items)
        elif inline_items:
            collected.extend(inline_items)
        else:
            for text in plain_lines:
                if not text.rstrip().endswith((":", "：")):
                    collected.append(text)
        inline_items = []
        list_items = []
        plain_lines = []

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        matched, inline_tail = _is_heading_or_label(stripped, _STRUCTURED_GAP_HEADING_KEYWORDS)
        if matched:
            if in_section:
                _flush_section()
            in_section = True
            matched_any_heading = True
            if inline_tail:
                inline_items.extend(_split_inline_items(inline_tail))
            continue
        if not in_section:
            continue
        if _is_stop_boundary(stripped) or _is_tail_note_boundary(line):
            _flush_section()
            in_section = False
            continue
        list_match = _LIST_ITEM_RE.match(line)
        if list_match:
            list_items.append(list_match.group(1).strip())
        else:
            plain_lines.append(stripped)
    if in_section:
        _flush_section()
    return matched_any_heading, collected


def _extract_from_legacy_sections(lines: list[str]) -> list[str]:
    in_section = False
    collected: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        matched, inline_tail = _is_heading_or_label(stripped, _LEGACY_GAP_HEADING_KEYWORDS)
        if matched:
            in_section = True
            if inline_tail:
                collected.extend(_split_inline_items(inline_tail))
            continue
        if not in_section:
            continue
        if _is_stop_boundary(stripped):
            in_section = False
            continue
        list_match = _LIST_ITEM_RE.match(line)
        if list_match:
            collected.append(list_match.group(1).strip())
    return collected


def extract_exposed_gaps(debrief_text: str) -> list[str]:
    """Pure local 0-Token rule extractor for exposed interview gaps from external AI debrief text."""
    text = unicodedata.normalize("NFKC", str(debrief_text or "")).strip()
    if not text:
        return []
    lines = text.splitlines()

    matched_structured, raw_items = _extract_from_structured_section(lines)
    if matched_structured:
        filtered = [
            item
            for item in normalize_exposed_gaps(raw_items)
            if not _is_placeholder_gap(item)
        ]
        return filtered[:_MAX_EXTRACTED_GAPS]

    legacy_items = _extract_from_legacy_sections(lines)
    filtered = [
        item
        for item in normalize_exposed_gaps(legacy_items)
        if not _is_placeholder_gap(item)
    ]
    return filtered[:_MAX_EXTRACTED_GAPS]


def _parse_gaps_json(raw: object) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(str(raw))
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return normalize_exposed_gaps(item for item in parsed if isinstance(item, str))


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "job_id": int(row["job_id"]),
        "round_name": str(row["round_name"]),
        "interview_at": str(row["interview_at"]) if row["interview_at"] is not None else None,
        "resume_version_id": str(row["resume_version_id"]) if row["resume_version_id"] is not None else None,
        "notes_text": str(row["notes_text"] or ""),
        "external_debrief_text": str(row["external_debrief_text"] or ""),
        "exposed_gaps": _parse_gaps_json(row["exposed_gaps_json"]),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def _assert_job_exists_cx(cx: sqlite3.Connection, job_id: int) -> None:
    if cx.execute("SELECT 1 FROM jobs WHERE id=?", (job_id,)).fetchone() is None:
        raise KeyError("JOB_NOT_FOUND")


def assert_job_exists(db_path: Path, job_id: int) -> None:
    with closing(connect(db_path)) as cx:
        _assert_job_exists_cx(cx, job_id)


def _validate_and_normalize_fields(
    cx: sqlite3.Connection,
    job_id: int,
    *,
    round_name: str,
    interview_at: str | None,
    resume_version_id: str | None,
    notes_text: str,
    external_debrief_text: str,
    exposed_gaps: Iterable[str] | None,
) -> dict[str, Any]:
    clean_round = str(round_name or "").strip()
    if not clean_round:
        raise MaterialIntegrityError("INTERVIEW_ROUND_NAME_REQUIRED")
    clean_interview_at = str(interview_at or "").strip() or None
    raw_resume_id = str(resume_version_id or "").strip()
    clean_resume_id: str | None = (
        None if not raw_resume_id or raw_resume_id == FACTS_MASTER_RESUME_ID else raw_resume_id
    )
    if clean_resume_id is not None:
        valid = cx.execute(
            """SELECT 1
            FROM resume_versions r
            JOIN material_requests m ON m.id = r.request_id
            WHERE r.id = ? AND m.job_id = ?""",
            (clean_resume_id, job_id),
        ).fetchone()
        if valid is None:
            raise MaterialIntegrityError("RESUME_VERSION_INVALID_FOR_JOB")
    cleaned_gaps = normalize_exposed_gaps(exposed_gaps)
    return {
        "round_name": clean_round,
        "interview_at": clean_interview_at,
        "resume_version_id": clean_resume_id,
        "notes_text": str(notes_text or ""),
        "external_debrief_text": str(external_debrief_text or ""),
        "exposed_gaps_json": json.dumps(cleaned_gaps, ensure_ascii=False),
    }


def list_interview_records(db_path: Path, job_id: int) -> list[dict[str, Any]]:
    with closing(connect(db_path)) as cx:
        _assert_job_exists_cx(cx, job_id)
        rows = cx.execute(
            """SELECT id, job_id, round_name, interview_at, resume_version_id,
                      notes_text, external_debrief_text, exposed_gaps_json,
                      created_at, updated_at
            FROM job_interview_records
            WHERE job_id = ?
            ORDER BY created_at DESC, id DESC""",
            (job_id,),
        ).fetchall()
        return [_row_to_dict(row) for row in rows]


def create_interview_record(
    db_path: Path,
    job_id: int,
    *,
    round_name: str,
    interview_at: str | None = None,
    resume_version_id: str | None = None,
    notes_text: str = "",
    external_debrief_text: str = "",
    exposed_gaps: Iterable[str] | None = None,
) -> dict[str, Any]:
    with transaction(db_path) as cx:
        _assert_job_exists_cx(cx, job_id)
        fields = _validate_and_normalize_fields(
            cx,
            job_id,
            round_name=round_name,
            interview_at=interview_at,
            resume_version_id=resume_version_id,
            notes_text=notes_text,
            external_debrief_text=external_debrief_text,
            exposed_gaps=exposed_gaps,
        )
        now = now_text()
        cursor = cx.execute(
            """INSERT INTO job_interview_records(
                job_id, round_name, interview_at, resume_version_id,
                notes_text, external_debrief_text, exposed_gaps_json,
                created_at, updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                job_id,
                fields["round_name"],
                fields["interview_at"],
                fields["resume_version_id"],
                fields["notes_text"],
                fields["external_debrief_text"],
                fields["exposed_gaps_json"],
                now,
                now,
            ),
        )
        record_id = int(cursor.lastrowid)
        row = cx.execute("SELECT * FROM job_interview_records WHERE id=?", (record_id,)).fetchone()
        assert row is not None
        return _row_to_dict(row)


def update_interview_record(
    db_path: Path,
    job_id: int,
    record_id: int,
    *,
    round_name: str,
    interview_at: str | None = None,
    resume_version_id: str | None = None,
    notes_text: str = "",
    external_debrief_text: str = "",
    exposed_gaps: Iterable[str] | None = None,
) -> dict[str, Any]:
    with transaction(db_path) as cx:
        _assert_job_exists_cx(cx, job_id)
        existing = cx.execute(
            "SELECT id FROM job_interview_records WHERE id=? AND job_id=?",
            (record_id, job_id),
        ).fetchone()
        if existing is None:
            raise KeyError("INTERVIEW_RECORD_NOT_FOUND")
        fields = _validate_and_normalize_fields(
            cx,
            job_id,
            round_name=round_name,
            interview_at=interview_at,
            resume_version_id=resume_version_id,
            notes_text=notes_text,
            external_debrief_text=external_debrief_text,
            exposed_gaps=exposed_gaps,
        )
        now = now_text()
        cx.execute(
            """UPDATE job_interview_records
            SET round_name=?, interview_at=?, resume_version_id=?,
                notes_text=?, external_debrief_text=?, exposed_gaps_json=?,
                updated_at=?
            WHERE id=? AND job_id=?""",
            (
                fields["round_name"],
                fields["interview_at"],
                fields["resume_version_id"],
                fields["notes_text"],
                fields["external_debrief_text"],
                fields["exposed_gaps_json"],
                now,
                record_id,
                job_id,
            ),
        )
        row = cx.execute("SELECT * FROM job_interview_records WHERE id=?", (record_id,)).fetchone()
        assert row is not None
        return _row_to_dict(row)


def delete_interview_record(db_path: Path, job_id: int, record_id: int) -> dict[str, Any]:
    with transaction(db_path) as cx:
        _assert_job_exists_cx(cx, job_id)
        deleted = cx.execute(
            "DELETE FROM job_interview_records WHERE id=? AND job_id=?",
            (record_id, job_id),
        ).rowcount
        if deleted == 0:
            raise KeyError("INTERVIEW_RECORD_NOT_FOUND")
        return {"deleted": True, "id": record_id, "job_id": job_id}


def interview_counts_for_jobs(db_path: Path, job_ids: list[int]) -> dict[int, int]:
    unique_ids = list({int(jid) for jid in job_ids if int(jid) > 0})
    if not unique_ids:
        return {}
    placeholders = ",".join("?" for _ in unique_ids)
    with closing(connect(db_path)) as cx:
        rows = cx.execute(
            f"SELECT job_id, count(*) AS cnt FROM job_interview_records WHERE job_id IN ({placeholders}) GROUP BY job_id",
            unique_ids,
        ).fetchall()
        return {int(row["job_id"]): int(row["cnt"]) for row in rows}


def aggregated_exposed_gaps(db_path: Path, job_id: int) -> list[str]:
    """Return deduplicated exposed gaps across all interview records for this specific job_id (newest round first)."""
    with closing(connect(db_path)) as cx:
        rows = cx.execute(
            """SELECT exposed_gaps_json
            FROM job_interview_records
            WHERE job_id = ?
            ORDER BY created_at DESC, id DESC""",
            (job_id,),
        ).fetchall()
    all_gaps: list[str] = []
    for row in rows:
        all_gaps.extend(_parse_gaps_json(row["exposed_gaps_json"]))
    return normalize_exposed_gaps(all_gaps)
