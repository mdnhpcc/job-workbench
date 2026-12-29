from __future__ import annotations

import pytest

from backend.db import connect
from backend.sending.repository import SendConflict, SendRepository
from backend.reviews.repository import ReviewRepository
from backend.reviews.reviewer import ReviewInvocationError
from backend.reviews.service import ReviewService
from tests.support.review_fixtures import stage4_database, valid_response
from tests.support.sending_fixtures import service


def test_six_states_history_hide_restore_and_send_note(tmp_path):
    sender, jobs, items, _ = service(tmp_path, 1)
    repo = sender.repository
    assert repo.status_for_jobs(jobs)[jobs[0]]["status"] == "pending_contact"
    seq = 0
    for state in ("awaiting_reply", "communicating", "interviewable", "rejected"):
        value = repo.followup(jobs[0], state, seq)
        seq = value["version_seq"]
    hidden = repo.followup(jobs[0], "hidden", seq)
    assert hidden["status"] == "hidden"
    with pytest.raises(SendConflict, match="JOB_HIDDEN"):
        sender.approve("approval-hidden01", items)
    restored = repo.followup(jobs[0], "restore", hidden["version_seq"])
    assert restored["status"] == "rejected"
    item = {**items[0], "send_images": False}
    sender.approve("approval-follow01", [item])
    sender.run_batch("approval-follow01")
    # Send from non-pending_contact preserves the manual follow-up status; send from pending_contact advances to awaiting_reply.
    assert repo.status_for_jobs(jobs)[jobs[0]]["status"] == "rejected"
    sender2, jobs2, items2, _ = service(tmp_path / "pending", 1)
    sender2.approve("approval-follow02", [{**items2[0], "send_images": False}])
    sender2.run_batch("approval-follow02")
    assert sender2.repository.status_for_jobs(jobs2)[jobs2[0]]["status"] == "awaiting_reply"
    with connect(sender2.repository.path) as cx:
        statuses = [row[0] for row in cx.execute("SELECT status FROM job_followup_status_versions WHERE job_id=? ORDER BY seq", (jobs2[0],))]
        note = cx.execute("SELECT note FROM job_followup_status_versions WHERE job_id=? ORDER BY seq DESC LIMIT 1", (jobs2[0],)).fetchone()[0]
    assert statuses == ["awaiting_reply"]
    assert note == "仅文字"


def test_status_compare_and_swap(tmp_path):
    sender, jobs, _, _ = service(tmp_path, 1)
    repo = sender.repository
    repo.followup(jobs[0], "awaiting_reply", 0)
    with pytest.raises(SendConflict, match="FOLLOWUP_VERSION_CONFLICT"):
        repo.followup(jobs[0], "rejected", 0)


def test_followup_history_stays_visible_after_threshold_and_rescreen_failure(tmp_path):
    path = stage4_database(tmp_path, 1)
    reviews = ReviewRepository(path)

    class Reviewer:
        def review(self, request):
            return valid_response(request.review_input)

    review_service = ReviewService(reviews, Reviewer())
    batch = review_service.create_batch(mode="fake", job_ids=[1], quantity=None, search="")
    review_service.run(batch["id"])
    assert review_service.wait(batch["id"])["status"] == "completed"
    followup = SendRepository(path)
    followup.followup(1, "awaiting_reply", 0)
    policy = reviews.current_policy()
    reviews.save_policy(policy["id"], {"threshold": 100, "single_day_off_adjustment": -20, "double_day_off_adjustment": 0, "alternate_weekends_adjustment": 0, "full_insurance_housing_fund_adjustment": 0, "bonus_preference_points": 0, "bonus_preference_cap": 10})
    class FailingReviewer:
        def review(self, request):
            raise ReviewInvocationError("CONNECT_ERROR")

    review_service.reviewer = FailingReviewer()
    failed = review_service.create_batch(mode="fake", job_ids=[1], quantity=None, search="")
    review_service.run(failed["id"])
    assert review_service.wait(failed["id"])["status"] == "completed"
    assert reviews.board(search="", sort="status_updated", page=1, page_size=10)["items"] == []
    item = reviews.board(search="", sort="status_updated", page=1, page_size=10, status="awaiting_reply")["items"][0]
    assert item["followup"]["status"] == "awaiting_reply" and item["latest_failure"] == "CONNECT_ERROR"


