from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

app = FastAPI()


class RunRequest(BaseModel):
    instructions: str


class RunResponse(BaseModel):
    status: str
    received: str


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/run")
def run(req: RunRequest) -> RunResponse:
    return RunResponse(status="ok", received=req.instructions)


app.mount("/", StaticFiles(directory="app/static", html=True), name="static")
