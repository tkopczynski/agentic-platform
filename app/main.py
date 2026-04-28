import os
import uuid
from pathlib import Path

from anthropic import AsyncAnthropic
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

if not os.environ.get("ANTHROPIC_API_KEY"):
    raise RuntimeError("ANTHROPIC_API_KEY is not set")

app = FastAPI()
client = AsyncAnthropic()

RESULTS_DIR = Path("run_outputs")
RESULTS_DIR.mkdir(parents=True, exist_ok=True)
RESULTS: dict[str, Path] = {}
ALLOWED_EXTS: dict[str, str] = {".csv": "text/csv", ".txt": "text/plain"}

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
async def run(req: RunRequest) -> JSONResponse:
    try:
        messages: list[dict] = [{"role": "user", "content": req.instructions}]
        saved_id: str | None = None

        while True:
            response = await client.messages.create(
                model="claude-opus-4-7",
                max_tokens=4096,
                tools=[WEB_SEARCH_TOOL, SAVE_FILE_TOOL],
                messages=messages,
            )
            messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason != "tool_use":
                output = "".join(
                    block.text for block in response.content if block.type == "text"
                )
                return JSONResponse(
                    content={"status": "ok", "output": output, "id": saved_id}
                )

            tool_results: list[dict] = []
            for block in response.content:
                if block.type != "tool_use" or block.name != "save_file":
                    continue
                result, new_id = _execute_save_file(block.input, saved_id)
                if new_id is not None:
                    saved_id = new_id
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": result["content"],
                        **({"is_error": True} if result.get("is_error") else {}),
                    }
                )
            messages.append({"role": "user", "content": tool_results})
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={"status": "error", "error": str(exc)},
        )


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
