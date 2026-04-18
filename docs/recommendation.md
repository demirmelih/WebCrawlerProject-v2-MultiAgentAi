# Production Deployment & Design Recommendations

**Version:** 1.0  
**Date:** 2026-04-18  
**Author:** Documentation Agent (claude-sonnet-4-6)  
**Project:** Multi-Agent AI Web Crawler & Search Engine

---

## 1. Search-While-Indexing Design Analysis

### 1.1 Current Implementation: Snapshot Isolation

The system uses a `threading.RLock`-guarded dict as the shared index (`crawler/index.py`). The concurrency contract is:

- **Writers (Worker threads):** Acquire the RLock, perform a single `dict[url] = record` assignment, release the lock. Lock hold time is O(1) — typically under 10 microseconds.
- **Readers (Search path):** Call `Index.all()`, which acquires the RLock only long enough to execute `list(self._data.values())` — a shallow copy of dict references. The lock is immediately released. Scoring (`SearchEngine.search()`) runs entirely on the copy, outside any lock.

**Trade-offs of this approach:**

| Property | Behaviour |
|----------|-----------|
| Contention | Very low. Both writers and readers hold the lock for microseconds only. |
| Search consistency | Snapshot-consistent: a search sees all pages whose `put()` had released the lock before the `all()` call. Pages being inserted concurrently may or may not appear — acceptable for a live-crawl UI. |
| Scoring throughput | Unbounded. Scoring runs on a disconnected Python list; workers continue indexing in parallel. |
| Memory overhead | One extra list of PageRecord references per search call. At 50,000 pages this is roughly a 50,000-element list of pointers (~400 KB). |
| Limitation | The full dict must be scanned for every query. There is no inverted index; search time is O(P × Q) where P is pages indexed and Q is query terms. For tens of thousands of pages this is acceptable (<200 ms), but it degrades linearly with corpus size. |

### 1.2 Production-Grade Alternative 1: Copy-on-Write Index

**Concept:** The index reference is stored as an `atomic` (or `threading.local`-equivalent) pointer to an immutable dict. Writers create a **new dict** with the addition and atomically swap the reference:

```python
import threading

class CopyOnWriteIndex:
    def __init__(self):
        self._ref = {}           # current immutable snapshot
        self._write_lock = threading.Lock()

    def put(self, record):
        with self._write_lock:   # serialise writers, not readers
            new_dict = dict(self._ref)
            new_dict[record.url] = record
            self._ref = new_dict  # atomic reference swap in CPython

    def all(self):
        return list(self._ref.values())  # no lock needed — reference is immutable
```

**Advantages:**
- Readers require zero locking. `self._ref` is a Python name — CPython's GIL guarantees that a bare attribute read is atomic at the bytecode level.
- No reader can observe a half-written dict state.
- Ideal for read-heavy workloads (many concurrent search requests).

**Trade-offs:**
- Every write creates a full dict copy: O(P) memory allocation per insert. At 100,000 pages each write copies a 100,000-entry dict — approximately 8 MB per insert — which is prohibitive at scale.
- Write throughput degrades as corpus grows. Not suitable for crawl rates above a few hundred pages per second.

**When to use:** Small-to-medium corpora (< 50,000 pages) with a high search-to-write ratio.

### 1.3 Production-Grade Alternative 2: Append-Only Log + Compaction

**Concept:** Inspired by write-ahead logs (WAL) in databases. Workers append `PageRecord` objects to a thread-safe log buffer. A background compaction thread periodically merges the log into a stable main index dict:

```
Workers ──► WAL buffer (deque, protected by Lock)
                     │
            Compaction thread (runs every N seconds or every M records)
                     │
                     ▼
            Stable index (immutable dict, swapped atomically on each compaction)
```

**Search path:** Acquires a snapshot of the stable index plus the current WAL tail, merges them in-memory for scoring.

**Advantages:**
- Writer lock hold time is O(1) (a single deque append under a lock).
- The stable index is fully immutable between compactions — readers can scan it without any lock.
- Compaction frequency is tunable independently of crawl rate.
- WAL provides durability: if the process crashes, the WAL can be replayed to reconstruct the index.

