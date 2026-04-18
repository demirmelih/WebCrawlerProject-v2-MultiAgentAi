"""
crawler/web.py — HTTP server, REST API, and static file serving.

Implements all REST endpoints for the multi-agent web crawler dashboard using
only Python standard library modules.

Endpoints:
    POST /api/start              Start a crawl job
    POST /api/stop/{job_id}      Stop a running job
    GET  /api/jobs               List all jobs
    GET  /api/job/{job_id}       Job detail + live stats (supports ?last_log_idx=N)
    GET  /api/search             Search the shared index (?q=...)
    GET  /search                 Alias search endpoint (?q=... or ?query=...)

Static files served from public/:
    GET /                → public/crawler.html
    GET /crawler.html    → public/crawler.html
    GET /status.html     → public/status.html
    GET /search.html     → public/search.html
    GET /*.css           → public/*.css
    GET /*.js            → public/*.js
"""

import json
import logging
import threading
import time
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse, parse_qs

from crawler.index import Index
from crawler.search import SearchEngine
from crawler.coordinator import Coordinator, Config

logger = logging.getLogger(__name__)

# Root of public/ directory — one level above this file (project root / public)
PUBLIC_DIR = Path(__file__).parent.parent / "public"

# ---------------------------------------------------------------------------
# Module-level singletons shared across all requests and jobs
# ---------------------------------------------------------------------------
_shared_index: Index = Index()
_search_engine: SearchEngine = SearchEngine(_shared_index)


# ---------------------------------------------------------------------------
# CrawlJob — wraps a single Coordinator instance
# ---------------------------------------------------------------------------

class CrawlJob:
    """Wrapper around one Coordinator instance.

    Maintains a circular deque of up to 1000 log lines, exposes log-polling
    via get_logs_since(), and monitors job completion in a daemon thread.
    """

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
        self.job_id: str = job_id
        self.seeds: list[str] = seeds
        self.depth: int = depth
        self.workers_count: int = workers
        self.status: str = "running"          # "running" | "completed" | "interrupted"
        self.start_ts: str = datetime.now(timezone.utc).isoformat()

        # Thread-safe circular log buffer
        self._logs: deque = deque(maxlen=1000)
        self._logs_lock: threading.Lock = threading.Lock()

        # Build config and coordinator, then start the crawl
        cfg = Config(workers=workers, queue_cap=queue_cap, max_rate=rate)
        self.coordinator: Coordinator = Coordinator(
            config=cfg,
            index=index,
            on_log=self._add_log,
        )
        self.coordinator.start(seeds=seeds, depth=depth)

        # Daemon watcher thread: sets status="completed" when the crawl finishes
        watcher = threading.Thread(
            target=self._watch,
            daemon=True,
            name=f"job-{job_id}-watch",
        )
        watcher.start()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def stop(self) -> None:
        """Signal the coordinator to stop; mark job as interrupted."""
        self.coordinator.stop()
        self.status = "interrupted"
        self._add_log("Crawl interrupted by user.")

    def get_logs_since(self, cursor: int) -> tuple[list[str], int]:
        """Return (new_logs, new_cursor) where new_logs = logs[cursor:].

        Both the slice and the new cursor are computed from the same atomic
        snapshot of the deque, ensuring consistent results under concurrent
        log appends.

        Args:
            cursor: Index into the log list from which to start returning entries.

        Returns:
            A tuple of (new log lines since cursor, updated cursor position).
        """
        with self._logs_lock:
            snapshot = list(self._logs)
        new_logs = snapshot[cursor:]
        new_cursor = len(snapshot)
        return new_logs, new_cursor

    def to_dict(self) -> dict:
        """Serialize job metadata for the /api/jobs listing.

        Returns:
            Dict with keys: id, seeds, depth, workers, status, start_ts.
        """
        return {
            "id": self.job_id,
            "seeds": self.seeds,
            "depth": self.depth,
            "workers": self.workers_count,
            "status": self.status,
            "start_ts": self.start_ts,
        }

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _add_log(self, msg: str) -> None:
        """on_log callback — prepend HH:MM:SS timestamp; append to _logs under lock."""
        ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
        entry = f"[{ts}] {msg}"
        with self._logs_lock:
            self._logs.append(entry)

    def _watch(self) -> None:
        """Daemon thread that polls coordinator.is_finished() and updates status."""
        while not self.coordinator.is_finished():
            time.sleep(0.5)
        # Only transition to "completed" if we were not explicitly interrupted
        if self.status == "running":
            self.status = "completed"
            self._add_log("Crawl completed.")


