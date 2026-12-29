from __future__ import annotations

import hashlib
import json
import re
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.collection.repository import canonical_json
from backend.db import connect, transaction
from backend.materials.contract import validate_greeting_only, validate_greeting_safety
from backend.materials.prompts import GREETING_OUTPUT_SCHEMA_VERSION
from backend.settings.key_store import KeyStore
from backend.settings.workspace_prefs import CompanyBlacklistStore, WorkspaceModeStore


_STYLE_FORBIDDEN_WORDS = (
    "您好",
    "看到贵司",
    "非常荣幸",
    "贵司JD",
    "已发送",
    "已经投递",
    "保证胜任",
    "精通所有",
    "一套",
    "两套",
    "亲手做过",
)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _snapshot_tree(root: Path) -> dict[str, str]:
    if not root.exists():
        return {}
    snap: dict[str, str] = {}
    for file_path in sorted(root.rglob("*")):
        if not file_path.is_file():
            continue
        rel = file_path.relative_to(root).as_posix()
        if rel.startswith("sandbox/"):
            continue
        snap[rel] = _sha256_file(file_path)
    return snap


def _setup_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    task_root = tmp_path / "task"
    runtime_root = task_root / "runtime"
    task_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("JOB_WORKBENCH_TASK_ROOT", str(task_root))
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(runtime_root))
    monkeypatch.setenv("JOB_WORKBENCH_ADAPTER_MODE", "production")
    monkeypatch.delenv("JOB_WORKBENCH_BOSS_CDP_URL", raising=False)
    return task_root, runtime_root


def _session_headers(client: TestClient) -> dict[str, str]:
    token = client.get("/api/session").json()["session_token"]
    return {"X-Session-Token": token, "Content-Type": "application/json"}


def _assert_greeting_contract(text: str, evidence_ids: list[str], frozen: dict) -> None:
    raw = canonical_json(
        {
            "schema_version": GREETING_OUTPUT_SCHEMA_VERSION,
            "text": text,
            "evidence_ids": evidence_ids,
        }
    )
    validate_greeting_only(raw, frozen)
    validate_greeting_safety(text)

    for forbidden in _STYLE_FORBIDDEN_WORDS:
        assert forbidden not in text, f"Greeting contains forbidden word {forbidden!r}: {text}"
    for punct in (":", "：", ";", "；"):
        assert punct not in text, f"Greeting contains forbidden punctuation {punct!r}: {text}"

    assert 60 <= len(text) <= 115, f"Greeting length out of range ({len(text)}): {text}"
    sentences = [s for s in re.split(r"[。！？!?]+", text) if s.strip()]
    assert 2 <= len(sentences) <= 4, f"Greeting sentence count invalid ({len(sentences)}): {text}"
    assert text.endswith("？"), f"Greeting must end with Chinese question mark: {text}"
    assert not re.search(r"\d+\s*[kKwW]", text), f"Greeting must not mention salary: {text}"
    assert "138" not in text and "@" not in text, f"Greeting must not leak contact info: {text}"


