from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from app import main
from app.main import app

client = TestClient(app)


def test_run_returns_claude_output(monkeypatch):
    fake = SimpleNamespace(content=[SimpleNamespace(text="hello back")])
    mock = AsyncMock(return_value=fake)
    monkeypatch.setattr(main.client.messages, "create", mock)

    r = client.post("/api/run", json={"instructions": "hi"})

    assert r.status_code == 200
    assert r.json() == {"status": "ok", "output": "hello back"}
    mock.assert_awaited_once()
    call = mock.await_args
    assert call.kwargs["model"] == "claude-opus-4-7"
    assert call.kwargs["max_tokens"] == 4096
    assert call.kwargs["messages"] == [{"role": "user", "content": "hi"}]


def test_run_returns_500_on_anthropic_error(monkeypatch):
    mock = AsyncMock(side_effect=RuntimeError("boom"))
    monkeypatch.setattr(main.client.messages, "create", mock)

    r = client.post("/api/run", json={"instructions": "hi"})

    assert r.status_code == 500
    assert r.json() == {"status": "error", "error": "boom"}


def test_run_returns_empty_output_when_no_content(monkeypatch):
    fake = SimpleNamespace(content=[])
    mock = AsyncMock(return_value=fake)
    monkeypatch.setattr(main.client.messages, "create", mock)

    r = client.post("/api/run", json={"instructions": "hi"})

    assert r.status_code == 200
    assert r.json() == {"status": "ok", "output": ""}


def test_run_rejects_missing_instructions():
    r = client.post("/api/run", json={})
    assert r.status_code == 422


def test_run_rejects_wrong_type():
    r = client.post("/api/run", json={"instructions": 123})
    assert r.status_code == 422
