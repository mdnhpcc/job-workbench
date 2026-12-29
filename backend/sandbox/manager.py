"""Runtime manager for the isolated «林清远» experience sandbox."""

from __future__ import annotations

import gc
import shutil
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI

from backend.collection.connectors.fixture import FixtureConnector
from backend.collection.connectors.liepin import LiepinFixtureConnector
from backend.collection.repository import SHANGHAI, CollectionRepository
from backend.collection.service import CollectionService
from backend.db import connect
from backend.local_security import ApiProblem
from backend.materials.generator import FixtureMaterialAdapter
from backend.materials.renderer import ResumeRenderer
from backend.materials.repository import MaterialRepository
from backend.materials.service import MaterialService
from backend.monitoring.boss_chat_scanner import DisabledChatScanner
from backend.monitoring.service import ChatMonitorService
from backend.monitoring.store import ChatMonitorPolicyStore, ChatMonitorStateStore
from backend.observability import RuntimeObservability
from backend.preparation.service import PreparationService
from backend.profiles.imports import ImportManager
from backend.profiles.model_import import FixtureImportAdapter
from backend.profiles.repository import ProfileRepository
from backend.profiles.service import ProfileService
from backend.reviews.repository import ReviewRepository
from backend.reviews.reviewer import FixtureReviewer
from backend.reviews.service import ReviewService
from backend.runtime_config import RuntimeConfig
from backend.runtime_paths import guarded_child
from backend.sandbox.seed import SANDBOX_PERSONA_NAME, seed_linqingyuan_sandbox
from backend.sending.connector import DisabledChatConnector
from backend.sending.repository import SendRepository
from backend.sending.service import SendService
from backend.settings.connectivity import (
    DEFAULT_CHROME_CDP_URL,
    SendingPolicyStore,
    build_chrome_launch_command,
    current_os_family,
    shell_label_for_os,
)
from backend.settings.model_config import ModelProviderConfigStore
from backend.settings.risk_cooldown import RiskCooldownStore
from backend.settings.workspace_prefs import (
    CompanyBlacklistStore,
    JobNotesStore,
    ResumeDefaultsStore,
    WorkspaceModeStore,
)
from backend.usage_ledger import ModelUsageRepository


SANDBOX_READONLY_SETTING_MESSAGE = (
    "当前处于「林清远」体验沙盒，请退出沙盒后再修改真实密钥与连接配置。"
)
SANDBOX_ACTIVE_TASK_CONFLICT_MESSAGE = (
    "真实工作区存在进行中的采集、精筛、材料生成或发送任务，请等待完成后再进入体验沙盒。"
)
SANDBOX_EXTERNAL_ACTION_BLOCKED_COLLECTION = (
    "当前处于「林清远」体验沙盒，不会连接真实招聘平台与浏览器；您可体验「粘贴岗位 JD」、精筛、定制简历、模拟面试与复盘诊断。"
)
SANDBOX_EXTERNAL_ACTION_BLOCKED_SENDING = (
    "当前处于「林清远」体验沙盒，已禁止向真实招聘平台发送消息；您可以预览或编辑招呼语，退出沙盒后再使用真实发送。"
)
SANDBOX_EXTERNAL_ACTION_BLOCKED_MONITORING = (
    "当前处于「林清远」体验沙盒，不会扫描真实浏览器聊天记录。"
)
SANDBOX_EXTERNAL_ACTION_BLOCKED_CITIES = (
    "当前处于「林清远」体验沙盒，不会访问外部招聘平台刷新城市目录。"
)

_ACTIVE_TASK_TABLES = (
    "collection_tasks",
    "review_batches",
    "material_requests",
    "send_tasks",
)

_SANDBOX_CAPABILITIES = {
    "external_collection": False,
    "external_sending": False,
    "chat_scan": False,
    "real_api_key_mutation": False,
    "local_ai_fixture": True,
    "manual_paste_jd": True,
    "resume_reflow_export": True,
    "interview_prep_and_records": True,
}


def _safe_rmtree(target: Path, *, retries: int = 5, delay_seconds: float = 0.1) -> None:
    if not target.exists():
        return
    last_err: BaseException | None = None
    for attempt in range(max(1, retries)):
        gc.collect()
        try:
            shutil.rmtree(target)
            return
        except FileNotFoundError:
            return
        except OSError as exc:
            last_err = exc
            if attempt < retries - 1:
                time.sleep(delay_seconds)
    if target.exists() and last_err is not None:
        raise last_err


