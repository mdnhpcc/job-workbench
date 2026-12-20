from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.exceptions import RequestValidationError
from starlette.responses import JSONResponse

from backend.collection.cities import UnknownCity, city_codes
from backend.collection.repository import ActiveTaskExists
from backend.collection.schemas import CollectionSettings, CreateTaskRequest
from backend.collection.search_filters import OPTIONS, catalog
from backend.collection.service import CollectionExecutionActive, CollectionRiskCooldownActive, current_salary_filter
from backend.local_security import ApiProblem
from backend.preparation.repository import PreparationDrift
from backend.preparation.service import PreparationFailure


router = APIRouter(prefix="/api/collection", tags=["collection"])


_REQUEST_FIELDS = {
    "fixture_id": "本地场景", "search": "搜索条件", "settings": "采集设置",
    "filter_version": "筛选版本", "keywords": "关键词", "cities": "城市",
    "salary_band": "薪资范围", "accepted_types": "用工类型", "experience": "工作经验",
    "education": "学历", "company_size": "公司规模", "connector_mode": "连接方式",
    "cdp_url": "本机 CDP 地址", "max_batches_per_combo": "每组合批次数",
    "delay_multiplier": "等待倍率", "daily_list_limit": "每日列表上限",
    "daily_detail_limit": "每日详情上限", "refresh_existing_jobs": "更新已入库岗位",
    "refresh_encounter_interval": "遇见更新间隔",
    "skip_headhunter": "跳过猎头/代招岗位", "skip_daily_or_hourly": "跳过日结/时薪岗位",
    "skip_inactive_hr": "跳过长期不活跃岗位",
}


def collection_validation_response(exc: RequestValidationError):
    """Expose schema-owned locations and fixed reasons, never validation input/ctx."""
    errors, issues = exc.errors(), []
    for error in errors:
        loc = tuple(part for part in error.get("loc", ()) if part != "body")
        kind = error.get("type")
        message = {
            "missing": "此字段必须填写。", "extra_forbidden": "包含不支持的字段。",
            "literal_error": "选项无效。", "value_error": "选项或格式无效。",
            "too_long": "超过允许的数量。", "too_short": "至少保留一项。",
            "less_than_equal": "超过允许的上限。", "greater_than_equal": "低于允许的下限。",
            "json_invalid": "请求内容无法读取。",
        }.get(kind, "字段类型或格式无效。")
        locations = [loc]
        # Whole-list enum validators omit the item index. Recover only positions
        # from the known field, never publish its raw values or exception text.
        if kind == "value_error" and len(loc) == 2 and loc[0] == "search" and loc[1] in OPTIONS:
            search = exc.body.get("search") if isinstance(exc.body, dict) else None
            values = search.get(loc[1]) if isinstance(search, dict) else None
            if isinstance(values, list):
                invalid = [(*loc, index) for index, value in enumerate(values)
                           if not isinstance(value, str) or value not in OPTIONS[loc[1]]]
                if invalid:
                    locations, message = invalid, "选项无效。"
            elif loc[1] == "salary_band":
                message = "选项无效。"
        for location in locations:
            path = [part if type(part) is int or part in _REQUEST_FIELDS else "field" for part in location]
            labels = [f"第{part + 1}项" if type(part) is int else _REQUEST_FIELDS.get(part, "未支持字段") for part in location]
            issues.append({"path": path, "location": " / ".join(labels) or "采集任务请求", "message": message})
    capacity = any(error.get("type") in {"too_long", "less_than_equal"} for error in errors)
    return JSONResponse(status_code=422, content={"error": {
        "code": "CAPACITY_EXCEEDED" if capacity else "VALIDATION_ERROR",
        "message": "输入超过允许数量或大小。" if capacity else "输入格式不正确，请检查后重试。",
        "issues": issues,
    }})


def service(request: Request):
    return request.app.state.collection_service


@router.get("/config")
def config(request: Request) -> dict:
    return {
        "mode": "explicit_local_chrome", "real_boss_authorized": False,
        "cities": city_codes(), "options": catalog(),
        "limits": {"max_batches_per_combo": {"min": 1, "max": 10}},
        "defaults": CollectionSettings().model_dump(mode="json"),
        "local_salary_filter": current_salary_filter(service(request).repository.path),
    }


