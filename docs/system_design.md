# System Design — Multi-Agent AI Web Crawler & Search Engine

**Version:** 1.0  
**Date:** 2026-04-17  
**Author:** Architect Agent (claude-opus-4-6)  
**Status:** Authoritative — all downstream agents must conform to this document.

---

## Table of Contents

1. [Module Dependency Table](#1-module-dependency-table)
2. [Dataclass Definitions](#2-dataclass-definitions)
3. [Public Interface Signatures](#3-public-interface-signatures)
4. [Threading Model Diagram](#4-threading-model-diagram)
5. [REST API Endpoint Table](#5-rest-api-endpoint-table)
6. [Back-Pressure Strategy](#6-back-pressure-strategy)
7. [Search-While-Indexing Design](#7-search-while-indexing-design)
8. [Persistence Layer Design](#8-persistence-layer-design)
9. [Concurrency Safety Analysis](#9-concurrency-safety-analysis)

---

## 1. Module Dependency Table

The table below enumerates every import relationship between the eight top-level units of the project. "Imports" means the module on the left has a direct `import` or `from … import` statement referencing the module on the right. Stdlib imports are omitted.

| Module | Imports (project-internal) | Notes |
|---|---|---|
| `crawler/coordinator.py` | — | Self-contained. Imports `crawler.worker` lazily inside `start()` to avoid circular import. |
| `crawler/worker.py` | `crawler.coordinator` (WorkItem), `crawler.index` (PageRecord) | Lazy imports inside `_process()` to break the coordinator ↔ worker cycle. |
| `crawler/index.py` | — | Self-contained. No project-internal dependencies. |
| `crawler/search.py` | `crawler.index` (Index, PageRecord) | Depends on Index for snapshot reads. |
| `crawler/persistence.py` | `crawler.index` (Index, PageRecord) | Reads/writes PageRecord; accepts an Index instance. |
| `crawler/web.py` | `crawler.index` (Index, PageRecord), `crawler.search` (SearchEngine), `crawler.coordinator` (Coordinator, Config) | Orchestrates all domain objects inside the HTTP server. |
| `main.py` | `crawler.coordinator` (Config, Coordinator, VisitedSet), `crawler.index` (Index), `crawler.search` (SearchEngine), `crawler.persistence` (JsonlPersistence — conditional) | CLI entry point. Wires everything together. |
| `web_main.py` | `crawler.web` (run_server) | Thin entry point; delegates immediately to web module. |

### Dependency Graph (text)

```
main.py ──────────────────────────────────────────────────────────────┐
                                                                       │
web_main.py ──► crawler/web.py                                         │
                    │                                                  │
                    ├──► crawler/coordinator.py ◄──── crawler/worker.py│
                    │           (lazy import)                          │
                    ├──► crawler/index.py ◄───────────────────────────┤
                    │           ▲                                      │
                    └──► crawler/search.py                             │
                                                                       │
                    crawler/persistence.py ──► crawler/index.py ◄─────┘
```

**Key design decision:** `coordinator.py` and `worker.py` form a mutual-dependency pair. This is resolved by importing `Worker` lazily inside `Coordinator.start()` (a well-known Python idiom for circular-import avoidance). Similarly, `Worker._process()` imports `WorkItem` and `PageRecord` lazily.

---

## 2. Dataclass Definitions

All dataclasses use Python 3.11+ type annotations. The definitions below are the canonical, authoritative versions; every agent must use these exactly.

### 2.1 `PageRecord` — `crawler/index.py`

Represents a single fully-crawled and indexed web page.

```python
from dataclasses import dataclass
from datetime import datetime


@dataclass
class PageRecord:
    url:        str       # Absolute URL of this page (the key in the Index dict)
    origin_url: str       # The origin seed URL passed to /index that initiated this crawl
    depth:      int       # Hop-distance from origin_url (origin itself = 0)
    title:      str       # Content of the <title> tag; empty string if absent
    text:       str       # Visible body text extracted from selected HTML elements
    indexed_at: datetime  # UTC timestamp of when this record was inserted into the Index

    def to_dict(self) -> dict:
        """Serialize to a JSON-compatible dict. indexed_at is ISO-8601 string."""
        return {
            "url":        self.url,
            "origin_url": self.origin_url,
            "depth":      self.depth,
            "title":      self.title,
            "text":       self.text,
            "indexed_at": self.indexed_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "PageRecord":
        """Deserialize from a dict produced by to_dict(). Handles ISO-8601 string for indexed_at."""
        indexed_at = d.get("indexed_at")
        if isinstance(indexed_at, str):
            indexed_at = datetime.fromisoformat(indexed_at)
        return cls(
            url=d["url"],
            origin_url=d["origin_url"],
            depth=d["depth"],
            title=d.get("title", ""),
            text=d.get("text", ""),
            indexed_at=indexed_at,
        )
```

**Field invariants:**
- `url` is always an absolute HTTP/HTTPS URL with fragment stripped.
- `origin_url` propagates unchanged from the seed down to every descendant page in the same crawl job.
- `depth` is non-negative; the seed page is always 0.
- `text` may be empty if the page has no recognizable body elements.
- `indexed_at` is always timezone-aware UTC.

---

### 2.2 `WorkItem` — `crawler/coordinator.py`

A unit of work placed onto the bounded work queue.

```python
from dataclasses import dataclass


@dataclass
class WorkItem:
    url:    str  # Absolute URL to fetch next
    origin: str  # The origin_url for this crawl job (propagated from seed)
    depth:  int  # Depth at which url lives (seed = 0, its children = 1, …)
```

**Field invariants:**
- `url` must already be URL-normalized (fragments stripped, absolute).
- `origin` is constant for all WorkItems in a single crawl job.
- `depth` must be checked against `max_depth` before enqueueing children; children are depth + 1.

---

### 2.3 `ResultTriple` — `crawler/search.py`

A single ranked search result returned by `SearchEngine.search()`.

```python
from dataclasses import dataclass


@dataclass
class ResultTriple:
    url:        str  # The relevant page URL (was relevant_url in PRD)
    origin_url: str  # The origin_url from the /index call that discovered this page
    depth:      int  # Hop-distance of url from origin_url
    score:      int  # Relevancy score: 2 × title_hits + body_hits (per term, summed)
    title:      str = ""  # <title> content; included for display convenience

    def to_dict(self) -> dict:
        """Serialize for JSON API response. Key 'origin' (not 'origin_url') for API compat."""
        return {
            "url":    self.url,
            "origin": self.origin_url,
            "title":  self.title,
            "depth":  self.depth,
            "score":  self.score,
        }
```

**Sorting contract:** Results are always returned sorted by `(-score, depth)` — highest score first; ties broken by shallowest depth first.

---

### 2.4 `Config` — `crawler/coordinator.py`

Immutable configuration for a single `Coordinator` (crawl job).

```python
from dataclasses import dataclass


@dataclass
class Config:
    workers:   int   = 10     # Number of worker daemon threads to spawn
    queue_cap: int   = 500    # Maximum capacity of the bounded work queue
    max_rate:  float = 2.0    # Max requests per second per domain (0 = unlimited)
    persist:   bool  = False  # Whether to enable JSONL persistence on CLI run
    limit:     int   = 20     # Default maximum search results from SearchEngine
```

**Usage note:** `Config` is created once per crawl job and passed to `Coordinator.__init__`. It must not be mutated after the coordinator has started.

---

### 2.5 `CrawlStats` — `crawler/coordinator.py`

Mutable live statistics for a running crawl. All fields are mutated only while `_stats_lock` is held.

```python
from dataclasses import dataclass


@dataclass
class CrawlStats:
    processed: int = 0  # Number of pages successfully fetched and indexed
    errors:    int = 0  # Number of fetch/parse failures (HTTP errors, timeouts, etc.)
    queued:    int = 0  # Cumulative number of URLs ever placed on the work queue
```

**Note:** `queued` is a monotonically-increasing counter, not the current queue depth. Current queue depth is obtained from `queue.Queue.qsize()`.

---

## 3. Public Interface Signatures

The following are the complete, canonical public interface signatures for every class. Bodies are omitted. Downstream agents implement these signatures exactly — no additions, no renames, no type-signature changes without Architect approval.

### 3.1 `VisitedSet` — `crawler/coordinator.py`

Thread-safe set of all URLs ever enqueued. Prevents re-crawling.

```python
import threading


class VisitedSet:
    def __init__(self) -> None:
        self._lock: threading.Lock
        self._visited: set[str]

    def add(self, url: str) -> bool:
        """Atomically add url to the set.

        Returns True if url was newly added (caller should enqueue it).
        Returns False if url was already present (caller must skip it).
        The check-and-add is atomic under self._lock; no TOCTOU race is possible.
        """
        ...

    def __contains__(self, url: str) -> bool:
        """Return True if url has been visited. Thread-safe."""
        ...

    def __len__(self) -> int:
        """Return the current cardinality of the visited set. Thread-safe."""
        ...

    def snapshot(self) -> set[str]:
        """Return a shallow copy of the visited set. Safe to iterate without holding the lock."""
        ...
```

---

### 3.2 `RateLimiter` — `crawler/coordinator.py`

Per-domain token-bucket style rate limiter shared across all Worker threads.

```python
import threading


class RateLimiter:
    def __init__(self, rate: float) -> None:
        """
        Args:
            rate: Maximum requests per second per domain. 0 or negative means unlimited.
        """
        self._rate: float
        self._lock: threading.Lock
        self._last: dict[str, float]  # domain -> monotonic timestamp of last allowed request

    def wait(self, domain: str) -> None:
        """Block the calling thread (if necessary) to enforce the per-domain rate.

        Calculates the minimum sleep required so that the interval since the last
        request to `domain` is at least 1/rate seconds. Updates _last[domain]
        under the lock so concurrent workers targeting the same domain do not
        race. The actual sleep (if any) happens outside the lock to avoid
        blocking other workers waiting on different domains.
        """
        ...
```

---

### 3.3 `Coordinator` — `crawler/coordinator.py`

Orchestrates the worker pool, work queue, and shared statistics for a single crawl job.

```python
import queue
import threading
from typing import Callable, Optional

from crawler.coordinator import Config, CrawlStats, RateLimiter, VisitedSet, WorkItem
from crawler.index import Index


class Coordinator:
    def __init__(
        self,
        config: Config,
        index: Index,
        visited: Optional[VisitedSet] = None,
        on_log: Optional[Callable[[str], None]] = None,
    ) -> None:
        """
        Args:
            config:   Immutable job configuration (workers, queue_cap, max_rate, …).
            index:    Shared Index instance. Workers call index.put() on every successful fetch.
            visited:  Pre-populated VisitedSet for resumable crawls; new set created if None.
            on_log:   Optional callback invoked on each log message (used by web dashboard for
                      live log streaming). Called from arbitrary worker threads — must be thread-safe.
        """
        self.config: Config
        self.index: Index
        self._on_log: Optional[Callable[[str], None]]
        self._queue: queue.Queue[Optional[WorkItem]]
        self._visited: VisitedSet
        self._stats: CrawlStats
        self._stats_lock: threading.Lock
        self._stop_event: threading.Event
        self._workers: list[threading.Thread]
        self._active_workers: int
        self._active_lock: threading.Lock
        self._rate_limiter: RateLimiter

    def start(self, seeds: list[str], depth: int) -> None:
        """Seed the work queue and spawn the worker thread pool.

        Each seed URL is added to visited (if not already present) and enqueued
        as a WorkItem at depth=0. Then `config.workers` daemon threads are started,
        each running a Worker instance.

        Args:
            seeds: One or more absolute seed URLs.
            depth: Maximum crawl depth. Pages at this depth are indexed but their
                   outbound links are NOT enqueued.
        """
        ...

    def stop(self) -> None:
        """Signal all workers to stop and drain the queue.

        Sets stop_event. Drains remaining items from the queue so that workers
        blocked on queue.get() can wake and check stop_event, and so that any
        thread blocked on queue.put() (back-pressure) can also unblock.
        """
        ...

    def enqueue(self, item: WorkItem) -> bool:
        """Attempt to place item onto the work queue.

        Blocks up to 1 second if the queue is full (back-pressure). Returns False
        if stop_event is set or the queue remains full after the timeout.

        Returns:
            True  — item was successfully enqueued.
            False — crawl is stopping, or queue is saturated.
        """
        ...

    def worker_done(self) -> None:
        """Called by a Worker when its run() loop exits. Decrements _active_workers."""
        ...

    def is_stopped(self) -> bool:
        """Return True if stop_event has been set."""
        ...

    def is_finished(self) -> bool:
        """Return True if the crawl has naturally completed or been stopped.

        Natural completion: stop_event not set AND active_workers == 0 AND queue empty.
        Forced stop: stop_event is set.
        """
        ...

    def queue_size(self) -> int:
        """Return the approximate number of items currently in the work queue."""
        ...

    def active_workers(self) -> int:
        """Return the number of worker threads that have not yet called worker_done()."""
        ...

    def get_stats(self) -> dict:
        """Return a snapshot dict of current crawl statistics.

        Keys: processed, errors, queued, queue_size, active_workers, visited.
        All numeric values are read under _stats_lock for consistency.
        """
        ...

    def inc_processed(self) -> None:
        """Increment processed counter by 1 under _stats_lock. Called by Worker on success."""
        ...

    def inc_errors(self) -> None:
        """Increment errors counter by 1 under _stats_lock. Called by Worker on failure."""
        ...

    def _inc_queued(self) -> None:
        """Increment queued counter by 1 under _stats_lock. Internal — called by enqueue/start."""
        ...

    def _log(self, msg: str) -> None:
        """Log to Python logging and optionally invoke on_log callback."""
        ...
```

---

### 3.4 `Worker` — `crawler/worker.py`

A single worker thread: dequeues WorkItems, fetches URLs, parses HTML, and enqueues child links.

```python
import threading
from typing import Callable, Optional

from crawler.coordinator import Coordinator, RateLimiter, VisitedSet, WorkItem
from crawler.index import Index


class Worker:
    def __init__(
        self,
        worker_id: int,
        work_queue,                              # queue.Queue[Optional[WorkItem]]
        visited: VisitedSet,
        index: Index,
        stats,                                   # CrawlStats (passed by reference)
        stats_lock: threading.Lock,
        stop_event: threading.Event,
        coordinator: Coordinator,
        max_depth: int,
        rate_limiter: RateLimiter,
        on_log: Optional[Callable[[str], None]] = None,
    ) -> None:
        """
        Args:
            worker_id:    Integer identifier (0-based) for log prefixing.
            work_queue:   Shared bounded queue to dequeue WorkItems from.
            visited:      Shared VisitedSet for deduplication.
            index:        Shared Index to write PageRecords into.
            stats:        Shared CrawlStats dataclass (mutated via coordinator methods).
            stats_lock:   Lock protecting stats (passed through; Workers use coordinator.inc_*).
            stop_event:   Coordinator's Event; workers check this each loop iteration.
            coordinator:  Back-reference for enqueue(), inc_processed(), inc_errors(), worker_done().
            max_depth:    Maximum depth; children at item.depth == max_depth are NOT enqueued.
            rate_limiter: Shared RateLimiter; worker calls wait(domain) before each fetch.
            on_log:       Optional log callback forwarded from Coordinator.
        """
        ...

    def run(self) -> None:
        """Main thread entry point. Loop: get item → _process → task_done. Calls worker_done() on exit.

        Blocks on queue.get(timeout=2.0) to allow periodic stop_event checks.
        Any unhandled exception in _process is caught, logged, and counted as an error.
        """
        ...

    def _process(self, item: WorkItem) -> None:
        """Fetch, parse, index, and enqueue children for a single WorkItem.

        Steps:
          1. Extract domain from item.url; call rate_limiter.wait(domain).
          2. Fetch with urllib.request (User-Agent header set, timeout=10s).
          3. Validate: status 2xx and Content-Type contains 'text/html'.
          4. Read up to 1 MB of response body.
          5. Decode UTF-8 (errors='replace'); feed to LinkParser.
          6. Construct PageRecord and call index.put(record).
          7. Call coordinator.inc_processed().
          8. If item.depth < max_depth: for each unique child link, if visited.add(link)
             is True, enqueue a new WorkItem(url=link, origin=item.origin, depth=item.depth+1).
        """
        ...

    def _log(self, msg: str) -> None:
        """Prefix msg with [W{worker_id}] and log; invoke on_log callback if set."""
        ...
```

**`LinkParser`** (internal helper class, not part of public API, but documented for completeness):

```python
from html.parser import HTMLParser


class LinkParser(HTMLParser):
    """Stdlib HTMLParser subclass that extracts links, title, and visible text."""

    def __init__(self, base_url: str) -> None:
        """
        Args:
            base_url: The page URL, used by urljoin() to resolve relative hrefs.
        """
        ...

    # Populated after feed():
    links: list[str]   # Absolute, defragmented HTTP/HTTPS URLs found in <a href>
    title: str         # Content of <title> tag
    # text accessible via property

    @property
    def text(self) -> str:
        """Visible text from body, p, div, span, h1–h6, li, td, article elements."""
        ...
```

---

### 3.5 `Index` — `crawler/index.py`

Thread-safe in-memory store mapping URL → PageRecord.

```python
import threading
from crawler.index import PageRecord


class Index:
    def __init__(self) -> None:
        self._lock: threading.RLock   # Reentrant lock; allows recursive acquisition by same thread
        self._data: dict[str, PageRecord]

    def put(self, record: PageRecord) -> None:
        """Insert or overwrite the record for record.url. Acquires _lock for the dict write."""
        ...

    def get(self, url: str) -> PageRecord | None:
        """Return the PageRecord for url, or None if not found. Thread-safe."""
        ...

    def all(self) -> list[PageRecord]:
        """Return a snapshot list of all PageRecord values.

        Acquires _lock only long enough to copy dict values into a new list.
        The returned list is safe to iterate outside the lock — this is the
        snapshot-isolation primitive used by SearchEngine.
        """
        ...

    def __len__(self) -> int:
        """Return the number of indexed pages. Thread-safe."""
        ...

    def clear(self) -> None:
        """Remove all records. Used in tests and on fresh server start."""
        ...
```

**`threading.RLock` rationale:** An RLock (reentrant lock) is used instead of a plain Lock because `clear()` may be called from test code that already holds the lock in some scenarios, and RLock is strictly safer in a complex multi-threaded context where the same thread might re-enter. In normal production operation the distinction is irrelevant, but the RLock never deadlocks on re-entry.

---

### 3.6 `SearchEngine` — `crawler/search.py`

Scores and ranks pages from the shared Index against a free-text query.

```python
from crawler.index import Index, PageRecord
from crawler.search import ResultTriple


class SearchEngine:
    def __init__(self, index: Index, limit: int = 20) -> None:
        """
        Args:
            index: The shared Index (same instance used by all Workers).
            limit: Maximum number of results to return from search().
        """
        self._index: Index
        self._limit: int

    def search(self, query: str) -> list[ResultTriple]:
        """Search the index for query and return up to _limit ranked results.

        Algorithm:
          1. Tokenize query: lower-case split on whitespace; skip empty tokens.
          2. Call self._index.all() to obtain a snapshot list (lock held only briefly).
          3. Score each PageRecord via _score(record, terms); discard score == 0.
          4. Sort: primary key = -score (descending), secondary key = depth (ascending).
          5. Return the first _limit entries.

        This method never holds the Index lock during scoring — all scoring is done
        on the snapshot copy, so workers can continue indexing concurrently.
        """
        ...

    def _score(self, record: PageRecord, terms: list[str]) -> int:
        """Compute relevancy score for a single record against tokenized terms.

        Formula: sum over all terms of (2 * title.count(term) + body.count(term))
        Comparison is case-insensitive (both record fields are lowered before counting).

        Returns 0 if no term appears anywhere in the page.
        """
        ...
```

---

### 3.7 `PDataWriter` — `crawler/persistence.py`

Appends word-frequency records to the flat `data/storage/p.data` file.

```python
import threading
from crawler.index import PageRecord


class PDataWriter:
    def __init__(self, path: str = "data/storage/p.data") -> None:
        """
        Opens (or creates) path in append mode with line-buffering.
        Creates parent directories if absent.

        Args:
            path: Filesystem path to the p.data file.
        """
        self._path: Path
        self._lock: threading.Lock
        self._file  # open file handle, append mode, line-buffered

    def write(self, record: PageRecord) -> None:
        """Compute word frequencies from record.title + record.text and append lines.

        Each line: {word}\\t{url}\\t{origin_url}\\t{depth}\\t{frequency}\\n
        Words are lower-cased and stripped of punctuation before counting.
        All lines for a single record are written atomically under _lock.
        """
        ...

    def close(self) -> None:
        """Flush and close the file handle under _lock."""
        ...
```

---

### 3.8 `JsonlPersistence` — `crawler/persistence.py`

Full-record JSONL archive enabling crawl resumability.

```python
import threading
from crawler.index import Index, PageRecord
from crawler.coordinator import VisitedSet


class JsonlPersistence:
    def __init__(self, path: str = "index.jsonl") -> None:
        """
        Opens (or creates) path in append mode with line-buffering.

        Args:
            path: Filesystem path to the JSONL file.
        """
        self._path: Path
        self._lock: threading.Lock
        self._file  # open file handle, append mode, line-buffered

    def write(self, record: PageRecord) -> None:
        """Serialize record via PageRecord.to_dict(), encode as JSON, append one line.

        Line format: {JSON object}\\n
        Write is serialized under _lock for thread safety.
        """
        ...

    def load(self, index: Index, visited_set: VisitedSet | None) -> int:
        """Read existing JSONL lines and populate index and visited_set.

        Opens path in read mode (separate from the append handle).
        Skips blank lines and lines that fail JSON/PageRecord deserialization.
        If visited_set is not None, calls visited_set.add(record.url) for each record.

        Returns:
            Number of records successfully loaded.
        """
        ...

    def close(self) -> None:
        """Flush and close the file handle under _lock."""
        ...
```

---

### 3.9 HTTP Handler — `crawler/web.py`

The HTTP request handler is a dynamically-constructed subclass of `BaseHTTPRequestHandler` created by the `make_handler()` factory. The factory pattern avoids global state injection through subclassing.

```python
from http.server import BaseHTTPRequestHandler
from urllib.parse import ParseResult, parse_qs


class Handler(BaseHTTPRequestHandler):
    """
    Created by make_handler(). Closes over module-level _shared_index,
    _search_engine, and _job_registry singletons.
    """

    def log_message(self, fmt: str, *args) -> None:
        """Override to suppress the default per-request stdout log lines."""
        ...

    # ------------------------------------------------------------------ #
    # Public dispatch methods                                              #
    # ------------------------------------------------------------------ #

    def do_GET(self) -> None:
        """Route GET requests.

        Routes (checked in order):
          /  or  /crawler.html      → _static("crawler.html")
          /status.html              → _static("status.html")
          /search.html              → _static("search.html")
          /*.css  or  /*.js         → _static(filename)
          /api/jobs                 → JSON list of all jobs
          /api/job/{job_id}         → _job_detail(jid, cursor)
          /api/search               → _search_handler(qs)
          /search                   → _search_handler(qs)   (alt endpoint)
          <anything else>           → 404
        """
        ...

    def do_POST(self) -> None:
        """Route POST requests.

        Routes:
          /api/start                → parse body JSON, create job, return job_id
          /api/stop/{job_id}        → stop the named job
          <anything else>           → 404
        """
        ...

    # ------------------------------------------------------------------ #
    # Private helper methods                                               #
    # ------------------------------------------------------------------ #

    def _job_detail(self, jid: str, cursor: int) -> None:
        """Fetch job by jid; respond with status, live stats, and new log entries since cursor.

        Response JSON shape:
            {id, status, stats: {processed, errors, queued, queue_size, active_workers, visited},
             queue_size, new_logs: [str, …], log_cursor: int}
        Returns 404 if jid is unknown.
        """
        ...

    def _static(self, filename: str) -> None:
        """Serve a file from the public/ directory.

        Resolves PUBLIC_DIR / filename; returns 404 if not found.
        Sets Content-Type based on file extension: .html, .css, .js.
        """
        ...

    def _json(self, obj: dict) -> None:
        """Serialize obj to JSON bytes and send with Content-Type: application/json, status 200."""
        ...

    def _send(self, code: int, body: bytes, ct: str) -> None:
        """Low-level response writer. Sets Content-Length and Access-Control-Allow-Origin: *."""
        ...
```

**Supporting module-level classes in `web.py`:**

```python
import threading
from collections import deque
from datetime import datetime, timezone
from typing import Optional

from crawler.coordinator import Config, Coordinator
from crawler.index import Index


class CrawlJob:
    """Wrapper around one Coordinator instance. Created by JobRegistry."""

    def __init__(
        self,
        job_id: str,
        seeds: list[str],
        depth: int,
        workers: int,
        rate: float,
        queue_cap: int,
        index: Index,
    ) -> None:
        self.job_id: str
        self.seeds: list[str]
        self.depth: int
        self.workers_count: int
        self.status: str          # "running" | "completed" | "interrupted"
        self.start_ts: str        # ISO-8601 UTC string
        self.coordinator: Coordinator
        self._logs: deque         # deque(maxlen=1000) of formatted log strings
        self._logs_lock: threading.Lock

    def stop(self) -> None:
        """Call coordinator.stop(), set status to 'interrupted', append log entry."""
        ...

    def get_logs_since(self, cursor: int) -> tuple[list[str], int]:
        """Return (new_logs, new_cursor) where new_logs = logs[cursor:]."""
        ...

    def to_dict(self) -> dict:
        """Serialize job metadata: {id, seeds, depth, workers, status, start_ts}."""
        ...

    def _add_log(self, msg: str) -> None:
        """on_log callback. Prepend [HH:MM:SS] timestamp; append to _logs under _logs_lock."""
        ...

    def _watch(self) -> None:
        """Daemon thread: polls coordinator.is_finished(); sets status='completed' when done."""
        ...


class JobRegistry:
    """Thread-safe registry of all CrawlJob instances in this process."""

    def __init__(self) -> None:
        self._lock: threading.Lock
        self._jobs: dict[str, CrawlJob]
        self._counter: int

    def create(
        self,
        seeds: list[str],
        depth: int,
        workers: int,
        rate: float,
        queue_cap: int,
        index: Index,
    ) -> CrawlJob:
        """Allocate next job_id (str of incrementing int), create CrawlJob, register, return."""
        ...

    def get(self, job_id: str) -> Optional[CrawlJob]:
        """Return CrawlJob by id, or None."""
        ...

    def all(self) -> list[CrawlJob]:
        """Return a snapshot list of all registered jobs."""
        ...


def make_handler() -> type:
    """Factory function that closes over module-level singletons and returns the Handler class."""
    ...


def run_server(host: str = "0.0.0.0", port: int = 8080) -> None:
    """Construct the HTTPServer with make_handler(), call serve_forever()."""
    ...
```

---

## 4. Threading Model Diagram

```
┌───────────────────────────────────────────────────────────────────────┐
│  Main Thread (CLI: main.py) or Server Thread (web_main.py → web.py)  │
│                                                                       │
│  Coordinator.__init__()   →  creates bounded Queue(maxsize=M)         │
│  Coordinator.start()      →  seeds Queue with WorkItem(seed, 0)       │
│                              spawns N daemon Worker threads            │
└────────────────────────────┬──────────────────────────────────────────┘
                             │ spawns N threads
             ┌───────────────▼────────────────────┐
             │         Worker Pool                 │
             │  Thread-0   Thread-1 … Thread-N-1  │
             │  (daemon=True, name="worker-{i}")   │
             └───────────────┬────────────────────┘
                             │
                   ┌─────────▼──────────┐
                   │  Work Queue        │   queue.Queue(maxsize=M)
                   │  (bounded FIFO)    │◄─── put(block=True) = back-pressure
                   └─────────┬──────────┘
                             │ get(timeout=2.0)
                   ┌─────────▼──────────┐
                   │  Worker._process() │
                   │  per item:         │
                   │  1. RateLimiter    │   threading.Lock + dict[domain→float]
                   │     .wait(domain)  │   (sleep outside lock)
                   │  2. urllib.request │   I/O (no GIL hold during network wait)
                   │  3. LinkParser     │   CPU-bound HTML parsing (brief GIL hold)
                   │  4. Index.put()    │   RLock (brief dict insert)
                   │  5. enqueue()      │   Queue.put(block=True, timeout=1.0)
                   └─────────┬──────────┘
                             │ put (with RLock)
                   ┌─────────▼──────────┐
                   │  Shared Index      │   threading.RLock
                   │  dict[url →        │   Writers: put() holds lock for dict insert only
                   │    PageRecord]     │   Readers: all() holds lock for list() copy only
                   └─────────┬──────────┘
                             │ all() → snapshot list (no lock held during scoring)
                   ┌─────────▼──────────┐
                   │  SearchEngine      │   No own lock; relies on Index.all() snapshot
                   │  .search(query)    │   Scoring runs entirely outside any lock
                   └────────────────────┘

  Coordinator stats fields (_stats.processed/errors/queued):
      mutated only under _stats_lock (threading.Lock)
      read via get_stats() which also acquires _stats_lock

  VisitedSet:
      threading.Lock — check-and-add is atomic (prevents duplicate enqueues)

  Web server (web_main.py):
      HTTPServer runs in main thread (serve_forever).
      Each HTTP request is dispatched synchronously in the server thread.
      JobRegistry is protected by its own threading.Lock.
      CrawlJob._logs deque is protected by _logs_lock (threading.Lock).
      Multiple CrawlJobs share _shared_index; each has its own Coordinator+Workers.

  Job watcher thread (one per CrawlJob):
      daemon=True; polls coordinator.is_finished() with time.sleep(0.5).
      Sets job.status = "completed" when finished. No shared state beyond job itself.
```

### GIL Implications

Python's Global Interpreter Lock (GIL) means only one thread executes Python bytecode at a time. However, network I/O (`urllib.request.urlopen`) releases the GIL for the duration of the blocking call, so N worker threads genuinely overlap on network wait time. CPU-bound operations (HTML parsing, dict lookups) are serialized by the GIL. The explicit locks (`threading.Lock`, `threading.RLock`) guard logical atomicity (check-then-act sequences) that the GIL alone cannot guarantee.

---

## 5. REST API Endpoint Table

The web server (`crawler/web.py`) exposes the following endpoints. All JSON request bodies must use `Content-Type: application/json`. All JSON responses use `Content-Type: application/json` and include `Access-Control-Allow-Origin: *`.

| Method | Path | Description | Request JSON | Response JSON |
|---|---|---|---|---|
| `POST` | `/api/start` | Start a new crawl job. Creates a `CrawlJob`, starts its `Coordinator`, returns the job ID. | `{"seeds": ["https://…"], "depth": 3, "workers": 10, "rate": 2.0, "queue_cap": 500}` | `{"status": "started", "job_id": "1"}` |
| `POST` | `/api/stop/{job_id}` | Stop a running job. Calls `job.stop()` which sets stop_event and drains the queue. | _(empty body)_ | `{"status": "stopping"}` |
| `GET` | `/api/jobs` | List all registered jobs (running and completed). | — | `{"jobs": [{"id":"1","seeds":[…],"depth":3,"workers":10,"status":"running","start_ts":"…"}]}` |
| `GET` | `/api/job/{job_id}` | Fetch live detail for one job including stats and new log lines since `last_log_idx`. | Query param: `?last_log_idx=0` | `{"id":"1","status":"running","stats":{"processed":42,"errors":1,"queued":150,"queue_size":30,"active_workers":10,"visited":85},"queue_size":30,"new_logs":["[12:01:00] …"],"log_cursor":5}` |
| `GET` | `/api/search` | Search the shared index with a keyword query. | Query param: `?q=python+web` | `{"results":[{"url":"…","origin":"…","title":"…","depth":1,"score":7}]}` |
| `GET` | `/search` | Alternate search endpoint (same backend, different key names for UI compatibility). | Query param: `?query=python+web&sortBy=relevance` | `{"results":[{"url":"…","origin":"…","title":"…","depth":1,"score":7}]}` |

### Static File Routes (GET)

| Path | Served File | Content-Type |
|---|---|---|
| `/` or `/crawler.html` | `public/crawler.html` | `text/html; charset=utf-8` |
| `/status.html` | `public/status.html` | `text/html; charset=utf-8` |
| `/search.html` | `public/search.html` | `text/html; charset=utf-8` |
| `/style.css` | `public/style.css` | `text/css; charset=utf-8` |
| `/*.js` | `public/{filename}.js` | `application/javascript; charset=utf-8` |

### Error Responses

| Condition | HTTP Status | Body |
|---|---|---|
| Unknown `job_id` on stop or detail | `404` | `Not Found` (plain text) |
| Malformed JSON body on `/api/start` | `400` | `Bad JSON` (plain text) |
| Static file not found | `404` | `Not Found` (plain text) |
| Unrecognized path | `404` | `Not Found` (plain text) |

---

## 6. Back-Pressure Strategy

### Overview

Back-pressure is the system's ability to slow down URL production when URL consumption cannot keep pace. Without it, an unbounded queue would grow until memory is exhausted, and target web servers could be overwhelmed. Two complementary mechanisms are implemented.

### Mechanism 1 — Bounded Work Queue

```
queue.Queue(maxsize=config.queue_cap)   # default maxsize = 500
```

`Coordinator.enqueue()` calls `queue.put(block=True, timeout=1.0)`. When the queue contains `maxsize` items, `put()` blocks the calling Worker thread for up to one second. If the queue is still full after the timeout, `enqueue()` returns `False` and the child URL is silently dropped for this crawl pass (it would have been deduplicated anyway if another path reaches it later).

**Effect:** Workers that have parsed a page and are trying to enqueue child URLs are naturally throttled. They stall on the full queue, reducing the rate at which they dequeue new items (because a stalled worker is not consuming), which creates a self-regulating feedback loop.

**Why this is safe:** `queue.Queue` is thread-safe. The `maxsize` bound prevents unbounded memory growth. The 1-second timeout prevents infinite blocking: if the crawler is stopping (`stop_event` is set) and the queue never drains, the worker will time out, check `stop_event`, and exit cleanly.

### Mechanism 2 — Per-Domain Rate Limiter

```python
RateLimiter(rate=config.max_rate)   # default 2.0 req/sec per domain
```

Before every HTTP request, `Worker._process()` calls `rate_limiter.wait(domain)`. `RateLimiter.wait()`:

1. Acquires `_lock`.
2. Reads `last = _last.get(domain, 0.0)` (last request timestamp for this domain).
3. Computes `sleep_for = max(0, 1/rate - (now - last))`.
4. Writes `_last[domain] = now + sleep_for` (reserves the next slot).
5. Releases `_lock`.
6. Calls `time.sleep(sleep_for)` **outside the lock**.

**Why outside the lock:** If `sleep()` were called inside the lock, all workers targeting any domain would be serialized through the single lock for the duration of the sleep. By recording the next-allowed timestamp inside the lock and sleeping outside it, the lock is held for only microseconds. Other workers targeting different domains proceed immediately.

**Why this prevents overwhelming target servers:** Each domain gets at most `max_rate` requests per second regardless of how many workers are targeting it. With 10 workers all hitting `example.com` and `rate=2.0`, they each queue up politely — the effective rate to `example.com` is bounded at 2 req/sec, not 10.

### Combined Effect

The two mechanisms operate at different granularities:
- The bounded queue caps total in-flight work across **all** domains.
- The rate limiter caps throughput to each **individual** domain.

Together they ensure: (a) the crawler never accumulates an unbounded backlog, and (b) no single server is hit faster than `max_rate` times per second.

---

## 7. Search-While-Indexing Design

### The Challenge

The shared `Index` is concurrently written by up to N Worker threads and read by the search path (HTTP handler or CLI). Naive solutions either serialize search with writes (hurting crawler throughput) or allow data races.

### The Snapshot-Isolation Approach

```
Index._data: dict[str, PageRecord]    protected by threading.RLock
```

**Write path (Worker thread):**
```python
# In Index.put():
with self._lock:               # RLock acquired
    self._data[record.url] = record   # single dict assignment — O(1), very fast
# Lock released immediately
```

**Read path (Search thread):**
```python
# Step 1: obtain snapshot (Index.all())
with self._lock:               # RLock acquired
    snapshot = list(self._data.values())   # copies references, not objects — O(N), fast
# Lock released

# Step 2: score each record (SearchEngine.search())
for record in snapshot:        # NO lock held during scoring
    score = _score(record, terms)
    ...
```

### Why This Minimizes Contention

1. **Lock hold time is minimal for both paths.** Writers hold the RLock for a single dict insert (~microseconds). Readers hold it only for `list(dict.values())` (a shallow copy of references, ~microseconds per record). Neither path holds the lock during I/O, network calls, or CPU-bound scoring.

2. **Scoring is lock-free.** The `snapshot` list contains Python object references to `PageRecord` instances. Once a `PageRecord` is inserted into `_data`, it is never mutated (it is replaced wholesale by a new `put()` call if the same URL is re-indexed). Therefore reading `record.title` and `record.text` from the snapshot is safe without any lock.

3. **Snapshot semantics.** A search at time *t* returns all pages whose `put()` had released the RLock before `all()` acquired it. Pages being inserted concurrently with `all()` may or may not appear — this is acceptable eventual consistency for a live-crawl scenario.

4. **No starvation.** Neither writers nor readers can starve each other. Python's `threading.RLock` uses a FIFO-like fairness policy, and since lock hold times are tiny for both parties, they alternate freely.

### Production-Grade Alternatives (Documented in PRD §9)

For larger scale, three superior approaches exist:

- **Copy-on-Write dict:** Writers create a new dict with the addition, then atomically swap a reference. Readers always see an immutable snapshot with zero contention.
- **Append-only log + compaction:** Workers write to a WAL; a background thread merges into the main index. Search fans across WAL tail + main index.
- **Segment-based (Lucene-style):** Each batch of writes creates an immutable segment; periodic merges reduce segment count. Search fans across all segments.

The current approach is correct and efficient for the stated scale target (hundreds of thousands of pages on a single machine) and requires no external dependencies.

---

## 8. Persistence Layer Design

Two persistence mechanisms are provided, serving different purposes.

### 8.1 Word-Frequency File — `data/storage/p.data`

**Purpose:** Pre-computed inverted-index-lite for use by the web dashboard's search functionality without requiring the full in-memory `Index`.

**Format:** Plain-text tab-separated values, one line per (word, page) pair, UTF-8 encoded, line-buffered writes:

```
{word}\t{url}\t{origin_url}\t{depth}\t{frequency}\n
```

**Example:**
```
python	https://docs.python.org/3/	https://docs.python.org/	0	42
crawler	https://docs.python.org/3/	https://docs.python.org/	0	7
```

**Write semantics:** `PDataWriter.write(record)` tokenizes `title + " " + text`, lower-cases, strips punctuation, counts word frequencies, then writes all lines for the record atomically under `_lock`. The file is opened in **append** mode (`"a"`), so multiple crawl runs accumulate data (not idempotent — a full reset requires deleting the file).

**Usage:** The web dashboard search can use this file for keyword lookups without holding the in-memory `Index`. It is not used by the primary `SearchEngine` class (which reads from the live in-memory `Index`).

**Scale considerations:** At 500,000 pages with average 200 unique words each, the file would be approximately 5–10 GB. For the current project scale (tens of thousands of pages) this is acceptable. At larger scale, a real inverted index (e.g., SQLite FTS5) would be appropriate.

---

### 8.2 JSONL Record Archive — `index.jsonl`

**Purpose:** Full-fidelity `PageRecord` archive enabling crawl resumability across process restarts.

**Format:** JSON Lines (JSONL) — one JSON object per line, UTF-8 encoded, line-buffered writes:

```json
{"url": "https://example.com/", "origin_url": "https://example.com/", "depth": 0, "title": "Example Domain", "text": "Example Domain This domain is for use…", "indexed_at": "2026-04-17T10:30:00.123456+00:00"}
```

**Write semantics:** `JsonlPersistence.write(record)` serializes via `PageRecord.to_dict()` then appends one line under `_lock`. The file is opened in append mode (`"a"`) so existing data is preserved.

**Load semantics (resumability):** `JsonlPersistence.load(index, visited_set)`:
1. Opens the file in read-only mode (separate handle from the append handle).
2. Iterates lines; skips blank lines and JSON/deserialization errors (corrupt line tolerance).
3. Calls `index.put(record)` and `visited_set.add(record.url)` for each valid record.
4. Returns the count of successfully loaded records.

**Resumability flow in `main.py`:**
```
start → load(index, visited) → "Resumed: loaded N pages"
      → coordinator.start(seeds, depth)
      → workers skip already-visited URLs (visited set pre-populated)
      → crawl continues from where it left off
```

**Activation:** Only enabled via `--persist` CLI flag. The web dashboard does not use JSONL persistence (jobs are ephemeral in the web server process).

**Idempotency note:** If the same URL is loaded multiple times (e.g., after a crash mid-write producing a duplicate line), `index.put()` overwrites the previous entry with the same URL key — harmless. `visited_set.add()` on a duplicate simply returns `False`.

---

## 9. Concurrency Safety Analysis

This section enumerates every shared mutable data structure in the system, states the synchronization primitive used to protect it, and explains why that choice is correct and sufficient.

### 9.1 `VisitedSet._visited` — `set[str]`

| Property | Value |
|---|---|
| Primitive | `threading.Lock` |
| Held by | `add()`, `__contains__()`, `__len__()`, `snapshot()` |
| Critical section size | Single set operation |

**Why correct:** The most important operation is `add()` — a check-and-add that must be atomic. Without the lock, two workers could both read "URL not in set" simultaneously and both enqueue the same URL (TOCTOU race). The `Lock` makes the check-and-add a single atomic unit. All other operations on `_visited` also hold the lock to prevent reads from observing a partially-modified set.

**Why `Lock` not `RLock`:** `VisitedSet` methods are never re-entered from the same thread in normal use. `Lock` is slightly more efficient and the re-entrancy of `RLock` would mask programming errors.

---

### 9.2 `Index._data` — `dict[str, PageRecord]`

| Property | Value |
|---|---|
| Primitive | `threading.RLock` |
| Held by | `put()`, `get()`, `all()`, `__len__()`, `clear()` |
| Critical section size | Single dict operation (put/get) or `list(values())` copy |

**Why correct:** `dict` in CPython is not thread-safe for concurrent modification. Without the lock, a Worker calling `put()` (which may trigger dict resize/rehash) concurrently with a reader calling `all()` could produce undefined behavior. The RLock serializes all accesses to `_data`.

**Why `RLock`:** Allows a single thread to acquire the lock multiple times without deadlock. This is relevant if, for example, a test calls `clear()` from a context that already holds the lock. In production code paths the RLock and Lock behave identically, but the RLock is strictly safer.

**Snapshot pattern:** `all()` copies `_data.values()` into a new `list` while holding the RLock, then returns the list. Callers receive a list of `PageRecord` references; `PageRecord` objects are never mutated after insertion (they are replaced atomically via `put()`), so the snapshot is safe to read outside the lock.

---

### 9.3 `CrawlStats` fields — `processed`, `errors`, `queued` (all `int`)

| Property | Value |
|---|---|
| Primitive | `threading.Lock` (`Coordinator._stats_lock`) |
| Held by | `inc_processed()`, `inc_errors()`, `_inc_queued()`, `get_stats()` |
| Critical section size | Single integer increment |

**Why correct:** Integer increment in Python (`x += 1`) is a read-modify-write operation that is NOT atomic at the bytecode level (it compiles to `LOAD_FAST`, `LOAD_CONST`, `BINARY_OP`, `STORE_FAST`). The GIL does not guarantee atomicity across these bytecodes if a thread switch occurs between them. The `_stats_lock` makes each increment atomic.

**Why a separate lock from the Index RLock:** Stats and the index are independent data structures. Using the same lock would create unnecessary contention — workers updating stats would block search readers from copying the index (and vice versa).

---

### 9.4 `Work Queue` — `queue.Queue[WorkItem]`

| Property | Value |
|---|---|
| Primitive | `queue.Queue` (internally uses `threading.Condition`) |
| Held by | All callers of `put()`, `get()`, `task_done()`, `qsize()`, `empty()` |
| Critical section size | Managed entirely by `queue.Queue` internals |

**Why correct:** `queue.Queue` is explicitly documented as thread-safe for all operations. It uses an internal `threading.Condition` that wraps a `threading.Lock` to synchronize producers and consumers, and to implement blocking `put()` (back-pressure) and blocking `get()` (consumer wait).

**Why no additional lock is needed:** All access to the queue goes through the `queue.Queue` API, which provides its own synchronization. The Coordinator never accesses the internal deque directly.

---

### 9.5 `RateLimiter._last` — `dict[str, float]`

| Property | Value |
|---|---|
| Primitive | `threading.Lock` (`RateLimiter._lock`) |
| Held by | `wait()` — only during the read-compute-write on `_last[domain]` |
| Critical section size | One dict read + one dict write |

**Why correct:** Two workers targeting the same domain must not both read `_last[domain]`, both compute the same `sleep_for`, and both sleep for the same duration (which would defeat the rate limiter — both would wake at the same time and issue simultaneous requests). The `_lock` makes the read-compute-write atomic: the first worker reads the old timestamp, computes `sleep_for`, and writes the reserved next-allowed timestamp; the second worker reads the already-advanced timestamp and computes its own (later) sleep duration.

**Why sleep outside the lock:** `time.sleep(sleep_for)` is called after releasing `_lock` to avoid blocking workers targeting different domains. The lock hold time is reduced to nanoseconds.

---

### 9.6 `Coordinator._active_workers` — `int`

| Property | Value |
|---|---|
| Primitive | `threading.Lock` (`Coordinator._active_lock`) |
| Held by | `start()` (increment), `worker_done()` (decrement), `active_workers()` (read), `is_finished()` (read) |
| Critical section size | Single integer read or read-modify-write |

**Why correct:** `_active_workers` is decremented by worker threads (via `worker_done()`) and read by the main thread (via `is_finished()`). Without a lock, a race between a decrement and a read could produce a torn read. The `_active_lock` serializes all accesses.

---

### 9.7 `JobRegistry._jobs` — `dict[str, CrawlJob]`

| Property | Value |
|---|---|
| Primitive | `threading.Lock` (`JobRegistry._lock`) |
| Held by | `create()`, `get()`, `all()` |
| Critical section size | Single dict operation or `list(values())` copy |

**Why correct:** The web server handles one request at a time (single-threaded `HTTPServer`), but job watcher threads run concurrently and may read job state. The `_lock` ensures `create()` (write) and `get()`/`all()` (reads) do not race. `all()` returns a snapshot list to avoid holding the lock during iteration.

---

### 9.8 `CrawlJob._logs` — `deque`

| Property | Value |
|---|---|
| Primitive | `threading.Lock` (`CrawlJob._logs_lock`) |
| Held by | `_add_log()` (append), `get_logs_since()` (snapshot copy) |
| Critical section size | One `deque.append()` or `list(deque)` |

**Why correct:** `_add_log()` is called from arbitrary Worker threads (via the `on_log` callback). `get_logs_since()` is called from the HTTP server thread when a client polls `/api/job/{id}`. Without the lock, a concurrent append and copy could produce a partially-written deque snapshot. The `_logs_lock` serializes these operations.

---

### 9.9 `Coordinator._stop_event` — `threading.Event`

| Property | Value |
|---|---|
| Primitive | `threading.Event` (internally uses `threading.Condition`) |
| Held by | `stop()` (set), `is_stopped()` / `is_finished()` / worker loop (is_set check) |
| Critical section size | Managed internally by `threading.Event` |

**Why correct:** `threading.Event` is explicitly documented as thread-safe. `set()` and `is_set()` are atomic. Workers check `stop_event.is_set()` at the top of their loop and after `queue.get()` timeouts, guaranteeing timely exit within at most one `queue.get(timeout=2.0)` interval after `stop()` is called.

---

### Concurrency Safety Summary Table

| Shared Structure | Location | Primitive | Protected Operations |
|---|---|---|---|
| `VisitedSet._visited` | coordinator.py | `threading.Lock` | check-and-add, contains, len, snapshot |
| `Index._data` | index.py | `threading.RLock` | put, get, all (snapshot), len, clear |
| `CrawlStats` fields | coordinator.py | `threading.Lock` | inc_processed, inc_errors, inc_queued, get_stats |
| Work Queue | coordinator.py | `queue.Queue` (built-in) | put, get, task_done, qsize, empty |
| `RateLimiter._last` | coordinator.py | `threading.Lock` | read-compute-write per domain |
| `Coordinator._active_workers` | coordinator.py | `threading.Lock` | increment on start, decrement on worker_done, read on is_finished |
| `JobRegistry._jobs` | web.py | `threading.Lock` | create, get, all (snapshot) |
| `CrawlJob._logs` | web.py | `threading.Lock` | append (on_log callback), snapshot copy for polling |
| `Coordinator._stop_event` | coordinator.py | `threading.Event` | set (stop), is_set (workers + is_finished) |

---

*End of System Design Document — Architect Agent output, 2026-04-17*
