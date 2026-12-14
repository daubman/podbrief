"""Hacker News fetcher.

Two fields were being discarded on every story since the source was written: a
self-post's body (so every HN story reached the scorer with summary="") and the
submission time (so HN was the one source with no published_at at all - 0 of
1041 rows carried one).

Body is what the score turns on here: an HN story with >=400 chars of article
text scores a median 0.40, one without scores 0.10.
"""
from datetime import timezone
from unittest.mock import patch

from sources.hackernews import _strip_html, fetch_hackernews


def test_strip_html_unwraps_a_self_post():
    assert _strip_html('<p>Hello <a href="x">there</a> &amp; welcome.</p>') == \
        "Hello there & welcome."


def test_strip_html_tolerates_missing_text():
    assert _strip_html(None) == ""
    assert _strip_html("") == ""


def _fake(url, timeout=10):
    class R:
        def __init__(self, payload):
            self._p = payload

        def json(self):
            return self._p
    if "topstories" in url:
        return R([1, 2])
    if url.endswith("/1.json"):
        return R({"type": "story", "title": "Ask HN: something",
                  "text": "<p>Body &amp; more</p>", "time": 1757000000,
                  "score": 120, "descendants": 40})
    return R({"type": "story", "title": "A link post",
              "url": "https://example.com/a", "time": 1757000001, "score": 7})


def test_self_post_body_becomes_the_summary():
    with patch("sources.hackernews.httpx.get", _fake):
        out = fetch_hackernews(max_items=2)
    assert out[0]["summary"] == "Body & more"
    # a link post genuinely has no text to offer
    assert out[1]["summary"] == ""


def test_published_is_populated_from_the_submission_time():
    """0 of 1041 stored HN stories had a published_at, because this was
    hardcoded None."""
    with patch("sources.hackernews.httpx.get", _fake):
        out = fetch_hackernews(max_items=2)
    assert out[0]["published"] is not None
    assert out[0]["published"].tzinfo is timezone.utc


def test_popularity_is_carried_for_measurement():
    with patch("sources.hackernews.httpx.get", _fake):
        out = fetch_hackernews(max_items=2)
    assert out[0]["popularity"] == 120
    assert out[0]["popularity_comments"] == 40
