# Instructions Roundtrip

## Problem Summary

The agentic platform needs a working end-to-end scaffold before any agent logic is built. A user must be able to open a static page in the browser, submit a set of instructions, and see a response from the FastAPI backend. The backend response is a placeholder — the goal is to prove the request/response loop, not to do real work.

## Product Spec

### Goals
- A single static HTML page with a form to enter instructions and a button to submit.
- A FastAPI backend exposing one endpoint that accepts the instructions and returns a placeholder JSON response.
- Response is rendered on the same page below the form.
- One process serves both the API and the static page (single origin, simplest local dev).

### Non-Goals
- No real agent logic, no LLM calls, no tool execution.
- No authentication, no users, no persistence.
- No styling beyond the bare minimum to make the form usable.
- No build step for the frontend (plain HTML + vanilla JS).
- No deployment; local dev only.

### User Stories / Scenarios
- User runs the server locally, opens `http://localhost:8000/`, types instructions into a textarea, clicks Submit, and sees the JSON response rendered below the form.
- User submits an empty textarea — frontend disables submit or backend returns a clear error; either is acceptable, prefer frontend disable.

### Open Questions / Decisions Made
- **Instructions format:** free-form multi-line text in a single textarea. (Decision)
- **Response shape:** `{ "status": "ok", "received": "<echoed instructions>" }`. The echo is visible proof the roundtrip worked; `status` is included so the frontend has a stable success/error field once real work is added. (Decision)
- **Static hosting:** FastAPI serves `index.html` and any JS via `StaticFiles` or a direct route. (Decision)
- **Error handling:** any non-2xx response is shown verbatim in the response area. (Decision)

## Technical Design

### Stack
Python 3.11+ with FastAPI and uvicorn. Frontend is a single static `index.html` with inline or external vanilla JS. No CLAUDE.md exists yet (empty project) — this spec locks the stack.

Dependencies (added):
- `fastapi`
- `uvicorn[standard]`

Dev dependencies:
- `pytest` and `httpx` for the endpoint test.

### Architecture
- `app/main.py` — FastAPI app:
  - `POST /api/run` — accepts JSON `{ "instructions": str }`, returns the placeholder response.
  - Static files mounted at `/` so visiting `http://localhost:8000/` serves `app/static/index.html`.
- `app/static/index.html` — single page with `<textarea>`, submit button, and a `<pre>` for the response.
- `app/static/app.js` — handles form submit, calls `fetch('/api/run', ...)`, renders JSON response.

### Data Model
None. Nothing is persisted.

### API / Interfaces

`POST /api/run`

Request:
```json
{ "instructions": "string" }
```

Response 200:
```json
{ "status": "ok", "received": "<same string>" }
```

Response 422 (FastAPI default) if `instructions` is missing or wrong type.

### Error Handling & Edge Cases
- Empty string instructions: accepted by backend (returns echo of empty string). Frontend disables submit when textarea is empty to keep UX clean.
- Network failure on the frontend: catch in `fetch` handler, render the error message in the response area.
- Backend returns non-2xx: frontend renders status + body text.

## Implementation Breakdown

### Task 1: Python project scaffold + FastAPI hello
**Files:** `pyproject.toml`, `app/__init__.py`, `app/main.py`, `.gitignore`, `README.md` (run instructions only).
**Implements:** `pyproject.toml` declaring `fastapi` and `uvicorn[standard]` deps. `app/main.py` defines `app = FastAPI()` with `GET /healthz` returning `{"status":"ok"}`.
**Verify:** `uv run uvicorn app.main:app --reload` (or `python -m uvicorn`) starts the server; `curl http://localhost:8000/healthz` returns `{"status":"ok"}`.

### Task 2: POST /api/run echo endpoint
**Files:** `app/main.py`, `tests/test_run.py`.
**Implements:** Pydantic `RunRequest` model with `instructions: str`. Handler returns `{"status": "ok", "received": req.instructions}`. Test posts a body and asserts both fields.
**Verify:** `pytest` passes. `curl -X POST http://localhost:8000/api/run -H 'content-type: application/json' -d '{"instructions":"hello"}'` returns `{"status":"ok","received":"hello"}`.

### Task 3: Serve static index.html
**Files:** `app/main.py`, `app/static/index.html`.
**Implements:** Mount `StaticFiles(directory="app/static", html=True)` at `/`. Minimal HTML: `<textarea id="instructions">`, `<button id="submit">Run</button>`, `<pre id="response">`. No styling beyond default.
**Verify:** Open `http://localhost:8000/` in a browser — the form is visible. `/healthz` and `/api/run` still work.

### Task 4: Wire up JS to call the endpoint
**Files:** `app/static/app.js`, `app/static/index.html` (script tag).
**Implements:** On click, read textarea, `fetch('/api/run', {method:'POST', headers:{'content-type':'application/json'}, body: JSON.stringify({instructions})})`, render `JSON.stringify(json, null, 2)` into `#response`. Disable submit when textarea is empty. Catch errors and render them as text.
**Verify:** In the browser, type instructions, click Run, see the echoed JSON. Submit stays disabled with empty input. Stop the server, click Run, see a network error rendered.
