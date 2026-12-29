from __future__ import annotations

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse
from fastapi.responses import JSONResponse

from backend.local_security import ApiProblem
from backend.materials.repository import MaterialConflict, MaterialIntegrityError
from backend.materials.renderer import MaterialRenderError
from backend.materials.service import content_disposition_attachment
from backend.runtime_paths import UnsafeRuntimePath
from backend.materials.schemas import (
    BatchMaterialRequest,
    CreateMaterialRequest,
    EditGreetingRequest,
    ExtractExposedGapsRequest,
    InterviewRecordCreateRequest,
    InterviewRecordUpdateRequest,
    PrepareInterviewRequest,
    ReflowRequest,
    RegenerateGreetingRequest,
    SourceOrderRequest,
)
from typing import Literal


router=APIRouter(prefix="/api/materials",tags=["materials"])


_MATERIAL_INTEGRITY_MESSAGES:dict[str,str]={
    "MATERIAL_INPUT_INCOMPLETE":"候选人履历、求职偏好、筛选配置或岗位详情尚不完整，请先保存完整资料后再生成。",
    "DISPLAY_COUNTS_NOT_CONFIRMED":"请先在「候选人资料」中确认简历页数与各模块展示条目数，再生成定制简历。",
    "TECH_STACK_SELECTION_REQUIRED":"请先在「候选人资料」中确认项目技术栈选择，再生成定制简历。",
    "REVIEW_REFERENCE_INVALID":"关联的精筛记录不存在、尚未成功或与当前岗位不匹配，请刷新看板后重试。",
    "REVIEW_HASH_INVALID":"关联的精筛记录快照校验异常，请重新精筛后再试。",
    "REVIEW_REFERENCE_DRIFT":"关联的精筛记录快照校验异常，请重新精筛后再试。",
    "REVIEW_POLICY_INVALID":"关联精筛记录的评分策略校验异常，请重新精筛后再试。",
    "REVIEW_POLICY_DRIFT":"关联精筛记录的评分策略校验异常，请重新精筛后再试。",
    "MATERIAL_INPUT_VERSION_DRIFT":"该岗位的职位详情或准备缓存已变化，请刷新页面或重新生成准备缓存后再试。",
    "DETAIL_SOURCE_DRIFT":"该岗位的职位详情或准备缓存已变化，请刷新页面或重新生成准备缓存后再试。",
    "JOB_INPUT_DRIFT":"该岗位的职位详情或准备缓存已变化，请刷新页面或重新生成准备缓存后再试。",
    "FROZEN_PREPARATION_DRIFT":"该岗位的职位详情或准备缓存已变化，请刷新页面或重新生成准备缓存后再试。",
    "FROZEN_VERSION_MISSING":"该岗位的冻结版本或职位准备缓存缺失，请刷新页面后重试。",
    "FROZEN_VERSION_MISMATCH":"冻结版本与当前请求不匹配，请重新发起定制简历请求。",
    "FROZEN_DETAIL_DRIFT":"该岗位的职位详情已变化，请重新发起定制简历请求。",
    "MATERIAL_CONTRACT_VERSION_DRIFT":"材料生成契约版本已更新，请重新发起定制简历请求。",
    "MATERIAL_INPUT_HASH_DRIFT":"材料冻结输入校验异常，请重新发起定制简历请求。",
    "PROFILE_HASH_DRIFT":"候选人资料或求职偏好版本校验异常，请重新保存资料后再试。",
    "FROZEN_PAYLOAD_DRIFT":"候选人资料或求职偏好版本校验异常，请重新保存资料后再试。",
    "FROZEN_HASH_DRIFT":"候选人资料或求职偏好版本校验异常，请重新保存资料后再试。",
    "TECH_STACK_SOURCE_DRIFT":"项目技术栈来源已变化，请重新发起定制简历请求。",
    "RESUME_VERSION_HASH_DRIFT":"历史简历版本完整性校验异常，请重新生成新版本。",
    "GREETING_VERSION_HASH_DRIFT":"历史打招呼语版本完整性校验异常，请重新生成新版本。",
    "RESUME_ARTIFACT_CLEANED":"历史简历产物文件已清理，请重新生成新版本。",
    "RESUME_ARTIFACT_MISSING":"简历导出文件不存在，请重新生成后再试。",
    "MODEL_MODE_DISABLED":"材料模型适配器已禁用。",
    "JOB_NOT_ACTIVE":"当前岗位未处于在招状态且非沟通中/可面试/已拿 Offer 跟进状态，暂不可生成材料或准备面试。",
    "INTERVIEW_SETTINGS_INVALID":"模拟面试轮次、模式、追问强度或时长参数无效，请核对后重试。",
    "INTERVIEW_ROUND_NAME_REQUIRED":"请填写面试轮次名称（如技术一面、HR面）。",
    "RESUME_VERSION_INVALID_FOR_JOB":"所选简历版本不存在或不属于当前岗位，请刷新后重试。",
    "INTERVIEW_FACTS_MISSING":"尚未保存候选人事实库，请先前往「候选人资料」保存后再准备面试。",
    "INTERVIEW_JD_VERSION_INVALID":"该岗位尚无可用的职位详情或准备缓存，请先刷新岗位详情后再试。",
    "PARENT_GREETING_MISSING":"前置打招呼语版本不存在，请刷新后重试。",
    "GREETING_OUTPUT_INVALID":"生成的打招呼语未通过校验，请重试。",
    "GREETING_URL_FORBIDDEN":"招呼语严禁包含任何网址、URL 或域名外链，请修改后重试。",
    "GREETING_CONTACT_FORBIDDEN":"招呼语严禁包含微信号、手机号、QQ 或邮箱等站外联系方式，请修改后重试。",
    "GREETING_SENTENCE_LIMIT":"招呼语最多 4 句短句，请精简后重试。",
    "GREETING_LENGTH_INVALID":"招呼语长度超出限制（最多 180 字），请精简后重试。",
    "GREETING_FORBIDDEN_PHRASE":"招呼语包含禁止表述（如已发送/保证胜任/精通所有），请修改后重试。",
    "GREETING_EVIDENCE_TEXT_MISSING":"招呼语正文未体现所引用经历的真实内容，请调整后重试。",
    "GREETING_EXPLICIT_CONTRADICTION":"招呼语包含资料中未提及的精通或年限宣称，请核实后重试。",
    "INVALID_RESUME_THEME":"所选简历模板主题不受支持，请重新选择。",
}


