# Multi-Agent AI Web Crawler & Search Engine

A concurrent web crawler and real-time full-text search engine built with Python 3.11+ standard library only, developed using a documented **multi-agent AI workflow** where seven specialized AI agents each owned a distinct domain of the codebase.

---

## Prerequisites

- **Python 3.11+** (no other runtime dependencies for the core system)
- **pytest** (for running the test suite only)

The project uses exclusively the Python standard library for all production code: `threading`, `queue`, `urllib.request`, `html.parser`, `http.server`, `json`, `pathlib`, `dataclasses`, `datetime`, and `re`.

---

## Quick Start: CLI Mode

Run the crawler from the command line and optionally search the resulting index:

```
python main.py <seeds> [options]
```

### All CLI Flags

| Flag | Default | Description |
|------|---------|-------------|
| `seeds` (positional) | required | One or more seed URLs to start crawling from |
| `--depth`, `-d` | `2` | Maximum crawl depth. The seed page is depth 0; links on it are depth 1; and so on. |
| `--workers`, `-w` | `10` | Number of concurrent worker threads in the pool |
| `--rate` | `2.0` | Maximum HTTP requests per second per domain (rate limiter) |
| `--queue-cap` | `500` | Maximum capacity of the bounded work queue (back-pressure) |
| `--limit` | `20` | Maximum number of search results returned |
| `--persist` | off | Enable JSONL state persistence. Saves crawl state to `index.jsonl` on exit; resumes from it on next run. |
| `--query`, `-q` | `""` | Search query to run immediately after the crawl completes |

### Example Commands

**Basic crawl (depth 2, 10 workers):**
```
python main.py https://example.com
```

**Crawl multiple seeds at greater depth with more workers:**
```
python main.py https://docs.python.org https://wiki.python.org --depth 3 --workers 20
```

**Crawl, save state, then search:**
```
python main.py https://example.com --depth 2 --persist --query "web standards"
```

**Resume a previous crawl (reloads `index.jsonl`, skips already-visited URLs) and search:**
```
python main.py https://example.com --depth 2 --persist --query "domain"
```

**Aggressive crawl with custom rate limit:**
```
python main.py https://docs.python.org --depth 3 --workers 30 --rate 5.0 --queue-cap 1000
```

The crawler prints a live progress line while running:
```
Processed: 142  Errors: 3  Queue: 87  Workers: 10  Visited: 229
```

Press **Ctrl-C** to gracefully stop. Workers finish their current item and exit cleanly.

---

## Quick Start: Web Dashboard

Start the interactive web dashboard for browser-based job management, live status monitoring, and search:

```
python web_main.py [--host HOST] [--port PORT]
```

| Flag | Default | Description |
|------|---------|-------------|
| `--host` | `0.0.0.0` | Network interface to bind to |
| `--port`, `-p` | `8080` | TCP port to listen on |

**Examples:**

```
python web_main.py
```
Then open **http://localhost:8080** in a browser.

```
python web_main.py --port 9000
```

```
python web_main.py --host 127.0.0.1 --port 8080
```

The dashboard provides three pages:

| Page | URL path | Description |
|------|----------|-------------|
| Crawler Jobs | `/` or `/crawler.html` | Launch new crawl jobs with seed URLs, depth, worker count, and rate limit. View all active and completed jobs. |
| Live Status | `/status.html?job=<id>` | Real-time stats (processed, errors, queue depth, active workers, back-pressure indicator), live scrolling log terminal, and a Stop button. |
| Search | `/search.html` | Debounced full-text search across the shared in-memory index. Results show URL, page title, origin seed, depth, and relevance score. |

Multiple crawl jobs can run concurrently; they share a single in-memory index, so search results from all jobs are unified.

---

## Project Structure

