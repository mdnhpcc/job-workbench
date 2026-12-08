"""Service logic for BOSS chat reply classification, candidate matching, and background monitoring."""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from backend.collection.repository import SHANGHAI, now_text
from backend.db import connect
from backend.monitoring.boss_chat_scanner import (
    DEFAULT_BOSS_CHAT_URL,
    ChatScanError,
    ChatScanSafetyStop,
)
from backend.monitoring.store import ChatMonitorPolicyStore, ChatMonitorStateStore
from backend.observability import RuntimeObservability
from backend.sending.connector import clean_message_text, normalize
from backend.sending.repository import SendRepository, _effective_status
from backend.settings.connectivity import evaluate_send_window


SYSTEM_MESSAGE_MARKERS = (
    "你向对方打了个招呼",
    "已发送招呼语",
    "对方查看了你的简历",
    "对方对你的简历很感兴趣",
    "系统消息",
    "已同意交换",
    "对方正在输入",
    "您正在与Boss",
    "您正在与",
    "你撤回了一条消息",
    "您撤回了一条消息",
)

_OWN_PREFIX_RE = re.compile(r"^\[\s*(?:送达|已读|未读|发送中)\s*\]")

_EXACT_SHORT_STATUS_STRINGS = frozenset(
    normalize(item) for item in ("打了个招呼", "正在沟通", "开始沟通")
)


def _timestamp_text(clock: Callable[[], datetime] | None = None) -> str:
    if clock is None:
        return now_text()
    current = clock()
    if current.tzinfo is None:
        current = current.replace(tzinfo=SHANGHAI)
    return current.astimezone(SHANGHAI).isoformat()


def is_genuine_hr_reply(row: dict[str, Any], own_greetings: list[str]) -> bool:
    """Return True only when a chat row represents a genuine HR reply rather than own greeting or system notice."""
    raw_msg = str(row.get("latest_message") or "")
    cleaned = clean_message_text(raw_msg)
    norm_msg = normalize(cleaned)
    if not norm_msg:
        return False

    raw_trimmed = raw_msg.strip()
    if norm_msg in _EXACT_SHORT_STATUS_STRINGS:
        return False
    for marker in SYSTEM_MESSAGE_MARKERS:
        norm_marker = normalize(marker)
        if (
            norm_msg == norm_marker
            or norm_msg.startswith(norm_marker)
            or raw_trimmed.startswith(marker)
            or cleaned.startswith(marker)
        ):
            return False

    unread = int(row.get("unread_count") or 0)
    if _OWN_PREFIX_RE.match(raw_trimmed) and unread <= 0:
        return False
    if row.get("last_is_self") is True and unread <= 0:
        return False
    if row.get("has_own_status_badge") is True and unread <= 0:
        return False

    for greeting in own_greetings:
        ng = normalize(clean_message_text(str(greeting or "")))
        if ng and (norm_msg == ng or ng in norm_msg or norm_msg in ng) and unread <= 0:
            return False

    return True


def _normalize_cached_chat_url(raw_url: Any) -> str:
    cleaned = str(raw_url or "").strip()
    if not cleaned:
        return DEFAULT_BOSS_CHAT_URL
    parsed = urlsplit(cleaned)
    host = (parsed.hostname or "").lower()
    if host == "zhipin.com" or host.endswith(".zhipin.com"):
        return DEFAULT_BOSS_CHAT_URL
    return cleaned


def _sanitize_cached_replies(replies_by_job: Any) -> dict[str, dict[str, Any]]:
    """Prune stale system/recalled/own-prefix entries and unify production BOSS chat URLs."""
    if not isinstance(replies_by_job, dict):
        return {}
    cleaned: dict[str, dict[str, Any]] = {}
    for key, raw_entry in replies_by_job.items():
        if not isinstance(raw_entry, dict):
            continue
        if not is_genuine_hr_reply(raw_entry, []):
            continue
        entry = dict(raw_entry)
        entry["chat_url"] = _normalize_cached_chat_url(entry.get("chat_url"))
        cleaned[str(key)] = entry
    return cleaned


