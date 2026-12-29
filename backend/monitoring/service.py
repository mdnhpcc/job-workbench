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
from backend.sending.connector import _clean_hr_name, clean_message_text, normalize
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
    "附件简历请求已发送",
    "附件简历已发送给对方",
    "已发送给Boss",
    "已发送给对方",
)

OFFICIAL_BOT_MESSAGE_MARKERS = (
    "近30天过滤了",
    "你与该职位竞争者PK情况",
    "新岗位速递",
    "VIP数据总结",
    "根据你的历史开聊",
    "识别到以下新发布岗位你可能感兴趣",
    "我是你的求职助手",
    "感谢您使用VIP权益",
    "权益已到期",
    "点击续费vip",
    "牛人vip怎么样",
    "牛人VIP怎么样",
    "开通VIP",
    "免费领取VIP",
)

OFFICIAL_BOT_SENDER_MARKERS = (
    "求职助手",
    "Boss直聘助手",
    "BOSS直聘助手",
    "BOSS直聘客服",
    "直聘助手",
    "安全中心",
    "系统通知",
    "官方助手",
    "直聘小助手",
)

UNREAD_FALLBACK_PLACEHOLDER = "HR 有新未读回复（请前往 BOSS 查看）"

_OWN_PREFIX_RE = re.compile(r"^\[\s*(?:送达|已读|未读|发送中|发送成功)\s*\]")

_EXACT_SHORT_STATUS_STRINGS = frozenset(
    normalize(item) for item in ("打了个招呼", "正在沟通", "开始沟通")
)

_NORM_BOT_MESSAGE_MARKERS = tuple(normalize(item) for item in OFFICIAL_BOT_MESSAGE_MARKERS)
_NORM_BOT_SENDER_MARKERS = tuple(normalize(item) for item in OFFICIAL_BOT_SENDER_MARKERS)

_REJECTION_ANTI_EXCLUSION_RE = re.compile(
    r"方便发|发份简历|发一下简历|发个简历|看看简历|聊聊|沟通一下|打电话|电话沟通|加微信|微信号|"
    r"面试|约面|初面|复试|另一个岗位|其他岗位|其他职位|推荐.{0,6}(?:岗|职位)|"
    r"回复晚了|不好意思.{0,8}晚|刚看到|是否接受|工作地点|薪资范围|附件简历|请求.{0,6}简历|同意交换"
)

_REJECTION_HIGH_CONFIDENCE_RE = re.compile(
    r"抱歉[，,]?\s*您的简历虽优秀[，,]?\s*但与我们当前|"
    r"您的经历与该(?:岗位|职位)暂不匹配|"
    r"很遗憾[，,]?\s*您的简历与该(?:职位|岗位)|"
    r"经过综合评估[，,]?\s*您与该(?:职位|岗位)|"
    r"感谢您的关注[，,]?\s*目前该(?:职位|岗位)|"
    r"抱歉[，,]?\s*经过综合评估|"
    r"很遗憾[，,]?\s*经过评估|"
    r"不太合适|不太匹配|暂不匹配|暂不合适|不符合.{0,8}要求|不太符合.{0,8}要求|"
    r"无法推进|暂不推进|暂时无法推进|已招满|该(?:职位|岗位)已招满|"
    r"(?:职位|岗位)已关闭|(?:职位|岗位)已下线|已暂停招聘|暂不招人|已停止招聘|"
    r"已找到合适人选|已经招到人"
)


def _timestamp_text(clock: Callable[[], datetime] | None = None) -> str:
    if clock is None:
        return now_text()
    current = clock()
    if current.tzinfo is None:
        current = current.replace(tzinfo=SHANGHAI)
    return current.astimezone(SHANGHAI).isoformat()


def is_official_marketing_or_bot_row(row: dict[str, Any]) -> bool:
    """Return True when a chat row comes from BOSS official assistant, VIP marketing, or system bot."""
    raw_msg = str(row.get("latest_message") or "")
    norm_msg = normalize(raw_msg)
    if norm_msg:
        for marker in _NORM_BOT_MESSAGE_MARKERS:
            if marker and marker in norm_msg:
                return True
    hr_norm = normalize(str(row.get("hr_name") or ""))
    company_norm = normalize(str(row.get("company") or ""))
    for sender_marker in _NORM_BOT_SENDER_MARKERS:
        if sender_marker and (
            (hr_norm and sender_marker in hr_norm)
            or (company_norm and sender_marker in company_norm)
        ):
            return True
    return False


