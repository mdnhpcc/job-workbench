from __future__ import annotations

import json

import pytest

from backend.reviews.contract import validate_review_response
from backend.reviews.policy import project_review
from tests.support.review_fixtures import valid_response


def input_payload(bottom_lines: int = 1, bonus: int = 0) -> dict:
    return {
        "job": {"jd_text": "岗位明确双休，负责 Python API；非客户驻场。"},
        "candidate_facts": [{"id": "P1-1", "text": "完成 Python API 调试验收"}],
        "preferences": {
            "bottom_lines": [{"id": f"BL-{index}", "rule": "不接受驻场"} for index in range(bottom_lines)],
            "bonus_preferences": [{"id": f"BP-{index}", "rule": "双休优先"} for index in range(bonus)],
        },
    }


def policy(**changes) -> dict:
    return {
        "threshold": 75, "single_day_off_adjustment": -20, "double_day_off_adjustment": 0,
        "alternate_weekends_adjustment": 0, "full_insurance_housing_fund_adjustment": 0,
        "bonus_preference_points": 0, "bonus_preference_cap": 10,
        "aggregation_version": "deterministic-sum-v2", **changes,
    }


@pytest.mark.parametrize(
    "scores,schedule,insurance,changes,hit,expected,eligible",
    [
        ((33,21,13,10),"unknown","unknown",{},False,77,True),
        ((24,13,10,12),"unknown","unknown",{},False,59,False),
        ((35,20,10,10),"unknown","unknown",{},False,75,True),
        ((38,22,13,15),"single_day_off","unknown",{},False,68,True),
        ((36,20,12,5),"unknown","unknown",{"double_day_off_adjustment":8},False,73,False),
        ((34,19,11,12),"unknown","unknown",{},False,76,True),
        ((41,24,14,15),"unknown","full",{"full_insurance_housing_fund_adjustment":10},True,104,False),
        ((25,15,8,10),"unknown","unknown",{},False,58,False),
        ((45,25,15,15),"double_day_off","full",{"double_day_off_adjustment":10,"full_insurance_housing_fund_adjustment":10},False,120,True),
        ((4,3,2,3),"single_day_off","unknown",{},False,-8,False),
    ],
)
def test_confirmed_ten_contract_examples_are_schema_and_arithmetic_only(scores,schedule,insurance,changes,hit,expected,eligible):
    data = input_payload(1 if hit else 0)
    if schedule == "single_day_off":
        data["job"]["jd_text"] = data["job"]["jd_text"].replace("双休", "单休")
    if insurance == "full":
        data["job"]["jd_text"] += "；五险一金。"
    if hit:
        data["job"]["jd_text"] += "；长期驻客户现场。"
    payload = json.loads(valid_response(data, scores=scores, schedule=schedule))
    if schedule == "single_day_off":
        payload["benefits"]["work_schedule"]["basis"] = "JD：“单休”"
    payload["benefits"]["social_insurance_housing_fund"] = {"category": insurance, "basis": "JD未说明" if insurance == "unknown" else "JD：“五险一金”"}
    if hit:
        payload["bottom_line_checks"][0] = {"id": "BL-0", "status": "hit", "basis": "JD：“长期驻客户现场”"}
    validated = validate_review_response(json.dumps(payload, ensure_ascii=False), data)
    assert validated.valid
    projection = project_review(validated.normalized, policy(**changes))
    assert projection["final_score"] == expected
    assert projection["eligible"] is eligible


@pytest.mark.parametrize(
    "mutate,code",
    [
        (lambda value: value["scores"].pop("core_responsibility_match"), "INVALID_SCORE_CORE_RESPONSIBILITY_MATCH"),
        (lambda value: value["scores"].__setitem__("core_responsibility_match", 46), "INVALID_SCORE_CORE_RESPONSIBILITY_MATCH"),
        (lambda value: value["scores"].__setitem__("core_responsibility_match", True), "INVALID_SCORE_CORE_RESPONSIBILITY_MATCH"),
        (lambda value: value["scores"].__setitem__("core_responsibility_match", 2.5), "INVALID_SCORE_CORE_RESPONSIBILITY_MATCH"),
        (lambda value: value["bottom_line_checks"].clear(), "BOTTOM_LINE_IDS_INCOMPLETE"),
        (lambda value: value["bottom_line_checks"].append(dict(value["bottom_line_checks"][0])), "DUPLICATE_BOTTOM_LINE_ID"),
        (lambda value: value["bottom_line_checks"][0].__setitem__("id", "UNKNOWN"), "UNKNOWN_BOTTOM_LINE_ID"),
        (lambda value: value["bottom_line_checks"][0].__setitem__("basis", "JD：“从未出现的伪造引用”"), "INVALID_BOTTOM_LINE_BASIS"),
    ],
)
def test_core_contract_errors_require_correction(mutate, code):
    data = input_payload()
    value = json.loads(valid_response(data))
    mutate(value)
    result = validate_review_response(json.dumps(value, ensure_ascii=False), data)
    assert not result.valid and code in result.error_codes


