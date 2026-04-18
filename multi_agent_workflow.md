# Multi-Agent Development Workflow

**Project:** Multi-Agent AI Web Crawler & Search Engine  
**Date:** 2026-04-18  
**Total Agents:** 7  
**Pipeline:** Sequential with one parallel stage

---

## 1. Overview

This project was built by a **pipeline of seven specialized AI agents**, each assigned to exactly one domain of the system. Rather than using a single AI session with broad context, the work was divided so that each agent received only the inputs relevant to its domain, produced clearly scoped outputs, and handed off artifacts to downstream agents.

This document explains:
- What each agent was responsible for and why
- How agents interacted (the handoff protocol)
- Which key decisions and bug fixes each agent made
- Why the multi-agent approach was chosen over a single-agent approach

---

## 2. Agent Roster

| # | Agent Name | Model | Domain |
|---|-----------|-------|--------|
| 1 | Architect Agent | claude-opus-4-6 | System design, data contracts, concurrency model |
| 2 | Crawler Engine Agent | claude-opus-4-6 | Coordinator, worker pool, BFS, back-pressure |
| 3 | Search & Index Agent | claude-opus-4-6 | Index, search engine, persistence layer |
| 4 | API & Server Agent | claude-sonnet-4-6 | HTTP server, REST endpoints, static file serving |
| 5 | UI & Frontend Agent | claude-sonnet-4-6 | Web dashboard (HTML/CSS/JS) |
| 6 | Testing & QA Agent | claude-sonnet-4-6 | Full test suite, bug discovery |
| 7 | Documentation Agent | claude-sonnet-4-6 | README, recommendations, workflow documentation |

### 2.1 Model Assignment Rationale

**Opus 4.6 for Agents 1–3 (complex reasoning):**

The first three agents handle the hardest intellectual work in the project:

- **Agent 1 (Architect):** Must hold the entire system in context simultaneously, design cross-cutting interfaces that all other agents depend on, reason about concurrency hazards (RLock vs Lock, TOCTOU races, deadlock prevention), and make decisions whose consequences cascade through all downstream agents. Errors here are maximally expensive to fix.

- **Agent 2 (Crawler Engine):** Must implement correct concurrent Python under strict stdlib constraints. Mistakes here — a race condition in `VisitedSet.add()`, a deadlock in the back-pressure path, incorrect BFS depth accounting — are subtle and dangerous. Opus 4.6's stronger reasoning and larger context window are essential for holding the entire threading model in mind while writing each method.

- **Agent 3 (Search & Index):** Must implement snapshot-isolation semantics correctly (read snapshot under brief lock, score outside lock), get the scoring formula exactly right (`2 × title_hits + body_hits`), and maintain the RLock invariant. The persistence layer must be crash-tolerant. These requirements demand careful reasoning about invariants.

**Sonnet 4.6 for Agents 4–7 (plumbing, UI, testing, documentation):**

- **Agent 4 (API Server):** The HTTP endpoints have well-defined contracts from the system design. The work is mostly plumbing: parse JSON bodies, call the correct domain object methods, serialize responses with the correct field names. Sonnet 4.6 handles this efficiently with lower cost and latency.

- **Agent 5 (UI Frontend):** Vanilla HTML/CSS/JS with no framework. The task is validation against PRD requirements and targeted bug fixes. Sonnet 4.6 is well-suited to reading existing code and making precise edits.

- **Agent 6 (Testing & QA):** Test writing follows established patterns. While the agent must understand the concurrent behavior it is testing, it does not need to invent new concurrency solutions — it verifies existing ones. Sonnet 4.6 handles test writing well.

- **Agent 7 (Documentation):** Summarization, technical writing, and synthesis of existing artifacts into readable documents. No novel reasoning required; Sonnet 4.6 is appropriate.

---

## 3. Agent Interaction Sequence

