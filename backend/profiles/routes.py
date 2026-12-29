from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.exceptions import RequestValidationError
from pydantic import Field, ValidationError
from starlette.responses import JSONResponse

from backend.local_security import ApiProblem
from backend.materials.presentation import render_master_preview_html
from backend.materials.themes import DEFAULT_RESUME_THEME_ID, ResumeThemeId
from backend.profiles.imports import ImportFailure
from backend.profiles.limits import MAX_HEADER_EXTRA_FIELDS, MAX_MANUAL_WORK_ITEMS
from backend.profiles.repository import StorageIntegrityError, VersionConflict
from backend.profiles.schemas import CandidateFacts, JobPreferences, ResumeSelection, StrictModel, SelectionReferenceError


router = APIRouter(prefix="/api/candidate", tags=["candidate"])


class ImportIntentRequest(StrictModel):
    filename: str = Field(min_length=1, max_length=240)
    size: int = Field(ge=1, le=10 * 1024 * 1024)


class ImportPreviewRequest(StrictModel):
    intent_token: str = Field(min_length=20, max_length=200)
    filename: str = Field(min_length=1, max_length=240)
    content_base64: str = Field(min_length=1, max_length=14 * 1024 * 1024)
    flow: Literal["general", "model"] = "general"


class ImportModelRequest(StrictModel):
    preview_id: str = Field(min_length=1, max_length=120)
    send_resume_text_confirmed: bool


class ImportResolution(StrictModel):
    source: str = Field(min_length=1, max_length=300)
    action: Literal["mapped", "exclude"]
    target_id: str | None = None
    reason: str = Field(default="", max_length=1000)


class MasterPreviewRequest(StrictModel):
    payload: CandidateFacts
    theme_id: ResumeThemeId | None = None


class FactSaveRequest(StrictModel):
    expected_current_fact_version_id: str | None = None
    payload: CandidateFacts
    selection: ResumeSelection | None = None
    import_preview_id: str | None = None
    handled_unclassified_sources: list[str] = Field(default_factory=list, max_length=10000)
    unclassified_resolutions: list[ImportResolution] = Field(default_factory=list, max_length=10000)
    review_confirmed: bool = False


# Only schema-owned names and list positions are public. In particular, never
# echo a presentation dictionary key, an extra field name, input, or ctx.error.
_FACT_FIELDS = {
    "selection": "简历选择",
    "payload": "事实资料", "basic_info": "基本信息", "summary": "个人总结",
    "education": "教育经历", "certificates": "证书", "projects": "项目经历",
    "work_experiences": "工作经历", "skills": "技能", "content": "正文",
    "groups": "分组", "id": "条目标识", "text": "文字", "label": "栏目名称",
    "name": "项目名称", "role": "项目角色", "time": "时间", "company": "公司名称",
    "position": "职位", "title": "分组标题", "title_kind": "标题类型", "group_id": "所属分组",
    "source": "来源关联", "kind": "来源类型", "locator": "来源位置",
    "show_in_header": "展示到简历抬头", "tech_stack": "技术栈", "work_section_title": "工作板块标题",
    "section_order": "模块顺序", "theme_id": "简历模板",
    "presentation": "排版关联", "runs": "样式段", "start": "起点", "end": "终点",
    "font": "字体", "color": "颜色", "text_sha256": "文字校验值",
    "source_document": "PDF原稿关联", "document_id": "原稿标识", "source_sha256": "原稿校验值",
    "structure_sha256": "结构校验值", "content_sha256": "内容校验值", "photo": "照片",
    "media_type": "图片类型", "data_base64": "图片数据", "width": "宽度", "height": "高度", "sha256": "校验值",
    "selection": "简历选择", "fixed": "固定设置", "candidate_content_ids": "候选正文",
    "fixed_content_ids": "固定正文", "candidate_skill_ids": "候选技能", "fixed_skill_ids": "固定技能",
    "project_display_count": "项目数量", "project_item_display_count": "项目正文数量",
    "skill_display_count": "技能数量", "work_item_display_count": "工作正文数量",
    "display_counts_confirmed": "数量确认", "review_confirmed": "母版审核确认",
    "expected_current_fact_version_id": "当前版本关联", "import_preview_id": "导入预览关联",
    "paragraph_replacements": "原稿段落替换", "handled_unclassified_sources": "已处理来源",
    "unclassified_resolutions": "未分类文字处理", "action": "处理方式", "target_id": "目标关联", "reason": "处理原因",
    "expected_current_preference_version_id": "偏好版本关联", "target_directions": "目标方向",
    "target_core_work": "期望的核心工作内容", "excluded_work": "明确排除的工作内容",
    "greeting_preference": "招呼语偏好",
    "salary_range": "薪资范围", "salary_min_k": "最低月薪", "salary_max_k": "最高月薪",
    "hard_limits": "硬性底线", "priorities": "加分偏好",
    "ai_assist_enabled": "AI 辅助",
}