def test_only_explicit_normalization_is_accepted_and_extra_fields_ignored():
    data = input_payload()
    value = json.loads(valid_response(data))
    value["scores"]["core_responsibility_match"] = "38"
    value["bottom_line_checks"][0]["status"] = "UNKNOWN"
    value["model_total"] = 999
    text = "```json\n" + json.dumps(value, ensure_ascii=False) + "\n```"
    result = validate_review_response(text, data)
    assert result.valid and result.normalized["base_score"] == 84 and "model_total" not in result.normalized


def test_duplicate_json_key_is_rejected_and_invalid_benefits_degrade_without_core_error():
    data = input_payload()
    assert validate_review_response('{"schema_version":"job-fit-review-v2","schema_version":"job-fit-review-v2"}', data).error_codes == ["DUPLICATE_JSON_KEY"]
    value = json.loads(valid_response(data))
    value["benefits"] = {
        "work_schedule": {"category": "double_day_off", "basis": "同时写单休和双休"},
        "social_insurance_housing_fund": {"category": "full", "basis": "转正后五险一金"},
    }
    result = validate_review_response(json.dumps(value, ensure_ascii=False), data)
    assert result.valid
    assert result.normalized["benefits"]["work_schedule"]["category"] == "unknown"
    assert result.normalized["benefits"]["social_insurance_housing_fund"]["category"] == "unknown"


def test_known_benefit_with_explicitly_unknown_basis_degrades_to_unknown():
    data = input_payload()
    value = json.loads(valid_response(data))
    value["benefits"]["work_schedule"] = {"category": "double_day_off", "basis": "JD无法确定"}
    result = validate_review_response(json.dumps(value, ensure_ascii=False), data)
    assert result.valid
    assert result.normalized["benefits"]["work_schedule"] == {"category": "unknown", "basis": "JD未说明"}


def test_bottom_line_hit_or_clear_with_unknown_basis_requires_correction():
    data = input_payload()
    for status in ("hit", "clear"):
        value = json.loads(valid_response(data))
        value["bottom_line_checks"][0] = {"id": "BL-0", "status": status, "basis": "JD未说明"}
        result = validate_review_response(json.dumps(value, ensure_ascii=False), data)
        assert not result.valid
        assert "BOTTOM_LINE_BASIS_CONTRADICTS_STATUS" in result.error_codes


@pytest.mark.parametrize(
    "jd,category",
    [
        ("该岗位写明单休，同时另一处写明双休。", "double_day_off"),
        ("该岗位仅说明非单休。", "double_day_off"),
    ],
)
def test_schedule_conflict_or_non_single_alone_degrades_to_unknown(jd, category):
    data = input_payload(0)
    data["job"]["jd_text"] = jd
    value = json.loads(valid_response(data, schedule=category))
    value["benefits"]["work_schedule"]["basis"] = "JD：“双休”" if "双休" in jd else "JD：“非单休”"
    result = validate_review_response(json.dumps(value, ensure_ascii=False), data)
    assert result.valid
    assert result.normalized["benefits"]["work_schedule"]["category"] == "unknown"


def test_candidate_facts_cannot_supply_or_conflict_with_jd_benefits():
    data = input_payload(0)
    data["job"]["jd_text"] = "岗位职责为 Python API，福利需面谈。"
    value = json.loads(valid_response(data))
    value["benefits"] = {
        "work_schedule": {"category": "double_day_off", "basis": "事实：“双休”"},
        "social_insurance_housing_fund": {"category": "full", "basis": "事实：“五险一金”"},
    }
    without_fact = validate_review_response(json.dumps(value, ensure_ascii=False), data)
    data["candidate_facts"].append({"id": "benefit-fact", "text": "上一份工作双休并有五险一金"})
    with_fact = validate_review_response(json.dumps(value, ensure_ascii=False), data)
    assert without_fact.valid and with_fact.valid
    assert without_fact.normalized["benefits"] == with_fact.normalized["benefits"]
    assert with_fact.normalized["benefits"] == {
        "work_schedule": {"category": "unknown", "basis": "JD未说明"},
        "social_insurance_housing_fund": {"category": "unknown", "basis": "JD未说明"},
    }


