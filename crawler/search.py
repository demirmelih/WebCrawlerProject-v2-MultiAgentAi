"""Search engine for the multi-agent web crawler.

Implements the relevancy-scoring contract from product_prd.md §F-S-03:

    score = sum over each query term of (2 * title_hits + body_hits)

Results are sorted descending by score, ascending by depth (ties broken
by shallower pages first).

Concurrency contract (per system_design.md §7):
  - SearchEngine.search() calls Index.all() to obtain a snapshot list.
  - The Index lock is released BEFORE scoring begins.
  - All scoring and sorting runs on the snapshot copy, outside any lock,
    so Worker threads can continue calling Index.put() concurrently.
"""

from __future__ import annotations

from dataclasses import dataclass

from crawler.index import Index, PageRecord


@dataclass
class ResultTriple:
    """A single ranked search result.

    Fields map to the (relevant_url, origin_url, depth) triple from the
    PRD, plus `score` (for ranking) and `title` (for display).
    """

    url: str
    origin_url: str
    depth: int
    score: int
    title: str = ""

    def to_dict(self) -> dict:
        """Serialize for JSON API response.

        Note: the key is 'origin' (not 'origin_url') for API compatibility
        with the dashboard frontend — see system_design.md §2.3.
        """
        return {
            "url": self.url,
            "origin": self.origin_url,
            "title": self.title,
            "depth": self.depth,
            "score": self.score,
        }


class SearchEngine:
    """Scores and ranks pages from the shared Index against a text query."""

    def __init__(self, index: Index, limit: int = 20) -> None:
        self._index: Index = index
        self._limit: int = limit

    def search(self, query: str) -> list[ResultTriple]:
        """Search the index for `query`; return up to `_limit` ranked results.

        Algorithm:
          1. Tokenize query (lower-case, split on whitespace, drop empties).
          2. Call Index.all() to obtain a snapshot list. The Index lock is
             released as soon as the list copy is built.
          3. Score each record; discard score == 0.
          4. Sort: primary key = -score (desc), secondary key = depth (asc).
          5. Return the first `_limit` entries.
        """
        terms = [t for t in query.lower().split() if t]
        if not terms:
            return []

        # Snapshot read — lock held only for the list(values()) copy
        # inside Index.all(). Scoring below runs WITHOUT any lock held.
        records = self._index.all()

        results: list[ResultTriple] = []
        for record in records:
            score = self._score(record, terms)
            if score > 0:
                results.append(
                    ResultTriple(
                        url=record.url,
                        origin_url=record.origin_url,
                        depth=record.depth,
                        score=score,
                        title=record.title,
                    )
                )

        # Descending score; shallower pages win on ties.
        results.sort(key=lambda r: (-r.score, r.depth))
        return results[: self._limit]

    def _score(self, record: PageRecord, terms: list[str]) -> int:
        """Compute relevancy score for one record against tokenized terms.

        Formula (per F-S-03): sum over each term of
            2 * title.count(term) + body.count(term)

        Comparison is case-insensitive — both fields are lower-cased
        once before all term counts.
        """
        title = record.title.lower()
        body = record.text.lower()
        score = 0
        for term in terms:
            score += 2 * title.count(term) + body.count(term)
        return score
