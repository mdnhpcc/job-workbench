from __future__ import annotations

import hashlib
import json
import os
import random
import shutil
import stat
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any

from backend.db import connect, transaction
from backend.materials.contract import (
    ContractError,
    GreetingChoice,
    ResumeChoice,
    _validate_resume,
    extract_user_allowed_urls,
    greeting_review,
    validate_greeting_evidence,
    validate_greeting_only,
    validate_resume_only,
)
from backend.materials.export_naming import (
    _sanitize_filename_part,
    build_resume_export_filename,
    content_disposition_attachment,
    strip_job_title_parentheses,
)
from backend.materials.generator import FixtureMaterialAdapter, MaterialAdapter, MaterialInvocation
from backend.materials.input_builder import (
    build_greeting_model_payload,
    build_greeting_user_message,
    build_resume_model_payload,
    build_resume_user_message,
)
from backend.materials.interview import prepare_interview, resume_options
from backend.materials.interview_records import (
    aggregated_exposed_gaps,
    assert_job_exists,
    create_interview_record,
    delete_interview_record,
    extract_exposed_gaps,
    list_interview_records,
    update_interview_record,
)
from backend.materials.materializer import assert_verbatim, content_choice, materialize_resume
from backend.materials.page_fit import (
    _clean_layout,
    build_page_fit as _build_page_fit,
    run_page_fit,
)
from backend.materials.project_order import normalize_project_order
from backend.materials.presentation import contacts
from backend.materials.prompts import (
    GREETING_PROMPT_READABLE_VERSION,
    PROMPT_READABLE_VERSION,
    build_greeting_correction_prompt,
    build_greeting_system_prompt_for_payload,
    build_resume_correction_prompt,
    build_resume_system_prompt_for_payload,
    greeting_prompt_flags,
    resume_prompt_flags,
)
from backend.materials.renderer import MaterialRenderError, ResumeRenderer
from backend.materials.repository import MaterialConflict, MaterialIntegrityError, MaterialRepository
from backend.materials.themes import DEFAULT_RESUME_THEME_ID, resolve_theme_id
from backend.model_provider import ModelProviderError
from backend.observability import RuntimeObservability, prompt_fingerprint
from backend.profiles.schemas import DEFAULT_SECTION_ORDER, canonical_json, validate_section_order
from backend.reviews.input_builder import sha256_text
from backend.runtime_paths import UnsafeRuntimePath, guarded_child

MAX_ITEM_ATTEMPTS = 3
CONSECUTIVE_TRANSIENT_BREAK_THRESHOLD = 3
DEFAULT_RETRY_BACKOFF_RANGE = (2.0, 3.0)

DEFAULT_LAYOUT = {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11}


def _assert_verbatim_local(content: dict[str, Any], frozen: dict[str, Any], *, enforce_fixed: bool = True) -> None:
    """Verify resume content matches frozen facts verbatim, allowing manual fixed-item pruning when enforce_fixed=False."""
    if enforce_fixed or frozen.get("resume_flow") != "general-v1":
        assert_verbatim(content, frozen)
        return
    raw_order = content.get("section_order")
    if raw_order is not None:
        if not isinstance(raw_order, list) or any(not isinstance(item, str) for item in raw_order):
            raise ValueError("INVALID_SECTION_ORDER")
        validate_section_order(raw_order)
    choice = content_choice(content)
    _validate_resume(choice, frozen, enforce_fixed=False)
    expected = materialize_resume(frozen, choice)
    expected_cmp = {key: val for key, val in expected.items() if key != "section_order"}
    actual_cmp = {key: val for key, val in content.items() if key != "section_order"}
    if expected_cmp != actual_cmp:
        raise ValueError("RESUME_TEXT_NOT_VERBATIM")


