from __future__ import annotations

from backend.db import connect, transaction
from backend.reviews.repository import ReviewRepository
from backend.reviews.reviewer import ReviewInvocationError, ReviewRequest
from backend.reviews.service import ReviewService
from tests.support.review_fixtures import stage4_database, valid_response


class CountingValidReviewer:
    def __init__(self):
        self.calls = 0

    def review(self, request: ReviewRequest) -> str:
        self.calls += 1
        return valid_response(request.review_input)


class RequestFailureReviewer:
    def __init__(self):
        self.calls = 0

    def review(self, request: ReviewRequest) -> str:
        self.calls += 1
        raise ReviewInvocationError("CONNECT_ERROR")


def run_one(service: ReviewService, job_id: int = 1):
    batch = service.create_batch(mode="fake", job_ids=[job_id], quantity=None, search="")
    service.run(batch["id"])
    return service.wait(batch["id"])


def test_failed_rescreen_keeps_old_success_and_policy_reprojects_without_reviewer_or_new_row(tmp_path):
    path = stage4_database(tmp_path, 2)
    repository = ReviewRepository(path)
    reviewer = CountingValidReviewer()
    service = ReviewService(repository, reviewer)
    success = run_one(service)
    success_item_id = success["items"][0]["id"]
    original_history = repository.item_detail(success_item_id)
    assert original_history["historical_projection"]["final_score"] == 84
    assert repository.board(search="", sort="score", page=1, page_size=20)["items"][0]["job_ref"] == "fixture-review-000"

    failing = RequestFailureReviewer()
    service.reviewer = failing
    failed = run_one(service)
    assert failed["items"][0]["error_code"] == "CONNECT_ERROR" and failed["items"][0]["correction_count"] == 0
    board_after_failure = repository.board(search="", sort="score", page=1, page_size=20)
    assert board_after_failure["items"][0]["review_item_id"] == success_item_id
    assert board_after_failure["items"][0]["latest_failure"] == "CONNECT_ERROR"

    with connect(path) as connection:
        rows_before = connection.execute("SELECT count(*) FROM review_items").fetchone()[0]
    calls_before = reviewer.calls + failing.calls
    current = repository.current_policy()
    repository.save_policy(current["id"], {
        "threshold": 80,
        "single_day_off_adjustment": -20,
        "double_day_off_adjustment": 8,
        "alternate_weekends_adjustment": 0,
        "full_insurance_housing_fund_adjustment": 0,
        "bonus_preference_points": 0,
        "bonus_preference_cap": 10,
    })
    board_after_policy = repository.board(search="", sort="score", page=1, page_size=20)
    assert board_after_policy["items"][0]["projection"]["final_score"] == 92
    assert repository.item_detail(success_item_id)["historical_projection"]["final_score"] == 84
    with connect(path) as connection:
        assert connection.execute("SELECT count(*) FROM review_items").fetchone()[0] == rows_before
    assert reviewer.calls + failing.calls == calls_before


def test_failed_only_and_non_active_jobs_do_not_enter_current_board(tmp_path):
    path = stage4_database(tmp_path, 2)
    repository = ReviewRepository(path)
    failing = ReviewService(repository, RequestFailureReviewer())
    run_one(failing, 1)
    assert repository.board(search="", sort="score", page=1, page_size=20)["items"] == []

    successful = ReviewService(repository, CountingValidReviewer())
    run_one(successful, 2)
    assert [item["job_ref"] for item in repository.board(search="", sort="score", page=1, page_size=20)["items"]] == ["fixture-review-001"]
    with transaction(path) as connection:
        connection.execute("UPDATE jobs SET availability='paused' WHERE id=2")
    assert repository.board(search="", sort="score", page=1, page_size=20)["items"] == []
    with transaction(path) as connection:
        connection.execute("UPDATE jobs SET availability='closed' WHERE id=2")
    assert repository.board(search="", sort="score", page=1, page_size=20)["items"] == []


def test_history_paginates_and_detail_preserves_frozen_input_and_completion_policy(tmp_path):
    path = stage4_database(tmp_path, 21)
    repository = ReviewRepository(path)
    reviewer = CountingValidReviewer()
    service = ReviewService(repository, reviewer)
    batch = service.create_batch(mode="fake", job_ids=list(range(1, 22)), quantity=None, search="")
    service.run(batch["id"])
    completed = service.wait(batch["id"])
    assert completed["counts"]["success"] == 21

    first = repository.review_records(page=1, page_size=10)
    third = repository.review_records(page=3, page_size=10)
    assert first["total"] == 21 and len(first["items"]) == 10
    assert third["page"] == 3 and len(third["items"]) == 1
    detail = repository.item_detail(first["items"][0]["id"])
    assert detail["frozen_input"]["schema_version"] == "job-fit-review-input-v2"
    assert detail["completion_policy"]["id"]
    assert detail["completion_policy"]["threshold"] == 75

    assert repository.candidate_jobs(unscreened_only=True) == []
    screened = repository.candidate_jobs(unscreened_only=False)
    assert len(screened) == 21 and all(item["screened"] for item in screened)