def _safe_rmtree_best_effort(target: Path, *, retries: int = 3, delay_seconds: float = 0.1) -> None:
    try:
        _safe_rmtree(target, retries=retries, delay_seconds=delay_seconds)
    except OSError:
        pass


class SandboxKeyStore:
    """Read-only API Key stub used while the sandbox is active; never touches real secrets."""

    def status(self) -> dict[str, Any]:
        return {
            "configured": False,
            "source": "sandbox",
            "storage": "sandbox_readonly",
            "masked": None,
        }

    def read_for_model(self) -> None:
        return None

    def save(self, _api_key: str) -> dict[str, Any]:
        raise ApiProblem("SANDBOX_READONLY_SETTING", SANDBOX_READONLY_SETTING_MESSAGE, 409)

    def delete(self) -> dict[str, Any]:
        raise ApiProblem("SANDBOX_READONLY_SETTING", SANDBOX_READONLY_SETTING_MESSAGE, 409)


class SandboxChromeCdpStore:
    """Read-only Chrome CDP stub used while the sandbox is active."""

    def __init__(self, project_root: Path):
        self.project_root = project_root

    def read(self) -> dict[str, Any]:
        os_family = current_os_family()
        return {
            "cdp_url": DEFAULT_CHROME_CDP_URL,
            "source": "default",
            "sandbox_readonly": True,
            "saved_cdp_url": "",
            "env_cdp_url": "",
            "default_cdp_url": DEFAULT_CHROME_CDP_URL,
            "port": 9223,
            "launch_command": build_chrome_launch_command(9223, self.project_root),
            "os_family": os_family,
            "shell_label": shell_label_for_os(os_family),
        }

    def effective_url(self) -> str:
        return DEFAULT_CHROME_CDP_URL

    def save(self, _raw_url: str) -> dict[str, Any]:
        raise ApiProblem("SANDBOX_READONLY_SETTING", SANDBOX_READONLY_SETTING_MESSAGE, 409)


@dataclass
class RealWorkspaceBundle:
    """Snapshot of all app.state objects belonging to a workspace (real or sandbox)."""

    observability: Any
    usage_repository: Any
    profile_service: Any
    key_store: Any
    chrome_cdp_store: Any
    effective_boss_cdp_url: Any
    sending_policy_store: Any
    risk_cooldown_store: Any
    company_blacklist_store: Any
    job_notes_store: Any
    workspace_mode_store: Any
    resume_defaults_store: Any
    model_provider_store: Any
    adapter_mode: str
    collection_service: Any
    review_service: Any
    material_service: Any
    send_service: Any
    chat_monitor_service: Any
    database_path: Path
    runtime_root: Path

    @classmethod
    def from_app_state(cls, app: FastAPI, config: RuntimeConfig) -> "RealWorkspaceBundle":
        state = app.state
        return cls(
            observability=state.observability,
            usage_repository=state.usage_repository,
            profile_service=state.profile_service,
            key_store=state.key_store,
            chrome_cdp_store=state.chrome_cdp_store,
            effective_boss_cdp_url=state.effective_boss_cdp_url,
            sending_policy_store=state.sending_policy_store,
            risk_cooldown_store=state.risk_cooldown_store,
            company_blacklist_store=state.company_blacklist_store,
            job_notes_store=state.job_notes_store,
            workspace_mode_store=state.workspace_mode_store,
            resume_defaults_store=state.resume_defaults_store,
            model_provider_store=state.model_provider_store,
            adapter_mode=str(state.adapter_mode),
            collection_service=state.collection_service,
            review_service=state.review_service,
            material_service=state.material_service,
            send_service=state.send_service,
            chat_monitor_service=state.chat_monitor_service,
            database_path=config.database_path,
            runtime_root=config.runtime_root,
        )

    def apply_to(self, app: FastAPI, *, sandbox_active: bool) -> None:
        state = app.state
        state.observability = self.observability
        state.usage_repository = self.usage_repository
        state.profile_service = self.profile_service
        state.key_store = self.key_store
        state.chrome_cdp_store = self.chrome_cdp_store
        state.effective_boss_cdp_url = self.effective_boss_cdp_url
        state.sending_policy_store = self.sending_policy_store
        state.risk_cooldown_store = self.risk_cooldown_store
        state.company_blacklist_store = self.company_blacklist_store
        state.job_notes_store = self.job_notes_store
        state.workspace_mode_store = self.workspace_mode_store
        state.resume_defaults_store = self.resume_defaults_store
        state.model_provider_store = self.model_provider_store
        state.adapter_mode = self.adapter_mode
        state.collection_service = self.collection_service
        state.review_service = self.review_service
        state.material_service = self.material_service
        state.send_service = self.send_service
        state.chat_monitor_service = self.chat_monitor_service
        state.active_database_path = self.database_path
        state.active_runtime_root = self.runtime_root
        state.sandbox_active = bool(sandbox_active)
        state.sandbox_resetting = False


