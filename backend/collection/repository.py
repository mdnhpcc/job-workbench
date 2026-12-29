from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.collection.cities import SNAPSHOT_CITY_CODE
from backend.collection.filters import prefilter
from backend.collection.identity import normalize_job_url
from backend.collection.job51_cities import SNAPSHOT_JOB51_CITY_CODE
from backend.collection.liepin_cities import SNAPSHOT_LIEPIN_CITY_CODE
from backend.collection.zhilian_cities import SNAPSHOT_ZHILIAN_CITY_CODE
from backend.db import connect, transaction

_SNAPSHOT_CITY_CODE_KEYS = (
    SNAPSHOT_CITY_CODE,
    SNAPSHOT_LIEPIN_CITY_CODE,
    SNAPSHOT_JOB51_CITY_CODE,
    SNAPSHOT_ZHILIAN_CITY_CODE,
)

SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")


def canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def now_text() -> str:
    return datetime.now(SHANGHAI).isoformat()


def quota_date(clock=None) -> str:
    current = clock() if clock else datetime.now(SHANGHAI)
    if current.tzinfo is None:
        current = current.replace(tzinfo=SHANGHAI)
    return current.astimezone(SHANGHAI).date().isoformat()


class ActiveTaskExists(RuntimeError):
    pass


class QuotaExceeded(RuntimeError):
    pass


