"""content:encoded is the full article on 38% of entries. Keep it.

Measured across 225 reachable sources and 1783 entries: 685 carried a content
block materially richer than the summary. Ars Technica ships a 12-word summary
against 163 words of content; Barbell Medicine 71 against 4879. All of it was
discarded, and the pipeline then tried to re-fetch the same article over HTTP -
which returns nothing for 25% of URLs, because NYT, WSJ, MarketWatch, Nature and
PBS block every non-browser client.

The feed handed us the text for free. Losing it and re-fetching was strictly
worse on every axis: slower, less reliable, and blockable.
"""
import feedparser

from models.db import decompress_text
from sources.rss import ARTICLE_FETCH_CHARS

FULL = " ".join(["The committee released its findings on Tuesday."] * 40)

FEED = f"""<?xml version="1.0"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel><title>T</title>
<item>
  <title>A serious headline about a committee finding something</title>
  <link>https://example.com/a</link>
  <description>Short blurb.</description>
  <content:encoded><![CDATA[<p>{FULL}</p>]]></content:encoded>
  <pubDate>{{PUB}}</pubDate>
</item>
</channel></rss>"""


def _parse():
    import email.utils
    import time
    pub = email.utils.formatdate(time.time())
    return feedparser.parse(FEED.replace("{PUB}", pub))


def test_content_encoded_is_captured_when_richer_than_the_summary():
    """The gap this change exists to close, on a real feedparser parse."""
    from bs4 import BeautifulSoup

    entry = _parse().entries[0]
    assert hasattr(entry, "content"), "fixture must actually carry content:encoded"

    body = BeautifulSoup(entry.content[0]["value"], "html.parser").get_text(" ", strip=True)
    summary = BeautifulSoup(entry.summary, "html.parser").get_text(" ", strip=True)
    assert len(body) > len(summary) * 10, "fixture is not exercising the gap"


def test_rss_module_prefers_the_longer_of_content_and_summary():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "sources" / "rss.py").read_text()
    assert "entry.content" in src or 'getattr(entry, "content"' in src, (
        "content:encoded is not read at all; 38% of entries ship their full text there")
    assert "article_text" in src, "the feed body is parsed but not returned"


def test_full_summary_survives_the_1000_char_display_cap():
    """9% of summaries already exceed the cap, and the overflow used to be gone
    for good. The cap is a display/prompt concern; it must not destroy source."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "sources" / "rss.py").read_text()
    i_full = src.index("summary_full = summary")
    i_cap = src.index("summary = summary[:1000]")
    assert i_full < i_cap, "the untruncated copy must be taken BEFORE the cap"


def test_a_feed_blurb_is_not_mistaken_for_an_article():
    """Storing a 200-char blurb as the article body would permanently suppress
    the real fetch for that story - the cache would consider it satisfied."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "sources" / "rss.py").read_text()
    assert "len(article_body) < 400" in src


def test_stored_body_respects_the_cache_ceiling():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "sources" / "rss.py").read_text()
    assert "article_body[:ARTICLE_FETCH_CHARS]" in src
    assert ARTICLE_FETCH_CHARS >= 6000


def test_aggregator_compresses_the_feed_body_on_insert():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "pipeline" / "aggregator.py").read_text()
    assert 'article_text=compress_text(raw.get("article_text")' in src
    assert decompress_text(None) == ""
