from __future__ import annotations

import threading
import time

import pytest

from backend.reviews.repository import ReviewRepository
from backend.reviews.reviewer import ReviewInvocationError, ReviewRequest
from backend.reviews.service import ReviewExecutionActive, ReviewService
from tests.support.review_fixtures import stage4_database, valid_response


class EventReviewer:
    def __init__(self):
        self.release = threading.Event()
        self.five_active = threading.Event()
        self.lock = threading.Lock()
        self.active = 0
        self.max_active = 0
        self.calls = 0
        self.first_invalid_done = False

    def review(self, request: ReviewRequest) -> str:
        with self.lock:
            self.active += 1
            self.calls += 1
            self.max_active = max(self.max_active, self.active)
            if self.active == 5:
                self.five_active.set()
        try:
            suffix = int(str(request.review_input["job_ref"]).rsplit("-", 1)[1])
            if suffix > 0:
                assert self.release.wait(10)
            time.sleep((suffix % 5) * 0.002)
            if suffix == 0 and request.correction_prompt is None and not self.first_invalid_done:
                self.first_invalid_done = True
                return '{"schema_version":"job-fit-review-v1","scores":{}}'
            return valid_response(request.review_input)
        finally:
            with self.lock:
                self.active -= 1


class TerminalReviewer:
    def __init__(self):
        self.lock = threading.Lock()
        self.calls = 0

    def review(self, request: ReviewRequest) -> str:
        with self.lock:
            self.calls += 1
            call_number = self.calls
        if call_number == 1:
            raise ReviewInvocationError("AUTHENTICATION_FAILED", stop_batch=True)
        time.sleep(0.02)
        return valid_response(request.review_input)


class ExplodingReviewer:
    def review(self, request: ReviewRequest) -> str:
        raise RuntimeError("synthetic worker failure")


class ValidReviewer:
    def review(self, request: ReviewRequest) -> str:
        return valid_response(request.review_input)


def test_fifty_jobs_use_five_real_service_slots_refill_out_of_order_and_correction_stays_in_slot(tmp_path):
    path = stage4_database(tmp_path, 50)
    reviewer = EventReviewer()
    service = ReviewService(ReviewRepository(path), reviewer)
    batch = service.create_batch(mode="fake", job_ids=list(range(1, 51)), quantity=None, search="")
    service.run(batch["id"])
    assert reviewer.five_active.wait(10)
    assert reviewer.max_active == 5
    reviewer.release.set()
    completed = service.wait(batch["id"], 30)
    assert completed["status"] == "completed"
    assert completed["counts"] == {"pending": 0, "running": 0, "success": 50, "early_exit": 0, "failed": 0}
    assert reviewer.max_active <= 5
    assert reviewer.calls == 51
    corrected = [item for item in completed["items"] if item["correction_count"] == 1]
    assert len(corrected) == 1 and corrected[0]["invocation_count"] == 2


def test_zero_fifty_one_duplicate_ids_and_duplicate_run_are_rejected(tmp_path):
    path = stage4_database(tmp_path, 2)
    service = ReviewService(ReviewRepository(path), EventReviewer())
    with pytest.raises(ValueError, match="EXACTLY_ONE_SELECTION_MODE_REQUIRED"):
        service.create_batch(mode="fake", job_ids=[], quantity=None, search="")
    with pytest.raises(ValueError, match="INVALID_JOB_SELECTION"):
        service.create_batch(mode="fake", job_ids=list(range(1, 52)), quantity=None, search="")
    with pytest.raises(ValueError, match="INVALID_JOB_SELECTION"):
        service.create_batch(mode="fake", job_ids=[1, 1], quantity=None, search="")
    batch = service.create_batch(mode="fake", job_ids=[1, 2], quantity=None, search="")
    service.run(batch["id"])
    with pytest.raises(ReviewExecutionActive):
        service.run(batch["id"])
    service.reviewer.release.set()
    service.wait(batch["id"])


def test_terminal_error_stops_dispatching_new_items_and_preserves_completed_work(tmp_path):
    path = stage4_database(tmp_path, 50)
    reviewer = TerminalReviewer()
    service = ReviewService(ReviewRepository(path), reviewer)
    batch = service.create_batch(mode="fake", job_ids=list(range(1, 51)), quantity=None, search="")
    service.run(batch["id"])
    completed = service.wait(batch["id"], 30)
    assert completed["status"] == "failed" and completed["stop_reason"] == "AUTHENTICATION_FAILED"
    assert reviewer.calls <= 5, completed["items"][:8]
    assert completed["counts"]["pending"] == completed["counts"]["running"] == 0
    assert completed["counts"]["failed"] >= 46
    assert any(item["error_code"] == "AUTHENTICATION_FAILED" for item in completed["items"])


def test_restart_marks_running_batch_interrupted_without_auto_run(tmp_path):
    path = stage4_database(tmp_path, 2)
    repository = ReviewRepository(path)
    batch = repository.create_batch(mode="fake", job_ids=[1, 2], quantity=None, search="")
    repository.claim_batch(batch["id"])
    assert repository.interrupt_orphaned_batches() == 1
    interrupted = repository.batch(batch["id"])
    assert interrupted["status"] == "interrupted" and interrupted["stop_reason"] == "process_restarted"
    assert interrupted["counts"]["pending"] == 2


def test_worker_exception_releases_single_execution_ownership(tmp_path):
    path = stage4_database(tmp_path, 1)
    service = ReviewService(ReviewRepository(path), ExplodingReviewer())
    first = service.create_batch(mode="fake", job_ids=[1], quantity=None, search="")
    service.run(first["id"])
    assert service.wait(first["id"])["counts"]["failed"] == 1
    service.reviewer = ValidReviewer()
    second = service.create_batch(mode="fake", job_ids=[1], quantity=None, search="")
    service.run(second["id"])
    assert service.wait(second["id"])["counts"]["success"] == 1