```
                ┌─────────────────────────┐
                │     Agent 1             │
                │     Architect           │
                │     (Opus 4.6)          │
                │                         │
                │  Input:  product_prd.md │
                │  Output: system_design  │
                └────────────┬────────────┘
                             │
          ┌──────────────────┼──────────────────┐
          │  (parallel)      │      (parallel)   │
          ▼                  ▼                   ▼
┌─────────────────┐ ┌────────────────┐ ┌────────────────┐
│   Agent 2       │ │   Agent 3      │ │   Agent 4      │
│   Crawler       │ │   Search &     │ │   API &        │
│   Engine        │ │   Index        │ │   Server       │
│   (Opus 4.6)    │ │   (Opus 4.6)   │ │   (Sonnet 4.6) │
│                 │ │                │ │                │
│  coordinator.py │ │  index.py      │ │  web.py        │
│  worker.py      │ │  search.py     │ │                │
│                 │ │  persistence.py│ │                │
└────────┬────────┘ └───────┬────────┘ └───────┬────────┘
         │                  │                  │
         └──────────────────┼──────────────────┘
                            │ all source files committed
                            ▼
                ┌─────────────────────────┐
                │     Agent 5             │
                │     UI & Frontend       │
                │     (Sonnet 4.6)        │
                │                         │
                │  Input:  public/ files  │
                │          API surface    │
                │  Output: patched UI     │
                └────────────┬────────────┘
                             │
                             ▼
                ┌─────────────────────────┐
                │     Agent 6             │
                │     Testing & QA        │
                │     (Sonnet 4.6)        │
                │                         │
                │  Input:  all source     │
                │  Output: tests/ suite   │
                │          bug reports    │
                └────────────┬────────────┘
                             │
                             ▼
                ┌─────────────────────────┐
                │     Agent 7             │
                │     Documentation       │
                │     (Sonnet 4.6)        │
                │                         │
                │  Input:  everything     │
                │  Output: readme.md      │
                │          recommendation │
                │          workflow docs  │
                └─────────────────────────┘
```

The one parallel stage (Agents 2, 3, 4) is possible because the Architect Agent's output defines all interfaces precisely. Agent 2 and Agent 3 know exactly what data contracts they must conform to; Agent 4 knows exactly what methods it can call on the domain objects. They can work in parallel without ambiguity.

---

## 4. File-Based Handoff Protocol

Each agent communicated with downstream agents exclusively through the files it produced. No inter-agent messaging, shared memory, or real-time communication.

### 4.1 Agent 1 → All Agents

**Produced:** `docs/system_design.md`

**Contents:**
- Module dependency table (who imports what)
- `PageRecord`, `WorkItem`, `ResultTriple`, `Config`, `CrawlStats` dataclass definitions with canonical field names and types
- Public method signatures for `Coordinator`, `Worker`, `Index`, `SearchEngine`, `PDataWriter`, `JsonlPersistence`, `Handler`, `CrawlJob`, `JobRegistry`
- Threading model diagram
- REST API endpoint table with exact request/response JSON shapes
- Back-pressure strategy rationale (bounded queue + per-domain rate limiter)
- Search-while-indexing design (snapshot-isolation approach)
- Concurrency safety analysis for every shared mutable structure

Every downstream agent was instructed to treat `system_design.md` as authoritative. No agent was permitted to deviate from the defined interfaces without justification.

### 4.2 Agent 2 → Agents 3, 4, 6, 7

**Produced:** `crawler/coordinator.py`, `crawler/worker.py`

These files establish the `WorkItem` and `VisitedSet` contracts that `JsonlPersistence.load()` (Agent 3) consumes, the `Coordinator` and `Config` classes that `web.py` (Agent 4) instantiates, and the classes that Agent 6 tests.

### 4.3 Agent 3 → Agents 4, 6, 7

**Produced:** `crawler/index.py`, `crawler/search.py`, `crawler/persistence.py`

`Index` and `SearchEngine` are the primary domain objects wrapped by the HTTP server (Agent 4). `ResultTriple.to_dict()` field names (`"origin"` not `"origin_url"`, `"score"` not `"relevance_score"`) determined how Agent 4 built its response serialization.

### 4.4 Agent 4 → Agents 5, 6, 7

**Produced:** `crawler/web.py`

The complete HTTP server. Agent 5 (UI) validates frontend calls against these endpoints. Agent 6 (QA) tests the endpoints via a live in-process server.

### 4.5 Agent 5 → Agents 6, 7

**Produced:** Patched `public/` files (in-place edits to `status.html`, `status.js`)

Agent 5 documented discovered bugs in `agents/ui_frontend_agent.md`, which Agent 7 (this document) incorporates into the workflow narrative.

### 4.6 Agent 6 → Agent 7

**Produced:** `tests/` directory (7 test files), `requirements.txt`

Agent 6's bug reports (Windows path bug, missing tests) are the key quality signals that Agent 7 incorporates into this document.

---

## 5. Key Decisions Made by Each Agent

### Agent 1 — Architect Agent

**Decision: RLock for Index, Lock for VisitedSet**

The Index uses `threading.RLock` rather than `threading.Lock` because tests and certain coordinator code paths may call `Index.all()` from a context that already holds the lock. The reentrant lock prevents self-deadlock in these scenarios. `VisitedSet` uses a plain `threading.Lock` because its methods are never re-entered from the same thread; the plain lock is cheaper and would expose re-entrancy bugs if they occurred.

