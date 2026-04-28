from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from mcp.types import TextContent

from app.mcp_client import MCPClient


def _tool(name: str, description: str | None = "desc", schema: dict | None = None):
    return SimpleNamespace(
        name=name,
        description=description,
        inputSchema=schema or {"type": "object", "properties": {}},
    )


def _make_client(tools: list, session: Any | None = None) -> MCPClient:
    """Build an MCPClient pre-populated with cached tools and an injected session.

    Bypasses startup() so tests don't have to mock the stdio context managers.
    """
    c = MCPClient()
    c._tools = tools
    c._session = session
    return c


def test_tool_names_returns_listed_tool_names():
    c = _make_client([_tool("read_file"), _tool("list_dir")])
    assert c.tool_names == {"read_file", "list_dir"}


def test_tools_for_anthropic_translates_shape():
    c = _make_client(
        [
            _tool(
                "read_file",
                description="Read a file",
                schema={"type": "object", "properties": {"path": {"type": "string"}}},
            )
        ]
    )

    out = c.tools_for_anthropic()

    assert out == [
        {
            "name": "read_file",
            "description": "Read a file",
            "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}},
        }
    ]


def test_tools_for_anthropic_handles_missing_description():
    c = _make_client([_tool("x", description=None)])
    assert c.tools_for_anthropic()[0]["description"] == ""


@pytest.mark.asyncio
async def test_call_happy_path_returns_flattened_text():
    session = SimpleNamespace(
        call_tool=AsyncMock(
            return_value=SimpleNamespace(
                isError=False,
                content=[
                    TextContent(type="text", text="hello "),
                    TextContent(type="text", text="world"),
                ],
            )
        )
    )
    c = _make_client([_tool("echo")], session=session)

    out = await c.call("echo", {"x": 1})

    assert out == {"is_error": False, "content": "hello world"}
    session.call_tool.assert_awaited_once_with("echo", {"x": 1})


@pytest.mark.asyncio
async def test_call_error_result_marks_is_error_true():
    session = SimpleNamespace(
        call_tool=AsyncMock(
            return_value=SimpleNamespace(
                isError=True,
                content=[TextContent(type="text", text="permission denied")],
            )
        )
    )
    c = _make_client([_tool("read_file")], session=session)

    out = await c.call("read_file", {"path": "/nope"})

    assert out == {"is_error": True, "content": "permission denied"}


@pytest.mark.asyncio
async def test_call_session_exception_returns_is_error():
    session = SimpleNamespace(
        call_tool=AsyncMock(side_effect=ConnectionError("pipe closed"))
    )
    c = _make_client([_tool("read_file")], session=session)

    out = await c.call("read_file", {"path": "/x"})

    assert out["is_error"] is True
    assert "ConnectionError" in out["content"]
    assert "pipe closed" in out["content"]


@pytest.mark.asyncio
async def test_call_before_startup_returns_is_error():
    c = MCPClient()  # no session

    out = await c.call("anything", {})

    assert out["is_error"] is True
    assert "not started" in out["content"]
