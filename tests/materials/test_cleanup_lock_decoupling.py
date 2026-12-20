from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from backend.db import connect
from backend.materials.repository import MaterialRepository
from backend.materials.service import MaterialService
from backend.sending.repository import SendRepository
from backend.sending.service import SendService
from tests.support.material_fixtures import stage5_database


def _record(path: Path) -> dict:
    data = path.read_bytes()
    return {"path": str(path), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _publish(repo: MaterialRepository, root: Path, job_id: int):
    request = repo.create_request(job_id, None, "")
    assert repo.claim_next()["id"] == request["id"]
    resume_id = f"r{request['id'][-12:]}"
    directory = root / request["id"] / resume_id
    directory.mkdir(parents=True)
    for name in ("resume.html", "resume.pdf", "page-1.png"):
        (directory / name).write_bytes(f"synthetic {name} {resume_id}".encode())
    artifact = {
        "html": _record(directory / "resume.html"),
        "pdf": {**_record(directory / "resume.pdf"), "page_count": 1},
        "pages": [{"page": 1, **_record(directory / "page-1.png")}],
    }
    resume = repo.publish_resume(request["id"], {}, artifact, None, version_id=resume_id)
    greeting = repo.publish_greeting(request["id"], resume_id, "虚构岗位，Python", ["skill-v1"], "ready", "fake", None)
    repo.finish(request["id"], 0)
    return request, resume, greeting, directory


def test_cleanup_job_does_not_block_when_execution_lock_is_held_by_collection(tmp_path: Path) -> None:
    path, jobs = stage5_database(tmp_path, 1)
    root = tmp_path / "materials"
    root.mkdir()
    repo = MaterialRepository(path)
    first = _publish(repo, root, jobs[0])
    second = _publish(repo, root, jobs[0])

    execution_lock = threading.Lock()
    artifact_cleanup_lock = threading.Lock()
    service = MaterialService(
        repo,
        SimpleNamespace(root=root),  # type: ignore[arg-type]
        execution_lock=execution_lock,
        artifact_cleanup_lock=artifact_cleanup_lock,
    )

    # Simulate an active long-running collection holding execution_lock.
    assert execution_lock.acquire(blocking=False)
    try:
        started = time.monotonic()
        service.cleanup_job(jobs[0])
        elapsed = time.monotonic() - started
        assert elapsed < 1.0
    finally:
        execution_lock.release()

    # Old resume artifacts are cleaned while latest resume remains intact.
    assert not any(file.is_file() for file in first[3].iterdir())
    assert all(file.is_file() for file in second[3].iterdir())
    with connect(path) as cx:
        art = json.loads(cx.execute("SELECT artifact_json FROM resume_versions WHERE id=?", (first[1]["id"],)).fetchone()[0])
    assert art["cleanup"]["status"] == "cleaned"


def test_cleanup_job_skips_non_blocking_when_approve_holds_artifact_cleanup_lock(tmp_path: Path) -> None:
    path, jobs = stage5_database(tmp_path, 1)
    root = tmp_path / "materials"
    root.mkdir()
    repo = MaterialRepository(path)
    first = _publish(repo, root, jobs[0])
    second = _publish(repo, root, jobs[0])

    execution_lock = threading.Lock()
    artifact_cleanup_lock = threading.Lock()
    material_service = MaterialService(
        repo,
        SimpleNamespace(root=root),  # type: ignore[arg-type]
        execution_lock=execution_lock,
        artifact_cleanup_lock=artifact_cleanup_lock,
    )

    entered_prepare = threading.Event()
    release_prepare = threading.Event()

    class _BlockingVerifyRenderer:
        def verify_artifact(self, *_args, **_kwargs) -> None:
            entered_prepare.set()
            assert release_prepare.wait(timeout=5.0)

    send_repo = SendRepository(path)
    send_service = SendService(
        send_repo,
        _BlockingVerifyRenderer(),
        SimpleNamespace(),
        execution_lock,
        artifact_cleanup_lock=artifact_cleanup_lock,
        adapter_mode="fixture",
    )

    approve_result: list = []
    approve_errors: list[Exception] = []

    def _run_approve() -> None:
        try:
            res = send_service.approve(
                "batch-lock-001",
                [
                    {
                        "job_id": jobs[0],
                        "resume_version_id": second[1]["id"],
                        "greeting_version_id": second[2]["id"],
                        "send_images": True,
                    }
                ],
            )
            approve_result.extend(res)
        except Exception as exc:
            approve_errors.append(exc)

    worker = threading.Thread(target=_run_approve, daemon=True)
    worker.start()
    try:
        assert entered_prepare.wait(timeout=5.0)
        # While SendService.approve holds artifact_cleanup_lock, cleanup_job must skip immediately without blocking or deleting.
        started = time.monotonic()
        material_service.cleanup_job(jobs[0])
        assert time.monotonic() - started < 0.25
        assert all(file.is_file() for file in first[3].iterdir())
        assert all(file.is_file() for file in second[3].iterdir())
    finally:
        release_prepare.set()
        worker.join(timeout=5.0)

    assert not approve_errors
    assert len(approve_result) == 1
    # Once approve released artifact_cleanup_lock, cleanup_job cleans old first[1] while keeping latest second[1].
    material_service.cleanup_job(jobs[0])
    assert not any(file.is_file() for file in first[3].iterdir())
    assert all(file.is_file() for file in second[3].iterdir())