def _apply_resetting_state(app: FastAPI, sandbox_root: Path, project_root: Path) -> None:
    """Mount a strictly isolated stub state during reset so real_bundle is never exposed."""
    state = app.state
    sandbox_db_path = sandbox_root / "db" / "workbench.sqlite3"
    key_store = SandboxKeyStore()
    chrome_cdp_store = SandboxChromeCdpStore(project_root)

    state.sandbox_resetting = True
    state.sandbox_active = True
    state.active_database_path = sandbox_db_path
    state.active_runtime_root = sandbox_root
    state.adapter_mode = "fixture"
    state.key_store = key_store
    state.chrome_cdp_store = chrome_cdp_store
    state.effective_boss_cdp_url = chrome_cdp_store.effective_url

    state.observability = None
    state.usage_repository = None
    state.profile_service = None
    state.sending_policy_store = None
    state.risk_cooldown_store = None
    state.company_blacklist_store = None
    state.job_notes_store = None
    state.workspace_mode_store = None
    state.resume_defaults_store = None
    state.model_provider_store = None
    state.collection_service = None
    state.review_service = None
    state.material_service = None
    state.send_service = None
    state.chat_monitor_service = None


def _shutdown_bundle_services(bundle: RealWorkspaceBundle | None) -> None:
    if bundle is None:
        return
    for svc in (
        bundle.chat_monitor_service,
        bundle.collection_service,
        bundle.review_service,
        bundle.material_service,
    ):
        if svc is not None and hasattr(svc, "shutdown"):
            try:
                svc.shutdown()
            except Exception:
                pass


def _has_active_tasks(db_path: Path) -> bool:
    if not db_path.is_file():
        return False
    with closing(connect(db_path)) as cx:
        for table in _ACTIVE_TASK_TABLES:
            row = cx.execute(
                f"SELECT 1 FROM {table} WHERE status IN ('pending','running') LIMIT 1"
            ).fetchone()
            if row is not None:
                return True
    return False


