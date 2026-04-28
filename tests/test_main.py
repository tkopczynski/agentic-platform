from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app import main
from app.main import app


def test_health():
    r = TestClient(app).get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_lifespan_starts_and_shuts_down_mcp_client(monkeypatch):
    fake = AsyncMock()
    fake.startup = AsyncMock()
    fake.shutdown = AsyncMock()
    fake.tool_names = set()
    monkeypatch.setattr(main, "mcp_client", fake)

    with TestClient(app) as c:
        # While the context is open, the app is "running" — startup should have been awaited.
        fake.startup.assert_awaited_once_with(
            main.MCP_SERVER_COMMAND, main.MCP_SERVER_ARGS
        )
        fake.shutdown.assert_not_awaited()
        # Health still works while the lifespan is active.
        assert c.get("/api/health").status_code == 200

    fake.shutdown.assert_awaited_once()


def test_lifespan_raises_on_tool_name_collision(monkeypatch):
    fake = AsyncMock()
    fake.startup = AsyncMock()
    fake.shutdown = AsyncMock()
    fake.tool_names = {"save_file", "list_dir"}  # collides with local save_file
    monkeypatch.setattr(main, "mcp_client", fake)

    with pytest.raises(RuntimeError, match="save_file"):
        with TestClient(app):
            pass

    # Cleanup must still be called when collision is detected.
    fake.startup.assert_awaited_once()
    fake.shutdown.assert_awaited_once()
