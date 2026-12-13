"""Database-backed public-demo rate-limit tests."""
import asyncio
import pytest
from fastapi import HTTPException

from universal_intelligence_engine import public_demo
from universal_intelligence_engine.db.storage_engine import StorageEngine

def test_rate_limit_is_shared_database_state(monkeypatch):
    monkeypatch.setenv("PUBLIC_UIE_DEMO_RATE_LIMIT_SECRET", "test-rate-limit-pepper")
    monkeypatch.setenv("PUBLIC_UIE_DEMO_HOURLY_LIMIT", "1")
    async def exercise():
        storage = StorageEngine(url="sqlite:///:memory:")
        await storage.connect()
        await storage.execute(
            """CREATE TABLE uie_public_demo_rate_limits (
                bucket_key TEXT NOT NULL,
                window_start BIGINT NOT NULL,
                hits INTEGER NOT NULL,
                PRIMARY KEY (bucket_key, window_start)
            )"""
        )
        monkeypatch.setattr(public_demo, "_storage", storage)
        try:
            await public_demo._consume_rate_limit("198.51.100.10")
            with pytest.raises(HTTPException) as exc:
                await public_demo._consume_rate_limit("198.51.100.10")
            assert exc.value.status_code == 429
        finally:
            await storage.close()
            monkeypatch.setattr(public_demo, "_storage", None)
    asyncio.run(exercise())
