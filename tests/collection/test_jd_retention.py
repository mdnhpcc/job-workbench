from __future__ import annotations

import json

import pytest

from backend.preparation.redaction import RedactionFailure, redact_text, validate_shared_payload
from backend.preparation.service import PreparationService


def test_long_jd_json_arrays_retain_substantive_text():
    duty = "负责接口开发、数据库设计和业务模块联调，记录故障原因并验证修复结果。"
    requirement = "具备服务端开发经验，能够阅读技术文档，完成代码测试和部署验证。"
    raw = "岗位职责\n" + "\n".join([duty] * 20) + "\n任职要求\n" + "\n".join([requirement] * 20) + "\n福利待遇\n大小周，入职购买五险。"
    payload_json, _, _, _ = PreparationService._build(raw, {
        "stable_job_id": "synthetic-retention", "url": "", "title": "合成开发岗位",
        "city": "合成城市", "salary": "面议", "experience": "不限", "education": "不限",
        "employment_type": "", "company": "合成公司",
    })
    payload = json.loads(payload_json)
    assert payload["duties"] == [duty] * 20
    assert payload["requirements"] == [requirement] * 20
    assert payload["benefits"] == ["大小周，入职购买五险。"]
    assert len(payload["evidence"]) == 41


def test_ordinary_bracketed_job_text_is_not_a_redaction_placeholder():
    raw = "[负责业务接口设计、数据库开发、测试验证与交付文档维护，定位运行异常并复核处理结果。]"
    assert redact_text(raw) == raw


@pytest.mark.parametrize("placeholder", ["[已脱敏联系方式]", "[已脱敏邮箱]", "[已脱敏地址]", "[已脱敏公司]"])
def test_redaction_placeholders_do_not_count_as_retained_content(placeholder):
    raw = "岗位工程职责与开发要求说明" * 60
    payload = json.dumps({"duties": [placeholder * 200]}, ensure_ascii=False)
    with pytest.raises(RedactionFailure, match="REDACTION_RETENTION_FAILED"):
        validate_shared_payload(raw, payload)


def test_privacy_and_html_checks_still_fail_closed():
    raw = "负责业务开发和测试验证，维护接口文档并定位运行异常。" * 10
    for unsafe in ("13800138000", "fixture@example.test", "<script>unsafe</script>"):
        payload = json.dumps({"duties": [raw, unsafe]}, ensure_ascii=False)
        with pytest.raises(RedactionFailure, match="PRIVACY_REMAINS"):
            validate_shared_payload(raw, payload)


def test_insufficient_content_still_fails_closed():
    with pytest.raises(RedactionFailure, match="REDACTION_RETENTION_FAILED"):
        redact_text("短内容")
    with pytest.raises(RedactionFailure, match="REDACTION_RETENTION_FAILED"):
        validate_shared_payload("短内容", "短内容")
