# Product Requirements Document
## Multi-Agent AI Web Crawler & Search Engine (Project 2)

**Version:** 1.0  
**Date:** 2026-04-17  
**Language:** Python 3.11+ (stdlib-heavy, minimal external deps)  
**Development Methodology:** Multi-Agent AI Workflow  
**Base Reference:** Project 1 — github.com/demirmelih/WebCrawler-Project

---

## 1. Overview

### 1.1 Problem Statement
Rebuild the concurrent web crawler and real-time search engine from Project 1, this time using a **multi-agent AI development workflow**. The final system must be functionally equivalent (or superior) to Project 1, while the development process itself demonstrates clear multi-agent collaboration with documented agent definitions, prompts, interactions, and decision logs.

### 1.2 What Changed from Project 1
Project 1 used AI as a coding assistant. Project 2 uses AI as a **team of specialized agents**, each owning a domain of responsibility. The agents collaborate through defined interfaces, review each other's outputs, and produce a system that reflects architectural coherence born from multi-agent coordination.

### 1.3 Objectives
1. Replicate all Project 1 functionality: concurrent crawling, live search, web dashboard, back-pressure, persistence.
2. Demonstrate a documented multi-agent AI workflow with clear agent roles, prompts, and interaction logs.
3. Improve upon Project 1 where the multi-agent approach enables better architecture (e.g., cleaner separation of concerns, better test coverage, improved search relevance).

### 1.4 Out of Scope
- JavaScript rendering (no headless browser).
- High-level scraping libraries (Scrapy, BeautifulSoup, Playwright, requests, httpx, lxml).
- Distributed / multi-machine crawling.
- Authentication-gated pages.

---

## 2. Multi-Agent Architecture

### 2.1 Agent Roster

| # | Agent Name | Model | Responsibility | Justification |
|---|-----------|-------|----------------|---------------|
| 1 | **Architect Agent** | Opus 4.6 | System design, module interfaces, data flow, concurrency model, PRD-to-code mapping | Heavy reasoning: must hold entire system in context, make cross-cutting design decisions |
| 2 | **Crawler Engine Agent** | Opus 4.6 | Core crawler: coordinator, worker pool, BFS traversal, visited set, back-pressure, rate limiting | Heavy: complex concurrency, thread safety, must reason about race conditions and deadlocks |
| 3 | **Search & Index Agent** | Opus 4.6 | Shared index, persistence layer, search engine with relevancy scoring, thread-safe reads during active crawl | Heavy: must design lock-free or minimal-lock data structures, scoring algorithms |
| 4 | **API & Server Agent** | Sonnet 4.6 | HTTP server, REST API endpoints, request routing, JSON serialization | Lighter: well-defined interface contract, mostly plumbing code |
| 5 | **UI & Frontend Agent** | Sonnet 4.6 | Web dashboard HTML/CSS/JS: crawler jobs page, live status page, search page | Lighter: frontend rendering, event handling, long-polling |
| 6 | **Testing & QA Agent** | Sonnet 4.6 | Unit tests, integration tests, concurrency stress tests, validation of all acceptance criteria | Moderate: follows established patterns but needs to verify complex concurrent behavior |
| 7 | **Documentation Agent** | Sonnet 4.6 | README, recommendation.md, multi_agent_workflow.md, inline code documentation | Lighter: summarization and technical writing |

### 2.2 Agent Interaction Model

