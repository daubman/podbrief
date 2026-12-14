"""Google News redirect stubs must resolve to the publisher URL.

4,073 stories carry `news.google.com/rss/articles/CBMi...` links. They do not
redirect over HTTP, the page body has no destination link, and the id decodes to
Google's opaque `AU_yqLO...` token - so every fetch returned nothing and those
stories were stuck with a 16-20 word RSS summary. That is why the 2026-08-30
afternoon episode had 19-24 word segments.
"""
from sources.web_search import resolve_google_news_url


def test_non_google_urls_pass_through_untouched():
    for u in ("https://www.wired.com/story/x", "https://arstechnica.com/a/b"):
        assert resolve_google_news_url(u) == u


def test_empty_and_none_are_safe():
    assert resolve_google_news_url("") == ""
    assert resolve_google_news_url(None) is None


def test_failure_returns_the_original_url():
    """A resolution problem must never lose the story."""
    bad = "https://news.google.com/rss/articles/DEFINITELY_NOT_A_REAL_ID"
    assert resolve_google_news_url(bad, timeout=5) == bad


def test_results_are_cached():
    from sources import web_search
    web_search._gnews_cache.clear()
    u = "https://news.google.com/rss/articles/CACHE_TEST"
    resolve_google_news_url(u, timeout=5)
    assert u in web_search._gnews_cache, "resolution is expensive; it must cache"
