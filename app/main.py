import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from anthropic import AsyncAnthropic
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.mcp_client import MCPClient

if not os.environ.get("ANTHROPIC_API_KEY"):
    raise RuntimeError("ANTHROPIC_API_KEY is not set")

RESULTS_DIR = Path("run_outputs")
RESULTS_DIR.mkdir(parents=True, exist_ok=True)
RESULTS: dict[str, Path] = {}
ALLOWED_EXTS: dict[str, str] = {".csv": "text/csv", ".txt": "text/plain"}

MCP_FS_ROOT = Path("mcp_root")
MCP_FS_ROOT.mkdir(parents=True, exist_ok=True)
MCP_SERVER_COMMAND = "npx"
MCP_SERVER_ARGS = [
    "-y",
    "@modelcontextprotocol/server-filesystem",
    str(MCP_FS_ROOT.resolve()),
]

mcp_client = MCPClient()


LOCAL_TOOL_NAMES: set[str] = {"web_search", "save_file"}


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    await mcp_client.startup(MCP_SERVER_COMMAND, MCP_SERVER_ARGS)
    collisions = mcp_client.tool_names & LOCAL_TOOL_NAMES
    if collisions:
        await mcp_client.shutdown()
        raise RuntimeError(
            f"MCP tool name collision with local tools: {sorted(collisions)}"
        )
    try:
        yield
    finally:
        await mcp_client.shutdown()


app = FastAPI(lifespan=lifespan)
client = AsyncAnthropic()

WEB_SEARCH_TOOL = {
    "type": "web_search_20250305",
    "name": "web_search",
    "max_uses": 5,
}

SAVE_FILE_TOOL = {
    "name": "save_file",
    "description": (
        "Save the run output to a file the user can download afterwards. "
        "Call at most once per run. Only .csv (tabular) and .txt (plain text) "
        "extensions are supported."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "filename": {
                "type": "string",
                "description": "File name with extension. Only .csv and .txt are accepted.",
            },
            "content": {
                "type": "string",
                "description": "Full file contents as text.",
            },
        },
        "required": ["filename", "content"],
    },
}


class RunRequest(BaseModel):
    instructions: str


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/run")
async def run(req: RunRequest) -> StreamingResponse:
    return StreamingResponse(
        _run_stream(req.instructions),
        media_type="text/event-stream",
    )


async def _run_stream(instructions: str) -> AsyncIterator[bytes]:
    run_id = uuid.uuid4().hex
    yield _sse("run_started", {"run_id": run_id})

    messages: list[dict] = [{"role": "user", "content": instructions}]
    saved_id: str | None = None
    turn_index = 0

    try:
        while True:
            response = await client.messages.create(
                model="claude-opus-4-7",
                max_tokens=4096,
                tools=[WEB_SEARCH_TOOL, SAVE_FILE_TOOL, *mcp_client.tools_for_anthropic()],
                messages=messages,
            )
            yield _sse(
                "assistant_turn", _serialize_assistant_turn(response, turn_index)
            )
            messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason != "tool_use":
                output = _collect_text(response.content)
                yield _sse("run_finished", {"output": output, "id": saved_id})
                return

            results, saved_id = await _execute_tool_calls(response.content, saved_id)
            yield _sse("tool_results", {"index": turn_index, "results": results})
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": r["tool_use_id"],
                            "content": r["content"],
                            **({"is_error": True} if r["is_error"] else {}),
                        }
                        for r in results
                    ],
                }
            )
            turn_index += 1
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        yield _sse("run_error", {"error": str(exc)})


def _sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


def _serialize_assistant_turn(response, index: int) -> dict:
    text_parts: list[str] = []
    tool_uses: list[dict] = []
    server_tool_uses: list[dict] = []
    for block in response.content:
        btype = getattr(block, "type", None)
        if btype == "text":
            text_parts.append(block.text)
        elif btype == "tool_use":
            tool_uses.append(
                {"id": block.id, "name": block.name, "input": block.input}
            )
        elif btype == "server_tool_use":
            server_tool_uses.append(
                {"id": block.id, "name": block.name, "input": block.input}
            )
    return {
        "index": index,
        "text": "".join(text_parts),
        "tool_uses": tool_uses,
        "server_tool_uses": server_tool_uses,
    }


def _collect_text(blocks) -> str:
    return "".join(b.text for b in blocks if getattr(b, "type", None) == "text")


async def _execute_tool_calls(
    blocks, saved_id: str | None
) -> tuple[list[dict], str | None]:
    results: list[dict] = []
    for block in blocks:
        if getattr(block, "type", None) != "tool_use":
            continue
        if block.name == "save_file":
            outcome, new_id = _execute_save_file(block.input, saved_id)
            if new_id is not None:
                saved_id = new_id
            results.append(
                {
                    "tool_use_id": block.id,
                    "is_error": bool(outcome.get("is_error")),
                    "content": outcome["content"],
                }
            )
        elif block.name in mcp_client.tool_names:
            outcome = await mcp_client.call(block.name, block.input or {})
            results.append(
                {
                    "tool_use_id": block.id,
                    "is_error": bool(outcome.get("is_error")),
                    "content": outcome["content"],
                }
            )
        else:
            results.append(
                {
                    "tool_use_id": block.id,
                    "is_error": True,
                    "content": f"Unknown tool '{block.name}'.",
                }
            )
    return results, saved_id


def _execute_save_file(
    tool_input: dict, saved_id: str | None
) -> tuple[dict, str | None]:
    if saved_id is not None:
        return (
            {"content": "A file has already been saved this run; ignoring.", "is_error": True},
            None,
        )
    filename = tool_input.get("filename", "")
    content = tool_input.get("content", "")
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTS:
        return (
            {
                "content": f"Unsupported extension '{ext}'. Allowed: .csv, .txt.",
                "is_error": True,
            },
            None,
        )
    new_id = uuid.uuid4().hex
    path = RESULTS_DIR / f"{new_id}{ext}"
    path.write_text(content)
    RESULTS[new_id] = path
    return ({"content": "saved"}, new_id)


@app.get("/api/results/{result_id}")
def get_result(result_id: str) -> Response:
    path = RESULTS.get(result_id)
    if path is None:
        return JSONResponse(
            status_code=404,
            content={"status": "error", "error": "not found"},
        )
    return FileResponse(
        path,
        media_type=ALLOWED_EXTS[path.suffix],
        filename=path.name,
    )


app.mount("/", StaticFiles(directory="app/static", html=True), name="static")