def test_direct_awaiting_to_interviewable_and_undo_restore_audit_trail(tmp_path):
    from backend.db import transaction
    from backend.sending.repository import SendIntegrityError

    sender, jobs, _, _ = service(tmp_path, 3)
    repo = sender.repository
    job_a, job_b, job_c = jobs

    # 1. Direct awaiting_reply -> interviewable and undo back to awaiting_reply -> undo back to pending_contact
    v1 = repo.followup(job_a, "awaiting_reply", 0)
    assert v1["status"] == "awaiting_reply" and v1["previous_status"] == "pending_contact"

    v2 = repo.followup(job_a, "interviewable", v1["version_seq"])
    assert v2["status"] == "interviewable" and v2["previous_status"] == "awaiting_reply"

    v3 = repo.followup(job_a, "restore", v2["version_seq"])
    assert v3["status"] == "awaiting_reply" and v3["previous_status"] == "interviewable"
    assert v3["version_seq"] > v2["version_seq"]

    # Stale CAS version fails on restore
    with pytest.raises(SendConflict, match="FOLLOWUP_VERSION_CONFLICT"):
        repo.followup(job_a, "restore", v2["version_seq"])

    # Undo from awaiting_reply (when preceded by pending_contact) returns to pending_contact
    b1 = repo.followup(job_b, "awaiting_reply", 0)
    b2 = repo.followup(job_b, "restore", b1["version_seq"])
    assert b2["status"] == "pending_contact" and b2["previous_status"] == "awaiting_reply"
    # Cannot restore from pending_contact
    with pytest.raises(SendConflict, match="FOLLOWUP_TRANSITION_INVALID"):
        repo.followup(job_b, "restore", b2["version_seq"])

    # 2. Undo from communicating and rejected preserves append-only history
    b3 = repo.followup(job_b, "awaiting_reply", b2["version_seq"])
    b4 = repo.followup(job_b, "communicating", b3["version_seq"])
    b5 = repo.followup(job_b, "restore", b4["version_seq"])
    assert b5["status"] == "awaiting_reply" and b5["previous_status"] == "communicating"

    b6 = repo.followup(job_b, "rejected", b5["version_seq"])
    b7 = repo.followup(job_b, "restore", b6["version_seq"])
    assert b7["status"] == "awaiting_reply" and b7["previous_status"] == "rejected"

    # 3. Legacy non-hidden row with NULL previous_status falls back to pending_contact on undo
    c1 = repo.followup(job_c, "awaiting_reply", 0)
    with transaction(repo.path) as cx:
        cx.execute("UPDATE job_followup_status_versions SET previous_status=NULL WHERE seq=?", (c1["version_seq"],))
    c2 = repo.followup(job_c, "restore", c1["version_seq"])
    assert c2["status"] == "pending_contact" and c2["previous_status"] == "awaiting_reply"

    # 4. Hide + restore preserves previous_status; subsequent restore whose previous_status is 'hidden' is rejected safely
    c3 = repo.followup(job_c, "awaiting_reply", c2["version_seq"])
    c4 = repo.followup(job_c, "hidden", c3["version_seq"])
    c5 = repo.followup(job_c, "restore", c4["version_seq"])
    assert c5["status"] == "awaiting_reply" and c5["previous_status"] == "hidden"
    with pytest.raises(SendIntegrityError, match="FOLLOWUP_RESTORE_STATUS_INVALID"):
        repo.followup(job_c, "restore", c5["version_seq"])

    # Verify full append-only audit trail for job_a
    with connect(repo.path) as cx:
        rows = cx.execute(
            "SELECT status, previous_status, source FROM job_followup_status_versions WHERE job_id=? ORDER BY seq ASC",
            (job_a,),
        ).fetchall()
    assert [(r["status"], r["previous_status"], r["source"]) for r in rows] == [
        ("awaiting_reply", "pending_contact", "manual"),
        ("interviewable", "awaiting_reply", "manual"),
        ("awaiting_reply", "interviewable", "manual"),
    ]


