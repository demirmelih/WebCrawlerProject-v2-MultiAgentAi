"""HTTP API smoke tests."""
import json
import threading
from datetime import datetime, timezone
from http.server import HTTPServer


def make_server():
    from crawler.web import make_handler
    handler = make_handler()
    server = HTTPServer(("127.0.0.1", 0), handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server, server.server_address[1]


def get(port, path):
    import urllib.request
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}") as r:
        return r.status, json.loads(r.read())


def test_jobs_endpoint_returns_list():
    srv, port = make_server()
    try:
        status, data = get(port, "/api/jobs")
        assert status == 200
        assert "jobs" in data
        assert isinstance(data["jobs"], list)
    finally:
        srv.shutdown()


def test_search_endpoint_returns_results_key():
    srv, port = make_server()
    try:
        status, data = get(port, "/api/search?q=anything")
        assert status == 200
        assert "results" in data
    finally:
        srv.shutdown()


def test_search_finds_pre_indexed_page():
    from crawler.web import _shared_index
    from crawler.index import PageRecord
    _shared_index.put(PageRecord(
        url="http://dashboard-test.com/special",
        origin_url="http://dashboard-test.com",
        depth=0,
        title="Unique Dashboard Test Query",
        text="uniquedashboardtesttoken",
        indexed_at=datetime.now(timezone.utc),
    ))
    srv, port = make_server()
    try:
        status, data = get(port, "/api/search?q=uniquedashboardtesttoken")
        assert status == 200
        urls = [r["url"] for r in data["results"]]
        assert "http://dashboard-test.com/special" in urls
    finally:
        srv.shutdown()


def test_unknown_endpoint_returns_404():
    import urllib.request, urllib.error
    srv, port = make_server()
    try:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/nonexistent")
            assert False, "Expected 404"
        except urllib.error.HTTPError as e:
            assert e.code == 404
    finally:
        srv.shutdown()


def test_start_job_returns_job_id():
    import urllib.request
    srv, port = make_server()
    try:
        body = json.dumps({"seeds": ["http://localhost:9999"], "depth": 0, "workers": 1}).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/start",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as r:
            data = json.loads(r.read())
        assert "job_id" in data
        assert data["status"] == "started"
        # Stop the job immediately
        stop_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/stop/{data['job_id']}",
            method="POST",
            data=b"",
        )
        with urllib.request.urlopen(stop_req) as r:
            stop_data = json.loads(r.read())
        assert stop_data["status"] == "stopping"
    finally:
        srv.shutdown()


# ---------------------------------------------------------------------------
# F-D-04: /api/job/{job_id} — live stats + log polling (F-D-03, F-D-04, F-D-07)
# ---------------------------------------------------------------------------

def test_job_detail_endpoint_returns_expected_fields():
    """GET /api/job/{id} returns status, stats, logs, and log_cursor (F-D-03, F-D-04)."""
    import urllib.request
    srv, port = make_server()
    try:
        # Start a job
        body = json.dumps({"seeds": ["http://localhost:9999"], "depth": 0, "workers": 1}).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/start",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as r:
            start_data = json.loads(r.read())
        job_id = start_data["job_id"]

        # Query job detail
        status, detail = get(port, f"/api/job/{job_id}?last_log_idx=0")
        assert status == 200
        assert "id" in detail
        assert "status" in detail
        assert "stats" in detail
        assert "new_logs" in detail
        assert "log_cursor" in detail
        # Stats must include required keys (F-D-07)
        for key in ("processed", "errors", "queued", "queue_size", "active_workers", "visited"):
            assert key in detail["stats"], f"Missing stats key: {key}"

        # Stop job
        stop_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/stop/{job_id}",
            method="POST",
            data=b"",
        )
        with urllib.request.urlopen(stop_req):
            pass
    finally:
        srv.shutdown()


def test_job_detail_404_for_unknown_job():
    """GET /api/job/9999 returns 404 for unknown job ID."""
    import urllib.request, urllib.error
    srv, port = make_server()
    try:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/job/9999")
            assert False, "Expected 404"
        except urllib.error.HTTPError as e:
            assert e.code == 404
    finally:
        srv.shutdown()


def test_stop_unknown_job_returns_404():
    """POST /api/stop/9999 returns 404 for unknown job ID (F-D-05)."""
    import urllib.request, urllib.error
    srv, port = make_server()
    try:
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/stop/9999",
                method="POST",
                data=b"",
            )
            urllib.request.urlopen(req)
            assert False, "Expected 404"
        except urllib.error.HTTPError as e:
            assert e.code == 404
    finally:
        srv.shutdown()


# ---------------------------------------------------------------------------
# F-D-06: /search alternate endpoint (returns relevance_score key)
# ---------------------------------------------------------------------------

def test_alt_search_endpoint_returns_relevance_score():
    """GET /search returns results with relevance_score key (F-D-06)."""
    from crawler.web import _shared_index
    from crawler.index import PageRecord
    from datetime import datetime, timezone
    _shared_index.put(PageRecord(
        url="http://altsearch-test.com/page",
        origin_url="http://altsearch-test.com",
        depth=0,
        title="AltsearchUniqueToken",
        text="altsearchtokenunique",
        indexed_at=datetime.now(timezone.utc),
    ))
    srv, port = make_server()
    try:
        status, data = get(port, "/search?q=altsearchtokenunique")
        assert status == 200
        assert "results" in data
        # The /search endpoint must use relevance_score (not score) for UI compat
        if data["results"]:
            r = data["results"][0]
            assert "relevance_score" in r, f"Expected relevance_score key, got: {list(r.keys())}"
    finally:
        srv.shutdown()


def test_alt_search_endpoint_query_param_alias():
    """GET /search?query=... (alias param) also works (F-D-06)."""
    srv, port = make_server()
    try:
        status, data = get(port, "/search?query=anythingelse")
        assert status == 200
        assert "results" in data
    finally:
        srv.shutdown()