def _fact_issue(parts, message):
    path, labels = [], []
    previous = None
    for part in parts:
        if part == "body":
            continue
        if previous == "presentation":
            path.append("item")
            labels.append("映射项")
        elif isinstance(part, int):
            path.append(part)
            labels.append(f"第{part + 1}项")
        elif part in _FACT_FIELDS:
            path.append(part)
            labels.append(_FACT_FIELDS[part])
        else:
            path.append("field")
            labels.append("未支持字段")
        previous = part
    return {"path": path, "location": " / ".join(labels) or "事实保存请求", "message": message}


def fact_validation_response(exc: RequestValidationError):
    issues = []
    for error in exc.errors():
        kind, loc = error.get("type"), error.get("loc", ())
        message = {
            "missing": "此字段必须填写。", "string_too_short": "此字段不能为空。",
            "string_pattern_mismatch": "关联标识或校验值格式无效。",
            "extra_forbidden": "包含不支持的字段。", "literal_error": "请选择允许的值。",
            "json_invalid": "请求内容无法读取，请重新保存。",
        }.get(kind, "字段类型或格式无效，请检查此处。")
        # Constraints are numeric schema constants; never serialize arbitrary ctx.
        ctx = error.get("ctx") or {}
        for error_type, key, template in (
            ("string_too_long", "max_length", "文字最多允许{}个字符。"),
            ("too_long", "max_length", "最多允许{}项。"),
            ("too_short", "min_length", "至少需要{}项。"),
            ("less_than_equal", "le", "数值不能大于{}。"),
            ("greater_than_equal", "ge", "数值不能小于{}。"),
        ):
            if kind == error_type and type(ctx.get(key)) is int:
                if error_type == "too_long" and "work_experiences" in loc and loc[-1] == "content":
                    message = f"每条普通工作经历最多允许{ctx[key]}条正文。"
                else:
                    message = template.format(ctx[key])
        if kind == "value_error":
            known = {
                "Value error, invalid stable id": "条目标识格式无效，请重新添加此条目或重新导入。",
                "Value error, fact ids must be unique": "资料关联重复；每个条目和分组必须使用不同标识。",
                "Value error, content group must belong to its experience": "正文的所属分组不在本条经历中。",
                "Value error, content groups must retain source order": "正文分组顺序无效，请按当前分组顺序整理。",
                "Value error, standalone facts cannot reference experience groups": "独立栏目文字不能关联经历分组。",
                f"Value error, manual work content exceeds {MAX_MANUAL_WORK_ITEMS} items": f"每条普通工作经历最多允许{MAX_MANUAL_WORK_ITEMS}条正文。",
                f"Value error, header extra fields exceed {MAX_HEADER_EXTRA_FIELDS} items": f"基本信息中最多只能勾选 {MAX_HEADER_EXTRA_FIELDS} 项附加字段展示到简历抬头。",
                "Value error, presentation must reference text facts": "排版关联包含已不存在的文字，请重新载入或导入资料。",
                "Value error, presentation runs must be contiguous": "排版样式段必须连续且不能重叠。",
                "Value error, presentation runs must cover the bound text": "排版样式范围与关联文字长度不一致。",
                "Value error, section_order must be a permutation of all 6 resume sections": "简历模块顺序必须包含全部 6 个板块且不能重复。",
            }
            message = known.get(error.get("msg"), "资料关联或内容约束无效，请检查此处。")
            model_error = error.get("msg", "")
            if model_error in {
                "Value error, presentation must reference text facts",
                "Value error, presentation runs must cover the bound text",
            }:
                loc = (*loc, "presentation")
            # Model validators report the whole payload. Locate affected groups
            # using positions only, never source text or user-controlled IDs.
            payload = exc.body.get("payload", {}) if isinstance(exc.body, dict) else {}
            found = []
            if model_error == f"Value error, header extra fields exceed {MAX_HEADER_EXTRA_FIELDS} items":
                found.append(_fact_issue(("payload", "basic_info"), message))
            elif model_error in {
                "Value error, content group must belong to its experience",
                "Value error, content groups must retain source order",
                f"Value error, manual work content exceeds {MAX_MANUAL_WORK_ITEMS} items",
            }:
                for section in ("projects", "work_experiences"):
                    for index, parent in enumerate(payload.get(section, [])):
                        groups = {group["id"]: rank for rank, group in enumerate(parent.get("groups", []))}
                        ranks = [groups.get(item.get("group_id"), -1) for item in parent.get("content", [])]
                        if model_error.endswith("content group must belong to its experience"):
                            found.extend(_fact_issue(("payload", section, index, "content", child, "group_id"), message)
                                         for child, item in enumerate(parent.get("content", []))
                                         if item.get("group_id") is not None and item["group_id"] not in groups)
                        elif model_error.endswith("content groups must retain source order") and ranks != sorted(ranks):
                            found.append(_fact_issue(("payload", section, index, "content"), message))
                        elif model_error.endswith(f"manual work content exceeds {MAX_MANUAL_WORK_ITEMS} items") and section == "work_experiences" and len(parent.get("content", [])) > MAX_MANUAL_WORK_ITEMS:
                            found.append(_fact_issue(("payload", section, index, "content"), message))
            elif model_error == "Value error, standalone facts cannot reference experience groups":
                for section in ("summary", "education", "certificates", "skills"):
                    found.extend(_fact_issue(("payload", section, index, "group_id"), message)
                                 for index, item in enumerate(payload.get(section, [])) if item.get("group_id") is not None)
            elif model_error == "Value error, fact ids must be unique":
                seen = set()
                entries = []
                for section in ("basic_info", "summary", "education", "certificates", "skills", "projects", "work_experiences"):
                    for index, item in enumerate(payload.get(section, [])):
                        entries.append((("payload", section, index, "id"), item["id"]))
                        for children in ("content", "groups"):
                            entries.extend((("payload", section, index, children, child, "id"), value["id"])
                                           for child, value in enumerate(item.get(children, [])))
                for path, identifier in entries:
                    if identifier in seen:
                        found.append(_fact_issue(path, message))
                    seen.add(identifier)
            issues.extend(found or [_fact_issue(loc, message)])
        else:
            issues.append(_fact_issue(loc, message))
    capacity = any(error.get("type") in {"too_long", "less_than_equal"} for error in exc.errors())
    return JSONResponse(status_code=422, content={"error": {
        "code": "CAPACITY_EXCEEDED" if capacity else "VALIDATION_ERROR",
        "message": "事实资料未保存，请按下列位置修改后重试。", "issues": issues,
    }})


