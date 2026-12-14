"""Test _select_topics returns topic_agg and handles edge cases."""
import sys
sys.path.insert(0, ".")


class FakeSource:
    def __init__(self, name, topic):
        self.name = name
        self.topic = topic


class FakeStory:
    def __init__(self, title, topic, relevance_score=0.5, source_name="Test", entities=None):
        self.title = title
        self.topic = topic
        self.relevance_score = relevance_score
        self.base_score = relevance_score
        self.source = FakeSource(source_name, topic)
        self.summary = "Test summary"
        self.entities = entities
        self.url = None
        self.duplicate_of = None
        self.secondary_topic = None
        self.id = hash(title)
        self.cluster_id = None
        self.cluster_best = False
        self.status = type('obj', (object,), {'value': 'pending'})()


def test_select_topics_returns_three_values():
    """_select_topics must return (viable_topics, by_topic, topic_agg)."""
    from pipeline.scriptwriter import _select_topics

    stories = [
        FakeStory("Story A1", "us_news", 0.9),
        FakeStory("Story A2", "us_news", 0.8),
        FakeStory("Story A3", "us_news", 0.7),
        FakeStory("Story B1", "finance", 0.6),
        FakeStory("Story B2", "finance", 0.5),
    ]
    result = _select_topics(stories, {})
    assert len(result) == 3, f"Expected 3 return values, got {len(result)}"
    viable_topics, by_topic, topic_agg = result
    assert isinstance(viable_topics, list)
    assert isinstance(by_topic, dict)
    assert isinstance(topic_agg, dict)
    assert "us_news" in topic_agg
    assert "score" in topic_agg["us_news"]


def test_topic_agg_has_weight():
    from pipeline.scriptwriter import _select_topics

    stories = [
        FakeStory("Story 1", "ai_technology", 0.9),
        FakeStory("Story 2", "ai_technology", 0.8),
    ]
    _, _, topic_agg = _select_topics(stories, {})
    assert "weight" in topic_agg.get("ai_technology", {})


class _W:
    def __init__(self, weight):
        self.weight = weight
        self.tier = None
        self.tier_position = 0
        self.max_deep_dive_minutes = 5


def test_freshness_floor_rescues_starved_topic():
    """A high-weight topic with <2 survivors is topped up from stories that
    fell to freshness alone (floor_candidates)."""
    from pipeline.scriptwriter import _select_topics

    survivors = [FakeStory("Us News Survivor", "us_news", 0.6)]
    floor = [FakeStory("Fresh Dropped High", "us_news", 0.9),
             FakeStory("Fresh Dropped Low", "us_news", 0.8)]
    viable, by_topic, _ = _select_topics(
        survivors, {"us_news": _W(1.1)}, floor_candidates=floor)
    assert "us_news" in viable
    assert len(by_topic["us_news"]) == 2
    assert "Fresh Dropped High" in {s.title for s in by_topic["us_news"]}


def test_freshness_floor_ignores_low_weight_topics():
    from pipeline.scriptwriter import _select_topics

    survivors = [FakeStory("Rare Survivor", "rare_topic", 0.6)]
    floor = [FakeStory("Rare Dropped", "rare_topic", 0.9)]
    _, by_topic, _ = _select_topics(
        survivors, {"rare_topic": _W(0.5)}, floor_candidates=floor)
    assert len(by_topic["rare_topic"]) == 1


def test_segment_reuse_bonus_reorders_within_topic():
    """A cached-segment story wins a near-tie; a real relevance gap still wins."""
    from pipeline.scriptwriter import _select_topics, SEGMENT_REUSE_BONUS

    seg_story = FakeStory("Segment Cached", "us_news", 0.60)
    stories = [
        FakeStory("Higher No Segment", "us_news", 0.60 + SEGMENT_REUSE_BONUS - 0.02),
        seg_story,
        FakeStory("Much Higher No Segment", "us_news", 0.60 + SEGMENT_REUSE_BONUS + 0.10),
    ]
    _, by_topic, _ = _select_topics(
        stories, {}, seg_boost_ids={seg_story.id})
    titles = [s.title for s in by_topic["us_news"]]
    assert titles[0] == "Much Higher No Segment"      # real gap wins
    assert titles[1] == "Segment Cached"              # bonus flips near-tie
    assert titles[2] == "Higher No Segment"


def test_freshness_floor_not_needed_at_two():
    from pipeline.scriptwriter import _select_topics

    survivors = [FakeStory("Keep One", "us_news", 0.6),
                 FakeStory("Keep Two", "us_news", 0.5)]
    floor = [FakeStory("Fresh Dropped", "us_news", 0.9)]
    _, by_topic, _ = _select_topics(
        survivors, {"us_news": _W(1.1)}, floor_candidates=floor)
    assert len(by_topic["us_news"]) == 2
