"""A cached segment must not outlive an improvement to its source.

Segments are cached on (story, prompt_version) and nothing invalidated them when
the SOURCE got better - which it keeps doing, via the teaser re-fetch, the
nav-preamble strip and the feed header fallback. Measured over 1200 segments
with comparable timestamps: 35 (2.9%) were written before a re-fetch that has
since brought the body to 1500+ chars while the segment stayed under 90 words.
"Deaths in Congo's fast-moving Ebola outbreak top 3,000" was narrated in 50
words against 9000 characters of source.
"""
import datetime

from models.db import compress_text
from pipeline.segments import (SEGMENT_STALE_MAX_WORDS, SEGMENT_STALE_MIN_BODY,
                               _source_improved_since)

T0 = datetime.datetime(2026, 9, 9, 8, 0, 0)
T1 = datetime.datetime(2026, 9, 9, 13, 0, 0)


class St:
    def __init__(self, body, fetched):
        self.article_text = compress_text(body) if body else None
        self.article_fetched_at = fetched
        self.title = "x"


class Seg:
    def __init__(self, words, created):
        self.word_count = words
        self.created_at = created


BIG = "The Federal Reserve said on Tuesday that it would hold rates. " * 60


def test_a_short_segment_with_a_newer_bigger_body_is_stale():
    assert _source_improved_since(St(BIG, T1), Seg(50, T0))


def test_a_body_fetched_BEFORE_the_segment_is_not_stale():
    """The writer already had it; regenerating would just burn inference."""
    assert not _source_improved_since(St(BIG, T0), Seg(50, T1))


def test_a_long_segment_is_left_alone():
    """It clearly used its source; length is the evidence."""
    assert not _source_improved_since(St(BIG, T1),
                                      Seg(SEGMENT_STALE_MAX_WORDS + 1, T0))


def test_a_still_thin_body_does_not_trigger_a_rewrite():
    small = "x" * (SEGMENT_STALE_MIN_BODY - 1)
    assert not _source_improved_since(St(small, T1), Seg(50, T0))


def test_missing_timestamps_are_safe():
    assert not _source_improved_since(St(BIG, None), Seg(50, T0))
    assert not _source_improved_since(St(BIG, T1), Seg(50, None))


def test_regeneration_is_self_limiting():
    """Writing the new segment updates created_at, so the condition stops
    holding and it cannot loop."""
    story = St(BIG, T1)
    assert _source_improved_since(story, Seg(50, T0))
    assert not _source_improved_since(story, Seg(50, T1 + datetime.timedelta(1)))
