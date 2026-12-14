"""A short feed body is provisional, not the final answer.

Ars Technica's content:encoded is a median 0.15 of the article page and The
Verge's is 0.10. Any non-empty cached body used to short-circuit get_article,
so those teasers blocked the real fetch permanently.
"""
import pipeline.article_cache as ac
from pipeline.article_cache import TEASER_CHARS, get_article
from models.db import compress_text


class FakeStory:
    def __init__(self, body="", attempts=0, url="https://example.com/a"):
        self.id = 1
        self.url = url
        self.article_text = compress_text(body) if body else None
        self.content = None
        self.article_attempts = attempts


def _stub(monkeypatch, returns, calls):
    def fake_fetch(url, story_id=None):
        calls.append(url)
        return returns
    monkeypatch.setattr(ac, "fetch_only", fake_fetch)
    monkeypatch.setattr(ac, "_persist", lambda *a, **k: None)


def test_a_substantial_body_is_served_without_fetching(monkeypatch):
    calls = []
    _stub(monkeypatch, ("x" * 9000, False), calls)
    story = FakeStory("A" * (TEASER_CHARS + 10))
    assert len(get_article(story)) == TEASER_CHARS + 10
    assert calls == [], "a full body must never trigger a fetch"


def test_a_teaser_is_upgraded_to_the_real_article(monkeypatch):
    """The Ars/Verge case: 800 chars cached, 6700 available."""
    calls = []
    _stub(monkeypatch, ("R" * 6700, False), calls)
    story = FakeStory("T" * 800)
    out = get_article(story)
    assert len(calls) == 1
    assert out == "R" * 6700


def test_a_failed_upgrade_never_costs_us_the_teaser(monkeypatch):
    """A publisher that blocks the fetch must not leave us with nothing."""
    calls = []
    _stub(monkeypatch, ("", False), calls)
    story = FakeStory("T" * 800)
    assert get_article(story) == "T" * 800


def test_a_shorter_fetch_never_replaces_a_longer_teaser(monkeypatch):
    calls = []
    _stub(monkeypatch, ("R" * 100, False), calls)
    story = FakeStory("T" * 800)
    assert get_article(story) == "T" * 800


def test_a_transient_failure_keeps_the_teaser_and_spends_no_attempt(monkeypatch):
    calls = []
    _stub(monkeypatch, ("", True), calls)
    story = FakeStory("T" * 800, attempts=0)
    assert get_article(story) == "T" * 800
    assert story.article_attempts == 0


def test_attempts_are_bounded_so_a_teaser_is_not_re_fetched_forever(monkeypatch):
    calls = []
    _stub(monkeypatch, ("R" * 6700, False), calls)
    story = FakeStory("T" * 800, attempts=ac.MAX_ATTEMPTS)
    assert get_article(story) == "T" * 800
    assert calls == []


def test_max_chars_still_slices_a_teaser(monkeypatch):
    calls = []
    _stub(monkeypatch, ("", False), calls)
    story = FakeStory("T" * 800)
    assert len(get_article(story, max_chars=200)) == 200


def test_no_url_returns_the_teaser_rather_than_empty(monkeypatch):
    calls = []
    _stub(monkeypatch, ("R" * 6700, False), calls)
    story = FakeStory("T" * 800, url=None)
    assert get_article(story) == "T" * 800
    assert calls == []