```
                    ┌─────────────────────┐
                    │  Architect Agent     │
                    │  (Opus 4.6)          │
                    │  Designs interfaces  │
                    │  & data contracts    │
                    └─────────┬───────────┘
                              │ Produces: system_design.md
                              │ interface contracts (Python Protocol classes)
                              │ data flow diagrams
                              ▼
              ┌───────────────┼───────────────┐
              │               │               │
              ▼               ▼               ▼
   ┌──────────────┐  ┌──────────────┐  ┌──────────────┐
   │Crawler Engine│  │Search & Index│  │API & Server  │
   │Agent (Opus)  │  │Agent (Opus)  │  │Agent (Sonnet)│
   │              │  │              │  │              │
   │coordinator.py│  │index.py      │  │web.py        │
   │worker.py     │  │search.py     │  │              │
   │              │  │persistence.py│  │              │
   └──────┬───────┘  └──────┬───────┘  └──────┬───────┘
          │                 │                 │
          └─────────────────┼─────────────────┘
                            │ All code committed
                            ▼
              ┌──────────────────────────┐
              │  UI & Frontend Agent     │
              │  (Sonnet 4.6)            │
              │  Builds pages against    │
              │  the finalized API       │
              └──────────┬───────────────┘
                         │
                         ▼
              ┌──────────────────────────┐
              │  Testing & QA Agent      │
              │  (Sonnet 4.6)            │
              │  Writes & runs tests     │
              │  Reports failures back   │
              └──────────┬───────────────┘
                         │ If failures → loop back to relevant agent
                         ▼
              ┌──────────────────────────┐
              │  Documentation Agent     │
              │  (Sonnet 4.6)            │
              │  Produces final docs     │
              └──────────────────────────┘
```

### 2.3 Agent Communication Protocol

Agents communicate via **file-based handoffs**:

1. **Architect → All**: Produces `system_design.md` with Python Protocol/ABC definitions, data class schemas, and module boundaries. Every downstream agent receives this as context.
2. **Engine → Index**: The Crawler Engine Agent defines the `WorkItem` and `PageRecord` contracts. The Search & Index Agent implements storage conforming to those contracts.
3. **Engine + Index → API**: Both produce their public method signatures. The API Agent wraps them in HTTP endpoints.
4. **API → UI**: The API Agent produces an `api_spec.md` (endpoint list with request/response shapes). The UI Agent builds against it.
5. **All Code → QA**: The Testing Agent receives all source files and the system design, then writes comprehensive tests.
6. **All → Docs**: The Documentation Agent receives everything and produces final deliverables.

### 2.4 Agent Description Files

Each agent must have a description file under `/agents/` containing:
- **Name and model assignment**
- **System prompt / role definition**
- **Input context** (what files/artifacts it receives)
- **Output artifacts** (what files it produces)
- **Constraints** (what it must NOT do)
- **Example prompt** (the actual prompt used to invoke the agent)

---

## 3. Functional Requirements

### 3.1 Indexer (Crawler)

| ID | Requirement | Detail |
|----|-------------|--------|
| F-I-01 | **`index(origin, k)` method** | Accept a URL (`origin`) and max depth (`k`). Initiate BFS crawl. `k` = number of hops from origin. |
| F-I-02 | **Depth semantics** | Seed URL is at depth 0. A link found on the seed page is depth 1. A link on that page is depth 2. Stop at depth `k`. |
| F-I-03 | **Deduplication** | Thread-safe visited set. A URL fetched once must NEVER be re-fetched, regardless of how many pages link to it. |
| F-I-04 | **Link extraction** | Parse `<a href="...">` using `html.HTMLParser` (stdlib). Resolve relative → absolute via `urllib.parse.urljoin`. Strip fragments. |
| F-I-05 | **Content indexing** | Store per page: `url`, `origin_url` (the `origin` parameter from `/index`), `depth` (the `k` parameter), `title`, `text`, `indexed_at`. |
| F-I-06 | **Error tolerance** | Non-2xx, timeouts, malformed HTML → log and skip. Never halt the crawler. |
| F-I-07 | **Configurable concurrency** | `--workers N` (default 10). Worker pool of daemon threads. |
| F-I-08 | **Back-pressure** | Bounded `queue.Queue(maxsize=M)`. When full, `put(block=True)` blocks naturally. Per-domain rate limiter (default 2 req/sec). |
| F-I-09 | **Stdlib-only HTTP** | `urllib.request` only. No `requests`, `httpx`, etc. |
| F-I-10 | **Large-scale design** | Assume crawl is very large but single-machine. Design data structures and I/O for hundreds of thousands of pages. |
| F-I-11 | **Resumability (bonus)** | Save state to disk (JSONL). On restart, reload visited set and index, skip already-crawled URLs. |

