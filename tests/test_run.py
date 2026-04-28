from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app import main
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def isolate_results(monkeypatch, tmp_path):
    """Each test gets its own RESULTS dir + map, so file artifacts don't leak."""
    results_dir = tmp_path / "run_outputs"
    results_dir.mkdir()
    monkeypatch.setattr(main, "RESULTS_DIR", results_dir)
    monkeypatch.setattr(main, "RESULTS", {})
    yield results_dir


def _text_block(text: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=text)


def _tool_use_block(tool_input: dict, name: str = "save_file", id_: str = "tu_1") -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", name=name, id=id_, input=tool_input)


def _response(blocks: list, stop_reason: str) -> SimpleNamespace:
    return SimpleNamespace(content=blocks, stop_reason=stop_reason)


def test_run_returns_text_only_with_null_id(monkeypatch):
    fake = _response([_text_block("hi")], stop_reason="end_turn")
    mock = AsyncMock(return_value=fake)
    monkeypatch.setattr(main.client.messages, "create", mock)

    r = client.post("/api/run", json={"instructions": "say hi"})

    assert r.status_code == 200
    assert r.json() == {"status": "ok", "output": "hi", "id": None}
    mock.assert_awaited_once()
    assert main.RESULTS == {}


def test_run_saves_csv_and_returns_id(monkeypatch, isolate_results):
    first = _response(
        [
            _text_block("here is your csv"),
            _tool_use_block({"filename": "data.csv", "content": "a,b\n1,2\n"}),
        ],
        stop_reason="tool_use",
    )
    second = _response([_text_block("done")], stop_reason="end_turn")
    mock = AsyncMock(side_effect=[first, second])
    monkeypatch.setattr(main.client.messages, "create", mock)

    r = client.post("/api/run", json={"instructions": "give me a csv"})

    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["output"] == "done"
    assert body["id"] is not None

    saved_path = main.RESULTS[body["id"]]
    assert saved_path == isolate_results / f"{body['id']}.csv"
    assert saved_path.read_text() == "a,b\n1,2\n"
    assert mock.await_count == 2


def test_run_rejects_bad_extension_no_id(monkeypatch, isolate_results):
    first = _response(
        [_tool_use_block({"filename": "data.json", "content": "{}"})],
        stop_reason="tool_use",
    )
    second = _response([_text_block("sorry, no file")], stop_reason="end_turn")
    mock = AsyncMock(side_effect=[first, second])
    monkeypatch.setattr(main.client.messages, "create", mock)

    r = client.post("/api/run", json={"instructions": "save json please"})

    assert r.status_code == 200
    assert r.json() == {"status": "ok", "output": "sorry, no file", "id": None}
    assert main.RESULTS == {}
    assert list(isolate_results.iterdir()) == []

    # Inspect the final messages list — index 2 is the tool_result user turn
    # (0=initial user, 1=assistant tool_use, 2=user tool_result, 3=assistant text).
    final_messages = mock.await_args_list[1].kwargs["messages"]
    follow_up = final_messages[2]
    assert follow_up["role"] == "user"
    tool_result = follow_up["content"][0]
    assert tool_result["type"] == "tool_result"
    assert tool_result["is_error"] is True
    assert "Unsupported extension" in tool_result["content"]


def test_run_returns_500_on_disk_failure(monkeypatch, isolate_results):
    first = _response(
        [_tool_use_block({"filename": "data.csv", "content": "a,b\n"})],
        stop_reason="tool_use",
    )
    mock = AsyncMock(return_value=first)
    monkeypatch.setattr(main.client.messages, "create", mock)

    def boom(self, *args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_text", boom)

    r = client.post("/api/run", json={"instructions": "give me a csv"})

    assert r.status_code == 500
    assert r.json() == {"status": "error", "error": "disk full"}
    assert main.RESULTS == {}


def test_run_rejects_missing_instructions():
    r = client.post("/api/run", json={})
    assert r.status_code == 422


def test_run_rejects_wrong_type():
    r = client.post("/api/run", json={"instructions": 123})
    assert r.status_code == 422
