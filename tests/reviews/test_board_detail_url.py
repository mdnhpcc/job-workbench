from __future__ import annotations

import json
from pathlib import Path

from backend.db import transaction
from backend.reviews.repository import ReviewRepository
from backend.reviews.reviewer import ReviewRequest
from backend.reviews.service import ReviewService
from tests.support.review_fixtures import add_job, stage4_database, valid_response


class MixedBoardReviewer:
    def review(self, request: ReviewRequest) -> str:
        if str(request.review_input["job_ref"]).endswith("001"):
            return json.dumps(
                {
                    "schema_version": "job-fit-review-v2",
                    "decision_type": "early_exit",
                    "early_exit_type": "non_target_direction",
                    "early_exit_reason": "TEST ONLY 方向不符",
                },
                ensure_ascii=False,
            )
        return valid_response(request.review_input, scores=(40, 22, 13, 12), schedule="double_day_off")


def test_board_projects_detail_url_for_regular_and_early_exit_items(tmp_path: Path) -> None:
    db_path = stage4_database(tmp_path, job_count=2)
    job3_id = add_job(db_path, 2)
    with transaction(db_path) as connection:
        connection.execute("UPDATE jobs SET normalized_url=NULL WHERE id=?", (job3_id,))

    repo = ReviewRepository(db_path)
    svc = ReviewService(repo, MixedBoardReviewer())
    batch = svc.create_batch(mode="fake", job_ids=[1, 2, job3_id], quantity=None, search="")
    svc.run(batch["id"])
    svc.wait(batch["id"], 10)

    pending = repo.board(search="", sort="score", page=1, page_size=20, status="pending_contact")
    by_id = {item["job_id"]: item for item in pending["items"]}
    assert set(by_id) == {1, job3_id}
    assert by_id[1]["detail_url"] == "https://fixture.invalid/fixture-review-000"
    assert by_id[1]["city"] == "广州"
    assert by_id[1]["salary"] == "15-22K"
    assert by_id[1]["projection"]["eligible"] is True
    assert by_id[1]["projection"]["final_score"] == by_id[job3_id]["projection"]["final_score"]
    assert by_id[job3_id]["detail_url"] == ""
    assert by_id[job3_id]["city"] == "广州"
    assert by_id[job3_id]["salary"] == "15-22K"

    early_exit = repo.board(search="", sort="score", page=1, page_size=20, status="early_exit")
    assert [item["job_id"] for item in early_exit["items"]] == [2]
    assert early_exit["items"][0]["detail_url"] == "https://fixture.invalid/fixture-review-001"
    assert early_exit["items"][0]["city"] == "广州"
    assert early_exit["items"][0]["salary"] == "15-22K"
    assert early_exit["items"][0]["review"]["decision_type"] == "early_exit"


def test_board_sanitizes_unknown_city_and_salary_metadata(tmp_path: Path) -> None:
    db_path = stage4_database(tmp_path, job_count=1)
    repo = ReviewRepository(db_path)
    svc = ReviewService(repo, MixedBoardReviewer())
    batch = svc.create_batch(mode="fake", job_ids=[1], quantity=None, search="")
    svc.run(batch["id"])
    svc.wait(batch["id"], 10)

    with transaction(db_path) as connection:
        connection.execute(
            "UPDATE shared_jd_preparations SET payload_json = json_set(payload_json, '$.city', 'unknown', '$.salary', '')"
        )
        connection.execute(
            "UPDATE review_items SET input_payload_json = json_set(input_payload_json, '$.job_meta.city', 'unknown', '$.job_meta.salary', '12-15K')"
        )

    pending = repo.board(search="", sort="score", page=1, page_size=20, status="pending_contact")
    assert len(pending["items"]) == 1
    assert pending["items"][0]["city"] == ""
    assert pending["items"][0]["salary"] == "12-15K"
