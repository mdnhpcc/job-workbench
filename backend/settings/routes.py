from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import Field, StrictBool

from backend.collection.adapters import default_registry
from backend.collection.cities import CityDirectoryRefreshError, refresh_city_directory
from backend.local_security import ApiProblem
from backend.profiles.schemas import StrictModel
from backend.sandbox.manager import (
    SANDBOX_EXTERNAL_ACTION_BLOCKED_CITIES,
    SANDBOX_READONLY_SETTING_MESSAGE,
)
from backend.settings.connectivity import (
    SendingPolicyStore,
    default_sending_policy,
    evaluate_send_window,
    read_boss_activity_today,
    read_platform_activity_today,
    test_chrome_cdp,
    test_deepseek_api_key,
)
from backend.settings.key_store import KeyStoreFailure
from backend.settings.model_config import (
    DEFAULT_BASE_URL,
    ModelProviderConfigStore,
    get_preset_by_id,
    is_deepseek_official_url,
    validate_model_base_url,
)
from backend.settings.risk_cooldown import RiskCooldownStore, normalize_cooldown_platform
from backend.settings.workspace_prefs import (
    CompanyBlacklistStore,
    JobNotesStore,
    ResumeDefaultsStore,
    WorkspaceModeStore,
)


router = APIRouter(prefix="/api/settings", tags=["settings"])


class KeySaveRequest(StrictModel):
    api_key: str = Field(max_length=6000)


class ApiKeyTestRequest(StrictModel):
    provider_id: str | None = Field(default=None, max_length=64)
    base_url: str | None = Field(default=None, max_length=2000)


class ModelProviderSaveRequest(StrictModel):
    provider_id: str = Field(max_length=64)
    base_url: str = Field(max_length=2000)
    model: str = Field(max_length=500)


_MODEL_CONFIG_ERRORS = {
    "MODEL_PROVIDER_INVALID": "不支持的模型服务商预设，请从列表中重新选择。",
    "MODEL_BASE_URL_REQUIRED": "请输入模型接口地址（Base URL）。",
    "MODEL_BASE_URL_TOO_LONG": "模型接口地址长度不能超过 500 个字符。",
    "MODEL_BASE_URL_INVALID": "模型接口地址格式无效，请输入不含凭据、查询参数或锚点的 http(s) 地址。",
    "MODEL_BASE_URL_HTTPS_REQUIRED": "非本机回环的模型接口必须使用 https:// 协议。",
    "MODEL_BASE_URL_PRIVATE_HOST": "出于安全限制，不允许指向内网、保留或单段主机地址；仅允许公网 HTTPS 或本机回环地址。",
    "MODEL_NAME_REQUIRED": "请输入或选择模型名称（Model ID）。",
    "MODEL_NAME_TOO_LONG": "模型名称长度不能超过 160 个字符。",
    "MODEL_NAME_INVALID": "模型名称不能包含空白字符或控制字符。",
}


def _active_database_path(request: Request):
    active = getattr(request.app.state, "active_database_path", None)
    if active is not None:
        return active
    runtime_cfg = getattr(request.app.state, "runtime_config", None)
    return getattr(runtime_cfg, "database_path", None)


def _active_runtime_root(request: Request):
    active = getattr(request.app.state, "active_runtime_root", None)
    if active is not None:
        return active
    runtime_cfg = getattr(request.app.state, "runtime_config", None)
    return getattr(runtime_cfg, "runtime_root", None)


def _guard_sandbox_readonly(request: Request) -> None:
    if bool(getattr(request.app.state, "sandbox_active", False)):
        raise ApiProblem("SANDBOX_READONLY_SETTING", SANDBOX_READONLY_SETTING_MESSAGE, 409)


def _model_provider_store(request: Request) -> ModelProviderConfigStore:
    store = getattr(request.app.state, "model_provider_store", None)
    if store is None:
        raise ApiProblem("MODEL_PROVIDER_STORE_UNAVAILABLE", "模型服务商配置存储未初始化。", 500)
    return store


class ChromeCdpSaveRequest(StrictModel):
    cdp_url: str = Field(max_length=256)


class ChromeCdpTestRequest(StrictModel):
    cdp_url: str | None = Field(default=None, max_length=256)


