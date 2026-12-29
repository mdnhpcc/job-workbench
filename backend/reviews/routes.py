from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Query, Request

from backend.local_security import ApiProblem
from backend.materials.interview_records import interview_counts_for_jobs
from backend.platforms import validate_platform
from backend.reviews.repository import (
    ActiveReviewBatch,
    NoExecutableReviewItems,
    ReviewIntegrityError,
    ReviewVersionConflict,
)
from backend.reviews.schemas import CreateReviewBatchRequest, SavePolicyRequest
from backend.reviews.service import ReviewExecutionActive
from backend.sending.schemas import FollowupStatus


router = APIRouter(prefix="/api/reviews", tags=["reviews"])


def service(request: Request):
    return request.app.state.review_service


@router.get("/config")
def config(request: Request) -> dict:
    mode = request.app.state.adapter_mode
    return {
        "mode": mode,
        "real_model_authorized": mode == "production",
        "message": "正式模型模式：请求将使用本地保存的 Key。" if mode == "production" else ("本地虚构夹具模式。" if mode == "fixture" else "模型适配器已禁用。"),
        "max_batch_size": 50,
        "max_concurrency": 5,
    }


@router.get("/candidates")
def candidates(request: Request, search: str = Query(default="", max_length=160), limit: int = Query(default=50, ge=1, le=50), include_screened: bool = False, filter_by_salary: bool = False) -> list[dict]:
    try:
        return service(request).repository.candidate_jobs(search=search, limit=limit, unscreened_only=not include_screened, filter_by_salary=filter_by_salary)
    except ReviewIntegrityError as exc:
        raise ApiProblem("REVIEW_INPUT_INVALID", "岗位准备或版本完整性检查失败。", 409) from exc


@router.post("/batches")
def create_batch(body: CreateReviewBatchRequest, request: Request) -> dict:
    mode = request.app.state.adapter_mode
    if mode == "disabled":
        raise ApiProblem("MODEL_MODE_DISABLED", "模型适配器已禁用。", 409)
    if body.mode != ("production" if mode == "production" else "fake"):
        raise ApiProblem("MODEL_MODE_MISMATCH", "请求模式与当前运行模式不一致。", 409)
    if mode == "production" and not request.app.state.key_store.status()["configured"]:
        raise ApiProblem("MODEL_KEY_UNAVAILABLE", "请先在本地保存模型 Key。", 409)
    try:
        return service(request).create_batch(
            mode="production" if mode == "production" else "fake",
            job_ids=body.job_ids,
            quantity=body.quantity,
            search=body.search,
            filter_by_salary=body.filter_by_salary,
            reasoning_effort=body.reasoning_effort,
            auto_generate_greetings=body.auto_generate_greetings,
        )
    except ActiveReviewBatch as exc:
        raise ApiProblem("ACTIVE_REVIEW_BATCH_EXISTS", "已有活动精筛批次，请等待完成。", 409) from exc
    except NoExecutableReviewItems as exc:
        code = str(exc) or "NO_EXECUTABLE_REVIEW_ITEMS"
        if code == "PROFILE_AND_PREFERENCES_REQUIRED":
            raise ApiProblem("PROFILE_AND_PREFERENCES_REQUIRED", "请先在「候选人资料」中保存事实资料和求职偏好，再启动精筛。", 409) from exc
        if code == "JOB_NOT_CURRENTLY_REVIEWABLE":
            raise ApiProblem("JOB_NOT_CURRENTLY_REVIEWABLE", "所选岗位当前不可精筛，请刷新后重试。", 409) from exc
        raise ApiProblem("NO_EXECUTABLE_REVIEW_ITEMS", "当前筛选条件下没有可执行的待精筛岗位。", 409) from exc
    except ReviewIntegrityError as exc:
        raise ApiProblem("REVIEW_INPUT_INVALID", "精筛输入版本或缓存无效。", 409) from exc
    except ValueError as exc:
        code = str(exc)
        message = "本阶段只允许本任务虚构岗位的本地模拟精筛。" if code in {"REAL_MODEL_NOT_AUTHORIZED", "FAKE_REVIEW_FIXTURE_REQUIRED"} else "请选择 1 至 50 个不重复岗位。"
        raise ApiProblem(code or "VALIDATION_ERROR", message, 409) from exc


@router.get("/batches/current")
def current_batch(request: Request) -> dict | None:
    return service(request).repository.current_batch()


@router.get("/batches/{batch_id}")
def get_batch(batch_id: str, request: Request) -> dict:
    try:
        return service(request).repository.batch(batch_id)
    except KeyError as exc:
        raise ApiProblem("REVIEW_BATCH_NOT_FOUND", "精筛批次不存在。", 404) from exc


@router.post("/batches/{batch_id}/run")
def run_batch(batch_id: str, request: Request) -> dict:
    try:
        return service(request).run(batch_id)
    except ReviewExecutionActive as exc:
        raise ApiProblem("REVIEW_EXECUTION_ACTIVE", "已有精筛执行正在运行。", 409) from exc
    except (ValueError, KeyError) as exc:
        raise ApiProblem("REVIEW_BATCH_NOT_RUNNABLE", "当前批次不能重复启动。", 409) from exc


@router.get("/records")
def records(request: Request, page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=50)) -> dict:
    return service(request).repository.review_records(page=page, page_size=page_size)


