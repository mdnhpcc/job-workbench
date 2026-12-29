from __future__ import annotations

import pytest

from backend.db import connect, transaction
from backend.reviews.repository import ReviewRepository
from backend.reviews.service import ReviewService
from backend.sending.repository import SendConflict, SendRepository
from tests.support.review_fixtures import stage4_database, valid_response
from tests.support.sending_fixtures import service as sending_service


class ValidReviewer:
    def review(self, request):
        return valid_response(request.review_input)


def screened(tmp_path, count=7):
    path = stage4_database(tmp_path, count)
    reviews = ReviewRepository(path)
    service = ReviewService(reviews, ValidReviewer())
    batch = service.create_batch(mode="fake", job_ids=list(range(1, count + 1)), quantity=None, search="")
    service.run(batch["id"])
    assert service.wait(batch["id"])["counts"]["success"] == count
    return path, reviews, SendRepository(path)


def board(reviews, status="pending_contact", page=1, size=10, search="", sort="score"):
    return reviews.board(search=search, sort=sort, page=page, page_size=size, status=status)


def _advance_followup(followup, job_id, target):
    paths = {
        "pending_contact": [],
        "awaiting_reply": ["awaiting_reply"],
        "communicating": ["awaiting_reply", "communicating"],
        "interviewable": ["awaiting_reply", "communicating", "interviewable"],
        "offer": ["awaiting_reply", "communicating", "interviewable", "offer"],
        "rejected": ["awaiting_reply", "rejected"],
        "hidden": ["hidden"],
    }
    seq = 0
    for action in paths[target]:
        seq = followup.followup(job_id, action, seq)["version_seq"]
    return seq


def test_six_statuses_filter_before_pagination_and_keep_history(tmp_path):
    path, reviews, followup = screened(tmp_path, 7)
    names = ["pending_contact", "hidden", "awaiting_reply", "communicating", "rejected", "interviewable", "offer"]
    for job_id, status in enumerate(names[1:], start=2):
        _advance_followup(followup, job_id, status)
    for status in names:
        result = board(reviews, status)
        assert result["total"] == 1
        assert len(result["items"]) == 1
        assert result["items"][0]["followup"]["status"] == status
        assert board(reviews, status, page=2, size=1)["items"] == []
        assert board(reviews, status, search="no-such-company")["total"] == 0
        for sort in ("score", "recent", "status_updated"):
            assert board(reviews, status, sort=sort)["total"] == 1
    assert board(reviews)["items"][0]["job_id"] == 1
    with transaction(path) as cx:
        cx.execute("UPDATE jobs SET availability='closed' WHERE id=1")
    assert board(reviews)["total"] == 0
    assert board(reviews, "awaiting_reply")["total"] == 1


def test_pending_gate_applies_after_manual_version_and_restore(tmp_path):
    path, reviews, followup = screened(tmp_path, 2)
    second = followup.followup(2, "hidden", 0)
    policy = reviews.current_policy()
    reviews.save_policy(policy["id"], {"threshold": 100, "single_day_off_adjustment": -20, "double_day_off_adjustment": 0, "alternate_weekends_adjustment": 0, "full_insurance_housing_fund_adjustment": 0, "bonus_preference_points": 0, "bonus_preference_cap": 10})
    assert board(reviews)["total"] == 0
    assert board(reviews, "hidden")["total"] == 1
    followup.followup(2, "restore", second["version_seq"])
    assert board(reviews)["total"] == 0
    assert board(reviews, "hidden")["total"] == 0
    followup.followup(1, "awaiting_reply", 0)
    historical = board(reviews, "awaiting_reply")["items"][0]
    assert historical["projection"]["final_score"] < historical["projection"]["threshold"]
    with transaction(path) as cx:
        cx.execute("UPDATE jobs SET availability='paused' WHERE id=1")
    assert board(reviews, "awaiting_reply")["total"] == 1


def test_individual_followup_cas_and_restore_preserves_prior_states(tmp_path):
    path, _, followup = screened(tmp_path, 3)
    reply1 = followup.followup(1, "awaiting_reply", 0)
    comm1 = followup.followup(1, "communicating", reply1["version_seq"])
    reply2 = followup.followup(2, "awaiting_reply", 0)
    with pytest.raises(SendConflict, match="FOLLOWUP_VERSION_CONFLICT"):
        followup.followup(1, "hidden", 0)
    with pytest.raises(SendConflict, match="FOLLOWUP_TRANSITION_INVALID"):
        followup.followup(3, "communicating", 0)
    hidden = [
        followup.followup(1, "hidden", comm1["version_seq"]),
        followup.followup(2, "hidden", reply2["version_seq"]),
        followup.followup(3, "hidden", 0),
    ]
    assert [followup.status_for_jobs([1, 2, 3])[j]["status"] for j in (1, 2, 3)] == ["hidden", "hidden", "hidden"]
    restored = [followup.followup(item["job_id"], "restore", item["version_seq"]) for item in hidden]
    assert [item["status"] for item in restored] == ["communicating", "awaiting_reply", "pending_contact"]
    with pytest.raises(KeyError, match="JOB_NOT_FOUND"):
        followup.followup(9999, "hidden", 0)
    with connect(path) as cx:
        assert cx.execute("SELECT count(*) FROM job_followup_status_versions").fetchone()[0] == 9


def test_send_type_requires_fully_successful_steps_and_recent_success(tmp_path):
    sender, jobs, items, _ = sending_service(tmp_path, 1)
    repo = sender.repository
    assert repo.successful_send_types(jobs) == {}
    text_item = {**items[0], "send_images": False}
    sender.approve("approval-text-123", [text_item])
    sender.run_batch("approval-text-123")
    assert repo.successful_send_types(jobs) == {jobs[0]: "text_only"}
    with transaction(repo.path) as cx:
        cx.execute("UPDATE send_tasks SET status='failed' WHERE batch_id='approval-text-123'")
    assert repo.successful_send_types(jobs) == {}
    with transaction(repo.path) as cx:
        cx.execute("UPDATE send_tasks SET status='sent' WHERE batch_id='approval-text-123'")
    assert repo.successful_send_types(jobs) == {jobs[0]: "text_only"}
    with transaction(repo.path) as cx:
        cx.execute("UPDATE send_steps SET status='failed' WHERE task_id=(SELECT id FROM send_tasks WHERE batch_id='approval-text-123')")
    assert repo.successful_send_types(jobs) == {}

    image_sender, image_jobs, image_items, _ = sending_service(tmp_path / "images", 1)
    image_sender.approve("approval-images-123", image_items)
    image_sender.run_batch("approval-images-123")
    assert image_sender.repository.successful_send_types(image_jobs) == {image_jobs[0]: "image_text"}
