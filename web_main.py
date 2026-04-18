"""Web dashboard entry point."""
import argparse
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(message)s",
)

from crawler.web import run_server


def main():
    ap = argparse.ArgumentParser(
        prog="python web_main.py",
        description="Multi-Agent AI Web Crawler — Dashboard",
    )
    ap.add_argument("--host", default="0.0.0.0", help="Bind host (default 0.0.0.0)")
    ap.add_argument("--port", "-p", type=int, default=8080, help="Port (default 8080)")
    args = ap.parse_args()

    print(f"Dashboard -> http://localhost:{args.port}")
    print("Press Ctrl-C to stop.\n")
    try:
        run_server(host=args.host, port=args.port)
    except KeyboardInterrupt:
        print("\nServer stopped.")


if __name__ == "__main__":
    main()
