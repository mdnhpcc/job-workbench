from __future__ import annotations

import threading
from unicodedata import category

from backend.collection.cities import SNAPSHOT_CITY_CODE, city_code
from backend.collection.connectors.fixture import InMemoryFixtureConnector, SafetySignal
from backend.collection.connectors.native_cdp import (
    CollectionStopped,
    ConnectorTerminalError,
    DetailPageRuntimeError,
    DetailPageTimeoutError,
    JobUnavailableError,
    NativeChromeConnector as ChromeConnector,
    close_preserved_target,
)
from backend.collection.filters import is_daily_or_hourly_salary, is_inactive_hr_status, salary_matches_range
from backend.collection.repository import CollectionRepository, QuotaExceeded
from backend.collection.search_filters import validate_snapshot
from backend.db import connect
from backend.job_bindings import upsert_job_chat_binding
from backend.preparation.service import PreparationFailure, PreparationService
from backend.preparation.redaction import RedactionFailure
from backend.observability import RuntimeObservability


MAX_CONSECUTIVE_DETAIL_TIMEOUTS = 3
MAX_CONSECUTIVE_DETAIL_RUNTIME_ERRORS = 3


class RecoverableCollectionInterruption(RuntimeError):
    """Recoverable interruption that allows the user to resume via continue."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def _is_recoverable_terminal(exc: ConnectorTerminalError) -> bool:
    return exc.code in {"CDP_TIMEOUT", "CDP_DISCONNECTED", "IPC_EOF"} and exc.operation == "navigate"


def _readable_salary_text(value: str) -> str:
    text = str(value or "").strip()
    if not text or any(category(ch) == "Co" for ch in text):
        return ""
    return text


def _detail_salary_reject_reason(
    detail_salary: str,
    *,
    local_salary_filter: dict | None,
    skip_daily_or_hourly: bool,
) -> str | None:
    clean_salary = _readable_salary_text(detail_salary)
    if not clean_salary:
        return None
    if local_salary_filter and (
        local_salary_filter.get("min_k") is not None or local_salary_filter.get("max_k") is not None
    ):
        if not salary_matches_range(
            clean_salary,
            min_k=local_salary_filter.get("min_k"),
            max_k=local_salary_filter.get("max_k"),
        ):
            return "salary_rejected"
    if skip_daily_or_hourly and is_daily_or_hourly_salary(clean_salary):
        return "daily_or_hourly_rejected"
    return None


class CollectionRunner:
    def __init__(
        self,
        repository: CollectionRepository,
        preparation: PreparationService,
        connector_factory=None,
        *,
        observability: RuntimeObservability | None = None,
        risk_cooldown_store=None,
    ):
        self.repository = repository
        self.preparation = preparation
        self.connector_factory = connector_factory or InMemoryFixtureConnector
        self.observability = observability
        self.risk_cooldown_store = risk_cooldown_store
        self._preserved_tabs: dict[str, dict] = {}
        self._preserved_lock = threading.Lock()

    def _save_preserved_tab(self, task_id: str, snapshot: dict) -> None:
        with self._preserved_lock:
            self._preserved_tabs[task_id] = snapshot

    def _pop_preserved_tab(self, task_id: str) -> dict | None:
        with self._preserved_lock:
            return self._preserved_tabs.pop(task_id, None)

    def cleanup_preserved_tab(self, task_id: str | None = None) -> None:
        entries: list[dict] = []
        with self._preserved_lock:
            if task_id is None:
                entries = list(self._preserved_tabs.values())
                self._preserved_tabs.clear()
            else:
                item = self._preserved_tabs.pop(task_id, None)
                if item is not None:
                    entries.append(item)
        for entry in entries:
            close_preserved_target(
                str(entry.get("cdp_url") or ""),
                str(entry.get("target_id") or ""),
                _test_origin=entry.get("_test_origin"),
            )

    def _handle_failure(self, task_id: str, exc: Exception) -> None:
        if isinstance(exc, QuotaExceeded):
            self.repository.set_status_if_running(task_id, "paused", str(exc))
            if self.observability is not None:
                self.observability.log_safety_audit(
                    module="collection",
                    task_id=task_id,
                    event_kind="quota_paused",
                    reason_code=str(exc),
                )
        elif isinstance(exc, RecoverableCollectionInterruption):
            self.repository.set_status_if_running(task_id, "interrupted", exc.reason)
            if self.observability is not None:
                self.observability.log_safety_audit(
                    module="collection",
                    task_id=task_id,
                    event_kind="recoverable_interruption",
                    reason_code=exc.reason,
                )
        elif isinstance(exc, CollectionStopped):
            return
        elif isinstance(exc, SafetySignal):
            self.repository.set_status_if_running(task_id, "failed", f"safety_{exc}")
            cooldown_state = None
            if self.risk_cooldown_store is not None:
                cooldown_state = self.risk_cooldown_store.trigger(
                    "collection",
                    f"safety_{exc}",
                )
            if self.observability is not None:
                self.observability.log_safety_audit(
                    module="collection",
                    task_id=task_id,
                    event_kind="safety_signal",
                    reason_code=f"safety_{exc}",
                    cooldown_minutes=cooldown_state.get("remaining_minutes") if cooldown_state else None,
                    cooldown_until=cooldown_state.get("expires_at") if cooldown_state else None,
                )
        elif isinstance(exc, ConnectorTerminalError):
            next_status = "interrupted" if _is_recoverable_terminal(exc) else "failed"
            self.repository.set_status_if_running(task_id, next_status, str(exc))
            if self.observability is not None:
                self.observability.log_safety_audit(
                    module="collection",
                    task_id=task_id,
                    event_kind="recoverable_interruption" if next_status == "interrupted" else "terminal_error",
                    reason_code=str(exc),
                )
        elif isinstance(exc, ValueError):
            self.repository.set_status_if_running(task_id, "failed", str(exc))
        else:
            self.repository.set_status_if_running(task_id, "failed", type(exc).__name__)

    def run(self, task_id: str, *, continued: bool = False) -> dict:
        task = self.repository.claim_execution(task_id, continued=continued)
        settings, search = task["settings"], task["search"]
        local_salary_filter = task.get("local_salary_filter")
        preserved = self._pop_preserved_tab(task_id) if continued else None
        if not continued:
            self.cleanup_preserved_tab()
        connector = None
        try:
            validate_snapshot(search, stored=True)
            if SNAPSHOT_CITY_CODE not in search:
                search[SNAPSHOT_CITY_CODE] = city_code(search["cities"][0], builtin=True)
            if search.get("connector_mode", "fixture") == "chrome":
                connector_kwargs: dict = {
                    "delay_multiplier": settings["delay_multiplier"],
                    "stopped": lambda: not self.repository.is_running(task_id),
                }
                if preserved is not None and preserved.get("cdp_url") == search.get("cdp_url"):
                    connector_kwargs["reuse_target_id"] = preserved.get("target_id")
                    connector_kwargs["initial_list_search"] = preserved.get("list_search")
                    connector_kwargs["initial_list_parameters"] = preserved.get("list_parameters")
                    connector_kwargs["initial_loaded_ids"] = preserved.get("loaded_ids")
                elif preserved is not None:
                    close_preserved_target(
                        str(preserved.get("cdp_url") or ""),
                        str(preserved.get("target_id") or ""),
                        _test_origin=preserved.get("_test_origin"),
                    )
                connector = ChromeConnector(search["cdp_url"], **connector_kwargs)
            else:
                connector = self.connector_factory(task["fixture_id"])
            pending_outcome: tuple[str, str, str | None] | None = None
            unhandled_exc = False
            with connector:
                try:
                    if continued and not self._process_due(task_id, connector, settings, local_salary_filter=local_salary_filter):
                        pending_outcome = None
                    else:
                        early_exit = False
                        for city in search["cities"]:
                            if early_exit or not self.repository.is_running(task_id):
                                break
                            for keyword in search["keywords"]:
                                if early_exit or not self.repository.is_running(task_id):
                                    break
                                combo_search = {**search, "cities": [city], "keywords": [keyword]}
                                if continued and all(any(item["status"] == "completed" for item in self.repository.batch_attempts(task_id, f"{city}:{keyword}:{number}")) for number in range(1, settings["max_batches_per_combo"] + 1)):
                                    continue
                                for batch_number in range(1, settings["max_batches_per_combo"] + 1):
                                    if not self.repository.is_running(task_id):
                                        break
                                    logical_key = f"{city}:{keyword}:{batch_number}"
                                    attempts = self.repository.batch_attempts(task_id, logical_key)
                                    completed = any(item["status"] == "completed" for item in attempts)
                                    if completed and (not continued or getattr(connector, "reused_list_tab", False)):
                                        continue
                                    # A new connector must reconstruct the original list.
                                    # These real list accesses consume the same daily quota.
                                    key = f"restore:{logical_key}" if completed else logical_key
                                    key_attempts = self.repository.batch_attempts(task_id, key)
                                    batch_key = f"{key}:attempt-{len(key_attempts) + 1}"
                                    if check_terminal := getattr(connector, 'check_terminal', None):
                                        check_terminal()
                                    batch_id = self.repository.reserve_batch(task_id, batch_key, settings["daily_list_limit"])
                                    if not getattr(connector, 'paces_requests', False) and connector.wait(0.12 * settings["delay_multiplier"], lambda: not self.repository.is_running(task_id)):
                                        break
                                    try:
                                        cards = connector.list_batch(batch_number, combo_search)
                                        if not self.repository.is_running(task_id):
                                            break
                                        for card in cards:
                                            self.repository.stage_card(batch_id, card.model_dump(mode="json"), combo_search)
                                        list_state = getattr(connector, "list_state", "")
                                        self.repository.finish_batch(
                                            batch_id,
                                            "list_no_progress_end_unknown"
                                            if list_state == "no_progress"
                                            else ("boss_search_empty_shell" if list_state == "empty_shell" else ""),
                                        )
                                    except (SafetySignal, CollectionStopped):
                                        raise
                                    except Exception as exc:
                                        self.repository.finish_batch(batch_id, str(exc))
                                        raise
                                    if not getattr(connector, 'paces_requests', False) and connector.wait(0.08 * settings["delay_multiplier"], lambda: not self.repository.is_running(task_id)):
                                        break
                                    if not self._process_due(task_id, connector, settings, local_salary_filter=local_salary_filter):
                                        break
                                    state = getattr(connector, "list_state", "advanced")
                                    if state == "confirmed_end":
                                        pending_outcome = ("completed", "confirmed_site_end", None)
                                        early_exit = True
                                        break
                                    if state == "empty_shell":
                                        pending_outcome = ("paused", "boss_search_empty_shell", "empty_shell_paused")
                                        early_exit = True
                                        break
                                    if state == "no_progress":
                                        pending_outcome = ("paused", "list_no_progress_end_unknown", None)
                                        early_exit = True
                                        break
                        if not early_exit and self.repository.is_running(task_id):
                            pending_outcome = ("completed", "batch_limit_end_unknown", None)
                except QuotaExceeded as exc:
                    pending_outcome = ("paused", str(exc), "quota_paused")
                except RecoverableCollectionInterruption as exc:
                    pending_outcome = ("interrupted", exc.reason, "recoverable_interruption")
                except CollectionStopped:
                    pending_outcome = None
                except BaseException:
                    unhandled_exc = True
                    raise
                finally:
                    if not unhandled_exc:
                        effective_status = (
                            pending_outcome[0]
                            if pending_outcome is not None
                            else self.repository.task(task_id)["status"]
                        )
                        if effective_status in {"paused", "interrupted"} and getattr(connector, "can_preserve_list_tab", False):
                            snapshot = connector.preserved_tab_snapshot()
                            if snapshot is not None:
                                connector.preserve_list_tab = True
                                self._save_preserved_tab(task_id, snapshot)
                        else:
                            self._pop_preserved_tab(task_id)
                    else:
                        self._pop_preserved_tab(task_id)
            if pending_outcome is not None:
                status, reason, event_kind = pending_outcome
                self.repository.set_status_if_running(task_id, status, reason)
                if event_kind is not None and self.observability is not None:
                    self.observability.log_safety_audit(
                        module="collection",
                        task_id=task_id,
                        event_kind=event_kind,
                        reason_code=reason,
                    )
        except Exception as exc:
            self._handle_failure(task_id, exc)
        finally:
            if connector is not None:
                if getattr(connector, "cleanup_error", None):
                    self._pop_preserved_tab(task_id)
                self.repository.record_actions(
                    task_id, actions=list(connector.actions), requests=list(connector.requests),
                    blocked_requests=list(connector.blocked_requests),
                    request_count=getattr(connector, "request_count", None),
                    blocked_request_count=getattr(connector, "blocked_request_count", None),
                )
        return self.repository.task(task_id)

    def _process_due(self, task_id: str, connector, settings: dict, *, local_salary_filter: dict | None = None) -> bool:
        closed_skipped = 0
        consecutive_detail_timeouts = 0
        consecutive_detail_runtime_errors = 0
        salary_filter = local_salary_filter if local_salary_filter is not None else settings.get("local_salary_filter")
        skip_daily_or_hourly = bool(settings.get("skip_daily_or_hourly", False))
        skip_inactive_hr = bool(settings.get("skip_inactive_hr", False))
        try:
            for encounter in self.repository.due_encounters(task_id):
                if not self.repository.is_running(task_id):
                    return False
                if check_terminal := getattr(connector, 'check_terminal', None):
                    check_terminal()
                attempt_id = self.repository.reserve_detail(task_id, int(encounter["id"]), str(encounter["queue_token"]), settings["daily_detail_limit"])
                if not getattr(connector, 'paces_requests', False) and connector.wait(0.08 * settings["delay_multiplier"], lambda: not self.repository.is_running(task_id)):
                    return False
                try:
                    detail = connector.detail(str(encounter["stable_job_id"]))
                    if detail.unavailable_reason:
                        raise JobUnavailableError(detail.unavailable_reason)
                    detail_reject_reason = _detail_salary_reject_reason(
                        detail.salary,
                        local_salary_filter=salary_filter,
                        skip_daily_or_hourly=skip_daily_or_hourly,
                    )
                    if detail_reject_reason:
                        self.repository.skip_detail_attempt(attempt_id, detail_reject_reason)
                        consecutive_detail_timeouts = 0
                        consecutive_detail_runtime_errors = 0
                        continue
                    if skip_inactive_hr and is_inactive_hr_status(detail.hr_active):
                        self.repository.skip_detail_attempt(attempt_id, "inactive_hr_rejected")
                        consecutive_detail_timeouts = 0
                        consecutive_detail_runtime_errors = 0
                        continue
                    raw_text = detail.raw_text
                    benefits_extra = detail.benefits_text.strip()
                    if benefits_extra and benefits_extra not in raw_text:
                        raw_text = raw_text.rstrip() + "\n\n福利待遇\n" + benefits_extra
                    self.repository.store_attempt_raw(attempt_id, raw_text, detail.acquired_at)
                    if not self.repository.is_running(task_id):
                        return False
                    self.preparation.promote(attempt_id, detail_salary=detail.salary)
                    if detail.hr_name.strip() or detail.hr_title.strip() or detail.hr_active.strip():
                        with connect(self.repository.path) as cx:
                            job_row = cx.execute(
                                "SELECT id, company FROM jobs WHERE platform='boss' AND stable_job_id=?",
                                (str(encounter["stable_job_id"]),),
                            ).fetchone()
                        if job_row is not None:
                            upsert_job_chat_binding(
                                self.repository.path,
                                int(job_row["id"]),
                                hr_name=detail.hr_name,
                                hr_title=detail.hr_title,
                                hr_active=detail.hr_active,
                                observed_company=str(job_row["company"] or ""),
                                source="collection",
                            )
                    consecutive_detail_timeouts = 0
                    consecutive_detail_runtime_errors = 0
                except SafetySignal:
                    raise
                except CollectionStopped:
                    return False
                except DetailPageTimeoutError as exc:
                    consecutive_detail_timeouts += 1
                    consecutive_detail_runtime_errors = 0
                    self.repository.fail_attempt(attempt_id, exc.reason)
                    if consecutive_detail_timeouts >= MAX_CONSECUTIVE_DETAIL_TIMEOUTS:
                        raise RecoverableCollectionInterruption("consecutive_detail_timeouts") from None
                except DetailPageRuntimeError as exc:
                    consecutive_detail_runtime_errors += 1
                    consecutive_detail_timeouts = 0
                    self.repository.fail_attempt(attempt_id, exc.reason)
                    if self.observability is not None:
                        diag = exc.diagnostic or {}
                        self.observability.log_safety_audit(
                            module="collection",
                            task_id=task_id,
                            event_kind="detail_runtime_exception",
                            reason_code=exc.reason,
                            script_check=str(diag.get("check") or "unknown"),
                            js_error_type=str(diag.get("type") or "unknown"),
                            js_line=diag.get("line") if isinstance(diag.get("line"), int) else None,
                            js_column=diag.get("column") if isinstance(diag.get("column"), int) else None,
                        )
                    if consecutive_detail_runtime_errors >= MAX_CONSECUTIVE_DETAIL_RUNTIME_ERRORS:
                        raise RecoverableCollectionInterruption("consecutive_detail_runtime_errors") from None
                except JobUnavailableError as exc:
                    consecutive_detail_timeouts = 0
                    consecutive_detail_runtime_errors = 0
                    closed_skipped += 1
                    self.repository.fail_attempt(attempt_id, f"job_unavailable:{exc.reason}")
                    self.repository.mark_job_closed_if_exists(str(encounter["stable_job_id"]))
                except ConnectorTerminalError as exc:
                    self.repository.fail_attempt(attempt_id, str(exc))
                    raise
                except Exception as exc:
                    if isinstance(exc, PreparationFailure) and str(exc) == "JOB_CLOSED":
                        consecutive_detail_timeouts = 0
                        consecutive_detail_runtime_errors = 0
                        closed_skipped += 1
                        self.repository.fail_attempt(attempt_id, "job_unavailable:job_closed")
                        self.repository.mark_job_closed_if_exists(str(encounter["stable_job_id"]))
                        continue
                    reason = str(exc) if isinstance(exc, (PreparationFailure, RedactionFailure)) else type(exc).__name__
                    if isinstance(exc, TimeoutError) and exc.args == ("BOSS_PAGE_TIMEOUT",):
                        reason = "TimeoutError:BOSS_PAGE_TIMEOUT:page-read"
                    self.repository.fail_attempt(attempt_id, reason)
            return True
        finally:
            if closed_skipped > 0 and self.observability is not None:
                self.observability.log_safety_audit(
                    module="collection",
                    task_id=task_id,
                    event_kind="job_closed_skip",
                    closed_skipped_count=closed_skipped,
                )