def test_transition_to_rejected_and_restore_undo(tmp_path):
    sender, jobs, _, _ = service(tmp_path, 6)
    repo = sender.repository
    j_pending, j_await, j_comm, j_interview, j_rej, j_hidden = jobs

    # Seed each status
    v_await = repo.followup(j_await, "awaiting_reply", 0)
    v_comm_1 = repo.followup(j_comm, "awaiting_reply", 0)
    repo.followup(j_comm, "communicating", v_comm_1["version_seq"])
    v_int_1 = repo.followup(j_interview, "awaiting_reply", 0)
    repo.followup(j_interview, "interviewable", v_int_1["version_seq"])
    v_rej_1 = repo.followup(j_rej, "awaiting_reply", 0)
    repo.followup(j_rej, "rejected", v_rej_1["version_seq"])
    repo.followup(j_hidden, "hidden", 0)

    # Non-existent job & disallowed statuses return None without writing
    assert repo.transition_to_rejected(999999, "missing") is None
    for jid in (j_pending, j_interview, j_rej, j_hidden):
        before = repo.status_for_jobs([jid])[jid]
        assert repo.transition_to_rejected(jid, "should-not-write") is None
        assert repo.status_for_jobs([jid])[jid] == before

    # awaiting_reply -> rejected, then one-click restore back to awaiting_reply
    res_await = repo.transition_to_rejected(j_await, "  监测到 HR 明确拒绝（已自动标记，可撤回）  ")
    assert res_await is not None
    assert res_await["job_id"] == j_await
    assert res_await["status"] == "rejected"
    assert res_await["previous_status"] == "awaiting_reply"
    assert res_await["version_seq"] > v_await["version_seq"]
    # Second call is idempotent no-op
    assert repo.transition_to_rejected(j_await, "repeat") is None

    restored_await = repo.followup(j_await, "restore", res_await["version_seq"])
    assert restored_await["status"] == "awaiting_reply"
    assert restored_await["previous_status"] == "rejected"

    # communicating -> rejected, then one-click restore back to communicating
    res_comm = repo.transition_to_rejected(j_comm, "监测到 HR 明确拒绝（已自动标记，可撤回）")
    assert res_comm is not None
    assert res_comm["status"] == "rejected"
    assert res_comm["previous_status"] == "communicating"
    restored_comm = repo.followup(j_comm, "restore", res_comm["version_seq"])
    assert restored_comm["status"] == "communicating"
    assert restored_comm["previous_status"] == "rejected"

    with connect(repo.path) as cx:
        row = cx.execute(
            "SELECT status, previous_status, source, note FROM job_followup_status_versions WHERE seq=?",
            (res_await["version_seq"],),
        ).fetchone()
        assert row["status"] == "rejected"
        assert row["previous_status"] == "awaiting_reply"
        assert row["source"] == "send"
        assert row["note"] == "监测到 HR 明确拒绝（已自动标记，可撤回）"


def test_followup_resume_version_binding_validation_and_http_api(tmp_path, monkeypatch):
    import json
    from fastapi.testclient import TestClient
    from backend.app import app
    from backend.db import transaction

    sender, jobs, items, _ = service(tmp_path, 2)
    repo = sender.repository
    job1, job2 = jobs[0], jobs[1]
    resume1 = items[0]["resume_version_id"]
    resume2 = items[1]["resume_version_id"]

    # Disallowed target status (hidden, rejected, restore) rejects resume_version_id
    with pytest.raises(SendConflict, match="RESUME_BINDING_NOT_ALLOWED_FOR_STATUS"):
        repo.followup(job1, "hidden", 0, resume_version_id=resume1)

    # Wrong job's resume or nonexistent resume rejected
    with pytest.raises(SendConflict, match="RESUME_VERSION_INVALID_FOR_JOB"):
        repo.followup(job1, "awaiting_reply", 0, resume_version_id=resume2)
    with pytest.raises(SendConflict, match="RESUME_VERSION_INVALID_FOR_JOB"):
        repo.followup(job1, "awaiting_reply", 0, resume_version_id="resume-does-not-exist")

    # Valid binding on awaiting_reply -> surfaced in status_for_jobs
    bound = repo.followup(job1, "awaiting_reply", 0, resume_version_id=resume1)
    assert bound["status"] == "awaiting_reply"
    assert bound["resume_version_id"] == resume1
    assert repo.status_for_jobs([job1, job2])[job1]["resume_version_id"] == resume1
    assert repo.status_for_jobs([job1, job2])[job2]["resume_version_id"] is None

    # Rejected status cannot bind resume
    with pytest.raises(SendConflict, match="RESUME_BINDING_NOT_ALLOWED_FOR_STATUS"):
        repo.followup(job1, "rejected", bound["version_seq"], resume_version_id=resume1)

    # Cleaned artifact resume cannot be bound
    with transaction(repo.path) as cx:
        raw_art = cx.execute("SELECT artifact_json FROM resume_versions WHERE id=?", (resume2,)).fetchone()[0]
        art = json.loads(raw_art)
        art["cleanup"] = {"status": "cleaned", "error": ""}
        cx.execute("UPDATE resume_versions SET artifact_json=? WHERE id=?", (json.dumps(art), resume2))
    with pytest.raises(SendConflict, match="RESUME_VERSION_INVALID_FOR_JOB"):
        repo.followup(job2, "awaiting_reply", 0, resume_version_id=resume2)

    # HTTP route round-trip (200 & 409)
    monkeypatch.setattr(app.state, "send_service", sender, raising=False)
    client = TestClient(app, base_url="http://127.0.0.1:8000")
    token = client.get("/api/session").json()["session_token"]

    ok_res = client.post(
        f"/api/sending/jobs/{job1}/followup",
        headers={"X-Session-Token": token},
        json={"status": "communicating", "expected_version_seq": bound["version_seq"], "resume_version_id": resume1},
    )
    assert ok_res.status_code == 200
    assert ok_res.json()["resume_version_id"] == resume1

    bad_res = client.post(
        f"/api/sending/jobs/{job1}/followup",
        headers={"X-Session-Token": token},
        json={"status": "rejected", "expected_version_seq": ok_res.json()["version_seq"], "resume_version_id": resume1},
    )
    assert bad_res.status_code == 409
    assert bad_res.json()["error"]["code"] == "RESUME_BINDING_NOT_ALLOWED_FOR_STATUS"