```
WebCrawlerProject2-MultiAgentAi/
├── agents/                          # Agent description files (one per AI agent)
│   ├── architect_agent.md           # Agent 1 — System design & architecture
│   ├── crawler_engine_agent.md      # Agent 2 — Coordinator, worker pool, BFS
│   ├── search_index_agent.md        # Agent 3 — Index, search engine, persistence
│   ├── api_server_agent.md          # Agent 4 — HTTP server & REST API
│   ├── ui_frontend_agent.md         # Agent 5 — Web dashboard (HTML/CSS/JS)
│   ├── testing_qa_agent.md          # Agent 6 — Full test suite & QA
│   └── documentation_agent.md      # Agent 7 — This README and all docs
├── crawler/                         # Core Python package (stdlib only)
│   ├── __init__.py
│   ├── coordinator.py               # Coordinator, Config, WorkItem, VisitedSet,
│   │                                #   CrawlStats, RateLimiter
│   ├── worker.py                    # Worker thread, LinkParser (HTML parser)
│   ├── index.py                     # PageRecord dataclass, Index (thread-safe dict)
│   ├── search.py                    # SearchEngine, ResultTriple
│   ├── persistence.py               # PDataWriter (word-frequency file),
│   │                                #   JsonlPersistence (resumable JSONL archive)
│   └── web.py                       # HTTP server, REST API handler,
│                                    #   CrawlJob, JobRegistry, make_handler()
├── public/                          # Web dashboard frontend (vanilla HTML/CSS/JS)
│   ├── crawler.html                 # Job management page
│   ├── crawler.js
│   ├── status.html                  # Real-time status page
│   ├── status.js
│   ├── search.html                  # Search results page
│   ├── search.js
│   └── style.css                    # Shared dark-theme stylesheet
├── tests/                           # pytest test suite
│   ├── test_coordinator.py          # VisitedSet, Config, RateLimiter, back-pressure
│   ├── test_worker.py               # LinkParser, URL resolution, HTML extraction
│   ├── test_index.py                # Index put/get/all, concurrent writes, snapshots
│   ├── test_search.py               # Scoring formula, sort order, result limit
│   ├── test_persistence.py          # JSONL write/load/resume, PDataWriter format
│   ├── test_integration.py          # Search-while-indexing, BFS depth, deduplication
│   └── test_dashboard.py            # All REST endpoints via live in-process HTTPServer
├── data/
│   └── storage/                     # Runtime data (p.data word-frequency file)
├── docs/
│   ├── system_design.md             # Full architecture (Architect Agent output)
│   └── recommendation.md            # Production deployment recommendations
├── main.py                          # CLI entry point
├── web_main.py                      # Web dashboard entry point
├── product_prd.md                   # Product Requirements Document
├── multi_agent_workflow.md          # Multi-agent development methodology
└── requirements.txt                 # Dev dependencies: pytest only
```

---

## Architecture

The system is documented in full at [`docs/system_design.md`](docs/system_design.md).

Key design points:

- **Coordinator + Worker Pool**: A `Coordinator` seeds a bounded `queue.Queue` with `WorkItem` objects and spawns N daemon worker threads. Each `Worker` dequeues items, fetches pages with `urllib.request`, parses HTML with `html.parser`, writes a `PageRecord` to the shared `Index`, and enqueues child links for the next depth level.
- **Back-Pressure**: Two complementary mechanisms — a bounded work queue (`queue.Queue(maxsize=M)`) that blocks producers when full, and a per-domain `RateLimiter` that enforces a maximum request rate (default 2 req/sec per domain).
- **Search-While-Indexing**: The shared `Index` uses a `threading.RLock`. Workers hold it only for a single dict insert. Searches call `Index.all()` to take a snapshot (list copy under brief lock hold) and score on the copy outside the lock. No worker blocks search; no search blocks workers.
- **Persistence**: Two modes — `data/storage/p.data` (word-frequency flat file, always active in web mode) and `index.jsonl` (full `PageRecord` JSONL archive, enabled via `--persist`). The JSONL file enables crash-resumable crawls.

---

## Running the Test Suite

Install pytest (the only dev dependency) and run all tests:

```
pip install pytest
pytest tests/ -v
```

Expected output: all tests pass. The suite covers:
- Unit tests for every module (coordinator, worker, index, search, persistence)
- Integration tests for concurrent search-during-indexing and BFS depth propagation
- HTTP API tests using a real in-process `HTTPServer` on a random port (no mocking)

All tests are platform-portable (Windows, macOS, Linux). No external network requests are made.

---

## Multi-Agent Development Methodology

This project was developed by a pipeline of seven specialized AI agents, each owning exactly one domain. The methodology is documented in detail at [`multi_agent_workflow.md`](multi_agent_workflow.md).

---

## Out of Scope

The following are explicitly not supported:

- **JavaScript rendering**: No headless browser (no Playwright, Selenium, Puppeteer). Pages that require JS execution to render content are crawled as static HTML only.
- **Banned libraries**: No Scrapy, BeautifulSoup, requests, httpx, lxml, or any third-party HTTP/HTML library. The system uses only `urllib.request` and `html.parser`.
- **Distributed crawling**: Single-machine only. No multi-process or multi-machine coordination.
- **Authentication-gated pages**: No login session management or cookie-based auth.
