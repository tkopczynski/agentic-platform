# Run Result Storage

## Problem Summary

`POST /api/run` currently returns Claude's reply only inline. We want runs that produce a file (CSV or plain text) to also persist that file on disk and expose it via a new `GET /api/results/{id}` endpoint, so users can download the output. File creation is opt-in per run — driven by the user's prompt, signaled to Claude via a tool, and only happens when Claude chooses to call that tool.

## Product Spec

### Goals
- `POST /api/run` always returns Claude's text output. When the run produced a file, the response also includes an `id` for fetching the file.
- A new `GET /api/results/{id}` endpoint returns the saved file with the correct `Content-Type` (text/csv or text/plain) and triggers a download in the browser.
- Whether a file is produced is decided by Claude during the run via a `save_file` tool. The user's prompt drives this implicitly ("give me a CSV of …" → Claude calls the tool).
- The UI shows a "Download result" link whenever `/api/run` returns an `id`, hidden otherwise.
- Supported file types: `.csv` and `.txt`. Other extensions are rejected (no file saved, no id).
- At most one saved file per run.

### Non-Goals
- No auth, no per-user scoping. Any client can fetch any id.
- No listing endpoint, no enumeration of stored ids.
- No persistence of the in-memory id→file map across server restarts. After a restart, files on disk become orphaned and unreachable.
- No metadata persistence (no original filename, prompt, timestamp, model). Only the file contents are stored.
- No eviction, retention policy, size limits, or rate limiting.
- No streaming of the file. `GET /api/results/{id}` returns the full body in one shot.
- No support for binary file types (images, PDFs, etc.) — text-only.

### User Stories / Scenarios
- User submits "Give me a CSV with three rows of sample data." Claude responds with explanatory text and calls `save_file`. The UI renders the text, then shows a "Download result" link. Clicking the link downloads the CSV.
- User submits "What's the capital of France?" Claude answers without calling `save_file`. The UI shows the answer; no download link appears.
- User submits a prompt where Claude calls `save_file` with a `.json` extension. The save is rejected (Claude is told via a tool error result), Claude either retries with `.txt`/`.csv` or finishes without a saved file. If no file is saved, no id is returned.
- User refreshes the page after a successful download — the previous run's id is gone (no UI history), and that's fine.
- User restarts the server. Old files in `run_outputs/` still exist on disk but are unreachable via the API.

### Open Questions / Decisions Made
- **File detection:** tool use. Claude is given a `save_file(filename, content)` tool and chooses whether to call it. (Decision)
- **Files per run:** at most one. The first successful `save_file` call wins; subsequent calls in the same run get a tool error. (Decision)
- **Allowed extensions:** `.csv` → `text/csv`, `.txt` → `text/plain`. Any other extension is rejected via tool error. (Decision)
- **Download filename:** the saved file is named `{id}.{ext}` on disk. The download served by `GET /api/results/{id}` uses `{id}.{ext}` as the filename in `Content-Disposition: attachment`. Claude's chosen filename is not persisted. (Decision)
- **`/api/run` response shape:** always returns `{ "status": "ok", "output": "<text>", "id": "<id>" | null }`. `id` is `null` when no file was saved. (Decision)
- **`GET /api/results/{id}` response:** the raw file body with the appropriate `Content-Type` and `Content-Disposition: attachment; filename="{id}.{ext}"`. Not wrapped in JSON. (Decision)
- **Unknown id:** HTTP 404 with `{"status":"error","error":"not found"}`. (Decision)
- **Disk write failure:** the entire run returns HTTP 500, matching the existing error contract for Claude failures. (Decision)
- **Restart behavior:** in-memory id map only. Orphaned files on disk are acceptable. (Decision)

## Technical Design

### Stack
Locked by `CLAUDE.md`: **FastAPI + static HTML/JS (uv-managed), Python ≥ 3.12**. Existing `anthropic` SDK dependency from the prior `claude-run` spec is reused. No new dependencies. Standard library `uuid` and `pathlib` cover the new persistence work.

### Architecture

**`app/main.py`**

- New module-level state:
  - `RESULTS: dict[str, Path] = {}` — in-memory map of id → on-disk file path.
  - `RESULTS_DIR = Path("run_outputs")` — created at module load with `mkdir(parents=True, exist_ok=True)`.
  - `SAVE_FILE_TOOL` — Anthropic tool definition (see below).
  - `ALLOWED_EXTS = {".csv": "text/csv", ".txt": "text/plain"}`.