def _material_integrity_message(code:str)->str:
    return _MATERIAL_INTEGRITY_MESSAGES.get(code,"生成前置校验未通过，请刷新页面核对资料和岗位状态后重试。")


def _service(request:Request):return request.app.state.material_service
def _call(fn):
    try:return fn()
    except KeyError as exc:raise ApiProblem(str(exc.args[0]),"材料记录不存在。",404) from exc
    except MaterialConflict as exc:raise ApiProblem(str(exc),"版本或活动请求发生冲突，请刷新后重试。",409) from exc
    except MaterialIntegrityError as exc:
        code=str(exc) or "MATERIAL_INTEGRITY_ERROR"
        raise ApiProblem(code,_material_integrity_message(code),409) from exc
    except (MaterialRenderError,UnsafeRuntimePath) as exc:raise ApiProblem(str(exc),"材料产物校验失败，无法预览。",409) from exc


@router.get("/config")
def config(request:Request):
    mode=request.app.state.adapter_mode
    return {"mode":mode,"real_model_authorized":mode=="production","message":"正式模型模式：请求将使用本地保存的 Key。" if mode=="production" else ("本地虚构夹具模式。" if mode=="fixture" else "材料模型适配器已禁用。"),"batch_limit":50}

@router.post("/requests")
def create(payload:CreateMaterialRequest,request:Request):
    _require_model(request)
    _require_mode_match(payload.mode, request)
    return _call(lambda:_service(request).enqueue(payload.job_id,payload.review_item_id,payload.greeting_preference,request_kind=payload.request_kind))

@router.post("/batch")
def batch(payload:BatchMaterialRequest,request:Request):
    _require_model(request)
    _require_mode_match(payload.mode, request)
    return _call(lambda:_service(request).enqueue_many(payload.job_ids,payload.greeting_preference,request_kind=payload.request_kind))

def _require_model(request:Request)->None:
    if request.app.state.adapter_mode=="disabled":raise ApiProblem("MODEL_MODE_DISABLED","材料模型适配器已禁用。",409)
    if request.app.state.adapter_mode=="production" and not request.app.state.key_store.status()["configured"]:
        raise ApiProblem("MODEL_KEY_UNAVAILABLE","请先在本地保存模型 Key。",409)

def _require_mode_match(requested_mode:str,request:Request)->None:
    expected="production" if request.app.state.adapter_mode=="production" else "fake"
    if requested_mode!=expected:
        raise ApiProblem("MODEL_MODE_MISMATCH","请求模式与当前运行模式不一致。",409)

@router.get("/requests/{request_id}")
def get_request(request_id:str,request:Request):return _call(lambda:_service(request).repository.request(request_id))

@router.post("/requests/{request_id}/continue")
def continue_request(request_id:str,request:Request):return _call(lambda:_service(request).continue_request(request_id))

@router.get("/jobs/{job_id}/history")
def history(job_id:int,request:Request):return _call(lambda:_service(request).repository.history(job_id))

@router.post("/greetings/edit")
def edit_greeting(payload:EditGreetingRequest,request:Request):return _call(lambda:_service(request).edit_greeting(payload.request_id,payload.resume_version_id,payload.expected_current_greeting_id,payload.text,payload.evidence_ids))

@router.post("/greetings/regenerate")
def regenerate(payload:RegenerateGreetingRequest,request:Request):
    _require_model(request)
    return _call(lambda:_service(request).regenerate_greeting(payload.request_id,payload.resume_version_id,payload.expected_current_greeting_id))

