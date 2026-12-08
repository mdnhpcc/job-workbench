from __future__ import annotations

import asyncio
import re
from urllib.parse import urlencode
from pathlib import Path
from typing import Any

from playwright.async_api import async_playwright


class BeforeActionFailure(RuntimeError):
    pass


class JobClosedFailure(BeforeActionFailure):
    pass


class UnknownOutcome(RuntimeError):
    pass


class SafetyStop(RuntimeError):
    """Explicit safety signal supplied by a connector; no detection is inferred here."""

    def __init__(self, code: str, *, uncertain: bool = False):
        super().__init__(code)
        self.uncertain = uncertain


_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\ufeff]")
_TRAILING_BADGE_RE = re.compile(r"(?:发送中|已读|未读|送达|发送成功|重试|重新发送)+$")


def clean_message_text(value: str) -> str:
    """Strip zero-width characters and trailing delivery badges before normalizing whitespace."""
    text = _ZERO_WIDTH_RE.sub("", value or "").strip()
    while text:
        updated = _TRAILING_BADGE_RE.sub("", text).strip()
        if updated == text:
            break
        text = updated
    return re.sub(r"\s+", " ", text).strip()


def normalize(value: str) -> str:
    return re.sub(r"\s+", "", value or "").casefold()


_ELLIPSIS_SUFFIX_RE = re.compile(r"(?:\.{3}|…)$")
_HEADER_SEGMENT_SPLIT_RE = re.compile(r"[\r\n|·•：:\t]+")
_ELLIPSIS_SPAN_RE = re.compile(r"([^\r\n|·•：:\t]+?(?:\.{3}|…))")


def _truncated_title_matches(company: str, title: str, observed: dict[str, Any]) -> bool:
    if not company or not title:
        return False
    for key, raw in observed.items():
        if key == "url" or not isinstance(raw, str) or ("..." not in raw and "…" not in raw):
            continue
        for segment in _HEADER_SEGMENT_SPLIT_RE.split(raw):
            cleaned_segment = segment.strip()
            if not cleaned_segment or ("..." not in cleaned_segment and "…" not in cleaned_segment):
                continue
            candidates: list[str] = [match.group(1).strip() for match in _ELLIPSIS_SPAN_RE.finditer(cleaned_segment)]
            candidates.extend(cleaned_segment.split())
            for cand in candidates:
                token = cand.strip()
                if not _ELLIPSIS_SUFFIX_RE.search(token):
                    continue
                norm_prefix = normalize(_ELLIPSIS_SUFFIX_RE.sub("", token))
                if len(norm_prefix) >= 4 and title.startswith(norm_prefix):
                    return True
                if norm_prefix.startswith(company):
                    after_company = norm_prefix[len(company):]
                    if len(after_company) >= 4 and title.startswith(after_company):
                        return True
    return False


def target_matches(expected: dict[str, Any], observed: dict[str, Any]) -> bool:
    job_id = normalize(str(expected["job_ref"]))
    company = normalize(str(expected["company"]))
    title = normalize(str(expected["title"]))
    text = normalize(" ".join(str(value) for value in observed.values() if value is not None))
    if job_id and job_id in text:
        return True
    if company and title and company in text:
        if title in text:
            return True
        if _truncated_title_matches(company, title, observed):
            return True
    return False


def message_matches(expected: str, observed: str, *, own: bool, failed: bool, sending: bool) -> bool:
    if failed or sending:
        return False
    left = normalize(clean_message_text(expected))
    right = normalize(clean_message_text(observed))
    return bool(left and right and (left == right or left in right or right in left) and (own or not failed and not sending))


class DisabledChatConnector:
    def perform(self, snapshot: dict[str, Any], kind: str, content: str | Path) -> None:
        raise BeforeActionFailure("SEND_MODE_DISABLED")


class FixtureChatConnector:
    """One-shot browser action against a bundled local HTML fixture only."""

    def __init__(self, browser_path: Path, fixture_path: Path):
        self.browser_path = browser_path
        self.fixture_path = fixture_path

    def perform(self, snapshot: dict[str, Any], kind: str, content: str | Path) -> None:
        if not self.fixture_path.is_file() or self.fixture_path.name != "chat.html":
            raise BeforeActionFailure("FIXTURE_MISSING")
        asyncio.run(self._perform(snapshot, kind, content))

    async def _perform(self, snapshot: dict[str, Any], kind: str, content: str | Path) -> None:
        acted = False
        try:
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(executable_path=str(self.browser_path), headless=True)
                try:
                    page = await browser.new_page()
                    async def route_guard(route):
                        await route.abort("blockedbyclient")
                    await page.route("http://**/*", route_guard)
                    await page.route("https://**/*", route_guard)
                    fixture_url = self.fixture_path.resolve(strict=True).as_uri() + "?" + urlencode({"job_id": str(snapshot["job_ref"]), "company": str(snapshot["company"]), "title": str(snapshot["title"])})
                    await page.goto(fixture_url, wait_until="load")
                    observed = await page.locator("#conversation").evaluate("el => ({id:el.dataset.jobId||'',company:el.dataset.company||'',title:el.dataset.title||'',text:el.innerText||''})")
                    if not target_matches(snapshot, observed):
                        raise BeforeActionFailure("CHAT_TARGET_MISMATCH")
                    if kind == "image":
                        path = Path(content)
                        if not path.is_file() or path.suffix.lower() != ".png":
                            raise BeforeActionFailure("IMAGE_MISSING")
                        await page.locator("#image-file").set_input_files(str(path))
                        await page.locator("#send-image").click()
                        acted = True
                        expected = path.name
                    elif kind == "text":
                        expected = str(content)
                        await page.locator("#message-input").fill(expected)
                        await page.locator("#send-text").click()
                        acted = True
                    else:
                        raise BeforeActionFailure("STEP_KIND_INVALID")
                    for _ in range(3):
                        await page.wait_for_timeout(120)
                        records = await page.locator("#messages .message").evaluate_all("nodes => nodes.map(n => ({text:n.innerText||'',own:n.classList.contains('own'),failed:n.classList.contains('failed'),sending:n.classList.contains('sending')}))")
                        if any(message_matches(expected, row["text"], own=row["own"], failed=row["failed"], sending=row["sending"]) for row in records):
                            return
                    company = normalize(str(snapshot["company"]))
                    greeting = normalize(expected)
                    rows = await page.locator("#chat-list .chat-row").evaluate_all("nodes => nodes.map(n => ({company:n.dataset.company||'',last:n.innerText||''}))")
                    if any(company in normalize(row["company"]) and greeting in normalize(row["last"]) for row in rows):
                        return
                    raise UnknownOutcome("SEND_CONFIRMATION_UNKNOWN")
                finally:
                    await browser.close()
        except (BeforeActionFailure, UnknownOutcome):
            raise
        except Exception as exc:
            if acted:
                raise UnknownOutcome("SEND_CONFIRMATION_UNKNOWN") from exc
            raise BeforeActionFailure("FIXTURE_ACTION_FAILED") from exc
