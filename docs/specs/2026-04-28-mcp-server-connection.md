# MCP Server Connection

## Problem Summary

The agent currently exposes two hardcoded tools (`web_search`, `save_file`). To extend the agent's capabilities without hand-writing every tool, the platform should connect to a pre-configured MCP server and surface its tools to the agent automatically. The first concrete instance is a filesystem MCP server, so the agent can answer questions about files in a designated directory.

## Product Spec

### Goals
- Connect the FastAPI backend to **one** pre-configured MCP server.
- Surface that server's tools to the agent during `/api/run`, **alongside** the existing `web_search` and `save_file` tools.
- Demo end-to-end: a user types something like "list the files in the demo directory" and the agent answers using the MCP filesystem tool.

### Non-Goals
- Multiple MCP servers — exactly one for v1.
- Per-user or per-request MCP configuration from the browser.
- UI showing which MCP tools are available.
- Authenticated MCP servers — no auth needed for v1.
- Dynamic add/remove of servers at runtime.
- Building our own MCP server.

### User Stories / Scenarios
- A user opens the page, types "list the files in the demo directory", and sees the listing returned in the response — produced by the agent calling the filesystem MCP server.

### Open Questions / Decisions Made
- **Server choice:** the canonical filesystem MCP server (`@modelcontextprotocol/server-filesystem`).
- **Cardinality:** exactly one server.
- **Auth:** none.
- **Coexistence:** MCP tools live alongside `web_search` and `save_file`.
- **Configuration source:** hardcoded in the application (no env var / config file for v1).
- **Visibility:** the user does not see the MCP server or its tools — the agent uses them transparently.

## Technical Design

### Architecture

Add an MCP client module that spawns the filesystem MCP server (`@modelcontextprotocol/server-filesystem`) as a long-lived stdio subprocess at FastAPI startup, lists its tools, and exposes them to the agent's tool-use loop alongside the existing tools.

```
app/
├── main.py          # adds lifespan, extends tools list, routes MCP tool calls
└── mcp_client.py    # NEW: stdio MCP session, tool listing, tool invocation
```

