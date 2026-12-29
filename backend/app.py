from __future__ import annotations

import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path, PurePosixPath

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from backend.db import initialize_database
from backend.collection.repository import CollectionRepository
from backend.collection.connectors.fixture import FixtureConnector
from backend.collection.connectors.liepin import LiepinFixtureConnector
from backend.collection.routes import router as collection_router
from backend.collection.routes import collection_validation_response
from backend.collection.service import CollectionService
from backend.preparation.service import PreparationService
from backend.local_security import ApiProblem, LocalSecurity, LocalSecurityMiddleware, problem_response
from backend.profiles.imports import ImportManager
from backend.profiles.model_import import FixtureImportAdapter
from backend.profiles.repository import ProfileRepository
from backend.profiles.routes import router as profiles_router
from backend.profiles.routes import fact_validation_response
from backend.profiles.service import ProfileService
from backend.runtime_config import load_runtime_config
from backend.reviews.repository import ReviewRepository
from backend.reviews.reviewer import FixtureReviewer
from backend.reviews.reviewer import DeepSeekReviewer, RealReviewerDisabled
from backend.model_provider import DeepSeekJSONProvider
from backend.observability import RuntimeObservability
from backend.usage_ledger import ModelUsageRepository
from backend.materials.generator import DeepSeekMaterialAdapter, DisabledMaterialAdapter, FixtureMaterialAdapter
from backend.sending.boss_connector import BossChatConnector
from backend.sending.connector import DisabledChatConnector
from backend.reviews.routes import router as reviews_router
from backend.reviews.service import ReviewService
from backend.settings.connectivity import ChromeCdpStore, SendingPolicyStore
from backend.settings.key_store import KeyStore
from backend.settings.model_config import ModelProviderConfigStore
from backend.settings.risk_cooldown import RiskCooldownStore
from backend.settings.routes import router as settings_router
from backend.settings.workspace_prefs import (
    CompanyBlacklistStore,
    JobNotesStore,
    ResumeDefaultsStore,
    WorkspaceModeStore,
)
from backend.materials.repository import MaterialRepository
from backend.materials.renderer import ResumeRenderer
from backend.materials.routes import router as materials_router
from backend.materials.service import MaterialService
from backend.sending.connector import FixtureChatConnector
from backend.sending.repository import SendRepository
from backend.sending.routes import router as sending_router
from backend.sending.service import SendService
from backend.monitoring.boss_chat_scanner import BossChatScanner, DisabledChatScanner, FixtureChatScanner
from backend.monitoring.routes import router as monitoring_router
from backend.overview.routes import router as overview_router
from backend.sandbox.manager import RealWorkspaceBundle, SandboxManager
from backend.sandbox.routes import router as sandbox_router
from backend.monitoring.service import ChatMonitorService
from backend.monitoring.store import ChatMonitorPolicyStore, ChatMonitorStateStore


INSTANCE_ID = os.environ.get("JOB_WORKBENCH_INSTANCE_ID", "not-started-by-wrapper")

security = LocalSecurity.create()