def _build_sandbox_bundle(sandbox_root: Path, config: RuntimeConfig) -> RealWorkspaceBundle:
    sandbox_db_path = sandbox_root / "db" / "workbench.sqlite3"
    sandbox_imports_root = sandbox_root / "imports"
    sandbox_materials_root = sandbox_root / "materials"

    observability = RuntimeObservability(sandbox_root)
    usage_repository = ModelUsageRepository(sandbox_db_path)
    observability.register_listener(usage_repository.handle_observability_event)

    profile_repo = ProfileRepository(sandbox_db_path)
    imports = ImportManager(sandbox_imports_root, config.pdftotext_path, observability=observability)
    imports.model_adapter = FixtureImportAdapter()
    profile_service = ProfileService(profile_repo, imports)

    key_store = SandboxKeyStore()
    chrome_cdp_store = SandboxChromeCdpStore(config.project_root)
    sending_policy_store = SendingPolicyStore(sandbox_root)
    risk_cooldown_store = RiskCooldownStore(sandbox_root)
    company_blacklist_store = CompanyBlacklistStore(sandbox_root)
    job_notes_store = JobNotesStore(sandbox_root)
    workspace_mode_store = WorkspaceModeStore(sandbox_root)
    resume_defaults_store = ResumeDefaultsStore(sandbox_root)
    model_provider_store = ModelProviderConfigStore(sandbox_root)

    execution_lock = threading.Lock()
    artifact_cleanup_lock = threading.Lock()

    collection_repository = CollectionRepository(
        sandbox_db_path,
        blacklist_provider=company_blacklist_store.keywords,
    )
    collection_service = CollectionService(
        collection_repository,
        PreparationService(sandbox_db_path),
        connector_factory=lambda fixture_id: FixtureConnector(
            fixture_id,
            executable_path=config.chromium_path,
            fixture_root=config.collection_fixture_root,
        ),
        platform_connector_factories={
            "liepin": lambda fixture_id: LiepinFixtureConnector(fixture_id),
        },
        shared_execution_lock=execution_lock,
        observability=observability,
        risk_cooldown_store=risk_cooldown_store,
    )

    review_repository = ReviewRepository(
        sandbox_db_path,
        blacklist_provider=company_blacklist_store.keywords,
        notes_provider=job_notes_store.list_all,
    )
    review_service = ReviewService(
        review_repository,
        FixtureReviewer(),
        observability=observability,
    )

    material_repository = MaterialRepository(
        sandbox_db_path,
        default_layout_provider=resume_defaults_store.to_material_layout,
    )
    renderer = ResumeRenderer(
        materials_root=sandbox_materials_root,
        template_path=config.project_root / "templates/resume_v1.html",
        browser=config.chromium_path,
        pdfinfo=config.pdfinfo_path,
        pdftoppm=config.pdftoppm_path,
        regular_font=config.regular_font_path,
        bold_font=config.bold_font_path,
    )
    material_service = MaterialService(
        material_repository,
        renderer,
        adapter=FixtureMaterialAdapter(),
        execution_lock=execution_lock,
        artifact_cleanup_lock=artifact_cleanup_lock,
        mode="fixture",
        observability=observability,
    )

    send_repository = SendRepository(sandbox_db_path)
    send_service = SendService(
        send_repository,
        renderer,
        DisabledChatConnector(),
        execution_lock,
        artifact_cleanup_lock=artifact_cleanup_lock,
        risk_cooldown_store=risk_cooldown_store,
        observability=observability,
        policy_store=sending_policy_store,
        adapter_mode="fixture",
    )

    collection_service.send_repository = send_repository
    review_service.material_service = material_service

    chat_monitor_policy_store = ChatMonitorPolicyStore(sandbox_root)
    chat_monitor_state_store = ChatMonitorStateStore(sandbox_root)
    chat_monitor_service = ChatMonitorService(
        sandbox_db_path,
        chat_monitor_policy_store,
        chat_monitor_state_store,
        DisabledChatScanner(),
        send_repository,
        execution_lock,
        sending_policy_store=sending_policy_store,
        risk_cooldown_store=risk_cooldown_store,
        adapter_mode="fixture",
        observability=observability,
        connector_enabled_provider=lambda: False,
    )
    # Intentionally do NOT call chat_monitor_service.start_background() inside sandbox.

    return RealWorkspaceBundle(
        observability=observability,
        usage_repository=usage_repository,
        profile_service=profile_service,
        key_store=key_store,
        chrome_cdp_store=chrome_cdp_store,
        effective_boss_cdp_url=chrome_cdp_store.effective_url,
        sending_policy_store=sending_policy_store,
        risk_cooldown_store=risk_cooldown_store,
        company_blacklist_store=company_blacklist_store,
        job_notes_store=job_notes_store,
        workspace_mode_store=workspace_mode_store,
        resume_defaults_store=resume_defaults_store,
        model_provider_store=model_provider_store,
        adapter_mode="fixture",
        collection_service=collection_service,
        review_service=review_service,
        material_service=material_service,
        send_service=send_service,
        chat_monitor_service=chat_monitor_service,
        database_path=sandbox_db_path,
        runtime_root=sandbox_root,
    )


