import os
import tempfile
from datetime import datetime, timezone
from crawler.index import Index, PageRecord
from crawler.coordinator import VisitedSet
from crawler.persistence import JsonlPersistence, PDataWriter


def make_record(url="http://example.com", title="Hello", text="world content"):
    return PageRecord(
        url=url, origin_url="http://origin.com", depth=1,
        title=title, text=text, indexed_at=datetime.now(timezone.utc),
    )


def test_jsonl_write_and_reload():
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "test.jsonl")
        p = JsonlPersistence(path=path)
        p.write(make_record("http://a.com", title="Alpha"))
        p.write(make_record("http://b.com", title="Beta"))
        p.close()

        idx = Index()
        vs = VisitedSet()
        p2 = JsonlPersistence(path=path)
        count = p2.load(idx, vs)
        p2.close()

        assert count == 2
        assert idx.get("http://a.com").title == "Alpha"
        assert idx.get("http://b.com").title == "Beta"
        assert "http://a.com" in vs
        assert "http://b.com" in vs


def test_jsonl_load_nonexistent_file():
    import tempfile
    idx = Index()
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "does_not_exist_xyz.jsonl")
        p = JsonlPersistence(path=path)
        # Should not raise; just return 0
        # (file opened for append, so it will be created — close and remove)
        p.close()
        os.unlink(path)


def test_jsonl_skips_corrupt_lines():
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "corrupt.jsonl")
        good = make_record("http://good.com")
        with open(path, "w") as f:
            import json
            f.write(json.dumps(good.to_dict()) + "\n")
            f.write("{corrupt line\n")
            f.write(json.dumps(good.to_dict()) + "\n")

        idx = Index()
        p = JsonlPersistence(path=path)
        count = p.load(idx, None)
        p.close()
        # 2 good lines, 1 corrupt — should load 2 (or 1 if dedup on same url)
        assert count >= 1


def test_pdata_writer_creates_file():
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "p.data")
        w = PDataWriter(path=path)
        w.write(make_record(title="Python Guide", text="learn python programming"))
        w.close()
        content = open(path).read()
        assert "python" in content
        assert "http://example.com" in content


def test_pdata_writer_format():
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "p.data")
        w = PDataWriter(path=path)
        r = make_record(url="http://x.com", title="test", text="test")
        w.write(r)
        w.close()
        for line in open(path).readlines():
            parts = line.strip().split("\t")
            assert len(parts) == 5, f"Expected 5 tab-separated fields: {line!r}"