class CompanyBlacklistAddRequest(StrictModel):
    company: str | None = Field(default=None, max_length=500)
    companies_text: str | None = Field(default=None, max_length=20000)
    reason: str = Field(default="", max_length=500)


class JobNoteSaveRequest(StrictModel):
    content: str = Field(max_length=2000)


class WorkspaceModeSaveRequest(StrictModel):
    boss_connector_enabled: StrictBool


class ResumeDefaultsSaveRequest(StrictModel):
    theme_id: str = Field(max_length=64)
    font_size_px: float
    line_height: float
    page_margin_mm: int


_RESUME_DEFAULTS_ERRORS = {
    "INVALID_RESUME_THEME": "不支持的简历模板主题，请从列表中重新选择。",
    "INVALID_RESUME_DEFAULTS": "默认排版参数超出允许范围（字号 11.0–15.0px，行距 1.22–1.65，页边距 8–22mm）。",
}


@router.get("/api-key")
def status(request: Request):
    try:
        return request.app.state.key_store.status()
    except KeyStoreFailure as exc:
        raise ApiProblem(exc.code, "无法读取本地凭据状态。", 500) from exc


@router.put("/api-key")
def save(body: KeySaveRequest, request: Request):
    _guard_sandbox_readonly(request)
    try:
        return request.app.state.key_store.save(body.api_key)
    except KeyStoreFailure as exc:
        if exc.code == "INVALID_API_KEY":
            raise ApiProblem("INVALID_API_KEY", "API Key 不能为空白字符，请输入有效的密钥。", 422) from exc
        message = "无法设置私有访问权限，凭据未写入。" if exc.code == "KEY_ACL_FAILED" else "凭据保存失败，原值保持不变。"
        raise ApiProblem(exc.code, message, 500) from exc


@router.delete("/api-key")
def delete(request: Request):
    _guard_sandbox_readonly(request)
    try:
        return request.app.state.key_store.delete()
    except KeyStoreFailure as exc:
        raise ApiProblem(exc.code, "凭据删除失败。", 500) from exc


@router.post("/api-key/test")
def test_api_key(request: Request, body: ApiKeyTestRequest | None = None):
    _guard_sandbox_readonly(request)
    store = getattr(request.app.state, "model_provider_store", None)
    saved = store.read() if store is not None else None
    raw_base_url = body.base_url if (body is not None and body.base_url and body.base_url.strip()) else None
    raw_provider_id = body.provider_id if (body is not None and body.provider_id and body.provider_id.strip()) else None

    if raw_base_url is not None:
        try:
            target_base_url = validate_model_base_url(raw_base_url)
        except ValueError as exc:
            code = str(exc)
            message = _MODEL_CONFIG_ERRORS.get(code, "模型接口地址无效。")
            raise ApiProblem(code if code in _MODEL_CONFIG_ERRORS else "MODEL_BASE_URL_INVALID", message, 422) from exc
    elif saved is not None:
        target_base_url = str(saved["base_url"])
    else:
        target_base_url = DEFAULT_BASE_URL

    effective_provider_id = raw_provider_id or (str(saved["provider_id"]) if saved is not None else None)
    provider_label: str | None = None
    if is_deepseek_official_url(target_base_url):
        provider_label = "DeepSeek"
    elif effective_provider_id:
        preset = get_preset_by_id(effective_provider_id)
        if preset and preset["id"] != "custom" and (raw_base_url is None or preset["base_url"] == target_base_url):
            provider_label = "DeepSeek" if preset["id"] == "deepseek" else str(preset["label"])

    return test_deepseek_api_key(
        adapter_mode=request.app.state.adapter_mode,
        key_reader=request.app.state.key_store.read_for_model,
        base_url=target_base_url,
        provider_id=effective_provider_id,
        provider_label=provider_label,
    )


@router.get("/model-provider")
def get_model_provider(request: Request):
    return _model_provider_store(request).read()


@router.put("/model-provider")
def save_model_provider(body: ModelProviderSaveRequest, request: Request):
    _guard_sandbox_readonly(request)
    store = _model_provider_store(request)
    try:
        return store.save(
            provider_id=body.provider_id,
            base_url=body.base_url,
            model=body.model,
        )
    except ValueError as exc:
        code = str(exc)
        message = _MODEL_CONFIG_ERRORS.get(code, "模型服务商配置参数无效。")
        raise ApiProblem(code if code in _MODEL_CONFIG_ERRORS else "INVALID_MODEL_CONFIG", message, 422) from exc