@asynccontextmanager
async def lifespan(app: FastAPI):
    config = load_runtime_config()
    config.runtime_root.mkdir(parents=True, exist_ok=True)
    initialize_database(config.database_path)
    observability = RuntimeObservability(config.runtime_root)
    usage_repository = ModelUsageRepository(config.database_path)
    observability.register_listener(usage_repository.handle_observability_event)
    app.state.observability = observability
    app.state.usage_repository = usage_repository
    repository = ProfileRepository(config.database_path)
    imports = ImportManager(config.imports_root, config.pdftotext_path, observability=observability)
    app.state.runtime_config = config
    app.state.profile_service = ProfileService(repository, imports)
    app.state.key_store = KeyStore(config.secrets_root, config.task_root, config.project_root)
    chrome_cdp_store = ChromeCdpStore(config.runtime_root, config.boss_cdp_url, config.project_root)
    app.state.chrome_cdp_store = chrome_cdp_store
    app.state.effective_boss_cdp_url = chrome_cdp_store.effective_url
    sending_policy_store = SendingPolicyStore(config.runtime_root)
    app.state.sending_policy_store = sending_policy_store
    risk_cooldown_store = RiskCooldownStore(config.runtime_root)
    app.state.risk_cooldown_store = risk_cooldown_store
    company_blacklist_store = CompanyBlacklistStore(config.runtime_root)
    app.state.company_blacklist_store = company_blacklist_store
    job_notes_store = JobNotesStore(config.runtime_root)
    app.state.job_notes_store = job_notes_store
    workspace_mode_store = WorkspaceModeStore(config.runtime_root)
    app.state.workspace_mode_store = workspace_mode_store
    resume_defaults_store = ResumeDefaultsStore(config.runtime_root)
    app.state.resume_defaults_store = resume_defaults_store
    model_provider_store = ModelProviderConfigStore(config.runtime_root)
    app.state.model_provider_store = model_provider_store
    app.state.adapter_mode = config.adapter_mode
    provider = (
        DeepSeekJSONProvider(
            app.state.key_store.read_for_model,
            observability=observability,
            config_reader=model_provider_store.read,
        )
        if config.adapter_mode == "production"
        else None
    )
    imports.model_adapter = provider if provider else (FixtureImportAdapter() if config.adapter_mode == "fixture" else None)
    collection_repository = CollectionRepository(config.database_path, blacklist_provider=company_blacklist_store.keywords)
    collection_repository.interrupt_orphaned_tasks()
    execution_lock = threading.Lock()
    artifact_cleanup_lock = threading.Lock()
    app.state.collection_service = CollectionService(
        collection_repository,
        PreparationService(config.database_path),
        connector_factory=lambda fixture_id: FixtureConnector(
            fixture_id, executable_path=config.chromium_path, fixture_root=config.collection_fixture_root,
        ),
        platform_connector_factories={
            "liepin": lambda fixture_id: LiepinFixtureConnector(fixture_id),
        },
        shared_execution_lock=execution_lock,
        observability=observability,
        risk_cooldown_store=risk_cooldown_store,
    )
    review_repository = ReviewRepository(
        config.database_path,
        blacklist_provider=company_blacklist_store.keywords,
        notes_provider=job_notes_store.list_all,
    )
    review_repository.interrupt_orphaned_batches()
    reviewer = DeepSeekReviewer(provider) if provider else (FixtureReviewer() if config.adapter_mode == "fixture" else RealReviewerDisabled())
    app.state.review_service = ReviewService(review_repository, reviewer, observability=observability)
    material_repository = MaterialRepository(
        config.database_path,
        default_layout_provider=resume_defaults_store.to_material_layout,
    )
    material_repository.interrupt_orphaned()
    observability.cleanup_stale_diagnostics(config.materials_root)
    material_adapter = DeepSeekMaterialAdapter(provider) if provider else (FixtureMaterialAdapter() if config.adapter_mode == "fixture" else DisabledMaterialAdapter())
    app.state.material_service = MaterialService(
        material_repository,
        ResumeRenderer(
            materials_root=config.materials_root,
            template_path=config.project_root / "templates/resume_v1.html",
            browser=config.chromium_path,
            pdfinfo=config.pdfinfo_path,
            pdftoppm=config.pdftoppm_path,
            regular_font=config.regular_font_path,
            bold_font=config.bold_font_path,
        ),
        adapter=material_adapter,
        execution_lock=execution_lock,
        artifact_cleanup_lock=artifact_cleanup_lock,
        mode=config.adapter_mode,
        observability=observability,
    )
    send_repository = SendRepository(config.database_path)
    send_repository.interrupt_orphaned()
    send_connector = BossChatConnector(chrome_cdp_store.effective_url, policy_provider=sending_policy_store.read) if config.adapter_mode == "production" else (FixtureChatConnector(config.chromium_path, config.sending_fixture_path) if config.adapter_mode == "fixture" else DisabledChatConnector())
    app.state.send_service = SendService(
        send_repository,
        app.state.material_service.renderer,
        send_connector,
        execution_lock,
        artifact_cleanup_lock=artifact_cleanup_lock,
        risk_cooldown_store=risk_cooldown_store,
        observability=observability,
        policy_store=sending_policy_store,
        adapter_mode=config.adapter_mode,
    )
    app.state.collection_service.send_repository = send_repository
    app.state.review_service.material_service = app.state.material_service
    chat_monitor_policy_store = ChatMonitorPolicyStore(config.runtime_root)
    chat_monitor_state_store = ChatMonitorStateStore(config.runtime_root)
    chat_scanner = (
        BossChatScanner(chrome_cdp_store.effective_url)
        if config.adapter_mode == "production"
        else (FixtureChatScanner(config.database_path) if config.adapter_mode == "fixture" else DisabledChatScanner())
    )
    def _boss_connector_enabled() -> bool:
        try:
            cdp_configured = chrome_cdp_store.read().get("source") in {"saved", "env"}
        except Exception:
            cdp_configured = False
        return bool(
            workspace_mode_store.read(
                db_path=config.database_path,
                chrome_cdp_configured=cdp_configured,
            ).get("boss_connector_enabled", False)
        )

    chat_monitor_service = ChatMonitorService(
        config.database_path,
        chat_monitor_policy_store,
        chat_monitor_state_store,
        chat_scanner,
        send_repository,
        execution_lock,
        sending_policy_store=sending_policy_store,
        risk_cooldown_store=risk_cooldown_store,
        adapter_mode=config.adapter_mode,
        observability=observability,
        connector_enabled_provider=_boss_connector_enabled,
    )
    app.state.chat_monitor_service = chat_monitor_service
    app.state.active_database_path = config.database_path
    app.state.active_runtime_root = config.runtime_root
    app.state.sandbox_active = False
    app.state.sandbox_resetting = False
    real_bundle = RealWorkspaceBundle.from_app_state(app, config)
    sandbox_manager = SandboxManager(app, config, real_bundle)
    app.state.sandbox_manager = sandbox_manager
    chat_monitor_service.start_background()
    try:
        yield
    finally:
        sandbox_manager.shutdown()
        app.state.chat_monitor_service.shutdown()
        app.state.collection_service.shutdown()
        app.state.review_service.shutdown()
        app.state.material_service.shutdown()