def test_board_and_auto_greeting_eligibility_use_base_score_while_score_sort_uses_final_score(tmp_path):
    path = stage4_database(tmp_path, 3)
    repository = ReviewRepository(path)
    current = repository.current_policy()
    repository.save_policy(
        current["id"],
        {
            "threshold": 75,
            "single_day_off_adjustment": -20,
            "double_day_off_adjustment": 10,
            "alternate_weekends_adjustment": 0,
            "full_insurance_housing_fund_adjustment": 0,
            "bonus_preference_points": 5,
            "bonus_preference_cap": 10,
        },
    )

    class ThreeJobReviewer:
        def review(self, request: ReviewRequest) -> str:
            ref = request.review_input["job_ref"]
            if ref.endswith("000"):
                # Job 1: base=72 (<75), double_day_off (+10) -> final=82 -> MUST NOT enter board/auto-greeting
                return valid_response(request.review_input, scores=(32, 18, 12, 10), schedule="double_day_off")
            if ref.endswith("001"):
                # Job 2: base=80 (>=75), single_day_off (-20) -> final=60 -> MUST enter board/auto-greeting
                request.review_input["job"]["jd_text"] = request.review_input["job"]["jd_text"].replace("双休", "单休")
                import json as _json
                payload = _json.loads(valid_response(request.review_input, scores=(36, 20, 12, 12), schedule="single_day_off"))
                payload["benefits"]["work_schedule"]["basis"] = "JD：“单休”"
                return _json.dumps(payload, ensure_ascii=False)
            # Job 3: base=76 (>=75), double_day_off (+10) -> final=86 -> MUST enter and rank above Job 2 on score sort
            return valid_response(request.review_input, scores=(34, 18, 12, 12), schedule="double_day_off")

    # Ensure job 2 JD contains "单休" via PreparationService so hashes stay intact
    from backend.preparation.service import PreparationService

    with transaction(path) as cx:
        job2 = cx.execute("SELECT stable_job_id,normalized_url,title,company FROM jobs WHERE id=2").fetchone()
        raw_jd = "岗位职责\n1. 负责 Python 后端服务与 API 架构设计。\n福利待遇：单休，团队氛围好。"
        card = {
            "stable_job_id": job2["stable_job_id"],
            "url": job2["normalized_url"],
            "title": job2["title"],
            "company": job2["company"],
            "city": "广州",
            "salary": "15-22K",
            "experience": "3-5年",
            "education": "本科",
            "employment_type": "full_time",
        }
        payload_json, source_hash, metadata_json, metadata_hash = PreparationService._build(raw_jd, card)
        detail_id = int(
            cx.execute(
                "INSERT INTO job_detail_versions(job_id,source_sha256,source_summary_json,qualified_text,acquired_at,created_at) VALUES(?,?,?,?,?,?)",
                (2, source_hash, metadata_json, raw_jd, "2026-12-06T00:00:00+08:00", "2026-12-06T00:00:00+08:00"),
            ).lastrowid
        )
        prep_id = PreparationService._preparation_id(
            cx,
            detail_id=detail_id,
            source_hash=source_hash,
            metadata_hash=metadata_hash,
            payload_json=payload_json,
        )
        cx.execute(
            "UPDATE jobs SET current_detail_version_id=?,current_preparation_id=? WHERE id=2",
            (detail_id, prep_id),
        )

    service = ReviewService(repository, ThreeJobReviewer())
    batch = service.create_batch(mode="fake", job_ids=[1, 2, 3], quantity=None, search="", auto_generate_greetings=False)
    service.run(batch["id"])
    completed = service.wait(batch["id"])
    assert completed["counts"]["success"] == 3

    # Auto-greeting eligibility matches base_score >= 75: jobs 2 and 3 only (NOT job 1)
    assert repository.eligible_job_ids_for_batch(batch["id"]) == [2, 3]

    # Pending board includes jobs 2 and 3 only, sorted by final_score desc: [3 (86), 2 (60)]
    board_by_score = repository.board(search="", sort="score", page=1, page_size=20)
    assert [item["job_id"] for item in board_by_score["items"]] == [3, 2]
    assert board_by_score["items"][0]["projection"]["final_score"] == 86
    assert board_by_score["items"][1]["projection"]["final_score"] == 60
    assert board_by_score["items"][1]["projection"]["base_score"] == 80
    assert board_by_score["items"][1]["projection"]["eligible"] is True

    # base_score sort ranks job 2 (80) above job 3 (76)
    board_by_base = repository.board(search="", sort="base_score", page=1, page_size=20)
    assert [item["job_id"] for item in board_by_base["items"]] == [2, 3]
