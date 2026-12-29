from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel

from backend.local_security import ApiProblem
from backend.sandbox.manager import SANDBOX_EXTERNAL_ACTION_BLOCKED_SENDING
from backend.sending.repository import SendConflict, SendIntegrityError
from backend.sending.schemas import ApproveRequest, FollowupRequest
from backend.sending.service import SendExecutionActive, SendPolicyBlocked


router = APIRouter(prefix="/api/sending", tags=["sending"])


def service(request: Request):
    return request.app.state.send_service


_CONFLICT_MESSAGES: dict[str, str] = {
    "JOB_SEND_RESUMABLE": "该岗位存在未处理的失败或暂停发送任务，请先在下方「发送记录与队列」中点击「手动继续」或「放弃此任务」，再重新发送。",
    "VERSION_PAIR_ALREADY_SENT": "当前版本的定制简历与招呼语已经发送过，无需重复投递；如需重发，请先重新生成或修改内容。",
    "JOB_SEND_ACTIVE": "该岗位当前有正在执行或排队中的发送任务，请等待完成或在队列中取消后再试。",
    "COLLECTION_ACTIVE": "当前正在执行岗位采集，为保障账号安全暂停发送，请等待采集结束后再试。",
    "EXECUTION_ACTIVE": "当前已有发送任务正在执行中，请稍候完成后再试。",
    "MATERIAL_VERSION_CHANGED": "该岗位的定制简历或招呼语已更新，请刷新页面核对最新版本后再确认发送。",
    "JOB_HIDDEN": "该岗位已被隐藏或标记为不感兴趣，如需发送请先在看板中恢复该岗位。",
    "SEND_TASK_NOT_CANCELLABLE": "该发送任务已完成、正在执行或处于待核对状态，无法直接放弃。",
    "BATCH_NEEDS_REVIEW": "发送队列中存在待人工核对的任务，请先在队列中完成核对后再继续。",
    "BATCH_PAUSED": "该发送批次已暂停，请在队列中继续或放弃对应任务。",
    "BATCH_PAUSED_OR_NEEDS_REVIEW": "发送批次当前处于暂停或待人工核对状态，请先在队列中处理后再试。",
    "VERSION_PAIR_NOT_READY": "当前版本的简历或招呼语尚未就绪，请等待材料生成完成后再发送。",
    "APPROVAL_INPUT_INVALID": "审核提交内容与当前版本不一致，请刷新后重新核对。",
    "APPROVAL_INPUT_DRIFT": "审核提交内容与当前版本不一致，请刷新后重新核对。",
    "PLATFORM_SEND_UNSUPPORTED": "当前岗位暂不支持通过连接器发送（非 BOSS 平台、手动占位岗位或缺少有效原帖链接），请复制招呼语后前往原平台人工投递。",
    "FOLLOWUP_VERSION_CONFLICT": "跟进状态已变更或不允许该流转，请刷新页面后重试。",
    "FOLLOWUP_TRANSITION_INVALID": "跟进状态已变更或不允许该流转，请刷新页面后重试。",
    "RESUME_BINDING_NOT_ALLOWED_FOR_STATUS": "仅在更新为「已投递待回复」「沟通中」或「可面试」时，才允许绑定已投递简历版本。",
    "RESUME_VERSION_INVALID_FOR_JOB": "所选简历版本不存在、不属于当前岗位或产物已被清理，请刷新后重试。",
}
_DEFAULT_CONFLICT_MESSAGE = "当前状态无法执行此操作，请刷新后核对。"


def call(action):
    try:
        return action()
    except KeyError as exc:
        raise ApiProblem(str(exc.args[0]), "记录不存在。", 404) from exc
    except SendPolicyBlocked as exc:
        raise ApiProblem(exc.code, exc.message, 409) from exc
    except (SendConflict, SendExecutionActive, SendIntegrityError) as exc:
        code = str(exc)
        message = _CONFLICT_MESSAGES.get(code, _DEFAULT_CONFLICT_MESSAGE)
        raise ApiProblem(code, message, 409) from exc