**Why local stdio (not Anthropic's hosted MCP connector):** the filesystem server is stdio-only; using the Anthropic `mcp_servers` parameter would require exposing it over HTTPS, which adds infrastructure for no gain.

**Lifecycle:** the MCP subprocess is started once via FastAPI's `lifespan` handler and reused across all `/api/run` requests; shut down on app exit.

**Host requirement:** `npx` (Node.js) must be available on the host. Documented in the README.

### Data Model

No changes. (No DB; no new on-disk format beyond the new `mcp_root/` directory.)

### Configuration

Hardcoded in `app/main.py`:

```python
MCP_FS_ROOT = Path("mcp_root")
MCP_FS_ROOT.mkdir(parents=True, exist_ok=True)

MCP_SERVER_COMMAND = "npx"
MCP_SERVER_ARGS = ["-y", "@modelcontextprotocol/server-filesystem", str(MCP_FS_ROOT.resolve())]
```

### API / Interfaces

`app/mcp_client.py`:

```python
class MCPClient:
    async def startup(self, command: str, args: list[str]) -> None: ...
    async def shutdown(self) -> None: ...
    def tools_for_anthropic(self) -> list[dict]: ...
    async def call(self, name: str, arguments: dict) -> dict: ...
    @property
    def tool_names(self) -> set[str]: ...
```

- `startup` launches the subprocess, runs MCP `initialize`, calls `list_tools`, caches the result.
- `tools_for_anthropic` translates each MCP `Tool` into `{"name", "description", "input_schema"}` (Anthropic shape).
- `call` invokes `session.call_tool(name, arguments)` and returns `{"content": <flattened text>, "is_error": bool}`. Text content blocks are concatenated; non-text content is stringified.

`app/main.py` changes:

- Module-level `mcp_client = MCPClient()` singleton.
- `lifespan` async context manager: `await mcp_client.startup(...)` / `await mcp_client.shutdown()`.
- New dependency added: `mcp>=1.0`.
- `/api/run` builds `tools = [WEB_SEARCH_TOOL, SAVE_FILE_TOOL, *mcp_client.tools_for_anthropic()]`.
- Tool dispatch loop refactored to switch by name:
  - `save_file` → existing local handler.
  - name in `mcp_client.tool_names` → `await mcp_client.call(...)`.
  - else → `is_error=True` tool_result with "unknown tool" message.

### Error Handling & Edge Cases

- **MCP server fails to start:** raise `RuntimeError` from `lifespan` (mirrors the existing `ANTHROPIC_API_KEY` fail-fast). App refuses to start.
- **Tool name collision** between MCP-provided and local tools (`save_file`, `web_search`): raise `RuntimeError` at startup; do not silently shadow.
- **MCP `call_tool` raises or returns `isError`:** return `{"is_error": True, "content": <error text>}`; the loop relays it to the model as a `tool_result` with `is_error: True`.
- **Concurrent `/api/run` requests:** share one MCP session. The `mcp` Python SDK is asyncio-based and a single session can service concurrent `call_tool` invocations. No extra locking needed.
- **App shutdown mid-request:** `lifespan` closes the session after the FastAPI server stops accepting requests, so in-flight calls complete first.

### Testing Strategy

Unit tests only. No real MCP subprocess in the test suite.

- A fake `MCPClient` (or a fake `mcp.ClientSession`) returns canned tool definitions and canned tool results.
- Tests cover: tool list is forwarded into `messages.create`; MCP tool calls are routed correctly; MCP error results become `is_error: True`; name-collision is detected at startup.
- The Anthropic client is mocked in tests, as in the existing test suite.

## Implementation Breakdown

### Task 1: Add `mcp` dependency and skeleton `MCPClient`
**Files:**
- `pyproject.toml` (add `mcp>=1.0` to `dependencies`; run `uv lock`)
- `app/mcp_client.py` (new)
- `tests/test_mcp_client.py` (new)

**Implements:** A `MCPClient` class with `startup`, `shutdown`, `tools_for_anthropic`, `tool_names`, and `call` methods. Internally uses `mcp.client.stdio.stdio_client` and `mcp.ClientSession`. Stores the listed tools after `initialize`/`list_tools`. No FastAPI integration yet.

**Verify:**
- `uv sync` succeeds.
- Unit tests import `MCPClient`, monkey-patch the `mcp` session boundary with a fake that yields canned tool defs, and assert: `tool_names` returns the expected set; `tools_for_anthropic()` returns Anthropic-shaped dicts (`name`, `description`, `input_schema`); `call(...)` returns `{"content", "is_error"}` for both happy-path and error responses.
- `uv run pytest tests/test_mcp_client.py` passes.

### Task 2: Wire `MCPClient` into FastAPI lifespan, hardcoded filesystem config
**Files:**
- `app/main.py` (add `lifespan`, `mcp_client` singleton, `MCP_FS_ROOT`, server command constants)
- `tests/test_main.py` (extend: assert app starts/shuts down with a fake MCPClient injected)
- `.gitignore` (add `mcp_root/`)
- `README.md` (note `npx` host requirement)

**Implements:** App startup launches the filesystem MCP server rooted at `mcp_root/`; shutdown terminates it. `mcp_root/` is created on import like `run_outputs/`. **Tools are not yet exposed to the agent** — this task is purely lifecycle.

**Verify:**
- `uv run pytest` passes (with the MCPClient swapped for a fake).
- Manual check: `uv run fastapi dev app/main.py` starts cleanly; logs show MCP server attached; existing `/api/run` still works unchanged with `web_search` + `save_file`.

### Task 3: Expose MCP tools to the agent and route tool calls
**Files:**
- `app/main.py` (build `tools` list from MCP client; refactor tool-use dispatch loop to switch by name)
- `tests/test_main.py` (extend)

**Implements:** `/api/run` includes MCP tool defs in `messages.create(tools=...)`. The dispatch loop routes calls: `save_file` → local handler; tool name in `mcp_client.tool_names` → `await mcp_client.call(...)`; otherwise → `is_error: True` tool_result. Startup raises if any MCP tool name collides with `save_file` or `web_search`.

**Verify:**
- Unit tests with a fake Anthropic client that emits a `tool_use` block for an MCP-provided tool (e.g. `read_file`) — assert the fake MCP client receives the call and the tool_result is appended to the next request's messages.
- Unit test for name-collision: a fake MCP client advertising a tool named `save_file` causes `lifespan` startup to raise.
- `uv run pytest` passes.

### Task 4: End-to-end manual verification
**Files:** none (manual run + sample data only).

**Implements:** Drop a couple of sample files into `mcp_root/` (e.g. `hello.txt`, `notes.md`). Start the server, open the page, type "list the files in the demo directory and tell me what's in hello.txt", confirm the agent uses MCP tools and returns sensible output.

**Verify:**
- `uv run fastapi dev app/main.py` running.
- Browser request returns content derived from `mcp_root/` files.
- Server logs show MCP tool calls happening (a brief debug log line in `MCPClient.call` is acceptable for this task — keep or remove per taste).
