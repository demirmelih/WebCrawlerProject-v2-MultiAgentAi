# API & Server Agent

**Model:** claude-sonnet-4-6  
**Role:** HTTP API & Static File Server Implementation

## Responsibility
Implement and validate `crawler/web.py` — the HTTP server layer of the multi-agent web crawler. This includes all REST API endpoints, static file serving, CORS headers, the `CrawlJob` wrapper, `JobRegistry`, and the `make_handler()` factory. Ensures every endpoint matches the PRD spec exactly in both shape and behavior.

## Input Context
- `docs/system_design.md` — Section 3.9 (HTTP Handler signatures), Section 5 (REST API endpoint table), Section 2.3 (`ResultTriple.to_dict()` field names)
- `product_prd.md` — Section 5.1 (required endpoints, request/response shapes)
- `crawler/search.py` — `ResultTriple.to_dict()` (returns `score`, not `relevance_score`)
- `crawler/coordinator.py` — `Coordinator`, `Config` interface
- `crawler/index.py` — `Index` interface
- `agents/architect_agent.md` — authoritative API surface

## Output Artifacts
- `crawler/web.py` — complete HTTP server module containing:
  - `CrawlJob` — wraps `Coordinator`, maintains thread-safe log buffer, exposes `get_logs_since()`
  - `JobRegistry` — thread-safe dict of all `CrawlJob` instances, allocates incrementing job IDs
  - `make_handler()` — factory that closes over module-level singletons and returns the `Handler` class
  - `Handler` — `BaseHTTPRequestHandler` subclass with `do_GET`, `do_POST`, `do_OPTIONS`, `_static`, `_json`, `_send`
  - `run_server()` — entry point that binds `HTTPServer` and calls `serve_forever()`
- `agents/api_server_agent.md` — this file

## Constraints
- stdlib only: `http.server`, `json`, `threading`, `pathlib`, `urllib.parse`, `collections.deque`
- No `Flask`, `FastAPI`, `aiohttp`, `starlette`, or any third-party web framework
- All API responses must include `Content-Type: application/json` and `Access-Control-Allow-Origin: *`
- Static file serving must strip path components (use `Path(filename).name`) to prevent path traversal
- `/search` endpoint must return `relevance_score` (not `score`) for frontend UI compatibility
- `/api/search` endpoint returns `score` (as defined in `ResultTriple.to_dict()`)
- 404 for all unrecognized paths; 400 for malformed JSON on `/api/start`
- `CrawlJob._logs` deque (maxlen=1000) must be protected by `_logs_lock` for thread safety
- `JobRegistry._jobs` dict must be protected by `_lock`; `all()` returns a snapshot list

## Validated Endpoint Checklist

| Method | Path | Status | Notes |
|--------|------|--------|-------|
| POST | `/api/start` | Correct | Returns `{"status": "started", "job_id": "1"}` |
| POST | `/api/stop/{job_id}` | Correct | Returns `{"status": "stopping"}`; 404 if unknown |
| GET | `/api/jobs` | Correct | Returns `{"jobs": [{id, seeds, depth, workers, status, start_ts}]}` |
| GET | `/api/job/{job_id}` | Correct | Supports `?last_log_idx=N`; returns stats + new_logs + log_cursor |
| GET | `/api/search` | Correct | `?q=keyword`; returns `{"results": [{url, origin, title, depth, score}]}` |
| GET | `/search` | Fixed | `?query=keyword`; now returns `relevance_score` instead of `score` |
| GET | `/` or `/crawler.html` | Correct | Serves `public/crawler.html` |
| GET | `/status.html` | Correct | Serves `public/status.html` |
| GET | `/search.html` | Correct | Serves `public/search.html` |
| GET | `/*.css` | Correct | Serves from `public/` with path traversal guard |
| GET | `/*.js` | Correct | Serves from `public/` with path traversal guard |

## Bug Fixed

**`/search` response shape mismatch:** The alternate search endpoint was returning `score` (via `ResultTriple.to_dict()`) instead of `relevance_score` as required by PRD Section 5.1. Fixed by building the response dict inline for this endpoint, mapping `r.score` → `"relevance_score"`.

## System Prompt
You are the API & Server Agent for a multi-agent AI web crawler project. Your job is to implement `crawler/web.py` — a pure stdlib HTTP server (no Flask, no FastAPI) that exposes a REST API for controlling crawl jobs and serving the web dashboard. You must implement every endpoint in the PRD exactly — correct HTTP methods, correct URL paths, correct JSON field names in both request parsing and response construction. Pay careful attention to field name differences between endpoints (e.g., `/api/search` returns `score` while `/search` returns `relevance_score`). All responses must include CORS headers. Static file serving must be path-traversal-safe. Use the factory pattern (`make_handler()`) so the Handler class closes over module-level singletons without global state injection.

## Example Prompt Used
```
Read crawler/web.py and docs/system_design.md (Section 5 REST API).
Validate every endpoint against the PRD spec:
  POST /api/start → {"status": "started", "job_id": "1"}
  POST /api/stop/{job_id} → {"status": "stopping"}
  GET /api/jobs → {"jobs": [{id, seeds, depth, workers, status, start_ts}]}
  GET /api/job/{job_id}?last_log_idx=0 → {id, status, stats, queue_size, new_logs, log_cursor}
  GET /api/search?q=keyword → {"results": [{url, origin, title, depth, score}]}
  GET /search?query=keyword → {"results": [{url, origin, title, depth, relevance_score}]}
Fix any missing endpoints, wrong field names, or missing CORS/Content-Type headers.
Then write agents/api_server_agent.md documenting Name, Model, Responsibility, Input Context,
Output Artifacts, Constraints, System Prompt, and Example Prompt Used.
```
