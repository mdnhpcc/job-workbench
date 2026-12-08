from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from backend.app import app, security
from backend.collection import cities
from backend.collection.connectors.boss import build_search_parameters
from backend.collection.connectors.fixture import InMemoryFixtureConnector
from backend.collection.service import CollectionService
from backend.preparation.service import PreparationService
from tests.support.collection_fixtures import repository


class DirectoryConnector(InMemoryFixtureConnector):
    def list_batch(self, number, search):
        self.actions.append(build_search_parameters(search, number)["city"])
        self.list_state = "confirmed_end" if number == 2 else "advanced"
        return []


@pytest.fixture
def local(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    monkeypatch.setenv("JOB_WORKBENCH_RUNTIME_ROOT", str(runtime))
    repo = repository(tmp_path)
    service = CollectionService(repo, PreparationService(repo.path), DirectoryConnector)
    monkeypatch.setattr(app.state, "collection_service", service, raising=False)
    transport = MagicMock()
    monkeypatch.setattr(cities.http.client, "HTTPSConnection", transport)
    client = TestClient(app, headers={"x-session-token": security.session_token})
    return client, runtime, repo, transport


def test_offline_directory_serves_existing_and_added_cities(local):
    client, runtime, repo, transport = local
    codes = client.get("/api/collection/config").json()["cities"]
    assert len(codes) == 373 and "全国" not in codes
    assert list(codes)[2] == "深圳"

    for name, code in {"深圳": "101280600", "惠州": "101280300", "温州": "101210700"}.items():
        assert codes[name] == code
        created = client.post("/api/collection/tasks", json={"search": {"cities": [name]}})
        assert created.status_code == 200
        task = created.json()
        assert task["search"]["cities"] == [name]
        assert build_search_parameters(task["search"], 1)["city"] == code
        repo.set_status(task["id"], "completed")

    for search in (
        {"cities": ["全国"]},
        {"cities": ["101280600"]},
        {"cities": ["深圳"], "city_code": "101280600"},
        {"cities": ["深圳"], cities.SNAPSHOT_CITY_CODE: "101280600"},
    ):
        assert client.post("/api/collection/tasks", json={"search": search}).status_code == 422
    assert list(runtime.iterdir()) == []
    transport.assert_not_called()


def test_only_authenticated_refresh_replaces_cache_and_invalid_update_preserves_it(local):
    client, runtime, repo, transport = local
    url = "/api/settings/boss-cities/refresh"
    tasks = "/api/collection/tasks"
    baseline = client.get("/api/collection/config").json()["cities"]
    assert TestClient(app).post(url, json={}).status_code == 403
    transport.assert_not_called()

    old = client.post(tasks, json={"search": {"cities": ["温州"]}}).json()
    old_url = f"{tasks}/{old['id']}"
    assert cities.SNAPSHOT_CITY_CODE not in old["search"]
    assert client.post(f"{old_url}/pause", json={}).json()["status"] == "paused"

    # Simulate a catalogue change so the read and runner cannot pass on built-in codes.
    refreshed = {**baseline, "温州市": "199999999"}
    del refreshed["温州"]
    entries = [
        {"name": name, "code": int(code), "hot": name == "温州市"}
        for name, code in refreshed.items()
    ]
    connection = transport.return_value
    response = connection.getresponse.return_value.__enter__.return_value
    response.status = 200
    response.read.side_effect = [
        json.dumps({"code": 0, "zpData": {"cityGroup": [{"firstChar": "A", "cityList": entries}]}}).encode(),
        b'{"code":0,"zpData":{"cityGroup":[]}}',
    ]

    success = client.post(url, json={})
    assert success.status_code == 200 and success.json() == {"count": 373}
    transport.assert_called_once_with("www.zhipin.com", timeout=5)
    connection.request.assert_called_once_with(
        "GET", "/wapi/zpCommon/data/cityGroup.json", headers={"Accept": "application/json"},
    )
    cache = runtime / "boss_cities.json"
    before = cache.read_bytes()
    active = client.get("/api/collection/config").json()["cities"]
    assert active == refreshed and next(iter(active)) == "温州市"

    assert client.post(tasks, json={"search": old["search"]}).status_code == 422
    resumed = client.post(f"{old_url}/continue", json={}).json()
    assert resumed["status"] == "completed" and resumed["search"] == old["search"]
    assert repo.task(old["id"])["cursor"]["actions"] == ["101210700", "101210700"]

    legacy_id = repo.create_task(old["fixture_id"], old["search"], old["settings"])
    assert client.post(f"{tasks}/{legacy_id}/run", json={}).json()["status"] == "completed"
    assert repo.task(legacy_id)["cursor"]["actions"] == ["101210700", "101210700"]

    task = client.post(tasks, json={"search": {"cities": ["温州市"]}}).json()
    task_url = f"{tasks}/{task['id']}"
    assert task["search"]["cities"] == ["温州市"] and cities.SNAPSHOT_CITY_CODE not in task["search"]
    assert client.get(task_url).json()["search"] == task["search"]

    rejected = client.post(url, json={})
    assert rejected.status_code == 502
    assert rejected.json()["error"] == {
        "code": "CITY_DIRECTORY_REFRESH_FAILED",
        "message": "BOSS 城市目录更新失败，仍使用上次可用的目录。",
    }
    assert cache.read_bytes() == before and list(runtime.iterdir()) == [cache]
    assert client.get("/api/collection/config").json()["cities"] == active
    assert transport.call_count == 2

    cache.write_text('{"温州市":"199999999"}', encoding="utf-8")
    assert client.get("/api/collection/config").json()["cities"] == baseline
    run = client.post(f"{task_url}/run", json={}).json()
    assert run["status"] == "completed" and run["search"] == task["search"]
    assert repo.task(task["id"])["cursor"]["actions"] == ["199999999", "199999999"]
