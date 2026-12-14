"""Rules that came directly from listener flags and shipped defects."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.segments import _age_note, _is_offer, _strip_feed_boilerplate
from pipeline.scriptwriter import _is_news_wrap


class _Story:
    def __init__(self, title, topic="us_news", published_at=None):
        self.title = title
        self.topic = topic
        self.published_at = published_at


def test_card_and_bank_offers_are_detected():
    """Flagged twice as "Too long, could be very brief"."""
    assert _is_offer(_Story("Lufthansa Group Amex Offer: Spend $1K+ and get $200 back",
                            "travel_points"))
    assert _is_offer(_Story("[NY, OH] Northwest Bank $400 Checking Bonus",
                            "personal_finance_fire"))


def test_ordinary_finance_stories_are_not_offers():
    assert not _is_offer(_Story("Fed holds rates steady as inflation cools", "finance"))
    assert not _is_offer(_Story("How I retired at forty on index funds",
                                "personal_finance_fire"))
    # Right shape, wrong topic - a news story about a bonus is not a promotion.
    assert not _is_offer(_Story("Banker sues over $400 bonus clawback", "us_news"))


def test_age_note_fires_only_for_older_stories():
    """Flagged as "No date mentioned, but I think this was a week ago"."""
    now = datetime.now(timezone.utc)
    assert _age_note(_Story("x", published_at=now - timedelta(hours=6))) == ""
    assert _age_note(_Story("x", published_at=None)) == ""
    old = _age_note(_Story("x", published_at=now - timedelta(days=6)))
    assert "6 days ago" in old and "Say when it happened" in old


def test_age_note_handles_naive_timestamps():
    """SQLite hands back naive datetimes; subtracting them must not raise."""
    naive = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=5)
    assert "5 days ago" in _age_note(_Story("x", published_at=naive))


def test_feed_boilerplate_is_stripped():
    out = _strip_feed_boilerplate(
        "So I was doing maintenance. Any recs? submitted by /u/someone [link] [comments]")
    assert "submitted by" not in out and "[link]" not in out
    assert out.startswith("So I was doing maintenance")


def test_news_briefs_are_recognised_as_wraps():
    """"Morning news brief" shipped as a story and narrated three unrelated items."""
    for title in ("Morning news brief", "News briefing", "Morning briefing",
                  "Evening roundup"):
        assert _is_news_wrap(title), title


def test_brief_is_not_a_wrap_word_on_its_own():
    for title in ("Brief history of the internet", "A brief guide to solar panels",
                  "Trump briefing reporters on tariffs"):
        assert not _is_news_wrap(title), title


def test_truncated_source_name_is_repaired_at_a_sentence_end():
    """Shipped as "according to Phys. Forecasters say...".

    The repair's lookahead was `(?!\\.)` - ANY following period blocked it,
    including the sentence-ending one this exists to fix.
    """
    from pipeline.segments import _repair_source_names

    out = _repair_source_names(
        "Karina intensified, according to Phys. Forecasters say it is far from land.",
        "Phys.org")
    assert "Phys.org" in out
    assert "according to Phys. F" not in out


def test_correct_source_name_is_left_alone():
    from pipeline.segments import _repair_source_names

    text = "Karina intensified, according to Phys.org, forecasters said."
    assert _repair_source_names(text, "Phys.org") == text


class _UrlStory:
    def __init__(self, title, url=""):
        self.title = title
        self.url = url


GNEWS = "https://news.google.com/rss/articles/CBMiwwFBVV95cUxP"


def test_google_news_publisher_suffix_is_stripped():
    """Shipped as "according to Mezha. Novyny Ukrainy." in Cyrillic, which an
    English TTS voice cannot pronounce. Listener flagged it."""
    from pipeline.segments import _clean_title

    out = _clean_title(_UrlStory(
        "Russian Shahed Drones Hit Mykolaiv Region, Damaging a Warehouse "
        "- Межа. Новини України.", GNEWS))
    assert "Межа" not in out
    assert out.startswith("Russian Shahed Drones")


def test_hyphenated_headline_outside_google_news_is_untouched():
    from pipeline.segments import _clean_title

    title = "Trump-Putin summit set for Geneva"
    assert _clean_title(_UrlStory(title, "https://apnews.com/article/x")) == title


def test_strip_is_refused_when_too_little_headline_remains():
    from pipeline.segments import _clean_title

    assert _clean_title(_UrlStory("Short one - Reuters", GNEWS)) == "Short one - Reuters"


def test_unpronounceable_source_is_not_attributed():
    from pipeline.segments import _speakable_source

    assert _speakable_source("Межа. Новини України") == "Unknown"
    assert _speakable_source("Phys.org") == "Phys.org"
    assert _speakable_source("Al Jazeera") == "Al Jazeera"


def test_context_ceiling_is_large_enough_for_a_spec_dense_article():
    """v5 capped the top tier at 2400 characters - about 375 words of a
    962-word hardware launch, which is the introduction and none of the spec
    tables. It therefore wrote "designed for the mainstream desktop market"
    instead of core counts, memory and bandwidth. A prompt rule telling it to
    keep specifications changed nothing, because the specifications were never
    in the prompt. Raising the ceiling took that segment from 65 to 159 words
    with the specs present.
    """
    from pipeline.segments import context_budget

    class _Top:
        base_score = 0.9
        relevance_score = 0.0

    ctx = context_budget(_Top())
    assert ctx >= 5000, f"top tier passes only {ctx} chars; a long article will be cut before its detail"

    # The fetch size is no longer a per-tier constant: articles are fetched once
    # at a single ceiling and stored (pipeline/article_cache.py), then sliced per
    # tier. Fetching less than the top tier passes through would make the ceiling
    # meaningless in exactly the same way - and worse than before, because the
    # short fetch would be CACHED and every later tier would inherit it.
    from pipeline.article_cache import ARTICLE_FETCH_CHARS
    assert ARTICLE_FETCH_CHARS >= ctx, (
        f"cache fetches {ARTICLE_FETCH_CHARS} chars but the top tier wants {ctx}")


def test_offer_prompt_states_the_offer_before_the_requirement():
    """A shipped segment read "Separately, To qualify, you must make direct
    deposits totaling one thousand dollars..." and never said what was on
    offer. Terseness came from a listener flag ("Too long, could be very
    brief"); leading with step two was the overcorrection.
    """
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "pipeline" / "segments.py").read_text()
    block = src[src.index("This is a promotional offer."):]
    block = block[:block.index("Spell every number")]
    assert "IN THIS ORDER" in block
    assert "must come first and must never be left out" in block
    assert block.index("what the offer IS") < block.index("What the listener has to do")