@router.get("/items/{item_id}")
def item_detail(item_id: int, request: Request) -> dict:
    try:
        detail = service(request).repository.item_detail(item_id)
        frozen = detail["frozen_input"]
        preferences = frozen.get("preferences", {})
        bottom_rules = {item["id"]: item["rule"] for item in preferences.get("bottom_lines", [])}
        bonus_rules = {item["id"]: item["rule"] for item in preferences.get("bonus_preferences", [])}
        job_data = frozen.get("job", {})
        job_meta = frozen.get("job_meta", {})
        section_labels = {
            "basic_info": "基本信息", "summary": "个人总结", "education": "教育经历", "certificates": "证书", "skills": "技能",
            "projects": "项目经历", "projects_content": "项目正文", "work_experiences": "工作经历", "work_experiences_content": "工作正文",
        }
        result = {
            "id": detail["id"], "status": detail["status"], "created_at": detail["created_at"],
            "finished_at": detail["finished_at"],
            "input_summary": {
                "job": {
                    "title": job_data.get("title", ""),
                    "company": job_data.get("company", ""),
                    "city": job_meta.get("city", ""),
                    "salary": job_meta.get("salary", ""),
                    "employment_type": job_data.get("employment_type", ""),
                    "jd_text": job_data.get("jd_text", ""),
                },
                "candidate_facts": [{"section": section_labels.get(item.get("kind"), "事实资料"),
                    "text": ((item.get("parent_context", "") + "：") if item.get("parent_context") else "") + item.get("text", "")}
                    for item in frozen.get("candidate_facts", [])],
                "preferences": {
                    "target_directions": preferences.get("target_directions", []),
                    "target_core_work": preferences.get("target_core_work", ""),
                    "excluded_work": preferences.get("excluded_work", ""),
                    "priorities": list(bonus_rules.values()),
                    "bottom_lines": list(bottom_rules.values()),
                },
                "switches": frozen.get("switches", {}),
            },
        }
        if detail.get("review"):
            review = detail["review"]
            if review.get("decision_type") == "early_exit":
                result["review"] = {
                    "decision_type": "early_exit",
                    "early_exit_type": review.get("early_exit_type", ""),
                    "early_exit_reason": review.get("early_exit_reason", ""),
                }
            else:
                result["review"] = {
                    "decision_type": "full",
                    **{key: review[key] for key in ("role_summary", "scores", "base_score", "primary_reason", "benefits")},
                    "jd_hard_gaps": list(review.get("jd_hard_gaps") or []),
                    "bottom_line_checks": [
                        {"rule": bottom_rules.get(item["id"], "历史底线条款（未提供正文）"), "status": item["status"], "basis": item["basis"]}
                        for item in review.get("bottom_line_checks", [])
                    ],
                    "bonus_checks": [
                        {"rule": bonus_rules.get(item["id"], "加分偏好（未提供正文）"), "status": item["status"], "basis": item["basis"]}
                        for item in review.get("bonus_checks", [])
                    ],
                }
            result["historical_projection"] = detail["historical_projection"]
            result["completion_policy"] = {
                key: value
                for key, value in detail["completion_policy"].items()
                if key in {
                    "threshold",
                    "single_day_off_adjustment",
                    "double_day_off_adjustment",
                    "alternate_weekends_adjustment",
                    "full_insurance_housing_fund_adjustment",
                    "bonus_preference_points",
                    "bonus_preference_cap",
                }
            }
        return result
    except KeyError as exc:
        raise ApiProblem("REVIEW_ITEM_NOT_FOUND", "精筛记录不存在。", 404) from exc
    except ReviewIntegrityError as exc:
        raise ApiProblem("REVIEW_INPUT_INVALID", "精筛历史完整性检查失败。", 409) from exc


@router.get("/board")
def board(
    request: Request,
    search: str = Query(default="", max_length=160),
    sort: str = Query(default="score", pattern="^(score|base_score|recent|status_updated)$"),
    status: FollowupStatus | Literal["early_exit"] = Query(default="pending_contact"),
    platform: str = Query(default="", max_length=32),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
) -> dict:
    raw_platform = platform.strip().lower()
    if raw_platform in {"", "all"}:
        normalized_platform = ""
    else:
        try:
            normalized_platform = validate_platform(raw_platform)
        except ValueError as exc:
            raise ApiProblem("INVALID_PLATFORM", "来源平台不受支持。", 422) from exc
    result = service(request).repository.board(
        search=search,
        sort=sort,
        page=page,
        page_size=page_size,
        status=status,
        platform=normalized_platform,
    )
    items = result.get("items") or []
    db_path = getattr(service(request).repository, "path", None)
    if items:
        counts = (
            interview_counts_for_jobs(db_path, [int(item["job_id"]) for item in items if "job_id" in item])
            if db_path is not None
            else {}
        )
        for item in items:
            if "job_id" in item:
                item["interview_record_count"] = counts.get(int(item["job_id"]), 0)
    return result


@router.get("/policy")
def policy(request: Request) -> dict:
    return service(request).repository.policy_state()


@router.post("/policy")
def save_policy(body: SavePolicyRequest, request: Request) -> dict:
    try:
        return service(request).repository.save_policy(body.expected_policy_id, body.model_dump(exclude={"expected_policy_id"}, mode="json"))
    except ReviewVersionConflict as exc:
        raise ApiProblem("POLICY_VERSION_CONFLICT", "评分政策已更新，请刷新后再保存。", 409) from exc