**Decision: Snapshot isolation via `list(dict.values())` copy**

Rather than a complex read-write lock or reader-writer queue, the Architect designed the simplest correct solution: briefly hold the RLock to copy dict references into a list, then release it. Scoring runs on the list. This requires no coordination between the search path and the write path beyond the initial brief lock.

**Decision: `ResultTriple.to_dict()` uses `"origin"` not `"origin_url"`**

The Architect anticipated that the frontend and the internal field name would diverge. The canonical API response key `"origin"` was specified in `system_design.md` Section 2.3 to prevent inconsistency between agents.

**Decision: Lazy import for coordinator ↔ worker circular dependency**

`coordinator.py` and `worker.py` have a mutual dependency (Coordinator spawns Workers; Workers back-reference Coordinator for stats and enqueueing). The Architect resolved this with Python's lazy-import idiom: `Worker` is imported inside `Coordinator.start()`, not at module level. This is documented in the module dependency table.

### Agent 2 — Crawler Engine Agent

**Decision: `queue.get(timeout=2.0)` loop for graceful shutdown**

Workers block on `queue.get()` with a 2-second timeout rather than `block=True`. This allows workers to periodically check `stop_event.is_set()` even when the queue is empty. Without this, a `Coordinator.stop()` call that drains the queue could still leave workers blocked indefinitely on an empty queue.

**Decision: Per-domain rate limiter sleeps outside the lock**

The `RateLimiter` acquires its internal `threading.Lock` only long enough to read and update `_last[domain]`, then releases it before calling `time.sleep()`. If sleep were inside the lock, all workers targeting any domain would be serialized behind one sleeping thread. The current design allows workers on different domains to proceed in parallel.

### Agent 3 — Search & Index Agent

**Decision: `ResultTriple` carries `title` field for display convenience**

The PRD specifies the triple as `(relevant_url, origin_url, depth)`, but display requires the title. Agent 3 added `title: str = ""` with a default value, making it optional for backward compatibility while enabling the web dashboard to show meaningful result labels without a second index lookup.

**Decision: Scoring is case-insensitive with single lower-case pass**

Both `record.title` and `record.text` are lower-cased once at scoring time (not stored lower-cased), and query terms are lower-cased once. This minimizes CPU work (one lower-case per field per query call) while matching correctly regardless of case.

### Agent 4 — API & Server Agent

**Bug fixed: `/search` endpoint returned `score` instead of `relevance_score`**

The PRD's API specification (Section 5.1) requires the alternate `/search` endpoint to return `relevance_score` for frontend compatibility, while `/api/search` returns `score` (as produced by `ResultTriple.to_dict()`). The initial implementation returned `score` for both endpoints. Agent 4 fixed this by building the response dict inline for `/search`, explicitly mapping `r.score` to `"relevance_score"`.

**Decision: `make_handler()` factory pattern**

Rather than injecting shared state via subclass class variables (which would create global state), Agent 4 used a factory function that returns a `Handler` class whose methods close over the module-level singletons (`_shared_index`, `_search_engine`, `_job_registry`). This keeps the HTTP handler stateless while giving it access to shared objects.

### Agent 5 — UI & Frontend Agent

**Bug fixed: Missing Stop button on Status page**

The original `status.html` had no mechanism to stop a running job from the status view. The user could see a job running but had no way to halt it without navigating back to the jobs list. Agent 5 added a `#stop-btn` element (hidden by default, shown only when `job.status === "running"`) that calls `POST /api/stop/{id}` and immediately reflects the interrupted state.

**Bug fixed: Hardcoded back-pressure threshold**

`status.js` computed the queue fill ratio as `queue_size / 500`, hardcoding the default queue capacity. This meant the back-pressure indicator showed incorrect values for jobs started with a non-default `--queue-cap`. Agent 5 fixed this to read `queue_cap` from the job's API response metadata, falling back to 500 only if the server does not return the value.

**Bug fixed: Missing Indexed count in stats grid**

The stats dashboard (F-D-07, "system state visibility at a glance") lacked an "Indexed" counter, making it impossible to see how many pages had been stored in the search index (as distinct from processed). Agent 5 added an `#s-indexed` stat card populated from `stats.indexed` with a fallback to `stats.processed`.

### Agent 6 — Testing & QA Agent

**Bug found and fixed: Windows path bug in tests**