@router.post("/model-provider/reset")
def reset_model_provider(request: Request):
    _guard_sandbox_readonly(request)
    return _model_provider_store(request).reset()


@router.get("/chrome-cdp")
def get_chrome_cdp(request: Request):
    return request.app.state.chrome_cdp_store.read()


@router.put("/chrome-cdp")
def save_chrome_cdp(body: ChromeCdpSaveRequest, request: Request):
    _guard_sandbox_readonly(request)
    try:
        return request.app.state.chrome_cdp_store.save(body.cdp_url)
    except ValueError as exc:
        raise ApiProblem(
            "INVALID_CDP_URL",
            "请输入本机回环调试地址（例如 http://127.0.0.1:9223）。",
            422,
        ) from exc


@router.post("/chrome-cdp/test")
def test_chrome_cdp_route(body: ChromeCdpTestRequest, request: Request):
    _guard_sandbox_readonly(request)
    target = (
        body.cdp_url
        if (body.cdp_url and body.cdp_url.strip())
        else request.app.state.chrome_cdp_store.effective_url()
    )
    try:
        return test_chrome_cdp(target)
    except ValueError as exc:
        raise ApiProblem(
            "INVALID_CDP_URL",
            "请输入本机回环调试地址（例如 http://127.0.0.1:9223）。",
            422,
        ) from exc


def _sending_policy_store(request: Request) -> SendingPolicyStore | None:
    return getattr(request.app.state, "sending_policy_store", None)


def _risk_cooldown_store(request: Request) -> RiskCooldownStore | None:
    store = getattr(request.app.state, "risk_cooldown_store", None)
    if store is not None:
        return store
    runtime_root = _active_runtime_root(request)
    if runtime_root is not None:
        store = RiskCooldownStore(runtime_root)
        request.app.state.risk_cooldown_store = store
        return store
    return None


def _read_risk_cooldown_status(request: Request, *, platform: str = "boss") -> dict[str, Any]:
    store = _risk_cooldown_store(request)
    if store is not None:
        return store.status(platform=platform)
    return {
        "active": False,
        "remaining_seconds": 0,
        "remaining_minutes": 0,
        "module": "",
        "reason_code": "",
        "triggered_at": "",
        "expires_at": "",
        "message": "",
    }


def _resolve_cooldown_platform(platform: str | None) -> str:
    try:
        return normalize_cooldown_platform(platform)
    except ValueError as exc:
        raise ApiProblem("UNSUPPORTED_PLATFORM", "不支持该平台的活动统计或风控冷却查询。", 422) from exc


def _policy_response(request: Request, policy: dict[str, Any]) -> dict[str, Any]:
    window_status = evaluate_send_window(policy)
    activity = read_boss_activity_today(
        _active_database_path(request),
        daily_send_limit=policy["daily_send_limit"],
    )
    return {
        **policy,
        "window_status": window_status,
        "sent_today": activity["sent_today"],
        "remaining_today": max(policy["daily_send_limit"] - activity["sent_today"], 0),
    }


@router.get("/boss-activity/today")
def boss_activity_today(request: Request, platform: str = "boss"):
    resolved = _resolve_cooldown_platform(platform)
    store = _sending_policy_store(request)
    limit = store.read()["daily_send_limit"] if (resolved == "boss" and store is not None) else None
    activity = read_platform_activity_today(
        _active_database_path(request),
        platform=resolved,
        daily_send_limit=limit,
    )
    activity["risk_cooldown"] = _read_risk_cooldown_status(request, platform=resolved)
    activity["platforms"] = [
        {
            "platform": key,
            "display_name": adapter.display_name,
            "supports_sending": bool(adapter.capabilities.get("can_send_via_connector")),
            "cooldown_active": bool(_read_risk_cooldown_status(request, platform=key).get("active")),
        }
        for key, adapter in default_registry().all_adapters().items()
    ]
    return activity


@router.get("/risk-cooldown")
def get_risk_cooldown(request: Request, platform: str = "boss"):
    resolved = _resolve_cooldown_platform(platform)
    return {**_read_risk_cooldown_status(request, platform=resolved), "platform": resolved}


