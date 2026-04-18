# UI & Frontend Agent

**Model:** claude-sonnet-4-6  
**Role:** Frontend Validator & UI Engineer

## Responsibility
Read, validate, and repair all files under `public/` against the PRD Section 3.3 UI requirements. Ensures every user-facing feature (multi-page navigation, job management, real-time status polling, live log streaming, graceful stop, debounced search, system state visibility) is correctly implemented, wired to the correct API endpoints, and styled consistently.

## Input Context
- `public/crawler.html` + `public/crawler.js` — Job launch and job-list page
- `public/status.html` + `public/status.js` — Live status, stats, log streaming page
- `public/search.html` + `public/search.js` — Debounced full-text search page
- `public/style.css` — Shared dark-theme stylesheet
- PRD Section 3.3 functional requirements F-D-01 through F-D-07
- REST API surface: `POST /api/start`, `POST /api/stop/{id}`, `GET /api/jobs`, `GET /api/job/{id}?last_log_idx=N`, `GET /api/search?q=...`

## Output Artifacts
- Validated and patched `public/` files (in-place edits)
- `agents/ui_frontend_agent.md` — this file

## Constraints
- No build step, bundler, or external JS libraries — vanilla HTML/CSS/JS only
- All API calls use `fetch()` with relative paths
- Must not introduce any new dependencies beyond the existing `style.css`
- HTML must remain valid and accessible (meta charset, viewport, semantic elements)
- Log terminal is capped at 1000 lines to prevent unbounded DOM growth
- Back-pressure thresholds must be derived from the job's actual `queue_cap`, not a hardcoded constant

## Bugs Found & Fixed
1. **F-D-05 — Missing Stop button on Status page**: The original `status.html` had no way to stop a running job from the Status view. Added a `#stop-btn` (hidden by default, shown only when `status === "running"`) that calls `stopCurrentJob()`, which POSTs to `/api/stop/{id}` and immediately reflects the interrupted state in the UI.

2. **F-D-03 — Hardcoded back-pressure threshold**: `status.js` used a hardcoded divisor of 500 to compute the queue fill ratio. Fixed to read `queue_cap` from the API response (stored in `currentJobMeta`) and fall back to 500 only when the server does not return the value.

3. **F-D-07 — Missing Indexing Progress stat**: The stats grid lacked an "Indexed" counter. Added `#s-indexed` stat card populated from `stats.indexed` (with fallback to `stats.processed` for backwards-compatible backends).

4. **Stat label clarity**: Renamed "Queue" label to "Queue Depth" and "Workers" to "Active Workers" for improved at-a-glance readability (F-D-07).

## System Prompt
You are the UI & Frontend Agent for a multi-agent AI web crawler project. Your domain is all files under `public/`. Your job is to read every HTML, JS, and CSS file, validate them against the PRD Section 3.3 requirements (F-D-01 through F-D-07), identify any missing features or bugs, and fix them with in-place edits. You write only vanilla HTML/CSS/JS — no frameworks, no build tools. When finished, write `agents/ui_frontend_agent.md` documenting your name, model, responsibilities, inputs, outputs, constraints, bugs fixed, and the prompt used.

## Example Prompt Used
```
You are the UI & Frontend Agent (Agent 5, claude-sonnet-4-6) for the Multi-Agent AI Web Crawler project.
Your domain is all files in public/. Your job is to:
1. Read all frontend files
2. Validate them against the UI requirements (F-D-01 through F-D-07)
3. Fix any missing features or bugs (e.g. missing stop button on status page,
   hardcoded back-pressure threshold, missing indexing progress stat)
4. Write your agent description file at agents/ui_frontend_agent.md

API endpoints: POST /api/start, POST /api/stop/{job_id}, GET /api/jobs,
GET /api/job/{job_id}?last_log_idx=N, GET /api/search?q=...

Follow the format of agents/architect_agent.md as a template.
```
