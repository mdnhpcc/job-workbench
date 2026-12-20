from __future__ import annotations

import hashlib
import logging
import random
import threading
import time
from collections.abc import Callable
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from typing import Any

from backend.job_bindings import upsert_job_chat_binding
from backend.observability import RuntimeObservability
from backend.sending.connector import BeforeActionFailure, JobClosedFailure, SafetyStop, UnknownOutcome
from backend.sending.repository import SendConflict, SendRepository
from backend.settings.connectivity import evaluate_send_window, sample_batch_interval

logger = logging.getLogger(__name__)

_IMAGE_FALLBACK_NOTICE: dict[str, str] = {
    "IMAGE_INPUT_MISSING": "IMAGE_FALLBACK_NO_UPLOAD",
    "STARTCHAT_REDIRECT_UNAVAILABLE": "IMAGE_FALLBACK_FIRST_CONTACT_POPUP",
}
_NON_RETRYABLE_BEFORE_ACTION_CODES: frozenset[str] = frozenset({
    "HR_ALREADY_CONTACTED_OTHER_JOB",
})
_BINDING_KEYS = ("hr_name", "hr_title", "hr_active", "encrypt_boss_id", "observed_company")


class SendExecutionActive(RuntimeError):
    pass


class SendPolicyBlocked(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(code)
        self.code = code
        self.message = message


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class SendService:
    def __init__(
        self,
        repository: SendRepository,
        renderer: Any,
        connector: Any,
        execution_lock: threading.Lock,
        *,
        artifact_cleanup_lock: threading.Lock | None = None,
        risk_cooldown_store: Any = None,
        observability: RuntimeObservability | None = None,
        policy_store: Any = None,
        adapter_mode: str = "disabled",
        clock: Callable[[], datetime] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        rng: random.Random | None = None,
    ):
        self.repository = repository
        self.renderer = renderer
        self.connector = connector
        self.execution_lock = execution_lock
        self.artifact_cleanup_lock = artifact_cleanup_lock
        self.risk_cooldown_store = risk_cooldown_store
        self.observability = observability
        self.policy_store = policy_store
        self.adapter_mode = adapter_mode
        self._clock = clock
        self._sleep_fn = sleep_fn
        self._rng = rng

    def _ensure_not_in_cooldown(self) -> None:
        if self.risk_cooldown_store is None:
            return
        state = self.risk_cooldown_store.status(clock=self._clock)
        if state.get("active"):
            raise SendPolicyBlocked(
                "RISK_COOLDOWN_ACTIVE",
                self.risk_cooldown_store.format_block_message(state),
            )

    def _enforce_policy_before_send(self) -> dict[str, Any] | None:
        if self.policy_store is None or self.adapter_mode != "production":
            return None
        policy = self.policy_store.read()
        now = self._clock() if self._clock is not None else None
        win = evaluate_send_window(policy, now=now)
        if not win["allowed"]:
            raise SendPolicyBlocked("OUTSIDE_SEND_WINDOW", win["message"])
        sent = self.repository.count_sent_today(clock=self._clock)
        if sent >= policy["daily_send_limit"]:
            raise SendPolicyBlocked(
                "DAILY_SEND_LIMIT_REACHED",
                f"今日发送已达上限（{sent}/{policy['daily_send_limit']}），请明日再试或调整每日上限。",
            )
        return policy

    def _run_task_sequence(
        self,
        tasks: list[dict[str, Any]],
        *,
        allowed_statuses: set[str],
        continued_for: Callable[[dict[str, Any]], bool],
    ) -> None:
        sent_in_batch = 0
        for task in tasks:
            if task["status"] not in allowed_statuses:
                continue
            if sent_in_batch > 0 and self.adapter_mode == "production" and self.policy_store is not None:
                policy = self.policy_store.read()
                now = self._clock() if self._clock is not None else None
                if not evaluate_send_window(policy, now=now)["allowed"]:
                    break
                if self.repository.count_sent_today(clock=self._clock) >= policy["daily_send_limit"]:
                    break
                wait_seconds = sample_batch_interval(policy, rng=self._rng)
                (self._sleep_fn or time.sleep)(wait_seconds)
            if self._execute(task["id"], continued=continued_for(task)):
                break
            if self.repository.task(task["id"])["status"] == "sent":
                sent_in_batch += 1

    def approve(self, batch_id: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not self.execution_lock.acquire(blocking=False):
            raise SendExecutionActive("EXECUTION_ACTIVE")
        try:
            try:
                existing = self.repository.batch(batch_id)
            except KeyError:
                existing = None
            if existing is not None:
                keys = ("job_id", "resume_version_id", "greeting_version_id", "send_images")
                if [{key: task["snapshot"][key] for key in keys} for task in existing] != [{key: item[key] for key in keys} for item in items]:
                    raise SendConflict("IDEMPOTENCY_KEY_CONFLICT")
                return existing
            cleanup_ctx = self.artifact_cleanup_lock if self.artifact_cleanup_lock is not None else nullcontext()
            with cleanup_ctx:
                snapshots = self.repository.prepare(items, self.renderer)
                approved = self.repository.approve(batch_id, snapshots)
            if self.observability is not None:
                self.observability.log_safety_audit(
                    module="sending",
                    batch_id=batch_id,
                    event_kind="send_approved",
                    item_count=len(approved),
                )
            return approved
        finally:
            self.execution_lock.release()

    def run_batch(self, batch_id: str) -> list[dict[str, Any]]:
        if not self.execution_lock.acquire(blocking=False):
            raise SendExecutionActive("EXECUTION_ACTIVE")
        try:
            tasks = self.repository.batch(batch_id)
            if not any(task["status"] == "pending" for task in tasks):
                raise SendConflict("SEND_BATCH_NOT_RUNNABLE")
            if any(task["status"] in {"paused", "needs_review"} for task in tasks):
                raise SendConflict("BATCH_PAUSED_OR_NEEDS_REVIEW")
            self._ensure_not_in_cooldown()
            self._enforce_policy_before_send()
            self._run_task_sequence(
                tasks,
                allowed_statuses={"pending"},
                continued_for=lambda _task: False,
            )
            return self.repository.batch(batch_id)
        finally:
            self.execution_lock.release()

    def continue_task(self, task_id: str) -> dict[str, Any]:
        if not self.execution_lock.acquire(blocking=False):
            raise SendExecutionActive("EXECUTION_ACTIVE")
        try:
            self._ensure_not_in_cooldown()
            self._enforce_policy_before_send()
            self._execute(task_id, continued=True)
            return self.repository.task(task_id)
        finally:
            self.execution_lock.release()

    def continue_batch(self, batch_id: str) -> list[dict[str, Any]]:
        if not self.execution_lock.acquire(blocking=False):
            raise SendExecutionActive("EXECUTION_ACTIVE")
        try:
            tasks = self.repository.batch(batch_id)
            if any(task["status"] == "needs_review" for task in tasks):
                raise SendConflict("BATCH_NEEDS_REVIEW")
            if not any(task["status"] in {"pending", "interrupted", "failed", "paused"} for task in tasks):
                raise SendConflict("SEND_BATCH_NOT_RUNNABLE")
            self._ensure_not_in_cooldown()
            self._enforce_policy_before_send()
            self.repository.resume_paused_batch(batch_id)
            tasks = self.repository.batch(batch_id)
            if not any(task["status"] in {"pending", "interrupted", "failed"} for task in tasks):
                raise SendConflict("SEND_BATCH_NOT_RUNNABLE")
            self._run_task_sequence(
                tasks,
                allowed_statuses={"pending", "interrupted", "failed"},
                continued_for=lambda task: task["status"] != "pending",
            )
            return self.repository.batch(batch_id)
        finally:
            self.execution_lock.release()

    def cancel_task(self, task_id: str) -> dict[str, Any]:
        return self.repository.cancel_pending(task_id)

    def _persist_binding(self, snapshot: dict[str, Any], binding_info: dict[str, str]) -> None:
        if not binding_info:
            return
        fields = {key: str(binding_info.get(key) or "").strip() for key in _BINDING_KEYS}
        if not any(fields.values()):
            return
        try:
            upsert_job_chat_binding(
                self.repository.path,
                int(snapshot["job_id"]),
                hr_name=fields["hr_name"],
                hr_title=fields["hr_title"],
                hr_active=fields["hr_active"],
                encrypt_boss_id=fields["encrypt_boss_id"],
                observed_company=fields["observed_company"],
                source="sending",
            )
        except Exception as exc:
            logger.warning(
                "send_binding_persist_failed job_id=%s error_type=%s",
                snapshot.get("job_id"),
                type(exc).__name__,
            )

    def _execute(self, task_id: str, *, continued: bool) -> bool:
        task = self.repository.claim(task_id, continued=continued)
        snapshot = task["snapshot"]
        pages = snapshot["pages"] if snapshot["send_images"] else []
        has_text_step = any(s["kind"] == "text" for s in task["steps"])
        fallback_notice_code: str | None = None
        binding_info: dict[str, str] = {}
        if continued:
            image_steps = [s for s in task["steps"] if s["kind"] == "image"]
            if image_steps and all(
                s["status"] == "failed" and s["error_code"] in _IMAGE_FALLBACK_NOTICE
                for s in image_steps
            ):
                fallback_notice_code = _IMAGE_FALLBACK_NOTICE[image_steps[0]["error_code"]]

        session_cm = (
            self.connector.open_session(snapshot)
            if hasattr(self.connector, "open_session")
            else nullcontext(None)
        )
        with session_cm as session:
            for step in task["steps"]:
                if step["status"] == "success":
                    continue
                if step["kind"] == "image" and fallback_notice_code is not None:
                    continue
                if step["status"] not in {"pending", "failed"}:
                    raise SendConflict("STEP_NEEDS_REVIEW")
                for retry in range(2):
                    begun = self.repository.begin_step(task_id, step["id"])
                    try:
                        try:
                            if step["kind"] == "image":
                                page = pages[step["ordinal"] - 1]
                                path = self.renderer.verify_page(Path(page["path"]), page["sha256"])
                                if file_sha256(path) != begun["content_sha256"] or path.stat().st_size != page["bytes"]:
                                    raise BeforeActionFailure("IMAGE_DRIFT")
                                content: str | Path = path
                            else:
                                content = snapshot["greeting_text"]
                                if hashlib.sha256(content.encode("utf-8")).hexdigest() != begun["content_sha256"]:
                                    raise BeforeActionFailure("TEXT_DRIFT")
                        except Exception as exc:
                            raise BeforeActionFailure("FROZEN_CONTENT_INVALID") from exc
                        if session is not None:
                            outcome = session.perform(step["kind"], content)
                        else:
                            outcome = self.connector.perform(snapshot, step["kind"], content)
                    except UnknownOutcome as exc:
                        logger.warning(
                            "send_outcome_unknown task_id=%s step_id=%s code=%s attempt=%s",
                            task_id,
                            step["id"],
                            str(exc),
                            retry + 1,
                        )
                        self.repository.step_failure(task_id, step["id"], str(exc), uncertain=True)
                        if self.observability is not None:
                            self.observability.log_safety_audit(
                                module="sending",
                                task_id=task_id,
                                batch_id=task.get("batch_id", ""),
                                event_kind="send_outcome_unknown",
                                reason_code=str(exc),
                                uncertain=True,
                            )
                        return False
                    except SafetyStop as exc:
                        logger.warning(
                            "send_safety_stop task_id=%s step_id=%s code=%s uncertain=%s",
                            task_id,
                            step["id"],
                            str(exc),
                            bool(exc.uncertain),
                        )
                        self.repository.step_failure(task_id, step["id"], str(exc), uncertain=exc.uncertain)
                        self.repository.pause_batch(task_id, str(exc), uncertain=exc.uncertain)
                        cooldown_state = None
                        if self.risk_cooldown_store is not None:
                            cooldown_state = self.risk_cooldown_store.trigger(
                                "sending",
                                str(exc),
                                clock=self._clock,
                            )
                        if self.observability is not None:
                            self.observability.log_safety_audit(
                                module="sending",
                                task_id=task_id,
                                batch_id=task.get("batch_id", ""),
                                event_kind="send_safety_stop",
                                reason_code=str(exc),
                                uncertain=bool(exc.uncertain),
                                cooldown_minutes=cooldown_state.get("remaining_minutes") if cooldown_state else None,
                                cooldown_until=cooldown_state.get("expires_at") if cooldown_state else None,
                            )
                        return True
                    except JobClosedFailure:
                        logger.warning(
                            "send_job_closed task_id=%s step_id=%s code=JOB_CLOSED attempt=%s",
                            task_id,
                            step["id"],
                            retry + 1,
                        )
                        self.repository.mark_job_closed(int(snapshot["job_id"]))
                        self.repository.step_failure(task_id, step["id"], "JOB_CLOSED", uncertain=False)
                        self.repository.finish(task_id, success=False, error_code="JOB_CLOSED")
                        if self.observability is not None:
                            self.observability.log_safety_audit(
                                module="sending",
                                task_id=task_id,
                                batch_id=task.get("batch_id", ""),
                                event_kind="send_job_closed",
                                reason_code="JOB_CLOSED",
                                uncertain=False,
                            )
                        return False
                    except BeforeActionFailure as exc:
                        code = str(exc)
                        if step["kind"] == "image" and code in _IMAGE_FALLBACK_NOTICE and has_text_step:
                            notice = _IMAGE_FALLBACK_NOTICE[code]
                            logger.warning(
                                "send_image_fallback_to_text task_id=%s step_id=%s code=%s notice=%s",
                                task_id,
                                step["id"],
                                code,
                                notice,
                            )
                            self.repository.step_failure(task_id, step["id"], code, uncertain=False)
                            self.repository.mark_remaining_image_steps_failed(task_id, code)
                            fallback_notice_code = notice
                            break
                        logger.warning(
                            "send_before_action_failure task_id=%s step_id=%s code=%s attempt=%s",
                            task_id,
                            step["id"],
                            code,
                            retry + 1,
                        )
                        self.repository.step_failure(task_id, step["id"], code, uncertain=False)
                        if code in _NON_RETRYABLE_BEFORE_ACTION_CODES or retry == 1:
                            self.repository.finish(task_id, success=False, error_code=code)
                            if self.observability is not None:
                                self.observability.log_safety_audit(
                                    module="sending",
                                    task_id=task_id,
                                    batch_id=task.get("batch_id", ""),
                                    event_kind="send_before_action_failure",
                                    reason_code=code,
                                    uncertain=False,
                                )
                            return False
                    except Exception as exc:
                        logger.warning(
                            "send_outcome_unknown task_id=%s step_id=%s code=OUTCOME_UNKNOWN error_type=%s",
                            task_id,
                            step["id"],
                            type(exc).__name__,
                        )
                        # A failure after entering the critical section cannot be classified as safe to retry.
                        self.repository.step_failure(task_id, step["id"], "OUTCOME_UNKNOWN", uncertain=True)
                        if self.observability is not None:
                            self.observability.log_safety_audit(
                                module="sending",
                                task_id=task_id,
                                batch_id=task.get("batch_id", ""),
                                event_kind="send_outcome_unknown",
                                reason_code="OUTCOME_UNKNOWN",
                                uncertain=True,
                            )
                        return False
                    else:
                        if isinstance(outcome, dict) and isinstance(outcome.get("binding_info"), dict):
                            for bkey in _BINDING_KEYS:
                                bval = str(outcome["binding_info"].get(bkey) or "").strip()
                                if bval:
                                    binding_info[bkey] = bval
                        if isinstance(outcome, dict) and outcome.get("preset_greeting_used") is True:
                            if step["kind"] == "text":
                                self.repository.step_success(task_id, step["id"])
                                notice_code = "PRESET_GREETING_USED"
                            else:
                                self.repository.step_failure(
                                    task_id, step["id"], "PRESET_GREETING_SKIPPED_IMAGE", uncertain=False
                                )
                                self.repository.mark_remaining_image_steps_failed(
                                    task_id, "PRESET_GREETING_SKIPPED_IMAGE"
                                )
                                text_step = next((s for s in task["steps"] if s["kind"] == "text"), None)
                                if text_step is not None and text_step["status"] != "success":
                                    self.repository.begin_step(task_id, text_step["id"])
                                    self.repository.step_success(task_id, text_step["id"])
                                notice_code = "PRESET_GREETING_WITH_IMAGE_SKIPPED"
                            logger.warning(
                                "send_preset_greeting_confirmed task_id=%s step_id=%s notice=%s",
                                task_id,
                                step["id"],
                                notice_code,
                            )
                            self.repository.finish(task_id, success=True, error_code=notice_code)
                            self._persist_binding(snapshot, binding_info)
                            if self.observability is not None:
                                self.observability.log_safety_audit(
                                    module="sending",
                                    task_id=task_id,
                                    batch_id=snapshot.get("batch_id", ""),
                                    event_kind="send_completed",
                                    reason_code=notice_code,
                                )
                            return False
                        self.repository.step_success(task_id, step["id"])
                        break
            self.repository.finish(task_id, success=True, error_code=fallback_notice_code or "")
            self._persist_binding(snapshot, binding_info)
            if self.observability is not None:
                self.observability.log_safety_audit(
                    module="sending",
                    task_id=task_id,
                    batch_id=snapshot.get("batch_id", ""),
                    event_kind="send_completed",
                    reason_code=fallback_notice_code or "",
                )
            return False
