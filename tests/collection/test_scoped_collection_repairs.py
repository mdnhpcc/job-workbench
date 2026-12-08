"""TEST ONLY: synthetic regressions, independent of any saved real collection."""
import json

import pytest

from backend.collection.filters import prefilter
from backend.collection.schemas import Card
from backend.collection.connectors.fixture import InMemoryFixtureConnector, SafetySignal
from backend.collection.repository import sha256_text
from backend.collection.runner import CollectionRunner
from backend.db import connect
from backend.materials.input_builder import build_material_input, model_visible_input
from backend.materials.interview import _plain_jd
from backend.preparation.repository import PreparationDrift, load_valid_preparation
from backend.preparation.schemas import PARSER_VERSION, SharedPayload
from backend.preparation.service import PreparationService
from backend.reviews.input_builder import build_review_input
from tests.support.collection_fixtures import card, repository, search, settings
from tests.collection.test_preparation import queued_attempt


@pytest.mark.parametrize("value,expected", [("深圳·南山区·科技园", "深圳"), (" 深圳 ·福田区", "深圳"), ("广州·天河区", "广州"), ("", "")])
def test_city_is_supplied_city_only_for_cards_filter_storage_and_preparation(tmp_path, value, expected):
    candidate = card(city=value)
    assert Card.model_validate(candidate).city == expected
    query = {**search(), "cities": ["深圳"]}
    assert prefilter(candidate, query)[0] == (expected in {"深圳", ""})
    repo = repository(tmp_path)
    task = repo.create_task("local-basic", query, settings())
    batch = repo.reserve_batch(task, "synthetic", 60)
    repo.stage_card(batch, candidate, query)
    with connect(repo.path) as cx:
        stored = cx.execute("SELECT card_snapshot_json FROM collection_batch_encounters").fetchone()[0]
        assert json.loads(stored)["city"] == expected
    payload, _, metadata, _ = PreparationService._build("无标题正文：负责合成数据接口开发、排查错误及维护测试。" * 8, candidate)
    assert json.loads(payload)["city"] == expected
    # Original source metadata remains exact, including historical values.
    assert json.loads(metadata)["city"] == value


@pytest.mark.parametrize("heading", ["岗位职责：", "1. 岗位职责：", "## 岗位职责：", "**岗位职责**：", "（一）岗位职责：", "【岗位职责】："])
def test_common_headings_can_share_a_line_with_text(heading):
    duty = "TEST ONLY 负责虚构接口开发与自动化测试。"
    requirement = "TEST ONLY 熟悉数据一致性验证及异常处理。"
    payload = json.loads(PreparationService._build(heading + duty + "\n二、任职要求：" + requirement, card())[0])
    assert payload["duties"] == [duty]
    assert payload["requirements"] == [requirement]


def test_unclassified_text_is_neutral_redacted_and_reaches_every_downstream():
    raw = "TEST ONLY 这是未确认分类的虚构正文，讨论数据接口、错误诊断和结果复核。\n" * 12
    raw += "联系方式：13800138000 test@example.test"
    payload = json.loads(PreparationService._build(raw, card())[0])
    assert not payload["duties"] and not payload["requirements"] and not payload["benefits"]
    assert payload["unclassified"][:12] == raw.splitlines()[:12]
    assert {e["section"] for e in payload["evidence"]} == {"unclassified"}
    assert "13800138000" not in json.dumps(payload) and "test@example.test" not in json.dumps(payload)
    review = build_review_input(job=card(), preparation=payload, fact_version_id="f", facts={}, preference_version_id="p", preferences={})
    assert "岗位正文（未确认分类）" in review["job"]["jd_text"]
    assert raw.splitlines()[0] in review["job"]["jd_text"]
    material = build_material_input(job={**card(), "id": 1}, preparation=payload, facts={}, preferences={}, selection={"project_display_count": 0, "project_item_display_count": 0, "skill_display_count": 0, "work_item_display_count": 0}, ids={"detail_version_id": 1, "preparation_id": 1}, review=None, greeting_preference="")
    assert model_visible_input(material)["jd"]["unclassified"] == payload["unclassified"]
    assert raw.splitlines()[0] in _plain_jd(payload)
    assert "岗位正文（未确认分类）" in _plain_jd(payload)


