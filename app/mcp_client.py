from contextlib import AsyncExitStack
from typing import Any

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.types import TextContent, Tool


class MCPClient:
    def __init__(self) -> None:
        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None
        self._tools: list[Tool] = []

    async def startup(self, command: str, args: list[str]) -> None:
        if self._stack is not None:
            raise RuntimeError("MCPClient already started")
        stack = AsyncExitStack()
        try:
            read, write = await stack.enter_async_context(
                stdio_client(StdioServerParameters(command=command, args=args))
            )
            session = await stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            listed = await session.list_tools()
        except BaseException:
            await stack.aclose()
            raise
        self._stack = stack
        self._session = session
        self._tools = list(listed.tools)

    async def shutdown(self) -> None:
        stack, self._stack = self._stack, None
        self._session = None
        self._tools = []
        if stack is not None:
            await stack.aclose()

    @property
    def tool_names(self) -> set[str]:
        return {tool.name for tool in self._tools}

    def tools_for_anthropic(self) -> list[dict[str, Any]]:
        return [
            {
                "name": tool.name,
                "description": tool.description or "",
                "input_schema": tool.inputSchema,
            }
            for tool in self._tools
        ]

    async def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if self._session is None:
            return {"is_error": True, "content": "MCP client not started"}
        try:
            result = await self._session.call_tool(name, arguments)
        except Exception as exc:
            return {"is_error": True, "content": f"{type(exc).__name__}: {exc}"}
        return {
            "is_error": bool(result.isError),
            "content": _flatten_content(result.content),
        }


def _flatten_content(blocks: list[Any]) -> str:
    parts: list[str] = []
    for block in blocks:
        if isinstance(block, TextContent):
            parts.append(block.text)
        else:
            parts.append(str(block))
    return "".join(parts)