- `POST /api/run` becomes an **agentic tool-use loop**:
  1. Seed `messages = [{"role": "user", "content": req.instructions}]` and `saved_id: str | None = None`.
  2. Call `await client.messages.create(model="claude-opus-4-7", max_tokens=4096, tools=[SAVE_FILE_TOOL], messages=messages)`.
  3. Append the assistant turn to `messages`.
  4. If `stop_reason == "tool_use"`: for each `tool_use` block named `save_file`, execute it (see below) and accumulate `tool_result` blocks (one per tool_use, success or error). Append a single `{"role": "user", "content": [<tool_results>]}` turn to `messages`. Loop back to step 2.
  5. Otherwise (`stop_reason == "end_turn"` or anything else): collect text from all `text` blocks (concatenated), break out.
  6. Return `RunResponse(status="ok", output=<text>, id=saved_id)`.

  Wrap the entire loop in `try/except Exception` and return HTTP 500 with `{"status":"error","error": str(exc)}` on any failure (Claude API error, disk write error, malformed tool input, etc.) — matching the existing contract.

- Tool execution (`save_file`):
  - Inputs: `filename: str`, `content: str`.
  - Compute `ext = Path(filename).suffix.lower()`.
  - If `saved_id is not None`: tool error, `"A file has already been saved this run; ignoring."`. No disk write.
  - Else if `ext not in ALLOWED_EXTS`: tool error, `"Unsupported extension '{ext}'. Allowed: .csv, .txt."`. No disk write.
  - Else: generate `new_id = uuid.uuid4().hex`, write `content` to `RESULTS_DIR / f"{new_id}{ext}"` via `path.write_text(content)`, set `RESULTS[new_id] = path`, set `saved_id = new_id`. Tool result success: `"saved"`.

- `GET /api/results/{result_id}`:
  - If `result_id not in RESULTS`: `raise HTTPException(404, {"status":"error","error":"not found"})`.
  - Else: return `FileResponse(path, media_type=ALLOWED_EXTS[path.suffix], filename=path.name)`. FastAPI sets `Content-Disposition: attachment; filename="{id}.{ext}"` automatically.

**`app/static/app.js`** — extend the existing flow:
- Hide the existing download link element on every submit (clear stale state).
- On success: render `json.output` as before. If `json.id` is non-null, set the `<a id="download">` `href` to `/api/results/{json.id}` and unhide it.

**`app/static/index.html`** — add `<a id="download" hidden download>Download result</a>` near the response area.

**`app/__init__.py`** / `.gitignore` — add `run_outputs/` to `.gitignore`.

### Data Model

In-memory:
```python
RESULTS: dict[str, Path] = {}   # uuid hex → run_outputs/{id}.{ext}
```

On disk: `run_outputs/{uuid_hex}.{csv|txt}`. One file per saved run. No index file, no metadata sidecar.

### API / Interfaces

**`POST /api/run`**

Request (unchanged):
```json
{ "instructions": "string" }
```

Success 200 (shape changed: `id` field added, always present, may be null):
```json
{ "status": "ok", "output": "string", "id": "string | null" }
```

Failure 500:
```json
{ "status": "error", "error": "string" }
```

**`GET /api/results/{result_id}`**

Success 200: raw file body. Headers:
- `Content-Type: text/csv` or `text/plain`
- `Content-Disposition: attachment; filename="{id}.{ext}"`

Failure 404:
```json
{ "status": "error", "error": "not found" }
```

**Tool definition (sent to Anthropic):**
```python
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
```

### Error Handling & Edge Cases
- **Claude calls `save_file` twice:** second call returns tool error; Claude is free to continue but only the first file is kept.
- **Bad extension:** tool error, no disk write, no id. Claude can retry with a different extension or finish without a file.
- **Disk write failure:** propagates out of the tool execution into the outer handler, which returns 500. The id map is not updated, no orphan entry.
- **Claude returns no text blocks (only tool_use ending in end_turn):** `output` is `""`. Acceptable; the UI handles empty strings already.
- **Loop never terminates** (Claude keeps calling tools): the existing decision is "no cost guardrails" (per the `claude-run` spec), so we do not add a hard iteration cap. In practice, after the first successful save the tool errors out subsequent calls, which gives Claude a clear signal to stop.
- **Path traversal in filename:** Claude controls `filename`, but we ignore everything except the suffix. The on-disk name is always `{uuid}.{ext}` — no part of Claude's filename touches the filesystem path.
- **Tests must not call the real API.** Mock `app.main.client.messages.create` and feed canned responses (text-only, single tool_use, multi-turn).

## Implementation Breakdown

