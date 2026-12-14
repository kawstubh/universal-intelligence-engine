import os
from fastapi.testclient import TestClient


def test_knowledge_endpoints_fail_closed_without_api_key(tmp_path, monkeypatch):
    monkeypatch.delenv("UIE_API_KEY", raising=False)
    monkeypatch.setenv("UIE_WEB_KNOWLEDGE_PATH", str(tmp_path / "web.sqlite3"))
    monkeypatch.setenv("UIE_INGESTION_QUEUE_PATH", str(tmp_path / "queue.sqlite3"))
    from universal_intelligence_engine.api import app
    client = TestClient(app)
    assert client.get("/v1/knowledge/stats").status_code == 503
    assert client.post("/v1/knowledge/queue/seed").status_code == 503


def test_knowledge_stats_requires_bearer_token(tmp_path, monkeypatch):
    monkeypatch.setenv("UIE_API_KEY", "test-key")
    monkeypatch.setenv("UIE_WEB_KNOWLEDGE_PATH", str(tmp_path / "web.sqlite3"))
    monkeypatch.setenv("UIE_INGESTION_QUEUE_PATH", str(tmp_path / "queue.sqlite3"))
    from universal_intelligence_engine.api import app
    client = TestClient(app)
    assert client.get("/v1/knowledge/stats", headers={"Authorization": "Bearer wrong"}).status_code == 401
    response = client.get("/v1/knowledge/stats", headers={"Authorization": "Bearer test-key"})
    assert response.status_code == 200
    assert response.json()["corpus"]["documents"] == 0

def test_learning_cycle_fails_closed_without_project_key(monkeypatch):
    monkeypatch.delenv("UIE_API_KEY", raising=False)
    from universal_intelligence_engine.api import app
    client = TestClient(app)
    response = client.post("/v1/learning/run", json={"query": "research gaps"})
    assert response.status_code == 503


def test_learning_cycle_uses_authenticated_project_pipeline_and_async_learner(monkeypatch):
    import asyncio
    from universal_intelligence_engine import api

    monkeypatch.setenv("UIE_ALLOWED_PROJECTS", "cuescene")
    monkeypatch.setenv("UIE_API_KEY_CUESCENE", "cuescene-test-key")
    pipeline_marker = object()
    monkeypatch.setattr(api, "_ingestion_pipeline", lambda project: pipeline_marker if project == "cuescene" else None)

    instances = []

    class FakeLearner:
        def __init__(self, pipeline, timeout_seconds):
            assert pipeline is pipeline_marker
            assert timeout_seconds == 60.0
            self.queries = []
            instances.append(self)

        async def arun_cycle(self, query):
            self.queries.append(query)
            return {"domains_processed": 1, "elapsed_seconds": 0.1, "timed_out": False}

    monkeypatch.setattr(api, "AutonomousLearner", FakeLearner)
    client = TestClient(api.app)
    response = client.post(
        "/v1/learning/run",
        headers={
            "Authorization": "Bearer cuescene-test-key",
            "X-UIE-Project": "cuescene",
        },
        json={"query": "  inspect current research gaps  "},
    )

    assert response.status_code == 200, response.text
    assert response.json()["project"] == "cuescene"
    assert response.json()["mode"] == "bounded_project_scoped_curiosity"
    assert response.json()["limits"] == {"max_seconds": 60, "max_domains": 3, "max_urls_per_domain": 5}
    assert instances[0].queries == ["inspect current research gaps"]


def test_learning_cycle_rejects_overlapping_project_runs(monkeypatch):
    from universal_intelligence_engine import api
    import threading

    monkeypatch.setenv("UIE_ALLOWED_PROJECTS", "cuescene")
    monkeypatch.setenv("UIE_API_KEY_CUESCENE", "cuescene-test-key")
    lock = api._project_learning_lock("cuescene")
    assert lock.acquire(blocking=False)
    try:
        client = TestClient(api.app)
        response = client.post(
            "/v1/learning/run",
            headers={
                "Authorization": "Bearer cuescene-test-key",
                "X-UIE-Project": "cuescene",
            },
            json={"query": "research"},
        )
        assert response.status_code == 409
    finally:
        lock.release()

def test_build_service_uses_project_scoped_reasoning_memory(tmp_path, monkeypatch):
    from universal_intelligence_engine import api

    monkeypatch.delenv("UIE_DATABASE_URL", raising=False)
    monkeypatch.delenv("UIE_MEMORY_DATABASE_URL", raising=False)
    monkeypatch.setenv("UIE_DATA_ROOT", str(tmp_path / "projects"))
    service = api.build_service("cuescene")

    expected = str(tmp_path / "projects" / "cuescene" / "claim_memory.sqlite3")
    coordinator = service.engine.reasoning_coordinator
    assert coordinator.deep_reflexion.memory.db_path == expected
    assert coordinator.reflexion.memory.db_path == expected


def test_default_and_product_services_have_separate_memory_paths(tmp_path, monkeypatch):
    from universal_intelligence_engine import api

    monkeypatch.delenv("UIE_DATABASE_URL", raising=False)
    monkeypatch.delenv("UIE_MEMORY_DATABASE_URL", raising=False)
    monkeypatch.setenv("UIE_DATA_ROOT", str(tmp_path / "projects"))
    default = api.build_service("default")
    oralyn = api.build_service("oralyn")
    default_path = default.engine.reasoning_coordinator.deep_reflexion.memory.db_path
    oralyn_path = oralyn.engine.reasoning_coordinator.deep_reflexion.memory.db_path

    assert default_path != oralyn_path
    assert default_path.replace("\\", "/").endswith("default/claim_memory.sqlite3")
    assert oralyn_path.replace("\\", "/").endswith("oralyn/claim_memory.sqlite3")
