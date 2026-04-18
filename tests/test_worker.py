import time
from crawler.worker import LinkParser


def test_extracts_absolute_link():
    p = LinkParser("http://example.com")
    p.feed('<a href="/about">About</a>')
    assert "http://example.com/about" in p.links


def test_extracts_external_link():
    p = LinkParser("http://example.com")
    p.feed('<a href="http://other.com/page">Link</a>')
    assert "http://other.com/page" in p.links


def test_strips_fragment():
    p = LinkParser("http://example.com")
    p.feed('<a href="/page#section">Link</a>')
    assert "http://example.com/page" in p.links
    assert all("#" not in link for link in p.links)


def test_ignores_mailto():
    p = LinkParser("http://example.com")
    p.feed('<a href="mailto:user@example.com">mail</a>')
    assert len(p.links) == 0


def test_ignores_javascript():
    p = LinkParser("http://example.com")
    p.feed('<a href="javascript:void(0)">click</a>')
    assert len(p.links) == 0


def test_extracts_title():
    p = LinkParser("http://example.com")
    p.feed('<html><head><title>My Page</title></head><body>text</body></html>')
    assert p.title == "My Page"


def test_extracts_body_text():
    p = LinkParser("http://example.com")
    p.feed('<html><body><p>Hello World</p></body></html>')
    assert "Hello" in p.text
    assert "World" in p.text


def test_resolves_relative_url():
    p = LinkParser("http://example.com/blog/post")
    p.feed('<a href="../about">About</a>')
    assert "http://example.com/about" in p.links


def test_deduplication_via_set():
    p = LinkParser("http://example.com")
    p.feed('<a href="/a">1</a><a href="/a">2</a>')
    # Using set(parser.links) in worker, but parser itself may have duplicates
    assert "http://example.com/a" in p.links


def test_malformed_html_does_not_crash():
    p = LinkParser("http://example.com")
    p.feed('<html><body><a href="/ok">OK</a><<<broken>>></body></html>')
    assert "http://example.com/ok" in p.links