def selection_reference_response(exc: SelectionReferenceError):
    return JSONResponse(status_code=422, content={"error": {
        "code": "VALIDATION_ERROR", "message": "资料或选择未保存，请按下列位置修改后重试。",
        "issues": [_fact_issue(("selection", *exc.path), exc.reason)],
    }})


class PreferenceSaveRequest(StrictModel):
    expected_current_preference_version_id: str | None = None
    payload: JobPreferences


def preference_validation_response(exc: ValidationError):
    issues = []
    top_message = "求职偏好格式无效，请检查后重试。"
    for error in exc.errors():
        kind, loc = error.get("type"), error.get("loc", ())
        msg = error.get("msg", "")
        if kind == "value_error" and "salary min cannot exceed max" in msg:
            message = "最低月薪不能高于最高月薪。"
            top_message = "最低月薪不能高于最高月薪"
            loc = ("payload", "salary_min_k")
        elif loc[-1:] in {("salary_min_k",), ("salary_max_k",)} and kind in {"greater_than_equal", "less_than_equal", "int_type"}:
            message = "月薪选项须为 3K 到 50K，或选择不限。"
            top_message = "月薪选项须为 3K 到 50K，或选择不限。"
        elif kind == "value_error":
            message = "求职偏好包含空白或超长项。"
        else:
            message = "求职偏好字段格式无效。"
        issues.append(_fact_issue(loc, message))
    return JSONResponse(status_code=422, content={"error": {
        "code": "VALIDATION_ERROR", "message": top_message, "issues": issues,
    }})


