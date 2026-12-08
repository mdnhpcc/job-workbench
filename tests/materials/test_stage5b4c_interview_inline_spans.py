from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from backend.materials.interview import _VisibleResumeText, _hidden_css_classes, prepare_interview
from backend.materials.presentation import COLORS, FACES, markup as v2_markup
from backend.materials.renderer import build_resume_markup
from backend.materials.repository import MaterialIntegrityError
from tests.materials.test_interview import TEMPLATES, _replace_html, _resume
from tests.support.material_fixtures import stage5_database


def _extract_visible(html: str, emphasis: frozenset[str] = frozenset()) -> str:
    hidden_classes = _hidden_css_classes(html) if not emphasis else set()
    parser = _VisibleResumeText(hidden_classes, emphasis)
    parser.feed(html)
    lines = [re.sub(r"\s+", " ", part).strip() for part in "".join(parser.parts).splitlines()]
    return "\n".join(line for line in lines if line)


def test_inline_spans_for_numbers_and_english_stay_continuous_on_same_line():
    emphasis = frozenset(
        f"font-family:{alias};font-weight:{weight};font-style:{style};color:{color}"
        for alias, _, weight, style in FACES.values()
        for color in COLORS
    )
    arial = "font-family:vm-arial;font-weight:400;font-style:normal;color:#222222"
    yahei = "font-family:vm-yahei;font-weight:400;font-style:normal;color:#222222"
    html = (
        "<html><body><section><h2>项目经历</h2><ul>"
        f'<li><span style="{yahei}">主导</span>'
        f'<span style="{arial}">4</span>'
        f'<span style="{yahei}">个核心模块重构，采用</span>'
        f'<span style="{arial}">Vue</span>'
        f'<span style="{yahei}">与</span>'
        f'<span style="{arial}">Spring Boot</span>'
        f'<span style="{yahei}">完成</span>'
        f'<span style="{arial}">OK/NG</span>'
        f'<span style="{yahei}">自动质检</span></li>'
        "</ul></section></body></html>"
    )
    visible = _extract_visible(html, emphasis=emphasis)
    assert "主导4个核心模块重构，采用Vue与Spring Boot完成OK/NG自动质检" in visible
    assert "\n4\n" not in visible
    assert "\nVue\n" not in visible
    assert "\nSpring Boot\n" not in visible
    assert "\nOK/NG\n" not in visible