class CollectionRepository:
    def __init__(self, path: Path, *, blacklist_provider: Callable[[], list[str]] | None = None):
        self.path = path
        self.blacklist_provider = blacklist_provider

    def interrupt_orphaned_tasks(self) -> int:
        with transaction(self.path) as connection:
            return connection.execute(
                "UPDATE collection_tasks SET status='interrupted', stop_reason='process_restarted', updated_at=? WHERE status='running'",
                (now_text(),),
            ).rowcount

    def create_task(
        self,
        fixture_id: str,
        search: dict,
        settings: dict,
        *,
        platform: str = "boss",
        local_salary_filter: dict | None = None,
    ) -> str:
        task_id = f"collection-{uuid.uuid4().hex}"
        norm_platform = str(platform or "boss").strip().lower() or "boss"
        settings_payload = {**settings, "fixture_id": fixture_id}
        if local_salary_filter and (
            local_salary_filter.get("min_k") is not None or local_salary_filter.get("max_k") is not None
        ):
            settings_payload["local_salary_filter"] = {
                "min_k": local_salary_filter.get("min_k"),
                "max_k": local_salary_filter.get("max_k"),
            }
        search_json, settings_json = canonical_json(search), canonical_json(settings_payload)
        now = now_text()
        try:
            with transaction(self.path) as connection:
                connection.execute(
                    """INSERT INTO collection_tasks(id,platform,search_snapshot_json,search_snapshot_sha256,
                    settings_snapshot_json,settings_snapshot_sha256,status,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,'pending',?,?)""",
                    (task_id, norm_platform, search_json, sha256_text(search_json), settings_json, sha256_text(settings_json), now, now),
                )
        except sqlite3.IntegrityError as exc:
            raise ActiveTaskExists(f"ACTIVE_{norm_platform.upper()}_TASK_EXISTS") from exc
        return task_id

    def task(self, task_id: str, *, include_city_code: bool = False) -> dict:
        with connect(self.path) as connection:
            row = connection.execute("SELECT * FROM collection_tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                raise KeyError("TASK_NOT_FOUND")
            result = dict(row)
            result["search"] = json.loads(result.pop("search_snapshot_json"))
            if not include_city_code:
                for key in _SNAPSHOT_CITY_CODE_KEYS:
                    result["search"].pop(key, None)
            result["cursor"] = json.loads(result.pop("cursor_json"))
            settings = json.loads(result.pop("settings_snapshot_json"))
            result["fixture_id"] = settings.pop("fixture_id")
            result["local_salary_filter"] = settings.pop("local_salary_filter", None) or {"min_k": None, "max_k": None}
            result["settings"] = settings
            result["counts"] = self._counts(connection, task_id)
            result["progress"] = self._progress(
                connection,
                task_id,
                result["search"],
                settings,
                platform=str(result["platform"]),
            )
            return result

    @staticmethod
    def _progress(connection, task_id: str, search: dict, settings: dict, *, platform: str = "boss") -> dict:
        attempts = connection.execute(
            "SELECT batch_key,status FROM collection_batches WHERE task_id=? ORDER BY id", (task_id,)
        ).fetchall()
        by_key: dict[str, list[str]] = {}
        for row in attempts:
            key = str(row["batch_key"]).rsplit(":attempt-", 1)[0]
            by_key.setdefault(key, []).append(str(row["status"]))
        maximum = int(settings["max_batches_per_combo"])
        combinations = []
        for city in search["cities"]:
            for keyword in search["keywords"]:
                batches = []
                for page in range(1, maximum + 1):
                    statuses = by_key.get(f"{city}:{keyword}:{page}", [])
                    batches.append({"page": page, "status": "completed" if "completed" in statuses else (statuses[-1] if statuses else "pending"), "attempts": len(statuses)})
                combinations.append({"city": city, "keyword": keyword, "batches": batches, "completed_batches": sum(batch["status"] == "completed" for batch in batches)})
        day = quota_date()
        list_used = int(connection.execute("SELECT count(*) FROM collection_batches b JOIN collection_tasks t ON t.id=b.task_id WHERE t.platform=? AND b.quota_date=?", (platform, day)).fetchone()[0])
        detail_used = int(connection.execute("SELECT count(*) FROM collection_detail_attempts a JOIN collection_tasks t ON t.id=a.task_id WHERE t.platform=? AND a.quota_date=?", (platform, day)).fetchone()[0])
        return {"combinations": combinations, "completed_batches": sum(item["completed_batches"] for item in combinations), "total_batches": len(combinations) * maximum, "quota_date": day, "list_used": list_used, "detail_used": detail_used}

    def current_task(self, *, platform: str | None = None) -> dict | None:
        with connect(self.path) as connection:
            if platform:
                row = connection.execute(
                    "SELECT id FROM collection_tasks WHERE platform=? ORDER BY created_at DESC LIMIT 1",
                    (platform,),
                ).fetchone()
            else:
                row = connection.execute("SELECT id FROM collection_tasks ORDER BY created_at DESC LIMIT 1").fetchone()
        return self.task(str(row["id"])) if row else None

    def get_current_task(self, *, platform: str | None = None) -> dict | None:
        return self.current_task(platform=platform)

    def find_active_task(self, *, platform: str | None = None) -> dict | None:
        with connect(self.path) as connection:
            if platform:
                row = connection.execute(
                    "SELECT id FROM collection_tasks WHERE platform=? AND status IN ('pending','running') ORDER BY created_at DESC LIMIT 1",
                    (platform,),
                ).fetchone()
            else:
                row = connection.execute(
                    "SELECT id FROM collection_tasks WHERE status IN ('pending','running') ORDER BY created_at DESC LIMIT 1"
                ).fetchone()
        return self.task(str(row["id"])) if row else None

    def daily_usage(self, platform: str = "boss", *, clock=None) -> dict[str, int | str]:
        day = quota_date(clock)
        with connect(self.path) as connection:
            list_used = int(
                connection.execute(
                    "SELECT count(*) FROM collection_batches b JOIN collection_tasks t ON t.id=b.task_id WHERE t.platform=? AND b.quota_date=?",
                    (platform, day),
                ).fetchone()[0]
            )
            detail_used = int(
                connection.execute(
                    "SELECT count(*) FROM collection_detail_attempts a JOIN collection_tasks t ON t.id=a.task_id WHERE t.platform=? AND a.quota_date=?",
                    (platform, day),
                ).fetchone()[0]
            )
        return {"quota_date": day, "list_used": list_used, "detail_used": detail_used}

    def list_staged_jobs(self, *, platform: str | None = None, limit: int = 100) -> list[dict]:
        with connect(self.path) as connection:
            if platform:
                rows = connection.execute(
                    "SELECT * FROM staged_jobs WHERE platform=? ORDER BY id DESC LIMIT ?",
                    (platform, limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM staged_jobs ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _counts(connection, task_id: str) -> dict[str, int]:
        def scalar(query: str) -> int:
            return int(connection.execute(query, (task_id,)).fetchone()[0])
        promotions = connection.execute("""
            SELECT count(*) AS detail_success,
                count(CASE WHEN a.promotion_kind='new'
                    OR (a.promotion_kind IS NULL AND e.encounter_sequence=1) THEN 1 END) AS qualified_new,
                count(CASE WHEN a.promotion_kind='updated'
                    OR (a.promotion_kind IS NULL AND e.encounter_sequence>1) THEN 1 END) AS qualified_updated
            FROM collection_detail_attempts a
            JOIN collection_batch_encounters e ON e.id=a.encounter_id
            WHERE a.task_id=? AND a.status='promoted'
        """, (task_id,)).fetchone()
        return {
            "batches": scalar("SELECT count(*) FROM collection_batches WHERE task_id=?"),
            "scanned": scalar("SELECT count(*) FROM collection_batch_encounters e JOIN collection_batches b ON b.id=e.batch_id WHERE b.task_id=?"),
            "duplicates": int(connection.execute("""
                SELECT count(*) FROM collection_batch_encounters e
                JOIN collection_batches b ON b.id=e.batch_id
                WHERE b.task_id=? AND (
                    e.queue_status='not_due'
                    OR e.id NOT IN (
                        SELECT MIN(e2.id) FROM collection_batch_encounters e2
                        JOIN collection_batches b2 ON b2.id=e2.batch_id
                        WHERE b2.task_id=?
                        GROUP BY e2.staged_job_id
                    )
                )
            """, (task_id, task_id)).fetchone()[0]),
            "filtered": scalar("SELECT count(*) FROM collection_batch_encounters e JOIN collection_batches b ON b.id=e.batch_id WHERE b.task_id=? AND e.queue_status='skipped'"),
            "salary_filtered": scalar("SELECT count(*) FROM collection_batch_encounters e JOIN collection_batches b ON b.id=e.batch_id WHERE b.task_id=? AND e.queue_status='skipped' AND e.prefilter_reason='salary_rejected'"),
            "blacklist_filtered": scalar("SELECT count(*) FROM collection_batch_encounters e JOIN collection_batches b ON b.id=e.batch_id WHERE b.task_id=? AND e.queue_status='skipped' AND e.prefilter_reason='company_blacklisted'"),
            "inactive_hr_filtered": scalar("SELECT count(*) FROM collection_batch_encounters e JOIN collection_batches b ON b.id=e.batch_id WHERE b.task_id=? AND e.queue_status='skipped' AND e.prefilter_reason='inactive_hr_rejected'"),
            "detail_failed": scalar("SELECT count(*) FROM collection_detail_attempts WHERE task_id=? AND status='failed' AND error NOT LIKE 'detail_filtered:%'"),
            "detail_unavailable": scalar("SELECT count(*) FROM collection_detail_attempts WHERE task_id=? AND status='failed' AND error LIKE 'job_unavailable:%'"),
            **dict(promotions),
        }

    def set_status(self, task_id: str, status: str, reason: str = "", *, continued: bool = False) -> None:
        with transaction(self.path) as connection:
            row = connection.execute("SELECT status FROM collection_tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                raise KeyError("TASK_NOT_FOUND")
            finished = now_text() if status in {"completed", "failed"} else None
            connection.execute(
                """UPDATE collection_tasks SET status=?, stop_reason=?, started_at=COALESCE(started_at,?),
                finished_at=?, continued_count=continued_count+?, updated_at=? WHERE id=?""",
                (status, reason, now_text(), finished, 1 if continued else 0, now_text(), task_id),
            )

    def claim_execution(self, task_id: str, *, continued: bool) -> dict:
        allowed = {"paused", "interrupted"} if continued else {"pending"}
        with transaction(self.path) as connection:
            row = connection.execute("SELECT status FROM collection_tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                raise KeyError("TASK_NOT_FOUND")
            current = str(row["status"])
            if current not in allowed:
                raise ValueError("TASK_NOT_RUNNABLE")
            changed = connection.execute(
                """UPDATE collection_tasks SET status='running',stop_reason='',started_at=COALESCE(started_at,?),
                finished_at=NULL,continued_count=continued_count+?,updated_at=? WHERE id=? AND status=?""",
                (now_text(), 1 if continued else 0, now_text(), task_id, current),
            ).rowcount
            if changed != 1:
                raise ValueError("TASK_NOT_RUNNABLE")
        return self.task(task_id, include_city_code=True)

    def is_running(self, task_id: str) -> bool:
        with connect(self.path) as connection:
            row = connection.execute("SELECT status FROM collection_tasks WHERE id=?", (task_id,)).fetchone()
        return row is not None and str(row["status"]) == "running"

    def set_status_if_running(self, task_id: str, status: str, reason: str) -> bool:
        finished = now_text() if status in {"completed", "failed"} else None
        with transaction(self.path) as connection:
            changed = connection.execute(
                "UPDATE collection_tasks SET status=?,stop_reason=?,finished_at=?,updated_at=? WHERE id=? AND status='running'",
                (status, reason, finished, now_text(), task_id),
            ).rowcount
        return changed == 1

    def record_actions(
        self, task_id: str, *, actions: list[str], requests: list[str], blocked_requests: list[str],
        request_count: int | None = None, blocked_request_count: int | None = None,
    ) -> None:
        cursor = {"actions": actions, "requests": requests, "blocked_requests": blocked_requests}
        if request_count is not None:
            cursor["request_count"] = request_count
        if blocked_request_count is not None:
            cursor["blocked_request_count"] = blocked_request_count
        with transaction(self.path) as connection:
            connection.execute("UPDATE collection_tasks SET cursor_json=?,updated_at=? WHERE id=?", (canonical_json(cursor), now_text(), task_id))

    def batch_attempts(self, task_id: str, logical_key: str) -> list[dict]:
        with connect(self.path) as connection:
            rows = connection.execute(
                "SELECT * FROM collection_batches WHERE task_id=? AND substr(batch_key,1,length(?))=? ORDER BY id",
                (task_id, f"{logical_key}:attempt-", f"{logical_key}:attempt-"),
            ).fetchall()
        return [dict(row) for row in rows]

    def reserve_batch(self, task_id: str, batch_key: str, limit: int, *, clock=None) -> int:
        day, now = quota_date(clock), now_text()
        with transaction(self.path) as connection:
            task_row = connection.execute("SELECT platform FROM collection_tasks WHERE id=?", (task_id,)).fetchone()
            if task_row is None:
                raise KeyError("TASK_NOT_FOUND")
            platform = str(task_row["platform"])
            used = int(connection.execute(
                "SELECT count(*) FROM collection_batches b JOIN collection_tasks t ON t.id=b.task_id WHERE t.platform=? AND b.quota_date=?",
                (platform, day),
            ).fetchone()[0])
            if used >= limit:
                raise QuotaExceeded("LIST_QUOTA_REACHED")
            return int(connection.execute(
                "INSERT INTO collection_batches(task_id,batch_key,quota_date,status,started_at) VALUES(?,?,?,'reserved',?)",
                (task_id, batch_key, day, now),
            ).lastrowid)

    def finish_batch(self, batch_id: int, error: str = "") -> None:
        with transaction(self.path) as connection:
            connection.execute("UPDATE collection_batches SET status=?,error=?,finished_at=? WHERE id=?", ("failed" if error else "completed", error, now_text(), batch_id))

    def stage_card(self, batch_id: int, card: dict, search: dict) -> dict:
        from backend.collection.filters import normalize_city
        inline_raw = str(card.get("inline_detail_raw_text") or "")
        inline_acquired_at = str(card.get("inline_detail_acquired_at") or "")
        cleaned_card = {
            k: v
            for k, v in card.items()
            if k not in {"inline_detail_raw_text", "inline_detail_acquired_at"}
        }
        cleaned_card["city"] = normalize_city(cleaned_card.get("city") or "")
        if inline_raw.strip():
            cleaned_card["inline_detail_raw_text"] = inline_raw
            cleaned_card["inline_detail_acquired_at"] = inline_acquired_at
        card = cleaned_card
        now = now_text()
        with transaction(self.path) as connection:
            batch = connection.execute("""
                SELECT b.task_id, t.platform, t.settings_snapshot_json FROM collection_batches b
                JOIN collection_tasks t ON t.id=b.task_id WHERE b.id=?
            """, (batch_id,)).fetchone()
            if batch is None:
                raise KeyError("BATCH_NOT_FOUND")
            platform = str(batch["platform"] or "boss")
            normalized = normalize_job_url(platform, card["url"])
            card = {**card, "url": normalized}
            card_json = canonical_json(card)
            connection.execute(
                """INSERT INTO staged_jobs(platform,stable_job_id,normalized_url,current_card_json,current_card_sha256,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(platform,stable_job_id) DO UPDATE SET normalized_url=excluded.normalized_url,
                current_card_json=excluded.current_card_json,current_card_sha256=excluded.current_card_sha256,updated_at=excluded.updated_at""",
                (platform, card["stable_job_id"], normalized, card_json, sha256_text(card_json), now, now),
            )
            staged = connection.execute("SELECT * FROM staged_jobs WHERE platform=? AND stable_job_id=?", (platform, card["stable_job_id"])).fetchone()
            existing = connection.execute("""SELECT e.* FROM collection_batch_encounters e
                JOIN collection_batches b ON b.id=e.batch_id WHERE b.task_id=? AND e.staged_job_id=?
                ORDER BY e.id LIMIT 1""", (batch["task_id"], staged["id"])).fetchone()
            if existing:
                return {"encounter_id": int(existing["id"]), "inserted": False, "queue_status": str(existing["queue_status"])}
            sequence = int(staged["encounter_count"]) + 1
            settings = json.loads(batch["settings_snapshot_json"])
            prev_unavailable = connection.execute(
                """SELECT 1 FROM collection_detail_attempts a
                JOIN collection_batch_encounters e ON e.id=a.encounter_id
                WHERE e.staged_job_id=? AND a.status='failed' AND a.error LIKE 'job_unavailable:%'
                LIMIT 1""",
                (staged["id"],),
            ).fetchone()
            if prev_unavailable is not None:
                accepted, reason, due = False, "unavailable_previously", False
            else:
                blacklisted = self.blacklist_provider() if self.blacklist_provider else None
                accepted, reason = prefilter(
                    card,
                    search,
                    salary_filter=settings.get("local_salary_filter"),
                    skip_headhunter=bool(settings.get("skip_headhunter", False)),
                    skip_daily_or_hourly=bool(settings.get("skip_daily_or_hourly", False)),
                    filter_irrelevant_titles=bool(settings.get("filter_irrelevant_titles", False)),
                    blacklisted_companies=blacklisted,
                )
                due = False
                if accepted:
                    if "refresh_existing_jobs" not in settings:
                        # Resume older tasks with their original encounter schedule.
                        due = (sequence - 1) % 5 == 0
                    else:
                        formal_job = connection.execute(
                            "SELECT availability FROM jobs WHERE platform=? AND stable_job_id=?",
                            (platform, card["stable_job_id"]),
                        ).fetchone()
                        if formal_job is not None and str(formal_job["availability"]) == "closed":
                            due = False
                        else:
                            due = formal_job is None or (
                                settings["refresh_existing_jobs"] and sequence > 1
                                and (sequence - 1) % settings["refresh_encounter_interval"] == 0
                            )
            queue_status = "queued" if due else ("not_due" if accepted else "skipped")
            token = sha256_text(f"{batch['task_id']}:{batch_id}:{staged['id']}:{sequence}:{sha256_text(card_json)}") if due else ""
            encounter_id = int(connection.execute(
                """INSERT INTO collection_batch_encounters(batch_id,staged_job_id,encounter_sequence,queue_status,queue_token,prefilter_reason,
                card_snapshot_json,card_snapshot_sha256,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                (batch_id, staged["id"], sequence, queue_status, token, reason, card_json, sha256_text(card_json), now)
            ).lastrowid)
            connection.execute("UPDATE staged_jobs SET encounter_count=encounter_count+1 WHERE id=?", (staged["id"],))
            return {"encounter_id": encounter_id, "inserted": True, "queue_status": queue_status, "token": token}

    def due_encounters(self, task_id: str) -> list[dict]:
        with connect(self.path) as connection:
            rows = connection.execute(
                """SELECT e.*,s.stable_job_id FROM collection_batch_encounters e
                JOIN collection_batches b ON b.id=e.batch_id JOIN staged_jobs s ON s.id=e.staged_job_id
                WHERE b.task_id=? AND e.queue_status='queued'
                AND NOT EXISTS(SELECT 1 FROM collection_detail_attempts a
                    WHERE a.encounter_id=e.id AND a.status IN ('failed','promoted'))
                ORDER BY e.id""", (task_id,)
            ).fetchall()
            return [{**dict(row), "card": json.loads(row["card_snapshot_json"])} for row in rows]

    def reserve_detail(self, task_id: str, encounter_id: int, queue_token: str, limit: int, *, clock=None) -> int:
        day, now = quota_date(clock), now_text()
        with transaction(self.path) as connection:
            owner = connection.execute("""SELECT b.task_id,t.platform,e.queue_token FROM collection_batch_encounters e
                JOIN collection_batches b ON b.id=e.batch_id
                JOIN collection_tasks t ON t.id=b.task_id
                WHERE e.id=? AND e.queue_status='queued'
                AND NOT EXISTS(SELECT 1 FROM collection_detail_attempts a
                    WHERE a.encounter_id=e.id AND a.status IN ('failed','promoted'))""", (encounter_id,)).fetchone()
            if owner is None or str(owner["task_id"]) != task_id:
                raise ValueError("QUEUE_TASK_MISMATCH")
            if not queue_token or str(owner["queue_token"]) != queue_token:
                raise ValueError("QUEUE_TOKEN_MISMATCH")
            platform = str(owner["platform"])
            used = int(connection.execute("""SELECT count(*) FROM collection_detail_attempts a JOIN collection_tasks t ON t.id=a.task_id
                WHERE t.platform=? AND a.quota_date=?""", (platform, day)).fetchone()[0])
            if used >= limit:
                raise QuotaExceeded("DETAIL_QUOTA_REACHED")
            return int(connection.execute(
                "INSERT INTO collection_detail_attempts(task_id,encounter_id,quota_date,status,created_at) VALUES(?,?,?,'reserved',?)",
                (task_id, encounter_id, day, now),
            ).lastrowid)

    def store_attempt_raw(self, attempt_id: int, raw: str, acquired_at: str) -> None:
        with transaction(self.path) as connection:
            connection.execute("""UPDATE collection_detail_attempts SET temporary_raw_text=?,temporary_raw_sha256=?,acquired_at=?
                WHERE id=? AND status='reserved'""", (raw, sha256_text(raw), acquired_at, attempt_id))

    def clear_attempt_raw(self, attempt_id: int) -> None:
        with transaction(self.path) as connection:
            connection.execute(
                """UPDATE collection_detail_attempts
                SET temporary_raw_text=NULL, temporary_raw_sha256=NULL
                WHERE id=? AND status='reserved'""",
                (attempt_id,),
            )

    def fail_attempt(self, attempt_id: int, error: str) -> None:
        with transaction(self.path) as connection:
            changed = connection.execute("""UPDATE collection_detail_attempts AS attempt SET status='failed',error=?
                WHERE id=? AND status='reserved' AND NOT EXISTS(
                    SELECT 1 FROM collection_detail_attempts prior
                    WHERE prior.encounter_id=attempt.encounter_id AND prior.status='promoted'
                )""", (error, attempt_id)).rowcount
            if changed:
                connection.execute("""UPDATE collection_batch_encounters SET queue_status='consumed'
                    WHERE id=(SELECT encounter_id FROM collection_detail_attempts WHERE id=?)
                    AND queue_status='queued'""", (attempt_id,))

    def skip_detail_attempt(self, attempt_id: int, prefilter_reason: str) -> None:
        """Record a post-detail salary/rate/inactive-HR rejection without promoting to formal jobs."""
        error = f"detail_filtered:{prefilter_reason}"
        with transaction(self.path) as connection:
            changed = connection.execute("""UPDATE collection_detail_attempts AS attempt SET status='failed',error=?
                WHERE id=? AND status='reserved' AND NOT EXISTS(
                    SELECT 1 FROM collection_detail_attempts prior
                    WHERE prior.encounter_id=attempt.encounter_id AND prior.status='promoted'
                )""", (error, attempt_id)).rowcount
            if changed:
                connection.execute("""UPDATE collection_batch_encounters
                    SET queue_status='skipped',prefilter_reason=?
                    WHERE id=(SELECT encounter_id FROM collection_detail_attempts WHERE id=?)
                    AND queue_status='queued'""", (prefilter_reason, attempt_id))

    def consume_encounter(self, encounter_id: int) -> None:
        with transaction(self.path) as connection:
            connection.execute("UPDATE collection_batch_encounters SET queue_status='consumed' WHERE id=?", (encounter_id,))

    def mark_job_closed_if_exists(self, stable_job_id: str, *, platform: str = "boss") -> bool:
        """Mark an existing formal job closed when re-collection sees it unavailable."""
        with transaction(self.path) as connection:
            changed = connection.execute(
                "UPDATE jobs SET availability='closed',updated_at=? WHERE platform=? AND stable_job_id=? AND availability!='closed'",
                (now_text(), platform, stable_job_id),
            ).rowcount
        return changed > 0

    def results(self, task_id: str) -> list[dict]:
        from backend.preparation.repository import PreparationDrift, load_valid_preparation

        with connect(self.path) as connection:
            rows = connection.execute("""SELECT j.id,j.stable_job_id,j.title,j.company,j.availability,
                d.source_sha256,d.source_summary_json,d.qualified_text,p.id AS preparation_id
                FROM jobs j JOIN job_detail_versions d ON d.id=j.current_detail_version_id
                JOIN shared_jd_preparations p ON p.id=j.current_preparation_id
                WHERE p.detail_version_id=d.id AND EXISTS(
                  SELECT 1 FROM collection_detail_attempts a WHERE a.task_id=? AND a.detail_version_id=d.id
                )
                ORDER BY j.id""", (task_id,)).fetchall()
        results = []
        for row in rows:
            value = dict(row)
            metadata = canonical_json(json.loads(value.pop("source_summary_json")))
            raw = str(value.pop("qualified_text"))
            source_hash = str(value.pop("source_sha256"))
            if sha256_text(raw) != source_hash:
                raise PreparationDrift("SOURCE_DETAIL_DRIFT")
            payload = load_valid_preparation(
                self.path, int(value.pop("preparation_id")),
                expected_source_sha256=source_hash,
                expected_metadata_sha256=sha256_text(metadata),
            )
            description = _redact_description(raw, value["company"])
            results.append({**value, "payload": payload, "description": description})
        return results

    def result_summaries(self, task_id: str) -> list[dict]:
        """Return compact job summaries for collection results without loading JD bodies."""
        with connect(self.path) as connection:
            rows = connection.execute("""SELECT j.id,j.stable_job_id,j.title,j.company,j.availability,p.payload_json
                FROM jobs j JOIN job_detail_versions d ON d.id=j.current_detail_version_id
                JOIN shared_jd_preparations p ON p.id=j.current_preparation_id
                WHERE p.detail_version_id=d.id AND EXISTS(
                  SELECT 1 FROM collection_detail_attempts a WHERE a.task_id=? AND a.detail_version_id=d.id
                )
                ORDER BY j.id""", (task_id,)).fetchall()
        summaries = []
        for row in rows:
            payload = json.loads(row["payload_json"])
            summaries.append({
                "id": int(row["id"]),
                "stable_job_id": row["stable_job_id"],
                "title": row["title"],
                "company": row["company"],
                "city": str(payload.get("city") or ""),
                "salary": str(payload.get("salary") or ""),
                "availability": row["availability"],
            })
        return summaries

    def job_detail(self, job_id: int) -> dict:
        """Fetch one job's validated, redacted JD description on demand."""
        from backend.preparation.repository import PreparationDrift, load_valid_preparation

        with connect(self.path) as connection:
            row = connection.execute("""SELECT j.id,j.stable_job_id,j.title,j.company,j.availability,
                d.source_sha256,d.source_summary_json,d.qualified_text,p.id AS preparation_id
                FROM jobs j JOIN job_detail_versions d ON d.id=j.current_detail_version_id
                JOIN shared_jd_preparations p ON p.id=j.current_preparation_id AND p.detail_version_id=d.id
                WHERE j.id=?""", (job_id,)).fetchone()
        if row is None:
            raise KeyError("JOB_DETAIL_NOT_FOUND")
        value = dict(row)
        metadata = canonical_json(json.loads(value.pop("source_summary_json")))
        raw = str(value.pop("qualified_text"))
        source_hash = str(value.pop("source_sha256"))
        if sha256_text(raw) != source_hash:
            raise PreparationDrift("SOURCE_DETAIL_DRIFT")
        payload = load_valid_preparation(
            self.path,
            int(value.pop("preparation_id")),
            expected_source_sha256=source_hash,
            expected_metadata_sha256=sha256_text(metadata),
        )
        description = _redact_description(raw, str(value["company"]))
        return {
            "id": int(value["id"]),
            "stable_job_id": value["stable_job_id"],
            "title": value["title"],
            "company": value["company"],
            "city": str(payload.get("city") or ""),
            "salary": str(payload.get("salary") or ""),
            "availability": value["availability"],
            "description": description,
        }


def _redact_description(raw: str, company: str) -> str:
    from backend.preparation.extractor import clean_html_to_text
    from backend.preparation.redaction import redact_text

    # Share the extractor's HTML-to-plain-text cleanup so <br>/block tags keep newlines,
    # entities decode cleanly, and source watermarks are removed while preserving line breaks.
    text = clean_html_to_text(raw, preserve_tag_newlines=True)
    # The validated payload supplies the existing completeness check for short lines.
    return re.sub(
        r"[^\r\n]+",
        lambda match: redact_text(match[0], company=company, validate_retention=False),
        text,
    )