### 3.2 Searcher (Query Engine)

| ID | Requirement | Detail |
|----|-------------|--------|
| F-S-01 | **`search(query)` method** | Accept a free-text query string. Return a list of triples. |
| F-S-02 | **Triple format** | Each result: `(relevant_url, origin_url, depth)` where `origin_url` and `depth` are the parameters passed to `/index` that discovered `relevant_url`. |
| F-S-03 | **Relevancy** | Score pages using word-frequency heuristic: `score = 2 × title_hits + body_hits`. Sort descending by score, ascending by depth for ties. |
| F-S-04 | **Live search during indexing** | Search must work while crawling is active. New results appear as pages are indexed. No blocking of crawler workers during search. |
| F-S-05 | **Thread safety** | All reads/writes to shared index protected by synchronization primitives. Search reads a snapshot (copy of dict values), scores outside the lock. |
| F-S-06 | **Result limit** | Default top 20 results, configurable via `--limit N`. |

### 3.3 User Interface

| ID | Requirement | Detail |
|----|-------------|--------|
| F-D-01 | **Web Dashboard** | Multi-page web UI served by native Python HTTP server. Pages: Crawler Jobs, Status, Search. |
| F-D-02 | **Job management** | Launch multiple concurrent crawl jobs. Track by ID, status (running/completed/interrupted). |
| F-D-03 | **Real-time status** | Long-polling for live stats: processed URLs, queue depth, back-pressure indicator, active workers, error count. |
| F-D-04 | **Live logs** | Stream real-time logs (fetch events, errors, throttle events) into a terminal-like window. |
| F-D-05 | **Graceful stop** | Stop button sends shutdown signal. UI reflects interrupted status immediately. |
| F-D-06 | **Search interface** | Debounced search across the shared index. Display results with URL, title, origin, depth, score. |
| F-D-07 | **System state visibility** | Show queue depth, back-pressure status, worker states, indexing progress at a glance. |

---

## 4. Technical Architecture

### 4.1 Project Structure

```
WebCrawler-MultiAgent/
├── agents/                          # Agent description files
│   ├── architect_agent.md
│   ├── crawler_engine_agent.md
│   ├── search_index_agent.md
│   ├── api_server_agent.md
│   ├── ui_frontend_agent.md
│   ├── testing_qa_agent.md
│   └── documentation_agent.md
├── crawler/                         # Core Python package
│   ├── __init__.py
│   ├── coordinator.py               # Coordinator, Config, WorkItem, VisitedSet, CrawlStats
│   ├── worker.py                    # Worker thread logic, HTML parser, rate limiter
│   ├── index.py                     # PageRecord, Index (thread-safe dict)
│   ├── search.py                    # SearchEngine, ResultTriple
│   ├── persistence.py               # PDataWriter (word-frequency file), JSONL persistence
│   └── web.py                       # HTTP server, REST API handler, static file serving
├── public/                          # Frontend assets
│   ├── crawler.html                 # Job management page
│   ├── status.html                  # Real-time status page
│   ├── search.html                  # Search interface
│   ├── style.css                    # Shared styles
│   ├── crawler.js                   # Job management logic
│   ├── status.js                    # Long-polling + live logs
│   └── search.js                    # Debounced search
├── tests/                           # Test suite
│   ├── __init__.py
│   ├── test_coordinator.py
│   ├── test_worker.py
│   ├── test_index.py
│   ├── test_search.py
│   ├── test_persistence.py
│   ├── test_integration.py
│   └── test_dashboard.py
├── data/                            # Runtime data
│   └── storage/
├── docs/                            # Documentation
│   ├── product_prd.md               # This file
│   ├── system_design.md             # Architect Agent output
│   └── recommendation.md            # Production deployment recommendations
├── main.py                          # CLI entry point
├── web_main.py                      # Web dashboard entry point
├── requirements.txt                 # Dev dependencies (pytest only)
├── readme.md                        # Project README
└── multi_agent_workflow.md          # Multi-agent workflow explanation
```