class UnexpectedErrorMiddleware:
    """Catch unhandled HTTP exceptions inside CORSMiddleware so 500s keep CORS headers."""

    def __init__(self, app, state_getter=None):
        self.app = app
        self._state_getter = state_getter

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if self._state_getter is not None:
            path = scope.get("path", "")
            if (
                path.startswith("/api/")
                and path not in {"/api/session", "/api/sandbox/status"}
                and bool(getattr(self._state_getter(), "sandbox_resetting", False))
            ):
                response = problem_response(
                    "SANDBOX_RESETTING",
                    "体验沙盒正在重置示例数据，请稍候几秒再试。",
                    409,
                )
                await response(scope, receive, send)
                return
        response_started = False

        async def tracked_send(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, tracked_send)
        except Exception:
            if response_started:
                raise
            response = problem_response("STORAGE_FAILED", "本地操作失败，当前已提交版本保持不变。", 500)
            await response(scope, receive, send)


app = FastAPI(title="Job Workbench", docs_url=None, redoc_url=None, lifespan=lifespan)
app.add_middleware(UnexpectedErrorMiddleware, state_getter=lambda: app.state)
app.add_middleware(LocalSecurityMiddleware, security=security)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(security.allowed_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Content-Type", "X-Session-Token"],
)
app.include_router(profiles_router)
app.include_router(settings_router)
app.include_router(collection_router)
app.include_router(reviews_router)
app.include_router(materials_router)
app.include_router(sending_router)
app.include_router(monitoring_router)
app.include_router(overview_router)
app.include_router(sandbox_router)


@app.exception_handler(ApiProblem)
async def api_problem_handler(_: Request, exc: ApiProblem):
    return problem_response(exc.code, exc.message, exc.status)


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    if request.method == "POST" and request.url.path == "/api/candidate/facts":
        return fact_validation_response(exc)
    if request.method == "POST" and request.url.path == "/api/collection/tasks":
        return collection_validation_response(exc)
    capacity = any(error.get("type") in {"too_long", "less_than_equal"} for error in exc.errors())
    code = "CAPACITY_EXCEEDED" if capacity else "VALIDATION_ERROR"
    message = "输入超过允许数量或大小。" if capacity else "输入格式不正确，请检查后重试。"
    return problem_response(code, message, 422)


@app.exception_handler(Exception)
async def unexpected_handler(_: Request, __: Exception):
    return problem_response("STORAGE_FAILED", "本地操作失败，当前已提交版本保持不变。", 500)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "instance_id": INSTANCE_ID}


@app.get("/api/session")
def session() -> dict[str, str]:
    return {"session_token": security.session_token}


DEFAULT_FRONTEND_DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"


def _resolve_frontend_dist(dist_dir: Path | None) -> Path:
    if dist_dir is not None:
        return dist_dir.resolve()
    env_override = os.environ.get("JOB_WORKBENCH_FRONTEND_DIST", "").strip()
    if env_override:
        return Path(env_override).resolve()
    return DEFAULT_FRONTEND_DIST.resolve()


def configure_frontend_spa(target_app: FastAPI, dist_dir: Path | None = None) -> None:
    """Register single-port SPA static & fallback hosting after all API routes."""

    @target_app.get("/{full_path:path}", include_in_schema=False)
    def serve_frontend_spa(full_path: str):
        if "\x00" in full_path or "\\" in full_path:
            return problem_response("NOT_FOUND", "资源不存在。", 404)
        rel = full_path.lstrip("/")
        if rel == "api" or rel.startswith("api/") or rel == "health":
            return problem_response("NOT_FOUND", "接口不存在。", 404)

        dist_root = _resolve_frontend_dist(dist_dir)
        index_file = dist_root / "index.html"
        if not index_file.is_file():
            return problem_response("NOT_FOUND", "前端构建产物未就绪。", 404)

        if rel:
            segments = rel.split("/")
            if any(segment in {".", ".."} for segment in segments):
                return problem_response("NOT_FOUND", "资源不存在。", 404)
            candidate = (dist_root / rel).resolve()
            if not candidate.is_relative_to(dist_root) or candidate == dist_root:
                return problem_response("NOT_FOUND", "资源不存在。", 404)
            if candidate.is_file():
                return FileResponse(candidate)
            if rel.startswith("assets/") or PurePosixPath(rel).suffix:
                return problem_response("NOT_FOUND", "静态资源不存在。", 404)

        return FileResponse(index_file)


configure_frontend_spa(app)
