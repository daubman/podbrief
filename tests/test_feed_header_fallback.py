"""Feed hosts disagree about which client they trust, so a blanket UA is wrong.

Measured over all 273 enabled feeds, one paced request each:
  blocked by the PodBrief UA   Nature News 0 -> 75 entries, CISA 403 -> 200,
                               VentureBeat 429 -> 200
  blocked by BROWSER headers   Zillow 200 -> 403, Parenting Science 200 -> 403,
                               PBS 200 -> 202, ESPN 200 -> 202

Nature News read as HEALTHY the whole time because it answered 200 with an empty
body, so nothing ever flagged 75 missing entries.
"""
import sources.rss as R

FEED_XML = """<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>A sufficiently long headline about a real news event here</title>
<link>https://example.com/a</link></item></channel></rss>"""

EMPTY_XML = """<?xml version="1.0"?><rss version="2.0"><channel></channel></rss>"""


class Resp:
    def __init__(self, status, text):
        self.status_code = status
        self.text = text
        self.headers = {}


def _patch(monkeypatch, first, second):
    calls = []

    def fake_get(url, **kw):
        calls.append(kw.get("headers", {}))
        return first if len(calls) == 1 else second

    monkeypatch.setattr(R.httpx, "get", fake_get)
    monkeypatch.setattr(R, "_load_etag_cache", lambda: {})
    monkeypatch.setattr(R, "_save_etag_cache", lambda c: None)
    return calls


def test_empty_200_falls_back_to_browser_headers(monkeypatch):
    """Nature News: answers 200 with no entries to the PodBrief UA."""
    calls = _patch(monkeypatch, Resp(200, EMPTY_XML), Resp(200, FEED_XML))
    stats = {}
    R.fetch_rss("https://example.com/f", stats=stats)
    assert len(calls) == 2
    assert stats.get("used_browser_headers") is True


def test_403_falls_back(monkeypatch):
    calls = _patch(monkeypatch, Resp(403, ""), Resp(200, FEED_XML))
    stats = {}
    R.fetch_rss("https://example.com/f", stats=stats)
    assert len(calls) == 2 and stats.get("used_browser_headers") is True


def test_a_working_feed_is_fetched_ONCE(monkeypatch):
    """The common path must not poll every publisher twice."""
    calls = _patch(monkeypatch, Resp(200, FEED_XML), Resp(200, FEED_XML))
    stats = {}
    R.fetch_rss("https://example.com/f", stats=stats)
    assert len(calls) == 1
    assert not stats.get("used_browser_headers")


def test_304_never_retries(monkeypatch):
    """A 304 is a HEALTHY feed with nothing new - retrying would be rude."""
    calls = _patch(monkeypatch, Resp(304, ""), Resp(200, FEED_XML))
    stats = {}
    assert R.fetch_rss("https://example.com/f", stats=stats) == []
    assert len(calls) == 1 and stats["not_modified"] is True


def test_fallback_is_not_taken_when_it_returns_fewer(monkeypatch):
    """Zillow and ESPN answer the browser identity with 403/202. A retry that
    does worse must not replace a working response."""
    calls = _patch(monkeypatch, Resp(200, EMPTY_XML), Resp(200, EMPTY_XML))
    stats = {}
    R.fetch_rss("https://example.com/f", stats=stats)
    assert len(calls) == 2
    assert not stats.get("used_browser_headers")
