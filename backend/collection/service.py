from __future__ import annotations

from pathlib import Path
import threading

from backend.collection.adapters import CollectorRegistry, default_registry
from backend.collection.repository import CollectionRepository
from backend.collection.runner import CollectionRunner
from backend.collection.schemas import CreateTaskRequest
from backend.db import connect
from backend.preparation.service import PreparationService
from backend.profiles.schemas import JobPreferences
from backend.observability import RuntimeObservability


def current_salary_filter(db_path: Path) -> dict[str, int | None]:
    """Read the user's latest saved expected monthly salary bounds for collection card filtering."""
    with connect(db_path) as connection:
        row = connection.execute("SELECT payload_json FROM job_preference_versions ORDER BY seq DESC LIMIT 1").fetchone()
    if row is None:
        return {"min_k": None, "max_k": None}
    pref = JobPreferences.model_validate_json(row["payload_json"])
    return {"min_k": pref.salary_min_k, "max_k": pref.salary_max_k}


class CollectionExecutionActive(ValueError):
    pass


class CollectionRiskCooldownActive(RuntimeError):
    pass


class CollectionService:
    def __init__(
        self,
        repository: CollectionRepository,
        preparation: PreparationService,
        connector_factory=None,
        shared_execution_lock=None,
        *,
        observability: RuntimeObservability | None = None,
        risk_cooldown_store=None,
        platform_connector_factories: dict | None = None,
        registry: CollectorRegistry | None = None,
    ):
        self.repository = repository
        self.preparation = preparation
        self.observability = observability
        self.risk_cooldown_store = risk_cooldown_store
        self.registry = registry or default_registry()
        self.runner = CollectionRunner(
            repository,
            preparation,
            connector_factory,
            observability=observability,
            risk_cooldown_store=risk_cooldown_store,
            registry=self.registry,
            platform_connector_factories=platform_connector_factories,
        )
        self._execution_lock = threading.Lock()
        self._shared_execution_lock = shared_execution_lock or threading.Lock()
        self.send_repository = None

    def _ensure_not_in_cooldown(self, platform: str = "boss") -> None:
        if self.risk_cooldown_store is None:
            return
        state = self.risk_cooldown_store.status(platform=platform)
        if state.get("active"):
            raise CollectionRiskCooldownActive(self.risk_cooldown_store.format_block_message(state, platform=platform))

    def create(self, request: CreateTaskRequest) -> dict:
        platform = request.platform
        adapter = self.registry.get(platform)
        self._ensure_not_in_cooldown(platform)
        if not self._shared_execution_lock.acquire(blocking=False):
            raise CollectionExecutionActive("EXECUTION_ACTIVE")
        try:
            if platform == "boss" and self.send_repository is not None:
                with connect(self.repository.path) as cx:
                    if self.send_repository.active_send(cx):
                        raise CollectionExecutionActive("SEND_ACTIVE")
            search = request.search.model_dump(mode="json")
            search[adapter.snapshot_city_code_key] = adapter.resolve_city_code(request.search.cities[0])
            salary_filter = current_salary_filter(self.repository.path)
            task_id = self.repository.create_task(
                request.fixture_id,
                search,
                request.settings.model_dump(mode="json"),
                platform=platform,
                local_salary_filter=salary_filter,
            )
            if platform == "boss":
                self.runner.cleanup_preserved_tab()
            return self.repository.task(task_id)
        finally:
            self._shared_execution_lock.release()

    def run(self, task_id: str, *, continued: bool = False) -> dict:
        task = self.repository.task(task_id)
        platform = str(task.get("platform") or "boss")
        self._ensure_not_in_cooldown(platform)
        if not self._shared_execution_lock.acquire(blocking=False):
            raise CollectionExecutionActive("COLLECTION_EXECUTION_ACTIVE")
        if not self._execution_lock.acquire(blocking=False):
            self._shared_execution_lock.release()
            raise CollectionExecutionActive("COLLECTION_EXECUTION_ACTIVE")
        try:
            if platform == "boss" and self.send_repository is not None:
                from backend.db import connect
                with connect(self.repository.path) as cx:
                    if self.send_repository.active_send(cx):
                        raise CollectionExecutionActive("SEND_ACTIVE")
            return self.runner.run(task_id, continued=continued)
        finally:
            self._execution_lock.release()
            self._shared_execution_lock.release()

    def pause(self, task_id: str) -> dict:
        task = self.repository.task(task_id)
        if task["status"] not in {"pending", "running"}:
            raise ValueError("TASK_NOT_PAUSABLE")
        self.repository.set_status(task_id, "paused", "user_paused")
        return self.repository.task(task_id)

    def results(self, task_id: str) -> list[dict]:
        self.repository.task(task_id)
        return self.repository.results(task_id)

    def result_summaries(self, task_id: str) -> list[dict]:
        """Return compact collection result summaries after verifying the task exists."""
        self.repository.task(task_id)
        return self.repository.result_summaries(task_id)

    def job_detail(self, job_id: int) -> dict:
        """Fetch one job's redacted JD detail on demand."""
        return self.repository.job_detail(job_id)

    def rebuild_preparation(self, job_id: int) -> dict:
        self.preparation.rebuild_current(job_id)
        return {"job_id": job_id, "status": "rebuilt"}

    def shutdown(self) -> None:
        """Close any preserved collection list tab on server shutdown."""
        self.runner.cleanup_preserved_tab()
