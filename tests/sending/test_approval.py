from __future__ import annotations

import pytest

from backend.db import connect, transaction
from backend.collection.repository import CollectionRepository
from backend.collection.schemas import CreateTaskRequest
from backend.collection.service import CollectionExecutionActive, CollectionService
from backend.preparation.service import PreparationService
from backend.sending.repository import SendConflict
from tests.support.sending_fixtures import service


def test_batch_approval_freezes_versions_pages_text_and_is_idempotent(tmp_path):
    sender, jobs, items, _ = service(tmp_path)
    tasks = sender.approve("approval-batch0001", items)
    assert len(tasks) == 2
    assert [step["kind"] for step in tasks[0]["steps"]] == ["image", "image", "text"]
    assert tasks[0]["snapshot"]["greeting_version_id"] == items[0]["greeting_version_id"]
    assert tasks[0]["snapshot"]["pages"][0]["sha256"]
    assert [task["id"] for task in sender.approve("approval-batch0001", items)] == [task["id"] for task in tasks]
    with pytest.raises(SendConflict, match="IDEMPOTENCY_KEY_CONFLICT"):
        sender.approve("approval-batch0001", [{**items[0], "send_images": False}, items[1]])


def test_batch_is_atomic_and_collection_excludes_approval(tmp_path):
    sender, jobs, items, _ = service(tmp_path)
    with pytest.raises(SendConflict):
        sender.approve("approval-batch0002", [items[0], {**items[1], "greeting_version_id": items[0]["greeting_version_id"]}])
    with connect(sender.repository.path) as cx:
        assert cx.execute("SELECT count(*) FROM send_tasks").fetchone()[0] == 0
    with transaction(sender.repository.path) as cx:
        cx.execute("INSERT INTO collection_tasks(id,platform,search_snapshot_json,search_snapshot_sha256,settings_snapshot_json,settings_snapshot_sha256,status,created_at,updated_at) VALUES('collection-test','boss','{}',?,'{}',?,'pending','now','now')", ("0"*64,"0"*64))
    with pytest.raises(SendConflict, match="COLLECTION_ACTIVE"):
        sender.approve("approval-batch0003", items)
    with connect(sender.repository.path) as cx:
        assert cx.execute("SELECT count(*) FROM send_tasks").fetchone()[0] == 0


def test_text_only_and_later_material_change_do_not_rewrite_frozen_task(tmp_path):
    sender, jobs, items, _ = service(tmp_path, 1)
    item = {**items[0], "send_images": False}
    task = sender.approve("approval-textonly", [item])[0]
    assert [step["kind"] for step in task["steps"]] == ["text"]
    with transaction(sender.repository.path) as cx:
        cx.execute("UPDATE greeting_versions SET text='后续改动' WHERE id=?", (item["greeting_version_id"],))
    assert sender.repository.task(task["id"])["snapshot"]["greeting_text"] == task["snapshot"]["greeting_text"]


def test_collection_create_and_resume_exclude_active_send(tmp_path):
    sender, jobs, items, _ = service(tmp_path, 1)
    collection = CollectionService(CollectionRepository(sender.repository.path), PreparationService(sender.repository.path), shared_execution_lock=sender.execution_lock)
    collection.send_repository = sender.repository
    old = collection.create(CreateTaskRequest())
    collection.pause(old["id"])
    sender.approve("approval-exclusion", items)
    with pytest.raises(CollectionExecutionActive, match="SEND_ACTIVE"):
        collection.create(CreateTaskRequest())
    with pytest.raises(CollectionExecutionActive, match="SEND_ACTIVE"):
        collection.run(old["id"], continued=True)
    sender.run_batch("approval-exclusion")
    assert collection.create(CreateTaskRequest())["status"] == "pending"


def test_sent_version_pair_cannot_be_reapproved_under_new_key(tmp_path):
    sender, _, items, _ = service(tmp_path, 1)
    sender.approve("approval-once0001", items)
    sender.run_batch("approval-once0001")
    with pytest.raises(SendConflict, match="VERSION_PAIR_ALREADY_SENT"):
        sender.approve("approval-once0002", items)
