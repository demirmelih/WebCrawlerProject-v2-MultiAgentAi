from datetime import datetime, timezone
from crawler.index import Index, PageRecord
from crawler.search import SearchEngine


def rec(url, title="", text="", depth=0, origin="http://origin.com"):
    return PageRecord(url=url, origin_url=origin, depth=depth,
                      title=title, text=text, indexed_at=datetime.now(timezone.utc))


def test_basic_match():
    idx = Index()
    idx.put(rec("http://a.com", title="Python Guide", text="learn python"))
    idx.put(rec("http://b.com", title="Java Tutorial", text="java programming"))
    results = SearchEngine(idx).search("python")
    assert len(results) == 1
    assert results[0].url == "http://a.com"


def test_no_match_returns_empty():
    idx = Index()
    idx.put(rec("http://a.com", title="Nothing", text="nothing here"))
    assert SearchEngine(idx).search("python") == []


def test_empty_query_returns_empty():
    idx = Index()
    idx.put(rec("http://a.com", title="Python", text="python"))
    assert SearchEngine(idx).search("") == []
    assert SearchEngine(idx).search("   ") == []


def test_title_hit_worth_double():
    idx = Index()
    # a: title hit (2) + body hit (1) = 3
    idx.put(rec("http://a.com", title="Python", text="python code"))
    # b: only body hit = 1
    idx.put(rec("http://b.com", title="Code",   text="python code"))
    results = SearchEngine(idx).search("python")
    assert results[0].url == "http://a.com"
    assert results[0].score == 3
    assert results[1].score == 1


def test_depth_tiebreaker():
    idx = Index()
    idx.put(rec("http://deep.com",    title="Python", text="python", depth=3))
    idx.put(rec("http://shallow.com", title="Python", text="python", depth=1))
    results = SearchEngine(idx).search("python")
    assert results[0].url == "http://shallow.com"


def test_limit():
    idx = Index()
    for i in range(25):
        idx.put(rec(f"http://u{i}.com", title="python", text="python content"))
    results = SearchEngine(idx, limit=10).search("python")
    assert len(results) == 10


def test_multi_term_scoring():
    idx = Index()
    # a has both terms
    idx.put(rec("http://a.com", title="python web", text="python web framework"))
    # b has only one term
    idx.put(rec("http://b.com", title="python only", text="only python here"))
    results = SearchEngine(idx).search("python web")
    assert results[0].url == "http://a.com"


def test_result_triple_fields():
    idx = Index()
    idx.put(rec("http://a.com", title="Python", text="python", depth=2, origin="http://seed.com"))
    results = SearchEngine(idx).search("python")
    r = results[0]
    assert r.url == "http://a.com"
    assert r.origin_url == "http://seed.com"
    assert r.depth == 2
    assert r.score > 0
    assert r.title == "Python"
