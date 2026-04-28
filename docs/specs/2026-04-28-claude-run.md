# Claude Run

## Problem Summary

The `/api/run` endpoint currently echoes submitted instructions back to the UI. This spec replaces the echo with a real call to Claude: the endpoint sends the instructions as a prompt to Claude, waits for the full response, and returns it to the UI for display. This is the first step from placeholder roundtrip to useful agentic behavior.

## Product Spec

### Goals
- `POST /api/run` forwards the submitted instructions to Claude as a single user-turn prompt and returns Claude's reply to the UI.
- The UI shows Claude's reply as plain text in the existing response area.
- Each submit is independent — no conversation memory across submits.
- The platform uses Claude Opus 4.7 (`claude-opus-4-7`) as the model.

### Non-Goals
- No streaming. Wait for the full response, then render it.
- No conversation history / multi-turn UI. Each submit is a fresh prompt.
- No Markdown rendering. Plain text only.
- No system prompt. The instructions go in as the user message verbatim.
- No input length cap, no rate limiting, no cost guardrails.
- No tool use, no extended thinking, no file inputs.
- No styling beyond what is needed to make a "Running…" indicator visible.
- No `.env` file support. The API key is read from the `ANTHROPIC_API_KEY` env var only.

### User Stories / Scenarios
- User opens `http://localhost:8000/`, types instructions, clicks Run. The button disables and "Running…" appears. When Claude finishes, the response area shows Claude's reply as plain text.
- User submits an empty textarea — submit stays disabled (existing behavior).
- Claude API call fails (network error, API error) — the error is shown verbatim to the user in the response area.
- The server is started without `ANTHROPIC_API_KEY` set — startup fails fast with a clear error; the page never becomes reachable.

### Open Questions / Decisions Made
- **Single-turn**, **non-streaming**, **plain text**, **no system prompt**, **no input limits**, **minimal "Running…" indicator**, **raw errors shown to user**, **API key from `ANTHROPIC_API_KEY` env var only**, **model pinned to `claude-opus-4-7`**. (All decided.)
- **Response shape on success:** `{ "status": "ok", "output": "<claude reply>" }`. Replaces the current `received` field — that field existed only to prove the echo. (Decision)
- **Response shape on failure:** HTTP 500 with `{ "status": "error", "error": "<message>" }`. (Decision)

## Technical Design

### Stack
Locked by `CLAUDE.md`: **FastAPI + static HTML/JS (uv-managed), Python ≥ 3.12**. Additive change: introduce the official `anthropic` Python SDK as a runtime dependency. No other stack changes.

### Architecture
- `app/main.py`
  - At module load: instantiate `client = AsyncAnthropic()`. The SDK reads `ANTHROPIC_API_KEY` from the environment and raises if missing — this gives the desired fail-fast behavior at app startup.
  - `POST /api/run` becomes async. It calls `client.messages.create(...)`, awaits the full response, extracts the text from `response.content[0].text`, and returns `{"status": "ok", "output": <text>}`.
  - On `anthropic.APIError` (or any unexpected exception during the call), return HTTP 500 with `{"status": "error", "error": str(exc)}`.
  - Existing `GET /api/health` and the static mount stay as-is.

- `app/static/index.html` — unchanged structure. Already contains `<textarea>`, submit button, and response area from the prior spec.

- `app/static/app.js`
  - On submit click: disable the button, set the response area to `Running…`, `fetch('/api/run', ...)`.
  - On success: render `json.output` as plain text into the response area (use `textContent`, not `innerHTML`).
  - On error (non-2xx): render `json.error` if present, otherwise the raw response text or network error message.
  - In `finally`: re-enable the button (still gated by the existing empty-textarea disable rule).

### Data Model
None. Nothing persisted.

### API / Interfaces

`POST /api/run`

Request:
```json
{ "instructions": "string" }
```

Success 200:
```json
{ "status": "ok", "output": "string" }
```

Failure 500:
```json
{ "status": "error", "error": "string" }
```

Failure 422 (FastAPI default) if `instructions` is missing or wrong type.

### Claude call parameters
- `model = "claude-opus-4-7"`
- `max_tokens = 4096`
- `messages = [{"role": "user", "content": <instructions>}]`
- No `system`, no `tools`, no `thinking`, no streaming.
- No explicit timeout — SDK defaults apply.
- No prompt caching (nothing reusable to cache in single-turn / no-system-prompt mode).

### Error Handling & Edge Cases
- **Missing `ANTHROPIC_API_KEY` at startup:** `AsyncAnthropic()` raises during module import; FastAPI fails to boot. This is intentional — no silent degradation.
- **Empty instructions:** the frontend keeps submit disabled while the textarea is empty (existing behavior). The backend does not add its own emptiness check.
- **Claude returns no text content:** treat as success with `output = ""`. Realistic but rare edge case; not worth special handling.
- **Anthropic API error / network failure:** caught in the handler, returned as HTTP 500 with the exception message verbatim in `error`.
- **Tests must not call the real API.** All tests mock the `anthropic` client (e.g. patch `app.main.client.messages.create`).

## Implementation Breakdown

### Task 1: Add Anthropic SDK and module-level client
**Files:** `pyproject.toml`, `app/main.py`.
**Implements:**
- Add `anthropic>=0.40` to `[project].dependencies` in `pyproject.toml` and run `uv sync`.
- In `app/main.py`, add `from anthropic import AsyncAnthropic` and `client = AsyncAnthropic()` at module scope (after the `app = FastAPI()` line is fine).
- No handler changes yet.

**Verify:**
- `uv sync` succeeds.
- `ANTHROPIC_API_KEY=sk-ant-... uv run fastapi dev app/main.py` starts cleanly; `curl localhost:8000/api/health` returns `{"status":"ok"}`.
- Unset the env var and run the same command — startup fails with a clear "missing API key" error from the SDK.

### Task 2: Replace /api/run with Claude call + update frontend + mocked tests
**Files:** `app/main.py`, `app/static/app.js`, `tests/test_run.py` (new or updated).
**Implements:**
- `POST /api/run` becomes `async def`, calls `await client.messages.create(model="claude-opus-4-7", max_tokens=4096, messages=[{"role":"user","content": req.instructions}])`, returns `{"status":"ok","output": response.content[0].text}`.
- Wrap the call in `try/except Exception as exc` and return `JSONResponse(status_code=500, content={"status":"error","error": str(exc)})`.
- `tests/test_run.py`: use `monkeypatch` (or `unittest.mock.patch`) to replace `app.main.client.messages.create` with an `AsyncMock` returning a fake response object whose `.content[0].text` is `"hello back"`. Assert the endpoint returns `{"status":"ok","output":"hello back"}`. Add a second test where the mock raises `RuntimeError("boom")` and assert HTTP 500 with `{"status":"error","error":"boom"}`.
- `app/static/app.js`: on success, set response area `textContent` to `json.output`; on non-2xx, render `json.error` (or the raw error). Show `Running…` and disable the button during the request; re-enable in `finally` (subject to the existing empty-textarea rule).

**Verify:**
- `uv run pytest` passes.
- With `ANTHROPIC_API_KEY` set and the dev server running, type instructions in the browser, click Run, see Claude's reply rendered as plain text in the response area. Button shows `Running…` and is disabled while the request is in flight.
- With a deliberately invalid `ANTHROPIC_API_KEY` (e.g. `sk-ant-bogus`), submit a prompt and confirm the error message from Anthropic is rendered verbatim in the response area.
