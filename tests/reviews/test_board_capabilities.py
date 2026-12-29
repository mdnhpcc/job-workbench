from __future__ import annotations

import json
from pathlib import Path

from backend.collection.repository import now_text
from backend.db import transaction
from backend.preparation.service import PreparationService
from backend.reviews.repository import ReviewRepository
from backend.reviews.reviewer import ReviewRequest
from backend.reviews.service import ReviewService
from tests.support.review_fixtures import stage4_database, valid_response


def _insert_custom_job(
    db_path: Path,
    *,
    platform: str,
    stable_job_id: str,
    normalized_url: str | None,
    ingest_mode: str,
    title: str,
    company: str,
) -> int:
    card = {
        "stable_job_id": stable_job_id,
        "url": normalized_url or "",
        "title": title,
        "company": company,
        "city": "深圳",
        "salary": "18-26K",
        "experience": "3-5年",
        "education": "本科",
        "employment_type": "full_time",
    }
    raw = f"""职位描述
{title}
城市：深圳
薪资：18-26K
岗位职责
1. 负责 Python API 与 SQLite 工程开发。
福利待遇
双休、五险一金。
公司：{company}"""
    payload_json, source_hash, metadata_json, metadata_hash = PreparationService._build(raw, card)
    with transaction(db_path) as cx:
        job_id = int(
            cx.execute(
                """
                INSERT INTO jobs(platform,stable_job_id,normalized_url,title,company,availability,ingest_mode,created_at,updated_at)
                VALUES(?,?,?,?,?,'active',?,?,?)
                """,
                (platform, stable_job_id, normalized_url, title, company, ingest_mode, now_text(), now_text()),
            ).lastrowid
        )
        detail_id = int(
            cx.execute(
                """
                INSERT INTO job_detail_versions(job_id,source_sha256,source_summary_json,qualified_text,acquired_at,created_at)
                VALUES(?,?,?,?,?,?)
                """,
                (job_id, source_hash, metadata_json, raw, now_text(), now_text()),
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
            "UPDATE jobs SET current_detail_version_id=?,current_preparation_id=? WHERE id=?",
            (detail_id, prep_id, job_id),
        )
    return job_id


class _CapabilitiesReviewer:
    def review(self, request: ReviewRequest) -> str:
        if request.review_input["job_ref"] == "manual:early-exit":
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


def test_board_projects_platform_ingest_mode_and_capabilities_across_all_job_types(tmp_path: Path) -> None:
    db_path = stage4_database(tmp_path, job_count=1)  # job 1: boss + connector + valid url

    boss_no_url = _insert_custom_job(
        db_path,
        platform="boss",
        stable_job_id="boss-no-url",
        normalized_url=None,
        ingest_mode="connector",
        title="BOSS 无链接岗位",
        company="虚构测试A",
    )
    boss_manual_placeholder = _insert_custom_job(
        db_path,
        platform="boss",
        stable_job_id="manual:boss-paste-1",
        normalized_url="https://www.zhipin.com/job_detail/manual-1.html",
        ingest_mode="manual",
        title="BOSS 手动粘贴岗位",
        company="虚构测试B",
    )
    liepin_job = _insert_custom_job(
        db_path,
        platform="liepin",
        stable_job_id="lp-1001",
        normalized_url="https://www.liepin.com/job/1001.shtml",
        ingest_mode="manual",
        title="猎聘后端岗位",
        company="虚构测试C",
    )
    manual_no_url = _insert_custom_job(
        db_path,
        platform="manual",
        stable_job_id="manual:pure-text",
        normalized_url=None,
        ingest_mode="manual",
        title="纯手动无链接岗位",
        company="虚构测试D",
    )
    early_exit_manual = _insert_custom_job(
        db_path,
        platform="zhilian",
        stable_job_id="manual:early-exit",
        normalized_url="https://jobs.zhaopin.com/999.htm",
        ingest_mode="manual",
        title="智联淘汰岗位",
        company="虚构测试E",
    )

    repo = ReviewRepository(db_path)
    svc = ReviewService(repo, _CapabilitiesReviewer())
    batch = svc.create_batch(
        mode="production",
        job_ids=[1, boss_no_url, boss_manual_placeholder, liepin_job, manual_no_url, early_exit_manual],
        quantity=None,
        search="",
    )
    svc.run(batch["id"])
    svc.wait(batch["id"], 10)

    pending = repo.board(search="", sort="score", page=1, page_size=20, status="pending_contact")
    by_id = {item["job_id"]: item for item in pending["items"]}
    assert set(by_id) == {1, boss_no_url, boss_manual_placeholder, liepin_job, manual_no_url}

    assert by_id[1]["platform"] == "boss"
    assert by_id[1]["ingest_mode"] == "connector"
    assert by_id[1]["capabilities"] == {
        "can_open_source_url": True,
        "can_send_via_connector": True,
        "can_monitor_chat": True,
    }

    assert by_id[boss_no_url]["platform"] == "boss"
    assert by_id[boss_no_url]["ingest_mode"] == "connector"
    assert by_id[boss_no_url]["detail_url"] == ""
    assert by_id[boss_no_url]["capabilities"] == {
        "can_open_source_url": False,
        "can_send_via_connector": False,
        "can_monitor_chat": False,
    }

    assert by_id[boss_manual_placeholder]["platform"] == "boss"
    assert by_id[boss_manual_placeholder]["ingest_mode"] == "manual"
    assert by_id[boss_manual_placeholder]["capabilities"] == {
        "can_open_source_url": True,
        "can_send_via_connector": False,
        "can_monitor_chat": False,
    }

    assert by_id[liepin_job]["platform"] == "liepin"
    assert by_id[liepin_job]["ingest_mode"] == "manual"
    assert by_id[liepin_job]["capabilities"] == {
        "can_open_source_url": True,
        "can_send_via_connector": False,
        "can_monitor_chat": False,
    }

    assert by_id[manual_no_url]["platform"] == "manual"
    assert by_id[manual_no_url]["ingest_mode"] == "manual"
    assert by_id[manual_no_url]["detail_url"] == ""
    assert by_id[manual_no_url]["capabilities"] == {
        "can_open_source_url": False,
        "can_send_via_connector": False,
        "can_monitor_chat": False,
    }

    early = repo.board(search="", sort="score", page=1, page_size=20, status="early_exit")
    assert len(early["items"]) == 1
    assert early["items"][0]["job_id"] == early_exit_manual
    assert early["items"][0]["platform"] == "zhilian"
    assert early["items"][0]["ingest_mode"] == "manual"
    assert early["items"][0]["capabilities"] == {
        "can_open_source_url": True,
        "can_send_via_connector": False,
        "can_monitor_chat": False,
    }