def test_explicit_negations_do_not_support_positive_or_inferred_benefits():
    data = input_payload(0)
    data["job"]["jd_text"] = "公司不保证双休，也不提供五险一金。"
    value = json.loads(valid_response(data))
    value["benefits"] = {
        "work_schedule": {"category": "double_day_off", "basis": "JD：“不保证双休”"},
        "social_insurance_housing_fund": {"category": "full", "basis": "JD：“不提供五险一金”"},
    }
    result = validate_review_response(json.dumps(value, ensure_ascii=False), data)
    assert result.valid
    assert result.normalized["benefits"]["work_schedule"]["category"] == "unknown"
    assert result.normalized["benefits"]["social_insurance_housing_fund"]["category"] == "unknown"

    value["benefits"]["social_insurance_housing_fund"]["category"] = "absent"
    absent = validate_review_response(json.dumps(value, ensure_ascii=False), data)
    assert absent.valid
    assert absent.normalized["benefits"]["social_insurance_housing_fund"]["category"] == "unknown"


def test_double_negation_is_not_removed_by_naive_negative_substring_check():
    data = input_payload(0)
    data["job"]["jd_text"] = "公司并非不提供五险一金。"
    value = json.loads(valid_response(data, schedule="unknown"))
    value["benefits"]["social_insurance_housing_fund"] = {"category": "full", "basis": "JD：“并非不提供五险一金”"}
    result = validate_review_response(json.dumps(value, ensure_ascii=False), data)
    assert result.valid
    assert result.normalized["benefits"]["social_insurance_housing_fund"]["category"] == "full"


def test_model_match_score_threshold_eligibility_and_policy_schema_bounds():
    from pydantic import ValidationError
    from backend.reviews.schemas import SavePolicyRequest

    # Valid bounds 0..100
    low = SavePolicyRequest(
        expected_policy_id="p1",
        threshold=0,
        single_day_off_adjustment=-20,
        double_day_off_adjustment=0,
        alternate_weekends_adjustment=0,
        full_insurance_housing_fund_adjustment=0,
    )
    high = SavePolicyRequest(
        expected_policy_id="p1",
        threshold=100,
        single_day_off_adjustment=-20,
        double_day_off_adjustment=0,
        alternate_weekends_adjustment=0,
        full_insurance_housing_fund_adjustment=0,
    )
    assert low.threshold == 0 and high.threshold == 100

    for bad_threshold in (-1, -20, 101, 120):
        with pytest.raises(ValidationError):
            SavePolicyRequest(
                expected_policy_id="p1",
                threshold=bad_threshold,
                single_day_off_adjustment=-20,
                double_day_off_adjustment=0,
                alternate_weekends_adjustment=0,
                full_insurance_housing_fund_adjustment=0,
            )

    # Low base_score (72) boosted by welfare/bonus (+15 -> final_score=87) MUST remain ineligible at threshold=75.
    low_base_review = {
        "decision_type": "full",
        "base_score": 72,
        "bottom_line_checks": [],
        "bonus_checks": [{"id": "BP-1", "status": "match", "basis": "JD：“Python”"}],
        "benefits": {
            "work_schedule": {"category": "double_day_off", "basis": "JD：“双休”"},
            "social_insurance_housing_fund": {"category": "unknown", "basis": "JD未说明"},
        },
    }
    low_proj = project_review(
        low_base_review,
        policy(threshold=75, double_day_off_adjustment=10, bonus_preference_points=5, bonus_preference_cap=10),
    )
    assert low_proj["base_score"] == 72
    assert low_proj["final_score"] == 87
    assert low_proj["eligible"] is False

    # High base_score (80) penalized by single_day_off (-20 -> final_score=60) MUST remain eligible at threshold=75.
    high_base_review = {
        "decision_type": "full",
        "base_score": 80,
        "bottom_line_checks": [],
        "bonus_checks": [],
        "benefits": {
            "work_schedule": {"category": "single_day_off", "basis": "JD：“单休”"},
            "social_insurance_housing_fund": {"category": "unknown", "basis": "JD未说明"},
        },
    }
    high_proj = project_review(high_base_review, policy(threshold=75, single_day_off_adjustment=-20))
    assert high_proj["base_score"] == 80
    assert high_proj["final_score"] == 60
    assert high_proj["eligible"] is True

    # Bottom line hit still excludes even when base_score >= threshold.
    hit_review = {
        **high_base_review,
        "bottom_line_checks": [{"id": "BL-0", "status": "hit", "basis": "JD：“单休”"}],
    }
    assert project_review(hit_review, policy(threshold=75))["eligible"] is False