**Trade-offs:**
- Search must fan across two data structures (stable index + WAL tail). If the WAL grows large between compactions, search time increases.
- Compaction introduces periodic write pauses (though these can be made incremental).
- Slightly more complex implementation; the WAL tail must be deduplicated against the stable index.

**When to use:** High-throughput crawls (thousands of pages per second) where write latency must remain low and crash recovery is required.

### 1.4 Production-Grade Alternative 3: Segment-Based Architecture (Lucene-Style)

**Concept:** Modelled on Apache Lucene's segment design. The index is composed of multiple **immutable segments**, each containing a batch of pages. New pages are written to a small in-memory buffer; when the buffer reaches a threshold, it is flushed to disk as a new immutable segment. Search fans across all segments in parallel:

```
Workers ──► In-memory buffer (small, mutable, locked)
                     │ flush when full
                     ▼
         Segment 1 │ Segment 2 │ Segment 3 │ … (immutable, on-disk)
                     │
         Search fans out to all segments, merges results
                     │
         Background merge thread: N small segments → 1 larger segment
```

**Advantages:**
- Writes to the in-memory buffer are fast (single lock, small dict).
- Each segment is immutable once flushed — segment reads are lock-free.
- Persistent by default: segments are on-disk files, surviving process restarts.
- Search parallelism: segment fan-out can be parallelised across threads.
- The merge step is incremental and can run in the background without pausing search or indexing.

**Trade-offs:**
- Most complex implementation. Requires a segment manifest, merge scheduling, and on-disk format design.
- Search latency increases with segment count (before merges reduce it).
- Requires careful handling of deleted/updated URLs across segments.

**When to use:** Very large corpora (millions of pages), production search engines that need durability, incremental updates, and sub-linear search time via per-segment inverted indices.

---

## 2. Scaling Recommendations

### 2.1 Scale: 100,000 Pages

**Worker threads:** 10–20. Python's GIL means workers spend most of their time in I/O (urllib.request releases the GIL during network calls), so 10–20 threads extract nearly all available concurrency on a single machine. Beyond 20, coordination overhead (visited set lock contention, queue contention) starts to outweigh gains.

**Queue capacity:** 500–1,000. A queue depth of 1,000 provides roughly 10–20 seconds of buffered work for 10 workers at 1 page/sec each, which is sufficient headroom without excessive memory pressure.

**Rate limit:** 2.0–5.0 req/sec per domain. The default of 2.0 is polite for most public servers. If crawling a single large domain (e.g., a documentation site), 5.0 req/sec is generally acceptable. Check `robots.txt` guidance.

**Memory:** Approximately 100–200 MB for the in-memory index at 100,000 pages (see Section 3 for detailed estimates). Fits comfortably in a standard 2 GB VM.

**Search latency:** O(100,000 × Q) ≈ 10–50 ms for typical short queries. Well within the 200 ms PRD target.

### 2.2 Scale: 1,000,000 Pages

**Worker threads:** 20–50. Diminishing returns above 30 on a 4-core machine due to GIL serialization of HTML parsing and dict operations. Consider running multiple processes with separate crawl domains and a shared persistence layer instead.

**Queue capacity:** 2,000–5,000. Prevents workers from ever starving while also capping peak memory for in-flight URL strings.

**Rate limit:** Keep at 1.0–2.0 req/sec per domain even with many workers, or distribute across domains. With 50 workers and 50 distinct domains, each domain sees 1 req/sec — acceptable.

**Memory:** At 1 million pages, the in-memory `Index` dict requires approximately 1–2 GB (see Section 3). Consider switching to the segment-based architecture (Section 1.4) with on-disk storage, or use SQLite with FTS5 as a backing store.

**Search latency:** O(1,000,000 × Q) ≈ 500–2,000 ms for a linear scan. At this scale, the snapshot-isolation approach is no longer viable for interactive search. An inverted index (word → [page_ids]) reduces search time to O(Q × hits) ≈ 10–50 ms.

