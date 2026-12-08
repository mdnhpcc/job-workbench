from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.db import connect, transaction
from backend.materials.repository import MaterialIntegrityError, MaterialRepository
from backend.materials.service import MaterialService
from backend.materials.generator import FixtureMaterialAdapter
from backend.profiles.schemas import canonical_json
from backend.reviews.input_builder import sha256_text
from backend.sending.repository import SendConflict, SendRepository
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
    artifact = {"html": _record(directory / "resume.html"), "pdf": {**_record(directory / "resume.pdf"), "page_count": 1}, "pages": [{"page": 1, **_record(directory / "page-1.png")}]}
    resume = repo.publish_resume(request["id"], {}, artifact, None, version_id=resume_id)
    greeting = repo.publish_greeting(request["id"], resume_id, "虚构岗位，Python", ["skill-v1"], "ready", "fake", None)
    repo.finish(request["id"], 0)
    return request, resume, greeting, directory


def _service(repo: MaterialRepository, root: Path) -> MaterialService:
    return MaterialService(repo, SimpleNamespace(root=root), execution_lock=threading.Lock())  # type: ignore[arg-type]


def test_restart_interrupts_pending_and_running_without_claim(tmp_path):
    path, jobs = stage5_database(tmp_path, 2)
    repo = MaterialRepository(path)
    pending = repo.create_request(jobs[0], None, "")
    running = repo.create_request(jobs[1], None, "")
    repo.claim_next()
    assert repo.interrupt_orphaned() == 2
    assert repo.claim_next() is None
    assert repo.request(pending["id"])["status"] == "interrupted"
    assert repo.request(running["id"])["status"] == "interrupted"


def test_history_reports_each_version_change(tmp_path):
    path, jobs = stage5_database(tmp_path, 1)
    repo = MaterialRepository(path)
    request = repo.create_request(jobs[0], None, "")
    assert repo.history(jobs[0])[0]["version_changes"] == []
    with transaction(path) as cx:
        pref_payload = json.loads(
            cx.execute("SELECT payload_json FROM job_preference_versions ORDER BY seq DESC LIMIT 1").fetchone()[0]
        )
        pref_payload["priorities"] = [*pref_payload.get("priorities", []), "TEST ONLY 材料偏好变化"]
        pref_json = canonical_json(pref_payload)
        cx.execute("INSERT INTO candidate_fact_versions(id,schema_version,payload_json,payload_sha256,source_json,created_at) SELECT 'fact-next',schema_version,payload_json,payload_sha256,source_json,created_at FROM candidate_fact_versions ORDER BY seq DESC LIMIT 1")
        cx.execute("INSERT INTO resume_selection_versions(id,fact_version_id,schema_version,payload_json,payload_sha256,created_at) SELECT 'selection-next','fact-next',schema_version,payload_json,payload_sha256,created_at FROM resume_selection_versions ORDER BY seq DESC LIMIT 1")
        cx.execute("INSERT INTO job_preference_versions(id,schema_version,payload_json,payload_sha256,created_at) SELECT 'preference-next',schema_version,?,?,created_at FROM job_preference_versions ORDER BY seq DESC LIMIT 1", (pref_json, sha256_text(pref_json)))
        cx.execute("UPDATE jobs SET current_detail_version_id=NULL,current_preparation_id=NULL WHERE id=?", (jobs[0],))
    changed = repo.history(jobs[0])[0]
    assert changed["id"] == request["id"]
    assert set(changed["version_changes"]) == {"fact_version_id", "preference_version_id", "selection_version_id", "detail_version_id", "preparation_id"}
    assert changed["material_update_available"]