# ---------------------------------------------------------------------------
# JobRegistry — thread-safe store of all CrawlJob instances
# ---------------------------------------------------------------------------

class JobRegistry:
    """Thread-safe registry of all CrawlJob instances in this process."""

    def __init__(self) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._jobs: dict[str, CrawlJob] = {}
        self._counter: int = 0

    def create(
        self,
        seeds: list[str],
        depth: int,
        workers: int,
        rate: float,
        queue_cap: int,
        index: Index,
    ) -> CrawlJob:
        """Allocate next job_id (str of incrementing int), create and register a CrawlJob."""
        with self._lock:
            self._counter += 1
            jid = str(self._counter)
            job = CrawlJob(jid, seeds, depth, workers, rate, queue_cap, index)
            self._jobs[jid] = job
            return job

    def get(self, job_id: str) -> Optional[CrawlJob]:
        """Return CrawlJob by id, or None if unknown."""
        with self._lock:
            return self._jobs.get(job_id)

    def all(self) -> list[CrawlJob]:
        """Return a snapshot list of all registered jobs."""
        with self._lock:
            return list(self._jobs.values())


# Singleton registry used by the HTTP handler
_job_registry: JobRegistry = JobRegistry()


# ---------------------------------------------------------------------------
# HTTP Handler factory
# ---------------------------------------------------------------------------