### 4.2 Concurrency Model

```
┌─────────────────────────────────────────────────────┐
│                      Coordinator                    │
│  (initialises queue with seed URLs, depth=0)        │
└──────────────┬──────────────────────────────────────┘
               │ spawns N daemon Threads
       ┌───────▼────────┐
       │  Worker Pool   │
       │  (bounded, N)  │
       └───────┬────────┘
               │ fetch → parse → enqueue children
               ▼
       ┌───────────────┐       ┌──────────────────┐
       │  Work Queue   │◄──────│  Back-pressure   │
       │  (bounded, M) │       │  Controller      │
       └───────┬───────┘       └──────────────────┘
               │ write (under RLock)
               ▼
       ┌───────────────┐
       │  Shared Index │  RLock-protected dict[url → PageRecord]
       └───────┬───────┘
               │ read (snapshot copy, then score outside lock)
               ▼
       ┌───────────────┐
       │   Searcher    │  Acquires lock briefly for copy, ranks on copy
       └───────────────┘
```

### 4.3 Data Structures

```python
@dataclass
class PageRecord:
    url:        str           # Absolute URL of this page
    origin_url: str           # The origin parameter from /index call (or parent URL)
    depth:      int           # Depth from seed (seed = 0)
    title:      str           # <title> tag content
    text:       str           # Visible body text
    indexed_at: datetime      # UTC timestamp

@dataclass
class WorkItem:
    url:    str               # URL to fetch
    origin: str               # Parent URL (empty for seed)
    depth:  int               # Current depth

@dataclass
class ResultTriple:
    url:        str           # relevant_url
    origin_url: str           # origin_url from /index call
    depth:      int           # depth from /index call
    score:      int           # relevancy score (for ranking)
```

### 4.4 Back-Pressure Strategy

Two complementary mechanisms:
1. **Bounded Queue**: `queue.Queue(maxsize=M)` — `put(block=True)` blocks when full. Natural back-pressure.
2. **Per-Domain Rate Limiter**: Max R requests/sec per domain (default 2.0). `threading.Lock` + `dict[domain, last_fetch_time]`. Workers sleep to enforce compliance.

### 4.5 Search While Indexing Active

The key design: search reads a **snapshot** (list copy of dict values) under a brief lock, then scores on the copy outside the lock. Workers hold the lock only for the brief dict insertion. This means:
- Search never blocks workers during scoring
- Workers never block search during indexing
- Search reflects all pages indexed before the snapshot moment
- Eventual consistency: a search at time *t* returns all pages whose lock was released before the snapshot acquired it

### 4.6 Persistence & Resumability

Two persistence modes:
1. **`data/storage/p.data`** — Word-frequency index. One line per word per page: `word url origin depth frequency`. Used by web dashboard search.
2. **`index.jsonl`** (optional, CLI `--persist`) — Full PageRecord archive. On restart, reload into visited set + index, continue crawling.

---

## 5. API Specification

### 5.1 REST Endpoints

| Method | Path | Description | Request | Response |
|--------|------|-------------|---------|----------|
| POST | `/api/start` | Start a crawl job | `{"seeds": [...], "depth": 3, "workers": 10, "rate": 2.0, "queue_cap": 500}` | `{"status": "started", "job_id": "1"}` |
| POST | `/api/stop/{job_id}` | Stop a running job | — | `{"status": "stopping"}` |
| GET | `/api/jobs` | List all jobs | — | `{"jobs": [{id, seed, depth, workers, status, start_ts}]}` |
| GET | `/api/job/{job_id}` | Job detail + live stats | `?last_log_idx=0` | `{id, status, stats, queue_size, new_logs, log_cursor}` |
| GET | `/api/search` | Search the index | `?q=keyword` | `{"results": [{url, origin, title, depth, score}]}` |
| GET | `/search` | Alt search endpoint | `?query=keyword&sortBy=relevance` | `{"results": [{url, origin, title, depth, relevance_score}]}` |