def _is_valid_hr_body_message(row: dict[str, Any], own_greetings: list[str]) -> tuple[bool, str]:
    raw_msg = str(row.get("latest_message") or "")
    cleaned = clean_message_text(raw_msg)
    norm_msg = normalize(cleaned)
    if not norm_msg:
        return False, ""

    raw_trimmed = raw_msg.strip()
    if norm_msg in _EXACT_SHORT_STATUS_STRINGS:
        return False, ""
    for marker in SYSTEM_MESSAGE_MARKERS:
        norm_marker = normalize(marker)
        if (
            norm_msg == norm_marker
            or norm_msg.startswith(norm_marker)
            or raw_trimmed.startswith(marker)
            or cleaned.startswith(marker)
        ):
            return False, ""

    if _OWN_PREFIX_RE.match(raw_trimmed):
        return False, ""
    if row.get("last_is_self") is True:
        return False, ""
    if row.get("has_own_status_badge") is True:
        return False, ""

    for greeting in own_greetings:
        ng = normalize(clean_message_text(str(greeting or "")))
        if ng and (norm_msg == ng or ng in norm_msg or norm_msg in ng):
            return False, ""

    return True, cleaned or raw_trimmed


def is_genuine_hr_reply(row: dict[str, Any], own_greetings: list[str]) -> bool:
    """Return True only when a chat row represents a genuine HR reply rather than bot, own greeting, or system notice."""
    if is_official_marketing_or_bot_row(row):
        return False

    has_unread = bool(row.get("has_unread")) or int(row.get("unread_count") or 0) > 0
    if has_unread:
        return True

    is_valid, _ = _is_valid_hr_body_message(row, own_greetings)
    return is_valid


def _format_display_message(row: dict[str, Any], own_greetings: list[str]) -> tuple[str, bool]:
    """Return (display_message, is_placeholder) so unread-dot fallback rows never leak stale own greetings."""
    is_valid, display_text = _is_valid_hr_body_message(row, own_greetings)
    if is_valid and display_text:
        return display_text, False
    return UNREAD_FALLBACK_PLACEHOLDER, True


def is_high_confidence_rejection(message: str) -> bool:
    """Return True only for unambiguous, high-confidence HR rejection replies after positive-intent anti-exclusion."""
    cleaned = clean_message_text(str(message or ""))
    if not cleaned or cleaned == UNREAD_FALLBACK_PLACEHOLDER:
        return False
    if _REJECTION_ANTI_EXCLUSION_RE.search(cleaned):
        return False
    return bool(_REJECTION_HIGH_CONFIDENCE_RE.search(cleaned))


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
    """Prune stale bot/system/recalled/own-prefix entries and unify production BOSS chat URLs."""
    if not isinstance(replies_by_job, dict):
        return {}
    cleaned: dict[str, dict[str, Any]] = {}
    for key, raw_entry in replies_by_job.items():
        if not isinstance(raw_entry, dict):
            continue
        if is_official_marketing_or_bot_row(raw_entry):
            continue
        msg_text = clean_message_text(str(raw_entry.get("latest_message") or ""))
        if msg_text != UNREAD_FALLBACK_PLACEHOLDER and not is_genuine_hr_reply(raw_entry, []):
            continue
        entry = dict(raw_entry)
        entry["chat_url"] = _normalize_cached_chat_url(entry.get("chat_url"))
        cleaned[str(key)] = entry
    return cleaned


