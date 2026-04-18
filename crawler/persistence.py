"""Persistence layer for the multi-agent web crawler.

Two complementary writers are provided:

1. `PDataWriter`  — appends one line per (word, page) to a plain tab-
   separated file (default: `data/storage/p.data`). Used by the web
   dashboard's keyword lookup without needing the in-memory Index.

2. `JsonlPersistence` — appends one JSON object per PageRecord to a
   JSONL file (default: `index.jsonl`). Enables resumability: on
   restart, load() re-populates the Index and VisitedSet.

Both writers open their file in append mode with line buffering and
serialize ALL file I/O through a `threading.Lock` so multiple Worker
threads can call `.write()` concurrently without corrupting lines.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Optional

from crawler.index import Index, PageRecord


# Pre-compiled tokenizer: split on any run of non-alphanumeric characters.
# Apostrophes and hyphens inside words are NOT preserved — they are word
# boundaries. This matches the simple counting model used by the search
# engine so the p.data file and the in-memory search agree on what a
# "word" is.
_TOKEN_RE = re.compile(r"[a-z0-9]+")


class PDataWriter:
    """Append word-frequency rows to `data/storage/p.data`.

    Each call to `write(record)` tokenizes the page's title + text,
    counts occurrences, and writes one line per unique word:

        word\turl\torigin_url\tdepth\tfrequency\n

    All lines for a single record are emitted atomically under the
    shared `_lock` so rows from concurrent workers never interleave.
    """

    def __init__(self, path: str = "data/storage/p.data") -> None:
        self._path: Path = Path(path)
        # Ensure the parent directory exists; harmless if it already does.
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock: threading.Lock = threading.Lock()
        # Line-buffered append so each flush is a full line.
        self._file = open(self._path, "a", encoding="utf-8", buffering=1)
        self._closed: bool = False

    def write(self, record: PageRecord) -> None:
        """Append word-frequency rows for `record`.

        Steps:
          1. Build "title + text", lower-case.
          2. Tokenize via `_TOKEN_RE` (alphanumeric runs only).
          3. Count unique words.
          4. Under `_lock`, write one `word\turl\torigin\tdepth\tfreq\n`
             line per word.
        """
        corpus = f"{record.title} {record.text}".lower()
        words: dict[str, int] = {}
        for token in _TOKEN_RE.findall(corpus):
            words[token] = words.get(token, 0) + 1

        if not words:
            return

        url = record.url
        origin = record.origin_url
        depth = record.depth
        lines = [
            f"{word}\t{url}\t{origin}\t{depth}\t{freq}\n"
            for word, freq in words.items()
        ]

        with self._lock:
            if self._closed:
                return
            self._file.writelines(lines)

    def close(self) -> None:
        """Flush and close the file handle. Safe to call more than once."""
        with self._lock:
            if self._closed:
                return
            try:
                self._file.flush()
            except Exception:
                pass
            try:
                self._file.close()
            finally:
                self._closed = True


class JsonlPersistence:
    """Full-fidelity PageRecord archive as JSON Lines.

    One JSON object per PageRecord, newline terminated. The file is
    opened in append mode so multiple runs accumulate data. Load() is
    tolerant of blank lines and malformed rows — it simply skips them
    and returns the count of successfully loaded records.
    """

    def __init__(self, path: str = "index.jsonl") -> None:
        self._path: Path = Path(path)
        # Ensure any parent directory given in `path` exists.
        parent = self._path.parent
        if str(parent) not in ("", "."):
            parent.mkdir(parents=True, exist_ok=True)
        self._lock: threading.Lock = threading.Lock()
        self._file = open(self._path, "a", encoding="utf-8", buffering=1)
        self._closed: bool = False

    def write(self, record: PageRecord) -> None:
        """Append one JSON line for `record` (serialized via to_dict)."""
        line = json.dumps(record.to_dict(), ensure_ascii=False) + "\n"
        with self._lock:
            if self._closed:
                return
            self._file.write(line)

    def load(self, index: Index, visited_set: Optional[object]) -> int:
        """Reload existing records into `index` and (optionally) `visited_set`.

        Opens the JSONL file in read-only mode (separate from the append
        handle). Iterates line-by-line:
          - Blank lines are skipped silently.
          - Lines that fail JSON parsing or PageRecord.from_dict() are
            skipped silently (crash-tolerant).
          - Valid records are put() into `index`; if `visited_set` is
            provided, `visited_set.add(record.url)` is also invoked.

        Returns:
            The number of records successfully loaded.
        """
        if not self._path.exists():
            return 0

        count = 0
        # Open a fresh read handle; the append handle is only for writes.
        with open(self._path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line:
                    continue
                try:
                    record = PageRecord.from_dict(json.loads(line))
                except Exception:
                    # Silently skip malformed / corrupt lines.
                    continue

                try:
                    index.put(record)
                    if visited_set is not None:
                        visited_set.add(record.url)
                    count += 1
                except Exception:
                    # Defensive: if put/add raises, don't break the loop.
                    continue

        return count

    def close(self) -> None:
        """Flush and close the file handle. Safe to call more than once."""
        with self._lock:
            if self._closed:
                return
            try:
                self._file.flush()
            except Exception:
                pass
            try:
                self._file.close()
            finally:
                self._closed = True