@router.get("/config")
def config(request: Request):
    mode=request.app.state.adapter_mode
    return {"mode": mode, "real_platform_authorized": mode=="production", "batch_limit": 50, "message": "正式模式使用本地 Chrome；每次发送仍须人工审核确认。" if mode=="production" else ("本地虚构会话夹具。" if mode=="fixture" else "发送适配器已禁用。")}


def _require_sender(request: Request):
    if request.app.state.adapter_mode == "disabled":
        raise ApiProblem("SEND_MODE_DISABLED", "发送适配器已禁用。", 409)
    if request.app.state.adapter_mode == "production":
        resolver = getattr(request.app.state, "effective_boss_cdp_url", None)
        runtime_config = getattr(request.app.state, "runtime_config", None)
        cdp_url = resolver() if callable(resolver) else (getattr(runtime_config, "boss_cdp_url", "") if runtime_config is not None else "")
        if not cdp_url:
            raise ApiProblem("CDP_URL_REQUIRED", "请先配置本地 Chrome CDP 地址。", 409)


def _guard_sandbox_sending(request: Request) -> None:
    if bool(getattr(request.app.state, "sandbox_active", False)):
        raise ApiProblem("SANDBOX_EXTERNAL_ACTION_BLOCKED", SANDBOX_EXTERNAL_ACTION_BLOCKED_SENDING, 409)


@router.post("/approvals")
def approve(payload: ApproveRequest, request: Request):
    _guard_sandbox_sending(request)
    _require_sender(request)
    return call(lambda: service(request).approve(payload.batch_id, [item.model_dump() for item in payload.items]))


@router.get("/tasks/recent")
def recent(request: Request):
    return call(lambda: service(request).repository.recent())


@router.get("/tasks/{task_id}")
def task(task_id: str, request: Request):
    return call(lambda: service(request).repository.task(task_id))


@router.get("/batches/{batch_id}")
def batch(batch_id: str, request: Request):
    return call(lambda: service(request).repository.batch(batch_id))


@router.get("/batches/{batch_id}/summary")
def batch_summary(batch_id: str, request: Request):
    return call(lambda: service(request).repository.batch_summary(batch_id))


@router.post("/batches/{batch_id}/run")
def run(batch_id: str, request: Request):
    _guard_sandbox_sending(request)
    _require_sender(request)
    return call(lambda: service(request).run_batch(batch_id))


@router.post("/batches/{batch_id}/continue")
def continue_batch(batch_id: str, request: Request):
    _guard_sandbox_sending(request)
    _require_sender(request)
    return call(lambda: service(request).continue_batch(batch_id))


@router.post("/tasks/{task_id}/cancel")
def cancel_task(task_id: str, request: Request):
    return call(lambda: service(request).cancel_task(task_id))


@router.post("/tasks/{task_id}/continue")
def continue_task(task_id: str, request: Request):
    _guard_sandbox_sending(request)
    _require_sender(request)
    return call(lambda: service(request).continue_task(task_id))


class ResolveRequest(BaseModel):
    confirmed_sent: bool


@router.post("/tasks/{task_id}/resolve")
def resolve(task_id: str, payload: ResolveRequest, request: Request):
    return call(lambda: service(request).repository.resolve_step(task_id, confirmed_sent=payload.confirmed_sent))


@router.get("/jobs/{job_id}/followup")
def followup_history(job_id: int, request: Request):
    def load():
        from backend.db import connect
        with connect(service(request).repository.path) as cx:
            if not cx.execute("SELECT 1 FROM jobs WHERE id=?", (job_id,)).fetchone():
                raise KeyError("JOB_NOT_FOUND")
            return [dict(row) for row in cx.execute("SELECT * FROM job_followup_status_versions WHERE job_id=? ORDER BY seq DESC", (job_id,))]
    return call(load)


@router.post("/jobs/{job_id}/followup")
def set_followup(job_id: int, payload: FollowupRequest, request: Request):
    return call(
        lambda: service(request).repository.followup(
            job_id,
            payload.status,
            payload.expected_version_seq,
            resume_version_id=payload.resume_version_id,
        )
    )
