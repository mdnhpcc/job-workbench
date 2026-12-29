from __future__ import annotations

import html
import re
from backend.collection.filters import normalize_city


_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HTML_BREAK_OR_BLOCK_CLOSE = re.compile(
    r"<\s*br\s*/?\s*>|<\s*/\s*(?:p|div|li|tr|h[1-6]|section|article|blockquote|ul|ol|dl|dt|dd)\s*>",
    re.IGNORECASE,
)
_HTML_BLOCK_OPEN = re.compile(
    r"<\s*(?:p|div|li|tr|h[1-6]|section|article|blockquote|ul|ol|dl|dt|dd)(?:\s+[^>\r\n]*)?>",
    re.IGNORECASE,
)
_SOURCE_WATERMARK_LINE = re.compile(
    r"(?:^|(?<=\n))[ \t]*(?:[（(\[【]\s*)?(?:内容|职位信息|信息|数据|岗位)?来自\s*"
    r"(?:智联招聘|前程无忧|51job|猎聘网?)(?:\s*[）)\]】])?[。！!.\s]*(?:\r?\n|$)",
    re.IGNORECASE,
)
_SOURCE_WATERMARK_INLINE = re.compile(
    r"[ \t]*(?:[（(\[【]\s*)?(?:内容|职位信息|信息|数据|岗位)?来自\s*"
    r"(?:智联招聘|前程无忧|51job|猎聘网?)(?:\s*[）)\]】])?",
    re.IGNORECASE,
)

_HEADINGS = {
    "岗位职责": "duties", "工作职责": "duties", "职位职责": "duties",
    "主要职责": "duties", "核心职责": "duties", "工作内容": "duties",
    "你将负责": "duties", "职责描述": "duties",
    "岗位要求": "requirements", "任职要求": "requirements", "职位要求": "requirements",
    "任职资格": "requirements", "岗位资格": "requirements",
    "加分项": "requirements", "优先条件": "requirements", "我们希望你": "requirements",
    "福利待遇": "benefits", "职位福利": "benefits", "福利": "benefits",
    "薪资福利": "benefits", "薪酬福利": "benefits", "企业福利": "benefits",
    "公司福利": "benefits", "工作时间": "benefits", "工作制": "benefits",
    "我们提供": "benefits", "待遇": "benefits",
}
_HEADING = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:[（(]?[一二三四五六七八九十\d]+[）).、．]\s*)?"
    r"(?:\*\*|__|【)?(" + "|".join(_HEADINGS) + r")(?:\*\*|__|】)?\s*(?:[：:]\s*(.*)|$)"
)
_NOISE_LINES = frozenset({
    "职位描述", "职位介绍", "举报", "举报该职位", "查看全部职位", "分享", "微信扫码分享",
    "收藏", "立即沟通", "继续沟通", "查看地图", "展开", "收起",
})
_LIEPIN_INTRO_PREFIX = re.compile(r"^职位介绍[：:\s]+")
_TRAILING_CUTOFF = re.compile(r"^(?:看过该职位的人还看了|相似职位|推荐职位|该公司其他职位|精选职位|热门职位)$")
_CLOSED_NOTICE = re.compile(
    r"^(?:该)?(?:职位|岗位)(?:已关闭|已下线|已停止招聘|已暂停招聘|已失效)$|^(?:职位不存在|找不到该网页|找不到资源)$"
)


def clean_html_to_text(raw: str, *, preserve_tag_newlines: bool = False) -> str:
    """Convert HTML JD markup to plain text, preserving line breaks, decoding entities, and stripping source watermarks."""
    text = _CONTROL_CHARS.sub("", str(raw or ""))
    text = _HTML_BREAK_OR_BLOCK_CLOSE.sub("\n", text)
    text = _HTML_BLOCK_OPEN.sub("", text)
    if preserve_tag_newlines:
        text = re.sub(r"<[^>]+>", lambda tag: " " + re.sub(r"[^\r\n]+", "", tag[0]), text)
    else:
        text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = text.replace("\xa0", " ")
    text = _SOURCE_WATERMARK_LINE.sub("", text)
    text = _SOURCE_WATERMARK_INLINE.sub("", text)
    return text


def meaningful_count(value: str) -> int:
    return len(re.sub(r"[\s\W_]+", "", value, flags=re.UNICODE))


def extract(raw: str, card: dict) -> dict:
    text = clean_html_to_text(raw, preserve_tag_newlines=False)
    raw_lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    lines: list[str] = []
    for item in raw_lines:
        if not item:
            continue
        if _TRAILING_CUTOFF.match(item):
            break
        if item in _NOISE_LINES:
            continue
        item = _LIEPIN_INTRO_PREFIX.sub("", item).strip()
        if not item:
            continue
        lines.append(item)
    sections: dict[str, list[str]] = {"duties": [], "requirements": [], "benefits": [], "unclassified": []}
    current = "unclassified"
    for line in lines:
        heading = _HEADING.match(line)
        if heading:
            current = _HEADINGS[heading.group(1)]
            line = heading.group(2) or ""
            if not line:
                continue
        sections[current].append(line)
    fields = {
        "title": str(card.get("title") or "").strip(), "city": normalize_city(card.get("city") or ""),
        "salary": str(card.get("salary") or "").strip(), "experience": str(card.get("experience") or "").strip(),
        "education": str(card.get("education") or "").strip(), "duties": sections["duties"], "requirements": sections["requirements"],
    }
    missing = sum(not value for value in fields.values())
    missing_ratio = missing / 7
    clean_text = "\n".join(lines)
    effective = meaningful_count(clean_text)
    closed_notice = effective < 60 and any(_CLOSED_NOTICE.match(item) for item in lines)
    completeness = "insufficient" if missing_ratio > 0.5 and effective < 160 else ("limited" if missing_ratio > 0.5 else "sufficient")
    return {
        **fields,
        "benefits": sections["benefits"],
        "unclassified": sections["unclassified"],
        "completeness": completeness,
        "clean_text": clean_text,
        "effective_chars": effective,
        "closed_notice": closed_notice,
    }