def _load_monitor_candidates(db_path: Path) -> list[dict[str, Any]]:
    """Load active BOSS jobs currently in awaiting_reply or communicating along with sent greetings and chat bindings."""
    if not db_path.is_file():
        return []
    candidates: list[dict[str, Any]] = []
    with closing(connect(db_path)) as cx:
        jobs = cx.execute(
            """SELECT j.id, j.stable_job_id, j.title, j.company, j.normalized_url,
                      COALESCE(b.hr_name, '') AS hr_name,
                      COALESCE(b.encrypt_boss_id, '') AS encrypt_boss_id,
                      COALESCE(b.observed_company, '') AS observed_company
               FROM jobs j
               LEFT JOIN job_chat_bindings b ON b.job_id = j.id
               WHERE j.platform='boss' AND j.availability='active'
               ORDER BY j.id ASC"""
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
                    "stable_job_id": str(job["stable_job_id"] or ""),
                    "title": str(job["title"] or ""),
                    "company": str(job["company"] or ""),
                    "normalized_url": str(job["normalized_url"] or ""),
                    "status": status,
                    "hr_name": str(job["hr_name"] or ""),
                    "encrypt_boss_id": str(job["encrypt_boss_id"] or ""),
                    "observed_company": str(job["observed_company"] or ""),
                    "greetings": greetings,
                }
            )
    return candidates


def _load_historical_contacted_jobs(db_path: Path) -> list[dict[str, Any]]:
    """Load all BOSS jobs with prior contact history or non-pending follow-up status for same-company conflict checks."""
    if not db_path.is_file():
        return []
    contacted_statuses = {
        "awaiting_reply",
        "communicating",
        "interviewable",
        "interviewing",
        "offer",
        "rejected",
        "hidden",
    }
    historical: list[dict[str, Any]] = []
    with closing(connect(db_path)) as cx:
        rows = cx.execute(
            """SELECT j.id, j.stable_job_id, j.title, j.company,
                      COALESCE(b.hr_name, '') AS hr_name,
                      COALESCE(b.encrypt_boss_id, '') AS encrypt_boss_id,
                      COALESCE(b.observed_company, '') AS observed_company,
                      EXISTS(SELECT 1 FROM send_tasks t WHERE t.job_id = j.id) AS has_send_task
               FROM jobs j
               LEFT JOIN job_chat_bindings b ON b.job_id = j.id
               WHERE j.platform = 'boss'
               ORDER BY j.id ASC"""
        ).fetchall()
        for row in rows:
            job_id = int(row["id"])
            status, _ = _effective_status(cx, job_id)
            if not (bool(row["has_send_task"]) or status in contacted_statuses):
                continue
            historical.append(
                {
                    "job_id": job_id,
                    "stable_job_id": str(row["stable_job_id"] or ""),
                    "title": str(row["title"] or ""),
                    "company": str(row["company"] or ""),
                    "status": status,
                    "hr_name": str(row["hr_name"] or ""),
                    "encrypt_boss_id": str(row["encrypt_boss_id"] or ""),
                    "observed_company": str(row["observed_company"] or ""),
                }
            )
    return historical


def _record_company_norms(rec: dict[str, Any]) -> tuple[str, ...]:
    names: list[str] = []
    for key in ("company", "observed_company"):
        val = normalize(str(rec.get(key) or ""))
        if val and val not in names:
            names.append(val)
    return tuple(names)


def _matches_company_record(norm_company: str, rec: dict[str, Any]) -> bool:
    """Match a normalized chat company against both jobs.company and job_chat_bindings.observed_company."""
    if not norm_company:
        return False
    rec_names = _record_company_norms(rec)
    if norm_company in rec_names:
        return True
    return any(nc in norm_company or norm_company in nc for nc in rec_names)


