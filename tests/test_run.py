import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app import main
from app.main import app

client = TestClient(app)

HEX32 = re.compile(r"^[0-9a-f]{32}$")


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


def _tool_use_block(
    tool_input: dict, name: str = "save_file", id_: str = "tu_1"
) -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", name=name, id=id_, input=tool_input)


def _response(blocks: list, stop_reason: str) -> SimpleNamespace:
    return SimpleNamespace(content=blocks, stop_reason=stop_reason)


def _read_sse(body: str) -> list[tuple[str, dict]]:
    """Parse an SSE response body into (event, data) tuples."""
    events: list[tuple[str, dict]] = []
    for frame in body.split("\n\n"):
        frame = frame.strip("\n")
        if not frame:
            continue
        event_name = ""
        data_lines: list[str] = []
        for line in frame.split("\n"):
            if line.startswith("event: "):
                event_name = line[len("event: ") :]
            elif line.startswith("data: "):
                data_lines.append(line[len("data: ") :])
        events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def _post_run(instructions: str) -> list[tuple[str, dict]]:
    r = client.post("/api/run", json={"instructions": instructions})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    return _read_sse(r.text)


def test_run_streams_text_only_with_null_id(monkeypatch):
    fake = _response([_text_block("hi")], stop_reason="end_turn")
    mock = AsyncMock(return_value=fake)
    monkeypatch.setattr(main.client.messages, "create", mock)

    events = _post_run("say hi")

    assert [name for name, _ in events] == [
        "run_started",
        "assistant_turn",
        "run_finished",
    ]
    assert HEX32.match(events[0][1]["run_id"])
    assert events[1][1] == {
        "index": 0,
        "text": "hi",
        "tool_uses": [],
        "server_tool_uses": [],
    }
    assert events[2][1] == {"output": "hi", "id": None}
    mock.assert_awaited_once()
    assert main.RESULTS == {}


def test_run_streams_csv_save_then_finishes(monkeypatch, isolate_results):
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

    events = _post_run("give me a csv")

    names = [name for name, _ in events]
    assert names == [
        "run_started",
        "assistant_turn",
        "tool_results",
        "assistant_turn",
        "run_finished",
    ]

    turn_0 = events[1][1]
    assert turn_0["index"] == 0
    assert turn_0["text"] == "here is your csv"
    assert turn_0["tool_uses"] == [
        {"id": "tu_1", "name": "save_file",
         "input": {"filename": "data.csv", "content": "a,b\n1,2\n"}}
    ]

    tool_evt = events[2][1]
    assert tool_evt["index"] == 0
    assert len(tool_evt["results"]) == 1
    assert tool_evt["results"][0]["tool_use_id"] == "tu_1"
    assert tool_evt["results"][0]["is_error"] is False
    assert tool_evt["results"][0]["content"] == "saved"

    turn_1 = events[3][1]
    assert turn_1["index"] == 1
    assert turn_1["text"] == "done"
    assert turn_1["tool_uses"] == []

    final = events[4][1]
    assert final["output"] == "done"
    saved_id = final["id"]
    assert saved_id is not None
    assert main.RESULTS[saved_id] == isolate_results / f"{saved_id}.csv"
    assert main.RESULTS[saved_id].read_text() == "a,b\n1,2\n"
    assert mock.await_count == 2


def test_run_bad_extension_results_in_error_then_finish(
    monkeypatch, isolate_results
):
    first = _response(
        [_tool_use_block({"filename": "data.json", "content": "{}"})],
        stop_reason="tool_use",
    )
    second = _response([_text_block("sorry, no file")], stop_reason="end_turn")
    mock = AsyncMock(side_effect=[first, second])
    monkeypatch.setattr(main.client.messages, "create", mock)

    events = _post_run("save json please")

    names = [name for name, _ in events]
    assert names == [
        "run_started",
        "assistant_turn",
        "tool_results",
        "assistant_turn",
        "run_finished",
    ]
    tool_evt = events[2][1]
    assert tool_evt["results"][0]["is_error"] is True
    assert "Unsupported extension" in tool_evt["results"][0]["content"]
    assert events[4][1] == {"output": "sorry, no file", "id": None}
    assert main.RESULTS == {}
    assert list(isolate_results.iterdir()) == []

    # The follow-up messages payload sent to Claude must include the tool_result
    # with is_error=True so Claude knows the previous call failed.
    final_messages = mock.await_args_list[1].kwargs["messages"]
    follow_up = final_messages[2]
    assert follow_up["role"] == "user"
    tool_result = follow_up["content"][0]
    assert tool_result["type"] == "tool_result"
    assert tool_result["is_error"] is True
    assert "Unsupported extension" in tool_result["content"]


