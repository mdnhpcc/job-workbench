from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from backend.collection.repository import canonical_json, now_text, quota_date, sha256_text
from backend.db import connect, transaction
from backend.materials.repository import MaterialRepository
from backend.platforms import compute_job_capabilities


class SendConflict(RuntimeError):
    pass


class SendIntegrityError(RuntimeError):
    pass


ALLOWED_IMAGE_FALLBACK_CODES = frozenset({
    "IMAGE_INPUT_MISSING",
    "STARTCHAT_REDIRECT_UNAVAILABLE",
    "PRESET_GREETING_SKIPPED_IMAGE",
})
SEND_NOTICE_CODES = frozenset({
    "PRESET_GREETING_USED",
    "PRESET_GREETING_WITH_IMAGE_SKIPPED",
    "IMAGE_FALLBACK_NO_UPLOAD",
    "IMAGE_FALLBACK_FIRST_CONTACT_POPUP",
})


FOLLOWUP_TRANSITIONS = {
    "pending_contact": {"awaiting_reply", "hidden"},
    "awaiting_reply": {"communicating", "interviewable", "rejected", "hidden", "restore"},
    "communicating": {"interviewable", "rejected", "hidden", "restore"},
    "interviewable": {"offer", "rejected", "hidden", "restore"},
    "offer": {"rejected", "hidden", "restore"},
    "rejected": {"hidden", "restore"},
    "hidden": {"restore"},
}


def _effective_status(cx: sqlite3.Connection, job_id: int) -> tuple[str, int]:
    latest = cx.execute(
        "SELECT seq,status FROM job_followup_status_versions WHERE job_id=? ORDER BY seq DESC LIMIT 1",
        (job_id,),
    ).fetchone()
    if latest:
        return str(latest["status"]), int(latest["seq"])
    return "pending_contact", 0