class SelectionSaveRequest(StrictModel):
    expected_current_fact_version_id: str
    expected_current_selection_version_id: str | None = None
    payload: ResumeSelection


def service(request: Request):
    return request.app.state.profile_service


def import_review_response(preview: dict) -> dict:
    # Keep extraction/provenance and model output inside the import manager.
    return {key: preview[key] for key in (
        "preview_id", "filename", "facts", "unclassified", "warnings",
        "classification", "validation_error",
    ) if key in preview}


def fact_review_response(result: dict) -> dict:
    fact = result.get("facts")
    public_fact = None if fact is None else {key: fact[key] for key in (
        "id", "seq", "schema_version", "payload_sha256", "created_at", "payload",
    )}
    return {**result, "facts": public_fact}


@router.get("/current")
def current(request: Request):
    try:
        return fact_review_response(service(request).current())
    except StorageIntegrityError as exc:
        raise ApiProblem("STORAGE_FAILED", "本地资料完整性检查失败。", 500) from exc


@router.get("/history/{kind}/{version_id}")
def history(kind: Literal["facts", "preferences", "selections"], version_id: str, request: Request):
    if len(version_id) > 120 or "/" in version_id or "\\" in version_id:
        raise ApiProblem("VALIDATION_ERROR", "版本 ID 无效。")
    try:
        result = service(request).repository.history(kind, version_id)
    except StorageIntegrityError as exc:
        raise ApiProblem("STORAGE_FAILED", "历史版本完整性检查失败。", 500) from exc
    if result is None:
        raise ApiProblem("VALIDATION_ERROR", "未找到指定版本。", 404)
    return result


@router.post("/import-intents")
def import_intent(body: ImportIntentRequest, request: Request):
    try:
        return service(request).imports.create_intent(body.filename, body.size)
    except ImportFailure as exc:
        message = "仅支持 MD、DOCX 和文字型 PDF。" if exc.code == "IMPORT_UNSUPPORTED" else "文件超过 10 MiB 上限。"
        raise ApiProblem(exc.code, message) from exc


@router.post("/import-previews")
def import_preview(body: ImportPreviewRequest, request: Request):
    try:
        return import_review_response(service(request).imports.create_preview(body.intent_token, body.filename, body.content_base64, body.flow))
    except ImportFailure as exc:
        messages = {
            "IMPORT_UNSUPPORTED": "文件类型或扫描 PDF 不受支持；本阶段不提供 OCR。",
            "IMPORT_PARSE_FAILED": "文件解析失败，请换用文字型文件或手工编辑。",
            "IMPORT_PDF_ENCRYPTED": "PDF 已加密或需要密码，不能导入；请使用可直接读取的文字层 PDF。",
            "IMPORT_PDF_NO_TEXT": "未检测到可提取文字，该 PDF 可能是扫描件或图片版；当前不提供 OCR，请导出为可选中文字的 PDF 后重试，或直接手工录入。",
            "IMPORT_PDF_DAMAGED": "PDF 损坏或结构无法读取，请换用有效的文字型文件。",
            "IMPORT_CONFIRMATION_REQUIRED": "导入确认已失效，请重新选择文件并确认。",
            "CAPACITY_EXCEEDED": "文件、解压内容或已分类事实超过容量上限；未截断原文，请减少条目或手工整理后重新导入。",
        }
        raise ApiProblem(exc.code, messages.get(exc.code, "导入解析失败，请检查文件后重试。")) from exc