@router.post("/resumes/reflow")
def reflow(payload:ReflowRequest,request:Request):
    layout={"font_size_px":payload.font_size_px,"line_height":payload.line_height,"page_margin_mm":payload.page_margin_mm}
    if payload.theme_id is not None:
        layout["theme_id"]=payload.theme_id
    return _call(lambda:_service(request).reflow(payload.resume_version_id,payload.expected_current_resume_id,layout))

@router.get("/resumes/{resume_id}/pages/{page}")
def page(resume_id:str,page:int,request:Request):
    path=_call(lambda:_service(request).page_path(resume_id,page));return FileResponse(path,media_type="image/png",headers={"Cache-Control":"no-store"})

@router.post("/resumes/source-order")
def source_order(payload:SourceOrderRequest,request:Request):
    order=payload.model_dump(exclude={"resume_version_id","expected_current_resume_id"})
    return _call(lambda:_service(request).source_order(payload.resume_version_id,payload.expected_current_resume_id,order))

@router.get("/resumes/{resume_id}/download/png/{page}")
def download_png(resume_id: str, page: int, request: Request):
    def _load():
        svc = _service(request)
        path = svc.page_path(resume_id, page)
        filename = svc.export_filename(resume_id, "png", page=page)
        return path, filename

    path, filename = _call(_load)
    return FileResponse(
        path,
        media_type="image/png",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": content_disposition_attachment(filename),
        },
    )

@router.get("/resumes/{resume_id}/download/{kind}")
def download(resume_id: str, kind: Literal["html", "pdf"], request: Request):
    def _load():
        svc = _service(request)
        path = svc.download_path(resume_id, kind)
        filename = svc.export_filename(resume_id, kind)
        return path, filename

    path, filename = _call(_load)
    return FileResponse(
        path,
        media_type="application/pdf" if kind == "pdf" else "text/html",
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'",
            "Content-Disposition": content_disposition_attachment(filename),
        },
    )

def _job_note(request: Request, job_id: int) -> str:
    store = getattr(request.app.state, "job_notes_store", None)
    if store is None:
        return ""
    entry = store.get(job_id)
    return str(entry.get("content") or "") if isinstance(entry, dict) else ""


@router.get("/jobs/{job_id}/interview/resumes")
def interview_resumes(job_id:int,request:Request):
    return JSONResponse(_call(lambda:_service(request).interview_options(job_id,job_note=_job_note(request,job_id))),headers={"Cache-Control":"no-store"})

@router.post("/jobs/{job_id}/interview/prepare")
def interview_prepare(job_id:int,payload:PrepareInterviewRequest,request:Request):
    return JSONResponse(_call(lambda:_service(request).prepare_interview(
        job_id,
        payload.resume_version_id,
        payload.interview_mode,
        payload.followup_style,
        payload.duration_minutes,
        interview_round=payload.interview_round,
        extra_context=payload.extra_context,
        job_note=_job_note(request,job_id),
        include_job_note=payload.include_job_note,
        include_jd_hard_gaps=payload.include_jd_hard_gaps,
        include_past_exposed_gaps=payload.include_past_exposed_gaps,
    )),headers={"Cache-Control":"no-store"})


@router.get("/jobs/{job_id}/interview/records")
def list_interview_records(job_id: int, request: Request):
    return JSONResponse(
        _call(lambda: _service(request).list_interview_records(job_id)),
        headers={"Cache-Control": "no-store"},
    )


@router.post("/jobs/{job_id}/interview/records")
def create_interview_record(job_id: int, payload: InterviewRecordCreateRequest, request: Request):
    return JSONResponse(
        _call(
            lambda: _service(request).create_interview_record(
                job_id,
                round_name=payload.round_name,
                interview_at=payload.interview_at,
                resume_version_id=payload.resume_version_id,
                notes_text=payload.notes_text,
                external_debrief_text=payload.external_debrief_text,
                exposed_gaps=payload.exposed_gaps,
            )
        ),
        headers={"Cache-Control": "no-store"},
    )


@router.put("/jobs/{job_id}/interview/records/{record_id}")
def update_interview_record(
    job_id: int,
    record_id: int,
    payload: InterviewRecordUpdateRequest,
    request: Request,
):
    return JSONResponse(
        _call(
            lambda: _service(request).update_interview_record(
                job_id,
                record_id,
                round_name=payload.round_name,
                interview_at=payload.interview_at,
                resume_version_id=payload.resume_version_id,
                notes_text=payload.notes_text,
                external_debrief_text=payload.external_debrief_text,
                exposed_gaps=payload.exposed_gaps,
            )
        ),
        headers={"Cache-Control": "no-store"},
    )


@router.delete("/jobs/{job_id}/interview/records/{record_id}")
def delete_interview_record(job_id: int, record_id: int, request: Request):
    return JSONResponse(
        _call(lambda: _service(request).delete_interview_record(job_id, record_id)),
        headers={"Cache-Control": "no-store"},
    )


@router.post("/jobs/{job_id}/interview/extract-gaps")
def extract_interview_gaps(job_id: int, payload: ExtractExposedGapsRequest, request: Request):
    return JSONResponse(
        _call(lambda: _service(request).extract_interview_gaps(job_id, payload.debrief_text)),
        headers={"Cache-Control": "no-store"},
    )
