import threading
import time
import logging
import urllib.request
import urllib.parse
import urllib.error
from html.parser import HTMLParser
from datetime import datetime, timezone
from typing import Optional, Callable

logger = logging.getLogger(__name__)


class LinkParser(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__()
        self.base_url = base_url
        self.links: list[str] = []
        self.title = ""
        self._in_title = False
        self._capture_text = False
        self._text_parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == "title":
            self._in_title = True
        elif tag == "a":
            href = dict(attrs).get("href", "")
            if href:
                abs_url = urllib.parse.urljoin(self.base_url, href)
                abs_url = urllib.parse.urldefrag(abs_url)[0]
                if abs_url.startswith(("http://", "https://")):
                    self.links.append(abs_url)
        if tag in ("body", "p", "div", "span", "h1", "h2", "h3", "h4", "h5", "h6", "li", "td", "article"):
            self._capture_text = True

    def handle_endtag(self, tag):
        if tag.lower() == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._capture_text:
            stripped = data.strip()
            if stripped:
                self._text_parts.append(stripped)

    @property
    def text(self) -> str:
        return " ".join(self._text_parts)


class Worker:
    def __init__(
        self,
        worker_id: int,
        work_queue,
        visited,
        index,
        stats,
        stats_lock: threading.Lock,
        stop_event: threading.Event,
        coordinator,
        max_depth: int,
        rate_limiter,
        on_log: Optional[Callable[[str], None]] = None,
    ):
        self.worker_id = worker_id
        self._queue = work_queue
        self._visited = visited
        self._index = index
        self._stats = stats
        self._stats_lock = stats_lock
        self._stop_event = stop_event
        self._coordinator = coordinator
        self._max_depth = max_depth
        self._rate_limiter = rate_limiter
        self._on_log = on_log

    def run(self) -> None:
        try:
            while not self._stop_event.is_set():
                try:
                    item = self._queue.get(timeout=2.0)
                except Exception:
                    continue
                try:
                    self._process(item)
                except Exception as e:
                    self._log(f"Unexpected error on {item.url}: {e}")
                    self._coordinator.inc_errors()
                finally:
                    self._queue.task_done()
        finally:
            self._coordinator.worker_done()

    def _process(self, item) -> None:
        from crawler.coordinator import WorkItem
        from crawler.index import PageRecord

        url = item.url
        domain = urllib.parse.urlparse(url).netloc or url

        self._rate_limiter.wait(domain)

        if self._stop_event.is_set():
            return

        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "MultiAgentCrawler/2.0"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                if not (200 <= resp.status < 300):
                    self._log(f"Non-2xx {resp.status} {url}")
                    self._coordinator.inc_errors()
                    return
                ct = resp.headers.get("Content-Type", "")
                if "text/html" not in ct:
                    return
                raw = resp.read(1_000_000)
        except urllib.error.HTTPError as e:
            self._log(f"HTTP {e.code} {url}")
            self._coordinator.inc_errors()
            return
        except urllib.error.URLError as e:
            self._log(f"URLError {url}: {e.reason}")
            self._coordinator.inc_errors()
            return
        except Exception as e:
            self._log(f"FetchError {url}: {e}")
            self._coordinator.inc_errors()
            return

        html = raw.decode("utf-8", errors="replace")
        parser = LinkParser(base_url=url)
        try:
            parser.feed(html)
        except Exception as e:
            self._log(f"ParseError {url}: {e}")

        record = PageRecord(
            url=url,
            origin_url=item.origin,
            depth=item.depth,
            title=parser.title.strip(),
            text=parser.text,
            indexed_at=datetime.now(timezone.utc),
        )
        self._index.put(record)
        self._coordinator.inc_processed()
        self._log(f"[depth={item.depth}] {url}  links={len(parser.links)}")

        if item.depth < self._max_depth:
            for link in set(parser.links):
                if self._stop_event.is_set():
                    return
                if self._visited.add(link):
                    child = WorkItem(url=link, origin=item.origin, depth=item.depth + 1)
                    self._coordinator.enqueue(child)

    def _log(self, msg: str) -> None:
        full = f"[W{self.worker_id}] {msg}"
        logger.info(full)
        if self._on_log:
            self._on_log(full)