@router.post("/risk-cooldown/clear")
def clear_risk_cooldown(request: Request, platform: str = "boss"):
    resolved = _resolve_cooldown_platform(platform)
    store = _risk_cooldown_store(request)
    cleared = store.clear(platform=resolved) if store is not None else _read_risk_cooldown_status(request, platform=resolved)
    observability = getattr(request.app.state, "observability", None)
    if observability is not None:
        observability.log_safety_audit(
            module="settings",
            event_kind="risk_cooldown_cleared",
            reason_code=f"manual_clear:{resolved}",
        )
    return {**cleared, "platform": resolved}


@router.get("/sending-policy")
def get_sending_policy(request: Request):
    store = _sending_policy_store(request)
    policy = store.read() if store is not None else default_sending_policy()
    return _policy_response(request, policy)


@router.put("/sending-policy")
def save_sending_policy(body: dict[str, Any], request: Request):
    store = _sending_policy_store(request)
    if store is None:
        raise ApiProblem("SENDING_POLICY_UNAVAILABLE", "发送策略存储未初始化。", 500)
    try:
        saved = store.save(body)
    except ValueError as exc:
        detail = str(exc)
        message = detail.split(":", 1)[1].strip() if ":" in detail else "发送策略参数无效。"
        raise ApiProblem("INVALID_SENDING_POLICY", message, 422) from exc
    return _policy_response(request, saved)


@router.post("/sending-policy/reset")
def reset_sending_policy(request: Request):
    store = _sending_policy_store(request)
    policy = store.reset() if store is not None else default_sending_policy()
    return _policy_response(request, policy)


@router.post("/boss-cities/refresh")
def refresh_boss_cities(request: Request) -> dict:
    if bool(getattr(request.app.state, "sandbox_active", False)):
        raise ApiProblem("SANDBOX_EXTERNAL_ACTION_BLOCKED", SANDBOX_EXTERNAL_ACTION_BLOCKED_CITIES, 409)
    try:
        return {"count": refresh_city_directory()}
    except CityDirectoryRefreshError as exc:
        raise ApiProblem("CITY_DIRECTORY_REFRESH_FAILED", "BOSS 城市目录更新失败，仍使用上次可用的目录。", 502) from exc


def _company_blacklist_store(request: Request) -> CompanyBlacklistStore:
    store = getattr(request.app.state, "company_blacklist_store", None)
    if store is None:
        raise ApiProblem("BLACKLIST_STORE_UNAVAILABLE", "公司黑名单存储未初始化。", 500)
    return store


def _job_notes_store(request: Request) -> JobNotesStore:
    store = getattr(request.app.state, "job_notes_store", None)
    if store is None:
        raise ApiProblem("JOB_NOTES_STORE_UNAVAILABLE", "岗位备注存储未初始化。", 500)
    return store


_BLACKLIST_ERRORS = {
    "COMPANY_REQUIRED": "请至少输入一个有效的公司名称或关键词。",
    "COMPANY_TOO_LONG": "单条公司名称或关键词长度不能超过 120 字。",
    "REASON_TOO_LONG": "拉黑原因长度不能超过 200 字。",
    "BLACKLIST_LIMIT_REACHED": "公司黑名单已达上限（最多 500 条），请先移出部分条目后再添加。",
}

_JOB_NOTE_ERRORS = {
    "INVALID_JOB_ID": "岗位编号无效。",
    "NOTE_TOO_LONG": "岗位备注长度不能超过 2000 字。",
}


@router.get("/company-blacklist")
def list_company_blacklist(request: Request):
    return _company_blacklist_store(request).list()


@router.post("/company-blacklist")
def add_company_blacklist(body: CompanyBlacklistAddRequest, request: Request):
    store = _company_blacklist_store(request)
    try:
        return store.add_entries(
            company=body.company,
            companies_text=body.companies_text,
            reason=body.reason,
        )
    except ValueError as exc:
        code = str(exc)
        message = _BLACKLIST_ERRORS.get(code, "公司黑名单参数无效。")
        raise ApiProblem(code if code in _BLACKLIST_ERRORS else "INVALID_BLACKLIST_ENTRY", message, 422) from exc