def test_sandbox_full_lifecycle_isolation_and_consistency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_root, runtime_root = _setup_env(tmp_path, monkeypatch)

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        headers = _session_headers(client)

        # Seed real workspace with a real API key (via acl_setter stub), blacklist, and pure mode=False.
        real_ks = KeyStore(
            app.state.runtime_config.secrets_root,
            task_root,
            app.state.runtime_config.project_root,
            acl_setter=lambda: None,
        )
        real_ks.save("sk-real-secret-9876")
        CompanyBlacklistStore(runtime_root).add_entries(company="真实黑名单公司", reason="real")
        WorkspaceModeStore(runtime_root).save(False)

        before_runtime_snap = _snapshot_tree(runtime_root)
        before_key_hash = _sha256_file(real_ks.path)
        before_overview = client.get("/api/overview/summary").json()
        assert before_overview["readiness"]["sandbox_active"] is False
        assert before_overview["readiness"]["api_key_configured"] is True

        # 1. Enter sandbox
        entered = client.post("/api/sandbox/enter", headers=headers)
        assert entered.status_code == 200
        sb_status = entered.json()
        assert sb_status["active"] is True
        assert sb_status["persona_name"] == "林清远"
        assert sb_status["sandbox_dir_exists"] is True
        assert sb_status["capabilities"]["external_collection"] is False
        assert sb_status["capabilities"]["external_sending"] is False
        assert sb_status["capabilities"]["chat_scan"] is False
        assert sb_status["capabilities"]["real_api_key_mutation"] is False
        assert sb_status["capabilities"]["manual_paste_jd"] is True

        # Idempotent enter
        entered_again = client.post("/api/sandbox/enter", headers=headers)
        assert entered_again.status_code == 200
        assert entered_again.json()["active"] is True

        sandbox_root = runtime_root / "sandbox"
        assert sandbox_root.is_dir()

        # 2. Verify security & readonly protections
        key_status = client.get("/api/settings/api-key").json()
        assert key_status == {
            "configured": False,
            "source": "sandbox",
            "storage": "sandbox_readonly",
            "masked": None,
        }
        cdp_status = client.get("/api/settings/chrome-cdp").json()
        assert cdp_status["sandbox_readonly"] is True
        assert cdp_status["cdp_url"] == "http://127.0.0.1:9223"

        readonly_calls = [
            ("PUT", "/api/settings/api-key", {"api_key": "sk-attempt-1234"}),
            ("DELETE", "/api/settings/api-key", None),
            ("POST", "/api/settings/api-key/test", {}),
            (
                "PUT",
                "/api/settings/model-provider",
                {"provider_id": "deepseek", "base_url": "https://api.deepseek.com", "model": "deepseek-chat"},
            ),
            ("POST", "/api/settings/model-provider/reset", None),
            ("PUT", "/api/settings/chrome-cdp", {"cdp_url": "http://127.0.0.1:9333"}),
            ("POST", "/api/settings/chrome-cdp/test", {"cdp_url": "http://127.0.0.1:9223"}),
        ]
        for method, path, body in readonly_calls:
            resp = client.request(method, path, headers=headers, json=body if body is not None else {})
            assert resp.status_code == 409, f"{method} {path} expected 409 got {resp.status_code}"
            assert resp.json()["error"]["code"] == "SANDBOX_READONLY_SETTING"

        blocked_calls = [
            ("POST", "/api/settings/boss-cities/refresh", None),
            (
                "POST",
                "/api/collection/tasks",
                {
                    "platform": "boss",
                    "search": {"keywords": ["Python"], "cities": ["广州"]},
                },
            ),
            ("POST", "/api/collection/tasks/fake-task/run", None),
            ("POST", "/api/collection/tasks/fake-task/continue", None),
            (
                "POST",
                "/api/sending/approvals",
                {
                    "batch_id": "approval-sandbox-01",
                    "items": [
                        {
                            "job_id": 1,
                            "resume_version_id": "resume_sb_job_1",
                            "greeting_version_id": "greeting_sb_job_1",
                            "send_images": False,
                        }
                    ],
                },
            ),
            ("POST", "/api/sending/batches/b1/run", None),
            ("POST", "/api/sending/batches/b1/continue", None),
            ("POST", "/api/sending/tasks/t1/continue", None),
            ("POST", "/api/monitoring/chat-replies/scan", None),
        ]
        for method, path, body in blocked_calls:
            resp = client.request(method, path, headers=headers, json=body if body is not None else {})
            assert resp.status_code == 409, f"{method} {path} expected 409 got {resp.status_code}"
            assert resp.json()["error"]["code"] == "SANDBOX_EXTERNAL_ACTION_BLOCKED"

        # 3. Verify 100% cross-module consistency
        summary = client.get("/api/overview/summary").json()
        assert summary["readiness"]["sandbox_active"] is True
        assert summary["readiness"]["profile_ready"] is True
        assert summary["readiness"]["boss_connector_enabled"] is True
        assert summary["readiness"]["api_key_configured"] is False
        assert summary["readiness"]["adapter_mode"] == "fixture"

        funnel = summary["funnel"]
        assert funnel["active_jobs"] == 10
        assert funnel["screened_jobs"] == 10
        assert funnel["passed_jobs"] == 8
        assert funnel["early_exit_jobs"] == 1
        assert funnel["contacted_jobs"] == 5
        assert funnel["replied_jobs"] == 3
        assert funnel["reply_rate"] == 0.6
        assert funnel["threshold"] == 75
        assert funnel["status_counts"] == {
            "pending_contact": 3,
            "awaiting_reply": 1,
            "communicating": 1,
            "interviewable": 1,
            "offer": 1,
            "rejected": 1,
            "hidden": 0,
            "early_exit": 1,
        }

        # Usage ledger arithmetic & stage counts
        usage = summary["model_usage"]["all_time"]
        assert usage["by_stage"]["screening"]["call_count"] == 10
        assert usage["by_stage"]["resume_selection"]["call_count"] == 4
        assert usage["by_stage"]["greeting"]["call_count"] == 6
        assert usage["call_count"] == 20
        assert usage["success_count"] + usage["failed_count"] == usage["call_count"]
        assert usage["prompt_cache_hit_tokens"] + usage["prompt_cache_miss_tokens"] == usage["prompt_tokens"]
        assert usage["prompt_tokens"] + usage["completion_tokens"] == usage["total_tokens"]
        assert summary["model_usage"]["last_7_days"]["call_count"] == 20

        # Diagnostics consistency
        diag = client.get("/api/overview/diagnostics?min_score=80&stale_days=5").json()
        assert diag["funnel"]["active_jobs"] == 10
        assert diag["funnel"]["screened_jobs"] == 10
        assert diag["funnel"]["passed_jobs"] == 8
        assert diag["funnel"]["early_exit_jobs"] == 1
        assert diag["funnel"]["contacted_jobs"] == 5
        assert diag["funnel"]["replied_jobs"] == 3
        assert diag["high_score_rejections"]["total_count"] == 2
        assert diag["high_score_rejections"]["rejected_count"] == 1
        assert diag["high_score_rejections"]["stale_no_reply_count"] == 1
        gap_labels = {item["label"] for item in diag["hard_gap_diagnostics"]["items"]}
        assert "模型微调与 LoRA 训练经验" in gap_labels
        assert "Kubernetes 大规模推理部署" in gap_labels

        # Review board & records consistency
        for key, expected_cnt in funnel["status_counts"].items():
            board_res = client.get(f"/api/reviews/board?status={key}").json()
            assert board_res["total"] == expected_cnt, f"board status={key} expected {expected_cnt} got {board_res['total']}"

        records = client.get("/api/reviews/records?page_size=50").json()
        assert len(records["items"]) == 10
        assert app.state.sandbox_manager.last_seed_stats is not None
        print("SEED_STATS:", json.dumps(app.state.sandbox_manager.last_seed_stats, ensure_ascii=False, default=str))

        # HR replies consistency with DB jobs
        replies = summary["recent_hr_replies"]
        assert len(replies) == 2
        jobs_by_id = {item["job_id"]: item for item in records["items"]}
        for reply in replies:
            matched = jobs_by_id[reply["job_id"]]
            assert reply["company"] == matched["company"]
            assert reply["title"] == matched["title"]

        # 4. Verify 4 resumes exist, downloadable PDF/PNG, theme reflow works, and 6 greetings pass contract
        resume_count = 0
        greeting_count = 0
        interview_job_id = None
        reflow_target: dict | None = None

        for rec in records["items"]:
            jid = rec["job_id"]
            history = client.get(f"/api/materials/jobs/{jid}/history").json()
            if rec["title"] == "AI 应用全栈工程师":
                interview_job_id = jid
            for req_row in history:
                for rv in req_row.get("resume_versions") or []:
                    resume_count += 1
                    rid = rv["id"]
                    pdf_resp = client.get(f"/api/materials/resumes/{rid}/download/pdf")
                    assert pdf_resp.status_code == 200
                    assert pdf_resp.content.startswith(b"%PDF")
                    png_resp = client.get(f"/api/materials/resumes/{rid}/download/png/1")
                    assert png_resp.status_code == 200
                    assert png_resp.content.startswith(b"\x89PNG")
                    if reflow_target is None:
                        reflow_target = {"resume_version_id": rid, "expected_current_resume_id": rid}
                for gv in req_row.get("greeting_versions") or []:
                    greeting_count += 1
                    _assert_greeting_contract(gv["text"], gv["evidence_ids"], req_row["frozen_input"])

        assert resume_count == 4
        assert greeting_count == 6
        assert interview_job_id is not None

        # Verify interview records on #1
        iv_records = client.get(f"/api/materials/jobs/{interview_job_id}/interview/records").json()
        assert len(iv_records["items"]) == 2
        assert any(len(item["exposed_gaps"]) >= 2 for item in iv_records["items"])
        assert len(iv_records["aggregated_exposed_gaps"]) >= 2

        # Verify theme reflow on a seeded resume
        assert reflow_target is not None
        reflow_resp = client.post(
            "/api/materials/resumes/reflow",
            headers=headers,
            json={
                **reflow_target,
                "font_size_px": 12.0,
                "line_height": 1.42,
                "page_margin_mm": 11,
                "theme_id": "classic-blue",
            },
        )
        assert reflow_resp.status_code == 200
        assert reflow_resp.json()["id"] != reflow_target["resume_version_id"]

        # 5. Manual paste JD works inside sandbox and does not leak to real workspace
        paste_resp = client.post(
            "/api/collection/manual-jobs",
            headers=headers,
            json={
                "title": "沙盒新增测试岗位",
                "company": "沙盒临时科技有限公司",
                "city": "广州",
                "salary": "20K-25K",
                "jd_text": (
                    "岗位职责：\n"
                    "1. 负责 Python FastAPI 服务与 Vue 3 管理后台开发与性能优化。\n"
                    "2. 参与 AI 问答检索链路迭代与自动化测试建设。\n"
                    "任职要求：\n"
                    "1. 3年以上全栈开发经验，熟悉 PostgreSQL、Redis 与 Docker。\n"
                    "2. 具备良好的沟通与问题排查能力。"
                ),
            },
        )
        assert paste_resp.status_code == 200
        assert client.get("/api/overview/summary").json()["funnel"]["active_jobs"] == 11

        # 6. Reset sandbox restores initial 10 jobs cleanly
        reset_resp = client.post("/api/sandbox/reset", headers=headers)
        assert reset_resp.status_code == 200
        assert reset_resp.json()["active"] is True
        assert client.get("/api/overview/summary").json()["funnel"]["active_jobs"] == 10

        # Real workspace files & API key remain byte-for-byte unchanged during sandbox session
        assert _snapshot_tree(runtime_root) == before_runtime_snap
        assert _sha256_file(real_ks.path) == before_key_hash

        # 7. Exit sandbox switches back to real workspace and deletes sandbox directory completely
        exit_resp = client.post("/api/sandbox/exit", headers=headers)
        assert exit_resp.status_code == 200
        exit_data = exit_resp.json()
        assert exit_data["active"] is False
        assert exit_data["sandbox_dir_exists"] is False
        assert not sandbox_root.exists()

        after_overview = client.get("/api/overview/summary").json()
        assert after_overview["readiness"]["sandbox_active"] is False
        assert after_overview["readiness"]["api_key_configured"] is True
        assert after_overview["funnel"]["active_jobs"] == 0
        assert _snapshot_tree(runtime_root) == before_runtime_snap
        assert _sha256_file(real_ks.path) == before_key_hash