@router.post("/facts/preview")
def preview_facts(body: MasterPreviewRequest, request: Request):
    defaults_store = getattr(request.app.state, "resume_defaults_store", None)
    defaults = defaults_store.read() if defaults_store is not None else None
    effective_theme_id = body.theme_id or (defaults["theme_id"] if defaults is not None else DEFAULT_RESUME_THEME_ID)
    layout: dict[str, Any] | None = None
    if defaults is not None and (defaults.get("source") == "saved" or effective_theme_id != DEFAULT_RESUME_THEME_ID):
        layout = {
            "font_size_px": defaults["font_size_px"],
            "line_height": defaults["line_height"],
            "page_margin_mm": defaults["page_margin_mm"],
        }
    return {
        "html": render_master_preview_html(
            body.payload.model_dump(mode="json"),
            theme_id=effective_theme_id,
            layout=layout,
        ),
        "theme_id": effective_theme_id,
    }


@router.post("/facts")
def save_fact(body: FactSaveRequest, request: Request):
    try:
        return fact_review_response(service(request).save_fact(body.payload, body.expected_current_fact_version_id, body.selection, body.import_preview_id, body.handled_unclassified_sources, [item.model_dump() for item in body.unclassified_resolutions], body.review_confirmed))
    except VersionConflict as exc:
        raise ApiProblem("VERSION_CONFLICT", "当前资料已被更新，请刷新后再保存。", 409) from exc
    except SelectionReferenceError as exc:
        return selection_reference_response(exc)
    except ValueError as exc:
        raise ApiProblem("VALIDATION_ERROR", "资料或选择引用无效，请检查后重试。") from exc


@router.get("/import-model/config")
def import_model_config(request: Request):
    mode = request.app.state.adapter_mode
    return {"mode": mode, "real_model_authorized": mode == "production"}


@router.post("/import-model/classify")
def import_model_classify(body: ImportModelRequest, request: Request):
    from backend.model_provider import ModelProviderError
    if request.app.state.adapter_mode == "disabled":
        raise ApiProblem("MODEL_MODE_DISABLED", "导入归类模型已禁用。", 409)
    try:
        return import_review_response(service(request).imports.classify_preview(body.preview_id, body.send_resume_text_confirmed))
    except ModelProviderError as exc:
        raise ApiProblem(exc.code, "模型归类未成功，未保存事实，也不会自动重试。", 409) from None
    except (ValueError, ImportFailure) as exc:
        raise ApiProblem("IMPORT_MODEL_INVALID", "模型提取未成功；后台仍保留提取原文，未发布，也不会自动重试。", 409) from None


@router.post("/preferences")
async def save_preference(request: Request):
    try:
        raw = await request.json()
    except ValueError as exc:
        raise ApiProblem("VALIDATION_ERROR", "请求内容无法读取，请重新保存。") from exc
    try:
        body = PreferenceSaveRequest.model_validate(raw)
    except ValidationError as exc:
        return preference_validation_response(exc)
    try:
        return service(request).save_preference(body.payload, body.expected_current_preference_version_id)
    except VersionConflict as exc:
        raise ApiProblem("VERSION_CONFLICT", "求职偏好已被更新，请刷新后再保存。", 409) from exc


@router.post("/selection")
def save_selection(body: SelectionSaveRequest, request: Request):
    try:
        return service(request).save_selection(body.payload, body.expected_current_fact_version_id, body.expected_current_selection_version_id)
    except VersionConflict as exc:
        raise ApiProblem("VERSION_CONFLICT", "资料或简历选择已被更新，请刷新后再保存。", 409) from exc
    except SelectionReferenceError as exc:
        return selection_reference_response(exc)
    except (ValueError, StorageIntegrityError) as exc:
        raise ApiProblem("VALIDATION_ERROR", "简历选择包含无效引用或数量。") from exc