def test_explicit_alternate_weekends_and_conditional_insurance_remain_supported():
    data = input_payload(0)
    data["job"]["jd_text"] = "实行单双休交替；转正后缴纳五险。"
    value = json.loads(valid_response(data, schedule="unknown"))
    value["benefits"] = {
        "work_schedule": {"category": "alternate_weekends", "basis": "JD：“单双休交替”"},
        "social_insurance_housing_fund": {"category": "conditional", "basis": "JD：“转正后缴纳五险”"},
    }
    result = validate_review_response(json.dumps(value, ensure_ascii=False), data)
    assert result.valid
    assert result.normalized["benefits"]["work_schedule"]["category"] == "alternate_weekends"
    assert result.normalized["benefits"]["social_insurance_housing_fund"]["category"] == "conditional"


def test_jd_hard_gaps_and_extracted_meta_validation_in_full_and_strict_early_exit():
    data = input_payload(0)
    # 1. Valid jd_hard_gaps (dedup preserving order) + extracted_* (trimmed, empty -> None)
    value = json.loads(valid_response(data))
    value["jd_hard_gaps"] = ["  K8s 生产经验 ", "高并发调优", "K8s 生产经验"]
    value["extracted_company"] = "  虚构星海科技  "
    value["extracted_title"] = " Python 后端工程师 "
    value["extracted_salary"] = "  "
    value["extracted_city"] = None
    ok = validate_review_response(json.dumps(value, ensure_ascii=False), data)
    assert ok.valid
    assert ok.normalized["jd_hard_gaps"] == ["K8s 生产经验", "高并发调优"]
    assert ok.normalized["extracted_company"] == "虚构星海科技"
    assert ok.normalized["extracted_title"] == "Python 后端工程师"
    assert ok.normalized["extracted_salary"] is None
    assert ok.normalized["extracted_city"] is None

    # 2. Invalid jd_hard_gaps cases
    for bad_gaps in ("not-a-list", None, ["a", "b", "c", "d"], [123], ["   "], ["x" * 33]):
        bad = json.loads(valid_response(data))
        bad["jd_hard_gaps"] = bad_gaps
        res = validate_review_response(json.dumps(bad, ensure_ascii=False), data)
        assert not res.valid and "INVALID_JD_HARD_GAPS" in res.error_codes

    # 3. Invalid extracted_* cases
    for field in ("extracted_company", "extracted_title", "extracted_salary", "extracted_city"):
        expected_code = f"INVALID_{field.upper()}"
        for bad_val in (True, 123, ["a"], {"a": 1}, "字" * 81):
            bad = json.loads(valid_response(data))
            bad[field] = bad_val
            res = validate_review_response(json.dumps(bad, ensure_ascii=False), data)
            assert not res.valid and expected_code in res.error_codes

    # 4. early_exit strictly rejects jd_hard_gaps and extracted_* even when empty/null
    for extra_key, extra_val in (
        ("jd_hard_gaps", []),
        ("jd_hard_gaps", ["缺少经验"]),
        ("extracted_company", None),
        ("extracted_title", "后端"),
        ("extracted_salary", None),
        ("extracted_city", "深圳"),
    ):
        early = {
            "schema_version": "job-fit-review-v2",
            "decision_type": "early_exit",
            "early_exit_type": "empty_jd",
            "early_exit_reason": "缺少职责与要求。",
            extra_key: extra_val,
        }
        res = validate_review_response(json.dumps(early, ensure_ascii=False), data)
        assert not res.valid and "EARLY_EXIT_FORBIDDEN_FIELDS" in res.error_codes
