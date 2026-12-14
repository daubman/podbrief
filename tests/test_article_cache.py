"""Fetched article bodies must be kept, and re-fetched at most twice.

The segment prompt's v6-vs-v7 A/B could not be run at all: reproducing what the
model saw meant re-fetching URLs weeks later, and a measured 25% of them no
longer return anything (NYT, WSJ, MarketWatch, Nature and PBS are hard blocks).
The input to a prompt has to be recorded at the time the prompt ran, or the
example is not replayable and cannot be labelled.
"""
import pytest

import pipeline.article_cache as ac
from models.db import compress_text, decompress_text


class FakeStory:
    def __init__(self, **kw):
        self.id = kw.get("id", 1)
        self.url = kw.get("url", "https://example.com/a")
        self.article_text = kw.get("article_text")
        self.article_attempts = kw.get("article_attempts", 0)
        self.content = kw.get("content", None)


def test_compression_round_trips_and_actually_compresses():
    body = ("The Federal Reserve held rates steady at 4.25 to 4.5 percent. " * 80)
    blob = compress_text(body)
    assert decompress_text(blob) == body
    assert len(blob) < len(body) / 2, "prose should compress well past 2:1"


def test_decompress_tolerates_plain_text():
    # Older rows, and the legacy Story.content column, hold uncompressed text.
    # Losing them to a decode error would be worse than the bytes they save.
    assert decompress_text("just plain text") == "just plain text"
    assert decompress_text(None) == ""


def test_cached_body_is_served_without_fetching(monkeypatch):
    # Must be a SUBSTANTIAL body. A body under TEASER_CHARS is deliberately
    # provisional now - Ars Technica and The Verge ship content:encoded that is
    # 0.15 and 0.10 of the real article, and treating that as final blocked the
    # fetch permanently. See tests/test_teaser_upgrade.py.
    body = "cached body here. " * 100
    monkeypatch.setattr(ac, "fetch_only", lambda *a, **k: _boom())
    st = FakeStory(article_text=compress_text(body))
    assert ac.get_article(st) == body


def test_legacy_content_column_is_used_before_refetching(monkeypatch):
    # The legacy scorer capped these at 2500 chars, so a real one clears
    # TEASER_CHARS comfortably.
    body = ("legacy scorer body. " * 100).strip()
    monkeypatch.setattr(ac, "fetch_only", lambda *a, **k: _boom())
    st = FakeStory(content=body)
    assert ac.get_article(st) == body
    assert ac.read_cached(st) == body


def test_max_chars_slices_but_storage_keeps_the_whole_body():
    full = "x" * 9000
    st = FakeStory(article_text=compress_text(full))
    assert len(ac.get_article(st, max_chars=1600)) == 1600
    assert len(ac.get_article(st)) == 9000, "the slice must not shrink what is stored"


def test_a_dead_url_is_not_refetched_forever(monkeypatch):
    calls = []
    monkeypatch.setattr(ac, "fetch_only",
                        lambda url, story_id=None: (calls.append(url), ("", False))[1])
    monkeypatch.setattr(ac, "_persist", lambda *a, **k: None)
    st = FakeStory()
    for _ in range(5):
        ac.get_article(st)
    assert len(calls) == ac.MAX_ATTEMPTS, (
        f"a hard paywall was fetched {len(calls)} times; 25% of URLs never yield "
        f"and retrying them on every run is the whole cost of this cache")


def test_fetch_only_never_raises(monkeypatch):
    import sources.web_search as ws
    monkeypatch.setattr(ws, "fetch_article_text",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("blocked")))
    assert ac.fetch_only("https://example.com/x", story_id=7) == ("", False)


