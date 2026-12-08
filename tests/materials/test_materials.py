from __future__ import annotations

import time
import pytest

from backend.db import connect,transaction
from backend.materials.generator import FixtureMaterialAdapter
from backend.materials.repository import MaterialConflict,MaterialIntegrityError,MaterialRepository
from backend.materials.service import MaterialService
from tests.support.material_fixtures import stage5_database


def test_fifo_job_local_busy_interruption_and_continue_state(tmp_path):
    path,jobs=stage5_database(tmp_path,2);repo=MaterialRepository(path);one=repo.create_request(jobs[0],None,"");two=repo.create_request(jobs[1],None,"")
    assert repo.claim_next()["id"]==one["id"]
    with transaction(path) as cx:cx.execute("UPDATE material_requests SET status='running' WHERE id=?",(two["id"],))
    assert repo.interrupt_orphaned()==2
    assert {repo.request(one["id"])["status"],repo.request(two["id"])["status"]}=={"interrupted"}


def test_append_only_versions_and_partial_success_pairing(tmp_path):
    path,jobs=stage5_database(tmp_path,1);repo=MaterialRepository(path);item=repo.create_request(jobs[0],None,"");repo.claim_next()
    resume=repo.publish_resume(item["id"],{"basic_info":[],"skills":[],"work_experiences":[],"projects":[],"education":[{"id":"e","text":"x"}],"certificates":[]},{"pages":[]},None)
    repo.mark_part_failure(item["id"],"greeting","GREETING_INVALID");repo.finish(item["id"],1)
    loaded=repo.request(item["id"]);assert loaded["status"]=="partial" and loaded["resume_versions"][0]["id"]==resume["id"] and loaded["greeting_versions"]==[]


def test_batch_error_leaves_no_pending_rows(tmp_path):
    path,jobs=stage5_database(tmp_path,2);repo=MaterialRepository(path)
    with pytest.raises(MaterialIntegrityError):repo.create_requests_atomic([jobs[0],999999],"")
    with connect(path) as cx:assert cx.execute("SELECT count(*) FROM material_requests").fetchone()[0]==0
    repo.create_request(jobs[1],None,"")
    with pytest.raises(MaterialConflict):repo.create_requests_atomic(jobs,"")
    with connect(path) as cx:assert cx.execute("SELECT count(*) FROM material_requests").fetchone()[0]==1


class _Renderer:
    def __init__(self,fail=False):self.fail=fail;self.calls=[]
    def render(self,request_id,version_id,content,layout):
        self.calls.append(request_id)
        if self.fail:raise RuntimeError("RENDER_FAILED")
        return {"pages":[]}


class _Adapter:
    def __init__(self):self.jobs=[]
    def generate(self,invocation):
        if invocation.stage=="material":
            self.jobs.append(invocation.material_input["job"]["id"])
        return FixtureMaterialAdapter().generate(invocation)


def _terminal(repo,request_id):
    until=time.monotonic()+8
    while time.monotonic()<until:
        row=repo.request(request_id)
        if row["status"] not in ("pending","running"):return row
        time.sleep(.02)
    raise AssertionError("worker did not complete")


def test_real_worker_fifo_duplicate_start_and_resume_failure_greeting_edit(tmp_path):
    path,jobs=stage5_database(tmp_path,2);repo=MaterialRepository(path)
    first=repo.create_request(jobs[0],None,"");second=repo.create_request(jobs[1],None,"")
    adapter=_Adapter();renderer=_Renderer(fail=True);service=MaterialService(repo,renderer,adapter)
    try:
        service.start();service.start()
        one=_terminal(repo,first["id"]);two=_terminal(repo,second["id"])
        assert adapter.jobs==jobs and one["status"]==two["status"]=="partial"
        assert one["resume_status"]=="failed" and one["greeting_status"]=="success"
        assert one["greeting_versions"][-1]["resume_version_id"] is None
        greeting=one["greeting_versions"][-1]
        edited=service.edit_greeting(first["id"],None,greeting["id"],greeting["text"],greeting["evidence_ids"])
        regenerated=service.regenerate_greeting(first["id"],None,edited["id"])
        assert regenerated["parent_version_id"]==edited["id"] and regenerated["resume_version_id"] is None
    finally:service.shutdown()


def test_worker_restart_continue_only_missing_part(tmp_path):
    path,jobs=stage5_database(tmp_path,1);repo=MaterialRepository(path);item=repo.create_request(jobs[0],None,"")
    repo.claim_next();resume=repo.publish_resume(item["id"],{"basic_info":[]},{"pages":[]},None)
    assert repo.interrupt_orphaned()==1
    renderer=_Renderer();service=MaterialService(repo,renderer,_Adapter())
    try:
        service.continue_request(item["id"]);done=_terminal(repo,item["id"])
        assert done["status"]=="completed" and [value["id"] for value in done["resume_versions"]]==[resume["id"]]
        assert len(done["greeting_versions"])==1 and renderer.calls==[]
    finally:service.shutdown()