def test_greeting_regeneration_corrects_once_and_stops(tmp_path):
    path, jobs = stage5_database(tmp_path, 1)
    repo = MaterialRepository(path)
    request = repo.create_request(jobs[0], None, "")

    class Adapter:
        calls = 0
        invalid_twice = False

        def generate(self, invocation):
            self.calls += 1
            if self.calls == 1 or self.invalid_twice:
                return "{bad json"
            return FixtureMaterialAdapter().generate(invocation)

    adapter = Adapter()
    service = MaterialService(repo, SimpleNamespace(), adapter)  # type: ignore[arg-type]
    result = service.regenerate_greeting(request["id"], None, None)
    assert result["id"] and adapter.calls == 2
    adapter.calls = 0
    adapter.invalid_twice = True
    with pytest.raises(MaterialIntegrityError, match="INVALID_JSON"):
        service.regenerate_greeting(request["id"], None, result["id"])
    assert adapter.calls == 2


def test_historical_page_does_not_require_current_jd(tmp_path):
    path, jobs = stage5_database(tmp_path, 1)
    root = tmp_path / "materials"
    root.mkdir()
    repo = MaterialRepository(path)
    request, resume, _, directory = _publish(repo, root, jobs[0])
    with transaction(path) as cx:
        cx.execute("UPDATE jobs SET current_detail_version_id=NULL,current_preparation_id=NULL WHERE id=?", (jobs[0],))

    def verify_artifact(artifact, request_id, resume_id):
        assert request_id == request["id"] and resume_id == resume["id"]
        assert artifact["pages"][0]["sha256"] == hashlib.sha256((directory / "page-1.png").read_bytes()).hexdigest()

    renderer = SimpleNamespace(root=root, verify_artifact=verify_artifact, verify_page=lambda path, digest: path)
    assert MaterialService(repo, renderer).page_path(resume["id"], 1) == directory / "page-1.png"  # type: ignore[arg-type]


def test_cleanup_keeps_latest_and_active_send_then_retries_partial_failure(tmp_path, monkeypatch):
    path, jobs = stage5_database(tmp_path, 1)
    root = tmp_path / "materials"
    root.mkdir()
    repo = MaterialRepository(path)
    first = _publish(repo, root, jobs[0])
    send = SendRepository(path)
    snapshots = send.prepare([{"job_id": jobs[0], "resume_version_id": first[1]["id"], "greeting_version_id": first[2]["id"], "send_images": True}], SimpleNamespace(verify_artifact=lambda *_: None))
    task = send.approve("batch-test", snapshots)[0]
    second = _publish(repo, root, jobs[0])
    service = _service(repo, root)
    service.cleanup_job(jobs[0])
    assert all(path.exists() for path in first[3].iterdir())
    assert all(path.exists() for path in second[3].iterdir())
    with transaction(path) as cx:
        cx.execute("UPDATE send_tasks SET status='failed' WHERE id=?", (task["id"],))
        cx.execute("UPDATE send_steps SET status='success' WHERE task_id=? AND kind='image'", (task["id"],))
    third = _publish(repo, root, jobs[0])
    original_unlink = Path.unlink
    failed = False

    def fail_once(path: Path, *args, **kwargs):
        nonlocal failed
        if path == second[3] / "resume.pdf" and not failed:
            failed = True
            raise OSError("synthetic delete failure")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_once)
    service.cleanup_job(jobs[0])
    assert all(path.exists() for path in first[3].iterdir())
    assert (second[3] / "resume.pdf").exists()
    assert repo.history(jobs[0])[1]["resume_versions"] == []
    with connect(path) as cx:
        artifact = json.loads(cx.execute("SELECT artifact_json FROM resume_versions WHERE id=?", (second[1]["id"],)).fetchone()[0])
    assert artifact["cleanup"]["status"] == "cleanup_failed" and artifact["cleanup"]["error"]
    assert repo.history(jobs[0])[1]["artifact_cleanup"][0]["error"]
    service.cleanup_job(jobs[0])
    assert not any(path.is_file() for path in second[3].iterdir())
    assert all(path.exists() for path in third[3].iterdir())
    with connect(path) as cx:
        artifact = json.loads(cx.execute("SELECT artifact_json FROM resume_versions WHERE id=?", (second[1]["id"],)).fetchone()[0])
    assert artifact["cleanup"]["status"] == "cleaned"
    with pytest.raises(MaterialIntegrityError, match="RESUME_ARTIFACT_CLEANED"):
        repo.resume(second[1]["id"])
    with pytest.raises(SendConflict):
        send.prepare([{"job_id": jobs[0], "resume_version_id": second[1]["id"], "greeting_version_id": second[2]["id"], "send_images": True}], SimpleNamespace(verify_artifact=lambda *_: None))