class MaterialService:
    def __init__(
        self,
        repository: MaterialRepository,
        renderer: ResumeRenderer,
        adapter: MaterialAdapter | None = None,
        execution_lock: threading.Lock | None = None,
        mode: str = "fixture",
        *,
        artifact_cleanup_lock: threading.Lock | None = None,
        observability: RuntimeObservability | None = None,
        backoff_sleep: Callable[[float], None] | None = None,
        retry_backoff_range: tuple[float, float] = DEFAULT_RETRY_BACKOFF_RANGE,
    ):
        self.repository = repository
        self.renderer = renderer
        self.adapter = adapter or FixtureMaterialAdapter()
        self.mode = mode
        self.execution_lock = execution_lock or threading.Lock()
        self.artifact_cleanup_lock = artifact_cleanup_lock or threading.Lock()
        self.observability = observability
        self._backoff_sleep = backoff_sleep or time.sleep
        self._retry_backoff_range = retry_backoff_range
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="material-worker", daemon=True)
            self._thread.start()

    def shutdown(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=10)

    def enqueue(
        self,
        job_id: int,
        review_item_id: int | None,
        greeting_preference: str,
        *,
        request_kind: str = "both",
    ) -> dict[str, Any]:
        if self.mode == "disabled":
            raise MaterialIntegrityError("MODEL_MODE_DISABLED")
        run_mode = "production" if self.mode == "production" else "fake"
        item = self.repository.create_request(
            job_id,
            review_item_id,
            greeting_preference,
            mode=run_mode,
            request_kind=request_kind,
        )
        self.start()
        self._wake.set()
        return item

    def enqueue_many(
        self,
        job_ids: list[int],
        greeting_preference: str,
        *,
        request_kind: str = "both",
    ) -> list[dict[str, Any]]:
        if self.mode == "disabled":
            raise MaterialIntegrityError("MODEL_MODE_DISABLED")
        run_mode = "production" if self.mode == "production" else "fake"
        if request_kind == "greeting":
            values = self.repository.create_requests_atomic(
                job_ids,
                greeting_preference,
                mode=run_mode,
                request_kind="greeting",
                claim_for_worker=True,
            )
            thread = threading.Thread(
                target=self._execute_greeting_requests,
                args=(values,),
                kwargs={"mode": run_mode},
                name="greeting-batch-worker",
                daemon=True,
            )
            thread.start()
            return values
        values = self.repository.create_requests_atomic(
            job_ids,
            greeting_preference,
            mode=run_mode,
            request_kind=request_kind,
        )
        self.start()
        self._wake.set()
        return values

    def continue_request(self, request_id: str) -> dict[str, Any]:
        with transaction(self.repository.path) as cx:
            row = cx.execute("SELECT status FROM material_requests WHERE id=?", (request_id,)).fetchone()
            if row is None:
                raise KeyError("MATERIAL_REQUEST_NOT_FOUND")
            if row[0] != "interrupted":
                raise MaterialConflict("MATERIAL_REQUEST_NOT_INTERRUPTED")
            cx.execute("UPDATE material_requests SET status='pending',error_code='' WHERE id=?", (request_id,))
        self.start()
        self._wake.set()
        return self.repository.request(request_id)

    def _loop(self) -> None:
        while not self._stop.is_set():
            item = self.repository.claim_next()
            if item is None:
                self._wake.wait(0.5)
                self._wake.clear()
                continue
            try:
                self._execute(item)
            except Exception:
                try:
                    row = self.repository.request(item["id"])
                    if row["resume_status"] == "pending":
                        self.repository.mark_part_failure(item["id"], "resume", "MATERIAL_GENERATION_FAILED")
                    if row["greeting_status"] == "pending":
                        self.repository.mark_part_failure(item["id"], "greeting", "MATERIAL_GENERATION_FAILED")
                    self.repository.finish(item["id"], int(row["correction_count"]))
                except Exception:
                    pass

    def _diagnostic(self, request_id: str | None, attempt: int, raw: str, error: ContractError) -> None:
        if request_id is None:
            return
        try:
            root = guarded_child(self.repository.path.parent.parent, "materials")
            root.mkdir(exist_ok=True)
            target = guarded_child(root, request_id)
            target.mkdir(exist_ok=True)
            path = guarded_child(target, f"model-diagnostic-{attempt}.json")
            try:
                value = json.loads(raw)
                summary: dict[str, Any] = {"root_type": type(value).__name__}
                expected_keys = {"schema_version", "project_ids", "project_content_ids", "skill_ids", "work_content_ids", "priority_tiers"}
                if isinstance(value, dict):
                    summary["parts"] = {
                        name: type(value[name]).__name__
                        for name in expected_keys
                        if name in value
                    }
                    summary["extra_key_count"] = len(set(value) - expected_keys)
            except (ValueError, TypeError):
                summary = {"root_type": "invalid_json"}
            # Cap all response-dependent collections and paths before serializing.
            issues = [{"path": entry["path"][:12], "type": entry["type"]} for entry in error.field_errors[:48]]
            record = {
                "attempt": attempt,
                "codes": error.codes[:32],
                "field_errors": issues,
                "field_error_count": len(error.field_errors),
                "response_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
                "structure": summary,
            }
            encoded = canonical_json(record).encode("utf-8")
            if len(encoded) > 16384:
                raise ValueError("DIAGNOSTIC_SIZE_LIMIT")
            with path.open("wb") as stream:
                stream.write(encoded)
        except Exception as exc:
            raise MaterialIntegrityError(",".join(error.codes) + ",MATERIAL_DIAGNOSTIC_WRITE_FAILED") from None

    def _backoff_delay(self) -> float:
        low, high = self._retry_backoff_range
        return random.uniform(float(low), float(high))

    def _generate_with_transient_retry(
        self,
        make_invocation: Callable[[int], MaterialInvocation],
        attempts: int,
        transient_retries_used: int,
        *,
        stop_event: threading.Event | None = None,
    ) -> tuple[str, int, int]:
        """Generate material output allowing at most 1 transient ModelProviderError retry within MAX_ITEM_ATTEMPTS."""
        while True:
            if stop_event is not None and stop_event.is_set():
                raise ModelProviderError("BATCH_CIRCUIT_BROKEN", stop_batch=True, retryable=False, error_category="systemic")
            if attempts >= MAX_ITEM_ATTEMPTS:
                raise ModelProviderError("ITEM_ATTEMPT_LIMIT_REACHED", stop_batch=False, retryable=False, error_category="transient")
            next_attempt = attempts + 1
            attempts = next_attempt
            try:
                return self.adapter.generate(make_invocation(next_attempt)), attempts, transient_retries_used
            except ModelProviderError as exc:
                if exc.stop_batch and stop_event is not None:
                    stop_event.set()
                    raise
                if exc.retryable and transient_retries_used < 1 and attempts < MAX_ITEM_ATTEMPTS:
                    transient_retries_used += 1
                    self._backoff_sleep(self._backoff_delay())
                    if stop_event is not None and stop_event.is_set():
                        raise ModelProviderError("BATCH_CIRCUIT_BROKEN", stop_batch=True, retryable=False, error_category="systemic") from None
                    continue
                raise

    def _log_contract_issue(
        self,
        request_id: str | None,
        attempt: int,
        raw: str,
        exc: ContractError,
        *,
        corrected: bool,
        prompt_hash: str = "",
    ) -> None:
        if self.observability is None:
            return
        self.observability.log_validation_correction(
            stage="material",
            ref_id=request_id or "",
            attempt=attempt,
            error_codes=list(exc.codes),
            field_error_paths=[entry.get("path", "") for entry in exc.field_errors],
            field_error_count=len(exc.field_errors),
            response_sha256=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            corrected=corrected,
            prompt_version=PROMPT_READABLE_VERSION,
            prompt_hash=prompt_hash,
        )

    def _invoke(
        self,
        frozen: dict[str, Any],
        request_id: str | None = None,
        *,
        ingest_mode: str = "",
    ) -> tuple[ResumeChoice | None, dict[str, list[str]] | None, dict[str, Any], int, list[str]]:
        """Invoke Resume Selection v2.0 (high first, 1x low pinpoint correction without echoing raw draft)."""
        model_payload, id_maps = build_resume_model_payload(frozen)
        sys_prompt = build_resume_system_prompt_for_payload(model_payload)
        usr_msg = build_resume_user_message(model_payload)
        flags = resume_prompt_flags(model_payload)
        prompt_hash = prompt_fingerprint(sys_prompt)
        ref_id = request_id or str(frozen.get("job", {}).get("job_ref", ""))
        inject_tiers = bool(id_maps["inject_priority_tiers"])
        first, attempts, transient_retries = self._generate_with_transient_retry(
            lambda attempt: MaterialInvocation(
                sys_prompt,
                usr_msg,
                model_payload,
                reasoning_effort="high",
                thinking_enabled=True,
                prompt_version=PROMPT_READABLE_VERSION,
                flags=flags,
                ref_id=ref_id,
                attempt=attempt,
                stage="material",
                ingest_mode=ingest_mode,
            ),
            0,
            0,
        )
        corrections = 0
        try:
            choice, priority_tiers = validate_resume_only(
                first,
                frozen,
                id_maps,
                inject_priority_tiers=inject_tiers,
            )
            return choice, priority_tiers, id_maps, corrections, []
        except ContractError as exc:
            self._diagnostic(request_id, 1, first, exc)
            self._log_contract_issue(request_id, attempts, first, exc, corrected=False, prompt_hash=prompt_hash)
            corrections = 1
            if attempts >= MAX_ITEM_ATTEMPTS:
                return None, None, id_maps, corrections, exc.codes
            try:
                corr_text = build_resume_correction_prompt(exc.error_messages or exc.codes)
                second, attempts, transient_retries = self._generate_with_transient_retry(
                    lambda attempt: MaterialInvocation(
                        sys_prompt,
                        usr_msg,
                        model_payload,
                        corr_text,
                        reasoning_effort="low",
                        thinking_enabled=True,
                        prompt_version=PROMPT_READABLE_VERSION,
                        flags=flags,
                        ref_id=ref_id,
                        attempt=attempt,
                        stage="material",
                        ingest_mode=ingest_mode,
                    ),
                    attempts,
                    transient_retries,
                )
            except ModelProviderError:
                raise
            except Exception:
                return None, None, id_maps, corrections, ["MATERIAL_CORRECTION_REQUEST_FAILED"]
            try:
                choice, priority_tiers = validate_resume_only(
                    second,
                    frozen,
                    id_maps,
                    inject_priority_tiers=inject_tiers,
                )
                if self.observability is not None:
                    self.observability.log_validation_correction(
                        stage="material",
                        ref_id=ref_id,
                        attempt=attempts,
                        error_codes=[],
                        field_error_paths=[],
                        field_error_count=0,
                        response_sha256=hashlib.sha256(second.encode("utf-8")).hexdigest(),
                        corrected=True,
                        prompt_version=PROMPT_READABLE_VERSION,
                        prompt_hash=prompt_hash,
                    )
                return choice, priority_tiers, id_maps, corrections, []
            except ContractError as second_error:
                self._diagnostic(request_id, 2, second, second_error)
                self._log_contract_issue(request_id, attempts, second, second_error, corrected=False, prompt_hash=prompt_hash)
                return None, None, id_maps, corrections, second_error.codes

    def _invoke_greeting(
        self,
        frozen: dict[str, Any],
        request_id: str | None = None,
        *,
        stop_event: threading.Event | None = None,
        ingest_mode: str = "",
    ) -> tuple[GreetingChoice | None, int, list[str], str]:
        """Invoke standalone Greeting v2.0 (low by default, 1x low pinpoint correction without draft echo)."""
        model_payload, short_to_uuid = build_greeting_model_payload(frozen)
        sys_prompt = build_greeting_system_prompt_for_payload(model_payload)
        usr_msg = build_greeting_user_message(model_payload)
        flags = greeting_prompt_flags(model_payload)
        prompt_hash = prompt_fingerprint(sys_prompt)
        ref_id = request_id or str(frozen.get("job", {}).get("job_ref", ""))
        first, attempts, transient_retries = self._generate_with_transient_retry(
            lambda attempt: MaterialInvocation(
                sys_prompt,
                usr_msg,
                model_payload,
                reasoning_effort="low",
                thinking_enabled=True,
                prompt_version=GREETING_PROMPT_READABLE_VERSION,
                flags=flags,
                ref_id=ref_id,
                attempt=attempt,
                stage="greeting",
                ingest_mode=ingest_mode,
            ),
            0,
            0,
            stop_event=stop_event,
        )
        corrections = 0
        try:
            choice = validate_greeting_only(first, frozen, short_to_uuid)
            return choice, corrections, [], "success"
        except ContractError as exc:
            self._diagnostic(request_id, 1, first, exc)
            if self.observability is not None:
                self.observability.log_validation_correction(
                    stage="greeting",
                    ref_id=ref_id,
                    attempt=attempts,
                    error_codes=list(exc.codes),
                    field_error_paths=[entry.get("path", "") for entry in exc.field_errors],
                    field_error_count=len(exc.field_errors),
                    response_sha256=hashlib.sha256(first.encode("utf-8")).hexdigest(),
                    corrected=False,
                    prompt_version=GREETING_PROMPT_READABLE_VERSION,
                    prompt_hash=prompt_hash,
                )
            corrections = 1
            if attempts >= MAX_ITEM_ATTEMPTS or (stop_event is not None and stop_event.is_set()):
                return None, corrections, exc.codes, "failed"
            corr_text = build_greeting_correction_prompt(exc.error_messages or exc.codes)
            try:
                second, attempts, transient_retries = self._generate_with_transient_retry(
                    lambda attempt: MaterialInvocation(
                        sys_prompt,
                        usr_msg,
                        model_payload,
                        corr_text,
                        reasoning_effort="low",
                        thinking_enabled=True,
                        prompt_version=GREETING_PROMPT_READABLE_VERSION,
                        flags=flags,
                        ref_id=ref_id,
                        attempt=attempt,
                        stage="greeting",
                        ingest_mode=ingest_mode,
                    ),
                    attempts,
                    transient_retries,
                    stop_event=stop_event,
                )
            except ModelProviderError:
                raise
            except Exception:
                return None, corrections, ["GREETING_CORRECTION_REQUEST_FAILED"], "failed"
            try:
                choice = validate_greeting_only(second, frozen, short_to_uuid)
                if self.observability is not None:
                    self.observability.log_validation_correction(
                        stage="greeting",
                        ref_id=ref_id,
                        attempt=attempts,
                        error_codes=[],
                        field_error_paths=[],
                        field_error_count=0,
                        response_sha256=hashlib.sha256(second.encode("utf-8")).hexdigest(),
                        corrected=True,
                        prompt_version=GREETING_PROMPT_READABLE_VERSION,
                        prompt_hash=prompt_hash,
                    )
                return choice, corrections, [], "success"
            except ContractError as second_error:
                self._diagnostic(request_id, 2, second, second_error)
                if self.observability is not None:
                    self.observability.log_validation_correction(
                        stage="greeting",
                        ref_id=ref_id,
                        attempt=attempts,
                        error_codes=list(second_error.codes),
                        field_error_paths=[entry.get("path", "") for entry in second_error.field_errors],
                        field_error_count=len(second_error.field_errors),
                        response_sha256=hashlib.sha256(second.encode("utf-8")).hexdigest(),
                        corrected=False,
                        prompt_version=GREETING_PROMPT_READABLE_VERSION,
                        prompt_hash=prompt_hash,
                    )
                return None, corrections, second_error.codes, "failed"

    def _execute_greeting_item(self, row: dict[str, Any], stop_event: threading.Event) -> tuple[str, str]:
        if stop_event.is_set():
            self.repository.mark_part_failure(row["id"], "greeting", "BATCH_CIRCUIT_BROKEN")
            self.repository.finish(row["id"], 0)
            return "stopped", ""
        correction_count = 0
        try:
            frozen = self.repository.validate_frozen(row)
            ingest_mode = str(row.get("ingest_mode") or "")
            choice, correction_count, errs, _ = self._invoke_greeting(
                frozen,
                row["id"],
                stop_event=stop_event,
                ingest_mode=ingest_mode,
            )
            if choice is None:
                code = errs[0] if errs else "GREETING_OUTPUT_INVALID"
                self.repository.mark_part_failure(row["id"], "greeting", code)
                self.repository.finish(row["id"], correction_count)
                return "failed", ""
            validate_greeting_evidence(choice.text, choice.evidence_ids, frozen["candidate_facts"])
            status, _ = greeting_review(choice.text, allowed_urls=extract_user_allowed_urls(frozen))
            self.repository.publish_greeting(
                row["id"],
                None,
                choice.text,
                choice.evidence_ids,
                status,
                "model" if row["mode"] == "production" else "fake",
                None,
            )
            self.repository.finish(row["id"], correction_count)
            return "success", ""
        except ModelProviderError as exc:
            self.repository.mark_part_failure(row["id"], "greeting", exc.code)
            self.repository.finish(row["id"], correction_count)
            if exc.stop_batch:
                stop_event.set()
                return "failed", exc.code
            if exc.error_category == "content_filter":
                return "content_filter", ""
            if exc.retryable or exc.error_category == "transient":
                return "transient_failed", ""
            stop_event.set()
            return "failed", exc.code
        except Exception as exc:
            self.repository.mark_part_failure(row["id"], "greeting", self._error_code(exc))
            self.repository.finish(row["id"], correction_count)
            stop_event.set()
            return "failed", self._error_code(exc)

    def _execute_greeting_requests(
        self,
        requests: list[dict[str, Any]],
        *,
        mode: str,
        source_batch_id: str = "",
    ) -> dict[str, Any]:
        stop_event = threading.Event()
        stop_reason = ""
        consecutive_transient = 0
        success_count = 0
        failed_count = 0
        if self.observability is not None:
            self.observability.log_batch_lifecycle(
                module="greeting",
                batch_id=source_batch_id or (requests[0]["id"] if requests else ""),
                phase="started",
                total_items=len(requests),
                reasoning_effort="low",
            )

        def record(outcome: str, reason: str) -> None:
            nonlocal stop_reason, consecutive_transient, success_count, failed_count
            if outcome == "success":
                success_count += 1
                consecutive_transient = 0
            elif outcome == "transient_failed":
                failed_count += 1
                consecutive_transient += 1
                if consecutive_transient >= CONSECUTIVE_TRANSIENT_BREAK_THRESHOLD and not stop_reason:
                    stop_reason = "CONSECUTIVE_TRANSIENT_FAILURES"
                    stop_event.set()
            elif outcome in {"content_filter", "failed", "stopped"}:
                failed_count += 1
            if reason and not stop_reason:
                stop_reason = reason
                stop_event.set()

        if requests and not stop_event.is_set():
            first_out, first_reason = self._execute_greeting_item(requests[0], stop_event)
            record(first_out, first_reason)
            if self.observability is not None:
                self.observability.log_batch_lifecycle(
                    module="greeting",
                    batch_id=source_batch_id or requests[0]["id"],
                    phase="warmup_done",
                    total_items=len(requests),
                    success_count=success_count,
                    failed_count=failed_count,
                    stop_reason=stop_reason,
                )
        remaining = requests[1:]
        pending = iter(remaining)
        if remaining and not stop_reason and not stop_event.is_set():
            concurrency = min(len(remaining), 5)
            with ThreadPoolExecutor(max_workers=max(1, concurrency), thread_name_prefix="greeting-gen") as executor:
                futures: dict[Future[tuple[str, str]], dict[str, Any]] = {}
                for _ in range(concurrency):
                    if stop_event.is_set():
                        break
                    try:
                        req_row = next(pending)
                    except StopIteration:
                        break
                    futures[executor.submit(self._execute_greeting_item, req_row, stop_event)] = req_row
                while futures:
                    done, _ = wait(futures, return_when=FIRST_COMPLETED)
                    for future in done:
                        req_row = futures.pop(future)
                        try:
                            out, reason = future.result()
                        except Exception as exc:
                            out, reason = "failed", self._error_code(exc)
                        record(out, reason)
                    if stop_reason or stop_event.is_set():
                        continue
                    for _ in range(len(done)):
                        if stop_event.is_set():
                            break
                        try:
                            req_row = next(pending)
                        except StopIteration:
                            break
                        futures[executor.submit(self._execute_greeting_item, req_row, stop_event)] = req_row
        for leftover in pending:
            self.repository.mark_part_failure(leftover["id"], "greeting", stop_reason or "BATCH_CIRCUIT_BROKEN")
            self.repository.finish(leftover["id"], 0)
            failed_count += 1

        if self.observability is not None:
            self.observability.log_batch_lifecycle(
                module="greeting",
                batch_id=source_batch_id or (requests[0]["id"] if requests else ""),
                phase="circuit_break" if stop_reason else "finished",
                total_items=len(requests),
                success_count=success_count,
                failed_count=failed_count,
                stop_reason=stop_reason,
            )
        return {
            "mode": mode,
            "triggered_count": len(requests),
            "success_count": success_count,
            "failed_count": failed_count,
            "stop_reason": stop_reason,
        }

    def run_greeting_batch_sync(
        self,
        job_ids: list[int],
        *,
        mode: str = "fake",
        source_batch_id: str = "",
        skip_if_latest_ready: bool = True,
    ) -> dict[str, Any]:
        """Phase 2 greeting batch: skip existing fresh ready greetings & busy jobs, warmup item 0 then max-5 parallel."""
        if self.mode == "disabled":
            return {
                "enabled": True,
                "eligible_count": len(job_ids),
                "skipped_existing_count": 0,
                "skipped_unavailable_count": len(job_ids),
                "triggered_count": 0,
                "success_count": 0,
                "failed_count": 0,
                "stop_reason": "MODEL_MODE_DISABLED",
            }
        run_mode = "production" if mode == "production" and self.mode == "production" else "fake"
        skipped_existing = 0
        skipped_unavailable = 0
        created: list[dict[str, Any]] = []
        for job_id in job_ids:
            if skip_if_latest_ready and self.repository.has_fresh_ready_greeting(job_id):
                skipped_existing += 1
                continue
            try:
                item = self.repository._prepared(
                    job_id,
                    None,
                    "",
                    mode=run_mode,
                    request_kind="greeting",
                    initial_status="running",
                )
                with transaction(self.repository.path) as cx:
                    self.repository._insert_prepared(cx, item)
                created.append(self.repository.request(item["id"]))
            except Exception:
                skipped_unavailable += 1
        result = self._execute_greeting_requests(created, mode=run_mode, source_batch_id=source_batch_id) if created else {
            "triggered_count": 0,
            "success_count": 0,
            "failed_count": 0,
            "stop_reason": "",
        }
        return {
            "enabled": True,
            "eligible_count": len(job_ids),
            "skipped_existing_count": skipped_existing,
            "skipped_unavailable_count": skipped_unavailable,
            "triggered_count": result["triggered_count"],
            "success_count": result["success_count"],
            "failed_count": result["failed_count"],
            "stop_reason": result["stop_reason"],
        }

    def _execute(self, row: dict[str, Any]) -> None:
        frozen = self.repository.validate_frozen(row, require_current_job=(row.get("mode") != "local_reflow"))
        request_kind = str(row.get("request_kind") or "both")
        correction_count = 0
        resume_choice: ResumeChoice | None = None
        priority_tiers: dict[str, list[str]] | None = None
        id_maps: dict[str, Any] | None = None
        greeting_choice: GreetingChoice | None = None
        resume_errors: list[str] = []
        greeting_errors: list[str] = []
        content = None
        latest = None
        if row["mode"] == "local_reflow":
            resume = self.repository.resume(str(row["parent_resume_version_id"]))
            latest = self.repository.latest_greeting(resume["id"])
            content = resume["content"]
            if row["layout"].get("selection_order") is not None:
                resume_choice = ResumeChoice.model_validate(row["layout"]["selection_order"])
                _validate_resume(resume_choice, frozen, enforce_fixed=False)
                content = materialize_resume(frozen, resume_choice)
                if "section_order" in row["layout"]:
                    effective_order = row["layout"].get("section_order")
                else:
                    effective_order = resume["content"].get("section_order")
                if effective_order and tuple(effective_order) != DEFAULT_SECTION_ORDER:
                    content = {**content, "section_order": list(effective_order)}
                elif "section_order" in content:
                    content = {key: val for key, val in content.items() if key != "section_order"}
                _assert_verbatim_local(content, frozen, enforce_fixed=False)
            else:
                resume_choice = content_choice(content)
        else:
            ingest_mode = str(row.get("ingest_mode") or "")
            if request_kind != "greeting" and row["resume_status"] not in {"success", "skipped"}:
                try:
                    resume_choice, priority_tiers, id_maps, resume_corr, resume_errors = self._invoke(
                        frozen,
                        row["id"],
                        ingest_mode=ingest_mode,
                    )
                    correction_count = max(correction_count, resume_corr)
                    content = materialize_resume(frozen, resume_choice) if resume_choice is not None else None
                    if content is not None:
                        assert_verbatim(content, frozen)
                except Exception as exc:
                    resume_errors = [self._error_code(exc)]
                    content = None
            if request_kind != "resume" and row["greeting_status"] not in {"success", "skipped"}:
                try:
                    greeting_choice, greeting_corr, greeting_errors, _ = self._invoke_greeting(
                        frozen,
                        row["id"],
                        ingest_mode=ingest_mode,
                    )
                    correction_count = max(correction_count, greeting_corr)
                except Exception as exc:
                    greeting_choice = None
                    greeting_errors = [self._error_code(exc)]
        resume_version = None
        if row["resume_status"] not in {"success", "skipped"}:
            if content is None:
                self.repository.mark_part_failure(
                    row["id"],
                    "resume",
                    resume_errors[0] if resume_errors else "RESUME_OUTPUT_INVALID",
                )
            else:
                try:
                    version_id = f"resume_{uuid.uuid4().hex}"
                    content = normalize_project_order(content, frozen)
                    if row["mode"] == "local_reflow":
                        _assert_verbatim_local(content, frozen, enforce_fixed=False)
                    else:
                        assert_verbatim(content, frozen)
                    version_id, content, artifact = run_page_fit(
                        self.renderer,
                        row["id"],
                        version_id,
                        content,
                        resume_choice or content_choice(content),
                        frozen,
                        row["layout"],
                        priority_tiers=priority_tiers,
                        short_label=(id_maps or {}).get("short_label"),
                        is_local_reflow=(row["mode"] == "local_reflow"),
                        observability=self.observability,
                    )
                    resume_version = self.repository.publish_resume(
                        row["id"],
                        content,
                        artifact,
                        row["parent_resume_version_id"],
                        version_id=version_id,
                    )
                except Exception as exc:
                    self.repository.mark_part_failure(row["id"], "resume", self._error_code(exc))
        else:
            resume_version = row["resume_versions"][-1] if row["resume_versions"] else None
        if row["greeting_status"] not in {"success", "skipped"}:
            try:
                if row["mode"] == "local_reflow":
                    if latest is None:
                        raise MaterialIntegrityError("PARENT_GREETING_MISSING")
                    text = latest["text"]
                    evidence = latest["evidence_ids"]
                    parent = latest["id"]
                elif greeting_choice is None:
                    raise MaterialIntegrityError(greeting_errors[0] if greeting_errors else "GREETING_OUTPUT_INVALID")
                else:
                    text = greeting_choice.text
                    evidence = greeting_choice.evidence_ids
                    parent = None
                validate_greeting_evidence(text, evidence, frozen["candidate_facts"])
                status, _ = greeting_review(text, allowed_urls=extract_user_allowed_urls(frozen))
                self.repository.publish_greeting(
                    row["id"],
                    resume_version["id"] if resume_version else None,
                    text,
                    evidence,
                    status,
                    "model" if row["mode"] == "production" else "fake",
                    parent,
                )
            except Exception as exc:
                self.repository.mark_part_failure(row["id"], "greeting", self._error_code(exc))
        self.repository.finish(row["id"], correction_count)
        if resume_version is not None:
            self.cleanup_job(int(row["job_id"]))
        if self.observability is not None:
            try:
                mat_root = getattr(self.renderer, "root", None)
                if mat_root is not None:
                    with connect(self.repository.path) as cx:
                        active_rows = cx.execute(
                            "SELECT id FROM material_requests WHERE status IN ('pending','running')"
                        ).fetchall()
                    active_ids = {str(item[0]) for item in active_rows}
                    self.observability.cleanup_stale_diagnostics(Path(mat_root), active_request_ids=active_ids)
            except Exception:
                pass

    def cleanup_job(self, job_id: int) -> None:
        # Non-blocking acquisition on the dedicated cleanup lock avoids stalling
        # material-worker while collection or sending holds execution_lock.
        if not self.artifact_cleanup_lock.acquire(blocking=False):
            return
        try:
            root = getattr(self.renderer, "root", None)
            if root is None:
                return  # Lightweight test renderers do not create file artifacts.
            root = Path(os.path.abspath(root))
            expected = Path(os.path.abspath(self.repository.path.parent.parent / "materials"))
            project = Path(__file__).resolve().parents[2]
            if root != expected or not root.is_relative_to(project):
                raise MaterialIntegrityError("MATERIAL_CLEANUP_ROOT_INVALID")
            current = root
            try:
                while current != project:
                    metadata = current.lstat()
                    if stat.S_ISLNK(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & 0x400:
                        raise MaterialIntegrityError("MATERIAL_CLEANUP_ROOT_INVALID")
                    current = current.parent
            except OSError as exc:
                raise MaterialIntegrityError("MATERIAL_CLEANUP_ROOT_INVALID") from exc
            if not root.is_dir():
                raise MaterialIntegrityError("MATERIAL_CLEANUP_ROOT_INVALID")
            with connect(self.repository.path) as cx:
                rows = cx.execute(
                    """SELECT r.id,r.request_id,r.artifact_json,r.artifact_sha256
                    FROM resume_versions r JOIN material_requests m ON m.id=r.request_id
                    WHERE m.job_id=? ORDER BY r.seq DESC""",
                    (job_id,),
                ).fetchall()
            if not rows:
                return
            latest = next(
                (
                    str(row["id"])
                    for row in rows
                    if row["request_id"]
                    and json.loads(row["artifact_json"]).get("cleanup", {}).get("status")
                    not in {"cleaning", "cleanup_failed", "cleaned"}
                ),
                None,
            )
            for row in rows:
                resume_id = str(row["id"])
                if resume_id == latest:
                    continue
                with transaction(self.repository.path) as cx:
                    protected = cx.execute(
                        """SELECT 1 FROM send_tasks t WHERE t.resume_version_id=? AND
                        (t.status IN ('pending','running','interrupted','needs_review','paused') OR EXISTS
                        (SELECT 1 FROM send_steps s WHERE s.task_id=t.id AND s.kind='image' AND s.status='success'))
                        UNION
                        SELECT 1 FROM job_followup_status_versions f WHERE f.resume_version_id=?
                        UNION
                        SELECT 1 FROM job_interview_records ir WHERE ir.resume_version_id=?
                        LIMIT 1""",
                        (resume_id, resume_id, resume_id),
                    ).fetchone()
                    if protected:
                        continue
                    current_row = cx.execute(
                        "SELECT artifact_json,artifact_sha256 FROM resume_versions WHERE id=?",
                        (resume_id,),
                    ).fetchone()
                    if current_row is None or sha256_text(current_row["artifact_json"]) != current_row["artifact_sha256"]:
                        raise MaterialIntegrityError("RESUME_VERSION_HASH_DRIFT")
                    artifact = json.loads(current_row["artifact_json"])
                    if artifact.get("cleanup", {}).get("status") == "cleaned":
                        continue
                    artifact["cleanup"] = {"status": "cleaning", "error": ""}
                    raw = canonical_json(artifact)
                    cx.execute(
                        "UPDATE resume_versions SET artifact_json=?,artifact_sha256=? WHERE id=?",
                        (raw, sha256_text(raw), resume_id),
                    )
                error = ""
                try:
                    target = guarded_child(guarded_child(root, str(row["request_id"])), resume_id)
                    records = [(artifact["html"], target / "resume.html"), (artifact["pdf"], target / "resume.pdf")]
                    records += [(page, target / f"page-{index}.png") for index, page in enumerate(artifact["pages"], 1)]
                    if not artifact["pages"]:
                        raise MaterialIntegrityError("MATERIAL_CLEANUP_METADATA_INVALID")
                    paths = []
                    for record, expected_path in records:
                        path = guarded_child(root, record["path"])
                        if path != expected_path or path.suffix.lower() not in {".html", ".pdf", ".png"}:
                            raise MaterialIntegrityError("MATERIAL_CLEANUP_PATH_INVALID")
                        paths.append((path, record))
                    # Check every surviving file before unlinking any of them.
                    for path, record in paths:
                        if path.exists():
                            if (
                                not path.is_file()
                                or path.stat().st_size != record["bytes"]
                                or hashlib.sha256(path.read_bytes()).hexdigest() != record["sha256"]
                            ):
                                raise MaterialIntegrityError("MATERIAL_CLEANUP_FILE_DRIFT")
                    for path, _ in paths:
                        if path.exists():
                            path.unlink()
                except Exception as exc:
                    error = self._error_code(exc)
                artifact["cleanup"] = {"status": "cleanup_failed" if error else "cleaned", "error": error}
                raw = canonical_json(artifact)
                with transaction(self.repository.path) as cx:
                    cx.execute(
                        "UPDATE resume_versions SET artifact_json=?,artifact_sha256=? WHERE id=?",
                        (raw, sha256_text(raw), resume_id),
                    )
        finally:
            self.artifact_cleanup_lock.release()

    @staticmethod
    def _error_code(exc: Exception) -> str:
        text = str(exc)
        if text.startswith("PAGE_LIMIT_EXCEEDED"):
            return "PAGE_LIMIT_EXCEEDED"
        return text.split(":", 1)[0][:80] or exc.__class__.__name__

    def _greeting_context(
        self,
        request_id: str,
        resume_id: str | None,
        expected: str | None,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        request = self.repository.request(request_id)
        self.repository.validate_frozen(request)
        resume = self.repository.resume(resume_id) if resume_id else None
        if resume is not None and resume["request_id"] != request_id:
            raise MaterialConflict("GREETING_RESUME_REQUEST_MISMATCH")
        current = self.repository.latest_greeting_for_request(request_id)
        if (current["id"] if current else None) != expected:
            raise MaterialConflict("GREETING_VERSION_CONFLICT")
        if current is not None and current["resume_version_id"] != resume_id:
            raise MaterialConflict("GREETING_RESUME_REQUEST_MISMATCH")
        return request, resume

    def edit_greeting(
        self,
        request_id: str,
        resume_id: str | None,
        expected: str | None,
        text: str,
        evidence: list[str],
    ) -> dict[str, Any]:
        request, _ = self._greeting_context(request_id, resume_id, expected)
        try:
            validate_greeting_evidence(text, evidence, request["frozen_input"]["candidate_facts"])
        except ContractError as exc:
            raise MaterialIntegrityError(exc.codes[0]) from exc
        status, _ = greeting_review(text, allowed_urls=extract_user_allowed_urls(request["frozen_input"]))
        return self.repository.publish_greeting(request_id, resume_id, text, evidence, status, "manual", expected)

    def regenerate_greeting(
        self,
        request_id: str,
        resume_id: str | None,
        expected: str | None,
    ) -> dict[str, Any]:
        request, _ = self._greeting_context(request_id, resume_id, expected)
        run_mode = "production" if self.mode == "production" else "fake"
        source_mode = "model" if self.mode == "production" else "fake"
        latest_fact_id, latest_pref_id = self.repository.latest_profile_version_ids()
        req_job_id = request.get("job_id")
        req_fact_id = str(request.get("fact_version_id") or "")
        req_pref_id = str(request.get("preference_version_id") or "")
        fact_changed = bool(req_fact_id and latest_fact_id is not None and str(latest_fact_id) != req_fact_id)
        pref_changed = bool(req_pref_id and latest_pref_id is not None and str(latest_pref_id) != req_pref_id)
        profile_updated = req_job_id is not None and (fact_changed or pref_changed)
        if profile_updated:
            greeting_pref_override = "" if pref_changed else str((request.get("frozen_input") or {}).get("greeting_preference") or "")
            fresh_request = self.repository.create_request(
                int(req_job_id),
                None,
                greeting_pref_override,
                mode=run_mode,
                request_kind="greeting",
                parent_request_id=request_id,
                initial_status="running",
            )
            fresh_id = fresh_request["id"]
            fresh_frozen = fresh_request["frozen_input"]
            fresh_ingest_mode = str(fresh_request.get("ingest_mode") or request.get("ingest_mode") or "")
            correction_count = 0
            try:
                choice, correction_count, errs, _ = self._invoke_greeting(
                    fresh_frozen,
                    fresh_id,
                    ingest_mode=fresh_ingest_mode,
                )
            except ModelProviderError as exc:
                self.repository.mark_part_failure(fresh_id, "greeting", exc.code)
                self.repository.finish(fresh_id, correction_count)
                raise MaterialIntegrityError(exc.code) from exc
            except Exception as exc:
                code = self._error_code(exc)
                self.repository.mark_part_failure(fresh_id, "greeting", code)
                self.repository.finish(fresh_id, correction_count)
                raise MaterialIntegrityError(code) from exc
            if choice is None:
                code = errs[0] if errs else "GREETING_OUTPUT_INVALID"
                self.repository.mark_part_failure(fresh_id, "greeting", code)
                self.repository.finish(fresh_id, correction_count)
                raise MaterialIntegrityError(code)
            status, _ = greeting_review(choice.text, allowed_urls=extract_user_allowed_urls(fresh_frozen))
            published = self.repository.publish_greeting(
                fresh_id,
                None,
                choice.text,
                choice.evidence_ids,
                status,
                source_mode,
                None,
            )
            self.repository.finish(fresh_id, correction_count)
            return published

        frozen = request["frozen_input"]
        req_ingest_mode = str(request.get("ingest_mode") or "")
        try:
            choice, _, errs, _ = self._invoke_greeting(
                frozen,
                request_id,
                ingest_mode=req_ingest_mode,
            )
        except ModelProviderError as exc:
            raise MaterialIntegrityError(exc.code) from exc
        except (MaterialIntegrityError, MaterialConflict):
            raise
        except Exception as exc:
            raise MaterialIntegrityError(self._error_code(exc)) from exc
        if choice is None:
            raise MaterialIntegrityError(errs[0] if errs else "GREETING_OUTPUT_INVALID")
        status, _ = greeting_review(choice.text, allowed_urls=extract_user_allowed_urls(frozen))
        return self.repository.publish_greeting(
            request_id,
            resume_id,
            choice.text,
            choice.evidence_ids,
            status,
            source_mode,
            expected,
        )

    def reflow(self, resume_id: str, expected_current: str, layout: dict[str, Any]) -> dict[str, Any]:
        if resume_id != expected_current:
            raise MaterialConflict("RESUME_VERSION_CONFLICT")
        resume = self.repository.resume(resume_id)
        old = self.repository.request(resume["request_id"])
        current = self.repository.latest_resume_for_job(old["job_id"])
        if current is None or current["id"] != expected_current:
            raise MaterialConflict("RESUME_VERSION_CONFLICT")
        frozen = self.repository.validate_frozen(old, require_current_job=False)
        effective_layout = dict(layout)
        if "theme_id" in effective_layout and effective_layout["theme_id"] is not None:
            try:
                resolved_theme = resolve_theme_id(effective_layout["theme_id"], strict=True)
            except ValueError as exc:
                raise MaterialIntegrityError("INVALID_RESUME_THEME") from exc
        else:
            applied_layout = resume.get("artifact", {}).get("page_fit", {}).get("applied_layout")
            fallback_layout = old.get("layout")
            inherited_source = (
                applied_layout
                if isinstance(applied_layout, dict) and applied_layout
                else (fallback_layout if isinstance(fallback_layout, dict) else {})
            )
            resolved_theme = resolve_theme_id(inherited_source.get("theme_id"))
        if resolved_theme == DEFAULT_RESUME_THEME_ID:
            effective_layout.pop("theme_id", None)
        else:
            effective_layout["theme_id"] = resolved_theme
        reflow_kind = "both" if self.repository.latest_greeting(resume_id) is not None else "resume"
        item = self.repository.create_request(
            old["job_id"],
            old["review_item_id"],
            frozen.get("greeting_preference", ""),
            mode="local_reflow",
            request_kind=reflow_kind,
            parent_request_id=old["id"],
            parent_resume_version_id=resume_id,
            layout=effective_layout,
            frozen_override=frozen,
        )
        self.start()
        self._wake.set()
        return item

    def _origin_resume_for_lineage(self, resume: dict[str, Any]) -> dict[str, Any]:
        """Walk parent_version_id upward within the same job & frozen_input_sha256 (reading DB content even if old artifacts were cleaned)."""
        parent_id = resume.get("parent_version_id")
        if not parent_id:
            return resume
        cur_req = self.repository.request(resume["request_id"])
        if "job_id" not in cur_req or "frozen_input_sha256" not in cur_req:
            return resume
        target_job_id = int(cur_req["job_id"])
        target_frozen_sha = str(cur_req["frozen_input_sha256"])
        origin = resume
        visited = {str(resume.get("id", ""))}
        while parent_id:
            pid = str(parent_id)
            if pid in visited:
                break
            visited.add(pid)
            with connect(self.repository.path) as cx:
                row = cx.execute(
                    "SELECT r.id, r.request_id, r.parent_version_id, r.content_json, r.content_sha256, "
                    "m.job_id, m.frozen_input_sha256 "
                    "FROM resume_versions r JOIN material_requests m ON m.id=r.request_id "
                    "WHERE r.id=?",
                    (pid,),
                ).fetchone()
            if row is None:
                break
            if int(row["job_id"]) != target_job_id or str(row["frozen_input_sha256"]) != target_frozen_sha:
                break
            content_raw = str(row["content_json"])
            if sha256_text(content_raw) != str(row["content_sha256"]):
                break
            origin = {
                "id": str(row["id"]),
                "request_id": str(row["request_id"]),
                "parent_version_id": row["parent_version_id"],
                "content": json.loads(content_raw),
            }
            parent_id = row["parent_version_id"]
        return origin

    def source_order(self, resume_id: str, expected_current: str, order: dict[str, Any]) -> dict[str, Any]:
        resume = self.repository.resume(resume_id)
        request = self.repository.request(resume["request_id"])
        frozen = self.repository.validate_frozen(request, require_current_job=False)
        applied_layout = resume.get("artifact", {}).get("page_fit", {}).get("applied_layout") or request.get("layout")
        base_layout = _clean_layout(applied_layout)
        if frozen.get("resume_flow") != "general-v1":
            raise MaterialIntegrityError("MATERIAL_CONTRACT_VERSION_DRIFT")
        order_payload = dict(order)
        raw_section_order = order_payload.pop("section_order", None)
        try:
            section_order = (
                validate_section_order(raw_section_order)
                if raw_section_order is not None
                else resume["content"].get("section_order")
            )
            selected = content_choice(resume["content"]).model_dump()
            origin_resume = self._origin_resume_for_lineage(resume)
            origin_selected = content_choice(origin_resume["content"]).model_dump()
            allowed_project_ids = set(origin_selected["project_ids"]) | set(selected["project_ids"])
            allowed_skill_ids = set(origin_selected["skill_ids"]) | set(selected["skill_ids"])
            allowed_project_content = {
                pid: set(origin_selected["project_content_ids"].get(pid, []))
                | set(selected["project_content_ids"].get(pid, []))
                for pid in set(origin_selected["project_content_ids"]) | set(selected["project_content_ids"])
            }
            allowed_work_content = {
                wid: set(origin_selected["work_content_ids"].get(wid, []))
                | set(selected["work_content_ids"].get(wid, []))
                for wid in set(origin_selected["work_content_ids"]) | set(selected["work_content_ids"])
            }
            choice = ResumeChoice.model_validate(order_payload)
            value = choice.model_dump()
            if not (set(value["project_ids"]) <= allowed_project_ids) or not (
                set(value["skill_ids"]) <= allowed_skill_ids
            ):
                raise ValueError("SELECTED_SET_CHANGED")
            if not (set(value["project_content_ids"]) <= set(allowed_project_content)) or any(
                not (set(items) <= allowed_project_content[parent])
                for parent, items in value["project_content_ids"].items()
            ):
                raise ValueError("SELECTED_SET_CHANGED")
            if not (set(value["work_content_ids"]) <= set(allowed_work_content)) or any(
                not (set(items) <= allowed_work_content[parent])
                for parent, items in value["work_content_ids"].items()
            ):
                raise ValueError("SELECTED_SET_CHANGED")
            pruned_project_content = {
                pid: items for pid, items in value["project_content_ids"].items() if items
            }
            pruned_project_ids = [
                pid for pid in value["project_ids"] if pruned_project_content.get(pid)
            ]
            if len(pruned_project_ids) != len(value["project_ids"]) or set(pruned_project_content) != set(
                value["project_content_ids"]
            ):
                value = {
                    **value,
                    "project_ids": pruned_project_ids,
                    "project_content_ids": pruned_project_content,
                }
                choice = ResumeChoice.model_validate(value)
            _validate_resume(choice, frozen, enforce_fixed=False)
            materialized = materialize_resume(frozen, choice)
            if section_order and tuple(section_order) != DEFAULT_SECTION_ORDER:
                materialized = {**materialized, "section_order": list(section_order)}
            elif "section_order" in materialized:
                materialized = {key: val for key, val in materialized.items() if key != "section_order"}
            _assert_verbatim_local(materialized, frozen, enforce_fixed=False)
        except (ValueError, ContractError) as exc:
            raise MaterialIntegrityError(str(exc)) from exc
        return self.reflow(
            resume_id,
            expected_current,
            {**base_layout, "selection_order": value, "section_order": section_order},
        )

    def download_path(self, resume_id: str, kind: str) -> Path:
        resume = self.repository.resume(resume_id)
        request = self.repository.request(resume["request_id"])
        self.repository.validate_frozen(request, require_current_job=False)
        self.renderer.verify_artifact(resume["artifact"], request["id"], resume_id)
        return guarded_child(self.renderer.root, resume["artifact"][kind]["path"])

    def page_path(self, resume_id: str, page: int) -> Path:
        resume = self.repository.resume(resume_id)
        request = self.repository.request(resume["request_id"])
        self.repository.validate_frozen(request, require_current_job=False)
        self.renderer.verify_artifact(resume["artifact"], request["id"], resume_id)
        path, digest = self.repository.artifact_page(resume_id, page)
        return self.renderer.verify_page(path, digest)

    def export_filename(self, resume_id: str, ext: str, page: int | None = None) -> str:
        """Build a dynamic export filename from frozen candidate name and job title/company."""
        resume = self.repository.resume(resume_id)
        request = self.repository.request(resume["request_id"])
        frozen = request.get("frozen_input") or {}
        basic_info = (frozen.get("candidate_facts") or {}).get("basic_info") or []
        candidate_name = ""
        if isinstance(basic_info, list):
            parsed_contacts = contacts(basic_info)
            if "name" in parsed_contacts:
                candidate_name = str(parsed_contacts["name"][0] or "").strip()
            else:
                for item in basic_info:
                    label = str(item.get("label") or "").strip().lower()
                    if label in {"姓名", "名字", "name"}:
                        candidate_name = str(item.get("text") or "").strip()
                        if candidate_name:
                            break
        frozen_job = frozen.get("job") or {}
        job_title = str(frozen_job.get("title") or request.get("title") or "")
        company = str(frozen_job.get("company") or request.get("company") or "")
        return build_resume_export_filename(candidate_name, job_title, company, ext, page=page)

    def interview_options(self, job_id: int, *, job_note: str = "") -> dict[str, Any]:
        return resume_options(self.repository.path, job_id, job_note=job_note)

    def prepare_interview(
        self,
        job_id: int,
        resume_id: str,
        mode: str,
        followup: str,
        duration: int,
        *,
        interview_round: str = "round1",
        extra_context: str = "",
        job_note: str = "",
        include_job_note: bool = False,
        include_jd_hard_gaps: bool = False,
        include_past_exposed_gaps: bool = False,
    ) -> dict[str, Any]:
        return prepare_interview(
            self.repository.path,
            self.renderer.template.parent,
            job_id,
            resume_id,
            mode,
            followup,
            duration,
            interview_round=interview_round,
            extra_context=extra_context,
            job_note=job_note,
            include_job_note=include_job_note,
            include_jd_hard_gaps=include_jd_hard_gaps,
            include_past_exposed_gaps=include_past_exposed_gaps,
        )

    def list_interview_records(self, job_id: int) -> dict[str, Any]:
        items = list_interview_records(self.repository.path, job_id)
        return {
            "job_id": job_id,
            "items": items,
            "aggregated_exposed_gaps": aggregated_exposed_gaps(self.repository.path, job_id),
        }

    def create_interview_record(
        self,
        job_id: int,
        *,
        round_name: str,
        interview_at: str | None = None,
        resume_version_id: str | None = None,
        notes_text: str = "",
        external_debrief_text: str = "",
        exposed_gaps: list[str] | None = None,
    ) -> dict[str, Any]:
        return create_interview_record(
            self.repository.path,
            job_id,
            round_name=round_name,
            interview_at=interview_at,
            resume_version_id=resume_version_id,
            notes_text=notes_text,
            external_debrief_text=external_debrief_text,
            exposed_gaps=exposed_gaps,
        )

    def update_interview_record(
        self,
        job_id: int,
        record_id: int,
        *,
        round_name: str,
        interview_at: str | None = None,
        resume_version_id: str | None = None,
        notes_text: str = "",
        external_debrief_text: str = "",
        exposed_gaps: list[str] | None = None,
    ) -> dict[str, Any]:
        return update_interview_record(
            self.repository.path,
            job_id,
            record_id,
            round_name=round_name,
            interview_at=interview_at,
            resume_version_id=resume_version_id,
            notes_text=notes_text,
            external_debrief_text=external_debrief_text,
            exposed_gaps=exposed_gaps,
        )

    def delete_interview_record(self, job_id: int, record_id: int) -> dict[str, Any]:
        return delete_interview_record(self.repository.path, job_id, record_id)

    def extract_interview_gaps(self, job_id: int, debrief_text: str) -> dict[str, Any]:
        assert_job_exists(self.repository.path, job_id)
        return {"exposed_gaps": extract_exposed_gaps(debrief_text)}
