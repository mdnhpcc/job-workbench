from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from typing import Any

from backend.observability import RuntimeObservability, prompt_fingerprint
from backend.reviews.contract import validate_review_response
from backend.reviews.input_builder import build_correction_message, build_user_message, sha256_text
from backend.reviews.prompts import (
    PROMPT_READABLE_VERSION,
    build_system_prompt_for_input,
    prompt_flags_for_input,
)
from backend.reviews.repository import ReviewIntegrityError, ReviewRepository
from backend.reviews.reviewer import ReviewInvocationError, ReviewRequest, Reviewer

MAX_ITEM_ATTEMPTS = 3
CONSECUTIVE_TRANSIENT_BREAK_THRESHOLD = 3
DEFAULT_RETRY_BACKOFF_RANGE = (2.0, 3.0)


class ReviewExecutionActive(RuntimeError):
    pass


class ReviewService:
    def __init__(
        self,
        repository: ReviewRepository,
        reviewer: Reviewer,
        *,
        material_service: Any | None = None,
        observability: RuntimeObservability | None = None,
        backoff_sleep: Callable[[float], None] | None = None,
        retry_backoff_range: tuple[float, float] = DEFAULT_RETRY_BACKOFF_RANGE,
    ):
        self.repository = repository
        self.reviewer = reviewer
        self.material_service = material_service
        self.observability = observability
        self._backoff_sleep = backoff_sleep or time.sleep
        self._retry_backoff_range = retry_backoff_range
        self._state_lock = threading.Lock()
        self._active_batch_id: str | None = None
        self._thread: threading.Thread | None = None

    def create_batch(
        self,
        *,
        mode: str,
        job_ids: list[int],
        quantity: int | None,
        search: str,
        filter_by_salary: bool = False,
        reasoning_effort: str = "high",
        auto_generate_greetings: bool = True,
    ) -> dict[str, Any]:
        return self.repository.create_batch(
            mode=mode,
            job_ids=job_ids,
            quantity=quantity,
            search=search,
            filter_by_salary=filter_by_salary,
            reasoning_effort=reasoning_effort,
            auto_generate_greetings=auto_generate_greetings,
        )

    def run(self, batch_id: str) -> dict[str, Any]:
        with self._state_lock:
            if self._active_batch_id is not None:
                raise ReviewExecutionActive("REVIEW_EXECUTION_ACTIVE")
            self._active_batch_id = batch_id
            try:
                item_ids = self.repository.claim_batch(batch_id)
            except Exception:
                self._active_batch_id = None
                raise
            thread = threading.Thread(target=self._execute_batch, args=(batch_id, item_ids), name=f"review-{batch_id[-8:]}", daemon=False)
            self._thread = thread
            thread.start()
        return self.repository.batch(batch_id)

    def _backoff_delay(self) -> float:
        low, high = self._retry_backoff_range
        return random.uniform(float(low), float(high))

    def _invoke_with_transient_retry(
        self,
        make_request: Callable[[int], ReviewRequest],
        stop_event: threading.Event,
        budget: dict[str, int],
    ) -> str:
        """Invoke reviewer once, allowing at most 1 transient retry within MAX_ITEM_ATTEMPTS."""
        while True:
            if stop_event.is_set():
                raise ReviewInvocationError("BATCH_CIRCUIT_BROKEN", stop_batch=True, error_category="systemic")
            if budget["attempts"] >= MAX_ITEM_ATTEMPTS:
                raise ReviewInvocationError("ITEM_ATTEMPT_LIMIT_REACHED", stop_batch=False, error_category="transient")
            budget["attempts"] += 1
            request = make_request(budget["attempts"])
            try:
                return self.reviewer.review(request)
            except ReviewInvocationError as exc:
                if exc.stop_batch:
                    stop_event.set()
                    raise
                if exc.retryable and budget["transient_retries"] < 1 and budget["attempts"] < MAX_ITEM_ATTEMPTS:
                    budget["transient_retries"] += 1
                    self._backoff_sleep(self._backoff_delay())
                    if stop_event.is_set():
                        raise ReviewInvocationError("BATCH_CIRCUIT_BROKEN", stop_batch=True, error_category="systemic") from None
                    continue
                raise
            except Exception:
                # Fail-Closed: unexpected non-classified exceptions trigger immediate batch circuit break.
                stop_event.set()
                raise ReviewInvocationError("REVIEW_EXECUTION_FAILED", stop_batch=True, error_category="systemic") from None

    @staticmethod
    def _logical_invocations(attempts: int, correction_count: int) -> int:
        """Map actual HTTP attempts (0..3) onto review_items.invocation_count CHECK(0..2)."""
        return 0 if attempts == 0 else min(2, 1 + correction_count)

    def _execute_item(self, item_id: int, stop_event: threading.Event, *, reasoning_effort: str = "high") -> tuple[str, str]:
        budget = {"attempts": 0, "transient_retries": 0}
        correction_count = 0
        try:
            if stop_event.is_set():
                return "stopped", ""
            item = self.repository.claim_item(item_id)
            if stop_event.is_set():
                self.repository.complete_failure(item_id, "BATCH_CIRCUIT_BROKEN", invocation_count=0, correction_count=0)
                return "stopped", ""
            review_input = self.repository.validate_frozen_input(item)
            ingest_mode = str(item.get("ingest_mode") or "")
            ref_id = str(review_input.get("job_ref", item_id))
            system_prompt = build_system_prompt_for_input(review_input)
            flags = prompt_flags_for_input(review_input)
            prompt_hash = prompt_fingerprint(system_prompt)
            user_prompt = build_user_message(review_input)
            response = self._invoke_with_transient_retry(
                lambda attempt: ReviewRequest(
                    system_prompt,
                    user_prompt,
                    review_input,
                    reasoning_effort=reasoning_effort,
                    thinking_enabled=True,
                    prompt_version=PROMPT_READABLE_VERSION,
                    flags=flags,
                    ref_id=ref_id,
                    attempt=attempt,
                    ingest_mode=ingest_mode,
                ),
                stop_event,
                budget,
            )
            if not isinstance(response, str) or not response.strip():
                self.repository.complete_failure(
                    item_id,
                    "EMPTY_RESPONSE",
                    invocation_count=self._logical_invocations(budget["attempts"], correction_count),
                    correction_count=0,
                )
                return "transient_failed", ""
            validated = validate_review_response(response, review_input)
            if not validated.valid:
                if self.observability is not None:
                    self.observability.log_validation_correction(
                        stage="review",
                        ref_id=ref_id,
                        attempt=budget["attempts"],
                        error_codes=list(validated.error_codes),
                        field_error_count=len(validated.error_codes),
                        response_sha256=sha256_text(response),
                        corrected=False,
                        prompt_version=PROMPT_READABLE_VERSION,
                        prompt_hash=prompt_hash,
                    )
                if budget["attempts"] < MAX_ITEM_ATTEMPTS and not stop_event.is_set():
                    correction_count = 1
                    correction = build_correction_message(validated.error_messages or validated.error_codes)
                    response = self._invoke_with_transient_retry(
                        lambda attempt: ReviewRequest(
                            system_prompt,
                            user_prompt,
                            review_input,
                            correction,
                            reasoning_effort="low",
                            thinking_enabled=True,
                            prompt_version=PROMPT_READABLE_VERSION,
                            flags=flags,
                            ref_id=ref_id,
                            attempt=attempt,
                            ingest_mode=ingest_mode,
                        ),
                        stop_event,
                        budget,
                    )
                    if not isinstance(response, str) or not response.strip():
                        self.repository.complete_failure(
                            item_id,
                            "EMPTY_RESPONSE",
                            invocation_count=self._logical_invocations(budget["attempts"], correction_count),
                            correction_count=correction_count,
                        )
                        return "transient_failed", ""
                    validated = validate_review_response(response, review_input)
                    if self.observability is not None and not validated.valid:
                        self.observability.log_validation_correction(
                            stage="review",
                            ref_id=ref_id,
                            attempt=budget["attempts"],
                            error_codes=list(validated.error_codes),
                            field_error_count=len(validated.error_codes),
                            response_sha256=sha256_text(response),
                            corrected=False,
                            prompt_version=PROMPT_READABLE_VERSION,
                            prompt_hash=prompt_hash,
                        )
            if not validated.valid or validated.normalized is None:
                self.repository.complete_failure(
                    item_id,
                    "OUTPUT_CONTRACT_INVALID",
                    invocation_count=self._logical_invocations(budget["attempts"], correction_count),
                    correction_count=correction_count,
                )
                return "failed", ""
            if correction_count > 0 and self.observability is not None:
                self.observability.log_validation_correction(
                    stage="review",
                    ref_id=ref_id,
                    attempt=budget["attempts"],
                    error_codes=[],
                    field_error_count=0,
                    response_sha256=sha256_text(response),
                    corrected=True,
                    prompt_version=PROMPT_READABLE_VERSION,
                    prompt_hash=prompt_hash,
                )
            for dg in validated.benefit_downgrades:
                if self.observability is not None:
                    self.observability.log_screening_decision(
                        ref_id=ref_id,
                        decision_type="benefit_downgrade",
                        reason_code=f"{dg['kind']}:{dg['reason']}",
                        category_before=dg["before"],
                        category_after=dg["after"],
                        prompt_version=PROMPT_READABLE_VERSION,
                        prompt_hash=prompt_hash,
                    )
            if validated.normalized.get("decision_type") == "early_exit":
                if self.observability is not None:
                    self.observability.log_screening_decision(
                        ref_id=ref_id,
                        decision_type="early_exit",
                        reason_code=str(validated.normalized.get("early_exit_type") or ""),
                        prompt_version=PROMPT_READABLE_VERSION,
                        prompt_hash=prompt_hash,
                    )
                self.repository.complete_early_exit(
                    item_id,
                    validated.normalized,
                    invocation_count=self._logical_invocations(budget["attempts"], correction_count),
                    correction_count=correction_count,
                    output_sha256=sha256_text(response),
                )
                return "success", ""
            self.repository.complete_success(
                item_id,
                validated.normalized,
                invocation_count=self._logical_invocations(budget["attempts"], correction_count),
                correction_count=correction_count,
                output_sha256=sha256_text(response),
            )
            return "success", ""
        except ReviewInvocationError as exc:
            logical = self._logical_invocations(budget["attempts"], correction_count)
            if exc.code == "BATCH_CIRCUIT_BROKEN" and budget["attempts"] == 0:
                self.repository.complete_failure(item_id, "BATCH_CIRCUIT_BROKEN", invocation_count=0, correction_count=0)
                return "stopped", ""
            if exc.stop_batch:
                stop_event.set()
            self.repository.complete_failure(item_id, exc.code, invocation_count=logical, correction_count=correction_count)
            if exc.stop_batch:
                return "failed", exc.code
            if exc.error_category == "content_filter":
                return "content_filter", ""
            if exc.retryable or exc.error_category == "transient":
                return "transient_failed", ""
            return "failed", ""
        except (ReviewIntegrityError, ValueError) as exc:
            code = str(exc) or "REVIEW_INPUT_INVALID"
            self.repository.complete_failure(
                item_id,
                code,
                invocation_count=self._logical_invocations(budget["attempts"], correction_count),
                correction_count=correction_count,
            )
            return "failed", ""
        except Exception:
            stop_event.set()
            self.repository.complete_failure(
                item_id,
                "REVIEW_EXECUTION_FAILED",
                invocation_count=self._logical_invocations(budget["attempts"], correction_count),
                correction_count=correction_count,
            )
            return "failed", "REVIEW_EXECUTION_FAILED"

    def _execute_batch(self, batch_id: str, item_ids: list[int]) -> None:
        stop_reason = ""
        stop_event = threading.Event()
        consecutive_transient_failures = 0
        success_count = 0
        failed_count = 0
        try:
            batch_meta = self.repository.batch(batch_id)
            reasoning_effort = str(batch_meta.get("reasoning_effort") or "high")
            batch_mode = str(batch_meta.get("mode") or "fake")
            auto_generate_greetings = bool(batch_meta.get("auto_generate_greetings", True))
        except Exception:
            reasoning_effort = "high"
            batch_mode = "fake"
            auto_generate_greetings = True
        if self.observability is not None:
            self.observability.log_batch_lifecycle(
                module="reviews",
                batch_id=batch_id,
                phase="started",
                total_items=len(item_ids),
                reasoning_effort=reasoning_effort,
            )

        def record_outcome(outcome: str, reason: str) -> None:
            nonlocal stop_reason, consecutive_transient_failures, success_count, failed_count
            if outcome == "success":
                success_count += 1
                consecutive_transient_failures = 0
            elif outcome == "transient_failed":
                failed_count += 1
                consecutive_transient_failures += 1
                if consecutive_transient_failures >= CONSECUTIVE_TRANSIENT_BREAK_THRESHOLD and not stop_reason:
                    stop_reason = "CONSECUTIVE_TRANSIENT_FAILURES"
                    stop_event.set()
            elif outcome in {"content_filter", "failed", "stopped"}:
                failed_count += 1
            if reason and not stop_reason:
                stop_reason = reason
                stop_event.set()

        try:
            # Solo warmup on the first item so DeepSeek prefix disk cache writes before concurrency starts.
            if item_ids and not stop_event.is_set():
                first_outcome, first_reason = self._execute_item(item_ids[0], stop_event, reasoning_effort=reasoning_effort)
                record_outcome(first_outcome, first_reason)
                if self.observability is not None:
                    self.observability.log_batch_lifecycle(
                        module="reviews",
                        batch_id=batch_id,
                        phase="warmup_done",
                        total_items=len(item_ids),
                        success_count=success_count,
                        failed_count=failed_count,
                        stop_reason=stop_reason,
                        reasoning_effort=reasoning_effort,
                    )
            remaining = item_ids[1:]
            if remaining and not stop_reason and not stop_event.is_set():
                concurrency = min(len(remaining), 5)
                pending_ids = iter(remaining)
                with ThreadPoolExecutor(max_workers=max(1, concurrency), thread_name_prefix="job-review") as executor:
                    futures: dict[Future[tuple[str, str]], int] = {}
                    for _ in range(concurrency):
                        if stop_event.is_set():
                            break
                        try:
                            item_id = next(pending_ids)
                        except StopIteration:
                            break
                        futures[executor.submit(self._execute_item, item_id, stop_event, reasoning_effort=reasoning_effort)] = item_id
                    while futures:
                        done, _ = wait(futures, return_when=FIRST_COMPLETED)
                        for future in done:
                            futures.pop(future, None)
                            outcome, reason = future.result()
                            record_outcome(outcome, reason)
                        if stop_reason or stop_event.is_set():
                            continue
                        for _ in range(len(done)):
                            if stop_event.is_set():
                                break
                            try:
                                item_id = next(pending_ids)
                            except StopIteration:
                                break
                            futures[executor.submit(self._execute_item, item_id, stop_event, reasoning_effort=reasoning_effort)] = item_id
            if stop_reason:
                self.repository.stop_pending(batch_id, stop_reason)
                if auto_generate_greetings:
                    self.repository.update_auto_greeting_summary(
                        batch_id,
                        {
                            "enabled": True,
                            "status": "cancelled",
                            "eligible_count": 0,
                            "skipped_existing_count": 0,
                            "skipped_unavailable_count": 0,
                            "triggered_count": 0,
                            "success_count": 0,
                            "failed_count": 0,
                            "stop_reason": stop_reason,
                        },
                    )
            elif auto_generate_greetings and self.material_service is not None:
                eligible_ids = self.repository.eligible_job_ids_for_batch(batch_id)
                if eligible_ids:
                    self.repository.update_auto_greeting_summary(
                        batch_id,
                        {
                            "enabled": True,
                            "status": "running",
                            "eligible_count": len(eligible_ids),
                            "skipped_existing_count": 0,
                            "skipped_unavailable_count": 0,
                            "triggered_count": 0,
                            "success_count": 0,
                            "failed_count": 0,
                            "stop_reason": "",
                        },
                    )
                    try:
                        greeting_summary = self.material_service.run_greeting_batch_sync(
                            eligible_ids,
                            mode=batch_mode,
                            source_batch_id=batch_id,
                            skip_if_latest_ready=True,
                        )
                        self.repository.update_auto_greeting_summary(
                            batch_id,
                            {
                                **greeting_summary,
                                "status": "stopped" if greeting_summary.get("stop_reason") else "completed",
                            },
                        )
                    except Exception:
                        self.repository.update_auto_greeting_summary(
                            batch_id,
                            {
                                "enabled": True,
                                "status": "failed",
                                "eligible_count": len(eligible_ids),
                                "skipped_existing_count": 0,
                                "skipped_unavailable_count": 0,
                                "triggered_count": 0,
                                "success_count": 0,
                                "failed_count": len(eligible_ids),
                                "stop_reason": "AUTO_GREETING_FAILED",
                            },
                        )
                else:
                    self.repository.update_auto_greeting_summary(
                        batch_id,
                        {
                            "enabled": True,
                            "status": "completed",
                            "eligible_count": 0,
                            "skipped_existing_count": 0,
                            "skipped_unavailable_count": 0,
                            "triggered_count": 0,
                            "success_count": 0,
                            "failed_count": 0,
                            "stop_reason": "",
                        },
                    )
            elif not auto_generate_greetings:
                self.repository.update_auto_greeting_summary(
                    batch_id,
                    {
                        "enabled": False,
                        "status": "disabled",
                        "eligible_count": 0,
                        "skipped_existing_count": 0,
                        "skipped_unavailable_count": 0,
                        "triggered_count": 0,
                        "success_count": 0,
                        "failed_count": 0,
                        "stop_reason": "",
                    },
                )
            self.repository.finish_batch(batch_id, stop_reason)
            if self.observability is not None:
                self.observability.log_batch_lifecycle(
                    module="reviews",
                    batch_id=batch_id,
                    phase="circuit_break" if stop_reason else "finished",
                    total_items=len(item_ids),
                    success_count=success_count,
                    failed_count=failed_count,
                    stop_reason=stop_reason,
                    consecutive_transient_failures=consecutive_transient_failures,
                    reasoning_effort=reasoning_effort,
                )
        except Exception:
            try:
                self.repository.stop_pending(batch_id, "REVIEW_BATCH_EXECUTION_FAILED")
                self.repository.finish_batch(batch_id, "REVIEW_BATCH_EXECUTION_FAILED")
            except Exception:
                pass
        finally:
            with self._state_lock:
                if self._active_batch_id == batch_id:
                    self._active_batch_id = None
                    self._thread = None

    def wait(self, batch_id: str, timeout: float = 30) -> dict[str, Any]:
        with self._state_lock:
            thread = self._thread if self._active_batch_id == batch_id else None
        if thread:
            thread.join(timeout)
            if thread.is_alive():
                raise TimeoutError("REVIEW_BATCH_WAIT_TIMEOUT")
        return self.repository.batch(batch_id)

    def shutdown(self) -> None:
        with self._state_lock:
            thread = self._thread
        if thread:
            thread.join(30)