class SendRepository:
    def __init__(self, path: Path):
        self.path = path
        self.materials = MaterialRepository(path)

    def interrupt_orphaned(self) -> int:
        with transaction(self.path) as cx:
            now = now_text()
            critical = [
                str(row[0])
                for row in cx.execute("SELECT DISTINCT task_id FROM send_steps WHERE status='critical'")
            ]
            for task_id in critical:
                cx.execute(
                    "UPDATE send_steps SET status='needs_review',error_code='PROCESS_RESTARTED' "
                    "WHERE task_id=? AND status='critical'",
                    (task_id,),
                )
                cx.execute(
                    "UPDATE send_tasks SET status='needs_review',error_code='OUTCOME_UNKNOWN',updated_at=? WHERE id=?",
                    (now, task_id),
                )
            interrupted = cx.execute(
                "UPDATE send_tasks SET status='interrupted',error_code='PROCESS_RESTARTED',"
                "updated_at=? WHERE status IN ('pending','running')",
                (now,),
            ).rowcount
            return interrupted + len(critical)

    def active_collection(self, cx: sqlite3.Connection) -> bool:
        return cx.execute(
            "SELECT 1 FROM collection_tasks WHERE status IN ('pending','running') LIMIT 1"
        ).fetchone() is not None

    def active_send(self, cx: sqlite3.Connection) -> bool:
        return cx.execute(
            "SELECT 1 FROM send_tasks WHERE status IN ('pending','running','interrupted','needs_review','paused') LIMIT 1"
        ).fetchone() is not None

    def prepare(self, items: list[dict[str, Any]], renderer: Any) -> list[dict[str, Any]]:
        prepared = []
        for item in items:
            if item.get("send_images") and not item.get("resume_version_id"):
                raise SendConflict("APPROVAL_INPUT_INVALID")
            with connect(self.path) as cx:
                job = cx.execute(
                    "SELECT id,platform,ingest_mode,stable_job_id,normalized_url,title,company,availability FROM jobs WHERE id=?",
                    (item["job_id"],),
                ).fetchone()
                resume = (
                    cx.execute(
                        "SELECT request_id FROM resume_versions WHERE id=?",
                        (item["resume_version_id"],),
                    ).fetchone()
                    if item.get("resume_version_id")
                    else None
                )
                greeting = cx.execute(
                    "SELECT request_id FROM greeting_versions WHERE id=?",
                    (item["greeting_version_id"],),
                ).fetchone()
            if not job:
                raise SendConflict("APPROVAL_INPUT_INVALID")
            capabilities = compute_job_capabilities(
                platform=job["platform"],
                normalized_url=job["normalized_url"],
                stable_job_id=job["stable_job_id"],
            )
            if not capabilities["can_send_via_connector"]:
                raise SendConflict("PLATFORM_SEND_UNSUPPORTED")
            if job["availability"] != "active" or not greeting or (item.get("resume_version_id") and not resume):
                raise SendConflict("APPROVAL_INPUT_INVALID")
            greeting_material = self.materials.request(str(greeting["request_id"]))
            if greeting_material["job_id"] != item["job_id"]:
                raise SendConflict("VERSION_JOB_MISMATCH")
            selected_greeting = next(
                (value for value in greeting_material["greeting_versions"] if value["id"] == item["greeting_version_id"]),
                None,
            )
            if not selected_greeting or selected_greeting["review_status"] != "ready":
                raise SendConflict("VERSION_PAIR_NOT_READY")
            selected_resume = None
            pages: list[dict[str, Any]] = []
            material_request_id = greeting_material["id"]
            if resume is not None:
                resume_material = self.materials.request(str(resume["request_id"]))
                if resume_material["job_id"] != item["job_id"]:
                    raise SendConflict("VERSION_JOB_MISMATCH")
                selected_resume = next(
                    (value for value in resume_material["resume_versions"] if value["id"] == item["resume_version_id"]),
                    None,
                )
                if not selected_resume:
                    raise SendConflict("VERSION_PAIR_NOT_READY")
                renderer.verify_artifact(selected_resume["artifact"], resume_material["id"], selected_resume["id"])
                pages = [
                    {
                        "page": value["page"],
                        "path": value["path"],
                        "bytes": value["bytes"],
                        "sha256": value["sha256"],
                    }
                    for value in selected_resume["artifact"]["pages"]
                ]
                material_request_id = resume_material["id"]
            snapshot = {
                "job_id": item["job_id"],
                "job_ref": job["stable_job_id"],
                "job_url": job["normalized_url"],
                "company": job["company"],
                "title": job["title"],
                "resume_version_id": selected_resume["id"] if selected_resume else None,
                "greeting_version_id": selected_greeting["id"],
                "greeting_text": selected_greeting["text"],
                "greeting_sha256": sha256_text(selected_greeting["text"]),
                "send_images": bool(item["send_images"]),
                "pages": pages,
                "material_request_id": material_request_id,
            }
            prepared.append(snapshot)
        return prepared

    def approve(self, batch_id: str, snapshots: list[dict[str, Any]]) -> list[dict[str, Any]]:
        with transaction(self.path) as cx:
            existing = cx.execute("SELECT id FROM send_tasks WHERE batch_id=? ORDER BY seq", (batch_id,)).fetchall()
            if existing:
                tasks = [self._task(cx, str(row["id"])) for row in existing]
                keys = ("job_id", "resume_version_id", "greeting_version_id", "send_images")
                existing_inputs = [{key: task["snapshot"][key] for key in keys} for task in tasks]
                requested = [{key: snapshot[key] for key in keys} for snapshot in snapshots]
                if existing_inputs != requested:
                    raise SendConflict("IDEMPOTENCY_KEY_CONFLICT")
                return tasks
            if self.active_collection(cx):
                raise SendConflict("COLLECTION_ACTIVE")
            now = now_text()
            ids = []
            for snapshot in snapshots:
                job_id = snapshot["job_id"]
                if snapshot["send_images"] and not snapshot["resume_version_id"]:
                    raise SendConflict("APPROVAL_INPUT_DRIFT")
                if cx.execute("SELECT 1 FROM send_tasks WHERE job_id=? AND status='failed' LIMIT 1", (job_id,)).fetchone():
                    raise SendConflict("JOB_SEND_RESUMABLE")
                if cx.execute(
                    "SELECT 1 FROM send_tasks WHERE job_id=? "
                    "AND ((resume_version_id IS NULL AND ? IS NULL) OR resume_version_id=?) "
                    "AND greeting_version_id=? AND status='sent' LIMIT 1",
                    (job_id, snapshot["resume_version_id"], snapshot["resume_version_id"], snapshot["greeting_version_id"]),
                ).fetchone():
                    raise SendConflict("VERSION_PAIR_ALREADY_SENT")
                status, _ = _effective_status(cx, job_id)
                if status == "hidden":
                    raise SendConflict("JOB_HIDDEN")
                job = cx.execute(
                    "SELECT platform,ingest_mode,stable_job_id,normalized_url,title,company,availability FROM jobs WHERE id=?",
                    (job_id,),
                ).fetchone()
                if not job:
                    raise SendConflict("APPROVAL_INPUT_DRIFT")
                capabilities = compute_job_capabilities(
                    platform=job["platform"],
                    normalized_url=job["normalized_url"],
                    stable_job_id=job["stable_job_id"],
                )
                if not capabilities["can_send_via_connector"]:
                    raise SendConflict("PLATFORM_SEND_UNSUPPORTED")
                resume = (
                    cx.execute(
                        "SELECT r.request_id,r.artifact_json,r.artifact_sha256,m.job_id "
                        "FROM resume_versions r JOIN material_requests m ON m.id=r.request_id WHERE r.id=?",
                        (snapshot["resume_version_id"],),
                    ).fetchone()
                    if snapshot["resume_version_id"]
                    else None
                )
                greeting = cx.execute(
                    "SELECT g.request_id,g.resume_version_id,g.text,g.review_status,m.job_id "
                    "FROM greeting_versions g JOIN material_requests m ON m.id=g.request_id WHERE g.id=?",
                    (snapshot["greeting_version_id"],),
                ).fetchone()
                if (
                    not job
                    or job["availability"] != "active"
                    or not greeting
                    or greeting["job_id"] != job_id
                    or greeting["review_status"] != "ready"
                    or any(
                        job[key] != snapshot["job_ref" if key == "stable_job_id" else key]
                        for key in ("stable_job_id", "title", "company")
                    )
                    or job["normalized_url"] != snapshot["job_url"]
                    or greeting["text"] != snapshot["greeting_text"]
                ):
                    raise SendConflict("APPROVAL_INPUT_DRIFT")
                if snapshot["resume_version_id"] is not None:
                    if (
                        not resume
                        or resume["job_id"] != job_id
                        or sha256_text(resume["artifact_json"]) != resume["artifact_sha256"]
                    ):
                        raise SendConflict("APPROVAL_INPUT_DRIFT")
                    resume_rows = cx.execute(
                        "SELECT r.id,r.artifact_json,r.artifact_sha256 FROM resume_versions r "
                        "JOIN material_requests m ON m.id=r.request_id WHERE m.job_id=? ORDER BY r.seq DESC",
                        (job_id,),
                    ).fetchall()
                    latest_resume_id = next(
                        (str(row["id"]) for row in resume_rows if MaterialRepository._available(row)),
                        None,
                    )
                    if not latest_resume_id or latest_resume_id != snapshot["resume_version_id"]:
                        raise SendConflict("MATERIAL_VERSION_CHANGED")
                latest_greeting = cx.execute(
                    "SELECT g.id FROM greeting_versions g JOIN material_requests m ON m.id=g.request_id "
                    "WHERE m.job_id=? ORDER BY g.seq DESC LIMIT 1",
                    (job_id,),
                ).fetchone()
                if not latest_greeting or latest_greeting["id"] != snapshot["greeting_version_id"]:
                    raise SendConflict("MATERIAL_VERSION_CHANGED")
                task_id = f"send_{uuid.uuid4().hex}"
                raw = canonical_json({**snapshot, "approved_at": now, "batch_id": batch_id})
                try:
                    cx.execute(
                        "INSERT INTO send_tasks(id,batch_id,job_id,resume_version_id,greeting_version_id,"
                        "snapshot_json,snapshot_sha256,status,approved_at,updated_at) "
                        "VALUES(?,?,?,?,?,?,?,'pending',?,?)",
                        (
                            task_id,
                            batch_id,
                            job_id,
                            snapshot["resume_version_id"],
                            snapshot["greeting_version_id"],
                            raw,
                            sha256_text(raw),
                            now,
                            now,
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    raise SendConflict("JOB_SEND_ACTIVE") from exc
                ordinal = 1
                if snapshot["send_images"]:
                    for page in snapshot["pages"]:
                        cx.execute(
                            "INSERT INTO send_steps(task_id,ordinal,kind,content_sha256,status) "
                            "VALUES(?,?,? ,?,'pending')",
                            (task_id, ordinal, "image", page["sha256"]),
                        )
                        ordinal += 1
                cx.execute(
                    "INSERT INTO send_steps(task_id,ordinal,kind,content_sha256,status) "
                    "VALUES(?,?,? ,?,'pending')",
                    (task_id, ordinal, "text", snapshot["greeting_sha256"]),
                )
                ids.append(task_id)
            return [self._task(cx, task_id) for task_id in ids]

    def _task(self, cx: sqlite3.Connection, task_id: str) -> dict[str, Any]:
        row = cx.execute(
            "SELECT t.*,j.stable_job_id,j.company,j.title FROM send_tasks t "
            "JOIN jobs j ON j.id=t.job_id WHERE t.id=?",
            (task_id,),
        ).fetchone()
        if row is None:
            raise KeyError("SEND_TASK_NOT_FOUND")
        result = dict(row)
        raw = result.pop("snapshot_json")
        if sha256_text(raw) != result["snapshot_sha256"]:
            raise SendIntegrityError("SEND_SNAPSHOT_DRIFT")
        result["snapshot"] = json.loads(raw)
        result["steps"] = [
            dict(value)
            for value in cx.execute("SELECT * FROM send_steps WHERE task_id=? ORDER BY ordinal", (task_id,))
        ]
        return result

    def task(self, task_id: str) -> dict[str, Any]:
        with connect(self.path) as cx:
            return self._task(cx, task_id)

    def batch(self, batch_id: str) -> list[dict[str, Any]]:
        with connect(self.path) as cx:
            ids = [row[0] for row in cx.execute("SELECT id FROM send_tasks WHERE batch_id=? ORDER BY seq", (batch_id,))]
            if not ids:
                raise KeyError("SEND_BATCH_NOT_FOUND")
            return [self._task(cx, task_id) for task_id in ids]

    def batch_summary(self, batch_id: str) -> dict[str, int]:
        counts = {
            status: 0
            for status in ("sent", "failed", "paused", "needs_review", "cancelled", "pending", "running", "interrupted")
        }
        with connect(self.path) as cx:
            rows = cx.execute(
                "SELECT status,count(*) AS count FROM send_tasks WHERE batch_id=? GROUP BY status",
                (batch_id,),
            ).fetchall()
            closed = int(
                cx.execute(
                    "SELECT count(*) FROM send_tasks WHERE batch_id=? AND status='failed' AND error_code='JOB_CLOSED'",
                    (batch_id,),
                ).fetchone()[0]
            )
        if not rows:
            raise KeyError("SEND_BATCH_NOT_FOUND")
        for row in rows:
            counts[str(row["status"])] = int(row["count"])
        counts["total"] = sum(counts.values())
        counts["closed"] = closed
        return counts

    def recent(self) -> list[dict[str, Any]]:
        with connect(self.path) as cx:
            ids = [row[0] for row in cx.execute("SELECT id FROM send_tasks ORDER BY seq DESC LIMIT 50")]
            return [self._task(cx, task_id) for task_id in ids]

    def cancel_pending(self, task_id: str) -> dict[str, Any]:
        with transaction(self.path) as cx:
            now = now_text()
            changed = cx.execute(
                "UPDATE send_tasks SET status='cancelled',error_code='USER_CANCELLED',"
                "finished_at=?,updated_at=? "
                "WHERE id=? AND status IN ('pending','failed','interrupted','paused') "
                "AND NOT EXISTS(SELECT 1 FROM send_steps WHERE task_id=? AND status IN ('critical','needs_review'))",
                (now, now, task_id, task_id),
            ).rowcount
            if changed != 1:
                raise SendConflict("SEND_TASK_NOT_CANCELLABLE")
            return self._task(cx, task_id)

    def resume_paused_batch(self, batch_id: str) -> None:
        with transaction(self.path) as cx:
            if not cx.execute("SELECT 1 FROM send_tasks WHERE batch_id=?", (batch_id,)).fetchone():
                raise KeyError("SEND_BATCH_NOT_FOUND")
            if cx.execute(
                "SELECT 1 FROM send_tasks WHERE batch_id=? AND status='needs_review' LIMIT 1",
                (batch_id,),
            ).fetchone():
                raise SendConflict("BATCH_NEEDS_REVIEW")
            cx.execute(
                "UPDATE send_tasks SET status='interrupted',error_code='',updated_at=? "
                "WHERE batch_id=? AND status='paused'",
                (now_text(), batch_id),
            )

    def pause_batch(self, task_id: str, code: str, *, uncertain: bool) -> None:
        with transaction(self.path) as cx:
            task = cx.execute("SELECT batch_id,status FROM send_tasks WHERE id=?", (task_id,)).fetchone()
            if not task or task["status"] != ("needs_review" if uncertain else "running"):
                raise SendIntegrityError("SAFETY_PAUSE_RACE")
            if not uncertain:
                cx.execute(
                    "UPDATE send_tasks SET status='paused',error_code=?,updated_at=? WHERE id=?",
                    (code, now_text(), task_id),
                )
            cx.execute(
                "UPDATE send_tasks SET status='paused',error_code=?,updated_at=? "
                "WHERE batch_id=? AND status='pending'",
                (code, now_text(), task["batch_id"]),
            )

    def claim(self, task_id: str, *, continued: bool) -> dict[str, Any]:
        expected = ("interrupted", "failed") if continued else ("pending",)
        with transaction(self.path) as cx:
            if self.active_collection(cx):
                raise SendConflict("COLLECTION_ACTIVE")
            if cx.execute(
                "SELECT 1 FROM send_tasks WHERE batch_id=(SELECT batch_id FROM send_tasks WHERE id=?) "
                "AND status='paused' LIMIT 1",
                (task_id,),
            ).fetchone():
                raise SendConflict("BATCH_PAUSED")
            placeholders = ",".join("?" for _ in expected)
            count = cx.execute(
                f"UPDATE send_tasks SET status='running',error_code='',started_at=COALESCE(started_at,?),updated_at=? "
                f"WHERE id=? AND status IN ({placeholders})",
                (now_text(), now_text(), task_id, *expected),
            ).rowcount
            if count != 1:
                raise SendConflict("SEND_TASK_NOT_RUNNABLE")
            return self._task(cx, task_id)

    def begin_step(self, task_id: str, step_id: int) -> dict[str, Any]:
        with transaction(self.path) as cx:
            target = cx.execute(
                "SELECT kind FROM send_steps WHERE id=? AND task_id=?",
                (step_id, task_id),
            ).fetchone()
            target_kind = str(target["kind"]) if target else ""
            prior_rows = cx.execute(
                "SELECT kind,status,error_code FROM send_steps WHERE task_id=? AND id<? AND status!='success'",
                (task_id, step_id),
            ).fetchall()
            for prior in prior_rows:
                allowed_fallback = (
                    target_kind == "text"
                    and prior["kind"] == "image"
                    and prior["status"] == "failed"
                    and prior["error_code"] in ALLOWED_IMAGE_FALLBACK_CODES
                )
                if not allowed_fallback:
                    raise SendIntegrityError("STEP_ORDER_INVALID")
            changed = cx.execute(
                "UPDATE send_steps SET status='critical',attempt_count=attempt_count+1,started_at=?,error_code='' "
                "WHERE id=? AND task_id=? AND status IN ('pending','failed') "
                "AND EXISTS(SELECT 1 FROM send_tasks WHERE id=? AND status='running')",
                (now_text(), step_id, task_id, task_id),
            ).rowcount
            if changed != 1:
                raise SendIntegrityError("STEP_NOT_RUNNABLE")
            return dict(cx.execute("SELECT * FROM send_steps WHERE id=?", (step_id,)).fetchone())

    def mark_remaining_image_steps_failed(self, task_id: str, code: str) -> None:
        if code not in ALLOWED_IMAGE_FALLBACK_CODES:
            raise SendIntegrityError("FALLBACK_CODE_INVALID")
        with transaction(self.path) as cx:
            running = cx.execute(
                "SELECT 1 FROM send_tasks WHERE id=? AND status='running'",
                (task_id,),
            ).fetchone()
            if running is None:
                raise SendIntegrityError("SEND_TASK_FINISH_RACE")
            cx.execute(
                "UPDATE send_steps SET status='failed',error_code=?,finished_at=? "
                "WHERE task_id=? AND kind='image' AND status='pending'",
                (code, now_text(), task_id),
            )

    def step_success(self, task_id: str, step_id: int) -> None:
        with transaction(self.path) as cx:
            changed = cx.execute(
                "UPDATE send_steps SET status='success',finished_at=?,error_code='' "
                "WHERE id=? AND task_id=? AND status='critical'",
                (now_text(), step_id, task_id),
            ).rowcount
            if changed != 1:
                raise SendIntegrityError("STEP_COMPLETION_RACE")

    def step_failure(self, task_id: str, step_id: int, code: str, *, uncertain: bool) -> None:
        with transaction(self.path) as cx:
            status = "needs_review" if uncertain else "failed"
            changed = cx.execute(
                "UPDATE send_steps SET status=?,error_code=?,finished_at=? "
                "WHERE id=? AND task_id=? AND status='critical'",
                (status, code, now_text(), step_id, task_id),
            ).rowcount
            if changed != 1:
                raise SendIntegrityError("STEP_COMPLETION_RACE")
            if uncertain:
                cx.execute(
                    "UPDATE send_tasks SET status='needs_review',error_code='OUTCOME_UNKNOWN',updated_at=? WHERE id=?",
                    (now_text(), task_id),
                )

    def mark_job_closed(self, job_id: int) -> bool:
        """Mark an existing formal job closed when real-platform sending finds it unavailable."""
        with transaction(self.path) as cx:
            changed = cx.execute(
                "UPDATE jobs SET availability='closed',updated_at=? WHERE id=? AND availability!='closed'",
                (now_text(), job_id),
            ).rowcount
        return changed > 0

    def count_sent_today(self, *, clock=None) -> int:
        day = quota_date(clock)
        with connect(self.path) as cx:
            return int(
                cx.execute(
                    "SELECT count(*) FROM send_tasks WHERE status='sent' AND substr(COALESCE(finished_at, updated_at), 1, 10)=?",
                    (day,),
                ).fetchone()[0]
            )

    def finish(self, task_id: str, *, success: bool, error_code: str = "") -> None:
        with transaction(self.path) as cx:
            row = cx.execute("SELECT job_id,snapshot_json FROM send_tasks WHERE id=? AND status='running'", (task_id,)).fetchone()
            if row is None:
                raise SendIntegrityError("SEND_TASK_FINISH_RACE")
            status = "sent" if success else "failed"
            snapshot = json.loads(row["snapshot_json"])
            all_images_sent = False
            if success:
                steps = cx.execute(
                    "SELECT kind,content_sha256,status,error_code FROM send_steps WHERE task_id=? ORDER BY ordinal",
                    (task_id,),
                ).fetchall()
                expected = ([("image", page["sha256"]) for page in snapshot["pages"]] if snapshot["send_images"] else []) + [
                    ("text", snapshot["greeting_sha256"])
                ]
                if [(step["kind"], step["content_sha256"]) for step in steps] != expected:
                    raise SendIntegrityError("SEND_STEPS_INCOMPLETE")
                for step in steps:
                    if step["status"] == "success":
                        continue
                    if (
                        step["kind"] == "image"
                        and step["status"] == "failed"
                        and step["error_code"] in ALLOWED_IMAGE_FALLBACK_CODES
                    ):
                        continue
                    raise SendIntegrityError("SEND_STEPS_INCOMPLETE")
                if not any(step["kind"] == "text" and step["status"] == "success" for step in steps):
                    raise SendIntegrityError("SEND_STEPS_INCOMPLETE")
                all_images_sent = bool(snapshot["send_images"]) and all(
                    step["status"] == "success" for step in steps if step["kind"] == "image"
                )
            finished_at = now_text()
            stored_error_code = (
                (error_code if error_code in SEND_NOTICE_CODES else "")
                if success
                else (error_code or "STEP_FAILED")
            )
            cx.execute(
                "UPDATE send_tasks SET status=?,error_code=?,finished_at=?,updated_at=? WHERE id=?",
                (status, stored_error_code, finished_at, finished_at, task_id),
            )
            if success:
                current, _ = _effective_status(cx, int(row["job_id"]))
                if current == "pending_contact":
                    earlier_send = cx.execute(
                        "SELECT 1 FROM send_tasks WHERE job_id=? AND status='sent' AND id<>? LIMIT 1",
                        (row["job_id"], task_id),
                    ).fetchone()
                    if not earlier_send:
                        cx.execute(
                            """INSERT INTO job_followup_status_versions(job_id,status,previous_status,source,note,created_at)
                            VALUES(?,'awaiting_reply',?,'send',?,?)""",
                            (row["job_id"], current, "图文" if all_images_sent else "仅文字", finished_at),
                        )

    def resolve_step(self, task_id: str, *, confirmed_sent: bool) -> dict[str, Any]:
        with transaction(self.path) as cx:
            task = self._task(cx, task_id)
            steps = [step for step in task["steps"] if step["status"] == "needs_review"]
            if task["status"] != "needs_review" or len(steps) != 1:
                raise SendConflict("RESOLUTION_NOT_AVAILABLE")
            step = steps[0]
            cx.execute(
                "UPDATE send_steps SET status=?,error_code=?,finished_at=? WHERE id=?",
                (
                    "success" if confirmed_sent else "failed",
                    "USER_VERIFIED_SENT" if confirmed_sent else "USER_VERIFIED_NOT_SENT",
                    now_text(),
                    step["id"],
                ),
            )
            cx.execute(
                "UPDATE send_tasks SET status='interrupted',error_code='',updated_at=? WHERE id=?",
                (now_text(), task_id),
            )
            return self._task(cx, task_id)

    def followup(
        self,
        job_id: int,
        action: str,
        expected_version_seq: int,
        *,
        resume_version_id: str | None = None,
    ) -> dict[str, Any]:
        with transaction(self.path) as cx:
            if not cx.execute("SELECT 1 FROM jobs WHERE id=?", (job_id,)).fetchone():
                raise KeyError("JOB_NOT_FOUND")
            current, seq = _effective_status(cx, job_id)
            if expected_version_seq != seq:
                raise SendConflict("FOLLOWUP_VERSION_CONFLICT")
            if action not in FOLLOWUP_TRANSITIONS.get(current, ()):
                raise SendConflict("FOLLOWUP_TRANSITION_INVALID")
            new_status = action
            if action == "restore":
                row = cx.execute(
                    "SELECT previous_status FROM job_followup_status_versions WHERE seq=?",
                    (seq,),
                ).fetchone()
                previous = row[0] if row else None
                if current != "hidden" and not previous:
                    previous = "pending_contact"
                if previous not in FOLLOWUP_TRANSITIONS or previous == "hidden":
                    raise SendIntegrityError("FOLLOWUP_RESTORE_STATUS_INVALID")
                new_status = previous
            bound_resume_id: str | None = None
            if resume_version_id is not None:
                cleaned_resume_id = str(resume_version_id).strip()
                if new_status not in {"awaiting_reply", "communicating", "interviewable"}:
                    raise SendConflict("RESUME_BINDING_NOT_ALLOWED_FOR_STATUS")
                if not cleaned_resume_id:
                    raise SendConflict("RESUME_VERSION_INVALID_FOR_JOB")
                valid_resume = cx.execute(
                    """SELECT 1
                    FROM resume_versions r
                    JOIN material_requests m ON m.id = r.request_id
                    WHERE r.id = ?
                      AND m.job_id = ?
                      AND m.resume_status = 'success'
                      AND m.status IN ('completed', 'partial')
                      AND json_extract(r.artifact_json, '$.cleanup.status') IS NULL""",
                    (cleaned_resume_id, job_id),
                ).fetchone()
                if valid_resume is None:
                    raise SendConflict("RESUME_VERSION_INVALID_FOR_JOB")
                bound_resume_id = cleaned_resume_id
            cursor = cx.execute(
                """INSERT INTO job_followup_status_versions(job_id,status,previous_status,source,created_at,resume_version_id)
                VALUES(?,?,?,'manual',?,?)""",
                (job_id, new_status, current, now_text(), bound_resume_id),
            )
            return {
                "job_id": job_id,
                "status": new_status,
                "previous_status": current,
                "version_seq": cursor.lastrowid,
                "resume_version_id": bound_resume_id,
            }

    def transition_awaiting_to_communicating(self, job_id: int, note: str = "") -> dict[str, Any] | None:
        """Transition a single awaiting_reply job to communicating after detecting a genuine HR reply."""
        with transaction(self.path) as cx:
            if not cx.execute("SELECT 1 FROM jobs WHERE id=?", (job_id,)).fetchone():
                return None
            current, _ = _effective_status(cx, job_id)
            if current != "awaiting_reply":
                return None
            safe_note = (note or "").strip()[:200]
            cursor = cx.execute(
                """INSERT INTO job_followup_status_versions(job_id,status,previous_status,source,note,created_at)
                VALUES(?, 'communicating', 'awaiting_reply', 'send', ?, ?)""",
                (job_id, safe_note, now_text()),
            )
            return {
                "job_id": job_id,
                "status": "communicating",
                "previous_status": "awaiting_reply",
                "version_seq": cursor.lastrowid,
            }

    def transition_to_rejected(self, job_id: int, note: str = "") -> dict[str, Any] | None:
        """Transition an awaiting_reply or communicating job to rejected after high-confidence rejection detection."""
        with transaction(self.path) as cx:
            if not cx.execute("SELECT 1 FROM jobs WHERE id=?", (job_id,)).fetchone():
                return None
            current, _ = _effective_status(cx, job_id)
            if current not in {"awaiting_reply", "communicating"}:
                return None
            safe_note = (note or "").strip()[:200]
            cursor = cx.execute(
                """INSERT INTO job_followup_status_versions(job_id,status,previous_status,source,note,created_at)
                VALUES(?, 'rejected', ?, 'send', ?, ?)""",
                (job_id, current, safe_note, now_text()),
            )
            return {
                "job_id": job_id,
                "status": "rejected",
                "previous_status": current,
                "version_seq": cursor.lastrowid,
            }

    def successful_send_types(self, job_ids: list[int]) -> dict[int, str]:
        if not job_ids:
            return {}
        placeholders = ",".join("?" for _ in job_ids)
        with connect(self.path) as cx:
            rows = cx.execute(
                f"""SELECT t.id,t.job_id,t.snapshot_json,t.snapshot_sha256 FROM send_tasks t
                WHERE t.job_id IN ({placeholders}) AND t.status='sent'
                AND EXISTS(SELECT 1 FROM send_steps s WHERE s.task_id=t.id AND s.kind='text' AND s.status='success')
                AND NOT EXISTS(
                    SELECT 1 FROM send_steps s WHERE s.task_id=t.id AND s.status!='success'
                    AND NOT (
                        s.kind='image' AND s.status='failed'
                        AND s.error_code IN ('IMAGE_INPUT_MISSING','STARTCHAT_REDIRECT_UNAVAILABLE','PRESET_GREETING_SKIPPED_IMAGE')
                    )
                )
                ORDER BY t.seq DESC""",
                job_ids,
            ).fetchall()
            result: dict[int, str] = {}
            for row in rows:
                job_id = int(row["job_id"])
                if job_id in result:
                    continue
                raw = str(row["snapshot_json"])
                if sha256_text(raw) != row["snapshot_sha256"]:
                    raise SendIntegrityError("SEND_SNAPSHOT_DRIFT")
                snapshot = json.loads(raw)
                steps = cx.execute(
                    "SELECT kind,content_sha256,status FROM send_steps WHERE task_id=? ORDER BY ordinal",
                    (row["id"],),
                ).fetchall()
                expected = ([("image", page["sha256"]) for page in snapshot.get("pages", [])] if snapshot.get("send_images") else []) + [
                    ("text", snapshot.get("greeting_sha256"))
                ]
                if [(step["kind"], step["content_sha256"]) for step in steps] != expected:
                    raise SendIntegrityError("SEND_STEPS_SNAPSHOT_MISMATCH")
                all_images_sent = bool(snapshot.get("send_images")) and all(
                    step["status"] == "success" for step in steps if step["kind"] == "image"
                )
                result[job_id] = "image_text" if all_images_sent else "text_only"
            return result

    def status_for_jobs(self, job_ids: list[int]) -> dict[int, dict[str, Any]]:
        with connect(self.path) as cx:
            result = {}
            for job_id in job_ids:
                status, seq = _effective_status(cx, job_id)
                updated_at = (
                    cx.execute(
                        "SELECT created_at FROM job_followup_status_versions WHERE seq=?",
                        (seq,),
                    ).fetchone()[0]
                    if seq
                    else None
                )
                bound_row = cx.execute(
                    "SELECT resume_version_id FROM job_followup_status_versions "
                    "WHERE job_id=? AND resume_version_id IS NOT NULL ORDER BY seq DESC LIMIT 1",
                    (job_id,),
                ).fetchone()
                result[job_id] = {
                    "status": status,
                    "version_seq": seq,
                    "status_updated_at": updated_at,
                    "resume_version_id": str(bound_row[0]) if bound_row else None,
                }
            return result