@router.delete("/company-blacklist")
def remove_company_blacklist(company: str, request: Request):
    return _company_blacklist_store(request).remove(company)


@router.get("/job-notes")
def list_job_notes(request: Request):
    notes = _job_notes_store(request).list_all()
    return {"notes": {str(job_id): entry for job_id, entry in notes.items()}}


@router.put("/job-notes/{job_id}")
def save_job_note(job_id: int, body: JobNoteSaveRequest, request: Request):
    store = _job_notes_store(request)
    try:
        saved = store.save(job_id, body.content)
    except ValueError as exc:
        code = str(exc)
        message = _JOB_NOTE_ERRORS.get(code, "岗位备注参数无效。")
        raise ApiProblem(code if code in _JOB_NOTE_ERRORS else "INVALID_JOB_NOTE", message, 422) from exc
    return {"job_id": job_id, "note": saved}


@router.delete("/job-notes/{job_id}")
def delete_job_note(job_id: int, request: Request):
    store = _job_notes_store(request)
    try:
        removed = store.delete(job_id)
    except ValueError as exc:
        code = str(exc)
        message = _JOB_NOTE_ERRORS.get(code, "岗位编号无效。")
        raise ApiProblem(code if code in _JOB_NOTE_ERRORS else "INVALID_JOB_ID", message, 422) from exc
    return {"job_id": job_id, "note": None, "removed": removed}


def _workspace_mode_store(request: Request) -> WorkspaceModeStore:
    store = getattr(request.app.state, "workspace_mode_store", None)
    if store is not None:
        return store
    runtime_root = _active_runtime_root(request)
    if runtime_root is not None:
        store = WorkspaceModeStore(runtime_root)
        request.app.state.workspace_mode_store = store
        return store
    raise ApiProblem("WORKSPACE_MODE_STORE_UNAVAILABLE", "工作台模式配置存储未初始化。", 500)


def _is_chrome_cdp_configured(request: Request) -> bool:
    cdp_store = getattr(request.app.state, "chrome_cdp_store", None)
    if cdp_store is None or not hasattr(cdp_store, "read"):
        return False
    try:
        return cdp_store.read().get("source") in {"saved", "env"}
    except Exception:
        return False


@router.get("/workspace-mode")
def get_workspace_mode(request: Request):
    store = _workspace_mode_store(request)
    db_path = _active_database_path(request)
    return store.read(db_path=db_path, chrome_cdp_configured=_is_chrome_cdp_configured(request))


@router.put("/workspace-mode")
def save_workspace_mode(body: WorkspaceModeSaveRequest, request: Request):
    store = _workspace_mode_store(request)
    try:
        return store.save(body.boss_connector_enabled)
    except ValueError as exc:
        raise ApiProblem("INVALID_WORKSPACE_MODE", "工作台模式开关必须为布尔值。", 422) from exc


def _resume_defaults_store(request: Request) -> ResumeDefaultsStore:
    store = getattr(request.app.state, "resume_defaults_store", None)
    if store is not None:
        return store
    runtime_root = _active_runtime_root(request)
    if runtime_root is not None:
        store = ResumeDefaultsStore(runtime_root)
        request.app.state.resume_defaults_store = store
        return store
    raise ApiProblem("RESUME_DEFAULTS_STORE_UNAVAILABLE", "默认简历配置存储未初始化。", 500)


@router.get("/resume-defaults")
def get_resume_defaults(request: Request):
    return _resume_defaults_store(request).read()


@router.put("/resume-defaults")
def save_resume_defaults(body: ResumeDefaultsSaveRequest, request: Request):
    store = _resume_defaults_store(request)
    try:
        return store.save(
            theme_id=body.theme_id,
            font_size_px=body.font_size_px,
            line_height=body.line_height,
            page_margin_mm=body.page_margin_mm,
        )
    except ValueError as exc:
        code = str(exc)
        message = _RESUME_DEFAULTS_ERRORS.get(code, "默认简历配置参数无效。")
        raise ApiProblem(code if code in _RESUME_DEFAULTS_ERRORS else "INVALID_RESUME_DEFAULTS", message, 422) from exc


@router.post("/resume-defaults/reset")
def reset_resume_defaults(request: Request):
    return _resume_defaults_store(request).reset()