**Recommended changes at 1M page scale:**
1. Replace the in-memory `Index` dict with SQLite + FTS5 (still stdlib via `sqlite3`).
2. Switch `PDataWriter` from a flat file to a SQLite FTS5 table.
3. Use the append-only log + compaction pattern for writes.
4. Add a `robots.txt` parser (stdlib `urllib.robotparser`) to respect crawl directives.

---

## 3. Memory Estimates

### 3.1 PageRecord Fields at 50,000 Pages

Each `PageRecord` contains:

| Field | Type | Estimated Size |
|-------|------|---------------|
| `url` | str | ~80 bytes average (49 chars + Python str overhead) |
| `origin_url` | str | ~80 bytes |
| `depth` | int | 28 bytes (Python int object) |
| `title` | str | ~120 bytes average (60 chars) |
| `text` | str | ~4,000 bytes average (2,000 chars of visible text) |
| `indexed_at` | datetime | 56 bytes |
| Python object overhead | dataclass | ~56 bytes (object header + field references) |
| Dict entry overhead | key+value | ~200 bytes per dict entry (CPython dict uses open addressing; load factor ~2/3) |

**Estimated per-page memory:** ~4,620 bytes ≈ 4.5 KB per page.

**50,000 pages:**
- Index data: 50,000 × 4,620 bytes ≈ **220 MB**
- Worker thread stacks (10 threads × ~8 MB default): **80 MB**
- Python runtime + stdlib overhead: **30–50 MB**
- Work queue (500 WorkItem objects × ~300 bytes): **~0.15 MB** (negligible)

**Total estimate: 330–350 MB**, comfortably within the PRD's 500 MB target.

**Note:** If pages contain unusually long text (e.g., API documentation pages with thousands of words), `text` field size dominates. A 10,000-character body text per page at 50,000 pages adds approximately 500 MB. Consider truncating text at 5,000 characters during extraction in `Worker._process()` for memory-constrained deployments.

---

## 4. Monitoring Recommendations

### 4.1 Key Metrics to Watch

**Queue Depth Saturation**
- Metric: `queue_size / queue_cap` (available via `GET /api/job/{id}`)
- Threshold: Alert if > 90% sustained for > 60 seconds
- Meaning: Workers are finding more links than the pool can process. The back-pressure mechanism is active; downstream throughput is the bottleneck. Consider increasing `--workers` or reducing `--depth`.

**Error Rate**
- Metric: `errors / (processed + errors)` rolling over the last 100 fetches
- Threshold: Alert if > 10%
- Meaning: High error rates indicate network issues, 429 rate-limiting responses from the target server, or DNS failures. Reduce `--rate` or investigate the specific error logs.

**Throughput (pages/sec)**
- Metric: Delta of `processed` counter sampled every 10 seconds
- Expected: ≥ 50 URLs/min (≈ 0.83/sec) with 10 workers per PRD target
- Below threshold: May indicate rate limiter is too restrictive, the target server is slow, or DNS resolution is a bottleneck.

**Visited Set Growth Rate**
- Metric: Delta of `visited` counter over time
- Declining rate approaching zero: Crawl is nearing completion (all reachable URLs within the depth limit have been visited).
- Zero with large queue: Possible pathological case where new URLs are being enqueued faster than they can be visited. Check deduplication logic.

**Active Workers**
- Metric: `active_workers` (from job stats)
- Should equal `config.workers` during an active crawl
- If less: Workers may have crashed (unhandled exception). Check error logs.

**Memory Usage (external)**
- Monitor with OS tools (`ps aux`, Task Manager on Windows) or a metrics agent
- If RSS exceeds 400 MB with < 50,000 pages, check for text field size growth

### 4.2 Log Events to Watch

The live log stream (accessible in the web dashboard and via `GET /api/job/{id}?last_log_idx=N`) surfaces key events:

- `[W{n}] 200 https://...` — Normal fetch success
- `[W{n}] error 429 https://...` — Rate-limited by target server; reduce `--rate`
- `[W{n}] timeout https://...` — Network timeout; may indicate slow server
- `[W{n}] non-html content-type https://...` — Expected for PDFs, images, etc.
- `queue full, dropping https://...` — Back-pressure drop; increase `--queue-cap` or reduce crawl aggressiveness

---

## 5. Persistence Recovery

