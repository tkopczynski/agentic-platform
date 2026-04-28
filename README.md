# duvo-agentic-platform

A web-based platform for running agentic automations, starting from a minimal FastAPI + static HTML/JS scaffold.

## Run

`uv run fastapi dev app/main.py` — dev server at http://127.0.0.1:8000

The app spawns a filesystem MCP server (`@modelcontextprotocol/server-filesystem`) at startup via `npx`, so **`npx` (Node.js) must be on the host PATH**. The server is rooted at `mcp_root/` (gitignored, created on startup).

## Test

`uv run pytest`
