from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Protocol

from backend.model_provider import DeepSeekJSONProvider, ModelProviderError, invoke_provider
from backend.platforms import is_offline_fixture_job, is_placeholder_company, is_placeholder_title
from backend.reviews.input_builder import canonical_json
from backend.reviews.prompts import PROMPT_READABLE_VERSION


@dataclass(frozen=True)
class ReviewRequest:
    system_prompt: str
    user_prompt: str
    review_input: dict[str, Any]
    correction_prompt: str | None = None
    reasoning_effort: str = "high"
    thinking_enabled: bool = True
    prompt_version: str = PROMPT_READABLE_VERSION
    flags: dict[str, Any] | None = None
    ref_id: str = ""
    attempt: int = 1
    ingest_mode: str = ""


class ReviewInvocationError(RuntimeError):
    def __init__(
        self,
        code: str,
        *,
        stop_batch: bool = False,
        retryable: bool = False,
        error_category: str = "systemic",
    ):
        super().__init__(code)
        self.code = code
        self.stop_batch = stop_batch
        self.retryable = retryable
        self.error_category = error_category


class Reviewer(Protocol):
    def review(self, request: ReviewRequest) -> str: ...


class RealReviewerDisabled:
    def review(self, request: ReviewRequest) -> str:
        raise ReviewInvocationError("REAL_MODEL_NOT_AUTHORIZED", stop_batch=True, retryable=False, error_category="systemic")


class DeepSeekReviewer:
    def __init__(self, provider: DeepSeekJSONProvider):
        self.provider = provider

    def review(self, request: ReviewRequest) -> str:
        effort = "low" if request.correction_prompt is not None else request.reasoning_effort
        ref_id = request.ref_id or str(request.review_input.get("job_ref", ""))
        try:
            return invoke_provider(
                self.provider,
                request.system_prompt,
                request.user_prompt,
                request.correction_prompt,
                reasoning_effort=effort,
                thinking_enabled=request.thinking_enabled,
                stage="review",
                prompt_version=request.prompt_version,
                flags=request.flags,
                ref_id=ref_id,
                attempt=request.attempt,
            )
        except ModelProviderError as exc:
            raise ReviewInvocationError(
                exc.code,
                stop_batch=exc.stop_batch,
                retryable=exc.retryable,
                error_category=exc.error_category,
            ) from None