def test_a_rate_limit_does_not_spend_one_of_the_two_attempts(monkeypatch):
    """429/202/503 mean "not now", not "never". phys.org and pbs.org both answer
    that way under load, and counting it would strand the story permanently over
    a momentary limit."""
    import sources.web_search as ws

    def _rate_limited(*a, **k):
        raise ws.TransientFetchError("429 from example.com")

    monkeypatch.setattr(ws, "fetch_article_text", _rate_limited)
    text, transient = ac.fetch_only("https://example.com/x", story_id=7)
    assert text == "" and transient is True

    calls = []
    monkeypatch.setattr(ac, "fetch_only",
                        lambda url, story_id=None: (calls.append(url), ("", True))[1])
    monkeypatch.setattr(ac, "_persist",
                        lambda *a, **k: pytest.fail("must not persist a transient failure"))
    st = FakeStory()
    for _ in range(4):
        ac.get_article(st)
    assert len(calls) == 4, "a transient failure must leave the story retryable"


def test_store_many_skips_transient_results():
    recorded = []

    class Row:
        id = 1
        article_text = None
        article_attempts = 0
        article_fetched_at = None

    class Sess:
        def query(self, *a, **k):
            raise AssertionError("rows were supplied")

    row = Row()
    ac.store_many(Sess(), {1: ("", True)}, rows={1: row})
    assert row.article_attempts == 0, "a rate limit must not count as an attempt"
    ac.store_many(Sess(), {1: ("real text", False)}, rows={1: row})
    assert row.article_attempts == 1
    recorded.append(True)


def test_cache_ceiling_covers_the_largest_consumer_slice():
    from pipeline.segments import context_budget

    class _Top:
        base_score = 1.0
        relevance_score = 1.0

    biggest = context_budget(_Top())
    assert ac.ARTICLE_FETCH_CHARS >= biggest, (
        "a stored body shorter than a consumer's slice is permanently short - "
        "the cache would serve the truncated copy to every later run")


def _boom():
    raise AssertionError("must not fetch when a body is already stored")


def test_a_dow_jones_reprint_notice_is_stripped():
    """WSJ and MarketWatch open every article with it, and 60 stored bodies
    carried it. It matters more than its length suggests because those bodies
    are small - "Brooks Automation Files Confidentially for IPO" stored 1568
    characters and ~300 of them were the notice."""
    from pipeline.article_cache import strip_furniture
    notice = ("This copy is for your personal, non-commercial use only. "
              "Distribution and use of this material are governed by our "
              "Subscriber Agreement and by copyright law. For non-personal use "
              "or to order multiple copies, please contact Dow Jones Reprints "
              "at 1-800-843-0008 or visit www.djreprints.com.  ")
    article = "Brooks Automation filed a confidential draft registration. " * 20
    out = strip_furniture(notice + article)
    assert "djreprints" not in out
    assert out.startswith("Brooks Automation filed")


def test_stripping_does_not_leave_a_leading_period():
    """The notice ends mid-punctuation, and an article never legitimately opens
    with a period."""
    from pipeline.article_cache import strip_furniture
    body = ("visit www.djreprints.com.  " + "Real article text here. " * 30)
    assert not strip_furniture(body).startswith(".")


def test_a_nature_paywall_block_is_cut_from_the_tail():
    """39 stored bodies carried 178,793 characters of subscription furniture
    after a two-sentence teaser, which inflates the cluster-pick body bonus and
    makes a faithful short segment look STARVED."""
    from pipeline.article_cache import truncate_at_paywall
    body = ("An investigation into how neurons interact with cancer cells found "
            "a potential Achilles heel for gliomas. " * 3)
    tail = ("Access options  Access through your institution  Get Nature+, our "
            "best-value online access subscription. Buy this article. " * 20)
    out = truncate_at_paywall(body + tail)
    assert "Access options" not in out
    assert out.startswith("An investigation")
    assert len(out) < len(body) + 10


def test_a_body_with_no_paywall_block_is_untouched():
    from pipeline.article_cache import truncate_at_paywall
    body = "A perfectly ordinary article about gliomas and neurons. " * 10
    assert truncate_at_paywall(body) == body
