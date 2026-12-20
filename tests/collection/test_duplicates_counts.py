from __future__ import annotations

from backend.db import transaction
from tests.support.collection_fixtures import card, repository, search, settings


def test_counts_duplicates_accurately_for_not_due_and_within_task_repeats_without_double_counting(tmp_path):
    repo = repository(tmp_path)
    task1 = repo.create_task("local-basic", search(), settings(refresh_existing_jobs=False))
    batch1_id = repo.reserve_batch(task1, "广州:Python:1:attempt-1", 10)

    # Stage 2 distinct jobs in task1: job-a (promoted), job-b (skipped)
    e1 = repo.stage_card(batch1_id, card("job-a"), search())
    e2 = repo.stage_card(batch1_id, card("job-b"), search())
    repo.finish_batch(batch1_id)
    with transaction(repo.path) as cx:
        cx.execute(
            "INSERT INTO collection_detail_attempts(task_id,encounter_id,quota_date,status,promotion_kind,created_at) "
            "VALUES(?,?, '2026-12-20', 'promoted', 'new', '2026-12-20T10:00:00+08:00')",
            (task1, e1["encounter_id"]),
        )
        cx.execute("UPDATE collection_batch_encounters SET queue_status='consumed' WHERE id=?", (e1["encounter_id"],))
        cx.execute("UPDATE collection_batch_encounters SET queue_status='skipped', prefilter_reason='inactive_hr_rejected' WHERE id=?", (e2["encounter_id"],))

    counts1 = repo.task(task1)["counts"]
    assert counts1["scanned"] == 2
    assert counts1["duplicates"] == 0
    assert counts1["filtered"] == 1
    assert counts1["inactive_hr_filtered"] == 1
    assert counts1["detail_success"] == 1

    # Complete task1 so task2 can run and re-encounter job-a (cross-task not_due)
    repo.set_status(task1, "completed", "confirmed_site_end")
    task2 = repo.create_task("local-basic", search(), settings(refresh_existing_jobs=False))
    batch2_id = repo.reserve_batch(task2, "广州:Python:1:attempt-1", 10)
    batch2b_id = repo.reserve_batch(task2, "广州:Python:2:attempt-1", 10)

    with transaction(repo.path) as cx:
        staged_a = cx.execute("SELECT id FROM staged_jobs WHERE stable_job_id='job-a'").fetchone()[0]
        # 1) cross-task duplicate (distinct staged_job_id in task2, queue_status='not_due')
        cx.execute(
            "INSERT INTO collection_batch_encounters(batch_id,staged_job_id,encounter_sequence,queue_status,queue_token,prefilter_reason,card_snapshot_json,card_snapshot_sha256,created_at) "
            "VALUES(?, ?, 2, 'not_due', '', 'not_due_refresh', '{}', ?, '2026-12-20T11:00:01+08:00')",
            (batch2_id, staged_a, "1" * 64),
        )
        # 2) same job-a encountered AGAIN in batch 2 of task2 AND marked not_due -> must count as 1, NOT 2!
        cx.execute(
            "INSERT INTO collection_batch_encounters(batch_id,staged_job_id,encounter_sequence,queue_status,queue_token,prefilter_reason,card_snapshot_json,card_snapshot_sha256,created_at) "
            "VALUES(?, ?, 3, 'not_due', '', 'not_due_refresh', '{}', ?, '2026-12-20T11:00:02+08:00')",
            (batch2b_id, staged_a, "2" * 64),
        )
        # 3) fresh job-c promoted
        staged_c = cx.execute(
            "INSERT INTO staged_jobs(platform,stable_job_id,normalized_url,current_card_json,current_card_sha256,created_at,updated_at) "
            "VALUES('boss', 'job-c', 'https://example.invalid/job_detail/job-c.html', '{}', ?, '2026-12-20T11:00:03+08:00', '2026-12-20T11:00:03+08:00')",
            ("c" * 64,),
        ).lastrowid
        enc_c = cx.execute(
            "INSERT INTO collection_batch_encounters(batch_id,staged_job_id,encounter_sequence,queue_status,queue_token,prefilter_reason,card_snapshot_json,card_snapshot_sha256,created_at) "
            "VALUES(?, ?, 1, 'consumed', '', '', '{}', ?, '2026-12-20T11:00:03+08:00')",
            (batch2_id, staged_c, "c" * 64),
        ).lastrowid
        cx.execute(
            "INSERT INTO collection_detail_attempts(task_id,encounter_id,quota_date,status,promotion_kind,created_at) "
            "VALUES(?,?, '2026-12-20', 'promoted', 'new', '2026-12-20T11:00:03+08:00')",
            (task2, enc_c),
        )
        # 4) job-d skipped by prefilter
        staged_d = cx.execute(
            "INSERT INTO staged_jobs(platform,stable_job_id,normalized_url,current_card_json,current_card_sha256,created_at,updated_at) "
            "VALUES('boss', 'job-d', 'https://example.invalid/job_detail/job-d.html', '{}', ?, '2026-12-20T11:00:04+08:00', '2026-12-20T11:00:04+08:00')",
            ("d" * 64,),
        ).lastrowid
        cx.execute(
            "INSERT INTO collection_batch_encounters(batch_id,staged_job_id,encounter_sequence,queue_status,queue_token,prefilter_reason,card_snapshot_json,card_snapshot_sha256,created_at) "
            "VALUES(?, ?, 1, 'skipped', '', 'inactive_hr_rejected', '{}', ?, '2026-12-20T11:00:04+08:00')",
            (batch2_id, staged_d, "d" * 64),
        )
    repo.finish_batch(batch2_id)

    counts2 = repo.task(task2)["counts"]
    assert counts2["scanned"] == 4
    assert counts2["duplicates"] == 2
    assert counts2["filtered"] == 1
    assert counts2["inactive_hr_filtered"] == 1
    assert counts2["detail_success"] == 1
    assert counts2["duplicates"] + counts2["filtered"] + counts2["detail_success"] == counts2["scanned"]

