from __future__ import annotations

import threading
from unicodedata import category

from backend.collection.adapters import CollectorRegistry, default_registry
from backend.collection.connectors.fixture import InMemoryFixtureConnector, SafetySignal
from backend.collection.connectors.job51 import Job51NativeChromeConnector as Job51ChromeConnector
from backend.collection.connectors.liepin import LiepinNativeChromeConnector as LiepinChromeConnector
from backend.collection.connectors.zhilian import (
    ZhilianNativeChromeConnector as ZhilianChromeConnector,
    infer_zhilian_employment_type,
)
from backend.collection.connectors.native_cdp import (
    CollectionStopped,
    ConnectorTerminalError,
    DetailPageRuntimeError,
    DetailPageTimeoutError,
    JobUnavailableError,
    NativeChromeConnector as ChromeConnector,
    RecoverableCollectionInterruption,
    close_preserved_target,
)
from backend.collection.filters import is_daily_or_hourly_salary, is_inactive_hr_status, prefilter, salary_matches_range
from backend.collection.repository import CollectionRepository, QuotaExceeded, now_text
from backend.collection.schemas import Detail
from backend.db import connect
from backend.job_bindings import upsert_job_chat_binding
from backend.preparation.service import PreparationFailure, PreparationService
from backend.preparation.redaction import RedactionFailure, redact_text
from backend.observability import RuntimeObservability


MAX_CONSECUTIVE_DETAIL_TIMEOUTS = 3
MAX_CONSECUTIVE_DETAIL_RUNTIME_ERRORS = 3
MAX_CONSECUTIVE_LIEPIN_LOGIN_WALLS = 5


class LiepinLoginWallPaused(RuntimeError):
    """Paused automatically after consecutive Liepin detail login walls."""

    def __init__(self, reason: str = "liepin_login_wall_consecutive"):
        self.reason = reason
        super().__init__(reason)


def _is_recoverable_terminal(exc: ConnectorTerminalError) -> bool:
    return exc.code in {"CDP_TIMEOUT", "CDP_DISCONNECTED", "IPC_EOF"} and exc.operation == "navigate"


def _readable_salary_text(value: str) -> str:
    text = str(value or "").strip()
    if not text or any(category(ch) == "Co" for ch in text):
        return ""
    return text