def _load_monitor_candidates(db_path: Path) -> list[dict[str, Any]]:
    """Load active BOSS jobs currently in awaiting_reply or communicating along with sent greetings."""
    if not db_path.is_file():
        return []
    candidates: list[dict[str, Any]] = []
    with closing(connect(db_path)) as cx:
        jobs = cx.execute(
            "SELECT id, title, company, normalized_url FROM jobs "
            "WHERE platform='boss' AND availability='active' ORDER BY id ASC"
        ).fetchall()
        for job in jobs:
            job_id = int(job["id"])
            status, _ = _effective_status(cx, job_id)
            if status not in {"awaiting_reply", "communicating"}:
                continue

            greetings: list[str] = []
            seen_greetings: set[str] = set()
            greeting_rows = cx.execute(
                """SELECT g.text FROM greeting_versions g
                JOIN material_requests m ON m.id = g.request_id
                WHERE m.job_id = ?
                UNION
                SELECT g.text FROM greeting_versions g
                JOIN send_tasks t ON t.greeting_version_id = g.id
                WHERE t.job_id = ?""",
                (job_id, job_id),
            ).fetchall()
            for g_row in greeting_rows:
                text = str(g_row["text"] or "").strip()
                if text and text not in seen_greetings:
                    seen_greetings.add(text)
                    greetings.append(text)

            snapshot_rows = cx.execute(
                "SELECT snapshot_json FROM send_tasks WHERE job_id = ? ORDER BY seq DESC LIMIT 5",
                (job_id,),
            ).fetchall()
            for s_row in snapshot_rows:
                try:
                    snap = json.loads(str(s_row["snapshot_json"] or "{}"))
                except (ValueError, TypeError):
                    continue
                g_text = str(snap.get("greeting_text") or "").strip() if isinstance(snap, dict) else ""
                if g_text and g_text not in seen_greetings:
                    seen_greetings.add(g_text)
                    greetings.append(g_text)

            candidates.append(
                {
                    "job_id": job_id,
                    "title": str(job["title"] or ""),
                    "company": str(job["company"] or ""),
                    "normalized_url": str(job["normalized_url"] or ""),
                    "status": status,
                    "greetings": greetings,
                }
            )
    return candidates


