"""Crawl-job orchestration: Coordinator, Config, WorkItem, VisitedSet, RateLimiter, CrawlStats.

This module implements the coordination primitives used by the Worker pool. All
shared mutable state is protected by explicit locks (see system_design.md §9).
No external dependencies — Python 3.11+ standard library only.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Dataclasses                                                                  #
# --------------------------------------------------------------------------- #


@dataclass
class Config:
    """Immutable configuration for a single Coordinator / crawl job."""

    workers: int = 10       # Number of worker daemon threads to spawn
    queue_cap: int = 500    # Maximum capacity of the bounded work queue
    max_rate: float = 2.0   # Max requests per second per domain (<=0 => unlimited)
    persist: bool = False   # Whether to enable JSONL persistence on CLI run
    limit: int = 20         # Default maximum search results from SearchEngine


@dataclass
class WorkItem:
    """A unit of work placed onto the bounded work queue."""

    url: str      # Absolute, fragment-stripped URL to fetch
    origin: str   # Origin URL for this crawl job (propagated from seed)
    depth: int    # Depth at which url lives (seed = 0, its children = 1, ...)


@dataclass
class CrawlStats:
    """Mutable live statistics. All fields mutated only under Coordinator._stats_lock."""

    processed: int = 0   # Pages successfully fetched and indexed
    errors: int = 0      # Fetch/parse failures
    queued: int = 0      # Cumulative count of URLs ever placed on the queue


# --------------------------------------------------------------------------- #
# VisitedSet — thread-safe dedup set                                           #
# --------------------------------------------------------------------------- #


class VisitedSet:
    """Thread-safe set of URLs ever enqueued.

    The add() method performs an atomic check-and-insert under a single lock
    acquisition so two workers cannot race to enqueue the same URL.
    """

    def __init__(self) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._visited: set[str] = set()

    def add(self, url: str) -> bool:
        """Atomically add *url* to the set.

        Returns True if *url* was newly added (caller should enqueue it).
        Returns False if *url* was already present (caller must skip it).
        """
        with self._lock:
            if url in self._visited:
                return False
            self._visited.add(url)
            return True

    def __contains__(self, url: str) -> bool:
        with self._lock:
            return url in self._visited

    def __len__(self) -> int:
        with self._lock:
            return len(self._visited)

    def snapshot(self) -> set[str]:
        """Return a shallow copy of the visited set."""
        with self._lock:
            return set(self._visited)


# --------------------------------------------------------------------------- #
# RateLimiter — per-domain token-bucket style limiter                          #
# --------------------------------------------------------------------------- #


class RateLimiter:
    """Per-domain rate limiter shared across all worker threads.

    The read-compute-write on ``_last[domain]`` happens under ``_lock`` so
    concurrent workers targeting the same domain serialize correctly. The
    actual ``time.sleep()`` call is issued *outside* the lock so workers
    targeting other domains are never blocked waiting on this one.
    """

    def __init__(self, rate: float) -> None:
        """
        Args:
            rate: Maximum requests per second per domain. <= 0 means unlimited.
        """
        self._rate: float = rate
        self._lock: threading.Lock = threading.Lock()
        self._last: dict[str, float] = {}  # domain -> monotonic timestamp of *next* allowed request

    def wait(self, domain: str) -> None:
        """Block just long enough to honor the per-domain rate limit."""
        if self._rate <= 0:
            return

        min_interval = 1.0 / self._rate

        # --- Critical section: read last timestamp, compute sleep, reserve slot --- #
        with self._lock:
            now = time.monotonic()
            last = self._last.get(domain, 0.0)
            sleep_for = min_interval - (now - last)
            if sleep_for < 0.0:
                sleep_for = 0.0
            # Reserve the slot so the next caller sees an advanced timestamp
            # even while we're sleeping below.
            self._last[domain] = now + sleep_for
        # --- End critical section ---------------------------------------------- #

        if sleep_for > 0.0:
            time.sleep(sleep_for)


# --------------------------------------------------------------------------- #
# Coordinator                                                                  #
# --------------------------------------------------------------------------- #


class Coordinator:
    """Orchestrates the worker pool, work queue, and shared statistics.

    One Coordinator == one crawl job. The Coordinator owns:
      * the bounded work queue
      * the VisitedSet (unless one is injected for resumability)
      * the CrawlStats (guarded by ``_stats_lock``)
      * the ``_stop_event`` that triggers graceful shutdown
      * the shared RateLimiter
    """

    def __init__(
        self,
        config: Config,
        index,  # crawler.index.Index — untyped import to avoid import cycle
        visited: Optional[VisitedSet] = None,
        on_log: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.config: Config = config
        self.index = index
        self._on_log: Optional[Callable[[str], None]] = on_log

        self._queue: queue.Queue[Optional[WorkItem]] = queue.Queue(maxsize=config.queue_cap)
        self._visited: VisitedSet = visited if visited is not None else VisitedSet()

        self._stats: CrawlStats = CrawlStats()
        self._stats_lock: threading.Lock = threading.Lock()

        self._stop_event: threading.Event = threading.Event()

        self._workers: list[threading.Thread] = []
        self._active_workers: int = 0
        self._active_lock: threading.Lock = threading.Lock()

        self._rate_limiter: RateLimiter = RateLimiter(rate=config.max_rate)

    # ------------------------------------------------------------------ #
    # Lifecycle                                                           #
    # ------------------------------------------------------------------ #

    def start(self, seeds: list[str], depth: int) -> None:
        """Seed the work queue and spawn ``config.workers`` daemon threads.

        Each seed URL is added to the VisitedSet (deduplicating in case a
        VisitedSet was passed in from a resumed crawl) and enqueued at depth 0.
        Workers are then started; they begin dequeuing immediately.
        """
        # Lazy import to break the coordinator <-> worker circular dependency.
        from crawler.worker import Worker

        self._stop_event.clear()

        # Seed the queue. We use put() directly (not enqueue()) so we ignore
        # the 1-second back-pressure timeout — the queue is empty at this point
        # so this will never actually block.
        for seed in seeds:
            if self._visited.add(seed):
                try:
                    self._queue.put(WorkItem(url=seed, origin=seed, depth=0), block=False)
                    self._inc_queued()
                except queue.Full:
                    # Should not happen at startup, but handle defensively.
                    self._log(f"Queue full while seeding; dropping seed {seed}")

        # Spawn the worker pool.
        for i in range(self.config.workers):
            w = Worker(
                worker_id=i,
                work_queue=self._queue,
                visited=self._visited,
                index=self.index,
                stats=self._stats,
                stats_lock=self._stats_lock,
                stop_event=self._stop_event,
                coordinator=self,
                max_depth=depth,
                rate_limiter=self._rate_limiter,
                on_log=self._on_log,
            )
            t = threading.Thread(target=w.run, daemon=True, name=f"worker-{i}")
            self._workers.append(t)
            with self._active_lock:
                self._active_workers += 1
            t.start()

        self._log(f"Started {self.config.workers} workers for {seeds} depth={depth}")

    def stop(self) -> None:
        """Signal shutdown and drain the queue to unblock any ``put()``-blocked workers."""
        self._stop_event.set()

        # Drain the queue so any worker blocked on queue.put(block=True) can
        # proceed (their put will succeed into the now-empty queue; on their
        # next loop iteration they will see stop_event and exit).
        drained = 0
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                self._queue.task_done()
            except ValueError:
                # task_done() called more times than items were put() — ignore
                pass
            drained += 1

        self._log(f"Stop requested — drained {drained} pending items")

    # ------------------------------------------------------------------ #
    # Queue operations                                                    #
    # ------------------------------------------------------------------ #

    def enqueue(self, item: WorkItem) -> bool:
        """Attempt to place *item* onto the work queue (back-pressure aware).

        Returns True if successfully enqueued, False if stopping or saturated.
        """
        if self._stop_event.is_set():
            return False
        try:
            self._queue.put(item, block=True, timeout=1.0)
        except queue.Full:
            return False
        self._inc_queued()
        return True

    def worker_done(self) -> None:
        """Decrement the active-worker counter. Called from Worker.run() in finally."""
        with self._active_lock:
            self._active_workers -= 1

    # ------------------------------------------------------------------ #
    # Status queries                                                      #
    # ------------------------------------------------------------------ #

    def is_stopped(self) -> bool:
        return self._stop_event.is_set()

    def is_finished(self) -> bool:
        """Natural completion OR forced stop."""
        if self._stop_event.is_set():
            return True
        with self._active_lock:
            workers_idle = self._active_workers == 0
        # Note: we intentionally don't combine these under one lock — they are
        # each atomic individually and a false-positive can only happen
        # momentarily, which is harmless for this status query.
        return workers_idle and self._queue.empty()

    def queue_size(self) -> int:
        return self._queue.qsize()

    def active_workers(self) -> int:
        with self._active_lock:
            return self._active_workers

    def get_stats(self) -> dict:
        """Snapshot dict of current crawl statistics."""
        with self._stats_lock:
            processed = self._stats.processed
            errors = self._stats.errors
            queued = self._stats.queued
        # Release _stats_lock before touching other locks to avoid ordering issues.
        return {
            "processed": processed,
            "errors": errors,
            "queued": queued,
            "queue_size": self._queue.qsize(),
            "active_workers": self.active_workers(),
            "visited": len(self._visited),
        }

    # ------------------------------------------------------------------ #
    # Stats mutators (thread-safe)                                        #
    # ------------------------------------------------------------------ #

    def inc_processed(self) -> None:
        with self._stats_lock:
            self._stats.processed += 1

    def inc_errors(self) -> None:
        with self._stats_lock:
            self._stats.errors += 1

    def _inc_queued(self) -> None:
        with self._stats_lock:
            self._stats.queued += 1

    # ------------------------------------------------------------------ #
    # Logging                                                             #
    # ------------------------------------------------------------------ #

    def _log(self, msg: str) -> None:
        logger.info(msg)
        cb = self._on_log
        if cb is not None:
            try:
                cb(msg)
            except Exception:  # noqa: BLE001 — never let a log callback break the crawler
                logger.exception("on_log callback raised")
