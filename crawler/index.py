"""Shared in-memory index for the multi-agent web crawler.

This module defines the canonical PageRecord dataclass and the thread-safe
Index wrapper used by Worker threads (writers) and the SearchEngine (reader).

The Index uses a `threading.RLock` (reentrant) instead of a plain Lock so
that the coordinator — which briefly holds the lock in a few code paths —
may call Index.all() without risking self-deadlock. In normal production
use, the RLock and Lock would behave identically; the RLock is strictly
safer and the performance cost is negligible.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass
class PageRecord:
    """A single fully-crawled and indexed web page.

    Field invariants (per system_design.md §2.1):
      - url: absolute HTTP/HTTPS URL, fragment stripped.
      - origin_url: the seed URL that initiated this crawl, propagated
        unchanged to every descendant page in the same job.
      - depth: hop-distance from origin_url; seed is 0.
      - title: content of the <title> tag, empty string if absent.
      - text: visible body text; may be empty.
      - indexed_at: UTC timestamp of insertion into the Index.
    """

    url: str
    origin_url: str
    depth: int
    title: str
    text: str
    indexed_at: datetime

    def to_dict(self) -> dict:
        """Serialize to a JSON-compatible dict (indexed_at -> ISO-8601 str)."""
        return {
            "url": self.url,
            "origin_url": self.origin_url,
            "depth": self.depth,
            "title": self.title,
            "text": self.text,
            "indexed_at": self.indexed_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "PageRecord":
        """Deserialize from a dict produced by to_dict()."""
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


class Index:
    """Thread-safe in-memory store mapping url -> PageRecord.

    Synchronization: a single `threading.RLock` guards `_data`. Writers
    (Index.put) and readers (Index.get, Index.all, Index.__len__,
    Index.clear) all acquire it briefly. The lock is NEVER held during
    scoring — Index.all() copies references into a new list under the
    lock and then releases it, giving the caller a safe snapshot.
    """

    def __init__(self) -> None:
        # RLock (reentrant) — see module docstring for rationale.
        self._lock: threading.RLock = threading.RLock()
        self._data: dict[str, PageRecord] = {}

    def put(self, record: PageRecord) -> None:
        """Insert or overwrite the record for record.url."""
        with self._lock:
            self._data[record.url] = record

    def get(self, url: str) -> Optional[PageRecord]:
        """Return the PageRecord for url, or None if not found."""
        with self._lock:
            return self._data.get(url)

    def all(self) -> list[PageRecord]:
        """Return a snapshot copy of every PageRecord currently indexed.

        Lock is held only long enough to build the new list. Callers are
        expected to iterate the returned list WITHOUT holding any lock,
        which is safe because PageRecord instances are never mutated
        after being put into the index (they are replaced wholesale by
        a subsequent put() call for the same url).
        """
        with self._lock:
            return list(self._data.values())

    def __len__(self) -> int:
        """Return the number of indexed pages."""
        with self._lock:
            return len(self._data)

    def __contains__(self, url: str) -> bool:
        """Return True if url is present in the index."""
        with self._lock:
            return url in self._data

    def clear(self) -> None:
        """Remove all records. Used in tests and on fresh server start."""
        with self._lock:
            self._data.clear()