def _contains_sensitive_text(raw_text: str, company: str = "") -> bool:
    try:
        return redact_text(raw_text, company=company, validate_retention=False) != raw_text
    except RedactionFailure:
        return True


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
        registry: CollectorRegistry | None = None,
        platform_connector_factories: dict | None = None,
    ):
        self.repository = repository
        self.preparation = preparation
        self.connector_factory = connector_factory or InMemoryFixtureConnector
        self.observability = observability
        self.risk_cooldown_store = risk_cooldown_store
        self.registry = registry or default_registry()
        self.platform_connector_factories = dict(platform_connector_factories or {})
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

    def _handle_failure(self, task_id: str, exc: Exception, *, platform: str = "boss") -> None:
        if isinstance(exc, QuotaExceeded):
            self.repository.set_status_if_running(task_id, "paused", str(exc))
            if self.observability is not None:
                self.observability.log_safety_audit(
                    module="collection",
                    task_id=task_id,
                    event_kind="quota_paused",
                    reason_code=str(exc),
                )
        elif isinstance(exc, LiepinLoginWallPaused):
            self.repository.set_status_if_running(task_id, "paused", exc.reason)
            if self.observability is not None:
                self.observability.log_safety_audit(
                    module="collection",
                    task_id=task_id,
                    event_kind="liepin_login_wall_paused",
                    reason_code=exc.reason,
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
                    platform=platform,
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
        platform = str(task.get("platform") or "boss")
        settings, search = task["settings"], task["search"]
        local_salary_filter = task.get("local_salary_filter")
        preserved = self._pop_preserved_tab(task_id) if (continued and platform == "boss") else None
        if not continued and platform == "boss":
            self.cleanup_preserved_tab()
        connector = None
        try:
            adapter = self.registry.get(platform)
            adapter.validate_search_snapshot(search, stored=True)
            city_key = adapter.snapshot_city_code_key
            if city_key not in search:
                search[city_key] = adapter.resolve_city_code(search["cities"][0], builtin=True)
            if search.get("connector_mode", "fixture") == "chrome":
                stopped_cb = lambda: not self.repository.is_running(task_id)
                if platform == "boss":
                    if preserved is not None and preserved.get("cdp_url") != search.get("cdp_url"):
                        close_preserved_target(
                            str(preserved.get("cdp_url") or ""),
                            str(preserved.get("target_id") or ""),
                            _test_origin=preserved.get("_test_origin"),
                        )
                        preserved = None
                    connector = adapter.build_chrome_connector(
                        search["cdp_url"],
                        settings=settings,
                        stopped=stopped_cb,
                        preserved_tab=preserved,
                        chrome_connector_cls=ChromeConnector,
                    )
                else:
                    chrome_cls = {
                        "liepin": LiepinChromeConnector,
                        "51job": Job51ChromeConnector,
                        "zhilian": ZhilianChromeConnector,
                    }.get(platform)
                    connector = adapter.build_chrome_connector(
                        search["cdp_url"],
                        settings=settings,
                        stopped=stopped_cb,
                        preserved_tab=None,
                        chrome_connector_cls=chrome_cls,
                    )
            else:
                if platform in self.platform_connector_factories:
                    connector = self.platform_connector_factories[platform](task["fixture_id"])
                elif platform == "boss":
                    connector = self.connector_factory(task["fixture_id"])
                else:
                    connector = adapter.build_fixture_connector(task["fixture_id"])
            pending_outcome: tuple[str, str, str | None] | None = None
            unhandled_exc = False
            with connector:
                try:
                    if continued and not self._process_due(
                        task_id,
                        connector,
                        settings,
                        platform=platform,
                        local_salary_filter=local_salary_filter,
                        search=search,
                    ):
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
                                    if completed and (
                                        not continued
                                        or adapter.pagination_mode == "direct_page"
                                        or getattr(connector, "reused_list_tab", False)
                                    ):
                                        continue
                                    # A new scroll-load connector must reconstruct the original list.
                                    # Direct-page adapters (e.g. Liepin) skip completed pages directly.
                                    key = f"restore:{logical_key}" if completed else logical_key
                                    key_attempts = self.repository.batch_attempts(task_id, key)
                                    batch_key = f"{key}:attempt-{len(key_attempts) + 1}"
                                    if check_terminal := getattr(connector, 'check_terminal', None):
                                        check_terminal()
                                    batch_id = self.repository.reserve_batch(task_id, batch_key, settings["daily_list_limit"])
                                    if not getattr(connector, 'paces_requests', False) and connector.wait(0.12 * settings["delay_multiplier"], lambda: not self.repository.is_running(task_id)):
                                        break
                                    batch_finished = False
                                    try:
                                        cards = connector.list_batch(batch_number, combo_search)
                                        if not self.repository.is_running(task_id):
                                            self.repository.finish_batch(batch_id, "collection_stopped")
                                            batch_finished = True
                                            break
                                        for card in cards:
                                            card_payload = card.model_dump(mode="json")
                                            if card.inline_detail_raw_text.strip():
                                                card_payload["inline_detail_raw_text"] = card.inline_detail_raw_text
                                                card_payload["inline_detail_acquired_at"] = card.inline_detail_acquired_at
                                            self.repository.stage_card(batch_id, card_payload, combo_search)
                                        list_state = getattr(connector, "list_state", "")
                                        self.repository.finish_batch(
                                            batch_id,
                                            "list_no_progress_end_unknown"
                                            if list_state == "no_progress"
                                            else ("boss_search_empty_shell" if list_state == "empty_shell" else ""),
                                        )
                                        batch_finished = True
                                    except SafetySignal as exc:
                                        if not batch_finished:
                                            self.repository.finish_batch(batch_id, f"safety_{exc}")
                                            batch_finished = True
                                        raise
                                    except CollectionStopped:
                                        if not batch_finished:
                                            self.repository.finish_batch(batch_id, "collection_stopped")
                                            batch_finished = True
                                        raise
                                    except Exception as exc:
                                        if not batch_finished:
                                            self.repository.finish_batch(batch_id, str(exc))
                                            batch_finished = True
                                        raise
                                    if not getattr(connector, 'paces_requests', False) and connector.wait(0.08 * settings["delay_multiplier"], lambda: not self.repository.is_running(task_id)):
                                        break
                                    if not self._process_due(
                                        task_id,
                                        connector,
                                        settings,
                                        platform=platform,
                                        local_salary_filter=local_salary_filter,
                                        search=combo_search,
                                    ):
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
                except LiepinLoginWallPaused as exc:
                    pending_outcome = ("paused", exc.reason, "liepin_login_wall_paused")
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
                        if (
                            platform == "boss"
                            and effective_status in {"paused", "interrupted"}
                            and getattr(connector, "can_preserve_list_tab", False)
                        ):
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
            self._handle_failure(task_id, exc, platform=platform)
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

    def _process_due(
        self,
        task_id: str,
        connector,
        settings: dict,
        *,
        platform: str = "boss",
        local_salary_filter: dict | None = None,
        search: dict | None = None,
    ) -> bool:
        closed_skipped = 0
        consecutive_detail_timeouts = 0
        consecutive_detail_runtime_errors = 0
        consecutive_liepin_login_walls = 0
        salary_filter = local_salary_filter if local_salary_filter is not None else settings.get("local_salary_filter")
        skip_daily_or_hourly = bool(settings.get("skip_daily_or_hourly", False))
        skip_inactive_hr = bool(settings.get("skip_inactive_hr", False))
        skip_headhunter = bool(settings.get("skip_headhunter", False))
        filter_irrelevant_titles = bool(settings.get("filter_irrelevant_titles", False))
        effective_search = search if isinstance(search, dict) else {}
        try:
            for encounter in self.repository.due_encounters(task_id):
                if not self.repository.is_running(task_id):
                    return False
                if check_terminal := getattr(connector, 'check_terminal', None):
                    check_terminal()
                attempt_id = self.repository.reserve_detail(task_id, int(encounter["id"]), str(encounter["queue_token"]), settings["daily_detail_limit"])
                card_data = encounter.get("card") or {}
                inline_raw = str(card_data.get("inline_detail_raw_text") or "")
                has_inline_detail = bool(inline_raw.strip())
                if not has_inline_detail and not getattr(connector, 'paces_requests', False) and connector.wait(0.08 * settings["delay_multiplier"], lambda: not self.repository.is_running(task_id)):
                    return False
                raw_stored = False
                raw_text = ""
                raw_company = ""
                try:
                    if has_inline_detail:
                        detail = Detail(
                            raw_text=inline_raw,
                            acquired_at=str(card_data.get("inline_detail_acquired_at") or now_text()),
                        )
                    else:
                        detail = connector.detail(str(encounter["stable_job_id"]))
                    if detail.unavailable_reason:
                        raise JobUnavailableError(detail.unavailable_reason)
                    card_salary_present = bool(_readable_salary_text(str(card_data.get("salary") or "")))
                    effective_detail_salary = "" if (platform in {"liepin", "zhilian"} and card_salary_present) else detail.salary
                    effective_detail_company = "" if str(card_data.get("company") or "").strip() else detail.company.strip()

                    if platform == "zhilian":
                        merged_title = str(card_data.get("title") or "").strip() or detail.title.strip()
                        merged_company = str(card_data.get("company") or "").strip() or detail.company.strip()
                        merged_city = str(card_data.get("city") or "").strip() or detail.city.strip()
                        merged_salary = _readable_salary_text(str(card_data.get("salary") or "")) or _readable_salary_text(detail.salary)
                        card_emp = str(card_data.get("employment_type") or "unknown").strip() or "unknown"
                        detail_emp = detail.employment_type.strip() if detail.employment_type else ""
                        if detail_emp and detail_emp != "unknown":
                            merged_emp = detail_emp
                        elif card_emp != "unknown":
                            merged_emp = card_emp
                        else:
                            merged_emp = infer_zhilian_employment_type(merged_title)
                        merged_card = {
                            **card_data,
                            "title": merged_title,
                            "company": merged_company,
                            "city": merged_city,
                            "salary": merged_salary,
                            "employment_type": merged_emp,
                        }
                        blacklisted = self.repository.blacklist_provider() if self.repository.blacklist_provider else None
                        accepted, post_reason = prefilter(
                            merged_card,
                            effective_search,
                            salary_filter=salary_filter,
                            skip_headhunter=skip_headhunter,
                            skip_daily_or_hourly=skip_daily_or_hourly,
                            filter_irrelevant_titles=filter_irrelevant_titles,
                            blacklisted_companies=blacklisted,
                        )
                        if not accepted:
                            self.repository.skip_detail_attempt(attempt_id, post_reason)
                            consecutive_detail_timeouts = 0
                            consecutive_detail_runtime_errors = 0
                            consecutive_liepin_login_walls = 0
                            continue
                        # Also check detail.salary explicitly when card had non-monthly/negotiable text while detail revealed concrete salary.
                        if detail.salary.strip() and detail.salary.strip() != merged_salary:
                            extra_salary_reject = _detail_salary_reject_reason(
                                detail.salary,
                                local_salary_filter=salary_filter,
                                skip_daily_or_hourly=skip_daily_or_hourly,
                            )
                            if extra_salary_reject:
                                self.repository.skip_detail_attempt(attempt_id, extra_salary_reject)
                                consecutive_detail_timeouts = 0
                                consecutive_detail_runtime_errors = 0
                                consecutive_liepin_login_walls = 0
                                continue
                    else:
                        detail_reject_reason = _detail_salary_reject_reason(
                            effective_detail_salary,
                            local_salary_filter=salary_filter,
                            skip_daily_or_hourly=skip_daily_or_hourly,
                        )
                        if detail_reject_reason:
                            self.repository.skip_detail_attempt(attempt_id, detail_reject_reason)
                            consecutive_detail_timeouts = 0
                            consecutive_detail_runtime_errors = 0
                            consecutive_liepin_login_walls = 0
                            continue
                    if platform == "boss" and skip_inactive_hr and is_inactive_hr_status(detail.hr_active):
                        self.repository.skip_detail_attempt(attempt_id, "inactive_hr_rejected")
                        consecutive_detail_timeouts = 0
                        consecutive_detail_runtime_errors = 0
                        continue
                    raw_text = detail.raw_text
                    raw_company = str(card_data.get("company") or "").strip() or detail.company.strip()
                    benefits_extra = detail.benefits_text.strip()
                    if benefits_extra and benefits_extra not in raw_text:
                        raw_text = raw_text.rstrip() + "\n\n福利待遇\n" + benefits_extra
                    self.repository.store_attempt_raw(attempt_id, raw_text, detail.acquired_at)
                    raw_stored = True
                    if not self.repository.is_running(task_id):
                        self.repository.clear_attempt_raw(attempt_id)
                        return False
                    self.preparation.promote(
                        attempt_id,
                        detail_salary=effective_detail_salary,
                        detail_company=effective_detail_company,
                        detail_city=detail.city.strip(),
                        detail_url=detail.detail_url.strip(),
                    )
                    raw_stored = False
                    if platform == "boss" and (detail.hr_name.strip() or detail.hr_title.strip() or detail.hr_active.strip()):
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
                    consecutive_liepin_login_walls = 0
                except SafetySignal:
                    if raw_stored:
                        self.repository.clear_attempt_raw(attempt_id)
                    raise
                except CollectionStopped:
                    if raw_stored:
                        self.repository.clear_attempt_raw(attempt_id)
                    return False
                except DetailPageTimeoutError as exc:
                    if raw_stored:
                        self.repository.clear_attempt_raw(attempt_id)
                    consecutive_detail_runtime_errors = 0
                    self.repository.fail_attempt(attempt_id, exc.reason)
                    if exc.reason != "zhilian_split_context_missing":
                        consecutive_detail_timeouts += 1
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
                    if platform == "liepin" and exc.reason == "liepin_login_wall":
                        consecutive_liepin_login_walls += 1
                        self.repository.fail_attempt(attempt_id, "job_unavailable:liepin_login_wall")
                        if consecutive_liepin_login_walls >= MAX_CONSECUTIVE_LIEPIN_LOGIN_WALLS:
                            raise LiepinLoginWallPaused("liepin_login_wall_consecutive") from None
                    else:
                        closed_skipped += 1
                        self.repository.fail_attempt(attempt_id, f"job_unavailable:{exc.reason}")
                        self.repository.mark_job_closed_if_exists(str(encounter["stable_job_id"]), platform=platform)
                except ConnectorTerminalError as exc:
                    self.repository.fail_attempt(attempt_id, str(exc))
                    raise
                except Exception as exc:
                    if raw_stored:
                        should_clear_raw = (
                            not isinstance(exc, RedactionFailure)
                            or str(exc) == "PRIVACY_REMAINS"
                            or _contains_sensitive_text(raw_text, company=raw_company)
                        )
                        if should_clear_raw:
                            self.repository.clear_attempt_raw(attempt_id)
                    if isinstance(exc, PreparationFailure) and str(exc) == "JOB_CLOSED":
                        consecutive_detail_timeouts = 0
                        consecutive_detail_runtime_errors = 0
                        closed_skipped += 1
                        self.repository.fail_attempt(attempt_id, "job_unavailable:job_closed")
                        self.repository.mark_job_closed_if_exists(str(encounter["stable_job_id"]), platform=platform)
                        continue
                    if platform in {"liepin", "51job", "zhilian"} and isinstance(exc, PreparationFailure) and str(exc) == "CLEANED_JD_INSUFFICIENT":
                        consecutive_detail_timeouts = 0
                        consecutive_detail_runtime_errors = 0
                        self.repository.fail_attempt(attempt_id, "job_unavailable:cleaned_jd_insufficient")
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