def test_sandbox_enter_blocked_when_real_workspace_has_active_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_env(tmp_path, monkeypatch)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        headers = _session_headers(client)
        db_path = app.state.runtime_config.database_path
        with transaction(db_path) as cx:
            cx.execute(
                """INSERT INTO review_batches(
                    id, mode, selection_snapshot_json, selection_snapshot_sha256,
                    concurrency_limit, status, created_at
                ) VALUES('active-batch', 'fake', '[]', ?, 1, 'running', '2026-12-01T10:00:00+08:00')""",
                (hashlib.sha256(b"[]").hexdigest(),),
            )
        resp = client.post("/api/sandbox/enter", headers=headers)
        assert resp.status_code == 409
        assert resp.json()["error"]["code"] == "SANDBOX_ACTIVE_TASK_CONFLICT"
        assert client.get("/api/sandbox/status").json()["active"] is False


def test_sandbox_reset_transition_never_exposes_real_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.sandbox.manager as sb_manager

    task_root, runtime_root = _setup_env(tmp_path, monkeypatch)
    real_seed = sb_manager.seed_linqingyuan_sandbox
    entered_reset_seed = threading.Event()
    allow_reset_finish = threading.Event()
    pause_on_next_seed = {"armed": False}

    def _controlled_seed(sandbox_root: Path, config):
        if pause_on_next_seed["armed"]:
            entered_reset_seed.set()
            assert allow_reset_finish.wait(timeout=15), "timed out waiting to release reset"
        return real_seed(sandbox_root, config)

    monkeypatch.setattr(sb_manager, "seed_linqingyuan_sandbox", _controlled_seed)

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        headers = _session_headers(client)

        real_ks = KeyStore(
            app.state.runtime_config.secrets_root,
            task_root,
            app.state.runtime_config.project_root,
            acl_setter=lambda: None,
        )
        real_ks.save("sk-real-secret-reset-guard")
        blacklist_store = CompanyBlacklistStore(runtime_root)
        blacklist_store.add_entries(company="真实黑名单公司", reason="real")
        app.state.chrome_cdp_store.save("http://127.0.0.1:9444")

        before_runtime_snap = _snapshot_tree(runtime_root)
        before_blacklist_sha = _sha256_file(blacklist_store.path)
        before_db_sha = _sha256_file(app.state.runtime_config.database_path)

        # Enter sandbox normally first
        assert client.post("/api/sandbox/enter", headers=headers).status_code == 200

        # Arm pause for reset() seed window and run reset in background thread
        pause_on_next_seed["armed"] = True
        reset_result: dict[str, int] = {}

        def _do_reset() -> None:
            resp = client.post("/api/sandbox/reset", headers=headers)
            reset_result["status_code"] = resp.status_code

        thread = threading.Thread(target=_do_reset, daemon=True)
        thread.start()
        try:
            assert entered_reset_seed.wait(timeout=10), "reset never entered seed window"
            assert getattr(app.state, "sandbox_resetting", False) is True

            # Concurrent requests during reset must NEVER see real key/CDP/DB or mutate real state.
            key_resp = client.get("/api/settings/api-key")
            assert key_resp.status_code == 409
            assert key_resp.json()["error"]["code"] == "SANDBOX_RESETTING"
            assert app.state.key_store.status()["configured"] is False

            cdp_resp = client.get("/api/settings/chrome-cdp")
            assert cdp_resp.status_code == 409
            assert cdp_resp.json()["error"]["code"] == "SANDBOX_RESETTING"
            assert app.state.chrome_cdp_store.effective_url() != "http://127.0.0.1:9444"

            summary_resp = client.get("/api/overview/summary")
            assert summary_resp.status_code == 409
            assert summary_resp.json()["error"]["code"] == "SANDBOX_RESETTING"

            bl_resp = client.post(
                "/api/settings/company-blacklist",
                headers=headers,
                json={"company": "绝不能写入真实黑名单的公司", "reason": "test"},
            )
            assert bl_resp.status_code == 409
            assert bl_resp.json()["error"]["code"] == "SANDBOX_RESETTING"

            # Verify /api/sandbox/status remains readable during reset
            status_resp = client.get("/api/sandbox/status")
            assert status_resp.status_code == 200
            assert status_resp.json()["active"] is True

            assert _sha256_file(blacklist_store.path) == before_blacklist_sha
            assert _sha256_file(app.state.runtime_config.database_path) == before_db_sha
        finally:
            allow_reset_finish.set()
            thread.join(timeout=30)

        assert reset_result.get("status_code") == 200
        assert getattr(app.state, "sandbox_resetting", False) is False

        # After reset finishes, normal sandbox endpoints work and real workspace is untouched
        after_summary = client.get("/api/overview/summary")
        assert after_summary.status_code == 200
        assert after_summary.json()["readiness"]["sandbox_active"] is True
        assert after_summary.json()["funnel"]["active_jobs"] == 10
        assert _snapshot_tree(runtime_root) == before_runtime_snap

        assert client.post("/api/sandbox/exit", headers=headers).status_code == 200
        assert _snapshot_tree(runtime_root) == before_runtime_snap