class FixtureReviewer:
    """Deterministic offline reviewer for task-owned synthetic fixture jobs only."""

    @staticmethod
    def _extract_label(jd: str, labels: tuple[str, ...]) -> str | None:
        pattern = r"(?:^|\n)\s*(?:" + "|".join(labels) + r")\s*[：:]\s*([^\n]+)"
        match = re.search(pattern, jd)
        if not match:
            return None
        cleaned = match.group(1).strip()
        return cleaned[:80] if cleaned else None

    def review(self, request: ReviewRequest) -> str:
        from backend.reviews.prompts import OUTPUT_SCHEMA_VERSION

        data = request.review_input
        job_ref = str(data["job_ref"])
        company = str(data["job"].get("company", ""))
        title = str(data["job"]["title"])
        jd = str(data["job"]["jd_text"])
        if not is_offline_fixture_job(
            job_ref=job_ref,
            company=company,
            jd_text=jd,
            ingest_mode=request.ingest_mode,
        ):
            raise ReviewInvocationError("FAKE_REVIEW_FIXTURE_REQUIRED", stop_batch=True)
        if "空壳JD测试" in jd or "极简空壳" in jd:
            return canonical_json(
                {
                    "schema_version": OUTPUT_SCHEMA_VERSION,
                    "decision_type": "early_exit",
                    "early_exit_type": "empty_jd",
                    "early_exit_reason": "仅剩空泛表述，缺少具体工作职责与可核验任职要求。",
                }
            )
        if "非目标方向测试" in jd:
            return canonical_json(
                {
                    "schema_version": OUTPUT_SCHEMA_VERSION,
                    "decision_type": "early_exit",
                    "early_exit_type": "non_target_direction",
                    "early_exit_reason": "岗位真实主责与目标后端工程方向明显偏离。",
                }
            )
        if "平台" in title:
            scores = [32, 18, 12, 11]
            role_summary = "负责平台工程接口搭建与自动化验证"
            reason = "虚构资料中的后端服务与测试实践覆盖部分岗位职责，但大型平台架构及基础设施工程深度仍存在一定缺口。"
            jd_hard_gaps = ["大型平台架构经验"]
        else:
            scores = [38, 21, 13, 12]
            role_summary = "负责 Python 后端接口开发与调试验收"
            reason = "虚构资料中的 Python API 与 SQLite 独立调试验收经历直接匹配核心职责；需注意核实高并发场景实战深度。"
            jd_hard_gaps = ["高并发线上治理经验"]
        if "Kubernetes" in jd or "K8s" in jd:
            jd_hard_gaps = [*jd_hard_gaps, "Kubernetes 容器编排"][:3]

        job_meta = data.get("job_meta") if isinstance(data.get("job_meta"), dict) else {}
        meta_city = str(job_meta.get("city") or "").strip()
        meta_salary = str(job_meta.get("salary") or "").strip()
        extracted_company = (
            self._extract_label(jd, ("公司", "公司名称", "企业"))
            if is_placeholder_company(company)
            else None
        )
        extracted_title = (
            self._extract_label(jd, ("岗位", "职位", "岗位名称", "职位名称"))
            if is_placeholder_title(title)
            else None
        )
        extracted_city = (
            self._extract_label(jd, ("城市", "工作城市", "地点", "工作地点"))
            if (not meta_city or meta_city.lower() == "unknown")
            else None
        )
        extracted_salary = (
            self._extract_label(jd, ("薪资", "薪资范围", "月薪", "薪酬"))
            if (not meta_salary or meta_salary.lower() == "unknown")
            else None
        )

        checks = [{"id": item["id"], "status": "unknown", "basis": "JD未说明"} for item in data["preferences"].get("bottom_lines", [])]
        bonus_checks = []
        for item in data["preferences"].get("bonus_preferences", []):
            rule = str(item.get("rule") or "")
            if "双休" in rule and "双休" in jd:
                bonus_checks.append({"id": item["id"], "status": "match", "basis": "JD：“双休”"})
            elif ("后端" in rule or "工具" in rule) and "Python" in jd:
                bonus_checks.append({"id": item["id"], "status": "match", "basis": "JD：“Python”"})
            else:
                bonus_checks.append({"id": item["id"], "status": "unknown", "basis": "JD未说明"})
        schedule = "double_day_off" if "双休" in jd else "unknown"
        schedule_basis = "JD：“双休”" if schedule == "double_day_off" else "JD未说明"
        insurance = "full" if "五险一金" in jd else "unknown"
        insurance_basis = "JD：“五险一金”" if insurance == "full" else "JD未说明"
        result = {
            "schema_version": OUTPUT_SCHEMA_VERSION,
            "decision_type": "full",
            "role_summary": role_summary,
            "scores": dict(
                zip(
                    ("core_responsibility_match", "transferable_capability", "hard_requirements_match", "tools_industry_match"),
                    scores,
                )
            ),
            "primary_reason": reason,
            "jd_hard_gaps": jd_hard_gaps,
            "extracted_company": extracted_company,
            "extracted_title": extracted_title,
            "extracted_salary": extracted_salary,
            "extracted_city": extracted_city,
            "bottom_line_checks": checks,
            "bonus_checks": bonus_checks,
            "benefits": {
                "work_schedule": {"category": schedule, "basis": schedule_basis},
                "social_insurance_housing_fund": {"category": insurance, "basis": insurance_basis},
            },
        }
        return canonical_json(result)

