from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from backend.collection.repository import SHANGHAI, now_text
from backend.db import connect, transaction


_TOKEN_FIELDS = (
    "prompt_tokens",
    "prompt_cache_hit_tokens",
    "prompt_cache_miss_tokens",
    "completion_tokens",
    "total_tokens",
    "reasoning_tokens",
)

_COUNTER_FIELDS = ("call_count", "success_count", "failed_count", *_TOKEN_FIELDS)


def _safe_non_negative_int(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return 0
    return parsed if parsed > 0 else 0


def _empty_bucket() -> dict[str, int]:
    return {field: 0 for field in _COUNTER_FIELDS}


def _accumulate_bucket(target: dict[str, int], row: dict[str, Any]) -> None:
    for field in _COUNTER_FIELDS:
        target[field] += int(row[field])


class ModelUsageRepository:
    def __init__(self, path: Path):
        self.path = Path(path)

    def record_model_call(self, payload: dict[str, Any], *, now: datetime | None = None) -> None:
        if now is None:
            updated_at = now_text()
            usage_date = updated_at[:10]
        else:
            current = now.replace(tzinfo=SHANGHAI) if now.tzinfo is None else now.astimezone(SHANGHAI)
            updated_at = current.isoformat()
            usage_date = current.date().isoformat()

        stage = str(payload.get("stage") or "").strip() or "unknown"
        model_name = str(payload.get("response_model") or "").strip() or "unknown"
        outcome = str(payload.get("outcome") or "").strip().lower()
        success_inc = 1 if outcome == "success" else 0
        failed_inc = 0 if outcome == "success" else 1
        token_values = tuple(_safe_non_negative_int(payload.get(field)) for field in _TOKEN_FIELDS)

        with transaction(self.path) as cx:
            cx.execute(
                """
                INSERT INTO model_usage_daily (
                  usage_date, stage, model_name,
                  call_count, success_count, failed_count,
                  prompt_tokens, prompt_cache_hit_tokens, prompt_cache_miss_tokens,
                  completion_tokens, total_tokens, reasoning_tokens,
                  updated_at
                ) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(usage_date, stage, model_name) DO UPDATE SET
                  call_count = call_count + excluded.call_count,
                  success_count = success_count + excluded.success_count,
                  failed_count = failed_count + excluded.failed_count,
                  prompt_tokens = prompt_tokens + excluded.prompt_tokens,
                  prompt_cache_hit_tokens = prompt_cache_hit_tokens + excluded.prompt_cache_hit_tokens,
                  prompt_cache_miss_tokens = prompt_cache_miss_tokens + excluded.prompt_cache_miss_tokens,
                  completion_tokens = completion_tokens + excluded.completion_tokens,
                  total_tokens = total_tokens + excluded.total_tokens,
                  reasoning_tokens = reasoning_tokens + excluded.reasoning_tokens,
                  updated_at = excluded.updated_at
                """,
                (
                    usage_date,
                    stage,
                    model_name,
                    success_inc,
                    failed_inc,
                    *token_values,
                    updated_at,
                ),
            )

    def handle_observability_event(self, event_type: str, payload: dict[str, Any]) -> None:
        if event_type != "model_call":
            return
        self.record_model_call(payload)

    def list_daily(self, *, days: int | None = None) -> list[dict[str, Any]]:
        params: list[Any] = []
        where_clause = ""
        if days is not None:
            if days <= 0:
                return []
            cutoff = (datetime.now(SHANGHAI).date() - timedelta(days=days - 1)).isoformat()
            where_clause = "WHERE usage_date >= ?"
            params.append(cutoff)
        with connect(self.path) as cx:
            rows = cx.execute(
                f"""
                SELECT
                  usage_date, stage, model_name,
                  call_count, success_count, failed_count,
                  prompt_tokens, prompt_cache_hit_tokens, prompt_cache_miss_tokens,
                  completion_tokens, total_tokens, reasoning_tokens,
                  updated_at
                FROM model_usage_daily
                {where_clause}
                ORDER BY usage_date DESC, stage ASC, model_name ASC
                """,
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def summary(self, *, days: int | None = None) -> dict[str, Any]:
        rows = self.list_daily(days=days)
        totals = _empty_bucket()
        by_stage: dict[str, dict[str, int]] = {}
        by_model: dict[str, dict[str, int]] = {}
        for row in rows:
            _accumulate_bucket(totals, row)
            stage_bucket = by_stage.setdefault(str(row["stage"]), _empty_bucket())
            _accumulate_bucket(stage_bucket, row)
            model_bucket = by_model.setdefault(str(row["model_name"]), _empty_bucket())
            _accumulate_bucket(model_bucket, row)
        return {
            "days": days,
            **totals,
            "by_stage": by_stage,
            "by_model": by_model,
        }