def _match_company_candidates(
    norm_company: str,
    candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not norm_company:
        return []
    exact = [c for c in candidates if norm_company in _record_company_norms(c)]
    if exact:
        return exact
    return [c for c in candidates if _matches_company_record(norm_company, c)]


def _normalize_hr_name(value: Any) -> str:
    return normalize(_clean_hr_name(str(value or "")))


def _hr_matches(norm_hr: str, rec: dict[str, Any]) -> bool:
    clean_hr = _normalize_hr_name(norm_hr)
    if not clean_hr:
        return False
    rec_hr = _normalize_hr_name(rec.get("hr_name") or "")
    if not rec_hr:
        return False
    if clean_hr == rec_hr:
        return True
    return len(clean_hr) >= 2 and len(rec_hr) >= 2 and (clean_hr in rec_hr or rec_hr in clean_hr)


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
    *,
    historical_jobs: list[dict[str, Any]] | None = None,
    auto_reject_enabled: bool = True,
) -> dict[str, Any]:
    """Match scanned chat rows via multi-tier disambiguation over full historical contacted jobs, and classify replies."""
    candidate_by_id: dict[int, dict[str, Any]] = {int(c["job_id"]): c for c in candidates}
    if historical_jobs is None:
        history_pool: list[dict[str, Any]] = list(candidates)
    else:
        merged_history: dict[int, dict[str, Any]] = {}
        for item in historical_jobs:
            jid = int(item["job_id"])
            merged_history[jid] = dict(item)
        for cand in candidates:
            jid = int(cand["job_id"])
            if jid in merged_history:
                combined = dict(merged_history[jid])
                for k, v in cand.items():
                    if v not in (None, "", []):
                        combined[k] = v
                    elif k not in combined:
                        combined[k] = v
                merged_history[jid] = combined
            else:
                merged_history[jid] = dict(cand)
        history_pool = list(merged_history.values())

    matches_by_job: dict[int, dict[str, Any]] = {}
    ambiguous_companies: list[str] = []
    ambiguous_seen: set[str] = set()

    def _record_ambiguity(row: dict[str, Any], pool_subset: list[dict[str, Any]], raw_company: str) -> None:
        active_subset = [
            candidate_by_id[int(r["job_id"])]
            for r in pool_subset
            if int(r["job_id"]) in candidate_by_id
        ]
        if not active_subset:
            return
        combined_greetings = [g for c in active_subset for g in (c.get("greetings") or [])]
        if is_genuine_hr_reply(row, combined_greetings):
            company_label = raw_company or str(active_subset[0].get("company") or "")
            if company_label and company_label not in ambiguous_seen:
                ambiguous_seen.add(company_label)
                ambiguous_companies.append(company_label)

    for row in rows:
        if is_official_marketing_or_bot_row(row):
            continue

        row_job_id = str(row.get("encrypt_job_id") or "").strip()
        row_boss_id = str(row.get("encrypt_boss_id") or "").strip()
        raw_company = str(row.get("company") or "").strip()
        norm_company = normalize(raw_company)
        norm_hr = _normalize_hr_name(row.get("hr_name") or "")
        norm_title = normalize(str(row.get("job_title") or ""))

        matched_candidate: dict[str, Any] | None = None
        settled_stop = False

        # Tier 1: exact encrypt_job_id -> stable_job_id
        if row_job_id:
            t1 = [r for r in history_pool if str(r.get("stable_job_id") or "").strip() == row_job_id]
            if len(t1) == 1:
                target_id = int(t1[0]["job_id"])
                if target_id in candidate_by_id:
                    matched_candidate = candidate_by_id[target_id]
                else:
                    settled_stop = True
            elif len(t1) > 1:
                _record_ambiguity(row, t1, raw_company)
                settled_stop = True

        if settled_stop:
            continue

        # Tier 2: exact encrypt_boss_id -> job_chat_bindings.encrypt_boss_id
        if matched_candidate is None and row_boss_id:
            t2 = [r for r in history_pool if str(r.get("encrypt_boss_id") or "").strip() == row_boss_id]
            if len(t2) == 1:
                target_id = int(t2[0]["job_id"])
                if target_id in candidate_by_id:
                    matched_candidate = candidate_by_id[target_id]
                else:
                    settled_stop = True
            elif len(t2) > 1:
                narrowed = _disambiguate_by_title(norm_title, t2) if norm_title else t2
                if len(narrowed) == 1:
                    target_id = int(narrowed[0]["job_id"])
                    if target_id in candidate_by_id:
                        matched_candidate = candidate_by_id[target_id]
                    else:
                        settled_stop = True
                elif len(narrowed) > 1:
                    _record_ambiguity(row, narrowed, raw_company)
                    settled_stop = True
                else:
                    settled_stop = True

        if settled_stop:
            continue

        # Company-scoped Tiers 3, 4, 5
        if matched_candidate is None:
            if not norm_company:
                continue
            company_history = _match_company_candidates(norm_company, history_pool)
            if not company_history:
                continue

            # Tier 3: hr_name + company (including observed_company)
            if norm_hr:
                t3 = [r for r in company_history if _hr_matches(norm_hr, r)]
                if len(t3) == 1:
                    target_id = int(t3[0]["job_id"])
                    if target_id in candidate_by_id:
                        matched_candidate = candidate_by_id[target_id]
                    else:
                        settled_stop = True
                elif len(t3) > 1:
                    narrowed = _disambiguate_by_title(norm_title, t3) if norm_title else t3
                    if len(narrowed) == 1:
                        target_id = int(narrowed[0]["job_id"])
                        if target_id in candidate_by_id:
                            matched_candidate = candidate_by_id[target_id]
                        else:
                            settled_stop = True
                    elif len(narrowed) > 1:
                        _record_ambiguity(row, narrowed, raw_company)
                        settled_stop = True
                    else:
                        settled_stop = True

            if settled_stop:
                continue

            # Tier 4: job_title + company
            if matched_candidate is None and norm_title:
                t4 = _disambiguate_by_title(norm_title, company_history)
                if len(t4) == 1:
                    target_id = int(t4[0]["job_id"])
                    if target_id in candidate_by_id:
                        matched_candidate = candidate_by_id[target_id]
                    else:
                        settled_stop = True
                elif len(t4) > 1:
                    _record_ambiguity(row, t4, raw_company)
                    settled_stop = True
                elif len(company_history) > 1:
                    settled_stop = True

            if settled_stop:
                continue

            # Tier 5: company-level fallback across full historical contacted jobs
            if matched_candidate is None:
                if len(company_history) > 1:
                    _record_ambiguity(row, company_history, raw_company)
                    continue
                sole_id = int(company_history[0]["job_id"])
                if sole_id not in candidate_by_id:
                    continue
                matched_candidate = candidate_by_id[sole_id]

        if matched_candidate is None:
            continue

        own_greetings = matched_candidate.get("greetings") or []
        if not is_genuine_hr_reply(row, own_greetings):
            continue

        display_msg, is_placeholder = _format_display_message(row, own_greetings)
        should_auto_reject = bool(
            auto_reject_enabled
            and not is_placeholder
            and is_high_confidence_rejection(display_msg)
        )
        effective_unread = max(
            max(0, int(row.get("unread_count") or 0)),
            1 if row.get("has_unread") else 0,
        )
        job_id = int(matched_candidate["job_id"])
        status_before = str(matched_candidate["status"])
        will_transition_comm = (not should_auto_reject) and status_before == "awaiting_reply"
        reply_meta = {
            "job_id": job_id,
            "company": matched_candidate["company"],
            "title": matched_candidate["title"],
            "hr_name": str(row.get("hr_name") or "").strip(),
            "latest_message": display_msg,
            "time_text": str(row.get("time_text") or "").strip(),
            "unread_count": effective_unread,
            "chat_url": _normalize_cached_chat_url(row.get("chat_url")),
            "detected_at": "",
            "transitioned_to_communicating": will_transition_comm,
            "auto_rejected": False,
        }
        existing = matches_by_job.get(job_id)
        if existing is None or (
            reply_meta["unread_count"] > existing["reply"]["unread_count"]
        ):
            matches_by_job[job_id] = {
                "job_id": job_id,
                "status_before": status_before,
                "transitioned": will_transition_comm,
                "auto_reject": should_auto_reject,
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
        risk_cooldown_store: Any = None,
        adapter_mode: str = "disabled",
        observability: RuntimeObservability | None = None,
        clock: Callable[[], datetime] | None = None,
        connector_enabled_provider: Callable[[], bool] | None = None,
    ):
        self.db_path = db_path
        self.policy_store = policy_store
        self.state_store = state_store
        self.scanner = scanner
        self.send_repository = send_repository
        self.execution_lock = execution_lock
        self.sending_policy_store = sending_policy_store
        self.risk_cooldown_store = risk_cooldown_store
        self.adapter_mode = adapter_mode
        self.observability = observability
        self._clock = clock
        self._connector_enabled_provider = connector_enabled_provider
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def _is_connector_enabled(self) -> bool:
        if self._connector_enabled_provider is None:
            return True
        try:
            return bool(self._connector_enabled_provider())
        except Exception:
            return False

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
            "auto_reject_enabled": bool(policy.get("auto_reject_enabled", True)),
            "last_scan_at": state["last_scan_at"],
            "last_scan_status": state["last_scan_status"],
            "last_scan_summary": state["last_scan_summary"],
            "last_error_code": state["last_error_code"],
            "last_error_message": state["last_error_message"],
            "safety_alert": state["safety_alert"],
            "replies_by_job": sanitized_replies,
        }

    def scan_now(self, *, trigger: str = "manual") -> dict[str, Any]:
        if self.adapter_mode == "disabled":
            if trigger == "manual":
                raise ChatScanError(
                    "MONITOR_MODE_DISABLED",
                    "当前运行模式已禁用 BOSS 聊天回复扫描。",
                )
            return {"skipped": True, "reason": "MONITOR_MODE_DISABLED"}

        if not self._is_connector_enabled():
            if trigger == "manual":
                raise ChatScanError(
                    "CONNECTOR_DISABLED",
                    "当前为纯净通用模式，未开启 BOSS 连接器，已跳过回复扫描。",
                )
            return {"skipped": True, "reason": "CONNECTOR_DISABLED"}

        policy = self.policy_store.read()
        state = self.state_store.read(clock=self._clock)

        if trigger == "auto" and not policy["auto_enabled"]:
            return {"skipped": True, "reason": "AUTO_DISABLED"}

        if self.risk_cooldown_store is not None:
            cooldown_state = self.risk_cooldown_store.status(clock=self._clock)
            if cooldown_state.get("active"):
                if trigger == "manual":
                    raise ChatScanError(
                        "RISK_COOLDOWN_ACTIVE",
                        self.risk_cooldown_store.format_block_message(cooldown_state),
                    )
                return {"skipped": True, "reason": "RISK_COOLDOWN_ACTIVE"}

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
                cooldown_state = None
                if self.risk_cooldown_store is not None:
                    cooldown_state = self.risk_cooldown_store.trigger(
                        "monitoring",
                        exc.code,
                        message=exc.message,
                        clock=self._clock,
                    )
                if self.observability is not None:
                    self.observability.log_safety_audit(
                        module="monitoring",
                        event_kind="chat_scan_safety_stop",
                        reason_code=exc.code,
                        cooldown_minutes=cooldown_state.get("remaining_minutes") if cooldown_state else None,
                        cooldown_until=cooldown_state.get("expires_at") if cooldown_state else None,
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
            historical_jobs = _load_historical_contacted_jobs(self.db_path)
            auto_reject_enabled = bool(policy.get("auto_reject_enabled", True))
            classified = classify_and_match_replies(
                rows,
                candidates,
                historical_jobs=historical_jobs,
                auto_reject_enabled=auto_reject_enabled,
            )
            detected_at = _timestamp_text(self._clock)
            transitioned_count = 0
            auto_rejected_count = 0
            replies_by_job = _sanitize_cached_replies(state.get("replies_by_job"))

            for item in classified["matches"]:
                job_id = int(item["job_id"])
                transitioned = False
                auto_rejected = False
                if item.get("auto_reject") is True:
                    res = self.send_repository.transition_to_rejected(
                        job_id,
                        note="监测到 HR 明确拒绝（已自动标记，可撤回）",
                    )
                    if res is not None:
                        auto_rejected = True
                        auto_rejected_count += 1
                elif item["status_before"] == "awaiting_reply":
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
                reply_entry["auto_rejected"] = auto_rejected
                replies_by_job[str(job_id)] = reply_entry

            summary = {
                "scanned_count": len(rows),
                "matched_replies": len(classified["matches"]),
                "transitioned_count": transitioned_count,
                "auto_rejected_count": auto_rejected_count,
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
            if not self._is_connector_enabled():
                continue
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