### 5.2 Static Files

| Path | File |
|------|------|
| `/` | `crawler.html` |
| `/crawler.html` | Job management page |
| `/status.html` | Real-time status page |
| `/search.html` | Search interface |
| `/style.css` | Shared stylesheet |
| `/*.js` | Page-specific JavaScript |

---

## 6. Success Metrics

### Performance
| Metric | Target |
|--------|--------|
| Crawl throughput | ≥ 50 URLs/min with 10 workers |
| Search latency | < 200 ms for 10,000 records |
| Memory usage | < 500 MB for 50,000 pages |

### Correctness
| Metric | Target |
|--------|--------|
| Duplicate pages crawled | 0 |
| Data races | 0 |
| Max depth respected | No page at depth > k |

### Multi-Agent Quality
| Metric | Target |
|--------|--------|
| Agent description files | 7 complete files in `/agents/` |
| Clear responsibility separation | Each module traceable to one agent |
| Documented interactions | All handoffs and decisions logged |

---

## 7. Non-Functional Requirements

| Category | Requirement |
|----------|-------------|
| **Language** | Python 3.11+ stdlib only for core; `pytest` for testing |
| **No banned libs** | No Scrapy, BeautifulSoup, requests, httpx, lxml |
| **Portability** | Runs on Linux, macOS, Windows with `python main.py` |
| **Graceful shutdown** | Ctrl+C → `stop_event.set()` → clean thread exit |
| **Testing** | `pytest tests/ -v` passes all tests |
| **Resumability** | `--persist` flag enables JSONL state saving |

---

## 8. Deliverables Checklist

| # | Deliverable | File | Status |
|---|------------|------|--------|
| 1 | Product PRD | `docs/product_prd.md` | This document |
| 2 | Working codebase | All files in `crawler/`, `public/`, `main.py`, `web_main.py` | |
| 3 | README | `readme.md` | |
| 4 | Recommendation | `docs/recommendation.md` | |
| 5 | Multi-Agent Workflow | `multi_agent_workflow.md` | |
| 6 | Agent descriptions | `agents/*.md` (7 files) | |
| 7 | System Design | `docs/system_design.md` | |
| 8 | Test suite | `tests/` | |

---

## 9. Design Consideration: Search While Indexer is Active

The assignment asks for thoughts on how search can run while the indexer is active:

**Current approach (implemented):** The shared index uses a `threading.RLock`. Writers (workers) hold the lock briefly for dict insertion. Readers (search) call `idx.all()` which copies dict values into a new list under a brief lock hold, then scores on the copy outside the lock. This provides snapshot-isolated reads with minimal contention.

**Production-grade approach (recommendation):** For true concurrent read/write at scale, the system could use:
1. **Copy-on-Write index**: Maintain an immutable reference to the current index. Writers create a new dict with the addition, then atomically swap the reference. Readers always see a consistent snapshot without locks.
2. **Append-only log + periodic compaction**: Workers append to a write-ahead log. A background thread periodically merges the log into the main index. Search reads the main index + tail of the log.
3. **Segment-based architecture** (like Lucene): Each batch of writes creates a new immutable segment. Search fans out across all segments. Periodic merge reduces segment count.

---

## 10. Glossary

| Term | Definition |
|------|------------|
| **origin** | The URL parameter passed to `/index`. For sub-pages, this is the seed URL that initiated the crawl. |
| **depth / k** | Number of hops from origin. Origin itself is depth 0. |
| **Triple** | Result format: `(relevant_url, origin_url, depth)` |
| **Back-pressure** | Mechanism limiting upstream throughput when downstream is saturated |
| **Multi-agent workflow** | Development methodology where distinct AI agents own different system domains |