def test_cleanup_rejects_path_escape_without_deleting_external_file(tmp_path):
    path, jobs = stage5_database(tmp_path, 1)
    root = tmp_path / "materials"
    root.mkdir()
    repo = MaterialRepository(path)
    old = _publish(repo, root, jobs[0])
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"synthetic outside")
    with transaction(path) as cx:
        artifact = json.loads(cx.execute("SELECT artifact_json FROM resume_versions WHERE id=?", (old[1]["id"],)).fetchone()[0])
        artifact["pages"][0] = {"page": 1, **_record(outside)}
        raw = canonical_json(artifact)
        cx.execute("UPDATE resume_versions SET artifact_json=?,artifact_sha256=? WHERE id=?", (raw, sha256_text(raw), old[1]["id"]))
    _publish(repo, root, jobs[0])
    _service(repo, root).cleanup_job(jobs[0])
    assert outside.read_bytes() == b"synthetic outside"
    assert all(path.exists() for path in old[3].iterdir())
    with connect(path) as cx:
        artifact = json.loads(cx.execute("SELECT artifact_json FROM resume_versions WHERE id=?", (old[1]["id"],)).fetchone()[0])
    assert artifact["cleanup"]["status"] == "cleanup_failed"


def test_cleanup_rejects_reparse_root_before_marking_portably(tmp_path, monkeypatch):
    path, jobs = stage5_database(tmp_path, 1)
    root = tmp_path / "materials"
    root.mkdir()
    repo = MaterialRepository(path)
    old = _publish(repo, root, jobs[0])
    _publish(repo, root, jobs[0])
    with connect(path) as cx:
        before = cx.execute("SELECT artifact_json FROM resume_versions WHERE id=?", (old[1]["id"],)).fetchone()[0]
    original_lstat = Path.lstat

    def reparse_root(item: Path):
        if item == root:
            return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
        return original_lstat(item)

    monkeypatch.setattr(Path, "lstat", reparse_root)
    with pytest.raises(MaterialIntegrityError, match="MATERIAL_CLEANUP_ROOT_INVALID"):
        _service(repo, root).cleanup_job(jobs[0])
    with connect(path) as cx:
        assert cx.execute("SELECT artifact_json FROM resume_versions WHERE id=?", (old[1]["id"],)).fetchone()[0] == before
    assert all(file.is_file() for file in old[3].iterdir())


@pytest.mark.skipif(os.name != "nt", reason="Windows directory junction regression")
def test_cleanup_rejects_materials_root_replaced_by_junction(tmp_path):
    path, jobs = stage5_database(tmp_path, 1)
    root = tmp_path / "materials"
    root.mkdir()
    repo = MaterialRepository(path)
    old = _publish(repo, root, jobs[0])
    _publish(repo, root, jobs[0])
    service = _service(repo, root)
    with connect(path) as cx:
        before = cx.execute("SELECT artifact_json FROM resume_versions WHERE id=?", (old[1]["id"],)).fetchone()[0]
    relocated = tmp_path / "relocated-materials"
    root.rename(relocated)
    created = subprocess.run([os.environ.get("ComSpec", "cmd.exe"), "/c", "mklink", "/J", str(root), str(relocated)], capture_output=True, text=True, check=False)
    if created.returncode != 0:
        pytest.skip(f"Windows junction creation unavailable (exit {created.returncode})")
    assert root.is_junction()
    with pytest.raises(MaterialIntegrityError, match="MATERIAL_CLEANUP_ROOT_INVALID"):
        service.cleanup_job(jobs[0])
    with connect(path) as cx:
        assert cx.execute("SELECT artifact_json FROM resume_versions WHERE id=?", (old[1]["id"],)).fetchone()[0] == before
    assert all(file.is_file() for file in old[3].iterdir())