### Task 1: Storage scaffolding + tool definition
**Files:** `app/main.py`, `.gitignore`.
**Implements:**
- Add `import uuid`, `from pathlib import Path`.
- Add `RESULTS_DIR = Path("run_outputs")` and `RESULTS_DIR.mkdir(parents=True, exist_ok=True)` at module scope.
- Add `RESULTS: dict[str, Path] = {}`.
- Add `ALLOWED_EXTS = {".csv": "text/csv", ".txt": "text/plain"}`.
- Add the `SAVE_FILE_TOOL` definition.
- Append `run_outputs/` to `.gitignore` (create the file if absent).
- No handler changes yet.

**Verify:**
- `uv run fastapi dev app/main.py` starts cleanly.
- `run_outputs/` directory is created in the project root.
- `git status` shows `run_outputs/` is ignored.
- Existing tests still pass: `uv run pytest`.

### Task 2: Tool-use loop in /api/run + `id` in response + tests
**Files:** `app/main.py`, `tests/test_run.py`.
**Implements:**
- Update `RunResponse` to `{status: str, output: str, id: str | None = None}`.
- Rewrite the `POST /api/run` handler as the agentic loop described in Technical Design. Track `saved_id`, accumulate text from the final assistant turn, return `RunResponse`.
- Wrap in `try/except Exception` returning HTTP 500 with `{"status":"error","error": str(exc)}`.
- Tests (replace/extend the existing ones):
  1. **No tool call:** mock `client.messages.create` to return one response with `stop_reason="end_turn"` and a single text block `"hi"`. Assert response is `{"status":"ok","output":"hi","id":null}`. Assert `RESULTS` is unchanged.
  2. **Single CSV save:** mock `client.messages.create` with `side_effect` returning two responses: (a) `stop_reason="tool_use"` with a `text` block `"here is your csv"` and a `tool_use` block calling `save_file` with `{"filename":"data.csv","content":"a,b\n1,2\n"}`; (b) `stop_reason="end_turn"` with text `"done"`. Assert response is `{"status":"ok","output":"done","id": <hex>}`, the file `run_outputs/<id>.csv` exists with the expected content, and `RESULTS[<id>]` points at it.
  3. **Bad extension then give up:** mock `side_effect`: (a) tool_use with `filename="data.json"`; (b) `end_turn` text `"sorry, no file"`. Assert response has `id=null`, no files written, and the second messages payload sent to Claude includes a `tool_result` with `is_error: true`.
  4. **Disk failure:** monkeypatch `Path.write_text` to raise `OSError("disk full")`. Mock the first Claude response as a `save_file` tool_use. Assert HTTP 500 with `error` containing `"disk full"`. Assert `RESULTS` unchanged.

**Verify:**
- `uv run pytest` — all four tests pass plus health check.
- Manual: with `ANTHROPIC_API_KEY` set, run `curl -X POST localhost:8000/api/run -H 'content-type: application/json' -d '{"instructions":"give me a 3-row CSV of fruit names and colors"}'`. Response includes a non-null `id`. A file appears under `run_outputs/<id>.csv`.
- Manual: same with `'{"instructions":"what is 2+2?"}'`. Response has `"id": null`. No new file.

### Task 3: GET /api/results/{id} + UI download link
**Files:** `app/main.py`, `app/static/index.html`, `app/static/app.js`, `tests/test_results.py` (new).
**Implements:**
- `GET /api/results/{result_id}` handler returning `FileResponse(...)` with the right media type, or `HTTPException(404, {"status":"error","error":"not found"})`.
- `app/static/index.html`: add `<a id="download" hidden download>Download result</a>` adjacent to the existing response area.
- `app/static/app.js`:
  - At the start of every submit handler, set `download.hidden = true; download.removeAttribute('href')`.
  - On success, if `json.id`, set `download.href = '/api/results/' + json.id` and `download.hidden = false`.
- Tests (`tests/test_results.py`):
  1. Manually insert an entry into `app.main.RESULTS` pointing at a temp file the test wrote (use `tmp_path` and patch `RESULTS_DIR`/`RESULTS` directly). Assert `GET /api/results/<id>` returns 200, the body matches, `Content-Type` is `text/csv` (or `text/plain` for a `.txt` variant), and `Content-Disposition` contains `attachment` and `<id>.csv`.
  2. `GET /api/results/does-not-exist` returns 404 with `{"status":"error","error":"not found"}`.

**Verify:**
- `uv run pytest` — all tests pass.
- Manual end-to-end: in the browser, submit "give me a CSV of three sample products". When the response renders, a "Download result" link appears. Click it — the browser downloads `{id}.csv` containing the data. Submit "hello world" next — no link appears, and any prior link is hidden.
- Manual: visit `http://localhost:8000/api/results/bogus` in the browser → 404 JSON body.
