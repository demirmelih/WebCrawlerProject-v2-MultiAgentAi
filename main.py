"""CLI entry point: crawl and optionally search from the command line."""
import argparse
import logging
import signal
import sys
import time

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s %(message)s",
)

from crawler.coordinator import Config, Coordinator, VisitedSet
from crawler.index import Index
from crawler.search import SearchEngine


def main():
    ap = argparse.ArgumentParser(
        prog="python main.py",
        description="Multi-Agent AI Web Crawler — CLI",
    )
    ap.add_argument("seeds", nargs="+", help="Seed URLs")
    ap.add_argument("--depth", "-d", type=int, default=2, help="Max crawl depth (default 2)")
    ap.add_argument("--workers", "-w", type=int, default=10, help="Worker threads (default 10)")
    ap.add_argument("--rate", type=float, default=2.0, help="Max req/sec per domain (default 2.0)")
    ap.add_argument("--queue-cap", type=int, default=500, help="Work queue capacity (default 500)")
    ap.add_argument("--limit", type=int, default=20, help="Max search results (default 20)")
    ap.add_argument("--persist", action="store_true", help="Enable JSONL state persistence")
    ap.add_argument("--query", "-q", type=str, default="", help="Search query to run after crawl")
    args = ap.parse_args()

    index = Index()
    visited = VisitedSet()

    persistence = None
    if args.persist:
        from crawler.persistence import JsonlPersistence
        persistence = JsonlPersistence()
        loaded = persistence.load(index, visited)
        if loaded:
            print(f"Resumed: loaded {loaded} pages from previous run.")

    config = Config(
        workers=args.workers,
        queue_cap=args.queue_cap,
        max_rate=args.rate,
        persist=args.persist,
        limit=args.limit,
    )
    coordinator = Coordinator(config=config, index=index, visited=visited)
    engine = SearchEngine(index, limit=args.limit)

    halted = threading.Event() if False else None  # unused; signal handler sets coordinator stop

    def _sigint(sig, frame):
        print("\nCtrl-C — stopping…")
        coordinator.stop()

    signal.signal(signal.SIGINT, _sigint)

    coordinator.start(seeds=args.seeds, depth=args.depth)
    print(f"Crawling {args.seeds}  depth={args.depth}  workers={args.workers}")

    try:
        while not coordinator.is_finished():
            s = coordinator.get_stats()
            sys.stdout.write(
                f"\rProcessed: {s['processed']}  Errors: {s['errors']}  "
                f"Queue: {s['queue_size']}  Workers: {s['active_workers']}  Visited: {s['visited']}   "
            )
            sys.stdout.flush()
            time.sleep(1.0)
    except KeyboardInterrupt:
        coordinator.stop()

    print(f"\nDone. Indexed {len(index)} pages.")

    if args.persist and persistence:
        for record in index.all():
            persistence.write(record)
        persistence.close()
        print("State saved to index.jsonl")

    if args.query:
        print(f"\nSearch: '{args.query}'")
        for i, r in enumerate(engine.search(args.query), 1):
            print(f"  {i:2}. [{r.score:4}] {r.url}")
            if r.title:
                print(f"         {r.title}")
            print(f"         origin={r.origin_url}  depth={r.depth}")


if __name__ == "__main__":
    import threading  # noqa: F811 re-import for use above
    main()
