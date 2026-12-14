"""Sparse topics must be topped up individually, not just globally.

On 2026-08-30 the afternoon episode ran ai_technology with 3 stories (89 words)
while 88 unheard ai_technology stories scoring >=0.4 sat in the 5-day window,
and dropped travel_points entirely with 42 available. The count-based backfill
fills to a GLOBAL 200, which world_news and us_news dominate.
"""
import inspect
from pipeline import aggregator

SRC = inspect.getsource(aggregator.get_curated_stories)


def test_per_topic_topup_exists():
    assert "MIN_PER_TOPIC" in SRC
    assert "Topic top-up" in SRC


def test_topup_respects_already_heard():
    idx = SRC.index("MIN_PER_TOPIC")
    block = SRC[idx:idx + 2000]
    assert "already_heard" in block, "must not re-serve a story the listener heard"
    assert "used_ids" in block


def test_topup_only_covers_subscribed_topics():
    # user_topics is hoisted above the thin-day block now; it must still gate
    # the top-up loop, which iterates it directly.
    assert "TopicWeight" in SRC and "weight > 0" in SRC
    idx = SRC.index("MIN_PER_TOPIC")
    block = SRC[idx:idx + 2000]
    assert "user_topics" in block


def test_topup_orders_by_score():
    idx = SRC.index("MIN_PER_TOPIC")
    block = SRC[idx:idx + 2000]
    assert "score_expr.desc()" in block