def test_old_optional_payload_hash_roundtrip_and_parser_cache_rebuild(tmp_path):
    old = {"title": "TEST ONLY", "city": "深圳", "salary": "面议", "experience": "不限", "education": "不限", "completeness": "limited", "duties": [], "requirements": [], "benefits": [], "evidence": []}
    assert SharedPayload.model_validate(old).model_dump(mode="json") == old
    repo = repository(tmp_path)
    task = repo.create_task("local-basic", search(), settings())
    encounter, attempt = queued_attempt(repo, task, "one", card())
    repo.store_attempt_raw(attempt, "TEST ONLY 未分类正文，保留原字并提供接口开发及测试验证信息。" * 12, "2026-10-29")
    first = PreparationService(repo.path).promote(attempt)
    repo.consume_encounter(encounter)
    with connect(repo.path) as cx:
        cx.execute("UPDATE shared_jd_preparations SET parser_version='stage3-parser-v1' WHERE id=?", (first,))
        row = cx.execute("SELECT * FROM shared_jd_preparations WHERE id=?", (first,)).fetchone()
        job = cx.execute("SELECT id FROM jobs").fetchone()[0]
    with pytest.raises(PreparationDrift, match="PREPARATION_VERSION_DRIFT"):
        load_valid_preparation(repo.path, first, expected_source_sha256=row["source_sha256"], expected_metadata_sha256=row["metadata_sha256"])
    rebuilt = PreparationService(repo.path).rebuild_current(job)
    assert rebuilt != first and PARSER_VERSION == "stage3-parser-v2"
    assert PreparationService(repo.path).rebuild_current(job) == rebuilt
    with connect(repo.path) as cx:
        assert dict(cx.execute("SELECT * FROM shared_jd_preparations WHERE id=?", (first,)).fetchone()) == dict(row)


def test_definitive_failure_consumes_once_then_only_fifth_encounter_is_due(tmp_path):
    repo = repository(tmp_path)
    task = repo.create_task("local-basic", search(), settings())
    calls = []
    class Failing(InMemoryFixtureConnector):
        def list_batch(self, number, _query):
            return [Card.model_validate(card())]
        def detail(self, identifier):
            calls.append(identifier)
            from backend.collection.schemas import Detail
            return Detail(raw_text="太短", acquired_at="2026-10-29")
        def wait(self, *_):
            return False
    result = CollectionRunner(repo, PreparationService(repo.path), Failing).run(task)
    assert result["status"] == "completed" and len(calls) == 1
    assert result["counts"]["detail_failed"] == 1 and not repo.due_encounters(task)
    with connect(repo.path) as cx:
        failure = cx.execute("SELECT * FROM collection_detail_attempts").fetchone()
        assert failure["error"] == "REDACTION_RETENTION_FAILED" and failure["temporary_raw_text"] == "太短"
        assert cx.execute("SELECT queue_status FROM collection_batch_encounters WHERE id=?", (failure["encounter_id"],)).fetchone()[0] == "consumed"
    batch = repo.reserve_batch(task, "sixth-encounter", 60)
    assert repo.stage_card(batch, card(), search())["queue_status"] == "consumed"
    next_task = repo.create_task("local-basic", search(), settings())
    next_batch = repo.reserve_batch(next_task, "second-task", 60)
    assert repo.stage_card(next_batch, card(), search())["queue_status"] == "not_due"


def test_safety_signal_still_stops_without_consuming_or_retry(tmp_path):
    repo = repository(tmp_path)
    task = repo.create_task("local-basic", search(), settings())
    class Safety(InMemoryFixtureConnector):
        def list_batch(self, *_): return [Card.model_validate(card())]
        def detail(self, *_): raise SafetySignal("captcha")
        def wait(self, *_): return False
    result = CollectionRunner(repo, PreparationService(repo.path), Safety).run(task)
    assert result["status"] == "failed" and result["stop_reason"] == "safety_captcha"
    with connect(repo.path) as cx:
        assert [row[0] for row in cx.execute("SELECT status FROM collection_detail_attempts")] == ["reserved"]
    assert len(repo.due_encounters(task)) == 1


def test_legacy_failed_queue_is_not_automatically_retried_or_rewritten(tmp_path):
    repo = repository(tmp_path)
    task = repo.create_task("local-basic", search(), settings())
    encounter, attempt = queued_attempt(repo, task, "legacy", card())
    with connect(repo.path) as cx:
        cx.execute("UPDATE collection_detail_attempts SET status='failed',error='REDACTION_RETENTION_FAILED' WHERE id=?", (attempt,))
        before = dict(cx.execute("SELECT * FROM collection_batch_encounters WHERE id=?", (encounter,)).fetchone())
    assert not repo.due_encounters(task)
    with pytest.raises(ValueError, match="QUEUE_TASK_MISMATCH"):
        repo.reserve_detail(task, encounter, before["queue_token"], 150)
    with connect(repo.path) as cx:
        assert dict(cx.execute("SELECT * FROM collection_batch_encounters WHERE id=?", (encounter,)).fetchone()) == before
        assert cx.execute("SELECT count(*) FROM collection_detail_attempts").fetchone()[0] == 1
