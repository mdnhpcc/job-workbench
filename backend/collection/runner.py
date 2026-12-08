from __future__ import annotations

from backend.collection.cities import SNAPSHOT_CITY_CODE, city_code
from backend.collection.connectors.fixture import InMemoryFixtureConnector, SafetySignal
from backend.collection.connectors.native_cdp import ConnectorTerminalError, JobUnavailableError, NativeChromeConnector as ChromeConnector
from backend.collection.repository import CollectionRepository, QuotaExceeded
from backend.collection.search_filters import validate_snapshot
from backend.preparation.service import PreparationFailure, PreparationService
from backend.preparation.redaction import RedactionFailure
from backend.observability import RuntimeObservability


class CollectionRunner:
    def __init__(
        self,
        repository: CollectionRepository,
        preparation: PreparationService,
        connector_factory=None,
        *,
        observability: RuntimeObservability | None = None,
    ):
        self.repository = repository
        self.preparation = preparation
        self.connector_factory = connector_factory or InMemoryFixtureConnector
        self.observability = observability

    def run(self, task_id: str, *, continued: bool = False) -> dict:
        task = self.repository.claim_execution(task_id, continued=continued)
        settings, search = task["settings"], task["search"]
        connector = None
        try:
            validate_snapshot(search, stored=True)
            if SNAPSHOT_CITY_CODE not in search:
                search[SNAPSHOT_CITY_CODE] = city_code(search["cities"][0], builtin=True)
            connector = ChromeConnector(search["cdp_url"], delay_multiplier=settings["delay_multiplier"], stopped=lambda: not self.repository.is_running(task_id)) if search.get("connector_mode", "fixture") == "chrome" else self.connector_factory(task["fixture_id"])
            with connector:
                if continued and not self._process_due(task_id, connector, settings):
                    return self.repository.task(task_id)
                for city in search["cities"]:
                    for keyword in search["keywords"]:
                        combo_search = {**search, "cities": [city], "keywords": [keyword]}
                        if continued and all(any(item["status"] == "completed" for item in self.repository.batch_attempts(task_id, f"{city}:{keyword}:{number}")) for number in range(1, settings["max_batches_per_combo"] + 1)):
                            continue
                        for batch_number in range(1, settings["max_batches_per_combo"] + 1):
                            if not self.repository.is_running(task_id):
                                break
                            logical_key = f"{city}:{keyword}:{batch_number}"
                            attempts = self.repository.batch_attempts(task_id, logical_key)
                            completed = any(item["status"] == "completed" for item in attempts)
                            if completed and not continued:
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
                                self.repository.finish_batch(batch_id, "list_no_progress_end_unknown" if getattr(connector, "list_state", "") == "no_progress" else "")
                            except SafetySignal:
                                raise
                            except Exception as exc:
                                self.repository.finish_batch(batch_id, str(exc))
                                raise
                            if not getattr(connector, 'paces_requests', False) and connector.wait(0.08 * settings["delay_multiplier"], lambda: not self.repository.is_running(task_id)):
                                break
                            if not self._process_due(task_id, connector, settings):
                                break
                            state = getattr(connector, "list_state", "advanced")
                            if state == "confirmed_end":
                                self.repository.set_status_if_running(task_id, "completed", "confirmed_site_end")
                                return self.repository.task(task_id)
                            if state == "no_progress":
                                self.repository.set_status_if_running(task_id, "paused", "list_no_progress_end_unknown")
                                return self.repository.task(task_id)
            self.repository.set_status_if_running(task_id, "completed", "batch_limit_end_unknown")
        except QuotaExceeded as exc:
            self.repository.set_status_if_running(task_id, "paused", str(exc))
            if self.observability is not None:
                self.observability.log_safety_audit(
                    module="collection",
                    task_id=task_id,
                    event_kind="quota_paused",
                    reason_code=str(exc),
                )
        except SafetySignal as exc:
            self.repository.set_status_if_running(task_id, "failed", f"safety_{exc}")
            if self.observability is not None:
                self.observability.log_safety_audit(
                    module="collection",
                    task_id=task_id,
                    event_kind="safety_signal",
                    reason_code=f"safety_{exc}",
                )
        except ConnectorTerminalError as exc:
            self.repository.set_status_if_running(task_id, "failed", str(exc))
            if self.observability is not None:
                self.observability.log_safety_audit(
                    module="collection",
                    task_id=task_id,
                    event_kind="terminal_error",
                    reason_code=str(exc),
                )
        except ValueError as exc:
            self.repository.set_status_if_running(task_id, "failed", str(exc))
        except Exception as exc:
            self.repository.set_status_if_running(task_id, "failed", type(exc).__name__)
        finally:
            if connector is not None:
                self.repository.record_actions(
                    task_id, actions=list(connector.actions), requests=list(connector.requests),
                    blocked_requests=list(connector.blocked_requests),
                    request_count=getattr(connector, "request_count", None),
                    blocked_request_count=getattr(connector, "blocked_request_count", None),
                )
        return self.repository.task(task_id)

    def _process_due(self, task_id: str, connector, settings: dict) -> bool:
        closed_skipped = 0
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
                    raw_text = detail.raw_text
                    benefits_extra = detail.benefits_text.strip()
                    if benefits_extra and benefits_extra not in raw_text:
                        raw_text = raw_text.rstrip() + "\n\n福利待遇\n" + benefits_extra
                    self.repository.store_attempt_raw(attempt_id, raw_text, detail.acquired_at)
                    if not self.repository.is_running(task_id):
                        return False
                    self.preparation.promote(attempt_id, detail_salary=detail.salary)
                except SafetySignal:
                    raise
                except JobUnavailableError as exc:
                    closed_skipped += 1
                    self.repository.fail_attempt(attempt_id, f"job_unavailable:{exc.reason}")
                    self.repository.mark_job_closed_if_exists(str(encounter["stable_job_id"]))
                except ConnectorTerminalError as exc:
                    self.repository.fail_attempt(attempt_id, str(exc))
                    raise
                except Exception as exc:
                    if isinstance(exc, PreparationFailure) and str(exc) == "JOB_CLOSED":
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