Initial test scaffolding for file-based tests used hardcoded Unix path separators or `/tmp/` paths, which fail on Windows. Agent 6 replaced all such paths with `tempfile.TemporaryDirectory()` and relative path construction via `pathlib.Path`, making the test suite fully portable across Linux, macOS, and Windows.

**Added 20 missing tests**

Agent 6 traced every PRD requirement ID (F-I-01 through F-I-11, F-S-01 through F-S-06, F-D-01 through F-D-07) to at least one test function. Several requirements had no corresponding test in the initial pass; Agent 6 added tests covering BFS depth propagation, snapshot isolation under concurrent write load, the exact scoring formula (`2 × title_hits + body_hits`), JSONL corrupt-line tolerance, and all six REST endpoints via a live in-process server.

**Decision: No mocking of concurrency primitives**

Agent 6 was constrained not to mock `threading.Lock`, `threading.RLock`, `threading.Event`, or `queue.Queue`. All concurrency tests exercise real synchronization. This catches bugs that mock-based tests would miss — particularly the snapshot-isolation property (a search snapshot taken while concurrent writes are in flight must never observe a partially-constructed `PageRecord`).

---

## 6. Rationale for the Multi-Agent Approach

### 6.1 Compared to Single-Agent Development

A single-agent session for this project would require:
- Holding the entire system in context simultaneously (~7,000 lines of code across 7 modules plus 7 HTML/JS/CSS files)
- Reasoning about both high-level architecture and low-level implementation details in the same pass
- No natural checkpoints where errors are caught before they propagate

The multi-agent approach delivers several advantages:

**Specialization:** Each agent's context window contains only what is relevant to its domain. The Architect focuses on interfaces and invariants without being distracted by implementation detail. The Crawler Engine agent focuses on thread safety without worrying about HTML rendering. The QA agent can critically evaluate code it did not write — the same skepticism a human code reviewer brings.

**Error isolation:** Bugs introduced by one agent are constrained to that agent's output files. The QA agent catches them before they reach the documentation or get shipped. In a single-agent session, a subtle early design mistake might propagate through all subsequent code.

**Audit trail:** Each agent's description file (`agents/*.md`) records the exact system prompt, inputs, outputs, and constraints used. This makes the development process inspectable and reproducible. A team can trace any line of code back to the agent decision that produced it.

**Model selection:** The most complex reasoning (architecture, concurrency, search design) uses Opus 4.6. The more mechanical work (plumbing, UI fixes, documentation) uses Sonnet 4.6. This matches model capability to task complexity, reducing cost and latency for the simpler tasks while not compromising quality on the hard ones.

### 6.2 How Agents Prevent Scope Creep

Each agent owns exactly one domain and is constrained to not write outside it:

- The Architect writes only `system_design.md` — no implementation code.
- The Crawler Engine agent writes only `coordinator.py` and `worker.py` — no search, no HTTP server.
- The Search & Index agent writes only `index.py`, `search.py`, `persistence.py` — no coordination logic.
- The API Server agent writes only `web.py` — no frontend, no search algorithm changes.
- The UI agent edits only `public/` files — no backend changes.
- The QA agent writes only `tests/` and `requirements.txt` — it reports bugs but does not unilaterally change implementation files outside its domain.
- The Documentation agent writes only `readme.md`, `docs/recommendation.md`, `multi_agent_workflow.md`, and `agents/documentation_agent.md` — no code.

This hard domain separation means no agent can accidentally introduce a dependency it was not designed to manage, adopt a different coding style that conflicts with established patterns, or make a decision that rightfully belongs to another agent's domain.

---

## 7. Summary of All Agent Handoffs

| From | To | Artifact | Purpose |
|------|----|----------|---------|
| Human (PRD) | Agent 1 | `product_prd.md` | Requirements input |
| Agent 1 | Agents 2, 3, 4, 5, 6, 7 | `docs/system_design.md` | Authoritative interfaces & contracts |
| Agent 2 | Agents 3, 4, 5, 6, 7 | `crawler/coordinator.py`, `crawler/worker.py` | Core crawl engine |
| Agent 3 | Agents 4, 5, 6, 7 | `crawler/index.py`, `crawler/search.py`, `crawler/persistence.py` | Index, search, persistence |
| Agent 4 | Agents 5, 6, 7 | `crawler/web.py` | HTTP API surface |
| Agent 5 | Agents 6, 7 | Patched `public/` files | Validated UI |
| Agent 6 | Agent 7 | `tests/` suite, `requirements.txt` | Quality verification & bug list |
| Agent 7 | End user | `readme.md`, `docs/recommendation.md`, `multi_agent_workflow.md`, `agents/documentation_agent.md` | Final deliverables |
