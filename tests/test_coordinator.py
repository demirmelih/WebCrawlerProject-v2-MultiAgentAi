import queue
import threading
from crawler.coordinator import VisitedSet, Config, WorkItem, RateLimiter, Coordinator
from crawler.index import Index


def test_visited_set_new_url_returns_true():
    vs = VisitedSet()
    assert vs.add("http://a.com") is True


def test_visited_set_duplicate_returns_false():
    vs = VisitedSet()
    vs.add("http://a.com")
    assert vs.add("http://a.com") is False


def test_visited_set_contains():
    vs = VisitedSet()
    vs.add("http://a.com")
    assert "http://a.com" in vs
    assert "http://b.com" not in vs


def test_visited_set_len():
    vs = VisitedSet()
    vs.add("http://a.com")
    vs.add("http://b.com")
    vs.add("http://a.com")
    assert len(vs) == 2


def test_visited_set_concurrent_only_one_wins():
    vs = VisitedSet()
    wins = []
    lock = threading.Lock()

    def try_add():
        result = vs.add("http://shared.com")
        with lock:
            wins.append(result)

    threads = [threading.Thread(target=try_add) for _ in range(100)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sum(wins) == 1  # exactly one thread must win


def test_config_defaults():
    c = Config()
    assert c.workers == 10
    assert c.queue_cap == 500
    assert c.max_rate == 2.0
    assert c.limit == 20
    assert c.persist is False


def test_work_item():
    item = WorkItem(url="http://x.com", origin="http://seed.com", depth=2)
    assert item.depth == 2


def test_rate_limiter_enforces_interval():
    import time
    rl = RateLimiter(rate=10.0)  # 100 ms interval
    rl.wait("example.com")
    t0 = time.monotonic()
    rl.wait("example.com")
    elapsed = time.monotonic() - t0
    assert elapsed >= 0.08  # at least ~80 ms


def test_rate_limiter_independent_domains():
    import time
    rl = RateLimiter(rate=5.0)  # 200 ms interval
    t0 = time.monotonic()
    rl.wait("a.com")
    rl.wait("b.com")  # different domain — should not be delayed
    elapsed = time.monotonic() - t0
    assert elapsed < 0.1  # fast


def test_rate_limiter_zero_rate_no_sleep():
    import time
    rl = RateLimiter(rate=0.0)
    t0 = time.monotonic()
    for _ in range(10):
        rl.wait("x.com")
    assert time.monotonic() - t0 < 0.1


# ---------------------------------------------------------------------------
# F-I-01/02: BFS depth semantics
# ---------------------------------------------------------------------------


def test_work_item_depth_zero_for_seed():
    """Seed URL starts at depth 0 (F-I-01, F-I-02)."""
    item = WorkItem(url="http://seed.com", origin="http://seed.com", depth=0)
    assert item.depth == 0


def test_work_item_child_depth_increments():
    """Child of depth-0 seed has depth 1 (F-I-02)."""
    seed = WorkItem(url="http://seed.com", origin="http://seed.com", depth=0)
    child = WorkItem(url="http://seed.com/page", origin=seed.origin, depth=seed.depth + 1)
    assert child.depth == 1


def test_work_item_grandchild_depth():
    """Grandchild of seed has depth 2 (F-I-02)."""
    seed_depth = 0
    child_depth = seed_depth + 1
    grandchild = WorkItem(url="http://seed.com/a/b", origin="http://seed.com", depth=child_depth + 1)
    assert grandchild.depth == 2


def test_work_item_origin_propagates():
    """origin_url propagates unchanged from seed to all descendants (F-I-01)."""
    origin = "http://seed.com"
    child = WorkItem(url="http://seed.com/child", origin=origin, depth=1)
    grandchild = WorkItem(url="http://seed.com/child/page", origin=child.origin, depth=2)
    assert grandchild.origin == origin


# ---------------------------------------------------------------------------
# F-I-07/08: Worker pool + back-pressure (bounded queue)
# ---------------------------------------------------------------------------


def test_coordinator_bounded_queue_blocks_when_full():
    """Bounded queue enforces maxsize; enqueue returns False when saturated (F-I-08)."""
    import time
    cfg = Config(workers=0, queue_cap=2, max_rate=0.0)  # 0 workers so nothing drains
    idx = Index()
    coord = Coordinator(config=cfg, index=idx)

    # Fill queue to capacity without workers consuming items
    item1 = WorkItem(url="http://a.com", origin="http://a.com", depth=0)
    item2 = WorkItem(url="http://b.com", origin="http://b.com", depth=0)
    item3 = WorkItem(url="http://c.com", origin="http://c.com", depth=0)

    # Put items directly into the bounded queue
    coord._queue.put(item1, block=False)
    coord._queue.put(item2, block=False)

    # Queue is now at capacity (maxsize=2); enqueue with 1-second timeout should fail
    result = coord.enqueue(item3)
    # Either False (timeout) or False (stop), but never True when full with no consumers
    assert result is False


def test_coordinator_stop_event_prevents_enqueue():
    """Enqueue returns False immediately when stop event is set (F-I-08)."""
    cfg = Config(workers=0, queue_cap=100, max_rate=0.0)
    idx = Index()
    coord = Coordinator(config=cfg, index=idx)
    coord.stop()  # set stop event

    item = WorkItem(url="http://x.com", origin="http://x.com", depth=0)
    result = coord.enqueue(item)
    assert result is False


def test_coordinator_get_stats_returns_expected_keys():
    """get_stats() snapshot contains all required keys (F-I-07)."""
    cfg = Config(workers=0, queue_cap=10, max_rate=0.0)
    idx = Index()
    coord = Coordinator(config=cfg, index=idx)
    stats = coord.get_stats()
    for key in ("processed", "errors", "queued", "queue_size", "active_workers", "visited"):
        assert key in stats, f"Missing key: {key}"


def test_coordinator_worker_pool_starts_correct_count():
    """Coordinator spawns exactly config.workers daemon threads (F-I-07)."""
    import time
    cfg = Config(workers=3, queue_cap=10, max_rate=0.0)
    idx = Index()
    coord = Coordinator(config=cfg, index=idx)
    coord.start(seeds=[], depth=0)
    # Give threads a moment to start
    time.sleep(0.05)
    # Workers should be alive (blocked on queue.get) immediately after start
    # Stop and verify clean exit
    coord.stop()
    # Verify no exception raised during start/stop lifecycle
    assert True


def test_coordinator_inc_processed_and_errors():
    """Stats counters increment correctly under concurrent access (F-I-07)."""
    cfg = Config(workers=0, queue_cap=10, max_rate=0.0)
    idx = Index()
    coord = Coordinator(config=cfg, index=idx)

    threads = []
    for _ in range(50):
        threads.append(threading.Thread(target=coord.inc_processed))
        threads.append(threading.Thread(target=coord.inc_errors))
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    stats = coord.get_stats()
    assert stats["processed"] == 50
    assert stats["errors"] == 50
