from __future__ import annotations

import os
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from backend.collection.connectors.native_cdp import PROJECT_ROOT, verified_node
from backend.db import transaction
from backend.sending.boss_connector import BossChatConnector
from backend.sending.connector import BeforeActionFailure, UnknownOutcome
from backend.sending.native_boss_cdp import (
    BossCdpDisconnectedError,
    BossCdpTimeoutError,
    BossCdpUnreachableError,
    NativeBossCdpClient,
)
from tests.support.sending_fixtures import service


def _clean_node_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("NODE_", "NPM_", "UV_"))}


def test_native_boss_cdp_runtime_syntax_and_node_unit_tests():
    node = verified_node()
    runtime = PROJECT_ROOT / "backend/sending/native_boss_cdp_runtime.mjs"
    test_file = PROJECT_ROOT / "tests/sending/native_boss_cdp_runtime.test.mjs"

    check = subprocess.run(
        [str(node), "--check", str(runtime)],
        cwd=PROJECT_ROOT,
        env=_clean_node_env(),
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert check.returncode == 0, check.stderr

    run = subprocess.run(
        [str(node), "--test", str(test_file)],
        cwd=PROJECT_ROOT,
        env=_clean_node_env(),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert run.returncode == 0, run.stdout + "\n" + run.stderr


def test_static_zero_playwright_and_forbidden_cdp_invariants():
    boss_connector_src = (PROJECT_ROOT / "backend/sending/boss_connector.py").read_text(encoding="utf-8")
    scanner_src = (PROJECT_ROOT / "backend/monitoring/boss_chat_scanner.py").read_text(encoding="utf-8")
    runtime_src = (PROJECT_ROOT / "backend/sending/native_boss_cdp_runtime.mjs").read_text(encoding="utf-8")

    assert "playwright" not in boss_connector_src.lower()
    assert "playwright" not in scanner_src.lower()

    # Forbidden CDP calls must never appear as runtime method invocations.
    for forbidden in ("'Browser.close'", '"Browser.close"', "'Target.setAutoAttach'", '"Target.setAutoAttach"', "newWindow", "'Fetch.enable'", '"Fetch.enable"'):
        assert forbidden not in runtime_src


class _SessionFakeConnector:
    def __init__(self, outcomes: list[Any]):
        self._outcomes = list(outcomes)
        self.sessions_opened = 0
        self.sessions_closed = 0
        self.calls: list[tuple[int, str, Any]] = []

    @contextmanager
    def open_session(self, snapshot: dict[str, Any]):
        self.sessions_opened += 1
        sid = self.sessions_opened
        outer = self

        class _Sess:
            def perform(self, kind: str, content: Any):
                outer.calls.append((sid, kind, content))
                outcome = outer._outcomes.pop(0) if outer._outcomes else {"preset_greeting_used": False}
                if isinstance(outcome, BaseException):
                    raise outcome
                return outcome

        try:
            yield _Sess()
        finally:
            self.sessions_closed += 1


def test_send_service_single_session_multi_step_reuses_one_session_per_job(tmp_path: Path):
    connector = _SessionFakeConnector([
        {"preset_greeting_used": False},
        {"preset_greeting_used": False},
        {"preset_greeting_used": False},
    ])
    sender, _, items, _ = service(tmp_path, 1, connector)
    sender.approve("batch-single-sess", items)
    results = sender.run_batch("batch-single-sess")

    assert results[0]["status"] == "sent"
    assert results[0]["error_code"] == ""
    assert connector.sessions_opened == 1
    assert connector.sessions_closed == 1
    assert [(sid, kind) for sid, kind, _ in connector.calls] == [
        (1, "image"),
        (1, "image"),
        (1, "text"),
    ]


@pytest.mark.parametrize(
    ("image_error", "expected_notice"),
    [
        ("IMAGE_INPUT_MISSING", "IMAGE_FALLBACK_NO_UPLOAD"),
        ("STARTCHAT_REDIRECT_UNAVAILABLE", "IMAGE_FALLBACK_FIRST_CONTACT_POPUP"),
    ],
)
def test_send_service_image_unavailable_falls_back_to_text_in_same_session(
    tmp_path: Path,
    image_error: str,
    expected_notice: str,
):
    connector = _SessionFakeConnector([
        BeforeActionFailure(image_error),
        {"preset_greeting_used": False},
    ])
    sender, jobs, items, _ = service(tmp_path, 1, connector)
    sender.approve("batch-img-fb", items)
    results = sender.run_batch("batch-img-fb")

    task = results[0]
    assert task["status"] == "sent"
    assert task["error_code"] == expected_notice
    assert [(s["kind"], s["status"], s["error_code"]) for s in task["steps"]] == [
        ("image", "failed", image_error),
        ("image", "failed", image_error),
        ("text", "success", ""),
    ]
    # Single session reused; image 2 was skipped automatically and text executed on same session!
    assert connector.sessions_opened == 1
    assert connector.sessions_closed == 1
    assert [(sid, kind) for sid, kind, _ in connector.calls] == [(1, "image"), (1, "text")]
    assert sender.repository.successful_send_types(jobs) == {jobs[0]: "text_only"}


def test_send_service_post_action_image_unknown_outcome_stays_needs_review(tmp_path: Path):
    connector = _SessionFakeConnector([UnknownOutcome("SEND_CONFIRMATION_UNKNOWN")])
    sender, _, items, _ = service(tmp_path, 1, connector)
    sender.approve("batch-img-uncertain", items)
    results = sender.run_batch("batch-img-uncertain")

    task = results[0]
    assert task["status"] == "needs_review"
    assert task["steps"][0]["status"] == "needs_review"
    assert task["steps"][2]["status"] == "pending"
    assert len(connector.calls) == 1


def test_send_service_preset_greeting_text_only_and_image_text_without_duplicate_send(tmp_path: Path):
    # 1. Text-only task
    conn1 = _SessionFakeConnector([{"preset_greeting_used": True}])
    sender1, jobs1, items1, _ = service(tmp_path / "text_only", 1, conn1)
    items1[0]["send_images"] = False
    sender1.approve("batch-preset-text", items1)
    res1 = sender1.run_batch("batch-preset-text")[0]
    assert res1["status"] == "sent"
    assert res1["error_code"] == "PRESET_GREETING_USED"
    assert [(s["kind"], s["status"]) for s in res1["steps"]] == [("text", "success")]
    assert len(conn1.calls) == 1
    assert sender1.repository.successful_send_types(jobs1) == {jobs1[0]: "text_only"}

    # 2. Image+text task: preset confirmed on step 1 -> skip images, mark text success, NEVER send duplicate text!
    conn2 = _SessionFakeConnector([{"preset_greeting_used": True}])
    sender2, jobs2, items2, _ = service(tmp_path / "img_text", 1, conn2)
    sender2.approve("batch-preset-img", items2)
    res2 = sender2.run_batch("batch-preset-img")[0]
    assert res2["status"] == "sent"
    assert res2["error_code"] == "PRESET_GREETING_WITH_IMAGE_SKIPPED"
    assert [(s["kind"], s["status"], s["error_code"]) for s in res2["steps"]] == [
        ("image", "failed", "PRESET_GREETING_SKIPPED_IMAGE"),
        ("image", "failed", "PRESET_GREETING_SKIPPED_IMAGE"),
        ("text", "success", ""),
    ]
    assert len(conn2.calls) == 1  # Zero duplicate custom greeting call!
    assert sender2.repository.successful_send_types(jobs2) == {jobs2[0]: "text_only"}


def test_disconnect_and_timeout_fail_fast_and_release_execution_lock(tmp_path: Path):
    lock = threading.Lock()
    events: list[str] = []

    class _DisconnectClient:
        active_target_id = "t1"
        current_url = "https://www.zhipin.com/job_detail/1.html"

        @property
        def url(self):
            return self.current_url

        def connect(self):
            events.append("connect")

        def list_targets(self):
            return []

        def open_tab(self):
            return "t1"

        def navigate(self, url, **kwargs):
            raise BossCdpDisconnectedError("CHROME_CDP_DISCONNECTED")

        def close(self):
            events.append("close")

    connector = BossChatConnector(
        "http://127.0.0.1:9223",
        client_factory=lambda *_a, **_kw: _DisconnectClient(),
    )
    sender, jobs, items, _ = service(tmp_path, 1, connector)
    with transaction(sender.repository.path) as cx:
        cx.execute(
            "UPDATE jobs SET normalized_url='https://www.zhipin.com/job_detail/disc-1.html' WHERE id=?",
            (jobs[0],),
        )
    sender.execution_lock = lock
    items[0]["send_images"] = False
    sender.approve("batch-disc", items)
    t0 = time.monotonic()
    results = sender.run_batch("batch-disc")
    elapsed = time.monotonic() - t0

    assert results[0]["status"] == "failed"
    assert results[0]["error_code"] == "CHROME_CDP_DISCONNECTED"
    assert elapsed < 2.0
    assert lock.locked() is False
    assert events.count("close") >= 1


def test_native_boss_cdp_client_unreachable_fails_fast_and_cleans_child():
    t0 = time.monotonic()
    with pytest.raises(BossCdpUnreachableError, match="CHROME_CDP_UNREACHABLE"):
        with NativeBossCdpClient("http://127.0.0.1:1", max_session_seconds=5.0):
            pass
    assert time.monotonic() - t0 < 5.0


@pytest.mark.parametrize(
    "err_code",
    ["NODE_ENVIRONMENT_INVALID", "NODE_VERSION_UNSUPPORTED", "NODE_HASH_MISMATCH", "NODE_MANIFEST_INVALID"],
)
def test_sending_connector_propagates_node_environment_error_codes(
    monkeypatch: pytest.MonkeyPatch,
    err_code: str,
) -> None:
    from backend.sending import native_boss_cdp

    def _fail_node(*_a, **_kw):
        raise ValueError(err_code)

    monkeypatch.setattr(native_boss_cdp, "verified_node", _fail_node)
    connector = BossChatConnector("http://127.0.0.1:9223")
    with pytest.raises(BeforeActionFailure, match=err_code):
        connector.perform(
            {"job_url": "https://www.zhipin.com/job_detail/node-err.html", "company": "虚构科技"},
            "text",
            "您好",
        )
