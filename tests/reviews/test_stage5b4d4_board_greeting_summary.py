from __future__ import annotations

import sqlite3
from pathlib import Path

from backend.collection.repository import canonical_json, sha256_text
from backend.db import connect, transaction
from backend.reviews.repository import ReviewRepository
from backend.reviews.service import ReviewService
from tests.support.review_fixtures import stage4_database, valid_response


class _ValidReviewer:
    def review(self, request):
        return valid_response(request.review_input)


def _seed_material_request(cx: sqlite3.Connection, req_id: str, job_id: int) -> None:
    job = cx.execute(
        "SELECT current_detail_version_id, current_preparation_id FROM jobs WHERE id=?",
        (job_id,),
    ).fetchone()
    fact_id = str(cx.execute("SELECT id FROM candidate_fact_versions ORDER BY seq DESC LIMIT 1").fetchone()["id"])
    pref_id = str(cx.execute("SELECT id FROM job_preference_versions ORDER BY seq DESC LIMIT 1").fetchone()["id"])
    sel_row = cx.execute("SELECT id FROM resume_selection_versions ORDER BY seq DESC LIMIT 1").fetchone()
    if sel_row is None:
        sel_payload = canonical_json({"schema_version": 1, "sections": []})
        sel_id = "sel_d4_test"
        cx.execute(
            "INSERT INTO resume_selection_versions(id, fact_version_id, schema_version, payload_json, payload_sha256, created_at) "
            "VALUES(?, ?, 1, ?, ?, '2026-12-07T09:00:00+08:00')",
            (sel_id, fact_id, sel_payload, sha256_text(sel_payload)),
        )
    else:
        sel_id = str(sel_row["id"])
    frozen = canonical_json({"job_id": job_id})
    layout = canonical_json({"page_limit": 2})
    cx.execute(
        """INSERT INTO material_requests(
            id, job_id, detail_version_id, preparation_id, fact_version_id, preference_version_id,
            selection_version_id, mode, request_kind, status, resume_status, greeting_status,
            frozen_input_json, frozen_input_sha256, layout_json, created_at
        ) VALUES(?, ?, ?, ?, ?, ?, ?, 'fake', 'both', 'completed', 'success', 'success', ?, ?, ?, '2026-12-07T09:05:00+08:00')""",
        (
            req_id,
            job_id,
            int(job["current_detail_version_id"]),
            int(job["current_preparation_id"]),
            fact_id,
            pref_id,
            sel_id,
            frozen,
            sha256_text(frozen),
            layout,
        ),
    )


def _seed_resume(cx: sqlite3.Connection, resume_id: str, req_id: str) -> None:
    content = canonical_json({"summary": "测试简历"})
    artifact = canonical_json({"pages": []})
    cx.execute(
        """INSERT INTO resume_versions(
            id, request_id, content_json, content_sha256, artifact_json, artifact_sha256, created_at
        ) VALUES(?, ?, ?, ?, ?, ?, '2026-12-07T09:06:00+08:00')""",
        (resume_id, req_id, content, sha256_text(content), artifact, sha256_text(artifact)),
    )


def _seed_greeting(
    cx: sqlite3.Connection,
    greeting_id: str,
    req_id: str,
    text: str,
    *,
    review_status: str = "ready",
    resume_id: str | None = None,
) -> None:
    ev = canonical_json([])
    payload = canonical_json({"text": text, "review_status": review_status})
    cx.execute(
        """INSERT INTO greeting_versions(
            id, request_id, resume_version_id, source, text, evidence_ids_json,
            review_status, payload_sha256, created_at
        ) VALUES(?, ?, ?, 'manual', ?, ?, ?, ?, '2026-12-07T09:07:00+08:00')""",
        (greeting_id, req_id, resume_id, text, ev, review_status, sha256_text(payload)),
    )


def test_board_enriches_latest_greeting_and_latest_resume_id_without_n_plus_1(tmp_path: Path) -> None:
    db_path = stage4_database(tmp_path, 4)
    repo = ReviewRepository(db_path)
    svc = ReviewService(repo, _ValidReviewer())
    batch = svc.create_batch(mode="fake", job_ids=[1, 2, 3, 4], quantity=None, search="")
    svc.run(batch["id"])
    assert svc.wait(batch["id"])["counts"]["success"] == 4

    with transaction(db_path) as cx:
        # Job 1: two requests with older & newer resume + greeting versions -> must pick latest seq
        _seed_material_request(cx, "req_j1_a", 1)
        _seed_resume(cx, "res_j1_old", "req_j1_a")
        _seed_greeting(cx, "gr_j1_old", "req_j1_a", "旧版招呼语", review_status="needs_edit", resume_id="res_j1_old")
        _seed_material_request(cx, "req_j1_b", 1)
        _seed_resume(cx, "res_j1_new", "req_j1_b")
        _seed_greeting(cx, "gr_j1_new", "req_j1_b", "您好，我有 5 年分布式后端经验，非常匹配贵司岗位。", review_status="ready", resume_id="res_j1_new")

        # Job 2: greeting only (ready), no resume
        _seed_material_request(cx, "req_j2", 2)
        _seed_greeting(cx, "gr_j2_ready", "req_j2", "您好，看到贵司招聘信息，期待进一步沟通。", review_status="ready")

        # Job 3: greeting exists but status is needs_edit
        _seed_material_request(cx, "req_j3", 3)
        _seed_greeting(cx, "gr_j3_edit", "req_j3", "待人工核对的招呼语草稿", review_status="needs_edit")

        # Job 4: no materials at all

    board = repo.board(search="", sort="score", page=1, page_size=20, status="pending_contact")
    by_job = {item["job_id"]: item for item in board["items"]}
    assert set(by_job.keys()) == {1, 2, 3, 4}

    assert by_job[1]["latest_greeting"] == {
        "id": "gr_j1_new",
        "text": "您好，我有 5 年分布式后端经验，非常匹配贵司岗位。",
        "review_status": "ready",
    }
    assert by_job[1]["latest_resume_id"] == "res_j1_new"

    assert by_job[2]["latest_greeting"] == {
        "id": "gr_j2_ready",
        "text": "您好，看到贵司招聘信息，期待进一步沟通。",
        "review_status": "ready",
    }
    assert by_job[2]["latest_resume_id"] is None

    assert by_job[3]["latest_greeting"] == {
        "id": "gr_j3_edit",
        "text": "待人工核对的招呼语草稿",
        "review_status": "needs_edit",
    }
    assert by_job[3]["latest_resume_id"] is None

    assert by_job[4]["latest_greeting"] is None
    assert by_job[4]["latest_resume_id"] is None

    # Verify zero N+1: greeting_versions and resume_versions are each queried AT MOST once in board()
    executed_sql: list[str] = []
    orig_connect = connect

    def traced_connect(path: Path) -> sqlite3.Connection:
        cx = orig_connect(path)
        cx.set_trace_callback(executed_sql.append)
        return cx

    import backend.reviews.repository as repo_mod

    old_connect = repo_mod.connect
    repo_mod.connect = traced_connect  # type: ignore[assignment]
    try:
        repo.board(search="", sort="score", page=1, page_size=20, status="pending_contact")
    finally:
        repo_mod.connect = old_connect  # type: ignore[assignment]

    greeting_queries = [sql for sql in executed_sql if "FROM greeting_versions" in sql]
    resume_queries = [sql for sql in executed_sql if "FROM resume_versions" in sql]
    assert len(greeting_queries) == 1
    assert len(resume_queries) == 1
