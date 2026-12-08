from __future__ import annotations

from backend.db import transaction
from backend.reviews.repository import ReviewRepository
from backend.reviews.reviewer import ReviewRequest
from backend.reviews.service import ReviewService
from tests.support.review_fixtures import stage4_database, valid_response


class _ValidReviewer:
    def review(self, request: ReviewRequest) -> str:
        return valid_response(request.review_input)


def test_sequential_ids_search_and_bottom_line_rules_in_reviews(tmp_path):
    path = stage4_database(tmp_path, 3)
    repo = ReviewRepository(path)
    service = ReviewService(repo, _ValidReviewer())

    # Search candidates by numeric job id and #job_id (job 3 is fixture-review-002)
    candidates_three = repo.candidate_jobs(search="3")
    candidates_hash_one = repo.candidate_jobs(search="#1")
    candidates_company = repo.candidate_jobs(search="虚构星河科技001")
    assert [item["job_id"] for item in candidates_three] == [3]
    assert [item["job_id"] for item in candidates_hash_one] == [1]
    assert [item["job_id"] for item in candidates_company] == [2]

    # Batch seq increments 1, 2
    b1 = service.create_batch(mode="fake", job_ids=[1, 3], quantity=None, search="")
    assert b1["batch_seq"] == 1
    service.run(b1["id"])
    service.wait(b1["id"])
    assert repo.current_batch()["batch_seq"] == 1

    b2 = service.create_batch(mode="fake", job_ids=[2], quantity=None, search="")
    assert b2["batch_seq"] == 2
    service.run(b2["id"])
    service.wait(b2["id"])

    # review_records returns integer job_id and batch_seq
    records = repo.review_records(page=1, page_size=10)["items"]
    assert [(r["job_id"], r["batch_seq"]) for r in records] == [(2, 2), (3, 1), (1, 1)]

    # board returns Chinese bottom_line rule texts and supports numeric search
    board_all = repo.board(search="", sort="score", page=1, page_size=20)["items"]
    assert len(board_all) == 3
    rules = [check["rule"] for check in board_all[0]["review"]["bottom_line_checks"]]
    assert rules == ["不接受长期驻场", "不接受长期出差"]

    assert [item["job_id"] for item in repo.board(search="3", sort="score", page=1, page_size=20)["items"]] == [3]
    assert [item["job_id"] for item in repo.board(search="#1", sort="score", page=1, page_size=20)["items"]] == [1]
    assert [item["job_id"] for item in repo.board(search="虚构星河科技001", sort="score", page=1, page_size=20)["items"]] == [2]

    # Safe fallback when frozen input_payload_json lacks matching bottom-line rule
    with transaction(path) as cx:
        cx.execute("UPDATE review_items SET input_payload_json='{}' WHERE job_id=1")
    fallback_item = repo.board(search="#1", sort="score", page=1, page_size=20)["items"][0]
    assert [check["rule"] for check in fallback_item["review"]["bottom_line_checks"]] == ["底线规则 #1", "底线规则 #2"]
