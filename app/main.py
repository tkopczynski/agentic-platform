import os

from anthropic import AsyncAnthropic
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

if not os.environ.get("ANTHROPIC_API_KEY"):
    raise RuntimeError("ANTHROPIC_API_KEY is not set")

app = FastAPI()
client = AsyncAnthropic()


class RunRequest(BaseModel):
    instructions: str


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/run")
async def run(req: RunRequest) -> JSONResponse:
    try:
        response = await client.messages.create(
            model="claude-opus-4-7",
            max_tokens=4096,
            messages=[{"role": "user", "content": req.instructions}],
        )
        output = response.content[0].text if response.content else ""
        return JSONResponse(content={"status": "ok", "output": output})
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={"status": "error", "error": str(exc)},
        )


app.mount("/", StaticFiles(directory="app/static", html=True), name="static")