def make_handler() -> type:
    """Factory that closes over module-level singletons and returns the Handler class.

    Using a factory avoids the need for global variables or class-level state
    in the handler, keeping the design clean and testable.
    """

    class Handler(BaseHTTPRequestHandler):
        """HTTP request handler for the web crawler dashboard."""

        # ------------------------------------------------------------------ #
        # Logging suppression                                                  #
        # ------------------------------------------------------------------ #

        def log_message(self, fmt: str, *args) -> None:  # type: ignore[override]
            """Override to suppress default per-request stdout logging."""
            pass  # intentionally silent

        def log_error(self, fmt: str, *args) -> None:  # type: ignore[override]
            """Override to suppress default error logging to stderr."""
            pass  # intentionally silent

        # ------------------------------------------------------------------ #
        # Public dispatch methods                                              #
        # ------------------------------------------------------------------ #

        def do_OPTIONS(self) -> None:
            """Handle CORS preflight requests."""
            self._send(204, b"", "text/plain")

        def do_GET(self) -> None:
            """Route GET requests to static files or API handlers."""
            parsed = urlparse(self.path)
            # Normalize path: strip trailing slash ONLY for exact root "/"
            path = parsed.path
            if path != "/" and path.endswith("/"):
                path = path.rstrip("/")
            qs = parse_qs(parsed.query, keep_blank_values=True)

            # Static file routes
            if path in ("/", "/crawler.html"):
                self._static("crawler.html")

            elif path == "/status.html":
                self._static("status.html")

            elif path == "/search.html":
                self._static("search.html")

            elif path.endswith(".css"):
                # Serve only the filename component (no path traversal)
                self._static(Path(path).name)

            elif path.endswith(".js"):
                self._static(Path(path).name)

            # API routes
            elif path == "/api/jobs":
                jobs = [j.to_dict() for j in _job_registry.all()]
                self._json({"jobs": jobs})

            elif path.startswith("/api/job/"):
                jid = path[len("/api/job/"):]
                try:
                    cursor = int(qs.get("last_log_idx", ["0"])[0])
                except (ValueError, IndexError):
                    cursor = 0
                self._job_detail(jid, cursor)

            elif path == "/api/search":
                # Primary search endpoint: ?q=...
                q = qs.get("q", qs.get("query", [""]))[0]
                results = _search_engine.search(q)
                self._json({"results": [r.to_dict() for r in results]})

            elif path == "/search":
                # Alternate search endpoint: ?q=... or ?query=...
                # Returns 'relevance_score' (instead of 'score') for UI compatibility.
                q = qs.get("q", qs.get("query", [""]))[0]
                results = _search_engine.search(q)
                self._json({
                    "results": [
                        {
                            "url":             r.url,
                            "origin":          r.origin_url,
                            "title":           r.title,
                            "depth":           r.depth,
                            "relevance_score": r.score,
                        }
                        for r in results
                    ]
                })

            else:
                self._send(404, b"Not Found", "text/plain")

        def do_POST(self) -> None:
            """Route POST requests to API handlers."""
            parsed = urlparse(self.path)
            path = parsed.path
            # Strip trailing slash for POST paths as well
            if path != "/" and path.endswith("/"):
                path = path.rstrip("/")

            if path == "/api/start":
                self._handle_start()

            elif path.startswith("/api/stop/"):
                jid = path[len("/api/stop/"):]
                job = _job_registry.get(jid)
                if not job:
                    self._send(404, b"Not Found", "text/plain")
                    return
                job.stop()
                self._json({"status": "stopping"})

            else:
                self._send(404, b"Not Found", "text/plain")

        # ------------------------------------------------------------------ #
        # Private handler helpers                                              #
        # ------------------------------------------------------------------ #

        def _handle_start(self) -> None:
            """Parse /api/start request body, create job, return job_id."""
            try:
                length = int(self.headers.get("Content-Length", 0))
            except (ValueError, TypeError):
                length = 0

            body = self.rfile.read(length) if length > 0 else b"{}"

            try:
                data = json.loads(body) if body.strip() else {}
            except json.JSONDecodeError:
                self._send(400, b"Bad JSON", "text/plain")
                return

            seeds = data.get("seeds", [])
            # Accept either a list or a single URL string
            if isinstance(seeds, str):
                seeds = [seeds]
            if not isinstance(seeds, list):
                seeds = list(seeds)

            depth = int(data.get("depth", 2))
            workers = int(data.get("workers", 10))
            rate = float(data.get("rate", 2.0))
            queue_cap = int(data.get("queue_cap", 500))

            job = _job_registry.create(
                seeds=seeds,
                depth=depth,
                workers=workers,
                rate=rate,
                queue_cap=queue_cap,
                index=_shared_index,
            )
            self._json({"status": "started", "job_id": job.job_id})

        def _job_detail(self, jid: str, cursor: int) -> None:
            """Fetch job by jid; respond with status, live stats, and new log entries since cursor.

            Response JSON shape:
                {id, status, stats: {processed, errors, queued, queue_size,
                 active_workers, visited}, queue_size, new_logs: [str, ...],
                 log_cursor: int}

            Returns 404 if jid is unknown.
            """
            job = _job_registry.get(jid)
            if not job:
                self._send(404, b"Not Found", "text/plain")
                return

            new_logs, log_cursor = job.get_logs_since(cursor)
            stats = job.coordinator.get_stats()

            self._json({
                "id": job.job_id,
                "status": job.status,
                "stats": stats,
                "queue_size": job.coordinator.queue_size(),
                "new_logs": new_logs,
                "log_cursor": log_cursor,
            })

        def _static(self, filename: str) -> None:
            """Serve a file from the public/ directory.

            Resolves PUBLIC_DIR / filename; returns 404 if not found.
            Sets Content-Type based on file extension.

            Args:
                filename: Bare filename (e.g. "crawler.html", "style.css").
            """
            # Guard against path traversal: only allow the bare filename
            safe_name = Path(filename).name
            fp = PUBLIC_DIR / safe_name

            if not fp.exists() or not fp.is_file():
                self._send(404, b"Not Found", "text/plain")
                return

            _CONTENT_TYPES = {
                ".html": "text/html; charset=utf-8",
                ".css":  "text/css; charset=utf-8",
                ".js":   "application/javascript; charset=utf-8",
            }
            ct = _CONTENT_TYPES.get(fp.suffix, "application/octet-stream")

            try:
                data = fp.read_bytes()
            except OSError:
                self._send(404, b"Not Found", "text/plain")
                return

            self._send(200, data, ct)

        def _json(self, obj: dict) -> None:
            """Serialize obj to JSON bytes and send with Content-Type: application/json."""
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self._send(200, body, "application/json")

        def _send(self, code: int, body: bytes, ct: str) -> None:
            """Low-level response writer.

            Sets Content-Length, Content-Type, and Access-Control-Allow-Origin: *.

            Args:
                code: HTTP status code.
                body: Response body bytes.
                ct:   Content-Type header value.
            """
            self.send_response(code)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()
            if body:
                self.wfile.write(body)

    return Handler


# ---------------------------------------------------------------------------
# Server entry point
# ---------------------------------------------------------------------------

def run_server(host: str = "0.0.0.0", port: int = 8080) -> None:
    """Construct the HTTPServer with make_handler() and call serve_forever().

    Args:
        host: Network interface to bind to (default: all interfaces).
        port: TCP port to listen on (default: 8080).
    """
    HandlerClass = make_handler()
    server = HTTPServer((host, port), HandlerClass)
    logger.info("Crawler dashboard listening on http://%s:%d", host, port)
    server.serve_forever()
