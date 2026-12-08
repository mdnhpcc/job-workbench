from __future__ import annotations

import hashlib
import threading
from pathlib import Path

from backend.db import connect, transaction
from backend.materials.repository import MaterialRepository
from backend.sending.repository import SendRepository
from backend.sending.service import SendService
from tests.support.material_fixtures import stage5_database


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class FakeRenderer:
    def verify_artifact(self, artifact, request_id=None, resume_id=None):
        for page in artifact["pages"]:
            self.verify_page(Path(page["path"]), page["sha256"])

    def verify_page(self, path, expected_sha):
        if digest(path) != expected_sha:
            raise ValueError("ARTIFACT_DRIFT")
        return path


class FakeConnector:
    def __init__(self, outcomes=None):
        self.outcomes = list(outcomes or [])
        self.calls = []

    def perform(self, snapshot, kind, content):
        self.calls.append((snapshot["job_id"], kind, str(content)))
        if self.outcomes:
            value = self.outcomes.pop(0)
            if value:
                raise value


def sending_database(tmp_path: Path, job_count: int = 2):
    path, jobs = stage5_database(tmp_path, job_count)
    material = MaterialRepository(path)
    items = []
    for job_id in jobs:
        request = material.create_request(job_id, None, "")
        pages = []
        for number in (1, 2):
            file = tmp_path / f"job-{job_id}-page-{number}.png"
            file.write_bytes(b"synthetic png " + str(job_id).encode() + str(number).encode())
            pages.append({"page": number, "path": str(file), "bytes": file.stat().st_size, "sha256": digest(file)})
        artifact = {"html": {}, "pdf": {}, "pages": pages}
        with transaction(path) as cx:
            cx.execute("UPDATE material_requests SET status='running' WHERE id=?", (request["id"],))
        resume = material.publish_resume(request["id"], {}, artifact, None)
        greeting = material.publish_greeting(request["id"], resume["id"], f"您好，这是虚构岗位 {job_id} 的招呼语", [], "ready", "manual", None)
        with transaction(path) as cx:
            cx.execute("UPDATE material_requests SET status='completed',greeting_status='success' WHERE id=?", (request["id"],))
        items.append({"job_id": job_id, "resume_version_id": resume["id"], "greeting_version_id": greeting["id"], "send_images": True})
    return path, jobs, items


def service(tmp_path: Path, job_count: int = 2, connector=None):
    path, jobs, items = sending_database(tmp_path, job_count)
    repository = SendRepository(path)
    connector = connector or FakeConnector()
    return SendService(repository, FakeRenderer(), connector, threading.Lock()), jobs, items, connector