### 5.1 Procedure for Resuming from a Crashed Crawl

The `--persist` flag enables JSONL-based state persistence. When enabled:
- After each page is indexed, `JsonlPersistence.write(record)` appends the `PageRecord` as a JSON line to `index.jsonl`.
- On startup with `--persist`, `JsonlPersistence.load(index, visited)` reads `index.jsonl`, populates the in-memory index, and pre-fills the visited set. Workers skip any URL already in the visited set.

**Recovery steps after a crash:**

1. Verify `index.jsonl` exists in the working directory:
   ```
   ls -lh index.jsonl
   ```
2. Check for corruption (the last line may be partial if the crash occurred mid-write):
   ```
   python -c "
   import json
   with open('index.jsonl') as f:
       good, bad = 0, 0
       for line in f:
           line = line.strip()
           if not line: continue
           try: json.loads(line); good += 1
           except: bad += 1
   print(f'Good lines: {good}, Bad lines: {bad}')
   "
   ```
   The loader silently skips corrupt lines (crash-tolerant by design), so partial final lines are handled automatically.

3. Resume the crawl with the same seed URLs and depth:
   ```
   python main.py https://example.com --depth 3 --persist
   ```
   Output will confirm: `Resumed: loaded N pages from previous run.`

4. After the crawl completes, `index.jsonl` is not automatically truncated. To start fresh on the next run, delete it before invoking the crawler without `--persist`, or rename it.

### 5.2 Limitations of the Current Persistence Model

- **Append-only:** Multiple crawl sessions accumulate in `index.jsonl`. If the same URL was crawled in session 1 and session 2, both records appear in the file. `Index.put()` overwrites duplicates (last write wins); `VisitedSet.add()` deduplicates on the `url` field, so no duplicate fetching occurs.
- **No queue state:** The work queue state (URLs that were enqueued but not yet processed at crash time) is not saved. On resume, the crawler re-discovers those URLs via BFS from the seeds. This is correct but may cause some pages near the depth boundary to be re-fetched if they were first seen via a shorter path that was lost.
- **Web dashboard jobs are ephemeral:** The web server does not use JSONL persistence. Jobs created via the dashboard are not resumable across server restarts.

---

## 6. Known Limitations

### 6.1 No JavaScript Rendering

Pages that rely on client-side JavaScript to render content are crawled as raw HTML only. Single-page applications (SPAs), dynamically loaded content, and any page requiring JS execution will return incomplete or empty text. This is an explicit out-of-scope constraint in the PRD.

**Mitigation at production scale:** Use a headless browser layer (Playwright, Puppeteer, or Splash) as a pre-processor for JS-heavy domains. Route JS-required URLs to the headless tier and static URLs to this crawler.

### 6.2 Single-Machine Architecture

The system is a single-process crawler. All state (visited set, index, work queue) lives in one Python process. This limits horizontal scalability.

**Mitigation:** For truly large-scale crawling, partition the URL space by domain across multiple crawler processes, each writing to a shared database (e.g., Redis for the visited set, PostgreSQL or Elasticsearch for the index). The current codebase's clean module boundaries make this refactoring tractable.

### 6.3 No Authentication-Gated Pages

The crawler sends no session cookies, Authorization headers, or login form submissions. Pages behind a login wall return redirect or 401/403 responses, which are counted as errors and skipped.

### 6.4 No `robots.txt` Enforcement

The current implementation does not parse or respect `robots.txt` directives. For production use crawling public web servers, add `urllib.robotparser.RobotFileParser` support to `Worker._process()` before fetching each URL. Python's stdlib includes this parser.

### 6.5 Linear Search Complexity

As noted in Section 2.2, the `SearchEngine` performs a full linear scan of the in-memory index for every query. This is acceptable up to approximately 100,000 pages but degrades for larger corpora. An inverted index data structure would reduce search time from O(P × Q) to O(Q × hits).

### 6.6 No HTTPS Certificate Verification Hardening

`urllib.request` performs SSL/TLS certificate verification by default, but the implementation uses default context settings. In environments with self-signed certificates (e.g., internal intranets), fetches will fail with certificate errors. This is the correct default behaviour for public web crawling.