def test_visual_master_and_standard_structured_spans_keep_clean_separation():
    emphasis = frozenset(
        f"font-family:{alias};font-weight:{weight};font-style:{style};color:{color}"
        for alias, _, weight, style in FACES.values()
        for color in COLORS
    )
    bullet_text = "管理 4 个平台模块，使用 Vue 与 Spring Boot 实现 OK/NG 判定。"
    runs = [
        {"start": 0, "end": 3, "font": "MicrosoftYaHei", "color": "#222222"},
        {"start": 3, "end": 4, "font": "ArialMT", "color": "#222222"},
        {"start": 4, "end": 13, "font": "MicrosoftYaHei", "color": "#222222"},
        {"start": 13, "end": 16, "font": "ArialMT", "color": "#1f4e79"},
        {"start": 16, "end": 19, "font": "MicrosoftYaHei", "color": "#222222"},
        {"start": 19, "end": 30, "font": "ArialMT", "color": "#1f4e79"},
        {"start": 30, "end": 34, "font": "MicrosoftYaHei", "color": "#222222"},
        {"start": 34, "end": 39, "font": "ArialMT", "color": "#222222"},
        {"start": 39, "end": len(bullet_text), "font": "MicrosoftYaHei", "color": "#222222"},
    ]
    v2_content = {
        "basic_info": [
            {"id": "b1", "label": "姓名", "text": "虚构候选人"},
            {"id": "b2", "label": "手机", "text": "13800000000"},
            {"id": "b3", "label": "邮箱", "text": "demo@example.invalid"},
            {"id": "b4", "label": "城市", "text": "深圳", "show_in_header": True},
            {"id": "b5", "label": "年限", "text": "5年", "show_in_header": True},
        ],
        "summary": [],
        "skills": [],
        "work_experiences": [
            {
                "id": "w1",
                "company": "虚构科技有限公司",
                "position": "全栈工程师",
                "time": "2022.03 - 2025.06",
                "content": [{"id": "c1", "text": bullet_text}],
            }
        ],
        "projects": [],
        "education": [{"id": "e1", "text": "虚构大学 | 计算机科学 | 本科 | 2018-2022"}],
        "certificates": [{"id": "cert1", "text": "英语 CET-6，PMP 项目管理"}],
        "presentation": {
            "c1": {"text_sha256": hashlib.sha256(bullet_text.encode()).hexdigest(), "runs": runs},
        },
    }
    v2_html = f"<html><body>{v2_markup(v2_content)}</body></html>"
    v2_text = _extract_visible(v2_html, emphasis=emphasis)
    assert bullet_text in v2_text
    assert "手机：13800000000 邮箱：demo@example.invalid" in v2_text
    assert "城市：深圳 年限：5年" in v2_text
    assert "全栈工程师 2022.03 - 2025.06" in v2_text
    assert "英语 CET-6\nPMP 项目管理" in v2_text

    # Standard template (.contact-details > span, .education-head span, .certificate)
    std_content = {
        "basic_info": [
            {"id": "b1", "label": "姓名", "text": "虚构候选人"},
            {"id": "b2", "label": "电话", "text": "13800000000"},
            {"id": "b3", "label": "邮箱", "text": "demo@example.invalid"},
        ],
        "summary": [],
        "skills": [],
        "work_experiences": [],
        "projects": [],
        "education": [{"id": "e1", "text": "虚构大学   2018-2022\n计算机科学 本科"}],
        "certificates": [
            {"id": "cert1", "text": "CET-6"},
            {"id": "cert2", "text": "软考高级"},
        ],
    }
    std_html = f"<html><body>{build_resume_markup(std_content)}</body></html>"
    std_text = _extract_visible(std_html)
    assert "电话：13800000000 邮箱：demo@example.invalid" in std_text
    assert "虚构大学 2018-2022" in std_text
    assert "CET-6\n软考高级" in std_text


@pytest.mark.parametrize(
    "hidden_markup",
    [
        '<span style="display:none">秘密隐藏文本</span>',
        '<span style="visibility:hidden">秘密隐藏文本</span>',
        '<span hidden>秘密隐藏文本</span>',
        '<span aria-hidden="true">秘密隐藏文本</span>',
        '<span class="masked">秘密隐藏文本</span>',
    ],
)
def test_hidden_inline_spans_are_still_completely_dropped(tmp_path: Path, hidden_markup: str):
    path, jobs = stage5_database(tmp_path, 1)
    _, resume = _resume(path, jobs[0], "基础简历")
    html = (
        "<html><head><style>.masked{display:none}</style></head><body>"
        f"<p>可见前段<span>4</span><span>Vue</span>{hidden_markup}可见后段</p>"
        "</body></html>"
    )
    _replace_html(path, resume["id"], html)
    result = prepare_interview(path, TEMPLATES, jobs[0], resume["id"], "simulation", "intensive", 30)
    assert "可见前段4Vue可见后段" in result["interview_text"]
    assert "秘密隐藏文本" not in result["interview_text"]


@pytest.mark.parametrize(
    "unsafe_span",
    [
        '<span style="opacity:0">不可见</span>',
        '<span style="font-size:0">不可见</span>',
        '<span style="color:transparent">不可见</span>',
    ],
)
def test_unsafe_hidden_span_styles_still_fail_closed(tmp_path: Path, unsafe_span: str):
    path, jobs = stage5_database(tmp_path, 1)
    _, resume = _resume(path, jobs[0], "基础简历")
    html = f"<html><body><p>可见内容{unsafe_span}</p></body></html>"
    _replace_html(path, resume["id"], html)
    with pytest.raises(MaterialIntegrityError, match="RESUME_HTML_VISIBILITY_UNSUPPORTED"):
        prepare_interview(path, TEMPLATES, jobs[0], resume["id"], "simulation", "intensive", 30)