@router.post("/tasks")
def create_task(payload: CreateTaskRequest, request: Request) -> dict:
    try:
        return service(request).create(payload)
    except UnknownCity as exc:
        # The directory may change between request validation and task creation.
        raise RequestValidationError([{"type": "value_error", "loc": ("body", "search", "cities")}]) from exc
    except ActiveTaskExists as exc:
        raise ApiProblem("ACTIVE_TASK_EXISTS", "BOSS 仅允许一个活动采集任务。", 409) from exc
    except CollectionRiskCooldownActive as exc:
        raise ApiProblem("RISK_COOLDOWN_ACTIVE", str(exc), 409) from exc
    except CollectionExecutionActive as exc:
        raise ApiProblem("SEND_OR_COLLECTION_ACTIVE", "发送或采集任务尚未结束。", 409) from exc


@router.get("/tasks/current")
def current_task(request: Request) -> dict | None:
    return service(request).repository.current_task()


@router.get("/tasks/{task_id}")
def get_task(task_id: str, request: Request) -> dict:
    try:
        return service(request).repository.task(task_id)
    except KeyError as exc:
        raise ApiProblem("TASK_NOT_FOUND", "采集任务不存在。", 404) from exc


@router.post("/tasks/{task_id}/run")
def run_task(task_id: str, request: Request) -> dict:
    try:
        return service(request).run(task_id)
    except CollectionRiskCooldownActive as exc:
        raise ApiProblem("RISK_COOLDOWN_ACTIVE", str(exc), 409) from exc
    except CollectionExecutionActive as exc:
        raise ApiProblem("COLLECTION_EXECUTION_ACTIVE", "已有采集执行仍在退出，请稍后重试。", 409) from exc
    except (KeyError, ValueError) as exc:
        raise ApiProblem("TASK_NOT_RUNNABLE", "当前任务状态不能开始。", 409) from exc


@router.post("/tasks/{task_id}/pause")
def pause_task(task_id: str, request: Request) -> dict:
    try:
        return service(request).pause(task_id)
    except (KeyError, ValueError) as exc:
        raise ApiProblem("TASK_NOT_PAUSABLE", "当前任务不在安全暂停边界。", 409) from exc


@router.post("/tasks/{task_id}/continue")
def continue_task(task_id: str, request: Request) -> dict:
    try:
        return service(request).run(task_id, continued=True)
    except CollectionRiskCooldownActive as exc:
        raise ApiProblem("RISK_COOLDOWN_ACTIVE", str(exc), 409) from exc
    except CollectionExecutionActive as exc:
        raise ApiProblem("COLLECTION_EXECUTION_ACTIVE", "原采集执行仍在退出，请稍后再继续。", 409) from exc
    except (KeyError, ValueError) as exc:
        raise ApiProblem("TASK_NOT_CONTINUABLE", "只能手动继续原暂停或中断任务。", 409) from exc


@router.get("/tasks/{task_id}/results")
def results(task_id: str, request: Request) -> list[dict]:
    try:
        return service(request).results(task_id)
    except KeyError as exc:
        raise ApiProblem("TASK_NOT_FOUND", "采集任务不存在。", 404) from exc
    except PreparationDrift as exc:
        raise ApiProblem("PREPARATION_INVALID", "共享职位描述缓存已失效，请从正式明细重新生成。", 409) from exc


@router.get("/tasks/{task_id}/result-summaries")
def result_summaries(task_id: str, request: Request) -> list[dict]:
    try:
        return service(request).result_summaries(task_id)
    except KeyError as exc:
        raise ApiProblem("TASK_NOT_FOUND", "采集任务不存在。", 404) from exc


@router.get("/jobs/{job_id}/detail")
def job_detail(job_id: int, request: Request) -> dict:
    try:
        return service(request).job_detail(job_id)
    except KeyError as exc:
        raise ApiProblem("JOB_DETAIL_NOT_FOUND", "该岗位暂无可查看的岗位详情。", 404) from exc
    except PreparationDrift as exc:
        raise ApiProblem("PREPARATION_INVALID", "该岗位的共享职位描述缓存已失效，请从正式明细重新生成后再查看。", 409) from exc


@router.post("/jobs/{job_id}/rebuild-preparation")
def rebuild_preparation(job_id: int, request: Request) -> dict:
    try:
        return service(request).rebuild_preparation(job_id)
    except PreparationFailure as exc:
        raise ApiProblem("PREPARATION_REBUILD_FAILED", "无法从正式职位明细重新生成共享缓存。", 409) from exc