def test_offer_followup_transitions_reject_shortcuts_and_no_interviewing(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app import app

    sender, jobs, items, _ = service(tmp_path, 2)
    repo = sender.repository
    job1, job2 = jobs[0], jobs[1]
    resume1 = items[0]["resume_version_id"]

    # Cannot jump directly to offer from pending_contact, awaiting_reply, or communicating
    with pytest.raises(SendConflict, match="FOLLOWUP_TRANSITION_INVALID"):
        repo.followup(job1, "offer", 0)
    v1 = repo.followup(job1, "awaiting_reply", 0)
    with pytest.raises(SendConflict, match="FOLLOWUP_TRANSITION_INVALID"):
        repo.followup(job1, "offer", v1["version_seq"])
    v2 = repo.followup(job1, "communicating", v1["version_seq"])
    with pytest.raises(SendConflict, match="FOLLOWUP_TRANSITION_INVALID"):
        repo.followup(job1, "offer", v2["version_seq"])

    # interviewing is not a supported transition
    with pytest.raises(SendConflict, match="FOLLOWUP_TRANSITION_INVALID"):
        repo.followup(job1, "interviewing", v2["version_seq"])

    # interviewable -> offer succeeds; resume binding is not allowed on offer
    v3 = repo.followup(job1, "interviewable", v2["version_seq"])
    with pytest.raises(SendConflict, match="RESUME_BINDING_NOT_ALLOWED_FOR_STATUS"):
        repo.followup(job1, "offer", v3["version_seq"], resume_version_id=resume1)

    v4 = repo.followup(job1, "offer", v3["version_seq"])
    assert v4["status"] == "offer" and v4["previous_status"] == "interviewable"

    # offer -> restore returns to interviewable
    v5 = repo.followup(job1, "restore", v4["version_seq"])
    assert v5["status"] == "interviewable" and v5["previous_status"] == "offer"

    # offer -> rejected -> restore returns to offer; offer -> hidden -> restore returns to offer
    v6 = repo.followup(job1, "offer", v5["version_seq"])
    v7 = repo.followup(job1, "rejected", v6["version_seq"])
    assert v7["status"] == "rejected" and v7["previous_status"] == "offer"
    v8 = repo.followup(job1, "restore", v7["version_seq"])
    assert v8["status"] == "offer" and v8["previous_status"] == "rejected"

    v9 = repo.followup(job1, "hidden", v8["version_seq"])
    assert v9["status"] == "hidden" and v9["previous_status"] == "offer"
    v10 = repo.followup(job1, "restore", v9["version_seq"])
    assert v10["status"] == "offer" and v10["previous_status"] == "hidden"

    # HTTP route accepts offer and rejects interviewing with 422
    monkeypatch.setattr(app.state, "send_service", sender, raising=False)
    client = TestClient(app, base_url="http://127.0.0.1:8000")
    token = client.get("/api/session").json()["session_token"]

    j2_a = repo.followup(job2, "awaiting_reply", 0)
    j2_i = repo.followup(job2, "interviewable", j2_a["version_seq"])
    offer_resp = client.post(
        f"/api/sending/jobs/{job2}/followup",
        headers={"X-Session-Token": token},
        json={"status": "offer", "expected_version_seq": j2_i["version_seq"]},
    )
    assert offer_resp.status_code == 200
    assert offer_resp.json()["status"] == "offer"

    interviewing_resp = client.post(
        f"/api/sending/jobs/{job2}/followup",
        headers={"X-Session-Token": token},
        json={"status": "interviewing", "expected_version_seq": offer_resp.json()["version_seq"]},
    )
    assert interviewing_resp.status_code == 422
