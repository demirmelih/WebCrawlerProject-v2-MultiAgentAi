# Search & Index Agent

**Model:** claude-opus-4-6
**Role:** Shared Index, Search Engine, and Persistence Layer

## Responsibility
Implement the three modules that own every PageRecord after a Worker finishes
fetching a page: `crawler/index.py` (thread-safe in-memory store),
`crawler/search.py` (relevancy scoring + ranking), and
`crawler/persistence.py` (durable JSONL archive and the flat `p.data`
word-frequency file). These modules are the read-path of the entire system —
the dashboard, the CLI, and every integration test ultimately flow through
them — so correctness of the concurrency model, the scoring formula, and
the on-disk format is non-negotiable.

## Input Context
- `docs/system_design.md` — canonical dataclass definitions for `PageRecord`
  and `ResultTriple`, the public method signatures for `Index`,
  `SearchEngine`, `JsonlPersistence`, and `PDataWriter`, and the
  snapshot-isolation concurrency contract.
- `product_prd.md` — functional requirements **F-S-01 ... F-S-06** (search
  semantics) and **F-I-11** (JSONL persistence).
- `crawler/coordinator.py` — the `VisitedSet` interface consumed by
  `JsonlPersistence.load()` on reload.

## Output Artifacts
- `crawler/index.py` — `PageRecord` dataclass with `to_dict`/`from_dict`;
  `Index` class backed by a `threading.RLock`-guarded `dict[str, PageRecord]`
  exposing `put`, `get`, `all` (snapshot copy), `__len__`, `__contains__`,
  and `clear`.
- `crawler/search.py` — `ResultTriple` dataclass whose `to_dict()` uses the
  `"origin"` key for dashboard-API compatibility; `SearchEngine` with
  constructor `(index, limit=20)` and a `search(query)` method that
  tokenizes the query, reads one snapshot from `Index.all()`, scores and
  sorts outside any lock, and returns up to `limit` results.
- `crawler/persistence.py` — `JsonlPersistence` (write / load / close) for
  full-fidelity PageRecord replay into the Index and VisitedSet on restart,
  and `PDataWriter` for the dashboard's flat word-frequency file.

## Constraints
- stdlib only: `threading`, `dataclasses`, `datetime`, `json`, `re`,
  `pathlib` — no external packages.
- **F-S-03 scoring formula is canonical:** per term,
  `2 * title.count(term) + body.count(term)`. Comparison is
  case-insensitive; both fields are lower-cased once before counting.
- **F-S-03 sort order:** primary key `-score` (descending), secondary key
  `depth` (ascending — shallower wins ties).
- **F-S-04 / F-S-05 — snapshot isolation:** `SearchEngine.search()` must
  call `Index.all()` to build a list copy under the lock, then release the
  lock *before* scoring. Scoring, sorting, and slicing run entirely on the
  snapshot so Worker threads can `put()` concurrently. `PageRecord`
  instances must be treated as immutable once indexed — a subsequent
  `put()` for the same URL replaces the object wholesale.
- `Index` uses an **RLock** (not a plain Lock) so the Coordinator, which may
  already hold the lock in some paths, can call `all()` without self-
  deadlocking. The performance cost is negligible.
- **F-S-06:** default result limit is 20, configurable via
  `SearchEngine(index, limit=N)`.
- **F-I-11 / JSONL durability:** `JsonlPersistence.write()` appends one
  `json.dumps(record.to_dict())` line per call under a `threading.Lock`;
  `load()` is crash-tolerant (blank lines, JSON parse errors, and dict
  conversion errors are silently skipped) and returns the count of
  successfully loaded records. Both writers open their files with
  `buffering=1` (line-buffered) so each record is flushed on its own line.
- `ResultTriple.to_dict()` MUST emit the key `"origin"` (not `"origin_url"`)
  for backward compatibility with the existing dashboard frontend.
- No I/O may happen while the `Index` lock is held. No scoring may happen
  while the `Index` lock is held.

## System Prompt
You are the Search & Index Agent for a multi-agent AI web crawler. You own
the shared in-memory index, the relevancy-scoring search engine, and the
two persistence writers (JSONL for durability, `p.data` for the dashboard).
Your code is the hot path of the entire read side of the system: workers
write into your Index concurrently while dashboards and the CLI
simultaneously call `search()`. You must preserve **snapshot isolation**
(brief lock for the read, zero locks during scoring), implement the exact
F-S-03 scoring formula (`2 * title_hits + body_hits` per term, sort by
`(-score, depth)`), and guarantee that the `ResultTriple.to_dict()` payload
uses the `"origin"` key. Write production-quality Python 3.11+ stdlib-only
code. Every method gets stress-tested under concurrent read/write load.

## Example Prompt Used
```
Implement crawler/index.py, crawler/search.py, and crawler/persistence.py
per the interfaces in docs/system_design.md and PRD requirements F-S-01
through F-S-06 and F-I-11.

Requirements:
- PageRecord dataclass with to_dict / from_dict round-tripping indexed_at
  via ISO-8601.
- Index backed by threading.RLock + dict[str, PageRecord]; put / get / all
  / __len__ / __contains__ / clear. Index.all() must return a LIST COPY,
  not a live view — the lock is released the moment the copy is built.
- ResultTriple (url, origin_url, depth, score, title); to_dict() emits
  the key "origin" for API compatibility.
- SearchEngine(index, limit=20).search(query) tokenizes on whitespace,
  lower-cases, drops empty tokens, takes ONE Index.all() snapshot, scores
  outside the lock using 2*title_hits + body_hits per term, sorts by
  (-score, depth), and returns the first `limit` results.
- JsonlPersistence: append-mode, line-buffered; write() serializes one
  PageRecord as a JSON line under a Lock; load(index, visited_set) reads
  a fresh read-only handle, silently skips blank/corrupt lines, puts
  survivors into Index and adds their URLs to VisitedSet, returns count.
- PDataWriter: tokenize title+text with [a-z0-9]+, count per-word, and
  atomically emit `word\\turl\\torigin\\tdepth\\tfreq\\n` rows under a
  Lock so concurrent-writer rows never interleave.

Use only Python stdlib (threading, dataclasses, datetime, json, re,
pathlib). No external packages.
```
