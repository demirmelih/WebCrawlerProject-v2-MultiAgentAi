import threading
from datetime import datetime, timezone
from crawler.index import Index, PageRecord


def rec(url, title="T", text="body text"):
    return PageRecord(url=url, origin_url="http://o.com", depth=0,
                      title=title, text=text, indexed_at=datetime.now(timezone.utc))


def test_put_and_get():
    idx = Index()
    r = rec("http://a.com")
    idx.put(r)
    assert idx.get("http://a.com") is r


def test_get_missing_returns_none():
    assert Index().get("http://missing.com") is None


def test_all_is_snapshot():
    idx = Index()
    idx.put(rec("http://a.com"))
    idx.put(rec("http://b.com"))
    snap = idx.all()
    assert len(snap) == 2
    # Mutating the snapshot does not affect the index
    snap.clear()
    assert len(idx) == 2


def test_overwrite():
    idx = Index()
    idx.put(rec("http://a.com", title="Old"))
    idx.put(rec("http://a.com", title="New"))
    assert idx.get("http://a.com").title == "New"
    assert len(idx) == 1


def test_concurrent_writes():
    idx = Index()
    errors = []

    def writer(i):
        try:
            for j in range(50):
                idx.put(rec(f"http://url-{i}-{j}.com"))
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    assert len(idx) == 1000


def test_concurrent_read_write():
    idx = Index()
    errors = []

    def writer():
        for i in range(200):
            idx.put(rec(f"http://w-{i}.com"))

    def reader():
        for _ in range(200):
            try:
                idx.all()
            except Exception as e:
                errors.append(e)

    ts = [threading.Thread(target=writer), threading.Thread(target=reader)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()

    assert not errors


def test_serialization_roundtrip():
    r = rec("http://x.com", title="Hello", text="world")
    r2 = PageRecord.from_dict(r.to_dict())
    assert r2.url == r.url
    assert r2.title == r.title
    assert r2.depth == r.depth