def test_run_emits_run_error_on_anthropic_failure(monkeypatch, isolate_results):
    first = _response(
        [_tool_use_block({"filename": "data.csv", "content": "a\n1\n"})],
        stop_reason="tool_use",
    )
    mock = AsyncMock(side_effect=[first, RuntimeError("boom")])
    monkeypatch.setattr(main.client.messages, "create", mock)

    events = _post_run("give me a csv")

    names = [name for name, _ in events]
    assert names == [
        "run_started",
        "assistant_turn",
        "tool_results",
        "run_error",
    ]
    assert "boom" in events[3][1]["error"]
    # The first turn's save did succeed and lives on disk; matches the documented
    # "no eviction on mid-run failure" stance.
    assert len(main.RESULTS) == 1


def test_run_empty_assistant_turn(monkeypatch):
    fake = _response([], stop_reason="end_turn")
    mock = AsyncMock(return_value=fake)
    monkeypatch.setattr(main.client.messages, "create", mock)

    events = _post_run("nothing")

    names = [name for name, _ in events]
    assert names == ["run_started", "assistant_turn", "run_finished"]
    assert events[1][1] == {
        "index": 0,
        "text": "",
        "tool_uses": [],
        "server_tool_uses": [],
    }
    assert events[2][1] == {"output": "", "id": None}


def test_run_disk_failure_becomes_run_error(monkeypatch, isolate_results):
    first = _response(
        [_tool_use_block({"filename": "data.csv", "content": "a,b\n"})],
        stop_reason="tool_use",
    )
    mock = AsyncMock(return_value=first)
    monkeypatch.setattr(main.client.messages, "create", mock)

    def boom(self, *args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_text", boom)

    events = _post_run("give me a csv")

    names = [name for name, _ in events]
    assert names == ["run_started", "assistant_turn", "run_error"]
    assert "disk full" in events[2][1]["error"]
    assert main.RESULTS == {}


def test_run_rejects_missing_instructions():
    r = client.post("/api/run", json={})
    assert r.status_code == 422


def test_run_rejects_wrong_type():
    r = client.post("/api/run", json={"instructions": 123})
    assert r.status_code == 422


def test_run_routes_mcp_tool_call_through_mcp_client(monkeypatch):
    first = _response(
        [_tool_use_block({"path": "/x"}, name="read_file", id_="tu_mcp")],
        stop_reason="tool_use",
    )
    second = _response([_text_block("file content was: hi")], stop_reason="end_turn")
    create_mock = AsyncMock(side_effect=[first, second])
    monkeypatch.setattr(main.client.messages, "create", create_mock)

    mcp_call = AsyncMock(return_value={"is_error": False, "content": "hi"})
    monkeypatch.setattr(main.mcp_client, "_tools", [
        SimpleNamespace(name="read_file", description="Read a file",
                        inputSchema={"type": "object"}),
    ])
    monkeypatch.setattr(main.mcp_client, "call", mcp_call)

    events = _post_run("read /x")

    mcp_call.assert_awaited_once_with("read_file", {"path": "/x"})

    tool_evt = next(d for n, d in events if n == "tool_results")
    assert tool_evt["results"][0]["tool_use_id"] == "tu_mcp"
    assert tool_evt["results"][0]["is_error"] is False
    assert tool_evt["results"][0]["content"] == "hi"

    # The next request to Claude must include the MCP tool def in `tools`.
    second_call_tools = create_mock.await_args_list[1].kwargs["tools"]
    tool_names = [t.get("name") for t in second_call_tools]
    assert "read_file" in tool_names
    assert "save_file" in tool_names
    # web_search is a server-side tool and is identified differently — just make
    # sure it's still in the list as before.
    assert any(t.get("type") == "web_search_20250305" for t in second_call_tools)


def test_run_forwards_mcp_tool_defs_to_anthropic(monkeypatch):
    fake = _response([_text_block("ok")], stop_reason="end_turn")
    create_mock = AsyncMock(return_value=fake)
    monkeypatch.setattr(main.client.messages, "create", create_mock)

    monkeypatch.setattr(main.mcp_client, "_tools", [
        SimpleNamespace(
            name="list_dir",
            description="List a directory",
            inputSchema={"type": "object", "properties": {"path": {"type": "string"}}},
        ),
    ])

    _post_run("anything")

    tools_arg = create_mock.await_args_list[0].kwargs["tools"]
    list_dir = next(t for t in tools_arg if t.get("name") == "list_dir")
    assert list_dir == {
        "name": "list_dir",
        "description": "List a directory",
        "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}},
    }


def test_run_unknown_tool_still_returns_error(monkeypatch):
    first = _response(
        [_tool_use_block({}, name="bogus_tool", id_="tu_x")],
        stop_reason="tool_use",
    )
    second = _response([_text_block("sorry")], stop_reason="end_turn")
    mock = AsyncMock(side_effect=[first, second])
    monkeypatch.setattr(main.client.messages, "create", mock)
    # Ensure bogus_tool is NOT in MCP tool names
    monkeypatch.setattr(main.mcp_client, "_tools", [])

    events = _post_run("call something")

    tool_evt = next(d for n, d in events if n == "tool_results")
    assert tool_evt["results"][0]["is_error"] is True
    assert "bogus_tool" in tool_evt["results"][0]["content"]
