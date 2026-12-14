"""Cross-topic identical-title duplicates must not reach the script.

Regression: user 2's 2026-08-29 episode covered the same OpenAI post twice - once
via Hacker News under `technology`, once via the OpenAI blog under
`ai_technology`. The scorer's text dedup only compares within a topic, the
scriptwriter passes skip_text_dedup=True, and the LLM pass missed it.
"""
from pipeline.dedup import _canonical_title, collapse_identical_titles


class FakeStory:
    def __init__(self, sid, title, topic, source_weight=1.0):
        self.id = sid
        self.title = title
        self.topic = topic
        self.duplicate_of = None
        self.summary = ""
        self.clean_summary = ""
        self.base_score = 0.5
        self.relevance_score = 0.5
        self.source_id = 1
        self.source_weight = source_weight


def test_strips_trailing_publisher_attribution():
    assert _canonical_title("OpenAI cuts off Cursor - Reuters") == \
           _canonical_title("OpenAI cuts off Cursor")


def test_collapses_same_title_across_topics():
    a = FakeStory(1, "Our decision on Cursor following its acquisition by SpaceX", "technology")
    b = FakeStory(2, "Our decision on Cursor following its acquisition by SpaceX", "ai_technology")
    kept = collapse_identical_titles([a, b])
    assert len(kept) == 1
    loser = b if kept[0] is a else a
    assert loser.duplicate_of == kept[0].id


def test_keeps_genuinely_different_titles():
    a = FakeStory(1, "9th Circuit sides with states in Kalshi gambling fight", "finance")
    b = FakeStory(2, "Prediction Markets Should Be Regulated as Gambling", "finance")
    assert len(collapse_identical_titles([a, b])) == 2


def test_untitled_stories_pass_through():
    a = FakeStory(1, "", "finance")
    b = FakeStory(2, "", "us_news")
    assert len(collapse_identical_titles([a, b])) == 2