def _match_company_candidates(
    norm_company: str,
    candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    exact = [c for c in candidates if normalize(c.get("company") or "") == norm_company]
    if exact:
        return exact
    return [
        c
        for c in candidates
        if (nc := normalize(c.get("company") or "")) and (nc in norm_company or norm_company in nc)
    ]


def _disambiguate_by_title(
    norm_title: str,
    company_matches: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    exact = [c for c in company_matches if normalize(c.get("title") or "") == norm_title]
    if exact:
        return exact
    return [
        c
        for c in company_matches
        if (nt := normalize(c.get("title") or "")) and (nt in norm_title or norm_title in nt)
    ]


def classify_and_match_replies(
    rows: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    """Match scanned chat rows to unique candidate jobs, flag multi-job company ambiguity, and filter genuine HR replies."""
    matches_by_job: dict[int, dict[str, Any]] = {}
    ambiguous_companies: list[str] = []
    ambiguous_seen: set[str] = set()

    for row in rows:
        raw_company = str(row.get("company") or "").strip()
        norm_company = normalize(raw_company)
        if not norm_company:
            continue

        company_matches = _match_company_candidates(norm_company, candidates)
        if not company_matches:
            continue

        if len(company_matches) > 1:
            norm_title = normalize(str(row.get("job_title") or ""))
            if norm_title:
                company_matches = _disambiguate_by_title(norm_title, company_matches)
            if not company_matches:
                continue

        if len(company_matches) > 1:
            combined_greetings = [g for c in company_matches for g in (c.get("greetings") or [])]
            if is_genuine_hr_reply(row, combined_greetings):
                company_label = raw_company or str(company_matches[0].get("company") or "")
                if company_label and company_label not in ambiguous_seen:
                    ambiguous_seen.add(company_label)
                    ambiguous_companies.append(company_label)
            continue

        candidate = company_matches[0]
        if not is_genuine_hr_reply(row, candidate.get("greetings") or []):
            continue

        job_id = int(candidate["job_id"])
        status_before = str(candidate["status"])
        reply_meta = {
            "job_id": job_id,
            "company": candidate["company"],
            "title": candidate["title"],
            "hr_name": str(row.get("hr_name") or "").strip(),
            "latest_message": clean_message_text(str(row.get("latest_message") or ""))
            or str(row.get("latest_message") or "").strip(),
            "time_text": str(row.get("time_text") or "").strip(),
            "unread_count": max(0, int(row.get("unread_count") or 0)),
            "chat_url": _normalize_cached_chat_url(row.get("chat_url")),
            "detected_at": "",
            "transitioned_to_communicating": status_before == "awaiting_reply",
        }
        existing = matches_by_job.get(job_id)
        if existing is None or (
            reply_meta["unread_count"] > existing["reply"]["unread_count"]
        ):
            matches_by_job[job_id] = {
                "job_id": job_id,
                "status_before": status_before,
                "transitioned": status_before == "awaiting_reply",
                "reply": reply_meta,
            }

    return {
        "matches": list(matches_by_job.values()),
        "ambiguous_companies": ambiguous_companies,
    }


class ChatMonitorService:
    """Coordinates manual/background BOSS chat reply scanning, safety circuit breaking, and state updates."""

    def __init__(
        self,
        db_path: Path,
        policy_store: ChatMonitorPolicyStore,
        state_store: ChatMonitorStateStore,
        scanner: Any,
        send_repository: SendRepository,
        execution_lock: threading.Lock,
        *,
        sending_policy_store: Any = None,
        adapter_mode: str = "disabled",
        observability: RuntimeObservability | None = None,
        clock: Callable[[], datetime] | None = None,
    ):
        self.db_path = db_path
        self.policy_store = policy_store
        self.state_store = state_store
        self.scanner = scanner
        self.send_repository = send_repository
        self.execution_lock = execution_lock
        self.sending_policy_store = sending_policy_store
        self.adapter_mode = adapter_mode
        self.observability = observability
        self._clock = clock
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def _now(self) -> datetime:
        if self._clock is not None:
            return self._clock()
        return datetime.now(SHANGHAI)

    def _window_status(self) -> dict[str, Any]:
        if self.sending_policy_store is not None:
            return evaluate_send_window(self.sending_policy_store.read(), now=self._now())
        return evaluate_send_window({"window_enabled": False}, now=self._now())

    def get_policy(self) -> dict[str, Any]:
        policy = self.policy_store.read()
        state = self.state_store.read(clock=self._clock)
        return {
            **policy,
            "window_status": self._window_status(),
            "scans_today": state["scans_today"],
            "last_scan_at": state["last_scan_at"],
            "last_scan_status": state["last_scan_status"],
            "last_scan_summary": state["last_scan_summary"],
            "safety_alert": state["safety_alert"],
            "last_error_code": state["last_error_code"],
            "last_error_message": state["last_error_message"],
        }

    def save_policy(self, payload: dict[str, Any]) -> dict[str, Any]:
        saved = self.policy_store.save(payload)
        if saved["auto_enabled"]:
            state = self.state_store.read(clock=self._clock)
            if state.get("safety_alert"):
                state["safety_alert"] = ""
                self.state_store.save(state)
        return self.get_policy()

    def reset_policy(self) -> dict[str, Any]:
        self.policy_store.reset()
        return self.get_policy()

    def get_replies(self) -> dict[str, Any]:
        policy = self.policy_store.read()
        state = self.state_store.read(clock=self._clock)
        sanitized_replies = _sanitize_cached_replies(state.get("replies_by_job"))
        return {
            "scans_today": state["scans_today"],
            "daily_scan_limit": policy["daily_scan_limit"],
            "auto_enabled": policy["auto_enabled"],
            "interval_minutes": policy["interval_minutes"],
            "only_within_send_window": policy["only_within_send_window"],
            "last_scan_at": state["last_scan_at"],
            "last_scan_status": state["last_scan_status"],
            "last_scan_summary": state["last_scan_summary"],
            "last_error_code": state["last_error_code"],
            "last_error_message": state["last_error_message"],
            "safety_alert": state["safety_alert"],
            "replies_by_job": sanitized_replies,
        }

    def scan_now(self, *, trigger: str = "manual") -> dict[str, Any]:
        policy = self.policy_store.read()
        state = self.state_store.read(clock=self._clock)

        if trigger == "auto" and not policy["auto_enabled"]:
            return {"skipped": True, "reason": "AUTO_DISABLED"}

        if state["scans_today"] >= policy["daily_scan_limit"]:
            if trigger == "manual":
                raise ChatScanError(
                    "DAILY_SCAN_LIMIT_REACHED",
                    f"今日聊天回复扫描已达上限（{state['scans_today']}/{policy['daily_scan_limit']}），请明日再试或调整每日扫描上限。",
                )
            return {"skipped": True, "reason": "DAILY_SCAN_LIMIT_REACHED"}

        if trigger == "auto" and policy["only_within_send_window"] and self.sending_policy_store is not None:
            win = evaluate_send_window(self.sending_policy_store.read(), now=self._now())
            if not win["allowed"]:
                return {"skipped": True, "reason": "OUTSIDE_SEND_WINDOW"}

        if not self.execution_lock.acquire(blocking=False):
            if trigger == "manual":
                raise ChatScanError(
                    "EXECUTION_ACTIVE",
                    "当前正在执行采集或发送任务，请稍后再刷新回复。",
                )
            return {"skipped": True, "reason": "EXECUTION_ACTIVE"}

        try:
            state = self.state_store.read(clock=self._clock)
            try:
                rows = self.scanner.scan()
            except ChatScanSafetyStop as exc:
                self.policy_store.set_auto_enabled(False)
                state["safety_alert"] = exc.message
                state["last_error_code"] = exc.code
                state["last_error_message"] = exc.message
                state["last_scan_status"] = "safety_stopped"
                state["last_scan_at"] = _timestamp_text(self._clock)
                self.state_store.save(state)
                if self.observability is not None:
                    self.observability.log_safety_audit(
                        module="monitoring",
                        event_kind="chat_scan_safety_stop",
                        reason_code=exc.code,
                    )
                if trigger == "manual":
                    raise
                return {"skipped": True, "reason": exc.code}
            except ChatScanError as exc:
                state["last_error_code"] = exc.code
                state["last_error_message"] = exc.message
                state["last_scan_status"] = "error"
                state["last_scan_at"] = _timestamp_text(self._clock)
                self.state_store.save(state)
                if trigger == "manual":
                    raise
                return {"skipped": True, "reason": exc.code}

            candidates = _load_monitor_candidates(self.db_path)
            classified = classify_and_match_replies(rows, candidates)
            detected_at = _timestamp_text(self._clock)
            transitioned_count = 0
            replies_by_job = _sanitize_cached_replies(state.get("replies_by_job"))

            for item in classified["matches"]:
                job_id = int(item["job_id"])
                transitioned = False
                if item["status_before"] == "awaiting_reply":
                    hr_label = item["reply"].get("hr_name") or "HR"
                    res = self.send_repository.transition_awaiting_to_communicating(
                        job_id,
                        note=f"监测到 HR 回复：{hr_label}",
                    )
                    if res is not None:
                        transitioned = True
                        transitioned_count += 1
                reply_entry = dict(item["reply"])
                reply_entry["detected_at"] = detected_at
                reply_entry["transitioned_to_communicating"] = transitioned
                replies_by_job[str(job_id)] = reply_entry

            summary = {
                "scanned_count": len(rows),
                "matched_replies": len(classified["matches"]),
                "transitioned_count": transitioned_count,
                "ambiguous_companies": list(classified["ambiguous_companies"]),
            }
            state["replies_by_job"] = replies_by_job
            state["scans_today"] = int(state.get("scans_today") or 0) + 1
            state["last_scan_at"] = detected_at
            state["last_scan_status"] = "ok"
            state["last_scan_summary"] = summary
            state["safety_alert"] = ""
            state["last_error_code"] = ""
            state["last_error_message"] = ""
            self.state_store.save(state)
            return {**self.get_replies(), "scan_result": summary}
        finally:
            self.execution_lock.release()

    def _interval_elapsed(self, interval_minutes: int) -> bool:
        state = self.state_store.read(clock=self._clock)
        last_scan_at = state.get("last_scan_at")
        if not last_scan_at:
            return True
        try:
            last_dt = datetime.fromisoformat(str(last_scan_at))
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=SHANGHAI)
            now_dt = self._now()
            if now_dt.tzinfo is None:
                now_dt = now_dt.replace(tzinfo=SHANGHAI)
            return (now_dt - last_dt).total_seconds() >= interval_minutes * 60
        except (ValueError, TypeError):
            return True

    def _background_loop(self) -> None:
        while not self._stop_event.wait(30.0):
            if self.adapter_mode != "production":
                continue
            try:
                policy = self.policy_store.read()
                if not policy["auto_enabled"]:
                    continue
                if not self._interval_elapsed(policy["interval_minutes"]):
                    continue
                self.scan_now(trigger="auto")
            except Exception:
                continue

    def start_background(self) -> None:
        """Start the low-frequency background auto-monitor daemon thread if not already running."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._background_loop,
            name="chat-reply-monitor",
            daemon=True,
        )
        self._thread.start()

    def shutdown(self) -> None:
        """Signal background monitor thread to exit and join cleanly."""
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=5)
