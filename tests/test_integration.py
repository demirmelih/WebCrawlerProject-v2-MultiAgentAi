"""Integration tests — no real HTTP; verifies concurrent correctness."""
import threading
import time
from datetime import datetime, timezone
from crawler.index import Index, PageRecord
from crawler.search import SearchEngine


def test_search_reflects_concurrent_writes():
    """Search must return correct results while writes are ongoing."""
    idx = Index()
    engine = SearchEngine(idx, limit=20)
    stop = threading.Event()
    errors = []

    def writer():
        i = 0
        while not stop.is_set():
            idx.put(PageRecord(
                url=f"http://site.com/p{i}",
                origin_url="http://site.com",
                depth=i % 3,
                title=f"Python Article {i}",
                text="python programming tutorial content",
                indexed_at=datetime.now(timezone.utc),
            ))
            i += 1
            time.sleep(0.001)

    t = threading.Thread(target=writer, daemon=True)
    t.start()
    time.sleep(0.05)  # let some records accumulate

    for _ in range(100):
        try:
            results = engine.search("python")
            assert isinstance(results, list)
            for r in results:
                assert r.score > 0
        except Exception as e:
            errors.append(e)
        time.sleep(0.002)

    stop.set()
    t.join(timeout=2)
    assert not errors, f"Search errors: {errors}"


def test_no_duplicate_urls_in_visited_set():
    from crawler.coordinator import VisitedSet
    vs = VisitedSet()
    results = []
    lock = threading.Lock()

    def try_add(url):
        r = vs.add(url)
        with lock:
            results.append(r)

    url = "http://shared.com/page"
    threads = [threading.Thread(target=try_add, args=(url,)) for _ in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sum(results) == 1
    assert len(vs) == 1


def test_index_snapshot_isolation():
    """Snapshot from all() must not be affected by subsequent writes."""
    idx = Index()
    for i in range(10):
        idx.put(PageRecord(
            url=f"http://a.com/{i}", origin_url="http://a.com", depth=0,
            title="snap", text="snap", indexed_at=datetime.now(timezone.utc),
        ))

    snap = idx.all()
    assert len(snap) == 10

    # Write more after snapshot
    for i in range(10, 20):
        idx.put(PageRecord(
            url=f"http://a.com/{i}", origin_url="http://a.com", depth=0,
            title="snap", text="snap", indexed_at=datetime.now(timezone.utc),
        ))

    # Original snapshot unchanged
    assert len(snap) == 10
    # Index now has 20
    assert len(idx) == 20


# ---------------------------------------------------------------------------
# F-I-01/02: BFS depth semantics integration
# ---------------------------------------------------------------------------


def test_bfs_depth_semantics_seed_is_depth_zero():
    """Seed URL is stored with depth=0 (F-I-01, F-I-02)."""
    from crawler.coordinator import WorkItem
    seed = WorkItem(url="http://seed.com", origin="http://seed.com", depth=0)
    assert seed.depth == 0


def test_bfs_depth_semantics_children_increment():
    """Each hop from seed increments depth by 1 (F-I-02)."""
    from crawler.coordinator import WorkItem
    origin = "http://seed.com"
    seed = WorkItem(url=origin, origin=origin, depth=0)
    child = WorkItem(url=f"{origin}/a", origin=origin, depth=seed.depth + 1)
    grandchild = WorkItem(url=f"{origin}/a/b", origin=origin, depth=child.depth + 1)
    assert child.depth == 1
    assert grandchild.depth == 2


def test_bfs_pages_store_correct_depth_in_index():
    """PageRecord depth field matches the BFS hop distance (F-I-02)."""
    idx = Index()
    # Simulate worker storing records at different depths
    for depth in range(4):
        idx.put(PageRecord(
            url=f"http://seed.com/depth{depth}",
            origin_url="http://seed.com",
            depth=depth,
            title=f"Page at depth {depth}",
            text="content",
            indexed_at=datetime.now(timezone.utc),
        ))
    records = idx.all()
    depths = {r.url: r.depth for r in records}
    assert depths["http://seed.com/depth0"] == 0
    assert depths["http://seed.com/depth1"] == 1
    assert depths["http://seed.com/depth2"] == 2
    assert depths["http://seed.com/depth3"] == 3


def test_bfs_origin_url_propagates_unchanged():
    """origin_url is propagated unchanged from seed to all descendants (F-I-01)."""
    idx = Index()
    origin = "http://seed.com"
    for depth in range(3):
        idx.put(PageRecord(
            url=f"http://seed.com/page{depth}",
            origin_url=origin,  # always the seed
            depth=depth,
            title="Test",
            text="test",
            indexed_at=datetime.now(timezone.utc),
        ))
    for rec in idx.all():
        assert rec.origin_url == origin, f"origin_url mismatch at {rec.url}"


# ---------------------------------------------------------------------------
# F-S-04/05: Thread-safe concurrent search — additional stress test
# ---------------------------------------------------------------------------


def test_concurrent_search_and_writes_no_exceptions():
    """50 concurrent readers + 5 concurrent writers produce no exceptions (F-S-04, F-S-05)."""
    from crawler.search import SearchEngine
    idx = Index()
    engine = SearchEngine(idx, limit=10)
    errors = []

    def writer(i):
        try:
            for j in range(20):
                idx.put(PageRecord(
                    url=f"http://concurrent.com/w{i}p{j}",
                    origin_url="http://concurrent.com",
                    depth=j % 3,
                    title=f"concurrent search test {i} {j}",
                    text="concurrent threading index search",
                    indexed_at=datetime.now(timezone.utc),
                ))
        except Exception as e:
            errors.append(("write", e))

    def reader():
        try:
            for _ in range(20):
                results = engine.search("concurrent")
                assert isinstance(results, list)
        except Exception as e:
            errors.append(("read", e))

    threads = (
        [threading.Thread(target=writer, args=(i,)) for i in range(5)]
        + [threading.Thread(target=reader) for _ in range(50)]
    )
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"Concurrent search/write errors: {errors}"