class SandboxManager:
    """Thread-safe lifecycle controller for switching between real workspace and isolated sandbox."""

    def __init__(self, app: FastAPI, config: RuntimeConfig, real_bundle: RealWorkspaceBundle):
        self.app = app
        self.config = config
        self.real_bundle = real_bundle
        self.sandbox_root = guarded_child(config.runtime_root, "sandbox")
        self._lock = threading.RLock()
        self._active = False
        self._entered_at: str | None = None
        self._sandbox_bundle: RealWorkspaceBundle | None = None
        self.last_seed_stats: dict[str, Any] | None = None

        # Best-effort cleanup of any leftover directory from a previous abnormal termination.
        if self.sandbox_root.exists():
            _safe_rmtree_best_effort(self.sandbox_root)

    def status(self) -> dict[str, Any]:
        # Lock-free read of scalar lifecycle fields so /api/sandbox/status never blocks during seed/reset.
        active = self._active
        entered_at = self._entered_at if active else None
        return {
            "active": active,
            "persona_name": SANDBOX_PERSONA_NAME,
            "entered_at": entered_at,
            "sandbox_dir_exists": self.sandbox_root.exists(),
            "capabilities": dict(_SANDBOX_CAPABILITIES),
        }

    def enter(self) -> dict[str, Any]:
        with self._lock:
            if self._active:
                return self.status()

            if _has_active_tasks(self.config.database_path):
                raise ApiProblem(
                    "SANDBOX_ACTIVE_TASK_CONFLICT",
                    SANDBOX_ACTIVE_TASK_CONFLICT_MESSAGE,
                    409,
                )

            # Stop real background monitor before switching workspace.
            if self.real_bundle.chat_monitor_service is not None:
                self.real_bundle.chat_monitor_service.shutdown()

            sandbox_bundle: RealWorkspaceBundle | None = None
            try:
                _safe_rmtree(self.sandbox_root)
                self.last_seed_stats = seed_linqingyuan_sandbox(self.sandbox_root, self.config)
                sandbox_bundle = _build_sandbox_bundle(self.sandbox_root, self.config)
                sandbox_bundle.apply_to(self.app, sandbox_active=True)
                self._sandbox_bundle = sandbox_bundle
                self._active = True
                self._entered_at = datetime.now(SHANGHAI).isoformat()
            except Exception:
                _shutdown_bundle_services(sandbox_bundle)
                self._sandbox_bundle = None
                self._active = False
                self._entered_at = None
                self.real_bundle.apply_to(self.app, sandbox_active=False)
                if self.real_bundle.chat_monitor_service is not None:
                    try:
                        self.real_bundle.chat_monitor_service.start_background()
                    except Exception:
                        pass
                _safe_rmtree_best_effort(self.sandbox_root, retries=5, delay_seconds=0.1)
                raise

            return self.status()

    def reset(self) -> dict[str, Any]:
        with self._lock:
            if not self._active:
                raise ApiProblem("SANDBOX_NOT_ACTIVE", "当前未处于体验沙盒。", 409)

            old_bundle = self._sandbox_bundle
            self._sandbox_bundle = None
            # Mount an isolated resetting stub (never real_bundle) before cleaning files on Windows.
            _apply_resetting_state(self.app, self.sandbox_root, self.config.project_root)
            _shutdown_bundle_services(old_bundle)

            new_bundle: RealWorkspaceBundle | None = None
            try:
                _safe_rmtree(self.sandbox_root, retries=5, delay_seconds=0.1)
                self.last_seed_stats = seed_linqingyuan_sandbox(self.sandbox_root, self.config)
                new_bundle = _build_sandbox_bundle(self.sandbox_root, self.config)
                new_bundle.apply_to(self.app, sandbox_active=True)
                self._sandbox_bundle = new_bundle
                self._active = True
                self._entered_at = datetime.now(SHANGHAI).isoformat()
            except Exception:
                _shutdown_bundle_services(new_bundle)
                self._sandbox_bundle = None
                self._active = False
                self._entered_at = None
                self.real_bundle.apply_to(self.app, sandbox_active=False)
                if self.real_bundle.chat_monitor_service is not None:
                    try:
                        self.real_bundle.chat_monitor_service.start_background()
                    except Exception:
                        pass
                _safe_rmtree_best_effort(self.sandbox_root, retries=5, delay_seconds=0.1)
                raise

            return self.status()

    def exit(self, *, restart_real_monitor: bool = True) -> dict[str, Any]:
        with self._lock:
            old_bundle = self._sandbox_bundle
            was_active = self._active
            self._sandbox_bundle = None
            self._active = False
            self._entered_at = None

            self.real_bundle.apply_to(self.app, sandbox_active=False)
            if was_active and restart_real_monitor and self.real_bundle.chat_monitor_service is not None:
                try:
                    self.real_bundle.chat_monitor_service.start_background()
                except Exception:
                    pass

            _shutdown_bundle_services(old_bundle)
            _safe_rmtree(self.sandbox_root, retries=5, delay_seconds=0.1)
            return self.status()

    def shutdown(self) -> None:
        with self._lock:
            old_bundle = self._sandbox_bundle
            self._sandbox_bundle = None
            self._active = False
            self._entered_at = None
            self.real_bundle.apply_to(self.app, sandbox_active=False)
            _shutdown_bundle_services(old_bundle)
            _safe_rmtree_best_effort(self.sandbox_root, retries=5, delay_seconds=0.1)
